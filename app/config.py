import os
from pathlib import Path

from dotenv import dotenv_values

BASE_DIR = Path(__file__).resolve().parent.parent
ENV_VALUES = dotenv_values(BASE_DIR / ".env")


def _get(name, default=None):
    if name in os.environ:
        return os.environ[name]
    value = ENV_VALUES.get(name)
    if value:
        return value
    return default


YOOKASSA_SHOP_ID = _get("YOOKASSA_SHOP_ID")
YOOKASSA_SECRET_KEY = _get("YOOKASSA_SECRET_KEY")
RETURN_URL = _get("RETURN_URL", "http://localhost:8000/docs")
DB_PATH = _get("DB_PATH", "payments.db")
POLL_INTERVAL_SECONDS = int(_get("POLL_INTERVAL_SECONDS", "10"))
SUBSCRIPTION_PERIOD_SECONDS = int(_get("SUBSCRIPTION_PERIOD_SECONDS", "2592000"))
RETRY_DELAY_SECONDS = int(_get("RETRY_DELAY_SECONDS", "86400"))
MAX_RETRIES = int(_get("MAX_RETRIES", "3"))
