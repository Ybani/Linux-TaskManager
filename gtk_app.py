import os
import shutil
import sys
from collector import get_processes
from process_view import ProcessView

_dirs = [p for p in os.environ.get("XDG_DATA_DIRS", "").split(":") if p]
for _extra in ("/usr/share", "/usr/local/share", "/var/lib/snapd/desktop",
               "/var/lib/flatpak/exports/share",
               os.path.expanduser("~/.local/share/flatpak/exports/share")):
    if _extra not in _dirs and os.path.isdir(_extra):
        _dirs.append(_extra)
os.environ["XDG_DATA_DIRS"] = ":".join(_dirs)
import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, GLib, Gtk

from graph import Graph
from sensors import (RateMonitor, cpu_temperature, disk_capacity,
                     interface_kind, read_battery, read_gpus,
                     read_pressure, read_temperatures)
from stats import CpuMonitor, read_meminfo

BLUE = (0.21, 0.52, 0.89)
PINK = (0.75, 0.22, 0.58)
RED = (0.88, 0.11, 0.14)
ORANGE = (0.90, 0.45, 0.05)
TEAL = (0.15, 0.64, 0.64)
YELLOW = (0.90, 0.70, 0.08)
GREEN = (0.20, 0.65, 0.30)
EMBER = (0.80, 0.30, 0.20)

CSS = ".big-number { font-size: 44px; font-weight: 800; }"


def fmt_rate(b):
    if b < 1024:
        return f"{b:.0f} B/s"
    for unit in ("KiB/s", "MiB/s", "GiB/s"):
        b /= 1024
        if b < 1024 or unit == "GiB/s":
            return f"{b:.1f} {unit}"


def fmt_hours(h):
    minutes = int(h * 60)
    return f"{minutes // 60} h {minutes % 60:02d} min"


class Panel:

    def __init__(self, key, title, colors, max_value=None, min_scale=1.0):
        self.key, self.title = key, title

        # Sidebar card
        self.mini = Graph(colors, max_value, min_scale, height=44)
        self.card_value = Gtk.Label(xalign=0, css_classes=["caption", "dim-label"])
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3,
                       margin_top=8, margin_bottom=8,
                       margin_start=8, margin_end=8)
        card.append(Gtk.Label(label=title, xalign=0, css_classes=["heading"]))
        card.append(self.card_value)
        card.append(self.mini)
        self.row = Gtk.ListBoxRow(child=card)
        self.row.set_name(key)

        # Detail page
        self.big = Gtk.Label(xalign=0, css_classes=["big-number"])
        self.sub = Gtk.Label(xalign=0, wrap=True, css_classes=["dim-label"])
        self.graph = Graph(colors, max_value, min_scale, height=240)
        self.graph.set_margin_top(12)
        self.extra = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12,
                             margin_top=12)
        self.page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6,
                            margin_top=24, margin_bottom=24,
                            margin_start=24, margin_end=24)
        self.page.append(Gtk.Label(label=title, xalign=0,
                                   css_classes=["heading"]))
        for widget in (self.big, self.sub, self.graph, self.extra):
            self.page.append(widget)

    def update(self, values, big, sub, card):
        self.mini.push(*values)
        self.graph.push(*values)
        self.big.set_text(big)
        self.sub.set_text(sub)
        self.card_value.set_text(card)


class ResourcesWindow(Adw.ApplicationWindow):
    def __init__(self, app):
        super().__init__(application=app, title="Resources",
                         default_width=1000, default_height=720)
        self.cpu = CpuMonitor()
        self.rates = RateMonitor()
        self.panels = {}
        self.gpus, self.gpu_keys = [], []
        self.net_keys = {}
        self.temp_rows = {}
        self.bat_rows = {}
        self.psi_rows = {}
        self.tick_count = 0

        self.stack = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE)
        self.sidebar = Gtk.ListBox(css_classes=["navigation-sidebar"])
        self.sidebar.connect("row-selected", self.on_select)
        self.build_panels()
        self.build_layout()

        self.sidebar.select_row(self.sidebar.get_row_at_index(0))
        self.tick()
        GLib.timeout_add_seconds(1, self.tick)

    def toast(self, text):
        self.toasts.add_toast(Adw.Toast.new(text))

    def add(self, panel):
        self.panels[panel.key] = panel
        self.sidebar.append(panel.row)
        self.stack.add_named(panel.page, panel.key)

    def build_panels(self):
        self.add(Panel("cpu", "Processor", [BLUE], max_value=100))
        self.panels["cpu"].graph.set_content_height(150)  # leave room for the list
        self.proc_view = ProcessView(self.toast)
        self.panels["cpu"].extra.append(self.proc_view)
        self.core_tiles = []
        flow = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE,
                           homogeneous=True, min_children_per_line=2,
                           max_children_per_line=4,
                           column_spacing=8, row_spacing=8)
        for i in range(os.cpu_count() or 1):
            label = Gtk.Label(label=f"Core {i + 1}", xalign=0,
                              css_classes=["caption", "dim-label"])
            graph = Graph([BLUE], 100, height=44)
            tile = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            tile.append(label)
            tile.append(graph)
            flow.append(tile)
            self.core_tiles.append((label, graph))
        self.panels["cpu"].extra.prepend(Gtk.Expander(label="Per-core usage",
                                                      child=flow))
        self.add(Panel("mem", "Memory", [PINK], max_value=100))

        if read_pressure():
            self.add(Panel("psi", "Pressure", [BLUE, PINK, ORANGE], None, 10.0))
            note = Gtk.Label(
                xalign=0, wrap=True, css_classes=["dim-label"],
                label="Pressure stall information from the kernel: how much of "
                      "the time programs were stuck waiting instead of working. "
                      "Near 0 % is healthy; sustained values above roughly 10 % "
                      "usually mean the system feels slow.")
            self.psi_list = Gtk.ListBox(css_classes=["boxed-list"],
                                        selection_mode=Gtk.SelectionMode.NONE)
            self.panels["psi"].extra.append(note)
            self.panels["psi"].extra.append(self.psi_list)

        self.gpus = read_gpus()
        for i, gpu in enumerate(self.gpus):
            key = f"gpu{i}"
            self.add(Panel(key, gpu["name"], [RED], max_value=100))
            self.gpu_keys.append(key)

        size_gb = disk_capacity() / 1e9
        self.add(Panel("disk", f"{size_gb:.0f} GB Drive", [ORANGE], max_value=100))
        self.space_label = Gtk.Label(xalign=0, css_classes=["dim-label"])
        self.panels["disk"].extra.append(self.space_label)

        for name in self.rates.net_rates:
            if interface_kind(name) == "Ethernet":
                continue
            key = f"net:{name}"
            title = f"{interface_kind(name)} ({name})"
            self.add(Panel(key, title, [TEAL, YELLOW], None, 10 * 1024))
            self.net_keys[name] = key

        if read_battery():
            self.add(Panel("battery", "Battery", [GREEN], max_value=100))
            self.bat_list = Gtk.ListBox(
                css_classes=["boxed-list"],
                selection_mode=Gtk.SelectionMode.NONE)
            self.panels["battery"].extra.append(self.bat_list)

        if read_temperatures():
            self.add(Panel("temp", "Temperature", [EMBER], max_value=100))
            self.temp_list = Gtk.ListBox(
                css_classes=["boxed-list"],
                selection_mode=Gtk.SelectionMode.NONE)
            self.panels["temp"].extra.append(self.temp_list)

    def build_layout(self):
        side_scroll = Gtk.ScrolledWindow(child=self.sidebar, vexpand=True)
        side_view = Adw.ToolbarView(content=side_scroll)
        side_view.add_top_bar(Adw.HeaderBar())
        side_page = Adw.NavigationPage(child=side_view, title="Resources")

        clamp = Adw.Clamp(maximum_size=780, child=self.stack)
        content_scroll = Gtk.ScrolledWindow(child=clamp, vexpand=True)
        content_view = Adw.ToolbarView(content=content_scroll)
        content_view.add_top_bar(Adw.HeaderBar())
        self.content_page = Adw.NavigationPage(child=content_view, title="Details")

        split = Adw.NavigationSplitView(sidebar=side_page,
                                        content=self.content_page)
        split.set_min_sidebar_width(240)
        split.set_max_sidebar_width(300)
        self.toasts = Adw.ToastOverlay(child=split)
        self.set_content(self.toasts)

    def on_select(self, listbox, row):
        if row is None:
            return
        key = row.get_name()
        self.stack.set_visible_child_name(key)
        self.content_page.set_title(self.panels[key].title)

    PSI_ROWS = (
        ("cpu", "Processor", "Programs ready to run but waiting for a free core"),
        ("memory", "Memory", "Programs stalled reclaiming memory or reading swap"),
        ("io", "Disk I/O", "Programs blocked waiting for the disk"),
    )

    def update_pressure_rows(self, psi):
        for resource, title, subtitle in self.PSI_ROWS:
            some = psi[resource]["some"]
            text = (f"{some['avg10']:.1f} % now   ·   {some['avg60']:.1f} % 1 min"
                    f"   ·   {some['avg300']:.1f} % 5 min")
            full = psi[resource].get("full")
            if full and resource != "cpu":
                text += f"\nall programs stalled at once: {full['avg10']:.1f} %"
            if resource not in self.psi_rows:
                row = Adw.ActionRow(title=title, subtitle=subtitle)
                label = Gtk.Label(justify=Gtk.Justification.RIGHT)
                row.add_suffix(label)
                self.psi_list.append(row)
                self.psi_rows[resource] = label
            self.psi_rows[resource].set_text(text)

    def update_battery_rows(self, bat):
        rows = []
        if bat["health"] is not None:
            text = f"{bat['health']:.0f} %"
            if bat["full_wh"] and bat["design_wh"]:
                text += f"   ({bat['full_wh']:.1f} of {bat['design_wh']:.1f} Wh when new)"
            rows.append(("Health", "Capacity compared to when it was new", text))
        if bat["cycles"] is not None:
            rows.append(("Charge cycles", "", f"{bat['cycles']:.0f}"))
        if bat["voltage_v"] is not None:
            rows.append(("Voltage", "", f"{bat['voltage_v']:.2f} V"))
        if bat["charge_limit"] is not None:
            rows.append(("Charge limit", "Stops charging at this level",
                         f"{bat['charge_limit']:.0f} %"))
        if bat["model"] or bat["technology"]:
            rows.append(("Battery", bat["technology"] or "", bat["model"] or "—"))
        for title, subtitle, value in rows:
            if title not in self.bat_rows:
                row = Adw.ActionRow(title=title, subtitle=subtitle)
                label = Gtk.Label()
                row.add_suffix(label)
                self.bat_list.append(row)
                self.bat_rows[title] = label
            self.bat_rows[title].set_text(value)

    def tick(self):
        self.tick_count += 1
        P = self.panels

        cpu = self.cpu.system_cpu_percent()
        temps = read_temperatures()
        cpu_t = cpu_temperature(temps)
        sub = f"{os.cpu_count()} logical processors"
        if cpu_t is not None:
            sub += f"   ·   {cpu_t:.0f} °C"
        P["cpu"].update([cpu], f"{cpu:.0f} %", sub, f"{cpu:.0f} %")
        for i, ((label, graph), (user, nice, kern, _other)) in enumerate(
                zip(self.core_tiles, self.cpu.core_usage())):
            core_pct = (user + nice + kern) * 100
            graph.push(core_pct)
            label.set_text(f"Core {i + 1}  ·  {core_pct:.0f} %")
        # Sample every tick so CPU% always covers exactly one second, even
        # right after coming back to this page; only redraw when it is shown.
        procs = get_processes()
        self.cpu.update_process_cpu(procs)
        if self.stack.get_visible_child_name() == "cpu":
            self.proc_view.update(procs)

        m = read_meminfo()
        total = m["MemTotal"]
        used = total - m["MemAvailable"]
        pct = used / total * 100
        sub = f"{used / 1048576:.1f} GiB of {total / 1048576:.1f} GiB used"
        swap_total = m["SwapTotal"]
        if swap_total:
            swap_used = swap_total - m["SwapFree"]
            sub += (f"   ·   Swap {swap_used / 1048576:.1f} / "
                    f"{swap_total / 1048576:.1f} GiB")
        P["mem"].update([pct], f"{pct:.0f} %", sub, f"{pct:.0f} %")

        if self.tick_count % 2 == 1:
            self.gpus = read_gpus()
        for key, gpu in zip(self.gpu_keys, self.gpus):
            parts = []
            if gpu["temp_c"] is not None:
                parts.append(f"{gpu['temp_c']:.0f} °C")
            if gpu["mem_total_mb"]:
                parts.append(f"VRAM {gpu['mem_used_mb']:.0f} / "
                             f"{gpu['mem_total_mb']:.0f} MB")
            pct = gpu["percent"]
            P[key].update([pct], f"{pct:.0f} %", "   ·   ".join(parts),
                          f"{pct:.0f} %")

        r = self.rates
        r.update()
        P["disk"].update(
            [r.disk_busy], f"{r.disk_busy:.0f} %",
            f"Read {fmt_rate(r.disk_read)}   ·   Write {fmt_rate(r.disk_write)}",
            f"{r.disk_busy:.0f} %")
        d_total, d_used, _free = shutil.disk_usage("/")
        self.space_label.set_text(
            f"System partition (/): {d_used / 1e9:.1f} GB of {d_total / 1e9:.1f} GB used")

        for name, key in self.net_keys.items():
            down, up = r.net_rates.get(name, (0.0, 0.0))
            P[key].update([down, up], f"↓ {fmt_rate(down)}", f"↑ {fmt_rate(up)}",
                          f"↓ {fmt_rate(down)}   ↑ {fmt_rate(up)}")

        if "psi" in P:
            psi = read_pressure()
            if psi:
                now = [psi[r]["some"]["avg10"] for r in ("cpu", "memory", "io")]
                P["psi"].update(
                    now, f"{max(now):.1f} %",
                    "Share of the last 10 seconds that programs spent stalled. "
                    "Blue: CPU, pink: memory, orange: disk I/O",
                    f"CPU {now[0]:.1f} · Mem {now[1]:.1f} · I/O {now[2]:.1f} %")
                self.update_pressure_rows(psi)

        if "battery" in P:
            bat = read_battery()
            if bat:
                sub = bat["status"]
                if bat["power_w"]:
                    sub += f"   ·   {bat['power_w']:.1f} W"
                if bat["hours_left"] is not None:
                    verb = "to full" if bat["status"] == "Charging" else "left"
                    sub += f"   ·   {fmt_hours(bat['hours_left'])} {verb}"
                P["battery"].update([bat["percent"]], f"{bat['percent']} %",
                                    sub, f"{bat['percent']} %")
                self.update_battery_rows(bat)

        if "temp" in P:
            hottest = max(c for _, _, c in temps)
            shown = cpu_t if cpu_t is not None else hottest
            P["temp"].update([shown], f"{shown:.0f} °C",
                             f"Hottest sensor: {hottest:.0f} °C", f"{shown:.0f} °C")
            for chip, label, celsius in temps:
                key = (chip, label)
                if key not in self.temp_rows:
                    row = Adw.ActionRow(title=label, subtitle=chip)
                    value = Gtk.Label()
                    row.add_suffix(value)
                    self.temp_list.append(row)
                    self.temp_rows[key] = value
                self.temp_rows[key].set_text(f"{celsius:.0f} °C")

        return True


class App(Adw.Application):
    def __init__(self):
        super().__init__(application_id="dev.taskmgr.Resources")

    def do_activate(self):
        provider = Gtk.CssProvider()
        try:
            provider.load_from_string(CSS)
        except AttributeError:
            provider.load_from_data(CSS.encode())
        Gtk.StyleContext.add_provider_for_display(
            Gdk.Display.get_default(), provider,
            Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        ResourcesWindow(self).present()


if __name__ == "__main__":
    sys.exit(App().run(sys.argv))
