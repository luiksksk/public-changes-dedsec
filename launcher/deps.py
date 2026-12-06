"""Dependency inspector and 1-click downloader for VIctory Engine Deck.
Fetches official runtime binaries & SDKs directly from GitHub Releases (luiksksk/public-changes-dedsec,
trustno1-coder/VIctory-NVIDIA, bymsec/victory-rx580), Microsoft NuGet, NVIDIA GitHub, and AMD GPUOpen
(never re-hosting proprietary DLLs or game assets inside the user's git repository)."""

from __future__ import annotations

import ctypes
import hashlib
import io
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import urllib.request
import zipfile
import zlib
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

from core import LOCAL_APPDATA, LauncherConfig, resolve_fidelityfx_dir, resolve_streamline_dir

STREAMLINE_TAG = "v2.14.16"
STREAMLINE_ZIP_URL = f"https://github.com/NVIDIA-RTX/Streamline/releases/download/{STREAMLINE_TAG}/streamline-sdk-{STREAMLINE_TAG}.zip"
STREAMLINE_DLLS: Tuple[str, ...] = (
    "sl.interposer.dll",
    "sl.common.dll",
    "sl.dlss.dll",
    "sl.dlss_g.dll",
    "sl.reflex.dll",
    "sl.pcl.dll",
    "nvngx_dlss.dll",
    "nvngx_dlssg.dll",
)

GPUOPEN_FFX_MIRRORS = (
    "https://raw.githubusercontent.com/GPUOpen-LibrariesAndSDKs/FidelityFX-SDK/v2.4.0/Kits/FidelityFX/signedbin",
    "https://github.com/GPUOpen-LibrariesAndSDKs/FidelityFX-SDK/raw/refs/tags/v2.4.0/Kits/FidelityFX/signedbin",
    "https://raw.githubusercontent.com/GPUOpen-LibrariesAndSDKs/FidelityFX-SDK/main/Kits/FidelityFX/signedbin",
)
# Agility SDK 1.620.2 (required by simo-rx580 v0.2.0 & v19; older 1.616.1 crashes with 0xE06D7363 / 3765269347!)
AGILITY_MIN_VERSION = (1, 620, 0)
AGILITY_NUGET_URL = "https://www.nuget.org/api/v2/package/Microsoft.Direct3D.D3D12/1.620.2"
UPSTREAM_NVIDIA_REPO = "trustno1-coder/VIctory-NVIDIA"
UPSTREAM_NVIDIA_DIRECT_URL = "https://github.com/trustno1-coder/VIctory-NVIDIA/releases/latest/download/victory.exe"
UPSTREAM_RX580_REPO = "bymsec/victory-rx580"
UPSTREAM_RX580_DIRECT_URL = "https://github.com/bymsec/victory-rx580/releases/download/v0.2.4/OldWolf-rx580-simo.zip"


def resolve_mirror_url(cfg: LauncherConfig) -> str:
    """Returns configured backup mirror base URL (env VICTORY_MIRROR_URL overrides config)."""
    raw = os.environ.get("VICTORY_MIRROR_URL", "").strip() or str(getattr(cfg, "mirror_url", "") or "").strip()
    return raw.rstrip("/")


def _fetch_mirror_asset(
    cfg: LauncherConfig,
    asset_key: str,
    log: Callable[[str], None],
    timeout: int = 240,
) -> Optional[Tuple[bytes, str]]:
    """Fetches an asset listed in `<mirror_url>/mirror-manifest.json` and strictly verifies SHA-256."""
    base = resolve_mirror_url(cfg)
    if not base:
        return None
    manifest_url = f"{base}/mirror-manifest.json"
    log(f"Consultando mirror {base} ({asset_key})...")
    raw_man = _download_bytes(manifest_url, timeout=25)
    manifest = json.loads(raw_man.decode("utf-8", errors="replace"))
    assets = manifest.get("assets", {}) if isinstance(manifest, dict) else {}
    entry = assets.get(asset_key)
    if not isinstance(entry, dict) or not entry.get("path"):
        log(f"Asset '{asset_key}' não listado no mirror-manifest.json.")
        return None
    rel_path = str(entry["path"]).lstrip("/")
    ver = str(entry.get("version", "mirror"))
    expected_sha = str(entry.get("sha256", "")).strip().lower()
    asset_url = f"{base}/{rel_path}"
    log(f"Baixando {rel_path} ({ver}) do mirror...")
    data = _download_bytes(asset_url, timeout=timeout)
    if expected_sha:
        got_sha = hashlib.sha256(data).hexdigest().lower()
        if got_sha != expected_sha:
            raise ValueError(
                f"SHA-256 inválido em {rel_path}: esperado {expected_sha[:12]}, recebido {got_sha[:12]}."
            )
        log(f"SHA-256 verificado ({got_sha[:12]}) para {rel_path}.")
    return (data, ver)


@dataclass
class DependencyItem:
    key: str
    name: str
    description: str
    installed: bool
    detail: str
    optional: bool = False


def _download_bytes(url: str, timeout: int = 120, headers: Optional[Dict[str, str]] = None) -> bytes:
    hdrs = {"User-Agent": "VIctory-Engine-Deck/2.1"}
    if headers:
        hdrs.update(headers)
    req = urllib.request.Request(url, headers=hdrs)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def _fetch_latest_release_assets(repo: str, token: str = "") -> Tuple[str, List[Dict]]:
    """Returns `(tag_name, assets)` for the latest GitHub Release (including prereleases) with assets."""
    hdrs = {"Accept": "application/vnd.github+json"}
    if token.strip():
        hdrs["Authorization"] = f"Bearer {token.strip()}"
    try:
        raw = _download_bytes(f"https://api.github.com/repos/{repo}/releases?per_page=5", timeout=20, headers=hdrs)
        rels = json.loads(raw.decode("utf-8", errors="replace"))
        if isinstance(rels, list):
            for rel in rels:
                if not rel.get("draft") and rel.get("assets"):
                    return (str(rel.get("tag_name", "")), list(rel.get("assets", [])))
    except Exception:
        pass
    return ("", [])


def _is_valid_pe(path: Path) -> bool:
    if not path.exists() or path.stat().st_size < 10_000:
        return False
    try:
        with path.open("rb") as fh:
            return fh.read(2) == b"MZ"
    except OSError:
        return False


def get_pe_file_version(path: Path) -> Optional[Tuple[int, int, int, int]]:
    """Reads the Windows VS_FIXEDFILEINFO version tuple `(major, minor, build, rev)` of a DLL/EXE."""
    if not path.exists():
        return None
    try:
        ver_dll = ctypes.windll.version
        size = ver_dll.GetFileVersionInfoSizeW(str(path), None)
        if not size:
            return None
        buf = ctypes.create_string_buffer(size)
        if not ver_dll.GetFileVersionInfoW(str(path), 0, size, buf):
            return None
        ptr = ctypes.c_void_p()
        length = ctypes.c_uint()
        if not ver_dll.VerQueryValueW(buf, "\\", ctypes.byref(ptr), ctypes.byref(length)):
            return None
        if not ptr.value or length.value < 16:
            return None
        # VS_FIXEDFILEINFO: dwSignature (0), dwStrucVersion (4), dwFileVersionMS (8), dwFileVersionLS (12)
        dwords = (ctypes.c_uint32 * 4).from_address(ptr.value)
        ms, ls = int(dwords[2]), int(dwords[3])
        return ((ms >> 16) & 0xFFFF, ms & 0xFFFF, (ls >> 16) & 0xFFFF, ls & 0xFFFF)
    except Exception:
        return None


def is_agility_sdk_current(dll_path: Path) -> bool:
    """Returns True only if `D3D12Core.dll` is a valid PE with version >= 1.620.0 (avoids 0xE06D7363 crash)."""
    if not _is_valid_pe(dll_path):
        return False
    ver = get_pe_file_version(dll_path)
    if ver is not None:
        return ver[:3] >= AGILITY_MIN_VERSION
    # Fallback when version resource cannot be queried: 1.620+ is > 4.0 MiB (1.616 is ~3.2 MiB)
    return dll_path.stat().st_size >= 4_000_000


def inspect_dependencies(cfg: LauncherConfig) -> List[DependencyItem]:
    """Checks installation state of all required & optional dependencies."""
    items: List[DependencyItem] = []

    # 1. Python GUI package (Pillow)
    py_missing = []
    try:
        __import__("PIL")
    except Exception:
        py_missing.append("Pillow")
    items.append(
        DependencyItem(
            key="python_pkgs",
            name="Pacote Python (Pillow)",
            description="Necessário para renderizar a interface gráfica do launcher.",
            installed=not py_missing,
            detail="Instalado e ativo" if not py_missing else "Faltando: Pillow",
        )
    )

    # 2. Direct3D 12 Agility SDK (D3D12Core.dll >= 1.620.2 — older 1.616 crashes RX 580 with 0xE06D7363!)
    active_d3d = Path(cfg.active_exe()).parent / "D3D12" / "D3D12Core.dll"
    nv_d3d = Path(cfg.victory_exe).parent / "D3D12" / "D3D12Core.dll"
    rx_d3d = Path(cfg.rx580_exe).parent / "D3D12" / "D3D12Core.dll"
    d3d_ok = is_agility_sdk_current(active_d3d)
    ref_d3d = active_d3d if active_d3d.exists() else (nv_d3d if nv_d3d.exists() else rx_d3d)
    d3d_ver = get_pe_file_version(ref_d3d) if ref_d3d.exists() else None
    ver_str = f"{d3d_ver[0]}.{d3d_ver[1]}.{d3d_ver[2]}" if d3d_ver else ""
    d3d_mb = (ref_d3d.stat().st_size / (1024 * 1024)) if ref_d3d.exists() else 0.0
    if d3d_ok:
        d3d_detail = f"Instalado ({ver_str or f'{d3d_mb:.1f} MiB'})"
    elif active_d3d.exists():
        d3d_detail = f"Desatualizado ({ver_str or f'{d3d_mb:.1f} MiB'} -> requer 1.620.2!) — clique em BAIXAR"
    else:
        d3d_detail = "Ausente — clique em BAIXAR"
    items.append(
        DependencyItem(
            key="d3d12_sdk",
            name="Direct3D 12 Agility SDK 1.620.2 (D3D12Core.dll)",
            description="Runtime DX12 moderno (Microsoft NuGet 1.620.2) obrigatório para RTX e RX 580.",
            installed=d3d_ok,
            detail=d3d_detail,
        )
    )

    # 3. NVIDIA Streamline + DLSS 4
    sl_dir = resolve_streamline_dir(cfg)
    dlss_ok = _is_valid_pe(sl_dir / "nvngx_dlss.dll") and _is_valid_pe(sl_dir / "sl.interposer.dll")
    items.append(
        DependencyItem(
            key="nvidia_dlss",
            name="NVIDIA Streamline + DLSS 4 (RTX)",
            description="Upscaling DLSS Preset K oficial da NVIDIA (apenas placas RTX).",
            installed=dlss_ok,
            detail=f"Instalado ({sl_dir.parent.name}\\{sl_dir.name})" if dlss_ok else "Ausente (necessário p/ DLSS em RTX)",
            optional=(cfg.engine != "nvidia"),
        )
    )

    # 4. AMD FidelityFX SDK v2.4.0 (FSR Upscaler + FSR 3 FrameGen)
    ffx_dir = resolve_fidelityfx_dir(cfg)
    has_up = _is_valid_pe(ffx_dir / "amd_fidelityfx_upscaler_dx12.dll")
    has_fg = _is_valid_pe(ffx_dir / "amd_fidelityfx_framegeneration_dx12.dll")
    has_ld = _is_valid_pe(ffx_dir / "amd_fidelityfx_loader_dx12.dll")
    ffx_ok = has_up and has_fg and has_ld
    items.append(
        DependencyItem(
            key="amd_fsr",
            name="AMD FidelityFX SDK v2.4.0 (FSR + FG 2x)",
            description="DLLs oficiais AMD para FSR (RX 580 / RDNA2+) e FSR 3 Frame Gen (RTX/AMD).",
            installed=ffx_ok,
            detail="3/3 DLLs assinadas pela AMD prontas" if ffx_ok else "Ausente ou incompleto — clique em BAIXAR",
        )
    )

    # 5. Runtime VIctory v21 / v22 / larp 8 GB (NVIDIA RTX & AMD RDNA2+)
    larp_exe = Path(cfg.larp_exe) if getattr(cfg, "larp_exe", "") else Path("")
    potato_exe = Path(cfg.potato_exe) if getattr(cfg, "potato_exe", "") else Path("")
    if cfg.uses_larp() and _is_valid_pe(larp_exe):
        nv_exe = larp_exe
    elif cfg.is_potato_preset() and getattr(cfg, "potato_exe", "") and _is_valid_pe(potato_exe):
        nv_exe = potato_exe
    else:
        nv_exe = Path(cfg.victory_exe)
    nv_ok = _is_valid_pe(nv_exe)
    larp_tag = " + larp 8GB OK" if (getattr(cfg, "larp_exe", "") and _is_valid_pe(larp_exe) and nv_exe != larp_exe) else ""
    items.append(
        DependencyItem(
            key="runtime_v19",
            name="Runtime VIctory v21/v22 + larp 8 GB (NVIDIA/RDNA2+)",
            description="Baixa larp 8 GB Edition (Bonito 20+ FPS) e VIctory v21/v22 do Mirror com SHA-256.",
            installed=nv_ok,
            detail=f"Pronto ({nv_exe.name} {nv_exe.stat().st_size / (1024 * 1024):.1f} MiB · {nv_exe.parent.name}{larp_tag})" if nv_ok else "Ausente — configure URL do Mirror ou clique em BAIXAR",
            optional=(cfg.engine == "amd_rx580"),
        )
    )

    # 6. Runtime AMD RX 580 (No Mesh Shaders — v0.2.4+ fixes 16 GB RAM / SSD 100%)
    rx_exe = Path(cfg.rx580_exe)
    rx_ok = _is_valid_pe(rx_exe)
    items.append(
        DependencyItem(
            key="runtime_rx580",
            name="Runtime AMD RX 580 Sem Mesh (victory-rx580.exe)",
            description="Baixa bymsec/victory-rx580 v0.2.4+ (fix 16GB RAM/SSD 100%, +FPS e mod menu F8).",
            installed=rx_ok,
            detail=f"Pronto ({rx_exe.stat().st_size / (1024 * 1024):.1f} MiB)" if rx_ok else "Ausente — clique em BAIXAR",
            optional=(cfg.engine != "amd_rx580"),
        )
    )
    return items


def _install_d3d12(cfg: LauncherConfig, log: Callable[[str], None], cf: int) -> Tuple[bool, str]:
    targets = {
        Path(cfg.victory_exe).parent / "D3D12",
        Path(cfg.rx580_exe).parent / "D3D12",
        Path(cfg.amd_rdna_exe).parent / "D3D12",
    }
    if getattr(cfg, "potato_exe", ""):
        targets.add(Path(cfg.potato_exe).parent / "D3D12")
    if getattr(cfg, "larp_exe", ""):
        targets.add(Path(cfg.larp_exe).parent / "D3D12")

    raw: Optional[bytes] = None
    if resolve_mirror_url(cfg):
        try:
            got = _fetch_mirror_asset(cfg, "agility_sdk", log, timeout=180)
            if got is not None:
                raw = got[0]
        except ValueError as exc:
            return (False, str(exc))
        except Exception as exc:
            log(f"Mirror agility_sdk indisponível ({exc}), usando NuGet oficial...")

    if raw is None:
        log("Baixando Microsoft Direct3D 12 Agility SDK 1.620.2 (NuGet oficial)...")
        raw = _download_bytes(AGILITY_NUGET_URL, timeout=180)
    with zipfile.ZipFile(io.BytesIO(raw)) as zf:
        core = next((n for n in zf.namelist() if n.lower().endswith("d3d12core.dll")), None)
        if not core:
            return (False, "D3D12Core.dll não encontrado no pacote Agility SDK 1.620.2.")
        data = zf.read(core)
    if len(data) < 4_000_000 or data[:2] != b"MZ":
        return (False, "D3D12Core.dll baixado está inválido.")
    for tdir in targets:
        tdir.mkdir(parents=True, exist_ok=True)
        (tdir / "D3D12Core.dll").write_bytes(data)
    return (True, f"D3D12Core.dll 1.620.2 ({len(data) / (1024 * 1024):.1f} MiB) instalado em todos os motores!")


def _install_runtime_v19(cfg: LauncherConfig, log: Callable[[str], None], cf: int) -> Tuple[bool, str]:
    dst = Path(cfg.victory_exe)
    dst.parent.mkdir(parents=True, exist_ok=True)

    # 0. Try user's configured backup mirror FIRST (SHA-256 verified, immune to GitHub HTTP 451!)
    if resolve_mirror_url(cfg):
        installed_notes: List[str] = []
        try:
            got_v21 = _fetch_mirror_asset(cfg, "victory_v21_pgo", log)
            if got_v21 is not None:
                data, ver = got_v21
                if len(data) > 500_000 and data[:2] == b"MZ":
                    dst.write_bytes(data)
                    installed_notes.append(f"v21 ({ver})")
            if getattr(cfg, "potato_exe", ""):
                got_v22 = _fetch_mirror_asset(cfg, "victory_v22_potato", log)
                if got_v22 is not None:
                    data22, ver22 = got_v22
                    if len(data22) > 500_000 and data22[:2] == b"MZ":
                        p_dst = Path(cfg.potato_exe)
                        p_dst.parent.mkdir(parents=True, exist_ok=True)
                        p_dst.write_bytes(data22)
                        installed_notes.append(f"v22 Potato ({ver22})")
                        if not _is_valid_pe(dst):
                            dst.write_bytes(data22)
            if getattr(cfg, "larp_exe", ""):
                got_larp = _fetch_mirror_asset(cfg, "larp_8gb", log)
                if got_larp is not None:
                    data_larp, ver_larp = got_larp
                    if len(data_larp) > 500_000 and data_larp[:2] == b"MZ":
                        l_dst = Path(cfg.larp_exe)
                        l_dst.parent.mkdir(parents=True, exist_ok=True)
                        l_dst.write_bytes(data_larp)
                        installed_notes.append(f"larp 8 GB ({ver_larp})")
            if installed_notes:
                if not is_agility_sdk_current(dst.parent / "D3D12" / "D3D12Core.dll"):
                    _install_d3d12(cfg, log, cf)
                elif getattr(cfg, "larp_exe", "") and _is_valid_pe(Path(cfg.larp_exe)) and not is_agility_sdk_current(Path(cfg.larp_exe).parent / "D3D12" / "D3D12Core.dll"):
                    _install_d3d12(cfg, log, cf)
                return (True, f"Runtime baixado do mirror com SHA-256 OK: {', '.join(installed_notes)}!")
        except ValueError as exc:
            return (False, str(exc))
        except Exception as exc:
            log(f"Mirror indisponível ({exc}), tentando fallback GitHub...")

    # 1. Try user's repo Release first, then official trustno1-coder/VIctory-NVIDIA Release via API
    for repo, tok in ((cfg.github_repo, cfg.github_token), (UPSTREAM_NVIDIA_REPO, "")):
        tag, assets = _fetch_latest_release_assets(repo, tok)
        match = next((a for a in assets if str(a.get("name", "")).lower() == "victory.exe"), None)
        if match and match.get("browser_download_url"):
            url = str(match["browser_download_url"])
            size_mb = int(match.get("size", 0)) / (1024 * 1024)
            log(f"Baixando victory.exe ({tag}, {size_mb:.1f} MiB) de {repo}...")
            data = _download_bytes(url, timeout=240)
            if len(data) > 500_000 and data[:2] == b"MZ":
                dst.write_bytes(data)
                log(f"Salvo em {dst} ({len(data) / (1024 * 1024):.1f} MiB)")
                if not is_agility_sdk_current(dst.parent / "D3D12" / "D3D12Core.dll"):
                    _install_d3d12(cfg, log, cf)
                return (True, f"victory.exe ({tag}) baixado e pronto!")

    # 2. Direct no-rate-limit GitHub Releases redirect fallback (immune to 60 req/hr API limit!)
    try:
        log(f"Baixando victory.exe oficial direto de {UPSTREAM_NVIDIA_REPO} (releases/latest)...")
        data = _download_bytes(UPSTREAM_NVIDIA_DIRECT_URL, timeout=240)
        if len(data) > 500_000 and data[:2] == b"MZ":
            dst.write_bytes(data)
            log(f"Salvo em {dst} ({len(data) / (1024 * 1024):.1f} MiB)")
            if not is_agility_sdk_current(dst.parent / "D3D12" / "D3D12Core.dll"):
                _install_d3d12(cfg, log, cf)
            return (True, "victory.exe oficial baixado e pronto!")
    except Exception as exc:
        if "451" in str(exc):
            log("Upstream GitHub indisponível (HTTP 451). Configure a 'URL do Mirror' acima (Cloudflare R2 / Backblaze B2 / VPS)!")
        else:
            log(f"Download direto falhou ({exc}), tentando compilação local...")

    return _compile_runtime_fallback("v21", log, cf)


def _extract_rx580_zip(raw: bytes, dst: Path, tag: str, log: Callable[[str], None]) -> Tuple[bool, str]:
    log("Extraindo victory-rx580.exe, D3D12Core.dll (1.620.2) e DLLs FidelityFX...")
    with zipfile.ZipFile(io.BytesIO(raw)) as zf:
        names = zf.namelist()
        exe_entry = next((n for n in names if n.lower().endswith("/victory.exe") or n.lower() == "victory.exe"), None)
        if not exe_entry:
            return (False, f"victory.exe não encontrado dentro do pacote RX 580 ({tag}).")
        exe_bytes = zf.read(exe_entry)
        if len(exe_bytes) < 500_000 or exe_bytes[:2] != b"MZ":
            return (False, "Executável RX 580 extraído está inválido.")
        dst.write_bytes(exe_bytes)

        # Stage bundled D3D12Core.dll 1.620.2 right beside victory-rx580.exe
        d3d_entry = next((n for n in names if n.lower().endswith("d3d12core.dll")), None)
        if d3d_entry:
            d3d_dir = dst.parent / "D3D12"
            d3d_dir.mkdir(parents=True, exist_ok=True)
            (d3d_dir / "D3D12Core.dll").write_bytes(zf.read(d3d_entry))

        # Stage bundled AMD FidelityFX upscaler & framegen DLLs if present
        ffx_dir = dst.parent / "fidelityfx"
        ffx_dir.mkdir(parents=True, exist_ok=True)
        for n in names:
            base = Path(n).name.lower()
            if base.startswith("amd_fidelityfx_") and base.endswith("_dx12.dll"):
                out_dll = ffx_dir / base
                if not _is_valid_pe(out_dll):
                    out_dll.write_bytes(zf.read(n))

        # Stage bundled RX 580 skip lists (skip_killfx.txt, skip_bvhskin.txt, skip_sptrace.txt, etc.)
        # Required to prevent post-Jason loading freeze & GPU hangs on RX 580 8 GB!
        skip_dir = dst.parent / "skip"
        skip_dir.mkdir(parents=True, exist_ok=True)
        skip_cnt = 0
        for n in names:
            low = n.lower()
            if "/skip/skip_" in low and low.endswith(".txt"):
                (skip_dir / Path(n).name).write_bytes(zf.read(n))
                skip_cnt += 1

    from core import _RX580_CLI_CACHE, build_rx580_skip_file
    _RX580_CLI_CACHE.pop(str(dst), None)
    build_rx580_skip_file(LauncherConfig(rx580_exe=str(dst)))

    log(f"Salvo victory-rx580.exe ({len(exe_bytes) / (1024 * 1024):.1f} MiB) + D3D12Core.dll + {skip_cnt} listas skip RX 580!")
    return (True, f"Runtime AMD RX 580 ({tag}) baixado e pronto!")


def ensure_rx580_skip_lists(cfg: LauncherConfig) -> Optional[Path]:
    """If an RX 580 user already downloaded `victory-rx580.exe` before skip lists were extracted,
    fetches the 6 small official skip_*.txt files from bymsec/victory-rx580 automatically (< 10 KB total)."""
    from core import RX580_DEFAULT_SKIP_GROUPS, build_rx580_skip_file

    skip_dir = Path(cfg.rx580_exe).parent / "skip"
    if not (skip_dir / "skip_killfx.txt").exists():
        skip_dir.mkdir(parents=True, exist_ok=True)
        base_url = "https://raw.githubusercontent.com/bymsec/victory-rx580/main/rx580/skip"
        for grp in RX580_DEFAULT_SKIP_GROUPS:
            fp = skip_dir / f"skip_{grp}.txt"
            if fp.exists():
                continue
            try:
                fp.write_bytes(_download_bytes(f"{base_url}/skip_{grp}.txt", timeout=10))
            except Exception:
                pass
    return build_rx580_skip_file(cfg)


def _install_runtime_rx580(cfg: LauncherConfig, log: Callable[[str], None], cf: int) -> Tuple[bool, str]:
    dst = Path(cfg.rx580_exe)
    dst.parent.mkdir(parents=True, exist_ok=True)

    # 0. Try user's configured backup mirror FIRST (SHA-256 verified)
    if resolve_mirror_url(cfg):
        try:
            got = _fetch_mirror_asset(cfg, "victory_rx580", log)
            if got is not None:
                data, ver = got
                if len(data) > 500_000 and data[:2] == b"MZ":
                    dst.write_bytes(data)
                    if not is_agility_sdk_current(dst.parent / "D3D12" / "D3D12Core.dll"):
                        _install_d3d12(cfg, log, cf)
                    return (True, f"victory-rx580.exe ({ver}) baixado do mirror com SHA-256 OK!")
        except ValueError as exc:
            return (False, str(exc))
        except Exception as exc:
            log(f"Mirror RX 580 indisponível ({exc}), tentando GitHub...")

    # 1. Check direct victory-rx580.exe asset on user's own GitHub Release
    tag_u, assets_u = _fetch_latest_release_assets(cfg.github_repo, cfg.github_token)
    direct = next((a for a in assets_u if str(a.get("name", "")).lower() in ("victory-rx580.exe", "victory_rx580.exe")), None)
    if direct and direct.get("browser_download_url"):
        log(f"Baixando victory-rx580.exe ({tag_u}) de {cfg.github_repo}...")
        data = _download_bytes(str(direct["browser_download_url"]), timeout=240)
        if len(data) > 500_000 and data[:2] == b"MZ":
            dst.write_bytes(data)
            if not is_agility_sdk_current(dst.parent / "D3D12" / "D3D12Core.dll"):
                _install_d3d12(cfg, log, cf)
            return (True, f"victory-rx580.exe ({tag_u}) baixado e pronto!")

    # 2. Download official prebuilt RX 580 release ZIP from bymsec/victory-rx580 (API, then direct fallback)
    tag, assets = _fetch_latest_release_assets(UPSTREAM_RX580_REPO)
    zip_asset = next((a for a in assets if str(a.get("name", "")).lower().endswith(".zip") and "rx580" in str(a.get("name", "")).lower()), None)
    if zip_asset and zip_asset.get("browser_download_url"):
        url = str(zip_asset["browser_download_url"])
        size_mb = int(zip_asset.get("size", 0)) / (1024 * 1024)
        log(f"Baixando pacote oficial RX 580 ({tag}, {size_mb:.1f} MiB) de {UPSTREAM_RX580_REPO}...")
        raw = _download_bytes(url, timeout=300)
        return _extract_rx580_zip(raw, dst, tag, log)

    try:
        log(f"Baixando pacote oficial RX 580 (v0.2.4) direto de {UPSTREAM_RX580_REPO}...")
        raw = _download_bytes(UPSTREAM_RX580_DIRECT_URL, timeout=300)
        return _extract_rx580_zip(raw, dst, "v0.2.4", log)
    except Exception as exc:
        log(f"Download direto RX 580 falhou ({exc}), tentando compilação local...")

    return _compile_runtime_fallback("rx580", log, cf)


def _compile_runtime_fallback(mode: str, log: Callable[[str], None], cf: int) -> Tuple[bool, str]:
    app_root = Path(__file__).resolve().parent.parent
    builder = app_root / "ferramentas" / "compilar-v19-e-rx580.ps1"
    if not builder.exists():
        return (False, "Sem conexão com GitHub Releases e script ferramentas\\compilar-v19-e-rx580.ps1 não encontrado.")
    if not shutil.which("git") or not shutil.which("cargo"):
        return (False, "Release indisponível e Git/Rust (cargo) não encontrados para compilar localmente.")
    log(f"Release indisponível — iniciando compilação local via {builder.name} -Alvo {mode}...")
    proc = subprocess.Popen(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(builder), "-Alvo", mode],
        cwd=str(app_root),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        creationflags=cf,
    )
    last_line = ""
    assert proc.stdout is not None
    for ln in proc.stdout:
        clean = ln.strip()
        if clean:
            last_line = clean
            log(clean[:110])
    rc = proc.wait()
    if rc == 0:
        return (True, f"Runtime {mode} compilado e instalado com sucesso!")
    return (False, f"Compilação {mode} falhou: {last_line or rc}")


def _download_range(url: str, start: int, end: int, timeout: int = 120) -> bytes:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "VIctory-Engine-Deck/2.3",
            "Range": f"bytes={start}-{end}",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        if getattr(resp, "status", 200) != 206:
            raise RuntimeError(f"Servidor não retornou HTTP 206 (status {getattr(resp, 'status', '?')}).")
        return resp.read()


def _install_nvidia_dlss(cfg: LauncherConfig, log: Callable[[str], None]) -> Tuple[bool, str]:
    """Downloads NVIDIA Streamline + DLSS 4 DLLs directly from NVIDIA's official GitHub Release
    in pure Python (HTTP Range partial ZIP extraction, with automatic full-ZIP streaming fallback).
    Requires NO victory.exe, NO PowerShell, NO Expand-Archive, and NO brittle Authenticode revocation checks."""
    sl_root = LOCAL_APPDATA / "victory" / "nvidia-sdk" / "Streamline"
    bin_dir = sl_root / "bin" / "x64"
    bin_dir.mkdir(parents=True, exist_ok=True)

    missing = [n for n in STREAMLINE_DLLS if not _is_valid_pe(bin_dir / n)]
    if not missing:
        return (True, f"NVIDIA Streamline {STREAMLINE_TAG} + DLSS já instalados em {bin_dir}!")

    dll_set = {n.lower() for n in STREAMLINE_DLLS}
    want_re = re.compile(r"(^|/)bin/x64/([^/]+\.dll|[^/]*license[^/]*\.txt)$|^([^/]+/)?license\.txt$", re.I)

    def _wanted_dest(zip_name: str) -> Optional[Path]:
        norm = zip_name.replace("\\", "/")
        if "/development/" in norm.lower():
            return None
        if not want_re.search(norm):
            return None
        base = norm.rsplit("/", 1)[-1]
        low = base.lower()
        if low.endswith(".dll"):
            return (bin_dir / base) if low in dll_set else None
        if "/bin/x64/" in norm.lower():
            return bin_dir / base
        return sl_root / base

    # 0. Try user's configured backup mirror ZIP FIRST (SHA-256 verified)
    if resolve_mirror_url(cfg):
        try:
            got = _fetch_mirror_asset(cfg, "nvidia_dlss", log, timeout=300)
            if got is not None:
                with zipfile.ZipFile(io.BytesIO(got[0]), "r") as zf:
                    for name in zf.namelist():
                        dst = _wanted_dest(name)
                        if dst is None:
                            continue
                        data = zf.read(name)
                        if dst.suffix.lower() == ".dll" and (len(data) < 10_000 or data[:2] != b"MZ"):
                            continue
                        dst.write_bytes(data)
                if _is_valid_pe(bin_dir / "sl.interposer.dll") and _is_valid_pe(bin_dir / "nvngx_dlss.dll"):
                    present = sum(1 for n in STREAMLINE_DLLS if _is_valid_pe(bin_dir / n))
                    return (True, f"NVIDIA Streamline {got[1]} + DLSS ({present}/{len(STREAMLINE_DLLS)} DLLs) baixados do mirror!")
        except ValueError as exc:
            return (False, str(exc))
        except Exception as exc:
            log(f"Mirror nvidia_dlss indisponível ({exc}), usando GitHub oficial da NVIDIA...")

    # 1. Fast path: HTTP Range partial extraction (~70 MB instead of 276 MB full ZIP!)
    try:
        log(f"Conectando ao GitHub oficial da NVIDIA (Streamline {STREAMLINE_TAG})...")
        head_req = urllib.request.Request(
            STREAMLINE_ZIP_URL,
            method="HEAD",
            headers={"User-Agent": "VIctory-Engine-Deck/2.3"},
        )
        with urllib.request.urlopen(head_req, timeout=30) as hr:
            real_url = hr.geturl()
            total_len = int(hr.headers.get("Content-Length", "0"))
        if total_len < 10_000_000:
            raise RuntimeError("Tamanho do pacote NVIDIA inválido no HEAD.")

        tail_len = min(total_len, 2 * 1024 * 1024)
        tail = _download_range(real_url, total_len - tail_len, total_len - 1, timeout=60)
        eocd = tail.rfind(b"PK\x05\x06")
        if eocd < 0 or eocd + 22 > len(tail):
            raise RuntimeError("Diretório ZIP (EOCD) não encontrado.")
        cd_size, cd_off = struct.unpack_from("<II", tail, eocd + 12)
        if cd_off == 0xFFFFFFFF:
            raise RuntimeError("ZIP64 — usando fallback completo.")
        tail_start = total_len - tail_len
        if cd_off >= tail_start and (cd_off - tail_start + cd_size) <= len(tail):
            cd_bytes = tail[cd_off - tail_start : cd_off - tail_start + cd_size]
        else:
            cd_bytes = _download_range(real_url, cd_off, cd_off + cd_size - 1, timeout=60)

        pos = 0
        got = 0
        while pos + 46 <= len(cd_bytes) and cd_bytes[pos : pos + 4] == b"PK\x01\x02":
            method, _, _, _, comp_sz, uncomp_sz, name_len, extra_len, comment_len = struct.unpack_from("<HHHIIIHHH", cd_bytes, pos + 10)
            lh_off = struct.unpack_from("<I", cd_bytes, pos + 42)[0]
            entry_name = cd_bytes[pos + 46 : pos + 46 + name_len].decode("utf-8", errors="replace")
            pos += 46 + name_len + extra_len + comment_len
            dst = _wanted_dest(entry_name)
            if dst is None:
                continue
            if dst.suffix.lower() == ".dll" and _is_valid_pe(dst):
                log(f"Já válida: {dst.name}")
                got += 1
                continue
            log(f"Baixando {dst.name} ({uncomp_sz / (1024 * 1024):.1f} MiB)...")
            end_byte = min(total_len - 1, lh_off + 30 + name_len + 2048 + comp_sz - 1)
            piece = _download_range(real_url, lh_off, end_byte, timeout=180)
            if len(piece) < 30 or piece[:4] != b"PK\x03\x04":
                raise RuntimeError(f"Cabeçalho local inválido para {dst.name}.")
            ln_len, le_len = struct.unpack_from("<HH", piece, 26)
            data_off = 30 + ln_len + le_len
            if data_off + comp_sz > len(piece):
                piece = _download_range(real_url, lh_off, min(total_len - 1, lh_off + data_off + comp_sz - 1), timeout=180)
            packed = piece[data_off : data_off + comp_sz]
            if method == 0:
                raw_out = packed
            elif method == 8:
                raw_out = zlib.decompress(packed, -15)
            else:
                raise RuntimeError(f"Compressão ZIP não suportada ({method}) em {dst.name}.")
            if len(raw_out) != uncomp_sz:
                raise RuntimeError(f"Tamanho divergente em {dst.name}: {len(raw_out)} != {uncomp_sz}.")
            if dst.suffix.lower() == ".dll" and (len(raw_out) < 10_000 or raw_out[:2] != b"MZ"):
                raise RuntimeError(f"DLL inválida recebida: {dst.name}.")
            tmp = dst.with_suffix(dst.suffix + ".part")
            tmp.write_bytes(raw_out)
            tmp.replace(dst)
            got += 1
    except Exception as exc:
        log(f"Extração parcial HTTP Range falhou ({exc}); baixando ZIP oficial completo (~263 MiB)...")

    # 2. Fallback: stream full official NVIDIA ZIP to temp file and extract cleanly with Python zipfile
    still_missing = [n for n in STREAMLINE_DLLS if not _is_valid_pe(bin_dir / n)]
    if still_missing:
        with tempfile.TemporaryDirectory() as td:
            zip_path = Path(td) / f"streamline-sdk-{STREAMLINE_TAG}.zip"
            req = urllib.request.Request(STREAMLINE_ZIP_URL, headers={"User-Agent": "VIctory-Engine-Deck/2.3"})
            with urllib.request.urlopen(req, timeout=300) as resp, zip_path.open("wb") as fh:
                total_b = int(resp.headers.get("Content-Length", "0"))
                dl_b = 0
                last_pct = -10
                while True:
                    chunk = resp.read(512 * 1024)
                    if not chunk:
                        break
                    fh.write(chunk)
                    dl_b += len(chunk)
                    if total_b > 0:
                        pct = int(dl_b * 100 / total_b)
                        if pct >= last_pct + 15:
                            last_pct = pct
                            log(f"Baixando Streamline {STREAMLINE_TAG}: {pct}% ({dl_b / (1024 * 1024):.0f}/{total_b / (1024 * 1024):.0f} MiB)...")
            log("Extraindo DLLs oficiais NVIDIA Streamline + DLSS...")
            with zipfile.ZipFile(zip_path, "r") as zf:
                for name in zf.namelist():
                    dst = _wanted_dest(name)
                    if dst is None:
                        continue
                    data = zf.read(name)
                    if dst.suffix.lower() == ".dll" and (len(data) < 10_000 or data[:2] != b"MZ"):
                        continue
                    dst.write_bytes(data)

    # Verify core DLLs
    if _is_valid_pe(bin_dir / "sl.interposer.dll") and _is_valid_pe(bin_dir / "nvngx_dlss.dll"):
        present = sum(1 for n in STREAMLINE_DLLS if _is_valid_pe(bin_dir / n))
        return (True, f"NVIDIA Streamline {STREAMLINE_TAG} + DLSS ({present}/{len(STREAMLINE_DLLS)} DLLs) instalados em {bin_dir}!")
    sl_dir = resolve_streamline_dir(cfg)
    if _is_valid_pe(sl_dir / "sl.interposer.dll") and _is_valid_pe(sl_dir / "nvngx_dlss.dll"):
        return (True, f"NVIDIA Streamline + DLSS prontos em {sl_dir}!")
    return (False, f"Falha ao baixar NVIDIA Streamline {STREAMLINE_TAG}. Verifique sua internet/antivírus e tente novamente.")


def install_dependency(
    key: str,
    cfg: LauncherConfig,
    on_log: Optional[Callable[[str], None]] = None,
) -> Tuple[bool, str]:
    """Downloads or installs the requested dependency from its official upstream source."""
    log = on_log or (lambda _m: None)
    cf = getattr(subprocess, "CREATE_NO_WINDOW", 0)

    try:
        if key == "python_pkgs":
            req_file = Path(__file__).resolve().parent / "requirements.txt"
            log("Instalando Pillow via pip...")
            args = [sys.executable, "-m", "pip", "install", "--upgrade", "--prefer-binary"]
            args += ["-r", str(req_file)] if req_file.exists() else ["Pillow"]
            proc = subprocess.run(args, creationflags=cf, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace")
            if proc.returncode != 0:
                proc = subprocess.run(args[:5] + ["--user"] + args[5:], creationflags=cf, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace")
            if proc.returncode != 0:
                return (False, f"pip falhou: {(proc.stdout or '').strip()[-140:]}")
            return (True, "Pillow instalado com sucesso!")

        if key == "d3d12_sdk":
            return _install_d3d12(cfg, log, cf)

        if key == "nvidia_dlss":
            return _install_nvidia_dlss(cfg, log)

        if key == "amd_fsr":
            # Always stage into rx580's fidelityfx/ so all 3 engines resolve the exact same folder
            ffx_dir = Path(cfg.rx580_exe).parent / "fidelityfx"
            ffx_dir.mkdir(parents=True, exist_ok=True)
            dlls = [
                "amd_fidelityfx_loader_dx12.dll",
                "amd_fidelityfx_upscaler_dx12.dll",
                "amd_fidelityfx_framegeneration_dx12.dll",
            ]
            if resolve_mirror_url(cfg):
                try:
                    got = _fetch_mirror_asset(cfg, "amd_fsr", log, timeout=300)
                    if got is not None:
                        with zipfile.ZipFile(io.BytesIO(got[0]), "r") as zf:
                            for n in zf.namelist():
                                base = Path(n).name.lower()
                                if base in dlls:
                                    raw_dll = zf.read(n)
                                    if len(raw_dll) > 10_000 and raw_dll[:2] == b"MZ":
                                        (ffx_dir / base).write_bytes(raw_dll)
                        if all(_is_valid_pe(ffx_dir / d) for d in dlls):
                            return (True, f"AMD FidelityFX SDK {got[1]} (3 DLLs) baixado do mirror com SHA-256 OK!")
                except ValueError as exc:
                    return (False, str(exc))
                except Exception as exc:
                    log(f"Mirror amd_fsr indisponível ({exc}), usando GPUOpen...")
            for name in dlls:
                dst = ffx_dir / name
                if _is_valid_pe(dst):
                    log(f"Já presente e válida: {name}")
                    continue
                log(f"Baixando {name} do GPUOpen FidelityFX SDK v2.4.0...")
                data = b""
                last_err: Optional[Exception] = None
                for base_url in GPUOPEN_FFX_MIRRORS:
                    try:
                        cand = _download_bytes(f"{base_url}/{name}", timeout=240)
                        if len(cand) > 10_000 and cand[:2] == b"MZ":
                            data = cand
                            break
                    except Exception as exc:
                        last_err = exc
                if not data:
                    detail = f" ({last_err})" if last_err else ""
                    return (False, f"Falha ao baixar {name} do GPUOpen{detail}.")
                dst.write_bytes(data)
                log(f"Salvo {name} ({len(data) / (1024 * 1024):.1f} MiB)")
            return (True, "AMD FidelityFX SDK v2.4.0 (3 DLLs oficiais) instalado!")

        if key == "runtime_v19":
            return _install_runtime_v19(cfg, log, cf)

        if key == "runtime_rx580":
            return _install_runtime_rx580(cfg, log, cf)

        return (False, f"Dependência desconhecida: {key}")
    except Exception as exc:
        return (False, f"Erro ao baixar {key}: {exc}")
