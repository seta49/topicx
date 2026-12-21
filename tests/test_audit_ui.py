from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from time import monotonic
from tkinter import TclError
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from app import TopicDLApp
from core.downloader import DownloadCancelled, _publish_download
from core.topic_filter import TrackItem


def track(index):
    return TrackItem(str(index), f"Song {index}", "Artist", "", "0:01",
                     f"https://youtu.be/{index}", quality="Opus")


def destroy_test_window(ui):
    # Stop Tk timers from this window before another test starts its own main loop.
    for timer in ui.tk.call("after", "info"):
        ui.tk.call("after", "cancel", timer)
    ui.destroy()


class TestLatestSearch(unittest.TestCase):
    def test_stale_search_success_or_error_does_not_replace_new_result(self):
        for error in (False, True):
            with self.subTest(old_search_fails=error):
                workers = []
                callbacks = []
                ui = SimpleNamespace(
                    _search_request=0, action_btn=Mock(), tabs=Mock(), results_summary=Mock(),
                    query_entry=Mock(), _render_results=Mock(), _render_error=Mock(),
                    after=lambda delay, callback, *args: callbacks.append((callback, args)),
                )
                ui.query_entry.get.side_effect = ["old", "latest"]

                def search(query):
                    if query == "old" and error:
                        raise ValueError("old failure")
                    return [track(query)]

                with patch("app.threading.Thread", side_effect=lambda target, daemon: SimpleNamespace(
                    start=lambda: workers.append(target),
                )), patch("app.search_topic_songs", side_effect=search):
                    TopicDLApp._on_submit(ui)
                    TopicDLApp._on_submit(ui)
                    workers[1]()
                    workers[0]()
                for callback, args in callbacks:
                    callback(*args)
                ui._render_results.assert_called_once_with([track("latest")])
                ui._render_error.assert_not_called()


class TestDownloadQueue(unittest.TestCase):
    def test_mixed_batch_then_retry_and_redownload_with_duplicate_results(self):
        with TemporaryDirectory() as directory:
            with patch("app.Path.home", return_value=Path(directory)):
                try:
                    ui = TopicDLApp()
                except TclError as exc:
                    if "display" in str(exc).lower():
                        self.skipTest(str(exc))
                    raise
            self.addCleanup(destroy_test_window, ui)
            ui.withdraw()
            original_folder = ui.output_dir
            other_folder = Path(directory) / "second"
            other_folder.mkdir()
            first_allowed = Event()
            self.addCleanup(first_allowed.set)
            attempts = Counter()
            snapshots = []
            original_update = ui._update_result_button

            def update(video_id, state, ratio=0.0, msg=""):
                original_update(video_id, state, ratio, msg)
                duplicates = [row._state for row in ui._result_rows if row.track.video_id == video_id]
                snapshots.append((video_id, state, duplicates))

            ui._update_result_button = update

            def download(item, folder, on_progress, cancel_event, on_rate_limit):
                video_id = item.video_id
                attempts[video_id] += 1
                if video_id == "0" and attempts[video_id] == 1:
                    if not first_allowed.wait(5):
                        raise RuntimeError("test worker timed out")
                on_progress(0.5, "Downloading")
                if video_id == "1" and attempts[video_id] == 1:
                    raise RuntimeError("mock network failure")
                if video_id == "2" and attempts[video_id] == 1:
                    raise DownloadCancelled()
                with TemporaryDirectory(dir=folder) as staged:
                    path = Path(staged) / "audio.opus"
                    path.write_text(f"attempt {attempts[video_id]}", encoding="utf-8")
                    return _publish_download(path, folder, item.title)

            def run_until(predicate, start):
                deadline = monotonic() + 15
                failures = []

                def poll():
                    if predicate() or monotonic() >= deadline:
                        ui.quit()
                    else:
                        ui.after(10, poll)

                def begin():
                    try:
                        start()
                    except Exception as exc:
                        failures.append(exc)
                        ui.quit()
                    else:
                        poll()

                ui.after(0, begin)
                ui.mainloop()
                if failures:
                    raise failures[0]
                self.assertTrue(predicate(), ui.queue_summary.cget("text"))

            items = [track(index) for index in range(100)]
            ui._render_results(items + items[:4])

            def enqueue_batch():
                for item in items:
                    ui._add_to_cart(item)
                ui._download_cart()
                self.assertEqual(ui._queue_tab_name, "Queue (100)")
                self.assertTrue(all(row._state == "queued" for row in ui._result_rows))
                ui._result_rows[100].invoke("download")
                self.assertFalse(ui._enqueue_track(items[0]))
                ui.queue_scroll.winfo_children()[3]._handle_cancel()
                first_allowed.set()

            with patch("app.download_track", side_effect=download), patch("app.DOWNLOAD_GAP_SECONDS", 0):
                run_until(lambda: not ui._queued_ids, enqueue_batch)
                self.assertEqual(ui._queue_tab_name, "Queue (0)")
                self.assertEqual(ui._finished_counts, {"done": 97, "error": 1, "cancelled": 2})
                first_summary = ui.queue_summary.cget("text")
                for text in ("0 waiting", "0 downloading", "97 completed", "1 failed", "2 canceled"):
                    self.assertIn(text, first_summary)
                self.assertEqual(attempts["0"], 1)
                self.assertEqual(attempts["3"], 0)
                self.assertIn(("0", "downloading", ["downloading"] * 2), snapshots)
                for index, state in enumerate(("done", "error", "cancelled", "cancelled")):
                    self.assertIn((str(index), state, [state] * 2), snapshots)

                run_until(lambda: not ui._queued_ids, lambda: ui._result_rows[100].invoke("download"))
                self.assertEqual((original_folder / "Song 0.opus").read_text(), "attempt 1")
                self.assertEqual((original_folder / "Song 0 (2).opus").read_text(), "attempt 2")

                ui.output_dir = other_folder

                def enqueue_retries():
                    for row in ui._result_rows[100:104]:
                        row.invoke("download")
                    self.assertEqual(ui._queue_tab_name, "Queue (4)")

                run_until(lambda: not ui._queued_ids, enqueue_retries)
                self.assertEqual(ui._queue_tab_name, "Queue (0)")
                self.assertEqual(ui._finished_counts, {"done": 102, "error": 1, "cancelled": 2})
                self.assertEqual(sorted(path.name for path in other_folder.glob("*.opus")),
                                 [f"Song {index}.opus" for index in range(4)])
                self.assertTrue(all(row._state == "done" for row in ui._result_rows))

    def test_download_spacing_and_rate_limit_hold_survive_canceling_a_waiting_item(self):
        with TemporaryDirectory() as directory, patch("app.Path.home", return_value=Path(directory)):
            try:
                ui = TopicDLApp()
            except TclError as exc:
                if "display" in str(exc).lower():
                    self.skipTest(str(exc))
                raise
            self.addCleanup(destroy_test_window, ui)
            ui.withdraw()
            starts = {}
            pauses = set()
            gap, cooldown = 0.12, 0.6
            deadline = monotonic() + 8

            def download(item, folder, on_progress, cancel_event, on_rate_limit):
                starts[item.video_id] = monotonic()
                if item.video_id == "2":
                    on_rate_limit(cooldown)
                    raise RuntimeError("HTTP 429")
                return folder / f"{item.video_id}.opus"

            def poll():
                message = ui.queue_wait.cget("text")
                if message.startswith("Next download in"):
                    pauses.add("spacing")
                if "HTTP 429" in message and "rate limit" not in pauses:
                    pauses.add("rate limit")
                    ui.queue_scroll.winfo_children()[2]._handle_cancel()
                if not ui._queued_ids or monotonic() >= deadline:
                    ui.quit()
                else:
                    ui.after(10, poll)

            def enqueue():
                for index in range(1, 5):
                    ui._download_direct(track(index))
                poll()

            with patch("app.download_track", side_effect=download), patch("app.DOWNLOAD_GAP_SECONDS", gap):
                ui.after(0, enqueue)
                ui.mainloop()

            self.assertFalse(ui._queued_ids)
            self.assertEqual(list(starts), ["1", "2", "4"])
            self.assertGreaterEqual(starts["2"] - starts["1"], gap - 0.01)
            self.assertGreaterEqual(starts["4"] - starts["2"], cooldown - 0.01)
            self.assertEqual(pauses, {"spacing", "rate limit"})
            self.assertEqual(ui._finished_counts, {"done": 2, "error": 1, "cancelled": 1})
