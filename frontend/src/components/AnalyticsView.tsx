import React from 'react';
import { Activity, IndianRupee, MessageSquare, PackageCheck } from 'lucide-react';
import type { OpsMetrics } from '../types';
import { IconTile, PastelBarRow, SectionHeading, type PastelTone } from './ui';

const REASON_TONES: PastelTone[] = ['mint', 'mustard', 'blue', 'coral', 'lavender'];
const LANG_TONES: PastelTone[] = ['cyan', 'sage', 'orange', 'pink', 'lavender'];

export function AnalyticsView({ metrics }: { metrics: OpsMetrics }) {
  return (
    <div className="space-y-6">
      <div className="grid grid-cols-1 lg:grid-cols-3 gap-4">
        <div className="surface-card p-5">
          <SectionHeading
            title="Failure Reason Mix"
            meta={`${metrics.kpis.total_ndrs} total`}
            action={<IconTile icon={Activity} tone="mint" size="sm" />}
          />
          <div className="space-y-3 mt-4">
            {Object.entries(metrics.reason_breakdown).map(([k, v], i) => (
              <PastelBarRow
                key={k}
                label={k}
                count={v}
                max={metrics.kpis.total_ndrs}
                tone={REASON_TONES[i % REASON_TONES.length]}
              />
            ))}
          </div>
        </div>

        <div className="surface-card p-5">
          <SectionHeading
            title="Language Distribution"
            action={<IconTile icon={MessageSquare} tone="cyan" size="sm" />}
          />
          <div className="space-y-3 mt-4">
            {Object.entries(metrics.language_breakdown).map(([k, v], i) => (
              <PastelBarRow
                key={k}
                label={k.toUpperCase()}
                count={v}
                max={metrics.kpis.total_ndrs}
                tone={LANG_TONES[i % LANG_TONES.length]}
              />
            ))}
          </div>
        </div>

        <div className="surface-card p-5">
          <SectionHeading
            title="Closed-Loop & Financial Gate"
            action={<IconTile icon={IndianRupee} tone="mustard" size="sm" />}
          />
          <div className="mt-4 divide-y divide-[#343330] text-xs">
            <div className="flex justify-between py-2.5">
              <span className="text-[#B1ADA5]">Recovery Actions Confirmed</span>
              <span className="font-mono-num font-semibold text-[#8BC4A5]">{metrics.kpis.rescued}</span>
            </div>
            <div className="flex justify-between py-2.5">
              <span className="text-[#B1ADA5]">Verified Redeliveries</span>
              <span className="font-mono-num font-semibold text-[#85BABD]">{metrics.kpis.verified_delivered}</span>
            </div>
            <div className="flex justify-between py-2.5">
              <span className="text-[#B1ADA5]">Repeat NDRs / Outcome Pending</span>
              <span className="font-mono-num font-semibold text-[#E8E5DC]">
                {metrics.kpis.repeat_ndrs} / {metrics.kpis.outcome_pending}
              </span>
            </div>
            <div className="flex justify-between py-2.5">
              <span className="text-[#B1ADA5]">Measured Cost / Rescue (Ceiling ₹10)</span>
              <span
                className="font-mono-num font-semibold px-2 py-0.5 rounded-[6px]"
                style={{
                  backgroundColor: metrics.kpis.finance_gate_passed ? '#DDC36B' : 'rgba(211,151,139,0.2)',
                  color: metrics.kpis.finance_gate_passed ? '#171614' : '#D3978B',
                }}
              >
                ₹{metrics.kpis.cost_per_rescue_inr}
              </span>
            </div>
            <div className="flex justify-between py-2.5">
              <span className="text-[#B1ADA5]">Avg. Resolution Time</span>
              <span className="font-mono-num font-semibold text-[#E8E5DC]">{metrics.kpis.avg_resolution_seconds}s</span>
            </div>
          </div>
        </div>
      </div>

      <div className="surface-card p-5">
        <SectionHeading
          title="Brand-Wise Performance"
          meta={`${Object.keys(metrics.brand_breakdown).length} brands`}
          action={<IconTile icon={PackageCheck} tone="sage" size="sm" />}
        />
        <div className="grid grid-cols-2 md:grid-cols-5 gap-3 mt-4">
          {Object.entries(metrics.brand_breakdown).map(([brand, stats]) => (
            <div key={brand} className="surface-elevated p-3.5 text-xs hover:border-[#464440]">
              <div className="font-heading text-sm text-[#E8E5DC] truncate">{brand}</div>
              <div className="mt-2 space-y-1 font-mono-num text-[11px]">
                <div className="flex justify-between text-[#B1ADA5]">
                  <span>Total</span>
                  <span>{stats.total}</span>
                </div>
                <div className="flex justify-between text-[#8BC4A5]">
                  <span>Rescued</span>
                  <span>{stats.rescued}</span>
                </div>
                <div className="flex justify-between text-[#D3978B]">
                  <span>RTO</span>
                  <span>{stats.rto}</span>
                </div>
              </div>
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}
