"""Конфигурация бота: читается из .env и переменных окружения."""

import os
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()

# Необязательно: список Telegram ID администраторов через запятую.
# Если пусто, админом автоматически станет первый, кто напишет /start.
ADMIN_IDS = {
    int(part.strip())
    for part in os.getenv("ADMIN_IDS", "").split(",")
    if part.strip().lstrip("-").isdigit()
}

_db_path = Path(os.getenv("DB_PATH", "data/bot.db"))
DB_PATH = _db_path if _db_path.is_absolute() else BASE_DIR / _db_path

DEFAULT_TIMEZONE = os.getenv("DEFAULT_TIMEZONE", "Europe/Moscow").strip() or "Europe/Moscow"

# Значения по умолчанию. Применяются только при первом запуске:
# дальше всё хранится в базе и меняется из админ-панели.
DEFAULT_SETTINGS = {
    "morning_time": os.getenv("DEFAULT_MORNING_TIME", "08:00"),
    "evening_time": os.getenv("DEFAULT_EVENING_TIME", "22:00"),
    "morning_text": os.getenv(
        "DEFAULT_MORNING_TEXT",
        "☀️ Доброе утро!\n\n"
        "Пусть этот день принесёт хорошие новости, лёгкие решения "
        "и приятные встречи. Хорошего дня!",
    ),
    "evening_text": os.getenv(
        "DEFAULT_EVENING_TEXT",
        "🌙 Спокойной ночи!\n\n"
        "Пусть день завершится спокойно, а сон будет крепким. "
        "Отдыхайте и набирайтесь сил. До завтра!",
    ),
    "timezone": DEFAULT_TIMEZONE,
    "enabled": "1",
    "last_morning": "",
    "last_evening": "",
    "gen_morning": "0",
    "gen_evening": "0",
    "ad_text": "",
    "ad_at": "",
}
