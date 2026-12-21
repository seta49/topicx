from __future__ import annotations

import os
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path
import queue
import subprocess
import sys
import threading
from tkinter import filedialog

import customtkinter as ctk

from core.downloader import (
    QUALITY_UNAVAILABLE,
    DownloadCancelled,
    download_track,
    fetch_quality,
    has_ffmpeg,
    inspect_url,
)
from core.search import search_topic_songs
from core.topic_filter import TrackItem, is_youtube_url
from ui.widgets import QueueItemRow, TrackResultRow


class TopicDLApp(ctk.CTk):
    def __init__(self) -> None:
        super().__init__()
        ctk.set_appearance_mode("dark")
        ctk.set_default_color_theme("blue")

        self.title("TopicDL — YouTube Topic Audio Downloader")
        self.geometry("880x600")
        self.minsize(720, 480)

        self.output_dir = Path.home() / "Music" / "TopicDL"
        self.output_dir.mkdir(parents=True, exist_ok=True)

        self._current_results: list[TrackItem] = []
        self._quality_pool = ThreadPoolExecutor(max_workers=3)
        self._quality_cache: dict[str, str] = {}
        self._quality_jobs: dict[str, Future[None]] = {}
        self._result_rows: list[TrackResultRow] = []
        self._result_row_by_id: dict[str, TrackResultRow] = {}
        self._track_states: dict[str, tuple[str, float, str]] = {}
        self._queued_ids: set[str] = set()
        self._download_queue: queue.Queue[tuple[TrackItem, QueueItemRow, threading.Event]] = queue.Queue()

        self._build_ui()
        self._start_worker()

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

        # Tabs: Results & Queue
        self.tabs = ctk.CTkTabview(self, corner_radius=10)
        self.tabs.grid(row=1, column=0, sticky="nsew", padx=14, pady=(0, 8))
        tab_results = self.tabs.add("Results")
        tab_queue = self.tabs.add("Queue")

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

        self.dl_all_btn = ctk.CTkButton(
            results_bar,
            text="Download All Topic Tracks",
            width=160,
            height=30,
            state="disabled",
            command=self._download_all_topic,
        )
        self.dl_all_btn.grid(row=0, column=1, padx=(8, 0))

        self.results_scroll = ctk.CTkScrollableFrame(tab_results, corner_radius=8)
        self.results_scroll.grid(row=1, column=0, sticky="nsew", padx=4, pady=(0, 4))
        self.results_scroll.grid_columnconfigure(0, weight=1)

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

        self.action_btn.configure(state="disabled", text="Processing...")
        self.dl_all_btn.configure(state="disabled")
        self.tabs.set("Results")
        mode_text = "Checking link for Topic tracks..." if is_youtube_url(text) else f"Searching for Topic tracks matching '{text}'..."
        self.results_summary.configure(text=mode_text)

        def worker() -> None:
            try:
                tracks = inspect_url(text) if is_youtube_url(text) else search_topic_songs(text)
                self.after(0, lambda: self._render_results(tracks))
            except Exception as exc:
                self.after(0, lambda err=str(exc): self._render_error(err))

        threading.Thread(target=worker, daemon=True).start()

    def _render_error(self, error_msg: str) -> None:
        self.action_btn.configure(state="normal", text="Search / Check Link")
        self.results_summary.configure(text=f"Could not load results: {error_msg}")

    def _render_results(self, tracks: list[TrackItem]) -> None:
        self.action_btn.configure(state="normal", text="Search / Check Link")
        for widget in self.results_scroll.winfo_children():
            widget.destroy()

        self._current_results = tracks
        self._result_rows = []
        self._result_row_by_id = {}
        topic_ids = {track.video_id for track in tracks if track.is_topic}
        for video_id, job in list(self._quality_jobs.items()):
            if video_id not in topic_ids and job.cancel():
                del self._quality_jobs[video_id]

        if not tracks:
            self.results_summary.configure(text="No Topic tracks found.")
            self.dl_all_btn.configure(state="disabled")
            return

        topic_count = sum(1 for t in tracks if t.is_topic)
        skipped_count = len(tracks) - topic_count
        summary = f"Found {topic_count} Topic track{'s' if topic_count != 1 else ''}"
        if skipped_count:
            summary += f" • {skipped_count} non-Topic {'items' if skipped_count != 1 else 'item'} skipped"
        self.results_summary.configure(text=summary)
        self.dl_all_btn.configure(state="normal" if topic_count > 0 else "disabled")

        for idx, track in enumerate(tracks):
            row = TrackResultRow(self.results_scroll, track, on_download=self._enqueue_track)
            row.grid(row=idx, column=0, sticky="ew", padx=4, pady=4)
            self._result_rows.append(row)
            self._result_row_by_id[track.video_id] = row
            self._sync_result_row_state(track.video_id, row)
            if not track.is_topic:
                continue
            if track.quality and track.quality != QUALITY_UNAVAILABLE:
                self._quality_cache[track.video_id] = track.quality
            elif track.video_id in self._quality_cache:
                row.quality_label.configure(text=self._quality_cache[track.video_id])
            elif not track.quality and track.video_id not in self._quality_jobs:
                self._quality_jobs[track.video_id] = self._quality_pool.submit(self._load_quality, track)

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
                    row.quality_label.configure(text=display_quality)

        self.after(0, show)

    def _sync_result_row_state(self, video_id: str, row: TrackResultRow) -> None:
        state_info = self._track_states.get(video_id)
        if not state_info:
            return
        state, ratio, msg = state_info
        if state == "queued":
            row.mark_queued()
        elif state == "downloading":
            row.set_progress(ratio, msg)
        elif state == "done":
            row.set_done()
        elif state == "error":
            row.set_error()

    def _update_result_button(self, video_id: str, state: str, ratio: float = 0.0, msg: str = "") -> None:
        self._track_states[video_id] = (state, ratio, msg)
        row = self._result_row_by_id.get(video_id)
        if row is None or not row.winfo_exists():
            return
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

    def _download_all_topic(self) -> None:
        for row in self._result_rows:
            if row.track.is_topic and row.track.video_id not in self._queued_ids:
                row.mark_queued()
                self._enqueue_track(row.track)
        self.tabs.set("Queue")

    def _enqueue_track(self, track: TrackItem) -> None:
        if not track.is_topic or track.video_id in self._queued_ids:
            return

        self._queued_ids.add(track.video_id)
        self._track_states[track.video_id] = ("queued", 0.0, "Queued")
        cancel_event = threading.Event()
        row = QueueItemRow(self.queue_scroll, track, on_cancel=cancel_event.set)
        row.pack(fill="x", padx=4, pady=4)
        self.queue_summary.configure(text=f"Tracks in queue: {len(self._queued_ids)}")
        self._download_queue.put((track, row, cancel_event))

    def _start_worker(self) -> None:
        def worker() -> None:
            while True:
                track, row, cancel_event = self._download_queue.get()
                vid = track.video_id
                if cancel_event.is_set():
                    def mark_cancel(r: QueueItemRow = row, v: str = vid) -> None:
                        self._queued_ids.discard(v)
                        r.set_cancelled()
                        self._update_result_button(v, "cancelled")

                    self.after(0, mark_cancel)
                    self._download_queue.task_done()
                    continue

                def on_progress(ratio: float, msg: str, r: QueueItemRow = row, v: str = vid) -> None:
                    def apply() -> None:
                        r.set_progress(ratio, msg)
                        self._update_result_button(v, "downloading", ratio, msg)

                    self.after(0, apply)

                try:
                    out_file = download_track(
                        track,
                        self.output_dir,
                        on_progress=on_progress,
                        cancel_event=cancel_event,
                    )

                    def mark_done(r: QueueItemRow = row, f: str = out_file.name, v: str = vid) -> None:
                        r.set_done(f)
                        self._update_result_button(v, "done", 1.0, "Done")

                    self.after(0, mark_done)
                except DownloadCancelled:
                    def mark_cancel2(r: QueueItemRow = row, v: str = vid) -> None:
                        self._queued_ids.discard(v)
                        r.set_cancelled()
                        self._update_result_button(v, "cancelled")

                    self.after(0, mark_cancel2)
                except Exception as exc:
                    def mark_err(r: QueueItemRow = row, e: str = str(exc), v: str = vid) -> None:
                        self._queued_ids.discard(v)
                        r.set_error(f"Failed: {e}")
                        self._update_result_button(v, "error")

                    self.after(0, mark_err)
                finally:
                    self._download_queue.task_done()

        threading.Thread(target=worker, daemon=True).start()

    def _update_ytdlp(self) -> None:
        self.update_btn.configure(state="disabled", text="Updating...")

        def worker() -> None:
            try:
                proc = subprocess.run(
                    [sys.executable, "-m", "pip", "install", "-U", "yt-dlp"],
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
