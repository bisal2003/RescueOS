export interface ShipmentSummary {
  awb: string;
  ndr_id: string;
  brand: string;
  reason_code: string;
  courier_remark: string;
  attempt_no: number;
  cod_amount: number;
  city: string;
  pincode: string;
  language: string;
  rescue_status: string;
  tms_status: string;
  delivery_outcome: string;
  digipin: string | null;
  address_completeness_score: number;
  priority_score: number;
  discrepancy_detected: boolean;
  conversation_id: string | null;
  owner: string;
  ai_paused: boolean;
  customer_phone_masked: string;
}

export interface ShipmentDetail {
  shipment: {
    awb: string;
    ndr_id: string;
    brand: string;
    reason_code: string;
    courier_remark: string;
    attempt_no: number;
    payment_mode: string;
    cod_amount: number;
    customer_phone_masked: string;
    address: {
      line1: string;
      landmark: string;
      city: string;
      pincode: string;
      digipin?: string | null;
      completeness_score?: number;
    };
    items: Array<{ sku: string; name: string; qty: number }>;
    rescue_status: string;
    tms_status: string;
    delivery_outcome: string;
    priority_score: number;
    discrepancy_detected: boolean;
    discrepancy_note: string;
  };
  conversation: {
    id: string;
    language: string;
    state: string;
    owner: string;
    ai_paused: boolean;
    proposal_version: number;
    current_proposal: Record<string, unknown>;
    availability?: {
      unavailable_from?: string;
      available_after?: string;
      pattern?: string;
      preferred_window?: string;
      confidence?: string;
    };
    voice_fallback_status?: string;
    reminder_count: number;
    estimated_cost_inr: number;
  } | null;
  messages: Array<{
    id: number;
    sender: string;
    text: string;
    masked_text: string;
    detected_intent: string | null;
    language: string;
    created_at: string;
  }>;
  outbox_actions: Array<{
    idempotency_key: string;
    action_type: string;
    status: string;
    retry_count: number;
    last_http_status: number | null;
    reconciled_from_timeout: boolean;
    payload: Record<string, unknown>;
    actor: string;
  }>;
  timeline: Array<{
    id: number;
    actor: string;
    event_type: string;
    summary: string;
    details: Record<string, unknown>;
    created_at: string;
  }>;
  agent_traces?: Array<{
    id: number;
    agent_name: string;
    tool_selected: string;
    policy_decision: string;
    reasoning_summary: string;
    tms_verified: boolean;
    latency_ms: number;
    created_at: string;
  }>;
}

export interface OpsMetrics {
  kpis: {
    total_ndrs: number;
    contacted: number;
    resolved: number;
    rescued: number;
    rescue_rate_pct: number;
    rto_confirmed: number;
    escalated: number;
    opted_out: number;
    verified_delivered: number;
    repeat_ndrs: number;
    outcome_pending: number;
    discrepancies_detected: number;
    reconciled_lost_responses: number;
    avg_resolution_seconds: number;
    gross_savings_inr: number;
    automation_cost_inr: number;
    net_savings_inr: number;
    cost_per_rescue_inr: number;
    finance_gate_passed: boolean;
  };
  reason_breakdown: Record<string, number>;
  language_breakdown: Record<string, number>;
  brand_breakdown: Record<string, { total: number; rescued: number; rto: number }>;
}

export interface BrandConfig {
  brand_name: string;
  tone: string;
  allowed_languages: string[];
  allow_reattempt: boolean;
  allow_address_update: boolean;
  allow_prepaid_switch: boolean;
  reminder_delay_minutes: number;
  escalate_disputes_immediately: boolean;
  allow_voice_fallback: boolean;
}
