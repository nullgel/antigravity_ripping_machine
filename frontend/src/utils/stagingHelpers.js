export function sanitizeFilename(name) {
  if (!name) return '';
  return name.replace(/[\\/*?:"<>|]/g, '').trim();
}

export function combineEpisodeTitles(title1, title2, isMulti = false) {
  if (!title1) return '';
  const clean1 = sanitizeFilename(title1);
  if (!title2) {
    return isMulti ? `${clean1} (Parts 1 & 2)` : clean1;
  }
  const clean2 = sanitizeFilename(title2);
  const patt = /[\s,\-_(\[]+(?:part|pt)[\s.:_-]*[12iIvV]+[\s)\]]*$/i;
  const base1 = clean1.replace(patt, '').replace(/[\s:,\-_]+$/, '').trim();
  const base2 = clean2.replace(patt, '').replace(/[\s:,\-_]+$/, '').trim();

  if (base1 && base1.toLowerCase() === base2.toLowerCase()) {
    return `${base1} (Parts 1 & 2)`;
  } else if (clean1.toLowerCase() === clean2.toLowerCase()) {
    return `${clean1} (Parts 1 & 2)`;
  } else {
    return `${clean1} & ${clean2}`;
  }
}

export function getDiscMediaFormat(track) {
  const raw = ((track?.disc_type || '') + ' ' + (track?.active_profile || '') + ' ' + (track?.disc_label || '')).toUpperCase();
  if (raw.includes('4K') || raw.includes('UHD') || track?.disc_type === '4K') {
    return '4K';
  }
  if (raw.includes('BD') || raw.includes('BLURAY') || raw.includes('BLU-RAY')) {
    return 'BD';
  }
  if (raw.includes('DVD') || track?.disc_type === 'DVD') {
    return 'DVD';
  }
  return 'UNKNOWN';
}

export function getStagingProfileInfo(track) {
  const profileId = track?.active_profile;
  const profileName = track?.profile_name;
  if (!profileId && !profileName) {
    return null;
  }
  switch (profileId) {
    case 'dvd_animation':
      return {
        label: 'Animation (CPU)',
        icon: 'sparkles',
        title: profileName || 'DVD: Animation (CPU x265)',
      };
    case 'dvd_live_action':
      return {
        label: 'Live Action (CPU)',
        icon: 'film',
        title: profileName || 'DVD: Live Action (CPU x265)',
      };
    case 'bluray_animation':
      return {
        label: 'Animation (GPU)',
        icon: 'sparkles',
        title: profileName || 'Blu-ray: Animation & CGI (10-bit NVENC)',
      };
    case 'bluray_live_action':
      return {
        label: 'Live Action (GPU)',
        icon: 'zap',
        title: profileName || 'Blu-ray: Live Action (NVIDIA NVENC)',
      };
    case 'bluray_archival':
      return {
        label: 'Archival (CPU)',
        icon: 'cpu',
        title: profileName || 'Blu-ray: Archival (CPU x265)',
      };
    case 'uhd_4k':
      return {
        label: 'Remux Passthrough',
        icon: 'zap',
        title: profileName || '4K UHD: Remux Passthrough (Original Quality)',
      };
    case 'uhd_4k_compressed':
      return {
        label: 'Compressed (GPU)',
        icon: 'zap',
        title: profileName || '4K UHD: Compressed (NVIDIA NVENC 2160p)',
      };
    default:
      return {
        label: profileName || profileId,
        icon: 'cpu',
        title: profileName || profileId,
      };
  }
}

export function formatDestinationPreview(track, formOverride = null) {
  const mediaType = (formOverride?.media_type || track.media_type || 'tv').toLowerCase();
  const rawShow = (formOverride?.show_title !== undefined ? formOverride.show_title : (track.canonical_show || 'Unknown Title')).trim();
  const show = sanitizeFilename(rawShow);
  const year = formOverride?.year !== undefined && formOverride?.year !== null && formOverride?.year !== ''
    ? formOverride.year
    : track.year;
  const yearStr = year ? ` (${year})` : '';

  if (mediaType === 'movie') {
    const isExtra = formOverride
      ? Boolean(formOverride.is_extra)
      : Boolean(track.canonical_title && track.canonical_title !== track.canonical_show && track.canonical_title.toLowerCase() !== 'movie');
    const extraTitle = sanitizeFilename((formOverride?.episode_title !== undefined ? formOverride.episode_title : track.canonical_title || '').trim());
    if (isExtra && extraTitle && extraTitle.toLowerCase() !== show.toLowerCase()) {
      return `Movies/${show}${yearStr} - ${extraTitle}-featurette.mkv`;
    }
    if (getDiscMediaFormat(track) === '4K') {
      return `Movies/${show}${yearStr} - 4K.mkv`;
    }
    return `Movies/${show}${yearStr}.mkv`;
  } else {
    const season = formOverride?.season !== undefined ? formOverride.season : (track.canonical_season || 1);
    const ep = formOverride?.episode !== undefined ? formOverride.episode : track.canonical_episode;
    const epTitle = (formOverride?.episode_title !== undefined ? formOverride.episode_title : (track.canonical_title || (ep ? `Episode ${ep}` : 'Special Feature'))).trim();
    const sStr = String(season || 1).padStart(2, '0');
    const secondEp = formOverride?.second_episode !== undefined ? formOverride.second_episode : track.second_episode;
    const secondTitle = formOverride?.second_title !== undefined ? formOverride.second_title : track.second_title;

    if (ep === null || ep === undefined || ep === '') {
      const cleanExtra = sanitizeFilename(epTitle || 'Special Feature');
      return `Television/${show}${yearStr}/Season ${sStr}/${show} - ${cleanExtra}-featurette.mkv`;
    }
    const eStr = `E${String(ep).padStart(2, '0')}`;
    if (secondEp) {
      const secondStr = `-E${String(secondEp).padStart(2, '0')}`;
      const combinedTitle = combineEpisodeTitles(epTitle, secondTitle, true);
      return `Television/${show}${yearStr}/Season ${sStr}/${show} - S${sStr}${eStr}${secondStr} - ${combinedTitle}.mkv`;
    }
    const cleanTitle = sanitizeFilename(epTitle || `Episode ${ep}`);
    return `Television/${show}${yearStr}/Season ${sStr}/${show} - S${sStr}${eStr} - ${cleanTitle}.mkv`;
  }
}

export function isPlaceholderTitle(title) {
  return /^(Episode\s+\d+)$/i.test((title || '').trim());
}

export function groupAndDeduplicateTracks(tracks) {
  const jobsByLabel = {};
  for (const track of tracks) {
    const label = track.disc_label || 'Unlabeled Disc';
    if (!jobsByLabel[label]) {
      jobsByLabel[label] = new Set();
    }
    if (track.job_id) {
      jobsByLabel[label].add(track.job_id);
    }
  }

  const discs = {};
  for (const track of tracks) {
    const rawLabel = track.disc_label || 'Unlabeled Disc';
    const isMultiJob = (jobsByLabel[rawLabel]?.size || 0) > 1;
    const groupKey = isMultiJob ? `${rawLabel}__${track.job_id}` : rawLabel;
    if (!discs[groupKey]) {
      discs[groupKey] = [];
    }
    discs[groupKey].push(track);
  }

  for (const groupKey in discs) {
    const seenIds = new Set();
    const sorted = [...discs[groupKey]].sort((a, b) => {
      const timeDiff = (b.created_at || '').localeCompare(a.created_at || '');
      if (timeDiff !== 0) return timeDiff;
      return (b.id || '').localeCompare(a.id || '');
    });

    const uniqueTracks = [];
    for (const t of sorted) {
      if (t.id && seenIds.has(t.id)) continue;
      if (t.id) seenIds.add(t.id);
      uniqueTracks.push(t);
    }

    uniqueTracks.sort((a, b) => {
      const hasEpA = a.canonical_episode !== null && a.canonical_episode !== undefined;
      const hasEpB = b.canonical_episode !== null && b.canonical_episode !== undefined;
      if (hasEpA && hasEpB) {
        const seasonDiff = (a.canonical_season || 1) - (b.canonical_season || 1);
        if (seasonDiff !== 0) return seasonDiff;
        if (a.canonical_episode !== b.canonical_episode) {
          return a.canonical_episode - b.canonical_episode;
        }
      }
      const idxDiff = (a.track_index || 0) - (b.track_index || 0);
      if (idxDiff !== 0) return idxDiff;
      return (a.id || '').localeCompare(b.id || '');
    });

    discs[groupKey] = uniqueTracks;
  }

  return { discs, jobsByLabel };
}

export function formatTrackDuration(seconds) {
  const sec = Number(seconds);
  if (!Number.isFinite(sec) || sec <= 0) return '';
  const mins = Math.floor(sec / 60);
  const rem = Math.round(sec % 60);
  if (mins >= 60) {
    return `${Math.floor(mins / 60)}h ${mins % 60}m`;
  }
  return `${mins}:${String(rem).padStart(2, '0')}`;
}

export function computeDuplicateTracksMap(tracks) {
  const keyToEntries = new Map();
  const normShow = (s) => (s || '').toLowerCase().replace(/[^a-z0-9]/g, '');

  for (const track of (tracks || [])) {
    if (!track?.id) continue;
    const showKey = normShow(track.canonical_show);
    if (!showKey) continue;

    const mediaType = (track.media_type || 'tv').toLowerCase();
    const keys = [];

    if (mediaType === 'movie') {
      const isExtra = Boolean(
        track.canonical_title &&
        track.canonical_title !== track.canonical_show &&
        track.canonical_title.toLowerCase() !== 'movie'
      );
      if (!isExtra) {
        const yearStr = track.year ? ` (${track.year})` : '';
        keys.push({
          key: `movie:${showKey}:${track.year || ''}`,
          label: `${track.canonical_show || ''}${yearStr}`,
        });
      }
    } else {
      const season = track.canonical_season || 1;
      const sStr = String(season).padStart(2, '0');
      if (track.canonical_episode !== null && track.canonical_episode !== undefined) {
        keys.push({
          key: `tv:${showKey}:S${season}:E${track.canonical_episode}`,
          label: `S${sStr}E${String(track.canonical_episode).padStart(2, '0')}`,
        });
      }
      if (track.second_episode !== null && track.second_episode !== undefined) {
        keys.push({
          key: `tv:${showKey}:S${season}:E${track.second_episode}`,
          label: `S${sStr}E${String(track.second_episode).padStart(2, '0')}`,
        });
      }
    }

    for (const { key, label } of keys) {
      if (!keyToEntries.has(key)) {
        keyToEntries.set(key, { label, tracksById: new Map() });
      }
      keyToEntries.get(key).tracksById.set(track.id, track);
    }
  }

  const duplicateMap = {};
  let duplicateEpisodeCount = 0;

  for (const { label, tracksById } of keyToEntries.values()) {
    if (tracksById.size < 2) continue;
    duplicateEpisodeCount += 1;
    const collidingList = Array.from(tracksById.values());

    for (const track of collidingList) {
      if (!duplicateMap[track.id]) {
        duplicateMap[track.id] = {
          collisionLabels: [],
          peersById: new Map(),
        };
      }
      const entry = duplicateMap[track.id];
      if (!entry.collisionLabels.includes(label)) {
        entry.collisionLabels.push(label);
      }
      for (const peer of collidingList) {
        if (peer.id !== track.id && !entry.peersById.has(peer.id)) {
          entry.peersById.set(peer.id, peer);
        }
      }
    }
  }

  for (const id of Object.keys(duplicateMap)) {
    const entry = duplicateMap[id];
    const selfTrack = (tracks || []).find(t => t.id === id);
    const peers = Array.from(entry.peersById.values());
    const sameDiscPeers = peers.filter(p => p.job_id === selfTrack?.job_id);
    const crossDiscPeers = peers.filter(p => p.job_id !== selfTrack?.job_id);
    duplicateMap[id] = {
      collisionLabels: entry.collisionLabels,
      peers,
      sameDiscPeers,
      crossDiscPeers,
    };
  }

  return {
    duplicateMap,
    duplicateTrackCount: Object.keys(duplicateMap).length,
    duplicateEpisodeCount,
  };
}

const NON_AI_REASONING_MARKERS = [
  'split from marathon track',
  'default sequential',
  'manual',
  'restored from',
  'catalog',
  'box set',
  'boxset',
  'bonus / extra track',
  'track exceeded season episode count',
  'auto-detected redundant',
  'duplicate dvd title cut',
  'excluded duplicate cut',
  'excluded 2-episode compilation',
  'track duration',
  'matched paired segments',
  'deterministic',
  'tvmaze',
  'tmdb',
  'pre-transcode ai triage',
];

export function isTrackAiMatched(track) {
  if (!track) return false;
  const title = (track.canonical_title || '').trim();
  const reasoning = (track.reasoning || '').trim();
  const reasoningLow = reasoning.toLowerCase();

  if (
    isPlaceholderTitle(title) ||
    title.startsWith('Unsplit Episode') ||
    title.startsWith('Unknown Episode') ||
    title.startsWith('Special Feature') ||
    reasoning.includes('Split from marathon track') ||
    reasoning.includes('Default sequential assignment')
  ) {
    return false;
  }

  if (track.ai_matched) return true;
  if (!reasoningLow) return false;
  return !NON_AI_REASONING_MARKERS.some(marker => reasoningLow.includes(marker));
}

export function partitionDiscTracksByDuplicates(discTracks, duplicateMap) {
  const ordered = discTracks || [];
  if (ordered.length === 0) {
    return { duplicateGroups: [], regularTracks: [] };
  }

  const orderIndex = new Map();
  const byId = new Map();
  ordered.forEach((t, idx) => {
    if (t?.id) {
      byId.set(t.id, t);
      orderIndex.set(t.id, idx);
    }
  });

  // Build symmetric adjacency map of same-disc duplicate peers present on this disc card
  const adj = new Map();
  for (const t of ordered) {
    if (!t?.id) continue;
    const peers = duplicateMap?.[t.id]?.sameDiscPeers || [];
    for (const peer of peers) {
      if (!peer?.id || peer.id === t.id || !byId.has(peer.id)) continue;
      if (!adj.has(t.id)) adj.set(t.id, new Set());
      if (!adj.has(peer.id)) adj.set(peer.id, new Set());
      adj.get(t.id).add(peer.id);
      adj.get(peer.id).add(t.id);
    }
  }

  const visited = new Set();
  const duplicateGroups = [];
  const groupedIds = new Set();

  for (const t of ordered) {
    if (!t?.id || visited.has(t.id)) continue;
    const neighbors = adj.get(t.id);
    if (!neighbors || neighbors.size === 0) continue;

    // BFS connected component so overlapping 2-part / split duplicates group together
    const component = [];
    const queue = [t.id];
    visited.add(t.id);
    while (queue.length > 0) {
      const currId = queue.shift();
      component.push(byId.get(currId));
      for (const nextId of (adj.get(currId) || [])) {
        if (!visited.has(nextId)) {
          visited.add(nextId);
          queue.push(nextId);
        }
      }
    }

    if (component.length < 2) continue;
    component.sort((a, b) => (orderIndex.get(a.id) ?? 0) - (orderIndex.get(b.id) ?? 0));
    component.forEach(item => groupedIds.add(item.id));

    const labelCounts = new Map();
    const titles = [];
    const seenTitles = new Set();
    let hasCrossDiscPeers = false;

    for (const item of component) {
      const info = duplicateMap?.[item.id];
      if ((info?.crossDiscPeers?.length || 0) > 0) {
        hasCrossDiscPeers = true;
      }
      for (const lbl of (info?.collisionLabels || [])) {
        labelCounts.set(lbl, (labelCounts.get(lbl) || 0) + 1);
      }
      for (const rawTitle of [item.canonical_title, item.second_title]) {
        const cleanTitle = (rawTitle || '').trim();
        if (!cleanTitle || isPlaceholderTitle(cleanTitle)) continue;
        const low = cleanTitle.toLowerCase();
        if (!seenTitles.has(low)) {
          seenTitles.add(low);
          titles.push(cleanTitle);
        }
      }
    }

    const sharedLabels = Array.from(labelCounts.entries())
      .filter(([, count]) => count >= 2)
      .map(([lbl]) => lbl);
    const collisionLabels = (sharedLabels.length > 0 ? sharedLabels : Array.from(labelCounts.keys()))
      .sort((a, b) => a.localeCompare(b, undefined, { numeric: true }));

    duplicateGroups.push({
      id: `dup_${component.map(item => item.id).join('_')}`,
      tracks: component,
      collisionLabels,
      episodeTitles: titles,
      hasCrossDiscPeers,
    });
  }

  const regularTracks = ordered.filter(t => !t?.id || !groupedIds.has(t.id));
  return { duplicateGroups, regularTracks };
}

function scoreTrackForRecommendation(track) {
  const chCount = track?.chapter_count;
  const hasChapters = typeof chCount === 'number'
    ? (chCount > 0 ? 1 : -1)
    : 0;
  const srcLow = String(track?.source_file || '').trim().toLowerCase();
  const mplsRank = /^0*800\.mpls$/.test(srcLow)
    ? 2
    : srcLow.endsWith('.mpls')
    ? 1
    : 0;
  const audioChannels = Number(track?.audio_channels || 0);
  const duration = Number(track?.duration_seconds || 0);
  const fileSize = Number(track?.file_size_bytes || 0);
  return {
    hasChapters,
    chapterCount: typeof chCount === 'number' ? chCount : -1,
    mplsRank,
    audioChannels,
    duration,
    fileSize,
  };
}

function compareRecommendationScores(a, b) {
  const keys = ['hasChapters', 'mplsRank', 'audioChannels', 'duration', 'fileSize'];
  for (const k of keys) {
    if (a[k] !== b[k]) return a[k] - b[k];
  }
  return 0;
}

export function analyzeDuplicateGroupRecommendations(tracks, { isMovie = false } = {}) {
  const list = (tracks || []).filter(t => Boolean(t?.id));
  if (list.length < 2) return {};

  const scored = list.map(t => ({ track: t, score: scoreTrackForRecommendation(t) }));
  scored.sort((a, b) => compareRecommendationScores(b.score, a.score));

  const best = scored[0];
  const hasMeaningfulEdge = scored.slice(1).some(peer => {
    const sB = best.score;
    const sP = peer.score;
    if (sB.hasChapters !== sP.hasChapters) return true;
    if (sB.mplsRank !== sP.mplsRank) return true;
    if (sB.audioChannels !== sP.audioChannels) return true;
    if (Math.abs(sB.duration - sP.duration) > 15) return true;
    if (sP.fileSize > 0 && sB.fileSize > sP.fileSize * 1.05) return true;
    return false;
  });
  if (!hasMeaningfulEdge) return {};

  const winTraits = [];
  if (best.score.chapterCount > 0) winTraits.push(`${best.score.chapterCount} ch`);
  if (best.track.audio_summary) winTraits.push(best.track.audio_summary);
  if (best.track.source_file) winTraits.push(best.track.source_file);

  const result = {
    [best.track.id]: {
      isRecommended: true,
      badgeLabel: isMovie ? 'Recommended Feature' : 'Recommended Copy',
      reason: winTraits.join(' • '),
    },
  };

  for (const peer of scored.slice(1)) {
    const pTrack = peer.track;
    const pScore = peer.score;
    const reasons = [];

    if (pScore.chapterCount === 0 && best.score.chapterCount > 0) {
      reasons.push('0 chapters — raw stream duplicate');
    } else if (best.score.mplsRank > pScore.mplsRank && pTrack.source_file) {
      reasons.push(`Stream source (${pTrack.source_file})`);
    }

    const durDiff = best.score.duration - pScore.duration;
    if (durDiff > 30) {
      const pDurStr = formatTrackDuration(pScore.duration);
      const bDurStr = formatTrackDuration(best.score.duration);
      reasons.push(`Shorter (${pDurStr} vs ${bDurStr})`);
    }

    if (best.score.audioChannels > 0 && pScore.audioChannels > 0 && best.score.audioChannels > pScore.audioChannels) {
      reasons.push(pTrack.audio_summary || `${pScore.audioChannels}ch audio`);
    }

    if (reasons.length === 0) {
      if (best.score.chapterCount > pScore.chapterCount && pScore.chapterCount >= 0) {
        reasons.push(`Fewer chapters (${pScore.chapterCount} vs ${best.score.chapterCount})`);
      } else if (pScore.fileSize > 0 && best.score.fileSize > pScore.fileSize) {
        reasons.push('Smaller file size');
      }
    }

    if (isMovie && durDiff > 600 && !reasons.some(r => r.includes('raw stream'))) {
      reasons.push('likely extra');
    }

    result[pTrack.id] = {
      isRecommended: false,
      badgeLabel: null,
      reason: reasons.join(' • '),
    };
  }

  return result;
}
