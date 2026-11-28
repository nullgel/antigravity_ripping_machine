#!/usr/bin/env bash
set -e

echo "=== Starting Antigravity Ripping Machine (AGRM) ==="

# Fix optical device permissions if devices passed through
for dev in /dev/sr* /dev/sg*; do
    if [ -e "$dev" ]; then
        chmod 666 "$dev" 2>/dev/null || true
    fi
done

# Ensure config directories exist
mkdir -p /config /staging/raw /staging/transcoded /staging/thumbnails /staging/frames /media

# Auto-update MakeMKV beta key if not provided
MAKEMKV_SETTINGS_DIR="/root/.MakeMKV"
mkdir -p "$MAKEMKV_SETTINGS_DIR"
if [ ! -f "$MAKEMKV_SETTINGS_DIR/settings.conf" ] && [ -n "$MAKEMKV_KEY" ]; then
    echo "app_Key = \"$MAKEMKV_KEY\"" > "$MAKEMKV_SETTINGS_DIR/settings.conf"
    echo "Configured MakeMKV key from environment variable."
fi

# Launch background hardware telemetry monitor
if [ -f "/app/scripts/system_monitor.py" ]; then
    python3 /app/scripts/system_monitor.py &
fi

# Launch AGRM FastAPI daemon
cd /app
exec uvicorn backend.api.main:app --host 0.0.0.0 --port 8088
