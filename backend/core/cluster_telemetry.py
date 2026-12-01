import asyncio
import glob
import json
import logging
import os
import re
import socket
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

logger = logging.getLogger("agrm.cluster_telemetry")

REMOTE_PROBE_SCRIPT = """
printf 'HOSTNAME=%s\\n' "$(hostname)"
printf 'CORES=%s\\n' "$(nproc 2>/dev/null || grep -c ^processor /proc/cpuinfo 2>/dev/null || echo 1)"
awk -F: '/^model name/{gsub(/^[ \\t]+/, "", $2); print "MODEL="$2; exit}' /proc/cpuinfo
awk '{print "LOADAVG="$1" "$2" "$3}' /proc/loadavg
awk '/^(MemTotal|MemAvailable):/{gsub(/:/, "", $1); gsub(/[^0-9]/, "", $2); print "MEM_"$1"="$2}' /proc/meminfo
awk 'NR==1{print "STAT1="$0}' /proc/stat
sleep 0.25
awk 'NR==1{print "STAT2="$0}' /proc/stat
for d in /sys/class/hwmon/hwmon*; do
  [ -r "$d/name" ] || continue
  n=$(cat "$d/name" 2>/dev/null)
  case "$n" in
    *coretemp*|*k10temp*|*zenpower*|*k8temp*|*cpu_thermal*)
      for t in "$d"/temp*_input; do
        [ -r "$t" ] && printf 'CPU_TEMP=%s\\n' "$(cat "$t" 2>/dev/null)"
      done
      ;;
  esac
done
for tz in /sys/class/thermal/thermal_zone*; do
  [ -r "$tz/temp" ] || continue
  t_type=$(cat "$tz/type" 2>/dev/null)
  case "$t_type" in
    *x86_pkg_temp*|*cpu*|*package*|*Tctl*)
      printf 'TZ_TEMP=%s\\n' "$(cat "$tz/temp" 2>/dev/null)"
      ;;
  esac
done
printf 'HB_PROCS=%s\\n' "$(pgrep -xc HandBrakeCLI 2>/dev/null || echo 0)"
""".strip()


def clean_cpu_model(raw: Optional[str]) -> str:
    """Formats a raw /proc/cpuinfo model name into a concise UI-friendly label."""
    if not raw:
        return "CPU"
    clean = (
        raw.replace("(R)", "")
        .replace("(TM)", "")
        .replace("Intel", "")
        .replace("CPU", "")
        .split("@")[0]
        .strip()
    )
    clean = re.sub(r"\s+", " ", clean)
    return clean or "CPU"


def parse_proc_stat_line(line: str) -> Optional[tuple[float, float]]:
    """Parses the aggregate `cpu ...` line from /proc/stat into `(idle, total)` jiffies."""
    if not line:
        return None
    parts = line.strip().split()
    if len(parts) < 5 or not parts[0].startswith("cpu"):
        return None
    try:
        fields = [float(x) for x in parts[1:]]
    except ValueError:
        return None
    iowait = fields[4] if len(fields) > 4 else 0.0
    idle = fields[3] + iowait
    total = sum(fields)
    return idle, total


def compute_cpu_percent(
    prev: Optional[tuple[float, float]],
    curr: Optional[tuple[float, float]],
) -> Optional[int]:
    """Computes clamped CPU utilization percentage from two `(idle, total)` samples."""
    if not prev or not curr:
        return None
    diff_idle = curr[0] - prev[0]
    diff_total = curr[1] - prev[1]
    if diff_total <= 0:
        return 0
    pct = round(100.0 * (1.0 - diff_idle / diff_total))
    return max(0, min(100, pct))


def parse_loadavg(raw: Optional[str]) -> tuple[Optional[float], Optional[float], Optional[float]]:
    """Parses `/proc/loadavg` values into `(1m, 5m, 15m)` floats."""
    if not raw:
        return None, None, None
    parts = raw.strip().split()
    if len(parts) < 3:
        return None, None, None
    try:
        return (
            round(float(parts[0]), 2),
            round(float(parts[1]), 2),
            round(float(parts[2]), 2),
        )
    except ValueError:
        return None, None, None


def _normalize_temp_c(raw_value: str) -> Optional[float]:
    try:
        val = float(raw_value.strip())
    except (ValueError, AttributeError):
        return None
    if val > 1000:
        val /= 1000.0
    if 0.0 < val < 150.0:
        return val
    return None


def parse_remote_probe_output(stdout: str) -> dict[str, Any]:
    """Parses structured key=value telemetry output emitted by `REMOTE_PROBE_SCRIPT`."""
    hostname: Optional[str] = None
    cores = 1
    model = "CPU"
    load_1m: Optional[float] = None
    load_5m: Optional[float] = None
    load_15m: Optional[float] = None
    mem_total_kb = 0
    mem_avail_kb = 0
    stat1: Optional[tuple[float, float]] = None
    stat2: Optional[tuple[float, float]] = None
    cpu_temps: list[float] = []
    tz_temps: list[float] = []
    hb_procs = 0

    for raw_line in stdout.splitlines():
        line = raw_line.strip()
        if "=" not in line:
            continue
        key, val = line.split("=", 1)
        val = val.strip()
        if key == "HOSTNAME" and val:
            hostname = val
        elif key == "CORES":
            try:
                cores = max(1, int(val))
            except ValueError:
                pass
        elif key == "MODEL" and val:
            model = clean_cpu_model(val)
        elif key == "LOADAVG":
            load_1m, load_5m, load_15m = parse_loadavg(val)
        elif key == "MEM_MemTotal":
            try:
                mem_total_kb = int(val)
            except ValueError:
                pass
        elif key == "MEM_MemAvailable":
            try:
                mem_avail_kb = int(val)
            except ValueError:
                pass
        elif key == "STAT1":
            stat1 = parse_proc_stat_line(val)
        elif key == "STAT2":
            stat2 = parse_proc_stat_line(val)
        elif key == "CPU_TEMP":
            t = _normalize_temp_c(val)
            if t is not None:
                cpu_temps.append(t)
        elif key == "TZ_TEMP":
            t = _normalize_temp_c(val)
            if t is not None:
                tz_temps.append(t)
        elif key == "HB_PROCS":
            try:
                hb_procs = max(0, int(val.splitlines()[-1]))
            except (ValueError, IndexError):
                pass

    chosen_temps = cpu_temps or tz_temps
    temp = round(max(chosen_temps)) if chosen_temps else None

    mem_total_gb = round(mem_total_kb / (1024.0 * 1024.0), 1) if mem_total_kb > 0 else 0.0
    mem_used_gb = round(max(0, mem_total_kb - mem_avail_kb) / (1024.0 * 1024.0), 1) if mem_total_kb > 0 else 0.0

    utilization = compute_cpu_percent(stat1, stat2)

    return {
        "hostname": hostname,
        "cores": cores,
        "model": model,
        "utilization": utilization,
        "temp": temp,
        "load_1m": load_1m,
        "load_5m": load_5m,
        "load_15m": load_15m,
        "memory_used_gb": mem_used_gb,
        "memory_total_gb": mem_total_gb,
        "stat": stat2 or stat1,
        "hb_procs": hb_procs,
    }


def _read_local_proc_stat() -> Optional[tuple[float, float]]:
    try:
        with open("/proc/stat") as f:
            return parse_proc_stat_line(f.readline())
    except OSError:
        return None


def _read_local_loadavg() -> tuple[Optional[float], Optional[float], Optional[float]]:
    try:
        with open("/proc/loadavg") as f:
            return parse_loadavg(f.read())
    except OSError:
        return None, None, None


def _read_local_cpu_temp() -> Optional[int]:
    temps: list[float] = []
    for name_file in glob.glob("/sys/class/hwmon/hwmon*/name"):
        try:
            with open(name_file) as f:
                name = f.read().strip().lower()
            if any(k in name for k in ("coretemp", "k10temp", "zenpower", "k8temp", "cpu_thermal")):
                hwdir = os.path.dirname(name_file)
                for tfile in glob.glob(f"{hwdir}/temp*_input"):
                    with open(tfile) as tf:
                        norm = _normalize_temp_c(tf.read())
                        if norm is not None:
                            temps.append(norm)
        except OSError:
            pass
    if temps:
        return round(max(temps))

    for z in glob.glob("/sys/class/thermal/thermal_zone*"):
        try:
            with open(f"{z}/type") as tf:
                t_type = tf.read().strip().lower()
            if any(k in t_type for k in ("x86_pkg_temp", "cpu", "package", "tctl")):
                with open(f"{z}/temp") as f:
                    norm = _normalize_temp_c(f.read())
                    if norm is not None:
                        temps.append(norm)
        except OSError:
            pass
    if temps:
        return round(max(temps))
    return None


def _read_local_cpuinfo() -> tuple[str, int]:
    model = "CPU"
    cores = 0
    try:
        with open("/proc/cpuinfo") as f:
            for line in f:
                if line.startswith("model name") and model == "CPU":
                    model = clean_cpu_model(line.split(":", 1)[1])
                elif line.startswith("processor"):
                    cores += 1
    except OSError:
        pass
    return model, cores or 1


def _read_local_meminfo() -> tuple[float, float]:
    total_kb = 0
    avail_kb = 0
    try:
        with open("/proc/meminfo") as f:
            for line in f:
                if line.startswith("MemTotal:"):
                    total_kb = int(line.split()[1])
                elif line.startswith("MemAvailable:"):
                    avail_kb = int(line.split()[1])
    except (OSError, ValueError, IndexError):
        return 0.0, 0.0
    if total_kb <= 0:
        return 0.0, 0.0
    used_gb = round(max(0, total_kb - avail_kb) / (1024.0 * 1024.0), 1)
    total_gb = round(total_kb / (1024.0 * 1024.0), 1)
    return used_gb, total_gb


class ClusterTelemetryCollector:
    """Collects local controller and distributed SSH worker CPU/temperature/memory telemetry."""

    def __init__(
        self,
        ssh_key_path: str = "/config/ssh/id_ed25519",
        ssh_known_hosts_path: Optional[str] = None,
        status_json_path: str = "/app/frontend/dist/gpu_status.json",
        cache_ttl_sec: float = 1.5,
        ssh_timeout_sec: float = 4.0,
    ):
        self.ssh_key_path = ssh_key_path
        self.ssh_known_hosts_path = ssh_known_hosts_path or (
            str(Path(ssh_key_path).parent / "known_hosts") if ssh_key_path else "/config/ssh/known_hosts"
        )
        self.status_json_path = Path(status_json_path)
        self.cache_ttl_sec = cache_ttl_sec
        self.ssh_timeout_sec = ssh_timeout_sec

        self._lock = asyncio.Lock()
        self._cached_response: Optional[dict[str, Any]] = None
        self._cached_at: float = 0.0
        self._prev_stats: dict[str, tuple[float, float, float]] = {}

    def _ssh_base_args(self) -> list[str]:
        args = [
            "-o", "BatchMode=yes",
            "-o", "ConnectTimeout=2",
            "-o", "StrictHostKeyChecking=accept-new",
        ]
        if self.ssh_key_path and Path(self.ssh_key_path).exists():
            args.extend(["-i", self.ssh_key_path])
        if self.ssh_known_hosts_path:
            args.extend(["-o", f"UserKnownHostsFile={self.ssh_known_hosts_path}"])
        return args

    def _apply_stat_cache(self, key: str, stat: Optional[tuple[float, float]], fallback_pct: Optional[int]) -> Optional[int]:
        if not stat:
            return fallback_pct
        now = time.monotonic()
        prev = self._prev_stats.get(key)
        self._prev_stats[key] = (stat[0], stat[1], now)
        if prev is not None and 0.5 <= (now - prev[2]) <= 15.0:
            pct = compute_cpu_percent((prev[0], prev[1]), stat)
            if pct is not None:
                return pct
        return fallback_pct

    async def _collect_local_controller(
        self,
        local_slots: int,
        active_encodes: int,
        local_cpu_enabled: bool = True,
        local_encopts: Optional[str] = None,
        local_x265_threads: Optional[int] = None,
        local_nice_level: int = 0,
        thermal_paused: bool = False,
    ) -> dict[str, Any]:
        cpu_data: Optional[dict[str, Any]] = None
        gpu_data: Optional[dict[str, Any]] = None

        try:
            if self.status_json_path.exists():
                age = time.time() - self.status_json_path.stat().st_mtime
                if age < 15.0:
                    payload = json.loads(self.status_json_path.read_text())
                    if isinstance(payload, dict):
                        if isinstance(payload.get("cpu"), dict):
                            cpu_data = payload["cpu"]
                        if payload.get("gpu"):
                            gpu_data = {
                                "gpu": payload.get("gpu"),
                                "utilization": payload.get("utilization"),
                                "encoder_utilization": payload.get("encoder_utilization"),
                                "temp": payload.get("temp"),
                                "memory_used": payload.get("memory_used"),
                                "memory_total": payload.get("memory_total"),
                            }
        except Exception as err:
            logger.debug("Unable to read cached status json %s: %s", self.status_json_path, err)

        if cpu_data is None:
            model, cores = _read_local_cpuinfo()
            temp = _read_local_cpu_temp()
            mem_used, mem_total = _read_local_meminfo()
            stat1 = _read_local_proc_stat()
            prev = self._prev_stats.get("controller")
            if prev and 0.5 <= (time.monotonic() - prev[2]) <= 15.0 and stat1:
                utilization = self._apply_stat_cache("controller", stat1, 0)
            else:
                await asyncio.sleep(0.15)
                stat2 = _read_local_proc_stat()
                utilization = compute_cpu_percent(stat1, stat2)
                if stat2:
                    self._prev_stats["controller"] = (stat2[0], stat2[1], time.monotonic())
        else:
            model = clean_cpu_model(cpu_data.get("model"))
            cores = int(cpu_data.get("cores") or 1)
            utilization = cpu_data.get("utilization")
            temp = cpu_data.get("temp")
            mem_used = float(cpu_data.get("memory_used_gb") or 0.0)
            mem_total = float(cpu_data.get("memory_total_gb") or 0.0)

        load_1m, load_5m, load_15m = _read_local_loadavg()
        hostname = socket.gethostname()

        return {
            "id": "controller",
            "name": "Primary Controller",
            "host": hostname,
            "hostname": hostname,
            "role": "controller",
            "enabled": bool(local_cpu_enabled),
            "online": True,
            "status": "online" if local_cpu_enabled else "disabled",
            "model": model,
            "cores": cores,
            "utilization": utilization,
            "temp": temp,
            "load_1m": load_1m,
            "load_5m": load_5m,
            "load_15m": load_15m,
            "memory_used_gb": mem_used,
            "memory_total_gb": mem_total,
            "slots": max(1, local_slots),
            "active_encodes": active_encodes,
            "encopts": local_encopts or None,
            "cpu_limit": None,
            "x265_threads": local_x265_threads or None,
            "nice_level": max(0, min(19, int(local_nice_level or 0))),
            "thermal_paused": bool(thermal_paused),
            "thermal_cpu_limit": None,
            "gpu": gpu_data,
            "error": None,
        }

    async def _probe_remote_node(
        self,
        node: dict[str, Any],
        active_encodes: int,
        thermal_paused: bool = False,
        thermal_cpu_limit: Optional[float] = None,
    ) -> dict[str, Any]:
        host = str(node.get("host") or "").strip()
        name = str(node.get("name") or host or "Remote Worker")
        user = str(node.get("user") or os.getenv("AGRM_REMOTE_USER", "root"))
        slots = max(1, int(node.get("slots", 1) or 1))
        encopts = node.get("encopts")
        enabled = bool(node.get("enabled", True))
        raw_cpu_limit = node.get("cpu_limit")
        try:
            cpu_limit = round(float(raw_cpu_limit), 2) if raw_cpu_limit not in (None, "") else None
            if cpu_limit is not None and cpu_limit <= 0:
                cpu_limit = None
        except (TypeError, ValueError):
            cpu_limit = None
        raw_x265_threads = node.get("x265_threads")
        try:
            x265_threads = int(raw_x265_threads) if raw_x265_threads not in (None, "") else None
            if x265_threads is not None and x265_threads <= 0:
                x265_threads = None
        except (TypeError, ValueError):
            x265_threads = None
        try:
            nice_level = max(0, min(19, int(node.get("nice_level") or 0)))
        except (TypeError, ValueError):
            nice_level = 0

        base_entry: dict[str, Any] = {
            "id": host or name,
            "name": name,
            "host": host,
            "hostname": None,
            "role": "worker",
            "enabled": enabled,
            "online": False,
            "status": "disabled" if not enabled else "offline",
            "model": None,
            "cores": None,
            "utilization": None,
            "temp": None,
            "load_1m": None,
            "load_5m": None,
            "load_15m": None,
            "memory_used_gb": None,
            "memory_total_gb": None,
            "slots": slots,
            "active_encodes": active_encodes,
            "encopts": encopts,
            "cpu_limit": cpu_limit,
            "x265_threads": x265_threads,
            "nice_level": nice_level,
            "thermal_paused": bool(thermal_paused),
            "thermal_cpu_limit": thermal_cpu_limit,
            "gpu": None,
            "error": None,
        }

        if not enabled or not host:
            return base_entry

        cmd = ["ssh", *self._ssh_base_args(), f"{user}@{host}", "sh", "-s"]
        proc: Optional[asyncio.subprocess.Process] = None
        try:
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            stdout_b, stderr_b = await asyncio.wait_for(
                proc.communicate(input=(REMOTE_PROBE_SCRIPT + "\n").encode("utf-8")),
                timeout=self.ssh_timeout_sec,
            )
            if proc.returncode != 0:
                err_msg = (stderr_b or b"").decode("utf-8", errors="ignore").strip()
                base_entry["error"] = err_msg[-160:] if err_msg else f"SSH exited with code {proc.returncode}"
                return base_entry

            parsed = parse_remote_probe_output((stdout_b or b"").decode("utf-8", errors="ignore"))
            utilization = self._apply_stat_cache(host, parsed.get("stat"), parsed.get("utilization"))
            hb_procs = int(parsed.get("hb_procs") or 0)

            base_entry.update({
                "online": True,
                "status": "online",
                "hostname": parsed.get("hostname"),
                "model": parsed.get("model"),
                "cores": parsed.get("cores"),
                "utilization": utilization,
                "temp": parsed.get("temp"),
                "load_1m": parsed.get("load_1m"),
                "load_5m": parsed.get("load_5m"),
                "load_15m": parsed.get("load_15m"),
                "memory_used_gb": parsed.get("memory_used_gb"),
                "memory_total_gb": parsed.get("memory_total_gb"),
                "active_encodes": max(active_encodes, hb_procs),
                "error": None,
            })
            return base_entry
        except asyncio.TimeoutError:
            base_entry["error"] = f"SSH probe timed out after {self.ssh_timeout_sec:.0f}s"
            return base_entry
        except Exception as err:
            base_entry["error"] = str(err)[:160]
            return base_entry
        finally:
            if proc is not None and proc.returncode is None:
                try:
                    proc.kill()
                    await proc.wait()
                except Exception:
                    pass

    async def get_cluster_status(
        self,
        remote_nodes: Optional[list[dict[str, Any]]] = None,
        transcoder: Optional[Any] = None,
        force_refresh: bool = False,
        local_cpu_enabled: bool = True,
    ) -> dict[str, Any]:
        """Returns live telemetry for the controller node plus all configured remote worker nodes."""
        async with self._lock:
            now = time.monotonic()
            if (
                not force_refresh
                and self._cached_response is not None
                and (now - self._cached_at) < self.cache_ttl_sec
            ):
                return self._cached_response

            node_jobs: dict[str, int] = {}
            local_slots = 1
            if transcoder is not None:
                if hasattr(transcoder, "get_active_node_jobs"):
                    node_jobs = transcoder.get_active_node_jobs()
                numa_nodes = getattr(transcoder, "_numa_nodes", None)
                cpu_slots = getattr(transcoder, "_cpu_slots", None)
                if getattr(transcoder, "_has_numa", False) and numa_nodes:
                    local_slots = max(1, len(numa_nodes))
                elif isinstance(cpu_slots, list) and cpu_slots:
                    local_count = sum(1 for s in cpu_slots if not s.get("remote"))
                    if local_count > 0:
                        local_slots = local_count
                elif numa_nodes:
                    local_slots = max(1, len(numa_nodes))

            nodes_cfg = [n for n in (remote_nodes or []) if isinstance(n, dict)]
            thermal_paused_nodes: set[str] = (
                transcoder.get_thermal_paused_nodes()
                if transcoder is not None and hasattr(transcoder, "get_thermal_paused_nodes")
                else set()
            )
            thermal_cpu_caps: dict[str, float] = (
                transcoder.get_thermal_cpu_caps()
                if transcoder is not None and hasattr(transcoder, "get_thermal_cpu_caps")
                else {}
            )
            local_encopts = getattr(transcoder, "local_cpu_encopts", "") if transcoder is not None else ""
            local_threads_raw = getattr(transcoder, "local_cpu_threads", 0) if transcoder is not None else 0
            local_x265_threads = int(local_threads_raw) if isinstance(local_threads_raw, int) and local_threads_raw > 0 else None
            local_nice_raw = getattr(transcoder, "local_cpu_nice", 0) if transcoder is not None else 0
            local_nice_level = int(local_nice_raw) if isinstance(local_nice_raw, int) else 0
            tasks = [
                self._collect_local_controller(
                    local_slots=local_slots,
                    active_encodes=int(node_jobs.get("controller", 0)),
                    local_cpu_enabled=local_cpu_enabled,
                    local_encopts=local_encopts or None,
                    local_x265_threads=local_x265_threads,
                    local_nice_level=local_nice_level,
                    thermal_paused="controller" in thermal_paused_nodes,
                )
            ]
            for node in nodes_cfg:
                host = str(node.get("host") or "").strip()
                tasks.append(
                    self._probe_remote_node(
                        node=node,
                        active_encodes=int(node_jobs.get(host, 0)),
                        thermal_paused=host in thermal_paused_nodes,
                        thermal_cpu_limit=thermal_cpu_caps.get(host),
                    )
                )

            results = await asyncio.gather(*tasks, return_exceptions=True)
            nodes_out: list[dict[str, Any]] = []
            for item in results:
                if isinstance(item, dict):
                    nodes_out.append(item)
                else:
                    logger.warning("Cluster telemetry task failed unexpectedly: %s", item)

            if (
                transcoder is not None
                and getattr(transcoder, "thermal_guard_enabled", False) is True
                and hasattr(transcoder, "update_node_temperatures")
            ):
                newly_paused, newly_resumed = transcoder.update_node_temperatures(
                    {n["id"]: n.get("temp") for n in nodes_out},
                    cores_by_node={n["id"]: n.get("cores") for n in nodes_out},
                    active_encodes_by_node={n["id"]: int(n.get("active_encodes") or 0) for n in nodes_out},
                )
                has_pending_caps = bool(getattr(transcoder, "_pending_thermal_cpu_updates", None))
                if (newly_paused or newly_resumed or has_pending_caps) and hasattr(transcoder, "sync_thermal_pauses"):
                    await transcoder.sync_thermal_pauses(newly_paused, newly_resumed)
                refreshed_paused = (
                    transcoder.get_thermal_paused_nodes()
                    if hasattr(transcoder, "get_thermal_paused_nodes")
                    else set()
                )
                refreshed_caps = (
                    transcoder.get_thermal_cpu_caps()
                    if hasattr(transcoder, "get_thermal_cpu_caps")
                    else {}
                )
                for n in nodes_out:
                    nid = n.get("id")
                    n["thermal_paused"] = nid in refreshed_paused
                    n["thermal_cpu_limit"] = refreshed_caps.get(nid)

            payload = {
                "updated_at": datetime.now(timezone.utc).isoformat(),
                "nodes": nodes_out,
            }
            self._cached_response = payload
            self._cached_at = time.monotonic()
            return payload
