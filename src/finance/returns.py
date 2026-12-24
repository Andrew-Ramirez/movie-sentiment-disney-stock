"""Financial return calculations and event-study machinery.

All functions operate on real collected data. Where data is insufficient
(e.g. WBD's truncated history), the function returns None / raises a
documented InsufficientDataError rather than fabricating values.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass

import numpy as np
import pandas as pd

logger = logging.getLogger(__name__)


class InsufficientDataError(ValueError):
    """Raised when a calculation cannot be performed on available data."""


def compute_daily_returns(prices: pd.DataFrame) -> pd.DataFrame:
    """Daily simple returns from adjusted close.

    Daily Return = (adj_close_t / adj_close_{t-1}) - 1

    The first row has no prior trading day and is left NaN (not fabricated).
    """
    if prices.empty:
        return prices.assign(daily_return=pd.Series(dtype=float))
    out = prices.copy()
    out["daily_return"] = out["adj_close"].pct_change()
    return out


def compute_market_adjusted_returns(
    subject: pd.DataFrame, benchmark: pd.DataFrame
) -> pd.DataFrame:
    """Subject daily return minus benchmark daily return on aligned dates."""
    s = compute_daily_returns(subject)[["adj_close", "daily_return"]].copy()
    b = compute_daily_returns(benchmark)[["daily_return"]].copy()
    b.columns = ["benchmark_return"]
    merged = s.join(b, how="inner")
    merged["market_adjusted_return"] = (
        merged["daily_return"] - merged["benchmark_return"]
    )
    return merged


def rolling_volatility(returns: pd.Series, window: int = 21) -> pd.Series:
    """Rolling standard deviation of returns (annualization not applied)."""
    return returns.rolling(window=window, min_periods=window).std()


@dataclass
class MarketModelResult:
    alpha: float
    beta: float
    r_squared: float
    n_obs: int
    residuals: pd.Series


def estimate_market_model(
    subject_returns: pd.Series,
    benchmark_returns: pd.Series,
) -> MarketModelResult:
    """OLS market model: subject = alpha + beta * benchmark + error.

    Uses statsmodels for coefficients, standard errors and R^2.
    """
    import statsmodels.api as sm

    df = pd.concat([subject_returns, benchmark_returns], axis=1, keys=["y", "x"]).dropna()
    if len(df) < 30:
        raise InsufficientDataError(
            f"Need >=30 aligned observations for market model; got {len(df)}."
        )
    X = sm.add_constant(df["x"])
    model = sm.OLS(df["y"], X).fit()
    return MarketModelResult(
        alpha=float(model.params.iloc[0]),
        beta=float(model.params.iloc[1]),
        r_squared=float(model.rsquared),
        n_obs=int(model.nobs),
        residuals=model.resid,
    )


def abnormal_returns(
    subject_returns: pd.Series,
    benchmark_returns: pd.Series,
    estimation_returns: tuple[pd.Series, pd.Series],
) -> pd.Series:
    """Abnormal return = actual subject return - model-predicted return.

    The model is estimated on `estimation_returns` (a window that does NOT
    overlap the event window) and applied out-of-sample.
    """
    model = estimate_market_model(*estimation_returns)
    predicted = model.alpha + model.beta * benchmark_returns
    return subject_returns - predicted


def event_window_trading_days(
    prices: pd.DataFrame,
    event_date: str,
    before_days: int,
    after_days: int,
) -> pd.Series:
    """Trading days corresponding to a calendar-day window around an event.

    Non-trading days are naturally excluded because we select from actual
    trading dates. Returns the index of qualifying trading days.
    """
    idx = pd.to_datetime(prices.index)
    ev = pd.Timestamp(event_date)
    mask = (idx >= ev - pd.Timedelta(days=before_days)) & (
        idx <= ev + pd.Timedelta(days=after_days)
    )
    return idx[mask]


def cumulative_abnormal_return(ar: pd.Series) -> float:
    """Sum of abnormal returns over a window (simple CAR definition)."""
    if ar.empty:
        raise InsufficientDataError("Empty abnormal-return series for CAR.")
    return float(ar.sum())
