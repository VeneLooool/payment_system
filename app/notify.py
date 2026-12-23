import logging

from app import config

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)

logger = logging.getLogger("payments")

REASONS = {
    "insufficient_funds": "недостаточно средств на карте",
    "card_expired": "истек срок действия карты",
    "3d_secure_failed": "не пройдена проверка 3-D Secure",
    "fraud_suspected": "платеж похож на мошеннический",
    "invalid_card_number": "неверный номер карты",
    "invalid_csc": "неверный код CVC",
    "call_issuer": "банк просит обратиться в поддержку",
    "general_decline": "банк отклонил платеж без уточнения причины",
    "issuer_unavailable": "банк недоступен",
    "payment_method_limit_exceeded": "превышен лимит операций по карте",
    "country_forbidden": "платежи из этой страны не принимаются",
    "expired_on_confirmation": "истекло время на подтверждение платежа",
    "canceled_by_merchant": "платеж отменен магазином",
    "permission_revoked": "автоплатежи по этой карте запрещены пользователем",
    "internal_timeout": "технический сбой на стороне платежного шлюза",
    "payment_method_restricted": "этим способом нельзя провести такой платеж",
    "deal_expired": "истек срок действия сделки",
    "identification_required": "нужна идентификация пользователя",
    "unsupported_mobile_operator": "оператор не поддерживает оплату с баланса телефона",
    "gateway_error": "ошибка шлюза",
}


def reason_text(reason):
    if not reason:
        return ""
    return REASONS.get(reason, reason)


def send(text, ok=True):
    if ok:
        logger.info(text)
    else:
        logger.warning(text)


def decline_reason_line(reason):
    if reason:
        return f"Причина: {reason_text(reason)} ({reason})"
    return "Причина: не указана"


def payment_text(payment, status, reason):
    lines = [f"Платеж {payment['id']}: {payment['amount']} RUB, user {payment['user_id']}"]
    if status == "succeeded":
        lines.append("Статус: успешно")
    else:
        lines.append("Статус: отклонен")
        lines.append(decline_reason_line(reason))
    return "\n".join(lines)


def refund_text(payment, amount, status, reason=None):
    status_text = {"succeeded": "выполнен", "canceled": "отклонен", "pending": "в обработке"}.get(status, status)
    lines = [f"Возврат по платежу {payment['id']}: {amount} RUB", f"Статус: {status_text}"]
    if status == "canceled":
        lines.append(decline_reason_line(reason))
    return "\n".join(lines)


def autocharge_text(subscription, payment_id, status, reason, attempt, retry_at=None):
    label = f"Платеж {payment_id}" if payment_id else "Списание"
    header = (
        f"{label}: {subscription['amount']} RUB, user {subscription['user_id']}, "
        f"подписка #{subscription['id']}, попытка {attempt} из {config.MAX_RETRIES}"
    )
    lines = [header]
    if status == "succeeded":
        lines.append("Статус: успешно")
    else:
        lines.append("Статус: отклонен")
        lines.append(decline_reason_line(reason))
        if retry_at:
            lines.append(f"Следующая попытка: {retry_at.astimezone().strftime('%d.%m.%Y %H:%M')}")
    return "\n".join(lines)


def subscription_stopped_text(subscription, reason):
    return f"Подписка #{subscription['id']} остановлена. {reason}"
