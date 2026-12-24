#!/usr/bin/env python3
import json
import re
import time
import requests

_CACHE = {"ts": 0.0, "games": []}
CACHE_TTL = 1200  # 20 минут

ABBR_TO_RU = {
    "ANA": "Анахайм", "ARI": "Юта", "UTA": "Юта", "BOS": "Бостон",
    "BUF": "Баффало", "CGY": "Калгари", "CAR": "Каролина", "CHI": "Чикаго",
    "COL": "Колорадо", "CBJ": "Коламбус", "DAL": "Даллас", "DET": "Детройт",
    "EDM": "Эдмонтон", "FLA": "Флорида", "LAK": "Лос-Анджелес", "LA": "Лос-Анджелес",
    "MIN": "Миннесота", "MTL": "Монреаль", "NSH": "Нэшвилл", "NJD": "Нью-Джерси",
    "NJ": "Нью-Джерси", "NYI": "Айлендерс", "NYR": "Рейнджерс", "OTT": "Оттава",
    "PHI": "Филадельфия", "PIT": "Питтсбург", "SJS": "Сан-Хосе", "SJ": "Сан-Хосе",
    "SEA": "Сиэтл", "STL": "Сент-Луис", "TBL": "Тампа-Бэй", "TB": "Тампа-Бэй",
    "TOR": "Торонто", "VAN": "Ванкувер", "VGK": "Вегас", "WSH": "Вашингтон",
    "WPG": "Виннипег",
}

def _norm(s: str) -> str:
    return re.sub(r"[^a-zа-яё0-9]+", " ", (s or "").lower().replace("ё", "е")).strip()

def _status_ru(raw_st: str) -> str:
    st = (raw_st or "").lower()
    if "confirm" in st:
        return "✅ Подтверждён"
    if "likely" in st:
        return "🟡 Ожидается"
    return "⚪️ Прогноз состава"

def _pack_side(g: dict, pfx: str) -> dict:
    name = str(g.get(f"{pfx}GoalieName") or "").strip()
    sv = float(g.get(f"{pfx}GoalieSavePercentage") or 0.0)
    gaa = float(g.get(f"{pfx}GoalieGoalsAgainstAvg") or 0.0)
    w = int(g.get(f"{pfx}GoalieWins") or 0)
    l = int(g.get(f"{pfx}GoalieLosses") or 0)
    otl = int(g.get(f"{pfx}GoalieOvertimeLosses") or 0)
    so = int(g.get(f"{pfx}GoalieShutouts") or 0)
    rank = int(g.get(f"{pfx}GoaliePositionRank") or 99)
    st_raw = str(g.get(f"{pfx}NewsStrengthName") or "")
    games_played = w + l + otl
    is_backup = bool(name and "Прогноз" not in _status_ru(st_raw) and games_played >= 5 and ((sv > 0 and sv < 0.895) or gaa > 3.25))
    return {
        "name": name or "Не объявлен",
        "sv_pct": round(sv, 3) if sv > 0 else 0.0,
        "gaa": round(gaa, 2) if gaa > 0 else 0.0,
        "record": f"{w}-{l}-{otl}",
        "so": so,
        "rank": rank,
        "status": _status_ru(st_raw),
        "is_backup": is_backup,
        "headshot": str(g.get(f"{pfx}GoalieHeadshotUrl") or ""),
    }

def fetch_nhl_starting_goalies(force: bool = False) -> list[dict]:
    now = time.time()
    if not force and _CACHE["games"] and (now - _CACHE["ts"] < CACHE_TTL):
        return _CACHE["games"]

    u = "/".join(["https:", "", "www.dailyfaceoff" + ".com", "starting-goalies", ""])
    try:
        r = requests.get(u, headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}, timeout=10)
        if r.status_code != 200:
            return _CACHE["games"]
        m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', r.text, re.S)
        if not m:
            return _CACHE["games"]
        raw_games = json.loads(m.group(1)).get("props", {}).get("pageProps", {}).get("data") or []
        parsed = []
        for g in raw_games:
            h_abbr = str(g.get("homeTeamAbbreviation") or "").upper()
            a_abbr = str(g.get("awayTeamAbbreviation") or "").upper()
            parsed.append({
                "home_abbr": h_abbr,
                "away_abbr": a_abbr,
                "home_ru": ABBR_TO_RU.get(h_abbr, str(g.get("homeTeamName") or "")),
                "away_ru": ABBR_TO_RU.get(a_abbr, str(g.get("awayTeamName") or "")),
                "home": _pack_side(g, "home"),
                "away": _pack_side(g, "away"),
            })
        if parsed:
            _CACHE["ts"] = now
            _CACHE["games"] = parsed
        return _CACHE["games"]
    except Exception:
        return _CACHE["games"]

def get_goalies_for_match(home_team: str, away_team: str) -> dict | None:
    games = fetch_nhl_starting_goalies()
    if not games:
        return None
    hn = _norm(home_team)
    an = _norm(away_team)
    for g in games:
        gh_ru = _norm(g["home_ru"])
        ga_ru = _norm(g["away_ru"])
        gh_ab = _norm(g["home_abbr"])
        ga_ab = _norm(g["away_abbr"])
        h_ok = (gh_ru and (gh_ru in hn or hn in gh_ru)) or (gh_ab and gh_ab == hn)
        a_ok = (ga_ru and (ga_ru in an or an in ga_ru)) or (ga_ab and ga_ab == an)
        if h_ok and a_ok:
            return g
    return None
