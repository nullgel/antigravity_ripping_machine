import React, { useState } from 'react';
import {
  Tv,
  Check,
  CheckCheck,
  CheckCircle2,
  Clock,
  AlertCircle,
  AlertTriangle,
  Copy,
  X,
  RefreshCw,
  Disc,
  RotateCcw,
} from 'lucide-react';
import {
  overrideDiscReleaseApi,
  refreshDiscReleaseApi,
  updatePlexShowOrderingApi,
} from '../../api/agrmApi';

const STATUS_STYLE = {
  missing: {
    chip: 'bg-slate-900/70 border-slate-700/70 text-slate-300',
    badge: 'text-slate-400 bg-slate-800/90 border-slate-700/80',
    label: () => 'Missing',
  },
  duplicate: {
    chip: 'bg-yellow-950/25 border-yellow-500/45 text-yellow-100',
    badge: 'text-yellow-300 bg-yellow-500/20 border-yellow-500/45',
    label: (ep) => `${ep.staged_copies}×`,
  },
  dropped_frames: {
    chip: 'bg-orange-950/30 border-orange-500/50 text-orange-100',
    badge: 'text-orange-300 bg-orange-500/20 border-orange-500/45',
    label: () => 'Check Frames',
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
    fill: 'rgba(234, 179, 8, 0.18)',
    border: 'rgba(234, 179, 8, 0.50)',
    textClass: 'text-yellow-200',
    checkClass: 'text-yellow-400',
  },
  dropped_frames: {
    fill: 'rgba(249, 115, 22, 0.22)',
    border: 'rgba(249, 115, 22, 0.60)',
    textClass: 'text-orange-200',
    checkClass: 'text-orange-400',
  },
  missing: {
    fill: 'rgba(115, 115, 115, 0.18)',
    border: 'rgba(115, 115, 115, 0.42)',
    textClass: 'text-slate-300',
    checkClass: 'text-slate-400',
  },
};

function getSeasonMarkerStyle(season) {
  const plexCount = season.library_episodes || 0;
  const dupCount = season.duplicate_episodes || 0;
  const droppedCount = season.dropped_frame_episodes || 0;
  const stagedNonDupCount = Math.max(0, (season.staged_episodes || 0) - dupCount - droppedCount);
  const missingCount = season.missing_episodes || 0;

  const hasPlex = plexCount > 0;
  const hasStaged = stagedNonDupCount > 0;
  const hasDropped = droppedCount > 0;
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
  if (hasDropped) {
    cats.push('dropped_frames');
    breakdown.push(`${droppedCount} Check Frames`);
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
  const checkClass = hasDropped
    ? 'text-orange-400'
    : hasDup
    ? 'text-yellow-400'
    : (hasPlex && hasStaged)
    ? 'text-cyan-300'
    : SEASON_CATEGORY_PALETTE[cats[0]].checkClass;

  return {
    style: {
      backgroundImage: `linear-gradient(90deg, ${fillStops}), linear-gradient(90deg, #17171a, #17171a), linear-gradient(90deg, ${borderStops})`,
      backgroundOrigin: 'border-box',
      backgroundClip: 'padding-box, padding-box, border-box',
      borderColor: 'transparent',
    },
    className: 'text-white',
    checkClass,
    tooltip,
  };
}

export default function SeriesProgressCard({
  seriesList,
  stagedByShowSeason = {},
  approvingSeasonKeys,
  isQueueBusy = false,
  onRequestApproveSeason,
  onSelectStagedEpisode,
  onRefreshSeriesProgress,
  onDismissSeries,
}) {
  const [expandedByShow, setExpandedByShow] = useState({});
  const [seasonFilterByShow, setSeasonFilterByShow] = useState({});
  const [showUnreleasedByShow, setShowUnreleasedByShow] = useState({});
  const [busyByShow, setBusyByShow] = useState({});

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

  const toggleShowUnreleased = (showTitle) => {
    setShowUnreleasedByShow(prev => ({ ...prev, [showTitle]: !prev[showTitle] }));
  };

  const handleRefreshDiscRelease = async (series) => {
    const showTitle = series.show_title;
    setBusyByShow(prev => ({ ...prev, [showTitle]: 'refresh' }));
    try {
      await refreshDiscReleaseApi({
        show_title: showTitle,
        year: series.year || null,
        seasons: (series.seasons || []).map(s => s.season),
      });
      await onRefreshSeriesProgress?.();
    } catch (err) {
      console.error('Failed to refresh disc release availability:', err);
    } finally {
      setBusyByShow(prev => ({ ...prev, [showTitle]: null }));
    }
  };

  const handleOverrideSeason = async (showTitle, season, onDisc) => {
    setBusyByShow(prev => ({ ...prev, [showTitle]: 'override' }));
    try {
      const res = await overrideDiscReleaseApi({
        show_title: showTitle,
        season,
        on_disc: onDisc,
      });
      if (res.ok && onDisc === false) {
        setShowUnreleasedByShow(prev => ({ ...prev, [showTitle]: true }));
      }
      await onRefreshSeriesProgress?.();
    } catch (err) {
      console.error('Failed to update season disc availability:', err);
    } finally {
      setBusyByShow(prev => ({ ...prev, [showTitle]: null }));
    }
  };

  const handleResetOverrides = async (showTitle) => {
    setBusyByShow(prev => ({ ...prev, [showTitle]: 'override' }));
    try {
      await overrideDiscReleaseApi({ show_title: showTitle, reset: true });
      await onRefreshSeriesProgress?.();
    } catch (err) {
      console.error('Failed to reset disc release overrides:', err);
    } finally {
      setBusyByShow(prev => ({ ...prev, [showTitle]: null }));
    }
  };

  const handleFixPlexOrdering = async (series) => {
    const showTitle = series.show_title;
    const po = series.plex_ordering;
    if (!po?.rating_key) return;
    setBusyByShow(prev => ({ ...prev, [showTitle]: 'plex_ordering' }));
    try {
      const res = await updatePlexShowOrderingApi({
        rating_key: po.rating_key,
        ordering: po.expected_ordering || 'tmdbAiring',
        refresh_metadata: true,
      });
      if (!res.ok) {
        const data = await res.json().catch(() => ({}));
        console.error('Failed to update Plex ordering:', data.detail || res.statusText);
      }
      await onRefreshSeriesProgress?.();
    } catch (err) {
      console.error('Failed to update Plex ordering:', err);
    } finally {
      setBusyByShow(prev => ({ ...prev, [showTitle]: null }));
    }
  };

  const handleDismiss = async (showTitle) => {
    if (!onDismissSeries) return;
    setBusyByShow(prev => ({ ...prev, [showTitle]: 'dismiss' }));
    try {
      await onDismissSeries(showTitle);
    } finally {
      setBusyByShow(prev => ({ ...prev, [showTitle]: null }));
    }
  };

  return (
    <div className="space-y-3 pt-1">
      {seriesList.map(series => {
        const showTitle = series.show_title;
        const allSeasons = series.seasons || [];
        const onDiscSeasons = allSeasons.filter(s => s.on_disc !== false);
        const unreleasedSeasons = allSeasons.filter(s => s.on_disc === false);
        const unreleasedCount = series.unreleased_seasons ?? unreleasedSeasons.length;
        const showUnreleased = Boolean(showUnreleasedByShow[showTitle]);
        const discRelease = series.disc_release || {};
        const isChecking = discRelease.status === 'checking' || busyByShow[showTitle] === 'refresh';
        const isOverriding = busyByShow[showTitle] === 'override';

        const total = Math.max(series.total_episodes || 0, 1);
        const seasonCount = series.total_seasons ?? onDiscSeasons.length;
        const libPct = Math.min(100, ((series.library_episodes || 0) / total) * 100);
        const stagedOnlyCount = Math.max(0, (series.covered_episodes || 0) - (series.library_episodes || 0));
        const stagedBarPct = Math.min(Math.max(0, 100 - libPct), (stagedOnlyCount / total) * 100);
        const expandedTarget = expandedByShow[showTitle] ?? null;
        const seasonFilter = seasonFilterByShow[showTitle] || 'all';
        const isComplete = (series.total_episodes || 0) > 0 && (series.missing_episodes || 0) === 0;

        let drawerTitle = '';
        let drawerEpisodes = [];
        let activeSeasonObj = null;

        if (expandedTarget === 'all') {
          drawerTitle = `All Episodes Across Disc Seasons (${series.total_episodes})`;
          drawerEpisodes = onDiscSeasons.flatMap(s => s.episodes || []);
        } else if (expandedTarget === 'library') {
          drawerTitle = `In Plex Across Disc Seasons (${series.library_episodes})`;
          drawerEpisodes = onDiscSeasons.flatMap(s =>
            (s.episodes || []).filter(ep => Boolean(ep.in_library) || ep.status === 'library' || ep.status === 'staged_and_library')
          );
        } else if (expandedTarget === 'staged') {
          drawerTitle = `Staged Episodes Across Disc Seasons (${series.staged_episodes})`;
          drawerEpisodes = onDiscSeasons.flatMap(s =>
            (s.episodes || []).filter(ep => (ep.staged_copies || 0) > 0 || ep.status === 'staged' || ep.status === 'staged_and_library' || ep.status === 'duplicate' || ep.status === 'dropped_frames')
          );
        } else if (expandedTarget === 'dropped_frames') {
          drawerTitle = `Episodes Needing Frame Check (${series.dropped_frame_episodes})`;
          drawerEpisodes = onDiscSeasons.flatMap(s =>
            (s.episodes || []).filter(ep => ep.status === 'dropped_frames' || Boolean(ep.has_dropped_frames))
          );
        } else if (expandedTarget === 'duplicate') {
          drawerTitle = `Duplicate Episodes Across Disc Seasons (${series.duplicate_episodes})`;
          drawerEpisodes = onDiscSeasons.flatMap(s =>
            (s.episodes || []).filter(ep => ep.status === 'duplicate' || (ep.staged_copies || 0) >= 2)
          );
        } else if (expandedTarget === 'missing') {
          drawerTitle = `Missing Episodes Across Disc Seasons (${series.missing_episodes})`;
          drawerEpisodes = onDiscSeasons.flatMap(s =>
            (s.episodes || []).filter(ep => ep.status === 'missing')
          );
        } else if (typeof expandedTarget === 'number') {
          activeSeasonObj = allSeasons.find(s => s.season === expandedTarget) || null;
          if (activeSeasonObj) {
            const offDiscTag = activeSeasonObj.on_disc === false ? ' • Not on Disc' : '';
            drawerTitle = `Season ${activeSeasonObj.season} (${activeSeasonObj.covered_episodes}/${activeSeasonObj.total_episodes})${offDiscTag}`;
            drawerEpisodes = seasonFilter === 'missing'
              ? (activeSeasonObj.episodes || []).filter(ep => ep.status === 'missing')
              : (activeSeasonObj.episodes || []);
          }
        }

        const refreshTooltip = discRelease.notes
          ? `Disc release info: ${discRelease.notes} Click to re-check.`
          : discRelease.status === 'checking'
          ? 'Checking physical disc release availability...'
          : 'Check which seasons were released on physical disc';

        const unreleasedTooltip = discRelease.notes
          ? `${discRelease.notes} Click to ${showUnreleased ? 'hide' : 'show'} seasons.`
          : `Click to ${showUnreleased ? 'hide' : 'show'} seasons marked not released on disc`;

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
                    className={`p-2 rounded-lg border text-white shrink-0 transition cursor-pointer ${
                      expandedTarget === 'all'
                        ? 'bg-white/15 border-white/50 ring-1 ring-white/50'
                        : 'bg-white/5 hover:bg-white/15 border-white/20 hover:border-white/40'
                    }`}
                    title="Inspect all episodes across tracked disc seasons"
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
                      {(series.staged_episodes || 0) > 0 && (
                        <button
                          type="button"
                          onClick={() => toggleTarget(showTitle, 'staged')}
                          className={`pill-emerald cursor-pointer transition ${expandedTarget === 'staged' ? 'ring-1 ring-emerald-400/70 brightness-110' : 'hover:brightness-110'}`}
                          title="Inspect all staged episodes across tracked disc seasons"
                        >
                          {series.staged_episodes} Staged
                        </button>
                      )}
                      {(series.dropped_frame_episodes || 0) > 0 && (
                        <button
                          type="button"
                          onClick={() => toggleTarget(showTitle, 'dropped_frames')}
                          className={`inline-flex items-center space-x-1.5 px-2.5 py-0.5 rounded-full text-[11px] font-mono font-semibold bg-orange-500/15 text-orange-300 border border-orange-500/45 cursor-pointer transition ${expandedTarget === 'dropped_frames' ? 'ring-1 ring-orange-400/70 brightness-110' : 'hover:brightness-110'}`}
                          title="Inspect staged episodes flagged for potential dropped frames"
                        >
                          <AlertTriangle className="w-3 h-3 shrink-0" />
                          <span>{series.dropped_frame_episodes} Check Frames</span>
                        </button>
                      )}
                      {series.duplicate_episodes > 0 && (
                        <button
                          type="button"
                          onClick={() => toggleTarget(showTitle, 'duplicate')}
                          className={`inline-flex items-center space-x-1.5 px-2.5 py-0.5 rounded-full text-[11px] font-mono font-semibold bg-yellow-500/15 text-yellow-300 border border-yellow-500/45 cursor-pointer transition ${expandedTarget === 'duplicate' ? 'ring-1 ring-yellow-400/70 brightness-110' : 'hover:brightness-110'}`}
                          title="Inspect duplicate episodes across tracked disc seasons"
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
                          title="Inspect all missing episodes across tracked disc seasons"
                        >
                          <AlertCircle className="w-3 h-3 shrink-0" />
                          <span>{series.missing_episodes} Missing</span>
                        </button>
                      )}
                      {unreleasedCount > 0 && (
                        <button
                          type="button"
                          onClick={() => toggleShowUnreleased(showTitle)}
                          className={`inline-flex items-center space-x-1.5 px-2.5 py-0.5 rounded-full text-[11px] font-medium border border-dashed cursor-pointer transition ${
                            showUnreleased
                              ? 'bg-slate-800/80 border-slate-500/80 text-slate-200'
                              : 'bg-slate-900/60 border-slate-700/80 text-slate-400 hover:text-slate-200 hover:border-slate-500/80'
                          }`}
                          title={unreleasedTooltip}
                        >
                          <Disc className="w-3 h-3 shrink-0 opacity-80" />
                          <span>{unreleasedCount} Not on Disc</span>
                        </button>
                      )}
                      {series.plex_ordering?.checked && (
                        series.plex_ordering.consistent ? (
                          <span
                            className="inline-flex items-center space-x-1 px-2 py-0.5 rounded-full text-[11px] font-medium bg-slate-800/70 border border-slate-700/80 text-slate-300"
                            title={
                              series.plex_ordering.in_plex
                                ? series.plex_ordering.show_setting
                                  ? `Plex show ordering set to ${series.plex_ordering.effective_label}`
                                  : `Inherited from Plex library default (${series.plex_ordering.library_default_label})`
                                : `Not in Plex yet — will inherit library default (${series.plex_ordering.library_default_label})`
                            }
                          >
                            <Check className="w-3 h-3 text-blue-400 shrink-0" />
                            <span>Plex: TMDB Aired</span>
                          </span>
                        ) : (
                          <span className="inline-flex items-center gap-1.5 flex-wrap">
                            <span
                              className="pill-amber"
                              title={`Plex episode ordering is ${series.plex_ordering.effective_label}; AGRM exports use ${series.plex_ordering.expected_label}`}
                            >
                              <AlertTriangle className="w-3 h-3 shrink-0" />
                              <span>Plex: {series.plex_ordering.effective_label}</span>
                            </span>
                            {series.plex_ordering.can_auto_fix && (
                              <button
                                type="button"
                                onClick={() => handleFixPlexOrdering(series)}
                                disabled={busyByShow[showTitle] === 'plex_ordering'}
                                className="inline-flex items-center px-2 py-0.5 rounded-full text-[10px] font-semibold bg-amber-600/90 hover:bg-amber-500 text-white border border-amber-400/40 cursor-pointer transition disabled:opacity-60 disabled:cursor-wait"
                                title="Update this show's episode ordering in Plex to The Movie Database (Aired)"
                              >
                                {busyByShow[showTitle] === 'plex_ordering' ? 'Switching...' : 'Switch to TMDB'}
                              </button>
                            )}
                          </span>
                        )
                      )}
                    </div>
                    <p className="text-xs text-slate-400 mt-0.5">
                      {seasonCount} {seasonCount === 1 ? 'Season' : 'Seasons'} • {series.total_episodes} {series.total_episodes === 1 ? 'Episode' : 'Episodes'}
                      {unreleasedCount > 0 ? ` • ${unreleasedCount} not released on disc` : ''}
                    </p>
                  </div>
                </div>

                <div className="flex items-center space-x-2 shrink-0">
                  {isComplete && (
                    <span className="pill-emerald">
                      <CheckCircle2 className="w-3.5 h-3.5 shrink-0" />
                      <span>Complete Series ✓</span>
                    </span>
                  )}
                  <button
                    type="button"
                    onClick={() => handleRefreshDiscRelease(series)}
                    disabled={isChecking}
                    className="p-1.5 rounded-lg border border-slate-700/70 bg-slate-800/60 text-slate-400 hover:text-white hover:border-slate-600 transition cursor-pointer disabled:opacity-60 disabled:cursor-wait"
                    title={refreshTooltip}
                  >
                    <RefreshCw className={`w-3.5 h-3.5 ${isChecking ? 'animate-spin' : ''}`} />
                  </button>
                  {(series.staged_episodes || 0) === 0 && onDismissSeries && (
                    <button
                      type="button"
                      onClick={() => handleDismiss(showTitle)}
                      disabled={busyByShow[showTitle] === 'dismiss'}
                      className="p-1.5 rounded-lg border border-slate-700/70 bg-slate-800/60 text-slate-400 hover:text-white hover:border-slate-500 transition cursor-pointer disabled:opacity-60"
                      title={`Close tracker for ${showTitle}`}
                    >
                      <X className="w-3.5 h-3.5" />
                    </button>
                  )}
                </div>
              </div>

              {/* Overall Progress Bar (blue = In Plex, emerald = Staged) */}
              <div className="h-1.5 rounded-full bg-slate-800 overflow-hidden flex mt-2.5" title={`In Plex: ${series.library_episodes} • Staged: ${series.staged_episodes} • Missing: ${series.missing_episodes}`}>
                {libPct > 0 && (
                  <div
                    className="h-full bg-blue-500 transition-[width] duration-300"
                    style={{ width: `${libPct}%` }}
                  />
                )}
                {stagedBarPct > 0 && (
                  <div
                    className="h-full bg-emerald-500 transition-[width] duration-300"
                    style={{ width: `${stagedBarPct}%` }}
                  />
                )}
              </div>
            </div>

            {/* Season Pills Strip */}
            <div className="px-5 py-2.5 flex flex-wrap items-center gap-2 bg-slate-950/40">
              {onDiscSeasons.map(season => {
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
                    {(season.dropped_frame_episodes || 0) > 0 && (
                      <span className="w-1.5 h-1.5 rounded-full bg-orange-400 shrink-0" title={`${season.dropped_frame_episodes} episode(s) need frame check in Season ${season.season}`} />
                    )}
                    {season.duplicate_episodes > 0 && (
                      <span className="w-1.5 h-1.5 rounded-full bg-yellow-400 shrink-0" title={`${season.duplicate_episodes} duplicate episode(s) in Season ${season.season}`} />
                    )}
                  </button>
                );
              })}

              {showUnreleased && unreleasedSeasons.map(season => {
                const isSelected = expandedTarget === season.season;
                const sourceLabel = season.disc_status_source === 'manual_excluded'
                  ? 'Manually marked not on disc'
                  : 'No known physical disc release';
                return (
                  <button
                    key={season.season}
                    type="button"
                    onClick={() => toggleTarget(showTitle, season.season)}
                    className={`flex items-center space-x-2 px-2.5 py-1 rounded-lg border border-dashed text-xs font-mono transition cursor-pointer bg-slate-900/40 border-slate-700/80 text-slate-500 opacity-75 hover:opacity-100 hover:border-slate-500 ${
                      isSelected ? 'ring-1 ring-white/40 opacity-100 text-slate-300' : ''
                    }`}
                    title={`Season ${season.season} — ${sourceLabel}. Click to inspect or re-include.`}
                  >
                    <span className="font-bold">S{String(season.season).padStart(2, '0')}</span>
                    <span className="text-[10px] text-slate-500">No Disc</span>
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
                    {activeSeasonObj && (
                      <>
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

                        <button
                          type="button"
                          disabled={isOverriding}
                          onClick={() =>
                            handleOverrideSeason(
                              showTitle,
                              activeSeasonObj.season,
                              activeSeasonObj.on_disc === false,
                            )
                          }
                          className="inline-flex items-center space-x-1 px-2 py-0.5 rounded-md border border-slate-700/80 bg-slate-900/80 hover:bg-slate-800 text-[11px] font-medium text-slate-300 hover:text-white transition cursor-pointer disabled:opacity-50"
                          title={
                            activeSeasonObj.on_disc === false
                              ? `Include Season ${activeSeasonObj.season} back in the tracker`
                              : `Exclude Season ${activeSeasonObj.season} as not released on physical disc`
                          }
                        >
                          <Disc className="w-3 h-3 shrink-0" />
                          <span>
                            {activeSeasonObj.on_disc === false ? 'Include in Tracker' : 'Mark Not on Disc'}
                          </span>
                        </button>

                        {(() => {
                          const seasonKey = `${(showTitle || '').toLowerCase().replace(/[^a-z0-9]/g, '')}::${Number(activeSeasonObj.season)}`;
                          const seasonStaged = stagedByShowSeason?.[seasonKey] || { totalCount: 0, readyTracks: [], encodingCount: 0 };
                          const isSeasonApproving = Boolean(approvingSeasonKeys && approvingSeasonKeys.has(seasonKey));
                          if (!onRequestApproveSeason || seasonStaged.totalCount === 0) return null;
                          const isReadyZero = seasonStaged.readyTracks.length === 0;
                          return (
                            <button
                              type="button"
                              disabled={isQueueBusy || isSeasonApproving || isReadyZero}
                              onClick={() =>
                                onRequestApproveSeason({
                                  showTitle,
                                  season: activeSeasonObj.season,
                                  tracks: seasonStaged.readyTracks,
                                })
                              }
                              className="inline-flex items-center space-x-1 px-2.5 py-0.5 rounded-md border text-[11px] font-semibold transition cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed bg-emerald-600/20 hover:bg-emerald-600/35 border-emerald-500/40 text-emerald-200 hover:text-white"
                              title={
                                isReadyZero
                                  ? `Waiting for encoding and Auto AI Match to finish on Season ${activeSeasonObj.season}`
                                  : seasonStaged.encodingCount > 0
                                  ? `Approve and export ${seasonStaged.readyTracks.length} ready staged track(s) in Season ${activeSeasonObj.season} to Plex (${seasonStaged.encodingCount} track(s) still encoding will be skipped)`
                                  : `Approve and export all ${seasonStaged.readyTracks.length} staged track(s) in Season ${activeSeasonObj.season} to Plex`
                              }
                            >
                              {isReadyZero && !isSeasonApproving ? (
                                <Clock className="w-3 h-3 shrink-0" />
                              ) : (
                                <CheckCheck className={`w-3 h-3 shrink-0 ${isSeasonApproving ? 'animate-pulse' : ''}`} />
                              )}
                              <span>
                                {isSeasonApproving
                                  ? 'Exporting...'
                                  : `Approve Season (${seasonStaged.readyTracks.length})`}
                              </span>
                            </button>
                          );
                        })()}

                        {discRelease.has_manual_overrides && (
                          <button
                            type="button"
                            disabled={isOverriding}
                            onClick={() => handleResetOverrides(showTitle)}
                            className="inline-flex items-center space-x-1 px-2 py-0.5 rounded-md border border-slate-700/70 bg-transparent hover:bg-slate-800/80 text-[11px] font-medium text-slate-400 hover:text-slate-200 transition cursor-pointer disabled:opacity-50"
                            title="Reset manual disc-release overrides back to automatic detection"
                          >
                            <RotateCcw className="w-3 h-3 shrink-0" />
                            <span>Reset Overrides</span>
                          </button>
                        )}
                      </>
                    )}
                  </div>

                  <div className="flex items-center space-x-3 text-[10px] text-slate-400">
                    <span className="flex items-center space-x-1"><span className="w-2 h-2 rounded-full bg-blue-400 inline-block" /><span>In Plex</span></span>
                    <span className="flex items-center space-x-1"><span className="w-2 h-2 rounded-full bg-emerald-400 inline-block" /><span>Staged</span></span>
                    <span className="flex items-center space-x-1"><span className="w-2 h-2 rounded-full bg-orange-400 inline-block" /><span>Check Frames</span></span>
                    <span className="flex items-center space-x-1"><span className="w-2 h-2 rounded-full bg-yellow-400 inline-block" /><span>Duplicate</span></span>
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

                {discRelease.notes && (activeSeasonObj?.on_disc === false || showUnreleased) && (
                  <p className="text-[11px] text-slate-400 flex items-center space-x-1.5">
                    <Disc className="w-3 h-3 shrink-0 opacity-75" />
                    <span>{discRelease.notes}</span>
                  </p>
                )}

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
                      const anomHint = ep.anomaly_summary ? ` • ${ep.anomaly_summary}` : '';
                      const isJumpable = Boolean(
                        onSelectStagedEpisode &&
                        ((ep.staged_track_ids && ep.staged_track_ids.length > 0) || (ep.staged_copies || 0) > 0)
                      );
                      const tooltip = `${epCode} - ${ep.title}${discHint}${anomHint}${isJumpable ? ' • Click to jump to track in Staging Queue' : ''}`;
                      if (isJumpable) {
                        return (
                          <button
                            key={epCode}
                            type="button"
                            onClick={() =>
                              onSelectStagedEpisode({
                                showTitle,
                                season: ep.season,
                                episode: ep.episode,
                                trackIds: ep.staged_track_ids || [],
                              })
                            }
                            className={`w-full text-left flex items-center justify-between gap-2 px-2.5 py-1.5 rounded-lg border text-xs cursor-pointer hover:brightness-125 hover:ring-1 hover:ring-white/30 transition ${st.chip}`}
                            title={tooltip}
                          >
                            <div className="flex items-center space-x-2 min-w-0">
                              <span className="font-mono font-bold text-[11px] shrink-0 opacity-90">{epCode}</span>
                              <span className="truncate text-[11px]">{ep.title}</span>
                            </div>
                            <span className={`px-1.5 py-0.5 rounded border text-[10px] font-mono font-semibold shrink-0 ${st.badge}`}>
                              {st.label(ep)}
                            </span>
                          </button>
                        );
                      }
                      return (
                        <div
                          key={epCode}
                          className={`flex items-center justify-between gap-2 px-2.5 py-1.5 rounded-lg border text-xs ${st.chip}`}
                          title={tooltip}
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
