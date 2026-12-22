import logging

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


class FakeResponse:
    def __init__(self, id, status, confirmation=None, cancellation_details=None):
        self.id = id
        self.status = status
        self.confirmation = confirmation
        self.cancellation_details = cancellation_details


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", str(tmp_path / "test.db"))
    db.init_db()
    return TestClient(app)


def create_pending_payment(client, monkeypatch, payment_id, amount="100.00", user_id="42"):
    monkeypatch.setattr(
        gateway,
        "create_payment",
        lambda amount, description, user_id: FakeResponse(
            payment_id, "pending", confirmation=FakeConfirmation(f"https://pay.example/{payment_id}")
        ),
    )
    response = client.post(
        "/payments",
        json={"user_id": user_id, "amount": amount, "description": "заказ"},
    )
    assert response.status_code == 200
    return response.json()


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
