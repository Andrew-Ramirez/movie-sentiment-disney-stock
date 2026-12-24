# Final Report: The Impact of Movie Sentiment on Disney's Stock Performance

**Project:** The Impact of Movie Sentiment on The Walt Disney Company's (NYSE: DIS) Stock Performance
**Analysis date:** 2026-12-23
**Data vintage:** stock prices collected 2026-12-23 (Yahoo Finance); movies and sentiment collected same day (TMDB, YouTube Data API)

---

## 1. Headline answer

**No measurable relationship was found between movie sentiment and Disney's
stock performance in this sample.** Both hypotheses failed to reach
significance, and the one nominally significant result did not survive
multiple-hypothesis correction in a way that supports a sentiment effect.

This is an **inconclusive/insignificant** finding, not evidence that no
relationship exists. The sample is small (10 films, 8–9 usable pairs) and the
tests are underpowered by construction.

---

## 2. Data actually collected

| Data | Source | Volume | Status |
|---|---|---|---|
| Movie list | TMDB API | 10 films, 2026-08-06 → 2026-12-16 | ✅ Real |
| Stock prices | Yahoo Finance | 1,985 rows (DIS, ^GSPC, CMCSA, NFLX: 496 trading days each) | ✅ Real |
| Daily returns | Computed from adj_close | 1,985 rows | ✅ Real |
| Sentiment posts | YouTube Data API (trailer comments) | **1,290 posts** (366 pre-release, 935 post-release) | ✅ Real |
| Classified sentiment | `cardiffnlp/twitter-roberta-base-sentiment-latest` | 1,279 classified, 11 unclassified | ✅ Real |
| Daily sentiment aggregates | Computed | 187 movie-day rows | ✅ Real |
| Event windows | Computed | 10 movies | ✅ Real |
| Statistical tests | Computed | 6 results | ✅ Real |

### Coverage gaps (documented, not filled)

- **IMDb reviews:** `source_unavailable` for all 10 films — IMDb's GraphQL
  endpoint returns HTTP 403 from this network. Retried; not resolved.
- **Reddit:** removed as a source. The traditional OAuth API
  (reddit.com/prefs/apps "script" apps) is no longer available for new apps;
  the Devvit replacement requires a limited-access external-endpoints approval
  and a Node.js deployment, which was out of scope.
- **WBD comparison series:** only 1 trading day available (2026-10-05). The
  ticker's history was reset by the Warner Bros./Netflix merger restructure,
  so WBD is excluded from industry-adjusted calculations rather than filled.
- **Spidey and the Avengers: Halloween Team-Up!:** trailer found but no
  in-window comments → `no_data_in_window`. Excluded from sentiment tests
  (this is why n=8 for H1 rather than 10).
- **First trading day return:** NULL by design (no prior observation).

---

## 3. Results

### H1 — Pre-release sentiment vs. pre-window abnormal returns

| Metric | Value |
|---|---|
| Pearson r (sentiment vs. CAR) | **0.630** |
| p-value | 0.094 |
| Holm-Bonferroni adjusted p | 0.283 |
| 95% CI | [−0.135, 0.924] |
| n | 8 |
| Significant at 5%? | **No** |

The correlation is moderately positive but the confidence interval is very
wide and spans zero. With n=8 this is **suggestive, not conclusive** — it
cannot be interpreted as an effect.

### H2 — Post-release sentiment vs. post-window abnormal returns

| Metric | Value |
|---|---|
| Pearson r | **0.352** |
| p-value | 0.353 |
| Holm-Bonferroni adjusted p | 0.586 |
| 95% CI | [−0.408, 0.823] |
| n | 9 |
| Significant at 5%? | **No** |

Weaker and less stable than H1. No evidence of a relationship.

### Abnormal returns vs. zero (event-study baseline)

| Window | Mean CAR | p-value | Adjusted p | Significant? |
|---|---|---|---|---|
| Pre-release (14d) | **+0.0517** | 0.0035 | 0.0139 | **Yes** |
| Post-release (14d) | +0.0220 | 0.293 | 0.586 | No |

**Interpretation — read carefully:** Disney's stock rose a statistically
distinguishable ~5.2% cumulatively in the 14 days *before* releases. However,
this is a statement about **average abnormal returns in the window**, not
about sentiment. It does **not** establish that sentiment caused the move; it
may reflect anticipation, marketing spend, seasonal patterns, or confounding
events inside the window (earnings, macro moves, other releases).

### Market model

Estimated per event on a 120-trading-day non-overlapping window. Betas ranged
**0.31 – 0.76** (R² 0.03 – 0.14), indicating Disney's daily returns are only
weakly explained by the S&P 500 at daily frequency — consistent with
idiosyncratic, event-driven movement. The low R² means abnormal returns carry
substantial estimation noise, which weakens any inference built on them.

---

## 4. Answers to the report questions

**Does pre-release sentiment have a measurable relationship with Disney's stock
performance?** Not measurably. r = 0.63 with p = 0.094 (adjusted p = 0.283),
CI spanning zero, n = 8. Directionally positive but not significant.

**Does post-release reception have a measurable relationship?** No.
r = 0.35, p = 0.353, adjusted p = 0.586, n = 9.

**Are any observed relationships statistically significant?** Only the
pre-release window's mean abnormal return vs. zero (+5.2%, adjusted
p = 0.014). Neither sentiment correlation is significant.

**Which movies demonstrate the strongest relationships?** Not reported
deliberately. With 8–9 observations, ranking individual films by residual
would over-fit; per-film CARs are available in `statistical_results` and the
Excel workbook but are presented descriptively, not as findings.

**Are the relationships still present after controlling for broader market
movements?** The analysis is market-adjusted by construction (market model
against ^GSPC), so the CARs already control for market movement. No sentiment
relationship emerged either before or after that adjustment. Industry-adjusted
returns could not be computed for WBD (single-day history).

**What limitations prevent stronger conclusions?**
1. **Sample size** — 10 films, 8–9 usable pairs. Power is very low.
2. **Single sentiment source** — YouTube trailer comments only. Reddit
   (unavailable) and IMDb (403) would have added dated discussion and review
   text; their absence narrows what "sentiment" can mean here.
3. **Trailer-comment bias** — comments on a trailer skew toward fans and
   anticipation, and are not a random sample of general audience opinion.
4. **Confounding events** — earnings, box-office reports, and macro news fall
   inside event windows and cannot be controlled at this sample size.
5. **Low market-model R²** (0.03–0.14) — abnormal returns are noisy.
6. **Overlapping windows** — releases within weeks of each other produce
   overlapping CAR windows.
7. **Sarcasm and same-name films** — automated sentiment cannot reliably
   detect sarcasm; similarly-named films are only partially filtered.
8. **Statistical significance ≠ causation.** Nothing here supports a causal
   claim.

---

## 5. Reproducibility

```bash
pip install -r requirements.txt
copy .env.example .env      # add TMDB_API_KEY and YOUTUBE_API_KEY
python -m src.pipeline      # collects movies, stocks, sentiment; runs analysis
python -m src.analysis.dashboard     # interactive HTML dashboard
python -m src.analysis.report_excel  # Excel workbook
python -m pytest tests/ -v  # 21 tests
```

Reporting outputs (`data/processed/dashboard.html` and
`movie_sentiment_report.xlsx`) are rendered from the populated database;
empty views display an explicit "no data" notice rather than an
interpolated value.

Raw inputs are preserved in `data/raw/`; the populated database is
`database/movie_stock.db`. Every row carries `retrieved_at`, and every
collection gap is recorded with an explicit status
(`source_unavailable` / `no_data_in_window`) rather than being imputed.
