import glob
import os
import platform
import shutil
import socket
import subprocess
import threading
import time
import psutil

_rapl_prev = {}
_lock = threading.Lock()
_latest_stats = {}


def _read_text(path):
    try:
        with open(path, "r", encoding="utf-8", errors="ignore") as f:
            return f.read().strip()
    except Exception:
        return None


def _get_cpu_model():
    sys_name = platform.system()
    if sys_name == "Windows":
        try:
            import winreg
            key_path = r"HARDWARE\DESCRIPTION\System\CentralProcessor\0"
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, key_path) as key:
                name, _ = winreg.QueryValueEx(key, "ProcessorNameString")
                if name:
                    return " ".join(str(name).split())
        except Exception:
            pass
    elif sys_name == "Darwin":
        try:
            out = subprocess.check_output(
                ["sysctl", "-n", "machdep.cpu.brand_string"],
                text=True,
                timeout=1.0,
            ).strip()
            if out:
                return " ".join(out.split())
        except Exception:
            pass
    else:
        try:
            with open("/proc/cpuinfo", "r", encoding="utf-8", errors="ignore") as f:
                for line in f:
                    low = line.lower()
                    if low.startswith(("model name", "hardware", "model\t", "model :")):
                        val = line.split(":", 1)[1].strip()
                        if val:
                            return " ".join(val.split())
        except Exception:
            pass
    return platform.processor() or "Unknown CPU"


def _get_local_ip():
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.settimeout(0.2)
        sock.connect(("8.8.8.8", 80))
        return sock.getsockname()[0]
    except Exception:
        return "127.0.0.1"
    finally:
        sock.close()


def _read_rapl_watts(zone_path):
    energy_path = os.path.join(zone_path, "energy_uj")
    range_path = os.path.join(zone_path, "max_energy_range_uj")
    raw = _read_text(energy_path)
    if raw is None:
        return None
    try:
        energy = int(raw)
        max_range = int(_read_text(range_path) or 0)
    except ValueError:
        return None

    now = time.monotonic()
    prev = _rapl_prev.get(zone_path)
    _rapl_prev[zone_path] = (energy, now)

    if prev is None:
        return None
    prev_e, prev_t = prev
    dt = now - prev_t
    if dt <= 0.05:
        return None

    if energy >= prev_e:
        diff = energy - prev_e
    elif max_range > 0:
        diff = (max_range - prev_e) + energy
    else:
        return None

    return round(diff / 1_000_000.0 / dt, 1)


def _scan_rapl():
    cpu_watts = None
    psys_watts = None

    for zone in sorted(glob.glob("/sys/class/powercap/intel-rapl*")):
        if not os.path.isfile(os.path.join(zone, "energy_uj")):
            continue
        name = (_read_text(os.path.join(zone, "name")) or "").lower()
        watts = _read_rapl_watts(zone)
        if name == "psys":
            if watts is not None:
                psys_watts = watts
        elif name.startswith("package") or os.path.basename(zone) in ("intel-rapl:0", "intel-rapl-mmio:0"):
            if watts is not None and cpu_watts is None:
                cpu_watts = watts

    return cpu_watts, psys_watts


def _read_hwmon_power(target_names, label_keywords=()):
    for hwmon in sorted(glob.glob("/sys/class/hwmon/hwmon*")):
        drv = (_read_text(os.path.join(hwmon, "name")) or "").lower()
        for pfile in sorted(glob.glob(os.path.join(hwmon, "power*_average")) + glob.glob(os.path.join(hwmon, "power*_input"))):
            base = os.path.basename(pfile).split("_", 1)[0]
            label = (_read_text(os.path.join(hwmon, f"{base}_label")) or "").lower()
            matched_drv = drv in target_names
            matched_lbl = any(k in label for k in label_keywords) if label_keywords else False
            if not (matched_drv or matched_lbl):
                continue
            raw = _read_text(pfile)
            if raw is not None:
                try:
                    watts = int(raw) / 1_000_000.0
                    if watts > 0:
                        return round(watts, 1)
                except ValueError:
                    pass
    return None


def _read_battery_watts():
    for bat in sorted(glob.glob("/sys/class/power_supply/BAT*")):
        status = (_read_text(os.path.join(bat, "status")) or "").lower()
        if status != "discharging":
            continue

        p_now = _read_text(os.path.join(bat, "power_now"))
        if p_now is not None:
            try:
                watts = int(p_now) / 1_000_000.0
                if watts > 0:
                    return round(watts, 1)
            except ValueError:
                pass

        c_now = _read_text(os.path.join(bat, "current_now"))
        v_now = _read_text(os.path.join(bat, "voltage_now"))
        if c_now is not None and v_now is not None:
            try:
                watts = (int(c_now) * int(v_now)) / 1_000_000_000_000.0
                if watts > 0:
                    return round(watts, 1)
            except ValueError:
                pass
    return None


def _get_cpu_temp():
    preferred_drivers = (
        "coretemp", "k10temp", "zenpower", "cpu_thermal",
        "soc_thermal", "dell_smm", "thinkpad", "acpitz",
    )
    ignored_drivers = {
        "iwlwifi_1", "nvme", "drivetemp", "spd5118", "jc42",
        "nouveau", "amdgpu", "radeon",
    }

    try:
        temps = psutil.sensors_temperatures()
        if temps:
            for key in preferred_drivers:
                if key in temps and temps[key]:
                    for entry in temps[key]:
                        if entry.current is not None and 0 < entry.current < 130:
                            return round(entry.current, 1)
            for drv, entries in temps.items():
                if drv.lower() in ignored_drivers:
                    continue
                for entry in entries:
                    if entry.current is not None and 0 < entry.current < 130:
                        return round(entry.current, 1)
    except Exception:
        pass

    # Direct Linux hwmon fallback
    hwmon_temps = {}
    for hwmon in sorted(glob.glob("/sys/class/hwmon/hwmon*")):
        drv = (_read_text(os.path.join(hwmon, "name")) or "").lower()
        if drv in ignored_drivers:
            continue
        for tfile in sorted(glob.glob(os.path.join(hwmon, "temp*_input"))):
            raw = _read_text(tfile)
            if raw is None:
                continue
            try:
                c = round(int(raw) / 1000.0, 1)
                if 0 < c < 130:
                    hwmon_temps.setdefault(drv, c)
            except ValueError:
                pass

    for key in preferred_drivers:
        if key in hwmon_temps:
            return hwmon_temps[key]
    if hwmon_temps:
        return next(iter(hwmon_temps.values()))

    # Direct Linux thermal_zone fallback
    tz_temps = {}
    for tz in sorted(glob.glob("/sys/class/thermal/thermal_zone*")):
        tz_type = (_read_text(os.path.join(tz, "type")) or "").lower()
        raw = _read_text(os.path.join(tz, "temp"))
        if raw is None:
            continue
        try:
            c = round(int(raw) / 1000.0, 1)
            if 0 < c < 130:
                tz_temps[tz_type] = c
        except ValueError:
            pass

    for key in ("x86_pkg_temp", "tcpu", "acpitz"):
        if key in tz_temps:
            return tz_temps[key]
    if tz_temps:
        return next(iter(tz_temps.values()))

    return "N/A"


def _get_windows_gpu_names():
    names = []
    try:
        import winreg
        base = r"SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}"
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, base) as root_key:
            for idx in range(16):
                try:
                    sub = winreg.EnumKey(root_key, idx)
                    if not sub.isdigit():
                        continue
                    with winreg.OpenKey(root_key, sub) as sub_key:
                        desc, _ = winreg.QueryValueEx(sub_key, "DriverDesc")
                        if desc and "microsoft basic" not in desc.lower():
                            names.append(desc.strip())
                except OSError:
                    continue
    except Exception:
        pass
    return names


def _get_gpus():
    # 1. NVIDIA GPUs (Linux & Windows)
    if shutil.which("nvidia-smi"):
        try:
            out = subprocess.check_output(
                [
                    "nvidia-smi",
                    "--query-gpu=name,utilization.gpu,temperature.gpu,power.draw",
                    "--format=csv,noheader,nounits",
                ],
                text=True,
                timeout=1.0,
            )
            gpus = []
            for line in out.strip().splitlines():
                parts = [p.strip() for p in line.split(",")]
                if len(parts) >= 4:
                    gpus.append({
                        "name": parts[0],
                        "usage": parts[1],
                        "temperature": parts[2],
                        "power": parts[3],
                    })
            if gpus:
                return gpus
        except Exception:
            pass

    # 2. Linux AMD/DRM sysfs GPUs
    if platform.system() == "Linux":
        gpus = []
        for dev in sorted(glob.glob("/sys/class/drm/card[0-9]/device")):
            busy = _read_text(os.path.join(dev, "gpu_busy_percent"))
            hwmons = glob.glob(os.path.join(dev, "hwmon", "hwmon*"))
            temp = "N/A"
            power = "N/A"
            name = "GPU"
            if hwmons:
                hm = hwmons[0]
                drv = _read_text(os.path.join(hm, "name"))
                if drv:
                    name = drv.upper()
                t_raw = _read_text(os.path.join(hm, "temp1_input"))
                if t_raw:
                    try:
                        temp = round(int(t_raw) / 1000.0, 1)
                    except ValueError:
                        pass
                p_raw = _read_text(os.path.join(hm, "power1_average")) or _read_text(os.path.join(hm, "power1_input"))
                if p_raw:
                    try:
                        power = round(int(p_raw) / 1_000_000.0, 1)
                    except ValueError:
                        pass
            if busy is not None or temp != "N/A" or power != "N/A":
                gpus.append({
                    "name": name,
                    "usage": busy if busy is not None else "N/A",
                    "temperature": temp,
                    "power": power,
                })
        if gpus:
            return gpus

    # 3. Windows non-NVIDIA GPU name fallback
    if platform.system() == "Windows":
        return [
            {
                "name": name,
                "usage": "N/A",
                "temperature": "N/A",
                "power": "N/A",
            }
            for name in _get_windows_gpu_names()
        ]

    return []


_CPU_MODEL = _get_cpu_model()
_HOSTNAME = socket.gethostname()
_OS_NAME = platform.system().lower()


def _collect_snapshot(cpu_pct):
    mem = psutil.virtual_memory()
    used_gb = (mem.total - mem.available) / (1024 ** 3)
    total_gb = mem.total / (1024 ** 3)

    cpu_watts, psys_watts = _scan_rapl()
    if cpu_watts is None:
        cpu_watts = _read_hwmon_power(
            {"k10temp", "zenpower", "amd_energy", "zenergy", "coretemp"},
            ("pkg", "package", "cpu", "core", "ppt"),
        )

    system_watts = psys_watts
    if system_watts is None:
        system_watts = _read_battery_watts()
    if system_watts is None:
        system_watts = _read_hwmon_power(
            {"acpi_power_meter", "dell_smm", "thinkpad", "asus-ec-sensors", "ina2xx", "ina3221"},
            ("total", "sys", "board", "ptotal"),
        )

    return {
        "status": "online",
        "os": _OS_NAME,
        "ip": _get_local_ip(),
        "hostname": _HOSTNAME,
        "cpu": round(cpu_pct, 1),
        "cpu_model": _CPU_MODEL,
        "cpu_temp": _get_cpu_temp(),
        "cpu_power": cpu_watts if cpu_watts is not None else "N/A",
        "system_power": system_watts if system_watts is not None else "N/A",
        "ram": f"{used_gb:.1f}/{total_gb:.1f} GB ({mem.percent:.0f}%)",
        "gpus": _get_gpus(),
    }


def _sampler_loop():
    while True:
        cpu_pct = psutil.cpu_percent(interval=1.0)
        snap = _collect_snapshot(cpu_pct)
        with _lock:
            _latest_stats.clear()
            _latest_stats.update(snap)


# Initial sample + start background 1s sampler thread
_initial_cpu = psutil.cpu_percent(interval=0.2)
_latest_stats.update(_collect_snapshot(_initial_cpu))
threading.Thread(target=_sampler_loop, daemon=True).start()


def get_all_stats():
    with _lock:
        return dict(_latest_stats)