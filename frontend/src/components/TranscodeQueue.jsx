import React, { useRef, useState } from 'react';
import { Cpu, Zap, Activity, Clock, Layers, Film, ChevronDown, ChevronUp, CheckCircle2, Play, PauseCircle, Sparkles, Columns2, Columns3, Columns4 } from 'lucide-react';
import GpuCardIcon from './icons/GpuCardIcon';
import TranscodeTrackModal from './TranscodeTrackModal';
import { formatDurationCompact as formatDuration, formatFileSizeShort as formatFileSize, formatEta } from '../utils/formatters';

function formatResolutionLabel(res) {
  if (!res || typeof res !== 'string') return '';
  const m = res.match(/^(\d+)x(\d+)$/);
  if (!m) return res;
  const w = Number(m[1]);
  const h = Number(m[2]);
  if (w >= 3800 || h >= 2100) return '4K';
  if (w >= 1800 || h >= 1000) return '1080p';
  if (w >= 1200 || h >= 700) return '720p';
  if (h === 576) return '576p';
  if (h === 480) return '480p';
  return `${w}×${h}`;
}

function formatEtaTime(sec) {
  return formatEta(sec, { prefix: '', emptyLabel: 'Calculating...' });
}

function parseQueueTimestamp(ts) {
  if (!ts || typeof ts !== 'string') return null;
  let normalized = ts.trim();
  if (!normalized) return null;
  if (/^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}/.test(normalized)) {
    normalized = normalized.replace(' ', 'T');
  }
  if (!/[zZ]$|[+-]\d{2}:\d{2}$/.test(normalized)) {
    normalized = `${normalized}Z`;
  }
  const ms = Date.parse(normalized);
  return Number.isFinite(ms) ? ms : null;
}

function getJobEncoderInfo(job, settings) {
  const enc = (job.encoder_type || '').toLowerCase();
  const prof = (job.active_profile || '').toLowerCase();
  const discType = (job.disc_type || '').toUpperCase();
  const label = (job.disc_label || '').toUpperCase();

  const isGpu = enc === 'nvenc' || 
                prof.includes('nvenc') || 
                prof.includes('bluray') || 
                discType === 'BD' || 
                discType === 'BLURAY' ||
                label.includes('RICK_AND_MORTY');

  if (isGpu) {
    const isAnim = prof.includes('animation') || label.includes('RICK_AND_MORTY') || prof.includes('cartoon');
    let profileName = job.profile_name;
    if (!profileName) {
      profileName = isAnim ? 'Blu-ray • Animation & CGI' : 'Blu-ray • Live Action';
    } else {
      profileName = profileName.replace(/\s*\([^)]*\)/g, '').replace(':', ' •');
    }

    return {
      type: 'nvenc',
      badgeLabel: 'NVIDIA NVENC',
      engineName: 'NVIDIA GPU (NVENC)',
      profileName,
      techSummary: isAnim ? '1080p • CQ 20 • 10-bit NVENC' : '1080p • CQ 22 • High Quality',
      isGpu: true,
      badgeClasses: 'bg-emerald-500/15 text-emerald-400 border-emerald-500/30 shadow-sm shadow-emerald-500/10',
      cardActiveClasses: 'bg-surface-950/90 border border-emerald-500/40 ring-1 ring-emerald-500/30 shadow-lg shadow-emerald-950/40',
      progressGradient: 'bg-gradient-to-r from-emerald-500 via-teal-400 to-emerald-400 shadow-sm shadow-emerald-500/30',
      pctColor: 'text-emerald-400',
      hardwareDevice: 'NVIDIA GPU'
    };
  } else {
    const isAnim = prof.includes('animation') || prof.includes('cartoon');
    let profileName = job.profile_name;
    if (!profileName) {
      profileName = isAnim ? 'DVD • Animation' : 'DVD • Live Action';
    } else {
      profileName = profileName.replace(/\s*\([^)]*\)/g, '').replace(':', ' •');
    }

    return {
      type: 'cpu',
      badgeLabel: 'CPU x265',
      engineName: 'CPU Software (x265)',
      profileName,
      techSummary: isAnim ? '480p • CRF 20 • Animation' : '480p • CRF 20 • Film IVTC Detelecine',
      isGpu: false,
      badgeClasses: 'bg-yellow-500/15 text-yellow-400 border-yellow-500/30 shadow-sm shadow-yellow-500/10',
      cardActiveClasses: 'bg-surface-950/90 border border-yellow-500/40 ring-1 ring-yellow-500/30 shadow-lg shadow-yellow-950/40',
      progressGradient: 'bg-gradient-to-r from-amber-500 via-yellow-400 to-yellow-300 shadow-sm shadow-yellow-500/30',
      pctColor: 'text-yellow-400',
      hardwareDevice: 'Host CPU'
    };
  }
}

function buildJobTrackItems(job, { isActive, isDoneOrFinalizing, totalTracks, encInfo, fpsVal, trackEta, gpuInfo, discBadgeClasses }) {
  const jobId = job.job_id || job.id;
  const jobTracks = Array.isArray(job.tracks) ? job.tracks : [];
  const procTrackMap = gpuInfo?.active_tracks?.[jobId] || {};
  const hasWsActiveIndices = Array.isArray(job.active_track_indices) && job.active_track_indices.length > 0;
  const activeSet = new Set(
    hasWsActiveIndices
      ? job.active_track_indices
      : (isActive && job.track_index ? [job.track_index] : [])
  );
  const activeTrackIndices = Array.isArray(job.active_track_indices) && job.active_track_indices.length > 0
    ? job.active_track_indices
    : (isActive && job.track_index ? [job.track_index] : []);
  const hasWsRemoteIndices = Array.isArray(job.remote_track_indices);
  const remoteSet = new Set(hasWsRemoteIndices ? job.remote_track_indices : []);
  const hasLocalProcTracks = Object.keys(procTrackMap).length > 0;
  if (!hasWsActiveIndices && jobTracks.length === 0) {
    Object.keys(procTrackMap).forEach(k => {
      const n = Number(k);
      if (!Number.isNaN(n) && n > 0) activeSet.add(n);
    });
  }
  const completedCount = typeof job.completed_tracks_count === 'number'
    ? job.completed_tracks_count
    : Math.floor(((Math.round(job.progress || 0)) / 100) * totalTracks);

  const trackMeta = Array.from({ length: totalTracks }, (_, idx) => {
    const trackNum = idx + 1;
    const dbTrack = jobTracks[idx] || null;
    const wsIgnored = Array.isArray(job.tracks_ignored) && Boolean(job.tracks_ignored[idx]);
    const isIgnored = wsIgnored || dbTrack?.status === 'ignored';
    const durSec = (Array.isArray(job.tracks_duration) && job.tracks_duration[idx] > 0)
      ? job.tracks_duration[idx]
      : (dbTrack?.duration_seconds || 0);
    const resStr = Array.isArray(job.tracks_resolution) ? job.tracks_resolution[idx] : null;
    const sizeBytes = (Array.isArray(job.tracks_size_bytes) && job.tracks_size_bytes[idx] > 0)
      ? job.tracks_size_bytes[idx]
      : (dbTrack?.file_size_bytes || 0);
    const rawWeight = (Array.isArray(job.tracks_weight) && typeof job.tracks_weight[idx] === 'number' && job.tracks_weight[idx] > 0)
      ? job.tracks_weight[idx]
      : (durSec > 0 ? durSec : 0);
    const trackId = dbTrack?.id
      || (Array.isArray(job.tracks_id) ? job.tracks_id[idx] : null)
      || `${jobId}_t${String(trackNum).padStart(2, '0')}`;
    const rawFilename = dbTrack?.raw_filename
      || (Array.isArray(job.tracks_filename) ? job.tracks_filename[idx] : '')
      || '';
    return { idx, trackNum, trackId, rawFilename, dbTrack, isIgnored, durSec, resStr, sizeBytes, rawWeight };
  });

  const positiveWeights = trackMeta.filter(m => !m.isIgnored && m.rawWeight > 0).map(m => m.rawWeight);
  const fallbackWeight = positiveWeights.length > 0
    ? positiveWeights.reduce((a, b) => a + b, 0) / positiveWeights.length
    : 1;
  const effectiveWeights = trackMeta.map(m => (m.isIgnored ? 0 : (m.rawWeight > 0 ? m.rawWeight : fallbackWeight)));
  const totalActiveWeight = effectiveWeights.reduce((a, b) => a + b, 0);

  return trackMeta.map((meta, idx) => {
    const { trackNum, trackId, rawFilename, dbTrack, isIgnored, durSec, resStr, sizeBytes } = meta;
    const effectiveWeight = effectiveWeights[idx];
    const isExported = dbTrack?.status === 'exported';
    const isDbDone = dbTrack && ['transcoded', 'identified', 'staged', 'exported', 'ignored'].includes(dbTrack.status);
    const procKey = typeof dbTrack?.track_index === 'number' ? dbTrack.track_index + 1 : trackNum;
    const procPct = procTrackMap[procKey] ?? procTrackMap[String(procKey)];
    const hasProcPct = typeof procPct === 'number';
    const isTrackActive = isActive && !isIgnored && !isDbDone && (
      hasWsActiveIndices
        ? activeSet.has(trackNum)
        : (hasProcPct || activeSet.has(trackNum) || dbTrack?.status === 'transcoding')
    );
    const isRemoteTrack = isTrackActive && (
      hasWsRemoteIndices
        ? remoteSet.has(trackNum)
        : (!encInfo.isGpu && hasLocalProcTracks && !hasProcPct)
    );

    let trackPct = 0;
    if (isIgnored || isDoneOrFinalizing || isDbDone) {
      trackPct = 100;
    } else if (Array.isArray(job.tracks_progress) && typeof job.tracks_progress[idx] === 'number' && job.tracks_progress[idx] > 0) {
      trackPct = job.tracks_progress[idx];
    } else if (isTrackActive && hasProcPct) {
      trackPct = procPct;
    } else if (isTrackActive) {
      trackPct = typeof job.track_progress === 'number' && job.track_progress > 0 ? job.track_progress : 10;
    } else if (jobTracks.length === 0 && idx < completedCount) {
      trackPct = 100;
    }
    trackPct = Math.min(100, Math.max(0, trackPct));
    const isTrackDone = !isTrackActive && !isIgnored && trackPct >= 99.9;
    const visualWidth = isTrackActive ? Math.max(trackPct, 12) : trackPct;

    const trackEtaVal = (Array.isArray(job.tracks_eta) && typeof job.tracks_eta[idx] === 'number' && job.tracks_eta[idx] > 0)
      ? job.tracks_eta[idx]
      : (job.per_track_eta && typeof job.per_track_eta[trackNum] === 'number' && job.per_track_eta[trackNum] > 0)
      ? job.per_track_eta[trackNum]
      : (isTrackActive && (!activeTrackIndices || activeTrackIndices.length <= 1) && trackEta > 0 ? trackEta : 0);

    let trackEtaSeconds = trackEtaVal;
    if (isTrackActive && (!trackEtaSeconds || trackEtaSeconds <= 0)) {
      const dur = durSec || 1470;
      const speedRatio = Math.max(0.3, (fpsVal || (encInfo.isGpu ? 110 : 25)) / Math.max(1, activeTrackIndices.length) / 24.0);
      if (trackPct > 0 && dur > 0) {
        trackEtaSeconds = Math.round(((100 - trackPct) / 100) * (dur / speedRatio));
      }
    }

    const otherDurs = trackMeta
      .filter((other, oIdx) => oIdx !== idx && !other.isIgnored && other.durSec > 0)
      .map(other => other.durSec)
      .sort((a, b) => a - b);
    const medianOtherDurSec = otherDurs.length > 0
      ? otherDurs[Math.floor(otherDurs.length / 2)]
      : 0;
    const isLikelyPlayAll = totalTracks >= 3 && durSec >= 3600 && medianOtherDurSec > 0 && durSec >= medianOtherDurSec * 2.0;
    const workSharePct = (!isIgnored && totalActiveWeight > 0)
      ? Math.max(1, Math.round((effectiveWeight / totalActiveWeight) * 100))
      : 0;
    const resLabel = formatResolutionLabel(resStr);

    return {
      jobId,
      idx,
      trackNum,
      totalTracks,
      trackId,
      rawFilename,
      discLabel: job.disc_label || 'DISC',
      discFormatClass: discBadgeClasses,
      dbTrack,
      canonicalTitle: dbTrack?.canonical_title && dbTrack.canonical_title !== dbTrack.raw_filename
        ? dbTrack.canonical_title
        : '',
      reasoning: dbTrack?.reasoning || '',
      isIgnored,
      isExported,
      isTrackActive,
      isRemoteTrack,
      isTrackDone,
      trackPct,
      visualWidth,
      trackEtaSeconds,
      effectiveWeight,
      workSharePct,
      durSec,
      resStr,
      resLabel,
      sizeBytes,
      isLikelyPlayAll,
      medianOtherDurSec,
    };
  });
}

function getQuickProfileChoices(discRaw) {
  const is4K = discRaw.includes('4K') || discRaw.includes('UHD');
  const isBd = !is4K && (discRaw.includes('BD') || discRaw.includes('BLURAY') || discRaw.includes('BLU-RAY'));
  if (is4K) {
    return [
      { id: 'uhd_4k', label: 'Remux Passthrough', icon: Zap },
      { id: 'uhd_4k_compressed', label: 'Compressed (GPU)', icon: GpuCardIcon },
    ];
  }
  if (isBd) {
    return [
      { id: 'bluray_live_action', label: 'Live Action (GPU)', icon: Zap },
      { id: 'bluray_animation', label: 'Animation / CGI (10-bit)', icon: Sparkles },
      { id: 'bluray_archival', label: 'Archival (CPU)', icon: Cpu },
    ];
  }
  return [
    { id: 'dvd_live_action', label: 'Live Action / 3D CGI (CPU)', icon: Film },
    { id: 'dvd_animation', label: '2D Animation (CPU)', icon: Sparkles },
  ];
}

export default function TranscodeQueue({ activeJobs = {}, transcodeQueue = [], gpuInfo = null, settings = {}, onIgnoreTrack = null, onConfirmProfile = null }) {
  const [showQueuedList, setShowQueuedList] = useState(false);
  const [layoutCols, setLayoutCols] = useState(2);
  const [selectedTrackRef, setSelectedTrackRef] = useState(null);
  const [confirmingByJob, setConfirmingByJob] = useState({});
  const firstSeenOrderRef = useRef(new Map());
  const isGlobalCpu = (settings?.encoder_type || 'nvenc').toLowerCase() === 'cpu';

  const isAwaitingProfileJob = (j) => j && (j.stage === 'awaiting_profile' || j.status === 'awaiting_profile');

  // Filter all jobs currently in the transcoding, awaiting_profile, or finalizing stage
  const allTranscodeJobs = Object.values(activeJobs).filter(j =>
    j && (j.stage === 'transcoding' || j.stage === 'finalizing' || j.stage === 'awaiting_profile' || j.status === 'awaiting_profile' || j.track_progress !== undefined || j.status === 'transcoding')
  );
  const awaitingProfileCount = allTranscodeJobs.filter(isAwaitingProfileJob).length;

  const maxConcurrent = Number(settings?.max_concurrent_transcodes) || 3;
  const maxCpuConcurrent = Number(settings?.max_cpu_transcodes) || maxConcurrent;
  const maxGpuConcurrent = Number(settings?.max_gpu_transcodes) || maxConcurrent;
  const now = Date.now();

  // Prune fallback arrival timestamps for jobs no longer in the transcoding queue
  const currentTranscodeIds = new Set(allTranscodeJobs.map(j => j.job_id || j.id).filter(Boolean));
  for (const id of firstSeenOrderRef.current.keys()) {
    if (!currentTranscodeIds.has(id)) {
      firstSeenOrderRef.current.delete(id);
    }
  }

  // Earliest queued track creation timestamp per job (matches backend FIFO queue order)
  const earliestQueuedTrackMsByJob = new Map();
  for (const t of transcodeQueue) {
    if (!t?.job_id) continue;
    const ms = parseQueueTimestamp(t.created_at);
    if (ms === null) continue;
    const existing = earliestQueuedTrackMsByJob.get(t.job_id);
    if (existing === undefined || ms < existing) {
      earliestQueuedTrackMsByJob.set(t.job_id, ms);
    }
  }

  const getQueueOrderMs = (job) => {
    const jobId = job.job_id || job.id;
    let earliestTrackMs = null;
    if (Array.isArray(job.tracks)) {
      for (const t of job.tracks) {
        const ms = parseQueueTimestamp(t?.created_at);
        if (ms !== null && (earliestTrackMs === null || ms < earliestTrackMs)) {
          earliestTrackMs = ms;
        }
      }
    }
    if (earliestTrackMs !== null) return earliestTrackMs;
    const queuedMs = earliestQueuedTrackMsByJob.get(jobId);
    if (queuedMs !== undefined) return queuedMs;
    const jobMs = parseQueueTimestamp(job.created_at) ?? parseQueueTimestamp(job.started_at);
    if (jobMs !== null) return jobMs;
    let seenMs = firstSeenOrderRef.current.get(jobId);
    if (seenMs === undefined) {
      seenMs = now;
      firstSeenOrderRef.current.set(jobId, seenMs);
    }
    return seenMs;
  };

  const compareQueueFifo = (a, b) => {
    const timeDiff = getQueueOrderMs(a) - getQueueOrderMs(b);
    if (timeDiff !== 0) return timeDiff;
    const labelA = `${a.disc_label || ''}_${a.job_id || a.id || ''}`;
    const labelB = `${b.disc_label || ''}_${b.job_id || b.id || ''}`;
    return labelA.localeCompare(labelB);
  };

  // Find candidate jobs for actively transcoding:
  // 1. If backend explicitly flagged is_active_encode === true, it is active.
  // 2. Otherwise, check recent progress ticks (< 15s) with fps > 0 and track_progress < 100.
  const activeCandidates = allTranscodeJobs
    .filter(j => {
      if (isAwaitingProfileJob(j)) return false;
      if (j.is_active_encode === false) return false;
      if (j.is_active_encode === true) return true;
      const isRecent = j.last_progress_time ? (now - j.last_progress_time < 15000) : false;
      const isNotDone = typeof j.track_progress !== 'number' || j.track_progress < 100;
      const hasFps = (j.fps || 0) > 0;
      return isRecent && isNotDone && hasFps;
    })
    .sort(compareQueueFifo);

  // Limit fallback candidates per engine pool (up to maxGpuConcurrent GPU jobs + maxCpuConcurrent CPU jobs)
  const explicitActive = activeCandidates.filter(j => j.is_active_encode === true);
  const fallbackCandidates = activeCandidates.filter(j => j.is_active_encode !== true);
  const explicitGpuCount = explicitActive.filter(j => getJobEncoderInfo(j, settings).isGpu).length;
  const explicitCpuCount = explicitActive.length - explicitGpuCount;
  const gpuFallback = fallbackCandidates
    .filter(j => getJobEncoderInfo(j, settings).isGpu)
    .slice(0, Math.max(0, maxGpuConcurrent - explicitGpuCount));
  const cpuFallback = fallbackCandidates
    .filter(j => !getJobEncoderInfo(j, settings).isGpu)
    .slice(0, Math.max(0, maxCpuConcurrent - explicitCpuCount));
  const activeList = [...explicitActive, ...gpuFallback, ...cpuFallback];
  const activeJobIds = new Set(activeList.map(j => j.job_id || j.id));

  // Determine active engine landscape (Hybrid, pure GPU, or pure CPU)
  const activeEncoders = activeList.map(j => getJobEncoderInfo(j, settings));
  const hasActiveGpu = activeEncoders.some(e => e.isGpu);
  const hasActiveCpu = activeEncoders.some(e => !e.isGpu);
  const isHybrid = hasActiveGpu && hasActiveCpu;

  // Count total active encode processes across all jobs (handling multi-track concurrent encoding on same disc)
  const totalActiveEncodes = activeList.reduce((sum, j) => {
    if (j.active_transcodes_count && typeof j.active_transcodes_count === 'number') {
      return sum + j.active_transcodes_count;
    }
    return sum + (j.is_active_encode ? 1 : 0);
  }, 0);

  // Discs waiting for a transcode slot (exclude awaiting_profile, completed, or finalizing discs)
  const waitingJobs = allTranscodeJobs.filter(j =>
    !isAwaitingProfileJob(j) && !activeJobIds.has(j.job_id || j.id) && (j.progress || 0) < 99.9 && j.stage !== 'finalizing' && j.status !== 'completed'
  );
  const waitingCount = waitingJobs.length;

  // STABLE FIFO SORT: Pin awaiting_profile first, then keep all other cards in
  // original arrival order so starting to encode or finalizing never jumps cards.
  const sortedTranscodeJobs = [...allTranscodeJobs].sort((a, b) => {
    const aAwait = isAwaitingProfileJob(a) ? 1 : 0;
    const bAwait = isAwaitingProfileJob(b) ? 1 : 0;
    if (aAwait !== bAwait) return bAwait - aAwait;
    return compareQueueFifo(a, b);
  });

  const queuedTracks = transcodeQueue.filter(t => t.status === 'ripped');
  const isIdle = totalActiveEncodes === 0;
  const isEncoderActive = totalActiveEncodes > 0;

  // Aggregate encoding throughput (sum of FPS across all active transcode jobs)
  const totalFps = sortedTranscodeJobs
    .filter(job => activeJobIds.has(job.job_id || job.id))
    .reduce((sum, job) => sum + (typeof job.fps === 'number' && job.fps > 0 ? Math.round(job.fps) : 0), 0);

  const getDiscBadgeClasses = (discRaw, isActive, isDoneOrFinalizing) => {
    const is4K = discRaw.includes('4K') || discRaw.includes('UHD');
    const isBd = !is4K && (discRaw.includes('BD') || discRaw.includes('BLURAY') || discRaw.includes('BLU-RAY'));
    const isDvd = !is4K && !isBd && discRaw.includes('DVD');
    if (!isActive && !isDoneOrFinalizing) return 'bg-slate-900/80 text-slate-400 border-slate-800';
    if (is4K) return 'bg-sky-500/20 text-sky-300 border-sky-500/40 shadow-sm shadow-sky-500/10';
    if (isBd) return 'bg-blue-500/20 text-blue-300 border-blue-500/40 shadow-sm shadow-blue-500/10';
    if (isDvd) return 'bg-purple-500/20 text-purple-300 border-purple-500/40 shadow-sm shadow-purple-500/10';
    if (isDoneOrFinalizing) return 'bg-white/15 text-white border-white/40';
    return 'bg-slate-800 text-slate-300 border-slate-700/60';
  };

  const trackItemById = new Map();
  const jobCardById = new Map();
  const jobCards = sortedTranscodeJobs.map((job) => {
    const jobId = job.job_id || job.id;
    const isActive = activeJobIds.has(jobId);
    const overallPct = Math.round(job.progress || 0);
    const isDoneOrFinalizing = !isActive && (overallPct >= 99.9 || job.stage === 'finalizing' || job.status === 'completed');
    const fpsVal = isActive && job.fps ? Math.round(job.fps) : 0;
    const encInfo = getJobEncoderInfo(job, settings);

    const jobTracks = Array.isArray(job.tracks) ? job.tracks : [];
    const totalTracks = job.total_tracks || (Array.isArray(job.tracks_progress) ? job.tracks_progress.length : (jobTracks.length || 1));
    const completedTracksCount = typeof job.completed_tracks_count === 'number'
      ? job.completed_tracks_count
      : (Array.isArray(job.tracks_progress)
          ? job.tracks_progress.filter(p => p >= 99.9).length
          : jobTracks.filter(t => ['transcoded', 'identified', 'staged', 'exported', 'ignored'].includes(t.status)).length);
    const activeTrackIndices = Array.isArray(job.active_track_indices) && job.active_track_indices.length > 0
      ? job.active_track_indices
      : (isActive && job.track_index ? [job.track_index] : []);
    const queuedTracksCount = Math.max(0, totalTracks - completedTracksCount - activeTrackIndices.length);

    const trackEta = typeof job.track_eta === 'number' && job.track_eta > 0
      ? job.track_eta
      : (typeof job.eta === 'number' ? job.eta : 0);

    let totalEta = typeof job.total_eta === 'number' && job.total_eta > 0
      ? job.total_eta
      : (typeof job.disc_eta === 'number' && job.disc_eta > 0
          ? job.disc_eta
          : (typeof job.job_eta === 'number' && job.job_eta > 0 ? job.job_eta : 0));

    if ((!totalEta || (queuedTracksCount > 0 && totalEta <= trackEta)) && isActive && trackEta > 0) {
      if (queuedTracksCount > 0) {
        const fps = fpsVal || (encInfo.isGpu ? 110 : 25);
        const speedRatio = Math.max(0.3, fps / 24.0);
        let queuedSec = 0;
        if (jobTracks.length > 0) {
          jobTracks.forEach((t, i) => {
            const ignoredViaWs = Array.isArray(job.tracks_ignored) && Boolean(job.tracks_ignored[i]);
            if (t && !ignoredViaWs && !['transcoded', 'identified', 'staged', 'exported', 'ignored'].includes(t.status) && !activeTrackIndices.includes(i + 1)) {
              queuedSec += (t.duration_seconds || 1470) / speedRatio;
            }
          });
        }
        if (queuedSec === 0) {
          queuedSec = (queuedTracksCount * 1470) / speedRatio;
        }
        totalEta = Math.round(trackEta + queuedSec);
      } else {
        totalEta = trackEta;
      }
    }

    const discRaw = ((job.disc_type || '') + ' ' + (job.active_profile || '') + ' ' + (job.disc_label || '')).toUpperCase();
    const awaitingProfile = isAwaitingProfileJob(job);
    const discBadgeClasses = getDiscBadgeClasses(discRaw, isActive || awaitingProfile, isDoneOrFinalizing);
    const trackItems = buildJobTrackItems(job, {
      isActive,
      isDoneOrFinalizing,
      totalTracks,
      encInfo,
      fpsVal,
      trackEta,
      gpuInfo,
      discBadgeClasses,
    });
    trackItems.forEach((item) => {
      if (item.trackId) trackItemById.set(item.trackId, item);
    });

    const card = {
      job,
      jobId,
      isActive,
      awaitingProfile,
      discRaw,
      overallPct,
      isDoneOrFinalizing,
      fpsVal,
      encInfo,
      totalTracks,
      queuedTracksCount,
      trackEta,
      totalEta,
      discBadgeClasses,
      trackItems,
    };
    jobCardById.set(jobId, card);
    return card;
  });

  const selectedTrackInfo = selectedTrackRef
    ? (trackItemById.get(selectedTrackRef.trackId)
        || jobCardById.get(selectedTrackRef.jobId)?.trackItems?.[selectedTrackRef.idx]
        || selectedTrackRef.fallbackTrack
        || null)
    : null;

  const openTrackModal = (item) => {
    setSelectedTrackRef({
      jobId: item.jobId,
      idx: item.idx,
      trackId: item.trackId,
      fallbackTrack: item,
    });
  };

  return (
    <section className="bg-surface-925/95 border border-slate-800/90 rounded-2xl p-5 shadow-xl space-y-4">
      {/* Header */}
      <div className="flex items-center justify-between pb-3 border-b border-slate-800/60 flex-wrap gap-3">
        <div className="flex items-center space-x-3">
          <div
            className={`p-2 rounded-xl border transition-colors shrink-0 flex items-center justify-center ${
              isHybrid ? 'space-x-1.5' : ''
            } ${
              isEncoderActive
                ? (isHybrid
                    ? 'border-transparent shadow-lg shadow-emerald-500/10'
                    : hasActiveGpu
                    ? 'bg-gradient-to-br from-emerald-500/20 to-teal-500/20 text-emerald-400 border-emerald-500/30 shadow-lg shadow-emerald-500/10'
                    : 'bg-gradient-to-br from-yellow-500/20 to-amber-500/20 text-yellow-400 border-yellow-500/30 shadow-lg shadow-yellow-500/10')
                : 'bg-surface-800 text-slate-400 border-slate-700/60'
            }`}
            style={
              isEncoderActive && isHybrid
                ? {
                    background:
                      'linear-gradient(90deg, #0f3538 0%, #373324 100%) padding-box, linear-gradient(90deg, rgba(52, 211, 153, 0.45) 0%, rgba(250, 204, 21, 0.45) 100%) border-box',
                  }
                : undefined
            }
          >
            {isHybrid ? (
              <>
                <GpuCardIcon className={`w-5 h-5 ${isEncoderActive ? 'animate-pulse text-emerald-400' : ''}`} />
                <span className="text-slate-500 text-xs font-mono font-bold">+</span>
                <Cpu className={`w-4 h-4 ${isEncoderActive ? 'animate-pulse text-yellow-400' : ''}`} />
              </>
            ) : hasActiveGpu || (!hasActiveCpu && !isGlobalCpu) ? (
              <GpuCardIcon className={`w-5 h-5 ${isEncoderActive ? 'animate-pulse text-emerald-400' : ''}`} />
            ) : (
              <Cpu className={`w-5 h-5 ${isEncoderActive ? 'animate-pulse text-yellow-400' : ''}`} />
            )}
          </div>
          <div>
            <div className="flex items-center space-x-2">
              <h2 className="text-base font-bold text-white tracking-wide">Transcoding Queue</h2>
              {awaitingProfileCount > 0 && (
                <span className="inline-flex items-center space-x-1 px-2.5 py-0.5 rounded-full text-[11px] font-mono font-semibold bg-amber-500/15 text-amber-300 border border-amber-500/30">
                  <PauseCircle className="w-3 h-3 shrink-0" />
                  <span>{awaitingProfileCount} Needs Profile</span>
                </span>
              )}
              <span
                className="pill-neutral"
                title={totalActiveEncodes > 0 ? `Total encoding throughput: ${totalFps.toLocaleString()} FPS across ${totalActiveEncodes} active encode${totalActiveEncodes === 1 ? '' : 's'}` : undefined}
              >
                {totalActiveEncodes > 0 ? (
                  <>
                    <span>{totalActiveEncodes} Encoding</span>
                    <span className="text-slate-500">•</span>
                    <span>{totalFps.toLocaleString()} FPS</span>
                  </>
                ) : (
                  <span>Idle</span>
                )}

                {(waitingCount > 0 || queuedTracks.length > 0) && (
                  <>
                    <span className="text-slate-500">•</span>
                    {waitingCount > 0 && queuedTracks.length === 0 ? (
                      <span>{waitingCount} {waitingCount === 1 ? 'Disc' : 'Discs'} Queued</span>
                    ) : (
                      <>
                        {waitingCount > 0 && (
                          <span>{waitingCount} {waitingCount === 1 ? 'Disc' : 'Discs'}</span>
                        )}
                        {waitingCount > 0 && queuedTracks.length > 0 && (
                          <span className="text-slate-500">•</span>
                        )}
                        {queuedTracks.length > 0 && (
                          <span>{queuedTracks.length} {queuedTracks.length === 1 ? 'Track' : 'Tracks'} Queued</span>
                        )}
                      </>
                    )}
                  </>
                )}
              </span>
            </div>
            <p className="text-xs text-slate-400">
              {isHybrid
                ? `Intelligent Routing • Blu-rays on NVIDIA NVENC (Max ${maxGpuConcurrent}) • DVDs on CPU x265 (Max ${maxCpuConcurrent})`
                : (hasActiveGpu || (!hasActiveCpu && !isGlobalCpu)
                    ? `Hardware NVENC H.265 compression • NVIDIA GPU • Max ${maxGpuConcurrent} concurrent encodes`
                    : `Software x265 CPU compression • Film IVTC Detelecine • Max ${maxCpuConcurrent} concurrent encodes`)}
            </p>
          </div>
        </div>

        {/* View Layout Switcher (2 Columns vs 3 Columns) */}
        <div className="flex items-center space-x-2 flex-wrap">
          {/* View Layout Switcher (2 Columns vs 3 Columns vs 4 Columns) */}
          <div className="flex items-center p-0.5 rounded-lg bg-surface-950 border border-slate-800 text-xs">
            <button
              onClick={() => setLayoutCols(2)}
              className={`flex items-center space-x-1.5 px-2.5 py-1 rounded-md font-medium transition ${
                layoutCols === 2
                  ? 'bg-slate-800 text-white shadow-sm font-semibold'
                  : 'text-slate-400 hover:text-slate-200'
              }`}
              title="2 Columns (Wider cards)"
            >
              <Columns2 className="w-3.5 h-3.5" />
              <span>2 Col</span>
            </button>
            <button
              onClick={() => setLayoutCols(3)}
              className={`flex items-center space-x-1.5 px-2.5 py-1 rounded-md font-medium transition ${
                layoutCols === 3
                  ? 'bg-slate-800 text-white shadow-sm font-semibold'
                  : 'text-slate-400 hover:text-slate-200'
              }`}
              title="3 Columns (Standard grid)"
            >
              <Columns3 className="w-3.5 h-3.5" />
              <span>3 Col</span>
            </button>
            <button
              onClick={() => setLayoutCols(4)}
              className={`flex items-center space-x-1.5 px-2.5 py-1 rounded-md font-medium transition ${
                layoutCols === 4
                  ? 'bg-slate-800 text-white shadow-sm font-semibold'
                  : 'text-slate-400 hover:text-slate-200'
              }`}
              title="4 Columns (Compact grid)"
            >
              <Columns4 className="w-3.5 h-3.5" />
              <span>4 Col</span>
            </button>
          </div>
        </div>
      </div>

      {/* Transcode Job Cards */}
      {sortedTranscodeJobs.length > 0 ? (
        <div className={`grid grid-cols-1 ${
          layoutCols === 2
            ? 'md:grid-cols-2'
            : layoutCols === 4
            ? 'md:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4'
            : 'md:grid-cols-2 lg:grid-cols-3'
        } gap-4`}>
          {jobCards.map(({
            job,
            jobId,
            isActive,
            awaitingProfile,
            discRaw,
            overallPct,
            isDoneOrFinalizing,
            fpsVal,
            encInfo,
            totalTracks,
            queuedTracksCount,
            trackEta,
            totalEta,
            discBadgeClasses,
            trackItems,
          }) => {
            if (awaitingProfile) {
              const previewThumbs = Array.isArray(job.preview_thumbnails) ? job.preview_thumbnails : [];
              const choices = getQuickProfileChoices(discRaw);
              const pendingChoice = confirmingByJob[jobId];
              return (
                <div
                  key={jobId}
                  className="rounded-xl p-4 shadow-lg relative overflow-hidden space-y-3 bg-surface-950/95 border border-amber-500/50 ring-1 ring-amber-500/25 shadow-amber-950/30"
                >
                  <div className="flex items-center justify-between gap-2">
                    <div className="flex items-center min-w-0 truncate">
                      <span className={`px-2.5 py-0.5 text-xs font-bold font-mono rounded-md border truncate ${discBadgeClasses}`} title={job.disc_label || 'DISC'}>
                        {job.disc_label || 'DISC'}
                      </span>
                    </div>
                    <span className="px-2.5 py-0.5 text-[11px] font-bold font-mono rounded-full border flex items-center space-x-1.5 shrink-0 bg-amber-500/15 text-amber-300 border-amber-500/30">
                      <PauseCircle className="w-3.5 h-3.5 shrink-0" />
                      <span>Needs Profile</span>
                    </span>
                  </div>

                  {previewThumbs.length > 0 && (
                    <div className="grid grid-cols-3 gap-2">
                      {previewThumbs.slice(0, 3).map((src, pIdx) => (
                        <div key={pIdx} className="aspect-video rounded-lg overflow-hidden bg-slate-900 border border-slate-800">
                          <img
                            src={src}
                            alt={`Preview frame ${pIdx + 1} for ${job.disc_label || 'disc'}`}
                            className="w-full h-full object-cover"
                          />
                        </div>
                      ))}
                    </div>
                  )}

                  <p className="text-xs text-amber-200/90 leading-relaxed line-clamp-3">
                    {job.triage_reasoning || 'Could not confidently determine Live Action vs. Animation automatically. Choose the profile below to start transcoding.'}
                  </p>

                  <div className="flex flex-wrap items-center gap-2 pt-1">
                    {choices.map((choice) => {
                      const ChoiceIcon = choice.icon;
                      const isSuggested = job.suggested_profile === choice.id;
                      const isSubmitting = pendingChoice === choice.id;
                      return (
                        <button
                          key={choice.id}
                          type="button"
                          disabled={Boolean(pendingChoice) || !onConfirmProfile}
                          onClick={async () => {
                            if (!onConfirmProfile) return;
                            setConfirmingByJob(prev => ({ ...prev, [jobId]: choice.id }));
                            try {
                              await onConfirmProfile(jobId, choice.id);
                            } finally {
                              setConfirmingByJob(prev => {
                                const next = { ...prev };
                                delete next[jobId];
                                return next;
                              });
                            }
                          }}
                          className={`flex items-center space-x-1.5 px-3 py-1.5 rounded-lg text-xs font-semibold border transition disabled:opacity-50 ${
                            isSuggested
                              ? 'bg-amber-500/20 hover:bg-amber-500/30 text-amber-100 border-amber-400/50'
                              : 'bg-slate-900 hover:bg-slate-800 text-slate-200 border-slate-700 hover:border-slate-500'
                          }`}
                        >
                          <ChoiceIcon className={`w-3.5 h-3.5 shrink-0 ${isSubmitting ? 'animate-spin' : ''}`} />
                          <span>{isSubmitting ? 'Starting...' : choice.label}</span>
                        </button>
                      );
                    })}
                  </div>
                </div>
              );
            }
            return (
              <div
                key={jobId}
                className={`rounded-xl p-4 shadow-sm relative overflow-hidden space-y-3 transition-colors duration-200 ${
                  isActive
                    ? encInfo.cardActiveClasses
                    : isDoneOrFinalizing
                    ? 'bg-surface-900/95 border border-white/80 ring-2 ring-white/30 shadow-lg shadow-white/15 animate-card-flash-glow'
                    : 'bg-surface-950/40 border border-slate-800/80 opacity-75'
                }`}
              >
                {isDoneOrFinalizing && (
                  <div
                    className="absolute inset-0 rounded-xl bg-white pointer-events-none z-30 animate-card-flash"
                    aria-hidden="true"
                  />
                )}
                {/* Disc Header */}
                <div className="flex items-center justify-between gap-2">
                  <div className="flex items-center min-w-0 truncate">
                    <span className={`px-2.5 py-0.5 text-xs font-bold font-mono rounded-md border truncate ${discBadgeClasses}`} title={job.disc_label || 'DISC'}>
                      {job.disc_label || 'DISC'}
                    </span>
                  </div>

                  <div className="flex items-center shrink-0">
                    {/* Combined Engine & Throughput Pill */}
                    <span
                      className={`px-2.5 py-0.5 text-[11px] font-bold font-mono rounded-full border flex items-center space-x-1.5 shrink-0 ${
                        isActive
                          ? encInfo.badgeClasses
                          : isDoneOrFinalizing
                          ? 'bg-white/15 text-white border-white/40 shadow-sm shadow-white/20 animate-pulse'
                          : 'bg-slate-900/80 text-slate-500 border-slate-800'
                      }`}
                      title={`Target Encoder: ${encInfo.engineName}${isActive ? ` • Throughput: ${fpsVal} fps` : ''}`}
                    >
                      {encInfo.isGpu ? (
                        <GpuCardIcon className={`w-3.5 h-3.5 shrink-0 ${isActive ? 'text-emerald-400' : isDoneOrFinalizing ? 'text-white' : 'text-slate-500'}`} />
                      ) : (
                        <Cpu className={`w-3.5 h-3.5 shrink-0 ${isActive ? 'text-yellow-400' : isDoneOrFinalizing ? 'text-white' : 'text-slate-500'}`} />
                      )}
                      <span>{encInfo.badgeLabel}</span>

                      <span className="opacity-40 font-normal shrink-0">•</span>

                      {isActive ? (
                        <span className="flex items-center space-x-1 shrink-0">
                          <Activity className={`w-3 h-3 animate-pulse shrink-0 ${encInfo.isGpu ? 'text-emerald-400' : 'text-yellow-400'}`} />
                          <span>{fpsVal} fps</span>
                        </span>
                      ) : isDoneOrFinalizing ? (
                        <span className="flex items-center space-x-1 shrink-0">
                          <CheckCircle2 className="w-3 h-3 text-white shrink-0" />
                          <span>Finalizing</span>
                        </span>
                      ) : (
                        <span className="flex items-center space-x-1 shrink-0 opacity-70">
                          <Activity className="w-3 h-3 shrink-0" />
                          <span>0 FPS</span>
                        </span>
                      )}
                    </span>
                  </div>
                </div>

                {/* Profile & Technical Specs Row */}
                <div className={`flex items-center space-x-2 text-[11px] font-mono px-0.5 truncate ${isActive ? 'text-slate-400' : 'text-slate-500'}`}>
                  <span className={`font-semibold shrink-0 ${isActive ? encInfo.pctColor : 'text-slate-500'}`}>
                    {encInfo.profileName}
                  </span>
                  <span className="text-slate-600 shrink-0">•</span>
                  <span className="truncate">
                    {encInfo.techSummary}
                  </span>
                </div>

                {/* Progress Bar (Disc Progress) */}
                <div className="space-y-1.5">
                  <div className="flex justify-between items-center text-xs">
                    <span className={isActive ? 'text-slate-300 font-medium' : (isDoneOrFinalizing ? 'text-white font-medium' : 'text-slate-500')}>
                      {isDoneOrFinalizing
                        ? 'Transcode Complete • Finalizing & Staging...'
                        : (isActive 
                            ? (job.active_track_indices && job.active_track_indices.length > 1
                                ? `Transcoding Tracks ${job.active_track_indices.join(', ')} of ${job.total_tracks}`
                                : (job.track_index && job.total_tracks
                                    ? `Transcoding Track ${job.track_index} of ${job.total_tracks}`
                                    : 'Transcoding...'))
                            : (job.total_tracks 
                                ? (job.track_index && job.track_index > 1 
                                    ? `Waiting in Queue (${job.track_index} of ${job.total_tracks})` 
                                    : `Waiting in Queue (${job.total_tracks} Tracks)`)
                                : 'Waiting in Queue'))}
                    </span>
                    <span className={`font-mono font-bold ${isActive ? encInfo.pctColor : (isDoneOrFinalizing ? 'text-white' : 'text-slate-500')}`}>
                      {isDoneOrFinalizing ? '100%' : `${overallPct}%`}
                    </span>
                  </div>
                  {totalTracks > 1 ? (
                    <div className={`w-full flex items-center ${totalTracks > 20 ? 'gap-1' : 'gap-1.5'} h-2.5`}>
                      {trackItems.map((item) => {
                        const {
                          idx,
                          trackNum,
                          canonicalTitle,
                          rawFilename,
                          isIgnored,
                          isTrackActive,
                          isRemoteTrack,
                          isTrackDone,
                          trackPct,
                          visualWidth,
                          trackEtaSeconds,
                          effectiveWeight,
                          workSharePct,
                          durSec,
                          resLabel,
                          sizeBytes,
                        } = item;
                        const etaSnippet = isTrackActive
                          ? (trackEtaSeconds > 0 ? ` • ETA: ${formatEtaTime(trackEtaSeconds)}` : ' • ETA: Calculating...')
                          : '';
                        const trackTitleDesc = canonicalTitle
                          ? ` (${canonicalTitle})`
                          : (rawFilename ? ` (${rawFilename})` : '');
                        const metaParts = [
                          durSec > 0 ? formatDuration(durSec) : '',
                          resLabel,
                          formatFileSize(sizeBytes),
                          (!isIgnored && workSharePct > 0) ? `${workSharePct}% of work` : '',
                        ].filter(Boolean);
                        const metaSnippet = metaParts.length > 0 ? ` • ${metaParts.join(' • ')}` : '';
                        const statusText = isTrackActive
                          ? `${Math.round(trackPct)}% (${isRemoteTrack ? 'Remote Encoding' : 'Encoding'}${etaSnippet})`
                          : isIgnored
                          ? '100% (Ignored / Excluded)'
                          : isTrackDone
                          ? '100% (Complete)'
                          : '0% (Queued)';
                        const actionHint = isIgnored ? 'Click for details' : 'Click to inspect / ignore';

                        return (
                          <div
                            key={idx}
                            role="button"
                            tabIndex={0}
                            onClick={() => openTrackModal(item)}
                            onKeyDown={(e) => {
                              if (e.key === 'Enter' || e.key === ' ') {
                                e.preventDefault();
                                openTrackModal(item);
                              }
                            }}
                            className={
                              isIgnored
                                ? 'h-full shrink-0 bg-slate-800/90 rounded-full overflow-hidden p-[1px] cursor-pointer hover:ring-1 hover:ring-slate-400/60 transition'
                                : `h-full ${totalTracks > 12 ? 'min-w-[4px]' : 'min-w-[6px]'} bg-slate-800/90 rounded-full overflow-hidden p-[1px] cursor-pointer hover:ring-1 hover:ring-white/50 hover:brightness-125 transition`
                            }
                            style={isIgnored ? { width: '8px' } : { flexGrow: effectiveWeight, flexBasis: 0 }}
                            title={`Track ${trackNum} of ${totalTracks}${trackTitleDesc}${metaSnippet}: ${statusText} • ${actionHint}`}
                          >
                            <div
                              className={`h-full rounded-full transition-[width] duration-300 ease-out ${
                                isIgnored
                                  ? 'bg-slate-600/60'
                                  : isDoneOrFinalizing
                                  ? 'bg-white/90 shadow-sm shadow-white/40 animate-pulse'
                                  : isTrackActive
                                  ? encInfo.progressGradient
                                  : isTrackDone
                                  ? (isActive
                                      ? (encInfo.isGpu ? 'bg-emerald-500/45' : 'bg-amber-500/45')
                                      : 'bg-slate-600/80')
                                  : 'bg-slate-700/60'
                              }`}
                              style={{ width: `${visualWidth}%` }}
                            />
                          </div>
                        );
                      })}
                    </div>
                  ) : (() => {
                    const singleItem = trackItems[0] || {
                      jobId,
                      idx: 0,
                      trackNum: 1,
                      totalTracks: 1,
                      trackId: `${jobId}_t01`,
                      rawFilename: '',
                      discLabel: job.disc_label || 'DISC',
                      discFormatClass: discBadgeClasses,
                      durSec: 0,
                      resLabel: '',
                      sizeBytes: 0,
                      workSharePct: 100,
                      trackPct: overallPct,
                      trackEtaSeconds: totalEta || trackEta,
                      isTrackActive: isActive,
                      isTrackDone: isDoneOrFinalizing,
                      isIgnored: false,
                      isExported: false,
                    };
                    const singleMetaParts = [
                      singleItem.durSec > 0 ? formatDuration(singleItem.durSec) : '',
                      singleItem.resLabel,
                      formatFileSize(singleItem.sizeBytes),
                    ].filter(Boolean);
                    const singleMetaPrefix = singleMetaParts.length > 0 ? `${singleMetaParts.join(' • ')} • ` : '';

                    return (
                      <div
                        role="button"
                        tabIndex={0}
                        onClick={() => openTrackModal(singleItem)}
                        onKeyDown={(e) => {
                          if (e.key === 'Enter' || e.key === ' ') {
                            e.preventDefault();
                            openTrackModal(singleItem);
                          }
                        }}
                        className="w-full bg-slate-800 rounded-full h-2.5 overflow-hidden p-0.5 cursor-pointer hover:ring-1 hover:ring-white/50 hover:brightness-125 transition"
                        title={
                          isActive
                            ? `${singleMetaPrefix}${Math.round(overallPct)}% (Encoding • ETA: ${formatEtaTime(totalEta || trackEta)}) • Click to inspect / ignore`
                            : isDoneOrFinalizing
                            ? `${singleMetaPrefix}100% (Finalizing) • Click to inspect`
                            : `${singleMetaPrefix}0% (Queued) • Click to inspect / ignore`
                        }
                      >
                        <div
                          className={`h-full rounded-full transition-[width] duration-300 ease-out ${
                            isActive
                              ? encInfo.progressGradient
                              : isDoneOrFinalizing
                              ? 'bg-white/90 shadow-sm shadow-white/40 animate-pulse'
                              : 'bg-slate-700/60'
                          }`}
                          style={{ width: `${isDoneOrFinalizing ? 100 : Math.min(100, Math.max(0, overallPct))}%` }}
                        />
                      </div>
                    );
                  })()}
                </div>

                {/* Meta details: Optical source & Live ETA */}
                <div className="pt-2 border-t border-slate-800/80 flex items-center justify-between text-[11px] font-mono text-slate-400">
                  <div className="flex items-center space-x-1.5 truncate min-w-0">
                    <span className="text-slate-500">Source:</span>
                    <span className={`${isActive ? 'text-slate-300' : 'text-slate-500'} font-medium truncate`}>
                      {job.optical_device && job.optical_device !== 'staging' ? job.optical_device : 'SSD Staging'}
                    </span>
                  </div>
                  <div className={`flex items-center space-x-1.5 ${isActive ? 'text-slate-400' : 'text-slate-500'} shrink-0 ml-2`}>
                    <Clock className="w-3 h-3 text-slate-500 shrink-0" />
                    {isActive ? (
                      <span
                        className="font-mono"
                        title={
                          totalTracks > 1
                            ? `Total Disc ETA: ${formatEtaTime(totalEta || trackEta)} (${queuedTracksCount} queued track${queuedTracksCount === 1 ? '' : 's'} remaining)`
                            : `ETA: ${formatEtaTime(totalEta || trackEta)}`
                        }
                      >
                        <span>ETA: <span className="text-slate-200 font-semibold">{formatEtaTime(totalEta || trackEta)}</span></span>
                      </span>
                    ) : (
                      <span>{isDoneOrFinalizing ? 'Finalizing' : 'In Queue'}</span>
                    )}
                  </div>
                </div>
              </div>
            );
          })}
        </div>
      ) : (
        /* Empty / Idle State */
        <div className="py-12 text-center">
          {hasActiveGpu || (!hasActiveCpu && !isGlobalCpu) ? (
            <GpuCardIcon className="w-12 h-12 text-slate-600 mx-auto mb-3" />
          ) : (
            <Cpu className="w-12 h-12 text-slate-600 mx-auto mb-3" />
          )}
          <h3 className="text-slate-300 font-medium text-base">
            Transcoding Engine Idle
          </h3>
          <p className="text-xs text-slate-500 max-w-md mx-auto mt-1">
            Optical drives dump raw video to high-speed SSD staging in 5–8 minutes and auto-eject. Background hardware NVENC (NVIDIA GPU) and CPU x265 transcoding will automatically activate here according to media quality profiles.
          </p>
        </div>
      )}

      {/* Queued Tracks Drawer (if any individual tracks are waiting) */}
      {queuedTracks.length > 0 && (
        <div className="pt-2 border-t border-slate-800/60">
          <button
            onClick={() => setShowQueuedList(!showQueuedList)}
            className="flex items-center justify-between w-full text-xs font-semibold text-slate-400 hover:text-slate-200 py-1.5 transition"
          >
            <div className="flex items-center space-x-2">
              <Layers className={`w-3.5 h-3.5 ${isIdle ? 'text-slate-500' : 'text-indigo-400'}`} />
              <span>Upcoming Tracks Queue ({queuedTracks.length} tracks waiting in SSD cache)</span>
            </div>
            {showQueuedList ? <ChevronUp className="w-4 h-4" /> : <ChevronDown className="w-4 h-4" />}
          </button>

          {showQueuedList && (
            <div className="mt-2.5 max-h-48 overflow-y-auto rounded-lg border border-slate-800 bg-surface-950 divide-y divide-slate-800/60 text-xs font-mono">
              {queuedTracks.map((t, idx) => {
                const trackGpu = (t.encoder_type === 'nvenc') || 
                                 (t.disc_type === 'BD') || 
                                 (t.active_profile?.includes('nvenc') || t.active_profile?.includes('bluray')) ||
                                 (t.disc_label?.toUpperCase().includes('MORTY'));
                const discRaw = ((t.disc_type || '') + ' ' + (t.active_profile || '') + ' ' + (t.disc_label || '')).toUpperCase();
                const is4K = discRaw.includes('4K') || discRaw.includes('UHD') || t.disc_type === '4K';
                const isBd = !is4K && (discRaw.includes('BD') || discRaw.includes('BLURAY') || discRaw.includes('BLU-RAY'));
                const isDvd = !is4K && !isBd && discRaw.includes('DVD');
                const badgeCls = is4K
                  ? 'bg-sky-500/15 text-sky-300 border-sky-500/30'
                  : isBd
                  ? 'bg-blue-500/15 text-blue-300 border-blue-500/30'
                  : isDvd
                  ? 'bg-purple-500/15 text-purple-300 border-purple-500/30'
                  : 'bg-indigo-500/15 text-indigo-300 border-indigo-500/30';
                const matchedItem = trackItemById.get(t.id);
                const drawerTrackItem = matchedItem || {
                  jobId: t.job_id,
                  idx: typeof t.track_index === 'number' ? t.track_index : 0,
                  trackNum: typeof t.track_index === 'number' ? t.track_index + 1 : 1,
                  totalTracks: jobCardById.get(t.job_id)?.totalTracks || 1,
                  trackId: t.id,
                  rawFilename: t.raw_filename || '',
                  discLabel: t.disc_label || 'DISC',
                  discFormatClass: badgeCls,
                  dbTrack: t,
                  canonicalTitle: t.canonical_title || '',
                  reasoning: t.reasoning || '',
                  isIgnored: false,
                  isExported: false,
                  isTrackActive: false,
                  isRemoteTrack: false,
                  isTrackDone: false,
                  trackPct: 0,
                  visualWidth: 0,
                  trackEtaSeconds: 0,
                  workSharePct: 0,
                  durSec: t.duration_seconds || 0,
                  resLabel: '',
                  sizeBytes: t.file_size_bytes || 0,
                  isLikelyPlayAll: false,
                  medianOtherDurSec: 0,
                };
                return (
                  <div
                    key={t.id}
                    role="button"
                    tabIndex={0}
                    onClick={() => openTrackModal(drawerTrackItem)}
                    onKeyDown={(e) => {
                      if (e.key === 'Enter' || e.key === ' ') {
                        e.preventDefault();
                        openTrackModal(drawerTrackItem);
                      }
                    }}
                    className="p-2.5 flex items-center justify-between text-slate-300 hover:bg-slate-900/60 cursor-pointer transition"
                    title="Click to inspect or ignore track"
                  >
                    <div className="flex items-center space-x-2.5 truncate">
                      <span className="text-slate-500 text-[10px]">#{idx + 1}</span>
                      <span className={`px-2.5 py-0.5 rounded-full text-[11px] font-mono font-semibold border shadow-sm ${badgeCls}`}>
                        {t.disc_label || 'DISC'}
                      </span>
                      <span className={`px-2.5 py-0.5 rounded-full text-[11px] font-mono font-semibold border shadow-sm ${
                        trackGpu ? 'bg-emerald-500/15 text-emerald-300 border-emerald-500/30' : 'bg-yellow-500/15 text-yellow-300 border-yellow-500/30'
                      }`}>
                        {trackGpu ? 'NVIDIA NVENC' : 'CPU x265'}
                      </span>
                      <span className="truncate text-slate-300 font-sans">{t.raw_filename}</span>
                    </div>
                    <div className="flex items-center space-x-3 shrink-0 text-slate-400 text-[11px]">
                      <span>{formatDuration(t.duration_seconds)}</span>
                      <span className="text-[11px] font-mono font-semibold text-amber-300 bg-amber-500/15 px-2.5 py-0.5 rounded-full border border-amber-500/30 shadow-sm">
                        Queued
                      </span>
                    </div>
                  </div>
                );
              })}
            </div>
          )}
        </div>
      )}

      <TranscodeTrackModal
        trackInfo={selectedTrackInfo}
        onClose={() => setSelectedTrackRef(null)}
        onConfirmIgnore={onIgnoreTrack}
      />
    </section>
  );
}
