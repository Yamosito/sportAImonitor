import requests

HEADERS = {"User-Agent": "Mozilla/5.0"}

def fetch_espn_injuries(sport_path: str, event_id: str) -> dict:
    """
    Возвращает словарь {team_name_en: ["Игрок (Травма/Дискв.)", ...]}
    из открытого эндпоинта summary ESPN для футбола и НХЛ.
    """
    raw_id = str(event_id).split("_")[-1]
    url = f"https://espn.com{sport_path}/summary?event={raw_id}"
    res = {}
    try:
        r = requests.get(url, headers=HEADERS, timeout=8)
        if r.status_code != 200:
            return res
        data = r.json()
        for blk in data.get("injuries", []):
            tm = (blk.get("team") or {}).get("shortDisplayName") or (blk.get("team") or {}).get("displayName", "")
            items = []
            for inj in blk.get("injuries", []):
                ath = (inj.get("athlete") or {}).get("shortName") or (inj.get("athlete") or {}).get("displayName", "")
                st = str(inj.get("status", "")).lower()
                det = (inj.get("details") or {}).get("type", "")
                if not ath:
                    continue
                if "susp" in st or "red" in det.lower():
                    tag = "дискв."
                elif "out" in st:
                    tag = "травма"
                elif "doubt" in st or "quest" in st:
                    tag = "под вопросом"
                else:
                    continue
                items.append(f"{ath} ({tag})")
            if tm and items:
                res[tm.strip()] = items[:4]
    except Exception:
        pass
    return res

def format_injuries_note(inj_map: dict, home_en: str, away_en: str, home_ru: str, away_ru: str) -> str:
    if not inj_map:
        return ""
    parts = []
    for en_name, ru_name in ((home_en, home_ru), (away_en, away_ru)):
        found = inj_map.get(en_name)
        if not found:
            for k, v in inj_map.items():
                if en_name.lower() in k.lower() or k.lower() in en_name.lower():
                    found = v
                    break
        if found:
            parts.append(f"{ru_name}: {', '.join(found)}")
    return (" 🏥 Вне игры — " + "; ".join(parts) + ".") if parts else ""
