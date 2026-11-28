import React from 'react';
import { Film, Sparkles, Cpu, Zap, Video, ChevronDown, ChevronUp } from 'lucide-react';
import GpuCardIcon from '../icons/GpuCardIcon';
import Switch from './Switch';
import { DEFAULT_QUALITY_PROFILES } from './constants';

export default function TranscodingTab({ formData, onChange, showAdvanced, onToggleAdvanced }) {
  return (
    <div className="space-y-4 animate-in fade-in duration-150">
      <div>
        <h3 className="text-sm font-bold text-white tracking-wide flex items-center space-x-2">
          <Film className="w-4 h-4 text-brand-400" />
          <span>Transcoding & Video Quality</span>
        </h3>
        <p className="text-xs text-slate-400 mt-0.5">
          Configure HandBrake encoding profiles, GPU NVENC hardware acceleration, and CPU detelecine tuning.
        </p>
      </div>

      {/* Master Transcoding Toggle */}
      <div className="bg-slate-950/70 border border-slate-800/90 rounded-xl p-4 flex items-center justify-between">
        <div className="pr-4 space-y-0.5">
          <span className="text-xs font-semibold text-slate-200">HandBrake Compression Engine</span>
          <p className="text-[11px] text-slate-400">
            Re-encode ripped titles with H.265 (HEVC) for space savings and stream optimization instead of keeping raw MakeMKV bitstreams.
          </p>
        </div>
        <Switch
          checked={formData.transcode_enabled ?? false}
          onChange={() => onChange('transcode_enabled', !(formData.transcode_enabled ?? false))}
        />
      </div>

      {/* Quality Profiles (Easy Buttons) */}
      <div className="bg-slate-950/70 border border-slate-800/90 rounded-xl p-4 space-y-3">
        <div className="flex items-center justify-between">
          <label className="text-xs font-semibold text-slate-300 uppercase tracking-wider flex items-center space-x-1.5">
            <Sparkles className="w-3.5 h-3.5 text-brand-400" />
            <span>Quality Profiles (Easy Buttons)</span>
          </label>
          <span className={`text-[10px] font-mono font-bold px-2 py-0.5 rounded border ${
            (formData.quality_profile ?? 'auto') === 'auto'
              ? 'text-brand-300 bg-brand-500/10 border-brand-500/30'
              : 'text-amber-300 bg-amber-500/10 border-amber-500/30'
          }`}>
            {(formData.quality_profile ?? 'auto') === 'auto' ? 'Auto (Smart Detect)' : formData.quality_profile}
          </span>
        </div>

        <p className="text-[11px] text-slate-400 leading-relaxed">
          {(formData.quality_profile ?? 'auto') === 'auto'
            ? 'Smart Auto Mode actively resolves disc type & title. Standard DVDs transcode via CPU x265 with IVTC detelecine (and animation tuning for cartoons), Blu-rays transcode via NVIDIA NVENC with AC-3 640k audio, and 4K UHD discs use direct 1:1 passthrough to preserve HDR10/Dolby Vision and lossless audio.'
            : 'Locked Profile: All inserted discs will be encoded with this exact profile specification.'}
        </p>

        <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
          {DEFAULT_QUALITY_PROFILES.map(prof => {
            const isSelected = (formData.quality_profile ?? 'auto') === prof.id;
            return (
              <button
                key={prof.id}
                type="button"
                onClick={() => {
                  onChange('quality_profile', prof.id);
                  if (prof.id === 'dvd_live_action') {
                    onChange('encoder_type', 'cpu');
                    onChange('handbrake_quality', 20);
                  } else if (prof.id === 'dvd_animation') {
                    onChange('encoder_type', 'cpu');
                    onChange('handbrake_quality', 20);
                  } else if (prof.id === 'bluray_live_action') {
                    onChange('encoder_type', 'nvenc');
                    onChange('handbrake_quality', 22);
                  } else if (prof.id === 'bluray_animation') {
                    onChange('encoder_type', 'nvenc');
                    onChange('handbrake_quality', 20);
                  } else if (prof.id === 'bluray_archival') {
                    onChange('encoder_type', 'cpu');
                    onChange('handbrake_quality', 21);
                  } else if (prof.id === 'uhd_4k') {
                    onChange('encoder_type', 'passthrough');
                    onChange('handbrake_quality', 0);
                  } else if (prof.id === 'uhd_4k_compressed') {
                    onChange('encoder_type', 'nvenc');
                    onChange('handbrake_quality', 24);
                  }
                }}
                className={`flex flex-col items-start p-3 rounded-lg border text-left transition select-none ${
                  isSelected
                    ? 'bg-brand-500/15 border-brand-500/60 text-white shadow-sm shadow-brand-500/10 ring-1 ring-brand-500/30'
                    : 'bg-slate-900/80 border-slate-800 text-slate-300 hover:border-slate-700 hover:bg-slate-900'
                }`}
              >
                <div className="flex items-center justify-between w-full mb-1">
                  <div className="flex items-center space-x-1.5 font-semibold text-xs min-w-0">
                    {prof.id === 'auto' && <Sparkles className="w-4 h-4 text-brand-400 shrink-0" />}
                    {prof.id === 'dvd_live_action' && <Film className="w-4 h-4 text-sky-400 shrink-0" />}
                    {prof.id === 'dvd_animation' && <Sparkles className="w-4 h-4 text-amber-400 shrink-0" />}
                    {prof.id === 'bluray_live_action' && <GpuCardIcon className="w-4 h-4 text-emerald-400 shrink-0" />}
                    {prof.id === 'bluray_animation' && <GpuCardIcon className="w-4 h-4 text-teal-400 shrink-0" />}
                    {prof.id === 'bluray_archival' && <Cpu className="w-4 h-4 text-purple-400 shrink-0" />}
                    {prof.id === 'uhd_4k' && <Zap className="w-4 h-4 text-sky-400 shrink-0" />}
                    {prof.id === 'uhd_4k_compressed' && <GpuCardIcon className="w-4 h-4 text-sky-300 shrink-0" />}
                    <span className="truncate">{prof.name}</span>
                  </div>
                  <span className={`text-[9px] font-mono px-1.5 py-0.5 rounded border shrink-0 ml-1 ${
                    isSelected
                      ? 'bg-brand-500/20 text-brand-300 border-brand-500/40 font-bold'
                      : 'bg-slate-800 text-slate-400 border-slate-700'
                  }`}>
                    {prof.badge}
                  </span>
                </div>
                <p className="text-[11px] text-slate-400 leading-tight">
                  {prof.description}
                </p>
                <div className="mt-2 flex items-center justify-between w-full text-[10px] text-slate-400 font-mono">
                  <span>{prof.codec}</span>
                  <span>{prof.size}</span>
                </div>
              </button>
            );
          })}
        </div>

        {/* Toggle Fine Tuning */}
        <div className="pt-1">
          <button
            type="button"
            onClick={onToggleAdvanced}
            className="flex items-center space-x-1.5 text-xs text-slate-400 hover:text-slate-200 transition font-medium"
          >
            {showAdvanced ? <ChevronUp className="w-3.5 h-3.5" /> : <ChevronDown className="w-3.5 h-3.5" />}
            <span>{showAdvanced ? 'Hide Fine-Tuning & Manual Overrides' : 'Show Fine-Tuning & Manual Overrides'}</span>
          </button>
        </div>
      </div>

      {/* Fine-Tuning & Manual Overrides */}
      {showAdvanced && (
        <div className="space-y-4 pt-1 animate-in fade-in duration-200">
          {/* Transcode Engine: GPU vs CPU */}
          <div className="bg-slate-950/70 border border-slate-800/90 rounded-xl p-4 space-y-3">
            <div className="flex items-center justify-between">
              <label className="text-xs font-semibold text-slate-300 uppercase tracking-wider flex items-center space-x-1.5">
                <Cpu className="w-3.5 h-3.5 text-brand-500" />
                <span>Transcode Engine (Hardware vs. Archival)</span>
              </label>
              <span className={`text-[10px] font-mono font-bold px-2 py-0.5 rounded border ${
                (formData.encoder_type ?? 'nvenc') === 'cpu'
                  ? 'text-sky-400 bg-sky-500/10 border-sky-500/20'
                  : 'text-emerald-400 bg-emerald-500/10 border-emerald-500/20'
              }`}>
                {(formData.encoder_type ?? 'nvenc') === 'cpu' ? 'x265 Software (CPU)' : 'NVENC Hardware (GPU)'}
              </span>
            </div>

            <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
              <button
                type="button"
                onClick={() => onChange('encoder_type', 'nvenc')}
                className={`flex flex-col items-start p-3 rounded-lg border text-left transition ${
                  (formData.encoder_type ?? 'nvenc') !== 'cpu'
                    ? 'bg-emerald-500/15 border-emerald-500/50 text-white shadow-sm shadow-emerald-500/10'
                    : 'bg-slate-900 border-slate-800 text-slate-300 hover:border-slate-700 hover:text-white'
                }`}
              >
                <div className="flex items-center justify-between w-full mb-1">
                  <div className="flex items-center space-x-1.5 font-semibold text-xs">
                    <GpuCardIcon className="w-4 h-4 text-emerald-400 shrink-0" />
                    <span>GPU (NVENC)</span>
                  </div>
                  <span className={`text-[9px] font-mono px-1.5 py-0.5 rounded border ${
                    (formData.encoder_type ?? 'nvenc') !== 'cpu'
                      ? 'bg-emerald-500/20 text-emerald-300 border-emerald-500/40 font-bold'
                      : 'bg-slate-800 text-slate-400 border-slate-700'
                  }`}>
                    Fast
                  </span>
                </div>
                <p className="text-[11px] text-slate-400 leading-tight">
                  High-speed GPU transcodes (~2 min/ep). Larger file size (~250–380 MB).
                </p>
              </button>

              <button
                type="button"
                onClick={() => onChange('encoder_type', 'cpu')}
                className={`flex flex-col items-start p-3 rounded-lg border text-left transition ${
                  (formData.encoder_type ?? 'nvenc') === 'cpu'
                    ? 'bg-sky-500/15 border-sky-500/50 text-white shadow-sm shadow-sky-500/10'
                    : 'bg-slate-900 border-slate-800 text-slate-300 hover:border-slate-700 hover:text-white'
                }`}
              >
                <div className="flex items-center justify-between w-full mb-1">
                  <div className="flex items-center space-x-1.5 font-semibold text-xs">
                    <Cpu className="w-4 h-4 text-sky-400" />
                    <span>CPU (x265)</span>
                  </div>
                  <span className={`text-[9px] font-mono px-1.5 py-0.5 rounded border ${
                    (formData.encoder_type ?? 'nvenc') === 'cpu'
                      ? 'bg-sky-500/20 text-sky-300 border-sky-500/40 font-bold'
                      : 'bg-slate-800 text-slate-400 border-slate-700'
                  }`}>
                    Archival
                  </span>
                </div>
                <p className="text-[11px] text-slate-400 leading-tight">
                  Maximum compression (~15 min/ep). Smallest file size (~90–140 MB).
                </p>
              </button>
            </div>

            <p className="text-[11px] text-slate-500 leading-relaxed pt-1 border-t border-slate-800/60">
              {(formData.encoder_type ?? 'nvenc') === 'cpu'
                ? 'CPU mode utilizes your multi-core CPU with x265 to achieve maximum bit-rate efficiency and minimal disk footprint for permanent archiving.'
                : 'GPU mode utilizes the dedicated NVIDIA NVENC hardware encoder for high-throughput multi-disc transcoding with near-zero CPU load.'}
            </p>
          </div>

          {/* Video Transcode Quality Slider */}
          <div className="bg-slate-950/70 border border-slate-800/90 rounded-xl p-4 space-y-3">
            <div className="flex items-center justify-between">
              <label className="text-xs font-semibold text-slate-300 uppercase tracking-wider flex items-center space-x-1.5">
                <Video className="w-3.5 h-3.5 text-brand-500" />
                <span>Video Transcode Quality ({(formData.encoder_type ?? 'nvenc') === 'cpu' ? 'CRF' : 'CQ'})</span>
              </label>
              <div className="flex items-center space-x-2">
                <span className={`inline-flex items-center space-x-1 px-1.5 py-0.5 rounded text-[10px] font-bold border ${
                  (formData.encoder_type ?? 'nvenc') === 'cpu'
                    ? 'bg-sky-500/10 text-sky-400 border-sky-500/30'
                    : 'bg-emerald-500/10 text-emerald-400 border-emerald-500/30'
                }`}>
                  {(formData.encoder_type ?? 'nvenc') === 'cpu' ? (
                    <>
                      <Cpu className="w-3 h-3 text-sky-400" />
                      <span>CPU (x265)</span>
                    </>
                  ) : (
                    <>
                      <GpuCardIcon className="w-3 h-3 text-emerald-400 shrink-0" />
                      <span>GPU (NVENC)</span>
                    </>
                  )}
                </span>
                <span className="text-xs font-mono font-bold text-brand-400 bg-brand-500/10 px-2 py-0.5 rounded border border-brand-500/20">
                  {(formData.encoder_type ?? 'nvenc') === 'cpu' ? 'CRF' : 'CQ'} {formData.handbrake_quality ?? 20}
                </span>
              </div>
            </div>

            <div className="space-y-2">
              <div className="flex items-center space-x-3">
                <span className="text-[11px] text-slate-400 font-medium">14 (Near Lossless)</span>
                <input
                  type="range"
                  min="14"
                  max="32"
                  step="1"
                  value={formData.handbrake_quality ?? 20}
                  onChange={e => onChange('handbrake_quality', parseInt(e.target.value, 10))}
                  className="w-full accent-brand-500 cursor-pointer h-1.5 bg-slate-800 rounded-lg appearance-none"
                />
                <span className="text-[11px] text-slate-400 font-medium">32 (Compact)</span>
              </div>

              <div className="flex items-center justify-between text-[11px] text-slate-500 pt-0.5 flex-wrap gap-2">
                <span>Lower {(formData.encoder_type ?? 'nvenc') === 'cpu' ? 'CRF' : 'CQ'} = higher visual quality & bitrate.</span>
                <div className="flex items-center space-x-1.5">
                  <span className="text-[10px] text-slate-400 font-medium mr-0.5">Presets:</span>
                  {[
                    { q: 18, label: '18 (Pristine)' },
                    { q: 20, label: '20 (Live Action)' },
                    { q: 22, label: '22 (Cartoon)' },
                    { q: 26, label: '26 (Compact)' },
                  ].map(({ q, label }) => (
                    <button
                      key={q}
                      type="button"
                      onClick={() => onChange('handbrake_quality', q)}
                      className={`px-2 py-0.5 rounded text-[10px] font-mono border transition ${
                        (formData.handbrake_quality ?? 20) === q
                          ? 'bg-brand-500/20 border-brand-500/40 text-brand-300 font-bold'
                          : 'bg-slate-900 border-slate-700/60 text-slate-400 hover:text-slate-200 hover:border-slate-600'
                      }`}
                    >
                      {label}
                    </button>
                  ))}
                </div>
              </div>
            </div>
          </div>
        </div>
      )}

      {/* Concurrency Sockets & Limits */}
      <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
        <div className="bg-slate-950/70 border border-slate-800/90 rounded-xl p-3.5 space-y-2">
          <label className="block text-xs font-semibold text-yellow-400 uppercase tracking-wider">
            Max CPU Transcodes (Max: {formData.numa_nodes_count || 2} Slots)
          </label>
          <input
            type="number"
            value={Math.min(formData.max_cpu_transcodes ?? 2, formData.numa_nodes_count || 2)}
            onChange={e => {
              const maxAllowed = formData.numa_nodes_count || 2;
              const rawVal = parseInt(e.target.value, 10);
              const val = isNaN(rawVal) ? 1 : Math.min(Math.max(rawVal, 1), maxAllowed);
              onChange('max_cpu_transcodes', val);
            }}
            min="1"
            max={formData.numa_nodes_count || 2}
            className="w-full bg-slate-950 border border-slate-700 rounded-lg px-3 py-2 text-sm text-white focus:outline-none focus:border-yellow-500 font-mono"
          />
          <p className="text-[11px] text-slate-500">
            {Number(formData.numa_nodes_count || 2) > 2
              ? `1 parallel encode per local CPU socket (NUMA node) plus remote worker node(s) (${formData.numa_nodes_count} slots total).`
              : `Locked to 1 parallel encode per physical CPU socket (${formData.numa_nodes_count || 2} sockets) to prevent memory bus contention.`}
          </p>
        </div>

        <div className="bg-slate-950/70 border border-slate-800/90 rounded-xl p-3.5 space-y-2">
          <label className="block text-xs font-semibold text-emerald-400 uppercase tracking-wider">
            Max GPU Transcodes (NVIDIA NVENC)
          </label>
          <input
            type="number"
            value={formData.max_gpu_transcodes ?? formData.max_concurrent_transcodes ?? 3}
            onChange={e => onChange('max_gpu_transcodes', parseInt(e.target.value, 10) || 1)}
            min="1"
            max="8"
            className="w-full bg-slate-950 border border-slate-700 rounded-lg px-3 py-2 text-sm text-white focus:outline-none focus:border-emerald-500 font-mono"
          />
          <p className="text-[11px] text-slate-500">
            Concurrent hardware streams on dedicated NVIDIA GPU (independent of CPU).
          </p>
        </div>
      </div>
    </div>
  );
}
