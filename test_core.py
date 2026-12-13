import hashlib
import json
import unittest
from email.message import Message
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from urllib.error import HTTPError
import zipfile

from engine import (
    Control, EngineError, ParallelUnsupported, direct_item, download_parallel_stream,
    engine_files, error_message, transfer,
)
from model import (
    Media, Preferences, Preview, Request, StreamSpec, Track, audio_rank,
    deduplicated_audio_tracks, download_arguments, extract_links, format_size,
    is_playlist, language_label, normalized_url, parse_metadata, preset_parameters,
    quality_choices, resolve_format_selection, safe_name, save_unique,
    track_codec_name,
)
from social import instagram_is_video, instagram_media, instagram_polaris, tiktok_media
from storage import Job, Store
from updater import (
    CHECKSUM_ASSET, RELEASE_ASSET, UpdateInfo, check_app_update,
    download_and_stage_update, is_newer, launch_windows_updater, parse_version,
)


class DownloaderTests(unittest.TestCase):
    def test_video_in_playlist_is_single(self):
        video = "https://www.youtube.com/watch?v=jMVf1Jsp3oo&list=PLexample"
        self.assertFalse(is_playlist(video))
        self.assertFalse(is_playlist("https://youtu.be/jMVf1Jsp3oo?list=PLexample"))
        self.assertTrue(is_playlist("https://www.youtube.com/playlist?list=PLexample"))
        self.assertEqual(normalized_url(video), "https://www.youtube.com/watch?v=jMVf1Jsp3oo")
        self.assertEqual(extract_links("Ссылка: " + video + "\n" + video), [normalized_url(video)])

    def test_formats_keep_one_compatible_choice_per_resolution(self):
        preview = parse_metadata({
            "id": "example", "duration": 60,
            "formats": [
                {"format_id": "a", "ext": "m4a", "vcodec": "none", "acodec": "mp4a.40.2", "filesize": 1000},
                {"format_id": "22", "height": 720, "fps": 30, "ext": "mp4", "vcodec": "avc1", "acodec": "mp4a", "filesize": 7000},
                {"format_id": "136", "height": 720, "fps": 30, "ext": "mp4", "vcodec": "avc1", "acodec": "none", "filesize": 8000},
                {"format_id": "137", "height": 1080, "fps": 30, "ext": "mp4", "vcodec": "avc1", "acodec": "none", "filesize": 12000},
                {"format_id": "248", "height": 1080, "ext": "webm", "vcodec": "vp9", "acodec": "none", "filesize": 10000},
                {"format_id": "18", "height": 360, "ext": "mp4", "vcodec": "avc1", "acodec": "mp4a", "filesize": 2500},
            ],
        }, "https://youtu.be/jMVf1Jsp3oo")
        self.assertEqual([(choice.height, choice.selector, choice.size) for choice in quality_choices(preview)], [
            (1080, "137+a", 13000), (720, "22", 7000), (360, "18", 2500),
        ])
        self.assertEqual([choice.selector for choice in quality_choices(preview, silent=True)], ["137", "136"])
        self.assertEqual(format_size(1600000), "≈1,6 МБ")

    def test_download_uses_selected_ids_and_options(self):
        request = Request(
            "https://youtu.be/jMVf1Jsp3oo?list=PLexample",
            selector="137+140", container="mp4", subtitles=("ru", "en"), thumbnail=True,
        )
        args = download_arguments(request, Preferences(connections=12, retries=3))
        self.assertIn("--no-playlist", args)
        self.assertEqual(args[args.index("-f") + 1], "137+140")
        self.assertEqual(args[args.index("--sub-langs") + 1], "^ru$,^en$")
        self.assertIn("--embed-thumbnail", args)
        self.assertEqual(args[args.index("--concurrent-fragments") + 1], "12")
        self.assertEqual(args[args.index("--retries") + 1], "3")
        self.assertIn("--yes-playlist", download_arguments(Request("https://www.youtube.com/playlist?list=PLexample", playlist=True), Preferences()))

    def test_automatic_youtube_quality_counts_the_short_side_of_vertical_videos(self):
        args = download_arguments(Request("https://www.youtube.com/shorts/ht6N8a3bddk", max_height=720, bitrate=4000), Preferences())
        self.assertEqual(args[args.index("-S") + 1], "res:720")
        selector = args[args.index("-f") + 1]
        self.assertNotIn("height", selector)
        self.assertIn("[tbr<=4000]", selector)
        self.assertNotIn("-S", download_arguments(Request("https://www.youtube.com/watch?v=x"), Preferences()))
        self.assertNotIn("-S", download_arguments(Request("https://www.youtube.com/watch?v=x", selector="137+140", max_height=720), Preferences()))

    def test_unicode_paths_and_duplicate_names(self):
        self.assertEqual(safe_name("CON"), "_CON")
        self.assertEqual(safe_name("Видео: о Скачай"), "Видео_ о Скачай")
        with TemporaryDirectory() as folder:
            source = Path(folder) / "temp.mp4"
            destination = Path(folder) / "результаты"
            for data in (b"first", b"second"):
                source.write_bytes(data)
                save_unique(source, destination, "Видео")
            self.assertEqual((destination / "Видео.mp4").read_bytes(), b"first")
            self.assertEqual((destination / "Видео (2).mp4").read_bytes(), b"second")

    def test_social_carousels_and_host_boundaries(self):
        instagram = '<script type="application/json">{"shortcode":"code","edge_sidecar_to_children":{"edges":[{"node":{"display_url":"https://scontent.cdninstagram.com/a.jpg"}},{"node":{"video_url":"https://scontent.cdninstagram.com/b.mp4"}},{"node":{"display_url":"https://cdninstagram.com.invalid/x.jpg"}}]}}</script>'
        self.assertEqual([m.kind for m in instagram_media(instagram, "code")], ["image", "video"])
        tiktok = '<script id="__UNIVERSAL_DATA_FOR_REHYDRATION__">{"itemStruct":{"id":"123","imagePost":{"images":[{"imageURL":{"urlList":["https://p.tiktokcdn.com/a.jpg"]}},{"imageURL":{"urlList":["https://p.tiktokcdn.com/b.jpg"]}}]}}}</script>'
        self.assertEqual([m.kind for m in tiktok_media(tiktok, "123")], ["image", "image"])

    def test_direct_download_resumes_with_a_validator(self):
        with TemporaryDirectory() as folder:
            target = Path(folder) / "media"
            target.with_suffix(".part").write_bytes(b"1234")
            target.with_suffix(".resume").write_text('"unchanged"', encoding="utf-8")
            with BytesIO(b"5678") as response:
                response.headers = Message()
                response.headers["Content-Type"] = "video/mp4"
                response.headers["Content-Range"] = "bytes 4-7/8"
                response.headers["Content-Length"] = "4"
                response.status = 206
                media = Media("https://a.tiktokcdn.com/video", "video")
                with patch("engine.open_url", return_value=response) as opener:
                    result = direct_item(media, target, "TikTok", Control(), lambda *_: None)
            self.assertEqual(opener.call_args.args[2]["Range"], "bytes=4-")
            self.assertEqual(opener.call_args.args[2]["If-Range"], '"unchanged"')
            self.assertEqual(result.read_bytes(), b"12345678")

    def test_recovery_preserves_selection_and_excludes_signed_media(self):
        with TemporaryDirectory() as folder:
            store = Store(Path(folder))
            store.jobs.append(Job(Request(
                "https://vt.tiktok.com/ZSs1oDTFY/", indices=(1,),
                media=[Media("https://a.tiktokcdn.com/private?token=example", "image", {"Cookie": "secret"})],
            ), state="running"))
            store.save()
            self.assertNotIn("token=example", store.jobs_path.read_text(encoding="utf-8"))
            restored = Store(Path(folder)).jobs[0]
            self.assertEqual(restored.request.indices, (1,))
            self.assertFalse(restored.request.media)
            self.assertEqual(restored.state, "interrupted")

    def test_parse_metadata_keeps_unknown_codecs_and_skips_storyboards(self):
        preview = parse_metadata({
            "title": "Demo", "duration": 10,
            "formats": [
                {"format_id": "sb0", "ext": "mhtml", "protocol": "mhtml", "vcodec": "none", "acodec": "none"},
                {"format_id": "none0", "ext": "mp4", "vcodec": "none", "acodec": "none", "height": 720},
                {"format_id": "mux0", "ext": "mp4", "height": 720, "vcodec": None, "acodec": None},
                {"format_id": "aud0", "ext": "m4a", "vcodec": None, "acodec": None},
            ],
        }, "https://example.com/v")
        self.assertEqual([(t.key, t.video, t.audio) for t in preview.tracks], [
            ("mux0", "unknown", "unknown"),
            ("aud0", "none", "unknown"),
        ])
        choices = quality_choices(preview)
        self.assertEqual([(c.height, c.selector) for c in choices], [(720, "mux0")])

    def test_instagram_media_prefers_matching_shortcode(self):
        doc = (
            '<script type="application/json">{"shortcode":"OTHER","display_url":"https://scontent.cdninstagram.com/wrong.jpg"}</script>'
            '<script type="application/json">{"shortcode":"TARGET","display_url":"https://scontent.cdninstagram.com/right.jpg"}</script>'
        )
        self.assertEqual([m.url for m in instagram_media(doc, "TARGET")], [
            "https://scontent.cdninstagram.com/right.jpg",
        ])

    def test_engine_files_handles_brackets_and_companion_extensions(self):
        with TemporaryDirectory() as folder:
            stage = Path(folder) / "stage"
            stage.mkdir()
            mp4 = stage / "00001-vid[1].mp4"
            vtt = stage / "00001-vid[1].ru.vtt"
            jpg = stage / "00001-vid[1].jpeg"

            def fake_run(_self, _args, *, line=None, timeout=None):
                mp4.write_bytes(b"video")
                vtt.write_text("WEBVTT", encoding="utf-8")
                jpg.write_bytes(b"cover")
                line(f"SK_FILE\t{json.dumps(str(mp4))}\t{json.dumps('Demo')}")
                return 0, ""

            with patch.object(Control, "run", fake_run):
                files = engine_files(
                    Request("https://example.com/v"), Preferences(), stage, Control(), lambda *_: None, Path(folder),
                )
            names = [path.name for path, _ in files]
            self.assertEqual(names[0], "00001-vid[1].mp4")
            self.assertIn("00001-vid[1].ru.vtt", names)
            self.assertIn("00001-vid[1].jpeg", names)

    def test_transfer_matches_companion_stems_and_falls_back_when_media_empty(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            work = root / "work"
            dest = root / "out"
            work.mkdir()
            mp4 = work / "00001-abc.mp4"
            vtt = work / "00001-abc.ru.vtt"
            jpg = work / "00001-abc.jpg"
            mp4.write_bytes(b"video")
            vtt.write_text("WEBVTT", encoding="utf-8")
            jpg.write_bytes(b"cover")

            req = Request("https://www.tiktok.com/@u/video/123", indices=(0,), folder=str(dest), filename="Мой ролик")
            with patch("engine.direct_files", side_effect=HTTPError(req.url, 403, "Forbidden", Message(), None)):
                with patch("engine.engine_files", return_value=[(mp4, "Demo"), (vtt, "Demo.ru"), (jpg, "Demo")]):
                    saved, total = transfer(req, Preferences(), work, Control(), lambda *_: None, root)
            self.assertEqual(total, len(b"video") + len(b"WEBVTT") + len(b"cover"))
            self.assertEqual(
                [Path(p).name for p in saved],
                ["Мой ролик.mp4", "Мой ролик.ru.vtt", "Мой ролик.jpg"],
            )

            work2 = root / "work2"
            work2.mkdir()
            mp4_2 = work2 / "00001-def.mp4"
            mp4_2.write_bytes(b"v2")
            req2 = Request("https://www.tiktok.com/@u/video/456", indices=(0,), folder=str(dest))
            with patch("engine.direct_files", side_effect=EngineError("Сервис вернул страницу вместо файла.")):
                with patch("engine.engine_files", return_value=[(mp4_2, "Recovered")]):
                    saved2, _ = transfer(req2, Preferences(), work2, Control(), lambda *_: None, root)
            self.assertEqual([Path(p).name for p in saved2], ["Recovered.mp4"])

    def test_direct_item_invalid_content_length_and_error_masking(self):
        with TemporaryDirectory() as folder:
            target = Path(folder) / "media"
            with BytesIO(b"hello") as response:
                response.headers = Message()
                response.headers["Content-Type"] = "video/mp4"
                response.headers["Content-Length"] = "not-a-number"
                response.status = 200
                media = Media("https://a.tiktokcdn.com/video", "video")
                with patch("engine.open_url", return_value=response):
                    result = direct_item(media, target, "TikTok", Control(), lambda *_: None)
            self.assertEqual(result.read_bytes(), b"hello")

        msg, detail = error_message(ValueError("invalid literal for int()"))
        self.assertNotIn("invalid literal", msg)
        self.assertIn("invalid literal", detail)
        ru_msg, _ = error_message(ValueError("Введите ссылку на видео или публикацию."))
        self.assertEqual(ru_msg, "Введите ссылку на видео или публикацию.")

    def test_url_normalization_spaces_quotes_and_reserved_names(self):
        self.assertEqual(
            normalized_url("  https://www.youtube.com/playlist?list=PL123 "),
            "https://www.youtube.com/playlist?list=PL123",
        )
        self.assertEqual(
            extract_links('Ссылка: "https://youtu.be/jMVf1Jsp3oo"'),
            ["https://youtu.be/jMVf1Jsp3oo"],
        )
        self.assertEqual(safe_name("CON .mp4"), "_CON .mp4")

    def test_audio_rank_dedup_and_language_labels(self):
        tracks = [
            Track("233", "mp4", "none", "mp4a", 0, 0, 0, 0, "ru", 2, -10, protocol="m3u8_native", abr=48),
            Track("139-drc", "m4a", "none", "mp4a", 0, 0, 0, 2_300_000, "ru", 2, -1, protocol="https", abr=49),
            Track("139", "m4a", "none", "mp4a", 0, 0, 0, 2_300_000, "ru", 2, -1, protocol="https", abr=49),
            Track("140-drc", "m4a", "none", "mp4a", 0, 0, 0, 6_300_000, "ru", 2, -1, protocol="https", abr=129),
            Track("140", "m4a", "none", "mp4a", 0, 0, 0, 6_300_000, "ru", 2, -1, protocol="https", abr=129),
        ]
        self.assertEqual(max(tracks, key=audio_rank).key, "140")
        deduped = deduplicated_audio_tracks(tracks)
        self.assertEqual([t.key for t in deduped], ["140", "139", "233"])
        self.assertEqual(language_label("ru"), "Русский")
        self.assertEqual(language_label("en"), "Английский")
        self.assertTrue(language_label("zh_Hans").startswith("Китайский"))

    def test_parallel_download_resume_and_unsupported(self):
        payload = bytes((i % 251) for i in range(600_000))
        requested_ranges = []

        class FakeRangeResponse(BytesIO):
            def __init__(self, chunk, status, headers):
                super().__init__(chunk)
                self.status = status
                self.headers = headers

        class FakeOpener:
            def __init__(self, status=206):
                self.status = status

            def open(self, req, timeout=10):
                rng = req.get_header("Range")
                requested_ranges.append(rng)
                hdrs = Message()
                if self.status != 206:
                    return FakeRangeResponse(b"ok", 200, hdrs)
                start, end = [int(x) for x in rng.replace("bytes=", "").split("-")]
                hdrs["Content-Range"] = f"bytes {start}-{end}/{len(payload)}"
                return FakeRangeResponse(payload[start:end + 1], 206, hdrs)

        with TemporaryDirectory() as folder:
            root = Path(folder)
            settings = Preferences(connections=16)
            stream_probe = StreamSpec("https://cdn.example.com/v.mp4", "video", "mp4", size=0)
            out1 = download_parallel_stream(
                stream_probe, root / "video1", settings, Control(), lambda *_: None, opener=FakeOpener(),
            )
            self.assertEqual(out1.read_bytes(), payload)
            self.assertIn("bytes=0-0", requested_ranges)

            # Resume when chunk 0 is already completed
            requested_ranges.clear()
            target2 = root / "video2"
            target2.with_suffix(".part").write_bytes(payload[:262144] + b"\x00" * (len(payload) - 262144))
            target2.with_suffix(".chunks").write_text(json.dumps({"total": len(payload), "done": [0]}), encoding="utf-8")
            stream_known = StreamSpec("https://cdn.example.com/v.mp4", "video", "mp4", size=len(payload))
            out2 = download_parallel_stream(
                stream_known, target2, settings, Control(), lambda *_: None, opener=FakeOpener(),
            )
            self.assertEqual(out2.read_bytes(), payload)
            self.assertNotIn("bytes=0-262143", requested_ranges)
            self.assertEqual(len(requested_ranges), 2)

            with self.assertRaises(ParallelUnsupported):
                download_parallel_stream(
                    stream_probe, root / "video3", settings, Control(), lambda *_: None, opener=FakeOpener(status=200),
                )

    def test_store_excludes_signed_streams(self):
        with TemporaryDirectory() as folder:
            store = Store(Path(folder))
            store.jobs.append(Job(Request(
                "https://youtu.be/R5d6ytTsXe4",
                streams=[StreamSpec("https://rr1.googlevideo.com/videoplayback?sig=secret", "video", "mp4", 1000)],
            ), state="running"))
            store.save()
            self.assertNotIn("sig=secret", store.jobs_path.read_text(encoding="utf-8"))
            restored = Store(Path(folder)).jobs[0]
            self.assertEqual(restored.request.streams, [])

    def test_resolve_format_selection_and_presets(self):
        preview = Preview(
            "https://youtu.be/example", "Multi-codec", "YouTube", duration=120,
            tracks=[
                Track("v1080_h264", "mp4", "avc1.640028", "none", 1080, 60, 4200, 90_000_000, "", protocol="https"),
                Track("v1080_vp9", "webm", "vp09.00.41", "none", 1080, 60, 3100, 68_000_000, "", protocol="https"),
                Track("v720_h264", "mp4", "avc1.4d401f", "none", 720, 30, 1800, 42_000_000, "", protocol="https"),
                Track("v720_av1", "mp4", "av01.0.05M", "none", 720, 30, 950, 24_000_000, "", protocol="https"),
                Track("v480_av1", "mp4", "av01.0.04M", "none", 480, 30, 650, 15_000_000, "", protocol="https"),
                Track("a_ru", "m4a", "none", "mp4a.40.2", 0, 0, 128, 3_200_000, "ru", abr=128, protocol="https"),
                Track("a_opus", "webm", "none", "opus", 0, 0, 160, 4_000_000, "en", abr=160, protocol="https"),
            ],
        )
        exact = resolve_format_selection(
            preview, mode="video_audio", height=1080, fps=60, codec_pref="H.264", container_pref="MP4",
        )
        self.assertTrue(exact.exact)
        self.assertEqual(exact.choice.selector, "v1080_h264+a_ru")
        self.assertEqual(exact.fallback_note, "")

        silent = resolve_format_selection(preview, mode="video_only", height=720, codec_pref="H.264")
        self.assertTrue(silent.exact)
        self.assertEqual(silent.choice.selector, "v720_h264")
        self.assertNotIn("+", silent.choice.selector)

        capped = resolve_format_selection(preview, mode="video_audio", max_bitrate=1000)
        self.assertTrue(capped.exact)
        self.assertLessEqual(capped.choice.track.bitrate, 1000)

        impossible = resolve_format_selection(
            preview, mode="video_audio", height=1080, codec_pref="VP9", container_pref="MP4",
        )
        self.assertFalse(impossible.exact)
        self.assertTrue(impossible.fallback_note)
        self.assertIn(("codec", "VP9"), impossible.disabled_reasons)
        self.assertIn(("container", "MP4"), impossible.disabled_reasons)

        prefs = Preferences(quality=720)
        p_max = preset_parameters(preview, "max", prefs)
        self.assertEqual(p_max["height"], 1080)
        p_rec = preset_parameters(preview, "recommended", prefs)
        self.assertEqual((p_rec["height"], p_rec["codec"], p_rec["container"]), (720, "H.264", "MP4"))
        p_compact = preset_parameters(preview, "compact", prefs)
        self.assertEqual(p_compact["height"], 480)
        self.assertEqual(p_compact["codec"], "AV1")
        p_phone = preset_parameters(preview, "phone", prefs)
        self.assertEqual((p_phone["height"], p_phone["container"]), (720, "MP4"))
        self.assertEqual(track_codec_name(preview.tracks[1]), "VP9")

    def test_updater_check_verify_and_extract(self):
        self.assertEqual(parse_version("v0.2.10"), (0, 2, 10))
        self.assertTrue(is_newer("0.2.0", "0.1.9"))
        self.assertFalse(is_newer("0.1.0", "0.1.0"))
        self.assertFalse(is_newer("0.0.9", "0.1.0"))

        buf = BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("Skachay/Skachay.exe", b"MZ-test")
            zf.writestr("Skachay/_internal/data.txt", b"ok")
        zip_bytes = buf.getvalue()
        good_sha = hashlib.sha256(zip_bytes).hexdigest()
        sums_bytes = f"{good_sha}  {RELEASE_ASSET}\n".encode("utf-8")

        bad_zip_buf = BytesIO()
        with zipfile.ZipFile(bad_zip_buf, "w") as zf:
            zf.writestr("../../evil.txt", b"bad")
        bad_zip_bytes = bad_zip_buf.getvalue()
        bad_sha = hashlib.sha256(bad_zip_bytes).hexdigest()

        class Resp(BytesIO):
            def __init__(self, data):
                super().__init__(data)
                self.headers = Message()
                self.headers["Content-Length"] = str(len(data))

        class Opener:
            def __init__(self, payloads, status_404=False):
                self.payloads = payloads
                self.status_404 = status_404

            def open(self, req, timeout=12):
                url = req.full_url
                if self.status_404:
                    raise HTTPError(url, 404, "Not Found", Message(), None)
                return Resp(self.payloads[url])

        release_json = json.dumps({
            "tag_name": "v0.2.0",
            "html_url": "https://github.com/donatefrost-cell/skachay-windows/releases/tag/v0.2.0",
            "assets": [
                {
                    "name": RELEASE_ASSET,
                    "size": len(zip_bytes),
                    "browser_download_url": f"https://github.com/donatefrost-cell/skachay-windows/releases/download/v0.2.0/{RELEASE_ASSET}",
                },
                {
                    "name": CHECKSUM_ASSET,
                    "size": len(sums_bytes),
                    "browser_download_url": f"https://github.com/donatefrost-cell/skachay-windows/releases/download/v0.2.0/{CHECKSUM_ASSET}",
                },
            ],
        }).encode("utf-8")

        api_url = "https://api.github.com/repos/donatefrost-cell/skachay-windows/releases/latest"
        dl_url = f"https://github.com/donatefrost-cell/skachay-windows/releases/download/v0.2.0/{RELEASE_ASSET}"
        sum_url = f"https://github.com/donatefrost-cell/skachay-windows/releases/download/v0.2.0/{CHECKSUM_ASSET}"

        self.assertIsNone(check_app_update("0.1.0", opener=Opener({}, status_404=True)))
        self.assertIsNone(check_app_update("0.2.0", opener=Opener({api_url: release_json})))
        info = check_app_update("0.1.0", opener=Opener({api_url: release_json}))
        self.assertIsInstance(info, UpdateInfo)
        self.assertEqual(info.version, "0.2.0")

        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            prog = []
            staged = download_and_stage_update(
                info, root / "upd1", Control(),
                on_progress=lambda d, t: prog.append((d, t)),
                opener=Opener({sum_url: sums_bytes, dl_url: zip_bytes}),
            )
            self.assertTrue((staged / "Skachay.exe").is_file())
            self.assertTrue(prog and prog[-1][0] == len(zip_bytes))
            self.assertFalse((root / "upd1" / RELEASE_ASSET).exists())

            script = launch_windows_updater(staged, root / "Programs" / "Skachay", "0.2.0", 999999, execute=False)
            self.assertTrue(script.is_file())
            script_text = script.read_text(encoding="utf-8-sig")
            self.assertIn("DisplayVersion", script_text)
            self.assertIn("Skachay.exe", script_text)

            with self.assertRaises(RuntimeError):
                download_and_stage_update(
                    info, root / "upd_bad_sha", Control(),
                    opener=Opener({sum_url: sums_bytes, dl_url: zip_bytes + b"tamper"}),
                )

            with self.assertRaises(RuntimeError):
                download_and_stage_update(
                    info, root / "upd_slip", Control(),
                    opener=Opener({sum_url: f"{bad_sha}  {RELEASE_ASSET}\n".encode(), dl_url: bad_zip_bytes}),
                )


def polaris_page(product):
    """The shape of Instagram's logged-out post page: the post sits deep inside a data-sjs Relay cache entry."""
    result = {"data": {"xig_polaris_media": {"code": "X", "if_not_gated_logged_out": product}}}
    cache = ["RelayPrefetchedStreamCache", "next", [], ["key", {"__bbox": {"result": result}}]]
    root = {"require": [["ScheduledServerJS", [{"__bbox": {"require": [cache]}}]]]}
    return ('<html><script type="application/json" data-sjs>{"other":1}</script>'
            f'<script type="application/json" data-content-len="1" data-sjs>{json.dumps(root)}</script></html>')


def polaris_video(*urls):
    return {"media_type": 2, "video_versions": [{"type": 101, "url": url} for url in urls],
            "image_versions2": {"candidates": [{"url": "https://scontent.cdninstagram.com/cover.jpg"}]}}


def polaris_image(*candidates):
    return {"media_type": 1, "image_versions2": {"candidates": [
        {"url": url, "width": width, "height": width} for url, width in candidates]}}


class InstagramAndErrorTests(unittest.TestCase):
    def test_polaris_reads_videos_carousels_and_the_largest_picture(self):
        page = polaris_page(polaris_video("https://scontent.cdninstagram.com/reel.mp4", "https://scontent.cdninstagram.com/small.mp4"))
        self.assertEqual(instagram_polaris(page, require_video=True),
                         [Media("https://scontent.cdninstagram.com/reel.mp4", "video")])
        carousel = {"media_type": 8, "carousel_media": [
            polaris_image(("https://scontent.cdninstagram.com/small.jpg", 320), ("https://scontent.cdninstagram.com/big.jpg", 1080)),
            polaris_video("https://scontent.cdninstagram.com/clip.mp4"),
        ]}
        self.assertEqual(instagram_polaris(polaris_page(carousel)), [
            Media("https://scontent.cdninstagram.com/big.jpg", "image"),
            Media("https://scontent.cdninstagram.com/clip.mp4", "video"),
        ])

    def test_polaris_never_saves_a_cover_or_an_unsafe_address(self):
        cover = dict(polaris_image(("https://scontent.cdninstagram.com/cover.jpg", 720)), media_type=2)
        self.assertEqual(instagram_polaris(polaris_page(cover)), [])
        photo = polaris_image(("https://scontent.cdninstagram.com/photo.jpg", 720))
        self.assertEqual(instagram_polaris(polaris_page(photo), require_video=True), [])
        self.assertEqual(instagram_polaris(polaris_page(polaris_video("http://127.0.0.1/clip.mp4"))), [])
        self.assertEqual(instagram_polaris('<script data-sjs>{"require":[]}</script>'), [])

    def test_a_video_post_with_only_its_cover_on_the_page_gives_no_picture(self):
        node = {"__typename": "GraphVideo", "shortcode": "CODE", "is_video": True,
                "display_url": "https://scontent.cdninstagram.com/cover.jpg"}
        embed = ('<meta property="og:image" content="https://scontent.cdninstagram.com/cover.jpg">'
                 f'<script>window.data = {json.dumps({"contextJSON": json.dumps({"gql_data": {"shortcode_media": node}})})};</script>')
        self.assertTrue(instagram_is_video(embed, "CODE"))
        self.assertEqual(instagram_media(embed, "CODE"), [])
        reel_page = ('<meta property="og:url" content="https://www.instagram.com/someone/reel/CODE/">'
                     '<meta property="og:image" content="https://scontent.cdninstagram.com/cover.jpg">')
        self.assertTrue(instagram_is_video(reel_page, "CODE"))
        self.assertEqual(instagram_media(reel_page, "CODE"), [])
        photo_page = '<meta property="og:image" content="https://scontent.cdninstagram.com/photo.jpg">'
        self.assertEqual([m.kind for m in instagram_media(photo_page, "CODE")], ["image"])

    def test_platform_refusals_say_what_to_do(self):
        cases = {
            "ERROR: [youtube] x: Sign in to confirm you\u2019re not a bot. This helps protect our community.": "VPN",
            "ERROR: [Instagram] x: Instagram sent an empty media response. Check if this post is accessible": "без входа",
            "ERROR: [Instagram] x: This content is only available for registered users who follow this account": "закрытый",
            "ERROR: [TikTok] 1: Your IP address is blocked from accessing this post": "в вашей стране",
        }
        for log, expected in cases.items():
            message, detail = error_message(EngineError(log))
            self.assertIn(expected, message, log)
            self.assertIn("EngineError", detail)


if __name__ == "__main__":
    unittest.main()

