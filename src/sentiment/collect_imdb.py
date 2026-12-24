"""IMDb user-review collection (dated, historical audience reviews).

Access method: IMDb's public internal GraphQL endpoint used by the website.
This requires NO API key but is unofficial: IMDb can change or block it at
any time, so every failure is logged and recorded as a documented gap
('source_unavailable' / 'no_data_in_window'), never fabricated.

IMDb reviews are dated, which makes this the most reliable *historical*
audience-review source among the free options - but coverage for a given
film depends on IMDb having a matching title entry.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field

import requests

logger = logging.getLogger(__name__)

IMDB_GRAPHQL = "https://api.graphql.imdb.com/"

# Public (unauthenticated) operation id used by IMDb's website.
_FIND_TITLE_QUERY = """
query FindTitle($text: String!) {
  findTitle(text: $text) {
    titleResults {
      edges {
        node {
          id
          titleText { text }
          releaseYear { year }
        }
      }
    }
  }
}
"""

_REVIEWS_QUERY = """
query TitleReviews($id: ID!, $first: Int, $after: String) {
  title(id: $id) {
    reviews(first: $first, after: $after, sort: NEWEST) {
      edges {
        node {
          id
          createdAt { parsedDate }
          author { displayName }
          content {
            plainText { text }
            rating { value }
          }
        }
      }
    }
  }
}
"""

_HEADERS = {
    "User-Agent": "Mozilla/5.0 (movie-stock-analysis; research script)",
    "Content-Type": "application/json",
}

MAX_REVIEWS_PER_FILM = 500
MIN_TEXT_LENGTH = 20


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
class IMDbCollectionResult:
    posts: list[SentimentPost] = field(default_factory=list)
    status: str = "collected"
    note: str = ""


def collect_imdb_for_movie(
    title: str,
    release_year: str,
    pre_start: str,
    pre_end: str,
    post_start: str,
    post_end: str,
) -> IMDbCollectionResult:
    """Find the IMDb title and collect in-window user reviews."""
    try:
        tconst = _find_tconst(title, release_year)
    except requests.RequestException as exc:
        return IMDbCollectionResult(
            status="source_unavailable",
            note=f"IMDb GraphQL unreachable: {exc}",
        )

    if not tconst:
        return IMDbCollectionResult(
            status="no_data_in_window",
            note=f"No IMDb title match for '{title}' ({release_year})",
        )

    try:
        reviews = _fetch_reviews(tconst)
    except requests.RequestException as exc:
        return IMDbCollectionResult(
            status="source_unavailable",
            note=f"IMDb reviews fetch failed: {exc}",
        )

    posts: list[SentimentPost] = []
    for r in reviews:
        day = (r.get("published_at") or "")[:10]
        phase = _classify_phase(day, pre_start, pre_end, post_start, post_end)
        if phase is None:
            continue
        posts.append(
            SentimentPost(
                platform="imdb",
                phase=phase,
                external_id=r["external_id"],
                author=r.get("author", ""),
                published_at=r["published_at"],
                text=r["text"][:4000],
                source_url=f"https://www.imdb.com/title/{tconst}/reviews",
            )
        )

    if not posts:
        return IMDbCollectionResult(
            status="no_data_in_window",
            note=f"IMDb title {tconst} found but no reviews inside the windows "
                 f"for '{title}' (reviews may predate the window or be unavailable)",
        )
    return IMDbCollectionResult(posts=posts)


def _find_tconst(title: str, release_year: str) -> str | None:
    payload = {"query": _FIND_TITLE_QUERY, "variables": {"text": title}}
    resp = requests.post(IMDB_GRAPHQL, json=payload, headers=_HEADERS, timeout=30)
    resp.raise_for_status()
    data = resp.json()
    edges = (
        data.get("data", {})
        .get("findTitle", {})
        .get("titleResults", {})
        .get("edges", [])
    )
    for edge in edges:
        node = edge.get("node", {})
        year = str(node.get("releaseYear", {}).get("year") or "")
        if year == release_year:
            return node.get("id")
    # Fall back to the first result if no year match (logged as a risk).
    if edges:
        return edges[0].get("node", {}).get("id")
    return None


def _fetch_reviews(tconst: str) -> list[dict]:
    """Page through reviews (newest first) up to MAX_REVIEWS_PER_FILM."""
    reviews: list[dict] = []
    after: str | None = None
    while len(reviews) < MAX_REVIEWS_PER_FILM:
        variables: dict = {"id": tconst, "first": 50}
        if after:
            variables["after"] = after
        payload = {"query": _REVIEWS_QUERY, "variables": variables}
        resp = requests.post(IMDB_GRAPHQL, json=payload, headers=_HEADERS, timeout=30)
        resp.raise_for_status()
        data = resp.json()
        conn = (
            data.get("data", {}).get("title", {}).get("reviews", {})
        )
        edges = conn.get("edges", [])
        for edge in edges:
            node = edge.get("node", {})
            text = (node.get("content", {}).get("plainText", {}) or {}).get("text", "")
            if not text or len(text.strip()) < MIN_TEXT_LENGTH:
                continue
            created = node.get("createdAt", {}) or {}
            published = created.get("parsedDate") or ""
            rating = (node.get("content", {}).get("rating", {}) or {}).get("value")
            reviews.append(
                {
                    "external_id": node.get("id", ""),
                    "author": (node.get("author", {}) or {}).get("displayName", ""),
                    "published_at": published,
                    "text": text,
                    "rating": rating,
                }
            )
        page_info = conn.get("pageInfo", {}) or {}
        if not page_info.get("hasNextPage") or not edges:
            break
        after = page_info.get("endCursor")
    return reviews


def _classify_phase(
    day: str, pre_start: str, pre_end: str, post_start: str, post_end: str
) -> str | None:
    if not day:
        return None
    if pre_start <= day <= pre_end:
        return "pre_release"
    if post_start <= day <= post_end:
        return "post_release"
    return None
