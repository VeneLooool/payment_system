import threading
import time
from datetime import datetime, timezone

from app import config, db, gateway, notify


def apply_payment_result(payment, response):
    status = response.status
    if status not in ("succeeded", "canceled"):
        return
    reason = None
    if status == "canceled" and response.cancellation_details:
        reason = response.cancellation_details.reason
    db.set_payment_status(payment["id"], status, reason)
    notify.send(notify.payment_text(payment, status, reason), ok=(status == "succeeded"))


def tick(now):
    for payment in db.list_pending_payments():
        response = gateway.get_payment(payment["id"])
        apply_payment_result(payment, response)


_stop = threading.Event()
_thread = None


def _loop():
    while not _stop.is_set():
        tick(datetime.now(timezone.utc))
        time.sleep(config.POLL_INTERVAL_SECONDS)


def start():
    global _thread
    _stop.clear()
    _thread = threading.Thread(target=_loop, daemon=True)
    _thread.start()


def stop():
    _stop.set()
