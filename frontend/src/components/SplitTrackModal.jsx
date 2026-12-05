import React, { useState, useEffect } from 'react';
import { createPortal } from 'react-dom';
import {
  X, Check, AlertCircle, Loader2, RotateCcw, Plus, Trash2,
  Sparkles, Layers, Clock, Film, AlertTriangle
} from 'lucide-react';
import FilmCutIcon from './icons/FilmCutIcon';

export default function SplitTrackModal({ track: initialTrack, discTracks = [], onClose, onSplitSuccess }) {
  const [activeTrack, setActiveTrack] = useState(initialTrack);
  useEffect(() => {
    if (initialTrack) {
      setActiveTrack(initialTrack);
    }
  }, [initialTrack?.id]);
  const [isLoading, setIsLoading] = useState(true);
  const [loadError, setLoadError] = useState(null);
  const [trackMeta, setTrackMeta] = useState(null);
  const [chapters, setChapters] = useState([]);
  const [preliminarySplits, setPreliminarySplits] = useState([]);
  const [segments, setSegments] = useState([]);
  const [isBoxsetMatched, setIsBoxsetMatched] = useState(false);
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [submitError, setSubmitError] = useState(null);

  // Fetch chapters and initial preliminary guess
  useEffect(() => {
    let isMounted = true;
    const fetchChapters = async () => {
      setIsLoading(true);
      setLoadError(null);
      try {
        const res = await fetch(`/api/staging/${activeTrack.id}/chapters`);
        if (!res.ok) {
          const err = await res.json().catch(() => ({ detail: res.statusText }));
          throw new Error(err.detail || 'Failed to load track chapter information');
        }
        const data = await res.json();
        if (!isMounted) return;

        setTrackMeta(data);
        setChapters(data.chapters || []);
        setPreliminarySplits(data.preliminary_splits || []);
        setSegments(data.preliminary_splits || []);
        setIsBoxsetMatched(Boolean(data.is_boxset_matched));
      } catch (err) {
        if (!isMounted) return;
        setLoadError(err.message || 'Error communicating with backend');
      } finally {
        if (isMounted) setIsLoading(false);
      }
    };

    fetchChapters();
    return () => { isMounted = false; };
  }, [activeTrack.id]);

  // Recalculates timing and duration for a segment given new chapter bounds
  const updateSegmentChapters = (index, startCh, endCh) => {
    if (!chapters || chapters.length === 0) return;

    const startIdx = Math.max(1, Math.min(startCh, chapters.length));
    const endIdx = Math.max(startIdx, Math.min(endCh, chapters.length));

    const startObj = chapters[startIdx - 1];
    const endObj = chapters[endIdx - 1];

    const dur = Math.max(0, endObj.end_seconds - startObj.start_seconds);
    const totalMin = Math.floor(dur / 60);
    const remSec = Math.round(dur % 60);
    const durDisplay = totalMin >= 60
      ? `${Math.floor(totalMin / 60)}h ${totalMin % 60}m`
      : `${totalMin}m ${remSec}s`;

    setSegments(prev => {
      const next = [...prev];
      next[index] = {
        ...next[index],
        start_chapter: startIdx,
        end_chapter: endIdx,
        start_time: startObj.start_time,
        end_time: endObj.end_time,
        duration_seconds: dur,
        duration_display: durDisplay
      };
      return next;
    });
  };

  const handleFieldChange = (index, field, value) => {
    setSegments(prev => {
      const next = [...prev];
      next[index] = {
        ...next[index],
        [field]: value
      };
      return next;
    });
  };

  const handleAddSegment = () => {
    if (!chapters || chapters.length === 0) return;

    // Default new segment to cover remaining chapters or the last chapter
    const lastSeg = segments[segments.length - 1];
    const nextStart = lastSeg ? Math.min(chapters.length, lastSeg.end_chapter + 1) : 1;
    const nextEnd = chapters.length;

    const startObj = chapters[nextStart - 1];
    const endObj = chapters[nextEnd - 1];

    const dur = Math.max(0, endObj.end_seconds - startObj.start_seconds);
    const totalMin = Math.floor(dur / 60);
    const remSec = Math.round(dur % 60);
    const durDisplay = `${totalMin}m ${remSec}s`;

    const lastEp = lastSeg?.canonical_episode || activeTrack.canonical_episode || 1;
    const nextEp = parseInt(lastEp, 10) + 1;

    setSegments(prev => [
      ...prev,
      {
        start_chapter: nextStart,
        end_chapter: nextEnd,
        start_time: startObj.start_time,
        end_time: endObj.end_time,
        duration_seconds: dur,
        duration_display: durDisplay,
        canonical_season: lastSeg?.canonical_season || activeTrack.canonical_season || 1,
        canonical_episode: nextEp,
        canonical_title: `Episode ${nextEp}`,
        second_episode: null,
        second_title: null
      }
    ]);
  };

  const handleRemoveSegment = (index) => {
    if (segments.length <= 1) return;
    setSegments(prev => prev.filter((_, i) => i !== index));
  };

  const handleResetToGuess = () => {
    setSegments([...preliminarySplits]);
  };

  const handleExecuteSplit = async () => {
    if (segments.length === 0) return;
    setIsSubmitting(true);
    setSubmitError(null);

    try {
      const payload = {
        segments: segments.map((s, idx) => ({
          start_chapter: parseInt(s.start_chapter, 10),
          end_chapter: parseInt(s.end_chapter, 10),
          start_time: s.start_time,
          end_time: s.end_time,
          duration_seconds: s.duration_seconds,
          canonical_season: parseInt(s.canonical_season, 10) || 1,
          canonical_episode: parseInt(s.canonical_episode, 10) || (idx + 1),
          canonical_title: s.canonical_title?.trim() || `Episode ${idx + 1}`,
          second_episode: s.second_episode ? parseInt(s.second_episode, 10) : null,
          second_title: s.second_title?.trim() || null
        }))
      };

      const res = await fetch(`/api/staging/${activeTrack.id}/split`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload)
      });

      if (!res.ok) {
        const err = await res.json().catch(() => ({ detail: res.statusText }));
        throw new Error(err.detail || 'Lossless stream splitting failed');
      }

      const result = await res.json();
      if (onSplitSuccess) {
        onSplitSuccess(result);
      }
      onClose();
    } catch (err) {
      setSubmitError(err.message || 'An error occurred during splitting');
      setIsSubmitting(false);
    }
  };

  // Check for chapter coverage / gaps
  const coveredChapters = new Set();
  segments.forEach(s => {
    for (let i = s.start_chapter; i <= s.end_chapter; i++) {
      coveredChapters.add(i);
    }
  });
  const hasUncoveredChapters = chapters.length > 0 && coveredChapters.size < chapters.length;

  const modalContent = (
    <div className="fixed inset-0 z-50 flex items-center justify-center p-3 sm:p-5 bg-black/85 backdrop-blur-md animate-fade-in">
      <div
        className="bg-surface-900 border border-slate-800 rounded-2xl w-full max-w-4xl shadow-2xl flex flex-col max-h-[92vh] overflow-hidden"
        onClick={(e) => e.stopPropagation()}
      >
        {/* Modal Header */}
        <div className="px-5 sm:px-6 py-4 border-b border-slate-800/80 flex items-center justify-between shrink-0 bg-surface-950/80">
          <div className="flex items-center space-x-3">
            <div className="p-2.5 bg-cyan-500/10 border border-cyan-500/30 rounded-xl text-cyan-400 shrink-0">
              <FilmCutIcon className="w-5 h-5" />
            </div>
            <div>
              <div className="flex items-center space-x-2">
                <h3 className="text-base font-bold text-white tracking-wide">Split Episode by Chapters</h3>
                {isBoxsetMatched ? (
                  <span className="pill-emerald text-[11px]">
                    <Sparkles className="w-3 h-3 shrink-0" />
                    <span>Box Set Profile Matched</span>
                  </span>
                ) : (
                  <span className="pill-blue text-[11px]">
                    <Layers className="w-3 h-3 shrink-0" />
                    <span>Auto-Estimated Split</span>
                  </span>
                )}
              </div>
              <div className="flex items-center space-x-2 mt-0.5">
                <p className="text-xs text-slate-400">
                  {activeTrack.canonical_show || activeTrack.disc_label || 'Marathon Track'} • Runtime: <span className="text-slate-200 font-mono font-medium">{trackMeta?.duration_display || '96:50'}</span> • <span className="text-slate-200 font-mono font-medium">{chapters.length}</span> Chapters
                </p>
                {discTracks && discTracks.length > 1 && (
                  <select
                    value={activeTrack.id}
                    onChange={(e) => {
                      const t = discTracks.find(item => item.id === e.target.value);
                      if (t) setActiveTrack(t);
                    }}
                    disabled={isSubmitting}
                    className="bg-slate-900 border border-slate-700/80 rounded h-5 text-[11px] text-cyan-300 font-mono px-1.5 focus:outline-none focus:border-cyan-500 ml-2"
                    title="Choose which track on this disc to split"
                  >
                    {discTracks.map((t) => {
                      const mins = Math.floor((t.duration_seconds || 0) / 60);
                      const secs = (t.duration_seconds || 0) % 60;
                      const durStr = `${mins}:${secs.toString().padStart(2, '0')}`;
                      return (
                        <option key={t.id} value={t.id}>
                          Track #{t.track_index + 1}: {t.canonical_title || t.raw_filename} ({durStr})
                        </option>
                      );
                    })}
                  </select>
                )}
              </div>
            </div>
          </div>
          <button
            onClick={onClose}
            disabled={isSubmitting}
            className="p-2 text-slate-400 hover:text-white rounded-lg hover:bg-slate-800 transition disabled:opacity-50"
            title="Close"
          >
            <X className="w-5 h-5" />
          </button>
        </div>

        {/* Modal Body */}
        <div className="flex-1 overflow-y-auto px-5 sm:px-6 py-4 space-y-4">
          {isLoading ? (
            <div className="py-20 flex flex-col items-center justify-center space-y-3 text-slate-400">
              <Loader2 className="w-8 h-8 animate-spin text-cyan-400" />
              <p className="text-sm">Inspecting embedded chapter markers and calculating preliminary cuts...</p>
            </div>
          ) : loadError ? (
            <div className="p-4 rounded-xl bg-red-500/10 border border-red-500/30 text-red-200 text-xs flex items-center space-x-3">
              <AlertCircle className="w-5 h-5 text-red-400 shrink-0" />
              <span>{loadError}</span>
            </div>
          ) : chapters.length === 0 ? (
            <div className="py-12 text-center text-slate-400 space-y-2">
              <AlertTriangle className="w-8 h-8 text-amber-400 mx-auto" />
              <p className="text-sm font-medium text-slate-200">No embedded chapter markers found</p>
              <p className="text-xs text-slate-500">This track cannot be divided by chapters because the source container contains no embedded chapter list.</p>
            </div>
          ) : (
            <>
              {/* Guidance Bar */}
              <div className="flex items-center justify-between text-xs text-slate-400 bg-surface-950/60 p-3 rounded-xl border border-slate-800/60">
                <div className="flex items-center space-x-2">
                  <Film className="w-4 h-4 text-cyan-400" />
                  <span>
                    Stream will be losslessly sliced with <span className="font-mono text-slate-300">ffmpeg -c copy</span> without re-encoding.
                  </span>
                </div>
                {preliminarySplits.length > 0 && (
                  <button
                    type="button"
                    onClick={handleResetToGuess}
                    disabled={isSubmitting}
                    className="flex items-center space-x-1 text-cyan-400 hover:text-cyan-300 transition"
                  >
                    <RotateCcw className="w-3.5 h-3.5" />
                    <span>Reset to Initial Guess</span>
                  </button>
                )}
              </div>

              {/* Visual Chapter Mini-Map */}
              <div className="space-y-1.5">
                <div className="flex items-center justify-between text-[11px] text-slate-400">
                  <span className="font-semibold uppercase tracking-wider text-slate-400">Chapter Map ({chapters.length} Chapters)</span>
                  {hasUncoveredChapters && (
                    <span className="text-amber-400 flex items-center space-x-1">
                      <AlertTriangle className="w-3 h-3" />
                      <span>{chapters.length - coveredChapters.size} unassigned chapter(s)</span>
                    </span>
                  )}
                </div>
                <div className="grid grid-cols-6 sm:grid-cols-8 md:grid-cols-12 gap-1.5 p-2.5 bg-black/40 rounded-xl border border-slate-800/80">
                  {chapters.map((ch) => {
                    // Determine which segment covers this chapter
                    const segIdx = segments.findIndex(s => ch.index >= s.start_chapter && ch.index <= s.end_chapter);
                    const isCovered = segIdx !== -1;
                    const colors = [
                      'bg-cyan-500/20 border-cyan-500/50 text-cyan-200',
                      'bg-purple-500/20 border-purple-500/50 text-purple-200',
                      'bg-emerald-500/20 border-emerald-500/50 text-emerald-200',
                      'bg-blue-500/20 border-blue-500/50 text-blue-200',
                      'bg-amber-500/20 border-amber-500/50 text-amber-200',
                      'bg-pink-500/20 border-pink-500/50 text-pink-200',
                    ];
                    const colorClass = isCovered
                      ? colors[segIdx % colors.length]
                      : 'bg-slate-800/40 border-slate-700/40 text-slate-500';

                    return (
                      <div
                        key={ch.index}
                        className={`p-1.5 rounded-lg border text-center transition flex flex-col justify-between ${colorClass}`}
                        title={`Chapter ${ch.index}: ${ch.start_time} - ${ch.end_time} (${ch.duration_display})`}
                      >
                        <span className="text-[10px] font-bold">Ch {ch.index}</span>
                        <span className="text-[9px] opacity-80 truncate">{ch.duration_display}</span>
                      </div>
                    );
                  })}
                </div>
              </div>

              {/* Segment Cards List */}
              <div className="space-y-3">
                <div className="flex items-center justify-between text-xs font-semibold text-slate-300">
                  <span>Resulting Episodes ({segments.length})</span>
                  <button
                    type="button"
                    onClick={handleAddSegment}
                    disabled={isSubmitting}
                    className="flex items-center space-x-1 px-2.5 py-1 text-xs bg-slate-800 hover:bg-slate-700 border border-slate-700 text-slate-200 rounded-lg transition"
                  >
                    <Plus className="w-3.5 h-3.5 text-cyan-400" />
                    <span>Add Split Part</span>
                  </button>
                </div>

                {segments.map((seg, idx) => {
                  const hasSecondEp = Boolean(seg.second_episode || seg.second_title);

                  return (
                    <div
                      key={idx}
                      className="p-3.5 bg-surface-950/70 rounded-xl border border-slate-800/80 space-y-3 transition hover:border-slate-700"
                    >
                      {/* Segment Header */}
                      <div className="flex items-center justify-between flex-wrap gap-2 pb-2.5 border-b border-slate-800/60">
                        <div className="flex items-center flex-wrap gap-2">
                          <span className="text-xs font-bold text-white px-2 py-0.5 bg-slate-800 rounded font-mono">
                            Part #{idx + 1}
                          </span>
                          <span className="pill-cyan text-[11px]">
                            <span>Ch {seg.start_chapter} – {seg.end_chapter}</span>
                          </span>
                          <span className="pill-slate text-[11px] font-mono">
                            <Clock className="w-3 h-3 text-slate-400 shrink-0" />
                            <span>{seg.duration_display || '24m 22s'}</span>
                          </span>
                          <span className="text-[11px] text-slate-500 font-mono hidden sm:inline whitespace-nowrap">
                            [{seg.start_time} → {seg.end_time}]
                          </span>
                        </div>

                        {segments.length > 1 && (
                          <button
                            type="button"
                            onClick={() => handleRemoveSegment(idx)}
                            disabled={isSubmitting}
                            className="p-1 text-slate-500 hover:text-red-400 rounded transition"
                            title="Remove this split part"
                          >
                            <Trash2 className="w-3.5 h-3.5" />
                          </button>
                        )}
                      </div>

                      {/* Episode Fields */}
                      <div className="grid grid-cols-12 gap-2 text-xs">
                        <div className="col-span-2 sm:col-span-1">
                          <label className="block text-[10px] text-slate-400 mb-1 font-medium">Season</label>
                          <input
                            type="number"
                            min="1"
                            value={seg.canonical_season}
                            onChange={(e) => handleFieldChange(idx, 'canonical_season', parseInt(e.target.value, 10) || 1)}
                            className="w-full bg-slate-900 border border-slate-700 rounded-lg px-2 py-1 text-white text-center font-mono focus:border-cyan-500 focus:outline-none"
                          />
                        </div>

                        <div className="col-span-2 sm:col-span-1">
                          <label className="block text-[10px] text-slate-400 mb-1 font-medium">Episode</label>
                          <input
                            type="number"
                            min="1"
                            value={seg.canonical_episode}
                            onChange={(e) => handleFieldChange(idx, 'canonical_episode', parseInt(e.target.value, 10) || 1)}
                            className="w-full bg-slate-900 border border-slate-700 rounded-lg px-2 py-1 text-white text-center font-mono focus:border-cyan-500 focus:outline-none"
                          />
                        </div>

                        <div className="col-span-8 sm:col-span-5">
                          <label className="block text-[10px] text-slate-400 mb-1 font-medium">Episode Title</label>
                          <input
                            type="text"
                            value={seg.canonical_title}
                            onChange={(e) => handleFieldChange(idx, 'canonical_title', e.target.value)}
                            placeholder="e.g. The Frycook What Came from All That Space"
                            className="w-full bg-slate-900 border border-slate-700 rounded-lg px-2.5 py-1 text-white font-medium focus:border-cyan-500 focus:outline-none"
                          />
                        </div>

                        {/* Chapter Range Selectors */}
                        <div className="col-span-6 sm:col-span-2.5">
                          <label className="block text-[10px] text-slate-400 mb-1 font-medium">Start Chapter</label>
                          <select
                            value={seg.start_chapter}
                            onChange={(e) => updateSegmentChapters(idx, parseInt(e.target.value, 10), seg.end_chapter)}
                            className="w-full bg-slate-900 border border-slate-700 rounded-lg px-2 py-1 text-white text-xs font-mono focus:border-cyan-500 focus:outline-none"
                          >
                            {chapters.map(c => (
                              <option key={c.index} value={c.index} disabled={c.index > seg.end_chapter}>
                                Ch {c.index} ({c.start_time.split('.')[0]})
                              </option>
                            ))}
                          </select>
                        </div>

                        <div className="col-span-6 sm:col-span-2.5">
                          <label className="block text-[10px] text-slate-400 mb-1 font-medium">End Chapter</label>
                          <select
                            value={seg.end_chapter}
                            onChange={(e) => updateSegmentChapters(idx, seg.start_chapter, parseInt(e.target.value, 10))}
                            className="w-full bg-slate-900 border border-slate-700 rounded-lg px-2 py-1 text-white text-xs font-mono focus:border-cyan-500 focus:outline-none"
                          >
                            {chapters.map(c => (
                              <option key={c.index} value={c.index} disabled={c.index < seg.start_chapter}>
                                Ch {c.index} ({c.end_time.split('.')[0]})
                              </option>
                            ))}
                          </select>
                        </div>
                      </div>

                      {/* Optional Multi-Episode (Segment 2 in 1 Cartoon) */}
                      {hasSecondEp ? (
                        <div className="pt-2 border-t border-slate-800/50 grid grid-cols-12 gap-2 text-xs">
                          <div className="col-span-2 sm:col-span-1">
                            <label className="block text-[10px] text-purple-400 mb-1 font-medium">Ep #2</label>
                            <input
                              type="number"
                              min="1"
                              value={seg.second_episode || ''}
                              onChange={(e) => handleFieldChange(idx, 'second_episode', e.target.value ? parseInt(e.target.value, 10) : null)}
                              className="w-full bg-slate-900 border border-purple-800/60 rounded-lg px-2 py-1 text-white text-center font-mono focus:border-purple-500 focus:outline-none"
                            />
                          </div>
                          <div className="col-span-9 sm:col-span-8">
                            <label className="block text-[10px] text-purple-400 mb-1 font-medium">2nd Episode Title</label>
                            <input
                              type="text"
                              value={seg.second_title || ''}
                              onChange={(e) => handleFieldChange(idx, 'second_title', e.target.value)}
                              placeholder="e.g. The Voting of the Doomed"
                              className="w-full bg-slate-900 border border-purple-800/60 rounded-lg px-2.5 py-1 text-white font-medium focus:border-purple-500 focus:outline-none"
                            />
                          </div>
                          <div className="col-span-1 sm:col-span-3 flex items-end">
                            <button
                              type="button"
                              onClick={() => {
                                handleFieldChange(idx, 'second_episode', null);
                                handleFieldChange(idx, 'second_title', null);
                              }}
                              className="text-[11px] text-slate-500 hover:text-slate-300 py-1"
                            >
                              Remove Ep 2
                            </button>
                          </div>
                        </div>
                      ) : (
                        <button
                          type="button"
                          onClick={() => {
                            const curEp = parseInt(seg.canonical_episode, 10) || 1;
                            handleFieldChange(idx, 'second_episode', curEp + 1);
                            handleFieldChange(idx, 'second_title', '');
                          }}
                          className="text-[11px] text-slate-500 hover:text-purple-400 transition flex items-center space-x-1"
                        >
                          <Plus className="w-3 h-3" />
                          <span>Add 2nd Episode to this part (for two-in-one cartoon shorts)</span>
                        </button>
                      )}
                    </div>
                  );
                })}
              </div>

              {submitError && (
                <div className="p-3.5 rounded-xl bg-red-500/15 border border-red-500/30 text-red-200 text-xs flex items-center space-x-2">
                  <AlertCircle className="w-4 h-4 text-red-400 shrink-0" />
                  <span>{submitError}</span>
                </div>
              )}
            </>
          )}
        </div>

        {/* Modal Footer */}
        <div className="px-5 sm:px-6 py-3.5 border-t border-slate-800/80 bg-surface-950/80 flex items-center justify-between shrink-0">
          <div className="text-xs text-slate-500">
            {segments.length > 0 && (
              <span>Will generate <span className="text-slate-300 font-bold">{segments.length}</span> staged files</span>
            )}
          </div>
          <div className="flex items-center space-x-2.5">
            <button
              type="button"
              onClick={onClose}
              disabled={isSubmitting}
              className="px-3.5 py-1.5 text-xs text-slate-300 hover:text-white rounded-lg hover:bg-slate-800 transition disabled:opacity-50"
            >
              Cancel
            </button>
            <button
              type="button"
              onClick={handleExecuteSplit}
              disabled={isSubmitting || isLoading || chapters.length === 0 || segments.length === 0}
              className="flex items-center space-x-1.5 px-4 py-1.5 bg-gradient-to-r from-cyan-600 to-blue-600 hover:from-cyan-500 hover:to-blue-500 text-white font-medium text-xs rounded-lg shadow-lg transition disabled:opacity-50 disabled:cursor-not-allowed"
            >
              {isSubmitting ? (
                <>
                  <Loader2 className="w-3.5 h-3.5 animate-spin" />
                  <span>Splitting {segments.length} Episodes...</span>
                </>
              ) : (
                <>
                  <FilmCutIcon className="w-3.5 h-3.5" />
                  <span>Split into {segments.length} Episode{segments.length > 1 ? 's' : ''}</span>
                </>
              )}
            </button>
          </div>
        </div>
      </div>
    </div>
  );

  return createPortal(modalContent, document.body);
}
