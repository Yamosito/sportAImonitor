import asyncio
import logging
import sqlite3
import subprocess
from datetime import datetime, timedelta, timezone
import aiohttp
from db import DB_PATH, get_pending_predictions, update_prediction_status, get_accuracy_stats

def _fetch_khl_finals() -> dict:
    finals = {}
    try:
        with sqlite3.connect(DB_PATH) as conn:
            cols = {r[1] for r in conn.execute("PRAGMA table_info(mc_khl_stats)").fetchall()}
            if "shots" in cols:
                rows = conn.execute(
                    "SELECT game_id, date_str, team_name, opp_team_name, score, opp_score, shots, opp_shots, pim, opp_pim "
                    "FROM mc_khl_stats WHERE is_home = 1 ORDER BY date_ts DESC LIMIT 250"
                ).fetchall()
            else:
                rows = [(r[0], r[1], r[2], r[3], r[4], r[5], 0, 0) for r in conn.execute(
                    "SELECT game_id, date_str, team_name, opp_team_name, score, opp_score "
                    "FROM mc_khl_stats WHERE is_home = 1 ORDER BY date_ts DESC LIMIT 250"
                ).fetchall()]
            for gid, dt, h_tm, a_tm, hs, as_, sh1, sh2, p1, p2 in rows:
                val = {"h": int(hs), "a": int(as_), "s1": int(sh1 or 0), "s2": int(sh2 or 0), "p1": int(p1 or 0), "p2": int(p2 or 0)}
                finals[str(gid)] = val
                finals[f"{dt}_{h_tm}_{a_tm}"] = val
    except Exception as e:
        logging.debug(f"KHL db finals err: {e}")

    # Дополнительно подтягиваем свежие результаты с календарей клубов, если матч ещё не попал в mc_khl_stats
    try:
        import requests
        from train_khl import KHL_CLUBS, fetch_club_games
        with sqlite3.connect(DB_PATH) as conn:
            pend = conn.execute(
                "SELECT DISTINCT event_id FROM predictions_log WHERE sport = 'KHL' AND status = 'PENDING'"
            ).fetchall()
        missing_teams = set()
        for (eid,) in pend:
            if eid and eid not in finals and "_" in str(eid):
                parts = str(eid).split("_")
                if len(parts) >= 3:
                    missing_teams.add(parts[1].strip())
        if missing_teams:
            sess = requests.Session()
            for tm in missing_teams:
                slug = KHL_CLUBS.get(tm)
                if not slug:
                    continue
                for g in fetch_club_games(sess, tm, slug):
                    k = f"{g['date']}_{g['home']}_{g['away']}"
                    finals[k] = (int(g["h_score"]), int(g["a_score"]))
    except Exception as e:
        logging.debug(f"KHL live fetch finals err: {e}")

    return finals

async def _fetch_nhl_finals(session: aiohttp.ClientSession) -> dict:
    host = "api-web." + "nhle" + ".com"
    now_utc = datetime.now(timezone.utc)
    finals = {}
    for delta in (0, 1, 2):
        d = (now_utc - timedelta(days=delta)).strftime("%Y-%m-%d")
        try:
            async with session.get(f"https://{host}/v1/score/{d}", timeout=10) as resp:
                if resp.status != 200:
                    continue
                data = await resp.json()
            for g in data.get("games", []):
                if g.get("gameState") in ("FINAL", "OFF"):
                    gid = str(g["id"])
                    h = int(g["homeTeam"].get("score", 0))
                    a = int(g["awayTeam"].get("score", 0))
                    finals[gid] = (h, a)
        except Exception:
            continue
    return finals

async def _fetch_fb_finals(session: aiohttp.ClientSession) -> dict:
    host = "site.api." + "espn" + ".com"
    leagues = ["eng.1", "ger.1", "ita.1", "esp.1", "fra.1", "uefa.champions"]
    finals = {}
    now_utc = datetime.now(timezone.utc)
    for code in leagues:
        for delta in (0, 1, 2):
            d_str = (now_utc - timedelta(days=delta)).strftime("%Y%m%d")
            try:
                async with session.get(f"https://{host}/apis/site/v2/sports/soccer/{code}/scoreboard?dates={d_str}", timeout=10) as resp:
                    if resp.status != 200:
                        continue
                    data = await resp.json()
                for ev in data.get("events", []):
                    if ev.get("status", {}).get("type", {}).get("state") == "post":
                        eid = str(ev["id"])
                        comps = ev.get("competitions", [{}])[0].get("competitors", [])
                        if len(comps) >= 2:
                            home = next((c for c in comps if c.get("homeAway") == "home"), comps[0])
                            away = next((c for c in comps if c.get("homeAway") == "away"), comps[1])
                            h_score = int(home.get("score", 0))
                            a_score = int(away.get("score", 0))
                            yellows, corners = 0, 0
                            for comp_team in (home, away):
                                for st in comp_team.get("statistics", []):
                                    nm = str(st.get("name", "")).lower()
                                    val = st.get("displayValue", "0")
                                    try:
                                        ival = int(float(val))
                                    except Exception:
                                        ival = 0
                                    if "yellow" in nm:
                                        yellows += ival
                                    elif "corner" in nm:
                                        corners += ival
                            finals[eid] = {"h": h_score, "a": a_score, "yellows": yellows, "corners": corners}
            except Exception:
                continue
    return finals

async def _fetch_tennis_finals(session: aiohttp.ClientSession) -> dict:
    host = "site.api." + "espn" + ".com"
    finals = {}
    now_utc = datetime.now(timezone.utc)
    for delta in (0, 1, 2):
        d_str = (now_utc - timedelta(days=delta)).strftime("%Y%m%d")
        try:
            async with session.get(f"https://{host}/apis/site/v2/sports/tennis/atp/scoreboard?dates={d_str}", timeout=10) as resp:
                if resp.status != 200:
                    continue
                data = await resp.json()
            for ev in data.get("events", []):
                for grp in ev.get("groupings", []):
                    for comp in grp.get("competitions", []):
                        if comp.get("status", {}).get("type", {}).get("state") == "post":
                            cid = str(comp.get("id", ""))
                            competitors = comp.get("competitors", [])
                            if len(competitors) >= 2:
                                c1, c2 = competitors[0], competitors[1]
                                w1 = bool(c1.get("winner", False))
                                s1 = c1.get("linescores", [])
                                s2 = c2.get("linescores", [])
                                tot_games = 0
                                set1_w1 = None
                                for idx_s, (ls1, ls2) in enumerate(zip(s1, s2)):
                                    g1 = int(ls1.get("value", 0))
                                    g2 = int(ls2.get("value", 0))
                                    tot_games += (g1 + g2)
                                    if idx_s == 0:
                                        set1_w1 = (g1 > g2)
                                score_txt = " ".join(f"{int(a.get('value',0))}:{int(b.get('value',0))}" for a, b in zip(s1, s2)) or ("2:0" if w1 else "0:2")
                                finals[cid] = {"w1": w1, "tot_games": tot_games, "set1_w1": set1_w1, "score_txt": score_txt}
        except Exception:
            continue
    return finals

async def _fetch_wta_finals(session: aiohttp.ClientSession) -> dict:
    host = "site.api." + "espn" + ".com"
    finals = {}
    now_utc = datetime.now(timezone.utc)
    for delta in (0, 1, 2):
        d_str = (now_utc - timedelta(days=delta)).strftime("%Y%m%d")
        try:
            async with session.get(f"https://{host}/apis/site/v2/sports/tennis/wta/scoreboard?dates={d_str}", timeout=10) as resp:
                if resp.status != 200:
                    continue
                data = await resp.json()
            for ev in data.get("events", []):
                for grp in ev.get("groupings", []):
                    for comp in grp.get("competitions", []):
                        if comp.get("status", {}).get("type", {}).get("state") == "post":
                            cid = str(comp.get("id", ""))
                            competitors = comp.get("competitors", [])
                            if len(competitors) >= 2:
                                c1, c2 = competitors[0], competitors[1]
                                w1 = bool(c1.get("winner", False))
                                s1 = c1.get("linescores", [])
                                s2 = c2.get("linescores", [])
                                tot_games = 0
                                set1_w1 = None
                                for idx_s, (ls1, ls2) in enumerate(zip(s1, s2)):
                                    g1 = int(ls1.get("value", 0))
                                    g2 = int(ls2.get("value", 0))
                                    tot_games += (g1 + g2)
                                    if idx_s == 0:
                                        set1_w1 = (g1 > g2)
                                score_txt = " ".join(f"{int(a.get('value',0))}:{int(b.get('value',0))}" for a, b in zip(s1, s2)) or ("2:0" if w1 else "0:2")
                                finals[cid] = {"w1": w1, "tot_games": tot_games, "set1_w1": set1_w1, "score_txt": score_txt}
        except Exception:
            continue
    return finals

async def audit_strategy_signals(session: aiohttp.ClientSession, nhl_res: dict, fb_res: dict) -> list[str]:
    try:
        with sqlite3.connect(DB_PATH) as conn:
            conn.row_factory = sqlite3.Row
            cols = [r[1] for r in conn.execute("PRAGMA table_info(strategy_signals)").fetchall()]
            if not cols:
                return []
            if "status" not in cols:
                conn.execute("ALTER TABLE strategy_signals ADD COLUMN status TEXT DEFAULT 'PENDING'")
            if "final_score" not in cols:
                conn.execute("ALTER TABLE strategy_signals ADD COLUMN final_score TEXT")
            conn.commit()
            rows = conn.execute(
                "SELECT id, scan_date, sport, league, event_id, home_team, away_team, strategy_id, strategy_name, win_rate, market_odd FROM strategy_signals WHERE status IS NULL OR status = 'PENDING'"
            ).fetchall()
    except Exception as e:
        logging.debug(f"Strategy audit table check: {e}")
        return []

    if not rows:
        return []

    ten_res = {**(await _fetch_tennis_finals(session)), **(await _fetch_wta_finals(session))}
    checked_lines = []

    with sqlite3.connect(DB_PATH) as conn:
        for r in rows:
            sid = r["strategy_id"]
            eid = str(r["event_id"] or "")
            raw_eid = eid.split("_")[-1] if "_" in eid else eid
            won = None
            score_str = ""

            if sid.startswith("FB_") or sid.startswith("MC_FB_"):
                st = fb_res.get(raw_eid) or fb_res.get(eid)
                if not st:
                    continue
                h, a = st["h"], st["a"]
                score_str = f"{h}:{a}"
                if sid == "FB_ELO_HOME_1X":
                    won = (h >= a)
                elif sid == "FB_GOALS_O15":
                    won = ((h + a) >= 2)
                elif sid == "FB_HOME_ITB15":
                    won = (h >= 2)
                elif sid == "FB_YELLOWS_O35":
                    if st["yellows"] == 0 and st["corners"] == 0:
                        continue
                    won = (st["yellows"] >= 4)
                    score_str = f"{h}:{a} (ЖК: {st['yellows']})"
                elif sid in ("FB_CORNERS_O85", "MC_FB_CORNERS_O85"):
                    if st["corners"] == 0: continue
                    won = (st["corners"] >= 9)
                    score_str = f"{h}:{a} (Угл: {st['corners']})"
                elif sid == "MC_FB_YELLOWS_O35":
                    if st["yellows"] == 0 and st["corners"] == 0: continue
                    won = (st["yellows"] >= 4)
                    score_str = f"{h}:{a} (ЖК: {st['yellows']})"
                elif sid == "MC_FB_GOALS_O25":
                    won = ((h + a) >= 3)
                elif sid == "MC_FB_OZ":
                    won = (h > 0 and a > 0)
                elif sid in ("MC_FB_SOT_O85", "MC_FB_FOULS_O235"):
                    if not raw_eid.isdigit(): continue
                    ms_r = conn.execute("SELECT SUM(shots_on_target), SUM(fouls) FROM mc_match_stats WHERE match_id = ?", (int(raw_eid),)).fetchone()
                    if not ms_r or not ms_r[0]: continue
                    sot_tot, fl_tot = int(ms_r[0] or 0), int(ms_r[1] or 0)
                    won = (sot_tot >= 9) if sid == "MC_FB_SOT_O85" else (fl_tot >= 24)
                    score_str = f"{h}:{a} ({'В створ: ' + str(sot_tot) if sid == 'MC_FB_SOT_O85' else 'Фолы: ' + str(fl_tot)})"

            elif sid.startswith("NHL_"):
                st = nhl_res.get(raw_eid) or nhl_res.get(eid)
                if not st:
                    continue
                h, a = st
                score_str = f"{h}:{a}"
                if sid == "NHL_GOALS_O45":
                    won = ((h + a) >= 5)
                elif sid == "NHL_GOALS_O50":
                    if (h + a) == 5:
                        conn.execute("UPDATE strategy_signals SET status = 'PUSH', final_score = ? WHERE id = ?", (score_str, r["id"]))
                        checked_lines.append(f"↩️ [{r['league']}] {r['home_team']} — {r['away_team']} | {r['strategy_name']} | Возврат <code>{score_str}</code>")
                        continue
                    won = ((h + a) >= 6)

            elif sid.startswith("KHL_") or sid.startswith("VAL_KHL_") or sid.startswith("MC_KHL_"):
                k_map = _fetch_khl_finals()
                st = k_map.get(eid) or k_map.get(f"{r['scan_date']}_{r['home_team']}_{r['away_team']}")
                if not st:
                    continue
                h, a = (st["h"], st["a"]) if isinstance(st, dict) else st
                s1 = st.get("s1", 0) if isinstance(st, dict) else 0
                s2 = st.get("s2", 0) if isinstance(st, dict) else 0
                score_str = f"{h}:{a}"
                if sid == "MC_KHL_SOG_O585":
                    if (s1 + s2) == 0:
                        continue
                    won = ((s1 + s2) >= 59)
                    score_str = f"{h}:{a} (Броски: {s1}:{s2})"
                elif sid == "MC_KHL_SOG_P1":
                    if (s1 + s2) == 0:
                        continue
                    won = (s1 > s2)
                    score_str = f"{h}:{a} (Броски: {s1}:{s2})"
                elif sid == "MC_KHL_PIM_O125":
                    pm = (st.get("p1", 0) + st.get("p2", 0)) if isinstance(st, dict) else 0
                    if pm == 0: continue
                    won = (pm >= 13)
                    score_str = f"{h}:{a} (Штраф: {pm} мин)"
                elif sid == "MC_KHL_SOG_P2":
                    if (s1 + s2) == 0:
                        continue
                    won = (s2 > s1)
                    score_str = f"{h}:{a} (Броски: {s1}:{s2})"
                else:
                    won = ((h + a) >= 5) if sid in ("KHL_GOALS_O45", "VAL_KHL_TOTAL", "MC_KHL_TOTAL_O45") else (h >= a)

            elif sid.startswith("TEN_"):
                st = ten_res.get(raw_eid) or ten_res.get(eid)
                if not st:
                    continue
                score_str = st["score_txt"]
                if sid == "TEN_ELO_FAV_WIN":
                    won = st["w1"]
                elif sid == "TEN_FAV_SET1_WIN":
                    if st["set1_w1"] is None:
                        continue
                    won = st["set1_w1"]
                elif sid == "TEN_FAST_OVER_195":
                    if st["tot_games"] == 0:
                        continue
                    won = (st["tot_games"] >= 20)
                    score_str = f"{st['score_txt']} ({st['tot_games']} геймов)"

            if won is None:
                continue

            status = "WIN" if won else "LOSS"
            mark = "✅" if won else "❌"
            conn.execute("UPDATE strategy_signals SET status = ?, final_score = ? WHERE id = ?", (status, score_str, r["id"]))
            checked_lines.append(
                f"{mark} [{r['league']}] {r['home_team']} — {r['away_team']} — <b>{r['strategy_name']}</b> | Счёт <code>{score_str}</code>"
            )
        conn.commit()

    return checked_lines

def get_strategy_accuracy_summary() -> str:
    try:
        with sqlite3.connect(DB_PATH) as conn:
            cur = conn.execute("""
                SELECT COUNT(*), SUM(CASE WHEN status = 'WIN' THEN 1 ELSE 0 END)
                FROM strategy_signals
                WHERE status IN ('WIN', 'LOSS') AND COALESCE(signal_type, 'STRATEGY') != 'MC_INSIGHT'
            """)
            tot, wins = cur.fetchone()
            if tot and tot > 0:
                wins = wins or 0
                return f"{wins}/{tot} ({wins/tot*100:.1f}%)"
    except Exception:
        pass
    return "накапливается статистика"

async def run_nightly_audit(session: aiohttp.ClientSession) -> str:
    nhl_res, fb_res, ten_res, wta_res, khl_res = await asyncio.gather(
        _fetch_nhl_finals(session),
        _fetch_fb_finals(session),
        _fetch_tennis_finals(session),
        _fetch_wta_finals(session),
        asyncio.to_thread(_fetch_khl_finals),
    )

    pending = get_pending_predictions()
    ml_checked = []
    for row_id, sport, league, event_id, match_name, market, prob in pending:
        if sport == "TENNIS":
            t_obj = ten_res.get(event_id) or wta_res.get(event_id)
            if not t_obj:
                continue
            p1_part = match_name.split("—")[0].strip().lower() if "—" in match_name else ""
            fav_is_p1 = bool(p1_part and p1_part in market.lower())
            won = t_obj["w1"] if fav_is_p1 else (not t_obj["w1"])
            sc_txt = t_obj["score_txt"]
            status = "WIN" if won else "LOSS"
            mark = "✅" if won else "❌"
            update_prediction_status(row_id, status, sc_txt)
            ml_checked.append(f"{mark} [{league}] {match_name} — <b>{market}</b> ({prob:.0f}%) | Счёт <code>{sc_txt}</code>")
            continue

        if sport == "NHL":
            score = nhl_res.get(event_id)
        elif sport == "KHL":
            k_obj = khl_res.get(event_id)
            score = (k_obj["h"], k_obj["a"]) if isinstance(k_obj, dict) else k_obj
        else:
            fb_obj = fb_res.get(event_id)
            score = (fb_obj["h"], fb_obj["a"]) if fb_obj else None
        if not score:
            continue
        h, a = score
        won = False
        if market == "П1":
            won = h > a
        elif market == "ТБ 2.5":
            won = (h + a) >= 3
        elif market == "ТБ 4.5":
            won = (h + a) >= 5
        elif market in ("ОЗ", "ОЗ (Да)"):
            won = (h > 0 and a > 0)
        elif market == "П2":
            won = a > h
        elif market == "ТБ 5.5":
            won = (h + a) >= 6

        status = "WIN" if won else "LOSS"
        mark = "✅" if won else "❌"
        update_prediction_status(row_id, status, f"{h}:{a}")
        ml_checked.append(f"{mark} [{league}] {match_name} — <b>{market}</b> ({prob:.0f}%) | Счёт <code>{h}:{a}</code>")

    strat_checked = await audit_strategy_signals(session, nhl_res, fb_res)

    if not ml_checked and not strat_checked:
        return ""

    parts = ["📋 <b>НОЧНОЙ АУДИТ СИГНАЛОВ | ЕДИНЫЙ КОНТУР</b>"]
    if strat_checked:
        parts.append("\n🎯 <b>Итоги по стратегиям:</b>")
        parts.extend(strat_checked[:20])
        parts.append(f"📊 <b>Живая проходимость стратегий:</b> {get_strategy_accuracy_summary()}")

    if ml_checked:
        parts.append("\n🤖 <b>Итоги моделей CatBoost + xG:</b>")
        parts.extend(ml_checked[:15])
        parts.append(f"📈 <b>Точность ML-модели (30 дн.):</b> {get_accuracy_stats(30)}")

    parts.append("\n<i>Все результаты зафиксированы в state.db и отображаются на веб-дашборде.</i>")
    return "\n".join(parts)

async def retrain_models_job():
    logging.info("[ML] Запуск планового переобучения CatBoost...")
    proc = await asyncio.create_subprocess_exec(
        "/opt/sports_monitor/venv/bin/python", "/opt/sports_monitor/train_ml.py",
        stdout=subprocess.PIPE, stderr=subprocess.PIPE
    )
    await proc.communicate()
    from ml_predictor import predictor
    predictor.reload_models()
    logging.info("[ML] Модели CatBoost успешно обновлены в памяти!")
