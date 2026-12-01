"""Планировщик: раз в 10 секунд проверяет время и рассылает сообщения."""

import asyncio
import logging
import time
from datetime import datetime

from aiogram import Bot
from aiogram.exceptions import (
    TelegramBadRequest,
    TelegramForbiddenError,
    TelegramRetryAfter,
)

from db import Database
from timezones import resolve_timezone, tz_label

log = logging.getLogger(__name__)

CHECK_INTERVAL = 10  # секунд


class DailyScheduler:
    def __init__(self, bot: Bot, db: Database) -> None:
        self.bot = bot
        self.db = db
        self._task: asyncio.Task | None = None

    def start(self) -> None:
        self._task = asyncio.create_task(self._run(), name="daily-scheduler")

    async def stop(self) -> None:
        if self._task is None:
            return
        self._task.cancel()
        try:
            await self._task
        except asyncio.CancelledError:
            pass
        self._task = None

    async def _run(self) -> None:
        log.info("Планировщик запущен (проверка каждые %s сек.)", CHECK_INTERVAL)
        while True:
            try:
                await self.tick()
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("Ошибка в планировщике")
            await asyncio.sleep(CHECK_INTERVAL)

    async def tick(self) -> None:
        base = self.db.get_settings()

        if base.get("enabled") != "1":
            return

        tz = resolve_timezone(base.get("timezone", "Europe/Moscow"))
        now = datetime.now(tz)
        current_hm = now.strftime("%H:%M")
        today = now.date().isoformat()

        for kind, title in (("morning", "Доброе утро"), ("evening", "Спокойной ночи")):
            # Настройки читаем перед каждым сообщением: админ мог поменять
            # время, пока шла предыдущая рассылка. Время фиксируем на начало
            # проверки, чтобы второе сообщение не потерялось, если первая
            # рассылка длилась дольше минуты.
            settings = self.db.get_settings()
            if current_hm != settings.get(f"{kind}_time"):
                continue

            generation = settings.get(f"gen_{kind}", "0") or "0"
            last_date, _, last_generation = (
                settings.get(f"last_{kind}", "") or ""
            ).partition(":")
            last_generation = last_generation or "0"

            # Уже отправляли сегодня и расписание с тех пор не менялось.
            if last_date == today and last_generation == generation:
                continue

            # Помечаем ДО отправки, чтобы при сбое не было дублей.
            self.db.set_setting(f"last_{kind}", f"{today}:{generation}")
            log.info(
                "Отправка «%s» — %s (%s)",
                title,
                current_hm,
                tz_label(settings.get("timezone", "")),
            )
            await self.broadcast(settings.get(f"{kind}_text", ""), title)

        await self.check_ad()

    async def check_ad(self) -> None:
        """Разово отправить рекламу, если подошло её время."""
        settings = self.db.get_settings()
        raw = (settings.get("ad_at", "") or "").strip()
        if not raw:
            return
        try:
            due_at = int(raw)
        except (TypeError, ValueError):
            log.warning("Некорректное время рекламы %r — сброшено", raw)
            self.db.set_setting("ad_at", "")
            return

        if time.time() < due_at:
            return

        # Сбрасываем до отправки, чтобы реклама не ушла повторно.
        self.db.set_setting("ad_at", "")
        text = (settings.get("ad_text", "") or "").strip()
        if not text:
            log.warning("Реклама отменена: текст не задан")
            return

        log.info("Отправка рекламы")
        sent, failed = await self.broadcast(text, "Реклама")
        status = f"✅ Реклама отправлена: доставлено {sent}, ошибок {failed}."
        for admin_id in self.db.list_admins():
            try:
                await self.bot.send_message(admin_id, status)
            except Exception:  # noqa: BLE001
                pass

    async def broadcast(
        self,
        text: str,
        title: str = "",
        user_ids: list[int] | None = None,
    ) -> tuple[int, int]:
        """Отправить текст получателям. Возвращает (успешно, ошибок)."""
        if not text:
            return 0, 0

        targets = (
            list(user_ids)
            if user_ids is not None
            else [int(user["user_id"]) for user in self.db.list_users()]
        )

        sent = 0
        failed = 0
        for user_id in targets:
            result = await self._send_one(user_id, text)
            if result == "sent":
                sent += 1
            else:
                failed += 1
            await asyncio.sleep(0.05)

        log.info(
            "Рассылка «%s»: отправлено %s, ошибок %s",
            title or "сообщение",
            sent,
            failed,
        )
        return sent, failed

    async def _send_one(self, user_id: int, text: str) -> str:
        """Отправить один текст. Возвращает sent / blocked / failed."""
        try:
            await self.bot.send_message(user_id, text)
            return "sent"
        except TelegramRetryAfter as exc:
            await asyncio.sleep(exc.retry_after + 1)
            try:
                await self.bot.send_message(user_id, text)
                return "sent"
            except Exception as exc2:  # noqa: BLE001
                log.warning("Повторная отправка %s не удалась: %s", user_id, exc2)
                return "failed"
        except TelegramForbiddenError:
            self.db.deactivate_user(user_id)
            log.info("Пользователь %s заблокировал бота — отключён", user_id)
            return "blocked"
        except TelegramBadRequest as exc:
            log.warning("Не удалось отправить %s: %s", user_id, exc)
            error_text = str(exc).lower()
            if "chat not found" in error_text or "user not found" in error_text:
                self.db.deactivate_user(user_id)
                return "blocked"
            return "failed"
        except Exception as exc:  # noqa: BLE001
            log.warning("Не удалось отправить %s: %s", user_id, exc)
            return "failed"
