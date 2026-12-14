import React, { useEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import {
  X, ListChecks, Loader2, AlertCircle, RotateCcw,
  Play, CheckSquare, Square, Clock, Layers
} from 'lucide-react';
import { getDriveTitlesApi } from '../api/agrmApi';

function formatTitleDuration(seconds) {
  const total = Number(seconds) || 0;
  if (total <= 0) return '0:00';
  const hrs = Math.floor(total / 3600);
  const mins = Math.floor((total % 3600) / 60);
  const secs = total % 60;
  if (hrs > 0) {
    return `${hrs}h ${String(mins).padStart(2, '0')}m`;
  }
  return `${mins}m ${String(secs).padStart(2, '0')}s`;
}

export default function TitleSelectModal({ isOpen, onClose, drive, onStartSelectedRip }) {
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState(null);
  const [scanData, setScanData] = useState(null);
  const [selectedIndices, setSelectedIndices] = useState([]);
  const [isSubmitting, setIsSubmitting] = useState(false);
  const scanAbortRef = useRef(null);

  const scanTitles = async () => {
    if (!drive?.device_path) return;
    if (scanAbortRef.current) {
      scanAbortRef.current.abort();
    }
    const controller = new AbortController();
    scanAbortRef.current = controller;
    setLoading(true);
    setError(null);
    setScanData(null);
    setSelectedIndices([]);
    try {
      const res = await getDriveTitlesApi(drive.device_path, controller.signal);
      const data = await res.json();
      if (!res.ok) {
        throw new Error(data.detail || `Failed to scan disc titles (HTTP ${res.status})`);
      }
      setScanData(data);
    } catch (err) {
      if (err?.name === 'AbortError') return;
      setError(err.message || 'Failed to scan disc titles');
    } finally {
      if (scanAbortRef.current === controller) {
        scanAbortRef.current = null;
        setLoading(false);
      }
    }
  };

  useEffect(() => {
    if (!isOpen || !drive?.device_path) return;
    scanTitles();
    return () => {
      if (scanAbortRef.current) {
        scanAbortRef.current.abort();
        scanAbortRef.current = null;
      }
    };
  }, [isOpen, drive?.device_path]);

  useEffect(() => {
    const handleKeyDown = (e) => {
      if (e.key === 'Escape' && isOpen && !isSubmitting) {
        onClose();
      }
    };
    window.addEventListener('keydown', handleKeyDown);
    return () => window.removeEventListener('keydown', handleKeyDown);
  }, [isOpen, isSubmitting, onClose]);

  if (!isOpen || !drive) return null;

  const titles = scanData?.titles || [];
  const episodeIndices = titles.filter(t => !t.is_play_all).map(t => t.index);
  const missingIndices = titles.filter(t => Boolean(t.is_missing)).map(t => t.index);

  const toggleTitle = (idx) => {
    setSelectedIndices(prev =>
      prev.includes(idx) ? prev.filter(i => i !== idx) : [...prev, idx]
    );
  };

  const handleRipSelected = async () => {
    if (!selectedIndices.length || isSubmitting) return;
    setIsSubmitting(true);
    try {
      const ordered = titles
        .filter(t => selectedIndices.includes(t.index))
        .map(t => t.index);
      if (onStartSelectedRip) {
        await onStartSelectedRip(drive.device_path, true, ordered, scanData?.backend || null);
      }
      onClose();
    } finally {
      setIsSubmitting(false);
    }
  };

  const dtype = (scanData?.disc_type || drive.disc_type || 'DVD').toUpperCase();
  const is4K = dtype.includes('4K') || dtype.includes('UHD');
  const isBd = !is4K && (dtype.includes('BD') || dtype.includes('BLURAY'));

  const modalContent = (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-black/75 backdrop-blur-sm"
      onClick={() => !isSubmitting && onClose()}
    >
      <div
        className="w-full max-w-2xl bg-surface-900 border border-slate-800 rounded-2xl shadow-2xl overflow-hidden flex flex-col max-h-[85vh]"
        onClick={(e) => e.stopPropagation()}
      >
        {/* Header */}
        <div className="px-6 py-4 border-b border-slate-800 flex items-center justify-between bg-surface-950/60">
          <div className="flex items-center space-x-3 min-w-0">
            <div className={`w-9 h-9 rounded-xl flex items-center justify-center border shrink-0 ${
              is4K
                ? 'bg-sky-500/15 text-sky-400 border-sky-500/30'
                : isBd
                ? 'bg-blue-500/15 text-blue-400 border-blue-500/30'
                : 'bg-purple-500/15 text-purple-400 border-purple-500/30'
            }`}>
              <ListChecks className="w-5 h-5" />
            </div>
            <div className="min-w-0">
              <h2 className="text-base font-bold text-white tracking-tight truncate">
                Select Disc Titles to Rip
              </h2>
              <p className="text-xs text-slate-400 font-mono truncate">
                Bay {drive.tray_label || '--'} ({drive.device_path}) • {drive.disc_label || 'Inserted Disc'}
              </p>
            </div>
          </div>

          <button
            type="button"
            onClick={onClose}
            disabled={isSubmitting}
            className="p-2 rounded-xl text-slate-400 hover:text-white hover:bg-slate-800 transition-colors"
            title="Close (Esc)"
          >
            <X className="w-5 h-5" />
          </button>
        </div>

        {/* Body */}
        <div className="p-6 overflow-y-auto custom-scrollbar space-y-4 flex-1">
          {loading ? (
            <div className="py-12 flex flex-col items-center justify-center text-center space-y-3">
              <Loader2 className="w-8 h-8 text-purple-400 animate-spin" />
              <div>
                <p className="text-sm font-semibold text-white">
                  Scanning disc titles...
                </p>
                <p className="text-xs text-slate-400 mt-1">
                  Reading disc table of contents (~15–30 seconds on MakeMKV)...
                </p>
              </div>
            </div>
          ) : error ? (
            <div className="p-4 rounded-xl bg-rose-500/10 border border-rose-500/25 text-rose-300 text-xs flex items-start justify-between gap-3">
              <div className="flex items-start space-x-2.5">
                <AlertCircle className="w-4 h-4 shrink-0 mt-0.5 text-rose-400" />
                <div>
                  <p className="font-semibold text-rose-200">Unable to scan disc titles</p>
                  <p className="mt-1 text-rose-300/90">{error}</p>
                </div>
              </div>
              <button
                type="button"
                onClick={scanTitles}
                className="px-3 py-1.5 rounded-lg bg-rose-600/80 hover:bg-rose-500 text-white font-semibold shrink-0 flex items-center space-x-1 transition"
              >
                <RotateCcw className="w-3.5 h-3.5" />
                <span>Retry</span>
              </button>
            </div>
          ) : titles.length === 0 ? (
            <div className="py-10 text-center text-xs text-slate-400">
              No qualifying titles found on this disc above the minimum length threshold.
            </div>
          ) : (
            <>
              <div className="flex items-center justify-between gap-2 text-xs text-slate-400">
                <span>
                  Found <strong className="text-white">{titles.length}</strong> title(s) via{' '}
                  <span className="font-mono text-slate-300">
                    {scanData?.backend === 'makemkv' ? 'MakeMKV' : 'HandBrake'}
                  </span>
                </span>
                <div className="flex items-center space-x-2">
                  {missingIndices.length > 0 && (
                    <button
                      type="button"
                      onClick={() => setSelectedIndices(missingIndices)}
                      className="px-2.5 py-1 rounded-lg bg-rose-500/15 hover:bg-rose-500/25 text-rose-300 border border-rose-500/35 hover:border-rose-400/60 font-semibold transition"
                      title="Select all titles that appear to be missing from staging and Plex"
                    >
                      Select Missing ({missingIndices.length})
                    </button>
                  )}
                  <button
                    type="button"
                    onClick={() => setSelectedIndices(episodeIndices)}
                    className="px-2.5 py-1 rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-200 border border-slate-700/80 font-medium transition"
                  >
                    Select Episodes ({episodeIndices.length})
                  </button>
                  <button
                    type="button"
                    onClick={() => setSelectedIndices([])}
                    className="px-2.5 py-1 rounded-lg bg-surface-950 hover:bg-slate-800 text-slate-400 hover:text-white border border-slate-800 font-medium transition"
                  >
                    Clear
                  </button>
                </div>
              </div>

              <div className="space-y-2">
                {titles.map((title) => {
                  const isChecked = selectedIndices.includes(title.index);
                  const isMissing = Boolean(title.is_missing);
                  const isOwned = title.rip_status === 'staged' || title.rip_status === 'in_plex';
                  const rowToneClass = isChecked
                    ? 'bg-purple-500/15 border-purple-500/50 text-white'
                    : isMissing
                    ? 'bg-rose-950/15 border-rose-500/35 hover:border-rose-400/60 text-slate-100'
                    : isOwned
                    ? 'bg-surface-950/50 border-slate-800/80 hover:border-slate-700 text-slate-400 opacity-80 hover:opacity-100'
                    : 'bg-surface-950/80 border-slate-800 hover:border-slate-700 text-slate-300';
                  return (
                    <button
                      key={title.index}
                      type="button"
                      onClick={() => toggleTitle(title.index)}
                      className={`w-full text-left px-3.5 py-2.5 rounded-xl border transition flex items-center justify-between gap-3 ${rowToneClass}`}
                    >
                      <div className="flex items-center space-x-3 min-w-0">
                        {isChecked ? (
                          <CheckSquare className="w-4 h-4 text-purple-400 shrink-0" />
                        ) : (
                          <Square className="w-4 h-4 text-slate-500 shrink-0" />
                        )}
                        <div className="min-w-0">
                          <div className="flex items-center space-x-2 flex-wrap gap-y-1">
                            <span className="font-mono font-bold text-xs text-white">
                              Title #{title.index}
                            </span>
                            {title.name && title.name !== `Title ${title.index}` && (
                              <span className="text-xs text-slate-400 truncate max-w-[220px]">
                                {title.name}
                              </span>
                            )}
                            {title.is_play_all && (
                              <span className="px-2 py-0.5 rounded-full text-[10px] font-mono font-semibold bg-amber-500/15 text-amber-300 border border-amber-500/30">
                                Play All
                              </span>
                            )}
                            {(title.source_file || title.filename) && (
                              <span className="px-2 py-0.5 rounded-full text-[10px] font-mono bg-slate-800 text-slate-400 border border-slate-700/70">
                                {title.source_file || title.filename}
                              </span>
                            )}
                            {isMissing && (
                              <span
                                className="px-2 py-0.5 rounded-full text-[10px] font-mono font-semibold bg-rose-500/15 text-rose-300 border border-rose-500/30"
                                title={title.status_reason || 'Missing from staging and Plex'}
                              >
                                Missing
                              </span>
                            )}
                            {title.rip_status === 'staged' && (
                              <span className="px-2 py-0.5 rounded-full text-[10px] font-mono font-semibold bg-emerald-500/15 text-emerald-300 border border-emerald-500/30">
                                Staged
                              </span>
                            )}
                            {title.rip_status === 'in_plex' && (
                              <span className="px-2 py-0.5 rounded-full text-[10px] font-mono font-semibold bg-blue-500/15 text-blue-300 border border-blue-500/30">
                                In Plex
                              </span>
                            )}
                            {title.rip_status === 'in_progress' && (
                              <span className="px-2 py-0.5 rounded-full text-[10px] font-mono font-semibold bg-violet-500/15 text-violet-300 border border-violet-500/30">
                                Queued
                              </span>
                            )}
                            {title.rip_status === 'extra_skipped' && (
                              <span
                                className="px-2 py-0.5 rounded-full text-[10px] font-mono font-semibold bg-slate-800/90 text-slate-400 border border-slate-700/70"
                                title={title.status_reason || 'Skipped bonus extra'}
                              >
                                Extra
                              </span>
                            )}
                          </div>
                          {(title.likely_episode || title.matched_label || (isMissing && title.status_reason)) && (
                            <p className="text-[11px] truncate mt-0.5">
                              {isMissing ? (
                                <>
                                  {title.likely_episode && (
                                    <span className="text-rose-200/90 font-medium">{title.likely_episode}</span>
                                  )}
                                  {title.likely_episode && title.status_reason && (
                                    <span className="text-slate-500 mx-1.5">•</span>
                                  )}
                                  {title.status_reason && (
                                    <span className="text-slate-400">{title.status_reason}</span>
                                  )}
                                </>
                              ) : (
                                <span className="text-slate-400">{title.matched_label}</span>
                              )}
                            </p>
                          )}
                        </div>
                      </div>

                      <div className="flex items-center space-x-3 shrink-0 font-mono text-xs text-slate-300">
                        <span className="inline-flex items-center space-x-1">
                          <Clock className="w-3.5 h-3.5 text-slate-500" />
                          <span>{formatTitleDuration(title.duration_seconds)}</span>
                        </span>
                        {title.chapters !== null && title.chapters !== undefined && (
                          <span className="inline-flex items-center space-x-1 text-slate-400">
                            <Layers className="w-3.5 h-3.5 text-slate-500" />
                            <span>{title.chapters} ch</span>
                          </span>
                        )}
                        {title.size && (
                          <span className="text-slate-400 text-[11px]">{title.size}</span>
                        )}
                      </div>
                    </button>
                  );
                })}
              </div>
            </>
          )}
        </div>

        {/* Footer */}
        <div className="px-6 py-4 border-t border-slate-800 bg-surface-950/60 flex items-center justify-between gap-3">
          <span className="text-xs text-slate-400 font-mono">
            {selectedIndices.length} title(s) selected
          </span>
          <div className="flex items-center space-x-2.5">
            <button
              type="button"
              onClick={onClose}
              disabled={isSubmitting}
              className="px-4 py-2 text-xs font-semibold rounded-lg bg-slate-800 hover:bg-slate-700 text-white transition disabled:opacity-50"
            >
              Cancel
            </button>
            <button
              type="button"
              onClick={handleRipSelected}
              disabled={loading || selectedIndices.length === 0 || isSubmitting}
              className="px-4 py-2 text-xs font-semibold rounded-lg bg-purple-600 hover:bg-purple-500 text-white shadow-lg shadow-purple-600/20 transition flex items-center space-x-1.5 disabled:opacity-40 disabled:cursor-not-allowed"
            >
              {isSubmitting ? (
                <>
                  <Loader2 className="w-3.5 h-3.5 animate-spin" />
                  <span>Starting...</span>
                </>
              ) : (
                <>
                  <Play className="w-3.5 h-3.5 fill-current" />
                  <span>Rip {selectedIndices.length || ''} Selected Title{selectedIndices.length === 1 ? '' : 's'}</span>
                </>
              )}
            </button>
          </div>
        </div>
      </div>
    </div>
  );

  return typeof document !== 'undefined'
    ? createPortal(modalContent, document.body)
    : modalContent;
}
