import React from 'react';
import { Volume2 } from 'lucide-react';
import Switch from './Switch';

export default function AudioTab({ formData, onChange }) {
  return (
    <div className="space-y-4 animate-in fade-in duration-150">
      <div>
        <h3 className="text-sm font-bold text-white tracking-wide flex items-center space-x-2">
          <Volume2 className="w-4 h-4 text-brand-400" />
          <span>Audio Streams & Commentary</span>
        </h3>
        <p className="text-xs text-slate-400 mt-0.5">
          Select how audio tracks are processed, preserved, or passed through to prevent bloat.
        </p>
      </div>

      <div className="bg-slate-950/70 border border-slate-800/90 rounded-xl p-4 divide-y divide-slate-800/60 space-y-3.5">
        {/* Commentary Tracks Option */}
        <div className="flex items-center justify-between pt-1 first:pt-0">
          <div className="space-y-0.5 pr-4">
            <span className="text-xs font-semibold text-slate-200">Include Audio Commentary Tracks</span>
            <p className="text-[11px] text-slate-400 leading-relaxed">
              {(formData.include_commentary_tracks ?? false)
                ? 'Preserves all commentary and alternate language audio streams.'
                : 'Encodes only the primary feature audio stream (recommended). Drops director/cast commentary tracks to avoid audio track confusion and bloat.'}
            </p>
          </div>
          <Switch
            checked={formData.include_commentary_tracks ?? false}
            onChange={() => onChange('include_commentary_tracks', !(formData.include_commentary_tracks ?? false))}
          />
        </div>

        {/* DVD Audio Passthrough */}
        <div className="flex items-center justify-between pt-3.5">
          <div className="space-y-0.5 pr-4">
            <span className="text-xs font-semibold text-slate-200">Original DVD Audio Passthrough</span>
            <p className="text-[11px] text-slate-400 leading-relaxed">
              Copies Dolby Digital (AC-3 5.1/2.0) and DTS bitstreams directly from the DVD without compression loss. Falls back to AC-3 for uncompressed LPCM.
            </p>
          </div>
          <Switch
            checked={formData.audio_passthrough ?? true}
            onChange={() => onChange('audio_passthrough', !(formData.audio_passthrough ?? true))}
          />
        </div>
      </div>
    </div>
  );
}
