from dataclasses import dataclass


@dataclass
class Process:
    pid: int
    ppid: int
    name: str
    state: str
    user: str
    priority: int
    nice: int
    threads: int
    mem_rss_kb: int
    utime: int
    stime: int
    cmdline: str
    cpu_percent: float = 0.0


@dataclass
class SystemStats:
    cpu_percent: float
    mem_total_kb: int
    mem_used_kb: int
    swap_total_kb: int
    swap_used_kb: int
    uptime_s: float
    load_avg: tuple
    task_count: int