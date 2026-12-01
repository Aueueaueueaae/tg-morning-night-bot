"""Точка входа: запуск бота в режиме long polling."""

import asyncio
import logging
import sys

from aiogram import Bot, Dispatcher
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import BotCommand

import handlers
from config import ADMIN_IDS, BOT_TOKEN, DB_PATH
from db import Database
from scheduler import DailyScheduler


def setup_logging() -> None:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except Exception:  # noqa: BLE001
            pass

    handlers_list: list[logging.Handler] = [
        logging.StreamHandler(sys.stdout),
        logging.FileHandler(DB_PATH.parent / "bot.log", encoding="utf-8"),
    ]
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)-7s | %(name)s | %(message)s",
        handlers=handlers_list,
    )
    logging.getLogger("aiogram.event").setLevel(logging.WARNING)


async def main() -> None:
    if not BOT_TOKEN:
        raise SystemExit(
            "Не задан BOT_TOKEN. Скопируйте .env.example в .env и вставьте токен."
        )

    db = Database(DB_PATH)
    db.init()
    db.ensure_admins(ADMIN_IDS)

    bot = Bot(token=BOT_TOKEN)
    dispatcher = Dispatcher(storage=MemoryStorage())
    dispatcher["db"] = db

    scheduler = DailyScheduler(bot, db)
    dispatcher["scheduler"] = scheduler
    scheduler.start()

    dispatcher.include_router(handlers.router)

    try:
        await bot.set_my_commands(
            [BotCommand(command="start", description="Открыть панель / подписаться")]
        )
        await bot.delete_webhook(drop_pending_updates=True)
    except Exception as exc:  # noqa: BLE001
        logging.warning("Подготовка бота не удалась: %s", exc)

    me = None
    try:
        me = await bot.get_me()
        logging.info("Бот @%s запущен", me.username)
    except Exception as exc:  # noqa: BLE001
        logging.warning("getMe не удался: %s", exc)

    logging.info("Админов в базе: %s", ", ".join(str(i) for i in ADMIN_IDS) or "назначатся при /start")

    try:
        await dispatcher.start_polling(bot)
    finally:
        await scheduler.stop()
        await bot.session.close()
        logging.info("Бот остановлен")


if __name__ == "__main__":
    setup_logging()
    try:
        asyncio.run(main())
    except (KeyboardInterrupt, SystemExit) as exc:
        if isinstance(exc, SystemExit) and exc.code:
            print(exc.code)
