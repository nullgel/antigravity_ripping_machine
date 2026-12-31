import React from 'react';
import {
  Sparkles, Check, Clock, Edit2, HelpCircle, ListOrdered, Trash2, Clapperboard, Tv, Folder, Save, X, AlertTriangle, Copy, Play, RotateCcw
} from 'lucide-react';
import FilmCutIcon from '../icons/FilmCutIcon';
import ThumbnailScrubber from '../ThumbnailScrubber';
import { formatFileSize } from '../../utils/formatters';
import { formatDestinationPreview, formatTrackDuration } from '../../utils/stagingHelpers';

function getConfidenceBadge(confidence, isMulti = false) {
  if (isMulti) {
    return (
      <span className="inline-flex flex-col items-center justify-center px-3 py-1 rounded-full text-center font-mono bg-slate-800/90 text-slate-300 border border-slate-700/80 shadow-sm shrink-0">
        <span className="text-[11px] font-bold leading-none">2-Part</span>
        <span className="text-[10px] font-semibold leading-none mt-0.5">Episode</span>
      </span>
    );
  }
  const pct = Math.round((confidence || 0) * 100);
  if (pct >= 90) {
    return (
      <span className="inline-flex flex-col items-center justify-center px-3 py-1 rounded-full text-center font-mono bg-slate-800/90 text-slate-300 border border-slate-700/80 shadow-sm shrink-0">
        <span className="text-[11px] font-bold leading-none">{pct}%</span>
        <span className="text-[10px] font-semibold leading-none mt-0.5">Match</span>
      </span>
    );
  } else if (pct >= 60) {
    return (
      <span className="inline-flex flex-col items-center justify-center px-3 py-1 rounded-full text-center font-mono bg-orange-500/15 text-orange-400 border border-orange-500/30 shadow-sm shrink-0">
        <span className="text-[11px] font-bold leading-none">{pct}%</span>
        <span className="text-[10px] font-semibold leading-none mt-0.5">Moderate</span>
      </span>
    );
  }
  return (
    <span className="inline-flex flex-col items-center justify-center px-3 py-1 rounded-full text-center font-mono bg-rose-500/15 text-rose-300 border border-rose-500/30 shadow-sm shrink-0">
      <span className="text-[11px] font-bold leading-none">{pct}%</span>
      <span className="text-[10px] font-semibold leading-none mt-0.5">Low</span>
    </span>
  );
}

export default function StagingTrackCard({
  track,
  fileSizeBytes,
  isTrackExporting,
  isDiscStillEncoding = false,
  encodingTrackCount = 0,
  isQueueBusy,
  isReidentifying,
  isEditing,
  editForm,
  showReasoning,
  seasonCatalog,
  reidentifyingTarget,
  reidentifyProgress,
  canReidentify,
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
  onDiscard,
  onRequestApprove,
  onOpenSplitModal,
  duplicateInfo,
  onKeepOnlyTrack,
  recommendation,
  onOpenPreviewModal,
  isHighlighted = false,
}) {
  const isMovieTrack = (track.media_type || '').toLowerCase() === 'movie';
  const matchesTrackReidentify = Boolean(
    reidentifyingTarget
      ? (reidentifyingTarget.scope === 'track' && reidentifyingTarget.trackId === track.id)
      : (reidentifyProgress?.is_active && reidentifyProgress?.scope === 'track' && reidentifyProgress?.track_id === track.id)
  );
  const isTrackCatalogMatching = Boolean(
    matchesTrackReidentify && (reidentifyingTarget ? reidentifyingTarget.mode === 'deterministic' : reidentifyProgress?.mode === 'deterministic')
  );
  const isTrackAiMatching = Boolean(
    matchesTrackReidentify && (reidentifyingTarget ? reidentifyingTarget.mode === 'ai' : reidentifyProgress?.mode === 'ai')
  );

  const form = editForm || {
    media_type: track.media_type || 'tv',
    show_title: track.canonical_show || '',
    year: track.year || '',
    season: track.canonical_season || 1,
    episode: track.canonical_episode !== null && track.canonical_episode !== undefined ? track.canonical_episode : 1,
    episode_title: track.canonical_title || '',
    second_episode: track.second_episode || null,
    second_title: track.second_title || null,
    is_extra: isMovieTrack
      ? Boolean(track.canonical_title && track.canonical_title !== track.canonical_show && track.canonical_title.toLowerCase() !== 'movie')
      : (track.canonical_episode === null || track.canonical_episode === undefined)
  };

  const isMulti = !!track.second_episode || track.reasoning?.includes('Double-length') || track.canonical_title?.includes('Farpoint');
  const trackDurStr = formatTrackDuration(track.duration_seconds);
  const anomalyCount = Number(track.playback_anomalies_count || 0);
  const needsFrameCheck = anomalyCount > 0 && !track.frames_checked;
  const isSalvagedTrack = Boolean(track.is_salvaged) || (track.reasoning || '').includes('[HandBrake Read-Error Salvage]');

  return (
    <div
      id={`staging-track-${track.id}`}
      className={`scroll-mt-6 border transition-all duration-300 rounded-xl p-4 flex flex-col justify-between ${
        isHighlighted
          ? 'bg-sky-950/25 border-sky-400/90 ring-2 ring-sky-400/80 shadow-lg shadow-sky-500/20'
          : isTrackExporting
          ? 'bg-slate-950/40 border-slate-800/50 opacity-50 grayscale pointer-events-none select-none'
          : duplicateInfo
          ? 'bg-yellow-950/15 border-yellow-500/50 hover:border-yellow-400/70'
          : needsFrameCheck
          ? 'bg-orange-950/15 border-orange-500/45 hover:border-orange-400/70'
          : 'bg-slate-950/60 border-slate-800/90 hover:border-slate-700'
      }`}
    >
      <div>
        <div className="flex items-start space-x-3.5">
          <ThumbnailScrubber track={track} isInactive={isTrackExporting} className="w-44 h-28 sm:w-48 sm:h-32" />

          <div className="flex-1 min-w-0">
            <div className="flex items-center justify-between mb-1 gap-2">
              <div className="flex items-center space-x-2 flex-wrap gap-y-1">
                <div className="inline-flex items-center -space-x-px rounded-full shadow-sm shrink-0">
                  {isMovieTrack ? (
                    <span className={`inline-flex items-center space-x-1.5 px-2.5 py-0.5 text-[11px] font-mono font-semibold bg-slate-800/90 text-slate-300 border border-slate-700/80 shrink-0 ${(fileSizeBytes || !isTrackExporting) ? 'rounded-l-full' : 'rounded-full'}`}>
                      <Clapperboard className="w-3 h-3 text-slate-400 shrink-0" />
                      <span>Movie</span>
                    </span>
                  ) : (
                    <span className={`inline-flex items-center space-x-1.5 px-2.5 py-0.5 text-[11px] font-mono font-semibold bg-slate-800/90 text-slate-300 border border-slate-700/80 shrink-0 ${(fileSizeBytes || !isTrackExporting) ? 'rounded-l-full' : 'rounded-full'}`}>
                      <Tv className="w-3 h-3 text-slate-400 shrink-0" />
                      <span>TV</span>
                    </span>
                  )}
                  {fileSizeBytes ? (
                    <span className="text-[11px] font-mono font-semibold px-2.5 py-0.5 rounded-r-full bg-slate-900/90 text-slate-300 border border-slate-700/80 shadow-sm shrink-0">
                      {formatFileSize(fileSizeBytes)}
                    </span>
                  ) : !isTrackExporting ? (
                    <span
                      className="text-[11px] font-mono font-semibold px-2.5 py-0.5 rounded-r-full bg-rose-500/15 text-rose-300 border border-rose-500/30 shadow-sm shrink-0 flex items-center space-x-1"
                      title="Source video file is missing on staging disk (possibly interrupted during transcode). Click Discard (trash icon) to clear this record and re-insert the disc to re-rip."
                    >
                      <AlertTriangle className="w-3 h-3 text-rose-400" />
                      <span>Source File Missing</span>
                    </span>
                  ) : null}
                </div>

                <span
                  className="text-[11px] font-mono text-slate-400 uppercase shrink-0 cursor-help border-b border-dotted border-slate-600/70 hover:text-slate-200 transition-colors"
                  title={track.raw_filename ? `Source file: ${track.raw_filename}` : `Track #${track.track_index + 1}`}
                >
                  Track #{track.track_index + 1}
                </span>
                {duplicateInfo && (
                  <>
                    {trackDurStr && (
                      <span className="text-[11px] font-mono text-slate-400 shrink-0">
                        {trackDurStr}
                      </span>
                    )}
                    <span
                      className="pill-yellow"
                      title={`Duplicates ${duplicateInfo.collisionLabels.join(', ')} with ${duplicateInfo.peers.map(p => `Track #${(p.track_index || 0) + 1}`).join(', ')}`}
                    >
                      <Copy className="w-3 h-3 shrink-0" />
                      <span>Duplicate ({duplicateInfo.peers.length + 1}×)</span>
                    </span>
                  </>
                )}
                {recommendation?.isRecommended && (
                  <span
                    className="inline-flex items-center space-x-1 px-2.5 py-0.5 text-[11px] font-mono font-semibold rounded-full bg-emerald-500/20 text-emerald-300 border border-emerald-500/40 shrink-0"
                    title={recommendation.reason ? `Highest-scoring candidate (${recommendation.reason})` : 'Recommended primary version'}
                  >
                    <Check className="w-3 h-3 shrink-0" />
                    <span>{recommendation.badgeLabel || 'Recommended'}</span>
                  </span>
                )}
              </div>
              {getConfidenceBadge(track.confidence, isMulti)}
            </div>

            {!isEditing ? (
              <div>
                <h4 className="text-sm font-semibold text-white truncate">
                  {isMovieTrack ? (
                    <span>{track.canonical_show || 'Unknown Movie'} {track.year ? `(${track.year})` : ''}</span>
                  ) : (
                    <span>
                      {track.canonical_show || 'Unknown Show'} — {track.canonical_episode ? (
                        track.second_episode ? (
                          `S${String(track.canonical_season || 1).padStart(2, '0')}E${String(track.canonical_episode).padStart(2, '0')}-E${String(track.second_episode).padStart(2, '0')}`
                        ) : (
                          `S${String(track.canonical_season || 1).padStart(2, '0')}E${String(track.canonical_episode).padStart(2, '0')}`
                        )
                      ) : 'Extra'}
                    </span>
                  )}
                </h4>
                <p className="text-xs text-slate-300 font-medium truncate mt-0.5">
                  {isMovieTrack ? (
                    track.canonical_title && track.canonical_title !== track.canonical_show && track.canonical_title.toLowerCase() !== 'movie' ? (
                      `Special Feature: "${track.canonical_title}"`
                    ) : (
                      <span className="text-slate-300 font-medium">Main Feature Film</span>
                    )
                  ) : (
                    `"${(() => {
                      if (!track.canonical_episode) return 'Special Feature';
                      const t1 = track.canonical_title || `Episode ${track.canonical_episode}`;
                      if (track.second_episode) {
                        if (!track.second_title || track.canonical_title?.toLowerCase() === track.second_title?.toLowerCase()) {
                          return `${t1} (Parts 1 & 2)`;
                        }
                        return `${t1} & ${track.second_title}`;
                      }
                      return t1;
                    })()}"`
                  )}
                </p>
                {(() => {
                  const destPreview = formatDestinationPreview(track);
                  const rootFolder = destPreview.split('/')[0] || (isMovieTrack ? 'Movies' : 'Television');
                  return (
                    <div
                      className="mt-1 text-[11px] font-mono text-slate-400 flex items-center space-x-1.5 cursor-help"
                      title={destPreview}
                    >
                      <Folder className="w-3.5 h-3.5 text-slate-400 shrink-0" />
                      <span className="font-semibold text-slate-300">{rootFolder}</span>
                    </div>
                  );
                })()}
                {anomalyCount > 0 ? (
                  needsFrameCheck ? (
                    <button
                      type="button"
                      disabled={!fileSizeBytes || isQueueBusy || isTrackExporting || !onOpenPreviewModal}
                      onClick={() => onOpenPreviewModal && onOpenPreviewModal(track.first_anomaly_seek_sec ?? 0)}
                      className="mt-1.5 inline-flex items-center space-x-1.5 px-2.5 py-0.5 rounded-full text-[11px] font-mono font-semibold bg-orange-500/15 hover:bg-orange-500/25 text-orange-300 border border-orange-500/45 transition disabled:opacity-50 max-w-full"
                      title={track.playback_anomalies_summary ? `Click to jump straight to bad spot: ${track.playback_anomalies_summary}` : 'Click to inspect potential dropped frames'}
                    >
                      <AlertTriangle className="w-3 h-3 text-orange-400 shrink-0" />
                      <span className="truncate">
                        Check Frames • {track.playback_anomalies_summary || `${anomalyCount} spot${anomalyCount === 1 ? '' : 's'}`}
                      </span>
                    </button>
                  ) : (
                    <button
                      type="button"
                      disabled={!fileSizeBytes || isQueueBusy || isTrackExporting || !onOpenPreviewModal}
                      onClick={() => onOpenPreviewModal && onOpenPreviewModal(track.first_anomaly_seek_sec ?? 0)}
                      className="mt-1.5 inline-flex items-center space-x-1.5 px-2.5 py-0.5 rounded-full text-[11px] font-mono font-semibold bg-emerald-500/10 hover:bg-emerald-500/20 text-emerald-300 border border-emerald-500/35 transition disabled:opacity-50"
                      title={track.playback_anomalies_summary ? `Frames marked checked (${track.playback_anomalies_summary}) — click to re-open` : 'Frames marked checked — click to re-open'}
                    >
                      <Check className="w-3 h-3 text-emerald-400 shrink-0" />
                      <span>Frames Checked</span>
                    </button>
                  )
                ) : isSalvagedTrack ? (
                  <div
                    className="mt-1 text-[11px] font-mono text-slate-400 flex items-center space-x-1.5 cursor-help"
                    title="Salvaged directly from disc via HandBrake after MakeMKV read errors — spot-check playback around damaged sectors"
                  >
                    <AlertTriangle className="w-3.5 h-3.5 text-slate-400 shrink-0" />
                    <span>Handbrake fallback</span>
                    {track.anomalies_scanned && (
                      <span className="text-emerald-400 font-semibold">• 0 drops</span>
                    )}
                  </div>
                ) : null}
                {(trackDurStr || track.chapter_count !== null && track.chapter_count !== undefined || track.audio_summary || track.subtitle_count !== null && track.subtitle_count !== undefined || track.video_resolution || track.source_file) && (
                  <div className="mt-1.5 flex items-center flex-wrap gap-1.5">
                    {!duplicateInfo && trackDurStr && (
                      <span className="inline-flex items-center px-2 py-0.5 text-[10px] font-mono font-medium rounded-md bg-slate-900/90 text-slate-300 border border-slate-800">
                        {trackDurStr}
                      </span>
                    )}
                    {track.chapter_count !== null && track.chapter_count !== undefined && (
                      <span
                        className={`inline-flex items-center px-2 py-0.5 text-[10px] font-mono font-semibold rounded-md border ${
                          track.chapter_count === 0
                            ? 'bg-amber-500/15 text-amber-300 border-amber-500/35'
                            : 'bg-slate-900/90 text-slate-300 border-slate-800'
                        }`}
                        title={
                          track.chapter_count === 0
                            ? '0 chapters — often a raw .m2ts stream duplicate without menu/chapter markers'
                            : `${track.chapter_count} embedded chapter markers`
                        }
                      >
                        {track.chapter_count} ch
                      </span>
                    )}
                    {track.audio_summary && (
                      <span
                        className="inline-flex items-center px-2 py-0.5 text-[10px] font-mono font-medium rounded-md bg-slate-900/90 text-slate-300 border border-slate-800"
                        title={
                          track.audio_track_count > 1
                            ? `Primary audio: ${track.audio_summary} (${track.audio_track_count} audio tracks)`
                            : `Primary audio: ${track.audio_summary}`
                        }
                      >
                        {track.audio_summary}
                      </span>
                    )}
                    {typeof track.subtitle_count === 'number' && track.subtitle_count > 0 && (
                      <span className="inline-flex items-center px-2 py-0.5 text-[10px] font-mono font-medium rounded-md bg-slate-900/90 text-slate-300 border border-slate-800">
                        {track.subtitle_count} {track.subtitle_count === 1 ? 'sub' : 'subs'}
                      </span>
                    )}
                    {track.video_resolution && (
                      <span className="inline-flex items-center px-2 py-0.5 text-[10px] font-mono font-medium rounded-md bg-slate-900/90 text-slate-400 border border-slate-800">
                        {track.video_resolution}
                      </span>
                    )}
                    {track.source_file && (
                      <span
                        className="inline-flex items-center px-2 py-0.5 text-[10px] font-mono font-medium rounded-md bg-slate-900/90 text-slate-400 border border-slate-800"
                        title={`Disc playlist / stream source: ${track.source_file}`}
                      >
                        {track.source_file}
                      </span>
                    )}
                  </div>
                )}
              </div>
            ) : (
              <div className="space-y-2 mt-1">
                {/* Type Selector */}
                <div className="flex items-center space-x-1 p-0.5 bg-slate-900 border border-slate-700/80 rounded-lg w-fit">
                  <button
                    type="button"
                    onClick={() => onEditChange(track.id, 'media_type', 'tv')}
                    className={`flex items-center space-x-1 px-2 py-0.5 text-xs font-semibold rounded transition ${
                      form.media_type === 'tv'
                        ? 'bg-black text-white shadow-sm border border-slate-600'
                        : 'border border-transparent text-slate-400 hover:text-white'
                    }`}
                  >
                    <Tv className="w-3 h-3" />
                    <span>TV Episode</span>
                  </button>
                  <button
                    type="button"
                    onClick={() => onEditChange(track.id, 'media_type', 'movie')}
                    className={`flex items-center space-x-1 px-2 py-0.5 text-xs font-semibold rounded transition ${
                      form.media_type === 'movie'
                        ? 'bg-black text-white shadow-sm border border-slate-600'
                        : 'border border-transparent text-slate-400 hover:text-white'
                    }`}
                  >
                    <Clapperboard className="w-3 h-3" />
                    <span>Movie</span>
                  </button>
                </div>

                {form.media_type === 'movie' ? (
                  <div className="space-y-1.5">
                    <div className="flex space-x-1.5">
                      <input
                        type="text"
                        value={form.show_title}
                        onChange={e => onEditChange(track.id, 'show_title', e.target.value)}
                        placeholder="Movie Title (e.g. Deadpool)"
                        className="flex-1 bg-slate-900 border border-slate-700 rounded px-2 py-1 text-xs text-white focus:outline-none focus:border-orange-500"
                      />
                      <input
                        type="number"
                        value={form.year}
                        onChange={e => onEditChange(track.id, 'year', e.target.value ? parseInt(e.target.value) : '')}
                        placeholder="Year"
                        className="w-16 bg-slate-900 border border-slate-700 rounded px-1.5 py-1 text-xs text-white text-center focus:outline-none focus:border-orange-500"
                      />
                    </div>
                    <div className="flex items-center space-x-2">
                      <label className="flex items-center space-x-1.5 text-xs text-slate-300 cursor-pointer">
                        <input
                          type="checkbox"
                          checked={Boolean(form.is_extra)}
                          onChange={e => {
                            const checked = e.target.checked;
                            onEditChange(track.id, 'is_extra', checked);
                            if (!checked) {
                              onEditChange(track.id, 'episode_title', form.show_title);
                            } else if (!form.episode_title || form.episode_title === form.show_title) {
                              onEditChange(track.id, 'episode_title', 'Behind the Scenes');
                            }
                          }}
                          className="rounded border-slate-700 text-orange-600 focus:ring-orange-500 bg-slate-800"
                        />
                        <span className="text-[11px] text-slate-400">Bonus Extra / Featurette</span>
                      </label>
                      {form.is_extra && (
                        <input
                          type="text"
                          value={form.episode_title}
                          onChange={e => onEditChange(track.id, 'episode_title', e.target.value)}
                          placeholder="Extra Title (e.g. Deleted Scenes)"
                          className="flex-1 bg-slate-900 border border-slate-700 rounded px-2 py-1 text-xs text-white focus:outline-none focus:border-orange-500"
                        />
                      )}
                    </div>
                  </div>
                ) : (
                  <div className="space-y-1.5">
                    <input
                      type="text"
                      value={form.show_title}
                      onChange={e => onEditChange(track.id, 'show_title', e.target.value)}
                      placeholder="Show Title"
                      className="w-full bg-slate-900 border border-slate-700 rounded px-2 py-1 text-xs text-white focus:outline-none focus:border-orange-500"
                    />

                    {seasonCatalog.length > 0 && (
                      <select
                        onChange={e => onSelectEpisodeFromDropdown(track.id, e.target.value, seasonCatalog)}
                        value={form.episode || ''}
                        className="w-full bg-slate-900 border border-slate-700 rounded px-2 py-1 text-xs text-slate-300 focus:outline-none focus:border-orange-500"
                      >
                        <option value="">-- Choose from Catalog --</option>
                        {seasonCatalog.map(e => (
                          <option key={e.episode} value={e.episode}>
                            E{String(e.episode).padStart(2, '0')}: {e.title}
                          </option>
                        ))}
                      </select>
                    )}

                    <div className="space-y-1.5">
                      <div className="flex space-x-1.5">
                        <input
                          type="number"
                          value={form.season}
                          onChange={e => onEditChange(track.id, 'season', parseInt(e.target.value) || 1)}
                          className="w-12 bg-slate-900 border border-slate-700 rounded px-1.5 py-1 text-xs text-white text-center focus:outline-none focus:border-orange-500"
                          placeholder="S"
                          title="Season number"
                        />
                        <input
                          type="number"
                          value={form.episode}
                          onChange={e => onEditChange(track.id, 'episode', parseInt(e.target.value) || 1)}
                          className="w-12 bg-slate-900 border border-slate-700 rounded px-1.5 py-1 text-xs text-white text-center focus:outline-none focus:border-orange-500"
                          placeholder="E"
                          title="Episode number"
                        />
                        <input
                          type="text"
                          value={form.episode_title}
                          onChange={e => onEditChange(track.id, 'episode_title', e.target.value)}
                          className="flex-1 bg-slate-900 border border-slate-700 rounded px-2 py-1 text-xs text-white focus:outline-none focus:border-orange-500"
                          placeholder="Title"
                          title="Episode title"
                        />
                      </div>

                      {form.second_episode ? (
                        <div className="flex space-x-1.5 items-center">
                          <span className="w-12 text-[10px] text-slate-400 text-center font-mono font-semibold">Part 2</span>
                          <input
                            type="number"
                            value={form.second_episode || ''}
                            onChange={e => onEditChange(track.id, 'second_episode', e.target.value ? parseInt(e.target.value) : null)}
                            className="w-12 bg-slate-900 border border-slate-700 rounded px-1.5 py-1 text-xs text-white text-center focus:outline-none focus:border-orange-500"
                            placeholder="E2"
                            title="Second episode number"
                          />
                          <input
                            type="text"
                            value={form.second_title || ''}
                            onChange={e => onEditChange(track.id, 'second_title', e.target.value)}
                            className="flex-1 bg-slate-900 border border-slate-700 rounded px-2 py-1 text-xs text-white focus:outline-none focus:border-orange-500"
                            placeholder="Second Title (e.g. Down the Hatch)"
                          />
                          <button
                            type="button"
                            onClick={() => {
                              onEditChange(track.id, 'second_episode', null);
                              onEditChange(track.id, 'second_title', null);
                            }}
                            className="p-1 text-slate-500 hover:text-rose-400 rounded transition"
                            title="Remove second episode part"
                          >
                            <X className="w-3.5 h-3.5" />
                          </button>
                        </div>
                      ) : (
                        <div className="flex justify-end">
                          <button
                            type="button"
                            onClick={() => {
                              onEditChange(track.id, 'second_episode', (parseInt(form.episode) || 1) + 1);
                              onEditChange(track.id, 'second_title', '');
                            }}
                            className="text-[11px] text-orange-400 hover:text-orange-300 font-medium transition"
                          >
                            + Add Second Episode (2-Part)
                          </button>
                        </div>
                      )}
                    </div>
                  </div>
                )}

                {/* Destination preview in edit mode */}
                <div className="bg-slate-900/90 border border-slate-800 rounded px-2 py-1 text-[10px] font-mono text-slate-400 truncate flex items-center space-x-1" title={formatDestinationPreview(track, form)}>
                  <span className="text-slate-500 font-semibold shrink-0">Plex Dest:</span>
                  <span className="text-orange-400 truncate">{formatDestinationPreview(track, form)}</span>
                </div>
              </div>
            )}
          </div>
        </div>

        {duplicateInfo && !isEditing && (
          <div className="mt-2.5 flex items-center justify-between gap-2 px-2.5 py-2 rounded-lg bg-yellow-500/10 border border-yellow-500/35 text-[11px]">
            <div className="min-w-0 text-yellow-200/90 leading-snug space-y-0.5">
              <div>
                <span className="font-semibold text-yellow-300">{duplicateInfo.collisionLabels.join(', ')}</span>
                <span className="text-yellow-200/80"> also on </span>
                <span className="font-mono text-yellow-100">
                  {duplicateInfo.peers.map(p => {
                    const pDur = formatTrackDuration(p.duration_seconds);
                    const crossDisc = p.disc_label && p.disc_label !== track.disc_label ? ` (${p.disc_label})` : '';
                    return `Track #${(p.track_index || 0) + 1}${crossDisc}${pDur ? ` ${pDur}` : ''}`;
                  }).join(', ')}
                </span>
              </div>
              {recommendation && !recommendation.isRecommended && recommendation.reason && (
                <div className="text-[11px] text-yellow-300/90 font-medium">
                  {recommendation.reason}
                </div>
              )}
            </div>
            {canDiscard && onKeepOnlyTrack && (
              <button
                type="button"
                disabled={isQueueBusy || isTrackExporting}
                onClick={() => onKeepOnlyTrack(track, duplicateInfo.peers)}
                className="shrink-0 px-2 py-1 text-[11px] font-semibold rounded bg-yellow-500/20 hover:bg-yellow-500/35 text-yellow-200 border border-yellow-500/40 transition disabled:opacity-40 disabled:cursor-not-allowed"
                title="Keep this track and discard its duplicate copy from staging"
              >
                Keep This
              </button>
            )}
          </div>
        )}

        {!duplicateInfo && !isEditing && recommendation && !recommendation.isRecommended && recommendation.reason && (
          <div className="mt-2 text-[11px] text-slate-400 bg-slate-900/80 border border-slate-800 rounded-md px-2.5 py-1">
            {recommendation.reason}
          </div>
        )}

        {track.reasoning && (
          <div className="mt-2.5">
            <button
              onClick={() => onToggleReasoning(track.id)}
              className="text-[11px] text-slate-400 hover:text-slate-300 flex items-center space-x-1"
            >
              <HelpCircle className="w-3 h-3 text-slate-500" />
              <span>{showReasoning ? 'Hide match reasoning' : 'View match reasoning'}</span>
            </button>
            {showReasoning && (
              <p className="text-[11px] text-slate-400 bg-slate-950 p-2 rounded mt-1 border border-slate-800 font-mono">
                {track.reasoning}
              </p>
            )}
          </div>
        )}
      </div>

      <div className="flex items-center justify-between mt-3 pt-2.5 border-t border-slate-800/80">
        <div className="flex items-center space-x-2">
          {canReidentify && !isEditing && (
            <div className="inline-flex items-center -space-x-px rounded shadow-sm">
              <button
                onClick={() => onTriggerReidentify({ scope: 'track', useAi: false, trackId: track.id })}
                disabled={isQueueBusy || isTrackExporting}
                className="relative flex items-center space-x-1 px-2.5 py-1 text-[11px] font-medium bg-black hover:bg-slate-900 text-white border border-slate-700 hover:border-slate-500 rounded-none first:rounded-l last:rounded-r transition disabled:opacity-50 disabled:cursor-not-allowed hover:z-10 focus:z-10"
                title="Re-match track via local TV catalog (0 API calls)"
              >
                <ListOrdered className={`w-3.5 h-3.5 text-slate-300 ${isTrackCatalogMatching ? 'animate-spin' : ''}`} />
                <span>Catalog Match</span>
              </button>
              <button
                onClick={() => onTriggerReidentify({ scope: 'track', useAi: true, trackId: track.id })}
                disabled={isQueueBusy || isTrackExporting}
                className="relative flex items-center space-x-1 px-2.5 py-1 text-[11px] font-medium bg-black hover:bg-slate-900 text-white border border-slate-700 hover:border-slate-500 rounded-none first:rounded-l last:rounded-r transition disabled:opacity-50 disabled:cursor-not-allowed hover:z-10 focus:z-10"
                title="AI Match this single track with Gemini (1 API call - inspects subtitles & frames)"
              >
                <Sparkles className={`w-3.5 h-3.5 text-slate-300 ${isTrackAiMatching ? 'animate-spin' : ''}`} />
                <span>AI Match</span>
              </button>
            </div>
          )}
          {onRevertAiMatch && !isEditing && track.can_revert_ai_match && (
            <button
              type="button"
              onClick={() => onRevertAiMatch({ trackId: track.id })}
              disabled={isQueueBusy || isTrackExporting}
              className="flex items-center space-x-1 px-2.5 py-1 text-[11px] font-medium bg-violet-500/15 hover:bg-violet-500/25 text-violet-200 border border-violet-500/40 hover:border-violet-400/70 rounded transition disabled:opacity-50 disabled:cursor-not-allowed"
              title={track.ai_snapshot_summary ? `Revert to saved AI match: ${track.ai_snapshot_summary}` : 'Revert to saved Gemini AI match (0 API calls)'}
            >
              <RotateCcw className={`w-3.5 h-3.5 text-violet-300 shrink-0 ${isRevertingAi ? 'animate-spin' : ''}`} />
              <span>Revert AI</span>
            </button>
          )}
        </div>

        <div className="flex items-center space-x-2">
          {onOpenPreviewModal && !isEditing && (
            <button
              type="button"
              disabled={!fileSizeBytes || isQueueBusy || isTrackExporting}
              onClick={() => onOpenPreviewModal(0)}
              className="p-1.5 text-slate-400 hover:text-sky-400 rounded hover:bg-slate-800 transition disabled:opacity-40 disabled:cursor-not-allowed"
              title={!fileSizeBytes ? "Source file is missing from staging disk" : "Preview video/audio snippet & inspect chapters/streams"}
            >
              <Play className="w-4 h-4" />
            </button>
          )}
          {onOpenSplitModal && !isEditing && (
            <button
              type="button"
              disabled={!fileSizeBytes || isQueueBusy || isTrackExporting}
              onClick={onOpenSplitModal}
              className="p-1.5 text-slate-400 hover:text-cyan-400 rounded hover:bg-slate-800 transition disabled:opacity-40 disabled:cursor-not-allowed"
              title={!fileSizeBytes ? "Source file is missing from staging disk" : "Split this track by chapter markers"}
            >
              <FilmCutIcon className="w-4 h-4" />
            </button>
          )}
          {!isEditing ? (
            <button
              disabled={isQueueBusy || isTrackExporting}
              onClick={() => onStartEditing(track)}
              className="p-1.5 text-slate-400 hover:text-white rounded hover:bg-slate-800 transition disabled:opacity-40 disabled:cursor-not-allowed"
              title="Manual Edit"
            >
              <Edit2 className="w-4 h-4" />
            </button>
          ) : (
            <div className="flex items-center space-x-1.5">
              <button
                disabled={isQueueBusy || isTrackExporting}
                onClick={onCancelEdit}
                className="text-xs text-slate-400 hover:text-white px-2 py-1 rounded disabled:opacity-40 disabled:cursor-not-allowed"
              >
                Cancel
              </button>
              <button
                disabled={isQueueBusy || isTrackExporting}
                onClick={() => onSaveEdit(track.id)}
                className="flex items-center space-x-1 text-xs bg-slate-800 hover:bg-slate-700 text-white border border-slate-700 px-2.5 py-1 rounded font-medium transition disabled:opacity-40 disabled:cursor-not-allowed"
              >
                <Save className="w-3 h-3" />
                <span>Save</span>
              </button>
            </div>
          )}
          {canDiscard && !isEditing && (
            <button
              disabled={isQueueBusy || isTrackExporting}
              onClick={() => {
                const trackTitle = track.canonical_title || track.raw_filename || `Track #${track.track_index + 1}`;
                if (window.confirm(`Discard "${trackTitle}" from staging? This will delete the staged files to make way for a clean re-rip.`)) {
                  onDiscard(track.id);
                }
              }}
              className="p-1.5 text-slate-400 hover:text-red-400 rounded hover:bg-slate-800 transition disabled:opacity-40 disabled:cursor-not-allowed"
              title="Discard this track from staging (deletes file to make way for re-rip)"
            >
              <Trash2 className="w-4 h-4" />
            </button>
          )}
          <button
            disabled={!fileSizeBytes || isTrackExporting || isQueueBusy || isDiscStillEncoding}
            title={
              !fileSizeBytes
                ? "Source file is missing from staging disk. Use Discard (trash icon) to clear this record and re-insert the disc to re-rip."
                : isTrackExporting
                ? "Moving track to Plex library..."
                : isDiscStillEncoding
                ? (encodingTrackCount > 0
                    ? "Waiting for remaining tracks on this disc to finish encoding"
                    : "Waiting for disc-level Auto AI Match to finish")
                : isReidentifying
                ? "Identification in progress..."
                : undefined
            }
            onClick={() => {
              if (!fileSizeBytes || isTrackExporting || isQueueBusy || isDiscStillEncoding) return;
              let payload = null;
              let activeForm = null;
              if (isEditing) {
                const isMovie = form.media_type === 'movie';
                activeForm = form;
                payload = {
                  media_type: form.media_type,
                  show_title: form.show_title,
                  year: form.year ? parseInt(form.year) : null,
                  season: isMovie ? 1 : (parseInt(form.season) || 1),
                  episode: isMovie ? null : (parseInt(form.episode) || 1),
                  episode_title: isMovie
                    ? (form.is_extra ? (form.episode_title || 'Special Feature') : form.show_title)
                    : form.episode_title,
                  second_episode: isMovie ? null : form.second_episode,
                  second_title: isMovie ? null : form.second_title
                };
              }
              const destPreview = formatDestinationPreview(track, activeForm);
              onRequestApprove({
                type: 'track',
                track,
                payload,
                destPreview
              });
            }}
            className={`flex items-center space-x-1 px-3 py-1.5 ${
              !fileSizeBytes || isTrackExporting || isQueueBusy || isDiscStillEncoding
                ? 'bg-slate-800 text-slate-500 border border-slate-700/50 opacity-60 cursor-not-allowed'
                : 'bg-black hover:bg-slate-900 text-white border border-slate-700 hover:border-slate-500 shadow-sm'
            } rounded-lg text-xs font-semibold transition`}
          >
            {isDiscStillEncoding && !isTrackExporting ? (
              <Clock className="w-3.5 h-3.5" />
            ) : (
              <Check className="w-3.5 h-3.5" />
            )}
            <span>Approve</span>
          </button>
        </div>
      </div>
    </div>
  );
}
