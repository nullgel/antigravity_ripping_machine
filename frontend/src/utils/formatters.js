export function formatDurationCompact(sec, emptyLabel = '0m') {
  if (!sec || sec <= 0) return emptyLabel;
  const totalSec = Math.floor(sec);
  if (totalSec >= 3600) {
    const h = Math.floor(totalSec / 3600);
    const m = Math.floor((totalSec % 3600) / 60);
    return m > 0 ? `${h}h ${String(m).padStart(2, '0')}m` : `${h}h`;
  }
  const m = Math.floor(totalSec / 60);
  const s = Math.floor(totalSec % 60);
  return `${m}m ${s > 0 ? `${s}s` : ''}`.trim();
}

export function formatDurationMinSec(sec, { padSeconds = false, emptyLabel = '' } = {}) {
  if (!sec || sec <= 0) return emptyLabel;
  const mins = Math.floor(sec / 60);
  const s = Math.floor(sec % 60);
  if (mins === 0 && !padSeconds) return `${s}s`;
  const secStr = padSeconds && s < 10 ? `0${s}` : `${s}`;
  return `${mins}m ${secStr}s`;
}

export function formatDurationShort(sec, emptyLabel = '') {
  if (sec === undefined || sec === null || sec <= 0) return emptyLabel;
  if (sec < 60) return '< 1m';
  const hours = Math.floor(sec / 3600);
  const mins = Math.floor((sec % 3600) / 60);
  if (hours > 0) {
    return `${hours}h ${mins}m`;
  }
  return `${mins}m`;
}

export function formatDurationHours(seconds) {
  if (!seconds || seconds <= 0) return '0 hrs';
  return `${(seconds / 3600).toFixed(1)} hrs`;
}

export function formatEta(sec, { prefix = 'ETA: ', emptyLabel = 'Calculating ETA...' } = {}) {
  if (sec === undefined || sec === null || sec <= 0) return emptyLabel;
  const body = formatDurationShort(sec, emptyLabel);
  return prefix ? `${prefix}${body}` : body;
}

export function formatFileSize(bytes) {
  if (typeof bytes !== 'number' || bytes <= 0 || isNaN(bytes)) return null;
  const k = 1024;
  const sizes = ['B', 'KB', 'MB', 'GB', 'TB'];
  const i = Math.floor(Math.log(bytes) / Math.log(k));
  if (i === 0) return `${bytes} B`;
  const val = bytes / Math.pow(k, i);
  return `${val >= 10 ? val.toFixed(1) : val.toFixed(2)} ${sizes[i]}`;
}

export function formatFileSizeShort(bytes) {
  if (!bytes || bytes <= 0) return '';
  if (bytes >= 1e9) return `${(bytes / (1024 ** 3)).toFixed(2)} GB`;
  if (bytes >= 1e6) return `${Math.round(bytes / (1024 ** 2))} MB`;
  return `${Math.round(bytes / 1024)} KB`;
}
