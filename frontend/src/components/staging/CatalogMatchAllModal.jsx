import React, { useEffect } from 'react';
import { createPortal } from 'react-dom';
import { ListOrdered, X, AlertTriangle, CheckCircle2 } from 'lucide-react';
import { isTrackAiMatched } from '../../utils/stagingHelpers';

export default function CatalogMatchAllModal({ isOpen, tracks = [], discCount = 0, onClose, onConfirm }) {
  useEffect(() => {
    if (!isOpen) return undefined;
    const handleKeyDown = (e) => {
      if (e.key === 'Escape') {
        onClose();
      }
    };
    window.addEventListener('keydown', handleKeyDown);
    return () => window.removeEventListener('keydown', handleKeyDown);
  }, [isOpen, onClose]);

  if (!isOpen) return null;

  const totalCount = tracks.length;
  const aiMatchedCount = tracks.filter(t => isTrackAiMatched(t)).length;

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
            <div className="p-2.5 rounded-xl border shrink-0 bg-orange-500/15 border-orange-500/35 text-orange-300">
              <ListOrdered className="w-5 h-5" />
            </div>
            <div>
              <h3 className="text-base font-bold text-white tracking-wide">Confirm Catalog Match All</h3>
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
          <p className="text-xs text-slate-300 leading-relaxed">
            This will re-run deterministic catalog matching (TVMaze/TMDB DVD order and Box Set profiles, 0 AI API calls) across all staged discs.
          </p>

          {aiMatchedCount > 0 && (
            <div className="flex items-start space-x-3 p-3.5 rounded-xl bg-amber-500/10 border border-amber-500/30 text-amber-200">
              <AlertTriangle className="w-5 h-5 text-amber-400 shrink-0 mt-0.5" />
              <div className="text-xs space-y-1">
                <p className="font-semibold text-amber-300">
                  {aiMatchedCount} staged {aiMatchedCount === 1 ? 'track already has an AI-verified match' : 'tracks already have AI-verified matches'}
                </p>
                <p className="text-amber-200/80">
                  Running Catalog Match All may overwrite AI-verified or manual episode assignments with deterministic sequential guesses.
                </p>
              </div>
            </div>
          )}

          {aiMatchedCount === 0 && (
            <div className="flex items-center space-x-2 text-xs text-slate-400">
              <CheckCircle2 className="w-4 h-4 text-emerald-400 shrink-0" />
              <span>0 AI-matched tracks currently in staging.</span>
            </div>
          )}
        </div>

        <div className="flex items-center justify-end space-x-2.5 px-6 py-4 border-t border-slate-800 bg-surface-950/70">
          <button
            type="button"
            onClick={onClose}
            className="px-4 py-2 text-xs font-semibold rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-200 border border-slate-700 transition"
          >
            Cancel
          </button>
          <button
            type="button"
            onClick={onConfirm}
            className="flex items-center space-x-1.5 px-4 py-2 text-xs font-semibold rounded-lg bg-orange-600 hover:bg-orange-500 text-white border border-orange-400/30 shadow-lg shadow-orange-600/20 transition"
          >
            <ListOrdered className="w-3.5 h-3.5" />
            <span>Run Catalog Match All</span>
          </button>
        </div>
      </div>
    </div>,
    document.body
  );
}
