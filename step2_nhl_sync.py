#!/usr/bin/env python3
import os, sqlite3, time, requests
from datetime import datetime, timedelta, timezone

DB_PATH = "/opt/sports_monitor/state.db"
HOST = "api-web." + "nhle" + ".com"
HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}

def _to_int(v):
    try: return int(float(v or 0))
    except Exception: return 0

def _to_float(v):
    try: return float(v or 0)
    except Exception: return 0.0

def sync_nhl_recent(days_back: int = 45):
    conn = sqlite3.connect(DB_PATH, timeout=15.0)
    conn.execute("PRAGMA journal_mode=WAL")
    existing = {str(r[0]) for r in conn.execute("SELECT DISTINCT game_id FROM mc_nhl_stats").fetchall()}
    team_names = {int(r[0]): r[1] for r in conn.execute("SELECT DISTINCT team_id, team_name FROM mc_nhl_stats WHERE team_name != ''").fetchall()}

    now_utc = datetime.now(timezone.utc)
    sess = requests.Session()
    game_ids = []
    seen_g = set()

    for delta in range(1, days_back + 1, 7):
        d = (now_utc - timedelta(days=delta)).strftime("%Y-%m-%d")
        try:
            r = sess.get(f"https://{HOST}/v1/schedule/{d}", headers=HEADERS, timeout=10)
            if r.status_code != 200:
                continue
            for day_b in r.json().get("gameWeek", []):
                for g in day_b.get("games", []):
                    gid = str(g.get("id", ""))
                    if g.get("gameType") == 2 and g.get("gameState") in ("FINAL", "OFF") and gid and gid not in existing and gid not in seen_g:
                        seen_g.add(gid)
                        game_ids.append((gid, day_b.get("date", d)))
        except Exception:
            continue

    print(f"[NHL-SYNC] Найдено новых завершённых матчей НХЛ для загрузки: {len(game_ids)}")
    added = 0
    for gid, d_str in game_ids:
        try:
            r = sess.get(f"https://{HOST}/v1/gamecenter/{gid}/landing", headers=HEADERS, timeout=10)
            if r.status_code != 200:
                continue
            data = r.json()
            ht, at = data.get("homeTeam") or {}, data.get("awayTeam") or {}
            hid, aid = _to_int(ht.get("id")), _to_int(at.get("id"))
            if not hid or not aid:
                continue
            h_name = team_names.get(hid) or f"{(ht.get('placeName') or {}).get('default', '')} {(ht.get('commonName') or {}).get('default', '')}".strip() or ht.get("abbrev", "")
            a_name = team_names.get(aid) or f"{(at.get('placeName') or {}).get('default', '')} {(at.get('commonName') or {}).get('default', '')}".strip() or at.get("abbrev", "")
            hs, as_ = _to_int(ht.get("score")), _to_int(at.get("score"))
            h_sog, a_sog = _to_int(ht.get("sog")), _to_int(at.get("sog"))

            # Парсим командную статистику из /right-rail (PP, PIM, Hits, Blocks, FO%, Giveaways, Takeaways)
            st_map = {hid: {}, aid: {}}
            rr_stats = []
            try:
                rr = sess.get(f"https://{HOST}/v1/gamecenter/{gid}/right-rail", headers=HEADERS, timeout=10)
                if rr.status_code == 200:
                    rr_stats = rr.json().get("teamGameStats") or []
            except Exception:
                pass
            for item in rr_stats:
                cat = str(item.get("category") or "")
                hv, av = item.get("homeValue"), item.get("awayValue")
                if cat == "powerPlay" and isinstance(hv, str) and "/" in hv:
                    st_map[hid]["pp_g"], st_map[hid]["pp_o"] = map(_to_int, hv.split("/")[:2])
                    st_map[aid]["pp_g"], st_map[aid]["pp_o"] = map(_to_int, av.split("/")[:2])
                elif cat == "pim":
                    st_map[hid]["pim"], st_map[aid]["pim"] = _to_int(hv), _to_int(av)
                elif cat == "hits":
                    st_map[hid]["hits"], st_map[aid]["hits"] = _to_int(hv), _to_int(av)
                elif cat in ("blockedShots", "blocked"):
                    st_map[hid]["blk"], st_map[aid]["blk"] = _to_int(hv), _to_int(av)
                elif cat == "faceoffWinningPctg":
                    st_map[hid]["fo"], st_map[aid]["fo"] = round(_to_float(hv) * 100 if _to_float(hv) <= 1.0 else _to_float(hv), 1), round(_to_float(av) * 100 if _to_float(av) <= 1.0 else _to_float(av), 1)
                elif cat == "giveaways":
                    st_map[hid]["gv"], st_map[aid]["gv"] = _to_int(hv), _to_int(av)
                elif cat == "takeaways":
                    st_map[hid]["tk"], st_map[aid]["tk"] = _to_int(hv), _to_int(av)

            ts = int(datetime.strptime(d_str[:10], "%Y-%m-%d").timestamp())
            for is_h, tid, tnm, oid, onm, sc, osc, sg, osg in [
                (1, hid, h_name, aid, a_name, hs, as_, h_sog, a_sog),
                (0, aid, a_name, hid, h_name, as_, hs, a_sog, h_sog),
            ]:
                m = st_map[tid]
                conn.execute(
                    """INSERT OR REPLACE INTO mc_nhl_stats
                    (game_id, date_str, date_ts, team_id, team_name, opp_team_id, opp_team_name, is_home, won,
                     score, opp_score, shots, opp_shots, pp_goals, pp_opp, pim, hits, blocked_shots, faceoff_pct, giveaways, takeaways, officials)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (gid, d_str[:10], ts, tid, tnm, oid, onm, is_h, 1 if sc > osc else 0,
                     sc, osc, sg, osg, m.get("pp_g", 0), m.get("pp_o", 0), m.get("pim", 0),
                     m.get("hits", 0), m.get("blk", 0), m.get("fo", 50.0), m.get("gv", 0), m.get("tk", 0), "")
                )
            added += 1
            if added % 25 == 0:
                conn.commit()
            time.sleep(0.08)
        except Exception:
            continue

    conn.commit()
    conn.close()
    print(f"[OK] В mc_nhl_stats добавлено матчей НХЛ: {added} (0 платных токенов).")

if __name__ == "__main__":
    sync_nhl_recent(days_back=45)
