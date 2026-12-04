import React, { useState, useEffect, useRef } from 'react';
import { createPortal } from 'react-dom';
import {
  X, Check, Sparkles, Film, Zap, Cpu, Sliders,
  AlertCircle, Loader2, RotateCcw, CheckCircle2
} from 'lucide-react';

const STATIC_PROFILES = [
  {
    id: 'auto',
    name: 'Auto (Smart Detect)',
    media_type: 'ANY',
    badge: 'Recommended',
    badgeClass: 'bg-emerald-500/15 text-emerald-300 border-emerald-500/30',
    icon: 'sparkles',
    codec: 'Dynamic CPU/GPU',
    size: 'Auto-optimized',
    description: 'Inspects media type (DVD vs. BD) and cross-references title against animation databases. Applies IVTC detelecine and animation psychovisual tuning for cartoons, or fast NVENC for Blu-rays.'
  },
  {
    id: 'dvd_animation',
    name: 'DVD: Animation (CPU x265)',
    media_type: 'DVD',
    badge: 'CPU • Tune Animation',
    badgeClass: 'bg-purple-500/15 text-purple-300 border-purple-500/30',
    icon: 'sparkles',
    codec: 'CPU x265 (CRF 20)',
    size: '~400 MB/hr',
    description: 'BWDIF motion-adaptive deinterlacing with permissive comb detection & animation tune. Eliminates combing jaggies, flat-cel mosquito noise, and outline ringing at high CPU utilization.'
  },
  {
    id: 'dvd_live_action',
    name: 'DVD: Live Action (CPU x265)',
    media_type: 'DVD',
    badge: 'CPU • IVTC',
    badgeClass: 'bg-purple-500/15 text-purple-300 border-purple-500/30',
    icon: 'film',
    codec: 'CPU x265 (CRF 20)',
    size: '~600 MB/hr',
    description: 'Pristine 24p film IVTC detelecine, natural skin tones & grain preservation. Perfect for sitcoms, dramas, and live-action movies.'
  },
  {
    id: 'bluray_live_action',
    name: 'Blu-ray: Live Action (NVIDIA NVENC)',
    media_type: 'BD',
    badge: 'GPU NVENC • CQ 22',
    badgeClass: 'bg-blue-500/15 text-blue-300 border-blue-500/30',
    icon: 'zap',
    codec: 'NVIDIA NVENC',
    size: '~1.4 GB/hr',
    description: 'High-speed 1080p GPU transcode. Preserves full detail while keeping files manageable without overloading server CPUs.'
  },
  {
    id: 'bluray_animation',
    name: 'Blu-ray: Animation (NVIDIA NVENC Fast)',
    media_type: 'BD',
    badge: 'GPU NVENC • CQ 20',
    badgeClass: 'bg-blue-500/15 text-blue-300 border-blue-500/30',
    icon: 'sparkles',
    codec: 'NVIDIA NVENC',
    size: '~1.1 GB/hr',
    description: 'Fast 1080p GPU transcode tuned for high CQ sharpness on animated films and anime Blu-rays.'
  },
  {
    id: 'bluray_archival',
    name: 'Blu-ray: Archival (CPU x265)',
    media_type: 'BD',
    badge: 'CPU x265 • CRF 21',
    badgeClass: 'bg-blue-500/15 text-blue-300 border-blue-500/30',
    icon: 'cpu',
    codec: 'CPU x265',
    size: '~1.2 GB/hr',
    description: 'Maximum compression efficiency for favorite movies and collector releases using CPU x265. Slower encode time.'
  },
  {
    id: 'uhd_4k',
    name: '4K UHD: Remux Passthrough (Original Quality)',
    media_type: '4K',
    badge: '1:1 Remux • Lossless',
    badgeClass: 'bg-sky-500/15 text-sky-300 border-sky-500/30',
    icon: 'zap',
    codec: 'Passthrough (HEVC/HDR)',
    size: 'Original Size',
    description: 'Direct 1:1 stream copy preserving native 4K 2160p resolution, HDR10 / Dolby Vision metadata, and lossless Dolby Atmos / DTS-HD Master Audio without re-encoding.'
  },
  {
    id: 'uhd_4k_compressed',
    name: '4K UHD: Compressed (NVIDIA NVENC 2160p)',
    media_type: '4K',
    badge: 'NVENC 10-bit • 2160p',
    badgeClass: 'bg-sky-500/15 text-sky-300 border-sky-500/30',
    icon: 'cpu',
    codec: 'NVENC 10-bit',
    size: '~5 GB/hr',
    description: 'Hardware-accelerated 10-bit 2160p GPU encode preserving 4K resolution and HDR10 color spaces with reduced file sizes.'
  }
];

function ProfileIcon({ icon, className = "w-4 h-4" }) {
  switch (icon) {
    case 'sparkles':
      return <Sparkles className={className} />;
    case 'film':
      return <Film className={className} />;
    case 'zap':
      return <Zap className={className} />;
    case 'cpu':
      return <Cpu className={className} />;
    default:
      return <Sliders className={className} />;
  }
}

export default function ProfileSelectModal({
  isOpen,
  onClose,
  drive,
  onProfileApplied
}) {
  const [profiles, setProfiles] = useState(STATIC_PROFILES);
  const [selectedProfileId, setSelectedProfileId] = useState('auto');
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [error, setError] = useState(null);
  const wasOpenRef = useRef(false);
  const lastDeviceRef = useRef(null);

  // Initialize selected profile only when the modal opens or switches drives,
  // so 3s telemetry polling / WS updates do not reset the user's in-progress choice.
  useEffect(() => {
    const devPath = drive?.device_path || null;
    if (isOpen && drive) {
      if (!wasOpenRef.current || lastDeviceRef.current !== devPath) {
        setError(null);
        const currentOverride = drive.profile_override;
        setSelectedProfileId(currentOverride || 'auto');
        lastDeviceRef.current = devPath;
      }
      wasOpenRef.current = true;
    } else {
      wasOpenRef.current = false;
      lastDeviceRef.current = null;
    }
  }, [isOpen, drive]);

  // Optionally fetch live profiles from backend to get latest configuration
  useEffect(() => {
    if (!isOpen) return;

    fetch('/api/quality-profiles')
      .then(res => res.ok ? res.json() : null)
      .then(data => {
        if (Array.isArray(data) && data.length > 0) {
          // Merge descriptions and icons
          const merged = data.map(item => {
            const staticItem = STATIC_PROFILES.find(p => p.id === item.id);
            return {
              ...item,
              badge: staticItem?.badge || (item.encoder_type ? `${item.encoder_type.toUpperCase()}` : null),
              badgeClass: staticItem?.badgeClass || (
                item.media_type === '4K'
                  ? 'bg-sky-500/15 text-sky-300 border-sky-500/30'
                  : item.media_type === 'BD'
                  ? 'bg-blue-500/15 text-blue-300 border-blue-500/30'
                  : 'bg-purple-500/15 text-purple-300 border-purple-500/30'
              ),
              codec: staticItem?.codec || (item.encoder || 'Auto'),
              size: staticItem?.size || (item.estimated_size_per_hour_mb ? `~${item.estimated_size_per_hour_mb} MB/hr` : null)
            };
          });
          setProfiles(merged);
        }
      })
      .catch(() => {
        // Fallback to STATIC_PROFILES
      });
  }, [isOpen]);

  // Handle ESC key to close
  useEffect(() => {
    const handleKeyDown = (e) => {
      if (e.key === 'Escape' && isOpen && !isSubmitting) {
        onClose();
      }
    };
    window.addEventListener('keydown', handleKeyDown);
    return () => window.removeEventListener('keydown', handleKeyDown);
  }, [isOpen, isSubmitting, onClose]);

  if (!isOpen || !drive) return null;

  const is4K = (drive.disc_type || '').toUpperCase() === '4K' || (drive.disc_type || '').toUpperCase().includes('UHD');
  const isDvd = !is4K && (drive.disc_type || '').toUpperCase() === 'DVD';
  const isBd = !is4K && ((drive.disc_type || '').toUpperCase() === 'BD' || (drive.disc_type || '').toUpperCase() === 'BLU-RAY');

  const handleApply = async (profileIdToApply) => {
    const profId = profileIdToApply !== undefined ? profileIdToApply : selectedProfileId;
    setIsSubmitting(true);
    setError(null);

    try {
      const res = await fetch('/api/drive/quality-profile', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          device_path: drive.device_path,
          profile_id: profId
        })
      });

      if (!res.ok) {
        const errData = await res.json().catch(() => ({}));
        throw new Error(errData.detail || 'Failed to set quality profile override');
      }

      const result = await res.json();
      if (onProfileApplied) {
        onProfileApplied(result.active_profile);
      }
      onClose();
    } catch (err) {
      setError(err.message || 'Network error updating profile');
    } finally {
      setIsSubmitting(false);
    }
  };

  const handleResetToAuto = () => {
    setSelectedProfileId('auto');
    handleApply('auto');
  };

  const currentActiveLabel = drive.active_profile || 'auto';
  const hasOverride = Boolean(drive.profile_override && drive.profile_override !== 'auto');

  const modalContent = (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center p-3 sm:p-5 bg-slate-950/80 backdrop-blur-md animate-in fade-in duration-200"
      onClick={(e) => {
        if (e.target === e.currentTarget && !isSubmitting) {
          onClose();
        }
      }}
    >
      <div className="relative w-full max-w-2xl bg-slate-900 border border-slate-800 rounded-2xl shadow-2xl overflow-hidden flex flex-col max-h-[90vh]">
        {/* Header */}
        <div className="flex items-center justify-between px-5 sm:px-6 py-4 border-b border-slate-800/80 bg-slate-900/60 shrink-0">
          <div className="flex items-center space-x-3 min-w-0">
            <div className="p-2.5 rounded-xl bg-purple-500/10 border border-purple-500/20 text-purple-400 shrink-0">
              <Sliders className="w-5 h-5" />
            </div>
            <div className="min-w-0">
              <h2 className="text-base sm:text-lg font-bold text-white tracking-wide truncate">
                Select Transcoding Profile
              </h2>
              <div className="flex items-center space-x-2 mt-0.5 text-xs text-slate-400 truncate">
                {drive.tray_label && (
                  <span className="pill-neutral">
                    Bay {drive.tray_label}
                  </span>
                )}
                <span className="font-mono text-slate-400">{drive.device_path}</span>
                {drive.disc_type && (
                  <span className={is4K ? 'pill-sky' : isBd ? 'pill-blue' : 'pill-purple'}>
                    {drive.disc_type}
                  </span>
                )}
                {drive.disc_label && (
                  <span className="text-slate-300 font-semibold truncate" title={drive.disc_label}>
                    • {drive.disc_label}
                  </span>
                )}
              </div>
            </div>
          </div>
          <button
            onClick={onClose}
            disabled={isSubmitting}
            className="p-2 text-slate-400 hover:text-white rounded-lg hover:bg-slate-800/80 transition ml-2 shrink-0 disabled:opacity-50"
            title="Close"
          >
            <X className="w-5 h-5" />
          </button>
        </div>

        {/* Informative Guidance Banner */}
        <div className="px-5 sm:px-6 py-2.5 bg-slate-950/60 border-b border-slate-800/60 flex items-center justify-between text-xs shrink-0">
          <div className="flex items-center space-x-2 text-slate-400">
            <span>Current disc mode:</span>
            {hasOverride ? (
              <span className="pill-amber">
                <span>Manual Override Active:</span>
                <span className="font-bold">{drive.active_profile}</span>
              </span>
            ) : drive.profile_confirmed === false ? (
              <span className="pill-amber">
                <AlertCircle className="w-3 h-3 text-amber-400 shrink-0" />
                <span>Title Unconfirmed • Fallback:</span>
                <span className="font-bold">{currentActiveLabel}</span>
              </span>
            ) : (
              <span className="pill-emerald">
                <Sparkles className="w-3 h-3" />
                <span>Smart Detect (Auto):</span>
                <span className="font-bold">{currentActiveLabel}</span>
              </span>
            )}
          </div>
          {hasOverride && (
            <button
              type="button"
              onClick={handleResetToAuto}
              disabled={isSubmitting}
              className="text-xs text-purple-400 hover:text-purple-300 flex items-center space-x-1 transition disabled:opacity-50"
            >
              <RotateCcw className="w-3 h-3" />
              <span>Reset to Auto</span>
            </button>
          )}
        </div>

        {/* Unconfirmed Title Callout */}
        {drive.profile_confirmed === false && !hasOverride && (
          <div className="mx-5 sm:mx-6 mt-3 p-3 rounded-xl bg-amber-500/10 border border-amber-500/25 text-xs text-amber-200/90 flex items-start space-x-2.5 shrink-0">
            <AlertCircle className="w-4 h-4 text-amber-400 shrink-0 mt-0.5" />
            <div>
              <p className="font-semibold text-amber-300">Title Not Automatically Confirmed</p>
              <p className="mt-0.5 text-slate-300 text-[11px] leading-relaxed">
                AGRM could not automatically verify &ldquo;{drive.disc_label || 'this disc'}&rdquo; in online media databases. A default fallback profile has been assigned. Please choose your desired transcoding profile below to confirm.
              </p>
            </div>
          </div>
        )}

        {/* Error Notice */}
        {error && (
          <div className="mx-5 sm:mx-6 mt-3 px-4 py-2.5 rounded-lg bg-rose-500/10 border border-rose-500/30 text-rose-300 text-xs flex items-center space-x-2 shrink-0">
            <AlertCircle className="w-4 h-4 shrink-0 text-rose-400" />
            <span>{error}</span>
          </div>
        )}

        {/* Profiles List */}
        <div className="p-4 sm:p-6 overflow-y-auto space-y-3 flex-1 min-h-0">
          {profiles.map(prof => {
            const isSelected = selectedProfileId === prof.id;
            const isAuto = prof.id === 'auto';
            const matchesMediaType = 
              isAuto || 
              (is4K && (prof.media_type === '4K' || prof.media_type === 'ANY')) ||
              (isDvd && (prof.media_type === 'DVD' || prof.media_type === 'ANY')) || 
              (isBd && (prof.media_type === 'BD' || prof.media_type === 'BLU-RAY' || prof.media_type === 'ANY'));

            return (
              <div
                key={prof.id}
                onClick={() => setSelectedProfileId(prof.id)}
                className={`relative flex items-start p-3.5 rounded-xl border cursor-pointer transition-all ${
                  isSelected
                    ? 'bg-purple-950/25 border-purple-500/80 shadow-md shadow-purple-950/40 ring-1 ring-purple-500/40'
                    : 'bg-slate-950/40 border-slate-800/80 hover:border-slate-700 hover:bg-slate-800/30'
                }`}
              >
                {/* Radio selection indicator */}
                <div className="flex items-center h-5 mr-3 mt-0.5">
                  <div className={`w-4 h-4 rounded-full border flex items-center justify-center transition-all ${
                    isSelected
                      ? 'border-purple-400 bg-purple-600'
                      : 'border-slate-600 bg-slate-900'
                  }`}>
                    {isSelected && <div className="w-1.5 h-1.5 rounded-full bg-white" />}
                  </div>
                </div>

                {/* Profile Details */}
                <div className="flex-1 min-w-0">
                  <div className="flex items-center justify-between gap-2 flex-wrap mb-1">
                    <div className="flex items-center space-x-2">
                      <span className={`p-1 rounded-md ${
                        isSelected ? 'bg-purple-500/20 text-purple-300' : 'bg-slate-800 text-slate-400'
                      }`}>
                        <ProfileIcon icon={prof.icon} className="w-3.5 h-3.5" />
                      </span>
                      <span className={`font-semibold text-sm ${isSelected ? 'text-white' : 'text-slate-200'}`}>
                        {prof.name}
                      </span>
                    </div>

                    <div className="flex items-center space-x-1.5">
                      {prof.badge && (
                        <span className={`pill-base ${prof.badgeClass || 'pill-neutral'}`}>
                          {prof.badge}
                        </span>
                      )}
                      {matchesMediaType && !isAuto && (
                        <span className="pill-neutral">
                          Matches Media
                        </span>
                      )}
                    </div>
                  </div>

                  <p className="text-xs text-slate-400 leading-relaxed">
                    {prof.description}
                  </p>

                  {(prof.codec || prof.size) && (
                    <div className="flex items-center space-x-3 mt-2 text-[11px] text-slate-500 font-mono">
                      {prof.codec && <span>Codec: <span className="text-slate-400">{prof.codec}</span></span>}
                      {prof.codec && prof.size && <span>•</span>}
                      {prof.size && <span>Est. Size: <span className="text-slate-400">{prof.size}</span></span>}
                    </div>
                  )}
                </div>
              </div>
            );
          })}
        </div>

        {/* Footer */}
        <div className="flex items-center justify-between px-5 sm:px-6 py-4 border-t border-slate-800/80 bg-slate-900/80 shrink-0">
          <div className="text-xs text-slate-500">
            {hasOverride ? (
              <span className="text-amber-400/90 font-medium">Overriding Smart Detect</span>
            ) : (
              <span>Profile applies to current disc in tray</span>
            )}
          </div>

          <div className="flex items-center space-x-2.5">
            <button
              type="button"
              onClick={onClose}
              disabled={isSubmitting}
              className="px-4 py-2 text-xs font-semibold rounded-lg bg-slate-800 hover:bg-slate-700 text-white transition disabled:opacity-50"
            >
              Cancel
            </button>
            <button
              type="button"
              onClick={() => handleApply()}
              disabled={isSubmitting}
              className="px-4 py-2 text-xs font-semibold rounded-lg bg-purple-600 hover:bg-purple-500 text-white shadow-lg shadow-purple-600/20 transition flex items-center space-x-1.5 disabled:opacity-50"
            >
              {isSubmitting ? (
                <>
                  <Loader2 className="w-3.5 h-3.5 animate-spin" />
                  <span>Applying...</span>
                </>
              ) : (
                <>
                  <Check className="w-3.5 h-3.5" />
                  <span>Apply Profile</span>
                </>
              )}
            </button>
          </div>
        </div>
      </div>
    </div>
  );

  return typeof document !== 'undefined'
    ? createPortal(modalContent, document.body)
    : modalContent;
}
