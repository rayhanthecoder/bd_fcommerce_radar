"""
BD-FCommerce Intelligence Radar — Professional Dashboard
==========================================================
Replaces Streamlit with a proper production-grade web UI.
Served via FastAPI. Reads from the same PostgreSQL database.

Run:
    pip install fastapi uvicorn
    python dashboard/server.py
Then open: http://localhost:8000
"""

import os
import sys
import json
import asyncio
import subprocess
from datetime import datetime
from typing import Optional

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text

from database.models import init_db, get_engine

app = FastAPI(title="BD-FCommerce Radar")
init_db()


# ── Data endpoint ─────────────────────────────────────────
@app.get("/api/data")
def get_data():
    engine = get_engine()
    query  = text("""
        SELECT
            p.id AS product_id, p.keyword,
            p.created_at::date AS run_date, p.platform,
            COALESCE(s.validation_score, 0)     AS validation_score,
            COALESCE(s.ad_longevity_score, 0)   AS ad_longevity_score,
            COALESCE(s.intent_score, 0)         AS intent_score,
            COALESCE(s.price_score, 0)          AS price_score,
            COALESCE(s.saturation_score, 0)     AS saturation_score,
            COALESCE(s.review_quality_score, 0) AS review_quality_score,
            COALESCE(s.rto_risk, 'low')         AS rto_risk,
            COALESCE(s.category, 'risky')       AS category,
            COALESCE(m.daraz_avg_price, 0)      AS daraz_avg_price,
            COALESCE(m.daraz_rating, 0)         AS daraz_rating,
            COALESCE(m.rokomari_avg_price, 0)   AS rokomari_avg_price,
            COALESCE(m.bikroy_listings, 0)      AS bikroy_listings,
            COUNT(DISTINCT a.id)                AS fb_ad_count,
            COUNT(DISTINCT ya.id)               AS yt_ad_count,
            COALESCE(ROUND(AVG(a.days_active), 1), 0) AS avg_days_active,
            COUNT(DISTINCT c.id)                AS comment_count,
            COALESCE(ROUND(100.0 * SUM(CASE WHEN c.intent='purchase'  THEN 1 ELSE 0 END) / NULLIF(COUNT(c.id),0),1),0) AS purchase_pct,
            COALESCE(ROUND(100.0 * SUM(CASE WHEN c.intent='negative'  THEN 1 ELSE 0 END) / NULLIF(COUNT(c.id),0),1),0) AS negative_pct,
            COALESCE(ROUND(100.0 * SUM(CASE WHEN c.intent='curiosity' THEN 1 ELSE 0 END) / NULLIF(COUNT(c.id),0),1),0) AS curiosity_pct,
            STRING_AGG(DISTINCT ra.alert_message, ' | ') AS rto_alerts
        FROM products p
        LEFT JOIN scores          s  ON s.product_id  = p.id
        LEFT JOIN market_data     m  ON m.product_id  = p.id
        LEFT JOIN ads             a  ON a.product_id  = p.id
        LEFT JOIN youtube_ads     ya ON ya.product_id = p.id
        LEFT JOIN comments        c  ON c.ad_id       = a.id
        LEFT JOIN review_analysis ra ON ra.product_id = p.id
        GROUP BY p.id, p.keyword, p.created_at, p.platform,
            s.validation_score, s.ad_longevity_score, s.intent_score,
            s.price_score, s.saturation_score, s.review_quality_score,
            s.rto_risk, s.category, s.scored_at,
            m.daraz_avg_price, m.daraz_rating, m.rokomari_avg_price,
            m.rokomari_rating, m.bikroy_listings
        ORDER BY s.validation_score DESC NULLS LAST
    """)
    with engine.connect() as conn:
        rows   = conn.execute(query).mappings().all()
        result = [dict(r) for r in rows]
        for r in result:
            for k, v in r.items():
                if hasattr(v, 'isoformat'):
                    r[k] = v.isoformat()
                elif v is None:
                    r[k] = 0
        return result


# ── WebSocket pipeline runner ─────────────────────────────
@app.websocket("/ws/pipeline")
async def pipeline_ws(ws: WebSocket):
    await ws.accept()
    try:
        data    = await ws.receive_json()
        keyword = data.get("keyword", "")
        limit   = int(data.get("limit", 20))
        force   = bool(data.get("force", False))
        youtube = bool(data.get("youtube", False))

        if not keyword:
            await ws.send_json({"type": "error", "msg": "Keyword required"})
            return

        cmd = [sys.executable, "main.py", "--keyword", keyword, "--limit", str(limit)]
        if force:   cmd.append("--force")
        if youtube: cmd.append("--youtube")

        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
            cwd=_ROOT,
        )
        async for line in proc.stdout:
            text_line = line.decode("utf-8", errors="replace").rstrip()
            await ws.send_json({"type": "log", "msg": text_line})

        await proc.wait()
        await ws.send_json({"type": "done", "code": proc.returncode})
    except WebSocketDisconnect:
        pass
    except Exception as e:
        try:
            await ws.send_json({"type": "error", "msg": str(e)})
        except Exception:
            pass


# ── Main HTML ─────────────────────────────────────────────
@app.get("/", response_class=HTMLResponse)
def index():
    return HTML_PAGE


HTML_PAGE = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>BD-FCommerce Intelligence Radar</title>
<link rel="preconnect" href="https://fonts.googleapis.com">
<link href="https://fonts.googleapis.com/css2?family=Space+Mono:wght@400;700&family=Syne:wght@400;600;700;800&family=DM+Sans:wght@300;400;500&display=swap" rel="stylesheet">
<script src="https://cdn.jsdelivr.net/npm/chart.js@4.4.0/dist/chart.umd.min.js"></script>
<style>
*, *::before, *::after { box-sizing: border-box; margin: 0; padding: 0; }

:root {
  --bg:        #060810;
  --bg2:       #0c0f1a;
  --bg3:       #111525;
  --bg4:       #161b2e;
  --border:    rgba(99,120,255,0.12);
  --border2:   rgba(99,120,255,0.22);
  --cyan:      #00d4ff;
  --cyan2:     #0099cc;
  --amber:     #f5a623;
  --red:       #ff3b5c;
  --green:     #00e87a;
  --purple:    #7c6fff;
  --text:      #e8ecff;
  --text2:     #7a85b0;
  --text3:     #3d4570;
  --mono:      'Space Mono', monospace;
  --display:   'Syne', sans-serif;
  --body:      'DM Sans', sans-serif;
}

html { scroll-behavior: smooth; }

body {
  background: var(--bg);
  color: var(--text);
  font-family: var(--body);
  min-height: 100vh;
  overflow-x: hidden;
}

/* ── Scan-line overlay ── */
body::before {
  content: '';
  position: fixed; inset: 0;
  background: repeating-linear-gradient(
    0deg, transparent, transparent 2px,
    rgba(0,212,255,0.012) 2px, rgba(0,212,255,0.012) 4px
  );
  pointer-events: none;
  z-index: 0;
}

/* ── Noise grain ── */
body::after {
  content: '';
  position: fixed; inset: 0;
  background-image: url("data:image/svg+xml,%3Csvg viewBox='0 0 256 256' xmlns='http://www.w3.org/2000/svg'%3E%3Cfilter id='noise'%3E%3CfeTurbulence type='fractalNoise' baseFrequency='0.9' numOctaves='4' stitchTiles='stitch'/%3E%3C/filter%3E%3Crect width='100%25' height='100%25' filter='url(%23noise)' opacity='0.03'/%3E%3C/svg%3E");
  pointer-events: none;
  z-index: 0;
  opacity: .4;
}

/* ── Layout ── */
.shell { position: relative; z-index: 1; display: flex; min-height: 100vh; }

/* ── Sidebar ── */
.sidebar {
  width: 260px; flex-shrink: 0;
  background: var(--bg2);
  border-right: 1px solid var(--border);
  display: flex; flex-direction: column;
  position: sticky; top: 0; height: 100vh;
  overflow-y: auto;
}

.logo {
  padding: 28px 24px 20px;
  border-bottom: 1px solid var(--border);
}
.logo-mark {
  display: flex; align-items: center; gap: 10px;
  margin-bottom: 6px;
}
.logo-icon {
  width: 32px; height: 32px;
  background: linear-gradient(135deg, var(--cyan), var(--purple));
  border-radius: 8px;
  display: flex; align-items: center; justify-content: center;
  font-size: 16px;
  box-shadow: 0 0 20px rgba(0,212,255,0.3);
}
.logo-name {
  font-family: var(--display);
  font-weight: 800; font-size: 15px;
  letter-spacing: -0.3px;
  line-height: 1.1;
}
.logo-name span { color: var(--cyan); }
.logo-sub {
  font-size: 10px; color: var(--text3);
  font-family: var(--mono);
  letter-spacing: 1px; text-transform: uppercase;
}

.nav { padding: 16px 12px; flex: 1; }
.nav-label {
  font-size: 9px; font-family: var(--mono);
  color: var(--text3); letter-spacing: 2px;
  text-transform: uppercase;
  padding: 0 12px; margin: 20px 0 8px;
}
.nav-label:first-child { margin-top: 0; }

.nav-item {
  display: flex; align-items: center; gap: 10px;
  padding: 9px 12px; border-radius: 8px;
  cursor: pointer; transition: all .2s;
  font-size: 13px; color: var(--text2);
  font-weight: 500; margin-bottom: 2px;
  border: 1px solid transparent;
}
.nav-item:hover { background: var(--bg3); color: var(--text); }
.nav-item.active {
  background: rgba(0,212,255,0.08);
  border-color: rgba(0,212,255,0.2);
  color: var(--cyan);
}
.nav-item .icon { width: 16px; text-align: center; font-size: 14px; opacity: .8; }
.nav-badge {
  margin-left: auto;
  background: rgba(0,212,255,0.15);
  color: var(--cyan);
  font-family: var(--mono);
  font-size: 10px;
  padding: 2px 7px; border-radius: 20px;
}
.nav-badge.red { background: rgba(255,59,92,0.15); color: var(--red); }
.nav-badge.green { background: rgba(0,232,122,0.15); color: var(--green); }
.nav-badge.amber { background: rgba(245,166,35,0.15); color: var(--amber); }

.sidebar-footer {
  padding: 16px; border-top: 1px solid var(--border);
  font-family: var(--mono); font-size: 10px; color: var(--text3);
}
.status-dot {
  display: inline-block; width: 6px; height: 6px;
  background: var(--green); border-radius: 50%;
  margin-right: 6px;
  box-shadow: 0 0 6px var(--green);
  animation: pulse-dot 2s infinite;
}
@keyframes pulse-dot {
  0%, 100% { opacity: 1; }
  50% { opacity: .4; }
}

/* ── Main content ── */
.main { flex: 1; display: flex; flex-direction: column; min-width: 0; }

/* ── Topbar ── */
.topbar {
  height: 60px; padding: 0 32px;
  display: flex; align-items: center; gap: 16px;
  border-bottom: 1px solid var(--border);
  background: rgba(6,8,16,0.8);
  backdrop-filter: blur(12px);
  position: sticky; top: 0; z-index: 10;
}
.topbar-title {
  font-family: var(--display);
  font-weight: 700; font-size: 15px;
  letter-spacing: -0.2px;
}
.topbar-spacer { flex: 1; }
.topbar-time {
  font-family: var(--mono); font-size: 11px;
  color: var(--text3);
}

.search-wrap {
  display: flex; align-items: center;
  background: var(--bg3); border: 1px solid var(--border);
  border-radius: 8px; padding: 0 12px; gap: 8px;
  height: 36px; width: 220px;
  transition: border-color .2s;
}
.search-wrap:focus-within { border-color: var(--cyan2); }
.search-wrap input {
  background: none; border: none; outline: none;
  color: var(--text); font-family: var(--body);
  font-size: 13px; width: 100%;
}
.search-wrap input::placeholder { color: var(--text3); }
.search-icon { color: var(--text3); font-size: 13px; }

/* ── Content area ── */
.content { padding: 28px 32px; flex: 1; }

/* ── Section titles ── */
.section-header {
  display: flex; align-items: baseline; gap: 12px;
  margin-bottom: 20px;
}
.section-title {
  font-family: var(--display);
  font-weight: 700; font-size: 18px;
  letter-spacing: -0.3px;
}
.section-tag {
  font-family: var(--mono); font-size: 10px;
  color: var(--text3); letter-spacing: 1.5px;
  text-transform: uppercase;
}

/* ── KPI cards ── */
.kpi-grid {
  display: grid;
  grid-template-columns: repeat(6, 1fr);
  gap: 14px; margin-bottom: 28px;
}
.kpi-card {
  background: var(--bg2);
  border: 1px solid var(--border);
  border-radius: 12px; padding: 18px 16px;
  position: relative; overflow: hidden;
  transition: border-color .2s, transform .2s;
}
.kpi-card:hover { border-color: var(--border2); transform: translateY(-1px); }
.kpi-card::before {
  content: '';
  position: absolute; top: 0; left: 0; right: 0; height: 2px;
  background: var(--accent, var(--cyan));
  opacity: .6;
}
.kpi-label {
  font-family: var(--mono); font-size: 9px;
  color: var(--text3); letter-spacing: 1.5px;
  text-transform: uppercase; margin-bottom: 10px;
}
.kpi-value {
  font-family: var(--display);
  font-weight: 800; font-size: 28px;
  line-height: 1; letter-spacing: -1px;
  color: var(--accent, var(--text));
}
.kpi-sub {
  font-size: 11px; color: var(--text3); margin-top: 6px;
}

/* ── Tab bar ── */
.tab-bar {
  display: flex; gap: 2px;
  background: var(--bg2); border: 1px solid var(--border);
  border-radius: 10px; padding: 4px;
  margin-bottom: 24px; width: fit-content;
}
.tab {
  padding: 7px 18px; border-radius: 7px;
  font-size: 12px; font-weight: 600;
  cursor: pointer; transition: all .15s;
  color: var(--text3); white-space: nowrap;
  font-family: var(--body);
}
.tab:hover { color: var(--text); }
.tab.active {
  background: var(--bg4);
  color: var(--text);
  box-shadow: 0 1px 3px rgba(0,0,0,.4);
}

/* ── Table ── */
.table-wrap {
  background: var(--bg2); border: 1px solid var(--border);
  border-radius: 14px; overflow: hidden;
}
.table-header-row {
  padding: 14px 20px;
  border-bottom: 1px solid var(--border);
  display: flex; align-items: center; gap: 12px;
}
.table-count {
  font-family: var(--mono); font-size: 11px; color: var(--text3);
  margin-left: auto;
}

table { width: 100%; border-collapse: collapse; }
thead tr {
  border-bottom: 1px solid var(--border);
}
thead th {
  padding: 10px 16px; text-align: left;
  font-family: var(--mono); font-size: 9px;
  color: var(--text3); letter-spacing: 1.5px;
  text-transform: uppercase; font-weight: 400;
  white-space: nowrap;
}
tbody tr {
  border-bottom: 1px solid rgba(99,120,255,0.06);
  transition: background .15s;
  cursor: pointer;
}
tbody tr:last-child { border-bottom: none; }
tbody tr:hover { background: rgba(99,120,255,0.05); }
tbody td {
  padding: 12px 16px; font-size: 13px;
  color: var(--text2); white-space: nowrap;
}
.td-keyword {
  color: var(--text) !important;
  font-weight: 600; font-family: var(--body);
}

/* ── Score pill ── */
.score-bar-wrap { display: flex; align-items: center; gap: 10px; }
.score-bar {
  width: 80px; height: 4px;
  background: var(--bg4); border-radius: 2px; overflow: hidden;
}
.score-bar-fill { height: 100%; border-radius: 2px; transition: width .6s; }
.score-num {
  font-family: var(--mono); font-size: 12px;
  font-weight: 700; min-width: 28px;
}

/* ── Status badges ── */
.badge {
  display: inline-flex; align-items: center; gap: 5px;
  padding: 3px 10px; border-radius: 20px;
  font-size: 11px; font-weight: 600;
  font-family: var(--mono); white-space: nowrap;
}
.badge::before {
  content: ''; width: 5px; height: 5px;
  border-radius: 50%; background: currentColor;
}
.badge-launch { background: rgba(0,232,122,0.1); color: var(--green); }
.badge-risky  { background: rgba(245,166,35,0.1);  color: var(--amber); }
.badge-sat    { background: rgba(255,59,92,0.1);   color: var(--red); }
.badge-low    { background: rgba(0,232,122,0.08); color: var(--green); }
.badge-medium { background: rgba(245,166,35,0.08); color: var(--amber); }
.badge-high   { background: rgba(255,59,92,0.08);  color: var(--red); }

/* ── Pipeline panel ── */
.pipeline-panel {
  background: var(--bg2); border: 1px solid var(--border);
  border-radius: 14px; overflow: hidden; margin-bottom: 28px;
}
.pipeline-head {
  padding: 16px 20px; border-bottom: 1px solid var(--border);
  display: flex; align-items: center; gap: 12px;
}
.pipeline-head-title {
  font-family: var(--display); font-weight: 700; font-size: 14px;
}
.pipeline-body { padding: 20px; }

.input-row { display: flex; gap: 10px; align-items: flex-end; flex-wrap: wrap; }

.field { display: flex; flex-direction: column; gap: 6px; }
.field label {
  font-family: var(--mono); font-size: 9px;
  color: var(--text3); letter-spacing: 1.5px;
  text-transform: uppercase;
}
.field input, .field select {
  background: var(--bg); border: 1px solid var(--border);
  border-radius: 8px; padding: 9px 14px;
  color: var(--text); font-family: var(--body);
  font-size: 13px; outline: none;
  transition: border-color .2s;
  height: 38px;
}
.field input:focus, .field select:focus { border-color: var(--cyan2); }
.field-kw input { width: 260px; }
.field-kw input::placeholder { color: var(--text3); }

.toggle-group { display: flex; gap: 8px; align-items: center; }
.toggle-label {
  display: flex; align-items: center; gap: 7px;
  cursor: pointer; font-size: 12px; color: var(--text2);
}
.toggle-label input[type="checkbox"] { display: none; }
.toggle-switch {
  width: 32px; height: 17px;
  background: var(--bg4); border-radius: 9px;
  position: relative; transition: background .2s;
  border: 1px solid var(--border);
}
.toggle-switch::after {
  content: ''; position: absolute;
  width: 11px; height: 11px;
  background: var(--text3); border-radius: 50%;
  top: 2px; left: 2px; transition: all .2s;
}
.toggle-label input:checked + .toggle-switch { background: rgba(0,212,255,.2); border-color: var(--cyan2); }
.toggle-label input:checked + .toggle-switch::after { left: 17px; background: var(--cyan); }

.btn {
  height: 38px; padding: 0 22px;
  border-radius: 8px; border: none;
  cursor: pointer; font-weight: 600;
  font-size: 13px; font-family: var(--body);
  transition: all .2s; white-space: nowrap;
  display: flex; align-items: center; gap: 8px;
}
.btn-primary {
  background: linear-gradient(135deg, var(--cyan2), var(--purple));
  color: #fff;
  box-shadow: 0 0 20px rgba(0,212,255,0.2);
}
.btn-primary:hover { box-shadow: 0 0 30px rgba(0,212,255,0.35); transform: translateY(-1px); }
.btn-primary:disabled { opacity: .4; cursor: not-allowed; transform: none; }
.btn-ghost {
  background: var(--bg3); color: var(--text2);
  border: 1px solid var(--border);
}
.btn-ghost:hover { background: var(--bg4); color: var(--text); }

/* ── Terminal log ── */
.terminal {
  background: #040608; border: 1px solid var(--border);
  border-radius: 10px; margin-top: 16px;
  overflow: hidden; display: none;
}
.terminal.visible { display: block; }
.terminal-bar {
  background: var(--bg3); padding: 8px 14px;
  display: flex; align-items: center; gap: 8px;
  border-bottom: 1px solid var(--border);
}
.t-dot { width: 10px; height: 10px; border-radius: 50%; }
.t-dot.red { background: #ff5f57; }
.t-dot.yellow { background: #febc2e; }
.t-dot.green { background: #28c840; }
.terminal-title {
  font-family: var(--mono); font-size: 11px;
  color: var(--text3); margin-left: 6px;
}
.terminal-body {
  padding: 14px 16px; font-family: var(--mono);
  font-size: 11px; line-height: 1.7;
  max-height: 260px; overflow-y: auto;
  color: #a8ffb8;
}
.terminal-body .log-info  { color: #6daaff; }
.terminal-body .log-warn  { color: var(--amber); }
.terminal-body .log-error { color: var(--red); }
.terminal-body .log-done  { color: var(--green); font-weight: 700; }
.terminal-cursor {
  display: inline-block; width: 7px; height: 13px;
  background: var(--cyan); margin-left: 2px;
  animation: blink .9s infinite;
  vertical-align: text-bottom;
}
@keyframes blink { 0%,49%{opacity:1} 50%,100%{opacity:0} }

/* ── Charts ── */
.chart-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 18px; margin-bottom: 24px; }
.chart-grid-3 { grid-template-columns: 1fr 1fr 1fr; }
.chart-card {
  background: var(--bg2); border: 1px solid var(--border);
  border-radius: 14px; padding: 20px;
}
.chart-card-title {
  font-family: var(--display); font-weight: 700;
  font-size: 13px; margin-bottom: 16px;
  color: var(--text2);
}
.chart-card canvas { max-height: 200px; }

/* ── Detail drawer ── */
.drawer-overlay {
  position: fixed; inset: 0;
  background: rgba(0,0,0,.7);
  backdrop-filter: blur(4px);
  z-index: 100; display: none;
  align-items: center; justify-content: flex-end;
}
.drawer-overlay.open { display: flex; }
.drawer {
  width: 460px; height: 100vh;
  background: var(--bg2);
  border-left: 1px solid var(--border);
  overflow-y: auto; padding: 28px;
  animation: slide-in .25s ease;
}
@keyframes slide-in {
  from { transform: translateX(40px); opacity: 0; }
  to   { transform: translateX(0);    opacity: 1; }
}
.drawer-close {
  position: absolute; top: 20px; right: 24px;
  background: var(--bg3); border: 1px solid var(--border);
  border-radius: 6px; width: 30px; height: 30px;
  display: flex; align-items: center; justify-content: center;
  cursor: pointer; color: var(--text2); font-size: 16px;
  transition: all .15s;
}
.drawer-close:hover { background: var(--bg4); color: var(--text); }
.drawer-kw {
  font-family: var(--display); font-weight: 800;
  font-size: 22px; margin-bottom: 4px;
  letter-spacing: -0.5px;
}
.drawer-sub { font-size: 12px; color: var(--text3); margin-bottom: 24px; }

/* ── Score ring ── */
.score-ring-wrap {
  display: flex; gap: 16px; margin-bottom: 24px;
}
.score-ring {
  position: relative; width: 90px; height: 90px;
}
.score-ring svg { transform: rotate(-90deg); }
.score-ring-track { fill: none; stroke: var(--bg4); stroke-width: 8; }
.score-ring-fill {
  fill: none; stroke-width: 8;
  stroke-linecap: round;
  transition: stroke-dashoffset .8s cubic-bezier(.4,0,.2,1);
}
.score-ring-label {
  position: absolute; inset: 0;
  display: flex; flex-direction: column;
  align-items: center; justify-content: center;
}
.score-ring-num {
  font-family: var(--mono); font-weight: 700; font-size: 18px;
  line-height: 1;
}
.score-ring-sub { font-size: 9px; color: var(--text3); margin-top: 2px; }

.signal-list { display: flex; flex-direction: column; gap: 10px; margin-bottom: 24px; }
.signal-row { display: flex; align-items: center; gap: 10px; }
.signal-name {
  font-size: 11px; color: var(--text3);
  font-family: var(--mono); min-width: 120px;
}
.signal-track {
  flex: 1; height: 5px; background: var(--bg4);
  border-radius: 3px; overflow: hidden;
}
.signal-fill { height: 100%; border-radius: 3px; transition: width .6s; }
.signal-val {
  font-family: var(--mono); font-size: 11px;
  color: var(--text2); min-width: 32px; text-align: right;
}

.drawer-section {
  font-family: var(--mono); font-size: 9px;
  color: var(--text3); letter-spacing: 2px;
  text-transform: uppercase; margin: 20px 0 10px;
  padding-bottom: 6px; border-bottom: 1px solid var(--border);
}
.info-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 10px; }
.info-item { background: var(--bg3); border-radius: 8px; padding: 12px; }
.info-item-label { font-size: 10px; color: var(--text3); margin-bottom: 4px; }
.info-item-val {
  font-family: var(--mono); font-weight: 700; font-size: 15px;
}
.alert-box {
  background: rgba(255,59,92,0.06);
  border: 1px solid rgba(255,59,92,0.2);
  border-radius: 8px; padding: 12px 14px;
  font-size: 12px; color: #ff8fa0; line-height: 1.5;
  margin-top: 12px;
}

/* ── Empty state ── */
.empty {
  text-align: center; padding: 80px 40px;
  color: var(--text3);
}
.empty-icon { font-size: 48px; margin-bottom: 16px; opacity: .4; }
.empty-title {
  font-family: var(--display); font-weight: 700;
  font-size: 18px; color: var(--text2); margin-bottom: 8px;
}
.empty-sub { font-size: 13px; line-height: 1.6; }

/* ── Progress bar (pipeline) ── */
.progress-bar {
  height: 2px; background: var(--bg4);
  border-radius: 1px; overflow: hidden;
  margin-top: 12px; display: none;
}
.progress-bar.visible { display: block; }
.progress-fill {
  height: 100%; width: 0;
  background: linear-gradient(90deg, var(--cyan), var(--purple));
  border-radius: 1px;
  animation: progress-anim 2s ease infinite;
}
@keyframes progress-anim {
  0%   { width: 0; margin-left: 0; }
  50%  { width: 60%; margin-left: 20%; }
  100% { width: 0; margin-left: 100%; }
}

/* ── Scrollbar ── */
::-webkit-scrollbar { width: 5px; height: 5px; }
::-webkit-scrollbar-track { background: var(--bg2); }
::-webkit-scrollbar-thumb { background: var(--bg4); border-radius: 3px; }
::-webkit-scrollbar-thumb:hover { background: var(--border2); }

/* ── Responsive ── */
@media (max-width: 1200px) {
  .kpi-grid { grid-template-columns: repeat(3, 1fr); }
  .chart-grid { grid-template-columns: 1fr; }
}
@media (max-width: 900px) {
  .sidebar { display: none; }
  .kpi-grid { grid-template-columns: repeat(2, 1fr); }
}
</style>
</head>
<body>

<div class="shell">

<!-- ── Sidebar ── -->
<aside class="sidebar">
  <div class="logo">
    <div class="logo-mark">
      <div class="logo-icon">&#x25C6;</div>
      <div class="logo-name">BD<span>Radar</span></div>
    </div>
    <div class="logo-sub">F-Commerce Intelligence</div>
  </div>

  <nav class="nav">
    <div class="nav-label">Intelligence</div>
    <div class="nav-item active" onclick="showView('overview')">
      <span class="icon">&#x25A3;</span> Overview
      <span class="nav-badge" id="nb-total">—</span>
    </div>
    <div class="nav-item" onclick="showView('launch')">
      <span class="icon">&#x25B2;</span> Launch Worthy
      <span class="nav-badge green" id="nb-launch">—</span>
    </div>
    <div class="nav-item" onclick="showView('risky')">
      <span class="icon">&#x26A0;</span> Risky
      <span class="nav-badge amber" id="nb-risky">—</span>
    </div>
    <div class="nav-item" onclick="showView('rto')">
      <span class="icon">&#x25C9;</span> RTO Risk
      <span class="nav-badge red" id="nb-rto">—</span>
    </div>
    <div class="nav-item" onclick="showView('saturated')">
      <span class="icon">&#x25A0;</span> Saturated
      <span class="nav-badge red" id="nb-sat">—</span>
    </div>

    <div class="nav-label">Analytics</div>
    <div class="nav-item" onclick="showView('charts')">
      <span class="icon">&#x25E4;</span> Charts
    </div>

    <div class="nav-label">Operations</div>
    <div class="nav-item" onclick="showView('pipeline')">
      <span class="icon">&#x25B6;</span> Run Pipeline
    </div>
  </nav>

  <div class="sidebar-footer">
    <span class="status-dot"></span>
    System operational<br>
    <span id="last-refresh" style="margin-top:4px;display:block;">—</span>
  </div>
</aside>

<!-- ── Main ── -->
<div class="main">

  <!-- Topbar -->
  <div class="topbar">
    <div class="topbar-title" id="view-title">Overview</div>
    <div class="topbar-spacer"></div>
    <div class="search-wrap">
      <span class="search-icon">&#x2315;</span>
      <input type="text" id="search-input" placeholder="Filter keywords..." oninput="renderCurrent()">
    </div>
    <div class="topbar-time" id="clock"></div>
    <button class="btn btn-ghost" onclick="fetchData()" style="height:36px;padding:0 14px;font-size:12px;">
      &#x21BA; Refresh
    </button>
  </div>

  <!-- Content -->
  <div class="content">

    <!-- ── Overview ── -->
    <div id="view-overview">
      <div class="kpi-grid" id="kpi-grid"></div>
      <div class="section-header">
        <div class="section-title">All Products</div>
        <div class="section-tag">sorted by score</div>
      </div>
      <div class="table-wrap" id="table-all"></div>
    </div>

    <!-- ── Launch ── -->
    <div id="view-launch" style="display:none">
      <div class="section-header">
        <div class="section-title">Launch Worthy</div>
        <div class="section-tag">score &ge; 62, negative &lt; 20%</div>
      </div>
      <div class="table-wrap" id="table-launch"></div>
    </div>

    <!-- ── Risky ── -->
    <div id="view-risky" style="display:none">
      <div class="section-header">
        <div class="section-title">Risky Products</div>
        <div class="section-tag">needs investigation</div>
      </div>
      <div class="table-wrap" id="table-risky"></div>
    </div>

    <!-- ── RTO ── -->
    <div id="view-rto" style="display:none">
      <div class="section-header">
        <div class="section-title">RTO Risk</div>
        <div class="section-tag">high return probability</div>
      </div>
      <div class="table-wrap" id="table-rto"></div>
    </div>

    <!-- ── Saturated ── -->
    <div id="view-saturated" style="display:none">
      <div class="section-header">
        <div class="section-title">Saturated Markets</div>
        <div class="section-tag">bikroy &gt; 400 listings</div>
      </div>
      <div class="table-wrap" id="table-saturated"></div>
    </div>

    <!-- ── Charts ── -->
    <div id="view-charts" style="display:none">
      <div class="section-header">
        <div class="section-title">Analytics</div>
        <div class="section-tag">market intelligence</div>
      </div>
      <div class="chart-grid">
        <div class="chart-card">
          <div class="chart-card-title">Score Distribution</div>
          <canvas id="chart-scores"></canvas>
        </div>
        <div class="chart-card">
          <div class="chart-card-title">Intent Breakdown</div>
          <canvas id="chart-intent"></canvas>
        </div>
        <div class="chart-card">
          <div class="chart-card-title">Category Split</div>
          <canvas id="chart-category"></canvas>
        </div>
        <div class="chart-card">
          <div class="chart-card-title">Price vs Score</div>
          <canvas id="chart-price"></canvas>
        </div>
      </div>
    </div>

    <!-- ── Pipeline ── -->
    <div id="view-pipeline" style="display:none">
      <div class="section-header">
        <div class="section-title">Run Analysis Pipeline</div>
        <div class="section-tag">scrape &rarr; analyze &rarr; score</div>
      </div>
      <div class="pipeline-panel">
        <div class="pipeline-head">
          <span style="color:var(--cyan);font-size:14px;">&#x25B6;</span>
          <div class="pipeline-head-title">New Product Analysis</div>
        </div>
        <div class="pipeline-body">
          <div class="input-row">
            <div class="field field-kw">
              <label>Keyword</label>
              <input type="text" id="pipe-kw" placeholder="e.g. Baggy Pant, পাঞ্জাবি...">
            </div>
            <div class="field">
              <label>Limit</label>
              <select id="pipe-limit" style="width:90px">
                <option value="10">10 ads</option>
                <option value="20" selected>20 ads</option>
                <option value="30">30 ads</option>
                <option value="50">50 ads</option>
              </select>
            </div>
            <div class="field">
              <label>Options</label>
              <div class="toggle-group">
                <label class="toggle-label">
                  <input type="checkbox" id="pipe-force">
                  <span class="toggle-switch"></span>
                  Force
                </label>
                <label class="toggle-label">
                  <input type="checkbox" id="pipe-yt">
                  <span class="toggle-switch"></span>
                  YouTube
                </label>
              </div>
            </div>
            <div class="field" style="justify-content:flex-end">
              <label>&nbsp;</label>
              <button class="btn btn-primary" id="run-btn" onclick="runPipeline()">
                <span>&#x25B6;</span> Run Pipeline
              </button>
            </div>
          </div>
          <div class="progress-bar" id="progress-bar">
            <div class="progress-fill"></div>
          </div>
          <div class="terminal" id="terminal">
            <div class="terminal-bar">
              <div class="t-dot red"></div>
              <div class="t-dot yellow"></div>
              <div class="t-dot green"></div>
              <div class="terminal-title">pipeline output</div>
            </div>
            <div class="terminal-body" id="terminal-body"></div>
          </div>
        </div>
      </div>
    </div>

  </div><!-- /content -->
</div><!-- /main -->
</div><!-- /shell -->

<!-- ── Detail Drawer ── -->
<div class="drawer-overlay" id="drawer-overlay" onclick="closeDrawer(event)">
  <div class="drawer" id="drawer">
    <div class="drawer-close" onclick="closeDrawer()">&#x2715;</div>
    <div class="drawer-kw" id="d-kw">—</div>
    <div class="drawer-sub" id="d-sub">—</div>

    <div class="score-ring-wrap" id="d-rings"></div>

    <div class="drawer-section">Signal Breakdown</div>
    <div class="signal-list" id="d-signals"></div>

    <div class="drawer-section">Market Data</div>
    <div class="info-grid" id="d-info"></div>

    <div id="d-alert"></div>
  </div>
</div>

<script>
// ── State ────────────────────────────────────────────────
let ALL_DATA = [];
let charts   = {};
let currentView = 'overview';
let ws = null;

// ── Clock ────────────────────────────────────────────────
function tickClock() {
  const now = new Date();
  document.getElementById('clock').textContent =
    now.toLocaleTimeString('en-GB', {hour:'2-digit',minute:'2-digit',second:'2-digit'});
}
setInterval(tickClock, 1000); tickClock();

// ── Fetch data ───────────────────────────────────────────
async function fetchData() {
  try {
    const res  = await fetch('/api/data');
    ALL_DATA   = await res.json();
    document.getElementById('last-refresh').textContent =
      'Refreshed ' + new Date().toLocaleTimeString('en-GB',{hour:'2-digit',minute:'2-digit'});
    updateBadges();
    renderCurrent();
    if (currentView === 'charts') renderCharts();
  } catch(e) {
    console.error('Fetch error:', e);
  }
}

function filtered() {
  const q = (document.getElementById('search-input')?.value || '').toLowerCase();
  return q ? ALL_DATA.filter(r => r.keyword.toLowerCase().includes(q)) : ALL_DATA;
}

// ── Badges ───────────────────────────────────────────────
function updateBadges() {
  const d = ALL_DATA;
  document.getElementById('nb-total').textContent  = d.length;
  document.getElementById('nb-launch').textContent = d.filter(r=>r.category==='launch_worthy').length;
  document.getElementById('nb-risky').textContent  = d.filter(r=>r.category==='risky').length;
  document.getElementById('nb-rto').textContent    = d.filter(r=>r.rto_risk==='high').length;
  document.getElementById('nb-sat').textContent    = d.filter(r=>r.category==='saturated').length;
}

// ── Views ────────────────────────────────────────────────
const VIEWS = ['overview','launch','risky','rto','saturated','charts','pipeline'];

function showView(v) {
  currentView = v;
  VIEWS.forEach(id => {
    document.getElementById('view-'+id).style.display = id===v ? 'block' : 'none';
  });
  document.querySelectorAll('.nav-item').forEach(el => el.classList.remove('active'));
  document.querySelectorAll('.nav-item').forEach(el => {
    if (el.getAttribute('onclick') && el.getAttribute('onclick').includes("'"+v+"'"))
      el.classList.add('active');
  });
  const titles = {
    overview:'Overview', launch:'Launch Worthy', risky:'Risky Products',
    rto:'RTO Risk', saturated:'Saturated', charts:'Analytics', pipeline:'Pipeline'
  };
  document.getElementById('view-title').textContent = titles[v] || v;
  renderCurrent();
  if (v === 'charts') renderCharts();
}

function renderCurrent() {
  const d = filtered();
  if (currentView === 'overview') {
    renderKPI(d);
    renderTable('table-all', d);
  } else if (currentView === 'launch') {
    renderTable('table-launch', d.filter(r=>r.category==='launch_worthy'));
  } else if (currentView === 'risky') {
    renderTable('table-risky', d.filter(r=>r.category==='risky'));
  } else if (currentView === 'rto') {
    renderTable('table-rto', d.filter(r=>r.rto_risk==='high'||r.rto_risk==='medium'));
  } else if (currentView === 'saturated') {
    renderTable('table-saturated', d.filter(r=>r.category==='saturated'));
  }
}

// ── KPI ──────────────────────────────────────────────────
function renderKPI(d) {
  const avg = arr => arr.length ? (arr.reduce((a,b)=>a+b,0)/arr.length).toFixed(1) : '—';
  const cards = [
    { label:'Total Products', val: d.length,
      sub: 'analyzed', accent: 'var(--cyan)' },
    { label:'Launch Worthy', val: d.filter(r=>r.category==='launch_worthy').length,
      sub: 'ready to sell', accent: 'var(--green)' },
    { label:'Risky', val: d.filter(r=>r.category==='risky').length,
      sub: 'needs review', accent: 'var(--amber)' },
    { label:'High RTO', val: d.filter(r=>r.rto_risk==='high').length,
      sub: 'return risk', accent: 'var(--red)' },
    { label:'Avg Score', val: avg(d.map(r=>+r.validation_score)),
      sub: 'out of 100', accent: 'var(--purple)' },
    { label:'Avg Purchase %', val: avg(d.map(r=>+r.purchase_pct)) + '%',
      sub: 'buyer intent', accent: 'var(--cyan)' },
  ];
  document.getElementById('kpi-grid').innerHTML = cards.map(c => `
    <div class="kpi-card" style="--accent:${c.accent}">
      <div class="kpi-label">${c.label}</div>
      <div class="kpi-value">${c.val}</div>
      <div class="kpi-sub">${c.sub}</div>
    </div>
  `).join('');
}

// ── Score color ───────────────────────────────────────────
function scoreColor(s) {
  if (s >= 70) return 'var(--green)';
  if (s >= 45) return 'var(--amber)';
  return 'var(--red)';
}

function categoryBadge(c) {
  const map = {
    launch_worthy: ['badge-launch','Launch Worthy'],
    risky:         ['badge-risky', 'Risky'],
    saturated:     ['badge-sat',   'Saturated'],
  };
  const [cls, label] = map[c] || ['badge-risky','Unknown'];
  return `<span class="badge ${cls}">${label}</span>`;
}

function rtoBadge(r) {
  const map = {
    high:   ['badge-high',  'High'],
    medium: ['badge-medium','Medium'],
    low:    ['badge-low',   'Low'],
  };
  const [cls, label] = map[r] || ['badge-low','Low'];
  return `<span class="badge ${cls}">${label}</span>`;
}

// ── Table ─────────────────────────────────────────────────
function renderTable(id, data) {
  const el = document.getElementById(id);
  if (!data.length) {
    el.innerHTML = `<div class="empty">
      <div class="empty-icon">&#x25A1;</div>
      <div class="empty-title">No products found</div>
      <div class="empty-sub">Run the pipeline to analyze new keywords.</div>
    </div>`;
    return;
  }
  const rows = data.map(r => {
    const sc = +r.validation_score;
    const col = scoreColor(sc);
    return `<tr onclick="openDrawer(${r.product_id})">
      <td class="td-keyword">${r.keyword}</td>
      <td>
        <div class="score-bar-wrap">
          <div class="score-bar">
            <div class="score-bar-fill" style="width:${sc}%;background:${col}"></div>
          </div>
          <span class="score-num" style="color:${col}">${sc}</span>
        </div>
      </td>
      <td>${categoryBadge(r.category)}</td>
      <td>${rtoBadge(r.rto_risk)}</td>
      <td>${r.fb_ad_count || 0}</td>
      <td>${r.avg_days_active || 0}d</td>
      <td>${r.purchase_pct || 0}%</td>
      <td>${r.daraz_avg_price > 0 ? '৳' + Number(r.daraz_avg_price).toLocaleString() : '—'}</td>
      <td>${r.bikroy_listings || 0}</td>
      <td style="color:var(--text3);font-size:11px">${r.run_date || '—'}</td>
    </tr>`;
  }).join('');

  el.innerHTML = `
    <div class="table-header-row">
      <span style="font-size:12px;color:var(--text2);font-weight:600">Products</span>
      <span class="table-count">${data.length} records</span>
    </div>
    <table>
      <thead><tr>
        <th>Keyword</th><th>Score</th><th>Category</th><th>RTO Risk</th>
        <th>FB Ads</th><th>Avg Days</th><th>Purchase</th>
        <th>Daraz Price</th><th>Bikroy</th><th>Date</th>
      </tr></thead>
      <tbody>${rows}</tbody>
    </table>`;
}

// ── Charts ────────────────────────────────────────────────
const CHART_DEFAULTS = {
  plugins:{ legend:{ labels:{ color:'#7a85b0', font:{family:'Space Mono',size:10} } } },
  scales:{
    x:{ grid:{color:'rgba(99,120,255,0.08)'}, ticks:{color:'#3d4570',font:{size:10}} },
    y:{ grid:{color:'rgba(99,120,255,0.08)'}, ticks:{color:'#3d4570',font:{size:10}} }
  }
};

function destroyChart(id) {
  if (charts[id]) { charts[id].destroy(); delete charts[id]; }
}

function renderCharts() {
  const d = filtered();
  if (!d.length) return;

  // Score distribution
  destroyChart('scores');
  const buckets = [0,0,0,0,0];
  d.forEach(r => { const s=+r.validation_score; buckets[Math.min(4,Math.floor(s/20))]++; });
  charts['scores'] = new Chart(document.getElementById('chart-scores'), {
    type:'bar',
    data:{
      labels:['0-20','20-40','40-60','60-80','80-100'],
      datasets:[{
        label:'Products',
        data: buckets,
        backgroundColor:['#ff3b5c88','#f5a62388','#7c6fff88','#00d4ff88','#00e87a88'],
        borderRadius: 6,
      }]
    },
    options:{ ...CHART_DEFAULTS, plugins:{...CHART_DEFAULTS.plugins, legend:{display:false}} }
  });

  // Intent donut
  destroyChart('intent');
  const purchase = d.reduce((s,r)=>s+(+r.purchase_pct),0)/d.length;
  const curiosity= d.reduce((s,r)=>s+(+r.curiosity_pct),0)/d.length;
  const negative = d.reduce((s,r)=>s+(+r.negative_pct),0)/d.length;
  const other    = Math.max(0, 100-purchase-curiosity-negative);
  charts['intent'] = new Chart(document.getElementById('chart-intent'), {
    type:'doughnut',
    data:{
      labels:['Purchase','Curiosity','Negative','Other'],
      datasets:[{
        data:[purchase.toFixed(1),curiosity.toFixed(1),negative.toFixed(1),other.toFixed(1)],
        backgroundColor:['#00e87a88','#00d4ff88','#ff3b5c88','#3d4570'],
        borderWidth:0, hoverOffset:8,
      }]
    },
    options:{ cutout:'68%', plugins:{ legend:{ position:'bottom', labels:{color:'#7a85b0',font:{size:10},boxWidth:10} } } }
  });

  // Category donut
  destroyChart('category');
  const cats = {launch_worthy:0, risky:0, saturated:0};
  d.forEach(r=>{ if(cats[r.category]!==undefined) cats[r.category]++; });
  charts['category'] = new Chart(document.getElementById('chart-category'), {
    type:'doughnut',
    data:{
      labels:['Launch','Risky','Saturated'],
      datasets:[{
        data: Object.values(cats),
        backgroundColor:['#00e87a88','#f5a62388','#ff3b5c88'],
        borderWidth:0, hoverOffset:8,
      }]
    },
    options:{ cutout:'68%', plugins:{ legend:{ position:'bottom', labels:{color:'#7a85b0',font:{size:10},boxWidth:10} } } }
  });

  // Price vs Score scatter
  destroyChart('price');
  const points = d.filter(r=>+r.daraz_avg_price>0).map(r=>({x:+r.daraz_avg_price,y:+r.validation_score,label:r.keyword}));
  charts['price'] = new Chart(document.getElementById('chart-price'), {
    type:'scatter',
    data:{ datasets:[{
      label:'Products', data:points,
      backgroundColor:'rgba(0,212,255,0.5)',
      pointRadius:6, pointHoverRadius:8,
    }]},
    options:{
      ...CHART_DEFAULTS,
      plugins:{...CHART_DEFAULTS.plugins, legend:{display:false},
        tooltip:{ callbacks:{ label: ctx=>`${ctx.raw.label}: ৳${ctx.raw.x} / ${ctx.raw.y}` } }
      }
    }
  });
}

// ── Detail Drawer ─────────────────────────────────────────
function openDrawer(id) {
  const r = ALL_DATA.find(x => x.product_id == id);
  if (!r) return;

  document.getElementById('d-kw').textContent  = r.keyword;
  document.getElementById('d-sub').textContent =
    `${r.platform || 'facebook'} · ${r.run_date || '—'} · ${r.category.replace('_',' ')}`;

  // Score rings
  const rings = [
    { label:'Overall', val: +r.validation_score, color: scoreColor(+r.validation_score) },
    { label:'Intent',  val: +r.intent_score,      color: 'var(--cyan)' },
    { label:'Review',  val: +r.review_quality_score, color: 'var(--purple)' },
  ];
  document.getElementById('d-rings').innerHTML = rings.map(ring => {
    const r2 = 36, circ = 2 * Math.PI * r2;
    const offset = circ - (ring.val / 100) * circ;
    return `<div class="score-ring">
      <svg width="90" height="90" viewBox="0 0 90 90">
        <circle class="score-ring-track" cx="45" cy="45" r="${r2}"/>
        <circle class="score-ring-fill" cx="45" cy="45" r="${r2}"
          stroke="${ring.color}"
          stroke-dasharray="${circ}"
          stroke-dashoffset="${offset}"
        />
      </svg>
      <div class="score-ring-label">
        <div class="score-ring-num" style="color:${ring.color}">${ring.val}</div>
        <div class="score-ring-sub">${ring.label}</div>
      </div>
    </div>`;
  }).join('');

  // Signals
  const signals = [
    { name:'Ad Longevity',    val: +r.ad_longevity_score,   color:'var(--cyan)' },
    { name:'Intent Score',    val: +r.intent_score,          color:'var(--green)' },
    { name:'Price Margin',    val: +r.price_score,           color:'var(--amber)' },
    { name:'Saturation',      val: +r.saturation_score,      color:'var(--purple)' },
    { name:'Review Quality',  val: +r.review_quality_score,  color:'var(--cyan)' },
  ];
  document.getElementById('d-signals').innerHTML = signals.map(s => `
    <div class="signal-row">
      <div class="signal-name">${s.name}</div>
      <div class="signal-track">
        <div class="signal-fill" style="width:${s.val}%;background:${s.color}"></div>
      </div>
      <div class="signal-val">${s.val}</div>
    </div>
  `).join('');

  // Info grid
  const infos = [
    { label:'FB Ads',     val: r.fb_ad_count || 0 },
    { label:'Avg Days',   val: (r.avg_days_active || 0) + 'd' },
    { label:'Comments',   val: r.comment_count || 0 },
    { label:'Purchase %', val: (r.purchase_pct || 0) + '%' },
    { label:'Daraz ৳',    val: r.daraz_avg_price > 0 ? '৳' + Number(r.daraz_avg_price).toLocaleString() : '—' },
    { label:'Bikroy',     val: r.bikroy_listings || 0 },
    { label:'Negative %', val: (r.negative_pct || 0) + '%' },
    { label:'RTO Risk',   val: (r.rto_risk || 'low').toUpperCase() },
  ];
  document.getElementById('d-info').innerHTML = infos.map(i => `
    <div class="info-item">
      <div class="info-item-label">${i.label}</div>
      <div class="info-item-val">${i.val}</div>
    </div>
  `).join('');

  // Alert
  const alertEl = document.getElementById('d-alert');
  if (r.rto_alerts && r.rto_alerts !== '0') {
    alertEl.innerHTML = `<div class="alert-box">${r.rto_alerts}</div>`;
  } else { alertEl.innerHTML = ''; }

  document.getElementById('drawer-overlay').classList.add('open');
}

function closeDrawer(e) {
  if (!e || e.target === document.getElementById('drawer-overlay') || e.target.classList.contains('drawer-close'))
    document.getElementById('drawer-overlay').classList.remove('open');
}

// ── Pipeline WebSocket ────────────────────────────────────
function runPipeline() {
  const kw  = document.getElementById('pipe-kw').value.trim();
  if (!kw) { alert('Please enter a keyword'); return; }

  const btn = document.getElementById('run-btn');
  btn.disabled = true;
  btn.innerHTML = '<span>&#x23F3;</span> Running...';

  const terminal = document.getElementById('terminal');
  const body     = document.getElementById('terminal-body');
  const progress = document.getElementById('progress-bar');

  terminal.classList.add('visible');
  progress.classList.add('visible');
  body.innerHTML = `<span class="log-info">[INIT] Starting pipeline for "${kw}"...</span>\n`;

  if (ws) { try { ws.close(); } catch(e){} }

  const proto = location.protocol === 'https:' ? 'wss' : 'ws';
  ws = new WebSocket(`${proto}://${location.host}/ws/pipeline`);

  ws.onopen = () => ws.send(JSON.stringify({
    keyword: kw,
    limit:   +document.getElementById('pipe-limit').value,
    force:   document.getElementById('pipe-force').checked,
    youtube: document.getElementById('pipe-yt').checked,
  }));

  ws.onmessage = ({ data }) => {
    const msg = JSON.parse(data);
    if (msg.type === 'log') {
      const line = msg.msg;
      let cls = '';
      if (line.includes('ERROR') || line.includes('❌')) cls = 'log-error';
      else if (line.includes('WARNING')) cls = 'log-warn';
      else if (line.includes('INFO') || line.includes('SUCCESS')) cls = 'log-info';
      else if (line.includes('✅') || line.includes('Finished')) cls = 'log-done';
      body.innerHTML += `<span class="${cls}">${escHtml(line)}</span>\n`;
      body.scrollTop = body.scrollHeight;
    } else if (msg.type === 'done') {
      body.innerHTML += `\n<span class="log-done">Pipeline complete (exit ${msg.code})</span><span class="terminal-cursor"></span>\n`;
      body.scrollTop = body.scrollHeight;
      progress.classList.remove('visible');
      btn.disabled = false;
      btn.innerHTML = '<span>&#x25B6;</span> Run Pipeline';
      fetchData();
    } else if (msg.type === 'error') {
      body.innerHTML += `<span class="log-error">Error: ${escHtml(msg.msg)}</span>\n`;
      btn.disabled = false;
      btn.innerHTML = '<span>&#x25B6;</span> Run Pipeline';
      progress.classList.remove('visible');
    }
  };

  ws.onerror = () => {
    body.innerHTML += '<span class="log-error">WebSocket connection failed</span>\n';
    btn.disabled = false;
    btn.innerHTML = '<span>&#x25B6;</span> Run Pipeline';
    progress.classList.remove('visible');
  };
}

function escHtml(s) {
  return s.replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;');
}

// ── Init ──────────────────────────────────────────────────
fetchData();
setInterval(fetchData, 60000); // auto-refresh every minute
</script>
</body>
</html>"""

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8000, log_level="warning")