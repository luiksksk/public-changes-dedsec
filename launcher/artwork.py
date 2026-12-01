"""Original Carbon/Obsidian Cockpit renderer for VIctory Engine Deck (Multi-GPU).
100% custom architectural bento design with dynamic GPU-vendor theming:
  - NVIDIA RTX: Emerald / Ice Cyan
  - AMD RDNA2+: Radeon Crimson / Coral
  - AMD RX 580 (No Mesh Shaders): Forge Amber / Copper
"""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Iterable, Optional, Tuple

from PIL import Image, ImageDraw, ImageFilter, ImageFont

FONTS_DIR = Path(r"C:\Windows\Fonts")
BASE_W = 1080
BASE_H = 650
SIDEBAR_W = 236
VERSION_FILE = Path(__file__).with_name("version.json")


def deck_version() -> str:
    """Single source of truth for the version shown by the launcher artwork."""
    try:
        return str(json.loads(VERSION_FILE.read_text(encoding="utf-8")).get("version", "")).strip()
    except (OSError, ValueError):
        return ""

def load_font(candidates: Iterable[str], size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for name in candidates:
        p = FONTS_DIR / name
        if p.exists():
            try:
                return ImageFont.truetype(str(p), size=size)
            except OSError:
                continue
    return ImageFont.load_default()
