import React, { useState } from 'react';
import { Key, ShieldCheck, Sparkles, RotateCw, Server, Tv, Check, Copy, Clapperboard, AlertCircle } from 'lucide-react';
import Switch from './Switch';
import { getToken, copyTextToClipboard } from '../../authToken';

export default function IntegrationsTab({
  formData,
  onChange,
  geminiModels,
  loadingModels,
  onRefreshModels,
  copiedTvLink,
  onCopiedTvLink,
}) {
  const [tmdbTest, setTmdbTest] = useState({ loading: false, valid: null, message: '' });

  const handleTestTmdbKey = async () => {
    setTmdbTest({ loading: true, valid: null, message: '' });
    try {
      const res = await fetch('/api/tmdb/test', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ api_key: formData.tmdb_api_key || '' }),
      });
      const data = await res.json().catch(() => ({}));
      if (res.ok && typeof data.valid === 'boolean') {
        setTmdbTest({ loading: false, valid: data.valid, message: data.message || '' });
      } else {
        setTmdbTest({
          loading: false,
          valid: false,
          message: data.detail || `TMDB test failed (HTTP ${res.status}).`,
        });
      }
    } catch (err) {
      setTmdbTest({ loading: false, valid: false, message: `Request failed: ${err}` });
    }
  };

  return (
    <div className="space-y-4 animate-in fade-in duration-150">
      <div>
        <h3 className="text-sm font-bold text-white tracking-wide flex items-center space-x-2">
          <Key className="w-4 h-4 text-brand-400" />
          <span>Integrations & API Credentials</span>
        </h3>
        <p className="text-xs text-slate-400 mt-0.5">
          Connect external services, set MakeMKV licensing keys, configure Google Gemini multimodal OCR, and link your Plex server.
        </p>
      </div>

      {/* MakeMKV Key */}
      <div className="bg-slate-950/70 border border-slate-800/90 rounded-xl p-4 space-y-2">
        <label className="block text-xs font-semibold text-slate-300 uppercase tracking-wider flex items-center space-x-1.5">
          <ShieldCheck className="w-3.5 h-3.5 text-brand-500" />
          <span>MakeMKV Registration Key</span>
        </label>
        <input
          type="text"
          value={formData.makemkv_key || ''}
          onChange={e => onChange('makemkv_key', e.target.value)}
          placeholder="T-XXXXXXXXXXXX..."
          className="w-full bg-slate-950 border border-slate-700 rounded-lg px-3 py-2 text-sm text-white focus:outline-none focus:border-brand-500 font-mono"
        />
        <p className="text-[11px] text-slate-500">
          Permanent purchased key or current MakeMKV beta key. Saved to <code className="text-slate-300">~/.MakeMKV/settings.conf</code> and persists across container restarts.
        </p>
      </div>

      {/* Google Gemini API Key & Model */}
      <div className="bg-slate-950/70 border border-slate-800/90 rounded-xl p-4 space-y-3.5">
        <div>
          <label className="block text-xs font-semibold text-slate-300 uppercase tracking-wider mb-1 flex items-center space-x-1.5">
            <Key className="w-3.5 h-3.5 text-brand-500" />
            <span>Google Gemini API Key</span>
          </label>
          <input
            type="password"
            value={formData.gemini_api_key || ''}
            onChange={e => onChange('gemini_api_key', e.target.value)}
            placeholder="AIzaSy..."
            className="w-full bg-slate-950 border border-slate-700 rounded-lg px-3 py-2 text-sm text-white focus:outline-none focus:border-brand-500 font-mono"
          />
          <p className="text-[11px] text-slate-500 mt-1">
            Used for subtitle dialogue matching and visual title-card OCR. Get an API key from <a href="https://aistudio.google.com/app/apikey" target="_blank" rel="noreferrer" className="text-brand-400 hover:underline">Google AI Studio</a> (starts with <code className="text-slate-300">AIzaSy...</code>).
          </p>
        </div>

        <div>
          <div className="flex items-center justify-between mb-1">
            <label className="block text-xs font-semibold text-slate-300 uppercase tracking-wider flex items-center space-x-1.5">
              <Sparkles className="w-3.5 h-3.5 text-brand-500" />
              <span>Gemini Model</span>
            </label>
            <button
              type="button"
              onClick={onRefreshModels}
              disabled={loadingModels}
              className="text-[11px] text-slate-400 hover:text-brand-400 flex items-center space-x-1 transition disabled:opacity-50"
              title="Query Google AI Studio for all models accessible to your API key"
            >
              <RotateCw className={`w-3 h-3 ${loadingModels ? 'animate-spin text-brand-400' : ''}`} />
              <span>{loadingModels ? 'Fetching...' : 'Refresh Models'}</span>
            </button>
          </div>
          <select
            value={formData.gemini_model || 'gemini-3.6-flash'}
            onChange={e => onChange('gemini_model', e.target.value)}
            className="w-full bg-slate-950 border border-slate-700 rounded-lg px-3 py-2 text-sm text-white focus:outline-none focus:border-brand-500 font-mono"
          >
            {(() => {
              const list = [...geminiModels];
              const activeModel = formData.gemini_model;
              if (activeModel && !list.some(m => m.id === activeModel)) {
                list.unshift({
                  id: activeModel,
                  name: activeModel,
                  display_name: `${activeModel} (Active)`,
                  is_recommended: false
                });
              }
              if (list.length === 0) {
                return (
                  <option value={activeModel || 'gemini-3.6-flash'}>
                    {activeModel || 'gemini-3.6-flash'} (Loading models...)
                  </option>
                );
              }
              return list.map(m => (
                <option key={m.id} value={m.id}>
                  {m.is_recommended ? `⭐ ${m.display_name}` : m.display_name}
                </option>
              ));
            })()}
          </select>
          <p className="text-[11px] text-slate-500 mt-1">
            Dynamically retrieved from Google AI Studio. Flash models (e.g. 3.8-flash / 3.6-flash) are recommended for rapid subtitle matching and title card OCR.
          </p>
        </div>
      </div>

      {/* The Movie Database (TMDB) API Key */}
      <div className="bg-slate-950/70 border border-slate-800/90 rounded-xl p-4 space-y-2">
        <div className="flex items-center justify-between">
          <label className="block text-xs font-semibold text-slate-300 uppercase tracking-wider flex items-center space-x-1.5">
            <Clapperboard className="w-3.5 h-3.5 text-brand-500" />
            <span>The Movie Database (TMDB) API Key (Optional)</span>
          </label>
          {(formData.tmdb_api_key_set || Boolean(formData.tmdb_api_key)) && (
            <span className="inline-flex items-center space-x-1 px-2 py-0.5 text-[10px] font-mono font-semibold rounded-full bg-emerald-500/20 text-emerald-300 border border-emerald-500/40">
              <Check className="w-3 h-3" />
              <span>Active</span>
            </span>
          )}
        </div>
        <div className="flex items-center space-x-2">
          <input
            type="password"
            value={formData.tmdb_api_key || ''}
            onChange={e => {
              onChange('tmdb_api_key', e.target.value);
              if (tmdbTest.message || tmdbTest.valid !== null) {
                setTmdbTest({ loading: false, valid: null, message: '' });
              }
            }}
            placeholder="TMDB v3 API Key or v4 Read Access Token"
            className="flex-1 bg-slate-950 border border-slate-700 rounded-lg px-3 py-2 text-sm text-white focus:outline-none focus:border-brand-500 font-mono"
          />
          <button
            type="button"
            onClick={handleTestTmdbKey}
            disabled={tmdbTest.loading || (!formData.tmdb_api_key && !formData.tmdb_api_key_set)}
            className="px-3 py-2 bg-slate-800 hover:bg-slate-700 text-slate-200 text-xs font-semibold rounded-lg border border-slate-700 transition flex items-center space-x-1.5 shrink-0 disabled:opacity-40 disabled:cursor-not-allowed cursor-pointer"
            title="Test whether this TMDB API key or Read Access Token authenticates with TMDB"
          >
            <RotateCw className={`w-3.5 h-3.5 ${tmdbTest.loading ? 'animate-spin text-brand-400' : 'text-slate-400'}`} />
            <span>{tmdbTest.loading ? 'Testing...' : 'Test Key'}</span>
          </button>
        </div>
        {tmdbTest.message && (
          <div
            className={`flex items-center space-x-1.5 text-xs font-medium ${
              tmdbTest.valid ? 'text-emerald-400' : 'text-rose-400'
            }`}
          >
            {tmdbTest.valid ? (
              <Check className="w-3.5 h-3.5 shrink-0" />
            ) : (
              <AlertCircle className="w-3.5 h-3.5 shrink-0" />
            )}
            <span>{tmdbTest.message}</span>
          </div>
        )}
        <p className="text-[11px] text-slate-500">
          Matches Plex&apos;s TMDB episode ordering, provides full episode plot summaries, and verifies movie release years &amp; runtimes during disc triage. Leave blank to keep TVMaze + Wikipedia fallback. Create a free key at{' '}
          <a href="https://www.themoviedb.org/settings/api" target="_blank" rel="noreferrer" className="text-brand-400 hover:underline">
            themoviedb.org/settings/api
          </a>.
        </p>
      </div>

      {/* Plex Media Server URL & Token */}
      <div className="bg-slate-950/70 border border-slate-800/90 rounded-xl p-4 space-y-3">
        <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
          <div>
            <label className="block text-xs font-semibold text-slate-300 uppercase tracking-wider mb-1 flex items-center space-x-1.5">
              <Server className="w-3.5 h-3.5 text-brand-500" />
              <span>Plex Server URL</span>
            </label>
            <input
              type="text"
              value={formData.plex_url || ''}
              onChange={e => onChange('plex_url', e.target.value)}
              placeholder="http://localhost:32400"
              className="w-full bg-slate-950 border border-slate-700 rounded-lg px-3 py-2 text-sm text-white focus:outline-none focus:border-brand-500 font-mono"
            />
          </div>
          <div>
            <label className="block text-xs font-semibold text-slate-300 uppercase tracking-wider mb-1">
              Plex Token (Optional)
            </label>
            <input
              type="password"
              value={formData.plex_token || ''}
              onChange={e => onChange('plex_token', e.target.value)}
              placeholder="X-Plex-Token"
              className="w-full bg-slate-950 border border-slate-700 rounded-lg px-3 py-2 text-sm text-white focus:outline-none focus:border-brand-500 font-mono"
            />
          </div>
        </div>
        <p className="text-[11px] text-slate-500">
          Allows AGRM to trigger targeted Plex section library updates upon successful track export.
        </p>
      </div>

      {/* Network Security & TV Access */}
      <div className="bg-slate-950/70 border border-slate-800/90 rounded-xl p-4 space-y-4">
        <div className="flex items-center justify-between">
          <div className="space-y-0.5 pr-4">
            <label className="text-xs font-semibold text-slate-300 uppercase tracking-wider flex items-center space-x-1.5">
              <ShieldCheck className="w-3.5 h-3.5 text-brand-500" />
              <span>Allow Local Network (LAN) Access Without Token</span>
            </label>
            <p className="text-[11px] text-slate-400">
              Trust private home networks (192.168.x.x, 10.x.x.x, 172.16.x.x) so Google TVs, phones, and local PCs connect instantly without authentication.
            </p>
          </div>
          <Switch
            checked={formData.allow_lan_bypass ?? true}
            onChange={() => onChange('allow_lan_bypass', !(formData.allow_lan_bypass ?? true))}
          />
        </div>

        <div className="pt-3 border-t border-slate-800/60">
          <label className="block text-xs font-semibold text-slate-300 uppercase tracking-wider mb-1.5 flex items-center justify-between">
            <span className="flex items-center space-x-1.5">
              <Tv className="w-3.5 h-3.5 text-brand-500" />
              <span>TV Browser Access Link</span>
            </span>
            {copiedTvLink && (
              <span className="text-[10px] text-emerald-400 font-mono flex items-center space-x-1">
                <Check className="w-3 h-3" />
                <span>Copied to clipboard</span>
              </span>
            )}
          </label>
          <div className="flex items-center space-x-2">
            <input
              type="text"
              readOnly
              value={typeof window !== 'undefined' ? `${window.location.origin}${getToken() ? `/?token=${getToken()}` : ''}` : ''}
              onClick={(e) => e.target.select()}
              onFocus={(e) => e.target.select()}
              className="w-full bg-slate-950 border border-slate-700/80 rounded-lg px-3 py-1.5 text-xs text-slate-300 font-mono select-all focus:outline-none cursor-pointer hover:border-slate-600 transition"
              title="Click to select all"
            />
            <button
              type="button"
              onClick={async () => {
                if (typeof window !== 'undefined') {
                  const url = `${window.location.origin}${getToken() ? `/?token=${getToken()}` : ''}`;
                  const success = await copyTextToClipboard(url);
                  if (success) {
                    onCopiedTvLink();
                  }
                }
              }}
              className="px-3 py-1.5 bg-slate-800 hover:bg-slate-700 text-slate-200 text-xs font-medium rounded-lg border border-slate-700 transition flex items-center space-x-1 shrink-0 cursor-pointer"
              title="Copy authenticated link to send to your TV"
            >
              {copiedTvLink ? <Check className="w-3.5 h-3.5 text-emerald-400" /> : <Copy className="w-3.5 h-3.5 text-slate-400" />}
              <span>{copiedTvLink ? 'Copied' : 'Copy Link'}</span>
            </button>
          </div>
          <p className="text-[11px] text-slate-500 mt-1.5">
            Bookmark this link on your TV browser or paste it into your Google TV remote app. The token will be saved automatically on first visit.
          </p>
        </div>
      </div>
    </div>
  );
}
