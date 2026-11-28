import React from 'react';
import {
  X, Sparkles, CheckCircle2, ArrowRight, Tv, Film, Disc, Info, AlertTriangle
} from 'lucide-react';
import { formatDurationMinSec } from '../utils/formatters';

function formatDuration(sec) {
  return formatDurationMinSec(sec, { padSeconds: true, emptyLabel: '' });
}

function formatEpLabel(season, episode, secondEp) {
  if (episode === null || episode === undefined) return 'Extra / Special Feature';
  const sStr = `S${String(season || 1).padStart(2, '0')}`;
  const eStr = `E${String(episode).padStart(2, '0')}`;
  if (secondEp) {
    return `${sStr}${eStr}-E${String(secondEp).padStart(2, '0')}`;
  }
  return `${sStr}${eStr}`;
}

export default function ReidentifySummaryModal({ isOpen, onClose, summary }) {
  if (!isOpen || !summary) return null;

  const totalChecked = summary.total_checked || 0;
  const changedCount = summary.changed_count || 0;
  const unchangedCount = summary.unchanged_count ?? (totalChecked - changedCount);
  const changes = summary.changes || [];
  const hasChanges = changedCount > 0;
  const isError = summary.status === 'error' || Boolean(summary.error);

  return (
    <div className="fixed inset-0 bg-black/80 backdrop-blur-sm z-50 flex items-center justify-center p-3 md:p-6 animate-in fade-in duration-150">
      <div className="bg-surface-900 border border-slate-800 rounded-2xl w-full max-w-3xl max-h-[85vh] flex flex-col shadow-2xl overflow-hidden">
        
        {/* Modal Top Header */}
        <div className="flex items-center justify-between px-6 py-4 border-b border-slate-800 bg-surface-950/70 flex-shrink-0">
          <div className="flex items-center space-x-3">
            <div className={`p-2.5 rounded-xl border shrink-0 ${
              isError
                ? 'bg-rose-500/10 border-rose-500/30 text-rose-400'
                : hasChanges
                  ? 'bg-amber-500/10 border-amber-500/30 text-amber-400'
                  : 'bg-emerald-500/10 border-emerald-500/30 text-emerald-400'
            }`}>
              {isError ? <AlertTriangle className="w-5 h-5" /> : hasChanges ? <Sparkles className="w-5 h-5" /> : <CheckCircle2 className="w-5 h-5" />}
            </div>
            <div>
              <div className="flex items-center space-x-2.5">
                <h3 className="text-base font-bold text-white tracking-wide">
                  Re-Identification Summary
                </h3>
                <span className={
                  isError
                    ? 'pill-rose'
                    : hasChanges
                      ? 'pill-amber'
                      : 'pill-emerald'
                }>
                  {isError ? 'AI Unavailable • 0 Changed' : hasChanges ? `${changedCount} ${changedCount === 1 ? 'Change Made' : 'Changes Made'}` : '0 Changes • Verified Accurate'}
                </span>
                {summary.mode === 'ai' ? (
                  <span className="pill-purple">
                    ✨ Gemini AI
                  </span>
                ) : (
                  <span className="pill-neutral">
                    Local Catalog (0 API Calls)
                  </span>
                )}
              </div>
              <p className="text-xs text-slate-400 mt-0.5">
                {isError
                  ? 'Gemini AI service error encountered. Existing track assignments have been preserved without changes.'
                  : summary.mode === 'ai'
                    ? (hasChanges
                        ? `Gemini AI multimodal inspection analyzed subtitles & frames and updated ${changedCount} track(s).`
                        : `Gemini AI multimodal inspection confirmed all ${totalChecked} track(s) are correctly identified.`)
                    : (hasChanges
                        ? `Local catalog matching updated ${changedCount} track(s) across staging.`
                        : `Local catalog check verified all ${totalChecked} staged track(s) against official episode orders.`)}
              </p>
            </div>
          </div>

          <button
            onClick={onClose}
            className="p-1.5 text-slate-400 hover:text-white rounded-lg hover:bg-slate-800 transition"
            title="Close summary"
          >
            <X className="w-5 h-5" />
          </button>
        </div>

        {/* Metric Bar */}
        <div className="grid grid-cols-3 divide-x divide-slate-800 border-b border-slate-800 bg-surface-950/40 text-center py-3 flex-shrink-0">
          <div className="px-4">
            <div className="text-[11px] font-mono uppercase tracking-wider text-slate-400 font-medium">
              Tracks Checked
            </div>
            <div className="text-lg font-bold text-white mt-0.5 font-mono">
              {totalChecked}
            </div>
          </div>
          <div className="px-4">
            <div className="text-[11px] font-mono uppercase tracking-wider text-slate-400 font-medium">
              Updated / Changed
            </div>
            <div className={`text-lg font-bold mt-0.5 font-mono ${hasChanges ? 'text-amber-400' : 'text-slate-400'}`}>
              {changedCount}
            </div>
          </div>
          <div className="px-4">
            <div className="text-[11px] font-mono uppercase tracking-wider text-slate-400 font-medium">
              Confirmed Identical
            </div>
            <div className="text-lg font-bold text-emerald-400 mt-0.5 font-mono">
              {unchangedCount}
            </div>
          </div>
        </div>

        {/* Modal Scrollable Body */}
        <div className="flex-1 overflow-y-auto p-4 md:p-6 space-y-4">
          {hasChanges ? (
            <div className="space-y-3">
              <div className="flex items-center justify-between text-xs text-slate-400 pb-1">
                <span className="font-semibold uppercase tracking-wider font-mono text-[11px] text-slate-300">
                  Modified Episode Assignments ({changes.length})
                </span>
                <span className="text-[11px] font-mono">
                  Previous → Updated
                </span>
              </div>

              {changes.map((item, idx) => {
                const isExtra = item.new?.episode === null || item.new?.status === 'ignored';
                return (
                  <div
                    key={item.track_id || idx}
                    className="p-4 rounded-xl bg-surface-950/70 border border-slate-800/90 shadow-md space-y-3 transition hover:border-slate-700"
                  >
                    {/* Track Meta Header */}
                    <div className="flex items-center justify-between flex-wrap gap-2 pb-2.5 border-b border-slate-800/60">
                      <div className="flex items-center space-x-2">
                        <span className="pill-purple">
                          {item.disc_label || 'Disc'}
                        </span>
                        <span className="text-xs font-semibold text-white">
                          Track {item.track_index + 1}
                        </span>
                        <span className="text-xs font-mono text-slate-400">
                          ({item.raw_filename})
                        </span>
                        {item.duration_seconds > 0 && (
                          <span className="text-[11px] font-mono text-slate-400">
                            • {formatDuration(item.duration_seconds)}
                          </span>
                        )}
                      </div>

                      {item.new?.confidence !== undefined && item.new?.confidence !== null && (
                        <span className="pill-emerald">
                          {Math.round(item.new.confidence * 100)}% Confidence
                        </span>
                      )}
                    </div>

                    {/* Before vs After Grid */}
                    <div className="grid grid-cols-1 sm:grid-cols-[1fr,auto,1fr] gap-3 items-center">
                      {/* Previous Identification */}
                      <div className="p-3 rounded-lg bg-slate-900/90 border border-slate-800 text-xs space-y-1">
                        <div className="text-[10px] uppercase font-mono tracking-wider text-rose-400/90 font-semibold flex items-center justify-between">
                          <span>Previous Assignment</span>
                        </div>
                        <div className="font-semibold text-slate-300 truncate">
                          {item.old?.show || 'Unassigned Show'}
                        </div>
                        <div className="text-slate-400 font-medium">
                          <span className="font-mono text-slate-300">
                            {formatEpLabel(item.old?.season, item.old?.episode, item.old?.second_episode)}
                          </span>
                          {' — '}
                          <span className="text-slate-200">
                            "{item.old?.title || 'Untitled Track'}"
                          </span>
                        </div>
                        {item.old?.status && item.old.status !== 'staged' && (
                          <div className="text-[10px] font-mono text-slate-400">
                            Status: <span className="capitalize">{item.old.status}</span>
                          </div>
                        )}
                      </div>

                      {/* Arrow Divider */}
                      <div className="flex justify-center text-slate-500">
                        <ArrowRight className="w-4 h-4 hidden sm:block" />
                        <div className="sm:hidden text-[10px] font-mono uppercase text-slate-500">Replaced with ↓</div>
                      </div>

                      {/* New Identification */}
                      <div className="p-3 rounded-lg bg-emerald-950/20 border border-emerald-500/30 text-xs space-y-1">
                        <div className="text-[10px] uppercase font-mono tracking-wider text-emerald-400 font-semibold flex items-center justify-between">
                          <span>Updated Assignment</span>
                          {isExtra && (
                            <span className="pill-amber">
                              Extra Excluded
                            </span>
                          )}
                        </div>
                        <div className="font-semibold text-white truncate">
                          {item.new?.show || 'Auto-Detected Show'}
                        </div>
                        <div className="text-slate-200 font-medium">
                          <span className="font-mono font-bold text-emerald-300">
                            {formatEpLabel(item.new?.season, item.new?.episode, item.new?.second_episode)}
                          </span>
                          {' — '}
                          <span className="text-emerald-100 font-semibold">
                            "{item.new?.title || 'Unknown Title'}"
                          </span>
                        </div>
                        {item.new?.status && (
                          <div className="text-[10px] font-mono text-slate-400">
                            Status: <span className="text-emerald-300 capitalize">{item.new.status === 'ignored' ? 'Excluded Extra' : item.new.status}</span>
                          </div>
                        )}
                      </div>
                    </div>

                    {/* Reasoning Footer */}
                    {item.new?.reasoning && (
                      <div className="pt-2 border-t border-slate-800/60 flex items-start space-x-1.5 text-[11px] text-slate-400 font-sans">
                        <Info className="w-3.5 h-3.5 text-brand-400 shrink-0 mt-0.5" />
                        <span>
                          <strong className="text-slate-300 font-medium">Match Reason:</strong> {item.new.reasoning}
                        </span>
                      </div>
                    )}
                  </div>
                );
              })}
            </div>
          ) : isError ? (
            <div className="py-12 px-6 text-center space-y-4 max-w-lg mx-auto">
              <div className="w-16 h-16 rounded-2xl bg-rose-500/10 border border-rose-500/30 flex items-center justify-center mx-auto text-rose-400 shadow-lg shadow-rose-500/10">
                <AlertTriangle className="w-9 h-9" />
              </div>
              <div className="space-y-2">
                <h4 className="text-base font-bold text-white tracking-wide">
                  Gemini AI Service Error
                </h4>
                {summary.error && (
                  <p className="text-xs text-rose-300 font-mono bg-surface-950/80 p-3 rounded-lg border border-slate-800 break-words text-left">
                    {summary.error}
                  </p>
                )}
                <p className="text-xs text-slate-400 leading-relaxed pt-1">
                  All existing track assignments and TVMaze catalog mappings remain completely intact. No tracks were modified.
                </p>
              </div>
            </div>
          ) : totalChecked > 0 ? (
            <div className="py-12 px-6 text-center space-y-4 max-w-lg mx-auto">
              <div className="w-16 h-16 rounded-2xl bg-emerald-500/10 border border-emerald-500/30 flex items-center justify-center mx-auto text-emerald-400 shadow-lg shadow-emerald-500/10">
                <CheckCircle2 className="w-9 h-9" />
              </div>
              <div className="space-y-1.5">
                <h4 className="text-base font-bold text-white tracking-wide">
                  All Episode Identifications Are Accurate
                </h4>
                <p className="text-xs text-slate-400 leading-relaxed">
                  Every staged track ({totalChecked} total) was cross-checked against canonical episode durations, TVMaze series catalogs, and optical disc track sequences.
                </p>
                <p className="text-xs text-emerald-400/90 font-medium pt-1">
                  All tracks already match their exact canonical seasons, episode numbers, and titles. No changes were needed!
                </p>
              </div>
            </div>
          ) : (
            <div className="py-12 text-center text-slate-400 text-xs">
              No tracks currently found in the staging queue to re-identify.
            </div>
          )}
        </div>

        {/* Modal Footer */}
        <div className="px-6 py-3.5 border-t border-slate-800 bg-surface-950/70 flex items-center justify-between flex-shrink-0">
          <div className="text-[11px] font-mono text-slate-500">
            {summary.timestamp ? `Verified ${new Date(summary.timestamp).toLocaleTimeString()}` : 'Deterministic Verification'}
          </div>

          <button
            onClick={onClose}
            className="px-4 py-2 text-xs font-semibold rounded-lg bg-surface-800 hover:bg-slate-700 text-white border border-slate-700 transition shadow-sm"
          >
            Close Summary
          </button>
        </div>

      </div>
    </div>
  );
}
