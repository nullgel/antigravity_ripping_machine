import React from 'react';

/**
 * Optical Lens Cleaning Disc Icon (Disc + Microfiber Brush)
 * Crafted to match Lucide icon geometry and stroke styling.
 */
export default function LensCleaningDiscIcon({ className = "w-5 h-5", ...props }) {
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
      {/* Optical Disc Body */}
      <circle cx="10" cy="10.5" r="7.5" />
      {/* Disc Spindle Center Hole */}
      <circle cx="10" cy="10.5" r="2.5" />
      {/* Light sheen / data groove arc */}
      <path d="M6.5 10.5a3.5 3.5 0 0 1 3.5-3.5" />
      {/* Brush Handle sweeping from bottom-right */}
      <path d="m14.5 14 4.5-4.5a1.5 1.5 0 0 1 2.1 2.1L16.6 16.1" />
      {/* Microfiber Brush Head sweeping over the optical surface */}
      <path d="M12 15.2c-1 .3-1.8 1.1-1.8 2 0 1.2 1 2.3 2.5 2.3 1.2 0 2-.8 2.3-1.8" />
    </svg>
  );
}
