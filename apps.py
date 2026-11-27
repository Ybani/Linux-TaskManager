import re

from gi.repository import Gio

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


def app_info(app_id):
    if app_id in _info_cache:
        return _info_cache[app_id]
    if app_id == SYSTEM:
        result = (SYSTEM, SYSTEM_ICON)
    else:
        result = None
        for candidate in (app_id, app_id.lower()):
            try:
                info = Gio.DesktopAppInfo.new(f"{candidate}.desktop")
            except Exception:
                info = None
            if info:
                icon = "application-x-executable-symbolic"
                gicon = info.get_icon()
                if isinstance(gicon, Gio.ThemedIcon) and gicon.get_names():
                    icon = gicon.get_names()[0]
                result = (info.get_display_name(), icon)
                break
        if result is None:
            nice = app_id.split(".")[-1].replace("-", " ").replace("_", " ")
            result = (nice[:1].upper() + nice[1:],
                      "application-x-executable-symbolic")
    _info_cache[app_id] = result
    return result