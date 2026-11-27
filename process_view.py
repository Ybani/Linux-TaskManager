import os

import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("Pango", "1.0")
from gi.repository import Adw, Gtk, Pango

import apps
from actions import kill_process

N_CPU = os.cpu_count() or 1
COL_ICON, COL_NAME, COL_USER, COL_CPU, COL_MEM, COL_PID = range(6)


def fmt_mem(mib):
    return f"{mib / 1024:.2f} GiB" if mib >= 1024 else f"{mib:.1f} MiB"


class ProcessView(Gtk.Box):
    """Apps / All Processes list with search and signal buttons."""

    def __init__(self, notify):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.notify = notify
        self.mode = "apps"
        self.query = ""
        self.procs = []
        self.nodes = {}          # key -> [TreeIter, parent key]

        # name, then icon name, user, cpu %, memory MiB, pid (0 = app group row)
        self.store = Gtk.TreeStore(str, str, str, float, float, int)
        self.store.set_sort_column_id(COL_CPU, Gtk.SortType.DESCENDING)
        self.view = Gtk.TreeView(model=self.store, enable_search=False)
        self._add_columns()
        self.view.get_selection().connect("changed", self._on_selection)

        # Top row: Apps | All Processes, and the search box
        self.apps_btn = Gtk.ToggleButton(label="Apps", active=True)
        self.all_btn = Gtk.ToggleButton(label="All Processes", group=self.apps_btn)
        self.apps_btn.connect("toggled", self._on_mode)
        toggles = Gtk.Box(css_classes=["linked"])
        toggles.append(self.apps_btn)
        toggles.append(self.all_btn)
        self.search = Gtk.SearchEntry(placeholder_text="Search processes",
                                      hexpand=True)
        self.search.connect("search-changed", self._on_search)
        top = Gtk.Box(spacing=8)
        top.append(toggles)
        top.append(self.search)
        self.append(top)

        self.append(Gtk.ScrolledWindow(child=self.view, min_content_height=420,
                                       css_classes=["card"]))

        # Bottom row: action buttons
        self.end_btn = Gtk.Button(label="End Process",
                                  css_classes=["destructive-action"])
        self.end_btn.connect("clicked", lambda b: self._act("TERM", "End"))
        kill_btn = Gtk.Button(label="Force Kill")
        kill_btn.connect("clicked",
                         lambda b: self._act("KILL", "Force quit", True))
        pause_btn = Gtk.Button(label="Pause")
        pause_btn.connect("clicked", lambda b: self._act("STOP", "Pause"))
        resume_btn = Gtk.Button(label="Resume")
        resume_btn.connect("clicked", lambda b: self._act("CONT", "Resume"))
        buttons = Gtk.Box(spacing=8, halign=Gtk.Align.END)
        for b in (pause_btn, resume_btn, kill_btn, self.end_btn):
            buttons.append(b)
        self.append(buttons)

    # ---------- columns ----------

    def _add_columns(self):
        icon = Gtk.CellRendererPixbuf(xpad=4)
        text = Gtk.CellRendererText(ellipsize=Pango.EllipsizeMode.END)
        name = Gtk.TreeViewColumn("Name")
        name.pack_start(icon, False)
        name.pack_start(text, True)
        name.add_attribute(icon, "icon-name", COL_ICON)
        name.add_attribute(text, "text", COL_NAME)
        name.set_expand(True)
        name.set_resizable(True)
        name.set_sort_column_id(COL_NAME)
        self.view.append_column(name)

        self._text_column("User", COL_USER, None, 0.0)
        self._text_column("PID", COL_PID, lambda v: str(v) if v else "", 1.0)
        self._text_column("CPU", COL_CPU, lambda v: f"{v:.1f} %", 1.0)
        self._text_column("Memory", COL_MEM, fmt_mem, 1.0)

    def _text_column(self, title, col_id, fmt, xalign):
        renderer = Gtk.CellRendererText(xalign=xalign, xpad=6)
        column = Gtk.TreeViewColumn(title, renderer, text=col_id)
        if fmt:
            def show(col, cell, model, it, data, col_id=col_id, fmt=fmt):
                cell.set_property("text", fmt(model.get_value(it, col_id)))
            column.set_cell_data_func(renderer, show)
        column.set_alignment(xalign)
        column.set_sort_column_id(col_id)
        self.view.append_column(column)

    # ---------- feeding data ----------

    def update(self, procs):
        """Called every second with processes whose cpu_percent is filled in."""
        self.procs = procs
        apps.prune({p.pid for p in procs})
        self.refresh()

    def refresh(self):
        want = self._build_apps() if self.mode == "apps" else self._build_all()
        added = self._apply(want)
        if added and self.query:
            self.view.expand_all()

    def _match(self, p, group_name=""):
        q = self.query
        if not q:
            return True
        return (q in p.name.lower() or q in p.cmdline.lower()
                or q in str(p.pid) or q in p.user.lower()
                or q in group_name.lower())

    @staticmethod
    def _proc_values(p):
        return ["", p.name, p.user, p.cpu_percent / N_CPU,
                p.mem_rss_kb / 1024, p.pid]

    def _build_all(self):
        """Process tree: a process sits under its parent."""
        procs = [p for p in self.procs if self._match(p)]
        pids = {p.pid for p in procs}
        want = {}
        for p in procs:
            # PID 1 and 2 (init, kernel threads) would swallow everything,
            # so their children are shown at the top level instead.
            nested = p.ppid in pids and p.ppid not in (0, 1, 2) and p.ppid != p.pid
            parent = ("p", p.ppid) if nested else None
            want[("p", p.pid)] = (parent, self._proc_values(p))
        return want

    def _build_apps(self):
        groups = {}
        for p in self.procs:
            gid = apps.group_of(p.pid)
            if self._match(p, apps.app_info(gid)[0]):
                groups.setdefault(gid, []).append(p)
        want = {}
        for gid, members in groups.items():
            name, icon = apps.app_info(gid)
            gkey = ("g", gid)
            want[gkey] = (None, [icon, name, "",
                                 sum(p.cpu_percent for p in members) / N_CPU,
                                 sum(p.mem_rss_kb for p in members) / 1024, 0])
            for p in members:
                want[("p", p.pid)] = (gkey, self._proc_values(p))
        return want

    def _apply(self, want):
        """Update the tree in place so expansion, selection and scroll survive."""
        nodes = self.nodes

        # 1. Remove rows that vanished or moved to another parent
        gone = {k for k, (it, parent) in nodes.items()
                if k not in want or want[k][0] != parent}

        def under_gone(key):
            parent = nodes[key][1]
            while parent is not None:
                if parent in gone:
                    return True
                parent = nodes[parent][1] if parent in nodes else None
            return False

        for k in gone:
            if not under_gone(k):          # removing a parent removes its subtree
                self.store.remove(nodes[k][0])
        for k in gone:
            nodes.pop(k, None)
        changed = True
        while changed:                      # forget children of removed rows
            changed = False
            for k, (it, parent) in list(nodes.items()):
                if parent is not None and parent not in nodes:
                    del nodes[k]
                    changed = True

        # 2. Add new rows, parents before children
        added = set()
        pending = [k for k in want if k not in nodes]
        while pending:
            rest = []
            for k in pending:
                parent_key, values = want[k]
                if parent_key is None:
                    parent_iter = None
                elif parent_key in nodes:
                    parent_iter = nodes[parent_key][0]
                else:
                    rest.append(k)
                    continue
                nodes[k] = [self.store.append(parent_iter, values), parent_key]
                added.add(k)
            if len(rest) == len(pending):
                break
            pending = rest

        # 3. Refresh values of existing rows (only the ones that changed)
        for k, (parent_key, values) in want.items():
            if k in added or k not in nodes:
                continue
            it = nodes[k][0]
            for col, value in enumerate(values):
                if self.store.get_value(it, col) != value:
                    self.store.set_value(it, col, value)
        return bool(added)

    # ---------- user interaction ----------

    def _on_mode(self, button):
        self.mode = "apps" if self.apps_btn.get_active() else "all"
        self.store.clear()
        self.nodes.clear()
        self.refresh()

    def _on_search(self, entry):
        self.query = entry.get_text().strip().lower()
        if self.procs:
            self.refresh()

    def _on_selection(self, selection):
        model, it = selection.get_selected()
        is_group = it is not None and model.get_value(it, COL_PID) == 0
        self.end_btn.set_label("End App" if is_group else "End Process")

    def _selection(self):
        """Return (pids, name, is_group) for the selected row."""
        model, it = self.view.get_selection().get_selected()
        if it is None:
            return [], "", False
        name = model.get_value(it, COL_NAME)
        pid = model.get_value(it, COL_PID)
        if pid:
            return [pid], name, False
        pids = []                           # an app row: all of its processes
        child = model.iter_children(it)
        while child is not None:
            pids.append(model.get_value(child, COL_PID))
            child = model.iter_next(child)
        return pids, name, True

    def _act(self, sig, verb, needs_confirm=False):
        pids, name, is_group = self._selection()
        if not pids:
            self.notify("Select a process or an app first")
            return
        if is_group and name == apps.SYSTEM:
            self.notify("Pick individual processes inside System Processes")
            return

        def run():
            done, msg = 0, ""
            for pid in pids:
                ok, msg = kill_process(pid, sig)
                done += ok
            if len(pids) == 1:
                self.notify(msg)
            else:
                self.notify(f"{verb} {name}: {done} of {len(pids)} processes")

        if needs_confirm or (is_group and sig == "TERM"):
            self._confirm(f"{verb} {name}?",
                          "Unsaved data may be lost.", verb, run)
        else:
            run()

    def _confirm(self, heading, body, label, callback):
        if not hasattr(Adw, "AlertDialog"):      # older libadwaita: no dialog
            callback()
            return
        dialog = Adw.AlertDialog(heading=heading, body=body)
        dialog.add_response("cancel", "Cancel")
        dialog.add_response("ok", label)
        dialog.set_response_appearance("ok", Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.set_default_response("cancel")
        dialog.set_close_response("cancel")
        dialog.connect("response", lambda d, r: callback() if r == "ok" else None)
        dialog.present(self.get_root())