import os
import asyncio
import logging
from datetime import datetime
import aiohttp
import pytz
from dotenv import load_dotenv
from apscheduler.schedulers.asyncio import AsyncIOScheduler

from db import init_db, get_accuracy_stats
from auditor import run_nightly_audit, retrain_models_job
from web_app import sync_all_web_cards
from modules.nhl import get_nhl_morning_summary, check_nhl_live
from modules.khl import get_khl_morning_summary, check_khl_live
from modules.football import get_football_morning_summary, check_football_live
from modules.tennis import get_tennis_morning_summary, check_tennis_live

try:
    from morning_scanner import run_morning_scan
except Exception:
    run_morning_scan = None

load_dotenv("/opt/sports_monitor/.env")
logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")

BOT_TOKEN = os.getenv("BOT_TOKEN")
CHAT_ID = os.getenv("CHAT_ID")
TZ = pytz.timezone(os.getenv("TIMEZONE", "Europe/Moscow"))
QUIET_START = int(os.getenv("QUIET_START_HOUR", 2))
QUIET_END = int(os.getenv("QUIET_END_HOUR", 7))

def is_quiet_hours() -> bool:
    now_hour = datetime.now(TZ).hour
    return QUIET_START <= now_hour < QUIET_END

async def send_telegram(session: aiohttp.ClientSession, text: str, force_sound: bool = False):
    if not text or not text.strip():
        return
    url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"
    silent = False if force_sound else is_quiet_hours()
    chunks, cur = [], ""
    for line in text.split("\n"):
        if len(cur) + len(line) + 1 > 3800:
            chunks.append(cur)
            cur = line
        else:
            cur = f"{cur}\n{line}" if cur else line
    if cur:
        chunks.append(cur)

    for idx, chunk in enumerate(chunks):
        payload = {
            "chat_id": CHAT_ID,
            "text": chunk,
            "parse_mode": "HTML",
            "disable_notification": silent if idx == 0 else True
        }
        try:
            async with session.post(url, json=payload, timeout=15) as resp:
                if resp.status != 200:
                    logging.error(f"Telegram API error {resp.status}: {await resp.text()}")
            await asyncio.sleep(0.35)
        except Exception as e:
            logging.error(f"Telegram send exception: {e}")

async def morning_job():
    await sync_all_web_cards()
    date_str = datetime.now(TZ).strftime("%d.%m.%Y")
    async with aiohttp.ClientSession() as session:
        header = (
            f"📊 <b>УТРЕННЯЯ СВОДКА | АЛГОРИТМ 2.0 + CATBOOST</b>\n"
            f"📅 Дата: <i>{date_str}</i>\n"
            f"📈 Точность модели (30 дн.): <b>{get_accuracy_stats(30)}</b>"
        )
        await send_telegram(session, header, force_sound=True)

        if os.getenv("ENABLE_NHL") == "true":
            await send_telegram(session, await get_nhl_morning_summary(session), force_sound=False)
        if os.getenv("ENABLE_KHL") == "true":
            await send_telegram(session, await get_khl_morning_summary(session), force_sound=False)
        if os.getenv("ENABLE_FOOTBALL") == "true":
            await send_telegram(session, await get_football_morning_summary(session), force_sound=False)
        if os.getenv("ENABLE_TENNIS") == "true":
            await send_telegram(session, await get_tennis_morning_summary(session), force_sound=False)

async def strategies_morning_job():
    if not run_morning_scan:
        logging.warning("Модуль morning_scanner не найден.")
        return
    try:
        loop = asyncio.get_running_loop()
        await loop.run_in_executor(None, run_morning_scan)
    except Exception as e:
        logging.error(f"Ошибка утреннего скана стратегий: {e}")

async def audit_job():
    async with aiohttp.ClientSession() as session:
        report = await run_nightly_audit(session)
        if report:
            await send_telegram(session, report, force_sound=False)

async def live_loop():
    async with aiohttp.ClientSession() as session:
        await send_telegram(session, "✅ <b>Sports Monitor запущен на Ubuntu VPS!</b>\nLive-триггеры активны.", force_sound=True)
        while True:
            try:
                tasks = []
                if os.getenv("ENABLE_NHL") == "true":
                    tasks.append(check_nhl_live(session))
                if os.getenv("ENABLE_KHL") == "true":
                    tasks.append(check_khl_live(session))
                if os.getenv("ENABLE_FOOTBALL") == "true":
                    tasks.append(check_football_live(session))
                if os.getenv("ENABLE_TENNIS") == "true":
                    tasks.append(check_tennis_live(session))

                results = await asyncio.gather(*tasks, return_exceptions=True)
                for res in results:
                    if isinstance(res, Exception):
                        logging.warning(f"[LIVE-LOOP] Ошибка чекера: {res}")
                    elif isinstance(res, list):
                        for alert in res:
                            await send_telegram(session, alert)
            except Exception as e:
                logging.error(f"[LIVE-LOOP CRITICAL] {e}")

            await asyncio.sleep(20)

async def main():
    init_db()
    async def match_center_daily_job():
        try:
            try:
                from auto_resolve_teams import run_auto_resolve
                import team_resolver
                ar = await asyncio.to_thread(run_auto_resolve)
                if ar.get("resolved", 0) > 0:
                    team_resolver._ALIAS_INDEX.clear()
                    logging.info(f"[AUTO-RESOLVE] Склеено команд: {ar['resolved']}, осталось в unknown: {ar['remaining']}")
            except Exception as e_ar:
                logging.error(f"[AUTO-RESOLVE ERROR] {e_ar}")
            from match_center_sync import run_daily_sync
            logging.info("[MC-SCHEDULER] Запуск ежедневной синхронизации Матч-центра (09:45 МСК)...")
            if datetime.now(TZ).weekday() not in (0, 3):
                await asyncio.to_thread(run_daily_sync, days_back=0, stats_limit=3)
            else:
                logging.info("[MC-SCHEDULER] Пн/Чт — пропускаем RapidAPI Sofascore для экономии квоты 480/мес.")
            if os.path.exists("/opt/sports_monitor/step1_khl_sync.py"):
                import subprocess
                await asyncio.to_thread(
                    subprocess.run,
                    ["/opt/sports_monitor/venv/bin/python", "/opt/sports_monitor/step1_khl_sync.py"],
                    check=False
                )
            if os.path.exists("/opt/sports_monitor/step2_nhl_sync.py"):
                await asyncio.to_thread(subprocess.run, ["/opt/sports_monitor/venv/bin/python", "/opt/sports_monitor/step2_nhl_sync.py"], check=False)
            if os.path.exists("/opt/sports_monitor/step3_fb_free_sync.py"):
                await asyncio.to_thread(subprocess.run, ["/opt/sports_monitor/venv/bin/python", "/opt/sports_monitor/step3_fb_free_sync.py"], check=False)
            logging.info("[MC-SCHEDULER] Синхронизация Матч-центра завершена.")
        except Exception as e:
            logging.error(f"[MC-SCHEDULER ERROR] {e}")

    scheduler = AsyncIOScheduler(timezone=TZ)
    scheduler.add_job(morning_job, "cron", hour=int(os.getenv("MORNING_HOUR", 10)), minute=int(os.getenv("MORNING_MINUTE", 0)))
    scheduler.add_job(strategies_morning_job, "cron", hour=9, minute=30)
    scheduler.add_job(match_center_daily_job, "cron", hour=8, minute=15, id="match_center_daily_job")
    scheduler.add_job(audit_job, "cron", hour=8, minute=30)
    scheduler.add_job(audit_job, "cron", hour=9, minute=15, id="late_audit_job")
    scheduler.add_job(retrain_models_job, "cron", day_of_week="sun", hour=5, minute=0)
    scheduler.add_job(audit_job, "cron", hour=16, minute=0, id="day_audit_job")
    scheduler.add_job(sync_all_web_cards, "cron", hour=18, minute=0, id="evening_web_sync_job")
    async def evening_khl_audit_job():
        if os.path.exists("/opt/sports_monitor/step1_khl_sync.py"):
            import subprocess
            await asyncio.to_thread(subprocess.run, ["/opt/sports_monitor/venv/bin/python", "/opt/sports_monitor/step1_khl_sync.py"], check=False)
        await audit_job()
    scheduler.add_job(evening_khl_audit_job, "cron", hour=23, minute=20, id="evening_khl_audit_job")
    scheduler.start()
    await live_loop()

if __name__ == "__main__":
    asyncio.run(main())
