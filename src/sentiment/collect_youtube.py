"""YouTube comment collection via the YouTube Data API v3.

Requires a free Google Cloud API key with YouTube Data API v3 enabled
(YOUTUBE_API_KEY in .env). Without it, a documented gap is recorded.

Strategy per movie:
1. Search for the official trailer for the movie title.
2. For the top trailer result, page through comment threads
   (1 quota unit per call; free tier ~10,000/day).
3. Keep comments whose published timestamp falls in the pre/post windows.

Known limitations:
- Trailer identification can pick the wrong video for common titles
  (e.g. generic names); the search query includes the year to reduce this.
- Comment threads are top-level + limited replies; not exhaustive.
- Quota caps how many movies can be processed per day.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field

import requests

from config.settings import CREDENTIALS

logger = logging.getLogger(__name__)

SEARCH_URL = "https://www.googleapis.com/youtube/v3/search"
COMMENTS_URL = "https://www.googleapis.com/youtube/v3/commentThreads"

MAX_COMMENTS_PER_VIDEO = 300   # ~3 pages of 100
MIN_TEXT_LENGTH = 10


@dataclass
class SentimentPost:
    platform: str
    phase: str
    external_id: str
    author: str
    published_at: str
    text: str
    source_url: str
    status: str = "collected"
    note: str = ""


@dataclass
class YouTubeCollectionResult:
    posts: list[SentimentPost] = field(default_factory=list)
    status: str = "collected"
    note: str = ""


def collect_youtube_for_movie(
    title: str,
    release_year: str,
    pre_start: str,
    pre_end: str,
    post_start: str,
    post_end: str,
) -> YouTubeCollectionResult:
    """Find a trailer for the movie and collect in-window comments."""
    if not CREDENTIALS.is_available("youtube_api_key"):
        return YouTubeCollectionResult(
            status="source_unavailable",
            note="YOUTUBE_API_KEY not set in .env",
        )

    video_id = _find_trailer(title, release_year)
    if not video_id:
        return YouTubeCollectionResult(
            status="no_data_in_window",
            note=f"No trailer found for '{title}'",
        )

    posts: list[SentimentPost] = []
    page_token: str | None = None
    fetched = 0
    while fetched < MAX_COMMENTS_PER_VIDEO:
        params = {
            "key": CREDENTIALS.youtube_api_key,
            "videoId": video_id,
            "order": "time",
            "maxResults": 100,
            "textFormat": "plainText",
            "part": "snippet",
        }
        if page_token:
            params["pageToken"] = page_token
        try:
            resp = requests.get(COMMENTS_URL, params=params, timeout=30)
            resp.raise_for_status()
            data = resp.json()
        except requests.RequestException as exc:
            logger.warning("YouTube comments request failed for %s: %s", video_id, exc)
            break

        for item in data.get("items", []):
            snippet = item.get("snippet", {}).get("topLevelComment", {}).get("snippet", {})
            text = snippet.get("textDisplay", "")
            published = snippet.get("publishedAt", "")
            if not text or not published:
                continue
            if len(text.strip()) < MIN_TEXT_LENGTH:
                continue
            created = published[:10]
            phase = _classify_phase(created, pre_start, pre_end, post_start, post_end)
            if phase is None:
                continue
            posts.append(
                SentimentPost(
                    platform="youtube",
                    phase=phase,
                    external_id=item.get("id", ""),
                    author=snippet.get("authorDisplayName", ""),
                    published_at=published,
                    text=text[:4000],
                    source_url=f"https://www.youtube.com/watch?v={video_id}",
                )
            )
            fetched += 1

        page_token = data.get("nextPageToken")
        if not page_token:
            break

    if not posts:
        return YouTubeCollectionResult(
            status="no_data_in_window",
            note=f"Trailer {video_id} found but no in-window comments for '{title}'",
        )
    return YouTubeCollectionResult(posts=posts)


def _find_trailer(title: str, release_year: str) -> str | None:
    """Search for the movie's official trailer; return the first video id."""
    query = f"{title} {release_year} official trailer"
    try:
        resp = requests.get(
            SEARCH_URL,
            params={
                "key": CREDENTIALS.youtube_api_key,
                "q": query,
                "type": "video",
                "videoEmbeddable": "true",
                "maxResults": 5,
                "part": "snippet",
            },
            timeout=30,
        )
        resp.raise_for_status()
        items = resp.json().get("items", [])
    except requests.RequestException as exc:
        logger.warning("YouTube search failed for '%s': %s", title, exc)
        return None

    for item in items:
        vid = item.get("id", {}).get("videoId")
        if vid:
            return vid
    return None


def _classify_phase(
    day: str, pre_start: str, pre_end: str, post_start: str, post_end: str
) -> str | None:
    if pre_start <= day <= pre_end:
        return "pre_release"
    if post_start <= day <= post_end:
        return "post_release"
    return None
