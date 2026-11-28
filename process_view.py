import os

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("Pango", "1.0")
from gi.repository import Adw, Gdk, Gio, GLib, GObject, Gtk, Pango

import apps
import details
from actions import kill_process, set_priority

N_CPU = os.cpu_count() or 1
COL_ICON, COL_NAME, COL_USER, COL_CPU, COL_MEM, COL_PID = range(6)


def fmt_mem(mib):
    return f"{mib / 1024:.2f} GiB" if mib >= 1024 else f"{mib:.1f} MiB"


class ProcessView(Gtk.Box):

    def __init__(self, notify):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.notify = notify
        self.mode = "apps"
        self.query = ""
        self.procs = []
        self.nodes = {}

        self.store = Gtk.TreeStore(GObject.TYPE_OBJECT, str, str, float, float, int)
        self.store.set_sort_column_id(COL_CPU, Gtk.SortType.DESCENDING)
        self.view = Gtk.TreeView(model=self.store, enable_search=False)
        self._add_columns()
        self.view.get_selection().connect("changed", self._on_selection)
        self._build_menu()
        click = Gtk.GestureClick(button=3)
        click.connect("pressed", self._on_right_click)
        self.view.add_controller(click)
        self.view.connect("row-activated", self._on_row_activated)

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

    def _add_columns(self):
        icon = Gtk.CellRendererPixbuf(xpad=4)
        text = Gtk.CellRendererText(ellipsize=Pango.EllipsizeMode.END)
        name = Gtk.TreeViewColumn("Name")
        name.pack_start(icon, False)
        name.pack_start(text, True)
        name.add_attribute(icon, "gicon", COL_ICON)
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
    def _proc_values(p, icon=None):
        return [icon, p.name, p.user, p.cpu_percent / N_CPU,
                p.mem_rss_kb / 1024, p.pid]

    def _build_all(self):
        procs = [p for p in self.procs if self._match(p)]
        pids = {p.pid for p in procs}
        want = {}
        for p in procs:
            nested = p.ppid in pids and p.ppid not in (0, 1, 2) and p.ppid != p.pid
            parent = ("p", p.ppid) if nested else None
            gid = apps.group_of(p.pid)
            icon = None if gid == apps.SYSTEM else apps.app_info(gid)[1]
            want[("p", p.pid)] = (parent, self._proc_values(p, icon))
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
        nodes = self.nodes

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
            if not under_gone(k):
                self.store.remove(nodes[k][0])
        for k in gone:
            nodes.pop(k, None)
        changed = True
        while changed:
            changed = False
            for k, (it, parent) in list(nodes.items()):
                if parent is not None and parent not in nodes:
                    del nodes[k]
                    changed = True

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

        for k, (parent_key, values) in want.items():
            if k in added or k not in nodes:
                continue
            it = nodes[k][0]
            for col in range(1, len(values)):
                if self.store.get_value(it, col) != values[col]:
                    self.store.set_value(it, col, values[col])
        return bool(added)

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
        model, it = self.view.get_selection().get_selected()
        if it is None:
            return [], "", False
        name = model.get_value(it, COL_NAME)
        pid = model.get_value(it, COL_PID)
        if pid:
            return [pid], name, False
        pids = []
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

    # ---------- context menu ----------

    def _build_menu(self):
        self.actions = Gio.SimpleActionGroup()
        for name, callback in (
                ("pause", lambda: self._act("STOP", "Pause")),
                ("resume", lambda: self._act("CONT", "Resume")),
                ("end", lambda: self._act("TERM", "End")),
                ("kill", lambda: self._act("KILL", "Force quit", True)),
                ("nice", self._ask_priority),
                ("details", self._show_details),
        ):
            action = Gio.SimpleAction.new(name, None)
            action.connect("activate", lambda a, p, cb=callback: cb())
            self.actions.add_action(action)
        self.view.insert_action_group("proc", self.actions)

        self.menu = Gio.Menu()
        for items in (
                (("Pause", "proc.pause"), ("Resume", "proc.resume")),
                (("End", "proc.end"), ("Force Kill", "proc.kill")),
                (("Change Priority…", "proc.nice"), ("Details…", "proc.details")),
        ):
            section = Gio.Menu()
            for label, action_name in items:
                section.append(label, action_name)
            self.menu.append_section(None, section)

    def _on_right_click(self, gesture, n_press, x, y):
        bx, by = self.view.convert_widget_to_bin_window_coords(int(x), int(y))
        hit = self.view.get_path_at_pos(bx, by)
        if hit is None:
            return
        self.view.get_selection().select_path(hit[0])
        _pids, _name, is_group = self._selection()
        self.actions.lookup_action("details").set_enabled(not is_group)

        popover = Gtk.PopoverMenu.new_from_model(self.menu)
        popover.set_parent(self.view)
        popover.set_has_arrow(False)
        rect = Gdk.Rectangle()
        rect.x, rect.y, rect.width, rect.height = int(x), int(y), 1, 1
        popover.set_pointing_to(rect)
        popover.connect("closed", lambda p: GLib.idle_add(p.unparent))
        popover.popup()

    def _on_row_activated(self, view, path, column):
        model = view.get_model()
        if model.get_value(model.get_iter(path), COL_PID):
            self._show_details()  # double-click a process
        elif view.row_expanded(path):  # double-click an app row
            view.collapse_row(path)
        else:
            view.expand_row(path, False)

    # ---------- priority and details ----------

    def _ask_priority(self):
        pids, name, is_group = self._selection()
        if not pids:
            self.notify("Select a process or an app first")
            return
        if is_group and name == apps.SYSTEM:
            self.notify("Pick individual processes inside System Processes")
            return
        if not hasattr(Adw, "AlertDialog"):
            self.notify("Changing priority needs libadwaita 1.5 or newer")
            return

        by_pid = {p.pid: p for p in self.procs}
        current = by_pid[pids[0]].nice if pids[0] in by_pid else 0

        scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, -20, 19, 1)
        scale.set_digits(0)
        scale.set_value(current)
        scale.set_draw_value(True)
        scale.set_value_pos(Gtk.PositionType.TOP)
        scale.set_size_request(320, -1)
        scale.add_mark(-20, Gtk.PositionType.BOTTOM, "Highest")
        scale.add_mark(0, Gtk.PositionType.BOTTOM, "Normal")
        scale.add_mark(19, Gtk.PositionType.BOTTOM, "Lowest")

        dialog = Adw.AlertDialog(
            heading=f"Priority of {name}",
            body="Lower numbers get more CPU time. Raising a priority "
                 "above normal needs administrator rights.")
        dialog.set_extra_child(scale)
        dialog.add_response("cancel", "Cancel")
        dialog.add_response("apply", "Apply")
        dialog.set_response_appearance("apply", Adw.ResponseAppearance.SUGGESTED)
        dialog.set_default_response("apply")
        dialog.set_close_response("cancel")

        def on_response(dlg, response):
            if response != "apply":
                return
            nice = int(scale.get_value())
            results = [set_priority(pid, nice) for pid in pids]
            if len(pids) == 1:
                self.notify(results[0][1])
            else:
                done = sum(1 for ok, _ in results if ok)
                self.notify(f"Priority {nice} applied to {done} of {len(pids)} processes")

        dialog.connect("response", on_response)
        dialog.present(self.get_root())

    def _show_details(self):
        pids, name, is_group = self._selection()
        if is_group or not pids:
            self.notify("Select a single process to see its details")
            return
        data = details.get_details(pids[0])
        if data is None:
            self.notify("That process no longer exists")
            return
        DetailsWindow(self.get_root(), name, pids[0], data).present()

    def _confirm(self, heading, body, label, callback):
        if not hasattr(Adw, "AlertDialog"):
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

    class DetailsWindow(Adw.Window):
        def __init__(self, parent, name, pid, sections):
            super().__init__(transient_for=parent, modal=True,
                             default_width=520, default_height=640,
                             title=f"{name} ({pid})")
            page = Adw.PreferencesPage()
            for heading, rows in sections:
                group = Adw.PreferencesGroup(title=heading)
                for label, value in rows:
                    group.add(Adw.ActionRow(
                        title=GLib.markup_escape_text(str(label)),
                        subtitle=GLib.markup_escape_text(str(value)),
                        subtitle_selectable=True))
                page.add(group)

            view = Adw.ToolbarView(content=page)
            view.add_top_bar(Adw.HeaderBar())
            self.set_content(view)

            keys = Gtk.EventControllerKey()
            keys.connect("key-pressed", self._on_key)
            self.add_controller(keys)

        def _on_key(self, controller, keyval, keycode, state):
            if keyval == Gdk.KEY_Escape:
                self.close()
                return True
            return False