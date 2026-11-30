"""GitHub auto-updater for VIctory Engine Deck (tracks luiksksk/public-changes-dedsec).
Supports checking commits/releases via GitHub REST API (with optional token) and automatic
git-clone fallback, plus safe 1-click self-updating that preserves user config, saves and caches."""

from __future__ import annotations

import io
import json
import os
import shutil
import stat
import subprocess
import tempfile
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, Optional, Tuple

DEFAULT_REPO = "luiksksk/public-changes-dedsec"
DEFAULT_BRANCH = "main"
LAUNCHER_DIR = Path(__file__).resolve().parent
APP_ROOT = LAUNCHER_DIR.parent
VERSION_FILE = LAUNCHER_DIR / "version.json"
# Installed commit/version state lives outside the clone so updating never dirties it.
STATE_DIR = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "VictoryEngineDeck"
INSTALL_STATE_FILE = STATE_DIR / "install-state.json"


def _release_version() -> str:
    """Reads the displayed version from `version.json` (single source of truth)."""
    try:
        raw = json.loads(VERSION_FILE.read_text(encoding="utf-8"))
        return str(raw.get("version", "2.3.1"))
    except (OSError, ValueError):
        return "2.3.1"

# Files/folders preserved untouched across updates
PRESERVE_NAMES = {
    "launcher-v2-config.json",
    "launcher-v19-config.json",
    "last-game.log",
    "launcher-errors.log",
    ".backup-update",
    "__pycache__",
}


@dataclass
class LocalVersion:
    version: str = field(default_factory=_release_version)
    repo: str = DEFAULT_REPO
    branch: str = DEFAULT_BRANCH
    # Runtime-only: resolved from `git rev-parse HEAD` or the install state file.
    # It is intentionally never written to version.json (a commit cannot contain its own SHA).
    commit: str = field(default="", compare=False)
    updated_at: str = ""

    def metadata(self) -> Dict[str, str]:
        return {
            "version": self.version,
            "repo": self.repo,
            "branch": self.branch,
            "updated_at": self.updated_at,
        }

    def save(
        self,
        path: Path = VERSION_FILE,
        state_path: Optional[Path] = INSTALL_STATE_FILE,
    ) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        meta = self.metadata()
        existing: Optional[Dict] = None
        if path.exists():
            try:
                existing = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                existing = None
        # Only rewrite tracked release metadata when it actually changed.
        if existing != meta:
            path.write_text(json.dumps(meta, indent=2, ensure_ascii=False), encoding="utf-8")
        if state_path is None:
            return
        try:
            state_path.parent.mkdir(parents=True, exist_ok=True)
            state_path.write_text(
                json.dumps(
                    {
                        "commit": self.commit,
                        "version": self.version,
                        "updated_at": self.updated_at,
                    },
                    indent=2,
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
        except OSError:
            pass

    @classmethod
    def load(
        cls,
        path: Path = VERSION_FILE,
        state_path: Optional[Path] = INSTALL_STATE_FILE,
    ) -> "LocalVersion":
        v = cls()
        if path.exists():
            try:
                raw = json.loads(path.read_text(encoding="utf-8"))
                v.version = str(raw.get("version", v.version))
                v.repo = str(raw.get("repo", v.repo))
                v.branch = str(raw.get("branch", v.branch))
                # Backwards compatibility for files written by older versions.
                v.commit = str(raw.get("commit", ""))
                v.updated_at = str(raw.get("updated_at", ""))
            except Exception:
                pass
        try:
            in_repo = path.resolve().is_relative_to(APP_ROOT.resolve()) and (APP_ROOT / ".git").exists()
        except (OSError, ValueError):
            in_repo = False
        if in_repo:
            v.commit = _git_head(APP_ROOT) or v.commit
        elif not v.commit and state_path is not None and state_path.exists():
            try:
                raw_state = json.loads(state_path.read_text(encoding="utf-8"))
                v.commit = str(raw_state.get("commit", ""))
                if not v.updated_at:
                    v.updated_at = str(raw_state.get("updated_at", ""))
            except (OSError, ValueError):
                pass
        return v


@dataclass
class UpdateCheckResult:
    ok: bool
    update_available: bool = False
    local_version: str = field(default_factory=_release_version)
    local_commit: str = ""
    remote_commit: str = ""
    remote_message: str = ""
    remote_date: str = ""
    remote_author: str = ""
    release_tag: str = ""
    via_git: bool = False
    error: str = ""

    @property
    def short_local(self) -> str:
        return self.local_commit[:8] if self.local_commit else "local"

    @property
    def short_remote(self) -> str:
        return self.remote_commit[:8] if self.remote_commit else "?"


def _git_head(repo_dir: Path) -> str:
    try:
        cf = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        return subprocess.check_output(
            ["git", "-C", str(repo_dir), "rev-parse", "HEAD"],
            text=True,
            encoding="utf-8",
            errors="ignore",
            creationflags=cf,
            timeout=4,
        ).strip()
    except Exception:
        return ""


def _api_get_json(url: str, token: str = "", timeout: int = 10) -> Dict:
    headers = {"User-Agent": "VIctory-Engine-Deck-Updater/2.1", "Accept": "application/vnd.github+json"}
    if token.strip():
        headers["Authorization"] = f"Bearer {token.strip()}"
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8", errors="replace"))


def _check_via_git(repo: str, branch: str, local: LocalVersion) -> Optional[UpdateCheckResult]:
    """Fallback when the GitHub repo is private but local Git Credential Manager has access."""
    try:
        cf = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        env = dict(**__import__("os").environ, GIT_TERMINAL_PROMPT="0")
        out = subprocess.check_output(
            ["git", "ls-remote", f"https://github.com/{repo}.git", f"refs/heads/{branch}"],
            text=True,
            encoding="utf-8",
            errors="ignore",
            creationflags=cf,
            env=env,
            timeout=10,
        ).strip()
        if not out:
            return None
        sha = out.split()[0].strip()
        has_new = bool(sha) and (not local.commit or not sha.startswith(local.commit[:8]))
        return UpdateCheckResult(
            ok=True,
            update_available=has_new,
            local_version=local.version,
            local_commit=local.commit,
            remote_commit=sha,
            remote_message="Último commit obtido via Git autenticado (repositório privado).",
            remote_date="",
            remote_author=repo.split("/")[0],
            via_git=True,
        )
    except Exception:
        return None


def _check_via_atom(repo: str, branch: str, local: LocalVersion) -> Optional[UpdateCheckResult]:
    """Rate-limit-free fallback using GitHub's public Atom commit feed (no API quota, no Git needed)."""
    try:
        url = f"https://github.com/{repo}/commits/{branch}.atom"
        req = urllib.request.Request(url, headers={"User-Agent": "VIctory-Engine-Deck-Updater/2.1"})
        with urllib.request.urlopen(req, timeout=12) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
        root = ET.fromstring(raw)
        ns = {"a": "http://www.w3.org/2005/Atom"}
        entry = root.find("a:entry", ns)
        if entry is None:
            return None
        eid = (entry.findtext("a:id", "", ns) or "").strip()
        sha = eid.rsplit("/", 1)[-1].strip()
        if len(sha) < 7:
            return None
        title = (entry.findtext("a:title", "", ns) or "").strip().splitlines()[0]
        upd = (entry.findtext("a:updated", "", ns) or "")[:19].replace("T", " ")
        author = (entry.findtext("a:author/a:name", "", ns) or repo.split("/")[0]).strip()
        has_new = bool(sha) and (not local.commit or not sha.startswith(local.commit[:8]))
        return UpdateCheckResult(
            ok=True,
            update_available=has_new,
            local_version=local.version,
            local_commit=local.commit,
            remote_commit=sha,
            remote_message=title,
            remote_date=upd,
            remote_author=author,
        )
    except Exception:
        return None


def check_github_updates(
    repo: str = DEFAULT_REPO,
    branch: str = DEFAULT_BRANCH,
    token: str = "",
    version_path: Path = VERSION_FILE,
) -> UpdateCheckResult:
    """Checks latest commit on `branch` (and latest release if published) on GitHub."""
    local = LocalVersion.load(version_path)
    commit_url = f"https://api.github.com/repos/{repo}/commits/{branch}"
    try:
        data = _api_get_json(commit_url, token=token)
        remote_sha = str(data.get("sha", ""))
        commit_obj = data.get("commit", {})
        msg = str(commit_obj.get("message", "")).splitlines()[0] if commit_obj.get("message") else ""
        author_obj = commit_obj.get("author", {})
        remote_date = str(author_obj.get("date", ""))[:19].replace("T", " ")
        remote_author = str(author_obj.get("name", ""))

        rel_tag = ""
        try:
            rel = _api_get_json(f"https://api.github.com/repos/{repo}/releases/latest", token=token, timeout=5)
            rel_tag = str(rel.get("tag_name", ""))
        except Exception:
            pass

        has_new = bool(remote_sha) and (not local.commit or not remote_sha.startswith(local.commit[:8]))
        return UpdateCheckResult(
            ok=True,
            update_available=has_new,
            local_version=local.version,
            local_commit=local.commit,
            remote_commit=remote_sha,
            remote_message=msg,
            remote_date=remote_date,
            remote_author=remote_author,
            release_tag=rel_tag,
        )
    except urllib.error.HTTPError as exc:
        if exc.code in (403, 404, 429):
            atom_res = _check_via_atom(repo, branch, local)
            if atom_res is not None:
                return atom_res
            git_res = _check_via_git(repo, branch, local)
            if git_res is not None:
                return git_res
            if exc.code in (403, 429):
                return UpdateCheckResult(
                    ok=False,
                    local_version=local.version,
                    local_commit=local.commit,
                    error="Limite temporário da API do GitHub (HTTP 403). Você ainda pode clicar em ATUALIZAR PELO GITHUB direto.",
                )
            return UpdateCheckResult(
                ok=False,
                local_version=local.version,
                local_commit=local.commit,
                error="Repositório privado ou inacessível sem token (HTTP 404). Torne público no GitHub ou informe um token.",
            )
        return UpdateCheckResult(
            ok=False,
            local_version=local.version,
            local_commit=local.commit,
            error=f"Erro HTTP {exc.code} ao consultar GitHub.",
        )
    except Exception as exc:
        atom_res = _check_via_atom(repo, branch, local)
        if atom_res is not None:
            return atom_res
        return UpdateCheckResult(
            ok=False,
            local_version=local.version,
            local_commit=local.commit,
            error=f"Sem conexão com GitHub: {exc}",
        )


def apply_github_update(
    repo: str = DEFAULT_REPO,
    branch: str = DEFAULT_BRANCH,
    remote_commit: str = "",
    token: str = "",
    app_root: Path = APP_ROOT,
    on_log: Optional[Callable[[str], None]] = None,
) -> Tuple[bool, str]:
    """Downloads the latest `branch` snapshot from GitHub and updates `launcher/`, `perf-profiles/`,
    and `patches/` safely while preserving user config, saves, caches, and binaries."""
    log = on_log or (lambda _m: None)

    # Fast path: if running directly inside a git clone of this repo, use `git pull --ff-only`
    if (app_root / ".git").exists():
        try:
            cf = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            env = dict(**__import__("os").environ, GIT_TERMINAL_PROMPT="0")
            log("Executando git pull --ff-only...")
            out = subprocess.check_output(
                ["git", "-C", str(app_root), "pull", "--ff-only", "origin", branch],
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                creationflags=cf,
                env=env,
                timeout=60,
            ).strip()
            new_sha = _git_head(app_root) or remote_commit
            lv = LocalVersion.load(app_root / "launcher" / "version.json")
            lv.commit = new_sha
            lv.save(app_root / "launcher" / "version.json")
            log(out.splitlines()[-1] if out else "Git pull concluído.")
            return (True, f"Atualizado via Git para {new_sha[:8]}!")
        except Exception as exc:
            log(f"Git pull indisponível ({exc}), usando download ZIP...")

    # ZIP archive path (works on any machine without Git installed!)
    if not remote_commit:
        try:
            chk = check_github_updates(repo=repo, branch=branch, token=token, version_path=app_root / "launcher" / "version.json")
            if chk.ok and chk.remote_commit:
                remote_commit = chk.remote_commit
        except Exception:
            pass
    zip_url = f"https://api.github.com/repos/{repo}/zipball/{branch}" if token.strip() else f"https://github.com/{repo}/archive/refs/heads/{branch}.zip"
    headers = {"User-Agent": "VIctory-Engine-Deck-Updater/2.1"}
    if token.strip():
        headers["Authorization"] = f"Bearer {token.strip()}"

    try:
        log(f"Baixando pacote de {repo} ({branch})...")
        req = urllib.request.Request(zip_url, headers=headers)
        with urllib.request.urlopen(req, timeout=60) as resp:
            raw = resp.read()
        log(f"Download concluído ({len(raw) / 1024:.0f} KB). Extraindo...")

        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            with zipfile.ZipFile(io.BytesIO(raw)) as zf:
                zf.extractall(td_path)
            roots = [p for p in td_path.iterdir() if p.is_dir()]
            if not roots:
                return (False, "Arquivo ZIP vazio ou inválido.")
            src_root = roots[0]

            # Backup current launcher python files before overwriting
            cur_launcher = app_root / "launcher"
            bak_dir = cur_launcher / ".backup-update"
            if cur_launcher.exists():
                bak_dir.mkdir(parents=True, exist_ok=True)
                for py in cur_launcher.glob("*.py"):
                    bak_dst = bak_dir / py.name
                    try:
                        if bak_dst.exists():
                            os.chmod(bak_dst, stat.S_IWRITE | stat.S_IREAD)
                        shutil.copy2(py, bak_dst)
                    except OSError:
                        pass

            def _safe_copy(src_file: Path, dst_file: Path) -> bool:
                dst_file.parent.mkdir(parents=True, exist_ok=True)
                if dst_file.exists():
                    try:
                        os.chmod(dst_file, stat.S_IWRITE | stat.S_IREAD)
                    except OSError:
                        pass
                try:
                    shutil.copy2(src_file, dst_file)
                    return True
                except PermissionError:
                    log(f"Arquivo em uso (pulado): {dst_file.name}")
                    return False

            updated_count = 0
            # Copy updated launcher/, perf-profiles/, patches/, ferramentas/ and top-level cmd/docs
            for rel_dir in ("launcher", "perf-profiles", "patches", "ferramentas"):
                src_sub = src_root / rel_dir
                if not src_sub.exists():
                    continue
                dst_sub = app_root / rel_dir
                dst_sub.mkdir(parents=True, exist_ok=True)
                for item in src_sub.rglob("*"):
                    rel = item.relative_to(src_sub)
                    if any(part in PRESERVE_NAMES for part in rel.parts):
                        continue
                    target = dst_sub / rel
                    if item.is_dir():
                        target.mkdir(parents=True, exist_ok=True)
                    else:
                        if _safe_copy(item, target):
                            updated_count += 1

            for top_file in ("Iniciar-Victory-Deck.cmd", "README.md"):
                sf = src_root / top_file
                if sf.exists() and _safe_copy(sf, app_root / top_file):
                    updated_count += 1

            # Record new commit SHA in local version.json
            lv = LocalVersion.load(cur_launcher / "version.json")
            if remote_commit:
                lv.commit = remote_commit
            lv.repo = repo
            lv.branch = branch
            lv.save(cur_launcher / "version.json")

        log(f"Atualização concluída: {updated_count} arquivos atualizados.")
        return (True, f"Atualizado com sucesso ({updated_count} arquivos · commit {remote_commit[:8] or 'main'})! Reinicie o launcher.")
    except Exception as exc:
        return (False, f"Falha ao atualizar: {exc}")
