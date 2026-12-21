from __future__ import annotations

import tkinter as tk
from tkinter import font as tkfont
from typing import Callable

import customtkinter as ctk
from PIL import Image, ImageTk

from core.topic_filter import TrackItem


class CountedTabview(ctk.CTkTabview):
    def _grid_forget_all_tabs(self, exclude_name: str | None = None) -> None:
        # CTk's delayed cleanup can run after a count has renamed the selected tab.
        super()._grid_forget_all_tabs(exclude_name=self.get() if exclude_name is not None else None)


class ResultsList(ctk.CTkFrame):
    """Draw search results on one canvas and scroll its contents by pixels."""

    def __init__(self, master: ctk.CTkBaseClass) -> None:
        super().__init__(master, corner_radius=8)
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(0, weight=1)
        self.canvas = tk.Canvas(self, highlightthickness=0, bd=0, yscrollincrement=1)
        self.canvas.grid(row=0, column=0, sticky="nsew", padx=(4, 0), pady=4)
        self.scrollbar = ctk.CTkScrollbar(self, command=self._scroll)
        self.scrollbar.grid(row=0, column=1, sticky="ns", padx=(0, 4), pady=4)
        self.canvas.configure(yscrollcommand=self.scrollbar.set)

        self._rows: list[TrackResultRow] = []
        self._height = 0
        self._target = 0.0
        self._scroll_job: str | None = None
        self._draw_job: str | None = None
        self.canvas.bind("<Configure>", lambda _event: self._schedule_draw())
        self.canvas.bind("<Button-1>", self._on_click)
        self.canvas.bind("<Motion>", self._update_cursor)
        top = self.winfo_toplevel()
        for event in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
            top.bind(event, self._on_wheel, add="+")

    def set_rows(self, rows: list[TrackResultRow]) -> None:
        self._rows = rows
        self._stop_scrolling()
        self.canvas.delete("all")
        self.canvas.yview_moveto(0)
        self._schedule_draw()

    def _schedule_draw(self) -> None:
        if self._draw_job is None:
            self._draw_job = self.after_idle(self._draw_results)

    def _draw_results(self) -> None:
        self._draw_job = None
        top = self.canvas.canvasy(0)
        self.canvas.delete("all")
        self.canvas.configure(bg=self._apply_appearance_mode(self.cget("fg_color")))
        scale = self._get_widget_scaling()
        fonts = (
            tkfont.Font(root=self, family="Segoe UI", size=-max(1, round(13 * scale)), weight="bold"),
            tkfont.Font(root=self, family="Segoe UI", size=-max(1, round(11 * scale))),
            tkfont.Font(root=self, family="Segoe UI", size=-max(1, round(11 * scale)), weight="bold"),
        )
        self._fonts = fonts
        width = self.canvas.winfo_width()
        y = round(4 * scale)
        for index, row in enumerate(self._rows):
            y = row.draw(self.canvas, index, y, width, scale, fonts)
        self._height = max(y, self.canvas.winfo_height())
        self._target = min(self._target, self._height - self.canvas.winfo_height())
        self.canvas.configure(scrollregion=(0, 0, width, self._height))
        self.canvas.yview_moveto(top / self._height)

    def _button_at_cursor(self) -> tuple[TrackResultRow, str] | None:
        for tag in self.canvas.gettags("current"):
            action, _, index = tag.partition(":")
            if action in ("cart", "download"):
                return self._rows[int(index)], action
        return None

    def _update_cursor(self, _event: tk.Event) -> None:
        cursor = "hand2" if self._button_at_cursor() else ""
        if self.canvas.cget("cursor") != cursor:
            self.canvas.configure(cursor=cursor)

    def _on_click(self, _event: tk.Event) -> None:
        button = self._button_at_cursor()
        if button is not None:
            row, action = button
            row.invoke(action)

    def _scroll(self, *args: str) -> None:
        if args[0] == "scroll" and args[2] == "units":
            self._scroll_by(int(args[1]) / 3)
            return
        self._stop_scrolling()
        self.canvas.yview(*args)

    def _stop_scrolling(self) -> None:
        if self._scroll_job is not None:
            self.after_cancel(self._scroll_job)
            self._scroll_job = None

    def _on_wheel(self, event: tk.Event) -> str | None:
        target = self.winfo_containing(event.x_root, event.y_root) or event.widget
        if target is not self.canvas:
            return None
        if event.num in (4, 5):
            steps = -1 if event.num == 4 else 1
        elif event.delta:
            steps = -event.delta / 120
        else:
            return None
        self._scroll_by(steps)
        return "break"

    def _scroll_by(self, steps: float) -> None:
        origin = self._target if self._scroll_job is not None else self.canvas.canvasy(0)
        limit = max(0, self._height - self.canvas.winfo_height())
        self._target = max(0, min(limit, origin + self._apply_widget_scaling(88) * steps))
        if self._scroll_job is None:
            self._animate_scroll()

    def _animate_scroll(self) -> None:
        self._scroll_job = None
        if not self._height:
            return
        offset = self.canvas.canvasy(0)
        distance = self._target - offset
        at_target = abs(distance) <= 2
        next_offset = self._target if at_target else offset + distance * 0.35
        self.canvas.yview_moveto(next_offset / self._height)
        if not at_target:
            self._scroll_job = self.after(15, self._animate_scroll)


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


class TrackResultRow:
    """Result content and buttons drawn directly on the Results canvas."""

    def __init__(
        self,
        track: TrackItem,
        on_add: Callable[[TrackItem], None],
        on_download: Callable[[TrackItem], None],
    ) -> None:
        self.track = track
        self._on_add = on_add
        self._on_download = on_download
        self._canvas: tk.Canvas | None = None
        self._image: Image.Image | None = None
        self._photo: ImageTk.PhotoImage | None = None
        self._quality = track.quality or "Checking quality…"
        self._in_cart = False
        self._can_add = track.is_topic
        self._state = "idle" if track.is_topic else "disabled"
        self._download_label = "Download" if track.is_topic else "Skipped"
        self._progress = 0.0

    def draw(
        self, canvas: tk.Canvas, index: int, y: int, width: int, scale: float,
        fonts: tuple[tkfont.Font, tkfont.Font, tkfont.Font],
    ) -> int:
        self._canvas = canvas
        self._index = index
        unit = round
        gap = unit(8 * scale)
        self._cover_size = unit(48 * scale)
        self._cover_left = unit(16 * scale)
        left = self._cover_left + self._cover_size + unit(12 * scale)
        self._button_width = unit(112 * scale)
        self._button_height = unit(30 * scale)
        self._button_right = width - unit(14 * scale)
        self._button_font = fonts[2]
        badge_right = self._button_right - 2 * (self._button_width + gap)
        available = max(1, badge_right - left - unit(92 * scale))
        text_width = min(available, unit(720 * scale))
        parts = [self.track.artist]
        if self.track.album:
            parts.append(self.track.album)
        parts.append(self.track.duration)
        if not self.track.is_topic:
            parts.append(self.track.reason)

        dark = ctk.get_appearance_mode().lower() == "dark"
        heading, muted = ("#f0f0f0", "#b3b3b3") if dark else ("#202020", "#555555")
        row_bg = "#2b2b2b" if dark else "#ebebeb"
        title = canvas.create_text(left, y + gap, anchor="nw", text=self.track.title,
                                   fill=heading, width=text_width, font=fonts[0])
        meta = canvas.create_text(left, canvas.bbox(title)[3] + 1, anchor="nw",
                                  text="  •  ".join(parts), fill=muted, width=text_width, font=fonts[1])
        bottom = canvas.bbox(meta)[3]
        if self.track.is_topic:
            self._quality_item = canvas.create_text(left, bottom + 1, anchor="nw", text=self._quality,
                                                   fill=muted, font=fonts[1])
            bottom = canvas.bbox(self._quality_item)[3]
        height = max(self._cover_size + 2 * gap, bottom - y + gap)
        background = _draw_rounded_rect(
            canvas, gap, y, width - gap, y + height, 6, fill=row_bg, outline="",
        )
        canvas.tag_lower(background)
        self._center = y + height // 2
        self._cover_tag = f"cover:{index}"
        self._buttons_tag = f"buttons:{index}"
        self._paint_cover()

        badge = "TOPIC" if self.track.is_topic else "NON-TOPIC"
        badge_width = fonts[2].measure(badge) + unit(16 * scale)
        color = "#15803d" if self.track.is_topic else "#526074"
        _draw_rounded_rect(canvas, badge_right - badge_width, self._center - self._button_height / 2,
                           badge_right, self._center + self._button_height / 2, 6, fill=color, outline="")
        canvas.create_text(badge_right - badge_width / 2, self._center, text=badge, fill="white", font=fonts[2])
        self._paint_buttons()
        return y + height + gap

    def set_quality(self, text: str) -> None:
        self._quality = text
        if self._canvas is not None and self.track.is_topic:
            self._canvas.itemconfigure(self._quality_item, text=text)

    def set_cover(self, image: Image.Image) -> None:
        self._image = image
        self._photo = None
        self._paint_cover()

    def _paint_cover(self) -> None:
        canvas = self._canvas
        if canvas is None:
            return
        canvas.delete(self._cover_tag)
        left = self._cover_left
        size = self._cover_size
        if self._image is not None:
            if self._photo is None or self._photo.width() != size:
                resized = self._image.resize((size, size), Image.Resampling.LANCZOS)
                self._photo = ImageTk.PhotoImage(resized, master=canvas)
            canvas.create_image(left + size / 2, self._center, image=self._photo, tags=self._cover_tag)
        else:
            _draw_rounded_rect(canvas, left, self._center - size / 2, left + size, self._center + size / 2,
                               5, fill="#414141", outline="", tags=self._cover_tag)
            canvas.create_text(left + size / 2, self._center, text="♪", fill="#b3b3b3", tags=self._cover_tag)

    def set_cart_state(self, in_cart: bool, can_add: bool) -> None:
        can_add = can_add and self.track.is_topic
        if (self._in_cart, self._can_add) == (in_cart, can_add):
            return
        self._in_cart = in_cart
        self._can_add = can_add
        self._paint_buttons()

    def _set_download(self, state: str, label: str, progress: float = 0.0) -> None:
        if not self.track.is_topic:
            return
        self._state, self._download_label, self._progress = state, label, progress
        self._paint_buttons()

    def mark_queued(self) -> None:
        self._set_download("queued", "Queued")

    def set_progress(self, ratio: float, status: str = "") -> None:
        ratio = max(0.0, min(1.0, ratio))
        label = "Remux..." if "remux" in status.lower() else f"{ratio:.0%}"
        self._set_download("downloading", label, ratio)

    def set_done(self) -> None:
        self._set_download("done", "Download again")

    def set_error(self) -> None:
        self._set_download("error", "Failed • Retry")

    def set_cancelled(self) -> None:
        self._set_download("cancelled", "Canceled • Retry")

    def set_available(self) -> None:
        self._set_download("idle", "Download")

    def _paint_buttons(self) -> None:
        if self._canvas is None:
            return
        self._canvas.delete(self._buttons_tag)
        cart_color = "#226897" if self._can_add else "#4b5563"
        self._draw_button("cart", "In Cart" if self._in_cart else "Add to Cart", cart_color,
                          self._button_right - self._button_width - self._button_height / 4, self._can_add)
        color = {"idle": "#2563eb", "error": "#b91c1c", "done": "#15803d"}.get(self._state, "#4b5563")
        self._draw_button("download", self._download_label, color, self._button_right,
                          self._can_download(), self._progress)

    def _can_download(self) -> bool:
        return self._state in ("idle", "done", "error", "cancelled")

    def _draw_button(
        self, action: str, label: str, color: str, right: float, enabled: bool, progress: float = 0.0,
    ) -> None:
        canvas = self._canvas
        tags = (self._buttons_tag, f"{action}:{self._index}") if enabled else (self._buttons_tag,)
        left = right - self._button_width
        top = self._center - self._button_height / 2
        bottom = top + self._button_height
        _draw_rounded_rect(canvas, left, top, right, bottom, 5, fill=color, outline="", tags=tags)
        if progress:
            _draw_rounded_rect(canvas, left, top, left + self._button_width * progress, bottom,
                               5, fill="#2563eb", outline="", tags=tags)
        canvas.create_text(left + self._button_width / 2, self._center,
                           text=label, fill="white", font=self._button_font, tags=tags)

    def invoke(self, action: str) -> None:
        if action == "cart" and self._can_add:
            self._on_add(self.track)
        elif action == "download" and self._can_download():
            self._on_download(self.track)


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
