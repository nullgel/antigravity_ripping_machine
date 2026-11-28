# Deploying Antigravity Ripping Machine (AGRM) to TrueNAS SCALE

This guide walks you through deploying **Antigravity Ripping Machine (AGRM)** on your TrueNAS SCALE server.

---

## Prerequisites

1. **Optical Drive**: An internal optical drive (SATA) or external USB drive plugged directly into the TrueNAS server chassis.
2. **TrueNAS SCALE**: 
   - TrueNAS SCALE 24.10+ (Electric Eel) natively supports Docker Compose.
   - Earlier versions of SCALE support standard "Custom App" (Docker) deployment.
3. **Google Gemini API Key**: Obtain a key from [Google AI Studio](https://aistudio.google.com/).

---

## Method A: TrueNAS SCALE 24.10+ (Docker Compose)

TrueNAS SCALE 24.10+ includes native Docker Compose support in the Apps tab:

1. In the TrueNAS web UI, navigate to **Apps** $\rightarrow$ **Launch Docker Image** (or **Custom Compose App**).
2. Set the Application Name: `antigravity-ripping-machine`.
3. In the Compose YAML field, paste the contents of `docker/docker-compose.yml`.
4. Adjust the volume host paths to match your TrueNAS ZFS pools:
   ```yaml
   volumes:
     - /mnt/tank/appdata/agrm/config:/config
     - /mnt/tank/staging/agrm:/staging
     - /mnt/tank/Media:/media
   ```
5. Set `GEMINI_API_KEY` to your Gemini API key.
6. Click **Save** and start the app.
7. Open your browser to `http://<your-truenas-ip>:8088`.

---

## Method B: TrueNAS SCALE Custom App (Web UI Form)

If deploying via the TrueNAS SCALE "Custom App" form:

### 1. Application Name & Image
* **Application Name**: `antigravity-ripping-machine`
* **Image Repository**: `antigravity/ripping-machine`
* **Image Tag**: `latest`

### 2. Container Environment Variables
Add the following environment variables:
| Name | Value | Description |
|---|---|---|
| `PUID` | `1000` | User ID of your media owner |
| `PGID` | `1000` | Group ID of your media owner |
| `TZ` | `America/New_York` | Your local timezone |
| `GEMINI_API_KEY` | `AIzaSy...` | Your Google Gemini API Key |
| `PLEX_URL` | `http://<your-plex-ip>:32400` | URL to your Plex Media Server |
| `REVIEW_MODE` | `true` | Hold tracks in staging for 1-click review |
| `TRANSCODE_ENABLED` | `false` | Set `true` if you want HandBrake re-encoding |

### 3. Port Configuration
* **Container Port**: `8088`
* **Node Port / Host Port**: `8088`

### 4. Storage & Host Path Volumes
Create the following Host Path mounts pointing to your ZFS datasets:
* **Host Path**: `/mnt/tank/appdata/agrm/config` $\rightarrow$ **Mount Path**: `/config`
* **Host Path**: `/mnt/tank/staging` $\rightarrow$ **Mount Path**: `/staging`
* **Host Path**: `/mnt/tank/Media` $\rightarrow$ **Mount Path**: `/media`

### 5. Security & Device Passthrough (Critical for Optical Drive)
* Check **Privileged Mode** (Required for raw SCSI `sg` optical drive commands).
* Under **Devices / Device Passthrough**:
  * Add `/dev/sr0` $\rightarrow$ `/dev/sr0`
  * Add `/dev/sg0` $\rightarrow$ `/dev/sg0`
* Under **GPU Resource Allocation**:
  * If your TrueNAS server has an NVIDIA GPU or Intel iGPU, allocate `1` GPU for hardware-accelerated transcoding.

---

## First Run & Verification

1. Once the container is running, navigate to `http://<truenas-ip>:8088`.
2. Insert a DVD or Blu-ray into your optical drive.
3. The dashboard will automatically detect the disc, display its volume label, lock the tray, and begin the MakeMKV ripping process.
4. When ripping completes:
   * MediaAnalyzer extracts subtitle dialogue and opening title-card frames.
   * Gemini matches the true canonical episode (e.g. `S04E08 - The Vat of Acid Episode`).
   * The track appears in the **Review & Staging Queue** with confidence score and thumbnail preview.
   * Click **"Approve for Plex"** to move the file to `/media/Television/` and trigger an automated Plex library refresh.

## Securing the API (recommended)

By default the dashboard/API has **no authentication** — anyone on your LAN who can reach port 8088
can control drives and storage. To require a token, add to the container environment:

```yaml
      - AGRM_API_TOKEN=choose-a-long-random-string
      # Optional: extra browser origins allowed to call the API cross-origin (comma separated).
      # The bundled dashboard is same-origin and needs none.
      # - AGRM_CORS_ORIGINS=http://localhost:5173
```

The dashboard asks for the token once (stored in the browser) and sends it with every request.
`/api/health` stays unauthenticated for health checks. API keys (Gemini, Plex, MakeMKV) are never
returned by `GET /api/settings`; they are shown masked.
