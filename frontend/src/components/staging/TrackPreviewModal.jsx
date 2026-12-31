import React, { useEffect, useMemo, useState } from 'react';
import { createPortal } from 'react-dom';
import { X, Play, Loader2, AlertCircle, AlertTriangle, Check, CheckCircle2, Search, Film, Volume2, Subtitles, ListVideo, Clock } from 'lucide-react';
import { formatFileSize } from '../../utils/formatters';
import { formatTrackDuration } from '../../utils/stagingHelpers';

function formatJumpLabel(sec) {
  const s = Math.max(0, Math.floor(sec));
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  const rem = s % 60;
  if (h > 0) {
    return `${h}:${String(m).padStart(2, '0')}:${String(rem).padStart(2, '0')}`;
  }
  return `${m}:${String(rem).padStart(2, '0')}`;
}

export default function TrackPreviewModal({ track, initialStartSec = 0, onFramesCheckedChange, onClose }) {
  const [mediaInfo, setMediaInfo] = useState(null);
  const [isInfoLoading, setIsInfoLoading] = useState(true);
  const [infoError, setInfoError] = useState(null);
  const [startSec, setStartSec] = useState(Math.max(0, Math.floor(initialStartSec || 0)));
  const [audioIndex, setAudioIndex] = useState(0);
  const [isVideoBuffering, setIsVideoBuffering] = useState(true);
  const [videoError, setVideoError] = useState(null);
  const [isScanningAnomalies, setIsScanningAnomalies] = useState(false);
  const [framesChecked, setFramesChecked] = useState(Boolean(track.frames_checked));
  const [isUpdatingChecked, setIsUpdatingChecked] = useState(false);

  useEffect(() => {
    setStartSec(Math.max(0, Math.floor(initialStartSec || 0)));
    setAudioIndex(0);
    setMediaInfo(null);
    setInfoError(null);
    setVideoError(null);
    setFramesChecked(Boolean(track.frames_checked));
    setIsInfoLoading(true);
    setIsVideoBuffering(true);

    let active = true;
    const controller = new AbortController();
    fetch(`/api/staging/${track.id}/media-info`, { signal: controller.signal })
      .then(async res => {
        if (!res.ok) {
          const err = await res.json().catch(() => ({ detail: res.statusText }));
          throw new Error(err.detail || 'Failed to load stream info');
        }
        return res.json();
      })
      .then(data => {
        if (!active) return;
        setMediaInfo(data);
        if (typeof data.frames_checked === 'boolean') {
          setFramesChecked(data.frames_checked);
        }
        setIsInfoLoading(false);
      })
      .catch(err => {
        if (!active || err?.name === 'AbortError') return;
        setInfoError(err.message || 'Failed to load stream info');
        setIsInfoLoading(false);
      });

    return () => {
      active = false;
      controller.abort();
    };
  }, [track.id, initialStartSec]);

  useEffect(() => {
    const onKeyDown = (e) => {
      if (e.key === 'Escape') onClose();
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [onClose]);

  const durationSeconds = Number(mediaInfo?.duration_seconds || track.duration_seconds || 0);

  const quickJumps = useMemo(() => {
    const candidates = [
      { label: '0:00 Start', sec: 0 },
      { label: '2:00 Intro', sec: 120 },
      { label: '10:00', sec: 600 },
      durationSeconds >= 1200 ? { label: '25%', sec: Math.floor(durationSeconds * 0.25) } : null,
      durationSeconds >= 600 ? { label: '50% Mid', sec: Math.floor(durationSeconds * 0.50) } : null,
      durationSeconds >= 1200 ? { label: '80% Late', sec: Math.floor(durationSeconds * 0.80) } : null,
    ].filter(Boolean);

    const seen = new Set();
    return candidates.filter(item => {
      if (durationSeconds > 15 && item.sec >= durationSeconds - 10) return false;
      if (seen.has(item.sec)) return false;
      seen.add(item.sec);
      return true;
    });
  }, [durationSeconds]);

  const previewUrl = `/api/staging/${track.id}/preview?start=${Math.max(0, Math.floor(startSec))}&duration=25&audio_index=${audioIndex}`;

  const handleSelectSeek = (newStart) => {
    const clamped = Math.max(0, Math.floor(newStart));
    setVideoError(null);
    setIsVideoBuffering(true);
    setStartSec(clamped);
  };

  const handleAudioChange = (idx) => {
    setVideoError(null);
    setIsVideoBuffering(true);
    setAudioIndex(idx);
  };

  const handleScanAnomalies = async () => {
    if (isScanningAnomalies) return;
    setIsScanningAnomalies(true);
    try {
      const res = await fetch(`/api/staging/${track.id}/media-info?scan_anomalies=true`);
      if (res.ok) {
        const data = await res.json();
        setMediaInfo(data);
        if (typeof data.frames_checked === 'boolean') {
          setFramesChecked(data.frames_checked);
        }
      }
    } catch {
      // Leave existing mediaInfo intact if scan request fails
    } finally {
      setIsScanningAnomalies(false);
    }
  };

  const handleToggleFramesChecked = async () => {
    if (isUpdatingChecked) return;
    const nextChecked = !framesChecked;
    setIsUpdatingChecked(true);
    try {
      const res = await fetch(`/api/staging/${track.id}/frames-checked`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ checked: nextChecked }),
      });
      if (res.ok) {
        setFramesChecked(nextChecked);
        setMediaInfo(prev => prev ? { ...prev, frames_checked: nextChecked } : prev);
        onFramesCheckedChange?.(track.id, nextChecked);
      }
    } catch {
      // Keep previous checked state on error
    } finally {
      setIsUpdatingChecked(false);
    }
  };

  const chapters = mediaInfo?.chapters || [];
  const audioStreams = mediaInfo?.audio_streams || [];
  const subtitleStreams = mediaInfo?.subtitle_streams || [];
  const anomalies = mediaInfo?.playback_anomalies || [];
  const anomaliesScanned = Boolean(mediaInfo?.anomalies_scanned);
  const displayRes = mediaInfo?.video_resolution || track.video_resolution;
  const displaySize = formatFileSize(mediaInfo?.file_size_bytes || track.file_size_bytes);
  const displaySource = mediaInfo?.source_file || track.source_file;

  return createPortal(
    <div
      className="fixed inset-0 z-50 bg-black/80 backdrop-blur-sm flex items-center justify-center p-4"
      onClick={onClose}
    >
      <div
        className="w-full max-w-4xl bg-surface-900 border border-slate-700/80 rounded-2xl shadow-2xl overflow-hidden flex flex-col max-h-[92vh]"
        onClick={e => e.stopPropagation()}
      >
        {/* Header */}
        <div className="flex items-center justify-between px-5 py-3.5 bg-slate-900/95 border-b border-slate-800 gap-3">
          <div className="min-w-0">
            <div className="flex items-center space-x-2 flex-wrap gap-y-1">
              <Play className="w-4 h-4 text-sky-400 shrink-0" />
              <h3 className="text-sm font-bold text-white truncate">
                {track.canonical_show || track.disc_label || 'Track Preview'} — Track #{(track.track_index || 0) + 1}
              </h3>
              {displayRes && <span className="pill-neutral">{displayRes}</span>}
              {durationSeconds > 0 && (
                <span className="pill-neutral">{formatTrackDuration(durationSeconds)}</span>
              )}
              {displaySize && <span className="pill-neutral">{displaySize}</span>}
              {displaySource && (
                <span className="pill-neutral font-mono" title="Original disc source playlist / stream">
                  {displaySource}
                </span>
              )}
            </div>
            <p className="text-xs text-slate-400 truncate mt-0.5 font-mono">
              {track.canonical_title || track.raw_filename}
              {track.raw_filename ? ` • ${track.raw_filename}` : ''}
            </p>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="p-1.5 rounded-lg text-slate-400 hover:text-white hover:bg-slate-800 transition shrink-0"
            title="Close preview (Esc)"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        {/* Body */}
        <div className="p-5 overflow-y-auto space-y-4">
          {/* Video Player */}
          <div className="relative bg-black rounded-xl border border-slate-800 overflow-hidden min-h-[240px] flex items-center justify-center">
            {isVideoBuffering && !videoError && (
              <div className="absolute inset-0 z-10 bg-black/70 flex flex-col items-center justify-center text-slate-300 text-xs space-y-2 pointer-events-none">
                <Loader2 className="w-6 h-6 animate-spin text-sky-400" />
                <span>Generating 25s H.264/AAC preview clip from {formatJumpLabel(startSec)}...</span>
              </div>
            )}
            {videoError ? (
              <div className="p-8 text-center space-y-2 text-rose-300 text-xs">
                <AlertCircle className="w-6 h-6 mx-auto text-rose-400" />
                <p>{videoError}</p>
              </div>
            ) : (
              <video
                key={previewUrl}
                controls
                autoPlay
                playsInline
                preload="auto"
                className="w-full max-h-[380px] bg-black"
                src={previewUrl}
                onLoadedData={() => setIsVideoBuffering(false)}
                onCanPlay={() => setIsVideoBuffering(false)}
                onError={() => {
                  setIsVideoBuffering(false);
                  setVideoError('Could not play preview snippet for this timestamp or audio stream.');
                }}
              />
            )}
          </div>

          {/* Seek & Audio Controls */}
          <div className="flex flex-wrap items-center justify-between gap-3 bg-slate-950/70 border border-slate-800/80 rounded-xl px-3.5 py-2.5">
            <div className="flex items-center flex-wrap gap-1.5">
              <span className="text-[11px] font-semibold text-slate-400 mr-1 flex items-center space-x-1">
                <Clock className="w-3.5 h-3.5" />
                <span>Jump to:</span>
              </span>
              {quickJumps.map(jump => {
                const isActive = Math.floor(startSec) === jump.sec;
                return (
                  <button
                    key={jump.sec}
                    type="button"
                    onClick={() => handleSelectSeek(jump.sec)}
                    className={`px-2 py-1 text-[11px] font-mono rounded-md border transition ${
                      isActive
                        ? 'bg-sky-600/30 border-sky-500 text-sky-200 font-semibold'
                        : 'bg-slate-900 border-slate-700 text-slate-300 hover:text-white hover:border-slate-500'
                    }`}
                  >
                    {jump.label}
                  </button>
                );
              })}
            </div>

            <div className="flex items-center space-x-2 flex-wrap gap-y-1.5">
              {!isInfoLoading && !anomaliesScanned && (
                <button
                  type="button"
                  onClick={handleScanAnomalies}
                  disabled={isScanningAnomalies}
                  className="inline-flex items-center space-x-1 px-2.5 py-1 text-[11px] font-medium rounded-md border border-slate-700 bg-slate-900 text-slate-300 hover:text-white hover:border-slate-500 transition disabled:opacity-60"
                  title="Scan video packet timestamps for dropped-frame gaps (<1s)"
                >
                  {isScanningAnomalies ? (
                    <Loader2 className="w-3 h-3 animate-spin text-sky-400" />
                  ) : (
                    <Search className="w-3 h-3 text-slate-400" />
                  )}
                  <span>{isScanningAnomalies ? 'Scanning...' : 'Scan for Glitches'}</span>
                </button>
              )}
              {!isInfoLoading && anomaliesScanned && anomalies.length === 0 && (
                <span
                  className="inline-flex items-center space-x-1 px-2 py-1 text-[11px] font-medium rounded-md bg-emerald-500/10 border border-emerald-500/30 text-emerald-300"
                  title="Packet timestamp scan found no dropped-frame gaps"
                >
                  <CheckCircle2 className="w-3 h-3 shrink-0" />
                  <span>No dropped frames detected</span>
                </span>
              )}
              {audioStreams.length > 0 && (
                <div className="flex items-center space-x-2">
                  <span className="text-[11px] font-semibold text-slate-400 flex items-center space-x-1">
                    <Volume2 className="w-3.5 h-3.5" />
                    <span>Audio:</span>
                  </span>
                  <select
                    value={audioIndex}
                    onChange={e => handleAudioChange(parseInt(e.target.value, 10) || 0)}
                    className="bg-slate-900 border border-slate-700 rounded-md px-2 py-1 text-xs text-slate-200 focus:outline-none focus:border-sky-500"
                  >
                    {audioStreams.map(a => (
                      <option key={a.audio_index} value={a.audio_index}>
                        #{a.audio_index + 1}: {a.label || a.summary}
                      </option>
                    ))}
                  </select>
                </div>
              )}
            </div>
          </div>

          {/* Potential Bad Spots (Dropped Frames / Salvage Read Errors) */}
          {anomalies.length > 0 && (
            <div className={`${framesChecked ? 'bg-emerald-500/10 border-emerald-500/35' : 'bg-orange-500/10 border-orange-500/40'} border rounded-xl px-3.5 py-2.5 space-y-2`}>
              <div className="flex items-center justify-between flex-wrap gap-2">
                <div className="flex items-center space-x-2 flex-wrap gap-y-1">
                  <span className={`text-xs font-semibold flex items-center space-x-1.5 ${framesChecked ? 'text-emerald-300' : 'text-orange-300'}`}>
                    {framesChecked ? (
                      <CheckCircle2 className="w-3.5 h-3.5 shrink-0" />
                    ) : (
                      <AlertTriangle className="w-3.5 h-3.5 shrink-0" />
                    )}
                    <span>Potential Bad Spots ({anomalies.length})</span>
                  </span>
                  <span className={`text-[11px] ${framesChecked ? 'text-emerald-200/75' : 'text-orange-200/75'}`}>
                    Click a spot to jump 4s before it and check playback
                  </span>
                </div>
                <button
                  type="button"
                  onClick={handleToggleFramesChecked}
                  disabled={isUpdatingChecked}
                  className={`inline-flex items-center space-x-1.5 px-2.5 py-1 text-[11px] font-semibold rounded-md border transition disabled:opacity-60 ${
                    framesChecked
                      ? 'bg-emerald-600/25 border-emerald-500/50 text-emerald-100 hover:bg-emerald-600/35'
                      : 'bg-slate-900/90 border-orange-500/45 text-orange-200 hover:bg-orange-500/20 hover:border-orange-400'
                  }`}
                >
                  {isUpdatingChecked ? (
                    <Loader2 className="w-3 h-3 animate-spin" />
                  ) : (
                    <Check className="w-3 h-3 shrink-0" />
                  )}
                  <span>{framesChecked ? 'Frames Checked' : 'Mark Checked'}</span>
                </button>
              </div>
              <div className="flex flex-wrap gap-1.5">
                {anomalies.map((spot, idx) => {
                  const isActive = Math.floor(startSec) === Math.floor(spot.seek_sec);
                  const droppedSec = Number(spot.duration_dropped_sec || 0);
                  const summary = spot.source === 'read_error'
                    ? `${spot.count} read error${spot.count === 1 ? '' : 's'}`
                    : `${spot.count} drop${spot.count === 1 ? '' : 's'}${droppedSec > 0 ? ` (~${droppedSec.toFixed(1)}s)` : ''}`;
                  return (
                    <button
                      key={`${spot.timestamp_sec}-${idx}`}
                      type="button"
                      onClick={() => handleSelectSeek(spot.seek_sec)}
                      title={spot.detail || summary}
                      className={`inline-flex items-center space-x-1.5 px-2.5 py-1 text-[11px] font-mono rounded-md border transition ${
                        isActive
                          ? 'bg-orange-500/30 border-orange-400 text-orange-100 font-semibold'
                          : 'bg-slate-950/70 border-orange-500/40 text-orange-200 hover:bg-orange-500/20 hover:border-orange-400'
                      }`}
                    >
                      <AlertTriangle className="w-3 h-3 shrink-0 text-orange-400" />
                      <span>{spot.timestamp_label}</span>
                      <span className="text-orange-200/80">• {summary}</span>
                    </button>
                  );
                })}
              </div>
            </div>
          )}

          {/* Stream & Chapter Breakdown */}
          {isInfoLoading ? (
            <div className="flex items-center justify-center py-6 text-xs text-slate-400 space-x-2">
              <Loader2 className="w-4 h-4 animate-spin" />
              <span>Inspecting MKV chapters and audio/subtitle streams...</span>
            </div>
          ) : infoError ? (
            <div className="text-xs text-rose-300 bg-rose-500/10 border border-rose-500/30 rounded-lg px-3 py-2">
              {infoError}
            </div>
          ) : (
            <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
              {/* Chapters */}
              <div className="bg-slate-950/60 border border-slate-800 rounded-xl p-3 space-y-2">
                <div className="flex items-center justify-between">
                  <span className="text-xs font-semibold text-slate-200 flex items-center space-x-1.5">
                    <ListVideo className="w-3.5 h-3.5 text-sky-400" />
                    <span>Chapters ({chapters.length})</span>
                  </span>
                  {chapters.length === 0 ? (
                    <span className="pill-amber">0 Chapters</span>
                  ) : (
                    <span className="text-[11px] text-slate-400">Click any chapter to preview</span>
                  )}
                </div>
                {chapters.length === 0 ? (
                  <p className="text-xs text-amber-300/90 leading-relaxed">
                    No chapter markers in this track. On Blu-ray discs, 0-chapter files equal in length to another track are usually raw .m2ts stream duplicates.
                  </p>
                ) : (
                  <div className="max-h-44 overflow-y-auto space-y-1 pr-1">
                    {chapters.map(ch => (
                      <button
                        key={ch.index}
                        type="button"
                        onClick={() => handleSelectSeek(ch.start_seconds)}
                        className={`w-full text-left px-2.5 py-1.5 rounded-lg text-[11px] font-mono flex items-center justify-between transition border ${
                          Math.floor(startSec) === Math.floor(ch.start_seconds)
                            ? 'bg-sky-500/20 border-sky-500/50 text-sky-200'
                            : 'bg-slate-900/70 border-slate-800 text-slate-300 hover:bg-slate-800 hover:text-white'
                        }`}
                      >
                        <span className="truncate pr-2">
                          Ch {ch.index}: {ch.title || `Chapter ${ch.index}`}
                        </span>
                        <span className="text-slate-400 shrink-0">
                          {ch.start_time} ({ch.duration_display})
                        </span>
                      </button>
                    ))}
                  </div>
                )}
              </div>

              {/* Streams */}
              <div className="bg-slate-950/60 border border-slate-800 rounded-xl p-3 space-y-3">
                <div className="space-y-1.5">
                  <span className="text-xs font-semibold text-slate-200 flex items-center space-x-1.5">
                    <Film className="w-3.5 h-3.5 text-slate-400" />
                    <span>Video & Audio Streams</span>
                  </span>
                  <div className="text-[11px] font-mono text-slate-300 bg-slate-900/70 border border-slate-800 rounded-lg px-2.5 py-1.5">
                    Video: {displayRes || 'Unknown'} {mediaInfo?.video_codec ? `(${mediaInfo.video_codec.toUpperCase()})` : ''}
                  </div>
                  <div className="max-h-24 overflow-y-auto space-y-1 pr-1">
                    {audioStreams.map(a => (
                      <div
                        key={a.audio_index}
                        className="text-[11px] font-mono text-slate-300 bg-slate-900/70 border border-slate-800 rounded-lg px-2.5 py-1 flex items-center justify-between"
                      >
                        <span className="truncate">#{a.audio_index + 1}: {a.label || a.summary}</span>
                        {a.channel_layout && (
                          <span className="text-slate-500 ml-2 shrink-0">{a.channel_layout}</span>
                        )}
                      </div>
                    ))}
                  </div>
                </div>

                <div className="space-y-1">
                  <span className="text-xs font-semibold text-slate-200 flex items-center space-x-1.5">
                    <Subtitles className="w-3.5 h-3.5 text-slate-400" />
                    <span>Subtitles ({subtitleStreams.length})</span>
                  </span>
                  {subtitleStreams.length === 0 ? (
                    <p className="text-[11px] text-slate-500">No subtitle streams embedded.</p>
                  ) : (
                    <div className="flex flex-wrap gap-1.5">
                      {subtitleStreams.map(s => (
                        <span key={s.sub_index} className="pill-neutral font-mono">
                          #{(s.sub_index || 0) + 1} {(s.language || 'und').toUpperCase()} ({(s.codec || 'sub').toUpperCase()})
                        </span>
                      ))}
                    </div>
                  )}
                </div>
              </div>
            </div>
          )}
        </div>
      </div>
    </div>,
    document.body
  );
}
