# Antigravity Ripping Machine (AGRM)
### Intelligent Multi-Drive Optical Disc Ingestion with Gemini Multimodal AI

Antigravity Ripping Machine (AGRM) is a containerized optical disc ingestion, transcoding, and media-organization platform for DVD, Blu-ray, and 4K UHD discs. Built on Python `asyncio` and SQLite Write-Ahead Logging (`WAL`), it is engineered to eliminate database locks, stuck drive states, and sequential episode misnaming.

---

## Screenshots

### Multi-Drive Optical Ingestion & Hybrid Transcoding Queue
![AGRM Dashboard Overview](docs/screenshots/dashboard-overview.png)
*Real-time optical bay telemetry (4K UHD, Blu-ray, DVD, duplicate protection) paired with concurrent NVIDIA NVENC + CPU `x265` transcoding.*

### AI Review & Staging Queue
![AGRM AI Review & Staging Queue](docs/screenshots/staging-queue.png)
*Pre-transcode AI disc triage and Gemini multimodal episode verification with 1-click Plex export, movie/TV assignment, and chapter splitting.*

### Distributed Cluster & Thermal Telemetry
![AGRM Cluster Systems & Thermal Telemetry](docs/screenshots/cluster-telemetry.png)
*Live CPU, GPU/NVENC, memory, and thermal monitoring across the primary controller and remote SSH `x265` worker nodes.*

---

## Key Features

* **Optical Ingestion Drives & Resilient Ripping**: Auto-discovers `/dev/sr*` optical drives using **MakeMKV `v2.1.0`**, tracks tray status and spindle read speeds, supports custom drive labels, throttles read speed to reduce thermal droop/vibration, and auto-recovers stuck drive states on startup.
  * **`Select Titles` (Selective Ripping)**: Fast `lsdvd` IFO scanning lets you inspect and rip individual episodes or titles without re-ripping an entire disc.
  * **Mid-Rip Stall Preservation & Salvage**: If MakeMKV stalls mid-rip after completing tracks, `ffprobe` validates healthy `.mkv` files, removes truncated output, preserves completed tracks, and immediately falls back to HandBrake DVD salvage for only the missing/damaged title(s).
  * **CSS & Read-Error Hardening**: Timestamp-aware kernel error checks, targeted retry/backoff handling, and clean banner filtering keep drive error statuses accurate and actionable.
* **Pre-Transcode AI Disc Triage & Disc-Level Auto AI Matching**: Runs a fast Gemini metadata check after ripping and before transcoding to classify Movie vs. TV discs, protect feature films and alternate cuts from TV Play-All rules, and skip bonus featurettes before HandBrake runs.
  * **Optional Post-Transcode Auto AI Matching**: Automatically runs disc-level Gemini multimodal verification (subtitle dialogue + opening title-card frames) once all tracks on a disc finish transcoding, with cross-disc duplicate reconciliation, staged-episode deduplication, and 1-click **Revert AI** snapshots.
* **Complete Series Progress Tracker & Physical-Disc Availability**: Tracks per-show completion right inside the Staging Queue with clickable **`In Plex`**, **`Staged`**, **`Duplicate`**, and **`Missing`** pills, multi-color gradient season markers, and expandable episode drawers.
  * **Hybrid Disc-Release Lookup**: Automatically queries Wikipedia Home Media / Home Video sections via Gemini (cached for 30 days) to exclude seasons never released on physical disc from `Missing` totals, paired with per-season manual **`Not on Disc`** / **`Include in Tracker`** overrides.
* **Smart Quality Profiles, Surround Audio & 4K UHD Passthrough**:
  * **Auto Mode**: Routes animated DVDs to CPU `x265` (`bwdif` motion-adaptive deinterlacing + animation tune), live-action Blu-rays to `NVIDIA NVENC`, animated/CGI Blu-rays to **10-bit `NVIDIA NVENC`**, and 4K UHD discs to 1:1 lossless remux passthrough (preserving HDR10/Dolby Vision and lossless Atmos/DTS-HD MA).
  * **Primary Audio Ranking**: Probes audio streams via `ffprobe` so main English surround tracks outrank commentary/descriptive tracks while preserving proper 5.1 surround mixdown instead of downmixing to stereo.
  * **Remote SSH Workers & Thermal Auto-Guard**: Offload CPU `x265` encodes across additional Linux/Docker worker nodes over SSH with dynamic Docker CPU stepping, emergency pause/resume thermal hysteresis, automatic node cooldown, and local failover.
* **Staging Queue, Chapter Splitting & Plex Compliance**: Approve multiple discs concurrently with independent per-disc progress bars (while locking individual exporting tracks/discs against double-clicks), collapse/expand disc cards, split marathon/Play-All tracks by chapter markers, and scrub tracks in the preview modal. Exports follow strict Plex Movie/TV naming with **overwrite confirmation modals** when a destination file already exists and automatic Plex library section refresh.
* **Metadata Catalogs & Optional API Authentication**: Supports an optional `TMDB_API_KEY` as the primary TV/movie catalog with automatic TVMaze and Wikipedia fallbacks. Protect the dashboard and REST/WebSocket APIs with `AGRM_API_TOKEN` while optionally allowing trusted RFC1918 LAN access (`AGRM_ALLOW_LAN_BYPASS`).

---

## Directory Structure

```text
antigravity-ripping-machine/
├── backend/
│   ├── api/                   # FastAPI REST routers, WebSocket telemetry, & auth
│   ├── core/                  # Optical drives, MakeMKV, HandBrake, splitter, SQLite WAL
│   ├── data/boxsets/          # Canonical disc-to-episode box-set profiles
│   ├── intelligence/          # Gemini matcher, disc triage, disc-release lookup, subtitle/frame extractors
│   ├── services/              # End-to-end ingestion pipeline & re-identification
│   └── config.py              # Settings loader & environment configuration
├── frontend/                  # React 18, Vite, Tailwind CSS dashboard
├── docker/
│   ├── Dockerfile             # Multi-stage production container (with MakeMKV & HandBrake)
│   ├── docker-compose.yml     # Compose definition
│   └── entrypoint.sh          # Device permissions & server startup
├── docs/
│   └── screenshots/           # Dashboard screenshots for README documentation
├── scripts/                   # Utility scripts (telemetry monitor, boxset builders)
├── tests/                     # Pytest automated test suite
├── .env.example               # Example environment configuration
├── TRUENAS_SETUP.md           # TrueNAS SCALE deployment guide
└── README.md
```

---

## Quick Start (Docker Compose)

1. Copy `.env.example` to `.env` and fill in your `GEMINI_API_KEY` (and optional `TMDB_API_KEY`, `PLEX_URL`, `PLEX_TOKEN`, `MAKEMKV_KEY`, `AGRM_API_TOKEN`):
   ```bash
   cp .env.example .env
   ```
2. Update the volume paths in `docker/docker-compose.yml` to point to your config, staging, and media directories.
3. Build and start the container:
   ```bash
   docker compose -f docker/docker-compose.yml --env-file .env up -d --build
   ```
4. Open `http://localhost:8088` in your browser.

For TrueNAS SCALE deployment instructions, see [TRUENAS_SETUP.md](TRUENAS_SETUP.md).

---

## Local Development

### 1. Backend
```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r backend/requirements.txt -r backend/requirements-dev.txt
uvicorn backend.api.main:app --host 0.0.0.0 --port 8088 --reload
```

### 2. Frontend
```bash
cd frontend
npm install
npm run dev
```
Visit `http://localhost:5173` (or `http://localhost:8088` when serving a built `frontend/dist`) to interact with the dashboard.

---

## Running Automated Tests

```bash
source .venv/bin/activate
pytest -v tests
```

---

## License

Licensed under the [MIT License](LICENSE).
