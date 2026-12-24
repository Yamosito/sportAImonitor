#!/usr/bin/env python3
import os
import re
import time
import sqlite3
import hashlib
import requests
from datetime import datetime
from train_khl import KHL_CLUBS, fetch_club_games

BASE_DIR = "/opt/sports_monitor"
DB_PATH = os.path.join(BASE_DIR, "state.db")
LOGO_DIR = os.path.join(BASE_DIR, "logo_cache")
os.makedirs(LOGO_DIR, exist_ok=True)

# Сопоставление клубов КХЛ с ID на официальной витрине логотипов / CDN
KHL_LOGO_SLUGS = {
    "Авангард": "avangard",
    "Автомобилист": "avtomobilist",
    "Адмирал": "admiral",
    "Ак Барс": "ak_bars",
    "Амур": "amur",
    "Барыс": "barys",
    "Динамо Минск": "dinamo_mn",
    "Динамо Москва": "dynamo_msk",
    "Лада": "lada",
    "Локомотив": "lokomotiv",
    "Металлург Мг": "metallurg_mg",
    "Нефтехимик": "neftekhimik",
    "Салават Юлаев": "salavat_yulaev",
    "Северсталь": "severstal",
    "Сибирь": "sibir",
    "СКА": "ska",
    "Сочи": "sochi",
    "Спартак": "spartak",
    "Торпедо": "torpedo",
    "Трактор": "traktor",
    "ЦСКА": "cska",
    "Шанхай Дрэгонс": "kunlun",
}

def _club_id(name: str) -> int:
    keys = sorted(KHL_CLUBS.keys())
    if name in keys:
        return keys.index(name) + 1
    return abs(hash(name)) % 90000 + 100

def init_khl_table(conn):
    conn.execute("""
        CREATE TABLE IF NOT EXISTS mc_khl_stats (
            game_id TEXT,
            date_str TEXT,
            date_ts INTEGER,
            team_id INTEGER,
            team_name TEXT,
            opp_team_id INTEGER,
            opp_team_name TEXT,
            is_home INTEGER,
            won INTEGER,
            score INTEGER,
            opp_score INTEGER,
            PRIMARY KEY (game_id, team_id)
        )
    """)
    conn.commit()

def sync_khl_database():
    conn = sqlite3.connect(DB_PATH)
    init_khl_table(conn)
    sess = requests.Session()

    all_games = {}
    # 1. Подгружаем из уже собранного models/khl_history.csv, если он есть
    hist_csv = os.path.join(BASE_DIR, "models", "khl_history.csv")
    if os.path.exists(hist_csv):
        import csv
        with open(hist_csv, "r", encoding="utf-8") as f:
            for r in csv.DictReader(f):
                key = f"{r['date']}_{r['home']}_{r['away']}"
                all_games[key] = {
                    "date": r["date"],
                    "home": r["home"],
                    "away": r["away"],
                    "h_score": int(float(r["h_score"])),
                    "a_score": int(float(r["a_score"])),
                }

    # 2. Докачиваем свежие матчи по всем 22 клубам через штатный fetch_club_games
    print("[KHL-SYNC] Сбор актуальных матчей по 22 клубам КХЛ...")
    for name, slug in KHL_CLUBS.items():
        gs = fetch_club_games(sess, name, slug)
        for g in gs:
            key = f"{g['date']}_{g['home']}_{g['away']}"
            all_games[key] = g
        pass

    inserted = 0
    for gid, g in all_games.items():
        try:
            ts = int(datetime.strptime(g["date"], "%Y-%m-%d").timestamp())
        except Exception:
            ts = 0
        hid = _club_id(g["home"])
        aid = _club_id(g["away"])
        hg, ag = int(g["h_score"]), int(g["a_score"])

        # Запись для хозяев
        conn.execute(
            """
            INSERT OR IGNORE INTO mc_khl_stats
            (game_id, date_str, date_ts, team_id, team_name, opp_team_id, opp_team_name, is_home, won, score, opp_score)
            VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?)
            """,
            (gid, g["date"], ts, hid, g["home"], aid, g["away"], 1 if hg > ag else 0, hg, ag),
        )
        # Запись для гостей
        conn.execute(
            """
            INSERT OR IGNORE INTO mc_khl_stats
            (game_id, date_str, date_ts, team_id, team_name, opp_team_id, opp_team_name, is_home, won, score, opp_score)
            VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?)
            """,
            (gid, g["date"], ts, aid, g["away"], hid, g["home"], 1 if ag > hg else 0, ag, hg),
        )
        inserted += 1

    conn.commit()
    conn.close()
    try:
        from sync_khl_boxscores import sync_boxscores
        sync_boxscores(max_games=60)
    except Exception as e:
        print(f"[WARN] sync_boxscores: {e}")
    print(f"[OK] В таблицу mc_khl_stats загружено уникальных матчей КХЛ: {inserted} (0 запросов API потрачено).")

if __name__ == "__main__":
    sync_khl_database()
