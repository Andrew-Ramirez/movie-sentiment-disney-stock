-- =====================================================================
-- Movie & Stock Sentiment Analysis - SQLite schema
-- Structure mirrors a PostgreSQL-friendly design for easy migration.
-- Tables use explicit primary keys; foreign keys are enforced.
-- =====================================================================

PRAGMA foreign_keys = ON;

-- ---------------------------------------------------------------------
-- movies: the eligible Disney-owned theatrical releases under study.
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS movies (
    movie_id            INTEGER PRIMARY KEY AUTOINCREMENT,
    tmdb_id             INTEGER UNIQUE,          -- TMDB identifier (nullable if sourced elsewhere)
    title               TEXT    NOT NULL,
    studio              TEXT    NOT NULL,        -- one of the 7 Disney-owned studios
    genre               TEXT,
    global_release_date TEXT    NOT NULL,        -- ISO-8601 (YYYY-MM-DD)
    "is_re_release"       INTEGER NOT NULL DEFAULT 0,  -- 0 = new release, 1 = re-release
    source_url          TEXT,
    retrieved_at        TEXT    NOT NULL,        -- ISO-8601 timestamp of data retrieval
    UNIQUE (title, studio, global_release_date)
);

-- ---------------------------------------------------------------------
-- sentiment_records: one row per raw discussion item used for sentiment.
-- `collection_status` documents whether real data was actually retrieved,
-- so an empty/failed source is visible and never silently assumed present.
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS sentiment_records (
    record_id           INTEGER PRIMARY KEY AUTOINCREMENT,
    movie_id            INTEGER NOT NULL REFERENCES movies(movie_id) ON DELETE CASCADE,
    platform            TEXT    NOT NULL,        -- 'reddit' | 'youtube' | 'imdb' | 'news'
    phase               TEXT    NOT NULL CHECK (phase IN ('pre_release','post_release')),
    external_id         TEXT,                    -- platform-native post id (dedup key)
    author              TEXT,
    published_at        TEXT,                    -- ISO-8601 timestamp of original post
    text                TEXT,                    -- captured text (or permitted reference)
    sentiment_label     TEXT,                    -- positive | neutral | negative
    prob_positive       REAL,
    prob_neutral        REAL,
    prob_negative       REAL,
    sentiment_score     REAL,                    -- normalized to [-1, +1]
    collection_status   TEXT    NOT NULL DEFAULT 'collected'
                        CHECK (collection_status IN
                          ('collected','source_unavailable','no_data_in_window','skipped')),
    source_url          TEXT,
    retrieved_at        TEXT    NOT NULL,
    UNIQUE (platform, external_id)
);

CREATE INDEX IF NOT EXISTS idx_sentiment_movie ON sentiment_records(movie_id);
CREATE INDEX IF NOT EXISTS idx_sentiment_phase ON sentiment_records(phase);

-- ---------------------------------------------------------------------
-- daily_movie_sentiment: aggregated per movie per calendar day.
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS daily_movie_sentiment (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    movie_id            INTEGER NOT NULL REFERENCES movies(movie_id) ON DELETE CASCADE,
    date                TEXT    NOT NULL,        -- ISO-8601 (YYYY-MM-DD)
    phase               TEXT    NOT NULL CHECK (phase IN ('pre_release','post_release')),
    n_records           INTEGER NOT NULL DEFAULT 0,
    avg_sentiment_score REAL,                    -- mean normalized score [-1,+1]
    pct_positive        REAL,
    pct_neutral         REAL,
    pct_negative        REAL,
    UNIQUE (movie_id, date, phase)
);

-- ---------------------------------------------------------------------
-- stock_prices: daily OHLCV per ticker.
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS stock_prices (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    ticker              TEXT    NOT NULL,
    trade_date          TEXT    NOT NULL,        -- ISO-8601 (YYYY-MM-DD)
    open                REAL,
    high                REAL,
    low                 REAL,
    close               REAL,
    adj_close           REAL,
    volume              INTEGER,
    source              TEXT    NOT NULL,
    retrieved_at        TEXT    NOT NULL,
    UNIQUE (ticker, trade_date)
);

CREATE INDEX IF NOT EXISTS idx_prices_ticker_date ON stock_prices(ticker, trade_date);

-- ---------------------------------------------------------------------
-- daily_stock_returns: computed daily simple returns from adj_close.
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS daily_stock_returns (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    ticker              TEXT    NOT NULL,
    trade_date          TEXT    NOT NULL,
    daily_return        REAL,                    -- (adj_close_t / adj_close_{t-1}) - 1
    market_adjusted_return REAL,                 -- return minus benchmark return
    UNIQUE (ticker, trade_date)
);

-- ---------------------------------------------------------------------
-- movie_event_windows: per movie, the resolved trading-day windows.
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS movie_event_windows (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    movie_id            INTEGER NOT NULL REFERENCES movies(movie_id) ON DELETE CASCADE,
    event_date          TEXT    NOT NULL,        -- global theatrical release date
    pre_start_date      TEXT,                    -- first trading day in pre window
    pre_end_date        TEXT,                    -- last trading day in pre window
    post_start_date     TEXT,
    post_end_date       TEXT,
    estimation_start    TEXT,                    -- market-model estimation window start
    estimation_end      TEXT,
    UNIQUE (movie_id)
);

-- ---------------------------------------------------------------------
-- statistical_results: stored outputs of tests/regressions.
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS statistical_results (
    result_id           INTEGER PRIMARY KEY AUTOINCREMENT,
    analysis_name       TEXT    NOT NULL,        -- e.g. 'event_study_car', 'sentiment_regression'
    movie_id            INTEGER REFERENCES movies(movie_id) ON DELETE CASCADE,
    metric              TEXT,                    -- e.g. 'CAR', 'beta', 'correlation'
    parameter           TEXT,                    -- description of what was tested
    estimate            REAL,
    std_error           REAL,
    t_statistic         REAL,
    p_value             REAL,
    ci_lower            REAL,
    ci_upper            REAL,
    n_obs               INTEGER,
    effect_size         REAL,
    is_significant      INTEGER,                 -- 0/1 at ALPHA_LEVEL
    notes               TEXT,
    computed_at         TEXT    NOT NULL
);
