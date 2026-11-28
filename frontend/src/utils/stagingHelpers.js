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
    const seen = new Map();
    const sorted = [...discs[groupKey]].sort((a, b) => {
      const timeDiff = (b.created_at || '').localeCompare(a.created_at || '');
      if (timeDiff !== 0) return timeDiff;
      return (b.id || '').localeCompare(a.id || '');
    });

    const uniqueTracks = [];
    for (const t of sorted) {
      const key = t.canonical_episode !== null && t.canonical_episode !== undefined
        ? `ep_${t.canonical_season || 1}_${t.canonical_episode}`
        : `track_${t.track_index}_${t.raw_filename}`;

      if (!seen.has(key)) {
        seen.set(key, true);
        uniqueTracks.push(t);
      }
    }

    uniqueTracks.sort((a, b) => {
      if (a.canonical_episode && b.canonical_episode) {
        const seasonDiff = (a.canonical_season || 1) - (b.canonical_season || 1);
        if (seasonDiff !== 0) return seasonDiff;
        if (a.canonical_episode !== b.canonical_episode) {
          return a.canonical_episode - b.canonical_episode;
        }
      }
      return a.track_index - b.track_index;
    });

    discs[groupKey] = uniqueTracks;
  }

  return { discs, jobsByLabel };
}
