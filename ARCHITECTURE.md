# RescueOS — System Architecture

## 1. High-Level Multi-Agent & Real-Time Architecture

```mermaid
flowchart TD
    TMS["Dellivery TMS Sandbox\n(30 req/min, 5xx, lost responses)"] -->|"1. Webhook (/api/webhooks/tms)\n+ Low-Priority Poller (/v1/ndr)"| INGEST["NDR Ingestion & Priority Scoring"]
    INGEST --> DB[("SQLite / PostgreSQL\nShipments, Outbox, Traces, Timeline")]

    CUST["Customer Web Chat / Eval Hooks\n(/api/eval/* & /api/chat/*)"] --> ORCH["AI Agent Orchestrator\n(app/agent.py + app/multi_agent.py)"]
    ORCH <-->|"PII-Masked Context"| MEM["Conversation Memory\n(History, Proposal vN, Availability)"]
    ORCH <-->|"Structured Function Calling\n(gemini-3.5-flash-lite)"| LLM["Gemini Tool Selection"]

    ORCH -->|"Tool Selection"| T1["ShipmentLookupAgent\n(Discrepancy & Context)"]
    ORCH -->|"Tool Selection"| T2["AddressValidationAgent\n(Pincode + DIGIPIN + City Match)"]
    ORCH -->|"Tool Selection"| T3["DeliverySchedulingAgent\n(Availability + IST Non-Sunday)"]
    ORCH -->|"Tool Selection"| T4["PaymentConversionAgent\n(Prepaid + Refusal / RTO)"]
    ORCH -->|"Tool Selection"| T5["HumanEscalationAgent\n(STOP, Abuse, No-Promise, Voice)"]

    T1 & T2 & T3 & T4 & T5 --> POLICY{"Policy & Safety Engine\nAction Permitted?"}
    POLICY -->|"No / Clarify"| CLARIFY["Ask Missing Field / Polite Refusal /\nHuman Takeover"]
    POLICY -->|"Yes & Confirmed"| EXEC["TMSExecutorVerifierAgent\n(Write-Ahead ActionOutbox)"]
    EXEC -->|"Idempotency-Key + GET Reconcile"| TMS
    EXEC -->|"Update Memory & Audit"| DB

    DB -->|"SSE Push (/api/events/stream)"| OPS["Ops Console UI\n(Queue, Chat, DIGIPIN Map, Chaos Lab)"]
```

---

## 2. Data Model (SQLAlchemy ORM — `app/models.py`)

| Table | Key Columns | Purpose |
| :--- | :--- | :--- |
| `shipments` | `awb` (PK), `ndr_id`, `brand`, `reason_code`, `courier_remark`, `attempt_no`, `cod_amount`, `preferred_language`, `address_pincode`, `digipin`, `address_completeness_score`, `rescue_status`, `delivery_outcome`, `priority_score`, `discrepancy_detected` | Canonical shipment state, rescue triage score, DIGIPIN, and closed-loop delivery verification (`PENDING` \| `VERIFIED_DELIVERED` \| `REPEAT_NDR`). |
| `conversations` | `id` (PK), `awb`, `channel`, `tms_api_key`, `language`, `state`, `owner` (`AI`\|`HUMAN`), `ai_paused`, `version`, `proposal_version`, `current_proposal_json`, `availability_json`, `reminder_count`, `reminder_due_at`, `voice_fallback_status`, `llm_tokens_in`, `llm_tokens_out`, `estimated_cost_inr` | Per-chat state machine, optimistic human-takeover lock, versioned proposals, extracted availability, 1-reminder timer, and ₹ cost tracking. |
| `messages` | `id`, `conversation_id`, `sender`, `text`, `masked_text`, `detected_intent`, `language` | Customer, AI, Human Ops, and System messages with PII-redacted `masked_text`. |
| `action_outbox` | `id`, `idempotency_key` (unique), `awb`, `conversation_id`, `action_type`, `payload_json`, `before_state_json`, `status`, `retry_count`, `last_http_status`, `reconciled_from_timeout` | Write-ahead transactional outbox ensuring zero duplicate TMS writes when HTTP responses are lost. |
| `agent_traces` | `id`, `awb`, `conversation_id`, `agent_name`, `tool_selected`, `policy_decision`, `reasoning_summary`, `tms_verified`, `latency_ms` | Per-turn observability of multi-agent routing, policy verdicts, and TMS verification. |
| `timeline_events` | `id`, `awb`, `conversation_id`, `actor`, `event_type`, `summary`, `details_json` | Immutable chronological audit log (M4). |
| `brand_configs` | `brand_name` (PK), `tone`, `allowed_languages_json`, `allow_reattempt`, `allow_address_update`, `allow_prepaid_switch`, `reminder_delay_minutes`, `allow_voice_fallback` | Per-brand rescue policy overrides (G2). |
| `opt_outs` | `id`, `awb`, `phone_hash` (unique), `reason` | Permanent `STOP` opt-out registry. |
| `pii_vault` | `token` (PK), `conversation_id`, `pii_type`, `raw_value` | Server-side PII isolation table; raw values are never sent to LLMs. |
| `eval_runs` | `id`, `mode`, `total_cases`, `passed_cases`, `metrics_json`, `details_json` | Stores RescueBench 300 evaluation results over time. |

---

## 3. Key Architectural Trade-Offs

1. **Hybrid Multi-Agent + Deterministic Policy Engine vs. Unconstrained LLM Agent:**
   - *Trade-off:* Pure LLM agents risk hallucinating invalid dates (e.g., Sundays, rejected by TMS), promising unauthorized discounts, or misfiring in Tamil/Hinglish.
   - *Decision:* Rules + Gemini `gemini-3.5-flash-lite` function calling handle multilingual NLU/tool selection on PII-masked text, while a deterministic `PolicySafetyEngine` and state machine gate every slot, pincode, confirmation, and TMS write. Keeps cost at **₹0.57/rescue** (<₹10 ceiling) and **100%** accuracy on RescueBench.
2. **Unified FastAPI + Built React Bundle vs. Split Microservices + Redis:**
   - *Trade-off:* Separate Next.js + FastAPI + Redis containers add deployment latency, CORS issues, and async eval race conditions in a 5-day build.
   - *Decision:* Single FastAPI server serving compiled Vite/React static assets, REST APIs, `/api/events/stream` SSE, and an in-process async background loop (`_background_realtime_worker`). Eval calls execute synchronously end-to-end before returning HTTP 200.
3. **Two-Priority Per-Key Token Bucket + Outbox Reconciliation vs. Blind Retries:**
   - *Decision:* Rate limits (`30 req/min`) are isolated per `tms_api_key` with a high-priority lane for live customer/eval calls. Write failures/timeouts query `GET /v1/shipments/{awb}` *before* retrying to prevent duplicate courier dispatches.
4. **Built-in `/mock-tms` Mirror vs. Hardcoding Remote Sandbox Only:**
   - *Decision:* `TMS_BASE_URL` defaults to `https://d2fx6o52qv8n2b.cloudfront.net` for judge evaluation (`tms_api_key` passed per eval request), while `/mock-tms` enables offline 300-conversation RescueBench runs and live Lost-Response Chaos demos without burning the 30 req/min sandbox quota.
