from __future__ import annotations

import os
from collections import Counter
from concurrent.futures import Future, ThreadPoolExecutor
from http.client import HTTPException
from math import ceil
from pathlib import Path
import queue
import subprocess
import sys
import threading
from time import monotonic
from tkinter import filedialog
from typing import Callable

import customtkinter as ctk
from PIL import Image

from core.downloader import (
    QUALITY_UNAVAILABLE,
    DownloadCancelled,
    download_track,
    fetch_quality,
    has_ffmpeg,
    inspect_url,
)
from core.search import search_topic_songs
from core.thumbnails import fetch_thumbnail
from core.topic_filter import TrackItem, is_youtube_url
from ui.widgets import CountedTabview, QueueItemRow, ResultsList, TrackResultRow

DOWNLOAD_GAP_SECONDS = 7


class TopicDLApp(ctk.CTk):
    def __init__(self) -> None:
        super().__init__()
        ctk.set_appearance_mode("dark")
        ctk.set_default_color_theme("blue")

        self.title("TopicDL — YouTube Topic Audio Downloader")
        self.geometry("880x600")
        self.minsize(720, 480)
        self._apply_window_icon()

        self.output_dir = Path.home() / "Music" / "TopicDL"
        self.output_dir.mkdir(parents=True, exist_ok=True)

        self._quality_pool = ThreadPoolExecutor(max_workers=3)
        self._quality_cache: dict[str, str] = {}
        self._quality_jobs: dict[str, Future[None]] = {}
        self._thumbnail_pool = ThreadPoolExecutor(max_workers=4)
        self._thumbnail_jobs: dict[str, Future[Image.Image]] = {}
        self._thumbnail_poll: str | None = None
        self._result_rows: list[TrackResultRow] = []
        self._cart: dict[str, tuple[TrackItem, ctk.CTkFrame]] = {}
        self._cart_tab_name = "Cart (0)"
        self._queue_tab_name = "Queue (0)"
        self._track_states: dict[str, tuple[str, float, str]] = {}
        self._finished_counts: Counter[str] = Counter()
        self._queued_ids: set[str] = set()
        self._search_request = 0
        self._download_queue: queue.Queue[tuple[TrackItem, QueueItemRow, threading.Event]] = queue.Queue()
        self._download_callbacks: queue.SimpleQueue[Callable[[], None]] = queue.SimpleQueue()
        self._queue_wait_until = 0.0
        self._queue_wait_rate_limited = False

        self._build_ui()
        self._start_worker()
        self._download_poll = self.after(25, self._apply_download_updates)

    def _apply_window_icon(self) -> None:
        self._icon_after: str | None = None
        base_dir = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
        icon_path = base_dir / "assets" / "icon.ico"
        if not icon_path.is_file():
            return
        icon_str = str(icon_path)
        def _set() -> None:
            self._icon_after = None
            try:
                self.iconbitmap(icon_str)
            except Exception:
                pass
        _set()
        self._icon_after = self.after(250, _set)

    def destroy(self) -> None:
        if getattr(self, "_icon_after", None) is not None:
            self.after_cancel(self._icon_after)
            self._icon_after = None
        self.after_cancel(self._download_poll)
        if self._thumbnail_poll is not None:
            self.after_cancel(self._thumbnail_poll)
        self._thumbnail_pool.shutdown(wait=False, cancel_futures=True)
        self._quality_pool.shutdown(wait=False, cancel_futures=True)
        super().destroy()

    def _build_ui(self) -> None:
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)

        # Top input bar
        top = ctk.CTkFrame(self, corner_radius=10)
        top.grid(row=0, column=0, sticky="ew", padx=14, pady=(14, 8))
        top.grid_columnconfigure(0, weight=1)

        self.query_entry = ctk.CTkEntry(
            top,
            height=38,
            placeholder_text="Search for a Topic track or paste a YouTube video or playlist link...",
            font=ctk.CTkFont(size=13),
        )
        self.query_entry.grid(row=0, column=0, sticky="ew", padx=(10, 8), pady=10)
        self.query_entry.bind("<Return>", lambda _e: self._on_submit())

        self.action_btn = ctk.CTkButton(
            top,
            text="Search / Check Link",
            width=130,
            height=38,
            font=ctk.CTkFont(size=13, weight="bold"),
            command=self._on_submit,
        )
        self.action_btn.grid(row=0, column=1, padx=(0, 8), pady=10)

        self.folder_btn = ctk.CTkButton(
            top,
            text="Folder...",
            width=86,
            height=38,
            fg_color=("gray70", "gray28"),
            command=self._choose_folder,
        )
        self.folder_btn.grid(row=0, column=2, padx=(0, 10), pady=10)

        self.tabs = CountedTabview(self, corner_radius=10)
        self.tabs.grid(row=1, column=0, sticky="nsew", padx=14, pady=(0, 8))
        tab_results = self.tabs.add("Results")
        tab_cart = self.tabs.add(self._cart_tab_name)
        tab_queue = self.tabs.add(self._queue_tab_name)

        tab_results.grid_columnconfigure(0, weight=1)
        tab_results.grid_rowconfigure(1, weight=1)

        results_bar = ctk.CTkFrame(tab_results, fg_color="transparent")
        results_bar.grid(row=0, column=0, sticky="ew", padx=4, pady=(2, 6))
        results_bar.grid_columnconfigure(0, weight=1)

        self.results_summary = ctk.CTkLabel(
            results_bar,
            text="Enter a song title or paste a YouTube link to get started.",
            font=ctk.CTkFont(size=12),
            text_color=("gray35", "gray70"),
            anchor="w",
        )
        self.results_summary.grid(row=0, column=0, sticky="ew")

        self.results_scroll = ResultsList(tab_results)
        self.results_scroll.grid(row=1, column=0, sticky="nsew", padx=4, pady=(0, 4))

        tab_cart.grid_columnconfigure(0, weight=1)
        tab_cart.grid_rowconfigure(1, weight=1)
        cart_bar = ctk.CTkFrame(tab_cart, fg_color="transparent")
        cart_bar.grid(row=0, column=0, sticky="ew", padx=4, pady=(2, 6))
        cart_bar.grid_columnconfigure(0, weight=1)

        self.cart_summary = ctk.CTkLabel(
            cart_bar, text="Your cart is empty.", font=ctk.CTkFont(size=12),
            text_color=("gray35", "gray70"), anchor="w",
        )
        self.cart_summary.grid(row=0, column=0, sticky="ew")
        self.cart_download_btn = ctk.CTkButton(
            cart_bar, text="Download All", width=140, height=30,
            state="disabled", command=self._download_cart,
        )
        self.cart_download_btn.grid(row=0, column=1, padx=(8, 0))

        self.cart_scroll = ctk.CTkScrollableFrame(tab_cart, corner_radius=8)
        self.cart_scroll.grid(row=1, column=0, sticky="nsew", padx=4, pady=(0, 4))

        tab_queue.grid_columnconfigure(0, weight=1)
        tab_queue.grid_rowconfigure(1, weight=1)

        queue_bar = ctk.CTkFrame(tab_queue, fg_color="transparent")
        queue_bar.grid(row=0, column=0, sticky="ew", padx=4, pady=(2, 6))
        queue_bar.grid_columnconfigure(0, weight=1)

        self.queue_summary = ctk.CTkLabel(
            queue_bar,
            text="Your download queue is empty.",
            font=ctk.CTkFont(size=12),
            text_color=("gray35", "gray70"),
            anchor="w",
        )
        self.queue_summary.grid(row=0, column=0, sticky="ew")

        self.queue_wait = ctk.CTkLabel(
            queue_bar, text="", font=ctk.CTkFont(size=12),
            text_color=("gray35", "gray70"), anchor="w",
        )

        open_btn = ctk.CTkButton(
            queue_bar,
            text="Open Output Folder",
            width=140,
            height=30,
            fg_color=("gray70", "gray28"),
            command=self._open_output_folder,
        )
        open_btn.grid(row=0, column=1, padx=(8, 0))

        self.queue_scroll = ctk.CTkScrollableFrame(tab_queue, corner_radius=8)
        self.queue_scroll.grid(row=1, column=0, sticky="nsew", padx=4, pady=(0, 4))
        self.queue_scroll.grid_columnconfigure(0, weight=1)

        # Footer status bar
        footer = ctk.CTkFrame(self, corner_radius=8, height=36)
        footer.grid(row=2, column=0, sticky="ew", padx=14, pady=(0, 12))
        footer.grid_columnconfigure(0, weight=1)

        ffmpeg_status = "FFmpeg: OK" if has_ffmpeg() else "FFmpeg: NOT FOUND"
        self.footer_lbl = ctk.CTkLabel(
            footer,
            text=f"Output: {self.output_dir}   |   Format: Native Opus (.opus)   |   {ffmpeg_status}",
            font=ctk.CTkFont(size=11),
            text_color=("gray35", "gray70"),
            anchor="w",
        )
        self.footer_lbl.grid(row=0, column=0, sticky="ew", padx=10, pady=6)

        if not getattr(sys, "frozen", False):
            self.update_btn = ctk.CTkButton(
                footer,
                text="Update yt-dlp",
                width=104,
                height=26,
                font=ctk.CTkFont(size=11),
                fg_color=("gray70", "gray28"),
                command=self._update_ytdlp,
            )
            self.update_btn.grid(row=0, column=1, padx=(4, 8), pady=5)

    def _choose_folder(self) -> None:
        chosen = filedialog.askdirectory(initialdir=str(self.output_dir), title="Choose Output Folder")
        if chosen:
            self.output_dir = Path(chosen)
            ffmpeg_status = "FFmpeg: OK" if has_ffmpeg() else "FFmpeg: NOT FOUND"
            self.footer_lbl.configure(
                text=f"Output: {self.output_dir}   |   Format: Native Opus (.opus)   |   {ffmpeg_status}"
            )

    def _open_output_folder(self) -> None:
        self.output_dir.mkdir(parents=True, exist_ok=True)
        os.startfile(str(self.output_dir))

    def _on_submit(self) -> None:
        text = self.query_entry.get().strip()
        if not text:
            return

        self._search_request += 1
        request = self._search_request
        self.action_btn.configure(state="disabled", text="Processing...")
        self.tabs.set("Results")
        mode_text = "Checking link for Topic tracks..." if is_youtube_url(text) else f"Searching for Topic tracks matching '{text}'..."
        self.results_summary.configure(text=mode_text)

        def render_current(render, result) -> None:
            if request == self._search_request:
                render(result)

        def worker() -> None:
            try:
                tracks = inspect_url(text) if is_youtube_url(text) else search_topic_songs(text)
            except Exception as exc:
                self.after(0, render_current, self._render_error, str(exc))
            else:
                self.after(0, render_current, self._render_results, tracks)

        threading.Thread(target=worker, daemon=True).start()

    def _render_error(self, error_msg: str) -> None:
        self.action_btn.configure(state="normal", text="Search / Check Link")
        self.results_summary.configure(text=f"Could not load results: {error_msg}")

    def _render_results(self, tracks: list[TrackItem]) -> None:
        self.action_btn.configure(state="normal", text="Search / Check Link")
        self._result_rows = []
        topic_ids = {track.video_id for track in tracks if track.is_topic}
        for video_id, job in list(self._quality_jobs.items()):
            if video_id not in topic_ids and job.cancel():
                del self._quality_jobs[video_id]

        if not tracks:
            self.results_summary.configure(text="No Topic tracks found.")
            self.results_scroll.set_rows(self._result_rows)
            self._load_thumbnails()
            return

        topic_count = sum(1 for t in tracks if t.is_topic)
        skipped_count = len(tracks) - topic_count
        summary = f"Found {topic_count} Topic track{'s' if topic_count != 1 else ''}"
        if skipped_count:
            summary += f" • {skipped_count} non-Topic {'items' if skipped_count != 1 else 'item'} skipped"
        self.results_summary.configure(text=summary)

        for track in tracks:
            row = TrackResultRow(
                track, on_add=self._add_to_cart, on_download=self._download_direct,
            )
            self._result_rows.append(row)
            self._sync_result_row_state(track.video_id, row)
            if not track.is_topic:
                continue
            if track.quality and track.quality != QUALITY_UNAVAILABLE:
                self._quality_cache[track.video_id] = track.quality
            elif track.video_id in self._quality_cache:
                row.set_quality(self._quality_cache[track.video_id])
            elif not track.quality and track.video_id not in self._quality_jobs:
                self._quality_jobs[track.video_id] = self._quality_pool.submit(self._load_quality, track)
        self.results_scroll.set_rows(self._result_rows)
        self._load_thumbnails()

    def _load_thumbnails(self) -> None:
        urls = dict.fromkeys(row.track.thumbnail_url for row in self._result_rows if row.track.thumbnail_url)
        for url, job in list(self._thumbnail_jobs.items()):
            if url not in urls and job.cancel():
                del self._thumbnail_jobs[url]
        for url in urls:
            if url not in self._thumbnail_jobs:
                self._thumbnail_jobs[url] = self._thumbnail_pool.submit(fetch_thumbnail, url)
        if self._thumbnail_jobs and self._thumbnail_poll is None:
            self._thumbnail_poll = self.after(50, self._show_thumbnails)

    def _show_thumbnails(self) -> None:
        self._thumbnail_poll = None
        for url, job in list(self._thumbnail_jobs.items()):
            if not job.done():
                continue
            del self._thumbnail_jobs[url]
            try:
                image = job.result()
            except (HTTPException, OSError, ValueError, Image.DecompressionBombError):
                continue
            for row in self._result_rows:
                if row.track.thumbnail_url == url:
                    row.set_cover(image)
        if self._thumbnail_jobs:
            self._thumbnail_poll = self.after(50, self._show_thumbnails)

    def _load_quality(self, track: TrackItem) -> None:
        quality = fetch_quality(track.url)

        def show() -> None:
            video_id = track.video_id
            del self._quality_jobs[video_id]
            if quality != QUALITY_UNAVAILABLE:
                self._quality_cache[video_id] = quality
            display_quality = self._quality_cache.get(video_id, quality)
            for row in self._result_rows:
                if row.track.is_topic and row.track.video_id == video_id and not row.track.quality:
                    row.set_quality(display_quality)

        self.after(0, show)

    def _sync_result_row_state(self, video_id: str, row: TrackResultRow) -> None:
        in_cart = video_id in self._cart
        row.set_cart_state(in_cart, can_add=not in_cart and video_id not in self._queued_ids)
        state, ratio, msg = self._track_states.get(video_id, ("", 0.0, ""))
        if state == "queued":
            row.mark_queued()
        elif state == "downloading":
            row.set_progress(ratio, msg)
        elif state == "done":
            row.set_done()
        elif state == "error":
            row.set_error()
        elif state == "cancelled":
            row.set_cancelled()
        else:
            row.set_available()

    def _refresh_result_rows(self, video_id: str) -> None:
        for row in self._result_rows:
            if row.track.video_id == video_id:
                self._sync_result_row_state(video_id, row)

    def _update_result_button(self, video_id: str, state: str, ratio: float = 0.0, msg: str = "") -> None:
        previous = self._track_states.get(video_id)
        self._track_states[video_id] = (state, ratio, msg)
        self._refresh_result_rows(video_id)
        if previous is None or previous[0] != state:
            self._refresh_queue()

    def _finish_download(self, video_id: str, state: str, ratio: float = 0.0, msg: str = "") -> None:
        self._queued_ids.discard(video_id)
        self._finished_counts[state] += 1
        self._update_result_button(video_id, state, ratio, msg)

    def _rename_counted_tab(self, old_name: str, new_name: str) -> str:
        if new_name != old_name:
            selected = self.tabs.get() == old_name
            self.tabs.rename(old_name, new_name)
            if selected:
                self.tabs.set(new_name)
        return new_name

    def _refresh_cart(self) -> None:
        count = len(self._cart)
        self._cart_tab_name = self._rename_counted_tab(self._cart_tab_name, f"Cart ({count})")
        summary = f"{count} track{'s' if count != 1 else ''} selected." if count else "Your cart is empty."
        self.cart_summary.configure(text=summary)
        self.cart_download_btn.configure(state="normal" if count else "disabled")

    def _refresh_queue(self) -> None:
        counts = Counter(state for state, _, _ in self._track_states.values())
        active = counts["queued"] + counts["downloading"]
        self._queue_tab_name = self._rename_counted_tab(self._queue_tab_name, f"Queue ({active})")
        statuses = [
            f'{counts["queued"]} waiting',
            f'{counts["downloading"]} downloading',
            f'{self._finished_counts["done"]} completed',
            f'{self._finished_counts["error"]} failed',
            f'{self._finished_counts["cancelled"]} canceled',
        ]
        self.queue_summary.configure(text="  •  ".join(statuses))

    def _add_to_cart(self, track: TrackItem) -> None:
        video_id = track.video_id
        if not track.is_topic or video_id in self._cart or video_id in self._queued_ids:
            return
        row = ctk.CTkFrame(self.cart_scroll, corner_radius=8)
        row.grid_columnconfigure(0, weight=1)
        title = ctk.CTkLabel(row, text=f"{track.artist} — {track.title}", anchor="w")
        title.grid(row=0, column=0, sticky="ew", padx=(12, 8), pady=8)
        remove_btn = ctk.CTkButton(
            row, text="Remove", width=78, height=28, fg_color=("gray65", "gray30"),
            command=lambda: self._remove_from_cart(video_id),
        )
        remove_btn.grid(row=0, column=1, padx=(4, 12), pady=8)
        row.pack(fill="x", padx=4, pady=4)
        self._cart[video_id] = (track, row)
        self._refresh_result_rows(video_id)
        self._refresh_cart()

    def _remove_from_cart(self, video_id: str) -> None:
        _, row = self._cart.pop(video_id)
        row.destroy()
        self._refresh_result_rows(video_id)
        self._refresh_cart()

    def _download_cart(self) -> None:
        if not self._cart:
            return
        for video_id, (track, row) in list(self._cart.items()):
            self._enqueue_track(track)
            del self._cart[video_id]
            row.destroy()
            self._refresh_result_rows(video_id)
        self._refresh_cart()
        self._refresh_queue()
        self.tabs.set(self._queue_tab_name)

    def _download_direct(self, track: TrackItem) -> None:
        if not self._enqueue_track(track):
            return
        if track.video_id in self._cart:
            self._remove_from_cart(track.video_id)
        else:
            self._refresh_result_rows(track.video_id)
        self._refresh_queue()

    def _enqueue_track(self, track: TrackItem) -> bool:
        if not track.is_topic or track.video_id in self._queued_ids:
            return False

        self._queued_ids.add(track.video_id)
        self._track_states[track.video_id] = ("queued", 0.0, "Queued")
        cancel_event = threading.Event()
        row = QueueItemRow(self.queue_scroll, track, on_cancel=cancel_event.set)
        row.pack(fill="x", padx=4, pady=4)
        self._download_queue.put((track, row, cancel_event))
        return True

    def _apply_download_updates(self) -> None:
        for _ in range(50):
            try:
                callback = self._download_callbacks.get_nowait()
            except queue.Empty:
                break
            callback()
        self._update_queue_wait()
        self._download_poll = self.after(25, self._apply_download_updates)

    def _set_queue_wait(self, deadline: float, rate_limited: bool) -> None:
        self._queue_wait_until = deadline
        self._queue_wait_rate_limited = rate_limited

    def _update_queue_wait(self) -> None:
        remaining = ceil(self._queue_wait_until - monotonic())
        text = ""
        if remaining > 0:
            if self._queue_wait_rate_limited:
                text = f"YouTube rate limit (HTTP 429). Queue resumes in {remaining}s."
            elif self._queued_ids:
                text = f"Next download in {remaining}s."
        if text != self.queue_wait.cget("text"):
            self.queue_wait.configure(text=text)
            if text:
                self.queue_wait.grid(row=1, column=0, columnspan=2, sticky="ew")
            else:
                self.queue_wait.grid_remove()

    def _start_worker(self) -> None:
        def worker() -> None:
            next_download = 0.0
            rate_limit_until = 0.0
            while True:
                track, row, cancel_event = self._download_queue.get()
                vid = track.video_id
                started = False

                def on_progress(ratio: float, msg: str, r: QueueItemRow = row, v: str = vid) -> None:
                    def apply() -> None:
                        r.set_progress(ratio, msg)
                        self._update_result_button(v, "downloading", ratio, msg)

                    self._download_callbacks.put(apply)

                def on_rate_limit(delay: float) -> None:
                    nonlocal rate_limit_until
                    rate_limit_until = max(rate_limit_until, monotonic() + delay)
                    self._download_callbacks.put(
                        lambda deadline=rate_limit_until: self._set_queue_wait(deadline, rate_limited=True)
                    )

                try:
                    pause_until = max(next_download, rate_limit_until)
                    if cancel_event.wait(max(0, pause_until - monotonic())):
                        raise DownloadCancelled("Canceled by user")
                    started = True
                    on_progress(0.0, "Starting...")
                    out_file = download_track(
                        track,
                        self.output_dir,
                        on_progress=on_progress,
                        cancel_event=cancel_event,
                        on_rate_limit=on_rate_limit,
                    )

                    def mark_done(r: QueueItemRow = row, f: str = out_file.name, v: str = vid) -> None:
                        r.set_done(f)
                        self._finish_download(v, "done", 1.0, "Done")

                    self._download_callbacks.put(mark_done)
                except DownloadCancelled:
                    def mark_cancel2(r: QueueItemRow = row, v: str = vid) -> None:
                        r.set_cancelled()
                        self._finish_download(v, "cancelled")

                    self._download_callbacks.put(mark_cancel2)
                except Exception as exc:
                    def mark_err(r: QueueItemRow = row, e: str = str(exc), v: str = vid) -> None:
                        r.set_error(f"Failed: {e}")
                        self._finish_download(v, "error")

                    self._download_callbacks.put(mark_err)
                finally:
                    if started:
                        next_download = monotonic() + DOWNLOAD_GAP_SECONDS
                        if next_download > rate_limit_until:
                            self._download_callbacks.put(
                                lambda deadline=next_download: self._set_queue_wait(deadline, rate_limited=False)
                            )
                    self._download_queue.task_done()

        threading.Thread(target=worker, daemon=True).start()

    def _update_ytdlp(self) -> None:
        self.update_btn.configure(state="disabled", text="Updating...")

        def worker() -> None:
            try:
                proc = subprocess.run(
                    [sys.executable, "-m", "pip", "install", "-U", "yt-dlp", "yt-dlp-ejs"],
                    capture_output=True,
                    text=True,
                    timeout=120,
                )
                ok = proc.returncode == 0
                label = "yt-dlp OK" if ok else "Update failed"
            except Exception:
                label = "Update failed"
            self.after(0, lambda: self.update_btn.configure(state="normal", text=label))

        threading.Thread(target=worker, daemon=True).start()


if __name__ == "__main__":
    app = TopicDLApp()
    app.mainloop()
