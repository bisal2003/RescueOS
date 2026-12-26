# RescueOS Architecture

## High-Level System Flow

```
  Dellivery TMS Sandbox (30 req/min, 5xx, lost responses)
     │  ▲
     │  │ 1. Webhook (ndr.created) + Priority-Queued Poller (GET /v1/ndr)
     ▼  │ 2. Idempotent Write-Back (Idempotency-Key + GET reconciliation)
┌─────────────────────────────────────────────────────────────────────────┐
│                    RescueOS Unified Backend (FastAPI)                   │
│                                                                         │
│  ┌──────────────────┐   ┌────────────────────────────────────────────┐  │
│  │ Priority Token   │   │ Hybrid Agent Orchestrator                  │  │
│  │ Bucket + Outbox  │◄──┤  - Pre-check: STOP / Abuse / Takeover Lock │  │
│  │ (SQLite/Postgres)│   │  - PII Masking Vault (zero PII in LLM logs)│  │
│  └──────────────────┘   │  - Multilingual NLU (EN/HI/Hinglish/TA)    │  │
│                         │  - Reattempt Readiness & Policy Validator  │  │
│                         │  - Versioned Proposal + 2-Step Confirm     │  │
│                         └────────────────────────────────────────────┘  │
│                                                                         │
│  ┌──────────────────┐   ┌──────────────────┐   ┌─────────────────────┐  │
│  │ Eval Hooks       │   │ Reminder Worker  │   │ RescueBench Runner  │  │
│  │ /api/eval/*      │   │ (max 1 reminder) │   │ (300 convs + Chaos) │  │
│  └──────────────────┘   └──────────────────┘   └─────────────────────┘  │
└─────────────────────────────────────────────────────────────────────────┘
     ▲                               ▲
     │ Customer Web Chat             │ Ops Console (Live Queue, Takeover,
     │ (WhatsApp-style UI)           │ Timeline, Brand Config, Analytics)
```

## Core Design Principles

1. **Single-Service Reliability:** One FastAPI backend serving REST APIs, SSE/polling updates, and the compiled React/Tailwind Ops + WhatsApp Chat UI (zero CORS bugs, synchronous eval execution, single live deployment URL).
2. **Synchronous Eval Guarantee:** `POST /api/eval/conversations/{id}/messages` runs NLU, policy checks, and TMS write-backs synchronously before returning `{"messages": [{"text"}]}` so automated TMS checks never race against background queues.
3. **Two-Priority Rate Limiter (Per `tms_api_key`):** Live chat & eval endpoints get high priority; background NDR polling yields automatically so 30 req/min limits never stall active customer turns.
4. **Reattempt Readiness & Versioned Proposals:** Every customer change (e.g., *"kal nahi, parso evening"*) supersedes prior proposals (`SUPERSEDED` -> `AWAITING_CONFIRMATION`), and reattempts verify the root failure cause is resolved before TMS write-back.
