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


def test_refund_requires_succeeded_payment(client, monkeypatch):
    create_pending_payment(client, monkeypatch, "pay_4")
    response = client.post("/payments/pay_4/refund", json={})
    assert response.status_code == 400
