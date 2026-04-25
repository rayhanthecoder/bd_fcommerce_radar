"""
BD-FCommerce Intelligence Radar — Dashboard
=============================================
Fixes in this version:
  - DB error shown with full setup instructions (no silent blank page)
  - @st.cache_resource for engine — connects once, reuses across reruns
  - Background thread writes ONLY to queue.Queue, never to st.* APIs
    (eliminates 'missing ScriptRunContext' warnings)
  - __DONE__ sentinel signals pipeline completion cleanly
  - queue passed as argument to _bg_run (no session_state access from thread)
  - load_data() wrapped in st.spinner with user-friendly empty-state message
  - WebSocketClosedError is Tornado noise — not a real error, ignored
"""

import sys
import os
import subprocess
import threading
import queue as _queue

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

import streamlit as st
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
from sqlalchemy import text

st.set_page_config(
    page_title="BD-FCommerce Radar",
    page_icon="🎯",
    layout="wide",
    initial_sidebar_state="expanded",
)

st.markdown("""
<style>
    .stApp { background-color: #0f1117; }
    .radar-header {
        background: linear-gradient(135deg, #1a1f35 0%, #0d1b2a 100%);
        border: 1px solid #2d3561; border-radius: 16px;
        padding: 28px 36px; margin-bottom: 24px;
    }
    .radar-title { font-size: 2rem; font-weight: 800; color: #e8eaf6; margin: 0; }
    .radar-subtitle { color: #7c83a8; font-size: 0.9rem; margin-top: 4px; }
    [data-testid="metric-container"] {
        background: #1a1f35; border: 1px solid #2d3561;
        border-radius: 12px; padding: 16px !important;
    }
    [data-testid="metric-container"] label {
        color: #7c83a8 !important; font-size: 0.75rem !important;
        text-transform: uppercase; letter-spacing: 0.5px;
    }
    [data-testid="metric-container"] [data-testid="stMetricValue"] {
        color: #e8eaf6 !important; font-size: 1.8rem !important; font-weight: 700 !important;
    }
    .pipeline-box {
        background: linear-gradient(135deg, #1a2744 0%, #0d1b2a 100%);
        border: 1px solid #3d4f8a; border-radius: 14px; padding: 22px 26px; margin-bottom: 20px;
    }
    .pipeline-title { color: #8fa8e8; font-weight: 700; font-size: 1rem; margin-bottom: 12px; }
    .log-box {
        background: #0a0d1a; border: 1px solid #2d3561; border-radius: 8px; padding: 14px;
        font-family: 'Courier New', monospace; font-size: 0.78rem; color: #8fffb0;
        max-height: 240px; overflow-y: auto; white-space: pre-wrap; word-break: break-all;
    }
    .setup-card {
        background: #1a1f35; border: 1px solid #2d3561; border-radius: 12px;
        padding: 24px 28px; margin: 16px 0; color: #c0c8e8; line-height: 1.8;
    }
    .setup-card code {
        background: #0d1117; border-radius: 4px; padding: 2px 7px;
        font-family: 'Courier New', monospace; color: #8fffb0;
    }
    [data-testid="stSidebar"] { background: #0d1117 !important; border-right: 1px solid #2d3561; }
    [data-testid="stSidebar"] h2 { color: #8fa8e8; }
    .stTabs [data-baseweb="tab-list"] { background: #1a1f35; border-radius: 10px; padding: 4px; gap: 4px; }
    .stTabs [data-baseweb="tab"] { border-radius: 8px !important; color: #7c83a8 !important; font-weight: 500; }
    .stTabs [aria-selected="true"] { background: #2d3561 !important; color: #e8eaf6 !important; }
    .stButton button {
        background: linear-gradient(135deg, #534AB7, #3d5bd6) !important;
        color: white !important; border: none !important;
        border-radius: 8px !important; font-weight: 600 !important; padding: 8px 20px !important;
    }
    hr { border-color: #2d3561 !important; }
    .stAlert { border-radius: 10px; }
    .stTextInput input {
        background: #0d1117 !important; border: 1px solid #2d3561 !important;
        border-radius: 8px !important; color: #e8eaf6 !important;
    }
</style>
""", unsafe_allow_html=True)

# ── Header — always visible even when DB is down ──────────
st.markdown("""
<div class="radar-header">
    <div class="radar-title">🎯 BD-FCommerce Intelligence Radar</div>
    <div class="radar-subtitle">বাংলাদেশ F-Commerce · Product Discovery &amp; Market Intelligence</div>
</div>
""", unsafe_allow_html=True)


# ── DB engine — cached for the lifetime of the Streamlit session ──
@st.cache_resource
def _connect():
    """Returns (engine, error_str). engine is None on failure."""
    try:
        from database.models import init_db, get_engine
        init_db()
        return get_engine(), None
    except Exception as exc:
        return None, str(exc)


engine, _db_err = _connect()

if _db_err or engine is None:
    st.error("**ডাটাবেস সংযোগ ব্যর্থ হয়েছে**")
    st.markdown(f"""
<div class="setup-card">
<b>Error:</b> <code>{_db_err}</code><br><br>
<b>ধাপে ধাপে সমাধান:</b><br>
<b>1.</b> PostgreSQL চালু করুন<br>
&nbsp;&nbsp;&nbsp;macOS: <code>brew services start postgresql@14</code><br>
&nbsp;&nbsp;&nbsp;Linux: <code>sudo systemctl start postgresql</code><br><br>
<b>2.</b> <code>.env</code> ফাইলে সঠিক password দিন: <code>DB_PASSWORD=your_password</code><br><br>
<b>3.</b> Database তৈরি করুন:<br>
&nbsp;&nbsp;&nbsp;<code>psql -U postgres -c "CREATE DATABASE fcommerce_radar;"</code><br><br>
<b>4.</b> Schema apply করুন:<br>
&nbsp;&nbsp;&nbsp;<code>psql -U postgres -d fcommerce_radar -f database/schema.sql</code><br><br>
<b>5.</b> Migration চালান:<br>
&nbsp;&nbsp;&nbsp;<code>python migrate_db.py</code><br><br>
তারপর এই page refresh করুন।
</div>
""", unsafe_allow_html=True)
    st.stop()


# ── SQL query ─────────────────────────────────────────────
_MAIN_QUERY = text("""
    SELECT
        p.id                                        AS product_id,
        p.keyword,
        p.created_at::date                          AS run_date,
        p.platform,
        COALESCE(s.validation_score,    0)          AS validation_score,
        s.ad_longevity_score,
        s.intent_score,
        s.price_score,
        s.saturation_score,
        s.review_quality_score,
        COALESCE(s.rto_risk,           'low')       AS rto_risk,
        COALESCE(s.category,           'risky')     AS category,
        s.scored_at,
        m.daraz_avg_price,
        m.daraz_rating,
        m.rokomari_avg_price,
        m.rokomari_rating,
        m.bikroy_listings,
        COUNT(DISTINCT a.id)                        AS fb_ad_count,
        COUNT(DISTINCT ya.id)                       AS yt_ad_count,
        ROUND(AVG(a.days_active), 1)                AS avg_days_active,
        COUNT(DISTINCT c.id)                        AS comment_count,
        ROUND(100.0 * SUM(CASE WHEN c.intent = 'purchase'  THEN 1 ELSE 0 END) / NULLIF(COUNT(c.id),0), 1) AS purchase_pct,
        ROUND(100.0 * SUM(CASE WHEN c.intent = 'negative'  THEN 1 ELSE 0 END) / NULLIF(COUNT(c.id),0), 1) AS negative_pct,
        ROUND(100.0 * SUM(CASE WHEN c.intent = 'curiosity' THEN 1 ELSE 0 END) / NULLIF(COUNT(c.id),0), 1) AS curiosity_pct,
        STRING_AGG(DISTINCT ra.alert_message, ' | ') AS rto_alerts
    FROM products p
    LEFT JOIN scores          s  ON s.product_id  = p.id
    LEFT JOIN market_data     m  ON m.product_id  = p.id
    LEFT JOIN ads             a  ON a.product_id  = p.id
    LEFT JOIN youtube_ads     ya ON ya.product_id = p.id
    LEFT JOIN comments        c  ON c.ad_id       = a.id
    LEFT JOIN review_analysis ra ON ra.product_id = p.id
    GROUP BY
        p.id, p.keyword, p.created_at, p.platform,
        s.validation_score, s.ad_longevity_score, s.intent_score,
        s.price_score, s.saturation_score, s.review_quality_score,
        s.rto_risk, s.category, s.scored_at,
        m.daraz_avg_price, m.daraz_rating,
        m.rokomari_avg_price, m.rokomari_rating, m.bikroy_listings
    ORDER BY s.validation_score DESC NULLS LAST
""")


@st.cache_data(ttl=120)
def load_data() -> pd.DataFrame:
    with engine.connect() as conn:
        return pd.read_sql(_MAIN_QUERY, conn)


# ── Thread-safe pipeline log via queue ────────────────────
for _k, _v in [
    ("log_queue",        _queue.Queue()),
    ("pipeline_log",     ""),
    ("pipeline_running", False),
    ("pipeline_done",    False),
]:
    if _k not in st.session_state:
        st.session_state[_k] = _v


def _drain() -> None:
    """Read all pending lines from queue into session_state. Main thread only."""
    q = st.session_state.log_queue
    lines = []
    while True:
        try:
            line = q.get_nowait()
            if line == "__DONE__":
                st.session_state.pipeline_running = False
                st.session_state.pipeline_done    = True
            else:
                lines.append(line)
        except _queue.Empty:
            break
    if lines:
        st.session_state.pipeline_log += "\n".join(lines) + "\n"


def _bg_run(keyword: str, limit: int, force: bool, youtube: bool,
            q: _queue.Queue) -> None:
    """
    Background thread target.
    queue passed as argument — never reads st.session_state from this thread.
    ONLY writes to queue.Queue — never calls any st.* function.
    This prevents 'missing ScriptRunContext' warnings completely.
    """
    cmd = [sys.executable, "main.py", "--keyword", keyword, "--limit", str(limit)]
    if force:
        cmd.append("--force")
    if youtube:
        cmd.append("--youtube")
    try:
        proc = subprocess.Popen(
            cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, encoding="utf-8", cwd=_ROOT,
        )
        for line in proc.stdout:
            q.put(line.rstrip())
        proc.wait()
        q.put(f"✅ Finished (exit code {proc.returncode})")
    except Exception as exc:
        q.put(f"❌ Error: {exc}")
    finally:
        q.put("__DONE__")   # sentinel — main thread detects this in _drain()


# ── Sidebar ───────────────────────────────────────────────
with st.sidebar:
    st.header("🔍 Filters")
    keyword_search = st.text_input("Keyword search", placeholder="পাঞ্জাবি...")
    categories     = st.multiselect("Category",
        ["launch_worthy", "risky", "saturated"],
        default=["launch_worthy", "risky", "saturated"])
    rto_filter = st.multiselect("RTO Risk",
        ["high", "medium", "low"], default=["high", "medium", "low"])
    min_score = st.slider("Minimum score", 0, 100, 0)
    st.divider()
    if st.button("🔄 Refresh Data"):
        st.cache_data.clear()
        st.rerun()


# ── Pipeline runner ───────────────────────────────────────
st.markdown('<div class="pipeline-box">', unsafe_allow_html=True)
st.markdown('<div class="pipeline-title">🚀 নতুন Product Analyze করুন</div>', unsafe_allow_html=True)

c1, c2, c3, c4, c5 = st.columns([3, 1, 1, 1, 1])
with c1:
    new_kw = st.text_input("kw", placeholder="যেমন: পাঞ্জাবি, স্মার্টওয়াচ...",
                           label_visibility="collapsed", key="kw_input")
with c2:
    p_limit = st.number_input("Limit", 5, 50, 20, label_visibility="collapsed")
with c3:
    p_force = st.checkbox("Force")
with c4:
    p_yt    = st.checkbox("YouTube")
with c5:
    st.markdown("<br>", unsafe_allow_html=True)
    run_btn = st.button("▶ Run", disabled=st.session_state.pipeline_running, use_container_width=True)

if run_btn:
    if not new_kw.strip():
        st.warning("⚠️ Keyword লিখুন")
    else:
        # Clear old log from queue
        while not st.session_state.log_queue.empty():
            try:
                st.session_state.log_queue.get_nowait()
            except _queue.Empty:
                break
        st.session_state.pipeline_log     = f"🔄 Starting: '{new_kw}'...\n"
        st.session_state.pipeline_running = True
        st.session_state.pipeline_done    = False
        threading.Thread(
            target=_bg_run,
            args=(new_kw.strip(), int(p_limit), p_force, p_yt,
                  st.session_state.log_queue),  # ✅ queue argument হিসেবে pass
            daemon=True,
        ).start()

# Drain queue every render pass (main thread only)
_drain()

if st.session_state.pipeline_log:
    st.markdown(f'<div class="log-box">{st.session_state.pipeline_log}</div>',
                unsafe_allow_html=True)

if st.session_state.pipeline_running:
    st.rerun()
elif st.session_state.pipeline_done:
    st.cache_data.clear()
    st.session_state.pipeline_done = False
    st.rerun()

st.markdown('</div>', unsafe_allow_html=True)


# ── Load data ─────────────────────────────────────────────
with st.spinner("ডেটা লোড হচ্ছে…"):
    try:
        df = load_data()
    except Exception as exc:
        st.error(f"Query error: {exc}")
        st.markdown("""
<div class="setup-card">
কোনো ডেটা নেই। উপরে keyword লিখে <b>▶ Run</b> চাপুন।<br>
উদাহরণ: <code>পাঞ্জাবি</code>
</div>""", unsafe_allow_html=True)
        st.stop()

if df.empty:
    st.info("কোনো ডেটা নেই। উপরে keyword লিখে ▶ Run চাপুন।")
    st.stop()

with st.sidebar:
    st.caption(f"📦 {len(df)} keywords in DB")

# ── Filters ───────────────────────────────────────────────
mask = (df["category"].isin(categories) & (df["validation_score"].fillna(0) >= min_score))
if rto_filter:
    mask &= df["rto_risk"].isin(rto_filter)
if keyword_search.strip():
    mask &= df["keyword"].str.contains(keyword_search.strip(), case=False, na=False)
filtered = df[mask].copy()

# ── Metrics ───────────────────────────────────────────────
m1, m2, m3, m4, m5, m6 = st.columns(6)
m1.metric("📦 Keywords",  len(filtered))
m2.metric("✅ Launch",    int((filtered["category"] == "launch_worthy").sum()))
m3.metric("⚠️ Risky",     int((filtered["category"] == "risky").sum()))
m4.metric("🔴 Saturated", int((filtered["category"] == "saturated").sum()))
m5.metric("🚨 High RTO",  int((filtered["rto_risk"]  == "high").sum()))
avg_s = filtered["validation_score"].mean()
m6.metric("⭐ Avg Score", f"{avg_s:.1f}" if pd.notna(avg_s) else "—")
st.divider()

# ── Helpers ───────────────────────────────────────────────
_COLS = {
    "keyword": "Keyword", "validation_score": "Score", "rto_risk": "RTO Risk",
    "fb_ad_count": "FB Ads", "yt_ad_count": "YT Ads", "avg_days_active": "Avg Days",
    "purchase_pct": "Purchase %", "negative_pct": "Negative %",
    "daraz_avg_price": "Daraz ৳", "rokomari_avg_price": "Rokomari ৳",
    "bikroy_listings": "Bikroy", "review_quality_score": "Review Score", "run_date": "Date",
}


def _chart_theme():
    return {
        "plot_bgcolor": "rgba(0,0,0,0)", "paper_bgcolor": "rgba(0,0,0,0)",
        "font": {"color": "#c0c8e8"},
        "xaxis": {"gridcolor": "#2d3561", "linecolor": "#2d3561"},
        "yaxis": {"gridcolor": "#2d3561", "linecolor": "#2d3561"},
    }


def _table(sub: pd.DataFrame, alerts: bool = False) -> None:
    if sub.empty:
        st.info("এই category-তে কোনো product নেই।")
        return
    cols = [c for c in _COLS if c in sub.columns]
    disp = sub[cols].rename(columns=_COLS).copy()
    sty  = disp.style
    if "Score" in disp.columns:
        sty = sty.background_gradient(subset=["Score"], cmap="RdYlGn", vmin=0, vmax=100)
    st.dataframe(sty, use_container_width=True, hide_index=True)
    if alerts and "rto_alerts" in sub.columns:
        for _, r in sub.iterrows():
            if pd.notna(r.get("rto_alerts")) and r["rto_alerts"]:
                st.warning(f"**{r['keyword']}**: {r['rto_alerts']}")


# ── Tabs ──────────────────────────────────────────────────
t1, t2, t3, t4, t5, t6 = st.tabs([
    "✅ Launch Worthy", "⚠️ Risky", "🔴 Saturated", "🚨 RTO Risk", "📈 Trend", "📊 Charts",
])

with t1:
    launch = filtered[filtered["category"] == "launch_worthy"]
    if not launch.empty:
        st.success(f"🎉 {len(launch)} টি launch-worthy product পাওয়া গেছে!")
    if not launch.empty and "avg_days_active" in launch.columns and "bikroy_listings" in launch.columns:
        rising = launch[
            (launch["validation_score"] >= 55)
            & (launch["avg_days_active"].fillna(0).between(14, 45))
            & (launch["bikroy_listings"].fillna(999) < 150)
        ]
        if not rising.empty:
            st.markdown("#### 🌟 Rising Stars")
            st.caption("Score ≥55 · Ads active 14–45 days · Bikroy < 150 listings")
            _table(rising)
            st.divider()
    st.markdown("#### All Launch Worthy")
    _table(launch)

with t2:
    _table(filtered[filtered["category"] == "risky"], alerts=True)

with t3:
    _table(filtered[filtered["category"] == "saturated"])

with t4:
    st.subheader("🚨 High / Medium RTO Risk")
    rto_df = filtered[filtered["rto_risk"].isin(["high", "medium"])]
    if rto_df.empty:
        st.success("✅ কোনো high/medium RTO risk product নেই।")
    else:
        for _, row in rto_df.iterrows():
            icon = "🚨" if row["rto_risk"] == "high" else "⚠️"
            with st.expander(f"{icon} {row['keyword']} — Score: {row.get('validation_score','N/A')}"):
                a, b = st.columns(2)
                a.metric("RTO Risk",     str(row.get("rto_risk","—")).upper())
                a.metric("Review Score", str(row.get("review_quality_score","—")))
                b.metric("Validation",   str(row.get("validation_score","—")))
                b.metric("Negative %",   f"{row.get('negative_pct',0):.1f}%")
                if pd.notna(row.get("rto_alerts")) and row["rto_alerts"]:
                    st.error(row["rto_alerts"])

with t5:
    trend = df.dropna(subset=["run_date","validation_score"]).sort_values("run_date")
    if not trend.empty:
        fig = px.line(trend, x="run_date", y="validation_score", color="keyword",
                      markers=True, title="Score Trend Over Time",
                      color_discrete_sequence=px.colors.qualitative.Vivid)
        fig.update_layout(**_chart_theme(), title_font_color="#e8eaf6")
        st.plotly_chart(fig, use_container_width=True)
    else:
        st.info("Trend data এখনো পাওয়া যায়নি।")

with t6:
    st.subheader("📊 Score Signal Breakdown (Top 10)")
    top10 = filtered.head(10)
    sigs  = [s for s in ["ad_longevity_score","intent_score","price_score",
                          "saturation_score","review_quality_score"] if s in top10.columns]
    if not top10.empty and sigs:
        melt = top10.melt(id_vars=["keyword"], value_vars=sigs, var_name="Signal", value_name="Score")
        fig_b = px.bar(melt, x="keyword", y="Score", color="Signal", barmode="group",
                       color_discrete_map={
                           "ad_longevity_score":"#534AB7","intent_score":"#1D9E75",
                           "price_score":"#BA7517","saturation_score":"#D85A30",
                           "review_quality_score":"#178EBA"})
        fig_b.update_layout(**_chart_theme(), xaxis_tickangle=-30)
        st.plotly_chart(fig_b, use_container_width=True)

    pc, sc = st.columns(2)
    with pc:
        st.subheader("🎯 Intent Distribution")
        if not filtered.empty and "purchase_pct" in filtered.columns:
            ai = {k:v for k,v in {
                "Purchase":  filtered["purchase_pct"].mean(),
                "Curiosity": filtered["curiosity_pct"].mean() if "curiosity_pct" in filtered.columns else 0,
                "Negative":  filtered["negative_pct"].mean()  if "negative_pct"  in filtered.columns else 0,
            }.items() if pd.notna(v) and v > 0}
            if ai:
                fp = px.pie(names=list(ai.keys()), values=list(ai.values()), hole=0.4,
                            color=list(ai.keys()),
                            color_discrete_map={"Purchase":"#1D9E75","Curiosity":"#534AB7","Negative":"#D85A30"})
                fp.update_layout(**_chart_theme())
                st.plotly_chart(fp, use_container_width=True)

    with sc:
        st.subheader("💰 Daraz Price vs Score")
        scd = filtered.dropna(subset=["daraz_avg_price","validation_score"])
        if not scd.empty:
            fs = px.scatter(scd, x="daraz_avg_price", y="validation_score",
                            color="category", symbol="rto_risk", hover_name="keyword",
                            labels={"daraz_avg_price":"Daraz ৳","validation_score":"Score"},
                            color_discrete_map={"launch_worthy":"#1D9E75","risky":"#BA7517","saturated":"#D85A30"})
            fs.update_layout(**_chart_theme())
            st.plotly_chart(fs, use_container_width=True)

    st.subheader("🛒 Marketplace Price Comparison")
    pd_df = filtered.dropna(subset=["daraz_avg_price"]).head(15)
    if not pd_df.empty:
        fp2 = go.Figure()
        fp2.add_trace(go.Bar(name="Daraz", x=pd_df["keyword"], y=pd_df["daraz_avg_price"], marker_color="#534AB7"))
        if "rokomari_avg_price" in pd_df.columns:
            fp2.add_trace(go.Bar(name="Rokomari", x=pd_df["keyword"],
                                 y=pd_df["rokomari_avg_price"].fillna(0), marker_color="#1D9E75"))
        fp2.update_layout(barmode="group", xaxis_tickangle=-30, **_chart_theme())
        st.plotly_chart(fp2, use_container_width=True)

    if "bikroy_listings" in filtered.columns and not filtered["bikroy_listings"].isna().all():
        st.subheader("🔥 Bikroy Saturation")
        bd = filtered.dropna(subset=["bikroy_listings"]).sort_values("bikroy_listings", ascending=False).head(15)
        if not bd.empty:
            fb2 = px.bar(bd, x="keyword", y="bikroy_listings", color="bikroy_listings",
                         color_continuous_scale=["#1D9E75","#BA7517","#D85A30"],
                         labels={"bikroy_listings":"Listings","keyword":"Keyword"})
            fb2.update_layout(**_chart_theme(), xaxis_tickangle=-30, showlegend=False)
            st.plotly_chart(fb2, use_container_width=True)