"""Sentiment collection orchestrator.

Runs all available sentiment sources for a movie, unions their results, and
records a per-source coverage report so gaps are explicit:

  collected            - real posts retrieved and stored
  no_data_in_window    - source reachable but no posts inside the windows
  source_unavailable   - credentials/config missing or endpoint failed

Nothing is imputed. A movie with zero posts across all sources is reported
as having no sentiment coverage and is excluded from sentiment-related
statistical tests (but still appears in the movie list and stock analysis).
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import date, timedelta

from src.sentiment.collect_imdb import IMDbCollectionResult
from src.sentiment.collect_reddit import RedditCollectionResult
from src.sentiment.collect_youtube import YouTubeCollectionResult

logger = logging.getLogger(__name__)

PHASE_PRE = "pre_release"
PHASE_POST = "post_release"


@dataclass
class MovieSentimentCoverage:
    title: str
    sources: dict[str, dict] = field(default_factory=dict)  # platform -> {status, note, n_posts}

    @property
    def any_collected(self) -> bool:
        return any(v["status"] == "collected" and v["n_posts"] > 0
                   for v in self.sources.values())


def window_dates(release_date: str) -> dict[str, str]:
    """Compute the four window boundary dates (inclusive) for a release date."""
    rel = date.fromisoformat(release_date)
    return {
        "pre_start": (rel - timedelta(days=14)).isoformat(),
        "pre_end": (rel - timedelta(days=1)).isoformat(),
        "post_start": (rel + timedelta(days=1)).isoformat(),
        "post_end": (rel + timedelta(days=14)).isoformat(),
    }


def collect_sentiment_for_movie(
    title: str,
    release_date: str,
    enable_reddit: bool = False,
    enable_youtube: bool = True,
    enable_imdb: bool = True,
) -> tuple[list, MovieSentimentCoverage]:
    """Collect from all enabled sources; return (posts, coverage_report).

    Posts are SentimentPost dataclass instances (platform-tagged).

    Note on Reddit: the traditional OAuth API (reddit.com/prefs/apps script
    apps) is no longer available for new apps, so Reddit is disabled by
    default. YouTube comments are the primary sentiment source; they provide
    dated, two-phase audience text with reliable historical coverage for
    films of any age.
    """
    w = window_dates(release_date)
    release_year = release_date[:4]
    all_posts: list = []
    coverage = MovieSentimentCoverage(title=title)

    collectors: list[tuple[str, object]] = []
    if enable_reddit:
        collectors.append(("reddit", "reddit"))
    if enable_youtube:
        collectors.append(("youtube", "youtube"))
    if enable_imdb:
        collectors.append(("imdb", "imdb"))

    for platform, _ in collectors:
        try:
            if platform == "reddit":
                from src.sentiment.collect_reddit import collect_reddit_for_movie

                result: RedditCollectionResult = collect_reddit_for_movie(
                    title, release_date,
                    w["pre_start"], w["pre_end"], w["post_start"], w["post_end"],
                )
                posts, status, note = result.posts, result.status, result.note
            elif platform == "youtube":
                from src.sentiment.collect_youtube import collect_youtube_for_movie

                result = collect_youtube_for_movie(
                    title, release_year,
                    w["pre_start"], w["pre_end"], w["post_start"], w["post_end"],
                )
                posts, status, note = result.posts, result.status, result.note
            else:
                from src.sentiment.collect_imdb import collect_imdb_for_movie

                result = collect_imdb_for_movie(
                    title, release_year,
                    w["pre_start"], w["pre_end"], w["post_start"], w["post_end"],
                )
                posts, status, note = result.posts, result.status, result.note
        except Exception as exc:  # noqa: BLE001 - never let one source kill the run
            logger.error("Collector %s crashed for '%s': %s", platform, title, exc)
            posts, status, note = [], "source_unavailable", f"collector crashed: {exc}"

        coverage.sources[platform] = {
            "status": status,
            "note": note,
            "n_posts": len(posts),
        }
        all_posts.extend(posts)
        logger.info(
            "Sentiment [%s] '%s': %s (%d posts)%s",
            platform, title, status, len(posts), f" - {note}" if note else "",
        )

    return all_posts, coverage
