import asyncio
import logging
from datetime import datetime
import pytz
from db import log_prediction, is_sent, mark_sent
from ml_predictor import predictor
from modules.teams_ru import fmt_fb

logger = logging.getLogger(__name__)
TZ = pytz.timezone("Europe/Moscow")

LEAGUES = {
    "eng.1": "АПЛ",
    "esp.1": "Ла Лига",
    "ita.1": "Серия А",
    "ger.1": "Бундеслига",
    "fra.1": "Лига 1",
    "uefa.champions": "Лига Чемпионов"
}

def _american_to_dec(ml) -> float:
    if ml is None:
        return 0.0
    try:
        v = float(ml)
        if v > 0:
            return round(1.0 + v / 100.0, 2)
        if v < 0:
            return round(1.0 + 100.0 / abs(v), 2)
    except Exception:
        pass
    return 0.0

def _parse_stat(team_comp: dict, names: tuple) -> int:
    for st in team_comp.get("statistics", []):
        nm = str(st.get("name", "")).lower()
        if any(k in nm for k in names):
            try:
                return int(float(st.get("displayValue", 0)))
            except Exception:
                return 0
    return 0

async def _fb_live_odds_str(h_ru: str, a_ru: str) -> str:
    try:
        from odds_parser import fetch_live_bookmaker_odds
        d = await asyncio.to_thread(fetch_live_bookmaker_odds, "Футбол", h_ru, a_ru) or {}
        if d.get("p1") and d.get("p2"):
            return f"\n💰 <b>Линия БК:</b> П1 {float(d['p1']):.2f} | П2 {float(d['p2']):.2f}"
    except Exception:
        pass
    return ""

async def get_football_morning_summary(session) -> str:
    host = "site.api." + "espn" + ".com"
    today_compact = datetime.now(TZ).strftime("%Y%m%d")
    lines = ["⚽️ <b>ФУТБОЛ (ML + xG):</b>"]
    for code, title in LEAGUES.items():
        try:
            async with session.get(f"https://{host}/apis/site/v2/sports/soccer/{code}/scoreboard?dates={today_compact}", timeout=10) as resp:
                if resp.status != 200:
                    continue
                data = await resp.json()
            for ev in data.get("events", []):
                if ev.get("status", {}).get("type", {}).get("state") != "pre":
                    continue
                eid = str(ev["id"])
                comps = (ev.get("competitions") or [{}])[0].get("competitors") or []
                if len(comps) < 2:
                    continue
                home = next((c for c in comps if c.get("homeAway") == "home"), comps[0])
                away = next((c for c in comps if c.get("homeAway") == "away"), comps[1])
                h_tm = home["team"]["shortDisplayName"]
                a_tm = away["team"]["shortDisplayName"]
                res = predictor.analyze_football(code, h_tm, a_tm)
                if not res:
                    continue
                p1, o25, oz, xg = res["p_home"], res["p_o25"], res["p_btts"], res["xg_est"]
                p2 = max(5.0, min(85.0, (100.0 - p1) * 0.62))
                mkt, pr = max([("П1", p1), ("ТБ 2.5", o25), ("ОЗ", oz), ("П2", p2)], key=lambda x: x[1])
                log_prediction("FOOTBALL", title, eid, f"{fmt_fb(h_tm)} — {fmt_fb(a_tm)}", mkt, pr, f"xG={xg}")
                lines.append(
                    f"\n<b>[{title}] {fmt_fb(h_tm)} — {fmt_fb(a_tm)}</b>\n"
                    f"• xG: <b>{xg:.2f}</b> | П1 <b>{p1:.0f}%</b> | ТБ2.5 <b>{o25:.0f}%</b> | ОЗ <b>{oz:.0f}%</b>\n"
                    f"• <b>Вердикт: {mkt} ({pr:.0f}%)</b>"
                )
        except Exception as e:
            logger.debug(f"FB morning err {code}: {e}")
    return "\n".join(lines) if len(lines) > 1 else ""

async def check_football_live(session) -> list:
    host = "site.api." + "espn" + ".com"
    alerts = []
    for code, title in LEAGUES.items():
        try:
            async with session.get(f"https://{host}/apis/site/v2/sports/soccer/{code}/scoreboard", timeout=10) as resp:
                if resp.status != 200:
                    continue
                data = await resp.json()
            for ev in data.get("events", []):
                st_type = ev.get("status", {}).get("type", {})
                if st_type.get("state") != "in":
                    continue
                eid = str(ev["id"])
                clock_txt = str(ev.get("status", {}).get("displayClock", "0'"))
                try:
                    minute = int(clock_txt.split(":")[0].replace("'", "").replace("+", "").strip())
                except Exception:
                    minute = 0

                if not (55 <= minute <= 78):
                    continue

                comp = (ev.get("competitions") or [{}])[0] or {}
                comps = comp.get("competitors") or []
                if len(comps) < 2:
                    continue
                home = next((c for c in comps if c.get("homeAway") == "home"), comps[0])
                away = next((c for c in comps if c.get("homeAway") == "away"), comps[1])

                h_raw = (home.get("team") or {}).get("shortDisplayName", "")
                a_raw = (away.get("team") or {}).get("shortDisplayName", "")
                h_ru, a_ru = fmt_fb(h_raw), fmt_fb(a_raw)
                h_sc = int(home.get("score", 0))
                a_sc = int(away.get("score", 0))

                odds_list = comp.get("odds") or []
                o0 = odds_list[0] if (odds_list and isinstance(odds_list[0], dict)) else {}
                odd_h = _american_to_dec((o0.get("homeTeamOdds") or {}).get("moneyLine"))
                odd_a = _american_to_dec((o0.get("awayTeamOdds") or {}).get("moneyLine"))

                res = predictor.analyze_football(code, h_raw, a_raw) or {}
                p_home = res.get("p_home", 50.0)

                is_home_fav = (0 < odd_h <= 1.62) or (p_home >= 62.0)
                is_away_fav = (0 < odd_a <= 1.62) or (p_home <= 26.0)

                if not is_home_fav and not is_away_fav:
                    continue

                h_shots = _parse_stat(home, ("totalshots", "shots"))
                a_shots = _parse_stat(away, ("totalshots", "shots"))
                h_sot = _parse_stat(home, ("shotsontarget", "shotsongoal"))
                a_sot = _parse_stat(away, ("shotsontarget", "shotsongoal"))
                h_corn = _parse_stat(home, ("corner",))
                a_corn = _parse_stat(away, ("corner",))

                # Сценарий 1: Домашний фаворит проигрывает или играет вничью, но душит соперника
                if is_home_fav and h_sc <= a_sc and (h_shots >= 11 or h_sot >= 4) and (h_shots >= a_shots + 4):
                    alert_key = f"LIVE_FB_PRESS_H_{eid}"
                    if not is_sent(alert_key):
                        mark_sent(alert_key)
                        state_desc = f"проигрывает ({h_sc}:{a_sc})" if h_sc < a_sc else f"играет вничью ({h_sc}:{a_sc})"
                        alerts.append(
                            f"🔥 <b>LIVE-СТРАТЕГИЯ | ДАВЛЕНИЕ ФАВОРИТА (ФУТБОЛ)</b>\n"
                            f"🏆 {title} • ⏱ <b>{minute}' мин.</b>\n"
                            f"⚽️ <b>{h_ru} — {a_ru}</b> (Счёт <b>{h_sc}:{a_sc}</b>)\n"
                            f"🎯 <b>Сигнал:</b> Гол {h_ru} (ИТБ1) или 1Х / победа в концовке\n"
                            f"📊 <b>Статистика в лайве:</b> Удары {h_shots}:{a_shots} (в створ {h_sot}:{a_sot}), Угловые {h_corn}:{a_corn}{await _fb_live_odds_str(h_ru, a_ru)}\n"
                            f"💡 <b>Почему:</b> Прематч-фаворит {h_ru} {state_desc}, но полностью доминирует по моментам во 2-м тайме."
                        )

                # Сценарий 2: Выездной фаворит проигрывает или играет вничью при тотальном перевесе
                elif is_away_fav and a_sc <= h_sc and (a_shots >= 11 or a_sot >= 4) and (a_shots >= h_shots + 4):
                    alert_key = f"LIVE_FB_PRESS_A_{eid}"
                    if not is_sent(alert_key):
                        mark_sent(alert_key)
                        state_desc = f"проигрывает ({h_sc}:{a_sc})" if a_sc < h_sc else f"играет вничью ({h_sc}:{a_sc})"
                        alerts.append(
                            f"🔥 <b>LIVE-СТРАТЕГИЯ | ДАВЛЕНИЕ ФАВОРИТА (ФУТБОЛ)</b>\n"
                            f"🏆 {title} • ⏱ <b>{minute}' мин.</b>\n"
                            f"⚽️ <b>{h_ru} — {a_ru}</b> (Счёт <b>{h_sc}:{a_sc}</b>)\n"
                            f"🎯 <b>Сигнал:</b> Гол {a_ru} (ИТБ2) или Х2 в концовке\n"
                            f"📊 <b>Статистика в лайве:</b> Удары {h_shots}:{a_shots} (в створ {h_sot}:{a_sot}), Угловые {h_corn}:{a_corn}{await _fb_live_odds_str(h_ru, a_ru)}\n"
                            f"💡 <b>Почему:</b> Прематч-фаворит {a_ru} {state_desc}, но активно давит и создаёт моменты."
                        )
        except Exception as e:
            logger.debug(f"FB live err {code}: {e}")
    return alerts
