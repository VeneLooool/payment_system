from yookassa import Configuration, Payment, Refund

from app import config

Configuration.configure(config.YOOKASSA_SHOP_ID, config.YOOKASSA_SECRET_KEY)


def create_payment(amount, description, user_id, save_payment_method=False):
    params = {
        "amount": {"value": amount, "currency": "RUB"},
        "confirmation": {"type": "redirect", "return_url": config.RETURN_URL},
        "capture": True,
        "description": description,
        "metadata": {"user_id": user_id},
    }
    if save_payment_method:
        params["save_payment_method"] = True
    return Payment.create(params)


def charge_saved(amount, description, payment_method_id, user_id):
    return Payment.create(
        {
            "amount": {"value": amount, "currency": "RUB"},
            "capture": True,
            "payment_method_id": payment_method_id,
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
