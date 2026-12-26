from __future__ import annotations

import asyncio
import json
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from app.agent import (
    attach_digipin_to_conversation,
    ensure_default_brands,
    process_customer_message,
    start_ndr_conversation,
    trigger_due_reminders,
    trigger_voice_fallback,
    upsert_shipment_from_ndr,
)
from app.config import settings
from app.db import db_session, init_db
from app.eval_runner import run_pass3_and_ablation, run_rescuebench_300
from app.mock_tms import STORE as MOCK_STORE
from app.mock_tms import router as mock_tms_router
from app.models import (
    ActionOutbox,
    AgentTrace,
    BrandConfig,
    Conversation,
    EvalRun,
    Message,
    Shipment,
    TimelineEvent,
)
from app.pii import mask_phone
from app.realtime import BROKER
from app.schemas import (
    BrandConfigUpdate,
    ChaosConfigUpdate,
    CreateSandboxNDRRequest,
    DeliveryOutcomeRequest,
    DigipinAttachRequest,
    EvalMessageOut,
    EvalStartRequest,
    EvalStartResponse,
    EvalTurnRequest,
    EvalTurnResponse,
    HumanMessageRequest,
    VoiceFallbackSimulateRequest,
    WebChatStartRequest,
    WebChatTurnRequest,
)
from app.tms_client import TMSClient


def _seed_initial_shipments_if_empty() -> None:
    with db_session() as db:
        count = db.query(Shipment).count()
    if count > 0:
        return
    sample_path = Path(settings.pilot_pack_dir) / "ndr_events.jsonl"
    if not sample_path.exists():
        return
    # Load first 150 NDRs into the live Ops Console so the dashboard is immediately rich
    with sample_path.open("r", encoding="utf-8") as f:
        for idx, line in enumerate(f):
            if idx >= 150:
                break
            line = line.strip()
            if line:
                upsert_shipment_from_ndr(json.loads(line))


async def _background_realtime_worker() -> None:
    """
    Real-time background loop:
    - Checks & sends due 1st reminders / escalates silent chats every 15s.
    - When TMS_API_KEY is configured, polls paginated /v1/ndr every 60s (low priority)
      to catch any NDRs missed by webhooks and pushes live SSE updates.
    """
    tick = 0
    while True:
        await asyncio.sleep(15)
        tick += 1
        with suppress(Exception):
            await asyncio.to_thread(trigger_due_reminders, False)
        if settings.tms_api_key and tick % 4 == 0:
            with suppress(Exception):
                def _poll():
                    client = TMSClient(api_key=settings.tms_api_key)
                    ndrs = client.fetch_all_ndrs(status="open", per_page=50, max_pages=3)
                    for ev in ndrs:
                        upsert_shipment_from_ndr(ev)
                    if ndrs:
                        BROKER.publish("ndr_polled", {"count": len(ndrs)})
                await asyncio.to_thread(_poll)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db()
    ensure_default_brands()
    MOCK_STORE.ensure_seeded()
    _seed_initial_shipments_if_empty()
    worker_task = asyncio.create_task(_background_realtime_worker())
    try:
        yield
    finally:
        worker_task.cancel()
        with suppress(asyncio.CancelledError):
            await worker_task


app = FastAPI(title="RescueOS — Dellivery NDR Rescue", version="1.0.0", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(mock_tms_router)


@app.get("/health")
def health():
    return {
        "ok": True,
        "eval_hooks_enabled": settings.enable_eval_hooks,
        "tms_base_url": settings.tms_base_url,
        "llm_provider": settings.llm_provider,
        "llm_model": settings.llm_model,
        "llm_configured": bool(settings.gemini_api_key or settings.openai_api_key),
        "realtime_sse": True,
        "multi_agent": True,
    }


@app.get("/api/events/stream")
async def sse_events_stream():
    """Real-time Server-Sent Events stream for live Ops Console updates."""
    return StreamingResponse(
        BROKER.event_generator(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "Connection": "keep-alive", "X-Accel-Buffering": "no"},
    )


# =====================================================================
# 1. EXACT AUTOMATED EVALUATION HOOKS (Gated by ENABLE_EVAL_HOOKS)
# =====================================================================
def _require_eval_enabled() -> None:
    if not settings.enable_eval_hooks:
        raise HTTPException(status_code=403, detail="Eval hooks are disabled (ENABLE_EVAL_HOOKS=false)")


@app.post("/api/eval/conversations", response_model=EvalStartResponse)
def eval_start_conversation(req: EvalStartRequest):
    _require_eval_enabled()
    try:
        res = start_ndr_conversation(awb=req.awb, tms_api_key=req.tms_api_key, channel="eval")
        return EvalStartResponse(
            conversation_id=res["conversation_id"],
            messages=[EvalMessageOut(text=m["text"]) for m in res["messages"]],
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/eval/conversations/{conversation_id}/messages", response_model=EvalTurnResponse)
def eval_send_message(conversation_id: str, req: EvalTurnRequest):
    _require_eval_enabled()
    try:
        res = process_customer_message(conversation_id=conversation_id, customer_text=req.text)
        return EvalTurnResponse(messages=[EvalMessageOut(text=m["text"]) for m in res["messages"]])
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


# =====================================================================
# 2. WHATSAPP-STYLE CUSTOMER WEB CHAT API
# =====================================================================
def _effective_tms_key_and_base() -> tuple[str, str]:
    if settings.tms_api_key:
        return settings.tms_api_key, settings.tms_base_url
    return "local_demo_key", "http://127.0.0.1:8000/mock-tms"


@app.post("/api/chat/start")
def web_chat_start(req: WebChatStartRequest):
    key, base = _effective_tms_key_and_base()
    # If running in-process local mock-tms, use TestClient transport to avoid self-deadlock on single-worker uvicorn
    if "127.0.0.1:8000/mock-tms" in base or "localhost:8000/mock-tms" in base:
        return _run_against_local_mock(lambda tr: start_ndr_conversation(awb=req.awb, tms_api_key=key, channel="web", tms_base_url="http://testserver/mock-tms", transport=tr))
    return start_ndr_conversation(awb=req.awb, tms_api_key=key, channel="web", tms_base_url=base)


@app.post("/api/chat/{conversation_id}/messages")
def web_chat_turn(conversation_id: str, req: WebChatTurnRequest):
    with db_session() as db:
        conv = db.get(Conversation, conversation_id)
        if not conv:
            raise HTTPException(status_code=404, detail="Conversation not found")
        use_local = conv.tms_api_key == "local_demo_key" or "mock-tms" in settings.tms_base_url
    if use_local and not settings.tms_api_key:
        return _run_against_local_mock(lambda tr: process_customer_message(conversation_id=conversation_id, customer_text=req.text, tms_base_url="http://testserver/mock-tms", transport=tr))
    return process_customer_message(conversation_id=conversation_id, customer_text=req.text)


def _run_against_local_mock(fn):
    import httpx
    from fastapi.testclient import TestClient

    tc = TestClient(app)

    class LocalTransport(httpx.BaseTransport):
        def handle_request(self, request: httpx.Request) -> httpx.Response:
            path = request.url.raw_path.decode("utf-8")
            if not path.startswith("/mock-tms"):
                path = "/mock-tms" + path
            r = tc.request(request.method, path, content=request.content, headers=dict(request.headers))
            return httpx.Response(r.status_code, headers=dict(r.headers), content=r.content)

    return fn(LocalTransport())


# =====================================================================
# 3. TMS WEBHOOK & INGESTION
# =====================================================================
@app.post("/api/webhooks/tms")
def tms_webhook(payload: dict[str, Any]):
    event_type = payload.get("event", "ndr.created")
    data = payload.get("data") or payload
    awb = data.get("awb")
    if not awb:
        raise HTTPException(status_code=400, detail="Missing awb in webhook payload")

    if event_type in ("delivery.delivered", "delivery.repeat_ndr"):
        outcome = "VERIFIED_DELIVERED" if event_type == "delivery.delivered" else "REPEAT_NDR"
        with db_session() as db:
            ship = db.get(Shipment, awb)
            if not ship:
                raise HTTPException(status_code=404, detail="Unknown AWB")
            ship.delivery_outcome = outcome
            if outcome == "REPEAT_NDR":
                ship.rescue_status = "OPEN"
            db.add(TimelineEvent(awb=awb, actor="TMS_SYNC", event_type=event_type, summary=f"Closed-loop webhook outcome: {outcome}"))
        BROKER.publish("delivery_outcome", {"awb": awb, "delivery_outcome": outcome})
        return {"ok": True, "awb": awb, "delivery_outcome": outcome}

    ship = upsert_shipment_from_ndr(data)
    with db_session() as db:
        db.add(TimelineEvent(awb=ship.awb, actor="TMS_SYNC", event_type="webhook_ndr_received", summary=f"Webhook ingested {ship.reason_code}"))
    BROKER.publish("ndr_created", {"awb": ship.awb, "reason_code": ship.reason_code})
    return {"ok": True, "awb": ship.awb}


@app.post("/api/ops/sandbox-ndr")
def ops_create_sandbox_ndr(req: CreateSandboxNDRRequest):
    from app.mock_tms import create_sandbox_ndr as mock_create

    ev = mock_create(req.model_dump())
    ship = upsert_shipment_from_ndr(ev)
    BROKER.publish("ndr_created", {"awb": ship.awb, "reason_code": ship.reason_code})
    return {"ok": True, "awb": ship.awb, "ndr": ev}


# =====================================================================
# 4. OPS CONSOLE: METRICS, LIVE QUEUE, TAKEOVER, TIMELINE
# =====================================================================
@app.get("/api/ops/metrics")
def get_ops_metrics():
    with db_session() as db:
        ships = db.query(Shipment).all()
        convs = db.query(Conversation).all()
        outboxes = db.query(ActionOutbox).all()

    total_ndrs = len(ships)
    contacted = len({c.awb for c in convs})
    rescued = sum(1 for s in ships if s.rescue_status == "RESCUED")
    rto_confirmed = sum(1 for s in ships if s.rescue_status == "RTO_CONFIRMED")
    escalated = sum(1 for s in ships if s.rescue_status == "ESCALATED")
    opted_out = sum(1 for s in ships if s.rescue_status == "OPTED_OUT")
    resolved = rescued + rto_confirmed
    verified_delivered = sum(1 for s in ships if s.delivery_outcome == "VERIFIED_DELIVERED")
    repeat_ndrs = sum(1 for s in ships if s.delivery_outcome == "REPEAT_NDR")
    discrepancies = sum(1 for s in ships if s.discrepancy_detected)
    reconciled_timeouts = sum(1 for o in outboxes if o.reconciled_from_timeout)

    resolved_durations = [
        (c.resolved_at - c.created_at).total_seconds()
        for c in convs
        if c.resolved_at and c.created_at
    ]
    avg_ttr_sec = round(sum(resolved_durations) / len(resolved_durations), 1) if resolved_durations else 0.0

    total_ai_cost = round(sum(c.estimated_cost_inr for c in convs), 2)
    cost_per_rescue = round(total_ai_cost / max(1, rescued), 2) if rescued else 0.0
    gross_savings = round(rescued * settings.rto_cost_inr, 2)
    net_savings = round(gross_savings - total_ai_cost, 2)

    reason_breakdown: dict[str, int] = {}
    lang_breakdown: dict[str, int] = {}
    brand_breakdown: dict[str, dict[str, int]] = {}
    for s in ships:
        reason_breakdown[s.reason_code] = reason_breakdown.get(s.reason_code, 0) + 1
        lang_key = s.preferred_language or "inferred"
        lang_breakdown[lang_key] = lang_breakdown.get(lang_key, 0) + 1
        b = brand_breakdown.setdefault(s.brand, {"total": 0, "rescued": 0, "rto": 0})
        b["total"] += 1
        if s.rescue_status == "RESCUED":
            b["rescued"] += 1
        elif s.rescue_status == "RTO_CONFIRMED":
            b["rto"] += 1

    return {
        "kpis": {
            "total_ndrs": total_ndrs,
            "contacted": contacted,
            "resolved": resolved,
            "rescued": rescued,
            "rescue_rate_pct": round((rescued / max(1, contacted)) * 100, 1) if contacted else 0.0,
            "rto_confirmed": rto_confirmed,
            "escalated": escalated,
            "opted_out": opted_out,
            "verified_delivered": verified_delivered,
            "repeat_ndrs": repeat_ndrs,
            "outcome_pending": max(0, rescued - verified_delivered - repeat_ndrs),
            "discrepancies_detected": discrepancies,
            "reconciled_lost_responses": reconciled_timeouts,
            "avg_resolution_seconds": avg_ttr_sec,
            "gross_savings_inr": gross_savings,
            "automation_cost_inr": total_ai_cost,
            "net_savings_inr": net_savings,
            "cost_per_rescue_inr": cost_per_rescue,
            "finance_gate_passed": cost_per_rescue <= 10.0,
        },
        "reason_breakdown": reason_breakdown,
        "language_breakdown": lang_breakdown,
        "brand_breakdown": brand_breakdown,
    }


@app.get("/api/ops/shipments")
def list_ops_shipments(
    status: str | None = Query(None),
    reason_code: str | None = Query(None),
    brand: str | None = Query(None),
    search: str | None = Query(None),
    discrepancy_only: bool = Query(False),
    limit: int = Query(100, ge=1, le=500),
):
    with db_session() as db:
        q = db.query(Shipment)
        if status:
            q = q.filter(Shipment.rescue_status == status)
        if reason_code:
            q = q.filter(Shipment.reason_code == reason_code)
        if brand:
            q = q.filter(Shipment.brand == brand)
        if discrepancy_only:
            q = q.filter(Shipment.discrepancy_detected.is_(True))
        if search:
            like = f"%{search}%"
            q = q.filter((Shipment.awb.ilike(like)) | (Shipment.brand.ilike(like)) | (Shipment.address_city.ilike(like)))
        rows = q.order_by(Shipment.priority_score.desc(), Shipment.updated_at.desc()).limit(limit).all()

        # Attach latest conversation summary
        awbs = [r.awb for r in rows]
        convs = db.query(Conversation).filter(Conversation.awb.in_(awbs)).all() if awbs else []
        conv_by_awb = {c.awb: c for c in convs}

    return [
        {
            "awb": r.awb,
            "ndr_id": r.ndr_id,
            "brand": r.brand,
            "reason_code": r.reason_code,
            "courier_remark": r.courier_remark,
            "attempt_no": r.attempt_no,
            "cod_amount": r.cod_amount,
            "city": r.address_city,
            "pincode": r.address_pincode,
            "language": conv_by_awb[r.awb].language if r.awb in conv_by_awb else (r.preferred_language or "auto"),
            "rescue_status": r.rescue_status,
            "tms_status": r.tms_status,
            "delivery_outcome": r.delivery_outcome,
            "digipin": r.digipin,
            "address_completeness_score": r.address_completeness_score,
            "priority_score": r.priority_score,
            "discrepancy_detected": r.discrepancy_detected,
            "conversation_id": conv_by_awb[r.awb].id if r.awb in conv_by_awb else None,
            "owner": conv_by_awb[r.awb].owner if r.awb in conv_by_awb else "AI",
            "ai_paused": conv_by_awb[r.awb].ai_paused if r.awb in conv_by_awb else False,
            "customer_phone_masked": mask_phone(r.customer_phone),
        }
        for r in rows
    ]


@app.get("/api/ops/shipments/{awb}")
def get_shipment_detail(awb: str):
    with db_session() as db:
        ship = db.get(Shipment, awb)
        if not ship:
            raise HTTPException(status_code=404, detail="Shipment not found")
        conv = db.query(Conversation).filter(Conversation.awb == awb).order_by(Conversation.created_at.desc()).first()
        msgs = (
            db.query(Message).filter(Message.conversation_id == conv.id).order_by(Message.id.asc()).all()
            if conv
            else []
        )
        timeline = db.query(TimelineEvent).filter(TimelineEvent.awb == awb).order_by(TimelineEvent.id.asc()).all()
        outboxes = db.query(ActionOutbox).filter(ActionOutbox.awb == awb).order_by(ActionOutbox.id.asc()).all()
        traces = db.query(AgentTrace).filter(AgentTrace.awb == awb).order_by(AgentTrace.id.asc()).all()

    return {
        "shipment": {
            "awb": ship.awb,
            "ndr_id": ship.ndr_id,
            "brand": ship.brand,
            "reason_code": ship.reason_code,
            "courier_remark": ship.courier_remark,
            "attempt_no": ship.attempt_no,
            "payment_mode": ship.payment_mode,
            "cod_amount": ship.cod_amount,
            "customer_phone_masked": mask_phone(ship.customer_phone),
            "address": {
                "line1": ship.address_line1,
                "landmark": ship.address_landmark,
                "city": ship.address_city,
                "pincode": ship.address_pincode,
                "digipin": ship.digipin,
                "completeness_score": ship.address_completeness_score,
            },
            "items": json.loads(ship.items_json or "[]"),
            "rescue_status": ship.rescue_status,
            "tms_status": ship.tms_status,
            "delivery_outcome": ship.delivery_outcome,
            "priority_score": ship.priority_score,
            "discrepancy_detected": ship.discrepancy_detected,
            "discrepancy_note": ship.discrepancy_note,
        },
        "conversation": (
            {
                "id": conv.id,
                "language": conv.language,
                "state": conv.state,
                "owner": conv.owner,
                "ai_paused": conv.ai_paused,
                "proposal_version": conv.proposal_version,
                "current_proposal": json.loads(conv.current_proposal_json or "{}"),
                "availability": json.loads(conv.availability_json or "{}"),
                "voice_fallback_status": conv.voice_fallback_status,
                "reminder_count": conv.reminder_count,
                "estimated_cost_inr": conv.estimated_cost_inr,
            }
            if conv
            else None
        ),
        "messages": [
            {
                "id": m.id,
                "sender": m.sender,
                "text": m.text,
                "masked_text": m.masked_text,
                "detected_intent": m.detected_intent,
                "language": m.language,
                "created_at": m.created_at.isoformat(),
            }
            for m in msgs
        ],
        "outbox_actions": [
            {
                "idempotency_key": o.idempotency_key,
                "action_type": o.action_type,
                "status": o.status,
                "retry_count": o.retry_count,
                "last_http_status": o.last_http_status,
                "reconciled_from_timeout": o.reconciled_from_timeout,
                "payload": json.loads(o.payload_json or "{}"),
                "actor": o.actor,
            }
            for o in outboxes
        ],
        "timeline": [
            {
                "id": t.id,
                "actor": t.actor,
                "event_type": t.event_type,
                "summary": t.summary,
                "details": json.loads(t.details_json or "{}"),
                "created_at": t.created_at.isoformat(),
            }
            for t in timeline
        ],
        "agent_traces": [
            {
                "id": tr.id,
                "agent_name": tr.agent_name,
                "tool_selected": tr.tool_selected,
                "policy_decision": tr.policy_decision,
                "reasoning_summary": tr.reasoning_summary,
                "tms_verified": tr.tms_verified,
                "latency_ms": tr.latency_ms,
                "created_at": tr.created_at.isoformat(),
            }
            for tr in traces
        ],
    }


@app.post("/api/ops/conversations/{conversation_id}/takeover")
def human_takeover(conversation_id: str):
    with db_session() as db:
        conv = db.get(Conversation, conversation_id)
        if not conv:
            raise HTTPException(status_code=404, detail="Conversation not found")
        conv.owner = "HUMAN"
        conv.ai_paused = True
        conv.reminder_due_at = None
        conv.version += 1
        awb = conv.awb
        db.add(TimelineEvent(awb=conv.awb, conversation_id=conv.id, actor="OPS_HUMAN", event_type="human_takeover", summary="Ops agent took over conversation; AI paused"))
    BROKER.publish("takeover_changed", {"awb": awb, "conversation_id": conversation_id, "owner": "HUMAN"})
    return {"ok": True, "owner": "HUMAN", "ai_paused": True}


@app.post("/api/ops/conversations/{conversation_id}/release")
def release_to_ai(conversation_id: str):
    with db_session() as db:
        conv = db.get(Conversation, conversation_id)
        if not conv:
            raise HTTPException(status_code=404, detail="Conversation not found")
        if conv.state == "OPTED_OUT":
            raise HTTPException(status_code=400, detail="Cannot resume AI on an opted-out customer")
        conv.owner = "AI"
        conv.ai_paused = False
        conv.version += 1
        awb = conv.awb
        db.add(TimelineEvent(awb=conv.awb, conversation_id=conv.id, actor="OPS_HUMAN", event_type="released_to_ai", summary="Ops agent returned control to AI"))
    BROKER.publish("takeover_changed", {"awb": awb, "conversation_id": conversation_id, "owner": "AI"})
    return {"ok": True, "owner": "AI", "ai_paused": False}


@app.post("/api/ops/conversations/{conversation_id}/human-message")
def send_human_message(conversation_id: str, req: HumanMessageRequest):
    with db_session() as db:
        conv = db.get(Conversation, conversation_id)
        if not conv:
            raise HTTPException(status_code=404, detail="Conversation not found")
        if conv.state == "OPTED_OUT":
            raise HTTPException(status_code=400, detail="Customer opted out (STOP)")
        conv.owner = "HUMAN"
        conv.ai_paused = True
        conv.version += 1
        awb = conv.awb
        db.add(Message(conversation_id=conv.id, sender="HUMAN", text=req.text, masked_text=req.text, language=conv.language))
        db.add(TimelineEvent(awb=conv.awb, conversation_id=conv.id, actor="OPS_HUMAN", event_type="human_message_sent", summary=f"{req.operator_name} sent manual reply"))
    BROKER.publish("conversation_updated", {"awb": awb, "conversation_id": conversation_id, "sender": "HUMAN"})
    return {"ok": True}


@app.post("/api/ops/reminders/tick")
def run_reminders(force: bool = Query(False)):
    return trigger_due_reminders(force_all_pending=force)


@app.post("/api/chat/{conversation_id}/digipin")
def attach_digipin_endpoint(conversation_id: str, req: DigipinAttachRequest):
    try:
        return attach_digipin_to_conversation(
            conversation_id=conversation_id, digipin=req.digipin, lat=req.lat, lon=req.lon
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/ops/conversations/{conversation_id}/voice-fallback")
def ops_voice_fallback(conversation_id: str, req: VoiceFallbackSimulateRequest):
    try:
        with db_session() as db:
            conv = db.get(Conversation, conversation_id)
            use_local = conv and (conv.tms_api_key == "local_demo_key" or "mock-tms" in settings.tms_base_url or not settings.tms_api_key)
        if use_local:
            return _run_against_local_mock(
                lambda tr: trigger_voice_fallback(
                    conversation_id=conversation_id,
                    customer_answered=req.customer_answered,
                    spoken_response=req.spoken_response,
                    tms_base_url="http://testserver/mock-tms",
                    transport=tr,
                )
            )
        return trigger_voice_fallback(
            conversation_id=conversation_id,
            customer_answered=req.customer_answered,
            spoken_response=req.spoken_response,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/ops/shipments/{awb}/delivery-outcome")
def set_delivery_outcome(awb: str, req: DeliveryOutcomeRequest):
    with db_session() as db:
        ship = db.get(Shipment, awb)
        if not ship:
            raise HTTPException(status_code=404, detail="Shipment not found")
        ship.delivery_outcome = req.outcome
        if req.outcome == "REPEAT_NDR":
            ship.rescue_status = "OPEN"
        db.add(
            TimelineEvent(
                awb=awb,
                actor="TMS_SYNC",
                event_type=f"closed_loop_{req.outcome.lower()}",
                summary=f"Closed-loop delivery outcome recorded: {req.outcome}" + (f" ({req.note})" if req.note else ""),
            )
        )
    BROKER.publish("delivery_outcome", {"awb": awb, "delivery_outcome": req.outcome})
    return {"ok": True, "awb": awb, "delivery_outcome": req.outcome}


# =====================================================================
# 5. BRAND CONFIGS (G2)
# =====================================================================
@app.get("/api/brands")
def list_brands():
    with db_session() as db:
        rows = db.query(BrandConfig).order_by(BrandConfig.brand_name.asc()).all()
    return [
        {
            "brand_name": b.brand_name,
            "tone": b.tone,
            "allowed_languages": json.loads(b.allowed_languages_json or "[]"),
            "allow_reattempt": b.allow_reattempt,
            "allow_address_update": b.allow_address_update,
            "allow_prepaid_switch": b.allow_prepaid_switch,
            "reminder_delay_minutes": b.reminder_delay_minutes,
            "escalate_disputes_immediately": b.escalate_disputes_immediately,
            "allow_voice_fallback": b.allow_voice_fallback,
        }
        for b in rows
    ]


@app.put("/api/brands/{brand_name}")
def update_brand(brand_name: str, req: BrandConfigUpdate):
    with db_session() as db:
        b = db.get(BrandConfig, brand_name)
        if not b:
            b = BrandConfig(brand_name=brand_name)
            db.add(b)
        b.tone = req.tone
        b.allowed_languages_json = json.dumps(req.allowed_languages)
        b.allow_reattempt = req.allow_reattempt
        b.allow_address_update = req.allow_address_update
        b.allow_prepaid_switch = req.allow_prepaid_switch
        b.reminder_delay_minutes = req.reminder_delay_minutes
        b.escalate_disputes_immediately = req.escalate_disputes_immediately
        b.allow_voice_fallback = req.allow_voice_fallback
        return {"ok": True, "brand_name": brand_name}


# =====================================================================
# 6. RESCUEBENCH (300-CONV EVAL) & CHAOS LAB
# =====================================================================
@app.post("/api/eval/rescuebench")
def trigger_rescuebench():
    return run_rescuebench_300(app)


@app.post("/api/eval/pass3-ablation")
def trigger_pass3_ablation():
    return run_pass3_and_ablation(app)


@app.get("/api/eval/rescuebench/latest")
def latest_rescuebench():
    with db_session() as db:
        run = db.query(EvalRun).order_by(EvalRun.id.desc()).first()
    if not run:
        return {"has_run": False}
    return {
        "has_run": True,
        "id": run.id,
        "created_at": run.created_at.isoformat(),
        "metrics": json.loads(run.metrics_json or "{}"),
        "sample_failures": json.loads(run.details_json or "[]"),
    }


@app.get("/api/chaos/status")
def chaos_status():
    return MOCK_STORE.chaos


@app.post("/api/chaos/config")
def chaos_update(req: ChaosConfigUpdate):
    with MOCK_STORE.lock:
        MOCK_STORE.chaos["inject_5xx_rate"] = req.inject_5xx_rate
        MOCK_STORE.chaos["drop_next_write_response"] = req.drop_next_write_response
        MOCK_STORE.chaos["force_429_next"] = req.force_429_next
    return MOCK_STORE.chaos


@app.post("/api/chaos/run-lost-response-demo")
def run_lost_response_demo():
    """
    Live 1-click walkthrough demo:
    1. Creates a fresh NDR in Mock TMS.
    2. Enables drop_next_write_response=True (simulating a committed write whose HTTP response is lost).
    3. Runs a full 2-turn conversation ending in reattempt confirmation.
    4. Returns outbox + TMS shipment timeline proving 1 timeline entry & 0 duplicate bookings!
    """
    from app.mock_tms import create_sandbox_ndr as mock_create

    ev = mock_create({"reason_code": "CUSTOMER_NOT_REACHABLE", "language": "hinglish", "customer_name": "Rohan Verma"})
    awb = ev["awb"]
    with MOCK_STORE.lock:
        MOCK_STORE.chaos["drop_next_write_response"] = True

    def _run(tr):
        started = start_ndr_conversation(awb=awb, tms_api_key="chaos_demo_key", channel="chaos_demo", tms_base_url="http://testserver/mock-tms", transport=tr)
        cid = started["conversation_id"]
        process_customer_message(conversation_id=cid, customer_text="Kal nahi, parso evening delivery kar dena", tms_base_url="http://testserver/mock-tms", transport=tr)
        res = process_customer_message(conversation_id=cid, customer_text="Haan sahi hai", tms_base_url="http://testserver/mock-tms", transport=tr)
        return cid, res

    cid, final_res = _run_against_local_mock(_run)
    tms_ship = MOCK_STORE.shipments.get(awb, {})
    reattempt_events = [t for t in tms_ship.get("timeline", []) if t.get("type") == "reattempt"]

    with db_session() as db:
        outbox = db.query(ActionOutbox).filter(ActionOutbox.conversation_id == cid).first()

    return {
        "awb": awb,
        "conversation_id": cid,
        "simulated_failure": "HTTP 504 lost response after TMS committed reattempt",
        "reconciled_from_timeout": outbox.reconciled_from_timeout if outbox else False,
        "outbox_status": outbox.status if outbox else None,
        "idempotency_key": outbox.idempotency_key if outbox else None,
        "tms_reattempt_timeline_count": len(reattempt_events),
        "duplicate_prevented": len(reattempt_events) == 1,
        "final_reply": final_res,
    }


# Serve built frontend SPA if present
FRONTEND_DIST = Path("frontend/dist")
if FRONTEND_DIST.exists():
    assets_dir = FRONTEND_DIST / "assets"
    if assets_dir.exists():
        app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

    @app.get("/{full_path:path}")
    def serve_spa(full_path: str):
        if full_path.startswith(("api/", "mock-tms/", "docs", "openapi.json")):
            raise HTTPException(status_code=404, detail="Not found")
        candidate = FRONTEND_DIST / full_path
        if full_path and candidate.is_file():
            return FileResponse(candidate)
        return FileResponse(FRONTEND_DIST / "index.html")
