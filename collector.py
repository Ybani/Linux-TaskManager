import os
import pwd
import time
from functools import lru_cache
from models import Process


def _parse_stat(pid):
    with open(f"/proc/{pid}/stat") as f:
        data = f.read()

    start = data.index("(")
    end = data.rindex(")")
    name = data[start + 1:end]
    rest = data[end + 2:].split()

    state = rest[0]
    ppid = int(rest[1])
    utime = int(rest[11])
    stime = int(rest[12])
    priority = int(rest[15])
    nice = int(rest[16])
    threads = int(rest[17])
    return name, state, ppid, utime, stime, priority, nice, threads


def _parse_status(pid):
    uid = -1
    rss_kb = 0
    with open(f"/proc/{pid}/status") as f:
        for line in f:
            if line.startswith("Uid:"):
                uid = int(line.split()[1])
            elif line.startswith("VmRSS:"):
                rss_kb = int(line.split()[1])
    return uid, rss_kb


@lru_cache(maxsize=None)
def username(uid):
    try:
        return pwd.getpwuid(uid).pw_name
    except KeyError:
        return str(uid)


def read_cmdline(pid):
    """Full command line, or "" for kernel threads / unreadable processes."""
    try:
        with open(f"/proc/{pid}/cmdline", "rb") as f:
            return f.read().replace(b"\0", b" ").decode(errors="replace").strip()
    except OSError:
        return ""


# The command line almost never changes, so read it once per process
# instead of hundreds of times every second.
_cmd_cache = {}


def _cached_cmdline(pid, name):
    hit = _cmd_cache.get(pid)
    if hit is None or hit[0] != name:        # new process (or PID reused)
        hit = (name, read_cmdline(pid) or f"[{name}]")
        _cmd_cache[pid] = hit
    return hit[1]


def get_processes():
    processes = []
    for entry in os.listdir("/proc"):
        if not entry.isdigit():
            continue
        pid = int(entry)
        try:
            name, state, ppid, utime, stime, prio, nice, threads = _parse_stat(pid)
            uid, rss_kb = _parse_status(pid)
            processes.append(Process(
                pid=pid, ppid=ppid, name=name, state=state,
                user=username(uid), priority=prio, nice=nice,
                threads=threads, mem_rss_kb=rss_kb,
                utime=utime, stime=stime,
                cmdline=_cached_cmdline(pid, name),
            ))
        except (FileNotFoundError, ProcessLookupError, PermissionError):
            continue
    alive = {p.pid for p in processes}
    for pid in list(_cmd_cache):
        if pid not in alive:
            del _cmd_cache[pid]
    return processes


def read_smaps_rollup(pid):
    """Memory accounting of one process in kB (Pss, Private_*, Shared_*...).

    Only readable for your own processes (or as root), otherwise None.
    """
    fields = {}
    try:
        with open(f"/proc/{pid}/smaps_rollup") as f:
            for line in f:
                key, _, rest = line.partition(":")
                parts = rest.split()
                if len(parts) == 2 and parts[1] == "kB":
                    fields[key] = int(parts[0])
    except OSError:
        return None
    return fields if "Pss" in fields else None


class PssCache:
    """Fair-share memory (PSS) per process, refreshed a little every tick.

    Reading smaps_rollup makes the kernel walk the process's page tables, which
    takes milliseconds for big programs. Doing it for hundreds of processes every
    second would freeze the window, so each tick we only refresh the stalest
    values, within a small time budget.
    """
    BUDGET = 0.03          # seconds of work per tick
    MIN_AGE = 2.0          # never refresh a value younger than this

    def __init__(self):
        self._kb = {}      # pid -> kB, or None if it can't be read
        self._stamp = {}   # pid -> when it was read

    def refresh(self, pids):
        alive = set(pids)
        for pid in list(self._kb):
            if pid not in alive:
                del self._kb[pid]
                self._stamp.pop(pid, None)
        now = time.monotonic()
        deadline = now + self.BUDGET
        for pid in sorted(alive, key=lambda p: self._stamp.get(p, 0.0)):
            if self._kb.get(pid, 0) is None:          # known unreadable
                continue
            if now - self._stamp.get(pid, 0.0) < self.MIN_AGE:
                break                                  # the rest is fresher
            if time.monotonic() > deadline:
                break
            info = read_smaps_rollup(pid)
            self._kb[pid] = info["Pss"] if info else None
            self._stamp[pid] = time.monotonic()

    def get(self, pid, rss_kb):
        """PSS in kB, or the RSS while it isn't known (yet) / not readable."""
        value = self._kb.get(pid)
        return rss_kb if value is None else value
