from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import shutil
import threading
from typing import Callable

import yt_dlp

from core.topic_filter import (
    TrackItem,
    clean_artist,
    format_duration,
    is_topic_track,
    normalize_url,
    sanitize_filename,
)


class DownloadCancelled(Exception):
    pass


def has_ffmpeg() -> bool:
    return shutil.which("ffmpeg") is not None


def _audio_quality(info: dict) -> str:
    # yt-dlp orders formats from worst to best. Match the Opus-first download.
    audio = [f for f in info.get("formats") or [] if f.get("vcodec") == "none"
             and f.get("acodec") not in (None, "none") and not f.get("has_drm")]
    if not audio:
        return "Quality unavailable"
    best = next((f for f in reversed(audio) if f["acodec"] == "opus"), audio[-1])
    codec = best["acodec"]
    name = "Opus" if codec == "opus" else "AAC" if codec.startswith("mp4a") else codec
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
        return "Quality unavailable"


def inspect_url(url: str, max_playlist_items: int = 100) -> list[TrackItem]:
    """Inspect a YouTube/YT Music video or playlist URL and flag Topic-only items."""
    target = normalize_url(url)
    flat_opts = {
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

    results: list[TrackItem] = []
    with ThreadPoolExecutor(max_workers=4) as pool:
        for item_info in pool.map(_fetch_single_info, urls):
            if item_info:
                results.append(_info_to_track(item_info))

    return results


def download_track(
    track: TrackItem,
    output_dir: Path,
    on_progress: Callable[[float, str], None] | None = None,
    cancel_event: threading.Event | None = None,
) -> Path:
    """Download native Opus audio (remux without re-encoding), metadata, and 1:1 cover."""
    if not track.is_topic:
        raise ValueError(f"Track rejected: {track.reason}")

    output_dir.mkdir(parents=True, exist_ok=True)
    base_name = sanitize_filename(f"{track.artist} - {track.title}")
    outtmpl = str(output_dir / f"{base_name}.%(ext)s")
    final_path: list[Path] = []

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
        if d.get("status") == "finished":
            filepath = d.get("info_dict", {}).get("filepath")
            if filepath:
                final_path.append(Path(filepath))

    ydl_opts = {
        "format": "bestaudio[acodec=opus]/bestaudio",
        "outtmpl": outtmpl,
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
                "key": "FFmpegThumbnailsConvertor",
                "format": "jpg",
            },
            {
                "key": "FFmpegMetadata",
                "add_metadata": True,
            },
            {
                "key": "EmbedThumbnail",
                "already_have_thumbnail": False,
            },
        ],
        "postprocessor_args": {
            "thumbnailsconvertor+ffmpeg_o": [
                "-c:v",
                "mjpeg",
                "-vf",
                "crop='min(iw,ih):min(iw,ih)'",
            ],
        },
    }

    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        ydl.download([track.url])

    if on_progress:
        on_progress(1.0, "Done")

    if final_path and final_path[-1].exists():
        return final_path[-1]

    expected = output_dir / f"{base_name}.opus"
    return expected
