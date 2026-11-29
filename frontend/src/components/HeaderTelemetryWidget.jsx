import React from 'react';
import { Cpu, Activity, Thermometer, Server } from 'lucide-react';
import GpuCardIcon from './icons/GpuCardIcon';

export default function HeaderTelemetryWidget({ cpuInfo, gpuInfo, settings, onOpenCluster }) {
  if (!cpuInfo && !gpuInfo) return null;

  const configuredRemotes = Array.isArray(settings?.remote_transcode_nodes)
    ? settings.remote_transcode_nodes.length
    : 0;
  const totalConfigured = 1 + configuredRemotes;
  const enabledRemoteCount = Array.isArray(settings?.remote_transcode_nodes)
    ? settings.remote_transcode_nodes.filter(n => n?.enabled !== false).length
    : 0;
  const enabledSystems = (settings?.local_cpu_enabled !== false ? 1 : 0) + enabledRemoteCount;

  return (
    <button
      type="button"
      onClick={onOpenCluster}
      title="Click to inspect CPU usage, temperatures, and memory across all cluster systems"
      className="hidden sm:flex items-center space-x-3 px-3 py-1.5 rounded-lg bg-surface-900 border border-slate-800 hover:border-brand-500/50 hover:bg-slate-800/80 text-xs shadow-sm font-mono transition cursor-pointer group text-left"
    >
      <div className="flex flex-col justify-center space-y-1">
        {/* CPU Stats */}
        {cpuInfo && (() => {
          const cpuPct = cpuInfo.utilization || 0;
          const isCpuActive = cpuPct >= 10;
          return (
            <div
              className="flex items-center space-x-2.5"
              title={`${cpuInfo.model || 'CPU'} (${cpuInfo.cores || 1} Cores) | Usage: ${cpuPct}% | Temp: ${cpuInfo.temp || 0}°C | Memory: ${cpuInfo.memory_used_gb || 0}GB / ${cpuInfo.memory_total_gb || 0}GB`}
            >
              <div className={`flex items-center space-x-1.5 font-sans font-semibold min-w-[58px] transition-colors ${
                isCpuActive ? 'text-yellow-400' : 'text-slate-400'
              }`}>
                <Cpu className={`w-3.5 h-3.5 shrink-0 ${isCpuActive ? 'text-yellow-400' : 'text-slate-400'}`} />
                <span>CPU</span>
              </div>
              <span className="text-slate-700">•</span>
              <div className={`flex items-center space-x-1.5 min-w-[70px] transition-colors ${
                isCpuActive ? 'text-slate-300' : 'text-slate-400'
              }`}>
                <Activity className={`w-3.5 h-3.5 shrink-0 ${isCpuActive ? 'text-yellow-400' : 'text-slate-500'}`} />
                <span>{cpuPct}% CPU</span>
              </div>
              <span className="text-slate-700">•</span>
              <div className="flex items-center space-x-1.5">
                <Thermometer className={`w-3.5 h-3.5 shrink-0 ${cpuInfo.temp > 85 ? 'text-rose-400' : cpuInfo.temp > 75 ? 'text-amber-400' : 'text-emerald-400'}`} />
                <span className={cpuInfo.temp > 85 ? 'text-rose-400 font-semibold' : cpuInfo.temp > 75 ? 'text-amber-400' : 'text-slate-300'}>
                  {cpuInfo.temp}°C
                </span>
              </div>
            </div>
          );
        })()}

        {/* GPU Stats */}
        {gpuInfo && (() => {
          const gpuUtil = gpuInfo.utilization || 0;
          const encUtil = gpuInfo.encoder_utilization || 0;
          const isGpuActive = Math.max(gpuUtil, encUtil) >= 10;
          const label = gpuInfo.gpu ? gpuInfo.gpu.replace(/^NVIDIA\s+/i, '') : 'GPU';
          return (
            <div
              className="flex items-center space-x-2.5"
              title={`${gpuInfo.gpu || 'GPU'}: ${gpuUtil}% GPU Core, ${encUtil}% NVENC, ${gpuInfo.temp || 0}°C, Memory: ${gpuInfo.memory_used || 0}MB / ${gpuInfo.memory_total || 0}MB`}
            >
              <div className={`flex items-center space-x-1.5 font-sans font-semibold min-w-[58px] transition-colors ${
                isGpuActive ? 'text-emerald-400' : 'text-slate-400'
              }`}>
                <GpuCardIcon className={`w-3.5 h-3.5 shrink-0 ${isGpuActive ? 'text-emerald-400' : 'text-slate-400'}`} />
                <span>{label}</span>
              </div>
              <span className="text-slate-700">•</span>
              <div className={`flex items-center space-x-1.5 min-w-[70px] transition-colors ${
                isGpuActive ? 'text-slate-300' : 'text-slate-400'
              }`}>
                <Activity className={`w-3.5 h-3.5 shrink-0 ${isGpuActive ? 'text-emerald-400' : 'text-slate-500'}`} />
                <span>{encUtil > 0 ? `${encUtil}% ENC` : `${gpuUtil}% GPU`}</span>
              </div>
              <span className="text-slate-700">•</span>
              <div className="flex items-center space-x-1.5">
                <Thermometer className={`w-3.5 h-3.5 shrink-0 ${gpuInfo.temp > 75 ? 'text-rose-400' : gpuInfo.temp > 60 ? 'text-amber-400' : 'text-emerald-400'}`} />
                <span className={gpuInfo.temp > 75 ? 'text-rose-400 font-semibold' : gpuInfo.temp > 60 ? 'text-amber-400' : 'text-slate-300'}>
                  {gpuInfo.temp}°C
                </span>
              </div>
            </div>
          );
        })()}
      </div>

      {configuredRemotes > 0 && (
        <div className="pl-2.5 border-l border-slate-800 group-hover:border-slate-700 flex flex-col items-center justify-center text-slate-400 group-hover:text-brand-400 transition-colors">
          <Server className="w-3.5 h-3.5" />
          <span className="text-[10px] font-sans font-semibold mt-0.5">
            {enabledSystems < totalConfigured ? `${enabledSystems}/${totalConfigured}` : enabledSystems}
          </span>
        </div>
      )}
    </button>
  );
}
