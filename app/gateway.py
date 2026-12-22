from yookassa import Configuration, Payment, Refund

from app import config

Configuration.configure(config.YOOKASSA_SHOP_ID, config.YOOKASSA_SECRET_KEY)


def create_payment(amount, description, user_id):
    return Payment.create(
        {
            "amount": {"value": amount, "currency": "RUB"},
            "confirmation": {"type": "redirect", "return_url": config.RETURN_URL},
            "capture": True,
            "description": description,
            "metadata": {"user_id": user_id},
        }
    )


def get_payment(payment_id):
    return Payment.find_one(payment_id)


def refund(payment_id, amount):
    return Refund.create(
        {
            "payment_id": payment_id,
            "amount": {"value": amount, "currency": "RUB"},
        }
    )
