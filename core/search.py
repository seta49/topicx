from __future__ import annotations

from ytmusicapi import YTMusic

from core.topic_filter import TrackItem, is_topic_track

_ytmusic: YTMusic | None = None


def _get_client() -> YTMusic:
    global _ytmusic
    if _ytmusic is None:
        _ytmusic = YTMusic()
    return _ytmusic


def search_topic_songs(query: str, limit: int = 20) -> list[TrackItem]:
    """Search YouTube Music strictly for official Art Tracks (Topic songs)."""
    cleaned_query = query.strip()
    if not cleaned_query:
        return []

    results = _get_client().search(cleaned_query, filter="songs", limit=limit)
    tracks: list[TrackItem] = []

    for item in results:
        if item.get("resultType") != "song":
            continue

        video_id = item.get("videoId")
        if not video_id:
            continue

        is_topic, reason = is_topic_track(item, require_video_type=True)
        if not is_topic:
            continue

        artists = [
            a.get("name", "").strip()
            for a in (item.get("artists") or [])
            if isinstance(a, dict) and a.get("name")
        ]
        artist_str = ", ".join(artists) or "Unknown Artist"

        album_info = item.get("album")
        album_name = album_info.get("name", "").strip() if isinstance(album_info, dict) else ""

        thumbs = item.get("thumbnails") or []
        thumb_url = thumbs[-1].get("url", "") if thumbs and isinstance(thumbs[-1], dict) else ""

        tracks.append(
            TrackItem(
                video_id=video_id,
                title=(item.get("title") or "Unknown Title").strip(),
                artist=artist_str,
                album=album_name,
                duration=item.get("duration") or "--:--",
                url=f"https://music.youtube.com/watch?v={video_id}",
                thumbnail_url=thumb_url,
                is_topic=True,
                reason=reason,
            )
        )

    return tracks
