from __future__ import annotations

import hashlib
import json
import random
import threading
import time
from collections import deque
from typing import Any

import httpx

from app.config import settings
from app.db import db_session
from app.models import ActionOutbox, TimelineEvent
from app.pincode import local_pincode_lookup


class PriorityRateLimiter:
    """
    Per-API-key 30 req/min sliding-window rate limiter with two priority lanes:
    - high: live chat / eval calls / write-backs
    - low: background paginated NDR polling (yields whenever high-priority waiters exist)
    """

    def __init__(self, max_per_minute: int = 30) -> None:
        self.max_per_minute = max(1, max_per_minute)
        self._lock = threading.Lock()
        self._timestamps: dict[str, deque[float]] = {}
        self._cooldown_until: dict[str, float] = {}
        self._high_waiters: dict[str, int] = {}

    def set_cooldown(self, key: str, retry_after_seconds: float) -> None:
        with self._lock:
            self._cooldown_until[key] = max(
                self._cooldown_until.get(key, 0.0),
                time.monotonic() + max(0.5, retry_after_seconds),
            )

    def acquire(self, key: str, priority: str = "high", timeout: float = 15.0) -> None:
        deadline = time.monotonic() + timeout
        is_high = priority == "high"
        if is_high:
            with self._lock:
                self._high_waiters[key] = self._high_waiters.get(key, 0) + 1
        try:
            while True:
                wait_for = 0.0
                with self._lock:
                    now = time.monotonic()
                    cd = self._cooldown_until.get(key, 0.0)
                    if cd > now:
                        wait_for = cd - now
                    elif not is_high and self._high_waiters.get(key, 0) > 0:
                        wait_for = 0.15
                    else:
                        q = self._timestamps.setdefault(key, deque())
                        while q and now - q[0] >= 60.0:
                            q.popleft()
                        # Reserve 3 slots/min for high-priority live requests so polling never starves eval
                        effective_limit = self.max_per_minute if is_high else max(1, self.max_per_minute - 3)
                        if len(q) < effective_limit:
                            q.append(now)
                            return
                        wait_for = max(0.05, 60.0 - (now - q[0]) + 0.05)

                if time.monotonic() + wait_for > deadline:
                    return  # Avoid deadlocking synchronous eval; server will return 429 if exceeded
                time.sleep(min(wait_for, 0.5))
        finally:
            if is_high:
                with self._lock:
                    self._high_waiters[key] = max(0, self._high_waiters.get(key, 1) - 1)


_RATE_LIMITER = PriorityRateLimiter(settings.tms_rate_limit_per_min)
_PINCODE_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}
_PINCODE_CACHE_LOCK = threading.Lock()


class TMSClientError(RuntimeError):
    def __init__(self, message: str, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


class TMSClient:
    """
    Resilient, multi-tenant Dellivery TMS client.
    - Scoped per `api_key` (safe for concurrent eval tests with different tenant keys).
    - Handles 429 + Retry-After, 5xx exponential backoff with jitter, and paginated /v1/ndr.
    - Implements Write-Ahead ActionOutbox + Idempotency-Key + GET reconciliation on lost responses.
    """

    def __init__(
        self,
        api_key: str,
        base_url: str | None = None,
        transport: httpx.BaseTransport | None = None,
        max_retries: int = 4,
    ) -> None:
        self.api_key = api_key or settings.tms_api_key
        self.base_url = (base_url or settings.tms_base_url).rstrip("/")
        self.max_retries = max_retries
        self._transport = transport

    def _client(self) -> httpx.Client:
        return httpx.Client(
            base_url=self.base_url,
            timeout=settings.tms_timeout_seconds,
            transport=self._transport,
            headers={
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
                "User-Agent": "RescueOS-TMS-Client/1.0",
            },
        )

    def _request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
        priority: str = "high",
    ) -> tuple[int, Any]:
        last_exc: Exception | None = None
        last_status: int | None = None

        with self._client() as client:
            for attempt in range(self.max_retries + 1):
                _RATE_LIMITER.acquire(self.api_key or "anon", priority=priority)
                try:
                    resp = client.request(method, path, params=params, json=json_body, headers=headers)
                    last_status = resp.status_code

                    if resp.status_code == 429:
                        retry_after = float(resp.headers.get("Retry-After", "2"))
                        _RATE_LIMITER.set_cooldown(self.api_key or "anon", retry_after)
                        if attempt < self.max_retries:
                            time.sleep(min(retry_after, 3.0))
                            continue

                    if resp.status_code >= 500:
                        if attempt < self.max_retries:
                            backoff = min(3.0, (0.35 * (2**attempt)) + random.uniform(0.05, 0.25))
                            time.sleep(backoff)
                            continue
                        raise TMSClientError(f"TMS 5xx error ({resp.status_code}): {resp.text[:200]}", resp.status_code)

                    if resp.status_code >= 400:
                        raise TMSClientError(f"TMS 4xx error ({resp.status_code}): {resp.text[:300]}", resp.status_code)

                    data = resp.json() if resp.content else {}
                    return resp.status_code, data

                except (httpx.TimeoutException, httpx.TransportError) as exc:
                    last_exc = exc
                    if attempt < self.max_retries:
                        backoff = min(2.5, (0.3 * (2**attempt)) + random.uniform(0.05, 0.2))
                        time.sleep(backoff)
                        continue
                    raise TMSClientError(f"TMS transport/timeout failure: {exc}", last_status) from exc

        raise TMSClientError(f"TMS request exhausted retries: {last_exc}", last_status)

    def get_ndr_page(
        self,
        *,
        status: str = "open",
        page: int = 1,
        per_page: int = 50,
        awb: str | None = None,
        priority: str = "low",
    ) -> dict[str, Any]:
        params: dict[str, Any] = {"status": status, "page": page, "per_page": per_page}
        if awb:
            params["awb"] = awb
            priority = "high"
        _, data = self._request("GET", "/v1/ndr", params=params, priority=priority)
        return data

    def fetch_all_ndrs(self, status: str = "open", per_page: int = 50, max_pages: int = 100) -> list[dict[str, Any]]:
        results: list[dict[str, Any]] = []
        seen_ids: set[str] = set()
        page = 1
        while page <= max_pages:
            data = self.get_ndr_page(status=status, page=page, per_page=per_page, priority="low")
            items = data.get("items") or data.get("data") or data.get("ndrs") or []
            for item in items:
                key = str(item.get("ndr_id") or item.get("awb"))
                if key not in seen_ids:
                    seen_ids.add(key)
                    results.append(item)
            next_page = data.get("next_page")
            if not next_page:
                break
            page = int(next_page) if isinstance(next_page, int) or str(next_page).isdigit() else page + 1
        return results

    def get_shipment(self, awb: str) -> dict[str, Any]:
        _, data = self._request("GET", f"/v1/shipments/{awb}", priority="high")
        return data

    def check_pincode(self, pincode: str, expected_city: str | None = None) -> dict[str, Any]:
        local = local_pincode_lookup(pincode, expected_city=expected_city)
        if not local["valid_format"]:
            return local
        cache_key = f"{self.base_url}:{pincode}:{expected_city or ''}"
        now = time.monotonic()
        with _PINCODE_CACHE_LOCK:
            cached = _PINCODE_CACHE.get(cache_key)
            if cached and now - cached[0] < 300:
                return cached[1]
        try:
            _, remote = self._request("GET", f"/v1/pincodes/{pincode}", priority="high")
            merged = {**local, **remote}
            if "serviceable" not in merged:
                merged["serviceable"] = True
            with _PINCODE_CACHE_LOCK:
                _PINCODE_CACHE[cache_key] = (now, merged)
            return merged
        except TMSClientError as exc:
            if exc.status_code in (400, 404, 422):
                return {**local, "serviceable": False, "reason": f"Pincode {pincode} rejected by TMS."}
            return local  # Graceful fallback to local directory if TMS pincode endpoint flaps

    def register_webhook(self, url: str) -> dict[str, Any]:
        _, data = self._request("POST", "/v1/webhooks", json_body={"url": url}, priority="low")
        return data

    def create_sandbox_ndr(self, payload: dict[str, Any]) -> dict[str, Any]:
        _, data = self._request("POST", "/v1/sandbox/ndr", json_body=payload, priority="high")
        return data

    @staticmethod
    def build_idempotency_key(awb: str, conversation_id: str, action_type: str, payload: dict[str, Any]) -> str:
        canonical = json.dumps(
            {"awb": awb, "conv": conversation_id, "action": action_type, "payload": payload},
            sort_keys=True,
        )
        return "rsk_" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:28]

    @staticmethod
    def _matches_expected_state(shipment: dict[str, Any], action_type: str, expected: dict[str, Any]) -> bool:
        """
        Inspect GET /v1/shipments/{awb} payload + timeline to verify whether a lost-response write succeeded.
        """
        if not shipment:
            return False
        timeline = shipment.get("timeline") or shipment.get("events") or []
        status = str(shipment.get("status") or "").lower()

        if action_type == "reattempt":
            reattempt = shipment.get("reattempt") or shipment.get("scheduled_reattempt") or {}
            if reattempt.get("date") == expected.get("date") and reattempt.get("slot") == expected.get("slot"):
                return True
            if "reattempt" in status and shipment.get("reattempt_date") == expected.get("date"):
                return True
            for ev in timeline:
                if ev.get("type") == "reattempt" or ev.get("action") == "reattempt":
                    details = ev.get("details") or ev
                    if details.get("date") == expected.get("date") and details.get("slot") == expected.get("slot"):
                        return True
        elif action_type == "address":
            addr = shipment.get("address") or {}
            if addr.get("pincode") == expected.get("pincode") and addr.get("line1") == expected.get("line1"):
                return True
        elif action_type == "payment-mode":
            if str(shipment.get("payment_mode") or "").lower() == "prepaid":
                return True
        elif action_type == "rto":
            if "rto" in status:
                return True
        elif action_type == "opt-out":
            if shipment.get("opted_out") is True or "opt" in status:
                return True
        return False

    def execute_idempotent_write(
        self,
        *,
        awb: str,
        conversation_id: str,
        action_type: str,
        payload: dict[str, Any],
        actor: str = "AI",
    ) -> dict[str, Any]:
        """
        Write-Ahead Outbox + Idempotency-Key + Lost-Response Reconciliation:
        1. Deduplicate via deterministic Idempotency-Key in local action_outbox.
        2. Capture before_state via GET /v1/shipments/{awb} (best-effort).
        3. Send POST with Idempotency-Key header.
        4. If response is lost (timeout/transport error/5xx), reconcile via GET /v1/shipments/{awb}
           BEFORE retrying, and only retry if state was not already applied.
        """
        idem_key = self.build_idempotency_key(awb, conversation_id, action_type, payload)
        endpoint_map = {
            "reattempt": f"/v1/shipments/{awb}/reattempt",
            "address": f"/v1/shipments/{awb}/address",
            "payment-mode": f"/v1/shipments/{awb}/payment-mode",
            "rto": f"/v1/shipments/{awb}/rto",
            "opt-out": f"/v1/shipments/{awb}/opt-out",
        }
        path = endpoint_map[action_type]

        # Check existing outbox record for duplicate prevention
        with db_session() as db:
            existing = db.query(ActionOutbox).filter(ActionOutbox.idempotency_key == idem_key).first()
            if existing and existing.status in ("COMPLETED", "RECONCILED_SUCCESS"):
                return {
                    "ok": True,
                    "status": existing.status,
                    "idempotency_key": idem_key,
                    "deduped": True,
                    "reconciled": existing.reconciled_from_timeout,
                    "retry_count": existing.retry_count,
                }

        before_state: dict[str, Any] = {}
        try:
            before_state = self.get_shipment(awb)
        except Exception:
            before_state = {}

        with db_session() as db:
            outbox = db.query(ActionOutbox).filter(ActionOutbox.idempotency_key == idem_key).first()
            if not outbox:
                outbox = ActionOutbox(
                    idempotency_key=idem_key,
                    awb=awb,
                    conversation_id=conversation_id,
                    action_type=action_type,
                    payload_json=json.dumps(payload),
                    expected_state_json=json.dumps(payload),
                    before_state_json=json.dumps(before_state)[:2000],
                    status="EXECUTING",
                    actor=actor,
                )
                db.add(outbox)
                db.flush()
            outbox_id = outbox.id

        # Execute write with explicit lost-response reconciliation on uncertain failure
        retry_count = 0
        last_status: int | None = None
        reconciled = False
        error_msg = ""

        with self._client() as client:
            for attempt in range(self.max_retries + 1):
                _RATE_LIMITER.acquire(self.api_key or "anon", priority="high")
                try:
                    resp = client.post(path, json=payload, headers={"Idempotency-Key": idem_key})
                    last_status = resp.status_code

                    if resp.status_code == 429:
                        retry_after = float(resp.headers.get("Retry-After", "2"))
                        _RATE_LIMITER.set_cooldown(self.api_key or "anon", retry_after)
                        retry_count += 1
                        if attempt < self.max_retries:
                            time.sleep(min(retry_after, 3.0))
                            continue

                    if resp.status_code >= 500:
                        # Uncertain server state: reconcile via GET before retrying
                        retry_count += 1
                        try:
                            current = self.get_shipment(awb)
                            if self._matches_expected_state(current, action_type, payload):
                                reconciled = True
                                break
                        except Exception:
                            pass
                        if attempt < self.max_retries:
                            time.sleep(min(2.5, 0.35 * (2**attempt) + random.uniform(0.05, 0.2)))
                            continue
                        error_msg = f"TMS {resp.status_code}: {resp.text[:200]}"
                        break

                    if resp.status_code >= 400:
                        error_msg = f"TMS {resp.status_code}: {resp.text[:300]}"
                        break

                    # Clean 2xx success
                    with db_session() as db:
                        rec = db.get(ActionOutbox, outbox_id)
                        if rec:
                            rec.status = "COMPLETED"
                            rec.retry_count = retry_count
                            rec.last_http_status = last_status
                        db.add(
                            TimelineEvent(
                                awb=awb,
                                conversation_id=conversation_id,
                                actor=f"{actor}_AGENT" if actor == "AI" else "OPS_HUMAN",
                                event_type=f"tms_{action_type}_completed",
                                summary=f"TMS {action_type} committed (HTTP {last_status})",
                                details_json=json.dumps(
                                    {
                                        "idempotency_key": idem_key,
                                        "retry_count": retry_count,
                                        "http_status": last_status,
                                        "payload": payload,
                                    }
                                ),
                            )
                        )
                    return {
                        "ok": True,
                        "status": "COMPLETED",
                        "idempotency_key": idem_key,
                        "deduped": False,
                        "reconciled": False,
                        "retry_count": retry_count,
                    }

                except (httpx.TimeoutException, httpx.TransportError) as exc:
                    # Lost response or timeout: MUST reconcile via GET before retrying!
                    retry_count += 1
                    error_msg = str(exc)
                    try:
                        current = self.get_shipment(awb)
                        if self._matches_expected_state(current, action_type, payload):
                            reconciled = True
                            break
                    except Exception:
                        pass
                    if attempt < self.max_retries:
                        time.sleep(min(2.5, 0.35 * (2**attempt) + random.uniform(0.05, 0.2)))
                        continue

        final_status = "RECONCILED_SUCCESS" if reconciled else ("UNCERTAIN_ESCALATED" if last_status is None or last_status >= 500 else "FAILED")
        with db_session() as db:
            rec = db.get(ActionOutbox, outbox_id)
            if rec:
                rec.status = final_status
                rec.retry_count = retry_count
                rec.last_http_status = last_status
                rec.reconciled_from_timeout = reconciled
                rec.error_message = error_msg
            db.add(
                TimelineEvent(
                    awb=awb,
                    conversation_id=conversation_id,
                    actor="TMS_SYNC",
                    event_type=f"tms_{action_type}_{final_status.lower()}",
                    summary=(
                        f"Lost response reconciled via GET /v1/shipments/{awb} — zero duplicate writes"
                        if reconciled
                        else f"TMS {action_type} ended with {final_status}: {error_msg[:120]}"
                    ),
                    details_json=json.dumps(
                        {
                            "idempotency_key": idem_key,
                            "retry_count": retry_count,
                            "http_status": last_status,
                            "reconciled_from_timeout": reconciled,
                            "error": error_msg[:200],
                        }
                    ),
                )
            )

        return {
            "ok": reconciled,
            "status": final_status,
            "idempotency_key": idem_key,
            "deduped": False,
            "reconciled": reconciled,
            "retry_count": retry_count,
            "error": error_msg,
        }
