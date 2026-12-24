#!/usr/bin/env python3
import csv, io, sqlite3, requests

DB_PATH = "/opt/sports_monitor/state.db"

def _f(v):
    try: return float(v) if v not in ("", None, "NA") else 0.0
    except Exception: return 0.0

def _i(v, default=0):
    try: return int(float(v)) if v not in ("", None, "NA") else default
    except Exception: return default

def sync_wta():
    conn = sqlite3.connect(DB_PATH, timeout=15.0)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS mc_wta_stats (
            match_uid TEXT PRIMARY KEY,
            tourney_date INTEGER,
            tourney_name TEXT,
            surface TEXT,
            round TEXT,
            player_id INTEGER,
            player_name TEXT,
            player_rank INTEGER,
            opp_id INTEGER,
            opp_name TEXT,
            opp_rank INTEGER,
            won INTEGER,
            score TEXT,
            minutes REAL,
            aces REAL,
            df REAL,
            svpt REAL,
            first_in REAL,
            first_won REAL,
            second_won REAL,
            sv_gms REAL,
            bp_saved REAL,
            bp_faced REAL
        )
    """)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_wta_pid ON mc_wta_stats(player_id, tourney_date)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_wta_pname ON mc_wta_stats(player_name)")

    sl = chr(47)
    base = "https:" + sl*2 + "raw.githubusercontent.com" + sl + "Aneeshers" + sl + "tennis-sackmann-archive" + sl + "main" + sl + "wta"
    total_ins = 0
    for yr in (2023, 2024, 2025, 2026):
        u = f"{base}{sl}wta_matches_{yr}.csv"
        try:
            r = requests.get(u, timeout=15)
            if r.status_code != 200:
                print(f"[WTA] {yr}: статус {r.status_code}")
                continue
            reader = csv.DictReader(io.StringIO(r.text))
            batch = []
            for row in reader:
                wid = _i(row.get("winner_id"))
                lid = _i(row.get("loser_id"))
                if not wid or not lid:
                    continue
                t_id = str(row.get("tourney_id") or yr)
                t_dt = _i(row.get("tourney_date"), yr * 10000 + 101)
                m_num = str(row.get("match_num") or "0")
                t_nm = str(row.get("tourney_name") or "")
                surf = str(row.get("surface") or "Hard")
                rnd = str(row.get("round") or "")
                sc = str(row.get("score") or "")
                mins = _f(row.get("minutes"))
                w_nm = str(row.get("winner_name") or "")
                l_nm = str(row.get("loser_name") or "")
                w_rk = _i(row.get("winner_rank"), 999)
                l_rk = _i(row.get("loser_rank"), 999)

                uid_w = f"{t_id}_{t_dt}_{m_num}_{wid}_{lid}"
                uid_l = f"{t_id}_{t_dt}_{m_num}_{lid}_{wid}"
                batch.append((
                    uid_w, t_dt, t_nm, surf, rnd, wid, w_nm, w_rk, lid, l_nm, l_rk, 1, sc, mins,
                    _f(row.get("w_ace")), _f(row.get("w_df")), _f(row.get("w_svpt")), _f(row.get("w_1stIn")),
                    _f(row.get("w_1stWon")), _f(row.get("w_2ndWon")), _f(row.get("w_SvGms")), _f(row.get("w_bpSaved")), _f(row.get("w_bpFaced"))
                ))
                batch.append((
                    uid_l, t_dt, t_nm, surf, rnd, lid, l_nm, l_rk, wid, w_nm, w_rk, 0, sc, mins,
                    _f(row.get("l_ace")), _f(row.get("l_df")), _f(row.get("l_svpt")), _f(row.get("l_1stIn")),
                    _f(row.get("l_1stWon")), _f(row.get("l_2ndWon")), _f(row.get("l_SvGms")), _f(row.get("l_bpSaved")), _f(row.get("l_bpFaced"))
                ))
            conn.executemany("INSERT OR REPLACE INTO mc_wta_stats VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", batch)
            conn.commit()
            total_ins += len(batch)
            print(f"[WTA] Загружен {yr} год: {len(batch)} записей")
        except Exception as e:
            print(f"[WTA] Ошибка {yr}: {e}")
    conn.close()
    print(f"[OK] В таблицу mc_wta_stats загружено всего записей: {total_ins}")

if __name__ == "__main__":
    sync_wta()
