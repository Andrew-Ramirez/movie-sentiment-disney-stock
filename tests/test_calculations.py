"""Unit tests for critical calculations.

Run with:  python -m pytest tests/ -v
(These use only in-memory fixtures - no network, no collected data required.)
"""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from src.finance.returns import (
    InsufficientDataError,
    compute_daily_returns,
    compute_market_adjusted_returns,
    cumulative_abnormal_return,
    estimate_market_model,
    event_window_trading_days,
    rolling_volatility,
)
from src.analysis.event_study import compute_caar, compute_car, resolve_event_windows
from src.analysis.statistics import (
    bootstrap_mean_ci,
    correlation_test,
    holm_bonferroni,
    one_sample_t_test,
)
from src.sentiment.aggregate import aggregate
from src.sentiment.classifier import SentimentClassifier, SentimentResult


# --------------------------------------------------------------------- fixtures
def _prices(closes: list[float], start: str = "2025-01-01") -> pd.DataFrame:
    idx = pd.bdate_range(start, periods=len(closes))
    return pd.DataFrame({"adj_close": closes}, index=idx)


# --------------------------------------------------------------------- returns
def test_daily_return_formula():
    prices = _prices([100.0, 110.0, 99.0])
    out = compute_daily_returns(prices)
    assert np.isnan(out["daily_return"].iloc[0])          # first day has no prior
    assert out["daily_return"].iloc[1] == pytest.approx(0.10)
    assert out["daily_return"].iloc[2] == pytest.approx(-0.10)


def test_market_adjusted_return():
    subject = _prices([100.0, 105.0])
    bench = _prices([100.0, 102.0])
    out = compute_market_adjusted_returns(subject, bench)
    expected = (105 / 100 - 1) - (102 / 100 - 1)
    assert out["market_adjusted_return"].iloc[1] == pytest.approx(expected)


def test_rolling_volatility_window():
    returns = pd.Series(np.linspace(-0.01, 0.01, 50))
    vol = rolling_volatility(returns, window=10)
    assert vol.iloc[:9].isna().all()          # min_periods respected
    assert not np.isnan(vol.iloc[20])


def test_market_model_beta():
    rng = np.random.default_rng(0)
    bench = pd.Series(rng.normal(0, 0.01, 200))
    subject = 0.0005 + 1.2 * bench + rng.normal(0, 0.002, 200)
    model = estimate_market_model(subject, bench)
    assert model.beta == pytest.approx(1.2, abs=0.05)
    assert model.n_obs == 200


def test_market_model_insufficient_data():
    with pytest.raises(InsufficientDataError):
        estimate_market_model(pd.Series([0.01] * 10), pd.Series([0.01] * 10))


# --------------------------------------------------------------------- windows
def test_event_window_trading_days_excludes_weekends():
    idx = pd.bdate_range("2025-03-01", periods=40)
    prices = pd.DataFrame({"adj_close": range(40)}, index=idx)
    # 2025-03-14 is a Friday (a trading day in bdate_range).
    days = event_window_trading_days(prices, "2025-03-14", 5, 5)
    assert all(d.weekday() < 5 for d in days)      # no weekends
    assert pd.Timestamp("2025-03-14") in days      # event day included


def test_resolve_event_windows_labels():
    prices = _prices(list(range(1, 61)), start="2025-01-01")
    # 2025-02-14 is a Friday; 2025-02-15 is a Saturday (not a trading day).
    windows = resolve_event_windows(prices, "2025-02-14")
    assert "pre_14d" in windows and "post_14d" in windows
    assert "event_day" in windows
    assert len(windows["event_day"].trading_days) == 1


# --------------------------------------------------------------------- CAR/CAAR
def test_car_sums_abnormal_returns():
    ars = [("2025-01-02", 0.01), ("2025-01-03", -0.005)]
    assert compute_car(ars) == pytest.approx(0.005)
    assert compute_car([]) is None


def test_caar_averages_across_movies():
    from src.analysis.event_study import EventStudyResult

    r1 = EventStudyResult(title="A", event_date="2025-01-01",
                          abnormal_returns={"pre_14d": [("d", 0.02)]})
    r2 = EventStudyResult(title="B", event_date="2025-01-01",
                          abnormal_returns={"pre_14d": [("d", 0.04)]})
    out = compute_caar([r1, r2], "pre_14d")
    assert out["n"] == 2
    assert out["caar"] == pytest.approx(0.03)


# --------------------------------------------------------------------- statistics
def test_one_sample_t_test_matches_zero():
    # Values drawn around 0 with noise: t-test should not reject at 5%.
    rng = np.random.default_rng(1)
    values = list(rng.normal(0, 1, 50))
    res = one_sample_t_test(values, "test", "mean vs zero")
    assert res.n_obs == 50
    assert res.p_value is not None
    assert (res.ci_lower <= res.estimate <= res.ci_upper) or res.estimate is None


def test_one_sample_t_test_detects_effect():
    values = [1.0, 1.2, 0.9, 1.1, 1.05, 0.95, 1.0, 1.1]
    res = one_sample_t_test(values, "test", "clear positive mean")
    assert res.is_significant
    assert res.estimate > 0


def test_correlation_test_small_sample_returns_none():
    res = correlation_test([0.1], [0.2], "test", "corr", method="pearson")
    assert res.estimate is None
    assert "Insufficient" in res.notes


def test_correlation_perfect():
    x = [1.0, 2.0, 3.0, 4.0, 5.0]
    res = correlation_test(x, [2 * v for v in x], "test", "perfect corr")
    assert res.estimate == pytest.approx(1.0)
    assert res.p_value < 0.05


def test_bootstrap_ci_contains_mean():
    values = [0.01, -0.02, 0.03, 0.005, -0.01, 0.02]
    out = bootstrap_mean_ci(values, n_boot=2000)
    assert out is not None
    mean, lo, hi = out
    assert lo <= mean <= hi


def test_holm_bonferroni_monotonic():
    p = [0.001, 0.02, 0.03, 0.5]
    adj = holm_bonferroni(p)
    # Adjusted values are >= original and <= 1.
    for orig, a in zip(p, adj):
        assert a >= orig - 1e-12
        assert a <= 1.0
    # Ordering preserved.
    order = np.argsort(adj)
    assert list(order) == sorted(range(len(p)), key=lambda i: p[i])


# --------------------------------------------------------------------- sentiment
def test_aggregate_pre_post_separation():
    records = [
        {"title": "X", "phase": "pre_release", "published_date": "2025-01-01",
         "sentiment_label": "positive", "sentiment_score": 0.8},
        {"title": "X", "phase": "pre_release", "published_date": "2025-01-01",
         "sentiment_label": "negative", "sentiment_score": -0.6},
        {"title": "X", "phase": "post_release", "published_date": "2025-01-10",
         "sentiment_label": "positive", "sentiment_score": 0.9},
    ]
    summary = aggregate(records)
    assert summary.pre is not None and summary.post is not None
    assert summary.pre.n_records == 2
    assert summary.post.n_records == 1
    assert summary.pre.avg_sentiment_score == pytest.approx(0.1)
    assert summary.pre.pct_positive == pytest.approx(50.0)
    assert summary.pre.pct_negative == pytest.approx(50.0)
    # Daily rows only for days with classified records.
    assert len(summary.daily) == 2


def test_aggregate_excludes_unclassified_from_averages():
    records = [
        {"title": "Y", "phase": "pre_release", "published_date": "2025-01-01",
         "sentiment_label": "positive", "sentiment_score": 1.0},
        {"title": "Y", "phase": "pre_release", "published_date": "2025-01-01",
         "sentiment_label": "unclassified", "sentiment_score": None},
    ]
    summary = aggregate(records)
    assert summary.pre.n_records == 1
    assert summary.pre.n_unclassified == 1
    assert summary.pre.avg_sentiment_score == pytest.approx(1.0)


def test_sentiment_result_score_bounds():
    r = SentimentResult("positive", 0.7, 0.2, 0.1, 0.6)
    assert -1.0 <= r.score <= 1.0
    assert r.is_classified
    u = SentimentResult("unclassified", 0.0, 0.0, 0.0, 0.0)
    assert not u.is_classified


def test_label_mapping_cardiffnlp():
    """Regression test: cardiffnlp labels must map to the right classes.

    Guards against the tie-break bug where a confident neutral prediction
    (P(pos)=P(neg)=0) was mislabeled negative.
    """
    clf = SentimentClassifier()
    clf.model_name = "cardiffnlp/twitter-roberta-base-sentiment-latest"

    r = clf._to_result("neutral", 0.895)
    assert r.label == "neutral"
    # Probabilities are renormalized to sum to 1; a single-class prediction
    # concentrates all mass on that class.
    assert r.prob_neutral == pytest.approx(1.0)
    assert r.score == pytest.approx(0.0)

    r = clf._to_result("positive", 0.99)
    assert r.label == "positive"
    assert r.score == pytest.approx(1.0)   # renormalized single-class mass

    r = clf._to_result("negative", 0.95)
    assert r.label == "negative"
    assert r.score == pytest.approx(-1.0)  # renormalized single-class mass


def test_label_mapping_distilbert_sst2():
    clf = SentimentClassifier()
    clf.model_name = "distilbert-base-uncased-finetuned-sst-2-english"

    r = clf._to_result("LABEL_1", 0.98)   # SST-2: LABEL_1 = positive
    assert r.label == "positive"
    assert r.prob_neutral == 0.0          # 2-class model: no neutral
    assert r.score == pytest.approx(1.0)  # renormalized single-class mass

    r = clf._to_result("LABEL_0", 0.97)   # SST-2: LABEL_0 = negative
    assert r.label == "negative"
    assert r.score == pytest.approx(-1.0)


def test_uninterpretable_label_is_unclassified():
    clf = SentimentClassifier()
    clf.model_name = "some/unknown-model"
    r = clf._to_result("weird_label_xyz", 0.5)
    assert r.label == "unclassified"
    assert not r.is_classified
