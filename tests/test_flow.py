import logging
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from app import config, db, gateway, worker
from app.main import app


class FakeConfirmation:
    def __init__(self, url):
        self.confirmation_url = url


class FakeCancellationDetails:
    def __init__(self, reason):
        self.reason = reason


class FakePaymentMethod:
    def __init__(self, id, saved=True):
        self.id = id
        self.saved = saved


class FakeResponse:
    def __init__(self, id, status, confirmation=None, cancellation_details=None, payment_method=None):
        self.id = id
        self.status = status
        self.confirmation = confirmation
        self.cancellation_details = cancellation_details
        self.payment_method = payment_method


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", str(tmp_path / "test.db"))
    monkeypatch.setattr(config, "SUBSCRIPTION_PERIOD_SECONDS", 2592000)
    monkeypatch.setattr(config, "RETRY_DELAY_SECONDS", 86400)
    monkeypatch.setattr(config, "MAX_RETRIES", 3)
    db.init_db()
    return TestClient(app)


def create_pending_payment(client, monkeypatch, payment_id, amount="100.00", user_id="42"):
    monkeypatch.setattr(
        gateway,
        "create_payment",
        lambda amount, description, user_id, save_payment_method=False: FakeResponse(
            payment_id, "pending", confirmation=FakeConfirmation(f"https://pay.example/{payment_id}")
        ),
    )
    response = client.post(
        "/payments",
        json={"user_id": user_id, "amount": amount, "description": "заказ"},
    )
    assert response.status_code == 200
    return response.json()


def create_pending_subscription(client, monkeypatch, payment_id, amount="100.00", user_id="42"):
    monkeypatch.setattr(
        gateway,
        "create_payment",
        lambda amount, description, user_id, save_payment_method=False: FakeResponse(
            payment_id, "pending", confirmation=FakeConfirmation(f"https://pay.example/{payment_id}")
        ),
    )
    response = client.post(
        "/subscriptions",
        json={"user_id": user_id, "amount": amount, "description": "подписка"},
    )
    assert response.status_code == 200
    return response.json()


def activate_subscription(client, monkeypatch, payment_id, pm_id="pm_1", amount="100.00", user_id="42", now=None):
    now = now or datetime(2026, 1, 1, tzinfo=timezone.utc)
    body = create_pending_subscription(client, monkeypatch, payment_id, amount=amount, user_id=user_id)
    subscription_id = body["subscription_id"]
    monkeypatch.setattr(
        gateway,
        "get_payment",
        lambda pid: FakeResponse(pid, "succeeded", payment_method=FakePaymentMethod(pm_id, True)),
    )
    worker.tick(now)
    return subscription_id


def test_successful_payment_notifies_success(client, monkeypatch, caplog):
    caplog.set_level(logging.INFO, logger="payments")
    body = create_pending_payment(client, monkeypatch, "pay_1")
    assert body["payment_id"] == "pay_1"
    assert body["confirmation_url"] == "https://pay.example/pay_1"

    monkeypatch.setattr(gateway, "get_payment", lambda payment_id: FakeResponse(payment_id, "succeeded"))
    worker.tick(None)

    assert "успешно" in caplog.text

    payment = client.get("/payments/pay_1").json()
    assert payment["status"] == "succeeded"


def test_declined_payment_notifies_reason(client, monkeypatch, caplog):
    caplog.set_level(logging.INFO, logger="payments")
    create_pending_payment(client, monkeypatch, "pay_2")

    monkeypatch.setattr(
        gateway,
        "get_payment",
        lambda payment_id: FakeResponse(
            payment_id, "canceled", cancellation_details=FakeCancellationDetails("insufficient_funds")
        ),
    )
    worker.tick(None)

    assert "недостаточно средств на карте" in caplog.text
    assert "insufficient_funds" in caplog.text

    record = next(r for r in caplog.records if "pay_2" in r.message)
    assert record.levelname == "WARNING"

    payment = client.get("/payments/pay_2").json()
    assert payment["status"] == "canceled"
    assert payment["cancel_reason"] == "insufficient_funds"


def test_declined_payment_without_reason_says_not_specified(client, monkeypatch, caplog):
    caplog.set_level(logging.INFO, logger="payments")
    create_pending_payment(client, monkeypatch, "pay_2b")

    monkeypatch.setattr(gateway, "get_payment", lambda payment_id: FakeResponse(payment_id, "canceled"))
    worker.tick(None)

    assert "Причина: не указана" in caplog.text


def test_tick_continues_after_error(client, monkeypatch, caplog):
    caplog.set_level(logging.INFO, logger="payments")
    create_pending_payment(client, monkeypatch, "pay_5")
    create_pending_payment(client, monkeypatch, "pay_6")

    def flaky_get_payment(payment_id):
        if payment_id == "pay_5":
            raise RuntimeError("сеть недоступна")
        return FakeResponse(payment_id, "succeeded")

    monkeypatch.setattr(gateway, "get_payment", flaky_get_payment)
    worker.tick(None)

    pay6 = client.get("/payments/pay_6").json()
    assert pay6["status"] == "succeeded"

    pay5 = client.get("/payments/pay_5").json()
    assert pay5["status"] == "pending"

    error_records = [r for r in caplog.records if r.levelname == "ERROR"]
    assert any("pay_5" in r.message for r in error_records)


def test_refund_of_succeeded_payment(client, monkeypatch, caplog):
    caplog.set_level(logging.INFO, logger="payments")
    create_pending_payment(client, monkeypatch, "pay_3")
    monkeypatch.setattr(gateway, "get_payment", lambda payment_id: FakeResponse(payment_id, "succeeded"))
    worker.tick(None)

    monkeypatch.setattr(gateway, "refund", lambda payment_id, amount: FakeResponse("ref_1", "succeeded"))
    response = client.post("/payments/pay_3/refund", json={})
    assert response.status_code == 200
    assert response.json() == {"refund_id": "ref_1", "status": "succeeded"}
    assert "выполнен" in caplog.text

    payment = client.get("/payments/pay_3").json()
    assert payment["refunded_amount"] == "100.00"


def test_refund_amount_accumulates(client, monkeypatch):
    create_pending_payment(client, monkeypatch, "pay_3b")
    monkeypatch.setattr(gateway, "get_payment", lambda payment_id: FakeResponse(payment_id, "succeeded"))
    worker.tick(None)

    monkeypatch.setattr(gateway, "refund", lambda payment_id, amount: FakeResponse("ref_a", "succeeded"))
    client.post("/payments/pay_3b/refund", json={"amount": "30.00"})
    client.post("/payments/pay_3b/refund", json={"amount": "20.00"})

    payment = client.get("/payments/pay_3b").json()
    assert payment["refunded_amount"] == "50.00"


def test_refund_requires_succeeded_payment(client, monkeypatch):
    create_pending_payment(client, monkeypatch, "pay_4")
    response = client.post("/payments/pay_4/refund", json={})
    assert response.status_code == 400


def test_refund_gateway_error_returns_400(client, monkeypatch):
    create_pending_payment(client, monkeypatch, "pay_7")
    monkeypatch.setattr(gateway, "get_payment", lambda payment_id: FakeResponse(payment_id, "succeeded"))
    worker.tick(None)

    def failing_refund(payment_id, amount):
        raise RuntimeError("сумма больше платежа")

    monkeypatch.setattr(gateway, "refund", failing_refund)
    response = client.post("/payments/pay_7/refund", json={})
    assert response.status_code == 400
    assert "сумма больше платежа" in response.json()["detail"]


def test_create_payment_gateway_error_returns_502(client, monkeypatch):
    def failing_create(amount, description, user_id):
        raise RuntimeError("шлюз недоступен")

    monkeypatch.setattr(gateway, "create_payment", failing_create)
    response = client.post(
        "/payments",
        json={"user_id": "42", "amount": "100.00", "description": "заказ"},
    )
    assert response.status_code == 502
    assert "шлюз недоступен" in response.json()["detail"]


def test_subscription_first_payment_activates(client, monkeypatch, caplog):
    caplog.set_level(logging.INFO, logger="payments")
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    subscription_id = activate_subscription(client, monkeypatch, "pay_s1", pm_id="pm_1", now=now)

    sub = client.get(f"/subscriptions/{subscription_id}").json()["subscription"]
    assert sub["status"] == "active"
    assert sub["payment_method_id"] == "pm_1"
    expected_next = now + timedelta(seconds=config.SUBSCRIPTION_PERIOD_SECONDS)
    assert datetime.fromisoformat(sub["next_charge_at"]) == expected_next
    assert "успешно" in caplog.text


def test_subscription_not_activated_when_card_not_saved(client, monkeypatch, caplog):
    caplog.set_level(logging.INFO, logger="payments")
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    body = create_pending_subscription(client, monkeypatch, "pay_s2")
    subscription_id = body["subscription_id"]

    monkeypatch.setattr(
        gateway,
        "get_payment",
        lambda pid: FakeResponse(pid, "succeeded", payment_method=FakePaymentMethod("pm_2", False)),
    )
    worker.tick(now)

    sub = client.get(f"/subscriptions/{subscription_id}").json()["subscription"]
    assert sub["status"] == "stopped"
    assert sub["payment_method_id"] is None
    assert "карта не сохранена" in caplog.text


def test_subscription_first_payment_declined_stops(client, monkeypatch, caplog):
    caplog.set_level(logging.INFO, logger="payments")
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    body = create_pending_subscription(client, monkeypatch, "pay_s3")
    subscription_id = body["subscription_id"]

    monkeypatch.setattr(
        gateway,
        "get_payment",
        lambda pid: FakeResponse(pid, "canceled", cancellation_details=FakeCancellationDetails("card_expired")),
    )
    worker.tick(now)

    sub = client.get(f"/subscriptions/{subscription_id}").json()["subscription"]
    assert sub["status"] == "stopped"
    assert "истек срок действия карты" in caplog.text


def test_autocharge_decline_schedules_retry(client, monkeypatch, caplog):
    caplog.set_level(logging.INFO, logger="payments")
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    subscription_id = activate_subscription(client, monkeypatch, "pay_s4", pm_id="pm_4", now=now)

    charge_now = now + timedelta(seconds=config.SUBSCRIPTION_PERIOD_SECONDS)
    monkeypatch.setattr(
        gateway,
        "charge_saved",
        lambda amount, description, payment_method_id, user_id: FakeResponse(
            "pay_s4_c1", "canceled", cancellation_details=FakeCancellationDetails("insufficient_funds")
        ),
    )
    caplog.clear()
    worker.tick(charge_now)

    sub = client.get(f"/subscriptions/{subscription_id}").json()["subscription"]
    assert sub["failed_attempts"] == 1
    expected_retry = charge_now + timedelta(seconds=config.RETRY_DELAY_SECONDS)
    assert datetime.fromisoformat(sub["next_charge_at"]) == expected_retry

    assert "подписка #" in caplog.text
    assert "попытка 1 из 3" in caplog.text
    assert "недостаточно средств" in caplog.text
    assert "Следующая попытка" in caplog.text


def test_autocharge_retry_success_resets_failed_attempts(client, monkeypatch):
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    subscription_id = activate_subscription(client, monkeypatch, "pay_s5", pm_id="pm_5", now=now)

    charge_now = now + timedelta(seconds=config.SUBSCRIPTION_PERIOD_SECONDS)
    monkeypatch.setattr(
        gateway,
        "charge_saved",
        lambda amount, description, payment_method_id, user_id: FakeResponse(
            "pay_s5_c1", "canceled", cancellation_details=FakeCancellationDetails("insufficient_funds")
        ),
    )
    worker.tick(charge_now)

    retry_now = datetime.fromisoformat(db.get_subscription(subscription_id)["next_charge_at"])
    monkeypatch.setattr(
        gateway,
        "charge_saved",
        lambda amount, description, payment_method_id, user_id: FakeResponse("pay_s5_c2", "succeeded"),
    )
    worker.tick(retry_now)

    sub = client.get(f"/subscriptions/{subscription_id}").json()["subscription"]
    assert sub["failed_attempts"] == 0
    expected_next = retry_now + timedelta(seconds=config.SUBSCRIPTION_PERIOD_SECONDS)
    assert datetime.fromisoformat(sub["next_charge_at"]) == expected_next


def test_three_declines_stop_subscription(client, monkeypatch, caplog):
    caplog.set_level(logging.INFO, logger="payments")
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    subscription_id = activate_subscription(client, monkeypatch, "pay_s6", pm_id="pm_6", now=now)

    counter = {"n": 0}

    def declining_charge(amount, description, payment_method_id, user_id):
        counter["n"] += 1
        return FakeResponse(
            f"pay_s6_c{counter['n']}", "canceled", cancellation_details=FakeCancellationDetails("general_decline")
        )

    monkeypatch.setattr(gateway, "charge_saved", declining_charge)

    for _ in range(3):
        sub = db.get_subscription(subscription_id)
        charge_at = datetime.fromisoformat(sub["next_charge_at"])
        worker.tick(charge_at)

    sub = client.get(f"/subscriptions/{subscription_id}").json()["subscription"]
    assert sub["status"] == "stopped"
    assert sub["next_charge_at"] is None
    assert sub["failed_attempts"] == 3
    assert "остановлена" in caplog.text


def test_autocharge_gateway_exception_counts_as_failed_attempt(client, monkeypatch, caplog):
    caplog.set_level(logging.INFO, logger="payments")
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    subscription_id = activate_subscription(client, monkeypatch, "pay_s7", pm_id="pm_7", now=now)

    charge_now = now + timedelta(seconds=config.SUBSCRIPTION_PERIOD_SECONDS)

    def failing_charge(amount, description, payment_method_id, user_id):
        raise RuntimeError("сеть недоступна")

    monkeypatch.setattr(gateway, "charge_saved", failing_charge)
    worker.tick(charge_now)

    sub = client.get(f"/subscriptions/{subscription_id}").json()["subscription"]
    assert sub["failed_attempts"] == 1
    expected_retry = charge_now + timedelta(seconds=config.RETRY_DELAY_SECONDS)
    assert datetime.fromisoformat(sub["next_charge_at"]) == expected_retry
    assert "ошибка шлюза" in caplog.text


def test_autocharge_not_duplicated_while_pending(client, monkeypatch):
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    subscription_id = activate_subscription(client, monkeypatch, "pay_s8", pm_id="pm_8", now=now)

    monkeypatch.setattr(gateway, "get_payment", lambda pid: FakeResponse(pid, "pending"))

    charge_now = now + timedelta(seconds=config.SUBSCRIPTION_PERIOD_SECONDS)
    calls = []

    def pending_charge(amount, description, payment_method_id, user_id):
        calls.append(1)
        return FakeResponse("pay_s8_c1", "pending")

    monkeypatch.setattr(gateway, "charge_saved", pending_charge)
    worker.tick(charge_now)
    worker.tick(charge_now)

    assert len(calls) == 1
    sub = db.get_subscription(subscription_id)
    assert sub["next_charge_at"] is None
    payments = client.get(f"/subscriptions/{subscription_id}").json()["payments"]
    assert any(p["id"] == "pay_s8_c1" and p["status"] == "pending" for p in payments)
