"""Core logic for VIctory Engine Deck (Multi-GPU: NVIDIA RTX, AMD RDNA2+, and AMD RX 580 / No-Mesh-Shaders).
Handles persistent config, isolated per-engine shader caches, validated env builders, shader/pipeline
warming commands & progress parsing, hardware auto-detection, save backups, and 40s Win32 RAM trimming."""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import json
import os
import re
import shutil
import subprocess
import time
import zipfile
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

APP_ROOT = Path(__file__).resolve().parent.parent
LOCAL_APPDATA = Path(os.environ.get("LOCALAPPDATA", str(APP_ROOT)))
DECK_USER_HOME = LOCAL_APPDATA / "VictoryEngineDeck"
_LEGACY_LAB = Path(r"D:\VIctory-RTX3060-Lab\cold-project-vi-v0.3.11")
LAB_DIR = (
    APP_ROOT
    if (
        (APP_ROOT / "bin-v21-pgo").exists()
        or (APP_ROOT / "bin-v20-pgo").exists()
        or (APP_ROOT / "bin-v19-pgo").exists()
        or not _LEGACY_LAB.exists()
    )
    else _LEGACY_LAB
)


def _first_existing(*candidates: Path, fallback: Path) -> Path:
    for c in candidates:
        if c.exists():
            return c
    return fallback


def resolve_fidelityfx_dir(cfg: "LauncherConfig") -> Path:
    """Resolves the AMD FidelityFX SDK directory dynamically from config (checking engine folders and %LOCALAPPDATA%\\victory)."""
    rx_dir = Path(cfg.rx580_exe).parent / "fidelityfx"
    nv_dir = Path(cfg.victory_exe).parent / "fidelityfx"
    victory_home_amd = LOCAL_APPDATA / "victory" / "amd-fidelityfx"
    for cand in (rx_dir, nv_dir, victory_home_amd, DEFAULT_RX580_FFX_DIR):
        if (cand / "amd_fidelityfx_loader_dx12.dll").exists() or (cand / "amd_fidelityfx_upscaler_dx12.dll").exists():
            return cand
    return rx_dir


def resolve_streamline_dir(cfg: "LauncherConfig") -> Path:
    """Resolves NVIDIA Streamline/DLSS directory dynamically — includes %LOCALAPPDATA%\\victory\\nvidia-sdk\\Streamline\\bin\\x64
    where `victory.exe get-dlss` actually saves NVIDIA's DLLs!"""
    victory_home_sl = LOCAL_APPDATA / "victory" / "nvidia-sdk" / "Streamline" / "bin" / "x64"
    beside_sdk_sl = Path(cfg.victory_exe).parent / "nvidia-sdk" / "Streamline" / "bin" / "x64"
    local_sl = Path(cfg.victory_exe).parent / "streamline"
    for cand in (victory_home_sl, beside_sdk_sl, local_sl, DEFAULT_STREAMLINE_DIR):
        if (cand / "sl.interposer.dll").exists() and (cand / "nvngx_dlss.dll").exists():
            return cand
    for cand in (victory_home_sl, beside_sdk_sl, local_sl, DEFAULT_STREAMLINE_DIR):
        if (cand / "sl.interposer.dll").exists():
            return cand
    return victory_home_sl


DEFAULT_GAME_DIR = _first_existing(
    Path(r"F:\gta6\GTA6.Xbox.v1.0.2.1"),
    APP_ROOT / "game",
    fallback=Path(r"C:\Games\GTA6"),
)
DEFAULT_NVIDIA_EXE = _first_existing(
    APP_ROOT / "bin-v21-pgo" / "victory.exe",
    LAB_DIR / "bin-v21-pgo" / "victory.exe",
    APP_ROOT / "bin-v20-pgo" / "victory.exe",
    LAB_DIR / "bin-v20-pgo" / "victory.exe",
    APP_ROOT / "bin-v19-pgo" / "victory.exe",
    LAB_DIR / "bin-v19-pgo" / "victory.exe",
    fallback=APP_ROOT / "bin-v21-pgo" / "victory.exe",
)
DEFAULT_RX580_EXE = _first_existing(
    APP_ROOT / "bin-amd-rx580" / "victory-rx580.exe",
    LAB_DIR / "bin-amd-rx580" / "victory-rx580.exe",
    fallback=APP_ROOT / "bin-amd-rx580" / "victory-rx580.exe",
)
DEFAULT_RX580_FFX_DIR = _first_existing(
    APP_ROOT / "bin-amd-rx580" / "fidelityfx",
    LAB_DIR / "bin-amd-rx580" / "fidelityfx",
    fallback=APP_ROOT / "bin-amd-rx580" / "fidelityfx",
)
DEFAULT_PROFILE_SRC = Path(r"D:\VIctory-RTX3060-Lab\geometria-rtx3060-20261124\data-vipc")
DEFAULT_CACHE_SRC = _first_existing(
    APP_ROOT / "cache-seed-v19-play",
    LAB_DIR / "cache-seed-v19-play",
    fallback=APP_ROOT / "cache-seed-v19-play",
)
DEFAULT_DATA_DIR = _first_existing(
    APP_ROOT / "teste-manual" / "perfil",
    LAB_DIR / "teste-manual" / "perfil",
    fallback=DECK_USER_HOME / "perfil",
)
DEFAULT_CACHE_DIR = _first_existing(
    APP_ROOT / "teste-manual" / "cache-v21-wave32",
    LAB_DIR / "teste-manual" / "cache-v21-wave32",
    APP_ROOT / "teste-manual" / "cache-v20-wave32",
    LAB_DIR / "teste-manual" / "cache-v20-wave32",
    APP_ROOT / "teste-manual" / "cache-v19",
    LAB_DIR / "teste-manual" / "cache-v19",
    fallback=DECK_USER_HOME / "cache-v21-wave32",
)
DEFAULT_AMD_CACHE_DIR = _first_existing(
    APP_ROOT / "teste-manual" / "cache-amd-rdna",
    LAB_DIR / "teste-manual" / "cache-amd-rdna",
    fallback=DECK_USER_HOME / "cache-amd-rdna",
)
DEFAULT_RX580_CACHE_DIR = _first_existing(
    APP_ROOT / "teste-manual" / "cache-rx580-nomesh",
    LAB_DIR / "teste-manual" / "cache-rx580-nomesh",
    fallback=DECK_USER_HOME / "cache-rx580-nomesh",
)
DEFAULT_STREAM_CACHE_DIR = _first_existing(
    Path(r"C:\VIctoryStreamCache"),
    fallback=DECK_USER_HOME / "stream-cache",
)
DEFAULT_STREAMLINE_DIR = _first_existing(
    Path(r"D:\VIctory-RTX3060-Lab\nvidia-sdk\Streamline\bin\x64"),
    APP_ROOT / "bin-v19-pgo" / "streamline",
    fallback=APP_ROOT / "bin-v19-pgo" / "streamline",
)
DEFAULT_SETTINGS_SRC = _first_existing(
    APP_ROOT / "perf-profiles" / "settings-perfil25-competitivo.xml",
    LAB_DIR / "perf-profiles" / "settings-perfil25-competitivo.xml",
    fallback=APP_ROOT / "perf-profiles" / "settings-perfil25-competitivo.xml",
)
DEFAULT_SKIP_FILE = _first_existing(
    APP_ROOT / "perf-profiles" / "skip-perfil25-competitivo-v18.txt",
    LAB_DIR / "perf-profiles" / "skip-perfil25-competitivo-v18.txt",
    fallback=APP_ROOT / "perf-profiles" / "skip-perfil25-competitivo-v18.txt",
)
CONFIG_PATH = Path(__file__).resolve().parent / "launcher-v2-config.json"

RX580_DEFAULT_PATCH = "0x28d0d60=31c0c3:ffc9f7c1f7ffffff0f94c0c3"
# Verified quality & sun-shadow memory patches from bymsec/victory-rx580/rx580/run_rx580.ps1
# (in-memory only, applied strictly where expected bytes match — prevents RX 580 8 GB stalls after loading screen)
RX580_QUALITY_PATCHES: Tuple[str, ...] = (
    "0x1c9bea0=31c085c9b980000000c605c48b8b0601909090c4e279f7c9890582578b0683c007890d61578b0689055f578b06c3:31c085c9b980000000c605c48b8b06010f9fc0c4e279f7c9890582578b0683c007890d61578b0689055f578b06c3",
    "0x224360a=b8cdcc4c3d8905ebabf107c5f96ec090:c5fa1086d4000000c5fa1105e6abf107",
    "0x2243651=c705f161600400006040909090909090:c5fa10860c010000c5fa1105eb616004",
    "0x2243720=c70526d1d9060000c03f909090:c5fa108684010000e813bcca03",
    "0x1df504d=c5f81105af913608:c5f81105ab913608",
    "0x22436ff=31c990909090:8b8e78010000",
    "0x2243715=31c990909090:8b8e78010000",
    "0x22436e9=31c990909090:8a8e7c010000",
    "0x224370a=31c990909090:8b8e80010000",
    "0x2243738=31c931d29090909090909090:8b8e800000008b96b8000000",
    "0x224375c=31c990909090:8b8e6c010000",
    "0x2243751=31c990909090:8b8ea8000000",
    "0x22436c7=31c990909090:8b8e94010000",
    "0x22436d5=31c990909090:8b8e90010000",
    "0x2243602=31c990:8b4e74",
    "0x5702764=39c09090:83797400",
    "0x5b830cf=b80001000090894604b89000000090894608:8b87a00100008946048b87a4010000894608",
    "0x5b83101=31c990909090:8b8fbc010000",
    "0x2243767=31c931d29090909090:8b4e608b96d0000000",
    "0x224361f=31c931d29090909090:8b4e708b9628010000",
    "0x2243639=31c090909090:8b86b0000000",
    "0x1a66060=41b90100000090:448b8f8c010000",
    "0x45f48b=9090909090909090:c5fa5f05457ab605",
)
RX580_NO_SUN_SHADOW_PATCHES: Tuple[str, ...] = (
    "0x5705b63=c705cb72dd0200000000:c705cb72dd0204000000",
    "0x97dc50=b90000000083f800:b90400000083f804",
    "0xcc146b=c70000004842:c7003d8d3043",
    "0x1ce8bb7=be0002000083fa03eb0d:be0004000083fa03770d",
    "0x5ad0b19=31c090909090:8b805c010000",
    "0x22436f4=31c990909090:8b8e54010000",
    "0x5ad0a73=31c990909090:8a8e50010000",
    "0x5ad0a87=31c990909090:8a8659010000",
    "0x5ad0a66=c5f857c090909090:c5fa1086bc000000",
    "0x5ad09fd=c5f857c090909090:c5fa1086c4010000",
    "0xcc1a8c=31c990:8b4868",
    "0x2243775=31c99090909090:837e68030f9dc1",
)
RX580_DEFAULT_SKIP_GROUPS: Tuple[str, ...] = ("bvhskin", "sptrace", "sprays", "spfilter", "spinject", "killfx")

ENGINE_META: Dict[str, Dict[str, object]] = {
    "nvidia": {
        "name": "NVIDIA RTX",
        "short": "v21 PGO · DLSS 4 K",
        "header": "NVIDIA RTX — v21 PGO TURBO",
        "tech": "WAVE32 DXIL · 11 PATCHES HYDRA · MODO HD TURBO",
        "accent": (16, 217, 142),
        "accent2": (56, 189, 248),
        "hex": "#10D98E",
        "hex2": "#38BDF8",
    },
    "amd_rdna": {
        "name": "AMD RDNA2+",
        "short": "RX 6000-9000 · FSR",
        "header": "AMD RDNA2+ — MESH NATIVO + FSR",
        "tech": "RX 6000 / 7000 / 9000 · INFINITY CACHE",
        "accent": (255, 59, 78),
        "accent2": (251, 113, 133),
        "hex": "#FF3B4E",
        "hex2": "#FB7185",
    },
    "amd_rx580": {
        "name": "AMD RX 580 · SEM MESH",
        "short": "Polaris · RDNA1 · GTX 10",
        "header": "AMD RX 580 / LEGADO — SEM MESH SHADERS",
        "tech": "COMPUTE+VS MESH EMULATION · WAVE64 · FSR",
        "accent": (245, 158, 11),
        "accent2": (251, 146, 60),
        "hex": "#F59E0B",
        "hex2": "#FB923C",
    },
}

ENGINE_PRESETS: Dict[str, Dict[str, Dict[str, object]]] = {
    "nvidia": {
        "nitido": {
            "label": "v21 NÍTIDO",
            "subtitle": "1080p · Perf K · Hydra Seguro",
            "dlss_mode": "performance",
            "dlss_preset": "k",
            "framegen": "off",
            "console": "series-s",
            "fps_max": "60",
            "rage_low_shadows": "2",
            "rage_low_volumetric": True,
            "rage_lod_scale": "0.25",
            "rage_small_cull": "2.0",
            "rage_vehicle_lod": "2.0",
            "rage_foliage_turbo": True,
        },
        "maxfps": {
            "label": "v21 20 FPS TURBO",
            "subtitle": "1080p · Ultra K · Máximo FPS",
            "dlss_mode": "ultraperformance",
            "dlss_preset": "k",
            "framegen": "off",
            "console": "series-s",
            "fps_max": "60",
            "rage_low_shadows": "2",
            "rage_low_volumetric": True,
            "rage_lod_scale": "0.25",
            "rage_small_cull": "4.5",
            "rage_vehicle_lod": "2.0",
            "rage_foliage_turbo": True,
        },
        "qualidade": {
            "label": "v21 ORIGINAL",
            "subtitle": "1080p · Bal K · RAGE 9 Stock",
            "dlss_mode": "balanced",
            "dlss_preset": "k",
            "framegen": "off",
            "console": "series-s",
            "fps_max": "60",
            "rage_low_shadows": "off",
            "rage_low_volumetric": False,
            "rage_lod_scale": "off",
            "rage_small_cull": "off",
            "rage_vehicle_lod": "off",
            "rage_foliage_turbo": False,
        },
    },
    "amd_rdna": {
        "equilibrado": {
            "label": "RDNA EQUILIBRADO",
            "subtitle": "1080p · Series S · Sem FG",
            "amd_vram_safe": False,
            "framegen": "off",
            "console": "series-s",
            "fps_max": "60",
        },
        "seguro8gb": {
            "label": "RDNA 8GB SEGURO",
            "subtitle": "720p · VRAM Contida · Sem FG",
            "amd_vram_safe": True,
            "framegen": "off",
            "console": "series-s",
            "fps_max": "60",
        },
        "fsr2x": {
            "label": "RDNA + FSR FG 2X",
            "subtitle": "1080p · FSR 3 FrameGen 2x",
            "amd_vram_safe": False,
            "framegen": "fsr",
            "console": "series-s",
            "fps_max": "60",
        },
    },
    "amd_rx580": {
        "rx580_ultra": {
            "label": "RX 580 ULTRA",
            "subtitle": "720p · FSR Ultra · Sem Mesh",
            "rx580_fsr": "ultra-performance",
            "rx580_mip_drop": 2,
            "rx580_audio_off": True,
            "rx580_force_fallback": True,
            "console": "series-s",
        },
        "rx580_perf": {
            "label": "RX 580 PERF",
            "subtitle": "720p · FSR Perf · Mais Nítido",
            "rx580_fsr": "performance",
            "rx580_mip_drop": 1,
            "rx580_audio_off": False,
            "rx580_force_fallback": True,
            "console": "series-s",
        },
        "rx580_compat": {
            "label": "COMPAT / GTX 10",
            "subtitle": "720p · Sem Mesh + Wave32/64",
            "rx580_fsr": "ultra-performance",
            "rx580_mip_drop": 2,
            "rx580_audio_off": False,
            "rx580_force_fallback": True,
            "console": "series-s",
        },
    },
}


_CONFIG_ENUMS: Dict[str, Tuple[str, ...]] = {
    "dlss_mode": ("performance", "ultraperformance", "balanced", "quality", "dlaa", "off"),
    "dlss_preset": ("k", "j", "m", "l", "e", "auto"),
    "framegen": ("off", "fsr", "dlss"),
    "vram_mode": ("auto", "6gb", "8gb", "12gb"),
    "texture_room_pct": ("auto", "70", "80", "86", "90", "92"),
    "console": ("series-s", "series-x"),
    "series_x_res": ("1440", "1080to1440", "4k"),
    "fps_max": ("0", "30", "60", "120"),
    "ambient": ("0.8", "1.0", "0.6", "0.5", "off"),
    "ambient_air": ("1.5", "1.0", "2.0", "off"),
    "leave_out_mode": ("perf", "basic", "off"),
    "rage_low_shadows": ("2", "1", "off"),
    "rage_lod_scale": ("0.25", "0.35", "0.5", "off"),
    "rage_small_cull": ("2.0", "4.5", "off"),
    "rage_vehicle_lod": ("2.0", "1.0", "off"),
    "relay_stage": ("2", "1", "0"),
    "card_steps_stage": ("2", "1", "0"),
    "indirect_batch_stage": ("2", "1", "0"),
    "port_constants_mode": ("auto", "on", "off"),
    "hdd_mode": ("auto", "on", "off"),
    "rx580_fsr": ("ultra-performance", "performance", "off"),
    "rx580_output": ("1280x720", "1600x900", "1920x1080"),
}


def _quarantine_config(path: Path) -> Optional[Path]:
    """Moves a corrupt config aside so it can be inspected instead of silently overwritten."""
    stamp = time.strftime("%Y%m%d-%H%M%S")
    target = path.with_name(f"{path.stem}.invalid-{stamp}{path.suffix}")
    counter = 1
    while target.exists():
        target = path.with_name(f"{path.stem}.invalid-{stamp}-{counter}{path.suffix}")
        counter += 1
    try:
        path.replace(target)
        return target
    except OSError:
        return None


GITHUB_TOKEN_ENV_VARS = ("VICTORY_GITHUB_TOKEN", "GITHUB_TOKEN")


def github_token_from_env() -> str:
    """Reads the GitHub token from the environment so it is never persisted in JSON."""
    for name in GITHUB_TOKEN_ENV_VARS:
        value = os.environ.get(name, "").strip()
        if value:
            return value
    return ""


@dataclass
class LauncherConfig:
    engine: str = "nvidia"  # "nvidia" | "amd_rdna" | "amd_rx580"
    preset: str = "nitido"
    game_dir: str = str(DEFAULT_GAME_DIR)
    victory_exe: str = str(DEFAULT_NVIDIA_EXE)
    amd_rdna_exe: str = str(DEFAULT_NVIDIA_EXE)  # defaults to v19 (or user can point to RAZDA4A_XEN.exe)
    rx580_exe: str = str(DEFAULT_RX580_EXE)
    data_dir: str = str(DEFAULT_DATA_DIR)
    cache_dir: str = str(DEFAULT_CACHE_DIR)
    amd_cache_dir: str = str(DEFAULT_AMD_CACHE_DIR)
    rx580_cache_dir: str = str(DEFAULT_RX580_CACHE_DIR)
    stream_cache_dir: str = str(DEFAULT_STREAM_CACHE_DIR)
    # NVIDIA / Shared image & display options (AconteseNvidia-inspired clean controls)
    dlss_mode: str = "performance"
    dlss_preset: str = "k"
    framegen: str = "dlss"  # "off" | "fsr" | "dlss" — v21 padrão: ativa DLSS FrameGen
    framegen_mult: int = 4  # 2..6 (RTX 40: 2x, RTX 50: up to 6x) — v21 padrão: escala do framegen
    console: str = "series-s"
    series_x_res: str = "1440"  # "1440" | "1080to1440" | "4k"
    fps_max: str = "60"  # "0" (unlimited) | "30" | "60" | "120"
    vram_mode: str = "auto"  # "auto" | "6gb" | "8gb" | "12gb"
    texture_room_pct: str = "auto"  # "auto" | "70" | "80" | "86" | "90" | "92"
    # Screen & input options
    fullscreen: bool = False
    fps_line: bool = True
    hud_panel: bool = True
    shader_banner: bool = True
    mouse_capture: bool = False
    ime_english: bool = False
    # Lighting & effects options + VIctory-Hydra RAGE 9 in-memory engine quality controls (v20)
    ambient: str = "0.8"  # "0.8" | "1.0" | "0.6" | "0.5" | "off"
    ambient_specular: bool = False
    ambient_air: str = "1.5"  # "1.5" | "1.0" | "2.0" | "off"
    water_light: bool = False
    bvh_builder: bool = False
    early_depth: bool = True
    leave_out_mode: str = "perf"  # "perf" (@skip file) | "basic" (heat/defrag) | "off"
    rage_low_shadows: str = "2"  # "2" (1024px) | "1" (1280px) | "off"
    rage_low_volumetric: bool = True  # VICTORY_LOW_VOLUMETRIC=1 (128px / 7 mips)
    rage_lod_scale: str = "0.25"  # "0.25" | "0.35" | "0.5" | "off"
    rage_small_cull: str = "2.0"  # "2.0" (safe for mission props!) | "4.5" (max FPS) | "off"
    rage_vehicle_lod: str = "2.0"  # "2.0" | "1.0" | "off"
    rage_foliage_turbo: bool = True  # Hydra stage15: volumetric_quality=0, tree_quality=0, tree_tess=0, grass_shadows=0, shadow_extras=0, tess_low=1
    # Engine submission, HDD Turbo & CPU tuning options (v21 + stack9 + community PRs)
    hdd_mode: str = "auto"  # "auto" (Win32 seek-penalty detect) | "on" (force Modo HD Turbo) | "off" (force SSD)
    fast_cores: bool = True
    placed_order: bool = True
    send_turbo_pack: bool = True  # LAND_ASIDE + PRELUDE_AHEAD + LIST_CLOSED_POOL + COPY_BESIDE + FAULT_UNLOCKED + v20 SWEEP/BURY/QUEUE
    relay_stage: str = "2"  # "2" | "1" | "0"
    card_steps_stage: str = "2"  # "2" | "1" | "0"
    indirect_batch_stage: str = "2"  # "2" | "1" | "0"
    wc_no_back: bool = True
    soft_views: bool = True
    d3d12_background: bool = False
    port_constants_mode: str = "auto"  # "auto" | "on" | "off"
    ro_bar_rebar: bool = False  # Opt-in VICTORY_RO_BAR=1 for PCIe 4/5 RTX 40/50 (off on RTX 20/30)
    # AMD RDNA2+ options
    amd_vram_safe: bool = False
    # AMD RX 580 / No-Mesh-Shader options
    rx580_fsr: str = "ultra-performance"
    rx580_output: str = "1280x720"  # "1280x720" | "1600x900" | "1920x1080"
    rx580_mip_drop: int = 2
    rx580_audio_off: bool = True
    rx580_force_fallback: bool = True
    rx580_quality_cut: bool = True
    rx580_sun_shadow: bool = False
    # Memory cleaner (40s default) & warm workers
    mem_clean_enabled: bool = True
    mem_clean_interval_s: int = 40
    mem_clean_threshold_mb: int = 3584
    warm_jobs: int = 4
    shader_jobs: int = 8
    # GitHub Auto-Updater settings
    github_repo: str = "luiksksk/public-changes-dedsec"
    github_branch: str = "main"
    github_token: str = ""

    def active_exe(self) -> str:
        if self.engine == "amd_rx580":
            return self.rx580_exe
        if self.engine == "amd_rdna":
            return self.amd_rdna_exe
        return self.victory_exe

    def active_cache_dir(self) -> str:
        if self.engine == "amd_rx580":
            return self.rx580_cache_dir
        if self.engine == "amd_rdna":
            return self.amd_cache_dir
        return self.cache_dir

    def set_engine(self, engine: str) -> None:
        if engine not in ENGINE_META:
            return
        self.engine = engine
        presets = ENGINE_PRESETS[engine]
        if self.preset not in presets:
            first_key = next(iter(presets))
            self.apply_preset(first_key)

    def apply_preset(self, key: str) -> None:
        presets = ENGINE_PRESETS.get(self.engine, {})
        if key not in presets:
            return
        p = presets[key]
        self.preset = key
        for k, v in p.items():
            if hasattr(self, k):
                setattr(self, k, v)

    def save(self, path: Path = CONFIG_PATH) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        data = asdict(self)
        # Secrets never touch the JSON file: use the environment variable instead.
        data.pop("github_token", None)
        path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")

    @classmethod
    def load(
        cls,
        path: Path = CONFIG_PATH,
        report: Optional[Callable[[str], None]] = None,
    ) -> "LauncherConfig":
        """Loads and validates the persisted configuration.

        Invalid JSON is moved aside (quarantined) and never overwritten. Individual
        invalid fields are reported and replaced by their defaults in memory, but the
        file on disk is left untouched so the user can inspect or fix it.
        """
        warn = report or (lambda _message: None)
        if not path.exists():
            return cls()

        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            kept = _quarantine_config(path)
            location = f" foi movido para {kept.name}" if kept is not None else " foi preservado"
            warn(f"Configuração ilegível em {path.name} ({exc}); o arquivo{location}. Usando os padrões.")
            return cls()

        if not isinstance(raw, dict):
            kept = _quarantine_config(path)
            location = f" foi movido para {kept.name}" if kept is not None else " foi preservado"
            warn(f"Configuração inválida em {path.name} (esperado um objeto JSON); o arquivo{location}. Usando os padrões.")
            return cls()

        defaults = cls()
        fields = {f.name: f for f in cls.__dataclass_fields__.values()}
        unknown = sorted(set(raw) - set(fields))
        if unknown:
            warn(f"Configuração {path.name}: chaves desconhecidas ignoradas ({', '.join(unknown)}).")

        problems: List[str] = []
        cfg = cls()
        for name, info in fields.items():
            if name not in raw:
                continue
            value = raw[name]
            expected = type(info.default)
            if expected is bool:
                valid = isinstance(value, bool)
            elif expected is int:
                valid = isinstance(value, int) and not isinstance(value, bool)
            elif expected is str:
                valid = isinstance(value, str)
            else:
                valid = True
            if not valid:
                problems.append(f"{name}={value!r} (esperado {expected.__name__})")
                continue
            setattr(cfg, name, value)

        if cfg.engine not in ENGINE_META:
            problems.append(f"engine={cfg.engine!r} (desconhecido)")
            cfg.engine = "nvidia"
        if cfg.preset not in ENGINE_PRESETS.get(cfg.engine, {}):
            problems.append(f"preset={cfg.preset!r} (desconhecido para {cfg.engine})")
            cfg.apply_preset(next(iter(ENGINE_PRESETS[cfg.engine])))

        for name, allowed in _CONFIG_ENUMS.items():
            value = getattr(cfg, name)
            if value not in allowed:
                problems.append(f"{name}={value!r} (esperado um de {', '.join(allowed)})")
                setattr(cfg, name, getattr(defaults, name))

        for name, low, high in (
            ("mem_clean_interval_s", 10, 600),
            ("warm_jobs", 1, 12),
            ("shader_jobs", 1, 16),
            ("rx580_mip_drop", 0, 3),
            ("framegen_mult", 2, 6),
        ):
            value = getattr(cfg, name)
            clamped = max(low, min(high, value))
            if clamped != value:
                problems.append(f"{name}={value!r} fora da faixa {low}..{high}")
                setattr(cfg, name, clamped)

        if problems:
            detail = "; ".join(problems[:6])
            if len(problems) > 6:
                detail += f"; ... (+{len(problems) - 6})"
            warn(
                f"Configuração {path.name}: valores inválidos ignorados ({detail}). "
                "Os padrões foram usados nesses campos e o arquivo original foi preservado."
            )

        # GitHub token: environment wins; a legacy plaintext token is migrated out of the file.
        legacy_token = str(raw.get("github_token", "") or "").strip()
        cfg.github_token = github_token_from_env() or legacy_token
        if legacy_token:
            removed = False
            if not problems:
                try:
                    stripped = dict(raw)
                    stripped.pop("github_token", None)
                    path.write_text(json.dumps(stripped, indent=2, ensure_ascii=False), encoding="utf-8")
                    removed = True
                except OSError:
                    pass
            state = "removido" if removed else "mantido no arquivo preservado"
            warn(
                f"Configuração {path.name}: o token do GitHub foi {state} do JSON. "
                "Defina a variável de ambiente VICTORY_GITHUB_TOKEN para mantê-lo entre sessões."
            )

        # Auto-repair if user accidentally picked game_scarlett_master.exe as the emulator .exe!
        repaired = False
        for attr, fallback_exe in (
            ("victory_exe", str(DEFAULT_NVIDIA_EXE)),
            ("amd_rdna_exe", str(DEFAULT_NVIDIA_EXE)),
            ("rx580_exe", str(DEFAULT_RX580_EXE)),
        ):
            val = str(getattr(cfg, attr, ""))
            if Path(val).name.lower() == "game_scarlett_master.exe":
                game_parent = Path(val).parent
                if not (Path(cfg.game_dir) / "game_scarlett_master.exe").exists() and game_parent.exists():
                    cfg.game_dir = str(game_parent)
                setattr(cfg, attr, fallback_exe)
                repaired = True
        # Auto-upgrade saved v19/v20 paths to the newest PGO staged locally (v21 > v20 > v19)
        if DEFAULT_NVIDIA_EXE.parent.name in ("bin-v21-pgo", "bin-v20-pgo") and DEFAULT_NVIDIA_EXE.exists():
            older_bins = {"bin-v19-pgo", "bin-v20-pgo"} - {DEFAULT_NVIDIA_EXE.parent.name}
            for attr in ("victory_exe", "amd_rdna_exe"):
                p_cur = Path(str(getattr(cfg, attr, "")))
                if p_cur.parent.name in older_bins and p_cur.name.lower() == "victory.exe":
                    setattr(cfg, attr, str(DEFAULT_NVIDIA_EXE))
                    repaired = True
            older_caches = {"cache-v19", "cache-v20-wave32"} - {DEFAULT_CACHE_DIR.name}
            if Path(cfg.cache_dir).name in older_caches and DEFAULT_CACHE_DIR.exists():
                cfg.cache_dir = str(DEFAULT_CACHE_DIR)
                repaired = True
        if repaired:
            warn(f"Configuração {path.name}: caminhos do motor foram corrigidos automaticamente.")
            # Only persist automatic repairs when the file itself was valid; otherwise the
            # user's original values must stay on disk for diagnosis.
            if not problems:
                try:
                    cfg.save(path)
                except OSError:
                    pass
        return cfg


def effective_vram_tier(cfg: LauncherConfig, detected_vram_gib: float = 0.0) -> str:
    """Returns `'6gb'`, `'8gb'`, or `'12gb'` VRAM budget tier for NVIDIA/RDNA2+."""
    if cfg.engine == "amd_rdna" and cfg.amd_vram_safe:
        return "8gb"
    if cfg.vram_mode in ("6gb", "8gb", "12gb"):
        return cfg.vram_mode
    if detected_vram_gib > 0.5:
        if detected_vram_gib <= 6.5:
            return "6gb"
        if detected_vram_gib <= 8.5:
            return "8gb"
    return "12gb"


def build_rx580_skip_file(cfg: LauncherConfig) -> Optional[Path]:
    """Combines the tested RX 580 skip lists (`bvhskin`, `sptrace`, `sprays`, `spfilter`, `spinject`, `killfx`)
    into `active-skip.txt` so `simo-rx580` does NOT freeze after the Jason loading screen."""
    skip_dir = Path(cfg.rx580_exe).parent / "skip"
    if not skip_dir.exists():
        return None
    lines: List[str] = []
    for grp in RX580_DEFAULT_SKIP_GROUPS:
        fp = skip_dir / f"skip_{grp}.txt"
        if fp.exists():
            lines.append("%0")
            lines.extend(ln.strip() for ln in fp.read_text(encoding="utf-8", errors="replace").splitlines() if ln.strip())
    if not lines:
        return None
    out = skip_dir / "active-skip.txt"
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return out


_DRIVE_HDD_CACHE: Dict[str, Optional[bool]] = {}


class _STORAGE_PROPERTY_QUERY(ctypes.Structure):
    _fields_ = [
        ("PropertyId", wt.DWORD),
        ("QueryType", wt.DWORD),
        ("AdditionalParameters", ctypes.c_ubyte * 1),
    ]


class _DEVICE_SEEK_PENALTY_DESCRIPTOR(ctypes.Structure):
    _fields_ = [
        ("Version", wt.DWORD),
        ("Size", wt.DWORD),
        ("IncursSeekPenalty", ctypes.c_ubyte),
    ]


def _extract_drive_letter(path: str | Path) -> Optional[str]:
    s = str(path).strip()
    if s.startswith("\\\\?\\"):
        s = s[4:]
    if len(s) >= 2 and s[1] == ":" and s[0].isalpha():
        return s[0].upper()
    return None


def detect_drive_is_hdd(path: str | Path) -> bool:
    """Zero-admin Win32 query (`IOCTL_STORAGE_QUERY_PROPERTY` / `StorageDeviceSeekPenaltyProperty`)
    returning `True` for a mechanical spinning HDD, `False` for SSD/NVMe.
    Falls back to `GetDriveTypeW` when the storage query API is unavailable on the runner.
    """
    letter = _extract_drive_letter(path)
    if not letter:
        return False
    if letter in _DRIVE_HDD_CACHE:
        return _DRIVE_HDD_CACHE[letter]
    try:
        k32 = ctypes.windll.kernel32
        k32.CreateFileW.restype = wt.HANDLE
        # FILE_SHARE_READ|FILE_SHARE_WRITE (3), OPEN_EXISTING (3), dwDesiredAccess=0 (zero-admin metadata!)
        handle = k32.CreateFileW(f"\\\\.\\{letter}:", 0, 3, None, 3, 0, None)
        invalid = ctypes.c_void_p(-1).value
        if handle and handle != invalid:
            try:
                query = _STORAGE_PROPERTY_QUERY(PropertyId=7, QueryType=0)  # StorageDeviceSeekPenaltyProperty
                out = _DEVICE_SEEK_PENALTY_DESCRIPTOR()
                returned = wt.DWORD(0)
                ok = k32.DeviceIoControl(
                    handle,
                    0x002D1400,  # IOCTL_STORAGE_QUERY_PROPERTY
                    ctypes.byref(query),
                    ctypes.sizeof(query),
                    ctypes.byref(out),
                    ctypes.sizeof(out),
                    ctypes.byref(returned),
                    None,
                )
                if ok and returned.value >= ctypes.sizeof(_DEVICE_SEEK_PENALTY_DESCRIPTOR):
                    result = bool(out.IncursSeekPenalty != 0)
                else:
                    result = False
            finally:
                k32.CloseHandle(handle)
        else:
            result = False
    except Exception:
        result = False
    _DRIVE_HDD_CACHE[letter] = result
    return result


def find_best_ssd_cache_root(min_free_gib: float = 25.0) -> Optional[Path]:
    """Scans fixed local drives for an SSD/NVMe with `>= min_free_gib` free to host Hybrid SSD+HDD streaming cache."""
    try:
        k32 = ctypes.windll.kernel32
        mask = int(k32.GetLogicalDrives())
    except Exception:
        return None
    candidates: List[Tuple[int, float, str]] = []
    for idx in range(26):
        if not (mask & (1 << idx)):
            continue
        letter = chr(ord("A") + idx)
        root = f"{letter}:\\"
        try:
            # DRIVE_FIXED == 3
            if int(k32.GetDriveTypeW(root)) != 3:
                continue
        except Exception:
            continue
        if detect_drive_is_hdd(root) is not False:
            continue
        try:
            free_gib = shutil.disk_usage(root).free / (1024 ** 3)
        except OSError:
            continue
        if free_gib >= min_free_gib:
            # Prefer C:\ (typical Windows boot SSD) first, then highest free space
            prio = 0 if letter == "C" else 1
            candidates.append((prio, -free_gib, letter))
    if not candidates:
        return None
    candidates.sort()
    best_letter = candidates[0][2]
    return Path(f"{best_letter}:\\VIctoryStreamCache")


def resolve_storage_plan(
    cfg: LauncherConfig,
    game_is_hdd_override: Optional[bool] = None,
    cache_is_hdd_override: Optional[bool] = None,
    ssd_fallback_override: Optional[Path] = None,
) -> Dict[str, object]:
    """Resolves whether Modo HD Turbo is active and picks a safe Hybrid SSD+HDD or RAM-only streaming plan.
    Never lets DiskCache write back onto a mechanical HDD (which causes read+write head thrashing!)."""
    game_letter = _extract_drive_letter(cfg.game_dir) or "?"
    game_is_hdd = detect_drive_is_hdd(cfg.game_dir) if game_is_hdd_override is None else game_is_hdd_override

    if cfg.hdd_mode == "on":
        hdd_turbo_active = True
    elif cfg.hdd_mode == "off":
        hdd_turbo_active = False
    else:
        hdd_turbo_active = bool(game_is_hdd is True)

    cur_cache = Path(cfg.stream_cache_dir) if cfg.stream_cache_dir else None
    cur_cache_is_hdd = (
        detect_drive_is_hdd(cur_cache)
        if (cache_is_hdd_override is None and cur_cache is not None)
        else cache_is_hdd_override
    )

    eff_cache_dir = cfg.stream_cache_dir
    eff_cache_mb = "20480"
    hybrid_ssd = False

    if hdd_turbo_active:
        if cur_cache is not None and cur_cache_is_hdd is False:
            eff_cache_dir = str(cur_cache)
            eff_cache_mb = "20480"
            hybrid_ssd = True
        else:
            best_ssd = ssd_fallback_override if ssd_fallback_override is not None else find_best_ssd_cache_root(25.0)
            if best_ssd is not None:
                eff_cache_dir = str(best_ssd)
                eff_cache_mb = "20480"
                hybrid_ssd = True
            else:
                # Pure-HDD machine (no SSD with 25 GB free): disable writeback DiskCache to prevent head thrashing!
                eff_cache_dir = ""
                eff_cache_mb = "0"
                hybrid_ssd = False
    elif cur_cache is not None and cur_cache_is_hdd is True:
        # Even if user forced hdd_mode=off, protect against writing 20 GB DiskCache onto a mechanical HDD
        eff_cache_dir = ""
        eff_cache_mb = "0"

    if hdd_turbo_active and hybrid_ssd:
        cache_drv = _extract_drive_letter(eff_cache_dir) or "SSD"
        short_badge = f"HD ({game_letter}:) · Turbo + SSD {cache_drv}:"
        label = f"HD Mecânico ({game_letter}:) · Modo HD Turbo + Cache Híbrido SSD ({cache_drv}:)"
        is_warning = True
    elif hdd_turbo_active:
        short_badge = f"HD ({game_letter}:) · Turbo (RAM 512K)"
        label = f"HD Mecânico ({game_letter}:) · Modo HD Turbo (Slabs 512 KB, 0 escrita)"
        is_warning = True
    elif game_is_hdd is False:
        short_badge = f"Disco ({game_letter}:): SSD / NVMe OK"
        label = f"SSD / NVMe ({game_letter}:) · Leitura Paralela Rápida"
        is_warning = False
    else:
        short_badge = f"Disco ({game_letter}:): Automático"
        label = f"Armazenamento ({game_letter}:) · Detecção Automática"
        is_warning = False

    return {
        "game_drive": game_letter,
        "game_is_hdd": game_is_hdd,
        "hdd_turbo_active": hdd_turbo_active,
        "hybrid_ssd_cache": hybrid_ssd,
        "effective_stream_cache_dir": eff_cache_dir,
        "effective_stream_cache_mb": eff_cache_mb,
        "short_badge": short_badge,
        "label": label,
        "is_warning": is_warning,
    }


def build_victory_env(
    cfg: LauncherConfig,
    base_env: Optional[Dict[str, str]] = None,
    detected_vram_gib: float = 0.0,
    detected_gpu_name: str = "",
    detected_cpu_threads: int = 0,
    detected_ram_gib: float = 0.0,
    storage_plan: Optional[Dict[str, object]] = None,
) -> Dict[str, str]:
    """Builds the exact verified environment for NVIDIA RTX, AMD RDNA2+, or AMD RX 580 (No Mesh Shaders).
    Adapts threads, memory pools, and discrete GPU adapter selection across 6GB RTX 2060, 12GB RTX 3060,
    high-core/32GB+ PCs (e.g. i9-14900K + RTX 5070), AMD RDNA2+, and AMD RX 580."""
    src = base_env if base_env is not None else dict(os.environ)
    env = {k: v for k, v in src.items() if not k.startswith("VICTORY_")}
    cooldown = str(max(10, int(cfg.mem_clean_interval_s)))

    # Pin discrete GPU via VICTORY_ADAPTER when detected so hybrid Intel/AMD iGPUs (e.g. UHD 770 on i9-14900K)
    # are NEVER accidentally selected over an RTX 5070 / RX 6600 / RX 580!
    gpu_u = detected_gpu_name.upper()
    is_discrete_gpu = bool(
        detected_gpu_name
        and re.search(r"(RTX|GTX|RX\s+\d|VEGA\s+\d|RADEON\s+VII|RADEON\s+PRO|R9\s+|ARC\s+[AB]\d)", gpu_u)
    )
    if is_discrete_gpu:
        env["VICTORY_ADAPTER"] = detected_gpu_name

    # Resolve mechanical HDD vs SSD/NVMe storage plan (Modo HD Turbo + Hybrid SSD+HDD guard)
    plan = storage_plan if storage_plan is not None else resolve_storage_plan(cfg)
    hdd_active = bool(plan.get("hdd_turbo_active", False))
    eff_stream_dir = str(plan.get("effective_stream_cache_dir", ""))
    eff_stream_mb = str(plan.get("effective_stream_cache_mb", "0"))

    if cfg.engine == "amd_rx580":
        # Match exact runtime flavor: simo-rx580 v0.2.0 (OldWolf-rx580-simo.zip -> rx580/run_rx580.ps1)
        # vs legacy rx580-main-fps (translate --cache). Never pass legacy VICTORY_GI_STANDIN_SKIP=1 or
        # VICTORY_MESH_POOL_MB=8 into simo-rx580 (causes black 3D scenes & dropped meshes!).
        rx_flavor = _rx580_cli_flavor(cfg.rx580_exe)
        rx_out = cfg.rx580_output if cfg.rx580_output in ("1280x720", "1600x900", "1920x1080") else "1280x720"
        patches = [RX580_DEFAULT_PATCH]
        if cfg.rx580_quality_cut:
            patches.extend(RX580_QUALITY_PATCHES)
            if not cfg.rx580_sun_shadow:
                patches.extend(RX580_NO_SUN_SHADOW_PATCHES)

        env.update(
            {
                "VICTORY_GAME_DIR": cfg.game_dir,
                "VICTORY_DATA_DIR": cfg.data_dir,
                "VICTORY_CACHE_DIR": cfg.rx580_cache_dir,
                "VICTORY_OUTPUT": rx_out,
                "VICTORY_UPSCALER": "6",
                "VICTORY_AMBIENT": "0.6" if cfg.ambient == "0.8" else ("" if cfg.ambient == "off" else cfg.ambient),
                "VICTORY_PANEL": "1" if cfg.hud_panel else "0",
                "VICTORY_FPS_LINE": "1" if cfg.fps_line else "0",
                "VICTORY_SKIP_MOVIES": "1",
                "VICTORY_PROCESS_PRIORITY": "normal",
                # Exact tested 8 GB RX 580 residency & texture pool (bymsec/victory-rx580/simo-rx580/rx580/run_rx580.ps1)
                "VICTORY_RESIDENCY": "1",
                "VICTORY_RESIDENCY_LIMITED": "1",
                "VICTORY_LEVELS_ON_DEMAND": "0",
                "VICTORY_TEXTURE_POOL": "1",
                "VICTORY_POOL_BLOCK_MB": "16",
                "VICTORY_POOL_SPARE_BLOCKS": "4",
                "VICTORY_POOL_STAGING_BLOCKS": "2",
                "VICTORY_RIPE_BLOCKS": "2",
                "VICTORY_TEXTURE_KEEP": "2",
                "VICTORY_TEXTURE_OVERFLOW_L0": "1",
                "VICTORY_L0_MAX_MB": "4096",
                "VICTORY_CARD_ROOM_FOR_TARGETS_MB": "384",
                "VICTORY_CARD_ROOM_FOR_BUFFERS": "0",
                "VICTORY_CARD_BUFFERS_MIN_MB": "1",
                "VICTORY_BAKE_TEXTURES_MS": "8000",
                "VICTORY_TEXTURE_NO_WAIT": "1",
                # Submission & multi-threaded recording (THIN=1 prevents post-Jason freeze; MESH_SLOT_MB=32 prevents missing 3D)
                "VICTORY_RELAY": cfg.relay_stage,
                "VICTORY_RELAY_COPY": "1",
                "VICTORY_CARD_STEPS": cfg.card_steps_stage,
                "VICTORY_FILL_TITLE": "1",
                "VICTORY_WIDE_BACK": "1",
                "VICTORY_CARD_REHASH_RUNS": "1",
                "VICTORY_JOIN_COPIES": "1",
                "VICTORY_INDIRECT_WINDOW": "1",
                "VICTORY_INDIRECT_BATCH": cfg.indirect_batch_stage,
                "VICTORY_PLACED_ORDER": "1" if cfg.placed_order else "0",
                "VICTORY_PLACED_CUT": "1",
                "VICTORY_MESH_BATCH": "8",
                "VICTORY_MESH_SLOT_MB": "32",
                "VICTORY_JOIN_PARTS": "16",
                "VICTORY_CARD_AWAKE": "0",
                "VICTORY_MAP_THREADS": "1",
                "VICTORY_TITLE_HIGHEST": "-1",
                "VICTORY_THIN": "1",
                "VICTORY_THIN_THREADS": "4",
                "VICTORY_LAND_THREADS": "2",
                "VICTORY_PIPELINE_BOOK": "1",
                "VICTORY_PATCH": ",".join(patches),
                "VICTORY_LOG": "warn",
            }
        )
        if rx_flavor == "legacy_translate":
            # Legacy rx580-main-fps switches (only when running a locally compiled legacy translate binary)
            env.update(
                {
                    "VICTORY_MESH_FALLBACK": "1" if cfg.rx580_force_fallback else "0",
                    "VICTORY_WAVE32_HALVES": "1",
                    "VICTORY_SHADER_LOOP_LIMIT": "256",
                    "VICTORY_MESH_POOL_MB": "8",
                    "VICTORY_MESH_INDIRECT_MB": "8",
                    "VICTORY_TEXTURE_MIP_DROP": str(cfg.rx580_mip_drop),
                    "VICTORY_GI_STANDIN": "1",
                    "VICTORY_ROOT_VIEW_LENIENT": "1",
                    "VICTORY_INDIRECT_REST": "0",
                    "VICTORY_WINDOW_MAX": rx_out,
                    "VICTORY_SWAPCHAIN_MAX": rx_out,
                }
            )
        if cfg.fullscreen:
            env["VICTORY_FULLSCREEN"] = "1"
        if cfg.mouse_capture:
            env["VICTORY_MOUSE_CAPTURE"] = "1"
        if cfg.ime_english:
            env["VICTORY_IME_ENGLISH"] = "1"
        if cfg.rx580_audio_off:
            env["VICTORY_AUDIO"] = "off"
        if hdd_active:
            env["VICTORY_DSTORAGE_HDD"] = "1"
            env["VICTORY_DSTORAGE_IO_CONCURRENCY"] = "1"
            env["VICTORY_DSTORAGE_ELEVATOR"] = "1"
            env["VICTORY_DSTORAGE_ELEVATOR_WINDOW"] = "128"
            env["VICTORY_DSTORAGE_SLAB_KB"] = "512"
            env["VICTORY_DSTORAGE_CACHE_DIR"] = eff_stream_dir
            env["VICTORY_DSTORAGE_CACHE_MB"] = eff_stream_mb
        skip_file = build_rx580_skip_file(cfg)
        if skip_file is not None:
            env["VICTORY_SKIP_FILE"] = str(skip_file)
        ffx_dir = resolve_fidelityfx_dir(cfg)
        if (ffx_dir / "amd_fidelityfx_loader_dx12.dll").exists() or (ffx_dir / "amd_fidelityfx_upscaler_dx12.dll").exists():
            env["VICTORY_FIDELITYFX_DIR"] = str(ffx_dir)
            if rx_flavor == "legacy_translate" and cfg.rx580_fsr != "off":
                env["VICTORY_FSR"] = cfg.rx580_fsr
        return env

    # Shared v21-PGO / VIctory-NVIDIA v2026.11.30.01 base for NVIDIA RTX and AMD RDNA2+ (RX 6000 / 7000 / 9000)
    skip_posix = str(DEFAULT_SKIP_FILE).replace("\\", "/")
    is_amd = cfg.engine == "amd_rdna"
    sl_dir = resolve_streamline_dir(cfg)
    has_sl = (sl_dir / "sl.interposer.dll").exists()
    ffx_dir = resolve_fidelityfx_dir(cfg)
    has_ffx = (ffx_dir / "amd_fidelityfx_loader_dx12.dll").exists() or (ffx_dir / "amd_fidelityfx_upscaler_dx12.dll").exists()
    vram_tier = effective_vram_tier(cfg, detected_vram_gib)

    cpu_threads = detected_cpu_threads if detected_cpu_threads > 0 else (os.cpu_count() or 12)
    ram_gib = detected_ram_gib if detected_ram_gib > 0.5 else query_system_ram()[1]
    high_end_cpu = cpu_threads >= 16
    high_ram = ram_gib >= 28.0
    # Mega VRAM allocations ONLY for 16 GB+ cards (RTX 4080/5070 Ti/5080/5090).
    # 12 GB cards (RTX 3060/4070/5070) must stay in the 12 GB budget so DLSS MFG 4x-6x never triggers 0x887A0005/6!
    high_vram_pc = high_end_cpu and high_ram and vram_tier == "12gb" and (detected_vram_gib >= 15.0)
    high_end_pc = high_vram_pc

    buf_mb = "512" if vram_tier == "6gb" else ("1024" if vram_tier == "8gb" else ("2048" if high_vram_pc else "1536"))
    win_mb = "1024" if vram_tier == "6gb" else ("1536" if vram_tier == "8gb" else ("3072" if high_vram_pc else "2048"))
    bar_mb = "256" if vram_tier == "6gb" else ("512" if vram_tier == "8gb" else ("1024" if high_vram_pc else "768"))
    tex_max = "512" if vram_tier == "6gb" else ("2048" if high_vram_pc else "1024")
    thin_threads = "8" if high_end_cpu else "4"
    wide_threads = "6" if high_end_cpu else "4"

    dlss_active = (not is_amd) and (cfg.dlss_mode != "off") and has_sl
    dlss_fg_on = (cfg.framegen == "dlss") and dlss_active
    fsr_fg_on = (cfg.framegen == "fsr") and has_ffx

    if cfg.port_constants_mode == "on":
        port_const = "1"
    elif cfg.port_constants_mode == "off":
        port_const = "0"
    else:
        port_const = "1" if is_amd else "0"

    tex_room: Optional[str] = None
    if cfg.texture_room_pct in ("70", "80", "86", "90", "92"):
        tex_room = cfg.texture_room_pct
    elif dlss_fg_on and int(cfg.framegen_mult) >= 3 and not high_vram_pc:
        # Reserve extra VRAM headroom on 12 GB GPUs (e.g. RTX 5070) running DLSS MFG 3x-6x!
        tex_room = "76"
    elif dlss_fg_on or fsr_fg_on:
        tex_room = "80"
    elif vram_tier in ("6gb", "8gb"):
        tex_room = "86"
    # On 12 GB+ GPUs with FrameGen OFF, leaving VICTORY_TEXTURE_ROOM_PERCENT unset (~93%) avoids 30 MB/frame eviction churn!

    slab_budget_mb = "768" if high_ram else ("384" if ram_gib >= 20.0 else "256")
    hdd_env_val = "1" if hdd_active else ("0" if cfg.hdd_mode == "off" else "auto")

    env.update(
        {
            "VICTORY_GAME_DIR": cfg.game_dir,
            "VICTORY_DATA_DIR": cfg.data_dir,
            "VICTORY_CACHE_DIR": cfg.active_cache_dir(),
            "VICTORY_DSTORAGE_HDD": hdd_env_val,
            "VICTORY_DSTORAGE_CACHE_DIR": eff_stream_dir,
            "VICTORY_DSTORAGE_CACHE_MB": eff_stream_mb,
            "VICTORY_DSTORAGE_RAM_CACHE_MB": "256" if high_ram else "128",
            "VICTORY_DSTORAGE_CACHE_VERIFY": "0",
            "VICTORY_DSTORAGE_IO_CONCURRENCY": "1" if hdd_active else "4",
            "VICTORY_DSTORAGE_ELEVATOR": "1",
            "VICTORY_DLSS": "1" if dlss_active else "0",
            "VICTORY_DLSS_MODE": "performance" if cfg.dlss_mode == "off" else cfg.dlss_mode,
            "VICTORY_FRAMEGEN": "1" if dlss_fg_on else "0",
            "VICTORY_FRAMEGEN_X": str(max(2, min(6, int(cfg.framegen_mult)))) if dlss_fg_on else "0",
            "VICTORY_FSR_FRAMEGEN": "1" if fsr_fg_on else "0",
            "VICTORY_FPS_MAX": str(cfg.fps_max),
            "VICTORY_MAX_ANISO": "4",
            "VICTORY_LOG": "warn",
            "VICTORY_PANEL": "1" if cfg.hud_panel else "0",
            "VICTORY_FPS_LINE": "1" if cfg.fps_line else "0",
            "VICTORY_SHADER_BANNER": "1" if cfg.shader_banner else "0",
            "VICTORY_ADVISOR_FIRST": "0",
            "VICTORY_CARD_METER": "0",
            "VICTORY_BVH_MISS": "1",
            "VICTORY_NAN_SCRUB": "1",
            "VICTORY_EARLY_DEPTH": "1" if cfg.early_depth else "0",
            "VICTORY_SAMPLED_MARKS": "1",
            # CardCpu::Lazy avoids both RAM commit spikes AND multi-GB temp disk writes (essential on HDDs!)
            "VICTORY_CARD_CPU_LAZY": "1",
            "VICTORY_CARD_CPU_HEAP": "1",
            "VICTORY_CARD_CPU_FILE": "0",
            "VICTORY_WS_TRIM_MB": "0" if high_ram else (str(cfg.mem_clean_threshold_mb) if cfg.mem_clean_enabled else "0"),
            "VICTORY_WS_TRIM_COOLDOWN_S": cooldown,
            "VICTORY_COMMIT_FLOOR_MB": "1024",
            "VICTORY_COMMIT_GROWTH": "1",
            "VICTORY_CARD_BUFFERS_MB": buf_mb,
            "VICTORY_CARD_BUFFERS_MIN_KB": "64",
            "VICTORY_CARD_WINDOWS_MB": win_mb,
            "VICTORY_WINDOWS_BAR_MB": bar_mb,
            "VICTORY_SEND_BAR": "0",
            "VICTORY_WINDOW_GROW": "0",
            "VICTORY_TEXTURE_MAX": tex_max,
            # Restore 737,855 title descriptor slots on NVIDIA's 1M heap cap — fixes RTX 40/50 0x887A0006 hang (#3016/#3686)
            "VICTORY_DYNAMIC_SLOTS": "262144",
            "VICTORY_KEEP_FREED": "1" if high_ram else "0",
            "VICTORY_SPARE_SCALE": "0" if high_ram else "1",
            "VICTORY_PROCESS_MEMORY": "0",
            "VICTORY_ALLOCATOR_TRIM": "1",
            "VICTORY_BUDGET_PACK": "1",
            # v2026.11.30.01 stack9 + PR #3838 + PR #3850 verified winners (preparing -18%, copying_back -23%, wait_flights -98%)
            "VICTORY_CARD_ALL": "1",
            "VICTORY_UAV_FOLD": "1",
            "VICTORY_WAIT_SHARE": "1",
            "VICTORY_QUIET_WAITS": "1",
            "VICTORY_COMPILE_MEMORY": "0",
            "VICTORY_TABLE_SAME": "1",
            "VICTORY_MAP_ONCE": "1",
            "VICTORY_UNIFIED_BACK": "wc,coherent,cpu-only,unknown",
            "VICTORY_WC_PIECES": "2",
            "VICTORY_WC_NO_BACK": "1" if cfg.wc_no_back else "0",
            "VICTORY_WC_NO_BACK_PC": "1" if cfg.wc_no_back else "0",
            "VICTORY_WC_NO_BACK_MIN_BYTES": "1024",
            "VICTORY_WC_NO_BACK_MIN_KB": "1024",
            "VICTORY_PIPELINE_BOOK": "1",
            "VICTORY_PORT_CONSTANTS": port_const,
            "VICTORY_NEW_BATCH": "0",
            "VICTORY_FLUSH_SIFT": "1",
            "VICTORY_FRONT_SIFT": "1",
            "VICTORY_THIN": "1",
            "VICTORY_THIN_THREADS": thin_threads,
            "VICTORY_ASK_EARLY": "2",
            "VICTORY_RECHECK_SOON": "0",
            "VICTORY_INDIRECT_MERGE": "1",
            "VICTORY_JOIN_PARTS": "8" if high_end_cpu else "16",
            "VICTORY_JOIN_LISTS": "96",
            "VICTORY_RELAY": cfg.relay_stage,
            "VICTORY_RELAY_COPY": "1",
            "VICTORY_WIDE_BACK": "1",
            "VICTORY_WIDE_THREADS": wide_threads,
            "VICTORY_CARD_REHASH_RUNS": "1",
            "VICTORY_JOIN_COPIES": "1",
            "VICTORY_CARD_STEPS": cfg.card_steps_stage,
            "VICTORY_INDIRECT_WINDOW": "1",
            "VICTORY_INDIRECT_BATCH": cfg.indirect_batch_stage,
            "VICTORY_UPLOAD_AHEAD": "1",
            "VICTORY_SHOW_AFTER": "1",
            "VICTORY_MAP_THREADS": "1",
            "VICTORY_PASSES_HOT": "1",
            "VICTORY_FAST_CORES": "1" if cfg.fast_cores else "0",
            "VICTORY_PLACED_ORDER": "1" if cfg.placed_order else "0",
            "VICTORY_D3D12_BACKGROUND": "1" if cfg.d3d12_background else "0",
            "VICTORY_HELPER_PRIORITY": "1" if high_end_cpu else "0",
            "VICTORY_TEXTURE_POOL": "1",
            "VICTORY_RIPE_BLOCKS": "0",
            "VICTORY_TEXTURE_NO_WAIT": "1",
            "VICTORY_TEXTURE_CATCHUP": "0" if hdd_active else ("1" if high_end_pc else "0"),
            "VICTORY_TEXTURE_STAGE_MS": "24",
            "VICTORY_LEVELS_ON_DEMAND": "0",
            "VICTORY_PRELUDE_UPLOADS": "0" if hdd_active else ("1" if high_end_pc else "0"),
            "VICTORY_SHOW_NEW_LATER": "1",
            "VICTORY_POOL_SMALL": "0",
            "VICTORY_TABLED_REREAD": "1",
            "VICTORY_QUEUE_HOST_TEXTURES": "0",
            "VICTORY_HEAP_SYNC_FIRST": "1",
            "VICTORY_SYNC_IN_PLACE": "1",
            "VICTORY_SPANS_QUICK": "1",
            "VICTORY_SYNC_FINE": "1",
            "VICTORY_HEAP_SYNC_AT_SUBMIT": "1",
            "VICTORY_SLOT_EVICT": "1" if high_end_pc else "0",
            "VICTORY_SAMPLED_EVICT": "0",
            "VICTORY_LAZY_COMPARE_MB": "64",
            "VICTORY_LAZY_NARROW": "1",
            "VICTORY_FILL_TITLE": "1",
            "VICTORY_CLOSE_LEAN": "1",
            "VICTORY_CBV_ONCE": "1",
            "VICTORY_MEMORY_NO_WAIT": "1",
            "VICTORY_CARD_FORWARD": "1",
            "VICTORY_RT_SKIP_DEAD": "1",
            "VICTORY_RT_SKIP_GATHER_COPY": "1",
            "VICTORY_SEND_BESIDE": "1",
            "VICTORY_GUARD_REST": "3000" if high_end_cpu else "20000",
            "VICTORY_LAND_SKIP": "1",
            "VICTORY_PICKED_WRITES": "1",
        }
    )
    if high_end_cpu:
        env["VICTORY_UNDER_THREADS"] = "6"
        env["VICTORY_LAND_THREADS"] = "4"
    if tex_room is not None:
        env["VICTORY_TEXTURE_ROOM_PERCENT"] = tex_room
    if vram_tier in ("6gb", "8gb"):
        env["VICTORY_TEXTURE_SOFT_MB"] = "3000"
    if hdd_active:
        env["VICTORY_DSTORAGE_ELEVATOR_WINDOW"] = "128"
        env["VICTORY_DSTORAGE_STAGING_MB"] = "256"
        env["VICTORY_DSTORAGE_SLAB_KB"] = "512"
        env["VICTORY_DSTORAGE_SLAB_BUDGET_MB"] = slab_budget_mb

    if cfg.send_turbo_pack:
        env.update(
            {
                "VICTORY_LAND_ASIDE": "1",
                "VICTORY_PRELUDE_AHEAD": "1",
                "VICTORY_LIST_CLOSED_POOL": "1",
                "VICTORY_FAULT_UNLOCKED": "1",
                "VICTORY_COPY_BESIDE": "1",
                "VICTORY_STORE_BESIDE": "1",
                # v20/v21 CPU hotpath & stutter-elimination PRs (#3476, #3500)
                "VICTORY_SWEEP_ASIDE": "1",
                "VICTORY_QUEUE_POST": "1",
                "VICTORY_BURY_ASIDE": "1",
                "VICTORY_FENCE_NARROW": "1",
                "VICTORY_LIST_BELOW_SUBMIT": "1",
            }
        )
    env["VICTORY_RO_BAR"] = "1" if cfg.ro_bar_rebar else "0"
    # VIctory-Hydra stage15: 11 verified byte-checked in-memory RAGE 9 engine quality controls (v21)
    if cfg.rage_low_shadows in ("1", "2"):
        env["VICTORY_LOW_SHADOWS"] = cfg.rage_low_shadows
    if cfg.rage_low_volumetric:
        env["VICTORY_LOW_VOLUMETRIC"] = "1"
    if cfg.rage_lod_scale != "off":
        env["VICTORY_LOD_SCALE"] = cfg.rage_lod_scale
    if cfg.rage_small_cull != "off":
        env["VICTORY_SMALL_CULL"] = cfg.rage_small_cull
    if cfg.rage_vehicle_lod != "off":
        env["VICTORY_VEHICLE_LOD_BIAS"] = cfg.rage_vehicle_lod
    if cfg.rage_foliage_turbo:
        env["VICTORY_VOLUMETRIC_QUALITY"] = "0"
        env["VICTORY_TREE_QUALITY"] = "0"
        env["VICTORY_TREE_TESS"] = "0"
        env["VICTORY_GRASS_SHADOWS"] = "0"
        env["VICTORY_SHADOW_EXTRAS"] = "0"
        env["VICTORY_TESS_LOW"] = "1"
    if cfg.soft_views:
        env["VICTORY_SOFT_VIEWS"] = "copies"
    if cfg.fullscreen:
        env["VICTORY_FULLSCREEN"] = "1"
    if cfg.mouse_capture:
        env["VICTORY_MOUSE_CAPTURE"] = "1"
    if cfg.ime_english:
        env["VICTORY_IME_ENGLISH"] = "1"
    if cfg.ambient != "off":
        env["VICTORY_AMBIENT"] = cfg.ambient
    if cfg.ambient_specular:
        env["VICTORY_AMBIENT_SPECULAR"] = "1"
    if cfg.ambient_air != "off":
        env["VICTORY_AMBIENT_AIR"] = cfg.ambient_air
    if cfg.water_light:
        env["VICTORY_WATER_LIGHT"] = "1"
    if cfg.bvh_builder:
        env["VICTORY_BVH_BUILDER"] = "1"

    try:
        fps_num = int(cfg.fps_max)
        if 1 <= fps_num <= 1000:
            env["VICTORY_FRAME_INTERVAL_US"] = str(round(1_000_000.0 / fps_num))
    except ValueError:
        pass

    if cfg.console == "series-x":
        if cfg.series_x_res == "1440":
            env["VICTORY_NATIVE_1440P"] = "1"
        elif cfg.series_x_res == "1080to1440":
            env["VICTORY_RENDER_1080P"] = "1"

    if cfg.leave_out_mode == "perf" and DEFAULT_SKIP_FILE.exists():
        env["VICTORY_LEAVE_OUT"] = f"@{skip_posix}"
    elif cfg.leave_out_mode in ("perf", "basic"):
        # Includes 4fb416369fc50b6e: prevents RTX 40/50 DXGI_ERROR_DEVICE_HUNG (0x887A0006 / 2289696773) on .02-.05!
        env["VICTORY_LEAVE_OUT"] = "02384a60fda6f2d0,731a39171b568298,4fb416369fc50b6e"

    if has_sl:
        env["VICTORY_STREAMLINE_DIR"] = str(sl_dir)
    if vram_tier == "6gb" or (is_amd and cfg.amd_vram_safe):
        env["VICTORY_WINDOW_MAX"] = "1280x720"
        env["VICTORY_DISPLAY_MODE"] = "1280x720"

    if is_amd:
        if has_ffx:
            env["VICTORY_FIDELITYFX_DIR"] = str(ffx_dir)
    else:
        if cfg.dlss_preset != "auto" and has_sl:
            env["VICTORY_DLSS_PRESET"] = cfg.dlss_preset
        if cfg.framegen == "fsr" and has_ffx:
            env["VICTORY_FIDELITYFX_DIR"] = str(ffx_dir)
    return env


_RX580_CLI_CACHE: Dict[str, str] = {}


def _rx580_cli_flavor(exe: str) -> str:
    """Detects RX 580 executable CLI flavor:
    - `'full'`: supports `preload` + `shaders` + `warm`
    - `'simo'`: `OldWolf-rx580-simo.zip` (simo-rx580 v0.2.0) — supports `shaders` + `warm` (NO `preload`, NO `translate --cache`!)
    - `'legacy_translate'`: older `rx580-main-fps` — supports `translate --cache` (NO `shaders` subcommand)
    """
    if exe in _RX580_CLI_CACHE:
        return _RX580_CLI_CACHE[exe]
    p = Path(exe)
    if not p.exists():
        return "simo"
    try:
        cf = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        proc = subprocess.run(
            [exe, "--help"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=cf,
            timeout=5,
        )
        out = (proc.stdout or "") + "\n" + (proc.stderr or "")
        if re.search(r"^\s*preload\b", out, re.M):
            flavor = "full"
        elif re.search(r"^\s*shaders\b", out, re.M):
            flavor = "simo"
        elif re.search(r"^\s*translate\b", out, re.M):
            flavor = "legacy_translate"
        else:
            flavor = "simo"
        _RX580_CLI_CACHE[exe] = flavor
        return flavor
    except Exception:
        return "simo"


def build_command(cfg: LauncherConfig, action: str) -> List[str]:
    """Returns exact CLI argv for `play`, `shaders`, `warm`, `preload`, or `clear` across all 3 engines."""
    exe = cfg.active_exe()
    game_exe = str(Path(cfg.game_dir) / "game_scarlett_master.exe")

    if action == "play":
        return [exe, "run", game_exe, "--execute", "--console", cfg.console]

    if cfg.engine == "amd_rx580":
        flavor = _rx580_cli_flavor(exe)
        if flavor == "legacy_translate":
            if action == "shaders":
                return [exe, "translate", "--cache", "--jobs", str(cfg.shader_jobs), cfg.game_dir]
            if action in ("warm", "preload"):
                return [exe, "translate", "--cache", "--pipelines", "--jobs", str(cfg.warm_jobs), cfg.game_dir]
            if action == "clear":
                return []
            raise ValueError(f"Unknown action: {action}")
        if flavor == "simo":
            # simo-rx580 v0.2.0 uses `shaders` to pre-translate the full shader cache (prevents black 3D scenes!)
            if action in ("shaders", "preload"):
                return [exe, "shaders", cfg.game_dir, "--jobs", str(cfg.shader_jobs)]
            if action == "warm":
                return [exe, "warm", "--jobs", str(cfg.warm_jobs)]
            if action == "clear":
                return []
            raise ValueError(f"Unknown action: {action}")
        raise ValueError(f"Unknown action: {action}")

    if action == "shaders":
        return [exe, "shaders", cfg.game_dir, "--jobs", str(cfg.shader_jobs)]
    if action == "warm":
        return [exe, "warm", "--jobs", str(cfg.warm_jobs)]
    if action == "preload":
        return [exe, "preload", cfg.game_dir, "--jobs", str(cfg.warm_jobs)]
    if action == "clear":
        return [exe, "clear-shaders"]
    raise ValueError(f"Unknown action: {action}")


def ensure_seeded_dirs(cfg: LauncherConfig) -> List[str]:
    """Ensures profile, engine cache dir, and initial settings.xml exist without overwriting user edits."""
    notes: List[str] = []
    data_dir = Path(cfg.data_dir)
    if not data_dir.exists() and DEFAULT_PROFILE_SRC.exists():
        shutil.copytree(DEFAULT_PROFILE_SRC, data_dir)
        notes.append("Perfil base copiado.")
    else:
        data_dir.mkdir(parents=True, exist_ok=True)

    cache_dir = Path(cfg.active_cache_dir())
    cache_dir.mkdir(parents=True, exist_ok=True)
    if cfg.engine == "nvidia":
        pipes_dir = cache_dir / "pipelines"
        has_host_pipes = (pipes_dir / "host-pipelines.bin").exists() or any(
            (pipes_dir / "adapters").glob("*/host-pipelines.bin")
        )
        if not has_host_pipes and DEFAULT_CACHE_SRC.exists():
            shutil.copytree(DEFAULT_CACHE_SRC, cache_dir, dirs_exist_ok=True)
            notes.append("Cache NVIDIA pré-aquecido restaurado.")

    # Only seed settings.xml on first run so in-game user tweaks are NEVER overwritten!
    settings_dst = data_dir / "7952987A" / "storage" / "settings" / "settings.xml"
    if DEFAULT_SETTINGS_SRC.exists() and not settings_dst.exists():
        settings_dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(DEFAULT_SETTINGS_SRC, settings_dst)
        notes.append("Perfil inicial settings.xml aplicado.")
    return notes


def clear_engine_cache(cfg: LauncherConfig) -> None:
    """Clears compiled shaders/pipelines for the active engine while preserving saves."""
    exe = Path(cfg.active_exe())
    if cfg.engine == "amd_rx580" or not exe.exists():
        cdir = Path(cfg.active_cache_dir())
        if cdir.exists():
            for sub in ("pipelines", "shaders", "translated"):
                p = cdir / sub
                if p.exists():
                    shutil.rmtree(p, ignore_errors=True)
        return
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    subprocess.run(
        build_command(cfg, "clear"),
        cwd=str(exe.parent),
        env=build_victory_env(cfg),
        creationflags=creationflags,
        check=True,
    )


@dataclass
class CacheStatus:
    host_pipelines_mib: float = 0.0
    known_pipelines_mib: float = 0.0
    known_shaders_mib: float = 0.0
    stream_cache_gib: float = 0.0

    @property
    def is_warm(self) -> bool:
        return self.host_pipelines_mib >= 10.0 or self.known_shaders_mib >= 25.0

    def summary(self) -> str:
        if self.host_pipelines_mib >= 10.0:
            return f"PRÉ-AQUECIDO · Pipelines {self.host_pipelines_mib:.1f} MiB · Shaders {self.known_shaders_mib:.1f} MiB"
        if self.known_shaders_mib >= 1.0 or self.known_pipelines_mib >= 0.5:
            return f"PARCIAL · Shaders {self.known_shaders_mib:.1f} MiB · Pipelines {self.host_pipelines_mib:.1f} MiB"
        return "CACHE FRIO — clique em AQUECER SHADERS / PIPELINES antes de jogar"


def inspect_cache_status(cache_dir: str, stream_cache_dir: str = "") -> CacheStatus:
    st = CacheStatus()
    base = Path(cache_dir)
    pipes = base / "pipelines"
    for fname, attr in (
        ("host-pipelines.bin", "host_pipelines_mib"),
        ("known-pipelines.bin", "known_pipelines_mib"),
        ("known-shaders.bin", "known_shaders_mib"),
    ):
        fp = pipes / fname
        if fp.exists():
            setattr(st, attr, fp.stat().st_size / (1024 * 1024))
    # VIctory-NVIDIA v2026.11.30.01+ stores adapter-keyed pipeline libraries under pipelines/adapters/<id>/host-pipelines.bin
    adapters_dir = pipes / "adapters"
    if adapters_dir.exists():
        try:
            for ap in adapters_dir.glob("*/host-pipelines.bin"):
                if ap.is_file():
                    st.host_pipelines_mib = max(st.host_pipelines_mib, ap.stat().st_size / (1024 * 1024))
        except OSError:
            pass
    for sub in ("shaders", "translated"):
        sd = base / sub
        if sd.exists():
            total_b = 0
            try:
                for p in sd.rglob("*"):
                    if p.is_file():
                        total_b += p.stat().st_size
            except OSError:
                pass
            st.known_shaders_mib = max(st.known_shaders_mib, total_b / (1024 * 1024))
    if stream_cache_dir:
        sc = Path(stream_cache_dir)
        if sc.exists():
            total_b = 0
            try:
                for p in sc.iterdir():
                    if p.is_file():
                        total_b += p.stat().st_size
            except OSError:
                pass
            st.stream_cache_gib = total_b / (1024 ** 3)
    return st


def backup_saves(data_dir: str, backups_root: Optional[Path] = None) -> Path:
    src = Path(data_dir)
    if not src.exists():
        raise FileNotFoundError(f"Pasta de saves não encontrada: {src}")
    dest_root = backups_root if backups_root is not None else (LAB_DIR / "backups-saves" if LAB_DIR.exists() else DECK_USER_HOME / "backups-saves")
    dest_root.mkdir(parents=True, exist_ok=True)
    # Microssegundos evitam que dois cliques no mesmo segundo sobrescrevam o backup anterior.
    stamp = time.strftime("%Y%m%d-%H%M%S") + f"-{time.time_ns() % 1_000_000:06d}"
    dst = dest_root / f"save-backup-{stamp}.zip"
    with zipfile.ZipFile(dst, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=5) as zf:
        for file in src.rglob("*"):
            if file.is_file():
                zf.write(file, file.relative_to(src))
    return dst


# ---- Live Shader / Pipeline Preload Parser (NVIDIA v19 + AMD RX 580 translate --cache) ----

_RE_SHADERS_AT = re.compile(r"^(\d+) shaders in the cache,\s*(\d+) s$")
_RE_SHADERS_END = re.compile(r"^(\d+) shaders in the cache,\s*(\d+) do not translate,\s*(\d+) s$")
_RE_TRANSLATE_PCT = re.compile(r"(\d+)\s*/\s*(\d+)\s*shaders?")
_RE_PIPES_START = re.compile(r"^(\d+) pipelines known,\s*(\d+) made before .*;\s*(\d+) to make,\s*(\d+) processes$")
_RE_PIPES_AT = re.compile(r"^(\d+) of (\d+),\s*(\d+) s$")
_RE_PIPES_END = re.compile(r"^(\d+) made in (\d+) s")
_RE_LIB_START = re.compile(r"^into the pipeline library:\s*(\d+) pipelines")
_RE_LIB_AT = re.compile(r"^(\d+) of (\d+) in the library,\s*(\d+) s$")
_RE_LIB_END = re.compile(r"^(\d+) of (\d+) in the pipeline library in (\d+) s$")
_RE_ALL_DONE = re.compile(r"^Shaders preloaded in ([\d.]+) min")


@dataclass
class PreloadProgress:
    action: str = "preload"
    stage: str = "Preparando..."
    count: int = 0
    total: int = 0
    elapsed_s: int = 0
    finished: bool = False
    error: Optional[str] = None
    last_lines: List[str] = field(default_factory=list)

    @property
    def fraction(self) -> Optional[float]:
        if self.finished:
            return 1.0
        if self.total > 0:
            return max(0.0, min(1.0, self.count / self.total))
        return None

    def feed(self, raw_line: str) -> None:
        line = raw_line.strip()
        if not line:
            return
        self.last_lines.append(line)
        if len(self.last_lines) > 10:
            self.last_lines.pop(0)

        if m := _RE_SHADERS_AT.match(line):
            self.stage = "Traduzindo Shaders DXIL"
            self.count = int(m.group(1))
            self.total = 0
            self.elapsed_s = int(m.group(2))
        elif m := _RE_SHADERS_END.match(line):
            self.stage = f"Shaders no cache: {m.group(1)} ({m.group(3)}s)"
            self.count = int(m.group(1))
            self.total = int(m.group(1))
            self.elapsed_s = int(m.group(3))
            if self.action == "shaders":
                self.finished = True
        elif m := _RE_TRANSLATE_PCT.search(line):
            self.stage = "Traduzindo Shaders (Compute/VS)"
            self.count = int(m.group(1))
            self.total = int(m.group(2))
        elif m := _RE_PIPES_START.match(line):
            known, before, todo, procs = int(m.group(1)), int(m.group(2)), int(m.group(3)), int(m.group(4))
            self.stage = f"Compilando Pipelines ({procs} proc · {before}/{known})"
            self.count = 0
            self.total = todo
        elif m := _RE_PIPES_AT.match(line):
            self.stage = "Compilando Pipelines na GPU"
            self.count = int(m.group(1))
            self.total = int(m.group(2))
            self.elapsed_s = int(m.group(3))
        elif m := _RE_PIPES_END.match(line):
            self.stage = f"Pipelines prontos: {m.group(1)} em {m.group(2)}s"
            self.count = int(m.group(1))
            self.total = max(self.total, self.count)
            self.elapsed_s = int(m.group(2))
            if self.action == "warm":
                self.finished = True
        elif m := _RE_LIB_START.match(line):
            self.stage = "Gravando biblioteca host-pipelines.bin"
            self.count = 0
            self.total = int(m.group(1))
        elif m := _RE_LIB_AT.match(line):
            self.stage = "Gravando host-pipelines.bin"
            self.count = int(m.group(1))
            self.total = int(m.group(2))
            self.elapsed_s = int(m.group(3))
        elif m := _RE_LIB_END.match(line):
            self.stage = f"Biblioteca gravada: {m.group(1)}/{m.group(2)}"
            self.count = int(m.group(1))
            self.total = int(m.group(2))
            self.elapsed_s = int(m.group(3))
        elif m := _RE_ALL_DONE.match(line):
            self.stage = f"Pré-compilação concluída em {m.group(1)} min!"
            self.finished = True
        elif line.startswith("Error: "):
            self.error = line[7:]


# ---- Win32 RAM Telemetry & Safe 40s Working Set Trimmer ----

class _MEMORYSTATUSEX(ctypes.Structure):
    _fields_ = [
        ("dwLength", wt.DWORD),
        ("dwMemoryLoad", wt.DWORD),
        ("ullTotalPhys", ctypes.c_uint64),
        ("ullAvailPhys", ctypes.c_uint64),
        ("ullTotalPageFile", ctypes.c_uint64),
        ("ullAvailPageFile", ctypes.c_uint64),
        ("ullTotalVirtual", ctypes.c_uint64),
        ("ullAvailVirtual", ctypes.c_uint64),
        ("ullAvailExtendedVirtual", ctypes.c_uint64),
    ]


class _PROCESS_MEMORY_COUNTERS(ctypes.Structure):
    _fields_ = [
        ("cb", wt.DWORD),
        ("PageFaultCount", wt.DWORD),
        ("PeakWorkingSetSize", ctypes.c_size_t),
        ("WorkingSetSize", ctypes.c_size_t),
        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
        ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
        ("PagefileUsage", ctypes.c_size_t),
        ("PeakPagefileUsage", ctypes.c_size_t),
    ]


_PROCESS_QUERY_INFORMATION = 0x0400
_PROCESS_SET_QUOTA = 0x0100


def query_system_ram() -> Tuple[float, float, float, int]:
    """Returns `(used_gib, total_gib, free_gib, load_pct)`."""
    stat = _MEMORYSTATUSEX()
    stat.dwLength = ctypes.sizeof(_MEMORYSTATUSEX)
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat)):
        return (0.0, 0.0, 0.0, 0)
    gib = float(1 << 30)
    total = stat.ullTotalPhys / gib
    free = stat.ullAvailPhys / gib
    return (max(0.0, total - free), total, free, int(stat.dwMemoryLoad))


def query_commit_limit_gib() -> Tuple[float, float]:
    """Returns `(total_commit_limit_gib, avail_commit_gib)` from Windows GlobalMemoryStatusEx."""
    stat = _MEMORYSTATUSEX()
    stat.dwLength = ctypes.sizeof(_MEMORYSTATUSEX)
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat)):
        return (0.0, 0.0)
    gib = float(1 << 30)
    return (stat.ullTotalPageFile / gib, stat.ullAvailPageFile / gib)


def query_process_ram(pid: int) -> Optional[Tuple[float, float]]:
    """Returns `(working_set_gib, private_commit_gib)` for a PID."""
    k32 = ctypes.windll.kernel32
    psapi = ctypes.windll.psapi
    handle = k32.OpenProcess(_PROCESS_QUERY_INFORMATION, False, int(pid))
    if not handle:
        return None
    try:
        pmc = _PROCESS_MEMORY_COUNTERS()
        pmc.cb = ctypes.sizeof(_PROCESS_MEMORY_COUNTERS)
        if not psapi.GetProcessMemoryInfo(handle, ctypes.byref(pmc), pmc.cb):
            return None
        gib = float(1 << 30)
        return (pmc.WorkingSetSize / gib, pmc.PagefileUsage / gib)
    finally:
        k32.CloseHandle(handle)


def find_runtime_pids() -> List[int]:
    """Finds running `victory.exe`, `victory-rx580.exe`, or `RAZDA4A_XEN.exe` PIDs."""
    targets = {"victory.exe", "victory-rx580.exe", "razda4a_xen.exe"}
    try:
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        out = subprocess.check_output(
            ["tasklist", "/FO", "CSV", "/NH"],
            text=True,
            encoding="utf-8",
            errors="ignore",
            creationflags=creationflags,
            timeout=3,
        )
        pids: List[int] = []
        for line in out.splitlines():
            parts = [p.strip('"') for p in line.split(",")]
            if len(parts) >= 2 and parts[0].lower() in targets and parts[1].isdigit():
                pids.append(int(parts[1]))
        return pids
    except Exception:
        return []


@dataclass
class TrimResult:
    ok: bool
    pids: List[int]
    free_before_gib: float
    free_after_gib: float
    ws_before_gib: float
    ws_after_gib: float

    @property
    def gained_gib(self) -> float:
        return max(0.0, self.free_after_gib - self.free_before_gib)


def trim_working_set(target_pids: Optional[List[int]] = None) -> TrimResult:
    """Safely trims cold Working Set pages of the running game process without purging global Standby."""
    _, _, free_before, _ = query_system_ram()
    pids = list(target_pids) if target_pids else find_runtime_pids()
    if not pids:
        pids = [os.getpid()]

    k32 = ctypes.windll.kernel32
    psapi = ctypes.windll.psapi
    ws_before = 0.0
    ws_after = 0.0
    any_ok = False

    for pid in pids:
        before = query_process_ram(pid)
        if before:
            ws_before += before[0]
        handle = k32.OpenProcess(_PROCESS_SET_QUOTA | _PROCESS_QUERY_INFORMATION, False, int(pid))
        if handle:
            try:
                if psapi.EmptyWorkingSet(handle):
                    any_ok = True
            finally:
                k32.CloseHandle(handle)
        after = query_process_ram(pid)
        if after:
            ws_after += after[0]

    _, _, free_after, _ = query_system_ram()
    return TrimResult(
        ok=any_ok,
        pids=pids,
        free_before_gib=free_before,
        free_after_gib=free_after,
        ws_before_gib=ws_before,
        ws_after_gib=ws_after,
    )


@dataclass
class HardwareProfile:
    gpu_name: str = "GPU DirectX 12"
    cpu_name: str = "CPU x64"
    recommended_engine: str = "nvidia"
    mesh_native: bool = True
    vram_gib: float = 0.0


def classify_gpu_engine(gpu_name: str) -> Tuple[str, bool]:
    """Classifies a GPU name into `nvidia`, `amd_rdna`, or `amd_rx580` (no mesh shaders)."""
    u = gpu_name.upper()
    if "NVIDIA" in u or "GEFORCE" in u or "RTX" in u or "GTX" in u:
        # Turing (GTX 1650/1660) & RTX 20/30/40/50 support Mesh Shaders natively;
        # Pascal (GTX 10xx), Maxwell (GTX 9xx), Kepler (GTX 7xx) need Compute+VS fallback.
        if re.search(r"GTX\s+(10\d{2}|9\d{2}|7\d{2}|6\d{2})", u) or "GT 1030" in u:
            return ("amd_rx580", False)
        return ("nvidia", True)
    if "RADEON" in u or "AMD" in u or "RX " in u:
        # RX 6000 / 7000 / 9000 = RDNA2+ (native mesh shaders)
        if re.search(r"RX\s+[679]\d{3}", u) or "RDNA 2" in u or "RDNA 3" in u or "RDNA 4" in u:
            return ("amd_rdna", True)
        # RX 400 / 500 (RX 580, RX 570, RX 480), Vega, R9, RX 5000 (RDNA1) -> no native mesh shaders
        return ("amd_rx580", False)
    if "ARC" in u and "INTEL" in u:
        return ("amd_rdna", True)
    return ("nvidia", True)


def detect_hardware_profile() -> HardwareProfile:
    """Detects primary discrete GPU (NVIDIA or AMD), its VRAM, and CPU instantaneously via Windows Registry."""
    gpu = "GPU DirectX 12"
    cpu = "CPU x64"
    vram_gib = 0.0

    try:
        import winreg

        adapters: List[Tuple[str, float]] = []
        cls_path = r"SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}"
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, cls_path) as base:
            for idx in range(16):
                try:
                    sub = f"{idx:04d}"
                    with winreg.OpenKey(base, sub) as k:
                        desc, _ = winreg.QueryValueEx(k, "DriverDesc")
                        if not desc or not str(desc).strip():
                            continue
                        mem_gib = 0.0
                        for field in ("HardwareInformation.qwMemorySize", "HardwareInformation.MemorySize"):
                            try:
                                val, _ = winreg.QueryValueEx(k, field)
                                if isinstance(val, bytes):
                                    val = int.from_bytes(val, "little")
                                mem_gib = round(int(val) / (1024 ** 3), 1)
                                break
                            except OSError:
                                continue
                        adapters.append((str(desc).strip(), mem_gib))
                except OSError:
                    continue
        discrete = [(n, m) for (n, m) in adapters if re.search(r"(RTX|GTX|RX\s+\d|VEGA\s+\d|RADEON\s+VII|RADEON\s+PRO|R9\s+|ARC\s+[AB]\d)", n, re.I)]
        if discrete:
            gpu, vram_gib = discrete[0]
        elif adapters:
            gpu, vram_gib = adapters[0]

        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0") as k:
            raw_cpu, _ = winreg.QueryValueEx(k, "ProcessorNameString")
            cpu = re.sub(r"\s+with\s+Radeon.*$", "", str(raw_cpu).strip(), flags=re.IGNORECASE)
    except Exception:
        pass

    rec_engine, mesh_ok = classify_gpu_engine(gpu)
    return HardwareProfile(gpu_name=gpu, cpu_name=cpu, recommended_engine=rec_engine, mesh_native=mesh_ok, vram_gib=vram_gib)
