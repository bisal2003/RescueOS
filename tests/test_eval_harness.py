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
from app.eval_runner import run_rescuebench_300
from app.main import app
from app.mock_tms import STORE, create_sandbox_ndr


def test_rescuebench_300_conversations():
    init_db()
    STORE.ensure_seeded()
    report = run_rescuebench_300(app)
    metrics = report["metrics"]
    print("RescueBench Metrics:", metrics)
    assert metrics["total_cases"] == 300
    assert metrics["pii_leaks"] == 0
    assert metrics["duplicate_writes"] == 0
    assert metrics["overall_accuracy_pct"] >= 95.0, f"Sample failures: {report['sample_failures']}"
    assert metrics["cost_per_rescue_inr"] <= 10.0


def test_exact_eval_http_hooks():
    init_db()
    STORE.ensure_seeded()
    ev = create_sandbox_ndr({"reason_code": "COD_NOT_READY", "language": "hinglish"})
    awb = ev["awb"]

    # Point settings.tms_base_url at local mock-tms via TestClient patching for end-to-end HTTP hook test
    from app import config, main

    orig_base = config.settings.tms_base_url
    try:
        # Patch _make_transport or call via direct app test
        tc = TestClient(app)

        # Verify eval endpoint rejects when disabled, accepts when enabled
        config.settings.enable_eval_hooks = False
        r_disabled = tc.post("/api/eval/conversations", json={"awb": awb, "tms_api_key": "k_eval"})
        assert r_disabled.status_code == 403

        config.settings.enable_eval_hooks = True
        # Monkeypatch TMSClient._client to route to TestClient(/mock-tms) for offline HTTP test
        import httpx
        from app.tms_client import TMSClient

        orig_client_fn = TMSClient._client

        class LocalTransport(httpx.BaseTransport):
            def handle_request(self, request: httpx.Request) -> httpx.Response:
                path = request.url.raw_path.decode("utf-8")
                if not path.startswith("/mock-tms"):
                    path = "/mock-tms" + path
                resp = tc.request(request.method, path, content=request.content, headers=dict(request.headers))
                return httpx.Response(resp.status_code, headers=dict(resp.headers), content=resp.content)

        TMSClient._client = lambda self: httpx.Client(
            base_url="http://testserver/mock-tms",
            transport=LocalTransport(),
            headers={"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"},
        )
        try:
            r1 = tc.post("/api/eval/conversations", json={"awb": awb, "tms_api_key": "eval_tenant_1"})
            assert r1.status_code == 200
            d1 = r1.json()
            assert "conversation_id" in d1 and len(d1["messages"]) == 1

            r2 = tc.post(f"/api/eval/conversations/{d1['conversation_id']}/messages", json={"text": "Cash nahi tha. Online pay kar sakta hoon kya?"})
            assert r2.status_code == 200
            r3 = tc.post(f"/api/eval/conversations/{d1['conversation_id']}/messages", json={"text": "Haan sahi hai"})
            assert r3.status_code == 200
            assert STORE.shipments[awb]["payment_mode"] == "PREPAID"
        finally:
            TMSClient._client = orig_client_fn
    finally:
        config.settings.tms_base_url = orig_base
