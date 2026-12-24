import io
import os
import time
import logging
import requests
import pandas as pd
from datetime import datetime, timedelta, timezone
from catboost import CatBoostClassifier
from sklearn.model_selection import train_test_split
from sklearn.metrics import log_loss, roc_auc_score

logging.basicConfig(level=logging.INFO, format="%(asctime)s [ML] %(message)s")
MODELS_DIR = "/opt/sports_monitor/models"
os.makedirs(MODELS_DIR, exist_ok=True)

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Accept": "application/json, text/csv, text/plain, */*",
}

def train_and_save(df: pd.DataFrame, features: list, cat_features: list, target: str, model_name: str):
    df = df.dropna(subset=features + [target]).copy()
    if len(df) < 150:
        logging.warning(f"Недостаточно данных для {model_name}: {len(df)} строк")
        return

    X = df[features]
    y = df[target].astype(int)

    X_train, X_test, y_train, y_test = train_test_split(X, y, test_size=0.2, shuffle=False)

    model = CatBoostClassifier(
        iterations=500,
        learning_rate=0.03,
        depth=5,
        loss_function="Logloss",
        eval_metric="AUC",
        cat_features=cat_features,
        verbose=False
    )
    model.fit(X_train, y_train, eval_set=(X_test, y_test), early_stopping_rounds=50)

    preds = model.predict_proba(X_test)[:, 1]
    auc = roc_auc_score(y_test, preds)
    ll = log_loss(y_test, preds)

    save_path = os.path.join(MODELS_DIR, f"{model_name}.cbm")
    model.save_model(save_path)
    logging.info(f"✅ {model_name}.cbm обучена ({len(df)} матчей) | ROC-AUC: {auc:.4f} | LogLoss: {ll:.4f}")

# ---------------------------------------------------------
# 1. ФУТБОЛ: Официальный открытый архив openfootball на GitHub
# ---------------------------------------------------------
def build_football_models():
    logging.info("Загрузка архивов топ-5 лиг Европы (openfootball/football.json)...")
    gh_host = "raw.githubusercontent" + ".com"
    leagues = {
        "en.1": "EPL",
        "de.1": "Bundesliga",
        "it.1": "SerieA",
        "es.1": "LaLiga",
        "fr.1": "Ligue1"
    }
    seasons = ["2023-24", "2024-25", "2025-26", "2026-27"]
    rows = []
    session = requests.Session()
    session.headers.update(HEADERS)

    for season in seasons:
        for code, lg_name in leagues.items():
            url = f"https://{gh_host}/openfootball/football.json/master/{season}/{code}.json"
            try:
                r = session.get(url, timeout=15)
                if r.status_code != 200:
                    continue
                data = r.json()
                matches = data if isinstance(data, list) else data.get("matches", [])
                for m in matches:
                    if not isinstance(m, dict):
                        continue
                    score_obj = m.get("score") or {}
                    score = score_obj.get("ft") if isinstance(score_obj, dict) else None
                    if score and len(score) == 2 and score[0] is not None and score[1] is not None:
                        rows.append({
                            "Date": m.get("date", ""),
                            "League": lg_name,
                            "HomeTeam": m["team1"],
                            "AwayTeam": m["team2"],
                            "FTHG": int(score[0]),
                            "FTAG": int(score[1]),
                        })
            except Exception as e:
                logging.warning(f"Ошибка {season}/{code}: {e}")

    if not rows:
        logging.error("Не удалось загрузить футбольные данные с GitHub")
        return

    df = pd.DataFrame(rows).sort_values("Date").reset_index(drop=True)
    for col, new_col in [("FTHG", "h_gf"), ("FTAG", "h_ga")]:
        df[new_col] = df.groupby("HomeTeam")[col].transform(lambda s: s.shift(1).rolling(6, min_periods=3).mean())
    for col, new_col in [("FTAG", "a_gf"), ("FTHG", "a_ga")]:
        df[new_col] = df.groupby("AwayTeam")[col].transform(lambda s: s.shift(1).rolling(6, min_periods=3).mean())

    features = ["League", "HomeTeam", "AwayTeam", "h_gf", "h_ga", "a_gf", "a_ga"]
    cat_feats = ["League", "HomeTeam", "AwayTeam"]

    df["target_btts"] = ((df["FTHG"] > 0) & (df["FTAG"] > 0)).astype(int)
    train_and_save(df, features, cat_feats, "target_btts", "football_btts")

    df["target_o25"] = ((df["FTHG"] + df["FTAG"]) >= 3).astype(int)
    train_and_save(df, features, cat_feats, "target_o25", "football_over25")

    df["target_home"] = (df["FTHG"] > df["FTAG"]).astype(int)
    train_and_save(df, features, cat_feats, "target_home", "football_home_win")

# ---------------------------------------------------------
# 2. ХОККЕЙ НХЛ: Официальный API НХЛ (api-web.nhle.com)
# ---------------------------------------------------------
def build_nhl_model():
    logging.info("Сбор завершённых матчей НХЛ из официального API...")
    nhl_host = "api-web." + "nhle" + ".com"
    rows = []
    now_utc = datetime.now(timezone.utc)

    check_dates = []
    for days_ago in range(1, 120, 7):
        check_dates.append((now_utc - timedelta(days=days_ago)).strftime("%Y-%m-%d"))
    for days_ago in range(250, 420, 7):
        check_dates.append((now_utc - timedelta(days=days_ago)).strftime("%Y-%m-%d"))

    seen_ids = set()
    session = requests.Session()
    session.headers.update(HEADERS)

    for idx, d in enumerate(check_dates, 1):
        url = f"https://{nhl_host}/v1/schedule/{d}"
        try:
            r = session.get(url, timeout=8)
            if r.status_code != 200:
                continue
            for day_block in r.json().get("gameWeek", []):
                for g in day_block.get("games", []):
                    if g.get("gameType") == 2 and g.get("gameState") in ("FINAL", "OFF"):
                        gid = g["id"]
                        if gid in seen_ids:
                            continue
                        seen_ids.add(gid)
                        h_score = g["homeTeam"].get("score", 0)
                        a_score = g["awayTeam"].get("score", 0)
                        rows.append({
                            "date": day_block["date"],
                            "home": g["homeTeam"]["abbrev"],
                            "away": g["awayTeam"]["abbrev"],
                            "h_score": h_score,
                            "a_score": a_score,
                        })
            if idx % 10 == 0 or idx == len(check_dates):
                logging.info(f"НХЛ: обработано {idx}/{len(check_dates)} недель ({len(rows)} матчей)...")
            time.sleep(0.1)
        except Exception as e:
            logging.warning(f"Пропуск недели {d}: {e}")
            continue

    if not rows:
        logging.error("Не удалось собрать матчи НХЛ из API")
        return

    df = pd.DataFrame(rows).sort_values("date").reset_index(drop=True)
    df["h_gf"] = df.groupby("home")["h_score"].transform(lambda s: s.shift(1).rolling(8, min_periods=4).mean())
    df["h_ga"] = df.groupby("home")["a_score"].transform(lambda s: s.shift(1).rolling(8, min_periods=4).mean())
    df["a_gf"] = df.groupby("away")["a_score"].transform(lambda s: s.shift(1).rolling(8, min_periods=4).mean())
    df["a_ga"] = df.groupby("away")["h_score"].transform(lambda s: s.shift(1).rolling(8, min_periods=4).mean())

    df["target_win"] = (df["h_score"] > df["a_score"]).astype(int)
    df["target_o55"] = ((df["h_score"] + df["a_score"]) >= 6).astype(int)

    features = ["home", "away", "h_gf", "h_ga", "a_gf", "a_ga"]
    train_and_save(df, features, ["home", "away"], "target_win", "nhl_home_win")
    train_and_save(df, features, ["home", "away"], "target_o55", "nhl_over55")

# ---------------------------------------------------------
# 3. ТЕННИС ATP: Открытое зеркало архива Джеффа Сакмана на GitHub
# ---------------------------------------------------------
def build_tennis_model():
    logging.info("Загрузка архива ATP (зеркало tennis-sackmann-archive на GitHub)...")
    gh_host = "raw.githubusercontent" + ".com"
    urls = [
        f"https://{gh_host}/Aneeshers/tennis-sackmann-archive/main/atp/atp_matches_2023.csv",
        f"https://{gh_host}/Aneeshers/tennis-sackmann-archive/main/atp/atp_matches_2024.csv",
        f"https://{gh_host}/Aneeshers/tennis-sackmann-archive/main/atp/atp_matches_2025.csv",
    ]
    dfs = []
    session = requests.Session()
    session.headers.update(HEADERS)

    for u in urls:
        try:
            r = session.get(u, timeout=15)
            if r.status_code == 200 and len(r.text) > 500:
                dfs.append(pd.read_csv(io.StringIO(r.text), on_bad_lines="skip"))
        except Exception as e:
            logging.warning(f"Ошибка загрузки {u}: {e}")

    if not dfs:
        logging.error("Не удалось загрузить архив ATP")
        return

    raw = pd.concat(dfs, ignore_index=True).dropna(subset=["surface", "tourney_level", "winner_rank", "loser_rank", "best_of"])

    w_df = pd.DataFrame({
        "surface": raw["surface"],
        "tourney_level": raw["tourney_level"],
        "best_of": raw["best_of"],
        "rank_diff": raw["loser_rank"] - raw["winner_rank"],
        "target": 1
    })
    l_df = pd.DataFrame({
        "surface": raw["surface"],
        "tourney_level": raw["tourney_level"],
        "best_of": raw["best_of"],
        "rank_diff": raw["winner_rank"] - raw["loser_rank"],
        "target": 0
    })
    balanced = pd.concat([w_df, l_df], ignore_index=True).sample(frac=1, random_state=42)
    train_and_save(balanced, ["surface", "tourney_level", "best_of", "rank_diff"], ["surface", "tourney_level"], "target", "tennis_match")

if __name__ == "__main__":
    build_football_models()
    build_nhl_model()
    build_tennis_model()
    logging.info("🎉 Обучение всех моделей CatBoost завершено!")
