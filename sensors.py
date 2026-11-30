import glob
import os
import subprocess
import time


def _read(path, default=None):
    try:
        with open(path) as f:
            return f.read().strip()
    except OSError:
        return default


def _whole_disks():
    skip = ("loop", "ram", "zram", "dm-", "sr", "md")
    return {n for n in os.listdir("/sys/block") if not n.startswith(skip)}


def _read_disks():
    disks = _whole_disks()
    rd = wr = io_ms = 0
    with open("/proc/diskstats") as f:
        for line in f:
            p = line.split()
            if p[2] in disks:
                rd += int(p[5]) * 512
                wr += int(p[9]) * 512
                io_ms += int(p[12])
    return rd, wr, io_ms, max(1, len(disks))


def _read_net():
    result = {}
    with open("/proc/net/dev") as f:
        for line in list(f)[2:]:
            name, data = line.split(":", 1)
            name = name.strip()
            if name == "lo" or name.startswith(("veth", "docker", "br-", "virbr", "vnet", "tun", "tap")):
                continue
            fields = data.split()
            result[name] = (int(fields[0]), int(fields[8]))
    return result


def interface_kind(name):
    if os.path.isdir(f"/sys/class/net/{name}/wireless"):
        return "Wi-Fi"
    return "Ethernet"


class RateMonitor:

    def __init__(self):
        self._t = time.monotonic()
        self._disk = _read_disks()
        self._net = _read_net()
        self.disk_read = self.disk_write = self.disk_busy = 0.0  # B/s, B/s, %
        self.net_rates = {name: (0.0, 0.0) for name in self._net}

    def update(self):
        now = time.monotonic()
        dt = now - self._t
        if dt <= 0:
            return
        self._t = now

        disk = _read_disks()
        self.disk_read = max(0, disk[0] - self._disk[0]) / dt
        self.disk_write = max(0, disk[1] - self._disk[1]) / dt
        busy_ms = max(0, disk[2] - self._disk[2])
        self.disk_busy = min(100.0, busy_ms / (dt * 10) / disk[3])
        self._disk = disk

        net = _read_net()
        self.net_rates = {
            name: (max(0, rx - self._net[name][0]) / dt,
                   max(0, tx - self._net[name][1]) / dt)
            for name, (rx, tx) in net.items() if name in self._net
        }
        self._net = net


def _num(base, *names):
    """First of these sysfs files that holds a number, else None."""
    for name in names:
        raw = _read(os.path.join(base, name))
        try:
            return float(raw)
        except (TypeError, ValueError):
            continue
    return None


def battery_health(base):
    full = _num(base, "energy_full", "charge_full")
    design = _num(base, "energy_full_design", "charge_full_design")
    if full and design:
        return full / design * 100
    return None


def read_battery(root="/sys/class/power_supply"):
    for base in sorted(glob.glob(os.path.join(root, "BAT*"))):
        capacity = _read(os.path.join(base, "capacity"))
        if capacity is None:
            continue
        status = _read(os.path.join(base, "status"), "Unknown")
        volts = _num(base, "voltage_now")  # µV

        # Laptops report either energy (µWh) or charge (µAh). Convert charge
        # to energy so every number below is in the same unit.
        now = _num(base, "energy_now")
        full = _num(base, "energy_full")
        design = _num(base, "energy_full_design")
        if full is None and volts:
            scale = volts / 1e6
            now, full, design = (None if v is None else v * scale for v in (
                _num(base, "charge_now"), _num(base, "charge_full"),
                _num(base, "charge_full_design")))

        power = _num(base, "power_now")  # µW
        if power is None:  # some only give current
            current = _num(base, "current_now")  # µA
            if current is not None and volts:
                power = current * volts / 1e6

        hours_left = None
        if power and now is not None and full is not None:
            if status == "Discharging":
                hours_left = now / power
            elif status == "Charging":
                hours_left = (full - now) / power

        return {
            "percent": int(capacity),
            "status": status,
            "power_w": power / 1e6 if power else None,
            "health": battery_health(base),
            "design_wh": design / 1e6 if design else None,
            "full_wh": full / 1e6 if full else None,
            "cycles": _num(base, "cycle_count"),
            "voltage_v": volts / 1e6 if volts else None,
            "hours_left": hours_left,
            "technology": _read(os.path.join(base, "technology")),
            "model": " ".join(x for x in (_read(os.path.join(base, "manufacturer")),
                                          _read(os.path.join(base, "model_name")))
                              if x) or None,
            "charge_limit": _num(base, "charge_control_end_threshold"),
        }
    return None


def read_temperatures():
    result = []
    for hw in sorted(glob.glob("/sys/class/hwmon/hwmon*")):
        chip = _read(os.path.join(hw, "name"), os.path.basename(hw))
        for f in sorted(glob.glob(os.path.join(hw, "temp*_input"))):
            raw = _read(f)
            try:
                celsius = int(raw) / 1000
            except (TypeError, ValueError):
                continue
            label = _read(f.replace("_input", "_label"),
                          os.path.basename(f).replace("_input", ""))
            result.append((chip, label, celsius))
    return result


def cpu_temperature(temps=None):
    temps = temps if temps is not None else read_temperatures()
    for chip in ("coretemp", "k10temp", "zenpower", "acpitz"):
        for c, label, celsius in temps:
            if c == chip:
                return celsius
    return None


def read_gpus():
    gpus = []
    for dev in sorted(glob.glob("/sys/class/drm/card[0-9]/device")):
        busy = _read(os.path.join(dev, "gpu_busy_percent"))
        if busy is not None:
            gpus.append({"name": "AMD GPU", "percent": float(busy),
                         "temp_c": None, "mem_used_mb": None,
                         "mem_total_mb": None})
    try:
        out = subprocess.run(
            ["nvidia-smi",
             "--query-gpu=name,utilization.gpu,temperature.gpu,"
             "memory.used,memory.total",
             "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=2).stdout
        for line in out.strip().splitlines():
            name, util, temp, used, total = [x.strip() for x in line.split(",")]
            gpus.append({"name": name, "percent": float(util),
                         "temp_c": float(temp), "mem_used_mb": float(used),
                         "mem_total_mb": float(total)})
    except (OSError, subprocess.SubprocessError, ValueError):
        pass
    return gpus


def disk_capacity():
    total = 0
    for name in _whole_disks():
        sectors = _read(f"/sys/block/{name}/size")
        if sectors:
            total += int(sectors) * 512
    return total


def read_pressure():
    """Pressure stall information (PSI) from /proc/pressure, or None.

    For cpu / memory / io it says what share of the last 10 s, 60 s and 5 min
    tasks spent stalled, waiting for that resource:
      "some" = at least one task was waiting,  "full" = every task was waiting.
    Returns {"cpu": {"some": {"avg10": 0.3, "avg60": ..., "avg300": ...}, ...}, ...}
    """
    result = {}
    for resource in ("cpu", "memory", "io"):
        raw = _read(f"/proc/pressure/{resource}")
        if raw is None:  # old kernel, or booted with psi=0
            return None
        kinds = {}
        for line in raw.splitlines():
            kind, *fields = line.split()
            kinds[kind] = {k: float(v) for k, v in
                           (f.split("=") for f in fields) if k.startswith("avg")}
        result[resource] = kinds
    return result
