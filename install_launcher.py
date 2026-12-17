#!/usr/bin/python3
"""Install Workbench's desktop launcher and scalable icon for the current user."""
import argparse
import os
import shutil
import subprocess
from pathlib import Path

from gi.repository import GLib

from release_info import APP_ID, ICON_NAME
ROOT = Path(__file__).resolve().parent


def exec_quote(value):
    """Quote an argument for the desktop-entry Exec field (not a shell)."""
    escaped = str(value).replace("%", "%%")
    for character in ('\\', '"', '$', '`'):
        escaped = escaped.replace(character, "\\" + character)
    return '"' + escaped + '"'


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--remove",action="store_true",help="Remove only the source launcher/icon belonging to this checkout; never remove app data")
    args=parser.parse_args()
    data = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share")
    icons = data / "icons/hicolor"
    icon = icons / "scalable/apps" / (ICON_NAME + ".svg")
    launcher = data / "applications" / (APP_ID + ".desktop")
    if args.remove:
        if launcher.is_symlink() or icon.is_symlink():
            raise SystemExit("Refusing to remove symlink launcher/icon; inspect manually.")
        if launcher.exists():
            entry=GLib.KeyFile()
            entry.load_from_file(str(launcher),GLib.KeyFileFlags.NONE)
            expected="/usr/bin/python3 "+exec_quote(ROOT/"workbench.py")
            if entry.get_string("Desktop Entry","Exec")!=expected:
                raise SystemExit("Existing launcher differs from this checkout; inspect manually.")
            launcher.unlink()
        if icon.is_file() and icon.read_bytes()==(ROOT/"assets"/icon.name).read_bytes():
            icon.unlink()
        print("Source launcher removed if present; application data preserved.")
        return
    icon.parent.mkdir(parents=True, exist_ok=True)
    launcher.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(ROOT / "assets" / icon.name, icon)

    entry = GLib.KeyFile()
    group = "Desktop Entry"
    for key, value in {
        "Type": "Application",
        "Name": "Codex Workbench",
        "Comment": "Native local Codex engineering workspace",
        "Exec": "/usr/bin/python3 " + exec_quote(ROOT / "workbench.py"),
        "Icon": ICON_NAME,
    }.items():
        entry.set_string(group, key, value)
    entry.set_string_list(group, "Categories", ["Development", "IDE"])
    entry.set_boolean(group, "Terminal", False)
    entry.set_boolean(group, "StartupNotify", True)
    launcher.write_text(entry.to_data()[0], encoding="utf-8")

    cache = shutil.which("gtk-update-icon-cache")
    if cache:
        subprocess.run([cache, "--force", "--ignore-theme-index", str(icons)],
                       check=False)
    print(f"Installed {launcher}\nInstalled {icon}")


if __name__ == "__main__":
    main()
