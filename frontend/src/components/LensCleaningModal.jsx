import React, { useState, useEffect } from 'react';
import {
  X, Disc, CheckCircle, AlertCircle, Loader2,
  HardDrive, Info, Check
} from 'lucide-react';
import LensCleaningDiscIcon from './icons/LensCleaningDiscIcon';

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

export default function LensCleaningModal({
  isOpen,
  onClose,
  drives = [],
  cleaningStatus = {},
  onCleanDrive,
  onEjectDrive,
  onCloseTray,
  onRefreshDrives
}) {
  const [localCleaningStatus, setLocalCleaningStatus] = useState(cleaningStatus);
  const [activeCleanDev, setActiveCleanDev] = useState(null);
  const [errorDev, setErrorDev] = useState({});

  useEffect(() => {
    setLocalCleaningStatus(cleaningStatus);
  }, [cleaningStatus]);

  useEffect(() => {
    if (!isOpen) return;

    // Fetch latest cleaning status on modal open
    const fetchStatus = async () => {
      try {
        const res = await fetch('/api/drive/cleaning-status');
        if (res.ok) {
          const data = await res.json();
          setLocalCleaningStatus(prev => ({ ...prev, ...data }));
        }
      } catch (err) {
        console.error('Failed to load cleaning status:', err);
      }
    };

    fetchStatus();
    const interval = setInterval(fetchStatus, 2000);
    return () => clearInterval(interval);
  }, [isOpen]);

  if (!isOpen) return null;

  const handleStartClean = async (dev) => {
    setActiveCleanDev(dev);
    setErrorDev(prev => ({ ...prev, [dev]: null }));
    try {
      if (onCleanDrive) {
        await onCleanDrive(dev);
      } else {
        const res = await fetch('/api/drive/clean', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ device_path: dev })
        });
        if (!res.ok) {
          const errData = await res.json();
          throw new Error(errData.detail || 'Failed to start cleaning routine.');
        }
      }
    } catch (err) {
      console.error(`Clean failed on ${dev}:`, err);
      setErrorDev(prev => ({ ...prev, [dev]: err.message }));
    } finally {
      setActiveCleanDev(null);
      if (onRefreshDrives) onRefreshDrives();
    }
  };

  const getTrayBadge = (d) => {
    if (!d.tray_label) return null;
    return (
      <span
        className="inline-flex items-center px-2.5 py-1 rounded-md text-sm font-bold border border-slate-700/80 bg-slate-950 text-white tracking-wider shadow-sm flex-shrink-0"
        title={`Drive ${d.tray_label} (${d.device_path})`}
      >
        <span className="font-mono font-extrabold leading-none">{d.tray_label}</span>
      </span>
    );
  };

  const sortedDrives = [...drives].sort((a, b) => {
    const slotA = a.tower_slot !== undefined && a.tower_slot !== null ? a.tower_slot : 999;
    const slotB = b.tower_slot !== undefined && b.tower_slot !== null ? b.tower_slot : 999;
    if (slotA !== slotB) return slotA - slotB;
    return (a.device_path || '').localeCompare(b.device_path || '');
  });

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-slate-950/80 backdrop-blur-md animate-in fade-in duration-200">
      <div className="relative w-full max-w-3xl bg-slate-900 border border-slate-800 rounded-2xl shadow-2xl overflow-hidden flex flex-col max-h-[90vh]">
        {/* Header */}
        <div className="flex items-center justify-between px-6 py-4 border-b border-slate-800/80 bg-slate-900/60">
          <div className="flex items-center space-x-3">
            <div className="p-2.5 rounded-xl bg-amber-500/10 border border-amber-500/20 text-amber-400 shrink-0">
              <LensCleaningDiscIcon className="w-5 h-5" />
            </div>
            <div>
              <h2 className="text-lg font-bold text-white tracking-wide flex items-center gap-2">
                Optical Lens Cleaning Routine
              </h2>
              <p className="text-xs text-slate-400">
                Execute physical brush sweeping and radial oscillation cycles to restore optical pickup tracking
              </p>
            </div>
          </div>
          <button
            onClick={onClose}
            className="p-2 text-slate-400 hover:text-white rounded-lg hover:bg-slate-800/80 transition"
          >
            <X className="w-5 h-5" />
          </button>
        </div>

        {/* Guidance Banner */}
        <div className="px-6 py-3 bg-amber-950/20 border-b border-amber-500/20 flex items-start space-x-3">
          <Info className="w-4 h-4 text-amber-400 flex-shrink-0 mt-0.5" />
          <div className="text-xs text-amber-300/90 leading-relaxed">
            <p className="font-semibold text-amber-200">How to clean drive optical pick-ups:</p>
            <p className="text-amber-300/80">
              Place your brush-based lens cleaning disc into any tray, push it closed, and click <span className="font-semibold text-amber-200">Clean Lens</span>. The routine sweeps the laser sled across the microscopic brushes (Tracks 1 & 2), performs radial seek oscillations, runs a high-speed spin pass, and automatically ejects the tray when complete.
            </p>
          </div>
        </div>

        {/* Drive List */}
        <div className="p-6 overflow-y-auto space-y-3 divide-y divide-slate-800/40">
          {sortedDrives.map((d) => {
            const dev = d.device_path;
            const cStatus = localCleaningStatus[dev] || {};
            const isCurrentlyCleaning = cStatus.status === 'running' || activeCleanDev === dev;
            const isCompleted = cStatus.status === 'completed';
            const isFailed = cStatus.status === 'failed' || Boolean(errorDev[dev]);
            const failureMsg = errorDev[dev] || cStatus.error || cStatus.message;
            const isRipping = d.state === 'busy' && !isCurrentlyCleaning;

            return (
              <div key={dev} className="pt-3 first:pt-0">
                <div className="flex items-center justify-between gap-4 p-3.5 rounded-xl bg-slate-800/40 border border-slate-700/40 hover:border-slate-600/50 transition">
                  {/* Left: Slot & Drive Info */}
                  <div className="flex items-center space-x-3 min-w-0">
                    {getTrayBadge(d)}
                    <div className="min-w-0">
                      <div className="flex items-center space-x-2">
                        <span
                          className="font-semibold text-sm text-slate-200 truncate cursor-help"
                          title={[d.model || 'Optical Drive', d.serial_number ? `Serial: ${d.serial_number}` : null].filter(Boolean).join('\n')}
                        >
                          {d.model || 'Optical Drive'}
                        </span>
                        <span className="font-mono text-xs text-slate-500">
                          {dev}
                        </span>
                      </div>
                      <div className="flex items-center space-x-2 mt-0.5">
                        <span className="text-xs text-slate-400 capitalize">
                          Status: <span className="text-slate-300 font-medium">{d.state.replace('_', ' ')}</span>
                        </span>
                        {d.disc_label && (
                          <>
                            <span className="text-slate-600">•</span>
                            <span className="text-xs text-amber-400/90 font-mono truncate max-w-[200px]" title={d.disc_label}>
                              {d.disc_label}
                            </span>
                          </>
                        )}
                      </div>
                    </div>
                  </div>

                  {/* Right: Actions & State */}
                  <div className="flex items-center space-x-2 flex-shrink-0">
                    {isCompleted && !isCurrentlyCleaning && (
                      <span className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg text-xs font-semibold bg-emerald-500/10 text-emerald-400 border border-emerald-500/20">
                        <Check className="w-3.5 h-3.5" />
                        Cleaned
                      </span>
                    )}

                    {isFailed && !isCurrentlyCleaning && (
                      <span className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg text-xs font-semibold bg-rose-500/10 text-rose-400 border border-rose-500/20" title={failureMsg}>
                        <AlertCircle className="w-3.5 h-3.5" />
                        Failed
                      </span>
                    )}

                    {/* Quick Eject / Close buttons */}
                    <button
                      onClick={() => onEjectDrive ? onEjectDrive(dev) : fetch('/api/drive/eject', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ device_path: dev }) })}
                      disabled={isCurrentlyCleaning || isRipping}
                      className="p-1.5 rounded-lg bg-slate-700/50 hover:bg-slate-700 text-slate-400 hover:text-white border border-slate-600/30 transition disabled:opacity-40"
                      title="Eject / Open Tray"
                    >
                      <EjectIcon className="w-3.5 h-3.5" />
                    </button>

                    <button
                      onClick={() => onCloseTray ? onCloseTray(dev) : fetch('/api/drive/close', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ device_path: dev }) })}
                      disabled={isCurrentlyCleaning || isRipping}
                      className="p-1.5 rounded-lg bg-slate-700/50 hover:bg-slate-700 text-slate-400 hover:text-white border border-slate-600/30 transition disabled:opacity-40"
                      title="Retract / Close Tray"
                    >
                      <RetractIcon className="w-3.5 h-3.5" />
                    </button>

                    {/* Clean Button */}
                    <button
                      onClick={() => handleStartClean(dev)}
                      disabled={isCurrentlyCleaning || isRipping}
                      className={`flex items-center space-x-1.5 px-3 py-1.5 rounded-lg text-xs font-semibold border transition shadow-sm ${
                        isCurrentlyCleaning
                          ? 'bg-amber-500/20 text-amber-300 border-amber-500/30 cursor-not-allowed'
                          : isRipping
                          ? 'bg-slate-800 text-slate-500 border-slate-700 cursor-not-allowed'
                          : 'bg-amber-600 hover:bg-amber-500 text-white border-amber-500/50 shadow-amber-500/10'
                      }`}
                    >
                      {isCurrentlyCleaning ? (
                        <>
                          <Loader2 className="w-3.5 h-3.5 animate-spin text-amber-400" />
                          <span>Cleaning...</span>
                        </>
                      ) : (
                        <>
                          <LensCleaningDiscIcon className="w-3.5 h-3.5" />
                          <span>Clean Lens</span>
                        </>
                      )}
                    </button>
                  </div>
                </div>

                {/* Cleaning Progress Bar */}
                {isCurrentlyCleaning && (
                  <div className="mt-2 mx-1 p-3 rounded-xl bg-amber-950/20 border border-amber-500/30 space-y-2">
                    <div className="flex items-center justify-between text-xs">
                      <span className="font-semibold text-amber-300 flex items-center gap-1.5">
                        <Loader2 className="w-3 h-3 animate-spin text-amber-400" />
                        {cStatus.message || 'Executing optical lens cleaning cycle...'}
                      </span>
                      <span className="font-mono font-bold text-amber-200">
                        {cStatus.progress || 0}%
                      </span>
                    </div>
                    <div className="w-full bg-slate-800 rounded-full h-2 overflow-hidden border border-slate-700/50">
                      <div
                        className="bg-gradient-to-r from-amber-500 to-amber-400 h-2 rounded-full transition-all duration-300 shadow-sm shadow-amber-500/50"
                        style={{ width: `${Math.max(5, cStatus.progress || 0)}%` }}
                      />
                    </div>
                  </div>
                )}

                {/* Error Banner */}
                {isFailed && !isCurrentlyCleaning && failureMsg && (
                  <div className="mt-2 mx-1 p-2.5 rounded-lg bg-rose-950/20 border border-rose-500/30 text-xs text-rose-300 flex items-start space-x-2">
                    <AlertCircle className="w-4 h-4 text-rose-400 flex-shrink-0 mt-0.5" />
                    <span>{failureMsg}</span>
                  </div>
                )}
              </div>
            );
          })}
        </div>

        {/* Footer */}
        <div className="px-6 py-3.5 border-t border-slate-800 bg-slate-900/60 flex items-center justify-between">
          <span className="text-xs text-slate-500">
            {sortedDrives.length} Optical Drive Bays Connected
          </span>
          <button
            onClick={onClose}
            className="px-4 py-1.5 text-xs font-semibold rounded-lg bg-slate-800 hover:bg-slate-700 text-white border border-slate-700 transition"
          >
            Close
          </button>
        </div>
      </div>
    </div>
  );
}
