import React, { useEffect, useMemo, useRef, useState } from 'react';
import { Check, Loader2, Plus, Search, Tv, X } from 'lucide-react';
import {
  getLibraryShowsForTrackerApi,
  trackSeriesProgressApi,
} from '../../api/agrmApi';

export default function TrackShowPicker({ onTracked }) {
  const [isOpen, setIsOpen] = useState(false);
  const [query, setQuery] = useState('');
  const [shows, setShows] = useState([]);
  const [loading, setLoading] = useState(false);
  const [busyTitle, setBusyTitle] = useState(null);
  const [errorMsg, setErrorMsg] = useState(null);
  const containerRef = useRef(null);
  const inputRef = useRef(null);

  useEffect(() => {
    if (!isOpen) return undefined;

    let cancelled = false;
    setLoading(true);
    setErrorMsg(null);
    setQuery('');

    getLibraryShowsForTrackerApi()
      .then(async (res) => {
        if (!res.ok) {
          throw new Error('Failed to load Plex TV library shows.');
        }
        const data = await res.json();
        if (!cancelled && Array.isArray(data)) {
          setShows(data);
        }
      })
      .catch((err) => {
        if (!cancelled) {
          setErrorMsg(err?.message || 'Could not load TV shows.');
        }
      })
      .finally(() => {
        if (!cancelled) {
          setLoading(false);
        }
      });

    const timer = setTimeout(() => {
      inputRef.current?.focus();
    }, 20);

    const handleClickOutside = (e) => {
      if (containerRef.current && !containerRef.current.contains(e.target)) {
        setIsOpen(false);
      }
    };
    const handleKeyDown = (e) => {
      if (e.key === 'Escape') {
        setIsOpen(false);
      }
    };
    document.addEventListener('mousedown', handleClickOutside);
    window.addEventListener('keydown', handleKeyDown);
    return () => {
      cancelled = true;
      clearTimeout(timer);
      document.removeEventListener('mousedown', handleClickOutside);
      window.removeEventListener('keydown', handleKeyDown);
    };
  }, [isOpen]);

  const trimmedQuery = query.trim();
  const filteredShows = useMemo(() => {
    if (!trimmedQuery) return shows;
    const low = trimmedQuery.toLowerCase();
    return shows.filter((item) => (item.title || '').toLowerCase().includes(low));
  }, [shows, trimmedQuery]);

  const hasExactMatch = useMemo(() => {
    if (!trimmedQuery) return true;
    const low = trimmedQuery.toLowerCase();
    return shows.some((item) => (item.title || '').toLowerCase() === low);
  }, [shows, trimmedQuery]);

  const handleTrack = async (title, year = null) => {
    setBusyTitle(title);
    setErrorMsg(null);
    try {
      const res = await trackSeriesProgressApi(title, year);
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        setErrorMsg(data.detail || `Could not track "${title}".`);
        return;
      }
      await onTracked?.();
      setIsOpen(false);
    } catch (err) {
      setErrorMsg(err?.message || `Could not track "${title}".`);
    } finally {
      setBusyTitle(null);
    }
  };

  return (
    <div ref={containerRef} className="relative">
      <button
        type="button"
        onClick={() => setIsOpen((prev) => !prev)}
        className="h-8 flex items-center justify-center space-x-1.5 px-2.5 text-xs font-medium rounded-lg bg-black hover:bg-slate-900 text-white border border-slate-700 hover:border-slate-500 transition shadow-sm"
        title="Pin a TV show from Plex (or search by title) to track your ripping progress"
      >
        <Plus className="w-3.5 h-3.5 text-slate-300 shrink-0" />
        <span>Track Show</span>
      </button>

      {isOpen && (
        <div className="absolute right-0 mt-2 w-80 bg-slate-900 border border-slate-700/90 rounded-xl shadow-2xl z-40 overflow-hidden">
          <div className="p-2.5 border-b border-slate-800 bg-slate-950/70">
            <div className="relative flex items-center">
              <Search className="w-3.5 h-3.5 text-slate-400 absolute left-2.5 pointer-events-none" />
              <input
                ref={inputRef}
                type="text"
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                placeholder="Filter Plex TV shows or type a title..."
                className="w-full pl-8 pr-7 py-1.5 text-xs bg-slate-900 border border-slate-700/80 rounded-lg text-white placeholder-slate-500 focus:outline-none focus:border-slate-500"
              />
              {query && (
                <button
                  type="button"
                  onClick={() => setQuery('')}
                  className="absolute right-2 text-slate-500 hover:text-slate-300"
                >
                  <X className="w-3 h-3" />
                </button>
              )}
            </div>
          </div>

          {errorMsg && (
            <div className="px-3 py-2 text-[11px] text-rose-300 bg-rose-950/40 border-b border-rose-500/30">
              {errorMsg}
            </div>
          )}

          <div className="max-h-72 overflow-y-auto custom-scrollbar divide-y divide-slate-800/60">
            {loading ? (
              <div className="flex items-center justify-center space-x-2 py-6 text-xs text-slate-400">
                <Loader2 className="w-3.5 h-3.5 animate-spin" />
                <span>Loading TV shows...</span>
              </div>
            ) : filteredShows.length === 0 ? (
              <div className="px-3 py-5 text-center text-xs text-slate-400">
                {trimmedQuery
                  ? `No Plex library match for "${trimmedQuery}".`
                  : 'No TV shows found in Plex library yet.'}
              </div>
            ) : (
              filteredShows.map((item) => {
                const isBusy = busyTitle === item.title;
                if (item.already_tracked) {
                  return (
                    <div
                      key={`${item.title}-${item.year || ''}`}
                      className="flex items-center justify-between gap-2 px-3 py-2 text-xs text-slate-500"
                    >
                      <div className="flex items-center space-x-2 min-w-0">
                        <Tv className="w-3.5 h-3.5 shrink-0 opacity-50" />
                        <span className="truncate">
                          {item.title}
                          {item.year ? ` (${item.year})` : ''}
                        </span>
                      </div>
                      <span className="inline-flex items-center space-x-1 text-[10px] font-medium text-emerald-400/80 shrink-0">
                        <Check className="w-3 h-3" />
                        <span>Tracked</span>
                      </span>
                    </div>
                  );
                }

                return (
                  <button
                    key={`${item.title}-${item.year || ''}`}
                    type="button"
                    disabled={Boolean(busyTitle)}
                    onClick={() => handleTrack(item.title, item.year)}
                    className="w-full flex items-center justify-between gap-2 px-3 py-2 text-left text-xs text-slate-200 hover:bg-slate-800/90 hover:text-white transition cursor-pointer disabled:opacity-60"
                  >
                    <div className="flex items-center space-x-2 min-w-0">
                      <Tv className="w-3.5 h-3.5 text-slate-400 shrink-0" />
                      <span className="truncate">
                        {item.title}
                        {item.year ? ` (${item.year})` : ''}
                      </span>
                    </div>
                    {isBusy ? (
                      <Loader2 className="w-3 h-3 animate-spin text-slate-300 shrink-0" />
                    ) : (
                      item.section_title && (
                        <span className="px-1.5 py-0.5 rounded bg-slate-800 text-slate-400 border border-slate-700/80 text-[10px] shrink-0">
                          {item.section_title}
                        </span>
                      )
                    )}
                  </button>
                );
              })
            )}
          </div>

          {trimmedQuery.length >= 2 && !hasExactMatch && (
            <div className="p-2 border-t border-slate-800 bg-slate-950/70">
              <button
                type="button"
                disabled={Boolean(busyTitle)}
                onClick={() => handleTrack(trimmedQuery, null)}
                className="w-full flex items-center justify-center space-x-1.5 px-3 py-1.5 text-xs font-medium rounded-lg bg-slate-800 hover:bg-slate-700 text-white border border-slate-600/80 transition cursor-pointer disabled:opacity-60"
              >
                {busyTitle === trimmedQuery ? (
                  <Loader2 className="w-3.5 h-3.5 animate-spin" />
                ) : (
                  <Plus className="w-3.5 h-3.5" />
                )}
                <span className="truncate">Track &ldquo;{trimmedQuery}&rdquo;</span>
              </button>
            </div>
          )}
        </div>
      )}
    </div>
  );
}
