"""Central configuration for the movie-stock-analysis project.

Loads credentials from a `.env` file (if present) and exposes all project-wide
constants in one place. Nothing here fabricates data; it only configures access.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

# --- Paths ---------------------------------------------------------------
PROJECT_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = PROJECT_ROOT / "data"
RAW_DIR = DATA_DIR / "raw"
PROCESSED_DIR = DATA_DIR / "processed"
DB_DIR = PROJECT_ROOT / "database"
DB_PATH = DB_DIR / "movie_stock.db"

for _d in (RAW_DIR, PROCESSED_DIR, DB_DIR):
    _d.mkdir(parents=True, exist_ok=True)

# Load .env from the project root (no-op if missing).
load_dotenv(PROJECT_ROOT / ".env")


def _env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


@dataclass(frozen=True)
class Credentials:
    """API credentials pulled from the environment.

    A credential may be empty; callers are responsible for checking
    availability before attempting a network request (see .is_available).
    """

    tmdb_api_key: str = field(default_factory=lambda: _env("TMDB_API_KEY"))
    reddit_client_id: str = field(default_factory=lambda: _env("REDDIT_CLIENT_ID"))
    reddit_client_secret: str = field(default_factory=lambda: _env("REDDIT_CLIENT_SECRET"))
    reddit_user_agent: str = field(
        default_factory=lambda: _env("REDDIT_USER_AGENT", "movie-stock-analysis/1.0")
    )
    youtube_api_key: str = field(default_factory=lambda: _env("YOUTUBE_API_KEY"))
    newsapi_key: str = field(default_factory=lambda: _env("NEWSAPI_KEY"))
    alpha_vantage_key: str = field(default_factory=lambda: _env("ALPHA_VANTAGE_KEY"))

    def is_available(self, name: str) -> bool:
        """Return True if the named credential is non-empty."""
        return bool(getattr(self, name, ""))


CREDENTIALS = Credentials()


# --- Project analysis constants -----------------------------------------
# The 7 Disney-owned theatrical studios in scope.
DISNEY_STUDIOS: list[str] = [
    "Walt Disney Pictures",
    "Walt Disney Animation Studios",
    "Pixar",
    "Marvel Studios",
    "Lucasfilm",
    "20th Century Studios",
    "Searchlight Pictures",
]

# Number of most-recent eligible films to analyse.
TARGET_MOVIE_COUNT = 10

# Securities to collect. DIS is the subject; ^GSPC is the market benchmark;
# up to 3 industry comparators (max 5 total including DIS and ^GSPC).
SUBJECT_TICKER = "DIS"
BENCHMARK_TICKER = "^GSPC"
COMPARATOR_TICKERS: list[str] = ["CMCSA", "NFLX", "WBD"]
ALL_TICKERS: list[str] = [SUBJECT_TICKER, BENCHMARK_TICKER, *COMPARATOR_TICKERS]

# Stock data window start (per project brief).
STOCK_START_DATE = "2025-01-01"

# Event window definition (calendar days around global theatrical release).
PRE_RELEASE_WINDOW_DAYS = 14
POST_RELEASE_WINDOW_DAYS = 14

# Narrower event windows in trading days: (before, after).
NARROW_WINDOWS: list[tuple[int, int]] = [
    (0, 0),    # event day
    (1, 1),    # +-1 trading day
    (3, 3),    # +-3 trading days
    (5, 5),    # +-5 trading days
]

# Estimation window for the market model (trading days before the event window).
# Chosen to not overlap the widest (5-day) event window.
ESTIMATION_WINDOW_DAYS = 120

# Default significance threshold.
ALPHA_LEVEL = 0.05

# Hugging Face sentiment model (multilingual, robust; falls back if unavailable).
SENTIMENT_MODEL = "cardiffnlp/twitter-roberta-base-sentiment-latest"
