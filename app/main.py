from contextlib import asynccontextmanager
from decimal import Decimal

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel
from yookassa.domain.exceptions import ApiError

from app import db, gateway, notify, worker


class PaymentIn(BaseModel):
    user_id: str
    amount: str
    description: str


class RefundIn(BaseModel):
    amount: str | None = None


def gateway_error_text(exc):
    if isinstance(exc, ApiError) and exc.error and exc.error.description:
        return exc.error.description
    return str(exc)


@asynccontextmanager
async def lifespan(app: FastAPI):
    db.init_db()
    worker.start()
    yield
    worker.stop()


app = FastAPI(lifespan=lifespan)


@app.post("/payments")
def create_payment(body: PaymentIn):
    try:
        response = gateway.create_payment(body.amount, body.description, body.user_id)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=gateway_error_text(exc))
    db.insert_payment(response.id, body.user_id, body.amount, body.description, response.status)
    return {"payment_id": response.id, "confirmation_url": response.confirmation.confirmation_url}


@app.get("/payments/{payment_id}")
def read_payment(payment_id: str):
    payment = db.get_payment(payment_id)
    if payment is None:
        raise HTTPException(status_code=404, detail="платеж не найден")
    return payment


@app.post("/payments/{payment_id}/refund")
def refund_payment(payment_id: str, body: RefundIn = RefundIn()):
    payment = db.get_payment(payment_id)
    if payment is None:
        raise HTTPException(status_code=404, detail="платеж не найден")
    if payment["status"] != "succeeded":
        raise HTTPException(status_code=400, detail="возврат доступен только для успешного платежа")
    amount = body.amount or payment["amount"]
    try:
        response = gateway.refund(payment_id, amount)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=gateway_error_text(exc))
    reason = response.cancellation_details.reason if response.cancellation_details else None
    if response.status != "canceled":
        already = Decimal(payment["refunded_amount"]) if payment["refunded_amount"] else Decimal("0")
        total = already + Decimal(amount)
        db.set_refunded_amount(payment_id, str(total.quantize(Decimal("0.01"))))
    notify.send(notify.refund_text(payment, amount, response.status, reason), ok=(response.status != "canceled"))
    return {"refund_id": response.id, "status": response.status}
