# Data Availability Assessment
## The Impact of Movie Sentiment on The Walt Disney Company's (DIS) Stock Performance

**Role:** Data analyst (pre-implementation feasibility review)
**Date of assessment:** 2026-12-20
**Environment verified:** Python 3.15.3, pip 26.3 (no data libraries installed yet; no API keys present in environment)

Every source below was **probed live** from this machine. Statuses reflect actual HTTP responses observed during this assessment, not assumptions.

---

## 1. Summary of live probe results

| Source | Probe result | Verdict |
|---|---|---|
| Yahoo Finance chart API (`query1.finance.yahoo.com`) | HTTP 200, real OHLCV + adjclose | **AVAILABLE, free, no key** |
| Reddit (public `.json`) | HTTP 403 / HTML wall (bot-blocked without OAuth) | Needs **free Reddit OAuth app** |
| TMDB API | HTTP 401 without key | **Free key required** |
| OMDb API | HTTP 401 without key | **Free key required** (low daily cap) |
| YouTube Data API | HTTP 400 without key | **Free key required** (quota-limited) |
| NewsAPI.org | HTTP 401 without key | **Free key required** (dev tier) |
| Alpha Vantage | HTTP 200 but "demo" only; real key needed | **Free key required** (25 req/day) |
| Stooq CSV | HTTP 404 on all symbols from this host | Unreliable here |
| Wikipedia API | HTTP 200 (page-name fix needed) | **AVAILABLE, free, no key** |
| GDELT Doc API | HTTP 429 (rate-limited, shared IP) | Available but flaky |
| FRED CSV | HTTP 403 (bot-blocked) | Unreliable without key |
| YouTube oEmbed | HTTP 200 | Title/metadata only, no comments |

---

## 2. Detailed source-by-source assessment

### 2.1 MOVIE LIST (the 10 films)

**Source: The Movie Database (TMDB) API**
- **Access method:** REST API (Python `requests` or `tmdbv3api`).
- **API requirements:** Free API key (v3 key or v4 token); account registration.
- **Cost:** Free (personal/non-commercial use within limits).
- **Historical availability:** Full release history back decades. Excellent for release dates, studio, genre.
- **Known limitations:** "Disney-owned studio" attribution must be mapped manually to TMDB's company/`production_companies` or `homepage`; free tier is generous but has soft rate limits. Release-date fields can differ between "theatrical" and "digital" — must use the theatrical release date field.

**Source: Wikipedia (List of Walt Disney Pictures / Pixar / etc. theatrical films)**
- **Access method:** MediaWiki API (`action=parse` / `opensearch`), no key.
- **API requirements:** None (just a User-Agent header). Verified HTTP 200.
- **Cost:** Free.
- **Historical availability:** Full.
- **Known limitations:** Unstructured wikitext parsing; table formats vary; risk of scrape breakage. Good as a **cross-check** against TMDB, not the primary source.

**Source: OMDb API**
- **Access method:** REST API.
- **API requirements:** Free key (1,000/day trial) or paid ($1/month higher tier).
- **Cost:** Free tier limited.
- **Historical availability:** Good for metadata (genre, release date, imdbRating).
- **Known limitations:** Low free daily quota; no built-in "list by studio over time" endpoint — must query per-title.

**Recommendation for movie list:** Primary = **TMDB** (free key), cross-checked against **Wikipedia**. Do NOT hardcode the 10 films — build a rerunnable query that pulls recent theatrical releases from the seven Disney-owned studios and sorts by release date.

---

### 2.2 STOCK MARKET DATA

**Source: Yahoo Finance (via `yfinance` / chart API)**
- **Access method:** Python `yfinance` library, or direct chart REST endpoint.
- **API requirements:** None. Verified HTTP 200 returning `open/high/low/close/volume` and `adjclose`.
- **Cost:** Free.
- **Historical availability:** Decades of daily data for DIS, ^GSPC, CMCSA, NFLX, WBD. Fully covers 2025-01-01 → present.
- **Known limitations:** `yfinance` is unofficial and can break when Yahoo changes endpoints; adjusted prices can be retroactively revised; occasional missing/dividend quirks. This is the **most reliable free source** for this project.

**Source: Stooq (fallback)**
- **Access method:** CSV download (`stooq.com/q/d/l/`).
- **API requirements:** None.
- **Cost:** Free.
- **Historical availability:** Long.
- **Known limitations:** Returned **HTTP 404 for every symbol** from this host during the probe (possible regional/CDN issue). Treat as unreliable fallback.

**Source: Alpha Vantage**
- **Access method:** REST API.
- **API requirements:** Free key.
- **Cost:** Free tier now ~25 requests/day (was 500) — insufficient for a 5-security daily pull without a key plan.
- **Historical availability:** Full daily history.
- **Known limitations:** Tight free quota; `TIME_SERIES_DAILY` returns adjusted or unadjusted depending on endpoint — document which.

**Recommendation for stocks:** Primary = **Yahoo Finance / yfinance** for DIS, ^GSPC, CMCSA, NFLX, WBD. Record retrieval date. No fabricated prices on non-trading days.

---

### 2.3 SENTIMENT DATA — the critical feasibility question

This is where the project is most at risk. The instructions require **pre-release (−14 days)** and **post-release (+14 days)** audience discussion for 10 films, with real historical coverage.

**Source: Reddit (primary candidate)**
- **Access method:** Reddit OAuth API via `praw` (or raw `.json`).
- **API requirements:** **Free Reddit "script" app** → `client_id`, `client_secret`, plus `user_agent`. Public `.json` was **blocked (HTTP 403)** without OAuth on this machine.
- **Cost:** Free (100 queries/min with OAuth).
- **Historical availability:** **The key limitation.** Reddit's public API returns comments/posts, but `search` and `subreddit/new` are effectively limited to a **recent window** (roughly the last ~1,000 items / ~1 year). For older films (e.g., a release from early/mid 2025), the specific dated discussion posts may **not be retrievable via search**. However, if we target known per-film subreddits and use `search` restricted to a subreddit with `restrict_sr=1` plus date filters, coverage is workable **for recent films**.
- **Known limitations:** (1) No guaranteed full historical recall for older films; (2) search relevance is imperfect; (3) bot-blocking without OAuth (confirmed); (4) deduplication and spam filtering needed; (5) some subreddits are quarantined/private.

**Source: YouTube comments**
- **Access method:** YouTube Data API v3 (`commentThreads`) + key.
- **API requirements:** **Free Google Cloud key**; ~10,000 units/day free quota. Each `commentThreads` call costs 1 unit, so quota is workable but comments are paginated and not fully exhaustible.
- **Cost:** Free tier adequate for a bounded collection.
- **Historical availability:** Comments persist, but the API surfaces top-level + replies for trailer video IDs we identify. Requires knowing the trailer video ID per film.
- **Known limitations:** Quota; must map film → trailer video ID; comments can be numerous and need sampling; API changes over time.

**Source: Public reviews (e.g., IMDb user reviews, Rotten Tomatoes)**
- **IMDb:** datasets are downloadable (free, TSV) — `title.reviews` gives dated reviews. **IMDb Datasets require a free account** and are bulk files, not real-time API. Good historical coverage.
- **Rotten Tomatoes:** no official public API (unofficial scrapers only; ToS grey area). Reviews are dated and per-film — strong signal but scraping-dependent.

**Source: NewsAPI.org (news sentiment, not audience)**
- **Access method:** REST API + free key.
- **Cost:** Free **developer** tier: 100 requests/day, **articles delayed ~24h and limited to ~1 month of history on free tier**. This is a real limitation — free NewsAPI **cannot** retrieve a full year of 2025 articles reliably.
- **Verdict:** Weak for historical sentiment windows; usable only as a supplementary recent signal.

**Feasibility verdict on sentiment:**
- **Fully guaranteed historical coverage for all 10 films: NOT achievable from a single free source.** Reddit search recall and NewsAPI history are the two weak points.
- **Best achievable free combination:**
  1. **Reddit via OAuth** targeting per-film subreddits (best for recent films; partial for older ones), and
  2. **YouTube comments via API** on identified trailers (reliable where trailer IDs are known), and
  3. **IMDb user-review datasets** (dated, historical, free bulk download) as the most reliable *dated* audience-review source across all 10 films.
- If a source cannot return data for a given film's window, that film is **marked as lacking sentiment coverage** — we do **not** impute.

---

## 3. Recommended alternatives where coverage is insufficient

Because guaranteed historical sentiment coverage is the bottleneck, the recommended plan prioritizes **a smaller, fully validated analysis**:

1. **Reduce to the films that actually have retrievable sentiment data.** Rather than force 10 films with partial data, run the full pipeline on the subset (likely 3–5 recent films) with *complete, validated* sentiment, and report the rest as "collected films with insufficient sentiment coverage."
2. **Prefer dated, historical sources (IMDb review datasets, YouTube comments) over search-limited sources (Reddit search, NewsAPI)** for anything older than ~6–12 months.
3. **If the user obtains keys** (Reddit, TMDB, YouTube, and optionally NewsAPI/Alpha Vantage), the pipeline can be expanded to all 10 films.

---

## 4. Cost / key matrix

| Data category | Best free source | Needs key? | Paid needed? |
|---|---|---|---|
| Movie list + dates + genre | TMDB | Free key | No |
| Movie list cross-check | Wikipedia | No | No |
| Stock prices (DIS, ^GSPC, peers) | Yahoo Finance / yfinance | No | No |
| Stock fallback | Stooq / Alpha Vantage | AV needs key | No |
| Audience sentiment (recent films) | Reddit OAuth | Free app | No |
| Audience sentiment (historical) | IMDb datasets / YouTube comments | IMDb free account / Google key | No |
| News sentiment (recent only) | NewsAPI | Free key | Optional paid for history |
| Transformer sentiment model | Hugging Face (e.g. `cardiffnlp/twitter-roberta-base-sentiment-latest` or `distilbert-sst2`) | No | No |

**Bottom line on cost:** The entire project can be executed on **free tiers**, provided the user registers for: a TMDB key, a Reddit app (client id/secret), a Google/YouTube key, and optionally an IMDb dataset download. **No paid subscription is strictly required.** Paid tiers would only relax rate/history limits (NewsAPI history, Alpha Vantage quota).

---

## 5. Constraints that must shape the analysis design

- **Small sample (n = 10 films, or fewer with valid sentiment):** t-tests and regressions will be **underpowered**. The report must foreground confidence intervals and effect sizes, not just p-values, and must state that most results are likely **not significant**.
- **Overlapping event windows:** multiple releases within days/weeks create overlapping CAR windows — document and, where possible, de-overlap or note the overlap.
- **Confounding events:** Disney earnings, box-office reports, macro moves, and other studio releases fall inside event windows. These cannot be fully controlled with n=10.
- **Adjusted prices vs returns:** use adjusted close for returns; handle splits/dividends via yfinance adjustments and verify.
- **No fabrication:** missing sentiment for a film/window = reported as missing, never imputed.

---

## 6. Decision gate before coding

Per the instruction "If API data search fails, skip for now and instead focus on creating a skeleton code":

**Recommended path forward (to confirm with the user):**
1. Build the **full skeleton** with a modular structure so each stage can run once data/keys are available.
2. **Stock data:** can be collected **now, for real** (Yahoo/yfinance works with no key) → this stage can be fully populated and validated today.
3. **Movie list:** collect **now** if the user provides a TMDB key; otherwise scaffold with a documented fetch function.
4. **Sentiment:** scaffold the collectors (Reddit, YouTube, IMDb) and the transformer sentiment pipeline; run them for real once keys are supplied. Until then, mark sentiment tables as empty rather than fabricating.
