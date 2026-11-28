import React, { useState, useEffect } from 'react';
import {
  X, Folder, HardDrive, RefreshCw, Film, Image, Database,
  FileText, Search, Disc, Tv, Sparkles, FolderOpen, ArrowUpDown,
  Trash2, Lock, AlertTriangle, CheckCircle2
} from 'lucide-react';

export default function StorageBrowserModal({ isOpen, onClose }) {
  const [folders, setFolders] = useState([]);
  const [selectedFolderId, setSelectedFolderId] = useState('raw');
  const [isLoading, setIsLoading] = useState(false);
  const [searchQuery, setSearchQuery] = useState('');
  const [sortField, setSortField] = useState('modified_at'); // 'modified_at', 'size_bytes', 'name'
  const [sortAsc, setSortAsc] = useState(false);
  const [isPurging, setIsPurging] = useState(false);
  const [deletingFile, setDeletingFile] = useState(null);
  const [purgeConfirmOpen, setPurgeConfirmOpen] = useState(false);
  const [actionMessage, setActionMessage] = useState(null);

  const fetchStorageData = async () => {
    setIsLoading(true);
    try {
      const res = await fetch('/api/storage/directories');
      if (res.ok) {
        const data = await res.json();
        setFolders(data.folders || []);
        if (data.folders?.length > 0 && !selectedFolderId) {
          setSelectedFolderId(data.folders[0].id);
        }
      }
    } catch (e) {
      console.error('Failed to fetch storage directories:', e);
    } finally {
      setIsLoading(false);
    }
  };

  const handlePurgeFolder = async () => {
    if (!selectedFolder || !selectedFolder.purgeable) return;
    setIsPurging(true);
    setActionMessage(null);
    try {
      const res = await fetch('/api/storage/purge-folder', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ folder_id: selectedFolder.id })
      });
      const data = await res.json();
      if (res.ok) {
        setActionMessage({
          type: 'success',
          text: `Purged ${data.files_deleted} files (${data.size_formatted} freed) from ${selectedFolder.name}.`
        });
        setPurgeConfirmOpen(false);
        await fetchStorageData();
      } else {
        setActionMessage({
          type: 'error',
          text: data.detail || 'Failed to purge folder.'
        });
      }
    } catch (err) {
      setActionMessage({ type: 'error', text: `Purge error: ${err.message}` });
    } finally {
      setIsPurging(false);
    }
  };

  const handleDeleteFile = async (file) => {
    if (!selectedFolder || !selectedFolder.purgeable) return;
    if (!window.confirm(`Permanently delete "${file.name}"?`)) return;

    setDeletingFile(file.relative_path);
    setActionMessage(null);
    try {
      const res = await fetch('/api/storage/delete-file', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          folder_id: selectedFolder.id,
          relative_path: file.relative_path
        })
      });
      const data = await res.json();
      if (res.ok) {
        setActionMessage({
          type: 'success',
          text: `Deleted ${file.name} (${file.size_formatted}).`
        });
        await fetchStorageData();
      } else {
        setActionMessage({
          type: 'error',
          text: data.detail || 'Failed to delete file.'
        });
      }
    } catch (err) {
      setActionMessage({ type: 'error', text: `Delete error: ${err.message}` });
    } finally {
      setDeletingFile(null);
    }
  };

  useEffect(() => {
    if (isOpen) {
      fetchStorageData();
    }
  }, [isOpen]);

  if (!isOpen) return null;

  const getFolderIcon = (id) => {
    switch (id) {
      case 'raw':
        return <Disc className="w-4 h-4 text-amber-400" />;
      case 'transcoded':
        return <Film className="w-4 h-4 text-emerald-400" />;
      case 'thumbnails':
        return <Image className="w-4 h-4 text-sky-400" />;
      case 'frames':
        return <Sparkles className="w-4 h-4 text-brand-400" />;
      case 'library':
        return <Tv className="w-4 h-4 text-emerald-400" />;
      case 'config':
        return <Database className="w-4 h-4 text-slate-400" />;
      default:
        return <Folder className="w-4 h-4 text-slate-400" />;
    }
  };

  const getFileIcon = (filename) => {
    const ext = filename.split('.').pop()?.toLowerCase();
    if (['mkv', 'mp4', 'avi', 'mov'].includes(ext)) {
      return <Film className="w-4 h-4 text-amber-400/90" />;
    }
    if (['jpg', 'jpeg', 'png', 'webp'].includes(ext)) {
      return <Image className="w-4 h-4 text-sky-400/90" />;
    }
    if (['db', 'sqlite', 'sqlite3'].includes(ext)) {
      return <Database className="w-4 h-4 text-slate-400" />;
    }
    return <FileText className="w-4 h-4 text-slate-400" />;
  };

  const selectedFolder = folders.find(f => f.id === selectedFolderId) || folders[0];

  const filteredFiles = (selectedFolder?.files || [])
    .filter(file => {
      if (!searchQuery) return true;
      const q = searchQuery.toLowerCase();
      return file.name.toLowerCase().includes(q) || file.relative_path.toLowerCase().includes(q);
    })
    .sort((a, b) => {
      let valA = a[sortField];
      let valB = b[sortField];
      if (typeof valA === 'string') {
        return sortAsc ? valA.localeCompare(valB) : valB.localeCompare(valA);
      }
      return sortAsc ? valA - valB : valB - valA;
    });

  const toggleSort = (field) => {
    if (sortField === field) {
      setSortAsc(!sortAsc);
    } else {
      setSortField(field);
      setSortAsc(false);
    }
  };

  const grandTotalBytes = folders.reduce((acc, f) => acc + (f.total_size_bytes || 0), 0);
  const grandTotalFormatted = (() => {
    let size = grandTotalBytes;
    for (const unit of ['B', 'KB', 'MB', 'GB', 'TB']) {
      if (Math.abs(size) < 1024.0) {
        return `${size.toFixed(1)} ${unit}`;
      }
      size /= 1024.0;
    }
    return `${size.toFixed(1)} PB`;
  })();

  return (
    <div className="fixed inset-0 bg-black/75 backdrop-blur-sm z-50 flex items-center justify-center p-3 md:p-6 animate-in fade-in duration-150">
      <div className="bg-surface-900 border border-slate-800 rounded-2xl w-full max-w-5xl h-[88vh] max-h-[850px] flex flex-col shadow-2xl overflow-hidden">
        
        {/* Modal Top Header */}
        <div className="flex items-center justify-between px-6 py-4 border-b border-slate-800 bg-surface-950/60 flex-shrink-0">
          <div className="flex items-center space-x-3">
            <div className="p-2.5 bg-brand-500/10 rounded-xl border border-brand-500/20 text-brand-400 shrink-0">
              <FolderOpen className="w-5 h-5" />
            </div>
            <div>
              <div className="flex items-center space-x-2">
                <h3 className="text-base font-bold text-white tracking-wide">
                  Application Storage & Working Directories
                </h3>
                <span className="text-[11px] font-mono font-medium px-2 py-0.5 rounded-full bg-slate-800 text-slate-300 border border-slate-700">
                  {grandTotalFormatted} total
                </span>
              </div>
              <p className="text-xs text-slate-400 mt-0.5">
                Inspect raw rips, transcoded files, thumbnails, and Plex library exports on disk
              </p>
            </div>
          </div>

          <div className="flex items-center space-x-2">
            <button
              onClick={fetchStorageData}
              disabled={isLoading}
              className="flex items-center space-x-1.5 px-3 py-1.5 text-xs font-semibold rounded-lg bg-surface-800 hover:bg-slate-700 text-white border border-slate-700 transition disabled:opacity-50"
              title="Refresh directory file listing"
            >
              <RefreshCw className={`w-3.5 h-3.5 ${isLoading ? 'animate-spin text-brand-400' : ''}`} />
              <span>{isLoading ? 'Scanning...' : 'Refresh'}</span>
            </button>
            <button
              onClick={onClose}
              className="p-1.5 text-slate-400 hover:text-white rounded-lg hover:bg-slate-800 transition"
              title="Close window"
            >
              <X className="w-5 h-5" />
            </button>
          </div>
        </div>

        {/* Modal Body - 2 Columns */}
        <div className="flex-1 flex flex-col md:flex-row min-h-0 overflow-hidden">
          
          {/* Left Sidebar: Folder List */}
          <div className="w-full md:w-72 bg-surface-950/40 border-r border-slate-800 p-3 space-y-1.5 overflow-y-auto flex-shrink-0">
            <div className="text-[11px] font-mono uppercase text-slate-400 font-semibold px-2 py-1 tracking-wider">
              Directories ({folders.length})
            </div>
            {folders.map(folder => {
              const isSelected = folder.id === selectedFolder?.id;
              return (
                <button
                  key={folder.id}
                  onClick={() => {
                    setSelectedFolderId(folder.id);
                    setSearchQuery('');
                    setPurgeConfirmOpen(false);
                    setActionMessage(null);
                  }}
                  className={`w-full text-left p-2.5 rounded-xl transition flex items-start space-x-3 border ${
                    isSelected
                      ? 'bg-brand-500/10 border-brand-500/30 text-white shadow-sm'
                      : 'border-transparent text-slate-300 hover:bg-slate-800/60 hover:text-white'
                  }`}
                >
                  <div className="mt-0.5 flex-shrink-0">
                    {getFolderIcon(folder.id)}
                  </div>
                  <div className="flex-1 min-w-0">
                    <div className="flex items-center justify-between">
                      <span className="text-xs font-semibold truncate">
                        {folder.name}
                      </span>
                      {!folder.purgeable && (
                        <span className="text-[10px] text-slate-500 flex items-center gap-0.5" title="Protected directory">
                          <Lock className="w-2.5 h-2.5 text-slate-500" />
                        </span>
                      )}
                    </div>
                    <div className="flex items-center justify-between text-[11px] text-slate-400 font-mono mt-0.5">
                      <span>{folder.file_count} {folder.file_count === 1 ? 'file' : 'files'}</span>
                      <span className="font-semibold text-slate-300">{folder.total_size_formatted}</span>
                    </div>
                  </div>
                </button>
              );
            })}
          </div>

          {/* Right Main Panel: Selected Folder Content */}
          <div className="flex-1 flex flex-col min-w-0 bg-surface-900/60 overflow-hidden">
            {selectedFolder ? (
              <>
                {/* Folder Header Info */}
                <div className="p-4 border-b border-slate-800 bg-surface-900/40 flex-shrink-0 space-y-3">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div>
                      <div className="flex items-center space-x-2">
                        {getFolderIcon(selectedFolder.id)}
                        <h4 className="text-sm font-bold text-white tracking-wide">
                          {selectedFolder.name}
                        </h4>
                        <span className="text-xs font-mono font-medium px-2 py-0.5 rounded bg-slate-800 text-slate-300 border border-slate-700">
                          {selectedFolder.file_count} files • {selectedFolder.total_size_formatted}
                        </span>
                      </div>
                      <p className="text-xs text-slate-400 mt-1">
                        {selectedFolder.description}
                      </p>
                    </div>

                    <div className="flex items-center space-x-2">
                      <div className="flex items-center space-x-1.5 font-mono text-[11px] bg-slate-950 px-2.5 py-1 rounded-lg border border-slate-800 text-slate-300 select-all">
                        <HardDrive className="w-3.5 h-3.5 text-slate-400 flex-shrink-0" />
                        <span className="truncate max-w-xs">{selectedFolder.path}</span>
                      </div>

                      {selectedFolder.purgeable ? (
                        purgeConfirmOpen ? (
                          <div className="flex items-center space-x-1.5 bg-rose-950/80 border border-rose-500/50 px-2.5 py-1 rounded-lg text-xs animate-in fade-in">
                            <AlertTriangle className="w-3.5 h-3.5 text-rose-400 flex-shrink-0" />
                            <span className="text-rose-200 font-medium text-[11px]">Purge all files?</span>
                            <button
                              onClick={handlePurgeFolder}
                              disabled={isPurging}
                              className="px-2 py-0.5 text-[11px] font-bold rounded bg-rose-600 hover:bg-rose-500 text-white transition disabled:opacity-50"
                            >
                              {isPurging ? 'Purging...' : 'Yes, Purge'}
                            </button>
                            <button
                              onClick={() => setPurgeConfirmOpen(false)}
                              disabled={isPurging}
                              className="px-1.5 py-0.5 text-[11px] rounded bg-slate-800 hover:bg-slate-700 text-slate-300 transition"
                            >
                              Cancel
                            </button>
                          </div>
                        ) : (
                          <button
                            onClick={() => setPurgeConfirmOpen(true)}
                            disabled={selectedFolder.file_count === 0 || isPurging}
                            className="flex items-center space-x-1.5 px-2.5 py-1 text-xs font-semibold rounded-lg bg-rose-500/10 hover:bg-rose-500/20 text-rose-400 hover:text-rose-300 border border-rose-500/30 transition disabled:opacity-40 disabled:cursor-not-allowed"
                            title={`Purge all files in ${selectedFolder.name}`}
                          >
                            <Trash2 className="w-3.5 h-3.5" />
                            <span>Purge All Files</span>
                          </button>
                        )
                      ) : (
                        <div className="flex items-center space-x-1.5 px-2.5 py-1 rounded-lg bg-slate-950 border border-slate-800 text-slate-400 text-xs">
                          <Lock className="w-3 h-3 text-slate-500" />
                          <span className="text-[11px] font-medium text-slate-400">Protected</span>
                        </div>
                      )}
                    </div>
                  </div>

                  {actionMessage && (
                    <div className={`p-2 rounded-lg text-xs flex items-center justify-between gap-2 animate-in fade-in ${
                      actionMessage.type === 'success'
                        ? 'bg-emerald-950/60 border border-emerald-500/40 text-emerald-300'
                        : 'bg-rose-950/60 border border-rose-500/40 text-rose-300'
                    }`}>
                      <div className="flex items-center gap-1.5">
                        {actionMessage.type === 'success' ? (
                          <CheckCircle2 className="w-3.5 h-3.5 text-emerald-400 flex-shrink-0" />
                        ) : (
                          <AlertTriangle className="w-3.5 h-3.5 text-rose-400 flex-shrink-0" />
                        )}
                        <span>{actionMessage.text}</span>
                      </div>
                      <button onClick={() => setActionMessage(null)} className="text-slate-400 hover:text-white">
                        <X className="w-3 h-3" />
                      </button>
                    </div>
                  )}

                  {/* Search Bar */}
                  <div className="relative">
                    <Search className="w-4 h-4 text-slate-400 absolute left-3 top-1/2 -translate-y-1/2" />
                    <input
                      type="text"
                      value={searchQuery}
                      onChange={e => setSearchQuery(e.target.value)}
                      placeholder={`Search ${selectedFolder.name} files...`}
                      className="w-full bg-slate-950/80 border border-slate-800 rounded-lg pl-9 pr-3 py-1.5 text-xs text-white placeholder-slate-500 focus:outline-none focus:border-brand-500 transition font-mono"
                    />
                    {searchQuery && (
                      <button
                        onClick={() => setSearchQuery('')}
                        className="absolute right-2.5 top-1/2 -translate-y-1/2 text-slate-400 hover:text-white"
                      >
                        <X className="w-3.5 h-3.5" />
                      </button>
                    )}
                  </div>
                </div>

                {/* Files Table / List */}
                <div className="flex-1 overflow-y-auto">
                  {filteredFiles.length > 0 ? (
                    <table className="w-full text-left text-xs">
                      <thead className="sticky top-0 bg-surface-950/90 backdrop-blur-sm border-b border-slate-800 text-slate-400 font-mono text-[11px] uppercase">
                        <tr>
                          <th
                            className="py-2.5 px-4 font-semibold cursor-pointer hover:text-white select-none"
                            onClick={() => toggleSort('relative_path')}
                          >
                            <div className="flex items-center space-x-1">
                              <span>File / Path</span>
                              <ArrowUpDown className="w-3 h-3 text-slate-500" />
                            </div>
                          </th>
                          <th
                            className="py-2.5 px-4 font-semibold text-right cursor-pointer hover:text-white select-none w-28"
                            onClick={() => toggleSort('size_bytes')}
                          >
                            <div className="flex items-center justify-end space-x-1">
                              <span>Size</span>
                              <ArrowUpDown className="w-3 h-3 text-slate-500" />
                            </div>
                          </th>
                          <th
                            className="py-2.5 px-4 font-semibold text-right cursor-pointer hover:text-white select-none w-44"
                            onClick={() => toggleSort('modified_at')}
                          >
                            <div className="flex items-center justify-end space-x-1">
                              <span>Modified</span>
                              <ArrowUpDown className="w-3 h-3 text-slate-500" />
                            </div>
                          </th>
                          {selectedFolder.purgeable && (
                            <th className="py-2.5 px-4 font-semibold text-right select-none w-16">
                              Action
                            </th>
                          )}
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-slate-800/60 font-mono">
                        {filteredFiles.map((file, idx) => (
                          <tr
                            key={file.relative_path || idx}
                            className="hover:bg-slate-800/40 transition group"
                          >
                            <td className="py-2 px-4 flex items-center space-x-2.5 text-slate-200">
                              <span className="flex-shrink-0">
                                {getFileIcon(file.name)}
                              </span>
                              <span className="truncate group-hover:text-white" title={file.relative_path}>
                                {file.relative_path}
                              </span>
                            </td>
                            <td className="py-2 px-4 text-right text-slate-300 font-semibold whitespace-nowrap">
                              {file.size_formatted}
                            </td>
                            <td className="py-2 px-4 text-right text-slate-400 whitespace-nowrap text-[11px]">
                              {file.modified_at}
                            </td>
                            {selectedFolder.purgeable && (
                              <td className="py-2 px-4 text-right whitespace-nowrap">
                                <button
                                  onClick={() => handleDeleteFile(file)}
                                  disabled={deletingFile === file.relative_path || isPurging}
                                  className="p-1 rounded-md text-slate-500 hover:text-rose-400 hover:bg-rose-500/10 transition disabled:opacity-30"
                                  title={`Delete ${file.name}`}
                                >
                                  {deletingFile === file.relative_path ? (
                                    <RefreshCw className="w-3.5 h-3.5 animate-spin text-rose-400" />
                                  ) : (
                                    <Trash2 className="w-3.5 h-3.5" />
                                  )}
                                </button>
                              </td>
                            )}
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  ) : (
                    <div className="h-full flex flex-col items-center justify-center text-slate-500 space-y-2 p-8 text-center">
                      <Folder className="w-10 h-10 text-slate-600 stroke-[1.5]" />
                      <p className="text-sm font-medium text-slate-400">
                        {searchQuery ? `No files matching "${searchQuery}"` : 'Folder is currently empty'}
                      </p>
                      <p className="text-xs text-slate-500 max-w-sm">
                        {selectedFolder.description}
                      </p>
                    </div>
                  )}
                </div>
              </>
            ) : (
              <div className="h-full flex items-center justify-center text-slate-500 text-xs">
                Select a folder to view contents
              </div>
            )}
          </div>
        </div>

        {/* Modal Footer */}
        <div className="px-6 py-3 border-t border-slate-800 bg-surface-950/80 flex items-center justify-between text-xs text-slate-400 flex-shrink-0">
          <div className="flex items-center space-x-2">
            <span className="inline-block w-2 h-2 rounded-full bg-emerald-500"></span>
            <span>Files are stored on host dataset / appdata</span>
          </div>
          <button
            onClick={onClose}
            className="px-4 py-1.5 text-xs font-semibold rounded-lg bg-surface-800 hover:bg-slate-700 text-white border border-slate-700 transition"
          >
            Close
          </button>
        </div>

      </div>
    </div>
  );
}
