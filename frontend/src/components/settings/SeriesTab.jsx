import React from 'react';
import { Tv, Check, Plus, Trash2, Archive, Loader2 } from 'lucide-react';

export default function SeriesTab({
  allowedSeriesCount,
  loadingSeries,
  allDisplaySeries,
  isSeriesAllowed,
  onToggleSeries,
  onSelectAll,
  onClearAll,
  onRemoveCustom,
  onResetHistory,
  resettingSeries,
  customInput,
  onCustomInputChange,
  onAddCustom,
}) {
  return (
    <div className="space-y-4 animate-in fade-in duration-150">
      <div>
        <h3 className="text-sm font-bold text-white tracking-wide flex items-center space-x-2">
          <Tv className="w-4 h-4 text-brand-400" />
          <span>Series Re-Ripping & Box Sets</span>
        </h3>
        <p className="text-xs text-slate-400 mt-0.5">
          Discs matching allowed series bypass duplicate locks so box sets can be re-ripped at upgraded HandBrake quality settings without manual intervention.
        </p>
      </div>

      <div className="bg-slate-950/70 border border-slate-800/90 rounded-xl p-4 space-y-3">
        <div className="flex items-center justify-between">
          <div className="flex items-center space-x-2">
            <span className="text-xs font-semibold text-slate-300 uppercase tracking-wider">
              Allowed Series
            </span>
            <span className={`text-[10px] font-mono font-bold px-2 py-0.5 rounded border ${
              allowedSeriesCount > 0
                ? 'text-brand-300 bg-brand-500/10 border-brand-500/30'
                : 'text-slate-400 bg-slate-900 border-slate-800'
            }`}>
              {allowedSeriesCount} Allowed
            </span>
          </div>

          {/* Quick Actions */}
          <div className="flex items-center space-x-2">
            <button
              type="button"
              onClick={onSelectAll}
              className="px-2.5 py-1 text-xs font-medium rounded-lg bg-slate-900 hover:bg-slate-800 text-white border border-slate-700 hover:border-slate-600 transition"
            >
              Select All
            </button>
            <button
              type="button"
              onClick={onClearAll}
              className="px-2.5 py-1 text-xs font-medium rounded-lg bg-slate-900 hover:bg-slate-800 text-white border border-slate-700 hover:border-slate-600 transition"
            >
              Clear All
            </button>
          </div>
        </div>

        {/* Series List */}
        <div className="space-y-1.5 max-h-64 overflow-y-auto pr-1">
          {loadingSeries ? (
            <div className="py-6 text-center text-xs text-slate-500 flex items-center justify-center space-x-2">
              <Loader2 className="w-4 h-4 animate-spin text-brand-500" />
              <span>Loading series history from database...</span>
            </div>
          ) : allDisplaySeries.length === 0 ? (
            <div className="py-6 px-3 text-center text-xs text-slate-500 bg-slate-900/50 rounded-lg border border-slate-800/60">
              No ripped TV series detected yet. Add a custom title below.
            </div>
          ) : (
            allDisplaySeries.map(item => {
              const isAllowed = isSeriesAllowed(item.title);
              return (
                <div
                  key={item.title}
                  onClick={() => onToggleSeries(item.title)}
                  className={`flex items-center justify-between p-2.5 rounded-lg border cursor-pointer transition select-none ${
                    isAllowed
                      ? 'bg-brand-500/10 border-brand-500/40 text-white'
                      : 'bg-slate-900/60 border-slate-800/80 text-slate-300 hover:border-slate-700 hover:bg-slate-900'
                  }`}
                >
                  <div className="flex items-center space-x-2.5 min-w-0">
                    <div className={`w-4 h-4 rounded flex items-center justify-center border transition ${
                      isAllowed
                        ? 'bg-brand-500 border-brand-400 text-white'
                        : 'border-slate-700 bg-slate-950 text-transparent'
                    }`}>
                      <Check className="w-3 h-3 stroke-[3]" />
                    </div>
                    <div className="min-w-0">
                      <div className="text-xs font-semibold truncate flex items-center space-x-1.5">
                        <span className="truncate">{item.title}</span>
                        {item.isCustom && (
                          <span className="text-[9px] font-mono px-1 py-0.2 rounded bg-slate-800 text-slate-400 border border-slate-700">
                            Custom
                          </span>
                        )}
                      </div>
                      {item.meta && (
                        <div className="text-[10px] text-slate-400 flex items-center space-x-1.5 mt-0.5">
                          <span>{item.meta.disc_count} discs</span>
                          <span>•</span>
                          <span>{item.meta.track_count} tracks</span>
                          {item.meta.seasonsText && (
                            <>
                              <span>•</span>
                              <span>{item.meta.seasonsText}</span>
                            </>
                          )}
                        </div>
                      )}
                    </div>
                  </div>

                  <div className="flex items-center space-x-1 shrink-0 ml-2" onClick={e => e.stopPropagation()}>
                    {item.isCustom ? (
                      <button
                        type="button"
                        onClick={() => onRemoveCustom(item.title)}
                        className="p-1 text-slate-500 hover:text-rose-400 rounded hover:bg-slate-800 transition"
                        title="Remove custom series"
                      >
                        <Trash2 className="w-3.5 h-3.5" />
                      </button>
                    ) : (
                      <button
                        type="button"
                        onClick={() => onResetHistory(item.title)}
                        disabled={resettingSeries === item.title}
                        className="p-1 text-slate-500 hover:text-amber-400 rounded hover:bg-slate-800 transition disabled:opacity-50"
                        title={`Archive past database history for "${item.title}"`}
                      >
                        {resettingSeries === item.title ? (
                          <Loader2 className="w-3.5 h-3.5 animate-spin" />
                        ) : (
                          <Archive className="w-3.5 h-3.5" />
                        )}
                      </button>
                    )}
                  </div>
                </div>
              );
            })
          )}
        </div>

        {/* Add Custom Series Input */}
        <div className="flex items-center space-x-2 pt-2 border-t border-slate-800/60">
          <input
            type="text"
            value={customInput}
            onChange={e => onCustomInputChange(e.target.value)}
            onKeyDown={e => {
              if (e.key === 'Enter') {
                e.preventDefault();
                onAddCustom();
              }
            }}
            placeholder="Add other series title (e.g. Star Trek: Enterprise)..."
            className="flex-1 bg-slate-950 border border-slate-800 rounded-lg px-3 py-1.5 text-xs text-white placeholder-slate-500 focus:outline-none focus:border-brand-500"
          />
          <button
            type="button"
            onClick={onAddCustom}
            disabled={!customInput.trim()}
            className="flex items-center space-x-1 px-3 py-1.5 text-xs font-semibold rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-200 border border-slate-700 transition disabled:opacity-40"
          >
            <Plus className="w-3.5 h-3.5" />
            <span>Add</span>
          </button>
        </div>
      </div>
    </div>
  );
}
