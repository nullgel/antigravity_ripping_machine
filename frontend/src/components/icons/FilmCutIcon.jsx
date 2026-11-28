import React from 'react';

/**
 * FilmCutIcon
 * Displays scissors cutting through a perforated film tape strip.
 * Designed to represent lossless chapter splitting of marathon tracks.
 */
export default function FilmCutIcon({ className = "w-4 h-4", ...props }) {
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
      {/* Horizontal film tape strip */}
      <rect x="2" y="7" width="20" height="10" rx="1.5" className="opacity-60" />
      {/* Top sprocket holes */}
      <rect x="4" y="8.2" width="1.6" height="1.4" rx="0.3" fill="currentColor" stroke="none" className="opacity-80" />
      <rect x="7.5" y="8.2" width="1.6" height="1.4" rx="0.3" fill="currentColor" stroke="none" className="opacity-80" />
      <rect x="15" y="8.2" width="1.6" height="1.4" rx="0.3" fill="currentColor" stroke="none" className="opacity-80" />
      <rect x="18.5" y="8.2" width="1.6" height="1.4" rx="0.3" fill="currentColor" stroke="none" className="opacity-80" />
      {/* Bottom sprocket holes */}
      <rect x="4" y="14.4" width="1.6" height="1.4" rx="0.3" fill="currentColor" stroke="none" className="opacity-80" />
      <rect x="7.5" y="14.4" width="1.6" height="1.4" rx="0.3" fill="currentColor" stroke="none" className="opacity-80" />
      <rect x="15" y="14.4" width="1.6" height="1.4" rx="0.3" fill="currentColor" stroke="none" className="opacity-80" />
      <rect x="18.5" y="14.4" width="1.6" height="1.4" rx="0.3" fill="currentColor" stroke="none" className="opacity-80" />
      {/* Dashed vertical cut line across tape */}
      <line x1="11.5" y1="6" x2="11.5" y2="18" strokeDasharray="1.5 1.5" strokeWidth="1.2" className="text-cyan-400" />
      {/* Scissors shearing through tape */}
      {/* Top finger loop */}
      <circle cx="5" cy="5" r="2" strokeWidth="1.5" />
      {/* Bottom finger loop */}
      <circle cx="5" cy="19" r="2" strokeWidth="1.5" />
      {/* Top handle to blade passing through pivot (11.5, 12) */}
      <path d="M 6.5 6.5 L 11.5 12 L 18 18" strokeWidth="1.75" />
      {/* Bottom handle to blade passing through pivot (11.5, 12) */}
      <path d="M 6.5 17.5 L 11.5 12 L 18 6" strokeWidth="1.75" />
      {/* Scissors pivot pin */}
      <circle cx="11.5" cy="12" r="0.9" fill="currentColor" stroke="none" />
    </svg>
  );
}
