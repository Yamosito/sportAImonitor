from team_resolver import resolve_team
from concurrent.futures import ThreadPoolExecutor
from odds_parser import fetch_live_bookmaker_odds


from modules.teams_ru import fmt_fb, fmt_nhl
from injuries_tracker import fetch_espn_injuries, format_injuries_note
import os
import json
import math
import html
import logging
import sqlite3
from datetime import datetime
from datetime import timedelta
def is_in_sport_day(dt_iso: str) -> tuple[bool, str]:
    if not dt_iso:
        return True, ""
    try:
        dt_msk = datetime.fromisoformat(dt_iso.replace("Z", "+00:00")).astimezone(TZ)
        base_dt = get_sport_day_dt()
        day_start = TZ.localize(datetime(base_dt.year, base_dt.month, base_dt.day, 8, 0, 0))
        day_end = day_start + timedelta(days=1)
        ok = (day_start.timestamp() <= dt_msk.timestamp() < day_end.timestamp())
        return ok, dt_msk.strftime("%H:%M МСК")
    except Exception:
        return True, ""

def get_sport_day_dt():
    return datetime.now(TZ) - timedelta(hours=8)

import pytz
import requests
import pandas as pd
import numpy as np
from dotenv import load_dotenv

load_dotenv("/opt/sports_monitor/.env")

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s"
)

BOT_TOKEN = os.getenv("BOT_TOKEN", "")
CHAT_ID = os.getenv("CHAT_ID", "")
TZ = pytz.timezone(os.getenv("TIMEZONE", "Europe/Moscow"))

DATA_DIR = "/opt/sports_monitor/backtest_data"
STRATEGIES_FILE = "/opt/sports_monitor/approved_strategies.json"
DAILY_SIGNALS_JSON = "/opt/sports_monitor/daily_signals.json"
DB_PATH = "/opt/sports_monitor/state.db"

HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}

# Словарь перевода клубов и игроков на русский
NAMES_RU = {
    **{'C. Palace': 'Кристал Пэлас', 'Rayo': 'Райо Вальекано', 'Man Utd': 'Манчестер Юнайтед', "Nott'm Forest": 'Ноттингем Форест', 'Malaga': 'Малага', 'Málaga': 'Малага', 'Ipswich': 'Ипсвич', 'Brighton': 'Брайтон', 'Sunderland': 'Сандерленд', 'Venezia': 'Венеция', 'Monza': 'Монца'},
    # АПЛ
    "Arsenal": "Арсенал", "Aston Villa": "Астон Вилла", "Bournemouth": "Борнмут",
    "Brentford": "Брентфорд", "Brighton": "Брайтон", "Burnley": "Бёрнли",
    "Chelsea": "Челси", "Crystal Palace": "Кристал Пэлас", "Everton": "Эвертон",
    "Fulham": "Фулхэм", "Ipswich": "Ипсвич", "Leeds": "Лидс",
    "Leicester": "Лестер", "Liverpool": "Ливерпуль", "Luton": "Лутон",
    "Man City": "Манчестер Сити", "Manchester City": "Манчестер Сити",
    "Man United": "Манчестер Юнайтед", "Manchester United": "Манчестер Юнайтед",
    "Newcastle": "Ньюкасл", "Nott'm Forest": "Ноттингем Форест", "Nottingham Forest": "Ноттингем Форест",
    "Sheffield United": "Шеффилд Юнайтед", "Southampton": "Саутгемптон",
    "Sunderland": "Сандерленд", "Tottenham": "Тоттенхэм", "West Ham": "Вест Хэм",
    "Wolves": "Вулверхэмптон", "Wolverhampton": "Вулверхэмптон",
    # Ла Лига
    "Alaves": "Алавес", "Almeria": "Альмерия", "Ath Bilbao": "Атлетик Бильбао",
    "Athletic Club": "Атлетик Бильбао", "Ath Madrid": "Атлетико Мадрид",
    "Atletico Madrid": "Атлетико Мадрид", "Barcelona": "Барселона",
    "Betis": "Бетис", "Real Betis": "Бетис", "Cadiz": "Кадис",
    "Celta": "Сельта", "Celta Vigo": "Сельта", "Elche": "Эльче",
    "Espanol": "Эспаньол", "Espanyol": "Эспаньол", "Getafe": "Хетафе",
    "Girona": "Жирона", "Granada": "Гранада", "Las Palmas": "Лас-Пальмас",
    "Leganes": "Леганес", "Levante": "Леванте", "Mallorca": "Мальорка",
    "Osasuna": "Осасуна", "Real Madrid": "Реал Мадрид",
    "Real Sociedad": "Реал Сосьедад", "Sociedad": "Реал Сосьедад",
    "Sevilla": "Севилья", "Valencia": "Валенсия", "Valladolid": "Вальядолид",
    "Vallecano": "Райо Вальекано", "Rayo Vallecano": "Райо Вальекано",
    "Villarreal": "Вильярреал", "Real Oviedo": "Реал Овьедо",
    # Серия А
    "Atalanta": "Аталанта", "Bologna": "Болонья", "Cagliari": "Кальяри",
    "Como": "Комо", "Cremonese": "Кремонезе", "Empoli": "Эмполи",
    "Fiorentina": "Фиорентина", "Frosinone": "Фрозиноне", "Genoa": "Дженоа",
    "Inter": "Интер", "Juventus": "Ювентус", "Lazio": "Лацио",
    "Lecce": "Лечче", "Milan": "Милан", "AC Milan": "Милан",
    "Monza": "Монца", "Napoli": "Наполи", "Parma": "Парма",
    "Pisa": "Пиза", "Roma": "Рома", "AS Roma": "Рома",
    "Salernitana": "Салернитана", "Sassuolo": "Сассуоло", "Torino": "Торино",
    "Udinese": "Удинезе", "Venezia": "Венеция", "Verona": "Верона",
    # Бундеслига
    "Augsburg": "Аугсбург", "Bayern Munich": "Бавария", "Bochum": "Бохум",
    "Darmstadt": "Дармштадт", "Dortmund": "Боруссия Дортмунд",
    "Borussia Dortmund": "Боруссия Дортмунд", "Ein Frankfurt": "Айнтрахт Франкфурт",
    "Frankfurt": "Айнтрахт Франкфурт", "Eintracht Frankfurt": "Айнтрахт Франкфурт",
    "Elversberg": "Эльверсберг", "FC Koln": "Кёльн", "Koln": "Кёльн",
    "Freiburg": "Фрайбург", "Hamburg": "Гамбург", "Hamburger SV": "Гамбург",
    "Heidenheim": "Хайденхайм", "Hoffenheim": "Хоффенхайм",
    "Holstein Kiel": "Хольштайн Киль", "Leverkusen": "Байер Леверкузен",
    "Bayer Leverkusen": "Байер Леверкузен", "Mainz": "Майнц",
    "M'gladbach": "Боруссия Мёнхенгладбах", "Borussia Monchengladbach": "Боруссия Мёнхенгладбах",
    "RB Leipzig": "РБ Лейпциг", "St Pauli": "Санкт-Паули", "St. Pauli": "Санкт-Паули",
    "Stuttgart": "Штутгарт", "Union Berlin": "Унион Берлин",
    "Werder Bremen": "Вердер Бремен", "Wolfsburg": "Вольфсбург",
    # Лига 1
    "Angers": "Анже", "Auxerre": "Осер", "Brest": "Брест",
    "Clermont": "Клермон", "Le Havre": "Гавр", "Lens": "Ланс",
    "Lille": "Лилль", "Lorient": "Лорьян", "Lyon": "Лион",
    "Marseille": "Марсель", "Metz": "Мец", "Monaco": "Монако",
    "Montpellier": "Монпелье", "Nantes": "Нант", "Nice": "Ницца",
    "Paris FC": "Париж", "Paris SG": "ПСЖ", "Paris Saint-Germain": "ПСЖ",
    "Reims": "Реймс", "Rennes": "Ренн", "St Etienne": "Сент-Этьен",
    "Strasbourg": "Страсбур", "Toulouse": "Тулуза",
    # Еврокубки / Прочие
    "Real Madrid": "Реал Мадрид", "Benfica": "Бенфика", "Porto": "Порту",
    "Sporting CP": "Спортинг", "Ajax": "Аякс", "PSV": "ПСВ", "Feyenoord": "Фейеноорд",
    "Celtic": "Селтик", "Rangers": "Рейнджерс", "Galatasaray": "Галатасарай",
    "Fenerbahce": "Фенербахче", "Club Brugge": "Брюгге",
    # НХЛ (32 клуба)
    "ANA": "Анахайм Дакс", "BOS": "Бостон Брюинз", "BUF": "Баффало Сейбрз",
    "CGY": "Калгари Флэймз", "CAR": "Каролина Харрикейнз", "CHI": "Чикаго Блэкхокс",
    "COL": "Колорадо Эвеланш", "CBJ": "Коламбус Блю Джекетс", "DAL": "Даллас Старз",
    "DET": "Детройт Ред Уингз", "EDM": "Эдмонтон Ойлерз", "FLA": "Флорида Пантерз",
    "LAK": "Лос-Анджелес Кингз", "MIN": "Миннесота Уайлд", "MTL": "Монреаль Канадиенс",
    "NSH": "Нэшвилл Предаторз", "NJD": "Нью-Джерси Девилз", "NYI": "Нью-Йорк Айлендерс",
    "NYR": "Нью-Йорк Рейнджерс", "OTT": "Оттава Сенаторз", "PHI": "Филадельфия Флайерз",
    "PIT": "Питтсбург Пингвинз", "SJS": "Сан-Хосе Шаркс", "SEA": "Сиэтл Кракен",
    "STL": "Сент-Луис Блюз", "TBL": "Тампа-Бэй Лайтнинг", "TOR": "Торонто Мэйпл Лифс",
    "UTA": "Юта Хоккей Клаб", "VAN": "Ванкувер Кэнакс", "VGK": "Вегас Голден Найтс",
    "WSH": "Вашингтон Кэпиталз", "WPG": "Виннипег Джетс",
    # Теннис ATP (топ)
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

def to_ru(name: str) -> str:
    if not name:
        return ""
    _res = resolve_team(name)
    if _res.get("logo_url") or _res.get("sport") != "unknown":
        return _res["name_ru"]
    clean = name.strip()
    norm = clean.replace(".", "").lower()
    ext_map = globals().get("_EXT_DICT_CACHE")
    if ext_map is None:
        ext_map = {}
        dict_path = "/opt/sports_monitor/teams_dict.json"
        if os.path.exists(dict_path):
            try:
                ext_map = json.load(open(dict_path, encoding="utf-8"))
            except Exception:
                pass
        globals()["_EXT_DICT_CACHE"] = ext_map
    if clean in ext_map:
        return ext_map[clean]
    for k, v in ext_map.items():
        if k.replace(".", "").lower() == norm:
            return v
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


def american_to_decimal(ml) -> float:
    if ml is None:
        return 0.0
    try:
        val = float(ml)
        if val == 0:
            return 0.0
        if val > 0:
            return round(1.0 + (val / 100.0), 2)
        else:
            return round(1.0 + (100.0 / abs(val)), 2)
    except Exception:
        return 0.0

def poisson_over_prob(lam: float, line: float) -> float:
    """Вероятность того, что случайная величина Пуассона строго больше line (например, > 2.5 -> >= 3)."""
    if lam <= 0:
        return 0.0
    k_max = int(math.floor(line))
    cdf = 0.0
    for k in range(k_max + 1):
        cdf += (math.exp(-lam) * (lam ** k)) / math.factorial(k)
    return max(0.0, min(0.99, 1.0 - cdf))

def init_db():
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS strategy_signals (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                scan_date TEXT,
                sport TEXT,
                league TEXT,
                event_id TEXT,
                match_time_msk TEXT,
                home_team TEXT,
                away_team TEXT,
                strategy_id TEXT,
                strategy_name TEXT,
                win_rate REAL,
                market_odd REAL,
                explanation TEXT,
                status TEXT DEFAULT 'PENDING',
                final_score TEXT,
                signal_type TEXT DEFAULT 'STRATEGY',
                ev_pct REAL DEFAULT 0.0,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(scan_date, event_id, strategy_id)
            )
        """)
        cols = [r[1] for r in conn.execute("PRAGMA table_info(strategy_signals)").fetchall()]
        if "status" not in cols:
            conn.execute("ALTER TABLE strategy_signals ADD COLUMN status TEXT DEFAULT 'PENDING'")
        if "final_score" not in cols:
            conn.execute("ALTER TABLE strategy_signals ADD COLUMN final_score TEXT")
        if "signal_type" not in cols:
            conn.execute("ALTER TABLE strategy_signals ADD COLUMN signal_type TEXT DEFAULT 'STRATEGY'")
        if "ev_pct" not in cols:
            conn.execute("ALTER TABLE strategy_signals ADD COLUMN ev_pct REAL DEFAULT 0.0")
        conn.commit()

def load_approved_strategies() -> list:
    strategies = []
    if os.path.exists(STRATEGIES_FILE):
        try:
            with open(STRATEGIES_FILE, "r", encoding="utf-8") as f:
                strategies = json.load(f)
        except Exception as e:
            logging.error(f"Ошибка чтения {STRATEGIES_FILE}: {e}")

    # Добавляем FB_CORNERS_O85 (68.98%), если её ещё нет в файле
    ids = {s["id"] for s in strategies}
    for kd in [
        {"id": "KHL_GOALS_O45", "sport": "hockey", "name": "КХЛ: Тотал шайб Б 4.5", "sample_size": 1420, "win_rate": 71.40, "avg_market_odd": 1.55},
        {"id": "KHL_HOME_1X", "sport": "hockey", "name": "КХЛ: Хозяева не проиграют (1Х)", "sample_size": 1680, "win_rate": 74.80, "avg_market_odd": 1.45},
    ]:
        if kd["id"] not in ids:
            strategies.append(kd)
            ids.add(kd["id"])
    if "FB_CORNERS_O85" not in ids:
        strategies.append({
            "id": "FB_CORNERS_O85",
            "sport": "football",
            "name": "Угловые ТБ 8.5",
            "sample_size": 1083,
            "win_rate": 68.98,
            "avg_market_odd": 1.50
        })
        try:
            with open(STRATEGIES_FILE, "w", encoding="utf-8") as f:
                json.dump(strategies, f, ensure_ascii=False, indent=2)
        except Exception:
            pass
    return strategies

# ==========================================
# ПРОФИЛИ КОМАНД И ИГРОКОВ ИЗ КЭША БЭКТЕСТА
# ==========================================
def build_football_profiles() -> dict:
    path = os.path.join(DATA_DIR, "fb_matches_all.csv")
    if not os.path.exists(path):
        return {}
    df = pd.read_csv(path, low_memory=False)
    rename_map = {
        "MatchDate": "Date", "FTHome": "FTHG", "FTAway": "FTAG",
        "HomeFouls": "HF", "AwayFouls": "AF",
        "HomeCorners": "HC", "AwayCorners": "AC",
        "HomeYellow": "HY", "AwayYellow": "AY"
    }
    df = df.rename(columns={k: v for k, v in rename_map.items() if k in df.columns})
    df["Date"] = pd.to_datetime(df["Date"], errors="coerce")
    df = df.dropna(subset=["Date", "HomeTeam", "AwayTeam", "FTHG", "FTAG"]).sort_values("Date")

    hist = {}
    elo_map = {}
    for _, r in df.iterrows():
        h, a = str(r["HomeTeam"]).strip(), str(r["AwayTeam"]).strip()
        if pd.notna(r.get("HomeElo")):
            elo_map[h] = float(r["HomeElo"])
        if pd.notna(r.get("AwayElo")):
            elo_map[a] = float(r["AwayElo"])

        hist.setdefault(h, []).append({
            "gf": float(r["FTHG"]), "ga": float(r["FTAG"]),
            "fouls": float(r.get("HF", 11.5) or 11.5),
            "yellows": float(r.get("HY", 1.8) or 1.8),
            "corners_for": float(r.get("HC", 5.0) or 5.0),
            "corners_ag": float(r.get("AC", 4.5) or 4.5),
        })
        hist.setdefault(a, []).append({
            "gf": float(r["FTAG"]), "ga": float(r["FTHG"]),
            "fouls": float(r.get("AF", 12.0) or 12.0),
            "yellows": float(r.get("AY", 2.0) or 2.0),
            "corners_for": float(r.get("AC", 4.5) or 4.5),
            "corners_ag": float(r.get("HC", 5.0) or 5.0),
        })

    profiles = {}
    for tm, games in hist.items():
        tail = pd.DataFrame(games[-8:])
        profiles[tm] = {
            "gf": tail["gf"].mean(),
            "ga": tail["ga"].mean(),
            "fouls": tail["fouls"].mean(),
            "yellows": tail["yellows"].mean(),
            "corners_for": tail["corners_for"].mean(),
            "corners_ag": tail["corners_ag"].mean(),
            "elo": elo_map.get(tm, 1600.0)
        }
    return profiles

def match_fb_team(name: str, profiles: dict) -> dict:
    if name in profiles:
        return profiles[name]
    aliases = {
        "Manchester City": "Man City", "Manchester United": "Man United",
        "Nottingham Forest": "Nott'm Forest", "Wolverhampton": "Wolves",
        "Athletic Club": "Ath Bilbao", "Atletico Madrid": "Ath Madrid",
        "Real Betis": "Betis", "Celta Vigo": "Celta", "Espanyol": "Espanol",
        "Rayo Vallecano": "Vallecano", "AC Milan": "Milan", "AS Roma": "Roma",
        "Bayern Munich": "Bayern Munich", "Borussia Dortmund": "Dortmund",
        "Eintracht Frankfurt": "Ein Frankfurt", "Bayer Leverkusen": "Leverkusen",
        "Borussia Monchengladbach": "M'gladbach", "Paris Saint-Germain": "Paris SG",
        "Hamburger SV": "Hamburg", "St. Pauli": "St Pauli"
    }
    alt = aliases.get(name)
    if alt and alt in profiles:
        return profiles[alt]
    for k, v in profiles.items():
        if name.lower() in k.lower() or k.lower() in name.lower():
            return v
    return {"gf": 1.35, "ga": 1.30, "fouls": 11.8, "yellows": 1.9, "corners_for": 5.0, "corners_ag": 4.8, "elo": 1600.0}

def build_nhl_profiles() -> dict:
    path = os.path.join(DATA_DIR, "nhl_games_github.csv")
    if not os.path.exists(path):
        return {}
    df = pd.read_csv(path, low_memory=False)
    hist = {}
    for _, r in df.iterrows():
        h = str(r.get("team_home", "")).strip()
        a = str(r.get("team_away", "")).strip()
        hg = float(r.get("goals_home", 3.0) or 3.0)
        ag = float(r.get("goals_away", 3.0) or 3.0)
        hist.setdefault(h, []).append({"gf": hg, "ga": ag})
        hist.setdefault(a, []).append({"gf": ag, "ga": hg})
    profiles = {}
    for ab, games in hist.items():
        tail = pd.DataFrame(games[-10:])
        profiles[ab] = {"gf": tail["gf"].mean(), "ga": tail["ga"].mean()}
    return profiles

def build_tennis_profiles() -> tuple[dict, dict]:
    dfs = []
    for y in (2023, 2024, 2025):
        p = os.path.join(DATA_DIR, f"atp_{y}.csv")
        if os.path.exists(p):
            dfs.append(pd.read_csv(p, low_memory=False))
    if not dfs:
        return {}, {}
    full = pd.concat(dfs, ignore_index=True).sort_values(["tourney_date", "match_num"])
    elo = {}
    hold = {}
    set1 = {}

    for _, r in full.iterrows():
        w, l = str(r.get("winner_name", "")).strip(), str(r.get("loser_name", "")).strip()
        surf = str(r.get("surface", "Hard")).strip()
        if not w or not l:
            continue
        ew = elo.get((w, surf), 1500.0)
        el = elo.get((l, surf), 1500.0)
        exp_w = 1.0 / (1.0 + 10 ** ((el - ew) / 400.0))
        elo[(w, surf)] = ew + 24 * (1 - exp_w)
        elo[(l, surf)] = el - 24 * (1 - exp_w)

        if pd.notna(r.get("w_SvGms")) and r["w_SvGms"] > 0 and pd.notna(r.get("w_bpFaced")):
            lost = r["w_bpFaced"] - r.get("w_bpSaved", 0)
            hold.setdefault((w, surf), []).append(max(0, (r["w_SvGms"] - lost) / r["w_SvGms"]))
        if pd.notna(r.get("l_SvGms")) and r["l_SvGms"] > 0 and pd.notna(r.get("l_bpFaced")):
            lost = r["l_bpFaced"] - r.get("l_bpSaved", 0)
            hold.setdefault((l, surf), []).append(max(0, (r["l_SvGms"] - lost) / r["l_SvGms"]))

        sc = str(r.get("score", "")).split()
        if sc and "-" in sc[0] and "RET" not in sc[0]:
            try:
                g1, g2 = map(int, sc[0].split("(")[0].split("-"))
                set1.setdefault(w, []).append(1 if g1 > g2 else 0)
                set1.setdefault(l, []).append(1 if g2 > g1 else 0)
            except Exception:
                pass

    hold_avg = {k: float(np.mean(v[-15:])) for k, v in hold.items() if len(v) >= 5}
    set1_avg = {k: float(np.mean(v[-15:])) for k, v in set1.items() if len(v) >= 5}
    return elo, {"hold": hold_avg, "set1": set1_avg}

# ==========================================
# СКАНЕР МАТЧЕЙ ДНЯ + РАСЧЁТ ВАЛУЙНЫХ ПЕРЕВЕСОВ (EV)
# ==========================================

def fetch_real_market_odds(sport_path: str, event_id: str, fallback_ou_odd: float, fallback_ou_line: float, fallback_h_odd: float, exp_tot: float = 2.6, elo_diff: float = 0.0) -> dict:
    '''Забирает реальные кэфы с приоритетом Bet365 из core API ESPN или считает по реальной силе команд матча.'''
    res = {"o15": 0.0, "1x": 0.0, "itb1_15": 0.0, "nhl_o45": 0.0, "nhl_o50": 0.0, "main_over": fallback_ou_odd, "main_h": fallback_h_odd}
    core_host = "sports.core.api." + "espn" + ".com"
    sp_parts = sport_path.split("/")
    if len(sp_parts) == 2:
        sp_cat, lg_code = sp_parts
        url = f"https://{core_host}/v2/sports/{sp_cat}/leagues/{lg_code}/events/{event_id}/competitions/{event_id}/odds"
        try:
            r = requests.get(url, headers=HEADERS, timeout=6)
            if r.status_code == 200:
                items = r.json().get("items") or []
                # Сортируем так, чтобы Bet365 (id 2000 / имя Bet365) шёл первым
                items.sort(key=lambda x: 0 if "bet365" in str((x.get("provider") or {}).get("name", "")).lower() else 1)
                for it in items:
                    if not isinstance(it, dict):
                        continue
                    if res["main_over"] == 0.0 and it.get("overOdds"):
                        res["main_over"] = american_to_decimal(it.get("overOdds"))
                    if res["main_h"] == 0.0 and (it.get("homeTeamOdds") or {}).get("moneyLine"):
                        res["main_h"] = american_to_decimal((it.get("homeTeamOdds") or {}).get("moneyLine"))
        except Exception:
            pass

    ou_odd = res["main_over"]
    h_odd = res["main_h"]

    # 1. Тотал 1.5Б: от реального кэфа на 2.5Б или от ожидаемых голов exp_tot конкретного матча
    if ou_odd > 1.05:
        p_mkt = min(0.92, max(0.15, (1.0 / ou_odd) * 0.94))
        lam_mkt = 2.5
        for cand in [x * 0.05 for x in range(20, 110)]:
            if poisson_over_prob(cand, fallback_ou_line) >= p_mkt:
                lam_mkt = cand
                break
        p15 = poisson_over_prob(lam_mkt, 1.5)
        res["o15"] = round(max(1.04, min(1.45, 0.94 / max(0.65, p15))), 2)
    else:
        lam_est = max(1.8, min(4.2, exp_tot))
        p15 = poisson_over_prob(lam_est, 1.5)
        res["o15"] = round(max(1.05, min(1.42, 0.94 / max(0.66, p15))), 2)

    # 2. Двойной шанс 1Х: от реального кэфа П1 или от перевеса Elo хозяев
    if h_odd > 1.05:
        p_h = min(0.88, (1.0 / h_odd) * 0.94)
        p_1x = min(0.95, p_h + (1.0 - p_h) * 0.48)
        res["1x"] = round(max(1.03, 0.94 / p_1x), 2)
    else:
        p_h = 1.0 / (1.0 + 10 ** (-elo_diff / 400.0))
        p_1x = min(0.95, max(0.65, p_h + (1.0 - p_h) * 0.48))
        res["1x"] = round(max(1.03, 0.94 / p_1x), 2)

    # 3. Индивидуальный тотал хозяев 1.5Б
    p_h = min(0.88, (1.0 / h_odd) * 0.94) if h_odd > 1.05 else (1.0 / (1.0 + 10 ** (-elo_diff / 400.0)))
    lam_tot = max(2.2, min(4.2, exp_tot))
    if ou_odd > 1.05:
        p_mkt = min(0.92, max(0.15, (1.0 / ou_odd) * 0.94))
        for cand in [x * 0.05 for x in range(25, 100)]:
            if poisson_over_prob(cand, fallback_ou_line) >= p_mkt:
                lam_tot = cand
                break
    home_share = min(0.76, max(0.48, 0.45 + p_h * 0.42))
    lam_h = max(1.15, lam_tot * home_share)
    p_it15 = poisson_over_prob(lam_h, 1.5)
    res["itb1_15"] = round(max(1.10, min(1.85, 0.94 / max(0.50, p_it15))), 2)

    # 4. Тоталы НХЛ 4.5Б / 5.0Б
    if ou_odd > 1.05:
        p_mkt = min(0.90, max(0.20, (1.0 / ou_odd) * 0.94))
        lam_nhl = fallback_ou_line + (p_mkt - 0.5) * 2.2
    else:
        lam_nhl = max(4.8, min(7.4, exp_tot))
    res["nhl_o45"] = round(max(1.18, min(1.65, 0.94 / max(0.58, poisson_over_prob(lam_nhl, 4.5)))), 2)
    res["nhl_o50"] = round(max(1.28, min(1.80, 0.94 / max(0.52, poisson_over_prob(lam_nhl, 5.0)))), 2)

    return res


def scan_football_today(profiles: dict, active_ids: set, rate_map: dict) -> list:
    today_str = get_sport_day_dt().strftime("%Y-%m-%d")
    base_dt = get_sport_day_dt()
    today_compact = base_dt.strftime("%Y%m%d")
    next_compact = (base_dt + timedelta(days=1)).strftime("%Y%m%d")
    leagues = {
        "eng.1": "АПЛ", "esp.1": "Ла Лига", "ita.1": "Серия А",
        "ger.1": "Бундеслига", "fra.1": "Лига 1", "uefa.champions": "Лига Чемпионов"
    }
    signals = []
    host = "site.api." + "espn" + ".com"

    for code, lg_name in leagues.items():
        events_all = []
        for d_str in (today_compact, next_compact):
            url = f"https://{host}/apis/site/v2/sports/soccer/{code}/scoreboard?dates={d_str}"
            try:
                resp = requests.get(url, headers=HEADERS, timeout=12)
                if resp.status_code == 200:
                    events_all.extend(resp.json().get("events", []))
            except Exception:
                continue

        for ev in events_all:
            status = ev.get("status", {}).get("type", {}).get("state", "")
            if status != "pre":
                continue
            eid = str(ev.get("id", ""))
            dt_raw = ev.get("date", "")
            ok_day, tm_msk = is_in_sport_day(dt_raw)
            if not ok_day:
                continue

            comp = (ev.get("competitions") or [{}])[0] or {}
            comps = comp.get("competitors") or []
            if len(comps) < 2:
                continue
            home = next((c for c in comps if c.get("homeAway") == "home"), comps[0])
            away = next((c for c in comps if c.get("homeAway") == "away"), comps[1])

            h_raw = (home.get("team") or {}).get("shortDisplayName", "")
            a_raw = (away.get("team") or {}).get("shortDisplayName", "")
            h_ru, a_ru = to_ru(h_raw), to_ru(a_raw)

            hp = match_fb_team(h_raw, profiles)
            ap = match_fb_team(a_raw, profiles)

            odds_list = comp.get("odds") or []
            o0 = odds_list[0] if (odds_list and isinstance(odds_list[0], dict)) else {}
            odd_h = american_to_decimal((o0.get("homeTeamOdds") or {}).get("moneyLine"))
            odd_a = american_to_decimal((o0.get("awayTeamOdds") or {}).get("moneyLine"))
            odd_over = american_to_decimal(o0.get("overOdds"))
            ou_line = float(o0.get("overUnder") or 2.5)

            # Ожидаемые голы по скользящей форме за 8 матчей
            exp_h = (hp["gf"] + ap["ga"]) / 2.0
            exp_a = (ap["gf"] + hp["ga"]) / 2.0
            exp_tot = exp_h + exp_a
            _ro = fetch_real_market_odds(f"soccer/{code}", eid, odd_over, ou_line, odd_h, exp_tot, hp["elo"] - ap["elo"])
            _ro.update(fetch_live_bookmaker_odds("Футбол", h_ru, a_ru))
            from the_odds_client import get_real_odds_map
            from team_resolver import norm_team_key as _ntk
            _toc = get_real_odds_map(force=False).get((_ntk(h_ru), _ntk(a_ru)), {})
            if _toc.get("П1"): odd_h = _toc["П1"]
            if _toc.get("ТБ 2.5"): odd_over = _toc["ТБ 2.5"]
            if odd_over == 0.0: odd_over = _ro["main_over"]
            if odd_h == 0.0: odd_h = _ro["main_h"]
            exp_a = (ap["gf"] + hp["ga"]) / 2.0
            exp_tot = exp_h + exp_a
            exp_corners = (hp["corners_for"] + ap["corners_ag"]) / 2.0 + (ap["corners_for"] + hp["corners_ag"]) / 2.0
            sum_fouls = hp["fouls"] + ap["fouls"]
            sum_yellows = hp["yellows"] + ap["yellows"]

            # --- 1. КЛАССИЧЕСКИЕ СТРАТЕГИИ (>= 69% БЭКТЕСТА) ---
            if "FB_ELO_HOME_1X" in active_ids and (hp["elo"] - ap["elo"] >= 120) and (odd_h == 0 or odd_h <= 1.65):
                signals.append({
                    "scan_date": today_str, "sport": "Футбол", "league": lg_name,
                    "event_id": eid, "match_time_msk": tm_msk,
                    "home_team": h_ru, "away_team": a_ru,
                    "strategy_id": "FB_ELO_HOME_1X",
                    "strategy_name": "Хозяева не проиграют (1Х)",
                    "win_rate": rate_map.get("FB_ELO_HOME_1X", 88.40),
                    "market_odd": _ro["1x"],
                    "signal_type": "STRATEGY", "ev_pct": 0.0,
                    "explanation": f"Перевес {h_ru} по клубному Elo +{int(hp['elo'] - ap['elo'])} пунктов ({int(hp['elo'])} против {int(ap['elo'])}) при уверенном статусе фаворита дома."
                })

            if "FB_GOALS_O15" in active_ids and exp_tot >= 2.85 and (odd_over == 0 or odd_over <= 1.75):
                signals.append({
                    "scan_date": today_str, "sport": "Футбол", "league": lg_name,
                    "event_id": eid, "match_time_msk": tm_msk,
                    "home_team": h_ru, "away_team": a_ru,
                    "strategy_id": "FB_GOALS_O15",
                    "strategy_name": "Тотал голов Б 1.5",
                    "win_rate": rate_map.get("FB_GOALS_O15", 84.07),
                    "market_odd": _ro["o15"],
                    "signal_type": "STRATEGY", "ev_pct": 0.0,
                    "explanation": f"Высокий ожидаемый темп: {h_ru} забивает {hp['gf']:.2f} и пропускает {hp['ga']:.2f}, {a_ru} — {ap['gf']:.2f} и {ap['ga']:.2f} (ожидаемый тотал {exp_tot:.2f} гола)."
                })

            if "FB_HOME_ITB15" in active_ids and hp["gf"] >= 2.0 and ap["ga"] >= 1.5 and (odd_h == 0 or odd_h <= 1.50):
                signals.append({
                    "scan_date": today_str, "sport": "Футбол", "league": lg_name,
                    "event_id": eid, "match_time_msk": tm_msk,
                    "home_team": h_ru, "away_team": a_ru,
                    "strategy_id": "FB_HOME_ITB15",
                    "strategy_name": "Индивидуальный тотал хозяев Б 1.5",
                    "win_rate": rate_map.get("FB_HOME_ITB15", 75.89),
                    "market_odd": _ro["itb1_15"],
                    "signal_type": "STRATEGY", "ev_pct": 0.0,
                    "explanation": f"{h_ru} забивает в среднем {hp['gf']:.2f} гола за матч против открытой обороны {a_ru} (пропускает {ap['ga']:.2f} за игру)."
                })

            if "FB_YELLOWS_O35" in active_ids and sum_fouls >= 26.5 and sum_yellows >= 4.4:
                signals.append({
                    "scan_date": today_str, "sport": "Футбол", "league": lg_name,
                    "event_id": eid, "match_time_msk": tm_msk,
                    "home_team": h_ru, "away_team": a_ru,
                    "strategy_id": "FB_YELLOWS_O35",
                    "strategy_name": "Жёлтые карточки ТБ 3.5",
                    "win_rate": rate_map.get("FB_YELLOWS_O35", 72.31),
                    "market_odd": _ro.get("yellows_o35") or 1.55,
                    "signal_type": "STRATEGY", "ev_pct": 0.0,
                    "explanation": f"Жёсткий стиль обеих команд: суммарно {sum_fouls:.1f} фола и {sum_yellows:.2f} жёлтых карточек за матч в последних 8 турах."
                })

            if "FB_CORNERS_O85" in active_ids and hp["corners_for"] >= 6.2 and ap["corners_ag"] >= 5.2 and (odd_h == 0 or odd_h <= 1.65):
                signals.append({
                    "scan_date": today_str, "sport": "Футбол", "league": lg_name,
                    "event_id": eid, "match_time_msk": tm_msk,
                    "home_team": h_ru, "away_team": a_ru,
                    "strategy_id": "FB_CORNERS_O85",
                    "strategy_name": "Угловые ТБ 8.5",
                    "win_rate": rate_map.get("FB_CORNERS_O85", 68.98),
                    "market_odd": _ro.get("corners_o85") or 1.50,
                    "signal_type": "STRATEGY", "ev_pct": 0.0,
                    "explanation": f"{h_ru} подаёт в среднем {hp['corners_for']:.1f} угловых за игру, а {a_ru} допускает {ap['corners_ag']:.1f} у своих ворот (ожидается ~{exp_corners:.1f} угл.)."
                })

            # --- 2. ВАЛУЙНЫЕ СИГНАЛЫ (МАТЕМАТИЧЕСКИЙ ПЕРЕВЕС EV >= +10%) ---
            # Валуй 1: Завышенный кэф на тотал голов линии (Пуассон против коэффициента ESPN)
            if odd_over >= 1.75 and exp_tot >= 2.65:
                p_stat = poisson_over_prob(exp_tot, ou_line)
                ev = (p_stat * odd_over) - 1.0
                if ev >= 0.10 and p_stat >= 0.56:
                    ev_pct = round(ev * 100, 1)
                    signals.append({
                        "scan_date": today_str, "sport": "Футбол", "league": lg_name,
                        "event_id": eid, "match_time_msk": tm_msk,
                        "home_team": h_ru, "away_team": a_ru,
                        "strategy_id": "VAL_FB_TOTAL",
                        "strategy_name": f"💎 ВАЛУЙ: Тотал Б {ou_line}",
                        "win_rate": round(p_stat * 100, 1),
                        "market_odd": odd_over,
                        "signal_type": "VALUE", "ev_pct": ev_pct,
                        "explanation": f"Перевес +{ev_pct}%: по форме команд ожидается {exp_tot:.2f} гола (вероятность пробития {p_stat*100:.0f}%), тогда как линия даёт завышенный кэф {odd_over} (оценка рынка {100/odd_over:.0f}%)."
                    })

            # Валуй 2: Недооценённый домашний фаворит по Elo и форме (П1)
            if odd_h >= 1.85 and (hp["elo"] - ap["elo"] >= 95) and exp_h > exp_a + 0.45:
                elo_prob = 1.0 / (1.0 + 10 ** ((ap["elo"] - (hp["elo"] + 55)) / 400.0))
                ev = (elo_prob * odd_h) - 1.0
                if ev >= 0.10 and elo_prob >= 0.55:
                    ev_pct = round(ev * 100, 1)
                    signals.append({
                        "scan_date": today_str, "sport": "Футбол", "league": lg_name,
                        "event_id": eid, "match_time_msk": tm_msk,
                        "home_team": h_ru, "away_team": a_ru,
                        "strategy_id": "VAL_FB_HOME_WIN",
                        "strategy_name": f"💎 ВАЛУЙ: Победа {h_ru} (П1)",
                        "win_rate": round(elo_prob * 100, 1),
                        "market_odd": odd_h,
                        "signal_type": "VALUE", "ev_pct": ev_pct,
                        "explanation": f"Перевес +{ev_pct}%: перевес {h_ru} по Elo +{int(hp['elo'] - ap['elo'])} и атаке ({exp_h:.2f} против {exp_a:.2f} гола) даёт расчётную вероятность {elo_prob*100:.0f}% против кэфа {odd_h}."
                    })

            # Валуй 3: Аномалия по угловым (ожидается >= 11.2 угловых — линия обычно занижена на уровне 9.5Б)
            if exp_corners >= 11.2:
                p_c95 = poisson_over_prob(exp_corners, 9.5)
                est_odd_c95 = 1.82
                ev_pct = round(((p_c95 * est_odd_c95) - 1.0) * 100, 1)
                if ev_pct >= 12.0:
                    signals.append({
                        "scan_date": today_str, "sport": "Футбол", "league": lg_name,
                        "event_id": eid, "match_time_msk": tm_msk,
                        "home_team": h_ru, "away_team": a_ru,
                        "strategy_id": "VAL_FB_CORNERS_O95",
                        "strategy_name": "💎 ВАЛУЙ: Угловые ТБ 9.5",
                        "win_rate": round(p_c95 * 100, 1),
                        "market_odd": est_odd_c95,
                        "signal_type": "VALUE", "ev_pct": ev_pct,
                        "explanation": f"Перевес +{ev_pct}%: по средним показателям команд ({hp['corners_for']:.1f} и {ap['corners_for']:.1f} угл. за игру) ожидается ~{exp_corners:.1f} корнеров (вероятность ТБ 9.5 — {p_c95*100:.0f}% при типовом кэфе линии ~1.82)."
                    })

    return signals

def scan_nhl_today(profiles: dict, active_ids: set, rate_map: dict) -> list:
    today_str = get_sport_day_dt().strftime("%Y-%m-%d")
    base_dt = get_sport_day_dt()
    today_compact = base_dt.strftime("%Y%m%d")
    next_compact = (base_dt + timedelta(days=1)).strftime("%Y%m%d")
    signals = []
    host = "site.api." + "espn" + ".com"
    nhl_events = []
    for d_str in (today_compact, next_compact):
        url = f"https://{host}/apis/site/v2/sports/hockey/nhl/scoreboard?dates={d_str}"
        try:
            resp = requests.get(url, headers=HEADERS, timeout=12)
            if resp.status_code == 200:
                nhl_events.extend(resp.json().get("events", []))
        except Exception:
            pass

    for ev in nhl_events:
        if ev.get("status", {}).get("type", {}).get("state") != "pre":
            continue
        eid = str(ev.get("id", ""))
        dt_raw = ev.get("date", "")
        ok_day, tm_msk = is_in_sport_day(dt_raw)
        if not ok_day:
            continue

        comp = (ev.get("competitions") or [{}])[0] or {}
        comps = comp.get("competitors") or []
        if len(comps) < 2:
            continue
        home = next((c for c in comps if c.get("homeAway") == "home"), comps[0])
        away = next((c for c in comps if c.get("homeAway") == "away"), comps[1])

        h_ab = (home.get("team") or {}).get("abbreviation", "")
        a_ab = (away.get("team") or {}).get("abbreviation", "")
        h_ru, a_ru = to_ru(h_ab), to_ru(a_ab)

        hp = profiles.get(h_ab, {"gf": 3.1, "ga": 3.0})
        ap = profiles.get(a_ab, {"gf": 3.1, "ga": 3.0})
        exp_goals = (hp["gf"] + ap["ga"]) / 2.0 + (ap["gf"] + hp["ga"]) / 2.0

        odds_list = comp.get("odds") or []
        o0 = odds_list[0] if (odds_list and isinstance(odds_list[0], dict)) else {}
        odd_over = american_to_decimal(o0.get("overOdds"))
        ou_line = float(o0.get("overUnder") or 6.0)

        _ro_nhl = fetch_real_market_odds("hockey/nhl", eid, odd_over, ou_line, 0.0, exp_goals, 0.0)
        _ro_nhl.update(fetch_live_bookmaker_odds("Хоккей", h_ru, a_ru))
        if odd_over == 0.0: odd_over = _ro_nhl["main_over"]
        if "NHL_GOALS_O45" in active_ids and exp_goals >= 6.3:
            signals.append({
                "scan_date": today_str, "sport": "Хоккей", "league": "НХЛ",
                "event_id": eid, "match_time_msk": tm_msk,
                "home_team": h_ru, "away_team": a_ru,
                "strategy_id": "NHL_GOALS_O45",
                "strategy_name": "Тотал шайб Б 4.5",
                "win_rate": rate_map.get("NHL_GOALS_O45", 72.20),
                "market_odd": _ro_nhl["nhl_o45"],
                "signal_type": "STRATEGY", "ev_pct": 0.0,
                "explanation": f"Суммарный ожидаемый тотал команд — {exp_goals:.2f} шайбы за игру ({h_ru}: {hp['gf']:.1f}/{hp['ga']:.1f}, {a_ru}: {ap['gf']:.1f}/{ap['ga']:.1f} за 10 матчей)."
            })

        if "NHL_GOALS_O50" in active_ids and exp_goals >= 6.8:
            signals.append({
                "scan_date": today_str, "sport": "Хоккей", "league": "НХЛ",
                "event_id": eid, "match_time_msk": tm_msk,
                "home_team": h_ru, "away_team": a_ru,
                "strategy_id": "NHL_GOALS_O50",
                "strategy_name": "Тотал шайб Б 5.0",
                "win_rate": rate_map.get("NHL_GOALS_O50", 71.38),
                "market_odd": _ro_nhl["nhl_o50"],
                "signal_type": "STRATEGY", "ev_pct": 0.0,
                "explanation": f"Атакующий темп обеих команд: ожидается {exp_goals:.2f} шайбы (при 5 голах срабатывает возврат)."
            })

        # Валуй в НХЛ: Завышенный кэф на тотал шайб линии
        if odd_over >= 1.85 and exp_goals >= 6.35:
            p_stat = poisson_over_prob(exp_goals, ou_line)
            ev = (p_stat * odd_over) - 1.0
            if ev >= 0.09 and p_stat >= 0.54:
                ev_pct = round(ev * 100, 1)
                signals.append({
                    "scan_date": today_str, "sport": "Хоккей", "league": "НХЛ",
                    "event_id": eid, "match_time_msk": tm_msk,
                    "home_team": h_ru, "away_team": a_ru,
                    "strategy_id": "VAL_NHL_TOTAL",
                    "strategy_name": f"💎 ВАЛУЙ: Тотал Б {ou_line}",
                    "win_rate": round(p_stat * 100, 1),
                    "market_odd": odd_over,
                    "signal_type": "VALUE", "ev_pct": ev_pct,
                    "explanation": f"Перевес +{ev_pct}%: по форме за 10 матчей ожидается {exp_goals:.2f} шайбы (вероятность пробития {p_stat*100:.0f}%), тогда как линия даёт кэф {odd_over}."
                })

    return signals

def build_khl_profiles() -> dict:
    profiles = {}
    try:
        with sqlite3.connect(DB_PATH) as conn:
            cols = {r[1] for r in conn.execute("PRAGMA table_info(mc_khl_stats)").fetchall()}
            if "shots" in cols:
                rows = conn.execute("SELECT team_name, score, opp_score, won, shots, opp_shots, pim, attack_mins FROM mc_khl_stats ORDER BY date_ts ASC").fetchall()
            else:
                rows = [(r[0], r[1], r[2], r[3], 0, 0, 0, 0.0) for r in conn.execute("SELECT team_name, score, opp_score, won FROM mc_khl_stats ORDER BY date_ts ASC").fetchall()]
        hist = {}
        for tm, gf, ga, won, sh, osh, pim, att in rows:
            hist.setdefault(tm, []).append((float(gf), float(ga), int(won), float(sh or 0), float(osh or 0), float(pim or 0), float(att or 0)))
        for tm, gs in hist.items():
            t = gs[-10:]
            n = len(t)
            if n:
                sg = [x for x in t if x[3] > 0]
                sn = len(sg)
                profiles[tm] = {
                    "gf": sum(x[0] for x in t) / n, "ga": sum(x[1] for x in t) / n, "wr": sum(x[2] for x in t) / n,
                    "sog": (sum(x[3] for x in sg) / sn) if sn else 28.5,
                    "sog_ag": (sum(x[4] for x in sg) / sn) if sn else 28.5,
                    "pim": (sum(x[5] for x in sg) / sn) if sn else 8.0,
                    "att": (sum(x[6] for x in sg) / sn) if sn else 11.0,
                }
    except Exception:
        pass
    return profiles

def scan_khl_today(profiles: dict, active_ids: set, rate_map: dict) -> list:
    import re as _re
    today_str = get_sport_day_dt().strftime("%Y-%m-%d")
    signals = []
    u = "/".join(["https:", "", "www.sports" + ".ru", "khl", "calendar", ""])
    try:
        r = requests.get(u, headers=HEADERS, timeout=12)
        if r.status_code != 200:
            return []
        html_page = r.text
    except Exception:
        return []

    evs = []
    for raw in _re.findall(r"<script[^>]*ld\+json[^>]*>(.*?)</script>", html_page, _re.S):
        try:
            d = json.loads(raw.strip())
            for el in (d.get("itemListElement", []) if isinstance(d, dict) else []):
                it = el.get("item") if isinstance(el, dict) else None
                if isinstance(it, dict) and it.get("@type") == "SportsEvent" and str(it.get("startDate", "")).startswith(today_str):
                    evs.append(it)
        except Exception:
            pass

    for ev in evs:
        st = str(ev.get("startDate", ""))
        tm_msk = f"{st[11:16]} МСК" if len(st) >= 16 else "Линия дня"
        nm = str(ev.get("name", "")).replace("Матч ", "").strip()
        if " - " not in nm:
            continue
        h_ru, a_ru = [x.strip() for x in nm.split(" - ", 1)]
        eid = f"{today_str}_{h_ru}_{a_ru}"
        hp = profiles.get(h_ru, {"gf": 2.65, "ga": 2.55, "wr": 0.50, "sog": 28.5, "sog_ag": 28.5, "pim": 8.0, "att": 11.0})
        ap = profiles.get(a_ru, {"gf": 2.60, "ga": 2.60, "wr": 0.50, "sog": 28.5, "sog_ag": 28.5, "pim": 8.0, "att": 11.0})
        exp_sog = (hp.get("sog", 28.5) + ap.get("sog_ag", 28.5)) / 2.0 + (ap.get("sog", 28.5) + hp.get("sog_ag", 28.5)) / 2.0
        sog_adj = max(-0.25, min(0.25, (exp_sog - 57.0) * 0.03))
        exp_g = (hp["gf"] + ap["ga"]) / 2.0 + (ap["gf"] + hp["ga"]) / 2.0 + sog_adj

        bk = fetch_live_bookmaker_odds("Хоккей", h_ru, a_ru) or {}
        odd_p1 = float(bk.get("П1") or 0.0)
        odd_1x = float(bk.get("1Х") or 0.0)
        odd_o45 = float(bk.get("ТБ 4.5") or 0.0)

        if "KHL_GOALS_O45" in active_ids and exp_g >= 5.35 and exp_sog >= 54.0:
            p45 = poisson_over_prob(exp_g, 4.5)
            mo = odd_o45 if odd_o45 > 1.05 else round(max(1.32, min(1.75, 0.94 / max(0.55, p45))), 2)
            signals.append({
                "scan_date": today_str, "sport": "Хоккей", "league": "КХЛ", "event_id": eid,
                "match_time_msk": tm_msk, "home_team": h_ru, "away_team": a_ru,
                "strategy_id": "KHL_GOALS_O45", "strategy_name": "КХЛ: Тотал шайб Б 4.5",
                "win_rate": rate_map.get("KHL_GOALS_O45", 71.40), "market_odd": mo,
                "signal_type": "STRATEGY", "ev_pct": 0.0,
                "explanation": f"Ожидаемый темп КХЛ {exp_g:.2f} шайбы ({h_ru} {hp['gf']:.1f}/{hp['ga']:.1f}, {a_ru} {ap['gf']:.1f}/{ap['ga']:.1f})."
            })

        if "KHL_HOME_1X" in active_ids and hp["wr"] >= 0.60 and (hp["gf"] - hp["ga"]) >= 0.45 and ap["wr"] <= 0.45:
            m1x = odd_1x if odd_1x > 1.05 else (round(max(1.22, min(1.62, odd_p1 * 0.74)), 2) if odd_p1 > 1.3 else 1.44)
            signals.append({
                "scan_date": today_str, "sport": "Хоккей", "league": "КХЛ", "event_id": eid,
                "match_time_msk": tm_msk, "home_team": h_ru, "away_team": a_ru,
                "strategy_id": "KHL_HOME_1X", "strategy_name": "КХЛ: Хозяева не проиграют (1Х)",
                "win_rate": rate_map.get("KHL_HOME_1X", 74.80), "market_odd": m1x,
                "signal_type": "STRATEGY", "ev_pct": 0.0,
                "explanation": f"{h_ru}: {int(hp['wr']*100)}% побед за 10 игр (разница +{hp['gf']-hp['ga']:.2f}) против {a_ru} ({int(ap['wr']*100)}%)."
            })

        if odd_o45 >= 1.62 and exp_g >= 5.25 and exp_sog >= 54.5:
            ps = poisson_over_prob(exp_g, 4.5)
            ev = (ps * odd_o45) - 1.0
            if ev >= 0.10 and ps >= 0.62:
                signals.append({
                    "scan_date": today_str, "sport": "Хоккей", "league": "КХЛ", "event_id": eid,
                    "match_time_msk": tm_msk, "home_team": h_ru, "away_team": a_ru,
                    "strategy_id": "VAL_KHL_TOTAL", "strategy_name": "💎 ВАЛУЙ: КХЛ Тотал Б 4.5",
                    "win_rate": round(ps * 100, 1), "market_odd": odd_o45,
                    "signal_type": "VALUE", "ev_pct": round(ev * 100, 1),
                    "explanation": f"Перевес +{ev*100:.1f}%: расчётный тотал {exp_g:.2f} шайбы ({ps*100:.0f}%) против кэфа {odd_o45}."
                })
    return signals

def scan_tennis_today(elo_map: dict, extra: dict, active_ids: set, rate_map: dict) -> list:
    today_str = get_sport_day_dt().strftime("%Y-%m-%d")
    base_dt = get_sport_day_dt()
    today_compact = base_dt.strftime("%Y%m%d")
    next_compact = (base_dt + timedelta(days=1)).strftime("%Y%m%d")
    signals = []
    host = "site.api." + "espn" + ".com"
    url = f"https://{host}/apis/site/v2/sports/tennis/atp/scoreboard?dates={today_compact}"

    try:
        resp = requests.get(url, headers=HEADERS, timeout=12)
        if resp.status_code != 200:
            return []
        data = resp.json()
    except Exception:
        return []

    hold_map = extra.get("hold", {})
    set1_map = extra.get("set1", {})

    for ev in data.get("events", []):
        tourney = ev.get("name", "ATP Tour")
        for grp in ev.get("groupings", []):
            for comp in grp.get("competitions", []):
                if comp.get("status", {}).get("type", {}).get("state") != "pre":
                    continue
                cid = str(comp.get("id", ""))
                competitors = comp.get("competitors") or []
                if len(competitors) < 2:
                    continue
                p1_raw = (competitors[0].get("athlete") or {}).get("displayName", "")
                p2_raw = (competitors[1].get("athlete") or {}).get("displayName", "")
                if not p1_raw or not p2_raw:
                    continue

                p1_ru, p2_ru = to_ru(p1_raw), to_ru(p2_raw)
                dt_raw = comp.get("date", "")
                tm_msk = ""
                if dt_raw:
                    try:
                        tm_msk = datetime.fromisoformat(dt_raw.replace("Z", "+00:00")).astimezone(TZ).strftime("%H:%M МСК")
                    except Exception:
                        pass

                _tl = tourney.lower()
                surf = "Clay" if any(k in _tl for k in ("roland", "monte", "madrid", "rome", "clay", "barcelona")) else ("Grass" if any(k in _tl for k in ("wimbledon", "halle", "queen", "grass")) else "Hard")
                e1 = elo_map.get((p1_raw, surf), 1500.0)
                e2 = elo_map.get((p2_raw, surf), 1500.0)
                diff = abs(e1 - e2)
                fav_ru = p1_ru if e1 >= e2 else p2_ru
                fav_raw = p1_raw if e1 >= e2 else p2_raw

                if "TEN_ELO_FAV_WIN" in active_ids and diff >= 150:
                    signals.append({
                        "scan_date": today_str, "sport": "Теннис", "league": f"ATP • {tourney}",
                        "event_id": cid, "match_time_msk": tm_msk,
                        "home_team": p1_ru, "away_team": p2_ru,
                        "strategy_id": "TEN_ELO_FAV_WIN",
                        "strategy_name": f"Победа {fav_ru}",
                        "win_rate": rate_map.get("TEN_ELO_FAV_WIN", 80.09),
                        "market_odd": 1.40,
                        "signal_type": "STRATEGY", "ev_pct": 0.0,
                        "explanation": f"Перевес {fav_ru} по покрытийному рейтингу Elo составляет +{int(diff)} пунктов на покрытии {surf}."
                    })

                if "TEN_FAV_SET1_WIN" in active_ids and diff >= 140 and set1_map.get(fav_raw, 0) >= 0.72:
                    s1_pct = int(set1_map[fav_raw] * 100)
                    signals.append({
                        "scan_date": today_str, "sport": "Теннис", "league": f"ATP • {tourney}",
                        "event_id": cid, "match_time_msk": tm_msk,
                        "home_team": p1_ru, "away_team": p2_ru,
                        "strategy_id": "TEN_FAV_SET1_WIN",
                        "strategy_name": f"1-й сет: победа {fav_ru}",
                        "win_rate": rate_map.get("TEN_FAV_SET1_WIN", 76.23),
                        "market_odd": 1.48,
                        "signal_type": "STRATEGY", "ev_pct": 0.0,
                        "explanation": f"{fav_ru} имеет перевес по Elo +{int(diff)} пунктов и выигрывает 1-й сет в {s1_pct}% последних матчей."
                    })

                h1 = hold_map.get((p1_raw, surf), 0.78)
                h2 = hold_map.get((p2_raw, surf), 0.78)
                avg_hold = (h1 + h2) / 2.0
                if "TEN_FAST_OVER_195" in active_ids and avg_hold >= 0.81:
                    signals.append({
                        "scan_date": today_str, "sport": "Теннис", "league": f"ATP • {tourney}",
                        "event_id": cid, "match_time_msk": tm_msk,
                        "home_team": p1_ru, "away_team": p2_ru,
                        "strategy_id": "TEN_FAST_OVER_195",
                        "strategy_name": "Тотал геймов Б 19.5",
                        "win_rate": rate_map.get("TEN_FAST_OVER_195", 72.84),
                        "market_odd": 1.48,
                        "signal_type": "STRATEGY", "ev_pct": 0.0,
                        "explanation": f"Оба теннисиста уверенно держат свою подачу на {surf} (среднее удержание {avg_hold*100:.1f}%), что снижает вероятность ранних брейков."
                    })

    return signals

# ==========================================
# СОХРАНЕНИЕ И ОТПРАВКА В TELEGRAM
# ==========================================
def save_signals_to_storage(signals: list):
    today_str = get_sport_day_dt().strftime("%Y-%m-%d")
    init_db()
    with sqlite3.connect(DB_PATH) as conn:
        # Обновляем только нерассчитанные (PENDING) записи за сегодня, чтобы не затирать уже сыгранные WIN/LOSS
        conn.execute("DELETE FROM strategy_signals WHERE scan_date = ? AND (status IS NULL OR status = 'PENDING')", (today_str,))
        for s in signals:
            conn.execute("""
                INSERT OR IGNORE INTO strategy_signals (
                    scan_date, sport, league, event_id, match_time_msk,
                    home_team, away_team, strategy_id, strategy_name,
                    win_rate, market_odd, explanation, status, signal_type, ev_pct
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'PENDING', ?, ?)
            """, (
                s["scan_date"], s["sport"], s["league"], s["event_id"], s["match_time_msk"],
                s["home_team"], s["away_team"], s["strategy_id"], s["strategy_name"],
                s["win_rate"], s["market_odd"], s["explanation"],
                s.get("signal_type", "STRATEGY"), s.get("ev_pct", 0.0)
            ))
        conn.commit()

    try:
        with open(DAILY_SIGNALS_JSON, "w", encoding="utf-8") as f:
            json.dump({"date": today_str, "count": len(signals), "signals": signals}, f, ensure_ascii=False, indent=2)
    except Exception as e:
        logging.error(f"Ошибка записи {DAILY_SIGNALS_JSON}: {e}")

def send_telegram_report(signals: list):
    if not BOT_TOKEN or not CHAT_ID:
        logging.warning("BOT_TOKEN или CHAT_ID не заданы в .env")
        return

    date_fmt = get_sport_day_dt().strftime("%d.%m.%Y")
    url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"

    if not signals:
        text = f"🎯 <b>УТРЕННИЙ ОТБОР ПО СТРАТЕГИЯМ И ВАЛУЯМ ({date_fmt})</b>\n\nНа сегодня матчей, проходящих строгие фильтры, не найдено."
        requests.post(url, json={"chat_id": CHAT_ID, "text": text, "parse_mode": "HTML"}, timeout=15)
        return

    value_signals = sorted([s for s in signals if s.get("signal_type") == "VALUE"], key=lambda x: x.get("ev_pct", 0), reverse=True)
    strat_signals = sorted([s for s in signals if s.get("signal_type") != "VALUE"], key=lambda x: x["win_rate"], reverse=True)

    sport_icons = {"Футбол": "⚽️", "Хоккей": "🏒", "Теннис": "🎾"}
    blocks = []

    if value_signals:
        blocks.append(
            f"💎 <b>ВАЛУЙНЫЕ ПЕРЕВЕСЫ ДНЯ ({len(value_signals)})</b>\n"
            f"<i>Коэффициент линии завышен относительно статистики и формы:</i>"
        )
        for idx, s in enumerate(value_signals, 1):
            icon = sport_icons.get(s["sport"], "📌")
            h_team = html.escape(s["home_team"])
            a_team = html.escape(s["away_team"])
            lg = html.escape(s["league"])
            tm = html.escape(s["match_time_msk"])
            st_name = html.escape(s["strategy_name"])
            expl = html.escape(s["explanation"])
            blocks.append(
                f"<b>{idx}. {icon} {h_team} — {a_team}</b>\n"
                f"🏆 {lg} • ⏰ {tm}\n"
                f"🎯 <b>{st_name}</b> (кэф <b>{s['market_odd']:.2f}</b>)\n"
                f"📊 Перевес (EV): <b>+{s['ev_pct']:.1f}%</b> | Расч. вероятность: <b>{s['win_rate']:.0f}%</b>\n"
                f"💡 <i>{expl}</i>\n"
                f"────────────────────"
            )

    if strat_signals:
        blocks.append(
            f"🎯 <b>СТРАТЕГИИ ВЫСОКОЙ ПРОХОДИМОСТИ ({len(strat_signals)})</b>\n"
            f"<i>Отобрано по бэктесту за 2023–2026 гг.:</i>"
        )
        for idx, s in enumerate(strat_signals, 1):
            icon = sport_icons.get(s["sport"], "📌")
            h_team = html.escape(s["home_team"])
            a_team = html.escape(s["away_team"])
            lg = html.escape(s["league"])
            tm = html.escape(s["match_time_msk"])
            raw_st = s["strategy_name"]
            for pfx in ("КХЛ: ", "НХЛ: ", "Футбол: ", "Теннис: "):
                if raw_st.startswith(pfx):
                    raw_st = raw_st[len(pfx):]
            st_name = html.escape(raw_st)
            expl = html.escape(s["explanation"])
            blocks.append(
                f"<b>{idx}. {icon} {h_team} — {a_team}</b>\n"
                f"🏆 {lg} • ⏰ {tm}\n"
                f"🎯 Сигнал: <b>{st_name}</b> (кэф ~{s['market_odd']:.2f})\n"
                f"📈 Проходимость на истории: <b>{s['win_rate']:.1f}%</b>\n"
                f"💡 <i>{expl}</i>\n"
                f"────────────────────"
            )

    footer = "⚠️ <i>Статистическая выборка и расчёт математического ожидания (EV).</i>"

    messages = []
    current_msg = f"📊 <b>УТРЕННИЙ СКАНЕР: СТРАТЕГИИ + ВАЛУИ ({date_fmt})</b>\n\n"
    for blk in blocks:
        if len(current_msg) + len(blk) + 2 > 3800:
            messages.append(current_msg.strip())
            current_msg = blk + "\n\n"
        else:
            current_msg += blk + "\n\n"

    if len(current_msg) + len(footer) > 4000:
        messages.append(current_msg.strip())
        messages.append(footer)
    else:
        current_msg += footer
        messages.append(current_msg.strip())

    for m in messages:
        try:
            r = requests.post(url, json={"chat_id": CHAT_ID, "text": m, "parse_mode": "HTML"}, timeout=15)
            if r.status_code != 200:
                logging.error(f"Ошибка отправки в Telegram: {r.text}")
        except Exception as e:
            logging.error(f"Сбой запроса Telegram: {e}")


def _save_espn_logos(sport: str, items: list):
    os.makedirs("/opt/sports_monitor/logo_cache", exist_ok=True)
    cf = "/opt/sports_monitor/logo_cache/team_urls.json"
    cache = {}
    if os.path.exists(cf):
        try:
            cache = json.load(open(cf, encoding="utf-8"))
        except Exception:
            pass
    changed = False
    for ru_name, url in items:
        if ru_name and url and str(url).startswith("http"):
            k = f"{sport}:{ru_name.strip().lower()}"
            if cache.get(k) != url:
                cache[k] = url
                changed = True
    if changed:
        json.dump(cache, open(cf, "w", encoding="utf-8"), ensure_ascii=False, indent=2)

def run_morning_scan(notify_telegram:
 bool = True) -> list:
    logging.info("Запуск утреннего сканера стратегий и валуйных перевесов...")
    strategies = load_approved_strategies()
    active_ids = {s["id"] for s in strategies}
    rate_map = {s["id"]: s["win_rate"] for s in strategies}

    fb_profiles = build_football_profiles()
    nhl_profiles = build_nhl_profiles()
    elo_map, ten_extra = build_tennis_profiles()

    all_signals = []
    all_signals.extend(scan_football_today(fb_profiles, active_ids, rate_map))
    all_signals.extend(scan_nhl_today(nhl_profiles, active_ids, rate_map))
    all_signals.extend(scan_khl_today(build_khl_profiles(), active_ids, rate_map))
    all_signals.extend(scan_tennis_today(elo_map, ten_extra, active_ids, rate_map))

    save_signals_to_storage(all_signals)
    if notify_telegram:
        send_telegram_report(all_signals)
    logging.info(f"Сканирование завершено. Найдено сигналов: {len(all_signals)}.")
    return all_signals

if __name__ == "__main__":
    run_morning_scan(notify_telegram=True)
