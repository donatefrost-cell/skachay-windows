from collections import deque
from dataclasses import replace
from io import BytesIO
import json
import os
from pathlib import Path
from queue import Empty, Queue
import re
import shutil
import ssl
import subprocess
import sys
import tempfile
import threading
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPSHandler, Request as UrlRequest, build_opener

from PIL import Image, ImageOps

from model import (
    Choice, StreamSpec, audio_rank, download_arguments, is_playlist, normalized_url,
    parse_metadata, quality_choices, save_unique, source_for, streams_for_audio, streams_for_choice,
)
from social import IMAGES, INSTAGRAM, TIKTOK, open_url, social_preview


ROOT = Path(sys._MEIPASS) if getattr(sys, "frozen", False) else Path(__file__).resolve().parent
TOOLS = ROOT / ("tools" if getattr(sys, "frozen", False) else ".vendor")
APP_DATA = Path(os.environ.get("SKACHAY_DATA_DIR") or Path(os.environ.get("LOCALAPPDATA", Path.home())) / "Скачай")
FLAGS = getattr(subprocess, "CREATE_NO_WINDOW", 0)
MEDIA_EXT = {"mp4", "webm", "mkv", "m4a", "mp3", "ogg", "opus", "mov", "aac", "jpg", "jpeg",
             "png", "webp", "gif", "vtt", "srt", "ass", "ttml", "lrc", "avif", "m4v"}
RANGE_CHUNK = 256 * 1024
CHUNK_STALL_TIMEOUT = 12.0
MAX_CHUNK_RETRIES = 6


class EngineError(Exception):
    pass


class ParallelUnsupported(Exception):
    pass


class Stopped(Exception):
    pass


class Control:
    def __init__(self):
        self.stop_event = threading.Event()
        self.lock = threading.Lock()
        self.process = None

    def check(self):
        if self.stop_event.is_set():
            raise Stopped()

    def stop(self):
        self.stop_event.set()
        with self.lock:
            process = self.process
        if process and process.poll() is None:
            threading.Thread(target=self.kill, args=(process,), daemon=True).start()

    @staticmethod
    def kill(process):
        if process.poll() is None:
            if os.name == "nt":
                try:
                    subprocess.run(["taskkill.exe", "/PID", str(process.pid), "/T", "/F"],
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=FLAGS, timeout=10)
                except (OSError, subprocess.TimeoutExpired):
                    pass
            if process.poll() is None:
                process.kill()

    def run(self, args, *, line=None, timeout=None):
        env = dict(os.environ, PYTHONUTF8="1", PYTHONIOENCODING="utf-8")
        with self.lock:
            self.check()
            process = self.process = subprocess.Popen(
                args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace",
                creationflags=FLAGS, env=env,
            )
        try:
            if line:
                with process.stdout:
                    for message in process.stdout:
                        line(message.strip())
                code, output = process.wait(), ""
            else:
                output, _ = process.communicate(timeout=timeout)
                code = process.returncode
        except BaseException:
            self.kill(process)
            process.wait()
            raise
        finally:
            with self.lock:
                self.process = None
        self.check()
        return code, output


def executable(channel, data=APP_DATA):
    local = data / "engine" / channel / "yt-dlp.exe"
    return local if local.is_file() else TOOLS / "yt-dlp.exe"


def command(channel, data):
    cache_dir = data / "cache"
    cache_dir.mkdir(parents=True, exist_ok=True)
    return [str(executable(channel, data)), "--ignore-config", "--cache-dir", str(cache_dir),
            "--no-colors", "--socket-timeout", "18", "--encoding", "utf-8",
            "--ffmpeg-location", str(TOOLS), "--js-runtimes", f"node:{TOOLS / 'node.exe'}"]


def _run_inspect(url, settings, control, data, extra=()):
    args = command(settings.channel, data) + [
        "--dump-single-json", "--skip-download", "--retries", str(min(settings.retries, 2)),
        "--extractor-retries", "1", *extra,
    ]
    args += ["--flat-playlist", "--yes-playlist"] if is_playlist(url) else ["--no-playlist"]
    code, log = control.run(args + ["--", url], timeout=110)
    if code != 0:
        raise EngineError(log_detail(log))
    for line in reversed(log.splitlines()):
        if line.startswith("{"):
            try:
                json_data = json.loads(line)
            except (ValueError, RecursionError):
                continue
            result = parse_metadata(json_data, url)
            if result.tracks or is_playlist(url):
                return result
    raise EngineError("Поток или форматы не найдены.")


def inspect(url, settings, control=None, data=APP_DATA):
    url = normalized_url(url)
    control = control or Control()
    try:
        preview = social_preview(url)
        control.check()
        if preview:
            return preview
    except (URLError, TimeoutError, ValueError):
        pass
    if source_for(url) == "YouTube" and not is_playlist(url):
        try:
            return _run_inspect(url, settings, control, data, ("--extractor-args", "youtube:skip=hls"))
        except EngineError:
            control.check()
    return _run_inspect(url, settings, control, data)


def log_detail(log):
    entries = [line for line in log.splitlines() if line.startswith(("ERROR:", "WARNING:"))]
    return " | ".join(redact(value) for value in (entries or log.splitlines())[-3:])[:850] or "Движок не получил поток."


def redact(value):
    value = re.sub(r"https?://[^\s<>]+", "[адрес]", value)
    return re.sub(r"(?i)(cookie|authorization):[^\n]*", r"\1: [скрыто]", value)


def error_message(error):
    message = redact(str(error))
    detail = f"{error.__class__.__name__}: {message}"[:900]
    lowered = detail.lower()
    if isinstance(error, HTTPError):
        lowered += f" http error {error.code}"
    if isinstance(error, PermissionError):
        return "Нет доступа к папке сохранения. Выберите другую папку.", detail
    if isinstance(error, OSError) and getattr(error, "errno", None) == 28:
        return "Недостаточно места для сохранения файла.", detail
    if isinstance(error, ValueError):
        if re.search(r"[А-Яа-яЁё]", message):
            return message, detail
        return "Не удалось обработать данные сервиса. Подробности в диагностике.", detail
    if any(key in lowered for key in ("requested format", "format is not available", "format selection", "форматы не найдены")):
        return "Выбранный формат недоступен. Откройте ссылку и выберите качество заново.", detail
    # The platforms' own refusals: retrying the same way will not help, so the message says what will.
    if "not a bot" in lowered:
        return ("YouTube попросил подтвердить, что вы не робот. Так бывает с VPN и общими сетями: "
                "смените сервер VPN или выключите его и повторите через пару минут."), detail
    if "ip address is blocked" in lowered:
        return "TikTok не показывает эту публикацию в вашей стране. Включите VPN другой страны и повторите.", detail
    if "only available for registered users who follow" in lowered:
        return "Это закрытый аккаунт Instagram: публикацию видят только подписчики.", detail
    if "instagram" in lowered and any(key in lowered for key in (
            "empty media response", "login required", "login page", "rate-limit")):
        return ("Instagram не показывает эту публикацию без входа в аккаунт: она закрыта, удалена "
                "или с ограничением по возрасту. Если включён VPN, смените сервер и повторите."), detail
    if any(key in lowered for key in ("403", "410", "private video", "login", "log in", "sign in", "login required")):
        return "Сервис ограничил доступ к публикации или потоку.", detail
    if "404" in lowered or "video unavailable" in lowered or "video is unavailable" in lowered or "removed" in lowered:
        return "Публикация удалена или недоступна по этой ссылке.", detail
    if any(key in lowered for key in ("timed out", "timeout", "connection", "ssl", "certificate", "network", "getaddrinfo")):
        return "Ошибка сети. Проверьте подключение и повторите попытку.", detail
    if "http error 5" in lowered or "503" in lowered:
        return "Сервис временно недоступен. Повторите попытку позже.", detail
    if any(key in lowered for key in ("unsupported url", "invalid url", "not a valid url")):
        return "Ссылка не ведёт на поддерживаемый файл или публикацию.", detail
    return "Не удалось получить или сохранить поток. Причина есть в диагностике.", detail


def image_preview(url, size):
    if not url:
        return None
    try:
        with open_url(url, IMAGES, timeout=6) as response:
            raw = response.read(5 * 1024 * 1024 + 1)
        if len(raw) <= 5 * 1024 * 1024:
            with Image.open(BytesIO(raw)) as image:
                if image.width * image.height <= 16_000_000:
                    return ImageOps.fit(image.convert("RGB"), size, Image.Resampling.LANCZOS)
    except (OSError, ValueError, Image.DecompressionBombError):
        return None
    return None


def file_preview(files, size):
    for filename in files:
        path = Path(filename)
        if not path.is_file():
            continue
        try:
            if path.suffix.lower() in {".jpg", ".jpeg", ".png", ".webp", ".gif", ".avif"}:
                with Image.open(path) as image:
                    if image.width * image.height <= 30_000_000:
                        return ImageOps.fit(image.convert("RGB"), size, Image.Resampling.LANCZOS)
            if path.suffix.lower() in {".mp4", ".webm", ".mkv", ".mov", ".m4v"}:
                frame = subprocess.run(
                    [str(TOOLS / "ffmpeg.exe"), "-v", "error", "-nostdin", "-i", str(path),
                     "-frames:v", "1", "-vf", "scale=160:-1", "-f", "image2pipe", "-vcodec", "mjpeg", "-"],
                    capture_output=True, timeout=8, creationflags=FLAGS, check=False,
                )
                if frame.returncode == 0:
                    with Image.open(BytesIO(frame.stdout)) as image:
                        return ImageOps.fit(image.convert("RGB"), size, Image.Resampling.LANCZOS)
        except (OSError, ValueError, subprocess.TimeoutExpired, Image.DecompressionBombError):
            continue
    return None


def direct_item(item, target, source, control, report):
    domains = TIKTOK if source == "TikTok" else INSTAGRAM
    for extension in ("avif", "webp", "png", "jpg", "webm", "mp4"):
        existing = target.with_suffix("." + extension)
        if existing.is_file() and existing.stat().st_size:
            return existing
    partial = target.with_suffix(".part")
    resume = target.with_suffix(".resume")
    headers = dict(item.headers)
    offset = 0
    if resume.is_file() and partial.is_file():
        offset = partial.stat().st_size
        if offset:
            headers["Range"] = f"bytes={offset}-"
            headers["If-Range"] = resume.read_text(encoding="utf-8")
    try:
        response = open_url(item.url, domains, headers, timeout=20)
    except HTTPError as error:
        if error.code != 416 or not offset:
            raise
        resume.unlink(missing_ok=True)
        partial.unlink(missing_ok=True)
        return direct_item(item, target, source, control, report)
    with response:
        content_type = response.headers.get_content_type()
        if content_type.startswith("text/") or content_type == "application/json":
            raise EngineError("Сервис вернул страницу вместо файла.")
        raw_length = (response.headers.get("Content-Length") or "").strip()
        total = int(raw_length) if raw_length.isdigit() else 0
        if response.status == 206:
            byte_range = re.fullmatch(r"bytes (\d+)-(\d+)/(\d+)", response.headers.get("Content-Range", ""))
            if not byte_range or int(byte_range[1]) != offset:
                resume.unlink(missing_ok=True)
                raise EngineError("Сервис вернул неверную часть файла.")
            total = int(byte_range[3])
        else:
            offset = 0
        if item.kind == "image":
            ext = {"image/avif": ".avif", "image/webp": ".webp", "image/png": ".png"}.get(content_type, ".jpg")
        else:
            ext = ".webm" if content_type == "video/webm" else ".mp4"
        final = target.with_suffix(ext)
        validator = response.headers.get("ETag", "")
        if not validator or validator.startswith("W/"):
            validator = response.headers.get("Last-Modified", "")
        if validator:
            resume.write_text(validator, encoding="utf-8")
        elif not offset:
            resume.unlink(missing_ok=True)
        downloaded, started = offset, time.monotonic()
        with partial.open("ab" if offset else "wb") as file:
            while block := response.read(256 * 1024):
                control.check()
                file.write(block)
                downloaded += len(block)
                report("Скачивание", downloaded, total, (downloaded-offset) / max(.01, time.monotonic() - started))
        if downloaded <= 0 or (total and downloaded != total):
            raise EngineError("Файл получен не полностью.")
        partial.replace(final)
        resume.unlink(missing_ok=True)
        return final


def direct_files(request, settings, work, control, report):
    items = request.media
    if not items:
        preview = social_preview(request.url)
        if not preview:
            raise EngineError("Сервис не вернул выбранные фото или видео.")
        indices = request.indices or tuple(range(len(preview.media)))
        if any(index < 0 or index >= len(preview.media) for index in indices):
            raise EngineError("Состав публикации изменился. Выберите файлы заново.")
        items = [preview.media[index] for index in indices]
    files = []
    for index, media in enumerate(items):
        target = work / f"media-{index+1}"
        for attempt in range(settings.retries + 1):
            control.check()
            try:
                result = direct_item(media, target, source_for(request.url), control, report)
                break
            except HTTPError as error:
                if error.code in (403, 410) or error.code not in {429, 500, 502, 503, 504}:
                    raise
                if attempt >= settings.retries:
                    raise
            except (URLError, TimeoutError):
                if attempt >= settings.retries:
                    raise
            control.stop_event.wait(min(2**attempt, 6))
        title = request.title or source_for(request.url)
        files.append((result, f"{title} {index+1}" if len(items) > 1 else title))
    return files


def engine_files(request, settings, work, control, report, data):
    stage = work.resolve()
    output = stage / "%(playlist_index)05d-%(id)s.%(ext)s"
    args = command(settings.channel, data) + download_arguments(request, settings) + [
        "--no-mtime", "--no-overwrites", "--progress",
        "--progress-delta", "0.3", "--progress-template", "download:SK_PROGRESS %(progress)j",
        "--progress-template", "postprocess:SK_POST %(progress.status)s",
        "--print", "after_move:SK_FILE\t%(filepath)j\t%(title)j",
        "-o", str(output), "--", request.url,
    ]
    errors, files, streams = [], {}, {}

    def line(message):
        if message.startswith("SK_PROGRESS "):
            try:
                progress = json.loads(message[12:])
                streams[progress.get("filename") or progress.get("tmpfilename")] = (
                    progress.get("downloaded_bytes") or 0,
                    progress.get("total_bytes") or progress.get("total_bytes_estimate") or 0,
                )
                received = sum(count for count, _ in streams.values())
                expected = max(request.size, sum(size for _, size in streams.values()))
                report("Скачивание", received, expected, progress.get("speed") or 0)
            except (ValueError, TypeError):
                return
        elif message.startswith("SK_POST "):
            report("Обработка файла", 0, 0, 0)
        elif message.startswith("SK_FILE\t"):
            try:
                _, address, title = message.split("\t", 2)
                path = Path(json.loads(address)).resolve()
                if path.parent == stage and path.is_file():
                    files[path] = json.loads(title)
            except (ValueError, OSError):
                return
        elif message.startswith(("ERROR:", "WARNING:")):
            errors.append(message)
            del errors[:-8]

    code, _ = control.run(args, line=line)
    if code or not files:
        raise EngineError(log_detail("\n".join(errors)))
    for path, title in list(files.items()):
        prefix = path.stem + "."
        for extra in stage.iterdir():
            if extra not in files and extra.is_file() and extra.name.startswith(prefix):
                if extra.suffix.lower().lstrip(".") in {"vtt", "srt", "ass", "ttml", "lrc", "jpg", "jpeg", "webp", "png", "avif"}:
                    language = extra.name[len(path.stem):-len(extra.suffix)]
                    files[extra] = title + language
    return list(files.items())


def download_parallel_stream(stream, target, settings, control, report, *, progress_offset=0, grand_total=0, speed_tracker=None, opener=None):
    parsed = urlsplit(stream.url)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc or parsed.username or parsed.password:
        raise ParallelUnsupported()
    if opener is None:
        opener = build_opener(HTTPSHandler(context=ssl.create_default_context()))
    base_headers = dict(stream.headers)
    total = int(stream.size or 0)
    if total <= 0:
        probe_req = UrlRequest(stream.url, headers={**base_headers, "Range": "bytes=0-0"})
        try:
            with opener.open(probe_req, timeout=10) as resp:
                if resp.status != 206:
                    raise ParallelUnsupported()
                match = re.fullmatch(r"bytes 0-0/(\d+)", resp.headers.get("Content-Range", ""))
                if not match:
                    raise ParallelUnsupported()
                total = int(match[1])
        except HTTPError as err:
            if err.code in {403, 410}:
                raise
            raise ParallelUnsupported() from err
        except (URLError, TimeoutError, OSError) as err:
            raise ParallelUnsupported() from err
    if total <= 0:
        raise ParallelUnsupported()

    ext = (stream.ext or "bin").lower().lstrip(".")
    final = target.with_suffix("." + ext)
    if final.is_file() and final.stat().st_size == total:
        return final

    total_chunks = (total + RANGE_CHUNK - 1) // RANGE_CHUNK
    partial = target.with_suffix(".part")
    state_path = target.with_suffix(".chunks")
    done = set()
    if partial.is_file() and partial.stat().st_size == total and state_path.is_file():
        try:
            saved = json.loads(state_path.read_text(encoding="utf-8"))
            if saved.get("total") == total:
                done = {int(i) for i in saved.get("done", []) if 0 <= int(i) < total_chunks}
        except (OSError, ValueError, TypeError):
            done = set()
    if not done:
        partial.parent.mkdir(parents=True, exist_ok=True)
        with partial.open("wb") as fp:
            fp.truncate(total)
        state_path.write_text(json.dumps({"total": total, "done": []}), encoding="utf-8")

    def chunk_len(idx):
        return min(RANGE_CHUNK, total - idx * RANGE_CHUNK)

    if len(done) == total_chunks:
        partial.replace(final)
        state_path.unlink(missing_ok=True)
        return final

    downloaded = sum(chunk_len(idx) for idx in done)
    work_queue = Queue()
    for idx in range(total_chunks):
        if idx not in done:
            start = idx * RANGE_CHUNK
            work_queue.put((idx, start, start + chunk_len(idx) - 1, 0))

    base_workers = max(16, settings.connections) if settings.connections >= 8 else max(1, settings.connections)
    worker_count = min(24, max(1, base_workers), work_queue.qsize())

    lock = threading.Lock()
    abort = threading.Event()
    speed_window = speed_tracker if speed_tracker is not None else deque()
    remaining = total_chunks - len(done)
    chunks_since_flush = 0
    fatal = None
    fh_closed = False
    fh = partial.open("r+b")

    def save_progress():
        state_path.write_text(json.dumps({"total": total, "done": sorted(done)}), encoding="utf-8")

    def worker():
        nonlocal remaining, downloaded, chunks_since_flush, fatal
        while not abort.is_set() and not control.stop_event.is_set():
            with lock:
                if remaining <= 0:
                    return
            try:
                idx, start, end, attempts = work_queue.get(timeout=0.1)
            except Empty:
                continue

            expected = end - start + 1
            req_started = time.monotonic()
            req = UrlRequest(stream.url, headers={**base_headers, "Range": f"bytes={start}-{end}"})
            try:
                with opener.open(req, timeout=10) as resp:
                    if resp.status != 206:
                        with lock:
                            if fatal is None:
                                fatal = ParallelUnsupported()
                        abort.set()
                        return
                    buf = bytearray()
                    while len(buf) < expected:
                        if abort.is_set() or control.stop_event.is_set():
                            return
                        if time.monotonic() - req_started > CHUNK_STALL_TIMEOUT:
                            raise TimeoutError("Chunk stalled")
                        piece = resp.read(min(32768, expected - len(buf)))
                        if not piece:
                            break
                        buf.extend(piece)
                if len(buf) != expected:
                    raise TimeoutError("Short chunk read")
            except HTTPError as err:
                if err.code in {403, 410} or err.code not in {408, 429, 500, 502, 503, 504}:
                    with lock:
                        if fatal is None:
                            fatal = err
                    abort.set()
                    return
                if attempts + 1 > MAX_CHUNK_RETRIES:
                    with lock:
                        if fatal is None:
                            fatal = err
                    abort.set()
                    return
                control.stop_event.wait(min(0.25 * (attempts + 1), 1.5))
                work_queue.put((idx, start, end, attempts + 1))
                continue
            except (URLError, TimeoutError, OSError) as err:
                if attempts + 1 > MAX_CHUNK_RETRIES:
                    with lock:
                        if fatal is None:
                            fatal = err
                    abort.set()
                    return
                control.stop_event.wait(min(0.2 * (attempts + 1), 1.5))
                work_queue.put((idx, start, end, attempts + 1))
                continue

            with lock:
                if fh_closed or abort.is_set() or control.stop_event.is_set():
                    return
                fh.seek(start)
                fh.write(buf)
                done.add(idx)
                remaining -= 1
                downloaded += len(buf)
                now = time.monotonic()
                speed_window.append((now, len(buf)))
                while speed_window and now - speed_window[0][0] > 3.0:
                    speed_window.popleft()
                span = max(0.25, now - speed_window[0][0]) if speed_window else 1.0
                speed = sum(amount for _, amount in speed_window) / span
                chunks_since_flush += 1
                if chunks_since_flush >= 8 or remaining == 0:
                    fh.flush()
                    save_progress()
                    chunks_since_flush = 0
                report("Скачивание", progress_offset + downloaded, grand_total or total, speed)

    threads = [threading.Thread(target=worker, daemon=True, name=f"skachay-rng-{i}") for i in range(worker_count)]
    try:
        for thread in threads:
            thread.start()
        while any(thread.is_alive() for thread in threads):
            if control.stop_event.is_set() or abort.is_set():
                for thread in threads:
                    thread.join(timeout=0.5)
                break
            control.stop_event.wait(0.1)
    finally:
        with lock:
            fh_closed = True
            try:
                fh.flush()
                save_progress()
            except OSError:
                pass
            fh.close()

    control.check()
    if fatal is not None:
        raise fatal
    if len(done) != total_chunks:
        raise EngineError("Файл получен не полностью.")
    partial.replace(final)
    state_path.unlink(missing_ok=True)
    return final


def mux_streams(video_path, audio_path, out_path, control):
    args = [
        str(TOOLS / "ffmpeg.exe"), "-v", "error", "-nostdin", "-y",
        "-i", str(video_path), "-i", str(audio_path),
        "-map", "0:v:0", "-map", "1:a:0", "-c", "copy",
    ]
    if out_path.suffix.lower() == ".mp4":
        args.extend(["-movflags", "+faststart"])
    args.append(str(out_path))
    code, log = control.run(args, timeout=180)
    if code or not out_path.is_file() or not out_path.stat().st_size:
        raise EngineError(log_detail(log) or "Не удалось собрать медиафайл.")
    return out_path


def convert_audio(source_path, audio_format, out_path, control):
    ext = source_path.suffix.lower()
    args = [str(TOOLS / "ffmpeg.exe"), "-v", "error", "-nostdin", "-y", "-i", str(source_path), "-vn"]
    if audio_format == "mp3":
        args.extend(["-c:a", "libmp3lame", "-b:a", "128k"])
    elif audio_format == "m4a":
        args.extend(["-c:a", "copy"] if ext in {".m4a", ".mp4"} else ["-c:a", "aac", "-b:a", "192k"])
    elif audio_format == "opus":
        args.extend(["-c:a", "copy"] if ext in {".opus", ".webm", ".ogg"} else ["-c:a", "libopus", "-b:a", "128k"])
    else:
        args.extend(["-c:a", "copy"])
    args.append(str(out_path))
    code, log = control.run(args, timeout=180)
    if code or not out_path.is_file() or not out_path.stat().st_size:
        raise EngineError(log_detail(log) or "Не удалось обработать аудиодорожку.")
    return out_path


def resolve_streams_from_inspect(request, settings, control, data):
    preview = inspect(request.url, settings, control, data)
    container = request.container
    if request.audio:
        available = [t for t in preview.tracks if t.audio != "none" and t.video == "none"]
        selected = next((t for t in available if t.key == request.selector), None) if request.selector else None
        if not selected:
            preferred = [
                t for t in available
                if (t.container == "m4a" if request.audio in {"m4a", "mp3"} else t.audio.startswith("opus"))
            ]
            selected = max(preferred or available, key=audio_rank, default=None)
        return streams_for_audio(selected), request.audio, preview.title, preview.thumbnail
    if request.selector:
        parts = request.selector.split("+", 1)
        video = next((t for t in preview.tracks if t.key == parts[0]), None)
        if not video:
            return [], container, preview.title, preview.thumbnail
        if len(parts) == 2:
            audio = next((t for t in preview.tracks if t.key == parts[1]), None)
            if not audio:
                return [], container, preview.title, preview.thumbnail
            if not container:
                if video.container == "mp4" and audio.container == "m4a":
                    container = "mp4"
                elif video.container == audio.container:
                    container = video.container
                else:
                    container = "mkv"
            choice = Choice(video.height, request.selector, 0, video, container, audio)
            return streams_for_choice(choice), container, preview.title, preview.thumbnail
        choice = Choice(video.height, video.key, video.size, video, container or video.container, None)
        return streams_for_choice(choice), container or video.container, preview.title, preview.thumbnail
    choices = quality_choices(preview, advanced=settings.advanced, bitrate=request.bitrate)
    if not choices:
        return [], container, preview.title, preview.thumbnail
    chosen = next((c for c in choices if not request.max_height or c.height <= request.max_height), choices[-1])
    return streams_for_choice(chosen), container or chosen.container, preview.title, preview.thumbnail


def _fetch_parallel_extras(request, settings, work, control, data):
    extras_dir = work / "extras"
    extras_dir.mkdir(parents=True, exist_ok=True)
    args = command(settings.channel, data) + [
        "--no-playlist", "--no-warnings", "--retries", str(min(settings.retries, 2)),
        "--skip-download", "-o", str(extras_dir / "item.%(ext)s"),
    ]
    if request.subtitles:
        pattern = ",".join(f"^{re.escape(lang)}$" for lang in request.subtitles)
        args.extend(["--write-subs", "--sub-langs", pattern])
        if request.automatic_subs:
            args.append("--write-auto-subs")
    if request.cover or request.thumbnail:
        args.append("--write-thumbnail")
    args.extend(["--", request.url])
    control.run(args, timeout=60)
    return list(extras_dir.iterdir())


def _embed_thumbnail(media_path, cover_path, work, control):
    ext = media_path.suffix.lower()
    if ext not in {".mp4", ".m4a", ".mp3"}:
        return media_path
    jpg_cover = work / "cover_embed.jpg"
    try:
        with Image.open(cover_path) as im:
            im.convert("RGB").save(jpg_cover, format="JPEG", quality=92)
    except (OSError, ValueError):
        return media_path
    out_path = work / ("embedded" + ext)
    args = [
        str(TOOLS / "ffmpeg.exe"), "-v", "error", "-nostdin", "-y",
        "-i", str(media_path), "-i", str(jpg_cover),
    ]
    if ext == ".mp3":
        args.extend(["-map", "0:a", "-map", "1", "-c", "copy", "-id3v2_version", "3"])
    else:
        args.extend(["-map", "0", "-map", "1", "-c", "copy", "-disposition:v:1", "attached_pic"])
    args.append(str(out_path))
    code, _ = control.run(args, timeout=60)
    if code == 0 and out_path.is_file() and out_path.stat().st_size:
        out_path.replace(media_path)
    return media_path


def parallel_files(request, settings, work, control, report, data):
    streams = request.streams
    if not streams:
        raise ParallelUnsupported()
    opener = build_opener(HTTPSHandler(context=ssl.create_default_context()))
    grand_total = sum(s.size for s in streams) if all(s.size > 0 for s in streams) else 0
    speed_tracker = deque()
    downloaded_paths = []
    offset = 0
    for idx, stream in enumerate(streams):
        control.check()
        path = download_parallel_stream(
            stream, work / f"stream-{idx}", settings, control, report,
            progress_offset=offset, grand_total=grand_total or stream.size,
            speed_tracker=speed_tracker, opener=opener,
        )
        downloaded_paths.append(path)
        offset += path.stat().st_size

    title = request.title or source_for(request.url)
    if request.audio:
        report("Обработка звука…", 0, 0, 0)
        ext = request.audio.lower()
        main_file = work / f"output.{ext}"
        if downloaded_paths[0].suffix.lower().lstrip(".") == ext:
            main_file = downloaded_paths[0]
        else:
            convert_audio(downloaded_paths[0], ext, main_file, control)
    elif len(downloaded_paths) == 2:
        report("Склейка файла…", 0, 0, 0)
        ext = (request.container or downloaded_paths[0].suffix.lstrip(".") or "mp4").lower()
        main_file = mux_streams(downloaded_paths[0], downloaded_paths[1], work / f"output.{ext}", control)
    else:
        main_file = downloaded_paths[0]
        target_ext = (request.container or "").lower()
        if target_ext in {"mp4", "webm", "mkv"} and main_file.suffix.lower().lstrip(".") != target_ext:
            converted = work / f"output.{target_ext}"
            code, log = control.run([
                str(TOOLS / "ffmpeg.exe"), "-v", "error", "-nostdin", "-y",
                "-i", str(main_file), "-c", "copy", str(converted),
            ], timeout=120)
            if code or not converted.is_file():
                raise EngineError(log_detail(log) or "Не удалось сменить контейнер.")
            main_file = converted

    result = [(main_file, title)]
    if request.subtitles or request.cover or request.thumbnail:
        sub_exts = {"vtt", "srt", "ass", "ttml", "lrc"}
        img_exts = {"jpg", "jpeg", "webp", "png", "avif"}
        extras = _fetch_parallel_extras(request, settings, work, control, data)
        cover_file = next((p for p in extras if p.is_file() and p.suffix.lower().lstrip(".") in img_exts), None)
        if request.thumbnail and cover_file:
            _embed_thumbnail(main_file, cover_file, work, control)
        for extra in extras:
            if not extra.is_file():
                continue
            ext = extra.suffix.lower().lstrip(".")
            if ext in sub_exts or (request.cover and ext in img_exts):
                suffix = extra.name[len("item"):]
                renamed = main_file.with_name(main_file.stem + suffix)
                extra.replace(renamed)
                lang = extra.name[len("item"):-len(extra.suffix)]
                result.append((renamed, title + lang))
    return result


def transfer(request, settings, work, control, report, data=APP_DATA, metadata=lambda _title, _cover: None):
    work.mkdir(parents=True, exist_ok=True)
    report("Получаю поток…", 0, 0, 0)
    if (not request.media and not request.indices and not request.audio and not request.streams
            and source_for(request.url) in {"Instagram", "TikTok"}):
        try:
            preview = social_preview(request.url)
        except (URLError, TimeoutError, ValueError):
            preview = None
        control.check()
        if preview and preview.media:
            request = replace(request, title=preview.title, media=preview.media,
                              indices=tuple(range(len(preview.media))))
            metadata(preview.title, preview.thumbnail)
    if request.media or request.indices:
        single_video_candidate = (
            (len(request.media) == 1 and request.media[0].kind == "video")
            or (not request.media and request.indices in ((), (0,)))
        )
        try:
            files = direct_files(request, settings, work, control, report)
        except (HTTPError, EngineError) as first:
            if isinstance(first, HTTPError) and first.code not in {403, 410}:
                raise
            if request.media:
                try:
                    files = direct_files(replace(request, media=[]), settings, work, control, report)
                except (URLError, ValueError, EngineError, TimeoutError) as second:
                    if single_video_candidate and request.indices in ((), (0,)):
                        files = engine_files(request, settings, work, control, report, data)
                    else:
                        raise second from first
            elif single_video_candidate and request.indices in ((), (0,)):
                files = engine_files(request, settings, work, control, report, data)
            else:
                raise
    elif not request.playlist:
        files = None
        if not request.streams:
            try:
                streams, container, title, thumb = resolve_streams_from_inspect(request, settings, control, data)
                control.check()
                if streams:
                    request = replace(
                        request,
                        streams=streams,
                        container=container or request.container,
                        title=request.title or title,
                        preview_image=request.preview_image or thumb,
                    )
                    if request.title:
                        metadata(request.title, request.preview_image)
            except (EngineError, URLError, TimeoutError, ValueError):
                control.check()
        if request.streams:
            try:
                files = parallel_files(request, settings, work, control, report, data)
            except HTTPError as first:
                control.check()
                if first.code in {403, 410}:
                    try:
                        streams, container, title, thumb = resolve_streams_from_inspect(request, settings, control, data)
                        control.check()
                        if streams:
                            refreshed = replace(
                                request,
                                streams=streams,
                                container=container or request.container,
                                title=request.title or title,
                                preview_image=request.preview_image or thumb,
                            )
                            files = parallel_files(refreshed, settings, work, control, report, data)
                    except (ParallelUnsupported, HTTPError, EngineError, URLError, TimeoutError):
                        control.check()
            except (ParallelUnsupported, EngineError, URLError, TimeoutError):
                control.check()
        if files is None:
            files = engine_files(request, settings, work, control, report, data)
    else:
        files = engine_files(request, settings, work, control, report, data)

    sub_ext = {".srt", ".vtt", ".ass", ".ttml", ".lrc"}
    img_ext = {".jpg", ".jpeg", ".webp", ".png", ".avif"}
    valid_files = [
        (file, title) for file, title in files
        if file.is_file() and file.stat().st_size and file.suffix.lower().lstrip(".") in MEDIA_EXT
    ]
    if not valid_files:
        raise EngineError("Движок не создал медиафайл.")
    control.check()
    video_or_audio = [
        (file, title) for file, title in valid_files
        if file.suffix.lower() not in sub_ext and file.suffix.lower() not in img_ext
    ]
    primary_list = video_or_audio if video_or_audio else [
        (file, title) for file, title in valid_files if file.suffix.lower() not in sub_ext
    ]
    if not primary_list:
        primary_list = valid_files
    primary_set = {file for file, _ in primary_list}
    companion_list = [(file, title) for file, title in valid_files if file not in primary_set]
    if not request.title and not request.playlist:
        metadata(primary_list[0][1], request.preview_image)
    report("Сохраняю файл…", 0, 0, 0)
    total_size = sum(file.stat().st_size for file, _ in valid_files)
    destination = Path(request.folder or settings.folder).expanduser()
    template = request.filename or settings.filename
    primary_count = len(primary_list)
    primary_stems = {}
    saved = []
    for index, (file, title) in enumerate(primary_list, 1):
        title = title or request.title or "Медиа"
        stem = template.replace("{title}", title).replace("{source}", source_for(request.url)) if template else title
        if template and primary_count > 1:
            stem = f"{stem} {index}"
        target = save_unique(file, destination, stem)
        primary_stems[file.stem] = target.stem
        saved.append(str(target))
    for file, title in companion_list:
        matched_base = next(
            (base for base in sorted(primary_stems, key=len, reverse=True) if file.name.startswith(base + ".")),
            None,
        )
        if matched_base is not None:
            stem = primary_stems[matched_base] + file.stem[len(matched_base):]
        else:
            title = title or request.title or "Медиа"
            stem = template.replace("{title}", title).replace("{source}", source_for(request.url)) if template else title
            if template and file.suffix.lower() in sub_ext and "." in file.stem:
                stem += file.stem[file.stem.find("."):]
        saved.append(str(save_unique(file, destination, stem)))
    if not saved:
        raise EngineError("Движок не создал медиафайл.")
    try:
        shutil.rmtree(work)
    except OSError:
        pass
    return saved, total_size


def update_engine(channel, data=APP_DATA, control=None):
    if channel not in {"stable", "nightly"}:
        raise ValueError("Выберите стабильный или тестовый канал.")
    control = control or Control()
    target = data / "engine" / channel
    target.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target) as directory:
        candidate = Path(directory) / "yt-dlp.exe"
        shutil.copy2(executable(channel, data), candidate)
        code, log = control.run([str(candidate), "--ignore-config", "--update-to", channel], timeout=160)
        if code:
            raise EngineError(log_detail(log))
        code, version = control.run([str(candidate), "--ignore-config", "--version"], timeout=30)
        if code or not re.fullmatch(r"\d{4}\.\d{2}\.\d{2}(?:\.\d+)?", version.strip()):
            raise EngineError("Обновлённый движок не запускается.")
        os.replace(candidate, target / "yt-dlp.exe")
        return version.strip()

