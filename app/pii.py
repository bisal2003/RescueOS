from __future__ import annotations

import hashlib
import re
from typing import Iterable

PHONE_RE = re.compile(r"(?:\+?91[\s\-]?)?[6-9]\d{9}\b")
EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}\b")
UPI_RE = re.compile(r"\b[A-Za-z0-9.\-_]{2,}@[a-zA-Z]{2,}\b")
CARD_RE = re.compile(r"\b(?:\d[\s\-]?){12,16}\b")
OTP_RE = re.compile(r"(?i)\b(?:otp|pin|cvv)\s*(?:is|:)?\s*\d{3,6}\b")
COORD_RE = re.compile(r"\b\d{1,2}\.\d{4,7}\s*,\s*\d{2,3}\.\d{4,7}\b")


def hash_pii(value: str) -> str:
    return hashlib.sha256(value.strip().lower().encode("utf-8")).hexdigest()[:24]


def mask_phone(phone: str) -> str:
    digits = re.sub(r"\D", "", phone or "")
    if len(digits) >= 4:
        return "*" * max(6, len(digits) - 4) + digits[-4:]
    return "[PHONE_MASKED]"


def sanitize_text(
    text: str,
    customer_name: str = "",
    customer_phone: str = "",
    stored_line1: str = "",
) -> str:
    """
    Mask PII (phones, emails, UPI IDs, card numbers, OTPs, customer name, stored street address)
    before sending prompts to external LLMs or writing application logs.
    Preserves delivery-relevant tokens (city, pincode, landmark, slot) needed by NLU.
    """
    if not text:
        return ""
    masked = text
    if customer_phone:
        digits = re.sub(r"\D", "", customer_phone)
        if len(digits) >= 10:
            masked = masked.replace(digits[-10:], "[PHONE_1]")
            masked = masked.replace(customer_phone, "[PHONE_1]")
    masked = PHONE_RE.sub("[PHONE_1]", masked)
    masked = EMAIL_RE.sub("[EMAIL_1]", masked)
    masked = UPI_RE.sub("[UPI_1]", masked)
    masked = CARD_RE.sub("[CARD_1]", masked)
    masked = OTP_RE.sub("[CREDENTIAL_REDACTED]", masked)
    masked = COORD_RE.sub("[COORDINATES_REDACTED]", masked)

    if customer_name and len(customer_name.strip()) >= 3:
        pattern = re.compile(re.escape(customer_name.strip()), re.IGNORECASE)
        masked = pattern.sub("[CUSTOMER_NAME]", masked)
        for part in customer_name.strip().split():
            if len(part) >= 4:
                masked = re.sub(rf"\b{re.escape(part)}\b", "[NAME_PART]", masked, flags=re.IGNORECASE)

    if stored_line1 and len(stored_line1.strip()) >= 6:
        masked = re.sub(re.escape(stored_line1.strip()), "[STORED_ADDRESS]", masked, flags=re.IGNORECASE)

    return masked


def contains_raw_pii(text: str, known_values: Iterable[str] = ()) -> bool:
    """Guardrail check used by tests and RescueBench to assert zero PII leaks in logs/prompts."""
    if not text:
        return False
    if PHONE_RE.search(text) or EMAIL_RE.search(text) or CARD_RE.search(text):
        return True
    lower = text.lower()
    for val in known_values:
        v = (val or "").strip().lower()
        if len(v) >= 5 and v in lower:
            return True
    return False
