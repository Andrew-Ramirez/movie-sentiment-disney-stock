# The Impact of Movie Sentiment on The Walt Disney Company's Stock Performance

A reproducible data-analytics project investigating whether public sentiment
around Walt Disney Studios movie releases has a measurable relationship with
Disney (NYSE: DIS) stock performance.

> **About this project:** this repository is as much a demonstration of
> **working with AI coding agents** as it is a data-analysis project. The
> entire project — data collection, the sentiment pipeline, the statistical
> analysis, the reporting outputs (HTML dashboard, Excel workbook, Power BI
> project), the tests, and the documentation — was built iteratively with an
> AI agent (OpenCode), with a human directing the work, reviewing outputs,
> and verifying results. It shows the agent-assisted workflow end to end:
> planning, implementation, test-driven verification, and iterating against
> real tool feedback.

**Hypotheses (tested, not assumed):**
- **H1:** Pre-release sentiment (−14 days before global theatrical release) is
  associated with subsequent Disney stock performance.
- **H2:** Post-release sentiment (+14 days after release) is associated with
  Disney's stock performance.

---

## Current data status (important)

| Data | Status |
|---|---|
| Movie list (10 films) | ✅ Collected via TMDB (2026-08-06 → 2026-12-16) |
| Stock prices (DIS, ^GSPC, CMCSA, NFLX) | ✅ Collected & validated (496 trading days each) |
| WBD comparison series | ⚠️ Only 1 row — ticker history reset by the WB/Netflix merger restructure. Documented gap; excluded from industry-adjusted calculations. |
| Sentiment | ✅ Collected via **YouTube trailer comments** (1,290 posts, 1,279 classified) |
| IMDb reviews | ⚠️ `source_unavailable` — IMDb GraphQL returns 403 from this network |
| Reddit | ❌ Removed. Traditional OAuth (prefs/apps script apps) no longer available to new apps; Devvit replacement needs limited-access approval + Node.js deployment |
| Sentiment model | ✅ `cardiffnlp/twitter-roberta-base-sentiment-latest` (verified working) |

**No data is fabricated.** Stages whose inputs are missing skip themselves and
log the reason. See `DATA_AVAILABILITY_ASSESSMENT.md` for the full source-by-source
feasibility review and `reports/FINAL_REPORT.md` for the findings.

### Required keys (all free)

- `TMDB_API_KEY` — movie list
- `YOUTUBE_API_KEY` — sentiment (YouTube Data API v3 enabled on a Google Cloud project)

---

## Installation

```bash
python -m venv .venv
.venv\Scripts\activate          # Windows
pip install -r requirements.txt
copy .env.example .env          # then fill in API keys (all optional/free)
```

## Usage

```bash
# Full pipeline (stages skip themselves when their inputs are missing):
python -m src.pipeline

# Stock data only (works with no keys):
python -m src.pipeline --stocks-only

# Interactive HTML dashboard (5 pages, Plotly, works offline):
python -m src.analysis.dashboard

# Excel reporting workbook:
python -m src.analysis.report_excel

# Unit tests:
python -m pytest tests/ -v
```

## Project structure

```
config/settings.py            # constants, credentials, windows
database/schema.sql           # 7-table SQLite schema (PG-migratable)
database/movie_stock.db       # populated database
src/data_collection/          # collect_movies.py (TMDB), collect_stocks.py (yfinance)
src/sentiment/                # collect_reddit / collect_youtube / collect_imdb,
                              # collect_all (union + gap docs), classifier, aggregate
src/finance/returns.py        # returns, market model, event windows, CAR
src/analysis/event_study.py   # AAR/CAR/CAAR across narrow & wide windows
src/analysis/statistics.py    # t-tests, correlations, OLS, bootstrap, Holm-Bonferroni
src/analysis/dashboard.py     # interactive 5-page HTML dashboard (Plotly)
src/analysis/report_excel.py  # Excel reporting workbook
src/database/                 # db.py, loaders.py, loaders_sentiment.py
src/sql/queries.sql           # required analytical queries
src/pipeline.py               # orchestrator
tests/                        # 18 unit tests for critical calculations
data/raw/                     # collected raw CSVs (reproducible inputs)
reports/                      # outputs (Excel workbook, findings)
```

## Methodology summary

1. **Event date** = global theatrical release date.
2. **Windows:** 14 calendar days pre/post, plus ±0/±1/±3/±5 trading-day windows.
3. **Market model:** DIS return = α + β·S&P500 return + ε, estimated on a
   120-trading-day window that does not overlap the event window; abnormal
   returns computed out-of-sample.
4. **Tests:** one-sample t-tests on CAR, Pearson/Spearman correlations between
   movie-level sentiment and CAR, bootstrap CIs (resampling movies), and
   Holm-Bonferroni adjustment for multiple hypotheses. α = 0.05.
5. **Small-sample honesty:** with ≤10 movies, results are reported with CIs and
   effect sizes; insignificance is reported as such and never interpreted as
   evidence of no effect. Significance ≠ causation.

## Reporting

Three reporting outputs are generated from the populated database:

- **`data/processed/dashboard.html`** — interactive 5-page dashboard
  (Plotly, fully self-contained/works offline): Movie Overview, Sentiment
  Analysis, Stock Performance, Event Study, Overall Findings. Filterable by
  movie, studio and date range. Run `python -m src.analysis.dashboard`.
- **`data/processed/movie_sentiment_report.xlsx`** — 6-sheet Excel workbook
  (the Power BI alternative). Run `python -m src.analysis.report_excel`.
- **`data/processed/movie_sentiment/`** — a Power BI project (`.pbip`,
  text-based PBIP/TMDL format) with the same five pages. Open
  `movie_sentiment.pbip` in Power BI Desktop. See the note below.

All three render only real database rows; empty views show an explicit
"no data" notice rather than an interpolated value.

### Viewing the Power BI project

The project's data partitions reference the CSVs through a `ProjectRoot`
path that is baked in at generation time, so on a machine other than the
one that generated it you must regenerate the project once before the data
loads:

```bash
python -m src.analysis.powerbi
```

Then open `data/processed/movie_sentiment/movie_sentiment.pbip` in Power BI
Desktop and click **Refresh** to load the CSVs into the model. The project
requires the PBIP/TMDL preview features to be enabled (File → Options and
settings → Options → Preview features: *Power BI Project (.pbip) save
option* and *Store semantic model using TMDL format*).

## Known limitations

- **Single sentiment source.** YouTube trailer comments only. Reddit was removed
  (traditional OAuth apps no longer available to new registrations) and IMDb
  reviews are 403-blocked from this network. Trailer comments skew toward fans
  and anticipation.
- **Small sample.** 10 films, 8–9 usable sentiment/CAR pairs → very low power.
  Insignificant results are reported as such and are not evidence of no effect.
- Automated sentiment cannot reliably detect sarcasm; same-name film mentions
  are only partially filtered.
- Confounding events (earnings, box-office reports, macro news) fall inside
  event windows and cannot be fully controlled at n=10.
- Market-model R² is low (0.03–0.14), so abnormal returns are noisy.
- Adjusted closes can be retroactively revised by the data vendor.
- WBD has a single day of history (merger restructure), so industry-adjusted
  returns are not computed.

See `DATA_AVAILABILITY_ASSESSMENT.md`, `reports/FINAL_REPORT.md` and
`reports/DATA_DICTIONARY.md`.
