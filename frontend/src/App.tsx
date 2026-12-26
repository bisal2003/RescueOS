import React, { useCallback, useEffect, useRef, useState } from 'react';
import {
  AlertTriangle,
  BarChart3,
  Bot,
  CheckCircle2,
  Clock,
  FlaskConical,
  IndianRupee,
  MapPin,
  MessageSquare,
  Package,
  PackageCheck,
  PhoneCall,
  Plus,
  RefreshCw,
  Send,
  Settings,
  ShieldCheck,
  UserCheck,
  Zap,
} from 'lucide-react';
import { AnalyticsView } from './components/AnalyticsView';
import { BrandsView } from './components/BrandsView';
import { EvalChaosView } from './components/EvalChaosView';
import { IconTile, KpiCard, SectionHeading, StatusBadge } from './components/ui';
import type { BrandConfig, OpsMetrics, ShipmentDetail, ShipmentSummary } from './types';

type Tab = 'workbench' | 'analytics' | 'eval' | 'brands';

const CITY_COORDS: Record<string, [number, number]> = {
  Pune: [18.5204, 73.8567],
  Mumbai: [19.076, 72.8777],
  Delhi: [28.6139, 77.209],
  Bengaluru: [12.9716, 77.5946],
  Chennai: [13.0827, 80.2707],
  Hyderabad: [17.385, 78.4867],
  Lucknow: [26.8467, 80.9462],
  Patna: [25.5941, 85.1376],
  Coimbatore: [11.0168, 76.9558],
  Jaipur: [26.9124, 75.7873],
};

const NAV_ITEMS: Array<{ id: Tab; label: string; icon: React.ComponentType<any> }> = [
  { id: 'workbench', label: 'Ops Workbench', icon: MessageSquare },
  { id: 'analytics', label: 'Analytics & Closed-Loop', icon: BarChart3 },
  { id: 'eval', label: 'RescueBench & Chaos', icon: FlaskConical },
  { id: 'brands', label: 'Brand Policies', icon: Settings },
];

export default function App() {
  const [tab, setTab] = useState<Tab>('workbench');
  const [shipments, setShipments] = useState<ShipmentSummary[]>([]);
  const [metrics, setMetrics] = useState<OpsMetrics | null>(null);
  const [selectedAwb, setSelectedAwb] = useState<string | null>(null);
  const [detail, setDetail] = useState<ShipmentDetail | null>(null);
  const [brands, setBrands] = useState<BrandConfig[]>([]);

  const [search, setSearch] = useState('');
  const [statusFilter, setStatusFilter] = useState('');
  const [reasonFilter, setReasonFilter] = useState('');
  const [discrepancyOnly, setDiscrepancyOnly] = useState(false);

  const [customerInput, setCustomerInput] = useState('');
  const [humanInput, setHumanInput] = useState('');
  const [showMasked, setShowMasked] = useState(false);
  const [busy, setBusy] = useState(false);

  // DIGIPIN & Map state
  const [showDigipinPanel, setShowDigipinPanel] = useState(false);
  const [digipinText, setDigipinText] = useState('');
  const [mapCoords, setMapCoords] = useState<[number, number]>([18.5204, 73.8567]);
  const mapContainerRef = useRef<HTMLDivElement | null>(null);
  const mapInstanceRef = useRef<any>(null);

  // Voice fallback state
  const [voiceReply, setVoiceReply] = useState('Parso evening delivery kar dena');
  const [sseConnected, setSseConnected] = useState(false);

  // Eval & Chaos state
  const [benchReport, setBenchReport] = useState<any>(null);
  const [pass3Report, setPass3Report] = useState<any>(null);
  const [chaosResult, setChaosResult] = useState<any>(null);
  const [chaosConfig, setChaosConfig] = useState({
    inject_5xx_rate: 0.0,
    drop_next_write_response: false,
    force_429_next: false,
  });
  const [toast, setToast] = useState<string | null>(null);

  const notify = (msg: string) => {
    setToast(msg);
    setTimeout(() => setToast(null), 3500);
  };

  const loadMetrics = useCallback(async () => {
    const r = await fetch('/api/ops/metrics');
    if (r.ok) setMetrics(await r.json());
  }, []);

  const loadShipments = useCallback(async () => {
    const params = new URLSearchParams();
    if (search) params.set('search', search);
    if (statusFilter) params.set('status', statusFilter);
    if (reasonFilter) params.set('reason_code', reasonFilter);
    if (discrepancyOnly) params.set('discrepancy_only', 'true');
    params.set('limit', '120');
    const r = await fetch(`/api/ops/shipments?${params.toString()}`);
    if (r.ok) {
      const list: ShipmentSummary[] = await r.json();
      setShipments(list);
      if (!selectedAwb && list.length > 0) setSelectedAwb(list[0].awb);
    }
  }, [search, statusFilter, reasonFilter, discrepancyOnly, selectedAwb]);

  const loadDetail = useCallback(async (awb: string) => {
    const r = await fetch(`/api/ops/shipments/${awb}`);
    if (r.ok) {
      const d: ShipmentDetail = await r.json();
      setDetail(d);
      const cityCoord = CITY_COORDS[d.shipment.address.city];
      if (cityCoord) setMapCoords(cityCoord);
    }
  }, []);

  const loadBrands = useCallback(async () => {
    const r = await fetch('/api/brands');
    if (r.ok) setBrands(await r.json());
  }, []);

  const loadLatestBench = useCallback(async () => {
    const r = await fetch('/api/eval/rescuebench/latest');
    if (r.ok) {
      const d = await r.json();
      if (d.has_run) setBenchReport(d);
    }
  }, []);

  const loadChaosStatus = useCallback(async () => {
    const r = await fetch('/api/chaos/status');
    if (r.ok) setChaosConfig(await r.json());
  }, []);

  useEffect(() => {
    loadMetrics();
    loadShipments();
    loadBrands();
    loadLatestBench();
    loadChaosStatus();
  }, [loadMetrics, loadShipments, loadBrands, loadLatestBench, loadChaosStatus]);

  useEffect(() => {
    if (selectedAwb) loadDetail(selectedAwb);
  }, [selectedAwb, loadDetail]);

  // Real-time Server-Sent Events (SSE) subscription for live Ops Console updates
  useEffect(() => {
    const es = new EventSource('/api/events/stream');
    es.addEventListener('connected', () => setSseConnected(true));
    es.addEventListener('update', (ev) => {
      setSseConnected(true);
      try {
        const data = JSON.parse((ev as MessageEvent).data);
        loadMetrics();
        loadShipments();
        if (data.awb && data.awb === selectedAwb) {
          loadDetail(data.awb);
        }
      } catch {
        // ignore malformed ping
      }
    });
    es.onerror = () => setSseConnected(false);
    return () => {
      es.close();
      setSseConnected(false);
    };
  }, [selectedAwb, loadMetrics, loadShipments, loadDetail]);

  useEffect(() => {
    if (!showDigipinPanel || !mapContainerRef.current) return;
    const L = (window as any).L;
    if (!L) return;
    if (mapInstanceRef.current) {
      mapInstanceRef.current.remove();
      mapInstanceRef.current = null;
    }
    const map = L.map(mapContainerRef.current).setView(mapCoords, 13);
    L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png', {
      attribution: '&copy; OpenStreetMap',
    }).addTo(map);
    const marker = L.marker(mapCoords).addTo(map);
    map.on('click', (e: any) => {
      const lat = Number(e.latlng.lat.toFixed(6));
      const lng = Number(e.latlng.lng.toFixed(6));
      marker.setLatLng([lat, lng]);
      setMapCoords([lat, lng]);
    });
    mapInstanceRef.current = map;
    return () => {
      map.remove();
      mapInstanceRef.current = null;
    };
  }, [showDigipinPanel]);

  const refreshAll = async (awbOverride?: string) => {
    await Promise.all([
      loadMetrics(),
      loadShipments(),
      awbOverride || selectedAwb ? loadDetail(awbOverride || selectedAwb!) : Promise.resolve(),
    ]);
  };

  const handleStartChat = async () => {
    if (!selectedAwb) return;
    setBusy(true);
    try {
      await fetch('/api/chat/start', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ awb: selectedAwb }),
      });
      await refreshAll(selectedAwb);
    } finally {
      setBusy(false);
    }
  };

  const handleSendCustomer = async (textOverride?: string) => {
    const msg = (textOverride ?? customerInput).trim();
    if (!msg || !detail?.conversation) return;
    setBusy(true);
    try {
      await fetch(`/api/chat/${detail.conversation.id}/messages`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ text: msg }),
      });
      if (!textOverride) setCustomerInput('');
      await refreshAll(detail.shipment.awb);
    } finally {
      setBusy(false);
    }
  };

  const handleAttachDigipin = async (useCoords: boolean) => {
    if (!detail?.conversation) return;
    setBusy(true);
    try {
      const body = useCoords ? { lat: mapCoords[0], lon: mapCoords[1] } : { digipin: digipinText.trim() };
      const r = await fetch(`/api/chat/${detail.conversation.id}/digipin`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
      });
      if (r.ok) {
        const d = await r.json();
        notify(`Attached DIGIPIN ${d.digipin} (Score ${d.completeness_score}/100)`);
        setShowDigipinPanel(false);
        setDigipinText('');
        await refreshAll(detail.shipment.awb);
      } else {
        const err = await r.json();
        notify(err.detail || 'Invalid DIGIPIN or coordinates');
      }
    } finally {
      setBusy(false);
    }
  };

  const handleBrowserGeo = () => {
    if (!navigator.geolocation) {
      notify('Geolocation unavailable in this browser');
      return;
    }
    navigator.geolocation.getCurrentPosition(
      (pos) => {
        const lat = Number(pos.coords.latitude.toFixed(6));
        const lon = Number(pos.coords.longitude.toFixed(6));
        setMapCoords([lat, lon]);
        notify('Location captured — click "Attach Map Pin DIGIPIN"');
      },
      () => notify('Location permission denied — click on map or enter DIGIPIN'),
    );
  };

  const handleVoiceFallback = async () => {
    if (!detail?.conversation) return;
    setBusy(true);
    try {
      const r = await fetch(`/api/ops/conversations/${detail.conversation.id}/voice-fallback`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ customer_answered: true, spoken_response: voiceReply }),
      });
      if (r.ok) {
        notify('Outbound voice fallback completed & processed');
        await refreshAll(detail.shipment.awb);
      } else {
        const err = await r.json();
        notify(err.detail || 'Voice fallback blocked');
      }
    } finally {
      setBusy(false);
    }
  };

  const handleDeliveryOutcome = async (outcome: 'VERIFIED_DELIVERED' | 'REPEAT_NDR') => {
    if (!detail?.shipment) return;
    await fetch(`/api/ops/shipments/${detail.shipment.awb}/delivery-outcome`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ outcome }),
    });
    notify(`Closed-loop outcome recorded: ${outcome}`);
    await refreshAll(detail.shipment.awb);
  };

  const handleTakeoverToggle = async () => {
    if (!detail?.conversation) return;
    const isHuman = detail.conversation.owner === 'HUMAN';
    const endpoint = isHuman ? 'release' : 'takeover';
    await fetch(`/api/ops/conversations/${detail.conversation.id}/${endpoint}`, { method: 'POST' });
    notify(isHuman ? 'Returned control to AI agent' : 'Human Takeover active — AI paused');
    await refreshAll(detail.shipment.awb);
  };

  const handleSendHuman = async () => {
    if (!detail?.conversation || !humanInput.trim()) return;
    await fetch(`/api/ops/conversations/${detail.conversation.id}/human-message`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ text: humanInput.trim(), operator_name: 'Fatima (NDR Desk)' }),
    });
    setHumanInput('');
    await refreshAll(detail.shipment.awb);
  };

  const handleCreateSandboxNdr = async () => {
    setBusy(true);
    try {
      const r = await fetch('/api/ops/sandbox-ndr', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          reason_code: 'ADDRESS_ISSUE',
          language: 'hinglish',
          customer_name: 'Riya Kapoor',
          brand: 'boAt',
          city: 'Pune',
          pincode: '411021',
        }),
      });
      if (r.ok) {
        const d = await r.json();
        setSelectedAwb(d.awb);
        notify(`Created live Sandbox NDR ${d.awb}`);
        await refreshAll(d.awb);
      }
    } finally {
      setBusy(false);
    }
  };

  const handleTickReminders = async () => {
    const r = await fetch('/api/ops/reminders/tick?force=true', { method: 'POST' });
    if (r.ok) {
      const d = await r.json();
      notify(`Reminders sent: ${d.reminded}, Escalated to desk: ${d.escalated}`);
      await refreshAll();
    }
  };

  const handleRunRescueBench = async () => {
    setBusy(true);
    try {
      const r = await fetch('/api/eval/rescuebench', { method: 'POST' });
      if (r.ok) {
        setBenchReport(await r.json());
        notify('RescueBench 300-conversation evaluation completed');
        await refreshAll();
      }
    } finally {
      setBusy(false);
    }
  };

  const handleRunPass3Ablation = async () => {
    setBusy(true);
    try {
      const r = await fetch('/api/eval/pass3-ablation', { method: 'POST' });
      if (r.ok) {
        setPass3Report(await r.json());
        notify('Pass^3 & Ablation benchmark completed');
      }
    } finally {
      setBusy(false);
    }
  };

  const handleRunLostResponseChaos = async () => {
    setBusy(true);
    try {
      const r = await fetch('/api/chaos/run-lost-response-demo', { method: 'POST' });
      if (r.ok) {
        const d = await r.json();
        setChaosResult(d);
        setSelectedAwb(d.awb);
        notify(`Chaos Demo: Reconciled lost 504 response for ${d.awb} with 0 duplicates!`);
        await refreshAll(d.awb);
      }
    } finally {
      setBusy(false);
    }
  };

  const handleApplyChaosConfig = async () => {
    const r = await fetch('/api/chaos/config', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(chaosConfig),
    });
    if (r.ok) {
      setChaosConfig(await r.json());
      notify('Updated Mock TMS Chaos controls');
    }
  };

  const handleUpdateBrand = async (b: BrandConfig) => {
    const r = await fetch(`/api/brands/${encodeURIComponent(b.brand_name)}`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        tone: b.tone,
        allowed_languages: b.allowed_languages,
        allow_reattempt: b.allow_reattempt,
        allow_address_update: b.allow_address_update,
        allow_prepaid_switch: b.allow_prepaid_switch,
        reminder_delay_minutes: b.reminder_delay_minutes,
        escalate_disputes_immediately: b.escalate_disputes_immediately,
        allow_voice_fallback: b.allow_voice_fallback,
      }),
    });
    if (r.ok) notify(`Saved policy for ${b.brand_name}`);
  };

  const kpis = metrics?.kpis;
  const activeTabLabel = NAV_ITEMS.find((n) => n.id === tab)?.label || 'Ops Workbench';

  return (
    <div className="min-h-screen bg-[#161513] text-[#E8E5DC] flex flex-col lg:flex-row">
      {toast && (
        <div
          className="fixed bottom-5 right-5 z-50 px-4 py-2.5 rounded-[8px] text-xs font-semibold flex items-center gap-2 border border-[#343330]"
          style={{ backgroundColor: '#DDC36B', color: '#171614' }}
        >
          <CheckCircle2 className="w-4 h-4" />
          {toast}
        </div>
      )}

      {/* Fixed Dark Sidebar (#11100F) */}
      <aside className="lg:w-60 lg:fixed lg:inset-y-0 lg:left-0 bg-[#11100F] border-b lg:border-b-0 lg:border-r border-[#343330] flex flex-col justify-between z-30">
        <div className="p-4 space-y-5">
          {/* Brand Block */}
          <div className="flex items-center justify-between lg:justify-start gap-3">
            <div className="flex items-center gap-3">
              <IconTile icon={Zap} tone="mustard" size="md" />
              <div>
                <div className="font-heading text-base tracking-tight text-[#E8E5DC] flex items-center gap-2">
                  RescueOS
                </div>
                <div className="text-[10px] font-mono-num uppercase tracking-[0.1em] text-[#98958E]">
                  Dellivery NDR Pilot
                </div>
              </div>
            </div>
            <span className="lg:hidden text-[10px] font-mono-num px-2 py-0.5 rounded-[6px] bg-[#201F1D] border border-[#343330] text-[#DDC36B]">
              PILOT
            </span>
          </div>

          {/* Navigation */}
          <nav className="flex lg:flex-col gap-1 overflow-x-auto pb-1 lg:pb-0">
            {NAV_ITEMS.map(({ id, label, icon: Icon }) => {
              const active = tab === id;
              return (
                <button
                  key={id}
                  onClick={() => setTab(id)}
                  className={`px-3 py-2 rounded-[8px] text-xs font-semibold flex items-center gap-2.5 shrink-0 transition-all duration-150 ${
                    active
                      ? 'bg-[#E7E4DA] text-[#171614]'
                      : 'text-[#B1ADA5] hover:bg-[#2A2926] hover:text-[#E8E5DC]'
                  }`}
                >
                  <Icon className="w-4 h-4 shrink-0" strokeWidth={active ? 2.2 : 1.8} />
                  <span>{label}</span>
                </button>
              );
            })}
          </nav>
        </div>

        {/* Sidebar Operational Actions */}
        <div className="hidden lg:block p-4 border-t border-[#343330] space-y-2">
          <div className="text-[10px] font-mono-num uppercase tracking-[0.08em] text-[#98958E] mb-2">
            Quick Operations
          </div>
          <button
            onClick={handleCreateSandboxNdr}
            disabled={busy}
            className="btn-primary w-full py-2 px-3 text-xs flex items-center justify-center gap-1.5"
          >
            <Plus className="w-3.5 h-3.5" />
            New Sandbox NDR
          </button>
          <button
            onClick={handleTickReminders}
            className="btn-secondary w-full py-2 px-3 text-xs flex items-center justify-center gap-1.5"
          >
            <Clock className="w-3.5 h-3.5 text-[#DFC46B]" />
            Trigger 1-Reminder
          </button>
          <div className="pt-2 text-[10px] text-[#98958E] leading-relaxed">
            Multilingual WhatsApp · DIGIPIN · Voice Fallback · Idempotent TMS
          </div>
        </div>
      </aside>

      {/* Main Workspace Container */}
      <div className="flex-1 lg:pl-60 flex flex-col min-w-0">
        {/* Compact Top Bar */}
        <header className="px-6 py-4 border-b border-[#343330] bg-[#161513] flex flex-wrap items-center justify-between gap-3">
          <div>
            <div className="flex items-center gap-2.5">
              <h1 className="font-heading text-xl text-[#E8E5DC]">{activeTabLabel}</h1>
              <span
                className="text-[10px] font-mono-num font-bold uppercase px-2 py-0.5 rounded-[6px]"
                style={{
                  backgroundColor: sseConnected ? '#8BC4A5' : '#DDC36B',
                  color: '#171614',
                }}
              >
                {sseConnected ? 'Real-Time Live' : 'Connecting...'}
              </span>
            </div>
            <p className="text-xs text-[#98958E] mt-0.5">
              Multi-Agent Orchestrator · 30 req/min rate-guarded · Live SSE Stream
            </p>
          </div>

          <div className="flex items-center gap-2 lg:hidden">
            <button onClick={handleCreateSandboxNdr} disabled={busy} className="btn-primary px-3 py-1.5 text-xs flex items-center gap-1">
              <Plus className="w-3.5 h-3.5" /> New NDR
            </button>
            <button onClick={handleTickReminders} className="btn-secondary px-3 py-1.5 text-xs flex items-center gap-1">
              <Clock className="w-3.5 h-3.5 text-[#DFC46B]" /> 1-Reminder
            </button>
          </div>
        </header>

        {/* Main Content */}
        <main className="flex-1 p-6 space-y-5 max-w-[1600px] w-full mx-auto">
          {/* Compact KPI Strip */}
          {kpis && (
            <div className="grid grid-cols-2 md:grid-cols-3 xl:grid-cols-6 gap-3">
              <KpiCard
                label="Loaded NDRs"
                value={kpis.total_ndrs}
                sub={`${kpis.contacted} contacted`}
                icon={Package}
                tone="blue"
              />
              <KpiCard
                label="Rescued Actions"
                value={kpis.rescued}
                sub={`${kpis.rescue_rate_pct}% rescue rate`}
                icon={PackageCheck}
                tone="mint"
                highlight
              />
              <KpiCard
                label="Closed-Loop Verified"
                value={kpis.verified_delivered}
                sub={`${kpis.repeat_ndrs} repeat · ${kpis.outcome_pending} pending`}
                icon={CheckCircle2}
                tone="cyan"
              />
              <KpiCard
                label="Net Savings (@₹175)"
                value={`₹${kpis.net_savings_inr}`}
                sub={`Gross ₹${kpis.gross_savings_inr}`}
                icon={IndianRupee}
                tone="sage"
                highlight
              />
              <KpiCard
                label="Cost / Rescue"
                value={`₹${kpis.cost_per_rescue_inr}`}
                sub={kpis.finance_gate_passed ? 'PASS (< ₹10 gate)' : 'OVER ₹10 gate'}
                icon={Zap}
                tone={kpis.finance_gate_passed ? 'mustard' : 'coral'}
                highlight
              />
              <KpiCard
                label="Safety & Sync"
                value={`${kpis.reconciled_lost_responses} reconciled`}
                sub={`${kpis.discrepancies_detected} discrepancies`}
                icon={ShieldCheck}
                tone="lavender"
              />
            </div>
          )}

          {/* TAB 1: OPS WORKBENCH */}
          {tab === 'workbench' && (
            <div className="grid grid-cols-1 xl:grid-cols-12 gap-4 items-start">
              {/* Left Queue */}
              <div className="xl:col-span-4 surface-card flex flex-col overflow-hidden h-[72vh]">
                <div className="p-3.5 border-b border-[#343330] space-y-2.5">
                  <div className="flex items-center justify-between">
                    <span className="font-heading text-xs uppercase tracking-[0.08em] text-[#E8E5DC]">
                      Priority NDR Queue
                    </span>
                    <button
                      onClick={() => refreshAll()}
                      className="p-1.5 rounded-[6px] text-[#98958E] hover:text-[#E8E5DC] hover:bg-[#2A2926]"
                      title="Refresh queue"
                    >
                      <RefreshCw className="w-3.5 h-3.5" />
                    </button>
                  </div>

                  <input
                    value={search}
                    onChange={(e) => setSearch(e.target.value)}
                    placeholder="Search AWB, brand, city..."
                    className="control-input w-full px-3 py-1.5 text-xs"
                  />

                  <div className="grid grid-cols-2 gap-2">
                    <select
                      value={statusFilter}
                      onChange={(e) => setStatusFilter(e.target.value)}
                      className="control-input px-2.5 py-1.5 text-xs"
                    >
                      <option value="">All Statuses</option>
                      <option value="OPEN">OPEN</option>
                      <option value="RESCUED">RESCUED</option>
                      <option value="RTO_CONFIRMED">RTO_CONFIRMED</option>
                      <option value="ESCALATED">ESCALATED</option>
                      <option value="OPTED_OUT">OPTED_OUT</option>
                    </select>
                    <select
                      value={reasonFilter}
                      onChange={(e) => setReasonFilter(e.target.value)}
                      className="control-input px-2.5 py-1.5 text-xs"
                    >
                      <option value="">All Reasons</option>
                      <option value="CUSTOMER_NOT_REACHABLE">NOT_REACHABLE</option>
                      <option value="ADDRESS_ISSUE">ADDRESS_ISSUE</option>
                      <option value="FUTURE_DELIVERY_REQUESTED">FUTURE_DELIVERY</option>
                      <option value="COD_NOT_READY">COD_NOT_READY</option>
                      <option value="CUSTOMER_REFUSED">CUSTOMER_REFUSED</option>
                    </select>
                  </div>

                  <label className="flex items-center gap-2 text-xs text-[#B1ADA5] cursor-pointer">
                    <input
                      type="checkbox"
                      checked={discrepancyOnly}
                      onChange={(e) => setDiscrepancyOnly(e.target.checked)}
                    />
                    Show courier-discrepancy cases only
                  </label>
                </div>

                <div className="flex-1 overflow-y-auto divide-y divide-[#343330]/70">
                  {shipments.map((s) => {
                    const isSelected = selectedAwb === s.awb;
                    return (
                      <button
                        key={s.awb}
                        onClick={() => setSelectedAwb(s.awb)}
                        className={`w-full text-left p-3.5 transition-colors duration-150 ${
                          isSelected
                            ? 'bg-[#2A2926] border-l-2 border-[#DDC36B]'
                            : 'hover:bg-[#252421]'
                        }`}
                      >
                        <div className="flex items-center justify-between gap-2">
                          <span className="font-mono-num text-xs font-semibold text-[#E8E5DC]">{s.awb}</span>
                          <StatusBadge status={s.rescue_status} />
                        </div>
                        <div className="mt-1.5 flex items-center justify-between text-xs text-[#B1ADA5]">
                          <span>
                            {s.brand} · <span className="font-mono-num text-[#E8E5DC]">₹{s.cod_amount}</span>
                          </span>
                          <span className="font-mono-num text-[11px] font-semibold text-[#DDC36B]">
                            P{Math.round(s.priority_score)}
                          </span>
                        </div>
                        <div className="mt-1 flex items-center justify-between text-[11px] text-[#98958E]">
                          <span className="truncate">{s.courier_remark || s.reason_code}</span>
                          <span className="font-mono-num uppercase ml-2">{s.language}</span>
                        </div>
                        {(s.digipin || s.discrepancy_detected) && (
                          <div className="mt-1.5 flex flex-wrap gap-1.5">
                            {s.digipin && (
                              <span
                                className="inline-flex items-center gap-1 text-[10px] font-mono-num px-1.5 py-0.5 rounded-[5px]"
                                style={{ backgroundColor: 'rgba(133, 186, 189, 0.14)', color: '#85BABD' }}
                              >
                                <MapPin className="w-2.5 h-2.5" /> {s.digipin}
                              </span>
                            )}
                            {s.discrepancy_detected && (
                              <span
                                className="inline-flex items-center gap-1 text-[10px] px-1.5 py-0.5 rounded-[5px]"
                                style={{ backgroundColor: 'rgba(212, 167, 125, 0.16)', color: '#D4A77D' }}
                              >
                                <AlertTriangle className="w-3 h-3" /> Discrepancy
                              </span>
                            )}
                          </div>
                        )}
                      </button>
                    );
                  })}
                </div>
              </div>

              {/* Center: Customer Chat Console */}
              <div className="xl:col-span-5 surface-card flex flex-col overflow-hidden h-[72vh]">
                {detail ? (
                  <>
                    <div className="p-3.5 border-b border-[#343330] flex flex-wrap items-center justify-between gap-2 bg-[#201F1D]">
                      <div>
                        <div className="flex items-center gap-2">
                          <span className="font-mono-num text-sm font-bold text-[#E8E5DC]">{detail.shipment.awb}</span>
                          <span className="text-[11px] px-2 py-0.5 rounded-[6px] bg-[#252421] border border-[#343330] text-[#E8E5DC]">
                            {detail.shipment.brand}
                          </span>
                          <span className="text-xs font-mono-num text-[#98958E]">
                            {detail.shipment.customer_phone_masked}
                          </span>
                        </div>
                        <p className="text-[11px] text-[#B1ADA5] mt-1">
                          {detail.shipment.reason_code} · {detail.shipment.address.city} (
                          <span className="font-mono-num">{detail.shipment.address.pincode}</span>) · Addr Score:{' '}
                          <span className="font-mono-num text-[#DDC36B]">
                            {detail.shipment.address.completeness_score ?? 0}/100
                          </span>
                        </p>
                      </div>

                      <div className="flex items-center gap-1.5">
                        <button
                          onClick={() => setShowMasked(!showMasked)}
                          className="btn-secondary px-2.5 py-1 text-[11px]"
                        >
                          {showMasked ? 'Masked PII' : 'Raw Chat'}
                        </button>
                        {!detail.conversation ? (
                          <button onClick={handleStartChat} disabled={busy} className="btn-primary px-3 py-1.5 text-xs">
                            Start WhatsApp Rescue
                          </button>
                        ) : (
                          <>
                            <button
                              onClick={() => setShowDigipinPanel(!showDigipinPanel)}
                              className="btn-secondary px-2.5 py-1.5 text-xs flex items-center gap-1 text-[#85BABD]"
                            >
                              <MapPin className="w-3.5 h-3.5" /> DIGIPIN
                            </button>
                            <button
                              onClick={handleTakeoverToggle}
                              className={`px-2.5 py-1.5 rounded-[8px] text-xs font-semibold flex items-center gap-1 border transition-colors ${
                                detail.conversation.owner === 'HUMAN'
                                  ? 'bg-[#DDC36B] text-[#171614] border-[#DDC36B]'
                                  : 'bg-[#252421] text-[#E8E5DC] border-[#343330] hover:bg-[#2A2926]'
                              }`}
                            >
                              {detail.conversation.owner === 'HUMAN' ? (
                                <>
                                  <Bot className="w-3.5 h-3.5" /> AI
                                </>
                              ) : (
                                <>
                                  <UserCheck className="w-3.5 h-3.5" /> Takeover
                                </>
                              )}
                            </button>
                          </>
                        )}
                      </div>
                    </div>

                    {/* Expandable DIGIPIN + Map Pin Picker */}
                    {showDigipinPanel && detail.conversation && (
                      <div className="p-3.5 bg-[#161513] border-b border-[#343330] space-y-2.5 text-xs">
                        <div className="flex items-center justify-between">
                          <span className="font-semibold text-[#85BABD] flex items-center gap-1.5">
                            <MapPin className="w-3.5 h-3.5" /> DIGIPIN / Map Location (Coords Never Sent to LLM)
                          </span>
                          <button onClick={handleBrowserGeo} className="btn-secondary px-2.5 py-1 text-[11px]">
                            Use Browser GPS
                          </button>
                        </div>
                        <div
                          ref={mapContainerRef}
                          className="h-36 w-full rounded-[8px] border border-[#343330] bg-[#201F1D]"
                        />
                        <div className="flex flex-wrap gap-2">
                          <button
                            onClick={() => handleAttachDigipin(true)}
                            disabled={busy}
                            className="btn-secondary px-3 py-1.5 text-xs font-mono-num text-[#85BABD]"
                          >
                            Attach Map Pin DIGIPIN ({mapCoords[0]}, {mapCoords[1]})
                          </button>
                          <input
                            value={digipinText}
                            onChange={(e) => setDigipinText(e.target.value)}
                            placeholder="Or enter DIGIPIN (e.g. 39J-438-TJC7)"
                            className="control-input flex-1 min-w-[160px] px-2.5 py-1.5 text-xs font-mono-num"
                          />
                          <button
                            onClick={() => handleAttachDigipin(false)}
                            disabled={busy || !digipinText.trim()}
                            className="btn-primary px-3 py-1.5 text-xs"
                          >
                            Verify
                          </button>
                        </div>
                      </div>
                    )}

                    {/* Chat Thread */}
                    <div className="flex-1 overflow-y-auto p-4 space-y-3 bg-[#161513]">
                      {!detail.conversation && (
                        <div className="text-center text-[#98958E] text-xs py-14">
                          Click{' '}
                          <span
                            className="px-1.5 py-0.5 rounded-[4px] font-semibold"
                            style={{ backgroundColor: '#DDC36B', color: '#171614' }}
                          >
                            Start WhatsApp Rescue
                          </span>{' '}
                          to trigger localized AI outreach.
                        </div>
                      )}
                      {detail.messages.map((m) => {
                        const isCustomer = m.sender === 'CUSTOMER';
                        const isHuman = m.sender === 'HUMAN';
                        const isSys = m.sender === 'SYSTEM';
                        return (
                          <div key={m.id} className={`flex ${isCustomer ? 'justify-start' : 'justify-end'}`}>
                            <div
                              className="max-w-[84%] rounded-[12px] px-3.5 py-2.5 text-xs leading-relaxed border"
                              style={{
                                backgroundColor: isCustomer
                                  ? '#252421'
                                  : isHuman
                                  ? '#2D2719'
                                  : isSys
                                  ? '#232129'
                                  : '#1E2722',
                                borderColor: isCustomer
                                  ? '#343330'
                                  : isHuman
                                  ? 'rgba(223, 196, 107, 0.4)'
                                  : isSys
                                  ? 'rgba(173, 162, 207, 0.35)'
                                  : 'rgba(139, 196, 165, 0.35)',
                                color: '#E8E5DC',
                              }}
                            >
                              <div className="flex items-center justify-between gap-3 mb-1 text-[10px]">
                                <span
                                  className="font-mono-num font-bold uppercase"
                                  style={{
                                    color: isCustomer
                                      ? '#B1ADA5'
                                      : isHuman
                                      ? '#DFC46B'
                                      : isSys
                                      ? '#ADA2CF'
                                      : '#8BC4A5',
                                  }}
                                >
                                  {m.sender}
                                </span>
                                {m.detected_intent && (
                                  <span className="px-1.5 py-0.5 rounded-[4px] font-mono-num bg-[#11100F] text-[#98958E] border border-[#343330]">
                                    {m.detected_intent}
                                  </span>
                                )}
                              </div>
                              <p>{showMasked ? m.masked_text || m.text : m.text}</p>
                            </div>
                          </div>
                        );
                      })}
                    </div>

                    {/* Quick Customer Test Presets + Composer */}
                    {detail.conversation && (
                      <div className="p-3.5 border-t border-[#343330] bg-[#201F1D] space-y-2.5">
                        <div className="flex flex-wrap gap-1.5">
                          {[
                            { label: 'College 9-5 Schedule', txt: 'Main roz subah 9 baje college chala jata hu aur shaam 5 baje wapas aata hu' },
                            { label: 'Double Change', txt: 'Kal nahi, parso evening delivery kar dena' },
                            { label: 'Bad Pin (41102)', txt: 'Address galat hai. Flat 302, Shanti Apartments, SBI ATM ke paas, pincode 41102' },
                            { label: 'Fix Pin (411021)', txt: 'Sorry, 411021 hai' },
                            { label: 'Tamil Prepaid', txt: 'பணம் இல்லை. ஆன்லைனில் செலுத்தலாமா?' },
                            { label: 'Confirm (Haan)', txt: 'Haan sahi hai' },
                            { label: 'Confirm (Yes)', txt: 'Yes, correct' },
                            { label: 'Discrepancy', txt: 'Maine mana nahi kiya tha. Delivery boy ne mujhe call hi nahi kiya' },
                            { label: 'STOP', txt: 'STOP' },
                          ].map((p) => (
                            <button
                              key={p.label}
                              onClick={() => handleSendCustomer(p.txt)}
                              disabled={busy}
                              className="btn-secondary text-[10px] px-2 py-1"
                            >
                              {p.label}
                            </button>
                          ))}
                        </div>

                        <div className="flex gap-2">
                          <input
                            value={customerInput}
                            onChange={(e) => setCustomerInput(e.target.value)}
                            onKeyDown={(e) => e.key === 'Enter' && handleSendCustomer()}
                            placeholder="Simulate customer reply (EN / HI / Hinglish / TA)..."
                            className="control-input flex-1 px-3 py-2 text-xs"
                          />
                          <button
                            onClick={() => handleSendCustomer()}
                            disabled={busy}
                            className="btn-primary px-3.5 py-2 text-xs flex items-center gap-1.5"
                          >
                            <Send className="w-3.5 h-3.5" /> Customer
                          </button>
                        </div>

                        {detail.conversation.owner === 'HUMAN' && (
                          <div className="flex gap-2 pt-2 border-t border-[#343330]">
                            <input
                              value={humanInput}
                              onChange={(e) => setHumanInput(e.target.value)}
                              onKeyDown={(e) => e.key === 'Enter' && handleSendHuman()}
                              placeholder="Ops Human reply (AI is paused)..."
                              className="control-input flex-1 px-3 py-2 text-xs border-[#DFC46B]/50"
                            />
                            <button onClick={handleSendHuman} className="btn-primary px-3.5 py-2 text-xs">
                              Send as Ops
                            </button>
                          </div>
                        )}
                      </div>
                    )}
                  </>
                ) : (
                  <div className="p-8 text-center text-[#98958E] text-sm">Select an NDR shipment from the queue.</div>
                )}
              </div>

              {/* Right: Inspector, Voice Fallback, Closed-Loop & Timeline */}
              <div className="xl:col-span-3 surface-card flex flex-col overflow-hidden h-[72vh]">
                {detail ? (
                  <div className="overflow-y-auto p-3.5 space-y-5">
                    <div>
                      <SectionHeading
                        title="Why Did AI Do This?"
                        action={<IconTile icon={ShieldCheck} tone="mint" size="sm" />}
                      />
                      <div className="surface-elevated p-3 text-xs space-y-2">
                        <div className="flex justify-between">
                          <span className="text-[#98958E]">State</span>
                          <span className="font-mono-num font-semibold text-[#8BC4A5]">
                            {detail.conversation?.state || 'NOT_STARTED'}
                          </span>
                        </div>
                        <div className="flex justify-between">
                          <span className="text-[#98958E]">Proposal Ver.</span>
                          <span className="font-mono-num text-[#E8E5DC]">v{detail.conversation?.proposal_version ?? 0}</span>
                        </div>
                        <div className="flex justify-between">
                          <span className="text-[#98958E]">DIGIPIN</span>
                          <span className="font-mono-num text-[#85BABD]">{detail.shipment.address.digipin || 'Not set'}</span>
                        </div>
                        <div className="flex justify-between">
                          <span className="text-[#98958E]">Est. Cost</span>
                          <span className="font-mono-num text-[#DFC46B]">
                            ₹{detail.conversation?.estimated_cost_inr ?? 0}
                          </span>
                        </div>

                        {detail.conversation?.availability && Object.keys(detail.conversation.availability).length > 0 && (
                          <div
                            className="p-2.5 rounded-[8px] border text-[11px] space-y-0.5"
                            style={{ backgroundColor: 'rgba(137, 155, 216, 0.1)', borderColor: 'rgba(137, 155, 216, 0.3)' }}
                          >
                            <div className="font-semibold text-[#899BD8]">Availability Intelligence</div>
                            <div className="text-[#E8E5DC]">Pattern: {detail.conversation.availability.pattern}</div>
                            <div className="text-[#B1ADA5]">
                              Unavailable: {detail.conversation.availability.unavailable_from} · Free after:{' '}
                              {detail.conversation.availability.available_after}
                            </div>
                            <div className="text-[#E8E5DC]">
                              Recommended: <strong>{detail.conversation.availability.preferred_window}</strong>
                            </div>
                          </div>
                        )}

                        {detail.shipment.discrepancy_detected && (
                          <div
                            className="p-2.5 rounded-[8px] border text-[11px]"
                            style={{ backgroundColor: 'rgba(212, 167, 125, 0.12)', borderColor: 'rgba(212, 167, 125, 0.35)', color: '#D4A77D' }}
                          >
                            <strong>Discrepancy:</strong> {detail.shipment.discrepancy_note}
                          </div>
                        )}

                        {detail.conversation && Object.keys(detail.conversation.current_proposal || {}).length > 0 && (
                          <pre className="text-[10px] font-mono-num bg-[#11100F] border border-[#343330] p-2.5 rounded-[8px] overflow-x-auto text-[#B1ADA5]">
                            {JSON.stringify(detail.conversation.current_proposal, null, 2)}
                          </pre>
                        )}
                      </div>
                    </div>

                    {/* Outbound Voice Fallback */}
                    {detail.conversation && (
                      <div className="surface-elevated p-3 space-y-2 text-xs">
                        <div className="font-semibold text-[#ADA2CF] flex items-center gap-1.5">
                          <PhoneCall className="w-3.5 h-3.5" /> Outbound Voice Fallback (Bonus)
                        </div>
                        <input
                          value={voiceReply}
                          onChange={(e) => setVoiceReply(e.target.value)}
                          className="control-input w-full px-2.5 py-1.5 text-[11px]"
                          placeholder="Simulated spoken response..."
                        />
                        <button onClick={handleVoiceFallback} disabled={busy} className="btn-secondary w-full py-1.5 text-[11px]">
                          Trigger Voice Call ({detail.conversation.voice_fallback_status || 'READY'})
                        </button>
                      </div>
                    )}

                    {/* Closed-Loop Outcome */}
                    <div className="surface-elevated p-3 space-y-2 text-xs">
                      <div className="flex justify-between items-center">
                        <span className="font-semibold text-[#E8E5DC]">Closed-Loop Outcome</span>
                        <span className="font-mono-num text-[11px] text-[#85BABD]">{detail.shipment.delivery_outcome}</span>
                      </div>
                      <div className="grid grid-cols-2 gap-1.5">
                        <button
                          onClick={() => handleDeliveryOutcome('VERIFIED_DELIVERED')}
                          className="py-1.5 rounded-[6px] text-[11px] font-semibold border transition-colors"
                          style={{
                            backgroundColor: 'rgba(139, 196, 165, 0.14)',
                            borderColor: 'rgba(139, 196, 165, 0.35)',
                            color: '#8BC4A5',
                          }}
                        >
                          Mark Delivered
                        </button>
                        <button
                          onClick={() => handleDeliveryOutcome('REPEAT_NDR')}
                          className="py-1.5 rounded-[6px] text-[11px] font-semibold border transition-colors"
                          style={{
                            backgroundColor: 'rgba(211, 151, 139, 0.14)',
                            borderColor: 'rgba(211, 151, 139, 0.35)',
                            color: '#D3978B',
                          }}
                        >
                          Mark Repeat NDR
                        </button>
                      </div>
                    </div>

                    {/* Multi-Agent Execution Trace */}
                    <div>
                      <SectionHeading title="Multi-Agent Trace" />
                      {!detail.agent_traces || detail.agent_traces.length === 0 ? (
                        <p className="text-xs text-[#98958E]">No agent hops recorded yet.</p>
                      ) : (
                        <div className="space-y-2">
                          {detail.agent_traces.map((tr) => (
                            <div key={tr.id} className="surface-elevated p-2.5 text-[11px] space-y-1">
                              <div className="flex items-center justify-between gap-2">
                                <span className="font-semibold text-[#899BD8] truncate">{tr.agent_name}</span>
                                <span
                                  className="px-1.5 py-0.5 rounded-[4px] font-mono-num text-[10px] font-semibold"
                                  style={{
                                    backgroundColor:
                                      tr.policy_decision === 'PERMITTED'
                                        ? 'rgba(139, 196, 165, 0.14)'
                                        : tr.policy_decision === 'BLOCKED'
                                        ? 'rgba(211, 151, 139, 0.14)'
                                        : 'rgba(223, 196, 107, 0.14)',
                                    color:
                                      tr.policy_decision === 'PERMITTED'
                                        ? '#8BC4A5'
                                        : tr.policy_decision === 'BLOCKED'
                                        ? '#D3978B'
                                        : '#DFC46B',
                                  }}
                                >
                                  {tr.policy_decision}
                                </span>
                              </div>
                              <div className="text-[#98958E] font-mono-num flex justify-between">
                                <span>Tool: {tr.tool_selected}</span>
                                <span>{tr.latency_ms}ms</span>
                              </div>
                              <p className="text-[#B1ADA5]">{tr.reasoning_summary}</p>
                            </div>
                          ))}
                        </div>
                      )}
                    </div>

                    {/* Idempotent Outbox */}
                    <div>
                      <SectionHeading title="Idempotent TMS Outbox" />
                      {detail.outbox_actions.length === 0 ? (
                        <p className="text-xs text-[#98958E]">No TMS write-backs executed yet.</p>
                      ) : (
                        <div className="space-y-2">
                          {detail.outbox_actions.map((o) => (
                            <div key={o.idempotency_key} className="surface-elevated p-2.5 text-[11px] space-y-1">
                              <div className="flex items-center justify-between">
                                <span className="font-mono-num font-bold uppercase text-[#8BC4A5]">{o.action_type}</span>
                                <StatusBadge status={o.status} />
                              </div>
                              <div className="text-[#98958E] font-mono-num truncate">Key: {o.idempotency_key}</div>
                              <div className="text-[#B1ADA5] font-mono-num">
                                Retries: {o.retry_count} · Reconciled:{' '}
                                {o.reconciled_from_timeout ? 'YES (Lost Response Saved)' : 'No'}
                              </div>
                            </div>
                          ))}
                        </div>
                      )}
                    </div>

                    {/* Per-Shipment Timeline */}
                    <div>
                      <SectionHeading title="Shipment Timeline (M4)" />
                      <div className="space-y-2.5 border-l border-[#343330] pl-3 ml-1">
                        {detail.timeline.map((t) => (
                          <div key={t.id} className="text-xs">
                            <div className="flex items-center justify-between text-[10px] text-[#98958E] font-mono-num">
                              <span className="font-semibold text-[#899BD8]">{t.actor}</span>
                              <span>{new Date(t.created_at).toLocaleTimeString()}</span>
                            </div>
                            <p className="text-[#E8E5DC] text-[11px] mt-0.5">{t.summary}</p>
                          </div>
                        ))}
                      </div>
                    </div>
                  </div>
                ) : null}
              </div>
            </div>
          )}

          {/* TAB 2: ANALYTICS & CLOSED-LOOP */}
          {tab === 'analytics' && metrics && <AnalyticsView metrics={metrics} />}

          {/* TAB 3: RESCUEBENCH, PASS^3 & CHAOS */}
          {tab === 'eval' && (
            <EvalChaosView
              busy={busy}
              benchReport={benchReport}
              pass3Report={pass3Report}
              chaosResult={chaosResult}
              chaosConfig={chaosConfig}
              setChaosConfig={setChaosConfig}
              onRunRescueBench={handleRunRescueBench}
              onRunPass3Ablation={handleRunPass3Ablation}
              onRunLostResponseChaos={handleRunLostResponseChaos}
              onApplyChaosConfig={handleApplyChaosConfig}
            />
          )}

          {/* TAB 4: BRAND POLICIES */}
          {tab === 'brands' && <BrandsView brands={brands} setBrands={setBrands} onSave={handleUpdateBrand} />}
        </main>
      </div>
    </div>
  );
}
