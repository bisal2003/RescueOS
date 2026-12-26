# Discovery Note: Dellivery NDR Rescue Pilot

**Author:** Forward Deployed Engineer (5-Day Placement)  
**Client Sponsor:** Ritu Malhotra (Head of Last-Mile Operations, Dellivery)  
**Operational Stakeholders:** Fatima (NDR Desk Lead, 40-person Gurugram team), Karan (TMS Engineering)

---

## 1. Problem Statement & Today's Process

Dellivery ships COD orders for 2,000 D2C brands (10 pilot brands in the current cohort, including Wakefit, boAt, Plum, Mamaearth, Snitch, Bewakoof, Sugar Cosmetics, Lenskart Lite, Bombay Shaving Co, and The Souled Store). Roughly **18% of COD deliveries fail on the first attempt**, generating a Non-Delivery Report (NDR).

**Current manual workflow:**
1. Couriers log NDR events into the legacy TMS (`CUSTOMER_NOT_REACHABLE`, `ADDRESS_ISSUE`, `FUTURE_DELIVERY_REQUESTED`, `CUSTOMER_REFUSED`, `COD_NOT_READY`).
2. The 40-person NDR desk in Gurugram exports spreadsheets and manually calls customers.
3. They reach only **~35% of customers**, often *after* the courier has already marked the shipment for Return-to-Origin (RTO).
4. Each avoidable RTO costs the brand **₹150–₹200** in two-way freight, driving brand churn (pilot brands currently sit at a **31% RTO rate**).

---

## 2. Users & Core Needs

| User Persona | Primary Need | Key Pain Point Today |
| :--- | :--- | :--- |
| **D2C End Customer** | Fast, frictionless WhatsApp-style resolution in English, Hindi, Hinglish, or Tamil | Missed calls, wrong/incomplete address loops, rigid COD cash issues, spammy follow-ups |
| **NDR Desk Agent (40 staff)** | Prioritized queue, live multilingual transcript, 1-click **Human Takeover**, full shipment timeline | Spreadsheet chasing, low 35% reach, no context on what customer already said |
| **Ops Lead / Ops Head** | Real-time KPIs (contacted, rescued %, TTR), discrepancy flags, **cost per rescue < ₹10** | Slow manual turnaround (>RTO cutoff), no audit trail when reschedules go wrong |
| **D2C Brand Partner** | Lower RTOs without unauthorized discounts/refunds or brand-tone violations | Desk agents previously offered ad-hoc 10% discounts and billed Dellivery |

---

## 3. Success Metrics (4-Week Pilot Targets)

| Metric | Current Baseline | Pilot Target | How Measured |
| :--- | :--- | :--- | :--- |
| **Pilot Brand RTO Rate** | 31% | **< 24%** | Confirmed RTOs / total pilot COD shipments |
| **Outreach Speed** | Manual / post-cutoff | **< 30 min** from NDR | `first_outreach_at - attempted_at` |
| **Re-attempt Success Rate** | Unreliable | **> 70%** | Completed redeliveries / scheduled re-attempts |
| **Median Time to Resolve** | Multi-hour / next day | **< 2 hours** | `resolved_at - ndr_received_at` |
| **Automation Cost / Rescue** | Manual labor | **< ₹10** (target < ₹2) | LLM token cost + messaging cost / rescued shipments |
| **Safety & Compliance** | Manual policy errors | **0** leaks / **0** false promises / **100%** STOP | PII scanner + audit logs + eval suite |

---

## 4. Scope & Non-Scope

### In Scope (5-Day FDE Build)
- **Resilient TMS Ingestion & Write-Back:** Hybrid webhook (`POST /v1/webhooks`) + paginated poller (`GET /v1/ndr`), 30 req/min rate limiter with high-priority lane for live chat, 5xx exponential backoff, `Idempotency-Key` + read-before-retry reconciliation (`GET /v1/shipments/{awb}`).
- **Multilingual Rescue Agent:** Reason-specific openers across all 5 reason codes & 8 courier remarks in **English, Hindi (Devanagari), Hinglish, and Tamil**; smart regional fallback when `preferred_language` is `null` (30.7% of NDRs); two-step confirmation; **one reminder** on no-reply; immediate `STOP` opt-out; polite closure on abuse.
- **Address & Slot Intelligence:** Pre-write `GET /v1/pincodes/{pincode}` serviceability check, 6-digit validation, landmark capture, IST **today-to-+3-days, no-Sunday** slot enforcement, and re-attempt readiness verification.
- **Ops Console & Brand Policy Engine:** Live filterable shipment workbench, WhatsApp-style chat + human takeover lock, per-shipment forensic timeline, per-brand tone/allowed-action config, and RescueBench eval harness on the 300 sample conversations.
- **Automated Eval Hooks:** `POST /api/eval/conversations` and `POST /api/eval/conversations/{id}/messages` gated by env flag.

### Out of Scope
- Warehouse management (WMS), courier beat/route optimization, or rider app UI changes.
- Direct payment gateway checkout, UPI PIN/OTP collection, or automated refund/discount issuance.
- Multi-reminder spam sequences or unsolicited outbound voice calls (voice fallback is optional escalation only after core SLA).

---

## 5. Key Trade-offs, Ambiguities Resolved & Risks

| Ambiguity / Risk from Kick-off | Resolution in Architecture |
| :--- | :--- |
| **Webhooks drop events vs 30 req/min API limit** | Hybrid ingestion: webhook for <30 min latency + low-priority background poller that yields to live eval/chat calls. |
| **TMS 500s & lost write responses** | Write-ahead outbox + deterministic `Idempotency-Key` + `GET /v1/shipments/{awb}` state reconciliation before any retry. |
| **LLM hallucinating slots or promising discounts** | Hybrid state machine: LLM extracts structured intent only; deterministic policy engine validates dates (no Sundays), pincodes, and brand permissions before confirmation & write-back. |
| **PII in 3rd-party LLM prompts & logs** | Reversible PII vault masks phone numbers, emails, customer names, and stored street lines before LLM calls/logs; zero raw PII persisted in prompt logs. |
| **Human takeover race condition** | Atomic ownership lock (`AI` vs `HUMAN`) checked both before inference and right before reply/TMS write-back. |
| **30.7% NDRs have `preferred_language: null`** | Pincode-region default greeting, locked immediately to the customer's script/language on their first reply. |
