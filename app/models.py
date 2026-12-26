from __future__ import annotations

from datetime import datetime, timezone
from sqlalchemy import Boolean, DateTime, Float, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Shipment(Base):
    __tablename__ = "shipments"

    awb: Mapped[str] = mapped_column(String(64), primary_key=True)
    ndr_id: Mapped[str] = mapped_column(String(64), index=True, default="")
    brand: Mapped[str] = mapped_column(String(120), index=True, default="Unknown")
    reason_code: Mapped[str] = mapped_column(String(64), index=True, default="")
    courier_remark: Mapped[str] = mapped_column(String(255), default="")
    attempt_no: Mapped[int] = mapped_column(Integer, default=1)
    attempted_at: Mapped[str] = mapped_column(String(64), default="")
    payment_mode: Mapped[str] = mapped_column(String(32), default="COD")
    cod_amount: Mapped[float] = mapped_column(Float, default=0.0)

    customer_name: Mapped[str] = mapped_column(String(120), default="")
    customer_phone: Mapped[str] = mapped_column(String(32), default="")
    preferred_language: Mapped[str | None] = mapped_column(String(16), nullable=True)

    address_line1: Mapped[str] = mapped_column(String(255), default="")
    address_landmark: Mapped[str] = mapped_column(String(255), default="")
    address_city: Mapped[str] = mapped_column(String(120), default="")
    address_pincode: Mapped[str] = mapped_column(String(16), default="")
    digipin: Mapped[str | None] = mapped_column(String(16), nullable=True)
    address_completeness_score: Mapped[int] = mapped_column(Integer, default=0)
    items_json: Mapped[str] = mapped_column(Text, default="[]")

    rescue_status: Mapped[str] = mapped_column(String(32), index=True, default="OPEN")
    tms_status: Mapped[str] = mapped_column(String(64), default="NDR_OPEN")
    delivery_outcome: Mapped[str] = mapped_column(String(32), default="PENDING")  # PENDING | VERIFIED_DELIVERED | REPEAT_NDR
    priority_score: Mapped[float] = mapped_column(Float, default=50.0)
    discrepancy_detected: Mapped[bool] = mapped_column(Boolean, default=False)
    discrepancy_note: Mapped[str] = mapped_column(String(255), default="")

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class Conversation(Base):
    __tablename__ = "conversations"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    awb: Mapped[str] = mapped_column(String(64), index=True)
    channel: Mapped[str] = mapped_column(String(32), default="web")  # eval | web
    tms_api_key: Mapped[str] = mapped_column(String(256), default="")

    language: Mapped[str] = mapped_column(String(16), default="en")  # en | hi | hinglish | ta
    state: Mapped[str] = mapped_column(String(32), index=True, default="AWAITING_CUSTOMER")
    owner: Mapped[str] = mapped_column(String(16), default="AI")  # AI | HUMAN
    ai_paused: Mapped[bool] = mapped_column(Boolean, default=False)
    version: Mapped[int] = mapped_column(Integer, default=1)

    proposal_version: Mapped[int] = mapped_column(Integer, default=0)
    current_proposal_json: Mapped[str] = mapped_column(Text, default="{}")
    availability_json: Mapped[str] = mapped_column(Text, default="{}")
    readiness_satisfied: Mapped[bool] = mapped_column(Boolean, default=False)

    reminder_count: Mapped[int] = mapped_column(Integer, default=0)
    reminder_due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    voice_fallback_status: Mapped[str] = mapped_column(String(32), default="NONE")

    llm_tokens_in: Mapped[int] = mapped_column(Integer, default=0)
    llm_tokens_out: Mapped[int] = mapped_column(Integer, default=0)
    estimated_cost_inr: Mapped[float] = mapped_column(Float, default=0.35)

    resolved_action: Mapped[str | None] = mapped_column(String(64), nullable=True)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class Message(Base):
    __tablename__ = "messages"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    conversation_id: Mapped[str] = mapped_column(String(64), index=True)
    sender: Mapped[str] = mapped_column(String(16))  # CUSTOMER | AI | HUMAN | SYSTEM
    text: Mapped[str] = mapped_column(Text)
    masked_text: Mapped[str] = mapped_column(Text, default="")
    detected_intent: Mapped[str | None] = mapped_column(String(64), nullable=True)
    language: Mapped[str] = mapped_column(String(16), default="en")
    metadata_json: Mapped[str] = mapped_column(Text, default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class ActionOutbox(Base):
    __tablename__ = "action_outbox"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    idempotency_key: Mapped[str] = mapped_column(String(128), unique=True, index=True)
    awb: Mapped[str] = mapped_column(String(64), index=True)
    conversation_id: Mapped[str] = mapped_column(String(64), index=True)
    action_type: Mapped[str] = mapped_column(String(32))  # reattempt | address | payment-mode | rto | opt-out
    payload_json: Mapped[str] = mapped_column(Text, default="{}")
    expected_state_json: Mapped[str] = mapped_column(Text, default="{}")
    before_state_json: Mapped[str] = mapped_column(Text, default="{}")
    status: Mapped[str] = mapped_column(String(32), default="PENDING")
    retry_count: Mapped[int] = mapped_column(Integer, default=0)
    last_http_status: Mapped[int | None] = mapped_column(Integer, nullable=True)
    error_message: Mapped[str] = mapped_column(Text, default="")
    reconciled_from_timeout: Mapped[bool] = mapped_column(Boolean, default=False)
    actor: Mapped[str] = mapped_column(String(16), default="AI")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class TimelineEvent(Base):
    __tablename__ = "timeline_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    awb: Mapped[str] = mapped_column(String(64), index=True)
    conversation_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    actor: Mapped[str] = mapped_column(String(32))  # SYSTEM | AI_AGENT | CUSTOMER | OPS_HUMAN | TMS_SYNC
    event_type: Mapped[str] = mapped_column(String(64))
    summary: Mapped[str] = mapped_column(String(255))
    details_json: Mapped[str] = mapped_column(Text, default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class OptOut(Base):
    __tablename__ = "opt_outs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    awb: Mapped[str] = mapped_column(String(64), index=True)
    phone_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    reason: Mapped[str] = mapped_column(String(64), default="CUSTOMER_STOP")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class BrandConfig(Base):
    __tablename__ = "brand_configs"

    brand_name: Mapped[str] = mapped_column(String(120), primary_key=True)
    tone: Mapped[str] = mapped_column(String(32), default="warm")  # warm | professional | concise
    allowed_languages_json: Mapped[str] = mapped_column(Text, default='["en","hi","hinglish","ta"]')
    allow_reattempt: Mapped[bool] = mapped_column(Boolean, default=True)
    allow_address_update: Mapped[bool] = mapped_column(Boolean, default=True)
    allow_prepaid_switch: Mapped[bool] = mapped_column(Boolean, default=True)
    reminder_delay_minutes: Mapped[int] = mapped_column(Integer, default=30)
    escalate_disputes_immediately: Mapped[bool] = mapped_column(Boolean, default=False)
    allow_voice_fallback: Mapped[bool] = mapped_column(Boolean, default=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class PIIVault(Base):
    __tablename__ = "pii_vault"

    token: Mapped[str] = mapped_column(String(64), primary_key=True)
    conversation_id: Mapped[str] = mapped_column(String(64), index=True)
    pii_type: Mapped[str] = mapped_column(String(32))
    raw_value: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class EvalRun(Base):
    __tablename__ = "eval_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    mode: Mapped[str] = mapped_column(String(32), default="rescuebench_300")
    total_cases: Mapped[int] = mapped_column(Integer, default=0)
    passed_cases: Mapped[int] = mapped_column(Integer, default=0)
    metrics_json: Mapped[str] = mapped_column(Text, default="{}")
    details_json: Mapped[str] = mapped_column(Text, default="[]")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class AgentTrace(Base):
    __tablename__ = "agent_traces"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    awb: Mapped[str] = mapped_column(String(64), index=True)
    conversation_id: Mapped[str] = mapped_column(String(64), index=True)
    agent_name: Mapped[str] = mapped_column(String(64))
    tool_selected: Mapped[str] = mapped_column(String(64))
    policy_decision: Mapped[str] = mapped_column(String(32), default="PERMITTED")  # PERMITTED | BLOCKED | CLARIFY
    reasoning_summary: Mapped[str] = mapped_column(Text, default="")
    tms_verified: Mapped[bool] = mapped_column(Boolean, default=False)
    latency_ms: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
