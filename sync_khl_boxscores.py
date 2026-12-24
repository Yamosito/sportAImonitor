#!/usr/bin/env python3
import re
import html
import sqlite3
import requests
from concurrent.futures import ThreadPoolExecutor

DB_PATH = "/opt/sports_monitor/state.db"
HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}

MONTHS_RU = {
    "января": 1, "февраля": 2, "марта": 3, "апреля": 4,
    "мая": 5, "июня": 6, "июля": 7, "августа": 8,
    "сентября": 9, "октября": 10, "ноября": 11, "декабря": 12,
}

ALIASES = {
    "динамо": "Динамо Москва", "динамо м": "Динамо Москва", "динамо москва": "Динамо Москва",
    "динамо мн": "Динамо Минск", "динамо минск": "Динамо Минск",
    "металлург": "Металлург Мг", "металлург мг": "Металлург Мг",
    "хк сочи": "Сочи", "сочи": "Сочи",
    "куньлунь": "Шанхай Дрэгонс", "куньлунь ред стар": "Шанхай Дрэгонс",
    "шанхайские драконы": "Шанхай Дрэгонс", "шанхай дрэгонс": "Шанхай Дрэгонс", "драконы": "Шанхай Дрэгонс",
    "торпедо нн": "Торпедо", "торпедо": "Торпедо",
    "локомотив": "Локомотив", "автомобилист": "Автомобилист",
    "ак барс": "Ак Барс", "салават юлаев": "Салават Юлаев",
    "ска": "СКА", "цска": "ЦСКА", "спартак": "Спартак",
    "северсталь": "Северсталь", "авангард": "Авангард", "трактор": "Трактор",
    "нефтехимик": "Нефтехимик", "барыс": "Барыс", "амур": "Амур",
    "адмирал": "Адмирал", "сибирь": "Сибирь", "лада": "Лада",
}

def _norm_club(raw: str) -> str:
    k = re.sub(r"\s+", " ", (raw or "").strip().lower()).replace("ё", "е")
    return ALIASES.get(k, (raw or "").strip())

def _mmss_to_min(s: str) -> float:
    m = re.match(r"(\d+):(\d+)", s.strip())
    return round(int(m.group(1)) + int(m.group(2)) / 60.0, 2) if m else 0.0

def ensure_columns(conn):
    existing = {r[1] for r in conn.execute("PRAGMA table_info(mc_khl_stats)").fetchall()}
    cols = [
        ("shots", "INTEGER DEFAULT 0"), ("opp_shots", "INTEGER DEFAULT 0"),
        ("shots_total", "INTEGER DEFAULT 0"), ("opp_shots_total", "INTEGER DEFAULT 0"),
        ("pim", "INTEGER DEFAULT 0"), ("opp_pim", "INTEGER DEFAULT 0"),
        ("faceoffs_won", "INTEGER DEFAULT 0"), ("faceoffs_lost", "INTEGER DEFAULT 0"),
        ("hits", "INTEGER DEFAULT 0"), ("opp_hits", "INTEGER DEFAULT 0"),
        ("attack_mins", "REAL DEFAULT 0"), ("opp_attack_mins", "REAL DEFAULT 0"),
    ]
    for col, ctype in cols:
        if col not in existing:
            conn.execute(f"ALTER TABLE mc_khl_stats ADD COLUMN {col} {ctype}")
    conn.commit()

def sync_boxscores(max_games: int = 80):
    conn = sqlite3.connect(DB_PATH, timeout=15.0)
    ensure_columns(conn)
    needed_rows = conn.execute(
        "SELECT date_str, team_name, opp_team_name FROM mc_khl_stats "
        "WHERE date_str >= '2026-08-01' AND date_str <= date('now') AND is_home=1 AND (shots IS NULL OR shots=0) "
        "ORDER BY date_ts DESC LIMIT ?",
        (max_games,),
    ).fetchall()
    if not needed_rows:
        print("[OK] Все свежие матчи КХЛ уже имеют статистику.")
        conn.close()
        return

    needed_pairs = {(r[0], r[1], r[2]) for r in needed_rows}
    needed_teams = {r[1] for r in needed_rows} | {r[2] for r in needed_rows}

    dom = "news.sportbox" + ".ru"
    cal_u = "/".join(["https:", "", dom, "Vidy_sporta", "Hokkej", "KHL", "stats", "turnir_23952", "calendar"])
    try:
        r = requests.get(cal_u, headers=HEADERS, timeout=12)
        raw_cal = html.unescape(r.text)
    except Exception as e:
        print(f"[WARN] Ошибка загрузки календаря Sportbox: {e}")
        conn.close()
        return

    cand_links = []
    for m in re.finditer(r'href="(/Vidy_sporta/Hokkej/KHL/stats/turnir_23952/game_\d+)"', raw_cal):
        lk = m.group(1)
        ctx = raw_cal[max(0, m.start() - 450):m.end() + 450]
        if not re.search(r"\d+\s*:\s*\d+", ctx):
            continue
        is_minsk = ("Динамо Мн" in ctx)
        if any(tm in ctx or (tm == "Динамо Минск" and is_minsk) or (tm == "Динамо Москва" and "Динамо М" in ctx and not is_minsk) or (tm == "Металлург Мг" and "Металлург" in ctx) for tm in needed_teams):
            if lk not in cand_links:
                cand_links.append((lk, is_minsk))

    def _fetch_game(item):
        lk, is_minsk_ctx = item
        try:
            mr = requests.get("https://" + dom + lk, headers=HEADERS, timeout=6)
            if mr.status_code != 200:
                return None
            tm = re.search(r"<title>(.*?)</title>", mr.text, re.S)
            if not tm:
                return None
            hm = re.search(r"^(.+?)\s+[-–—]\s+(.+?)\s+\(\d+:\d+\)\s+(\d{1,2})\s+([а-яё]+)\.", tm.group(1).strip(), re.I)
            if not hm:
                return None
            raw_h, raw_a = hm.group(1).strip(), hm.group(2).strip()
            h_name = "Динамо Минск" if (raw_h.lower() == "динамо" and is_minsk_ctx) else _norm_club(raw_h)
            a_name = "Динамо Минск" if (raw_a.lower() == "динамо" and is_minsk_ctx) else _norm_club(raw_a)
            day, mon = int(hm.group(3)), MONTHS_RU.get(hm.group(4).lower())
            if not mon:
                return None
            date_str = f"{2026 if mon >= 8 else 2027:04d}-{mon:02d}-{day:02d}"
            if (date_str, h_name, a_name) not in needed_pairs:
                return None

            txt = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", mr.text))
            idx = txt.find("Статистика матча")
            if idx == -1:
                return None
            block = txt[idx:idx + 500]
            m_sog = re.search(r"(\d+)\s+Броски в створ\s+(\d+)", block)
            if not m_sog:
                return None
            sog1, sog2 = int(m_sog.group(1)), int(m_sog.group(2))
            tot1, tot2 = [int(x) for x in re.search(r"(\d+)\s+Броски всего\s+(\d+)", block).groups()] if re.search(r"(\d+)\s+Броски всего\s+(\d+)", block) else (0, 0)
            pim1, pim2 = [int(x) for x in re.search(r"(\d+)\s+Минуты штрафа\s+(\d+)", block).groups()] if re.search(r"(\d+)\s+Минуты штрафа\s+(\d+)", block) else (0, 0)
            fo1, fo2 = [int(x) for x in re.search(r"(\d+)\s+Вбрасывания\s+(\d+)", block).groups()] if re.search(r"(\d+)\s+Вбрасывания\s+(\d+)", block) else (0, 0)
            hit1, hit2 = [int(x) for x in re.search(r"(\d+)\s+Силовые приемы\s+(\d+)", block).groups()] if re.search(r"(\d+)\s+Силовые приемы\s+(\d+)", block) else (0, 0)
            m_att = re.search(r"(\d+:\d+)\s+Время, проведенное в атаке\s+(\d+:\d+)", block)
            att1, att2 = (_mmss_to_min(m_att.group(1)), _mmss_to_min(m_att.group(2))) if m_att else (0.0, 0.0)
            return (sog1, sog2, tot1, tot2, pim1, pim2, fo1, fo2, hit1, hit2, att1, att2, date_str, h_name, a_name)
        except Exception:
            return None

    with ThreadPoolExecutor(max_workers=8) as ex:
        parsed = [res for res in ex.map(_fetch_game, cand_links) if res]

    for sog1, sog2, tot1, tot2, pim1, pim2, fo1, fo2, hit1, hit2, att1, att2, date_str, h_name, a_name in parsed:
        conn.execute("UPDATE mc_khl_stats SET shots=?, opp_shots=?, shots_total=?, opp_shots_total=?, pim=?, opp_pim=?, faceoffs_won=?, faceoffs_lost=?, hits=?, opp_hits=?, attack_mins=?, opp_attack_mins=? WHERE date_str=? AND team_name=? AND opp_team_name=? AND is_home=1", (sog1, sog2, tot1, tot2, pim1, pim2, fo1, fo2, hit1, hit2, att1, att2, date_str, h_name, a_name))
        conn.execute("UPDATE mc_khl_stats SET shots=?, opp_shots=?, shots_total=?, opp_shots_total=?, pim=?, opp_pim=?, faceoffs_won=?, faceoffs_lost=?, hits=?, opp_hits=?, attack_mins=?, opp_attack_mins=? WHERE date_str=? AND team_name=? AND opp_team_name=? AND is_home=0", (sog2, sog1, tot2, tot1, pim2, pim1, fo2, fo1, hit2, hit1, att2, att1, date_str, a_name, h_name))

    conn.commit()
    conn.close()
    print(f"[OK] Загружено протоколов КХЛ со статистикой: {len(parsed)} (проверено {len(cand_links)} ссылок)")

if __name__ == "__main__":
    sync_boxscores(max_games=80)
