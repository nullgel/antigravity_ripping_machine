import React from 'react';
import { createPortal } from 'react-dom';
import { Sparkles, RefreshCw, X, CheckCircle2, RotateCcw } from 'lucide-react';
import { isTrackAiMatched } from '../../utils/stagingHelpers';

export default function AiMatchAllModal({ isOpen, tracks = [], discCount = 0, onClose, onConfirm, onRevertAiMatch }) {
  if (!isOpen) return null;

  const totalCount = tracks.length;
  const unmatchedTracks = tracks.filter(t => !isTrackAiMatched(t));
  const unmatchedCount = unmatchedTracks.length;
  const alreadyMatchedCount = totalCount - unmatchedCount;
  const revertableCount = tracks.filter(t => Boolean(t.can_revert_ai_match)).length;
  const unmatchedDiscCount = new Set(
    unmatchedTracks.map(t => t.job_id || t.disc_label || 'disc')
  ).size;
  const recommendNewOnly = unmatchedCount > 0 && alreadyMatchedCount > 0;

  return createPortal(
    <div
      className="fixed inset-0 bg-black/80 backdrop-blur-sm z-50 flex items-center justify-center p-3 md:p-6 animate-in fade-in duration-150"
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div className="bg-surface-900 border border-slate-800 rounded-2xl w-full max-w-xl flex flex-col shadow-2xl overflow-hidden">
        <div className="flex items-center justify-between px-6 py-4 border-b border-slate-800 bg-surface-950/70">
          <div className="flex items-center space-x-3">
            <div className="p-2.5 rounded-xl border shrink-0 bg-violet-500/15 border-violet-500/35 text-violet-300">
              <Sparkles className="w-5 h-5" />
            </div>
            <div>
              <h3 className="text-base font-bold text-white tracking-wide">AI Match Staged Tracks</h3>
              <p className="text-xs text-slate-400 mt-0.5">
                {totalCount} staged {totalCount === 1 ? 'track' : 'tracks'} across {discCount} {discCount === 1 ? 'disc' : 'discs'}
              </p>
            </div>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="p-1.5 text-slate-400 hover:text-white rounded-lg hover:bg-slate-800 transition"
            title="Cancel"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        <div className="p-5 space-y-4">
          <div className="flex items-center flex-wrap gap-2">
            <span className={unmatchedCount > 0 ? 'pill-amber' : 'pill-emerald'}>
              <span>{unmatchedCount} not yet AI matched</span>
            </span>
            <span className="pill-neutral">
              <CheckCircle2 className="w-3 h-3 text-emerald-400 shrink-0" />
              <span>{alreadyMatchedCount} already AI matched</span>
            </span>
          </div>

          <div className="space-y-3">
            {onRevertAiMatch && revertableCount > 0 && (
              <button
                type="button"
                onClick={() => {
                  onClose();
                  onRevertAiMatch();
                }}
                className="w-full text-left p-4 rounded-xl border bg-violet-500/10 hover:bg-violet-500/20 border-violet-500/50 hover:border-violet-400/80 shadow-sm transition"
              >
                <div className="flex items-center justify-between gap-2">
                  <div className="flex items-center space-x-2">
                    <RotateCcw className="w-4 h-4 text-violet-300 shrink-0" />
                    <span className="text-sm font-semibold text-white">Revert to Saved AI Match</span>
                    <span className="pill-purple">0 API calls</span>
                  </div>
                  <span className="text-xs font-mono text-slate-300 shrink-0">
                    {revertableCount} {revertableCount === 1 ? 'track' : 'tracks'}
                  </span>
                </div>
                <p className="text-xs text-slate-400 mt-1.5 leading-relaxed">
                  Instantly restores tracks overwritten by Catalog Match or manual edits back to their last saved Gemini AI match.
                </p>
              </button>
            )}

            <button
              type="button"
              disabled={unmatchedCount === 0}
              onClick={() => onConfirm({ onlyUnmatched: true })}
              className={`w-full text-left p-4 rounded-xl border transition ${
                unmatchedCount === 0
                  ? 'bg-slate-950/40 border-slate-800/60 opacity-50 cursor-not-allowed'
                  : recommendNewOnly
                  ? 'bg-violet-500/10 hover:bg-violet-500/20 border-violet-500/50 hover:border-violet-400/80 shadow-sm'
                  : 'bg-slate-950/70 hover:bg-slate-900 border-slate-800 hover:border-slate-600'
              }`}
            >
              <div className="flex items-center justify-between gap-2">
                <div className="flex items-center space-x-2">
                  <Sparkles className="w-4 h-4 text-violet-300 shrink-0" />
                  <span className="text-sm font-semibold text-white">Match New Tracks Only</span>
                  {recommendNewOnly && (
                    <span className="pill-purple">Recommended</span>
                  )}
                </div>
                <span className="text-xs font-mono text-slate-300 shrink-0">
                  {unmatchedCount} {unmatchedCount === 1 ? 'track' : 'tracks'}
                  {unmatchedCount > 0 ? ` • ${unmatchedDiscCount} ${unmatchedDiscCount === 1 ? 'disc' : 'discs'}` : ''}
                </span>
              </div>
              <p className="text-xs text-slate-400 mt-1.5 leading-relaxed">
                {unmatchedCount === 0
                  ? 'All staged tracks have already been AI matched.'
                  : 'Queries Gemini only for newly split, restored, or catalog-matched tracks while keeping existing AI matches as claimed-episode context.'}
              </p>
            </button>

            <button
              type="button"
              onClick={() => onConfirm({ onlyUnmatched: false })}
              className="w-full text-left p-4 rounded-xl border bg-slate-950/70 hover:bg-slate-900 border-slate-800 hover:border-slate-600 transition"
            >
              <div className="flex items-center justify-between gap-2">
                <div className="flex items-center space-x-2">
                  <RefreshCw className="w-4 h-4 text-slate-300 shrink-0" />
                  <span className="text-sm font-semibold text-white">AI Match Everything</span>
                </div>
                <span className="text-xs font-mono text-slate-300 shrink-0">
                  {totalCount} {totalCount === 1 ? 'track' : 'tracks'} • {discCount} {discCount === 1 ? 'disc' : 'discs'}
                </span>
              </div>
              <p className="text-xs text-slate-400 mt-1.5 leading-relaxed">
                Re-runs Gemini AI inspection (video frames and subtitles) across every staged track, overwriting prior AI matches.
              </p>
            </button>
          </div>
        </div>

        <div className="flex items-center justify-end px-6 py-4 border-t border-slate-800 bg-surface-950/70">
          <button
            type="button"
            onClick={onClose}
            className="px-4 py-2 text-xs font-semibold rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-200 border border-slate-700 transition"
          >
            Cancel
          </button>
        </div>
      </div>
    </div>,
    document.body
  );
}
