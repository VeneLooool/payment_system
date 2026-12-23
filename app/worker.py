import logging
import threading
import time
from datetime import datetime, timedelta, timezone

from app import config, db, gateway, notify

logger = logging.getLogger("payments")


def apply_payment_outcome(payment, response, now):
    status = response.status
    if status not in ("succeeded", "canceled"):
        return
    reason = None
    if status == "canceled" and response.cancellation_details:
        reason = response.cancellation_details.reason
    db.set_payment_status(payment["id"], status, reason)

    subscription = db.get_subscription(payment["subscription_id"]) if payment["subscription_id"] else None
    if subscription is None:
        notify.send(notify.payment_text(payment, status, reason), ok=(status == "succeeded"))
        return

    if subscription["status"] == "pending":
        apply_first_subscription_payment(subscription, payment, response, status, reason, now)
    else:
        apply_autocharge_result(subscription, payment["id"], status, reason, now)


def apply_first_subscription_payment(subscription, payment, response, status, reason, now):
    notify.send(notify.payment_text(payment, status, reason), ok=(status == "succeeded"))
    if status != "succeeded":
        db.stop_subscription(subscription["id"])
        notify.send(notify.subscription_stopped_text(subscription, "первый платеж отклонен"), ok=False)
        return

    payment_method = response.payment_method
    if payment_method is not None and payment_method.saved:
        next_charge_at = now + timedelta(seconds=config.SUBSCRIPTION_PERIOD_SECONDS)
        db.activate_subscription(subscription["id"], payment_method.id, next_charge_at.isoformat())
    else:
        db.stop_subscription(subscription["id"])
        notify.send(notify.subscription_stopped_text(subscription, "карта не сохранена"), ok=False)


def apply_autocharge_result(subscription, payment_id, status, reason, now):
    attempt = subscription["failed_attempts"] + 1
    if status == "succeeded":
        next_charge_at = now + timedelta(seconds=config.SUBSCRIPTION_PERIOD_SECONDS)
        db.schedule_next_charge(subscription["id"], next_charge_at.isoformat(), 0)
        notify.send(notify.autocharge_text(subscription, payment_id, status, None, attempt), ok=True)
        return
    handle_autocharge_failure(subscription, now, reason, payment_id, attempt)


def handle_autocharge_failure(subscription, now, reason, payment_id, attempt):
    if attempt < config.MAX_RETRIES:
        retry_at = now + timedelta(seconds=config.RETRY_DELAY_SECONDS)
        db.schedule_next_charge(subscription["id"], retry_at.isoformat(), attempt)
        notify.send(
            notify.autocharge_text(subscription, payment_id, "canceled", reason, attempt, retry_at),
            ok=False,
        )
    else:
        db.stop_subscription(subscription["id"], attempt)
        notify.send(notify.autocharge_text(subscription, payment_id, "canceled", reason, attempt), ok=False)
        notify.send(notify.subscription_stopped_text(subscription, "превышено число попыток"), ok=False)


def charge_subscription(subscription, now):
    db.clear_next_charge(subscription["id"])
    try:
        response = gateway.charge_saved(
            subscription["amount"],
            subscription["description"],
            subscription["payment_method_id"],
            subscription["user_id"],
        )
    except Exception:
        attempt = subscription["failed_attempts"] + 1
        handle_autocharge_failure(subscription, now, "gateway_error", None, attempt)
        return
    db.insert_payment(
        response.id,
        subscription["user_id"],
        subscription["amount"],
        subscription["description"],
        response.status,
        subscription_id=subscription["id"],
    )
    payment = db.get_payment(response.id)
    apply_payment_outcome(payment, response, now)


def tick(now):
    for payment in db.list_pending_payments():
        try:
            response = gateway.get_payment(payment["id"])
            apply_payment_outcome(payment, response, now)
        except Exception:
            logger.exception("ошибка обработки платежа %s", payment["id"])

    for subscription in db.list_due_subscriptions():
        next_charge_at = datetime.fromisoformat(subscription["next_charge_at"])
        if next_charge_at > now:
            continue
        try:
            charge_subscription(subscription, now)
        except Exception:
            logger.exception("ошибка списания по подписке %s", subscription["id"])


_stop = threading.Event()
_thread = None


def _loop():
    while not _stop.is_set():
        try:
            tick(datetime.now(timezone.utc))
        except Exception:
            logger.exception("ошибка в цикле опроса платежей")
        time.sleep(config.POLL_INTERVAL_SECONDS)


def start():
    global _thread
    _stop.clear()
    _thread = threading.Thread(target=_loop, daemon=True)
    _thread.start()


def stop():
    _stop.set()
