from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit, urlunsplit
import errno
import os
import re
import shutil
import tempfile


def matches_host(host, domains):
    return any(host == name or host.endswith("." + name) for name in domains)


def source_for(url):
    host = urlsplit(url).hostname or ""
    if matches_host(host, ("youtube.com", "youtu.be")):
        return "YouTube"
    if matches_host(host, ("instagram.com", "instagr.am", "ig.me")):
        return "Instagram"
    if matches_host(host, ("tiktok.com",)):
        return "TikTok"
    return "Другая ссылка"


def is_playlist(url):
    link = urlsplit(url)
    return source_for(url) == "YouTube" and link.path.rstrip("/") == "/playlist" and bool(parse_qs(link.query).get("list"))


def normalized_url(url):
    cleaned = url.strip()
    link = urlsplit(cleaned)
    if link.scheme not in {"http", "https"} or not link.hostname or link.username or link.password:
        raise ValueError("Введите ссылку на видео или публикацию.")
    if link.port not in (None, 80, 443):
        raise ValueError("Ссылка содержит нестандартный порт.")
    query = link.query
    source = source_for(cleaned)
    if source == "YouTube":
        values = parse_qs(query)
        keys = ("list",) if is_playlist(cleaned) else ("v",)
        query = urlencode([(key, values[key][0]) for key in keys if key in values])
    elif source in {"Instagram", "TikTok"}:
        query = ""
    return urlunsplit((link.scheme, link.netloc.lower(), link.path or "/", query, ""))


def extract_links(text):
    result = {}
    for link in re.findall(r'https?://[^\s<>"«»]+', text, re.IGNORECASE):
        try:
            result[normalized_url(link.rstrip(".,!;:)]}'\""))] = None
        except ValueError:
            continue
    return list(result)


@dataclass
class Preferences:
    advanced: bool = False
    quality: int = 720
    youtube_quality: int = 720
    platform_quality: bool = False
    bitrate: int = 0
    remember: bool = False
    last_height: int = 720
    last_audio: str = ""
    last_format: str = ""
    share_mode: str = "choose"
    parallel: int = 2
    connections: int = 16
    retries: int = 2
    wifi_only: bool = False
    large: bool = True
    theme: str = "dark"
    channel: str = "stable"
    folder: str = field(default_factory=lambda: str(Path.home() / "Downloads" / "Скачай"))
    filename: str = ""
    notifications: bool = True


@dataclass(frozen=True)
class Media:
    url: str
    kind: str
    headers: dict = field(default_factory=dict)


@dataclass(frozen=True)
class StreamSpec:
    url: str
    kind: str
    ext: str
    size: int = 0
    headers: dict = field(default_factory=dict)


@dataclass(frozen=True)
class Track:
    key: str
    container: str
    video: str
    audio: str
    height: int
    fps: float
    bitrate: float
    size: int
    language: str
    channels: int = 0
    language_preference: float = 0
    url: str = ""
    protocol: str = ""
    headers: tuple = ()
    abr: float = 0
    exact_size: int = 0

    @property
    def compatible(self):
        return self.container == "mp4" and self.video.startswith(("avc1", "h264"))


@dataclass
class Preview:
    url: str
    title: str
    source: str
    thumbnail: str = ""
    duration: int = 0
    views: int = 0
    tracks: list[Track] = field(default_factory=list)
    subtitles: dict = field(default_factory=dict)
    media: list[Media] = field(default_factory=list)
    playlist_count: int = 0
    description: str = ""


def number(value):
    return value if isinstance(value, (int, float)) and 0 <= value < float("inf") else 0


def parse_metadata(info, url):
    duration = int(number(info.get("duration")))
    tracks = []
    for item in info.get("formats") or []:
        key = item.get("format_id", "")
        if not re.fullmatch(r"[A-Za-z0-9._-]+", key) or item.get("has_drm"):
            continue
        ext = (item.get("ext") or "").lower()
        if ext in {"mhtml", "jpg", "jpeg", "png", "webp", "vtt", "srt", "json", "ttml"} or item.get("protocol") == "mhtml":
            continue
        raw_vcodec = item.get("vcodec")
        raw_acodec = item.get("acodec")
        if raw_vcodec == "none" and raw_acodec == "none":
            continue
        height, width = number(item.get("height")), number(item.get("width"))
        if raw_vcodec == "none":
            video = "none"
        elif raw_vcodec:
            video = raw_vcodec
        elif not height and not width and ext in {"m4a", "mp3", "ogg", "opus", "aac", "flac", "wav"}:
            video = "none"
        else:
            video = "unknown"
        audio = "none" if raw_acodec == "none" else (raw_acodec or "unknown")
        if video == audio == "none":
            continue
        if height and width and width < height:
            height = width
        tbr = number(item.get("tbr")) or number(item.get("vbr")) or number(item.get("abr"))
        abr = number(item.get("abr"))
        vbr = number(item.get("vbr")) or max(0, tbr - abr)
        exact_size = int(number(item.get("filesize")))
        size = exact_size or number(item.get("filesize_approx")) or duration * tbr * 125
        raw_lp = item.get("language_preference")
        lang_pref = raw_lp if isinstance(raw_lp, (int, float)) else -10
        protocol = (item.get("protocol") or "").lower()
        track_url = item.get("url") or ""
        raw_headers = item.get("http_headers") or {}
        headers = (
            tuple(sorted((str(k), str(v)) for k, v in raw_headers.items()))
            if isinstance(raw_headers, dict) else ()
        )
        tracks.append(Track(key, ext, video, audio,
                            int(height), number(item.get("fps")), vbr, int(size),
                            item.get("language") or "", int(number(item.get("audio_channels"))),
                            lang_pref, track_url, protocol, headers, abr, exact_size))
    subs = {name: False for name in (info.get("automatic_captions") or {}) if name != "live_chat"}
    subs.update({name: True for name in (info.get("subtitles") or {}) if name != "live_chat"})
    return Preview(url, info.get("title") or "Публикация", source_for(url),
                   info.get("thumbnail") or "", duration, int(number(info.get("view_count"))),
                   tracks, subs, playlist_count=int(number(info.get("playlist_count"))),
                   description=info.get("description") or "")


@dataclass(frozen=True)
class Choice:
    height: int
    selector: str
    size: int
    track: Track
    container: str
    audio_track: Track | None = None


def pair_track(video, tracks, silent=False, preferred=""):
    if silent or video.audio != "none":
        return Choice(video.height, video.key, video.size, video, video.container, None)
    audio = [a for a in tracks if a.video == "none" and a.audio != "none"]
    if preferred:
        audio = [a for a in audio if a.key == preferred]
    if not audio:
        return None
    same = [a for a in audio if a.container == ("m4a" if video.container == "mp4" else video.container)]
    selected = max(same or audio, key=audio_rank)
    container = video.container if selected in same else "mkv"
    size = video.size + selected.size if video.size and selected.size else 0
    return Choice(video.height, video.key + "+" + selected.key, size, video, container, selected)


def audio_rank(track):
    is_https = track.protocol in {"https", "http", ""}
    not_drc = not track.key.endswith("-drc")
    return is_https, not_drc, track.language_preference, track.channels <= 2, track.abr, track.size


def _is_direct_track(track):
    return (
        track is not None
        and track.protocol in {"https", "http"}
        and track.url.startswith(("http://", "https://"))
    )


def streams_for_choice(choice):
    if not choice:
        return []
    video = choice.track
    audio = choice.audio_track
    if not _is_direct_track(video):
        return []
    if audio is None:
        kind = "video" if video.audio == "none" else "muxed"
        return [StreamSpec(video.url, kind, video.container, video.exact_size, dict(video.headers))]
    if not _is_direct_track(audio):
        return []
    return [
        StreamSpec(video.url, "video", video.container, video.exact_size, dict(video.headers)),
        StreamSpec(audio.url, "audio", audio.container, audio.exact_size, dict(audio.headers)),
    ]


def streams_for_audio(track):
    if not _is_direct_track(track):
        return []
    return [StreamSpec(track.url, "audio", track.container, track.exact_size, dict(track.headers))]


def deduplicated_audio_tracks(tracks):
    audio = [t for t in tracks if t.audio != "none" and t.video == "none"]
    keys = {t.key for t in audio}
    filtered = [
        t for t in audio
        if not (t.key.endswith("-drc") and t.key[:-4] in keys)
    ]
    return sorted(filtered, key=audio_rank, reverse=True)


LANGUAGE_NAMES = {
    "ru": "Русский", "en": "Английский", "uk": "Украинский", "be": "Белорусский",
    "kk": "Казахский", "de": "Немецкий", "fr": "Французский", "es": "Испанский",
    "it": "Итальянский", "pt": "Португальский", "ja": "Японский", "ko": "Корейский",
    "zh": "Китайский", "ar": "Арабский", "tr": "Турецкий", "pl": "Польский",
    "nl": "Нидерландский", "sv": "Шведский", "cs": "Чешский", "he": "Иврит",
    "iw": "Иврит", "hi": "Хинди", "id": "Индонезийский", "vi": "Вьетнамский",
    "th": "Тайский", "az": "Азербайджанский", "uz": "Узбекский", "ka": "Грузинский",
    "hy": "Армянский",
}


def language_label(code):
    if not code:
        return "Язык не указан"
    raw = str(code).strip()
    base = re.split(r"[-_]", raw, maxsplit=1)[0].lower()
    name = LANGUAGE_NAMES.get(base)
    if not name:
        return raw
    if raw.lower() == base:
        return name
    return f"{name} ({raw})"


STANDARD_HEIGHTS = (2160, 1440, 1080, 720, 480, 360, 240)
CODEC_INFO = {
    "Авто": "Лучший доступный кодек",
    "H.264": "Универсальный — работает везде",
    "VP9": "Высокое качество и плавность",
    "AV1": "Экономичный — минимальный размер",
}
BITRATE_PRESETS = (
    ("Без ограничения", 0),
    ("До 16 Мбит/с", 16000),
    ("До 8 Мбит/с", 8000),
    ("До 4 Мбит/с", 4000),
    ("До 2 Мбит/с", 2000),
    ("До 1 Мбит/с", 1000),
)


def track_codec_name(track):
    value = track.video if track.video != "none" else track.audio
    if value in {"", "unknown", "none"}:
        return "Авто"
    for name, label in (
        ("avc", "H.264"), ("h264", "H.264"),
        ("hev", "H.265"), ("hvc", "H.265"),
        ("av01", "AV1"), ("vp09", "VP9"), ("vp9", "VP9"),
        ("mp4a", "AAC"), ("opus", "Opus"),
    ):
        if value.startswith(name):
            return label
    return value


def deduplicated_video_tracks(tracks, silent=False):
    candidates = sorted(
        (t for t in tracks if t.height and t.video != "none" and (not silent or t.audio == "none")),
        key=lambda t: (-t.height, -t.fps, t.protocol not in {"https", "http", ""}, t.container, t.key),
    )
    seen_specs = set()
    result = []
    for track in candidates:
        spec = (track.height, round(track.fps), track_codec_name(track), track.container)
        is_direct = track.protocol in {"https", "http", ""}
        if not is_direct and spec in seen_specs:
            continue
        if is_direct:
            seen_specs.add(spec)
        result.append(track)
    return result


@dataclass
class FormatResolution:
    choice: Choice | None
    exact: bool
    fallback_note: str
    all_heights: tuple[int, ...]
    compatible_heights: set[int]
    all_fps: tuple[int, ...]
    compatible_fps: set[int]
    all_codecs: tuple[str, ...]
    compatible_codecs: set[str]
    all_containers: tuple[str, ...]
    compatible_containers: set[str]
    disabled_reasons: dict[tuple[str, object], str]
    paired_choices: tuple[Choice, ...] = ()


def resolve_format_selection(
    preview, *, mode="video_audio", height=0, fps=0,
    codec_pref="Авто", container_pref="Авто", max_bitrate=0, audio_key="",
):
    silent = mode == "video_only"
    raw_videos = deduplicated_video_tracks(preview.tracks, silent=silent)
    paired = []
    for track in raw_videos:
        choice = pair_track(track, preview.tracks, silent=silent, preferred=audio_key)
        if choice:
            paired.append(choice)

    all_heights = tuple(sorted({c.height for c in paired}, reverse=True))
    all_fps = tuple(sorted({round(c.track.fps) for c in paired if c.track.fps}))
    all_codecs = tuple(sorted({track_codec_name(c.track) for c in paired if track_codec_name(c.track) != "Авто"}))
    all_containers = tuple(sorted({c.container.upper() for c in paired if c.container}))

    def matches(c, *, use_height=True, use_fps=True, use_codec=True, use_container=True, use_bitrate=True):
        if use_height and height and c.height != height:
            return False
        if use_fps and fps and (not c.track.fps or abs(c.track.fps - fps) >= 0.75):
            return False
        if use_codec and codec_pref != "Авто" and track_codec_name(c.track) != codec_pref:
            return False
        if use_container and container_pref != "Авто" and c.container.upper() != container_pref:
            return False
        if use_bitrate and max_bitrate and not (0 < c.track.bitrate <= max_bitrate):
            return False
        return True

    compatible_heights = {c.height for c in paired if matches(c, use_height=False)}
    compatible_fps = {round(c.track.fps) for c in paired if c.track.fps and matches(c, use_fps=False)}
    compatible_codecs = {
        track_codec_name(c.track) for c in paired
        if track_codec_name(c.track) != "Авто" and matches(c, use_codec=False)
    }
    compatible_containers = {c.container.upper() for c in paired if c.container and matches(c, use_container=False)}

    disabled_reasons = {}
    max_h = max(all_heights, default=0)
    for h_opt in STANDARD_HEIGHTS:
        if h_opt not in all_heights:
            if max_h and h_opt > max_h:
                disabled_reasons[("height", h_opt)] = f"Видео доступно максимум до {max_h}p"
            else:
                disabled_reasons[("height", h_opt)] = f"Разрешение {h_opt}p недоступно для этого видео"
        elif h_opt not in compatible_heights:
            disabled_reasons[("height", h_opt)] = f"{h_opt}p недоступно с выбранным кодеком или контейнером"

    for f_opt in all_fps:
        if f_opt not in compatible_fps:
            disabled_reasons[("fps", f_opt)] = f"{f_opt} к/с недоступно для выбранного качества или кодека"

    for c_opt in ("H.264", "VP9", "AV1"):
        if c_opt not in all_codecs:
            disabled_reasons[("codec", c_opt)] = f"Кодек {c_opt} недоступен для этого видео"
        elif c_opt not in compatible_codecs:
            avail_conts = sorted({
                c.container.upper() for c in paired
                if track_codec_name(c.track) == c_opt and (not height or c.height == height)
            })
            hint = ", ".join(avail_conts) if avail_conts else "другими параметрами"
            disabled_reasons[("codec", c_opt)] = f"Для {c_opt} выберите {hint} или контейнер «Авто»"

    for cont_opt in all_containers:
        if cont_opt not in compatible_containers:
            if codec_pref != "Авто":
                avail = sorted({c.container.upper() for c in paired if track_codec_name(c.track) == codec_pref})
                avail_str = " или ".join(avail) if avail else "Авто"
                disabled_reasons[("container", cont_opt)] = f"Для {codec_pref} доступен контейнер {avail_str}"
            else:
                disabled_reasons[("container", cont_opt)] = f"Контейнер {cont_opt} недоступен для выбранных параметров"

    exact_matches = [c for c in paired if matches(c)]
    if exact_matches:
        best = min(
            exact_matches,
            key=lambda c: (
                c.track.protocol not in {"https", "http", ""},
                -c.height if not height else 0,
                not (c.track.compatible and c.container == "mp4"),
                not c.track.compatible,
                abs(c.track.fps - 30) if not fps else 0,
                c.track.bitrate,
            ),
        )
        return FormatResolution(
            best, True, "", all_heights, compatible_heights, all_fps, compatible_fps,
            all_codecs, compatible_codecs, all_containers, compatible_containers,
            disabled_reasons, tuple(paired),
        )

    if not paired:
        return FormatResolution(
            None, False, "Подходящих форматов с такими параметрами не найдено.",
            all_heights, compatible_heights, all_fps, compatible_fps,
            all_codecs, compatible_codecs, all_containers, compatible_containers,
            disabled_reasons, (),
        )

    def proximity_key(c):
        bitrate_miss = bool(max_bitrate and not (0 < c.track.bitrate <= max_bitrate))
        height_diff = abs(c.height - height) if height else -c.height
        codec_miss = codec_pref != "Авто" and track_codec_name(c.track) != codec_pref
        cont_miss = container_pref != "Авто" and c.container.upper() != container_pref
        fps_miss = bool(fps and (not c.track.fps or abs(c.track.fps - fps) >= 0.75))
        return (
            bitrate_miss,
            height_diff,
            cont_miss and codec_miss,
            codec_miss,
            cont_miss,
            fps_miss,
            c.track.protocol not in {"https", "http", ""},
            not (c.track.compatible and c.container == "mp4"),
            c.track.bitrate,
        )

    nearest = min(paired, key=proximity_key)
    fps_txt = f" · {nearest.track.fps:g} к/с" if nearest.track.fps else ""
    note = (
        f"Точной комбинации нет — подобран ближайший вариант: "
        f"{nearest.height}p{fps_txt} · {nearest.container.upper()} ({track_codec_name(nearest.track)})"
    )
    return FormatResolution(
        nearest, False, note, all_heights, compatible_heights, all_fps, compatible_fps,
        all_codecs, compatible_codecs, all_containers, compatible_containers,
        disabled_reasons, tuple(paired),
    )


def preset_parameters(preview, preset, settings, mode="video_audio"):
    res = resolve_format_selection(preview, mode=mode)
    heights = res.all_heights
    if not heights:
        return {"height": 0, "fps": 0, "codec": "Авто", "container": "Авто", "bitrate": 0}
    codecs = set(res.all_codecs)
    containers = set(res.all_containers)

    if preset == "max":
        return {"height": heights[0], "fps": 0, "codec": "Авто", "container": "Авто", "bitrate": 0}
    if preset == "compact":
        chosen_h = next((h for h in heights if h <= 480), heights[-1])
        for pref_codec in ("AV1", "VP9"):
            if any(c.height == chosen_h and track_codec_name(c.track) == pref_codec for c in res.paired_choices):
                return {"height": chosen_h, "fps": 0, "codec": pref_codec, "container": "Авто", "bitrate": 0}
        return {"height": chosen_h, "fps": 0, "codec": "Авто", "container": "Авто", "bitrate": 0}
    if preset == "phone":
        chosen_h = next((h for h in heights if h <= 720), heights[-1])
    else:
        # recommended
        target = settings.youtube_quality if settings.platform_quality and preview.source == "YouTube" else settings.quality
        if not target:
            target = 720
        chosen_h = next((h for h in heights if h <= target), heights[-1])

    has_mp4_h264 = any(
        c.height == chosen_h and track_codec_name(c.track) == "H.264" and c.container.upper() == "MP4"
        for c in res.paired_choices
    )
    return {
        "height": chosen_h,
        "fps": 0,
        "codec": "H.264" if has_mp4_h264 else ("H.264" if "H.264" in codecs else "Авто"),
        "container": "MP4" if has_mp4_h264 else ("MP4" if "MP4" in containers else "Авто"),
        "bitrate": 0,
    }


def quality_choices(preview, *, advanced=False, silent=False, bitrate=0, preferred=""):
    videos = [t for t in preview.tracks if t.height and t.video != "none"
              and (not silent or t.audio == "none") and (not bitrate or 0 < t.bitrate <= bitrate)]
    if not advanced:
        compatible = [t for t in videos if t.compatible]
        if compatible:
            videos = compatible
    choices = []
    for height in sorted({t.height for t in videos}, reverse=True):
        options = sorted((t for t in videos if t.height == height),
                         key=lambda t: (t.protocol not in {"https", "http", ""}, not t.compatible,
                                        abs(t.fps - 30), t.audio == "none", t.bitrate))
        for track in options:
            choice = pair_track(track, preview.tracks, silent, preferred)
            if choice:
                choices.append(choice)
                break
    return choices


def format_size(value, approximate=True):
    if not value:
        return "—"
    if value >= 10**9:
        amount, unit = f"{value / 10**9:.1f}", "ГБ"
    elif value >= 10**6:
        mb = value / 10**6
        amount, unit = (f"{mb:.1f}" if mb < 10 else f"{mb:.0f}"), "МБ"
    else:
        amount, unit = f"{max(1, value / 1000):.0f}", "КБ"
    return ("≈" if approximate else "") + amount.replace(".", ",") + " " + unit


def safe_name(value):
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f%]', "_", str(value)).strip(" .")[:120].rstrip(" .")
    if not name:
        return "Медиа"
    if re.fullmatch(r"(CON|PRN|AUX|NUL|COM[0-9¹²³]|LPT[0-9¹²³])", name.split(".")[0].rstrip(), re.IGNORECASE):
        name = "_" + name
    return name


def save_unique(source, destination, stem):
    destination.mkdir(parents=True, exist_ok=True)
    stem, suffix = safe_name(stem), source.suffix.lower()
    temp = source
    try:
        if os.stat(source).st_dev != os.stat(destination).st_dev:
            with tempfile.NamedTemporaryFile(dir=destination, suffix=".part", delete=False) as opened:
                temp = Path(opened.name)
                with source.open("rb") as original:
                    shutil.copyfileobj(original, opened, length=1024 * 1024)
        for index in range(1, 10001):
            target = destination / (stem + (f" ({index})" if index > 1 else "") + suffix)
            try:
                if os.name == "nt":
                    temp.rename(target)
                else:
                    os.link(temp, target)
                    temp.unlink()
            except FileExistsError:
                continue
            if source != temp:
                source.unlink()
            return target
        raise OSError(errno.EEXIST, "В папке слишком много файлов с таким именем.")
    finally:
        if source != temp:
            temp.unlink(missing_ok=True)


@dataclass
class Request:
    url: str
    title: str = ""
    selector: str = ""
    container: str = ""
    audio: str = ""
    subtitles: tuple = ()
    automatic_subs: bool = False
    thumbnail: bool = False
    cover: bool = False
    playlist: bool = False
    folder: str = ""
    filename: str = ""
    preview_image: str = ""
    media: list[Media] = field(default_factory=list)
    streams: list[StreamSpec] = field(default_factory=list)
    indices: tuple[int, ...] = ()
    max_height: int = 0
    bitrate: int = 0
    size: int = 0


def best_selector(bitrate):
    limit = f"[tbr<={bitrate}]" if bitrate else ""
    return (f"bv{limit}[vcodec^=avc1]+ba[ext=m4a]/b{limit}[ext=mp4][vcodec^=avc1]"
            f"/bv{limit}+ba/b{limit}")


def download_arguments(request, settings):
    arguments = ["--yes-playlist" if request.playlist else "--no-playlist",
                 "--newline", "--no-colors", "--no-simulate", "--continue",
                 "--retries", str(settings.retries), "--fragment-retries", str(settings.retries),
                 "--concurrent-fragments", str(settings.connections), "--abort-on-unavailable-fragments"]
    if request.selector:
        selector = request.selector
    elif request.audio:
        selector = "ba[ext=m4a]/ba/b" if request.audio in {"m4a", "mp3"} else "ba[acodec^=opus]/ba/b"
    elif source_for(request.url) == "YouTube":
        selector = best_selector(request.bitrate)
        if request.max_height:
            # yt-dlp's "res" is the short side of the frame, as in YouTube's own labels: a 720x1280 Short is 720p.
            # A [height<=720] filter would have taken it for 1280p and downloaded 360p instead.
            arguments.extend(["-S", f"res:{request.max_height}"])
    else:
        selector = "bv[vcodec^=avc1]+ba[ext=m4a]/b[ext=mp4]/b/bv+ba"
    arguments.extend(["-f", selector])
    if request.audio:
        arguments.extend(["-x", "--audio-format", request.audio])
        if request.audio == "mp3":
            arguments.extend(["--audio-quality", "128K"])
    elif request.container in {"mp4", "webm", "mkv"}:
        arguments.extend(["--merge-output-format", request.container])
    if request.subtitles:
        pattern = ",".join(f"^{re.escape(lang)}$" for lang in request.subtitles)
        arguments.extend(["--write-subs", "--sub-langs", pattern])
        if request.automatic_subs:
            arguments.append("--write-auto-subs")
    if request.thumbnail and request.container != "webm":
        arguments.append("--embed-thumbnail")
    elif request.thumbnail and request.container == "webm":
        arguments.append("--write-thumbnail")
    if request.cover and "--write-thumbnail" not in arguments:
        arguments.append("--write-thumbnail")
    return arguments

