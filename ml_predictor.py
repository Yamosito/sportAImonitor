import os
import time
import logging
import requests
import pandas as pd
from datetime import datetime, timedelta, timezone
from catboost import CatBoostClassifier

MODELS_DIR = "/opt/sports_monitor/models"

class MLPredictor:
    def __init__(self):
        self.models = {}
        self.fb_stats = {}
        self.nhl_stats = {}
        self.nhl_b2b = set()
        self.nhl_special = {}
        self.last_fb_update = 0
        self.last_nhl_update = 0
        self.reload_models()

    def reload_models(self):
        names = ["football_home_win", "football_over25", "football_btts", "nhl_home_win", "nhl_over55", "tennis_match"]
        loaded = {}
        for name in names:
            path = os.path.join(MODELS_DIR, f"{name}.cbm")
            if os.path.exists(path):
                try:
                    m = CatBoostClassifier()
                    m.load_model(path)
                    loaded[name] = m
                except Exception as e:
                    logging.error(f"Ошибка загрузки {name}.cbm: {e}")
        self.models = loaded

    def _refresh_football_stats(self):
        if time.time() - self.last_fb_update < 21600 and self.fb_stats:
            return
        gh_host = "raw.githubusercontent" + ".com"
        leagues = {"en.1": "EPL", "de.1": "Bundesliga", "it.1": "SerieA", "es.1": "LaLiga", "fr.1": "Ligue1"}
        rows = []
        session = requests.Session()
        for season in ["2025-26", "2026-27"]:
            for code, lg in leagues.items():
                url = f"https://{gh_host}/openfootball/football.json/master/{season}/{code}.json"
                try:
                    r = session.get(url, timeout=10)
                    if r.status_code != 200:
                        continue
                    data = r.json()
                    matches = data if isinstance(data, list) else data.get("matches", [])
                    for m in matches:
                        if not isinstance(m, dict):
                            continue
                        sc = (m.get("score") or {}).get("ft")
                        if sc and len(sc) == 2 and sc[0] is not None:
                            rows.append({"Date": m.get("date", ""), "League": lg, "HomeTeam": m["team1"], "AwayTeam": m["team2"], "FTHG": int(sc[0]), "FTAG": int(sc[1])})
                except Exception:
                    continue
        if not rows:
            return
        df = pd.DataFrame(rows).sort_values("Date")
        stats = {}
        for team, grp in df.groupby("HomeTeam"):
            tail = grp.tail(6)
            stats[team] = {"h_gf": tail["FTHG"].mean(), "h_ga": tail["FTAG"].mean(), "full_name": team, "last_date": str(tail["Date"].iloc[-1])}
        for team, grp in df.groupby("AwayTeam"):
            tail = grp.tail(6)
            stats.setdefault(team, {"full_name": team})
            stats[team]["a_gf"] = tail["FTAG"].mean()
            stats[team]["a_ga"] = tail["FTHG"].mean()
            d_last = str(tail["Date"].iloc[-1])
            if d_last > stats[team].get("last_date", ""):
                stats[team]["last_date"] = d_last
        self.fb_stats = stats
        self.last_fb_update = time.time()

    def _match_fb_team(self, espn_name: str) -> dict | None:
        if espn_name in self.fb_stats:
            return self.fb_stats[espn_name]
        low = espn_name.lower()
        for k, v in self.fb_stats.items():
            if low in k.lower() or k.lower() in low:
                return v
        for t in [x for x in low.split() if len(x) > 3]:
            for k, v in self.fb_stats.items():
                if t in k.lower():
                    return v
        return None

    def analyze_football(self, league_code: str, home_espn: str, away_espn: str) -> dict:
        if "football_home_win" not in self.models:
            return {}
        self._refresh_football_stats()
        lg_map = {"eng.1": "EPL", "ger.1": "Bundesliga", "ita.1": "SerieA", "esp.1": "LaLiga", "fra.1": "Ligue1"}
        lg = lg_map.get(league_code, "EPL")
        hs = self._match_fb_team(home_espn) or {"full_name": home_espn, "h_gf": 1.4, "h_ga": 1.1}
        aws = self._match_fb_team(away_espn) or {"full_name": away_espn, "a_gf": 1.1, "a_ga": 1.4}
        row = pd.DataFrame([{"League": lg, "HomeTeam": hs["full_name"], "AwayTeam": aws["full_name"], "h_gf": hs.get("h_gf", 1.4), "h_ga": hs.get("h_ga", 1.1), "a_gf": aws.get("a_gf", 1.1), "a_ga": aws.get("a_ga", 1.4)}])
        try:
            p_home = self.models["football_home_win"].predict_proba(row)[0][1] * 100
            p_o25 = self.models["football_over25"].predict_proba(row)[0][1] * 100
            p_btts = self.models["football_btts"].predict_proba(row)[0][1] * 100
            notes = []
            today_dt = datetime.now(timezone.utc).date()
            for side, st_obj, delta in [("Хозяева", hs, -4.0), ("Гости", aws, 4.0)]:
                ld = st_obj.get("last_date", "")
                if len(ld) >= 10:
                    try:
                        diff_d = (today_dt - datetime.strptime(ld[:10], "%Y-%m-%d").date()).days
                        if diff_d <= 3:
                            p_home = max(5.0, min(95.0, p_home + delta))
                            notes.append(f"усталость {side.lower()} ({diff_d} дн.)")
                    except ValueError:
                        pass
            xg_est = (hs.get("h_gf", 1.4) + aws.get("a_ga", 1.4)) / 2 + (aws.get("a_gf", 1.1) + hs.get("h_ga", 1.1)) / 2
            return {"p_home": p_home, "p_o25": p_o25, "p_btts": p_btts, "xg_est": xg_est, "notes": ", ".join(notes) if notes else "оптимальный тонус"}
        except Exception:
            return {}

    def _refresh_nhl_stats(self):
        if time.time() - self.last_nhl_update < 21600 and self.nhl_stats:
            return
        nhl_host = "api-web." + "nhle" + ".com"
        now_utc = datetime.now(timezone.utc)
        rows, seen = [], set()
        session = requests.Session()
        for days_ago in range(1, 36, 7):
            d = (now_utc - timedelta(days=days_ago)).strftime("%Y-%m-%d")
            try:
                r = session.get(f"https://{nhl_host}/v1/schedule/{d}", timeout=8)
                if r.status_code != 200:
                    continue
                for day_b in r.json().get("gameWeek", []):
                    for g in day_b.get("games", []):
                        if g.get("gameType") == 2 and g.get("gameState") in ("FINAL", "OFF"):
                            gid = g["id"]
                            if gid not in seen:
                                seen.add(gid)
                                rows.append({"date": day_b["date"], "home": g["homeTeam"]["abbrev"], "away": g["awayTeam"]["abbrev"], "h_score": g["homeTeam"].get("score", 0), "a_score": g["awayTeam"].get("score", 0)})
            except Exception:
                continue

        b2b = set()
        yest = (now_utc - timedelta(days=1)).strftime("%Y-%m-%d")
        try:
            r_y = session.get(f"https://{nhl_host}/v1/score/{yest}", timeout=8)
            if r_y.status_code == 200:
                for g in r_y.json().get("games", []):
                    b2b.add(g["homeTeam"]["abbrev"])
                    b2b.add(g["awayTeam"]["abbrev"])
        except Exception:
            pass
        self.nhl_b2b = b2b

        special = {}
        try:
            st_host = "api." + "nhle" + ".com"
            id_map = {1:"NJD",2:"NYI",3:"NYR",4:"PHI",5:"PIT",6:"BOS",7:"BUF",8:"MTL",9:"OTT",10:"TOR",12:"CAR",13:"FLA",14:"TBL",15:"WSH",16:"CHI",17:"DET",18:"NSH",19:"STL",20:"CGY",21:"COL",22:"EDM",23:"VAN",24:"ANA",25:"DAL",26:"LAK",28:"SJS",29:"CBJ",30:"MIN",52:"WPG",54:"VGK",55:"SEA",59:"UTA"}
            r_pp = session.get(f"https://{st_host}/stats/rest/en/team/powerplay?sort=seasonId&dir=DESC&limit=32", timeout=10)
            r_pk = session.get(f"https://{st_host}/stats/rest/en/team/penaltykill?sort=seasonId&dir=DESC&limit=32", timeout=10)
            if r_pp.status_code == 200:
                for tm in r_pp.json().get("data", []):
                    ab = id_map.get(tm.get("teamId"), "")
                    if ab and tm.get("powerPlayPct") is not None:
                        special[ab] = {"pp": round(float(tm["powerPlayPct"]) * 100, 1), "pk": 80.0}
            if r_pk.status_code == 200:
                for tm in r_pk.json().get("data", []):
                    ab = id_map.get(tm.get("teamId"), "")
                    if ab and ab in special and tm.get("penaltyKillPct") is not None:
                        special[ab]["pk"] = round(float(tm["penaltyKillPct"]) * 100, 1)
        except Exception:
            pass
        self.nhl_special = special

        if rows:
            df = pd.DataFrame(rows).sort_values("date")
            stats = {}
            for tm, grp in df.groupby("home"):
                tail = grp.tail(8)
                stats[tm] = {"h_gf": tail["h_score"].mean(), "h_ga": tail["a_score"].mean()}
            for tm, grp in df.groupby("away"):
                tail = grp.tail(8)
                stats.setdefault(tm, {})
                stats[tm]["a_gf"] = tail["a_score"].mean()
                stats[tm]["a_ga"] = tail["h_score"].mean()
            self.nhl_stats = stats
        self.last_nhl_update = time.time()

    def analyze_nhl(self, home_abbr: str, away_abbr: str) -> dict:
        if "nhl_home_win" not in self.models:
            return {}
        self._refresh_nhl_stats()
        hs = self.nhl_stats.get(home_abbr, {"h_gf": 3.1, "h_ga": 2.9})
        aws = self.nhl_stats.get(away_abbr, {"a_gf": 2.9, "a_ga": 3.1})
        row = pd.DataFrame([{"home": home_abbr, "away": away_abbr, "h_gf": hs.get("h_gf", 3.1), "h_ga": hs.get("h_ga", 2.9), "a_gf": aws.get("a_gf", 2.9), "a_ga": aws.get("a_ga", 3.1)}])
        try:
            p_home = self.models["nhl_home_win"].predict_proba(row)[0][1] * 100
            p_o55 = self.models["nhl_over55"].predict_proba(row)[0][1] * 100
            notes = []
            if home_abbr in self.nhl_b2b:
                p_home = max(10.0, p_home - 4.0)
                notes.append(f"b2b дома {home_abbr} (-4%)")
            if away_abbr in self.nhl_b2b:
                p_home = min(90.0, p_home + 9.0)
                notes.append(f"b2b выезд {away_abbr} (+9% к П1)")
            sp_h = self.nhl_special.get(home_abbr, {"pp": 20.0, "pk": 80.0})
            sp_a = self.nhl_special.get(away_abbr, {"pp": 20.0, "pk": 80.0})
            notes.append(f"Реализация большинства: {sp_h['pp']}% / {sp_a['pp']}%")
            xg_est = (hs.get("h_gf", 3.1) + aws.get("a_ga", 3.1)) / 2 + (aws.get("a_gf", 2.9) + hs.get("h_ga", 2.9)) / 2
            return {"p_home": p_home, "p_o55": p_o55, "xg_est": xg_est, "notes": " | ".join(notes)}
        except Exception:
            return {}

    def predict_tennis(self, surface: str, level: str, best_of: int, rank_home: int, rank_away: int) -> str:
        if "tennis_match" not in self.models or not rank_home or not rank_away:
            return ""
        row = pd.DataFrame([{"surface": surface or "Hard", "tourney_level": level or "A", "best_of": int(best_of or 3), "rank_diff": int(rank_away) - int(rank_home)}])
        try:
            p1 = self.models["tennis_match"].predict_proba(row)[0][1] * 100
            fire = " 🔥" if max(p1, 100 - p1) >= 70 else ""
            return f"   └ 📊 Расчёт модели: Игрок 1 <b>{p1:.0f}%</b> | Игрок 2 <b>{100 - p1:.0f}%</b>{fire}"
        except Exception:
            return ""


    def format_fb_algo2(self, league_code: str, home_espn: str, away_espn: str, h_ru: str, a_ru: str) -> tuple[str, str, float, str]:
        res = self.analyze_football(league_code, home_espn, away_espn)
        if not res:
            return "", "", 0.0, ""
        p1, o25, oz, xg, notes = res["p_home"], res["p_o25"], res["p_btts"], res["xg_est"], res["notes"]
        p2 = max(5.0, min(85.0, (100.0 - p1) * 0.62))

        candidates = [
            ("П1", p1, f"перевес модели по форме хозяев и xG ({xg:.2f})"),
            ("ТБ 2.5", o25, f"высокий ожидаемый тотал xG {xg:.2f} при открытой обороне"),
            ("ОЗ (Да)", oz, f"обе команды стабильно создают моменты (xG {xg:.2f})"),
            ("П2", p2, f"слабая домашняя форма и фактор календаря ({notes})"),
        ]
        best_mkt, best_prob, reason = max(candidates, key=lambda x: x[1])
        fire = " 🔥" if best_prob >= 65 else ""

        block = (
            f"   ├ 🧠 <b>Алгоритм 2.0:</b> xG <b>{xg:.2f}</b> | {notes}\n"
            f"   ├ 📊 <b>Расчёт модели:</b> П1 <b>{p1:.0f}%</b> | ТБ2.5 <b>{o25:.0f}%</b> | ОЗ <b>{oz:.0f}%</b>\n"
            f"   └ 🎯 <b>Вердикт: {best_mkt} ({best_prob:.0f}%){fire}</b> — <i>{reason}</i>"
        )
        return block, best_mkt, best_prob, notes

    def format_nhl_algo2(self, home_abbr: str, away_abbr: str, h_ru: str, a_ru: str) -> tuple[str, str, float, str]:
        res = self.analyze_nhl(home_abbr, away_abbr)
        if not res:
            return "", "", 0.0, ""
        p1, o55, xg, notes = res["p_home"], res["p_o55"], res["xg_est"], res["notes"]
        p2 = 100.0 - p1

        sp_h = self.nhl_special.get(home_abbr, {"pp": 20.0, "pk": 80.0})
        sp_a = self.nhl_special.get(away_abbr, {"pp": 20.0, "pk": 80.0})
        pp_edge = ""
        if sp_h["pp"] >= 24.0 and sp_a["pk"] <= 78.0:
            pp_edge = f"перекос большинства {home_abbr} ({sp_h['pp']}% vs PK {sp_a['pk']}%)"
        elif sp_a["pp"] >= 24.0 and sp_h["pk"] <= 78.0:
            pp_edge = f"перекос большинства {away_abbr} ({sp_a['pp']}% vs PK {sp_h['pk']}%)"

        candidates = [
            ("П1", p1, pp_edge or f"домашний лёд + {notes}"),
            ("П2", p2, pp_edge or f"перевес гостей по форме и спецбригадам ({notes})"),
            ("ТБ 5.5", o55, f"ожидаемый темп {xg:.2f} шайб + спецбригады PP {sp_h['pp']}%/{sp_a['pp']}%"),
        ]
        best_mkt, best_prob, reason = max(candidates, key=lambda x: x[1])
        fire = " 🔥" if best_prob >= 62 else ""

        block = (
            f"   ├ 🧠 <b>Алгоритм 2.0:</b> xG <b>{xg:.2f}</b> | {notes}\n"
            f"   ├ 📊 <b>Расчёт модели:</b> П1 <b>{p1:.0f}%</b> | П2 <b>{p2:.0f}%</b> | ТБ5.5 <b>{o55:.0f}%</b>\n"
            f"   └ 🎯 <b>Вердикт: {best_mkt} ({best_prob:.0f}%){fire}</b> — <i>{reason}</i>"
        )
        return block, best_mkt, best_prob, notes

predictor = MLPredictor()
