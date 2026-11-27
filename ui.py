import curses
import os
import time

from actions import (build_tree, kill_process, search_processes,
                     set_priority, sort_processes)
from collector import get_processes
from stats import CpuMonitor, format_uptime, get_system_stats, read_meminfo

REFRESH_INTERVAL = 1.0

SORT_ORDER = ["cpu", "mem", "pid", "name", "user", "state", "nice", "pri"]
SORT_LABELS = {"cpu": "CPU %", "mem": "Memory", "pid": "PID", "name": "Name",
               "user": "User", "state": "State", "nice": "Nice",
               "pri": "Priority"}

# title, width (0 = rest of the line), alignment, sort key
COLUMNS = [
    ("PID",      7, ">", "pid"),
    ("USER",    10, "<", "user"),
    ("PRI",      4, ">", "pri"),
    ("NI",       4, ">", "nice"),
    ("S",        2, "<", "state"),
    ("CPU%",     6, ">", "cpu"),
    ("MEM(MB)",  9, ">", "mem"),
    ("COMMAND",  0, "<", "name"),
]

BUTTONS = [
    ("F1", "Help", "help"), ("F3", "Search", "search"),
    ("F5", "Tree", "tree"), ("F6", "Sort", "sort"),
    ("F7", "Nice", "nice"), ("F9", "Signal", "kill"),
    ("F10", "Quit", "quit"),
]

KEYMAP = {
    ord("q"): "quit", ord("Q"): "quit", curses.KEY_F10: "quit",
    ord("h"): "help", ord("?"): "help", curses.KEY_F1: "help",
    ord("/"): "search", curses.KEY_F3: "search",
    ord("t"): "tree", curses.KEY_F5: "tree",
    curses.KEY_F6: "sort",
    ord("n"): "nice", curses.KEY_F7: "nice",
    ord("k"): "kill", curses.KEY_F9: "kill",
    ord("s"): "cycle", ord("r"): "reverse",
}

SIGNAL_MENU = [
    ("TERM", "SIGTERM (15)  terminate politely"),
    ("KILL", "SIGKILL (9)   force kill"),
    ("STOP", "SIGSTOP (19)  pause the process"),
    ("CONT", "SIGCONT (18)  resume the process"),
    ("HUP",  "SIGHUP  (1)   hang up / reload"),
    ("INT",  "SIGINT  (2)   interrupt"),
]

HELP_LINES = [
    "MOUSE",
    "  Click a column title   sort by it (click again to reverse)",
    "  Click a row            select it",
    "  Right-click a row      signal menu",
    "  Mouse wheel            scroll",
    "  Click the bottom bar   run that action",
    "",
    "KEYBOARD",
    "  Up Down PgUp PgDn Home End   move",
    "  F3 or /    search (Esc clears the filter)",
    "  F5 or t    process tree",
    "  F6         sort menu     (s cycles, r reverses)",
    "  F7 or n    change nice value",
    "  F9 or k    signal menu (TERM, KILL, STOP, CONT...)",
    "  F10 or q   quit",
    "",
    "STATES",
    "  R running   S sleeping   D disk wait   T stopped   Z zombie",
    "",
    "Press any key to close",
]

PAIR_GREEN, PAIR_YELLOW, PAIR_RED, PAIR_CYAN, PAIR_BLUE, PAIR_MAGENTA = range(1, 7)
PAIR_HEADER, PAIR_SORTED, PAIR_SEL = 7, 8, 9

# Mouse wheel events (ncurses 6 values used as a fallback)
WHEEL_UP = getattr(curses, "BUTTON4_PRESSED", 0x10000)
WHEEL_DOWN = getattr(curses, "BUTTON5_PRESSED", 0x200000)
LEFT_CLICK = curses.BUTTON1_PRESSED | curses.BUTTON1_CLICKED
RIGHT_CLICK = curses.BUTTON3_PRESSED | curses.BUTTON3_CLICKED


def col(pair):
    return curses.color_pair(pair)


def init_colors():
    curses.use_default_colors()
    pairs = [
        (PAIR_GREEN, curses.COLOR_GREEN, -1),
        (PAIR_YELLOW, curses.COLOR_YELLOW, -1),
        (PAIR_RED, curses.COLOR_RED, -1),
        (PAIR_CYAN, curses.COLOR_CYAN, -1),
        (PAIR_BLUE, curses.COLOR_BLUE, -1),
        (PAIR_MAGENTA, curses.COLOR_MAGENTA, -1),
        (PAIR_HEADER, curses.COLOR_BLACK, curses.COLOR_GREEN),
        (PAIR_SORTED, curses.COLOR_WHITE, curses.COLOR_BLUE),
        (PAIR_SEL, curses.COLOR_BLACK, curses.COLOR_CYAN),
    ]
    for pair, fg, bg in pairs:
        curses.init_pair(pair, fg, bg)


def level_attr(fraction):
    if fraction < 0.5:
        return col(PAIR_GREEN)
    if fraction < 0.8:
        return col(PAIR_YELLOW)
    return col(PAIR_RED)


def column_spans():
    spans, x = [], 0
    for _title, width, _align, key in COLUMNS:
        spans.append((x, width, key))
        x += width + 1
    return spans


class TaskManagerUI:
    def __init__(self, stdscr):
        self.scr = stdscr
        self.monitor = CpuMonitor()

        self.procs = []
        self.rows = []
        self.stats = None
        self.cores = []
        self.meminfo = {}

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
        self.button_spans = []
        self.running = True

        self._setup_curses()


    def _setup_curses(self):
        try:
            curses.curs_set(0)
        except curses.error:
            pass
        init_colors()
        self.scr.keypad(True)
        self.scr.timeout(100)
        curses.mousemask(curses.ALL_MOUSE_EVENTS)
        curses.mouseinterval(0)          # report presses immediately


    def refresh_data(self):
        procs = get_processes()
        self.monitor.update_process_cpu(procs)
        self.stats = get_system_stats(self.monitor, len(procs))
        self.cores = self.monitor.core_usage()
        self.meminfo = read_meminfo()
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
        self.status = (text, col(PAIR_GREEN if ok else PAIR_RED))
        self.status_until = time.monotonic() + 4.0


    def use_aggregate(self):
        h, w = self.scr.getmaxyx()
        return not self.cores or h < 22 or w < 80

    def core_rows(self):
        if self.use_aggregate():
            return 1
        return min((len(self.cores) + 1) // 2, 8)    # at most 16 cores shown

    def header_lines(self):
        return self.core_rows() + 2      # core rows + Mem/Swap row + info row

    def table_top(self):
        return self.header_lines() + 1

    def view_height(self):
        return max(1, self.scr.getmaxyx()[0] - self.table_top() - 1)


    def put(self, y, x, text, attr=0):
        """Safe addstr: never raises, never writes past the edge."""
        h, w = self.scr.getmaxyx()
        if y < 0 or y >= h or x < 0 or x >= w - 1:
            return
        try:
            self.scr.addnstr(y, x, text, w - x - 1, attr)
        except curses.error:
            pass

    def meter(self, y, x, width, label, parts, text):
        inner = width - 7 - len(text)
        if inner < 4:
            return
        self.put(y, x, f"{label:<4}", col(PAIR_CYAN) | curses.A_BOLD)
        self.put(y, x + 4, "[", curses.A_BOLD)
        pos, used = x + 5, 0
        for fraction, attr in parts:
            n = min(int(fraction * inner + 0.5), inner - used)
            if n > 0:
                self.put(y, pos, "|" * n, attr | curses.A_BOLD)
                pos += n
                used += n
        self.put(y, x + 5 + inner, "]", curses.A_BOLD)
        self.put(y, x + 7 + inner, text)

    def draw(self):
        self.scr.erase()
        h, w = self.scr.getmaxyx()
        self.button_spans = []
        if h < 10 or w < 60:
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
        half = w // 2 if w >= 80 else w
        rows = self.core_rows()

        # CPU: one bar per core, or a single aggregate bar on small screens
        if self.use_aggregate():
            frac = s.cpu_percent / 100
            self.meter(0, 0, half - 1, "CPU",
                       [(frac, level_attr(frac))], f"{s.cpu_percent:.1f}%")
        else:
            for i, (user, nice, kern, other) in enumerate(self.cores[:rows * 2]):
                column, row = divmod(i, rows)
                parts = [(user, col(PAIR_GREEN)), (nice, col(PAIR_BLUE)),
                         (kern, col(PAIR_RED)), (other, col(PAIR_MAGENTA))]
                total = (user + nice + kern + other) * 100
                self.meter(row, column * half, half - 1, str(i + 1),
                           parts, f"{total:.1f}%")

        # Memory (green used, blue buffers, yellow cache) and swap
        m = self.meminfo
        total = m.get("MemTotal", 1) or 1
        buffers = m.get("Buffers", 0)
        cache = m.get("Cached", 0) + m.get("SReclaimable", 0)
        used = max(0, total - m.get("MemFree", 0) - buffers - cache)
        parts = [(used / total, col(PAIR_GREEN)),
                 (buffers / total, col(PAIR_BLUE)),
                 (cache / total, col(PAIR_YELLOW))]
        self.meter(rows, 0, half - 1, "Mem", parts,
                   f"{used / 1024:.0f}/{total / 1024:.0f}M")
        if w >= 80:
            st, su = s.swap_total_kb, s.swap_used_kb
            frac = su / st if st else 0
            self.meter(rows, half, half - 1, "Swp",
                       [(frac, col(PAIR_RED))],
                       f"{su / 1024:.0f}/{st / 1024:.0f}M")

        # Info line
        running = sum(1 for p in self.procs if p.state == "R")
        info = (f"Tasks: {s.task_count}, {running} running   "
                f"Load: {s.load_avg[0]:.2f} {s.load_avg[1]:.2f} "
                f"{s.load_avg[2]:.2f}   Uptime: {format_uptime(s.uptime_s)}")
        self.put(rows + 1, 0, info, curses.A_BOLD)
        x = len(info) + 3
        if self.tree_mode:
            self.put(rows + 1, x, "[TREE]", col(PAIR_CYAN) | curses.A_BOLD)
            x += 9
        if self.query:
            self.put(rows + 1, x, f"Filter: '{self.query}'",
                     col(PAIR_YELLOW) | curses.A_BOLD)

    def draw_table(self, w):
        y0 = self.header_lines()
        top = self.table_top()

        # Column titles: clickable, sorted column highlighted with an arrow
        self.put(y0, 0, " " * w, col(PAIR_HEADER))
        arrow = "▼" if self.reverse else "▲"
        for (title, width, align, key), (x0, _w, _k) in zip(COLUMNS, column_spans()):
            active = key == self.sort_key and not self.tree_mode
            text = title + (arrow if active else "")
            if width:
                text = f"{text:{align}{width}}"
            attr = (col(PAIR_SORTED) | curses.A_BOLD) if active else col(PAIR_HEADER)
            self.put(y0, x0, text, attr)

        # Keep the selected row visible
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
            self.draw_row(top + i, w, p, prefix, p.pid == self.selected_pid)

    def draw_row(self, y, w, p, prefix, selected):
        sel = col(PAIR_SEL)
        if selected:
            self.put(y, 0, " " * w, sel)

        def style(pair=None, bold=False):
            if selected:
                return sel
            return (col(pair) if pair else 0) | (curses.A_BOLD if bold else 0)

        mem_total = self.stats.mem_total_kb if self.stats else 1
        share = p.mem_rss_kb / mem_total if mem_total else 0
        cpu = p.cpu_percent
        cpu_pair = (PAIR_RED if cpu >= 50 else PAIR_YELLOW if cpu >= 15
                    else PAIR_GREEN if cpu >= 1 else None)
        mem_pair = PAIR_RED if share >= 0.10 else PAIR_YELLOW if share >= 0.03 else None
        nice_pair = PAIR_RED if p.nice < 0 else PAIR_BLUE if p.nice > 0 else None
        state_pair = {"R": PAIR_GREEN, "D": PAIR_RED, "Z": PAIR_RED,
                      "T": PAIR_YELLOW}.get(p.state)

        cells = [
            (f"{p.pid:>7}", style()),
            (f"{p.user[:10]:<10}", style(PAIR_RED if p.user == "root" else None)),
            (f"{p.priority:>4}", style()),
            (f"{p.nice:>4}", style(nice_pair)),
            (f"{p.state:<2}", style(state_pair, True)),
            (f"{cpu:>6.1f}", style(cpu_pair)),
            (f"{p.mem_rss_kb / 1024:>9.1f}", style(mem_pair)),
        ]
        spans = column_spans()
        for (text, attr), (x0, _w, _k) in zip(cells, spans):
            self.put(y, x0, text, attr)

        x = spans[-1][0]
        self.put(y, x, prefix, style(PAIR_CYAN))
        x += len(prefix)
        cmd = p.cmdline
        if cmd.startswith("["):
            self.put(y, x, cmd, style(PAIR_BLUE))
        else:
            exe, _, args = cmd.partition(" ")
            base = os.path.basename(exe)
            dirpart = exe[:len(exe) - len(base)]
            self.put(y, x, dirpart, style())
            x += len(dirpart)
            self.put(y, x, base, style(PAIR_GREEN, True))
            x += len(base)
            if args:
                self.put(y, x, " " + args, style())

    def draw_footer(self, h, w):
        y = h - 1
        if self.status and time.monotonic() < self.status_until:
            text, attr = self.status
            self.put(y, 0, (" " + text).ljust(w), attr | curses.A_BOLD)
            return
        x = 0
        for key, label, name in BUTTONS:
            end = x + len(key) + 7
            if end >= w:
                break
            self.put(y, x, key, curses.A_BOLD)
            self.put(y, x + len(key), f"{label:<7}", col(PAIR_SEL))
            self.button_spans.append((x, end, name))
            x = end + 1


    def popup_menu(self, title, items, start=0):
        """Centered menu. Returns the chosen index, or None if cancelled."""
        h, w = self.scr.getmaxyx()
        width = min(w - 2, max(len(title) + 4, max(len(i) for i in items) + 6))
        height = min(h - 2, len(items) + 4)
        top, left = (h - height) // 2, (w - width) // 2
        win = curses.newwin(height, width, top, left)
        win.keypad(True)
        sel = start
        while True:
            try:
                win.erase()
                win.box()
                win.addnstr(0, 2, f" {title} ", width - 4, curses.A_BOLD)
                for i, item in enumerate(items[:height - 4]):
                    attr = col(PAIR_SEL) if i == sel else 0
                    win.addnstr(2 + i, 2, f" {item} ".ljust(width - 4),
                                width - 4, attr)
            except curses.error:
                pass
            win.refresh()
            ch = win.getch()
            if ch == curses.KEY_UP:
                sel = (sel - 1) % len(items)
            elif ch == curses.KEY_DOWN:
                sel = (sel + 1) % len(items)
            elif ch in (10, 13, curses.KEY_ENTER):
                return sel
            elif ch in (27, ord("q")):
                return None
            elif ch == curses.KEY_MOUSE:
                try:
                    _id, mx, my, _z, bstate = curses.getmouse()
                except curses.error:
                    continue
                if bstate & LEFT_CLICK:
                    row = my - top - 2
                    if left < mx < left + width - 1 and 0 <= row < len(items):
                        return row
                    return None          # click outside closes the menu

    def show_help(self):
        h, w = self.scr.getmaxyx()
        width = min(w - 2, max(len(l) for l in HELP_LINES) + 4)
        height = min(h - 2, len(HELP_LINES) + 2)
        win = curses.newwin(height, width, (h - height) // 2, (w - width) // 2)
        win.keypad(True)
        try:
            win.box()
            win.addnstr(0, 2, " Help ", width - 4, curses.A_BOLD)
            for i, line in enumerate(HELP_LINES[:height - 2]):
                attr = curses.A_BOLD if line.isupper() else 0
                win.addnstr(1 + i, 2, line, width - 4, attr)
        except curses.error:
            pass
        win.refresh()
        win.getch()

    def read_line(self, prompt, initial=""):
        buf = list(initial)
        try:
            curses.curs_set(1)
        except curses.error:
            pass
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
                if ch == curses.KEY_MOUSE:
                    try:
                        curses.getmouse()
                    except curses.error:
                        pass
                elif ch in ("\x7f", "\b", curses.KEY_BACKSPACE):
                    if buf:
                        buf.pop()
                elif isinstance(ch, str) and ch.isprintable():
                    buf.append(ch)
        finally:
            try:
                curses.curs_set(0)
            except curses.error:
                pass
            self.scr.timeout(100)


    def do(self, name):
        if name == "quit":
            self.running = False
        elif name == "help":
            self.show_help()
        elif name == "search":
            self.action_search()
        elif name == "tree":
            self.tree_mode = not self.tree_mode
            self.rebuild_rows()
        elif name == "sort":
            self.action_sort_menu()
        elif name == "cycle":
            if self.tree_mode:
                self.set_status("Sorting is off in tree mode (press t)", False)
            else:
                i = SORT_ORDER.index(self.sort_key)
                self.sort_key = SORT_ORDER[(i + 1) % len(SORT_ORDER)]
                self.reverse = self.sort_key in ("cpu", "mem")
                self.rebuild_rows()
        elif name == "reverse":
            self.reverse = not self.reverse
            self.rebuild_rows()
        elif name == "nice":
            self.action_renice()
        elif name == "kill":
            self.action_kill()

    def action_search(self):
        text = self.read_line("Search: ", self.query)
        if text is not None:
            self.query = text.strip()
            self.scroll = 0
            self.rebuild_rows()

    def action_sort_menu(self):
        items = [SORT_LABELS[k] for k in SORT_ORDER]
        idx = self.popup_menu("Sort by", items, SORT_ORDER.index(self.sort_key))
        if idx is not None:
            self.tree_mode = False
            self.sort_key = SORT_ORDER[idx]
            self.reverse = self.sort_key in ("cpu", "mem")
            self.rebuild_rows()

    def action_kill(self):
        p = self.selected_process()
        if p is None:
            return
        idx = self.popup_menu(f"Signal {p.pid} ({p.name[:18]})",
                              [label for _, label in SIGNAL_MENU])
        if idx is None:
            self.set_status("Cancelled")
            return
        ok, msg = kill_process(p.pid, SIGNAL_MENU[idx][0])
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


    def sort_by_x(self, mx):
        for x0, width, key in column_spans():
            end = x0 + width + 1 if width else 10 ** 6
            if x0 <= mx < end:
                was_tree = self.tree_mode
                self.tree_mode = False
                if key == self.sort_key and not was_tree:
                    self.reverse = not self.reverse
                else:
                    self.sort_key = key
                    self.reverse = key in ("cpu", "mem")
                self.rebuild_rows()
                return

    def handle_mouse(self):
        try:
            _id, mx, my, _z, bstate = curses.getmouse()
        except curses.error:
            return
        if bstate & WHEEL_UP:
            self.move(-3)
            return
        if bstate & WHEEL_DOWN:
            self.move(3)
            return
        left = bstate & LEFT_CLICK
        right = bstate & RIGHT_CLICK
        if not (left or right):
            return

        h, _w = self.scr.getmaxyx()
        top = self.table_top()
        if my == h - 1 and left:
            for x0, x1, name in self.button_spans:
                if x0 <= mx < x1:
                    self.do(name)
                    return
        elif my == self.header_lines() and left:
            self.sort_by_x(mx)
        elif top <= my < top + self.view_height():
            idx = self.scroll + (my - top)
            if idx < len(self.rows):
                self.selected_pid = self.rows[idx][0].pid
                self.last_index = idx
                if right:
                    self.action_kill()

    def handle_key(self, key):
        if key == -1:
            return
        if key == curses.KEY_MOUSE:
            self.handle_mouse()
        elif key == curses.KEY_RESIZE:
            self.scr.clear()
        elif key in KEYMAP:
            self.do(KEYMAP[key])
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
        elif key == 27:                          # Esc clears the filter
            if self.query:
                self.query = ""
                self.rebuild_rows()


    def run(self):
        self.refresh_data()
        while self.running:
            if time.monotonic() - self.last_refresh >= REFRESH_INTERVAL:
                try:
                    self.refresh_data()
                except Exception as e:           # keep the UI alive
                    self.last_refresh = time.monotonic()
                    self.set_status(f"Refresh failed: {e}", False)
            self.draw()
            self.handle_key(self.scr.getch())