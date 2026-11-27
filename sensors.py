import glob
import os
import shutil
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
        self.disk_read = self.disk_write = self.disk_busy = 0.0   # B/s, B/s, %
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

    @property
    def net_down(self):
        return sum(d for d, _ in self.net_rates.values())

    @property
    def net_up(self):
        return sum(u for _, u in self.net_rates.values())


def disk_space(path="/"):
    total, used, free = shutil.disk_usage(path)
    return total, used, free



def read_battery():
    for base in sorted(glob.glob("/sys/class/power_supply/BAT*")):
        capacity = _read(os.path.join(base, "capacity"))
        if capacity is None:
            continue
        power = _read(os.path.join(base, "power_now"))
        return {
            "percent": int(capacity),
            "status": _read(os.path.join(base, "status"), "Unknown"),
            "power_w": int(power) / 1e6 if power else None,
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

if __name__ == "__main__":
    monitor = RateMonitor()
    print("Disk space (/):", [f"{x / 1e9:.1f} GB" for x in disk_space()])
    print("Battery:", read_battery())
    print("CPU temperature:", cpu_temperature())
    print("All sensors:")
    for chip, label, c in read_temperatures():
        print(f"  {chip:<12} {label:<20} {c:.1f} °C")
    print("GPUs:", read_gpus())
    print()
    try:
        while True:
            time.sleep(1)
            monitor.update()
            nets = "  ".join(
                f"{interface_kind(n)}({n}) ↓{d / 1024:.0f} ↑{u / 1024:.0f} KB/s"
                for n, (d, u) in monitor.net_rates.items())
            print(f"Disk R {monitor.disk_read / 1e6:6.2f} W {monitor.disk_write / 1e6:6.2f} MB/s "
                  f"busy {monitor.disk_busy:5.1f}%   {nets}")
    except KeyboardInterrupt:
        pass