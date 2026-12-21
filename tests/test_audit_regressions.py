from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from app import TopicDLApp
from core.downloader import QUALITY_UNAVAILABLE, download_track, inspect_url
from core.topic_filter import TrackItem


def make_track(video_id, title="Song"):
    return TrackItem(video_id, title, "Artist", "", "0:01", f"https://youtu.be/{video_id}")


class TestDownloaderRegressions(unittest.TestCase):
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
            action_btn=Mock(), results_scroll=Mock(), results_summary=Mock(), dl_all_btn=Mock(),
            _enqueue_track=Mock(), _sync_result_row_state=Mock(), _quality_cache={}, _quality_jobs={},
            after=lambda delay, callback: scheduled.append(callback),
        )
        ui.results_scroll.winfo_children.return_value = []
        ui._load_quality = TopicDLApp._load_quality.__get__(ui)
        render = TopicDLApp._render_results.__get__(ui)
        quality = "Max. Opus · ≈140 kbps"

        def make_row(parent, track, on_download):
            return SimpleNamespace(track=track, grid=Mock(), quality_label=Mock())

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
                row.quality_label.configure.assert_called_once_with(text=QUALITY_UNAVAILABLE)

            render([make_track("same")])
            ui._quality_jobs["same"].result(timeout=2)
            scheduled.pop()()
            render([make_track("same")])
            self.assertEqual(fetch.call_count, 2)
            self.assertEqual(ui._quality_jobs, {})
            ui._result_rows[0].quality_label.configure.assert_called_once_with(text=quality)
