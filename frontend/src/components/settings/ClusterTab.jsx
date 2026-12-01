import React, { useState } from 'react';
import {
  Server,
  Thermometer,
  Cpu,
  Plus,
  Trash2,
  RefreshCw,
  ChevronDown,
  ChevronUp,
  Flame,
} from 'lucide-react';
import Switch from './Switch';

function getTempBadgeClass(temp) {
  if (typeof temp !== 'number') return 'bg-slate-800/80 text-slate-400 border-slate-700/60';
  if (temp >= 85) return 'bg-rose-500/15 text-rose-300 border-rose-500/30';
  if (temp >= 75) return 'bg-amber-500/15 text-amber-300 border-amber-500/30';
  return 'bg-emerald-500/15 text-emerald-300 border-emerald-500/30';
}

function toggleAvx512Flag(encopts) {
  const parts = String(encopts || '')
    .split(':')
    .map(p => p.trim())
    .filter(Boolean);
  const hasFlag = parts.some(p => p.toLowerCase() === 'asm=avx512');
  const next = hasFlag
    ? parts.filter(p => p.toLowerCase() !== 'asm=avx512')
    : [...parts, 'asm=avx512'];
  return next.join(':');
}

export default function ClusterTab({
  formData,
  onChange,
  clusterStatus = null,
  loadingCluster = false,
  onRefreshCluster = null,
}) {
  const [expandedSsh, setExpandedSsh] = useState({});

  const localCpuEnabled = formData.local_cpu_enabled !== false;
  const thermalEnabled = Boolean(formData.cluster_thermal_guard_enabled);
  const pauseTemp = Number(formData.cluster_thermal_pause_c ?? 85);
  const resumeTemp = Number(formData.cluster_thermal_resume_c ?? 75);
  const remoteNodes = Array.isArray(formData.remote_transcode_nodes)
    ? formData.remote_transcode_nodes
    : [];

  const telemetryNodes = Array.isArray(clusterStatus?.nodes) ? clusterStatus.nodes : [];
  const controllerTelemetry = telemetryNodes.find(n => n.id === 'controller' || n.role === 'controller');
  const findWorkerTelemetry = (node) => {
    const host = (node?.host || '').trim();
    if (!host) return null;
    return telemetryNodes.find(n => n.id === host || n.host === host) || null;
  };

  const enabledCount =
    (localCpuEnabled ? 1 : 0) + remoteNodes.filter(n => n && n.enabled !== false).length;

  const updateWorkerField = (idx, field, value) => {
    const next = remoteNodes.map((n, i) => (i === idx ? { ...n, [field]: value } : n));
    onChange('remote_transcode_nodes', next);
  };

  const handleToggleController = () => {
    if (localCpuEnabled && enabledCount <= 1) return;
    onChange('local_cpu_enabled', !localCpuEnabled);
  };

  const handleToggleWorker = (idx) => {
    const curEnabled = remoteNodes[idx]?.enabled !== false;
    if (curEnabled && enabledCount <= 1) return;
    updateWorkerField(idx, 'enabled', !curEnabled);
  };

  const handleAddWorker = () => {
    const nextIdx = remoteNodes.length + 1;
    const next = [
      ...remoteNodes,
      {
        name: `Worker ${nextIdx}`,
        host: '',
        user: 'root',
        slots: 1,
        work_dir: '/tmp/agrm-worker',
        container: 'agrm-handbrake-worker',
        enabled: true,
        encopts: '',
        cpu_limit: null,
        x265_threads: null,
        nice_level: 0,
      },
    ];
    onChange('remote_transcode_nodes', next);
    setExpandedSsh(prev => ({ ...prev, [next.length - 1]: true }));
  };

  const handleRemoveWorker = (idx) => {
    const targetEnabled = remoteNodes[idx]?.enabled !== false;
    if (targetEnabled && enabledCount <= 1) return;
    const next = remoteNodes.filter((_, i) => i !== idx);
    onChange('remote_transcode_nodes', next);
  };

  const applyThermalPreset = (pauseVal, resumeVal) => {
    onChange('cluster_thermal_guard_enabled', true);
    onChange('cluster_thermal_pause_c', pauseVal);
    onChange('cluster_thermal_resume_c', resumeVal);
  };

  return (
    <div className="space-y-4 animate-in fade-in duration-150">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div>
          <h3 className="text-sm font-bold text-white tracking-wide flex items-center space-x-2">
            <Server className="w-4 h-4 text-brand-400" />
            <span>Cluster &amp; CPU Performance Controls</span>
          </h3>
          <p className="text-xs text-slate-400 mt-0.5">
            Tune per-node Docker CPU caps, x265 thread pools, process priority, and automatic thermal throttling across your cluster.
          </p>
        </div>
        {onRefreshCluster && (
          <button
            type="button"
            onClick={onRefreshCluster}
            disabled={loadingCluster}
            className="inline-flex items-center space-x-1.5 px-2.5 py-1.5 rounded-lg text-[11px] font-semibold bg-slate-900 hover:bg-slate-800 text-slate-300 border border-slate-700/80 transition disabled:opacity-50"
          >
            <RefreshCw className={`w-3.5 h-3.5 ${loadingCluster ? 'animate-spin text-brand-400' : ''}`} />
            <span>Refresh Telemetry</span>
          </button>
        )}
      </div>

      {/* Section 1: Thermal Auto-Guard */}
      <div className="bg-slate-950/70 border border-slate-800/90 rounded-xl p-4 space-y-3.5">
        <div className="flex items-center justify-between gap-4">
          <div className="space-y-0.5">
            <span className="text-xs font-semibold text-slate-200 flex items-center space-x-1.5">
              <Thermometer className="w-3.5 h-3.5 text-amber-400" />
              <span>Thermal Auto-Guard (Hysteresis Protection)</span>
            </span>
            <p className="text-[11px] text-slate-400">
              Dynamically steps down remote worker Docker CPUs (docker update --cpus) when a CPU reaches the throttle threshold, holds steady in the deadband, and steps back up once cooled. Falls back to emergency pause (docker pause / SIGSTOP) at +5°C above target, at 1 CPU minimum, or on the local controller.
            </p>
          </div>
          <Switch
            checked={thermalEnabled}
            onChange={() => onChange('cluster_thermal_guard_enabled', !thermalEnabled)}
          />
        </div>

        <div className={`grid grid-cols-1 sm:grid-cols-2 gap-3 pt-1 ${!thermalEnabled ? 'opacity-65' : ''}`}>
          <div className="space-y-1">
            <label className="block text-[11px] font-semibold text-rose-300 uppercase tracking-wider">
              Throttle Above (°C)
            </label>
            <input
              type="number"
              min="60"
              max="98"
              value={pauseTemp}
              onChange={(e) => {
                const parsed = parseInt(e.target.value, 10);
                const nextPause = Number.isNaN(parsed) ? 85 : Math.min(98, Math.max(60, parsed));
                onChange('cluster_thermal_pause_c', nextPause);
                if (resumeTemp > nextPause - 2) {
                  onChange('cluster_thermal_resume_c', Math.max(50, nextPause - 2));
                }
              }}
              className="w-full bg-slate-900 border border-slate-700/80 rounded-lg px-3 py-1.5 text-sm text-white font-mono focus:outline-none focus:border-amber-500"
            />
          </div>

          <div className="space-y-1">
            <label className="block text-[11px] font-semibold text-emerald-300 uppercase tracking-wider">
              Step Back Up Below (°C)
            </label>
            <input
              type="number"
              min="50"
              max={Math.max(50, pauseTemp - 2)}
              value={resumeTemp}
              onChange={(e) => {
                const parsed = parseInt(e.target.value, 10);
                const maxResume = Math.max(50, pauseTemp - 2);
                const nextResume = Number.isNaN(parsed)
                  ? Math.min(75, maxResume)
                  : Math.min(maxResume, Math.max(50, parsed));
                onChange('cluster_thermal_resume_c', nextResume);
              }}
              className="w-full bg-slate-900 border border-slate-700/80 rounded-lg px-3 py-1.5 text-sm text-white font-mono focus:outline-none focus:border-emerald-500"
            />
          </div>
        </div>

        <div className="flex flex-wrap items-center justify-between gap-2 pt-0.5 text-[11px] text-slate-500">
          <span className="flex items-center space-x-1">
            <Flame className="w-3 h-3 text-amber-400" />
            <span>Checked every 6s while encodes or cooldowns are active.</span>
          </span>
          <div className="flex items-center space-x-1.5">
            {[
              { label: 'Conservative 78°/68°', p: 78, r: 68 },
              { label: 'Balanced 85°/75°', p: 85, r: 75 },
              { label: 'High 90°/80°', p: 90, r: 80 },
            ].map((preset) => {
              const isMatch = thermalEnabled && pauseTemp === preset.p && resumeTemp === preset.r;
              return (
                <button
                  key={preset.label}
                  type="button"
                  onClick={() => applyThermalPreset(preset.p, preset.r)}
                  className={`px-2 py-0.5 rounded text-[10px] font-mono border transition ${
                    isMatch
                      ? 'bg-amber-500/20 border-amber-500/40 text-amber-300 font-bold'
                      : 'bg-slate-900 border-slate-700/60 text-slate-400 hover:text-slate-200 hover:border-slate-600'
                  }`}
                >
                  {preset.label}
                </button>
              );
            })}
          </div>
        </div>
      </div>

      {/* Section 2: Primary Controller (Local CPU) */}
      <div className="bg-slate-950/70 border border-slate-800/90 rounded-xl p-4 space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap items-center gap-2 min-w-0">
            <Cpu className="w-4 h-4 text-brand-400 shrink-0" />
            <span className="text-xs font-bold text-white">Primary Controller (Local CPU)</span>
            <span className="text-[10px] font-semibold uppercase tracking-wider px-2 py-0.5 rounded-full bg-brand-500/15 text-brand-300 border border-brand-500/30">
              Controller
            </span>
            {controllerTelemetry?.model && (
              <span className="text-[11px] text-slate-400 truncate">
                {controllerTelemetry.model} ({controllerTelemetry.cores || 1} threads)
              </span>
            )}
            {typeof controllerTelemetry?.temp === 'number' && (
              <span className={`text-[10px] font-mono font-semibold px-1.5 py-0.5 rounded border ${getTempBadgeClass(controllerTelemetry.temp)}`}>
                {controllerTelemetry.temp}°C
              </span>
            )}
          </div>
          <div className="flex items-center space-x-2">
            <span className="text-[11px] text-slate-400">
              {localCpuEnabled ? 'Enabled' : 'CPU Paused'}
            </span>
            <Switch
              checked={localCpuEnabled}
              onChange={handleToggleController}
            />
          </div>
        </div>

        <div className={`grid grid-cols-1 sm:grid-cols-3 gap-3 ${!localCpuEnabled ? 'opacity-60' : ''}`}>
          <div className="space-y-1">
            <label className="block text-[11px] font-semibold text-slate-300">
              x265 Thread Cap / Slot
            </label>
            <input
              type="number"
              min="0"
              max="128"
              placeholder="0 (Auto)"
              value={formData.local_cpu_threads ?? 0}
              onChange={(e) => {
                const raw = parseInt(e.target.value, 10);
                onChange('local_cpu_threads', Number.isNaN(raw) || raw < 0 ? 0 : raw);
              }}
              className="w-full bg-slate-900 border border-slate-700/80 rounded-lg px-2.5 py-1.5 text-xs text-white font-mono focus:outline-none focus:border-brand-500"
            />
            <p className="text-[10px] text-slate-500">0 = use full NUMA socket threads</p>
          </div>

          <div className="space-y-1">
            <label className="block text-[11px] font-semibold text-slate-300">
              Process Nice Priority
            </label>
            <select
              value={formData.local_cpu_nice ?? 0}
              onChange={(e) => onChange('local_cpu_nice', parseInt(e.target.value, 10) || 0)}
              className="w-full bg-slate-900 border border-slate-700/80 rounded-lg px-2.5 py-1.5 text-xs text-white focus:outline-none focus:border-brand-500"
            >
              <option value={0}>0 (Normal)</option>
              <option value={10}>10 (Below Normal)</option>
              <option value={19}>19 (Idle Background)</option>
            </select>
            <p className="text-[10px] text-slate-500">Yields CPU to NAS / Plex I/O</p>
          </div>

          <div className="space-y-1">
            <label className="block text-[11px] font-semibold text-slate-300">
              Extra x265 --encopts
            </label>
            <input
              type="text"
              placeholder="e.g. pools=8"
              value={formData.local_cpu_encopts ?? ''}
              onChange={(e) => onChange('local_cpu_encopts', e.target.value)}
              className="w-full bg-slate-900 border border-slate-700/80 rounded-lg px-2.5 py-1.5 text-xs text-white font-mono focus:outline-none focus:border-brand-500"
            />
            <p className="text-[10px] text-slate-500">Colon-separated x265 options</p>
          </div>
        </div>
      </div>

      {/* Section 3: Remote SSH Worker Nodes */}
      <div className="space-y-2.5">
        <div className="flex items-center justify-between">
          <div>
            <h4 className="text-xs font-bold uppercase tracking-wider text-slate-300">
              Remote SSH Worker Nodes ({remoteNodes.length})
            </h4>
            <p className="text-[11px] text-slate-500">
              Docker CPU limits apply immediately via <span className="font-mono text-slate-400">docker update --cpus</span> on save; x265 &amp; nice settings apply to new encodes.
            </p>
          </div>
          <button
            type="button"
            onClick={handleAddWorker}
            className="inline-flex items-center space-x-1.5 px-3 py-1.5 rounded-lg text-xs font-semibold bg-brand-600/20 hover:bg-brand-600/30 text-brand-300 border border-brand-500/30 transition"
          >
            <Plus className="w-3.5 h-3.5" />
            <span>Add Worker</span>
          </button>
        </div>

        {remoteNodes.length === 0 ? (
          <div className="bg-slate-950/60 border border-dashed border-slate-800 rounded-xl p-6 text-center space-y-1.5">
            <p className="text-xs font-medium text-slate-300">No remote CPU worker nodes configured</p>
            <p className="text-[11px] text-slate-500">
              Click <span className="text-brand-300 font-semibold">Add Worker</span> to offload software x265 encodes to additional Linux/Docker hosts over SSH.
            </p>
          </div>
        ) : (
          <div className="space-y-3">
            {remoteNodes.map((node, idx) => {
              const isNodeEnabled = node?.enabled !== false;
              const isLastEnabled = isNodeEnabled && enabledCount <= 1;
              const tele = findWorkerTelemetry(node);
              const sshOpen = Boolean(expandedSsh[idx]);
              const hasAvx512 = String(node?.encopts || '').toLowerCase().includes('avx512');

              return (
                <div
                  key={`worker-${idx}`}
                  className={`bg-slate-950/75 border rounded-xl p-3.5 space-y-3 ${
                    isNodeEnabled ? 'border-slate-800/90' : 'border-slate-800/50 opacity-75'
                  }`}
                >
                  {/* Top Header Row */}
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex flex-wrap items-center gap-2 flex-1 min-w-0">
                      <input
                        type="text"
                        placeholder="Worker Name"
                        value={node?.name ?? ''}
                        onChange={(e) => updateWorkerField(idx, 'name', e.target.value)}
                        className="bg-slate-900 border border-slate-700/80 rounded-lg px-2.5 py-1 text-xs font-semibold text-white w-44 focus:outline-none focus:border-brand-500"
                      />
                      <input
                        type="text"
                        placeholder="192.168.1.20"
                        value={node?.host ?? ''}
                        onChange={(e) => updateWorkerField(idx, 'host', e.target.value)}
                        className="bg-slate-900 border border-slate-700/80 rounded-lg px-2.5 py-1 text-xs font-mono text-slate-200 w-36 focus:outline-none focus:border-brand-500"
                      />
                      {tele?.model && (
                        <span className="text-[11px] text-slate-400 truncate">
                          {tele.model} ({tele.cores || 1}T)
                        </span>
                      )}
                      {typeof tele?.temp === 'number' && (
                        <span className={`text-[10px] font-mono font-semibold px-1.5 py-0.5 rounded border ${getTempBadgeClass(tele.temp)}`}>
                          {tele.temp}°C
                        </span>
                      )}
                    </div>

                    <div className="flex items-center space-x-2 shrink-0">
                      <Switch
                        checked={isNodeEnabled}
                        onChange={() => handleToggleWorker(idx)}
                      />
                      <button
                        type="button"
                        disabled={isLastEnabled}
                        onClick={() => handleRemoveWorker(idx)}
                        title={isLastEnabled ? 'At least one enabled CPU processor is required' : 'Remove worker node'}
                        className="p-1.5 rounded-lg text-slate-400 hover:text-rose-400 hover:bg-rose-500/10 transition disabled:opacity-35 disabled:cursor-not-allowed"
                      >
                        <Trash2 className="w-3.5 h-3.5" />
                      </button>
                    </div>
                  </div>

                  {/* Performance Controls Grid */}
                  <div className="grid grid-cols-2 sm:grid-cols-4 gap-2.5">
                    <div className="space-y-1">
                      <label className="block text-[10px] font-semibold uppercase tracking-wider text-slate-300">
                        Docker CPU Limit
                      </label>
                      <input
                        type="number"
                        step="0.5"
                        min="0"
                        max={tele?.cores || 128}
                        placeholder="Unlimited"
                        value={node?.cpu_limit ?? ''}
                        onChange={(e) => {
                          const raw = e.target.value;
                          if (raw === '') {
                            updateWorkerField(idx, 'cpu_limit', null);
                          } else {
                            const num = parseFloat(raw);
                            updateWorkerField(idx, 'cpu_limit', Number.isNaN(num) || num <= 0 ? null : num);
                          }
                        }}
                        className="w-full bg-slate-900 border border-slate-700/80 rounded-lg px-2.5 py-1.5 text-xs text-white font-mono focus:outline-none focus:border-brand-500"
                      />
                      <p className="text-[10px] text-slate-500">Live docker update --cpus</p>
                    </div>

                    <div className="space-y-1">
                      <label className="block text-[10px] font-semibold uppercase tracking-wider text-slate-300">
                        x265 Threads
                      </label>
                      <input
                        type="number"
                        min="0"
                        max={tele?.cores || 128}
                        placeholder="Auto"
                        value={node?.x265_threads ?? ''}
                        onChange={(e) => {
                          const raw = e.target.value;
                          if (raw === '') {
                            updateWorkerField(idx, 'x265_threads', null);
                          } else {
                            const num = parseInt(raw, 10);
                            updateWorkerField(idx, 'x265_threads', Number.isNaN(num) || num <= 0 ? null : num);
                          }
                        }}
                        className="w-full bg-slate-900 border border-slate-700/80 rounded-lg px-2.5 py-1.5 text-xs text-white font-mono focus:outline-none focus:border-brand-500"
                      />
                      <p className="text-[10px] text-slate-500">Sets pools=N</p>
                    </div>

                    <div className="space-y-1">
                      <label className="block text-[10px] font-semibold uppercase tracking-wider text-slate-300">
                        Nice Priority
                      </label>
                      <select
                        value={node?.nice_level ?? 0}
                        onChange={(e) => updateWorkerField(idx, 'nice_level', parseInt(e.target.value, 10) || 0)}
                        className="w-full bg-slate-900 border border-slate-700/80 rounded-lg px-2 py-1.5 text-xs text-white focus:outline-none focus:border-brand-500"
                      >
                        <option value={0}>0 (Normal)</option>
                        <option value={10}>10 (Below Normal)</option>
                        <option value={19}>19 (Idle)</option>
                      </select>
                      <p className="text-[10px] text-slate-500">CPU scheduling weight</p>
                    </div>

                    <div className="space-y-1">
                      <label className="block text-[10px] font-semibold uppercase tracking-wider text-slate-300">
                        Encode Slots
                      </label>
                      <input
                        type="number"
                        min="1"
                        max="4"
                        value={node?.slots ?? 1}
                        onChange={(e) => {
                          const num = parseInt(e.target.value, 10);
                          updateWorkerField(idx, 'slots', Number.isNaN(num) ? 1 : Math.min(4, Math.max(1, num)));
                        }}
                        className="w-full bg-slate-900 border border-slate-700/80 rounded-lg px-2.5 py-1.5 text-xs text-white font-mono focus:outline-none focus:border-brand-500"
                      />
                      <p className="text-[10px] text-slate-500">Parallel tracks (1–4)</p>
                    </div>
                  </div>

                  {/* x265 encopts + AVX-512 toggle + expandable SSH details */}
                  <div className="flex flex-wrap items-center gap-2">
                    <div className="flex-1 min-w-[200px]">
                      <input
                        type="text"
                        placeholder="Extra x265 --encopts (e.g. asm=avx512:pools=4)"
                        value={node?.encopts ?? ''}
                        onChange={(e) => updateWorkerField(idx, 'encopts', e.target.value)}
                        className="w-full bg-slate-900 border border-slate-700/80 rounded-lg px-2.5 py-1 text-xs font-mono text-slate-200 focus:outline-none focus:border-brand-500"
                      />
                    </div>
                    <button
                      type="button"
                      onClick={() => updateWorkerField(idx, 'encopts', toggleAvx512Flag(node?.encopts))}
                      className={`px-2 py-1 rounded-lg text-[10px] font-mono border transition ${
                        hasAvx512
                          ? 'bg-emerald-500/20 text-emerald-300 border-emerald-500/40 font-semibold'
                          : 'bg-slate-900 text-slate-400 border-slate-700/70 hover:text-slate-200'
                      }`}
                    >
                      AVX-512
                    </button>
                    <button
                      type="button"
                      onClick={() => setExpandedSsh(prev => ({ ...prev, [idx]: !prev[idx] }))}
                      className="inline-flex items-center space-x-1 px-2 py-1 rounded-lg text-[11px] text-slate-400 hover:text-slate-200 bg-slate-900 border border-slate-800 transition"
                    >
                      <span>SSH &amp; Container Details</span>
                      {sshOpen ? <ChevronUp className="w-3 h-3" /> : <ChevronDown className="w-3 h-3" />}
                    </button>
                  </div>

                  {sshOpen && (
                    <div className="grid grid-cols-1 sm:grid-cols-3 gap-2.5 pt-2 border-t border-slate-800/70">
                      <div className="space-y-1">
                        <label className="block text-[10px] font-semibold uppercase tracking-wider text-slate-400">
                          SSH User
                        </label>
                        <input
                          type="text"
                          value={node?.user ?? 'root'}
                          onChange={(e) => updateWorkerField(idx, 'user', e.target.value)}
                          className="w-full bg-slate-900 border border-slate-700/80 rounded-lg px-2.5 py-1 text-xs font-mono text-slate-200 focus:outline-none focus:border-brand-500"
                        />
                      </div>
                      <div className="space-y-1">
                        <label className="block text-[10px] font-semibold uppercase tracking-wider text-slate-400">
                          Worker Container
                        </label>
                        <input
                          type="text"
                          value={node?.container ?? 'agrm-handbrake-worker'}
                          onChange={(e) => updateWorkerField(idx, 'container', e.target.value)}
                          className="w-full bg-slate-900 border border-slate-700/80 rounded-lg px-2.5 py-1 text-xs font-mono text-slate-200 focus:outline-none focus:border-brand-500"
                        />
                      </div>
                      <div className="space-y-1">
                        <label className="block text-[10px] font-semibold uppercase tracking-wider text-slate-400">
                          Remote Work Dir
                        </label>
                        <input
                          type="text"
                          value={node?.work_dir ?? '/tmp/agrm-worker'}
                          onChange={(e) => updateWorkerField(idx, 'work_dir', e.target.value)}
                          className="w-full bg-slate-900 border border-slate-700/80 rounded-lg px-2.5 py-1 text-xs font-mono text-slate-200 focus:outline-none focus:border-brand-500"
                        />
                      </div>
                    </div>
                  )}
                </div>
              );
            })}
          </div>
        )}
      </div>
    </div>
  );
}
