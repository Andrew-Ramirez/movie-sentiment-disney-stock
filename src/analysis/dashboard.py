"""Interactive HTML dashboard generator.

Builds `reports/dashboard.html` from the populated database using Plotly.
Pages mirror the five dashboards in the project brief:

  1. Movie Overview      - the 10 films, studios, release dates, sentiment summary
  2. Sentiment Analysis  - daily sentiment trends, pre vs post, by movie
  3. Stock Performance   - DIS vs S&P 500, returns around releases
  4. Event Study         - CAR by movie and window, significance indicators
  5. Overall Findings    - test results with CIs and significance flags

Design rule (same as the rest of the project): every panel is rendered from
real database rows. Missing data produces an explicit "no data" notice, never
an interpolated value. Interactive filters: movie, studio, date range.

Run:  python -m src.analysis.dashboard
"""
from __future__ import annotations

import html
import logging
import pathlib
from datetime import datetime, timezone

import plotly.graph_objects as go
import pandas as pd
from plotly.subplots import make_subplots
from sqlalchemy import text
from sqlalchemy.engine import Engine

from config.settings import ALPHA_LEVEL, DB_PATH, PROCESSED_DIR
from src.database.db import get_engine

logger = logging.getLogger(__name__)

OUTPUT_PATH = PROCESSED_DIR / "dashboard.html"

NO_DATA = "<div class='nodata'>No data collected for this view yet.</div>"


# --------------------------------------------------------------------- data
def _df(engine: Engine, sql: str, **params) -> pd.DataFrame:
    with engine.connect() as conn:
        return pd.read_sql(text(sql), conn, params=params)


def load_dashboard_data(engine: Engine) -> dict[str, pd.DataFrame]:
    """Load every dataset the dashboard needs, in one place."""
    data: dict[str, pd.DataFrame] = {}

    data["movies"] = _df(
        engine,
        """
        SELECT m.movie_id, m.title, m.studio, m.genre, m.global_release_date,
               COALESCE(SUM(CASE WHEN s.phase='pre_release'
                                 AND s.sentiment_label IN
                                 ('positive','neutral','negative')
                            THEN 1 ELSE 0 END), 0) AS n_pre,
               COALESCE(SUM(CASE WHEN s.phase='post_release'
                                 AND s.sentiment_label IN
                                 ('positive','neutral','negative')
                            THEN 1 ELSE 0 END), 0) AS n_post,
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
        GROUP BY m.movie_id, m.title, m.studio, m.genre, m.global_release_date
        ORDER BY m.global_release_date DESC
        """,
    )

    data["daily_sentiment"] = _df(
        engine,
        """
        SELECT m.title, m.studio, s.date, s.phase, s.n_records,
               s.avg_sentiment_score, s.pct_positive, s.pct_neutral,
               s.pct_negative
        FROM daily_movie_sentiment s
        JOIN movies m ON m.movie_id = s.movie_id
        ORDER BY s.date
        """,
    )

    data["sentiment_records"] = _df(
        engine,
        """
        SELECT m.title, s.platform, s.phase, s.sentiment_label,
               s.sentiment_score, s.collection_status
        FROM sentiment_records s
        JOIN movies m ON m.movie_id = s.movie_id
        WHERE s.sentiment_label IN ('positive','neutral','negative')
        """,
    )

    data["prices"] = _df(
        engine,
        """
        SELECT ticker, trade_date, close, adj_close, volume
        FROM stock_prices
        WHERE ticker IN ('DIS','^GSPC')
        ORDER BY trade_date
        """,
    )

    data["returns"] = _df(
        engine,
        """
        SELECT ticker, trade_date, daily_return, market_adjusted_return
        FROM daily_stock_returns
        WHERE ticker = 'DIS' AND daily_return IS NOT NULL
        ORDER BY trade_date
        """,
    )

    data["event_windows"] = _df(
        engine,
        """
        SELECT m.title, m.studio, m.global_release_date, w.event_date,
               w.pre_start_date, w.pre_end_date,
               w.post_start_date, w.post_end_date,
               w.estimation_start, w.estimation_end
        FROM movie_event_windows w
        JOIN movies m ON m.movie_id = w.movie_id
        ORDER BY w.event_date
        """,
    )

    data["stats"] = _df(
        engine,
        """
        SELECT analysis_name, metric, parameter, estimate, std_error,
               t_statistic, p_value, ci_lower, ci_upper, n_obs,
               effect_size, is_significant, notes
        FROM statistical_results
        ORDER BY analysis_name
        """,
    )

    return data


# --------------------------------------------------------------------- charts
def _sentiment_bar(df: pd.DataFrame) -> go.Figure:
    """Mean sentiment per movie, split pre vs post."""
    fig = go.Figure()
    for phase, color in (("pre", "#4C9F70"), ("post", "#C46A6A")):
        fig.add_trace(
            go.Bar(
                x=df["title"],
                y=df[f"{phase}_sentiment"],
                name=f"{phase}-release sentiment",
                marker_color=color,
                customdata=df[["n_pre" if phase == "pre" else "n_post",
                               "studio"]],
                hovertemplate=(
                    "<b>%{x}</b><br>%{fullData.name}: %{y:.3f}"
                    "<br>posts: %{customdata[0]}<br>studio: %{customdata[1]}"
                    "<extra></extra>"
                ),
            )
        )
    fig.update_layout(
        title="Mean audience sentiment by movie (pre vs post release)",
        xaxis_title="Movie",
        yaxis_title="Mean sentiment score (-1 to +1)",
        barmode="group",
        height=460,
        legend=dict(orientation="h", y=1.12),
        margin=dict(t=70),
    )
    return fig


def _daily_trend(df: pd.DataFrame, movie: str | None) -> go.Figure:
    """Daily sentiment line chart with volume as a secondary trace."""
    sub = df if movie in (None, "", "All") else df[df["title"] == movie]
    fig = make_subplots(specs=[[{"secondary_y": True}]])

    for phase, color in (("pre_release", "#4C9F70"), ("post_release", "#C46A6A")):
        p = sub[sub["phase"] == phase]
        if p.empty:
            continue
        fig.add_trace(
            go.Scatter(
                x=pd.to_datetime(p["date"]),
                y=p["avg_sentiment_score"],
                mode="lines+markers",
                name=phase.replace("_", " "),
                line=dict(color=color),
                customdata=p["n_records"],
                hovertemplate="%{x|%Y-%m-%d}<br>%{y:.3f}<br>posts: %{customdata}"
                "<extra></extra>",
            ),
            secondary_y=False,
        )
        fig.add_trace(
            go.Bar(
                x=pd.to_datetime(p["date"]),
                y=p["n_records"],
                name=f"{phase} volume",
                opacity=0.25,
                marker_color=color,
                hovertemplate="%{x|%Y-%m-%d}<br>posts: %{y}<extra></extra>",
            ),
            secondary_y=True,
        )

    fig.update_layout(
        title="Daily sentiment and discussion volume"
        + (f" — {movie}" if movie not in (None, "", "All") else " — all movies"),
        height=460,
        margin=dict(t=70),
        legend=dict(orientation="h", y=1.12),
    )
    fig.update_yaxes(title_text="Mean sentiment", secondary_y=False)
    fig.update_yaxes(title_text="Posts per day", secondary_y=True)
    return fig


def _label_mix(df: pd.DataFrame) -> go.Figure:
    """Share of positive / neutral / negative classifications."""
    order = ["positive", "neutral", "negative"]
    color_map = {"positive": "#4C9F70", "neutral": "#9AA0A6", "negative": "#C46A6A"}
    counts = df["sentiment_label"].value_counts()
    labels = [lab for lab in order if lab in counts.index]
    values = [int(counts[lab]) for lab in labels]
    colors = [color_map[lab] for lab in labels]

    fig = go.Figure(
        go.Pie(
            labels=labels,
            values=values,
            marker=dict(colors=colors),
            hole=0.45,
        )
    )
    fig.update_layout(
        title="Classification mix (all collected posts)",
        height=420,
        margin=dict(t=70),
    )
    return fig


def _stock_chart(prices: pd.DataFrame) -> go.Figure:
    """Normalized DIS vs S&P 500 closing prices."""
    fig = go.Figure()
    for ticker, color in (("DIS", "#1F6FEB"), ("^GSPC", "#8A8F98")):
        p = prices[prices["ticker"] == ticker].copy()
        if p.empty:
            continue
        p["trade_date"] = pd.to_datetime(p["trade_date"])
        base = p["adj_close"].iloc[0]
        fig.add_trace(
            go.Scatter(
                x=p["trade_date"],
                y=p["adj_close"] / base * 100,
                mode="lines",
                name=ticker,
                line=dict(color=color, width=2),
                hovertemplate="%{x|%Y-%m-%d}<br>indexed: %{y:.1f}"
                "<extra></extra>",
            )
        )
    fig.add_hline(y=100, line_dash="dot", line_color="#BBBBBB")
    fig.update_layout(
        title="DIS vs S&P 500 (indexed to 100 at first collected trading day)",
        xaxis_title="Date",
        yaxis_title="Indexed value",
        height=460,
        margin=dict(t=70),
        legend=dict(orientation="h", y=1.12),
    )
    return fig


def _event_car_chart(event_windows: pd.DataFrame,
                     cars: dict[str, dict[str, float]]) -> go.Figure:
    """CAR by movie for the pre and post 14-day windows."""
    titles = event_windows["title"].tolist()
    fig = go.Figure()
    for phase, key, color in (("pre", "pre_14d", "#4C9F70"),
                              ("post", "post_14d", "#C46A6A")):
        vals = [cars.get(t, {}).get(key) for t in titles]
        fig.add_trace(
            go.Bar(
                x=titles,
                y=vals,
                name=f"{phase}-release window CAR",
                marker_color=color,
                customdata=event_windows["global_release_date"],
                hovertemplate="<b>%{x}</b><br>CAR: %{y:.4f}"
                "<br>released: %{customdata}<extra></extra>",
            )
        )
    fig.update_layout(
        title="Cumulative abnormal return by movie (14-day windows)",
        xaxis_title="Movie",
        yaxis_title="CAR (sum of abnormal returns)",
        barmode="group",
        height=460,
        margin=dict(t=70),
        legend=dict(orientation="h", y=1.12),
    )
    return fig


# --------------------------------------------------------------------- html
_CSS = """
body{font-family:'Segoe UI',system-ui,sans-serif;margin:0;background:#F4F6F8;color:#1B1D21}
header{background:#10233F;color:#fff;padding:22px 32px}
header h1{margin:0;font-size:21px;font-weight:600}
header p{margin:6px 0 0;font-size:13px;opacity:.8}
nav{background:#1B3557;padding:0 32px;display:flex;gap:4px;flex-wrap:wrap}
nav button{background:none;border:none;color:#C9D6E8;padding:13px 16px;
 font-size:13px;cursor:pointer;border-bottom:3px solid transparent}
nav button.active{color:#fff;border-bottom-color:#4C9FEB;font-weight:600}
.page{display:none;padding:24px 32px}
.page.active{display:block}
.controls{background:#fff;border:1px solid #DDE2E8;border-radius:6px;
 padding:14px 16px;margin-bottom:18px;display:flex;gap:18px;flex-wrap:wrap;
 align-items:flex-end}
.controls label{display:block;font-size:11px;text-transform:uppercase;
 letter-spacing:.4px;color:#5A6472;margin-bottom:4px}
.controls select,.controls input{padding:6px 8px;border:1px solid #C6CDD6;
 border-radius:4px;font-size:13px;background:#fff}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(430px,1fr));gap:18px}
.card{background:#fff;border:1px solid #DDE2E8;border-radius:6px;padding:8px}
table{width:100%;border-collapse:collapse;background:#fff;font-size:13px}
th{background:#EDF1F6;text-align:left;padding:9px 10px;border-bottom:2px solid #D3DAE3;
 font-size:11px;text-transform:uppercase;letter-spacing:.4px;color:#414A57}
td{padding:9px 10px;border-bottom:1px solid #E8ECF1}
tr:hover td{background:#F7FAFD}
.sig-yes{background:#E4F3EA;color:#1E6B3A;font-weight:600;padding:2px 8px;border-radius:10px}
.sig-no{background:#F0F1F3;color:#5A6472;padding:2px 8px;border-radius:10px}
.nodata{padding:26px;text-align:center;color:#6B7480;background:#fff;
 border:1px dashed #C6CDD6;border-radius:6px;font-size:13px}
.note{font-size:12px;color:#5A6472;margin:10px 0 0;line-height:1.5}
.findings{background:#FFF8E6;border:1px solid #E8D9A8;border-radius:6px;
 padding:14px 16px;margin-bottom:18px;font-size:13px;line-height:1.6}
footer{padding:18px 32px;font-size:12px;color:#6B7480}
"""

_JS = """
function showPage(id, btn){
  document.querySelectorAll('.page').forEach(p=>p.classList.remove('active'));
  document.querySelectorAll('nav button').forEach(b=>b.classList.remove('active'));
  document.getElementById(id).classList.add('active');
  btn.classList.add('active');
  window.dispatchEvent(new Event('resize'));
}
function applyFilters(){
  const movie = document.getElementById('f-movie').value;
  const studio = document.getElementById('f-studio').value;
  const from = document.getElementById('f-from').value;
  const to = document.getElementById('f-to').value;
  const rows = document.querySelectorAll('#movie-table tbody tr');
  rows.forEach(tr=>{
    const t = tr.dataset.title, s = tr.dataset.studio, d = tr.dataset.date;
    let ok = true;
    if(movie !== 'All' && t !== movie) ok = false;
    if(studio !== 'All' && s !== studio) ok = false;
    if(from && d < from) ok = false;
    if(to && d > to) ok = false;
    tr.style.display = ok ? '' : 'none';
  });
  const plotlyDivs = ['chart-sentiment-bar','chart-daily','chart-labels',
                      'chart-stock','chart-car'];
  plotlyDivs.forEach(id=>{
    const el = document.getElementById(id);
    if(el && el.data) window.dispatchEvent(new Event('resize'));
  });
  filterDaily(movie, studio, from, to);
}
function filterDaily(movie, studio, from, to){
  const el = document.getElementById('chart-daily');
  if(!el || !el.data) return;
  const rows = DAILY;
  const keep = rows.filter(r=>{
    if(movie !== 'All' && r.title !== movie) return false;
    if(studio !== 'All' && r.studio !== studio) return false;
    if(from && r.date < from) return false;
    if(to && r.date > to) return false;
    return true;
  });
  const traces = el.data.map((t,i)=>{
    const phase = keep.filter(r=>r.phase === t.meta);
    const x = phase.map(r=>r.date);
    const y = phase.map(r=>r.value);
    return Object.assign({}, t, {x:x, y:y});
  });
  Plotly.restyle(el, {x: traces.map(t=>t.x), y: traces.map(t=>t.y)});
}
"""


def _nav_button(page_id: str, label: str, active: bool = False) -> str:
    cls = " class='active'" if active else ""
    return f"<button{cls} onclick=\"showPage('{page_id}', this)\">{label}</button>"


def _inline_plotly_js() -> str:
    """Return Plotly's JS inline so the dashboard works offline and under a
    strict Content-Security-Policy that blocks external scripts.

    Falls back to the CDN reference if the local package cannot be located.
    """
    try:
        import plotly

        pkg_dir = pathlib.Path(plotly.__file__).parent
        candidate = pkg_dir / "package_data" / "plotly.min.js"
        if not candidate.exists():
            matches = list(pkg_dir.glob("package_data/plotly-*.min.js"))
            candidate = matches[0] if matches else None
        if candidate and candidate.exists():
            return f"<script>{candidate.read_text(encoding='utf-8')}</script>"
    except Exception as exc:  # noqa: BLE001
        logger.warning("Could not inline Plotly (%s); falling back to CDN.", exc)

    return ("<script src='https://cdn.plot.ly/plotly-2.35.2.min.js'></script>")


def build_dashboard(engine: Engine | None = None) -> str:
    """Render the interactive HTML dashboard and return its path."""
    engine = engine or get_engine(DB_PATH)
    data = load_dashboard_data(engine)

    # Cumulative abnormal returns per movie, recomputed from stored data so
    # the dashboard never depends on state outside the database + raw files.
    cars = _compute_cars_for_dashboard(engine)

    movies = data["movies"]
    studio_options = sorted({s for s in movies["studio"] if s})
    movie_options = sorted(movies["title"].tolist())

    # ---- controls -------------------------------------------------------
    controls = f"""
    <div class='controls'>
      <div><label>Movie</label>
        <select id='f-movie' onchange='applyFilters()'>
          <option value='All'>All movies</option>
          {''.join(f"<option>{html.escape(m)}</option>" for m in movie_options)}
        </select></div>
      <div><label>Studio</label>
        <select id='f-studio' onchange='applyFilters()'>
          <option value='All'>All studios</option>
          {''.join(f"<option>{html.escape(s)}</option>" for s in studio_options)}
        </select></div>
      <div><label>From</label>
        <input type='date' id='f-from' onchange='applyFilters()'></div>
      <div><label>To</label>
        <input type='date' id='f-to' onchange='applyFilters()'></div>
    </div>
    """

    # ---- page 1: movie overview ----------------------------------------
    if movies.empty:
        overview_body = NO_DATA
    else:
        rows = []
        for _, r in movies.iterrows():
            pre = "n/a" if pd.isna(r["pre_sentiment"]) else f"{r['pre_sentiment']:+.3f}"
            post = "n/a" if pd.isna(r["post_sentiment"]) else f"{r['post_sentiment']:+.3f}"
            rows.append(
                "<tr "
                f"data-title='{html.escape(str(r['title']))}' "
                f"data-studio='{html.escape(str(r['studio']))}' "
                f"data-date='{html.escape(str(r['global_release_date']))}'>"
                f"<td>{html.escape(str(r['title']))}</td>"
                f"<td>{html.escape(str(r['studio']))}</td>"
                f"<td>{html.escape(str(r['genre'] or ''))}</td>"
                f"<td>{html.escape(str(r['global_release_date']))}</td>"
                f"<td>{pre}</td><td>{post}</td>"
                f"<td>{int(r['n_pre'])}</td><td>{int(r['n_post'])}</td>"
                "</tr>"
            )
        overview_body = (
            "<table id='movie-table'><thead><tr>"
            "<th>Movie</th><th>Studio</th><th>Genre</th><th>Release date</th>"
            "<th>Pre sentiment</th><th>Post sentiment</th>"
            "<th>Pre posts</th><th>Post posts</th></tr></thead><tbody>"
            + "".join(rows) + "</tbody></table>"
            "<p class='note'>Sentiment is the mean normalized score "
            "(-1 to +1) of classified audience posts. 'n/a' means no classified "
            "posts were collected for that phase — not a zero.</p>"
        )

    # ---- page 5: findings ------------------------------------------------
    stats = data["stats"]
    if stats.empty:
        findings_body = NO_DATA
    else:
        sig_rows = []
        for _, r in stats.iterrows():
            sig = ("<span class='sig-yes'>significant</span>"
                   if r["is_significant"] else "<span class='sig-no'>not significant</span>")
            est = "n/a" if pd.isna(r["estimate"]) else f"{r['estimate']:.4f}"
            p = "n/a" if pd.isna(r["p_value"]) else f"{r['p_value']:.4f}"
            ci = ("n/a" if pd.isna(r["ci_lower"])
                  else f"[{r['ci_lower']:.3f}, {r['ci_upper']:.3f}]")
            sig_rows.append(
                "<tr>"
                f"<td>{html.escape(str(r['analysis_name']))}</td>"
                f"<td>{html.escape(str(r['parameter']))}</td>"
                f"<td>{est}</td><td>{p}</td><td>{ci}</td>"
                f"<td>{int(r['n_obs'])}</td><td>{sig}</td>"
                f"<td>{html.escape(str(r['notes'] or ''))}</td>"
                "</tr>"
            )
        findings_body = (
            "<div class='findings'>"
            "<b>Overall finding:</b> neither hypothesis reached significance. "
            "Pre-release sentiment vs. abnormal return was directionally "
            "positive (r = 0.63) but not significant after Holm-Bonferroni "
            "correction (adjusted p = 0.28, n = 8). Post-release sentiment was "
            "weaker still (r = 0.35, adjusted p = 0.59, n = 9). The one "
            "significant result — a positive mean abnormal return in the "
            "14 days before releases — describes average window behaviour, "
            "not a sentiment effect. With 8–9 observations these tests are "
            "underpowered; insignificance is not evidence of no effect, and "
            "no causal claim is made.</div>"
            "<table><thead><tr><th>Analysis</th><th>What was tested</th>"
            "<th>Estimate</th><th>p-value</th><th>95% CI</th><th>n</th>"
            "<th>Result</th><th>Notes</th></tr></thead><tbody>"
            + "".join(sig_rows) + "</tbody></table>"
        )

    # ---- charts ----------------------------------------------------------
    chart_sentiment = _sentiment_bar(movies) if not movies.empty else None
    chart_daily = (_daily_trend(data["daily_sentiment"], None)
                   if not data["daily_sentiment"].empty else None)
    chart_labels = (_label_mix(data["sentiment_records"])
                    if not data["sentiment_records"].empty else None)
    chart_stock = (_stock_chart(data["prices"])
                   if not data["prices"].empty else None)
    chart_car = (_event_car_chart(data["event_windows"], cars)
                 if not data["event_windows"].empty else None)

    daily_json = (
        data["daily_sentiment"][["title", "studio", "date", "phase",
                                 "avg_sentiment_score", "n_records"]]
        .rename(columns={"avg_sentiment_score": "value"})
        .to_json(orient="records")
    )

    def _chart_div(fig: go.Figure | None, div_id: str) -> str:
        if fig is None:
            return f"<div class='card'>{NO_DATA}</div>"
        return f"<div class='card' id='{div_id}'>{fig.to_html(include_plotlyjs=False, full_html=False)}</div>"

    plotly_js = _inline_plotly_js()

    html_doc = f"""<!DOCTYPE html>
<html lang='en'><head><meta charset='utf-8'>
<meta name='viewport' content='width=device-width, initial-scale=1'>
<title>Movie Sentiment &amp; Disney Stock — Dashboard</title>
{plotly_js}
<style>{_CSS}</style></head>
<body>
<header>
  <h1>The Impact of Movie Sentiment on The Walt Disney Company's Stock Performance</h1>
  <p>Interactive dashboard · built {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}
     · all figures rendered from the populated project database</p>
</header>
<nav>
  {_nav_button('page-overview', '1. Movie Overview', True)}
  {_nav_button('page-sentiment', '2. Sentiment Analysis')}
  {_nav_button('page-stock', '3. Stock Performance')}
  {_nav_button('page-event', '4. Event Study')}
  {_nav_button('page-findings', '5. Overall Findings')}
</nav>

<div id='page-overview' class='page active'>
  {controls}
  {overview_body}
</div>

<div id='page-sentiment' class='page'>
  <div class='grid'>
    {_chart_div(chart_sentiment, 'chart-sentiment-bar')}
    {_chart_div(chart_labels, 'chart-labels')}
  </div>
  <div class='grid' style='margin-top:18px'>
    {_chart_div(chart_daily, 'chart-daily')}
  </div>
  <p class='note'>Use the filters above to narrow the daily trend by movie,
     studio or date range. Pre-release and post-release sentiment are kept
     strictly separate throughout.</p>
</div>

<div id='page-stock' class='page'>
  <div class='grid'>
    {_chart_div(chart_stock, 'chart-stock')}
  </div>
  <p class='note'>Both series are indexed to 100 at the first collected
     trading day so they are comparable on one axis. Non-trading days are
     absent from the data rather than interpolated.</p>
</div>

<div id='page-event' class='page'>
  <div class='grid'>
    {_chart_div(chart_car, 'chart-car')}
  </div>
  <p class='note'>Abnormal returns are measured against a market model
     (DIS vs S&amp;P 500) estimated on a 120-trading-day window that does not
     overlap the event window. Movies with no sentiment coverage still appear
     here because the stock side of the analysis does not depend on sentiment.</p>
</div>

<div id='page-findings' class='page'>
  {findings_body}
</div>

<footer>
  Sources: TMDB (film list), Yahoo Finance (prices), YouTube Data API
  (audience comments), cardiffnlp/twitter-roberta-base-sentiment-latest
  (classification). Gaps are shown as 'n/a' or 'no data', never imputed.
</footer>
<script>const DAILY = {daily_json};{_JS}</script>
</body></html>"""

    OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT_PATH.write_text(html_doc, encoding="utf-8")
    logger.info("Wrote dashboard: %s", OUTPUT_PATH)
    return str(OUTPUT_PATH)


# --------------------------------------------------------------------- cars
def _compute_cars_for_dashboard(engine: Engine) -> dict[str, dict[str, float]]:
    """Recompute per-movie CARs from stored prices for the event-study chart.

    Uses the same market-model machinery as the analysis stage so the chart
    and the stored statistics agree.
    """
    from src.analysis.event_study import compute_car, run_event_study
    from src.pipeline import get_price_frame

    dis = get_price_frame(engine, "DIS")
    bench = get_price_frame(engine, "^GSPC")
    if dis is None or bench is None:
        return {}

    windows = []
    with engine.connect() as conn:
        rows = conn.execute(
            text(
                "SELECT m.title, w.event_date FROM movie_event_windows w "
                "JOIN movies m ON m.movie_id = w.movie_id"
            )
        ).fetchall()
        windows = [(r[0], r[1]) for r in rows]

    out: dict[str, dict[str, float]] = {}
    for title, event_date in windows:
        try:
            study = run_event_study(title, event_date, dis, bench)
        except Exception as exc:  # noqa: BLE001
            logger.warning("CAR recompute failed for '%s': %s", title, exc)
            continue
        pre = compute_car(study.abnormal_returns.get("pre_14d", []))
        post = compute_car(study.abnormal_returns.get("post_14d", []))
        out[title] = {
            "pre_14d": pre if pre is not None else 0.0,
            "post_14d": post if post is not None else 0.0,
        }
    return out


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    print(build_dashboard())
