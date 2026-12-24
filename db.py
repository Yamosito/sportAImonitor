import sqlite3
from pathlib import Path

DB_PATH = Path("/opt/sports_monitor/state.db")

def _connect():
    conn = sqlite3.connect(DB_PATH, timeout=15.0)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    return conn

def init_db():
    with _connect() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS sent_alerts (
                alert_id TEXT PRIMARY KEY,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS predictions_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                sport TEXT,
                league TEXT,
                event_id TEXT,
                match_name TEXT,
                market TEXT,
                prob REAL,
                notes TEXT,
                status TEXT DEFAULT 'PENDING',
                final_score TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(sport, event_id, market)
            )
        """)
        conn.commit()

def is_sent(alert_id: str) -> bool:
    with _connect() as conn:
        cur = conn.execute("SELECT 1 FROM sent_alerts WHERE alert_id = ?", (alert_id,))
        return cur.fetchone() is not None

def mark_sent(alert_id: str):
    with _connect() as conn:
        conn.execute("INSERT OR IGNORE INTO sent_alerts (alert_id) VALUES (?)", (alert_id,))
        conn.commit()

def log_prediction(sport: str, league: str, event_id: str, match_name: str, market: str, prob: float, notes: str = ""):
    with _connect() as conn:
        conn.execute("""
            INSERT OR IGNORE INTO predictions_log (sport, league, event_id, match_name, market, prob, notes)
            VALUES (?, ?, ?, ?, ?, ?, ?)
        """, (sport, league, str(event_id), match_name, market, round(prob, 1), notes))
        conn.commit()

def get_pending_predictions() -> list[tuple]:
    with _connect() as conn:
        cur = conn.execute("""
            SELECT id, sport, league, event_id, match_name, market, prob
            FROM predictions_log
            WHERE status = 'PENDING' AND created_at <= datetime('now', '-3 hours')
        """)
        return cur.fetchall()

def update_prediction_status(row_id: int, status: str, final_score: str):
    with _connect() as conn:
        conn.execute("UPDATE predictions_log SET status = ?, final_score = ? WHERE id = ?", (status, final_score, row_id))
        conn.commit()

def get_accuracy_stats(days: int = 30) -> str:
    with _connect() as conn:
        cur = conn.execute("""
            SELECT sport, COUNT(*) as total, SUM(CASE WHEN status = 'WIN' THEN 1 ELSE 0 END) as wins
            FROM predictions_log
            WHERE status IN ('WIN', 'LOSS') AND created_at >= datetime('now', ?)
            GROUP BY sport
        """, (f"-{days} days",))
        rows = cur.fetchall()
    if not rows:
        return "нет завершённых расчётов"
    return " | ".join(f"{sp}: {w}/{tot} ({w/tot*100:.0f}%)" for sp, tot, w in rows if tot > 0)
