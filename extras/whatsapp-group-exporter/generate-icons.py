#!/usr/bin/env python3
"""Generate simple 16/48/128 PNG icons (not a WhatsApp trademark logo)."""
from pathlib import Path

from PIL import Image, ImageDraw

OUT = Path(__file__).resolve().parent / "icons"
OUT.mkdir(exist_ok=True)

BG = (26, 127, 110, 255)       # teal, not Meta/WhatsApp brand green
FG = (255, 255, 255, 255)
SHADOW = (12, 70, 62, 255)


def rounded_rect(draw, box, radius, fill):
    draw.rounded_rectangle(box, radius=radius, fill=fill)


def person(draw, cx, cy, scale, fill):
    """Simple head + shoulders silhouette."""
    hr = 5 * scale
    draw.ellipse((cx - hr, cy - hr, cx + hr, cy + hr), fill=fill)
    body_w, body_h = 9 * scale, 8 * scale
    top = cy + hr * 0.7
    draw.ellipse(
        (cx - body_w, top, cx + body_w, top + body_h * 2),
        fill=fill,
    )
    # flatten the bottom of the body so it sits in the badge
    # (ellipse may overflow; crop is inherent to the canvas)


def draw_icon(size: int) -> Image.Image:
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    pad = max(1, size // 16)
    radius = max(3, size // 4)
    rounded_rect(d, (pad, pad, size - pad - 1, size - pad - 1), radius, BG)

    s = size / 48.0
    # Two people, slightly overlapping
    if size >= 32:
        person(d, int(18 * s), int(20 * s), s, FG)
        person(d, int(31 * s), int(21 * s), s, FG)
        # small downward "export" chevron at the bottom
        cx, y = size // 2, int(36 * s)
        w, h = int(7 * s), int(5 * s)
        d.polygon([(cx - w, y - h // 2), (cx + w, y - h // 2), (cx, y + h)], fill=FG)
    else:
        # 16px: a single person glyph, no chevron (too cramped)
        person(d, size // 2, int(size * 0.40), size / 48.0, FG)

    return img


def main():
    for size in (16, 48, 128):
        path = OUT / f"icon{size}.png"
        draw_icon(size).save(path, "PNG")
        print(f"wrote {path} ({path.stat().st_size} bytes)")


if __name__ == "__main__":
    main()
