import curses
import time

from actions import (build_tree, kill_process, search_processes,
                     set_priority, sort_processes)
from collector import get_processes
from stats import CpuMonitor, format_uptime, get_system_stats

REFRESH_INTERVAL = 1.0
SORT_ORDER = ["cpu", "mem", "pid", "name", "user", "state", "nice"]
HEADER_LINES = 4
TABLE_TOP = HEADER_LINES + 1
STATE_X = 29
HINTS = " ↑↓ move  s sort  r rev  / search  t tree  k kill  n nice  q quit"

PAIR_GREEN, PAIR_YELLOW, PAIR_RED = 1, 2, 3


def bar(fraction, width):
    fraction = max(0.0, min(1.0, fraction))
    filled = int(fraction * width)
    return "[" + "|" * filled + " " * (width - filled) + "]"


def level_attr(fraction):
    if fraction < 0.5:
        return curses.color_pair(PAIR_GREEN)
    if fraction < 0.8:
        return curses.color_pair(PAIR_YELLOW)
    return curses.color_pair(PAIR_RED)


class TaskManagerUI:
    def __init__(self, stdscr):
        self.scr = stdscr
        self.monitor = CpuMonitor()

        self.procs = []
        self.rows = []
        self.stats = None

        self.sort_key = "cpu"
        self.reverse = True
        self.query = ""
        self.tree_mode = False

        self.selected_pid = None
        self.last_index = 0
        self.scroll = 0

        self.status = None
        self.status_until = 0.0
        self.last_refresh = 0.0
        self.running = True

        self._setup_curses()


    def _setup_curses(self):
        curses.curs_set(0)
        curses.use_default_colors()
        curses.init_pair(PAIR_GREEN, curses.COLOR_GREEN, -1)
        curses.init_pair(PAIR_YELLOW, curses.COLOR_YELLOW, -1)
        curses.init_pair(PAIR_RED, curses.COLOR_RED, -1)
        self.scr.keypad(True)
        self.scr.timeout(100)


    def refresh_data(self):
        procs = get_processes()
        self.monitor.update_process_cpu(procs)
        self.stats = get_system_stats(self.monitor, len(procs))
        self.procs = procs
        self.last_refresh = time.monotonic()
        self.rebuild_rows()

    def rebuild_rows(self):
        visible = search_processes(self.procs, self.query)
        if self.tree_mode:
            self.rows = build_tree(visible)
        else:
            ordered = sort_processes(visible, self.sort_key, self.reverse)
            self.rows = [(p, "") for p in ordered]
        self._fix_selection()

    def _fix_selection(self):
        pids = [p.pid for p, _ in self.rows]
        if not pids:
            self.selected_pid = None
            return
        if self.selected_pid in pids:
            self.last_index = pids.index(self.selected_pid)
        else:
            # selected process vanished: stay near the same row
            self.last_index = min(self.last_index, len(pids) - 1)
            self.selected_pid = pids[self.last_index]

    def current_index(self):
        for i, (p, _) in enumerate(self.rows):
            if p.pid == self.selected_pid:
                return i
        return -1

    def selected_process(self):
        i = self.current_index()
        return self.rows[i][0] if i >= 0 else None

    def move(self, delta):
        if not self.rows:
            return
        i = max(0, min(len(self.rows) - 1, self.current_index() + delta))
        self.selected_pid = self.rows[i][0].pid
        self.last_index = i

    def set_status(self, text, ok=True):
        pair = PAIR_GREEN if ok else PAIR_RED
        self.status = (text, curses.color_pair(pair))
        self.status_until = time.monotonic() + 4.0


    def put(self, y, x, text, attr=0):
        h, w = self.scr.getmaxyx()
        if y < 0 or y >= h or x < 0 or x >= w - 1:
            return
        try:
            self.scr.addnstr(y, x, text, w - x - 1, attr)
        except curses.error:
            pass

    def view_height(self):
        return max(1, self.scr.getmaxyx()[0] - TABLE_TOP - 1)

    def draw(self):
        self.scr.erase()
        h, w = self.scr.getmaxyx()
        if h < 8 or w < 50:
            self.put(0, 0, "Terminal too small")
        else:
            self.draw_header(w)
            self.draw_table(w)
            self.draw_footer(h, w)
        self.scr.refresh()

    def draw_header(self, w):
        s = self.stats
        if s is None:
            return
        bar_w = max(10, min(40, w - 32))
        cpu = s.cpu_percent / 100
        mem = s.mem_used_kb / s.mem_total_kb if s.mem_total_kb else 0
        swap = s.swap_used_kb / s.swap_total_kb if s.swap_total_kb else 0
        text_x = bar_w + 8

        self.put(0, 0, "CPU ")
        self.put(0, 5, bar(cpu, bar_w), level_attr(cpu))
        self.put(0, text_x, f"{s.cpu_percent:5.1f}%")

        self.put(1, 0, "Mem ")
        self.put(1, 5, bar(mem, bar_w), level_attr(mem))
        self.put(1, text_x,
                 f"{s.mem_used_kb / 1024:.0f}/{s.mem_total_kb / 1024:.0f} MB")

        self.put(2, 0, "Swp ")
        self.put(2, 5, bar(swap, bar_w), level_attr(swap))
        self.put(2, text_x,
                 f"{s.swap_used_kb / 1024:.0f}/{s.swap_total_kb / 1024:.0f} MB")

        info = (f"Uptime {format_uptime(s.uptime_s)}   "
                f"Load {s.load_avg[0]:.2f} {s.load_avg[1]:.2f} "
                f"{s.load_avg[2]:.2f}   Tasks {s.task_count}")
        if self.tree_mode:
            info += "   [TREE]"
        else:
            arrow = "↓" if self.reverse else "↑"
            info += f"   Sort: {self.sort_key}{arrow}"
        if self.query:
            info += f"   Search: '{self.query}'"
        self.put(3, 0, info, curses.A_BOLD)

    def draw_table(self, w):
        title = (f"{'PID':>7} {'USER':<10} {'PRI':>4} {'NI':>4} {'S':<2} "
                 f"{'CPU%':>6} {'MEM(MB)':>9} COMMAND")
        self.put(HEADER_LINES, 0, title.ljust(w),
                 curses.A_REVERSE | curses.A_BOLD)

        view_h = self.view_height()
        idx = self.current_index()
        if idx >= 0:
            if idx < self.scroll:
                self.scroll = idx
            elif idx >= self.scroll + view_h:
                self.scroll = idx - view_h + 1
        self.scroll = max(0, min(self.scroll, max(0, len(self.rows) - view_h)))

        for i in range(view_h):
            ri = self.scroll + i
            if ri >= len(self.rows):
                break
            p, prefix = self.rows[ri]
            line = (f"{p.pid:>7} {p.user[:10]:<10} {p.priority:>4} "
                    f"{p.nice:>4} {p.state:<2} {p.cpu_percent:>6.1f} "
                    f"{p.mem_rss_kb / 1024:>9.1f} {prefix}{p.cmdline}")
            y = TABLE_TOP + i
            if p.pid == self.selected_pid:
                self.put(y, 0, line.ljust(w), curses.A_REVERSE)
            else:
                self.put(y, 0, line)
                color = {"R": PAIR_GREEN, "T": PAIR_YELLOW,
                         "Z": PAIR_RED}.get(p.state)
                if color:
                    self.put(y, STATE_X, p.state,
                             curses.color_pair(color) | curses.A_BOLD)

    def draw_footer(self, h, w):
        if self.status and time.monotonic() < self.status_until:
            text, attr = self.status
            self.put(h - 1, 0, (" " + text).ljust(w), attr | curses.A_BOLD)
        else:
            self.put(h - 1, 0, HINTS.ljust(w), curses.A_REVERSE)

    def read_line(self, prompt, initial=""):
        buf = list(initial)
        curses.curs_set(1)
        self.scr.timeout(-1)
        try:
            while True:
                h, w = self.scr.getmaxyx()
                self.scr.move(h - 1, 0)
                self.scr.clrtoeol()
                self.put(h - 1, 0, prompt + "".join(buf), curses.A_BOLD)
                self.scr.move(h - 1, min(len(prompt) + len(buf), w - 2))
                self.scr.refresh()

                ch = self.scr.get_wch()
                if ch in ("\n", "\r", curses.KEY_ENTER):
                    return "".join(buf)
                if ch == "\x1b":
                    return None
                if ch in ("\x7f", "\b", curses.KEY_BACKSPACE):
                    if buf:
                        buf.pop()
                elif isinstance(ch, str) and ch.isprintable():
                    buf.append(ch)
        finally:
            curses.curs_set(0)
            self.scr.timeout(100)

    def cycle_sort(self):
        i = SORT_ORDER.index(self.sort_key)
        self.sort_key = SORT_ORDER[(i + 1) % len(SORT_ORDER)]
        self.reverse = self.sort_key in ("cpu", "mem")
        self.rebuild_rows()

    def action_search(self):
        text = self.read_line("Search: ", self.query)
        if text is not None:
            self.query = text.strip()
            self.scroll = 0
            self.rebuild_rows()
    def action_kill(self):
        p = self.selected_process()
        if p is None:
            return
        h, w = self.scr.getmaxyx()
        prompt = f" Kill {p.pid} ({p.name})?  t: SIGTERM   k: SIGKILL   other: cancel"
        self.put(h - 1, 0, prompt.ljust(w), curses.A_REVERSE | curses.A_BOLD)
        self.scr.refresh()

        self.scr.timeout(-1)
        ch = self.scr.getch()
        self.scr.timeout(100)

        if ch in (ord("t"), ord("T")):
            ok, msg = kill_process(p.pid, "TERM")
        elif ch in (ord("k"), ord("K")):
            ok, msg = kill_process(p.pid, "KILL")
        else:
            ok, msg = True, "Cancelled"
        self.set_status(msg, ok)

    def action_renice(self):
        p = self.selected_process()
        if p is None:
            return
        text = self.read_line(
            f"New nice for {p.pid} ({p.name}) [-20..19]: ", str(p.nice))
        if text is None:
            self.set_status("Cancelled")
            return
        try:
            nice = int(text)
        except ValueError:
            self.set_status("Please enter a whole number", False)
            return
        ok, msg = set_priority(p.pid, nice)
        self.set_status(msg, ok)
    def handle_key(self, key):
        if key == -1:
            return
        if key in (ord("q"), ord("Q")):
            self.running = False
        elif key == curses.KEY_UP:
            self.move(-1)
        elif key == curses.KEY_DOWN:
            self.move(1)
        elif key == curses.KEY_PPAGE:
            self.move(-self.view_height())
        elif key == curses.KEY_NPAGE:
            self.move(self.view_height())
        elif key == curses.KEY_HOME:
            self.move(-10 ** 9)
        elif key == curses.KEY_END:
            self.move(10 ** 9)
        elif key == ord("s"):
            if self.tree_mode:
                self.set_status("Sorting is off in tree mode (press t)", False)
            else:
                self.cycle_sort()
        elif key == ord("r"):
            self.reverse = not self.reverse
            self.rebuild_rows()
        elif key == ord("/"):
            self.action_search()
        elif key == 27:
            if self.query:
                self.query = ""
                self.rebuild_rows()
        elif key == ord("t"):
            self.tree_mode = not self.tree_mode
            self.rebuild_rows()
        elif key == ord("k"):
            self.action_kill()
        elif key == ord("n"):
            self.action_renice()


    def run(self):
        self.refresh_data()
        while self.running:
            if time.monotonic() - self.last_refresh >= REFRESH_INTERVAL:
                self.refresh_data()
            self.draw()
            self.handle_key(self.scr.getch())