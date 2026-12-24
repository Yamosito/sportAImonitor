p1 = "/opt/sports_monitor/match_center_router.py"
s1 = open(p1, encoding="utf-8").read()

old_p = '''@router.get("/api/mc/atp/players")
async def api_mc_atp_players(q: str = ""):
    conn = get_conn()
    if q.strip():
        rows = conn.execute(
            "SELECT player_id, player_name, MIN(player_rank) as best_rank, COUNT(*) as matches "
            "FROM mc_atp_stats "
            "WHERE player_name LIKE ? "
            "GROUP BY player_id, player_name "
            "ORDER BY matches DESC LIMIT 40",
            (f"%{q.strip()}%",),
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT player_id, player_name, MIN(player_rank) as best_rank, COUNT(*) as matches "
            "FROM mc_atp_stats "
            "GROUP BY player_id, player_name "
            "HAVING matches >= 15 "
            "ORDER BY best_rank ASC, matches DESC LIMIT 120"
        ).fetchall()
    conn.close()
    return [dict(r) for r in rows]'''

new_p = '''@router.get("/api/mc/atp/players")
async def api_mc_atp_players(q: str = "", tour: str = "atp"):
    tbl = "mc_wta_stats" if tour.lower() == "wta" else "mc_atp_stats"
    conn = get_conn()
    if q.strip():
        rows = conn.execute(
            f"SELECT player_id, player_name, MIN(player_rank) as best_rank, COUNT(*) as matches "
            f"FROM {tbl} WHERE player_name LIKE ? GROUP BY player_id, player_name ORDER BY matches DESC LIMIT 40",
            (f"%{q.strip()}%",),
        ).fetchall()
    else:
        rows = conn.execute(
            f"SELECT player_id, player_name, MIN(player_rank) as best_rank, COUNT(*) as matches "
            f"FROM {tbl} GROUP BY player_id, player_name HAVING matches >= 15 ORDER BY best_rank ASC, matches DESC LIMIT 120"
        ).fetchall()
    conn.close()
    return [dict(r) for r in rows]'''

assert old_p in s1
s1 = s1.replace(old_p, new_p, 1)

s1 = s1.replace(
    'def _calc_atp_slice(conn, player_id: int, last_n: int = 20, surface: str = "ALL"):\n    q = "SELECT * FROM mc_atp_stats WHERE player_id = ?"',
    'def _calc_atp_slice(conn, player_id: int, last_n: int = 20, surface: str = "ALL", tbl: str = "mc_atp_stats"):\n    q = f"SELECT * FROM {tbl} WHERE player_id = ?"'
)
old_cmp = '''@router.get("/api/mc/atp/compare")
async def api_mc_atp_compare(p1_id: int, p2_id: int, last_n: int = 20, surface: str = "ALL"):
    conn = get_conn()
    r1 = conn.execute("SELECT player_name, MIN(player_rank) as rk FROM mc_atp_stats WHERE player_id=? GROUP BY player_name", (p1_id,)).fetchone()
    r2 = conn.execute("SELECT player_name, MIN(player_rank) as rk FROM mc_atp_stats WHERE player_id=? GROUP BY player_name", (p2_id,)).fetchone()
    if not r1 or not r2:
        conn.close()
        return JSONResponse({"error": "Игрок не найден"}, status_code=404)

    s1 = _calc_atp_slice(conn, p1_id, last_n, surface)
    s2 = _calc_atp_slice(conn, p2_id, last_n, surface)

    h2h = conn.execute(
        "SELECT tourney_date, tourney_name, surface, round, player_name, opp_name, won, score, aces, df "
        "FROM mc_atp_stats "
        "WHERE player_id = ? AND opp_id = ? "
        "ORDER BY tourney_date DESC LIMIT 10",
        (p1_id, p2_id),
    ).fetchall()'''

new_cmp = '''@router.get("/api/mc/atp/compare")
async def api_mc_atp_compare(p1_id: int, p2_id: int, last_n: int = 20, surface: str = "ALL", tour: str = "atp"):
    tbl = "mc_wta_stats" if tour.lower() == "wta" else "mc_atp_stats"
    conn = get_conn()
    r1 = conn.execute(f"SELECT player_name, MIN(player_rank) as rk FROM {tbl} WHERE player_id=? GROUP BY player_name", (p1_id,)).fetchone()
    r2 = conn.execute(f"SELECT player_name, MIN(player_rank) as rk FROM {tbl} WHERE player_id=? GROUP BY player_name", (p2_id,)).fetchone()
    if not r1 or not r2:
        conn.close()
        return JSONResponse({"error": "Игрок не найден"}, status_code=404)

    s1 = _calc_atp_slice(conn, p1_id, last_n, surface, tbl)
    s2 = _calc_atp_slice(conn, p2_id, last_n, surface, tbl)

    h2h = conn.execute(
        f"SELECT tourney_date, tourney_name, surface, round, player_name, opp_name, won, score, aces, df "
        f"FROM {tbl} WHERE player_id = ? AND opp_id = ? ORDER BY tourney_date DESC LIMIT 10",
        (p1_id, p2_id),
    ).fetchall()'''

assert old_cmp in s1
s1 = s1.replace(old_cmp, new_cmp, 1)

s1 = s1.replace(
    'def _find_atp_player_id(conn, raw_name: str):',
    'def _find_atp_player_id(conn, raw_name: str, tbl: str = "mc_atp_stats"):'
).replace(
    '"SELECT player_id, player_name, COUNT(*) as cnt FROM mc_atp_stats WHERE player_name LIKE ? GROUP BY player_id, player_name ORDER BY cnt DESC"',
    'f"SELECT player_id, player_name, COUNT(*) as cnt FROM {tbl} WHERE player_name LIKE ? GROUP BY player_id, player_name ORDER BY cnt DESC"'
)

old_sch = '''@router.get("/api/mc/atp/schedule")
async def api_mc_atp_schedule():
    conn = get_conn()
    raw_games = _scan_state_db_schedule(conn, "ATP")
    out = []
    for g in raw_games:
        p1_id = _find_atp_player_id(conn, g["home_raw"])
        p2_id = _find_atp_player_id(conn, g["away_raw"])'''

new_sch = '''@router.get("/api/mc/atp/schedule")
async def api_mc_atp_schedule(tour: str = "atp"):
    tbl = "mc_wta_stats" if tour.lower() == "wta" else "mc_atp_stats"
    conn = get_conn()
    raw_games = _scan_state_db_schedule(conn, "ATP")
    out = []
    for g in raw_games:
        lg_l = (g.get("league") or "").lower()
        if tour.lower() == "wta" and "atp" in lg_l:
            continue
        if tour.lower() == "atp" and "wta" in lg_l:
            continue
        p1_id = _find_atp_player_id(conn, g["home_raw"], tbl)
        p2_id = _find_atp_player_id(conn, g["away_raw"], tbl)'''

assert old_sch in s1
s1 = s1.replace(old_sch, new_sch, 1)
compile(s1, p1, "exec")
open(p1, "w", encoding="utf-8").write(s1)

p2 = "/opt/sports_monitor/auditor.py"
s2 = open(p2, encoding="utf-8").read()
idx_a = s2.find("async def _fetch_tennis_finals")
idx_b = s2.find("async def audit_strategy_signals", idx_a)
assert idx_a != -1 and idx_b != -1
s2_sub = s2[idx_a:idx_b].replace("tennis/atp/scoreboard", "tennis/wta/scoreboard")
s2_new = s2[:idx_b] + s2_sub.replace("async def _fetch_tennis_finals", "async def _fetch_wta_finals") + s2[idx_b:]
s2_new = s2_new.replace("ten_res = await _fetch_tennis_finals(session)", "ten_res = {**(await _fetch_tennis_finals(session)), **(await _fetch_wta_finals(session))}")
s2_new = s2_new.replace("_fetch_tennis_finals(session),", "_fetch_tennis_finals(session),\n        _fetch_wta_finals(session),")
s2_new = s2_new.replace("nhl_res, fb_res, ten_res, khl_res = await asyncio.gather(", "nhl_res, fb_res, ten_res, wta_res, khl_res = await asyncio.gather(")
s2_new = s2_new.replace("t_obj = ten_res.get(event_id)", "t_obj = ten_res.get(event_id) or wta_res.get(event_id)")
compile(s2_new, p2, "exec")
open(p2, "w", encoding="utf-8").write(s2_new)
print("[OK] Шаг 2/3: бэкенд Матч-центра и аудитор обновлены для WTA")
