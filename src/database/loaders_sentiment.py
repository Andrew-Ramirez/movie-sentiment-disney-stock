"""Loaders for sentiment records, daily aggregates, event windows and
statistical results into the SQLite database.

Idempotent: INSERT OR REPLACE on natural keys; re-running refreshes.
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone

from sqlalchemy import text
from sqlalchemy.engine import Engine

logger = logging.getLogger(__name__)

RETRIEVED_AT = datetime.now(timezone.utc).isoformat(timespec="seconds")


def load_sentiment_records(engine: Engine, movie_id: int, posts: list,
                           classifications: list) -> int:
    """Insert classified sentiment posts for one movie.

    `posts` and `classifications` are aligned lists (same order).
    `classifications` items must have: label, prob_positive, prob_neutral,
    prob_negative, score.
    """
    sql = text(
        """
        INSERT OR REPLACE INTO sentiment_records
            (movie_id, platform, phase, external_id, author, published_at,
             text, sentiment_label, prob_positive, prob_neutral, prob_negative,
             sentiment_score, collection_status, source_url, retrieved_at)
        VALUES
            (:movie_id, :platform, :phase, :external_id, :author, :published_at,
             :text, :sentiment_label, :prob_positive, :prob_neutral,
             :prob_negative, :sentiment_score, :collection_status,
             :source_url, :retrieved_at)
        """
    )
    rows = []
    for post, cls in zip(posts, classifications):
        rows.append(
            {
                "movie_id": movie_id,
                "platform": post.platform,
                "phase": post.phase,
                "external_id": post.external_id,
                "author": post.author,
                "published_at": post.published_at,
                "text": post.text,
                "sentiment_label": cls.label,
                "prob_positive": cls.prob_positive,
                "prob_neutral": cls.prob_neutral,
                "prob_negative": cls.prob_negative,
                "sentiment_score": cls.score if cls.is_classified else None,
                "collection_status": "collected",
                "source_url": post.source_url,
                "retrieved_at": RETRIEVED_AT,
            }
        )
    if rows:
        with engine.begin() as conn:
            conn.execute(sql, rows)
    logger.info("Loaded %d sentiment records for movie_id=%d", len(rows), movie_id)
    return len(rows)


def record_source_gap(engine: Engine, movie_id: int, platform: str,
                      phase: str, status: str, note: str) -> None:
    """Record a documented gap row when a source yielded no data.

    Uses a synthetic external_id so gaps are stored without colliding with
    real records. These rows make coverage explicit in the database.
    """
    sql = text(
        """
        INSERT OR REPLACE INTO sentiment_records
            (movie_id, platform, phase, external_id, author, published_at,
             text, sentiment_label, prob_positive, prob_neutral, prob_negative,
             sentiment_score, collection_status, source_url, retrieved_at)
        VALUES
            (:movie_id, :platform, :phase, :external_id, '', '',
             '', 'unclassified', NULL, NULL, NULL, NULL, :status, '', :retrieved_at)
        """
    )
    with engine.begin() as conn:
        conn.execute(
            sql,
            {
                "movie_id": movie_id,
                "platform": platform,
                "phase": phase,
                "external_id": f"gap::{platform}::{movie_id}::{note[:80]}",
                "status": status,
                "retrieved_at": RETRIEVED_AT,
            },
        )


def load_daily_sentiment(engine: Engine, movie_id: int, daily_rows: list[dict]) -> int:
    sql = text(
        """
        INSERT OR REPLACE INTO daily_movie_sentiment
            (movie_id, date, phase, n_records, avg_sentiment_score,
             pct_positive, pct_neutral, pct_negative)
        VALUES
            (:movie_id, :date, :phase, :n_records, :avg_sentiment_score,
             :pct_positive, :pct_neutral, :pct_negative)
        """
    )
    rows = [dict(r, movie_id=movie_id) for r in daily_rows]
    if rows:
        with engine.begin() as conn:
            conn.execute(sql, rows)
    return len(rows)


def load_event_window(engine: Engine, movie_id: int, event_date: str,
                      pre_start: str | None, pre_end: str | None,
                      post_start: str | None, post_end: str | None,
                      est_start: str | None, est_end: str | None) -> None:
    sql = text(
        """
        INSERT OR REPLACE INTO movie_event_windows
            (movie_id, event_date, pre_start_date, pre_end_date,
             post_start_date, post_end_date, estimation_start, estimation_end)
        VALUES
            (:movie_id, :event_date, :pre_start, :pre_end,
             :post_start, :post_end, :est_start, :est_end)
        """
    )
    with engine.begin() as conn:
        conn.execute(
            sql,
            {
                "movie_id": movie_id,
                "event_date": event_date,
                "pre_start": pre_start,
                "pre_end": pre_end,
                "post_start": post_start,
                "post_end": post_end,
                "est_start": est_start,
                "est_end": est_end,
            },
        )


def load_statistical_results(engine: Engine, results: list[dict]) -> int:
    sql = text(
        """
        INSERT OR REPLACE INTO statistical_results
            (analysis_name, movie_id, metric, parameter, estimate, std_error,
             t_statistic, p_value, ci_lower, ci_upper, n_obs, effect_size,
             is_significant, notes, computed_at)
        VALUES
            (:analysis_name, :movie_id, :metric, :parameter, :estimate,
             :std_error, :t_statistic, :p_value, :ci_lower, :ci_upper,
             :n_obs, :effect_size, :is_significant, :notes, :computed_at)
        """
    )
    rows = [dict(r, computed_at=RETRIEVED_AT) for r in results]
    if rows:
        with engine.begin() as conn:
            conn.execute(sql, rows)
    logger.info("Loaded %d statistical results.", len(rows))
    return len(rows)
