"""Gera o icone multi-resolucao do VIctory Engine Deck a partir do emblema do launcher."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "launcher"))

from artwork import render_app_icon  # noqa: E402

ICON_SIZES = (16, 24, 32, 48, 64, 128, 256)


def main() -> int:
    out = ROOT / "assets" / "victory-deck.ico"
    out.parent.mkdir(parents=True, exist_ok=True)
    # Renderiza grande e deixa o Pillow reduzir para cada tamanho do .ico.
    base = render_app_icon(1024, (16, 217, 142))
    base.save(out, format="ICO", sizes=[(s, s) for s in ICON_SIZES])
    print(f"Icone gerado: {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
