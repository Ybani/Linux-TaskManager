import os
import time

CLK_TCK = os.sysconf("SC_CLK_TCK")


def read_all_cpu_times():
    """Row 0 is the whole CPU, then one row per core (8 tick counters each)."""
    rows = []
    with open("/proc/stat") as f:
        for line in f:
            if not line.startswith("cpu"):
                break
            rows.append([int(x) for x in line.split()[1:9]])
    return rows


def _total_idle(row):
    return sum(row), row[3] + row[4]


class CpuMonitor:

    def __init__(self):
        self._prev_cores = read_all_cpu_times()
        self._prev_total, self._prev_idle = _total_idle(self._prev_cores[0])
        self._prev_proc_ticks = {}
        self._prev_time = time.monotonic()

    def system_cpu_percent(self):
        total, idle = _total_idle(read_all_cpu_times()[0])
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
