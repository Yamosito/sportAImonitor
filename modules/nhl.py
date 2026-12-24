import asyncio
import logging
from datetime import datetime
import pytz
from db import log_prediction, is_sent, mark_sent
from ml_predictor import predictor
from modules.teams_ru import fmt_nhl

logger = logging.getLogger(__name__)
TZ = pytz.timezone("Europe/Moscow")

async def _nhl_live_odds_str(h_ru: str, a_ru: str) -> str:
    try:
        from odds_parser import fetch_live_bookmaker_odds
        d = await asyncio.to_thread(fetch_live_bookmaker_odds, "Хоккей", h_ru, a_ru) or {}
        if d.get("p1") and d.get("p2"):
            return f" | 💰 Линия БК: П1 {float(d['p1']):.2f} / П2 {float(d['p2']):.2f}"
    except Exception:
        pass
    return ""

async def get_nhl_morning_summary(session) -> str:
    host = "api-web." + "nhle" + ".com"
    today_str = datetime.now(TZ).strftime("%Y-%m-%d")
    try:
        async with session.get(f"https://{host}/v1/schedule/{today_str}", timeout=12) as resp:
            data = await resp.json()
    except Exception as e:
        logger.debug(f"NHL morning err: {e}")
        return ""

    games = []
    for day_b in data.get("gameWeek", []):
        if day_b.get("date") == today_str:
            games.extend(day_b.get("games", []))

    if not games:
        return ""

    lines = [f"🏒 <b>НХЛ ({len(games)}):</b>"]
    for g in games:
        gid = str(g["id"])
        h_ab = g["homeTeam"]["abbrev"]
        a_ab = g["awayTeam"]["abbrev"]
        res = predictor.analyze_nhl(h_ab, a_ab)
        if not res:
            continue
        p1, o55, xg_est = res["p_home"], res["p_o55"], res["xg_est"]
        goalie_line = ""
        try:
            from nhl_goalies import get_goalies_for_match
            gi = get_goalies_for_match(h_ab, a_ab)
            if gi and gi.get("home") and gi.get("away"):
                gh, ga = gi["home"], gi["away"]
                sv_h = f" ({gh['sv_pct']*100:.1f}%)" if gh.get("sv_pct") else ""
                sv_a = f" ({ga['sv_pct']*100:.1f}%)" if ga.get("sv_pct") else ""
                b_h = " ⚠️ бэкап" if gh.get("is_backup") else ""
                b_a = " ⚠️ бэкап" if ga.get("is_backup") else ""
                goalie_line = f"\n• 🥅 Вратари: <b>{gh['name']}</b>{sv_h}{b_h} vs <b>{ga['name']}</b>{sv_a}{b_a}"
                if gh.get("is_backup") and not ga.get("is_backup"):
                    p1 = max(20.0, p1 - 4.0)
                    o55 = min(85.0, o55 + 4.5)
                    xg_est += 0.30
                elif ga.get("is_backup") and not gh.get("is_backup"):
                    p1 = min(80.0, p1 + 4.0)
                    o55 = min(85.0, o55 + 4.5)
                    xg_est += 0.30
                elif gh.get("is_backup") and ga.get("is_backup"):
                    o55 = min(88.0, o55 + 7.0)
                    xg_est += 0.55
        except Exception:
            pass

        p2 = 100.0 - p1
        best_mkt, best_prob = max([("П1", p1), ("П2", p2), ("ТБ 5.5", o55)], key=lambda x: x[1])
        notes_lines = res["notes"] if isinstance(res["notes"], str) else "\n• ".join(res["notes"])
        short_reason = "фактор вратарей и темпа" if "бэкап" in goalie_line else ("перевес по факторам матча" if "|" in str(res["notes"]) else "фактор домашнего льда")
        log_prediction("NHL", "НХЛ", gid, f"{fmt_nhl(h_ab)} — {fmt_nhl(a_ab)}", best_mkt, best_prob, f"xG={xg_est:.2f}")
        lines.append(
            f"\n<b>{fmt_nhl(h_ab)} — {fmt_nhl(a_ab)}</b>\n"
            f"• Ожидаемый тотал: <b>{xg_est:.2f}</b> шайб{goalie_line}\n"
            f"• {notes_lines.replace('форма ', 'Форма (6 игр): ')}\n"
            f"• <b>Расчёт модели:</b> П1 <b>{p1:.0f}%</b> | П2 <b>{p2:.0f}%</b> | ТБ5.5 <b>{o55:.0f}%</b>\n"
            f"• <b>Вердикт: {best_mkt} ({best_prob:.0f}%)</b> — <i>{short_reason}</i>"
        )
    return "\n".join(lines) if len(lines) > 1 else ""

async def check_nhl_live(session) -> list:
    host = "api-web." + "nhle" + ".com"
    today_str = datetime.now(TZ).strftime("%Y-%m-%d")
    alerts = []

    try:
        async with session.get(f"https://{host}/v1/score/{today_str}", timeout=10) as resp:
            if resp.status != 200:
                return []
            data = await resp.json()
    except Exception as e:
        logger.debug(f"NHL live score err: {e}")
        return []

    for g in data.get("games", []):
        if g.get("gameState") not in ("LIVE", "CRIT"):
            continue
        gid = str(g["id"])
        period_desc = g.get("periodDescriptor") or {}
        period = int(period_desc.get("number", 0))
        period_type = str(period_desc.get("periodType", "REG"))
        if period_type != "REG":
            continue

        clock = g.get("clock") or {}
        time_rem = str(clock.get("timeRemaining", "20:00"))
        in_intermission = bool(clock.get("inIntermission", False))

        try:
            mins, secs = map(int, time_rem.split(":"))
            rem_sec = mins * 60 + secs
        except Exception:
            rem_sec = 1200

        h_tm = g.get("homeTeam") or {}
        a_tm = g.get("awayTeam") or {}
        h_ab, a_ab = h_tm.get("abbrev", ""), a_tm.get("abbrev", "")
        h_ru, a_ru = fmt_nhl(h_ab), fmt_nhl(a_ab)
        h_sc = int(h_tm.get("score", 0))
        a_sc = int(a_tm.get("score", 0))
        h_sog = int(h_tm.get("sog", 0))
        a_sog = int(a_tm.get("sog", 0))
        diff = abs(h_sc - a_sc)

        # СТРАТЕГИЯ 1: Концовка 3-го периода (осталось <= 3:30) при разнице в 1-2 шайбы (снятие вратаря / пустые ворота)
        if period == 3 and not in_intermission and (35 <= rem_sec <= 215) and diff in (1, 2):
            alert_key = f"LIVE_NHL_EN_{gid}"
            if not is_sent(alert_key):
                mark_sent(alert_key)
                trailing = h_ru if h_sc < a_sc else a_ru
                leading = a_ru if h_sc < a_sc else h_ru
                tot_now = h_sc + a_sc
                alerts.append(
                    f"🚨 <b>LIVE-СТРАТЕГИЯ | СНЯТИЕ ВРАТАРЯ (НХЛ)</b>\n"
                    f"🏒 <b>{h_ru} — {a_ru}</b> | Счёт <b>{h_sc}:{a_sc}</b> (3-й пер., ост. <b>{time_rem}</b>)\n"
                    f"🎯 <b>Сигнал:</b> Тотал больше <b>{tot_now}.5</b> в матче (гол в пустые ворота / навал)\n"
                    f"📊 <b>Броски в створ:</b> {h_sog}:{a_sog} | Разница в счёте: <b>{diff}</b> шайб.{await _nhl_live_odds_str(h_ru, a_ru)}\n"
                    f"💡 <b>Почему:</b> {trailing} готовится снять вратаря на 6-го полевого против {leading} — исторически ~62% таких концовок в НХЛ заканчиваются голом."
                )

        # СТРАТЕГИЯ 2: Перекос по броскам перед 3-м периодом (2-й перерыв или начало 3-го, фаворит/хозяева уступают или ничья)
        if ((period == 2 and in_intermission) or (period == 3 and rem_sec >= 1020)) and (h_sc <= a_sc) and (h_sog >= 24) and (h_sog >= a_sog + 9):
            alert_key = f"LIVE_NHL_SOG_H_{gid}"
            if not is_sent(alert_key):
                mark_sent(alert_key)
                alerts.append(
                    f"🔥 <b>LIVE-СТРАТЕГИЯ | ДОМИНАЦИЯ ПО БРОСКАМ (НХЛ)</b>\n"
                    f"🏒 <b>{h_ru} — {a_ru}</b> | Счёт <b>{h_sc}:{a_sc}</b> (перед 3-м периодом)\n"
                    f"🎯 <b>Сигнал:</b> Индивидуальный тотал {h_ru} в 3-м периоде Б 0.5 / гол хозяев\n"
                    f"📊 <b>Броски в створ:</b> <b>{h_sog}:{a_sog}</b> (перевес {h_ru} +{h_sog - a_sog} бросков)\n"
                    f"💡 <b>Почему:</b> {h_ru} создаёт тотальное давление на домашнем льду при неблагоприятном счёте — высокая вероятность реализации в 3-м периоде."
                )

        elif ((period == 2 and in_intermission) or (period == 3 and rem_sec >= 1020)) and (a_sc <= h_sc) and (a_sog >= 24) and (a_sog >= h_sog + 9):
            alert_key = f"LIVE_NHL_SOG_A_{gid}"
            if not is_sent(alert_key):
                mark_sent(alert_key)
                alerts.append(
                    f"🔥 <b>LIVE-СТРАТЕГИЯ | ДОМИНАЦИЯ ПО БРОСКАМ (НХЛ)</b>\n"
                    f"🏒 <b>{h_ru} — {a_ru}</b> | Счёт <b>{h_sc}:{a_sc}</b> (перед 3-м периодом)\n"
                    f"🎯 <b>Сигнал:</b> Индивидуальный тотал {a_ru} в 3-м периоде Б 0.5 / гол гостей\n"
                    f"📊 <b>Броски в створ:</b> <b>{h_sog}:{a_sog}</b> (перевес {a_ru} +{a_sog - h_sog} бросков)\n"
                    f"💡 <b>Почему:</b> {a_ru} перебрасывает соперника в гостях при отставании/ничьей — высокий ожидаемый xG в заключительной двадцатиминутке."
                )

        # СТРАТЕГИЯ 3: Засуха в 1-м периоде при высоком темпе (0:0 во 2-м периоде при >= 22 бросках на двоих)
        if period == 2 and not in_intermission and (600 <= rem_sec <= 1080) and (h_sc + a_sc == 0) and (h_sog + a_sog >= 22):
            alert_key = f"LIVE_NHL_DRY00_{gid}"
            if not is_sent(alert_key):
                mark_sent(alert_key)
                alerts.append(
                    f"⚡ <b>LIVE-СТРАТЕГИЯ | ПРОРЫВ ЗАСУХИ 0:0 (НХЛ)</b>\n"
                    f"🏒 <b>{h_ru} — {a_ru}</b> | Счёт <b>0:0</b> (2-й пер., ост. {time_rem})\n"
                    f"🎯 <b>Сигнал:</b> Тотал больше <b>2.5</b> или <b>3.5</b> в матче (линия сильно просела)\n"
                    f"📊 <b>Броски в створ:</b> <b>{h_sog}:{a_sog}</b> (всего {h_sog + a_sog} бросков без голов)\n"
                    f"💡 <b>Почему:</b> Команды играют на встречных курсах с высоким объёмом бросков, но вратари держат «сухарь» — по статистике НХЛ такие матчи прорывает во 2-м и 3-м периодах."
                )

    return alerts
