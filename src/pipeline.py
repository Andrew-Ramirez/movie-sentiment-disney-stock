"""Main analysis pipeline runner.

Stage order (each stage is independently runnable via its own module):
  1. Movies        -> src.data_collection.collect_movies   (needs TMDB key)
  2. Stocks        -> src.data_collection.collect_stocks   (keyless, works now)
  3. Sentiment     -> src.sentiment.collect_all + classifier (needs keys; IMDb
                     attempted keyless but may be blocked)
  4. Event studies -> src.analysis.event_study             (runs on stock data)
  5. Statistics    -> src.analysis.statistics              (runs when sentiment exists)

Run the full pipeline:   python -m src.pipeline
Run only stock stages:   python -m src.pipeline --stocks-only

Design rule: stages whose inputs are missing are SKIPPED with a logged
reason; nothing is fabricated.
"""
from __future__ import annotations

import argparse
import logging
from datetime import datetime, timezone

from sqlalchemy import text

from config.settings import (
    BENCHMARK_TICKER,
    DB_PATH,
    PRE_RELEASE_WINDOW_DAYS,
    POST_RELEASE_WINDOW_DAYS,
    SUBJECT_TICKER,
)
from src.analysis.event_study import run_event_study
from src.database.db import get_engine, init_db, run_query
from src.database import loaders, loaders_sentiment
from src.finance.returns import compute_daily_returns

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
logger = logging.getLogger("pipeline")


def get_movie_rows(engine) -> list[dict]:
    return run_query(
        engine,
        "SELECT movie_id, title, global_release_date FROM movies "
        "ORDER BY global_release_date DESC",
    )


def get_price_frame(engine, ticker: str):
    import pandas as pd

    rows = run_query(
        engine,
        "SELECT trade_date, adj_close FROM stock_prices "
        "WHERE ticker = :t ORDER BY trade_date",
        {"t": ticker},
    )
    if not rows:
        return None
    df = pd.DataFrame(rows)
    df["trade_date"] = pd.to_datetime(df["trade_date"])
    return df.set_index("trade_date")


def stage_sentiment(engine) -> None:
    """Collect + classify sentiment for every movie; store records/aggregates."""
    from src.sentiment.classifier import SentimentClassifier
    from src.sentiment.collect_all import collect_sentiment_for_movie, window_dates
    from src.sentiment.aggregate import aggregate

    movies = get_movie_rows(engine)
    if not movies:
        logger.warning("No movies in DB: sentiment stage skipped (run movie "
                       "collection with a TMDB key first).")
        return

    clf = SentimentClassifier()
    if not clf.load():
        logger.error("Sentiment model unavailable: records will be stored as "
                     "unclassified rather than guessed.")

    for m in movies:
        movie_id, title, rel = m["movie_id"], m["title"], m["global_release_date"]
        posts, coverage = collect_sentiment_for_movie(title, rel)

        # Classify collected posts.
        classifications = clf.classify_batch([p.text for p in posts]) if posts else []
        if posts:
            loaders_sentiment.load_sentiment_records(engine, movie_id, posts, classifications)

        # Record documented gaps for sources that produced nothing.
        for platform, info in coverage.sources.items():
            if info["status"] != "collected":
                loaders_sentiment.record_source_gap(
                    engine, movie_id, platform, "pre_release",
                    info["status"], info["note"],
                )

        # Aggregate daily sentiment.
        rec_dicts = []
        for p, c in zip(posts, classifications):
            rec_dicts.append(
                {
                    "title": title,
                    "phase": p.phase,
                    "published_date": (p.published_at or "")[:10],
                    "sentiment_label": c.label,
                    "sentiment_score": c.score if c.is_classified else None,
                }
            )
        if rec_dicts:
            summary = aggregate(rec_dicts)
            daily_rows = [
                {
                    "date": d.date,
                    "phase": d.phase,
                    "n_records": d.n_records,
                    "avg_sentiment_score": d.avg_sentiment_score,
                    "pct_positive": d.pct_positive,
                    "pct_neutral": d.pct_neutral,
                    "pct_negative": d.pct_negative,
                }
                for d in summary.daily
            ]
            loaders_sentiment.load_daily_sentiment(engine, movie_id, daily_rows)

        logger.info(
            "Sentiment done for '%s': %d posts, coverage=%s",
            title, len(posts),
            {k: v["status"] for k, v in coverage.sources.items()},
        )


def stage_event_studies(engine) -> None:
    """Run event studies for all movies using collected stock data."""
    dis = get_price_frame(engine, SUBJECT_TICKER)
    bench = get_price_frame(engine, BENCHMARK_TICKER)
    if dis is None or bench is None:
        logger.warning("Missing stock data for %s/%s: event studies skipped.",
                       SUBJECT_TICKER, BENCHMARK_TICKER)
        return

    movies = get_movie_rows(engine)
    if not movies:
        logger.warning("No movies in DB: event studies skipped.")
        return

    for m in movies:
        movie_id, title, rel = m["movie_id"], m["title"], m["global_release_date"]
        result = run_event_study(title, rel, dis, bench)

        # Persist resolved windows.
        pre = result.windows.get("pre_14d")
        post = result.windows.get("post_14d")
        loaders_sentiment.load_event_window(
            engine, movie_id, rel,
            pre_start=pre.trading_days[0] if pre and pre.trading_days else None,
            pre_end=pre.trading_days[-1] if pre and pre.trading_days else None,
            post_start=post.trading_days[0] if post and post.trading_days else None,
            post_end=post.trading_days[-1] if post and post.trading_days else None,
            est_start=getattr(result, "estimation_start", None),
            est_end=getattr(result, "estimation_end", None),
        )
        logger.info("Event study stored for '%s' (%s): %s",
                    title, rel, result.notes or f"beta={result.beta}")


def stage_statistics(engine) -> None:
    """Correlate movie-level sentiment with CARs; test significance.

    Runs only for movies that actually have classified sentiment. Movies
    without sentiment are excluded (never imputed).
    """
    from src.analysis.statistics import (
        TestResult,
        correlation_test,
        holm_bonferroni,
        one_sample_t_test,
        bootstrap_mean_ci,
    )
    from src.analysis.event_study import compute_car

    dis = get_price_frame(engine, SUBJECT_TICKER)
    bench = get_price_frame(engine, BENCHMARK_TICKER)
    if dis is None or bench is None:
        return

    movie_rows = get_movie_rows(engine)
    # Each movie contributes at most one pre pair and one post pair, kept in
    # separate lists so H1 and H2 are tested on the correct samples.
    pre_pairs: list[tuple[str, float, float]] = []    # (title, sentiment, CAR)
    post_pairs: list[tuple[str, float, float]] = []
    car_pre_all, car_post_all = [], []

    for m in movie_rows:
        movie_id, title, rel = m["movie_id"], m["title"], m["global_release_date"]
        # Movie-level mean sentiment per phase (only classified records).
        agg = run_query(
            engine,
            "SELECT phase, AVG(sentiment_score) AS avg_score "
            "FROM sentiment_records "
            "WHERE movie_id = :mid AND sentiment_label IN "
            " ('positive','neutral','negative') GROUP BY phase",
            {"mid": movie_id},
        )
        pre_s = next((r["avg_score"] for r in agg if r["phase"] == "pre_release"), None)
        post_s = next((r["avg_score"] for r in agg if r["phase"] == "post_release"), None)

        study = run_event_study(title, rel, dis, bench)
        car_pre = compute_car(study.abnormal_returns.get("pre_14d", []))
        car_post = compute_car(study.abnormal_returns.get("post_14d", []))

        if pre_s is not None and car_pre is not None:
            pre_pairs.append((title, pre_s, car_pre))
            car_pre_all.append(car_pre)
        if post_s is not None and car_post is not None:
            post_pairs.append((title, post_s, car_post))
            car_post_all.append(car_post)

    results: list[TestResult] = []

    # H1: pre-release sentiment vs pre-window CAR.
    if len(pre_pairs) >= 3:
        results.append(correlation_test(
            [p[1] for p in pre_pairs], [p[2] for p in pre_pairs],
            "h1_pre_sentiment_vs_car", "pre-release sentiment vs pre-window CAR",
        ))
    if car_pre_all:
        results.append(one_sample_t_test(
            car_pre_all, "pre_window_car_vs_zero", "mean CAR, pre-release window",
        ))
        boot = bootstrap_mean_ci(car_pre_all)
        if boot:
            results.append(TestResult(
                "pre_window_car_bootstrap", "mean", "bootstrapped 95% CI of mean CAR (pre)",
                boot[0], None, None, None, boot[1], boot[2], len(car_pre_all), None,
                notes="Bootstrap CI resampling movies.",
            ))

    # H2: post-release sentiment vs post-window CAR.
    if len(post_pairs) >= 3:
        results.append(correlation_test(
            [p[1] for p in post_pairs], [p[2] for p in post_pairs],
            "h2_post_sentiment_vs_car", "post-release sentiment vs post-window CAR",
        ))
    if car_post_all:
        results.append(one_sample_t_test(
            car_post_all, "post_window_car_vs_zero", "mean CAR, post-release window",
        ))
        boot = bootstrap_mean_ci(car_post_all)
        if boot:
            results.append(TestResult(
                "post_window_car_bootstrap", "mean", "bootstrapped 95% CI of mean CAR (post)",
                boot[0], None, None, None, boot[1], boot[2], len(car_post_all), None,
                notes="Bootstrap CI resampling movies.",
            ))

    # Multiple-hypothesis correction (Holm-Bonferroni) across the tests run
    # here, so a single nominal p<0.05 is not over-interpreted.
    testable = [r for r in results if r.p_value is not None]
    if len(testable) > 1:
        adjusted = holm_bonferroni([r.p_value for r in testable])
        for r, adj_p in zip(testable, adjusted):
            r.notes = (r.notes + " | " if r.notes else "") + (
                f"Holm-Bonferroni adjusted p={adj_p:.4f}; "
                f"significant after correction: {adj_p < r.alpha}."
            )

    if results:
        loaders_sentiment.load_statistical_results(
            engine, [r.to_row() for r in results]
        )
        for r in results:
            logger.info(
                "TEST %s: estimate=%s p=%s n=%d significant=%s",
                r.analysis_name, r.estimate, r.p_value, r.n_obs, r.is_significant,
            )
    else:
        logger.warning(
            "No statistical tests ran: insufficient movies with BOTH classified "
            "sentiment and event windows. This is expected until sentiment "
            "sources are available."
        )


def main() -> None:
    parser = argparse.ArgumentParser(description="Movie sentiment / stock pipeline")
    parser.add_argument("--stocks-only", action="store_true",
                        help="Run only stock collection + DB load")
    args = parser.parse_args()

    engine = init_db(get_engine(DB_PATH))

    if args.stocks_only:
        from src.data_collection.collect_stocks import collect_stock_data

        frames = collect_stock_data()
        loaders.load_stock_prices(engine, frames)
        loaders.load_daily_returns(engine, frames)
        logger.info("Stock stage complete.")
        return

    # Full pipeline (stages skip themselves when inputs are missing).
    from src.data_collection.collect_movies import collect_movies
    from src.data_collection.collect_stocks import collect_stock_data

    movie_records = collect_movies()
    if movie_records:
        loaders.load_movies(engine, movie_records)

    frames = collect_stock_data()
    loaders.load_stock_prices(engine, frames)
    loaders.load_daily_returns(engine, frames)

    stage_sentiment(engine)
    stage_event_studies(engine)
    stage_statistics(engine)

    logger.info("Pipeline complete.")


if __name__ == "__main__":
    main()
