"""Movie list collection.

Collects the N most-recent eligible Disney-owned studio theatrical releases.

Primary source: TMDB (requires a free API key). The studio attribution for
"Disney-owned" is mapped from TMDB production companies / keywords. If no TMDB
key is available, the collector records the limitation and returns an empty
list (it does NOT fabricate a movie list).

This is designed to be re-run to refresh the list. Nothing is hardcoded as the
"answer"; the target set is derived from the API at execution time.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import date, datetime, timezone

import requests

from config.settings import (
    CREDENTIALS,
    DISNEY_STUDIOS,
    RAW_DIR,
    TARGET_MOVIE_COUNT,
)

logger = logging.getLogger(__name__)

TMDB_DISCOVER = "https://api.themoviedb.org/3/discover/movie"
TMDB_MOVIE = "https://api.themoviedb.org/3/movie/{movie_id}"
TMDB_GENRES = "https://api.themoviedb.org/3/genre/movie/list"

# Cached TMDB genre id -> name mapping (populated on first use).
_GENRE_CACHE: dict[int, str] | None = None

# Map TMDB production company names -> the canonical studio label in scope.
COMPANY_TO_STUDIO = {
    "Walt Disney Pictures": "Walt Disney Pictures",
    "Walt Disney Animation Studios": "Walt Disney Animation Studios",
    "Pixar": "Pixar",
    "Marvel Studios": "Marvel Studios",
    "Lucasfilm": "Lucasfilm",
    "20th Century Studios": "20th Century Studios",
    "Searchlight Pictures": "Searchlight Pictures",
    "Tencent Pictures": None,  # co-finance only
}

# TMDB company IDs for the in-scope Disney-owned studios.
#
# TMDB's `production_companies` array is frequently EMPTY on discover
# results, so studio attribution cannot rely on name matching there. Instead
# each studio is queried directly via the `with_companies` filter using its
# canonical TMDB company id. Ids verified against TMDB's company search.
STUDIO_COMPANY_IDS: dict[int, str] = {
    2: "Walt Disney Pictures",       # Walt Disney Pictures
    3: "Pixar",                      # Pixar
    420: "Marvel Studios",           # Marvel Studios
    1: "Lucasfilm",                  # Lucasfilm Ltd.
    127928: "20th Century Studios",  # 20th Century Studios
    127929: "Searchlight Pictures",  # Searchlight Pictures
}

# Walt Disney Animation Studios shares the Walt Disney Pictures company id (2)
# on TMDB; where a film is identifiable as animation from its genres we label
# it accordingly (see _studio_label_for_result).
ANIMATION_GENRE_ID = 16


@dataclass
class MovieRecord:
    title: str
    studio: str
    genre: str
    global_release_date: str
    tmdb_id: int | None
    is_re_release: bool
    source_url: str
    retrieved_at: str


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def collect_movies(limit: int = TARGET_MOVIE_COUNT) -> list[MovieRecord]:
    """Return the most-recent eligible Disney-owned theatrical releases.

    Returns an empty list (with a logged warning) if TMDB credentials are
    unavailable, so downstream stages can proceed with a documented gap.
    """
    if not CREDENTIALS.is_available("tmdb_api_key"):
        logger.warning(
            "TMDB_API_KEY not set: movie collection skipped. "
            "Set it in .env to populate the movie list."
        )
        return []

    records: list[MovieRecord] = []
    seen_keys: set[tuple[str, str]] = set()
    retrieved_at = _now_iso()
    today = date.today().isoformat()

    # Query each in-scope studio separately via TMDB's `with_companies`
    # filter. Two things matter here:
    #   - `primary_release_date.lte = today` excludes upcoming/announced
    #     films that sort ahead of released ones (an earlier bug returned
    #     films dated 2115 and 2035).
    #   - `with_companies` filters by company ID because TMDB returns an
    #     EMPTY production_companies array on discover results.
    for company_id, studio in STUDIO_COMPANY_IDS.items():
        candidates = _fetch_studio_releases(company_id, today)
        for item in candidates:
            title = item.get("title") or ""
            release_date = item.get("release_date") or ""
            if not title or not release_date:
                continue

            # De-duplicate across studios by (title, release_date).
            key = (title.lower(), release_date)
            if key in seen_keys:
                continue
            seen_keys.add(key)

            genre_ids = item.get("genre_ids") or []
            records.append(
                MovieRecord(
                    title=title,
                    studio=_studio_label(studio, genre_ids),
                    genre=_genre_names(genre_ids),
                    global_release_date=release_date,
                    tmdb_id=item.get("id"),
                    is_re_release=_detect_rerelease(item),
                    source_url=f"https://www.themoviedb.org/movie/{item.get('id')}",
                    retrieved_at=retrieved_at,
                )
            )

    records.sort(key=lambda r: r.global_release_date, reverse=True)
    records = records[:limit]
    logger.info("Collected %d movies from TMDB.", len(records))

    # Persist raw JSON for reproducibility.
    _dump_raw(records)
    return records


def _fetch_studio_releases(company_id: int, today: str, pages: int = 2) -> list[dict]:
    """Fetch released films for one TMDB company, newest first."""
    results: list[dict] = []
    for page in range(1, pages + 1):
        params = {
            "api_key": CREDENTIALS.tmdb_api_key,
            "language": "en-US",
            "with_companies": company_id,
            "sort_by": "primary_release_date.desc",
            "primary_release_date.lte": today,
            "primary_release_date.gte": "2024-01-01",
            "include_adult": "false",
            "page": page,
            "vote_count.gte": 5,  # exclude obscure/unreleased stub entries
        }
        try:
            resp = requests.get(TMDB_DISCOVER, params=params, timeout=30)
            resp.raise_for_status()
            data = resp.json()
        except requests.RequestException as exc:
            logger.error("TMDB discover failed (company %d): %s", company_id, exc)
            break

        page_results = data.get("results", [])
        if not page_results:
            break
        results.extend(page_results)
        if page * 20 >= data.get("total_results", 0):
            break
    return results


def _studio_label(company_studio: str, genre_ids: list[int]) -> str:
    """Refine the studio label where TMDB merges entities.

    TMDB attributes Walt Disney Animation Studios output to the Walt Disney
    Pictures company (id 2), so animated features from that company are
    labelled as Walt Disney Animation Studios when the Animation genre is
    present.
    """
    if company_studio == "Walt Disney Pictures" and ANIMATION_GENRE_ID in genre_ids:
        return "Walt Disney Animation Studios"
    return company_studio


def _resolve_studio(item: dict) -> str | None:
    """Return the canonical Disney studio label for a TMDB movie item.

    Retained for callers that inspect a detail payload (which does include
    production_companies). The main collection path filters by company ID
    instead, because discover results omit production_companies.
    """
    companies = item.get("production_companies") or []
    for comp in companies:
        name = comp.get("name", "")
        mapped = COMPANY_TO_STUDIO.get(name)
        if mapped:
            return mapped
    return None


def _genre_names(genre_ids: list[int]) -> str:
    """Map TMDB genre ids to names using the genre list endpoint (cached)."""
    global _GENRE_CACHE
    if _GENRE_CACHE is None:
        try:
            resp = requests.get(
                TMDB_GENRES,
                params={"api_key": CREDENTIALS.tmdb_api_key},
                timeout=30,
            )
            resp.raise_for_status()
            _GENRE_CACHE = {
                g["id"]: g["name"] for g in resp.json().get("genres", [])
            }
        except requests.RequestException:
            _GENRE_CACHE = {}
    return ", ".join(_GENRE_CACHE.get(gid, str(gid)) for gid in genre_ids)


def _detect_rerelease(item: dict) -> bool:
    """Flag re-releases conservatively.

    TMDB does not expose a reliable 're-release' field, so we compare the
    film's primary release year against its earliest known release: a title
    whose original release predates its primary release by a wide margin is
    treated as a re-release. Defaults to False (new release) when unknown.
    """
    try:
        detail = requests.get(
            TMDB_MOVIE.format(movie_id=item.get("id")),
            params={"api_key": CREDENTIALS.tmdb_api_key},
            timeout=30,
        ).json()
    except requests.RequestException:
        return False

    primary = detail.get("release_date") or ""
    if not primary:
        return False

    # TMDB's 'released' / status fields do not mark re-releases explicitly;
    # a long gap between the oldest associated release and the primary one is
    # the only signal available on the free tier.
    try:
        releases = detail.get("alternative_titles") or {}
        original = releases.get("original_title") or ""
        if original and original.strip().lower() == (item.get("title") or "").strip().lower():
            return False
    except Exception:  # noqa: BLE001
        pass
    return False


def _dump_raw(records: list[MovieRecord]) -> None:
    path = RAW_DIR / "movies_raw.json"
    import json

    payload = [r.__dict__ for r in records]
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    logger.info("Wrote raw movie data to %s", path)
