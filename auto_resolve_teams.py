import os, re, json, unicodedata
from difflib import SequenceMatcher

MASTER_PATH = "/opt/sports_monitor/teams_master.json"
DICT_PATH = "/opt/sports_monitor/teams_dict.json"
UNK_PATH = "/opt/sports_monitor/unknown_teams.json"

STOP_TOKENS = {"fc", "cf", "sc", "sv", "afc", "ud", "bk", "fk", "hk", "ac", "as", "ss", "ssc", "cd", "rc", "rcd", "vfb", "vfl", "fsv", "tsg", "rb", "bsc", "usc", "if", "ik", "sk", "fk", "фк", "хк", "бк", "мфк", "пфк", "04", "05", "07", "1899", "1909"}

TRANSLIT_MAP = {
    "shch": "щ", "sch": "ш", "yo": "е", "zh": "ж", "kh": "х", "ts": "ц",
    "ch": "ч", "sh": "ш", "yu": "ю", "ya": "я", "ey": "ей", "ay": "ай",
    "oy": "ой", "ie": "и", "ck": "к", "ph": "ф", "th": "т", "qu": "кв",
    "a": "а", "b": "б", "c": "к", "d": "д", "e": "е", "f": "ф", "g": "г",
    "h": "х", "i": "и", "j": "дж", "k": "к", "l": "л", "m": "м", "n": "н",
    "o": "о", "p": "п", "q": "к", "r": "р", "s": "с", "t": "т", "u": "у",
    "v": "в", "w": "в", "x": "кс", "y": "й", "z": "з"
}

def _strip_accents(s: str) -> str:
    s = unicodedata.normalize("NFD", s or "")
    return "".join(c for c in s if unicodedata.category(c) != "Mn")

def _clean_core(s: str) -> str:
    s = _strip_accents(s).lower().replace("ё", "е")
    s = re.sub(r"[^a-zа-я0-9\s]", " ", s)
    tokens = [t for t in s.split() if t not in STOP_TOKENS]
    return " ".join(tokens).strip()

def _lat_to_ru(s: str) -> str:
    res = _clean_core(s)
    for k, v in TRANSLIT_MAP.items():
        res = res.replace(k, v)
    return res

def run_auto_resolve() -> dict:
    if not os.path.exists(UNK_PATH) or not os.path.exists(MASTER_PATH):
        return {"resolved": 0, "remaining": 0, "details": []}

    with open(UNK_PATH, encoding="utf-8") as f:
        unk_list = json.load(f)
    if not unk_list:
        return {"resolved": 0, "remaining": 0, "details": []}

    with open(MASTER_PATH, encoding="utf-8") as f:
        master = json.load(f)
    tdict = json.load(open(DICT_PATH, encoding="utf-8")) if os.path.exists(DICT_PATH) else {}

    core_index = {}
    for canon_ru, info in master.items():
        c_key = _clean_core(canon_ru)
        if len(c_key) >= 4:
            core_index[c_key] = canon_ru
        for al in info.get("aliases", []):
            a_key = _clean_core(al)
            if len(a_key) >= 4:
                core_index[a_key] = canon_ru

    resolved_details = []
    remaining = []

    for raw in unk_list:
        raw_clean = (raw or "").strip()
        if not raw_clean:
            continue
        core = _clean_core(raw_clean)
        ru_trans = _lat_to_ru(raw_clean)
        matched_canon = None

        if core in core_index:
            matched_canon = core_index[core]
        elif ru_trans in core_index:
            matched_canon = core_index[ru_trans]
        elif len(core) >= 6:
            best_ratio = 0.0
            best_c = None
            for idx_key, canon_ru in core_index.items():
                if len(idx_key) < 6:
                    continue
                r1 = SequenceMatcher(None, core, idx_key).ratio()
                r2 = SequenceMatcher(None, ru_trans, idx_key).ratio()
                r = max(r1, r2)
                if r > best_ratio:
                    best_ratio = r
                    best_c = canon_ru
            if best_ratio >= 0.88:
                matched_canon = best_c

        if matched_canon and matched_canon in master:
            aliases = master[matched_canon].setdefault("aliases", [])
            if raw_clean not in aliases:
                aliases.append(raw_clean)
            tdict[raw_clean] = matched_canon
            resolved_details.append((raw_clean, matched_canon))
        else:
            remaining.append(raw_clean)

    if resolved_details:
        with open(MASTER_PATH, "w", encoding="utf-8") as f:
            json.dump(master, f, ensure_ascii=False, indent=2, sort_keys=True)
        with open(DICT_PATH, "w", encoding="utf-8") as f:
            json.dump(tdict, f, ensure_ascii=False, indent=2, sort_keys=True)
        with open(UNK_PATH, "w", encoding="utf-8") as f:
            json.dump(sorted(list(set(remaining))), f, ensure_ascii=False, indent=2)

    return {"resolved": len(resolved_details), "remaining": len(remaining), "details": resolved_details}

if __name__ == "__main__":
    res = run_auto_resolve()
    print(f"[AUTO-RESOLVE] Склеено: {res['resolved']}, осталось в unknown: {res['remaining']}")
    for r_from, r_to in res["details"]:
        print(f"  {r_from} -> {r_to}")
