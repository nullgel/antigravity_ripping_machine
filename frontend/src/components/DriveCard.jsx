import React, { useState, useEffect, useRef } from 'react';
import { Disc, Play, Loader2, HardDrive, RotateCcw, CheckCircle, CheckCircle2, AlertCircle, Tv, ChevronRight, ListChecks } from 'lucide-react';
import OpticalDiscIcon, { EmptyDiscIcon, EjectedTrayIcon, DiscErrorIcon, AlreadyRippedDiscIcon, NoDriveIcon } from './icons/OpticalDiscIcon';
import ProfileSelectModal from './ProfileSelectModal';
import DriveStatsModal from './DriveStatsModal';
import TitleSelectModal from './TitleSelectModal';
import { formatEta } from '../utils/formatters';

function EjectIcon({ className = "w-4 h-4" }) {
  return (
    <svg viewBox="0 0 24 24" fill="currentColor" className={className}>
      <polygon points="12 4 4 14 20 14" />
      <rect x="4" y="17" width="16" height="3" rx="1" />
    </svg>
  );
}

function RetractIcon({ className = "w-4 h-4" }) {
  return (
    <svg viewBox="0 0 24 24" fill="currentColor" className={className}>
      <polygon points="12 14 4 4 20 4" />
      <rect x="4" y="17" width="16" height="3" rx="1" />
    </svg>
  );
}

function formatEtaTime(sec) {
  return formatEta(sec);
}

function getProfileBadgeInfo(profileId) {
  if (!profileId) return null;
  switch (profileId) {
    case 'dvd_animation':
      return {
        label: 'Animation (CPU)',
        classes: 'bg-purple-500/15 text-purple-300 border-purple-500/30',
        title: 'Auto Profile: DVD Animation (CPU x265, IVTC detelecine, tune animation)'
      };
    case 'dvd_live_action':
      return {
        label: 'Live Action (CPU)',
        classes: 'bg-purple-500/15 text-purple-300 border-purple-500/30',
        title: 'Auto Profile: DVD Live Action (CPU x265, IVTC detelecine)'
      };
    case 'bluray_animation':
      return {
        label: 'Animation (GPU)',
        classes: 'bg-blue-500/15 text-blue-300 border-blue-500/30',
        title: 'Auto Profile: Blu-ray Animation & 3D CGI (10-bit NVIDIA NVENC CQ 20)'
      };
    case 'bluray_live_action':
      return {
        label: 'Live Action (GPU)',
        classes: 'bg-blue-500/15 text-blue-300 border-blue-500/30',
        title: 'Auto Profile: Blu-ray Live Action (NVIDIA NVENC)'
      };
    case 'bluray_archival':
      return {
        label: 'Archival (CPU)',
        classes: 'bg-blue-500/15 text-blue-300 border-blue-500/30',
        title: 'Profile: Blu-ray Archival (CPU x265)'
      };
    case 'uhd_4k':
      return {
        label: 'Remux Passthrough',
        classes: 'bg-sky-500/15 text-sky-300 border-sky-500/30',
        title: 'Auto Profile: 4K UHD Remux Passthrough (1:1 Lossless HDR/Atmos)'
      };
    case 'uhd_4k_compressed':
      return {
        label: 'Compressed (GPU)',
        classes: 'bg-sky-500/15 text-sky-300 border-sky-500/30',
        title: 'Profile: 4K UHD Compressed (NVIDIA NVENC 2160p)'
      };
    default:
      return {
        label: profileId,
        classes: profileId.startsWith('uhd') || profileId.startsWith('4k')
          ? 'bg-sky-500/15 text-sky-300 border-sky-500/30'
          : profileId.startsWith('bluray') || profileId.startsWith('bd')
          ? 'bg-blue-500/15 text-blue-300 border-blue-500/30'
          : 'bg-purple-500/15 text-purple-300 border-purple-500/30',
        title: `Quality Profile: ${profileId}`
      };
  }
}

export default function DriveCard({ drive, driveStatus, activeJob, latestJob, onEject, onClose, onStartRip, onRetry, onIgnore, onAllowSeriesRerip, isCompleted = false, isAborted = false }) {
  // Support both single-drive driveStatus and multi-drive drive object
  const currentDrive = drive || driveStatus || { state: 'empty', device_path: '/dev/sr0' };
  const [isProfileModalOpen, setIsProfileModalOpen] = useState(false);
  const [isStatsModalOpen, setIsStatsModalOpen] = useState(false);
  const [isTitleModalOpen, setIsTitleModalOpen] = useState(false);
  const [isEditingLabel, setIsEditingLabel] = useState(false);
  const [labelInput, setLabelInput] = useState(currentDrive.tray_label || '');
  const [isSavingLabel, setIsSavingLabel] = useState(false);

  useEffect(() => {
    if (!isEditingLabel) {
      setLabelInput(currentDrive.tray_label || '');
    }
  }, [currentDrive.tray_label, isEditingLabel]);

  const handleSaveLabel = async () => {
    const trimmed = (labelInput || '').trim().slice(0, 2).toUpperCase();
    if (trimmed === (currentDrive.tray_label || '')) {
      setIsEditingLabel(false);
      return;
    }
    setIsSavingLabel(true);
    try {
      const res = await fetch('/api/drive/label', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          device_path: currentDrive.device_path,
          tray_label: trimmed
        })
      });
      if (!res.ok) {
        throw new Error('Failed to update drive label');
      }
    } catch (err) {
      console.error('Failed to update drive label:', err);
    } finally {
      setIsSavingLabel(false);
      setIsEditingLabel(false);
    }
  };

  const handleLabelKeyDown = (e) => {
    if (e.key === 'Enter') {
      e.preventDefault();
      handleSaveLabel();
    } else if (e.key === 'Escape') {
      e.preventDefault();
      setLabelInput(currentDrive.tray_label || '');
      setIsEditingLabel(false);
    }
  };
  
  // Match active job strictly to this specific drive's physical optical operation
  const isOpticalJob = activeJob && activeJob.stage !== 'transcoding' && (
    activeJob.stage === 'ripping' ||
    (currentDrive.state === 'busy' && activeJob.status === 'ripping')
  );
  const isThisDriveActive = Boolean(
    activeJob && isOpticalJob && (
      (activeJob.optical_device && activeJob.optical_device === currentDrive.device_path) ||
      (currentDrive.active_job_id && (activeJob.job_id === currentDrive.active_job_id || activeJob.id === currentDrive.active_job_id))
    )
  );
  const isJobActive = isThisDriveActive && activeJob.status !== 'completed' && activeJob.status !== 'failed';
  const isBusy = (isJobActive || (currentDrive.state === 'busy' && !currentDrive.last_error)) && currentDrive.state !== 'tray_open';
  const isEjected = currentDrive.state === 'tray_open';
  const isNoDrive = currentDrive.state === 'no_drive';
  const hasDisc = (currentDrive.state === 'disc_detected' || isBusy) && !isEjected && currentDrive.state !== 'empty' && !isNoDrive;
  const isAlreadyRipped = Boolean(
    hasDisc &&
    currentDrive.already_ripped &&
    currentDrive.disc_label &&
    currentDrive.state === 'disc_detected' &&
    !isBusy
  );
  const hasFailedJob = Boolean(
    latestJob &&
    latestJob.status === 'failed' &&
    (!latestJob.disc_label || !currentDrive.disc_label || latestJob.disc_label === currentDrive.disc_label) &&
    !isBusy
  );
  const hasError = Boolean(!isJobActive && (hasDisc ? (currentDrive.last_error || hasFailedJob) : Boolean(currentDrive.last_error)));
  const errorMessage = hasError ? (currentDrive.last_error || (hasFailedJob ? (latestJob.error_message || 'Rip operation failed.') : null)) : null;

  // Disc format classification for cohesive color language (4K: Amber, Blu-ray: Blue, DVD: Purple)
  const discTypeRaw = hasDisc
    ? (((currentDrive.disc_type || '') + ' ' + (activeJob?.disc_type || '') + ' ' + (currentDrive.active_profile || '') + ' ' + (currentDrive.disc_label || '')).toUpperCase())
    : '';
  const is4K = Boolean(hasDisc && (discTypeRaw.includes('4K') || discTypeRaw.includes('UHD') || currentDrive.disc_type === '4K'));
  const isBd = Boolean(hasDisc && !is4K && (discTypeRaw.includes('BD') || discTypeRaw.includes('BLURAY') || discTypeRaw.includes('BLU-RAY')));
  const isDvd = Boolean(hasDisc && !is4K && !isBd && (discTypeRaw.includes('DVD') || currentDrive.disc_type === 'DVD'));

  // Active ripping status and real-time optical read speed telemetry
  const isRipping = isBusy && (activeJob?.stage === 'ripping' || activeJob?.status === 'ripping' || currentDrive.state === 'busy');
  const readSpeedMultiplier = activeJob?.read_speed_multiplier ?? currentDrive?.read_speed_multiplier;
  const readSpeedMb = activeJob?.read_speed_mb ?? currentDrive?.read_speed_mb;

  let readSpeedDisplay = null;
  let effectiveSpeedX = null;
  if (isRipping) {
    if (typeof readSpeedMultiplier === 'number' && readSpeedMultiplier > 0) {
      effectiveSpeedX = readSpeedMultiplier;
    } else if (typeof readSpeedMb === 'number' && readSpeedMb > 0) {
      effectiveSpeedX = readSpeedMb / (is4K || isBd ? 4.5 : 1.385);
    }

    if (typeof readSpeedMultiplier === 'number' && readSpeedMultiplier > 0 && typeof readSpeedMb === 'number' && readSpeedMb > 0) {
      readSpeedDisplay = `${readSpeedMultiplier.toFixed(1)}x (${readSpeedMb.toFixed(1)} MB/s)`;
    } else if (typeof readSpeedMultiplier === 'number' && readSpeedMultiplier > 0) {
      readSpeedDisplay = `${readSpeedMultiplier.toFixed(1)}x`;
    } else if (typeof readSpeedMb === 'number' && readSpeedMb > 0) {
      readSpeedDisplay = `${readSpeedMb.toFixed(1)} MB/s`;
    }
  }

  const hasRealProgress = Boolean(activeJob && typeof activeJob.progress === 'number' && activeJob.progress > 0);
  const isHandbrakeRip = Boolean(activeJob?.operation && /handbrake/i.test(activeJob.operation));
  const showDiscScanAnimation = isBusy && !effectiveSpeedX && !hasRealProgress && !isHandbrakeRip;

  // Auto-detect 3-second completion or abort state when rip finishes or disc is ejected
  const [justCompleted, setJustCompleted] = useState(false);
  const [justAborted, setJustAborted] = useState(false);
  const [isFlashing, setIsFlashing] = useState(false);
  const prevBusyRef = useRef(false);
  const prevCompletedRef = useRef(false);
  const timeoutRef = useRef(null);
  const abortTimeoutRef = useRef(null);
  const flashTimerRef = useRef(null);

  useEffect(() => {
    // Disc eject transition: determine if this was a completed rip vs an aborted/early eject
    if (prevBusyRef.current && !isBusy && currentDrive.state === 'tray_open' && !hasError) {
      if (isCompleted) {
        setJustCompleted(true);
        if (timeoutRef.current) clearTimeout(timeoutRef.current);
        timeoutRef.current = setTimeout(() => {
          setJustCompleted(false);
        }, 3000);
      } else {
        setJustAborted(true);
        if (abortTimeoutRef.current) clearTimeout(abortTimeoutRef.current);
        abortTimeoutRef.current = setTimeout(() => {
          setJustAborted(false);
        }, 3000);
      }
    } else if (isBusy && (justCompleted || justAborted)) {
      setJustCompleted(false);
      setJustAborted(false);
      if (timeoutRef.current) clearTimeout(timeoutRef.current);
      if (abortTimeoutRef.current) clearTimeout(abortTimeoutRef.current);
    }
    prevBusyRef.current = isBusy;
  }, [isBusy, currentDrive.state, hasError, justCompleted, justAborted, isCompleted]);

  useEffect(() => {
    return () => {
      if (timeoutRef.current) clearTimeout(timeoutRef.current);
      if (abortTimeoutRef.current) clearTimeout(abortTimeoutRef.current);
      if (flashTimerRef.current) clearTimeout(flashTimerRef.current);
    };
  }, []);

  // Completion state must NEVER show while the drive or job is actively busy/ripping
  const showCompleted = !isBusy && Boolean(isCompleted || justCompleted);
  const showAborted = !isBusy && !showCompleted && Boolean(isAborted || justAborted);

  // Model hover text with firmware revision and serial number on second line if available
  const getModelTooltip = (extraInfo = null) => {
    const line1 = [currentDrive.model || 'Optical Drive', extraInfo].filter(Boolean).join(' • ');
    const line2 = [
      currentDrive.firmware_revision ? `FW: ${currentDrive.firmware_revision}` : null,
      currentDrive.serial_number ? `Serial: ${currentDrive.serial_number}` : null
    ].filter(Boolean).join(' • ');
    return [line1, line2].filter(Boolean).join('\n');
  };

  // Trigger 1-second white flash whenever showCompleted transitions to true
  useEffect(() => {
    if (showCompleted && !prevCompletedRef.current) {
      setIsFlashing(true);
      if (flashTimerRef.current) clearTimeout(flashTimerRef.current);
      flashTimerRef.current = setTimeout(() => {
        setIsFlashing(false);
      }, 1000);
    } else if (!showCompleted && isFlashing) {
      setIsFlashing(false);
      if (flashTimerRef.current) clearTimeout(flashTimerRef.current);
    }
    prevCompletedRef.current = showCompleted;
  }, [showCompleted, isFlashing]);

  const getStateBadge = () => {
    if (showCompleted) {
      return (
        <span className="px-2.5 py-0.5 text-[11px] font-mono font-semibold rounded-full bg-white/15 text-white border border-white/40 flex items-center gap-1 shadow-sm shadow-white/20 animate-pulse">
          <CheckCircle2 className="w-3.5 h-3.5 text-white" />
          Completed!
        </span>
      );
    }

    if (showAborted) {
      return (
        <span className="px-2.5 py-0.5 text-[11px] font-mono font-semibold rounded-full bg-amber-500/15 text-amber-300 border border-amber-500/30 flex items-center gap-1 shadow-sm shadow-amber-500/10 animate-pulse">
          <AlertCircle className="w-3.5 h-3.5 text-amber-400" />
          Rip Aborted
        </span>
      );
    }

    if (isBusy || hasError || isAlreadyRipped) {
      return null;
    }

    switch (currentDrive.state) {
      case 'disc_detected':
      case 'busy':
        return null;
      case 'tray_open':
        return (
          <span className="px-2.5 py-0.5 text-[11px] font-mono font-semibold rounded-full bg-orange-500/15 text-orange-400 border border-orange-500/30 shadow-sm">
            Tray Open
          </span>
        );
      case 'empty':
        return (
          <span className="px-2.5 py-0.5 text-[11px] font-mono font-semibold rounded-full bg-slate-800/90 text-slate-400 border border-slate-700/80 shadow-sm">
            Empty
          </span>
        );
      default:
        return (
          <span className="px-2.5 py-0.5 text-[11px] font-mono font-semibold rounded-full bg-rose-500/15 text-rose-300 border border-rose-500/30 shadow-sm">
            Offline
          </span>
        );
    }
  };

  const getTrayBadge = () => {
    if (isEditingLabel) {
      return (
        <input
          autoFocus
          maxLength={2}
          value={labelInput}
          onChange={(e) => setLabelInput(e.target.value.toUpperCase())}
          onBlur={handleSaveLabel}
          onKeyDown={handleLabelKeyDown}
          disabled={isSavingLabel}
          className="w-[46px] h-[24px] text-center font-mono font-extrabold text-sm uppercase rounded-md border border-sky-400 bg-slate-950 text-white outline-none ring-1 ring-sky-400 shadow-inner px-0 py-0 shrink-0 select-all"
          placeholder="--"
        />
      );
    }

    const displayLabel = currentDrive.tray_label || '--';
    const hasCustomLabel = Boolean(currentDrive.tray_label);

    return (
      <button
        type="button"
        onClick={(e) => {
          e.stopPropagation();
          setLabelInput(currentDrive.tray_label || '');
          setIsEditingLabel(true);
        }}
        className={`w-[46px] inline-flex items-center justify-center py-1 rounded-md text-sm font-bold border transition-all duration-150 shrink-0 cursor-pointer group ${
          hasCustomLabel
            ? 'border-slate-700/80 bg-slate-950 text-white tracking-wider shadow-sm hover:border-sky-500/80 hover:bg-slate-900'
            : 'border-dashed border-slate-700 bg-slate-950/60 text-slate-500 hover:text-slate-200 hover:border-slate-500'
        }`}
        title={hasCustomLabel ? `Drive ${currentDrive.tray_label} (${currentDrive.device_path}) • Click to edit label` : `Assign drive label (${currentDrive.device_path})`}
      >
        <span className="font-mono font-extrabold leading-none">{displayLabel}</span>
      </button>
    );
  };

  return (
    <div className={`bg-surface-900 border rounded-xl p-4 sm:p-5 shadow-lg relative flex flex-col justify-between transition-all duration-300 overflow-hidden ${
      isFlashing
        ? 'animate-card-flash-glow'
        : showCompleted
        ? 'border-white/80 bg-surface-900/95 ring-2 ring-white/30 shadow-lg shadow-white/15'
        : showAborted
        ? 'border-amber-500/50 bg-surface-900/95 ring-1 ring-amber-500/30 shadow-lg shadow-amber-950/20'
        : hasError
        ? 'border-rose-500/40 ring-1 ring-rose-500/25 bg-surface-900/95 shadow-lg shadow-rose-950/30'
        : isBusy
        ? (is4K
            ? 'border-sky-500/50 ring-1 ring-sky-500/30 bg-surface-950/90 shadow-lg shadow-sky-950/40'
            : isBd
            ? 'border-blue-500/50 ring-1 ring-blue-500/30 bg-surface-950/90 shadow-lg shadow-blue-950/40'
            : isDvd
            ? 'border-purple-500/50 ring-1 ring-purple-500/30 bg-surface-950/90 shadow-lg shadow-purple-950/40'
            : 'border-brown-500/50 ring-1 ring-brown-500/30 bg-surface-950/90 shadow-lg shadow-brown-950/40')
        : hasDisc
        ? (is4K
            ? 'border-sky-500/40 ring-1 ring-sky-500/20 bg-surface-900/90 shadow-md shadow-sky-950/20'
            : isBd
            ? 'border-blue-500/40 ring-1 ring-blue-500/20 bg-surface-900/90 shadow-md shadow-blue-950/20'
            : isDvd
            ? 'border-purple-500/40 ring-1 ring-purple-500/20 bg-surface-900/90 shadow-md shadow-purple-950/20'
            : 'border-brand-500/40 bg-surface-900/90 shadow-brand-500/5')
        : 'border-slate-800 hover:border-slate-700/80'
    }`}>
      {/* 1-second Eye-Catching White Flash Overlay */}
      {isFlashing && (
        <div
          className="absolute inset-0 rounded-xl bg-white pointer-events-none z-30 animate-card-flash"
          aria-hidden="true"
        />
      )}
      <div>
        {/* Top Meta Strip: Physical Bay Identity, Device & Controls */}
        <div className="flex items-center justify-between gap-2 pb-2.5 mb-3 border-b border-slate-800/80">
          <div className="flex items-center space-x-2 min-w-0">
            {getTrayBadge()}
            <span className="text-xs font-mono font-medium text-slate-400 truncate">
              {currentDrive.device_path}
            </span>
            {(() => {
              const effectiveProfile = currentDrive.active_profile || (isThisDriveActive ? activeJob?.active_profile : null);
              const badge = effectiveProfile && hasDisc ? getProfileBadgeInfo(effectiveProfile) : null;
              if (!badge) {
                if (!hasDisc) return null;
                const fallbackType = currentDrive.disc_type || activeJob?.disc_type || (is4K ? '4K' : isBd ? 'BD' : isDvd ? 'DVD' : 'Disc');
                const fallbackClasses = is4K
                  ? 'bg-sky-500/15 text-sky-300 border-sky-500/30 hover:bg-sky-500/25'
                  : isBd
                  ? 'bg-blue-500/15 text-blue-300 border-blue-500/30 hover:bg-blue-500/25'
                  : isDvd
                  ? 'bg-purple-500/15 text-purple-300 border-purple-500/30 hover:bg-purple-500/25'
                  : 'bg-slate-800/90 text-slate-300 border-slate-700/80 hover:bg-slate-700/80';
                return (
                  <button
                    type="button"
                    onClick={(e) => {
                      e.stopPropagation();
                      setIsProfileModalOpen(true);
                    }}
                    className={`inline-flex items-center gap-1 px-2.5 py-0.5 rounded-full text-[11px] font-mono font-semibold shrink-0 border shadow-sm cursor-pointer transition hover:brightness-125 active:brightness-95 ${fallbackClasses}`}
                    title="Choose transcoding quality profile for this disc"
                    aria-label="Choose transcoding quality profile for this disc"
                  >
                    <span>{fallbackType}</span>
                    <ChevronRight className="w-3 h-3 stroke-[2.5] opacity-80" />
                  </button>
                );
              }
              const isOverridden = Boolean(currentDrive.profile_override && currentDrive.profile_override !== 'auto');
              const isConfirmed = isOverridden || currentDrive.profile_confirmed !== false;
              const isPendingAuto = !isConfirmed && !isOverridden && !is4K;
              const discTypeLabel = is4K ? '4K UHD' : isBd ? 'Blu-ray' : isDvd ? 'DVD' : 'Optical Disc';
              return (
                <div className="inline-flex items-stretch -space-x-px rounded-full shrink-0 shadow-sm">
                  <span
                    className={`px-2.5 py-0.5 rounded-l-full text-[11px] font-mono font-semibold border border-r-0 flex items-center ${badge.classes}`}
                    title={
                      isOverridden
                        ? `Manual Override: ${badge.title}`
                        : isPendingAuto
                        ? `${discTypeLabel} • Profile will be auto-detected visually via AI right after ripping • Click to override manually`
                        : badge.title
                    }
                  >
                    {isPendingAuto ? 'Auto (Pending AI)' : badge.label}
                  </span>
                  <button
                    type="button"
                    onClick={(e) => {
                      e.stopPropagation();
                      setIsProfileModalOpen(true);
                    }}
                    className={`px-2 rounded-r-full text-[11px] font-mono font-semibold border hover:brightness-125 active:brightness-95 transition flex items-center justify-center cursor-pointer self-stretch ${badge.classes}`}
                    title={
                      isPendingAuto
                        ? `${discTypeLabel} • Profile will be auto-detected visually via AI right after ripping • Click to choose manually`
                        : 'Change transcoding quality profile for this disc'
                    }
                    aria-label={
                      isPendingAuto
                        ? `${discTypeLabel} auto profile pending AI visual triage. Click to override manually`
                        : 'Change transcoding quality profile'
                    }
                  >
                    <ChevronRight className="w-3 h-3 stroke-[2.5]" />
                  </button>
                </div>
              );
            })()}
          </div>

          <div className="flex items-center space-x-2 shrink-0">
            {getStateBadge()}

            {/* Quick Action Buttons */}
            <div className="flex items-center space-x-1.5">
              {hasError && (
                <button
                  onClick={() => onRetry && onRetry(currentDrive.device_path)}
                  className="flex items-center space-x-1 px-2.5 py-1 text-xs font-semibold rounded-lg bg-rose-600 hover:bg-rose-500 text-white transition shadow-sm shadow-rose-500/20"
                  title={
                    currentDrive.retry_selected_titles?.length
                      ? `Retract tray and retry ripping selected title(s): #${currentDrive.retry_selected_titles.join(', #')}`
                      : 'Retract tray and retry ripping this disc'
                  }
                >
                  <RotateCcw className="w-3.5 h-3.5" />
                  <span>Retry</span>
                </button>
              )}

              {currentDrive.state === 'disc_detected' && !isBusy && !currentDrive.already_ripped && !hasError && (
                <>
                  <button
                    type="button"
                    onClick={() => setIsTitleModalOpen(true)}
                    className="flex items-center space-x-1 px-2.5 py-1 text-xs font-medium rounded-lg bg-surface-950 hover:bg-slate-800 text-slate-200 border border-slate-700/80 transition"
                    title="Scan and choose specific titles to rip"
                  >
                    <ListChecks className="w-3.5 h-3.5" />
                    <span>Titles</span>
                  </button>
                  <button
                    onClick={() => onStartRip && onStartRip(currentDrive.device_path)}
                    className={`flex items-center space-x-1 px-2.5 py-1 text-xs font-semibold rounded-lg text-white transition shadow-sm ${
                      is4K
                        ? 'bg-sky-600 hover:bg-sky-500 shadow-sky-500/20'
                        : isBd
                        ? 'bg-blue-600 hover:bg-blue-500 shadow-blue-500/20'
                        : isDvd
                        ? 'bg-purple-600 hover:bg-purple-500 shadow-purple-500/20'
                        : 'bg-brand-600 hover:bg-brand-500 shadow-brand-500/20'
                    }`}
                    title="Start ripping this disc"
                  >
                    <Play className="w-3.5 h-3.5 fill-current" />
                    <span>Rip</span>
                  </button>
                </>
              )}

              {currentDrive.state === 'tray_open' ? (
                currentDrive.can_close_tray !== false ? (
                  <button
                    onClick={() => onClose && onClose(currentDrive.device_path)}
                    className="flex items-center space-x-1 px-2.5 py-1 text-xs font-medium rounded-lg bg-surface-950 hover:bg-slate-800 text-white border border-slate-700/80 transition"
                    title="Retract / Close optical tray"
                  >
                    <RetractIcon className="w-3.5 h-3.5" />
                    <span>Close</span>
                  </button>
                ) : (
                  <button
                    disabled
                    className="flex items-center space-x-1 px-2.5 py-1 text-xs font-medium rounded-lg bg-slate-800 text-slate-500 border border-slate-700/60 cursor-not-allowed opacity-60"
                    title="Manual close required (portable/clamshell drive)"
                  >
                    <EjectIcon className="w-3.5 h-3.5" />
                    <span>Open</span>
                  </button>
                )
              ) : (
                <button
                  onClick={() => onEject && onEject(currentDrive.device_path)}
                  className="flex items-center space-x-1 px-2.5 py-1 text-xs font-medium rounded-lg bg-surface-950 hover:bg-slate-800 text-white border border-slate-700/80 transition"
                  title="Eject optical tray"
                >
                  <EjectIcon className="w-3.5 h-3.5" />
                  <span>Eject</span>
                </button>
              )}
            </div>
          </div>
        </div>

        {/* Main Disc / Drive Hero Body */}
        <div className="flex items-center space-x-3.5 min-w-0">
          <button
            type="button"
            onClick={() => setIsStatsModalOpen(true)}
            title="Click to view drive statistics & rip history"
            aria-label={`View statistics for drive ${currentDrive.tray_label || currentDrive.device_path}`}
            className={`w-[46px] h-[46px] relative overflow-hidden flex items-center justify-center rounded-xl shrink-0 cursor-pointer transition-all duration-200 group hover:brightness-125 hover:border-slate-400 hover:scale-105 active:scale-95 focus:outline-none focus:ring-2 focus:ring-sky-500/50 shadow-sm ${
            showCompleted
              ? 'bg-white/15 text-white border border-white/40 shadow-md shadow-white/20'
              : showAborted
              ? 'bg-amber-500/15 text-amber-400 border border-amber-500/30 shadow-sm shadow-amber-500/10'
              : hasError
              ? 'bg-rose-600/20 text-rose-400 border border-rose-500/30'
              : hasDisc
              ? (is4K
                  ? 'bg-gradient-to-br from-sky-500/20 to-cyan-500/20 text-sky-400 border border-sky-500/30 shadow-md shadow-sky-500/10'
                  : isBd
                  ? 'bg-gradient-to-br from-blue-600/20 to-indigo-600/20 text-blue-400 border border-blue-500/30 shadow-md shadow-blue-500/10'
                  : isDvd
                  ? 'bg-gradient-to-br from-purple-600/20 to-fuchsia-600/20 text-purple-400 border border-purple-500/30 shadow-md shadow-purple-500/10'
                  : 'bg-gradient-to-br from-slate-700/20 to-slate-800/20 text-slate-300 border border-slate-700')
              : isNoDrive
              ? 'bg-surface-950 text-slate-600 border border-slate-800/60'
              : 'bg-surface-950 text-slate-500 border border-slate-800'
          }`}>
            {showCompleted ? (
              <CheckCircle2 className="w-6 h-6 text-white animate-pulse" />
            ) : showAborted ? (
              <EjectedTrayIcon className="w-6 h-6 text-amber-400" />
            ) : hasError ? (
              <DiscErrorIcon className="w-6 h-6" />
            ) : isEjected ? (
              <EjectedTrayIcon className="w-6 h-6" />
            ) : isNoDrive ? (
              <NoDriveIcon className="w-6 h-6" />
            ) : isAlreadyRipped ? (
              <AlreadyRippedDiscIcon className="w-6 h-6" />
            ) : !hasDisc ? (
              <EmptyDiscIcon className="w-6 h-6" />
            ) : (
              <>
                <OpticalDiscIcon
                  className="w-6 h-6"
                  isSpinning={isBusy}
                  speedMultiplier={effectiveSpeedX || 2.0}
                />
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
            )}
          </button>

          <div className="min-w-0 flex-1">
            {showCompleted ? (
              <>
                <h3 className="text-sm sm:text-base font-bold text-white tracking-wide truncate">
                  Completed!
                </h3>
                <p className="text-xs text-slate-400 truncate mt-0.5 font-sans">
                  Disc read finished • Tray ejected
                </p>
              </>
            ) : showAborted ? (
              <>
                <h3 className="text-sm sm:text-base font-bold text-amber-300 tracking-wide truncate">
                  Rip Aborted
                </h3>
                <p className="text-xs text-slate-400 truncate mt-0.5 font-sans">
                  Disc ejected before completion • Tray open
                </p>
              </>
            ) : hasDisc ? (
              <>
                {(() => {
                  const displayDiscLabel = currentDrive.disc_label || (isThisDriveActive ? activeJob?.disc_label : null) || 'Inserted Optical Disc';
                  return (
                    <h3 className="text-sm sm:text-base font-bold text-white tracking-wide truncate" title={displayDiscLabel}>
                      {displayDiscLabel}
                    </h3>
                  );
                })()}
                <p
                  className="text-xs text-slate-400 truncate mt-0.5 font-sans"
                  title={getModelTooltip()}
                >
                  {currentDrive.model || 'Optical Drive'}
                </p>
              </>
            ) : currentDrive.state === 'tray_open' ? (
              <>
                <h3 className="text-sm font-semibold text-white tracking-wide truncate">
                  Drive Tray Open
                </h3>
                <p className="text-xs text-slate-500 truncate mt-0.5 font-sans" title={getModelTooltip()}>
                  {currentDrive.model || 'Optical Drive'}
                </p>
              </>
            ) : (
              <>
                <h3 className="text-sm font-semibold text-slate-300 tracking-wide truncate">
                  No Disc Inserted
                </h3>
                <p className="text-xs text-slate-500 truncate mt-0.5 font-sans" title={getModelTooltip()}>
                  {currentDrive.model || 'Optical Drive'}
                </p>
              </>
            )}
          </div>
        </div>
      </div>

      {hasError && errorMessage && (
        <div className="mt-4 pt-3.5 border-t border-slate-800">
          <div
            className="flex items-start gap-2 text-xs text-rose-400/95 font-sans leading-relaxed"
            title={`Rip Failed: ${errorMessage.replace(/^rip failed[:\s—-]*/i, '')}`}
          >
            <AlertCircle className="w-3.5 h-3.5 shrink-0 text-rose-400 mt-0.5" />
            <p className="line-clamp-3 break-words">
              <strong className="font-semibold text-rose-300">Rip Failed:</strong>{' '}
              {errorMessage.replace(/^rip failed[:\s—-]*/i, '')}
            </p>
          </div>
        </div>
      )}

      {currentDrive.already_ripped && !isBusy && (
        <div className="mt-3.5 pt-3 border-t border-slate-800">
          <div className={`p-3 rounded-lg text-xs border ${
            is4K
              ? 'bg-sky-950/40 border-sky-500/30'
              : isBd
              ? 'bg-blue-950/40 border-blue-500/30'
              : isDvd
              ? 'bg-purple-950/40 border-purple-500/30'
              : 'bg-slate-900/60 border-slate-700'
          }`}>
            <div className="flex items-center justify-between gap-2">
              <div className={`flex items-center gap-1.5 font-semibold ${
                is4K ? 'text-sky-300' : isBd ? 'text-blue-300' : isDvd ? 'text-purple-300' : 'text-slate-300'
              }`}>
                <CheckCircle className={`w-3.5 h-3.5 ${
                  is4K ? 'text-sky-400' : isBd ? 'text-blue-400' : isDvd ? 'text-purple-400' : 'text-slate-400'
                }`} />
                <span>Already Ripped</span>
              </div>
              {currentDrive.already_ripped_info?.finished_at && (
                <span className="text-[10px] text-slate-400 font-mono">
                  {new Date(currentDrive.already_ripped_info.finished_at).toLocaleDateString()}
                </span>
              )}
            </div>
            <p className="mt-1 text-slate-300 text-[11px] leading-relaxed">
              {currentDrive.already_ripped_info?.canonical_show ? (
                <>
                  <strong className="text-white">{currentDrive.already_ripped_info.canonical_show}</strong>
                  {currentDrive.already_ripped_info.canonical_season ? ` (Season ${currentDrive.already_ripped_info.canonical_season})` : ''}
                  {' — '}{currentDrive.already_ripped_info.track_count || 0} track(s) in library.
                </>
              ) : (
                `${currentDrive.already_ripped_info?.track_count || 0} track(s) already in library.`
              )}
            </p>
            <div className="mt-2.5 flex items-center gap-2 flex-wrap">
              <button
                onClick={() => onStartRip && onStartRip(currentDrive.device_path, true)}
                className="h-8 flex items-center space-x-1.5 px-2.5 text-xs font-medium rounded-lg bg-black hover:bg-slate-900 text-white border border-slate-700 hover:border-slate-500 transition shadow-sm"
                title="Force re-rip this disc"
              >
                <RotateCcw className="w-3.5 h-3.5 text-slate-300" />
                <span>Re-rip</span>
              </button>
              <button
                type="button"
                onClick={() => setIsTitleModalOpen(true)}
                className="h-8 flex items-center space-x-1.5 px-2.5 text-xs font-medium rounded-lg bg-black hover:bg-slate-900 text-white border border-slate-700 hover:border-slate-500 transition shadow-sm"
                title="Choose specific titles or episodes to rip from this disc"
              >
                <ListChecks className="w-3.5 h-3.5 text-slate-300" />
                <span>Titles</span>
              </button>
              {currentDrive.already_ripped_info?.canonical_show && onAllowSeriesRerip && (
                <button
                  type="button"
                  onClick={() => onAllowSeriesRerip(currentDrive.already_ripped_info.canonical_show)}
                  className="h-8 flex items-center space-x-1.5 px-2.5 text-xs font-medium rounded-lg bg-black hover:bg-slate-900 text-white border border-slate-700 hover:border-slate-500 transition shadow-sm"
                  title={`Allow re-ripping for all "${currentDrive.already_ripped_info.canonical_show}" discs`}
                >
                  <Tv className="w-3.5 h-3.5 text-slate-300" />
                  <span>Allow Series: {currentDrive.already_ripped_info.canonical_show}</span>
                </button>
              )}
              <button
                onClick={() => onIgnore && onIgnore(currentDrive.device_path)}
                className="h-8 flex items-center px-2.5 text-xs font-medium rounded-lg text-slate-400 hover:text-slate-200 hover:bg-slate-800/60 transition"
                title="Dismiss warning and leave disc in drive"
              >
                Ignore
              </button>
            </div>
          </div>
        </div>
      )}

      {isBusy && (
        <div className="mt-4 pt-4 border-t border-slate-800">
          <div className="flex justify-between items-center text-xs text-slate-400 mb-1.5 gap-2">
            <span className="truncate">
              <span className="font-medium text-slate-300">
                {(() => {
                  const opText = activeJob?.operation || (isRipping ? (hasRealProgress ? `Ripping ${currentDrive.disc_label || 'disc'}` : 'Opening disc & reading TOC...') : activeJob?.stage) || (currentDrive.disc_label ? `Processing ${currentDrive.disc_label}` : 'Processing disc...');
                  return opText ? opText.charAt(0).toUpperCase() + opText.slice(1) : opText;
                })()}
              </span>
              {isRipping && readSpeedDisplay && (
                <span
                  className="ml-2 font-mono text-[11px] font-normal text-slate-400"
                  title={`Optical Read Speed: ${readSpeedDisplay}`}
                >
                  • {readSpeedDisplay}
                </span>
              )}
            </span>
            <span className={`font-mono font-bold shrink-0 ${
              is4K ? 'text-sky-400' : isBd ? 'text-blue-400' : isDvd ? 'text-purple-400' : 'text-brown-400'
            }`}>
              {hasRealProgress
                ? `${Math.round(activeJob.progress)}%`
                : (isRipping ? 'Scanning' : 'Active')}
            </span>
          </div>

          <div className="w-full bg-slate-800 rounded-full h-2 overflow-hidden relative">
            <div
              className={`h-full rounded-full transition-all duration-300 ease-out shadow-sm ${
                is4K
                  ? 'bg-gradient-to-r from-sky-500 via-cyan-400 to-sky-300 shadow-sky-500/50'
                  : isBd
                  ? 'bg-gradient-to-r from-blue-600 via-indigo-500 to-cyan-400 shadow-blue-500/50'
                  : isDvd
                  ? 'bg-gradient-to-r from-purple-600 via-fuchsia-500 to-pink-400 shadow-purple-500/50'
                  : 'bg-gradient-to-r from-brown-700 via-brown-600 to-brown-400 shadow-brown-500/50'
              } ${!hasRealProgress ? 'w-full animate-pulse opacity-80' : ''}`}
              style={{ width: hasRealProgress ? `${Math.min(100, Math.max(1, activeJob.progress))}%` : '100%' }}
            />
          </div>

          <div className="flex justify-between items-center text-[11px] text-slate-500 mt-1.5 font-mono">
            <span>
              {activeJob?.track_index && activeJob?.total_tracks
                ? `Track ${activeJob.track_index}/${activeJob.total_tracks}${activeJob.fps && !isRipping ? ` • ${activeJob.fps} fps` : ''}`
                : (isRipping
                    ? (!hasRealProgress
                        ? 'Analyzing disc structure & titles...'
                        : 'Reading optical disc sectors...')
                    : (activeJob?.fps ? `${activeJob.fps} fps` : 'Processing...'))}
            </span>
            <span>{formatEtaTime(activeJob?.eta !== undefined ? activeJob?.eta : activeJob?.eta_seconds)}</span>
          </div>
        </div>
      )}
      {isProfileModalOpen && (
        <ProfileSelectModal
          isOpen={isProfileModalOpen}
          onClose={() => setIsProfileModalOpen(false)}
          drive={currentDrive}
        />
      )}
      {isStatsModalOpen && (
        <DriveStatsModal
          isOpen={isStatsModalOpen}
          onClose={() => setIsStatsModalOpen(false)}
          drive={currentDrive}
          activeJob={activeJob}
        />
      )}
      {isTitleModalOpen && (
        <TitleSelectModal
          isOpen={isTitleModalOpen}
          onClose={() => setIsTitleModalOpen(false)}
          drive={currentDrive}
          onStartSelectedRip={onStartRip}
        />
      )}
    </div>
  );
}
