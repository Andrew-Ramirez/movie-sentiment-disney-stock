"""Stock market data collection via Yahoo Finance (yfinance).

This stage works with NO API key and can be fully populated today. Collects
daily OHLCV + adjusted close for DIS, ^GSPC, and the comparator securities.

Non-trading days are simply absent (no fabricated prices). Splits and dividends
are handled by yfinance's adjusted-price fields.
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone

import pandas as pd
import yfinance as yf

from config.settings import ALL_TICKERS, RAW_DIR, STOCK_START_DATE

logger = logging.getLogger(__name__)


def collect_stock_data(
    tickers: list[str] | None = None,
    start: str = STOCK_START_DATE,
) -> dict[str, pd.DataFrame]:
    """Download daily price history for each ticker.

    Returns a dict mapping ticker -> DataFrame indexed by date with columns:
    open, high, low, close, adj_close, volume. Empty DataFrames are returned
    for tickers that fail, and the failure is logged (never fabricated).
    """
    tickers = tickers or ALL_TICKERS
    out: dict[str, pd.DataFrame] = {}

    for ticker in tickers:
        try:
            data = yf.Ticker(ticker).history(
                start=start,
                interval="1d",
                auto_adjust=False,  # keep raw close AND separate adj close
                actions=True,
            )
        except Exception as exc:  # noqa: BLE001 - yfinance raises broadly
            logger.error("Failed to download %s: %s", ticker, exc)
            out[ticker] = pd.DataFrame()
            continue

        if data is None or data.empty:
            logger.warning("No data returned for %s.", ticker)
            out[ticker] = pd.DataFrame()
            continue

        df = pd.DataFrame(
            {
                "open": data["Open"],
                "high": data["High"],
                "low": data["Low"],
                "close": data["Close"],
                "adj_close": data["Adj Close"]
                if "Adj Close" in data.columns
                else data["Close"],
                "volume": data["Volume"],
            }
        )
        # Normalize the index to naive calendar dates to avoid mixed-timezone
        # issues downstream and to make non-trading days cleanly absent.
        df.index = pd.to_datetime(df.index).tz_localize(None).normalize()
        df.index.name = "trade_date"
        out[ticker] = df
        logger.info("Collected %d rows for %s.", len(df), ticker)

    _dump_raw(out)
    return out


def _dump_raw(frames: dict[str, pd.DataFrame]) -> None:
    for ticker, df in frames.items():
        if df.empty:
            continue
        safe = ticker.replace("^", "")
        path = RAW_DIR / f"stock_{safe}.csv"
        out = df.copy()
        out.index = out.index.strftime("%Y-%m-%d")
        out.to_csv(path)
        logger.info("Wrote %s", path)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    frames = collect_stock_data()
    print({t: len(df) for t, df in frames.items()})
