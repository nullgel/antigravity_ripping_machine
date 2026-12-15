import React, { useEffect, useState } from 'react';
import { createPortal } from 'react-dom';
import {
  AlertTriangle,
  Check,
  CheckCheck,
  CheckSquare,
  Folder,
  Square,
  X,
} from 'lucide-react';
import { formatFileSize } from '../../utils/formatters';

function formatBytesDisplay(bytes) {
  if (bytes === 0) return '0 B';
  return formatFileSize(bytes) || 'Unknown';
}

export default function OverwriteConfirmModal({
  modal,
  onClose,
  onAcceptAll,
  onOverwriteSelected,
  onSkipExisting,
}) {
  const [selectedIds, setSelectedIds] = useState(() => new Set());

  const conflicts = modal?.conflict?.conflicts || [];
  const nonConflictingCount = modal?.conflict?.non_conflicting_count || 0;
  const isSingle = conflicts.length === 1;
  const selectedCount = selectedIds.size;
  const allSelected = conflicts.length > 0 && selectedCount === conflicts.length;

  useEffect(() => {
    setSelectedIds(new Set());
  }, [modal]);

  useEffect(() => {
    if (!modal) return undefined;
    const handleKeyDown = (e) => {
      if (e.key === 'Escape') {
        onClose();
      }
    };
    window.addEventListener('keydown', handleKeyDown);
    return () => window.removeEventListener('keydown', handleKeyDown);
  }, [modal, onClose]);

  if (!modal || conflicts.length === 0) return null;

  const toggleTrack = (trackId) => {
    setSelectedIds((prev) => {
      const next = new Set(prev);
      if (next.has(trackId)) {
        next.delete(trackId);
      } else {
        next.add(trackId);
      }
      return next;
    });
  };

  const toggleAll = () => {
    if (allSelected) {
      setSelectedIds(new Set());
    } else {
      setSelectedIds(new Set(conflicts.map((c) => c.track_id)));
    }
  };

  const heading = isSingle
    ? 'File Already Exists in Plex'
    : `${conflicts.length} Files Already Exist in Plex`;

  const subtitle = isSingle
    ? 'A file with this exact name already exists in your Plex library. Accepting will replace it.'
    : nonConflictingCount > 0
    ? `${nonConflictingCount} other track${nonConflictingCount === 1 ? '' : 's'} have no conflict. Select which existing files to replace, skip existing, or accept all overwrites.`
    : 'Select which existing files to replace, or accept all overwrites.';

  const singleConflict = isSingle ? conflicts[0] : null;

  return createPortal(
    <div
      className="fixed inset-0 z-[100] bg-slate-950/80 backdrop-blur-sm flex items-center justify-center p-3 md:p-6 animate-in fade-in duration-150"
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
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
            className="p-1.5 text-slate-400 hover:text-white rounded-lg hover:bg-slate-800 transition"
            title="Cancel"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        {/* Body */}
        <div className="p-5 space-y-4 overflow-y-auto">
          {isSingle && singleConflict ? (
            <div className="space-y-3">
              <div className="p-4 rounded-xl bg-slate-950/80 border border-slate-800 space-y-3">
                <div className="flex items-start justify-between gap-2">
                  <div className="flex items-start space-x-2 min-w-0">
                    <Folder className="w-4 h-4 text-amber-400 shrink-0 mt-0.5" />
                    <span className="font-mono text-xs text-slate-200 break-all">
                      {singleConflict.destination}
                    </span>
                  </div>
                  {(singleConflict.disc_label || singleConflict.track_index !== null && singleConflict.track_index !== undefined) && (
                    <span className="px-2 py-0.5 rounded bg-slate-800 text-slate-300 border border-slate-700 text-[10px] font-medium shrink-0">
                      {[
                        singleConflict.disc_label,
                        singleConflict.track_index !== null && singleConflict.track_index !== undefined
                          ? `Track #${singleConflict.track_index + 1}`
                          : null,
                      ]
                        .filter(Boolean)
                        .join(' • ')}
                    </span>
                  )}
                </div>

                <div className="grid grid-cols-2 gap-3 pt-2 border-t border-slate-800/80">
                  <div className="p-2.5 rounded-lg bg-slate-900/80 border border-slate-800">
                    <div className="text-[10px] uppercase tracking-wider text-slate-400 font-semibold">
                      Existing in Plex
                    </div>
                    <div className="text-sm font-mono font-semibold text-amber-300 mt-0.5">
                      {formatBytesDisplay(singleConflict.existing_size_bytes)}
                    </div>
                  </div>
                  <div className="p-2.5 rounded-lg bg-slate-900/80 border border-slate-800">
                    <div className="text-[10px] uppercase tracking-wider text-slate-400 font-semibold">
                      New Staged File
                    </div>
                    <div className="text-sm font-mono font-semibold text-emerald-300 mt-0.5">
                      {formatBytesDisplay(singleConflict.new_size_bytes)}
                    </div>
                  </div>
                </div>
              </div>

              {nonConflictingCount > 0 && (
                <p className="text-xs text-slate-400 px-1">
                  {nonConflictingCount} other track{nonConflictingCount === 1 ? '' : 's'} in this batch have no destination conflict and can be exported without overwriting this file.
                </p>
              )}
            </div>
          ) : (
            <div className="space-y-2.5">
              <div className="flex items-center justify-between px-1">
                <span className="text-xs font-medium text-slate-300">
                  {selectedCount} of {conflicts.length} selected for overwrite
                </span>
                <button
                  type="button"
                  onClick={toggleAll}
                  className="text-xs font-semibold text-amber-300 hover:text-amber-200 transition"
                >
                  {allSelected ? 'Clear Selection' : 'Select All'}
                </button>
              </div>

              <div className="max-h-72 overflow-y-auto space-y-1.5 pr-0.5">
                {conflicts.map((conflict) => {
                  const isChecked = selectedIds.has(conflict.track_id);
                  return (
                    <button
                      key={conflict.track_id}
                      type="button"
                      onClick={() => toggleTrack(conflict.track_id)}
                      className={`w-full text-left p-3 rounded-xl border transition flex items-start space-x-3 ${
                        isChecked
                          ? 'bg-amber-500/10 border-amber-500/40'
                          : 'bg-slate-950/80 border-slate-800 hover:border-slate-700'
                      }`}
                    >
                      <div className="mt-0.5 shrink-0">
                        {isChecked ? (
                          <CheckSquare className="w-4 h-4 text-amber-400" />
                        ) : (
                          <Square className="w-4 h-4 text-slate-500" />
                        )}
                      </div>
                      <div className="min-w-0 flex-1 space-y-1">
                        <div className="font-mono text-xs text-slate-200 break-all">
                          {conflict.destination}
                        </div>
                        <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-[11px] text-slate-400">
                          <span>
                            Existing:{' '}
                            <span className="font-mono text-amber-300">
                              {formatBytesDisplay(conflict.existing_size_bytes)}
                            </span>
                          </span>
                          <span>
                            New:{' '}
                            <span className="font-mono text-emerald-300">
                              {formatBytesDisplay(conflict.new_size_bytes)}
                            </span>
                          </span>
                          {conflict.disc_label && (
                            <span className="px-1.5 py-0.5 rounded bg-slate-800 text-slate-300 text-[10px]">
                              {conflict.disc_label}
                            </span>
                          )}
                        </div>
                      </div>
                    </button>
                  );
                })}
              </div>
            </div>
          )}
        </div>

        {/* Footer */}
        <div className="flex flex-wrap items-center justify-end gap-2.5 px-6 py-4 border-t border-slate-800 bg-slate-950/70 flex-shrink-0">
          <button
            type="button"
            onClick={onClose}
            className="px-4 py-2 text-xs font-semibold rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-200 border border-slate-700 transition"
          >
            Cancel
          </button>

          {nonConflictingCount > 0 && selectedCount === 0 && onSkipExisting && (
            <button
              type="button"
              onClick={onSkipExisting}
              className="flex items-center space-x-1.5 px-4 py-2 text-xs font-semibold rounded-lg bg-slate-800 hover:bg-slate-700 text-emerald-300 border border-emerald-500/30 transition"
            >
              <Check className="w-3.5 h-3.5" />
              <span>Skip Existing &amp; Export Others ({nonConflictingCount})</span>
            </button>
          )}

          {!isSingle && selectedCount > 0 && selectedCount < conflicts.length && onOverwriteSelected && (
            <button
              type="button"
              onClick={() => onOverwriteSelected(Array.from(selectedIds))}
              title={
                nonConflictingCount > 0
                  ? `Overwrite ${selectedCount} selected file(s) and export ${nonConflictingCount} non-conflicting track(s)`
                  : `Overwrite ${selectedCount} selected file(s) and skip remaining existing files`
              }
              className="flex items-center space-x-1.5 px-4 py-2 text-xs font-semibold rounded-lg bg-amber-600/90 hover:bg-amber-500 text-white border border-amber-400/30 transition"
            >
              <Check className="w-3.5 h-3.5" />
              <span>
                Overwrite Selected ({selectedCount})
                {nonConflictingCount > 0 ? ` + ${nonConflictingCount} New` : ''}
              </span>
            </button>
          )}

          <button
            type="button"
            onClick={onAcceptAll}
            className="flex items-center space-x-1.5 px-4 py-2 text-xs font-semibold rounded-lg bg-amber-600 hover:bg-amber-500 text-white border border-amber-400/40 shadow-lg shadow-amber-600/20 transition"
          >
            <CheckCheck className="w-3.5 h-3.5" />
            <span>
              {isSingle ? 'Accept Overwrite' : `Accept All Overwrites (${conflicts.length})`}
            </span>
          </button>
        </div>
      </div>
    </div>,
    document.body
  );
}
