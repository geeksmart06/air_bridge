"""Draw the app icon (a radar sweep on night) and build AirBridge.icns. Run on macOS."""

import math
import shutil
import subprocess
import sys
from pathlib import Path

from PIL import Image, ImageDraw

NIGHT, PAPER, DIM, SODIUM = "#191A14", "#E8E2D0", "#7A7663", "#FF8A1F"
HERE = Path(__file__).parent


def draw(size: int = 1024) -> Image.Image:
    s = 4  # supersample
    n = size * s
    img = Image.new("RGBA", (n, n), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    pad = int(n * 0.1)
    d.rounded_rectangle((pad, pad, n - pad, n - pad), radius=int(n * 0.18), fill=NIGHT)
    cx = cy = n / 2
    R = n * 0.3
    for i in range(1, 4):
        r = R * i / 3
        d.ellipse((cx - r, cy - r, cx + r, cy + r), outline=DIM, width=max(2, n // 400))
    a = math.radians(-50)
    glow = Image.new("RGBA", (n, n), (0, 0, 0, 0))
    g = ImageDraw.Draw(glow)
    for k in range(60):  # afterglow, blended over the night background
        ak = a - math.radians(k * 0.8)
        alpha = int(70 * (1 - k / 60) ** 2)
        g.line((cx, cy, cx + R * math.cos(ak), cy + R * math.sin(ak)),
               fill=(255, 138, 31, alpha), width=max(2, n // 120))
    img.alpha_composite(glow)
    d = ImageDraw.Draw(img)
    d.line((cx, cy, cx + R * math.cos(a), cy + R * math.sin(a)), fill=SODIUM, width=n // 110)
    px, py, pr = cx + R * 0.62 * math.cos(-2.2), cy + R * 0.62 * math.sin(-2.2), n * 0.022
    d.ellipse((px - pr, py - pr, px + pr, py + pr), fill=PAPER)
    return img.resize((size, size), Image.LANCZOS)


def main() -> None:
    base = draw()
    base.save(HERE / "icon.png")
    if sys.platform != "darwin":
        base.save(HERE / "icon.ico", sizes=[(256, 256), (64, 64), (32, 32), (16, 16)])
        return
    iconset = HERE / "AirBridge.iconset"
    iconset.mkdir(exist_ok=True)
    for px in (16, 32, 128, 256, 512):
        base.resize((px, px), Image.LANCZOS).save(iconset / f"icon_{px}x{px}.png")
        base.resize((px * 2, px * 2), Image.LANCZOS).save(iconset / f"icon_{px}x{px}@2x.png")
    subprocess.run(["iconutil", "-c", "icns", str(iconset), "-o", str(HERE / "AirBridge.icns")],
                   check=True)
    shutil.rmtree(iconset)
    base.save(HERE / "icon.ico", sizes=[(256, 256), (64, 64), (32, 32), (16, 16)])


if __name__ == "__main__":
    main()
