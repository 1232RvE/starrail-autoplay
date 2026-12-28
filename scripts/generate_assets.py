"""Generate Astral Express cosmic-gold application icons and Inno Setup wizard images."""

from __future__ import annotations

import math
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

ROOT = Path(__file__).resolve().parent.parent
ASSETS_DIR = ROOT / "assets"


def _draw_four_point_star(
    draw: ImageDraw.ImageDraw,
    cx: float,
    cy: float,
    outer_r: float,
    inner_r: float,
    fill: tuple[int, int, int, int],
    rotation_deg: float = 0.0,
) -> None:
    pts: list[tuple[float, float]] = []
    for i in range(8):
        angle = math.radians(rotation_deg + i * 45.0 - 90.0)
        r = outer_r if i % 2 == 0 else inner_r
        pts.append((cx + r * math.cos(angle), cy + r * math.sin(angle)))
    draw.polygon(pts, fill=fill)


def build_app_icon(size: int = 512) -> Image.Image:
    """Create a crisp cosmic-indigo & Astral-gold icon at high resolution."""
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    # Rounded square cosmic background with subtle radial depth
    margin = int(size * 0.05)
    radius = int(size * 0.22)
    bg = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    bg_px = bg.load()
    cx, cy = size * 0.5, size * 0.46
    for y in range(size):
        for x in range(size):
            dx = (x - cx) / (size * 0.55)
            dy = (y - cy) / (size * 0.55)
            d = min(1.0, math.hypot(dx, dy))
            r = int(28 * (1 - d) + 10 * d)
            g = int(34 * (1 - d) + 13 * d)
            b = int(72 * (1 - d) + 26 * d)
            bg_px[x, y] = (r, g, b, 255)

    mask = Image.new("L", (size, size), 0)
    mask_draw = ImageDraw.Draw(mask)
    mask_draw.rounded_rectangle(
        [margin, margin, size - margin, size - margin],
        radius=radius,
        fill=255,
    )
    img.paste(bg, (0, 0), mask)

    # Golden orbital glow layer
    glow = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    gdraw = ImageDraw.Draw(glow)
    _draw_four_point_star(
        gdraw, size * 0.50, size * 0.49, size * 0.36, size * 0.11, (246, 200, 108, 170)
    )
    glow = glow.filter(ImageFilter.GaussianBlur(radius=size * 0.045))
    img = Image.alpha_composite(img, glow)
    draw = ImageDraw.Draw(img)

    # Subtle outer metallic-gold border
    border_w = max(2, int(size * 0.022))
    draw.rounded_rectangle(
        [margin, margin, size - margin, size - margin],
        radius=radius,
        outline=(226, 187, 114, 215),
        width=border_w,
    )

    # Slanted Astral Express orbital ring (drawn onto separate layer and rotated)
    ring = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    rdraw = ImageDraw.Draw(ring)
    rdraw.ellipse(
        [size * 0.13, size * 0.36, size * 0.87, size * 0.64],
        outline=(122, 198, 255, 195),
        width=max(3, int(size * 0.024)),
    )
    rdraw.ellipse(
        [size * 0.17, size * 0.39, size * 0.83, size * 0.61],
        outline=(244, 206, 126, 130),
        width=max(2, int(size * 0.01)),
    )
    ring = ring.rotate(-22, resample=Image.Resampling.BICUBIC)
    img = Image.alpha_composite(img, ring)
    draw = ImageDraw.Draw(img)

    # Primary golden four-point star (Astral Express emblem)
    _draw_four_point_star(
        draw, size * 0.50, size * 0.49, size * 0.34, size * 0.095, (245, 201, 110, 255)
    )
    # Inner bright champagne core
    _draw_four_point_star(
        draw, size * 0.50, size * 0.49, size * 0.21, size * 0.055, (255, 246, 218, 255)
    )
    # Small accent stars
    _draw_four_point_star(
        draw, size * 0.74, size * 0.26, size * 0.072, size * 0.022, (140, 216, 255, 245)
    )
    _draw_four_point_star(
        draw, size * 0.26, size * 0.73, size * 0.052, size * 0.016, (248, 216, 146, 230)
    )

    return img


def build_wizard_banner(icon_512: Image.Image) -> Image.Image:
    """164x314 sidebar BMP for Inno Setup modern wizard."""
    w, h = 164, 314
    img = Image.new("RGB", (w, h), (13, 17, 34))
    px = img.load()
    for y in range(h):
        t = y / max(1, h - 1)
        for x in range(w):
            tx = x / max(1, w - 1)
            r = int(12 + 18 * (1 - t) + 8 * tx)
            g = int(16 + 22 * (1 - t) + 8 * tx)
            b = int(34 + 46 * (1 - t) + 18 * tx)
            px[x, y] = (r, g, b)

    # Paste centered icon near top
    badge = icon_512.resize((112, 112), Image.Resampling.LANCZOS)
    img.paste(badge, ((w - 112) // 2, 42), badge)

    # Decorative cosmic gold accent bars
    draw = ImageDraw.Draw(img)
    draw.rectangle([28, 176, w - 28, 178], fill=(230, 189, 112))
    draw.rectangle([48, 188, w - 48, 189], fill=(104, 178, 240))
    # Subtle starfield dots at bottom
    stars = [(26, 224, 2), (134, 210, 2), (52, 260, 1), (112, 274, 2), (82, 242, 3), (38, 288, 1), (140, 256, 1)]
    for sx, sy, sr in stars:
        draw.ellipse([sx - sr, sy - sr, sx + sr, sy + sr], fill=(244, 214, 146))
    return img


def build_wizard_small(icon_512: Image.Image) -> Image.Image:
    """55x58 header BMP for Inno Setup modern wizard."""
    img = Image.new("RGB", (55, 58), (16, 21, 42))
    badge = icon_512.resize((48, 48), Image.Resampling.LANCZOS)
    img.paste(badge, (3, 5), badge)
    return img


def main() -> int:
    ASSETS_DIR.mkdir(parents=True, exist_ok=True)
    icon_512 = build_app_icon(512)

    icon_256_path = ASSETS_DIR / "icon_256.png"
    icon_512.resize((256, 256), Image.Resampling.LANCZOS).save(icon_256_path)

    ico_path = ASSETS_DIR / "icon.ico"
    icon_512.save(
        ico_path,
        format="ICO",
        sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)],
    )

    wizard_bmp = build_wizard_banner(icon_512)
    wizard_bmp.save(ASSETS_DIR / "installer_wizard.bmp", format="BMP")

    small_bmp = build_wizard_small(icon_512)
    small_bmp.save(ASSETS_DIR / "installer_small.bmp", format="BMP")

    print(f"Generated assets in {ASSETS_DIR}: icon.ico, icon_256.png, installer_wizard.bmp, installer_small.bmp")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
