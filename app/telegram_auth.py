import hashlib
import hmac
import json
import time

from urllib.parse import parse_qsl


def validate_init_data(
    init_data: str,
    bot_token: str,
    max_age_seconds: int = 86400
):
    if not init_data:
        raise ValueError("Отсутствуют данные Telegram")

    if not bot_token:
        raise ValueError("BOT_TOKEN не настроен")

    try:
        pairs = parse_qsl(
            init_data,
            keep_blank_values=True,
            strict_parsing=True
        )

        data = dict(pairs)

        if len(data) != len(pairs):
            raise ValueError("Повторяющиеся параметры Telegram")

        received_hash = data.pop("hash", None)

        if not received_hash:
            raise ValueError("Отсутствует подпись Telegram")

        data_check_string = "\n".join(
            f"{key}={value}"
            for key, value in sorted(data.items())
        )

        secret_key = hmac.new(
            b"WebAppData",
            bot_token.encode("utf-8"),
            hashlib.sha256
        ).digest()

        calculated_hash = hmac.new(
            secret_key,
            data_check_string.encode("utf-8"),
            hashlib.sha256
        ).hexdigest()

        if not hmac.compare_digest(
            calculated_hash,
            received_hash
        ):
            raise ValueError("Неверная подпись Telegram")

        auth_date = int(data.get("auth_date", "0"))

        now = int(time.time())

        if auth_date <= 0:
            raise ValueError("Некорректная дата авторизации")

        if auth_date > now + 60:
            raise ValueError("Некорректная дата авторизации")

        if now - auth_date > max_age_seconds:
            raise ValueError("Срок авторизации истёк")

        user_data = json.loads(data.get("user", "{}"))

        user_id = user_data.get("id")

        if not isinstance(user_id, int) or user_id <= 0:
            raise ValueError("Не удалось определить пользователя Telegram")

        return {
            "user_id": user_id,
            "auth_date": auth_date,
            "user": user_data
        }

    except ValueError:
        raise

    except Exception:
        raise ValueError("Не удалось проверить данные Telegram")