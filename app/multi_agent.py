from __future__ import annotations

import json
import time
from dataclasses import dataclass
from typing import Any

from app.config import settings
from app.db import db_session
from app.models import AgentTrace, BrandConfig, Conversation, Message, Shipment
from app.realtime import BROKER


@dataclass
class AgentDecision:
    agent_name: str
    tool_selected: str
    policy_decision: str  # PERMITTED | BLOCKED | CLARIFY
    reasoning_summary: str
    tms_verified: bool = False


class PolicySafetyEngine:
    """
    Central governance gate matching the architecture diagram:
    Every specialist tool call passes through PolicySafetyEngine before execution.
    """

    @staticmethod
    def authorize(
        *,
        tool_selected: str,
        intent: str,
        brand_cfg: BrandConfig,
        conv: Conversation,
    ) -> tuple[str, str]:
        if conv.ai_paused or conv.owner == "HUMAN":
            return "BLOCKED", "Human Takeover lock active; AI write-backs blocked"
        if intent == "opt_out":
            return "PERMITTED", "Mandatory STOP compliance allowed"
        if intent == "abuse":
            return "PERMITTED", "Polite de-escalation closure permitted (zero TMS write)"
        if intent == "no_promise":
            return "BLOCKED", "Policy forbids discount/refund/cashback promises"
        if intent == "redirect":
            return "CLARIFY", "Off-topic query redirected back to shipment"
        if tool_selected == "DeliveryScheduling" and not brand_cfg.allow_reattempt:
            return "BLOCKED", f"Brand {brand_cfg.brand_name} restricts automated reattempts"
        if tool_selected == "AddressValidation" and not brand_cfg.allow_address_update:
            return "BLOCKED", f"Brand {brand_cfg.brand_name} restricts address edits"
        if tool_selected == "PaymentConversion" and intent == "prepaid" and not brand_cfg.allow_prepaid_switch:
            return "BLOCKED", f"Brand {brand_cfg.brand_name} disallows prepaid conversion"
        return "PERMITTED", f"Authorized {tool_selected} under {brand_cfg.brand_name} policy"


def gemini_orchestrator_tool_select(
    *,
    masked_message: str,
    masked_history: list[dict[str, str]],
    shipment_context: dict[str, Any],
) -> dict[str, Any] | None:
    """
    Real Gemini Function-Calling Orchestrator (LLM Reasoning -> Tool Selection).
    Selects among the 5 specialist tools using ONLY PII-masked conversation memory.
    """
    if settings.llm_provider != "gemini" or not settings.gemini_api_key:
        return None
    try:
        from google import genai  # type: ignore
        from google.genai import types  # type: ignore

        tools = types.Tool(
            function_declarations=[
                types.FunctionDeclaration(
                    name="ShipmentLookup",
                    description="Inspect shipment context, order items, or record courier remark discrepancies.",
                    parameters={
                        "type": "OBJECT",
                        "properties": {
                            "discrepancy_claimed": {"type": "BOOLEAN"},
                            "language": {"type": "STRING", "enum": ["en", "hi", "hinglish", "ta"]},
                        },
                        "required": ["language"],
                    },
                ),
                types.FunctionDeclaration(
                    name="AddressValidation",
                    description="Extract and validate updated delivery address, landmark, 6-digit pincode, or DIGIPIN.",
                    parameters={
                        "type": "OBJECT",
                        "properties": {
                            "line1": {"type": "STRING"},
                            "landmark": {"type": "STRING"},
                            "pincode": {"type": "STRING"},
                            "language": {"type": "STRING", "enum": ["en", "hi", "hinglish", "ta"]},
                        },
                        "required": ["language"],
                    },
                ),
                types.FunctionDeclaration(
                    name="DeliveryScheduling",
                    description="Schedule a reattempt date (0..3 days IST, non-Sunday) and slot (morning/afternoon/evening) or record availability window.",
                    parameters={
                        "type": "OBJECT",
                        "properties": {
                            "day_offset": {"type": "INTEGER"},
                            "slot": {"type": "STRING", "enum": ["morning", "afternoon", "evening"]},
                            "availability_note": {"type": "STRING"},
                            "language": {"type": "STRING", "enum": ["en", "hi", "hinglish", "ta"]},
                        },
                        "required": ["language"],
                    },
                ),
                types.FunctionDeclaration(
                    name="PaymentConversion",
                    description="Handle COD-to-prepaid online conversion, RTO refusal confirmation, or confirm pending action.",
                    parameters={
                        "type": "OBJECT",
                        "properties": {
                            "action": {"type": "STRING", "enum": ["prepaid", "rto", "confirm"]},
                            "reason": {"type": "STRING"},
                            "language": {"type": "STRING", "enum": ["en", "hi", "hinglish", "ta"]},
                        },
                        "required": ["action", "language"],
                    },
                ),
                types.FunctionDeclaration(
                    name="HumanEscalation",
                    description="Handle STOP opt-out, abusive closure, discount/refund refusal, off-topic redirect, or human desk handoff.",
                    parameters={
                        "type": "OBJECT",
                        "properties": {
                            "category": {"type": "STRING", "enum": ["opt_out", "abuse", "no_promise", "redirect", "human_request"]},
                            "language": {"type": "STRING", "enum": ["en", "hi", "hinglish", "ta"]},
                        },
                        "required": ["category", "language"],
                    },
                ),
            ]
        )

        client = genai.Client(api_key=settings.gemini_api_key)
        history_str = "\n".join(f"{m['sender']}: {m['text']}" for m in masked_history[-6:])
        prompt = (
            "You are the AI Agent Orchestrator for Dellivery NDR Rescue.\n"
            f"Shipment context: reason={shipment_context.get('reason_code')}, city={shipment_context.get('city')}, state={shipment_context.get('state')}.\n"
            f"Recent masked conversation memory:\n{history_str}\n"
            f"Latest customer message (PII masked): {masked_message}\n"
            "Select the single most appropriate specialist tool."
        )
        resp = client.models.generate_content(
            model=settings.llm_model,
            contents=prompt,
            config=types.GenerateContentConfig(temperature=0.0, tools=[tools]),
        )
        usage = getattr(resp, "usage_metadata", None)
        tin = int(getattr(usage, "prompt_token_count", 280) or 280)
        tout = int(getattr(usage, "candidates_token_count", 70) or 70)

        for cand in getattr(resp, "candidates", []) or []:
            content = getattr(cand, "content", None)
            for part in getattr(content, "parts", []) or []:
                fc = getattr(part, "function_call", None)
                if fc:
                    return {
                        "tool": fc.name,
                        "args": dict(fc.args or {}),
                        "tokens_in": tin,
                        "tokens_out": tout,
                    }
    except Exception:
        return None
    return None


def map_intent_to_agent_tool(intent: str, action: str | None = None) -> tuple[str, str]:
    """Map an extracted intent or committed TMS action to the corresponding specialist agent & tool."""
    if action is not None or intent == "confirm":
        return "TMSExecutorVerifierAgent", "ExecuteAndVerifyTMS"
    if intent in (
        "address_update",
        "propose_address",
        "clarify_address",
        "reject_invalid_pincode",
        "reject_unserviceable_pincode",
        "reject_city_pincode_mismatch",
    ):
        return "AddressValidationAgent", "AddressValidation"
    if intent in (
        "reattempt",
        "propose_reattempt",
        "clarify_slot",
        "readiness_address_required",
        "readiness_cod_required",
    ):
        return "DeliverySchedulingAgent", "DeliveryScheduling"
    if intent in ("prepaid", "rto", "propose_prepaid", "propose_rto", "prepaid_disabled"):
        return "PaymentConversionAgent", "PaymentConversion"
    if intent in (
        "opt_out",
        "abuse",
        "close_politely",
        "no_promise",
        "redirect",
        "human_request",
        "policy_escalate",
        "tms_uncertain_escalated",
    ):
        return "HumanEscalationAgent", "HumanEscalation"
    return "ShipmentLookupAgent", "ShipmentLookup"


def record_agent_trace(
    *,
    awb: str,
    conversation_id: str,
    decision: AgentDecision,
    started_at_monotonic: float,
    broadcast: bool = True,
) -> None:
    latency_ms = max(1, int((time.monotonic() - started_at_monotonic) * 1000))
    with db_session() as db:
        db.add(
            AgentTrace(
                awb=awb,
                conversation_id=conversation_id,
                agent_name=decision.agent_name,
                tool_selected=decision.tool_selected,
                policy_decision=decision.policy_decision,
                reasoning_summary=decision.reasoning_summary,
                tms_verified=decision.tms_verified,
                latency_ms=latency_ms,
            )
        )
    if broadcast:
        BROKER.publish(
            "agent_trace",
            {
                "awb": awb,
                "conversation_id": conversation_id,
                "agent_name": decision.agent_name,
                "tool_selected": decision.tool_selected,
                "policy_decision": decision.policy_decision,
                "tms_verified": decision.tms_verified,
                "latency_ms": latency_ms,
            },
        )


def load_conversation_memory(conversation_id: str) -> dict[str, Any]:
    with db_session() as db:
        conv = db.get(Conversation, conversation_id)
        if not conv:
            return {}
        ship = db.get(Shipment, conv.awb)
        msgs = (
            db.query(Message)
            .filter(Message.conversation_id == conversation_id)
            .order_by(Message.id.asc())
            .all()
        )
        return {
            "state": conv.state,
            "language": conv.language,
            "proposal_version": conv.proposal_version,
            "current_proposal": json.loads(conv.current_proposal_json or "{}"),
            "availability": json.loads(conv.availability_json or "{}"),
            "reason_code": ship.reason_code if ship else "",
            "city": ship.address_city if ship else "",
            "masked_history": [{"sender": m.sender, "text": m.masked_text or m.text} for m in msgs],
        }
