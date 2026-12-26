import React from 'react';
import type { LucideIcon } from 'lucide-react';

export type PastelTone =
  | 'mustard'
  | 'mint'
  | 'blue'
  | 'coral'
  | 'lavender'
  | 'pink'
  | 'orange'
  | 'cyan'
  | 'sage'
  | 'neutral';

const PASTEL_HEX: Record<PastelTone, string> = {
  mustard: '#DFC46B',
  mint: '#8BC4A5',
  blue: '#899BD8',
  coral: '#D3978B',
  lavender: '#ADA2CF',
  pink: '#CA9CAE',
  orange: '#D4A77D',
  cyan: '#85BABD',
  sage: '#AEC681',
  neutral: '#B1ADA5',
};

export function IconTile({
  icon: Icon,
  tone = 'mustard',
  size = 'md',
}: {
  icon: LucideIcon;
  tone?: PastelTone;
  size?: 'sm' | 'md';
}) {
  const dim = size === 'sm' ? 'w-6 h-6' : 'w-8 h-8';
  const iconDim = size === 'sm' ? 'w-3.5 h-3.5' : 'w-4 h-4';
  return (
    <span
      className={`${dim} rounded-[7px] inline-flex items-center justify-center shrink-0`}
      style={{ backgroundColor: PASTEL_HEX[tone], color: '#171614' }}
    >
      <Icon className={iconDim} strokeWidth={2.1} />
    </span>
  );
}

export function SectionHeading({
  title,
  meta,
  action,
}: {
  title: string;
  meta?: string;
  action?: React.ReactNode;
}) {
  return (
    <div className="flex items-center gap-3 mb-3">
      <h2 className="font-heading text-xs uppercase tracking-[0.08em] text-[#E8E5DC] shrink-0">{title}</h2>
      {meta && <span className="text-[11px] font-mono-num text-[#98958E] shrink-0">{meta}</span>}
      <div className="h-px flex-1 bg-[#343330]" />
      {action && <div className="shrink-0">{action}</div>}
    </div>
  );
}

export function StatusBadge({ status }: { status: string }) {
  const map: Record<string, { bg: string; fg: string; border: string }> = {
    OPEN: { bg: '#252421', fg: '#B1ADA5', border: '#343330' },
    RESCUED: { bg: 'rgba(139, 196, 165, 0.14)', fg: '#8BC4A5', border: 'rgba(139, 196, 165, 0.35)' },
    RTO_CONFIRMED: { bg: 'rgba(211, 151, 139, 0.14)', fg: '#D3978B', border: 'rgba(211, 151, 139, 0.35)' },
    ESCALATED: { bg: 'rgba(223, 196, 107, 0.14)', fg: '#DFC46B', border: 'rgba(223, 196, 107, 0.35)' },
    OPTED_OUT: { bg: 'rgba(173, 162, 207, 0.14)', fg: '#ADA2CF', border: 'rgba(173, 162, 207, 0.35)' },
    COMPLETED: { bg: 'rgba(139, 196, 165, 0.14)', fg: '#8BC4A5', border: 'rgba(139, 196, 165, 0.35)' },
    RECONCILED_SUCCESS: { bg: 'rgba(133, 186, 189, 0.16)', fg: '#85BABD', border: 'rgba(133, 186, 189, 0.4)' },
  };
  const style = map[status] || map.OPEN;
  return (
    <span
      className="inline-flex items-center px-2 py-0.5 text-[10px] font-mono-num font-semibold uppercase tracking-wide rounded-[6px]"
      style={{ backgroundColor: style.bg, color: style.fg, border: `1px solid ${style.border}` }}
    >
      {status}
    </span>
  );
}

export function KpiCard({
  label,
  value,
  sub,
  icon,
  tone = 'neutral',
  highlight = false,
}: {
  label: string;
  value: string | number;
  sub: string;
  icon: LucideIcon;
  tone?: PastelTone;
  highlight?: boolean;
}) {
  return (
    <div className="surface-card px-3.5 py-3 flex items-start justify-between gap-2.5 hover:border-[#464440]">
      <div className="min-w-0">
        <div className="text-[11px] font-medium text-[#98958E] truncate">{label}</div>
        <div
          className="text-xl font-heading font-mono-num mt-0.5 leading-tight"
          style={{ color: highlight ? PASTEL_HEX[tone] : '#E8E5DC' }}
        >
          {value}
        </div>
        <div className="text-[11px] text-[#B1ADA5] mt-1 truncate">{sub}</div>
      </div>
      <IconTile icon={icon} tone={tone} size="sm" />
    </div>
  );
}

export function PastelBarRow({
  label,
  count,
  max,
  tone = 'mint',
}: {
  label: string;
  count: number;
  max: number;
  tone?: PastelTone;
}) {
  const pct = max > 0 ? Math.round((count / max) * 100) : 0;
  return (
    <div>
      <div className="flex justify-between text-xs mb-1.5">
        <span className="text-[#E8E5DC] font-medium truncate">{label}</span>
        <span className="text-[#98958E] font-mono-num text-[11px]">
          {count} ({pct}%)
        </span>
      </div>
      <div className="h-2 bg-[#11100F] border border-[#343330] rounded-[4px] overflow-hidden">
        <div
          className="h-full transition-all duration-200"
          style={{ width: `${pct}%`, backgroundColor: PASTEL_HEX[tone] }}
        />
      </div>
    </div>
  );
}
