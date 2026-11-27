import os
import signal
from models import Process

SIGNALS = {
    "TERM": signal.SIGTERM, "KILL": signal.SIGKILL,
    "STOP": signal.SIGSTOP, "CONT": signal.SIGKILL,
    "HUP": signal.SIGHUP, "INT": signal.SIGINT,
}


def kill_process(pid, sig_name="TERM"):
    if sig_name not in SIGNALS:
        return False, f"Unknown signal: {sig_name}"
    if pid <= 1:
        return False, "Refusing to signal PID 1 (init/systemd)"
    if pid == os.getpid():
        return False, "Refusing to kill the task manager itself"
    try:
        os.kill(pid, SIGNALS[sig_name])
        return True, f"Sent SIG{sig_name} to {pid}"
    except ProcessLookupError:
        return False, f"Process {pid} no longer exists"
    except PermissionError:
        return False, f"Permission denied for PID {pid} (not your process?)"


def set_priority(pid, nice):
    if not -20 <= nice <= 19:
        return False, "Nice value must be between -20 and 19"
    try:
        os.setpriority(os.PRIO_PROCESS, pid, nice)
        return True, f"Set nice of {pid} to {nice}"
    except ProcessLookupError:
        return False, f"Process {pid} no longer exists"
    except PermissionError:
        return False, ("Permission denied (raising priority or touching "
                       "another user's process needs root)")


SORT_KEYS = {
    "pid": lambda p: p.pid,
    "name": lambda p: p.name.lower(),
    "user": lambda p: p.user,
    "state": lambda p: p.state,
    "cpu": lambda p: p.cpu_percent,
    "mem": lambda p: p.mem_rss_kb,
    "nice": lambda p: p.nice,
    "pri": lambda p: p.priority,
}


def sort_processes(processes, key="cpu", reverse=True):
    return sorted(processes, key=SORT_KEYS[key], reverse=reverse)


def search_processes(processes, query):
    q = query.strip().lower()
    if not q:
        return processes
    return [
        p for p in processes
        if q in p.name.lower()
           or q in p.cmdline.lower()
           or q in str(p.pid)
           or q in p.user.lower()
    ]


def build_tree(processes):
    by_pid = {p.pid: p for p in processes}
    children = {}
    for p in processes:
        children.setdefault(p.ppid, []).append(p)
    for kids in children.values():
        kids.sort(key=lambda p: p.pid)

    roots = [p for p in processes if p.ppid not in by_pid or p.ppid == p.pid]
    roots.sort(key=lambda p: p.pid)

    result = []

    def walk(proc, prefix, is_last, is_root):
        if is_root:
            result.append((proc, ""))
            child_prefix = ""
        else:
            result.append((proc, prefix + ("└─ " if is_last else "├─ ")))
            child_prefix = prefix + ("   " if is_last else "│  ")
        kids = children.get(proc.pid, [])
        for i, kid in enumerate(kids):
            walk(kid, child_prefix, i == len(kids) - 1, False)

    for root in roots:
        walk(root, "", True, True)
    return result
