import React, { useEffect, useState } from 'react';
import { createPortal } from 'react-dom';
import { AlertTriangle, ArrowRight, CheckCheck, Loader2, X } from 'lucide-react';
import { updatePlexShowOrderingApi } from '../../api/agrmApi';

export default function PlexOrderingModal({
  modal,
  onClose,
  onExportAnyway,
  onSwitchAndExport,
}) {
  const [isApplying, setIsApplying] = useState(false);
  const [errorMsg, setErrorMsg] = useState(null);

  const mismatches = modal?.mismatch?.mismatches || [];
  const autoFixable = mismatches.filter((m) => m.can_auto_fix && m.rating_key);
  const hasAutoFix = autoFixable.length > 0;
  const isSingle = mismatches.length === 1;

  useEffect(() => {
    setErrorMsg(null);
    setIsApplying(false);
  }, [modal]);

  useEffect(() => {
    if (!modal) return undefined;
    const handleKeyDown = (e) => {
      if (e.key === 'Escape' && !isApplying) {
        onClose();
      }
    };
    window.addEventListener('keydown', handleKeyDown);
    return () => window.removeEventListener('keydown', handleKeyDown);
  }, [modal, isApplying, onClose]);

  if (!modal || mismatches.length === 0) return null;

  const handleSwitch = async () => {
    setIsApplying(true);
    setErrorMsg(null);
    try {
      for (const item of autoFixable) {
        const res = await updatePlexShowOrderingApi({
          rating_key: item.rating_key,
          ordering: item.expected_ordering || 'tmdbAiring',
          refresh_metadata: true,
        });
        const data = await res.json().catch(() => ({}));
        if (!res.ok) {
          throw new Error(
            data.detail || `Failed to update Plex ordering for ${item.plex_title || item.show_title}`
          );
        }
      }
      await onSwitchAndExport(autoFixable);
    } catch (err) {
      setErrorMsg(err?.message || String(err));
      setIsApplying(false);
    }
  };

  const heading = isSingle
    ? 'Plex Episode Ordering Mismatch'
    : `Plex Episode Ordering Mismatch (${mismatches.length} Shows)`;

  const subtitle = hasAutoFix
    ? 'Plex is configured with a different episode ordering than AGRM uses for these exports. Exporting without aligning them can cause wrong episode titles or missing metadata in Plex.'
    : 'Your Plex TV library default uses a different episode ordering than AGRM exports. Update the library default in Plex or export anyway.';

  return createPortal(
    <div
      className="fixed inset-0 z-[100] bg-slate-950/80 backdrop-blur-sm flex items-center justify-center p-3 md:p-6 animate-in fade-in duration-150"
      onClick={(e) => {
        if (e.target === e.currentTarget && !isApplying) onClose();
      }}
    >
      <div className="bg-slate-900 border border-amber-500/30 rounded-2xl w-full max-w-2xl max-h-[85vh] flex flex-col shadow-2xl overflow-hidden">
        {/* Header */}
        <div className="flex items-center justify-between px-6 py-4 border-b border-slate-800 bg-slate-950/70 flex-shrink-0">
          <div className="flex items-center space-x-3">
            <div className="p-2.5 rounded-xl border shrink-0 bg-amber-500/10 border-amber-500/30 text-amber-400">
              <AlertTriangle className="w-5 h-5" />
            </div>
            <div>
              <h3 className="text-base font-bold text-white tracking-wide">{heading}</h3>
              <p className="text-xs text-slate-400 mt-0.5">{subtitle}</p>
            </div>
          </div>
          <button
            type="button"
            onClick={onClose}
            disabled={isApplying}
            className="p-1.5 text-slate-400 hover:text-white rounded-lg hover:bg-slate-800 transition disabled:opacity-50"
            title="Cancel"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        {/* Body */}
        <div className="p-5 space-y-3 overflow-y-auto">
          {errorMsg && (
            <div className="p-3 rounded-xl bg-rose-950/50 border border-rose-500/40 text-xs text-rose-200">
              {errorMsg}
            </div>
          )}

          {mismatches.map((item) => {
            const displayName = item.plex_title || item.show_title;
            const sourceNote = item.in_plex
              ? item.show_setting
                ? 'Show override in Plex'
                : 'Inherited from library default'
              : 'New show — will inherit library default';

            return (
              <div
                key={`${item.rating_key || displayName}-${item.section_key || ''}`}
                className="p-4 rounded-xl bg-slate-950/80 border border-slate-800 space-y-3"
              >
                <div className="flex items-center justify-between gap-2 flex-wrap">
                  <div className="text-sm font-bold text-white">{displayName}</div>
                  <div className="flex items-center gap-1.5 flex-wrap">
                    {item.section_title && (
                      <span className="px-2 py-0.5 rounded bg-slate-800 text-slate-300 border border-slate-700 text-[10px] font-medium">
                        {item.section_title}
                      </span>
                    )}
                    <span className="px-2 py-0.5 rounded bg-slate-800/80 text-slate-400 border border-slate-700/80 text-[10px] font-medium">
                      {item.in_plex ? 'In Plex' : 'Not in Plex yet'}
                    </span>
                  </div>
                </div>

                <div className="grid grid-cols-1 sm:grid-cols-[1fr_auto_1fr] items-stretch gap-2.5">
                  <div className="p-3 rounded-lg bg-slate-900/90 border border-amber-500/30">
                    <div className="text-[10px] uppercase tracking-wider text-slate-400 font-semibold">
                      Current in Plex
                    </div>
                    <div className="text-xs font-semibold text-amber-300 mt-1">
                      {item.effective_label || item.effective_ordering || 'Unknown'}
                    </div>
                    <div className="text-[11px] text-slate-400 mt-0.5">{sourceNote}</div>
                  </div>

                  <div className="hidden sm:flex items-center justify-center text-slate-500">
                    <ArrowRight className="w-4 h-4" />
                  </div>

                  <div className="p-3 rounded-lg bg-slate-900/90 border border-emerald-500/30">
                    <div className="text-[10px] uppercase tracking-wider text-slate-400 font-semibold">
                      AGRM Export Order
                    </div>
                    <div className="text-xs font-semibold text-emerald-300 mt-1">
                      {item.expected_label || 'The Movie Database (Aired)'}
                    </div>
                    <div className="text-[11px] text-slate-400 mt-0.5">
                      Matches canonical SxxExx numbering
                    </div>
                  </div>
                </div>
              </div>
            );
          })}
        </div>

        {/* Footer */}
        <div className="flex flex-wrap items-center justify-end gap-2.5 px-6 py-4 border-t border-slate-800 bg-slate-950/70 flex-shrink-0">
          <button
            type="button"
            onClick={onClose}
            disabled={isApplying}
            className="px-4 py-2 text-xs font-semibold rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-200 border border-slate-700 transition disabled:opacity-50"
          >
            Cancel
          </button>

          <button
            type="button"
            onClick={onExportAnyway}
            disabled={isApplying}
            className="px-4 py-2 text-xs font-semibold rounded-lg bg-slate-800 hover:bg-slate-700 text-amber-200 border border-amber-500/30 transition disabled:opacity-50"
          >
            Export Anyway
          </button>

          {hasAutoFix && (
            <button
              type="button"
              onClick={handleSwitch}
              disabled={isApplying}
              className="flex items-center space-x-1.5 px-4 py-2 text-xs font-semibold rounded-lg bg-amber-600 hover:bg-amber-500 text-white border border-amber-400/40 shadow-lg shadow-amber-600/20 transition disabled:opacity-60"
            >
              {isApplying ? (
                <Loader2 className="w-3.5 h-3.5 animate-spin" />
              ) : (
                <CheckCheck className="w-3.5 h-3.5" />
              )}
              <span>
                {isApplying
                  ? 'Updating Plex...'
                  : 'Switch Plex to TMDB (Aired) & Export'}
              </span>
            </button>
          )}
        </div>
      </div>
    </div>,
    document.body
  );
}
