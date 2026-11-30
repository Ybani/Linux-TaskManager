import os
import signal

import cgroups

SIGNALS = {
    "TERM": signal.SIGTERM, "KILL": signal.SIGKILL,
    "STOP": signal.SIGSTOP, "CONT": signal.SIGCONT,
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


def kill_many(pids, sig_name="TERM"):
    """Signal every process of an app. Returns a list of (ok, message)."""
    return [kill_process(pid, sig_name) for pid in pids]


def _thread_ids(pid):
    try:
        return [int(t) for t in os.listdir(f"/proc/{pid}/task")]
    except OSError:
        return [pid]


def set_priority(pid, nice):
    """Set the nice value of a whole process.

    On Linux, setpriority() only changes ONE thread (the one whose id is the
    PID). Browsers, Spotify, games... have dozens of threads, so we set the
    value on every thread, otherwise most of the work would keep the old one.
    """
    if not -20 <= nice <= 19:
        return False, "Nice value must be between -20 and 19"
    changed = 0
    try:
        for tid in _thread_ids(pid):
            try:
                os.setpriority(os.PRIO_PROCESS, tid, nice)
                changed += 1
            except ProcessLookupError:
                continue                     # that thread just ended
        if changed == 0:
            return False, f"Process {pid} no longer exists"
        return True, f"Set nice of {pid} to {nice} ({changed} threads)"
    except PermissionError:
        return False, ("Permission denied (raising priority or touching "
                       "another user's process needs root)")


def set_app_cpu_limit(units, percent_of_cpu):
    """Cap the total CPU use of an app, or lift the cap with None.

    `units` are the (unit, cgroup path) pairs the app's processes live in.
    `percent_of_cpu` is a share of the WHOLE CPU, like the numbers in the
    process list (100 = every core). Returns (ok, message).
    """
    mine = cgroups.unit_of(os.getpid())
    quota = None if percent_of_cpu is None else percent_of_cpu * (os.cpu_count() or 1)
    failures = []
    for unit, path in units:
        if quota is not None and mine and (mine[1] == path or mine[1].startswith(path + "/")):
            failures.append("This task manager runs inside that app, so "
                            "capping it would slow down this window too")
            continue
        ok, msg = cgroups.set_cpu_limit(unit, path, quota)
        if not ok:
            failures.append(msg)
    if failures:
        return False, failures[0]
    if percent_of_cpu is None:
        return True, "CPU limit removed"
    return True, f"CPU limited to {percent_of_cpu:.0f} %"
