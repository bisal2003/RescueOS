from __future__ import annotations

from typing import Any, Literal
from pydantic import BaseModel, Field


# --- Exact Automated Evaluation API Contracts ---
class EvalStartRequest(BaseModel):
    awb: str
    tms_api_key: str


class EvalMessageOut(BaseModel):
    text: str


class EvalStartResponse(BaseModel):
    conversation_id: str
    messages: list[EvalMessageOut]


class EvalTurnRequest(BaseModel):
    text: str


class EvalTurnResponse(BaseModel):
    messages: list[EvalMessageOut]


# --- Internal Structured NLU Output ---
IntentType = Literal[
    "reattempt",
    "address_update",
    "prepaid",
    "rto",
    "confirm",
    "reject_proposal",
    "opt_out",
    "abuse",
    "redirect",
    "no_promise",
    "discrepancy_claim",
    "human_request",
    "unclear",
]


class NLUResult(BaseModel):
    intent: IntentType = "unclear"
    language: Literal["en", "hi", "hinglish", "ta"] = "en"
    day_offset: int | None = None
    slot: Literal["morning", "afternoon", "evening"] | None = None
    availability_note: str | None = None
    availability: dict[str, Any] | None = None
    line1: str | None = None
    landmark: str | None = None
    city: str | None = None
    pincode: str | None = None
    invalid_pincode: str | None = None
    digipin: str | None = None
    rto_reason: str | None = None
    discrepancy_detected: bool = False
    discrepancy_note: str | None = None
    confidence: float = 0.9
    tokens_in: int = 0
    tokens_out: int = 0


# --- Ops Console & Web Chat Schemas ---
class WebChatStartRequest(BaseModel):
    awb: str


class WebChatTurnRequest(BaseModel):
    text: str


class HumanMessageRequest(BaseModel):
    text: str
    operator_name: str = "Fatima (Ops)"


class BrandConfigUpdate(BaseModel):
    tone: Literal["warm", "professional", "concise"] = "warm"
    allowed_languages: list[str] = Field(default_factory=lambda: ["en", "hi", "hinglish", "ta"])
    allow_reattempt: bool = True
    allow_address_update: bool = True
    allow_prepaid_switch: bool = True
    reminder_delay_minutes: int = 30
    escalate_disputes_immediately: bool = False
    allow_voice_fallback: bool = True


class DigipinAttachRequest(BaseModel):
    digipin: str | None = None
    lat: float | None = None
    lon: float | None = None


class VoiceFallbackSimulateRequest(BaseModel):
    customer_answered: bool = True
    spoken_response: str | None = None


class DeliveryOutcomeRequest(BaseModel):
    outcome: Literal["VERIFIED_DELIVERED", "REPEAT_NDR", "PENDING"]
    note: str = ""


class ChaosConfigUpdate(BaseModel):
    inject_5xx_rate: float = 0.0
    drop_next_write_response: bool = False
    force_429_next: bool = False


class CreateSandboxNDRRequest(BaseModel):
    reason_code: str = "ADDRESS_ISSUE"
    courier_remark: str | None = None
    language: str | None = "hinglish"
    customer_name: str = "Aarav Mehta"
    brand: str = "boAt"
    city: str = "Pune"
    pincode: str = "411021"
