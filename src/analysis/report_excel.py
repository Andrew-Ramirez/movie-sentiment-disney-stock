"""Excel reporting workbook generator.

Builds `reports/movie_sentiment_report.xlsx` from the database:
  - Sheet 'Movie Overview': movies, studios, release dates, sentiment coverage
  - Sheet 'Sentiment Coverage': per-movie per-source status (gaps explicit)
  - Sheet 'Daily Sentiment': daily_movie_sentiment rows
  - Sheet 'Stock Performance': DIS vs benchmark daily returns
  - Sheet 'Event Windows': resolved windows per movie
  - Sheet 'Statistical Results': all stored tests with significance flags

Sheets are populated ONLY from real database contents. Empty tables produce
an explanatory placeholder row rather than invented values. This workbook is
the Excel alternative to the Power BI dashboard.
"""
from __future__ import annotations

import logging

import pandas as pd
from sqlalchemy import text
from sqlalchemy.engine import Engine

from config.settings import DB_PATH, PROCESSED_DIR
from src.database.db import get_engine

logger = logging.getLogger(__name__)

OUTPUT_PATH = PROCESSED_DIR / "movie_sentiment_report.xlsx"


def _placeholder(sheet: str, reason: str) -> pd.DataFrame:
    return pd.DataFrame({
        "note": [f"{sheet}: {reason}"],
    })


def build_workbook(engine: Engine | None = None) -> str:
    engine = engine or get_engine(DB_PATH)

    def q(sql: str, **params) -> pd.DataFrame:
        with engine.connect() as conn:
            return pd.read_sql(text(sql), conn, params=params)

    movies = q(
        "SELECT title, studio, genre, global_release_date, is_re_release "
        "FROM movies ORDER BY global_release_date DESC"
    )
    if movies.empty:
        logger.warning("No movies: movie overview sheet will be a placeholder.")

    coverage = q(
        "SELECT m.title, s.platform, s.collection_status, COUNT(*) AS n "
        "FROM sentiment_records s JOIN movies m ON m.movie_id = s.movie_id "
        "GROUP BY m.title, s.platform, s.collection_status "
        "ORDER BY m.title, s.platform"
    )
    daily = q(
        "SELECT m.title, s.date, s.phase, s.n_records, s.avg_sentiment_score, "
        "s.pct_positive, s.pct_neutral, s.pct_negative "
        "FROM daily_movie_sentiment s JOIN movies m ON m.movie_id = s.movie_id "
        "ORDER BY m.title, s.date"
    )
    returns = q(
        "SELECT ticker, trade_date, daily_return, market_adjusted_return "
        "FROM daily_stock_returns ORDER BY ticker, trade_date"
    )
    windows = q(
        "SELECT m.title, w.event_date, w.pre_start_date, w.pre_end_date, "
        "w.post_start_date, w.post_end_date, w.estimation_start, w.estimation_end "
        "FROM movie_event_windows w JOIN movies m ON m.movie_id = w.movie_id "
        "ORDER BY w.event_date"
    )
    stats = q(
        "SELECT analysis_name, metric, parameter, estimate, std_error, "
        "t_statistic, p_value, ci_lower, ci_upper, n_obs, effect_size, "
        "is_significant, notes FROM statistical_results "
        "ORDER BY analysis_name"
    )

    with pd.ExcelWriter(OUTPUT_PATH, engine="openpyxl") as writer:
        (movies if not movies.empty
         else _placeholder("Movie Overview", "no movies collected yet "
                           "(requires TMDB API key)")) \
            .to_excel(writer, sheet_name="Movie Overview", index=False)

        (coverage if not coverage.empty
         else _placeholder("Sentiment Coverage", "no sentiment collected yet")) \
            .to_excel(writer, sheet_name="Sentiment Coverage", index=False)

        (daily if not daily.empty
         else _placeholder("Daily Sentiment", "no daily sentiment yet")) \
            .to_excel(writer, sheet_name="Daily Sentiment", index=False)

        (returns if not returns.empty
         else _placeholder("Stock Returns", "no returns computed yet")) \
            .to_excel(writer, sheet_name="Stock Returns", index=False)

        (windows if not windows.empty
         else _placeholder("Event Windows", "no event windows resolved yet")) \
            .to_excel(writer, sheet_name="Event Windows", index=False)

        (stats if not stats.empty
         else _placeholder("Statistical Results", "no tests run yet "
                           "(requires sentiment data)")) \
            .to_excel(writer, sheet_name="Statistical Results", index=False)

    logger.info("Wrote workbook: %s", OUTPUT_PATH)
    return str(OUTPUT_PATH)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    print(build_workbook())
