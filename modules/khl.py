import asyncio
import os
import re
import json
import aiohttp
import pandas as pd
from datetime import datetime
import pytz
from catboost import CatBoostClassifier
import time
from db import log_prediction, is_sent, mark_sent
from train_khl import KHL_CLUBS, fetch_club_games
import requests

MODELS_DIR = "/opt/sports_monitor/models"
_khl_win_model = None
_khl_o55_model = None

def _load_khl_models():
    global _khl_win_model, _khl_o55_model
    p_win = os.path.join(MODELS_DIR, "khl_home_win.cbm")
    p_o55 = os.path.join(MODELS_DIR, "khl_over55.cbm")
    if os.path.exists(p_win) and _khl_win_model is None:
        m = CatBoostClassifier()
        m.load_model(p_win)
        _khl_win_model = m
    if os.path.exists(p_o55) and _khl_o55_model is None:
        m = CatBoostClassifier()
        m.load_model(p_o55)
        _khl_o55_model = m

def _calendar_url() -> str:
    host = "www.sports" + ".ru"
    return f"https://{host}/khl/calendar/"

async def get_khl_morning_summary(session: aiohttp.ClientSession) -> str:
    _load_khl_models()
    msk = pytz.timezone("Europe/Moscow")
    now = datetime.now(msk)
    today_iso = now.strftime("%Y-%m-%d")
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}
    try:
        async with session.get(_calendar_url(), headers=headers, timeout=15) as resp:
            if resp.status != 200:
                return f"🏒 <b>КХЛ:</b> календарь недоступен (HTTP {resp.status}).\n"
            html_page = await resp.text()
    except Exception as e:
        return f"🏒 <b>КХЛ:</b> ошибка получения календаря ({e})\n"

    scripts = re.findall(r"<script[^>]*ld\+json[^>]*>(.*?)</script>", html_page, re.S)
    today_events = []
    for raw in scripts:
        try:
            data = json.loads(raw.strip())
        except Exception:
            continue
        items = data.get("itemListElement", []) if isinstance(data, dict) else []
        for el in items:
            if isinstance(el, dict) and isinstance(el.get("item"), dict) and el["item"].get("@type") == "SportsEvent":
                ev = el["item"]
                if str(ev.get("startDate", "")).startswith(today_iso):
                    today_events.append(ev)

    if not today_events:
        return "🏒 <b>КХЛ:</b> сегодня матчей нет.\n"

    req_sess = requests.Session()
    club_cache = {}
    lines = [f"🏒 <b>КХЛ ({len(today_events)}):</b>"]

    for ev in today_events:
        start = str(ev.get("startDate", ""))
        tm = start[11:16] if len(start) >= 16 else "время уточняется"
        name = str(ev.get("name", "")).replace("Матч ", "").strip()
        if " - " not in name:
            lines.append(f"• 🏒 {name} (<code>{tm} МСК</code>)")
            continue

        h_tm, a_tm = [x.strip() for x in name.split(" - ", 1)]
        for team in (h_tm, a_tm):
            if team not in club_cache:
                slug = KHL_CLUBS.get(team, "")
                gs = await asyncio.to_thread(fetch_club_games, req_sess, team, slug) if slug else []
                gs.sort(key=lambda x: x["date"])
                tail = gs[-6:]
                if tail:
                    gf_list, ga_list, wins = [], [], 0
                    for g in tail:
                        is_h = (g["home"] == team)
                        gf = g["h_score"] if is_h else g["a_score"]
                        ga = g["a_score"] if is_h else g["h_score"]
                        gf_list.append(gf)
                        ga_list.append(ga)
                        if gf > ga:
                            wins += 1
                    club_cache[team] = {
                        "gf": sum(gf_list) / len(gf_list),
                        "ga": sum(ga_list) / len(ga_list),
                        "wins": wins,
                        "n": len(tail),
                        "last_date": tail[-1]["date"]
                    }
                else:
                    club_cache[team] = {"gf": 2.6, "ga": 2.5, "wins": 3, "n": 6, "last_date": ""}

        hs, aws = club_cache[h_tm], club_cache[a_tm]
        xg_tot = (hs["gf"] + aws["ga"]) / 2 + (aws["gf"] + hs["ga"]) / 2

        if _khl_win_model and _khl_o55_model:
            row = pd.DataFrame([{"home": h_tm, "away": a_tm, "h_gf": hs["gf"], "h_ga": hs["ga"], "a_gf": aws["gf"], "a_ga": aws["ga"]}])
            p1 = _khl_win_model.predict_proba(row)[0][1] * 100
            p_o55 = _khl_o55_model.predict_proba(row)[0][1] * 100
        else:
            p1 = max(25.0, min(75.0, 54.0 + ((hs["gf"] - hs["ga"]) - (aws["gf"] - aws["ga"])) * 10.0))
            p_o55 = max(25.0, min(75.0, 48.0 + (xg_tot - 5.1) * 16.0))

        notes = [f"форма {h_tm} {hs['wins']}/{hs['n']}, {a_tm} {aws['wins']}/{aws['n']}"]
        for label, st_obj, delta in [(h_tm, hs, -6.0), (a_tm, aws, 6.0)]:
            if st_obj["last_date"]:
                try:
                    d_prev = datetime.strptime(st_obj["last_date"], "%Y-%m-%d").date()
                    if (now.date() - d_prev).days <= 1:
                        p1 = max(20.0, min(80.0, p1 + delta))
                        notes.append(f"⚠️ b2b {label}")
                except ValueError:
                    pass

        p2 = 100.0 - p1
        candidates = [
            ("П1", p1, "преимущество льда и форма"),
            ("П2", p2, "перевес гостей по текущей форме"),
        ]
        # В КХЛ базовый тотал ниже НХЛ (Алгоритм 2.0): ТБ 5.5 берём только при высоком темпе xg_tot >= 5.55
        if xg_tot >= 5.55:
            tot_lbl, tot_prob = "ТБ 5.5", p_o55
            candidates.append((tot_lbl, tot_prob, f"высокий ожидаемый темп {xg_tot:.2f} шайб"))
        else:
            tot_lbl, tot_prob = "ТБ 4.5", min(78.0, max(45.0, p_o55 + 14.0))
            candidates.append((tot_lbl, tot_prob, f"базовый тотал КХЛ (темп {xg_tot:.2f} шайб)"))
        best_mkt, best_prob, reason = max(candidates, key=lambda x: x[1])
        fire = " 🔥" if best_prob >= 62.0 else ""
        notes_fmt = "; ".join(notes).replace("форма ", "Форма (6 игр): ")

        lines.append(
            f"\n<b>🏒 {h_tm} — {a_tm}</b> (<code>{tm} МСК</code>)\n"
            f"• Ожидаемый тотал: <b>{xg_tot:.2f}</b> шайб\n"
            f"• {notes_fmt}\n"
            f"• <b>Расчёт модели:</b> П1 <b>{p1:.0f}%</b> | П2 <b>{p2:.0f}%</b> | {tot_lbl} <b>{tot_prob:.0f}%</b>\n"
            f"• <b>Вердикт: {best_mkt} ({best_prob:.0f}%){fire}</b> — <i>{reason}</i>"
        )
        if best_prob >= 56.0:
            log_prediction("KHL", "КХЛ", f"{today_iso}_{h_tm}_{a_tm}", f"{h_tm} — {a_tm}", best_mkt, best_prob, "; ".join(notes))

    return "\n".join(lines) + "\n"

async def check_khl_live(session: aiohttp.ClientSession) -> list[str]:
    alerts = []
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36", "Accept": "application/json"}
    data = None
    dom = "bk6bba-resources" + ".com"
    for sub in ("line52w", "line01w"):
        u = "/".join(["https:", "", f"{sub}.{dom}", "events", "list"]) + "?lang=ru&scopeMarket=1600"
        try:
            async with session.get(u, headers=headers, timeout=8) as resp:
                if resp.status == 200:
                    data = await resp.json()
                    break
        except Exception:
            continue
    if not data:
        return alerts

    events = data.get("events") or []
    misc_map = {m.get("id"): m for m in (data.get("eventMiscs") or []) if m.get("id")}
    factors_map = {}
    for cf in (data.get("customFactors") or []):
        eid = cf.get("e")
        if eid:
            factors_map.setdefault(eid, []).extend(cf.get("factors") or [])

    shots_by_parent = {}
    for ev in events:
        pid = ev.get("parentId")
        if not pid or ev.get("level") == 1:
            continue
        nm = str(ev.get("name") or "").lower()
        if "броск" in nm and "створ" in nm:
            m = misc_map.get(ev.get("id"))
            if m and m.get("score1") is not None and m.get("score2") is not None:
                shots_by_parent[pid] = (int(m["score1"]), int(m["score2"]))

    now_ms = int(time.time() * 1000)

    for ev in events:
        if ev.get("level") != 1 or ev.get("place") != "live":
            continue
        if ev.get("sportId") != 13283 and "кхл" not in str(ev.get("sportName") or "").lower():
            continue

        eid = ev.get("id")
        t1 = str(ev.get("team1") or "").strip()
        t2 = str(ev.get("team2") or "").strip()
        if not eid or not t1 or not t2:
            continue

        m = misc_map.get(eid) or {}
        s1 = m.get("score1")
        s2 = m.get("score2")
        if s1 is None or s2 is None:
            continue
        s1, s2 = int(s1), int(s2)

        comment = str(m.get("comment") or "")
        pp = str(m.get("pp") or "").lower()
        p_match = re.search(r"\(([^)]+)\)", comment)
        periods = p_match.group(1).strip().split() if p_match else []
        cur_period = len(periods)
        is_break = ("перерыв" in comment.lower())

        t_sec = int(m.get("timerSeconds") or 0)
        t_upd = int(m.get("timerUpdateTimestampMsec") or 0)
        t_dir = int(m.get("timerDirection") or 0)
        if t_dir == 1 and t_upd > 0 and not is_break:
            t_sec += max(0, (now_ms - t_upd) // 1000)
        rem_sec = max(0, 1200 - t_sec)
        mm_rem, ss_rem = rem_sec // 60, rem_sec % 60
        clock_str = f"{cur_period}-й пер., ост. {mm_rem:02d}:{ss_rem:02d}" if not is_break else f"Перерыв после {cur_period}-го пер."

        odd_p1, odd_p2 = None, None
        for f in factors_map.get(eid, []):
            fid, fv = f.get("f"), f.get("v")
            if fid == 921 and fv:
                odd_p1 = float(fv)
            elif fid == 923 and fv:
                odd_p2 = float(fv)
        odds_line = f" | 💰 Линия: П1 {odd_p1:.2f} / П2 {odd_p2:.2f}" if (odd_p1 and odd_p2) else ""

        diff = abs(s1 - s2)
        sh1, sh2 = shots_by_parent.get(eid, (0, 0))
        shots_txt = f" | Броски: {sh1}:{sh2}" if (sh1 + sh2) > 0 else ""

        # ТРИГГЕР 1: Двойное большинство 5 на 3 (не шлём в перерыве и за < 25 сек до сирены)
        if pp in ("5x3", "3x5") and cur_period in (1, 2, 3) and not is_break and t_sec >= 15 and rem_sec >= 25:
            adv_team = t1 if pp == "5x3" else t2
            adv_it = "ИТБ1" if pp == "5x3" else "ИТБ2"
            adv_cur = s1 if pp == "5x3" else s2
            key = f"KHL_LIVE_5X3_{eid}_{cur_period}_{t_sec // 180}"
            if not is_sent(key):
                mark_sent(key)
                alerts.append(
                    f"🚨 <b>LIVE-ТРИГГЕР КХЛ | БОЛЬШИНСТВО 5 НА 3</b>\n"
                    f"🏒 <b>{t1} — {t2}</b> | Счёт: <b>{s1}:{s2}</b> ({clock_str}{shots_txt})\n"
                    f"🎯 <b>Сигнал:</b> Гол в большинстве — <b>ТБ {s1 + s2 + 0.5}</b> или <b>{adv_it} ({adv_cur + 0.5})</b> у {adv_team}{odds_line}\n"
                    f"💡 <b>Почему:</b> Двойной численный перевес в КХЛ при запасе времени даёт максимальную плотность бросков с убойных позиций и высокую вероятность шайбы в ближайшие 1.5–2 минуты."
                )

        # ТРИГГЕР 2: Концовка 3-го периода (<= 02:30 до сирены при разнице 1-2 шайбы)
        if cur_period == 3 and not is_break and 15 <= rem_sec <= 150 and 1 <= diff <= 2:
            trailing = t2 if s1 > s2 else t1
            key = f"KHL_LIVE_END3_{eid}"
            if not is_sent(key):
                mark_sent(key)
                alerts.append(
                    f"🔥 <b>LIVE-ТРИГГЕР КХЛ | КОНЦОВКА 3-ГО ПЕРИОДА (≤ 02:30)</b>\n"
                    f"🏒 <b>{t1} — {t2}</b> | Счёт: <b>{s1}:{s2}</b> ({clock_str}{shots_txt})\n"
                    f"🎯 <b>Сигнал:</b> Шайба в концовке (ТБ {s1 + s2 + 0.5}){odds_line}\n"
                    f"💡 <b>Почему:</b> По Алгоритму 2.0 отстающая в {diff} шайб(ы) команда <b>{trailing}</b> снимает вратаря за 1.5–2.5 минуты до сирены — резко растёт риск гола в пустые ворота или камбэка."
                )

        # ТРИГГЕР 3: Перерыв после 2-го периода — двойной перекос по броскам при отставании 1-2 шайбы
        if cur_period == 2 and is_break and 1 <= diff <= 2 and (sh1 + sh2) > 0:
            if s1 < s2 and sh1 >= 26 and sh1 >= sh2 * 2:
                key = f"KHL_LIVE_SHOTS2_{eid}"
                if not is_sent(key):
                    mark_sent(key)
                    alerts.append(
                        f"⚡ <b>LIVE-ТРИГГЕР КХЛ | ПЕРЕКОС ПО БРОСКАМ ПОСЛЕ 2-ГО ПЕРИОДА</b>\n"
                        f"🏒 <b>{t1} — {t2}</b> | Счёт: <b>{s1}:{s2}</b> (Броски в створ: <b>{sh1}:{sh2}</b>)\n"
                        f"🎯 <b>Сигнал:</b> ИТБ хозяев ({t1}) или гол в 3-м периоде{odds_line}\n"
                        f"💡 <b>Почему:</b> Хозяева уступают в счёте, но перебросали соперника минимум вдвое (≥ 26 бросков за 2 периода) — высокий потенциал прорыва реализации в 3-м периоде."
                    )
            elif s2 < s1 and sh2 >= 26 and sh2 >= sh1 * 2:
                key = f"KHL_LIVE_SHOTS2_{eid}"
                if not is_sent(key):
                    mark_sent(key)
                    alerts.append(
                        f"⚡ <b>LIVE-ТРИГГЕР КХЛ | ПЕРЕКОС ПО БРОСКАМ ПОСЛЕ 2-ГО ПЕРИОДА</b>\n"
                        f"🏒 <b>{t1} — {t2}</b> | Счёт: <b>{s1}:{s2}</b> (Броски в створ: <b>{sh1}:{sh2}</b>)\n"
                        f"🎯 <b>Сигнал:</b> ИТБ гостей ({t2}) или гол в 3-м периоде{odds_line}\n"
                        f"💡 <b>Почему:</b> Гости уступают в счёте, но перебросали соперника минимум вдвое (≥ 26 бросков за 2 периода) — высокий потенциал прорыва реализации в 3-м периоде."
                    )

        # ТРИГГЕР 4: «Горячие 0:0» после 1-го периода (>= 20 бросков в створ за период)
        if cur_period == 1 and is_break and s1 == 0 and s2 == 0 and (sh1 + sh2) >= 20:
            key = f"KHL_LIVE_HOT00_{eid}"
            if not is_sent(key):
                mark_sent(key)
                alerts.append(
                    f"❄️🔥 <b>LIVE-ТРИГГЕР КХЛ | «ГОРЯЧИЕ 0:0» ПОСЛЕ 1-ГО ПЕРИОДА</b>\n"
                    f"🏒 <b>{t1} — {t2}</b> | Счёт: <b>0:0</b> (Броски за 1-й пер.: <b>{sh1}:{sh2}</b>)\n"
                    f"🎯 <b>Сигнал:</b> ТБ 1.5 / ТБ 2.5 в матче{odds_line}\n"
                    f"💡 <b>Почему:</b> Высокий темп и ≥ 20 бросков в створ при сухом 1-м периоде — вратари пока тащат, но при такой интенсивности шайбы закономерно приходят во 2-м и 3-м периодах."
                )

    return alerts
