import unicodedata
from team_resolver import resolve_team, norm_team_key
from the_odds_client import get_real_odds_map
import math
from odds_parser import fetch_live_bookmaker_odds
import os, secrets, sqlite3, asyncio, requests, pandas as pd
from datetime import datetime, timedelta
import aiohttp, pytz
from fastapi import FastAPI, Depends, HTTPException, Request, status
from fastapi.responses import HTMLResponse, Response
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from dotenv import load_dotenv
from db import DB_PATH, init_db, get_accuracy_stats
from ml_predictor import predictor
from commentator import build_nhl_commentary, build_fb_commentary, build_khl_commentary
from modules.teams_ru import fmt_nhl, fmt_fb
import re, json, hashlib
import modules.khl as khl_mod

try:
    from morning_scanner import run_morning_scan, init_db as init_strategy_db
except Exception:
    run_morning_scan = None
    init_strategy_db = None

load_dotenv("/opt/sports_monitor/.env")
app = FastAPI(title="Sports Monitor | Алгоритм 2.0 + CatBoost")
# --- Match Center Router ---
from match_center_router import router as mc_router
app.include_router(mc_router)

# --- PWA Support (Android + iOS) ---
import zlib, struct

def _make_png_icon(size: int = 512) -> bytes:
    w = h = size
    rows = []
    cx, cy = w // 2, h // 2
    r_outer = int(w * 0.42)
    r_inner = int(w * 0.28)
    for y in range(h):
        row = bytearray([0])
        for x in range(w):
            dx, dy = x - cx, y - cy
            d2 = dx * dx + dy * dy
            if d2 <= r_inner * r_inner:
                row.extend((16, 185, 129, 255))
            elif d2 <= r_outer * r_outer:
                row.extend((30, 41, 59, 255))
            else:
                row.extend((11, 15, 25, 255))
        rows.append(bytes(row))
    raw = b"".join(rows)
    def chunk(tag, data):
        return struct.pack("!I", len(data)) + tag + data + struct.pack("!I", zlib.crc32(tag + data) & 0xffffffff)
    ihdr = struct.pack("!IIBBBBB", w, h, 8, 6, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(raw, 6)) + chunk(b"IEND", b"")

_ICON_192 = _make_png_icon(192)
_ICON_512 = _make_png_icon(512)

@app.get("/app-icon-192.png")
def pwa_icon_192():
    return Response(content=_ICON_192, media_type="image/png", headers={"Cache-Control": "public, max-age=86400"})

@app.get("/app-icon-512.png")
def pwa_icon_512():
    return Response(content=_ICON_512, media_type="image/png", headers={"Cache-Control": "public, max-age=86400"})

@app.get("/manifest.json")
def pwa_manifest():
    data = {
        "name": "Sports Monitor AI",
        "short_name": "SportsAI",
        "description": "Алгоритм 2.0 + CatBoost + Матч-центр",
        "start_url": "/match-center",
        "scope": "/",
        "display": "standalone",
        "orientation": "any",
        "background_color": "#0b0f19",
        "theme_color": "#0b0f19",
        "icons": [
            {"src": "/app-icon-192.png", "sizes": "192x192", "type": "image/png", "purpose": "any maskable"},
            {"src": "/app-icon-512.png", "sizes": "512x512", "type": "image/png", "purpose": "any maskable"}
        ]
    }
    return Response(content=json.dumps(data, ensure_ascii=False), media_type="application/manifest+json")

@app.get("/sw.js")
def pwa_sw():
    js = """
const CACHE_NAME = 'sports-ai-v1';
self.addEventListener('install', (e) => { self.skipWaiting(); });
self.addEventListener('activate', (e) => { e.waitUntil(clients.claim()); });
self.addEventListener('fetch', (e) => {
  if (e.request.method !== 'GET') return;
  e.respondWith(fetch(e.request).catch(() => caches.match(e.request)));
});
"""
    return Response(content=js.strip(), media_type="application/javascript")


security = HTTPBasic()
WEB_USER = os.getenv("WEB_USER", "admin")
WEB_PASS = os.getenv("WEB_PASS", "sports2026")
VIEW_USER = os.getenv("VIEW_USER", "")
VIEW_PASS = os.getenv("VIEW_PASS", "")
TZ = pytz.timezone(os.getenv("TIMEZONE", "Europe/Moscow"))


def _log_web_visit(request: Request, role: str, login_name: str):
    try:
        ip = request.headers.get("x-real-ip") or request.headers.get("x-forwarded-for", "").split(",")[0].strip() or (request.client.host if request.client else "unknown")
        ua_raw = request.headers.get("user-agent", "")
        device = "📱 Телефон" if any(x in ua_raw.lower() for x in ("iphone", "android", "mobile")) else "💻 ПК"
        now_dt = datetime.now(TZ)
        now_str = now_dt.strftime("%Y-%m-%d %H:%M:%S")

        with sqlite3.connect(DB_PATH) as conn:
            conn.execute('''
                CREATE TABLE IF NOT EXISTS web_access_log (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    visit_time TEXT,
                    username TEXT,
                    role TEXT,
                    ip_addr TEXT,
                    device TEXT
                )
            ''')
            last = conn.execute(
                "SELECT visit_time FROM web_access_log WHERE username = ? AND ip_addr = ? ORDER BY id DESC LIMIT 1",
                (login_name, ip)
            ).fetchone()
            should_insert = True
            if last and last[0]:
                try:
                    last_dt = TZ.localize(datetime.strptime(last[0], "%Y-%m-%d %H:%M:%S"))
                    if (now_dt - last_dt).total_seconds() < 900:
                        should_insert = False
                except Exception:
                    pass
            if should_insert:
                conn.execute(
                    "INSERT INTO web_access_log (visit_time, username, role, ip_addr, device) VALUES (?, ?, ?, ?, ?)",
                    (now_str, login_name, role, ip, device)
                )
                conn.commit()
    except Exception:
        pass

def verify_auth(request: Request, credentials: HTTPBasicCredentials = Depends(security)):
    u_adm = secrets.compare_digest(credentials.username.encode("utf8"), WEB_USER.encode("utf8"))
    p_adm = secrets.compare_digest(credentials.password.encode("utf8"), WEB_PASS.encode("utf8"))
    if u_adm and p_adm:
        _log_web_visit(request, "admin", credentials.username)
        return "admin"
    if VIEW_USER and VIEW_PASS:
        u_vw = secrets.compare_digest(credentials.username.encode("utf8"), VIEW_USER.encode("utf8"))
        p_vw = secrets.compare_digest(credentials.password.encode("utf8"), VIEW_PASS.encode("utf8"))
        if u_vw and p_vw:
            _log_web_visit(request, "viewer", credentials.username)
            return "viewer"
    raise HTTPException(status_code=401, detail="Auth required", headers={"WWW-Authenticate": "Basic"})






def _calc_market_odd_from_espn(ev_obj: dict, mkt: str, fallback_prob: float, xg_val: float = 2.6, p_home_val: float = 45.0, sport_path: str = "") -> float:
    o_blk = (ev_obj.get("competitions", [{}])[0].get("odds") or [{}])[0]
    def _ml2dec(v):
        try:
            v = float(v)
            return round(1 + v/100, 2) if v > 0 else (round(1 + 100/abs(v), 2) if v < 0 else 0.0)
        except Exception:
            return 0.0
    k_h = _ml2dec((o_blk.get("homeTeamOdds") or {}).get("moneyLine"))
    k_a = _ml2dec((o_blk.get("awayTeamOdds") or {}).get("moneyLine"))
    k_o = _ml2dec(o_blk.get("overOdds"))
    ou_line = float(o_blk.get("overUnder") or 2.5)

    # Если в scoreboard пусто, забираем котировки из детального /summary?event=ID
    eid = str(ev_obj.get("id", ""))
    if (k_h <= 1.01 or k_o <= 1.01) and sport_path and eid:
        try:
            host = "site.api." + "espn" + ".com"
            r = requests.get(f"https://{host}/apis/site/v2/sports/{sport_path}/summary?event={eid}", headers={"User-Agent": "Mozilla/5.0"}, timeout=6)
            if r.status_code == 200:
                for pc in r.json().get("pickcenter", []):
                    if not isinstance(pc, dict):
                        continue
                    if k_h <= 1.01:
                        k_h = _ml2dec((pc.get("homeTeamOdds") or {}).get("moneyLine"))
                    if k_a <= 1.01:
                        k_a = _ml2dec((pc.get("awayTeamOdds") or {}).get("moneyLine"))
                    if k_o <= 1.01:
                        k_o = _ml2dec(pc.get("overOdds"))
                        if pc.get("overUnder"):
                            ou_line = float(pc["overUnder"])
                    if k_h > 1.01 and k_o > 1.01:
                        break
        except Exception:
            pass

    if mkt == "П1" and k_h > 1.01:
        return k_h
    if mkt == "П2" and k_a > 1.01:
        return k_a
    if mkt in ("ТБ 2.5", "ТБ 5.5") and k_o > 1.01:
        return k_o

    if mkt == "ОЗ (Да)":
        share_h = max(0.38, min(0.62, p_home_val / 100.0))
        lam_h = max(0.85, min(2.2, xg_val * share_h))
        lam_a = max(0.85, min(2.2, xg_val * (1.0 - share_h)))
        p_oz_xg = (1.0 - math.exp(-lam_h)) * (1.0 - math.exp(-lam_a))
        p_blend = (p_oz_xg * 0.35) + ((fallback_prob / 100.0) * 0.65)
        return -round(max(1.48, min(1.92, 0.94 / max(0.48, p_blend))), 2)

    return -round(max(1.12, 0.94 / max(0.15, min(0.90, fallback_prob / 100.0))), 2)


def _fmt_cb_odd_badge(c_row) -> str:
    val = float(c_row["market_odd"]) if ("market_odd" in c_row.keys() and c_row["market_odd"]) else 0.0
    if val > 1.01:
        return f"Кэф {val:.2f}"
    if val < -1.01:
        return f"Расчётный кэф {abs(val):.2f}"
    est = round(max(1.12, 0.94 / max(0.15, min(0.90, float(c_row["verdict_prob"]) / 100.0))), 2)
    return f"Расчётный кэф {est:.2f}"


def _lookup_the_odds_for_card(odds_map: dict, h_ru: str, a_ru: str, mkt: str) -> float:
    hk, ak = norm_team_key(h_ru), norm_team_key(a_ru)
    found = odds_map.get((hk, ak))
    if not found and hk and ak:
        for (k1, k2), v in odds_map.items():
            if (hk in k1 or k1 in hk) and (ak in k2 or k2 in ak):
                found = v
                break
    if found and mkt in found and float(found[mkt]) > 1.01:
        return float(found[mkt])
    return 0.0

def _save_card(card: tuple, market_odd: float = 0.0):
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute("""
            INSERT OR REPLACE INTO web_cards (
                match_date, sport, league, event_id, kickoff_msk,
                home_name, away_name, home_logo, away_logo,
                xg_est, p_home, p_away, p_total, total_label,
                verdict_market, verdict_prob, is_fire, human_desc, details_html, market_odd
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (*card, float(market_odd or 0.0)))
        conn.commit()

def _get_live_strategy_stats() -> str:
    try:
        with sqlite3.connect(DB_PATH) as conn:
            cur = conn.execute("""
                SELECT COUNT(*), SUM(CASE WHEN status = 'WIN' THEN 1 ELSE 0 END)
                FROM strategy_signals
                WHERE status IN ('WIN', 'LOSS')
            """)
            tot, wins = cur.fetchone()
            if tot and tot > 0:
                wins = wins or 0
                return f"{wins}/{tot} ({wins/tot*100:.1f}%)"
    except Exception:
        pass
    return "накапливается статистика"

def _extract_khl_logos(html_text: str) -> dict:
    logos = {}
    for m in re.finditer(r'<img[^>]+>', html_text):
        tag = m.group(0)
        m_alt = re.search(r'alt="Логотип команды ([^"]+)"', tag)
        m_src = re.search(r'src="([^"]+)"', tag)
        if m_alt and m_src:
            logos[m_alt.group(1).strip()] = m_src.group(1).strip()
    return logos

async def sync_all_web_cards():
    _real_odds_map = get_real_odds_map(force=False)
    init_db()
    if init_strategy_db:
        try:
            init_strategy_db()
        except Exception:
            pass
    today_str = (datetime.now(TZ) - timedelta(hours=8)).strftime("%Y-%m-%d")
    async with aiohttp.ClientSession() as session:
        try:
            h_nhl = "api-web." + "nhle" + ".com"
            tomorrow_str = (datetime.now(TZ) - timedelta(hours=8) + timedelta(days=1)).strftime("%Y-%m-%d")
            async with session.get(f"https://{h_nhl}/v1/schedule/{today_str}", timeout=12) as resp:
                nhl_data = await resp.json()
            nhl_games = []
            for day_blk in nhl_data.get("gameWeek", []):
                if day_blk.get("date") in (today_str, tomorrow_str):
                    nhl_games.extend(day_blk.get("games", []))
            for g in nhl_games:
                if g.get("gameState") not in ("FUT", "PRE"):
                    continue
                gid, h_ab, a_ab = str(g["id"]), g["homeTeam"]["abbrev"], g["awayTeam"]["abbrev"]
                h_logo = g["homeTeam"].get("logo", "")
                a_logo = g["awayTeam"].get("logo", "")
                st_utc = datetime.fromisoformat(g["startTimeUTC"].replace("Z", "+00:00"))
                tm_msk = st_utc.astimezone(TZ).strftime("%H:%M МСК")
                res = predictor.analyze_nhl(h_ab, a_ab)
                if res:
                    p1, o55, xg, notes = res["p_home"], res["p_o55"], res["xg_est"], res["notes"]
                    p2 = 100.0 - p1
                    mkt, pr = max([("П1", p1), ("П2", p2), ("ТБ 5.5", o55)], key=lambda x: x[1])
                    sp_h, sp_a = predictor.nhl_special.get(h_ab, {"pp": 20.0, "pk": 80.0}), predictor.nhl_special.get(a_ab, {"pp": 20.0, "pk": 80.0})
                    human, det = build_nhl_commentary(h_ab, a_ab, fmt_nhl(h_ab), fmt_nhl(a_ab), res, h_ab in predictor.nhl_b2b, a_ab in predictor.nhl_b2b, sp_h, sp_a, mkt, pr)
                    real_o_nhl = _lookup_the_odds_for_card(_real_odds_map, fmt_nhl(h_ab), fmt_nhl(a_ab), mkt) or _calc_market_odd_from_espn(g, mkt, pr, xg, p1, "hockey/nhl")
                    _save_card((today_str, "NHL", "НХЛ", gid, tm_msk, fmt_nhl(h_ab), fmt_nhl(a_ab), h_logo, a_logo, round(xg, 2), round(p1, 1), round(p2, 1), round(o55, 1), "ТБ 5.5", mkt, round(pr, 1), 1 if pr >= 62 else 0, human, det))
                    with sqlite3.connect(DB_PATH) as _c:
                        _c.execute("UPDATE web_cards SET market_odd = ? WHERE match_date = ? AND event_id = ?", (real_o_nhl, today_str, gid))
        except Exception:
            pass

        leagues = {"eng.1": "АПЛ", "ger.1": "Бундеслига", "ita.1": "Серия А", "esp.1": "Ла Лига", "fra.1": "Лига 1"}
        fb_host = "site.api." + "espn" + ".com"
        for code, title in leagues.items():
            try:
                d_q = (datetime.now(TZ) - timedelta(hours=8)).strftime("%Y%m%d")
                async with session.get(f"https://{fb_host}/apis/site/v2/sports/soccer/{code}/scoreboard?dates={d_q}", timeout=10) as resp:
                    fb_data = await resp.json()
                for ev in fb_data.get("events", []):
                    if ev.get("status", {}).get("type", {}).get("state") != "pre":
                        continue
                    eid = str(ev["id"])
                    comps = ev.get("competitions", [{}])[0].get("competitors", [])
                    if len(comps) < 2:
                        continue
                    home = next((c for c in comps if c.get("homeAway") == "home"), comps[0])
                    away = next((c for c in comps if c.get("homeAway") == "away"), comps[1])
                    h_tm, a_tm = home["team"]["shortDisplayName"], away["team"]["shortDisplayName"]
                    h_logo, a_logo = home["team"].get("logo", ""), away["team"].get("logo", "")
                    dt_str = ev.get("date", "")
                    tm_msk = datetime.fromisoformat(dt_str.replace("Z", "+00:00")).astimezone(TZ).strftime("%H:%M МСК") if dt_str else ""
                    res = predictor.analyze_football(code, h_tm, a_tm)
                    if res:
                        p1, o25, oz, xg, notes = res["p_home"], res["p_o25"], res["p_btts"], res["xg_est"], res["notes"]
                        p2 = max(5.0, min(85.0, (100.0 - p1) * 0.62))
                        mkt, pr = max([("П1", p1), ("ТБ 2.5", o25), ("ОЗ (Да)", oz), ("П2", p2)], key=lambda x: x[1])
                        human, det = build_fb_commentary(title, fmt_fb(h_tm), fmt_fb(a_tm), res, mkt, pr)
                        real_o = _lookup_the_odds_for_card(_real_odds_map, fmt_fb(h_tm), fmt_fb(a_tm), mkt) or _calc_market_odd_from_espn(ev, mkt, pr, xg, p1, f"soccer/{code}")
                        _save_card((today_str, "FOOTBALL", title, eid, tm_msk, fmt_fb(h_tm), fmt_fb(a_tm), h_logo, a_logo, round(xg, 2), round(p1, 1), round(p2, 1), round(o25, 1), "ТБ 2.5", mkt, round(pr, 1), 1 if pr >= 65 else 0, human, det))
                        with sqlite3.connect(DB_PATH) as _c:
                            _c.execute("UPDATE web_cards SET market_odd = ? WHERE match_date = ? AND event_id = ?", (real_o, today_str, eid))
            except Exception:
                continue

        try:
            khl_mod._load_khl_models()
            async with session.get(khl_mod._calendar_url(), headers={"User-Agent": "Mozilla/5.0"}, timeout=15) as r_k:
                h_k = await r_k.text()
            khl_logos = _extract_khl_logos(h_k)
            events = []
            for raw in re.findall(r"<script[^>]*ld\+json[^>]*>(.*?)</script>", h_k, re.S):
                try:
                    d = json.loads(raw.strip())
                    for el in (d.get("itemListElement", []) if isinstance(d, dict) else []):
                        if isinstance(el, dict) and isinstance(el.get("item"), dict) and el["item"].get("@type") == "SportsEvent":
                            events.append(el["item"])
                except Exception:
                    pass
            req_sess = requests.Session()
            for ev in events:
                start = str(ev.get("startDate", ""))
                if not start.startswith(today_str):
                    continue
                name = str(ev.get("name", "")).replace("Матч ", "").strip()
                if " - " not in name:
                    continue
                h_tm, a_tm = [x.strip() for x in name.split(" - ", 1)]
                tm_msk = f"{start[11:16]} МСК" if len(start) >= 16 else ""
                st_p = []
                for team in (h_tm, a_tm):
                    slug = khl_mod.KHL_CLUBS.get(team, "")
                    gs = khl_mod.fetch_club_games(req_sess, team, slug) if slug else []
                    gs.sort(key=lambda x: x["date"])
                    tail = gs[-6:]
                    if tail:
                        gfs = [g["h_score"] if g["home"] == team else g["a_score"] for g in tail]
                        gas = [g["a_score"] if g["home"] == team else g["h_score"] for g in tail]
                        st_p.append({"gf": sum(gfs)/len(gfs), "ga": sum(gas)/len(gas), "wins": sum(1 for a, b in zip(gfs, gas) if a > b), "n": len(tail)})
                    else:
                        st_p.append({"gf": 2.6, "ga": 2.5, "wins": 3, "n": 6})
                hs, aws = st_p
                xg = (hs["gf"] + aws["ga"]) / 2 + (aws["gf"] + hs["ga"]) / 2
                if khl_mod._khl_win_model and khl_mod._khl_o55_model:
                    row = pd.DataFrame([{"home": h_tm, "away": a_tm, "h_gf": hs["gf"], "h_ga": hs["ga"], "a_gf": aws["gf"], "a_ga": aws["ga"]}])
                    p1 = khl_mod._khl_win_model.predict_proba(row)[0][1] * 100
                    o55 = khl_mod._khl_o55_model.predict_proba(row)[0][1] * 100
                else:
                    p1, o55 = 54.0, 50.0
                p2 = 100.0 - p1
                mkt, pr = max([("П1", p1), ("П2", p2), ("ТБ 5.5", o55)], key=lambda x: x[1])
                human, det = build_khl_commentary(h_tm, a_tm, hs, aws, xg, mkt, pr)
                bk_khl = fetch_live_bookmaker_odds("Хоккей", h_tm, a_tm) or {}
                khl_odd = float(bk_khl.get("p1") or 0) if mkt == "П1" else (float(bk_khl.get("p2") or 0) if mkt == "П2" else float(bk_khl.get("nhl_o55") or bk_khl.get("nhl_o45") or 0))
                _save_card((today_str, "KHL", "КХЛ", f"{today_str}_{h_tm}_{a_tm}", tm_msk, h_tm, a_tm, khl_logos.get(h_tm, ""), khl_logos.get(a_tm, ""), round(xg, 2), round(p1, 1), round(p2, 1), round(o55, 1), "ТБ 5.5", mkt, round(pr, 1), 1 if pr >= 62 else 0, human, det), khl_odd)
        except Exception:
            pass

    if run_morning_scan:
        try:
            loop = asyncio.get_running_loop()
            await loop.run_in_executor(None, lambda: run_morning_scan(notify_telegram=False))
        except Exception:
            pass


LOGO_DIR = "/opt/sports_monitor/logo_cache"
os.makedirs(LOGO_DIR, exist_ok=True)

@app.get("/logo_proxy")
def logo_proxy(u: str):
    if not u.startswith("http"):
        return Response(status_code=404)
    h = hashlib.md5(u.encode("utf-8")).hexdigest()
    ext = ".svg" if ".svg" in u.lower() else ".png"
    fpath = os.path.join(LOGO_DIR, h + ext)
    if not os.path.exists(fpath):
        try:
            r = requests.get(u, headers={"User-Agent": "Mozilla/5.0"}, timeout=8)
            if r.status_code == 200 and len(r.content) > 100:
                with open(fpath, "wb") as f:
                    f.write(r.content)
        except Exception:
            return Response(status_code=404)
    if os.path.exists(fpath):
        media = "image/svg+xml" if ext == ".svg" else "image/png"
        return Response(content=open(fpath, "rb").read(), media_type=media)
    return Response(status_code=404)

@app.get("/", response_class=HTMLResponse)
async def dashboard(sport: str = "ALL", fire: int = 0, user: str = Depends(verify_auth)):
    today_str = (datetime.now(TZ) - timedelta(hours=8)).strftime("%Y-%m-%d")
    if init_strategy_db:
        try:
            init_strategy_db()
        except Exception:
            pass

    with sqlite3.connect(DB_PATH) as conn:
        conn.row_factory = sqlite3.Row
        q = "SELECT * FROM web_cards WHERE match_date = ?"
        params = [today_str]
        if sport not in ("ALL", "STRATEGIES", "VALUE"):
            q += " AND sport = ?"
            params.append(sport)
        if fire == 1:
            q += " AND is_fire = 1"
        q += " ORDER BY is_fire DESC, verdict_prob DESC"
        cards = [] if sport in ("STRATEGIES", "VALUE") else conn.execute(q, params).fetchall()

        try:
            all_strat_rows = conn.execute(
                "SELECT * FROM strategy_signals WHERE scan_date = ? ORDER BY ev_pct DESC, win_rate DESC, match_time_msk ASC",
                (today_str,)
            ).fetchall()
        except Exception:
            all_strat_rows = []

        try:
            strat_history = conn.execute(
                "SELECT scan_date, league, home_team, away_team, strategy_name, win_rate, market_odd, status, final_score, signal_type, ev_pct FROM strategy_signals WHERE status IN ('WIN', 'LOSS', 'PUSH') ORDER BY id DESC LIMIT 15"
            ).fetchall()
        except Exception:
            strat_history = []


        access_rows_html = ""
        if user == "admin":
            try:
                logs = conn.execute("SELECT visit_time, username, role, ip_addr, device FROM web_access_log ORDER BY id DESC LIMIT 20").fetchall()
                for lg in logs:
                    r_badge = '<span class="px-1.5 py-0.5 rounded bg-emerald-500/20 text-emerald-300 text-[10px]">admin</span>' if lg["role"] == "admin" else '<span class="px-1.5 py-0.5 rounded bg-sky-500/20 text-sky-300 text-[10px]">viewer</span>'
                    access_rows_html += (
                        f'<tr class="border-b border-slate-800/70">'
                        f'<td class="py-1.5 px-2 font-mono text-slate-300">{lg["visit_time"]}</td>'
                        f'<td class="py-1.5 px-2 text-white font-medium">{lg["username"]} {r_badge}</td>'
                        f'<td class="py-1.5 px-2 font-mono text-amber-300">{lg["ip_addr"]}</td>'
                        f'<td class="py-1.5 px-2 text-slate-400">{lg["device"]}</td>'
                        f'</tr>'
                    )
            except Exception:
                pass

        history = conn.execute("SELECT league, match_name, market, prob, status, final_score FROM predictions_log WHERE status IN ('WIN', 'LOSS') ORDER BY id DESC LIMIT 12").fetchall()

        logo_map = {k.lower(): v["logo_url"] for k, v in (json.load(open("/opt/sports_monitor/teams_master.json", encoding="utf-8")) if os.path.exists("/opt/sports_monitor/teams_master.json") else {}).items() if v.get("logo_url")}
        def _clean_tm(n: str) -> str:
            s = (n or "").strip()
            if " " in s and not s[0].isalpha():
                s = s.split(" ", 1)[1].strip()
            return s.lower()
        try:
            cf = "/opt/sports_monitor/logo_cache/team_urls.json"
            if os.path.exists(cf):
                for k, v in json.load(open(cf, encoding="utf-8")).items():
                    if v:
                        tm_key = k.split(":", 1)[1] if ":" in k else k
                        logo_map.setdefault(_clean_tm(tm_key), v)
        except Exception:
            pass
        try:
            for wc in conn.execute("SELECT home_name, away_name, home_logo, away_logo FROM web_cards WHERE home_logo != '' OR away_logo != '' ORDER BY rowid DESC").fetchall():
                if wc["home_logo"]:
                    logo_map.setdefault(_clean_tm(wc["home_name"]), wc["home_logo"])
                if wc["away_logo"]:
                    logo_map.setdefault(_clean_tm(wc["away_name"]), wc["away_logo"])
        except Exception:
            pass

    value_rows = [r for r in all_strat_rows if ("signal_type" in r.keys() and r["signal_type"] == "VALUE")]
    strat_rows = [r for r in all_strat_rows if not ("signal_type" in r.keys() and r["signal_type"] == "VALUE")]

    acc = get_accuracy_stats(30)
    strat_acc = _get_live_strategy_stats()
    sport_icons = {"Футбол": "⚽️", "Хоккей": "🏒", "Теннис": "🎾"}

    from urllib.parse import quote as _url_q
    def _mc_link(sp_val: str, lg_val: str, h_val: str, a_val: str) -> str:
        s_up = f"{sp_val} {lg_val}".upper()
        if "КХЛ" in s_up or "KHL" in s_up:
            mc_sp = "khl"
        elif "НХЛ" in s_up or "NHL" in s_up or "ХОККЕЙ" in s_up:
            mc_sp = "nhl"
        elif "ТЕННИС" in s_up or "ATP" in s_up or "TENNIS" in s_up:
            mc_sp = "atp"
        else:
            mc_sp = "fb"
        h_clean = _clean_tm(h_val) or str(h_val).strip()
        a_clean = _clean_tm(a_val) or str(a_val).strip()
        return f"/match-center?sport={mc_sp}&home={_url_q(h_clean)}&away={_url_q(a_clean)}"

    def _render_grouped_matches(rows: list, is_value_section: bool) -> str:
        if not rows:
            return ""
        grouped = {}
        for r in rows:
            key = (r["sport"], r["league"], r["match_time_msk"], r["home_team"], r["away_team"])
            grouped.setdefault(key, []).append(r)

        html_out = ""
        for (sp, lg, tm, h_tm, a_tm), items in grouped.items():
            s_icon = sport_icons.get(sp, "📌")
            max_ev = max([float(x["ev_pct"] or 0) if "ev_pct" in x.keys() else 0.0 for x in items])
            max_wr = max([float(x["win_rate"] or 0) for x in items])

            border_cls = "border-cyan-500/40" if is_value_section else "border-indigo-500/30"
            if is_value_section:
                top_badge = f'<span class="px-2 py-0.5 text-[11px] font-bold rounded-full border bg-cyan-500/20 text-cyan-300 border-cyan-500/40">💎 до EV +{max_ev:.1f}%</span>'
            else:
                wr_cls = "bg-emerald-500/20 text-emerald-300 border-emerald-500/40" if max_wr >= 75 else "bg-sky-500/20 text-sky-300 border-sky-500/40"
                top_badge = f'<span class="px-2 py-0.5 text-[11px] font-bold rounded-full border {wr_cls}">📈 до {max_wr:.1f}%</span>'

            signals_blocks = ""
            for s in items:
                is_val = ("signal_type" in s.keys() and s["signal_type"] == "VALUE")
                wr = float(s["win_rate"] or 0)
                ev = float(s["ev_pct"] or 0) if "ev_pct" in s.keys() else 0.0
                mkt_cls = "bg-cyan-500/20 text-cyan-200 border-cyan-500/30" if is_val else "bg-indigo-500/20 text-indigo-200 border-indigo-500/30"
                metric_tag = f"EV +{ev:.1f}% • Вероятн. {wr:.0f}%" if is_val else f"Проход: {wr:.1f}% [{s['strategy_id']}]"

                st_val = s["status"] if "status" in s.keys() and s["status"] else "PENDING"
                st_badge = ""
                if st_val == "WIN":
                    st_badge = f'<span class="px-1.5 py-0.5 text-[10px] font-bold rounded bg-emerald-500/20 text-emerald-300">✅ WIN ({s["final_score"] or ""})</span>'
                elif st_val == "LOSS":
                    st_badge = f'<span class="px-1.5 py-0.5 text-[10px] font-bold rounded bg-rose-500/20 text-rose-300">❌ LOSS ({s["final_score"] or ""})</span>'
                elif st_val == "PUSH":
                    st_badge = f'<span class="px-1.5 py-0.5 text-[10px] font-bold rounded bg-slate-700 text-slate-300">↩️ PUSH ({s["final_score"] or ""})</span>'

                signals_blocks += (
                    f'<div class="bg-slate-800/75 border border-slate-700/60 rounded-xl p-2.5 space-y-1.5">'
                    f'<div class="flex flex-wrap items-center justify-between gap-1.5 text-xs">'
                    f'<span class="px-2 py-0.5 rounded-md border {mkt_cls} font-semibold">{s["strategy_name"]}</span>'
                    f'<div class="flex items-center gap-1.5"><span class="px-2 py-0.5 rounded bg-slate-900 text-amber-300 font-mono font-bold">Кэф {float(s["market_odd"] or 0):.2f}</span>{st_badge}</div>'
                    f'</div>'
                    f'<div class="text-[11px] text-slate-300 leading-relaxed">💡 {s["explanation"]}</div>'
                    f'<div class="text-[10px] text-slate-400 font-mono">{metric_tag}</div>'
                    f'</div>'
                )

            cnt_badge = f'<span class="text-[11px] text-slate-400">Сигналов: <b class="text-white">{len(items)}</b></span>'
            mc_url = _mc_link(sp, lg, h_tm, a_tm)
            html_out += (
                f'<div onclick="location.href=\'{mc_url}\'" title="Открыть статистику в Матч-центре" class="bg-slate-900/95 border {border_cls} hover:border-sky-400/70 transition cursor-pointer rounded-2xl p-4 shadow-lg flex flex-col justify-between">'
                f'<div>'
                f'<div class="flex justify-between items-center text-xs text-slate-400 mb-2">'
                f'<span>{s_icon} {lg} • {tm}</span>{top_badge}'
                f'</div>'
                f'<div class="flex items-center justify-between gap-2 mb-3">'
                f'<div class="flex items-center gap-2 font-bold text-white text-sm">{f"<img src=\"/logo_proxy?u={logo_map[_clean_tm(h_tm)]}\" class=\"w-7 h-7 object-contain\" onerror=\"this.style.display='none'\">" if _clean_tm(h_tm) in logo_map else ""}<span>{h_tm}</span></div>'
                f'<span class="text-slate-500 text-xs font-bold">VS</span>'
                f'<div class="flex items-center gap-2 font-bold text-white text-sm text-right"><span>{a_tm}</span>{f"<img src=\"/logo_proxy?u={logo_map[_clean_tm(a_tm)]}\" class=\"w-7 h-7 object-contain\" onerror=\"this.style.display='none'\">" if _clean_tm(a_tm) in logo_map else ""}</div>'
                f'</div>'
                f'<div class="space-y-2">{signals_blocks}</div>'
                f'</div>'
                f'<div class="flex justify-between items-center pt-2.5 mt-3 border-t border-slate-800/80 text-[11px] text-slate-400">'
                f'{cnt_badge}<span>Единая карточка матча</span>'
                f'</div>'
                f'</div>'
            )
        return html_out

    value_cards_html = _render_grouped_matches(value_rows, True)
    empty_value = '<div class="col-span-full text-center py-5 text-xs text-slate-400 bg-slate-900 rounded-2xl border border-slate-800">Валуйных перевесов (EV ≥ +10%) на сегодня пока не найдено.</div>'
    value_section_html = (
        f'<div class="mb-8">'
        f'<div class="flex flex-wrap items-center justify-between gap-2 mb-3">'
        f'<div class="flex items-center gap-2">'
        f'<h2 class="text-base font-bold text-white">💎 Валуйные перевесы (Завышенные кэфы линии)</h2>'
        f'<span class="px-2 py-0.5 text-xs font-bold rounded-full bg-cyan-500/20 text-cyan-300 border border-cyan-500/30">{len(value_rows)}</span>'
        f'</div>'
        f'<span class="text-xs text-slate-400">Пуассон + Elo против коэффициентов линии</span>'
        f'</div>'
        f'<div class="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">'
        f'{value_cards_html or empty_value}'
        f'</div>'
        f'</div>'
    )

    strat_cards_html = _render_grouped_matches(strat_rows, False)
    empty_strat = '<div class="col-span-full text-center py-6 text-xs text-slate-400 bg-slate-900 rounded-2xl border border-slate-800">Сигналов по стратегиям на сегодня пока нет. Нажмите «↻ Обновить».</div>'
    strategies_section_html = (
        f'<div class="mb-8">'
        f'<div class="flex flex-wrap items-center justify-between gap-2 mb-3">'
        f'<div class="flex items-center gap-2">'
        f'<h2 class="text-base font-bold text-white">🎯 Отбор по стратегиям (Бэктест ≥69%)</h2>'
        f'<span class="px-2 py-0.5 text-xs font-bold rounded-full bg-indigo-500/20 text-indigo-300 border border-indigo-500/30">{len(strat_rows)}</span>'
        f'</div>'
        f'<span class="text-xs text-slate-400">Футбол • НХЛ • Теннис ATP</span>'
        f'</div>'
        f'<div class="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">'
        f'{strat_cards_html or empty_strat}'
        f'</div>'
        f'</div>'
    )

    cards_html = ""
    onerror_attr = 'onerror="this.style.display=\'none\'"'
    for c in cards:
        badge = '<span class="px-2 py-0.5 text-xs font-bold rounded-full bg-amber-500/20 text-amber-300 border border-amber-500/40">🔥 ТОП</span>' if c["is_fire"] else ""
        h_logo_url = c["home_logo"]
        a_logo_url = c["away_logo"]
        h_img = f'<img src="/logo_proxy?u={h_logo_url}" class="w-9 h-9 object-contain" {onerror_attr}>' if h_logo_url else ""
        a_img = f'<img src="/logo_proxy?u={a_logo_url}" class="w-9 h-9 object-contain" {onerror_attr}>' if a_logo_url else ""
        h_label = c["home_name"].split(" ", 1)[1] if (h_logo_url and " " in c["home_name"] and not c["home_name"][0].isalpha()) else c["home_name"]
        a_label = c["away_name"].split(" ", 1)[1] if (a_logo_url and " " in c["away_name"] and not c["away_name"][0].isalpha()) else c["away_name"]

        mc_card_url = _mc_link(str(c["sport"] or ""), str(c["league"] or ""), str(c["home_name"] or ""), str(c["away_name"] or ""))
        cards_html += (
            f'<div onclick="location.href=\'{mc_card_url}\'" title="Открыть статистику в Матч-центре" class="bg-slate-900 border border-slate-800 hover:border-sky-400/70 transition cursor-pointer rounded-2xl p-4 shadow-lg flex flex-col justify-between">'
            f'<div>'
            f'<div class="flex justify-between items-center text-xs text-slate-400 mb-3"><span>{c["league"]} • {c["kickoff_msk"]}</span>{badge}</div>'
            f'<div class="flex items-center justify-between gap-2 mb-3">'
            f'<div class="flex items-center gap-2 font-semibold text-white text-sm">{h_img}<span>{h_label}</span></div>'
            f'<span class="text-slate-500 text-xs font-bold">VS</span>'
            f'<div class="flex items-center gap-2 font-semibold text-white text-sm text-right"><span>{a_label}</span>{a_img}</div>'
            f'</div>'
            f'<div class="text-xs text-slate-300 bg-slate-800/60 rounded-xl p-3 mb-3 leading-relaxed"><p>{c["human_desc"]}</p>'
            f'<details class="mt-2" onclick="event.stopPropagation()"><summary class="cursor-pointer text-sky-400 hover:text-sky-300 font-semibold select-none">Подробнее ▾</summary>'
            f'<div class="mt-2 pt-2 border-t border-slate-700/70 text-[11px] text-slate-300 space-y-1">{c["details_html"]}</div></details></div>'
            f'</div>'
            f'<div>'
            f'<div class="grid grid-cols-3 gap-1.5 text-center text-xs mb-2.5">'
            f'<div class="bg-slate-800 rounded-lg p-1.5"><div class="text-slate-400 text-[11px]">П1</div><div class="font-bold text-white">{c["p_home"]:.0f}%</div></div>'
            f'<div class="bg-slate-800 rounded-lg p-1.5"><div class="text-slate-400 text-[11px]">{c["total_label"]}</div><div class="font-bold text-white">{c["p_total"]:.0f}%</div></div>'
            f'<div class="bg-slate-800 rounded-lg p-1.5"><div class="text-slate-400 text-[11px]">П2</div><div class="font-bold text-white">{c["p_away"]:.0f}%</div></div>'
            f'</div>'
            f'<div class="flex justify-between items-center pt-2 border-t border-slate-800 text-xs">'
            f'<span class="text-slate-400">xG: <b class="text-slate-200">{c["xg_est"]}</b></span>'
            f'<span class="px-2.5 py-1 rounded-lg bg-emerald-500/15 text-emerald-300 font-bold">🎯 {c["verdict_market"]} ({c["verdict_prob"]:.0f}%) • {_fmt_cb_odd_badge(c)}</span>'
            f'</div>'
            f'</div>'
            f'</div>'
        )

    if not cards_html and sport not in ("STRATEGIES", "VALUE"):
        cards_html = '<div class="col-span-full text-center py-10 text-slate-400 bg-slate-900 rounded-2xl border border-slate-800">Матчи загружаются или отсутствуют в расписании. Нажмите «Обновить».</div>'

    ml_section_html = ""
    if sport not in ("STRATEGIES", "VALUE"):
        ml_section_html = (
            f'<h2 class="text-base font-bold text-white mb-3">🤖 Модели CatBoost + xG (Линия дня)</h2>'
            f'<div class="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4 mb-8">{cards_html}</div>'
        )

    show_value = sport in ("ALL", "VALUE")
    show_strategies = sport in ("ALL", "STRATEGIES")


    # Сводная аналитика по каждой стратегии из approved_strategies.json + live БД
    strat_perf_rows = ""
    try:
        st_cfg = {}
        if os.path.exists("/opt/sports_monitor/approved_strategies.json"):
            for item in json.load(open("/opt/sports_monitor/approved_strategies.json", encoding="utf-8")):
                st_cfg[item["id"]] = item

        live_map = {}
        with sqlite3.connect(DB_PATH) as conn:
            for r in conn.execute("""
                SELECT strategy_id, MAX(strategy_name),
                       SUM(CASE WHEN status='WIN' THEN 1 ELSE 0 END) as w,
                       SUM(CASE WHEN status='LOSS' THEN 1 ELSE 0 END) as l
                FROM strategy_signals
                GROUP BY strategy_id
            """).fetchall():
                live_map[r[0]] = {"name": r[1], "w": r[2] or 0, "l": r[3] or 0}

        all_ids = list(dict.fromkeys(list(st_cfg.keys()) + list(live_map.keys())))
        for sid in all_ids:
            cfg = st_cfg.get(sid, {})
            lv = live_map.get(sid, {"name": cfg.get("name", sid), "w": 0, "l": 0})
            w, l = lv["w"], lv["l"]
            tot = w + l
            live_str = f"{w}/{tot} ({w/tot*100:.1f}%)" if tot > 0 else "ожидает игр"
            live_cls = "text-emerald-400 font-bold" if (tot > 0 and w/tot >= 0.65) else ("text-rose-400 font-bold" if tot >= 5 else "text-slate-400")
            wr_val = float(cfg.get("win_rate", 0))
            wr_str = f"{wr_val:.1f}%" if wr_val > 0 else "EV-модель"
            is_paused = bool(cfg.get("paused", False))
            st_badge = '<span class="px-2 py-0.5 rounded bg-amber-500/20 text-amber-300 text-[11px]">⏸ Пауза</span>' if is_paused else '<span class="px-2 py-0.5 rounded bg-emerald-500/15 text-emerald-300 text-[11px]">🟢 Активна</span>'
            strat_perf_rows += (
                f'<tr class="border-b border-slate-800/70">'
                f'<td class="py-2 px-2 text-white font-medium">{lv["name"]} <span class="text-slate-500 font-mono text-[10px]">[{sid}]</span></td>'
                f'<td class="py-2 px-2 text-slate-300 font-mono">{wr_str}</td>'
                f'<td class="py-2 px-2 font-mono {live_cls}">{live_str}</td>'
                f'<td class="py-2 px-2">{st_badge}</td>'
                f'</tr>'
            )
    except Exception:
        pass

    perf_section_html = (
        f'<div class="bg-slate-900 border border-slate-800 rounded-2xl p-4 mb-6">'
        f'<h2 class="text-sm font-bold text-white mb-2">📊 Эффективность стратегий и валуев (Разрез по правилам)</h2>'
        f'<div class="overflow-x-auto"><table class="w-full text-left text-xs">'
        f'<thead><tr class="text-slate-400 border-b border-slate-800"><th class="py-2 px-2">Стратегия / Валуй</th><th class="py-2 px-2">Рейтинг (Калибр.)</th><th class="py-2 px-2">Живой проход</th><th class="py-2 px-2">Статус</th></tr></thead>'
        f'<tbody>{strat_perf_rows or "<tr><td colspan=4 class=py-3 px-2 text-slate-500>Данные появятся после первых матчей.</td></tr>"}</tbody>'
        f'</table></div></div>'
    )


    access_section_html = ""
    if user == "admin":
        access_section_html = (
            f'<div class="bg-slate-900 border border-slate-800 rounded-2xl p-4 mt-6">'
            f'<h2 class="text-sm font-bold text-white mb-2">👁 Журнал посещений веб-панели (только для admin)</h2>'
            f'<div class="overflow-x-auto"><table class="w-full text-left text-xs">'
            f'<thead><tr class="text-slate-400 border-b border-slate-800"><th class="py-2 px-2">Время (МСК)</th><th class="py-2 px-2">Пользователь</th><th class="py-2 px-2">IP-адрес</th><th class="py-2 px-2">Устройство</th></tr></thead>'
            f'<tbody>{access_rows_html or "<tr><td colspan=4 class=py-3 px-2 text-slate-500>Записей пока нет.</td></tr>"}</tbody>'
            f'</table></div></div>'
        )

    strat_hist_rows = ""
    for sh in strat_history:
        st_lbl = "✅ WIN" if sh["status"] == "WIN" else ("↩️ PUSH" if sh["status"] == "PUSH" else "❌ LOSS")
        st_cls = "text-emerald-400" if sh["status"] == "WIN" else ("text-slate-400" if sh["status"] == "PUSH" else "text-rose-400")
        strat_hist_rows += (
            f'<tr class="border-b border-slate-800/70">'
            f'<td class="py-2 px-2 text-slate-400">{sh["league"]}</td>'
            f'<td class="py-2 px-2 text-white">{sh["home_team"]} — {sh["away_team"]}</td>'
            f'<td class="py-2 px-2 text-indigo-300">{sh["strategy_name"]} <span class="text-slate-400 font-mono">({float(sh["market_odd"] or 0):.2f})</span></td>'
            f'<td class="py-2 px-2 font-mono">{sh["final_score"] or "-"}</td>'
            f'<td class="py-2 px-2 font-bold {st_cls}">{st_lbl}</td>'
            f'</tr>'
        )

    hist_rows = "".join(f'<tr class="border-b border-slate-800/70"><td class="py-2 px-2 text-slate-400">{h["league"]}</td><td class="py-2 px-2 text-white">{h["match_name"]}</td><td class="py-2 px-2 text-sky-300">{h["market"]} ({h["prob"]:.0f}%)</td><td class="py-2 px-2 font-mono">{h["final_score"]}</td><td class="py-2 px-2 font-bold">{"✅ WIN" if h["status"]=="WIN" else "❌ LOSS"}</td></tr>' for h in history)

    return f"""<!DOCTYPE html><html lang="ru"><head><meta charset="UTF-8"><meta name="referrer" content="no-referrer"><meta name="viewport" content="width=device-width, initial-scale=1.0, viewport-fit=cover">
    <link rel="manifest" href="/manifest.json">
    <meta name="theme-color" content="#0b0f19">
    <meta name="apple-mobile-web-app-capable" content="yes">
    <meta name="apple-mobile-web-app-status-bar-style" content="black-translucent">
    <meta name="apple-mobile-web-app-title" content="SportsAI">
    <link rel="apple-touch-icon" href="/app-icon-192.png"><title>Sports Monitor</title><script src="https://cdn.tailwindcss.com"></script></head>
    <body class="bg-slate-950 text-slate-100 min-h-screen"><div class="max-w-6xl mx-auto px-4 py-6">
    <div class="flex flex-wrap justify-between items-center gap-4 mb-5 pb-4 border-b border-slate-800">
      <div><h1 class="text-xl font-bold text-white">📊 Sports Monitor <span class="text-emerald-400">Алгоритм 2.0</span></h1><p class="text-xs text-slate-400">CatBoost ML + xG + Стратегии + Валуи • Дата: {today_str}</p></div>
      <div class="flex flex-wrap gap-2 text-xs">
        <div class="bg-slate-900 border border-indigo-500/30 rounded-xl px-3 py-2"><span class="text-slate-400">Стратегии (живая): </span><b class="text-indigo-300">{strat_acc}</b></div>
        <div class="bg-slate-900 border border-slate-800 rounded-xl px-3 py-2"><span class="text-slate-400">CatBoost (30 дн.): </span><b class="text-emerald-400">{acc}</b></div>
      </div>
    </div>
    <div class="flex flex-wrap gap-2 mb-5 text-xs">
      <a href="/?sport=ALL" class="px-3 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 font-medium">Все</a>
      <a href="/?sport=VALUE" class="px-3 py-1.5 rounded-lg bg-cyan-500/20 text-cyan-300 border border-cyan-500/30 font-medium">💎 Валуи ({len(value_rows)})</a>
      <a href="/?sport=STRATEGIES" class="px-3 py-1.5 rounded-lg bg-indigo-500/20 text-indigo-300 border border-indigo-500/30 font-medium">🎯 Стратегии ({len(strat_rows)})</a>
      <a href="/?fire=1" class="px-3 py-1.5 rounded-lg bg-amber-500/20 text-amber-300 border border-amber-500/30 font-medium">🔥 ТОП</a>
      <a href="/?sport=NHL" class="px-3 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700">🏒 НХЛ</a>
      <a href="/?sport=KHL" class="px-3 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700">🏒 КХЛ</a>
      <a href="/?sport=FOOTBALL" class="px-3 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700">⚽️ Футбол</a>
      <a href="/match-center" class="px-3 py-1.5 rounded-lg bg-sky-500/20 text-sky-300 border border-sky-500/40 hover:bg-sky-500/30 font-semibold">📊 Матч-центр (ТОП-10)</a>
      {('<a href="/refresh" class="ml-auto px-3 py-1.5 rounded-lg bg-emerald-600 hover:bg-emerald-500 text-white font-medium">↻ Обновить</a>' if user == "admin" else "")}
    </div>
    {value_section_html if show_value else ""}
    {strategies_section_html if show_strategies else ""}
    {ml_section_html}
    {perf_section_html}
    <div class="bg-slate-900 border border-indigo-500/30 rounded-2xl p-4 mb-6"><h2 class="text-sm font-bold text-white mb-2">🎯 Журнал прохода стратегий и валуев (ночной аудит 08:30 МСК)</h2>
    <div class="overflow-x-auto"><table class="w-full text-left text-xs"><thead><tr class="text-slate-400 border-b border-slate-800"><th class="py-2 px-2">Лига</th><th class="py-2 px-2">Матч</th><th class="py-2 px-2">Сигнал / Кэф</th><th class="py-2 px-2">Счёт</th><th class="py-2 px-2">Итог</th></tr></thead>
    <tbody>{strat_hist_rows or '<tr><td colspan="5" class="py-3 px-2 text-slate-500">Записи появятся после ночного аудита в 08:30 МСК.</td></tr>'}</tbody></table></div></div>
    <div class="bg-slate-900 border border-slate-800 rounded-2xl p-4"><h2 class="text-sm font-bold text-white mb-2">📋 Журнал самообучения CatBoost (последние проверки)</h2>
    <div class="overflow-x-auto"><table class="w-full text-left text-xs"><thead><tr class="text-slate-400 border-b border-slate-800"><th class="py-2 px-2">Лига</th><th class="py-2 px-2">Матч</th><th class="py-2 px-2">Сигнал</th><th class="py-2 px-2">Счёт</th><th class="py-2 px-2">Итог</th></tr></thead>
    <tbody>{hist_rows or '<tr><td colspan="5" class="py-3 px-2 text-slate-500">Записи появятся после ночного аудита в 08:30 МСК.</td></tr>'}</tbody></table></div></div>
    {access_section_html}
    </div></body></html>"""

@app.get("/refresh")
async def refresh_endpoint(user: str = Depends(verify_auth)):
    if user != "admin":
        raise HTTPException(status_code=403, detail="Только для администратора")
    await sync_all_web_cards()
    return HTMLResponse('<script>window.location.href="/";</script>')
