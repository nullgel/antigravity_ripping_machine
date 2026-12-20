import React from 'react';
import { Sliders } from 'lucide-react';
import Switch from './Switch';

export default function GeneralTab({ formData, onChange }) {
  return (
    <div className="space-y-4 animate-in fade-in duration-150">
      <div>
        <h3 className="text-sm font-bold text-white tracking-wide flex items-center space-x-2">
          <Sliders className="w-4 h-4 text-brand-400" />
          <span>General Automation & Workflow</span>
        </h3>
        <p className="text-xs text-slate-400 mt-0.5">
          Configure automated disc ingestion behavior, staging review policies, and clip duration filtering.
        </p>
      </div>

      {/* Toggle Cards */}
      <div className="bg-slate-950/70 border border-slate-800/90 rounded-xl p-4 divide-y divide-slate-800/60 space-y-3.5">
        {/* Staging Review Mode */}
        <div className="flex items-center justify-between pt-1 first:pt-0">
          <div className="pr-4 space-y-0.5">
            <span className="text-xs font-semibold text-slate-200">Staging Review Mode</span>
            <p className="text-[11px] text-slate-400">
              Hold transcoded tracks in staging for 1-click review and episode verification before exporting into your Plex media library.
            </p>
          </div>
          <Switch
            checked={formData.review_mode ?? true}
            onChange={() => onChange('review_mode', !(formData.review_mode ?? true))}
          />
        </div>

        {/* Auto-Rip on Insert */}
        <div className="flex items-center justify-between pt-3.5">
          <div className="pr-4 space-y-0.5">
            <span className="text-xs font-semibold text-slate-200">Auto-Rip on Disc Insert</span>
            <p className="text-[11px] text-slate-400">
              Automatically start laser ingestion the moment an optical disc is inserted into any drive tray.
            </p>
          </div>
          <Switch
            checked={formData.auto_rip_on_insert ?? false}
            onChange={() => onChange('auto_rip_on_insert', !(formData.auto_rip_on_insert ?? false))}
          />
        </div>

        {/* Auto-Eject Already Ripped Discs */}
        <div className="flex items-center justify-between pt-3.5">
          <div className="pr-4 space-y-0.5">
            <span className="text-xs font-semibold text-slate-200">Auto-Eject Already Ripped Discs</span>
            <p className="text-[11px] text-slate-400">
              Automatically opens drive tray if the inserted disc has already been ripped to prevent redundant processing.
            </p>
          </div>
          <Switch
            checked={formData.auto_eject_already_ripped ?? false}
            onChange={() => onChange('auto_eject_already_ripped', !(formData.auto_eject_already_ripped ?? false))}
          />
        </div>

        {/* Exclude Disc Extras & Bonus Features */}
        <div className="flex items-center justify-between pt-3.5">
          <div className="pr-4 space-y-0.5">
            <span className="text-xs font-semibold text-slate-200">Exclude Disc Extras & Bonus Features</span>
            <p className="text-[11px] text-slate-400">
              Skip transcoding and exclude behind-the-scenes, interviews, gag reels, and bonus featurettes identified during pre-transcode disc triage, and hide any transcoded extras from staging.
            </p>
          </div>
          <Switch
            checked={formData.exclude_extras ?? true}
            onChange={() => onChange('exclude_extras', !(formData.exclude_extras ?? true))}
          />
        </div>

        {/* Auto-Skip "Play All" Compilation Tracks */}
        <div className="flex items-center justify-between pt-3.5 border-t border-slate-800/60">
          <div className="pr-4 space-y-0.5">
            <span className="text-xs font-semibold text-slate-200">Auto-Skip "Play All" Compilation Tracks</span>
            <p className="text-[11px] text-slate-400">
              Detect and skip 1–4 hour marathon titles that duplicate individual TV episodes to save hours of HandBrake transcoding time. Two-part episodes (e.g. S06E01-E02) are always preserved.
            </p>
          </div>
          <Switch
            checked={formData.skip_play_all_tracks ?? true}
            onChange={() => onChange('skip_play_all_tracks', !(formData.skip_play_all_tracks ?? true))}
          />
        </div>

        {/* Pre-Transcode AI Disc Triage */}
        <div className="flex items-center justify-between pt-3.5 border-t border-slate-800/60">
          <div className="pr-4 space-y-0.5">
            <span className="text-xs font-semibold text-slate-200">Pre-Transcode AI Disc Triage</span>
            <p className="text-[11px] text-slate-400">
              Run a single fast Gemini metadata check after ripping and before transcoding to detect Movie vs. TV discs, protect feature films from TV Play-All rules, and skip bonus extras before HandBrake starts.
            </p>
          </div>
          <Switch
            checked={formData.pre_transcode_ai_triage ?? true}
            onChange={() => onChange('pre_transcode_ai_triage', !(formData.pre_transcode_ai_triage ?? true))}
          />
        </div>

        {/* Auto AI Match After Transcoding */}
        <div className="flex items-center justify-between pt-3.5 border-t border-slate-800/60">
          <div className="pr-4 space-y-0.5">
            <span className="text-xs font-semibold text-slate-200">Auto AI Match After Transcoding</span>
            <p className="text-[11px] text-slate-400">
              Automatically run Gemini multimodal AI matching (title-card OCR + subtitle dialogue) across the full disc in track order once all tracks finish transcoding, using season coherence and staged-episode deduplication instead of relying on catalog guessing until you click &apos;AI Match&apos;.
            </p>
          </div>
          <Switch
            checked={formData.auto_ai_match_after_transcode ?? false}
            onChange={() => onChange('auto_ai_match_after_transcode', !(formData.auto_ai_match_after_transcode ?? false))}
          />
        </div>

        {/* Pause on Uncertain Auto-Profile */}
        <div className="flex items-center justify-between pt-3.5 border-t border-slate-800/60">
          <div className="pr-4 space-y-0.5">
            <span className="text-xs font-semibold text-slate-200">Pause Transcoding on Uncertain Auto-Profile</span>
            <p className="text-[11px] text-slate-400">
              If Auto mode cannot confidently confirm Live Action vs. Animation from disc metadata or preview frames, pause the job in the Transcoding Queue with preview images until you choose the right profile.
            </p>
          </div>
          <Switch
            checked={formData.pause_on_uncertain_profile ?? true}
            onChange={() => onChange('pause_on_uncertain_profile', !(formData.pause_on_uncertain_profile ?? true))}
          />
        </div>
      </div>

      {/* Min Title Length Filter */}
      <div className="bg-slate-950/70 border border-slate-800/90 rounded-xl p-4 space-y-2">
        <div className="flex items-center justify-between">
          <label className="text-xs font-semibold text-slate-200 flex items-center space-x-1.5">
            <span>Minimum Title Duration (Seconds)</span>
          </label>
          <span className="text-xs font-mono font-bold text-brand-400 bg-brand-500/10 px-2 py-0.5 rounded border border-brand-500/20">
            {formData.min_title_length_seconds ?? 120}s ({Math.round((formData.min_title_length_seconds ?? 120) / 60)} min)
          </span>
        </div>
        <input
          type="number"
          value={formData.min_title_length_seconds ?? 120}
          onChange={e => onChange('min_title_length_seconds', parseInt(e.target.value, 10) || 0)}
          min="0"
          max="7200"
          className="w-full bg-slate-950 border border-slate-700 rounded-lg px-3 py-2 text-sm text-white focus:outline-none focus:border-brand-500 font-mono"
        />
        <p className="text-[11px] text-slate-400">
          Discards menu loops, warning bumpers, and studio intros shorter than this duration (default: 120 seconds).
        </p>
      </div>
    </div>
  );
}
