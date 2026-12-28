"""Generate the application icon and refresh the bundled 32-bit Keil DLL."""

from __future__ import annotations

import shutil
from pathlib import Path

from PIL import Image, ImageDraw

CLIENT_DIR = Path(__file__).resolve().parents[1]
ROOT = CLIENT_DIR.parent
ASSETS = CLIENT_DIR / "wle_client" / "assets"


def _lerp(a: int, b: int, t: float) -> int:
    return int(round(a + (b - a) * t))


def build_icon() -> None:
    scale = 1024
    image = Image.new("RGBA", (scale, scale), (0, 0, 0, 0))
    gradient = Image.new("RGBA", (scale, scale))
    gd = ImageDraw.Draw(gradient)
    for y in range(scale):
        t = y / (scale - 1)
        gd.line(
            [(0, y), (scale, y)],
            fill=(_lerp(59, 29, t), _lerp(130, 78, t), _lerp(246, 216, t), 255),
        )
    mask = Image.new("L", (scale, scale), 0)
    ImageDraw.Draw(mask).rounded_rectangle((64, 64, 960, 960), radius=228, fill=255)
    image.paste(gradient, (0, 0), mask)
    draw = ImageDraw.Draw(image)

    # Soft highlight ring.
    draw.ellipse((640, 94, 928, 382), fill=(255, 255, 255, 24))
    draw.ellipse((720, 174, 952, 406), fill=(255, 255, 255, 18))

    points = [(272, 344), (378, 704), (512, 438), (646, 704), (752, 344)]
    stroke = 112
    draw.line(points, fill=(255, 255, 255, 255), width=stroke, joint="curve")
    for x, y in points:
        r = stroke // 2
        draw.ellipse((x - r, y - r, x + r, y + r), fill=(255, 255, 255, 255))

    # Small wireless accent.
    draw.ellipse((782, 758, 838, 814), fill=(255, 255, 255, 255))
    draw.arc((746, 722, 874, 850), start=-60, end=35, fill=(255, 255, 255, 255), width=26)
    draw.arc((710, 686, 910, 886), start=-60, end=35, fill=(255, 255, 255, 255), width=26)

    icon = image.resize((512, 512), Image.Resampling.LANCZOS)
    icon.save(ASSETS / "app_icon.png")
    image.save(
        ASSETS / "app.ico",
        format="ICO",
        sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)],
    )
    print(f"Generated {ASSETS / 'app.ico'}")


def copy_driver() -> None:
    source = ROOT / "keil-driver" / "build" / "CMSIS_DAP.dll"
    if source.exists():
        shutil.copyfile(source, ASSETS / "CMSIS_DAP.dll")
        print(f"Refreshed {ASSETS / 'CMSIS_DAP.dll'} ({source.stat().st_size} bytes)")
    else:
        print(f"WARNING: driver not found at {source}")


if __name__ == "__main__":
    ASSETS.mkdir(parents=True, exist_ok=True)
    build_icon()
    copy_driver()
