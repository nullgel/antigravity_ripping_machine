import subprocess
import json
import time
import glob
import os
import re

def get_cpu_model_and_cores():
    model = "CPU"
    cores = 0
    try:
        with open("/proc/cpuinfo") as f:
            for line in f:
                if line.startswith("model name") and model == "CPU":
                    raw = line.split(":", 1)[1].strip()
                    clean = raw.replace("(R)", "").replace("(TM)", "").replace("Intel", "").replace("CPU", "").split("@")[0].strip()
                    model = re.sub(r'\s+', ' ', clean)
                elif line.startswith("processor"):
                    cores += 1
    except Exception:
        pass
    return model or "CPU", cores or 1

def get_cpu_temp():
    temps = []
    # 1. hwmon coretemp
    for name_file in glob.glob("/sys/class/hwmon/hwmon*/name"):
        try:
            with open(name_file) as f:
                name = f.read().strip()
            if "coretemp" in name:
                hwdir = os.path.dirname(name_file)
                for tfile in glob.glob(f"{hwdir}/temp*_input"):
                    with open(tfile) as f:
                        val = int(f.read().strip()) / 1000.0
                        temps.append(val)
        except Exception:
            pass
    if temps:
        return round(max(temps))
    # 2. thermal_zone
    for z in glob.glob("/sys/class/thermal/thermal_zone*/temp"):
        try:
            with open(z) as f:
                temps.append(int(f.read().strip()) / 1000.0)
        except Exception:
            pass
    if temps:
        return round(max(temps))
    return 0

def get_memory():
    total = 0.0
    avail = 0.0
    try:
        with open("/proc/meminfo") as f:
            for line in f:
                if line.startswith("MemTotal:"):
                    total = int(line.split()[1]) / (1024.0 * 1024.0)
                elif line.startswith("MemAvailable:"):
                    avail = int(line.split()[1]) / (1024.0 * 1024.0)
        used = max(0.0, total - avail)
        return round(used, 1), round(total, 1)
    except Exception:
        return 0.0, 0.0

def read_cpu_stat():
    try:
        with open("/proc/stat") as f:
            line = f.readline()
        fields = [float(x) for x in line.split()[1:]]
        idle = fields[3] + fields[4]
        total = sum(fields)
        return idle, total
    except Exception:
        return 0.0, 0.0

def get_active_handbrake_tracks():
    active = {}
    for pid_dir in glob.glob("/proc/[0-9]*"):
        try:
            with open(f"{pid_dir}/cmdline", "rb") as f:
                cmd = f.read().decode("utf-8", "ignore")
            if "HandBrakeCLI" not in cmd:
                continue
            for fd in os.listdir(f"{pid_dir}/fd"):
                try:
                    target = os.readlink(f"{pid_dir}/fd/{fd}")
                    if "/staging/raw/" in target and target.endswith(".mkv"):
                        folder = os.path.basename(os.path.dirname(target))
                        job_id = folder.split("_", 1)[0]
                        stem = os.path.splitext(os.path.basename(target))[0]
                        m = re.search(r'_t(\d+)', stem)
                        if not m:
                            continue
                        track_num = int(m.group(1)) + 1
                        pos = 0
                        with open(f"{pid_dir}/fdinfo/{fd}") as fdi:
                            for line in fdi:
                                if line.startswith("pos:"):
                                    pos = int(line.split()[1])
                                    break
                        size = os.path.getsize(target) if os.path.exists(target) else 0
                        if size > 0:
                            pct = round(min(99.5, max(1.0, (pos * 100.0) / size)), 1)
                            active.setdefault(job_id, {})[str(track_num)] = pct
                except Exception:
                    pass
        except Exception:
            pass
    return active

def main():
    cpu_model, cpu_cores = get_cpu_model_and_cores()
    prev_idle, prev_total = read_cpu_stat()

    # Initial sleep to get first delta
    time.sleep(1)

    while True:
        try:
            # Calculate CPU usage
            curr_idle, curr_total = read_cpu_stat()
            diff_idle = curr_idle - prev_idle
            diff_total = curr_total - prev_total
            prev_idle, prev_total = curr_idle, curr_total

            if diff_total > 0:
                cpu_usage = round(100.0 * (1.0 - diff_idle / diff_total))
                cpu_usage = max(0, min(100, cpu_usage))
            else:
                cpu_usage = 0

            cpu_temp = get_cpu_temp()
            mem_used, mem_total = get_memory()

            cpu_data = {
                "status": "ok",
                "model": cpu_model,
                "cores": cpu_cores,
                "utilization": cpu_usage,
                "temp": cpu_temp,
                "memory_used_gb": mem_used,
                "memory_total_gb": mem_total
            }

            # Query GPU via nvidia-smi
            gpu_data = {
                "status": "unavailable",
                "gpu": "NVIDIA GPU",
                "temp": 0,
                "utilization": 0,
                "encoder_utilization": 0,
                "memory_used": 0,
                "memory_total": 0
            }
            res = subprocess.run(
                ["nvidia-smi", "--query-gpu=name,temperature.gpu,utilization.gpu,utilization.encoder,memory.used,memory.total", "--format=csv,noheader,nounits"],
                capture_output=True,
                text=True,
                timeout=2
            )
            if res.returncode == 0 and res.stdout.strip():
                parts = [p.strip() for p in res.stdout.strip().split(",")]
                if len(parts) >= 6:
                    gpu_data = {
                        "status": "ok",
                        "gpu": parts[0],
                        "temp": int(parts[1]),
                        "utilization": int(parts[2]),
                        "encoder_utilization": int(parts[3]),
                        "memory_used": int(parts[4]),
                        "memory_total": int(parts[5])
                    }

            # Include CPU and live per-track HandBrake read progress inside GPU data
            gpu_data["cpu"] = cpu_data
            gpu_data["active_tracks"] = get_active_handbrake_tracks()

            # Atomic writes for web endpoints
            dist_dir = "/app/frontend/dist"
            if os.path.isdir(dist_dir):
                with open(f"{dist_dir}/cpu_status.json.tmp", "w") as f:
                    json.dump(cpu_data, f)
                subprocess.run(["mv", "-f", f"{dist_dir}/cpu_status.json.tmp", f"{dist_dir}/cpu_status.json"])

                with open(f"{dist_dir}/gpu_status.json.tmp", "w") as f:
                    json.dump(gpu_data, f)
                subprocess.run(["mv", "-f", f"{dist_dir}/gpu_status.json.tmp", f"{dist_dir}/gpu_status.json"])

        except Exception:
            pass

        time.sleep(2)

if __name__ == "__main__":
    main()
