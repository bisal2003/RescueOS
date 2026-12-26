# RescueOS — Dellivery NDR Rescue

Real-time, multi-agent multilingual NDR (Non-Delivery Report) recovery platform built for Dellivery's COD last-mile operations.

---

## Feature Status

| Requirement / Feature | Status | Details |
| :--- | :--- | :--- |
| **M1: Discovery Note** (`docs/discovery.md`) | Done | 2-page FDE discovery covering users, baseline metrics, scope, risks, and kick-off trade-offs |
| **M2: Resilient TMS Integration** | Done | Per-key 30 req/min 2-priority limiter, 429/5xx backoff, pagination, `Idempotency-Key` + `GET` lost-response reconciliation |
| **M3: Multilingual Agent** (EN/HI/Hinglish/TA) | Done | Reason/remark-specific openers, cold-start pincode language inference, 2-step confirmation, 1-reminder cap, IST Sunday blackout |
| **M4: Write-Back & Audit Timeline** | Done | Synchronous TMS write-backs (`reattempt`, `address`, `payment-mode`, `rto`, `opt-out`), `ActionOutbox`, `AgentTrace`, `TimelineEvent` |
| **M5: Real-Time Ops Console** | Done | SSE live stream (`/api/events/stream`), priority queue, WhatsApp simulator, Human Takeover lock, Analytics & Brand Policies |
| **M6: Safety & Privacy** | Done | PII masking before LLM prompts & logs, `no_promise` guardrails, prompt injection defense, immediate `STOP` opt-out |
| **Eval Hooks** (`/api/eval/*`) | Done | `POST /api/eval/conversations` & `POST /api/eval/conversations/{id}/messages` gated by `ENABLE_EVAL_HOOKS` |
| **G1: RescueBench 300 & ₹ Cost** | Done | **300/300 (100.0%)** across EN/HI/Hinglish/TA, **0** PII leaks, **0** duplicate writes, **₹0.57/rescue** (<₹10 gate) |
| **G2: Per-Brand Policies** | Done | Live UI & DB configuration for all 10 pilot brands |
| **Bonus Features** | Done | Native Hindi/Tamil scripts, Pincode serviceability + city-match, DIGIPIN + Leaflet Map picker, Outbound Voice Fallback, Pass³ & Chaos Lab |

---

## Project Structure
- `ARCHITECTURE.md` — System diagram, SQLAlchemy data model, and engineering trade-offs
- `docs/discovery.md` — FDE discovery note (max 2 pages)
- `app/` — FastAPI backend, multi-agent orchestrator, TMS client, PII vault, DIGIPIN encoder, RescueBench runner, `/mock-tms` mirror
- `frontend/` — Vite + React + TypeScript + Tailwind CSS Ops Console (`#161513` warm dark theme)
- `tests/` — 13 automated pytest tests (TMS client, PII/safety, DIGIPIN/voice/Pass³, RescueBench 300, `/api/eval/*` HTTP contract)
- `pilot_pack/` — Hackathon brief, kick-off transcript, 2,000 synthetic NDR events, and 300 gold conversations

---

## Quick Start (Local)

### 1. Install & Build
```bash
pip install -r requirements.txt
cd frontend && npm install && npm run build && cd ..
cp .env.example .env
```
Add your `GEMINI_API_KEY` in `.env` (optional: deterministic fallback works even without an API key; `LLM_MODEL=gemini-3.5-flash-lite`).

### 2. Run Server
```bash
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```
Open **`http://localhost:8000`** (no login required for Ops Console; uses `/mock-tms` automatically when `TMS_API_KEY` is blank, or remote TMS when `tms_api_key` is supplied via `/api/eval/conversations`).

### 3. Run Automated Tests & RescueBench 300
```bash
python -m pytest -v -s
```

---

## Deployment (Docker / Render / Railway)
1. Push repository to GitHub (`.env` and `*.db` are gitignored).
2. Deploy using the included `Dockerfile` (or `render.yaml` Blueprint on Render).
3. Set environment variables on your host:
   - `ENABLE_EVAL_HOOKS=true`
   - `TMS_BASE_URL=https://d2fx6o52qv8n2b.cloudfront.net`
   - `LLM_PROVIDER=gemini`
   - `LLM_MODEL=gemini-3.5-flash-lite`
   - `GEMINI_API_KEY=<your_key>`
4. Verify `/health` returns `{"ok": true, "eval_hooks_enabled": true, ...}` in an incognito browser.

---

## Automated Evaluation Endpoints
Gated by `ENABLE_EVAL_HOOKS=true`:
- `POST /api/eval/conversations` — Body: `{"awb": "...", "tms_api_key": "..."}` → `{"conversation_id": "...", "messages": [{"text": "..."}]}`
- `POST /api/eval/conversations/{id}/messages` — Body: `{"text": "..."}` → `{"messages": [{"text": "..."}]}` (synchronously completes NLU, policy validation, and TMS write-back before returning)

---

## AI Usage Log
- **Development Tools:** Used Antigravity AI coding assistant for scaffolding FastAPI routes, SQLAlchemy models, React/Tailwind UI components, multi-agent orchestration, and pytest suites; every module, prompt, edge case, and failure mode was inspected, debugged, and verified via automated tests and live server checks.
- **Runtime LLM (`gemini-3.5-flash-lite`):** Used strictly as a PII-masked function-calling/structured-extraction fallback inside `app/multi_agent.py` and `app/nlu.py`; all business rules, date/pincode validations, `STOP` opt-outs, and TMS writes remain deterministically controlled by backend code.
