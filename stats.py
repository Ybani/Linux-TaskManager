import os
import time
from models import SystemStats

CLK_TCK = os.sysconf("SC_CLK_TCK")


def read_cpu_times():
    with open("/proc/stat") as f:
        parts = f.readline().split()[1:]
    values = [int(x) for x in parts]
    total = sum(values[:8])
    idle = values[3] + values[4]
    return total, idle


def read_all_cpu_times():
    rows = []
    with open("/proc/stat") as f:
        for line in f:
            if not line.startswith("cpu"):
                break
            rows.append([int(x) for x in line.split()[1:9]])
    return rows


class CpuMonitor:

    def __init__(self):
        self._prev_total, self._prev_idle = read_cpu_times()
        self._prev_proc_ticks = {}
        self._prev_time = time.monotonic()
        self._prev_cores = read_all_cpu_times()

    def system_cpu_percent(self):
        total, idle = read_cpu_times()
        d_total = total - self._prev_total
        d_idle = idle - self._prev_idle
        self._prev_total, self._prev_idle = total, idle
        if d_total <= 0:
            return 0.0
        return (d_total - d_idle) / d_total * 100.0

    def update_process_cpu(self, processes):
        now = time.monotonic()
        elapsed = now - self._prev_time
        self._prev_time = now

        current = {}
        for p in processes:
            ticks = p.utime + p.stime
            current[p.pid] = ticks
            prev = self._prev_proc_ticks.get(p.pid)
            if prev is None or elapsed <= 0:
                p.cpu_percent = 0.0
            else:
                p.cpu_percent = max(0.0, (ticks - prev) / CLK_TCK / elapsed * 100.0)

        self._prev_proc_ticks = current
        return processes

    def core_usage(self):
        current = read_all_cpu_times()
        result = []
        for prev, now in zip(self._prev_cores[1:], current[1:]):
            d = [n - p for n, p in zip(now, prev)]
            total = sum(d)
            if total <= 0:
                result.append((0.0, 0.0, 0.0, 0.0))
                continue
            user, nice, system, idle, iowait, irq, softirq, steal = d
            result.append((user / total, nice / total,
                           (system + irq + softirq) / total,
                           (iowait + steal) / total))
        self._prev_cores = current
        return result


def read_meminfo():
    info = {}
    with open("/proc/meminfo") as f:
        for line in f:
            key, value = line.split(":")
            info[key] = int(value.split()[0])
    return info


def read_uptime():
    with open("/proc/uptime") as f:
        return float(f.read().split()[0])


def read_loadavg():
    with open("/proc/loadavg") as f:
        a, b, c = f.read().split()[:3]
    return (float(a), float(b), float(c))


def format_uptime(seconds):
    s = int(seconds)
    days, s = divmod(s, 86400)
    hours, s = divmod(s, 3600)
    minutes = s // 60
    if days:
        return f"{days}d {hours:02d}:{minutes:02d}"
    return f"{hours:02d}:{minutes:02d}"


def get_system_stats(monitor, task_count):
    mem = read_meminfo()
    mem_total = mem["MemTotal"]
    mem_used = mem_total - mem["MemAvailable"]
    swap_total = mem["SwapTotal"]
    swap_used = swap_total - mem["SwapFree"]
    return SystemStats(
        cpu_percent=monitor.system_cpu_percent(),
        mem_total_kb=mem_total,
        mem_used_kb=mem_used,
        swap_total_kb=swap_total,
        swap_used_kb=swap_used,
        uptime_s=read_uptime(),
        load_avg=read_loadavg(),
        task_count=task_count,
    )


if __name__ == "__main__":
    from collector import get_processes

    monitor = CpuMonitor()
    procs = get_processes()
    monitor.update_process_cpu(procs)

    try:
        while True:
            time.sleep(1)
            procs = get_processes()
            monitor.update_process_cpu(procs)
            s = get_system_stats(monitor, len(procs))

            print("\033[2J\033[H", end="")
            print(f"CPU {s.cpu_percent:5.1f}%   "
                  f"Mem {s.mem_used_kb / 1024:.0f}/{s.mem_total_kb / 1024:.0f} MB   "
                  f"Swap {s.swap_used_kb / 1024:.0f}/{s.swap_total_kb / 1024:.0f} MB")
            print(f"Uptime {format_uptime(s.uptime_s)}   "
                  f"Load {s.load_avg[0]:.2f} {s.load_avg[1]:.2f} {s.load_avg[2]:.2f}   "
                  f"Tasks {s.task_count}\n")
            print(f"{'PID':>7} {'CPU%':>6} {'MEM(MB)':>8}  NAME")
            for p in sorted(procs, key=lambda p: p.cpu_percent, reverse=True)[:10]:
                print(f"{p.pid:>7} {p.cpu_percent:>6.1f} "
                      f"{p.mem_rss_kb / 1024:>8.1f}  {p.name}")
    except KeyboardInterrupt:
        pass
