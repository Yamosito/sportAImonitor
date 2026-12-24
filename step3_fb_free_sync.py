#!/usr/bin/env python3
import sqlite3, time, requests
from datetime import datetime, timedelta, timezone
from concurrent.futures import ThreadPoolExecutor
from team_resolver import resolve_team

DB_PATH = "/opt/sports_monitor/state.db"
HOST = "site.api." + "espn" + ".com"
HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}
LEAGUES = {
    "fra.1": (34, "Лига 1"),
    "rus.1": (203, "РПЛ"),
    "eng.1": (17, "АПЛ"),
    "esp.1": (8, "Ла Лига"),
    "ita.1": (23, "Серия А"),
    "ger.1": (35, "Бундеслига"),
    "uefa.champions": (7, "Лига Чемпионов"),
    "uefa.europa": (679, "Лига Европы"),
    "uefa.europa.conf": (848, "Лига Конференций"),
}

def _stat(comp_team: dict, names: tuple) -> float:
    for st in comp_team.get("statistics") or []:
        nm = str(st.get("name") or "").lower()
        if any(k in nm for k in names):
            try:
                return float(str(st.get("displayValue") or "0").replace("%", "").strip())
            except Exception:
                return 0.0
    return 0.0

def _canon_fb_team(raw_name: str, espn_id: int, existing_map: dict) -> tuple[int, str]:
    res = resolve_team(raw_name)
    ru_name = (res.get("name_ru") if res else "") or raw_name.strip()
    key = ru_name.lower().strip()
    if key in existing_map:
        return existing_map[key], ru_name
    new_id = int(espn_id or 0) + 900000
    existing_map[key] = new_id
    return new_id, ru_name

def _fetch_day_league(task):
    code, lid, lname, d_str = task
    try:
        r = requests.get(f"https://{HOST}/apis/site/v2/sports/soccer/{code}/scoreboard?dates={d_str}", headers=HEADERS, timeout=9)
        if r.status_code != 200:
            return []
        return [(lid, lname, ev) for ev in (r.json().get("events") or [])]
    except Exception:
        return []

def sync_fb_free(days_back: int = 14, days_ahead: int = 2):
    conn = sqlite3.connect(DB_PATH, timeout=15.0)
    conn.execute("PRAGMA journal_mode=WAL")

    # Карта существующих ID клубов (приоритет историческим ID < 900000 для единой склейки)
    existing_map = {}
    for tid, tnm in conn.execute("SELECT home_id, home_name FROM mc_matches WHERE home_name != '' ORDER BY home_id ASC").fetchall():
        k = str(tnm).lower().strip()
        if k not in existing_map:
            existing_map[k] = int(tid)
    for tid, tnm in conn.execute("SELECT away_id, away_name FROM mc_matches WHERE away_name != '' ORDER BY away_id ASC").fetchall():
        k = str(tnm).lower().strip()
        if k not in existing_map:
            existing_map[k] = int(tid)

    now_utc = datetime.now(timezone.utc)
    dates = [(now_utc + timedelta(days=d)).strftime("%Y%m%d") for d in range(-days_back, days_ahead + 1)]
    tasks = [(code, lid, lname, d_str) for code, (lid, lname) in LEAGUES.items() for d_str in dates]

    all_events = []
    with ThreadPoolExecutor(max_workers=8) as ex:
        for batch in ex.map(_fetch_day_league, tasks):
            all_events.extend(batch)

    upserted = 0
    for lid, lname, ev in all_events:
        eid = int(ev.get("id") or 0)
        if not eid:
            continue
        st_raw = str(((ev.get("status") or {}).get("type") or {}).get("state") or "")
        status = "finished" if st_raw == "post" else ("live" if st_raw == "in" else "notstarted")
        dt_iso = str(ev.get("date") or "")
        ts = int(datetime.fromisoformat(dt_iso.replace("Z", "+00:00")).timestamp()) if dt_iso else int(time.time())
        comp = (ev.get("competitions") or [{}])[0] or {}
        comps = comp.get("competitors") or []
        if len(comps) < 2:
            continue
        home = next((c for c in comps if c.get("homeAway") == "home"), comps[0])
        away = next((c for c in comps if c.get("homeAway") == "away"), comps[1])

        raw_hid = int((home.get("team") or {}).get("id") or 0)
        raw_aid = int((away.get("team") or {}).get("id") or 0)
        raw_hnm = str((home.get("team") or {}).get("shortDisplayName") or (home.get("team") or {}).get("displayName") or "")
        raw_anm = str((away.get("team") or {}).get("shortDisplayName") or (away.get("team") or {}).get("displayName") or "")
        hid, h_nm = _canon_fb_team(raw_hnm, raw_hid, existing_map)
        aid, a_nm = _canon_fb_team(raw_anm, raw_aid, existing_map)

        hs = int(home.get("score") or 0) if status == "finished" else None
        as_ = int(away.get("score") or 0) if status == "finished" else None

        has_stats = 1 if (status == "finished" and (home.get("statistics") or away.get("statistics"))) else 0
        conn.execute(
            """INSERT OR REPLACE INTO mc_matches
            (match_id, league_id, league_name, start_timestamp, status, home_id, away_id, home_name, away_name, home_score, away_score, stats_loaded)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (eid, lid, lname, ts, status, hid, aid, h_nm, a_nm, hs, as_, has_stats)
        )
        if has_stats:
            for is_h, tid, t_obj, gf, ga in [(1, hid, home, hs, as_), (0, aid, away, as_, hs)]:
                conn.execute(
                    """INSERT OR REPLACE INTO mc_match_stats
                    (match_id, team_id, is_home, goals_for, goals_against, xg, corners, yellow_cards, red_cards, fouls, shots_on_target, shots_total, offsides, possession)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (eid, tid, is_h, gf, ga, round(gf * 0.85 + _stat(t_obj, ("shotsontarget",)) * 0.12, 2),
                     int(_stat(t_obj, ("corner",))), int(_stat(t_obj, ("yellow",))), int(_stat(t_obj, ("red",))),
                     int(_stat(t_obj, ("foul",))), int(_stat(t_obj, ("shotsontarget", "shotsongoal"))),
                     int(_stat(t_obj, ("totalshots", "shots"))), int(_stat(t_obj, ("offside",))),
                     int(_stat(t_obj, ("possession",))))
                )
        upserted += 1

    conn.commit()
    conn.close()
    print(f"[OK] Бесплатный синк Футбола завершён: обработано матчей = {upserted} (0 платных токенов).")

if __name__ == "__main__":
    sync_fb_free(days_back=25, days_ahead=2)
