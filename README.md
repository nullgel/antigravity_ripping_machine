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

* **Optical Ingestion Drives (Multi-Drive Support)**: Auto-discovers `/dev/sr*` optical drives, tracks tray status and spindle read speeds, supports custom drive labels, throttles read speed to reduce thermal droop/vibration, and auto-recovers stuck drive states on startup.
* **Pre-Transcode AI Disc Triage**: Runs a fast Gemini metadata check after ripping and before transcoding to classify Movie vs. TV discs, protect feature films and alternate cuts from TV Play-All rules, and skip bonus featurettes before HandBrake runs.
* **Gemini Multimodal Episode Verification**: Extracts subtitle dialogue and opening title-card video frames so Gemini can match the true canonical episode (`SxxExx - Title`) even on scrambled or out-of-order discs, backed by optional deterministic box-set profiles.
* **Smart Quality Profiles & 4K UHD Passthrough**:
  * **Auto Mode**: Routes DVDs to CPU `x265` (with IVTC detelecine and animation tuning), Blu-rays to hardware `NVIDIA NVENC` (or CPU archival), and 4K UHD discs to 1:1 lossless remux passthrough (preserving HDR10/Dolby Vision and lossless Atmos/DTS-HD MA).
  * **Optional Remote SSH Transcode Workers**: Offload CPU `x265` encodes across additional Linux/Docker worker nodes over SSH with automatic node cooldown and local failover.
* **Chapter Splitting & Track Management**: Detect and split marathon/Play-All DVD tracks by chapter markers, scrub preview thumbnails in the Staging Queue, or manually ignore unwanted tracks directly from the Transcoding Queue.
* **Plex Compliance & Webhooks**: Strict Plex-compliant Movie and TV naming conventions with automatic Plex library section refresh on export.
* **Optional API Authentication**: Protect the dashboard and REST/WebSocket APIs with `AGRM_API_TOKEN` while optionally allowing trusted RFC1918 LAN access (`AGRM_ALLOW_LAN_BYPASS`).

---

## Directory Structure

```text
antigravity-ripping-machine/
├── backend/
│   ├── api/                   # FastAPI REST routers, WebSocket telemetry, & auth
│   ├── core/                  # Optical drives, MakeMKV, HandBrake, splitter, SQLite WAL
│   ├── data/boxsets/          # Canonical disc-to-episode box-set profiles
│   ├── intelligence/          # Gemini matcher, disc triage, subtitle/frame extractors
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

1. Copy `.env.example` to `.env` and fill in your `GEMINI_API_KEY` (and optional `PLEX_URL`, `PLEX_TOKEN`, `MAKEMKV_KEY`, `AGRM_API_TOKEN`):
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
