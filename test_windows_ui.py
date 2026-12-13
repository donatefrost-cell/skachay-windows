"""Exercise redesigned Windows UI widgets, flows, and optionally capture screenshots."""

import ctypes
from ctypes import wintypes
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import tkinter as tk
from unittest.mock import patch

from PIL import ImageGrab

from app import App, QUALITY, configure_windows
from choice import ChoiceWindow
from model import Preview, Request, Track
from storage import Job
from updater import UpdateInfo


TEST_URL = "https://youtu.be/jMVf1Jsp3oo"
SAMPLE = Preview(
    TEST_URL,
    "Длинное название видео о настройках качества, форматах, выборе аудиодорожки и субтитров",
    "YouTube",
    duration=620,
    views=123000,
    tracks=[
        Track("22", "mp4", "avc1.64001F", "mp4a.40.2", 720, 30, 1750, 75_000_000, "",
              url="https://rr1.googlevideo.com/22", protocol="https", exact_size=75_000_000),
        Track("137", "mp4", "avc1.640028", "none", 1080, 30, 2200, 145_000_000, "",
              url="https://rr1.googlevideo.com/137", protocol="https", exact_size=145_000_000),
        Track("248", "webm", "vp09.00.41", "none", 1080, 60, 1950, 110_000_000, "",
              url="https://rr1.googlevideo.com/248", protocol="https", exact_size=110_000_000),
        Track("398", "mp4", "av01.0.05M", "none", 720, 60, 950, 46_000_000, "",
              url="https://rr1.googlevideo.com/398", protocol="https", exact_size=46_000_000),
        Track("270", "mp4", "avc1", "none", 1080, 30, 2400, 150_000_000, "",
              url="https://rr1.googlevideo.com/270.m3u8", protocol="m3u8_native"),
        Track("18", "mp4", "avc1.42001E", "mp4a.40.2", 360, 30, 800, 42_000_000, "",
              url="https://rr1.googlevideo.com/18", protocol="https", exact_size=42_000_000),
        Track("140", "m4a", "none", "mp4a.40.2", 0, 0, 128, 8_900_000, "ru",
              url="https://rr1.googlevideo.com/140", protocol="https", abr=128, exact_size=8_900_000),
        Track("251", "webm", "none", "opus", 0, 0, 180, 10_800_000, "en",
              url="https://rr1.googlevideo.com/251", protocol="https", abr=180, exact_size=10_800_000),
    ],
    subtitles={"ru": True, "en": False, "ru_RU": True, "zh_Hans": False},
)


def _window_bounds(hwnd):
    rect = wintypes.RECT()
    try:
        dwmapi = ctypes.windll.dwmapi
        hr = dwmapi.DwmGetWindowAttribute(
            wintypes.HWND(hwnd), ctypes.c_uint(9),
            ctypes.byref(rect), ctypes.sizeof(rect),
        )
        if hr == 0 and rect.right > rect.left and rect.bottom > rect.top:
            return (rect.left, rect.top, rect.right, rect.bottom)
    except (AttributeError, OSError):
        pass
    ctypes.windll.user32.GetWindowRect(wintypes.HWND(hwnd), ctypes.byref(rect))
    return (rect.left, rect.top, rect.right, rect.bottom)


def take(window, name):
    window.update_idletasks()
    window.update()
    destination = os.environ.get("SKACHAY_SCREENSHOTS")
    if not destination:
        return
    directory = Path(destination)
    directory.mkdir(parents=True, exist_ok=True)
    was_top = False
    try:
        was_top = bool(window.attributes("-topmost"))
        window.lift()
        window.attributes("-topmost", True)
        window.update()
    except tk.TclError:
        pass
    handle = ctypes.windll.user32.GetParent(window.winfo_id()) or window.winfo_id()
    try:
        bbox = _window_bounds(handle)
        img = ImageGrab.grab(bbox=bbox, all_screens=True)
    except OSError:
        img = ImageGrab.grab(window=handle)
    try:
        window.attributes("-topmost", was_top)
        window.update()
    except tk.TclError:
        pass
    img.save(directory / (name + ".png"))


def run():
    os.environ["SKACHAY_NO_UPDATE_CHECK"] = "1"
    configure_windows()
    errors = []
    assert len(set(QUALITY.values())) == len(QUALITY), QUALITY
    with TemporaryDirectory() as folder:
        directory = Path(folder)
        root = tk.Tk()
        root.report_callback_exception = lambda *_args: errors.append(_args[1])
        app = App(root, directory)
        take(root, "01_downloads_empty")

        # A found update must show the sidebar button and leave the event loop running: in 0.1.0 it stopped the loop.
        found = UpdateInfo("9.9.9", "v9.9.9", "https://github.com/donatefrost-cell/skachay-windows/releases",
                           "https://github.com/a.zip", "https://github.com/s.txt", 1)
        with patch("app.check_app_update", lambda *_args, **_kwargs: found):
            app.check_app_updates(silent=True)
            for _ in range(60):
                root.update()
                if app.app_update_info:
                    break
                time.sleep(0.05)
        assert app.update_pill.winfo_manager(), "update button is not shown"
        alive = []
        app.events.put((lambda: alive.append(True), ()))
        for _ in range(60):
            root.update()
            if alive:
                break
            time.sleep(0.05)
        assert alive, "event loop stopped after an update was found"
        app.app_update_info = None
        app._sync_app_update_ui()

        # Populate queue with diverse job states & check ETA/progress rendering
        q_running = Job(
            Request(TEST_URL, "Архитектура современных интерфейсов Windows 11 — полный разбор"),
            state="running", phase="Скачивание", current=46_000_000, total=100_000_000, speed=4_500_000,
        )
        q_failed = Job(
            Request("https://www.instagram.com/reel/C8xTest/", "Подборка приёмов типографики"),
            state="failed", phase="Ошибка", error="Сервер разорвал соединение", detail="HTTP 503",
        )
        q_canceled = Job(
            Request("https://www.tiktok.com/@design/video/7301", "Короткий клип про иконки"),
            state="canceled", phase="Отменено",
        )
        app.store.jobs.extend([q_canceled, q_failed, q_running])
        app.render_queue()
        row_status, row_bar, row_badge = app.rows[q_running.key]
        assert "46%" in row_status.cget("text") and "осталось" in row_status.cget("text"), row_status.cget("text")
        assert row_badge._text == "Скачивание"
        take(root, "02_downloads_queue")
        app.store.jobs.clear()
        app.render_queue()

        config = app.store.settings
        config.advanced = config.remember = True

        with patch.object(ChoiceWindow, "load", lambda self: None):
            app.open_choice(TEST_URL)
            ui = app.choice
            take(ui.window, "03_choice_loading")

            ui.loaded(SAMPLE)
            assert ui.selected is not None
            assert ui.resolution.exact
            assert ui.action.winfo_rooty() + ui.action.winfo_height() <= ui.window.winfo_rooty() + ui.window.winfo_height()
            take(ui.window, "04_choice_format")

            # Presets + Video only check
            ui.apply_preset("max")
            assert ui.selected.height == 1080
            ui.set_mode("video_only")
            assert "+" not in ui.selected.selector
            ui.set_mode("video_audio")

            # Impossible combination -> nearest fallback banner + expanded All Formats table + two-way sync
            ui._set_param(height=1080, codec="VP9", container="MP4")
            assert not ui.resolution.exact and ui.resolution.fallback_note
            if not ui.advanced_open:
                ui.toggle_advanced()
            assert ui.advanced_open
            assert "270" not in ui.raw_choices, "duplicate m3u8 should be hidden when https exists"
            assert "248" in ui.raw_choices
            ui.window.update_idletasks()
            ui.scroll.canvas.yview_moveto(1.0)
            take(ui.window, "05_choice_advanced_fallback")
            ui.select_video(ui.raw_choices["248"], from_raw=True)
            assert ui.selected.selector == "248+251", ui.selected
            assert "WEBM" in ui.footer_title.cget("text")

            # Audio segmented mode
            ui.set_mode("audio")
            ui.select_audio("mp3")
            assert "MP3" in ui.footer_title.cget("text")
            assert "МБ" in ui.action.cget("text")
            take(ui.window, "06_choice_audio")

            # Save tab + subtitle search
            ui.set_tab("save")
            assert ui.sub_list.size() == 4
            assert "Русский" in ui.sub_list.get(0)
            ui.sub_search.set("Китайский")
            assert ui.sub_list.size() == 1
            ui.sub_search.set("")
            assert ui.sub_list.size() == 4
            take(ui.window, "07_choice_save")

            with patch.object(app, "add_job") as push:
                ui.submit()
                req = push.call_args.args[0]
                assert req.audio == "mp3"
                assert len(req.streams) == 1 and req.streams[0].url.startswith("https://")

        # Second ChoiceWindow verifying remembered audio mode -> switch to video -> raw table 137+140 + failure state screenshot
        with patch.object(ChoiceWindow, "load", lambda self: None):
            app.open_choice(TEST_URL)
            ui2 = app.choice
            ui2.failure("Не удалось подключиться к серверу площадки. Проверьте интернет или VPN.", "HTTP Error 403")
            take(ui2.window, "08_choice_error")
            ui2.loaded(SAMPLE)
            assert ui2.mode == "audio"
            ui2.set_mode("video_audio")
            if not ui2.advanced_open:
                ui2.toggle_advanced()
            ui2.select_video(ui2.raw_choices["137"], from_raw=True)
            with patch.object(app, "add_job") as push:
                ui2.submit()
                req2 = push.call_args.args[0]
                assert req2.selector == "137+140"
                assert len(req2.streams) == 2

        # Per-platform quality preference test
        config.remember = False
        config.quality = 480
        config.youtube_quality = 1080
        config.platform_quality = True
        other_preview = Preview(
            "https://example.com/v",
            "Other",
            "Другая ссылка",
            tracks=[
                Track("1", "mp4", "avc1", "mp4a", 1080, 30, 2000, 10_000, ""),
                Track("2", "mp4", "avc1", "mp4a", 480, 30, 800, 4_000, ""),
            ],
        )
        with patch.object(ChoiceWindow, "load", lambda self: None):
            app.open_choice("https://example.com/v")
            app.choice.loaded(other_preview)
            assert app.choice.selected.height == 480, app.choice.selected
            app.open_page("Загрузки")
            assert app.choice is None

        class StringEvent:
            widget = ".!frame.!combobox.popdown.f.l"
            delta = -120

        assert app.wheel(StringEvent()) is None

        # History + search + filter + "Скачать снова"
        done_video = Job(
            Request(TEST_URL, "Название ролика"),
            state="done", phase="Готово", files=["Видео_презентация.mp4"], total=75_000_000,
        )
        done_audio = Job(
            Request("https://www.tiktok.com/@m/video/9", "Трек"),
            state="done", phase="Готово", files=["Подкаст_аудио.m4a"], total=8_500_000,
        )
        app.store.jobs.extend([done_video, done_audio])
        app.open_page("История")
        assert len(app.history_paths) == 2
        app.history_search.set("нет совпадений")
        assert not app.history_paths
        app.history_search.set("Видео")
        assert len(app.history_paths) == 1
        app.history_search.set("")
        app._on_history_filter("Все")
        assert len(app.history_paths) == 2
        take(root, "09_history")

        with patch.object(app, "accept") as accept_mock:
            app.redownload_job(done_video)
            assert app.page == "Загрузки"
            assert TEST_URL in app.link.get("1.0", "end-1c")
            accept_mock.assert_called_once()

        # Diagnostics
        app.open_page("Диагностика")
        assert "Готово" in app.diagnostics_text()["YouTube"]
        take(root, "11_diagnostics")

        # Settings Dark & Light
        app.open_page("Настройки")
        take(root, "10_settings_dark")
        app.store.settings.theme = "light"
        app.design.apply(app.store.settings)
        app.open_page("Настройки")
        take(root, "12_settings_light")

        assert not errors, errors
        app.close()
        root.update()
    print("Windows UI test passed")


if __name__ == "__main__":
    run()
