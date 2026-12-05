"""Original Carbon/Obsidian Cockpit renderer for VIctory Engine Deck (Multi-GPU).
100% custom architectural bento design with dynamic GPU-vendor theming:
  - NVIDIA RTX: Emerald / Ice Cyan
  - AMD RDNA2+: Radeon Crimson / Coral
  - AMD RX 580 (No Mesh Shaders): Forge Amber / Copper
"""

from __future__ import annotations

import functools
import math
from pathlib import Path
from typing import Iterable, Optional, Tuple

from PIL import Image, ImageDraw, ImageFilter, ImageFont

FONTS_DIR = Path(r"C:\Windows\Fonts")
SIDEBAR_W = 236


@functools.lru_cache(maxsize=64)
def _load_font_cached(candidates: Tuple[str, ...], size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for name in candidates:
        p = FONTS_DIR / name
        if p.exists():
            try:
                return ImageFont.truetype(str(p), size=size)
            except OSError:
                continue
    return ImageFont.load_default()


def load_font(candidates: Iterable[str], size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    return _load_font_cached(tuple(candidates), size)


def _lerp(c1: Tuple[int, int, int], c2: Tuple[int, int, int], t: float) -> Tuple[int, int, int]:
    t = max(0.0, min(1.0, t))
    return (
        int(c1[0] + (c2[0] - c1[0]) * t),
        int(c1[1] + (c2[1] - c1[1]) * t),
        int(c1[2] + (c2[2] - c1[2]) * t),
    )


def _horizontal_gradient(width: int, height: int, c1: Tuple[int, int, int], c2: Tuple[int, int, int]) -> Image.Image:
    """Fast C-speed horizontal RGB gradient via 1-row NEAREST stretch (50x faster than nested Python loops)."""
    row = Image.new("RGBA", (max(1, width), 1))
    denom = max(1, width - 1)
    row.putdata([(*_lerp(c1, c2, x / denom), 255) for x in range(max(1, width))])
    return row.resize((max(1, width), max(1, height)), Image.Resampling.NEAREST)


def _draw_hex_emblem(draw: ImageDraw.ImageDraw, cx: int, cy: int, r: int, accent: Tuple[int, int, int]) -> None:
    pts = [
        (cx + r * math.cos(math.radians(60 * i - 30)), cy + r * math.sin(math.radians(60 * i - 30)))
        for i in range(6)
    ]
    draw.polygon(pts, fill=(16, 22, 35, 255), outline=(*accent, 255))
    draw.line(pts + [pts[0]], fill=(*accent, 255), width=2)
    fnt = load_font(["segoeuib.ttf", "arialbd.ttf"], int(r * 1.15))
    draw.text((cx, cy - 1), "V", font=fnt, fill=(244, 248, 255, 255), anchor="mm")


def render_deck_backdrop(
    width: int = 1080,
    height: int = 650,
    accent: Tuple[int, int, int] = (16, 217, 142),
    accent2: Tuple[int, int, int] = (56, 189, 248),
) -> Image.Image:
    """Renders the v2.7 Carbon/Obsidian Cockpit bento layout tinted to the active GPU vendor."""
    img = Image.new("RGBA", (width, height), (9, 12, 18, 255))
    draw = ImageDraw.Draw(img, "RGBA")

    # 1. Precision architectural grid on main workspace
    grid_step = 32
    for gx in range(SIDEBAR_W, width, grid_step):
        draw.line([(gx, 58), (gx, height)], fill=(18, 25, 38, 125), width=1)
    for gy in range(58, height, grid_step):
        draw.line([(SIDEBAR_W, gy), (width, gy)], fill=(18, 25, 38, 125), width=1)

    # 2. Subtle radial vendor ambient glow
    glow = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow, "RGBA")
    gd.ellipse([width - 340, -140, width + 180, 280], fill=(*accent, 44))
    gd.ellipse([SIDEBAR_W - 80, height - 220, SIDEBAR_W + 340, height + 160], fill=(*accent2, 26))
    glow = glow.filter(ImageFilter.GaussianBlur(radius=68))
    img = Image.alpha_composite(img, glow)
    draw = ImageDraw.Draw(img, "RGBA")

    # 3. Left Navigation Rail (brushed dark carbon with subtle diagonal micro-texture)
    draw.rectangle([0, 0, SIDEBAR_W, height], fill=(13, 17, 26, 255))
    for d in range(-height, SIDEBAR_W + height, 14):
        draw.line([(d, 0), (d - height // 2, height)], fill=(22, 30, 44, 46), width=1)
    draw.line([(SIDEBAR_W, 0), (SIDEBAR_W, height)], fill=(34, 46, 68, 225), width=1)

    # Brand emblem & header in sidebar
    _draw_hex_emblem(draw, 36, 36, 18, accent)
    f_brand = load_font(["segoeuib.ttf", "arialbd.ttf"], 15)
    f_sub = load_font(["consolab.ttf", "segoeui.ttf"], 10)
    draw.text((64, 27), "VICTORY DECK", font=f_brand, fill=(242, 246, 252, 255), anchor="lm")
    draw.text((64, 45), "ONDA 22 · v2.7", font=f_sub, fill=(*accent, 238), anchor="lm")
    draw.line([(16, 68), (SIDEBAR_W - 16, 68)], fill=(34, 46, 68, 185), width=1)

    # Hardware Detected card in sidebar (y = 342..494)
    draw.rounded_rectangle([14, 342, SIDEBAR_W - 14, 494], radius=10, fill=(17, 23, 35, 246), outline=(36, 48, 70, 215), width=1)
    draw.rounded_rectangle([24, 342, 92, 345], radius=1, fill=(*accent2, 220))

    # 4. Top Command Strip across workspace
    draw.rectangle([SIDEBAR_W + 1, 0, width, 58], fill=(12, 16, 24, 248))
    draw.line([(SIDEBAR_W + 1, 58), (width, 58)], fill=(34, 46, 68, 225), width=1)
    top_bar = _horizontal_gradient(width - SIDEBAR_W - 1, 2, accent, accent2)
    img.paste(top_bar, (SIDEBAR_W + 1, 0))
    draw = ImageDraw.Draw(img, "RGBA")

    # 5. Balanced Bento Cards on Main Workspace (v2.7)
    def bento_card(x0: int, y0: int, x1: int, y1: int, top_accent: Optional[Tuple[int, int, int]] = None) -> None:
        draw.rounded_rectangle([x0, y0, x1, y1], radius=12, fill=(16, 22, 34, 238), outline=(38, 52, 74, 228), width=1)
        if top_accent is not None:
            draw.rounded_rectangle([x0 + 16, y0, x0 + 96, y0 + 3], radius=1, fill=(*top_accent, 245))

    # Row 1 (y=72..272, h=200): 2x2 Roomy Preset Grid + Game Dir (left) & Memory + CPU Boosts (right)
    bento_card(256, 72, 694, 272, accent)
    draw.line([(272, 202), (678, 202)], fill=(34, 46, 68, 175), width=1)
    bento_card(710, 72, width - 20, 272, accent2)

    # Row 2 (y=284..404, h=120): Slim Shader & Pipeline Warming Dock
    bento_card(256, 284, width - 20, 404, accent)

    # Row 3 (y=416..630, h=214): Taller Telemetry Console (left) & Hero Launch Bay (right)
    bento_card(256, 416, 774, height - 20, (74, 96, 130))
    bento_card(790, 416, width - 20, height - 20, accent)

    # Subtle in-game hotkey chip strip inside Launch Bay (above INICIAR JOGO)
    draw.rounded_rectangle([808, 518, 1042, 540], radius=6, fill=(12, 17, 27, 235), outline=(36, 50, 74, 200), width=1)
    f_chip = load_font(["consolab.ttf", "segoeui.ttf"], 9)
    draw.text((925, 529), "F1 Config  ·  F3 HUD  ·  F4 Mod Pro", font=f_chip, fill=(142, 168, 204, 240), anchor="mm")

    return img.convert("RGB")


@functools.lru_cache(maxsize=256)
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
) -> Image.Image:
    """Renders a 2x-supersampled button, sidebar engine card, or multi-line warming tile (LRU cached)."""
    s = 2
    w, h, r = width * s, height * s, radius * s
    grad = _horizontal_gradient(w, h, bg1, bg2)
    mask = Image.new("L", (w, h), 0)
    md = ImageDraw.Draw(mask)
    md.rounded_rectangle([0, 0, w - 1, h - 1], radius=r, fill=255)
    grad.putalpha(mask)

    draw = ImageDraw.Draw(grad, "RGBA")
    if left_bar is not None:
        bar = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        bd = ImageDraw.Draw(bar, "RGBA")
        bd.rectangle([0, 0, 5 * s, h], fill=(*left_bar, 255))
        bar.putalpha(Image.composite(bar.split()[3], Image.new("L", (w, h), 0), mask))
        grad = Image.alpha_composite(grad, bar)
        draw = ImageDraw.Draw(grad, "RGBA")

    if outline is not None:
        draw.rounded_rectangle([1, 1, w - 2, h - 2], radius=r, outline=outline, width=s)

    f_title = load_font(["segoeuib.ttf", "arialbd.ttf"], font_size * s)
    f_sub = load_font(["segoeui.ttf", "arial.ttf"], max(8, font_size - 2) * s)

    if subtitle:
        if align_left:
            tx = 14 * s if left_bar is not None else 11 * s
            draw.text((tx, int(h * 0.34)), text, font=f_title, fill=(*text_color, 255), anchor="lm")
            draw.text((tx, int(h * 0.69)), subtitle, font=f_sub, fill=(*sub_color, 255), anchor="lm")
        else:
            draw.text((w // 2, int(h * 0.35)), text, font=f_title, fill=(*text_color, 255), anchor="mm")
            draw.text((w // 2, int(h * 0.70)), subtitle, font=f_sub, fill=(*sub_color, 255), anchor="mm")
    elif icon in ("play", "stop"):
        bbox = draw.textbbox((0, 0), text, font=f_title)
        tw = bbox[2] - bbox[0]
        ic = int(font_size * s * 0.64)
        gap = 10 * s
        start_x = (w - (ic + gap + tw)) // 2
        cy = h // 2
        if icon == "play":
            draw.polygon([(start_x, cy - ic // 2), (start_x, cy + ic // 2), (start_x + ic, cy)], fill=(*text_color, 255))
        else:
            pad = ic // 10
            draw.rounded_rectangle(
                [start_x + pad, cy - ic // 2 + pad, start_x + ic - pad, cy + ic // 2 - pad],
                radius=2 * s,
                fill=(*text_color, 255),
            )
        draw.text((start_x + ic + gap, cy - s), text, font=f_title, fill=(*text_color, 255), anchor="lm")
    else:
        draw.text((w // 2, h // 2 - s), text, font=f_title, fill=(*text_color, 255), anchor="mm")

    return grad.resize((width, height), Image.Resampling.LANCZOS)


def render_app_icon(size: int = 64, accent: Tuple[int, int, int] = (16, 217, 142)) -> Image.Image:
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img, "RGBA")
    _draw_hex_emblem(d, size // 2, size // 2, int(size * 0.44), accent)
    return img
