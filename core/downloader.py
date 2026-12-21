from __future__ import annotations

from base64 import b64encode
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from io import BytesIO
from itertools import count
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
from tempfile import TemporaryDirectory
import threading
import time
from typing import Callable

import yt_dlp
from yt_dlp.networking.exceptions import HTTPError
from PIL import Image, ImageOps

from core.topic_filter import (
    TrackItem,
    clean_artist,
    format_duration,
    is_topic_track,
    normalize_url,
    sanitize_filename,
)

QUALITY_UNAVAILABLE = "Quality unavailable"
PORTABLE_TOOLS = Path(sys.executable).resolve().parent / "tools" if getattr(sys, "frozen", False) else None


class DownloadCancelled(Exception):
    pass


def _check_cancelled(event: threading.Event | None) -> None:
    if event is not None and event.is_set():
        raise DownloadCancelled("Canceled by user")


def _retry_delay(header: str | None, attempt: int) -> float:
    delay = float(2 ** (attempt - 1))
    if not header:
        return delay
    try:
        if header.isascii() and header.isdigit():
            requested = int(header)
        else:
            retry_at = parsedate_to_datetime(header)
            if retry_at.tzinfo is None:
                retry_at = retry_at.replace(tzinfo=timezone.utc)
            requested = (retry_at - datetime.now(timezone.utc)).total_seconds()
        return max(delay, requested)
    except (ValueError, TypeError, OverflowError):
        return delay


class _DownloadYoutubeDL(yt_dlp.YoutubeDL):
    def __init__(
        self,
        options: dict,
        cancel_event: threading.Event | None,
        on_progress: Callable[[float, str], None] | None,
        on_rate_limit: Callable[[float], None] | None,
    ) -> None:
        self._cancel_event = cancel_event
        self._retry_progress = on_progress
        self._on_rate_limit = on_rate_limit
        self._transient_retries = 0
        super().__init__(options)

    def urlopen(self, request):
        while True:
            _check_cancelled(self._cancel_event)
            try:
                return super().urlopen(request)
            except HTTPError as error:
                if error.status not in (429, 503):
                    raise
                retry_after = error.response.headers.get("Retry-After")
                error.close()
                delay = _retry_delay(retry_after, self._transient_retries + 1)
                if error.status == 429:
                    delay = max(30.0, delay)
                    if self._on_rate_limit:
                        self._on_rate_limit(delay)
                _check_cancelled(self._cancel_event)
                if self._transient_retries >= 2:
                    raise RuntimeError(f"HTTP {error.status}: automatic retry limit reached") from error
                self._transient_retries += 1
                if delay > 60:
                    raise RuntimeError(f"HTTP {error.status}: retry after {delay:.0f} seconds") from error
                if self._retry_progress:
                    self._retry_progress(0.0, f"HTTP {error.status}. Retrying in {delay:g}s…")
                if self._cancel_event is None:
                    time.sleep(delay)
                elif self._cancel_event.wait(delay):
                    raise DownloadCancelled("Canceled by user") from error


def has_ffmpeg() -> bool:
    if PORTABLE_TOOLS:
        return all((PORTABLE_TOOLS / name).is_file() for name in ("ffmpeg.exe", "ffprobe.exe"))
    return shutil.which("ffmpeg") is not None


def _portable_options() -> dict:
    if PORTABLE_TOOLS is None:
        return {}
    return {
        "ffmpeg_location": str(PORTABLE_TOOLS),
        "js_runtimes": {"node": {"path": str(PORTABLE_TOOLS / "node.exe")}},
    }


def _audio_quality(info: dict) -> str:
    # yt-dlp orders formats from worst to best. Match the Opus-first download.
    audio = [f for f in info.get("formats") or [] if f.get("vcodec") == "none"
             and f.get("acodec") not in (None, "none") and not f.get("has_drm")]
    if not audio:
        return QUALITY_UNAVAILABLE
    best = next((f for f in reversed(audio) if f["acodec"] == "opus"), audio[-1])
    codec = best["acodec"]
    name = "Opus" if codec == "opus" else "AAC" if codec.startswith("mp4a") else codec
    format_id = best.get("format_id")
    if codec == "opus" and format_id:
        name = f"{name} {format_id}"
    rate = best.get("abr") or best.get("tbr")
    return f"Max. {name} · ≈{rate:.0f} kbps" if rate else f"{name} · bitrate unavailable"


def _info_to_track(info: dict) -> TrackItem:
    video_id = info.get("id") or ""
    ok, reason = is_topic_track(info)
    return TrackItem(
        video_id=video_id,
        title=(info.get("track") or info.get("title") or "Unknown Title").strip(),
        artist=clean_artist(info),
        album=(info.get("album") or "").strip(),
        duration=format_duration(info.get("duration")),
        url=info.get("webpage_url") or f"https://www.youtube.com/watch?v={video_id}",
        thumbnail_url=info.get("thumbnail") or "",
        is_topic=ok,
        reason=reason,
        quality=_audio_quality(info),
    )


def _fetch_single_info(url: str) -> dict | None:
    opts = {
        **_portable_options(),
        "quiet": True,
        "no_warnings": True,
        "ignoreerrors": True,
        "skip_download": True,
        "noplaylist": True,
    }
    with yt_dlp.YoutubeDL(opts) as ydl:
        return ydl.extract_info(url, download=False)


def fetch_quality(url: str) -> str:
    try:
        return _audio_quality(_fetch_single_info(url) or {})
    except Exception:
        return QUALITY_UNAVAILABLE


def _inspect_playlist_entry(url: str) -> TrackItem | None:
    try:
        info = _fetch_single_info(url)
        return _info_to_track(info) if info else None
    except Exception:
        return None


def inspect_url(url: str, max_playlist_items: int = 100) -> list[TrackItem]:
    """Inspect a YouTube/YT Music video or playlist URL and flag Topic-only items."""
    target = normalize_url(url)
    flat_opts = {
        **_portable_options(),
        "quiet": True,
        "no_warnings": True,
        "ignoreerrors": True,
        "skip_download": True,
        "extract_flat": "in_playlist",
        "playlistend": max_playlist_items,
    }

    with yt_dlp.YoutubeDL(flat_opts) as ydl:
        info = ydl.extract_info(target, download=False)

    if not info:
        return []

    if info.get("_type") != "playlist":
        return [_info_to_track(info)]

    entries = [e for e in (info.get("entries") or []) if isinstance(e, dict)]
    urls = []
    for entry in entries:
        entry_url = entry.get("url")
        if entry_url and entry_url.startswith("http"):
            urls.append(entry_url)
        elif entry.get("id"):
            urls.append(f"https://www.youtube.com/watch?v={entry['id']}")

    if not urls:
        return []

    with ThreadPoolExecutor(max_workers=4) as pool:
        return [track for track in pool.map(_inspect_playlist_entry, urls) if track is not None]


def _publish_download(staged: Path, output_dir: Path, base_name: str) -> Path:
    limit = _output_name_limit(output_dir)
    for number in count(1):
        suffix = ".opus" if number == 1 else f" ({number}).opus"
        remaining = limit - _path_units(suffix)
        stem_chars = []
        for char in base_name:
            units = _path_units(char)
            if units > remaining:
                break
            remaining -= units
            stem_chars.append(char)
        stem = "".join(stem_chars).rstrip(" .") or "audio"
        target = output_dir / f"{stem}{suffix}"
        try:
            target.touch(exist_ok=False)
        except FileExistsError:
            continue
        try:
            return staged.replace(target)
        except OSError:
            target.unlink(missing_ok=True)
            raise


def _path_units(text: str) -> int:
    if os.name == "nt":
        return len(text.encode("utf-16-le", errors="surrogatepass")) // 2
    return len(os.fsencode(text))


def _output_name_limit(output_dir: Path) -> int:
    if os.name != "nt":
        return 255
    remaining = 259 - _path_units(os.path.join(os.path.abspath(output_dir), ""))
    # Leave room for the working subfolder and FFmpeg's intermediate filenames.
    if remaining < 40:
        raise ValueError("The output folder path is too long. Choose a shorter folder.")
    return min(255, remaining)


def _embed_opus_cover(audio: Path, cover: Path, cancel_event: threading.Event | None = None) -> Path:
    _check_cancelled(cancel_event)
    with Image.open(cover) as source, BytesIO() as buffer:
        image = ImageOps.exif_transpose(source).convert("RGB")
        size = min(*image.size, 720)
        ImageOps.fit(image, (size, size), Image.Resampling.LANCZOS).save(buffer, "JPEG", quality=87)
        jpeg = buffer.getvalue()

    mime = b"image/jpeg"
    # Ogg Opus uses a base64-encoded FLAC picture block in its Vorbis comments.
    picture = struct.pack(">II", 3, len(mime)) + mime + struct.pack(
        ">6I", 0, size, size, 24, 0, len(jpeg)
    ) + jpeg
    metadata = audio.with_name("cover.ffmeta")
    metadata.write_bytes(b";FFMETADATA1\nMETADATA_BLOCK_PICTURE=" + b64encode(picture) + b"\n")

    ffmpeg = str(PORTABLE_TOOLS / "ffmpeg.exe") if PORTABLE_TOOLS else "ffmpeg"
    output = audio.with_name("covered.opus")
    _check_cancelled(cancel_event)
    with subprocess.Popen(
        [ffmpeg, "-v", "error", "-nostdin", "-i", str(audio), "-f", "ffmetadata", "-i", str(metadata),
         "-map", "0:a:0", "-map_metadata", "1", "-map_metadata:s:a:0", "0:s:a:0",
         "-c:a", "copy", str(output)],
        stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace",
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    ) as process:
        while True:
            if cancel_event is not None and cancel_event.is_set():
                process.kill()
                process.communicate()
                _check_cancelled(cancel_event)
            try:
                _, stderr = process.communicate(timeout=0.1 if cancel_event else None)
                break
            except subprocess.TimeoutExpired:
                continue
        if process.returncode:
            raise RuntimeError(f"Could not embed cover art. {stderr.strip()}")
    return output


def download_track(
    track: TrackItem,
    output_dir: Path,
    on_progress: Callable[[float, str], None] | None = None,
    cancel_event: threading.Event | None = None,
    *,
    on_rate_limit: Callable[[float], None] | None = None,
) -> Path:
    """Download native Opus audio (remux without re-encoding), metadata, and 1:1 cover."""
    if not track.is_topic:
        raise ValueError(f"Track rejected: {track.reason}")

    _check_cancelled(cancel_event)
    _output_name_limit(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    base_name = sanitize_filename(f"{track.artist} - {track.title}")

    def progress_hook(d: dict) -> None:
        if cancel_event and cancel_event.is_set():
            raise DownloadCancelled("Canceled by user")

        status = d.get("status")
        if status == "downloading":
            total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
            downloaded = d.get("downloaded_bytes") or 0
            ratio = (downloaded / total) if total > 0 else 0.0
            speed = d.get("_speed_str", "").strip()
            msg = f"Downloading {int(ratio * 100)}%" + (f" ({speed})" if speed else "")
            if on_progress:
                on_progress(min(ratio * 0.85, 0.85), msg)
        elif status == "finished":
            if on_progress:
                on_progress(0.88, "Remuxing Opus and embedding cover art...")

    def postprocessor_hook(d: dict) -> None:
        if cancel_event and cancel_event.is_set():
            raise DownloadCancelled("Canceled by user")

    ydl_opts = {
        **_portable_options(),
        "format": "bestaudio[acodec=opus]/bestaudio",
        "writethumbnail": True,
        "quiet": True,
        "no_warnings": True,
        "noprogress": True,
        "noplaylist": True,
        "progress_hooks": [progress_hook],
        "postprocessor_hooks": [postprocessor_hook],
        "postprocessors": [
            {
                "key": "FFmpegExtractAudio",
                "preferredcodec": "opus",
                "preferredquality": "0",
            },
            {
                "key": "FFmpegMetadata",
                "add_metadata": True,
            },
        ],
    }

    with TemporaryDirectory(prefix=".topicx-", dir=output_dir) as work_dir:
        staged = Path(work_dir) / "audio.opus"
        ydl_opts["outtmpl"] = str(staged.with_suffix(".%(ext)s"))
        with _DownloadYoutubeDL(ydl_opts, cancel_event, on_progress, on_rate_limit) as ydl:
            exit_code = ydl.download([track.url])
        if exit_code or not staged.is_file():
            raise RuntimeError("No Opus file was produced")
        if cancel_event and cancel_event.is_set():
            raise DownloadCancelled("Canceled by user")
        cover = next((file for file in staged.parent.glob("audio.*")
                      if file.suffix.lower() in {".jpg", ".jpeg", ".png", ".webp", ".avif", ".gif", ".bmp"}), None)
        if cover:
            staged = _embed_opus_cover(staged, cover, cancel_event)
        if cancel_event and cancel_event.is_set():
            raise DownloadCancelled("Canceled by user")
        final_path = _publish_download(staged, output_dir, base_name)

    if on_progress:
        on_progress(1.0, "Done")

    return final_path
