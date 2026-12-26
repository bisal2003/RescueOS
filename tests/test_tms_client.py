from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

os.environ["DATABASE_URL"] = "sqlite:///./test_rescueos.db"

import httpx
from fastapi.testclient import TestClient

from app.db import init_db
from app.main import app
from app.mock_tms import STORE
from app.tms_client import TMSClient


def _make_transport():
    tc = TestClient(app)

    class LocalTransport(httpx.BaseTransport):
        def handle_request(self, request: httpx.Request) -> httpx.Response:
            path = request.url.raw_path.decode("utf-8")
            if not path.startswith("/mock-tms"):
                path = "/mock-tms" + path
            r = tc.request(request.method, path, content=request.content, headers=dict(request.headers))
            return httpx.Response(r.status_code, headers=dict(r.headers), content=r.content)

    return LocalTransport()


def test_pagination_and_dedup():
    init_db()
    STORE.ensure_seeded()
    client = TMSClient(api_key="test_k1", base_url="http://testserver/mock-tms", transport=_make_transport())
    ndrs = client.fetch_all_ndrs(status="open", per_page=50, max_pages=3)
    assert len(ndrs) == 150
    assert len({n["awb"] for n in ndrs}) == 150


def test_lost_response_reconciliation_prevents_double_reschedule():
    init_db()
    STORE.ensure_seeded()
    from app.mock_tms import create_sandbox_ndr

    ev = create_sandbox_ndr({"reason_code": "CUSTOMER_NOT_REACHABLE", "language": "en"})
    awb = ev["awb"]
    with STORE.lock:
        STORE.chaos["drop_next_write_response"] = True

    client = TMSClient(api_key="test_k2", base_url="http://testserver/mock-tms", transport=_make_transport())
    from app.config import resolve_reattempt_date

    valid_date, _ = resolve_reattempt_date(1)
    payload = {"date": valid_date.isoformat(), "slot": "evening", "note": "test"}

    res1 = client.execute_idempotent_write(awb=awb, conversation_id="conv_test_lr", action_type="reattempt", payload=payload)
    assert res1["ok"] is True
    assert res1["reconciled"] is True
    assert res1["status"] == "RECONCILED_SUCCESS"

    # Second identical call must be deduped via local outbox without hitting TMS again
    res2 = client.execute_idempotent_write(awb=awb, conversation_id="conv_test_lr", action_type="reattempt", payload=payload)
    assert res2["ok"] is True
    assert res2["deduped"] is True

    ship = STORE.shipments[awb]
    reattempts = [t for t in ship["timeline"] if t["type"] == "reattempt"]
    assert len(reattempts) == 1


def test_429_and_5xx_retries():
    init_db()
    STORE.ensure_seeded()
    with STORE.lock:
        STORE.chaos["force_429_next"] = True
        STORE.chaos["inject_5xx_rate"] = 0.25
    try:
        client = TMSClient(api_key="test_k3", base_url="http://testserver/mock-tms", transport=_make_transport(), max_retries=5)
        page = client.get_ndr_page(page=1, per_page=5, priority="high")
        assert len(page["items"]) == 5
    finally:
        STORE.reset_chaos()
