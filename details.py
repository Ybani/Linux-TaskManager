import os
import pwd
import time

CLK_TCK = os.sysconf("SC_CLK_TCK")

POLICIES = {
    os.SCHED_OTHER: "SCHED_OTHER (normal)",
    os.SCHED_BATCH: "SCHED_BATCH (batch)",
    os.SCHED_IDLE: "SCHED_IDLE (background)",
    os.SCHED_FIFO: "SCHED_FIFO (real-time)",
    os.SCHED_RR: "SCHED_RR (real-time, round robin)",
}


def fmt_kb(kb):
    if kb is None:
        return "n/a"
    mib = kb / 1024
    return f"{mib / 1024:.2f} GiB" if mib >= 1024 else f"{mib:.1f} MiB"


def fmt_duration(seconds):
    s = int(seconds)
    d, s = divmod(s, 86400)
    h, s = divmod(s, 3600)
    m, s = divmod(s, 60)
    if d:
        return f"{d}d {h}h {m}m"
    if h:
        return f"{h}h {m}m {s}s"
    if m:
        return f"{m}m {s}s"
    return f"{s}s"


def fmt_cpu(seconds):
    return f"{seconds:.2f} s" if seconds < 60 else fmt_duration(seconds)


def _read(path):
    try:
        with open(path) as f:
            return f.read().strip()
    except OSError:
        return None


def _status(pid):
    fields = {}
    with open(f"/proc/{pid}/status") as f:
        for line in f:
            key, _, value = line.partition(":")
            fields[key] = value.strip()
    return fields


def _kb(fields, key):
    try:
        return int(fields[key].split()[0])
    except (KeyError, ValueError, IndexError):
        return None


def _boot_time():
    with open("/proc/stat") as f:
        for line in f:
            if line.startswith("btime"):
                return int(line.split()[1])
    return 0


def _user(fields):
    try:
        uid = int(fields["Uid"].split()[0])
    except (KeyError, ValueError, IndexError):
        return "unknown"
    try:
        return pwd.getpwuid(uid).pw_name
    except KeyError:
        return str(uid)


def _link(path):
    try:
        return os.readlink(path)
    except OSError:
        return None


def get_details(pid):
    """
    Return [(section title, [(label, value), ...]), ...],
    or None if the process no longer exists.
    """
    try:
        st = _status(pid)
        with open(f"/proc/{pid}/stat") as f:
            data = f.read()
    except OSError:
        return None

    rest = data[data.rindex(")") + 2:].split()      # field N is rest[N - 3]
    ppid = int(rest[1])
    utime, stime = int(rest[11]), int(rest[12])
    priority, nice = int(rest[15]), int(rest[16])
    started = _boot_time() + int(rest[19]) / CLK_TCK

    parent = _read(f"/proc/{ppid}/comm") or "?"
    try:
        n_fds = str(len(os.listdir(f"/proc/{pid}/fd")))
    except OSError:
        n_fds = "n/a (not your process)"
    try:
        policy = POLICIES.get(os.sched_getscheduler(pid), "unknown")
    except OSError:
        policy = "n/a"
    try:
        cpus = f"{len(os.sched_getaffinity(pid))} of {os.cpu_count()}"
    except OSError:
        cpus = "n/a"

    try:
        with open(f"/proc/{pid}/cmdline", "rb") as f:
            cmd = f.read().replace(b"\0", b" ").decode(errors="replace").strip()
    except OSError:
        cmd = ""

    return [
        ("General", [
            ("Name", st.get("Name", "?")),
            ("PID", pid),
            ("Parent", f"{parent} ({ppid})"),
            ("User", _user(st)),
            ("State", st.get("State", "?")),
            ("Started", time.strftime("%Y-%m-%d %H:%M:%S",
                                      time.localtime(started))),
            ("Running for", fmt_duration(time.time() - started)),
        ]),
        ("Scheduling", [
            ("Nice value", nice),
            ("Kernel priority", priority),
            ("Policy", policy),
            ("Threads", st.get("Threads", "?")),
            ("CPU time", f"{fmt_cpu(utime / CLK_TCK)} user, "
                         f"{fmt_cpu(stime / CLK_TCK)} kernel"),
            ("Allowed CPU cores", cpus),
            ("Context switches", f"{st.get('voluntary_ctxt_switches', '?')} voluntary, "
                                 f"{st.get('nonvoluntary_ctxt_switches', '?')} forced"),
        ]),
        ("Memory", [
            ("Resident (RAM in use)", fmt_kb(_kb(st, "VmRSS"))),
            ("   of which private", fmt_kb(_kb(st, "RssAnon"))),
            ("   of which file-backed", fmt_kb(_kb(st, "RssFile"))),
            ("   of which shared", fmt_kb(_kb(st, "RssShmem"))),
            ("Virtual (address space)", fmt_kb(_kb(st, "VmSize"))),
            ("Swapped out", fmt_kb(_kb(st, "VmSwap"))),
        ]),
        ("Files and command", [
            ("Open file descriptors", n_fds),
            ("Executable", _link(f"/proc/{pid}/exe") or "n/a"),
            ("Working directory", _link(f"/proc/{pid}/cwd") or "n/a"),
            ("Command line", cmd or "(kernel thread)"),
        ]),
    ]


if __name__ == "__main__":
    for title, rows in get_details(os.getpid()):
        print(f"\n{title}")
        for label, value in rows:
            print(f"  {label:<26} {value}")