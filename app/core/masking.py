"""Masking helpers so banking details never reach logs, the DB or API responses in full."""

SENSITIVE_KEYS = {
    "bank_account_number",
    "vpa",
    "beneficiary_phone",
    "beneficiary_email",
    "card_token",
    "card_cryptogram",
    # Payment Gateway / Easy Split payloads
    "account_number",
    "upi_payer_account_number",
    "upi_id",
    "pan",
    "uidai",
    "phone",
    "email",
    "customer_phone",
    "customer_email",
    "payment_session_id",
}

VPA_KEYS = {"vpa", "upi_id"}
EMAIL_KEYS = {"beneficiary_email", "email", "customer_email"}


def mask_account_number(number: str | None) -> str | None:
    if not number:
        return None
    return "X" * max(len(number) - 4, 2) + number[-4:]


def mask_vpa(vpa: str | None) -> str | None:
    if not vpa:
        return None
    handle, _, bank = vpa.partition("@")
    return f"{handle[:2]}***@{bank}" if bank else f"{handle[:2]}***"


def mask_value(key: str, value):
    if not isinstance(value, str) or not value:
        return value
    if key in VPA_KEYS:
        return mask_vpa(value)
    if key == "payment_session_id":
        return "<redacted>"
    if key in EMAIL_KEYS:
        name, _, domain = value.partition("@")
        return f"{name[:1]}***@{domain}"
    return mask_account_number(value)


# Returns a copy of a provider payload with sensitive fields masked
def redact(data):
    if isinstance(data, dict):
        return {
            key: mask_value(key, value) if key in SENSITIVE_KEYS else redact(value)
            for key, value in data.items()
        }
    if isinstance(data, list):
        return [redact(item) for item in data]
    return data
