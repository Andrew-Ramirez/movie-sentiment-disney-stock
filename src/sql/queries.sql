-- Reusable analytical queries.
-- These are provided as named SQL for use by Python (and ad-hoc analysis).
-- Placeholders use :name syntax compatible with SQLAlchemy text().

-- name: sentiment_by_movie_and_date
SELECT m.title, s.date, s.phase, s.avg_sentiment_score, s.n_records,
       s.pct_positive, s.pct_neutral, s.pct_negative
FROM daily_movie_sentiment s
JOIN movies m ON m.movie_id = s.movie_id
ORDER BY m.title, s.date;

-- name: stock_performance_by_date
SELECT ticker, trade_date, close, adj_close, volume
FROM stock_prices
WHERE ticker = :ticker
ORDER BY trade_date;

-- name: stock_performance_in_event_window
-- Returns DIS prices for trading days between two dates.
SELECT trade_date, close, adj_close, volume
FROM stock_prices
WHERE ticker = :ticker
  AND trade_date BETWEEN :start_date AND :end_date
ORDER BY trade_date;

-- name: pre_vs_post_sentiment
-- Compares overall pre vs post sentiment per movie (aggregate view).
SELECT m.title,
       SUM(CASE WHEN s.phase = 'pre_release'  THEN s.n_records ELSE 0 END) AS pre_records,
       SUM(CASE WHEN s.phase = 'pre_release'  THEN s.avg_sentiment_score * s.n_records ELSE 0 END)
         / NULLIF(SUM(CASE WHEN s.phase = 'pre_release' THEN s.n_records ELSE 0 END), 0) AS pre_avg,
       SUM(CASE WHEN s.phase = 'post_release' THEN s.n_records ELSE 0 END) AS post_records,
       SUM(CASE WHEN s.phase = 'post_release' THEN s.avg_sentiment_score * s.n_records ELSE 0 END)
         / NULLIF(SUM(CASE WHEN s.phase = 'post_release' THEN s.n_records ELSE 0 END), 0) AS post_avg
FROM movies m
LEFT JOIN daily_movie_sentiment s ON s.movie_id = m.movie_id
GROUP BY m.movie_id, m.title
ORDER BY m.title;

-- name: statistical_results_view
SELECT analysis_name, movie_id, metric, parameter, estimate, std_error,
       t_statistic, p_value, ci_lower, ci_upper, n_obs, effect_size,
       is_significant, notes
FROM statistical_results
ORDER BY analysis_name, movie_id;

-- name: movies_with_coverage
-- Reports which movies actually have sentiment records (coverage check).
SELECT m.movie_id, m.title, m.studio, m.global_release_date,
       COUNT(s.record_id) AS n_sentiment_records,
       SUM(CASE WHEN s.collection_status = 'collected' THEN 1 ELSE 0 END) AS n_collected
FROM movies m
LEFT JOIN sentiment_records s ON s.movie_id = m.movie_id
GROUP BY m.movie_id, m.title, m.studio, m.global_release_date
ORDER BY m.global_release_date DESC;
