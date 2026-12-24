#!/usr/bin/env python3
import os, sys, glob, sqlite3, subprocess, requests

sys.path.insert(0, "/opt/sports_monitor")
PASSED = 0
FAILED = []

def check(name: str, cond: bool, detail: str = ""):
    global PASSED
    if cond:
        PASSED += 1
        print(f"  [PASS] {name}" + (f" ({detail})" if detail else ""))
    else:
        FAILED.append((name, detail))
        print(f"  [FAIL] {name}" + (f" -> {detail}" if detail else ""))

print("=== 1. СИНТАКСИС И КОМПИЛЯЦИЯ ВСЕХ PYTHON-ФАЙЛОВ ===")
py_files = sorted(glob.glob("/opt/sports_monitor/*.py") + glob.glob("/opt/sports_monitor/modules/*.py"))
bad_syntax = []
for p in py_files:
    try:
        compile(open(p, encoding="utf-8").read(), p, "exec")
    except Exception as e:
        bad_syntax.append(f"{os.path.basename(p)}: {e}")
check(f"Компиляция {len(py_files)} модулей", len(bad_syntax) == 0, "; ".join(bad_syntax))

print("\n=== 2. БАЗА ДАННЫХ STATE.DB И КОНТРАКТЫ ДАННЫХ ===")
conn = sqlite3.connect("/opt/sports_monitor/state.db")
tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
for req_t in ("mc_matches", "mc_match_stats", "mc_khl_stats", "mc_nhl_stats", "mc_atp_stats", "mc_wta_stats", "strategy_signals", "predictions_log"):
    cnt = conn.execute(f"SELECT COUNT(*) FROM {req_t}").fetchone()[0] if req_t in tables else -1
    check(f"Таблица {req_t}", cnt > 0, f"{cnt} записей")

bad_khl = conn.execute("""
    SELECT team_name, COUNT(*) gp, SUM(CASE WHEN shots > 0 THEN 1 ELSE 0 END) pr
    FROM mc_khl_stats WHERE date_str >= '2026-08-01' AND date_str <= date('now')
    GROUP BY team_name HAVING gp >= 5 AND (pr * 1.0 / gp) < 0.6
""").fetchall()
check("Полнота протоколов КХЛ (все 22 клуба >= 60%)", len(bad_khl) == 0, str(bad_khl))
conn.close()

print("\n=== 3. РЕЗОЛВЕР КОМАНД, ВРАТАРИ КХЛ И ПАРСЕР ФОНБЕТА ===")
from team_resolver import resolve_team
for probe in ("Динамо Минск", "Динамо Мн", "FC Bayern München", "TB", "Aryna Sabalenka"):
    res = resolve_team(probe)
    check(f"Резолвер: {probe}", bool(res and res.get("name_ru")), str(res.get("name_ru") if res else "None"))

from khl_goalies import get_khl_goalies_for_match
kg = get_khl_goalies_for_match("Динамо Минск", "Сочи")
check("Вратари КХЛ (Динамо Минск — Сочи)", bool(kg and kg["home"]["name"] != "Не объявлен" and kg["away"]["name"] != "Не объявлен"),
      f"{kg['home']['name']} vs {kg['away']['name']}" if kg else "None")

from odds_parser import _get_feed
feed = _get_feed()
evs = [e for e in (feed or {}).get("events", []) if e.get("level") == 1 and e.get("team1") and e.get("team2")]
check("Живой фид Фонбета", len(evs) >= 10, f"активных событий: {len(evs)}")

print("\n=== 4. API-ЭНДПОИНТЫ И PWA (ПОРТ 8080) ===")
import web_app
BASE_URL = "http://127.0.0.1:8080"
auth = (web_app.WEB_USER, web_app.WEB_PASS)

for path, need_auth, expect_type in [
    ("/manifest.json", False, "application/manifest+json"),
    ("/sw.js", False, "application/javascript"),
    ("/app-icon-192.png", False, "image/png"),
    ("/app-icon-512.png", False, "image/png"),
    ("/", True, "text/html"),
    ("/match-center", True, "text/html"),
    ("/api/mc/insights/stats", True, "application/json"),
    ("/api/mc/insights/history?limit=10", True, "application/json"),
    ("/api/mc/khl/teams", True, "application/json"),
    ("/api/mc/khl/schedule?period=today", True, "application/json"),
    ("/api/mc/nhl/teams", True, "application/json"),
    ("/api/mc/atp/players?tour=atp&q=Sinner", True, "application/json"),
    ("/api/mc/atp/players?tour=wta&q=Sabalenka", True, "application/json"),
]:
    r = requests.get(BASE_URL + path, auth=auth if need_auth else None, timeout=25)
    ct = r.headers.get("content-type", "")
    check(f"GET {path}", r.status_code == 200 and expect_type in ct, f"HTTP {r.status_code}")

r_cmp = requests.get(BASE_URL + "/api/mc/khl/compare?home_id=7&away_id=17&last_n=10", auth=auth, timeout=25)
d_cmp = r_cmp.json() if r_cmp.status_code == 200 else {}
check("API /api/mc/khl/compare (срезы + вратари + тренды)",
      r_cmp.status_code == 200 and bool(d_cmp.get("home_stats", {}).get("metrics")) and bool(d_cmp.get("goalies")),
      f"{d_cmp.get('home_name')} vs {d_cmp.get('away_name')}")

print("\n=== 5. СИСТЕМНЫЕ СЕРВИСЫ И CRON ===")
for svc in ("sports-web.service", "sports-monitor.service"):
    st = subprocess.run(["systemctl", "is-active", svc], capture_output=True, text=True).stdout.strip()
    check(f"Systemd {svc}", st == "active", st)

cron_out = subprocess.run(["crontab", "-l"], capture_output=True, text=True).stdout
check("Cron сторожа check_fonbet_health.py", "check_fonbet_health.py" in cron_out)

print(f"\n==========================================")
print(f"ИТОГ: ✅ Успешно: {PASSED} | ❌ Ошибок: {len(FAILED)}")
if FAILED:
    for fn, det in FAILED:
        print(f"  - {fn}: {det}")
    sys.exit(1)
