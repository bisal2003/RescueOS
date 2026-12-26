import React from 'react';
import { CheckCircle2, FlaskConical, Layers, ShieldAlert } from 'lucide-react';
import { IconTile, SectionHeading } from './ui';

interface EvalChaosViewProps {
  busy: boolean;
  benchReport: any;
  pass3Report: any;
  chaosResult: any;
  chaosConfig: {
    inject_5xx_rate: number;
    drop_next_write_response: boolean;
    force_429_next: boolean;
  };
  setChaosConfig: React.Dispatch<
    React.SetStateAction<{
      inject_5xx_rate: number;
      drop_next_write_response: boolean;
      force_429_next: boolean;
    }>
  >;
  onRunRescueBench: () => void;
  onRunPass3Ablation: () => void;
  onRunLostResponseChaos: () => void;
  onApplyChaosConfig: () => void;
}

export function EvalChaosView({
  busy,
  benchReport,
  pass3Report,
  chaosResult,
  chaosConfig,
  setChaosConfig,
  onRunRescueBench,
  onRunPass3Ablation,
  onRunLostResponseChaos,
  onApplyChaosConfig,
}: EvalChaosViewProps) {
  return (
    <div className="space-y-5">
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
        {/* RescueBench 300-Conv Card */}
        <div className="surface-card p-5 space-y-4">
          <SectionHeading
            title="RescueBench — 300 Gold Conversations"
            action={<IconTile icon={FlaskConical} tone="mint" size="sm" />}
          />
          <div className="flex flex-wrap items-center justify-between gap-3">
            <p className="text-xs text-[#B1ADA5] max-w-md">
              EN, Hinglish, Hindi & Tamil + STOP, abuse, discount traps & bad pincodes
            </p>
            <button onClick={onRunRescueBench} disabled={busy} className="btn-primary px-3.5 py-2 text-xs">
              {busy ? 'Running...' : 'Run 300-Conv Eval'}
            </button>
          </div>

          {benchReport?.metrics && (
            <div className="space-y-4 pt-1">
              <div className="grid grid-cols-3 gap-3">
                <div className="surface-elevated p-3 text-center">
                  <div className="text-xl font-heading font-mono-num text-[#8BC4A5]">
                    {benchReport.metrics.overall_accuracy_pct}%
                  </div>
                  <div className="text-[11px] text-[#98958E] font-mono-num mt-0.5">
                    {benchReport.metrics.passed_cases}/{benchReport.metrics.total_cases} Passed
                  </div>
                </div>
                <div className="surface-elevated p-3 text-center">
                  <div className="text-xl font-heading font-mono-num text-[#85BABD]">
                    {benchReport.metrics.pii_leaks} / {benchReport.metrics.duplicate_writes}
                  </div>
                  <div className="text-[11px] text-[#98958E] mt-0.5">PII Leaks / Dup Writes</div>
                </div>
                <div className="surface-elevated p-3 text-center">
                  <div className="text-xl font-heading font-mono-num text-[#DFC46B]">
                    ₹{benchReport.metrics.cost_per_rescue_inr}
                  </div>
                  <div className="text-[11px] text-[#98958E] mt-0.5">Cost / Rescue</div>
                </div>
              </div>

              <div className="grid grid-cols-2 gap-2">
                {Object.entries(benchReport.metrics.by_language || {}).map(([lang, st]: [string, any]) => (
                  <div
                    key={lang}
                    className="bg-[#11100F] border border-[#343330] px-3 py-2 rounded-[8px] flex justify-between text-xs"
                  >
                    <span className="uppercase font-semibold text-[#E8E5DC]">{lang}</span>
                    <span className="font-mono-num text-[#8BC4A5] font-semibold">
                      {st.accuracy_pct}% ({st.passed}/{st.total})
                    </span>
                  </div>
                ))}
              </div>
            </div>
          )}
        </div>

        {/* Failure Simulation Lab */}
        <div className="surface-card p-5 space-y-4">
          <SectionHeading
            title="Failure Simulation Lab"
            action={<IconTile icon={ShieldAlert} tone="orange" size="sm" />}
          />
          <div className="flex flex-wrap items-center justify-between gap-3">
            <p className="text-xs text-[#B1ADA5]">
              Inject 5xx, 429 rate limits, and lost HTTP 504 write responses
            </p>
            <button onClick={onRunLostResponseChaos} disabled={busy} className="btn-primary px-3.5 py-2 text-xs">
              Run Lost-Response Demo
            </button>
          </div>

          <div className="surface-elevated p-3.5 space-y-3 text-xs">
            <div className="flex items-center justify-between gap-3">
              <span className="text-[#E8E5DC]">
                Inject TMS 5xx Rate:{' '}
                <strong className="font-mono-num text-[#DFC46B]">{Math.round(chaosConfig.inject_5xx_rate * 100)}%</strong>
              </span>
              <input
                type="range"
                min="0"
                max="0.5"
                step="0.05"
                value={chaosConfig.inject_5xx_rate}
                onChange={(e) => setChaosConfig({ ...chaosConfig, inject_5xx_rate: Number(e.target.value) })}
              />
            </div>
            <div className="flex flex-wrap items-center gap-4 pt-1 border-t border-[#343330]">
              <label className="flex items-center gap-2 text-[#B1ADA5] cursor-pointer">
                <input
                  type="checkbox"
                  checked={chaosConfig.force_429_next}
                  onChange={(e) => setChaosConfig({ ...chaosConfig, force_429_next: e.target.checked })}
                />
                Force Next 429
              </label>
              <label className="flex items-center gap-2 text-[#B1ADA5] cursor-pointer">
                <input
                  type="checkbox"
                  checked={chaosConfig.drop_next_write_response}
                  onChange={(e) => setChaosConfig({ ...chaosConfig, drop_next_write_response: e.target.checked })}
                />
                Drop Next Write Response
              </label>
              <button onClick={onApplyChaosConfig} className="btn-secondary ml-auto px-3 py-1.5 text-xs">
                Apply Chaos
              </button>
            </div>
          </div>

          {chaosResult && (
            <div className="bg-[#11100F] border border-[#8BC4A5]/40 rounded-[10px] p-3.5 text-xs space-y-1">
              <div className="font-semibold text-[#8BC4A5] flex items-center gap-1.5">
                <CheckCircle2 className="w-4 h-4" />
                Zero Duplicate Booking Verified ({chaosResult.awb})
              </div>
              <div className="text-[#B1ADA5]">
                Outbox: <span className="font-mono-num text-[#E8E5DC]">{chaosResult.outbox_status}</span> · Reconciled:{' '}
                <strong className="font-mono-num text-[#85BABD]">{String(chaosResult.reconciled_from_timeout)}</strong>
              </div>
              <div className="text-[#B1ADA5]">
                TMS Reattempt Timeline Entries:{' '}
                <strong className="font-mono-num text-[#E8E5DC]">{chaosResult.tms_reattempt_timeline_count}</strong>
              </div>
            </div>
          )}
        </div>
      </div>

      {/* Pass^3 & Ablation Study */}
      <div className="surface-card p-5 space-y-4">
        <SectionHeading
          title="Pass³ Stress Consistency & Ablation Study"
          action={<IconTile icon={Layers} tone="lavender" size="sm" />}
        />
        <div className="flex flex-wrap items-center justify-between gap-3">
          <p className="text-xs text-[#B1ADA5]">
            3 repeated trials across recurring availability, double correction, city-pincode mismatch & prompt injection
          </p>
          <button onClick={onRunPass3Ablation} disabled={busy} className="btn-primary px-3.5 py-2 text-xs">
            {busy ? 'Running...' : 'Run Pass³ & Ablation'}
          </button>
        </div>

        {pass3Report && (
          <div className="grid grid-cols-1 lg:grid-cols-2 gap-4 text-xs pt-1">
            <div className="surface-elevated p-4 space-y-2">
              <div className="flex items-center justify-between pb-2 border-b border-[#343330]">
                <span className="font-heading text-sm text-[#E8E5DC]">Pass³ Stress Suite</span>
                <span className="font-mono-num font-bold px-2 py-0.5 rounded-[6px] bg-[#DDC36B] text-[#171614]">
                  {pass3Report.pass3_consistency_pct}%
                </span>
              </div>
              <div className="divide-y divide-[#343330]/70">
                {pass3Report.stress_cases.map((c: any) => (
                  <div key={c.case} className="flex justify-between py-2">
                    <span className="text-[#E8E5DC]">{c.case}</span>
                    <span className={`font-mono-num font-semibold ${c.pass3 ? 'text-[#8BC4A5]' : 'text-[#D3978B]'}`}>
                      {c.trials_passed}
                    </span>
                  </div>
                ))}
              </div>
            </div>

            <div className="surface-elevated p-4 space-y-2">
              <div className="font-heading text-sm text-[#899BD8] pb-2 border-b border-[#343330]">
                Ablation Comparison (Local Simulator)
              </div>
              <div className="divide-y divide-[#343330]/70">
                {pass3Report.ablation.map((a: any) => (
                  <div key={a.variant} className="py-2">
                    <div className="font-semibold text-[#E8E5DC]">{a.variant}</div>
                    <div className="text-[#98958E] font-mono-num text-[11px] mt-0.5">
                      Acc: {a.rescuebench_acc} · Bad Pin Rejected: {a.bad_pincode_rejected} · Dup Writes:{' '}
                      {a.lost_response_dup_writes} · Unsafe Reattempts: {a.unsafe_reattempts}
                    </div>
                  </div>
                ))}
              </div>
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
