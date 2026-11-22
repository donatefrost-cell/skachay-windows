from dataclasses import replace
from pathlib import Path
import re
import tkinter as tk
from tkinter import filedialog, font, ttk

from PIL import ImageTk

from engine import ROOT, Control, image_preview, inspect
from model import (
    BITRATE_PRESETS, CODEC_INFO, STANDARD_HEIGHTS, Request, audio_rank,
    deduplicated_audio_tracks, format_size, is_playlist, language_label, pair_track,
    preset_parameters, resolve_format_selection, source_for, streams_for_audio,
    streams_for_choice, track_codec_name,
)
from theme import RADIUS, apply_titlebar_theme
from widgets import (
    Chip, GradientProgress, ModernSelect, ScrollArea, SegmentedControl,
    SkeletonCard, StatusBadge, ThinScrollbar, apply_window_icon, clock, codec, compact, rounded_thumbnail,
)


PLATFORM_TONE = {"YouTube": ("yt", "youtube"), "TikTok": ("tt", "tiktok"), "Instagram": ("ig", "instagram")}


def resolution_badge(height):
    return {4320: "8K", 2160: "4K", 1440: "2K", 1080: "Full HD", 720: "HD", 480: "SD"}.get(height, "")


def resolution_title(height, fps=0):
    badge = resolution_badge(height)
    label = f"{height}p · {badge}" if badge else f"{height}p"
    if fps and fps > 30:
        label += f" · {fps:g} к/с"
    return label


def subtitle_display(key, manual):
    label = language_label(key)
    base = label if key in label else f"{label} ({key})"
    return base if manual else f"{base} · авто"


class ChoiceWindow:
    """Unified modern format selector & save options modal window."""

    def __init__(self, app, url):
        self.app, self.design, self.url = app, app.design, url
        self.settings = app.store.settings
        self.control = Control()
        self.preview = None
        self.image = None
        self.media_images = []
        self.selected = None
        self.mode = "audio" if self.settings.remember and self.settings.last_audio else "video_audio"
        self.tab = "format"
        self.audio_kind = self.settings.last_audio if self.mode == "audio" else "m4a"
        self.last_format = self.settings.last_format if self.settings.advanced and self.settings.remember else ""

        # Unified format parameters
        self.height_pref = 0
        self.fps_pref = 0
        self.codec_pref = "Авто"
        self.container_pref = "Авто"
        self.bitrate_pref = self.settings.bitrate
        self.active_preset = "recommended"
        self.advanced_open = False
        self.resolution = None
        self._table_syncing = False

        # Persistent tab & mode widgets for zero-flicker in-place updates
        self.format_container = None
        self.save_container = None
        self.mode_seg = None
        self.mode_content = None
        self._built_content_mode = None
        self._video_struct_sig = None
        self._preset_widgets = {}
        self._preset_cache = {}
        self._audio_cards = {}
        self._height_chips = {}
        self._fps_chips = {}
        self._codec_chips = {}
        self._container_chips = {}
        self._codec_hint_lbl = None
        self._audio_slot = None
        self._audio_slot_kind = None
        self._fallback_box = None
        self._fallback_lbl = None
        self._adv_count_badge = None
        self._adv_chevron = None
        self._adv_table_host = None
        self._adv_table_sig = None

        d = self.design
        c = d.c
        self.window = tk.Toplevel(app.root)
        self.window.transient(app.root)
        self.window.title("Выбор загрузки · Скачай")
        self.window.configure(bg=c["bg"])
        self.window.protocol("WM_DELETE_WINDOW", self.close)
        self.window.bind("<Escape>", lambda _: self.close())
        self.window.bind("<Return>", self._on_return)

        screen_w, screen_h = self.window.winfo_screenwidth(), self.window.winfo_screenheight()
        width, height = min(d.s(900), screen_w - d.s(48)), min(d.s(790), screen_h - d.s(80))
        x, y = max(0, (screen_w - width) // 2), max(0, (screen_h - height) // 2 - d.s(18))
        self.window.geometry(f"{width}x{height}+{x}+{y}")
        self.window.minsize(min(d.s(640), width), min(d.s(540), height))
        apply_titlebar_theme(self.window, c, d.is_dark)
        apply_window_icon(self.window, ROOT / "assets" / "skachay.ico", app.brand)
        self.window.grab_set()

        # Header
        self.top = d.frame(self.window, "side", padx=d.s(24), pady=d.s(14))
        self.top.pack(fill="x")
        d.text(self.top, "Выбор загрузки", role="section").pack(side="left")
        d.button(self.top, "Закрыть", self.close, kind="ghost", icon="x", icon_size=14).pack(side="right")
        d.frame(self.window, "border", height=1).pack(fill="x")

        # Sticky Footer (pack footer BEFORE border with side="bottom" so border draws above footer)
        self.footer = d.frame(self.window, "side", padx=d.s(24), pady=d.s(14))
        self.footer.pack(side="bottom", fill="x")
        d.frame(self.window, "border", height=1).pack(side="bottom", fill="x")
        self.footer.columnconfigure(0, weight=1)
        footer_left = d.frame(self.footer, "side")
        footer_left.grid(row=0, column=0, sticky="ew", padx=(0, d.s(14)))
        self.footer_title = d.text(footer_left, "Получаю сведения…", role="card_title")
        self.footer_title.pack(fill="x", anchor="w")
        self.footer_text = d.text(footer_left, "Загружаем данные о публикации", role="secondary", color="text_secondary")
        self.footer_text.pack(fill="x", anchor="w", pady=(d.s(2), 0))
        self.action = d.button(self.footer, "Скачать", self.submit, kind="primary", icon="download", state=tk.DISABLED)
        self.action.grid(row=0, column=1, sticky="e")
        self.footer.bind("<Configure>", self.fit_footer, add="+")
        self.action.bind("<Configure>", self.fit_footer, add="+")

        # Main scrollable body
        self.scroll = ScrollArea(self.window, d)
        self.scroll.pack(fill="both", expand=True, padx=(d.s(16), d.s(8)), pady=d.s(12))
        self.wrap = d.frame(self.scroll.body, padx=d.s(8), pady=d.s(4))
        self.wrap.pack(fill="x")

        self.file_name = tk.StringVar(value=self.settings.filename)
        self.folder = tk.StringVar()
        self.thumb = tk.BooleanVar()
        self.cover = tk.BooleanVar()
        self.bitrate_label = tk.StringVar(value=self._bitrate_label_for(self.bitrate_pref))
        self.audio_label = tk.StringVar(value="Авто (лучшая)")
        self.audio_option_map = {"Авто (лучшая)": ""}
        self.sub_search = tk.StringVar()
        self.sub_search.trace_add("write", lambda *_: self._refresh_subtitles())
        self.sub_selection = set()
        self.all_subtitles = []
        self.allowed_subtitles = []
        self.raw_choices = {}
        self.options = []
        self.sub_list = None
        self.raw_tree = None
        self.show_loading()
        self.load()

    def _bitrate_label_for(self, value):
        for label, limit in BITRATE_PRESETS:
            if limit == value:
                return label
        return "Без ограничения"

    def _on_return(self, _event):
        widget = self.window.focus_get()
        if isinstance(widget, (tk.Entry, tk.Text, tk.Listbox, ttk.Treeview)):
            return None
        if str(self.action.cget("state")) != tk.DISABLED:
            self.submit()
            return "break"
        return None

    def close(self):
        self.control.stop()
        self.app.choice = None
        self.window.destroy()

    def fit_footer(self, _event):
        d = self.design
        width = max(d.s(80), self.footer.winfo_width() - self.action.winfo_reqwidth() - d.s(64))
        for label in (self.footer_title, self.footer_text):
            if int(label.cget("wraplength")) != width:
                label.configure(wraplength=width)

    def wipe(self, frame):
        for child in frame.winfo_children():
            child.destroy()

    def load(self):
        self.app.background(lambda: inspect(self.url, replace(self.settings), self.control, self.app.directory),
                            self.loaded, self.failure)

    def show_loading(self):
        d = self.design
        self.wipe(self.wrap)
        status_card = d.card(self.wrap, surface="card", padx=16, pady=12)
        status_card.pack(fill="x", pady=(0, d.s(12)))
        top = d.frame(status_card, "card")
        top.pack(fill="x")
        src = source_for(self.url)
        tone, icon_name = PLATFORM_TONE.get(src, ("info", "globe"))
        StatusBadge(top, d, src, tone, icon=icon_name).pack(side="left")
        d.text(top, "Получаю сведения о публикации…", role="body_bold").pack(side="left", padx=(d.s(10), 0))
        bar = GradientProgress(status_card, d, mode="indeterminate", height=6)
        bar.pack(fill="x", pady=(d.s(10), 0))
        bar.start(22)

        SkeletonCard(self.wrap, d).pack(fill="x")
        self.footer_title.configure(text="Получаю сведения…")
        self.footer_text.configure(text="Подготовка ссылки и списка форматов")
        self.action.configure(state=tk.DISABLED, text="Скачать")

    def failure(self, message, detail):
        if not self.window.winfo_exists():
            return
        self.app.preview_errors[source_for(self.url)] = (message, detail)
        self.wipe(self.wrap)
        d = self.design
        card = d.card(self.wrap, surface="card", border="error_border", padx=20, pady=18)
        card.pack(fill="x")
        head = d.frame(card, "card")
        head.pack(fill="x")
        badge = d.frame(head, "error_bg", padx=d.s(10), pady=d.s(8))
        badge.pack(side="left", padx=(0, d.s(12)))
        tk.Label(badge, image=d.icon("alert_triangle", 20, "error"), bg=d.c["error_bg"], bd=0).pack()
        d.text(head, "Не удалось открыть публикацию", role="section", color="error").pack(side="left")
        d.text(card, message, role="body", wraplength=d.s(620)).pack(anchor="w", pady=(d.s(12), d.s(14)))
        actions = d.frame(card, "card")
        actions.pack(fill="x")
        d.button(actions, "Повторить", self.retry, kind="primary", icon="refresh").pack(side="left")
        if not is_playlist(self.url):
            d.button(
                actions, "Попробовать скачать", lambda: self.app.queue_urls([self.url], self),
                kind="secondary", icon="download",
            ).pack(side="left", padx=(d.s(10), 0))
        self.footer_title.configure(text="Не удалось открыть публикацию")
        self.footer_text.configure(text=detail[:110])
        self.action.configure(state=tk.DISABLED, text="Скачать")

    def retry(self):
        self.control = Control()
        self.show_loading()
        self.load()

    def loaded(self, preview):
        if not self.window.winfo_exists():
            return
        self.preview = preview
        self.app.preview_errors.pop(preview.source, None)
        self.wipe(self.wrap)
        d = self.design

        # Compact preview hero card
        card = d.card(self.wrap, surface="card", padx=16, pady=14)
        card.pack(fill="x")
        tw, th = d.s(136), d.s(76)
        image_frame = d.frame(card, "raised", width=tw, height=th)
        image_frame.pack(side="left", padx=(0, d.s(16)))
        image_frame.pack_propagate(False)
        monogram = {"YouTube": "YT", "Instagram": "IG", "TikTok": "TT"}
        self.image_label = d.text(image_frame, monogram.get(preview.source, "↓"), 18, True, "primary")
        self.image_label.configure(anchor="center")
        self.image_label.pack(fill="both", expand=True)
        if preview.duration:
            badge = tk.Label(
                image_frame, text=clock(preview.duration), font=d.font_role("micro_bold"),
                bg=d.c["bg"], fg=d.c["text"], padx=d.s(6), pady=d.s(2), bd=0,
            )
            badge.place(relx=.96, rely=.93, anchor="se")

        name = d.frame(card, "card")
        name.pack(side="left", fill="x", expand=True)
        title = d.text(name, compact(preview.title, 70), role="section")
        title.pack(fill="x")
        title_font = font.Font(root=self.window, font=title.cget("font"))
        name.bind("<Configure>", lambda event: title.configure(
            text=two_line_title(preview.title, max(d.s(100), event.width), title_font.measure)))

        meta = d.frame(name, "card")
        meta.pack(fill="x", pady=(d.s(8), 0))
        tone, icon_name = PLATFORM_TONE.get(preview.source, ("info", "globe"))
        StatusBadge(meta, d, preview.source, tone, icon=icon_name).pack(side="left")
        parts = []
        if preview.duration:
            parts.append(clock(preview.duration))
        if preview.views:
            parts.append(f"{preview.views:,}".replace(",", " ") + " просмотров")
        if parts:
            d.text(meta, " · ".join(parts), role="secondary", color="text_secondary").pack(
                side="left", padx=(d.s(10), 0),
            )

        self.app.background(lambda: image_preview(preview.thumbnail, (tw, th)), self.set_image)
        if is_playlist(preview.url):
            self.playlist_panel()
        elif preview.media:
            self.social_panel()
        else:
            self.track_panel()

    def set_image(self, image):
        if self.window.winfo_exists() and hasattr(self, "image_label") and self.image_label.winfo_exists() and image:
            rounded = rounded_thumbnail(image, (self.design.s(136), self.design.s(76)), self.design.s(8))
            self.image = ImageTk.PhotoImage(rounded, master=self.window)
            self.image_label.configure(image=self.image, text="")

    def section(self, title):
        d = self.design
        d.text(self.wrap, title, role="card_title").pack(anchor="w", pady=(d.s(16), d.s(8)))
        panel = d.card(self.wrap, surface="card", padx=16, pady=14)
        panel.pack(fill="x")
        return panel

    def playlist_panel(self):
        d = self.design
        panel = self.section("Плейлист")
        count = self.preview.playlist_count
        d.text(panel, f"Будут скачаны все видео плейлиста{f' ({count})' if count else ''}.",
               role="body", wraplength=d.s(540)).pack(fill="x")
        d.text(panel, "Качество берётся из настроек приложения.", role="secondary", color="text_secondary").pack(
            anchor="w", pady=(d.s(6), d.s(10)),
        )
        self.playlist_audio = tk.BooleanVar()
        d.check(panel, "Сохранить только звук (m4a)", self.playlist_audio).pack(anchor="w")
        self.file_options(self.wrap)
        self.footer_title.configure(text=f"Плейлист{f' · {count} видео' if count else ''}")
        self.footer_text.configure(text="Будут скачаны все доступные видео")
        self.action.configure(state=tk.NORMAL, text="Скачать плейлист")

    def social_panel(self):
        d = self.design
        panel = self.section("Файлы публикации")
        self.media_vars = [tk.BooleanVar(value=True) for _ in self.preview.media]
        self.media_images = [None for _ in self.preview.media]
        thumb_size = (d.s(56), d.s(42))
        for index, item in enumerate(self.preview.media):
            row = d.frame(panel, "card")
            row.pack(fill="x", pady=d.s(4))
            kind = "Фото" if item.kind == "image" else "Видео"
            d.check(row, kind + (f" {index + 1}" if len(self.media_vars) > 1 else ""),
                    self.media_vars[index], self.refresh_social).pack(side="left")
            if item.kind == "image":
                picture = d.text(row, "")
                picture.pack(side="left", padx=d.s(8))
                self.app.background(lambda url=item.url, size=thumb_size: image_preview(url, size),
                                    lambda image, slot=index, label=picture: self.set_media_image(image, slot, label))
        self.file_options(self.wrap)
        self.refresh_social()

    def set_media_image(self, image, slot, label):
        if image and self.window.winfo_exists() and label.winfo_exists():
            rounded = rounded_thumbnail(image, (self.design.s(56), self.design.s(42)), self.design.s(6))
            self.media_images[slot] = photo = ImageTk.PhotoImage(rounded, master=self.window)
            label.configure(image=photo)

    def refresh_social(self):
        count = sum(var.get() for var in self.media_vars)
        self.footer_title.configure(text=f"Файлы публикации · {count}")
        self.footer_text.configure(text="Выберите нужные фото или видео" if not count else "Готово к скачиванию")
        self.action.configure(state=tk.NORMAL if count else tk.DISABLED, text="Скачать")

    def track_panel(self):
        d = self.design
        keys = sorted(
            self.preview.subtitles,
            key=lambda lang: ({"ru": 0, "en": 1}.get(lang, 2), not lang.startswith("ru"), lang),
        )
        self.all_subtitles = [key for key in keys if re.fullmatch(r"[A-Za-z0-9._-]+", key)][:220]
        self._build_audio_map()

        # Initial parameter setup (presets or remembered format)
        if self.last_format and self.mode != "audio":
            match = next((track for track in self.preview.tracks if track.key == self.last_format
                          and track.height and track.video != "none"), None)
            if match:
                self.height_pref = match.height
                self.fps_pref = round(match.fps) if match.fps else 0
                self.codec_pref = track_codec_name(match)
                self.container_pref = match.container.upper() if match.container else "Авто"
                self.active_preset = None
                if self.settings.advanced and not match.compatible:
                    self.advanced_open = True
            else:
                self._load_initial_preset()
        elif self.settings.remember and self.mode != "audio":
            res0 = resolve_format_selection(self.preview, mode=self.mode)
            self.height_pref = next((h for h in res0.all_heights if h <= self.settings.last_height),
                                    res0.all_heights[-1] if res0.all_heights else 0)
            self.active_preset = None
        else:
            self._load_initial_preset()

        self.tab_bar = d.frame(self.wrap)
        self.tab_bar.pack(fill="x", pady=(d.s(14), d.s(12)))
        self.tab_seg = SegmentedControl(
            self.tab_bar, d,
            [("format", "Формат", "sliders"), ("save", "Сохранение", "save")],
            selected_key=self.tab, command=self.set_tab,
        )
        self.tab_seg.pack(fill="x")

        self.tab_body = d.frame(self.wrap)
        self.tab_body.pack(fill="x")
        self.format_container = None
        self.save_container = None
        self.render_tab()

    def _load_initial_preset(self):
        params = preset_parameters(self.preview, "recommended", self.settings, mode=self.mode)
        self.height_pref = params["height"]
        self.fps_pref = params["fps"]
        self.codec_pref = params["codec"]
        self.container_pref = params["container"]
        self.bitrate_pref = self.settings.bitrate or params["bitrate"]
        self.bitrate_label.set(self._bitrate_label_for(self.bitrate_pref))
        self.active_preset = "recommended" if not self.bitrate_pref else None

    def _build_audio_map(self):
        dedup = deduplicated_audio_tracks(self.preview.tracks)
        mapping = {"Авто (лучшая)": ""}
        used = set(mapping)
        for track in dedup:
            parts = [language_label(track.language), codec(track)]
            if track.abr:
                parts.append(f"{round(track.abr)} кбит/с")
            if track.size:
                parts.append(format_size(track.size))
            label = " · ".join(parts)
            if label in used:
                label = f"{label} ({track.key})"
            used.add(label)
            mapping[label] = track.key
        self.audio_option_map = mapping
        if self.audio_label.get() not in mapping:
            self.audio_label.set("Авто (лучшая)")

    def picked_audio(self):
        return self.audio_option_map.get(self.audio_label.get(), "")

    def audio_tracks(self):
        return deduplicated_audio_tracks(self.preview.tracks)

    def set_tab(self, tab):
        if self.tab == tab and (self.format_container if tab == "format" else self.save_container) is not None:
            return
        if self.tab == "save" and self.sub_list and self.sub_list.winfo_exists():
            self.remember_subtitles()
        self.tab = tab
        if hasattr(self, "tab_seg") and self.tab_seg.get() != tab:
            self.tab_seg.set(tab, notify=False)
        self.render_tab()

    def set_mode(self, mode):
        if mode in {"video", "all"}:
            mode = "video_audio"
        changed = mode != self.mode
        self.mode = mode
        if self.mode_seg and self.mode_seg.winfo_exists() and self.mode_seg.get() != mode:
            self.mode_seg.set(mode, notify=False)
        if self.tab != "format":
            self.set_tab("format")
            return
        if not changed and self._built_content_mode:
            self.update_summary()
            return
        if self.format_container is None or not self.format_container.winfo_exists():
            self.render_tab()
        else:
            self._render_mode_content()
            self.update_summary()

    def _resolve(self):
        res = resolve_format_selection(
            self.preview, mode=self.mode, height=self.height_pref, fps=self.fps_pref,
            codec_pref=self.codec_pref, container_pref=self.container_pref,
            max_bitrate=self.bitrate_pref, audio_key=self.picked_audio(),
        )
        self.resolution = res
        self.selected = res.choice
        return res

    def render_tab(self):
        d = self.design
        if self.tab == "format":
            if self.save_container and self.save_container.winfo_exists():
                self.save_container.pack_forget()
            if self.format_container is None or not self.format_container.winfo_exists():
                self.format_container = d.frame(self.tab_body)
                self._build_format_tab()
            self.format_container.pack(fill="x")
            if self.mode_seg and self.mode_seg.winfo_exists() and self.mode_seg.get() != self.mode:
                self.mode_seg.set(self.mode, notify=False)
            self._render_mode_content()
        else:
            if self.format_container and self.format_container.winfo_exists():
                self.format_container.pack_forget()
            if self.save_container is None or not self.save_container.winfo_exists():
                self.save_container = d.frame(self.tab_body)
                self.render_save_tab(self.save_container)
            self.save_container.pack(fill="x")
        self.update_summary()

    def _build_format_tab(self):
        d = self.design
        self.mode_seg = SegmentedControl(
            self.format_container, d,
            [
                ("video_audio", "Видео + звук", "film"),
                ("audio", "Только звук", "music"),
                ("video_only", "Только видео", "volume_x"),
            ],
            selected_key=self.mode, command=self.set_mode,
        )
        self.mode_seg.pack(fill="x", pady=(0, d.s(12)))
        self.mode_content = d.frame(self.format_container)
        self.mode_content.pack(fill="x")
        self._built_content_mode = None
        self._last_format_sig = None

    def render_format_tab(self):
        self.render_tab()

    def _render_mode_content(self, preserve_choice=None):
        sync_sig = (
            self.mode, self.height_pref, self.fps_pref, self.codec_pref,
            self.container_pref, self.bitrate_pref, self.picked_audio(),
            self.active_preset, bool(self.advanced_open), self.audio_kind,
            preserve_choice.track.key if preserve_choice else None,
        )
        if preserve_choice is None and sync_sig == self._last_format_sig and self._built_content_mode is not None:
            return
        self._last_format_sig = sync_sig

        if self.mode == "audio":
            if self._built_content_mode != "audio":
                self.wipe(self.mode_content)
                self._built_content_mode = "audio"
                self._video_struct_sig = None
                self._render_audio_mode()
            else:
                self._sync_audio_mode()
            return

        res = self._resolve()
        if preserve_choice is not None:
            self.selected = preserve_choice
        struct_sig = (
            res.all_heights, res.all_fps, res.all_codecs,
            res.all_containers, bool(self.settings.advanced),
        )
        if self._built_content_mode != "video" or self._video_struct_sig != struct_sig:
            self.wipe(self.mode_content)
            self._built_content_mode = "video"
            self._video_struct_sig = struct_sig
            self._build_video_format_ui(res)
            if preserve_choice is not None:
                self.selected = preserve_choice
        self._sync_video_format_ui(res)

    def _preset_choice_for(self, pid):
        key = (self.mode, self.picked_audio(), pid)
        if key not in self._preset_cache:
            params = preset_parameters(self.preview, pid, self.settings, mode=self.mode)
            pres = resolve_format_selection(
                self.preview, mode=self.mode, height=params["height"],
                codec_pref=params["codec"], container_pref=params["container"],
                audio_key=self.picked_audio(),
            )
            self._preset_cache[key] = pres.choice
        return self._preset_cache[key]

    def _build_video_format_ui(self, res):
        d = self.design
        self._preset_widgets = {}
        self._height_chips = {}
        self._fps_chips = {}
        self._codec_chips = {}
        self._container_chips = {}
        self._adv_table_sig = None
        self.raw_tree = None

        grid = d.frame(self.mode_content)
        grid.pack(fill="x", pady=(0, d.s(12)))
        presets = [
            ("max", "Максимум", "zap", None),
            ("recommended", "Рекомендуем", "star", "Оптимально"),
            ("compact", "Экономно", "feather", None),
            ("phone", "Для телефона", "smartphone", None),
        ]
        for idx, (pid, title, icon_name, badge_text) in enumerate(presets):
            card = d.card(grid, surface="card", border="border", padx=12, pady=10, radius=RADIUS["card"], shadow=True)
            card.grid(row=0, column=idx, sticky="nsew", padx=(0 if idx == 0 else d.s(8), 0))
            grid.columnconfigure(idx, weight=1, uniform="preset")

            top = d.frame(card, "card", height=d.s(26))
            top.pack(fill="x")
            top.pack_propagate(False)
            icon_lbl = tk.Label(top, image=d.icon(icon_name, 15, "text_secondary"), bg=d.c["card"], bd=0)
            icon_lbl.pack(side="left")
            badge_widget = None
            if badge_text:
                badge_widget = StatusBadge(top, d, badge_text, "accent")
                badge_widget.pack(side="right")

            title_lbl = d.text(card, title, role="body_bold")
            title_lbl.pack(anchor="w", pady=(d.s(6), d.s(2)))
            sub_lbl = d.text(card, "—", role="secondary", color="text_secondary")
            sub_lbl.pack(anchor="w")
            self._preset_widgets[pid] = (card, top, icon_lbl, title_lbl, sub_lbl, badge_widget, icon_name)

            def bind_all(w, p=pid):
                w.configure(cursor="hand2")
                w.bind("<Button-1>", lambda _e: self.apply_preset(p))
                for child in w.winfo_children():
                    if child is badge_widget:
                        child.configure(cursor="hand2")
                        child.bind("<Button-1>", lambda _e, pr=p: self.apply_preset(pr))
                    else:
                        bind_all(child, p)

            bind_all(card)

        self._render_parameters_panel(res)
        if self.settings.advanced:
            self._render_advanced_block(res)

    def _sync_video_format_ui(self, res):
        d = self.design
        c = d.c
        px, py = d.s(12), d.s(10)

        for pid, (card, top, icon_lbl, title_lbl, sub_lbl, badge_widget, icon_name) in self._preset_widgets.items():
            ch = self._preset_choice_for(pid)
            sub = f"{ch.height}p · {format_size(ch.size)}" if ch else "—"
            is_sel = self.active_preset == pid
            surf = "accent_soft" if is_sel else "card"
            bdr = "primary" if is_sel else "border"
            sname, bg_hex, sh_px = d.card_style(surface=surf, border=bdr, parent_bg=c["bg"], radius=RADIUS["card"], shadow=not is_sel)
            if str(card.cget("style")) != sname:
                card.configure(style=sname, padding=(px, py, px, py + sh_px))
                card._surface_bg = bg_hex
                top.configure(bg=bg_hex)
                top._surface_bg = bg_hex
                fg_sub = c["selected_text" if is_sel else "text_secondary"]
                icon_lbl.configure(image=d.icon(icon_name, 15, "primary" if is_sel else "text_secondary"), bg=bg_hex)
                title_lbl.configure(bg=bg_hex, fg=c["selected_text" if is_sel else "text"])
                sub_lbl.configure(bg=bg_hex, fg=fg_sub)
                if badge_widget and badge_widget._pbg != bg_hex:
                    badge_widget._pbg = bg_hex
                    badge_widget._measure_and_draw()
            if sub_lbl.cget("text") != sub:
                sub_lbl.configure(text=sub)

        for h, chip in self._height_chips.items():
            available = h in res.compatible_heights
            selected = (self.height_pref == h) if self.height_pref else bool(self.selected and self.selected.height == h)
            chip.set_state(
                selected=bool(selected), disabled=not available,
                tooltip=res.disabled_reasons.get(("height", h), ""),
            )

        for fval, chip in self._fps_chips.items():
            if fval == 0:
                chip.set_state(selected=(self.fps_pref == 0), disabled=False, tooltip="")
            else:
                chip.set_state(
                    selected=(self.fps_pref == fval),
                    disabled=(fval not in res.compatible_fps),
                    tooltip=res.disabled_reasons.get(("fps", fval), ""),
                )

        for cname, chip in self._codec_chips.items():
            available = cname == "Авто" or cname in res.compatible_codecs
            tip = CODEC_INFO.get(cname, cname) if available else res.disabled_reasons.get(("codec", cname), f"{cname} недоступен")
            chip.set_state(selected=(self.codec_pref == cname), disabled=not available, tooltip=tip)

        active_codec = track_codec_name(self.selected.track) if (self.codec_pref == "Авто" and self.selected) else self.codec_pref
        if self._codec_hint_lbl:
            self._codec_hint_lbl.configure(text=CODEC_INFO.get(active_codec, ""))

        for cont, chip in self._container_chips.items():
            available = cont == "Авто" or cont in res.compatible_containers
            chip.set_state(
                selected=(self.container_pref == cont),
                disabled=not available,
                tooltip=res.disabled_reasons.get(("container", cont), ""),
            )

        want_audio = "audio" if self.mode == "video_audio" else "mute"
        if self._audio_slot and self._audio_slot_kind != want_audio:
            self.wipe(self._audio_slot)
            self._audio_slot_kind = want_audio
            if self.mode == "video_audio":
                a_select = ModernSelect(
                    self._audio_slot, d, self.audio_label,
                    values=tuple(self.audio_option_map),
                    width=26, command=lambda _v: self._on_audio_track_change(),
                )
                a_select.pack(fill="x")
            else:
                StatusBadge(self._audio_slot, d, "Видео будет сохранено без звука", "warning", icon="volume_x").pack(anchor="w")

        if self._fallback_box:
            if res.fallback_note:
                self._fallback_lbl.configure(text=res.fallback_note)
                if not self._fallback_box.winfo_manager():
                    self._fallback_box.pack(fill="x", pady=(d.s(12), 0))
            else:
                self._fallback_box.pack_forget()

        if self.settings.advanced and self._adv_count_badge:
            self._adv_count_badge.set(text=str(len(res.paired_choices)))
            self._adv_chevron.configure(
                image=d.icon("chevron_up" if self.advanced_open else "chevron_down", 16, "text_secondary"),
            )
            self._sync_advanced_table(res)

    def apply_preset(self, preset_id):
        params = preset_parameters(self.preview, preset_id, self.settings, mode=self.mode)
        self.height_pref = params["height"]
        self.fps_pref = params["fps"]
        self.codec_pref = params["codec"]
        self.container_pref = params["container"]
        self.bitrate_pref = params["bitrate"]
        self.bitrate_label.set(self._bitrate_label_for(self.bitrate_pref))
        self.active_preset = preset_id
        self._render_mode_content()
        self.update_summary()

    def _chip_box(self, parent):
        d = self.design
        box = d.frame(parent, "card")
        box.pack(fill="x", pady=(d.s(4), d.s(10)))
        return box

    def _layout_chips(self, chips, columns=4):
        d = self.design
        for idx, widget in enumerate(chips):
            r, col = divmod(idx, columns)
            widget.grid(row=r, column=col, sticky="w", padx=(0, d.s(6)), pady=(0, d.s(6)))

    def _render_parameters_panel(self, res):
        d = self.design
        panel = d.card(self.mode_content, surface="card", padx=16, pady=14)
        panel.pack(fill="x", pady=(0, d.s(12)))
        cols = d.frame(panel, "card")
        cols.pack(fill="x")
        cols.columnconfigure(0, weight=1, uniform="pcol")
        cols.columnconfigure(1, weight=1, uniform="pcol")

        left = d.frame(cols, "card")
        left.grid(row=0, column=0, sticky="new", padx=(0, d.s(12)))
        right = d.frame(cols, "card")
        right.grid(row=0, column=1, sticky="new", padx=(d.s(12), 0))

        # Left column: Quality, FPS, Bitrate
        d.text(left, "Качество", role="body_bold").pack(anchor="w")
        h_box = self._chip_box(left)
        heights_shown = sorted(set(STANDARD_HEIGHTS) | set(res.all_heights), reverse=True)
        h_chips = []
        for h in heights_shown:
            chip = Chip(h_box, d, f"{h}p", command=lambda v=h: self._set_param(height=v))
            self._height_chips[h] = chip
            h_chips.append(chip)
        self._layout_chips(h_chips, columns=4)

        if res.all_fps:
            d.text(left, "Частота кадров", role="body_bold").pack(anchor="w")
            f_box = self._chip_box(left)
            fps_chips = [Chip(f_box, d, "Авто", command=lambda: self._set_param(fps=0))]
            self._fps_chips[0] = fps_chips[0]
            for fval in res.all_fps:
                c_fps = Chip(f_box, d, f"{fval} к/с", command=lambda v=fval: self._set_param(fps=v))
                self._fps_chips[fval] = c_fps
                fps_chips.append(c_fps)
            self._layout_chips(fps_chips, columns=4)

        d.text(left, "Макс. битрейт видео", role="body_bold").pack(anchor="w", pady=(0, d.s(4)))
        b_select = ModernSelect(
            left, d, self.bitrate_label,
            values=[label for label, _ in BITRATE_PRESETS],
            width=22, command=self._on_bitrate_change,
        )
        b_select.pack(fill="x")
        d.text(left, "Фильтр готовых форматов без перекодирования", role="micro", color="muted").pack(
            anchor="w", pady=(d.s(4), 0),
        )

        # Right column: Codec, Container, Audio
        d.text(right, "Кодек", role="body_bold").pack(anchor="w")
        c_box = self._chip_box(right)
        codec_list = ["Авто"] + sorted(
            set(res.all_codecs) | {"H.264", "VP9", "AV1"},
            key=lambda x: ("H.264", "VP9", "AV1", "H.265").index(x) if x in ("H.264", "VP9", "AV1", "H.265") else 99,
        )
        c_chips = []
        for cname in codec_list:
            c_chip = Chip(c_box, d, cname, command=lambda v=cname: self._set_param(codec=v))
            self._codec_chips[cname] = c_chip
            c_chips.append(c_chip)
        self._layout_chips(c_chips, columns=4)
        self._codec_hint_lbl = d.text(right, "", role="micro", color="text_secondary")
        self._codec_hint_lbl.pack(anchor="w", pady=(0, d.s(10)))

        d.text(right, "Контейнер", role="body_bold").pack(anchor="w")
        cont_box = self._chip_box(right)
        cont_list = ["Авто"] + list(res.all_containers)
        cont_chips = []
        for cont in cont_list:
            c_cont = Chip(cont_box, d, cont, command=lambda v=cont: self._set_param(container=v))
            self._container_chips[cont] = c_cont
            cont_chips.append(c_cont)
        self._layout_chips(cont_chips, columns=4)

        d.text(right, "Звук", role="body_bold").pack(anchor="w", pady=(0, d.s(4)))
        self._audio_slot = d.frame(right, "card")
        self._audio_slot.pack(fill="x")
        self._audio_slot_kind = None

        self._fallback_box = d.frame(panel, "warning_bg", border=True, padx=d.s(12), pady=d.s(8))
        self._fallback_box.configure(highlightbackground=d.c["warning_border"])
        tk.Label(self._fallback_box, image=d.icon("info", 15, "warning"), bg=d.c["warning_bg"], bd=0).pack(
            side="left", padx=(0, d.s(8)),
        )
        self._fallback_lbl = d.text(self._fallback_box, "", role="secondary", color="warning", wraplength=d.s(660))
        self._fallback_lbl.pack(side="left", fill="x", expand=True)

    def _set_param(self, *, height=None, fps=None, codec=None, container=None):
        if height is not None:
            self.height_pref = height
        if fps is not None:
            self.fps_pref = fps
        if codec is not None:
            self.codec_pref = codec
        if container is not None:
            self.container_pref = container
        self.active_preset = None
        self._render_mode_content()
        self.update_summary()

    def _on_bitrate_change(self, label):
        for text, val in BITRATE_PRESETS:
            if text == label:
                self.bitrate_pref = val
                break
        self.active_preset = None
        self._render_mode_content()
        self.update_summary()

    def _on_audio_track_change(self):
        self._render_mode_content()
        self.update_summary()

    def _compute_audio_options(self):
        available = [t for t in self.preview.tracks if t.audio != "none" and t.video == "none"]
        selected_audio = next((t for t in available if t.key == self.picked_audio()), None)
        options = []
        has_opus = any(t.audio.startswith("opus") for t in available)
        presets = [
            ("m4a", "Лучшее качество · M4A", "Оригинальная дорожка без перекодирования"),
            ("mp3", "Универсальный · MP3 128 кбит/с", "Подходит для любых телефонов и плееров"),
            ("opus", "Компактный · Opus", "Высокое качество при меньшем размере"),
        ]
        for value, title, subtitle in presets:
            if value == "opus" and not self.settings.advanced and not has_opus:
                continue
            tracks = [t for t in available if (t.container == "m4a" if value in {"m4a", "mp3"} else t.audio.startswith("opus"))]
            track = selected_audio or max(tracks or available, key=audio_rank, default=None)
            size = self.preview.duration * 16_000 if value == "mp3" else (track.size if track else 0)
            options.append((value, title, subtitle, size, track))
        if not any(self.audio_kind == key for key, *_ in options):
            self.audio_kind = "m4a"
        self.options = options
        return options

    def _render_audio_mode(self):
        d = self.design
        self._audio_cards = {}
        options = self._compute_audio_options()
        for value, title, subtitle, size, _track in options:
            card = d.card(self.mode_content, surface="card", border="border", padx=16, pady=12, shadow=True)
            card.pack(fill="x", pady=(0, d.s(8)))
            left = d.frame(card, "card")
            left.pack(side="left", fill="x", expand=True)
            title_lbl = d.text(left, title, role="card_title")
            title_lbl.pack(anchor="w")
            sub_lbl = d.text(left, subtitle, role="secondary", color="text_secondary")
            sub_lbl.pack(anchor="w", pady=(d.s(2), 0))
            right = d.frame(card, "card")
            right.pack(side="right", padx=(d.s(12), 0))
            size_lbl = d.text(right, format_size(size), role="body_bold", color="primary")
            size_lbl.pack(side="left")
            chk_lbl = tk.Label(right, image=d.icon("check", 16, "primary"), bg=d.c["card"], bd=0)
            self._audio_cards[value] = (card, left, right, title_lbl, sub_lbl, size_lbl, chk_lbl)

            def bind_card(w, v=value):
                w.configure(cursor="hand2")
                w.bind("<Button-1>", lambda _e: self.select_audio(v))
                for ch in w.winfo_children():
                    bind_card(ch, v)

            bind_card(card)

        panel = d.card(self.mode_content, surface="card", padx=16, pady=12)
        panel.pack(fill="x", pady=(d.s(4), 0))
        row = d.frame(panel, "card")
        row.pack(fill="x")
        d.text(row, "Звуковая дорожка / язык", role="body_bold").pack(side="left", padx=(0, d.s(12)))
        ModernSelect(
            row, d, self.audio_label, values=tuple(self.audio_option_map),
            width=32, command=lambda _v: self._on_audio_option_change(),
        ).pack(side="right", fill="x", expand=True)
        self._sync_audio_mode()

    def _sync_audio_mode(self):
        d = self.design
        c = d.c
        options = self._compute_audio_options()
        px, py = d.s(16), d.s(12)
        for value, _title, _subtitle, size, _track in options:
            if value not in self._audio_cards:
                continue
            card, left, right, title_lbl, sub_lbl, size_lbl, chk_lbl = self._audio_cards[value]
            is_sel = self.audio_kind == value
            sname, bg_hex, sh_px = d.card_style(
                surface="accent_soft" if is_sel else "card",
                border="primary" if is_sel else "border",
                parent_bg=c["bg"], radius=RADIUS["card"], shadow=not is_sel,
            )
            card.configure(style=sname, padding=(px, py, px, py + sh_px))
            card._surface_bg = bg_hex
            for fr in (left, right):
                fr.configure(bg=bg_hex)
                fr._surface_bg = bg_hex
            title_lbl.configure(bg=bg_hex, fg=c["selected_text" if is_sel else "text"])
            sub_lbl.configure(bg=bg_hex)
            size_lbl.configure(text=format_size(size), bg=bg_hex, fg=c["selected_text" if is_sel else "primary"])
            if is_sel:
                chk_lbl.configure(bg=bg_hex)
                if not chk_lbl.winfo_manager():
                    chk_lbl.pack(side="left", padx=(d.s(8), 0))
            else:
                chk_lbl.pack_forget()

    def _on_audio_option_change(self):
        self._last_format_sig = None
        self._sync_audio_mode()
        self.update_summary()

    def select_audio(self, kind):
        self.audio_kind = kind
        self._last_format_sig = None
        self._sync_audio_mode()
        self.update_summary()

    def _format_table_note(self, track, result):
        if self.mode == "video_only" or (track.audio == "none" and result.audio_track is None):
            return "Без звука"
        if track.compatible and result.container == "mp4":
            return "Универсальный"
        name = track_codec_name(track)
        if name == "AV1":
            return "Экономичный (AV1)"
        if name == "VP9":
            return "Высокое качество (VP9)"
        return f"Контейнер {result.container.upper()}"

    def toggle_advanced(self):
        self.advanced_open = not self.advanced_open
        self._last_format_sig = None
        if self._built_content_mode == "video" and self._adv_chevron and self._adv_chevron.winfo_exists():
            res = self.resolution or self._resolve()
            self._adv_chevron.configure(
                image=self.design.icon("chevron_up" if self.advanced_open else "chevron_down", 16, "text_secondary"),
            )
            self._sync_advanced_table(res)
        else:
            self.render_tab()

    def _render_advanced_block(self, res):
        d = self.design
        wrap = d.card(self.mode_content, surface="card", padx=14, pady=12)
        wrap.pack(fill="x")

        header = d.frame(wrap, "card")
        header.pack(fill="x")
        tk.Label(header, image=d.icon("sliders", 15, "primary"), bg=d.c["card"], bd=0).pack(
            side="left", padx=(0, d.s(8)),
        )
        d.text(header, "Все форматы (для опытных)", role="body_bold").pack(side="left")
        self._adv_count_badge = StatusBadge(header, d, str(len(res.paired_choices)), "neutral")
        self._adv_count_badge.pack(side="left", padx=(d.s(8), 0))
        self._adv_chevron = tk.Label(
            header,
            image=d.icon("chevron_up" if self.advanced_open else "chevron_down", 16, "text_secondary"),
            bg=d.c["card"], bd=0,
        )
        self._adv_chevron.pack(side="right")

        def bind_hdr(w):
            w.configure(cursor="hand2")
            w.bind("<Button-1>", lambda _e: self.toggle_advanced())
            for ch in w.winfo_children():
                bind_hdr(ch)

        bind_hdr(header)
        self._adv_table_host = d.frame(wrap, "card")

    def _sync_advanced_table(self, res):
        d = self.design
        if not self._adv_table_host or not self._adv_table_host.winfo_exists():
            return
        if not self.advanced_open:
            self._adv_table_host.pack_forget()
            self.raw_tree = None
            return

        if not self._adv_table_host.winfo_manager():
            self._adv_table_host.pack(fill="x", pady=(d.s(12), 0))

        formats = res.paired_choices
        sig = (self.mode, tuple((r.track.key, r.size) for r in formats))
        if not self.raw_tree or not self.raw_tree.winfo_exists() or sig != self._adv_table_sig:
            self._adv_table_sig = sig
            self.wipe(self._adv_table_host)
            if not formats:
                d.text(self._adv_table_host, "Нет форматов для отображения.", role="secondary", color="warning").pack(anchor="w")
                self.raw_choices = {}
                self.raw_tree = None
                return

            tree = self.raw_tree = ttk.Treeview(
                self._adv_table_host, columns=("quality", "fps", "format", "note", "size"),
                show="headings", height=min(8, len(formats)), selectmode="browse",
            )
            for column, heading, width in (
                ("quality", "Качество", d.s(110)),
                ("fps", "FPS", d.s(78)),
                ("format", "Формат", d.s(145)),
                ("note", "Примечание", d.s(250)),
                ("size", "Размер", d.s(110)),
            ):
                tree.heading(column, text=heading)
                tree.column(column, width=width, minwidth=width // 2, stretch=column == "note")
            bar = ThinScrollbar(self._adv_table_host, d, tree.yview, bg="card")
            tree.configure(yscrollcommand=bar.set)
            tree.pack(side="left", fill="both", expand=True)
            bar.pack(side="right", fill="y", padx=(d.s(6), 0))
            bar.bind("<MouseWheel>", lambda e, t=tree: t.yview_scroll(-1 if e.delta > 0 else 1, "units") or "break")

            self.raw_choices = {}
            for result in formats:
                track = result.track
                self.raw_choices[track.key] = result
                q_str = f"{track.height}p"
                fps_str = f"{track.fps:g} к/с" if track.fps else "—"
                f_str = f"{result.container.upper()} · {track_codec_name(track)}"
                n_str = self._format_table_note(track, result)
                tree.insert("", "end", iid=track.key, values=(q_str, fps_str, f_str, n_str, format_size(result.size)))

            def activate(_):
                if self._table_syncing:
                    return
                if selection := tree.selection():
                    if self.selected and selection[0] == self.selected.track.key:
                        return
                    chosen = self.raw_choices[selection[0]]
                    self.select_video(chosen, from_raw=True)

            tree.bind("<<TreeviewSelect>>", activate)

        if self.raw_tree and self.selected and self.selected.track.key in self.raw_choices:
            if not self.raw_tree.selection() or self.raw_tree.selection()[0] != self.selected.track.key:
                self._table_syncing = True
                self.raw_tree.selection_set(self.selected.track.key)
                self.raw_tree.see(self.selected.track.key)
                self.raw_tree.after_idle(lambda: setattr(self, "_table_syncing", False))

    def select_video(self, choice, from_raw=False):
        self.selected = choice
        self.height_pref = choice.height
        self.fps_pref = round(choice.track.fps) if choice.track.fps else 0
        self.codec_pref = track_codec_name(choice.track)
        self.container_pref = choice.container.upper() if choice.container else "Авто"
        self.active_preset = None
        if self._built_content_mode == "video":
            self._render_mode_content(preserve_choice=choice if from_raw else None)
            self.update_summary()
        else:
            self.render_tab()

    def render_save_tab(self, container=None):
        d = self.design
        host = container or self.tab_body
        save_panel = d.card(host, surface="card", padx=16, pady=14)
        save_panel.pack(fill="x")
        d.text(save_panel, "Файл и папка", role="card_title").pack(anchor="w", pady=(0, d.s(10)))
        d.text(save_panel, "Имя файла (необязательно)", role="secondary", color="text_secondary").pack(
            anchor="w", pady=(0, d.s(4)),
        )
        d.entry(save_panel, self.file_name, placeholder="Оставьте пустым — возьмётся название видео").pack(fill="x")

        d.text(save_panel, "Папка сохранения", role="body_bold").pack(anchor="w", pady=(d.s(14), d.s(4)))
        path_row = d.frame(save_panel, "card")
        path_row.pack(fill="x")
        self.folder_name = d.text(
            path_row, self.folder.get() or self.settings.folder,
            role="secondary", color="text_secondary", wraplength=d.s(500),
        )
        self.folder_name.pack(side="left", fill="x", expand=True)
        d.button(path_row, "Выбрать папку", self.pick_folder, kind="secondary", icon="folder_open").pack(side="right")

        if self.preview.tracks or self.all_subtitles:
            extra_panel = d.card(host, surface="card", padx=16, pady=14)
            extra_panel.pack(fill="x", pady=(d.s(12), 0))
            d.text(extra_panel, "Обложка и субтитры", role="card_title").pack(anchor="w", pady=(0, d.s(10)))
            if self.preview.tracks:
                d.check(extra_panel, "Встроить обложку в файл", self.thumb).pack(anchor="w", pady=(0, d.s(6)))
                d.check(extra_panel, "Сохранить обложку отдельной картинкой", self.cover).pack(anchor="w")
            if self.all_subtitles:
                d.text(extra_panel, "Субтитры", role="body_bold").pack(anchor="w", pady=(d.s(12), d.s(6)))
                d.entry(extra_panel, self.sub_search, icon="search", placeholder="Поиск языка субтитров…").pack(
                    fill="x", pady=(0, d.s(8)),
                )
                list_wrap = d.frame(extra_panel, "input", border=True, padx=d.s(4), pady=d.s(4))
                list_wrap.pack(fill="x")
                self.sub_list = tk.Listbox(
                    list_wrap, height=min(6, len(self.all_subtitles)),
                    exportselection=False, selectmode=tk.MULTIPLE,
                    bg=d.c["input"], fg=d.c["text"], selectbackground=d.c["accent_soft"],
                    selectforeground=d.c["selected_text"], font=d.font_role("body"),
                    bd=0, highlightthickness=0, relief="flat",
                )
                sub_bar = ThinScrollbar(list_wrap, d, self.sub_list.yview, bg="input")
                self.sub_list.configure(yscrollcommand=sub_bar.set)
                self.sub_list.pack(side="left", fill="both", expand=True)
                sub_bar.pack(side="right", fill="y", padx=(d.s(4), 0))
                sub_bar.bind("<MouseWheel>", lambda e, lb=self.sub_list: lb.yview_scroll(-1 if e.delta > 0 else 1, "units") or "break")
                self.sub_list.bind("<<ListboxSelect>>", lambda _: self.remember_subtitles())
                self._refresh_subtitles(save_first=False)
            else:
                self.sub_list = None

    def _refresh_subtitles(self, save_first=True):
        if not self.sub_list or not self.sub_list.winfo_exists():
            return
        if save_first:
            self.remember_subtitles()
        query = self.sub_search.get().strip().casefold()
        self.sub_list.delete(0, tk.END)
        visible = []
        for key in self.all_subtitles:
            text = subtitle_display(key, self.preview.subtitles[key])
            if not query or query in text.casefold():
                visible.append(key)
                self.sub_list.insert(tk.END, text)
        self.allowed_subtitles = visible
        for idx, key in enumerate(visible):
            if key in self.sub_selection:
                self.sub_list.selection_set(idx)

    def update_summary(self):
        if self.mode == "audio":
            options = self._compute_audio_options()
            _val, title, subtitle, size, _track = next(row for row in options if row[0] == self.audio_kind)
            size_txt = f" · {format_size(size)}" if size else ""
            self.footer_title.configure(text=f"Только звук · {title}{size_txt}")
            self.footer_text.configure(text=subtitle)
            self.action.configure(state=tk.NORMAL, text="Скачать" + size_txt)
        elif self.selected:
            choice = self.selected
            fps_txt = f" · {choice.track.fps:g} к/с" if choice.track.fps else ""
            no_sound = self.mode == "video_only" or (choice.track.audio == "none" and choice.audio_track is None)
            sound_part = "без звука" if no_sound else "+ звук"
            size_txt = f" · {format_size(choice.size)}" if choice.size else ""
            self.footer_title.configure(
                text=f"{choice.height}p{fps_txt} · {choice.container.upper()} ({track_codec_name(choice.track)}) {sound_part}{size_txt}"
            )
            if self.mode == "video_only":
                hint = "Видео будет сохранено без звука"
            elif choice.track.compatible and choice.container == "mp4":
                hint = "Подходит для всех устройств"
            else:
                hint = "Может потребоваться современный плеер"
            self.footer_text.configure(text=hint)
            self.action.configure(state=tk.NORMAL, text="Скачать" + size_txt)
        else:
            self.footer_title.configure(text="Формат не выбран")
            hint = "Сервис вернул только видео без звука" if (
                any(t.height and t.video != "none" for t in self.preview.tracks)
                and all(t.audio == "none" for t in self.preview.tracks)
            ) else "Выберите другой параметр качества или кодек"
            self.footer_text.configure(text=hint)
            self.action.configure(state=tk.DISABLED, text="Скачать")

    def file_options(self, parent):
        d = self.design
        panel = d.card(parent, surface="card", padx=16, pady=14)
        panel.pack(fill="x", pady=(d.s(12), 0))
        d.text(panel, "Файлы", role="card_title").pack(anchor="w", pady=(0, d.s(8)))
        d.entry(panel, self.file_name, placeholder="Имя файла (необязательно)").pack(fill="x")
        row = d.frame(panel, "card")
        row.pack(fill="x", pady=(d.s(10), 0))
        self.folder_name = d.text(
            row, self.folder.get() or self.settings.folder,
            role="secondary", color="text_secondary", wraplength=d.s(460),
        )
        self.folder_name.pack(side="left", fill="x", expand=True)
        d.button(row, "Выбрать папку", self.pick_folder, kind="secondary", icon="folder_open").pack(side="right")

    def remember_subtitles(self):
        if not self.sub_list or not self.sub_list.winfo_exists():
            return
        selected_visible = {self.allowed_subtitles[index] for index in self.sub_list.curselection()}
        self.sub_selection = (self.sub_selection - set(self.allowed_subtitles)) | selected_visible

    def pick_folder(self):
        value = filedialog.askdirectory(parent=self.window, initialdir=self.folder.get() or self.settings.folder)
        if value:
            self.folder.set(value)
            if hasattr(self, "folder_name") and self.folder_name.winfo_exists():
                self.folder_name.configure(text=value)

    def submit(self):
        preview = self.preview
        if not preview:
            return
        request = Request(preview.url, title=preview.title, filename=self.file_name.get().strip(),
                          folder=self.folder.get() or self.settings.folder, preview_image=preview.thumbnail)
        if is_playlist(preview.url):
            request.playlist = True
            request.audio = "m4a" if self.playlist_audio.get() else ""
            request.max_height = self.settings.youtube_quality if self.settings.platform_quality else self.settings.quality
            request.bitrate = self.settings.bitrate
        elif preview.media:
            request.indices = tuple(i for i, value in enumerate(self.media_vars) if value.get())
            if not request.indices:
                return
            request.media = [preview.media[i] for i in request.indices]
        else:
            if self.settings.advanced:
                request.thumbnail = self.thumb.get()
                request.cover = self.cover.get()
                if self.sub_list and self.sub_list.winfo_exists():
                    self.remember_subtitles()
                request.subtitles = tuple(key for key in self.all_subtitles if key in self.sub_selection)
                request.automatic_subs = any(not preview.subtitles[key] for key in request.subtitles)
            if self.mode == "audio":
                options = self._compute_audio_options()
                value, _, _, size, audio = next(row for row in options if row[0] == self.audio_kind)
                request.audio, request.size = value, size
                if audio:
                    request.selector = audio.key
                    request.streams = streams_for_audio(audio)
                if self.settings.remember:
                    self.settings.last_audio = self.audio_kind
            elif self.selected:
                request.selector, request.container = self.selected.selector, self.selected.container
                request.size = self.selected.size
                request.streams = streams_for_choice(self.selected)
                if self.settings.remember:
                    self.settings.last_height = self.selected.height
                    self.settings.last_audio = ""
                    self.settings.last_format = self.selected.track.key
            else:
                return
            if self.settings.remember:
                self.app.save_settings()
        self.app.add_job(request)
        self.close()


def two_line_title(value, width, measure):
    value = " ".join(value.split())[:750]
    if measure(value) <= width:
        return value
    first = fitting_prefix(value, width, measure)
    boundary = value[:first].rfind(" ")
    if boundary >= first // 2:
        first = boundary
    rest = value[first:].strip()
    if measure(rest) > width:
        second = fitting_prefix(rest, width - measure("…"), measure)
        rest = rest[:second].rstrip() + "…"
    return value[:first].rstrip() + "\n" + rest


def fitting_prefix(value, width, measure):
    low, high = 1, len(value)
    while low < high:
        middle = (low + high + 1) // 2
        if measure(value[:middle]) <= width:
            low = middle
        else:
            high = middle - 1
    return low
