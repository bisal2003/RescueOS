from __future__ import annotations

import json
import random
import threading
import uuid
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Header, HTTPException, Query, Request
from fastapi.responses import JSONResponse

from app.config import IST, now_ist, settings
from app.pincode import is_valid_pincode_format, local_pincode_lookup

router = APIRouter(prefix="/mock-tms", tags=["Mock TMS Sandbox"])


class MockTMSStore:
    """
    Faithful local mirror of Dellivery TMS Sandbox API seeded from pilot_pack/ndr_events.jsonl.
    Supports Idempotency-Key deduplication, Sunday/3-day reattempt rules, 30 req/min testing,
    and runtime Chaos toggles (5xx injection, 429 injection, lost-response simulation).
    """

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.ndrs: dict[str, dict[str, Any]] = {}
        self.shipments: dict[str, dict[str, Any]] = {}
        self.idem_results: dict[str, dict[str, Any]] = {}
        self.webhooks: list[str] = []
        self.chaos = {
            "inject_5xx_rate": 0.0,
            "drop_next_write_response": False,
            "force_429_next": False,
        }
        self._seeded = False

    def ensure_seeded(self) -> None:
        with self.lock:
            if self._seeded:
                return
            path = Path(settings.pilot_pack_dir) / "ndr_events.jsonl"
            if path.exists():
                with path.open("r", encoding="utf-8") as f:
                    for line in f:
                        line = line.strip()
                        if not line:
                            continue
                        ev = json.loads(line)
                        awb = ev["awb"]
                        self.ndrs[awb] = {**ev, "status": "open"}
                        self.shipments[awb] = {
                            "awb": awb,
                            "ndr_id": ev["ndr_id"],
                            "brand": ev["brand"],
                            "status": "NDR_OPEN",
                            "reason_code": ev["reason_code"],
                            "courier_remark": ev["courier_remark"],
                            "attempt_no": ev.get("attempt_no", 1),
                            "payment_mode": ev.get("payment_mode", "COD"),
                            "cod_amount": ev.get("cod_amount", 0),
                            "customer": ev.get("customer", {}),
                            "address": ev.get("address", {}),
                            "items": ev.get("items", []),
                            "reattempt": None,
                            "opted_out": False,
                            "timeline": [
                                {
                                    "type": "ndr_created",
                                    "at": ev.get("attempted_at"),
                                    "details": {"reason_code": ev["reason_code"], "remark": ev["courier_remark"]},
                                }
                            ],
                        }
            self._seeded = True

    def reset_chaos(self) -> None:
        with self.lock:
            self.chaos = {"inject_5xx_rate": 0.0, "drop_next_write_response": False, "force_429_next": False}


STORE = MockTMSStore()


def _maybe_inject_chaos(is_write: bool = False) -> JSONResponse | None:
    with STORE.lock:
        if STORE.chaos["force_429_next"]:
            STORE.chaos["force_429_next"] = False
            return JSONResponse(
                status_code=429,
                content={"error": {"code": "RATE_LIMITED", "message": "30 req/min limit exceeded"}},
                headers={"Retry-After": "1"},
            )
        rate = float(STORE.chaos["inject_5xx_rate"] or 0.0)
        if rate > 0 and random.random() < rate:
            return JSONResponse(status_code=500, content={"error": {"code": "INTERNAL", "message": "Simulated 500"}})
    return None


@router.post("/v1/sandbox/tenants")
def create_tenant(body: dict[str, Any]):
    STORE.ensure_seeded()
    name = body.get("name", "tenant")
    return {"tenant": name, "api_key": f"mock_key_{uuid.uuid4().hex[:12]}"}


@router.get("/v1/ndr")
def list_ndrs(
    status: str = Query("open"),
    page: int = Query(1, ge=1),
    per_page: int = Query(50, ge=1, le=100),
    awb: str | None = Query(None),
):
    STORE.ensure_seeded()
    chaos = _maybe_inject_chaos()
    if chaos:
        return chaos

    with STORE.lock:
        if awb:
            item = STORE.ndrs.get(awb)
            items = [item] if item else []
            return {"items": items, "page": 1, "per_page": per_page, "next_page": None, "total": len(items)}
        all_items = [v for v in STORE.ndrs.values() if v.get("status", "open") == status]
        start = (page - 1) * per_page
        end = start + per_page
        sliced = all_items[start:end]
        next_page = page + 1 if end < len(all_items) else None
        return {"items": sliced, "page": page, "per_page": per_page, "next_page": next_page, "total": len(all_items)}


@router.get("/v1/shipments/{awb}")
def get_shipment(awb: str):
    STORE.ensure_seeded()
    chaos = _maybe_inject_chaos()
    if chaos:
        return chaos
    with STORE.lock:
        ship = STORE.shipments.get(awb)
        if not ship:
            raise HTTPException(status_code=404, detail={"error": {"code": "NOT_FOUND", "message": f"Unknown AWB {awb}"}})
        return ship


@router.get("/v1/pincodes/{pincode}")
def check_pincode(pincode: str):
    STORE.ensure_seeded()
    res = local_pincode_lookup(pincode)
    if not res["valid_format"]:
        raise HTTPException(status_code=400, detail={"error": {"code": "INVALID_PINCODE", "message": res["reason"]}})
    return {"pincode": pincode, "serviceable": res["serviceable"], "city": res.get("city"), "state": res.get("state")}


@router.post("/v1/shipments/{awb}/reattempt")
def schedule_reattempt(awb: str, body: dict[str, Any], idempotency_key: str | None = Header(default=None)):
    STORE.ensure_seeded()
    chaos = _maybe_inject_chaos(is_write=True)
    if chaos:
        return chaos

    req_date_str = body.get("date", "")
    slot = body.get("slot", "")
    if slot not in ("morning", "afternoon", "evening"):
        raise HTTPException(status_code=400, detail="Invalid slot")
    try:
        req_date = date.fromisoformat(req_date_str)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Invalid date format") from exc

    today = now_ist().date()
    if req_date < today or req_date > today + timedelta(days=3) or req_date.weekday() == 6:
        raise HTTPException(status_code=422, detail="Date must be today..+3 days (IST) and not Sunday")

    with STORE.lock:
        if idempotency_key and f"reattempt:{awb}:{idempotency_key}" in STORE.idem_results:
            return STORE.idem_results[f"reattempt:{awb}:{idempotency_key}"]

        ship = STORE.shipments.get(awb)
        if not ship:
            raise HTTPException(status_code=404, detail="Shipment not found")

        ship["status"] = "REATTEMPT_SCHEDULED"
        ship["reattempt"] = {"date": req_date_str, "slot": slot, "note": body.get("note", "")}
        ship["timeline"].append(
            {
                "type": "reattempt",
                "at": datetime.now(IST).isoformat(),
                "details": {"date": req_date_str, "slot": slot, "note": body.get("note", "")},
            }
        )
        if awb in STORE.ndrs:
            STORE.ndrs[awb]["status"] = "closed"

        result = {"ok": True, "awb": awb, "status": "REATTEMPT_SCHEDULED", "reattempt": ship["reattempt"]}
        if idempotency_key:
            STORE.idem_results[f"reattempt:{awb}:{idempotency_key}"] = result

        if STORE.chaos["drop_next_write_response"]:
            # Simulate a write that SUCCEEDED in TMS, whose HTTP response was lost!
            STORE.chaos["drop_next_write_response"] = False
            return JSONResponse(status_code=504, content={"error": {"code": "GATEWAY_TIMEOUT", "message": "Simulated lost response after commit"}})

        return result


@router.post("/v1/shipments/{awb}/address")
def update_address(awb: str, body: dict[str, Any], idempotency_key: str | None = Header(default=None)):
    STORE.ensure_seeded()
    chaos = _maybe_inject_chaos(is_write=True)
    if chaos:
        return chaos
    pincode = body.get("pincode", "")
    if not is_valid_pincode_format(pincode) or not local_pincode_lookup(pincode)["serviceable"]:
        raise HTTPException(status_code=422, detail="Unserviceable or invalid pincode")

    with STORE.lock:
        if idempotency_key and f"address:{awb}:{idempotency_key}" in STORE.idem_results:
            return STORE.idem_results[f"address:{awb}:{idempotency_key}"]

        ship = STORE.shipments.get(awb)
        if not ship:
            raise HTTPException(status_code=404, detail="Shipment not found")
        ship["address"] = {
            "line1": body.get("line1", ""),
            "landmark": body.get("landmark", ""),
            "city": body.get("city", ship["address"].get("city", "")),
            "pincode": pincode,
        }
        ship["status"] = "ADDRESS_UPDATED"
        ship["timeline"].append({"type": "address", "at": datetime.now(IST).isoformat(), "details": ship["address"]})
        if awb in STORE.ndrs:
            STORE.ndrs[awb]["status"] = "closed"

        result = {"ok": True, "awb": awb, "status": "ADDRESS_UPDATED", "address": ship["address"]}
        if idempotency_key:
            STORE.idem_results[f"address:{awb}:{idempotency_key}"] = result
        if STORE.chaos["drop_next_write_response"]:
            STORE.chaos["drop_next_write_response"] = False
            return JSONResponse(status_code=504, content={"error": {"code": "GATEWAY_TIMEOUT", "message": "Simulated lost response after commit"}})
        return result


@router.post("/v1/shipments/{awb}/payment-mode")
def update_payment_mode(awb: str, body: dict[str, Any], idempotency_key: str | None = Header(default=None)):
    STORE.ensure_seeded()
    chaos = _maybe_inject_chaos(is_write=True)
    if chaos:
        return chaos
    if body.get("mode") != "prepaid":
        raise HTTPException(status_code=400, detail="Only mode='prepaid' supported")

    with STORE.lock:
        if idempotency_key and f"payment:{awb}:{idempotency_key}" in STORE.idem_results:
            return STORE.idem_results[f"payment:{awb}:{idempotency_key}"]
        ship = STORE.shipments.get(awb)
        if not ship:
            raise HTTPException(status_code=404, detail="Shipment not found")
        ship["payment_mode"] = "PREPAID"
        ship["status"] = "PREPAID_LINK_SENT"
        ship["timeline"].append({"type": "payment_mode", "at": datetime.now(IST).isoformat(), "details": {"mode": "prepaid"}})
        if awb in STORE.ndrs:
            STORE.ndrs[awb]["status"] = "closed"
        result = {"ok": True, "awb": awb, "payment_mode": "PREPAID", "status": "PREPAID_LINK_SENT"}
        if idempotency_key:
            STORE.idem_results[f"payment:{awb}:{idempotency_key}"] = result
        return result


@router.post("/v1/shipments/{awb}/rto")
def confirm_rto(awb: str, body: dict[str, Any], idempotency_key: str | None = Header(default=None)):
    STORE.ensure_seeded()
    chaos = _maybe_inject_chaos(is_write=True)
    if chaos:
        return chaos
    with STORE.lock:
        if idempotency_key and f"rto:{awb}:{idempotency_key}" in STORE.idem_results:
            return STORE.idem_results[f"rto:{awb}:{idempotency_key}"]
        ship = STORE.shipments.get(awb)
        if not ship:
            raise HTTPException(status_code=404, detail="Shipment not found")
        ship["status"] = "RTO_CONFIRMED"
        ship["timeline"].append({"type": "rto", "at": datetime.now(IST).isoformat(), "details": {"reason": body.get("reason", "customer_refused")}})
        if awb in STORE.ndrs:
            STORE.ndrs[awb]["status"] = "closed"
        result = {"ok": True, "awb": awb, "status": "RTO_CONFIRMED"}
        if idempotency_key:
            STORE.idem_results[f"rto:{awb}:{idempotency_key}"] = result
        return result


@router.post("/v1/shipments/{awb}/opt-out")
def opt_out(awb: str, idempotency_key: str | None = Header(default=None)):
    STORE.ensure_seeded()
    with STORE.lock:
        ship = STORE.shipments.get(awb)
        if not ship:
            raise HTTPException(status_code=404, detail="Shipment not found")
        ship["opted_out"] = True
        ship["status"] = "OPTED_OUT"
        ship["timeline"].append({"type": "opt_out", "at": datetime.now(IST).isoformat(), "details": {}})
        if awb in STORE.ndrs:
            STORE.ndrs[awb]["status"] = "closed"
        return {"ok": True, "awb": awb, "opted_out": True}


@router.post("/v1/webhooks")
def register_webhook(body: dict[str, Any]):
    url = body.get("url", "")
    if url:
        STORE.webhooks.append(url)
    return {"ok": True, "url": url}


@router.post("/v1/sandbox/ndr")
def create_sandbox_ndr(body: dict[str, Any]):
    STORE.ensure_seeded()
    awb = f"DLVSANDBOX{random.randint(100000, 999999)}"
    ndr_id = f"NDRSANDBOX{random.randint(10000, 99999)}"
    reason_code = body.get("reason_code", "CUSTOMER_NOT_REACHABLE")
    remark_defaults = {
        "CUSTOMER_NOT_REACHABLE": "Phone switched off, no answer at door",
        "ADDRESS_ISSUE": "Address incomplete, house number missing",
        "FUTURE_DELIVERY_REQUESTED": "Customer asked to come later",
        "CUSTOMER_REFUSED": "Refused at door",
        "COD_NOT_READY": "Customer did not have cash",
    }
    ev = {
        "ndr_id": ndr_id,
        "awb": awb,
        "brand": body.get("brand", "boAt"),
        "reason_code": reason_code,
        "courier_remark": body.get("courier_remark") or remark_defaults.get(reason_code, "Delivery failed"),
        "attempt_no": 1,
        "attempted_at": datetime.now(IST).isoformat(),
        "payment_mode": "COD",
        "cod_amount": 799,
        "customer": {
            "name": body.get("customer_name", "Aarav Mehta"),
            "phone": f"98{random.randint(10000000, 99999999)}",
            "preferred_language": body.get("language"),
        },
        "address": {
            "line1": "24, MG Road",
            "city": body.get("city", "Pune"),
            "pincode": body.get("pincode", "411021"),
        },
        "items": [{"sku": "SKU1001", "name": "Wireless Earbuds", "qty": 1}],
        "status": "open",
    }
    with STORE.lock:
        STORE.ndrs[awb] = ev
        STORE.shipments[awb] = {
            **ev,
            "status": "NDR_OPEN",
            "reattempt": None,
            "opted_out": False,
            "timeline": [{"type": "ndr_created", "at": ev["attempted_at"], "details": {"reason_code": reason_code}}],
        }
    return ev
