"""Statistical testing for the sentiment-vs-returns hypotheses.

Implements:
- One-sample t-tests (is mean CAR/AAR distinguishable from zero?)
- Pearson & Spearman correlations (sentiment vs subsequent abnormal returns)
- OLS regressions with small-sample diagnostics
- Bootstrap confidence intervals (resampling movies, not days)
- Holm-Bonferroni adjustment for multiple hypotheses

All results are returned as StructuredResult objects carrying estimate,
SE, t-stat, p-value, CI, n, and effect size so nothing is interpreted
without its uncertainty. Insignificant results are reported as such.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field

import numpy as np
import pandas as pd
from scipy import stats

from config.settings import ALPHA_LEVEL

logger = logging.getLogger(__name__)


@dataclass
class TestResult:
    analysis_name: str
    metric: str
    parameter: str
    estimate: float | None
    std_error: float | None
    t_statistic: float | None
    p_value: float | None
    ci_lower: float | None
    ci_upper: float | None
    n_obs: int
    effect_size: float | None
    alpha: float = ALPHA_LEVEL
    notes: str = ""

    @property
    def is_significant(self) -> bool:
        if self.p_value is None:
            return False
        return bool(self.p_value < self.alpha)

    def to_row(self, movie_id: int | None = None) -> dict:
        return {
            "analysis_name": self.analysis_name,
            "movie_id": movie_id,
            "metric": self.metric,
            "parameter": self.parameter,
            "estimate": self.estimate,
            "std_error": self.std_error,
            "t_statistic": self.t_statistic,
            "p_value": self.p_value,
            "ci_lower": self.ci_lower,
            "ci_upper": self.ci_upper,
            "n_obs": self.n_obs,
            "effect_size": self.effect_size,
            "is_significant": int(self.is_significant),
            "notes": self.notes,
        }


def one_sample_t_test(values: list[float], name: str, parameter: str) -> TestResult:
    """Test whether the mean of `values` differs from 0."""
    arr = np.asarray([v for v in values if v is not None and np.isfinite(v)], dtype=float)
    n = len(arr)
    if n < 2:
        return TestResult(name, "mean", parameter, None, None, None, None,
                          None, None, n, None,
                          notes="Insufficient observations (n<2).")
    mean = float(arr.mean())
    se = float(arr.std(ddof=1) / np.sqrt(n))
    t_stat, p_val = stats.ttest_1samp(arr, 0.0)
    # 95% CI on the mean.
    ci_lo, ci_hi = stats.t.interval(0.95, n - 1, loc=mean, scale=se)
    # Cohen's d (effect size vs zero).
    d = float(mean / arr.std(ddof=1)) if arr.std(ddof=1) > 0 else None
    return TestResult(
        analysis_name=name,
        metric="mean",
        parameter=parameter,
        estimate=mean,
        std_error=se,
        t_statistic=float(t_stat),
        p_value=float(p_val),
        ci_lower=float(ci_lo),
        ci_upper=float(ci_hi),
        n_obs=n,
        effect_size=d,
    )


def correlation_test(
    x: list[float], y: list[float], name: str, parameter: str, method: str = "pearson"
) -> TestResult:
    """Correlation between two aligned sequences (sentiment vs returns)."""
    df = pd.DataFrame({"x": x, "y": y}).dropna()
    n = len(df)
    if n < 3:
        return TestResult(name, f"corr_{method}", parameter, None, None, None,
                          None, None, None, n, None,
                          notes="Insufficient paired observations (n<3).")
    if method == "spearman":
        r, p = stats.spearmanr(df["x"], df["y"])
    else:
        r, p = stats.pearsonr(df["x"], df["y"])
    # Fisher z 95% CI for Pearson r.
    ci_lo = ci_hi = None
    if method == "pearson" and abs(r) < 1.0 and n > 3:
        z = np.arctanh(r)
        se = 1.0 / np.sqrt(n - 3)
        z_lo, z_hi = z - 1.96 * se, z + 1.96 * se
        ci_lo, ci_hi = float(np.tanh(z_lo)), float(np.tanh(z_hi))
    return TestResult(
        analysis_name=name,
        metric=f"corr_{method}",
        parameter=parameter,
        estimate=float(r),
        std_error=None,
        t_statistic=None,
        p_value=float(p),
        ci_lower=ci_lo,
        ci_upper=ci_hi,
        n_obs=n,
        effect_size=float(r),
        notes=("Spearman rank correlation." if method == "spearman"
               else "Pearson correlation; small n makes p-values unstable."),
    )


def ols_regression(
    y: pd.Series, x: pd.DataFrame, name: str, parameter: str
) -> TestResult:
    """OLS regression y ~ x (with intercept). Returns the first slope's stats."""
    import statsmodels.api as sm

    data = pd.concat([y, x], axis=1).dropna()
    n = len(data)
    if n < 5 or data.shape[1] < 2:
        return TestResult(name, "regression", parameter, None, None, None,
                          None, None, None, n, None,
                          notes="Insufficient observations for regression.")
    X = sm.add_constant(data.iloc[:, 1:])
    model = sm.OLS(data.iloc[:, 0], X).fit()
    slope = float(model.params.iloc[1])
    se = float(model.bse.iloc[1])
    t_stat = float(model.tvalues.iloc[1])
    p_val = float(model.pvalues.iloc[1])
    ci = model.conf_int().iloc[1]
    return TestResult(
        analysis_name=name,
        metric="regression_slope",
        parameter=parameter,
        estimate=slope,
        std_error=se,
        t_statistic=t_stat,
        p_value=p_val,
        ci_lower=float(ci.iloc[0]),
        ci_upper=float(ci.iloc[1]),
        n_obs=n,
        effect_size=slope,
        notes=f"R^2={model.rsquared:.3f}; n={n}; significance does not imply causation.",
    )


def bootstrap_mean_ci(
    values: list[float], n_boot: int = 10000, seed: int = 42
) -> tuple[float, float, float] | None:
    """Bootstrap 95% CI for the mean, resampling observations with replacement.

    Used for movie-level aggregates (e.g. CAAR across films) where the
    parametric t-interval is unreliable at small n.
    """
    arr = np.asarray([v for v in values if v is not None and np.isfinite(v)], dtype=float)
    if len(arr) < 3:
        return None
    rng = np.random.default_rng(seed)
    means = np.empty(n_boot)
    for i in range(n_boot):
        means[i] = rng.choice(arr, size=len(arr), replace=True).mean()
    lo, hi = np.percentile(means, [2.5, 97.5])
    return float(arr.mean()), float(lo), float(hi)


def holm_bonferroni(p_values: list[float]) -> list[float]:
    """Holm-Bonferroni step-down adjusted p-values (controls FWER)."""
    n = len(p_values)
    indexed = sorted(enumerate(p_values), key=lambda t: t[1])
    adjusted = [0.0] * n
    running_max = 0.0
    for rank, (orig_idx, p) in enumerate(indexed):
        adj = min(1.0, max(running_max, (n - rank) * p))
        running_max = adj
        adjusted[orig_idx] = adj
    return adjusted
