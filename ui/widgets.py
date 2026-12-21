from __future__ import annotations

import tkinter as tk
from typing import Callable

import customtkinter as ctk

from core.topic_filter import TrackItem


def _draw_rounded_rect(
    canvas: tk.Canvas,
    x1: float,
    y1: float,
    x2: float,
    y2: float,
    radius: float,
    **kwargs,
) -> int:
    r = min(radius, (x2 - x1) / 2, (y2 - y1) / 2)
    if r <= 0:
        return canvas.create_rectangle(x1, y1, x2, y2, **kwargs)
    points = [
        x1 + r, y1,
        x2 - r, y1,
        x2, y1,
        x2, y1 + r,
        x2, y2 - r,
        x2, y2,
        x2 - r, y2,
        x1 + r, y2,
        x1, y2,
        x1, y2 - r,
        x1, y1 + r,
        x1, y1,
    ]
    return canvas.create_polygon(points, smooth=True, splinesteps=16, **kwargs)


class DownloadProgressButton(ctk.CTkFrame):
    """Button with smooth 0-100% progress fill animation right inside the button."""

    WIDTH = 112
    HEIGHT = 30
    RADIUS = 6

    def __init__(
        self,
        master: ctk.CTkBaseClass,
        enabled: bool,
        on_click: Callable[[], None],
    ) -> None:
        super().__init__(master, width=self.WIDTH, height=self.HEIGHT, fg_color="transparent")
        self.pack_propagate(False)
        self._on_click = on_click
        self._state = "idle" if enabled else "disabled"
        self._hover = False
        self._label = "Download" if enabled else "Skipped"
        self._target = 0.0
        self._displayed = 0.0
        self._anim_job: str | None = None

        bg = self._resolve_parent_bg(master)
        self._canvas = tk.Canvas(
            self,
            width=self.WIDTH,
            height=self.HEIGHT,
            bg=bg,
            highlightthickness=0,
            bd=0,
            cursor="hand2" if enabled else "arrow",
        )
        self._canvas.pack(fill="both", expand=True)
        self._canvas.bind("<Configure>", lambda _e: self._redraw())
        self._canvas.bind("<Enter>", self._on_enter)
        self._canvas.bind("<Leave>", self._on_leave)
        self._canvas.bind("<Button-1>", self._handle_click)
        self._redraw()

    @staticmethod
    def _resolve_parent_bg(master: ctk.CTkBaseClass) -> str:
        mode_idx = 1 if ctk.get_appearance_mode().lower() == "dark" else 0
        fg = master.cget("fg_color")
        if isinstance(fg, (tuple, list)):
            return fg[mode_idx]
        if isinstance(fg, str) and fg != "transparent":
            return fg
        return "#2b2b2b" if mode_idx == 1 else "#e5e7eb"

    def _on_enter(self, _event: tk.Event) -> None:
        if self._state in ("idle", "error", "cancelled"):
            self._hover = True
            self._redraw()

    def _on_leave(self, _event: tk.Event) -> None:
        if self._hover:
            self._hover = False
            self._redraw()

    def _handle_click(self, _event: tk.Event) -> None:
        if self._state not in ("idle", "error", "cancelled"):
            return
        self._hover = False
        self.set_queued()
        self._on_click()

    def set_queued(self) -> None:
        self._state = "queued"
        self._label = "Queued"
        self._target = 0.0
        self._displayed = 0.0
        self._canvas.configure(cursor="arrow")
        self._redraw()

    def set_progress(self, ratio: float, status: str = "") -> None:
        self._state = "downloading"
        clamped = max(0.0, min(1.0, ratio))
        self._target = clamped
        pct = int(round(clamped * 100))
        self._label = "Remux..." if ("remux" in status.lower() and pct >= 88) else f"{pct}%"
        self._canvas.configure(cursor="arrow")
        self._schedule_anim()

    def set_done(self) -> None:
        self._state = "done"
        self._label = "Done ✓"
        self._target = 1.0
        self._displayed = 1.0
        self._canvas.configure(cursor="arrow")
        self._cancel_anim()
        self._redraw()

    def set_error(self) -> None:
        self._state = "error"
        self._label = "Failed • Retry"
        self._target = 0.0
        self._displayed = 0.0
        self._canvas.configure(cursor="hand2")
        self._cancel_anim()
        self._redraw()

    def set_cancelled(self) -> None:
        self._state = "cancelled"
        self._label = "Download"
        self._target = 0.0
        self._displayed = 0.0
        self._canvas.configure(cursor="hand2")
        self._cancel_anim()
        self._redraw()

    def _cancel_anim(self) -> None:
        if self._anim_job is not None:
            try:
                self.after_cancel(self._anim_job)
            except Exception:
                pass
            self._anim_job = None

    def _schedule_anim(self) -> None:
        if self._anim_job is None:
            self._anim_job = self.after(16, self._step_anim)

    def _step_anim(self) -> None:
        self._anim_job = None
        if not self.winfo_exists():
            return
        diff = self._target - self._displayed
        if abs(diff) <= 0.006:
            self._displayed = self._target
            self._redraw()
            return
        self._displayed += diff * 0.28
        self._redraw()
        self._schedule_anim()

    def _redraw(self) -> None:
        c = self._canvas
        w = max(c.winfo_width(), self.WIDTH)
        h = max(c.winfo_height(), self.HEIGHT)
        c.delete("all")

        if self._state == "disabled":
            track_color = "#4b5563"
            text_color = "#cbd5e1"
        elif self._state in ("idle", "cancelled"):
            track_color = "#1d4ed8" if self._hover else "#2563eb"
            text_color = "#ffffff"
        elif self._state == "error":
            track_color = "#b91c1c" if self._hover else "#dc2626"
            text_color = "#ffffff"
        elif self._state == "done":
            track_color = "#16a34a"
            text_color = "#ffffff"
        else:
            track_color = "#374151"
            text_color = "#ffffff"

        _draw_rounded_rect(c, 1, 1, w - 1, h - 1, self.RADIUS, fill=track_color, outline="")

        if self._state == "downloading" and self._displayed > 0.01:
            fill_w = max(self.RADIUS * 2, (w - 2) * self._displayed)
            _draw_rounded_rect(
                c,
                1,
                1,
                min(w - 1, 1 + fill_w),
                h - 1,
                self.RADIUS,
                fill="#2563eb",
                outline="",
            )

        c.create_text(
            w / 2,
            h / 2,
            text=self._label,
            fill=text_color,
            font=("Segoe UI", 9, "bold"),
        )


class TrackResultRow(ctk.CTkFrame):
    """Single row in the Search / URL Inspection results list."""

    def __init__(
        self,
        master: ctk.CTkBaseClass,
        track: TrackItem,
        on_download: Callable[[TrackItem], None],
    ) -> None:
        super().__init__(master, corner_radius=8)
        self.track = track
        self._on_download = on_download

        self.grid_columnconfigure(0, weight=1)

        info_frame = ctk.CTkFrame(self, fg_color="transparent")
        info_frame.grid(row=0, column=0, sticky="ew", padx=(12, 8), pady=8)
        info_frame.grid_columnconfigure(0, weight=1)

        title_lbl = ctk.CTkLabel(
            info_frame,
            text=track.title,
            font=ctk.CTkFont(size=13, weight="bold"),
            anchor="w",
        )
        title_lbl.grid(row=0, column=0, sticky="ew")

        parts = [track.artist]
        if track.album:
            parts.append(track.album)
        parts.append(track.duration)
        if not track.is_topic:
            parts.append(track.reason)

        meta_lbl = ctk.CTkLabel(
            info_frame,
            text="  •  ".join(parts),
            font=ctk.CTkFont(size=11),
            text_color=("gray35", "gray68"),
            anchor="w",
        )
        meta_lbl.grid(row=1, column=0, sticky="ew", pady=(2, 0))
        if track.is_topic:
            self.quality_label = ctk.CTkLabel(
                info_frame, text=track.quality or "Checking quality…", height=16,
                font=ctk.CTkFont(size=11), text_color=("gray35", "gray68"), anchor="w",
            )
            self.quality_label.grid(row=2, column=0, sticky="ew")

        badge_text = "TOPIC" if track.is_topic else "NON-TOPIC"
        badge_fg = ("#16a34a", "#15803d") if track.is_topic else ("#6b7280", "#4b5563")
        badge = ctk.CTkLabel(
            self,
            text=badge_text,
            font=ctk.CTkFont(size=10, weight="bold"),
            fg_color=badge_fg,
            text_color="white",
            corner_radius=6,
            padx=8,
            pady=2,
        )
        badge.grid(row=0, column=1, padx=6, pady=8)

        self.dl_btn = DownloadProgressButton(
            self,
            enabled=track.is_topic,
            on_click=self._handle_click,
        )
        self.dl_btn.grid(row=0, column=2, padx=(4, 12), pady=8)

    def _handle_click(self) -> None:
        self._on_download(self.track)

    def mark_queued(self) -> None:
        if self.track.is_topic:
            self.dl_btn.set_queued()

    def set_progress(self, ratio: float, status: str = "") -> None:
        if self.track.is_topic:
            self.dl_btn.set_progress(ratio, status)

    def set_done(self) -> None:
        if self.track.is_topic:
            self.dl_btn.set_done()

    def set_error(self) -> None:
        if self.track.is_topic:
            self.dl_btn.set_error()

    def set_cancelled(self) -> None:
        if self.track.is_topic:
            self.dl_btn.set_cancelled()


class QueueItemRow(ctk.CTkFrame):
    """Single row in the active Download Queue tab."""

    def __init__(
        self,
        master: ctk.CTkBaseClass,
        track: TrackItem,
        on_cancel: Callable[[], None],
    ) -> None:
        super().__init__(master, corner_radius=8)
        self._on_cancel = on_cancel
        self.grid_columnconfigure(0, weight=1)

        title_lbl = ctk.CTkLabel(
            self,
            text=f"{track.artist} — {track.title}",
            font=ctk.CTkFont(size=13, weight="bold"),
            anchor="w",
        )
        title_lbl.grid(row=0, column=0, sticky="ew", padx=(12, 8), pady=(8, 2))

        self.status_lbl = ctk.CTkLabel(
            self,
            text="Queued",
            font=ctk.CTkFont(size=11),
            text_color=("gray35", "gray70"),
            anchor="w",
        )
        self.status_lbl.grid(row=1, column=0, sticky="ew", padx=(12, 8), pady=(0, 6))

        self.progress = ctk.CTkProgressBar(self, height=8)
        self.progress.set(0.0)
        self.progress.grid(row=2, column=0, columnspan=2, sticky="ew", padx=12, pady=(0, 10))

        self.cancel_btn = ctk.CTkButton(
            self,
            text="Cancel",
            width=72,
            height=28,
            fg_color=("gray65", "gray30"),
            hover_color=("#dc2626", "#b91c1c"),
            command=self._handle_cancel,
        )
        self.cancel_btn.grid(row=0, column=1, rowspan=2, padx=(4, 12), pady=8)

    def _handle_cancel(self) -> None:
        self.cancel_btn.configure(state="disabled", text="Canceling...")
        self._on_cancel()

    def set_progress(self, value: float, status: str) -> None:
        self.progress.set(max(0.0, min(1.0, value)))
        self.status_lbl.configure(text=status)

    def set_done(self, filename: str) -> None:
        self.progress.set(1.0)
        self.status_lbl.configure(text=f"Done • {filename}", text_color=("#15803d", "#4ade80"))
        self.cancel_btn.configure(state="disabled", text="Done", fg_color=("#16a34a", "#15803d"))

    def set_error(self, message: str) -> None:
        self.status_lbl.configure(text=message, text_color=("#dc2626", "#f87171"))
        self.cancel_btn.configure(state="disabled", text="Failed")

    def set_cancelled(self) -> None:
        self.status_lbl.configure(text="Canceled", text_color=("gray45", "gray60"))
        self.cancel_btn.configure(state="disabled", text="Cancel")
