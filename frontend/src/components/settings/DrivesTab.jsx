import React from 'react';
import { Gauge } from 'lucide-react';
import { SPEED_TIERS } from './constants';

export default function DrivesTab({ formData, onChange }) {
  return (
    <div className="space-y-4 animate-in fade-in duration-150">
      <div>
        <h3 className="text-sm font-bold text-white tracking-wide flex items-center space-x-2">
          <Gauge className="w-4 h-4 text-brand-400" />
          <span>Optical Drives & Spindle Speed</span>
        </h3>
        <p className="text-xs text-slate-400 mt-0.5">
          Control laser drive speeds, prevent thermal spindle droop, and eliminate acoustic vibration across multi-drive enclosures.
        </p>
      </div>

      {/* Max Optical Read Speed Slider */}
      <div className="bg-slate-950/70 border border-slate-800/90 rounded-xl p-4 space-y-3.5">
        <div className="flex items-center justify-between">
          <label className="text-xs font-semibold text-slate-300 uppercase tracking-wider flex items-center space-x-1.5">
            <Gauge className="w-3.5 h-3.5 text-brand-500" />
            <span>Max Optical Read Speed Limit</span>
          </label>
          <div className="flex items-center space-x-2">
            <span className="text-xs font-mono font-bold text-brand-400 bg-brand-500/10 px-2 py-0.5 rounded border border-brand-500/20">
              {(formData.max_read_speed ?? 0) === 0 ? 'Max (Uncapped)' : `${formData.max_read_speed}x`}
            </span>
            {(formData.max_read_speed ?? 0) === 8 && (
              <span className="text-[10px] font-semibold text-emerald-400 bg-emerald-500/10 px-1.5 py-0.5 rounded border border-emerald-500/20">
                Recommended for Multi-Drive
              </span>
            )}
            {(formData.max_read_speed ?? 0) === 0 && (
              <span className="text-[10px] font-semibold text-slate-400 bg-slate-800/80 px-1.5 py-0.5 rounded border border-slate-700">
                Unthrottled
              </span>
            )}
          </div>
        </div>

        {/* Slider */}
        <div className="space-y-2 pt-1">
          <div className="flex items-center space-x-3">
            <span className="text-[11px] text-slate-400 font-medium whitespace-nowrap">4x (~5.5 MB/s)</span>
            <input
              type="range"
              min="0"
              max="7"
              step="1"
              value={SPEED_TIERS.indexOf(formData.max_read_speed ?? 0) === -1 ? 7 : SPEED_TIERS.indexOf(formData.max_read_speed ?? 0)}
              onChange={e => {
                const idx = parseInt(e.target.value, 10);
                onChange('max_read_speed', SPEED_TIERS[idx]);
              }}
              className="w-full accent-brand-500 cursor-pointer h-1.5 bg-slate-800 rounded-lg appearance-none"
            />
            <span className="text-[11px] text-slate-400 font-medium whitespace-nowrap">Max (Uncapped)</span>
          </div>

          <div className="flex items-center justify-between text-[11px] text-slate-500 pt-1 flex-wrap gap-2">
            <span className="text-slate-400">
              {(formData.max_read_speed ?? 0) === 4 && 'Ultra-quiet recovery speed (~5.5 MB/s). Minimal heat & jitter.'}
              {(formData.max_read_speed ?? 0) === 6 && 'Quiet speed (~8.3 MB/s). Great for sensitive discs.'}
              {(formData.max_read_speed ?? 0) === 8 && 'Optimal balance (~11 MB/s). Cuts motor heat by >50%.'}
              {(formData.max_read_speed ?? 0) === 10 && 'Fast & cooler (~13.8 MB/s). Noticeably less heat than max.'}
              {(formData.max_read_speed ?? 0) === 12 && 'Fast speed (~16.6 MB/s). ~25% lower heat dissipation.'}
              {(formData.max_read_speed ?? 0) === 14 && 'High speed (~19.4 MB/s). Moderate heat reduction.'}
              {(formData.max_read_speed ?? 0) === 16 && 'High speed (~22 MB/s). Maximum rated DVD speed.'}
              {(formData.max_read_speed ?? 0) === 0 && 'Full drive hardware speed (~16x-18x). Uncapped / highest heat.'}
            </span>

            <div className="flex items-center space-x-1.5">
              <span className="text-[10px] text-slate-400 font-medium mr-0.5">Presets:</span>
              {[
                { s: 4, label: '4x (Deep Clean)' },
                { s: 8, label: '8x (Balanced)' },
                { s: 12, label: '12x (Cooler)' },
                { s: 0, label: 'Max' },
              ].map(({ s, label }) => (
                <button
                  key={s}
                  type="button"
                  onClick={() => onChange('max_read_speed', s)}
                  className={`px-2 py-0.5 rounded text-[10px] font-mono border transition ${
                    (formData.max_read_speed ?? 0) === s
                      ? 'bg-brand-500/20 border-brand-500/40 text-brand-300 font-bold'
                      : 'bg-slate-900 border-slate-700/60 text-slate-400 hover:text-slate-200 hover:border-slate-600'
                  }`}
                >
                  {label}
                </button>
              ))}
            </div>
          </div>
        </div>

        <p className="text-[11px] text-slate-500 leading-relaxed pt-2 border-t border-slate-800/60">
          Caps optical laser spindle speed across all drives. Throttling to 8x–12x prevents thermal laser droop and disc wobble in multi-drive enclosures, significantly reducing CSS read errors.
        </p>
      </div>
    </div>
  );
}
