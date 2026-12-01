"""Часовые пояса.

На Linux/macOS используется системная база IANA (zoneinfo).
На Windows без пакета tzdata работает запасной вариант — фиксированное
смещение UTC для каждой зоны из списка ниже.
"""

from datetime import timedelta, timezone, tzinfo

try:
    from zoneinfo import ZoneInfo
except ImportError:  # Python < 3.9
    ZoneInfo = None  # type: ignore[assignment]

# Пункты меню: ключ -> подпись. Ключ хранится в базе.
TZ_OPTIONS: dict[str, str] = {
    "Europe/Kaliningrad": "Калининград (UTC+2)",
    "Europe/Kyiv": "Киев (UTC+2)",
    "Europe/Moscow": "Москва (UTC+3)",
    "Europe/Minsk": "Минск (UTC+3)",
    "Asia/Tbilisi": "Тбилиси (UTC+4)",
    "Asia/Yerevan": "Ереван (UTC+4)",
    "Asia/Dubai": "Дубай (UTC+4)",
    "Asia/Yekaterinburg": "Екатеринбург (UTC+5)",
    "Asia/Almaty": "Алматы (UTC+5)",
    "Asia/Tashkent": "Ташкент (UTC+5)",
    "Asia/Novosibirsk": "Новосибирск (UTC+7)",
    "Asia/Vladivostok": "Владивосток (UTC+10)",
    "UTC": "UTC (UTC+0)",
}

# Запасные смещения на случай, если база IANA недоступна (Windows).
FALLBACK_OFFSETS: dict[str, int] = {
    "Europe/Kaliningrad": 2,
    "Europe/Kyiv": 2,
    "Europe/Moscow": 3,
    "Europe/Minsk": 3,
    "Asia/Tbilisi": 4,
    "Asia/Yerevan": 4,
    "Asia/Dubai": 4,
    "Asia/Yekaterinburg": 5,
    "Asia/Almaty": 5,
    "Asia/Tashkent": 5,
    "Asia/Novosibirsk": 7,
    "Asia/Vladivostok": 10,
    "UTC": 0,
}


def resolve_timezone(name: str) -> tzinfo:
    """Вернуть tzinfo по имени зоны, с откатом на фиксированное смещение."""
    if ZoneInfo is not None:
        try:
            return ZoneInfo(name)
        except Exception:
            pass
    offset = FALLBACK_OFFSETS.get(name, 3)
    return timezone(timedelta(hours=offset), name)


def tz_label(name: str) -> str:
    """Человекочитаемая подпись часового пояса."""
    return TZ_OPTIONS.get(name, name)
