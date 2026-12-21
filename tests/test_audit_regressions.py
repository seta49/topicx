from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from PIL import Image

from app import TopicDLApp
from core.downloader import QUALITY_UNAVAILABLE, _embed_opus_cover, download_track, inspect_url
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
            cover = audio.with_suffix(".png")
            Image.effect_noise((480, 320), 70).save(cover)
            subprocess.run(
                ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=duration=0.4", "-c:a", "libopus",
                 "-metadata", "title=Test song", "-metadata", "artist=Test artist", str(audio)],
                check=True,
            )
            output = _embed_opus_cover(audio, cover)
            original = probe(audio, "-show_streams")["streams"][0]
            audio_stream, picture = probe(output, "-show_streams")["streams"]
            self.assertEqual(audio_stream["tags"], original["tags"])
            self.assertEqual(picture["disposition"]["attached_pic"], 1)
            self.assertEqual((picture["width"], picture["height"]), (320, 320))
            packet_args = ("-select_streams", "a:0", "-show_packets", "-show_data_hash", "sha256",
                           "-show_entries", "packet=data_hash")
            self.assertEqual(probe(output, *packet_args), probe(audio, *packet_args))

    def test_colliding_downloads_preserve_existing_audio(self):
        def download(urls):
            Path(ydl.call_args.args[0]["outtmpl"] % {"ext": "opus"}).write_bytes(urls[0].encode())
            return 0

        first = make_track("first", "50%: Song?")
        second = make_track("second", "50% Song")
        with TemporaryDirectory() as directory, patch("core.downloader.yt_dlp.YoutubeDL") as ydl:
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
