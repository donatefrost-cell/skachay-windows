from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter


def diagonal_gradient(size):
    """Build a smooth top-left to bottom-right indigo-violet gradient."""
    grid = 256
    c_top = (123, 107, 246)     # #7B6BF6
    c_mid = (91, 75, 224)       # #5B4BE0
    c_bot = (60, 47, 163)       # #3C2FA3
    buf = bytearray(grid * grid * 3)
    idx = 0
    denom = 2 * (grid - 1)
    for y in range(grid):
        for x in range(grid):
            t = (x + y) / denom
            if t <= 0.5:
                k = t * 2.0
                a, b = c_top, c_mid
            else:
                k = (t - 0.5) * 2.0
                a, b = c_mid, c_bot
            buf[idx] = round(a[0] + (b[0] - a[0]) * k)
            buf[idx + 1] = round(a[1] + (b[1] - a[1]) * k)
            buf[idx + 2] = round(a[2] + (b[2] - a[2]) * k)
            idx += 3
    img = Image.frombytes("RGB", (grid, grid), bytes(buf))
    return img.resize((size, size), Image.Resampling.BICUBIC).convert("RGBA")


def draw_mark(canvas, color, width=96, y_offset=0):
    arrow_color, tray_color = color
    size = canvas.width
    r = width // 2

    def draw_capsule_segment(target_draw, p1, p2, fill):
        x1, y1 = p1[0], p1[1] + y_offset
        x2, y2 = p2[0], p2[1] + y_offset
        target_draw.line([(x1, y1), (x2, y2)], fill=fill, width=width)
        for px, py in ((x1, y1), (x2, y2)):
            target_draw.ellipse((px - r, py - r, px + r, py + r), fill=fill)

    # Smooth arrow shaft and chevron head
    arrow_layer = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    ad = ImageDraw.Draw(arrow_layer)
    draw_capsule_segment(ad, (512, 250), (512, 566), arrow_color)
    draw_capsule_segment(ad, (340, 424), (512, 596), arrow_color)
    draw_capsule_segment(ad, (512, 596), (684, 424), arrow_color)
    canvas.alpha_composite(arrow_layer)

    # Smooth concentric U-tray constructed from rounded rectangles + round caps
    tray_mask = Image.new("L", (size, size), 0)
    td = ImageDraw.Draw(tray_mask)
    left_x, right_x = 278, 746
    top_y, bot_y = 626 + y_offset, 816 + y_offset
    outer_r = 112
    inner_r = outer_r - width
    td.rounded_rectangle((left_x - r, top_y - outer_r - 20, right_x + r, bot_y), radius=outer_r, fill=255)
    td.rounded_rectangle((left_x + r, top_y - outer_r - 20, right_x - r, bot_y - width), radius=inner_r, fill=0)
    td.rectangle((0, 0, size, top_y), fill=0)
    for px in (left_x, right_x):
        td.ellipse((px - r, top_y - r, px + r, top_y + r), fill=255)
    tray_layer = Image.new("RGBA", (size, size), tray_color)
    if tray_layer.getchannel("A").getextrema() == (255, 255):
        tray_layer.putalpha(tray_mask)
    else:
        combined_alpha = Image.composite(tray_layer.getchannel("A"), Image.new("L", (size, size), 0), tray_mask)
        tray_layer.putalpha(combined_alpha)
    canvas.alpha_composite(tray_layer)


def main():
    directory = Path(__file__).resolve().parent / "assets"
    directory.mkdir(exist_ok=True)
    size = 1024
    pad = 46
    radius = 210

    # Supersampled rounded-square alpha mask
    mask_2x = Image.new("L", (size * 2, size * 2), 0)
    ImageDraw.Draw(mask_2x).rounded_rectangle(
        (pad * 2, pad * 2, (size - pad) * 2 - 1, (size - pad) * 2 - 1),
        radius=radius * 2,
        fill=255,
    )
    mask = mask_2x.resize((size, size), Image.Resampling.LANCZOS)

    base = diagonal_gradient(size)
    base.putalpha(mask)

    # Subtle inner rim highlight
    rim = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    ImageDraw.Draw(rim).rounded_rectangle(
        (pad + 5, pad + 5, size - pad - 6, size - pad - 6),
        radius=radius - 5,
        outline=(255, 255, 255, 42),
        width=10,
    )
    base = Image.alpha_composite(base, rim)

    # Soft shadow clipped to rounded square
    shadow = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    shadow_color = (26, 18, 84, 90)
    draw_mark(shadow, (shadow_color, shadow_color), width=96, y_offset=14)
    shadow = shadow.filter(ImageFilter.GaussianBlur(14))
    shadow_alpha = Image.composite(shadow.getchannel("A"), Image.new("L", (size, size), 0), mask)
    shadow.putalpha(shadow_alpha)
    base = Image.alpha_composite(base, shadow)

    # Crisp foreground icon glyph
    glyph = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw_mark(glyph, ("#FFFFFF", "#E2DDFF"), width=96, y_offset=0)
    base = Image.alpha_composite(base, glyph)

    png_512 = base.resize((512, 512), Image.Resampling.LANCZOS)
    png_512.save(directory / "skachay.png")

    ico_sizes = [256, 128, 64, 48, 40, 32, 24, 20, 16]
    frames = []
    for n in ico_sizes:
        frame = base.resize((n, n), Image.Resampling.LANCZOS)
        if n <= 48:
            frame = frame.filter(ImageFilter.UnsharpMask(radius=0.8, percent=90, threshold=2))
        frames.append(frame)

    frames[0].save(
        directory / "skachay.ico",
        format="ICO",
        sizes=[(n, n) for n in ico_sizes],
        append_images=frames[1:],
    )


if __name__ == "__main__":
    main()
