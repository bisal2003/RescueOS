from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

os.environ["DATABASE_URL"] = "sqlite:///./test_rescueos.db"

from fastapi.testclient import TestClient

from app.db import init_db
from app.digipin import decode_digipin, encode_digipin, is_valid_digipin
from app.eval_runner import run_pass3_and_ablation
from app.main import app
from app.mock_tms import STORE, create_sandbox_ndr
from app.pii import sanitize_text


def test_digipin_encode_decode_and_coord_redaction():
    code = encode_digipin(18.5204, 73.8567)  # Pune
    assert is_valid_digipin(code)
    lat, lon = decode_digipin(code)
    assert abs(lat - 18.5204) < 0.01
    assert abs(lon - 73.8567) < 0.01

    masked = sanitize_text("My location is 18.5204, 73.8567 near SBI ATM")
    assert "18.5204" not in masked
    assert "[COORDINATES_REDACTED]" in masked


def test_digipin_voice_fallback_and_closed_loop_api():
    init_db()
    STORE.ensure_seeded()
    ev = create_sandbox_ndr({"reason_code": "ADDRESS_ISSUE", "language": "hinglish", "city": "Pune"})
    awb = ev["awb"]

    tc = TestClient(app)
    r_start = tc.post("/api/chat/start", json={"awb": awb})
    assert r_start.status_code == 200
    cid = r_start.json()["conversation_id"]

    # Attach DIGIPIN via map coordinates
    r_pin = tc.post(f"/api/chat/{cid}/digipin", json={"lat": 18.5204, "lon": 73.8567})
    assert r_pin.status_code == 200
    d_pin = r_pin.json()
    assert is_valid_digipin(d_pin["digipin"])
    assert d_pin["completeness_score"] >= 85

    # Outbound Voice Fallback simulation
    r_voice = tc.post(
        f"/api/ops/conversations/{cid}/voice-fallback",
        json={"customer_answered": True, "spoken_response": "Flat 302, Shanti Apartments, SBI ATM ke paas, pincode 411021"},
    )
    assert r_voice.status_code == 200
    assert r_voice.json()["voice_status"] == "COMPLETED"

    # Confirm via chat & mark closed-loop delivery outcome
    tc.post(f"/api/chat/{cid}/messages", json={"text": "Haan sahi hai"})
    r_out = tc.post(f"/api/ops/shipments/{awb}/delivery-outcome", json={"outcome": "VERIFIED_DELIVERED"})
    assert r_out.status_code == 200
    assert r_out.json()["delivery_outcome"] == "VERIFIED_DELIVERED"


def test_pass3_stress_and_ablation():
    init_db()
    STORE.ensure_seeded()
    res = run_pass3_and_ablation(app)
    print("Pass^3 Consistency:", res["pass3_consistency_pct"], res["stress_cases"])
    assert res["pass3_consistency_pct"] == 100.0
    assert len(res["ablation"]) == 4


def test_multi_agent_traces_and_realtime_sse_broker():
    init_db()
    STORE.ensure_seeded()
    from app.realtime import BROKER

    q = BROKER.subscribe()
    try:
        ev = create_sandbox_ndr({"reason_code": "FUTURE_DELIVERY_REQUESTED", "language": "en", "city": "Mumbai"})
        awb = ev["awb"]
        tc = TestClient(app)
        r_start = tc.post("/api/chat/start", json={"awb": awb})
        cid = r_start.json()["conversation_id"]
        tc.post(f"/api/chat/{cid}/messages", json={"text": "Deliver tomorrow evening"})
        tc.post(f"/api/chat/{cid}/messages", json={"text": "Yes, correct"})

        detail = tc.get(f"/api/ops/shipments/{awb}").json()
        traces = detail.get("agent_traces", [])
        agent_names = [t["agent_name"] for t in traces]
        assert "ShipmentLookupAgent" in agent_names
        assert "DeliverySchedulingAgent" in agent_names
        assert "TMSExecutorVerifierAgent" in agent_names
        assert any(t["tms_verified"] for t in traces)

        # Verify SSE broker received real-time published events
        events = []
        while not q.empty():
            events.append(q.get_nowait())
        assert len(events) >= 3
    finally:
        BROKER.unsubscribe(q)
