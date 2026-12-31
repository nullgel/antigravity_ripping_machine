import React, { useState } from 'react';
import { Sparkles, Check, Clock, Eye, EyeOff, ListOrdered, Clapperboard, Tv, X, Copy, RotateCcw, ChevronDown, ChevronUp, Zap, Cpu, Film, AlertTriangle } from 'lucide-react';
import OpticalDiscIcon from '../icons/OpticalDiscIcon';
import FilmCutIcon from '../icons/FilmCutIcon';
import { DvdLogoIcon, BluRayLogoIcon, UltraHdLogoIcon } from '../icons/MediaFormatLogos';
import { formatFileSize } from '../../utils/formatters';
import { getDiscMediaFormat, getStagingProfileInfo, partitionDiscTracksByDuplicates, analyzeDuplicateGroupRecommendations } from '../../utils/stagingHelpers';
import StagingTrackCard from './StagingTrackCard';

export default function StagingDiscGroup({
  groupKey,
  discTracks,
  isMultiJob,
  startEpVal,
  onStartEpChange,
  movieFormState,
  onMovieFormChange,
  reidentifyingTarget,
  reidentifyProgress,
  isReidentifying,
  exportProgress,
  isDiscExporting: propIsDiscExporting,
  encodingTrackCount = 0,
  isDiscStillEncoding = false,
  bulkApproveScope,
  isQueueBusy,
  isGlobalExporting,
  exportingTrackIds,
  frozenTracksRef,
  editingId,
  editForms,
  showReasoning,
  episodesCatalog,
  canApproveAll,
  canReidentify,
  canBulkAssign,
  canDiscard,
  onEditChange,
  onStartEditing,
  onCancelEdit,
  onSaveEdit,
  onSelectEpisodeFromDropdown,
  onToggleReasoning,
  onTriggerReidentify,
  onRevertAiMatch,
  isRevertingAi,
  onBulkAssign,
  onBulkAssignDisc,
  onOpenSplitModal,
  onRequestApprove,
  onDiscard,
  duplicateMap,
  onKeepOnlyTrack,
  seasonLock,
  onSeasonLockChange,
  onOpenPreviewModal,
  isCollapsed = false,
  onToggleCollapse,
  highlightedTrackId = null,
}) {
  const [peekWhileEncoding, setPeekWhileEncoding] = useState(false);
  const effectiveCollapsed = isDiscStillEncoding ? !peekWhileEncoding : isCollapsed;
  const handleHeaderToggle = isDiscStillEncoding
    ? () => setPeekWhileEncoding(v => !v)
    : onToggleCollapse;
  const firstTrack = discTracks[0];
  const isMovieDisc = discTracks.some(t => (t.media_type || '').toLowerCase() === 'movie');
  const rawLabel = firstTrack.disc_label || 'Unlabeled Disc';
  const show = firstTrack.canonical_show || rawLabel;
  const season = firstTrack.canonical_season || 1;
  const year = firstTrack.year;
  const discDupCount = discTracks.filter(t => Boolean(duplicateMap?.[t.id])).length;
  const discNeedsCheckCount = discTracks.filter(t => (t.playback_anomalies_count || 0) > 0 && !t.frames_checked).length;
  const discRevertableCount = discTracks.filter(t => Boolean(t.can_revert_ai_match)).length;

  const fmt = getDiscMediaFormat(firstTrack);
  const profileInfo = getStagingProfileInfo(firstTrack);
  const is4K = fmt === '4K';
  const isBd = fmt === 'BD';
  const isDvd = fmt === 'DVD';

  let defaultStart = 1;
  const match = rawLabel.match(/D(\d+)/i);
  if (match) {
    defaultStart = (parseInt(match[1]) - 1) * 4 + 1;
  }
  const currentStartVal = startEpVal !== undefined ? startEpVal : (firstTrack.canonical_episode || defaultStart);
  const movieForm = movieFormState || { isOpen: false, title: show, year: year || '' };

  const matchesDiscScope = Boolean(
    reidentifyProgress?.scope === 'disc' && (
      reidentifyProgress.job_id
        ? reidentifyProgress.job_id === firstTrack.job_id
        : reidentifyProgress.disc_label === rawLabel
    )
  );
  const matchesDiscReidentify = Boolean(
    reidentifyingTarget
      ? (reidentifyingTarget.scope === 'disc' && reidentifyingTarget.groupKey === groupKey)
      : (reidentifyProgress?.is_active && matchesDiscScope)
  );
  const isDiscCatalogMatching = Boolean(
    matchesDiscReidentify && (reidentifyingTarget ? reidentifyingTarget.mode === 'deterministic' : reidentifyProgress?.mode === 'deterministic')
  );
  const isDiscAiMatching = Boolean(
    matchesDiscReidentify && (reidentifyingTarget ? reidentifyingTarget.mode === 'ai' : reidentifyProgress?.mode === 'ai')
  );
  const isDiscAiComplete = Boolean(matchesDiscScope && reidentifyProgress?.is_complete && reidentifyProgress?.mode === 'ai');
  const discAiPct = isDiscAiComplete
    ? 100
    : Math.min(Math.max(matchesDiscScope ? (reidentifyProgress?.percentage ?? (isDiscAiMatching ? 10 : 0)) : (isDiscAiMatching ? 10 : 0), 0), 100);

  const matchesDiscProgress = Boolean(
    exportProgress && (exportProgress.disc_label || exportProgress.job_id) && (
      exportProgress.job_id
        ? exportProgress.job_id === firstTrack.job_id
        : exportProgress.disc_label === rawLabel
    )
  );
  const isDiscExporting = propIsDiscExporting !== undefined
    ? propIsDiscExporting
    : Boolean(
        (bulkApproveScope?.type === 'disc' && bulkApproveScope.groupKey === groupKey) ||
        (matchesDiscProgress && !exportProgress?.is_complete)
      );

  const approveBtnColor = is4K
    ? 'bg-sky-900/90 hover:bg-sky-800 text-sky-100 hover:text-white border border-sky-700/60 shadow-sm'
    : isBd
    ? 'bg-blue-900/90 hover:bg-blue-800 text-blue-100 hover:text-white border border-blue-700/60 shadow-sm'
    : isDvd
    ? 'bg-purple-900/90 hover:bg-purple-800 text-purple-100 hover:text-white border border-purple-700/60 shadow-sm'
    : 'bg-orange-900/90 hover:bg-orange-800 text-orange-100 hover:text-white border border-orange-700/60 shadow-sm';
  const progressFillColor = is4K ? 'bg-sky-600' : isBd ? 'bg-blue-600' : isDvd ? 'bg-purple-600' : 'bg-orange-600';

  return (
    <div className="bg-surface-950/70 border border-slate-800/80 rounded-xl overflow-hidden shadow-md">
      {/* Disc Group Header */}
      <div className={`bg-slate-900/90 px-5 py-3 ${(!effectiveCollapsed || isDiscStillEncoding) ? 'border-b border-slate-800' : ''} ${!effectiveCollapsed ? 'space-y-2.5' : ''}`}>
        {/* Top Row: Disc Title/Metadata on Left, Approve Disc & Collapse Toggle on Far Right */}
        <div
          onClick={handleHeaderToggle}
          className={`flex items-center justify-between gap-3 ${handleHeaderToggle ? 'cursor-pointer select-none' : ''}`}
        >
          <div className="flex items-center space-x-3 min-w-0">
            {is4K ? (
              <UltraHdLogoIcon className="h-6 w-auto text-white/90 shrink-0" />
            ) : isBd ? (
              <BluRayLogoIcon className="h-6 w-auto text-white/90 shrink-0" />
            ) : isDvd ? (
              <DvdLogoIcon className="h-6 w-auto text-white/90 shrink-0" />
            ) : (
              <div className="p-1.5 border rounded-lg shrink-0 bg-slate-800 border-slate-700 text-slate-300">
                <OpticalDiscIcon className="w-4 h-4" />
              </div>
            )}
            <div className="min-w-0">
              <div className="flex items-center space-x-2 flex-wrap gap-y-1">
                <span className="text-base font-bold text-white tracking-wide font-mono">{rawLabel}</span>
                <div className="inline-flex items-center -space-x-px rounded-full shadow-sm shrink-0">
                  {!is4K && !isBd && !isDvd && (
                    <span className="inline-flex items-center px-2.5 py-0.5 text-[11px] font-mono font-bold bg-slate-800/90 even:bg-slate-900/90 text-slate-300 border border-slate-700/80 shrink-0 rounded-none first:rounded-l-full last:rounded-r-full">
                      {firstTrack.disc_type || 'DISC'}
                    </span>
                  )}
                  {isMultiJob && (
                    <span
                      className="inline-flex items-center px-2.5 py-0.5 text-[11px] font-mono font-semibold bg-slate-800/90 even:bg-slate-900/90 text-slate-300 border border-slate-700/80 shrink-0 rounded-none first:rounded-l-full last:rounded-r-full"
                      title={`Job ID: ${firstTrack.job_id}`}
                    >
                      Disc ({firstTrack.job_id ? firstTrack.job_id.slice(0, 8) : 'Disc'})
                    </span>
                  )}
                  <span className="inline-flex items-center px-2.5 py-0.5 text-[11px] font-mono font-semibold bg-slate-800/90 even:bg-slate-900/90 text-slate-300 border border-slate-700/80 shrink-0 rounded-none first:rounded-l-full last:rounded-r-full">
                    {discTracks.length} {discTracks.length === 1 ? 'track' : 'tracks'}{(() => {
                      const totalBytes = discTracks.reduce((acc, t) => acc + (t.file_size_bytes || 0), 0);
                      const formatted = formatFileSize(totalBytes);
                      return formatted ? ` • ${formatted}` : '';
                    })()}
                  </span>
                  {isMovieDisc && (
                    <span className="inline-flex items-center space-x-1 px-2.5 py-0.5 text-[11px] font-mono font-semibold uppercase tracking-wider bg-slate-800/90 even:bg-slate-900/90 text-slate-300 border border-slate-700/80 shrink-0 rounded-none first:rounded-l-full last:rounded-r-full">
                      <Clapperboard className="w-3 h-3 text-slate-400 shrink-0" />
                      <span>Movie Mode</span>
                    </span>
                  )}
                  {profileInfo && (
                    <span
                      className="inline-flex items-center space-x-1 px-2.5 py-0.5 text-[11px] font-mono font-semibold bg-slate-800/90 even:bg-slate-900/90 text-slate-300 border border-slate-700/80 shrink-0 rounded-none first:rounded-l-full last:rounded-r-full"
                      title={`Quality Profile: ${profileInfo.title}`}
                    >
                      {profileInfo.icon === 'sparkles' ? (
                        <Sparkles className="w-3 h-3 text-slate-400 shrink-0" />
                      ) : profileInfo.icon === 'zap' ? (
                        <Zap className="w-3 h-3 text-slate-400 shrink-0" />
                      ) : profileInfo.icon === 'film' ? (
                        <Film className="w-3 h-3 text-slate-400 shrink-0" />
                      ) : (
                        <Cpu className="w-3 h-3 text-slate-400 shrink-0" />
                      )}
                      <span>{profileInfo.label}</span>
                    </span>
                  )}
                </div>
                {isDiscStillEncoding && (
                  encodingTrackCount > 0 ? (
                    <span
                      className="inline-flex items-center space-x-1 px-2.5 py-0.5 rounded-full text-[11px] font-mono font-semibold bg-amber-500/15 text-amber-300 border border-amber-500/35 shrink-0"
                      title={`${encodingTrackCount} track(s) still encoding`}
                    >
                      <Clock className="w-3 h-3 shrink-0" />
                      <span>{encodingTrackCount} Encoding</span>
                    </span>
                  ) : (
                    <span
                      className="inline-flex items-center space-x-1 px-2.5 py-0.5 rounded-full text-[11px] font-mono font-semibold bg-violet-500/15 text-violet-300 border border-violet-500/35 shrink-0"
                      title="Running disc-level Auto AI Match"
                    >
                      <Sparkles className="w-3 h-3 shrink-0 animate-pulse" />
                      <span>AI Matching...</span>
                    </span>
                  )
                )}
                {discDupCount > 0 && (
                  <span className="pill-yellow" title={`${discDupCount} tracks on this disc match a duplicate episode`}>
                    <Copy className="w-3 h-3 shrink-0" />
                    <span>{discDupCount} {discDupCount === 1 ? 'Duplicate' : 'Duplicates'}</span>
                  </span>
                )}
                {discNeedsCheckCount > 0 && (
                  <span
                    className="pill-orange"
                    title={`${discNeedsCheckCount} ${discNeedsCheckCount === 1 ? 'track has' : 'tracks have'} potential dropped frames — open Play to inspect`}
                  >
                    <AlertTriangle className="w-3 h-3 shrink-0" />
                    <span>{discNeedsCheckCount} Check Frames</span>
                  </span>
                )}
              </div>
              <p className={`text-xs font-medium ${
                is4K ? 'text-sky-400' : isBd ? 'text-blue-400' : isDvd ? 'text-purple-400' : 'text-orange-400'
              }`}>
                {isMovieDisc ? (
                  `${show}${year ? ` (${year})` : ''} • Movie`
                ) : (
                  `${show} • Season ${season}`
                )}
              </p>
            </div>
          </div>

          {/* Right Side: Approve Disc Button + Collapse/Expand Toggle */}
          <div className="flex items-center space-x-2 shrink-0">
            {canApproveAll && (
              <button
                onClick={(e) => {
                  e.stopPropagation();
                  onRequestApprove({
                    type: 'disc',
                    groupKey,
                    rawLabel,
                    show,
                    tracks: discTracks
                  });
                }}
                disabled={isQueueBusy || isDiscStillEncoding}
                className={`relative overflow-hidden flex items-center justify-center space-x-1.5 px-3 py-1.5 text-xs font-semibold rounded-lg ${approveBtnColor} transition-all duration-200 min-w-[130px] disabled:opacity-50 disabled:cursor-not-allowed`}
                title={
                  isDiscStillEncoding
                    ? (encodingTrackCount > 0
                        ? `Waiting for ${encodingTrackCount} remaining ${encodingTrackCount === 1 ? 'track' : 'tracks'} to finish encoding before approving this disc`
                        : 'Waiting for disc processing and Auto AI Match to finish before approving this disc')
                    : `Export all ${discTracks.length} tracks on this disc to Plex`
                }
              >
                {isDiscExporting && (
                  <div
                    className={`absolute inset-y-0 left-0 ${progressFillColor} transition-all duration-300 ease-out`}
                    style={{ width: `${matchesDiscProgress ? (exportProgress?.percentage || 0) : 10}%` }}
                  />
                )}
                <span className="relative z-10 flex items-center space-x-1 font-medium">
                  {isDiscStillEncoding && !isDiscExporting && !(exportProgress && exportProgress.is_complete && matchesDiscProgress) ? (
                    <Clock className="w-3.5 h-3.5 shrink-0" />
                  ) : (
                    <Check className={`w-3.5 h-3.5 shrink-0 ${isDiscExporting ? 'animate-pulse' : ''}`} />
                  )}
                  <span>
                    {exportProgress && exportProgress.is_complete && matchesDiscProgress ? (
                      '✓ Complete!'
                    ) : isDiscExporting ? (
                      matchesDiscProgress && exportProgress?.total
                        ? `Exporting (${exportProgress.current || 0}/${exportProgress.total}) • ${Math.round(exportProgress.percentage || 0)}%`
                        : 'Exporting...'
                    ) : (
                      `Approve Disc (${discTracks.length})`
                    )}
                  </span>
                </span>
              </button>
            )}
            {handleHeaderToggle && (
              <button
                type="button"
                onClick={(e) => {
                  e.stopPropagation();
                  handleHeaderToggle();
                }}
                className="p-1.5 text-slate-400 hover:text-white rounded-lg hover:bg-slate-800/70 transition"
                title={
                  isDiscStillEncoding
                    ? (peekWhileEncoding ? 'Hide track preview' : 'Preview finished tracks')
                    : (isCollapsed ? 'Expand disc tracks' : 'Collapse disc tracks')
                }
              >
                {effectiveCollapsed ? (
                  <ChevronDown className="w-4 h-4" />
                ) : (
                  <ChevronUp className="w-4 h-4" />
                )}
              </button>
            )}
          </div>
        </div>

        {/* Bottom Row: Disc Actions Toolbar */}
        {!effectiveCollapsed && (
        <div className="flex flex-wrap items-center gap-2">
          {movieForm.isOpen ? (
            <div className="flex items-center space-x-2 bg-slate-950 border border-slate-700 rounded-lg px-2.5 py-1 shadow-inner">
              <span className="text-[11px] font-semibold text-slate-300">Title:</span>
              <input
                type="text"
                disabled={isQueueBusy}
                value={movieForm.title}
                onChange={e => onMovieFormChange(groupKey, { ...movieForm, title: e.target.value })}
                placeholder="Movie Title"
                className="w-36 bg-slate-800 border border-slate-700 rounded px-2 py-0.5 text-xs text-white focus:outline-none focus:border-orange-500 disabled:opacity-50 disabled:cursor-not-allowed"
              />
              <span className="text-[11px] font-semibold text-slate-300">Year:</span>
              <input
                type="number"
                disabled={isQueueBusy}
                value={movieForm.year}
                onChange={e => onMovieFormChange(groupKey, { ...movieForm, year: e.target.value })}
                placeholder="YYYY"
                className="w-16 bg-slate-800 border border-slate-700 rounded px-1.5 py-0.5 text-xs text-white text-center focus:outline-none focus:border-orange-500 disabled:opacity-50 disabled:cursor-not-allowed"
              />
              <button
                disabled={isQueueBusy}
                onClick={() => {
                  if (canBulkAssign) {
                    onBulkAssign({
                      disc_label: rawLabel,
                      job_id: firstTrack.job_id,
                      track_ids: discTracks.map(t => t.id),
                      media_type: 'movie',
                      show_title: movieForm.title || show,
                      year: parseInt(movieForm.year) || null
                    });
                  }
                  onMovieFormChange(groupKey, { ...movieForm, isOpen: false });
                }}
                className="px-2.5 py-0.5 text-xs font-bold bg-black hover:bg-slate-900 text-white border border-slate-700 rounded transition shadow-sm disabled:opacity-50 disabled:cursor-not-allowed"
              >
                Apply Movie
              </button>
              <button
                disabled={isQueueBusy}
                onClick={() => onMovieFormChange(groupKey, { ...movieForm, isOpen: false })}
                className="p-1 text-slate-400 hover:text-white disabled:opacity-50 disabled:cursor-not-allowed"
                title="Cancel"
              >
                <X className="w-3.5 h-3.5" />
              </button>
            </div>
          ) : isMovieDisc ? (
            <div className="inline-flex items-center -space-x-px rounded-lg shadow-sm">
              <button
                disabled={isQueueBusy}
                onClick={() => onMovieFormChange(groupKey, { isOpen: true, title: show, year: year || '' })}
                className="h-8 relative flex items-center space-x-1 px-2.5 text-xs font-medium bg-black hover:bg-slate-900 text-white border border-slate-700 hover:border-slate-500 rounded-none first:rounded-l-lg last:rounded-r-lg transition shadow-sm disabled:opacity-50 disabled:cursor-not-allowed hover:z-10 focus:z-10"
                title="Edit movie title and release year for all tracks on this disc"
              >
                <Clapperboard className="w-3.5 h-3.5 text-slate-300" />
                <span>Edit Movie Info</span>
              </button>
              <button
                disabled={isQueueBusy}
                onClick={() => {
                  if (canBulkAssign) {
                    onBulkAssign({
                      disc_label: rawLabel,
                      job_id: firstTrack.job_id,
                      track_ids: discTracks.map(t => t.id),
                      media_type: 'tv',
                      start_episode: currentStartVal || 1,
                      show_title: show,
                      season: season || 1
                    });
                  }
                }}
                className="h-8 relative flex items-center space-x-1 px-2.5 text-xs font-medium bg-black hover:bg-slate-900 text-white border border-slate-700 hover:border-slate-500 rounded-none first:rounded-l-lg last:rounded-r-lg transition shadow-sm disabled:opacity-50 disabled:cursor-not-allowed hover:z-10 focus:z-10"
                title="Switch this disc back to TV show mode"
              >
                <Tv className="w-3.5 h-3.5 text-slate-300" />
                <span>Switch to TV</span>
              </button>
              {canReidentify && (
                <>
                  <button
                    onClick={() => onTriggerReidentify({ scope: 'disc', useAi: false, groupKey, discLabel: rawLabel, jobId: firstTrack.job_id })}
                    disabled={isQueueBusy}
                    className="h-8 relative flex items-center space-x-1 px-2.5 text-xs font-medium bg-black hover:bg-slate-900 text-white border border-slate-700 hover:border-slate-500 rounded-none first:rounded-l-lg last:rounded-r-lg transition shadow-sm disabled:opacity-50 disabled:cursor-not-allowed hover:z-10 focus:z-10"
                    title={`Re-run local TVMaze catalog match for '${rawLabel}' (0 API calls)`}
                  >
                    <ListOrdered className={`w-3.5 h-3.5 text-slate-300 ${isDiscCatalogMatching ? 'animate-spin' : ''}`} />
                    <span>Catalog Match Disc</span>
                  </button>

                  <button
                    onClick={() => onTriggerReidentify({ scope: 'disc', useAi: true, groupKey, discLabel: rawLabel, jobId: firstTrack.job_id })}
                    disabled={isQueueBusy}
                    className="h-8 relative overflow-hidden flex items-center space-x-1 px-2.5 text-xs font-medium bg-black hover:bg-slate-900 text-white border border-slate-700 hover:border-slate-500 rounded-none first:rounded-l-lg last:rounded-r-lg transition shadow-sm disabled:opacity-50 disabled:cursor-not-allowed hover:z-10 focus:z-10"
                    title={`Run Gemini AI matching on each track of this disc (${discTracks.length} tracks)`}
                  >
                    {(isDiscAiMatching || isDiscAiComplete) && (
                      <div
                        className={`absolute inset-y-0 left-0 bg-violet-600/70 transition-all duration-300 ease-out ${isDiscAiMatching && (!matchesDiscScope || !reidentifyProgress?.percentage) ? 'animate-pulse' : ''}`}
                        style={{ width: `${discAiPct}%` }}
                      />
                    )}
                    <span className="relative z-10 flex items-center space-x-1">
                      <Sparkles className={`w-3.5 h-3.5 text-slate-300 shrink-0 ${isDiscAiMatching ? 'animate-spin' : ''}`} />
                      <span>
                        {isDiscAiComplete
                          ? '✓ AI Matched!'
                          : isDiscAiMatching
                          ? (matchesDiscScope && reidentifyProgress?.total
                              ? `AI Matching (${reidentifyProgress.current || 0}/${reidentifyProgress.total}) • ${Math.round(discAiPct)}%`
                              : `AI Matching... ${discAiPct > 0 ? `• ${Math.round(discAiPct)}%` : ''}`)
                          : 'AI Match Disc'}
                      </span>
                    </span>
                  </button>
                  {onRevertAiMatch && discRevertableCount > 0 && (
                    <button
                      type="button"
                      onClick={() => onRevertAiMatch({ discLabel: rawLabel, jobId: firstTrack.job_id })}
                      disabled={isQueueBusy}
                      className="h-8 relative flex items-center space-x-1 px-2.5 text-xs font-medium bg-violet-500/15 hover:bg-violet-500/25 text-violet-200 border border-violet-500/40 hover:border-violet-400/70 rounded-none first:rounded-l-lg last:rounded-r-lg transition shadow-sm disabled:opacity-50 disabled:cursor-not-allowed hover:z-10 focus:z-10"
                      title={`Restore ${discRevertableCount} track(s) on this disc back to saved Gemini AI match (0 API calls)`}
                    >
                      <RotateCcw className={`w-3.5 h-3.5 text-violet-300 shrink-0 ${isRevertingAi ? 'animate-spin' : ''}`} />
                      <span>Revert AI ({discRevertableCount})</span>
                    </button>
                  )}
                </>
              )}
            </div>
          ) : (
            <>
              <div className="h-8 flex items-center space-x-2 bg-slate-950 border border-slate-800 rounded-lg px-2.5">
                <span className="text-xs text-slate-400 font-normal whitespace-nowrap">Start at Ep:</span>
                <input
                  type="number"
                  min="1"
                  disabled={isQueueBusy}
                  value={currentStartVal}
                  onChange={e => onStartEpChange(groupKey, parseInt(e.target.value) || 1)}
                  className="w-10 bg-slate-900 border border-slate-700/80 rounded h-5 text-xs text-white font-mono text-center focus:outline-none focus:border-slate-500 disabled:opacity-50 disabled:cursor-not-allowed"
                />
                <button
                  disabled={isQueueBusy}
                  onClick={() => onBulkAssignDisc(groupKey)}
                  className="flex items-center space-x-1 px-2 py-0.5 text-xs font-medium bg-black hover:bg-slate-900 text-white border border-slate-700 hover:border-slate-500 rounded transition shadow-sm disabled:opacity-50 disabled:cursor-not-allowed"
                  title="Sequentially auto-number episodes starting from this episode number"
                >
                  <ListOrdered className="w-3.5 h-3.5 text-slate-300" />
                  <span>Auto-Assign</span>
                </button>
              </div>

              {canReidentify && (
                <div
                  className="h-8 flex items-center space-x-1.5 bg-slate-950 border border-slate-800 rounded-lg px-2.5"
                  title="Optional season lock for Catalog/AI matching when the disc label does not include a season number"
                >
                  <span className="text-[11px] text-slate-400 font-medium whitespace-nowrap">Season:</span>
                  <select
                    disabled={isQueueBusy}
                    value={seasonLock || ''}
                    onChange={e => onSeasonLockChange && onSeasonLockChange(groupKey, e.target.value ? parseInt(e.target.value, 10) : null)}
                    className="bg-slate-900 border border-slate-700/80 rounded h-5 px-1 text-xs text-white font-mono focus:outline-none focus:border-slate-500 disabled:opacity-50 disabled:cursor-not-allowed"
                  >
                    <option value="">Auto</option>
                    {Array.from({ length: 20 }, (_, i) => i + 1).map(sNum => (
                      <option key={sNum} value={sNum}>
                        S{String(sNum).padStart(2, '0')}
                      </option>
                    ))}
                  </select>
                </div>
              )}

              <div className="inline-flex items-center -space-x-px rounded-lg shadow-sm">
                <button
                  disabled={isQueueBusy}
                  onClick={() => onMovieFormChange(groupKey, { isOpen: true, title: show, year: year || '' })}
                  className="h-8 relative flex items-center space-x-1 px-2.5 text-xs font-medium bg-black hover:bg-slate-900 text-white border border-slate-700 hover:border-slate-500 rounded-none first:rounded-l-lg last:rounded-r-lg transition shadow-sm disabled:opacity-50 disabled:cursor-not-allowed hover:z-10 focus:z-10"
                  title="Assign this disc as a Movie (routes feature film to /media/Movies/)"
                >
                  <Clapperboard className="w-3.5 h-3.5 text-slate-300" />
                  <span>Mark as Movie</span>
                </button>

                <button
                  disabled={isQueueBusy}
                  onClick={() => {
                    const longestTrack = [...discTracks].sort((a, b) => (b.duration_seconds || 0) - (a.duration_seconds || 0))[0] || firstTrack;
                    onOpenSplitModal(longestTrack, discTracks);
                  }}
                  className="h-8 relative flex items-center space-x-1 px-2.5 text-xs font-medium bg-black hover:bg-slate-900 text-white border border-slate-700 hover:border-slate-500 rounded-none first:rounded-l-lg last:rounded-r-lg transition shadow-sm disabled:opacity-50 disabled:cursor-not-allowed hover:z-10 focus:z-10"
                  title={`Split track(s) on '${rawLabel}' by chapter markers into discrete episodes`}
                >
                  <FilmCutIcon className="w-3.5 h-3.5 text-slate-300" />
                  <span>Split</span>
                </button>

                {canReidentify && (
                  <>
                    <button
                      onClick={() => onTriggerReidentify({ scope: 'disc', useAi: false, groupKey, discLabel: rawLabel, jobId: firstTrack.job_id, seasonOverride: seasonLock || null })}
                      disabled={isQueueBusy}
                      className="h-8 relative flex items-center space-x-1 px-2.5 text-xs font-medium bg-black hover:bg-slate-900 text-white border border-slate-700 hover:border-slate-500 rounded-none first:rounded-l-lg last:rounded-r-lg transition shadow-sm disabled:opacity-50 disabled:cursor-not-allowed hover:z-10 focus:z-10"
                      title={`Re-run local TVMaze catalog match for '${rawLabel}' (0 API calls)`}
                    >
                      <ListOrdered className={`w-3.5 h-3.5 text-slate-300 ${isDiscCatalogMatching ? 'animate-spin' : ''}`} />
                      <span>Catalog Match Disc</span>
                    </button>

                    <button
                      onClick={() => onTriggerReidentify({ scope: 'disc', useAi: true, groupKey, discLabel: rawLabel, jobId: firstTrack.job_id, seasonOverride: seasonLock || null })}
                      disabled={isQueueBusy}
                      className="h-8 relative overflow-hidden flex items-center space-x-1 px-2.5 text-xs font-medium bg-black hover:bg-slate-900 text-white border border-slate-700 hover:border-slate-500 rounded-none first:rounded-l-lg last:rounded-r-lg transition shadow-sm disabled:opacity-50 disabled:cursor-not-allowed hover:z-10 focus:z-10"
                      title={`Run Gemini AI matching on each track of this disc (${discTracks.length} tracks)`}
                    >
                      {(isDiscAiMatching || isDiscAiComplete) && (
                        <div
                          className={`absolute inset-y-0 left-0 bg-violet-600/70 transition-all duration-300 ease-out ${isDiscAiMatching && (!matchesDiscScope || !reidentifyProgress?.percentage) ? 'animate-pulse' : ''}`}
                          style={{ width: `${discAiPct}%` }}
                        />
                      )}
                      <span className="relative z-10 flex items-center space-x-1">
                        <Sparkles className={`w-3.5 h-3.5 text-slate-300 shrink-0 ${isDiscAiMatching ? 'animate-spin' : ''}`} />
                        <span>
                          {isDiscAiComplete
                            ? '✓ AI Matched!'
                            : isDiscAiMatching
                            ? (matchesDiscScope && reidentifyProgress?.total
                                ? `AI Matching (${reidentifyProgress.current || 0}/${reidentifyProgress.total}) • ${Math.round(discAiPct)}%`
                                : `AI Matching... ${discAiPct > 0 ? `• ${Math.round(discAiPct)}%` : ''}`)
                            : 'AI Match Disc'}
                        </span>
                      </span>
                    </button>
                    {onRevertAiMatch && discRevertableCount > 0 && (
                      <button
                        type="button"
                        onClick={() => onRevertAiMatch({ discLabel: rawLabel, jobId: firstTrack.job_id })}
                        disabled={isQueueBusy}
                        className="h-8 relative flex items-center space-x-1 px-2.5 text-xs font-medium bg-violet-500/15 hover:bg-violet-500/25 text-violet-200 border border-violet-500/40 hover:border-violet-400/70 rounded-none first:rounded-l-lg last:rounded-r-lg transition shadow-sm disabled:opacity-50 disabled:cursor-not-allowed hover:z-10 focus:z-10"
                        title={`Restore ${discRevertableCount} track(s) on this disc back to saved Gemini AI match (0 API calls)`}
                      >
                        <RotateCcw className={`w-3.5 h-3.5 text-violet-300 shrink-0 ${isRevertingAi ? 'animate-spin' : ''}`} />
                        <span>Revert AI ({discRevertableCount})</span>
                      </button>
                    )}
                  </>
                )}
              </div>
            </>
          )}
        </div>
        )}
      </div>

      {/* Holding Banner While Disc Is Still Encoding / AI Matching */}
      {isDiscStillEncoding && (
        <div className={`flex items-center justify-between gap-3 px-5 py-3 bg-amber-500/5 ${!effectiveCollapsed ? 'border-b border-slate-800/70' : ''}`}>
          <div className="flex items-center space-x-2.5 min-w-0 text-xs text-slate-300">
            {encodingTrackCount > 0 ? (
              <Clock className="w-4 h-4 text-amber-400 shrink-0" />
            ) : (
              <Sparkles className="w-4 h-4 text-violet-400 shrink-0 animate-pulse" />
            )}
            <span>
              {encodingTrackCount > 0
                ? `${encodingTrackCount} remaining ${encodingTrackCount === 1 ? 'track' : 'tracks'} still encoding — ${discTracks.length} finished ${discTracks.length === 1 ? 'track is' : 'tracks are'} held until encoding and Auto AI Match complete.`
                : `All tracks transcoded — running disc-level Auto AI Match across ${discTracks.length} ${discTracks.length === 1 ? 'track' : 'tracks'}...`}
            </span>
          </div>
          <button
            type="button"
            onClick={() => setPeekWhileEncoding(v => !v)}
            className="inline-flex items-center space-x-1.5 px-2.5 py-1 text-xs font-medium rounded-lg bg-slate-900 hover:bg-slate-800 text-slate-200 border border-slate-700/80 transition shrink-0"
          >
            {peekWhileEncoding ? (
              <>
                <EyeOff className="w-3.5 h-3.5 text-slate-400" />
                <span>Hide preview</span>
              </>
            ) : (
              <>
                <Eye className="w-3.5 h-3.5 text-slate-400" />
                <span>Preview tracks</span>
              </>
            )}
          </button>
        </div>
      )}

      {/* Track Cards Grid */}
      {!effectiveCollapsed && (() => {
        const { duplicateGroups, regularTracks } = partitionDiscTracksByDuplicates(discTracks, duplicateMap);
        const dupRecommendations = {};
        for (const group of duplicateGroups) {
          const recs = analyzeDuplicateGroupRecommendations(group.tracks, { isMovie: isMovieDisc });
          Object.assign(dupRecommendations, recs);
        }
        const regularMovieRecs = isMovieDisc && regularTracks.length >= 2 && duplicateGroups.length === 0
          ? analyzeDuplicateGroupRecommendations(regularTracks, { isMovie: true })
          : {};
        const handleTrackReidentify = (opts) => onTriggerReidentify({
          ...opts,
          seasonOverride: opts.seasonOverride !== undefined ? opts.seasonOverride : (seasonLock || null),
        });

        const renderTrackCard = (rawTrack, recsMap = {}) => {
          const isTrackExporting = Boolean(
            (exportingTrackIds && exportingTrackIds.has(rawTrack.id)) ||
            isDiscExporting ||
            isGlobalExporting
          );
          if (!isTrackExporting) {
            frozenTracksRef.current[rawTrack.id] = rawTrack;
          }
          const frozenTrack = frozenTracksRef.current[rawTrack.id];
          const track = isTrackExporting && frozenTrack ? frozenTrack : rawTrack;
          const fileSizeBytes = track.file_size_bytes || frozenTrack?.file_size_bytes;
          const form = editForms[track.id];
          const formShow = form?.show_title !== undefined ? form.show_title : (track.canonical_show || '');
          const formSeason = form?.season !== undefined ? form.season : (track.canonical_season || 1);
          const cacheKey = `${formShow}_${formSeason}`;
          const seasonCatalog = episodesCatalog[cacheKey] || [];

          return (
            <StagingTrackCard
              key={track.id}
              track={track}
              fileSizeBytes={fileSizeBytes}
              isTrackExporting={isTrackExporting}
              isDiscStillEncoding={isDiscStillEncoding}
              encodingTrackCount={encodingTrackCount}
              isQueueBusy={isQueueBusy}
              isReidentifying={isReidentifying}
              isEditing={editingId === track.id}
              editForm={form}
              showReasoning={Boolean(showReasoning[track.id])}
              seasonCatalog={seasonCatalog}
              reidentifyingTarget={reidentifyingTarget}
              reidentifyProgress={reidentifyProgress}
              canReidentify={canReidentify}
              canDiscard={canDiscard}
              onEditChange={onEditChange}
              onStartEditing={onStartEditing}
              onCancelEdit={onCancelEdit}
              onSaveEdit={onSaveEdit}
              onSelectEpisodeFromDropdown={onSelectEpisodeFromDropdown}
              onToggleReasoning={onToggleReasoning}
              onTriggerReidentify={handleTrackReidentify}
              onRevertAiMatch={onRevertAiMatch}
              isRevertingAi={isRevertingAi}
              onDiscard={onDiscard}
              onRequestApprove={onRequestApprove}
              onOpenSplitModal={onOpenSplitModal ? () => onOpenSplitModal(track, discTracks) : undefined}
              onOpenPreviewModal={onOpenPreviewModal ? (initialStartSec = 0) => onOpenPreviewModal(track, initialStartSec) : undefined}
              duplicateInfo={duplicateMap?.[track.id] || null}
              isHighlighted={highlightedTrackId === track.id}
              recommendation={recsMap[track.id] || null}
              onKeepOnlyTrack={onKeepOnlyTrack}
            />
          );
        };

        return (
          <div className="p-4 space-y-4">
            {duplicateGroups.map(group => {
              const titlePreview = group.episodeTitles.slice(0, 2).join(' / ');
              return (
                <div
                  key={group.id}
                  className="rounded-xl border border-yellow-500/40 bg-yellow-950/15 overflow-hidden shadow-sm"
                >
                  <div className="flex items-center justify-between flex-wrap gap-2 px-3.5 py-2 bg-yellow-500/10 border-b border-yellow-500/25">
                    <div className="flex items-center space-x-2 min-w-0 flex-wrap gap-y-1">
                      <Copy className="w-3.5 h-3.5 text-yellow-400 shrink-0" />
                      <span className="text-xs font-mono font-bold text-yellow-200">
                        {group.collisionLabels.join(', ')}
                      </span>
                      {titlePreview && (
                        <span className="text-xs text-slate-200 font-medium truncate max-w-md" title={group.episodeTitles.join(' / ')}>
                          — "{titlePreview}"
                        </span>
                      )}
                      <span className="pill-yellow">
                        {group.tracks.length} {group.tracks.length === 1 ? 'Copy' : 'Copies'}
                      </span>
                      {group.hasCrossDiscPeers && (
                        <span className="pill-neutral" title="Also matched on another staged disc">
                          + Other Disc
                        </span>
                      )}
                    </div>
                    <span className="text-[11px] text-yellow-200/75">
                      Compare copies & click Keep This
                    </span>
                  </div>
                  <div className="p-3 grid grid-cols-1 md:grid-cols-2 gap-3">
                    {group.tracks.map(tr => renderTrackCard(tr, dupRecommendations))}
                  </div>
                </div>
              );
            })}

            {regularTracks.length > 0 && (
              <>
                {duplicateGroups.length > 0 && (
                  <div className="flex items-center space-x-2 pt-1">
                    <span className="text-[11px] font-semibold uppercase tracking-wider text-slate-400">
                      Other Tracks ({regularTracks.length})
                    </span>
                    <div className="h-px flex-1 bg-slate-800/80" />
                  </div>
                )}
                <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                  {regularTracks.map(tr => renderTrackCard(tr, regularMovieRecs))}
                </div>
              </>
            )}
          </div>
        );
      })()}
    </div>
  );
}
