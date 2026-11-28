import React, { useEffect, useState } from 'react';
import { createPortal } from 'react-dom';
import { AlertTriangle, Ban, CheckCircle2, Clock, Film, Loader2, X } from 'lucide-react';
import {
  formatDurationCompact as formatDuration,
  formatEta,
  formatFileSizeShort as formatFileSize,
} from '../utils/formatters';

export default function TranscodeTrackModal({ trackInfo, onClose, onConfirmIgnore }) {
  const [reason, setReason] = useState('');
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [error, setError] = useState(null);

  useEffect(() => {
    setReason('');
    setError(null);
    setIsSubmitting(false);
  }, [trackInfo?.trackId]);

  useEffect(() => {
    if (!trackInfo) return undefined;
    const handleKeyDown = (e) => {
      if (e.key === 'Escape' && !isSubmitting) {
        onClose();
      }
    };
    window.addEventListener('keydown', handleKeyDown);
    return () => window.removeEventListener('keydown', handleKeyDown);
  }, [trackInfo, isSubmitting, onClose]);

  if (!trackInfo) return null;

  const {
    jobId,
    trackId,
    discLabel,
    discFormatClass,
    trackNum,
    totalTracks,
    rawFilename,
    canonicalTitle,
    reasoning,
    durSec,
    resLabel,
    sizeBytes,
    workSharePct,
    trackPct,
    trackEtaSeconds,
    isTrackActive,
    isRemoteTrack,
    isIgnored,
    isTrackDone,
    isExported,
    isLikelyPlayAll,
    medianOtherDurSec,
  } = trackInfo;

  const statusBadge = isIgnored
    ? {
        label: 'Ignored',
        classes: 'bg-slate-800 text-slate-300 border-slate-700',
      }
    : isTrackActive
    ? {
        label: isRemoteTrack ? 'Remote Encoding' : 'Encoding',
        classes: 'bg-emerald-500/15 text-emerald-300 border-emerald-500/30',
      }
    : isExported
    ? {
        label: 'Exported',
        classes: 'bg-emerald-500/15 text-emerald-300 border-emerald-500/30',
      }
    : isTrackDone
    ? {
        label: 'Complete',
        classes: 'bg-emerald-500/15 text-emerald-300 border-emerald-500/30',
      }
    : {
        label: 'Queued',
        classes: 'bg-amber-500/15 text-amber-300 border-amber-500/30',
      };

  const etaDisplay = isTrackActive
    ? trackEtaSeconds > 0
      ? formatEta(trackEtaSeconds, { prefix: '', emptyLabel: 'Calculating...' })
      : 'Calculating...'
    : null;

  const handleConfirm = async () => {
    if (!onConfirmIgnore || isSubmitting || isIgnored || isExported) return;
    setIsSubmitting(true);
    setError(null);
    const trimmedReason = reason.trim();
    const effectiveReason = trimmedReason || (
      isLikelyPlayAll
        ? 'Manually ignored suspected Play-All / marathon compilation from Transcoding Queue'
        : 'Manually ignored from Transcoding Queue'
    );
    try {
      await onConfirmIgnore(trackId, jobId, effectiveReason);
      onClose();
    } catch (err) {
      setError(err?.message || 'Failed to ignore track.');
      setIsSubmitting(false);
    }
  };

  const actionLabel = isTrackActive
    ? 'Cancel Encode & Ignore'
    : isTrackDone
    ? 'Ignore & Remove Track'
    : 'Ignore & Skip Track';

  return createPortal(
    <div
      className="fixed inset-0 bg-black/80 backdrop-blur-sm z-50 flex items-center justify-center p-3 md:p-6 animate-in fade-in duration-150"
      onClick={() => {
        if (!isSubmitting) onClose();
      }}
    >
      <div
        className="bg-surface-900 border border-slate-800 rounded-2xl w-full max-w-xl max-h-[85vh] flex flex-col shadow-2xl overflow-hidden"
        onClick={(e) => e.stopPropagation()}
      >
        {/* Header */}
        <div className="flex items-center justify-between px-6 py-4 border-b border-slate-800 bg-surface-950/70 flex-shrink-0 gap-3">
          <div className="flex items-center space-x-3 min-w-0">
            <div className={`p-2.5 rounded-xl border shrink-0 ${
              isLikelyPlayAll && !isIgnored
                ? 'bg-amber-500/10 border-amber-500/30 text-amber-400'
                : 'bg-slate-800/80 border-slate-700 text-slate-300'
            }`}>
              <Film className="w-5 h-5" />
            </div>
            <div className="min-w-0">
              <div className="flex items-center space-x-2 flex-wrap gap-y-1">
                <span className={`px-2 py-0.5 text-[11px] font-bold font-mono rounded-md border truncate ${discFormatClass}`}>
                  {discLabel || 'DISC'}
                </span>
                <span className="text-sm font-bold text-white">
                  Track {trackNum} of {totalTracks}
                </span>
                <span className={`px-2 py-0.5 text-[11px] font-mono font-semibold rounded-full border ${statusBadge.classes}`}>
                  {statusBadge.label}
                </span>
              </div>
              <p className="text-xs text-slate-400 font-mono truncate mt-1" title={rawFilename || trackId}>
                {rawFilename || trackId}
              </p>
            </div>
          </div>
          <button
            type="button"
            onClick={() => !isSubmitting && onClose()}
            disabled={isSubmitting}
            className="p-1.5 text-slate-400 hover:text-white rounded-lg hover:bg-slate-800 transition disabled:opacity-50"
            title="Close"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        {/* Body */}
        <div className="p-5 space-y-4 overflow-y-auto">
          {isLikelyPlayAll && !isIgnored && (
            <div className="flex items-start space-x-3 p-3.5 rounded-xl bg-amber-500/10 border border-amber-500/30 text-amber-200">
              <AlertTriangle className="w-5 h-5 text-amber-400 shrink-0 mt-0.5" />
              <div className="text-xs space-y-1">
                <p className="font-semibold text-amber-300">
                  Likely Play-All / Marathon Compilation Track
                </p>
                <p className="text-amber-200/85">
                  This track runs{' '}
                  <span className="font-mono font-semibold text-amber-200">{formatDuration(durSec)}</span>
                  {medianOtherDurSec > 0 && (
                    <>
                      {' '}(vs. typical track duration{' '}
                      <span className="font-mono font-semibold text-amber-200">{formatDuration(medianOtherDurSec)}</span>)
                    </>
                  )}
                  {workSharePct > 0 && (
                    <>
                      {' '}and accounts for{' '}
                      <span className="font-mono font-semibold text-amber-200">{workSharePct}%</span> of this disc&apos;s encode workload
                    </>
                  )}
                  . Ignoring it skips redundant encoding and clears it from queue ETA.
                </p>
              </div>
            </div>
          )}

          {/* Metadata Grid */}
          <div className="grid grid-cols-2 sm:grid-cols-3 gap-2.5 text-xs">
            <div className="bg-surface-950/70 border border-slate-800/80 rounded-xl px-3 py-2.5">
              <div className="text-[10px] uppercase tracking-wider text-slate-500 font-semibold">Duration</div>
              <div className="font-mono font-semibold text-slate-200 mt-0.5">
                {durSec > 0 ? formatDuration(durSec) : 'Unknown'}
              </div>
            </div>
            <div className="bg-surface-950/70 border border-slate-800/80 rounded-xl px-3 py-2.5">
              <div className="text-[10px] uppercase tracking-wider text-slate-500 font-semibold">Resolution</div>
              <div className="font-mono font-semibold text-slate-200 mt-0.5">
                {resLabel || 'Pending'}
              </div>
            </div>
            <div className="bg-surface-950/70 border border-slate-800/80 rounded-xl px-3 py-2.5">
              <div className="text-[10px] uppercase tracking-wider text-slate-500 font-semibold">Raw Size</div>
              <div className="font-mono font-semibold text-slate-200 mt-0.5">
                {sizeBytes > 0 ? formatFileSize(sizeBytes) : '—'}
              </div>
            </div>
            <div className="bg-surface-950/70 border border-slate-800/80 rounded-xl px-3 py-2.5">
              <div className="text-[10px] uppercase tracking-wider text-slate-500 font-semibold">Disc Workload</div>
              <div className="font-mono font-semibold text-slate-200 mt-0.5">
                {!isIgnored && workSharePct > 0 ? `${workSharePct}%` : 'Excluded'}
              </div>
            </div>
            <div className="bg-surface-950/70 border border-slate-800/80 rounded-xl px-3 py-2.5 col-span-2">
              <div className="text-[10px] uppercase tracking-wider text-slate-500 font-semibold flex items-center space-x-1">
                <Clock className="w-3 h-3" />
                <span>Transcode Progress</span>
              </div>
              <div className="font-mono font-semibold text-slate-200 mt-0.5">
                {isIgnored
                  ? 'Ignored — skipped from transcoding'
                  : isTrackActive
                  ? `${Math.round(trackPct)}% • ETA: ${etaDisplay}`
                  : isTrackDone
                  ? '100% Complete'
                  : '0% (Queued)'}
              </div>
            </div>
          </div>

          {(canonicalTitle || reasoning) && (
            <div className="bg-surface-950/60 border border-slate-800/80 rounded-xl p-3 text-xs space-y-1">
              {canonicalTitle && (
                <div className="text-slate-200 font-semibold">{canonicalTitle}</div>
              )}
              {reasoning && (
                <div className="text-slate-400 leading-relaxed">{reasoning}</div>
              )}
            </div>
          )}

          {isIgnored ? (
            <div className="flex items-start space-x-2.5 p-3 rounded-xl bg-slate-800/50 border border-slate-700/70 text-xs text-slate-300">
              <CheckCircle2 className="w-4 h-4 text-slate-400 shrink-0 mt-0.5" />
              <span>This track is already ignored and excluded from transcoding and staging.</span>
            </div>
          ) : isExported ? (
            <div className="flex items-start space-x-2.5 p-3 rounded-xl bg-emerald-500/10 border border-emerald-500/30 text-xs text-emerald-200">
              <CheckCircle2 className="w-4 h-4 text-emerald-400 shrink-0 mt-0.5" />
              <span>This track has already been exported to the Plex library and cannot be ignored from the queue.</span>
            </div>
          ) : (
            <>
              <div className="space-y-1.5">
                <label className="block text-xs font-semibold text-slate-300">
                  Ignore Reason <span className="text-slate-500 font-normal">(optional)</span>
                </label>
                <input
                  type="text"
                  value={reason}
                  onChange={(e) => setReason(e.target.value)}
                  disabled={isSubmitting}
                  placeholder={
                    isLikelyPlayAll
                      ? 'Play-All / marathon compilation track'
                      : 'Optional note (e.g. Play-All track, duplicate cut, unwanted extra)'
                  }
                  className="w-full px-3 py-2 rounded-xl bg-surface-950 border border-slate-800 text-xs text-slate-200 placeholder-slate-500 focus:outline-none focus:border-rose-500/50 disabled:opacity-60"
                />
              </div>

              <div className="flex items-start space-x-2.5 p-3 rounded-xl bg-rose-500/10 border border-rose-500/30 text-xs text-rose-200">
                <Ban className="w-4 h-4 text-rose-400 shrink-0 mt-0.5" />
                <span>
                  {isTrackActive
                    ? 'Ignoring this track will immediately cancel its active HandBrake encode, free its encoder slot, mark it ignored, and remove its temporary staging files.'
                    : isTrackDone
                    ? 'Ignoring this track will mark it ignored and delete its transcoded staging files so it does not enter your Plex library.'
                    : 'Ignoring this track will cancel its pending transcode, exclude it from overall progress and ETA, and delete its raw staged file.'}
                </span>
              </div>
            </>
          )}

          {error && (
            <div className="p-3 rounded-xl bg-rose-500/15 border border-rose-500/40 text-xs text-rose-300">
              {error}
            </div>
          )}
        </div>

        {/* Footer */}
        <div className="flex items-center justify-end space-x-2.5 px-6 py-4 border-t border-slate-800 bg-surface-950/70 flex-shrink-0">
          <button
            type="button"
            onClick={onClose}
            disabled={isSubmitting}
            className="px-4 py-2 text-xs font-semibold rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-200 border border-slate-700 transition disabled:opacity-50"
          >
            {isIgnored || isExported ? 'Close' : 'Cancel'}
          </button>
          {!isIgnored && !isExported && onConfirmIgnore && (
            <button
              type="button"
              onClick={handleConfirm}
              disabled={isSubmitting}
              className="flex items-center space-x-1.5 px-4 py-2 text-xs font-semibold rounded-lg bg-rose-600 hover:bg-rose-500 text-white border border-rose-400/30 shadow-lg shadow-rose-600/20 transition disabled:opacity-60"
            >
              {isSubmitting ? (
                <Loader2 className="w-3.5 h-3.5 animate-spin" />
              ) : (
                <Ban className="w-3.5 h-3.5" />
              )}
              <span>{isSubmitting ? 'Ignoring...' : actionLabel}</span>
            </button>
          )}
        </div>
      </div>
    </div>,
    document.body
  );
}
