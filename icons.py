"""Crisp supersampled linear vector icons rendered with Pillow."""

from PIL import Image, ImageDraw, ImageTk


def _rgba(hex_color, alpha=255):
    value = hex_color.lstrip("#")
    return (int(value[0:2], 16), int(value[2:4], 16), int(value[4:6], 16), alpha)


def _line(draw, points, color, width):
    draw.line(points, fill=color, width=width, joint="curve")
    r = width / 2.0
    for px, py in (points[0], points[-1]):
        draw.ellipse((px - r, py - r, px + r, py + r), fill=color)


def _draw_download(d, pt, sw, c):
    _line(d, [pt(12, 3), pt(12, 15)], c, sw)
    _line(d, [pt(7, 10), pt(12, 15), pt(17, 10)], c, sw)
    _line(d, [pt(4, 17), pt(4, 20), pt(20, 20), pt(20, 17)], c, sw)


def _draw_clock(d, pt, sw, c):
    p1, p2 = pt(3, 3), pt(21, 21)
    d.ellipse((p1[0], p1[1], p2[0], p2[1]), outline=c, width=sw)
    _line(d, [pt(12, 7), pt(12, 12), pt(15.5, 14)], c, sw)


def _draw_sliders(d, pt, sw, c):
    for y, kx in ((6, 9), (12, 16), (18, 10)):
        _line(d, [pt(4, y), pt(20, y)], c, sw)
        p1, p2 = pt(kx - 2.2, y - 2.2), pt(kx + 2.2, y + 2.2)
        d.ellipse((p1[0], p1[1], p2[0], p2[1]), fill=c)


def _draw_activity(d, pt, sw, c):
    _line(d, [pt(3, 12), pt(7, 12), pt(10, 4.5), pt(14, 19.5), pt(17, 12), pt(21, 12)], c, sw)


def _draw_folder(d, pt, sw, c):
    _line(d, [pt(3, 6), pt(3, 19), pt(21, 19), pt(21, 8), pt(11.5, 8), pt(9.5, 5.5), pt(3, 5.5)], c, sw)


def _draw_folder_open(d, pt, sw, c):
    _line(d, [pt(3, 18), pt(3, 6), pt(9.5, 6), pt(11.5, 8.5), pt(20, 8.5), pt(20, 11)], c, sw)
    _line(d, [pt(3, 18.5), pt(6, 11.5), pt(21.5, 11.5), pt(19, 18.5), pt(3, 18.5)], c, sw)


def _draw_link(d, pt, sw, c):
    _line(d, [pt(10, 13.5), pt(6.5, 17), pt(4.5, 15), pt(8, 11.5)], c, sw)
    _line(d, [pt(14, 10.5), pt(17.5, 7), pt(19.5, 9), pt(16, 12.5)], c, sw)
    _line(d, [pt(9, 15), pt(15, 9)], c, sw)


def _draw_clipboard(d, pt, sw, c):
    p1, p2 = pt(8.5, 3), pt(15.5, 6.2)
    d.rounded_rectangle((p1[0], p1[1], p2[0], p2[1]), radius=max(2, sw), outline=c, width=sw)
    _line(d, [pt(8.5, 4.8), pt(5.5, 4.8), pt(5.5, 20.5), pt(18.5, 20.5), pt(18.5, 4.8), pt(15.5, 4.8)], c, sw)


def _draw_x(d, pt, sw, c):
    _line(d, [pt(6, 6), pt(18, 18)], c, sw)
    _line(d, [pt(18, 6), pt(6, 18)], c, sw)


def _draw_arrow_right(d, pt, sw, c):
    _line(d, [pt(4.5, 12), pt(19.5, 12)], c, sw)
    _line(d, [pt(13.5, 6), pt(19.5, 12), pt(13.5, 18)], c, sw)


def _draw_search(d, pt, sw, c):
    p1, p2 = pt(4, 4), pt(16.5, 16.5)
    d.ellipse((p1[0], p1[1], p2[0], p2[1]), outline=c, width=sw)
    _line(d, [pt(15, 15), pt(20, 20)], c, sw)


def _draw_pause(d, pt, sw, c):
    _line(d, [pt(8, 5.5), pt(8, 18.5)], c, max(sw + 1, round(sw * 1.35)))
    _line(d, [pt(16, 5.5), pt(16, 18.5)], c, max(sw + 1, round(sw * 1.35)))


def _draw_play(d, pt, sw, c):
    _line(d, [pt(7, 5), pt(19, 12), pt(7, 19), pt(7, 5)], c, sw)


def _draw_stop(d, pt, sw, c):
    p1, p2 = pt(6, 6), pt(18, 18)
    d.rounded_rectangle((p1[0], p1[1], p2[0], p2[1]), radius=max(2, sw), outline=c, width=sw)


def _draw_refresh(d, pt, sw, c):
    p1, p2 = pt(4.5, 4.5), pt(19.5, 19.5)
    d.arc((p1[0], p1[1], p2[0], p2[1]), start=40, end=315, fill=c, width=sw)
    _line(d, [pt(16.5, 4.5), pt(19.8, 7.8), pt(15.5, 9.2)], c, sw)


def _draw_trash(d, pt, sw, c):
    _line(d, [pt(4.5, 6.5), pt(19.5, 6.5)], c, sw)
    _line(d, [pt(9, 6.5), pt(9, 4), pt(15, 4), pt(15, 6.5)], c, sw)
    _line(d, [pt(6.5, 6.5), pt(7.5, 20), pt(16.5, 20), pt(17.5, 6.5)], c, sw)
    _line(d, [pt(10, 10), pt(10, 16.5)], c, sw)
    _line(d, [pt(14, 10), pt(14, 16.5)], c, sw)


def _draw_copy(d, pt, sw, c):
    p1, p2 = pt(8.5, 8.5), pt(19.5, 19.5)
    d.rounded_rectangle((p1[0], p1[1], p2[0], p2[1]), radius=max(2, sw), outline=c, width=sw)
    _line(d, [pt(15.5, 8.5), pt(15.5, 4.5), pt(4.5, 4.5), pt(4.5, 15.5), pt(8.5, 15.5)], c, sw)


def _draw_check(d, pt, sw, c):
    _line(d, [pt(4.5, 12.5), pt(9.5, 17.5), pt(19.5, 6.5)], c, sw)


def _draw_alert_triangle(d, pt, sw, c):
    _line(d, [pt(12, 3.8), pt(20.5, 19.5), pt(3.5, 19.5), pt(12, 3.8)], c, sw)
    _line(d, [pt(12, 9.5), pt(12, 14)], c, sw)
    p = pt(12, 16.8)
    r = max(1.5, sw * 0.65)
    d.ellipse((p[0] - r, p[1] - r, p[0] + r, p[1] + r), fill=c)


def _draw_info(d, pt, sw, c):
    p1, p2 = pt(3.5, 3.5), pt(20.5, 20.5)
    d.ellipse((p1[0], p1[1], p2[0], p2[1]), outline=c, width=sw)
    _line(d, [pt(12, 11), pt(12, 16.5)], c, sw)
    p = pt(12, 7.8)
    r = max(1.5, sw * 0.65)
    d.ellipse((p[0] - r, p[1] - r, p[0] + r, p[1] + r), fill=c)


def _draw_chevron_down(d, pt, sw, c):
    _line(d, [pt(6, 9), pt(12, 15), pt(18, 9)], c, sw)


def _draw_chevron_up(d, pt, sw, c):
    _line(d, [pt(6, 15), pt(12, 9), pt(18, 15)], c, sw)


def _draw_chevron_right(d, pt, sw, c):
    _line(d, [pt(9, 6), pt(15, 12), pt(9, 18)], c, sw)


def _draw_film(d, pt, sw, c):
    p1, p2 = pt(3.5, 4.5), pt(20.5, 19.5)
    d.rounded_rectangle((p1[0], p1[1], p2[0], p2[1]), radius=max(2, sw), outline=c, width=sw)
    _line(d, [pt(7.5, 4.5), pt(7.5, 19.5)], c, sw)
    _line(d, [pt(16.5, 4.5), pt(16.5, 19.5)], c, sw)
    _line(d, [pt(3.5, 12), pt(20.5, 12)], c, sw)


def _draw_music(d, pt, sw, c):
    _line(d, [pt(9, 17), pt(9, 5.5), pt(19, 4), pt(19, 15.5)], c, sw)
    for cx, cy in ((7, 17.5), (17, 16)):
        p1, p2 = pt(cx - 2.3, cy - 2), pt(cx + 2.3, cy + 2)
        d.ellipse((p1[0], p1[1], p2[0], p2[1]), outline=c, width=sw)


def _draw_volume_x(d, pt, sw, c):
    _line(d, [pt(3.5, 9.5), pt(7.5, 9.5), pt(12.5, 5.5), pt(12.5, 18.5), pt(7.5, 14.5), pt(3.5, 14.5), pt(3.5, 9.5)], c, sw)
    _line(d, [pt(16, 9), pt(21, 15)], c, sw)
    _line(d, [pt(21, 9), pt(16, 15)], c, sw)


def _draw_zap(d, pt, sw, c):
    _line(d, [pt(13.5, 3), pt(5, 13.5), pt(11.5, 13.5), pt(10.5, 21), pt(19, 10.5), pt(12.5, 10.5), pt(13.5, 3)], c, sw)


def _draw_star(d, pt, sw, c):
    pts = [
        pt(12, 3.2), pt(14.7, 8.8), pt(20.8, 9.6), pt(16.3, 13.8),
        pt(17.4, 20), pt(12, 17), pt(6.6, 20), pt(7.7, 13.8),
        pt(3.2, 9.6), pt(9.3, 8.8), pt(12, 3.2),
    ]
    _line(d, pts, c, sw)


def _draw_feather(d, pt, sw, c):
    _line(d, [pt(19.5, 4.5), pt(4.5, 19.5)], c, sw)
    _line(d, [pt(19.5, 4.5), pt(12, 5.5), pt(7, 10.5), pt(7, 17), pt(13.5, 17), pt(18.5, 12), pt(19.5, 4.5)], c, sw)


def _draw_smartphone(d, pt, sw, c):
    p1, p2 = pt(6.5, 3), pt(17.5, 21)
    d.rounded_rectangle((p1[0], p1[1], p2[0], p2[1]), radius=max(2, sw), outline=c, width=sw)
    _line(d, [pt(10.5, 18), pt(13.5, 18)], c, sw)


def _draw_subtitles(d, pt, sw, c):
    p1, p2 = pt(3, 5), pt(21, 19)
    d.rounded_rectangle((p1[0], p1[1], p2[0], p2[1]), radius=max(2, sw), outline=c, width=sw)
    _line(d, [pt(6.5, 12.5), pt(11, 12.5)], c, sw)
    _line(d, [pt(14, 12.5), pt(17.5, 12.5)], c, sw)
    _line(d, [pt(6.5, 15.5), pt(10, 15.5)], c, sw)
    _line(d, [pt(13, 15.5), pt(17.5, 15.5)], c, sw)


def _draw_image(d, pt, sw, c):
    p1, p2 = pt(3.5, 4.5), pt(20.5, 19.5)
    d.rounded_rectangle((p1[0], p1[1], p2[0], p2[1]), radius=max(2, sw), outline=c, width=sw)
    c1, c2 = pt(7.5, 8), pt(10, 10.5)
    d.ellipse((c1[0], c1[1], c2[0], c2[1]), fill=c)
    _line(d, [pt(4.5, 17.5), pt(10, 12.5), pt(14, 16), pt(16.5, 13.5), pt(20, 17.5)], c, sw)


def _draw_save(d, pt, sw, c):
    _line(d, [pt(4, 4), pt(17, 4), pt(20, 7), pt(20, 20), pt(4, 20), pt(4, 4)], c, sw)
    _line(d, [pt(8, 4), pt(8, 9), pt(15, 9), pt(15, 4)], c, sw)
    _line(d, [pt(7.5, 20), pt(7.5, 14), pt(16.5, 14), pt(16.5, 20)], c, sw)


def _draw_youtube(d, pt, sw, c):
    p1, p2 = pt(2.5, 5.5), pt(21.5, 18.5)
    d.rounded_rectangle((p1[0], p1[1], p2[0], p2[1]), radius=max(3, round(sw * 1.7)), outline=c, width=sw)
    _line(d, [pt(10, 9.2), pt(15.5, 12), pt(10, 14.8), pt(10, 9.2)], c, sw)


def _draw_tiktok(d, pt, sw, c):
    _line(d, [pt(13.5, 4), pt(13.5, 16)], c, sw)
    d.arc((pt(6.5, 12)[0], pt(6.5, 12)[1], pt(13.5, 19)[0], pt(13.5, 19)[1]), start=0, end=270, fill=c, width=sw)
    _line(d, [pt(13.5, 4.5), pt(15.5, 7.5), pt(19, 8.5)], c, sw)


def _draw_instagram(d, pt, sw, c):
    p1, p2 = pt(3.5, 3.5), pt(20.5, 20.5)
    d.rounded_rectangle((p1[0], p1[1], p2[0], p2[1]), radius=max(3, round(sw * 2.0)), outline=c, width=sw)
    m1, m2 = pt(8.5, 8.5), pt(15.5, 15.5)
    d.ellipse((m1[0], m1[1], m2[0], m2[1]), outline=c, width=sw)
    dot = pt(16.8, 7.2)
    r = max(1.3, sw * 0.6)
    d.ellipse((dot[0] - r, dot[1] - r, dot[0] + r, dot[1] + r), fill=c)


def _draw_globe(d, pt, sw, c):
    p1, p2 = pt(3.5, 3.5), pt(20.5, 20.5)
    d.ellipse((p1[0], p1[1], p2[0], p2[1]), outline=c, width=sw)
    m1, m2 = pt(8.5, 3.5), pt(15.5, 20.5)
    d.ellipse((m1[0], m1[1], m2[0], m2[1]), outline=c, width=sw)
    _line(d, [pt(4, 12), pt(20, 12)], c, sw)


DRAWERS = {
    "download": _draw_download,
    "clock": _draw_clock,
    "sliders": _draw_sliders,
    "activity": _draw_activity,
    "folder": _draw_folder,
    "folder_open": _draw_folder_open,
    "link": _draw_link,
    "clipboard": _draw_clipboard,
    "x": _draw_x,
    "arrow_right": _draw_arrow_right,
    "search": _draw_search,
    "pause": _draw_pause,
    "play": _draw_play,
    "stop": _draw_stop,
    "refresh": _draw_refresh,
    "trash": _draw_trash,
    "copy": _draw_copy,
    "check": _draw_check,
    "alert_triangle": _draw_alert_triangle,
    "info": _draw_info,
    "chevron_down": _draw_chevron_down,
    "chevron_up": _draw_chevron_up,
    "chevron_right": _draw_chevron_right,
    "film": _draw_film,
    "music": _draw_music,
    "volume_x": _draw_volume_x,
    "zap": _draw_zap,
    "star": _draw_star,
    "feather": _draw_feather,
    "smartphone": _draw_smartphone,
    "subtitles": _draw_subtitles,
    "image": _draw_image,
    "save": _draw_save,
    "youtube": _draw_youtube,
    "tiktok": _draw_tiktok,
    "instagram": _draw_instagram,
    "globe": _draw_globe,
}


class IconBank:
    """Supersampled, cached linear icon renderer."""

    def __init__(self, root, dpi=1.0):
        self.root = root
        self.dpi = max(1.0, float(dpi))
        self._photos = {}
        self._images = {}

    def get(self, name, size=16, color="#FFFFFF"):
        px = max(12, round(size * self.dpi))
        key = (name, px, color)
        if key in self._photos:
            return self._photos[key]
        scale = 4
        canvas_px = px * scale
        img = Image.new("RGBA", (canvas_px, canvas_px), (0, 0, 0, 0))
        draw = ImageDraw.Draw(img)
        k = canvas_px / 24.0
        stroke = max(3, round(1.85 * k))

        def pt(x, y):
            return (x * k, y * k)

        drawer = DRAWERS.get(name, _draw_globe)
        drawer(draw, pt, stroke, _rgba(color))
        final = img.resize((px, px), Image.Resampling.LANCZOS)
        photo = ImageTk.PhotoImage(final, master=self.root)
        self._images[key] = final
        self._photos[key] = photo
        return photo
