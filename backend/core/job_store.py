import asyncio
from contextlib import asynccontextmanager
import json
import logging
import os
from datetime import datetime, timezone
import re
from pathlib import Path
from typing import Optional, Any
import aiosqlite

logger = logging.getLogger("agrm.job_store")

# Column whitelists for dynamic UPDATE statements. Column names are interpolated
# into SQL, so only known columns may ever reach the query string.
_JOB_COLUMNS = frozenset({
    "disc_label", "disc_type", "optical_device", "status", "progress",
    "eta_seconds", "started_at", "finished_at", "error_message", "is_cleared",
    "read_speed_mult", "read_speed_mb", "duration_seconds", "active_profile",
    "serial_number",
})
_TRACK_COLUMNS = frozenset({
    "job_id", "track_index", "duration_seconds", "raw_filename", "raw_path",
    "transcode_path", "export_path", "status", "canonical_show", "canonical_season",
    "canonical_episode", "canonical_title", "second_episode", "second_title",
    "media_type", "year", "confidence", "reasoning", "thumbnail_path", "is_salvaged",
    "salvage_issues_json", "frames_checked", "ai_matched", "ai_match_snapshot", "source_file", "created_at",
})


# Bump when adding a migration step in JobStore._migrate(); stored in PRAGMA user_version.
SCHEMA_VERSION = 9

# Columns added after the first release: (table, column, DDL type/default).
_LEGACY_COLUMNS = (
    ("jobs", "is_cleared", "INTEGER DEFAULT 0"),
    ("tracks", "second_episode", "INTEGER"),
    ("tracks", "second_title", "TEXT"),
    ("tracks", "media_type", "TEXT DEFAULT 'tv'"),
    ("tracks", "year", "INTEGER"),
    ("jobs", "read_speed_mult", "REAL"),
    ("jobs", "read_speed_mb", "REAL"),
    ("jobs", "duration_seconds", "REAL"),
    ("jobs", "active_profile", "TEXT"),
    ("drive_stats", "firmware_revision", "TEXT"),
    ("jobs", "serial_number", "TEXT"),
    ("tracks", "is_salvaged", "INTEGER DEFAULT 0"),
    ("tracks", "salvage_issues_json", "TEXT"),
    ("tracks", "frames_checked", "INTEGER DEFAULT 0"),
    ("tracks", "ai_matched", "INTEGER DEFAULT 0"),
    ("tracks", "ai_match_snapshot", "TEXT"),
    ("tracks", "source_file", "TEXT"),
)

# Every WHERE/JOIN in this module filters on one of these; without them each lookup scans the table.
_INDEXES = (
    "CREATE INDEX IF NOT EXISTS idx_tracks_job_id_index ON tracks(job_id, track_index)",
    "CREATE INDEX IF NOT EXISTS idx_tracks_status ON tracks(status)",
    "CREATE INDEX IF NOT EXISTS idx_jobs_status ON jobs(status)",
    "CREATE INDEX IF NOT EXISTS idx_jobs_disc_label ON jobs(disc_label)",
    "CREATE INDEX IF NOT EXISTS idx_jobs_optical_device ON jobs(optical_device)",
    "CREATE INDEX IF NOT EXISTS idx_jobs_serial_number ON jobs(serial_number)",
    "CREATE INDEX IF NOT EXISTS idx_drive_stats_dev ON drive_stats(device_path)",
    "CREATE INDEX IF NOT EXISTS idx_drive_stats_sn ON drive_stats(serial_number)",
)


def _validate_columns(kwargs: dict, allowed: frozenset, table: str) -> None:
    unknown = set(kwargs) - allowed
    if unknown:
        raise ValueError(f"Unknown {table} column(s): {', '.join(sorted(unknown))}")


class JobStore:
    def __init__(self, db_path: Path):
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._write_lock = asyncio.Lock()

    @asynccontextmanager
    async def get_connection(self):
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute("PRAGMA busy_timeout=30000;")
            await db.execute("PRAGMA synchronous=NORMAL;")
            await db.execute("PRAGMA foreign_keys = ON;")
            db.row_factory = aiosqlite.Row
            yield db

    async def _migrate(self, db) -> None:
        """Bring an existing database up to SCHEMA_VERSION. Idempotent; never swallows real errors."""
        async with db.execute("PRAGMA user_version") as cur:
            current = (await cur.fetchone())[0]

        for table, column, ddl in _LEGACY_COLUMNS:
            async with db.execute(f"PRAGMA table_info({table})") as cur:
                existing = {row[1] for row in await cur.fetchall()}
            if column not in existing:
                await db.execute(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}")
                logger.info("Migrated %s: added column %s", table, column)

        for stmt in _INDEXES:
            await db.execute(stmt)

        if current < SCHEMA_VERSION:
            await db.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
            logger.info("Database schema upgraded v%d -> v%d", current, SCHEMA_VERSION)

    async def init_db(self) -> None:
        async with self._write_lock:
            async with self.get_connection() as db:
                await db.execute("PRAGMA journal_mode=WAL;")
                await db.execute("""
                    CREATE TABLE IF NOT EXISTS jobs (
                        id TEXT PRIMARY KEY,
                        disc_label TEXT,
                        disc_type TEXT,
                        optical_device TEXT,
                        serial_number TEXT,
                        status TEXT,
                        progress REAL DEFAULT 0.0,
                        eta_seconds INTEGER DEFAULT 0,
                        started_at TEXT,
                        finished_at TEXT,
                        error_message TEXT,
                        is_cleared INTEGER DEFAULT 0
                    );
                """)


                await db.execute("""
                    CREATE TABLE IF NOT EXISTS tracks (
                        id TEXT PRIMARY KEY,
                        job_id TEXT,
                        track_index INTEGER,
                        duration_seconds INTEGER,
                        raw_filename TEXT,
                        raw_path TEXT,
                        transcode_path TEXT,
                        export_path TEXT,
                        status TEXT,
                        canonical_show TEXT,
                        canonical_season INTEGER,
                        canonical_episode INTEGER,
                        canonical_title TEXT,
                        second_episode INTEGER,
                        second_title TEXT,
                        media_type TEXT DEFAULT 'tv',
                        year INTEGER,
                        confidence REAL DEFAULT 0.0,
                        reasoning TEXT,
                        thumbnail_path TEXT,
                        is_salvaged INTEGER DEFAULT 0,
                        salvage_issues_json TEXT,
                        frames_checked INTEGER DEFAULT 0,
                        ai_matched INTEGER DEFAULT 0,
                        ai_match_snapshot TEXT,
                        source_file TEXT,
                        created_at TEXT,
                        FOREIGN KEY (job_id) REFERENCES jobs(id) ON DELETE CASCADE
                    );
                """)


                await db.execute("""
                    CREATE TABLE IF NOT EXISTS system_state (
                        key TEXT PRIMARY KEY,
                        value TEXT,
                        updated_at TEXT
                    );
                """)

                await db.execute("""
                    CREATE TABLE IF NOT EXISTS drive_stats (
                        drive_id TEXT PRIMARY KEY,
                        device_path TEXT,
                        model TEXT,
                        serial_number TEXT,
                        firmware_revision TEXT,
                        total_rips INTEGER DEFAULT 0,
                        successful_rips INTEGER DEFAULT 0,
                        failed_rips INTEGER DEFAULT 0,
                        cancelled_rips INTEGER DEFAULT 0,
                        total_tracks_ripped INTEGER DEFAULT 0,
                        total_rip_seconds REAL DEFAULT 0.0,
                        max_speed_mult REAL DEFAULT 0.0,
                        max_speed_mb REAL DEFAULT 0.0,
                        avg_speed_mult REAL DEFAULT 0.0,
                        avg_speed_mb REAL DEFAULT 0.0,
                        speed_samples_count INTEGER DEFAULT 0,
                        last_ripped_disc TEXT,
                        last_ripped_at TEXT,
                        last_error TEXT,
                        created_at TEXT,
                        updated_at TEXT
                    );
                """)
                await self._migrate(db)
                await db.commit()
            logger.info("Database initialized successfully at %s", self.db_path)

    async def cleanup_stale_jobs(self) -> int:
        """Heals stuck 'processing/ripping' jobs on daemon startup."""
        async with self._write_lock:
            async with self.get_connection() as db:
                cursor = await db.execute("""
                    UPDATE jobs 
                    SET status = 'interrupted', 
                        finished_at = ?, 
                        error_message = 'Daemon restarted while job was running'
                    WHERE status IN ('ripping', 'transcoding', 'identifying')
                """, (datetime.now(timezone.utc).isoformat(),))
                affected = cursor.rowcount
                # Clean up any tracks that were left in ripped/transcoding for non-active jobs
                await db.execute("""
                    UPDATE tracks 
                    SET status = 'interrupted' 
                    WHERE status IN ('ripped', 'transcoding') 
                      AND job_id IN (SELECT id FROM jobs WHERE status IN ('interrupted', 'cancelled', 'failed', 'completed'))
                """)
                await db.commit()
                if affected > 0:
                    logger.warning("Cleaned up %d stale interrupted jobs on startup.", affected)
                return affected

    async def create_job(
        self,
        job_id: str,
        disc_label: str,
        disc_type: str,
        device: str,
        active_profile: Optional[str] = None,
        serial_number: Optional[str] = None
    ) -> dict:
        now = datetime.now(timezone.utc).isoformat()
        async with self._write_lock:
            async with self.get_connection() as db:
                await db.execute("""
                    INSERT OR REPLACE INTO jobs (id, disc_label, disc_type, optical_device, serial_number, status, progress, started_at, finished_at, error_message, active_profile)
                    VALUES (?, ?, ?, ?, ?, 'ripping', 0.0, ?, NULL, NULL, ?)
                """, (job_id, disc_label, disc_type, device, serial_number, now, active_profile))
                await db.commit()
        return {
            "id": job_id,
            "disc_label": disc_label,
            "disc_type": disc_type,
            "optical_device": device,
            "serial_number": serial_number,
            "status": "ripping",
            "progress": 0.0,
            "started_at": now,
            "active_profile": active_profile,
        }

    async def update_job(self, job_id: str, **kwargs) -> None:
        if not kwargs:
            return
        _validate_columns(kwargs, _JOB_COLUMNS, "jobs")
        is_transient = set(kwargs.keys()) <= {"progress", "eta_seconds"} and kwargs.get("progress", 0) < 100.0
        if is_transient and self._write_lock.locked():
            return
        fields = ", ".join(f"{k} = ?" for k in kwargs.keys())
        values = list(kwargs.values()) + [job_id]
        async with self._write_lock:
            async with self.get_connection() as db:
                await db.execute(f"UPDATE jobs SET {fields} WHERE id = ?", values)
                await db.commit()

    async def add_track(self, track_id: str, job_id: str, track_index: int, duration_sec: int, raw_filename: str, raw_path: str, is_salvaged: bool = False, source_file: Optional[str] = None) -> None:
        now = datetime.now(timezone.utc).isoformat()
        salvaged_int = 1 if is_salvaged else 0
        async with self._write_lock:
            async with self.get_connection() as db:
                await db.execute("""
                    INSERT INTO tracks 
                    (id, job_id, track_index, duration_seconds, raw_filename, raw_path, status, is_salvaged, source_file, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, 'ripped', ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        raw_filename = excluded.raw_filename,
                        raw_path = excluded.raw_path,
                        duration_seconds = excluded.duration_seconds,
                        is_salvaged = excluded.is_salvaged,
                        source_file = COALESCE(excluded.source_file, tracks.source_file)
                    WHERE tracks.status NOT IN ('staged', 'exported', 'ignored');
                """, (track_id, job_id, track_index, duration_sec, raw_filename, raw_path, salvaged_int, source_file, now))
                await db.commit()

    async def update_track(self, track_id: str, **kwargs) -> None:
        if not kwargs:
            return
        _validate_columns(kwargs, _TRACK_COLUMNS, "tracks")
        fields = ", ".join(f"{k} = ?" for k in kwargs.keys())
        values = list(kwargs.values()) + [track_id]
        async with self._write_lock:
            async with self.get_connection() as db:
                await db.execute(f"UPDATE tracks SET {fields} WHERE id = ?", values)
                await db.commit()

    async def get_track(self, track_id: str) -> Optional[dict]:
        async with self.get_connection() as db:
            async with db.execute("SELECT * FROM tracks WHERE id = ?", (track_id,)) as cursor:
                row = await cursor.fetchone()
                return dict(row) if row else None

    async def split_track(self, original_track_id: str, new_tracks: list[dict]) -> None:
        """
        Atomically archives an original marathon track (marking status='split')
        and registers the newly split individual episode tracks into the database in 'staged' status.
        """
        now = datetime.now(timezone.utc).isoformat()
        async with self._write_lock:
            async with self.get_connection() as db:
                await db.execute("UPDATE tracks SET status = 'split' WHERE id = ?", (original_track_id,))
                for t in new_tracks:
                    await db.execute("""
                        INSERT OR REPLACE INTO tracks (
                            id, job_id, track_index, duration_seconds, raw_filename, raw_path,
                            transcode_path, status, canonical_show, canonical_season,
                            canonical_episode, canonical_title, second_episode, second_title,
                            media_type, year, confidence, reasoning, thumbnail_path, created_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, 'staged', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """, (
                        t["id"],
                        t["job_id"],
                        t["track_index"],
                        t["duration_seconds"],
                        t["raw_filename"],
                        t["raw_path"],
                        t["transcode_path"],
                        t.get("canonical_show"),
                        t.get("canonical_season"),
                        t.get("canonical_episode"),
                        t.get("canonical_title"),
                        t.get("second_episode"),
                        t.get("second_title"),
                        t.get("media_type", "tv"),
                        t.get("year"),
                        t.get("confidence", 1.0),
                        t.get("reasoning", "Split from marathon track by chapter markers"),
                        t.get("thumbnail_path"),
                        now
                    ))
                await db.commit()

    async def get_job(self, job_id: str) -> Optional[dict]:
        async with self.get_connection() as db:
            async with db.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)) as cursor:
                row = await cursor.fetchone()
                return dict(row) if row else None

    async def get_tracks_for_job(self, job_id: str) -> list[dict]:
        async with self.get_connection() as db:
            async with db.execute("SELECT * FROM tracks WHERE job_id = ? ORDER BY track_index ASC", (job_id,)) as cursor:
                rows = await cursor.fetchall()
                results = []
                for r in rows:
                    d = dict(r)
                    p = d.get('transcode_path') or d.get('raw_path')
                    size_bytes = None
                    if p and os.path.exists(p):
                        try:
                            size_bytes = os.path.getsize(p)
                        except Exception:
                            pass
                    d['file_size_bytes'] = size_bytes
                    results.append(d)
                return results

    async def get_staged_tracks(self) -> list[dict]:
        from backend.core.quality_profiles import PROFILES

        async with self.get_connection() as db:
            async with db.execute("""
                SELECT t.*, j.disc_label, j.disc_type, j.active_profile, j.status AS job_status
                FROM tracks t
                JOIN jobs j ON t.job_id = j.id
                WHERE t.status IN ('identified', 'staged')
                ORDER BY t.created_at DESC, t.track_index ASC
            """) as cursor:
                rows = await cursor.fetchall()
                results = []
                for r in rows:
                    d = dict(r)
                    p = d.get('transcode_path') or d.get('raw_path')
                    size_bytes = None
                    if p and os.path.exists(p):
                        try:
                            size_bytes = os.path.getsize(p)
                        except Exception:
                            pass
                    d['file_size_bytes'] = size_bytes
                    prof_id = d.get("active_profile")
                    prof = PROFILES.get(prof_id) if prof_id else None
                    d["profile_name"] = prof.name if prof else None
                    d["encoder_type"] = prof.encoder_type if prof else None
                    results.append(d)
                return results

    async def get_transcoding_tracks(self) -> list[dict]:
        async with self.get_connection() as db:
            async with db.execute("""
                SELECT t.*, j.disc_label, j.disc_type, j.optical_device, j.progress as job_progress, j.eta_seconds as job_eta
                FROM tracks t
                JOIN jobs j ON t.job_id = j.id
                WHERE t.status IN ('ripped', 'transcoding')
                  AND j.status NOT IN ('cancelled', 'failed', 'interrupted', 'completed', 'ignored', 'archived')
                ORDER BY t.created_at ASC, t.track_index ASC
            """) as cursor:
                rows = await cursor.fetchall()
                return [dict(r) for r in rows]

    async def get_recent_jobs(self, limit: int = 50) -> list[dict]:
        async with self.get_connection() as db:
            async with db.execute("""
                SELECT * FROM jobs 
                WHERE is_cleared = 0 OR is_cleared IS NULL 
                ORDER BY CASE WHEN status IN ('ripping', 'transcoding', 'identifying', 'processing') THEN 0 ELSE 1 END ASC,
                         started_at DESC
                LIMIT ?
            """, (limit,)) as cursor:
                rows = await cursor.fetchall()
                jobs = []
                for r in rows:
                    j = dict(r)
                    j["tracks"] = await self.get_tracks_for_job(j["id"])
                    jobs.append(j)
                return jobs

    get_jobs = get_recent_jobs

    async def clear_jobs(self) -> int:
        """Cleans up recent jobs display by deleting unneeded failed/cancelled jobs and archiving completed ones."""
        async with self._write_lock:
            async with self.get_connection() as db:
                # 1. Delete orphan tracks for failed/cancelled/interrupted jobs that have no staged or exported tracks
                await db.execute("""
                    DELETE FROM tracks 
                    WHERE job_id IN (
                        SELECT id FROM jobs 
                        WHERE status IN ('failed', 'cancelled', 'interrupted')
                        AND id NOT IN (SELECT DISTINCT job_id FROM tracks WHERE status IN ('staged', 'exported'))
                    );
                """)
                # 2. Delete failed, cancelled, or interrupted jobs that have no staged or exported tracks
                await db.execute("""
                    DELETE FROM jobs 
                    WHERE status IN ('failed', 'cancelled', 'interrupted')
                    AND id NOT IN (SELECT DISTINCT job_id FROM tracks WHERE status IN ('staged', 'exported'));
                """)
                # 3. Mark remaining finished jobs as cleared from recent view
                cursor = await db.execute("""
                    UPDATE jobs 
                    SET is_cleared = 1 
                    WHERE status NOT IN ('ripping', 'transcoding');
                """)
                await db.commit()
                return cursor.rowcount

    async def get_disc_history(self, disc_label: str, allowed_rerip_series: Optional[list[str]] = None) -> Optional[dict]:
        """
        Checks if a disc label has previously completed ripping or has staged/exported tracks.
        Returns summary dict with job_id, finished_at, track_count, canonical_show, episodes.
        If the disc belongs to an allowed re-rip series, returns None so it can be re-ripped without interruption.
        """
        if not disc_label:
            return None
        async with self.get_connection() as db:
            async with db.execute("""
                SELECT j.id as job_id, j.status as job_status, j.finished_at, j.started_at,
                       COUNT(t.id) as track_count,
                       GROUP_CONCAT(DISTINCT t.canonical_title) as episodes,
                       MAX(t.canonical_show) as canonical_show,
                       MAX(t.canonical_season) as canonical_season
                FROM jobs j
                LEFT JOIN tracks t ON j.id = t.job_id
                WHERE j.disc_label = ? 
                  AND j.status NOT IN ('archived', 'cleared')
                  AND (j.status = 'completed' OR t.status IN ('staged', 'exported'))
                GROUP BY j.id
                ORDER BY j.finished_at DESC, j.started_at DESC
                LIMIT 1
            """, (disc_label,)) as cursor:
                row = await cursor.fetchone()
                if not row or not row["job_id"]:
                    return None
                data = dict(row)

                # Check if this disc's show is marked for re-ripping
                if allowed_rerip_series and data.get("track_count", 0) > 0:
                    show = data.get("canonical_show") or ""
                    def norm(s: str) -> str:
                        return re.sub(r'[^a-z0-9]', '', s.lower()) if s else ""
                    norm_show = norm(show)
                    for allowed in allowed_rerip_series:
                        norm_allowed = norm(allowed)
                        if norm_allowed and (norm_allowed == norm_show or norm_allowed in norm_show or norm_show in norm_allowed):
                            return None

                return data

    async def get_ripped_series(self, allowed_rerip_series: Optional[list[str]] = None) -> list[dict]:
        """
        Returns a list of all distinct series that have been ripped or staged/exported,
        including disc count, track count, seasons list, and whether re-ripping is allowed.
        """
        allowed_list = allowed_rerip_series or []
        def norm(s: str) -> str:
            return re.sub(r'[^a-z0-9]', '', s.lower()) if s else ""
        norm_allowed = {norm(a) for a in allowed_list if a}

        async with self.get_connection() as db:
            async with db.execute("""
                SELECT 
                    t.canonical_show as show_title,
                    COUNT(DISTINCT j.disc_label) as disc_count,
                    COUNT(t.id) as track_count,
                    GROUP_CONCAT(DISTINCT t.canonical_season) as seasons,
                    MAX(j.finished_at) as last_ripped_at
                FROM jobs j
                JOIN tracks t ON j.id = t.job_id
                WHERE t.canonical_show IS NOT NULL AND t.canonical_show != ''
                GROUP BY t.canonical_show
                ORDER BY t.canonical_show ASC
            """) as cursor:
                rows = await cursor.fetchall()
                results = []
                for r in rows:
                    row_dict = dict(r)
                    seasons_str = row_dict.get("seasons") or ""
                    try:
                        season_list = sorted(list(set(int(s) for s in seasons_str.split(",") if s.isdigit())))
                    except Exception:
                        season_list = []
                    row_dict["seasons"] = season_list
                    show_name = row_dict["show_title"]
                    n_show = norm(show_name)
                    is_allowed = any(na == n_show or na in n_show or n_show in na for na in norm_allowed)
                    row_dict["allowed_rerip"] = is_allowed
                    results.append(row_dict)
                return results

    async def reset_series_history(self, show_name: str) -> int:
        """
        Marks past jobs and tracks for a series as cleared/archived so they no longer
        register in disc history checks.
        """
        async with self._write_lock:
            async with self.get_connection() as db:
                cursor = await db.execute("""
                    UPDATE jobs 
                    SET is_cleared = 1, status = 'archived'
                    WHERE id IN (
                        SELECT DISTINCT job_id FROM tracks 
                        WHERE LOWER(canonical_show) LIKE LOWER(?)
                    )
                """, (f"%{show_name}%",))

                await db.execute("""
                    UPDATE tracks
                    SET status = 'archived'
                    WHERE LOWER(canonical_show) LIKE LOWER(?) AND status IN ('exported', 'staged', 'ignored')
                """, (f"%{show_name}%",))
                await db.commit()
                return cursor.rowcount

    async def record_drive_rip_result(
        self,
        device_path: str,
        serial_number: Optional[str] = None,
        model: Optional[str] = None,
        firmware_revision: Optional[str] = None,
        success: bool = True,
        job_id: Optional[str] = None,
        disc_label: Optional[str] = None,
        disc_type: Optional[str] = None,
        duration_seconds: Optional[float] = None,
        max_speed_mult: Optional[float] = None,
        max_speed_mb: Optional[float] = None,
        avg_speed_mult: Optional[float] = None,
        avg_speed_mb: Optional[float] = None,
        track_count: int = 0,
        error_message: Optional[str] = None
    ) -> None:
        """
        Updates SQLite jobs table with speed/duration metadata and atomically
        increments lifetime per-drive telemetry statistics with zero disk/CPU impact on ripping.
        """
        now = datetime.now(timezone.utc).isoformat()
        clean_serial = serial_number.strip() if serial_number and serial_number.strip() else None
        drive_id = clean_serial or device_path

        async with self._write_lock:
            async with self.get_connection() as db:
                if job_id:
                    update_kwargs = {"finished_at": now}
                    if clean_serial:
                        update_kwargs["serial_number"] = clean_serial
                    if duration_seconds is not None and duration_seconds > 0:
                        update_kwargs["duration_seconds"] = round(duration_seconds, 1)
                    if max_speed_mult is not None and max_speed_mult > 0:
                        update_kwargs["read_speed_mult"] = round(max_speed_mult, 1)
                    if max_speed_mb is not None and max_speed_mb > 0:
                        update_kwargs["read_speed_mb"] = round(max_speed_mb, 1)
                    fields = ", ".join(f"{k} = ?" for k in update_kwargs.keys())
                    values = list(update_kwargs.values()) + [job_id]
                    await db.execute(f"UPDATE jobs SET {fields} WHERE id = ?", values)

                if clean_serial:
                    select_sql = "SELECT * FROM drive_stats WHERE drive_id = ? OR serial_number = ?"
                    select_params = (drive_id, clean_serial)
                else:
                    select_sql = "SELECT * FROM drive_stats WHERE drive_id = ? OR device_path = ?"
                    select_params = (drive_id, device_path)

                async with db.execute(select_sql, select_params) as cursor:
                    existing = await cursor.fetchone()

                if not existing:
                    speed_count = 1 if (avg_speed_mult and avg_speed_mult > 0) else 0
                    await db.execute("""
                        INSERT INTO drive_stats (
                            drive_id, device_path, model, serial_number, firmware_revision,
                            total_rips, successful_rips, failed_rips, cancelled_rips,
                            total_tracks_ripped, total_rip_seconds,
                            max_speed_mult, max_speed_mb,
                            avg_speed_mult, avg_speed_mb, speed_samples_count,
                            last_ripped_disc, last_ripped_at, last_error,
                            created_at, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """, (
                        drive_id,
                        device_path,
                        model or "Optical Drive",
                        clean_serial,
                        firmware_revision,
                        1,
                        1 if success else 0,
                        0 if success else 1,
                        track_count,
                        duration_seconds or 0.0,
                        max_speed_mult or 0.0,
                        max_speed_mb or 0.0,
                        avg_speed_mult or 0.0,
                        avg_speed_mb or 0.0,
                        speed_count,
                        disc_label,
                        now,
                        error_message if not success else None,
                        now,
                        now
                    ))
                else:
                    row = dict(existing)
                    old_tot = (row.get("total_rips") or 0) + 1
                    old_succ = (row.get("successful_rips") or 0) + (1 if success else 0)
                    old_fail = (row.get("failed_rips") or 0) + (0 if success else 1)
                    old_tracks = (row.get("total_tracks_ripped") or 0) + track_count
                    old_dur = (row.get("total_rip_seconds") or 0.0) + (duration_seconds or 0.0)
                    new_max_mult = max(row.get("max_speed_mult") or 0.0, max_speed_mult or 0.0)
                    new_max_mb = max(row.get("max_speed_mb") or 0.0, max_speed_mb or 0.0)

                    old_sample_count = row.get("speed_samples_count") or 0
                    old_avg_mult = row.get("avg_speed_mult") or 0.0
                    old_avg_mb = row.get("avg_speed_mb") or 0.0

                    if avg_speed_mult and avg_speed_mult > 0:
                        new_sample_count = old_sample_count + 1
                        new_avg_mult = (old_avg_mult * old_sample_count + avg_speed_mult) / new_sample_count
                        new_avg_mb = (old_avg_mb * old_sample_count + (avg_speed_mb or 0.0)) / new_sample_count
                    else:
                        new_sample_count = old_sample_count
                        new_avg_mult = old_avg_mult
                        new_avg_mb = old_avg_mb

                    last_err = error_message if not success else row.get("last_error")

                    await db.execute("""
                        UPDATE drive_stats SET
                            device_path = ?,
                            model = COALESCE(?, model),
                            serial_number = COALESCE(?, serial_number),
                            firmware_revision = COALESCE(?, firmware_revision),
                            total_rips = ?,
                            successful_rips = ?,
                            failed_rips = ?,
                            total_tracks_ripped = ?,
                            total_rip_seconds = ?,
                            max_speed_mult = ?,
                            max_speed_mb = ?,
                            avg_speed_mult = ?,
                            avg_speed_mb = ?,
                            speed_samples_count = ?,
                            last_ripped_disc = COALESCE(?, last_ripped_disc),
                            last_ripped_at = ?,
                            last_error = ?,
                            updated_at = ?
                        WHERE drive_id = ?
                    """, (
                        device_path,
                        model,
                        clean_serial,
                        firmware_revision,
                        old_tot,
                        old_succ,
                        old_fail,
                        old_tracks,
                        old_dur,
                        new_max_mult,
                        new_max_mb,
                        new_avg_mult,
                        new_avg_mb,
                        new_sample_count,
                        disc_label,
                        now,
                        last_err,
                        now,
                        row["drive_id"]
                    ))

                await db.commit()

    async def get_drive_stats(self, device_path: str, serial_number: Optional[str] = None) -> dict:
        """
        Retrieves telemetry and aggregate lifetime stats for a drive, merging persisted drive_stats
        with historical rows in jobs and tracks tables for seamless historical continuity.
        Partitioned strictly by physical serial number when available to prevent skew across bay swaps.
        """
        clean_serial = serial_number.strip() if serial_number and serial_number.strip() else None
        drive_id = clean_serial or device_path

        async with self.get_connection() as db:
            row_stats = None
            if clean_serial:
                stats_query = "SELECT * FROM drive_stats WHERE drive_id = ? OR serial_number = ?"
                stats_params = (drive_id, clean_serial)
            else:
                stats_query = "SELECT * FROM drive_stats WHERE drive_id = ? OR device_path = ?"
                stats_params = (drive_id, device_path)

            async with db.execute(stats_query, stats_params) as cur:
                r = await cur.fetchone()
                if r:
                    row_stats = dict(r)

            if clean_serial:
                job_where = "WHERE serial_number = ?"
                job_params = (clean_serial,)
            else:
                job_where = "WHERE optical_device = ? AND serial_number IS NULL"
                job_params = (device_path,)

            async with db.execute(f"""
                SELECT 
                    COUNT(*) as total_jobs,
                    SUM(CASE WHEN status = 'completed' THEN 1 ELSE 0 END) as completed_jobs,
                    SUM(CASE WHEN status = 'failed' THEN 1 ELSE 0 END) as failed_jobs,
                    SUM(CASE WHEN status = 'cancelled' THEN 1 ELSE 0 END) as cancelled_jobs,
                    MAX(started_at) as last_job_started_at
                FROM jobs
                {job_where}
            """, job_params) as cur:
                job_agg = dict(await cur.fetchone() or {})

            track_where = f"WHERE j.status = 'completed' AND {'j.serial_number = ?' if clean_serial else 'j.optical_device = ? AND j.serial_number IS NULL'}"
            async with db.execute(f"""
                SELECT
                    COUNT(t.id) as total_tracks,
                    COALESCE(SUM(t.duration_seconds), 0) as total_duration
                FROM tracks t
                JOIN jobs j ON t.job_id = j.id
                {track_where}
            """, job_params) as cur:
                track_agg = dict(await cur.fetchone() or {})

            async with db.execute(f"""
                SELECT id, disc_label, disc_type, status, started_at, finished_at, error_message,
                       read_speed_mult, read_speed_mb, duration_seconds
                FROM jobs
                {job_where}
                ORDER BY started_at DESC
                LIMIT 8
            """, job_params) as cur:
                recent_jobs = [dict(row) for row in await cur.fetchall()]

            last_disc = None
            last_at = None
            last_err = None
            if recent_jobs:
                for j in recent_jobs:
                    if j.get("status") == "completed" and not last_disc:
                        last_disc = j.get("disc_label")
                        last_at = j.get("finished_at") or j.get("started_at")
                    if j.get("status") == "failed" and not last_err:
                        last_err = j.get("error_message")

            tot_rips = max(row_stats.get("total_rips", 0) if row_stats else 0, job_agg.get("total_jobs", 0) or 0)
            succ_rips = max(row_stats.get("successful_rips", 0) if row_stats else 0, job_agg.get("completed_jobs", 0) or 0)
            fail_rips = max(row_stats.get("failed_rips", 0) if row_stats else 0, job_agg.get("failed_jobs", 0) or 0)
            canc_rips = max(row_stats.get("cancelled_rips", 0) if row_stats else 0, job_agg.get("cancelled_jobs", 0) or 0)
            tot_tracks = max(row_stats.get("total_tracks_ripped", 0) if row_stats else 0, track_agg.get("total_tracks", 0) or 0)
            tot_dur = max(row_stats.get("total_rip_seconds", 0.0) if row_stats else 0.0, float(track_agg.get("total_duration", 0) or 0.0))

            denom = succ_rips + fail_rips
            succ_pct = round((succ_rips / denom) * 100.0, 1) if denom > 0 else 0.0

            max_mult = row_stats.get("max_speed_mult") if row_stats else None
            max_mb = row_stats.get("max_speed_mb") if row_stats else None
            avg_mult = row_stats.get("avg_speed_mult") if row_stats else None
            avg_mb = row_stats.get("avg_speed_mb") if row_stats else None

            if not max_mult:
                recent_speeds = [j.get("read_speed_mult") for j in recent_jobs if j.get("read_speed_mult")]
                if recent_speeds:
                    max_mult = max(recent_speeds)
                    avg_mult = round(sum(recent_speeds) / len(recent_speeds), 1)

            return {
                "device_path": device_path,
                "serial_number": serial_number or (row_stats.get("serial_number") if row_stats else None),
                "firmware_revision": (row_stats.get("firmware_revision") if row_stats else None),
                "model": (row_stats.get("model") if row_stats else None),
                "total_rips": tot_rips,
                "successful_rips": succ_rips,
                "failed_rips": fail_rips,
                "cancelled_rips": canc_rips,
                "success_rate_pct": succ_pct,
                "total_tracks_ripped": tot_tracks,
                "total_rip_seconds": tot_dur,
                "max_speed_mult": round(max_mult, 1) if max_mult else None,
                "max_speed_mb": round(max_mb, 1) if max_mb else None,
                "avg_speed_mult": round(avg_mult, 1) if avg_mult else None,
                "avg_speed_mb": round(avg_mb, 1) if avg_mb else None,
                "last_ripped_disc": (row_stats.get("last_ripped_disc") if row_stats else None) or last_disc,
                "last_ripped_at": (row_stats.get("last_ripped_at") if row_stats else None) or last_at or job_agg.get("last_job_started_at"),
                "last_error": (row_stats.get("last_error") if row_stats else None) or last_err,
                "recent_jobs": recent_jobs
            }

    async def get_system_state(self, key: str) -> Optional[str]:
        """Reads a persisted string value from the system_state table."""
        async with self.get_connection() as db:
            async with db.execute("SELECT value FROM system_state WHERE key = ?", (key,)) as cursor:
                row = await cursor.fetchone()
                return row["value"] if row else None

    async def set_system_state(self, key: str, value: str) -> None:
        """Upserts a persisted string value into the system_state table."""
        now = datetime.now(timezone.utc).isoformat()
        async with self._write_lock:
            async with self.get_connection() as db:
                await db.execute(
                    """
                    INSERT INTO system_state (key, value, updated_at)
                    VALUES (?, ?, ?)
                    ON CONFLICT(key) DO UPDATE SET
                        value = excluded.value,
                        updated_at = excluded.updated_at
                    """,
                    (key, value, now),
                )
                await db.commit()
