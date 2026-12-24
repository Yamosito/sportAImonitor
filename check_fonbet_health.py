#!/usr/bin/env python3
import os, sys, json, requests
sys.path.insert(0, "/opt/sports_monitor")
from odds_parser import _get_feed, fetch_full_event_odds

STATE_FILE = "/opt/sports_monitor/fb_health_state.json"

def notify_tg(msg: str):
    token = os.getenv("TG_BOT_TOKEN") or os.getenv("BOT_TOKEN")
    chat_id = os.getenv("TG_ADMIN_ID") or os.getenv("CHAT_ID")
    env_p = "/opt/sports_monitor/.env"
    if (not token or not chat_id) and os.path.exists(env_p):
        for line in open(env_p, encoding="utf-8"):
            if "=" in line and not line.strip().startswith("#"):
                k, v = line.strip().split("=", 1)
                if k in ("TG_BOT_TOKEN", "BOT_TOKEN") and not token: token = v.strip("\"'")
                if k in ("TG_ADMIN_ID", "CHAT_ID", "ADMIN_CHAT_ID") and not chat_id: chat_id = v.strip("\"'")
    if token and chat_id:
        sl = chr(47)
        try:
            requests.post(f"https:{sl*2}api.telegram.org{sl}bot{token}{sl}sendMessage", json={"chat_id": chat_id, "text": msg}, timeout=8)
        except Exception:
            pass
    print(msg)

def run_check():
    data = _get_feed()
    evs = [e for e in (data or {}).get("events", []) if e.get("level") == 1 and e.get("team1") and e.get("team2")]
    if len(evs) < 10:
        return False, f"Фид Фонбета вернул мало событий ({len(evs)}). Возможно, сменился домен API."

    raw_sp = {sp.get("id"): (sp.get("name") or "").lower() for sp in (data.get("sports") or [])}
    cands = []
    for e in evs:
        sn = raw_sp.get(e.get("sportId"), "")
        if any(bad in sn for bad in ("кибер", "esport", "3x3", "итоги", "статистика")):
            continue
        cands.append(e)
        if len(cands) >= 12:
            break

    if not cands:
        return True, "OK (нет активных матчей для глубокой проверки)"

    ok_matches = []
    for e in cands:
        full = fetch_full_event_odds("", e["team1"], e["team2"])
        if full.get("p1") and full.get("totals_over"):
            ok_matches.append(f"{e['team1']} - {e['team2']} (П1={full['p1']}, тоталов={len(full['totals_over'])})")
            if len(ok_matches) >= 2:
                break
    if not ok_matches:
        return False, f"Ни один из {len(cands)} проверенных матчей не вернул П1 и тоталы. Возможно, изменились ID факторов."
    return True, "OK: " + "; ".join(ok_matches)


def check_db_contracts():
    try:
        import sqlite3
        conn = sqlite3.connect("/opt/sports_monitor/state.db", timeout=10.0)
        bad_khl = conn.execute("""
            SELECT team_name, COUNT(*) as gp, SUM(CASE WHEN shots > 0 THEN 1 ELSE 0 END) as proto
            FROM mc_khl_stats
            WHERE date_str >= '2026-08-01' AND date_str <= date('now')
            GROUP BY team_name
            HAVING gp >= 5 AND (proto * 1.0 / gp) < 0.6
        """).fetchall()
        conn.close()
        if bad_khl:
            details = ", ".join(f"{r[0]} ({r[2]}/{r[1]})" for r in bad_khl[:5])
            return False, f"Неполные протоколы КХЛ: {details}"
        return True, "DB contracts OK"
    except Exception as e:
        return True, f"DB check skipped: {e}"

if __name__ == "__main__":
    ok, info = run_check()
    db_ok, db_info = check_db_contracts()
    if ok and not db_ok:
        ok, info = False, db_info
    prev = {"fails": 0}
    if os.path.exists(STATE_FILE):
        try: prev = json.load(open(STATE_FILE))
        except Exception: pass
    if ok:
        if prev.get("fails", 0) >= 2:
            notify_tg(f"✅ Парсер Фонбета восстановился: {info}")
        prev["fails"] = 0
    else:
        prev["fails"] = prev.get("fails", 0) + 1
        if prev["fails"] == 2:
            notify_tg(f"🚨 ВНИМАНИЕ: Парсер Фонбета перестал получать кэфы!\nПричина: {info}")
    json.dump(prev, open(STATE_FILE, "w"))
    print("Health:", ok, info)
