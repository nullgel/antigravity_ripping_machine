import React, { useState, useEffect, useRef } from 'react';
import { Disc3, Settings, RefreshCw, HardDrive, Folder, Columns2, Columns3, Columns4, Server, GripHorizontal, Check, RotateCcw } from 'lucide-react';
import {
  DndContext,
  DragOverlay,
  PointerSensor,
  TouchSensor,
  KeyboardSensor,
  closestCenter,
  useSensor,
  useSensors,
} from '@dnd-kit/core';
import {
  SortableContext,
  arrayMove,
  rectSortingStrategy,
  sortableKeyboardCoordinates,
} from '@dnd-kit/sortable';
import DriveCard from './components/DriveCard';
import SortableDriveCard from './components/SortableDriveCard';
import TranscodeQueue from './components/TranscodeQueue';
import StagingQueue from './components/StagingQueue';
import RecentJobs from './components/RecentJobs';
import LiveLogs from './components/LiveLogs';
import SettingsModal from './components/SettingsModal';
import StorageBrowserModal from './components/StorageBrowserModal';
import LensCleaningModal from './components/LensCleaningModal';
import ReidentifySummaryModal from './components/ReidentifySummaryModal';
import ClusterTelemetryModal from './components/ClusterTelemetryModal';
import HeaderTelemetryWidget from './components/HeaderTelemetryWidget';
import LensCleaningDiscIcon from './components/icons/LensCleaningDiscIcon';
import LogoIcon from './components/icons/LogoIcon';
import { APP_VERSION } from './version';
import useTelemetrySocket from './hooks/useTelemetrySocket';
import {
  fetchTelemetrySnapshot,
  fetchDashboardState,
  refreshDrivesApi,
  ejectDriveApi,
  closeTrayApi,
  cleanDriveApi,
  startRipApi,
  retryDriveApi,
  ignoreDriveApi,
  allowSeriesReripApi,
  resumeRawJobApi,
  clearJobsApi,
  approveTrackApi,
  discardTrackApi,
  reidentifyStagingApi,
  revertAiMatchApi,
  bulkAssignStagingApi,
  updateTrackApi,
  approveAllStagingApi,
  ignoreTranscodeTrackApi,
  confirmTranscodeProfileApi,
  saveSettingsApi,
  updateDriveOrderApi,
} from './api/agrmApi';

export default function App() {
  const [drives, setDrives] = useState([]);
  const [activeJobs, setActiveJobs] = useState({});
  const [transcodeQueue, setTranscodeQueue] = useState([]);
  const [stagingTracks, setStagingTracks] = useState([]);
  const [jobs, setJobs] = useState([]);
  const [logs, setLogs] = useState([]);
  const [settings, setSettings] = useState({});
  const [gpuInfo, setGpuInfo] = useState(null);
  const [cpuInfo, setCpuInfo] = useState(null);
  const [isSettingsOpen, setIsSettingsOpen] = useState(false);
  const [isStorageOpen, setIsStorageOpen] = useState(false);
  const [isCleaningOpen, setIsCleaningOpen] = useState(false);
  const [isClusterOpen, setIsClusterOpen] = useState(false);
  const [cleaningStatus, setCleaningStatus] = useState({});
  const [completedDrives, setCompletedDrives] = useState({});
  const [abortedDrives, setAbortedDrives] = useState({});
  const [isRefreshingDrives, setIsRefreshingDrives] = useState(false);
  const [isReorderDrives, setIsReorderDrives] = useState(false);
  const [activeDragDriveId, setActiveDragDriveId] = useState(null);
  const activeDragDriveIdRef = useRef(null);
  const [isSavingDriveOrder, setIsSavingDriveOrder] = useState(false);
  const settingsRef = useRef(settings);
  settingsRef.current = settings;
  const [bulkExportProgressByKey, setBulkExportProgressByKey] = useState({});
  const [isBulkExporting, setIsBulkExporting] = useState(false);
  const activeBulkExportsRef = React.useRef(0);
  const [exportingTrackIds, setExportingTrackIds] = useState(new Set());
  const exportingTrackIdsRef = React.useRef(new Set());
  const recentlyExportedIdsRef = React.useRef(new Map());
  const hasHydratedLogsRef = React.useRef(false);

  const updateExportingTrackIds = (mutator) => {
    const next = new Set(exportingTrackIdsRef.current);
    mutator(next);
    exportingTrackIdsRef.current = next;
    setExportingTrackIds(next);
  };

  const mergeStagingTracks = (incomingTracks) => {
    if (!Array.isArray(incomingTracks)) return;
    const now = Date.now();
    for (const [id, ts] of recentlyExportedIdsRef.current.entries()) {
      if (now - ts >= 10000) {
        recentlyExportedIdsRef.current.delete(id);
      }
    }
    setStagingTracks(prev => {
      const prevMap = new Map(prev.map(t => [t.id, t]));
      return incomingTracks
        .filter(t => !recentlyExportedIdsRef.current.has(t.id))
        .map(t => {
          const old = prevMap.get(t.id);
          if (old && exportingTrackIdsRef.current.has(t.id)) {
            return old;
          }
          if (!t.file_size_bytes && old?.file_size_bytes) {
            return { ...t, file_size_bytes: old.file_size_bytes };
          }
          return t;
        });
    });
  };

  const [isReidentifySummaryOpen, setIsReidentifySummaryOpen] = useState(false);
  const [reidentifySummary, setReidentifySummary] = useState(null);
  const [isReidentifying, setIsReidentifying] = useState(false);
  const [reidentifyProgress, setReidentifyProgress] = useState(() => {
    try {
      const saved = sessionStorage.getItem('agrm_reidentify_progress');
      if (saved) {
        const parsed = JSON.parse(saved);
        if (parsed && parsed.is_active && Date.now() - (parsed.started_at || 0) < 25 * 60 * 1000) {
          return parsed;
        }
      }
    } catch {}
    return null;
  });

  useEffect(() => {
    try {
      if (reidentifyProgress && reidentifyProgress.is_active) {
        sessionStorage.setItem('agrm_reidentify_progress', JSON.stringify({
          ...reidentifyProgress,
          started_at: reidentifyProgress.started_at || Date.now()
        }));
      } else {
        sessionStorage.removeItem('agrm_reidentify_progress');
      }
    } catch {}
  }, [reidentifyProgress]);

  const [driveColumns, setDriveColumns] = useState(() => {
    try {
      return localStorage.getItem('agrm_drive_cols') || '3';
    } catch {
      return '3';
    }
  });

  const handleSetDriveColumns = (cols) => {
    setDriveColumns(cols);
    try {
      localStorage.setItem('agrm_drive_cols', cols);
    } catch {}
  };

  const sortDrives = (list, orderOverride = null) => {
    if (!Array.isArray(list)) return [];
    const orderList = Array.isArray(orderOverride)
      ? orderOverride
      : (Array.isArray(settingsRef.current?.drive_order) ? settingsRef.current.drive_order : []);
    const orderIndex = new Map(orderList.map((key, idx) => [key, idx]));
    const getOrderIdx = (d) => {
      if (d?.serial_number && orderIndex.has(d.serial_number)) return orderIndex.get(d.serial_number);
      if (d?.device_path && orderIndex.has(d.device_path)) return orderIndex.get(d.device_path);
      return null;
    };
    return [...list].sort((a, b) => {
      const idxA = getOrderIdx(a);
      const idxB = getOrderIdx(b);
      if (idxA !== null && idxB !== null) return idxA - idxB;
      if (idxA !== null) return -1;
      if (idxB !== null) return 1;
      const slotA = a.tower_slot !== undefined && a.tower_slot !== null ? a.tower_slot : 999;
      const slotB = b.tower_slot !== undefined && b.tower_slot !== null ? b.tower_slot : 999;
      if (slotA !== slotB) return slotA - slotB;
      return (a.device_path || '').localeCompare(b.device_path || '');
    });
  };

  const dndSensors = useSensors(
    useSensor(PointerSensor, { activationConstraint: { distance: 5 } }),
    useSensor(TouchSensor, { activationConstraint: { delay: 150, tolerance: 5 } }),
    useSensor(KeyboardSensor, { coordinateGetter: sortableKeyboardCoordinates }),
  );

  const handleDriveDragStart = (event) => {
    const id = event?.active?.id || null;
    activeDragDriveIdRef.current = id;
    setActiveDragDriveId(id);
  };

  const handleDriveDragCancel = () => {
    activeDragDriveIdRef.current = null;
    setActiveDragDriveId(null);
  };

  const handleDriveDragEnd = async (event) => {
    const { active, over } = event || {};
    activeDragDriveIdRef.current = null;
    setActiveDragDriveId(null);
    if (!over || active.id === over.id) return;

    const oldIndex = drives.findIndex(d => d.device_path === active.id);
    const newIndex = drives.findIndex(d => d.device_path === over.id);
    if (oldIndex < 0 || newIndex < 0) return;

    const nextDrives = arrayMove(drives, oldIndex, newIndex);
    const orderKeys = nextDrives.map(d => d.serial_number || d.device_path);
    setDrives(nextDrives);
    setIsSavingDriveOrder(true);
    try {
      const res = await updateDriveOrderApi(orderKeys);
      if (res.ok) {
        const data = await res.json();
        if (Array.isArray(data?.drive_order)) {
          setSettings(prev => ({ ...prev, drive_order: data.drive_order }));
        }
        if (Array.isArray(data?.drives)) {
          setDrives(data.drives);
        }
      } else {
        addLog('Failed to save custom drive order; reverting.', 'error');
        refreshData();
      }
    } catch (err) {
      addLog(`Error saving custom drive order: ${err}`, 'error');
      refreshData();
    } finally {
      setIsSavingDriveOrder(false);
    }
  };

  const handleResetDriveOrder = async () => {
    setIsSavingDriveOrder(true);
    try {
      const res = await updateDriveOrderApi([]);
      if (res.ok) {
        const data = await res.json();
        setSettings(prev => ({ ...prev, drive_order: [] }));
        if (Array.isArray(data?.drives)) {
          setDrives(data.drives);
        } else {
          refreshData();
        }
        addLog('Reset optical drive cards to default order.', 'info');
      } else {
        addLog('Failed to reset drive order.', 'error');
      }
    } catch (err) {
      addLog(`Error resetting drive order: ${err}`, 'error');
    } finally {
      setIsSavingDriveOrder(false);
    }
  };

  const addLog = (text, level = 'info', timeOverride = null) => {
    const time = timeOverride || new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false });
    setLogs(prev => [...prev.slice(-149), { time, text, level }]);
  };

  const fetchTelemetry = async () => {
    const { gpu, cpu } = await fetchTelemetrySnapshot();
    if (gpu) setGpuInfo(gpu);
    if (cpu) setCpuInfo(cpu);
  };

  const refreshData = async () => {
    fetchTelemetry();
    try {
      const { drivesRes, stagingRes, settingsRes, jobsRes, transcodeRes } = await fetchDashboardState();
      if (Array.isArray(drivesRes) && !activeDragDriveIdRef.current) {
        const nextOrder = Array.isArray(settingsRes?.drive_order) ? settingsRes.drive_order : null;
        setDrives(sortDrives(drivesRes, nextOrder));
      }
      if (Array.isArray(stagingRes)) {
        mergeStagingTracks(stagingRes);
      }
      if (Array.isArray(transcodeRes)) {
        setTranscodeQueue(transcodeRes);
      }
      if (Array.isArray(jobsRes)) {
        setJobs(jobsRes);
        setActiveJobs(prev => {
          const next = { ...prev };
          const activeIds = new Set();
          for (const j of jobsRes) {
            if (j.status === 'ripping' || j.status === 'transcoding' || j.status === 'processing' || j.status === 'awaiting_profile') {
              activeIds.add(j.id);
              const prevJob = next[j.id];
              const apiPct = typeof j.progress === 'number' ? j.progress : 0;
              const prevPct = typeof prevJob?.progress === 'number' ? prevJob.progress : 0;
              const sameStage = prevJob && (prevJob.stage === j.status || prevJob.status === j.status);

              const hasRecentWs = sameStage && prevJob?.last_progress_time && (Date.now() - prevJob.last_progress_time < 5000);
              const prevIgnoredCount = Array.isArray(prevJob?.tracks_ignored) ? prevJob.tracks_ignored.filter(Boolean).length : 0;
              const apiIgnoredCount = Array.isArray(j.tracks_ignored) ? j.tracks_ignored.filter(Boolean).length : prevIgnoredCount;
              const ignoredIncreased = apiIgnoredCount > prevIgnoredCount;
              const hasAuthoritativeApiTracks = Array.isArray(j.tracks_progress) && j.tracks_progress.length > 0;
              const progress = hasRecentWs
                ? prevPct
                : (sameStage && !ignoredIncreased && !hasAuthoritativeApiTracks ? Math.max(prevPct, apiPct) : apiPct);
              const trackEta = hasRecentWs ? (prevJob?.track_eta ?? j.track_eta ?? j.eta_seconds ?? 0) : (j.track_eta ?? j.eta_seconds ?? prevJob?.track_eta ?? 0);
              const discEta = hasRecentWs ? (prevJob?.disc_eta ?? prevJob?.total_eta ?? j.disc_eta ?? j.total_eta ?? j.eta_seconds ?? 0) : (j.disc_eta ?? j.total_eta ?? j.eta_seconds ?? prevJob?.disc_eta ?? 0);
              const eta = discEta || (hasRecentWs ? (prevJob?.eta ?? j.eta_seconds ?? 0) : (j.eta_seconds ?? prevJob?.eta ?? 0));

              next[j.id] = {
                ...(prevJob || {}),
                job_id: j.id,
                disc_label: j.disc_label || prevJob?.disc_label,
                disc_type: j.disc_type || prevJob?.disc_type,
                active_profile: j.active_profile || prevJob?.active_profile,
                profile_name: j.profile_name || prevJob?.profile_name,
                encoder_type: j.encoder_type || prevJob?.encoder_type,
                optical_device: j.optical_device,
                started_at: j.started_at || prevJob?.started_at,
                stage: j.status,
                status: j.status,
                progress,
                eta,
                eta_seconds: j.eta_seconds || discEta || 0,
                track_eta: trackEta,
                disc_eta: discEta,
                total_eta: discEta,
                tracks: Array.isArray(j.tracks) && j.tracks.length > 0 ? j.tracks : (prevJob?.tracks || []),
                total_tracks: prevJob?.total_tracks || (Array.isArray(j.tracks) && j.tracks.length > 0 ? j.tracks.length : undefined),
                tracks_progress: hasRecentWs ? (prevJob?.tracks_progress || j.tracks_progress) : (j.tracks_progress || prevJob?.tracks_progress),
                tracks_eta: hasRecentWs ? (prevJob?.tracks_eta || j.tracks_eta) : (j.tracks_eta || prevJob?.tracks_eta),
                tracks_duration: hasRecentWs ? (prevJob?.tracks_duration || j.tracks_duration) : (j.tracks_duration || prevJob?.tracks_duration),
                tracks_weight: hasRecentWs ? (prevJob?.tracks_weight || j.tracks_weight) : (j.tracks_weight || prevJob?.tracks_weight),
                tracks_resolution: hasRecentWs ? (prevJob?.tracks_resolution || j.tracks_resolution) : (j.tracks_resolution || prevJob?.tracks_resolution),
                tracks_size_bytes: hasRecentWs ? (prevJob?.tracks_size_bytes || j.tracks_size_bytes) : (j.tracks_size_bytes || prevJob?.tracks_size_bytes),
                tracks_id: hasRecentWs ? (prevJob?.tracks_id || j.tracks_id) : (j.tracks_id || prevJob?.tracks_id),
                tracks_filename: hasRecentWs ? (prevJob?.tracks_filename || j.tracks_filename) : (j.tracks_filename || prevJob?.tracks_filename),
                tracks_ignored: hasRecentWs ? (prevJob?.tracks_ignored || j.tracks_ignored) : (j.tracks_ignored || prevJob?.tracks_ignored),
                per_track_pct: prevJob?.per_track_pct || {},
                per_track_eta: prevJob?.per_track_eta || {},
                fps: hasRecentWs ? (prevJob?.fps || j.fps) : (j.fps || prevJob?.fps),
                read_speed_multiplier: hasRecentWs ? (prevJob?.read_speed_multiplier ?? j.read_speed_multiplier) : (j.read_speed_multiplier ?? prevJob?.read_speed_multiplier),
                read_speed_mb: hasRecentWs ? (prevJob?.read_speed_mb ?? j.read_speed_mb) : (j.read_speed_mb ?? prevJob?.read_speed_mb),
                preview_thumbnails: j.preview_thumbnails || prevJob?.preview_thumbnails,
                triage_reasoning: j.triage_reasoning || prevJob?.triage_reasoning,
                suggested_profile: j.suggested_profile || prevJob?.suggested_profile,
                operation: prevJob?.operation || (j.status === 'awaiting_profile' ? `Awaiting profile for ${j.disc_label || 'disc'}` : (j.status === 'ripping' ? `Ripping ${j.disc_label || 'disc'}` : 'Transcoding'))
              };
            } else if (j.status === 'completed' || j.status === 'failed') {
              delete next[j.id];
            }
          }
          if (Array.isArray(transcodeRes)) {
            for (const t of transcodeRes) {
              if (t.job_id && (t.status === 'transcoding' || t.status === 'ripped')) {
                if (next[t.job_id]) {
                  activeIds.add(t.job_id);
                } else if (t.status === 'transcoding') {
                  activeIds.add(t.job_id);
                  next[t.job_id] = {
                    job_id: t.job_id,
                    disc_label: t.disc_label,
                    disc_type: t.disc_type,
                    optical_device: t.optical_device,
                    created_at: t.created_at,
                    stage: 'transcoding',
                    status: 'transcoding',
                    progress: typeof t.job_progress === 'number' ? t.job_progress : 0,
                    eta: t.job_eta || 0,
                    eta_seconds: t.job_eta || 0,
                    total_eta: t.job_eta || 0,
                    track_eta: t.track_eta || t.job_eta || 0,
                    operation: 'Transcoding'
                  };
                }
              }
            }
          }
          for (const id of Object.keys(next)) {
            if (!activeIds.has(id)) {
              const hasLiveWs = next[id]?.last_progress_time && (Date.now() - next[id].last_progress_time < 10000);
              if (!hasLiveWs) {
                delete next[id];
              }
            }
          }
          return next;
        });
      }
      if (settingsRes && typeof settingsRes === 'object' && !Array.isArray(settingsRes)) {
        setSettings(prev => {
          if (JSON.stringify(prev) === JSON.stringify(settingsRes)) {
            return prev;
          }
          return settingsRes;
        });
      }
    } catch (err) {
      console.error('Failed to load initial data:', err);
    }
  };

  const handleRefreshDrives = async () => {
    setIsRefreshingDrives(true);
    addLog('Scanning hardware for connected and powered optical drives...', 'info');
    try {
      const res = await refreshDrivesApi();
      if (res.ok) {
        const data = await res.json();
        setDrives(data);
        addLog(`Drive scan complete: detected ${data.length} optical drive(s).`, 'ai');
      } else {
        addLog('Drive scan failed.', 'error');
      }
    } catch (err) {
      addLog(`Failed to refresh drives: ${err}`, 'error');
    } finally {
      setIsRefreshingDrives(false);
    }
  };

  const handleWsMessage = (msg) => {
    if (msg.type === 'system_logs_history' && Array.isArray(msg.data)) {
      if (!hasHydratedLogsRef.current) {
        hasHydratedLogsRef.current = true;
        const connTime = new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false });
        const historyEntries = msg.data
          .filter(item => item && typeof item.text === 'string')
          .slice(-150)
          .map(item => ({
            time: item.time || connTime,
            text: item.text,
            level: item.level || 'info',
          }));
        setLogs([
          ...historyEntries,
          { time: connTime, text: 'Connected to AGRM real-time telemetry.', level: 'ai' },
        ]);
      }
    } else if (msg.type === 'system_log') {
      addLog(msg.data.text, msg.data.level, msg.data.time);
      const text = msg.data?.text || '';
      const matchTotal = text.match(/across\s+(\d+)\s+disc/i);
      if (matchTotal) {
        const total = parseInt(matchTotal[1], 10);
        setIsReidentifying(true);
        setReidentifyProgress(prev => ({
          is_active: true,
          mode: 'ai',
          current: prev?.current || 0,
          total,
          percentage: Math.max(prev?.percentage || 5, 5),
          is_complete: false
        }));
      } else if (text.includes('Gemini batch matched') || text.includes('Using verified Box Set Profile')) {
        setIsReidentifying(true);
        setReidentifyProgress(prev => {
          const total = prev?.total || 18;
          const nextCurrent = Math.min((prev?.current || 0) + 1, total);
          const pct = Math.round((nextCurrent / total) * 100);
          return {
            is_active: true,
            mode: prev?.mode || 'ai',
            current: nextCurrent,
            total,
            percentage: Math.max(pct, prev?.percentage || 0),
            is_complete: false
          };
        });
      }
    } else if (msg.type === 'staging_update') {
      if (Array.isArray(msg.data)) mergeStagingTracks(msg.data);
      refreshData();
    } else if (msg.type === 'transcode_queue_update') {
      if (Array.isArray(msg.data)) setTranscodeQueue(msg.data);
    } else if (msg.type === 'settings_updated') {
      if (msg.data) setSettings(msg.data);
    } else if (msg.type === 'drives_update' && Array.isArray(msg.data)) {
      if (!activeDragDriveIdRef.current) {
        setDrives(msg.data);
      }
    } else if (msg.type === 'drive_status') {
      if (!activeDragDriveIdRef.current) {
        setDrives(prev => {
          const idx = prev.findIndex(d => d.device_path === msg.data.device_path);
          if (idx >= 0) {
            const updated = [...prev];
            updated[idx] = { ...updated[idx], ...msg.data };
            return sortDrives(updated);
          }
          return sortDrives([...prev, msg.data]);
        });
      }
    } else if (msg.type === 'job_progress') {
      if (msg.data && msg.data.job_id) {
        setActiveJobs(prev => {
          const prevJob = prev[msg.data.job_id];
          const sameStage = prevJob && (prevJob.stage === msg.data.stage);
          const prevProgress = typeof prevJob?.progress === 'number' ? prevJob.progress : 0;
          const newProgress = typeof msg.data.progress === 'number' ? msg.data.progress : prevProgress;
          const prevIgnoredCount = Array.isArray(prevJob?.tracks_ignored) ? prevJob.tracks_ignored.filter(Boolean).length : 0;
          const nextIgnoredCount = Array.isArray(msg.data.tracks_ignored) ? msg.data.tracks_ignored.filter(Boolean).length : prevIgnoredCount;
          const hasAuthoritativeTrackProgress = Array.isArray(msg.data.tracks_progress) && msg.data.tracks_progress.length > 0;
          const forceProgress = Boolean(msg.data.force_progress_update) || nextIgnoredCount > prevIgnoredCount || hasAuthoritativeTrackProgress;
          const progress = (sameStage && !forceProgress) ? Math.max(prevProgress, newProgress) : newProgress;

          const perTrackPct = sameStage ? { ...(prevJob?.per_track_pct || {}) } : {};
          const perTrackEta = sameStage ? { ...(prevJob?.per_track_eta || {}) } : {};
          if (Array.isArray(msg.data.tracks_progress)) {
            msg.data.tracks_progress.forEach((pct, i) => {
              perTrackPct[i + 1] = pct;
            });
          } else if (msg.data.stage === 'transcoding') {
            const prevActive = Array.isArray(prevJob?.active_track_indices) ? prevJob.active_track_indices : [];
            const currActive = Array.isArray(msg.data.active_track_indices)
              ? msg.data.active_track_indices
              : (msg.data.track_index ? [msg.data.track_index] : []);
            const currSet = new Set(currActive);
            for (const tNum of prevActive) {
              if (!currSet.has(tNum)) {
                perTrackPct[tNum] = 100;
              }
            }
            if (currActive.length === 1 && typeof msg.data.track_progress === 'number') {
              perTrackPct[currActive[0]] = Math.max(perTrackPct[currActive[0]] || 0, msg.data.track_progress);
            } else if (currActive.length > 1 && typeof msg.data.track_progress === 'number') {
              const hadPrevActive = prevActive.length > 0;
              const prevSet = new Set(prevActive);
              for (const tNum of currActive) {
                if (perTrackPct[tNum] === undefined) {
                  perTrackPct[tNum] = (hadPrevActive && !prevSet.has(tNum)) ? 0 : msg.data.track_progress;
                }
              }
              const currentSum = currActive.reduce((s, tNum) => s + (perTrackPct[tNum] || 0), 0);
              const targetSum = msg.data.track_progress * currActive.length;
              const delta = (targetSum - currentSum) / currActive.length;
              if (delta > 0) {
                for (const tNum of currActive) {
                  perTrackPct[tNum] = Math.min(99.5, Math.max(0, (perTrackPct[tNum] || 0) + delta));
                }
              }
            }
          }

          if (Array.isArray(msg.data.tracks_eta)) {
            msg.data.tracks_eta.forEach((etaVal, i) => {
              perTrackEta[i + 1] = etaVal;
            });
          }

          return {
            ...prev,
            [msg.data.job_id]: {
              ...(prevJob || {}),
              ...msg.data,
              optical_device: msg.data.optical_device || prevJob?.optical_device,
              tracks: prevJob?.tracks || [],
              tracks_duration: msg.data.tracks_duration || (sameStage ? prevJob?.tracks_duration : undefined),
              tracks_weight: msg.data.tracks_weight || (sameStage ? prevJob?.tracks_weight : undefined),
              tracks_resolution: msg.data.tracks_resolution || (sameStage ? prevJob?.tracks_resolution : undefined),
              tracks_size_bytes: msg.data.tracks_size_bytes || (sameStage ? prevJob?.tracks_size_bytes : undefined),
              tracks_id: msg.data.tracks_id || (sameStage ? prevJob?.tracks_id : undefined),
              tracks_filename: msg.data.tracks_filename || (sameStage ? prevJob?.tracks_filename : undefined),
              tracks_ignored: msg.data.tracks_ignored || (sameStage ? prevJob?.tracks_ignored : undefined),
              per_track_pct: perTrackPct,
              per_track_eta: perTrackEta,
              progress,
              last_progress_time: Date.now()
            }
          };
        });
      }
    } else if (msg.type === 'job_finished') {
      if (msg.data && msg.data.job_id) {
        setActiveJobs(prev => {
          const next = { ...prev };
          delete next[msg.data.job_id];
          return next;
        });
      }
      refreshData();
    } else if (msg.type === 'rip_completed' && msg.data?.device_path) {
      const dev = msg.data.device_path;
      setCompletedDrives(prev => ({ ...prev, [dev]: true }));
      setTimeout(() => {
        setCompletedDrives(prev => {
          const next = { ...prev };
          delete next[dev];
          return next;
        });
      }, 3000);
    } else if (msg.type === 'rip_aborted' && msg.data?.device_path) {
      const dev = msg.data.device_path;
      setAbortedDrives(prev => ({ ...prev, [dev]: true }));
      setTimeout(() => {
        setAbortedDrives(prev => {
          const next = { ...prev };
          delete next[dev];
          return next;
        });
      }, 3000);
    } else if (msg.type === 'cleaning_progress') {
      if (msg.data && msg.data.device_path) {
        setCleaningStatus(prev => ({
          ...prev,
          [msg.data.device_path]: msg.data
        }));
      }
    } else if (msg.type === 'bulk_export_progress') {
      if (msg.data) {
        const progressKey = msg.data.job_id || msg.data.disc_label || '__all__';
        setBulkExportProgressByKey(prev => ({ ...prev, [progressKey]: msg.data }));
        if (msg.data.exported_track_id) {
          const doneId = msg.data.exported_track_id;
          recentlyExportedIdsRef.current.set(doneId, Date.now());
          setStagingTracks(prev => prev.filter(t => t.id !== doneId));
          updateExportingTrackIds(s => s.delete(doneId));
        }
        if (msg.data.is_complete) {
          setTimeout(() => {
            setBulkExportProgressByKey(prev => {
              const cur = prev[progressKey];
              if (!cur || !cur.is_complete) return prev;
              const next = { ...prev };
              delete next[progressKey];
              return next;
            });
          }, 2500);
        }
      }
    } else if (msg.type === 'reidentify_progress') {
      if (msg.data) {
        setReidentifyProgress(prev => ({ ...(prev || {}), ...msg.data }));
        if (msg.data.is_active) {
          setIsReidentifying(true);
        }
        if (msg.data.is_complete) {
          setTimeout(() => {
            setReidentifyProgress(null);
            setIsReidentifying(false);
          }, 3000);
        }
      }
    } else if (msg.type === 'reidentify_summary') {
      if (msg.data) {
        setReidentifySummary(msg.data);
        setIsReidentifySummaryOpen(true);
        setIsReidentifying(false);
        setReidentifyProgress(prev => ({
          ...(prev || {}),
          is_active: false,
          mode: msg.data.mode || 'ai',
          current: 1,
          total: 1,
          percentage: 100,
          is_complete: true
        }));
        setTimeout(() => {
          setReidentifyProgress(null);
        }, 3000);
      }
    }
  };

  useTelemetrySocket({
    onRefresh: refreshData,
    onOpen: () => addLog('Connected to AGRM real-time telemetry.', 'ai'),
    onMessage: handleWsMessage,
  });

  useEffect(() => {
    window.testDriveFlash = (driveTarget = 0) => {
      let dev = null;
      if (typeof driveTarget === 'number') {
        dev = drives[driveTarget]?.device_path;
      } else if (typeof driveTarget === 'string') {
        dev = driveTarget;
      }
      if (!dev && drives.length > 0) dev = drives[0].device_path;
      if (dev) {
        setCompletedDrives(prev => ({ ...prev, [dev]: true }));
        setTimeout(() => {
          setCompletedDrives(prev => {
            const next = { ...prev };
            delete next[dev];
            return next;
          });
        }, 3000);
      }
    };
    return () => {
      delete window.testDriveFlash;
    };
  }, [drives]);

  const handleEject = async (devicePath) => {
    addLog(`Ejecting drive tray for ${devicePath}...`);
    setDrives(prev => prev.map(d => d.device_path === devicePath ? {
      ...d,
      state: 'tray_open',
      disc_label: null,
      disc_type: null,
      already_ripped: false,
      already_ripped_info: null,
      last_error: null
    } : d));
    setJobs(prev => prev.filter(j => !(j.optical_device === devicePath && j.status === 'failed')));
    try {
      await ejectDriveApi(devicePath);
    } catch (err) {
      addLog(`Eject failed for ${devicePath}: ${err}`, 'error');
    }
  };

  const handleCloseTray = async (devicePath) => {
    addLog(`Retracting optical drive tray for ${devicePath}...`);
    setDrives(prev => prev.map(d => d.device_path === devicePath ? { ...d, last_error: null } : d));
    setJobs(prev => prev.filter(j => !(j.optical_device === devicePath && j.status === 'failed')));
    try {
      await closeTrayApi(devicePath);
    } catch (err) {
      addLog(`Retract failed for ${devicePath}: ${err}`, 'error');
    }
  };

  const handleCleanDrive = async (devicePath) => {
    addLog(`Starting lens cleaning routine on ${devicePath}...`, 'info');
    try {
      const res = await cleanDriveApi(devicePath);
      if (!res.ok) {
        const err = await res.json();
        addLog(`Lens cleaning failed on ${devicePath}: ${err.detail || 'Error'}`, 'error');
        throw new Error(err.detail || 'Failed to start cleaning');
      }
    } catch (err) {
      addLog(`Lens cleaning error on ${devicePath}: ${err.message}`, 'error');
      throw err;
    }
  };

  const handleStartRip = async (devicePath, force = false, selectedTitles = null, titleBackend = null) => {
    const drive = drives.find(d => d.device_path === devicePath);
    const label = drive?.disc_label || 'Disc';
    const hasSubset = Array.isArray(selectedTitles) && selectedTitles.length > 0;
    const actionDesc = hasSubset
      ? `selective rip (${selectedTitles.length} title(s): ${selectedTitles.join(', ')})`
      : (force ? 'force re-rip' : 'rip');
    addLog(`Triggering ${actionDesc} for ${label} on ${devicePath}...`, 'ai');
    try {
      const res = await startRipApi(devicePath, force, selectedTitles, titleBackend);
      if (!res.ok) {
        const err = await res.json();
        addLog(`Rip start failed: ${err.detail}`, 'error');
      }
    } catch (err) {
      addLog(`Rip start error: ${err}`, 'error');
    }
  };

  const handleRetry = async (devicePath) => {
    const driveObj = drives.find(d => d.device_path === devicePath);
    addLog(`Retrying rip for ${devicePath}...`, 'ai');
    try {
      addLog(`Retracting optical drive tray for ${devicePath}...`);
      await closeTrayApi(devicePath);

      setDrives(prev => prev.map(d => d.device_path === devicePath ? { ...d, last_error: null, state: 'busy' } : d));
      setJobs(prev => prev.filter(j => !(j.optical_device === devicePath && j.status === 'failed')));

      try {
        const res = await retryDriveApi(devicePath);
        if (res.ok) {
          refreshData();
          return;
        }
      } catch {
        // Fallback to direct rip start
      }

      addLog(`Waiting for disc spin-up on ${devicePath}...`);
      await new Promise(r => setTimeout(r, 6000));
      await handleStartRip(
        devicePath,
        true,
        driveObj?.retry_selected_titles || null,
        driveObj?.retry_title_backend || null,
      );
      refreshData();
    } catch (err) {
      addLog(`Retry error for ${devicePath}: ${err}`, 'error');
    }
  };

  const handleIgnore = async (devicePath) => {
    try {
      await ignoreDriveApi(devicePath);
      refreshData();
    } catch (err) {
      addLog(`Ignore failed for ${devicePath}: ${err}`, 'error');
    }
  };

  const handleAllowSeriesRerip = async (seriesName) => {
    addLog(`Whitelisting entire series "${seriesName}" for re-ripping...`, 'ai');
    try {
      const res = await allowSeriesReripApi(seriesName);
      if (res.ok) {
        const data = await res.json();
        setSettings(prev => ({ ...prev, allowed_rerip_series: data.allowed_rerip_series }));
        addLog(`Series "${seriesName}" whitelisted. Duplicate locks cleared for all discs in this series.`, 'ai');
        refreshData();
      } else {
        const err = await res.json();
        addLog(`Failed to whitelist series: ${err.detail || 'Error'}`, 'error');
      }
    } catch (err) {
      addLog(`Error whitelisting series: ${err.message || err}`, 'error');
    }
  };

  const handleResumeRaw = async (folderName, discLabel) => {
    addLog(`Resuming Gemini intelligence pipeline for ${discLabel} (${folderName})...`, 'ai');
    try {
      const res = await resumeRawJobApi(folderName, discLabel);
      if (res.ok) {
        addLog(`Successfully resumed Gemini analysis for ${discLabel}.`, 'ai');
        refreshData();
      } else {
        const err = await res.json();
        addLog(`Failed to resume: ${err.detail}`, 'error');
      }
    } catch (err) {
      addLog(`Resume error: ${err}`, 'error');
    }
  };

  const handleClearJobs = async () => {
    try {
      const res = await clearJobsApi();
      if (res.ok) {
        addLog('Cleared recent ingestion jobs history.', 'info');
        setJobs([]);
        refreshData();
      }
    } catch (err) {
      addLog(`Failed to clear jobs: ${err}`, 'error');
    }
  };

  const handleApprove = async (trackId, formOverrides) => {
    updateExportingTrackIds(s => s.add(trackId));
    addLog(`Approving track ${trackId} for Plex export...`, 'ai');
    try {
      const res = await approveTrackApi(trackId, formOverrides);
      const data = await res.json();
      if (res.status === 409 && data?.status === 'plex_ordering_mismatch') {
        addLog(`Plex episode ordering mismatch: ${data.detail}`, 'warning');
        return { plexOrderingMismatch: data };
      }
      if (res.status === 409 && data?.status === 'overwrite_confirmation_required') {
        addLog(`Overwrite confirmation needed: ${data.detail}`, 'warning');
        return { conflict: data };
      }
      if (res.ok) {
        recentlyExportedIdsRef.current.set(trackId, Date.now());
        setStagingTracks(prev => prev.filter(t => t.id !== trackId));
        addLog(`Successfully exported to: ${data.destination}`, 'ai');
        refreshData();
        return { ok: true, data };
      } else {
        addLog(`Export failed: ${data.detail}`, 'error');
        return { ok: false, data };
      }
    } catch (err) {
      addLog(`Approval error: ${err}`, 'error');
      return { ok: false, error: err };
    } finally {
      updateExportingTrackIds(s => s.delete(trackId));
    }
  };

  const handleDiscard = async (trackId) => {
    addLog(`Discarding track ${trackId} from staging...`, 'warning');
    try {
      const res = await discardTrackApi(trackId);
      const data = await res.json();
      if (res.ok) {
        addLog(`Track ${trackId} discarded from staging.`, 'warning');
        refreshData();
      } else {
        addLog(`Discard failed: ${data.detail}`, 'error');
      }
    } catch (err) {
      addLog(`Discard error: ${err}`, 'error');
    }
  };

  const handleReidentify = async (options = {}) => {
    setIsReidentifying(true);
    const trackId = typeof options === 'string' ? options : options?.trackId || null;
    const discLabel = options?.discLabel || null;
    const jobId = options?.jobId || null;
    const useAi = Boolean(options?.useAi);
    const onlyUnmatched = options?.onlyUnmatched;
    const seasonOverride = options?.seasonOverride ?? null;
    const scope = trackId ? 'track' : (jobId || discLabel) ? 'disc' : 'all';

    if (useAi) {
      const totalDiscsEstimate = Object.keys(
        stagingTracks.reduce((acc, t) => {
          const k = t.disc_label || t.job_id || 'disc';
          acc[k] = true;
          return acc;
        }, {})
      ).length || 1;

      setReidentifyProgress({
        is_active: true,
        mode: 'ai',
        scope,
        track_id: trackId,
        disc_label: discLabel,
        job_id: jobId,
        current: 0,
        total: (discLabel || jobId || trackId) ? 1 : totalDiscsEstimate,
        percentage: 5,
        is_complete: false,
        started_at: Date.now()
      });

      if (trackId) {
        addLog(`Triggering on-demand Gemini AI match for track ${trackId} (1 API call)...`, 'ai');
      } else if (jobId || discLabel) {
        addLog(`Triggering on-demand Gemini AI batch matching for disc '${discLabel || jobId}' (1 API call)...`, 'ai');
      } else {
        addLog('Triggering on-demand Gemini AI batch matching across all staged discs (1 API call total)...', 'ai');
      }
    } else {
      setReidentifyProgress({
        is_active: true,
        mode: 'deterministic',
        scope,
        track_id: trackId,
        disc_label: discLabel,
        job_id: jobId,
        current: 0,
        total: 1,
        percentage: 10,
        is_complete: false,
        started_at: Date.now()
      });

      if (trackId) {
        addLog(`Triggering deterministic catalog check for track ${trackId} (0 API calls)...`, 'info');
      } else if (jobId || discLabel) {
        addLog(`Triggering deterministic catalog check for disc '${discLabel || jobId}' (0 API calls)...`, 'info');
      } else {
        addLog('Triggering deterministic catalog check for all staged tracks (0 API calls)...', 'info');
      }
    }

    try {
      const payload = {
        track_id: trackId,
        disc_label: discLabel,
        job_id: jobId,
        use_ai: useAi
      };
      if (onlyUnmatched !== undefined && onlyUnmatched !== null) {
        payload.only_unmatched = onlyUnmatched;
      }
      if (seasonOverride !== undefined && seasonOverride !== null) {
        payload.season_override = seasonOverride;
      }
      const res = await reidentifyStagingApi(payload);
      if (res.ok) {
        const data = await res.json();
        if (data && (data.total_checked !== undefined || data.changes !== undefined)) {
          setReidentifySummary(data);
          setIsReidentifySummaryOpen(true);
        }
        refreshData();
      } else {
        const err = await res.json().catch(() => ({ detail: res.statusText }));
        addLog(`Re-identification failed: ${err.detail}`, 'error');
      }
    } catch (err) {
      addLog(`Re-identification error: ${err}`, 'error');
    } finally {
      setIsReidentifying(false);
      setTimeout(() => {
        setReidentifyProgress(prev => (prev?.is_active ? { ...prev, is_complete: true, percentage: 100 } : prev));
        setTimeout(() => setReidentifyProgress(null), 3000);
      }, 1000);
    }
  };

  const handleRevertAiMatch = async ({ trackId = null, jobId = null, discLabel = null } = {}) => {
    try {
      const res = await revertAiMatchApi({ track_id: trackId, job_id: jobId, disc_label: discLabel });
      if (res.ok) {
        const data = await res.json();
        const revertedCount = data?.reverted_count ?? 0;
        addLog(`Reverted ${revertedCount} track(s) back to saved AI match.`, 'ai');
        refreshData();
      } else {
        const err = await res.json().catch(() => ({ detail: res.statusText }));
        addLog(`Revert to AI match failed: ${err.detail}`, 'error');
      }
    } catch (err) {
      addLog(`Revert to AI match error: ${err}`, 'error');
    }
  };

  const handleBulkAssign = async (assignData) => {
    if (assignData.media_type === 'movie') {
      addLog(`Configuring ${assignData.disc_label} as Movie ('${assignData.show_title || 'Movie'}')...`, 'ai');
    } else {
      addLog(`Auto-assigning episodes for ${assignData.disc_label} starting at Ep ${assignData.start_episode}...`, 'ai');
    }
    try {
      const res = await bulkAssignStagingApi(assignData);
      const data = await res.json();
      if (res.ok) {
        addLog(`Successfully assigned ${data.updated_count} track(s).`, 'ai');
        refreshData();
      } else {
        addLog(`Bulk assignment failed: ${data.detail}`, 'error');
      }
    } catch (err) {
      addLog(`Bulk assignment error: ${err}`, 'error');
    }
  };

  const handleTrackUpdate = async (trackId, updateData) => {
    try {
      const res = await updateTrackApi(trackId, updateData);
      if (res.ok) {
        refreshData();
      }
    } catch (err) {
      console.error('Failed to update staged track:', err);
    }
  };

  const handleApproveAll = async (filter = null) => {
    const targetIds = filter?.track_ids?.length > 0
      ? filter.track_ids
      : filter?.job_id
      ? stagingTracks.filter(t => t.job_id === filter.job_id).map(t => t.id)
      : filter?.disc_label
      ? stagingTracks.filter(t => t.disc_label === filter.disc_label).map(t => t.id)
      : stagingTracks.map(t => t.id);

    updateExportingTrackIds(s => {
      targetIds.forEach(id => s.add(id));
    });
    activeBulkExportsRef.current += 1;
    setIsBulkExporting(true);
    const label = filter?.job_id ? `disc ${filter.disc_label || ''} (${filter.job_id.slice(0, 8)})` : filter?.disc_label ? `disc ${filter.disc_label}` : 'all staged tracks';
    addLog(`Exporting ${label} to Plex...`, 'ai');
    try {
      const res = await approveAllStagingApi(filter);
      const data = await res.json();
      if (res.status === 409 && data?.status === 'plex_ordering_mismatch') {
        addLog(`Plex episode ordering mismatch: ${data.detail}`, 'warning');
        return { plexOrderingMismatch: data };
      }
      if (res.status === 409 && data?.status === 'overwrite_confirmation_required') {
        addLog(`Overwrite confirmation needed: ${data.detail}`, 'warning');
        return { conflict: data };
      }
      if (res.ok) {
        const skippedNote = data.skipped_existing_count > 0
          ? ` (skipped ${data.skipped_existing_count} existing)`
          : '';
        if (Array.isArray(data.errors) && data.errors.length > 0) {
          addLog(`Bulk export: ${data.exported_count} track(s) exported${skippedNote}, ${data.errors.length} skipped (${data.errors.join('; ')})`, 'warning');
        } else {
          addLog(`Bulk export complete: ${data.exported_count} track(s) exported to Plex${skippedNote}.`, 'ai');
        }
        refreshData();
        return { ok: true, data };
      } else {
        addLog(`Bulk export failed: ${data.detail}`, 'error');
        return { ok: false, data };
      }
    } catch (err) {
      addLog(`Bulk export error: ${err}`, 'error');
      return { ok: false, error: err };
    } finally {
      activeBulkExportsRef.current = Math.max(0, activeBulkExportsRef.current - 1);
      setIsBulkExporting(activeBulkExportsRef.current > 0);
      updateExportingTrackIds(s => {
        targetIds.forEach(id => s.delete(id));
      });
    }
  };

  const handleIgnoreTranscodeTrack = async (trackId, jobId = null, reason = null) => {
    const res = await ignoreTranscodeTrackApi(trackId, jobId, reason);
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      const msg = data.detail || res.statusText || 'Failed to ignore track';
      addLog(`Failed to ignore track ${trackId}: ${msg}`, 'error');
      throw new Error(msg);
    }
    await refreshData();
    return data;
  };

  const handleConfirmTranscodeProfile = async (jobId, profileId) => {
    const res = await confirmTranscodeProfileApi(jobId, profileId);
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      const msg = data.detail || res.statusText || 'Failed to confirm profile';
      addLog(`Failed to confirm profile for ${jobId}: ${msg}`, 'error');
      throw new Error(msg);
    }
    addLog(`Confirmed profile '${data.profile_name || profileId}' — starting transcode.`, 'ai');
    await refreshData();
    return data;
  };

  const handleSaveSettings = async (newSettings) => {
    try {
      const res = await saveSettingsApi(newSettings);
      if (!res.ok) {
        const errData = await res.json().catch(() => ({ detail: res.statusText }));
        throw new Error(errData.detail || `Server returned ${res.status}`);
      }
      const data = await res.json();
      setSettings(data);
      addLog('Settings updated successfully.', 'ai');
    } catch (err) {
      addLog(`Failed to save settings: ${err.message || err}`, 'error');
    }
  };

  const isDriveInProgress = (d) => {
    if (d.state === 'empty' || d.state === 'tray_open') return false;
    return Boolean(
      d.state === 'busy' ||
      d.active_job_id ||
      Object.values(activeJobs).some(j => j.optical_device === d.device_path && (j.stage === 'ripping' || d.state === 'busy')) ||
      jobs.some(j => j.optical_device === d.device_path && (j.status === 'ripping' || (j.status === 'transcoding' && d.state === 'busy')))
    );
  };

  const discsReadyCount = drives.filter(d => d.state === 'disc_detected' && !d.already_ripped && !isDriveInProgress(d)).length;
  const activeProcessingCount = drives.filter(d => isDriveInProgress(d)).length;
  const isIngestionActive = Boolean(
    activeProcessingCount > 0 ||
    drives.some(d => d.state === 'busy' || d.active_job_id) ||
    Object.values(activeJobs).some(j => j && (j.stage === 'ripping' || j.status === 'ripping' || j.stage === 'reading' || j.stage === 'analyzing')) ||
    jobs.some(j => j && (j.status === 'ripping' || j.stage === 'ripping'))
  );

  const isTranscodingActive = Boolean(
    (Array.isArray(transcodeQueue) && transcodeQueue.some(t => t.status === 'processing')) ||
    Object.values(activeJobs).some(j => j && (
      j.stage === 'transcoding' ||
      j.stage === 'finalizing' ||
      j.status === 'transcoding' ||
      j.is_active_encode === true ||
      (j.track_progress !== undefined && j.track_progress < 100 && (j.fps || 0) > 0)
    )) ||
    jobs.some(j => j && (j.status === 'transcoding' || j.stage === 'transcoding'))
  );

  const isExportingActive = Boolean(
    isBulkExporting ||
    Object.values(bulkExportProgressByKey).some(p => p && !p.is_complete) ||
    exportingTrackIds.size > 0
  );

  const isReidentifyingActive = Boolean(
    isReidentifying ||
    (reidentifyProgress && reidentifyProgress.is_active && !reidentifyProgress.is_complete)
  );

  const isCleaningActive = Boolean(
    cleaningStatus && Object.values(cleaningStatus).some(c => c && c.is_cleaning)
  );

  const isScanningActive = Boolean(isRefreshingDrives);

  const hasAnyActiveJob = Object.values(activeJobs).some(
    j => j && j.status !== 'completed' && j.status !== 'failed'
  );

  const isAgrmWorking = Boolean(
    isIngestionActive ||
    isTranscodingActive ||
    isExportingActive ||
    isReidentifyingActive ||
    isCleaningActive ||
    isScanningActive ||
    hasAnyActiveJob
  );

  const workingStatusDescription = isIngestionActive
    ? 'Optical Ingestion Active (Ripping disc)'
    : isTranscodingActive
    ? 'Transcoding Engine Active'
    : isExportingActive
    ? 'Exporting tracks to Plex media library'
    : isReidentifyingActive
    ? 'Metadata & Catalog Matching Active'
    : isCleaningActive
    ? 'Optical Drive Maintenance in Progress'
    : isScanningActive
    ? 'Scanning Hardware Drives'
    : hasAnyActiveJob
    ? 'Processing Background Job'
    : 'Antigravity Ripping Machine — Idle';

  return (
    <div className="min-h-screen bg-surface-975 text-slate-100 flex flex-col font-sans selection:bg-[#5e6068] selection:text-white">
      {/* Header */}
      <header className="border-b border-slate-800/80 bg-surface-925/85 backdrop-blur sticky top-0 z-40">
        <div className="max-w-[1680px] mx-auto px-4 sm:px-6 h-16 flex items-center justify-between">
          <div className="flex items-center space-x-3">
            <LogoIcon isWorking={isAgrmWorking} isSpinning={isAgrmWorking} title={workingStatusDescription} />
            <div>
              <h1 className="text-base font-extrabold tracking-tight text-white">
                Antigravity Ripping Machine
              </h1>
              <p className="text-[11px] text-slate-400">Gemini-Powered Multi-Drive Optical Ingestion</p>
            </div>
          </div>

          <HeaderTelemetryWidget
            cpuInfo={cpuInfo}
            gpuInfo={gpuInfo}
            settings={settings}
            onOpenCluster={() => setIsClusterOpen(true)}
          />

          <div className="flex items-center space-x-2">
            <button
              type="button"
              onClick={() => setIsClusterOpen(true)}
              className="sm:hidden p-2 text-slate-400 hover:text-white rounded-lg hover:bg-slate-800 border border-transparent hover:border-slate-700 transition"
              title="Cluster Systems & Thermal Telemetry"
            >
              <Server className="w-5 h-5" />
            </button>

            <button
              onClick={() => setIsStorageOpen(true)}
              className="p-2 text-slate-400 hover:text-white rounded-lg hover:bg-slate-800 border border-transparent hover:border-slate-700 transition"
              title="Storage & Working Folders"
            >
              <Folder className="w-5 h-5" />
            </button>

            <button
              onClick={() => setIsCleaningOpen(true)}
              className="p-2 text-slate-400 hover:text-white rounded-lg hover:bg-slate-800 border border-transparent hover:border-slate-700 transition"
              title="Drive Maintenance & Lens Cleaning"
            >
              <LensCleaningDiscIcon className="w-5 h-5" />
            </button>

            <button
              onClick={() => setIsSettingsOpen(true)}
              className="p-2 text-slate-400 hover:text-white rounded-lg hover:bg-slate-800 border border-transparent hover:border-slate-700 transition"
              title="Settings"
            >
              <Settings className="w-5 h-5" />
            </button>
          </div>
        </div>
      </header>

      {/* Main Content */}
      <main className="max-w-[1680px] mx-auto px-4 sm:px-6 py-6 flex-1 w-full flex flex-col space-y-6">
        {/* Tier 1: Optical Ingestion Drives (Grouped Container) */}
        <section className="bg-surface-925/95 border border-slate-800/90 rounded-2xl p-5 shadow-xl space-y-4 flex-shrink-0">
          <div className="flex items-center justify-between pb-3 border-b border-slate-800/60 flex-wrap gap-3">
            <div className="flex items-center space-x-3">
              {(() => {
                const palette = {
                  white: { hex: '#ffffff', hexAlt: '#e4e4e7', fill: '#46464b', fillAlt: '#3e3e43', border: 'rgba(255, 255, 255, 0.50)', borderAlt: 'rgba(228, 228, 231, 0.45)', glow: 'rgba(255, 255, 255, 0.15)' },
                  sky: { hex: '#38bdf8', hexAlt: '#0ea5e9', fill: '#0c2f49', fillAlt: '#08273e', border: 'rgba(56, 189, 248, 0.45)', borderAlt: 'rgba(14, 165, 233, 0.40)', glow: 'rgba(14, 165, 233, 0.18)' },
                  amber: { hex: '#fbbf24', hexAlt: '#f59e0b', fill: '#452a0d', fillAlt: '#3b2109', border: 'rgba(251, 191, 36, 0.45)', borderAlt: 'rgba(245, 158, 11, 0.40)', glow: 'rgba(245, 158, 11, 0.18)' },
                  blue: { hex: '#60a5fa', hexAlt: '#3b82f6', fill: '#1a2f56', fillAlt: '#15294e', border: 'rgba(96, 165, 250, 0.45)', borderAlt: 'rgba(59, 130, 246, 0.40)', glow: 'rgba(59, 130, 246, 0.15)' },
                  purple: { hex: '#c084fc', hexAlt: '#e879f9', fill: '#2e1b4d', fillAlt: '#3e1545', border: 'rgba(192, 132, 252, 0.45)', borderAlt: 'rgba(232, 121, 249, 0.40)', glow: 'rgba(217, 70, 239, 0.18)' },
                  rose: { hex: '#fb7185', hexAlt: '#f43f5e', fill: '#431b35', fillAlt: '#3e1631', border: 'rgba(251, 113, 133, 0.45)', borderAlt: 'rgba(244, 63, 94, 0.40)', glow: 'rgba(244, 63, 94, 0.15)' },
                  brown: { hex: '#c59473', hexAlt: '#a76f4c', fill: '#3d2014', fillAlt: '#2c160e', border: 'rgba(197, 148, 115, 0.45)', borderAlt: 'rgba(167, 111, 76, 0.40)', glow: 'rgba(167, 111, 76, 0.15)' },
                  emerald: { hex: '#34d399', hexAlt: '#10b981', fill: '#103937', fillAlt: '#0e3230', border: 'rgba(52, 211, 153, 0.45)', borderAlt: 'rgba(16, 185, 129, 0.40)', glow: 'rgba(16, 185, 129, 0.15)' },
                };

                const activeColorKeys = [];
                for (const drive of drives) {
                  const driveJob = (drive.active_job_id && (
                    Object.values(activeJobs).find(j => (j.job_id === drive.active_job_id || j.id === drive.active_job_id)) ||
                    jobs.find(j => j.id === drive.active_job_id)
                  )) || Object.values(activeJobs).find(
                    j => (j.optical_device && j.optical_device === drive.device_path && j.stage === 'ripping' && drive.state === 'busy')
                  ) || jobs.find(
                    j => j.optical_device === drive.device_path && drive.state === 'busy' && (j.stage === 'ripping' || j.status === 'ripping')
                  );
                  const latestJob = jobs.find(j => j.optical_device === drive.device_path);
                  const isOpticalJob = driveJob && driveJob.stage !== 'transcoding' && (
                    driveJob.stage === 'ripping' || (drive.state === 'busy' && driveJob.status === 'ripping')
                  );
                  const isJobActive = Boolean(driveJob && isOpticalJob && driveJob.status !== 'completed' && driveJob.status !== 'failed');
                  const isBusy = (drive.state === 'busy' || isJobActive) && drive.state !== 'tray_open';
                  const hasDisc = (drive.state === 'disc_detected' || isBusy) && drive.state !== 'tray_open' && drive.state !== 'empty';
                  const showCompleted = !isBusy && Boolean(completedDrives[drive.device_path]);
                  const hasFailedJob = Boolean(
                    hasDisc && latestJob && latestJob.status === 'failed' &&
                    (!latestJob.disc_label || !drive.disc_label || latestJob.disc_label === drive.disc_label) && !isBusy
                  );
                  const hasError = Boolean(hasDisc && !isBusy && (drive.last_error || hasFailedJob));
                  const discTypeRaw = hasDisc
                    ? (((drive.disc_type || '') + ' ' + (driveJob?.disc_type || '') + ' ' + (drive.active_profile || '') + ' ' + (drive.disc_label || '')).toUpperCase())
                    : '';
                  const is4K = Boolean(hasDisc && (discTypeRaw.includes('4K') || discTypeRaw.includes('UHD') || drive.disc_type === '4K'));
                  const isBd = Boolean(hasDisc && !is4K && (discTypeRaw.includes('BD') || discTypeRaw.includes('BLURAY') || discTypeRaw.includes('BLU-RAY')));
                  const isDvd = Boolean(hasDisc && !is4K && !isBd && (discTypeRaw.includes('DVD') || drive.disc_type === 'DVD'));

                  let colorKey = null;
                  if (showCompleted) colorKey = 'white';
                  else if (hasError) colorKey = 'rose';
                  else if (isBusy || hasDisc) {
                    if (is4K) colorKey = 'sky';
                    else if (isBd) colorKey = 'blue';
                    else if (isDvd) colorKey = 'purple';
                    else if (isBusy) colorKey = 'brown';
                    else colorKey = 'emerald';
                  }

                  if (colorKey && !activeColorKeys.includes(colorKey)) {
                    activeColorKeys.push(colorKey);
                  }
                }

                if (activeColorKeys.length === 0) {
                  return (
                    <div className="p-2 rounded-xl border transition-colors bg-surface-800 text-slate-400 border-slate-700/60 shrink-0 flex items-center justify-center">
                      <Disc3 className="w-5 h-5" />
                    </div>
                  );
                }

                const getTheme = (k) => palette[k] || palette.emerald;
                const primaryTheme = getTheme(activeColorKeys[0]);

                const iconHexStops = activeColorKeys.length === 1
                  ? [primaryTheme.hex, primaryTheme.hexAlt]
                  : activeColorKeys.map(k => getTheme(k).hex);

                const fillStops = activeColorKeys.length === 1
                  ? [primaryTheme.fill, primaryTheme.fillAlt]
                  : activeColorKeys.map(k => getTheme(k).fill);

                const borderStops = activeColorKeys.length === 1
                  ? [primaryTheme.border, primaryTheme.borderAlt]
                  : activeColorKeys.map(k => getTheme(k).border);

                const fillGradient = `linear-gradient(135deg, ${fillStops.map((c, idx) => `${c} ${Math.round((idx / (fillStops.length - 1)) * 100)}%`).join(', ')})`;
                const borderGradient = `linear-gradient(135deg, ${borderStops.map((c, idx) => `${c} ${Math.round((idx / (borderStops.length - 1)) * 100)}%`).join(', ')})`;

                return (
                  <div
                    className="p-2 rounded-xl border border-transparent transition-all duration-300 shrink-0 flex items-center justify-center"
                    style={{
                      background: `${fillGradient} padding-box, ${borderGradient} border-box`,
                      boxShadow: `0 10px 15px -3px ${primaryTheme.glow}`,
                    }}
                  >
                    <svg
                      xmlns="http://www.w3.org/2000/svg"
                      width="24"
                      height="24"
                      viewBox="0 0 24 24"
                      fill="none"
                      stroke="url(#tower-active-disc-gradient)"
                      strokeWidth="2"
                      strokeLinecap="round"
                      strokeLinejoin="round"
                      className={`w-5 h-5 ${isIngestionActive ? 'animate-pulse' : ''}`}
                    >
                      <defs>
                        <linearGradient id="tower-active-disc-gradient" x1="2" y1="2" x2="22" y2="22" gradientUnits="userSpaceOnUse">
                          {iconHexStops.map((hex, idx) => (
                            <stop
                              key={idx}
                              offset={`${Math.round((idx / (iconHexStops.length - 1)) * 100)}%`}
                              stopColor={hex}
                            />
                          ))}
                        </linearGradient>
                      </defs>
                      <circle cx="12" cy="12" r="10" />
                      <path d="M6 12c0-1.7.7-3.2 1.8-4.2" />
                      <circle cx="12" cy="12" r="2" />
                      <path d="M18 12c0 1.7-.7 3.2-1.8 4.2" />
                    </svg>
                  </div>
                );
              })()}
              <div>
                <div className="flex items-center flex-wrap gap-2">
                  <h2 className="text-base font-bold text-white tracking-wide">Optical Ingestion Drives</h2>
                  <span className="pill-neutral">
                    <span>{drives.length} {drives.length === 1 ? 'Drive' : 'Drives'}</span>
                    {activeProcessingCount > 0 && (
                      <>
                        <span className="text-slate-500">•</span>
                        <span>{activeProcessingCount} Ripping</span>
                      </>
                    )}
                    {discsReadyCount > 0 && (
                      <>
                        <span className="text-slate-500">•</span>
                        <span>{discsReadyCount} Ready</span>
                      </>
                    )}
                  </span>
                  {drives.length > 0 && (() => {
                    const getDriveCaps = (d) => {
                      if (Array.isArray(d.capabilities) && d.capabilities.length > 0) return d.capabilities;
                      const m = (d.model || '').toUpperCase();
                      const dt = (d.disc_type || '').toUpperCase();
                      const has4k = dt === '4K' || dt === 'UHD' || /(WH16NS60|BH16NS40|BH16NS55|BDR-XD08U|BDR-XD07U|BDR-S13|BDR-S12|BDR-212|BDR-213|BW-16D1HT|BU40N|BP60NB10|UHD)/.test(m);
                      const hasBd = has4k || dt === 'BD' || /(BD|BDR|BLU-RAY|WH16|BH16|BW-16|BU40|BP60|BP50)/.test(m);
                      return has4k ? ['DVD', 'BD', '4K'] : hasBd ? ['DVD', 'BD'] : ['DVD'];
                    };
                    const capDrives = { DVD: [], BD: [], '4K': [] };
                    for (const d of drives) {
                      const caps = getDriveCaps(d);
                      const bay = d.tray_label || d.device_path;
                      if (caps.includes('DVD')) capDrives.DVD.push(bay);
                      if (caps.includes('BD')) capDrives.BD.push(bay);
                      if (caps.includes('4K')) capDrives['4K'].push(bay);
                    }
                    const capBadges = [
                      {
                        key: 'DVD',
                        label: 'DVD',
                        classes: 'bg-purple-500/15 text-purple-300 border-purple-500/30',
                        title: `DVD Capable • ${capDrives.DVD.length} ${capDrives.DVD.length === 1 ? 'drive' : 'drives'} (${capDrives.DVD.join(', ')})`,
                      },
                      {
                        key: 'BD',
                        label: 'Blu-ray',
                        classes: 'bg-blue-500/15 text-blue-300 border-blue-500/30',
                        title: `Blu-ray Capable • ${capDrives.BD.length} ${capDrives.BD.length === 1 ? 'drive' : 'drives'} (${capDrives.BD.join(', ')})`,
                      },
                      {
                        key: '4K',
                        label: '4K UHD',
                        classes: 'bg-sky-500/15 text-sky-300 border-sky-500/30',
                        title: `4K UHD Capable • ${capDrives['4K'].length} ${capDrives['4K'].length === 1 ? 'drive' : 'drives'} (${capDrives['4K'].join(', ')})`,
                      },
                    ];
                    return capBadges
                      .filter(b => capDrives[b.key].length > 0)
                      .map(b => (
                        <span
                          key={b.key}
                          title={b.title}
                          className={`inline-flex items-center px-2.5 py-0.5 text-[11px] font-mono font-semibold rounded-full border shadow-sm ${b.classes}`}
                        >
                          {b.label}
                        </span>
                      ));
                  })()}
                </div>
                <p className="text-xs text-slate-400">High-speed laser dumping & automated tray ejection</p>
              </div>
            </div>

            <div className="flex items-center space-x-2 flex-wrap">
              <button
                onClick={handleRefreshDrives}
                disabled={isRefreshingDrives}
                className="flex items-center space-x-2 px-3 py-1.5 text-xs font-medium rounded-lg bg-surface-950 hover:bg-slate-800 text-white border border-slate-700/80 transition disabled:opacity-50"
                title="Scan hardware for newly connected or powered optical drives"
              >
                <RefreshCw className={`w-3.5 h-3.5 ${isRefreshingDrives ? 'animate-spin text-brand-400' : 'text-slate-300'}`} />
                <span>{isRefreshingDrives ? 'Refreshing...' : 'Refresh'}</span>
              </button>

              {drives.length > 1 && (
                <div className="flex items-center space-x-1.5">
                  {isReorderDrives && Array.isArray(settings?.drive_order) && settings.drive_order.length > 0 && (
                    <button
                      type="button"
                      onClick={handleResetDriveOrder}
                      disabled={isSavingDriveOrder}
                      className="flex items-center space-x-1.5 px-2.5 py-1.5 text-xs font-medium rounded-lg bg-surface-950 hover:bg-slate-800 text-slate-300 hover:text-white border border-slate-700/80 transition disabled:opacity-50"
                      title="Reset drive cards back to default slot order"
                    >
                      <RotateCcw className="w-3.5 h-3.5" />
                      <span>Reset Order</span>
                    </button>
                  )}
                  <button
                    type="button"
                    onClick={() => setIsReorderDrives(prev => !prev)}
                    disabled={isSavingDriveOrder}
                    className={`flex items-center space-x-1.5 px-3 py-1.5 text-xs font-medium rounded-lg border transition disabled:opacity-50 ${
                      isReorderDrives
                        ? 'bg-slate-200 hover:bg-white text-slate-900 border-white font-semibold'
                        : 'bg-surface-950 hover:bg-slate-800 text-white border-slate-700/80'
                    }`}
                    title={isReorderDrives ? 'Finish reordering drive cards' : 'Drag and drop drive cards into a custom order'}
                  >
                    {isReorderDrives ? (
                      <>
                        <Check className="w-3.5 h-3.5" />
                        <span>Done</span>
                      </>
                    ) : (
                      <>
                        <GripHorizontal className="w-3.5 h-3.5 text-slate-300" />
                        <span>Reorder</span>
                      </>
                    )}
                  </button>
                </div>
              )}

              {/* View Layout Switcher (2 Columns vs 3 Columns vs 4 Columns) */}
              <div className="flex items-center p-0.5 rounded-lg bg-surface-950 border border-slate-800 text-xs">
                <button
                  onClick={() => handleSetDriveColumns('2')}
                  className={`flex items-center space-x-1.5 px-2.5 py-1 rounded-md font-medium transition ${
                    driveColumns === '2'
                      ? 'bg-slate-800 text-white shadow-sm font-semibold'
                      : 'text-slate-400 hover:text-slate-200'
                  }`}
                  title="2 Columns (Comfortable & spacious bays)"
                >
                  <Columns2 className="w-3.5 h-3.5" />
                  <span>2 Col</span>
                </button>
                <button
                  onClick={() => handleSetDriveColumns('3')}
                  className={`flex items-center space-x-1.5 px-2.5 py-1 rounded-md font-medium transition ${
                    driveColumns === '3'
                      ? 'bg-slate-800 text-white shadow-sm font-semibold'
                      : 'text-slate-400 hover:text-slate-200'
                  }`}
                  title="3 Columns (Standard grid)"
                >
                  <Columns3 className="w-3.5 h-3.5" />
                  <span>3 Col</span>
                </button>
                <button
                  onClick={() => handleSetDriveColumns('4')}
                  className={`flex items-center space-x-1.5 px-2.5 py-1 rounded-md font-medium transition ${
                    driveColumns === '4'
                      ? 'bg-slate-800 text-white shadow-sm font-semibold'
                      : 'text-slate-400 hover:text-slate-200'
                  }`}
                  title="4 Columns (Compact 4-column grid)"
                >
                  <Columns4 className="w-3.5 h-3.5" />
                  <span>4 Col</span>
                </button>
              </div>
            </div>
          </div>

          {isReorderDrives && drives.length > 1 && (
            <div className="px-3 py-2 rounded-lg bg-surface-950/90 border border-dashed border-slate-700/80 text-xs text-slate-300 flex items-center space-x-2">
              <GripHorizontal className="w-3.5 h-3.5 text-slate-400 shrink-0" />
              <span>Drag drive cards into your preferred order. Click <strong className="text-white">Done</strong> when finished.</span>
            </div>
          )}

          {drives.length === 0 ? (
            <div className="py-12 text-center">
              <HardDrive className="w-12 h-12 text-slate-600 mx-auto mb-3" />
              <h3 className="text-slate-300 font-medium text-base">No optical drives detected</h3>
              <p className="text-xs text-slate-500 max-w-sm mx-auto mt-1">
                Connect or power on your optical drives, then click Refresh.
              </p>
            </div>
          ) : (() => {
            const renderDriveCardProps = (drive) => {
              const driveJob = (drive.active_job_id && (
                Object.values(activeJobs).find(j => (j.job_id === drive.active_job_id || j.id === drive.active_job_id)) ||
                jobs.find(j => j.id === drive.active_job_id)
              )) || Object.values(activeJobs).find(
                j => (j.optical_device && j.optical_device === drive.device_path && j.stage === 'ripping' && drive.state === 'busy')
              ) || jobs.find(
                j => j.optical_device === drive.device_path && drive.state === 'busy' && (j.stage === 'ripping' || j.status === 'ripping')
              );
              const latestJob = jobs.find(
                j => j.optical_device === drive.device_path
              );
              return {
                drive,
                activeJob: driveJob,
                latestJob,
                isCompleted: Boolean(completedDrives[drive.device_path]),
                isAborted: Boolean(abortedDrives[drive.device_path]),
                onEject: handleEject,
                onClose: handleCloseTray,
                onStartRip: handleStartRip,
                onRetry: handleRetry,
                onIgnore: handleIgnore,
                onAllowSeriesRerip: handleAllowSeriesRerip,
              };
            };
            const activeDragDrive = activeDragDriveId
              ? drives.find(d => d.device_path === activeDragDriveId)
              : null;

            return (
              <DndContext
                sensors={dndSensors}
                collisionDetection={closestCenter}
                onDragStart={handleDriveDragStart}
                onDragEnd={handleDriveDragEnd}
                onDragCancel={handleDriveDragCancel}
              >
                <SortableContext
                  items={drives.map(d => d.device_path)}
                  strategy={rectSortingStrategy}
                >
                  <div className={
                    driveColumns === '2'
                      ? "grid grid-cols-1 lg:grid-cols-2 gap-4"
                      : driveColumns === '4'
                      ? "grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4 gap-4"
                      : "grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4"
                  }>
                    {drives.map(drive => (
                      <SortableDriveCard
                        key={drive.device_path}
                        isReorderMode={isReorderDrives}
                        {...renderDriveCardProps(drive)}
                      />
                    ))}
                  </div>
                </SortableContext>
                <DragOverlay adjustScale={false}>
                  {activeDragDrive ? (
                    <div className="rounded-xl shadow-2xl ring-2 ring-slate-300/80 opacity-95 cursor-grabbing pointer-events-none">
                      <DriveCard {...renderDriveCardProps(activeDragDrive)} />
                    </div>
                  ) : null}
                </DragOverlay>
              </DndContext>
            );
          })()}
        </section>

        {/* Tier 2: Tracks Being Transcoded Container */}
        <div className="flex-shrink-0">
          <TranscodeQueue
            activeJobs={activeJobs}
            transcodeQueue={transcodeQueue}
            gpuInfo={gpuInfo}
            settings={settings}
            onIgnoreTrack={handleIgnoreTranscodeTrack}
            onConfirmProfile={handleConfirmTranscodeProfile}
          />
        </div>

        {/* Tier 3: Staged Episode Queue Container */}
        <section className="flex-shrink-0">
          <StagingQueue
            tracks={stagingTracks}
            transcodeQueue={transcodeQueue}
            activeJobs={activeJobs}
            onApprove={handleApprove}
            onDiscard={handleDiscard}
            onReidentify={handleReidentify}
            onRevertAiMatch={handleRevertAiMatch}
            isReidentifying={isReidentifying || Boolean(reidentifyProgress && reidentifyProgress.is_active)}
            reidentifyProgress={reidentifyProgress}
            onBulkAssign={handleBulkAssign}
            onApproveAll={handleApproveAll}
            onUpdate={handleTrackUpdate}
            exportProgressMap={bulkExportProgressByKey}
            exportingTrackIds={exportingTrackIds}
            settings={settings}
            onUpdateSettings={handleSaveSettings}
          />
        </section>

        {/* Tier 4: Live Logs Terminal */}
        <section className="flex-shrink-0">
          <LiveLogs
            logs={logs}
            onClear={() => setLogs([])}
          />
        </section>

        {/* Ingestion History Archive (Collapsible) */}
        {jobs.length > 0 && (
          <section className="flex-shrink-0">
            <RecentJobs
              jobs={jobs}
              drives={drives}
              activeJobs={activeJobs}
              onResumeRaw={handleResumeRaw}
              onClear={handleClearJobs}
            />
          </section>
        )}
      </main>

      {/* Footer */}
      <footer className="border-t border-slate-900 py-4 text-center text-xs text-slate-500 flex flex-wrap items-center justify-center gap-x-2 gap-y-1">
        <span>Antigravity Ripping Machine</span>
        <span className="text-[10px] font-mono px-1.5 py-0.5 rounded bg-surface-900 text-brand-400 border border-brand-500/20 font-semibold">
          {APP_VERSION}
        </span>
        <span className="text-slate-700">•</span>
        <span>Connected to Plex Media Server at <span className="font-mono text-slate-400">{settings?.plex_url || 'localhost'}</span></span>
      </footer>

      {/* Settings Modal */}
      <SettingsModal
        isOpen={isSettingsOpen}
        onClose={() => setIsSettingsOpen(false)}
        onSave={handleSaveSettings}
        currentSettings={settings}
      />

      {/* Storage & Working Files Modal */}
      <StorageBrowserModal
        isOpen={isStorageOpen}
        onClose={() => setIsStorageOpen(false)}
      />

      {/* Lens Cleaning & Drive Maintenance Modal */}
      <LensCleaningModal
        isOpen={isCleaningOpen}
        onClose={() => setIsCleaningOpen(false)}
        drives={drives}
        cleaningStatus={cleaningStatus}
        onCleanDrive={handleCleanDrive}
        onEjectDrive={handleEject}
        onCloseTray={handleCloseTray}
        onRefreshDrives={handleRefreshDrives}
      />

      {/* Re-Identification Summary Modal */}
      <ReidentifySummaryModal
        isOpen={isReidentifySummaryOpen}
        onClose={() => setIsReidentifySummaryOpen(false)}
        summary={reidentifySummary}
      />

      {/* Cluster Systems & Thermal Telemetry Modal */}
      <ClusterTelemetryModal
        isOpen={isClusterOpen}
        onClose={() => setIsClusterOpen(false)}
        cpuInfo={cpuInfo}
        gpuInfo={gpuInfo}
        settings={settings}
        onSettingsChange={setSettings}
      />
    </div>
  );
}
