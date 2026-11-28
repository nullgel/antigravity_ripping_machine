import React from 'react';

/**
 * Desktop Graphics Card (GPU / PCIe Add-in Card) Icon
 * Designed to seamlessly match Lucide icon aesthetics, stroke weight (2),
 * and 24x24 viewBox geometry. Features the metal I/O bracket, dual axial
 * cooling fans, shroud, and notched PCIe x16 connector.
 */
export default function GpuCardIcon({ className = "w-4 h-4", ...props }) {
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
      {/* Metal I/O mounting bracket */}
      <path d="M2 3v18" />
      {/* Card shroud / PCB body */}
      <rect x="4" y="6" width="18" height="10" rx="2" />
      {/* Dual cooling fans with center hubs */}
      <circle cx="9.5" cy="11" r="2.75" />
      <circle cx="9.5" cy="11" r="0.75" />
      <circle cx="16.5" cy="11" r="2.75" />
      <circle cx="16.5" cy="11" r="0.75" />
      {/* Notched PCIe x16 edge connector */}
      <path d="M7 16v3h3v-3" />
      <path d="M13 16v3h5v-3" />
    </svg>
  );
}
