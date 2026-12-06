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
import tempfile
import time
import zipfile
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Tuple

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
DEFAULT_POTATO_EXE = _first_existing(
    APP_ROOT / "bin-v22-potato" / "victory.exe",
    LAB_DIR / "bin-v22-potato" / "victory.exe",
    fallback=DEFAULT_NVIDIA_EXE,
)
DEFAULT_LARP_EXE = _first_existing(
    APP_ROOT / "bin-larp-8gb" / "larp.exe",
    LAB_DIR / "bin-larp-8gb" / "larp.exe",
    Path(r"D:\VIctory-RTX3060-Lab\larp-v1.1.6\Larp\bin\larp.exe"),
    fallback=APP_ROOT / "bin-larp-8gb" / "larp.exe",
)
DEFAULT_LARP_CACHE_DIR = _first_existing(
    Path(r"D:\VIctory-RTX3060-Lab\larp-v1.1.6\cache-shared"),
    APP_ROOT / "teste-manual" / "cache-larp-8gb",
    LAB_DIR / "teste-manual" / "cache-larp-8gb",
    fallback=DECK_USER_HOME / "cache-larp-8gb",
)
DEFAULT_LARP_SETTINGS_SRC = _first_existing(
    APP_ROOT / "perf-profiles" / "larp-bonito-settings.ini",
    LAB_DIR / "perf-profiles" / "larp-bonito-settings.ini",
    fallback=APP_ROOT / "perf-profiles" / "larp-bonito-settings.ini",
)
DEFAULT_LARP_RT_SKIP_FILE = _first_existing(
    APP_ROOT / "perf-profiles" / "larp-rt-shadow-skip.txt",
    LAB_DIR / "perf-profiles" / "larp-rt-shadow-skip.txt",
    fallback=APP_ROOT / "perf-profiles" / "larp-rt-shadow-skip.txt",
)
LARP_RT_SHADOW_SKIP_HASHES = (
    "0873f80dd84a3c5c,17829ac71aab4e8d,32ed072b9f845048,"
    "559d9f0184e15fe3,a1b20bc47e3c9597,afeea48bbb9913ad,e8c962358d862e3f"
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
DEFAULT_POTATO_SETTINGS_SRC = _first_existing(
    APP_ROOT / "perf-profiles" / "settings-optijuegos-ultra.xml",
    LAB_DIR / "perf-profiles" / "settings-optijuegos-ultra.xml",
    APP_ROOT / "perf-profiles" / "settings-optijuegos-lowram.xml",
    LAB_DIR / "perf-profiles" / "settings-optijuegos-lowram.xml",
    fallback=APP_ROOT / "perf-profiles" / "settings-optijuegos-ultra.xml",
)
DEFAULT_BONITO_SETTINGS_SRC = _first_existing(
    APP_ROOT / "perf-profiles" / "settings-bonito-onda23.xml",
    LAB_DIR / "perf-profiles" / "settings-bonito-onda23.xml",
    fallback=DEFAULT_POTATO_SETTINGS_SRC,
)
POTATO_PRESETS = frozenset({"potato", "rdna_potato", "rx580_potato"})
BONITO_PRESETS = frozenset({"bonito", "rdna_bonito"})
DEFAULT_SKIP_FILE = _first_existing(
    APP_ROOT / "perf-profiles" / "skip-perfil25-competitivo-v18.txt",
    LAB_DIR / "perf-profiles" / "skip-perfil25-competitivo-v18.txt",
    fallback=APP_ROOT / "perf-profiles" / "skip-perfil25-competitivo-v18.txt",
)
DEFAULT_BONITO_SKIP_FILE = _first_existing(
    APP_ROOT / "perf-profiles" / "skip-bonito-20fps.txt",
    LAB_DIR / "perf-profiles" / "skip-bonito-20fps.txt",
    APP_ROOT / "perf-profiles" / "skip-bonito-cpu.txt",
    LAB_DIR / "perf-profiles" / "skip-bonito-cpu.txt",
    fallback=DEFAULT_SKIP_FILE,
)
DEFAULT_POTATO_SKIP_FILE = _first_existing(
    APP_ROOT / "perf-profiles" / "skip-optijuegos-v3.txt",
    LAB_DIR / "perf-profiles" / "skip-optijuegos-v3.txt",
    APP_ROOT / "perf-profiles" / "skip-optijuegos-nuclear.txt",
    LAB_DIR / "perf-profiles" / "skip-optijuegos-nuclear.txt",
    APP_ROOT / "perf-profiles" / "skip-optijuegos-ultra.txt",
    LAB_DIR / "perf-profiles" / "skip-optijuegos-ultra.txt",
    fallback=DEFAULT_SKIP_FILE,
)
DEFAULT_CITIZEN_DIR = _first_existing(
    APP_ROOT / "mods" / "citizen",
    LAB_DIR / "mods" / "citizen",
    fallback=APP_ROOT / "mods" / "citizen",
)
DEFAULT_CITIZEN_BONITO_DIR = _first_existing(
    APP_ROOT / "mods" / "citizen-bonito",
    LAB_DIR / "mods" / "citizen-bonito",
    fallback=APP_ROOT / "mods" / "citizen-bonito",
)
DEFAULT_MIRROR_URL = "https://pub-3e8b947dfd114740b19baa93ab199388.r2.dev"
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
        "short": "Onda 24 · larp 8GB · v22",
        "header": "NVIDIA RTX — ONDA 24 (LARP 8 GB v1.1.11 + v22)",
        "tech": "ZERO-UMA LARP 8GB (CPU<=75% · VRAM ~4.6GB) · v22 PORT1 · DLSS",
        "accent": (16, 217, 142),
        "accent2": (56, 189, 248),
        "hex": "#10D98E",
        "hex2": "#38BDF8",
    },
    "amd_rdna": {
        "name": "AMD RDNA2+",
        "short": "RX 6000-9000 · Wave64",
        "header": "AMD RDNA2+ — WAVE64 NATIVO + PORT1",
        "tech": "RX 6000 / 7000 / 9000 · INFINITY CACHE · ONDA 22",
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
        "bonito": {
            "label": "BONITO 20+ FPS",
            "subtitle": "1080p · larp 8GB Zero-UMA · 100% Tex",
            "dlss_mode": "performance",
            "dlss_preset": "k",
            "framegen": "off",
            "console": "series-s",
            "fps_max": "60",
            "ambient": "0.75",
            "rage_low_shadows": "off",
            "rage_no_shadows": True,
            "rage_low_volumetric": True,
            "rage_lod_scale": "0.09",
            "rage_small_cull": "24.0",
            "rage_vehicle_lod": "5.0",
            "rage_foliage_turbo": True,
            "rage_flat_textures": "off",
            "rage_subrender_threads": "2",
            "citizen_fps_pack": True,
            "rage_cpu_cull": "2",
        },
        "nitido": {
            "label": "v22 NÍTIDO",
            "subtitle": "1080p · Sombras 1024px · PORT1",
            "dlss_mode": "performance",
            "dlss_preset": "k",
            "framegen": "off",
            "console": "series-s",
            "fps_max": "60",
            "ambient": "0.8",
            "rage_low_shadows": "2",
            "rage_no_shadows": False,
            "rage_low_volumetric": True,
            "rage_lod_scale": "0.25",
            "rage_small_cull": "2.0",
            "rage_vehicle_lod": "2.0",
            "rage_foliage_turbo": True,
            "rage_flat_textures": "off",
            "rage_subrender_threads": "auto",
            "citizen_fps_pack": False,
            "rage_cpu_cull": "off",
        },
        "qualidade": {
            "label": "v22 ORIGINAL",
            "subtitle": "1080p · Bal K · RAGE 9 Stock",
            "dlss_mode": "balanced",
            "dlss_preset": "k",
            "framegen": "off",
            "console": "series-s",
            "fps_max": "60",
            "ambient": "0.8",
            "rage_low_shadows": "off",
            "rage_no_shadows": False,
            "rage_low_volumetric": False,
            "rage_lod_scale": "off",
            "rage_small_cull": "off",
            "rage_vehicle_lod": "off",
            "rage_foliage_turbo": False,
            "rage_flat_textures": "off",
            "rage_subrender_threads": "auto",
            "citizen_fps_pack": False,
            "rage_cpu_cull": "off",
        },
        "potato": {
            "label": "POTATO MÁXIMO",
            "subtitle": "Sem Sombras · Chão 1x1 · PORT1",
            "dlss_mode": "ultraperformance",
            "dlss_preset": "k",
            "framegen": "off",
            "console": "series-s",
            "fps_max": "60",
            "ambient": "0.6",
            "rage_low_shadows": "off",
            "rage_no_shadows": True,
            "rage_low_volumetric": True,
            "rage_lod_scale": "0.035",
            "rage_small_cull": "48.0",
            "rage_vehicle_lod": "8.0",
            "rage_foliage_turbo": True,
            "rage_flat_textures": "auto",
            "rage_subrender_threads": "2",
            "citizen_fps_pack": True,
            "rage_cpu_cull": "2",
        },
    },
    "amd_rdna": {
        "rdna_bonito": {
            "label": "RDNA BONITO 20+",
            "subtitle": "1080p · larp 8GB Zero-UMA · Wave64",
            "amd_vram_safe": False,
            "framegen": "off",
            "console": "series-s",
            "fps_max": "60",
            "ambient": "0.75",
            "rage_low_shadows": "off",
            "rage_no_shadows": True,
            "rage_low_volumetric": True,
            "rage_lod_scale": "0.09",
            "rage_small_cull": "24.0",
            "rage_vehicle_lod": "5.0",
            "rage_foliage_turbo": True,
            "rage_flat_textures": "off",
            "rage_subrender_threads": "2",
            "citizen_fps_pack": True,
            "rage_cpu_cull": "2",
        },
        "equilibrado": {
            "label": "RDNA EQUILIBRADO",
            "subtitle": "1080p · Sombras 1024px · Sem FG",
            "amd_vram_safe": False,
            "framegen": "off",
            "console": "series-s",
            "fps_max": "60",
            "ambient": "0.8",
            "rage_low_shadows": "2",
            "rage_no_shadows": False,
            "rage_low_volumetric": True,
            "rage_lod_scale": "0.25",
            "rage_small_cull": "2.0",
            "rage_vehicle_lod": "2.0",
            "rage_foliage_turbo": True,
            "rage_flat_textures": "off",
            "rage_subrender_threads": "auto",
            "citizen_fps_pack": False,
            "rage_cpu_cull": "off",
        },
        "seguro8gb": {
            "label": "RDNA 8GB SEGURO",
            "subtitle": "720p · VRAM Contida · Sem FG",
            "amd_vram_safe": True,
            "framegen": "off",
            "console": "series-s",
            "fps_max": "60",
            "ambient": "0.8",
            "rage_low_shadows": "2",
            "rage_no_shadows": False,
            "rage_low_volumetric": True,
            "rage_lod_scale": "0.25",
            "rage_small_cull": "4.5",
            "rage_vehicle_lod": "2.0",
            "rage_foliage_turbo": True,
            "rage_flat_textures": "off",
            "rage_subrender_threads": "auto",
            "citizen_fps_pack": False,
            "rage_cpu_cull": "off",
        },
        "rdna_potato": {
            "label": "POTATO MÁXIMO",
            "subtitle": "Sem Sombras · Chão 1x1 · PORT1",
            "amd_vram_safe": True,
            "framegen": "off",
            "console": "series-s",
            "fps_max": "60",
            "ambient": "0.6",
            "rage_low_shadows": "off",
            "rage_no_shadows": True,
            "rage_low_volumetric": True,
            "rage_lod_scale": "0.035",
            "rage_small_cull": "48.0",
            "rage_vehicle_lod": "8.0",
            "rage_foliage_turbo": True,
            "rage_flat_textures": "auto",
            "rage_subrender_threads": "2",
            "citizen_fps_pack": True,
            "rage_cpu_cull": "2",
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
        "rx580_potato": {
            "label": "POTATO 4GB",
            "subtitle": "Sem Sombra/Matos · 4GB VRAM",
            "rx580_fsr": "ultra-performance",
            "rx580_output": "1280x720",
            "rx580_mip_drop": 3,
            "rx580_audio_off": True,
            "rx580_force_fallback": True,
            "rx580_quality_cut": True,
            "rx580_sun_shadow": False,
            "console": "series-s",
        },
    },
}


@dataclass
class LauncherConfig:
    engine: str = "nvidia"  # "nvidia" | "amd_rdna" | "amd_rx580"
    preset: str = "nitido"
    game_dir: str = str(DEFAULT_GAME_DIR)
    victory_exe: str = str(DEFAULT_NVIDIA_EXE)
    potato_exe: str = str(DEFAULT_POTATO_EXE)
    larp_exe: str = str(DEFAULT_LARP_EXE)
    larp_cache_dir: str = str(DEFAULT_LARP_CACHE_DIR)
    use_larp_for_bonito: bool = True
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
    framegen: str = "off"  # "off" | "fsr" | "dlss"
    framegen_mult: int = 2  # 2..6 (RTX 40: 2x, RTX 50: up to 6x)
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
    rage_no_shadows: bool = False  # VICTORY_NO_SHADOWS=1 (desliga sombras do sol/mundo p/ +FPS)
    rage_low_volumetric: bool = True  # VICTORY_LOW_VOLUMETRIC=1 (128px / 7 mips)
    rage_lod_scale: str = "0.25"  # "0.01" | "0.035" | "0.06" | "0.15" | "0.25" | "0.35" | "0.5" | "off"
    rage_small_cull: str = "2.0"  # "1.0" | "2.0" | "4.5" | "16.0" | "48.0" | "96.0" | "off"
    rage_vehicle_lod: str = "2.0"  # "8.0" | "4.0" | "2.0" | "1.0" | "off"
    rage_foliage_turbo: bool = True  # Hydra stage15: volumetric_quality=0, tree_quality=0, tree_tess=0, grass_shadows=0, shadow_extras=0, tess_low=1
    rage_flat_textures: str = "auto"  # "auto" | "on" (1x1 chão/paredes lisos) | "off"
    rage_subrender_threads: str = "auto"  # "auto" | "2" (6-core sweet spot) | "4"
    shadow_lift: str = "0"  # "0" | "0.03" | "0.06" | "0.09" | "0.15" | "0.21" | "0.3"
    f4_modmenu_open: str = "off"  # "off" | "3d" (abre ao entrar no 3D) | "1" (abre no boot)
    citizen_fps_pack: bool = False  # FiveM-style loose-file VFS mods/citizen override (VICTORY_CITIZEN_DIR)
    rage_cpu_cull: str = "off"  # "off" | "1" (Viewports OFF) | "2" (Low Pop 1/1/2) | "3" (Zero Spawn 0/0/0)
    # Engine submission, HDD Turbo & CPU tuning options (v21 + Onda 21 CPU ports)
    hdd_mode: str = "auto"  # "auto" (Win32 seek-penalty detect) | "on" (force Modo HD Turbo) | "off" (force SSD)
    fast_cores: bool = True
    title_priority_max: str = "0"  # "0" (Normal — Onda 21 anti-starvation) | "1" (AboveNormal) | "off"
    heap_hooks: str = "auto"  # "auto" | "on" (VICTORY_HEAP_HOOKS=1) | "off"
    submit_split: str = "auto"  # "auto" | "on" (split + core isolado) | "off"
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
    # GitHub Auto-Updater & Backup Mirror settings
    github_repo: str = "luiksksk/public-changes-dedsec"
    github_branch: str = "main"
    github_token: str = ""
    mirror_url: str = DEFAULT_MIRROR_URL

    def is_potato_preset(self) -> bool:
        return self.preset in POTATO_PRESETS

    def is_bonito_preset(self) -> bool:
        return self.preset in BONITO_PRESETS

    def uses_larp(self) -> bool:
        return (
            self.engine in ("nvidia", "amd_rdna")
            and self.is_bonito_preset()
            and bool(self.use_larp_for_bonito)
            and bool(self.larp_exe)
            and Path(self.larp_exe).exists()
        )

    def active_exe(self) -> str:
        if self.uses_larp():
            return self.larp_exe
        if self.engine == "amd_rx580":
            return self.rx580_exe
        # Respect an explicitly customized non-legacy engine binary if the user chose one in Settings
        legacy_dirs = {"bin-v21-pgo", "bin-v20-pgo", "bin-v19-pgo"}
        cur = self.amd_rdna_exe if self.engine == "amd_rdna" else self.victory_exe
        if cur and Path(cur).parent.name not in legacy_dirs and Path(cur).exists():
            return cur
        # Route ALL NVIDIA & AMD RDNA presets to our Onda 22 PGO binary (bin-v22-potato\victory.exe) when staged
        if self.potato_exe and Path(self.potato_exe).exists():
            return self.potato_exe
        return cur

    def active_cache_dir(self) -> str:
        if self.uses_larp():
            return self.larp_cache_dir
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
            legacy_alias = {"maxfps": "bonito", "fsr2x": "rdna_bonito"}.get(key)
            if legacy_alias and legacy_alias in presets:
                key = legacy_alias
            else:
                return
        p = presets[key]
        self.preset = key
        for k, v in p.items():
            if hasattr(self, k):
                setattr(self, k, v)

    def save(self, path: Path = CONFIG_PATH) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(asdict(self), indent=2, ensure_ascii=False), encoding="utf-8")

    @classmethod
    def load(cls, path: Path = CONFIG_PATH) -> "LauncherConfig":
        if not path.exists():
            return cls()
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            valid = {f.name for f in cls.__dataclass_fields__.values()}
            filtered = {k: v for k, v in raw.items() if k in valid}
            cfg = cls(**filtered)
            if cfg.engine not in ENGINE_META:
                cfg.engine = "nvidia"
            cfg.mem_clean_interval_s = max(10, min(600, int(cfg.mem_clean_interval_s)))
            cfg.warm_jobs = max(1, min(12, int(cfg.warm_jobs)))
            cfg.shader_jobs = max(1, min(16, int(cfg.shader_jobs)))
            cfg.rx580_mip_drop = max(0, min(3, int(cfg.rx580_mip_drop)))
            cfg.framegen_mult = max(2, min(6, int(cfg.framegen_mult)))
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
            # Auto-upgrade saved v19/v20 paths to v21 PGO (or v20) when staged locally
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
            if cfg.hdd_mode not in ("auto", "on", "off"):
                cfg.hdd_mode = "auto"
                repaired = True
            if cfg.rage_cpu_cull not in ("off", "1", "2", "3"):
                cfg.rage_cpu_cull = "off"
                repaired = True
            if cfg.rage_flat_textures not in ("auto", "on", "off"):
                cfg.rage_flat_textures = "auto"
                repaired = True
            if cfg.rage_subrender_threads not in ("auto", "2", "4"):
                cfg.rage_subrender_threads = "auto"
                repaired = True
            if cfg.f4_modmenu_open not in ("off", "3d", "1"):
                cfg.f4_modmenu_open = "off"
                repaired = True
            if cfg.title_priority_max not in ("0", "1", "off"):
                cfg.title_priority_max = "0"
                repaired = True
            if cfg.heap_hooks not in ("auto", "on", "off"):
                cfg.heap_hooks = "auto"
                repaired = True
            if cfg.submit_split not in ("auto", "on", "off"):
                cfg.submit_split = "auto"
                repaired = True
            if cfg.preset not in ENGINE_PRESETS.get(cfg.engine, {}):
                legacy_alias = {"maxfps": "bonito", "fsr2x": "rdna_bonito"}.get(cfg.preset)
                if legacy_alias and legacy_alias in ENGINE_PRESETS.get(cfg.engine, {}):
                    cfg.preset = legacy_alias
                else:
                    cfg.preset = next(iter(ENGINE_PRESETS[cfg.engine]))
                repaired = True
            if repaired:
                try:
                    cfg.save(path)
                except OSError:
                    pass
            return cfg
        except Exception:
            return cls()


def resolve_citizen_dir(cfg: LauncherConfig) -> Optional[Path]:
    """Returns the FiveM-style `mods/citizen` override directory if present."""
    candidates = [
        Path(cfg.active_exe()).parent.parent / "mods" / "citizen",
        APP_ROOT / "mods" / "citizen",
        LAB_DIR / "mods" / "citizen",
        DEFAULT_CITIZEN_DIR,
    ]
    for p in candidates:
        if p.is_dir():
            return p
    return None


def resolve_citizen_bonito_dir(cfg: LauncherConfig) -> Optional[Path]:
    """Returns `mods/citizen-bonito` (Bonito-safe VFS overrides preserving full foliage/lighting) if present."""
    candidates = [
        Path(cfg.active_exe()).parent.parent / "mods" / "citizen-bonito",
        APP_ROOT / "mods" / "citizen-bonito",
        LAB_DIR / "mods" / "citizen-bonito",
        DEFAULT_CITIZEN_BONITO_DIR,
    ]
    for p in candidates:
        if p.is_dir():
            return p
    return None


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


def detect_drive_is_hdd(path: str | Path) -> Optional[bool]:
    """Zero-admin Win32 query (`IOCTL_STORAGE_QUERY_PROPERTY` / `StorageDeviceSeekPenaltyProperty`)
    returning `True` for a mechanical spinning HDD, `False` for SSD/NVMe, or `None` if unknown."""
    letter = _extract_drive_letter(path)
    if not letter:
        return None
    if letter in _DRIVE_HDD_CACHE:
        return _DRIVE_HDD_CACHE[letter]
    result: Optional[bool] = None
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
            finally:
                k32.CloseHandle(handle)
    except Exception:
        result = None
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
    detected_dxgi_index: Optional[int] = None,
) -> Dict[str, str]:
    """Builds the exact verified environment for NVIDIA RTX, AMD RDNA2+, or AMD RX 580 (No Mesh Shaders).
    Adapts threads, memory pools, and discrete GPU adapter selection across 6GB RTX 2060, 12GB RTX 3060,
    high-core/32GB+ PCs (e.g. i9-14900K + RTX 5070), AMD RDNA2+, and AMD RX 580 (16GB & 32GB PCs)."""
    src = base_env if base_env is not None else dict(os.environ)
    env = {k: v for k, v in src.items() if not k.startswith("VICTORY_")}
    cooldown = str(max(10, int(cfg.mem_clean_interval_s)))

    # Pin discrete GPU via BOTH VICTORY_ADAPTER (VIctory-NVIDIA v21) and VICTORY_D3D12_ADAPTER
    # (bymsec/victory-rx580 create_preferred_device()!). Setting VICTORY_D3D12_ADAPTER to the real DXGI
    # hardware adapter name bypasses the SM 6.6 filter and prevents RX 580 / RX 580 2048SP from falling back
    # to iGPU or software WARP (0% GPU usage + 100% SSD pagefile thrash)!
    gpu_u = detected_gpu_name.upper()
    is_discrete_gpu = bool(
        detected_gpu_name
        and re.search(r"(RTX|GTX|RX\s+\d|VEGA\s+\d|RADEON\s+VII|RADEON\s+PRO|R9\s+|ARC\s+[AB]\d)", gpu_u)
    )
    if is_discrete_gpu:
        env["VICTORY_ADAPTER"] = detected_gpu_name
        env["VICTORY_D3D12_ADAPTER"] = detected_gpu_name
    elif detected_dxgi_index is not None:
        env["VICTORY_D3D12_ADAPTER"] = str(detected_dxgi_index)
    env["VICTORY_WARP"] = "0"
    env["VICTORY_D3D12_WARP"] = "0"

    # Resolve mechanical HDD vs SSD/NVMe storage plan (Modo HD Turbo + Hybrid SSD+HDD guard)
    plan = storage_plan if storage_plan is not None else resolve_storage_plan(cfg)
    hdd_active = bool(plan.get("hdd_turbo_active", False))
    eff_stream_dir = str(plan.get("effective_stream_cache_dir", ""))
    eff_stream_mb = str(plan.get("effective_stream_cache_mb", "0"))

    if cfg.engine == "amd_rx580":
        # Match exact runtime flavor: simo-rx580 v0.2.4 (OldWolf-rx580-simo.zip -> rx580/run_rx580.ps1)
        # vs legacy rx580-main-fps (translate --cache). Never pass legacy VICTORY_GI_STANDIN_SKIP=1 or
        # VICTORY_MESH_POOL_MB=8 into simo-rx580 (causes black 3D scenes & dropped meshes!).
        rx_flavor = _rx580_cli_flavor(cfg.rx580_exe)
        rx_out = cfg.rx580_output if cfg.rx580_output in ("1280x720", "1600x900", "1920x1080") else "1280x720"
        ram_gib_rx = detected_ram_gib if detected_ram_gib > 0.5 else query_system_ram()[1]
        low_ram_rx = ram_gib_rx <= 18.0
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
                # Exact tested 8 GB RX 580 residency & texture pool + v0.2.4 16 GB RAM / anti-SSD-100% fixes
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
                # Cap L0 shared-RAM overflow on 16 GB PCs (2048 vs 4096 MiB) to stop SSD 100% pagefile thrash!
                "VICTORY_L0_MAX_MB": "2048" if low_ram_rx else "4096",
                "VICTORY_CARD_ROOM_FOR_TARGETS_MB": "384",
                "VICTORY_CARD_ROOM_FOR_BUFFERS": "0",
                "VICTORY_CARD_BUFFERS_MIN_MB": "1",
                "VICTORY_BAKE_TEXTURES_MS": "8000",
                "VICTORY_TEXTURE_NO_WAIT": "1",
                # bymsec/victory-rx580 v0.2.1-v0.2.4 RAM & GPU wins:
                # - ALLOCATOR_POOL=1 cuts RAM 20->16.3 GB & GPU shared 7.3->4.3 GB (stops 16 GB SSD 100% crash!)
                # - SKIP_WC_LAND=1 + SKIP_WC_COMPARE=1 frees ~2 GB VRAM & lifts RX 580 FPS
                # - WINDOW_KB=512 + FREE_RESET=1 + PLACED_NORMAL=1 returns freed memory to Windows faster
                "VICTORY_ALLOCATOR_POOL": "1",
                "VICTORY_FREE_RESET": "1",
                "VICTORY_WINDOW_KB": "512",
                "VICTORY_WINDOW_TAILS": "1",
                "VICTORY_PLACED_NORMAL": "1",
                "VICTORY_SKIP_WC_LAND": "1",
                "VICTORY_SKIP_WC_COMPARE": "1",
                "VICTORY_CARD_CPU_LAZY": "1",
                "VICTORY_CARD_CPU_HEAP": "1",
                "VICTORY_CARD_CPU_FILE": "0",
                "VICTORY_WS_TRIM_MB": str(cfg.mem_clean_threshold_mb) if cfg.mem_clean_enabled else "0",
                "VICTORY_WS_TRIM_COOLDOWN_S": cooldown,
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
        if cfg.is_potato_preset():
            # Modo Potato 4GB/8GB RAM for RX 580, Radeon Pro 5300M (MacBook), Vega & GTX 10
            env.update(
                {
                    "VICTORY_LOW_MEM": "potato",
                    "VICTORY_L0_MAX_MB": "1024",
                    "VICTORY_POOL_SPARE_BLOCKS": "1",
                    "VICTORY_POOL_STAGING_BLOCKS": "1",
                    "VICTORY_RIPE_BLOCKS": "0",
                    "VICTORY_TEXTURE_KEEP": "1",
                    "VICTORY_TEXTURE_MAX": "256",
                    "VICTORY_LEVELS_ON_DEMAND": "1",
                    "VICTORY_CARD_ROOM_FOR_TARGETS_MB": "256",
                    "VICTORY_MESH_SLOT_MB": "16",
                    "VICTORY_THIN_THREADS": "2",
                    "VICTORY_WS_TRIM_MB": "2560",
                    "VICTORY_WS_TRIM_COOLDOWN_S": "5",
                    "VICTORY_WINDOW_MAX": "1280x720",
                    "VICTORY_SWAPCHAIN_MAX": "1280x720",
                }
            )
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
    thin_threads = "8" if high_end_cpu else "3"
    wide_threads = "6" if high_end_cpu else "2"
    land_threads = "4" if high_end_cpu else "2"

    dlss_active = (not is_amd) and (cfg.dlss_mode != "off") and has_sl
    dlss_fg_on = (cfg.framegen == "dlss") and dlss_active
    fsr_fg_on = (cfg.framegen == "fsr") and has_ffx

    # Onda 22 breakthrough: xmem.rs (189051c) unlocks VICTORY_PORT_CONSTANTS=1 (185 MiB in-place)
    # on BOTH NVIDIA RTX (Ampere driver 621.40+) AND AMD RDNA2+ (PCIe uploads -65%, SUB -6 ms, 0 errors)!
    if cfg.port_constants_mode == "on":
        port_const = "1"
    elif cfg.port_constants_mode == "off":
        port_const = "0"
    else:
        port_const = "1"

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
            "VICTORY_ASK_FIRST": "0",
            "VICTORY_ASK_JOIN_COST": "0",
            "VICTORY_RECHECK_SOON": "0",
            "VICTORY_INDIRECT_MERGE": "1",
            "VICTORY_JOIN_PARTS": "8" if high_end_cpu else "16",
            "VICTORY_JOIN_LISTS": "96",
            "VICTORY_RELAY": cfg.relay_stage,
            "VICTORY_RELAY_COPY": "1",
            "VICTORY_WIDE_BACK": "1",
            "VICTORY_WIDE_THREADS": wide_threads,
            "VICTORY_LAND_THREADS": land_threads,
            "VICTORY_THREADS_BY_CORES": "1",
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
            "VICTORY_HELPER_PRIORITY": "1",
            "VICTORY_TEXTURE_POOL": "1",
            "VICTORY_RIPE_BLOCKS": "0",
            "VICTORY_TEXTURE_NO_WAIT": "1",
            "VICTORY_TEXTURE_CATCHUP": "0" if hdd_active else ("1" if high_end_pc else "0"),
            "VICTORY_TEXTURE_STAGE_MS": "24",
            "VICTORY_LEVELS_ON_DEMAND": "0",
            "VICTORY_PRELUDE_UPLOADS": "0" if hdd_active else ("1" if high_end_pc else "0"),
            "VICTORY_SHOW_NEW_LATER": "1",
            "VICTORY_POOL_SMALL": "1",
            "VICTORY_BUFFER_POOL": "1",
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
            # Onda 18-22 unified CPU/UMA/stutter wins active across ALL NVIDIA & AMD RDNA presets
            "VICTORY_STARTUP_PRIORITIES": "1",
            "VICTORY_TITLE_AFFINITY": "free",
            "VICTORY_RAGE_SPIN_CAP": "64",
            "VICTORY_OFF_LINE": "1",
            "VICTORY_THIN_COALESCE": "1",
            "VICTORY_ROOT_SAME": "1",
            "VICTORY_ROOT_TAILS": "1",
            "VICTORY_SHARED_TABLES": "1",
            "VICTORY_SAME_TABLES": "1",
            "VICTORY_DUE_INDEX": "1",
            "VICTORY_DSP_CONVOLVE": "0",
            "VICTORY_DSTORAGE_POLL_WAIT_US": "500",
            "VICTORY_LIBRARY_SAVE_S": "300",
            "VICTORY_LIBRARY_SAVE_QUIET": "5000",
            "VICTORY_KEEP_SHOWN": "1",
            "VICTORY_SAMPLE_MASK": "0",
            "VICTORY_PIPELINE_BOOST": "0",
            "VICTORY_GAMEPLAY_ZERO_WAIT": "1",
            "VICTORY_SCREEN_WAIT_ONCE": "1",
            "VICTORY_SCREEN_EARLY": "0",
            "VICTORY_SKIP_BINK": "1",
            "VICTORY_LAND_OFFLOAD": "1",
            "VICTORY_HEAP_HOOKS": "0" if cfg.heap_hooks == "off" else "1",
            "VICTORY_SUBMIT_SPLIT": "0" if cfg.submit_split == "off" else "1",
            "VICTORY_SUBMIT_CORE_ALONE": "1" if (cfg.submit_split != "off" and high_end_cpu) else "0",
        }
    )
    if high_end_cpu:
        env["VICTORY_UNDER_THREADS"] = "6"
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
    # Note: dead VICTORY_RO_BAR removed in Onda 22 (0 consumers in VIctory-NVIDIA runtime)
    # VIctory-Hydra stage15 + Onda 21/22 verified in-memory RAGE 9 & CPU controls
    if cfg.rage_no_shadows:
        env["VICTORY_NO_SHADOWS"] = "1"
    elif cfg.rage_low_shadows in ("1", "2"):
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
    if cfg.rage_flat_textures == "on":
        env["VICTORY_FLAT_WORLD_TEXTURES"] = "1"
    elif cfg.rage_flat_textures == "off":
        env["VICTORY_FLAT_WORLD_TEXTURES"] = "0"
    if cfg.rage_subrender_threads in ("2", "4"):
        env["VICTORY_RAGE_SUBRENDER_THREADS"] = cfg.rage_subrender_threads
    if cfg.shadow_lift not in ("", "0", "off"):
        env["VICTORY_SHADOW_LIFT"] = cfg.shadow_lift
    if cfg.f4_modmenu_open in ("3d", "1"):
        env["VICTORY_MODMENU_OPEN"] = cfg.f4_modmenu_open
    if cfg.title_priority_max in ("0", "1"):
        env["VICTORY_TITLE_PRIORITY_MAX"] = cfg.title_priority_max
    if cfg.heap_hooks == "on":
        env["VICTORY_HEAP_HOOKS"] = "1"
    elif cfg.heap_hooks == "off":
        env["VICTORY_HEAP_HOOKS"] = "0"
    if cfg.submit_split == "on":
        env["VICTORY_SUBMIT_SPLIT"] = "1"
        env["VICTORY_SUBMIT_CORE_ALONE"] = "1" if high_end_cpu else "0"
    elif cfg.submit_split == "off":
        env["VICTORY_SUBMIT_SPLIT"] = "0"
        env["VICTORY_SUBMIT_CORE_ALONE"] = "0"
    if cfg.citizen_fps_pack:
        citizen_dir = resolve_citizen_dir(cfg)
        if citizen_dir is not None:
            env["VICTORY_CITIZEN_DIR"] = str(citizen_dir)
    if cfg.rage_cpu_cull in ("1", "2", "3"):
        env["VICTORY_RAGE_CPU_CULL"] = cfg.rage_cpu_cull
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

    if cfg.is_bonito_preset():
        # Verified Onda 22 "BONITO 20+ FPS" sweetspot (exp69l): real 256px textures, real trees/grass/ocean/hair/sky,
        # 1080p DLSS Performance K, +62% render distance (135.5m LOD 0.09), 0 clay textures, PORT_CONSTANTS=1 (-65% PCIe),
        # ~2,000 draws/frame (skip-bonito-20fps.txt + POTATO_EXTREME=1 + Citizen v3 + RAGE_CPU_CULL=2).
        tiny_ram = ram_gib <= 10.5
        if vram_tier == "6gb":
            b_buf, b_win, b_bar, b_room, b_send_spare, b_buf_pool, b_tex_soft = "512", "384", "512", "70", "48", "24", "512"
        elif vram_tier == "8gb":
            b_buf, b_win, b_bar, b_room, b_send_spare, b_buf_pool, b_tex_soft = "1024", "384", "1280", "72", "64", "32", "768"
        else:
            b_buf = "1536"
            b_win = "384" if tiny_ram else "768"
            b_bar = "3584"
            b_room = "65" if tiny_ram else "82"
            b_send_spare = "64" if tiny_ram else "96"
            b_buf_pool = "32" if tiny_ram else "48"
            b_tex_soft = "512" if tiny_ram else "2048"
        if cfg.rage_no_shadows:
            env.pop("VICTORY_LOW_SHADOWS", None)
        env.pop("VICTORY_TEXTURE_MIN_LOD", None)
        bonito_skip_posix = str(DEFAULT_BONITO_SKIP_FILE).replace("\\", "/")
        env.update(
            {
                "VICTORY_NO_SHADOWS": "1" if cfg.rage_no_shadows else "0",
                "VICTORY_POTATO_EXTREME": "1",
                "VICTORY_LOD_SCALE": cfg.rage_lod_scale if cfg.rage_lod_scale != "off" else "0.09",
                "VICTORY_SMALL_CULL": cfg.rage_small_cull if cfg.rage_small_cull != "off" else "24.0",
                "VICTORY_VEHICLE_LOD_BIAS": cfg.rage_vehicle_lod if cfg.rage_vehicle_lod != "off" else "5.0",
                "VICTORY_TEXTURE_MAX": "256",
                "VICTORY_FLAT_WORLD_TEXTURES": "1" if cfg.rage_flat_textures == "on" else "0",
                "VICTORY_MAX_ANISO": "4",
                "VICTORY_AMBIENT": cfg.ambient if cfg.ambient != "off" else "0.75",
                "VICTORY_UNIFIED_BACK": "wc,coherent,unknown",
                "VICTORY_TEXTURE_HASH_EVERY": "64",
                "VICTORY_HEAP_RECHECK": "0",
                "VICTORY_TEXTURE_CATCHUP": "0",
                "VICTORY_TEXTURE_SAME": "0",
                "VICTORY_TEXSPK_PASS_MS": "1",
                "VICTORY_TEXTURE_STAGE_MS": "1",
                "VICTORY_WAIT_RESIDENT": "textures",
                "VICTORY_RESIDENCY_HIGH": "1",
                "VICTORY_CARD_ALL": "0",
                "VICTORY_CARD_BUFFERS_MB": b_buf,
                "VICTORY_CARD_WINDOWS_MB": b_win,
                "VICTORY_WINDOWS_BAR_MB": b_bar,
                "VICTORY_SEND_BAR": "0",
                "VICTORY_SEND_SPARE_MB": b_send_spare,
                "VICTORY_BUFFER_POOL": "1",
                "VICTORY_BUFFER_POOL_MB": b_buf_pool,
                "VICTORY_TEXTURE_SOFT_MB": b_tex_soft,
                "VICTORY_TEXTURE_ROOM_PERCENT": b_room,
                "VICTORY_TEXTURE_KEEP": "0" if tiny_ram else "1",
                "VICTORY_PIPELINE_WORKERS": "2" if high_end_cpu else "1",
                "VICTORY_TRANSLATE_JOBS": "2" if high_end_cpu else "1",
                "VICTORY_DSTORAGE_WORKERS": "4" if high_end_cpu else "2",
                "VICTORY_RAGE_SUBRENDER_THREADS": (
                    cfg.rage_subrender_threads
                    if cfg.rage_subrender_threads in ("2", "4")
                    else ("4" if high_end_cpu else "2")
                ),
            }
        )
        if tiny_ram:
            xmem_page_val = str(Path(eff_stream_dir) / "xmem-pages") if eff_stream_dir else "1"
            env.update(
                {
                    "VICTORY_LOW_MEM": "potato",
                    "VICTORY_XMEM_PAGE_FILES": xmem_page_val,
                    "VICTORY_CARD_CPU_FILE": "0" if hdd_active else "1",
                    "VICTORY_CARD_CPU_HEAP": "1" if hdd_active else "0",
                    "VICTORY_WS_TRIM_WATCHDOG": "1",
                    "VICTORY_WS_TRIM_MB": "3600",
                    "VICTORY_WS_TRIM_3D_MB": "1400",
                    "VICTORY_WS_TRIM_COOLDOWN_S": "2",
                    "VICTORY_COMMIT_GROWTH": "0",
                    "VICTORY_COMMIT_FLOOR_MB": "1536",
                    "VICTORY_MEMORY_FLOOR_MB": "512",
                    "VICTORY_COMPILE_MEMORY": "1",
                    "VICTORY_SPARE_BLOCKS": "0",
                    "VICTORY_KEEP_FREED": "0",
                    "VICTORY_SPARE_SCALE": "1",
                    "VICTORY_SLOT_EVICT": "1",
                    "VICTORY_LIST_LAZY": "1",
                    "VICTORY_LIST_POOL_IDLE_S": "15",
                    "VICTORY_CARD_WINDOWS_IDLE_MS": "15000",
                    "VICTORY_BUFFER_COPY_IDLE_S": "15",
                    "VICTORY_BUFFER_COPY_IDLE_FREE_MB": "0",
                    "VICTORY_ALLOCATOR_TRIM_S": "15",
                    "VICTORY_BUFFERS_AHEAD": "0",
                    "VICTORY_UPLOAD_POOL_MB": "24",
                    "VICTORY_LOWSPEC_SNAPSHOT_MB": "16",
                    "VICTORY_EXACT_POOL_MB": "16",
                    "VICTORY_BURY_LAG": "4",
                    "VICTORY_DYNAMIC_SLOTS": "65536",
                    "VICTORY_DSTORAGE_IO_CONCURRENCY": "2",
                    "VICTORY_DSTORAGE_BUFFER_BUDGET": "24",
                    "VICTORY_DSTORAGE_RAM_CACHE_MB": "16",
                    "VICTORY_DSTORAGE_SLAB_BUDGET_MB": "32",
                    "VICTORY_DSTORAGE_STAGING_MB": "24",
                }
            )
        if DEFAULT_BONITO_SKIP_FILE.exists():
            env["VICTORY_LEAVE_OUT"] = f"@{bonito_skip_posix}"

    if cfg.is_potato_preset():
        # Verified VIctory v22-PGO Nuclear Potato + Onda 17 Frametime Smoothness recipe,
        # proven live in 8 GB physical RAM (RTX 3060 12 GB + Ryzen 5 5600GT) on BOTH:
        #   - Open World Jason (exp46-final-pgo-mundo): 14.03 FPS 60s / 17.1-17.8 NATIVE HUD,
        #     1% low 9 FPS (was 2 FPS), p95 85.1-87.1 ms (-62%), >100ms 3.9-5.2% (-88%),
        #     SUB 30-31 ms, GPU 58-61%, 2.8-4.0 GiB FREE RAM, pf_cur max 1,559 MiB, 0 3D trims.
        #   - Prison Lucia (exp47-final-pgo-prisao): 15.40 FPS 60s / 18.2 NATIVE HUD,
        #     1% low 10 FPS, p95 78.6-80.2 ms, 14/15 final seconds with 0 frames >100 ms,
        #     FREE 3.1 GiB, pf_cur max 1,761 MiB.
        tiny_ram = ram_gib <= 10.5
        if vram_tier == "6gb":
            p_buf, p_win, p_bar, p_room, p_send_spare, p_buf_pool = "512", "512", "512", "70", "48", "24"
        elif vram_tier == "8gb":
            p_buf, p_win, p_bar, p_room, p_send_spare, p_buf_pool = "1024", "640", "1280", "70", "64", "32"
        else:
            p_buf, p_win, p_bar, p_room, p_send_spare, p_buf_pool = "1536", "768", "3584", "70", "96", "48"
        # Place XMem sparse page files on the fastest SSD/NVMe (eff_stream_dir/xmem-pages),
        # eliminating SATA/HDD 300-375 ms refresh_front spikes (-33x in exp45b/exp46).
        xmem_page_val = str(Path(eff_stream_dir) / "xmem-pages") if eff_stream_dir else "1"
        env.pop("VICTORY_LOW_SHADOWS", None)
        potato_skip_posix = str(DEFAULT_POTATO_SKIP_FILE).replace("\\", "/")
        env.update(
            {
                "VICTORY_LOW_MEM": "potato",
                "VICTORY_NO_SHADOWS": "1" if cfg.rage_no_shadows else "0",
                "VICTORY_POTATO_EXTREME": "1",
                "VICTORY_LOD_SCALE": cfg.rage_lod_scale if cfg.rage_lod_scale != "off" else "0.035",
                "VICTORY_SMALL_CULL": cfg.rage_small_cull if cfg.rage_small_cull != "off" else "48.0",
                "VICTORY_VEHICLE_LOD_BIAS": cfg.rage_vehicle_lod if cfg.rage_vehicle_lod != "off" else "8.0",
                "VICTORY_TEXTURE_MAX": "16",
                "VICTORY_TEXTURE_MIN_LOD": "cap",
                "VICTORY_MAX_ANISO": "1",
                "VICTORY_AMBIENT": cfg.ambient if cfg.ambient != "off" else "0.6",
                "VICTORY_PROCESS_MEMORY": "0",
                "VICTORY_XMEM_PAGE_FILES": xmem_page_val,
                "VICTORY_CARD_CPU_LAZY": "1",
                "VICTORY_CARD_CPU_FILE": "0",
                "VICTORY_CARD_CPU_HEAP": "1",
                "VICTORY_WS_TRIM_WATCHDOG": "1",
                "VICTORY_WS_TRIM_MB": "3600" if tiny_ram else "2560",
                "VICTORY_WS_TRIM_3D_MB": "1400",
                "VICTORY_WS_TRIM_COOLDOWN_S": "2",
                "VICTORY_COMMIT_GROWTH": "0",
                "VICTORY_COMMIT_FLOOR_MB": "1536",
                "VICTORY_MEMORY_FLOOR_MB": "512",
                "VICTORY_COMPILE_MEMORY": "1",
                "VICTORY_LEVELS_ON_DEMAND": "0",
                "VICTORY_POOL_SMALL": "1",
                "VICTORY_SAMPLED_EVICT": "0",
                "VICTORY_SLOT_EVICT": "1",
                "VICTORY_SWEEP_ASIDE": "1",
                "VICTORY_WINDOW_GROW": "0",
                "VICTORY_SPARE_BLOCKS": "0",
                "VICTORY_RIPE_BLOCKS": "0",
                "VICTORY_KEEP_FREED": "0",
                "VICTORY_SPARE_SCALE": "1",
                "VICTORY_LIST_LAZY": "1",
                "VICTORY_LIST_POOL_IDLE_S": "30",
                "VICTORY_CARD_WINDOWS_IDLE_MS": "30000",
                "VICTORY_BUFFER_COPY_IDLE_S": "30",
                "VICTORY_ALLOCATOR_TRIM": "1",
                "VICTORY_ALLOCATOR_TRIM_S": "30",
                "VICTORY_BUFFERS_AHEAD": "0",
                "VICTORY_UPLOAD_AHEAD": "1",
                "VICTORY_PRELUDE_AHEAD": "1",
                "VICTORY_PRELUDE_UPLOADS": "0",
                "VICTORY_UPLOAD_POOL_MB": "48",
                "VICTORY_LOWSPEC_SNAPSHOT_MB": "16",
                "VICTORY_EXACT_POOL_MB": "16",
                "VICTORY_BURY_LAG": "4",
                "VICTORY_DYNAMIC_SLOTS": "65536",
                "VICTORY_TEXTURE_SOFT_MB": "768" if vram_tier != "6gb" else "384",
                "VICTORY_TEXTURE_KEEP": "0",
                "VICTORY_TEXTURE_ROOM_PERCENT": p_room,
                "VICTORY_TEXTURE_HASH_EVERY": "64",
                "VICTORY_HEAP_RECHECK": "0",
                "VICTORY_TEXTURE_CATCHUP": "0",
                "VICTORY_TEXTURE_SAME": "0",
                "VICTORY_TEXSPK_PASS_MS": "2",
                "VICTORY_TEXTURE_STAGE_MS": "2",
                "VICTORY_WAIT_RESIDENT": "textures",
                "VICTORY_RESIDENCY_HIGH": "1",
                "VICTORY_CARD_ALL": "0",
                "VICTORY_CARD_BUFFERS_MB": p_buf,
                "VICTORY_CARD_WINDOWS_MB": p_win,
                "VICTORY_WINDOWS_BAR_MB": p_bar,
                "VICTORY_SEND_BAR": "0",
                "VICTORY_SEND_SPARE_MB": p_send_spare,
                "VICTORY_BUFFER_POOL": "1",
                "VICTORY_BUFFER_POOL_MB": p_buf_pool,
                "VICTORY_PIPELINE_WORKERS": "1",
                "VICTORY_TRANSLATE_JOBS": "1",
                "VICTORY_DSTORAGE_WORKERS": "2",
                "VICTORY_DSTORAGE_BUFFER_BUDGET": "32",
                "VICTORY_DSTORAGE_RAM_CACHE_MB": "32",
                "VICTORY_DSTORAGE_SLAB_BUDGET_MB": "64",
                "VICTORY_DSTORAGE_STAGING_MB": "32",
                "VICTORY_THREADS_BY_CORES": "1",
                "VICTORY_SUBMIT_CORE_ALONE": "1" if (cfg.submit_split == "on" and high_end_cpu) else "0",
                "VICTORY_SUBMIT_SPLIT": "0" if cfg.submit_split == "off" else "1",
                "VICTORY_THIN_THREADS": "3",
                "VICTORY_WIDE_THREADS": "2",
                "VICTORY_LAND_THREADS": "2",
                "VICTORY_HELPER_PRIORITY": "1",
                # Onda 18 verified CPU/UMA wins (exp55a/exp55b: 16.78 FPS Open World / 17.37 FPS Prison):
                "VICTORY_STARTUP_PRIORITIES": "1",
                "VICTORY_TITLE_AFFINITY": "free",
                "VICTORY_RAGE_SPIN_CAP": "64",
                "VICTORY_UNIFIED_BACK": "wc,coherent,unknown",
                "VICTORY_OFF_LINE": "1",
                "VICTORY_THIN_COALESCE": "1",
                "VICTORY_ROOT_SAME": "1",
                "VICTORY_ROOT_TAILS": "1",
                "VICTORY_SHARED_TABLES": "1",
                "VICTORY_SAME_TABLES": "1",
                "VICTORY_DUE_INDEX": "1",
                # Onda 19 verified CPU/stutter wins (exp56a/exp57a/exp57b: 17.85 FPS 60s / 18.00 FPS 30s
                # Open World, p95 75.2 ms, >100 ms 1.0% [-64%], 0 mid-game 210 MB PipelineLibrary saves):
                "VICTORY_DSP_CONVOLVE": "0",
                "VICTORY_DSTORAGE_POLL_WAIT_US": "500",
                "VICTORY_LIBRARY_SAVE_S": "300",
                "VICTORY_LIBRARY_SAVE_QUIET": "5000",
                "VICTORY_KEEP_SHOWN": "1",
                # Onda 20 + Onda 21 dual-scene PGO verified wins (bd5348a1 / 886a235):
                #   - Open World (exp67e): 19.52 FPS 60s / 19.93 FPS 30s / 21.3 NATIVE, prep 34.6 -> 27.1 ms, >100 ms 3.5% -> 1.6%
                #   - Prison (exp67d): 22.45 FPS 60s / 23.00 FPS 30s / 24.3 NATIVE, p95 70.2 -> 59.8 ms, >100 ms 2.9% -> 0.8%, 0 errors
                # Keep VICTORY_ASK_EARLY=2 + VICTORY_ASK_FIRST=0 + VICTORY_ASK_JOIN_COST=0 (bisect exp67a..d proved ASK_FIRST=1
                # triggers a GPU page fault at 0x20030000000 / 0x887A0006 on Prison!).
                "VICTORY_RAGE_SUBRENDER_THREADS": cfg.rage_subrender_threads if cfg.rage_subrender_threads in ("2", "4") else "2",
                "VICTORY_SAMPLE_MASK": "0",
                "VICTORY_PIPELINE_BOOST": "0",
                "VICTORY_GAMEPLAY_ZERO_WAIT": "1",
                "VICTORY_SCREEN_WAIT_ONCE": "1",
                "VICTORY_SCREEN_EARLY": "0",
                "VICTORY_SKIP_BINK": "1",
                "VICTORY_LAND_OFFLOAD": "1",
                "VICTORY_HEAP_HOOKS": "0" if cfg.heap_hooks == "off" else "1",
                "VICTORY_ASK_EARLY": "2",
                "VICTORY_ASK_FIRST": "0",
                "VICTORY_ASK_JOIN_COST": "0",
                "VICTORY_WINDOW_MAX": "1280x720",
            }
        )
        if DEFAULT_POTATO_SKIP_FILE.exists():
            env["VICTORY_LEAVE_OUT"] = f"@{potato_skip_posix}"
    return env


def build_larp_env(
    cfg: LauncherConfig,
    base_env: Optional[Dict[str, str]] = None,
    detected_vram_gib: float = 0.0,
    detected_cpu_threads: int = 0,
    detected_ram_gib: float = 0.0,
) -> Dict[str, str]:
    """Builds the verified Onda 24 GOLD Zero-UMA environment for `larp 8 GB Edition` (v1.1.11 + Clancy + Xiaohu,
    commit 1d9d620). Proven live on RTX 3060 12 GB + Ryzen 5 5600GT + 8 GB RAM across Open World, House v28, and
    Prison: proc CPU <=75% (physical-cores-first), VRAM 4.5-4.8 GiB (<=8 GB cap), smooth p95/p99, 0 errors."""
    src = base_env if base_env is not None else dict(os.environ)
    env = {k: v for k, v in src.items() if not k.startswith("LARP_") and not k.startswith("VICTORY_")}

    is_amd = cfg.engine == "amd_rdna"
    vram_tier = effective_vram_tier(cfg, detected_vram_gib)
    cpu_threads = detected_cpu_threads if detected_cpu_threads > 0 else (os.cpu_count() or 12)
    ram_gib = detected_ram_gib if detected_ram_gib > 0.5 else query_system_ram()[1]
    tiny_ram = ram_gib <= 10.5
    high_ram = ram_gib >= 28.0

    larp_bin = Path(cfg.larp_exe).parent
    dlss_dir = larp_bin / "dlss"
    if not dlss_dir.is_dir():
        dlss_dir = resolve_streamline_dir(cfg)
    fsr_dir = larp_bin / "fsr"
    if not fsr_dir.is_dir():
        fsr_dir = resolve_fidelityfx_dir(cfg)
    shader_replace_dir = larp_bin / "shader-replace"

    scale_map = {
        "ultraperformance": "0.333",
        "performance": "0.5",
        "balanced": "0.58",
        "quality": "0.67",
        "dlaa": "1.0",
    }
    upscaler = "fsr" if is_amd else ("off" if cfg.dlss_mode == "off" else "dlss")
    upscaler_scale = scale_map.get(cfg.dlss_mode, "0.5")
    resolution = "1280x720" if (vram_tier == "6gb" or (is_amd and cfg.amd_vram_safe)) else "1920x1080"
    fps_target = cfg.fps_max if cfg.fps_max in ("30", "40", "60") else "60"
    workers = str(min(8, max(4, cpu_threads // 2))) if cpu_threads >= 8 else "4"
    ws_trim_mb = "0" if high_ram else ("1750" if tiny_ram else "1450")

    small_cull = "32.0" if cfg.rage_small_cull in ("off", "24.0") else cfg.rage_small_cull
    veh_lod = "6.0" if cfg.rage_vehicle_lod in ("off", "5.0") else cfg.rage_vehicle_lod
    lod_scale = cfg.rage_lod_scale if cfg.rage_lod_scale != "off" else "0.09"
    cpu_cull = cfg.rage_cpu_cull if cfg.rage_cpu_cull in ("1", "2", "3") else "2"

    env.update(
        {
            "LARP_CACHE_DIR": cfg.larp_cache_dir,
            "LARP_DATA_DIR": cfg.data_dir,
            "LARP_DLSS_PATH": str(dlss_dir),
            "LARP_FSR_PATH": str(fsr_dir),
            "LARP_RESOLUTION": resolution,
            "LARP_FRAME_RATE": fps_target,
            "LARP_UPSCALER": upscaler,
            "LARP_UPSCALER_SCALE": upscaler_scale,
            "LARP_FRAME_GENERATION": "off",
            "LARP_REFLEX": "off",
            "LARP_LANGUAGE": "pt-BR",
            "LARP_SKIP_INTRO": "1",
            "LARP_DS_TRIGGERS": "1",
            "LARP_PROMPTS": "auto",
            "LARP_TRAINER": "1",
            "LARP_CPU_TARGET_PCT": "75",
            "LARP_LAZY_PIPELINES": "1",
            "LARP_NO_HOLD": "1",
            "LARP_LAZY_PREWARM_DRAWN": "1",
            "LARP_MAX_DRAWN_KEEP": "1024",
            "LARP_PIPELINE_WAIT_MS": "8",
            "LARP_PRELOAD_THREADS": "2",
            "LARP_DSTORAGE_WORKERS": "3",
            "LARP_SUBRENDER_WORKERS": workers,
            "LARP_WS_TRIM_MB": ws_trim_mb,
            "LARP_HEAP_MB": "64",
            "LARP_TILE_HEAPS": "1",
            "LARP_TEXHEAP_MB": "32",
            "LARP_KEPT_MIPS_MB": "384",
            "LARP_MEMORY_ORPHANS": "1",
            "LARP_OWNERLESS_VIEWS": "262144",
            "LARP_NO_RT": "1",
            "LARP_NO_SHADOWS": "1" if cfg.rage_no_shadows else "0",
            "LARP_LOW_VOLUMETRIC": "1" if cfg.rage_low_volumetric else "0",
            "LARP_VOLUMETRIC_QUALITY": "0",
            "LARP_TESS_LOW": "1",
            "LARP_TREE_TESS": "0",
            "LARP_LOD_SCALE": lod_scale,
            "LARP_SMALL_CULL": small_cull,
            "LARP_VEHICLE_LOD_BIAS": veh_lod,
            "LARP_POTATO_EXTREME": "bonito",
            "LARP_RAGE_CPU_CULL": cpu_cull,
            "LARP_RAGE_SPIN_CAP": "32",
            # Strictly 7 pure RT-shadow compute skips (NEVER pass VIctory's skip-bonito-20fps.txt into larp!)
            "LARP_LEAVE_OUT": LARP_RT_SHADOW_SKIP_HASHES,
        }
    )
    if shader_replace_dir.is_dir():
        env["LARP_SHADER_REPLACE"] = str(shader_replace_dir)
    if cfg.citizen_fps_pack:
        cit_b = resolve_citizen_bonito_dir(cfg)
        if cit_b is not None:
            env["LARP_CITIZEN_DIR"] = str(cit_b)
    if cfg.framegen == "fsr":
        env["LARP_FRAME_GENERATION"] = "2x"
        env["LARP_FRAME_GENERATOR"] = "fsr"
    elif cfg.framegen == "dlss" and not is_amd:
        fg_x = min(4, max(2, int(cfg.framegen_mult)))
        env["LARP_FRAME_GENERATION"] = f"{fg_x}x"
        env["LARP_FRAME_GENERATOR"] = "dlss"
    # Keep full 100% textures on 8-12+ GB cards (exp83h proved LARP_TEXTURE_DETAIL=1 costs +2.5 ms prep on 12 GB!).
    # Only drop 1 texture level on <= 6 GB VRAM cards to avoid TileHeap OOM.
    if vram_tier == "6gb":
        env["LARP_TEXTURE_DETAIL"] = "1"
    return env


def build_runtime_env(
    cfg: LauncherConfig,
    base_env: Optional[Dict[str, str]] = None,
    detected_vram_gib: float = 0.0,
    detected_gpu_name: str = "",
    detected_cpu_threads: int = 0,
    detected_ram_gib: float = 0.0,
    storage_plan: Optional[Dict[str, object]] = None,
    detected_dxgi_index: Optional[int] = None,
) -> Dict[str, str]:
    """Dispatches cleanly to `build_larp_env` (when `larp 8 GB Edition` is active) or `build_victory_env`."""
    if cfg.uses_larp():
        return build_larp_env(
            cfg,
            base_env=base_env,
            detected_vram_gib=detected_vram_gib,
            detected_cpu_threads=detected_cpu_threads,
            detected_ram_gib=detected_ram_gib,
        )
    return build_victory_env(
        cfg,
        base_env=base_env,
        detected_vram_gib=detected_vram_gib,
        detected_gpu_name=detected_gpu_name,
        detected_cpu_threads=detected_cpu_threads,
        detected_ram_gib=detected_ram_gib,
        storage_plan=storage_plan,
        detected_dxgi_index=detected_dxgi_index,
    )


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
    """Returns exact CLI argv for `play`, `shaders`, `warm`, `preload`, or `clear` across all engines."""
    exe = cfg.active_exe()
    game_exe = str(Path(cfg.game_dir) / "game_scarlett_master.exe")

    if cfg.uses_larp():
        if action == "play":
            return [exe, "run", game_exe, "--execute", "--console", cfg.console, "--stream-budget", "1850", "--card-budget", "7680", "--", "-skipToIIS"]
        if action == "shaders":
            return [exe, "translate", "--jobs", str(cfg.shader_jobs), cfg.game_dir]
        if action in ("warm", "preload"):
            return [exe, "translate", "--pipelines", "--jobs", str(cfg.warm_jobs), cfg.game_dir]
        if action == "clear":
            return []
        raise ValueError(f"Unknown action: {action}")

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
    if cfg.engine == "nvidia" and not cfg.uses_larp():
        pipes_dir = cache_dir / "pipelines"
        has_host_pipes = (pipes_dir / "host-pipelines.bin").exists() or any(
            (pipes_dir / "adapters").glob("*/host-pipelines.bin")
        )
        if not has_host_pipes and DEFAULT_CACHE_SRC.exists():
            shutil.copytree(DEFAULT_CACHE_SRC, cache_dir, dirs_exist_ok=True)
            notes.append("Cache NVIDIA pré-aquecido restaurado.")

    # Stage larp 8 GB Edition settings.ini (28 verified RAGE 9 Bonito toggles) with automatic backup/restore
    larp_ini_dst = data_dir / "7952987A" / "settings.ini"
    larp_ini_bak = larp_ini_dst.with_name("settings.ini.pre-bonito.bak")
    if cfg.is_bonito_preset() and DEFAULT_LARP_SETTINGS_SRC.exists():
        larp_ini_dst.parent.mkdir(parents=True, exist_ok=True)
        if larp_ini_dst.exists() and not larp_ini_bak.exists():
            shutil.copy2(larp_ini_dst, larp_ini_bak)
        shutil.copy2(DEFAULT_LARP_SETTINGS_SRC, larp_ini_dst)
        notes.append("larp 8 GB Bonito: settings.ini (28 ajustes RAGE 9) aplicado.")
    elif larp_ini_bak.exists():
        shutil.copy2(larp_ini_bak, larp_ini_dst)
        try:
            larp_ini_bak.unlink()
        except OSError:
            pass
        notes.append("settings.ini original restaurado ao sair do Modo Bonito.")

    # Seed settings.xml safely: apply Bonito Onda 23 XML in Bonito mode (preserving textureQuality=High & hairQuality=Medium
    # so larp 8 GB never falls back to Potato shaders!) and OptiJuegos ultra XML in Potato mode (both with automatic backup/restore).
    settings_dst = data_dir / "7952987A" / "storage" / "settings" / "settings.xml"
    settings_bak = settings_dst.with_name("settings.xml.pre-potato.bak")
    if cfg.is_bonito_preset() and DEFAULT_BONITO_SETTINGS_SRC.exists():
        settings_dst.parent.mkdir(parents=True, exist_ok=True)
        if settings_dst.exists() and not settings_bak.exists():
            shutil.copy2(settings_dst, settings_bak)
        shutil.copy2(DEFAULT_BONITO_SETTINGS_SRC, settings_dst)
        notes.append(f"Modo Bonito 20+: {DEFAULT_BONITO_SETTINGS_SRC.name} aplicado.")
    elif cfg.is_potato_preset() and DEFAULT_POTATO_SETTINGS_SRC.exists():
        settings_dst.parent.mkdir(parents=True, exist_ok=True)
        if settings_dst.exists() and not settings_bak.exists():
            shutil.copy2(settings_dst, settings_bak)
        shutil.copy2(DEFAULT_POTATO_SETTINGS_SRC, settings_dst)
        notes.append("Modo Potato: settings-optijuegos-ultra.xml aplicado.")
    else:
        if settings_bak.exists():
            shutil.copy2(settings_bak, settings_dst)
            try:
                settings_bak.unlink()
            except OSError:
                pass
            notes.append("settings.xml original restaurado ao sair do Modo Potato/Bonito.")
        elif DEFAULT_SETTINGS_SRC.exists() and not settings_dst.exists():
            settings_dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(DEFAULT_SETTINGS_SRC, settings_dst)
            notes.append("Perfil inicial settings.xml aplicado.")
    return notes


def clear_engine_cache(cfg: LauncherConfig) -> None:
    """Clears compiled shaders/pipelines for the active engine while preserving saves."""
    exe = Path(cfg.active_exe())
    if cfg.uses_larp() or cfg.engine == "amd_rx580" or not exe.exists():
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
    # larp 8 GB Edition stores precompiled shader blobs in pipelines/blobs-windows-v1-* + created-pipelines.bin;
    # peek at most 64 directory entries via os.scandir (< 1 ms, never stalls the UI thread on 50k+ blobs!).
    if pipes.is_dir():
        try:
            cp = pipes / "created-pipelines.bin"
            if cp.is_file():
                st.known_pipelines_mib = max(st.known_pipelines_mib, cp.stat().st_size / (1024 * 1024))
            with os.scandir(pipes) as outer:
                for entry in outer:
                    if entry.is_dir() and entry.name.startswith("blobs"):
                        blob_hits = 0
                        with os.scandir(entry.path) as it:
                            for _ in it:
                                blob_hits += 1
                                if blob_hits >= 64:
                                    break
                        if blob_hits >= 64:
                            st.host_pipelines_mib = max(st.host_pipelines_mib, 64.0)
                            break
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
    stamp = time.strftime("%Y%m%d-%H%M%S")
    dst = dest_root / f"save-backup-{stamp}.zip"
    with zipfile.ZipFile(dst, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=5) as zf:
        for file in src.rglob("*"):
            if file.is_file():
                zf.write(file, file.relative_to(src))
    return dst


GTA6_TITLE_ID = "7952987A"
GTA6_DEFAULT_XUID = "0009000000000001"
GTA6_DEFAULT_SCID = "00000000-0000-0000-0000-00007952987a"
_RE_HEX16 = re.compile(r"^[0-9a-fA-F]{16}$")
_RE_GUID36 = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")
_RE_SAVE_VER = re.compile(r"^v\d+$", re.I)


def _is_save_container_dir(d: Path) -> bool:
    """True when `d` looks like a GTA VI Xbox connected-storage container (e.g. `SARC0000~...`, `Player~...`,
    or a directory containing `v1/manifest`, `v2/manifest`, etc.)."""
    if not d.is_dir():
        return False
    if "~" in d.name:
        return True
    try:
        for child in d.iterdir():
            if child.is_dir() and _RE_SAVE_VER.match(child.name) and (child / "manifest").is_file():
                return True
    except OSError:
        return False
    return False


def _safe_extract_zip(zip_path: Path, dest_dir: Path) -> None:
    """Extracts `zip_path` into `dest_dir` while blocking Zip Slip path traversal."""
    root = dest_dir.resolve()
    with zipfile.ZipFile(zip_path, "r") as zf:
        for info in zf.infolist():
            name = info.filename.replace("\\", "/")
            if not name or name.startswith("/") or ".." in Path(name).parts:
                continue
            target = (root / name).resolve()
            try:
                target.relative_to(root)
            except ValueError:
                continue
            if info.is_dir():
                target.mkdir(parents=True, exist_ok=True)
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(info, "r") as src_f, target.open("wb") as dst_f:
                    shutil.copyfileobj(src_f, dst_f)


def _unwrap_single_folder(root: Path) -> Path:
    """Unwraps redundant outer wrapper directories inside community save ZIPs (e.g. `SaveGTA6/7952987A/...`)."""
    cur = root
    for _ in range(4):
        try:
            entries = [p for p in cur.iterdir() if p.name.lower() not in ("__macosx", ".ds_store", "thumbs.db")]
        except OSError:
            break
        if len(entries) != 1 or not entries[0].is_dir():
            break
        only = entries[0]
        # Stop unwrapping if this folder itself is a recognized structural root!
        if (
            only.name.upper() == GTA6_TITLE_ID
            or only.name.lower() == "saves"
            or _RE_HEX16.match(only.name)
            or _RE_GUID36.match(only.name)
            or _is_save_container_dir(only)
        ):
            break
        cur = only
    return cur


def _copy_tree_files(src: Path, dst: Path) -> int:
    """Copies all files recursively from `src` to `dst`, returning the number of files copied."""
    count = 0
    for f in src.rglob("*"):
        if f.is_file():
            rel = f.relative_to(src)
            out = dst / rel
            out.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(f, out)
            count += 1
    return count


def import_saves(
    source_path: str | Path,
    data_dir: str,
    backups_root: Optional[Path] = None,
) -> Dict[str, object]:
    """Imports GTA VI / VIctory saves from a `.zip` archive or folder into `<data_dir>\\7952987A\\saves\\...`.
    Auto-detects any layout (`7952987A/`, `saves/`, XUID `0009000000000001/`, SCID GUID, or raw `SARC*`/`Player*`
    containers), automatically backs up current saves to `.zip` first, and clears stale `v<N>` slots so the
    imported save always loads on the very next launch without being shadowed by older higher-version folders."""
    src = Path(source_path)
    if not src.exists():
        raise FileNotFoundError(f"Arquivo ou pasta não encontrado: {src}")

    dst_root = Path(data_dir)
    title_root = dst_root / GTA6_TITLE_ID
    saves_root = title_root / "saves"
    canonical_scid_dir = saves_root / GTA6_DEFAULT_XUID / GTA6_DEFAULT_SCID

    with tempfile.TemporaryDirectory(prefix="victory-save-import-") as td:
        if src.is_file():
            if src.suffix.lower() != ".zip":
                raise ValueError("Selecione um arquivo .ZIP ou uma pasta contendo o save do GTA VI.")
            extracted = Path(td) / "unzipped"
            extracted.mkdir(parents=True, exist_ok=True)
            _safe_extract_zip(src, extracted)
            work = _unwrap_single_folder(extracted)
        else:
            work = _unwrap_single_folder(src)

        # Locate save structure & optional settings.xml
        fmt = ""
        settings_src: Optional[Path] = None
        copy_mode = ""  # "saves_tree" | "xuid_dir" | "scid_dir" | "containers_list"
        copy_target: Optional[Path] = None
        containers_to_copy: List[Path] = []

        # 1. Exact `7952987A` title root (e.g. launcher backup zip or full profile folder)
        title_cand = next((p for p in ([work] + list(work.iterdir())) if p.is_dir() and p.name.upper() == GTA6_TITLE_ID), None)
        if title_cand is not None:
            cand_settings = title_cand / "storage" / "settings" / "settings.xml"
            if cand_settings.is_file():
                settings_src = cand_settings
            cand_saves = title_cand / "saves"
            if cand_saves.is_dir() and any(cand_saves.rglob("*")):
                fmt = "Perfil completo (7952987A/saves)"
                copy_mode = "saves_tree"
                copy_target = cand_saves

        # 2. `saves/` folder directly
        if not copy_mode:
            saves_cand = work if work.name.lower() == "saves" else (work / "saves" if (work / "saves").is_dir() else None)
            if saves_cand is not None and saves_cand.is_dir():
                sub_dirs = [p for p in saves_cand.iterdir() if p.is_dir()]
                if any(_RE_HEX16.match(p.name) for p in sub_dirs):
                    fmt = "Pasta saves (XUID/SCID)"
                    copy_mode = "saves_tree"
                    copy_target = saves_cand
                elif any(_RE_GUID36.match(p.name) for p in sub_dirs):
                    scid_dir = next(p for p in sub_dirs if _RE_GUID36.match(p.name))
                    fmt = "Pasta saves (SCID)"
                    copy_mode = "scid_dir"
                    copy_target = scid_dir
                else:
                    c_dirs = [p for p in sub_dirs if _is_save_container_dir(p)]
                    if c_dirs:
                        fmt = "Pasta saves (containers)"
                        copy_mode = "containers_list"
                        containers_to_copy = c_dirs

        # 3. XUID folder (`0009000000000001`)
        if not copy_mode:
            xuid_cand = work if _RE_HEX16.match(work.name) else next((p for p in work.iterdir() if p.is_dir() and _RE_HEX16.match(p.name)), None)
            if xuid_cand is not None:
                fmt = f"Pasta XUID ({xuid_cand.name})"
                copy_mode = "xuid_dir"
                copy_target = xuid_cand

        # 4. SCID GUID folder (`00000000-0000-0000-0000-00007952987a`)
        if not copy_mode:
            scid_cand = work if _RE_GUID36.match(work.name) else next((p for p in work.iterdir() if p.is_dir() and _RE_GUID36.match(p.name)), None)
            if scid_cand is not None:
                fmt = f"Pasta SCID ({scid_cand.name})"
                copy_mode = "scid_dir"
                copy_target = scid_cand

        # 5. Single container selected directly (e.g. `SARC0015~...`) or folder containing container dirs
        if not copy_mode:
            if _is_save_container_dir(work):
                fmt = f"Container único ({work.name})"
                copy_mode = "containers_list"
                containers_to_copy = [work]
            else:
                c_dirs = [p for p in work.iterdir() if _is_save_container_dir(p)]
                if c_dirs:
                    fmt = f"Containers de save ({len(c_dirs)} pasta(s))"
                    copy_mode = "containers_list"
                    containers_to_copy = c_dirs
                else:
                    # Deep search fallback for nested container dirs (up to any depth)
                    deep_c = [p for p in work.rglob("*") if _is_save_container_dir(p)]
                    if deep_c:
                        fmt = f"Containers detectados ({len(deep_c)} pasta(s))"
                        copy_mode = "containers_list"
                        containers_to_copy = deep_c

        if not copy_mode:
            raise ValueError(
                "Nenhum save válido de GTA VI encontrado no arquivo/pasta escolhido.\n\n"
                "Formatos aceitos:\n"
                "• .ZIP de backup do launcher (com pasta 7952987A)\n"
                "• Pasta '7952987A', 'saves', '0009000000000001' ou '00000000-0000-0000-0000-00007952987a'\n"
                "• Pastas de slot como SARC0000~..., SARC0015~... ou Player~..."
            )

        # Automatic backup of existing saves before overwriting anything!
        backup_path: Optional[Path] = None
        if saves_root.exists() and any(f.is_file() for f in saves_root.rglob("*")):
            try:
                backup_path = backup_saves(str(dst_root), backups_root=backups_root)
            except Exception:
                backup_path = None

        files_copied = 0
        if copy_mode == "saves_tree" and copy_target is not None:
            if saves_root.exists():
                shutil.rmtree(saves_root, ignore_errors=True)
            saves_root.mkdir(parents=True, exist_ok=True)
            files_copied += _copy_tree_files(copy_target, saves_root)
        elif copy_mode == "xuid_dir" and copy_target is not None:
            if saves_root.exists():
                shutil.rmtree(saves_root, ignore_errors=True)
            xuid_dst = saves_root / GTA6_DEFAULT_XUID
            xuid_dst.mkdir(parents=True, exist_ok=True)
            files_copied += _copy_tree_files(copy_target, xuid_dst)
        elif copy_mode == "scid_dir" and copy_target is not None:
            if saves_root.exists():
                shutil.rmtree(saves_root, ignore_errors=True)
            canonical_scid_dir.mkdir(parents=True, exist_ok=True)
            files_copied += _copy_tree_files(copy_target, canonical_scid_dir)
        elif copy_mode == "containers_list":
            canonical_scid_dir.mkdir(parents=True, exist_ok=True)
            # Clear stale conflicting slots (especially SARC* / Player*) so higher v<N> never shadows imported v1!
            importing_prefixes = {c.name.split("~", 1)[0].lower() for c in containers_to_copy}
            for existing in list(canonical_scid_dir.iterdir()):
                if existing.is_dir() and existing.name.split("~", 1)[0].lower() in importing_prefixes:
                    shutil.rmtree(existing, ignore_errors=True)
            for cdir in containers_to_copy:
                dst_c = canonical_scid_dir / cdir.name
                dst_c.mkdir(parents=True, exist_ok=True)
                files_copied += _copy_tree_files(cdir, dst_c)

        if settings_src is not None and settings_src.is_file():
            settings_dst = title_root / "storage" / "settings" / "settings.xml"
            settings_dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(settings_src, settings_dst)
            files_copied += 1

        installed_containers = sorted(
            p.name.split("~", 1)[0]
            for p in saves_root.rglob("*")
            if _is_save_container_dir(p)
        )
        return {
            "ok": True,
            "files_copied": files_copied,
            "containers": installed_containers,
            "backup_path": backup_path,
            "dest_dir": saves_root,
            "format_detected": fmt,
        }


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
    """Finds running `victory.exe`, `larp.exe`, `victory-rx580.exe`, or `RAZDA4A_XEN.exe` PIDs."""
    targets = {"victory.exe", "larp.exe", "victory-rx580.exe", "razda4a_xen.exe"}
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


def should_auto_trim_ram(used_pct: int, total_gib: float, free_gib: float, is_potato: bool = False) -> bool:
    """Decides whether the Launcher's periodic EmptyWorkingSet cleaner should fire.

    On <=10.5 GiB hosts (e.g., 8 GB RAM), the old `free_gib < 5.0` rule was ALWAYS true,
    forcing EmptyWorkingSet every 40 s and injecting severe hard-fault frame spikes.
    In Potato mode `victory.exe` runs its own 3D-aware `VICTORY_WS_TRIM_WATCHDOG=1`,
    so the Launcher only acts as a low-RAM emergency net (`free_gib < 1.25`).
    """
    if total_gib <= 10.5:
        if is_potato:
            return free_gib < 1.25
        return used_pct >= 85 or free_gib < 1.35
    return used_pct >= 78 or free_gib < 5.0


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
    dxgi_index: Optional[int] = None


class _GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", ctypes.c_uint32),
        ("Data2", ctypes.c_uint16),
        ("Data3", ctypes.c_uint16),
        ("Data4", ctypes.c_ubyte * 8),
    ]


class _DXGI_ADAPTER_DESC1(ctypes.Structure):
    _fields_ = [
        ("Description", ctypes.c_wchar * 128),
        ("VendorId", ctypes.c_uint32),
        ("DeviceId", ctypes.c_uint32),
        ("SubSysId", ctypes.c_uint32),
        ("Revision", ctypes.c_uint32),
        ("DedicatedVideoMemory", ctypes.c_size_t),
        ("DedicatedSystemMemory", ctypes.c_size_t),
        ("SharedSystemMemory", ctypes.c_size_t),
        ("AdapterLuidLow", ctypes.c_uint32),
        ("AdapterLuidHigh", ctypes.c_int32),
        ("Flags", ctypes.c_uint32),
    ]


def enumerate_dxgi_adapters() -> List[Dict[str, object]]:
    """Enumerates real hardware DXGI adapters via `dxgi.dll` (`CreateDXGIFactory1` -> `EnumAdapters1` -> `GetDesc1`),
    filtering out software/WARP adapters (`DXGI_ADAPTER_FLAG_SOFTWARE` and `0x1414:0x008C`).
    Returns exact DXGI names & indices so `VICTORY_D3D12_ADAPTER` and `VICTORY_ADAPTER` match 100% cleanly."""
    out: List[Dict[str, object]] = []
    if os.name != "nt":
        return out
    try:
        dxgi = ctypes.windll.dxgi
        # IID_IDXGIFactory1 = {770aae78-f26f-4dba-a829-253c83d1b387}
        iid = _GUID(
            0x770AAE78,
            0xF26F,
            0x4DBA,
            (ctypes.c_ubyte * 8)(0xA8, 0x29, 0x25, 0x3C, 0x83, 0xD1, 0xB3, 0x87),
        )
        factory = ctypes.c_void_p()
        hr = dxgi.CreateDXGIFactory1(ctypes.byref(iid), ctypes.byref(factory))
        if hr != 0 or not factory.value:
            return out
        try:
            f_vtable = ctypes.cast(ctypes.cast(factory, ctypes.POINTER(ctypes.c_void_p)).contents, ctypes.POINTER(ctypes.c_void_p))
            enum_adapters1 = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.c_uint, ctypes.POINTER(ctypes.c_void_p))(f_vtable[12])
            release_fn = ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)(f_vtable[2])
            for idx in range(16):
                adapter = ctypes.c_void_p()
                ehr = enum_adapters1(factory, idx, ctypes.byref(adapter))
                if ehr != 0 or not adapter.value:
                    break
                try:
                    a_vtable = ctypes.cast(ctypes.cast(adapter, ctypes.POINTER(ctypes.c_void_p)).contents, ctypes.POINTER(ctypes.c_void_p))
                    get_desc1 = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.POINTER(_DXGI_ADAPTER_DESC1))(a_vtable[10])
                    a_release = ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)(a_vtable[2])
                    desc = _DXGI_ADAPTER_DESC1()
                    if get_desc1(adapter, ctypes.byref(desc)) == 0:
                        is_sw = bool((desc.Flags & 2) != 0 or (desc.VendorId == 0x1414 and desc.DeviceId == 0x008C))
                        name = str(desc.Description).rstrip("\x00").strip()
                        if name and not is_sw:
                            out.append(
                                {
                                    "index": idx,
                                    "name": name,
                                    "vendor_id": int(desc.VendorId),
                                    "device_id": int(desc.DeviceId),
                                    "vram_gib": round(int(desc.DedicatedVideoMemory) / (1024 ** 3), 1),
                                }
                            )
                finally:
                    a_vtable = ctypes.cast(ctypes.cast(adapter, ctypes.POINTER(ctypes.c_void_p)).contents, ctypes.POINTER(ctypes.c_void_p))
                    ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)(a_vtable[2])(adapter)
            release_fn(factory)
        except Exception:
            pass
    except Exception:
        return []
    return out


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
    """Detects primary discrete GPU (NVIDIA or AMD) via real DXGI enumeration (falling back to Registry),
    its exact VRAM, DXGI index, and CPU name."""
    gpu = "GPU DirectX 12"
    cpu = "CPU x64"
    vram_gib = 0.0
    dxgi_index: Optional[int] = None

    # 1. Prefer real DXGI hardware adapters (exact name + real DedicatedVideoMemory + no WARP/virtual adapters!)
    dxgi_adapters = enumerate_dxgi_adapters()
    if dxgi_adapters:
        def _rank(a: Dict[str, object]) -> Tuple[int, float]:
            n = str(a["name"])
            is_disc = 1 if re.search(r"(RTX|GTX|RX\s+\d|VEGA\s+\d|RADEON\s+VII|RADEON\s+PRO|R9\s+|ARC\s+[AB]\d)", n, re.I) else 0
            return (is_disc, float(a["vram_gib"]))

        best = max(dxgi_adapters, key=_rank)
        gpu = str(best["name"])
        vram_gib = float(best["vram_gib"])
        dxgi_index = int(best["index"])

    try:
        import winreg

        if dxgi_index is None:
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
    return HardwareProfile(
        gpu_name=gpu,
        cpu_name=cpu,
        recommended_engine=rec_engine,
        mesh_native=mesh_ok,
        vram_gib=vram_gib,
        dxgi_index=dxgi_index,
    )
