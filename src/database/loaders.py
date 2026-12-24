"""Load cleaned/collected data into the SQLite database.

Each loader is idempotent: re-running refreshes rows without duplicating
(INSERT OR REPLACE on the natural key).
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone

from sqlalchemy import text
from sqlalchemy.engine import Engine

from config.settings import BENCHMARK_TICKER, DB_PATH
from src.database.db import get_engine, init_db

logger = logging.getLogger(__name__)

RETRIEVED_AT = datetime.now(timezone.utc).isoformat(timespec="seconds")


def load_stock_prices(engine: Engine, frames: dict) -> int:
    """Insert daily OHLCV rows for each ticker into stock_prices."""
    sql = text(
        """
        INSERT OR REPLACE INTO stock_prices
            (ticker, trade_date, open, high, low, close, adj_close, volume,
             source, retrieved_at)
        VALUES
            (:ticker, :trade_date, :open, :high, :low, :close, :adj_close,
             :volume, :source, :retrieved_at)
        """
    )
    total = 0
    for ticker, df in frames.items():
        if df is None or df.empty:
            continue
        rows = []
        for trade_date, rec in df.iterrows():
            rows.append(
                {
                    "ticker": ticker,
                    "trade_date": str(trade_date),
                    "open": _num(rec.get("open")),
                    "high": _num(rec.get("high")),
                    "low": _num(rec.get("low")),
                    "close": _num(rec.get("close")),
                    "adj_close": _num(rec.get("adj_close")),
                    "volume": _int(rec.get("volume")),
                    "source": "yahoo_finance",
                    "retrieved_at": RETRIEVED_AT,
                }
            )
        with engine.begin() as conn:
            conn.execute(sql, rows)
        total += len(rows)
    logger.info("Loaded %d stock price rows.", total)
    return total


def load_daily_returns(engine: Engine, frames: dict) -> int:
    """Compute and store daily + market-adjusted returns for each ticker.

    Returns are derived from adj_close only. The first trading day of each
    series has no prior observation and is stored as NULL (not fabricated).
    Market-adjusted return = ticker return minus the benchmark (^GSPC) return
    on the same date; dates absent from the benchmark are NULL.
    """
    import pandas as pd

    from src.finance.returns import compute_daily_returns

    sql = text(
        """
        INSERT OR REPLACE INTO daily_stock_returns
            (ticker, trade_date, daily_return, market_adjusted_return)
        VALUES
            (:ticker, :trade_date, :daily_return, :market_adjusted_return)
        """
    )

    # Benchmark returns aligned by date (None where the date is absent).
    bench = frames.get(BENCHMARK_TICKER)
    bench_ret: dict[str, float] = {}
    if bench is not None and not bench.empty:
        bench_df = compute_daily_returns(bench)
        bench_ret = {
            str(d.date()): (None if pd.isna(v) else float(v))
            for d, v in bench_df["daily_return"].items()
        }

    total = 0
    for ticker, df in frames.items():
        if df is None or df.empty:
            continue
        ret_df = compute_daily_returns(df)
        rows = []
        for trade_date, rec in ret_df.iterrows():
            ret = rec.get("daily_return")
            ret_val = None if pd.isna(ret) else float(ret)
            bench_val = bench_ret.get(str(trade_date.date()))
            mar = (
                None
                if ret_val is None or bench_val is None
                else ret_val - bench_val
            )
            rows.append(
                {
                    "ticker": ticker,
                    "trade_date": str(trade_date),
                    "daily_return": ret_val,
                    "market_adjusted_return": mar,
                }
            )
        with engine.begin() as conn:
            conn.execute(sql, rows)
        total += len(rows)
    logger.info("Loaded %d daily return rows.", total)
    return total


def load_movies(engine: Engine, records: list) -> int:
    """Insert movie records (skips rows missing required fields)."""
    sql = text(
        """
        INSERT OR REPLACE INTO movies
            (tmdb_id, title, studio, genre, global_release_date,
             "is_re_release", source_url, retrieved_at)
        VALUES
            (:tmdb_id, :title, :studio, :genre, :global_release_date,
             :is_re_release, :source_url, :retrieved_at)
        """
    )
    rows = []
    for r in records:
        rows.append(
            {
                "tmdb_id": r.tmdb_id,
                "title": r.title,
                "studio": r.studio,
                "genre": r.genre,
                "global_release_date": r.global_release_date,
                "is_re_release": 1 if r.is_re_release else 0,
                "source_url": r.source_url,
                "retrieved_at": r.retrieved_at,
            }
        )
    if rows:
        with engine.begin() as conn:
            conn.execute(sql, rows)
    logger.info("Loaded %d movie rows.", len(rows))
    return len(rows)


def _num(v):
    try:
        return None if v is None else float(v)
    except (TypeError, ValueError):
        return None


def _int(v):
    try:
        return None if v is None else int(v)
    except (TypeError, ValueError):
        return None


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    from src.data_collection.collect_stocks import collect_stock_data

    engine = init_db(get_engine(DB_PATH))
    frames = collect_stock_data()
    load_stock_prices(engine, frames)
    load_daily_returns(engine, frames)
    with engine.connect() as conn:
        n = conn.execute(text("SELECT COUNT(*) FROM stock_prices")).scalar()
        r = conn.execute(text("SELECT COUNT(*) FROM daily_stock_returns")).scalar()
    print("stock_prices rows:", n, "| daily_stock_returns rows:", r)
