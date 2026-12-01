import React, { useState, useEffect, useRef } from 'react';
import { X, Save, Settings } from 'lucide-react';
import { SETTINGS_TABS } from './settings/constants';
import GeneralTab from './settings/GeneralTab';
import TranscodingTab from './settings/TranscodingTab';
import ClusterTab from './settings/ClusterTab';
import DrivesTab from './settings/DrivesTab';
import AudioTab from './settings/AudioTab';
import SeriesTab from './settings/SeriesTab';
import IntegrationsTab from './settings/IntegrationsTab';

export default function SettingsModal({ isOpen, onClose, onSave, currentSettings }) {
  const [activeTab, setActiveTab] = useState('general');
  const [formData, setFormData] = useState(currentSettings || {});
  const [rippedSeries, setRippedSeries] = useState([]);
  const [loadingSeries, setLoadingSeries] = useState(false);
  const [customInput, setCustomInput] = useState('');
  const [resettingSeries, setResettingSeries] = useState(null);
  const [showAdvanced, setShowAdvanced] = useState(false);
  const [geminiModels, setGeminiModels] = useState([]);
  const [loadingModels, setLoadingModels] = useState(false);
  const [copiedTvLink, setCopiedTvLink] = useState(false);
  const [clusterStatus, setClusterStatus] = useState(null);
  const [loadingCluster, setLoadingCluster] = useState(false);

  const prevOpenRef = useRef(false);
  const initializedRef = useRef(false);

  useEffect(() => {
    if (isOpen) {
      if (!prevOpenRef.current || (!initializedRef.current && currentSettings && Object.keys(currentSettings).length > 0)) {
        setFormData(currentSettings || {});
        if (currentSettings && Object.keys(currentSettings).length > 0) {
          initializedRef.current = true;
        }
      }
    } else {
      initializedRef.current = false;
    }
    prevOpenRef.current = isOpen;
  }, [isOpen, currentSettings]);

  const fetchRippedSeries = async () => {
    setLoadingSeries(true);
    try {
      const res = await fetch('/api/series/ripped');
      if (res.ok) {
        const data = await res.json();
        setRippedSeries(Array.isArray(data) ? data : []);
      }
    } catch (err) {
      console.error('Failed to load ripped series:', err);
    } finally {
      setLoadingSeries(false);
    }
  };

  const fetchGeminiModels = async (forceRefresh = false) => {
    setLoadingModels(true);
    try {
      const key = formData.gemini_api_key || currentSettings?.gemini_api_key || '';
      const keyParam = key ? `?api_key=${encodeURIComponent(key)}` : '';
      const refreshParam = forceRefresh ? `${keyParam ? '&' : '?'}force_refresh=true` : '';
      const res = await fetch(`/api/gemini/models${keyParam}${refreshParam}`);
      if (res.ok) {
        const data = await res.json();
        if (Array.isArray(data) && data.length > 0) {
          setGeminiModels(data);
        }
      }
    } catch (err) {
      console.error('Failed to load Gemini models:', err);
    } finally {
      setLoadingModels(false);
    }
  };

  const fetchClusterTelemetry = async (force = false) => {
    setLoadingCluster(true);
    try {
      const res = await fetch(`/api/cluster/telemetry${force ? '?force=true' : ''}`);
      if (res.ok) {
        const data = await res.json();
        setClusterStatus(data);
      }
    } catch (err) {
      console.error('Failed to load cluster telemetry:', err);
    } finally {
      setLoadingCluster(false);
    }
  };

  useEffect(() => {
    if (isOpen) {
      fetchRippedSeries();
      fetchGeminiModels();
    }
  }, [isOpen]);

  useEffect(() => {
    if (isOpen && activeTab === 'cluster') {
      fetchClusterTelemetry(false);
    }
  }, [isOpen, activeTab]);

  if (!isOpen) return null;

  const handleChange = (field, val) => {
    setFormData(prev => ({ ...prev, [field]: val }));
  };

  const allowedSeriesList = Array.isArray(formData.allowed_rerip_series) ? formData.allowed_rerip_series : [];

  const norm = (s) => (s || '').toLowerCase().replace(/[^a-z0-9]/g, '');

  const isSeriesAllowed = (title) => {
    const n = norm(title);
    if (!n) return false;
    return allowedSeriesList.some(a => {
      const na = norm(a);
      return na && (na === n || na.includes(n) || n.includes(na));
    });
  };

  const toggleSeries = (title) => {
    const n = norm(title);
    const exists = allowedSeriesList.some(a => {
      const na = norm(a);
      return na && (na === n || na.includes(n) || n.includes(na));
    });
    let updated;
    if (exists) {
      updated = allowedSeriesList.filter(a => {
        const na = norm(a);
        return !(na && (na === n || na.includes(n) || n.includes(na)));
      });
    } else {
      updated = [...allowedSeriesList, title];
    }
    handleChange('allowed_rerip_series', updated);
  };

  const handleSelectAllSeries = () => {
    const dbTitles = rippedSeries.map(s => s.show_title);
    const combined = [...allowedSeriesList];
    for (const t of dbTitles) {
      if (!combined.some(c => norm(c) === norm(t))) {
        combined.push(t);
      }
    }
    handleChange('allowed_rerip_series', combined);
  };

  const handleClearAllSeries = () => {
    handleChange('allowed_rerip_series', []);
  };

  const handleAddCustom = () => {
    const trimmed = customInput.trim();
    if (!trimmed) return;
    if (!isSeriesAllowed(trimmed)) {
      handleChange('allowed_rerip_series', [...allowedSeriesList, trimmed]);
    }
    setCustomInput('');
  };

  const removeCustomSeries = (title) => {
    const n = norm(title);
    const updated = allowedSeriesList.filter(a => norm(a) !== n);
    handleChange('allowed_rerip_series', updated);
  };

  const handleResetHistory = async (showTitle) => {
    if (!window.confirm(`Archive past history for "${showTitle}" in the database? Past discs will no longer be considered previously ripped.`)) {
      return;
    }
    setResettingSeries(showTitle);
    try {
      const res = await fetch('/api/series/reset-history', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ series: showTitle })
      });
      if (res.ok) {
        await fetchRippedSeries();
      }
    } catch (err) {
      console.error('Failed to reset series history:', err);
    } finally {
      setResettingSeries(null);
    }
  };

  function formatSeasonsText(seasons) {
    if (!Array.isArray(seasons) || seasons.length === 0) return null;
    if (seasons.length === 1) return `Season ${seasons[0]}`;
    const sorted = [...seasons].sort((a, b) => a - b);
    const min = sorted[0];
    const max = sorted[sorted.length - 1];
    const isSeq = sorted.length === (max - min + 1) && sorted.every((s, i) => s === min + i);
    if (isSeq) return `Seasons ${min}–${max}`;
    return `Seasons ${sorted.join(', ')}`;
  }

  const allDisplaySeries = (() => {
    const items = [];
    const seenNorms = new Set();

    for (const s of rippedSeries) {
      const n = norm(s.show_title);
      seenNorms.add(n);
      items.push({
        title: s.show_title,
        meta: {
          disc_count: s.disc_count,
          track_count: s.track_count,
          seasonsText: formatSeasonsText(s.seasons),
        },
        isCustom: false
      });
    }

    for (const allowed of allowedSeriesList) {
      const n = norm(allowed);
      if (n && !seenNorms.has(n)) {
        seenNorms.add(n);
        items.push({
          title: allowed,
          meta: null,
          isCustom: true
        });
      }
    }

    return items;
  })();

  const handleSubmit = (e) => {
    e.preventDefault();
    onSave(formData);
    onClose();
  };

  const getTabBadge = (tabId) => {
    if (tabId === 'transcode') {
      return (formData.quality_profile ?? 'auto') === 'auto' ? 'Auto' : 'Custom';
    }
    if (tabId === 'cluster') {
      const remotes = Array.isArray(formData.remote_transcode_nodes) ? formData.remote_transcode_nodes : [];
      const totalCount = 1 + remotes.length;
      const enabledCount = (formData.local_cpu_enabled !== false ? 1 : 0) + remotes.filter(n => n && n.enabled !== false).length;
      return `${enabledCount}/${totalCount}`;
    }
    if (tabId === 'drives') {
      const spd = formData.max_read_speed ?? 0;
      return spd === 0 ? 'Max' : `${spd}x`;
    }
    if (tabId === 'series') {
      const count = allowedSeriesList.length;
      return count > 0 ? `${count}` : null;
    }
    if (tabId === 'integrations') {
      const hasGemini = Boolean(formData.gemini_api_key);
      const hasMkv = Boolean(formData.makemkv_key);
      if (hasGemini && hasMkv) return 'Ready';
      if (hasGemini || hasMkv) return 'Configured';
      return null;
    }
    return null;
  };

  return (
    <div className="fixed inset-0 bg-black/75 backdrop-blur-sm z-50 flex items-center justify-center p-3 sm:p-5">
      <div className="bg-surface-900 border border-slate-800 rounded-2xl w-full max-w-5xl h-[92vh] max-h-[880px] flex flex-col shadow-2xl overflow-hidden animate-in fade-in zoom-in-95">
        {/* Modal Header */}
        <div className="flex items-center justify-between px-6 py-4 border-b border-slate-800 shrink-0 bg-surface-950/40">
          <div className="flex items-center space-x-3 text-white font-bold min-w-0">
            <div className="p-2.5 bg-brand-500/10 rounded-xl border border-brand-500/20 text-brand-400 shrink-0">
              <Settings className="w-5 h-5" />
            </div>
            <div className="min-w-0">
              <span className="text-base tracking-wide truncate">AGRM Configuration</span>
              <p className="text-[11px] text-slate-400 font-normal">Antigravity Ripping Machine System Settings</p>
            </div>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="p-2 text-slate-400 hover:text-white rounded-lg hover:bg-slate-800/80 transition"
          >
            <X className="w-5 h-5" />
          </button>
        </div>

        {/* Modal Body & Form */}
        <form onSubmit={handleSubmit} className="flex flex-col flex-1 min-h-0">
          {/* Main 2-Panel Area */}
          <div className="flex flex-col md:flex-row flex-1 min-h-0 overflow-hidden">
            {/* Desktop Left Sidebar */}
            <div className="hidden md:flex flex-col w-64 border-r border-slate-800/80 bg-surface-950/60 p-3 space-y-1 shrink-0 overflow-y-auto">
              <span className="text-[10px] font-semibold text-slate-400 uppercase tracking-wider px-3 py-1 mb-1">
                Configuration Categories
              </span>
              {SETTINGS_TABS.map(tab => {
                const Icon = tab.icon;
                const isSelected = activeTab === tab.id;
                const badge = getTabBadge(tab.id);
                return (
                  <button
                    key={tab.id}
                    type="button"
                    onClick={() => setActiveTab(tab.id)}
                    className={`w-full flex items-center justify-between px-3.5 py-2.5 rounded-xl text-xs font-medium transition select-none ${
                      isSelected
                        ? 'bg-brand-500/15 text-brand-300 font-semibold border border-brand-500/30 shadow-sm'
                        : 'text-slate-400 hover:text-slate-200 hover:bg-slate-800/50 border border-transparent'
                    }`}
                  >
                    <div className="flex items-center space-x-2.5 min-w-0">
                      <Icon className={`w-4 h-4 shrink-0 ${isSelected ? 'text-brand-400' : 'text-slate-500'}`} />
                      <span className="truncate">{tab.label}</span>
                    </div>
                    {badge && (
                      <span className={`text-[9px] font-mono font-bold px-1.5 py-0.5 rounded border shrink-0 ml-1.5 ${
                        isSelected
                          ? 'bg-brand-500/20 text-brand-300 border-brand-500/40'
                          : 'bg-slate-800/80 text-slate-400 border-slate-700/60'
                      }`}>
                        {badge}
                      </span>
                    )}
                  </button>
                );
              })}
            </div>

            {/* Mobile Horizontal Top Tabs */}
            <div className="flex md:hidden border-b border-slate-800/80 bg-surface-950/60 p-2 space-x-1 shrink-0 overflow-x-auto no-scrollbar">
              {SETTINGS_TABS.map(tab => {
                const Icon = tab.icon;
                const isSelected = activeTab === tab.id;
                return (
                  <button
                    key={tab.id}
                    type="button"
                    onClick={() => setActiveTab(tab.id)}
                    className={`flex items-center space-x-1.5 px-3 py-1.5 rounded-lg text-xs font-medium whitespace-nowrap transition select-none ${
                      isSelected
                        ? 'bg-brand-500/15 text-brand-300 font-semibold border border-brand-500/30'
                        : 'text-slate-400 hover:text-slate-200 bg-slate-900/60 border border-slate-800'
                    }`}
                  >
                    <Icon className="w-3.5 h-3.5" />
                    <span>{tab.label}</span>
                  </button>
                );
              })}
            </div>

            {/* Right Content Pane */}
            <div className="flex-1 p-5 sm:p-6 overflow-y-auto min-h-0 bg-surface-900/40">
              {activeTab === 'general' && (
                <GeneralTab formData={formData} onChange={handleChange} />
              )}
              {activeTab === 'transcode' && (
                <TranscodingTab
                  formData={formData}
                  onChange={handleChange}
                  showAdvanced={showAdvanced}
                  onToggleAdvanced={() => setShowAdvanced(prev => !prev)}
                />
              )}
              {activeTab === 'cluster' && (
                <ClusterTab
                  formData={formData}
                  onChange={handleChange}
                  clusterStatus={clusterStatus}
                  loadingCluster={loadingCluster}
                  onRefreshCluster={() => fetchClusterTelemetry(true)}
                />
              )}
              {activeTab === 'drives' && (
                <DrivesTab formData={formData} onChange={handleChange} />
              )}
              {activeTab === 'audio' && (
                <AudioTab formData={formData} onChange={handleChange} />
              )}
              {activeTab === 'series' && (
                <SeriesTab
                  allowedSeriesCount={allowedSeriesList.length}
                  loadingSeries={loadingSeries}
                  allDisplaySeries={allDisplaySeries}
                  isSeriesAllowed={isSeriesAllowed}
                  onToggleSeries={toggleSeries}
                  onSelectAll={handleSelectAllSeries}
                  onClearAll={handleClearAllSeries}
                  onRemoveCustom={removeCustomSeries}
                  onResetHistory={handleResetHistory}
                  resettingSeries={resettingSeries}
                  customInput={customInput}
                  onCustomInputChange={setCustomInput}
                  onAddCustom={handleAddCustom}
                />
              )}
              {activeTab === 'integrations' && (
                <IntegrationsTab
                  formData={formData}
                  onChange={handleChange}
                  geminiModels={geminiModels}
                  loadingModels={loadingModels}
                  onRefreshModels={() => fetchGeminiModels(true)}
                  copiedTvLink={copiedTvLink}
                  onCopiedTvLink={() => {
                    setCopiedTvLink(true);
                    setTimeout(() => setCopiedTvLink(false), 2000);
                  }}
                />
              )}
            </div>
          </div>

          {/* Docked Modal Footer */}
          <div className="flex items-center justify-between px-6 py-3.5 border-t border-slate-800 shrink-0 bg-surface-950/60">
            <div className="text-xs text-slate-400 hidden sm:flex items-center space-x-2">
              <span className="w-2 h-2 rounded-full bg-emerald-400"></span>
              <span>All changes saved to container config on submit</span>
            </div>
            <div className="flex items-center space-x-2.5 ml-auto">
              <button
                type="button"
                onClick={onClose}
                className="px-4 py-2 text-xs font-semibold text-slate-400 hover:text-white rounded-lg hover:bg-slate-800 transition"
              >
                Cancel
              </button>
              <button
                type="submit"
                className="flex items-center space-x-1.5 px-4 py-2 text-xs font-semibold rounded-lg bg-brand-600 hover:bg-brand-500 text-white transition shadow-lg shadow-brand-500/20"
              >
                <Save className="w-4 h-4" />
                <span>Save Changes</span>
              </button>
            </div>
          </div>
        </form>
      </div>
    </div>
  );
}
