from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from PIL import Image
import yt_dlp

from app import TopicDLApp
from core.downloader import (
    QUALITY_UNAVAILABLE,
    DownloadCancelled,
    _DownloadYoutubeDL,
    _embed_opus_cover,
    _path_units,
    _retry_delay,
    download_track,
    inspect_url,
)
from core.topic_filter import TrackItem


def make_track(video_id, title="Song"):
    return TrackItem(video_id, title, "Artist", "", "0:01", f"https://youtu.be/{video_id}")


class TestDownloaderRegressions(unittest.TestCase):
    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg and ffprobe are required")
    def test_opus_cover_preserves_packets_and_metadata(self):
        def probe(path, *args):
            return json.loads(subprocess.check_output(["ffprobe", "-v", "error", "-of", "json", *args, str(path)]))

        with TemporaryDirectory() as directory:
            audio = Path(directory) / "audio.opus"
            subprocess.run(
                ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=duration=0.4", "-c:a", "libopus",
                 "-metadata", "title=Test song", "-metadata", "artist=Test artist", str(audio)],
                check=True,
            )
            original = probe(audio, "-show_streams")["streams"][0]
            packet_args = ("-select_streams", "a:0", "-show_packets", "-show_data_hash", "sha256",
                           "-show_entries", "packet=data_hash")
            packets = probe(audio, *packet_args)
            for extension in ("jpg", "png"):
                with self.subTest(extension=extension):
                    cover = audio.with_suffix(f".{extension}")
                    Image.effect_noise((640, 360), 70).save(cover)
                    output = _embed_opus_cover(audio, cover)
                    audio_stream, picture = probe(output, "-show_streams")["streams"]
                    self.assertEqual(audio_stream["tags"], original["tags"])
                    self.assertEqual(picture["disposition"]["attached_pic"], 1)
                    self.assertEqual((picture["width"], picture["height"]), (360, 360))
                    self.assertEqual(probe(output, *packet_args), packets)
                    output.unlink()

    def test_colliding_downloads_preserve_existing_audio(self):
        def download(urls):
            Path(ydl.call_args.args[0]["outtmpl"] % {"ext": "opus"}).write_bytes(urls[0].encode())
            return 0

        first = make_track("first", "50%: Song?")
        second = make_track("second", "50% Song")
        with TemporaryDirectory() as directory, patch("core.downloader._DownloadYoutubeDL") as ydl:
            ydl.return_value.__enter__.return_value.download.side_effect = download
            output_dir = Path(directory)
            original = output_dir / "Artist - 50% Song.opus"
            original.write_bytes(b"existing audio")
            first_path = download_track(first, output_dir)
            second_path = download_track(second, output_dir)

            self.assertEqual(original.read_bytes(), b"existing audio")
            self.assertEqual(first_path.name, "Artist - 50% Song (2).opus")
            self.assertEqual(second_path.name, "Artist - 50% Song (3).opus")
            self.assertEqual(first_path.read_bytes(), first.url.encode())
            self.assertEqual(second_path.read_bytes(), second.url.encode())
            self.assertEqual(set(output_dir.iterdir()), {original, first_path, second_path})

    def test_long_unicode_filename_preserves_collision_suffix(self):
        def download(urls):
            Path(ydl.call_args.args[0]["outtmpl"] % {"ext": "opus"}).write_bytes(b"audio")
            return 0

        track = make_track("long", "🎵歌" * 130)
        with TemporaryDirectory() as directory, patch("core.downloader._DownloadYoutubeDL") as ydl:
            ydl.return_value.__enter__.return_value.download.side_effect = download
            output = Path(directory) / ("a" * 75)
            first = download_track(track, output)
            if os.name == "nt":
                track.artist = track.artist.swapcase()
            second = download_track(track, output)
            self.assertTrue(second.name.endswith(" (2).opus"))
            self.assertNotEqual(first, second)
            self.assertEqual(first.read_bytes(), second.read_bytes())
            budget = _path_units(str(second)) if os.name == "nt" else _path_units(second.name)
            self.assertLessEqual(budget, 259 if os.name == "nt" else 255)

    @unittest.skipUnless(os.name == "nt", "Windows path limit")
    def test_unusable_output_path_has_clear_error(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            output = root / ("a" * (225 - _path_units(str(root))))
            with self.assertRaisesRegex(ValueError, "Choose a shorter folder"):
                download_track(make_track("too-long"), output)
            self.assertFalse(output.exists())

    def test_playlist_keeps_entries_before_and_after_failure(self):
        def fetch(url):
            video_id = url.split("=")[-1]
            if video_id == "timeout":
                raise TimeoutError("Timed out")
            if video_id == "missing":
                return None
            return {"id": video_id, "channel": "Artist - Topic"}

        with patch("core.downloader.yt_dlp.YoutubeDL") as ydl, patch(
            "core.downloader._fetch_single_info", side_effect=fetch
        ):
            ydl.return_value.__enter__.return_value.extract_info.return_value = {
                "_type": "playlist",
                "entries": [{"id": video_id} for video_id in ("first", "timeout", "missing", "last")],
            }
            tracks = inspect_url("https://www.youtube.com/playlist?list=sample")
        self.assertEqual([track.video_id for track in tracks], ["first", "last"])


@unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg is required")
class TestDownloadFailureRecovery(unittest.TestCase):
    def setUp(self):
        temporary = self.enterContext(TemporaryDirectory())
        self.output = Path(temporary) / "output"
        audio = Path(temporary) / "sample.webm"
        cover = Path(temporary) / "cover.jpg"
        subprocess.run(
            ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=duration=2", "-c:a", "libopus",
             str(audio)],
            check=True,
        )
        Image.new("RGB", (640, 360)).save(cover)
        self.failures = []
        self.requests = []
        test = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                if self.path == "/cover.jpg":
                    payload = cover.read_bytes()
                else:
                    test.requests.append(self.path)
                    if test.failures:
                        status, delay = test.failures.pop(0)
                        self.send_response(status)
                        if delay is not None:
                            self.send_header("Retry-After", str(delay))
                        self.end_headers()
                        return
                    payload = audio.read_bytes()
                self.send_response(200)
                self.send_header("Content-Length", len(payload))
                self.end_headers()
                self.wfile.write(payload)

            def log_message(self, *args):
                pass

        server = self.enterContext(ThreadingHTTPServer(("127.0.0.1", 0), Handler))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.shutdown)
        self.base_url = f"http://127.0.0.1:{server.server_port}"

        class LocalDownload(_DownloadYoutubeDL):
            def extract_info(self, url, download=True, *args, **kwargs):
                info = {
                    "id": "sample", "title": "Recording", "thumbnail": test.base_url + "/cover.jpg",
                    "formats": [{"url": url, "format_id": "test", "ext": "webm",
                                 "acodec": "opus", "vcodec": "none"}],
                }
                return self.process_ie_result(info, download=download)

        self.track = make_track("local")
        self.track.url = self.base_url + "/audio.webm"
        self.enterContext(patch("core.downloader._DownloadYoutubeDL", LocalDownload))

    def test_retries_once_per_response_and_honors_retry_after(self):
        self.failures[:] = [(429, 35), (503, None)]
        rate_limit = Mock()
        with patch("core.downloader.time.sleep") as sleep:
            self.assertTrue(download_track(self.track, self.output, on_rate_limit=rate_limit).is_file())
        self.assertEqual([call.args for call in sleep.call_args_list], [(35,), (2.0,)])
        rate_limit.assert_called_once_with(35)
        self.assertEqual(len(self.requests), 3)
        self.assertEqual(len(list(self.output.iterdir())), 1)

    def test_stock_downloader_reproduces_single_attempt_on_429_or_503(self):
        for status in (429, 503):
            with self.subTest(status=status):
                self.requests.clear()
                self.failures[:] = [(status, None)]
                with patch.object(_DownloadYoutubeDL, "urlopen", yt_dlp.YoutubeDL.urlopen):
                    with self.assertRaisesRegex(yt_dlp.utils.DownloadError, str(status)):
                        download_track(self.track, self.output)
                self.assertEqual(len(self.requests), 1)
                self.assertEqual(list(self.output.iterdir()), [])

    def test_non_retryable_status_leaves_no_files(self):
        self.failures[:] = [(404, None)]
        with patch("core.downloader.time.sleep") as sleep, self.assertRaisesRegex(Exception, "404"):
            download_track(self.track, self.output)
        sleep.assert_not_called()
        self.assertEqual(len(self.requests), 1)
        self.assertEqual(list(self.output.iterdir()), [])

    def test_retry_after_date_is_parsed_and_long_wait_is_not_retried_early(self):
        retry_at = format_datetime(datetime.now(timezone.utc) + timedelta(seconds=120), usegmt=True)
        self.assertGreater(_retry_delay(retry_at, 1), 110)
        self.failures[:] = [(429, retry_at)]
        rate_limit = Mock()
        with patch("core.downloader.time.sleep") as sleep, self.assertRaisesRegex(RuntimeError, "retry after"):
            download_track(self.track, self.output, on_rate_limit=rate_limit)
        sleep.assert_not_called()
        rate_limit.assert_called_once()
        self.assertGreater(rate_limit.call_args.args[0], 110)
        self.assertEqual(len(self.requests), 1)
        self.assertEqual(list(self.output.iterdir()), [])

    def test_persistent_error_stops_without_partial_output_and_can_retry(self):
        self.failures[:] = [(503, None)] * 4
        with patch("core.downloader.time.sleep"), self.assertRaisesRegex(Exception, "retry limit reached"):
            download_track(self.track, self.output)
        self.assertEqual(len(self.requests), 3)
        self.assertEqual(list(self.output.iterdir()), [])
        self.failures.clear()
        self.assertTrue(download_track(self.track, self.output).is_file())

    def test_cancel_retry_wait_leaves_no_files(self):
        self.failures[:] = [(429, 20)]
        cancel = threading.Event()
        rate_limit = Mock()
        started = time.monotonic()
        with self.assertRaises(DownloadCancelled):
            download_track(self.track, self.output, lambda *_: threading.Timer(0.05, cancel.set).start(), cancel,
                           on_rate_limit=rate_limit)
        self.assertLess(time.monotonic() - started, 5)
        self.assertEqual(len(self.requests), 1)
        self.assertEqual(list(self.output.iterdir()), [])
        rate_limit.assert_called_once_with(30.0)

    def test_cancel_during_transfer_cleans_files_and_can_retry(self):
        cancel = threading.Event()

        def progress(_, message):
            if message.startswith("Downloading"):
                cancel.set()

        with self.assertRaises(DownloadCancelled):
            download_track(self.track, self.output, progress, cancel)
        self.assertEqual(list(self.output.iterdir()), [])
        self.assertTrue(download_track(self.track, self.output).is_file())

    def test_cancel_during_cover_remux_cleans_files_and_can_retry(self):
        cancel = threading.Event()
        start_process = subprocess.Popen
        cover_processes = []

        def start_cover(command, *args, **kwargs):
            if "ffmetadata" not in command:
                return start_process(command, *args, **kwargs)
            Path(command[-1]).write_bytes(b"partial")
            process = start_process([sys.executable, "-c", "import time; time.sleep(20)"], *args, **kwargs)
            cover_processes.append(process)
            cancel.set()
            return process

        with patch("core.downloader.subprocess.Popen", side_effect=start_cover), self.assertRaises(DownloadCancelled):
            download_track(self.track, self.output, cancel_event=cancel)
        self.assertEqual(len(cover_processes), 1)
        self.assertIsNotNone(cover_processes[0].returncode)
        self.assertEqual(list(self.output.iterdir()), [])
        self.assertTrue(download_track(self.track, self.output).is_file())


class TestQualityRegressions(unittest.TestCase):
    def test_search_reuses_pending_and_cached_quality_and_retries_failure(self):
        scheduled = []
        ui = SimpleNamespace(
            action_btn=Mock(), results_scroll=Mock(), results_summary=Mock(),
            _add_to_cart=Mock(), _download_direct=Mock(), _sync_result_row_state=Mock(),
            _quality_cache={}, _quality_jobs={}, _load_thumbnails=Mock(), _result_rows=[],
            after=lambda delay, callback: scheduled.append(callback),
        )
        ui._load_quality = TopicDLApp._load_quality.__get__(ui)
        render = TopicDLApp._render_results.__get__(ui)
        quality = "Max. Opus · ≈140 kbps"

        def make_row(track, on_add, on_download):
            return SimpleNamespace(track=track, set_quality=Mock())

        with ThreadPoolExecutor(max_workers=1) as pool, patch(
            "app.TrackResultRow", side_effect=make_row
        ), patch("app.fetch_quality", side_effect=[QUALITY_UNAVAILABLE, quality]) as fetch:
            ui._quality_pool = pool
            render([make_track("same"), make_track("same")])
            pending = ui._quality_jobs["same"]
            render([make_track("same"), make_track("same")])
            self.assertIs(ui._quality_jobs["same"], pending)
            pending.result(timeout=2)
            scheduled.pop()()
            self.assertEqual(fetch.call_count, 1)
            self.assertEqual(ui._quality_cache, {})
            for row in ui._result_rows:
                row.set_quality.assert_called_once_with(QUALITY_UNAVAILABLE)

            render([make_track("same")])
            ui._quality_jobs["same"].result(timeout=2)
            scheduled.pop()()
            render([make_track("same")])
            self.assertEqual(fetch.call_count, 2)
            self.assertEqual(ui._quality_jobs, {})
            ui._result_rows[0].set_quality.assert_called_once_with(quality)
