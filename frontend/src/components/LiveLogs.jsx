import React, { useEffect, useRef, useState } from 'react';
import { Terminal, Trash2, ChevronDown, ChevronUp } from 'lucide-react';

export default function LiveLogs({ logs, onClear }) {
  const containerRef = useRef(null);
  const [autoScroll, setAutoScroll] = useState(true);
  const [isExpanded, setIsExpanded] = useState(false);

  useEffect(() => {
    if (isExpanded && autoScroll && containerRef.current) {
      containerRef.current.scrollTop = containerRef.current.scrollHeight;
    }
  }, [logs, autoScroll, isExpanded]);

  return (
    <div className="bg-surface-925/95 border border-slate-800/90 rounded-2xl shadow-xl overflow-hidden transition-all">
      <div 
        onClick={() => setIsExpanded(!isExpanded)}
        className={`flex items-center justify-between p-5 cursor-pointer select-none hover:bg-slate-800/20 transition ${
          isExpanded ? 'border-b border-slate-800/60' : ''
        }`}
      >
        <div className="flex items-center space-x-3">
          <div className="p-2 bg-surface-800 rounded-xl border border-slate-700/60 text-slate-400 shrink-0 flex items-center justify-center">
            <Terminal className="w-5 h-5 text-slate-400" />
          </div>
          <div>
            <div className="flex items-center space-x-2">
              <h2 className="text-base font-bold text-white tracking-wide">Live System Logs</h2>
              <span className="pill-neutral">
                {logs.length}
              </span>
            </div>
            <p className="text-xs text-slate-400">Real-time daemon events and processing telemetry</p>
          </div>
        </div>

        <div className="flex items-center space-x-3 text-slate-400">
          {isExpanded && (
            <>
              <label 
                onClick={e => e.stopPropagation()} 
                className="flex items-center space-x-1.5 cursor-pointer text-xs text-slate-400 hover:text-slate-200 transition"
              >
                <input
                  type="checkbox"
                  checked={autoScroll}
                  onChange={e => setAutoScroll(e.target.checked)}
                  className="rounded bg-slate-800 border-slate-700 text-brand-500 focus:ring-0 w-3.5 h-3.5"
                />
                <span>Auto-scroll</span>
              </label>
              <button
                onClick={e => {
                  e.stopPropagation();
                  onClear();
                }}
                className="p-1.5 text-slate-400 hover:text-white rounded-lg hover:bg-slate-800 transition"
                title="Clear logs"
              >
                <Trash2 className="w-4 h-4 text-slate-400 hover:text-rose-400" />
              </button>
            </>
          )}
          <button 
            className="p-1 text-slate-400 hover:text-white rounded-lg hover:bg-slate-800/60 transition"
            title={isExpanded ? 'Collapse logs' : 'Expand logs'}
          >
            {isExpanded ? <ChevronUp className="w-5 h-5" /> : <ChevronDown className="w-5 h-5" />}
          </button>
        </div>
      </div>

      {isExpanded && (
        <div className="p-5 pt-4">
          <div 
            ref={containerRef}
            className="h-[42rem] min-h-[12rem] resize-y overflow-y-auto font-mono text-[11px] space-y-1 p-3.5 bg-slate-950/60 rounded-xl border border-slate-800/80 text-slate-300"
          >
            {logs.length === 0 ? (
              <div className="text-slate-600 italic py-4">Waiting for rip and identification events...</div>
            ) : (
              logs.map((log, idx) => (
                <div key={idx} className="leading-relaxed break-all">
                  <span className="text-slate-500 mr-2">[{log.time}]</span>
                  <span className={
                    log.level === 'error' ? 'text-red-400 font-bold' :
                    log.level === 'warning' ? 'text-amber-400' :
                    log.level === 'ai' ? 'text-brand-400 font-bold' :
                    'text-slate-300'
                  }>
                    {log.text}
                  </span>
                </div>
              ))
            )}
          </div>
        </div>
      )}
    </div>
  );
}
