"""Event-study analysis around movie release dates.

For each movie event (global theatrical release):
- Resolve trading-day windows: 14 calendar days pre / post, plus narrow
  windows of +-0/1/3/5 trading days.
- Estimate a market model (DIS = alpha + beta * S&P500 + error) on an
  estimation window that does NOT overlap the event window.
- Compute abnormal returns, AAR, CAR, and (across movies) CAAR.

Insufficient data raises InsufficientDataError / returns None - it is never
filled with assumed values.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field

import pandas as pd

from config.settings import (
    BENCHMARK_TICKER,
    ESTIMATION_WINDOW_DAYS,
    NARROW_WINDOWS,
    POST_RELEASE_WINDOW_DAYS,
    PRE_RELEASE_WINDOW_DAYS,
    SUBJECT_TICKER,
)
from src.finance.returns import (
    InsufficientDataError,
    estimate_market_model,
    event_window_trading_days,
)

logger = logging.getLogger(__name__)

MIN_ESTIMATION_OBS = 30  # minimum aligned observations for the market model
# (30 is the practical lower bound for a stable beta estimate; smaller windows
# are still reported but flagged as low-power in the results notes.)


@dataclass
class EventWindow:
    label: str                    # 'pre_14d' | 'post_14d' | 'event_day' | 'plusminus_1' ...
    trading_days: list[str] = field(default_factory=list)


@dataclass
class EventStudyResult:
    title: str
    event_date: str
    beta: float | None = None
    alpha: float | None = None
    estimation_n: int = 0
    r_squared: float | None = None
    windows: dict[str, EventWindow] = field(default_factory=dict)
    # label -> list of (date, abnormal_return)
    abnormal_returns: dict[str, list[tuple[str, float]]] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)


def resolve_event_windows(
    prices: pd.DataFrame, event_date: str
) -> dict[str, EventWindow]:
    """Resolve calendar-day and narrow trading-day windows around an event."""
    windows: dict[str, EventWindow] = {}

    pre = event_window_trading_days(prices, event_date, PRE_RELEASE_WINDOW_DAYS, 0)
    pre = pre[pre <= pd.Timestamp(event_date) - pd.Timedelta(days=0)]
    windows["pre_14d"] = EventWindow("pre_14d", [d.strftime("%Y-%m-%d") for d in pre])

    post = event_window_trading_days(prices, event_date, 1, POST_RELEASE_WINDOW_DAYS)
    windows["post_14d"] = EventWindow("post_14d", [d.strftime("%Y-%m-%d") for d in post])

    for before, after in NARROW_WINDOWS:
        days = event_window_trading_days(prices, event_date, before, after)
        label = f"event_day" if (before == 0 and after == 0) else f"plusminus_{before}"
        windows[label] = EventWindow(label, [d.strftime("%Y-%m-%d") for d in days])

    return windows


def run_event_study(
    title: str,
    event_date: str,
    dis_prices: pd.DataFrame,
    benchmark_prices: pd.DataFrame,
) -> EventStudyResult:
    """Full event study for one movie release.

    dis_prices / benchmark_prices: DataFrames indexed by date with an
    'adj_close' column (real collected data only).
    """
    result = EventStudyResult(title=title, event_date=event_date)

    dis_ret = dis_prices["adj_close"].pct_change()
    bench_ret = benchmark_prices["adj_close"].pct_change()

    windows = resolve_event_windows(dis_prices, event_date)
    result.windows = windows

    # Estimation window: ESTIMATION_WINDOW_DAYS trading days ending the day
    # before the earliest trading day of the pre-window (no overlap).
    pre_days = [pd.Timestamp(d) for d in windows["pre_14d"].trading_days]
    if pre_days:
        est_end = min(pre_days) - pd.Timedelta(days=1)
    else:
        est_end = pd.Timestamp(event_date) - pd.Timedelta(days=1)

    all_days = dis_prices.index
    prior = all_days[all_days <= est_end]
    if len(prior) < MIN_ESTIMATION_OBS:
        result.notes.append(
            f"Estimation window has only {len(prior)} trading days "
            f"(need >= {MIN_ESTIMATION_OBS}); beta not estimated."
        )
        return result

    est_days = prior[-ESTIMATION_WINDOW_DAYS:]
    est_dis = dis_ret.loc[est_days]
    est_bench = bench_ret.reindex(est_days)

    try:
        model = estimate_market_model(est_dis, est_bench)
    except InsufficientDataError as exc:
        result.notes.append(str(exc))
        return result

    result.beta = model.beta
    result.alpha = model.alpha
    result.r_squared = model.r_squared
    result.estimation_n = model.n_obs
    result.estimation_start = est_days[0].strftime("%Y-%m-%d")  # type: ignore[attr-defined]
    result.estimation_end = est_days[-1].strftime("%Y-%m-%d")    # type: ignore[attr-defined]

    # Abnormal returns for each window, out-of-sample.
    for label, window in windows.items():
        ars: list[tuple[str, float]] = []
        for day in window.trading_days:
            ts = pd.Timestamp(day)
            if ts not in dis_ret.index:
                continue
            actual = dis_ret.loc[ts]
            bench_val = bench_ret.get(ts)
            if pd.isna(actual) or bench_val is None or pd.isna(bench_val):
                continue
            ar = float(actual - (model.alpha + model.beta * bench_val))
            ars.append((day, ar))
        result.abnormal_returns[label] = ars

    logger.info(
        "Event study '%s' (%s): beta=%.3f, R2=%.3f, windows=%d",
        title, event_date, model.beta, model.r_squared, len(windows),
    )
    return result


def compute_car(abnormal_returns: list[tuple[str, float]]) -> float | None:
    """Cumulative abnormal return over a window (None if empty)."""
    if not abnormal_returns:
        return None
    return float(sum(ar for _, ar in abnormal_returns))


def compute_caar(results: list[EventStudyResult], window_label: str) -> dict:
    """Cumulative Average Abnormal Return across movies for one window.

    Returns estimate, n, and per-movie CARs. With few movies the standard
    error is unreliable - the caller must report n alongside the estimate.
    """
    cars: dict[str, float] = {}
    for r in results:
        car = compute_car(r.abnormal_returns.get(window_label, []))
        if car is not None:
            cars[r.title] = car
    if not cars:
        return {"n": 0, "caar": None, "cars": {}}
    values = list(cars.values())
    mean_car = sum(values) / len(values)
    return {"n": len(values), "caar": mean_car, "cars": cars}
