import re

import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
from gi.repository import Gdk, Gio, Gtk

SYSTEM = "System Processes"
SYSTEM_ICON = "application-x-addon-symbolic"
LAUNCHERS = {"gnome", "kde", "flatpak", "snap", "xfce"}

_group_cache = {}
_info_cache = {}


def _unescape(text):
    return re.sub(r"\\x([0-9a-fA-F]{2})", lambda m: chr(int(m.group(1), 16)), text)


def _app_id_from_unit(part):
    name = re.sub(r"\.(scope|service|slice)$", "", part)
    if name.startswith("app-"):
        name = name[4:]
    elif name.startswith("snap."):
        name = name.split(".")[1]
    name = name.split("@")[0]
    tokens = name.split("-")
    if len(tokens) > 1 and tokens[0] in LAUNCHERS:
        tokens = tokens[1:]
    if len(tokens) > 1 and re.fullmatch(r"\d+|[0-9a-f]{8,}", tokens[-1]):
        tokens = tokens[:-1]
    return _unescape("-".join(tokens))


def _read_group(pid):
    try:
        with open(f"/proc/{pid}/cgroup") as f:
            line = f.readline().strip()
    except OSError:
        return None
    for part in line.split("::", 1)[-1].split("/"):
        if part.startswith(("app-", "snap.")):
            return _app_id_from_unit(part)
    return None


def group_of(pid):
    if pid not in _group_cache:
        _group_cache[pid] = _read_group(pid) or SYSTEM
    return _group_cache[pid]


def prune(alive_pids):
    for pid in list(_group_cache):
        if pid not in alive_pids:
            del _group_cache[pid]

def find_desktop(app_id):
    for candidate in dict.fromkeys((app_id, app_id.lower())):
        try:
            info = Gio.DesktopAppInfo.new(f"{candidate}.desktop")
        except Exception:
            info = None
        if info:
            return info
    try:
        for group in Gio.DesktopAppInfo.search(app_id):
            for desktop_id in group:
                info = Gio.DesktopAppInfo.new(desktop_id)
                if info:
                    return info
    except Exception:
        pass
    return None


def _icon_for(app_id, info):
    theme = Gtk.IconTheme.get_for_display(Gdk.Display.get_default())
    if info is not None:
        icon = info.get_icon()
        if icon is not None:
            themed = isinstance(icon, Gio.ThemedIcon)
            if not themed or not hasattr(theme, "has_gicon") or theme.has_gicon(icon):
                return icon                  # file icons and known theme icons
    for name in (app_id, app_id.lower(), app_id.split(".")[-1].lower()):
        if theme.has_icon(name):
            return Gio.ThemedIcon.new(name)
    return Gio.ThemedIcon.new("application-x-executable")


def app_info(app_id):
    if app_id in _info_cache:
        return _info_cache[app_id]
    if app_id == SYSTEM:
        result = (SYSTEM, Gio.ThemedIcon.new(SYSTEM_ICON))
    else:
        info = find_desktop(app_id)
        if info:
            name = info.get_display_name()
        else:
            nice = app_id.split(".")[-1].replace("-", " ").replace("_", " ")
            name = nice[:1].upper() + nice[1:]
        result = (name, _icon_for(app_id, info))
    _info_cache[app_id] = result
    return result