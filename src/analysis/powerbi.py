"""Power BI project (.pbip) generator.

Builds a Power BI **project** rather than a binary .pbix. A .pbip is a folder
of text files (JSON / TMDL) that Power BI Desktop opens natively, which makes
it far more reliable to generate programmatically than a .pbix package and
far easier to review in source control.

Project layout produced:

    movie_sentiment/
      movie_sentiment.pbip                # pointer to the report folder
      movie_sentiment.Report/
        definition.pbir                   # report settings + model reference
        definition/
          version.json
          report.json                     # wires the CY24SU10 base theme
          StaticResources/SharedResources/BaseThemes/CY24SU10.json
          pages/pages.json                # pageOrder + active page
          <page>/page.json
          <page>/visuals/<visual>/visual.json
      movie_sentiment.SemanticModel/
        definition.pbism                  # version 4.2 -> TMDL definition/
        definition/
          database.tmdl
          <Table>.tmdl                    # import partition + typed columns
      data/*.csv                          # embedded source data

Each semantic model table is expressed in TMDL (Tabular Model Definition
Language) with an import partition whose Power Query M expression loads the
accompanying CSV, so the project opens and renders without any external
database (data loads on the first Refresh in Power BI Desktop).

Run:  python -m src.analysis.powerbi
"""
from __future__ import annotations

import json
import logging
import shutil
import uuid
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd
from sqlalchemy import text
from sqlalchemy.engine import Engine

from config.settings import DB_PATH, PROCESSED_DIR
from src.database.db import get_engine

logger = logging.getLogger(__name__)

PROJECT_ROOT = PROCESSED_DIR / "movie_sentiment"
PROJECT_NAME = "movie_sentiment"
DATA_DIR_NAME = "data"


# --------------------------------------------------------------------- data
def _df(engine: Engine, sql: str, **params) -> pd.DataFrame:
    with engine.connect() as conn:
        return pd.read_sql(text(sql), conn, params=params)


def build_tables(engine: Engine) -> dict[str, pd.DataFrame]:
    """Load the tables that back the Power BI project."""
    tables: dict[str, pd.DataFrame] = {}

    tables["Movies"] = _df(
        engine,
        """
        SELECT m.movie_id, m.title, m.studio, m.genre,
               m.global_release_date, m.is_re_release,
               COALESCE(SUM(CASE WHEN s.phase='pre_release'
                                 AND s.sentiment_label IN
                                 ('positive','neutral','negative')
                            THEN 1 ELSE 0 END),0) AS pre_posts,
               COALESCE(SUM(CASE WHEN s.phase='post_release'
                                 AND s.sentiment_label IN
                                 ('positive','neutral','negative')
                            THEN 1 ELSE 0 END),0) AS post_posts,
               AVG(CASE WHEN s.phase='pre_release'
                        AND s.sentiment_label IN
                        ('positive','neutral','negative')
                   THEN s.sentiment_score END) AS pre_sentiment,
               AVG(CASE WHEN s.phase='post_release'
                        AND s.sentiment_label IN
                        ('positive','neutral','negative')
                   THEN s.sentiment_score END) AS post_sentiment
        FROM movies m
        LEFT JOIN sentiment_records s ON s.movie_id = m.movie_id
        GROUP BY m.movie_id, m.title, m.studio, m.genre,
                 m.global_release_date, m.is_re_release
        """,
    )

    tables["DailySentiment"] = _df(
        engine,
        """
        SELECT m.title, m.studio, s.date, s.phase, s.n_records,
               s.avg_sentiment_score, s.pct_positive, s.pct_neutral,
               s.pct_negative
        FROM daily_movie_sentiment s
        JOIN movies m ON m.movie_id = s.movie_id
        """,
    )

    tables["SentimentRecords"] = _df(
        engine,
        """
        SELECT m.title, s.platform, s.phase, s.sentiment_label,
               s.sentiment_score, s.collection_status
        FROM sentiment_records s
        JOIN movies m ON m.movie_id = s.movie_id
        WHERE s.sentiment_label IN ('positive','neutral','negative')
        """,
    )

    tables["StockPrices"] = _df(
        engine,
        """
        SELECT ticker, trade_date, close, adj_close, volume
        FROM stock_prices WHERE ticker IN ('DIS','^GSPC')
        """,
    )

    tables["EventWindows"] = _df(
        engine,
        """
        SELECT m.title, m.studio, w.event_date,
               w.pre_start_date, w.pre_end_date,
               w.post_start_date, w.post_end_date,
               w.estimation_start, w.estimation_end
        FROM movie_event_windows w
        JOIN movies m ON m.movie_id = w.movie_id
        """,
    )

    tables["StatisticalResults"] = _df(
        engine,
        """
        SELECT analysis_name, parameter, estimate, p_value,
               ci_lower, ci_upper, n_obs, is_significant, notes
        FROM statistical_results
        """,
    )

    tables["MovieCAR"] = _compute_car_table(engine)
    return tables


def _compute_car_table(engine: Engine) -> pd.DataFrame:
    """Per-movie CAR for the pre/post 14-day windows."""
    from src.analysis.event_study import compute_car, run_event_study
    from src.pipeline import get_price_frame

    dis = get_price_frame(engine, "DIS")
    bench = get_price_frame(engine, "^GSPC")
    cols = ["title", "event_date", "car_pre", "car_post"]
    if dis is None or bench is None:
        return pd.DataFrame(columns=cols)

    with engine.connect() as conn:
        rows = conn.execute(
            text(
                "SELECT m.title, w.event_date FROM movie_event_windows w "
                "JOIN movies m ON m.movie_id = w.movie_id"
            )
        ).fetchall()

    out = []
    for title, event_date in rows:
        try:
            study = run_event_study(title, event_date, dis, bench)
        except Exception as exc:  # noqa: BLE001
            logger.warning("CAR failed for '%s': %s", title, exc)
            continue
        pre = compute_car(study.abnormal_returns.get("pre_14d", []))
        post = compute_car(study.abnormal_returns.get("post_14d", []))
        out.append({"title": title, "event_date": str(event_date),
                    "car_pre": pre, "car_post": post})
    return pd.DataFrame(out, columns=cols)


# --------------------------------------------------------------------- TMDL
# CSV columns land in the model as text; the engine converts them to the
# dataTypes declared here on refresh.
_TMDL_TYPE_MAP = {
    "int64": "int64",
    "float64": "double",
    "bool": "boolean",
    "object": "string",
    "string": "string",
    "datetime64[ns]": "dateTime",
}

# Columns that hold dates even though SQLite/pandas surface them as plain
# strings. Declaring them dateTime lets Power BI build proper date axes.
_DATE_COLUMNS = {
    ("Movies", "global_release_date"),
    ("DailySentiment", "date"),
    ("StockPrices", "trade_date"),
    ("MovieCAR", "event_date"),
    ("EventWindows", "event_date"),
    ("EventWindows", "pre_start_date"),
    ("EventWindows", "pre_end_date"),
    ("EventWindows", "post_start_date"),
    ("EventWindows", "post_end_date"),
    ("EventWindows", "estimation_start"),
    ("EventWindows", "estimation_end"),
}


def _tmdl_summarize_by(dtype: object) -> str:
    """Default aggregation for a column dropped into a chart value well."""
    dtype = str(dtype)
    if dtype == "float64":
        return "average"
    if dtype in ("int64", "boolean"):
        return "sum"
    return "none"


def _write_tmdl_table(path: Path, table_name: str, df: pd.DataFrame,
                      data_dir: Path) -> None:
    """Write one TMDL table definition backed by its CSV.

    Each table gets an import partition whose Power Query M expression reads
    the embedded CSV. The path is written relative to the project root so the
    generated project is portable across machines; the generator bakes in the
    project root as the resolution base. TMDL indentation is tabs.
    """
    lines = [f"table {table_name}"]

    # Import partition: load the embedded CSV from the project data folder.
    # Stored relative to PROJECT_ROOT so the project stays portable; the M
    # expression resolves it against the project root at refresh time.
    csv_name = f"{table_name}.csv"
    try:
        rel_dir = data_dir.resolve().relative_to(PROJECT_ROOT.resolve())
        csv_ref = (rel_dir / csv_name).as_posix()
    except ValueError:
        csv_ref = (data_dir / csv_name).as_posix()
    lines += [
        f"\tpartition {table_name} = m",
        "\t\tmode: import",
        "\t\tsource =",
        "\t\t\tlet",
        "\t\t\t\tProjectRoot = \"" + PROJECT_ROOT.as_posix() + "\",",
        "\t\t\t\tSource = Csv.Document("
        f'File.Contents(ProjectRoot & "/{csv_ref}"), '
        "[Delimiter = \",\", Encoding = 65001, QuoteStyle = QuoteStyle.Csv]),",
        "\t\t\t\tPromoted = Table.PromoteHeaders("
        "Source, [PromoteAllScalars = true])",
        "\t\t\tin",
        "\t\t\t\tPromoted",
    ]

    for col in df.columns:
        dtype = df[col].dtype
        if (table_name, col) in _DATE_COLUMNS:
            data_type = "dateTime"
        else:
            data_type = _TMDL_TYPE_MAP.get(str(dtype), "string")
        lines.append(f"\tcolumn {col}")
        lines.append(f"\t\tdataType: {data_type}")
        lines.append(f"\t\tsourceColumn: {col}")
        lines.append(f"\t\tsummarizeBy: {_tmdl_summarize_by(dtype)}")

    # Row-count measure used by the donut chart (a text column cannot be
    # plotted directly on a chart value axis).
    if table_name == "SentimentRecords":
        lines.append("\tmeasure 'Post Count' = COUNTROWS(SentimentRecords)")
        lines.append("\t\tformatString: #,0")

    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _write_database_tmdl(path: Path, table_names: list[str]) -> None:
    """Write the TMDL database object (matches Microsoft's sample PBIP)."""
    path.write_text(
        "database movie_sentiment\n"
        "\tcompatibilityLevel: 1600\n"
        "\tcompatibilityMode: powerBI\n",
        encoding="utf-8",
    )


def _write_model_tmdl(path: Path, table_names: list[str]) -> None:
    """Write the TMDL model object.

    `ref table` entries sit at root level (column 0), exactly as Microsoft's
    sample PBIP writes them; indented or blank-line-separated refs are
    rejected by this Desktop build's parser.
    """
    lines = [
        "model movie_sentiment",
        "\tculture: en-US",
        "\tdefaultPowerBIDataSourceVersion: powerBI_V3",
        "\tsourceQueryCulture: en-US",
    ]
    for name in table_names:
        lines.append(f"ref table {name}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


# --------------------------------------------------------------------- PBIR
def _new_id() -> str:
    # Desktop materialises page/visual folders from 20-char lowercase hex
    # names; friendly or dashed names can leave the report exploration null.
    return uuid.uuid4().hex[:20]


# Page canvas geometry (pixels) and per-visual layout in a 16x10 grid that
# fills the canvas exactly.
PAGE_WIDTH = 1280
PAGE_HEIGHT = 720
GRID_W = 1280
GRID_H = 720
COLS = 16
ROWS = 10


def _px(col: float, row: float, cols: float, rows: float,
       pad: float = 10.0) -> dict:
    """Convert grid units to a pixel position dict for visualContainer."""
    x = col / COLS * GRID_W
    y = row / ROWS * GRID_H
    w = cols / COLS * GRID_W
    h = rows / ROWS * GRID_H
    return {"x": round(x + pad, 1), "y": round(y + pad, 1), "z": 0,
            "width": round(w - 2 * pad, 1), "height": round(h - 2 * pad, 1)}


def _column_projection(table: str, column: str) -> dict:
    """A Column field projection for a PBIR queryState role."""
    return {
        "queryRef": f"{table}.{column}",
        "nativeQueryRef": column,
        "active": True,
        "field": {
            "Column": {
                "Expression": {"SourceRef": {"Entity": table}},
                "Property": column,
            }
        },
    }


def _measure_projection(table: str, measure: str) -> dict:
    """A Measure field projection for a PBIR queryState role."""
    return {
        "queryRef": f"{table}.{measure}",
        "nativeQueryRef": measure,
        "active": True,
        "field": {
            "Measure": {
                "Expression": {"SourceRef": {"Entity": table}},
                "Property": measure,
            }
        },
    }


def _aggregation_projection(table: str, column: str) -> dict:
    """An Aggregation (sum) of a column for a chart value well."""
    return {
        "queryRef": f"Sum({table}.{column})",
        "nativeQueryRef": column,
        "active": True,
        "field": {
            "Aggregation": {
                "Expression": {
                    "Column": {
                        "Expression": {"SourceRef": {"Entity": table}},
                        "Property": column,
                    }
                },
                "Function": 0,
            }
        },
    }


def _title_object(text: str) -> list[dict]:
    """visualContainerObjects.title entry (PBIR Literal expression shape).

    Kept for reference; visuals are currently written in the minimal shape
    Desktop materialises most reliably, which omits container objects.
    """
    return [{
        "properties": {
            "show": {"expr": {"Literal": {"Value": "true"}}},
            "text": {"expr": {"Literal": {"Value": f"'{text}'"}}},
            "fontColor": {"expr": {"Literal": {"Value": "'#252423'"}}},
            "alignment": {"expr": {"Literal": {"Value": "'center'"}}},
            "background": {"expr": {"Literal": {"Value": "true"}}},
        }
    }]


def _visual_json(
    name: str,
    title: str,
    visual_type: str,
    query_state: dict,
    position: dict,
) -> dict:
    """Build a PBIR visualContainer.json descriptor.

    query_state maps role -> projections (use the helpers above). Titles
    live under visualContainerObjects; data bindings under visual.query.
    """
    # Minimal shape Desktop materialises reliably: name, position and the
    # visual's query bindings only. Extra container objects (titles,
    # backgrounds, filterConfig) can leave the report exploration null on
    # this Desktop build, so they are omitted; titles are not shown.
    return {
        "$schema": "https://developer.microsoft.com/json-schemas/fabric/"
                   "item/report/definition/visualContainer/2.7.0/schema.json",
        "name": name,
        "position": position,
        "visual": {
            "visualType": visual_type,
            "query": {"queryState": query_state},
        },
    }


def _page_json(name: str, display_name: str) -> dict:
    return {
        "$schema": "https://developer.microsoft.com/json-schemas/fabric/"
                   "item/report/definition/page/2.1.0/schema.json",
        "name": name,
        "displayName": display_name,
        "displayOption": "FitToPage",
        "height": PAGE_HEIGHT,
        "width": PAGE_WIDTH,
    }


# --------------------------------------------------------------------- build
# Minimal CY24SU10 base theme (matches what Power BI Desktop ships for the
# default light theme) so report.json's resourcePackages resolves.
_BASE_THEME = {
    "name": "CY24SU10",
    "dataColors": [
        "#118DFF", "#12239E", "#00DBBC", "#4A5AB9", "#BD7B5B",
        "#E044A7", "#744EC2", "#D9B300", "#D64550", "#197278",
    ],
    "background": "FFFFFF",
    "foreground": "252423",
    "tableAccent": "#118DFF",
}


def build_project(engine: Engine | None = None) -> str:
    """Generate the .pbip project and return its path."""
    engine = engine or get_engine(DB_PATH)
    tables = build_tables(engine)
    for name, df in tables.items():
        logger.info("Table %s: %d rows", name, len(df))

    # Fresh project directory.
    if PROJECT_ROOT.exists():
        shutil.rmtree(PROJECT_ROOT)
    report_dir = PROJECT_ROOT / f"{PROJECT_NAME}.Report"
    model_dir = PROJECT_ROOT / f"{PROJECT_NAME}.SemanticModel"
    data_dir = PROJECT_ROOT / DATA_DIR_NAME
    for d in (report_dir, model_dir, data_dir):
        d.mkdir(parents=True)

    # ---- data (CSV, loaded by the semantic model) ----------------------
    for name, df in tables.items():
        df.to_csv(data_dir / f"{name}.csv", index=False)

    # ---- semantic model (TMDL) -----------------------------------------
    # Layout matches a Power BI Desktop project export: database.tmdl
    # (compatibility level), model.tmdl (culture + ordered table refs) and
    # one file per table in tables/.
    tmdl_dir = model_dir / "definition"
    tables_dir = tmdl_dir / "tables"
    tables_dir.mkdir(parents=True)
    for name, df in tables.items():
        _write_tmdl_table(tables_dir / f"{name}.tmdl", name, df, data_dir)
    _write_database_tmdl(tmdl_dir / "database.tmdl", list(tables.keys()))
    _write_model_tmdl(tmdl_dir / "model.tmdl", list(tables.keys()))

    # definition.pbism - required semantic model definition file.
    # Version 4.0 or above allows the TMDL `definition/` folder format
    # (version 1.0 would require TMSL in a model.bim instead).
    (model_dir / "definition.pbism").write_text(
        json.dumps(
            {
                "$schema": "https://developer.microsoft.com/json-schemas/"
                        "fabric/item/semanticModel/definitionProperties/"
                        "1.0.0/schema.json",
                "version": "4.2",
            },
            indent=2,
        ),
        encoding="utf-8",
    )

    # ---- report (PBIR) --------------------------------------------------
    definition = report_dir / "definition"
    pages_root = definition / "pages"
    pages_root.mkdir(parents=True)

    (definition / "version.json").write_text(
        json.dumps({
            "$schema": "https://developer.microsoft.com/json-schemas/fabric/"
                      "item/report/definition/versionMetadata/1.0.0/"
                      "schema.json",
            "version": "2.0.0",
        }, indent=2),
        encoding="utf-8",
    )
    # report.json wires in the built-in CY24SU10 base theme the same way
    # Power BI Desktop does (resourcePackages + themeCollection.baseTheme).
    (definition / "report.json").write_text(
        json.dumps({
            "$schema": "https://developer.microsoft.com/json-schemas/fabric/"
                      "item/report/definition/report/3.2.0/schema.json",
            "themeCollection": {
                "baseTheme": {
                    "name": "CY24SU10",
                    "reportVersionAtImport": {
                        "visual": "1.8.97",
                        "report": "2.0.97",
                        "page": "1.3.97",
                    },
                    "type": "SharedResources",
                }
            },
            "resourcePackages": [
                {
                    "name": "SharedResources",
                    "type": "SharedResources",
                    "items": [
                        {
                            "name": "CY24SU10",
                            "path": "BaseThemes/CY24SU10.json",
                            "type": "BaseTheme",
                        }
                    ],
                }
            ],
            "settings": {
                "useStylableVisualContainerHeader": True,
                "defaultDrillFilterOtherVisuals": True,
                "allowChangeFilterTypes": True,
                "useEnhancedTooltips": True,
            },
        }, indent=2),
        encoding="utf-8",
    )
    # The base theme itself must ship with the report.
    theme_dir = (definition / "StaticResources" / "SharedResources"
                 / "BaseThemes")
    theme_dir.mkdir(parents=True)
    (theme_dir / "CY24SU10.json").write_text(
        json.dumps(_BASE_THEME, indent=2), encoding="utf-8",
    )

    # Page definitions: (display name, [visual descriptors])
    page_specs = _page_definitions(tables)

    pages_index = []
    for ordinal, (page_name, visuals) in enumerate(page_specs):
        page_id = _new_id()
        page_dir = pages_root / page_id
        visuals_dir = page_dir / "visuals"
        visuals_dir.mkdir(parents=True)

        (page_dir / "page.json").write_text(
            json.dumps(_page_json(page_id, page_name), indent=2),
            encoding="utf-8",
        )
        for vis in visuals:
            vis_id = _new_id()
            vis["name"] = vis_id
            vis_dir = visuals_dir / vis_id
            vis_dir.mkdir()
            (vis_dir / "visual.json").write_text(
                json.dumps(vis, indent=2), encoding="utf-8"
            )

        pages_index.append({
            "name": page_id,
            "displayName": page_name,
        })

    (pages_root / "pages.json").write_text(
        json.dumps({
            "$schema": "https://developer.microsoft.com/json-schemas/fabric/"
                      "item/report/definition/pagesMetadata/1.0.0/schema.json",
            "pageOrder": [p["name"] for p in pages_index],
            "activePageName": pages_index[0]["name"],
        }, indent=2),
        encoding="utf-8",
    )

    # definition.pbir - required; links the report to its semantic model.
    # datasetReference.byPath points at the sibling .SemanticModel folder,
    # so Desktop opens the model alongside the report.
    (report_dir / "definition.pbir").write_text(
        json.dumps({
            "$schema": "https://developer.microsoft.com/json-schemas/fabric/"
                      "item/report/definitionProperties/2.0.0/schema.json",
            "version": "4.0",
            "datasetReference": {
                "byPath": {"path": f"../{PROJECT_NAME}.SemanticModel"},
                "byConnection": None,
            },
        }, indent=2),
        encoding="utf-8",
    )

    # .platform identity files (Fabric Git item shape). Desktop uses these
    # to recognise the Report / SemanticModel artifacts inside the project.
    # logicalId must be a full GUID (System.Guid), not a 20-char hex id.
    (report_dir / ".platform").write_text(
        json.dumps({
            "$schema": "https://developer.microsoft.com/json-schemas/fabric/"
                      "gitIntegration/platformProperties/2.0.0/schema.json",
            "metadata": {"type": "Report",
                         "displayName": PROJECT_NAME},
            "config": {"version": "2.0", "logicalId": str(uuid.uuid4())},
        }, indent=2),
        encoding="utf-8",
    )
    (model_dir / ".platform").write_text(
        json.dumps({
            "$schema": "https://developer.microsoft.com/json-schemas/fabric/"
                      "gitIntegration/platformProperties/2.0.0/schema.json",
            "metadata": {"type": "SemanticModel",
                         "displayName": PROJECT_NAME},
            "config": {"version": "2.0", "logicalId": str(uuid.uuid4())},
        }, indent=2),
        encoding="utf-8",
    )

    # ---- .pbip pointer --------------------------------------------------
    # Schema: fabric/pbip/pbipProperties/1.0.0. Required properties are
    # $schema, version and artifacts. `artifacts` is an array whose items may
    # contain ONLY a `report` reference (additionalProperties: false), so the
    # semantic model is linked from definition.pbir instead of here.
    (PROJECT_ROOT / f"{PROJECT_NAME}.pbip").write_text(
        json.dumps({
            "$schema": "https://developer.microsoft.com/json-schemas/fabric/"
                    "pbip/pbipProperties/1.0.0/schema.json",
            "version": "1.0",
            "artifacts": [
                {"report": {"path": f"{PROJECT_NAME}.Report"}}
            ],
            "settings": {"enableAutoRecovery": True},
        }, indent=2),
        encoding="utf-8",
    )

    logger.info("Wrote Power BI project: %s", PROJECT_ROOT)
    return str(PROJECT_ROOT)


def _page_definitions(tables: dict[str, pd.DataFrame]) -> list[tuple[str, list]]:
    """Define the five report pages and their visuals.

    All pages use tableEx visuals with plain Column projections: this is the
    field shape Power BI Desktop materialises reliably for hand-authored
    PBIR (Aggregation projections on chart value wells were not rendering).
    The datasets are small (<= ~1000 rows), so tables are a good fit.
    """
    specs: list[tuple[str, list]] = []

    # 1. Movie Overview
    specs.append((
        "1. Movie Overview",
        [
            _visual_json(
                "overview_table",
                "Movies: studio, release date and sentiment",
                "tableEx",
                {"Values": {"projections": [
                    _column_projection("Movies", c) for c in (
                        "title", "studio", "genre", "global_release_date",
                        "pre_sentiment", "post_sentiment",
                        "pre_posts", "post_posts",
                    )
                ]}},
                _px(0, 0, 16, 10, pad=10),
            ),
        ],
    ))

    # 2. Sentiment Analysis
    specs.append((
        "2. Sentiment Analysis",
        [
            _visual_json(
                "sentiment_by_movie",
                "Mean sentiment by movie (pre vs post)",
                "tableEx",
                {"Values": {"projections": [
                    _column_projection("Movies", "title"),
                    _column_projection("Movies", "pre_sentiment"),
                    _column_projection("Movies", "post_sentiment"),
                ]}},
                _px(0, 0, 8, 5, pad=10),
            ),
            _visual_json(
                "daily_trend",
                "Daily sentiment by movie and phase",
                "tableEx",
                {"Values": {"projections": [
                    _column_projection("DailySentiment", c) for c in (
                        "title", "date", "phase", "n_records",
                        "avg_sentiment_score", "pct_positive",
                        "pct_neutral", "pct_negative",
                    )
                ]}},
                _px(0, 5, 8, 5, pad=10),
            ),
            _visual_json(
                "classification_mix",
                "Sentiment records (raw classified posts)",
                "tableEx",
                {"Values": {"projections": [
                    _column_projection("SentimentRecords", c) for c in (
                        "title", "platform", "phase", "sentiment_label",
                        "sentiment_score",
                    )
                ]}},
                _px(8, 0, 8, 10, pad=10),
            ),
        ],
    ))

    # 3. Stock Performance
    specs.append((
        "3. Stock Performance",
        [
            _visual_json(
                "dis_vs_sp500",
                "DIS vs S&P 500 prices",
                "tableEx",
                {"Values": {"projections": [
                    _column_projection("StockPrices", c) for c in (
                        "ticker", "trade_date", "close", "adj_close",
                        "volume",
                    )
                ]}},
                _px(0, 0, 16, 10, pad=10),
            ),
        ],
    ))

    # 4. Event Study
    specs.append((
        "4. Event Study",
        [
            _visual_json(
                "car_by_movie",
                "Cumulative abnormal return by movie",
                "tableEx",
                {"Values": {"projections": [
                    _column_projection("MovieCAR", c) for c in (
                        "title", "event_date", "car_pre", "car_post",
                    )
                ]}},
                _px(0, 0, 16, 10, pad=10),
            ),
        ],
    ))

    # 5. Overall Findings
    specs.append((
        "5. Overall Findings",
        [
            _visual_json(
                "stat_results",
                "Statistical test results",
                "tableEx",
                {"Values": {"projections": [
                    _column_projection("StatisticalResults", c) for c in (
                        "analysis_name", "parameter", "estimate",
                        "p_value", "ci_lower", "ci_upper", "n_obs",
                        "is_significant",
                    )
                ]}},
                _px(0, 0, 16, 10, pad=10),
            ),
        ],
    ))

    return specs


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    print(build_project())
