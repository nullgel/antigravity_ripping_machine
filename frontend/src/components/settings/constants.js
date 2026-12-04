import { Sliders, Film, Server, Gauge, Volume2, Tv, Key } from 'lucide-react';

export const SPEED_TIERS = [4, 6, 8, 10, 12, 14, 16, 0];

export const DEFAULT_QUALITY_PROFILES = [
  {
    id: 'auto',
    name: 'Auto (Smart Detect)',
    description: 'Inspects media type (DVD vs. BD vs. 4K) & show title against animation catalogs. Picks CPU x265 for DVDs, GPU NVENC for Blu-rays, and 1:1 lossless passthrough for 4K UHD.',
    badge: 'Smart Auto',
    icon: 'sparkles',
    codec: 'Auto CPU/GPU/Remux',
    size: 'Auto-optimized',
  },
  {
    id: 'dvd_live_action',
    name: 'DVD: Live Action',
    description: 'Pristine 24p film IVTC detelecine, natural skin tones & grain preservation. Perfect for sitcoms, dramas, and movies.',
    badge: 'CPU • CRF 20',
    icon: 'film',
    codec: 'CPU x265',
    size: '~600 MB/hr',
  },
  {
    id: 'dvd_animation',
    name: 'DVD: Animation',
    description: 'BWDIF motion-adaptive deinterlacing with permissive comb detection & animation tune. Eliminates combing jaggies, flat-cel mosquito noise, and outline ringing.',
    badge: 'CPU • Tune Animation',
    icon: 'sparkles',
    codec: 'CPU x265',
    size: '~400 MB/hr',
  },
  {
    id: 'bluray_live_action',
    name: 'Blu-ray: Live Action',
    description: 'High-speed 1080p GPU transcode. Preserves full detail while keeping files manageable without overloading server CPUs.',
    badge: 'GPU NVENC • CQ 22',
    icon: 'zap',
    codec: 'NVIDIA NVENC',
    size: '~1.4 GB/hr',
  },
  {
    id: 'bluray_animation',
    name: 'Blu-ray: Animation & CGI',
    description: '10-bit 1080p GPU transcode for 2D animation, anime, and 3D CGI (Pixar/DreamWorks) without sky or gradient banding.',
    badge: 'GPU 10-bit • CQ 20',
    icon: 'sparkles',
    codec: '10-bit NVENC',
    size: '~1.1 GB/hr',
  },
  {
    id: 'bluray_archival',
    name: 'Blu-ray: Archival',
    description: 'Maximum compression efficiency for favorite movies and collector releases using CPU x265. Slower encode time.',
    badge: 'CPU x265 • CRF 21',
    icon: 'cpu',
    codec: 'CPU x265',
    size: '~1.2 GB/hr',
  },
  {
    id: 'uhd_4k',
    name: '4K UHD: Remux Passthrough',
    description: 'Direct 1:1 stream copy preserving native 4K 2160p, HDR10/Dolby Vision metadata, and lossless Atmos / DTS-HD MA audio without re-encoding.',
    badge: '1:1 Remux • Lossless',
    icon: 'zap',
    codec: 'Passthrough',
    size: '~25 GB/hr',
  },
  {
    id: 'uhd_4k_compressed',
    name: '4K UHD: Compressed',
    description: 'Hardware-accelerated 10-bit 2160p GPU encode preserving 4K resolution and HDR10 color spaces with reduced file sizes.',
    badge: 'NVENC 10-bit • CQ 24',
    icon: 'cpu',
    codec: 'NVENC 10-bit',
    size: '~5.0 GB/hr',
  },
];

export const SETTINGS_TABS = [
  { id: 'general', label: 'General & Workflow', icon: Sliders },
  { id: 'transcode', label: 'Transcoding & Quality', icon: Film },
  { id: 'cluster', label: 'Cluster & Workers', icon: Server },
  { id: 'drives', label: 'Drives & Spindle Speed', icon: Gauge },
  { id: 'audio', label: 'Audio & Commentary', icon: Volume2 },
  { id: 'series', label: 'Series & Box Sets', icon: Tv },
  { id: 'integrations', label: 'Integrations & Keys', icon: Key },
];
