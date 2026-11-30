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


def _lerp(c1: Tuple[int, int, int], c2: Tuple[int, int, int], t: float) -> Tuple[int, int, int]:
    t = max(0.0, min(1.0, t))
    return (
        int(c1[0] + (c2[0] - c1[0]) * t),
        int(c1[1] + (c2[1] - c1[1]) * t),
        int(c1[2] + (c2[2] - c1[2]) * t),
    )


def _draw_hex_emblem(
    draw: ImageDraw.ImageDraw,
    cx: int,
    cy: int,
    r: int,
    accent: Tuple[int, int, int],
    line_width: int = 2,
) -> None:
    pts = [
        (cx + r * math.cos(math.radians(60 * i - 30)), cy + r * math.sin(math.radians(60 * i - 30)))
        for i in range(6)
    ]
    draw.polygon(pts, fill=(17, 23, 36, 255), outline=(*accent, 255))
    # Crisp outer hex ring, wider on high-DPI renders.
    draw.line(pts + [pts[0]], fill=(*accent, 255), width=max(1, line_width))
    fnt = load_font(["segoeuib.ttf", "arialbd.ttf"], int(r * 1.15))
    draw.text((cx, cy - 1), "V", font=fnt, fill=(244, 248, 255, 255), anchor="mm")


def render_deck_backdrop(
    width: int = BASE_W,
    height: int = BASE_H,
    accent: Tuple[int, int, int] = (16, 217, 142),
    accent2: Tuple[int, int, int] = (56, 189, 248),
) -> Image.Image:
    """Renders the Carbon/Obsidian cockpit at the requested resolution.

    All design coordinates are scaled together, so maximizing the window produces
    native-resolution lines and text instead of enlarging a 1080x650 bitmap.
    """
    scale = width / BASE_W

    def S(value: float) -> int:
        return int(round(value * scale))

    one_px = max(1, S(1))
    sidebar = S(SIDEBAR_W)
    img = Image.new("RGBA", (width, height), (9, 12, 18, 255))
    draw = ImageDraw.Draw(img, "RGBA")

    # 1. Precision architectural grid on main workspace
    grid_step = max(2, S(32))
    for gx in range(sidebar, width, grid_step):
        draw.line([(gx, S(56)), (gx, height)], fill=(18, 25, 38, 130), width=one_px)
    for gy in range(S(56), height, grid_step):
        draw.line([(sidebar, gy), (width, gy)], fill=(18, 25, 38, 130), width=one_px)

    # 2. Subtle radial vendor ambient glow in upper-right and lower-right workspace corners
    glow = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow, "RGBA")
    gd.ellipse([width - S(340), -S(140), width + S(180), S(280)], fill=(*accent, 42))
    gd.ellipse([sidebar - S(80), height - S(220), sidebar + S(340), height + S(160)], fill=(*accent2, 26))
    glow = glow.filter(ImageFilter.GaussianBlur(radius=max(1, S(68))))
    img = Image.alpha_composite(img, glow)
    draw = ImageDraw.Draw(img, "RGBA")

    # 3. Left Navigation Rail (brushed dark carbon with subtle diagonal micro-texture)
    draw.rectangle([0, 0, sidebar, height], fill=(13, 17, 26, 255))
    for d in range(-height, sidebar + height, max(2, S(14))):
        draw.line([(d, 0), (d - height // 2, height)], fill=(22, 30, 44, 48), width=one_px)
    draw.line([(sidebar, 0), (sidebar, height)], fill=(34, 46, 68, 220), width=one_px)

    # Brand emblem & header in sidebar
    _draw_hex_emblem(draw, S(36), S(36), S(18), accent, line_width=max(1, S(2)))
    f_brand = load_font(["segoeuib.ttf", "arialbd.ttf"], max(1, S(15)))
    f_sub = load_font(["consolab.ttf", "segoeui.ttf"], max(1, S(10)))
    draw.text((S(64), S(27)), "VICTORY DECK", font=f_brand, fill=(242, 246, 252, 255), anchor="lm")
    version = deck_version()
    version_tag = f" · v{version}" if version else ""
    draw.text((S(64), S(45)), f"MULTI-GPU{version_tag}", font=f_sub, fill=(*accent, 235), anchor="lm")
    draw.line([(S(16), S(68)), (sidebar - S(16), S(68))], fill=(34, 46, 68, 180), width=one_px)

    # Hardware Detected card in sidebar
    draw.rounded_rectangle(
        [S(14), S(344), sidebar - S(14), S(492)],
        radius=S(10), fill=(17, 23, 35, 245), outline=(36, 48, 70, 210), width=one_px,
    )
    draw.rectangle([S(14), S(344), sidebar - S(14), S(347)], fill=(*accent2, 180))

    # 4. Top Command Strip across workspace
    draw.rectangle([sidebar + 1, 0, width, S(58)], fill=(12, 16, 24, 245))
    draw.line([(sidebar + 1, S(58)), (width, S(58))], fill=(34, 46, 68, 220), width=one_px)
    # Thin vendor accent bar on top edge
    bar_h = max(1, S(2))
    for x in range(sidebar + 1, width):
        t = (x - sidebar) / max(1, width - sidebar)
        c = _lerp(accent, accent2, t)
        draw.line([(x, 0), (x, bar_h - 1)], fill=(*c, 255), width=1)

    # 5. Bento Cards on Main Workspace
    def bento_card(x0: int, y0: int, x1: int, y1: int, top_accent: Optional[Tuple[int, int, int]] = None) -> None:
        draw.rounded_rectangle(
            [S(x0), S(y0), S(x1), S(y1)],
            radius=S(12), fill=(16, 22, 34, 236), outline=(38, 52, 74, 225), width=one_px,
        )
        if top_accent is not None:
            draw.rounded_rectangle(
                [S(x0 + 16), S(y0), S(x0 + 92), S(y0 + 3)],
                radius=max(1, S(1)), fill=(*top_accent, 245),
            )

    # Row 1: Profile/Game Folder (left) & 40s Memory Cleaner (right)
    bento_card(256, 74, 694, 244, accent)
    bento_card(710, 74, BASE_W - 20, 244, accent2)
    # Row 2: Full-width Shader & Pipeline Warming Dock
    bento_card(256, 260, BASE_W - 20, 420, accent)
    # Row 3: Live Telemetry Console (left) & Launch Bay (right)
    bento_card(256, 436, 774, BASE_H - 20, (74, 96, 130))
    bento_card(790, 436, BASE_W - 20, BASE_H - 20, accent)

    return img.convert("RGB")


def render_deck_button(
    width: int,
    height: int,
    text: str,
    bg1: Tuple[int, int, int],
    bg2: Tuple[int, int, int],
    radius: int = 9,
    font_size: int = 10,
    subtitle: Optional[str] = None,
    outline: Optional[Tuple[int, int, int, int]] = (52, 68, 96, 230),
    text_color: Tuple[int, int, int] = (242, 246, 252),
    sub_color: Tuple[int, int, int] = (154, 168, 192),
    left_bar: Optional[Tuple[int, int, int]] = None,
    icon: Optional[str] = None,
    align_left: bool = False,
    ui_scale: float = 1.0,
) -> Image.Image:
    """Renders a 2x-supersampled button, sidebar engine card, or multi-line warming tile."""
    s = 2
    w, h, r = width * s, height * s, radius * s
    # Horizontal gradient: build a single row and replicate it, avoiding a
    # Python loop over every pixel when the launcher is rendered at high DPI.
    grad = Image.new("RGBA", (w, 1), (0, 0, 0, 0))
    px = grad.load()
    for x in range(w):
        col = _lerp(bg1, bg2, x / max(1, w - 1))
        px[x, 0] = (col[0], col[1], col[2], 255)
    if h > 1:
        grad = grad.resize((w, h), Image.Resampling.NEAREST)
    mask = Image.new("L", (w, h), 0)
    md = ImageDraw.Draw(mask)
    md.rounded_rectangle([0, 0, w - 1, h - 1], radius=r, fill=255)
    grad.putalpha(mask)

    draw = ImageDraw.Draw(grad, "RGBA")
    if left_bar is not None:
        bar = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        bd = ImageDraw.Draw(bar, "RGBA")
        bd.rectangle([0, 0, max(1, round(5 * ui_scale)) * s, h], fill=(*left_bar, 255))
        bar.putalpha(Image.composite(bar.split()[3], Image.new("L", (w, h), 0), mask))
        grad = Image.alpha_composite(grad, bar)
        draw = ImageDraw.Draw(grad, "RGBA")

    if outline is not None:
        outline_w = max(1, round(1 * ui_scale)) * s
        draw.rounded_rectangle([1, 1, w - 2, h - 2], radius=r, outline=outline, width=outline_w)

    f_title = load_font(["segoeuib.ttf", "arialbd.ttf"], font_size * s)
    f_sub = load_font(["segoeui.ttf", "arial.ttf"], max(8, font_size - 2) * s)

    if subtitle:
        if align_left:
            tx = max(1, round((16 if left_bar is not None else 12) * ui_scale)) * s
            draw.text((tx, int(h * 0.35)), text, font=f_title, fill=(*text_color, 255), anchor="lm")
            draw.text((tx, int(h * 0.68)), subtitle, font=f_sub, fill=(*sub_color, 255), anchor="lm")
        else:
            draw.text((w // 2, int(h * 0.36)), text, font=f_title, fill=(*text_color, 255), anchor="mm")
            draw.text((w // 2, int(h * 0.69)), subtitle, font=f_sub, fill=(*sub_color, 255), anchor="mm")
    elif icon in ("play", "stop"):
        bbox = draw.textbbox((0, 0), text, font=f_title)
        tw = bbox[2] - bbox[0]
        ic = int(font_size * s * 0.64)
        gap = max(1, round(10 * ui_scale)) * s
        start_x = (w - (ic + gap + tw)) // 2
        cy = h // 2
        if icon == "play":
            draw.polygon([(start_x, cy - ic // 2), (start_x, cy + ic // 2), (start_x + ic, cy)], fill=(*text_color, 255))
        else:
            pad = ic // 10
            draw.rounded_rectangle([start_x + pad, cy - ic // 2 + pad, start_x + ic - pad, cy + ic // 2 - pad], radius=2 * s, fill=(*text_color, 255))
        draw.text((start_x + ic + gap, cy - s), text, font=f_title, fill=(*text_color, 255), anchor="lm")
    else:
        draw.text((w // 2, h // 2 - s), text, font=f_title, fill=(*text_color, 255), anchor="mm")

    return grad.resize((width, height), Image.Resampling.LANCZOS)


def render_app_icon(size: int = 64, accent: Tuple[int, int, int] = (16, 217, 142)) -> Image.Image:
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img, "RGBA")
    _draw_hex_emblem(d, size // 2, size // 2, int(size * 0.44), accent)
    return img
