import re
import unittest
from pathlib import Path


def luminance(hex_color):
    if len(hex_color) == 3:
        hex_color = "".join(digit * 2 for digit in hex_color)
    channels = [int(hex_color[offset:offset + 2], 16) / 255 for offset in (0, 2, 4)]
    linear = [value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4
              for value in channels]
    return sum(weight * value for weight, value in zip((0.2126, 0.7152, 0.0722), linear, strict=True))


class TestResearchTheme(unittest.TestCase):
    def test_text_and_control_contrast(self):
        css = (Path(__file__).resolve().parents[2] / "apps/web/src/index.css").read_text(encoding="utf-8")
        for selector in ('[data-theme="dark"]', '[data-theme="light"]'):
            theme = css.split(f"{selector} {{", 1)[1].split("}", 1)[0]
            colors = dict(re.findall(r"--([\w-]+): #([\da-f]{3,6});", theme))
            for foreground, background, minimum in (
                ("muted", "panel", 4.5), ("sub", "rail", 4.5), ("sub", "panel", 4.5), ("sub", "hover", 4.5),
                ("accent", "select", 4.5), ("accent", "panel", 4.5), ("on", "primary", 4.5),
                ("on", "primary-hover", 4.5), ("control", "panel", 3), ("accent", "bg", 3),
            ):
                with self.subTest(theme=selector, foreground=foreground, background=background):
                    dark, light = sorted(luminance(colors[name]) for name in (foreground, background))
                    self.assertGreaterEqual((light + 0.05) / (dark + 0.05), minimum)
