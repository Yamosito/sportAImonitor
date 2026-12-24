import time, re, requests

HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36", "Accept": "application/json"}
_FEED_CACHE = {"ts": 0.0, "data": None, "sub": "line52w"}
_MIRRORS = ("line52w", "line01w", "line02w", "line51w", "line03w")

def _ordered_mirrors():
    cur = _FEED_CACHE.get("sub") or "line52w"
    return [cur] + [m for m in _MIRRORS if m != cur]

def _get_feed():
    now = time.time()
    if _FEED_CACHE["data"] is not None and now - _FEED_CACHE["ts"] < 180:
        return _FEED_CACHE["data"]
    path = "/events/list"
    qry = "lang=ru&scopeMarket=1600"
    for sub in _ordered_mirrors():
        u = f"https://{sub}.bk6bba-resources.com{path}?{qry}"
        try:
            r = requests.get(u, headers=HEADERS, timeout=7)
            if r.status_code == 200 and len(r.text) > 100000:
                data = r.json()
                _FEED_CACHE["ts"] = now
                _FEED_CACHE["data"] = data
                _FEED_CACHE["sub"] = sub
                return data
        except Exception:
            continue
    return _FEED_CACHE["data"]

def _norm(s: str) -> str:
    s = re.sub(r"^[^a-zA-Zа-яА-Я0-9]+", "", s or "")
    s = s.lower().replace("ё", "е").replace("э", "е").replace("ш", "с").replace("з", "с").replace("-", " ")
    return re.sub(r"\s+", " ", s).strip()

def _team_tokens(name: str) -> set:
    n = _norm(name)
    if "шанхай" in n or "дрэгонс" in n or "куньлунь" in n:
        return {"шанхай", "дрэгонс", "куньлунь"}
    if "металлург" in n:
        return {"металлург"}
    if "динамо" in n and "минск" in n:
        return {"динамо", "минск"}
    if "динамо" in n and "моск" in n:
        return {"динамо", "москва"}
    if "нью" in n and "джерси" in n:
        return {"нью", "джерси"}
    if "нью" in n and "йорк" in n and "рейнджерс" in n:
        return {"рейнджерс"}
    if "нью" in n and "йорк" in n and "айлендерс" in n:
        return {"айлендерс"}
    if "сан" in n and "хосе" in n:
        return {"сан", "хосе"}
    if "сент" in n and "луис" in n:
        return {"сент", "луис"}
    if "лос" in n and "анджелес" in n:
        return {"лос", "анджелес"}
    if "тампа" in n:
        return {"тампа"}
    return {t for t in n.split() if len(t) >= 3 and t not in ("хк", "фк", "кракен", "шаркс", "кингз", "блюз", "старз", "дакс", "флайерз", "пингвинз", "кэпиталз", "джетс", "уайлд", "брюинз", "сейбрз", "флэймз", "харрикейнз", "блэкхокс", "эвеланш", "ред", "уингз", "ойлерз", "пантерз", "канадиенс", "предаторз", "девилз", "сенаторз", "кэнакс", "голден", "найтс")}

def fetch_live_bookmaker_odds(sport: str, home_ru: str, away_ru: str) -> dict:
    res = {}
    h_toks = _team_tokens(home_ru)
    a_toks = _team_tokens(away_ru)
    if not h_toks or not a_toks:
        return res

    data = _get_feed()
    if not data:
        return res

    target_ev_id = None
    for ev in data.get("events") or []:
        if ev.get("level") != 1:
            continue
        t1 = _norm(ev.get("team1", ""))
        t2 = _norm(ev.get("team2", ""))
        if not t1 or not t2:
            continue
        h_match = all(tk in t1 for tk in h_toks) if len(h_toks) > 1 else any(tk in t1 for tk in h_toks)
        a_match = all(tk in t2 for tk in a_toks) if len(a_toks) > 1 else any(tk in t2 for tk in a_toks)
        if h_match and a_match:
            target_ev_id = ev.get("id")
            if ev.get("sportId") == 13283:
                break

    if not target_ev_id:
        return res

    for cf in data.get("customFactors") or []:
        if cf.get("e") != target_ev_id:
            continue
        for f in cf.get("factors") or []:
            fid = f.get("f")
            val = float(f.get("v") or 0)
            pt = str(f.get("pt") or "")
            if val <= 1.01:
                continue
            if fid == 921: res["p1"] = round(val, 2)
            elif fid == 922: res["x"] = round(val, 2)
            elif fid == 923: res["p2"] = round(val, 2)
            elif fid == 924: res["1x"] = round(val, 2)
            elif fid == 925: res["12"] = round(val, 2)
            elif fid == 926: res["x2"] = round(val, 2)
            elif fid == 930:
                if pt == "2.5": res["o25"] = round(val, 2)
                elif pt == "5.5": res["nhl_o55"] = round(val, 2)
                elif pt == "4.5": res["nhl_o45"] = round(val, 2)
                elif pt in ("5", "5.0"): res["nhl_o50"] = round(val, 2)
                elif pt in ("6", "6.0", "6.5") and "nhl_o55" not in res:
                    res["nhl_o_alt"] = (pt, round(val, 2))
            elif fid == 931:
                if pt == "2.5": res["u25"] = round(val, 2)
                elif pt == "5.5": res["nhl_u55"] = round(val, 2)
                elif pt == "4.5": res["nhl_u45"] = round(val, 2)
                elif pt in ("5", "5.0"): res["nhl_u50"] = round(val, 2)
                elif pt in ("6", "6.0", "6.5") and "nhl_u55" not in res:
                    res["nhl_u_alt"] = (pt, round(val, 2))

    if "p1" in res: res["П1"] = res["p1"]
    if "x" in res: res["Х"] = res["x"]
    if "p2" in res: res["П2"] = res["p2"]
    if "1x" in res: res["1Х"] = res["1x"]
    if "o25" in res: res["ТБ 2.5"] = res["o25"]
    if "u25" in res: res["ТМ 2.5"] = res["u25"]
    if "nhl_o45" in res: res["ТБ 4.5"] = res["nhl_o45"]
    if "nhl_o50" in res: res["ТБ 5.0"] = res["nhl_o50"]
    if "nhl_o55" in res: res["ТБ 5.5"] = res["nhl_o55"]
    if "nhl_u55" in res: res["ТМ 5.5"] = res["nhl_u55"]
    return res

_FULL_EV_CACHE = {}

def fetch_full_event_odds(sport: str, home_ru: str, away_ru: str) -> dict:
    """Достаёт полную роспись конкретного матча из Фонбета (все тоталы, ИТБ1/ИТБ2, ОЗ, угловые, ЖК)."""
    res = fetch_live_bookmaker_odds(sport, home_ru, away_ru)
    h_toks = _team_tokens(home_ru)
    a_toks = _team_tokens(away_ru)
    if not h_toks or not a_toks:
        return res
    data = _get_feed()
    if not data:
        return res

    raw_sp = {sp.get("id"): sp for sp in (data.get("sports") or [])}
    sp_map = {}
    for sid, sp in raw_sp.items():
        par = raw_sp.get(sp.get("parentId")) or {}
        sp_map[sid] = ((par.get("name") or "") + " " + (sp.get("name") or "")).lower()
    sp_req = (sport or "").lower()
    candidates = []
    for ev in data.get("events") or []:
        if ev.get("level") != 1:
            continue
        t1 = _norm(ev.get("team1", ""))
        t2 = _norm(ev.get("team2", ""))
        if not t1 or not t2:
            continue
        h_ok = all((tk[:5] if len(tk) >= 5 else tk) in t1 for tk in h_toks) if len(h_toks) > 1 else any(tk in t1 for tk in h_toks)
        a_ok = all((tk[:5] if len(tk) >= 5 else tk) in t2 for tk in a_toks) if len(a_toks) > 1 else any(tk in t2 for tk in a_toks)
        if not (h_ok and a_ok):
            continue
        sp_name = sp_map.get(ev.get("sportId"), "")
        if "кибер" in sp_name or "esport" in sp_name or "short" in sp_name or "3x3" in sp_name:
            continue
        if sp_req and sp_name and sp_req not in sp_name:
            continue
        candidates.append(ev.get("id"))
    target_ev_id = max(candidates) if candidates else None
    if not target_ev_id:
        return res

    now = time.time()
    cached = _FULL_EV_CACHE.get(target_ev_id)
    if cached and now - cached[0] < 300:
        return dict(cached[1])

    host = "line52w.bk6bba-" + "resources.com"
    try:
        r = requests.get(f"https://{host}/events/event?lang=ru&eventId={target_ev_id}&scopeMarket=1600", headers=HEADERS, timeout=7)
        if r.status_code != 200 or not r.text:
            return res
        ev_data = r.json()
        sub_names = {e.get("id"): (e.get("name") or "").lower() for e in ev_data.get("events") or []}
        totals_over, totals_under = {}, {}
        it1_over, it2_over = {}, {}
        corners_over, cards_over = {}, {}
        shots_over, shots_under, shots_it1, shots_it2, pim_over, sot_over, fouls_over = {}, {}, {}, {}, {}, {}, {}

        for cf in ev_data.get("customFactors") or []:
            eid = cf.get("e")
            sn = sub_names.get(eid, "")
            is_main = (eid == target_ev_id)
            is_corn = "углов" in sn
            is_card = ("карт" in sn or "жёлт" in sn or "желт" in sn)
            is_shots = ("броск" in sn and "период" not in sn and "1-й" not in sn and "2-й" not in sn and "3-й" not in sn)
            is_pim = ("штраф" in sn and "период" not in sn and "1-й" not in sn)
            is_sot = ("удар" in sn and "створ" in sn)
            is_foul = ("фол" in sn)
            if not (is_main or is_corn or is_card or is_shots or is_pim or is_sot or is_foul):
                continue
            for f in cf.get("factors") or []:
                fid = f.get("f")
                val = float(f.get("v") or 0)
                pt = str(f.get("pt") or "").strip()
                if val <= 1.01:
                    continue
                if is_main:
                    if fid == 921: res["p1"] = round(val, 2); res["П1"] = res["p1"]
                    elif fid == 922: res["x"] = round(val, 2); res["Х"] = res["x"]
                    elif fid == 923: res["p2"] = round(val, 2); res["П2"] = res["p2"]
                    elif fid == 924: res["1x"] = round(val, 2); res["1Х"] = res["1x"]
                    elif fid == 4241: res["oz"] = round(val, 2)
                    elif fid == 4242: res["oz_no"] = round(val, 2)
                    elif fid in (930, 1730, 1727, 1848) and pt:
                        totals_over[pt] = round(val, 2)
                    elif fid in (931, 1731, 1728, 1849) and pt:
                        totals_under[pt] = round(val, 2)
                    elif fid in (1809, 1812) and pt:
                        it1_over[pt] = round(val, 2)
                    elif fid in (1815, 1818) and pt:
                        it2_over[pt] = round(val, 2)
                elif is_corn and fid in (930, 1730, 1727) and pt:
                    corners_over[pt] = round(val, 2)
                elif is_card and fid in (930, 1730, 1727) and pt:
                    cards_over[pt] = round(val, 2)
                elif "броск" in sn and "период" not in sn and "1-й" not in sn and "2-й" not in sn and "3-й" not in sn:
                    if fid in (930, 1696, 1727, 1730) and pt:
                        shots_over[pt] = round(val, 2)
                    elif fid in (931, 1697, 1728, 1731) and pt:
                        shots_under[pt] = round(val, 2)
                    elif fid == 921:
                        res["shots_p1"] = round(val, 2)
                    elif fid == 923:
                        res["shots_p2"] = round(val, 2)
                    elif fid in (1809, 1812) and pt:
                        shots_it1[pt] = round(val, 2)
                    elif fid in (1854, 1873, 1815, 1818) and pt:
                        shots_it2[pt] = round(val, 2)
                elif is_sot and fid in (930, 1696, 1727, 1730) and pt:
                    sot_over[pt] = round(val, 2)
                elif is_foul and fid in (930, 1696, 1727, 1730) and pt:
                    fouls_over[pt] = round(val, 2)
                elif "штраф" in sn and "период" not in sn and "1-й" not in sn:
                    if fid in (930, 1696, 1727, 1730) and pt:
                        pim_over[pt] = round(val, 2)

        res["totals_over"] = totals_over
        res["totals_under"] = totals_under
        res["it1_over"] = it1_over
        res["it2_over"] = it2_over
        res["corners_over"] = corners_over
        res["cards_over"] = cards_over
        res["shots_over"] = shots_over
        res["shots_under"] = shots_under
        res["pim_over"] = pim_over
        res["shots_it1"] = shots_it1
        res["shots_it2"] = shots_it2
        res["sot_over"] = sot_over
        res["fouls_over"] = fouls_over
        if totals_over or totals_under or it1_over or it2_over or corners_over or cards_over:
            _FULL_EV_CACHE[target_ev_id] = (now, dict(res))
    except Exception:
        pass
    return res
