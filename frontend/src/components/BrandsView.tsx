import React from 'react';
import { Settings } from 'lucide-react';
import type { BrandConfig } from '../types';
import { IconTile, SectionHeading } from './ui';

export function BrandsView({
  brands,
  setBrands,
  onSave,
}: {
  brands: BrandConfig[];
  setBrands: React.Dispatch<React.SetStateAction<BrandConfig[]>>;
  onSave: (b: BrandConfig) => void;
}) {
  return (
    <div className="surface-card overflow-hidden">
      <div className="p-5 border-b border-[#343330]">
        <SectionHeading
          title="Brand-Specific Rescue Policies (G2)"
          meta={`${brands.length} pilot brands`}
          action={<IconTile icon={Settings} tone="blue" size="sm" />}
        />
        <p className="text-xs text-[#B1ADA5]">
          Configure tone, allowed actions, and voice fallback per D2C brand without modifying code.
        </p>
      </div>

      <div className="overflow-x-auto">
        <table className="w-full text-left border-collapse text-xs">
          <thead>
            <tr className="bg-[#11100F] text-[#98958E] border-b border-[#343330] uppercase tracking-wider text-[10px]">
              <th className="py-2.5 px-4 font-semibold">Brand</th>
              <th className="py-2.5 px-4 font-semibold">Tone</th>
              <th className="py-2.5 px-4 font-semibold">Reattempt</th>
              <th className="py-2.5 px-4 font-semibold">Address Edit</th>
              <th className="py-2.5 px-4 font-semibold">Prepaid Switch</th>
              <th className="py-2.5 px-4 font-semibold">Voice Fallback</th>
              <th className="py-2.5 px-4 font-semibold text-right">Action</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-[#343330]">
            {brands.map((b, idx) => (
              <tr key={b.brand_name} className="hover:bg-[#2A2926]/60 transition-colors">
                <td className="py-3 px-4 font-heading text-sm text-[#E8E5DC]">{b.brand_name}</td>
                <td className="py-3 px-4">
                  <select
                    value={b.tone}
                    onChange={(e) => {
                      const next = [...brands];
                      next[idx] = { ...b, tone: e.target.value };
                      setBrands(next);
                    }}
                    className="control-input px-2.5 py-1.5 text-xs"
                  >
                    <option value="warm">Tone: Warm</option>
                    <option value="professional">Tone: Professional</option>
                    <option value="concise">Tone: Concise</option>
                  </select>
                </td>
                <td className="py-3 px-4">
                  <label className="inline-flex items-center gap-2 text-[#B1ADA5] cursor-pointer">
                    <input
                      type="checkbox"
                      checked={b.allow_reattempt}
                      onChange={(e) => {
                        const next = [...brands];
                        next[idx] = { ...b, allow_reattempt: e.target.checked };
                        setBrands(next);
                      }}
                    />
                    Allowed
                  </label>
                </td>
                <td className="py-3 px-4">
                  <label className="inline-flex items-center gap-2 text-[#B1ADA5] cursor-pointer">
                    <input
                      type="checkbox"
                      checked={b.allow_address_update}
                      onChange={(e) => {
                        const next = [...brands];
                        next[idx] = { ...b, allow_address_update: e.target.checked };
                        setBrands(next);
                      }}
                    />
                    Allowed
                  </label>
                </td>
                <td className="py-3 px-4">
                  <label className="inline-flex items-center gap-2 text-[#B1ADA5] cursor-pointer">
                    <input
                      type="checkbox"
                      checked={b.allow_prepaid_switch}
                      onChange={(e) => {
                        const next = [...brands];
                        next[idx] = { ...b, allow_prepaid_switch: e.target.checked };
                        setBrands(next);
                      }}
                    />
                    Allowed
                  </label>
                </td>
                <td className="py-3 px-4">
                  <label className="inline-flex items-center gap-2 text-[#B1ADA5] cursor-pointer">
                    <input
                      type="checkbox"
                      checked={b.allow_voice_fallback}
                      onChange={(e) => {
                        const next = [...brands];
                        next[idx] = { ...b, allow_voice_fallback: e.target.checked };
                        setBrands(next);
                      }}
                    />
                    Allowed
                  </label>
                </td>
                <td className="py-3 px-4 text-right">
                  <button onClick={() => onSave(b)} className="btn-primary px-3.5 py-1.5 text-xs">
                    Save
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}
