import hashlib
import json
import os
import re
import sqlite3
import traceback
from datetime import datetime
from fastapi import APIRouter
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
import requests
from match_center_sync import (
    DB_PATH,
    MAX_MONTHLY_REQUESTS,
    enrich_match_details,
    get_conn,
    init_mc_tables,
)

router = APIRouter()
BASE_DIR = os.path.dirname(os.path.abspath(__file__))

METRICS_CONFIG = [
    ("goals_for", "Голы"),
    ("xg", "xG (Ожидаемые голы)"),
    ("corners", "Угловые"),
    ("yellow_cards", "Жёлтые карточки"),
    ("fouls", "Фолы"),
    ("shots_on_target", "Удары в створ"),
    ("shots_total", "Всего ударов"),
    ("offsides", "Офсайды"),
    ("possession", "Владение мячом (%)"),
]

KHL_LOGO_SLUGS = {
    "авангард": "avangard", "автомобилист": "avtomobilist", "адмирал": "admiral",
    "акбарс": "ak_bars", "амур": "amur", "барыс": "barys",
    "динамоминск": "dinamo_mn", "динамомосква": "dynamo_msk", "лада": "lada",
    "локомотив": "lokomotiv", "металлургмг": "metallurg_mg", "металлург": "metallurg_mg",
    "нефтехимик": "neftekhimik", "салаватюлаев": "salavat_yulaev", "северсталь": "severstal",
    "сибирь": "sibir", "ска": "ska", "сочи": "sochi", "спартак": "spartak",
    "торпедо": "torpedo", "трактор": "traktor", "цска": "cska",
    "шанхайдрэгонс": "kunlun", "куньлунь": "kunlun"
}

def _get_khl_logo_url(name: str):
    nk = _norm_key(name)
    for k, slug in KHL_LOGO_SLUGS.items():
        if k in nk or nk in k:
            return f"https://www.khl.ru/images/teams/ru/128/{slug}.png"
    return None

NHL_ESPN_ABBR = {
    "anaheim": "ana", "анахайм": "ana",
    "arizona": "ari", "ариза": "ari", "utah": "uta", "юта": "uta",
    "boston": "bos", "бостон": "bos",
    "buffalo": "buf", "баффало": "buf",
    "calgary": "cgy", "калгари": "cgy",
    "carolina": "car", "каролина": "car",
    "chicago": "chi", "чикаго": "chi",
    "colorado": "col", "колорадо": "col",
    "columbus": "cbj", "коламбус": "cbj",
    "dallas": "dal", "даллас": "dal",
    "detroit": "det", "детройт": "det",
    "edmonton": "edm", "эдмонтон": "edm",
    "florida": "fla", "флорида": "fla",
    "losangeles": "la", "лосанджелес": "la", "kings": "la",
    "minnesota": "min", "миннесота": "min",
    "montreal": "mtl", "монреаль": "mtl",
    "nashville": "nsh", "нэшвилл": "nsh",
    "newjersey": "nj", "ньюджерси": "nj",
    "islanders": "nyi", "айлендерс": "nyi",
    "rangers": "nyr", "рейнджерс": "nyr",
    "ottawa": "ott", "оттава": "ott",
    "philadelphia": "phi", "филадельфия": "phi",
    "pittsburgh": "pit", "питтсбург": "pit",
    "sanjose": "sj", "санхосе": "sj",
    "seattle": "sea", "сиэтл": "sea",
    "stlouis": "stl", "сентлуис": "stl",
    "tampabay": "tb", "тампабэй": "tb", "тампа": "tb",
    "toronto": "tor", "торонто": "tor",
    "vancouver": "van", "ванкувер": "van",
    "vegas": "vgk", "вегас": "vgk",
    "washington": "wsh", "вашингтон": "wsh",
    "winnipeg": "wpg", "виннипег": "wpg",
}


def _norm_key(s: str) -> str:
    return re.sub(r"[^a-zа-я0-9]", "", (s or "").lower())


def _get_nhl_logo_url(name: str):
    nk = _norm_key(name)
    for key, abbr in NHL_ESPN_ABBR.items():
        if key in nk:
            return f"https://a.espncdn.com/i/teamlogos/nhl/500/{abbr}.png"
    return None


def _load_aliases_map():
    mp = {}
    tdict_path = os.path.join(BASE_DIR, "teams_dict.json")
    if os.path.exists(tdict_path):
        try:
            with open(tdict_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                for k, v in data.items():
                    names = [k]
                    if isinstance(v, list):
                        names.extend(str(x) for x in v)
                    elif isinstance(v, dict):
                        for val in v.values():
                            if isinstance(val, str):
                                names.append(val)
                            elif isinstance(val, list):
                                names.extend(str(x) for x in val)
                    elif isinstance(v, str):
                        names.append(v)
                    norms = [_norm_key(x) for x in names if _norm_key(x)]
                    for nm in norms:
                        mp[nm] = norms
        except Exception:
            pass
    return mp


@router.get("/match-center", response_class=HTMLResponse)
async def match_center_page():
    init_mc_tables()
    html_path = os.path.join(BASE_DIR, "match_center.html")
    with open(html_path, "r", encoding="utf-8") as f:
        return f.read()


@router.get("/api/mc/quota")
async def api_mc_quota():
    init_mc_tables()
    month_key = datetime.now().strftime("%Y-%m")
    conn = get_conn()
    row = conn.execute(
        "SELECT requests_used FROM mc_api_quota WHERE month_key = ?",
        (month_key,),
    ).fetchone()
    conn.close()
    used = row["requests_used"] if row else 0
    return {"used": used, "limit": MAX_MONTHLY_REQUESTS}


@router.get("/api/mc/logo/{team_id}")
def api_mc_logo(team_id: int, name: str = "", sport: str = "fb"):
    logo_dir = os.path.join(BASE_DIR, "logo_cache")
    urls_file = os.path.join(logo_dir, "team_urls.json")
    tdict_file = os.path.join(BASE_DIR, "teams_dict.json")
    os.makedirs(logo_dir, exist_ok=True)

    headers_sf = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
        "Referer": "https://sofascore.com",
    }

    if sport == "khl":
        nk = _norm_key(name)
        if nk:
            fp = os.path.join(logo_dir, f"khl_club_{nk}.png")
            if not os.path.exists(fp):
                for fn in os.listdir(logo_dir):
                    if fn.startswith("khl_club_") and (nk in fn or fn[9:-4] in nk):
                        fp = os.path.join(logo_dir, fn)
                        break
            if os.path.exists(fp) and os.path.getsize(fp) > 100:
                data = open(fp, "rb").read()
                mime = "image/svg+xml" if b"<svg" in data[:120].lower() else "image/png"
                return Response(content=data, media_type=mime)
            khl_u = _get_khl_logo_url(name)
            if khl_u:
                try:
                    r = requests.get(khl_u, headers={"User-Agent": "Mozilla/5.0"}, timeout=5)
                    if r.status_code == 200 and len(r.content) > 200:
                        save_p = os.path.join(logo_dir, f"khl_club_{nk}.png")
                        with open(save_p, "wb") as f:
                            f.write(r.content)
                        return Response(content=r.content, media_type="image/png")
                except Exception:
                    pass

    elif sport == "nhl":
        nhl_url = _get_nhl_logo_url(name)
        if nhl_url:
            h_md5 = hashlib.md5(nhl_url.encode("utf-8")).hexdigest()
            cached_png = os.path.join(logo_dir, f"{h_md5}.png")
            if os.path.exists(cached_png):
                return Response(content=open(cached_png, "rb").read(), media_type="image/png")
            try:
                r = requests.get(nhl_url, timeout=6)
                if r.status_code == 200 and len(r.content) > 200:
                    with open(cached_png, "wb") as f:
                        f.write(r.content)
                    return Response(content=r.content, media_type="image/png")
            except Exception:
                return RedirectResponse(nhl_url)

    elif sport == "atp":
        clean_player = re.sub(r"^[^a-zA-Zа-яА-Я]+", "", (name or "")).strip()
        if clean_player:
            if re.search(r"[а-яА-Я]", clean_player) or "." in clean_player:
                try:
                    conn_p = get_conn()
                    row_p = conn_p.execute("SELECT player_name FROM mc_atp_stats WHERE player_id = ? LIMIT 1", (team_id,)).fetchone()
                    if not row_p:
                        last_n = clean_player.split()[-1]
                        if not re.search(r"[а-яА-Я]", last_n) and len(last_n) >= 3:
                            row_p = conn_p.execute("SELECT player_name FROM {tbl} WHERE player_name LIKE ? LIMIT 1", (f"%{last_n}%",)).fetchone()
                    conn_p.close()
                    if row_p and row_p["player_name"]:
                        clean_player = row_p["player_name"]
                except Exception:
                    pass

            h_md5 = hashlib.md5(f"atp_{clean_player.lower()}".encode("utf-8")).hexdigest()
            cached_photo = os.path.join(logo_dir, f"atp_{h_md5}.jpg")
            if os.path.exists(cached_photo) and os.path.getsize(cached_photo) > 200:
                return Response(content=open(cached_photo, "rb").read(), media_type="image/jpeg")

            ua = {"User-Agent": "SportsMonitor/1.0 (contact@localhost)"}
            for lang in ("en", "ru"):
                try:
                    r = requests.get(f"https://{lang}.wikipedia.org/api/rest_v1/page/summary/{requests.utils.quote(clean_player)}", headers=ua, timeout=4)
                    if r.status_code == 200:
                        thumb = (r.json().get("thumbnail") or {}).get("source")
                        if thumb:
                            pr = requests.get(thumb, headers=ua, timeout=5)
                            if pr.status_code == 200 and len(pr.content) > 200:
                                with open(cached_photo, "wb") as f:
                                    f.write(pr.content)
                                return Response(content=pr.content, media_type="image/jpeg")
                except Exception:
                    pass

    elif sport == "fb":
        if team_id and team_id > 0:
            cached_sf = os.path.join(logo_dir, f"sf_{team_id}.png")
            if os.path.exists(cached_sf) and os.path.getsize(cached_sf) > 200:
                return Response(content=open(cached_sf, "rb").read(), media_type="image/png")

        nk = _norm_key(name)
        candidates = {nk} if nk else set()
        if os.path.exists(tdict_file) and nk:
            try:
                td = json.load(open(tdict_file, "r", encoding="utf-8"))
                for k, v in td.items():
                    vals = [k] + (v if isinstance(v, list) else ([v] if isinstance(v, str) else []))
                    norms = {_norm_key(str(x)) for x in vals if x}
                    if nk in norms:
                        candidates.update(norms)
            except Exception:
                pass

        if os.path.exists(urls_file) and candidates:
            try:
                url_map = json.load(open(urls_file, "r", encoding="utf-8"))
                for k, u in url_map.items():
                    if _norm_key(k) in candidates:
                        h_md5 = hashlib.md5(u.encode("utf-8")).hexdigest()
                        for ext, mime in ((".png", "image/png"), (".svg", "image/svg+xml"), (".jpg", "image/jpeg")):
                            fp = os.path.join(logo_dir, h_md5 + ext)
                            if os.path.exists(fp):
                                return Response(content=open(fp, "rb").read(), media_type=mime)
            except Exception:
                pass

        if team_id and team_id > 0:
            cached_sf = os.path.join(logo_dir, f"sf_{team_id}.png")
            for u in (f"https://sofascore.com{team_id}/image", f"https://sofascore.app{team_id}/image"):
                try:
                    r = requests.get(u, headers=headers_sf, timeout=5)
                    if r.status_code == 200 and len(r.content) > 200 and b"<html" not in r.content[:100].lower():
                        with open(cached_sf, "wb") as f:
                            f.write(r.content)
                        return Response(content=r.content, media_type="image/png")
                except Exception:
                    pass

    clean_title = re.sub(r"^[^a-zA-Zа-яА-Я0-9]+", "", name or "?").strip()
    initials = "".join([w[0] for w in clean_title.split()[:2]]).upper() or "?"
    colors = ["#1d4ed8", "#047857", "#b45309", "#6d28d9", "#be123c", "#0f766e"]
    bg = colors[abs(hash(clean_title)) % len(colors)]
    svg = (
        '<svg xmlns="http://w3.org" width="64" height="64" viewBox="0 0 64 64">'
        f'<circle cx="32" cy="32" r="30" fill="{bg}" stroke="#334155" stroke-width="2"/>'
        f'<text x="32" y="39" font-family="Arial, sans-serif" font-size="22" font-weight="bold" fill="#ffffff" text-anchor="middle">{initials}</text>'
        '</svg>'
    )
    return Response(content=svg, media_type="image/svg+xml")

def _calc_team_slice(conn, team_id, last_n=10, venue="all"):
    q = (
        "SELECT ms.* FROM mc_match_stats ms "
        "JOIN mc_matches m ON m.match_id = ms.match_id "
        "WHERE ms.team_id = ?"
    )
    params = [team_id]
    if venue == "home":
        q += " AND ms.is_home = 1"
    elif venue == "away":
        q += " AND ms.is_home = 0"
    q += " ORDER BY m.start_timestamp DESC LIMIT ?"
    params.append(last_n)

    rows = conn.execute(q, params).fetchall()
    if not rows:
        return {"games": 0, "metrics": {}, "trends": []}

    m_ids = [r["match_id"] for r in rows]
    ph = ",".join("?" * len(m_ids))
    opp_rows = conn.execute(
        f"SELECT * FROM mc_match_stats WHERE match_id IN ({ph}) AND team_id != ?",
        (*m_ids, team_id),
    ).fetchall()
    opp_map = {r["match_id"]: dict(r) for r in opp_rows}

    n = len(rows)
    metrics_out = {}
    for col, label in METRICS_CONFIG:
        v_for = [r[col] or 0 for r in rows]
        v_ag = [
            (opp_map[r["match_id"]][col] or 0) if r["match_id"] in opp_map else 0
            for r in rows
        ]
        v_tot = [f + a for f, a in zip(v_for, v_ag)]
        metrics_out[col] = {
            "label": label,
            "avg_for": round(sum(v_for) / n, 2),
            "avg_against": round(sum(v_ag) / n, 2),
            "avg_total": round(sum(v_tot) / n, 2),
        }

    trends = []
    checks = [
        ("goals_for", 2.5, "ТБ 2.5 голов"),
        ("yellow_cards", 3.5, "ТБ 3.5 ЖК"),
        ("yellow_cards", 4.5, "ТБ 4.5 ЖК"),
        ("corners", 8.5, "ТБ 8.5 угловых"),
        ("corners", 9.5, "ТБ 9.5 угловых"),
        ("shots_on_target", 8.5, "ТБ 8.5 ударов в створ"),
        ("fouls", 23.5, "ТБ 23.5 фолов"),
    ]
    for col, line, title in checks:
        hits = sum(1 for r in rows if (r[col] or 0) + ((opp_map[r["match_id"]][col] or 0) if r["match_id"] in opp_map else 0) > line)
        if n >= 4 and (hits / n) >= 0.70:
            trends.append(f"{title}: зашло в {hits} из {n}")
    oz_hits = sum(1 for r in rows if (r["goals_for"] or 0) > 0 and ((opp_map[r["match_id"]]["goals_for"] or 0) if r["match_id"] in opp_map else 0) > 0)
    if n >= 4 and (oz_hits / n) >= 0.70:
        trends.append(f"Обе забьют (ОЗ): зашло в {oz_hits} из {n}")
    for col, line, title in [("goals_for", 1.5, "ИТБ 1.5 голов"), ("corners", 4.5, "ИТБ 4.5 угловых"), ("shots_on_target", 4.5, "ИТБ 4.5 ударов в створ")]:
        ih = sum(1 for r in rows if (r[col] or 0) > line)
        if n >= 4 and (ih / n) >= 0.70:
            trends.append(f"{title}: зашло в {ih} из {n}")

    return {"games": n, "metrics": metrics_out, "trends": trends}



def _build_fb_ai_summary(m_dict, home_stats, away_stats, ref_info, h2h_list, odds_map=None):
    odds_map = odds_map or {}
    insights = []
    hm = home_stats.get("metrics") or {}
    am = away_stats.get("metrics") or {}
    hn = m_dict.get("home_name", "Хозяева")
    an = m_dict.get("away_name", "Гости")
    n_h = home_stats.get("games", 0)
    n_a = away_stats.get("games", 0)

    if not hm or not am or n_h < 3 or n_a < 3:
        return ["Недостаточно сыгранных матчей в выборке для формирования аналитического вывода."]

    hg_tot = hm.get("goals_for", {}).get("avg_total", 0)
    ag_tot = am.get("goals_for", {}).get("avg_total", 0)
    hg_for = hm.get("goals_for", {}).get("avg_for", 0)
    hg_ag = hm.get("goals_for", {}).get("avg_against", 0)
    ag_for = am.get("goals_for", {}).get("avg_for", 0)
    ag_ag = am.get("goals_for", {}).get("avg_against", 0)

    h2h_tb25 = 0
    h2h_cnt = len(h2h_list)
    for h in h2h_list:
        hs = h.get("home_score") or 0
        as_ = h.get("away_score") or 0
        if (hs + as_) > 2.5:
            h2h_tb25 += 1

    if (hg_tot + ag_tot) / 2 >= 2.85:
        txt = f"⚽ <b>Голы (ТБ 2.5 / ОЗ):</b> высокая результативность на отрезке — средний тотал {hn} <b>{hg_tot}</b>, у {an} <b>{ag_tot}</b>."
        if h2h_cnt >= 3 and h2h_tb25 >= int(h2h_cnt * 0.7):
            txt += f" Подтверждается очными встречами: ТБ 2.5 зашёл в <b>{h2h_tb25} из {h2h_cnt}</b> H2H."
        if hg_for >= 1.1 and hg_ag >= 1.1 and ag_for >= 1.1 and ag_ag >= 1.1:
            txt += " Обе команды много забивают и пропускают (высокий потенциал «Обе забьют»)." + _fmt_odd_tag(odds_map, ["tb"], "ТБ в БК") + _fmt_odd_tag(odds_map, ["oz"], "ОЗ в БК")
        insights.append(txt)
    elif (hg_tot + ag_tot) / 2 <= 2.15:
        insights.append(f"🛡️ <b>Голы (ТМ 2.5):</b> низовой профиль команд — средний общий тотал {hn} всего <b>{hg_tot}</b>, у {an} <b>{ag_tot}</b>." + _fmt_odd_tag(odds_map, ["tm"], "ТМ в БК"))

    hy_for = hm.get("yellow_cards", {}).get("avg_for", 0)
    ay_for = am.get("yellow_cards", {}).get("avg_for", 0)
    hy_tot = hm.get("yellow_cards", {}).get("avg_total", 0)
    ay_tot = am.get("yellow_cards", {}).get("avg_total", 0)
    ref_y = ref_info.get("yellow_avg") or 0
    ref_name = ref_info.get("name") or "Не назначен"

    if (hy_tot + ay_tot) / 2 >= 4.1 or ref_y >= 4.2:
        txt = f"🟨 <b>Жёлтые карточки:</b> в матчах {hn} в среднем <b>{hy_tot} ЖК</b> (сами получают {hy_for}), у {an} — <b>{ay_tot} ЖК</b> ({ay_for})."
        if ref_y > 0 and ref_name != "Не назначен":
            txt += f" Арбитр {ref_name} показывает в среднем <b>{ref_y} ЖК</b> за игру."
        if hy_for >= 2.2:
            txt += f" Выделяется ИТБ {hn} по ЖК ({hy_for} за матч)."
        elif ay_for >= 2.2:
            txt += f" Выделяется ИТБ {an} по ЖК ({ay_for} за матч)."
        insights.append(txt)
    elif (hy_tot + ay_tot) / 2 <= 3.1:
        insights.append(f"🟩 <b>Дисциплина (ТМ по ЖК):</b> обе команды играют корректно — средний общий тотал карт <b>{round((hy_tot + ay_tot)/2, 2)}</b>.")

    hc_tot = hm.get("corners", {}).get("avg_total", 0)
    ac_tot = am.get("corners", {}).get("avg_total", 0)
    hc_for = hm.get("corners", {}).get("avg_for", 0)
    ac_for = am.get("corners", {}).get("avg_for", 0)

    h2h_corners = []
    for h in h2h_list:
        cs = h.get("corners_str", "")
        if ":" in cs:
            try:
                p1, p2 = [int(x.strip()) for x in cs.split(":")]
                h2h_corners.append(p1 + p2)
            except Exception:
                pass

    if (hc_tot + ac_tot) / 2 >= 10.0:
        txt = f"🚩 <b>Угловые:</b> на дистанции команды верховые — средний тотал {hn} <b>{hc_tot}</b> (подают {hc_for}), у {an} <b>{ac_tot}</b> (подают {ac_for})."
        if len(h2h_corners) >= 3:
            avg_h2h_c = round(sum(h2h_corners) / len(h2h_corners), 1)
            if avg_h2h_c < 8.5:
                txt += f" ⚠️ <b>Внимание, расхождение с H2H:</b> в последних {len(h2h_corners)} очных играх средний тотал угловых всего <b>{avg_h2h_c}</b> — рынок нестабилен."
            else:
                txt += f" Подтверждается личками: в H2H в среднем <b>{avg_h2h_c}</b> угловых."
        insights.append(txt)
    elif (hc_tot + ac_tot) / 2 <= 8.5:
        insights.append(f"🚩 <b>Угловые (ТМ):</b> невысокая активность на флангах — средний общий тотал <b>{round((hc_tot + ac_tot)/2, 2)}</b> угловых.")

    hsot = hm.get("shots_on_target", {}).get("avg_total", 0)
    asot = am.get("shots_on_target", {}).get("avg_total", 0)
    if (hsot + asot) / 2 >= 9.2:
        insights.append(f"🎯 <b>Удары в створ:</b> открытый атакующий футбол — в среднем <b>{round((hsot + asot)/2, 1)}</b> ударов в створ за матч.")

    for k_ord, def_lbl in [("p1", "П1"), ("x", "Х"), ("p2", "П2"), ("tb", "ТБ"), ("tm", "ТМ"), ("oz", "ОЗ")]:
        b = _fmt_odd_tag(odds_map, [k_ord], def_lbl)
    if not insights:
        insights.append(f"⚖️ <b>Баланс показателей:</b> резких статистических перекосов по дистанции ({n_h}/{n_a} игр) не выявлено — показатели близки к средним по лиге.")

    return insights



def _to_ru_name(raw_name: str, sport: str = "fb") -> str:
    if not raw_name:
        return ""
    clean = re.sub(r"^[^a-zA-Zа-яА-Я0-9]+", "", str(raw_name)).strip()
    if not clean:
        return str(raw_name)
    try:
        from modules.teams_ru import fmt_fb, fmt_nhl
        fn = fmt_nhl if sport == "nhl" else fmt_fb
        res = str(fn(clean) or "").strip()
        res_clean = re.sub(r"^[^a-zA-Zа-яА-Я0-9]+", "", res).strip()
        if res_clean and re.search(r"[а-яА-Я]", res_clean):
            return res_clean
    except Exception:
        pass
    try:
        tdict_path = os.path.join(BASE_DIR, "teams_dict.json")
        if os.path.exists(tdict_path):
            import json
            with open(tdict_path, "r", encoding="utf-8") as f:
                td = json.load(f)
            nk = _norm_key(clean)
            if isinstance(td, dict):
                for k, v in td.items():
                    vals = [k]
                    if isinstance(v, list):
                        vals.extend(str(x) for x in v)
                    elif isinstance(v, dict):
                        for vv in v.values():
                            if isinstance(vv, str): vals.append(vv)
                            elif isinstance(vv, list): vals.extend(str(x) for x in vv)
                    elif isinstance(v, str):
                        vals.append(v)
                    if any(_norm_key(x) == nk for x in vals if x):
                        ru_cand = next((x for x in vals if re.search(r"[а-яА-Я]", str(x))), None)
                        if ru_cand:
                            return re.sub(r"^[^a-zA-Zа-яА-Я0-9]+", "", str(ru_cand)).strip()
    except Exception:
        pass
    return clean




def _log_strong_mc_trends(sport: str, league: str, home_name: str, away_name: str, h_trends: list, a_trends: list):
    try:
        from datetime import timezone, timedelta
        msk = timezone(timedelta(hours=3))
        today_str = (datetime.now(msk) - timedelta(hours=6)).strftime("%Y-%m-%d")
        eid = f"{today_str}_{home_name}_{away_name}"
        conn = get_conn()
        for side, tr_list in (("HOME", h_trends or []), ("AWAY", a_trends or [])):
            tm_lbl = home_name if side == "HOME" else away_name
            for t in tr_list:
                m_odd = re.search(r"Кэф\s+(\d+\.\d+)", t)
                m_hit = re.search(r"в\s+(\d+)\s+из\s+(\d+)", t)
                if not m_odd or not m_hit:
                    continue
                odd = float(m_odd.group(1))
                w_cnt, tot_cnt = int(m_hit.group(1)), int(m_hit.group(2))
                if tot_cnt < 5 or (w_cnt / tot_cnt) < 0.75:
                    continue
                tl = t.lower()
                sid = None
                if "футбол" in sport.lower():
                    if "удар" in tl and "створ" in tl and "тб" in tl: sid = "MC_FB_SOT_O85"
                    elif "фол" in tl and "тб" in tl: sid = "MC_FB_FOULS_O235"
                    elif "углов" in tl and "тб" in tl: sid = "MC_FB_CORNERS_O85"
                    elif ("жк" in tl or "карт" in tl) and "тб" in tl: sid = "MC_FB_YELLOWS_O35"
                    elif "обе забьют" in tl or "оз" in tl: sid = "MC_FB_OZ"
                    elif "тб 2.5" in tl: sid = "MC_FB_GOALS_O25"
                else:
                    if "штраф" in tl and "тб" in tl: sid = "MC_KHL_PIM_O125"
                    elif "броск" in tl and "тб" in tl: sid = "MC_KHL_SOG_O585"
                    elif "тб 4.5" in tl or "тб 5.5" in tl: sid = "MC_KHL_TOTAL_O45"
                if not sid:
                    continue
                if not conn.execute("SELECT 1 FROM strategy_signals WHERE event_id=? AND strategy_id=?", (eid, sid)).fetchone():
                    clean_title = t.split("•")[0].strip()
                    conn.execute("""
                        INSERT INTO strategy_signals (scan_date, sport, league, event_id, match_time_msk, home_team, away_team, strategy_id, strategy_name, win_rate, market_odd, explanation, signal_type, ev_pct, status)
                        VALUES (?, ?, ?, ?, 'Линия дня', ?, ?, ?, ?, ?, ?, ?, 'MC_INSIGHT', 0.0, 'PENDING')
                    """, (today_str, sport, league, eid, home_name, away_name, sid, f"📊 Тренд МЦ ({tm_lbl}): {clean_title}", round(w_cnt*100/tot_cnt, 1), odd, t))
        conn.commit()
        conn.close()
    except Exception:
        pass


def _enrich_trends_with_odds(trends: list, odds_map: dict, is_away: bool = False) -> list:
    if not trends or not odds_map:
        return trends
    out = []
    t_over = odds_map.get("totals_over") or {}
    t_under = odds_map.get("totals_under") or {}
    it_over = (odds_map.get("it2_over") if is_away else odds_map.get("it1_over")) or {}
    c_over = odds_map.get("corners_over") or {}
    k_over = odds_map.get("cards_over") or {}
    s_over = odds_map.get("shots_over") or {}
    s_it = (odds_map.get("shots_it2") if is_away else odds_map.get("shots_it1")) or {}
    sot_o = odds_map.get("sot_over") or {}
    fl_o = odds_map.get("fouls_over") or {}
    pm_o = odds_map.get("pim_over") or {}
    for t in trends:
        tl = t.lower()
        odd = None
        m = re.search(r"(\d+\.\d+|\d+)", tl)
        pt = m.group(1) if m else ""
        alt_lbl = ""
        if "побед" in tl:
            odd = odds_map.get("p2" if is_away else "p1")
        elif "обе забьют" in tl or "оз" in tl:
            odd = odds_map.get("oz")
        elif "броск" in tl and "итб" in tl and pt:
            odd = s_it.get(pt)
            if not odd and s_it:
                k_near = min(s_it.keys(), key=lambda x: abs(float(x) - float(pt)))
                if abs(float(k_near) - float(pt)) <= 3.5:
                    odd, alt_lbl = s_it[k_near], f" (ИТБ {k_near})"
        elif "итб" in tl and pt and "броск" not in tl and "удар" not in tl and "фол" not in tl and "штраф" not in tl and "углов" not in tl:
            odd = it_over.get(pt)
            if not odd and it_over:
                k_near = min(it_over.keys(), key=lambda x: abs(float(x) - float(pt)))
                if abs(float(k_near) - float(pt)) <= 1.5:
                    odd, alt_lbl = it_over[k_near], f" (ИТБ {k_near})"
        elif "штраф" in tl and "тб" in tl and pt:
            odd = pm_o.get(pt)
        elif "удар" in tl and "створ" in tl and "тб" in tl and pt:
            odd = sot_o.get(pt)
        elif "фол" in tl and "тб" in tl and pt:
            odd = fl_o.get(pt)
        elif "броск" in tl and "тб" in tl and pt:
            odd = s_over.get(pt)
            if not odd and s_over:
                k_near = min(s_over.keys(), key=lambda x: abs(float(x) - float(pt)))
                odd, alt_lbl = s_over[k_near], f" (ТБ {k_near})"
        elif "углов" in tl and "тб" in tl and pt:
            odd = c_over.get(pt)
        elif ("жк" in tl or "карт" in tl) and "тб" in tl and pt:
            odd = k_over.get(pt)
        elif "тб" in tl and pt:
            odd = t_over.get(pt) or (odds_map.get("tb") if pt in str(odds_map.get("tb_label", "")) else None)
            if not odd and t_over:
                k_near = min(t_over.keys(), key=lambda x: abs(float(x) - float(pt)))
                if abs(float(k_near) - float(pt)) <= 1.5:
                    odd, alt_lbl = t_over[k_near], f" (ТБ {k_near})"
        elif "тм" in tl and pt:
            odd = t_under.get(pt) or (odds_map.get("tm") if pt in str(odds_map.get("tm_label", "")) else None)
            if not odd and t_under:
                k_near = min(t_under.keys(), key=lambda x: abs(float(x) - float(pt)))
                odd, alt_lbl = t_under[k_near], f" (ТМ {k_near})"
        out.append(f"{t} • 💰 Кэф {float(odd):.2f}{alt_lbl}" if odd else t)
    return out


def _build_fb_ai_summary(m_dict, home_stats, away_stats, ref_info, h2h_list, odds_map=None):
    odds_map = odds_map or {}
    insights = []
    hm = home_stats.get("metrics") or {}
    am = away_stats.get("metrics") or {}
    hn = m_dict.get("home_name", "Хозяева")
    an = m_dict.get("away_name", "Гости")
    n_h = home_stats.get("games", 0)
    n_a = away_stats.get("games", 0)

    if not hm or not am or n_h < 3 or n_a < 3:
        return ["Недостаточно сыгранных матчей в выборке для формирования аналитического вывода."]

    hg_tot = hm.get("goals_for", {}).get("avg_total", 0)
    ag_tot = am.get("goals_for", {}).get("avg_total", 0)
    hg_for = hm.get("goals_for", {}).get("avg_for", 0)
    hg_ag = hm.get("goals_for", {}).get("avg_against", 0)
    ag_for = am.get("goals_for", {}).get("avg_for", 0)
    ag_ag = am.get("goals_for", {}).get("avg_against", 0)

    h2h_tb25 = 0
    h2h_cnt = len(h2h_list)
    for h in h2h_list:
        hs = h.get("home_score") or 0
        as_ = h.get("away_score") or 0
        if (hs + as_) > 2.5:
            h2h_tb25 += 1

    if (hg_tot + ag_tot) / 2 >= 2.85:
        txt = f"⚽ <b>Голы (ТБ 2.5 / ОЗ):</b> высокая результативность на отрезке — средний тотал {hn} <b>{hg_tot}</b>, у {an} <b>{ag_tot}</b>."
        if h2h_cnt >= 3 and h2h_tb25 >= int(h2h_cnt * 0.7):
            txt += f" Подтверждается очными встречами: ТБ 2.5 зашёл в <b>{h2h_tb25} из {h2h_cnt}</b> H2H."
        if hg_for >= 1.1 and hg_ag >= 1.1 and ag_for >= 1.1 and ag_ag >= 1.1:
            txt += " Обе команды много забивают и пропускают (высокий потенциал «Обе забьют»)." + _fmt_odd_tag(odds_map, ["tb"], "ТБ в БК") + _fmt_odd_tag(odds_map, ["oz"], "ОЗ в БК")
        insights.append(txt)
    elif (hg_tot + ag_tot) / 2 <= 2.15:
        insights.append(f"🛡️ <b>Голы (ТМ 2.5):</b> низовой профиль команд — средний общий тотал {hn} всего <b>{hg_tot}</b>, у {an} <b>{ag_tot}</b>." + _fmt_odd_tag(odds_map, ["tm"], "ТМ в БК"))

    hy_for = hm.get("yellow_cards", {}).get("avg_for", 0)
    ay_for = am.get("yellow_cards", {}).get("avg_for", 0)
    hy_tot = hm.get("yellow_cards", {}).get("avg_total", 0)
    ay_tot = am.get("yellow_cards", {}).get("avg_total", 0)
    ref_y = ref_info.get("yellow_avg") or 0
    ref_name = ref_info.get("name") or "Не назначен"

    if (hy_tot + ay_tot) / 2 >= 4.1 or ref_y >= 4.2:
        txt = f"🟨 <b>Жёлтые карточки:</b> в матчах {hn} в среднем <b>{hy_tot} ЖК</b> (сами получают {hy_for}), у {an} — <b>{ay_tot} ЖК</b> ({ay_for})."
        if ref_y > 0 and ref_name != "Не назначен":
            txt += f" Арбитр {ref_name} показывает в среднем <b>{ref_y} ЖК</b> за игру."
        if hy_for >= 2.2:
            txt += f" Выделяется ИТБ {hn} по ЖК ({hy_for} за матч)."
        elif ay_for >= 2.2:
            txt += f" Выделяется ИТБ {an} по ЖК ({ay_for} за матч)."
        insights.append(txt)
    elif (hy_tot + ay_tot) / 2 <= 3.1:
        insights.append(f"🟩 <b>Дисциплина (ТМ по ЖК):</b> обе команды играют корректно — средний общий тотал карт <b>{round((hy_tot + ay_tot)/2, 2)}</b>.")

    hc_tot = hm.get("corners", {}).get("avg_total", 0)
    ac_tot = am.get("corners", {}).get("avg_total", 0)
    hc_for = hm.get("corners", {}).get("avg_for", 0)
    ac_for = am.get("corners", {}).get("avg_for", 0)

    h2h_corners = []
    for h in h2h_list:
        cs = h.get("corners_str", "")
        if ":" in cs:
            try:
                p1, p2 = [int(x.strip()) for x in cs.split(":")]
                h2h_corners.append(p1 + p2)
            except Exception:
                pass

    if (hc_tot + ac_tot) / 2 >= 10.0:
        txt = f"🚩 <b>Угловые:</b> на дистанции команды верховые — средний тотал {hn} <b>{hc_tot}</b> (подают {hc_for}), у {an} <b>{ac_tot}</b> (подают {ac_for})."
        if len(h2h_corners) >= 3:
            avg_h2h_c = round(sum(h2h_corners) / len(h2h_corners), 1)
            if avg_h2h_c < 8.5:
                txt += f" ⚠️ <b>Внимание, расхождение с H2H:</b> в последних {len(h2h_corners)} очных играх средний тотал угловых всего <b>{avg_h2h_c}</b> — рынок нестабилен."
            else:
                txt += f" Подтверждается личками: в H2H в среднем <b>{avg_h2h_c}</b> угловых."
        insights.append(txt)
    elif (hc_tot + ac_tot) / 2 <= 8.5:
        insights.append(f"🚩 <b>Угловые (ТМ):</b> невысокая активность на флангах — средний общий тотал <b>{round((hc_tot + ac_tot)/2, 2)}</b> угловых.")

    hsot = hm.get("shots_on_target", {}).get("avg_total", 0)
    asot = am.get("shots_on_target", {}).get("avg_total", 0)
    if (hsot + asot) / 2 >= 9.2:
        insights.append(f"🎯 <b>Удары в створ:</b> открытый атакующий футбол — в среднем <b>{round((hsot + asot)/2, 1)}</b> ударов в створ за матч.")

    for k_ord, def_lbl in [("p1", "П1"), ("x", "Х"), ("p2", "П2"), ("tb", "ТБ"), ("tm", "ТМ"), ("oz", "ОЗ")]:
        b = _fmt_odd_tag(odds_map, [k_ord], def_lbl)
    if not insights:
        insights.append(f"⚖️ <b>Баланс показателей:</b> резких статистических перекосов по дистанции ({n_h}/{n_a} игр) не выявлено — показатели близки к средним по лиге.")

    return insights



def _to_ru_name(raw_name: str, sport: str = "fb") -> str:
    if not raw_name:
        return ""
    clean = re.sub(r"^[^a-zA-Zа-яА-Я0-9]+", "", str(raw_name)).strip()
    if not clean:
        return str(raw_name)
    try:
        from modules.teams_ru import fmt_fb, fmt_nhl
        fn = fmt_nhl if sport == "nhl" else fmt_fb
        res = str(fn(clean) or "").strip()
        res_clean = re.sub(r"^[^a-zA-Zа-яА-Я0-9]+", "", res).strip()
        if res_clean and re.search(r"[а-яА-Я]", res_clean):
            return res_clean
    except Exception:
        pass
    try:
        tdict_path = os.path.join(BASE_DIR, "teams_dict.json")
        if os.path.exists(tdict_path):
            import json
            with open(tdict_path, "r", encoding="utf-8") as f:
                td = json.load(f)
            nk = _norm_key(clean)
            if isinstance(td, dict):
                for k, v in td.items():
                    vals = [k]
                    if isinstance(v, list):
                        vals.extend(str(x) for x in v)
                    elif isinstance(v, dict):
                        for vv in v.values():
                            if isinstance(vv, str): vals.append(vv)
                            elif isinstance(vv, list): vals.extend(str(x) for x in vv)
                    elif isinstance(v, str):
                        vals.append(v)
                    if any(_norm_key(x) == nk for x in vals if x):
                        ru_cand = next((x for x in vals if re.search(r"[а-яА-Я]", str(x))), None)
                        if ru_cand:
                            return re.sub(r"^[^a-zA-Zа-яА-Я0-9]+", "", str(ru_cand)).strip()
    except Exception:
        pass
    return clean



def _enrich_trends_with_odds(trends: list, odds_map: dict, is_away: bool = False) -> list:
    if not trends or not odds_map:
        return trends
    out = []
    t_over = odds_map.get("totals_over") or {}
    t_under = odds_map.get("totals_under") or {}
    it_over = (odds_map.get("it2_over") if is_away else odds_map.get("it1_over")) or {}
    c_over = odds_map.get("corners_over") or {}
    k_over = odds_map.get("cards_over") or {}
    s_over = odds_map.get("shots_over") or {}
    s_it = (odds_map.get("shots_it2") if is_away else odds_map.get("shots_it1")) or {}
    sot_o = odds_map.get("sot_over") or {}
    fl_o = odds_map.get("fouls_over") or {}
    pm_o = odds_map.get("pim_over") or {}
    for t in trends:
        tl = t.lower()
        odd = None
        m = re.search(r"(\d+\.\d+|\d+)", tl)
        pt = m.group(1) if m else ""
        alt_lbl = ""
        if "побед" in tl:
            odd = odds_map.get("p2" if is_away else "p1")
        elif "обе забьют" in tl or "оз" in tl:
            odd = odds_map.get("oz")
        elif "броск" in tl and "итб" in tl and pt:
            odd = s_it.get(pt)
            if not odd and s_it:
                k_near = min(s_it.keys(), key=lambda x: abs(float(x) - float(pt)))
                if abs(float(k_near) - float(pt)) <= 3.5:
                    odd, alt_lbl = s_it[k_near], f" (ИТБ {k_near})"
        elif "итб" in tl and pt and "броск" not in tl and "удар" not in tl and "фол" not in tl and "штраф" not in tl and "углов" not in tl:
            odd = it_over.get(pt)
            if not odd and it_over:
                k_near = min(it_over.keys(), key=lambda x: abs(float(x) - float(pt)))
                if abs(float(k_near) - float(pt)) <= 1.5:
                    odd, alt_lbl = it_over[k_near], f" (ИТБ {k_near})"
        elif "штраф" in tl and "тб" in tl and pt:
            odd = pm_o.get(pt)
        elif "удар" in tl and "створ" in tl and "тб" in tl and pt:
            odd = sot_o.get(pt)
        elif "фол" in tl and "тб" in tl and pt:
            odd = fl_o.get(pt)
        elif "броск" in tl and "тб" in tl and pt:
            odd = s_over.get(pt)
            if not odd and s_over:
                k_near = min(s_over.keys(), key=lambda x: abs(float(x) - float(pt)))
                odd, alt_lbl = s_over[k_near], f" (ТБ {k_near})"
        elif "углов" in tl and "тб" in tl and pt:
            odd = c_over.get(pt)
        elif ("жк" in tl or "карт" in tl) and "тб" in tl and pt:
            odd = k_over.get(pt)
        elif "тб" in tl and pt:
            odd = t_over.get(pt) or (odds_map.get("tb") if pt in str(odds_map.get("tb_label", "")) else None)
            if not odd and t_over:
                k_near = min(t_over.keys(), key=lambda x: abs(float(x) - float(pt)))
                if abs(float(k_near) - float(pt)) <= 1.5:
                    odd, alt_lbl = t_over[k_near], f" (ТБ {k_near})"
        elif "тм" in tl and pt:
            odd = t_under.get(pt) or (odds_map.get("tm") if pt in str(odds_map.get("tm_label", "")) else None)
            if not odd and t_under:
                k_near = min(t_under.keys(), key=lambda x: abs(float(x) - float(pt)))
                odd, alt_lbl = t_under[k_near], f" (ТМ {k_near})"
        out.append(f"{t} • 💰 Кэф {float(odd):.2f}{alt_lbl}" if odd else t)
    return out

def _lookup_bk_odds(conn, h_name: str, a_name: str, sport_ru: str = "Футбол") -> dict:
    odds_found = {}
    h_clean = re.sub(r"^[^a-zA-Zа-яА-Я0-9]+", "", str(h_name or "")).strip()
    a_clean = re.sub(r"^[^a-zA-Zа-яА-Я0-9]+", "", str(a_name or "")).strip()
    if not h_clean or not a_clean:
        return odds_found

    def _collect_variants(raw_nm: str):
        res = set()
        for base in (raw_nm, _to_ru_name(raw_nm, "fb"), _to_ru_name(raw_nm, "nhl")):
            if not base:
                continue
            low = base.lower().strip()
            res.add(low)
            res.add(_norm_key(low))
            for tok in re.split(r"[\s\-]+", low):
                if len(tok) >= 4 and tok not in ("real", "club", "united", "city", "sport", "athletic", "atletico", "borussia", "inter", "dynamo", "spartak"):
                    res.add(tok)
        try:
            from team_resolver import norm_team_key
            nk = norm_team_key(raw_nm)
            if nk:
                res.add(nk.lower().strip())
                res.add(_norm_key(nk))
        except Exception:
            pass
        try:
            aliases = _load_aliases_map()
            for c in list(res):
                for al in aliases.get(_norm_key(c), []):
                    res.add(al)
        except Exception:
            pass
        return {x for x in res if x}

    h_vars = _collect_variants(h_clean)
    a_vars = _collect_variants(a_clean)

    try:
        omap = {}  # Отключён внешний TheOddsAPI в пользу прямого Fonbet JSON
        matched = None
        for (k1, k2), v in omap.items():
            k1l, k2l = str(k1).lower().strip(), str(k2).lower().strip()
            k1n, k2n = _norm_key(k1l), _norm_key(k2l)
            h_ok = (k1l in h_vars) or (k1n in h_vars) or any(len(hv) >= 4 and (hv in k1n or k1n in hv) for hv in h_vars)
            a_ok = (k2l in a_vars) or (k2n in a_vars) or any(len(av) >= 4 and (av in k2n or k2n in av) for av in a_vars)
            if h_ok and a_ok:
                matched = v
                break

        if isinstance(matched, dict):
            for mk, mv in matched.items():
                if not mv:
                    continue
                val = mv[1] if isinstance(mv, (list, tuple)) and len(mv) > 1 else mv
                mku = str(mk).upper()
                if mku in ("П1", "P1", "1", "HOME"):
                    odds_found["p1"] = val
                    odds_found["p1_label"] = str(mk)
                elif mku in ("Х", "X", "DRAW"):
                    odds_found["x"] = val
                    odds_found["x_label"] = str(mk)
                elif mku in ("П2", "P2", "2", "AWAY"):
                    odds_found["p2"] = val
                    odds_found["p2_label"] = str(mk)
                elif "ОЗ" in mku or "BTTS" in mku:
                    odds_found["oz"] = val
                    odds_found["oz_label"] = str(mk)
                elif "ТБ" in mku or "OVER" in mku:
                    if "ALT" not in mku or "tb" not in odds_found:
                        odds_found["tb"] = val
                        lbl = f"ТБ {mv[0]}" if isinstance(mv, (list, tuple)) else str(mk)
                        odds_found["tb_label"] = lbl
                elif "ТМ" in mku or "UNDER" in mku:
                    if "ALT" not in mku or "tm" not in odds_found:
                        odds_found["tm"] = val
                        lbl = f"ТМ {mv[0]}" if isinstance(mv, (list, tuple)) else str(mk)
                        odds_found["tm_label"] = lbl
                else:
                    odds_found.setdefault("any", val)
                    odds_found.setdefault("any_label", str(mk))
    except Exception as e:
        print(f"[WARN] _lookup_bk_odds: {e}")

    try:
        from odds_parser import fetch_full_event_odds
        sp_code = "nhl" if "хоккей" in sport_ru.lower() else "fb"
        h_tr = _to_ru_name(h_clean, sp_code) or h_clean
        a_tr = _to_ru_name(a_clean, sp_code) or a_clean
        raw = fetch_full_event_odds(sport_ru, h_tr, a_tr) or {}
        if not raw and (h_tr != h_clean or a_tr != a_clean):
            raw = fetch_full_event_odds(sport_ru, h_clean, a_clean) or {}
        if raw.get("p1"): odds_found["p1"] = float(raw["p1"]); odds_found["p1_label"] = "П1"
        if raw.get("x"): odds_found["x"] = float(raw["x"]); odds_found["x_label"] = "Х"
        if raw.get("p2"): odds_found["p2"] = float(raw["p2"]); odds_found["p2_label"] = "П2"
        if raw.get("1x"): odds_found["1x"] = float(raw["1x"]); odds_found["1x_label"] = "1Х"
        if raw.get("o25"): odds_found["tb"] = float(raw["o25"]); odds_found["tb_label"] = "ТБ 2.5"
        if raw.get("u25"): odds_found["tm"] = float(raw["u25"]); odds_found["tm_label"] = "ТМ 2.5"
        if raw.get("nhl_o55"): odds_found["tb"] = float(raw["nhl_o55"]); odds_found["tb_label"] = "ТБ 5.5"
        elif raw.get("nhl_o50"): odds_found["tb"] = float(raw["nhl_o50"]); odds_found["tb_label"] = "ТБ 5.0"
        elif raw.get("nhl_o45"): odds_found["tb"] = float(raw["nhl_o45"]); odds_found["tb_label"] = "ТБ 4.5"
        elif raw.get("nhl_o_alt"): odds_found["tb"] = float(raw["nhl_o_alt"][1]); odds_found["tb_label"] = f"ТБ {raw['nhl_o_alt'][0]}"
        if raw.get("nhl_u55"): odds_found["tm"] = float(raw["nhl_u55"]); odds_found["tm_label"] = "ТМ 5.5"
        elif raw.get("nhl_u50"): odds_found["tm"] = float(raw["nhl_u50"]); odds_found["tm_label"] = "ТМ 5.0"
        elif raw.get("nhl_u45"): odds_found["tm"] = float(raw["nhl_u45"]); odds_found["tm_label"] = "ТМ 4.5"
        elif raw.get("nhl_u_alt"): odds_found["tm"] = float(raw["nhl_u_alt"][1]); odds_found["tm_label"] = f"ТМ {raw['nhl_u_alt'][0]}"
        for dk in ("totals_over", "totals_under", "it1_over", "it2_over", "corners_over", "cards_over", "shots_over", "shots_under", "shots_it1", "shots_it2", "pim_over", "sot_over", "fouls_over"):
            if isinstance(raw.get(dk), dict):
                odds_found[dk] = raw[dk]
        for sk in ("shots_p1", "shots_p2"):
            if raw.get(sk): odds_found[sk] = float(raw[sk])
        if raw.get("oz"):
            odds_found["oz"] = float(raw["oz"])
    except Exception:
        pass
    return odds_found


def _fmt_odd_tag(odds_dict: dict, keys: list, label: str = "Кэф БК"):
    for k in keys:
        val = odds_dict.get(k)
        if val:
            try:
                fval = float(val)
                if fval > 1.01:
                    custom_lbl = odds_dict.get(f"{k}_label") or label
                    return f' <span style="display:inline-block;background:rgba(245,158,11,0.18);border:1px solid rgba(245,158,11,0.45);color:#fcd34d;padding:1px 7px;border-radius:5px;font-size:12px;font-weight:700;margin-left:6px;">💰 {custom_lbl}: {fval:.2f}</span>'
            except Exception:
                pass
    return ""



def _build_nhl_ai_summary(home_name: str, away_name: str, h_stats: dict, a_stats: dict, h2h_list: list, odds_map: dict):
    insights = []
    hm = h_stats.get("metrics") or {}
    am = a_stats.get("metrics") or {}
    nh = h_stats.get("games", 0)
    na = a_stats.get("games", 0)
    if not hm or not am or nh < 3 or na < 3:
        return ["Недостаточно матчей в выборке для формирования аналитического вывода."]

    hs_tot = hm.get("score", {}).get("avg_total", 0)
    as_tot = am.get("score", {}).get("avg_total", 0)
    avg_tot = round((hs_tot + as_tot) / 2, 2)

    h2h_tb55 = sum(1 for x in h2h_list if (int(x.get("score") or 0) + int(x.get("opp_score") or 0)) >= 6)
    h2h_n = len(h2h_list)

    if avg_tot >= 5.9:
        odd_tag = _fmt_odd_tag(odds_map, ["tb"], "ТБ 5.5 в БК")
        h2h_note = f" В очных встречах ТБ 5.5 пробивался в <b>{h2h_tb55} из {h2h_n}</b> игр." if h2h_n >= 3 and h2h_tb55 >= int(h2h_n * 0.65) else ""
        insights.append(f"🔥 <b>Шайбы (ТБ 5.5 / 6.0):</b> высокая результативность — средний тотал {home_name} <b>{hs_tot}</b>, у {away_name} <b>{as_tot}</b>.{h2h_note}{odd_tag}")
    elif avg_tot <= 5.35:
        odd_tag = _fmt_odd_tag(odds_map, ["tm"], "ТМ 5.5 в БК")
        insights.append(f"🛡️ <b>Шайбы (ТМ 5.5):</b> низовой хоккей — средний общий тотал {home_name} <b>{hs_tot}</b>, у {away_name} <b>{as_tot}</b>.{odd_tag}")

    h_win = h_stats.get("win_pct", 0)
    a_win = a_stats.get("win_pct", 0)
    if h_win - a_win >= 18:
        odd_tag = _fmt_odd_tag(odds_map, ["p1"], "П1 в БК")
        insights.append(f"🏒 <b>Форма команд:</b> явный перевес по победам у <b>{home_name}</b> ({h_win}% против {a_win}% на отрезке).{odd_tag}")
    elif a_win - h_win >= 18:
        odd_tag = _fmt_odd_tag(odds_map, ["p2"], "П2 в БК")
        insights.append(f"🏒 <b>Форма команд:</b> явный перевес по победам у <b>{away_name}</b> ({a_win}% против {h_win}% на отрезке).{odd_tag}")

    h_sh = hm.get("shots", {}).get("avg_total", 0)
    a_sh = am.get("shots", {}).get("avg_total", 0)
    if (h_sh + a_sh) / 2 >= 58.5:
        insights.append(f"🎯 <b>Броски в створ:</b> высокий темп атак — в играх {home_name} в среднем <b>{h_sh}</b> бросков, у {away_name} — <b>{a_sh}</b>.")

    h_pp = hm.get("pp_goals", {}).get("avg_for", 0)
    a_pp = am.get("pp_goals", {}).get("avg_for", 0)
    if (h_pp + a_pp) >= 1.35:
        insights.append(f"⚡ <b>Игра в большинстве:</b> команды эффективно реализуют лишнего — в сумме <b>{round(h_pp + a_pp, 2)}</b> шайбы в PP за матч ({home_name}: {h_pp}, {away_name}: {a_pp}).")

    h_hits = hm.get("hits", {}).get("avg_total", 0)
    a_hits = am.get("hits", {}).get("avg_total", 0)
    if (h_hits + a_hits) / 2 >= 44.0:
        insights.append(f"💥 <b>Силовая борьба:</b> жёсткий контактный хоккей — в среднем <b>{round((h_hits + a_hits)/2, 1)}</b> силовых приёмов за игру.")

    if h2h_n >= 3:
        h_h2h_w = sum(1 for x in h2h_list if int(x.get("score") or 0) > int(x.get("opp_score") or 0))
        if h_h2h_w >= int(h2h_n * 0.75):
            insights.append(f"⚔️ <b>Перевес в личных встречах (H2H):</b> {home_name} выиграл <b>{h_h2h_w} из {h2h_n}</b> последних очных матчей.")
        elif (h2h_n - h_h2h_w) >= int(h2h_n * 0.75):
            insights.append(f"⚔️ <b>Перевес в личных встречах (H2H):</b> {away_name} выиграл <b>{h2h_n - h_h2h_w} из {h2h_n}</b> последних очных матчей.")

    if not insights:
        insights.append(f"⚖️ <b>Баланс показателей:</b> команды идут ровно по дистанции ({nh}/{na} игр), без резких перекосов по шайбам и броскам.")
    return insights


def _build_atp_ai_summary(p1_info: dict, p2_info: dict, h2h_list: list, surface: str, odds_map: dict):
    insights = []
    s1 = p1_info.get("stats") or {}
    s2 = p2_info.get("stats") or {}
    m1 = s1.get("metrics") or {}
    m2 = s2.get("metrics") or {}
    n1 = p1_info.get("name", "Игрок 1")
    n2 = p2_info.get("name", "Игрок 2")
    g1 = s1.get("games", 0)
    g2 = s2.get("games", 0)

    if g1 < 3 or g2 < 3:
        return ["Недостаточно матчей на выбранном покрытии для аналитического резюме."]

    w1 = s1.get("win_pct", 0)
    w2 = s2.get("win_pct", 0)
    sf_txt = f"на покрытии {surface}" if surface != "ALL" else "по всем покрытиям"
    if w1 - w2 >= 18:
        odd_tag = _fmt_odd_tag(odds_map, ["p1"], "П1 в БК")
        insights.append(f"🎾 <b>Текущая форма ({sf_txt}):</b> преимущество у <b>{n1}</b> — <b>{w1}%</b> побед против <b>{w2}%</b> у {n2}.{odd_tag}")
    elif w2 - w1 >= 18:
        odd_tag = _fmt_odd_tag(odds_map, ["p2"], "П2 в БК")
        insights.append(f"🎾 <b>Текущая форма ({sf_txt}):</b> преимущество у <b>{n2}</b> — <b>{w2}%</b> побед против <b>{w1}%</b> у {n1}.{odd_tag}")

    ace1 = m1.get("aces", {}).get("val", 0)
    ace2 = m2.get("aces", {}).get("val", 0)
    if isinstance(ace1, (int, float)) and isinstance(ace2, (int, float)) and (ace1 + ace2) >= 15.0:
        insights.append(f"⚡ <b>Подача и эйсы (ТБ):</b> оба игрока уверенно держат подачу — в сумме в среднем <b>{round(ace1 + ace2, 1)} эйсов</b> за матч ({n1}: {ace1}, {n2}: {ace2}).")

    fw1 = m1.get("first_won", {}).get("val", 0)
    fw2 = m2.get("first_won", {}).get("val", 0)
    if isinstance(fw1, (int, float)) and isinstance(fw2, (int, float)) and fw1 >= 75 and fw2 >= 75:
        odd_tag = _fmt_odd_tag(odds_map, ["tb"], "ТБ геймов в БК")
        insights.append(f"🔒 <b>Холд подачи (ТБ / Тай-брейк):</b> высокий процент выигрыша на 1-й подаче у обоих (<b>{fw1}%</b> и <b>{fw2}%</b>) снижает число брейков.{odd_tag}")

    if h2h_list:
        p1_wins = sum(1 for h in h2h_list if h.get("won") == 1)
        p2_wins = len(h2h_list) - p1_wins
        insights.append(f"⚔️ <b>Очные встречи (H2H):</b> счёт личных встреч в базе — <b>{p1_wins} : {p2_wins}</b> (всего {len(h2h_list)} игр).")

    if not insights:
        insights.append(f"⚖️ <b>Равный матчап:</b> соперники показывают сопоставимую статистику подачи и винрейта ({w1}% против {w2}%).")
    return insights


@router.get("/api/mc/matches")
async def api_mc_matches(league_id: int = 0, period: str = "today"):
    init_mc_tables()
    conn = get_conn()
    from datetime import timezone, timedelta
    msk = timezone(timedelta(hours=3))
    now_msk = datetime.now(msk)
    day_start = now_msk.replace(hour=6, minute=0, second=0, microsecond=0)
    if now_msk.hour < 6:
        day_start = day_start - timedelta(days=1)
    day_end = day_start + timedelta(days=1)

    q = """
        SELECT match_id, league_id, league_name, start_timestamp, status,
               home_id, away_id, home_name, away_name, home_score, away_score, referee_name, stats_loaded
        FROM mc_matches
        WHERE 1=1
    """
    params = []
    if league_id > 0:
        q += " AND league_id = ?"
        params.append(league_id)

    if period == "today":
        ts_from = int(day_start.timestamp())
        ts_to = int(day_end.timestamp())
        q += " AND start_timestamp >= ? AND start_timestamp < ? AND status != 'finished' ORDER BY start_timestamp ASC LIMIT 120"
        params.extend([ts_from, ts_to])
    else:
        q += " AND status = 'finished' ORDER BY start_timestamp DESC LIMIT 80"

    rows = conn.execute(q, params).fetchall()
    conn.close()
    res_list = []
    for r in rows:
        d = dict(r)
        d["home_name_en"] = d["home_name"]
        d["away_name_en"] = d["away_name"]
        d["home_name"] = _to_ru_name(d["home_name"], "fb")
        d["away_name"] = _to_ru_name(d["away_name"], "fb")
        res_list.append(d)
    return res_list


@router.get("/api/mc/card/{match_id}")
async def api_mc_card(
    match_id: int, last_n: int = 10, venue_split: bool = False
):
    try:
        init_mc_tables()
        conn = get_conn()
        m = conn.execute(
            "SELECT * FROM mc_matches WHERE match_id = ?", (match_id,)
        ).fetchone()
        if not m:
            conn.close()
            return JSONResponse({"error": "Матч не найден"}, status_code=404)

        m_dict = dict(m); m_dict["home_name_en"] = m_dict.get("home_name"); m_dict["away_name_en"] = m_dict.get("away_name"); m_dict["home_name"] = _to_ru_name(m_dict.get("home_name"), "fb"); m_dict["away_name"] = _to_ru_name(m_dict.get("away_name"), "fb")

        if not m_dict.get("injuries_json") and match_id > 0:
            conn.close()
            try:
                enrich_match_details(match_id)
            except Exception as e:
                print(f"[WARN] enrich_match_details({match_id}) error: {e}")
            conn = get_conn()
            m = conn.execute(
                "SELECT * FROM mc_matches WHERE match_id = ?", (match_id,)
            ).fetchone()
            m_dict = dict(m); m_dict["home_name_en"] = m_dict.get("home_name"); m_dict["away_name_en"] = m_dict.get("away_name"); m_dict["home_name"] = _to_ru_name(m_dict.get("home_name"), "fb"); m_dict["away_name"] = _to_ru_name(m_dict.get("away_name"), "fb")

        home_stats = _calc_team_slice(
            conn, m_dict["home_id"], last_n, "home" if venue_split else "all"
        )
        away_stats = _calc_team_slice(
            conn, m_dict["away_id"], last_n, "away" if venue_split else "all"
        )

        h2h_rows = conn.execute(
            "SELECT * FROM mc_matches "
            "WHERE status='finished' "
            "AND ((home_id=? AND away_id=?) OR (home_id=? AND away_id=?)) "
            "ORDER BY start_timestamp DESC LIMIT 5",
            (m_dict["home_id"], m_dict["away_id"], m_dict["away_id"], m_dict["home_id"]),
        ).fetchall()

        h2h_out = []
        for x in h2h_rows:
            xd = dict(x)
            st_rows = conn.execute(
                "SELECT team_id, corners, yellow_cards FROM mc_match_stats WHERE match_id = ?",
                (xd["match_id"],),
            ).fetchall()
            st_map = {r["team_id"]: dict(r) for r in st_rows}
            hs = st_map.get(xd["home_id"])
            as_ = st_map.get(xd["away_id"])
            xd["home_name"] = _to_ru_name(xd.get("home_name"), "fb"); xd["away_name"] = _to_ru_name(xd.get("away_name"), "fb"); xd["corners_str"] = f"{hs['corners']} : {as_['corners']}" if (hs and as_) else "-"
            xd["yc_str"] = f"{hs['yellow_cards']} : {as_['yellow_cards']}" if (hs and as_) else "-"
            h2h_out.append(xd)

        bk_odds = _lookup_bk_odds(conn, m_dict.get('home_name', ''), m_dict.get('away_name', ''))
        conn.close()

        inj_parsed = {"home": [], "away": []}
        if m_dict.get("injuries_json"):
            try:
                inj_parsed = json.loads(m_dict["injuries_json"])
            except Exception:
                pass

        ref_payload = {
            "name": m_dict.get("referee_name") or "Не назначен",
            "games": m_dict.get("referee_games") or 0,
            "yellow_avg": m_dict.get("referee_yellow_avg") or 0,
            "red_avg": m_dict.get("referee_red_avg") or 0,
        }

        home_stats["trends"] = _enrich_trends_with_odds(home_stats.get("trends", []), bk_odds)
        away_stats["trends"] = _enrich_trends_with_odds(away_stats.get("trends", []), bk_odds, is_away=True)
        _log_strong_mc_trends("Футбол", m_dict.get("league_name", "Футбол"), m_dict.get("home_name", ""), m_dict.get("away_name", ""), home_stats["trends"], away_stats["trends"])
        ai_summary = _build_fb_ai_summary(m_dict, home_stats, away_stats, ref_payload, h2h_out, bk_odds)

        match_overview = None
        if m_dict.get("status") == "finished":
            try:
                c2 = get_conn()
                ms = c2.execute("SELECT * FROM mc_match_stats WHERE match_id = ?", (match_id,)).fetchall()
                c2.close()
                if len(ms) >= 2:
                    bm = {r["team_id"]: dict(r) for r in ms}
                    if bm.get(m_dict["home_id"]) and bm.get(m_dict["away_id"]):
                        match_overview = {"sport": "fb", "home": bm[m_dict["home_id"]], "away": bm[m_dict["away_id"]]}
            except Exception:
                pass
        return {
            "match": m_dict, "injuries": inj_parsed, "referee": ref_payload,
            "home_stats": home_stats, "away_stats": away_stats,
            "h2h": h2h_out, "ai_summary": ai_summary, "match_overview": match_overview,
        }
    except Exception as e:
        tb = traceback.format_exc()
        print(f"[ERROR] /api/mc/card/{match_id}: {e}")
        return JSONResponse({"error": str(e), "trace": tb}, status_code=500)


# ==========================================
# ХОККЕЙ (NHL) И ТЕННИС (ATP)
# ==========================================

@router.get("/api/mc/nhl/teams")
async def api_mc_nhl_teams():
    conn = get_conn()
    rows = conn.execute(
        "SELECT DISTINCT team_id, team_name FROM mc_nhl_stats WHERE team_name != '' ORDER BY team_name"
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def _calc_nhl_slice(conn, team_id: int, last_n: int = 10, venue: str = "all"):
    q = "SELECT * FROM mc_nhl_stats WHERE team_id = ?"
    params = [team_id]
    if venue == "home":
        q += " AND is_home = 1"
    elif venue == "away":
        q += " AND is_home = 0"
    q += " ORDER BY date_ts DESC LIMIT ?"
    params.append(last_n)
    rows = conn.execute(q, params).fetchall()
    if not rows:
        return {"games": 0, "metrics": {}, "trends": [], "win_pct": 0}

    n = len(rows)
    wins = sum(r["won"] for r in rows)

    gids = [r["game_id"] for r in rows]
    ph = ",".join("?" * len(gids))
    opp_rows = conn.execute(
        f"SELECT * FROM mc_nhl_stats WHERE game_id IN ({ph}) AND team_id != ?",
        (*gids, team_id),
    ).fetchall()
    opp_map = {r["game_id"]: dict(r) for r in opp_rows}

    pairs = [
        ("score", "opp_score", "Шайбы"),
        ("shots", "opp_shots", "Броски в створ"),
        ("pp_goals", "pp_goals", "Голы в большинстве"),
        ("pp_opp", "pp_opp", "Попытки большинства"),
        ("pim", "pim", "Штрафные минуты (PIM)"),
        ("hits", "hits", "Силовые приёмы (Hits)"),
        ("blocked_shots", "blocked_shots", "Блокшоты"),
        ("faceoff_pct", "faceoff_pct", "Вбрасывания (%)"),
        ("giveaways", "giveaways", "Потери шайбы"),
        ("takeaways", "takeaways", "Перехваты"),
    ]

    metrics = {}
    for col, opp_col, label in pairs:
        v_for = [r[col] or 0 for r in rows]
        v_ag = []
        for r in rows:
            if col in ("score", "shots"):
                v_ag.append(r[opp_col] or 0)
            else:
                op = opp_map.get(r["game_id"])
                v_ag.append((op[opp_col] or 0) if op else 0)
        v_tot = [round(a + b, 2) for a, b in zip(v_for, v_ag)]
        metrics[col] = {
            "label": label,
            "avg_for": round(sum(v_for) / n, 2),
            "avg_against": round(sum(v_ag) / n, 2),
            "avg_total": "-" if col == "faceoff_pct" else round(sum(v_tot) / n, 2),
        }

    trends = []
    tb55 = sum(1 for r in rows if (r["score"] + r["opp_score"]) > 5.5)
    tm55 = sum(1 for r in rows if (r["score"] + r["opp_score"]) < 5.5)
    itb25 = sum(1 for r in rows if (r["score"] or 0) >= 3)
    sh60 = sum(1 for r in rows if (r["shots"] + r["opp_shots"]) > 59.5)
    pp_hit = sum(1 for r in rows if (r["pp_goals"] or 0) >= 1)
    if n >= 5 and wins / n >= 0.7:
        trends.append(f"Победы: в {wins} из {n} матчей ({round(wins*100/n)}%)")
    if n >= 5 and tb55 / n >= 0.7:
        trends.append(f"ТБ 5.5 шайб: зашло в {tb55} из {n}")
    if n >= 5 and tm55 / n >= 0.7:
        trends.append(f"ТМ 5.5 шайб: зашло в {tm55} из {n}")
    if n >= 5 and itb25 / n >= 0.7:
        trends.append(f"ИТБ 2.5 шайб: зашло в {itb25} из {n}")
    if n >= 5 and sh60 / n >= 0.7:
        trends.append(f"ТБ 59.5 бросков в створ: зашло в {sh60} из {n}")
    if n >= 5 and pp_hit / n >= 0.75:
        trends.append(f"Гол в большинстве: в {pp_hit} из {n} игр")

    return {
        "games": n,
        "win_pct": round(wins * 100 / n, 1),
        "metrics": metrics,
        "trends": trends,
    }


@router.get("/api/mc/nhl/compare")
async def api_mc_nhl_compare(home_id: int, away_id: int, last_n: int = 10, venue_split: bool = False, game_id: str = ""):
    try:
        conn = get_conn()
        h_row = conn.execute("SELECT team_name FROM mc_nhl_stats WHERE team_id=? LIMIT 1", (home_id,)).fetchone()
        a_row = conn.execute("SELECT team_name FROM mc_nhl_stats WHERE team_id=? LIMIT 1", (away_id,)).fetchone()
        if not h_row or not a_row:
            conn.close()
            return JSONResponse({"error": "Команда не найдена в базе NHL"}, status_code=404)

        h_stats = _calc_nhl_slice(conn, home_id, last_n, "home" if venue_split else "all")
        a_stats = _calc_nhl_slice(conn, away_id, last_n, "away" if venue_split else "all")

        h2h = conn.execute(
            "SELECT date_str, is_home, team_name, opp_team_name, score, opp_score, shots, opp_shots, pim, officials "
            "FROM mc_nhl_stats "
            "WHERE team_id = ? AND opp_team_id = ? "
            "ORDER BY date_ts DESC LIMIT 10",
            (home_id, away_id),
        ).fetchall()
        h2h_list = [dict(x) for x in h2h]
        h_ru_nm = _to_ru_name(h_row["team_name"], "nhl")
        a_ru_nm = _to_ru_name(a_row["team_name"], "nhl")
        bk_odds = _lookup_bk_odds(conn, h_ru_nm, a_ru_nm, sport_ru="Хоккей")
        conn.close()
        h_stats["trends"] = _enrich_trends_with_odds(h_stats.get("trends", []), bk_odds)
        a_stats["trends"] = _enrich_trends_with_odds(a_stats.get("trends", []), bk_odds, is_away=True)
        ai_summary = _build_nhl_ai_summary(h_ru_nm, a_ru_nm, h_stats, a_stats, h2h_list, bk_odds)

        match_overview = None
        if game_id:
            try:
                c2 = get_conn()
                ms = c2.execute("SELECT * FROM mc_nhl_stats WHERE game_id = ?", (game_id,)).fetchall()
                c2.close()
                if len(ms) >= 2:
                    bm = {r["team_id"]: dict(r) for r in ms}
                    if bm.get(home_id) and bm.get(away_id):
                        match_overview = {"sport": "nhl", "home": bm[home_id], "away": bm[away_id]}
            except Exception:
                pass
        goalies_info = None
        try:
            from nhl_goalies import get_goalies_for_match
            goalies_info = get_goalies_for_match(_to_ru_name(h_row["team_name"], "nhl"), _to_ru_name(a_row["team_name"], "nhl"))
        except Exception:
            pass
        return {
            "home_name": _to_ru_name(h_row["team_name"], "nhl"),
            "away_name": _to_ru_name(a_row["team_name"], "nhl"),
            "home_stats": h_stats, "away_stats": a_stats, "h2h": h2h_list,
            "ai_summary": ai_summary, "bk_odds": bk_odds, "match_overview": match_overview,
            "goalies": goalies_info,
        }
    except Exception as e:
        return JSONResponse({"error": str(e), "trace": traceback.format_exc()}, status_code=500)

@router.get("/api/mc/atp/players")
async def api_mc_atp_players(q: str = "", tour: str = "atp"):
    tbl = "mc_wta_stats" if tour.lower() == "wta" else "mc_atp_stats"
    conn = get_conn()
    if q.strip():
        rows = conn.execute(
            f"SELECT player_id, player_name, MIN(player_rank) as best_rank, COUNT(*) as matches "
            f"FROM {tbl} WHERE player_name LIKE ? GROUP BY player_id, player_name ORDER BY matches DESC LIMIT 40",
            (f"%{q.strip()}%",),
        ).fetchall()
    else:
        rows = conn.execute(
            f"SELECT player_id, player_name, MIN(player_rank) as best_rank, COUNT(*) as matches "
            f"FROM {tbl} GROUP BY player_id, player_name HAVING matches >= 15 ORDER BY best_rank ASC, matches DESC LIMIT 120"
        ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def _calc_atp_slice(conn, player_id: int, last_n: int = 20, surface: str = "ALL", tbl: str = "mc_atp_stats"):
    q = f"SELECT * FROM {tbl} WHERE player_id = ?"
    params = [player_id]
    if surface != "ALL":
        q += " AND surface = ?"
        params.append(surface)
    q += " ORDER BY tourney_date DESC LIMIT ?"
    params.append(last_n)
    rows = conn.execute(q, params).fetchall()
    if not rows:
        return {"games": 0, "win_pct": 0, "metrics": {}, "trends": []}

    n = len(rows)
    wins = sum(r["won"] for r in rows)

    def _safe_div(num, den):
        return (num / den * 100.0) if den > 0 else 0.0

    aces = [r["aces"] for r in rows]
    dfs = [r["df"] for r in rows]
    first_in_pct = [_safe_div(r["first_in"], r["svpt"]) for r in rows]
    first_won_pct = [_safe_div(r["first_won"], r["first_in"]) for r in rows]
    second_won_pct = [_safe_div(r["second_won"], max(0, r["svpt"] - r["first_in"])) for r in rows]
    bp_saved_pct = [_safe_div(r["bp_saved"], r["bp_faced"]) for r in rows if r["bp_faced"] > 0]
    mins = [r["minutes"] for r in rows if r["minutes"] > 0]

    metrics = {
        "aces": {"label": "Эйсы за матч", "val": round(sum(aces) / n, 2)},
        "df": {"label": "Двойные ошибки", "val": round(sum(dfs) / n, 2)},
        "first_in": {"label": "Попадание 1-й подачи (%)", "val": round(sum(first_in_pct) / n, 1)},
        "first_won": {"label": "Выигрыш на 1-й подаче (%)", "val": round(sum(first_won_pct) / n, 1)},
        "second_won": {"label": "Выигрыш на 2-й подаче (%)", "val": round(sum(second_won_pct) / n, 1)},
        "bp_saved": {"label": "Отыгранные брейк-пойнты (%)", "val": round(sum(bp_saved_pct) / len(bp_saved_pct), 1) if bp_saved_pct else "-"},
        "minutes": {"label": "Средняя длительность (мин)", "val": round(sum(mins) / len(mins), 0) if mins else "-"},
    }

    trends = []
    if n >= 5 and (wins / n) >= 0.75:
        trends.append(f"Победы: {wins} из {n} матчей ({round(wins*100/n)}%)")
    ace8 = sum(1 for a in aces if a >= 8)
    if n >= 5 and (ace8 / n) >= 0.7:
        trends.append(f"8+ эйсов за матч: в {ace8} из {n} игр")

    return {
        "games": n,
        "win_pct": round(wins * 100 / n, 1),
        "metrics": metrics,
        "trends": trends,
    }


@router.get("/api/mc/atp/compare")
async def api_mc_atp_compare(p1_id: int, p2_id: int, last_n: int = 20, surface: str = "ALL", tour: str = "atp"):
    tbl = "mc_wta_stats" if tour.lower() == "wta" else "mc_atp_stats"
    conn = get_conn()
    r1 = conn.execute(f"SELECT player_name, MIN(player_rank) as rk FROM {tbl} WHERE player_id=? GROUP BY player_name", (p1_id,)).fetchone()
    r2 = conn.execute(f"SELECT player_name, MIN(player_rank) as rk FROM {tbl} WHERE player_id=? GROUP BY player_name", (p2_id,)).fetchone()
    if not r1 or not r2:
        conn.close()
        return JSONResponse({"error": "Игрок не найден"}, status_code=404)

    s1 = _calc_atp_slice(conn, p1_id, last_n, surface, tbl)
    s2 = _calc_atp_slice(conn, p2_id, last_n, surface, tbl)

    h2h = conn.execute(
        f"SELECT tourney_date, tourney_name, surface, round, player_name, opp_name, won, score, aces, df "
        f"FROM {tbl} WHERE player_id = ? AND opp_id = ? ORDER BY tourney_date DESC LIMIT 10",
        (p1_id, p2_id),
    ).fetchall()
    h2h_list = [dict(x) for x in h2h]
    bk_odds = _lookup_bk_odds(conn, r1["player_name"], r2["player_name"])
    conn.close()
    p1_obj = {"id": p1_id, "name": r1["player_name"], "rank": r1["rk"], "stats": s1}
    p2_obj = {"id": p2_id, "name": r2["player_name"], "rank": r2["rk"], "stats": s2}
    ai_summary = _build_atp_ai_summary(p1_obj, p2_obj, h2h_list, surface, bk_odds)

    return {
        "p1": p1_obj,
        "p2": p2_obj,
        "h2h": h2h_list,
        "ai_summary": ai_summary,
    }


NHL_RU_MAP = {
    "анахайм": "ducks", "юта": "utah", "бостон": "bruins", "баффало": "sabres",
    "калгари": "flames", "каролина": "hurricanes", "чикаго": "blackhawks",
    "колорадо": "avalanche", "коламбус": "bluejackets", "даллас": "stars",
    "детройт": "redwings", "эдмонтон": "oilers", "флорида": "panthers",
    "лосанджелес": "kings", "миннесота": "wild", "монреаль": "canadiens",
    "нэшвилл": "predators", "ньюджерси": "devils", "айлендерс": "islanders",
    "рейнджерс": "rangers", "оттава": "senators", "филадельфия": "flyers",
    "питтсбург": "penguins", "санхосе": "sharks", "сиэтл": "kraken",
    "сентлуис": "blues", "тампа": "lightning", "торонто": "mapleleafs",
    "ванкувер": "canucks", "вегас": "goldenknights", "вашингтон": "capitals",
    "виннипег": "jets",
}

def _find_nhl_team_id(conn, raw_name: str, aliases_map: dict):
    nk = _norm_key(raw_name)
    if not nk:
        return None
    candidates = [nk] + aliases_map.get(nk, [])
    for ru_k, en_v in NHL_RU_MAP.items():
        if ru_k in nk or nk in ru_k:
            candidates.append(en_v)
    teams = conn.execute("SELECT DISTINCT team_id, team_name FROM mc_nhl_stats").fetchall()
    for t in teams:
        tn = _norm_key(t["team_name"])
        for c in candidates:
            if c == tn or (len(c) >= 4 and (c in tn or tn in c)):
                return t["team_id"]
    return None


def _find_atp_player_id(conn, raw_name: str, tbl: str = "mc_atp_stats"):
    clean = re.sub(r"^[^a-zA-Z]+", "", (raw_name or "")).strip()
    if not clean:
        return None
    parts = clean.split()
    last_name = parts[-1] if parts else clean
    rows = conn.execute(
        f"SELECT player_id, player_name, COUNT(*) as cnt FROM {tbl} WHERE player_name LIKE ? GROUP BY player_id, player_name ORDER BY cnt DESC",
        (f"%{last_name}%",),
    ).fetchall()
    if not rows:
        return None
    if len(rows) == 1:
        return rows[0]["player_id"]
    nk = _norm_key(clean)
    for r in rows:
        if _norm_key(r["player_name"]) == nk:
            return r["player_id"]
    if len(parts) >= 2:
        first_init = parts[0][0].lower()
        for r in rows:
            rp = r["player_name"].split()
            if rp and rp[0][0].lower() == first_init:
                return r["player_id"]
    return rows[0]["player_id"]


def _scan_state_db_schedule(conn, target_sport: str):
    tables = [
        r[0]
        for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        if not r[0].startswith("mc_") and not r[0].startswith("sqlite_")
    ]
    found = []
    seen_pairs = set()

    for tbl in tables:
        cols = [r[1] for r in conn.execute(f"PRAGMA table_info({tbl})").fetchall()]
        col_low = {c.lower(): c for c in cols}

        h_col = next((col_low[k] for k in ("home_team", "home_name", "team1", "player1", "home") if k in col_low), None)
        a_col = next((col_low[k] for k in ("away_team", "away_name", "team2", "player2", "away") if k in col_low), None)
        if not h_col or not a_col:
            continue

        s_col = next((col_low[k] for k in ("sport", "sport_name", "category") if k in col_low), None)
        l_col = next((col_low[k] for k in ("league", "league_name", "tournament") if k in col_low), None)
        t_col = next((col_low[k] for k in ("kickoff_msk", "start_time", "match_time", "date", "match_date", "created_at") if k in col_low), None)

        sel_cols = [h_col, a_col]
        if s_col:
            sel_cols.append(s_col)
        if l_col:
            sel_cols.append(l_col)
        if t_col:
            sel_cols.append(t_col)

        try:
            rows = conn.execute(f"SELECT {', '.join(sel_cols)} FROM {tbl} ORDER BY rowid DESC LIMIT 120").fetchall()
        except Exception:
            continue

        for r in rows:
            h_val = str(r[h_col] or "").strip()
            a_val = str(r[a_col] or "").strip()
            if not h_val or not a_val:
                continue

            sp_txt = (str(r[s_col] or "") if s_col else "").upper()
            lg_txt = (str(r[l_col] or "") if l_col else "").upper()
            combined = f"{sp_txt} {lg_txt}"

            is_nhl = "NHL" in combined or "НХЛ" in combined or "HOCKEY" in combined or "ХОККЕЙ" in combined
            is_atp = "TENNIS" in combined or "ТЕННИС" in combined or "ATP" in combined or "WTA" in combined or "CHALLENGER" in combined

            if target_sport == "NHL" and not is_nhl:
                continue
            if target_sport == "ATP" and not is_atp:
                continue

            pair_key = (_norm_key(h_val), _norm_key(a_val))
            if pair_key in seen_pairs:
                continue
            seen_pairs.add(pair_key)

            found.append({
                "home_raw": h_val,
                "away_raw": a_val,
                "league": (str(r[l_col] or target_sport) if l_col else target_sport),
                "time_str": (str(r[t_col] or "") if t_col else ""),
            })
        if found:
            break
    return found[:30]


@router.get("/api/mc/nhl/schedule")
async def api_mc_nhl_schedule(period: str = "today"):
    conn = get_conn()
    if period == "archive":
        try:
            rows_a = conn.execute("""
                SELECT game_id, date_str, team_id, team_name, opp_team_id, opp_team_name, score, opp_score
                FROM mc_nhl_stats
                WHERE is_home = 1
                ORDER BY date_ts DESC LIMIT 50
            """).fetchall()
        except Exception:
            rows_a = []
        conn.close()
        arch_out = []
        for r in rows_a:
            d_str = str(r["date_str"] or "")[:10]
            arch_out.append({
                "game_id": r["game_id"],
                "home_raw": r["team_name"],
                "away_raw": r["opp_team_name"],
                "league": "НХЛ",
                "time_str": d_str,
                "home_score": r["score"],
                "away_score": r["opp_score"],
                "home_id": r["team_id"],
                "away_id": r["opp_team_id"],
                "is_finished": True
            })
        return arch_out

    aliases = _load_aliases_map()
    raw_games = _scan_state_db_schedule(conn, "NHL")
    out = []
    for g in raw_games:
        hid = _find_nhl_team_id(conn, g["home_raw"], aliases)
        aid = _find_nhl_team_id(conn, g["away_raw"], aliases)
        out.append({
            "home_raw": g["home_raw"],
            "away_raw": g["away_raw"],
            "league": g["league"],
            "time_str": g["time_str"],
            "home_id": hid,
            "away_id": aid,
        })
    conn.close()
    return out


@router.get("/api/mc/atp/schedule")
async def api_mc_atp_schedule(tour: str = "atp"):
    tbl = "mc_wta_stats" if tour.lower() == "wta" else "mc_atp_stats"
    conn = get_conn()
    raw_games = _scan_state_db_schedule(conn, "ATP")
    out = []
    for g in raw_games:
        lg_l = (g.get("league") or "").lower()
        if tour.lower() == "wta" and "atp" in lg_l:
            continue
        if tour.lower() == "atp" and "wta" in lg_l:
            continue
        p1_id = _find_atp_player_id(conn, g["home_raw"], tbl)
        p2_id = _find_atp_player_id(conn, g["away_raw"], tbl)
        out.append({
            "p1_raw": g["home_raw"],
            "p2_raw": g["away_raw"],
            "league": g["league"],
            "time_str": g["time_str"],
            "p1_id": p1_id,
            "p2_id": p2_id,
        })
    conn.close()
    return out


# ==========================================
# ХОККЕЙ (КХЛ)
# ==========================================

@router.get("/api/mc/khl/teams")
async def api_mc_khl_teams():
    conn = get_conn()
    try:
        rows = conn.execute(
            "SELECT DISTINCT team_id, team_name FROM mc_khl_stats WHERE team_name != '' AND date_str >= '2026-09-01' ORDER BY team_name"
        ).fetchall()
    except Exception:
        rows = []
    conn.close()
    return [dict(r) for r in rows]


def _find_khl_team_id(conn, raw_name: str):
    clean = re.sub(r"^[^a-zA-Zа-яА-Я0-9]+", "", (raw_name or "")).strip()
    if not clean:
        return None
    nk = _norm_key(clean)
    try:
        teams = conn.execute("SELECT DISTINCT team_id, team_name FROM mc_khl_stats").fetchall()
    except Exception:
        return None
    for t in teams:
        if nk == _norm_key(t["team_name"]):
            return t["team_id"]
    for t in teams:
        tn = _norm_key(t["team_name"])
        if len(nk) >= 4 and len(tn) >= 4 and (nk in tn or tn in nk):
            return t["team_id"]
    return None


@router.get("/api/mc/khl/schedule")
async def api_mc_khl_schedule(period: str = "today"):
    conn = get_conn()
    if period == "archive":
        try:
            rows = conn.execute(
                "SELECT game_id, date_str, team_id, team_name, opp_team_id, opp_team_name, score, opp_score "
                "FROM mc_khl_stats WHERE is_home = 1 ORDER BY date_ts DESC, rowid DESC LIMIT 50"
            ).fetchall()
        except Exception:
            rows = []
        conn.close()
        return [
            {
                "game_id": r["game_id"],
                "home_id": r["team_id"],
                "away_id": r["opp_team_id"],
                "home_raw": r["team_name"],
                "away_raw": r["opp_team_name"],
                "league": "КХЛ",
                "time_str": r["date_str"],
                "home_score": r["score"],
                "away_score": r["opp_score"],
                "is_finished": True,
            }
            for r in rows
        ]

    from datetime import timezone, timedelta
    msk = timezone(timedelta(hours=3))
    now_msk = datetime.now(msk)
    sport_day = (now_msk - timedelta(hours=6)).strftime("%Y-%m-%d")

    finished_pairs = set()
    try:
        for r in conn.execute(
            "SELECT team_name, opp_team_name FROM mc_khl_stats WHERE date_str >= ?",
            ((now_msk - timedelta(days=1)).strftime("%Y-%m-%d"),),
        ).fetchall():
            finished_pairs.add((_norm_key(r["team_name"]), _norm_key(r["opp_team_name"])))
            finished_pairs.add((_norm_key(r["opp_team_name"]), _norm_key(r["team_name"])))
    except Exception:
        pass

    out = []
    seen = set()
    for tbl in ("web_cards", "predictions_log", "strategy_signals"):
        try:
            cols = [r[1] for r in conn.execute(f"PRAGMA table_info({tbl})").fetchall()]
            if not cols:
                continue
            rows = conn.execute(f"SELECT * FROM {tbl} ORDER BY rowid DESC LIMIT 150").fetchall()
            for r in rows:
                rd = dict(r)
                lg = str(rd.get("league") or rd.get("sport") or "").upper()
                if "КХЛ" not in lg and "KHL" not in lg:
                    continue

                # Проверяем принадлежность к текущему игровому дню
                dt_raw = str(rd.get("scan_date") or rd.get("match_date") or rd.get("created_at") or rd.get("event_id") or "")
                if dt_raw and len(dt_raw) >= 10 and dt_raw[:4].isdigit():
                    if dt_raw[:10] != sport_day:
                        continue

                # Исключаем уже рассчитанные матчи из predictions_log / strategy_signals
                st_val = str(rd.get("status") or "").upper()
                if st_val in ("WIN", "LOSS", "PUSH", "FINISHED"):
                    h_tmp = rd.get("home_name") or rd.get("home_team") or ""
                    a_tmp = rd.get("away_name") or rd.get("away_team") or ""
                    if (not h_tmp or not a_tmp) and rd.get("match_title") and "—" in str(rd["match_title"]):
                        p = [x.strip() for x in str(rd["match_title"]).split("—", 1)]
                        h_tmp, a_tmp = p[0], p[1]
                    if h_tmp and a_tmp:
                        finished_pairs.add((_norm_key(h_tmp), _norm_key(a_tmp)))
                    continue

                h_nm = rd.get("home_name") or rd.get("home_team") or ""
                a_nm = rd.get("away_name") or rd.get("away_team") or ""
                if (not h_nm or not a_nm) and (rd.get("match_name") or rd.get("match_title")):
                    raw_t = str(rd.get("match_name") or rd.get("match_title"))
                    if "—" in raw_t:
                        parts = [p.strip() for p in raw_t.split("—", 1)]
                        h_nm, a_nm = parts[0], parts[1]
                if not h_nm or not a_nm:
                    continue

                pk = (_norm_key(h_nm), _norm_key(a_nm))
                if pk in seen or pk in finished_pairs:
                    continue
                seen.add(pk)
                out.append({
                    "home_id": _find_khl_team_id(conn, h_nm),
                    "away_id": _find_khl_team_id(conn, a_nm),
                    "home_raw": re.sub(r"^[^a-zA-Zа-яА-Я0-9]+", "", h_nm).strip(),
                    "away_raw": re.sub(r"^[^a-zA-Zа-яА-Я0-9]+", "", a_nm).strip(),
                    "league": "КХЛ",
                    "time_str": str(rd.get("kickoff_msk") or rd.get("match_time_msk") or "Линия дня"),
                    "is_finished": False,
                })
        except Exception:
            continue
    conn.close()
    return out


def _calc_khl_slice(conn, team_id: int, last_n: int = 10, venue: str = "all"):
    q = "SELECT * FROM mc_khl_stats WHERE team_id = ?"
    params = [team_id]
    if venue == "home":
        q += " AND is_home = 1"
    elif venue == "away":
        q += " AND is_home = 0"
    q += " ORDER BY date_ts DESC, rowid DESC LIMIT ?"
    params.append(last_n)
    rows = conn.execute(q, params).fetchall()
    if not rows:
        return {"games": 0, "win_pct": 0, "metrics": {}, "trends": []}

    n = len(rows)
    wins = sum(r["won"] for r in rows)
    gf = [r["score"] or 0 for r in rows]
    ga = [r["opp_score"] or 0 for r in rows]
    tot = [a + b for a, b in zip(gf, ga)]

    tb45 = sum(1 for t in tot if t > 4.5)
    tb55 = sum(1 for t in tot if t > 5.5)
    tm55 = sum(1 for t in tot if t < 5.5)
    itb25 = sum(1 for x in gf if x > 2.5)

    metrics = {
        "score": {
            "label": "Шайбы (с учётом ОТ/Б)",
            "avg_for": round(sum(gf) / n, 2),
            "avg_against": round(sum(ga) / n, 2),
            "avg_total": round(sum(tot) / n, 2),
        },
        "tb45_pct": {
            "label": "Проход ТБ 4.5 (%)",
            "avg_for": round(tb45 * 100 / n, 1),
            "avg_against": "-",
            "avg_total": round(tb45 * 100 / n, 1),
        },
        "tb55_pct": {
            "label": "Проход ТБ 5.5 (%)",
            "avg_for": round(tb55 * 100 / n, 1),
            "avg_against": "-",
            "avg_total": round(tb55 * 100 / n, 1),
        },
        "itb25_pct": {
            "label": "ИТБ 2.5 шайб (%)",
            "avg_for": round(itb25 * 100 / n, 1),
            "avg_against": "-",
            "avg_total": "-",
        },
    }
    cols1 = {k for k in rows[0].keys()}
    if "shots" in cols1:
        s_rows = [r for r in rows if (r["shots"] or 0) > 0]
        if s_rows:
            sn = len(s_rows)
            def _add_m(key, lbl, c_for, c_ag, tot=True):
                vf = [r[c_for] or 0 for r in s_rows]
                va = [r[c_ag] or 0 for r in s_rows]
                metrics[key] = {
                    "label": lbl,
                    "avg_for": round(sum(vf) / sn, 2),
                    "avg_against": round(sum(va) / sn, 2),
                    "avg_total": round(sum(a + b for a, b in zip(vf, va)) / sn, 2) if tot else "-",
                }
            _add_m("shots", "Броски в створ", "shots", "opp_shots")
            _add_m("shots_total", "Броски всего", "shots_total", "opp_shots_total")
            _add_m("pim", "Штрафные минуты (PIM)", "pim", "opp_pim")
            _add_m("hits", "Силовые приёмы (Hits)", "hits", "opp_hits")
            fo_pcts = []
            for r in s_rows:
                w, l = (r["faceoffs_won"] or 0), (r["faceoffs_lost"] or 0)
                if (w + l) > 0:
                    fo_pcts.append(w * 100.0 / (w + l))
            if fo_pcts:
                avg_fo = round(sum(fo_pcts) / len(fo_pcts), 2)
                metrics["faceoff_pct"] = {
                    "label": "Вбрасывания (%)",
                    "avg_for": f"{avg_fo}%",
                    "avg_against": round(100.0 - avg_fo, 2),
                    "avg_total": "-",
                }
            _add_m("attack_mins", "Время в атаке (мин)", "attack_mins", "opp_attack_mins")

    tm45 = sum(1 for r in rows if (r["score"] + r["opp_score"]) < 4.5)
    itb15 = sum(1 for r in rows if (r["score"] or 0) >= 2)
    trends = []
    if n >= 4 and (wins / n) >= 0.7:
        trends.append(f"Победы: {wins} из {n} игр ({round(wins*100/n)}%)")
    if n >= 4 and (tb55 / n) >= 0.65:
        trends.append(f"ТБ 5.5 шайб: зашло в {tb55} из {n}")
    elif n >= 4 and (tb45 / n) >= 0.7:
        trends.append(f"ТБ 4.5 шайб: зашло в {tb45} из {n}")
    if n >= 4 and (tm45 / n) >= 0.65:
        trends.append(f"ТМ 4.5 шайб: зашло в {tm45} из {n}")
    if n >= 4 and (tm55 / n) >= 0.7:
        trends.append(f"ТМ 5.5 шайб: зашло в {tm55} из {n}")
    if n >= 4 and (itb25 / n) >= 0.65:
        trends.append(f"ИТБ 2.5 шайб: зашло в {itb25} из {n}")
    elif n >= 4 and (itb15 / n) >= 0.75:
        trends.append(f"ИТБ 1.5 шайб: зашло в {itb15} из {n}")
    if "shots" in {k for k in rows[0].keys()}:
        sr = [r for r in rows if (r["shots"] or 0) > 0]
        if len(sr) >= 5:
            sh58 = sum(1 for r in sr if ((r["shots"] or 0) + (r["opp_shots"] or 0)) > 58.5)
            if sh58 / len(sr) >= 0.7:
                trends.append(f"ТБ 58.5 бросков в створ: зашло в {sh58} из {len(sr)}")
            ish28 = sum(1 for r in sr if (r["shots"] or 0) > 28.5)
            if ish28 / len(sr) >= 0.7:
                trends.append(f"ИТБ 28.5 бросков в створ: зашло в {ish28} из {len(sr)}")
            pim12 = sum(1 for r in sr if ((r["pim"] or 0) + (r["opp_pim"] or 0)) > 12.5)
            if pim12 / len(sr) >= 0.7:
                trends.append(f"ТБ 12.5 штрафных минут: зашло в {pim12} из {len(sr)}")

    return {
        "games": n,
        "win_pct": round(wins * 100 / n, 1),
        "metrics": metrics,
        "trends": trends,
    }


def _get_khl_goalies_safe(h_name: str, a_name: str):
    try:
        from khl_goalies import get_khl_goalies_for_match
        return get_khl_goalies_for_match(h_name, a_name)
    except Exception:
        return None

@router.get("/api/mc/khl/compare")
async def api_mc_khl_compare(home_id: int, away_id: int, last_n: int = 10, venue_split: bool = False, game_id: str = ""):
    conn = get_conn()
    h_row = conn.execute("SELECT team_name FROM mc_khl_stats WHERE team_id=? LIMIT 1", (home_id,)).fetchone()
    a_row = conn.execute("SELECT team_name FROM mc_khl_stats WHERE team_id=? LIMIT 1", (away_id,)).fetchone()
    if not h_row or not a_row:
        conn.close()
        return JSONResponse({"error": "Клуб КХЛ не найден"}, status_code=404)

    h_name = h_row["team_name"]
    a_name = a_row["team_name"]
    h_stats = _calc_khl_slice(conn, home_id, last_n, "home" if venue_split else "all")
    a_stats = _calc_khl_slice(conn, away_id, last_n, "away" if venue_split else "all")

    h2h = conn.execute(
        "SELECT date_str, is_home, team_name, opp_team_name, score, opp_score "
        "FROM mc_khl_stats WHERE team_id = ? AND opp_team_id = ? "
        "ORDER BY date_ts DESC LIMIT 10",
        (home_id, away_id),
    ).fetchall()

    odds_map = _lookup_bk_odds(conn, h_name, a_name, sport_ru="Хоккей")
    h_stats["trends"] = _enrich_trends_with_odds(h_stats.get("trends", []), odds_map)
    a_stats["trends"] = _enrich_trends_with_odds(a_stats.get("trends", []), odds_map, is_away=True)
    _log_strong_mc_trends("Хоккей", "КХЛ", h_name, a_name, h_stats["trends"], a_stats["trends"])
    conn.close()

    insights = []
    hm = h_stats.get("metrics", {})
    am = a_stats.get("metrics", {})
    if hm.get("score") and am.get("score"):
        avg_t = round((hm["score"]["avg_total"] + am["score"]["avg_total"]) / 2, 2)
        if avg_t >= 5.5:
            tb_lbl = odds_map.get("tb_label") or "ТБ 5.5"
            insights.append(f"🔥 <b>Результативность ({tb_lbl}):</b> верховой профиль — средний тотал {h_name} <b>{hm['score']['avg_total']}</b>, у {a_name} <b>{am['score']['avg_total']}</b>." + _fmt_odd_tag(odds_map, ["tb"], tb_lbl))
        elif avg_t <= 4.7:
            tm_lbl = odds_map.get("tm_label") or "ТМ 5.5"
            insights.append(f"🛡️ <b>Низовая игра ({tm_lbl}):</b> закрытый хоккей — средний тотал {h_name} <b>{hm['score']['avg_total']}</b>, у {a_name} <b>{am['score']['avg_total']}</b>." + _fmt_odd_tag(odds_map, ["tm"], tm_lbl))

    if hm.get("shots") and am.get("shots"):
        hs1, as1 = hm["shots"]["avg_for"], am["shots"]["avg_for"]
        if abs(hs1 - as1) >= 4.0:
            dom_t = h_name if hs1 > as1 else a_name
            ah = hm.get("attack_mins", {}).get("avg_for", "-")
            aa = am.get("attack_mins", {}).get("avg_for", "-")
            s_tag = _fmt_odd_tag(odds_map, ["shots_p1" if hs1 > as1 else "shots_p2"], "П1 броски" if hs1 > as1 else "П2 броски")
            insights.append(f"🎯 <b>Бросковый перевес:</b> <b>{dom_t}</b> чаще угрожает воротам ({max(hs1, as1)} против {min(hs1, as1)} бросков в створ; время в атаке {ah} / {aa} мин)." + s_tag)

    w1, w2 = h_stats.get("win_pct", 0), a_stats.get("win_pct", 0)
    if abs(w1 - w2) >= 20:
        fav = h_name if w1 > w2 else a_name
        insights.append(f"🏒 <b>Текущая форма:</b> заметный перевес у <b>{fav}</b> ({max(w1, w2)}% побед против {min(w1, w2)}% на выбранном отрезке)." + _fmt_odd_tag(odds_map, ["p1" if w1 > w2 else "p2"], "П1" if w1 > w2 else "П2"))

    if not insights:
        insights.append(f"⚖️ <b>Баланс показателей:</b> команды идут ровно на выбранном отрезке из {last_n} игр.")

    match_overview = None
    if game_id:
        try:
            c2 = get_conn()
            ms = c2.execute("SELECT * FROM mc_khl_stats WHERE game_id = ?", (game_id,)).fetchall()
            c2.close()
            if len(ms) >= 2:
                bm = {r["team_id"]: dict(r) for r in ms}
                if bm.get(home_id) and bm.get(away_id):
                    match_overview = {"sport": "khl", "home": bm[home_id], "away": bm[away_id], "h_slice": h_stats, "a_slice": a_stats}
        except Exception:
            pass
    return {
        "home_name": h_name, "away_name": a_name, "home_stats": h_stats, "away_stats": a_stats,
        "h2h": [dict(x) for x in h2h], "ai_summary": insights, "bk_odds": odds_map, "match_overview": match_overview, "goalies": _get_khl_goalies_safe(h_name, a_name),
    }


@router.get("/api/mc/team-profile")
def api_mc_team_profile(sport: str = "fb", team_id: int = 0, name: str = ""):
    from team_profile import get_team_profile
    return get_team_profile(sport, team_id, name)


@router.get("/api/mc/insights/stats")
def api_mc_insights_stats():
    conn = get_conn()
    try:
        rows = conn.execute("SELECT COALESCE(signal_type, 'STRATEGY') as cat, status, market_odd FROM strategy_signals").fetchall()
        mc = [r for r in rows if r["cat"] == "MC_INSIGHT"]
        st = [r for r in rows if r["cat"] != "MC_INSIGHT"]
        mw = sum(1 for r in mc if r["status"] == "WIN")
        mt = sum(1 for r in mc if r["status"] in ("WIN", "LOSS"))
        mp = sum(1 for r in mc if r["status"] == "PENDING")
        sw = sum(1 for r in st if r["status"] == "WIN")
        st_tot = sum(1 for r in st if r["status"] in ("WIN", "LOSS"))
        cb_rows = conn.execute("SELECT status FROM predictions_log WHERE status IN ('WIN', 'LOSS')").fetchall()
        cw = sum(1 for r in cb_rows if r["status"] == "WIN")
        ct = len(cb_rows)
        return {
            "wins": mw, "total": mt, "pending": mp,
            "win_rate": round(mw * 100.0 / mt, 1) if mt > 0 else None,
            "strat": {"w": sw, "t": st_tot, "wr": round(sw * 100.0 / st_tot, 1) if st_tot > 0 else None},
            "cb": {"w": cw, "t": ct, "wr": round(cw * 100.0 / ct, 1) if ct > 0 else None},
        }
    except Exception:
        return {"wins": 0, "total": 0, "pending": 0, "win_rate": None}
    finally:
        conn.close()


@router.get("/api/mc/insights/history")
def api_mc_insights_history(limit: int = 100):
    conn = get_conn()
    out = []
    summary = {}
    def _calc_sum(rows_list):
        w = sum(1 for r in rows_list if (r["status"] or "").upper() == "WIN")
        l = sum(1 for r in rows_list if (r["status"] or "").upper() == "LOSS")
        p = sum(1 for r in rows_list if (r["status"] or "").upper() == "PENDING")
        t = w + l
        odds = [float(r["market_odd"]) for r in rows_list if r["market_odd"] and (r["status"] or "").upper() in ("WIN", "LOSS")]
        return {"w": w, "l": l, "p": p, "t": t, "wr": round(w * 100.0 / t, 1) if t > 0 else None, "odd": round(sum(odds)/len(odds), 2) if odds else None}

    try:
        all_ss = conn.execute("SELECT COALESCE(signal_type, 'STRATEGY') as cat, status, market_odd FROM strategy_signals").fetchall()
        for c_name in ("MC_INSIGHT", "STRATEGY", "VALUE"):
            summary[c_name] = _calc_sum([r for r in all_ss if r["cat"] == c_name])

        rows1 = conn.execute("""
            SELECT scan_date, sport, league, home_team, away_team, strategy_name, market_odd, status, final_score,
                   COALESCE(signal_type, 'STRATEGY') as cat, COALESCE(created_at, scan_date) as ts
            FROM strategy_signals
            ORDER BY id DESC
            LIMIT ?
        """, (limit,)).fetchall()
        for r in rows1:
            d = dict(r)
            d["match_title"] = f"{d['home_team']} — {d['away_team']}"
            out.append(d)
    except Exception:
        pass
    try:
        all_cb = conn.execute("SELECT status, NULL as market_odd FROM predictions_log").fetchall()
        summary["CATBOOST"] = _calc_sum(all_cb)

        rows2 = conn.execute("""
            SELECT substr(COALESCE(created_at, ''), 1, 10) as scan_date, sport, league,
                   match_name as match_title, market || ' (' || ROUND(prob) || '%)' as strategy_name,
                   NULL as market_odd, status, final_score, 'CATBOOST' as cat, COALESCE(created_at, '') as ts
            FROM predictions_log
            ORDER BY id DESC
            LIMIT ?
        """, (limit,)).fetchall()
        for r in rows2:
            out.append(dict(r))
    except Exception:
        pass
    finally:
        conn.close()
    out.sort(key=lambda x: str(x.get("ts") or x.get("scan_date") or ""), reverse=True)
    return {"summary": summary, "rows": out[:limit]}
