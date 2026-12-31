import React from 'react';
import { createPortal } from 'react-dom';
import { Check, CheckCheck, Folder, X, AlertTriangle } from 'lucide-react';
import { formatDestinationPreview, isPlaceholderTitle } from '../../utils/stagingHelpers';

export default function ApproveConfirmModal({ modal, onClose, onConfirm }) {
  if (!modal) return null;

  const modalType = modal.type;
  const previewItems = modalType === 'track'
    ? [{
        id: modal.track.id,
        dest: modal.destPreview,
        title: modal.payload?.episode_title ?? modal.track.canonical_title,
      }]
    : (modal.tracks || []).map(t => ({
        id: t.id,
        dest: formatDestinationPreview(t),
        title: t.canonical_title,
      }));

  const placeholderCount = previewItems.filter(item => isPlaceholderTitle(item.title)).length;
  const destCounts = previewItems.reduce((acc, item) => {
    if (item.dest) {
      acc[item.dest] = (acc[item.dest] || 0) + 1;
    }
    return acc;
  }, {});
  const duplicateDestCount = previewItems.filter(item => item.dest && destCounts[item.dest] > 1).length;
  const hasWarnings = placeholderCount > 0 || duplicateDestCount > 0;

  const heading = modalType === 'all'
    ? 'Confirm Approve All'
    : modalType === 'season'
    ? `Confirm Approve Season ${modal.season}`
    : modalType === 'disc'
    ? 'Confirm Approve Disc'
    : 'Confirm Approve Track';

  const subtitle = modalType === 'all'
    ? `Move all ${previewItems.length} staged ${previewItems.length === 1 ? 'track' : 'tracks'} across ${modal.discCount} ${modal.discCount === 1 ? 'disc' : 'discs'} into the Plex library.`
    : modalType === 'season'
    ? `Move ${previewItems.length} staged ${previewItems.length === 1 ? 'track' : 'tracks'} for ${modal.showTitle} • Season ${modal.season} into the Plex library.`
    : modalType === 'disc'
    ? `Move ${previewItems.length} staged ${previewItems.length === 1 ? 'track' : 'tracks'} from ${modal.rawLabel} (${modal.show}) into the Plex library.`
    : 'Move this track into the Plex library.';

  const confirmLabel = modalType === 'all'
    ? `Confirm & Export All (${previewItems.length})`
    : modalType === 'season'
    ? `Confirm & Export Season (${previewItems.length})`
    : modalType === 'disc'
    ? `Confirm & Export Disc (${previewItems.length})`
    : 'Confirm & Export';

  return createPortal(
    <div className="fixed inset-0 bg-black/80 backdrop-blur-sm z-50 flex items-center justify-center p-3 md:p-6 animate-in fade-in duration-150">
      <div className="bg-surface-900 border border-slate-800 rounded-2xl w-full max-w-2xl max-h-[85vh] flex flex-col shadow-2xl overflow-hidden">
        <div className="flex items-center justify-between px-6 py-4 border-b border-slate-800 bg-surface-950/70 flex-shrink-0">
          <div className="flex items-center space-x-3">
            <div className={`p-2.5 rounded-xl border shrink-0 ${
              hasWarnings
                ? 'bg-amber-500/10 border-amber-500/30 text-amber-400'
                : 'bg-emerald-500/10 border-emerald-500/30 text-emerald-400'
            }`}>
              {modalType === 'all' || modalType === 'season' ? <CheckCheck className="w-5 h-5" /> : <Check className="w-5 h-5" />}
            </div>
            <div>
              <h3 className="text-base font-bold text-white tracking-wide">{heading}</h3>
              <p className="text-xs text-slate-400 mt-0.5">{subtitle}</p>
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

        <div className="p-5 space-y-4 overflow-y-auto">
          {duplicateDestCount > 0 && (
            <div className="flex items-start space-x-3 p-3.5 rounded-xl bg-yellow-500/10 border border-yellow-500/35 text-yellow-200">
              <AlertTriangle className="w-5 h-5 text-yellow-400 shrink-0 mt-0.5" />
              <div className="text-xs space-y-1">
                <p className="font-semibold text-yellow-300">
                  {duplicateDestCount} tracks resolve to duplicate destination paths
                </p>
                <p className="text-yellow-200/80">
                  Exporting multiple tracks to the same destination path will overwrite the earlier file in Plex. Use &quot;Keep This&quot; or Discard the unwanted copy first.
                </p>
              </div>
            </div>
          )}

          {placeholderCount > 0 && (
            <div className="flex items-start space-x-3 p-3.5 rounded-xl bg-amber-500/10 border border-amber-500/30 text-amber-200">
              <AlertTriangle className="w-5 h-5 text-amber-400 shrink-0 mt-0.5" />
              <div className="text-xs space-y-1">
                <p className="font-semibold text-amber-300">
                  {placeholderCount} {placeholderCount === 1 ? 'track still has a generic placeholder title' : 'tracks still have generic placeholder titles'}
                </p>
                <p className="text-amber-200/80">
                  Some tracks still use default names like &quot;Episode 1&quot;. If you have not run AI Match or Catalog Match yet, exporting now will name those files with placeholder titles.
                </p>
              </div>
            </div>
          )}

          <div>
            <div className="text-xs font-semibold text-slate-300 mb-2 flex items-center space-x-1.5">
              <Folder className="w-3.5 h-3.5 text-slate-400" />
              <span>Destination Library Paths ({previewItems.length})</span>
            </div>
            <div className="max-h-56 overflow-y-auto bg-slate-950/80 border border-slate-800 rounded-xl divide-y divide-slate-800/70">
              {previewItems.map((item, idx) => (
                <div key={item.id || idx} className="px-3 py-2 text-[11px] font-mono text-slate-300 flex items-center justify-between gap-2">
                  <span className="truncate" title={item.dest}>{item.dest}</span>
                  <div className="flex items-center space-x-1.5 shrink-0">
                    {item.dest && destCounts[item.dest] > 1 && (
                      <span className="px-1.5 py-0.5 rounded bg-yellow-500/15 text-yellow-300 border border-yellow-500/40 text-[10px]">
                        Duplicate
                      </span>
                    )}
                    {isPlaceholderTitle(item.title) && (
                      <span className="px-1.5 py-0.5 rounded bg-amber-500/15 text-amber-300 border border-amber-500/30 text-[10px]">
                        Placeholder
                      </span>
                    )}
                  </div>
                </div>
              ))}
            </div>
          </div>
        </div>

        <div className="flex items-center justify-end space-x-2.5 px-6 py-4 border-t border-slate-800 bg-surface-950/70 flex-shrink-0">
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
            className="flex items-center space-x-1.5 px-4 py-2 text-xs font-semibold rounded-lg bg-emerald-600 hover:bg-emerald-500 text-white border border-emerald-400/30 shadow-lg shadow-emerald-600/20 transition"
          >
            <Check className="w-3.5 h-3.5" />
            <span>{confirmLabel}</span>
          </button>
        </div>
      </div>
    </div>,
    document.body
  );
}
