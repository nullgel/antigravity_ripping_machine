import React, { useState, useEffect } from 'react';
import { createPortal } from 'react-dom';
import {
  X, HardDrive, Gauge, Activity, CheckCircle2, AlertCircle,
  Clock, Disc, RefreshCw, Zap, ShieldAlert, Film, AlertTriangle
} from 'lucide-react';
import OpticalDiscIcon, { EmptyDiscIcon, EjectedTrayIcon, DiscErrorIcon, AlreadyRippedDiscIcon, NoDriveIcon } from './icons/OpticalDiscIcon';
import { formatDurationHours, formatDurationMinSec } from '../utils/formatters';

function formatDurationMin(seconds) {
  return formatDurationMinSec(seconds, { emptyLabel: '—' });
}

function formatRelativeTime(isoString) {
  if (!isoString) return 'Never';
  try {
    const d = new Date(isoString);
    if (isNaN(d.getTime())) return isoString;
    const now = new Date();
    const diffSec = Math.floor((now - d) / 1000);
    if (diffSec < 60) return 'Just now';
    if (diffSec < 3600) return `${Math.floor(diffSec / 60)}m ago`;
    if (diffSec < 86400) return `${Math.floor(diffSec / 3600)}h ago`;
    if (diffSec < 604800) return `${Math.floor(diffSec / 86400)}d ago`;
    return d.toLocaleDateString(undefined, { month: 'short', day: 'numeric', year: 'numeric' });
  } catch {
    return isoString;
  }
}

export default function DriveStatsModal({
  isOpen,
  onClose,
  drive,
  activeJob
}) {
  const [stats, setStats] = useState(null);
  const [loading, setLoading] = useState(true);
  const [isRefreshing, setIsRefreshing] = useState(false);
  const [error, setError] = useState(null);
  const [isEditingLabel, setIsEditingLabel] = useState(false);
  const [labelInput, setLabelInput] = useState(drive?.tray_label || '');
  const [isSavingLabel, setIsSavingLabel] = useState(false);

  useEffect(() => {
    if (!isEditingLabel) {
      setLabelInput(drive?.tray_label || '');
    }
  }, [drive?.tray_label, isEditingLabel]);

  const handleSaveLabel = async () => {
    const trimmed = (labelInput || '').trim().slice(0, 2).toUpperCase();
    if (trimmed === (drive?.tray_label || '')) {
      setIsEditingLabel(false);
      return;
    }
    setIsSavingLabel(true);
    try {
      const res = await fetch('/api/drive/label', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          device_path: drive.device_path,
          tray_label: trimmed
        })
      });
      if (!res.ok) throw new Error('Failed to update label');
      fetchStats();
    } catch (err) {
      console.error('Failed to update drive label:', err);
    } finally {
      setIsSavingLabel(false);
      setIsEditingLabel(false);
    }
  };

  const fetchStats = async (isManual = false) => {
    if (!drive?.device_path) return;
    if (isManual) setIsRefreshing(true);
    try {
      const res = await fetch(`/api/drive/stats?device_path=${encodeURIComponent(drive.device_path)}`);
      if (!res.ok) {
        throw new Error(`Failed to load drive telemetry (HTTP ${res.status})`);
      }
      const data = await res.json();
      setStats(data);
      setError(null);
    } catch (err) {
      console.error('Failed to load drive telemetry:', err);
      setError(err.message);
    } finally {
      setLoading(false);
      if (isManual) setIsRefreshing(false);
    }
  };

  useEffect(() => {
    if (!isOpen || !drive?.device_path) return;
    setLoading(true);
    fetchStats();

    // Auto-refresh interval if drive is active
    const isBusy = drive.state === 'busy';
    const intervalTime = isBusy ? 2500 : 8000;
    const timer = setInterval(() => {
      fetchStats();
    }, intervalTime);

    return () => clearInterval(timer);
  }, [isOpen, drive?.device_path, drive?.state]);

  // Handle ESC key to close
  useEffect(() => {
    const handleKeyDown = (e) => {
      if (e.key === 'Escape' && isOpen) {
        onClose();
      }
    };
    window.addEventListener('keydown', handleKeyDown);
    return () => window.removeEventListener('keydown', handleKeyDown);
  }, [isOpen, onClose]);

  if (!isOpen || !drive) return null;

  const currentDev = drive.device_path;
  const currentSlot = drive.tray_label || (drive.tower_slot !== null && drive.tower_slot !== undefined ? String(drive.tower_slot).padStart(2, '0') : null);
  const currentModel = drive.model || stats?.model || 'Optical Drive';
  const currentSerial = drive.serial_number || stats?.serial_number || null;
  const currentFirmware = drive.firmware_revision || stats?.firmware_revision || null;
  const isBusy = drive.state === 'busy';
  const liveSpeedMult = drive.read_speed_multiplier || stats?.current_read_speed_mult;
  const liveSpeedMb = drive.read_speed_mb || stats?.current_read_speed_mb;
  const hasActiveProgress = Boolean(activeJob && typeof activeJob.progress === 'number' && activeJob.progress > 0);
  const isHandbrakeRip = Boolean(activeJob?.operation && /handbrake/i.test(activeJob.operation));
  const showDiscScanAnimation = isBusy && !liveSpeedMult && !hasActiveProgress && !isHandbrakeRip;

  const totalRips = stats?.total_rips || 0;
  const successfulRips = stats?.successful_rips || 0;
  const failedRips = stats?.failed_rips || 0;
  const successRate = stats?.success_rate_pct ?? (totalRips > 0 ? ((successfulRips / (successfulRips + failedRips || 1)) * 100).toFixed(1) : 0);

  const maxSpeedMult = stats?.max_speed_mult;
  const maxSpeedMb = stats?.max_speed_mb;
  const avgSpeedMult = stats?.avg_speed_mult;
  const avgSpeedMb = stats?.avg_speed_mb;

  // Disc format classification matching main UI (Blu-ray: Blue, DVD: Purple)
  const hasDisc = Boolean(
    drive.disc_label ||
    (drive.state && drive.state !== 'empty' && drive.state !== 'tray_open' && drive.state !== 'no_drive')
  );
  const discTypeRaw = hasDisc
    ? (((drive.disc_type || '') + ' ' + (activeJob?.disc_type || '') + ' ' + (drive.active_profile || '') + ' ' + (drive.disc_label || '')).toUpperCase())
    : '';
  const is4K = Boolean(hasDisc && (discTypeRaw.includes('4K') || discTypeRaw.includes('UHD') || drive.disc_type === '4K'));
  const isBd = Boolean(hasDisc && !is4K && (discTypeRaw.includes('BD') || discTypeRaw.includes('BLURAY') || discTypeRaw.includes('BLU-RAY')));
  const isDvd = Boolean(
    hasDisc && !is4K && !isBd && (
      discTypeRaw.includes('DVD') ||
      drive.disc_type === 'DVD' ||
      (drive.model && drive.model.toUpperCase().includes('DVD') && !drive.model.toUpperCase().includes('BD')) ||
      true
    )
  );
  const effectiveDiscType = is4K ? '4K' : (isBd ? 'BD' : (isDvd ? 'DVD' : (drive.disc_type || null)));

  const modalContent = (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-slate-950/80 backdrop-blur-md animate-in fade-in duration-200"
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div className="relative w-full max-w-3xl bg-slate-900 border border-slate-800 rounded-2xl shadow-2xl overflow-hidden flex flex-col max-h-[90vh]">
        {/* Header */}
        <div className="flex items-center justify-between px-6 py-4 border-b border-slate-800/80 bg-slate-900/80 shrink-0">
          <div className="flex items-center space-x-3.5 min-w-0">
            {isEditingLabel ? (
              <input
                autoFocus
                maxLength={2}
                value={labelInput}
                onChange={(e) => setLabelInput(e.target.value.toUpperCase())}
                onBlur={handleSaveLabel}
                onKeyDown={(e) => {
                  if (e.key === 'Enter') {
                    e.preventDefault();
                    handleSaveLabel();
                  } else if (e.key === 'Escape') {
                    e.preventDefault();
                    setLabelInput(drive.tray_label || '');
                    setIsEditingLabel(false);
                  }
                }}
                disabled={isSavingLabel}
                className="w-[46px] h-[28px] text-center font-mono font-extrabold text-sm uppercase rounded-md border border-sky-400 bg-slate-950 text-white outline-none ring-1 ring-sky-400 shadow-inner px-0 py-0 shrink-0 select-all"
                placeholder="--"
              />
            ) : (
              <button
                type="button"
                onClick={() => {
                  setLabelInput(drive.tray_label || '');
                  setIsEditingLabel(true);
                }}
                title={drive.tray_label ? `Drive ${drive.tray_label} • Click to edit label` : "Click to assign drive label"}
                className="inline-flex items-center px-2.5 py-1 rounded-md text-sm font-bold border border-slate-700/80 bg-slate-950 text-white tracking-wider shadow-sm shrink-0 hover:border-sky-500/80 hover:bg-slate-900 transition cursor-pointer"
              >
                <span className="font-mono font-extrabold leading-none">{currentSlot || '--'}</span>
              </button>
            )}
            <div className="min-w-0">
              <div className="flex items-center space-x-2 flex-wrap gap-y-1">
                <h2 className="text-base sm:text-lg font-bold text-white tracking-wide truncate">
                  Drive Statistics & Telemetry
                </h2>
                <span className="pill-neutral">
                  {currentDev}
                </span>
                {currentFirmware && (
                  <span className="pill-neutral" title={`Drive Firmware Level: ${currentFirmware}`}>
                    FW {currentFirmware}
                  </span>
                )}
                {hasDisc && effectiveDiscType && (
                  <span className={isBd ? 'pill-blue' : isDvd ? 'pill-purple' : 'pill-neutral'}>
                    {effectiveDiscType}
                  </span>
                )}
              </div>
              <p className="text-xs text-slate-400 truncate mt-0.5" title={[currentSerial ? `Serial: ${currentSerial}` : null, currentFirmware ? `Firmware: ${currentFirmware}` : null].filter(Boolean).join(' • ')}>
                {currentModel}
                {(currentFirmware || currentSerial) && (
                  <span className="text-slate-500 ml-1.5 font-mono">
                    ({[currentFirmware ? `FW: ${currentFirmware}` : null, currentSerial ? `SN: ${currentSerial}` : null].filter(Boolean).join(' • ')})
                  </span>
                )}
              </p>
            </div>
          </div>

          <div className="flex items-center space-x-2 shrink-0">
            <button
              type="button"
              onClick={() => fetchStats(true)}
              className="p-2 rounded-xl text-slate-400 hover:text-white hover:bg-slate-800 transition-colors"
              title="Refresh telemetry"
              disabled={isRefreshing}
            >
              <RefreshCw className={`w-4 h-4 ${isRefreshing ? 'animate-spin text-sky-400' : ''}`} />
            </button>
            <button
              type="button"
              onClick={onClose}
              className="p-2 rounded-xl text-slate-400 hover:text-white hover:bg-slate-800 transition-colors"
              title="Close modal (Esc)"
            >
              <X className="w-5 h-5" />
            </button>
          </div>
        </div>

        {/* Modal Scrollable Body */}
        <div className="p-6 overflow-y-auto space-y-5 custom-scrollbar">
          {error && (
            <div className="p-3.5 rounded-xl bg-rose-500/10 border border-rose-500/20 text-rose-300 text-xs flex items-center space-x-2.5">
              <AlertCircle className="w-4 h-4 shrink-0" />
              <span>{error}</span>
            </div>
          )}

          {/* Drive Current Operational Status Hero */}
          <div className={`rounded-xl p-4 border flex items-center justify-between transition-colors ${
            hasDisc
              ? (is4K
                  ? 'bg-slate-950/70 border-sky-500/30 shadow-sm shadow-sky-500/5'
                  : isBd
                  ? 'bg-slate-950/70 border-blue-500/30 shadow-sm shadow-blue-500/5'
                  : isDvd
                  ? 'bg-slate-950/70 border-purple-500/30 shadow-sm shadow-purple-500/5'
                  : 'bg-slate-950/60 border-slate-800/80')
              : 'bg-slate-950/60 border-slate-800/80'
          }`}>
            <div className="flex items-center space-x-3.5 min-w-0">
              <div className={`w-11 h-11 rounded-xl flex items-center justify-center shrink-0 border shadow-sm relative overflow-hidden ${
                drive.last_error
                  ? 'bg-rose-600/20 text-rose-400 border-rose-500/30'
                  : hasDisc
                  ? (is4K
                      ? 'bg-gradient-to-br from-sky-500/20 to-cyan-500/20 text-sky-400 border border-sky-500/30 shadow-md shadow-sky-500/10'
                      : isBd
                      ? 'bg-gradient-to-br from-blue-600/20 to-indigo-600/20 text-blue-400 border border-blue-500/30 shadow-md shadow-blue-500/10'
                      : isDvd
                      ? 'bg-gradient-to-br from-purple-600/20 to-fuchsia-600/20 text-purple-400 border border-purple-500/30 shadow-md shadow-purple-500/10'
                      : 'bg-gradient-to-br from-slate-700/20 to-slate-800/20 text-slate-300 border border-slate-700')
                  : 'bg-surface-950 text-slate-500 border-slate-800'
              }`}>
                {isBusy ? (
                  <>
                    <OpticalDiscIcon className="w-6 h-6" isSpinning speedMultiplier={liveSpeedMult || 2.0} />
                    {showDiscScanAnimation && (
                      <div
                        className="absolute inset-x-0 top-1/2 pointer-events-none animate-disc-scan"
                        aria-hidden="true"
                      >
                        <div className="w-full h-2.5 -mt-[5px] bg-current opacity-25 blur-[1px]" />
                        <div className="w-full h-[2px] -mt-[6px] bg-current shadow-[0_0_8px_currentColor]" />
                      </div>
                    )}
                  </>
                ) : drive.state === 'tray_open' ? (
                  <EjectedTrayIcon className="w-6 h-6" />
                ) : drive.last_error ? (
                  <DiscErrorIcon className="w-6 h-6" />
                ) : hasDisc ? (
                  <OpticalDiscIcon className="w-6 h-6" />
                ) : (
                  <EmptyDiscIcon className="w-6 h-6" />
                )}
              </div>

              <div className="min-w-0">
                <div className="flex items-center space-x-2">
                  <span className="text-xs font-semibold uppercase tracking-wider text-slate-400">
                    Live Drive Status
                  </span>
                  {hasDisc && effectiveDiscType && (
                    <span className={is4K ? 'pill-sky' : isBd ? 'pill-blue' : isDvd ? 'pill-purple' : 'pill-neutral'}>
                      {effectiveDiscType}
                    </span>
                  )}
                  <span className={
                    isBusy
                      ? (isBd
                          ? 'pill-blue animate-pulse'
                          : isDvd
                          ? 'pill-purple animate-pulse'
                          : 'pill-sky animate-pulse')
                      : drive.state === 'tray_open'
                      ? 'pill-orange'
                      : drive.last_error
                      ? 'pill-rose'
                      : hasDisc
                      ? (is4K
                          ? 'pill-sky'
                          : isBd
                          ? 'pill-blue'
                          : isDvd
                          ? 'pill-purple'
                          : 'pill-neutral')
                      : 'pill-neutral'
                  }>
                    {isBusy ? 'Ripping Media' : drive.state === 'tray_open' ? 'Tray Open' : drive.last_error ? 'Error' : drive.disc_label ? 'Disc Ready' : 'Empty'}
                  </span>
                </div>
                <p className="text-sm font-medium text-white truncate mt-0.5">
                  {drive.disc_label || (drive.state === 'tray_open' ? 'Drive Tray Open' : 'No Disc Inserted')}
                </p>
              </div>
            </div>

            {/* Live Read Speed Pill if Ripping */}
            {isBusy && liveSpeedMult && (
              <div className="flex items-center space-x-2 bg-emerald-500/10 border border-emerald-500/30 rounded-xl px-3.5 py-2 shrink-0">
                <Zap className="w-4 h-4 text-emerald-400 animate-pulse" />
                <div>
                  <div className="font-mono text-sm font-bold text-emerald-300 leading-none">
                    {liveSpeedMult}x
                  </div>
                  {liveSpeedMb && (
                    <div className="font-mono text-[10px] text-emerald-400/80 leading-tight mt-0.5">
                      {liveSpeedMb} MB/s
                    </div>
                  )}
                </div>
              </div>
            )}
          </div>

          {/* Lifetime Telemetry Performance Metrics */}
          <div className="grid grid-cols-2 sm:grid-cols-3 gap-3.5">
            {/* Metric 1: Success Rate */}
            <div className="bg-slate-950/40 rounded-xl p-3.5 border border-slate-800/80 flex flex-col justify-between">
              <div className="flex items-center justify-between text-slate-400">
                <span className="text-xs font-semibold uppercase tracking-wider">Success Rate</span>
                <CheckCircle2 className="w-4 h-4 text-emerald-400" />
              </div>
              <div className="mt-2">
                <div className="flex items-baseline space-x-1.5">
                  <span className="text-2xl font-black font-mono text-white">
                    {totalRips > 0 ? `${successRate}%` : '—'}
                  </span>
                </div>
                {/* Visual Progress Bar */}
                <div className="w-full bg-slate-800 h-1.5 rounded-full overflow-hidden mt-2 flex">
                  <div
                    className="bg-emerald-500 h-full transition-all duration-500"
                    style={{ width: `${totalRips > 0 ? successRate : 0}%` }}
                  />
                  <div
                    className="bg-rose-500 h-full transition-all duration-500"
                    style={{ width: `${totalRips > 0 ? (100 - successRate) : 0}%` }}
                  />
                </div>
                <div className="text-[11px] text-slate-400 font-mono mt-1.5 flex items-center justify-between">
                  <span className="text-emerald-400/90">{successfulRips} passed</span>
                  <span className="text-slate-600">•</span>
                  <span className={failedRips > 0 ? "text-rose-400/90" : "text-slate-500"}>{failedRips} failed</span>
                </div>
              </div>
            </div>

            {/* Metric 2: Total Discs & Tracks */}
            <div className="bg-slate-950/40 rounded-xl p-3.5 border border-slate-800/80 flex flex-col justify-between">
              <div className="flex items-center justify-between text-slate-400">
                <span className="text-xs font-semibold uppercase tracking-wider">Total Discs</span>
                <Disc className="w-4 h-4 text-sky-400" />
              </div>
              <div className="mt-2">
                <div className="flex items-baseline space-x-1.5">
                  <span className="text-2xl font-black font-mono text-white">
                    {totalRips}
                  </span>
                  <span className="text-xs text-slate-500">discs</span>
                </div>
                <div className="text-[11px] text-slate-400 font-mono mt-3.5 truncate">
                  {stats?.total_tracks_ripped || 0} tracks extracted
                </div>
              </div>
            </div>

            {/* Metric 3: Max Read Speed */}
            <div className="bg-slate-950/40 rounded-xl p-3.5 border border-slate-800/80 flex flex-col justify-between">
              <div className="flex items-center justify-between text-slate-400">
                <span className="text-xs font-semibold uppercase tracking-wider">Max Speed</span>
                <Gauge className="w-4 h-4 text-amber-400" />
              </div>
              <div className="mt-2">
                <div className="flex items-baseline space-x-1.5">
                  <span className="text-2xl font-black font-mono text-white">
                    {maxSpeedMult ? `${maxSpeedMult}x` : '—'}
                  </span>
                </div>
                <div className="text-[11px] text-slate-400 font-mono mt-3.5 truncate">
                  {maxSpeedMb ? `${maxSpeedMb} MB/s peak` : 'Awaiting rip speed'}
                </div>
              </div>
            </div>

            {/* Metric 4: Average Read Speed */}
            <div className="bg-slate-950/40 rounded-xl p-3.5 border border-slate-800/80 flex flex-col justify-between">
              <div className="flex items-center justify-between text-slate-400">
                <span className="text-xs font-semibold uppercase tracking-wider">Avg Speed</span>
                <Activity className="w-4 h-4 text-indigo-400" />
              </div>
              <div className="mt-2">
                <div className="flex items-baseline space-x-1.5">
                  <span className="text-2xl font-black font-mono text-white">
                    {avgSpeedMult ? `${avgSpeedMult}x` : '—'}
                  </span>
                </div>
                <div className="text-[11px] text-slate-400 font-mono mt-3.5 truncate">
                  {avgSpeedMb ? `${avgSpeedMb} MB/s average` : 'Awaiting rip speed'}
                </div>
              </div>
            </div>

            {/* Metric 5: Content Duration */}
            <div className="bg-slate-950/40 rounded-xl p-3.5 border border-slate-800/80 flex flex-col justify-between">
              <div className="flex items-center justify-between text-slate-400">
                <span className="text-xs font-semibold uppercase tracking-wider">Content Ripped</span>
                <Clock className="w-4 h-4 text-emerald-400" />
              </div>
              <div className="mt-2">
                <div className="flex items-baseline space-x-1.5">
                  <span className="text-2xl font-black font-mono text-white">
                    {formatDurationHours(stats?.total_rip_seconds)}
                  </span>
                </div>
                <div className="text-[11px] text-slate-400 font-mono mt-3.5 truncate">
                  Total program runtime
                </div>
              </div>
            </div>

            {/* Metric 6: Last Ripped Disc */}
            <div className="bg-slate-950/40 rounded-xl p-3.5 border border-slate-800/80 flex flex-col justify-between">
              <div className="flex items-center justify-between text-slate-400">
                <span className="text-xs font-semibold uppercase tracking-wider">Last Processed</span>
                <Film className="w-4 h-4 text-purple-400" />
              </div>
              <div className="mt-2">
                <div className="text-sm font-semibold text-white truncate" title={stats?.last_ripped_disc || 'None'}>
                  {stats?.last_ripped_disc || 'No discs yet'}
                </div>
                <div className="text-[11px] text-slate-400 font-mono mt-3.5 truncate">
                  {formatRelativeTime(stats?.last_ripped_at)}
                </div>
              </div>
            </div>
          </div>

          {/* Last Hardware Error Callout if applicable */}
          {stats?.last_error && (
            <div className="p-3.5 rounded-xl bg-amber-500/10 border border-amber-500/20 text-amber-300 text-xs flex items-start space-x-2.5">
              <AlertTriangle className="w-4 h-4 shrink-0 mt-0.5" />
              <div className="min-w-0">
                <span className="font-semibold block text-amber-200">Last Encountered Error:</span>
                <span className="font-mono text-[11px] text-amber-300/90 break-words">{stats.last_error}</span>
              </div>
            </div>
          )}

          {/* Recent Discs Ripped on this Drive */}
          <div className="space-y-2.5">
            <div className="flex items-center justify-between">
              <h3 className="text-xs font-bold uppercase tracking-wider text-slate-400">
                Recent Discs Processed on this Drive
              </h3>
              <span className="text-[11px] text-slate-500">
                {stats?.recent_jobs?.length || 0} recent entries
              </span>
            </div>

            {(!stats?.recent_jobs || stats.recent_jobs.length === 0) ? (
              <div className="p-6 text-center text-xs text-slate-500 bg-slate-950/30 rounded-xl border border-slate-800/60">
                No recent discs recorded for this drive bay yet.
              </div>
            ) : (
              <div className="divide-y divide-slate-800/60 rounded-xl border border-slate-800/80 bg-slate-950/40 overflow-hidden">
                {stats.recent_jobs.map((job) => {
                  const isSuccess = job.status === 'completed';
                  const isFailed = job.status === 'failed';
                  const isCancelled = job.status === 'cancelled' || job.status === 'interrupted';

                  const isJob4k = job.disc_type && (job.disc_type.includes('4K') || job.disc_type.includes('UHD'));
                  const isJobBd = !isJob4k && job.disc_type && job.disc_type.includes('BD');

                  return (
                    <div key={job.id} className="p-3 flex items-center justify-between hover:bg-slate-800/30 transition-colors">
                      <div className="flex items-center space-x-3 min-w-0">
                        <span className={
                          isJob4k
                            ? 'pill-sky'
                            : isJobBd
                            ? 'pill-blue'
                            : 'pill-purple'
                        }>
                          {isJob4k ? '4K' : isJobBd ? 'BD' : 'DVD'}
                        </span>
                        <div className="min-w-0">
                          <div className="text-xs font-semibold text-slate-200 truncate" title={job.disc_label}>
                            {job.disc_label || 'Unknown Disc'}
                          </div>
                          <div className="text-[10px] text-slate-500 font-mono mt-0.5 flex items-center space-x-2">
                            <span>{formatRelativeTime(job.started_at)}</span>
                            {job.duration_seconds && (
                              <>
                                <span>•</span>
                                <span>{formatDurationMin(job.duration_seconds)} rip</span>
                              </>
                            )}
                            {job.read_speed_mult && (
                              <>
                                <span>•</span>
                                <span className="text-emerald-400/90">{job.read_speed_mult}x max</span>
                              </>
                            )}
                          </div>
                        </div>
                      </div>

                      <div className="shrink-0 ml-3">
                        <span
                          className={
                            isSuccess
                              ? 'pill-emerald'
                              : isFailed
                              ? 'pill-rose'
                              : 'pill-neutral'
                          }
                          title={job.error_message || undefined}
                        >
                          {isSuccess ? 'Completed' : isFailed ? 'Failed' : job.status}
                        </span>
                      </div>
                    </div>
                  );
                })}
              </div>
            )}
          </div>
        </div>

        {/* Footer */}
        <div className="px-6 py-3.5 border-t border-slate-800/80 bg-slate-900/80 flex items-center justify-between shrink-0">
          <div className="text-xs text-slate-500 font-mono">
            {stats?.serial_number ? `Hardware Serial: ${stats.serial_number}` : 'No hardware serial reported'}
          </div>
          <button
            type="button"
            onClick={onClose}
            className="px-5 py-2 rounded-xl bg-black border border-slate-700/80 hover:bg-slate-800 text-white font-medium text-xs sm:text-sm transition-colors shadow-sm"
          >
            Close
          </button>
        </div>
      </div>
    </div>
  );

  return typeof document !== 'undefined'
    ? createPortal(modalContent, document.body)
    : modalContent;
}
