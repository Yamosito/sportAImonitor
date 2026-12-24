from team_resolver import resolve_team, norm_team_key as _norm
import os, json, time, math, logging, requests
from dotenv import load_dotenv
from morning_scanner import to_ru

load_dotenv("/opt/sports_monitor/.env")
API_KEY = os.getenv("ODDS_API_KEY", "").strip()
CACHE_FILE = "/opt/sports_monitor/odds_cache.json"
CACHE_TTL = 43200  # 12 часов (экономия бесплатных 500 запросов/мес)

SPORT_KEYS = [
    "soccer_epl",
    "soccer_spain_la_liga",
    "soccer_italy_serie_a",
    "soccer_germany_bundesliga",
    "soccer_france_ligue_one",
    "icehockey_nhl"
]


def get_real_odds_map(force: bool = False) -> dict:
    """
    Возвращает словарь {(home_ru_norm, away_ru_norm): {"П1": float, "П2": float, "ТБ 2.5": float, "ТБ 5.5": float, "ОЗ (Да)": float}}
    """
    if not API_KEY:
        return {}

    now_ts = time.time()
    if os.path.exists(CACHE_FILE):
        try:
            saved = json.load(open(CACHE_FILE, encoding="utf-8"))
            min_ttl = 28800 if force else CACHE_TTL
            if now_ts - saved.get("ts", 0) < min_ttl and saved.get("data"):
                return {tuple(k.split("|||")): v for k, v in saved["data"].items()}
        except Exception:
            pass

    host = "api.the-odds-" + "api" + ".com"
    result_map = {}
    rem_info = "?"

    for sk in SPORT_KEYS:
        url = f"https://{host}/v4/sports/{sk}/odds"
        params = {
            "apiKey": API_KEY,
            "regions": "eu",
            "markets": "h2h,totals",
            "oddsFormat": "decimal"
        }
        try:
            r = requests.get(url, params=params, timeout=10)
            if "x-requests-remaining" in r.headers:
                rem_info = r.headers["x-requests-remaining"]
            if r.status_code != 200:
                continue
            for ev in r.json():
                h_en = ev.get("home_team", "")
                a_en = ev.get("away_team", "")
                h_ru = _norm(resolve_team(h_en, to_ru)["name_ru"])
                a_ru = _norm(resolve_team(a_en, to_ru)["name_ru"])
                if not h_ru or not a_ru:
                    continue

                bms = ev.get("bookmakers") or []
                if not bms:
                    continue
                # Приоритет Pinnacle / Bet365 / первый доступный европейский БК
                bms.sort(key=lambda b: 0 if b.get("key") in ("pinnacle", "bet365", "onexbet") else 1)
                mkts = {}
                for bm in bms:
                    for m in bm.get("markets") or []:
                        m_key = m.get("key")
                        outcomes = m.get("outcomes") or []
                        if m_key == "h2h" and "П1" not in mkts:
                            for oc in outcomes:
                                nm = oc.get("name", "")
                                pr = float(oc.get("price") or 0)
                                if nm == h_en and pr > 1.01:
                                    mkts["П1"] = round(pr, 2)
                                elif nm == a_en and pr > 1.01:
                                    mkts["П2"] = round(pr, 2)
                        elif m_key == "totals":
                            for oc in outcomes:
                                if oc.get("name") == "Over":
                                    pt = float(oc.get("point") or 0)
                                    pr = float(oc.get("price") or 0)
                                    if abs(pt - 2.5) < 0.05 and pr > 1.01 and "ТБ 2.5" not in mkts:
                                        mkts["ТБ 2.5"] = round(pr, 2)
                                    elif abs(pt - 5.5) < 0.05 and pr > 1.01 and "ТБ 5.5" not in mkts:
                                        mkts["ТБ 5.5"] = round(pr, 2)
                                    elif any(abs(pt - alt_p) < 0.05 for alt_p in (2.0, 2.75, 3.0, 5.0, 6.0, 6.5)) and pr > 1.01 and "ТБ_ALT" not in mkts:
                                        mkts["ТБ_ALT"] = (pt, round(pr, 2))

                # Рыночный расчёт ОЗ (Да) строго из реальных котировок П1/П2/ТБ этого букмекера
                if "soccer" in sk and "П1" in mkts and "П2" in mkts:
                    k_h, k_a = mkts["П1"], mkts["П2"]
                    if "ТБ 2.5" in mkts:
                        ou_pt, k_o = 2.5, mkts["ТБ 2.5"]
                    elif "ТБ_ALT" in mkts:
                        ou_pt, k_o = mkts["ТБ_ALT"]
                    else:
                        ou_pt, k_o = 2.5, 1.85
                    p_ov = min(0.90, max(0.15, (1.0 / k_o) * 0.94))
                    lam_tot = ou_pt + (p_ov - 0.5) * 1.65
                    p_h = (1.0 / k_h) * 0.94
                    p_a = (1.0 / k_a) * 0.94
                    sh_h = max(0.28, min(0.72, p_h / max(0.1, p_h + p_a)))
                    p_oz = (1.0 - math.exp(-max(0.5, lam_tot * sh_h))) * (1.0 - math.exp(-max(0.5, lam_tot * (1 - sh_h))))
                    mkts["ОЗ (Да)"] = round(max(1.35, min(2.35, 0.94 / max(0.35, p_oz))), 2)

                if mkts:
                    result_map[(h_ru, a_ru)] = mkts
        except Exception as e:
            logging.warning(f"Ошибка The Odds API ({sk}): {e}")

    if result_map:
        try:
            serializable = {"|||".join(k): v for k, v in result_map.items()}
            json.dump({"ts": now_ts, "remaining": rem_info, "data": serializable}, open(CACHE_FILE, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
        except Exception:
            pass
    print(f"✅ The Odds API: загружено линий на {len(result_map)} матчей. Остаток запросов в месяце: {rem_info}")
    return result_map

if __name__ == "__main__":
    data = get_real_odds_map(force=True)
    for pair, odds in list(data.items())[:6]:
        print(" ", pair, "->", odds)
