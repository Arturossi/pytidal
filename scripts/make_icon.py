"""Draw the app icon and write it in the formats the app needs.

Needs Pillow (``pip install Pillow``), but only to change the icon: the results are committed.

Writes ``assets/icon.ico`` (Windows), ``assets/icon.icns`` (macOS) and ``pytidal/webui/icon.png`` (the browser tab and the
page). The picture is a sine wave, the shape every pattern in pytidal starts from, with the notes on it.
"""
import math
from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
SIZE = 1024
TOP, BOTTOM = (34, 38, 52), (17, 19, 26)              # the page's own dark colours
BLUE, PINK = (106, 163, 255), (255, 158, 199)         # its accent and mini-notation colours


def mix(a, b, t):
    return tuple(round(a[i] + (b[i] - a[i]) * t) for i in range(3))


def draw() -> Image.Image:
    """The icon at full size."""
    background = Image.new("RGB", (SIZE, SIZE))
    pixels = ImageDraw.Draw(background)
    for y in range(SIZE):
        pixels.line([(0, y), (SIZE, y)], fill=mix(TOP, BOTTOM, y / SIZE))
    mask = Image.new("L", (SIZE, SIZE), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, SIZE - 1, SIZE - 1], radius=int(SIZE * 0.22), fill=255)
    icon = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0))
    icon.paste(background, (0, 0), mask)

    wave = ImageDraw.Draw(icon)
    left, right, middle, height, thick = 150, SIZE - 150, SIZE // 2, 230, 56
    steps = 1600
    for i in range(steps + 1):                                       # two periods, drawn as a trail of round dots
        t = i / steps
        x = left + (right - left) * t
        y = middle - height * math.sin(t * 4 * math.pi)
        wave.ellipse([x - thick / 2, y - thick / 2, x + thick / 2, y + thick / 2], fill=mix(BLUE, PINK, t))
    for t in (0.125, 0.375, 0.625, 0.875):                           # the notes: one on each peak and trough
        x = left + (right - left) * t
        y = middle - height * math.sin(t * 4 * math.pi)
        wave.ellipse([x - 62, y - 62, x + 62, y + 62], fill=(245, 247, 252))
        wave.ellipse([x - 36, y - 36, x + 36, y + 36], fill=mix(BLUE, PINK, t))
    return icon


def main() -> None:
    icon = draw()
    (ROOT / "assets").mkdir(exist_ok=True)
    icon.save(ROOT / "assets" / "icon.ico", sizes=[(s, s) for s in (16, 24, 32, 48, 64, 128, 256)])
    icon.save(ROOT / "assets" / "icon.icns")
    icon.resize((256, 256), Image.LANCZOS).save(ROOT / "pytidal" / "webui" / "icon.png", optimize=True)
    icon.resize((512, 512), Image.LANCZOS).save(ROOT / "assets" / "icon-preview.png", optimize=True)
    print("wrote assets/icon.ico, assets/icon.icns, assets/icon-preview.png and pytidal/webui/icon.png")


if __name__ == "__main__":
    main()
