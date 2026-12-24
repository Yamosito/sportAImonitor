import json
import os
import sqlite3
import time
from datetime import datetime, timedelta
import requests

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(BASE_DIR, "state.db")
ENV_PATH = os.path.join(BASE_DIR, ".env")
RAPIDAPI_HOST = "sofascore.p.rapidapi.com"
MAX_MONTHLY_REQUESTS = 480


def load_api_key():
    key = os.getenv("RAPIDAPI_KEY", "").strip()
    if key:
        return key
    if os.path.exists(ENV_PATH):
        with open(ENV_PATH, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                if k.strip() == "RAPIDAPI_KEY":
                    return v.strip().strip('"').strip("'")
    return ""


def get_headers():
    key = load_api_key()
    if not key:
        raise RuntimeError("RAPIDAPI_KEY не найден ни в окружении, ни в файле .env")
    return {
        "x-rapidapi-key": key,
        "x-rapidapi-host": RAPIDAPI_HOST,
    }


TOP_LEAGUES = {
    203: "РПЛ",
    17: "АПЛ",
    8: "Ла Лига",
    23: "Серия А",
    35: "Бундеслига",
    34: "Лига 1",
    7: "Лига Чемпионов",
    679: "Лига Европы",
    18: "Чемпионшип",
    37: "Эредивизи",
}

# categoryId в Sofascore (1 запрос = все турниры страны за дату)
CATEGORY_IDS = [
    21,    # Россия (РПЛ)
    1,     # Англия (АПЛ + Чемпионшип)
    32,    # Испания (Ла Лига)
    31,    # Италия (Серия А)
    30,    # Германия (Бундеслига)
    7,     # Франция (Лига 1)
    1465,  # Еврокубки (ЛЧ + ЛЕ)
    35,    # Нидерланды (Эредивизи)
]


def get_conn():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_mc_tables():
    conn = get_conn()
    c = conn.cursor()
    c.execute("""
        CREATE TABLE IF NOT EXISTS mc_api_quota (
            month_key TEXT PRIMARY KEY,
            requests_used INTEGER DEFAULT 0
        )
    """)
    c.execute("""
        CREATE TABLE IF NOT EXISTS mc_matches (
            match_id INTEGER PRIMARY KEY,
            league_id INTEGER,
            league_name TEXT,
            start_timestamp INTEGER,
            status TEXT,
            home_id INTEGER,
            home_name TEXT,
            away_id INTEGER,
            away_name TEXT,
            home_score INTEGER,
            away_score INTEGER,
            referee_name TEXT,
            referee_yellow_avg REAL,
            referee_red_avg REAL,
            referee_games INTEGER,
            injuries_json TEXT,
            stats_loaded INTEGER DEFAULT 0
        )
    """)
    c.execute("""
        CREATE TABLE IF NOT EXISTS mc_match_stats (
            match_id INTEGER,
            team_id INTEGER,
            is_home INTEGER,
            goals_for INTEGER,
            goals_against INTEGER,
            xg REAL,
            corners INTEGER,
            yellow_cards INTEGER,
            red_cards INTEGER,
            fouls INTEGER,
            shots_on_target INTEGER,
            shots_total INTEGER,
            offsides INTEGER,
            possession INTEGER,
            PRIMARY KEY (match_id, team_id)
        )
    """)
    for col_def in ("big_chances INTEGER DEFAULT 0", "saves INTEGER DEFAULT 0", "passes INTEGER DEFAULT 0", "tackles INTEGER DEFAULT 0"):
        try:
            c.execute(f"ALTER TABLE mc_match_stats ADD COLUMN {col_def}")
        except Exception:
            pass
    conn.commit()
    conn.close()


def check_and_increment_quota():
    month_key = datetime.now().strftime("%Y-%m")
    conn = get_conn()
    row = conn.execute(
        "SELECT requests_used FROM mc_api_quota WHERE month_key = ?",
        (month_key,),
    ).fetchone()
    used = row["requests_used"] if row else 0
    if used >= MAX_MONTHLY_REQUESTS:
        conn.close()
        print(f"[QUOTA STOP] Достигнут лимит {used}/{MAX_MONTHLY_REQUESTS} запросов за {month_key}")
        return False
    conn.execute(
        """
        INSERT INTO mc_api_quota (month_key, requests_used) VALUES (?, 1)
        ON CONFLICT(month_key) DO UPDATE SET requests_used = requests_used + 1
        """,
        (month_key,),
    )
    conn.commit()
    conn.close()
    return True


def api_get(endpoint, params=None):
    try:
        headers = get_headers()
    except RuntimeError as e:
        print(f"[CONFIG ERROR] {e}")
        return None

    if not check_and_increment_quota():
        return None
    url = f"https://{RAPIDAPI_HOST}/{endpoint}"
    try:
        resp = requests.get(url, headers=headers, params=params, timeout=15)
        time.sleep(1.1)
        if resp.status_code == 200:
            return resp.json()
        if resp.status_code != 204: print(f"[API ERROR] {endpoint} -> {resp.status_code}: {resp.text[:120]}")
    except Exception as e:
        print(f"[REQ EXCEPTION] {endpoint}: {e}")
    return None


def sync_matches_by_category(cat_id, date_str):
    data = api_get("tournaments/get-scheduled-events", {"categoryId": cat_id, "date": date_str})
    if not data or "events" not in data:
        return 0

    conn = get_conn()
    c = conn.cursor()
    saved = 0
    for ev in data["events"]:
        ut_id = ev.get("tournament", {}).get("uniqueTournament", {}).get("id")
        if ut_id not in TOP_LEAGUES:
            continue

        match_id = ev["id"]
        status = ev.get("status", {}).get("type", "notstarted")
        home = ev["homeTeam"]
        away = ev["awayTeam"]
        h_score = ev.get("homeScore", {}).get("current")
        a_score = ev.get("awayScore", {}).get("current")

        c.execute(
            """
            INSERT INTO mc_matches (
                match_id, league_id, league_name, start_timestamp, status,
                home_id, home_name, away_id, away_name, home_score, away_score
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(match_id) DO UPDATE SET
                status=excluded.status,
                home_score=excluded.home_score,
                away_score=excluded.away_score
            """,
            (
                match_id,
                ut_id,
                TOP_LEAGUES[ut_id],
                ev.get("startTimestamp"),
                status,
                home["id"],
                home["name"],
                away["id"],
                away["name"],
                h_score,
                a_score,
            ),
        )
        saved += 1
    conn.commit()
    conn.close()
    if saved > 0:
        print(f"[{date_str} | cat={cat_id}] Сохранено матчей ТОП-10: {saved}")
    return saved


def enrich_match_details(match_id):
    detail = api_get("matches/detail", {"matchId": match_id})
    ref_name, ref_y, ref_r, ref_g = None, None, None, None
    if detail and "event" in detail:
        ref = detail["event"].get("referee")
        if ref:
            ref_name = ref.get("name")
            ref_g = ref.get("games", 0)
            if ref_g and ref_g > 0:
                ref_y = round(ref.get("yellowCards", 0) / ref_g, 2)
                ref_r = round(ref.get("redCards", 0) / ref_g, 2)

    lineups = api_get("matches/get-lineups", {"matchId": match_id})
    injuries = {"home": [], "away": []}
    if lineups:
        for side in ("home", "away"):
            for m in lineups.get(side, {}).get("missingPlayers", []):
                p_name = m.get("player", {}).get("name")
                reason = m.get("type", "Травма/Дисквал.")
                if p_name:
                    injuries[side].append(f"{p_name} ({reason})")

    conn = get_conn()
    conn.execute(
        """
        UPDATE mc_matches
        SET referee_name=?, referee_yellow_avg=?, referee_red_avg=?,
            referee_games=?, injuries_json=?
        WHERE match_id=?
        """,
        (
            ref_name,
            ref_y,
            ref_r,
            ref_g,
            json.dumps(injuries, ensure_ascii=False),
            match_id,
        ),
    )
    conn.commit()
    conn.close()


def _num(val):
    if val is None:
        return 0
    if isinstance(val, (int, float)):
        return val
    s = str(val).replace("%", "").strip()
    try:
        return float(s) if "." in s else int(s)
    except ValueError:
        return 0


def sync_finished_stats(limit=10):
    conn = get_conn()
    rows = conn.execute(
        """
        SELECT match_id, home_id, away_id, home_score, away_score
        FROM mc_matches
        WHERE status='finished' AND stats_loaded=0
        ORDER BY start_timestamp DESC LIMIT ?
        """,
        (limit,),
    ).fetchall()

    for r in rows:
        match_id = r["match_id"]
        stats_data = api_get("matches/get-statistics", {"matchId": match_id})
        if not stats_data or "statistics" not in stats_data:
            conn.execute("UPDATE mc_matches SET stats_loaded=-1 WHERE match_id=?", (match_id,))
            conn.commit()
            continue

        all_p = next((p for p in stats_data["statistics"] if p.get("period") == "ALL"), None)
        if not all_p:
            continue

        h_map, a_map = {}, {}
        for grp in all_p.get("groups", []):
            for item in grp.get("statisticsItems", []):
                k = item.get("key") or item.get("name", "").lower()
                h_map[k] = _num(item.get("home"))
                a_map[k] = _num(item.get("away"))

        for is_home, tid, gf, ga, smap in [
            (1, r["home_id"], r["home_score"] or 0, r["away_score"] or 0, h_map),
            (0, r["away_id"], r["away_score"] or 0, r["home_score"] or 0, a_map),
        ]:
            conn.execute(
                """
                INSERT OR REPLACE INTO mc_match_stats (
                    match_id, team_id, is_home, goals_for, goals_against,
                    xg, corners, yellow_cards, red_cards, fouls,
                    shots_on_target, shots_total, offsides, possession,
                    big_chances, saves, passes, tackles
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    match_id,
                    tid,
                    is_home,
                    gf,
                    ga,
                    smap.get("expectedGoals", 0),
                    smap.get("cornerKicks", 0),
                    smap.get("yellowCards", 0),
                    smap.get("redCards", 0),
                    smap.get("fouls", 0),
                    smap.get("shotsOnGoal", 0),
                    smap.get("totalShotsOnGoal", 0),
                    smap.get("offsides", 0),
                    smap.get("ballPossession", 0),
                    smap.get("bigChanceCreated", 0) or smap.get("bigChances", 0),
                    smap.get("goalkeeperSaves", 0),
                    smap.get("passes", 0) or smap.get("accuratePasses", 0),
                    smap.get("totalTackle", 0) or smap.get("tackles", 0),
                ),
            )

        conn.execute("UPDATE mc_matches SET stats_loaded=1 WHERE match_id=?", (match_id,))
        conn.commit()
        print(f"[STATS OK] Загружена статистика матча {match_id}")
    conn.close()


def run_daily_sync(days_back=1, stats_limit=6):
    init_mc_tables()
    today = datetime.now()
    # Забираем вчера (-1), сегодня (0) и завтра (+1), чтобы сразу видеть ночные матчи после 00:00 МСК
    for delta in range(-days_back, 2):
        d_str = (today + timedelta(days=delta)).strftime("%Y-%m-%d")
        for cid in CATEGORY_IDS:
            sync_matches_by_category(cid, d_str)
    sync_finished_stats(limit=stats_limit)


if __name__ == "__main__":
    run_daily_sync(days_back=2, stats_limit=10)
