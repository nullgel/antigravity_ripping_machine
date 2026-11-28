import React, { useState, useMemo } from 'react';
import { History, Play, CheckCircle2, AlertCircle, Clock, ChevronDown, ChevronUp, Loader2, Trash2 } from 'lucide-react';
import { formatEta } from '../utils/formatters';

function formatEtaTime(sec) {
  return formatEta(sec, { emptyLabel: '' });
}

export default function RecentJobs({ jobs, drives = [], activeJobs = {}, onResumeRaw, onClear }) {
  const [isExpanded, setIsExpanded] = useState(false);

  const drivesMap = useMemo(() => {
    const map = {};
    for (const d of (drives || [])) {
      if (d.device_path) map[d.device_path] = d;
    }
    return map;
  }, [drives]);

  if (!jobs || jobs.length === 0) {
    return null;
  }

  const formatJobTime = (timestamp) => {
    if (!timestamp) return '';
    try {
      const hasTimezone = timestamp.endsWith('Z') || /[+-]\d{2}:?\d{2}$/.test(timestamp);
      const date = new Date(hasTimezone ? timestamp : timestamp + 'Z');
      if (isNaN(date.getTime())) return timestamp;
      return date.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false });
    } catch {
      return timestamp;
    }
  };

  return (
    <div className="bg-surface-900/90 border border-slate-800/90 rounded-2xl shadow-xl backdrop-blur-sm overflow-hidden transition-all">
      <div 
        onClick={() => setIsExpanded(!isExpanded)}
        className={`flex items-center justify-between p-5 cursor-pointer select-none hover:bg-slate-800/20 transition ${
          isExpanded ? 'border-b border-slate-800/60' : ''
        }`}
      >
        <div className="flex items-center space-x-3">
          <div className="p-2 bg-surface-800 rounded-xl border border-slate-700/60 text-slate-400 shrink-0 flex items-center justify-center">
            <History className="w-5 h-5 text-slate-400" />
          </div>
          <div>
            <div className="flex items-center space-x-2">
              <h2 className="text-base font-bold text-white tracking-wide">Recent Ingestion Jobs</h2>
              <span className="pill-neutral">
                {jobs.length}
              </span>
            </div>
            <p className="text-xs text-slate-400">History of completed and active disc rip workflows</p>
          </div>
        </div>
        <div className="flex items-center space-x-2 text-slate-400">
          {onClear && (
            <button
              onClick={(e) => {
                e.stopPropagation();
                onClear();
              }}
              className="p-1.5 text-slate-400 hover:text-white rounded-lg hover:bg-slate-800 transition"
              title="Clear recent jobs"
            >
              <Trash2 className="w-4 h-4 text-slate-400 hover:text-rose-400" />
            </button>
          )}
          <button 
            className="p-1 text-slate-400 hover:text-white rounded-lg hover:bg-slate-800/60 transition"
            title={isExpanded ? 'Collapse jobs' : 'Expand jobs'}
          >
            {isExpanded ? <ChevronUp className="w-5 h-5" /> : <ChevronDown className="w-5 h-5" />}
          </button>
        </div>
      </div>

      {isExpanded && (
        <div className="divide-y divide-slate-800/60 max-h-[36rem] overflow-y-auto font-mono text-xs">
          {jobs.slice(0, 30).map((job) => {
            const liveJob = (activeJobs && activeJobs[job.id]) ||
              (job.status === 'ripping' || job.status === 'transcoding' ? {
                ...job,
                job_id: job.id,
                stage: job.status,
                operation: job.status === 'ripping' ? `Ripping ${job.disc_label || 'disc'}` : 'Transcoding',
                progress: job.progress || 0,
                eta: job.eta_seconds || 0
              } : null);
            const isCompleted = job.status === 'completed' && !liveJob;
            const isFailed = job.status === 'failed' && !liveJob;
            const isLive = Boolean(liveJob);
            const isRipping = isLive || job.status === 'ripping' || job.status === 'transcoding';

            const formattedTime = formatJobTime(job.started_at);

            const currentStatus = isLive ? (liveJob.operation || liveJob.stage || 'processing') : job.status;

            return (
              <div key={job.id} className="p-4 hover:bg-slate-800/30 transition flex flex-col gap-2.5">
                <div className="flex items-center justify-between gap-4">
                  <div className="flex items-center space-x-3 min-w-0">
                    {isCompleted && <CheckCircle2 className="w-4 h-4 text-emerald-400 flex-shrink-0" />}
                    {isFailed && <AlertCircle className="w-4 h-4 text-rose-400 flex-shrink-0" />}
                    {isRipping && <Clock className="w-4 h-4 text-brown-400 animate-pulse flex-shrink-0" />}

                    <div className="min-w-0 truncate">
                      <span className="font-bold text-slate-200 mr-2">{job.disc_label || 'Unknown Disc'}</span>
                      <span className="text-slate-500 text-[11px] mr-2 inline-flex items-center gap-1.5 align-middle">
                        {drivesMap[job.optical_device]?.tray_label && (
                          <span
                            className="inline-flex items-center px-1.5 py-0.5 rounded text-[10px] font-mono font-bold border border-slate-700/80 bg-slate-950 text-white shadow-sm"
                            title={`Drive ${drivesMap[job.optical_device].tray_label} (${job.optical_device})`}
                          >
                            {drivesMap[job.optical_device].tray_label}
                          </span>
                        )}
                        <span>[{job.optical_device || 'Staging'}]</span>
                      </span>
                      {job.error_message && (
                        <span className="text-rose-400/90 text-[11px] truncate block font-sans mt-0.5" title={job.error_message}>
                          {job.error_message}
                        </span>
                      )}
                    </div>
                  </div>

                  <div className="flex items-center space-x-3 flex-shrink-0">
                    <span className="text-slate-500 text-[11px]">{formattedTime}</span>
                    
                    <span className={`px-2.5 py-0.5 rounded-full text-[11px] font-mono font-semibold border shadow-sm ${
                      isCompleted ? 'bg-emerald-500/15 text-emerald-300 border-emerald-500/30' :
                      isFailed ? 'bg-rose-500/15 text-rose-300 border-rose-500/30' :
                      'bg-amber-500/15 text-amber-300 border-amber-500/30 animate-pulse'
                    }`}>
                      {currentStatus}
                    </span>

                    {isFailed && onResumeRaw && (
                      <button
                        onClick={() => onResumeRaw(`${job.id}_${job.disc_label}`, job.disc_label || 'Disc')}
                        className="px-2 py-1 text-[11px] font-sans font-medium rounded bg-brand-600/80 hover:bg-brand-500 text-white transition flex items-center space-x-1"
                        title="Analyze and identify already-ripped tracks with Gemini AI"
                      >
                        <Play className="w-3 h-3 fill-current" />
                        <span>Process Ripped MKVs</span>
                      </button>
                    )}
                  </div>
                </div>

                {isLive && (
                  <div className="pt-2 border-t border-slate-800/50">
                    <div className="flex justify-between items-center text-xs text-slate-400 mb-1">
                      <span className="font-medium text-slate-300 flex items-center space-x-1.5">
                        <Loader2 className="w-3 h-3 animate-spin text-brand-400" />
                        <span>{(() => {
                          const opText = liveJob.operation || liveJob.stage || 'Processing';
                          return opText.charAt(0).toUpperCase() + opText.slice(1);
                        })()}</span>
                        {liveJob.track_id && <span className="text-slate-500">({liveJob.track_id.split('_').pop()})</span>}
                      </span>
                      <span className="font-mono text-brand-400 font-bold">{Math.round(liveJob.progress || 0)}%</span>
                    </div>

                    <div className="w-full bg-slate-800 rounded-full h-1.5 overflow-hidden">
                      <div
                        className="bg-gradient-to-r from-brand-600 to-teal-400 h-full rounded-full transition-all duration-300 ease-out shadow-sm shadow-brand-500/50"
                        style={{ width: `${Math.min(100, Math.max(0, liveJob.progress || 0))}%` }}
                      />
                    </div>

                    <div className="flex justify-between items-center text-[10px] text-slate-500 mt-1 font-mono">
                      <span>
                        {liveJob.stage === 'ripping'
                          ? (liveJob.read_speed_multiplier
                              ? `${liveJob.read_speed_multiplier.toFixed(1)}x${liveJob.read_speed_mb ? ` (${liveJob.read_speed_mb.toFixed(1)} MB/s)` : ''}`
                              : 'Reading optical disc sectors...')
                          : (liveJob.fps ? `${liveJob.fps} fps` : 'Processing...')}
                      </span>
                      <span>
                        {(() => {
                          const trackEta = liveJob.track_eta !== undefined ? liveJob.track_eta : (liveJob.eta !== undefined ? liveJob.eta : liveJob.eta_seconds);
                          const totalEta = liveJob.total_eta !== undefined ? liveJob.total_eta : liveJob.disc_eta;
                          return formatEtaTime(totalEta || trackEta);
                        })()}
                      </span>
                    </div>
                  </div>
                )}
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}
