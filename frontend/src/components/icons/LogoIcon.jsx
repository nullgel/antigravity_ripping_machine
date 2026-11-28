import React from 'react';

/**
 * 80s Synthwave Neon Horizon Logo Icon — CD-ROM CardDisc Edition
 * Shaped like a classic flat-top/flat-bottom CD-ROM CardDisc,
 * with synthwave sunset slats, cyber grid floor, and open spindle hub.
 * When AGRM is actively working, the light blue horizontal lines slowly
 * animate downward as if driving into the sunset.
 */
export default function LogoIcon({ className = "w-[54px] h-[44px]", isWorking = false, isSpinning = false, title, ...props }) {
  const isActive = isWorking || isSpinning;

  // CardDisc geometry: center (32, 32), radius R = 29.5, flat top/bottom at y = 9.5 and y = 54.5
  // dx = sqrt(29.5^2 - 22.5^2) = sqrt(870.25 - 506.25) = sqrt(364) ≈ 19.08
  // Left x = 32 - 19.08 = 12.92, Right x = 32 + 19.08 = 51.08
  const cardDiscPath = "M 12.92 9.5 L 51.08 9.5 A 29.5 29.5 0 0 1 51.08 54.5 L 12.92 54.5 A 29.5 29.5 0 0 1 12.92 9.5 Z";

  // Inner inset path (~2px inset) so the outer polycarbonate/neon rim frames the artwork
  const innerDiscPath = "M 14.0 11.5 L 50.0 11.5 A 27.5 27.5 0 0 1 50.0 52.5 L 14.0 52.5 A 27.5 27.5 0 0 1 14.0 11.5 Z";

  return (
    <svg
      viewBox="0 8 64 48"
      fill="none"
      xmlns="http://www.w3.org/2000/svg"
      className={`shrink-0 drop-shadow-md ${className}`}
      {...props}
    >
      {title && <title>{title}</title>}
      <defs>
        <clipPath id="cardDiscClip">
          <path d={innerDiscPath} />
        </clipPath>
        <clipPath id="cardDiscFloorClip">
          <rect x="0" y="32.5" width="64" height="23" />
        </clipPath>
      </defs>

      {/* Scoped CSS animation for standalone SVG safety */}
      <style>{`
        @keyframes agrmPerspectiveDrive {
          0.0% { transform: translateY(0.00px); opacity: 0.00; }
          4.0% { opacity: 0.55; }
          10.0% { transform: translateY(0.22px); opacity: 0.75; }
          20.0% { transform: translateY(0.90px); }
          30.0% { transform: translateY(2.02px); }
          40.0% { transform: translateY(3.60px); }
          50.0% { transform: translateY(5.62px); }
          60.0% { transform: translateY(8.10px); }
          70.0% { transform: translateY(11.02px); }
          80.0% { transform: translateY(14.40px); }
          90.0% { transform: translateY(18.22px); }
          100.0% { transform: translateY(22.50px); opacity: 0.95; }
        }
        .agrm-persp-line {
          animation: agrmPerspectiveDrive 3.0s linear infinite;
          animation-play-state: ${isActive ? 'running' : 'paused'};
        }
        .agrm-persp-0 { animation-delay: 0.0s; }
        .agrm-persp-1 { animation-delay: -0.5s; }
        .agrm-persp-2 { animation-delay: -1.0s; }
        .agrm-persp-3 { animation-delay: -1.5s; }
        .agrm-persp-4 { animation-delay: -2.0s; }
        .agrm-persp-5 { animation-delay: -2.5s; }
      `}</style>

      {/* Outer CardDisc Polycarbonate Base */}
      <path d={cardDiscPath} fill="#0d091a" />

      {/* Zoomed-In CardDisc Interior */}
      <g clipPath="url(#cardDiscClip)">
        {/* Upper Sunset Sky */}
        <rect x="0" y="8" width="64" height="24.5" fill="#150f29" />

        {/* Chrome Sunset Horizontal Slats */}
        <path d="M 8 14.5 L 56 14.5" stroke="#FFE600" strokeWidth="3.3" strokeLinecap="round" />
        <path d="M 5 20.5 L 59 20.5" stroke="#FF8A00" strokeWidth="3.3" strokeLinecap="round" />
        <path d="M 3 26.5 L 61 26.5" stroke="#FF007F" strokeWidth="3.3" strokeLinecap="round" />
        <path d="M 3 31.5 L 61 31.5" stroke="#D10074" strokeWidth="2.6" strokeLinecap="round" />

        {/* Lower Cyber Perspective Grid Floor */}
        <rect x="0" y="32.5" width="64" height="24" fill="#0a1224" />

        {/* Light Blue Horizontal Perspective Grid Lines (Accelerate and Expand as they Drive Downward) */}
        <g clipPath="url(#cardDiscFloorClip)">
          <line x1="0" y1="32.5" x2="64" y2="32.5" stroke="#00F0FF" strokeWidth="1.3" className="agrm-persp-line agrm-persp-0" />
          <line x1="0" y1="32.5" x2="64" y2="32.5" stroke="#00F0FF" strokeWidth="1.3" className="agrm-persp-line agrm-persp-1" />
          <line x1="0" y1="32.5" x2="64" y2="32.5" stroke="#00F0FF" strokeWidth="1.3" className="agrm-persp-line agrm-persp-2" />
          <line x1="0" y1="32.5" x2="64" y2="32.5" stroke="#00F0FF" strokeWidth="1.3" className="agrm-persp-line agrm-persp-3" />
          <line x1="0" y1="32.5" x2="64" y2="32.5" stroke="#00F0FF" strokeWidth="1.3" className="agrm-persp-line agrm-persp-4" />
          <line x1="0" y1="32.5" x2="64" y2="32.5" stroke="#00F0FF" strokeWidth="1.3" className="agrm-persp-line agrm-persp-5" />
        </g>

        {/* Zoomed Converging Perspective Grid Lines */}
        <line x1="32" y1="32.5" x2="6" y2="55" stroke="#00F0FF" strokeWidth="1.3" strokeOpacity="0.85" />
        <line x1="32" y1="32.5" x2="21" y2="55" stroke="#00F0FF" strokeWidth="1.3" strokeOpacity="0.85" />
        <line x1="32" y1="32.5" x2="43" y2="55" stroke="#00F0FF" strokeWidth="1.3" strokeOpacity="0.85" />
        <line x1="32" y1="32.5" x2="58" y2="55" stroke="#00F0FF" strokeWidth="1.3" strokeOpacity="0.85" />

        {/* Stationary Horizon Line */}
        <line x1="0" y1="32.5" x2="64" y2="32.5" stroke="#00F0FF" strokeWidth="1.5" strokeOpacity="0.9" />
      </g>

      {/* Center Spindle Open Hub (Center dot removed) */}
      <circle cx="32" cy="32.5" r="7.2" fill="#0d091a" stroke="#00F0FF" strokeWidth="2" />

      {/* CardDisc Outer Bezel & Neon Rim */}
      <path d={cardDiscPath} stroke="#FF007F" strokeWidth="1.6" strokeOpacity="0.7" strokeLinejoin="round" />
    </svg>
  );
}
