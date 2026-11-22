"""Modern custom Tkinter + Pillow widgets for Скачай (Windows 11)."""

import ctypes
from ctypes import wintypes as wt
import os
import tkinter as tk
from tkinter import font as tkfont
from tkinter import ttk
from PIL import Image, ImageDraw, ImageTk

from icons import IconBank
from theme import ANIM_MS, DARK, LIGHT, RADIUS, SPACE, FontScale, apply_titlebar_theme


def _rgb(hex_color):
    value = hex_color.lstrip("#")
    return (int(value[0:2], 16), int(value[2:4], 16), int(value[4:6], 16))


def _mix(hex_a, hex_b, t):
    a, b = _rgb(hex_a), _rgb(hex_b)
    return tuple(round(a[i] + (b[i] - a[i]) * t) for i in range(3))


def surface_bg(widget, fallback="#15192E"):
    if hasattr(widget, "_surface_bg"):
        return widget._surface_bg
    try:
        return widget.cget("bg")
    except tk.TclError:
        return fallback


def render_pill_image(width, height, radius, parent_bg, *, fill=None, grad=None,
                      border=None, border_width=1, ring=None, shadow=None):
    """Render a fast 2x-supersampled RGB rounded rectangle (with optional gradient/border/shadow)."""
    w, h = max(8, int(width)), max(8, int(height))
    s = 2
    cw, ch = w * s, h * s
    sh = (1 * s) if shadow else 0
    rad = min(radius * s, (cw - 2) // 2, (ch - sh - 2) // 2)
    base = Image.new("RGB", (cw, ch), _rgb(parent_bg))
    draw = ImageDraw.Draw(base)
    body_bot = ch - sh - 1

    if shadow:
        draw.rounded_rectangle((0, sh, cw - 1, ch - 1), radius=rad, fill=_rgb(shadow))

    if grad:
        a, b = _rgb(grad[0]), _rgb(grad[1])
        gimg = Image.frombytes("RGB", (2, 1), bytes(a + b)).resize((cw, ch), Image.Resampling.BILINEAR)
        mask = Image.new("L", (cw, ch), 0)
        ImageDraw.Draw(mask).rounded_rectangle((0, 0, cw - 1, body_bot), radius=rad, fill=255)
        base.paste(gimg, (0, 0), mask)
    else:
        draw.rounded_rectangle((0, 0, cw - 1, body_bot), radius=rad, fill=_rgb(fill or parent_bg))

    if border:
        draw.rounded_rectangle(
            (0, 0, cw - 1, body_bot), radius=rad,
            outline=_rgb(border), width=max(2, border_width * s),
        )

    if ring:
        draw.rounded_rectangle(
            (0, 0, cw - 1, body_bot), radius=rad,
            outline=_rgb(ring), width=max(3, 2 * s),
        )

    return base.resize((w, h), Image.Resampling.LANCZOS)


def rounded_thumbnail(pil_image, size, radius=8):
    """Apply smooth rounded corners to an already-fitted PIL RGB/RGBA image."""
    w, h = size
    rgba = pil_image.convert("RGBA")
    if rgba.size != (w, h):
        rgba = rgba.resize((w, h), Image.Resampling.LANCZOS)
    mask = Image.new("L", (w * 2, h * 2), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, w * 2 - 1, h * 2 - 1), radius=radius * 2, fill=255)
    rgba.putalpha(mask.resize((w, h), Image.Resampling.LANCZOS))
    return rgba


class Tooltip:
    """Floating themed pill tooltip with clean delay and auto-cleanup."""

    def __init__(self, widget, text, design):
        self.widget = widget
        self.text = text
        self.design = design
        self._after_id = None
        self._pop = None
        widget.bind("<Enter>", self._enter, add="+")
        widget.bind("<Leave>", self._leave, add="+")
        widget.bind("<ButtonPress>", self._leave, add="+")
        widget.bind("<Destroy>", self._destroy, add="+")

    def set_text(self, text):
        self.text = text
        if not text:
            self._hide()

    def _enter(self, _e=None):
        self._cancel()
        if self.text:
            self._after_id = self.widget.after(360, self._show)

    def _leave(self, _e=None):
        self._cancel()
        self._hide()

    def _destroy(self, _e=None):
        self._cancel()
        self._hide()

    def _cancel(self):
        if self._after_id:
            try:
                self.widget.after_cancel(self._after_id)
            except tk.TclError:
                pass
            self._after_id = None

    def _show(self):
        self._after_id = None
        if not self.text or not self.widget.winfo_exists():
            return
        try:
            x = self.widget.winfo_rootx() + self.widget.winfo_width() // 2
            y = self.widget.winfo_rooty() + self.widget.winfo_height() + self.design.s(6)
        except tk.TclError:
            return
        d = self.design
        c = d.c
        pop = self._pop = tk.Toplevel(self.widget)
        pop.overrideredirect(True)
        pop.attributes("-topmost", True)
        pop.configure(bg=c["border_strong"])
        inner = tk.Frame(pop, bg=c["raised"], padx=d.s(10), pady=d.s(5), bd=0)
        inner.pack(padx=1, pady=1)
        tk.Label(
            inner, text=self.text, bg=c["raised"], fg=c["text"],
            font=d.font_role("micro"), wraplength=d.s(260), justify="left",
        ).pack()
        pop.update_idletasks()
        pw, ph = pop.winfo_reqwidth(), pop.winfo_reqheight()
        sw, sh = pop.winfo_screenwidth(), pop.winfo_screenheight()
        px = max(d.s(8), min(x - pw // 2, sw - pw - d.s(8)))
        py = y if y + ph < sh - d.s(8) else max(d.s(8), self.widget.winfo_rooty() - ph - d.s(6))
        pop.geometry(f"+{px}+{py}")

    def _hide(self):
        if self._pop:
            try:
                self._pop.destroy()
            except tk.TclError:
                pass
            self._pop = None


def attach_tooltip(widget, text, design):
    if hasattr(widget, "_tooltip") and widget._tooltip:
        widget._tooltip.set_text(text)
        return widget._tooltip
    tip = Tooltip(widget, text, design)
    widget._tooltip = tip
    return tip


class ModernButton(tk.Canvas):
    """Rounded, gradient/stateful vector button with icon and keyboard focus support."""

    def __init__(self, parent, design, text="", command=None, kind="secondary",
                 icon=None, icon_size=16, anchor="center", state=tk.NORMAL,
                 tooltip=None, active=False, width=None, height=None, radius=None):
        pbg = surface_bg(parent, design.c["bg"])
        cursor = "" if state == tk.DISABLED else "hand2"
        super().__init__(parent, bg=pbg, bd=0, highlightthickness=0, cursor=cursor, takefocus=1)
        self.design = design
        self._parent_bg = pbg
        self._text = text
        self._command = command
        self._kind = kind
        self._icon = icon
        self._icon_size = icon_size
        self._anchor = anchor
        self._state = state
        self._active = active
        self._radius = radius if radius is not None else RADIUS["control"]
        self._hover = False
        self._pressed = False
        self._focused = False
        self._explicit_w = width
        self._explicit_h = height
        self._bg_cache = {}
        self._cur_photo = None
        self._bw = 1
        self._bh = 1
        self._drawn = False

        self._measure_and_resize()
        self.bind("<Configure>", self._on_configure)
        self.bind("<Enter>", self._on_enter)
        self.bind("<Leave>", self._on_leave)
        self.bind("<ButtonPress-1>", self._on_press)
        self.bind("<ButtonRelease-1>", self._on_release)
        self.bind("<FocusIn>", self._on_focus_in)
        self.bind("<FocusOut>", self._on_focus_out)
        self.bind("<KeyPress-Return>", self._on_key)
        self.bind("<KeyPress-space>", self._on_key)
        if tooltip:
            attach_tooltip(self, tooltip, design)
        self._draw()

    def _font_role(self):
        if self._kind in {"primary", "selected"} or (self._kind == "nav" and self._active):
            return "body_bold"
        return "body"

    def _measure_and_resize(self):
        d = self.design
        role = self._font_role()
        tw = d.measure(role, self._text) if self._text else 0
        th = d.linespace(role)
        icon_px = d.s(self._icon_size) if self._icon else 0
        gap = d.s(8) if (self._icon and self._text) else 0
        if self._kind == "icon":
            req_w = self._explicit_w or d.s(34)
            req_h = self._explicit_h or d.s(34)
        elif self._kind == "nav":
            req_w = self._explicit_w or (d.s(28) + icon_px + gap + tw + d.s(14))
            req_h = self._explicit_h or max(d.s(40), th + d.s(16))
        else:
            req_w = self._explicit_w or (d.s(32) + icon_px + gap + tw)
            req_h = self._explicit_h or max(d.s(38), th + d.s(18))
        self._bw, self._bh = req_w, req_h
        super().configure(width=req_w, height=req_h)

    def configure(self, cnf=None, **kw):
        redraw = False
        recalc = False
        if cnf:
            kw.update(cnf)
        if "text" in kw:
            val = kw.pop("text")
            if val != self._text:
                self._text = val
                recalc = redraw = True
        if "state" in kw:
            val = kw.pop("state")
            if val != self._state:
                self._state = val
                super().configure(cursor="" if val == tk.DISABLED else "hand2")
                redraw = True
        if "kind" in kw:
            val = kw.pop("kind")
            if val != self._kind:
                self._kind = val
                recalc = redraw = True
        if "active" in kw:
            val = kw.pop("active")
            if val != self._active:
                self._active = val
                redraw = True
        if "icon" in kw:
            val = kw.pop("icon")
            if val != self._icon:
                self._icon = val
                recalc = redraw = True
        if "command" in kw:
            self._command = kw.pop("command")
        if kw:
            super().configure(**kw)
        if recalc:
            self._measure_and_resize()
        if redraw:
            self._draw()

    config = configure

    def cget(self, key):
        if key == "text":
            return self._text
        if key == "state":
            return self._state
        return super().cget(key)

    def _on_configure(self, event):
        if event.width > 4 and event.height > 4:
            if self._drawn and event.width == self._bw and event.height == self._bh:
                return
            self._bw, self._bh = event.width, event.height
            self._draw()

    def _on_enter(self, _e):
        if self._state != tk.DISABLED:
            self._hover = True
            self._draw()

    def _on_leave(self, _e):
        self._hover = False
        self._pressed = False
        self._draw()

    def _on_press(self, _e):
        if self._state != tk.DISABLED:
            self.focus_set()
            self._pressed = True
            self._draw()

    def _on_release(self, event):
        was_pressed = self._pressed
        self._pressed = False
        self._draw()
        if was_pressed and self._state != tk.DISABLED:
            if 0 <= event.x <= self._bw and 0 <= event.y <= self._bh and self._command:
                self._command()

    def _on_focus_in(self, _e):
        self._focused = True
        self._draw()

    def _on_focus_out(self, _e):
        self._focused = False
        self._pressed = False
        self._draw()

    def _on_key(self, _e):
        if self._state != tk.DISABLED and self._command:
            self._command()
            return "break"
        return None

    def _colors(self):
        c = self.design.c
        disabled = self._state == tk.DISABLED
        if disabled:
            if self._kind in {"ghost", "flat", "nav"}:
                return None, None, None, c["disabled_text"], None
            return c["disabled_bg"], None, c["border"], c["disabled_text"], None

        ring = c["accent_ring"] if self._focused else None
        if self._kind == "primary":
            if self._pressed:
                grad = (c["accent_pressed_start"], c["accent_pressed_end"])
            elif self._hover:
                grad = (c["accent_hover_start"], c["accent_hover_end"])
            else:
                grad = (c["accent_start"], c["accent_end"])
            return None, grad, None, c["on_accent"], ring
        if self._kind == "selected":
            bg = c["pressed"] if self._pressed else c["accent_soft"]
            return bg, None, c["accent"], c["selected_text"], ring
        if self._kind == "nav":
            if self._active:
                return c["accent_soft"], None, c["border_strong"], c["selected_text"], ring
            if self._pressed:
                return c["pressed"], None, None, c["text"], ring
            if self._hover:
                return c["hover"], None, None, c["text"], ring
            return None, None, None, c["text_secondary"], ring
        if self._kind == "danger":
            if self._pressed:
                return c["error_bg"], None, c["error"], c["error"], ring
            if self._hover:
                return c["error_bg"], None, c["error_border"], c["error"], ring
            return c["raised"], None, c["border"], c["error"], ring
        if self._kind in {"ghost", "flat", "icon"}:
            if self._pressed:
                return c["pressed"], None, c["border"], c["text"], ring
            if self._hover:
                return c["hover"], None, c["border"], c["text"], ring
            return None, None, None, c["text_secondary"], ring
        # secondary / quiet
        if self._pressed:
            return c["pressed"], None, c["border_strong"], c["text"], ring
        if self._hover:
            return c["hover"], None, c["border_strong"], c["text"], ring
        return c["raised"], None, c["border"], c["text"], ring

    def _draw(self):
        d = self.design
        w, h = max(4, self._bw), max(4, self._bh)
        self._drawn = True
        self.delete("all")
        fill, grad, border, fg, ring = self._colors()
        if fill or grad or border or ring:
            photo = d.pill_photo(
                w, h, d.s(self._radius), self._parent_bg,
                fill=fill, grad=grad, border=border, ring=ring,
            )
            self._cur_photo = photo
            self.create_image(0, 0, anchor="nw", image=photo)

        if self._kind == "nav" and self._active:
            bar_w = d.s(3)
            bar_pad = d.s(8)
            self.create_rectangle(
                d.s(2), bar_pad, d.s(2) + bar_w, h - bar_pad,
                fill=d.c["accent_start"], outline="",
            )

        role = self._font_role()
        icon_photo = d.icon(self._icon, self._icon_size, fg) if self._icon else None
        icon_w = icon_photo.width() if icon_photo else 0
        text_w = d.measure(role, self._text) if self._text else 0
        gap = d.s(8) if (icon_photo and self._text) else 0
        total_w = icon_w + gap + text_w

        if self._anchor == "w":
            x = d.s(14)
        else:
            x = max(d.s(8), (w - total_w) // 2)
        cy = h // 2
        if icon_photo:
            self._icon_ref = icon_photo
            self.create_image(x, cy, anchor="w", image=icon_photo)
            x += icon_w + gap
        if self._text:
            self.create_text(x, cy, anchor="w", text=self._text, fill=fg, font=d.font_role(role))


class ToggleSwitch(tk.Canvas):
    """Smooth animated pill switch bound to a tk.BooleanVar."""

    def __init__(self, parent, design, variable, command=None):
        pbg = surface_bg(parent, design.c["card"])
        w, h = design.s(44), design.s(24)
        super().__init__(parent, width=w, height=h, bg=pbg, bd=0, highlightthickness=0, cursor="hand2", takefocus=1)
        self.design = design
        self.variable = variable
        self._command = command
        self._pbg = pbg
        self._tw, self._th = w, h
        self._pos = 1.0 if variable.get() else 0.0
        self._hover = False
        self._focused = False
        self._anim_id = None
        self._trace_id = variable.trace_add("write", self._var_changed)
        self._img_cache = {}
        self._draw()

        self.bind("<Enter>", lambda _e: self._set_hover(True))
        self.bind("<Leave>", lambda _e: self._set_hover(False))
        self.bind("<Button-1>", self._toggle)
        self.bind("<FocusIn>", lambda _e: self._set_focus(True))
        self.bind("<FocusOut>", lambda _e: self._set_focus(False))
        self.bind("<KeyPress-space>", self._toggle)
        self.bind("<KeyPress-Return>", self._toggle)
        self.bind("<Destroy>", self._cleanup)

    def _cleanup(self, _e=None):
        if self._anim_id:
            try:
                self.after_cancel(self._anim_id)
            except tk.TclError:
                pass
        try:
            self.variable.trace_remove("write", self._trace_id)
        except tk.TclError:
            pass

    def _set_hover(self, value):
        self._hover = value
        self._draw()

    def _set_focus(self, value):
        self._focused = value
        self._draw()

    def _toggle(self, _e=None):
        self.focus_set()
        self.variable.set(not self.variable.get())
        if self._command:
            self._command()
        return "break"

    def _var_changed(self, *_):
        target = 1.0 if self.variable.get() else 0.0
        self._animate_to(target)

    def _animate_to(self, target):
        if self._anim_id:
            try:
                self.after_cancel(self._anim_id)
            except tk.TclError:
                pass
            self._anim_id = None

        def step():
            diff = target - self._pos
            if abs(diff) <= 0.14:
                self._pos = target
                self._draw()
                self._anim_id = None
                return
            self._pos += diff * 0.35
            self._draw()
            self._anim_id = self.after(16, step)

        step()

    def _draw(self):
        if not self.winfo_exists():
            return
        d = self.design
        c = d.c
        w, h = self._tw, self._th
        on = self._pos >= 0.5
        ring = c["accent_ring"] if self._focused else None
        if on:
            grad = (c["accent_hover_start"], c["accent_hover_end"]) if self._hover else (c["accent_start"], c["accent_end"])
            fill, border = None, None
        else:
            grad = None
            fill = c["hover"] if self._hover else c["input"]
            border = c["border_strong"] if self._hover else c["border"]
        photo = d.pill_photo(w, h, h // 2, self._pbg, fill=fill, grad=grad, border=border, ring=ring)
        self._bg_ref = photo
        self.delete("all")
        self.create_image(0, 0, anchor="nw", image=photo)
        pad = d.s(3)
        knob_d = h - pad * 2
        x = pad + round((w - pad * 2 - knob_d) * self._pos)
        self.create_oval(x, pad, x + knob_d, pad + knob_d, fill="#FFFFFF", outline="")


class SegmentedControl(ttk.Frame):
    """Modern pill-track segmented selector with active gradient highlight."""

    def __init__(self, parent, design, items, selected_key=None, command=None):
        pbg = surface_bg(parent, design.c["bg"])
        style = ttk.Style(design.root)
        key = f"SegTrack_{design.theme_key}_{pbg.lstrip('#')}_{round(design.dpi * 100)}"
        elem = key + ".bg"
        if elem not in design._elements:
            img = render_pill_image(
                design.s(260), design.s(44), design.s(RADIUS["control"]), pbg,
                fill=design.c["input"], border=design.c["border"],
            )
            photo = ImageTk.PhotoImage(img, master=design.root)
            b = design.s(RADIUS["control"] + 2)
            style.element_create(elem, "image", photo, border=b, sticky="nsew")
            style.layout(key + ".TFrame", [(elem, {"sticky": "nsew", "children": [("Label.padding", {"sticky": "nsew"})]})])
            design._elements[elem] = photo
        pad = design.s(3)
        super().__init__(parent, style=key + ".TFrame", padding=(pad, pad, pad, pad))
        self._surface_bg = design.c["input"]
        self.design = design
        self._command = command
        self._selected = selected_key or (items[0][0] if items else "")
        self._buttons = {}
        self._order = []
        for idx, item in enumerate(items):
            item_key, label = item[0], item[1]
            icon = item[2] if len(item) > 2 else None
            btn = ModernButton(
                self, design, text=label,
                command=lambda k=item_key: self._pick(k),
                kind="primary" if item_key == self._selected else "ghost",
                icon=icon, icon_size=15, radius=8,
                height=design.s(34),
            )
            btn.grid(row=0, column=idx, sticky="ew", padx=(0 if idx == 0 else design.s(3), 0))
            self.columnconfigure(idx, weight=1)
            self._buttons[item_key] = btn
            self._order.append(item_key)
        self.bind("<Left>", lambda _e: self._step(-1))
        self.bind("<Right>", lambda _e: self._step(1))

    def _step(self, delta):
        if self._selected in self._order:
            idx = (self._order.index(self._selected) + delta) % len(self._order)
            self._pick(self._order[idx])

    def _pick(self, key):
        if key == self._selected:
            return
        self.set(key, notify=True)

    def set(self, key, notify=False):
        self._selected = key
        for k, btn in self._buttons.items():
            btn.configure(kind="primary" if k == key else "ghost")
        if notify and self._command:
            self._command(key)

    def get(self):
        return self._selected


class Chip(tk.Canvas):
    """Fully rounded selectable/disablable pill chip with optional icon and tooltip."""

    def __init__(self, parent, design, text, command=None, icon=None, selected=False, disabled=False, tooltip=None):
        pbg = surface_bg(parent, design.c["card"])
        cursor = "" if disabled else "hand2"
        super().__init__(parent, bg=pbg, bd=0, highlightthickness=0, cursor=cursor, takefocus=1)
        self.design = design
        self._pbg = pbg
        self._text = text
        self._command = command
        self._icon = icon
        self._selected = selected
        self._disabled = disabled
        self._hover = False
        self._focused = False
        self._cache = {}
        self._measure()
        self.bind("<Enter>", self._enter)
        self.bind("<Leave>", self._leave)
        self.bind("<Button-1>", self._click)
        self.bind("<FocusIn>", lambda _e: self._set_focus(True))
        self.bind("<FocusOut>", lambda _e: self._set_focus(False))
        self.bind("<KeyPress-Return>", self._click)
        self.bind("<KeyPress-space>", self._click)
        if tooltip:
            attach_tooltip(self, tooltip, design)
        self._draw()

    def _measure(self):
        d = self.design
        role = "secondary_bold" if self._selected else "secondary"
        tw = d.measure(role, self._text)
        th = d.linespace(role)
        icon_px = d.s(13) if self._icon else 0
        gap = d.s(6) if self._icon else 0
        self._cw = tw + icon_px + gap + d.s(22)
        self._ch = max(d.s(30), th + d.s(12))
        super().configure(width=self._cw, height=self._ch)

    def set_state(self, *, selected=None, disabled=None, tooltip=None):
        changed = False
        if selected is not None and selected != self._selected:
            self._selected = selected
            changed = True
        if disabled is not None and disabled != self._disabled:
            self._disabled = disabled
            super().configure(cursor="" if disabled else "hand2")
            changed = True
        if tooltip is not None:
            attach_tooltip(self, tooltip or "", self.design)
        if changed:
            self._measure()
            self._draw()

    def _enter(self, _e):
        if not self._disabled:
            self._hover = True
            self._draw()

    def _leave(self, _e):
        self._hover = False
        self._draw()

    def _set_focus(self, val):
        self._focused = val
        self._draw()

    def _click(self, _e=None):
        if not self._disabled and self._command:
            self.focus_set()
            self._command()
            return "break"
        return None

    def _draw(self):
        d = self.design
        c = d.c
        w, h = self._cw, self._ch
        ring = c["accent_ring"] if self._focused else None
        if self._selected:
            grad, fill, border, fg = (c["accent_start"], c["accent_end"]), None, None, c["on_accent"]
        elif self._disabled:
            grad, fill, border, fg = None, c["disabled_bg"], c["border"], c["disabled_text"]
        elif self._hover:
            grad, fill, border, fg = None, c["hover"], c["border_strong"], c["text"]
        else:
            grad, fill, border, fg = None, c["raised"], c["border"], c["text_secondary"]
        photo = d.pill_photo(w, h, h // 2, self._pbg, fill=fill, grad=grad, border=border, ring=ring)
        self._bg_ref = photo
        self.delete("all")
        self.create_image(0, 0, anchor="nw", image=photo)
        x = d.s(11)
        cy = h // 2
        if self._icon:
            ip = d.icon(self._icon, 13, fg)
            self._icon_ref = ip
            self.create_image(x, cy, anchor="w", image=ip)
            x += ip.width() + d.s(6)
        role = "secondary_bold" if self._selected else "secondary"
        self.create_text(x, cy, anchor="w", text=self._text, fill=fg, font=d.font_role(role))


class ModernSelect(tk.Canvas):
    """Themed dropdown replacement for ttk.Combobox with keyboard & popup menu."""

    def __init__(self, parent, design, variable, values=(), width=18, command=None):
        pbg = surface_bg(parent, design.c["card"])
        super().__init__(parent, bg=pbg, bd=0, highlightthickness=0, cursor="hand2", takefocus=1)
        self.design = design
        self._pbg = pbg
        self.variable = variable
        self._values = tuple(values)
        self._command = command
        self._callbacks = []
        self._hover = False
        self._focused = False
        self._menu = None
        self._menu_canvas = None
        self._menu_bar = None
        self._menu_scrollable = False
        self._drawn = False
        char_w = max(8, design.measure("body", "М"))
        self._sw = max(design.s(120), width * char_w)
        self._sh = max(design.s(36), design.linespace("body") + design.s(16))
        super().configure(width=self._sw, height=self._sh)
        self._trace_id = variable.trace_add("write", lambda *_: self._draw())

        self.bind("<Configure>", self._on_configure)
        self.bind("<Enter>", lambda _e: self._set_hover(True))
        self.bind("<Leave>", lambda _e: self._set_hover(False))
        self.bind("<Button-1>", self._open)
        self.bind("<FocusIn>", lambda _e: self._set_focus(True))
        self.bind("<FocusOut>", lambda _e: self._set_focus(False))
        self.bind("<KeyPress-space>", self._open)
        self.bind("<KeyPress-Return>", self._open)
        self.bind("<KeyPress-Down>", self._open)
        self.bind("<Destroy>", self._cleanup)
        self._draw()

    def _cleanup(self, _e=None):
        self._close_menu()
        try:
            self.variable.trace_remove("write", self._trace_id)
        except tk.TclError:
            pass

    def bind(self, sequence=None, func=None, add=None):
        if sequence == "<<ComboboxSelected>>" and func is not None:
            self._callbacks.append(func)
            return None
        return super().bind(sequence, func, add)

    def set_values(self, values):
        self._values = tuple(values)
        self._draw()

    def _on_configure(self, event):
        if event.width > 10 and event.height > 10:
            if self._drawn and event.width == self._sw and event.height == self._sh:
                return
            self._sw, self._sh = event.width, event.height
            self._draw()

    def _set_hover(self, val):
        self._hover = val
        self._draw()

    def _set_focus(self, val):
        self._focused = val
        self._draw()

    def _draw(self):
        if not self.winfo_exists():
            return
        d = self.design
        c = d.c
        w, h = max(10, self._sw), max(10, self._sh)
        self._drawn = True
        border = c["border_strong"] if (self._hover or self._menu) else c["border"]
        ring = c["accent_ring"] if (self._focused or self._menu) else None
        photo = d.pill_photo(w, h, d.s(RADIUS["control"]), self._pbg, fill=c["input"], border=border, ring=ring)
        self._bg_ref = photo
        self.delete("all")
        self.create_image(0, 0, anchor="nw", image=photo)

        chev = d.icon("chevron_down", 14, c["text_secondary"])
        self._chev_ref = chev
        self.create_image(w - d.s(12), h // 2, anchor="e", image=chev)

        avail = max(d.s(30), w - d.s(36))
        val = self.variable.get()
        if d.measure("body", val) > avail:
            while len(val) > 1 and d.measure("body", val + "…") > avail:
                val = val[:-1]
            val = val.rstrip() + "…"
        self.create_text(d.s(12), h // 2, anchor="w", text=val, fill=c["text"], font=d.font_role("body"))

    def _close_menu(self):
        if self._menu:
            try:
                self._menu.destroy()
            except tk.TclError:
                pass
            self._menu = None
            self._menu_canvas = None
            self._menu_bar = None
            self._menu_scrollable = False
            if self.winfo_exists():
                self._draw()

    def _select_value(self, value):
        self._close_menu()
        self.variable.set(value)
        if self._command:
            self._command(value)
        for cb in self._callbacks:
            cb(None)

    def _open(self, _e=None):
        if self._menu and self._menu.winfo_exists():
            self._close_menu()
            return "break"
        if not self._values:
            return "break"
        self.focus_set()
        d = self.design
        c = d.c
        pop = self._menu = tk.Toplevel(self)
        pop.overrideredirect(True)
        pop.attributes("-topmost", True)
        pop.configure(bg=c["border_strong"])
        outer = tk.Frame(pop, bg=c["raised"], bd=0)
        outer.pack(fill="both", expand=True, padx=1, pady=1)

        canvas = self._menu_canvas = tk.Canvas(
            outer, bg=c["raised"], bd=0, highlightthickness=0,
            yscrollincrement=d.s(28),
        )
        bar = self._menu_bar = ThinScrollbar(outer, d, canvas.yview, bg="raised")
        canvas.configure(yscrollcommand=bar.set)
        inner = tk.Frame(canvas, bg=c["raised"], pady=d.s(4), padx=d.s(4))
        win_id = canvas.create_window(0, 0, anchor="nw", window=inner)
        current = self.variable.get()
        scrollable_flag = [False]

        def on_wheel(event):
            if scrollable_flag[0] and canvas.winfo_exists():
                step = -1 if event.delta > 0 else 1
                canvas.yview_scroll(step, "units")
            return "break"

        row_widgets = []
        for value in self._values:
            is_cur = value == current
            row_bg = c["accent_soft"] if is_cur else c["raised"]
            row = tk.Frame(inner, bg=row_bg, padx=d.s(10), pady=d.s(6), cursor="hand2")
            row.pack(fill="x")
            lbl = tk.Label(
                row, text=value, bg=row_bg, fg=c["selected_text"] if is_cur else c["text"],
                font=d.font_role("body_bold" if is_cur else "body"), anchor="w",
            )
            lbl.pack(side="left", fill="x", expand=True)
            targets = [row, lbl]
            if is_cur:
                chk = tk.Label(row, image=d.icon("check", 14, c["accent_start"]), bg=row_bg, cursor="hand2")
                chk.pack(side="right", padx=(d.s(8), 0))
                targets.append(chk)

            def enter(_e, r=row, cur=is_cur):
                bg = c["accent_soft"] if cur else c["hover"]
                r.configure(bg=bg)
                for ch in r.winfo_children():
                    ch.configure(bg=bg)

            def leave(_e, r=row, cur=is_cur):
                bg = c["accent_soft"] if cur else c["raised"]
                r.configure(bg=bg)
                for ch in r.winfo_children():
                    ch.configure(bg=bg)

            for w_target in targets:
                w_target.bind("<Enter>", enter)
                w_target.bind("<Leave>", leave)
                w_target.bind("<Button-1>", lambda _e, v=value: self._select_value(v))
                w_target.bind("<MouseWheel>", on_wheel)
            row_widgets.append(row)

        inner.update_idletasks()
        inner_h = inner.winfo_reqheight()
        inner_w = inner.winfo_reqwidth()
        single_row_h = max(d.s(34), round((inner_h - d.s(8)) / max(1, len(self._values))))
        visible_rows = min(7, len(self._values))
        sh = self.winfo_screenheight()
        sw = self.winfo_screenwidth()
        max_h = min(visible_rows * single_row_h + d.s(8), sh - d.s(96))
        scrollable = self._menu_scrollable = inner_h > max_h + 2
        scrollable_flag[0] = scrollable
        visible_h = max_h if scrollable else inner_h
        bar_w = d.s(14) if scrollable else 0
        pop_w = min(max(self._sw, self.winfo_width(), inner_w + bar_w + d.s(12)), min(d.s(540), sw - d.s(24)))
        canvas_w = max(d.s(60), pop_w - 2 - bar_w)

        canvas.configure(width=canvas_w, height=visible_h, scrollregion=(0, 0, canvas_w, inner_h))
        canvas.itemconfigure(win_id, width=canvas_w)
        canvas.pack(side="left", fill="both", expand=True)
        if scrollable:
            bar.pack(side="right", fill="y", padx=(d.s(2), d.s(2)), pady=d.s(4))
            bar.bind("<ButtonPress-1>", lambda _e: pop.focus_set(), add="+")

        for w_scroll in (pop, outer, canvas, inner, bar):
            w_scroll.bind("<MouseWheel>", on_wheel)

        if scrollable and current in self._values:
            idx = self._values.index(current)
            if idx >= visible_rows - 1:
                frac = max(0.0, min(1.0, (idx - 1) * single_row_h / max(1, inner_h)))
                canvas.yview_moveto(frac)

        rx = self.winfo_rootx()
        ry = self.winfo_rooty() + self.winfo_height() + d.s(4)
        actual_h = visible_h + 2
        if ry + actual_h > sh - d.s(12):
            ry = max(d.s(8), self.winfo_rooty() - actual_h - d.s(4))
        rx = max(d.s(8), min(rx, sw - pop_w - d.s(8)))
        pop.geometry(f"{pop_w}x{actual_h}+{rx}+{ry}")
        pop.bind("<Escape>", lambda _e: self._close_menu())
        pop.bind("<FocusOut>", lambda _e: self.after(60, self._check_focus_close))
        pop.focus_set()
        self._draw()
        return "break"

    def _check_focus_close(self):
        if not self._menu or not self._menu.winfo_exists():
            return
        try:
            foc = self.focus_get()
        except KeyError:
            foc = None
        if foc is None or foc.winfo_toplevel() != self._menu:
            self._close_menu()


class ModernEntry(ttk.Frame):
    """Rounded 10px text input with optional leading icon, focus ring, and placeholder."""

    def __init__(self, parent, design, variable=None, icon=None, placeholder="", width=None):
        pbg = surface_bg(parent, design.c["card"])
        self.design = design
        self._pbg = pbg
        self._focused = False
        self._style_base = f"ModEntry_{design.theme_key}_{pbg.lstrip('#')}_{round(design.dpi * 100)}"
        self._ensure_styles()
        super().__init__(parent, style=self._style_base + ".N.TFrame")
        c = design.c
        self._surface_bg = c["input"]
        inner = tk.Frame(self, bg=c["input"], bd=0, highlightthickness=0)
        inner.pack(fill="both", expand=True, padx=design.s(10), pady=design.s(7))
        if icon:
            tk.Label(inner, image=design.icon(icon, 15, c["muted"]), bg=c["input"], bd=0).pack(
                side="left", padx=(0, design.s(8)),
            )
        kw = {"width": width} if width else {}
        self.entry = tk.Entry(
            inner, textvariable=variable, bg=c["input"], fg=c["text"],
            insertbackground=c["accent_start"], selectbackground=c["accent_soft"],
            selectforeground=c["selected_text"], bd=0, highlightthickness=0,
            font=design.font_role("body"), **kw,
        )
        self.entry.pack(side="left", fill="both", expand=True)
        self._placeholder = placeholder
        self._ph_label = None
        if placeholder:
            self._ph_label = tk.Label(
                inner, text=placeholder, bg=c["input"], fg=c["muted"],
                font=design.font_role("body"), bd=0, cursor="xterm",
            )
            self._ph_label.bind("<Button-1>", lambda _e: self.entry.focus_set())
            self._sync_placeholder()
            if variable is not None:
                variable.trace_add("write", lambda *_: self._sync_placeholder())
            self.entry.bind("<KeyRelease>", lambda _e: self._sync_placeholder(), add="+")
        self.entry.bind("<FocusIn>", self._focus_in, add="+")
        self.entry.bind("<FocusOut>", self._focus_out, add="+")
        if self._ph_label:
            self.after_idle(self._sync_placeholder)

    def _ensure_styles(self):
        d = self.design
        c = d.c
        style = ttk.Style(d.root)
        b = d.s(RADIUS["control"] + 2)
        for suffix, border, ring in (("N", c["border"], None), ("F", c["border"], c["accent_ring"])):
            sname = f"{self._style_base}.{suffix}.TFrame"
            elem = sname + ".bg"
            if elem not in d._elements:
                img = render_pill_image(d.s(260), d.s(90), d.s(RADIUS["control"]), self._pbg, fill=c["input"], border=border, ring=ring)
                photo = ImageTk.PhotoImage(img, master=d.root)
                style.element_create(elem, "image", photo, border=b, sticky="nsew")
                style.layout(sname, [(elem, {"sticky": "nsew"})])
                d._elements[elem] = photo

    def _sync_placeholder(self):
        if not self._ph_label or not self.entry.winfo_exists():
            return
        if self.entry.get() or self._focused:
            self._ph_label.place_forget()
        else:
            self._ph_label.place(in_=self.entry, relx=0, rely=0.5, anchor="w")
            self._ph_label.lift()

    def _focus_in(self, _e):
        self._focused = True
        self.configure(style=self._style_base + ".F.TFrame")
        self._sync_placeholder()

    def _focus_out(self, _e):
        self._focused = False
        self.configure(style=self._style_base + ".N.TFrame")
        self._sync_placeholder()

    def get(self):
        return self.entry.get()

    def focus_set(self):
        self.entry.focus_set()


class ModernTextBox(ttk.Frame):
    """Rounded 10px multi-line link/text area with visible border, icon, and focus ring."""

    def __init__(self, parent, design, icon="link", placeholder="", height=2):
        pbg = surface_bg(parent, design.c["card"])
        self.design = design
        self._pbg = pbg
        self._focused = False
        self._style_base = f"ModText_{design.theme_key}_{pbg.lstrip('#')}_{round(design.dpi * 100)}"
        self._ensure_styles()
        super().__init__(parent, style=self._style_base + ".N.TFrame")
        c = design.c
        self._surface_bg = c["input"]
        inner = tk.Frame(self, bg=c["input"], bd=0, highlightthickness=0)
        inner.pack(fill="both", expand=True, padx=design.s(12), pady=design.s(10))
        if icon:
            tk.Label(inner, image=design.icon(icon, 16, c["accent_start"]), bg=c["input"], bd=0).pack(
                side="left", anchor="n", padx=(0, design.s(10)), pady=(design.s(3), 0),
            )
        self.text = tk.Text(
            inner, height=height, wrap="word", bg=c["input"], fg=c["text"],
            insertbackground=c["accent_start"], selectbackground=c["accent_soft"],
            selectforeground=c["selected_text"], bd=0, highlightthickness=0,
            font=design.font(11), undo=True,
        )
        self.text.pack(side="left", fill="both", expand=True)
        self._ph_label = None
        if placeholder:
            self._ph_label = tk.Label(
                inner, text=placeholder, bg=c["input"], fg=c["muted"],
                font=design.font(11), bd=0, cursor="xterm",
            )
            self._ph_label.bind("<Button-1>", lambda _e: self.text.focus_set())
            self.text.bind("<KeyRelease>", lambda _e: self._sync_placeholder(), add="+")
        self.text.bind("<FocusIn>", self._focus_in, add="+")
        self.text.bind("<FocusOut>", self._focus_out, add="+")
        self._sync_placeholder()

    def _ensure_styles(self):
        d = self.design
        c = d.c
        style = ttk.Style(d.root)
        b = d.s(RADIUS["control"] + 2)
        for suffix, border, ring in (("N", c["border"], None), ("F", c["border"], c["accent_ring"])):
            sname = f"{self._style_base}.{suffix}.TFrame"
            elem = sname + ".bg"
            if elem not in d._elements:
                img = render_pill_image(d.s(260), d.s(90), d.s(RADIUS["control"]), self._pbg, fill=c["input"], border=border, ring=ring)
                photo = ImageTk.PhotoImage(img, master=d.root)
                style.element_create(elem, "image", photo, border=b, sticky="nsew")
                style.layout(sname, [(elem, {"sticky": "nsew"})])
                d._elements[elem] = photo

    def _sync_placeholder(self):
        if not self._ph_label or not self.text.winfo_exists():
            return
        content = self.text.get("1.0", "end-1c")
        if content or self._focused:
            self._ph_label.place_forget()
        else:
            self._ph_label.place(in_=self.text, x=2, y=1, anchor="nw")

    def _focus_in(self, _e):
        self._focused = True
        self.configure(style=self._style_base + ".F.TFrame")
        self._sync_placeholder()

    def _focus_out(self, _e):
        self._focused = False
        self.configure(style=self._style_base + ".N.TFrame")
        self._sync_placeholder()

    def get(self, start="1.0", end="end-1c"):
        return self.text.get(start, end)

    def insert(self, index, chars):
        self.text.insert(index, chars)
        self._sync_placeholder()

    def delete(self, start, end=None):
        self.text.delete(start, end)
        self._sync_placeholder()

    def focus_set(self):
        self.text.focus_set()

    def bind(self, sequence=None, func=None, add=None):
        return self.text.bind(sequence, func, add)

    def winfo_exists(self):
        return super().winfo_exists() and self.text.winfo_exists()


class StatusBadge(tk.Canvas):
    """Fully rounded semantic pill badge with optional linear icon."""

    def __init__(self, parent, design, text, tone="neutral", icon=None):
        pbg = surface_bg(parent, design.c["card"])
        super().__init__(parent, bg=pbg, bd=0, highlightthickness=0)
        self.design = design
        self._pbg = pbg
        self._text = text
        self._tone = tone
        self._icon = icon
        self._cache = {}
        self._measure_and_draw()

    def set(self, text=None, tone=None, icon=None):
        if text is not None:
            self._text = text
        if tone is not None:
            self._tone = tone
        if icon is not None:
            self._icon = icon
        self._measure_and_draw()

    def _tone_colors(self):
        c = self.design.c
        mapping = {
            "success": (c["success_bg"], c["success_border"], c["success"]),
            "warning": (c["warning_bg"], c["warning_border"], c["warning"]),
            "error": (c["error_bg"], c["error_border"], c["error"]),
            "info": (c["info_bg"], c["info_border"], c["info"]),
            "accent": (c["accent_soft"], c["accent"], c["selected_text"]),
            "yt": (c["yt_bg"], None, c["yt_fg"]),
            "tt": (c["tt_bg"], None, c["tt_fg"]),
            "ig": (c["ig_bg"], None, c["ig_fg"]),
            "neutral": (c["raised"], c["border"], c["text_secondary"]),
        }
        return mapping.get(self._tone, mapping["neutral"])

    def _measure_and_draw(self):
        d = self.design
        tw = d.measure("micro_bold", self._text)
        th = d.linespace("micro_bold")
        icon_px = d.s(12) if self._icon else 0
        gap = d.s(5) if (self._icon and self._text) else 0
        w = tw + icon_px + gap + d.s(16)
        h = max(d.s(22), th + d.s(6))
        super().configure(width=w, height=h)
        bg, border, fg = self._tone_colors()
        photo = d.pill_photo(w, h, h // 2, self._pbg, fill=bg, border=border)
        self._bg_ref = photo
        self.delete("all")
        self.create_image(0, 0, anchor="nw", image=photo)
        x = d.s(8)
        cy = h // 2
        if self._icon:
            ip = d.icon(self._icon, 12, fg)
            self._icon_ref = ip
            self.create_image(x, cy, anchor="w", image=ip)
            x += ip.width() + gap
        self.create_text(x, cy, anchor="w", text=self._text, fill=fg, font=d.font_role("micro_bold"))


class GradientProgress(tk.Canvas):
    """Smooth indigo-gradient determinate & indeterminate progress bar."""

    def __init__(self, parent, design, mode="determinate", height=7):
        pbg = surface_bg(parent, design.c["card"])
        h = design.s(height)
        super().__init__(parent, height=h, bg=pbg, bd=0, highlightthickness=0)
        self.design = design
        self._pbg = pbg
        self._mode = mode
        self._value = 0.0
        self._pw = design.s(200)
        self._ph = h
        self._pos = 0.0
        self._anim_id = None
        self._track_ref = None
        self._fill_ref = None
        self._last_fw = -1
        self.bind("<Configure>", self._on_configure)
        self.bind("<Destroy>", lambda _e: self.stop())
        self._draw()

    def _on_configure(self, event):
        if event.width > 8 and event.width != self._pw:
            self._pw = event.width
            self._last_fw = -1
            self._draw()

    def configure(self, cnf=None, **kw):
        if cnf:
            kw.update(cnf)
        redraw = False
        if "value" in kw:
            self._value = max(0.0, min(100.0, float(kw.pop("value"))))
            if self._mode != "indeterminate":
                fw = round(max(12, self._pw) * (self._value / 100.0))
                if fw != self._last_fw:
                    redraw = True
        if "mode" in kw:
            val = kw.pop("mode")
            if val != self._mode:
                self._mode = val
                self._last_fw = -1
                redraw = True
        if kw:
            super().configure(**kw)
        if redraw:
            self._draw()

    config = configure

    def start(self, interval=24):
        self.stop()
        self._mode = "indeterminate"

        def tick():
            if not self.winfo_exists() or self._mode != "indeterminate":
                return
            self._pos = (self._pos + 0.025) % 1.35
            self._draw()
            self._anim_id = self.after(interval, tick)

        tick()

    def stop(self):
        if self._anim_id:
            try:
                self.after_cancel(self._anim_id)
            except tk.TclError:
                pass
            self._anim_id = None

    def _draw(self):
        if not self.winfo_exists():
            return
        d = self.design
        c = d.c
        w, h = max(12, self._pw), max(4, self._ph)
        rad = h // 2
        self._track_ref = d.pill_photo(w, h, rad, self._pbg, fill=c["raised"])
        self.delete("all")
        self.create_image(0, 0, anchor="nw", image=self._track_ref)

        grad = (c["accent_start"], c["accent_end"])
        if self._mode == "indeterminate":
            seg_w = max(d.s(36), round(w * 0.28))
            x = round((self._pos - 0.28) * w)
            x1 = max(0, x)
            x2 = min(w, x + seg_w)
            fw = x2 - x1
            self._last_fw = fw
            if fw >= max(4, h):
                self._fill_ref = d.pill_photo(fw, h, rad, c["raised"], grad=grad)
                self.create_image(x1, 0, anchor="nw", image=self._fill_ref)
        else:
            fw = round(w * (self._value / 100.0))
            self._last_fw = fw
            if fw >= max(4, h):
                self._fill_ref = d.pill_photo(fw, h, rad, c["raised"], grad=grad)
                self.create_image(0, 0, anchor="nw", image=self._fill_ref)


class SkeletonCard(tk.Canvas):
    """Animated shimmer skeleton placeholder with pre-rendered 4-frame cache."""

    _STEPS = (0, 1, 2, 3, 2, 1)

    def __init__(self, parent, design):
        pbg = surface_bg(parent, design.c["bg"])
        h = design.s(310)
        super().__init__(parent, height=h, bg=pbg, bd=0, highlightthickness=0)
        self.design = design
        self._pbg = pbg
        self._skw = design.s(760)
        self._skh = h
        self._step = 0
        self._anim_id = None
        self._frame_cache = {}
        self._cur_ref = None
        self.bind("<Configure>", self._on_configure)
        self.bind("<Destroy>", lambda _e: self.stop())
        self._tick()

    def _on_configure(self, event):
        if event.width > 40 and event.width != self._skw:
            self._skw = event.width
            self._frame_cache.clear()
            self._draw()

    def stop(self):
        if self._anim_id:
            try:
                self.after_cancel(self._anim_id)
            except tk.TclError:
                pass
            self._anim_id = None

    def _tick(self):
        if not self.winfo_exists():
            return
        self._step = (self._step + 1) % len(self._STEPS)
        self._draw()
        self._anim_id = self.after(140, self._tick)

    def _build_frame(self, phase_idx):
        d = self.design
        c = d.c
        w, h = self._skw, self._skh
        phase = phase_idx / 3.0
        shimmer = _mix(c["skeleton_a"], c["skeleton_b"], phase)
        card_rgb = _rgb(c["card"])
        border_rgb = _rgb(c["border"])
        img = Image.new("RGB", (w, h), _rgb(self._pbg))
        draw = ImageDraw.Draw(img)

        hero_h = d.s(108)
        draw.rounded_rectangle((0, 0, w - 1, hero_h - 1), radius=d.s(RADIUS["card"]), fill=card_rgb, outline=border_rgb)
        draw.rounded_rectangle((d.s(16), d.s(16), d.s(152), d.s(92)), radius=d.s(8), fill=shimmer)
        tx = d.s(168)
        tw = max(d.s(120), w - tx - d.s(24))
        draw.rounded_rectangle((tx, d.s(20), tx + round(tw * 0.85), d.s(38)), radius=d.s(6), fill=shimmer)
        draw.rounded_rectangle((tx, d.s(46), tx + round(tw * 0.55), d.s(60)), radius=d.s(5), fill=shimmer)
        draw.rounded_rectangle((tx, d.s(70), tx + d.s(160), d.s(84)), radius=d.s(5), fill=shimmer)

        draw.rounded_rectangle((0, hero_h + d.s(14), d.s(220), hero_h + d.s(50)), radius=d.s(10), fill=shimmer)
        py = hero_h + d.s(64)
        cols = 4
        gap = d.s(10)
        cw = max(d.s(80), (w - gap * (cols - 1)) // cols)
        for i in range(cols):
            x0 = i * (cw + gap)
            draw.rounded_rectangle((x0, py, x0 + cw - 1, py + d.s(64)), radius=d.s(12), fill=card_rgb, outline=border_rgb)
            draw.rounded_rectangle((x0 + d.s(12), py + d.s(14), x0 + cw - d.s(24), py + d.s(28)), radius=d.s(5), fill=shimmer)
            draw.rounded_rectangle((x0 + d.s(12), py + d.s(36), x0 + cw - d.s(40), py + d.s(48)), radius=d.s(4), fill=shimmer)

        ky = py + d.s(78)
        draw.rounded_rectangle((0, ky, w - 1, max(ky + d.s(50), h - d.s(4))), radius=d.s(12), fill=card_rgb, outline=border_rgb)
        return ImageTk.PhotoImage(img, master=self)

    def _draw(self):
        idx = self._STEPS[self._step]
        photo = self._frame_cache.get(idx)
        if photo is None:
            photo = self._build_frame(idx)
            self._frame_cache[idx] = photo
        self._cur_ref = photo
        self.delete("all")
        self.create_image(0, 0, anchor="nw", image=photo)


class ThinScrollbar(tk.Canvas):
    """Thin 8px modern scrollbar with rounded pill thumb."""

    def __init__(self, parent, design, command, bg="bg"):
        w = design.s(10)
        super().__init__(parent, width=w, bg=design.c[bg], bd=0, highlightthickness=0)
        self.design = design
        self._bg_key = bg
        self._command = command
        self._first = 0.0
        self._last = 1.0
        self._hover = False
        self._dragging = False
        self._drag_y = 0
        self._drag_first = 0.0
        self._sbw = w
        self._sbh = 100
        self._thumb_ref = None
        self._draw_sig = None
        self.bind("<Configure>", self._on_configure)
        self.bind("<Enter>", lambda _e: self._set_hover(True))
        self.bind("<Leave>", lambda _e: self._set_hover(False))
        self.bind("<ButtonPress-1>", self._press)
        self.bind("<B1-Motion>", self._drag)
        self.bind("<ButtonRelease-1>", self._release)

    def _on_configure(self, event):
        if event.height > 4 and (event.width != self._sbw or event.height != self._sbh):
            self._sbw, self._sbh = event.width, event.height
            self._draw()

    def _set_hover(self, val):
        self._hover = val
        self._draw()

    def set(self, first, last):
        self._first = float(first)
        self._last = float(last)
        self._draw()

    def _thumb_rect(self):
        h = max(20, self._sbh)
        span = max(0.05, self._last - self._first)
        th = max(self.design.s(28), round(span * h))
        y1 = round(self._first * (h - th) / max(1e-6, 1.0 - span)) if span < 1.0 else 0
        return y1, min(h, y1 + th)

    def _press(self, event):
        y1, y2 = self._thumb_rect()
        if y1 <= event.y <= y2:
            self._dragging = True
            self._drag_y = event.y
            self._drag_first = self._first
            self._draw()
        else:
            frac = max(0.0, min(1.0, event.y / max(1, self._sbh)))
            span = self._last - self._first
            self._command("moveto", max(0.0, min(1.0 - span, frac - span / 2)))

    def _drag(self, event):
        if not self._dragging:
            return
        span = self._last - self._first
        if span >= 1.0:
            return
        y1, y2 = self._thumb_rect()
        th = y2 - y1
        usable = max(1, self._sbh - th)
        delta_frac = (event.y - self._drag_y) / usable * (1.0 - span)
        target = max(0.0, min(1.0 - span, self._drag_first + delta_frac))
        self._command("moveto", target)

    def _release(self, _e):
        self._dragging = False
        self._draw()

    def _draw(self):
        d = self.design
        c = d.c
        bg = c[self._bg_key]
        sig = (
            self._first <= 0.0 and self._last >= 1.0,
            round(self._first, 4), round(self._last, 4),
            self._hover or self._dragging, self._sbw, self._sbh, bg,
        )
        if sig == self._draw_sig:
            return
        self._draw_sig = sig
        if str(self.cget("bg")) != bg:
            self.configure(bg=bg)
        self.delete("all")
        if self._first <= 0.0 and self._last >= 1.0:
            return
        y1, y2 = self._thumb_rect()
        th = max(d.s(14), y2 - y1)
        tw = max(d.s(5), self._sbw - d.s(4))
        idle_color = c["muted"] if self._bg_key == "raised" else c["border_strong"]
        color = c["accent_start"] if (self._hover or self._dragging) else idle_color
        self._thumb_ref = d.pill_photo(tw, th, tw // 2, bg, fill=color)
        self.create_image(d.s(2), y1, anchor="nw", image=self._thumb_ref)


class ScrollArea(tk.Frame):
    """Scrollable viewport using modern ThinScrollbar without width-bounce cascades."""

    def __init__(self, parent, design, bg="bg"):
        super().__init__(parent, bg=design.c[bg], bd=0, highlightthickness=0)
        self.design = design
        self._bg_key = bg
        self._last_w = -1
        self._last_bbox = None
        self.canvas = tk.Canvas(self, bd=0, highlightthickness=0, bg=design.c[bg], yscrollincrement=design.s(24))
        self.bar = ThinScrollbar(self, design, self.canvas.yview, bg=bg)
        self.canvas.configure(yscrollcommand=self._set_scrollbar)
        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=1)
        self.canvas.grid(row=0, column=0, sticky="nsew")
        self.bar.grid(row=0, column=1, sticky="ns", padx=(design.s(4), 0))
        self.body = design.frame(self.canvas, bg)
        self.window = self.canvas.create_window(0, 0, anchor="nw", window=self.body)
        self.canvas.bind("<Configure>", self._resize)
        self.body.bind("<Configure>", self._content)

    def _content(self, _event):
        bbox = self.canvas.bbox("all")
        if bbox != self._last_bbox:
            self._last_bbox = bbox
            self.canvas.configure(scrollregion=bbox)

    def _resize(self, event):
        if event.width != self._last_w:
            self._last_w = event.width
            self.canvas.itemconfigure(self.window, width=event.width)

    def _set_scrollbar(self, first, last):
        self.bar.set(first, last)

    def scroll_here(self, event):
        if self.body.winfo_reqheight() > self.canvas.winfo_height():
            direction = -1 if event.delta > 0 else 1
            self.canvas.yview_scroll(direction * max(1, int(abs(event.delta) / 40)), "units")
            return "break"
        return None


class Design:
    """Central UI factory & theme manager driven by theme.py tokens and icons.py."""

    def __init__(self, root, settings):
        self.root = root
        self.dpi = max(1.0, float(root.tk.call("tk", "scaling")) / (96.0 / 72.0))
        self._elements = {}
        self._pill_cache = {}
        self._tkfonts = {}
        self.button_images = {}
        self.fonts = FontScale(root, settings.large)
        self.icons = IconBank(root, self.dpi)
        self.apply(settings)

    def s(self, value):
        return max(1, round(value * self.dpi))

    @property
    def is_dark(self):
        return self.c is DARK

    @property
    def theme_key(self):
        return "D" if self.is_dark else "L"

    def apply(self, settings):
        self.c = DARK if settings.theme == "dark" else LIGHT
        self.large = settings.large
        self.fonts = FontScale(self.root, settings.large)
        self._tkfonts.clear()
        self._pill_cache.clear()
        c = self.c
        self.root.configure(bg=c["bg"])
        apply_titlebar_theme(self.root, c, self.is_dark)

        style = ttk.Style(self.root)
        style.theme_use("clam")
        body_font = self.font_role("body")
        heading_font = self.font_role("secondary_bold")
        # Borderless modern Treeview with zero white focus ring
        style.layout("Treeview", [("Treeview.treearea", {"sticky": "nswe"})])
        style.configure(
            "Treeview", background=c["card"], fieldbackground=c["card"],
            foreground=c["text"], rowheight=self.s(44 if self.large else 38),
            borderwidth=0, relief="flat", font=body_font,
        )
        style.map(
            "Treeview",
            background=[("selected", c["accent_soft"])],
            foreground=[("selected", c["selected_text"])],
        )
        style.configure(
            "Treeview.Heading", font=heading_font, background=c["raised"],
            foreground=c["text_secondary"], borderwidth=0, relief="flat",
            padding=(self.s(12), self.s(10)),
        )
        style.map("Treeview.Heading", background=[("active", c["hover"])])

    def font(self, size, bold=False):
        return self.fonts.from_size(size, bold)

    def font_role(self, role):
        return self.fonts.role(role)

    def _tkfont(self, role):
        f = self._tkfonts.get(role)
        if f is None:
            f = tkfont.Font(root=self.root, font=self.font_role(role))
            self._tkfonts[role] = f
        return f

    def measure(self, role, text):
        return self._tkfont(role).measure(text) if text else 0

    def linespace(self, role):
        return self._tkfont(role).metrics("linespace")

    def pill_photo(self, w, h, radius, parent_bg, *, fill=None, grad=None, border=None, border_width=1, ring=None, shadow=None):
        key = (int(w), int(h), int(radius), parent_bg, fill, grad, border, border_width, ring, shadow)
        photo = self._pill_cache.get(key)
        if photo is None:
            if len(self._pill_cache) >= 512:
                self._pill_cache.pop(next(iter(self._pill_cache)), None)
            img = render_pill_image(
                w, h, radius, parent_bg,
                fill=fill, grad=grad, border=border, border_width=border_width, ring=ring, shadow=shadow,
            )
            photo = ImageTk.PhotoImage(img, master=self.root)
            self._pill_cache[key] = photo
        return photo

    def icon(self, name, size=16, color="text"):
        hex_color = self.c.get(color, color) if not color.startswith("#") else color
        return self.icons.get(name, size, hex_color)

    def frame(self, parent, bg=None, border=False, **kw):
        bg_hex = self.c[bg] if bg in self.c else (bg or self.c["bg"])
        f = tk.Frame(
            parent, bg=bg_hex, highlightthickness=int(border),
            highlightbackground=self.c["border"], bd=0, **kw,
        )
        f._surface_bg = bg_hex
        return f

    def card_style(self, surface="card", border=None, parent_bg=None, radius=None, shadow=True):
        """Build or reuse a large 9-slice rounded card style and return (style_name, bg_hex)."""
        c = self.c
        pbg = parent_bg or c["bg"]
        rad = RADIUS["card"] if radius is None else radius
        bcol = c[border] if border in c else (border or c["border"])
        scol = c["shadow"] if shadow else None
        r_px = self.s(rad)
        sh_px = self.s(1) if shadow else 0
        key = f"Card_{self.theme_key}_{surface}_{bcol.lstrip('#')}_{pbg.lstrip('#')}_{r_px}_{sh_px}"
        sname = key + ".TFrame"
        elem = sname + ".bg"
        if elem not in self._elements:
            style = ttk.Style(self.root)
            tile_sz = max(self.s(260), (r_px + self.s(8)) * 2)
            tile = render_pill_image(
                tile_sz, tile_sz, r_px, pbg,
                fill=c[surface], border=bcol, shadow=scol,
            )
            photo = ImageTk.PhotoImage(tile, master=self.root)
            b = self.s(rad + 3)
            style.element_create(elem, "image", photo, border=(b, b, b, b + sh_px), sticky="nsew")
            style.layout(sname, [(elem, {"sticky": "nsew", "children": [("Label.padding", {"sticky": "nsew"})]})])
            self._elements[elem] = photo
        return sname, c[surface], sh_px

    def card(self, parent, surface="card", border=None, padx=16, pady=14, radius=None, shadow=True):
        """True 12px rounded card with 1px subtle border and soft bottom shadow."""
        c = self.c
        pbg = surface_bg(parent, c["bg"])
        px, py = self.s(padx), self.s(pady)
        sname, bg_hex, sh_px = self.card_style(surface=surface, border=border, parent_bg=pbg, radius=radius, shadow=shadow)
        frame = ttk.Frame(parent, style=sname, padding=(px, py, px, py + sh_px))
        frame._surface_bg = bg_hex
        return frame

    def panel(self, parent):
        return self.card(parent, surface="card", padx=SPACE["md"], pady=14)

    def text(self, parent, value="", size=10, bold=False, color="text", role=None, **kw):
        bg = surface_bg(parent, self.c["bg"])
        fg = self.c[color] if color in self.c else color
        f = self.font_role(role) if role else self.font(size, bold)
        return tk.Label(
            parent, text=value, fg=fg, bg=bg, font=f,
            bd=0, padx=0, pady=0, anchor="w", justify="left", **kw,
        )

    def button(self, parent, text="", command=None, kind="secondary", icon=None,
               icon_size=16, anchor="center", state=tk.NORMAL, tooltip=None, active=False, **kw):
        mapped = {"quiet": "secondary", "flat": "ghost"}.get(kind, kind)
        return ModernButton(
            parent, self, text=text, command=command, kind=mapped,
            icon=icon, icon_size=icon_size, anchor=anchor, state=state,
            tooltip=tooltip, active=active, **kw,
        )

    def entry(self, parent, variable=None, icon=None, placeholder="", width=None):
        return ModernEntry(parent, self, variable=variable, icon=icon, placeholder=placeholder, width=width)

    def combo(self, parent, variable, values, width=18, readonly=True, command=None):
        return ModernSelect(parent, self, variable=variable, values=values, width=width, command=command)

    def check(self, parent, title, variable, command=None):
        """Row-compatible toggle switch + clickable label."""
        bg = surface_bg(parent, self.c["card"])
        row = tk.Frame(parent, bg=bg, bd=0, highlightthickness=0)
        row._surface_bg = bg
        sw = ToggleSwitch(row, self, variable, command=command)
        sw.pack(side="left")
        lbl = tk.Label(
            row, text=title, bg=bg, fg=self.c["text"],
            font=self.font_role("body"), bd=0, anchor="w", cursor="hand2",
        )
        lbl.pack(side="left", padx=(self.s(10), 0))
        lbl.bind("<Button-1>", lambda _e: sw._toggle())
        return row

    def rule(self, parent):
        line = self.frame(parent, "border", height=1)
        line.pack(fill="x", pady=self.s(10))
        return line


def clock(seconds):
    seconds = int(seconds)
    return f"{seconds // 3600}:{seconds // 60 % 60:02d}:{seconds % 60:02d}" if seconds >= 3600 else f"{seconds // 60}:{seconds % 60:02d}"


def codec(track):
    value = track.video if track.video != "none" else track.audio
    if value in {"", "unknown", "none"}:
        return "Авто"
    for name, label in (("avc", "H.264"), ("h264", "H.264"), ("hev", "H.265"), ("hvc", "H.265"), ("av01", "AV1"),
                        ("vp09", "VP9"), ("vp9", "VP9"), ("mp4a", "AAC"), ("opus", "Opus")):
        if value.startswith(name):
            return label
    return value


def attach_text_helpers(root, design, focus_link=None):
    target = {"widget": None}
    menu_ref = {"menu": None}

    def build_menu():
        menu = tk.Menu(root, tearoff=0)
        menu.add_command(label="Вырезать", command=lambda: target["widget"] and target["widget"].event_generate("<<Cut>>"))
        menu.add_command(label="Копировать", command=lambda: target["widget"] and target["widget"].event_generate("<<Copy>>"))
        menu.add_command(label="Вставить", command=lambda: target["widget"] and target["widget"].event_generate("<<Paste>>"))
        menu.add_separator()

        def select_all():
            widget = target["widget"]
            if isinstance(widget, tk.Text):
                widget.tag_add("sel", "1.0", "end-1c")
            elif isinstance(widget, tk.Entry):
                widget.selection_range(0, "end")

        menu.add_command(label="Выделить всё", command=select_all)
        menu_ref["menu"] = menu
        return menu

    def show_menu(event):
        if not isinstance(event.widget, (tk.Entry, tk.Text)):
            return None
        target["widget"] = event.widget
        event.widget.focus_set()
        menu = menu_ref["menu"]
        if menu is None or not menu.winfo_exists():
            menu = build_menu()
        try:
            menu.configure(bg=design.c["raised"], fg=design.c["text"],
                           activebackground=design.c["accent_soft"], activeforeground=design.c["selected_text"])
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()
        return "break"

    def control_key(event):
        if os.name != "nt":
            return None
        keysym = getattr(event, "keysym", "")
        if len(keysym) == 1 and keysym.isascii() and keysym.isalpha():
            return None
        code = getattr(event, "keycode", 0)
        widget = event.widget
        if code == 76 and focus_link:
            return focus_link()
        if not isinstance(widget, (tk.Entry, tk.Text)):
            return None
        if code == 86:
            widget.event_generate("<<Paste>>")
            return "break"
        if code == 67:
            widget.event_generate("<<Copy>>")
            return "break"
        if code == 88:
            widget.event_generate("<<Cut>>")
            return "break"
        if code == 65:
            if isinstance(widget, tk.Text):
                widget.tag_add("sel", "1.0", "end-1c")
            else:
                widget.selection_range(0, "end")
            return "break"
        if code == 90 and isinstance(widget, tk.Text):
            widget.event_generate("<<Undo>>")
            return "break"
        return None

    root.bind_all("<Button-3>", show_menu, add="+")
    root.bind_all("<Control-KeyPress>", control_key, add="+")


def apply_window_icon(window, ico_path, png_image, apply_default=False):
    photos = [
        ImageTk.PhotoImage(png_image.resize((size, size), Image.Resampling.LANCZOS), master=window)
        for size in (256, 64, 48, 32, 24, 16)
    ]
    window._icon_photos = photos
    window.iconphoto(apply_default, *photos)
    if os.name != "nt":
        return

    user32 = ctypes.windll.user32
    user32.GetSystemMetrics.argtypes = [ctypes.c_int]
    user32.GetSystemMetrics.restype = ctypes.c_int
    user32.LoadImageW.argtypes = [wt.HINSTANCE, wt.LPCWSTR, wt.UINT, ctypes.c_int, ctypes.c_int, wt.UINT]
    user32.LoadImageW.restype = wt.HANDLE
    user32.GetParent.argtypes = [wt.HWND]
    user32.GetParent.restype = wt.HWND
    user32.SendMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
    user32.SendMessageW.restype = ctypes.c_ssize_t
    user32.DestroyIcon.argtypes = [wt.HICON]
    user32.DestroyIcon.restype = wt.BOOL

    def set_native_icons():
        if not window.winfo_exists():
            return
        hwnd = user32.GetParent(window.winfo_id()) or window.winfo_id()
        if not hwnd:
            return
        bw, bh = user32.GetSystemMetrics(11), user32.GetSystemMetrics(12)
        sw, sh = user32.GetSystemMetrics(49), user32.GetSystemMetrics(50)
        ico = str(ico_path)
        big = user32.LoadImageW(None, ico, 1, bw, bh, 0x0010)
        small = user32.LoadImageW(None, ico, 1, sw, sh, 0x0010)
        old_icons = getattr(window, "_win_icons", ())
        new_icons = []
        if big:
            user32.SendMessageW(hwnd, 0x0080, 1, big)
            new_icons.append(big)
        if small:
            user32.SendMessageW(hwnd, 0x0080, 0, small)
            new_icons.append(small)
        window._win_icons = tuple(new_icons)
        for old in old_icons:
            if old:
                user32.DestroyIcon(old)

    def cleanup(event):
        if event.widget is window:
            for handle in getattr(window, "_win_icons", ()):
                if handle:
                    user32.DestroyIcon(handle)
            window._win_icons = ()

    window.update_idletasks()
    set_native_icons()
    window.after(30, set_native_icons)
    window.bind("<Destroy>", cleanup, add="+")


def compact(value, size=90):
    value = " ".join(str(value).split())
    return value if len(value) <= size else value[:size - 1].rstrip() + "…"


def media_type(path):
    ext = path.suffix.lower()
    if ext in {".jpg", ".jpeg", ".png", ".webp", ".gif", ".avif"}:
        return "Фото"
    if ext in {".m4a", ".mp3", ".ogg", ".opus", ".aac"}:
        return "Аудио"
    if ext in {".srt", ".vtt", ".ass", ".ttml", ".lrc"}:
        return "Субтитры"
    return "Видео"
