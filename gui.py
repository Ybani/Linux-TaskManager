import tkinter as tk
from collections import deque
from tkinter import ttk

from actions import kill_process, search_processes, sort_processes
from collector import get_processes
from stats import CpuMonitor, format_uptime, get_system_stats

COLS = [
    ("pid", "PID", 70, "pid"), ("name", "Name", 220, "name"),
    ("user", "User", 90, "user"), ("state", "State", 60, "state"),
    ("cpu", "CPU %", 70, "cpu"), ("mem", "Memory (MB)", 110, "mem"),
]


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Task Manager")
        self.geometry("900x620")

        self.monitor = CpuMonitor()
        self.sort_key, self.reverse = "cpu", True
        self.history = deque([0.0] * 60, maxlen=60)

        # CPU history graph and info line
        top = ttk.Frame(self)
        top.pack(fill="x", padx=8, pady=8)
        self.graph = tk.Canvas(top, height=80, bg="#1e2a38", highlightthickness=0)
        self.graph.pack(fill="x")
        self.info = ttk.Label(top)
        self.info.pack(anchor="w", pady=(6, 0))

        # Search box and buttons
        bar = ttk.Frame(self)
        bar.pack(fill="x", padx=8)
        self.search = tk.StringVar()
        ttk.Entry(bar, textvariable=self.search).pack(
            side="left", fill="x", expand=True)
        ttk.Button(bar, text="End Process",
                   command=lambda: self.send("TERM")).pack(side="left", padx=4)
        ttk.Button(bar, text="Force Kill",
                   command=lambda: self.send("KILL")).pack(side="left")

        # Process table: clicking a heading sorts by that column
        self.tree = ttk.Treeview(
            self, columns=[c[0] for c in COLS], show="headings")
        for cid, title, width, key in COLS:
            self.tree.heading(cid, text=title,
                              command=lambda k=key: self.sort_by(k))
            self.tree.column(cid, width=width, anchor="w")
        self.tree.pack(fill="both", expand=True, padx=8, pady=8)

        self.refresh()

    def sort_by(self, key):
        if key == self.sort_key:
            self.reverse = not self.reverse
        else:
            self.sort_key, self.reverse = key, key in ("cpu", "mem")

    def send(self, sig):
        selected = self.tree.selection()
        if not selected:
            return
        ok, msg = kill_process(int(selected[0]), sig)
        self.info.config(text=msg)

    def draw_graph(self):
        c = self.graph
        c.delete("all")
        w, h = c.winfo_width(), c.winfo_height()
        step = w / (len(self.history) - 1)
        points = []
        for i, value in enumerate(self.history):
            points += [i * step, h - (value / 100) * (h - 4) - 2]
        c.create_line(*points, fill="#4aa3ff", width=2)

    def refresh(self):
        procs = get_processes()
        self.monitor.update_process_cpu(procs)
        s = get_system_stats(self.monitor, len(procs))
        self.history.append(s.cpu_percent)
        self.info.config(
            text=f"CPU {s.cpu_percent:.1f}%   "
                 f"Memory {s.mem_used_kb / 1024:.0f}/{s.mem_total_kb / 1024:.0f} MB   "
                 f"Load {s.load_avg[0]:.2f}   Uptime {format_uptime(s.uptime_s)}   "
                 f"Tasks {s.task_count}")
        self.draw_graph()

        rows = sort_processes(
            search_processes(procs, self.search.get()),
            self.sort_key, self.reverse)

        wanted = {str(p.pid) for p in rows}
        for iid in self.tree.get_children():
            if iid not in wanted:
                self.tree.delete(iid)
        for i, p in enumerate(rows):
            iid = str(p.pid)
            values = (p.pid, p.name, p.user, p.state,
                      f"{p.cpu_percent:.1f}", f"{p.mem_rss_kb / 1024:.1f}")
            if self.tree.exists(iid):
                self.tree.item(iid, values=values)
            else:
                self.tree.insert("", i, iid=iid, values=values)
            self.tree.move(iid, "", i)

        self.after(1000, self.refresh)


if __name__ == "__main__":
    App().mainloop()