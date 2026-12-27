import asyncio
from collections import deque
import glob
import json
import logging
import os
import re
import shlex
import shutil
import signal
import subprocess
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Callable, Optional, Any

from backend.core.quality_profiles import is_series_animated
from backend.core.salvage_ripper import HandBrakeSalvageRipper

logger = logging.getLogger("agrm.transcoder")


def detect_numa_nodes() -> list[dict]:
    """
    Detects physical NUMA nodes and their CPU thread allocations from /sys/devices/system/node.
    Returns list of dicts: [{'node_id': 0, 'cpulist': '0,2,4,6,...'}, ...]
    """
    nodes = []
    for node_dir in sorted(glob.glob("/sys/devices/system/node/node[0-9]*")):
        try:
            m = re.search(r"node(\d+)", os.path.basename(node_dir))
            if not m:
                continue
            node_id = int(m.group(1))
            cpulist_path = os.path.join(node_dir, "cpulist")
            if os.path.exists(cpulist_path):
                with open(cpulist_path, "r") as f:
                    cpulist = f.read().strip()
                if cpulist:
                    nodes.append({
                        "node_id": node_id,
                        "cpulist": cpulist,
                    })
        except Exception:
            pass
    return nodes


async def _stream_lines(stream):
    """
    Yields lines from an async byte stream delimited by either \r or \n.
    HandBrakeCLI outputs real-time progress updates using \r without \n.
    Supports both real streams and mock readline() in unit tests.
    """
    buf = bytearray()
    while True:
        try:
            chunk = await stream.read(512)
        except Exception:
            chunk = None
        if not chunk or not isinstance(chunk, (bytes, bytearray)):
            if hasattr(stream, "readline"):
                line = await stream.readline()
                if not line or not isinstance(line, (bytes, bytearray, str)):
                    break
                if isinstance(line, (bytes, bytearray)):
                    line = line.decode("utf-8", errors="ignore")
                for part in line.replace("\r", "\n").split("\n"):
                    part = part.strip()
                    if part:
                        yield part
                continue
            break
        buf.extend(chunk)
        while True:
            idx_cr = buf.find(b"\r")
            idx_lf = buf.find(b"\n")
            if idx_cr == -1 and idx_lf == -1:
                break
            if idx_cr != -1 and (idx_lf == -1 or idx_cr < idx_lf):
                line = buf[:idx_cr]
                buf = buf[idx_cr + 1:]
            else:
                line = buf[:idx_lf]
                buf = buf[idx_lf + 1:]
            decoded = line.decode("utf-8", errors="ignore").strip()
            if decoded:
                yield decoded


class HandBrakeTranscoder:
    def __init__(
        self,
        handbrake_bin: str = "HandBrakeCLI",
        encoder_type: str = "nvenc",
        max_concurrent_transcodes: int = 3,
        quality: int = 20,
        audio_passthrough: bool = True,
        max_cpu_transcodes: Optional[int] = None,
        max_gpu_transcodes: Optional[int] = None,
        remote_nodes: Optional[list[dict]] = None,
        ssh_key_path: str = "/config/ssh/id_ed25519",
        remote_failure_cooldown_sec: float = 120.0,
        local_cpu_enabled: bool = True,
        local_cpu_threads: int = 0,
        local_cpu_encopts: str = "",
        local_cpu_nice: int = 0,
        thermal_guard_enabled: bool = False,
        thermal_pause_c: int = 85,
        thermal_resume_c: int = 75,
    ):
        self.handbrake_bin = handbrake_bin
        self.encoder_type = encoder_type.lower()
        self.quality = quality
        self.max_concurrent_transcodes = max_concurrent_transcodes
        self.max_cpu_transcodes = max_cpu_transcodes if max_cpu_transcodes is not None else max_concurrent_transcodes
        self.max_gpu_transcodes = max_gpu_transcodes if max_gpu_transcodes is not None else max_concurrent_transcodes
        self.local_cpu_enabled = bool(local_cpu_enabled)
        self.local_cpu_threads = max(0, int(local_cpu_threads or 0))
        self.local_cpu_encopts = (local_cpu_encopts or "").strip()
        self.local_cpu_nice = max(0, min(19, int(local_cpu_nice or 0)))
        self.thermal_guard_enabled = bool(thermal_guard_enabled)
        self.thermal_pause_c = max(60, min(98, int(thermal_pause_c or 85)))
        self.thermal_resume_c = max(50, min(self.thermal_pause_c - 2, int(thermal_resume_c or 75)))
        self.audio_passthrough = audio_passthrough
        self._active_processes: dict[str, asyncio.subprocess.Process] = {}
        self._active_local_cpu_procs: dict[str, asyncio.subprocess.Process] = {}
        self._active_node_jobs: dict[str, int] = {}
        self._cancelled_keys: set[str] = set()
        self.remote_failure_cooldown_sec = max(0.0, float(remote_failure_cooldown_sec))
        self._remote_node_cooldown_until: dict[str, float] = {}
        self._thermal_paused_nodes: set[str] = set()
        self._thermal_cpu_caps: dict[str, float] = {}
        self._thermal_node_cores: dict[str, int] = {}
        self._pending_thermal_cpu_updates: dict[str, Optional[float]] = {}
        self._pending_thermal_cpu_prev: dict[str, Optional[float]] = {}
        self._applied_remote_cpu_limits: dict[tuple[str, str], Optional[float]] = {}
        self._remote_docker_locks: dict[str, asyncio.Lock] = {}
        self._cpu_slot_released: asyncio.Event = asyncio.Event()

        self.remote_nodes = list(remote_nodes or [])
        self.ssh_key_path = ssh_key_path
        self.ssh_known_hosts_path = (
            str(Path(ssh_key_path).parent / "known_hosts") if ssh_key_path else "/config/ssh/known_hosts"
        )
        self._remote_slot_templates: list[dict] = self._build_remote_slot_templates(self.remote_nodes)

        # NUMA topology detection & CPU socket pinning
        self._numa_nodes = detect_numa_nodes()
        self._has_numa = len(self._numa_nodes) >= 2 and shutil.which("taskset") is not None
        if self._has_numa:
            logger.info(
                "NUMA hardware detected (%d sockets): %s. Enabling per-socket CPU affinity & memory pool isolation.",
                len(self._numa_nodes),
                ", ".join(f"Socket {n['node_id']} (CPUs {n['cpulist']})" for n in self._numa_nodes)
            )
        else:
            logger.info("NUMA topology: single node or taskset not available; NUMA pinning disabled.")

        if self._remote_slot_templates:
            logger.info(
                "Registered %d remote CPU transcode slot(s): %s",
                len(self._remote_slot_templates),
                ", ".join(t["name"] for t in self._remote_slot_templates),
            )

        self._cpu_slots: list[dict] = []
        self._cpu_slot_queue: asyncio.Queue = asyncio.Queue()
        self._priority_cpu_waiters: deque[tuple[asyncio.Future, Optional[set[str]]]] = deque()
        self._normal_cpu_waiters: deque[tuple[asyncio.Future, Optional[set[str]]]] = deque()
        self._slot_generation: int = 0
        self._slot_gen_by_obj: dict[int, int] = {}
        self._in_flight_cpu_slots: dict[int, dict] = {}
        self._queued_current_slot_ids: set[int] = set()
        self._init_cpu_slots(self.max_cpu_transcodes)
        self._local_salvage_queue: asyncio.Queue = asyncio.Queue()
        self._init_local_salvage_slots()

        self._cpu_semaphore = asyncio.Semaphore(self.max_cpu_transcodes)
        self._gpu_semaphore = asyncio.Semaphore(self.max_gpu_transcodes)
        self._semaphore = self._gpu_semaphore
        self.salvage_ripper = HandBrakeSalvageRipper(self)

    @staticmethod
    def _slot_identity(slot: dict) -> tuple:
        if slot.get("remote"):
            return ("remote", slot.get("host"), slot.get("host_slot_idx", 0))
        return ("local", slot.get("slot_id"))

    def _create_slot(self, slot_id: int) -> dict:
        num_local = (len(self._numa_nodes) if self._has_numa else 1) if self.local_cpu_enabled else 0
        if self._remote_slot_templates and slot_id >= num_local:
            remote_idx = slot_id - num_local
            if not self.local_cpu_enabled:
                tmpl = self._remote_slot_templates[remote_idx % len(self._remote_slot_templates)]
                return {
                    "slot_id": slot_id,
                    "node_id": None,
                    "cpulist": None,
                    "pool_spec": None,
                    **tmpl,
                }
            if remote_idx < len(self._remote_slot_templates):
                tmpl = self._remote_slot_templates[remote_idx]
                return {
                    "slot_id": slot_id,
                    "node_id": None,
                    "cpulist": None,
                    "pool_spec": None,
                    **tmpl,
                }

        num_nodes = len(self._numa_nodes) if self._has_numa else 0
        if self._has_numa and num_nodes > 0:
            node = self._numa_nodes[slot_id % num_nodes]
            # e.g. for 2 nodes: node 0 is "+,-", node 1 is "-,+"
            pool_spec = ",".join("+" if n["node_id"] == node["node_id"] else "-" for n in self._numa_nodes)
            return {
                "slot_id": slot_id,
                "node_id": node["node_id"],
                "cpulist": node["cpulist"],
                "pool_spec": pool_spec,
                "remote": False,
            }
        return {
            "slot_id": slot_id,
            "node_id": None,
            "cpulist": None,
            "pool_spec": None,
            "remote": False,
        }

    def _effective_cpu_slot_budget(self, limit: int) -> int:
        if not self.local_cpu_enabled and self._remote_slot_templates:
            return max(1, min(limit, len(self._remote_slot_templates)))
        return max(1, limit)

    def _init_cpu_slots(self, limit: int) -> None:
        self._slot_generation += 1
        effective_limit = self._effective_cpu_slot_budget(limit)
        self._cpu_slots = [self._create_slot(i) for i in range(effective_limit)]
        for slot in self._cpu_slots:
            self._slot_gen_by_obj[id(slot)] = self._slot_generation

        while not self._cpu_slot_queue.empty():
            try:
                drained = self._cpu_slot_queue.get_nowait()
                if id(drained) not in self._in_flight_cpu_slots:
                    self._slot_gen_by_obj.pop(id(drained), None)
            except asyncio.QueueEmpty:
                break
        self._queued_current_slot_ids.clear()

        in_flight_count = len(self._in_flight_cpu_slots)
        busy_slot_identities = {self._slot_identity(s) for s in self._in_flight_cpu_slots.values()}
        available_budget = max(0, effective_limit - in_flight_count)

        ordered_candidates = [
            s for s in self._cpu_slots if self._slot_identity(s) not in busy_slot_identities
        ] + [
            s for s in self._cpu_slots if self._slot_identity(s) in busy_slot_identities
        ]
        for slot in ordered_candidates:
            if len(self._queued_current_slot_ids) >= available_budget:
                break
            sid = slot["slot_id"]
            if sid not in self._queued_current_slot_ids:
                self._queued_current_slot_ids.add(sid)
                self._cpu_slot_queue.put_nowait(slot)

        self._dispatch_cpu_waiters()

    @staticmethod
    def _normalize_cpu_limit(val: Any) -> Optional[float]:
        if val is None or val == "":
            return None
        try:
            num = round(float(val), 2)
            return num if num > 0 else None
        except (TypeError, ValueError):
            return None

    @staticmethod
    def _normalize_x265_threads(val: Any) -> Optional[int]:
        if val is None or val == "":
            return None
        try:
            num = int(val)
            return num if num > 0 else None
        except (TypeError, ValueError):
            return None

    @staticmethod
    def _normalize_nice_level(val: Any) -> int:
        if val is None or val == "":
            return 0
        try:
            return max(0, min(19, int(val)))
        except (TypeError, ValueError):
            return 0

    @classmethod
    def _build_remote_slot_templates(cls, remote_nodes: list[dict]) -> list[dict]:
        """Builds normalized slot template dicts from enabled remote node configs."""
        templates: list[dict] = []
        for node in remote_nodes:
            if not isinstance(node, dict) or not node.get("enabled", True):
                continue
            slot_count = max(1, int(node.get("slots", 1) or 1))
            cpu_limit = cls._normalize_cpu_limit(node.get("cpu_limit"))
            x265_threads = cls._normalize_x265_threads(node.get("x265_threads"))
            nice_level = cls._normalize_nice_level(node.get("nice_level"))
            for slot_idx in range(slot_count):
                templates.append({
                    "remote": True,
                    "host": node["host"],
                    "host_slot_idx": slot_idx,
                    "user": node.get("user") or os.getenv("AGRM_REMOTE_USER", "root"),
                    "name": node.get("name") or node["host"],
                    "work_dir": node.get("work_dir") or "/tmp/agrm-worker",
                    "container": node.get("container", "agrm-handbrake-worker"),
                    "encopts": node.get("encopts"),
                    "cpu_limit": cpu_limit,
                    "x265_threads": x265_threads,
                    "nice_level": nice_level,
                })
        return templates

    def set_local_cpu_performance(
        self,
        threads: Optional[int] = None,
        encopts: Optional[str] = None,
        nice_level: Optional[int] = None,
    ) -> None:
        """Updates local controller CPU x265 threads, encopts, and process nice priority."""
        if threads is not None:
            self.local_cpu_threads = max(0, int(threads or 0))
        if encopts is not None:
            self.local_cpu_encopts = (encopts or "").strip()
        if nice_level is not None:
            self.local_cpu_nice = max(0, min(19, int(nice_level or 0)))

    def set_thermal_guard(
        self,
        enabled: bool,
        pause_c: Optional[int] = None,
        resume_c: Optional[int] = None,
    ) -> None:
        """Configures cluster thermal hysteresis thresholds and clears pauses if disabled."""
        self.thermal_guard_enabled = bool(enabled)
        if pause_c is not None:
            self.thermal_pause_c = max(60, min(98, int(pause_c)))
        target_resume = self.thermal_resume_c if resume_c is None else int(resume_c)
        self.thermal_resume_c = max(50, min(self.thermal_pause_c - 2, target_resume))
        if not self.thermal_guard_enabled and self._thermal_paused_nodes:
            self._thermal_paused_nodes.clear()
            self._dispatch_cpu_waiters()
            self._cpu_slot_released.set()

    def get_thermal_paused_nodes(self) -> set[str]:
        """Returns the set of node IDs currently paused due to thermal hysteresis."""
        return set(self._thermal_paused_nodes)

    def get_thermal_cpu_caps(self) -> dict[str, float]:
        """Returns active dynamic Docker CPU limits keyed by remote host."""
        return dict(self._thermal_cpu_caps)

    def clear_thermal_cpu_cap(self, host: str) -> None:
        """Clears any active dynamic thermal CPU cap and pending update for a host."""
        clean_host = (host or "").strip()
        if clean_host:
            self._thermal_cpu_caps.pop(clean_host, None)
            self._pending_thermal_cpu_updates.pop(clean_host, None)
            self._pending_thermal_cpu_prev.pop(clean_host, None)

    def _get_remote_docker_lock(self, host: str) -> asyncio.Lock:
        """Returns the per-host asyncio.Lock serializing remote Docker SSH control commands."""
        clean_host = (host or "").strip()
        lock = self._remote_docker_locks.get(clean_host)
        if lock is None:
            lock = asyncio.Lock()
            self._remote_docker_locks[clean_host] = lock
        return lock

    def _queue_thermal_cpu_update(
        self,
        host: str,
        next_cap: Optional[float],
        docker_limit: Optional[float],
    ) -> None:
        """Updates tracked thermal CPU cap while preserving rollback state until Docker confirms."""
        if host not in self._pending_thermal_cpu_prev:
            self._pending_thermal_cpu_prev[host] = self._thermal_cpu_caps.get(host)
        if next_cap is None:
            self._thermal_cpu_caps.pop(host, None)
        else:
            self._thermal_cpu_caps[host] = next_cap
        self._pending_thermal_cpu_updates[host] = docker_limit

    def _baseline_remote_cpu_cap(
        self,
        host: str,
        cores: Optional[int] = None,
    ) -> tuple[float, Optional[float]]:
        """Returns (effective_max_cpus, configured_static_limit) for a remote worker host."""
        node = self._find_remote_node(host)
        configured_limit = self._normalize_cpu_limit(node.get("cpu_limit")) if node else None
        cached_cores = self._thermal_node_cores.get(host)
        eff_cores = cores if (isinstance(cores, int) and cores > 0) else cached_cores
        if configured_limit is not None:
            max_cpus = min(configured_limit, float(eff_cores)) if eff_cores else configured_limit
            return max(1.0, float(max_cpus)), configured_limit
        return max(1.0, float(eff_cores or 8)), None

    @staticmethod
    def _thermal_step_sizes(baseline_cap: float) -> tuple[float, float]:
        """Computes (step_down, step_up) increments in half-CPU units for dynamic thermal scaling."""
        step_down = 1.0 if baseline_cap <= 8.0 else max(1.0, round((baseline_cap / 8.0) * 2.0) / 2.0)
        step_up = max(0.5, round((step_down / 2.0) * 2.0) / 2.0)
        return step_down, step_up

    def update_node_temperatures(
        self,
        temps_by_node: dict[str, Optional[int]],
        cores_by_node: Optional[dict[str, Optional[int]]] = None,
        active_encodes_by_node: Optional[dict[str, int]] = None,
    ) -> tuple[list[str], list[str]]:
        """Updates dynamic Docker CPU stepping & emergency thermal pause state from latest telemetry."""
        if cores_by_node:
            for nk, cr in cores_by_node.items():
                if nk and isinstance(cr, int) and cr > 0:
                    self._thermal_node_cores[nk] = cr

        if not self.thermal_guard_enabled:
            for host in list(self._thermal_cpu_caps.keys()):
                _, configured_limit = self._baseline_remote_cpu_cap(host)
                self._queue_thermal_cpu_update(host, None, configured_limit)
            if self._thermal_paused_nodes:
                cleared = sorted(self._thermal_paused_nodes)
                self._thermal_paused_nodes.clear()
                self._dispatch_cpu_waiters()
                self._cpu_slot_released.set()
                return [], cleared
            return [], []

        emergency_c = min(98, self.thermal_pause_c + 5)
        newly_paused: list[str] = []
        newly_resumed: list[str] = []

        for node_key, temp in temps_by_node.items():
            if not node_key or temp is None:
                continue

            if node_key == "controller":
                if temp >= self.thermal_pause_c:
                    if node_key not in self._thermal_paused_nodes:
                        self._thermal_paused_nodes.add(node_key)
                        newly_paused.append(node_key)
                elif temp <= self.thermal_resume_c:
                    if node_key in self._thermal_paused_nodes:
                        self._thermal_paused_nodes.discard(node_key)
                        newly_resumed.append(node_key)
                continue

            baseline_cap, configured_limit = self._baseline_remote_cpu_cap(
                node_key,
                cores_by_node.get(node_key) if cores_by_node else None,
            )
            step_down, step_up = self._thermal_step_sizes(baseline_cap)
            cur_cap = self._thermal_cpu_caps.get(node_key, baseline_cap)

            if temp >= emergency_c:
                if cur_cap > 1.0:
                    next_cap = max(1.0, round((cur_cap - step_down) * 2.0) / 2.0)
                    self._queue_thermal_cpu_update(node_key, next_cap, next_cap)
                if node_key not in self._thermal_paused_nodes:
                    self._thermal_paused_nodes.add(node_key)
                    newly_paused.append(node_key)
            elif temp >= self.thermal_pause_c:
                if node_key in self._thermal_paused_nodes:
                    continue
                if cur_cap <= 1.0:
                    self._thermal_paused_nodes.add(node_key)
                    newly_paused.append(node_key)
                else:
                    next_cap = max(1.0, round((cur_cap - step_down) * 2.0) / 2.0)
                    self._queue_thermal_cpu_update(node_key, next_cap, next_cap)
            elif temp <= self.thermal_resume_c:
                if node_key in self._thermal_paused_nodes:
                    self._thermal_paused_nodes.discard(node_key)
                    newly_resumed.append(node_key)
                elif node_key in self._thermal_cpu_caps:
                    is_idle = (
                        active_encodes_by_node is not None
                        and int(active_encodes_by_node.get(node_key) or 0) == 0
                    )
                    if is_idle:
                        self._queue_thermal_cpu_update(node_key, None, configured_limit)
                    else:
                        next_cap = round((cur_cap + step_up) * 2.0) / 2.0
                        if next_cap >= baseline_cap:
                            self._queue_thermal_cpu_update(node_key, None, configured_limit)
                        else:
                            self._queue_thermal_cpu_update(node_key, next_cap, next_cap)

        if newly_resumed:
            self._dispatch_cpu_waiters()
            self._cpu_slot_released.set()
        return newly_paused, newly_resumed

    def set_local_cpu_enabled(self, enabled: bool) -> None:
        """Enables or pauses local controller CPU slots and refreshes the CPU slot pool."""
        next_val = bool(enabled)
        if next_val == self.local_cpu_enabled:
            return
        self.local_cpu_enabled = next_val
        logger.info("Controller local CPU transcoding %s", "enabled" if next_val else "disabled")
        self._init_cpu_slots(self.max_cpu_transcodes)

    def set_remote_nodes(self, remote_nodes: Optional[list[dict]]) -> None:
        """Dynamically updates remote CPU transcode nodes and refreshes the CPU slot pool."""
        new_nodes = list(remote_nodes or [])
        new_templates = self._build_remote_slot_templates(new_nodes)
        if new_templates == self._remote_slot_templates:
            self.remote_nodes = new_nodes
            return
        self.remote_nodes = new_nodes
        self._remote_slot_templates = new_templates
        self._init_cpu_slots(self.max_cpu_transcodes)
        if self._remote_slot_templates:
            logger.info(
                "Updated remote CPU transcode slot(s) (%d): %s",
                len(self._remote_slot_templates),
                ", ".join(t["name"] for t in self._remote_slot_templates),
            )
        else:
            logger.info("Cleared remote CPU transcode slots.")

    @staticmethod
    def _adjust_semaphore(sem: asyncio.Semaphore, old_limit: int, new_limit: int) -> None:
        diff = new_limit - old_limit
        if diff > 0:
            for _ in range(diff):
                sem.release()
        elif diff < 0:
            for _ in range(abs(diff)):
                if sem._value > 0:
                    sem._value -= 1
                else:
                    try:
                        loop = asyncio.get_running_loop()
                        loop.create_task(sem.acquire())
                    except RuntimeError:
                        pass

    def set_cpu_concurrency(self, new_limit: int) -> None:
        """Dynamically adjusts the CPU x265 concurrency limit and NUMA slot pool."""
        if new_limit < 1:
            new_limit = 1
        old_limit = self.max_cpu_transcodes
        if new_limit == old_limit:
            return
        self.max_cpu_transcodes = new_limit
        logger.info("Updating CPU transcode concurrency limit from %d to %d", old_limit, new_limit)
        self._adjust_semaphore(self._cpu_semaphore, old_limit, new_limit)
        self._init_cpu_slots(new_limit)

    def set_gpu_concurrency(self, new_limit: int) -> None:
        """Dynamically adjusts the GPU NVENC concurrency limit."""
        if new_limit < 1:
            new_limit = 1
        old_limit = self.max_gpu_transcodes
        if new_limit == old_limit:
            return
        self.max_gpu_transcodes = new_limit
        logger.info("Updating GPU transcode concurrency limit from %d to %d", old_limit, new_limit)
        self._adjust_semaphore(self._gpu_semaphore, old_limit, new_limit)

    def set_concurrency(self, new_limit: int) -> None:
        """Dynamically adjusts the concurrency limit of both transcoder semaphores."""
        if new_limit < 1:
            new_limit = 1
        self.max_concurrent_transcodes = new_limit
        self.set_cpu_concurrency(new_limit)
        self.set_gpu_concurrency(new_limit)

    def _get_semaphore_for_job(self, profile: Optional[Any] = None, preset: str = "") -> tuple[asyncio.Semaphore, str]:
        """Returns the appropriate semaphore (CPU vs GPU) based on the job's effective encoder."""
        if profile is not None and hasattr(profile, "encoder_type"):
            enc = (profile.encoder_type or "").lower()
        else:
            enc = getattr(self, "encoder_type", "nvenc").lower()
            if enc != "cpu" and ("NVENC" not in preset.upper() and "QSV" not in preset.upper()):
                pass
        if enc == "cpu":
            return self._cpu_semaphore, "CPU"
        return self._gpu_semaphore, "GPU"

    def get_active_node_jobs(self) -> dict[str, int]:
        """Returns active HandBrake encode counts keyed by `'controller'` or remote host IP."""
        return dict(self._active_node_jobs)

    @asynccontextmanager
    async def _track_node_job(self, node_key: str):
        self._active_node_jobs[node_key] = self._active_node_jobs.get(node_key, 0) + 1
        try:
            yield
        finally:
            remaining = self._active_node_jobs.get(node_key, 1) - 1
            if remaining > 0:
                self._active_node_jobs[node_key] = remaining
            else:
                self._active_node_jobs.pop(node_key, None)

    def _mark_remote_host_failed(self, host: Optional[str]) -> None:
        if not host or self.remote_failure_cooldown_sec <= 0:
            return
        self._remote_node_cooldown_until[host] = time.monotonic() + self.remote_failure_cooldown_sec
        logger.warning(
            "Remote worker %s put on %.0fs cooldown after failure; routing queued tracks elsewhere.",
            host, self.remote_failure_cooldown_sec,
        )

    def _clear_remote_host_cooldown(self, host: Optional[str]) -> None:
        if host:
            self._remote_node_cooldown_until.pop(host, None)

    def _is_remote_host_in_cooldown(self, host: str) -> bool:
        until = self._remote_node_cooldown_until.get(host)
        if until is None:
            return False
        if time.monotonic() >= until:
            self._remote_node_cooldown_until.pop(host, None)
            return False
        return True

    def _is_slot_blocked(self, slot: dict, exclude_hosts: Optional[set[str]] = None) -> bool:
        if not slot.get("remote"):
            return "controller" in self._thermal_paused_nodes
        host = slot.get("host", "")
        if exclude_hosts and host in exclude_hosts:
            return True
        if host in self._thermal_paused_nodes:
            return True
        return self._is_remote_host_in_cooldown(host)

    def _mark_slot_acquired(self, slot: dict) -> None:
        if self._slot_gen_by_obj.get(id(slot)) == self._slot_generation:
            self._queued_current_slot_ids.discard(slot.get("slot_id"))
        self._in_flight_cpu_slots[id(slot)] = slot

    def _enqueue_replacement_slot_if_needed(self) -> None:
        slot_budget = (
            min(self.max_cpu_transcodes, len(self._cpu_slots))
            if self._cpu_slots
            else self.max_cpu_transcodes
        )
        while len(self._in_flight_cpu_slots) + self._cpu_slot_queue.qsize() < slot_budget:
            current_in_flight_identities = {
                self._slot_identity(s)
                for obj_id, s in self._in_flight_cpu_slots.items()
                if self._slot_gen_by_obj.get(obj_id) == self._slot_generation
            }
            all_in_flight_identities = {self._slot_identity(s) for s in self._in_flight_cpu_slots.values()}
            eligible = [
                s for s in self._cpu_slots
                if s.get("slot_id") not in self._queued_current_slot_ids
                and self._slot_identity(s) not in current_in_flight_identities
            ]
            if not eligible:
                break
            preferred = [s for s in eligible if self._slot_identity(s) not in all_in_flight_identities]
            next_slot = preferred[0] if preferred else eligible[0]
            self._queued_current_slot_ids.add(next_slot["slot_id"])
            self._cpu_slot_queue.put_nowait(next_slot)
        self._dispatch_cpu_waiters()

    def _dispatch_cpu_waiters(self) -> None:
        """Hands queued CPU slots directly to waiting futures, prioritizing failover retries."""
        for waiter_deque in (self._priority_cpu_waiters, self._normal_cpu_waiters):
            if not waiter_deque:
                continue
            remaining: deque[tuple[asyncio.Future, Optional[set[str]]]] = deque()
            while waiter_deque:
                fut, exclude_hosts = waiter_deque.popleft()
                if fut.done():
                    continue
                if self._cpu_slot_queue.empty():
                    remaining.append((fut, exclude_hosts))
                    continue
                slot = self._try_pop_healthy_cpu_slot(exclude_hosts=exclude_hosts)
                if slot is not None:
                    fut.set_result(slot)
                else:
                    remaining.append((fut, exclude_hosts))
            waiter_deque.extend(remaining)

    def _try_pop_healthy_cpu_slot(self, exclude_hosts: Optional[set[str]] = None) -> Optional[dict]:
        """Attempts to pop an immediately available non-cooled-down CPU slot without blocking."""
        deferred: list[dict] = []
        chosen: Optional[dict] = None
        while not self._cpu_slot_queue.empty():
            cand = self._cpu_slot_queue.get_nowait()
            if not self._is_slot_blocked(cand, exclude_hosts):
                chosen = cand
                break
            deferred.append(cand)
        for d in deferred:
            self._cpu_slot_queue.put_nowait(d)
        if chosen is not None:
            self._mark_slot_acquired(chosen)
        return chosen

    async def _acquire_cpu_slot(
        self,
        exclude_hosts: Optional[set[str]] = None,
        priority: bool = False,
    ) -> dict:
        """Acquires a local NUMA or healthy remote CPU slot, skipping cooled-down workers."""
        waiter_deque = self._priority_cpu_waiters if priority else self._normal_cpu_waiters
        while True:
            if not priority and self._priority_cpu_waiters:
                self._dispatch_cpu_waiters()
            slot = self._try_pop_healthy_cpu_slot(exclude_hosts=exclude_hosts)
            if slot is not None:
                return slot

            fut: asyncio.Future = asyncio.get_running_loop().create_future()
            entry = (fut, exclude_hosts)
            waiter_deque.append(entry)

            now = time.monotonic()
            active_cooldowns = [
                max(0.05, until - now)
                for host, until in self._remote_node_cooldown_until.items()
                if not (exclude_hosts and host in exclude_hosts)
            ]
            try:
                if active_cooldowns or self._thermal_paused_nodes:
                    wait_timeout = min(1.0, min(active_cooldowns)) if active_cooldowns else 2.0
                    return await asyncio.wait_for(
                        asyncio.shield(fut),
                        timeout=wait_timeout,
                    )
                return await fut
            except asyncio.TimeoutError:
                try:
                    waiter_deque.remove(entry)
                except ValueError:
                    pass
                if fut.done() and not fut.cancelled():
                    return fut.result()
                if not fut.done():
                    fut.cancel()
            except asyncio.CancelledError:
                try:
                    waiter_deque.remove(entry)
                except ValueError:
                    pass
                if fut.done() and not fut.cancelled():
                    self._release_cpu_slot(fut.result())
                elif not fut.done():
                    fut.cancel()
                raise

    def _release_cpu_slot(self, slot: dict) -> None:
        self._in_flight_cpu_slots.pop(id(slot), None)
        gen = self._slot_gen_by_obj.get(id(slot))
        slot_budget = (
            min(self.max_cpu_transcodes, len(self._cpu_slots))
            if self._cpu_slots
            else self.max_cpu_transcodes
        )
        if (
            gen == self._slot_generation
            and len(self._in_flight_cpu_slots) + self._cpu_slot_queue.qsize() < slot_budget
            and slot.get("slot_id") not in self._queued_current_slot_ids
        ):
            self._queued_current_slot_ids.add(slot["slot_id"])
            self._cpu_slot_queue.put_nowait(slot)
        else:
            self._slot_gen_by_obj.pop(id(slot), None)
            self._enqueue_replacement_slot_if_needed()
        self._dispatch_cpu_waiters()
        self._cpu_slot_released.set()

    def _effective_encoder_type(self, profile: Optional[Any] = None, preset: str = "") -> str:
        if profile is not None and hasattr(profile, "encoder_type"):
            return (profile.encoder_type or "").lower()
        return getattr(self, "encoder_type", "nvenc").lower()

    def _init_local_salvage_slots(self) -> None:
        while not self._local_salvage_queue.empty():
            try:
                self._local_salvage_queue.get_nowait()
            except asyncio.QueueEmpty:
                break
        if self._has_numa and self._numa_nodes:
            for idx, node in enumerate(self._numa_nodes):
                pool_spec = ",".join("+" if n["node_id"] == node["node_id"] else "-" for n in self._numa_nodes)
                self._local_salvage_queue.put_nowait({
                    "slot_id": -(idx + 1),
                    "node_id": node["node_id"],
                    "cpulist": node["cpulist"],
                    "pool_spec": pool_spec,
                    "remote": False,
                })
        else:
            self._local_salvage_queue.put_nowait({
                "slot_id": -1,
                "node_id": None,
                "cpulist": None,
                "pool_spec": None,
                "remote": False,
            })

    @asynccontextmanager
    async def _acquire_transcode_slot(
        self,
        profile: Optional[Any] = None,
        preset: str = "",
        *,
        local_only: bool = True,
        priority: bool = True,
    ):
        """Acquires either a local-only priority CPU slot (for direct-from-disc salvage) or a GPU semaphore slot."""
        enc = self._effective_encoder_type(profile, preset)
        if enc != "cpu":
            async with self._gpu_semaphore:
                yield None, "GPU"
            return

        if not local_only:
            slot = await self._acquire_cpu_slot(priority=priority)
            try:
                yield slot, "CPU"
            finally:
                self._release_cpu_slot(slot)
            return

        while True:
            has_local_pool_slots = self.local_cpu_enabled and any(not s.get("remote") for s in self._cpu_slots)
            if has_local_pool_slots:
                remote_hosts = {
                    t.get("host") for t in self._remote_slot_templates if t.get("host")
                } | {
                    s.get("host") for s in self._cpu_slots if s.get("remote") and s.get("host")
                }
                try:
                    slot = await asyncio.wait_for(
                        self._acquire_cpu_slot(exclude_hosts=remote_hosts or None, priority=priority),
                        timeout=2.0,
                    )
                except asyncio.TimeoutError:
                    continue
                try:
                    async with self._track_node_job("controller"):
                        yield slot, "CPU"
                finally:
                    self._release_cpu_slot(slot)
                return

            while "controller" in self._thermal_paused_nodes:
                await asyncio.sleep(1.0)
            salvage_slot = await self._local_salvage_queue.get()
            if salvage_slot.get("node_id") is not None:
                logger.info(
                    "Direct-from-disc HandBrake salvage using dedicated local CPU slot (NUMA Socket %s) while controller MKV queue is paused.",
                    salvage_slot.get("node_id"),
                )
            else:
                logger.info(
                    "Direct-from-disc HandBrake salvage using dedicated local CPU slot while controller MKV queue is paused."
                )
            try:
                async with self._track_node_job("controller"):
                    yield salvage_slot, "CPU"
            finally:
                self._local_salvage_queue.put_nowait(salvage_slot)
            return

    def set_quality(self, new_quality: int) -> None:
        """Dynamically adjusts the transcode quality CQ/RF setting."""
        if new_quality < 0:
            new_quality = 20
        old_q = getattr(self, "quality", 20)
        self.quality = new_quality
        logger.info("Updating transcode quality from CQ %d to CQ %d", old_q, new_quality)

    def set_audio_passthrough(self, enabled: bool) -> None:
        """Dynamically adjusts the audio passthrough setting."""
        old_val = getattr(self, "audio_passthrough", True)
        self.audio_passthrough = bool(enabled)
        logger.info("Updating audio passthrough from %s to %s", old_val, self.audio_passthrough)

    def set_encoder_type(self, encoder_type: str) -> None:
        """Dynamically adjusts the encoder type (nvenc, cpu, qsv, passthrough)."""
        valid = {"nvenc", "cpu", "qsv", "passthrough"}
        enc = (encoder_type or "nvenc").lower()
        if enc in valid:
            old_enc = getattr(self, "encoder_type", "nvenc")
            self.encoder_type = enc
            logger.info("Updating encoder type from %s to %s", old_enc, enc)

    def _resolve_binary(self) -> str:
        candidates = [
            self.handbrake_bin,
            "/usr/bin/HandBrakeCLI",
            "/usr/local/bin/HandBrakeCLI",
            shutil.which("HandBrakeCLI") or ""
        ]
        for c in candidates:
            if c and os.path.exists(c) and os.access(c, os.X_OK):
                return c
        return self.handbrake_bin

    _COMMENTARY_AUDIO_KEYWORDS: tuple[str, ...] = (
        "commentary",
        "comment",
        "director",
        "cast",
        "crew",
        "audio description",
        "descriptive",
        "visually impaired",
        "dvs",
        "isolated score",
        "music only",
        "trivia",
    )

    @staticmethod
    def probe_audio_streams(input_file: Path) -> list[dict]:
        """Probes audio tracks in an input MKV using ffprobe, returning normalized track metadata."""
        if not input_file or not input_file.exists() or not input_file.is_file():
            return []
        cmd = [
            "ffprobe",
            "-v", "error",
            "-select_streams", "a",
            "-show_entries",
            "stream=index,codec_name,channels,channel_layout,bit_rate:"
            "stream_tags=language,title:"
            "stream_disposition=default,comment,visual_impaired,hearing_impaired,descriptions",
            "-of", "json",
            str(input_file),
        ]
        try:
            res = subprocess.run(cmd, capture_output=True, text=True, timeout=15)
            if res.returncode != 0 or not res.stdout:
                return []
            payload = json.loads(res.stdout)
            raw_streams = payload.get("streams") or []
        except Exception as e:
            logger.debug("Audio ffprobe failed for %s: %s", input_file, e)
            return []

        normalized: list[dict] = []
        for idx, s in enumerate(raw_streams, start=1):
            tags = s.get("tags") or {}
            disp = s.get("disposition") or {}
            try:
                channels = int(s.get("channels") or 0)
            except (TypeError, ValueError):
                channels = 0
            try:
                bit_rate = int(s.get("bit_rate") or 0)
            except (TypeError, ValueError):
                bit_rate = 0
            lang = str(tags.get("language") or "und").strip().lower() or "und"
            title = str(tags.get("title") or "").strip()
            normalized.append({
                "hb_track": idx,
                "codec_name": str(s.get("codec_name") or "").strip().lower(),
                "channels": channels,
                "channel_layout": str(s.get("channel_layout") or "").strip().lower(),
                "bit_rate": bit_rate,
                "language": lang,
                "title": title,
                "disposition": disp if isinstance(disp, dict) else {},
            })
        return normalized

    @classmethod
    def score_audio_stream(cls, stream: dict) -> int:
        """Scores an audio stream so main English surround tracks outrank commentary/descriptive tracks."""
        lang = (stream.get("language") or "und").strip().lower()
        title_l = (stream.get("title") or "").strip().lower()
        codec = (stream.get("codec_name") or "").strip().lower()
        channels = int(stream.get("channels") or 0)
        bit_rate = int(stream.get("bit_rate") or 0)
        disp = stream.get("disposition") or {}
        hb_track = int(stream.get("hb_track") or 1)

        if lang in ("eng", "en"):
            score = 1000
        elif lang in ("und", ""):
            score = 500
        else:
            score = 0

        is_commentary = (
            disp.get("comment") == 1
            or disp.get("visual_impaired") == 1
            or disp.get("descriptions") == 1
            or any(kw in title_l for kw in cls._COMMENTARY_AUDIO_KEYWORDS)
        )
        if is_commentary:
            score -= 600

        if channels >= 8:
            score += 300
        elif channels >= 6:
            score += 260
        elif channels >= 3:
            score += 160
        elif channels == 2:
            score += 60
        elif channels == 1:
            score += 20

        if codec in ("truehd", "mlp", "flac") or codec.startswith("pcm_"):
            score += 120
        elif codec == "dts":
            score += 110
        elif codec == "eac3":
            score += 90
        elif codec == "ac3":
            score += 70
        elif codec in ("aac", "opus"):
            score += 50
        elif codec in ("mp2", "mp3"):
            score += 30

        if bit_rate >= 1_000_000:
            score += 40
        elif bit_rate >= 384_000:
            score += 25
        elif bit_rate >= 256_000:
            score += 10
        elif 0 < bit_rate <= 224_000 and channels <= 2:
            score -= 20

        score -= hb_track
        return score

    @classmethod
    def _mixdown_for_channels(cls, channels: int) -> str:
        if channels <= 0 or channels >= 6:
            return "5point1"
        if channels >= 2:
            return "stereo"
        return "mono"

    @classmethod
    def select_audio_plan(cls, input_file: Path, include_commentary: bool = False) -> Optional[dict]:
        """Selects HandBrake --audio track order and per-track --mixdown targets for input_file."""
        streams = cls.probe_audio_streams(input_file)
        if not streams:
            return None

        ranked = sorted(streams, key=cls.score_audio_stream, reverse=True)
        primary = ranked[0]

        if not include_commentary:
            chosen = [primary]
        else:
            eng_or_und = [s for s in streams if s.get("language") in ("eng", "en", "und", "")]
            pool = eng_or_und if eng_or_und else streams
            rest = [s for s in pool if s["hb_track"] != primary["hb_track"]]
            chosen = [primary] + rest

        return {
            "tracks": [str(s["hb_track"]) for s in chosen],
            "mixdowns": [cls._mixdown_for_channels(int(s.get("channels") or 0)) for s in chosen],
            "primary_stream": primary,
            "total_streams": len(streams),
        }

    def build_command(
        self,
        input_file: Path,
        output_file: Path,
        preset: str = "H.265 NVENC 1080p",
        quality: Optional[int] = None,
        encoder_tune: Optional[str] = None,
        series_hint: Optional[str] = None,
        profile: Optional[Any] = None,
        include_commentary: bool = False,
        slot: Optional[dict] = None,
        encopts: Optional[str] = None,
        binary_override: Optional[str] = None,
        x265_threads: Optional[int] = None,
        probe_input_file: Optional[Path] = None,
    ) -> list[str]:
        binary = binary_override or self._resolve_binary()

        # Determine effective parameters from profile or defaults
        effective_profile = profile

        if effective_profile:
            effective_preset = effective_profile.preset
            enc = effective_profile.encoder_type
            q = quality if quality is not None else effective_profile.quality
            tune = encoder_tune if encoder_tune is not None else effective_profile.encoder_tune
            do_detelecine = effective_profile.detelecine
            do_comb_detect = effective_profile.comb_detect
            do_decomb = effective_profile.decomb
            do_bwdif = effective_profile.bwdif
            audio_mode = effective_profile.audio_mode
            enc_preset = effective_profile.encoder_preset
            encoder_name = effective_profile.encoder
        else:
            q = quality if quality is not None else getattr(self, "quality", 20)
            enc = getattr(self, "encoder_type", "nvenc").lower()
            effective_preset = preset
            if enc == "cpu":
                if "NVENC" in preset.upper() or "QSV" in preset.upper():
                    effective_preset = "H.265 MKV 1080p30"
            elif enc == "nvenc":
                if "NVENC" not in preset.upper():
                    effective_preset = "H.265 NVENC 1080p"
            tune = encoder_tune
            do_detelecine = True
            do_comb_detect = True
            do_decomb = True
            do_bwdif = False
            if series_hint and is_series_animated(series_hint):
                if not tune:
                    tune = "animation"
                do_detelecine = False
                do_comb_detect = "permissive"
                do_decomb = False
                do_bwdif = True
            audio_mode = "copy_primary" if not include_commentary else "copy_all"
            enc_preset = "medium" if enc == "cpu" else "slow"
            encoder_name = "x265" if enc == "cpu" else ("nvenc_h265" if enc == "nvenc" else "qsv_h265")

        cmd = [
            binary,
            "-i", str(input_file),
            "-o", str(output_file),
            "--preset", effective_preset,
        ]

        if do_detelecine:
            if isinstance(do_detelecine, str):
                cmd.append(f"--detelecine={do_detelecine}")
            else:
                cmd.append("--detelecine")
        if do_comb_detect:
            if isinstance(do_comb_detect, str):
                cmd.append(f"--comb-detect={do_comb_detect}")
            else:
                cmd.append("--comb-detect")
        if do_bwdif:
            if isinstance(do_bwdif, str):
                cmd.append(f"--bwdif={do_bwdif}")
            else:
                cmd.append("--bwdif")
        elif do_decomb:
            if isinstance(do_decomb, str):
                cmd.append(f"--decomb={do_decomb}")
            else:
                cmd.append("--decomb")

        # Audio handling: rank streams via ffprobe so commentary tracks never beat main surround audio
        audio_plan = self.select_audio_plan(probe_input_file or input_file, include_commentary=include_commentary)
        if audio_plan:
            cmd.extend(["--audio", ",".join(audio_plan["tracks"])])
            primary = audio_plan["primary_stream"]
            if audio_plan["total_streams"] > 1 and str(primary.get("hb_track")) != "1":
                logger.info(
                    "Selected primary audio track #%s (%s %dch '%s') over earlier track(s) for %s",
                    primary.get("hb_track"),
                    primary.get("codec_name") or "unknown",
                    primary.get("channels") or 0,
                    primary.get("title") or primary.get("language") or "und",
                    (probe_input_file or input_file).name,
                )
        elif not include_commentary:
            cmd.extend(["--audio-lang-list", "eng,und,any", "--first-audio"])
        else:
            cmd.extend(["--audio-lang-list", "eng,und,any", "--all-audio"])

        if getattr(self, "audio_passthrough", True):
            n_tracks = len(audio_plan["tracks"]) if audio_plan else 1
            mixdowns = audio_plan["mixdowns"] if audio_plan else ["5point1"]
            if audio_mode == "ac3_640k":
                cmd.extend([
                    "--aencoder", ",".join(["copy"] * n_tracks),
                    "--audio-copy-mask", "ac3,eac3,dts",
                    "--audio-fallback", "ac3",
                    "--mixdown", ",".join(mixdowns),
                    "--ab", ",".join(["640"] * n_tracks),
                ])
            else:
                cmd.extend([
                    "--aencoder", ",".join(["copy"] * n_tracks),
                    "--audio-copy-mask", "aac,ac3,eac3,truehd,dts,dtshd,mp2,mp3,flac,opus",
                    "--audio-fallback", "ac3",
                    "--mixdown", ",".join(mixdowns),
                ])

        cmd.extend(["--all-subtitles", "--subtitle-burned=none", "--subtitle-default=none"])

        # Configure encoder type override
        if enc == "cpu":
            cpu_cmd = ["--encoder", encoder_name, "--encoder-preset", enc_preset]
            if tune:
                cpu_cmd.extend(["--encoder-tune", tune])
            cpu_cmd.extend(["--quality", str(q)])

            opts = []
            is_remote_slot = bool(slot and slot.get("remote"))
            eff_encopts = (encopts if encopts is not None else (self.local_cpu_encopts if not is_remote_slot else "")) or ""
            if eff_encopts.strip():
                opts.append(eff_encopts.strip())
            eff_threads = x265_threads if x265_threads is not None else (self.local_cpu_threads if not is_remote_slot else 0)
            has_explicit_pools = any("pools=" in part for part in opts)
            if encoder_name == "x265" and not has_explicit_pools:
                if slot and slot.get("pool_spec"):
                    if eff_threads and eff_threads > 0:
                        pool_val = slot["pool_spec"].replace("+", str(int(eff_threads)))
                    else:
                        pool_val = slot["pool_spec"]
                    opts.append(f"pools={pool_val}")
                elif eff_threads and eff_threads > 0:
                    opts.append(f"pools={int(eff_threads)}")
            if opts:
                cpu_cmd.extend(["--encopts", ":".join(opts)])

            cmd.extend(cpu_cmd)
        elif enc == "qsv":
            cmd.extend(["--encoder", encoder_name or "qsv_h265", "--quality", str(q)])
        else:
            cmd.extend(["--encoder", encoder_name or "nvenc_h265", "--encoder-preset", enc_preset, "--quality", str(q)])

        return cmd

    _PCT_REGEX = re.compile(
        r'Encoding:\s+task\s+(\d+)\s+of\s+(\d+),\s+([\d\.]+)\s+%\s+\(([\d\.]+)\s+fps.*?ETA\s+(\d{2})h(\d{2})m(\d{2})s\)',
        re.IGNORECASE,
    )

    def _ssh_base_args(self, include_keepalive: bool = False, connect_timeout: int = 8) -> list[str]:
        args = [
            "-i", self.ssh_key_path,
            "-o", "BatchMode=yes",
            "-o", f"ConnectTimeout={connect_timeout}",
            "-o", "StrictHostKeyChecking=accept-new",
        ]
        if self.ssh_known_hosts_path:
            args.extend(["-o", f"UserKnownHostsFile={self.ssh_known_hosts_path}"])
        if include_keepalive:
            args.extend(["-o", "ServerAliveInterval=15", "-o", "ServerAliveCountMax=3"])
        return args

    async def _invoke_on_start(self, on_start: Optional[Callable[..., Any]], slot: Optional[dict]) -> None:
        if not on_start:
            return
        try:
            import inspect
            sig = inspect.signature(on_start)
            if len(sig.parameters) > 0:
                res = on_start(slot)
            else:
                res = on_start()
            if asyncio.iscoroutine(res):
                await res
        except Exception as e:
            logger.warning("Error in on_start callback: %s", e)

    async def _invoke_on_requeue(
        self,
        on_requeue: Optional[Callable[..., Any]],
        failed_slot: Optional[dict],
        error_message: str,
    ) -> None:
        """Invokes optional failover requeue callback before re-entering the CPU slot queue."""
        if not on_requeue:
            return
        try:
            import inspect
            sig = inspect.signature(on_requeue)
            param_count = len(sig.parameters)
            if param_count >= 2:
                res = on_requeue(failed_slot, error_message)
            elif param_count == 1:
                res = on_requeue(failed_slot)
            else:
                res = on_requeue()
            if asyncio.iscoroutine(res):
                await res
        except Exception as e:
            logger.warning("Error in on_requeue callback: %s", e)

    async def _run_handbrake_stream(
        self,
        exec_cmd: list[str],
        task_key: str,
        progress_callback: Optional[Callable[[float, float, int], None]] = None,
        is_local_cpu: bool = False,
    ) -> int:
        exec_kwargs: dict[str, Any] = {
            "stdin": asyncio.subprocess.DEVNULL,
            "stdout": asyncio.subprocess.PIPE,
            "stderr": asyncio.subprocess.STDOUT,
        }
        if is_local_cpu:
            exec_kwargs["start_new_session"] = True
        proc = await asyncio.create_subprocess_exec(*exec_cmd, **exec_kwargs)
        self._active_processes[task_key] = proc
        if is_local_cpu:
            self._active_local_cpu_procs[task_key] = proc

        smoothed_eta: Optional[int] = None
        try:
            assert proc.stdout is not None
            async for line in _stream_lines(proc.stdout):
                m = self._PCT_REGEX.search(line)
                if m:
                    try:
                        task_num = int(m.group(1))
                        total_tasks = int(m.group(2))
                        if task_num < total_tasks:
                            continue
                        pct = float(m.group(3))
                        fps = float(m.group(4))
                        h = int(m.group(5))
                        mins = int(m.group(6))
                        s = int(m.group(7))
                        eta_sec = h * 3600 + mins * 60 + s
                        if smoothed_eta is not None and pct > 1.0:
                            smoothed_eta = int(0.7 * eta_sec + 0.3 * smoothed_eta)
                        else:
                            smoothed_eta = eta_sec
                        if progress_callback:
                            progress_callback(pct, fps, smoothed_eta)
                    except Exception:
                        pass

            await proc.wait()
            return int(proc.returncode or 0)
        finally:
            self._active_processes.pop(task_key, None)
            if is_local_cpu:
                self._active_local_cpu_procs.pop(task_key, None)
            if proc.returncode is None:
                try:
                    proc.kill()
                except Exception:
                    pass

    async def _run_cancellable_cmd(self, cmd: list[str], task_key: str, label: str) -> str:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )
        self._active_processes[task_key] = proc
        try:
            stdout, _ = await proc.communicate()
            out = (stdout or b"").decode("utf-8", errors="ignore").strip()
            if proc.returncode != 0:
                raise RuntimeError(f"{label} failed with return code {proc.returncode}: {out[-400:]}")
            return out
        finally:
            self._active_processes.pop(task_key, None)
            if proc.returncode is None:
                try:
                    proc.kill()
                except Exception:
                    pass

    async def _transcode_local(
        self,
        input_file: Path,
        output_file: Path,
        preset: str,
        engine_label: str,
        progress_callback: Optional[Callable[[float, float, int], None]] = None,
        quality: Optional[int] = None,
        encoder_tune: Optional[str] = None,
        series_hint: Optional[str] = None,
        profile: Optional[Any] = None,
        include_commentary: bool = False,
        slot: Optional[dict] = None,
    ) -> Path:
        local_slot = slot if (slot and not slot.get("remote")) else None
        cmd = self.build_command(
            input_file,
            output_file,
            preset,
            quality,
            encoder_tune=encoder_tune,
            series_hint=series_hint,
            profile=profile,
            include_commentary=include_commentary,
            slot=local_slot,
        )

        if local_slot and local_slot.get("cpulist") and shutil.which("taskset"):
            exec_cmd = ["taskset", "-c", local_slot["cpulist"]] + cmd
            logger.info(
                "Starting HandBrake CPU transcode [NUMA Socket %s, CPUs %s, pools=%s]: %s",
                local_slot.get("node_id"), local_slot.get("cpulist"), local_slot.get("pool_spec"), " ".join(cmd)
            )
        else:
            exec_cmd = list(cmd)
            logger.info("Starting HandBrake %s transcode: %s", engine_label, " ".join(cmd))

        if engine_label == "CPU" and self.local_cpu_nice > 0 and shutil.which("nice"):
            exec_cmd = ["nice", "-n", str(self.local_cpu_nice)] + exec_cmd

        async with self._track_node_job("controller"):
            rc = await self._run_handbrake_stream(
                exec_cmd,
                str(input_file),
                progress_callback,
                is_local_cpu=(engine_label == "CPU"),
            )
        if rc != 0 or not output_file.exists():
            raise RuntimeError(f"HandBrake failed with return code {rc}")

        logger.info("Transcode completed: %s", output_file)
        return output_file

    async def _cleanup_remote_worker(self, slot: dict, remote_id: str) -> None:
        host = slot["host"]
        user = slot.get("user") or os.getenv("AGRM_REMOTE_USER", "root")
        container = slot.get("container") or "agrm-handbrake-worker"
        target = f"{user}@{host}"
        cleanup_script = (
            f"pkill -f {shlex.quote(f'[H]andBrakeCLI.*{remote_id}')} 2>/dev/null || true; "
            f"rm -f {shlex.quote(f'/work/{remote_id}_in.mkv')} {shlex.quote(f'/work/{remote_id}_out.mkv')}"
        )
        cleanup_cmd = [
            "ssh", *self._ssh_base_args(connect_timeout=4),
            target,
            (
                f"sudo docker unpause {shlex.quote(container)} 2>/dev/null || true; "
                f"sudo docker exec {shlex.quote(container)} sh -c {shlex.quote(cleanup_script)}"
            ),
        ]
        try:
            proc = await asyncio.create_subprocess_exec(
                *cleanup_cmd,
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
            )
            await asyncio.wait_for(proc.wait(), timeout=5.0)
        except Exception as err:
            logger.debug("Remote worker cleanup skipped for %s on %s: %s", remote_id, target, err)

    def _find_remote_node(self, host: str) -> Optional[dict]:
        clean_host = (host or "").strip()
        if not clean_host:
            return None
        for node in self.remote_nodes or []:
            if isinstance(node, dict) and str(node.get("host") or "").strip() == clean_host:
                return node
        return None

    @staticmethod
    def _signal_local_proc(proc: Any, sig: signal.Signals) -> None:
        pid = getattr(proc, "pid", None)
        if isinstance(pid, int) and not isinstance(pid, bool) and pid > 0:
            try:
                os.killpg(pid, sig)
                return
            except (ProcessLookupError, PermissionError, OSError):
                pass
        try:
            proc.send_signal(sig)
        except (ProcessLookupError, OSError, AttributeError):
            pass

    async def _run_remote_node_ssh(
        self,
        user: str,
        host: str,
        remote_cmd: str,
        action_label: str,
        timeout_sec: float = 15.0,
    ) -> tuple[bool, str]:
        target = f"{user}@{host}"
        cmd = [
            "ssh", *self._ssh_base_args(connect_timeout=8),
            target, remote_cmd,
        ]
        async with self._get_remote_docker_lock(host):
            proc: Optional[asyncio.subprocess.Process] = None
            try:
                proc = await asyncio.create_subprocess_exec(
                    *cmd,
                    stdin=asyncio.subprocess.DEVNULL,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.STDOUT,
                )
                stdout_b, _ = await asyncio.wait_for(proc.communicate(), timeout=timeout_sec)
                out = (stdout_b or b"").decode("utf-8", errors="ignore").strip()
                if proc.returncode != 0:
                    return False, f"{action_label} failed on {host} ({proc.returncode}): {out[-180:]}"
                return True, out
            except asyncio.TimeoutError:
                if proc is not None and proc.returncode is None:
                    try:
                        proc.kill()
                        await proc.wait()
                    except Exception:
                        pass
                return False, f"Timed out {action_label} on {host}"
            except Exception as err:
                return False, f"Error {action_label} on {host}: {err}"

    async def apply_remote_cpu_limit(self, node: dict) -> tuple[bool, str]:
        """Applies or clears Docker --cpus limit on a remote worker container via SSH."""
        host = str(node.get("host") or "").strip()
        if not host:
            return False, "Missing remote worker host"
        user = str(node.get("user") or os.getenv("AGRM_REMOTE_USER", "root")).strip()
        container = str(node.get("container") or "agrm-handbrake-worker").strip()
        normalized_limit = self._normalize_cpu_limit(node.get("cpu_limit"))
        cpus_arg = f"{normalized_limit:g}" if normalized_limit is not None else "0"
        ok, msg = await self._run_remote_node_ssh(
            user,
            host,
            f"sudo docker update --cpus {cpus_arg} {shlex.quote(container)}",
            "docker update",
        )
        if not ok:
            return False, msg
        self._applied_remote_cpu_limits[(host, container)] = normalized_limit
        return True, f"Updated {host} container '{container}' CPU limit to {cpus_arg}"

    async def pause_node_encodes(self, node_id: str) -> tuple[bool, str]:
        """Suspends active CPU encodes mid-track on controller (SIGSTOP) or remote worker (docker pause)."""
        if node_id == "controller":
            procs = [p for p in self._active_local_cpu_procs.values() if getattr(p, "returncode", None) is None]
            for proc in procs:
                self._signal_local_proc(proc, signal.SIGSTOP)
            return True, f"Suspended {len(procs)} local CPU encode(s) via SIGSTOP"

        node = self._find_remote_node(node_id) or {"host": node_id}
        host = str(node.get("host") or node_id).strip()
        if not host:
            return False, "Missing remote worker host"
        user = str(node.get("user") or os.getenv("AGRM_REMOTE_USER", "root")).strip()
        container = str(node.get("container") or "agrm-handbrake-worker").strip()
        q_container = shlex.quote(container)
        ok, msg = await self._run_remote_node_ssh(
            user,
            host,
            f"sudo docker pause {q_container} || sudo docker exec {q_container} pkill -STOP -x HandBrakeCLI",
            "pausing worker encode",
        )
        if not ok:
            return False, msg
        return True, f"Paused worker '{host}' container '{container}'"

    async def resume_node_encodes(self, node_id: str) -> tuple[bool, str]:
        """Resumes suspended CPU encodes on controller (SIGCONT) or remote worker (docker unpause)."""
        if node_id == "controller":
            procs = [p for p in self._active_local_cpu_procs.values() if getattr(p, "returncode", None) is None]
            for proc in procs:
                self._signal_local_proc(proc, signal.SIGCONT)
            return True, f"Resumed {len(procs)} local CPU encode(s) via SIGCONT"

        node = self._find_remote_node(node_id) or {"host": node_id}
        host = str(node.get("host") or node_id).strip()
        if not host:
            return False, "Missing remote worker host"
        user = str(node.get("user") or os.getenv("AGRM_REMOTE_USER", "root")).strip()
        container = str(node.get("container") or "agrm-handbrake-worker").strip()
        q_container = shlex.quote(container)
        ok, msg = await self._run_remote_node_ssh(
            user,
            host,
            f"sudo docker unpause {q_container} 2>/dev/null || true; sudo docker exec {q_container} pkill -CONT -x HandBrakeCLI 2>/dev/null || true",
            "resuming worker encode",
        )
        if not ok:
            return False, msg
        return True, f"Resumed worker '{host}' container '{container}'"

    async def sync_thermal_pauses(self, newly_paused: list[str], newly_resumed: list[str]) -> None:
        """Applies pending dynamic Docker CPU cap updates plus emergency pauses/resumes."""
        pending_limits = dict(self._pending_thermal_cpu_updates)
        pending_prev = dict(self._pending_thermal_cpu_prev)
        self._pending_thermal_cpu_updates.clear()
        self._pending_thermal_cpu_prev.clear()

        hosts_ordered = list(
            dict.fromkeys([*(newly_paused or []), *pending_limits.keys(), *(newly_resumed or [])])
        )
        if not hosts_ordered:
            return
        pause_set = set(newly_paused or [])
        resume_set = set(newly_resumed or [])

        async def _sync_host(nid: str) -> None:
            if nid in pause_set:
                try:
                    ok, msg = await self.pause_node_encodes(nid)
                    if not ok:
                        logger.warning("Thermal pause failed for %s: %s", nid, msg)
                except Exception as err:
                    logger.warning("Thermal pause failed for %s: %s", nid, err)

            if nid in pending_limits:
                lim = pending_limits[nid]
                node_cfg = {**(self._find_remote_node(nid) or {"host": nid}), "cpu_limit": lim}
                failed_err: Optional[Any] = None
                try:
                    ok, msg = await self.apply_remote_cpu_limit(node_cfg)
                    if not ok:
                        failed_err = msg
                except Exception as err:
                    failed_err = err
                if failed_err is not None:
                    logger.warning("Thermal cpu_limit=%s failed for %s: %s", lim, nid, failed_err)
                    if nid in pending_prev and nid not in self._pending_thermal_cpu_updates:
                        prev_cap = pending_prev[nid]
                        if prev_cap is None:
                            self._thermal_cpu_caps.pop(nid, None)
                        else:
                            self._thermal_cpu_caps[nid] = prev_cap

            if nid in resume_set:
                failed_err = None
                try:
                    ok, msg = await self.resume_node_encodes(nid)
                    if not ok:
                        failed_err = msg
                except Exception as err:
                    failed_err = err
                if failed_err is not None:
                    logger.warning("Thermal resume failed for %s: %s", nid, failed_err)
                    self._thermal_paused_nodes.add(nid)
                else:
                    self._dispatch_cpu_waiters()
                    self._cpu_slot_released.set()

        await asyncio.gather(*(_sync_host(nid) for nid in hosts_ordered))

    async def resume_all_thermal_paused_nodes(self) -> list[str]:
        """Resumes all thermally paused nodes, restores dynamic CPU limits, and wakes waiters."""
        resumed = sorted(self._thermal_paused_nodes)
        throttled_hosts = list(self._thermal_cpu_caps.keys())
        self._thermal_paused_nodes.clear()
        for host in throttled_hosts:
            _, configured_limit = self._baseline_remote_cpu_cap(host)
            self._queue_thermal_cpu_update(host, None, configured_limit)
        if resumed or self._pending_thermal_cpu_updates:
            await self.sync_thermal_pauses([], resumed)
        self._dispatch_cpu_waiters()
        self._cpu_slot_released.set()
        return [nid for nid in resumed if nid not in self._thermal_paused_nodes]

    async def _transcode_remote(
        self,
        input_file: Path,
        output_file: Path,
        preset: str,
        slot: dict,
        progress_callback: Optional[Callable[[float, float, int], None]] = None,
        quality: Optional[int] = None,
        encoder_tune: Optional[str] = None,
        series_hint: Optional[str] = None,
        profile: Optional[Any] = None,
        include_commentary: bool = False,
    ) -> Path:
        remote_id = f"agrm_{uuid.uuid4().hex[:12]}"
        host = slot["host"]
        user = slot.get("user") or os.getenv("AGRM_REMOTE_USER", "root")
        work_dir = (slot.get("work_dir") or "/tmp/agrm-worker").rstrip("/")
        container = slot.get("container") or "agrm-handbrake-worker"
        target = f"{user}@{host}"
        remote_in_host = f"{work_dir}/{remote_id}_in.mkv"
        remote_out_host = f"{work_dir}/{remote_id}_out.mkv"
        container_in = Path(f"/work/{remote_id}_in.mkv")
        container_out = Path(f"/work/{remote_id}_out.mkv")
        task_key = str(input_file)
        part_file = output_file.with_suffix(".mkv.part")

        hb_cmd = self.build_command(
            container_in,
            container_out,
            preset=preset,
            quality=quality,
            encoder_tune=encoder_tune,
            series_hint=series_hint,
            profile=profile,
            include_commentary=include_commentary,
            slot=None,
            encopts=slot.get("encopts"),
            binary_override="HandBrakeCLI",
            x265_threads=slot.get("x265_threads"),
            probe_input_file=input_file,
        )
        quoted_hb = " ".join(shlex.quote(arg) for arg in hb_cmd)
        nice_level = self._normalize_nice_level(slot.get("nice_level"))
        exec_cmd_str = f"nice -n {nice_level} {quoted_hb}" if nice_level > 0 else quoted_hb
        ssh_hb_cmd = [
            "ssh", *self._ssh_base_args(include_keepalive=True),
            target, f"sudo docker exec -i {shlex.quote(container)} {exec_cmd_str}",
        ]

        desired_cpu_limit = self._thermal_cpu_caps.get(host) or self._normalize_cpu_limit(slot.get("cpu_limit"))
        if (
            self._applied_remote_cpu_limits.get((host, container)) != desired_cpu_limit
            and (desired_cpu_limit is not None or (host, container) in self._applied_remote_cpu_limits)
        ):
            ok, msg = await self.apply_remote_cpu_limit({**slot, "cpu_limit": desired_cpu_limit})
            if not ok:
                logger.warning("Could not apply remote Docker CPU limit before encode: %s", msg)

        logger.info(
            "Starting remote HandBrake CPU transcode [Worker %s -> %s]: %s",
            slot.get("name"), target, " ".join(hb_cmd),
        )

        try:
            async with self._track_node_job(host):
                scp_in_cmd = [
                    "scp", *self._ssh_base_args(include_keepalive=True),
                    str(input_file), f"{target}:{remote_in_host}",
                ]
                await self._run_cancellable_cmd(scp_in_cmd, task_key, f"scp input to {target}")

                rc = await self._run_handbrake_stream(ssh_hb_cmd, task_key, progress_callback)
                if rc != 0:
                    raise RuntimeError(f"Remote HandBrake on {slot.get('name')} failed with return code {rc}")

                part_file.unlink(missing_ok=True)
                scp_out_cmd = [
                    "scp", *self._ssh_base_args(include_keepalive=True),
                    f"{target}:{remote_out_host}", str(part_file),
                ]
                await self._run_cancellable_cmd(scp_out_cmd, task_key, f"scp output from {target}")

            if not part_file.exists() or part_file.stat().st_size <= 0:
                raise RuntimeError(f"Remote worker {slot.get('name')} returned empty output file")

            part_file.replace(output_file)
            logger.info("Remote transcode completed [%s]: %s", slot.get("name"), output_file)
            return output_file
        finally:
            try:
                part_file.unlink(missing_ok=True)
            except Exception:
                pass
            await self._cleanup_remote_worker(slot, remote_id)

    async def transcode_track(
        self,
        input_file: Path,
        output_file: Path,
        preset: str = "H.265 NVENC 1080p",
        progress_callback: Optional[Callable[[float, float, int], None]] = None,
        on_start: Optional[Callable[..., Any]] = None,
        on_requeue: Optional[Callable[..., Any]] = None,
        quality: Optional[int] = None,
        encoder_tune: Optional[str] = None,
        series_hint: Optional[str] = None,
        profile: Optional[Any] = None,
        include_commentary: bool = False
    ) -> Path:
        """
        Transcodes a single ripped MKV track using HandBrakeCLI with isolated process per track.
        Calls progress_callback(progress_pct, current_fps, eta_seconds).
        For passthrough profiles, performs a direct lossless 1:1 stream copy without re-encoding.
        """
        output_file.parent.mkdir(parents=True, exist_ok=True)
        if profile and getattr(profile, "encoder_type", "") == "passthrough":
            logger.info("Passthrough profile requested: preserving original %s -> %s without re-encode", input_file, output_file)
            if input_file.resolve() != output_file.resolve():
                shutil.copy2(str(input_file), str(output_file))
            if on_start:
                try:
                    on_start()
                except Exception:
                    pass
            if progress_callback:
                try:
                    progress_callback(100.0, 0.0, 0)
                except Exception:
                    pass
            return output_file

        task_key = str(input_file)
        self._cancelled_keys.discard(task_key)

        if self._effective_encoder_type(profile, preset) != "cpu":
            async with self._gpu_semaphore:
                await self._invoke_on_start(on_start, None)
                return await self._transcode_local(
                    input_file,
                    output_file,
                    preset,
                    "GPU",
                    progress_callback=progress_callback,
                    quality=quality,
                    encoder_tune=encoder_tune,
                    series_hint=series_hint,
                    profile=profile,
                    include_commentary=include_commentary,
                    slot=None,
                )

        failed_hosts: set[str] = set()
        slot: Optional[dict] = await self._acquire_cpu_slot()
        failed_slot_for_ui: Optional[dict] = None
        try:
            while slot and slot.get("remote"):
                ui_slot = (
                    {**slot, "fallback_from": failed_slot_for_ui}
                    if failed_slot_for_ui is not None
                    else slot
                )
                await self._invoke_on_start(on_start, ui_slot)
                try:
                    res = await self._transcode_remote(
                        input_file,
                        output_file,
                        preset,
                        slot,
                        progress_callback=progress_callback,
                        quality=quality,
                        encoder_tune=encoder_tune,
                        series_hint=series_hint,
                        profile=profile,
                        include_commentary=include_commentary,
                    )
                    self._clear_remote_host_cooldown(slot.get("host"))
                    return res
                except asyncio.CancelledError:
                    raise
                except Exception as err:
                    if task_key in self._cancelled_keys:
                        raise
                    failed_host = slot.get("host") or ""
                    if failed_host:
                        failed_hosts.add(failed_host)
                        self._mark_remote_host_failed(failed_host)
                    failed_slot_for_ui = slot
                    output_file.unlink(missing_ok=True)
                    alt_slot = self._try_pop_healthy_cpu_slot(exclude_hosts=failed_hosts)
                    self._release_cpu_slot(slot)
                    slot = alt_slot
                    if slot is not None:
                        target_name = slot.get("name") or f"NUMA Node {slot.get('node_id')}"
                        logger.warning(
                            "Remote worker %s failed (%s); failing over to %s",
                            failed_slot_for_ui.get("name"), err, target_name,
                        )
                    elif not self.local_cpu_enabled:
                        other_remote_hosts = {
                            t.get("host") for t in self._remote_slot_templates if t.get("host")
                        } - failed_hosts
                        if other_remote_hosts:
                            logger.warning(
                                "Remote worker %s failed (%s); local controller CPU is disabled — waiting for another remote worker",
                                failed_slot_for_ui.get("name"), err,
                            )
                            await self._invoke_on_requeue(on_requeue, failed_slot_for_ui, str(err))
                            slot = await self._acquire_cpu_slot(exclude_hosts=failed_hosts, priority=True)
                        else:
                            raise RuntimeError(
                                f"All enabled remote CPU workers failed and local controller CPU is disabled (last error: {err})"
                            ) from err
                    else:
                        logger.warning(
                            "Remote worker %s failed (%s); falling back to local CPU encode",
                            failed_slot_for_ui.get("name"), err,
                        )

            ui_slot = (
                {**(slot or {"remote": False}), "fallback_from": failed_slot_for_ui}
                if failed_slot_for_ui is not None
                else slot
            )
            await self._invoke_on_start(on_start, ui_slot)
            return await self._transcode_local(
                input_file,
                output_file,
                preset,
                "CPU",
                progress_callback=progress_callback,
                quality=quality,
                encoder_tune=encoder_tune,
                series_hint=series_hint,
                profile=profile,
                include_commentary=include_commentary,
                slot=slot,
            )
        finally:
            if slot is not None:
                self._release_cpu_slot(slot)

    _is_bluray_disc = staticmethod(HandBrakeSalvageRipper._is_bluray_disc)
    select_salvage_titles = staticmethod(HandBrakeSalvageRipper.select_salvage_titles)

    async def scan_dvd_titles_fast(self, *args, **kwargs) -> list[dict]:
        return await self.salvage_ripper.scan_dvd_titles_fast(*args, **kwargs)

    async def scan_dvd_titles(self, *args, **kwargs) -> list[dict]:
        return await self.salvage_ripper.scan_dvd_titles(*args, **kwargs)

    async def rip_dvd_titles(self, *args, **kwargs) -> list[Path]:
        return await self.salvage_ripper.rip_dvd_titles(*args, **kwargs)

    async def salvage_failed_dvd_titles(self, *args, **kwargs) -> list[Path]:
        return await self.salvage_ripper.salvage_failed_dvd_titles(*args, **kwargs)

    async def cancel(self, input_file: Optional[Path] = None) -> None:
        if input_file:
            task_key = str(input_file)
            self._cancelled_keys.add(task_key)
            proc = self._active_processes.pop(task_key, None)
            was_local_cpu = self._active_local_cpu_procs.pop(task_key, None) is not None
            if proc:
                logger.warning("Canceling HandBrake process for %s...", task_key)
                if was_local_cpu or "controller" in self._thermal_paused_nodes:
                    self._signal_local_proc(proc, signal.SIGCONT)
                try:
                    proc.terminate()
                    await asyncio.sleep(0.5)
                    if proc.returncode is None:
                        proc.kill()
                except Exception as e:
                    logger.error("Error killing HandBrake: %s", e)
        else:
            self._cancelled_keys.update(self._active_processes.keys())
            for key, p in list(self._active_processes.items()):
                if key in self._active_local_cpu_procs or "controller" in self._thermal_paused_nodes:
                    self._signal_local_proc(p, signal.SIGCONT)
                try:
                    p.kill()
                except Exception:
                    pass
            self._active_processes.clear()
            self._active_local_cpu_procs.clear()
