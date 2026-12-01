"""Valida o icone multi-resolucao usado pelo atalho do launcher."""

import unittest
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
ICON = ROOT / "assets" / "victory-deck.ico"


class IconTests(unittest.TestCase):
    def test_icon_has_windows_sizes(self) -> None:
        self.assertTrue(ICON.exists(), f"icone ausente: {ICON}")
        with Image.open(ICON) as img:
            sizes = {tuple(size) for size in (img.info.get("sizes") or {img.size})}
        for expected in ((16, 16), (32, 32), (48, 48), (256, 256)):
            self.assertIn(expected, sizes)


if __name__ == "__main__":
    unittest.main()
