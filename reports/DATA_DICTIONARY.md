# Data Dictionary

All tables live in `database/movie_stock.db` (SQLite; schema in
`database/schema.sql`). Every row carries `retrieved_at` (UTC ISO-8601) so
data vintage is always auditable.

## movies
| Column | Type | Description |
|---|---|---|
| movie_id | INTEGER PK | Autoincrement surrogate key |
| tmdb_id | INTEGER UNIQUE | TMDB identifier (nullable if sourced elsewhere) |
| title | TEXT | Film title |
| studio | TEXT | One of the 7 Disney-owned studios in scope |
| genre | TEXT | Comma-separated genres |
| global_release_date | TEXT | ISO-8601 global theatrical release date |
| is_re_release | INTEGER | 0 = new release, 1 = re-release (heuristic; see collect_movies) |
| source_url | TEXT | Source record URL |
| retrieved_at | TEXT | When this row was collected |

Unique key: (title, studio, global_release_date).

## sentiment_records
| Column | Type | Description |
|---|---|---|
| record_id | INTEGER PK | Surrogate key |
| movie_id | INTEGER FK | → movies.movie_id |
| platform | TEXT | `reddit` \| `youtube` \| `imdb` |
| phase | TEXT | `pre_release` \| `post_release` (kept strictly separate) |
| external_id | TEXT | Platform-native post id; dedup key. Gap rows use `gap::...` |
| author | TEXT | Post author (may be empty) |
| published_at | TEXT | ISO-8601 timestamp of the original post |
| text | TEXT | Captured text (truncated to 4000 chars) |
| sentiment_label | TEXT | `positive` \| `neutral` \| `negative` \| `unclassified` |
| prob_positive / prob_neutral / prob_negative | REAL | Model probabilities (sum to 1) |
| sentiment_score | REAL | Normalized score = P(positive) − P(negative), range [−1, +1]; NULL when unclassified |
| collection_status | TEXT | `collected` \| `source_unavailable` \| `no_data_in_window` \| `skipped` — makes coverage gaps explicit |
| source_url | TEXT | Link to the source post |
| retrieved_at | TEXT | Collection timestamp |

Unique key: (platform, external_id).

## daily_movie_sentiment
| Column | Type | Description |
|---|---|---|
| id | INTEGER PK | Surrogate key |
| movie_id | INTEGER FK | → movies.movie_id |
| date | TEXT | ISO-8601 calendar day |
| phase | TEXT | `pre_release` \| `post_release` |
| n_records | INTEGER | Classified records that day |
| avg_sentiment_score | REAL | Mean normalized score [−1, +1] |
| pct_positive / pct_neutral / pct_negative | REAL | Share of classified records (%) |

Unique key: (movie_id, date, phase). Days with zero records are absent
(not zero-filled).

## stock_prices
| Column | Type | Description |
|---|---|---|
| id | INTEGER PK | Surrogate key |
| ticker | TEXT | DIS, ^GSPC, CMCSA, NFLX, WBD |
| trade_date | TEXT | ISO-8601 trading date (non-trading days absent, not fabricated) |
| open / high / low / close | REAL | Raw OHLC |
| adj_close | REAL | Adjusted close (used for all return calculations) |
| volume | INTEGER | Shares traded |
| source | TEXT | `yahoo_finance` |
| retrieved_at | TEXT | Collection timestamp |

Unique key: (ticker, trade_date).

## daily_stock_returns
| Column | Type | Description |
|---|---|---|
| id | INTEGER PK | Surrogate key |
| ticker | TEXT | Ticker |
| trade_date | TEXT | Trading date |
| daily_return | REAL | (adj_close_t / adj_close_{t−1}) − 1; first trading day is NULL |
| market_adjusted_return | REAL | daily_return − benchmark (^GSPC) daily_return |

Unique key: (ticker, trade_date).

## movie_event_windows
| Column | Type | Description |
|---|---|---|
| id | INTEGER PK | Surrogate key |
| movie_id | INTEGER FK UNIQUE | → movies.movie_id |
| event_date | TEXT | Global theatrical release date |
| pre_start_date / pre_end_date | TEXT | First/last trading day of the 14-day pre window |
| post_start_date / post_end_date | TEXT | First/last trading day of the 14-day post window |
| estimation_start / estimation_end | TEXT | Market-model estimation window (no overlap with event window) |

## statistical_results
| Column | Type | Description |
|---|---|---|
| result_id | INTEGER PK | Surrogate key |
| analysis_name | TEXT | e.g. `h1_pre_sentiment_vs_car`, `pre_window_car_vs_zero` |
| movie_id | INTEGER FK | NULL for cross-movie tests |
| metric | TEXT | e.g. `mean`, `corr_pearson`, `regression_slope` |
| parameter | TEXT | Human-readable description of what was tested |
| estimate / std_error | REAL | Point estimate and standard error |
| t_statistic / p_value | REAL | Test statistic and p-value |
| ci_lower / ci_upper | REAL | 95% confidence interval |
| n_obs | INTEGER | Sample size |
| effect_size | REAL | Cohen's d (t-tests) or r (correlations) |
| is_significant | INTEGER | 1 if p < 0.05 (default α) |
| notes | TEXT | Caveats (small n, causation, model details) |
| computed_at | TEXT | Timestamp |

## Coverage-status semantics (no-fabrication rule)
- `collected`: real posts retrieved, classified, stored.
- `no_data_in_window`: source reachable but no posts inside the ±14-day windows.
- `source_unavailable`: credentials missing, endpoint blocked, or collector error
  (the `note` column of the coverage report explains why).
- A movie with no `collected` rows is **excluded from sentiment-related
  statistical tests** but still appears in the movie list and stock analysis.
