const JSON_HEADERS = { 'Content-Type': 'application/json' };

function postJson(url, body) {
  return fetch(url, {
    method: 'POST',
    headers: JSON_HEADERS,
    body: JSON.stringify(body),
  });
}

export async function fetchTelemetrySnapshot() {
  let gpu = null;
  let cpu = null;
  try {
    const res = await fetch('/gpu_status.json?t=' + Date.now());
    if (res.ok) {
      const data = await res.json();
      if (data && data.status !== 'error') {
        gpu = data;
        if (data.cpu) {
          cpu = data.cpu;
          return { gpu, cpu };
        }
      }
    }
  } catch {
    // fallback below
  }

  try {
    let resCpu = await fetch('/cpu_status.json?t=' + Date.now());
    if (!resCpu.ok) {
      resCpu = await fetch('/api/system/cpu');
    }
    if (resCpu.ok) {
      const dataCpu = await resCpu.json();
      if (dataCpu && dataCpu.status !== 'error') {
        cpu = dataCpu;
      }
    }
  } catch {
    // ignore
  }
  return { gpu, cpu };
}

export async function fetchDashboardState() {
  const [drivesRes, stagingRes, settingsRes, jobsRes, transcodeRes] = await Promise.all([
    fetch('/api/drives').then(r => (r.ok ? r.json() : null)).catch(() => null),
    fetch('/api/staging').then(r => (r.ok ? r.json() : null)).catch(() => null),
    fetch('/api/settings').then(r => (r.ok ? r.json() : null)).catch(() => null),
    fetch('/api/jobs').then(r => (r.ok ? r.json() : null)).catch(() => null),
    fetch('/api/transcoding').then(r => (r.ok ? r.json() : null)).catch(() => null),
  ]);
  return { drivesRes, stagingRes, settingsRes, jobsRes, transcodeRes };
}

export const refreshDrivesApi = () => fetch('/api/drives/refresh', { method: 'POST' });
export const ejectDriveApi = (devicePath) => postJson('/api/drive/eject', { device_path: devicePath });
export const closeTrayApi = (devicePath) => postJson('/api/drive/close', { device_path: devicePath });
export const cleanDriveApi = (devicePath) => postJson('/api/drive/clean', { device_path: devicePath });
export const getDriveTitlesApi = (devicePath, signal = undefined) =>
  fetch(`/api/drive/titles?device_path=${encodeURIComponent(devicePath)}`, signal ? { signal } : undefined);
export const startRipApi = (devicePath, force = false, selectedTitles = null, titleBackend = null) =>
  postJson('/api/rip/start', {
    device_path: devicePath,
    force,
    ...(selectedTitles && selectedTitles.length > 0
      ? { selected_titles: selectedTitles, title_backend: titleBackend }
      : {}),
  });
export const retryDriveApi = (devicePath) => postJson('/api/drive/retry', { device_path: devicePath });
export const ignoreDriveApi = (devicePath) => postJson('/api/drive/ignore', { device_path: devicePath });
export const allowSeriesReripApi = (seriesName) => postJson('/api/series/allow-rerip', { series: [seriesName], allowed: true });
export const resumeRawJobApi = (folderName, discLabel) =>
  fetch(`/api/jobs/resume_raw?folder_name=${encodeURIComponent(folderName)}&disc_label=${encodeURIComponent(discLabel)}`, {
    method: 'POST',
  });
export const clearJobsApi = () => fetch('/api/jobs/clear', { method: 'POST' });
export const approveTrackApi = (trackId, formOverrides) => postJson('/api/staging/approve', { track_id: trackId, ...(formOverrides || {}) });
export const discardTrackApi = (trackId) => postJson('/api/staging/discard', { track_id: trackId });
export const reidentifyStagingApi = (payload) => postJson('/api/staging/reidentify', payload);
export const revertAiMatchApi = (payload = {}) => postJson('/api/staging/revert-ai-match', payload);
export const bulkAssignStagingApi = (assignData) => postJson('/api/staging/bulk_assign', assignData);
export const updateTrackApi = (trackId, updateData) => postJson('/api/staging/update', { track_id: trackId, ...updateData });
export const approveAllStagingApi = (filter) => postJson('/api/staging/approve_all', filter || {});
export const ignoreTranscodeTrackApi = (trackId, jobId = null, reason = null) =>
  postJson('/api/transcoding/ignore', { track_id: trackId, job_id: jobId, reason });
export const confirmTranscodeProfileApi = (jobId, profileId) =>
  postJson('/api/transcoding/confirm-profile', { job_id: jobId, profile_id: profileId });
export const overrideDiscReleaseApi = (payload) =>
  postJson('/api/staging/series-progress/disc-release/override', payload);
export const refreshDiscReleaseApi = (payload) =>
  postJson('/api/staging/series-progress/disc-release/refresh', payload);
export const getLibraryShowsForTrackerApi = () =>
  fetch('/api/staging/series-progress/library-shows');
export const trackSeriesProgressApi = (showTitle, year = null) =>
  postJson('/api/staging/series-progress/track', { show_title: showTitle, year });
export const dismissSeriesProgressApi = (showTitle) =>
  postJson('/api/staging/series-progress/dismiss', { show_title: showTitle });
export const updateDriveOrderApi = (order) =>
  postJson('/api/drives/order', { order });
export const updatePlexShowOrderingApi = (payload) =>
  postJson('/api/plex/show-ordering', payload);
export const saveSettingsApi = (newSettings) => postJson('/api/settings', newSettings);
export const toggleClusterNodeApi = (nodeId, enabled) =>
  postJson('/api/cluster/nodes/toggle', { node_id: nodeId, enabled });
