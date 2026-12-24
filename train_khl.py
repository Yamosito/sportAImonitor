import os
import re
import html
import time
import logging
import requests
import pandas as pd
from catboost import CatBoostClassifier
from sklearn.model_selection import train_test_split
from sklearn.metrics import log_loss, roc_auc_score

logging.basicConfig(level=logging.INFO, format="%(asctime)s [KHL-ML] %(message)s")
MODELS_DIR = "/opt/sports_monitor/models"
os.makedirs(MODELS_DIR, exist_ok=True)

KHL_CLUBS = {
    "Авангард": "avangard",
    "Автомобилист": "avtomobilist",
    "Адмирал": "admiral",
    "Ак Барс": "ak-bars",
    "Амур": "amur",
    "Барыс": "barys",
    "Динамо Минск": "dynamo-minsk",
    "Динамо Москва": "dinamo",
    "Лада": "lada",
    "Локомотив": "lokomotiv-yaroslavl",
    "Металлург Мг": "metallurg-magnitogorsk",
    "Нефтехимик": "neftekhimik",
    "Салават Юлаев": "salavat",
    "Северсталь": "severstal",
    "Сибирь": "sibir",
    "СКА": "ska",
    "Сочи": "sochi",
    "Спартак": "spartak",
    "Торпедо": "torpedo-nn",
    "Трактор": "traktor",
    "ЦСКА": "cska",
    "Шанхай Дрэгонс": "shanghai-dragons",
}

_SB_CAL_CACHE = {"ts": 0.0, "games": []}

def _load_sportbox_khl_calendar() -> list[dict]:
    import time as _t
    now = _t.time()
    if _SB_CAL_CACHE["games"] and (now - _SB_CAL_CACHE["ts"] < 900):
        return _SB_CAL_CACHE["games"]

    dom = "news.sportbox" + ".ru"
    cal_u = "/".join(["https:", "", dom, "Vidy_sporta", "Hokkej", "KHL", "stats", "turnir_23952", "calendar"])
    aliases = {
        "динамо мн": "Динамо Минск", "динамо минск": "Динамо Минск",
        "динамо м": "Динамо Москва", "динамо москва": "Динамо Москва",
        "металлург": "Металлург Мг", "металлург мг": "Металлург Мг",
        "хк сочи": "Сочи", "сочи": "Сочи",
        "шанхайские драконы": "Шанхай Дрэгонс", "шанхай дрэгонс": "Шанхай Дрэгонс", "драконы": "Шанхай Дрэгонс",
        "куньлунь": "Шанхай Дрэгонс", "куньлунь ред стар": "Шанхай Дрэгонс",
        "торпедо нн": "Торпедо", "торпедо": "Торпедо",
    }
    months = {
        "января": 1, "февраля": 2, "марта": 3, "апреля": 4,
        "мая": 5, "июня": 6, "июля": 7, "августа": 8,
        "сентября": 9, "октября": 10, "ноября": 11, "декабря": 12,
    }
    def _nc(s: str) -> str:
        k = re.sub(r"\s+", " ", (s or "").strip().lower()).replace("ё", "е")
        return aliases.get(k, (s or "").strip())

    try:
        r = requests.get(cal_u, headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}, timeout=12)
        if r.status_code != 200:
            return _SB_CAL_CACHE["games"]
        raw = html.unescape(r.text)
        games = []
        seen = set()
        # Ищем каждую сыгранную игру в календаре по дате и ссылке game_XXX
        cur_date = None
        for m in re.finditer(r'(\d{1,2})\s+(января|февраля|марта|апреля|мая|июня|июля|августа|сентября|октября|ноября|декабря)|href="(/Vidy_sporta/Hokkej/KHL/stats/turnir_23952/game_\d+)"', raw, re.I):
            if m.group(1) and m.group(2):
                d_num = int(m.group(1))
                m_num = months.get(m.group(2).lower())
                if m_num:
                    yr = 2026 if m_num >= 8 else 2027
                    cur_date = f"{yr:04d}-{m_num:02d}-{d_num:02d}"
            elif m.group(3) and cur_date:
                lk = m.group(3)
                if lk in seen:
                    continue
                ctx = raw[max(0, m.start() - 450):m.end() + 450]
                if "LIVE" in ctx or "sup>" in ctx:
                    continue
                plain_ctx = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", ctx)).strip()
                gm = re.search(r"([А-ЯЁA-Za-z][А-ЯЁа-яёA-Za-z\s.-]{1,28}?)\s+(\d{1,2})\s*:\s*(\d{1,2})\s+([А-ЯЁA-Za-z][А-ЯЁа-яёA-Za-z\s.-]{1,28})", plain_ctx)
                if not gm:
                    continue
                h_tm, a_tm = _nc(gm.group(1)), _nc(gm.group(4))
                hs, as_ = int(gm.group(2)), int(gm.group(3))
                if h_tm in KHL_CLUBS and a_tm in KHL_CLUBS and hs <= 15 and as_ <= 15:
                    seen.add(lk)
                    games.append({"date": cur_date, "home": h_tm, "away": a_tm, "h_score": hs, "a_score": as_})
        if games:
            _SB_CAL_CACHE["ts"] = now
            _SB_CAL_CACHE["games"] = games
    except Exception:
        pass
    return _SB_CAL_CACHE["games"]

def fetch_club_games(session: requests.Session, club_name: str, slug: str) -> list[dict]:
    all_g = _load_sportbox_khl_calendar()
    return [g for g in all_g if g["home"] == club_name or g["away"] == club_name]

def build_khl_models():
    logging.info("Сбор истории матчей КХЛ по 22 клубам...")
    session = requests.Session()
    all_games = {}
    for name, slug in KHL_CLUBS.items():
        gs = fetch_club_games(session, name, slug)
        for g in gs:
            key = f"{g['date']}_{g['home']}_{g['away']}"
            all_games[key] = g
        time.sleep(0.15)

    hist_csv = os.path.join(MODELS_DIR, "khl_history.csv")
    if os.path.exists(hist_csv):
        old_df = pd.read_csv(hist_csv)
        for _, r in old_df.iterrows():
            key = f"{r['date']}_{r['home']}_{r['away']}"
            all_games.setdefault(key, r.to_dict())
    rows = list(all_games.values())
    if rows:
        pd.DataFrame(rows).to_csv(hist_csv, index=False)
    logging.info(f"Собрано уникальных завершённых матчей КХЛ: {len(rows)}")
    if len(rows) < 25:
        logging.warning("Мало матчей для обучения CatBoost.")
        return

    df = pd.DataFrame(rows).sort_values("date").reset_index(drop=True)
    dt_s = pd.to_datetime(df["date"])
    df["season"] = dt_s.dt.year.where(dt_s.dt.month >= 8, dt_s.dt.year - 1)
    df["h_gf"] = df.groupby(["season", "home"])["h_score"].transform(lambda s: s.shift(1).rolling(6, min_periods=2).mean())
    df["h_ga"] = df.groupby(["season", "home"])["a_score"].transform(lambda s: s.shift(1).rolling(6, min_periods=2).mean())
    df["a_gf"] = df.groupby(["season", "away"])["a_score"].transform(lambda s: s.shift(1).rolling(6, min_periods=2).mean())
    df["a_ga"] = df.groupby(["season", "away"])["h_score"].transform(lambda s: s.shift(1).rolling(6, min_periods=2).mean())

    df["target_win"] = (df["h_score"] > df["a_score"]).astype(int)
    df["target_o55"] = ((df["h_score"] + df["a_score"]) >= 6).astype(int)

    features = ["home", "away", "h_gf", "h_ga", "a_gf", "a_ga"]
    for target, m_name in [("target_win", "khl_home_win"), ("target_o55", "khl_over55")]:
        sub = df.dropna(subset=features + [target]).copy()
        if len(sub) < 20:
            continue
        X_train, X_test, y_train, y_test = train_test_split(sub[features], sub[target], test_size=0.2, shuffle=False)
        model = CatBoostClassifier(iterations=450, learning_rate=0.03, depth=4, loss_function="Logloss", eval_metric="AUC", cat_features=["home", "away"], verbose=False)
        model.fit(X_train, y_train, eval_set=(X_test, y_test), early_stopping_rounds=40)
        preds = model.predict_proba(X_test)[:, 1]
        auc = roc_auc_score(y_test, preds)
        ll = log_loss(y_test, preds)
        model.save_model(os.path.join(MODELS_DIR, f"{m_name}.cbm"))
        logging.info(f"✅ {m_name}.cbm обучена ({len(sub)} матчей) | ROC-AUC: {auc:.4f} | LogLoss: {ll:.4f}")

if __name__ == "__main__":
    build_khl_models()
