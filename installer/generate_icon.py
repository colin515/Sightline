"""Generate a crisp multi-resolution Windows .ico icon for Sightline using Pillow."""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw


def render_icon_image(size: int = 256) -> Image.Image:
    """Render Sightline's dark-slate + cyan reticle icon at `size x size` RGBA."""
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    pad = max(2, int(size * 0.06))
    radius = max(4, int(size * 0.22))
    border_w = max(2, int(size * 0.045))

    # Rounded dark slate square
    draw.rounded_rectangle(
        (pad, pad, size - pad - 1, size - pad - 1),
        radius=radius,
        fill=(15, 23, 42, 255),
        outline=(56, 189, 248, 255),
        width=border_w,
    )

    # Outer cyan targeting ring
    cx, cy = size // 2, size // 2
    r_ring = int(size * 0.26)
    ring_w = max(2, int(size * 0.055))
    draw.ellipse(
        (cx - r_ring, cy - r_ring, cx + r_ring, cy + r_ring),
        outline=(56, 189, 248, 255),
        width=ring_w,
    )

    # Four subtle sightline tick marks
    tick_len = int(size * 0.09)
    tick_gap = int(size * 0.03)
    draw.line((cx, cy - r_ring - tick_len, cx, cy - r_ring + tick_gap), fill=(56, 189, 248, 255), width=ring_w)
    draw.line((cx, cy + r_ring - tick_gap, cx, cy + r_ring + tick_len), fill=(56, 189, 248, 255), width=ring_w)
    draw.line((cx - r_ring - tick_len, cy, cx - r_ring + tick_gap, cy), fill=(56, 189, 248, 255), width=ring_w)
    draw.line((cx + r_ring - tick_gap, cy, cx + r_ring + tick_len, cy), fill=(56, 189, 248, 255), width=ring_w)

    # Center emerald focus dot
    r_dot = max(2, int(size * 0.085))
    draw.ellipse(
        (cx - r_dot, cy - r_dot, cx + r_dot, cy + r_dot),
        fill=(34, 197, 94, 255),
    )
    return img


def generate_ico(output_path: Path) -> Path:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    base = render_icon_image(256)
    sizes = [(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)]
    base.save(output_path, format="ICO", sizes=sizes)
    return output_path


if __name__ == "__main__":
    out = Path(__file__).resolve().parent / "assets" / "sightline.ico"
    generate_ico(out)
    print(f"Generated {out} ({out.stat().st_size} bytes)")
