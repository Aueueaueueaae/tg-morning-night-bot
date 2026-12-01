"""Хендлеры: пользовательская часть и админ-панель."""

import html
import logging
import re
import time
from datetime import datetime, timedelta

from aiogram import F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)

from db import Database
from scheduler import DailyScheduler
from timezones import TZ_OPTIONS, resolve_timezone, tz_label

log = logging.getLogger(__name__)
router = Router()

TIME_RE = re.compile(r"^(\d{1,2})[:.\s](\d{2})$")
USER_ID_RE = re.compile(r"^\d{1,20}$")

MORNING = "morning"
EVENING = "evening"


class Form(StatesGroup):
    waiting_time = State()
    waiting_text = State()
    waiting_add_user = State()
    waiting_remove_user = State()
    waiting_ad_text = State()
    waiting_ad_timer = State()
    waiting_ad_time = State()


# ---------------------------------------------------------------- утилиты


def telegram_len(text: str) -> int:
    """Длина текста в единицах, которыми считает Telegram (UTF-16)."""
    return len(text.encode("utf-16-le")) // 2


def panel_text(db: Database) -> str:
    settings = db.get_settings()
    status = "🟢 работает" if settings["enabled"] == "1" else "🔴 на паузе"
    return (
        "🛠 <b>Админ-панель</b>\n\n"
        f"Статус: {status}\n"
        f"🌅 Доброе утро: <b>{settings['morning_time']}</b>\n"
        f"🌙 Спокойной ночи: <b>{settings['evening_time']}</b>\n"
        f"🌍 Часовой пояс: <b>{html.escape(tz_label(settings['timezone']))}</b>\n"
        f"👥 Получателей: <b>{db.count_users()}</b>\n"
        f"📢 Реклама: {'запланирована' if settings.get('ad_at') else 'нет'}\n\n"
        "Бот отправляет оба сообщения каждый день сам, каждое в своё время. "
        "Время можно менять в любой момент — изменения применятся сразу."
    )


def panel_kb(db: Database) -> InlineKeyboardMarkup:
    settings = db.get_settings()
    enabled = settings["enabled"] == "1"
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text=f"🌅 Доброе утро — {settings['morning_time']}",
                    callback_data="set:morning",
                )
            ],
            [
                InlineKeyboardButton(
                    text=f"🌙 Спокойной ночи — {settings['evening_time']}",
                    callback_data="set:evening",
                )
            ],
            [
                InlineKeyboardButton(
                    text="📢 Реклама"
                    + (" (запланирована)" if settings.get("ad_at") else ""),
                    callback_data="ad:menu",
                )
            ],
            [
                InlineKeyboardButton(text="📝 Текст утра", callback_data="text:morning"),
                InlineKeyboardButton(text="📝 Текст ночи", callback_data="text:evening"),
            ],
            [
                InlineKeyboardButton(
                    text=f"👥 Получатели: {db.count_users()}", callback_data="users"
                ),
                InlineKeyboardButton(text="🌍 Часовой пояс", callback_data="tz"),
            ],
            [
                InlineKeyboardButton(
                    text="⏸ Поставить на паузу" if enabled else "▶️ Включить",
                    callback_data="toggle",
                ),
                InlineKeyboardButton(text="📤 Тест", callback_data="test"),
            ],
            [InlineKeyboardButton(text="🔄 Обновить", callback_data="menu")],
        ]
    )


def cancel_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="✖️ Отмена", callback_data="cancel")]
        ]
    )


def users_view(db: Database) -> tuple[str, InlineKeyboardMarkup]:
    users = db.list_users()
    lines = ["👥 <b>Получатели</b>", f"Активных: <b>{len(users)}</b>", ""]
    if users:
        for index, user in enumerate(users[:30], start=1):
            name = html.escape(user["full_name"] or "без имени")
            username = f" @{user['username']}" if user["username"] else ""
            lines.append(f"{index}. {name}{username} — <code>{user['user_id']}</code>")
        if len(users) > 30:
            lines.append(f"…и ещё {len(users) - 30}")
    else:
        lines.append(
            "Пока никого. Пользователь попадает в список автоматически, "
            "как только нажмёт /start."
        )

    keyboard = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="➕ Добавить по ID", callback_data="useradd"),
                InlineKeyboardButton(text="➖ Удалить по ID", callback_data="userdel"),
            ],
            [InlineKeyboardButton(text="⬅️ Назад", callback_data="menu")],
        ]
    )
    return "\n".join(lines), keyboard


def timezones_kb() -> InlineKeyboardMarkup:
    buttons = [
        InlineKeyboardButton(text=label, callback_data=f"tzset:{name}")
        for name, label in TZ_OPTIONS.items()
    ]
    rows = [buttons[i : i + 2] for i in range(0, len(buttons), 2)]
    rows.append([InlineKeyboardButton(text="⬅️ Назад", callback_data="menu")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def format_dt(ts: int, tz_name: str) -> str:
    dt = datetime.fromtimestamp(ts, resolve_timezone(tz_name))
    return dt.strftime("%d.%m.%Y %H:%M")


def ad_cancel_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="✖️ Отмена", callback_data="ad:menu")]
        ]
    )


def ad_confirm_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="✅ Да, отправить всем", callback_data="ad:now_yes"
                )
            ],
            [InlineKeyboardButton(text="⬅️ Назад", callback_data="ad:menu")],
        ]
    )


def ad_timer_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="5 минут", callback_data="ad:delay:5"),
                InlineKeyboardButton(text="15 минут", callback_data="ad:delay:15"),
            ],
            [
                InlineKeyboardButton(text="30 минут", callback_data="ad:delay:30"),
                InlineKeyboardButton(text="1 час", callback_data="ad:delay:60"),
            ],
            [
                InlineKeyboardButton(text="3 часа", callback_data="ad:delay:180"),
                InlineKeyboardButton(text="24 часа", callback_data="ad:delay:1440"),
            ],
            [
                InlineKeyboardButton(
                    text="✍️ Своё число минут", callback_data="ad:timer_custom"
                )
            ],
            [InlineKeyboardButton(text="⬅️ Назад", callback_data="ad:menu")],
        ]
    )


def ad_view(db: Database) -> tuple[str, InlineKeyboardMarkup]:
    settings = db.get_settings()
    text = (settings.get("ad_text", "") or "").strip()
    raw = (settings.get("ad_at", "") or "").strip()
    tz_name = settings.get("timezone", "Europe/Moscow")

    scheduled = False
    status = "не запланирована"
    if raw:
        try:
            ts = int(raw)
        except ValueError:
            ts = 0
        if ts:
            status = (
                f"запланирована на <b>{format_dt(ts, tz_name)}</b> "
                f"({html.escape(tz_label(tz_name))})"
            )
            scheduled = True

    if text:
        preview = html.escape(text[:500]) + ("…" if len(text) > 500 else "")
    else:
        preview = "<i>текст не задан</i>"

    lines = [
        "📢 <b>Реклама</b>",
        "",
        f"Статус: {status}",
        f"👥 Получателей: <b>{db.count_users()}</b>",
        "",
        "Текст:",
        preview,
        "",
        "Отправляется только по вашему запуску — один раз, без ежедневного повтора.",
    ]
    if settings.get("enabled") != "1":
        lines += [
            "",
            "⚠️ Основная рассылка на паузе — реклама не отправится, пока не включите.",
        ]

    rows = [
        [InlineKeyboardButton(text="✏️ Изменить текст", callback_data="ad:text")],
        [InlineKeyboardButton(text="🚀 Отправить сейчас", callback_data="ad:now")],
        [
            InlineKeyboardButton(text="⏱ Таймер", callback_data="ad:timer"),
            InlineKeyboardButton(text="🕒 На время", callback_data="ad:time"),
        ],
    ]
    if scheduled:
        rows.append(
            [
                InlineKeyboardButton(
                    text="❌ Отменить запланированную", callback_data="ad:cancel"
                )
            ]
        )
    rows.append([InlineKeyboardButton(text="⬅️ Назад", callback_data="menu")])
    return "\n".join(lines), InlineKeyboardMarkup(inline_keyboard=rows)


async def show_ad(event: Message | CallbackQuery, db: Database) -> None:
    text, keyboard = ad_view(db)
    if isinstance(event, CallbackQuery):
        await safe_edit(event.message, text, reply_markup=keyboard, parse_mode="HTML")
    else:
        await event.answer(text, reply_markup=keyboard, parse_mode="HTML")


async def show_menu(event: Message | CallbackQuery, db: Database) -> None:
    text = panel_text(db)
    keyboard = panel_kb(db)
    if isinstance(event, CallbackQuery):
        await safe_edit(event.message, text, reply_markup=keyboard, parse_mode="HTML")
    else:
        await event.answer(text, reply_markup=keyboard, parse_mode="HTML")


async def safe_edit(message: Message, text: str, **kwargs) -> None:
    """edit_text, который не падает, если сообщение не изменилось."""
    try:
        await message.edit_text(text, **kwargs)
    except TelegramBadRequest:
        pass


async def ensure_admin(event: CallbackQuery, db: Database) -> bool:
    if db.is_admin(event.from_user.id):
        return True
    await event.answer("⛔ Нет доступа", show_alert=True)
    return False


# ---------------------------------------------------------------- старт


@router.message(CommandStart())
async def cmd_start(message: Message, state: FSMContext, db: Database) -> None:
    user = message.from_user
    await state.clear()

    # Первый, кто написал боту, становится администратором.
    # Надёжнее заранее указать ADMIN_IDS в .env.
    if db.claim_admin_if_empty(user.id):
        log.warning("Администратор не был задан — назначен user_id=%s", user.id)

    db.add_user(user.id, user.username, user.full_name)

    if db.is_admin(user.id):
        await show_menu(message, db)
    else:
        await message.answer(
            "✅ Готово! Вы подписаны на ежедневные сообщения.\n"
            "От вас ничего не требуется."
        )


@router.message(Command("admin"))
async def cmd_admin(message: Message, state: FSMContext, db: Database) -> None:
    await state.clear()
    if db.is_admin(message.from_user.id):
        await show_menu(message, db)


# ---------------------------------------------------------------- админ-панель


@router.callback_query(F.data == "menu")
async def cb_menu(callback: CallbackQuery, db: Database) -> None:
    if not await ensure_admin(callback, db):
        return
    await show_menu(callback, db)
    await callback.answer()


@router.callback_query(F.data == "toggle")
async def cb_toggle(callback: CallbackQuery, db: Database) -> None:
    if not await ensure_admin(callback, db):
        return
    new_value = "0" if db.get_setting("enabled", "1") == "1" else "1"
    db.set_setting("enabled", new_value)
    await show_menu(callback, db)
    await callback.answer(
        "▶️ Рассылка включена" if new_value == "1" else "⏸ Рассылка на паузе"
    )


@router.callback_query(F.data == "test")
async def cb_test(callback: CallbackQuery, db: Database) -> None:
    if not await ensure_admin(callback, db):
        return
    settings = db.get_settings()
    try:
        await callback.bot.send_message(
            callback.from_user.id, settings["morning_text"]
        )
        await callback.bot.send_message(
            callback.from_user.id, settings["evening_text"]
        )
        await callback.answer("📤 Оба сообщения отправлены вам")
    except Exception as exc:  # noqa: BLE001
        log.warning("Тестовая отправка не удалась: %s", exc)
        await callback.answer("Не удалось отправить сообщения", show_alert=True)


# ---------------------------------------------------------------- время


@router.callback_query(F.data.startswith("set:"))
async def cb_set_time(
    callback: CallbackQuery, state: FSMContext, db: Database
) -> None:
    if not await ensure_admin(callback, db):
        return
    kind = callback.data.split(":", 1)[1]
    if kind not in (MORNING, EVENING):
        await callback.answer()
        return

    await state.set_state(Form.waiting_time)
    await state.update_data(kind=kind)

    title = "утреннего" if kind == MORNING else "вечернего"
    current = db.get_setting(f"{kind}_time", "08:00")
    await safe_edit(
        callback.message,
        f"⏰ Введите время <b>{title}</b> сообщения в формате <b>ЧЧ:ММ</b>.\n\n"
        f"Сейчас: <b>{current}</b>\n"
        "Например: <code>08:00</code> или <code>21:30</code>",
        reply_markup=cancel_kb(),
        parse_mode="HTML",
    )
    await callback.answer()


@router.message(Form.waiting_time, F.text)
async def save_time(message: Message, state: FSMContext, db: Database) -> None:
    if not db.is_admin(message.from_user.id):
        return

    match = TIME_RE.match(message.text.strip())
    if not match:
        await message.answer(
            "❌ Не понял. Отправьте время в формате <b>ЧЧ:ММ</b>, "
            "например <code>08:00</code>.",
            reply_markup=cancel_kb(),
            parse_mode="HTML",
        )
        return

    hours, minutes = int(match.group(1)), int(match.group(2))
    if hours > 23 or minutes > 59:
        await message.answer(
            "❌ Такого времени не бывает. Часы 00–23, минуты 00–59.",
            reply_markup=cancel_kb(),
        )
        return

    data = await state.get_data()
    kind = data.get("kind", MORNING)
    value = f"{hours:02d}:{minutes:02d}"

    settings = db.get_settings()
    old_value = settings.get(f"{kind}_time", "")
    changed = value != old_value

    if changed:
        # Новое «поколение» расписания: даже если сегодня уже отправляли,
        # сообщение должно уйти ещё раз в новое время.
        try:
            generation = int(settings.get(f"gen_{kind}", "0") or "0")
        except ValueError:
            generation = 0
        db.set_setting(f"gen_{kind}", generation + 1)

    db.set_setting(f"{kind}_time", value)
    await state.clear()

    tz = resolve_timezone(settings.get("timezone", "Europe/Moscow"))
    now = datetime.now(tz)
    last_date = (settings.get(f"last_{kind}", "") or "").partition(":")[0]
    already_today = last_date == now.date().isoformat()

    label = "🌅 Доброе утро" if kind == MORNING else "🌙 Спокойной ночи"
    if not changed:
        text = f"ℹ️ Время не изменилось: {label} — <b>{value}</b>."
    elif already_today and value >= now.strftime("%H:%M"):
        text = (
            f"✅ {label} теперь в <b>{value}</b>. Сегодня оно уже отправлялось, "
            f"поэтому придёт ещё раз в <b>{value}</b>."
        )
    elif already_today:
        text = (
            f"✅ {label} теперь в <b>{value}</b>. Сегодня оно уже отправлялось, "
            "а новое время уже прошло — повторно сегодня не придёт, только завтра."
        )
    else:
        text = f"✅ {label} теперь в <b>{value}</b>."

    await message.answer(text, parse_mode="HTML")
    await show_menu(message, db)


@router.message(Form.waiting_time)
async def bad_time_input(message: Message) -> None:
    await message.answer(
        "Пожалуйста, отправьте время текстом, например <code>08:00</code>.",
        reply_markup=cancel_kb(),
        parse_mode="HTML",
    )


# ---------------------------------------------------------------- текст сообщения


@router.callback_query(F.data.startswith("text:"))
async def cb_set_text(
    callback: CallbackQuery, state: FSMContext, db: Database
) -> None:
    if not await ensure_admin(callback, db):
        return
    kind = callback.data.split(":", 1)[1]
    if kind not in (MORNING, EVENING):
        await callback.answer()
        return

    await state.set_state(Form.waiting_text)
    await state.update_data(kind=kind)

    current = db.get_setting(f"{kind}_text", "") or ""
    preview = current[:400] + ("…" if len(current) > 400 else "")
    title = "утреннего" if kind == MORNING else "вечернего"
    await safe_edit(callback.message, 
        f"📝 Пришлите новый текст <b>{title}</b> сообщения.\n\n"
        f"Текущий текст:\n<i>{html.escape(preview)}</i>",
        reply_markup=cancel_kb(),
        parse_mode="HTML",
    )
    await callback.answer()


@router.message(Form.waiting_text, F.text)
async def save_text(message: Message, state: FSMContext, db: Database) -> None:
    if not db.is_admin(message.from_user.id):
        return

    text = message.text or ""
    if telegram_len(text) > 4096:
        await message.answer(
            "❌ Слишком длинный текст: Telegram принимает до 4096 символов.",
            reply_markup=cancel_kb(),
        )
        return

    data = await state.get_data()
    kind = data.get("kind", MORNING)
    db.set_setting(f"{kind}_text", text)
    await state.clear()

    label = "утреннего" if kind == MORNING else "вечернего"
    await message.answer(f"✅ Текст {label} сообщения обновлён.")
    await show_menu(message, db)


@router.message(Form.waiting_text)
async def bad_text_input(message: Message) -> None:
    await message.answer(
        "Нужен именно текст. Отправьте сообщение текстом или нажмите «Отмена».",
        reply_markup=cancel_kb(),
    )


# ---------------------------------------------------------------- часовой пояс


@router.callback_query(F.data == "tz")
async def cb_timezone(callback: CallbackQuery, db: Database) -> None:
    if not await ensure_admin(callback, db):
        return
    settings = db.get_settings()
    await safe_edit(callback.message, 
        "🌍 <b>Часовой пояс</b>\n\n"
        f"Сейчас: <b>{html.escape(tz_label(settings['timezone']))}</b>\n\n"
        "Выберите город, по времени которого бот будет отправлять сообщения:",
        reply_markup=timezones_kb(),
        parse_mode="HTML",
    )
    await callback.answer()


@router.callback_query(F.data.startswith("tzset:"))
async def cb_set_timezone(callback: CallbackQuery, db: Database) -> None:
    if not await ensure_admin(callback, db):
        return
    name = callback.data.split(":", 1)[1]
    if name not in TZ_OPTIONS:
        await callback.answer("Неизвестный часовой пояс", show_alert=True)
        return
    db.set_setting("timezone", name)
    await show_menu(callback, db)
    await callback.answer(f"Часовой пояс: {tz_label(name)}")


# ---------------------------------------------------------------- получатели


@router.callback_query(F.data == "users")
async def cb_users(callback: CallbackQuery, db: Database) -> None:
    if not await ensure_admin(callback, db):
        return
    text, keyboard = users_view(db)
    await safe_edit(callback.message, text, reply_markup=keyboard, parse_mode="HTML")
    await callback.answer()


@router.callback_query(F.data == "useradd")
async def cb_user_add(callback: CallbackQuery, state: FSMContext, db: Database) -> None:
    if not await ensure_admin(callback, db):
        return
    await state.set_state(Form.waiting_add_user)
    await safe_edit(callback.message, 
        "➕ Пришлите Telegram ID пользователя, которого нужно добавить.\n\n"
        "Узнать ID можно, переслав сообщение пользователя боту "
        "@userinfobot.\n\n"
        "⚠️ Пользователь должен хотя бы раз нажать /start у этого бота — "
        "иначе Telegram не даст ему написать.",
        reply_markup=cancel_kb(),
    )
    await callback.answer()


@router.message(Form.waiting_add_user, F.text)
async def save_user_add(message: Message, state: FSMContext, db: Database) -> None:
    if not db.is_admin(message.from_user.id):
        return
    raw = message.text.strip()
    if not USER_ID_RE.match(raw):
        await message.answer(
            "❌ Нужен числовой Telegram ID, например <code>123456789</code>.",
            reply_markup=cancel_kb(),
            parse_mode="HTML",
        )
        return

    user_id = int(raw)
    db.add_user_manual(user_id)
    await state.clear()
    await message.answer(f"✅ ID <code>{user_id}</code> добавлен.", parse_mode="HTML")
    text, keyboard = users_view(db)
    await message.answer(text, reply_markup=keyboard, parse_mode="HTML")


@router.message(Form.waiting_add_user)
async def bad_user_add(message: Message) -> None:
    await message.answer(
        "Отправьте числовой ID или нажмите «Отмена».", reply_markup=cancel_kb()
    )


@router.callback_query(F.data == "userdel")
async def cb_user_del(callback: CallbackQuery, state: FSMContext, db: Database) -> None:
    if not await ensure_admin(callback, db):
        return
    await state.set_state(Form.waiting_remove_user)
    await safe_edit(callback.message, 
        "➖ Пришлите Telegram ID пользователя, которого нужно убрать из рассылки.",
        reply_markup=cancel_kb(),
    )
    await callback.answer()


@router.message(Form.waiting_remove_user, F.text)
async def save_user_del(message: Message, state: FSMContext, db: Database) -> None:
    if not db.is_admin(message.from_user.id):
        return
    raw = message.text.strip()
    if not USER_ID_RE.match(raw):
        await message.answer(
            "❌ Нужен числовой Telegram ID.", reply_markup=cancel_kb()
        )
        return

    user_id = int(raw)
    removed = db.remove_user(user_id)
    await state.clear()
    await message.answer(
        "✅ Пользователь удалён." if removed else "Такого ID в списке не было."
    )
    text, keyboard = users_view(db)
    await message.answer(text, reply_markup=keyboard, parse_mode="HTML")


@router.message(Form.waiting_remove_user)
async def bad_user_del(message: Message) -> None:
    await message.answer(
        "Отправьте числовой ID или нажмите «Отмена».", reply_markup=cancel_kb()
    )


@router.callback_query(F.data == "cancel")
async def cb_cancel(
    callback: CallbackQuery, state: FSMContext, db: Database
) -> None:
    if not await ensure_admin(callback, db):
        return
    await state.clear()
    await show_menu(callback, db)
    await callback.answer("Отменено")


# ---------------------------------------------------------------- реклама


@router.callback_query(F.data == "ad:menu")
async def cb_ad_menu(
    callback: CallbackQuery, state: FSMContext, db: Database
) -> None:
    if not await ensure_admin(callback, db):
        return
    await state.clear()
    await show_ad(callback, db)
    await callback.answer()


@router.callback_query(F.data == "ad:text")
async def cb_ad_text(
    callback: CallbackQuery, state: FSMContext, db: Database
) -> None:
    if not await ensure_admin(callback, db):
        return
    await state.set_state(Form.waiting_ad_text)
    current = (db.get_setting("ad_text", "") or "").strip()
    preview = html.escape(current[:400]) + ("…" if len(current) > 400 else "")
    if not current:
        preview = "<i>пока не задан</i>"
    await safe_edit(
        callback.message,
        "✏️ Пришлите текст рекламного сообщения.\n\n"
        f"Текущий текст:\n{preview}",
        reply_markup=ad_cancel_kb(),
        parse_mode="HTML",
    )
    await callback.answer()


@router.callback_query(F.data == "ad:now")
async def cb_ad_now(callback: CallbackQuery, db: Database) -> None:
    if not await ensure_admin(callback, db):
        return
    text = (db.get_setting("ad_text", "") or "").strip()
    if not text:
        await callback.answer("Сначала задайте текст рекламы", show_alert=True)
        return
    preview = html.escape(text[:500]) + ("…" if len(text) > 500 else "")
    await safe_edit(
        callback.message,
        "⚠️ <b>Отправить рекламу всем получателям сейчас?</b>\n\n"
        f"Получателей: <b>{db.count_users()}</b>\n\n"
        f"{preview}\n\n"
        "Запланированная реклама, если была, будет отменена.",
        reply_markup=ad_confirm_kb(),
        parse_mode="HTML",
    )
    await callback.answer()


@router.callback_query(F.data == "ad:now_yes")
async def cb_ad_now_yes(
    callback: CallbackQuery, db: Database, scheduler: DailyScheduler
) -> None:
    if not await ensure_admin(callback, db):
        return
    text = (db.get_setting("ad_text", "") or "").strip()
    if not text:
        await callback.answer("Сначала задайте текст рекламы", show_alert=True)
        return

    db.set_setting("ad_at", "")
    await callback.answer("Отправляю рекламу…")
    sent, failed = await scheduler.broadcast(text, "Реклама")
    await callback.message.answer(
        f"✅ Реклама отправлена.\n"
        f"Доставлено: <b>{sent}</b>\nОшибок: <b>{failed}</b>",
        parse_mode="HTML",
    )
    await show_ad(callback, db)


@router.callback_query(F.data == "ad:timer")
async def cb_ad_timer(callback: CallbackQuery, db: Database) -> None:
    if not await ensure_admin(callback, db):
        return
    await safe_edit(
        callback.message,
        "⏱ Через сколько отправить рекламу?",
        reply_markup=ad_timer_kb(),
    )
    await callback.answer()


@router.callback_query(F.data == "ad:time")
async def cb_ad_time(
    callback: CallbackQuery, state: FSMContext, db: Database
) -> None:
    if not await ensure_admin(callback, db):
        return
    await state.set_state(Form.waiting_ad_time)
    tz_name = db.get_setting("timezone", "Europe/Moscow") or "Europe/Moscow"
    await safe_edit(
        callback.message,
        "🕒 Введите время отправки рекламы в формате <b>ЧЧ:ММ</b>.\n\n"
        "Если сегодня это время уже прошло, реклама уйдёт завтра. "
        f"Часовой пояс: <b>{html.escape(tz_label(tz_name))}</b>.",
        reply_markup=ad_cancel_kb(),
        parse_mode="HTML",
    )
    await callback.answer()


@router.callback_query(F.data == "ad:timer_custom")
async def cb_ad_timer_custom(
    callback: CallbackQuery, state: FSMContext, db: Database
) -> None:
    if not await ensure_admin(callback, db):
        return
    await state.set_state(Form.waiting_ad_timer)
    await safe_edit(
        callback.message,
        "⏱ Через сколько минут отправить рекламу?\n"
        "Пришлите число от 1 до 10080 (7 дней).",
        reply_markup=ad_cancel_kb(),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("ad:delay:"))
async def cb_ad_delay(callback: CallbackQuery, db: Database) -> None:
    if not await ensure_admin(callback, db):
        return
    try:
        minutes = int(callback.data.rsplit(":", 1)[1])
    except (IndexError, ValueError):
        await callback.answer("Некорректный таймер", show_alert=True)
        return
    if not 1 <= minutes <= 10080:
        await callback.answer("Некорректный таймер", show_alert=True)
        return

    text = (db.get_setting("ad_text", "") or "").strip()
    if not text:
        await callback.answer("Сначала задайте текст рекламы", show_alert=True)
        return

    ts = int(time.time()) + minutes * 60
    db.set_setting("ad_at", str(ts))
    await show_ad(callback, db)
    tz_name = db.get_setting("timezone", "Europe/Moscow") or "Europe/Moscow"
    await callback.answer(f"Запланировано на {format_dt(ts, tz_name)}")


@router.callback_query(F.data == "ad:cancel")
async def cb_ad_cancel(callback: CallbackQuery, db: Database) -> None:
    if not await ensure_admin(callback, db):
        return
    db.set_setting("ad_at", "")
    await show_ad(callback, db)
    await callback.answer("Запланированная реклама отменена")


@router.message(Form.waiting_ad_text, F.text)
async def save_ad_text(message: Message, state: FSMContext, db: Database) -> None:
    if not db.is_admin(message.from_user.id):
        return
    text = message.text or ""
    if not text.strip():
        await message.answer(
            "❌ Текст не может быть пустым.", reply_markup=ad_cancel_kb()
        )
        return
    if telegram_len(text) > 4096:
        await message.answer(
            "❌ Слишком длинный текст: Telegram принимает до 4096 символов.",
            reply_markup=ad_cancel_kb(),
        )
        return

    db.set_setting("ad_text", text)
    await state.clear()
    await message.answer("✅ Текст рекламы обновлён.")
    await show_ad(message, db)


@router.message(Form.waiting_ad_text)
async def bad_ad_text(message: Message) -> None:
    await message.answer(
        "Нужен текст рекламного сообщения. Отправьте его текстом.",
        reply_markup=ad_cancel_kb(),
    )


@router.message(Form.waiting_ad_timer, F.text)
async def save_ad_timer(message: Message, state: FSMContext, db: Database) -> None:
    if not db.is_admin(message.from_user.id):
        return
    raw = message.text.strip()
    if not raw.isdigit():
        await message.answer(
            "❌ Пришлите число минут, например <code>30</code>.",
            reply_markup=ad_cancel_kb(),
            parse_mode="HTML",
        )
        return
    minutes = int(raw)
    if not 1 <= minutes <= 10080:
        await message.answer(
            "❌ Допустимо от 1 до 10080 минут (7 дней).",
            reply_markup=ad_cancel_kb(),
        )
        return

    text = (db.get_setting("ad_text", "") or "").strip()
    if not text:
        await state.clear()
        await message.answer("⚠️ Сначала задайте текст рекламы.")
        await show_ad(message, db)
        return

    ts = int(time.time()) + minutes * 60
    db.set_setting("ad_at", str(ts))
    await state.clear()
    tz_name = db.get_setting("timezone", "Europe/Moscow") or "Europe/Moscow"
    await message.answer(
        f"✅ Реклама запланирована на <b>{format_dt(ts, tz_name)}</b>.",
        parse_mode="HTML",
    )
    await show_ad(message, db)


@router.message(Form.waiting_ad_timer)
async def bad_ad_timer(message: Message) -> None:
    await message.answer(
        "Отправьте число минут или нажмите «Отмена».",
        reply_markup=ad_cancel_kb(),
    )


@router.message(Form.waiting_ad_time, F.text)
async def save_ad_time(message: Message, state: FSMContext, db: Database) -> None:
    if not db.is_admin(message.from_user.id):
        return
    match = TIME_RE.match(message.text.strip())
    if not match:
        await message.answer(
            "❌ Не понял. Отправьте время в формате <b>ЧЧ:ММ</b>, "
            "например <code>19:30</code>.",
            reply_markup=ad_cancel_kb(),
            parse_mode="HTML",
        )
        return

    hours, minutes = int(match.group(1)), int(match.group(2))
    if hours > 23 or minutes > 59:
        await message.answer(
            "❌ Такого времени не бывает. Часы 00–23, минуты 00–59.",
            reply_markup=ad_cancel_kb(),
        )
        return

    text = (db.get_setting("ad_text", "") or "").strip()
    if not text:
        await state.clear()
        await message.answer("⚠️ Сначала задайте текст рекламы.")
        await show_ad(message, db)
        return

    tz_name = db.get_setting("timezone", "Europe/Moscow") or "Europe/Moscow"
    now = datetime.now(resolve_timezone(tz_name))
    send_at = now.replace(hour=hours, minute=minutes, second=0, microsecond=0)
    if send_at <= now:
        send_at += timedelta(days=1)

    ts = int(send_at.timestamp())
    db.set_setting("ad_at", str(ts))
    await state.clear()
    await message.answer(
        f"✅ Реклама запланирована на <b>{format_dt(ts, tz_name)}</b>.",
        parse_mode="HTML",
    )
    await show_ad(message, db)


@router.message(Form.waiting_ad_time)
async def bad_ad_time(message: Message) -> None:
    await message.answer(
        "Отправьте время в формате <b>ЧЧ:ММ</b> или нажмите «Отмена».",
        reply_markup=ad_cancel_kb(),
        parse_mode="HTML",
    )


# ---------------------------------------------------------------- прочее


@router.message()
async def fallback(message: Message, db: Database) -> None:
    # У обычных пользователей функционала нет — молчим.
    if db.is_admin(message.from_user.id):
        await message.answer("Панель управления: /start")
