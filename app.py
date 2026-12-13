import ctypes
from dataclasses import replace
from datetime import datetime
import json
from pathlib import Path
from queue import Empty, SimpleQueue
import os
import shutil
import subprocess
import sys
import threading
import time
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
import traceback
import webbrowser

from PIL import Image, ImageTk

from choice import ChoiceWindow
from engine import APP_DATA, ROOT, Control, Stopped, error_message, file_preview, image_preview, redact, transfer, update_engine
from model import Request, extract_links, format_size, is_playlist, source_for
from storage import Job, Store, wifi_connected, write_json
from theme import apply_titlebar_theme
from updater import (
    APP_VERSION, RELEASES_URL, can_self_update, check_app_update,
    download_and_stage_update, launch_windows_updater,
)
from widgets import (
    Design, GradientProgress, ModernEntry, ModernTextBox, ScrollArea,
    SegmentedControl, StatusBadge, ToggleSwitch, apply_window_icon,
    attach_text_helpers, clock, compact, media_type, rounded_thumbnail,
)


PAGES = ("Загрузки", "История", "Настройки", "Диагностика")
ENGINE_CHECK_SECONDS = 24 * 3600
ENGINE_RECHECK_MS = 6 * 3600 * 1000
NAV_ICONS = {"Загрузки": "download", "История": "clock", "Настройки": "sliders", "Диагностика": "activity"}
PLATFORM_TONE = {"YouTube": ("yt", "youtube"), "TikTok": ("tt", "tiktok"), "Instagram": ("ig", "instagram")}
STATE_TONE = {
    "queued": "info", "running": "accent", "paused": "warning", "interrupted": "warning",
    "failed": "error", "done": "success", "stopping": "warning", "canceled": "neutral",
}
QUALITY = {"144p": 144, "240p": 240, "360p": 360, "480p": 480,
           "720p (по умолчанию)": 720, "1080p": 1080, "1440p": 1440, "2160p · 4K": 2160,
           "4320p · 8K": 4320, "Максимум": 0}
BITRATES = {"Без ограничения": 0, "До 1 Мбит/с": 1000, "До 2 Мбит/с": 2000, "До 4 Мбит/с": 4000,
            "До 8 Мбит/с": 8000, "До 16 Мбит/с": 16000}
STATE = {"queued": "В очереди", "running": "Скачивание", "paused": "Пауза", "interrupted": "Загрузка прервана",
         "failed": "Ошибка", "done": "Готово", "stopping": "Останавливаю…", "canceled": "Отменено"}


def format_eta(seconds):
    seconds = max(0, int(seconds))
    if seconds < 60:
        return f"~{max(1, seconds)} с"
    minutes, secs = divmod(seconds, 60)
    if minutes < 60:
        return f"~{minutes} мин {secs:02d} с"
    hours, mins = divmod(minutes, 60)
    return f"~{hours} ч {mins:02d} мин"


def configure_windows():
    if os.name != "nt":
        return
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Skachay.Windows.App")
    except (AttributeError, OSError):
        pass
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except (AttributeError, OSError):
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except (AttributeError, OSError):
            pass


class App:
    def __init__(self, root, directory=APP_DATA):
        self.root = root
        self.directory = directory
        self.directory.mkdir(parents=True, exist_ok=True)
        self.store = Store(directory)
        self.design = Design(root, self.store.settings)
        self.events = SimpleQueue()
        self.bg_slots = threading.Semaphore(8)
        self.transfers = {}
        self.stop_states = {}
        self.preview_errors = {}
        self.choice = None
        self.toast_window = None
        self.page = "Загрузки"
        self.link_text = ""
        self.link_status = ""
        self.rows = {}
        self.thumb_cache = {}
        self._row_thumbs = []
        self._history_thumbs = []
        self.history_paths = {}
        self.shell = None
        self.page_host = None
        self.nav_buttons = {}
        self.page_frames = {}
        self.page_scrolls = {}
        self._shell_sig = None
        self._settings_sig = None
        self._history_sig = None
        self._queue_dirty = False
        self.submit_btn = None
        self.wifi = True
        self.next_wifi_check = 0
        self.engine_busy = False
        self.update_status = ""
        self.update_control = None
        self.app_update_info = None
        self.app_update_busy = False
        self.app_update_status = ""
        self.app_update_control = None
        self.update_pill = None
        self.template_save_id = None
        self.closing = False
        self.history_filter = tk.StringVar(value="Все")
        self.history_search = tk.StringVar()
        self.history_search.trace_add("write", self.history_update)
        self.setting_vars = []
        d = self.design
        self.root.title("Скачай")
        sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
        width, height = min(d.s(1140), sw - d.s(58)), min(d.s(780), sh - d.s(90))
        self.root.geometry(f"{width}x{height}+{max(0, (sw-width)//2)}+{max(0, (sh-height)//2-d.s(16))}")
        self.root.minsize(min(d.s(780), width), min(d.s(600), height))
        self.brand = Image.open(ROOT / "assets" / "skachay.png").convert("RGBA")
        apply_window_icon(root, ROOT / "assets" / "skachay.ico", self.brand, apply_default=True)
        self.root.update_idletasks()
        apply_titlebar_theme(self.root, d.c, d.is_dark)
        root.protocol("WM_DELETE_WINDOW", self.close)
        root.bind_all("<MouseWheel>", self.wheel, add="+")
        root.bind("<Control-l>", self.focus_link)
        root.bind("<Control-Return>", self.submit_key)
        attach_text_helpers(root, self.design, self.focus_link)
        self.open_page(self.page)
        self.root.after(85, self.tick)
        if not os.environ.get("SKACHAY_NO_UPDATE_CHECK"):
            self.root.after(2800, lambda: self.check_app_updates(silent=True))
            self.root.after(9000, self.auto_update_engine)

    def _load_thumb(self, key, loader, size, radius, callback):
        cache_key = (key, size, radius)
        if cache_key in self.thumb_cache:
            callback(self.thumb_cache[cache_key])
            return

        def run_load():
            img = loader()
            return rounded_thumbnail(img, size, radius=radius) if img else None

        def done(rounded):
            if rounded is not None:
                if len(self.thumb_cache) >= 64:
                    oldest = next(iter(self.thumb_cache))
                    self.thumb_cache.pop(oldest, None)
                self.thumb_cache[cache_key] = rounded
                callback(rounded)

        self.background(run_load, done)

    def background(self, operation, success, failure=None):
        def run():
            with self.bg_slots:
                try:
                    value = operation()
                except Stopped:
                    return
                except Exception as error:
                    message, detail = error_message(error)
                    if failure:
                        self.events.put((failure, (message, detail)))
                    return
                self.events.put((success, (value,)))
        threading.Thread(target=run, daemon=True, name="skachay-bg").start()

    def check_inbox(self):
        inbox = self.directory / "inbox.json"
        if not inbox.is_file():
            return
        try:
            payload = json.loads(inbox.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            payload = {}
        try:
            inbox.unlink(missing_ok=True)
        except OSError:
            pass
        self.bring_to_front()
        urls = [u for u in (payload.get("urls") or []) if isinstance(u, str)]
        if not urls:
            return
        if self.choice:
            self.choice.close()
        if self.page != "Загрузки":
            self.open_page("Загрузки")
        self.link.delete("1.0", "end")
        self.link.insert("1.0", "\n".join(urls))
        if payload.get("quick") and not any(is_playlist(url) for url in urls):
            self.queue_urls(urls)
        else:
            self.accept()

    def bring_to_front(self):
        try:
            self.root.deiconify()
            self.root.lift()
            self.root.attributes("-topmost", True)
            self.root.after(80, lambda: self.root.winfo_exists() and self.root.attributes("-topmost", False))
            self.root.focus_force()
        except tk.TclError:
            pass

    def tick(self):
        for _ in range(240):
            try:
                callback, args = self.events.get_nowait()
            except Empty:
                break
            # One failing handler must not end this loop: it also starts queued downloads and draws their progress.
            try:
                callback(*args)
            except Exception:
                traceback.print_exc()
        if not self.closing:
            self.check_inbox()
        self.start_ready()
        if self.page == "Загрузки":
            self.render_progress()
        if self.page == "Диагностика" and getattr(self, "diag_text", None):
            self.refresh_diagnostics()
        if self.closing and not self.transfers:
            self.root.destroy()
        else:
            self.root.after(100, self.tick)

    def wheel(self, event):
        if isinstance(event.widget, str):
            return None
        if isinstance(event.widget, (tk.Listbox, ttk.Treeview)):
            return None
        window = event.widget.winfo_toplevel()
        scroll = (self.choice.scroll if self.choice and window == self.choice.window
                  else getattr(self, "scroll", None) if window == self.root else None)
        if scroll is None:
            return None
        current = event.widget
        while current:
            if current == scroll:
                result = scroll.scroll_here(event)
                if isinstance(event.widget, ttk.Combobox):
                    return "break"
                return result
            current = getattr(current, "master", None)
        return None

    def focus_link(self, _event=None):
        if self.choice:
            return "break"
        self.open_page("Загрузки")
        self.link.focus_set()
        return "break"

    def submit_key(self, _event=None):
        if self.page == "Загрузки" and not self.choice:
            self.accept()
        return "break"

    def brand_image(self, size):
        return ImageTk.PhotoImage(self.brand.resize((size, size), Image.Resampling.LANCZOS), master=self.root)

    def _build_shell(self):
        if getattr(self, "link", None) and self.link.winfo_exists():
            self.link_text = self.link.get("1.0", "end-1c")
        if self.shell and self.shell.winfo_exists():
            self.shell.destroy()
        self.nav_buttons = {}
        self.page_frames = {}
        self.page_scrolls = {}
        self._history_sig = None
        self._settings_sig = None
        self._queue_dirty = False
        self.submit_btn = None

        d = self.design
        apply_titlebar_theme(self.root, d.c, d.is_dark)

        container = self.shell = d.frame(self.root)
        container.pack(fill="both", expand=True)

        sidebar = d.frame(container, "side", padx=d.s(14), pady=d.s(18), width=d.s(224))
        sidebar.pack(side="left", fill="y")
        sidebar.pack_propagate(False)

        logo = d.frame(sidebar, "side", padx=d.s(6), pady=d.s(2))
        logo.pack(fill="x", pady=(0, d.s(22)))
        self.logo = self.brand_image(d.s(38))
        d.text(logo, "", image=self.logo).pack(side="left")
        logo_meta = d.frame(logo, "side")
        logo_meta.pack(side="left", padx=(d.s(12), 0))
        d.text(logo_meta, "Скачай", role="section").pack(anchor="w")
        d.text(logo_meta, "Загрузчик медиа", role="micro", color="muted").pack(anchor="w")

        for title in PAGES:
            button = d.button(
                sidebar, title, lambda value=title: self.open_page(value),
                kind="nav", icon=NAV_ICONS[title], anchor="w", active=(title == self.page),
            )
            button.pack(fill="x", pady=(0, d.s(6)))
            self.nav_buttons[title] = button

        d.text(sidebar, "Windows 11", role="micro", color="muted").pack(
            side="bottom", anchor="w", padx=d.s(12), pady=(d.s(6), 0),
        )
        d.button(
            sidebar, "Папка загрузок", self.open_folder,
            kind="nav", icon="folder", anchor="w",
        ).pack(side="bottom", fill="x")
        self.update_pill = d.button(
            sidebar, "Доступно обновление", self._open_app_update_section,
            kind="selected", icon="download", anchor="w",
        )
        d.frame(sidebar, "border", height=1).pack(side="bottom", fill="x", pady=(0, d.s(10)))
        self._refresh_update_pill()

        d.frame(container, "border", width=1).pack(side="left", fill="y")

        host = self.page_host = d.frame(container)
        host.pack(side="left", fill="both", expand=True)
        host.columnconfigure(0, weight=1)
        host.rowconfigure(0, weight=1)
        self._shell_sig = (d.theme_key, d.large)

    def _ensure_page(self, page):
        if page in self.page_frames:
            return
        d = self.design
        main = d.frame(self.page_host, padx=d.s(28), pady=d.s(22))
        main.grid(row=0, column=0, sticky="nsew")
        self.page_frames[page] = main

        heading = d.frame(main)
        heading.pack(fill="x", pady=(0, d.s(16)))
        d.text(heading, page, role="page").pack(side="left")

        if page == "Загрузки":
            self.head_status = d.text(heading, "", role="secondary", color="muted")
            self.head_status.pack(side="right", anchor="s", pady=(0, d.s(4)))
            self.build_downloads(main)
            self.page_scrolls[page] = self.scroll
        elif page == "История":
            self.build_history(main)
            self.page_scrolls[page] = self.scroll
        else:
            scroll = ScrollArea(main, d)
            scroll.pack(fill="both", expand=True)
            self.scroll = scroll
            self.page_scrolls[page] = scroll
            content = d.frame(scroll.body, padx=d.s(2), pady=d.s(2))
            content.pack(fill="x")
            if page == "Настройки":
                s = self.store.settings
                self._settings_sig = (s.advanced, s.platform_quality)
                self.build_settings(content)
            else:
                self.build_diagnostics(content)

    def open_page(self, page):
        if self.choice:
            self.choice.close()
        d = self.design
        s = self.store.settings
        shell_sig = (d.theme_key, d.large)
        if self.shell is None or not self.shell.winfo_exists() or self._shell_sig != shell_sig:
            self.page = page
            self._build_shell()

        if page == "Настройки" and self._settings_sig != (s.advanced, s.platform_quality):
            if old := self.page_frames.pop("Настройки", None):
                old.destroy()
            self.page_scrolls.pop("Настройки", None)

        self.page = page
        self._ensure_page(page)

        for title, button in self.nav_buttons.items():
            button.configure(active=(title == page))

        self.scroll = self.page_scrolls.get(page)
        self.page_frames[page].tkraise()

        if page == "Загрузки":
            if self.submit_btn and self.submit_btn.winfo_exists():
                want = "Открыть ссылку" if s.share_mode == "choose" else "Скачать"
                if self.submit_btn.cget("text") != want:
                    self.submit_btn.configure(text=want)
            if self._queue_dirty:
                self._queue_dirty = False
                self.render_queue()
            else:
                self.render_progress()
        elif page == "История":
            self.history_update()
        elif page == "Диагностика":
            self.refresh_diagnostics()

    def build_downloads(self, main):
        d = self.design
        form = d.card(main, surface="card", padx=20, pady=16)
        form.pack(fill="x", pady=(0, d.s(18)))

        box = d.frame(form, "card")
        box.pack(fill="x")
        d.text(box, "Ссылка на видео или фото", role="section").pack(side="left")
        platforms = d.frame(box, "card")
        platforms.pack(side="right")
        for idx, name in enumerate(("YouTube", "TikTok", "Instagram")):
            tone, icon_name = PLATFORM_TONE[name]
            StatusBadge(platforms, d, name, tone, icon=icon_name).pack(
                side="left", padx=(0 if idx == 0 else d.s(6), 0),
            )

        self.link = ModernTextBox(
            form, d, icon="link",
            placeholder="Вставьте ссылку на YouTube, TikTok или Instagram…", height=2,
        )
        self.link.pack(fill="x", pady=(d.s(12), d.s(12)))
        if self.link_text:
            self.link.insert("1.0", self.link_text)
        self.link.bind("<Return>", self.link_enter)

        controls = d.frame(form, "card")
        controls.pack(fill="x")
        d.button(controls, "Вставить", self.paste, kind="secondary", icon="clipboard").pack(side="left")
        d.button(controls, "Очистить", self.clear, kind="ghost", icon="x").pack(side="left", padx=(d.s(8), 0))
        title = "Открыть ссылку" if self.store.settings.share_mode == "choose" else "Скачать"
        self.submit_btn = d.button(controls, title, self.accept, kind="primary", icon="arrow_right")
        self.submit_btn.pack(side="right")

        self.status = d.text(form, self.link_status, role="secondary", color="warning", wraplength=d.s(640))
        if self.link_status:
            self.status.pack(anchor="w", pady=(d.s(8), 0))

        queue_header = d.frame(main)
        queue_header.pack(fill="x", pady=(0, d.s(10)))
        d.text(queue_header, "Очередь загрузок", role="section").pack(side="left")
        self.queue_count = d.text(queue_header, "", role="secondary", color="muted")
        self.queue_count.pack(side="right", anchor="s")

        self.scroll = ScrollArea(main, d)
        self.scroll.pack(fill="both", expand=True)
        self.queue_body = self.scroll.body
        self.render_queue()

    def link_enter(self, event):
        if event.state & 1:
            return None
        self.accept()
        return "break"

    def paste(self):
        try:
            value = self.root.clipboard_get()
        except tk.TclError:
            self.set_status("Буфер обмена пуст.")
            return
        self.link.delete("1.0", "end")
        self.link.insert("1.0", value[:50_000])
        self.link.focus_set()
        self.set_status("")

    def clear(self):
        self.link.delete("1.0", "end")
        self.set_status("")
        self.link.focus_set()

    def set_status(self, message):
        d = self.design
        self.link_status = message
        if hasattr(self, "status") and self.status.winfo_exists():
            self.status.configure(text=message)
            if message:
                self.status.pack(anchor="w", pady=(d.s(8), 0))
            else:
                self.status.pack_forget()

    def accept(self):
        if self.choice or self.closing:
            return
        if self.engine_busy:
            self.set_status("Идёт обновление движка yt-dlp. Дождитесь завершения.")
            return
        urls = extract_links(self.link.get("1.0", "end-1c"))
        if not urls:
            self.set_status("Вставьте ссылку, начинающуюся с https://.")
            self.link.focus_set()
            return
        self.set_status("")
        if len(urls) > 1:
            selected = [url for url in urls if not is_playlist(url)]
            playlists = len(urls) - len(selected)
            if not selected:
                self.open_choice(urls[0])
                return
            extra = f"\nПлейлистов пропущено: {playlists}. Откройте их по одному." if playlists else ""
            if messagebox.askyesno("Пакетная загрузка",
                                   f"Добавить ссылок в очередь: {len(selected)}?\n"
                                   f"Качество берётся из настроек.{extra}", parent=self.root):
                self.queue_urls(selected)
        elif self.store.settings.share_mode == "choose" or is_playlist(urls[0]):
            self.open_choice(urls[0])
        else:
            self.queue_urls(urls)

    def open_choice(self, url):
        if self.engine_busy:
            self.set_status("Идёт обновление движка yt-dlp. Дождитесь завершения.")
            return
        if not self.choice:
            self.choice = ChoiceWindow(self, url)

    def queue_urls(self, urls, choice=None):
        settings = self.store.settings
        for url in urls:
            height = settings.youtube_quality if settings.platform_quality and source_for(url) == "YouTube" else settings.quality
            self.add_job(Request(url, folder=settings.folder, filename=settings.filename,
                                 max_height=height, bitrate=settings.bitrate), batch=len(urls) > 1)
        if choice:
            choice.close()

    def save(self):
        try:
            self.store.save()
        except OSError as error:
            self.set_status("Не удалось сохранить состояние очереди. " + compact(str(error), 100))

    def save_settings(self):
        try:
            self.store.save_settings()
        except OSError as error:
            messagebox.showerror("Настройки", str(error), parent=self.root)

    def add_job(self, request, batch=False):
        duplicate = next((job for job in self.store.jobs if job.request.url == request.url
                          and job.request.selector == request.selector and job.request.audio == request.audio
                          and job.request.indices == request.indices and job.request.filename == request.filename
                          and job.request.folder == request.folder
                          and job.request.subtitles == request.subtitles and job.request.cover == request.cover
                          and job.request.thumbnail == request.thumbnail
                          and job.request.max_height == request.max_height and job.request.bitrate == request.bitrate
                          and job.state in {"queued", "running", "stopping", "done"}
                          and (job.state != "done" or any(Path(file).is_file() for file in job.files))), None)
        if duplicate and (batch or not messagebox.askyesno(
                "Уже в списке", "Эта загрузка уже есть в списке. Добавить ещё раз?", parent=self.root)):
            return
        job = Job(request)
        self.store.jobs.append(job)
        self.save()
        self.set_status("")
        self.queue_changed()
        if not batch and self.store.settings.notifications:
            self.toast("В очереди", job.title, job=job)

    def start_ready(self):
        if self.closing or self.engine_busy:
            return
        settings = self.store.settings
        if settings.wifi_only and time.monotonic() >= self.next_wifi_check:
            self.next_wifi_check = time.monotonic() + 3
            self.wifi = wifi_connected()
        available = settings.parallel - len(self.transfers)
        if available <= 0:
            return
        for job in (item for item in self.store.jobs if item.state == "queued"):
            if settings.wifi_only and not self.wifi:
                if job.phase != "Ожидание Wi-Fi":
                    job.phase = "Ожидание Wi-Fi"
                continue
            self.start_job(job)
            available -= 1
            if available <= 0:
                break

    def start_job(self, job):
        job.state, job.phase, job.started = "running", "Подготовка ссылки…", time.time()
        job.current = job.total = job.speed = job.first_bytes = 0
        job.error = job.detail = ""
        control = Control()
        self.transfers[job.key] = control
        config = replace(self.store.settings)
        request = replace(job.request)
        work = self.directory / "staging" / job.key
        self.save()
        self.queue_changed()

        def progress(phase, current, total, speed):
            self.events.put((self.progress, (job, phase, current, total, speed)))

        def metadata(title, cover):
            self.events.put((self.update_metadata, (job, title, cover)))

        def run():
            try:
                paths, size = transfer(request, config, work, control, progress, self.directory, metadata)
                result = ("done", paths, size)
            except Stopped:
                result = ("stopped",)
            except Exception as error:
                result = ("failed", *error_message(error))
            self.events.put((self.finish_job, (job, result)))

        threading.Thread(target=run, daemon=True, name="skachay-job").start()

    def update_metadata(self, job, title, cover):
        job.request.title = title
        job.request.preview_image = cover
        self.queue_changed()

    def progress(self, job, phase, current, total, speed):
        if job.state != "running":
            return
        job.phase = phase
        if current:
            if not job.first_bytes:
                job.first_bytes = time.time()
            job.current, job.total, job.speed = current, total, speed

    def finish_job(self, job, result):
        self.transfers.pop(job.key, None)
        desired = self.stop_states.pop(job.key, "interrupted")
        job.ended = time.time()
        job.state = result[0]
        if job.state == "done":
            job.files, job.total = result[1], result[2]
            job.current = job.total
            if self.store.settings.notifications and not self.closing:
                self.toast("Готово · нажмите, чтобы открыть", job.title, job=job)
        elif job.state == "stopped":
            job.state = desired
            if desired == "canceled":
                self.remove_stage(job)
        else:
            job.error, job.detail = result[1:]
        job.phase = STATE[job.state]
        self.save()
        self.queue_changed()

    def pause_or_resume(self, job):
        if job.state in {"running", "queued"}:
            self.stop_job(job, "paused")
        elif job.state in {"paused", "failed", "interrupted", "canceled"}:
            job.state, job.phase, job.error, job.detail = "queued", "В очереди", "", ""
            self.save()
            self.queue_changed()

    def stop_job(self, job, desired="canceled"):
        if control := self.transfers.get(job.key):
            job.state, job.phase = "stopping", STATE["stopping"]
            self.stop_states[job.key] = desired
            control.stop()
        else:
            job.state, job.phase = desired, STATE[desired]
            if desired == "canceled":
                self.remove_stage(job)
        self.save()
        self.queue_changed()

    def remove_stage(self, job):
        shutil.rmtree(self.directory / "staging" / job.key, ignore_errors=True)

    def remove_job(self, job):
        self.remove_stage(job)
        if job in self.store.jobs:
            self.store.jobs.remove(job)
        self.save()
        self.queue_changed()

    def queue_changed(self):
        if self.page == "Загрузки":
            self._queue_dirty = False
            self.render_queue()
        else:
            self._queue_dirty = True
        self._history_sig = None
        if self.page == "История":
            self.history_update(force=True)

    def render_queue(self):
        dl_scroll = self.page_scrolls.get("Загрузки") or self.scroll
        scroll_position = dl_scroll.canvas.yview()[0]
        d = self.design
        for child in self.queue_body.winfo_children():
            child.destroy()
        self.rows = {}
        self._row_thumbs.clear()
        jobs = [job for job in reversed(self.store.jobs) if job.state != "done"]

        if not jobs:
            empty = d.card(self.queue_body, surface="card", padx=24, pady=32)
            empty.pack(fill="x", pady=(0, d.s(6)))
            center = d.frame(empty, "card")
            center.pack(anchor="center")
            pill = d.frame(center, "accent_soft", padx=d.s(14), pady=d.s(12))
            pill.pack(pady=(0, d.s(12)))
            tk.Label(pill, image=d.icon("download", 24, "accent_start"), bg=d.c["accent_soft"], bd=0).pack()
            title_lbl = d.text(center, "Очередь загрузок пуста", role="section")
            title_lbl.configure(anchor="center", justify="center")
            title_lbl.pack()
            hint_lbl = d.text(
                center,
                "Вставьте ссылку выше или нажмите Ctrl+L — поддерживаются видео, плейлисты, аудио и фото.",
                role="secondary", color="text_secondary", wraplength=d.s(460),
            )
            hint_lbl.configure(anchor="center", justify="center")
            hint_lbl.pack(pady=(d.s(6), d.s(14)))
            d.button(center, "Вставить из буфера", self.paste, kind="secondary", icon="clipboard").pack()
            self.queue_count.configure(text="")
            self.render_progress()
            return

        tw, th = d.s(96), d.s(54)
        for job in jobs:
            card = d.card(self.queue_body, surface="card", padx=16, pady=14)
            card.pack(fill="x", pady=(0, d.s(10)), padx=(0, d.s(2)))
            row = d.frame(card, "card")
            row.pack(fill="x")

            src = source_for(job.request.url)
            tone, icon_name = PLATFORM_TONE.get(src, ("neutral", "globe"))

            thumb_wrap = d.frame(row, "raised", width=tw, height=th)
            thumb_wrap.pack(side="left", anchor="n", padx=(0, d.s(14)))
            thumb_wrap.pack_propagate(False)
            thumb_lbl = tk.Label(
                thumb_wrap, image=d.icon(icon_name, 22, "accent_start"),
                bg=d.c["raised"], bd=0,
            )
            thumb_lbl.pack(fill="both", expand=True)
            if job.request.preview_image:
                def apply_q_thumb(rounded, target=thumb_lbl):
                    if target.winfo_exists():
                        photo = ImageTk.PhotoImage(rounded, master=self.root)
                        target.image = photo
                        self._row_thumbs.append(photo)
                        target.configure(image=photo)

                self._load_thumb(
                    ("q", job.request.preview_image),
                    lambda url=job.request.preview_image, sz=(tw, th): image_preview(url, sz),
                    (tw, th), 8, apply_q_thumb,
                )

            mid = d.frame(row, "card")
            mid.pack(side="left", fill="both", expand=True)

            top = d.frame(mid, "card")
            top.pack(fill="x")
            d.text(top, compact(job.title, 62), role="body_bold", wraplength=d.s(390)).pack(side="left", anchor="w")
            badges = d.frame(top, "card")
            badges.pack(side="right", padx=(d.s(8), 0))
            StatusBadge(badges, d, src, tone, icon=icon_name).pack(side="left")
            state_badge = StatusBadge(
                badges, d, STATE.get(job.state, job.phase),
                STATE_TONE.get(job.state, "neutral"),
            )
            state_badge.pack(side="left", padx=(d.s(6), 0))

            bar = None
            if job.state in {"running", "paused", "stopping", "queued"}:
                bar = GradientProgress(mid, d, mode="determinate", height=7)
                bar.pack(fill="x", pady=(d.s(8), d.s(6)))

            status = d.text(
                mid, job.error or job.phase, role="secondary",
                color="error" if job.state == "failed" else "text_secondary",
                wraplength=d.s(490),
            )
            status.pack(anchor="w", pady=(0 if bar else d.s(6), 0))

            actions = d.frame(row, "card")
            actions.pack(side="right", anchor="n", padx=(d.s(12), 0))
            if job.state in {"running", "queued", "paused", "failed", "interrupted", "canceled"}:
                if job.state in {"running", "queued"}:
                    btn_icon, btn_tip = "pause", "Пауза"
                elif job.state == "paused":
                    btn_icon, btn_tip = "play", "Продолжить"
                else:
                    btn_icon, btn_tip = "refresh", "Повторить"
                d.button(
                    actions, "", lambda value=job: self.pause_or_resume(value),
                    kind="icon", icon=btn_icon, tooltip=btn_tip,
                ).pack(side="left")

                if job.state in {"running", "queued", "paused"}:
                    d.button(
                        actions, "", lambda value=job: self.stop_job(value),
                        kind="icon", icon="x", tooltip="Отменить",
                    ).pack(side="left", padx=(d.s(6), 0))
                else:
                    if job.state in {"failed", "interrupted"}:
                        d.button(
                            actions, "", lambda value=job: self.open_choice(value.request.url),
                            kind="icon", icon="sliders", tooltip="Выбрать другой формат",
                        ).pack(side="left", padx=(d.s(6), 0))
                    d.button(
                        actions, "", lambda value=job: self.remove_job(value),
                        kind="icon", icon="trash", tooltip="Убрать из списка",
                    ).pack(side="left", padx=(d.s(6), 0))

            d.button(
                actions, "", self.open_folder,
                kind="icon", icon="folder_open", tooltip="Открыть папку загрузок",
            ).pack(side="left", padx=(d.s(6), 0))

            self.rows[job.key] = (status, bar, state_badge)

        self.queue_count.configure(text=f"{len(jobs)} в списке")
        self.render_progress()
        if scroll_position:
            dl_scroll.canvas.after_idle(
                lambda: dl_scroll.canvas.yview_moveto(scroll_position)
                if self.queue_body.winfo_exists() else None
            )

    def render_progress(self):
        active = len(self.transfers)
        self.head_status.configure(text=f"Активных загрузок · {active}" if active else "")
        for job in self.store.jobs:
            if job.key not in self.rows:
                continue
            status, bar, state_badge = self.rows[job.key]
            text = job.error or job.phase
            if job.state == "running" and job.phase in {"Скачивание", "Подготовка ссылки…"}:
                data = []
                if job.total and not job.request.playlist and job.current <= job.total:
                    pct = min(99, round(job.current / job.total * 100))
                    data.append(f"{pct}% · {format_size(job.current, False)} / {format_size(job.total, False)}")
                elif job.current:
                    data.append(format_size(job.current, False))
                if job.speed:
                    data.append(format_size(job.speed, False) + "/с")
                if job.speed and job.total > job.current and not job.request.playlist:
                    data.append("осталось " + format_eta((job.total - job.current) / job.speed))
                if data:
                    text = f"{job.phase} · " + " · ".join(data)
            if status.cget("text") != text:
                status.configure(text=text)
            state_label = STATE.get(job.state, job.phase)
            state_tone = STATE_TONE.get(job.state, "neutral")
            if state_badge._text != state_label or state_badge._tone != state_tone:
                state_badge.set(text=state_label, tone=state_tone)
            if bar:
                if job.state == "running" and not job.total:
                    if bar._mode != "indeterminate":
                        bar.start()
                else:
                    value = min(99, 100 * job.current / job.total) if job.total else 0
                    if job.phase in {"Обработка файла", "Сохраняю файл…"}:
                        value = 99
                    if bar._mode == "indeterminate":
                        bar.stop()
                        bar.configure(mode="determinate", value=value)
                    else:
                        bar.configure(value=value)

    def toast(self, status, title, job=None):
        if self.toast_window:
            self.toast_window.destroy()
        d = self.design
        pop = self.toast_window = tk.Toplevel(self.root)
        pop.overrideredirect(True)
        pop.attributes("-topmost", True)
        pop.configure(bg=d.c["bg"])
        width, height = d.s(410), d.s(92)
        x = max(0, self.root.winfo_screenwidth() - width - d.s(24))
        y = max(0, self.root.winfo_screenheight() - height - d.s(62))
        pop.geometry(f"{width}x{height}+{x}+{y}")

        card = d.card(pop, surface="raised", border="accent", padx=14, pady=12)
        card.pack(fill="both", expand=True)

        icon = tk.Label(card, bg=d.c["raised"], bd=0)
        icon.image = self.brand_image(d.s(42))
        icon.configure(image=icon.image)
        icon.pack(side="left", padx=(0, d.s(13)))

        centre = d.frame(card, "raised")
        centre.pack(side="left", fill="both", expand=True)
        status_color = "success" if job and job.state == "done" else "accent_start"
        line = d.text(centre, status, role="secondary_bold", color=status_color)
        line.pack(fill="x", pady=(d.s(1), d.s(3)))
        name = d.text(centre, compact(title, 44), role="secondary", color="text", wraplength=d.s(265))
        name.pack(fill="x")

        d.button(card, "", lambda: self.dismiss_toast(pop), kind="icon", icon="x").pack(side="right", anchor="n")

        if job and job.state == "done":
            for target in (icon, centre, line, name, card):
                try:
                    target.configure(cursor="hand2")
                except tk.TclError:
                    pass
                target.bind("<Button-1>", lambda _, item=job: self.open_saved(item))

        if job and (job.request.preview_image or job.files):
            thumb_size = (d.s(54), d.s(54))

            def load_image():
                if job.state == "done":
                    return file_preview(job.files, thumb_size) or image_preview(job.request.preview_image, thumb_size)
                return image_preview(job.request.preview_image, thumb_size)

            def thumbnail(image):
                if image and pop.winfo_exists():
                    rounded = rounded_thumbnail(image, thumb_size, radius=8)
                    icon.image = ImageTk.PhotoImage(rounded, master=self.root)
                    icon.configure(image=icon.image)

            self.background(load_image, thumbnail)
        self.root.after(4800, lambda: self.dismiss_toast(pop))

    def dismiss_toast(self, pop):
        if self.toast_window == pop:
            self.toast_window = None
            pop.destroy()

    def open_saved(self, job):
        for file in job.files:
            if Path(file).is_file():
                self.launch_file(file)
                return
        messagebox.showinfo("Скачай", "Файл больше не находится в папке загрузок.", parent=self.root)

    def launch_file(self, path):
        try:
            os.startfile(path)
        except OSError as error:
            messagebox.showerror("Скачай", str(error), parent=self.root)

    def open_folder(self):
        folder = Path(self.store.settings.folder).expanduser()
        try:
            folder.mkdir(parents=True, exist_ok=True)
        except OSError as error:
            messagebox.showerror("Папка загрузок", str(error), parent=self.root)
            return
        self.launch_file(folder)

    def _on_history_filter(self, category):
        self.history_filter.set(category)
        self.history_update()

    def build_history(self, main):
        d = self.design
        self.scroll = None

        filters = d.frame(main)
        filters.pack(fill="x", pady=(0, d.s(14)))
        ModernEntry(
            filters, d, variable=self.history_search, icon="search",
            placeholder="Поиск по названию или площадке…",
        ).pack(side="left", fill="x", expand=True)

        categories = ("Все", "Видео", "Аудио", "Фото", "Субтитры")
        SegmentedControl(
            filters, d, [(cat, cat) for cat in categories],
            selected_key=self.history_filter.get(),
            command=self._on_history_filter,
        ).pack(side="right", padx=(d.s(12), 0))

        self.scroll = ScrollArea(main, d)
        self.scroll.pack(fill="both", expand=True)
        self.history_body = self.scroll.body

        self.history_hint = d.text(main, "", role="secondary", color="muted")
        self.history_hint.pack(anchor="w", pady=(d.s(10), 0))
        self.history_update()

    def history_update(self, *_args, force=False):
        if self.page != "История" or not hasattr(self, "history_body") or not self.history_body.winfo_exists():
            return
        query = self.history_search.get().strip().casefold()
        category = self.history_filter.get()
        done_jobs = tuple((job.key, tuple(job.files)) for job in self.store.jobs if job.state == "done")
        sig = (query, category, done_jobs)
        if not force and sig == self._history_sig:
            return
        self._history_sig = sig

        d = self.design
        for child in self.history_body.winfo_children():
            child.destroy()
        self._history_thumbs.clear()
        self.history_paths = {}

        entries = []
        for job in reversed(self.store.jobs):
            if job.state != "done":
                continue
            for index, file in enumerate(job.files):
                path = Path(file)
                source, kind = source_for(job.request.url), media_type(path)
                if (query and query not in f"{path.name} {job.title} {source}".casefold()) or category not in {"Все", kind}:
                    continue
                key = f"{job.key}.{index}"
                self.history_paths[key] = (path, job)
                entries.append((key, path, job, source, kind))

        if not entries:
            empty = d.card(self.history_body, surface="card", padx=24, pady=32)
            empty.pack(fill="x", pady=(0, d.s(6)))
            center = d.frame(empty, "card")
            center.pack(anchor="center")
            pill = d.frame(center, "raised", padx=d.s(14), pady=d.s(12))
            pill.pack(pady=(0, d.s(12)))
            tk.Label(pill, image=d.icon("clock" if not query else "search", 24, "muted"), bg=d.c["raised"], bd=0).pack()
            msg = "Ничего не найдено по запросу" if (query or category != "Все") else "История загрузок пока пуста"
            t = d.text(center, msg, role="section")
            t.configure(anchor="center")
            t.pack()
            sub = d.text(
                center,
                "Попробуйте изменить поисковый запрос или выбрать другую категорию."
                if (query or category != "Все") else "Завершённые загрузки будут автоматически появляться здесь.",
                role="secondary", color="text_secondary",
            )
            sub.configure(anchor="center")
            sub.pack(pady=(d.s(6), 0))
            self.history_hint.configure(text=msg)
            return

        tw, th = d.s(80), d.s(46)
        kind_icon = {"Видео": "film", "Аудио": "music", "Фото": "image", "Субтитры": "subtitles"}

        for key, path, job, source, kind in entries:
            card = d.card(self.history_body, surface="card", padx=14, pady=12)
            card.pack(fill="x", pady=(0, d.s(8)), padx=(0, d.s(2)))
            row = d.frame(card, "card")
            row.pack(fill="x")

            thumb_wrap = d.frame(row, "raised", width=tw, height=th)
            thumb_wrap.pack(side="left", padx=(0, d.s(14)))
            thumb_wrap.pack_propagate(False)
            thumb_lbl = tk.Label(
                thumb_wrap, image=d.icon(kind_icon.get(kind, "film"), 20, "accent_start"),
                bg=d.c["raised"], bd=0,
            )
            thumb_lbl.pack(fill="both", expand=True)

            if path.is_file() or job.request.preview_image:
                def load_h_thumb(p=path, url=job.request.preview_image, sz=(tw, th)):
                    if p.is_file():
                        img = file_preview([str(p)], sz)
                        if img:
                            return img
                    return image_preview(url, sz) if url else None

                def apply_h_thumb(rounded, target=thumb_lbl):
                    if target.winfo_exists():
                        photo = ImageTk.PhotoImage(rounded, master=self.root)
                        target.image = photo
                        self._history_thumbs.append(photo)
                        target.configure(image=photo)

                self._load_thumb(("h", str(path), job.request.preview_image), load_h_thumb, (tw, th), 8, apply_h_thumb)

            info = d.frame(row, "card")
            info.pack(side="left", fill="x", expand=True)
            title_lbl = d.text(info, compact(path.name, 64), role="body_bold", wraplength=d.s(420))
            title_lbl.pack(anchor="w")
            title_lbl.configure(cursor="hand2")
            title_lbl.bind("<Double-Button-1>", lambda _e, p=path, j=job: self.history_item_action("open", p, j))

            meta = d.frame(info, "card")
            meta.pack(fill="x", pady=(d.s(5), 0))
            tone, icon_name = PLATFORM_TONE.get(source, ("neutral", "globe"))
            StatusBadge(meta, d, source, tone, icon=icon_name).pack(side="left")
            StatusBadge(meta, d, kind, "neutral", icon=kind_icon.get(kind)).pack(side="left", padx=(d.s(6), 0))

            size_val = 0
            try:
                if path.is_file():
                    size_val = path.stat().st_size
            except OSError:
                pass
            if not size_val and job.total and len(job.files) == 1:
                size_val = job.total
            meta_parts = []
            if size_val:
                meta_parts.append(format_size(size_val, False))
            meta_parts.append(datetime.fromtimestamp(job.ended or job.created).strftime("%d.%m %H:%M"))
            d.text(meta, " · ".join(meta_parts), role="secondary", color="muted").pack(
                side="left", padx=(d.s(10), 0),
            )

            actions = d.frame(row, "card")
            actions.pack(side="right", padx=(d.s(12), 0))
            d.button(
                actions, "Открыть", lambda p=path, j=job: self.history_item_action("open", p, j),
                kind="secondary", icon="play",
            ).pack(side="left")
            d.button(
                actions, "", lambda p=path, j=job: self.history_item_action("folder", p, j),
                kind="icon", icon="folder_open", tooltip="Показать в папке",
            ).pack(side="left", padx=(d.s(6), 0))
            d.button(
                actions, "", lambda j=job: self.redownload_job(j),
                kind="icon", icon="refresh", tooltip="Скачать снова",
            ).pack(side="left", padx=(d.s(6), 0))
            d.button(
                actions, "", lambda p=path, j=job: self.history_item_action("remove", p, j),
                kind="icon", icon="trash", tooltip="Убрать из истории",
            ).pack(side="left", padx=(d.s(6), 0))

        self.history_hint.configure(text=f"Файлов: {len(self.history_paths)}")

    def redownload_job(self, job):
        self.open_page("Загрузки")
        self.link.delete("1.0", "end")
        self.link.insert("1.0", job.request.url)
        self.accept()

    def history_item_action(self, action, file_path, job):
        if action == "open":
            if not file_path.is_file():
                messagebox.showinfo("Скачай", "Файл больше не находится в папке загрузок.", parent=self.root)
                return
            self.launch_file(file_path)
        elif action == "folder":
            resolved = file_path.resolve()
            try:
                if resolved.exists():
                    subprocess.Popen(f'explorer.exe /select,"{resolved}"')
                elif resolved.parent.is_dir():
                    self.launch_file(resolved.parent)
                else:
                    messagebox.showinfo("Скачай", "Файл больше не находится в папке загрузок.", parent=self.root)
            except OSError as error:
                messagebox.showerror("Скачай", str(error), parent=self.root)
        elif action == "copy":
            self.root.clipboard_clear()
            self.root.clipboard_append(str(file_path))
            if hasattr(self, "history_hint") and self.history_hint.winfo_exists():
                self.history_hint.configure(text="Путь скопирован")
        elif action == "remove":
            if messagebox.askyesno("История", "Убрать выбранную запись из истории?", parent=self.root):
                if str(file_path) in job.files:
                    job.files.remove(str(file_path))
                if not job.files and job in self.store.jobs:
                    self.store.jobs.remove(job)
                self.save()
                self.history_update(force=True)

    def history_action(self, action, key=None):
        if key and key in self.history_paths:
            path, job = self.history_paths[key]
            self.history_item_action(action, path, job)
        elif self.history_paths:
            path, job = next(iter(self.history_paths.values()))
            self.history_item_action(action, path, job)

    def setting_card(self, parent, title):
        d = self.design
        panel = d.card(parent, surface="card", padx=20, pady=16)
        panel.pack(fill="x", pady=(0, d.s(14)))
        d.text(panel, title, role="section").pack(anchor="w", pady=(0, d.s(10)))
        panel._row_count = 0
        return panel

    def _setting_divider(self, parent):
        if getattr(parent, "_row_count", 0) > 0:
            self.design.frame(parent, "border", height=1).pack(fill="x", pady=self.design.s(10))
        parent._row_count = getattr(parent, "_row_count", 0) + 1

    def combo_setting(self, parent, title, attr, mapping, redraw=False, desc=""):
        self._setting_divider(parent)
        self.setting_vars.append(variable := tk.StringVar())
        settings = self.store.settings
        current = getattr(settings, attr)
        preferred = next((label for label, value in mapping.items() if value == current), next(iter(mapping)))
        variable.set(preferred)
        d = self.design
        row = d.frame(parent, "card")
        row.pack(fill="x")
        left = d.frame(row, "card")
        left.pack(side="left", fill="x", expand=True, padx=(0, d.s(16)))
        d.text(left, title, role="body_bold").pack(anchor="w")
        if desc:
            d.text(left, desc, role="secondary", color="text_secondary", wraplength=d.s(420)).pack(
                anchor="w", pady=(d.s(2), 0),
            )
        control = d.combo(row, variable, tuple(mapping), width=23)
        control.pack(side="right")

        def change(_):
            setattr(settings, attr, mapping[variable.get()])
            self.save_settings()
            if attr == "share_mode" and self.submit_btn and self.submit_btn.winfo_exists():
                self.submit_btn.configure(text="Открыть ссылку" if settings.share_mode == "choose" else "Скачать")
            if redraw:
                if attr in {"theme", "large"}:
                    d.apply(settings)
                self.open_page("Настройки")
        control.bind("<<ComboboxSelected>>", change)

    def check_setting(self, parent, title, attr, redraw=False, desc=""):
        self._setting_divider(parent)
        d = self.design
        settings = self.store.settings
        self.setting_vars.append(variable := tk.BooleanVar(value=getattr(settings, attr)))

        def change():
            setattr(settings, attr, variable.get())
            self.save_settings()
            if redraw:
                if attr in {"theme", "large"}:
                    d.apply(settings)
                self.open_page("Настройки")

        row = d.frame(parent, "card")
        row.pack(fill="x")
        left = d.frame(row, "card")
        left.pack(side="left", fill="x", expand=True, padx=(0, d.s(16)))
        title_lbl = d.text(left, title, role="body_bold")
        title_lbl.pack(anchor="w")
        if desc:
            d.text(left, desc, role="secondary", color="text_secondary", wraplength=d.s(440)).pack(
                anchor="w", pady=(d.s(2), 0),
            )
        sw = ToggleSwitch(row, d, variable, command=change)
        sw.pack(side="right")
        title_lbl.configure(cursor="hand2")
        title_lbl.bind("<Button-1>", lambda _e: sw._toggle())

    def build_settings(self, content):
        d = self.design
        settings = self.store.settings
        self.setting_vars.clear()

        mode = self.setting_card(content, "Режим")
        self.combo_setting(
            mode, "Интерфейс", "advanced", {"Просто": False, "Для опытных": True}, True,
            desc="Показывать таблицу всех форматов, сетевые потоки и шаблон имени файла",
        )
        self.combo_setting(
            mode, "Обработка ссылки", "share_mode", {"Показать выбор": "choose", "Сразу скачивать": "auto"},
            desc="Открывать окно настройки формата или сразу запускать скачивание по умолчанию",
        )

        quality = self.setting_card(content, "Качество")
        self.combo_setting(
            quality, "Качество по умолчанию", "quality", QUALITY,
            desc="Базовое разрешение при автоматическом выборе и открытии видео",
        )
        self.check_setting(
            quality, "Запомнить выбор качества", "remember",
            desc="Подставлять последний выбранный формат в окне загрузки",
        )
        self.check_setting(
            quality, "Отдельное качество для YouTube", "platform_quality", True,
            desc="Использовать отдельное ограничение разрешения только для YouTube",
        )
        if settings.platform_quality:
            self.combo_setting(
                quality, "Качество YouTube", "youtube_quality", QUALITY,
                desc="Приоритетное разрешение для роликов с YouTube",
            )
        if settings.advanced:
            self.combo_setting(
                quality, "Максимальный битрейт видео", "bitrate", BITRATES,
                desc="Фильтрует готовые потоки по верхнему порогу без перекодирования",
            )
            network = self.setting_card(content, "Скачивание")
            self.combo_setting(
                network, "Параллельные загрузки", "parallel", {str(i): i for i in range(1, 5)},
                desc="Сколько файлов может скачиваться одновременно в очереди",
            )
            self.combo_setting(
                network, "Соединения на загрузку", "connections", {str(i): i for i in range(1, 25)},
                desc="Число параллельных потоков для ускорения скачивания файла",
            )
            self.combo_setting(
                network, "Повторов при ошибке", "retries", {str(i): i for i in range(6)},
                desc="Автоматические повторные попытки при сбое сети",
            )
            self.check_setting(
                network, "Только по Wi-Fi", "wifi_only",
                desc="Приостанавливать старт очереди при работе от сотовой сети или тарифицируемого подключения",
            )

        files = self.setting_card(content, "Файлы")
        self._setting_divider(files)
        row = d.frame(files, "card")
        row.pack(fill="x")
        left = d.frame(row, "card")
        left.pack(side="left", fill="x", expand=True, padx=(0, d.s(14)))
        d.text(left, "Папка сохранения", role="body_bold").pack(anchor="w")
        self.folder_label = d.text(left, settings.folder, role="secondary", color="text_secondary", wraplength=d.s(390))
        self.folder_label.pack(anchor="w", pady=(d.s(2), 0))
        d.button(row, "Выбрать папку", self.select_folder, kind="secondary", icon="folder_open").pack(side="right")

        if settings.advanced:
            self._setting_divider(files)
            self.setting_vars.append(template := tk.StringVar(value=settings.filename))
            d.text(files, "Шаблон имени файла", role="body_bold").pack(anchor="w")
            d.text(
                files, "{title} — название, {source} — источник",
                role="secondary", color="text_secondary",
            ).pack(anchor="w", pady=(d.s(2), d.s(8)))
            d.entry(files, template, placeholder="По умолчанию — оригинальное название").pack(fill="x")

            def set_template(*_):
                value = template.get().strip()[:120]
                if settings.filename != value:
                    settings.filename = value
                    if self.template_save_id:
                        self.root.after_cancel(self.template_save_id)
                    self.template_save_id = self.root.after(400, self.save_settings)

            template.trace_add("write", set_template)

            engine_card = self.setting_card(content, "Движок yt-dlp")
            self.combo_setting(
                engine_card, "Канал обновлений", "channel", {"Стабильный": "stable", "Тестовый": "nightly"},
                desc="Стабильные релизы или ночные сборки с ранними исправлениями площадок",
            )
            self._setting_divider(engine_card)
            upd_row = d.frame(engine_card, "card")
            upd_row.pack(fill="x")
            self.update_label = d.text(
                upd_row, self.update_status or "Обновление встроенного движка разбора ссылок",
                role="secondary", color="text_secondary", wraplength=d.s(410),
            )
            self.update_label.pack(side="left", fill="x", expand=True, padx=(0, d.s(12)))
            self.update_button = d.button(
                upd_row, "Обновить движок", self.update,
                kind="secondary", icon="refresh",
                state=tk.DISABLED if self.engine_busy else tk.NORMAL,
            )
            self.update_button.pack(side="right")

            memory = self.setting_card(content, "Память и история")
            mem_row = d.frame(memory, "card")
            mem_row.pack(fill="x")
            d.button(mem_row, "Очистить историю", self.clear_history, kind="secondary", icon="trash").pack(side="left")
            d.button(
                mem_row, "Очистить временные файлы", self.clear_cache,
                kind="secondary", icon="x",
            ).pack(side="left", padx=(d.s(10), 0))

        comfort = self.setting_card(content, "Удобство")
        self.combo_setting(
            comfort, "Тема оформления", "theme", {"Тёмная": "dark", "Светлая": "light"}, True,
            desc="Индиго-тёмная или светлая палитра интерфейса и шапки окна",
        )
        self.check_setting(
            comfort, "Крупный текст", "large", True,
            desc="Увеличивает размер шрифтов во всех окнах",
        )
        self.check_setting(
            comfort, "Показывать уведомления", "notifications",
            desc="Всплывающее окно в углу экрана при добавлении и завершении загрузки",
        )

        about = self.setting_card(content, "О приложении")
        about_row = d.frame(about, "card")
        about_row.pack(fill="x")
        about_left = d.frame(about_row, "card")
        about_left.pack(side="left", fill="x", expand=True, padx=(0, d.s(12)))
        d.text(about_left, f"Скачай {APP_VERSION} для Windows 11", role="body_bold").pack(anchor="w")
        status_txt = self.app_update_status or "Обновления проверяются через GitHub Releases"
        self.app_update_label = d.text(
            about_left, status_txt, role="secondary",
            color="primary" if self.app_update_info else "text_secondary",
            wraplength=d.s(390),
        )
        self.app_update_label.pack(anchor="w", pady=(d.s(2), 0))
        about_actions = d.frame(about_row, "card")
        about_actions.pack(side="right")
        self.app_update_btn = d.button(
            about_actions, "Проверить обновления", self._on_app_update_click,
            kind="secondary", icon="refresh",
            state=tk.DISABLED if self.app_update_busy else tk.NORMAL,
        )
        self.app_update_btn.pack(side="left")
        d.button(
            about_actions, "Диагностика", lambda: self.open_page("Диагностика"),
            kind="secondary", icon="activity",
        ).pack(side="left", padx=(d.s(8), 0))
        self._sync_app_update_ui()

    def _refresh_update_pill(self):
        pill = getattr(self, "update_pill", None)
        if not pill or not pill.winfo_exists():
            return
        if self.app_update_info:
            pill.configure(text=f"Обновить до {self.app_update_info.version}")
            if not pill.winfo_manager():
                pill.pack(side="bottom", fill="x", pady=(0, self.design.s(8)))
        else:
            pill.pack_forget()

    def _open_app_update_section(self):
        self.open_page("Настройки")
        if sc := self.page_scrolls.get("Настройки"):
            sc.canvas.after_idle(lambda: sc.canvas.yview_moveto(1.0) if sc.winfo_exists() else None)

    def _sync_app_update_ui(self):
        self._refresh_update_pill()
        lbl = getattr(self, "app_update_label", None)
        btn = getattr(self, "app_update_btn", None)
        if lbl and lbl.winfo_exists():
            if self.app_update_status:
                lbl.configure(text=self.app_update_status)
            elif self.app_update_info:
                lbl.configure(text=f"Доступна новая версия {self.app_update_info.version}", fg=self.design.c["primary"])
        if btn and btn.winfo_exists():
            if self.app_update_busy:
                btn.configure(state=tk.DISABLED, text="Загрузка…" if self.app_update_info else "Проверка…")
            elif self.app_update_info:
                btn.configure(state=tk.NORMAL, kind="primary", icon="download", text=f"Обновить до {self.app_update_info.version}")
            else:
                btn.configure(state=tk.NORMAL, kind="secondary", icon="refresh", text="Проверить обновления")

    def _on_app_update_click(self):
        if self.app_update_info:
            self.apply_app_update()
        else:
            self.check_app_updates(silent=False)

    def check_app_updates(self, silent=False):
        if self.app_update_busy or self.closing:
            return
        self.app_update_busy = True
        if not silent:
            self.app_update_status = "Проверяю наличие новой версии…"
            self._sync_app_update_ui()

        def ok(info):
            self.app_update_busy = False
            self.app_update_info = info
            if info:
                self.app_update_status = f"Доступна версия {info.version}"
                if not self.closing and self.store.settings.notifications:
                    self.toast("Доступно обновление", f"Скачай {info.version} готов к установке")
            else:
                self.app_update_status = "" if silent else f"У вас актуальная версия ({APP_VERSION})"
            self._sync_app_update_ui()

        def err(msg, detail):
            self.app_update_busy = False
            if not silent:
                self.app_update_status = msg or compact(detail, 90)
            self._sync_app_update_ui()

        self.background(lambda: check_app_update(APP_VERSION), ok, err)

    def apply_app_update(self):
        info = self.app_update_info
        if not info or self.app_update_busy:
            return
        if not can_self_update():
            webbrowser.open(info.release_url or RELEASES_URL)
            return
        if self.transfers and not messagebox.askyesno(
            "Обновление «Скачай»",
            f"Установить обновление до версии {info.version} сейчас? Активные загрузки будут поставлены на паузу и приложение перезапустится.",
            parent=self.root,
        ):
            return
        if self.choice:
            self.choice.close()

        self.app_update_busy = True
        ctrl = self.app_update_control = Control()
        self.app_update_status = "Скачиваю и проверяю обновление…"
        self._sync_app_update_ui()
        work_dir = self.directory / "app_update"

        def on_prog(done, total):
            if total > 0:
                pct = min(99, round(done * 100 / total))
                msg = f"Скачиваю {info.version} · {pct}% ({format_size(done, False)} / {format_size(total, False)})"
            else:
                msg = f"Скачиваю {info.version} · {format_size(done, False)}"

            def apply_txt():
                if not self.closing:
                    self.app_update_status = msg
                    self._sync_app_update_ui()

            self.events.put((apply_txt, ()))

        def staged_ok(staged_dir):
            self.app_update_busy = False
            self.app_update_control = None
            if self.closing:
                return
            install_dir = Path(sys.executable).resolve().parent
            try:
                launch_windows_updater(staged_dir, install_dir, info.version, os.getpid())
            except Exception as exc:
                self.app_update_status = f"Ошибка запуска установщика: {compact(str(exc), 90)}"
                self._sync_app_update_ui()
                return
            self.closing = True
            for job in self.store.jobs:
                if job.key in self.transfers:
                    self.stop_job(job, "paused")
            self.save_settings()
            if not self.transfers:
                self.root.destroy()

        def staged_err(msg, detail):
            self.app_update_busy = False
            self.app_update_control = None
            self.app_update_status = f"{msg} {compact(detail, 80)}".strip()
            self._sync_app_update_ui()

        self.background(lambda: download_and_stage_update(info, work_dir, ctrl, on_prog), staged_ok, staged_err)

    def select_folder(self):
        settings = self.store.settings
        folder = filedialog.askdirectory(parent=self.root, initialdir=settings.folder)
        if folder:
            settings.folder = folder
            self.folder_label.configure(text=folder)
            self.save_settings()

    def update(self):
        if self.engine_busy:
            return
        if self.transfers or self.choice:
            self.update_status = "Дождитесь завершения загрузок."
            self.update_label.configure(text=self.update_status)
            return
        self.engine_busy = True
        self.update_control = Control()
        self.update_status = "Проверяю обновления…"
        self.update_button.configure(state=tk.DISABLED)
        self.update_label.configure(text=self.update_status)
        channel = self.store.settings.channel

        def display(message):
            self.engine_busy = False
            self.update_control = None
            self.update_status = message
            if self.page == "Настройки" and hasattr(self, "update_label") and self.update_label.winfo_exists():
                self.update_button.configure(state=tk.NORMAL)
                self.update_label.configure(text=message)
            elif not self.closing:
                self.toast("Движок yt-dlp", message)

        control = self.update_control
        self.background(lambda: update_engine(channel, self.directory, control),
                        lambda version: display("Установлена версия " + version),
                        lambda message, detail: display(message + " " + compact(detail, 130)))

    def auto_update_engine(self):
        """Keeps yt-dlp current without asking, as the Android app does: sites change and an old engine stops working.

        Unlike the button in settings it does not block new downloads: the new engine replaces the old one
        only after it has been checked, and if the old one is busy the update simply waits for the next check.
        """
        if self.closing:
            return
        self.root.after(ENGINE_RECHECK_MS, self.auto_update_engine)
        if self.engine_busy or self.update_control:
            return
        channel = self.store.settings.channel
        marker = self.directory / "engine" / f"{channel}.checked"
        try:
            if time.time() - marker.stat().st_mtime < ENGINE_CHECK_SECONDS:
                return
        except OSError:
            pass
        try:
            marker.parent.mkdir(parents=True, exist_ok=True)
            marker.touch()
        except OSError:
            return
        control = self.update_control = Control()

        def finish(*_):
            if self.update_control is control:
                self.update_control = None

        self.background(lambda: update_engine(channel, self.directory, control), finish, finish)

    def clear_history(self):
        if messagebox.askyesno("История", "Очистить историю? Файлы останутся в папке загрузок.", parent=self.root):
            self.store.jobs[:] = [job for job in self.store.jobs if job.state != "done"]
            self._history_sig = None
            self.save()

    def clear_cache(self):
        inactive = [job for job in self.store.jobs if job.state in {"failed", "interrupted", "paused", "canceled"}]
        if inactive and messagebox.askyesno("Временные файлы", "Удалить временные файлы? Эти загрузки начнутся заново.", parent=self.root):
            for job in inactive:
                self.remove_stage(job)

    def build_diagnostics(self, content):
        d = self.design
        row = d.frame(content)
        row.pack(fill="x", pady=(0, d.s(14)))
        d.text(row, "Последняя попытка по каждому источнику", role="secondary", color="text_secondary").pack(side="left")
        self.copy_diag_btn = d.button(
            row, "Копировать отчёт", self.copy_diagnostics, kind="secondary", icon="copy",
        )
        self.copy_diag_btn.pack(side="right")

        self.diag_text = {}
        for source in ("YouTube", "Instagram", "TikTok", "Другая ссылка"):
            panel = d.card(content, surface="card", padx=18, pady=14)
            panel.pack(fill="x", pady=(0, d.s(10)))
            head = d.frame(panel, "card")
            head.pack(fill="x")
            tone, icon_name = PLATFORM_TONE.get(source, ("neutral", "globe"))
            StatusBadge(head, d, source, tone, icon=icon_name).pack(side="left")
            state_badge = StatusBadge(head, d, "Ещё не скачивалось", "neutral")
            state_badge.pack(side="right")
            box = d.frame(panel, "raised", padx=d.s(12), pady=d.s(10))
            box.pack(fill="x", pady=(d.s(10), 0))
            label = d.text(box, "", role="secondary", color="text_secondary", wraplength=d.s(560))
            label.pack(fill="x")
            self.diag_text[source] = (label, state_badge)
        self.refresh_diagnostics()

    def diagnostics_text(self):
        result = {}
        for source in ("YouTube", "Instagram", "TikTok", "Другая ссылка"):
            job = next((j for j in reversed(self.store.jobs) if source_for(j.request.url) == source), None)
            lines = [STATE[job.state] if job else "Ещё не скачивалось"]
            if job:
                lines.append(datetime.fromtimestamp(job.started or job.created).strftime("%d.%m.%Y %H:%M"))
                if job.first_bytes and job.started:
                    lines.append("До первого байта · " + f"{job.first_bytes - job.started:.1f} с".replace(".", ","))
                if job.ended and job.started and job.ended >= job.started:
                    lines.append(f"Всего · {clock(job.ended - job.started)}")
                if job.current:
                    lines.append("Получено · " + format_size(job.current, False))
                if job.error:
                    lines.extend((job.error, "Техническая причина · " + job.detail))
            if source in self.preview_errors:
                lines.append("Предпросмотр · " + self.preview_errors[source][0])
                lines.append(self.preview_errors[source][1])
            result[source] = "\n".join(lines)
        return result

    def refresh_diagnostics(self):
        for source, text in self.diagnostics_text().items():
            label, badge = self.diag_text[source]
            if label.cget("text") != text:
                label.configure(text=text)
            job = next((j for j in reversed(self.store.jobs) if source_for(j.request.url) == source), None)
            if job:
                state_lbl = STATE.get(job.state, job.phase)
                tone = STATE_TONE.get(job.state, "neutral")
            elif source in self.preview_errors:
                state_lbl, tone = "Ошибка предпросмотра", "error"
            else:
                state_lbl, tone = "Ещё не скачивалось", "neutral"
            if badge._text != state_lbl or badge._tone != tone:
                badge.set(text=state_lbl, tone=tone)

    def copy_diagnostics(self):
        value = "\n\n".join(source + "\n" + text for source, text in self.diagnostics_text().items())
        self.root.clipboard_clear()
        self.root.clipboard_append("Скачай — диагностика Windows\n\n" + value)
        if hasattr(self, "copy_diag_btn") and self.copy_diag_btn.winfo_exists():
            self.copy_diag_btn.configure(text="Скопировано")
            self.root.after(
                1800,
                lambda: self.copy_diag_btn.winfo_exists() and self.copy_diag_btn.configure(text="Копировать отчёт"),
            )

    def close(self):
        if self.transfers and not messagebox.askyesno(
                "Скачай", "Остановить активные загрузки и закрыть приложение?", parent=self.root):
            return
        self.closing = True
        if self.template_save_id:
            try:
                self.root.after_cancel(self.template_save_id)
            except tk.TclError:
                pass
            self.template_save_id = None
        if self.update_control:
            self.update_control.stop()
        if self.app_update_control:
            self.app_update_control.stop()
        if self.choice:
            self.choice.close()
        for job in self.store.jobs:
            if job.key in self.transfers:
                self.stop_job(job, "interrupted")
        self.save_settings()


def run_window(root):
    app = App(root)

    def report_error(kind, error, trace):
        text = redact("".join(traceback.format_exception(kind, error, trace)))
        try:
            with (app.directory / "ошибки.log").open("a", encoding="utf-8") as file:
                file.write(datetime.now().isoformat(timespec="seconds") + "\n" + text + "\n")
        except OSError:
            pass
        messagebox.showerror("Скачай", "Возникла ошибка интерфейса. Подробности сохранены в журнале приложения.", parent=root)

    root.report_callback_exception = report_error
    urls = extract_links(" ".join(sys.argv[1:]))
    quick = "--download" in sys.argv[1:]
    if urls:
        def open_links():
            app.link.insert("1.0", "\n".join(urls))
            if quick and not any(is_playlist(url) for url in urls):
                app.queue_urls(urls)
            else:
                app.accept()
        root.after(250, open_links)
    root.mainloop()


def main():
    import msvcrt

    configure_windows()
    APP_DATA.mkdir(parents=True, exist_ok=True)
    hwnd_path = APP_DATA / "instance.hwnd"
    with (APP_DATA / "instance.lock").open("a+b") as guard:
        guard.seek(0)
        try:
            msvcrt.locking(guard.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            urls = extract_links(" ".join(sys.argv[1:]))
            quick = "--download" in sys.argv[1:]
            try:
                write_json(APP_DATA / "inbox.json", {"urls": urls, "quick": quick})
            except OSError:
                pass
            try:
                hwnd = int(hwnd_path.read_text(encoding="utf-8").strip())
                ctypes.windll.user32.ShowWindow(hwnd, 9)
                ctypes.windll.user32.SetForegroundWindow(hwnd)
            except (OSError, ValueError, AttributeError):
                pass
            return
        root = tk.Tk()

        def write_hwnd():
            try:
                hwnd = ctypes.windll.user32.GetParent(root.winfo_id()) or root.winfo_id()
                hwnd_path.write_text(str(hwnd), encoding="utf-8")
            except (OSError, AttributeError, tk.TclError):
                pass

        root.after(100, write_hwnd)
        try:
            run_window(root)
        finally:
            hwnd_path.unlink(missing_ok=True)


if __name__ == "__main__":
    main()
