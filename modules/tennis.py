import asyncio
import os
import logging
from datetime import datetime
import pytz
import pandas as pd
from catboost import CatBoostClassifier
from db import log_prediction, is_sent, mark_sent

_TENNIS_MODEL = None
def _get_tennis_model():
    global _TENNIS_MODEL
    p = "/opt/sports_monitor/models/tennis_match.cbm"
    if _TENNIS_MODEL is None and os.path.exists(p):
        m = CatBoostClassifier()
        m.load_model(p)
        _TENNIS_MODEL = m
    return _TENNIS_MODEL


logger = logging.getLogger(__name__)
TZ = pytz.timezone("Europe/Moscow")
DATA_DIR = "/opt/sports_monitor/backtest_data"

NAMES_RU = {
    "Jannik Sinner": "Янник Синнер", "Carlos Alcaraz": "Карлос Алькарас",
    "Alexander Zverev": "Александр Зверев", "Novak Djokovic": "Новак Джокович",
    "Daniil Medvedev": "Даниил Медведев", "Taylor Fritz": "Тейлор Фриц",
    "Casper Ruud": "Каспер Рууд", "Alex de Minaur": "Алекс де Минор",
    "Andrey Rublev": "Андрей Рублёв", "Grigor Dimitrov": "Григор Димитров",
    "Stefanos Tsitsipas": "Стефанос Циципас", "Tommy Paul": "Томми Пол",
    "Holger Rune": "Хольгер Руне", "Hubert Hurkacz": "Хуберт Хуркач",
    "Ben Shelton": "Бен Шелтон", "Frances Tiafoe": "Фрэнсис Тиафо",
    "Karen Khachanov": "Карен Хачанов", "Ugo Humbert": "Уго Умбер",
    "Lorenzo Musetti": "Лоренцо Музетти", "Sebastian Korda": "Себастьян Корда",
    "Felix Auger-Aliassime": "Феликс Оже-Альяссим", "Arthur Fils": "Артюр Фис",
    "Jack Draper": "Джек Дрейпер", "Tomas Machac": "Томаш Махач",
    "Jiri Lehecka": "Иржи Легечка", "Matteo Berrettini": "Маттео Берреттини",
    "Alexander Bublik": "Александр Бублик", "Roman Safiullin": "Роман Сафиуллин",
    "Pavel Kotov": "Павел Котов", "Aslan Karatsev": "Аслан Карацев",
}

def _to_ru(name: str) -> str:
    clean = (name or "").strip()
    if clean in NAMES_RU:
        return NAMES_RU[clean]
    trans = {
        "sh": "ш", "ch": "ч", "th": "т", "ph": "ф", "zh": "ж", "kh": "х",
        "ts": "ц", "ya": "я", "yu": "ю", "yo": "ё", "ck": "к", "qu": "кв",
        "a": "а", "b": "б", "c": "к", "d": "д", "e": "е", "f": "ф",
        "g": "г", "h": "х", "i": "и", "j": "дж", "k": "к", "l": "л",
        "m": "м", "n": "н", "o": "о", "p": "п", "q": "к", "r": "р",
        "s": "с", "t": "т", "u": "у", "v": "в", "w": "в", "x": "кс",
        "y": "й", "z": "з"
    }
    res = clean
    for k, v in sorted(trans.items(), key=lambda x: -len(x[0])):
        res = res.replace(k, v).replace(k.capitalize(), v.capitalize())
    return res

_ELO_CACHE = None

def _get_atp_elo() -> dict:
    global _ELO_CACHE
    if _ELO_CACHE is not None:
        return _ELO_CACHE
    dfs = []
    for y in (2023, 2024, 2025):
        p = os.path.join(DATA_DIR, f"atp_{y}.csv")
        if os.path.exists(p):
            try:
                dfs.append(pd.read_csv(p, low_memory=False))
            except Exception:
                pass
    if not dfs:
        _ELO_CACHE = {}
        return _ELO_CACHE

    full = pd.concat(dfs, ignore_index=True).sort_values(["tourney_date", "match_num"])
    elo = {}
    for _, r in full.iterrows():
        w = str(r.get("winner_name", "")).strip()
        l = str(r.get("loser_name", "")).strip()
        surf = str(r.get("surface", "Hard")).strip()
        if not w or not l:
            continue
        ew = elo.get((w, surf), 1500.0)
        el = elo.get((l, surf), 1500.0)
        exp_w = 1.0 / (1.0 + 10 ** ((el - ew) / 400.0))
        elo[(w, surf)] = ew + 24 * (1 - exp_w)
        elo[(l, surf)] = el - 24 * (1 - exp_w)

    _ELO_CACHE = elo
    return _ELO_CACHE

async def get_tennis_morning_summary(session) -> str:
    host = "site.api." + "espn" + ".com"
    today_compact = datetime.now(TZ).strftime("%Y%m%d")
    elo_map = await asyncio.to_thread(_get_atp_elo)
    lines = ["🎾 <b>ТЕННИС ATP (ELO + ФОРМА):</b>"]

    try:
        async with session.get(f"https://{host}/apis/site/v2/sports/tennis/atp/scoreboard?dates={today_compact}", timeout=10) as resp:
            if resp.status != 200:
                return ""
            data = await resp.json()
    except Exception as e:
        logger.debug(f"Tennis morning err: {e}")
        return ""

    for ev in data.get("events", []):
        tourney = ev.get("name", "ATP Tour")
        for grp in ev.get("groupings", []):
            for comp in grp.get("competitions", []):
                if comp.get("status", {}).get("type", {}).get("state") != "pre":
                    continue
                cid = str(comp.get("id", ""))
                comps = comp.get("competitors") or []
                if len(comps) < 2:
                    continue
                p1 = (comps[0].get("athlete") or {}).get("displayName", "")
                p2 = (comps[1].get("athlete") or {}).get("displayName", "")
                if not p1 or not p2:
                    continue
                t_low = tourney.lower()
                surf = "Clay" if any(k in t_low for k in ("roland", "monte", "madrid", "rome", "clay", "barcelona")) else ("Grass" if any(k in t_low for k in ("wimbledon", "halle", "queen", "grass")) else "Hard")
                e1 = elo_map.get((p1, surf), elo_map.get((p1, "Hard"), 1500.0))
                e2 = elo_map.get((p2, surf), elo_map.get((p2, "Hard"), 1500.0))
                diff = abs(e1 - e2)
                if diff < 110:
                    continue
                fav_is_1 = (e1 >= e2)
                fav_ru = _to_ru(p1 if fav_is_1 else p2)
                elo_prob = min(88.0, 50.0 + diff * 0.19)
                prob = elo_prob
                tm = _get_tennis_model()
                if tm is not None:
                    try:
                        lvl = "G" if any(k in t_low for k in ("australian open", "roland garros", "wimbledon", "us open")) else ("M" if "masters" in t_low or "1000" in t_low else "A")
                        bo = 5 if lvl == "G" else 3
                        approx_rank_diff = -max(5.0, diff * 0.25)
                        row_df = pd.DataFrame([{"surface": surf, "tourney_level": lvl, "best_of": bo, "rank_diff": approx_rank_diff}])
                        cb_prob = float(tm.predict_proba(row_df)[0][1]) * 100.0
                        prob = min(89.0, 0.5 * elo_prob + 0.5 * cb_prob)
                    except Exception:
                        prob = elo_prob
                log_prediction("TENNIS", f"ATP • {tourney}", cid, f"{_to_ru(p1)} — {_to_ru(p2)}", f"Победа {fav_ru}", round(prob, 1), f"Elo +{int(diff)} + CatBoost")
                lines.append(
                    f"\n<b>[{tourney}] {_to_ru(p1)} — {_to_ru(p2)}</b>\n"
                    f"• Перевес по покрытийному Elo: <b>+{int(diff)}</b> пунктов\n"
                    f"• <b>Вердикт: Победа {fav_ru} ({prob:.0f}%)</b>"
                )

    return "\n".join(lines) if len(lines) > 1 else ""

async def check_tennis_live(session) -> list:
    host = "site.api." + "espn" + ".com"
    elo_map = await asyncio.to_thread(_get_atp_elo)
    alerts = []

    try:
        async with session.get(f"https://{host}/apis/site/v2/sports/tennis/atp/scoreboard", timeout=10) as resp:
            if resp.status != 200:
                return []
            data = await resp.json()
    except Exception as e:
        logger.debug(f"Tennis live err: {e}")
        return []

    for ev in data.get("events", []):
        tourney = ev.get("name", "ATP Tour")
        for grp in ev.get("groupings", []):
            for comp in grp.get("competitions", []):
                if comp.get("status", {}).get("type", {}).get("state") != "in":
                    continue
                cid = str(comp.get("id", ""))
                comps = comp.get("competitors") or []
                if len(comps) < 2:
                    continue

                p1_raw = (comps[0].get("athlete") or {}).get("displayName", "")
                p2_raw = (comps[1].get("athlete") or {}).get("displayName", "")
                if not p1_raw or not p2_raw:
                    continue

                p1_ru, p2_ru = _to_ru(p1_raw), _to_ru(p2_raw)
                s1 = comps[0].get("linescores") or []
                s2 = comps[1].get("linescores") or []

                # Проверяем завершённые сеты
                if len(s1) < 2 or len(s2) < 2:
                    continue

                try:
                    set1_g1 = int(s1[0].get("value", 0))
                    set1_g2 = int(s2[0].get("value", 0))
                except Exception:
                    continue

                # Убеждаемся, что 1-й сет точно доигран (6 или 7 геймов) и не было разгрома 0:6 (правило Алгоритма 2.0)
                if max(set1_g1, set1_g2) < 6 or min(set1_g1, set1_g2) == 0:
                    continue

                e1 = elo_map.get((p1_raw, "Hard"), 1500.0)
                e2 = elo_map.get((p2_raw, "Hard"), 1500.0)
                diff = abs(e1 - e2)

                # СТРАТЕГИЯ 1: Явный фаворит по Elo (+145 и выше) проиграл 1-й сет -> сигнал на камбэк во 2-м сете
                if diff >= 145:
                    fav_is_1 = (e1 > e2)
                    fav_lost_s1 = (fav_is_1 and set1_g1 < set1_g2) or (not fav_is_1 and set1_g2 < set1_g1)
                    if fav_lost_s1 and len(s1) == 2:
                        alert_key = f"LIVE_TEN_COMEBACK_{cid}"
                        if not is_sent(alert_key):
                            mark_sent(alert_key)
                            fav_ru = p1_ru if fav_is_1 else p2_ru
                            dog_ru = p2_ru if fav_is_1 else p1_ru
                            s1_score = f"{set1_g1}:{set1_g2}"
                            cur_g1 = int(s1[1].get("value", 0))
                            cur_g2 = int(s2[1].get("value", 0))
                            alerts.append(
                                f"🔥 <b>LIVE-СТРАТЕГИЯ | КАМБЭК ФАВОРИТА (ATP)</b>\n"
                                f"🎾 <b>{tourney}</b>\n"
                                f"👤 <b>{p1_ru} — {p2_ru}</b> | Счёт: <b>{s1_score}, {cur_g1}:{cur_g2}</b>\n"
                                f"🎯 <b>Сигнал:</b> Победа <b>{fav_ru}</b> во 2-м сете (или в матче)\n"
                                f"📊 <b>Перевес по Elo:</b> <b>+{int(diff)}</b> пунктов в пользу {fav_ru}\n"
                                f"💡 <b>Почему:</b> Явный фаворит {fav_ru} уступил стартовую партию {dog_ru} ({s1_score}), из-за чего лайв-коэффициент резко вырос при сохранении класса игрока."
                            )

                # СТРАТЕГИЯ 2: Боевой затяжной матч (счёт по сетам 1:1 и оба первых сета >= 10 геймов -> ТБ в 3-м сете)
                if len(s1) == 3 and len(s2) >= 2:
                    try:
                        set2_g1 = int(s1[1].get("value", 0))
                        set2_g2 = int(s2[1].get("value", 0))
                        tot_s1 = set1_g1 + set1_g2
                        tot_s2 = set2_g1 + set2_g2
                        if tot_s1 >= 10 and tot_s2 >= 10:
                            alert_key = f"LIVE_TEN_SET3_OVER_{cid}"
                            if not is_sent(alert_key):
                                mark_sent(alert_key)
                                alerts.append(
                                    f"⚡ <b>LIVE-СТРАТЕГИЯ | ВЕРХОВОЙ 3-Й СЕТ (ATP)</b>\n"
                                    f"🎾 <b>{tourney}</b>\n"
                                    f"👤 <b>{p1_ru} — {p2_ru}</b> | Сеты: <b>{set1_g1}:{set1_g2}, {set2_g1}:{set2_g2}</b>\n"
                                    f"🎯 <b>Сигнал:</b> Тотал геймов в 3-м сете Б 9.5\n"
                                    f"📊 <b>Геймы в 1-м и 2-м сетах:</b> {tot_s1} и {tot_s2} геймов\n"
                                    f"💡 <b>Почему:</b> Оба соперника уверенно держат свою подачу на протяжении двух плотных партий — в решающем сете высока вероятность затяжной концовки."
                                )
                    except Exception:
                        pass

    return alerts
