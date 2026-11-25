import os
import pwd
from models import Process

STATE_NAMES = {
    "R": "Running", "S": "Sleeping", "D": "Disk sleep",
    "Z": "Zombie", "T": "Stopped", "t": "Tracing stop",
    "X": "Dead", "I": "Idle",
}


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


def _username(uid):
    try:
        return pwd.getpwuid(uid).pw_name
    except KeyError:
        return str(uid)


def _cmdline(pid, fallback):
    try:
        with open(f"/proc/{pid}/cmdline", "rb") as f:
            raw = f.read()
        text = raw.replace(b"\0", b" ").decode(errors="replace").strip()
        return text if text else f"[{fallback}]"
    except OSError:
        return f"[{fallback}]"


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
                user=_username(uid), priority=prio, nice=nice,
                threads=threads, mem_rss_kb=rss_kb,
                utime=utime, stime=stime,
                cmdline=_cmdline(pid, name),
            ))
        except (FileNotFoundError, ProcessLookupError, PermissionError):
            continue
    return processes


if __name__ == "__main__":
    procs = get_processes()
    print(f"{'PID':>7} {'PPID':>7} {'ST':<2} {'USER':<10} {'RSS(MB)':>8}  NAME")
    for p in sorted(procs, key=lambda p: p.pid):
        print(f"{p.pid:>7} {p.ppid:>7} {p.state:<2} {p.user:<10} "
              f"{p.mem_rss_kb / 1024:>8.1f}  {p.name}")
    print(f"\nTotal: {len(procs)} processes")