import React, { useEffect, useRef } from 'react';

/**
 * Optical Disc Icon with Textured Outer Rim, Variable-Speed Spin & Laser Scan Line
 * - When isSpinning is true: rotates at a speed proportional to speedMultiplier (via Web Animations playbackRate).
 * - When isScanning is true: stays stationary while a full-width horizontal laser scan line sweeps across the whole icon.
 */
export default function OpticalDiscIcon({
  className = "w-6 h-6",
  isSpinning = false,
  isScanning = false,
  speedMultiplier = null,
  ...props
}) {
  const svgRef = useRef(null);

  useEffect(() => {
    if (!isSpinning || !svgRef.current) return;
    const animations = svgRef.current.getAnimations?.() || [];
    for (const anim of animations) {
      const rate = typeof speedMultiplier === 'number' && speedMultiplier > 0
        ? Math.max(0.5, Math.min(10.0, speedMultiplier))
        : 2.0;
      anim.playbackRate = rate;
    }
  }, [isSpinning, speedMultiplier]);

  return (
    <svg
      ref={svgRef}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="2"
      strokeLinecap="round"
      strokeLinejoin="round"
      className={`${className} ${isSpinning ? 'animate-disc-spin' : ''}`}
      {...props}
    >
      {/* Outer ring with 3 equidistant cuts taken out */}
      <circle
        cx="12"
        cy="12"
        r="10"
        strokeDasharray="16.94 4"
        strokeLinecap="round"
      />
      {/* Center spindle hole */}
      <circle cx="12" cy="12" r="3" />
      {/* Full-width horizontal laser scanning line when analyzing/scanning without a read speed */}
      {isScanning && !isSpinning && (
        <g className="animate-disc-scan">
          <rect
            x="0"
            y="10"
            width="24"
            height="4"
            rx="1"
            fill="currentColor"
            fillOpacity="0.25"
            stroke="none"
          />
          <line
            x1="0.75"
            y1="12"
            x2="23.25"
            y2="12"
            stroke="currentColor"
            strokeWidth="1.75"
            strokeLinecap="round"
          />
        </g>
      )}
    </svg>
  );
}

/**
 * Empty Drive Icon: Subtle dashed ghost disc outline representing an empty bay
 */
export function EmptyDiscIcon({ className = "w-6 h-6", ...props }) {
  return (
    <svg
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.75"
      strokeLinecap="round"
      strokeLinejoin="round"
      className={className}
      {...props}
    >
      <circle cx="12" cy="12" r="10" strokeDasharray="3 4.85" opacity="0.6" />
      <circle cx="12" cy="12" r="3" strokeDasharray="2 2" opacity="0.4" />
    </svg>
  );
}

/**
 * Ejected Tray Icon: Universal optical drive eject symbol (tray open)
 */
export function EjectedTrayIcon({ className = "w-6 h-6", ...props }) {
  return (
    <svg
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="2"
      strokeLinecap="round"
      strokeLinejoin="round"
      className={className}
      {...props}
    >
      <polygon points="12 4 4 14 20 14" fill="currentColor" fillOpacity="0.18" strokeWidth="2" strokeLinejoin="round" />
      <line x1="4" y1="18" x2="20" y2="18" strokeWidth="2" />
      <line x1="6" y1="21" x2="18" y2="21" strokeWidth="1.5" opacity="0.5" />
    </svg>
  );
}

/**
 * Disc Error Icon: Optical disc with exclamation mark center representing read/rip failure
 */
export function DiscErrorIcon({ className = "w-6 h-6", ...props }) {
  return (
    <svg
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="2"
      strokeLinecap="round"
      strokeLinejoin="round"
      className={className}
      {...props}
    >
      <circle cx="12" cy="12" r="10" strokeDasharray="16.94 4" strokeLinecap="round" />
      <line x1="12" y1="7" x2="12" y2="13" strokeWidth="2.5" strokeLinecap="round" />
      <circle cx="12" cy="16.5" r="1.25" fill="currentColor" stroke="none" />
    </svg>
  );
}

/**
 * Already Ripped Disc Icon: Disc with green verified checkmark badge
 */
export function AlreadyRippedDiscIcon({ className = "w-6 h-6", ...props }) {
  return (
    <svg
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="2"
      strokeLinecap="round"
      strokeLinejoin="round"
      className={className}
      {...props}
    >
      <circle cx="12" cy="12" r="10" strokeDasharray="16.94 4" strokeLinecap="round" />
      <circle cx="12" cy="12" r="3" strokeWidth="1.75" opacity="0.5" />
      <circle cx="17.5" cy="17.5" r="5" fill="#10b981" stroke="#0f172a" strokeWidth="1.5" />
      <polyline points="15.5 17.5 17 19 19.5 16" stroke="#ffffff" strokeWidth="1.2" strokeLinecap="round" strokeLinejoin="round" fill="none" />
    </svg>
  );
}

/**
 * No Drive / Disconnected Icon: Dashed outline with slash representing offline/missing bay
 */
export function NoDriveIcon({ className = "w-6 h-6", ...props }) {
  return (
    <svg
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="2"
      strokeLinecap="round"
      strokeLinejoin="round"
      className={className}
      {...props}
    >
      <circle cx="12" cy="12" r="10" strokeDasharray="4 3" opacity="0.4" />
      <line x1="4" y1="4" x2="20" y2="20" strokeWidth="2" opacity="0.6" />
    </svg>
  );
}


