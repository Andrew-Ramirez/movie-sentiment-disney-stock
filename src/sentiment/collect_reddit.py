"""Reddit sentiment collection via official OAuth API (praw).

Requires a free Reddit "script" app (REDDIT_CLIENT_ID / REDDIT_CLIENT_SECRET
in .env). Without credentials this collector records a documented gap
(`source_unavailable`) and returns nothing - it never fabricates posts.

Strategy per movie:
- Search movie title across Reddit restricted to known film subreddits
  (r/movies, r/boxoffice, r/marvel, r/starwars, r/disneypixar, r/pixar,
  r/MCUTheories not needed - keep to discussion subreddits).
- Filter results to the pre-release / post-release windows by created_utc.
- Deduplicate by post id; drop very short texts (spam/bot heuristic).

Known limitations (documented, not hidden):
- Reddit search recall is limited to a recent window; older films may return
  few or no in-window posts -> recorded as 'no_data_in_window'.
- Sarcasm and same-name films are only partially filtered.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field

from config.settings import CREDENTIALS

logger = logging.getLogger(__name__)

# Subreddits searched for each film (union; duplicates removed later).
FILM_SUBREDDITS = [
    "movies",
    "boxoffice",
    "disneypixar",
    "pixar",
    "marvelstudios",
    "starwars",
    "dccomics",  # 20th Century / Searchlight adjacent
]

MIN_TEXT_LENGTH = 20  # drop one-liners likely to be spam/bot posts
MAX_POSTS_PER_QUERY = 200


@dataclass
class SentimentPost:
    platform: str
    phase: str              # 'pre_release' | 'post_release'
    external_id: str
    author: str
    published_at: str       # ISO-8601 UTC
    text: str
    source_url: str
    status: str = "collected"   # collected | no_data_in_window | source_unavailable | skipped
    note: str = ""


@dataclass
class RedditCollectionResult:
    posts: list[SentimentPost] = field(default_factory=list)
    status: str = "collected"     # or 'source_unavailable'
    note: str = ""


def collect_reddit_for_movie(
    title: str,
    release_date: str,
    pre_start: str,
    pre_end: str,
    post_start: str,
    post_end: str,
) -> RedditCollectionResult:
    """Collect Reddit posts for one movie within the two sentiment windows."""
    if not (CREDENTIALS.is_available("reddit_client_id")
            and CREDENTIALS.is_available("reddit_client_secret")):
        return RedditCollectionResult(
            status="source_unavailable",
            note="REDDIT_CLIENT_ID/REDDIT_CLIENT_SECRET not set in .env",
        )

    try:
        import praw
    except ImportError:
        return RedditCollectionResult(status="source_unavailable", note="praw not installed")

    try:
        reddit = praw.Reddit(
            client_id=CREDENTIALS.reddit_client_id,
            client_secret=CREDENTIALS.reddit_client_secret,
            user_agent=CREDENTIALS.reddit_user_agent,
        )
    except Exception as exc:  # noqa: BLE001
        return RedditCollectionResult(status="source_unavailable", note=f"praw init failed: {exc}")

    posts: list[SentimentPost] = []
    seen_ids: set[str] = set()

    for sub in FILM_SUBREDDITS:
        try:
            subreddit = reddit.subreddit(sub)
            for submission in subreddit.search(
                title, limit=MAX_POSTS_PER_QUERY, sort="new"
            ):
                if submission.id in seen_ids:
                    continue
                seen_ids.add(submission.id)

                created = _iso_from_epoch(submission.created_utc)
                phase = _classify_phase(created, pre_start, pre_end, post_start, post_end)
                if phase is None:
                    continue  # outside both windows

                text = submission.selftext or submission.title
                if len(text.strip()) < MIN_TEXT_LENGTH:
                    continue  # spam/bot heuristic

                posts.append(
                    SentimentPost(
                        platform="reddit",
                        phase=phase,
                        external_id=submission.id,
                        author=str(submission.author) if submission.author else "",
                        published_at=created,
                        text=text[:4000],
                        source_url=f"https://www.reddit.com{submission.permalink}",
                    )
                )
        except Exception as exc:  # noqa: BLE001 - rate limits, private subs
            logger.warning("Reddit search failed for r/%s '%s': %s", sub, title, exc)
            continue

    if not posts:
        return RedditCollectionResult(
            status="no_data_in_window",
            note=f"No in-window Reddit posts found for '{title}' "
                 "(search recall limitation for older films)",
        )
    return RedditCollectionResult(posts=posts)


def _iso_from_epoch(epoch: float) -> str:
    from datetime import datetime, timezone

    return datetime.fromtimestamp(epoch, tz=timezone.utc).isoformat(timespec="seconds")


def _classify_phase(
    created_iso: str,
    pre_start: str,
    pre_end: str,
    post_start: str,
    post_end: str,
) -> str | None:
    d = created_iso[:10]
    if pre_start <= d <= pre_end:
        return "pre_release"
    if post_start <= d <= post_end:
        return "post_release"
    return None
