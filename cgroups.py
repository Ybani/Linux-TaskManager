"""CPU caps for whole apps, using Linux control groups (cgroup v2).

Nice values only decide who wins when the CPU is busy. A cgroup CPU quota is a
real ceiling: "this app may use at most 30 % of the CPU, even if the other 70 %
sits idle". systemd already puts every desktop app in its own cgroup (a unit
called app-...scope), so we ask systemd to set CPUQuota on that unit. That
needs no root, because the user's own session manager owns those cgroups.
"""
import os
import subprocess

CGROUP_ROOT = "/sys/fs/cgroup"
UNIT_PREFIXES = ("app-", "snap.")


def unit_from_line(line):
    """'0::/user.slice/.../app-gnome-spotify-42.scope' -> (unit, cgroup path)."""
    parts = line.strip().split("::", 1)[-1].split("/")
    for i, part in enumerate(parts):
        if part.startswith(UNIT_PREFIXES):
            return part, "/".join(parts[:i + 1])
    return None


def unit_of(pid):
    try:
        with open(f"/proc/{pid}/cgroup") as f:
            return unit_from_line(f.readline())
    except OSError:
        return None


def read_cpu_limit(path, root=CGROUP_ROOT):
    """Current cap in % of ONE core (100 = one core), or None if uncapped."""
    try:
        with open(os.path.join(root, path.lstrip("/"), "cpu.max")) as f:
            quota, period = f.read().split()
    except (OSError, ValueError):
        return None
    return None if quota == "max" else int(quota) / int(period) * 100


def set_cpu_limit(unit, path, percent_of_core, root=CGROUP_ROOT,
                  run=subprocess.run):
    """Cap (or, with None, uncap) one unit. Returns (ok, message).

    The result is verified by reading cpu.max back from the kernel, because
    systemd silently ignores CPUQuota when the cpu controller is not enabled
    for the user session.
    """
    value = "CPUQuota=" if percent_of_core is None \
        else f"CPUQuota={max(1, round(percent_of_core))}%"
    try:
        result = run(["systemctl", "--user", "set-property", "--runtime",
                      unit, value], capture_output=True, text=True, timeout=5)
    except FileNotFoundError:
        return False, "systemctl not found (is this a systemd desktop?)"
    except subprocess.TimeoutExpired:
        return False, "systemd did not answer in time"
    if result.returncode != 0:
        return False, result.stderr.strip() or "systemctl failed"

    got = read_cpu_limit(path, root)
    if percent_of_core is None:
        return (got is None), ("Limit removed" if got is None
                               else "systemd accepted it but the cap is still set")
    if got is None:
        if not os.path.exists(os.path.join(root, path.lstrip("/"), "cpu.max")):
            return False, ("The CPU controller is not enabled for your session "
                           "(see 'Troubleshooting' in the README)")
        return False, "systemd accepted it but the kernel did not apply it"
    return True, f"Limited to {got:.0f} % of one core"
