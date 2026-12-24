#!/usr/bin/env python3
import json, os, re, sqlite3, time, urllib.parse
import xml.etree.ElementTree as ET
import requests

BASE_DIR = "/opt/sports_monitor"
DB_PATH = os.path.join(BASE_DIR, "state.db")
CACHE_DIR = os.path.join(BASE_DIR, "logo_cache", "team_profiles")
os.makedirs(CACHE_DIR, exist_ok=True)
HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}

def _clean_name(name: str) -> str:
    return re.sub(r"^[^a-zA-Zа-яА-Я0-9]+", "", (name or "")).strip()

def _slug_key(sport: str, name: str) -> str:
    clean = re.sub(r"[^a-zа-я0-9]+", "_", _clean_name(name).lower()).strip("_")
    return f"{sport}_{clean or 'unknown'}"

def _fetch_team_news(clean_name: str, sport: str) -> list[dict]:
    sport_tag = {"fb": "футбол", "nhl": "НХЛ", "khl": "КХЛ", "atp": "теннис"}.get(sport, "")
    q = f'"{clean_name}" {sport_tag}'.strip()
    g_host = "news.google" + ".com"
    rss_url = f"https://{g_host}/rss/search?q={urllib.parse.quote(q)}&hl=ru&gl=RU&ceid=RU:ru"
    tokens = [t.lower().replace("ё", "е") for t in re.split(r"[\s\-]+", clean_name) if len(t) >= 3 and t.lower() not in ("фк", "хк", "нью", "лос", "сан", "сент")]
    if not tokens:
        tokens = [clean_name.lower().replace("ё", "е")]
    news, seen = [], set()
    try:
        r = requests.get(rss_url, headers=HEADERS, timeout=7)
        if r.status_code == 200:
            for item in ET.fromstring(r.text).findall(".//item")[:18]:
                title = (item.findtext("title") or "").strip()
                link = (item.findtext("link") or "").strip()
                pub = (item.findtext("pubDate") or "").strip()
                src = ""
                if " - " in title:
                    title, src = [x.strip() for x in title.rsplit(" - ", 1)]
                t_norm = title.lower().replace("ё", "е")
                if not any(tk in t_norm for tk in tokens) or t_norm[:45] in seen:
                    continue
                seen.add(t_norm[:45])
                if title and link:
                    news.append({"title": title, "link": link, "source": src, "date": pub[:16]})
                if len(news) >= 6:
                    break
    except Exception:
        pass
    return news

def _fetch_sport_facts(conn, sport: str, team_id: int) -> dict:
    recent, avg_metrics, form, facts, next_match = [], [], [], [], ""
    if sport == "fb":
        nxt = conn.execute("SELECT start_timestamp, league_name, home_name, away_name FROM mc_matches WHERE (home_id=? OR away_id=?) AND status!='finished' ORDER BY start_timestamp ASC LIMIT 1", (team_id, team_id)).fetchone()
        if nxt:
            next_match = f"{_clean_name(nxt['home_name'])} — {_clean_name(nxt['away_name'])} ({nxt['league_name']}, {time.strftime('%d.%m %H:%M МСК', time.localtime(nxt['start_timestamp']))})"
        rows = conn.execute("SELECT m.start_timestamp, m.league_name, m.home_id, m.home_name, m.away_name, m.home_score, m.away_score, ms.xg, ms.corners, ms.yellow_cards, ms.shots_on_target FROM mc_match_stats ms JOIN mc_matches m ON m.match_id=ms.match_id WHERE ms.team_id=? AND m.status='finished' ORDER BY m.start_timestamp DESC LIMIT 10", (team_id,)).fetchall()
        if rows:
            n = len(rows)
            gfs = [int(r["home_score"] or 0) if r["home_id"] == team_id else int(r["away_score"] or 0) for r in rows]
            gas = [int(r["away_score"] or 0) if r["home_id"] == team_id else int(r["home_score"] or 0) for r in rows]
            for r, gf, ga in zip(rows, gfs, gas):
                res = "W" if gf > ga else ("D" if gf == ga else "L")
                form.append(res)
                recent.append({"date": time.strftime("%d.%m.%Y", time.localtime(r["start_timestamp"])), "venue": "Дома" if r["home_id"] == team_id else "В гостях", "opponent": _clean_name(r["away_name"] if r["home_id"] == team_id else r["home_name"]), "score": f"{gf}:{ga}", "res": res})
            avg_metrics = [("Голы (ср.)", f"{sum(gfs)/n:.2f}"), ("Пропущено (ср.)", f"{sum(gas)/n:.2f}"), ("xG за матч", f"{sum(float(r['xg'] or 0) for r in rows)/n:.2f}"), ("Удары в створ", f"{sum(float(r['shots_on_target'] or 0) for r in rows)/n:.1f}"), ("Угловые", f"{sum(float(r['corners'] or 0) for r in rows)/n:.1f}"), ("ЖК команды", f"{sum(float(r['yellow_cards'] or 0) for r in rows)/n:.2f}")]
            facts.append(f"ТБ 2.5 пробит в {sum(1 for a, b in zip(gfs, gas) if a+b >= 3)} из {n} игр • ОЗ зашло в {sum(1 for a, b in zip(gfs, gas) if a>0 and b>0)} из {n}")
    elif sport in ("nhl", "khl"):
        tbl = "mc_nhl_stats" if sport == "nhl" else "mc_khl_stats"
        rows = conn.execute(f"SELECT * FROM {tbl} WHERE team_id=? ORDER BY date_ts DESC, rowid DESC LIMIT 10", (team_id,)).fetchall()
        if rows:
            n = len(rows)
            gfs, gas = [int(r["score"] or 0) for r in rows], [int(r["opp_score"] or 0) for r in rows]
            wins = sum(int(r["won"] or 0) for r in rows)
            for r, gf, ga in zip(rows, gfs, gas):
                res = "W" if gf > ga else "L"
                form.append(res)
                recent.append({"date": str(r["date_str"] or ""), "venue": "Дома" if int(r["is_home"] or 0) == 1 else "В гостях", "opponent": _clean_name(r["opp_team_name"]), "score": f"{gf}:{ga}", "res": res})
            avg_metrics = [("Винрейт (10 игр)", f"{wins*100/n:.0f}%"), ("Заброшено (ср.)", f"{sum(gfs)/n:.2f}"), ("Пропущено (ср.)", f"{sum(gas)/n:.2f}"), ("Общий тотал", f"{(sum(gfs)+sum(gas))/n:.2f}")]
            facts.append(f"ТБ 4.5 шайб: в {sum(1 for a,b in zip(gfs,gas) if a+b>=5)} из {n} игр • ТБ 5.5 шайб: в {sum(1 for a,b in zip(gfs,gas) if a+b>=6)} из {n}")
            if sport == "nhl":
                avg_metrics.extend([("Броски (ср.)", f"{sum(float(r['shots'] or 0) for r in rows)/n:.1f}"), ("Голы в большинстве", f"{sum(float(r['pp_goals'] or 0) for r in rows)/n:.2f}")])
    elif sport == "atp":
        rows = conn.execute("SELECT * FROM mc_atp_stats WHERE player_id=? ORDER BY tourney_date DESC LIMIT 10", (team_id,)).fetchall()
        if rows:
            n = len(rows)
            wins = sum(int(r["won"] or 0) for r in rows)
            for r in rows:
                dt = str(r["tourney_date"] or "")
                res = "W" if int(r["won"] or 0) == 1 else "L"
                form.append(res)
                recent.append({"date": f"{dt[6:8]}.{dt[4:6]}.{dt[0:4]}" if len(dt) == 8 else dt, "venue": str(r["round"] or ""), "opponent": _clean_name(r["opp_name"]), "score": str(r["score"] or ""), "res": res})
            avg_metrics = [("Винрейт (10 игр)", f"{wins*100/n:.0f}%"), ("Эйсы за матч", f"{sum(float(r['aces'] or 0) for r in rows)/n:.1f}"), ("Двойные ошибки", f"{sum(float(r['df'] or 0) for r in rows)/n:.1f}"), ("Лучший рейтинг", f"#{min(int(r['player_rank'] or 999) for r in rows)}")]
    return {"form": form, "recent_matches": recent, "avg_metrics": avg_metrics, "facts": facts, "next_match": next_match}

def get_team_profile(sport: str, team_id: int, raw_name: str) -> dict:
    clean = _clean_name(raw_name)
    np = os.path.join(CACHE_DIR, f"{_slug_key(sport, clean)}_news.json")
    news_list = json.load(open(np, encoding="utf-8")) if (os.path.exists(np) and time.time() - os.path.getmtime(np) < 1800) else []
    if not news_list:
        news_list = _fetch_team_news(clean, sport)
        json.dump(news_list, open(np, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    conn = sqlite3.connect(DB_PATH, timeout=15.0)
    conn.row_factory = sqlite3.Row
    db_data = _fetch_sport_facts(conn, sport, team_id)
    conn.close()
    return {"sport": sport, "team_id": team_id, "name": clean, "news": news_list, **db_data}
