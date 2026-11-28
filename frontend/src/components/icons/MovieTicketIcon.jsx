import React from 'react';

/**
 * Vintage Cinema Admission Ticket Icon
 * Features the classic scalloped ticket silhouette (4 concave corner cutouts
 * and 2 semicircular side notches), horizontal top/bottom section rules,
 * and a vertical trio of stars on both sides without text.
 */
export default function MovieTicketIcon({ className = "w-5 h-5", ...props }) {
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
      {/* Scalloped ticket outer silhouette (4 concave corners + 2 side notches) */}
      <path d="M 3.2 5 H 20.8 A 2.2 2.2 0 0 0 23 7.2 V 10.2 A 1.8 1.8 0 0 0 23 13.8 V 16.8 A 2.2 2.2 0 0 0 20.8 19 H 3.2 A 2.2 2.2 0 0 0 1 16.8 V 13.8 A 1.8 1.8 0 0 0 1 10.2 V 7.2 A 2.2 2.2 0 0 0 3.2 5 Z" />
      {/* Top and bottom horizontal divider lines */}
      <path d="M 1.2 8.5 H 22.8" strokeWidth="1.4" />
      <path d="M 1.2 15.5 H 22.8" strokeWidth="1.4" />
      {/* Left column of 3 stars */}
      <polygon points="5.20,9.20 5.42,9.79 6.06,9.82 5.56,10.22 5.73,10.83 5.20,10.48 4.67,10.83 4.84,10.22 4.34,9.82 4.98,9.79" fill="currentColor" stroke="none" />
      <polygon points="5.20,11.10 5.42,11.69 6.06,11.72 5.56,12.12 5.73,12.73 5.20,12.38 4.67,12.73 4.84,12.12 4.34,11.72 4.98,11.69" fill="currentColor" stroke="none" />
      <polygon points="5.20,13.00 5.42,13.59 6.06,13.62 5.56,14.02 5.73,14.63 5.20,14.28 4.67,14.63 4.84,14.02 4.34,13.62 4.98,13.59" fill="currentColor" stroke="none" />
      {/* Right column of 3 stars */}
      <polygon points="18.80,9.20 19.02,9.79 19.66,9.82 19.16,10.22 19.33,10.83 18.80,10.48 18.27,10.83 18.44,10.22 17.94,9.82 18.58,9.79" fill="currentColor" stroke="none" />
      <polygon points="18.80,11.10 19.02,11.69 19.66,11.72 19.16,12.12 19.33,12.73 18.80,12.38 18.27,12.73 18.44,12.12 17.94,11.72 18.58,11.69" fill="currentColor" stroke="none" />
      <polygon points="18.80,13.00 19.02,13.59 19.66,13.62 19.16,14.02 19.33,14.63 18.80,14.28 18.27,14.63 18.44,14.02 17.94,13.62 18.58,13.59" fill="currentColor" stroke="none" />
    </svg>
  );
}
