import React, { useState, useEffect, useRef, useMemo } from 'react';
import { Film } from 'lucide-react';

export default function ThumbnailScrubber({
  track,
  className = "w-44 h-28 sm:w-48 sm:h-32",
  isInactive = false
}) {
  const containerRef = useRef(null);
  const [isHovering, setIsHovering] = useState(false);
  const [scrubPct, setScrubPct] = useState(null);
  const [activeThumbIndex, setActiveThumbIndex] = useState(null);
  const [failedThumbs, setFailedThumbs] = useState(() => new Set());
  const [fetchedThumbs, setFetchedThumbs] = useState(null);

  // Default single thumbnail
  const defaultThumb = track.thumbnail_path
    ? `/thumbnails/${track.id}.jpg`
    : null;

  // Resolve candidate thumbnail URLs (20 frames across episode)
  const candidateThumbs = useMemo(() => {
    if (track.thumbnails && track.thumbnails.length > 0) {
      return track.thumbnails;
    }
    if (fetchedThumbs && fetchedThumbs.length > 0) {
      return fetchedThumbs;
    }
    return Array.from({ length: 20 }, (_, i) => `/thumbnails/${track.id}_${i}.jpg`);
  }, [track.id, track.thumbnails, fetchedThumbs]);

  // Preload images into browser memory when hovering starts
  useEffect(() => {
    if (!isHovering || isInactive) return;

    candidateThumbs.forEach((url, idx) => {
      if (failedThumbs.has(idx)) return;
      const img = new Image();
      img.src = url;
      img.onerror = () => {
        setFailedThumbs((prev) => {
          const next = new Set(prev);
          next.add(idx);
          return next;
        });
      };
    });
  }, [isHovering, isInactive, candidateThumbs, failedThumbs]);

  // Reset hover scrub state if card becomes inactive while hovered
  useEffect(() => {
    if (isInactive) {
      setIsHovering(false);
      setScrubPct(null);
      setActiveThumbIndex(null);
    }
  }, [isInactive]);

  // On hover, if candidateThumbs has failures or wasn't confirmed, attempt API fetch
  const handleMouseEnter = () => {
    if (isInactive) return;
    setIsHovering(true);
    if (!fetchedThumbs && (!track.thumbnails || track.thumbnails.length === 0)) {
      fetch(`/api/staging/${encodeURIComponent(track.id)}/thumbnails`)
        .then((res) => (res.ok ? res.json() : null))
        .then((data) => {
          if (data && data.thumbnails && data.thumbnails.length > 0) {
            setFetchedThumbs(data.thumbnails);
          }
        })
        .catch(() => {});
    }
  };

  const handleMouseMove = (e) => {
    if (isInactive || !containerRef.current) return;
    const rect = containerRef.current.getBoundingClientRect();
    const x = e.clientX - rect.left;
    const pct = Math.max(0, Math.min(0.999, rect.width > 0 ? x / rect.width : 0));
    setScrubPct(pct);

    const total = candidateThumbs.length;
    const targetIdx = Math.floor(pct * total);
    if (!failedThumbs.has(targetIdx)) {
      setActiveThumbIndex(targetIdx);
    }
  };

  const handleMouseLeave = () => {
    setIsHovering(false);
    setScrubPct(null);
    setActiveThumbIndex(null);
  };

  // Determine which image URL to show right now
  const displaySrc = (isHovering && activeThumbIndex !== null && !failedThumbs.has(activeThumbIndex))
    ? candidateThumbs[activeThumbIndex]
    : defaultThumb;

  // Duration calculations
  const totalSeconds = track.duration_seconds || 0;
  const totalMin = Math.floor(totalSeconds / 60);
  const totalSec = totalSeconds % 60;
  const totalDurationStr = `${totalMin}:${totalSec.toString().padStart(2, '0')}`;

  // Scrubbed position time
  const scrubSeconds = scrubPct !== null ? Math.floor(totalSeconds * scrubPct) : null;
  const scrubMin = scrubSeconds !== null ? Math.floor(scrubSeconds / 60) : 0;
  const scrubSec = scrubSeconds !== null ? scrubSeconds % 60 : 0;
  const scrubTimeStr = `${scrubMin}:${scrubSec.toString().padStart(2, '0')}`;

  return (
    <div
      ref={containerRef}
      onMouseEnter={handleMouseEnter}
      onMouseMove={handleMouseMove}
      onMouseLeave={handleMouseLeave}
      className={`${className} bg-slate-900 rounded-xl overflow-hidden flex-shrink-0 relative border border-slate-700/60 shadow-inner select-none transition-all duration-200 group ${
        isInactive
          ? 'grayscale opacity-75 pointer-events-none'
          : isHovering
          ? 'cursor-ew-resize ring-2 ring-sky-500/50 shadow-md shadow-sky-500/10'
          : ''
      }`}
    >
      {/* Thumbnail Image */}
      {displaySrc ? (
        <img
          src={displaySrc}
          alt={`Thumbnail for ${track.canonical_title || track.raw_filename || 'Episode'}`}
          className={`w-full h-full object-cover transition-opacity duration-100 ${isInactive ? 'grayscale opacity-75' : ''}`}
          onError={() => {
            if (activeThumbIndex !== null) {
              setFailedThumbs((prev) => new Set(prev).add(activeThumbIndex));
              setActiveThumbIndex(null);
            }
          }}
        />
      ) : (
        <div className="w-full h-full flex items-center justify-center text-slate-600 bg-slate-800">
          <Film className="w-7 h-7" />
        </div>
      )}

      {/* Duration Badge / Scrub Time Badge (Bottom Right only - clean and unobtrusive) */}
      <span className={`absolute bottom-1.5 right-1.5 inline-flex items-center text-[11px] font-mono font-semibold px-2.5 py-0.5 rounded-full transition-colors z-20 shadow-md backdrop-blur-sm border ${
        isHovering && scrubSeconds !== null
          ? 'bg-slate-950/90 text-sky-300 border-sky-500/50'
          : 'bg-slate-950/85 text-slate-300 border-slate-700/60'
      }`}>
        {isHovering && scrubSeconds !== null ? (
          <span>{scrubTimeStr} <span className="text-slate-400 text-[10px] font-normal">/ {totalDurationStr}</span></span>
        ) : (
          totalDurationStr
        )}
      </span>
    </div>
  );
}
