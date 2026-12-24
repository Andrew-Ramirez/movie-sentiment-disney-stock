"""Sentiment text classification using a pretrained transformer.

Default model: `cardiffnlp/twitter-roberta-base-sentiment-latest`
(3-class: positive / neutral / negative; ~500MB download on first use).

Design rules:
- If the model cannot be loaded (no network / no cache), the pipeline records
  `model_unavailable` for every record instead of guessing.
- Sentiment score is normalized to [-1, +1]:
      score = P(positive) - P(negative)
  with P(positive)+P(neutral)+P(negative) = 1.
- Sarcasm is a known limitation of lexicon/transformer classifiers and is
  documented, not silently handled.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass

from config.settings import SENTIMENT_MODEL

logger = logging.getLogger(__name__)

# Fallbacks tried in order if the primary model is unavailable.
_MODEL_FALLBACKS = [
    SENTIMENT_MODEL,
    "distilbert-base-uncased-finetuned-sst-2-english",  # 2-class
    "finiteautomata/bertweet-base-sentiment-analysis",   # 3-class
]

MIN_TEXT_LENGTH = 3   # characters
MAX_TEXT_LENGTH = 512  # transformer input cap


@dataclass
class SentimentResult:
    label: str            # positive | neutral | negative | unclassified
    prob_positive: float
    prob_neutral: float
    prob_negative: float
    score: float          # [-1, +1]

    @property
    def is_classified(self) -> bool:
        return self.label in ("positive", "neutral", "negative")


class SentimentClassifier:
    """Lazy-loading transformer sentiment classifier with graceful fallback."""

    def __init__(self, model_name: str = SENTIMENT_MODEL) -> None:
        self.model_name = model_name
        self._pipeline = None
        self._labels: list[str] = []
        self._loaded = False

    def load(self) -> bool:
        """Attempt to load the model. Returns True on success."""
        if self._loaded:
            return self._pipeline is not None
        self._loaded = True
        try:
            from transformers import pipeline  # imported lazily (heavy)

            last_err: Exception | None = None
            for name in _MODEL_FALLBACKS:
                try:
                    self._pipeline = pipeline(
                        "sentiment-analysis", model=name, tokenizer=name
                    )
                    self.model_name = name
                    # Derive labels from the tokenizer's id2label map; fall
                    # back to sensible defaults per known model family.
                    id2label = {}
                    try:
                        cfg = self._pipeline.model.config
                        id2label = dict(cfg.id2label)
                    except Exception:  # noqa: BLE001
                        id2label = {}
                    if id2label:
                        self._labels = [str(v).lower() for v in id2label.values()]
                    elif name.startswith("distilbert"):
                        self._labels = ["negative", "positive"]
                    elif name.startswith("cardiffnlp"):
                        self._labels = ["negative", "neutral", "positive"]
                    elif name.startswith("finiteautomata"):
                        self._labels = ["negative", "neutral", "positive"]
                    else:
                        self._labels = []
                    logger.info("Loaded sentiment model %s (labels=%s)", name, self._labels)
                    return True
                except Exception as exc:  # noqa: BLE001
                    last_err = exc
                    logger.warning("Model %s failed: %s", name, exc)
            logger.error("All sentiment models failed to load: %s", last_err)
            return False
        except Exception as exc:  # noqa: BLE001 (transformers import failure)
            logger.error("transformers unavailable: %s", exc)
            return False

    # ------------------------------------------------------------------
    def classify(self, text: str) -> SentimentResult:
        """Classify a single text. Returns an unclassified result if the
        model is unavailable or the text is too short/blank."""
        if not text or len(text.strip()) < MIN_TEXT_LENGTH:
            return SentimentResult("unclassified", 0.0, 0.0, 0.0, 0.0)

        if not self.load():
            return SentimentResult("unclassified", 0.0, 0.0, 0.0, 0.0)

        assert self._pipeline is not None
        try:
            out = self._pipeline(text[:MAX_TEXT_LENGTH], truncation=True)[0]
        except Exception as exc:  # noqa: BLE001
            logger.warning("Classification failed for text snippet: %s", exc)
            return SentimentResult("unclassified", 0.0, 0.0, 0.0, 0.0)

        return self._to_result(str(out.get("label", "")), float(out.get("score", 0.0)))

    def classify_batch(self, texts: list[str], batch_size: int = 16) -> list[SentimentResult]:
        """Classify a list of texts. Falls back to per-item classification."""
        if not self.load():
            return [SentimentResult("unclassified", 0.0, 0.0, 0.0, 0.0) for _ in texts]

        assert self._pipeline is not None
        results: list[SentimentResult] = []
        clean = [t if t and len(t.strip()) >= MIN_TEXT_LENGTH else "" for t in texts]
        valid = [t for t in clean if t]
        if valid:
            try:
                outs = self._pipeline(
                    [t[:MAX_TEXT_LENGTH] for t in valid],
                    truncation=True,
                    batch_size=batch_size,
                )
                lookup: dict[int, SentimentResult] = {}
                for i, o in enumerate(outs):
                    lookup[i] = self._to_result(str(o.get("label", "")), float(o.get("score", 0.0)))
                vi = 0
                for t in clean:
                    if t:
                        results.append(lookup[vi])
                        vi += 1
                    else:
                        results.append(SentimentResult("unclassified", 0.0, 0.0, 0.0, 0.0))
                return results
            except Exception as exc:  # noqa: BLE001
                logger.warning("Batch classification failed, falling back: %s", exc)

        return [self.classify(t) for t in clean]

    # ------------------------------------------------------------------
    def _to_result(self, label: str, score: float) -> SentimentResult:
        """Map model output labels onto positive/neutral/negative and
        compute the normalized [-1,+1] score.

        For 2-class models (e.g. SST-2) there is no neutral class: we treat
        the non-negative prediction as positive (P(neutral)=0) and document
        that this model cannot express neutrality.
        """
        label = label.strip().lower()

        pos = neg = neu = 0.0
        # Model-specific label maps (labels differ across the fallback chain).
        _MAPS = {
            "cardiffnlp": {"label_0": "neg", "label_1": "neu", "label_2": "pos",
                           "negative": "neg", "neutral": "neu", "positive": "pos"},
            "distilbert": {"label_0": "neg", "label_1": "pos",
                           "negative": "neg", "positive": "pos"},
            "finiteautomata": {"label_0": "neg", "label_1": "neu", "label_2": "pos",
                               "neg": "neg", "neu": "neu", "pos": "pos",
                               "negative": "neg", "neutral": "neu", "positive": "pos"},
        }
        for prefix, mapping in _MAPS.items():
            if self.model_name.startswith(prefix):
                if label in mapping:
                    kind = mapping[label]
                    if kind == "pos":
                        pos = score
                    elif kind == "neu":
                        neu = score
                    else:
                        neg = score
                break
        else:
            # Unknown model family: interpret human-readable labels only.
            if label in ("positive", "pos"):
                pos = score
            elif label in ("neutral", "neut"):
                neu = score
            elif label in ("negative", "neg"):
                neg = score

        total = pos + neu + neg
        if total <= 0:
            # Could not interpret labels: mark unclassified rather than guess.
            return SentimentResult("unclassified", 0.0, 0.0, 0.0, 0.0)

        p_pos, p_neu, p_neg = pos / total, neu / total, neg / total
        # Label = argmax with an explicit neutral preference on ties, so a
        # confident neutral prediction is not mislabeled negative when
        # P(positive) == P(negative) == 0.
        best = max(p_pos, p_neu, p_neg)
        if p_neu == best:
            label = "neutral"
        elif p_pos == best:
            label = "positive"
        else:
            label = "negative"

        return SentimentResult(
            label=label,
            prob_positive=round(p_pos, 6),
            prob_neutral=round(p_neu, 6),
            prob_negative=round(p_neg, 6),
            score=round(p_pos - p_neg, 6),
        )
