import os, json, unicodedata

MASTER_FILE = "/opt/sports_monitor/teams_master.json"
UNKNOWN_FILE = "/opt/sports_monitor/unknown_teams.json"
_ALIAS_INDEX = {}

def norm_team_key(s: str) -> str:
    s = unicodedata.normalize("NFD", s or "")
    s = "".join(c for c in s if unicodedata.category(c) != "Mn")
    s = s.lower().replace("ё", "е").replace(".", "").replace("-", " ").strip()
    if " " in s and not s[0].isalpha():
        s = s.split(" ", 1)[1].strip()
    return " ".join(s.split())

def _load_index():
    global _ALIAS_INDEX
    if _ALIAS_INDEX or not os.path.exists(MASTER_FILE):
        return
    try:
        data = json.load(open(MASTER_FILE, encoding="utf-8"))
        for canon_ru, info in data.items():
            for al in info.get("aliases", []):
                _ALIAS_INDEX[norm_team_key(al)] = info
            _ALIAS_INDEX[norm_team_key(canon_ru)] = info
    except Exception:
        pass

def resolve_team(raw_name: str, fallback_fn=None) -> dict:
    _load_index()
    key = norm_team_key(raw_name)
    if key in _ALIAS_INDEX:
        return _ALIAS_INDEX[key]
    if raw_name and len(raw_name.strip()) > 1:
        try:
            unk = json.load(open(UNKNOWN_FILE, encoding="utf-8")) if os.path.exists(UNKNOWN_FILE) else []
            if raw_name.strip() not in unk:
                unk.append(raw_name.strip())
                json.dump(unk, open(UNKNOWN_FILE, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
        except Exception:
            pass
    fallback_name = fallback_fn(raw_name) if fallback_fn else raw_name
    return {"name_ru": fallback_name, "logo_url": "", "sport": "unknown"}
