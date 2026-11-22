"""Design tokens, typography scale, and Windows 11 titlebar helpers for Скачай."""

import ctypes
from ctypes import wintypes as wt
import os
from tkinter import font as tkfont


DARK = {
    "bg": "#0C0E1A",
    "side": "#101324",
    "card": "#15192E",
    "raised": "#1C213C",
    "hover": "#23294A",
    "pressed": "#2B325A",
    "input": "#111427",
    "shadow": "#070812",
    "border": "#262C4D",
    "border_strong": "#38406E",
    "line": "#262C4D",
    "accent_start": "#7C6CFF",
    "accent": "#6356F0",
    "accent_end": "#4F46E5",
    "accent_hover_start": "#8B7DFF",
    "accent_hover_end": "#5D54F0",
    "accent_pressed_start": "#6B5CEB",
    "accent_pressed_end": "#4338CA",
    "accent_soft": "#1F1E42",
    "accent_ring": "#8B7DFF",
    "on_accent": "#FFFFFF",
    "primary": "#7C6CFF",
    "on_primary": "#FFFFFF",
    "selected": "#1F1E42",
    "selected_text": "#E8E5FF",
    "text": "#F3F4FA",
    "text_secondary": "#A5ACC9",
    "muted": "#7A82A3",
    "disabled_bg": "#141729",
    "disabled_text": "#565E7D",
    "success": "#4ADE80",
    "success_bg": "#122B24",
    "success_border": "#1F4D3D",
    "green": "#4ADE80",
    "warning": "#FBBF24",
    "warning_bg": "#2C2415",
    "warning_border": "#4F3E1D",
    "error": "#FB7185",
    "error_bg": "#2E1621",
    "error_border": "#542336",
    "info": "#818CF8",
    "info_bg": "#1A1D3D",
    "info_border": "#313770",
    "yt_fg": "#FCA5A5",
    "yt_bg": "#2E161D",
    "tt_fg": "#67E8F9",
    "tt_bg": "#122731",
    "ig_fg": "#F0ABFC",
    "ig_bg": "#2A1731",
    "skeleton_a": "#1B203A",
    "skeleton_b": "#252B4D",
}

LIGHT = {
    "bg": "#F5F6FC",
    "side": "#ECEEF9",
    "card": "#FFFFFF",
    "raised": "#F2F3FB",
    "hover": "#E6E8F7",
    "pressed": "#D9DDF3",
    "input": "#FAFBFD",
    "shadow": "#D5D9EE",
    "border": "#D8DCF0",
    "border_strong": "#B8BFE0",
    "line": "#D8DCF0",
    "accent_start": "#7C6CFF",
    "accent": "#5B4EE6",
    "accent_end": "#4F46E5",
    "accent_hover_start": "#8B7DFF",
    "accent_hover_end": "#5D54F0",
    "accent_pressed_start": "#6B5CEB",
    "accent_pressed_end": "#4338CA",
    "accent_soft": "#EAE8FF",
    "accent_ring": "#6356F0",
    "on_accent": "#FFFFFF",
    "primary": "#5B4EE6",
    "on_primary": "#FFFFFF",
    "selected": "#EAE8FF",
    "selected_text": "#2D2473",
    "text": "#16192C",
    "text_secondary": "#4E5573",
    "muted": "#6B7394",
    "disabled_bg": "#ECEEF7",
    "disabled_text": "#9BA2BF",
    "success": "#15803D",
    "success_bg": "#E6F6EC",
    "success_border": "#B6E5C8",
    "green": "#15803D",
    "warning": "#B45309",
    "warning_bg": "#FEF3DF",
    "warning_border": "#F7D99C",
    "error": "#BE123C",
    "error_bg": "#FDE8EE",
    "error_border": "#F9BDCB",
    "info": "#4338CA",
    "info_bg": "#E9E8FF",
    "info_border": "#C7C4FB",
    "yt_fg": "#B91C1C",
    "yt_bg": "#FEE8E8",
    "tt_fg": "#0E7490",
    "tt_bg": "#E3F7FB",
    "ig_fg": "#A21CAF",
    "ig_bg": "#FAE8FF",
    "skeleton_a": "#E5E8F5",
    "skeleton_b": "#EFF1FA",
}

SPACE = {"xs": 4, "sm": 8, "md": 16, "lg": 24, "xl": 32}
RADIUS = {"card": 12, "control": 10, "chip": 999, "progress": 6}
ANIM_MS = 140


class FontScale:
    """Typography resolver mapping semantic roles to Segoe UI Variable or Segoe UI."""

    def __init__(self, root, large=False):
        available = set(tkfont.families(root))
        self.display = "Segoe UI Variable Display" if "Segoe UI Variable Display" in available else "Segoe UI"
        self.text = "Segoe UI Variable Text" if "Segoe UI Variable Text" in available else "Segoe UI"
        self.small = "Segoe UI Variable Small" if "Segoe UI Variable Small" in available else "Segoe UI"
        self.large = bool(large)

    def role(self, name):
        bump = int(self.large)
        specs = {
            "page": (self.display, 21 + bump, "bold"),
            "title": (self.display, 21 + bump, "bold"),
            "section": (self.display, 14 + bump, "bold"),
            "card_title": (self.text, 11 + bump, "bold"),
            "body": (self.text, 10 + bump, "normal"),
            "body_bold": (self.text, 10 + bump, "bold"),
            "secondary": (self.text, 9 + bump, "normal"),
            "secondary_bold": (self.text, 9 + bump, "bold"),
            "micro": (self.small, 8 + bump, "normal"),
            "micro_bold": (self.small, 8 + bump, "bold"),
        }
        return specs.get(name, (self.text, 10 + bump, "normal"))

    def from_size(self, size, bold=False):
        family = self.display if size >= 14 else (self.small if size <= 8 else self.text)
        return (family, size + int(self.large), "bold" if bold else "normal")


def hex_to_colorref(hex_color):
    value = hex_color.lstrip("#")
    r, g, b = int(value[0:2], 16), int(value[2:4], 16), int(value[4:6], 16)
    return (b << 16) | (g << 8) | r


def apply_titlebar_theme(window, palette, is_dark=True):
    """Apply Windows 11 dark/light immersive titlebar, caption, and border colors."""
    if os.name != "nt":
        return
    try:
        user32 = ctypes.windll.user32
        dwm = ctypes.windll.dwmapi
        user32.GetParent.argtypes = [wt.HWND]
        user32.GetParent.restype = wt.HWND
        dwm.DwmSetWindowAttribute.argtypes = [wt.HWND, wt.DWORD, ctypes.c_void_p, wt.DWORD]
        dwm.DwmSetWindowAttribute.restype = ctypes.c_long
    except (AttributeError, OSError):
        return

    def _apply():
        if not window.winfo_exists():
            return
        hwnd = user32.GetParent(window.winfo_id()) or window.winfo_id()
        if not hwnd:
            return
        attrs = (
            (20, 1 if is_dark else 0),
            (35, hex_to_colorref(palette["side"])),
            (36, hex_to_colorref(palette["text"])),
            (34, hex_to_colorref(palette["border"])),
        )
        for attr, val in attrs:
            try:
                cval = ctypes.c_int(val)
                dwm.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(cval), ctypes.sizeof(cval))
            except OSError:
                pass

    window.update_idletasks()
    _apply()
    window.after(30, _apply)
