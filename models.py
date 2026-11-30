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
