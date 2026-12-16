import React, { useState } from 'react';
import {
  Tv,
  CheckCircle2,
  AlertCircle,
  Copy,
  X,
} from 'lucide-react';

const STATUS_STYLE = {
  missing: {
    chip: 'bg-slate-900/70 border-slate-700/70 text-slate-300',
    badge: 'text-slate-400 bg-slate-800/90 border-slate-700/80',
    label: () => 'Missing',
  },
  duplicate: {
    chip: 'bg-amber-950/25 border-amber-500/40 text-amber-100',
    badge: 'text-amber-300 bg-amber-500/20 border-amber-500/40',
    label: (ep) => `${ep.staged_copies}×`,
  },
  staged: {
    chip: 'bg-emerald-950/20 border-emerald-500/30 text-emerald-100',
    badge: 'text-emerald-300 bg-emerald-500/15 border-emerald-500/30',
    label: () => 'Staged',
  },
  staged_and_library: {
    chip: 'bg-cyan-950/20 border-cyan-500/35 text-cyan-100',
    badge: 'text-cyan-300 bg-cyan-500/15 border-cyan-500/30',
    label: () => 'Staged + Plex',
  },
  library: {
    chip: 'bg-blue-950/20 border-blue-500/30 text-blue-100',
    badge: 'text-blue-300 bg-blue-500/15 border-blue-500/30',
    label: () => 'In Plex',
  },
};

const SEASON_CATEGORY_PALETTE = {
  plex: {
    fill: 'rgba(59, 130, 246, 0.16)',
    border: 'rgba(59, 130, 246, 0.45)',
    textClass: 'text-blue-200',
    checkClass: 'text-blue-400',
  },
  staged: {
    fill: 'rgba(16, 185, 129, 0.16)',
    border: 'rgba(16, 185, 129, 0.45)',
    textClass: 'text-emerald-200',
    checkClass: 'text-emerald-400',
  },
  duplicate: {
    fill: 'rgba(245, 158, 11, 0.18)',
    border: 'rgba(245, 158, 11, 0.50)',
    textClass: 'text-amber-200',
    checkClass: 'text-amber-400',
  },
  missing: {
    fill: 'rgba(100, 116, 139, 0.14)',
    border: 'rgba(100, 116, 139, 0.35)',
    textClass: 'text-slate-300',
    checkClass: 'text-slate-400',
  },
};

function getSeasonMarkerStyle(season) {
  const plexCount = season.library_episodes || 0;
  const dupCount = season.duplicate_episodes || 0;
  const stagedNonDupCount = Math.max(0, (season.staged_episodes || 0) - dupCount);
  const missingCount = season.missing_episodes || 0;

  const hasPlex = plexCount > 0;
  const hasStaged = stagedNonDupCount > 0;
  const hasDup = dupCount > 0;
  const hasMissing = missingCount > 0;

  const cats = [];
  const breakdown = [];
  if (hasPlex) {
    cats.push('plex');
    breakdown.push(`${plexCount} In Plex`);
  }
  if (hasStaged) {
    cats.push('staged');
    breakdown.push(`${stagedNonDupCount} Staged`);
  }
  if (hasDup) {
    cats.push('duplicate');
    breakdown.push(`${dupCount} ${dupCount === 1 ? 'Duplicate' : 'Duplicates'}`);
  }
  if (hasMissing) {
    cats.push('missing');
    breakdown.push(`${missingCount} Missing`);
  }

  const tooltip = breakdown.length > 0
    ? `Click to inspect Season ${season.season} (${breakdown.join(', ')})`
    : `Click to inspect Season ${season.season} episodes`;

  if (cats.length === 0) {
    return {
      style: {},
      className: 'bg-slate-900/80 border-slate-800 text-slate-300',
      checkClass: 'text-slate-400',
      tooltip,
    };
  }

  if (cats.length === 1) {
    const p = SEASON_CATEGORY_PALETTE[cats[0]];
    return {
      style: {
        backgroundColor: p.fill,
        borderColor: p.border,
      },
      className: p.textClass,
      checkClass: p.checkClass,
      tooltip,
    };
  }

  const fillStops = cats.map(c => SEASON_CATEGORY_PALETTE[c].fill).join(', ');
  const borderStops = cats.map(c => SEASON_CATEGORY_PALETTE[c].border).join(', ');
  const checkClass = hasDup
    ? 'text-amber-400'
    : (hasPlex && hasStaged)
    ? 'text-cyan-300'
    : SEASON_CATEGORY_PALETTE[cats[0]].checkClass;

  return {
    style: {
      backgroundImage: `linear-gradient(90deg, ${fillStops}), linear-gradient(90deg, #11161f, #11161f), linear-gradient(90deg, ${borderStops})`,
      backgroundOrigin: 'border-box',
      backgroundClip: 'padding-box, padding-box, border-box',
      borderColor: 'transparent',
    },
    className: 'text-white',
    checkClass,
    tooltip,
  };
}

export default function SeriesProgressCard({ seriesList }) {
  const [expandedByShow, setExpandedByShow] = useState({});
  const [seasonFilterByShow, setSeasonFilterByShow] = useState({});

  if (!seriesList || seriesList.length === 0) {
    return null;
  }

  const toggleTarget = (showTitle, target) => {
    setExpandedByShow(prev => ({
      ...prev,
      [showTitle]: prev[showTitle] === target ? null : target,
    }));
  };

  const setSeasonFilter = (showTitle, mode) => {
    setSeasonFilterByShow(prev => ({ ...prev, [showTitle]: mode }));
  };

  return (
    <div className="space-y-3 pt-1">
      {seriesList.map(series => {
        const showTitle = series.show_title;
        const total = Math.max(series.total_episodes || 0, 1);
        const seasonCount = series.total_seasons || (series.seasons || []).length;
        const libPct = Math.min(100, ((series.library_episodes || 0) / total) * 100);
        const stagedOnlyCount = Math.max(0, (series.covered_episodes || 0) - (series.library_episodes || 0));
        const stagedBarPct = Math.min(Math.max(0, 100 - libPct), (stagedOnlyCount / total) * 100);
        const expandedTarget = expandedByShow[showTitle] ?? null;
        const seasonFilter = seasonFilterByShow[showTitle] || 'all';
        const isComplete = (series.missing_episodes || 0) === 0;

        let drawerTitle = '';
        let drawerEpisodes = [];
        if (expandedTarget === 'all') {
          drawerTitle = `All Episodes Across All Seasons (${series.total_episodes})`;
          drawerEpisodes = (series.seasons || []).flatMap(s => s.episodes || []);
        } else if (expandedTarget === 'library') {
          drawerTitle = `In Plex Across All Seasons (${series.library_episodes})`;
          drawerEpisodes = (series.seasons || []).flatMap(s =>
            (s.episodes || []).filter(ep => Boolean(ep.in_library) || ep.status === 'library' || ep.status === 'staged_and_library')
          );
        } else if (expandedTarget === 'staged') {
          drawerTitle = `Staged Episodes Across All Seasons (${series.staged_episodes})`;
          drawerEpisodes = (series.seasons || []).flatMap(s =>
            (s.episodes || []).filter(ep => (ep.staged_copies || 0) > 0 || ep.status === 'staged' || ep.status === 'staged_and_library' || ep.status === 'duplicate')
          );
        } else if (expandedTarget === 'duplicate') {
          drawerTitle = `Duplicate Episodes Across All Seasons (${series.duplicate_episodes})`;
          drawerEpisodes = (series.seasons || []).flatMap(s =>
            (s.episodes || []).filter(ep => ep.status === 'duplicate' || (ep.staged_copies || 0) >= 2)
          );
        } else if (expandedTarget === 'missing') {
          drawerTitle = `Missing Episodes Across All Seasons (${series.missing_episodes})`;
          drawerEpisodes = (series.seasons || []).flatMap(s =>
            (s.episodes || []).filter(ep => ep.status === 'missing')
          );
        } else if (typeof expandedTarget === 'number') {
          const activeSeason = (series.seasons || []).find(s => s.season === expandedTarget);
          if (activeSeason) {
            drawerTitle = `Season ${activeSeason.season} (${activeSeason.covered_episodes}/${activeSeason.total_episodes})`;
            drawerEpisodes = seasonFilter === 'missing'
              ? (activeSeason.episodes || []).filter(ep => ep.status === 'missing')
              : (activeSeason.episodes || []);
          }
        }

        return (
          <div
            key={showTitle}
            className="bg-surface-950/80 border border-slate-800/90 rounded-xl overflow-hidden shadow-md"
          >
            {/* Header */}
            <div className="bg-slate-900/90 border-b border-slate-800 px-5 py-3">
              <div className="flex items-center justify-between gap-3 flex-wrap">
                <div className="flex items-center space-x-3 min-w-0">
                  <button
                    type="button"
                    onClick={() => toggleTarget(showTitle, 'all')}
                    className={`p-2 rounded-lg border text-purple-300 shrink-0 transition cursor-pointer ${
                      expandedTarget === 'all'
                        ? 'bg-purple-500/25 border-purple-400/70 ring-1 ring-purple-400/70'
                        : 'bg-purple-500/15 hover:bg-purple-500/25 border-purple-500/30 hover:border-purple-400/60'
                    }`}
                    title="Inspect all episodes across all seasons"
                  >
                    <Tv className="w-4 h-4" />
                  </button>
                  <div className="min-w-0">
                    <div className="flex items-center space-x-2 flex-wrap gap-y-1">
                      <span className="text-sm font-bold text-white tracking-wide">
                        {showTitle}
                        {series.year ? ` (${series.year})` : ''}
                      </span>
                      {series.library_episodes > 0 && (
                        <button
                          type="button"
                          onClick={() => toggleTarget(showTitle, 'library')}
                          className={`pill-blue cursor-pointer transition ${expandedTarget === 'library' ? 'ring-1 ring-blue-400/70 brightness-110' : 'hover:brightness-110'}`}
                          title="Inspect all episodes currently in your Plex TV library"
                        >
                          {series.library_episodes} In Plex
                        </button>
                      )}
                      <button
                        type="button"
                        onClick={() => toggleTarget(showTitle, 'staged')}
                        className={`pill-emerald cursor-pointer transition ${expandedTarget === 'staged' ? 'ring-1 ring-emerald-400/70 brightness-110' : 'hover:brightness-110'}`}
                        title="Inspect all staged episodes across every season"
                      >
                        {series.staged_episodes} Staged
                      </button>
                      {series.duplicate_episodes > 0 && (
                        <button
                          type="button"
                          onClick={() => toggleTarget(showTitle, 'duplicate')}
                          className={`pill-amber cursor-pointer transition ${expandedTarget === 'duplicate' ? 'ring-1 ring-amber-400/70 brightness-110' : 'hover:brightness-110'}`}
                          title="Inspect duplicate episodes across every season"
                        >
                          <Copy className="w-3 h-3 shrink-0" />
                          <span>{series.duplicate_episodes} {series.duplicate_episodes === 1 ? 'Duplicate' : 'Duplicates'}</span>
                        </button>
                      )}
                      {series.missing_episodes > 0 && (
                        <button
                          type="button"
                          onClick={() => toggleTarget(showTitle, 'missing')}
                          className={`pill-neutral cursor-pointer transition ${expandedTarget === 'missing' ? 'bg-slate-700/90 border-slate-500/80 text-white' : 'hover:bg-slate-700/80'}`}
                          title="Inspect all missing episodes across every season"
                        >
                          <AlertCircle className="w-3 h-3 shrink-0" />
                          <span>{series.missing_episodes} Missing</span>
                        </button>
                      )}
                    </div>
                    <p className="text-xs text-slate-400 mt-0.5">
                      {seasonCount} {seasonCount === 1 ? 'Season' : 'Seasons'} • {series.total_episodes} {series.total_episodes === 1 ? 'Episode' : 'Episodes'}
                    </p>
                  </div>
                </div>

                {isComplete && (
                  <div className="flex items-center space-x-2 shrink-0">
                    <span className="pill-emerald">
                      <CheckCircle2 className="w-3.5 h-3.5 shrink-0" />
                      <span>Complete Series ✓</span>
                    </span>
                  </div>
                )}
              </div>

              {/* Overall Progress Bar (blue = In Plex, emerald = Staged) */}
              <div className="h-1.5 rounded-full bg-slate-800 overflow-hidden flex mt-2.5" title={`In Plex: ${series.library_episodes} • Staged: ${series.staged_episodes} • Missing: ${series.missing_episodes}`}>
                {libPct > 0 && (
                  <div
                    className="h-full bg-blue-500 transition-all duration-300"
                    style={{ width: `${libPct}%` }}
                  />
                )}
                {stagedBarPct > 0 && (
                  <div
                    className="h-full bg-emerald-500 transition-all duration-300"
                    style={{ width: `${stagedBarPct}%` }}
                  />
                )}
              </div>
            </div>

            {/* Season Pills Strip */}
            <div className="px-5 py-2.5 flex flex-wrap items-center gap-2 bg-slate-950/40">
              {(series.seasons || []).map(season => {
                const isSelected = expandedTarget === season.season;
                const sComplete = season.missing_episodes === 0;
                const marker = getSeasonMarkerStyle(season);
                return (
                  <button
                    key={season.season}
                    type="button"
                    onClick={() => toggleTarget(showTitle, season.season)}
                    style={marker.style}
                    className={`flex items-center space-x-2 px-2.5 py-1 rounded-lg border text-xs font-mono transition cursor-pointer ${marker.className} ${
                      isSelected ? 'ring-1 ring-white/50 brightness-125 shadow-sm' : 'hover:brightness-110'
                    }`}
                    title={marker.tooltip}
                  >
                    <span className="font-bold">S{String(season.season).padStart(2, '0')}</span>
                    <span className="text-slate-300/80">
                      {season.covered_episodes}/{season.total_episodes}
                    </span>
                    {sComplete ? (
                      <CheckCircle2 className={`w-3.5 h-3.5 shrink-0 ${marker.checkClass}`} />
                    ) : (
                      <span className="text-[10px] text-slate-400 font-semibold">
                        -{season.missing_episodes}
                      </span>
                    )}
                    {season.duplicate_episodes > 0 && (
                      <span className="w-1.5 h-1.5 rounded-full bg-amber-400 shrink-0" title={`${season.duplicate_episodes} duplicate episode(s) in Season ${season.season}`} />
                    )}
                  </button>
                );
              })}
            </div>

            {/* Expandable Episode Drawer */}
            {expandedTarget !== null && (
              <div className="border-t border-slate-800/80 bg-slate-950/70 px-5 py-3 space-y-2.5">
                <div className="flex items-center justify-between flex-wrap gap-2">
                  <div className="flex items-center space-x-2.5 flex-wrap gap-y-1">
                    <span className="text-xs font-semibold text-white">{drawerTitle}</span>
                    {typeof expandedTarget === 'number' && (
                      <div className="inline-flex items-center rounded-md border border-slate-700/80 overflow-hidden text-[11px]">
                        <button
                          type="button"
                          onClick={() => setSeasonFilter(showTitle, 'all')}
                          className={`px-2 py-0.5 font-medium transition ${
                            seasonFilter === 'all' ? 'bg-slate-800 text-white' : 'bg-slate-950 text-slate-400 hover:text-white'
                          }`}
                        >
                          All
                        </button>
                        <button
                          type="button"
                          onClick={() => setSeasonFilter(showTitle, 'missing')}
                          className={`px-2 py-0.5 font-medium transition ${
                            seasonFilter === 'missing' ? 'bg-slate-700 text-white' : 'bg-slate-950 text-slate-400 hover:text-white'
                          }`}
                        >
                          Missing Only
                        </button>
                      </div>
                    )}
                  </div>

                  <div className="flex items-center space-x-3 text-[10px] font-mono text-slate-400">
                    <span className="flex items-center space-x-1"><span className="w-2 h-2 rounded-full bg-blue-400 inline-block" /><span>In Plex</span></span>
                    <span className="flex items-center space-x-1"><span className="w-2 h-2 rounded-full bg-emerald-400 inline-block" /><span>Staged</span></span>
                    <span className="flex items-center space-x-1"><span className="w-2 h-2 rounded-full bg-amber-400 inline-block" /><span>Duplicate</span></span>
                    <span className="flex items-center space-x-1"><span className="w-2 h-2 rounded-full bg-slate-400 inline-block" /><span>Missing</span></span>
                    <button
                      type="button"
                      onClick={() => toggleTarget(showTitle, expandedTarget)}
                      className="p-0.5 text-slate-400 hover:text-white rounded"
                      title="Close episode drawer"
                    >
                      <X className="w-3.5 h-3.5" />
                    </button>
                  </div>
                </div>

                {drawerEpisodes.length === 0 ? (
                  <p className="text-xs text-slate-400 py-2">
                    No matching episodes in this view.
                  </p>
                ) : (
                  <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-1.5 max-h-[48rem] overflow-y-auto custom-scrollbar pr-1">
                    {drawerEpisodes.map(ep => {
                      const st = STATUS_STYLE[ep.status] || STATUS_STYLE.missing;
                      const epCode = `S${String(ep.season).padStart(2, '0')}E${String(ep.episode).padStart(2, '0')}`;
                      const discHint = ep.disc_labels?.length ? ` • Discs: ${ep.disc_labels.join(', ')}` : '';
                      return (
                        <div
                          key={epCode}
                          className={`flex items-center justify-between gap-2 px-2.5 py-1.5 rounded-lg border text-xs ${st.chip}`}
                          title={`${epCode} - ${ep.title}${discHint}`}
                        >
                          <div className="flex items-center space-x-2 min-w-0">
                            <span className="font-mono font-bold text-[11px] shrink-0 opacity-90">{epCode}</span>
                            <span className="truncate text-[11px]">{ep.title}</span>
                          </div>
                          <span className={`px-1.5 py-0.5 rounded border text-[10px] font-mono font-semibold shrink-0 ${st.badge}`}>
                            {st.label(ep)}
                          </span>
                        </div>
                      );
                    })}
                  </div>
                )}
              </div>
            )}
          </div>
        );
      })}
    </div>
  );
}
