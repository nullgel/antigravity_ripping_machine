import React, { useEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import {
  X,
  Server,
  Cpu,
  Thermometer,
  Activity,
  RefreshCw,
  AlertCircle,
  MemoryStick,
  Gauge,
  CheckCircle2,
  PauseCircle,
} from 'lucide-react';
import GpuCardIcon from './icons/GpuCardIcon';
import { toggleClusterNodeApi } from '../api/agrmApi';

function getTempColorClass(temp, warnAt = 75, critAt = 85) {
  if (temp === null || temp === undefined) return 'text-slate-400';
  if (temp > critAt) return 'text-rose-400 font-semibold';
  if (temp > warnAt) return 'text-amber-400 font-medium';
  return 'text-emerald-400';
}

function getCpuBarColor(pct) {
  if (pct === null || pct === undefined) return 'bg-slate-600';
  if (pct >= 85) return 'bg-gradient-to-r from-amber-500 to-rose-500';
  if (pct >= 45) return 'bg-gradient-to-r from-yellow-500 to-amber-400';
  if (pct >= 10) return 'bg-gradient-to-r from-brand-500 to-cyan-400';
  return 'bg-emerald-500/80';
}

function formatUpdatedTime(isoString) {
  if (!isoString) return '—';
  try {
    const d = new Date(isoString);
    if (isNaN(d.getTime())) return '—';
    return d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' });
  } catch {
    return '—';
  }
}

export default function ClusterTelemetryModal({ isOpen, onClose, cpuInfo, gpuInfo, settings, onSettingsChange }) {
  const [clusterData, setClusterData] = useState(null);
  const [loading, setLoading] = useState(false);
  const [isRefreshing, setIsRefreshing] = useState(false);
  const [togglingNodeId, setTogglingNodeId] = useState(null);
  const [error, setError] = useState(null);
  const inFlightRef = useRef(false);

  const handleToggleNode = async (node) => {
    const nodeId = node.role === 'controller' ? 'controller' : (node.host || node.name || node.id);
    if (!nodeId || togglingNodeId !== null) return;
    const nextEnabled = node.enabled === false;
    setTogglingNodeId(nodeId);
    try {
      const res = await toggleClusterNodeApi(nodeId, nextEnabled);
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        throw new Error(data.detail || `Failed to toggle ${node.name || nodeId}`);
      }
      if (data.cluster) {
        setClusterData(data.cluster);
      } else {
        await fetchCluster({ force: true });
      }
      if (data.settings && onSettingsChange) {
        onSettingsChange(data.settings);
      }
      setError(null);
    } catch (err) {
      setError(err?.message || 'Failed to update processor state');
    } finally {
      setTogglingNodeId(null);
    }
  };

  const fetchCluster = async ({ force = false, manual = false } = {}) => {
    if (inFlightRef.current && !force) return;
    inFlightRef.current = true;
    if (manual) setIsRefreshing(true);
    try {
      const res = await fetch(`/api/cluster/telemetry${force ? '?force=true' : ''}`);
      if (!res.ok) {
        throw new Error(`Telemetry request failed (HTTP ${res.status})`);
      }
      const data = await res.json();
      setClusterData(data);
      setError(null);
    } catch (err) {
      setError(err?.message || 'Failed to query cluster telemetry');
    } finally {
      inFlightRef.current = false;
      setLoading(false);
      setIsRefreshing(false);
    }
  };

  useEffect(() => {
    if (!isOpen) return;
    setLoading(!clusterData);
    fetchCluster({ force: true });

    const interval = setInterval(() => {
      fetchCluster();
    }, 3000);

    const handleKeyDown = (e) => {
      if (e.key === 'Escape') onClose();
    };
    window.addEventListener('keydown', handleKeyDown);

    return () => {
      clearInterval(interval);
      window.removeEventListener('keydown', handleKeyDown);
    };
  }, [isOpen]);

  if (!isOpen) return null;

  // Fallback node list while initial fetch completes using known local telemetry + settings
  const fallbackNodes = (() => {
    const localCpuEnabled = settings?.local_cpu_enabled !== false;
    const list = [
      {
        id: 'controller',
        name: 'Primary Controller',
        host: 'localhost',
        role: 'controller',
        enabled: localCpuEnabled,
        online: Boolean(cpuInfo),
        status: !localCpuEnabled ? 'disabled' : (cpuInfo ? 'online' : 'offline'),
        model: cpuInfo?.model || 'CPU',
        cores: cpuInfo?.cores || 1,
        utilization: cpuInfo?.utilization ?? null,
        temp: cpuInfo?.temp ?? null,
        memory_used_gb: cpuInfo?.memory_used_gb ?? null,
        memory_total_gb: cpuInfo?.memory_total_gb ?? null,
        slots: Math.max(1, Number(settings?.numa_nodes_count || 1) - (Array.isArray(settings?.remote_transcode_nodes) ? settings.remote_transcode_nodes.filter(n => n?.enabled !== false).reduce((acc, n) => acc + (Number(n?.slots) || 1), 0) : 0)),
        active_encodes: 0,
        gpu: gpuInfo || null,
      },
    ];
    if (Array.isArray(settings?.remote_transcode_nodes)) {
      for (const n of settings.remote_transcode_nodes) {
        if (!n || typeof n !== 'object') continue;
        list.push({
          id: n.host || n.name,
          name: n.name || n.host || 'Remote Worker',
          host: n.host || '',
          role: 'worker',
          enabled: n.enabled !== false,
          online: false,
          status: n.enabled === false ? 'disabled' : 'probing',
          slots: Number(n.slots) || 1,
          encopts: n.encopts || null,
          active_encodes: 0,
        });
      }
    }
    return list;
  })();

  const nodes = Array.isArray(clusterData?.nodes) ? clusterData.nodes : fallbackNodes;
  const enabledNodes = nodes.filter(n => n.enabled !== false);
  const onlineEnabledNodes = enabledNodes.filter(n => n.online);
  const onlineNodes = nodes.filter(n => n.online);
  const totalCores = onlineNodes.reduce((sum, n) => sum + (Number(n.cores) || 0), 0);
  const cpuTemps = onlineNodes.map(n => n.temp).filter(t => typeof t === 'number' && t > 0);
  const maxCpuTemp = cpuTemps.length > 0 ? Math.max(...cpuTemps) : null;
  const cpuUtils = onlineNodes.map(n => n.utilization).filter(u => typeof u === 'number');
  const avgCpuUtil = cpuUtils.length > 0
    ? Math.round(cpuUtils.reduce((a, b) => a + b, 0) / cpuUtils.length)
    : null;
  const totalActiveEncodes = nodes.reduce((sum, n) => sum + (Number(n.active_encodes) || 0), 0);

  const modalContent = (
    <div
      className="fixed inset-0 z-[70] flex items-center justify-center p-4 bg-black/75 backdrop-blur-sm animate-in fade-in duration-150"
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div className="bg-slate-900 border border-slate-700/80 rounded-2xl shadow-2xl w-full max-w-3xl max-h-[88vh] flex flex-col overflow-hidden text-slate-100">
        {/* Header */}
        <div className="px-6 py-4 border-b border-slate-800/80 bg-slate-900/90 flex items-center justify-between shrink-0">
          <div className="flex items-center space-x-3">
            <div className="p-2.5 rounded-xl bg-brand-500/15 border border-brand-500/30 text-brand-400">
              <Server className="w-5 h-5" />
            </div>
            <div>
              <h2 className="text-base sm:text-lg font-bold text-white tracking-tight">
                Cluster Systems & Thermal Telemetry
              </h2>
              <p className="text-xs text-slate-400">
                {onlineEnabledNodes.length}/{enabledNodes.length} enabled online
                {totalCores > 0 ? ` • ${totalCores} total CPU threads` : ''}
                {clusterData?.updated_at ? ` • Updated ${formatUpdatedTime(clusterData.updated_at)}` : ''}
              </p>
            </div>
          </div>

          <div className="flex items-center space-x-2">
            <button
              type="button"
              onClick={() => fetchCluster({ force: true, manual: true })}
              disabled={isRefreshing}
              className="p-2 text-slate-400 hover:text-white rounded-lg hover:bg-slate-800 border border-transparent hover:border-slate-700 transition disabled:opacity-50"
              title="Refresh Cluster Telemetry Now"
            >
              <RefreshCw className={`w-4 h-4 ${isRefreshing ? 'animate-spin text-brand-400' : ''}`} />
            </button>
            <button
              type="button"
              onClick={onClose}
              className="p-2 text-slate-400 hover:text-white rounded-lg hover:bg-slate-800 border border-transparent hover:border-slate-700 transition"
              title="Close"
            >
              <X className="w-4 h-4" />
            </button>
          </div>
        </div>

        {/* Summary Strip */}
        <div className="px-6 py-3 border-b border-slate-800/70 bg-slate-950/60 grid grid-cols-2 sm:grid-cols-4 gap-3 shrink-0">
          <div className="px-3 py-2 rounded-xl bg-slate-900/80 border border-slate-800/90">
            <div className="text-[11px] uppercase tracking-wider text-slate-400 font-semibold">Enabled CPUs</div>
            <div className="text-sm sm:text-base font-bold font-mono text-white mt-0.5">
              <span className={onlineEnabledNodes.length === enabledNodes.length ? 'text-emerald-400' : 'text-amber-400'}>
                {enabledNodes.length}
              </span>
              <span className="text-slate-500"> / {nodes.length}</span>
            </div>
          </div>

          <div className="px-3 py-2 rounded-xl bg-slate-900/80 border border-slate-800/90">
            <div className="text-[11px] uppercase tracking-wider text-slate-400 font-semibold">Cluster Avg CPU</div>
            <div className="text-sm sm:text-base font-bold font-mono text-white mt-0.5">
              {avgCpuUtil !== null ? `${avgCpuUtil}%` : '—'}
            </div>
          </div>

          <div className="px-3 py-2 rounded-xl bg-slate-900/80 border border-slate-800/90">
            <div className="text-[11px] uppercase tracking-wider text-slate-400 font-semibold">Peak CPU Temp</div>
            <div className={`text-sm sm:text-base font-bold font-mono mt-0.5 ${getTempColorClass(maxCpuTemp)}`}>
              {maxCpuTemp !== null ? `${maxCpuTemp}°C` : '—'}
            </div>
          </div>

          <div className="px-3 py-2 rounded-xl bg-slate-900/80 border border-slate-800/90">
            <div className="text-[11px] uppercase tracking-wider text-slate-400 font-semibold">Active Encodes</div>
            <div className="text-sm sm:text-base font-bold font-mono text-white mt-0.5">
              <span className={totalActiveEncodes > 0 ? 'text-yellow-400' : 'text-slate-300'}>
                {totalActiveEncodes}
              </span>
            </div>
          </div>
        </div>

        {/* Body */}
        <div className="p-6 overflow-y-auto space-y-3.5 flex-1">
          {error && (
            <div className="flex items-center space-x-2.5 px-4 py-2.5 rounded-xl bg-rose-500/10 border border-rose-500/30 text-rose-300 text-xs">
              <AlertCircle className="w-4 h-4 shrink-0 text-rose-400" />
              <span>{error}</span>
            </div>
          )}

          {loading && !clusterData && (
            <div className="text-xs text-slate-400 flex items-center space-x-2 pb-1">
              <RefreshCw className="w-3.5 h-3.5 animate-spin text-brand-400" />
              <span>Polling distributed worker nodes over SSH...</span>
            </div>
          )}

          {nodes.map((node) => {
            const isController = node.role === 'controller';
            const nodeToggleKey = isController ? 'controller' : (node.host || node.name || node.id);
            const displayTitle = isController ? node.name : (node.hostname || node.name || node.host);
            const isOnline = Boolean(node.online);
            const isEnabled = node.enabled !== false;
            const isDisabled = node.status === 'disabled' || !isEnabled;
            const isProbing = node.status === 'probing';
            const isLastEnabled = isEnabled && enabledNodes.length <= 1;
            const isToggling = togglingNodeId === nodeToggleKey;
            const cpuPct = typeof node.utilization === 'number' ? node.utilization : null;
            const memUsed = typeof node.memory_used_gb === 'number' ? node.memory_used_gb : null;
            const memTotal = typeof node.memory_total_gb === 'number' && node.memory_total_gb > 0 ? node.memory_total_gb : null;
            const memPct = memUsed !== null && memTotal ? Math.min(100, Math.round((memUsed / memTotal) * 100)) : null;

            return (
              <div
                key={node.id || node.host || node.name}
                className={`rounded-xl border p-4 transition-colors ${
                  isOnline && !isDisabled
                    ? node.active_encodes > 0
                      ? 'bg-slate-950/80 border-yellow-500/40 ring-1 ring-yellow-500/20'
                      : 'bg-slate-950/70 border-slate-800/90'
                    : 'bg-slate-950/40 border-slate-800/60 opacity-85'
                }`}
              >
                {/* Node Top Row */}
                <div className="flex flex-wrap items-start justify-between gap-3">
                  <div className="min-w-0">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="text-sm font-bold text-white tracking-tight">{displayTitle}</span>
                      <span
                        className={`text-[10px] font-semibold uppercase tracking-wider px-2 py-0.5 rounded-full border ${
                          isController
                            ? 'bg-brand-500/15 text-brand-300 border-brand-500/30'
                            : 'bg-indigo-500/15 text-indigo-300 border-indigo-500/30'
                        }`}
                      >
                        {isController ? 'Controller' : 'Worker'}
                      </span>
                      {node.encopts && String(node.encopts).toLowerCase().includes('avx512') && (
                        <span className="text-[10px] font-mono px-1.5 py-0.5 rounded bg-emerald-500/10 text-emerald-300 border border-emerald-500/25">
                          AVX-512
                        </span>
                      )}
                      {node.thermal_paused ? (
                        <span className="inline-flex items-center space-x-1 text-[10px] font-semibold px-1.5 py-0.5 rounded bg-rose-500/15 text-rose-300 border border-rose-500/35">
                          <span className="w-1.5 h-1.5 rounded-full bg-rose-400 animate-pulse" />
                          <span>Thermal Paused</span>
                        </span>
                      ) : typeof node.thermal_cpu_limit === 'number' && node.thermal_cpu_limit > 0 ? (
                        <span className="inline-flex items-center space-x-1 text-[10px] font-mono font-semibold px-1.5 py-0.5 rounded bg-amber-500/15 text-amber-300 border border-amber-500/35">
                          <span className="w-1.5 h-1.5 rounded-full bg-amber-400 animate-pulse" />
                          <span>Thermal ≤{node.thermal_cpu_limit} CPUs</span>
                        </span>
                      ) : typeof node.cpu_limit === 'number' && node.cpu_limit > 0 ? (
                        <span className="text-[10px] font-mono px-1.5 py-0.5 rounded bg-sky-500/10 text-sky-300 border border-sky-500/25">
                          ≤{node.cpu_limit} CPUs
                        </span>
                      ) : null}
                      {typeof node.x265_threads === 'number' && node.x265_threads > 0 && (
                        <span className="text-[10px] font-mono px-1.5 py-0.5 rounded bg-purple-500/10 text-purple-300 border border-purple-500/25">
                          x265 {node.x265_threads}T
                        </span>
                      )}
                      {typeof node.nice_level === 'number' && node.nice_level > 0 && (
                        <span className="text-[10px] font-mono px-1.5 py-0.5 rounded bg-slate-800 text-slate-300 border border-slate-700">
                          nice {node.nice_level}
                        </span>
                      )}
                    </div>
                    <div className="text-xs text-slate-400 font-mono mt-0.5 flex flex-wrap items-center gap-x-2">
                      <span>{node.host || 'localhost'}</span>
                      {node.model && (
                        <>
                          <span className="text-slate-600">•</span>
                          <span className="font-sans text-slate-300">
                            {node.model} ({node.cores || 1} threads)
                          </span>
                        </>
                      )}
                    </div>
                  </div>

                  {/* Status / Active Badge & Processor Toggle */}
                  <div className="flex items-center space-x-2 shrink-0">
                    {node.active_encodes > 0 && (
                      <span className="inline-flex items-center space-x-1 px-2 py-0.5 rounded-full text-[11px] font-semibold bg-yellow-500/15 text-yellow-300 border border-yellow-500/30">
                        <Activity className="w-3 h-3 animate-pulse" />
                        <span>Encoding ×{node.active_encodes}</span>
                      </span>
                    )}
                    <span
                      className={`inline-flex items-center space-x-1 px-2.5 py-0.5 rounded-full text-[11px] font-semibold border ${
                        isDisabled
                          ? (isController && isOnline
                              ? 'bg-amber-500/10 text-amber-300 border-amber-500/30'
                              : 'bg-slate-800/80 text-slate-400 border-slate-700')
                          : isProbing
                          ? 'bg-slate-800 text-slate-300 border-slate-700'
                          : isOnline
                          ? 'bg-emerald-500/15 text-emerald-300 border-emerald-500/30'
                          : 'bg-rose-500/15 text-rose-300 border-rose-500/30'
                      }`}
                    >
                      {isDisabled ? (
                        <PauseCircle className="w-3 h-3" />
                      ) : isOnline ? (
                        <CheckCircle2 className="w-3 h-3" />
                      ) : (
                        <AlertCircle className="w-3 h-3" />
                      )}
                      <span>
                        {isDisabled
                          ? (isController && isOnline ? 'CPU Paused' : 'Disabled')
                          : isProbing
                          ? 'Probing...'
                          : isOnline
                          ? 'Online'
                          : 'Offline'}
                      </span>
                    </span>
                    <button
                      type="button"
                      role="switch"
                      aria-checked={isEnabled}
                      aria-label={`Toggle CPU x265 transcoding on ${displayTitle}`}
                      disabled={isLastEnabled || togglingNodeId !== null}
                      onClick={() => handleToggleNode(node)}
                      title={
                        isLastEnabled
                          ? 'At least one CPU processor must remain enabled'
                          : isEnabled
                          ? `Disable CPU x265 transcoding on ${displayTitle} (in-flight encodes will finish gracefully)`
                          : `Enable CPU x265 transcoding on ${displayTitle}`
                      }
                      className={`relative inline-flex h-5 w-9 flex-shrink-0 items-center rounded-full border-2 border-transparent transition-colors duration-200 ease-in-out focus:outline-none focus:ring-2 focus:ring-brand-500/50 ${
                        isToggling
                          ? 'opacity-60 cursor-wait'
                          : isLastEnabled
                          ? 'opacity-45 cursor-not-allowed'
                          : 'cursor-pointer'
                      } ${isEnabled ? 'bg-emerald-500' : 'bg-slate-700'}`}
                    >
                      <span
                        className={`pointer-events-none inline-block h-4 w-4 transform rounded-full bg-white shadow ring-0 transition duration-200 ease-in-out ${
                          isEnabled ? 'translate-x-4' : 'translate-x-0'
                        }`}
                      />
                    </button>
                  </div>
                </div>

                {/* Metrics Row */}
                {isOnline ? (
                  <div className="mt-3.5 space-y-3">
                    <div className={`grid grid-cols-1 sm:grid-cols-12 gap-3 items-center ${isDisabled ? 'opacity-60' : ''}`}>
                      {/* CPU Usage Bar */}
                      <div className="sm:col-span-5">
                        <div className="flex items-center justify-between text-xs mb-1">
                          <span className="flex items-center space-x-1.5 font-semibold text-white">
                            <Cpu className="w-3.5 h-3.5 text-yellow-400" />
                            <span>CPU Load</span>
                          </span>
                          <span className="font-mono font-semibold text-white">
                            {cpuPct !== null ? `${cpuPct}%` : '—'}
                          </span>
                        </div>
                        <div className="w-full h-2 rounded-full bg-slate-800/90 overflow-hidden">
                          <div
                            className={`h-full rounded-full transition-all duration-500 ${getCpuBarColor(cpuPct)}`}
                            style={{ width: `${cpuPct !== null ? Math.max(2, cpuPct) : 0}%` }}
                          />
                        </div>
                      </div>

                      {/* CPU Temperature */}
                      <div className="sm:col-span-2 flex sm:flex-col justify-between sm:justify-center sm:px-2">
                        <span className="text-[11px] text-slate-400 flex items-center space-x-1">
                          <Thermometer className="w-3.5 h-3.5 text-slate-400" />
                          <span>Temp</span>
                        </span>
                        <span className={`font-mono text-sm font-semibold ${getTempColorClass(node.temp)}`}>
                          {typeof node.temp === 'number' && node.temp > 0 ? `${node.temp}°C` : '—'}
                        </span>
                      </div>

                      {/* Memory */}
                      <div className="sm:col-span-3 flex sm:flex-col justify-between sm:justify-center">
                        <span className="text-[11px] text-slate-400 flex items-center space-x-1">
                          <MemoryStick className="w-3.5 h-3.5 text-slate-400" />
                          <span>Memory</span>
                        </span>
                        <span className="font-mono text-xs text-slate-200">
                          {memUsed !== null && memTotal !== null
                            ? `${memUsed} / ${memTotal} GB (${memPct}%)`
                            : '—'}
                        </span>
                      </div>

                      {/* Load Average */}
                      <div className="sm:col-span-2 flex sm:flex-col justify-between sm:justify-center sm:text-right">
                        <span className="text-[11px] text-slate-400 flex items-center sm:justify-end space-x-1">
                          <Gauge className="w-3.5 h-3.5 text-slate-400" />
                          <span>Load (1m/5m)</span>
                        </span>
                        <span className="font-mono text-xs text-slate-200">
                          {node.load_1m !== null && node.load_1m !== undefined
                            ? `${node.load_1m.toFixed(2)} / ${(node.load_5m ?? 0).toFixed(2)}`
                            : '—'}
                        </span>
                      </div>
                    </div>

                    {/* Optional Controller GPU Sub-Row */}
                    {node.gpu && node.gpu.gpu && (() => {
                      const gpuUtil = Number(node.gpu.utilization) || 0;
                      const encUtil = Number(node.gpu.encoder_utilization) || 0;
                      const gpuLoad = Math.max(gpuUtil, encUtil);
                      const vramUsed = node.gpu.memory_used ?? 0;
                      const vramTotal = node.gpu.memory_total ?? 0;
                      const vramPct = vramTotal > 0 ? Math.min(100, Math.round((vramUsed / vramTotal) * 100)) : 0;
                      return (
                        <div className="pt-3 border-t border-slate-800/80 grid grid-cols-1 sm:grid-cols-12 gap-3 items-center">
                          {/* GPU Load Bar */}
                          <div className="sm:col-span-5">
                            <div className="flex items-center justify-between text-xs mb-1">
                              <span className="flex items-center space-x-1.5 font-semibold text-white">
                                <GpuCardIcon className="w-3.5 h-3.5 text-emerald-400" />
                                <span>{node.gpu.gpu}</span>
                              </span>
                              <span className="font-mono font-semibold text-white">
                                {gpuLoad}%
                              </span>
                            </div>
                            <div className="w-full h-2 rounded-full bg-slate-800/90 overflow-hidden">
                              <div
                                className={`h-full rounded-full transition-all duration-500 ${getCpuBarColor(gpuLoad)}`}
                                style={{ width: `${Math.max(2, gpuLoad)}%` }}
                              />
                            </div>
                          </div>

                          {/* GPU Temperature */}
                          <div className="sm:col-span-2 flex sm:flex-col justify-between sm:justify-center sm:px-2">
                            <span className="text-[11px] text-slate-400 flex items-center space-x-1">
                              <Thermometer className="w-3.5 h-3.5 text-slate-400" />
                              <span>Temp</span>
                            </span>
                            <span className={`font-mono text-sm font-semibold ${getTempColorClass(node.gpu.temp, 60, 75)}`}>
                              {typeof node.gpu.temp === 'number' && node.gpu.temp > 0 ? `${node.gpu.temp}°C` : '—'}
                            </span>
                          </div>

                          {/* GPU VRAM */}
                          <div className="sm:col-span-3 flex sm:flex-col justify-between sm:justify-center">
                            <span className="text-[11px] text-slate-400 flex items-center space-x-1">
                              <MemoryStick className="w-3.5 h-3.5 text-slate-400" />
                              <span>VRAM</span>
                            </span>
                            <span className="font-mono text-xs text-slate-200">
                              {vramTotal > 0 ? `${vramUsed} / ${vramTotal} MB (${vramPct}%)` : '—'}
                            </span>
                          </div>

                          {/* GPU Core / NVENC */}
                          <div className="sm:col-span-2 flex sm:flex-col justify-between sm:justify-center sm:text-right">
                            <span className="text-[11px] text-slate-400 flex items-center sm:justify-end space-x-1">
                              <Gauge className="w-3.5 h-3.5 text-slate-400" />
                              <span>Core / NVENC</span>
                            </span>
                            <span className="font-mono text-xs text-slate-200">
                              {gpuUtil}% / {encUtil}%
                            </span>
                          </div>
                        </div>
                      );
                    })()}
                  </div>
                ) : (
                  !isDisabled && !isProbing && (
                    <div className="mt-2.5 text-xs text-rose-300/90 font-mono bg-rose-950/30 border border-rose-500/20 rounded-lg px-3 py-1.5">
                      {node.error || 'Unable to reach node via SSH'}
                    </div>
                  )
                )}
              </div>
            );
          })}
        </div>

        {/* Footer */}
        <div className="px-6 py-3.5 border-t border-slate-800/80 bg-slate-900/80 flex items-center justify-between shrink-0">
          <div className="text-xs text-slate-500">
            Toggle any processor off to stop new CPU x265 jobs (in-flight encodes finish gracefully) • Auto-refreshes every 3s
          </div>
          <button
            type="button"
            onClick={onClose}
            className="px-5 py-2 rounded-xl bg-black border border-slate-700/80 hover:bg-slate-800 text-white font-medium text-xs sm:text-sm transition-colors shadow-sm"
          >
            Close
          </button>
        </div>
      </div>
    </div>
  );

  return typeof document !== 'undefined'
    ? createPortal(modalContent, document.body)
    : modalContent;
}
