import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { Sparkles, CheckCheck, Clock, ListOrdered, Copy, RotateCcw } from 'lucide-react';
import MovieTicketIcon from './icons/MovieTicketIcon';
import SplitTrackModal from './SplitTrackModal';
import ApproveConfirmModal from './staging/ApproveConfirmModal';
import OverwriteConfirmModal from './staging/OverwriteConfirmModal';
import PlexOrderingModal from './staging/PlexOrderingModal';
import AiMatchAllModal from './staging/AiMatchAllModal';
import CatalogMatchAllModal from './staging/CatalogMatchAllModal';
import SeriesProgressCard from './staging/SeriesProgressCard';
import TrackShowPicker from './staging/TrackShowPicker';
import StagingDiscGroup from './staging/StagingDiscGroup';
import TrackPreviewModal from './staging/TrackPreviewModal';
import { dismissSeriesProgressApi } from '../api/agrmApi';
import { formatFileSize } from '../utils/formatters';
import {
  sanitizeFilename,
  combineEpisodeTitles,
  formatDestinationPreview,
  getDiscMediaFormat,
  groupAndDeduplicateTracks,
  computeDuplicateTracksMap,
} from '../utils/stagingHelpers';

export { sanitizeFilename, combineEpisodeTitles, formatDestinationPreview };

export default function StagingQueue({
  tracks,
  transcodeQueue = [],
  activeJobs = {},
  onApprove,
  onReidentify,
  onRevertAiMatch,
  onBulkAssign,
  onApproveAll,
  onDiscard,
  onUpdate,
  exportProgress,
  exportProgressMap,
  exportingTrackIds,
  isReidentifying: externalIsReidentifying,
  reidentifyProgress,
  settings,
  onUpdateSettings
}) {
  const [editingId, setEditingId] = useState(null);
  const [editForms, setEditForms] = useState({});
  const [showReasoning, setShowReasoning] = useState({});
  const [internalIsReidentifying, setInternalIsReidentifying] = useState(false);
  const [isRevertingAi, setIsRevertingAi] = useState(false);
  const [reidentifyingTarget, setReidentifyingTarget] = useState(null);
  const isReidentifying = Boolean(
    (externalIsReidentifying !== undefined ? externalIsReidentifying : internalIsReidentifying) ||
    internalIsReidentifying ||
    reidentifyProgress?.is_active
  );
  const [discStartEps, setDiscStartEps] = useState({});
  const [discMovieForms, setDiscMovieForms] = useState({});
  const [discSeasonLocks, setDiscSeasonLocks] = useState({});
  const [episodesCatalog, setEpisodesCatalog] = useState({});
  const [approvingDiscKeys, setApprovingDiscKeys] = useState(() => new Set());
  const [approvingSeasonKeys, setApprovingSeasonKeys] = useState(() => new Set());
  const [isGlobalApproving, setIsGlobalApproving] = useState(false);
  const [splittingDisc, setSplittingDisc] = useState(null);
  const [previewTrack, setPreviewTrack] = useState(null);
  const [previewInitialStartSec, setPreviewInitialStartSec] = useState(0);
  const [confirmApproveModal, setConfirmApproveModal] = useState(null);
  const [plexOrderingModal, setPlexOrderingModal] = useState(null);
  const [overwriteModalQueue, setOverwriteModalQueue] = useState([]);
  const overwriteModal = overwriteModalQueue[0] || null;
  const enqueueOverwriteModal = (entry) => setOverwriteModalQueue(prev => [...prev, entry]);
  const dismissOverwriteModal = () => setOverwriteModalQueue(prev => prev.slice(1));
  const [isAiMatchAllModalOpen, setIsAiMatchAllModalOpen] = useState(false);
  const [isCatalogMatchAllModalOpen, setIsCatalogMatchAllModalOpen] = useState(false);
  const [showDuplicatesOnly, setShowDuplicatesOnly] = useState(false);
  const [collapsedDiscs, setCollapsedDiscs] = useState({});
  const [seriesProgress, setSeriesProgress] = useState([]);
  const [highlightedTrackId, setHighlightedTrackId] = useState(null);
  const highlightTimerRef = React.useRef(null);
  const scrollTimerRef = React.useRef(null);
  const frozenTracksRef = React.useRef({});

  useEffect(() => {
    return () => {
      if (highlightTimerRef.current) clearTimeout(highlightTimerRef.current);
      if (scrollTimerRef.current) clearTimeout(scrollTimerRef.current);
    };
  }, []);

  const toggleDiscCollapse = (groupKey) => {
    setCollapsedDiscs(prev => ({
      ...prev,
      [groupKey]: !prev[groupKey],
    }));
  };

  const encodingCountByJobId = useMemo(() => {
    const counts = {};
    for (const item of (transcodeQueue || [])) {
      const jid = item?.job_id;
      if (jid) {
        counts[jid] = (counts[jid] || 0) + 1;
      }
    }
    return counts;
  }, [transcodeQueue]);

  const tvSignature = useMemo(() => {
    return (tracks || [])
      .filter(t => (t?.media_type || 'tv').toLowerCase() !== 'movie')
      .map(t => `${t.id}|${t.canonical_show || ''}|${t.canonical_season || ''}|${t.canonical_episode ?? ''}|${t.second_episode ?? ''}|${t.disc_label || ''}|${t.frames_checked ? 1 : 0}|${t.playback_anomalies_count || 0}`)
      .sort()
      .join(';');
  }, [tracks]);

  const fetchSeriesProgress = useCallback(async (signal = undefined) => {
    try {
      const res = await fetch('/api/staging/series-progress', signal ? { signal } : undefined);
      if (res.ok) {
        const data = await res.json();
        if ((!signal || !signal.aborted) && Array.isArray(data)) {
          setSeriesProgress(data);
        }
      }
    } catch (err) {
      if (err?.name !== 'AbortError') {
        console.error('Failed to load staging series progress:', err);
      }
    }
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    const timer = setTimeout(() => {
      fetchSeriesProgress(controller.signal);
    }, 200);

    return () => {
      clearTimeout(timer);
      controller.abort();
    };
  }, [tvSignature, fetchSeriesProgress]);

  const handleDismissSeries = useCallback(async (showTitle) => {
    try {
      const res = await dismissSeriesProgressApi(showTitle);
      if (res.ok) {
        await fetchSeriesProgress();
      }
    } catch (err) {
      console.error('Failed to dismiss tracked series:', err);
    }
  }, [fetchSeriesProgress]);

  const hasCheckingDiscRelease = useMemo(
    () => (seriesProgress || []).some(item => item?.disc_release?.status === 'checking'),
    [seriesProgress],
  );

  useEffect(() => {
    if (!hasCheckingDiscRelease) return;
    const controller = new AbortController();
    const timer = setTimeout(() => {
      fetchSeriesProgress(controller.signal);
    }, 2500);
    return () => {
      clearTimeout(timer);
      controller.abort();
    };
  }, [hasCheckingDiscRelease, fetchSeriesProgress]);

  const triggerReidentify = async ({ scope, useAi, groupKey = null, discLabel = null, jobId = null, trackId = null, onlyUnmatched = null, seasonOverride = null }) => {
    if (!onReidentify) return;
    const mode = useAi ? 'ai' : 'deterministic';
    setReidentifyingTarget({ scope, mode, groupKey, discLabel, jobId, trackId });
    setInternalIsReidentifying(true);
    try {
      await onReidentify({ discLabel, jobId, trackId, useAi, onlyUnmatched, seasonOverride });
    } finally {
      setInternalIsReidentifying(false);
      setReidentifyingTarget(null);
    }
  };

  const triggerRevertAiMatch = async (opts = {}) => {
    if (!onRevertAiMatch) return;
    setIsRevertingAi(true);
    try {
      await onRevertAiMatch(opts);
    } finally {
      setIsRevertingAi(false);
    }
  };

  if (!tracks || tracks.length === 0) {
    return (
      <section className="bg-surface-925/95 border border-slate-800/90 rounded-2xl p-5 shadow-xl space-y-4">
        <div className="flex items-center justify-between pb-3 border-b border-slate-800/60 flex-wrap gap-3">
          <div className="flex items-center space-x-3">
            <div className="p-2 bg-surface-800 rounded-xl border border-slate-700/60 text-slate-400 shrink-0 flex items-center justify-center">
              <MovieTicketIcon className="w-5 h-5" />
            </div>
            <div>
              <h2 className="text-base font-bold text-white tracking-wide">Review & Staging Queue</h2>
              <p className="text-xs text-slate-400">Staged tracks ready for Plex library export</p>
            </div>
          </div>
          <TrackShowPicker onTracked={() => fetchSeriesProgress()} />
        </div>
        <SeriesProgressCard
          seriesList={seriesProgress}
          onRefreshSeriesProgress={() => fetchSeriesProgress()}
          onDismissSeries={handleDismissSeries}
        />
        <div className={seriesProgress.length > 0 ? 'py-8 text-center' : 'py-12 text-center'}>
          <MovieTicketIcon className="w-12 h-12 text-slate-600 mx-auto mb-3" />
          <h3 className="text-slate-300 font-medium text-base">Staging Queue is Empty</h3>
          <p className="text-xs text-slate-500 max-w-sm mx-auto mt-1">
            When discs are ripped and transcoded, tracks will appear here grouped by disc with deterministic catalog matches for 1-click review.
          </p>
        </div>
      </section>
    );
  }

  const { discs, jobsByLabel } = groupAndDeduplicateTracks(tracks);
  const allUniqueTracks = Object.values(discs).flatMap(list => list);
  const totalUniqueTracks = allUniqueTracks.length;
  const isJobStillEncoding = (jobId, sampleTrack = null) => {
    const encCount = jobId ? (encodingCountByJobId[jobId] || 0) : 0;
    const activeDiscJob = jobId ? activeJobs?.[jobId] : null;
    const statusFromTrack = (sampleTrack?.job_status || '').toLowerCase();
    return Boolean(
      encCount > 0 ||
      statusFromTrack === 'transcoding' ||
      (activeDiscJob && ['ripping', 'transcoding', 'processing', 'awaiting_profile'].includes(activeDiscJob.status))
    );
  };
  const readyUniqueTracks = allUniqueTracks.filter(t => !isJobStillEncoding(t.job_id, t));
  const normSeriesKey = (s) => (s || '').toLowerCase().replace(/[^a-z0-9]/g, '');
  const stagedByShowSeason = {};
  for (const t of allUniqueTracks) {
    if ((t?.media_type || 'tv').toLowerCase() === 'movie') continue;
    const sKey = normSeriesKey(t.canonical_show);
    if (!sKey) continue;
    const seasonKey = `${sKey}::${Number(t.canonical_season || 1)}`;
    if (!stagedByShowSeason[seasonKey]) {
      stagedByShowSeason[seasonKey] = { totalCount: 0, readyTracks: [], encodingCount: 0 };
    }
    stagedByShowSeason[seasonKey].totalCount += 1;
    if (isJobStillEncoding(t.job_id, t)) {
      stagedByShowSeason[seasonKey].encodingCount += 1;
    } else {
      stagedByShowSeason[seasonKey].readyTracks.push(t);
    }
  }
  const readyDiscCount = Object.values(discs).filter(list => !isJobStillEncoding(list[0]?.job_id, list[0])).length;
  const encodingDiscCount = Object.keys(discs).length - readyDiscCount;
  const revertableCount = allUniqueTracks.filter(t => Boolean(t.can_revert_ai_match)).length;
  const { duplicateMap, duplicateTrackCount, duplicateEpisodeCount } = computeDuplicateTracksMap(readyUniqueTracks);
  const resolvedProgressMap = exportProgressMap || (
    exportProgress
      ? { [exportProgress.job_id || exportProgress.disc_label || '__all__']: exportProgress }
      : {}
  );
  const globalExportProgress = resolvedProgressMap.__all__ || null;
  const isGlobalExporting = Boolean(
    isGlobalApproving ||
    (globalExportProgress && !globalExportProgress.is_complete)
  );
  const hasActiveDiscExports = Boolean(
    approvingDiscKeys.size > 0 ||
    approvingSeasonKeys.size > 0 ||
    Object.entries(resolvedProgressMap).some(([k, v]) => k !== '__all__' && v && !v.is_complete)
  );
  const hasExportingTracks = Boolean(exportingTrackIds && exportingTrackIds.size > 0);
  const isAnyExporting = isGlobalExporting || hasActiveDiscExports || hasExportingTracks;
  const isGlobalBusy = Boolean(isReidentifying || isRevertingAi || isAnyExporting);

  const handleEditChange = (trackId, field, val) => {
    setEditForms(prev => ({
      ...prev,
      [trackId]: { ...prev[trackId], [field]: val }
    }));
  };

  const startEditing = async (track) => {
    setEditingId(track.id);
    const isMovie = (track.media_type || 'tv').toLowerCase() === 'movie';
    const isExtra = isMovie
      ? Boolean(track.canonical_title && track.canonical_title !== track.canonical_show && track.canonical_title.toLowerCase() !== 'movie')
      : (track.canonical_episode === null || track.canonical_episode === undefined);

    const form = {
      media_type: track.media_type || 'tv',
      show_title: track.canonical_show || '',
      year: track.year || '',
      season: track.canonical_season || 1,
      episode: track.canonical_episode !== null && track.canonical_episode !== undefined ? track.canonical_episode : 1,
      episode_title: track.canonical_title || '',
      second_episode: track.second_episode || null,
      second_title: track.second_title || null,
      is_extra: isExtra
    };
    setEditForms(prev => ({
      ...prev,
      [track.id]: form
    }));

    if (form.media_type === 'tv' && form.show_title) {
      const cacheKey = `${form.show_title}_${form.season}`;
      if (!episodesCatalog[cacheKey]) {
        try {
          const res = await fetch(`/api/shows/episodes?show=${encodeURIComponent(form.show_title)}&season=${form.season}`);
          if (res.ok) {
            const eps = await res.json();
            setEpisodesCatalog(prev => ({ ...prev, [cacheKey]: eps }));
          }
        } catch (e) {
          console.error('Failed to load episodes for dropdown:', e);
        }
      }
    }
  };

  const handleSaveEdit = async (trackId) => {
    const form = editForms[trackId];
    if (!form) {
      setEditingId(null);
      return;
    }

    const isMovie = form.media_type === 'movie';
    const payload = {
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

    if (onUpdate) {
      await onUpdate(trackId, payload);
    } else {
      try {
        await fetch('/api/staging/update', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ track_id: trackId, ...payload })
        });
      } catch (e) {
        console.error('Failed to update track:', e);
      }
    }
    setEditingId(null);
  };

  const handleSelectEpisodeFromDropdown = (trackId, episodeNum, catalog) => {
    const selectedEp = catalog.find(e => e.episode === parseInt(episodeNum));
    if (selectedEp) {
      setEditForms(prev => ({
        ...prev,
        [trackId]: {
          ...prev[trackId],
          episode: selectedEp.episode,
          episode_title: selectedEp.title
        }
      }));
    }
  };

  const handleBulkAssignDisc = (groupKey) => {
    const discTracks = discs[groupKey] || [];
    if (discTracks.length === 0) return;
    const firstTrack = discTracks[0];
    const discLabel = firstTrack.disc_label || 'Disc';

    let defaultStart = 1;
    const match = discLabel.match(/D(\d+)/i);
    if (match) {
      const discNum = parseInt(match[1]);
      defaultStart = (discNum - 1) * 4 + 1;
    }

    const startEp = discStartEps[groupKey] !== undefined ? discStartEps[groupKey] : (firstTrack.canonical_episode || defaultStart);
    if (onBulkAssign) {
      onBulkAssign({
        disc_label: discLabel,
        job_id: firstTrack.job_id,
        track_ids: discTracks.map(t => t.id),
        media_type: 'tv',
        start_episode: parseInt(startEp) || 1,
        show_title: firstTrack.canonical_show,
        season: firstTrack.canonical_season || 1
      });
    }
  };

  const handleApproveDisc = async (groupKey, extraOptions = null) => {
    const discTracks = discs[groupKey] || [];
    if (onApproveAll && discTracks.length > 0) {
      const firstTrack = discTracks[0];
      setApprovingDiscKeys(prev => {
        const next = new Set(prev);
        next.add(groupKey);
        return next;
      });
      try {
        const result = await onApproveAll({
          disc_label: firstTrack?.disc_label,
          job_id: firstTrack?.job_id,
          track_ids: discTracks.map(t => t.id),
          ...(extraOptions || {})
        });
        if (result?.plexOrderingMismatch) {
          setPlexOrderingModal({
            type: 'disc',
            groupKey,
            extraOptions: extraOptions || null,
            mismatch: result.plexOrderingMismatch
          });
        } else if (result?.conflict) {
          enqueueOverwriteModal({
            type: 'disc',
            groupKey,
            extraOptions: extraOptions || null,
            conflict: result.conflict
          });
        }
      } finally {
        setApprovingDiscKeys(prev => {
          const next = new Set(prev);
          next.delete(groupKey);
          return next;
        });
      }
    }
  };

  const handleApproveAllTracks = async (extraOptions = null) => {
    if (onApproveAll) {
      if (readyUniqueTracks.length === 0) return;
      setIsGlobalApproving(true);
      try {
        const readyTrackIds = readyUniqueTracks.map(t => t.id);
        const payload = {
          ...(readyTrackIds.length > 0 ? { track_ids: readyTrackIds } : {}),
          ...(extraOptions || {})
        };
        const result = await onApproveAll(Object.keys(payload).length > 0 ? payload : null);
        if (result?.plexOrderingMismatch) {
          setPlexOrderingModal({
            type: 'all',
            extraOptions: extraOptions || null,
            mismatch: result.plexOrderingMismatch
          });
        } else if (result?.conflict) {
          enqueueOverwriteModal({
            type: 'all',
            extraOptions: extraOptions || null,
            conflict: result.conflict
          });
        }
      } finally {
        setIsGlobalApproving(false);
      }
    }
  };

  const handleApproveSeason = async (showTitle, season, explicitTrackIds = null, extraOptions = null) => {
    const seasonKey = `${normSeriesKey(showTitle)}::${Number(season)}`;
    const targetTracks = explicitTrackIds
      ? readyUniqueTracks.filter(t => explicitTrackIds.includes(t.id))
      : (stagedByShowSeason[seasonKey]?.readyTracks || []);
    if (!onApproveAll || targetTracks.length === 0) return;

    const trackIds = targetTracks.map(t => t.id);
    setApprovingSeasonKeys(prev => {
      const next = new Set(prev);
      next.add(seasonKey);
      return next;
    });
    try {
      const result = await onApproveAll({
        track_ids: trackIds,
        ...(extraOptions || {})
      });
      if (result?.plexOrderingMismatch) {
        setPlexOrderingModal({
          type: 'season',
          showTitle,
          season,
          trackIds,
          extraOptions: extraOptions || null,
          mismatch: result.plexOrderingMismatch
        });
      } else if (result?.conflict) {
        enqueueOverwriteModal({
          type: 'season',
          showTitle,
          season,
          trackIds,
          extraOptions: extraOptions || null,
          conflict: result.conflict
        });
      }
    } finally {
      setApprovingSeasonKeys(prev => {
        const next = new Set(prev);
        next.delete(seasonKey);
        return next;
      });
    }
  };

  const handleConfirmApprove = async () => {
    const pending = confirmApproveModal;
    setConfirmApproveModal(null);
    if (!pending) return;
    if (pending.type === 'all') {
      await handleApproveAllTracks();
    } else if (pending.type === 'season') {
      await handleApproveSeason(pending.showTitle, pending.season, pending.tracks.map(t => t.id));
    } else if (pending.type === 'disc') {
      await handleApproveDisc(pending.groupKey);
    } else if (pending.type === 'track') {
      const result = await onApprove(pending.track.id, pending.payload);
      if (result?.plexOrderingMismatch) {
        setPlexOrderingModal({
          type: 'track',
          track: pending.track,
          payload: pending.payload,
          mismatch: result.plexOrderingMismatch
        });
      } else if (result?.conflict) {
        enqueueOverwriteModal({
          type: 'track',
          track: pending.track,
          payload: pending.payload,
          conflict: result.conflict
        });
      }
    }
  };

  const retryPendingAfterPlexOrdering = async (pending, overrideOpts = null) => {
    const mergedExtra = {
      ...(pending.extraOptions || {}),
      ...(overrideOpts || {}),
    };
    if (pending.type === 'track') {
      const nextPayload = {
        ...(pending.payload || {}),
        ...(overrideOpts || {}),
      };
      const result = await onApprove(pending.track.id, nextPayload);
      if (result?.conflict) {
        enqueueOverwriteModal({
          type: 'track',
          track: pending.track,
          payload: nextPayload,
          conflict: result.conflict
        });
      } else if (result?.plexOrderingMismatch) {
        setPlexOrderingModal({
          ...pending,
          mismatch: result.plexOrderingMismatch
        });
      }
    } else if (pending.type === 'season') {
      await handleApproveSeason(pending.showTitle, pending.season, pending.trackIds, Object.keys(mergedExtra).length > 0 ? mergedExtra : null);
    } else if (pending.type === 'disc') {
      await handleApproveDisc(pending.groupKey, Object.keys(mergedExtra).length > 0 ? mergedExtra : null);
    } else if (pending.type === 'all') {
      await handleApproveAllTracks(Object.keys(mergedExtra).length > 0 ? mergedExtra : null);
    }
  };

  const handlePlexOrderingExportAnyway = async () => {
    const pending = plexOrderingModal;
    setPlexOrderingModal(null);
    if (!pending) return;
    await retryPendingAfterPlexOrdering(pending, { ignore_plex_ordering_mismatch: true });
  };

  const handlePlexOrderingSwitchAndExport = async () => {
    const pending = plexOrderingModal;
    setPlexOrderingModal(null);
    if (!pending) return;
    await fetchSeriesProgress();
    await retryPendingAfterPlexOrdering(pending);
  };

  const handleOverwriteAcceptAll = async () => {
    const pending = overwriteModal;
    dismissOverwriteModal();
    if (!pending) return;
    if (pending.type === 'track') {
      await onApprove(pending.track.id, { ...(pending.payload || {}), overwrite_existing: true });
    } else if (pending.type === 'season') {
      await handleApproveSeason(pending.showTitle, pending.season, pending.trackIds, { ...(pending.extraOptions || {}), overwrite_existing: true });
    } else if (pending.type === 'disc') {
      await handleApproveDisc(pending.groupKey, { ...(pending.extraOptions || {}), overwrite_existing: true });
    } else if (pending.type === 'all') {
      await handleApproveAllTracks({ ...(pending.extraOptions || {}), overwrite_existing: true });
    }
  };

  const handleOverwriteSelected = async (selectedTrackIds) => {
    const pending = overwriteModal;
    dismissOverwriteModal();
    if (!pending) return;
    const opts = { ...(pending.extraOptions || {}), overwrite_track_ids: selectedTrackIds, skip_existing: true };
    if (pending.type === 'season') {
      await handleApproveSeason(pending.showTitle, pending.season, pending.trackIds, opts);
    } else if (pending.type === 'disc') {
      await handleApproveDisc(pending.groupKey, opts);
    } else if (pending.type === 'all') {
      await handleApproveAllTracks(opts);
    }
  };

  const handleOverwriteSkipExisting = async () => {
    const pending = overwriteModal;
    dismissOverwriteModal();
    if (!pending) return;
    const opts = { ...(pending.extraOptions || {}), overwrite_track_ids: [], skip_existing: true };
    if (pending.type === 'season') {
      await handleApproveSeason(pending.showTitle, pending.season, pending.trackIds, opts);
    } else if (pending.type === 'disc') {
      await handleApproveDisc(pending.groupKey, opts);
    } else if (pending.type === 'all') {
      await handleApproveAllTracks(opts);
    }
  };

  const handleKeepOnlyTrack = async (keepTrack, peerTracks) => {
    if (!onDiscard || !keepTrack) return;
    const targets = (peerTracks || []).filter(p => p?.id && p.id !== keepTrack.id);
    if (targets.length === 0) return;

    const keepDesc = `Track #${(keepTrack.track_index || 0) + 1} (${keepTrack.canonical_title || keepTrack.raw_filename || keepTrack.id})`;
    const peerDesc = targets
      .map(p => `Track #${(p.track_index || 0) + 1}${p.disc_label && p.disc_label !== keepTrack.disc_label ? ` on ${p.disc_label}` : ''}`)
      .join(', ');

    if (!window.confirm(`Keep ${keepDesc} and discard ${targets.length} duplicate ${targets.length === 1 ? 'track' : 'tracks'} (${peerDesc}) from staging?`)) {
      return;
    }

    for (const peer of targets) {
      await onDiscard(peer.id);
    }
  };

  const handleJumpToStagedEpisode = ({ showTitle, season, episode, trackIds = [] }) => {
    const idSet = new Set(trackIds || []);
    let targetTrack = allUniqueTracks.find(t => idSet.has(t.id));
    if (!targetTrack) {
      const targetShowKey = normSeriesKey(showTitle);
      targetTrack = allUniqueTracks.find(t =>
        (t?.media_type || 'tv').toLowerCase() !== 'movie' &&
        normSeriesKey(t.canonical_show) === targetShowKey &&
        Number(t.canonical_season || 1) === Number(season) &&
        (Number(t.canonical_episode) === Number(episode) || Number(t.second_episode) === Number(episode))
      );
    }
    if (!targetTrack) return;

    const targetTrackId = targetTrack.id;
    const foundEntry = Object.entries(discs).find(([, list]) => list.some(t => t.id === targetTrackId));
    const targetGroupKey = foundEntry ? foundEntry[0] : null;

    if (showDuplicatesOnly && !duplicateMap[targetTrackId]) {
      setShowDuplicatesOnly(false);
    }
    if (targetGroupKey) {
      setCollapsedDiscs(prev => (prev[targetGroupKey] ? { ...prev, [targetGroupKey]: false } : prev));
    }

    if (scrollTimerRef.current) clearTimeout(scrollTimerRef.current);
    if (highlightTimerRef.current) clearTimeout(highlightTimerRef.current);
    setHighlightedTrackId(targetTrackId);

    scrollTimerRef.current = setTimeout(() => {
      const el = document.getElementById(`staging-track-${targetTrackId}`);
      if (el && typeof el.scrollIntoView === 'function') {
        el.scrollIntoView({ behavior: 'smooth', block: 'center' });
      }
    }, 80);

    highlightTimerRef.current = setTimeout(() => {
      setHighlightedTrackId(prev => (prev === targetTrackId ? null : prev));
    }, 2400);
  };

  return (
    <section className="bg-surface-925/95 border border-slate-800/90 rounded-2xl p-5 shadow-xl space-y-4">
      {/* Global Queue Header */}
      <div className="flex items-center justify-between pb-3 border-b border-slate-800/60 flex-wrap gap-3">
        <div className="flex items-center space-x-3">
          <div className="p-2 bg-gradient-to-br from-brown-500/20 to-brown-700/20 rounded-xl border border-brown-500/30 text-brown-400 shadow-lg shadow-brown-500/10 shrink-0 flex items-center justify-center">
            <MovieTicketIcon className="w-5 h-5 text-brown-400" />
          </div>
          <div>
            <div className="flex items-center space-x-2 flex-wrap gap-y-1">
              <h2 className="text-base font-bold text-white tracking-wide">Review & Staging Queue</h2>
              <span className="pill-neutral">
                {totalUniqueTracks} {totalUniqueTracks === 1 ? 'track' : 'tracks'}{(() => {
                  const totalBytes = tracks.reduce((acc, t) => acc + (t.file_size_bytes || 0), 0);
                  const formatted = formatFileSize(totalBytes);
                  return formatted ? ` • ${formatted}` : '';
                })()}
              </span>
              {duplicateTrackCount > 0 && (
                <button
                  type="button"
                  onClick={() => setShowDuplicatesOnly(prev => !prev)}
                  className={showDuplicatesOnly
                    ? 'pill-yellow bg-yellow-500/30 border-yellow-400/70 text-yellow-200 cursor-pointer'
                    : 'pill-yellow hover:bg-yellow-500/25 cursor-pointer'
                  }
                  title="Toggle filtering to show only duplicate episode/movie matches"
                >
                  <Copy className="w-3 h-3 shrink-0" />
                  <span>
                    {duplicateTrackCount} Duplicate {duplicateTrackCount === 1 ? 'Track' : 'Tracks'} ({duplicateEpisodeCount} {duplicateEpisodeCount === 1 ? 'ep' : 'eps'})
                    {showDuplicatesOnly ? ' • Showing Only' : ''}
                  </span>
                </button>
              )}
            </div>
            <p className="text-xs text-slate-400">
              {Object.keys(discs).length} {Object.keys(discs).length === 1 ? 'disc' : 'discs'} ready for Plex library export
            </p>
          </div>
        </div>

        <div className="flex items-center space-x-2.5 flex-wrap gap-y-2">
          <TrackShowPicker onTracked={() => fetchSeriesProgress()} />
          {onRevertAiMatch && revertableCount > 0 && (
            <button
              type="button"
              onClick={() => triggerRevertAiMatch({})}
              disabled={isGlobalBusy}
              className="h-8 flex items-center justify-center space-x-1.5 px-3 text-xs font-medium rounded-lg bg-violet-500/15 hover:bg-violet-500/25 text-violet-200 border border-violet-500/40 hover:border-violet-400/70 transition shadow-sm disabled:opacity-50 disabled:cursor-not-allowed"
              title={`Restore ${revertableCount} staged track(s) back to their saved Gemini AI match (0 API calls)`}
            >
              <RotateCcw className={`w-3.5 h-3.5 text-violet-300 shrink-0 ${isRevertingAi ? 'animate-spin' : ''}`} />
              <span>{isRevertingAi ? 'Reverting...' : `Revert to AI Match (${revertableCount})`}</span>
            </button>
          )}
          <div className="inline-flex items-center -space-x-px rounded-lg shadow-sm">
            {onReidentify && (() => {
              const isGlobalScope = reidentifyingTarget
                ? reidentifyingTarget.scope === 'all'
                : (!reidentifyProgress?.scope || reidentifyProgress.scope === 'all') &&
                  !reidentifyProgress?.job_id &&
                  !reidentifyProgress?.disc_label &&
                  !reidentifyProgress?.track_id;

              const isCatalogMatching = Boolean(
                isGlobalScope && (
                  reidentifyingTarget
                    ? reidentifyingTarget.mode === 'deterministic'
                    : ((isReidentifying || internalIsReidentifying || (reidentifyProgress && reidentifyProgress.is_active)) && reidentifyProgress?.mode === 'deterministic')
                )
              );
              const isCatalogComplete = Boolean(isGlobalScope && reidentifyProgress && reidentifyProgress.is_complete && reidentifyProgress.mode === 'deterministic');
              const catalogPct = isCatalogComplete ? 100 : Math.min(Math.max(reidentifyProgress?.percentage ?? (isCatalogMatching ? 15 : 0), 0), 100);

              const isAiMatching = Boolean(
                isGlobalScope && (
                  reidentifyingTarget
                    ? reidentifyingTarget.mode === 'ai'
                    : ((isReidentifying || internalIsReidentifying || (reidentifyProgress && reidentifyProgress.is_active)) && (!reidentifyProgress || reidentifyProgress.mode === 'ai'))
                )
              );
              const isAiComplete = Boolean(isGlobalScope && reidentifyProgress && reidentifyProgress.is_complete && reidentifyProgress.mode === 'ai');
              const pct = isAiComplete ? 100 : Math.min(Math.max(reidentifyProgress?.percentage ?? (isAiMatching ? 10 : 0), 0), 100);

              return (
                <>
                  <button
                    onClick={() => setIsCatalogMatchAllModalOpen(true)}
                    disabled={isCatalogMatching || isGlobalBusy}
                    className="h-8 relative overflow-hidden flex items-center justify-center space-x-1.5 px-3 text-xs font-medium first:rounded-l-lg last:rounded-r-lg rounded-none bg-black hover:bg-slate-900 text-white border border-slate-700 hover:border-slate-500 transition shadow-sm min-w-[130px] disabled:opacity-50 disabled:cursor-not-allowed hover:z-10 focus:z-10"
                    title="Re-run deterministic TVMaze catalog matching across all staged discs (0 API calls, free local catalog)"
                  >
                    {(isCatalogMatching || isCatalogComplete) && (
                      <div
                        className="absolute inset-y-0 left-0 bg-orange-600/50 transition-all duration-300 ease-out"
                        style={{ width: `${catalogPct}%` }}
                      />
                    )}
                    <span className="relative z-10 flex items-center space-x-1.5 font-medium">
                      <ListOrdered className={`w-3.5 h-3.5 text-slate-300 shrink-0 ${isCatalogMatching ? 'animate-spin' : ''}`} />
                      <span>
                        {isCatalogComplete ? (
                          '✓ Catalog Matched!'
                        ) : isCatalogMatching ? (
                          reidentifyProgress?.total
                            ? `Matching (${reidentifyProgress.current || 0}/${reidentifyProgress.total}) • ${Math.round(catalogPct)}%`
                            : 'Matching...'
                        ) : (
                          'Catalog Match All'
                        )}
                      </span>
                    </span>
                  </button>

                  <button
                    onClick={() => setIsAiMatchAllModalOpen(true)}
                    disabled={isAiMatching || isGlobalBusy}
                    className="h-8 relative overflow-hidden flex items-center justify-center space-x-1.5 px-3 text-xs font-medium first:rounded-l-lg last:rounded-r-lg rounded-none bg-black hover:bg-slate-900 text-white border border-slate-700 hover:border-slate-500 transition shadow-sm min-w-[120px] disabled:opacity-50 disabled:cursor-not-allowed hover:z-10 focus:z-10"
                    title="Query Gemini AI across new tracks or all staged discs"
                  >
                    {(isAiMatching || isAiComplete) && (
                      <div
                        className={`absolute inset-y-0 left-0 bg-violet-600/70 transition-all duration-300 ease-out ${isAiMatching && (!reidentifyProgress || !reidentifyProgress.percentage) ? 'animate-pulse' : ''}`}
                        style={{ width: `${pct}%` }}
                      />
                    )}
                    <span className="relative z-10 flex items-center space-x-1.5 font-medium">
                      <Sparkles className={`w-3.5 h-3.5 text-slate-300 shrink-0 ${isAiMatching ? 'animate-spin' : ''}`} />
                      <span>
                        {isAiComplete ? (
                          '✓ AI Matched!'
                        ) : isAiMatching ? (
                          reidentifyProgress?.total
                            ? `AI Matching (${reidentifyProgress.current || 0}/${reidentifyProgress.total}) • ${Math.round(pct)}%`
                            : `AI Matching... ${pct > 0 ? `• ${Math.round(pct)}%` : ''}`
                        ) : (
                          'AI Match All'
                        )}
                      </span>
                    </span>
                  </button>
                </>
              );
            })()}
          </div>

          {onApproveAll && (() => {
            const colorSourceTracks = readyUniqueTracks.length > 0 ? readyUniqueTracks : tracks;
            const has4kTracks = colorSourceTracks.some(t => getDiscMediaFormat(t) === '4K');
            const hasBdTracks = colorSourceTracks.some(t => getDiscMediaFormat(t) === 'BD');
            const hasDvdTracks = colorSourceTracks.some(t => getDiscMediaFormat(t) === 'DVD');

            let approveAllColor = 'bg-gradient-to-r from-sky-400 via-blue-600 to-purple-600 hover:from-sky-300 hover:via-blue-500 hover:to-purple-500 text-white shadow-lg shadow-blue-600/25 border border-white/40';
            let approveAllProgressFill = 'bg-gradient-to-r from-sky-300 via-blue-400 to-purple-400';

            if (has4kTracks && hasBdTracks && hasDvdTracks) {
              approveAllColor = 'bg-gradient-to-r from-sky-400 via-blue-600 to-purple-600 hover:from-sky-300 hover:via-blue-500 hover:to-purple-500 text-white shadow-lg shadow-blue-600/25 border border-white/40';
              approveAllProgressFill = 'bg-gradient-to-r from-sky-300 via-blue-400 to-purple-400';
            } else if (has4kTracks && hasBdTracks && !hasDvdTracks) {
              approveAllColor = 'bg-gradient-to-r from-sky-400 to-blue-600 hover:from-sky-300 hover:to-blue-500 text-white shadow-lg shadow-sky-600/25 border border-white/40';
              approveAllProgressFill = 'bg-gradient-to-r from-sky-300 to-blue-400';
            } else if (has4kTracks && !hasBdTracks && hasDvdTracks) {
              approveAllColor = 'bg-gradient-to-r from-sky-400 to-purple-600 hover:from-sky-300 hover:to-purple-500 text-white shadow-lg shadow-indigo-600/25 border border-white/40';
              approveAllProgressFill = 'bg-gradient-to-r from-sky-300 to-purple-400';
            } else if (!has4kTracks && hasBdTracks && hasDvdTracks) {
              approveAllColor = 'bg-gradient-to-r from-blue-600 to-purple-600 hover:from-blue-500 hover:to-purple-500 text-white shadow-lg shadow-indigo-600/25 border border-white/40';
              approveAllProgressFill = 'bg-gradient-to-r from-blue-400 to-purple-400';
            } else if (has4kTracks && !hasBdTracks && !hasDvdTracks) {
              approveAllColor = 'bg-sky-500 hover:bg-sky-400 text-white shadow-lg shadow-sky-500/25 border border-white/40';
              approveAllProgressFill = 'bg-sky-300';
            } else if (!has4kTracks && hasBdTracks && !hasDvdTracks) {
              approveAllColor = 'bg-blue-600 hover:bg-blue-500 text-white shadow-lg shadow-blue-600/25 border border-white/40';
              approveAllProgressFill = 'bg-blue-400';
            } else if (!has4kTracks && !hasBdTracks && hasDvdTracks) {
              approveAllColor = 'bg-purple-600 hover:bg-purple-500 text-white shadow-lg shadow-purple-600/25 border border-white/40';
              approveAllProgressFill = 'bg-purple-400';
            }

            return (
              <button
                onClick={() => setConfirmApproveModal({
                  type: 'all',
                  tracks: readyUniqueTracks,
                  discCount: readyDiscCount
                })}
                disabled={isGlobalExporting || isGlobalBusy || readyUniqueTracks.length === 0}
                className={`relative overflow-hidden bg-origin-border flex items-center justify-center space-x-1.5 px-4 py-1.5 text-xs font-semibold rounded-lg ${approveAllColor} transition-all duration-200 min-w-[150px] disabled:opacity-50 disabled:cursor-not-allowed`}
                title={
                  readyUniqueTracks.length === 0
                    ? 'Waiting for encoding and Auto AI Match to finish on staged discs'
                    : encodingDiscCount > 0
                    ? `Export ${readyUniqueTracks.length} ready track(s) to Plex (${encodingDiscCount} still-encoding ${encodingDiscCount === 1 ? 'disc' : 'discs'} will be skipped)`
                    : 'Export all staged tracks to Plex in one click'
                }
              >
                {(isGlobalExporting || globalExportProgress) && (
                  <div
                    className={`absolute inset-y-0 left-0 ${approveAllProgressFill} transition-all duration-300 ease-out`}
                    style={{ width: `${globalExportProgress?.percentage ?? (isGlobalExporting ? 10 : 0)}%` }}
                  />
                )}
                <span className="relative z-10 flex items-center space-x-1.5 font-medium">
                  {readyUniqueTracks.length === 0 && !isGlobalExporting && !(globalExportProgress && globalExportProgress.is_complete) ? (
                    <Clock className="w-4 h-4 shrink-0" />
                  ) : (
                    <CheckCheck className={`w-4 h-4 shrink-0 ${isGlobalExporting ? 'animate-pulse' : ''}`} />
                  )}
                  <span>
                    {globalExportProgress && globalExportProgress.is_complete ? (
                      '✓ Export Complete!'
                    ) : isGlobalExporting ? (
                      globalExportProgress?.total
                        ? `Exporting (${globalExportProgress.current || 0}/${globalExportProgress.total}) • ${Math.round(globalExportProgress.percentage || 0)}%`
                        : 'Exporting...'
                    ) : (
                      `Approve All (${readyUniqueTracks.length})`
                    )}
                  </span>
                </span>
              </button>
            );
          })()}
        </div>
      </div>

      {/* Complete Series / Box Set Progress Cards */}
      <SeriesProgressCard
        seriesList={seriesProgress}
        stagedByShowSeason={stagedByShowSeason}
        approvingSeasonKeys={approvingSeasonKeys}
        isQueueBusy={isGlobalBusy}
        onRequestApproveSeason={
          onApproveAll
            ? ({ showTitle, season, tracks: seasonTracks }) =>
                setConfirmApproveModal({
                  type: 'season',
                  showTitle,
                  season,
                  tracks: seasonTracks,
                })
            : undefined
        }
        onSelectStagedEpisode={handleJumpToStagedEpisode}
        onRefreshSeriesProgress={() => fetchSeriesProgress()}
        onDismissSeries={handleDismissSeries}
      />

      {/* Discs Groups Enclosed Inside the Queue Container */}
      <div className="space-y-4 pt-1">
        {Object.entries(discs).map(([groupKey, discTracks]) => {
          const visibleTracks = showDuplicatesOnly && duplicateTrackCount > 0
            ? discTracks.filter(t => Boolean(duplicateMap[t.id]))
            : discTracks;
          if (visibleTracks.length === 0) return null;
          const rawLabel = visibleTracks[0]?.disc_label || 'Unlabeled Disc';
          const discJobId = visibleTracks[0]?.job_id;
          const encodingTrackCount = discJobId ? (encodingCountByJobId[discJobId] || 0) : 0;
          const isDiscStillEncoding = isJobStillEncoding(discJobId, visibleTracks[0]);
          const isMultiJob = (jobsByLabel[rawLabel]?.size || 0) > 1;
          const discExportProgress = (discJobId && resolvedProgressMap[discJobId]) || resolvedProgressMap[rawLabel] || null;
          const isDiscApproving = approvingDiscKeys.has(groupKey);
          const hasExportingTrackInDisc = Boolean(
            exportingTrackIds && visibleTracks.some(t => exportingTrackIds.has(t.id))
          );
          const isDiscExporting = Boolean(
            isDiscApproving ||
            hasExportingTrackInDisc ||
            (discExportProgress && !discExportProgress.is_complete)
          );
          const isDiscBusy = Boolean(isReidentifying || isRevertingAi || isGlobalExporting || isDiscExporting);
          return (
            <StagingDiscGroup
              key={groupKey}
              groupKey={groupKey}
              discTracks={visibleTracks}
              isMultiJob={isMultiJob}
              duplicateMap={duplicateMap}
              onKeepOnlyTrack={onDiscard ? handleKeepOnlyTrack : undefined}
              startEpVal={discStartEps[groupKey]}
              onStartEpChange={(k, val) => setDiscStartEps(prev => ({ ...prev, [k]: val }))}
              movieFormState={discMovieForms[groupKey]}
              onMovieFormChange={(k, val) => setDiscMovieForms(prev => ({ ...prev, [k]: val }))}
              reidentifyingTarget={reidentifyingTarget}
              reidentifyProgress={reidentifyProgress}
              isReidentifying={isReidentifying}
              exportProgress={discExportProgress}
              isDiscExporting={isDiscExporting}
              encodingTrackCount={encodingTrackCount}
              isDiscStillEncoding={isDiscStillEncoding}
              isQueueBusy={isDiscBusy}
              isGlobalExporting={isGlobalExporting}
              exportingTrackIds={exportingTrackIds}
              frozenTracksRef={frozenTracksRef}
              editingId={editingId}
              editForms={editForms}
              showReasoning={showReasoning}
              episodesCatalog={episodesCatalog}
              canApproveAll={Boolean(onApproveAll)}
              canReidentify={Boolean(onReidentify)}
              canBulkAssign={Boolean(onBulkAssign)}
              canDiscard={Boolean(onDiscard)}
              onEditChange={handleEditChange}
              onStartEditing={startEditing}
              onCancelEdit={() => setEditingId(null)}
              onSaveEdit={handleSaveEdit}
              onSelectEpisodeFromDropdown={handleSelectEpisodeFromDropdown}
              onToggleReasoning={(tid) => setShowReasoning(prev => ({ ...prev, [tid]: !prev[tid] }))}
              onTriggerReidentify={triggerReidentify}
              onRevertAiMatch={onRevertAiMatch ? triggerRevertAiMatch : undefined}
              isRevertingAi={isRevertingAi}
              onBulkAssign={onBulkAssign}
              onBulkAssignDisc={handleBulkAssignDisc}
              onOpenSplitModal={(track, dTracks) => setSplittingDisc({ track, discTracks: dTracks })}
              onOpenPreviewModal={(track, initialStartSec = 0) => {
                setPreviewTrack(track);
                setPreviewInitialStartSec(Number.isFinite(initialStartSec) ? Math.max(0, Math.floor(initialStartSec)) : 0);
              }}
              seasonLock={discSeasonLocks[groupKey] || null}
              onSeasonLockChange={(k, val) => setDiscSeasonLocks(prev => ({ ...prev, [k]: val }))}
              onRequestApprove={setConfirmApproveModal}
              onDiscard={onDiscard}
              isCollapsed={Boolean(collapsedDiscs[groupKey])}
              onToggleCollapse={() => toggleDiscCollapse(groupKey)}
              highlightedTrackId={highlightedTrackId}
            />
          );
        })}
      </div>

      {splittingDisc && (
        <SplitTrackModal
          track={splittingDisc.track}
          discTracks={splittingDisc.discTracks}
          onClose={() => setSplittingDisc(null)}
          onSplitSuccess={() => {
            setSplittingDisc(null);
            if (onUpdate) {
              onUpdate();
            }
          }}
        />
      )}

      {previewTrack && (
        <TrackPreviewModal
          track={previewTrack}
          initialStartSec={previewInitialStartSec}
          onFramesCheckedChange={(trackId, checked) => {
            setPreviewTrack(prev => prev && prev.id === trackId ? { ...prev, frames_checked: checked } : prev);
          }}
          onClose={() => {
            setPreviewTrack(null);
            setPreviewInitialStartSec(0);
          }}
        />
      )}

      <ApproveConfirmModal
        modal={confirmApproveModal}
        onClose={() => setConfirmApproveModal(null)}
        onConfirm={handleConfirmApprove}
      />

      <PlexOrderingModal
        modal={plexOrderingModal}
        onClose={() => setPlexOrderingModal(null)}
        onExportAnyway={handlePlexOrderingExportAnyway}
        onSwitchAndExport={handlePlexOrderingSwitchAndExport}
      />

      <OverwriteConfirmModal
        modal={overwriteModal}
        onClose={dismissOverwriteModal}
        onAcceptAll={handleOverwriteAcceptAll}
        onOverwriteSelected={handleOverwriteSelected}
        onSkipExisting={handleOverwriteSkipExisting}
      />

      <AiMatchAllModal
        isOpen={isAiMatchAllModalOpen}
        tracks={allUniqueTracks}
        discCount={Object.keys(discs).length}
        onClose={() => setIsAiMatchAllModalOpen(false)}
        onRevertAiMatch={onRevertAiMatch ? () => triggerRevertAiMatch({}) : undefined}
        onConfirm={({ onlyUnmatched }) => {
          setIsAiMatchAllModalOpen(false);
          triggerReidentify({ scope: 'all', useAi: true, onlyUnmatched });
        }}
      />

      <CatalogMatchAllModal
        isOpen={isCatalogMatchAllModalOpen}
        tracks={allUniqueTracks}
        discCount={Object.keys(discs).length}
        onClose={() => setIsCatalogMatchAllModalOpen(false)}
        onConfirm={() => {
          setIsCatalogMatchAllModalOpen(false);
          triggerReidentify({ scope: 'all', useAi: false });
        }}
      />
    </section>
  );
}
