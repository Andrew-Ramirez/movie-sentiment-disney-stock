"""Aggregation of classified sentiment records into analytical tables.

Produces:
- daily_movie_sentiment rows (per movie, per calendar day, per phase):
  record counts, mean normalized score [-1,+1], and % positive/neutral/negative.
- overall pre-release and post-release summaries per movie.

Records classified as 'unclassified' (model unavailable, too-short text) are
excluded from averages but their count is reported, so coverage gaps stay
visible. No values are assumed for days with no records.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field

logger = logging.getLogger(__name__)


@dataclass
class DailySentiment:
    date: str
    phase: str
    n_records: int
    avg_sentiment_score: float
    pct_positive: float
    pct_neutral: float
    pct_negative: float


@dataclass
class PhaseSummary:
    phase: str
    n_records: int
    n_unclassified: int
    avg_sentiment_score: float | None
    pct_positive: float | None
    pct_neutral: float | None
    pct_negative: float | None


@dataclass
class MovieSentimentSummary:
    title: str
    pre: PhaseSummary | None = None
    post: PhaseSummary | None = None
    daily: list[DailySentiment] = field(default_factory=list)


def aggregate(records: list[dict]) -> MovieSentimentSummary:
    """Aggregate classified sentiment records.

    `records` is a list of dicts with keys:
      title, phase ('pre_release'|'post_release'), published_date
      ('YYYY-MM-DD' or ''), sentiment_label, sentiment_score,
      prob_positive, prob_negative (optional, for % counts).
    """
    title = records[0]["title"] if records else ""
    summary = MovieSentimentSummary(title=title)

    by_day: dict[tuple[str, str], list[dict]] = {}
    for r in records:
        if not r.get("published_date"):
            continue
        key = (r["published_date"], r["phase"])
        by_day.setdefault(key, []).append(r)

    for (day, phase), recs in sorted(by_day.items()):
        classified = [r for r in recs if r.get("sentiment_label") in
                      ("positive", "neutral", "negative")]
        if not classified:
            continue
        scores = [r["sentiment_score"] for r in classified
                  if r.get("sentiment_score") is not None]
        n = len(classified)
        n_pos = sum(1 for r in classified if r["sentiment_label"] == "positive")
        n_neu = sum(1 for r in classified if r["sentiment_label"] == "neutral")
        n_neg = sum(1 for r in classified if r["sentiment_label"] == "negative")
        summary.daily.append(
            DailySentiment(
                date=day,
                phase=phase,
                n_records=n,
                avg_sentiment_score=(sum(scores) / len(scores)) if scores else 0.0,
                pct_positive=100.0 * n_pos / n,
                pct_neutral=100.0 * n_neu / n,
                pct_negative=100.0 * n_neg / n,
            )
        )

    for phase in ("pre_release", "post_release"):
        recs = [r for r in records if r.get("phase") == phase]
        if not recs:
            continue
        classified = [r for r in recs if r.get("sentiment_label") in
                      ("positive", "neutral", "negative")]
        n_unc = len(recs) - len(classified)
        if not classified:
            summary._set_phase(
                phase, PhaseSummary(phase, len(recs), n_unc, None, None, None, None)
            )
            continue
        scores = [r["sentiment_score"] for r in classified
                  if r.get("sentiment_score") is not None]
        n = len(classified)
        n_pos = sum(1 for r in classified if r["sentiment_label"] == "positive")
        n_neu = sum(1 for r in classified if r["sentiment_label"] == "neutral")
        n_neg = sum(1 for r in classified if r["sentiment_label"] == "negative")
        summary._set_phase(
            phase,
            PhaseSummary(
                phase=phase,
                n_records=n,
                n_unclassified=n_unc,
                avg_sentiment_score=(sum(scores) / len(scores)) if scores else None,
                pct_positive=100.0 * n_pos / n,
                pct_neutral=100.0 * n_neu / n,
                pct_negative=100.0 * n_neg / n,
            ),
        )

    logger.info(
        "Aggregated '%s': %d daily rows, pre=%s, post=%s",
        title, len(summary.daily),
        summary.pre.n_records if summary.pre else 0,
        summary.post.n_records if summary.post else 0,
    )
    return summary


# Small helper attached so PhaseSummary can be set without a generic setter.
def _set_phase(self: MovieSentimentSummary, phase: str, value: PhaseSummary) -> None:
    if phase == "pre_release":
        self.pre = value
    else:
        self.post = value


MovieSentimentSummary._set_phase = _set_phase  # type: ignore[attr-defined]
