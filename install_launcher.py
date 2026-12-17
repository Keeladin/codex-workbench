#!/usr/bin/python3
"""Install Workbench's desktop launcher and scalable icon for the current user."""
import argparse
import os
import shutil
import subprocess
import sys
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


def refresh_icon_cache(icons):
    """Refresh only the current user's hicolor theme, including after removal."""
    if not icons.is_dir():
        return
    tool = shutil.which("gtk-update-icon-cache") or shutil.which("gtk4-update-icon-cache")
    if not tool:
        print("GTK icon cache tool unavailable. The desktop icon may need a manual refresh.", file=sys.stderr)
        return
    try:
        subprocess.run([tool, "--force", "--ignore-theme-index", str(icons)], check=True)
    except (OSError, subprocess.CalledProcessError) as exc:
        print(f"Could not refresh the user icon cache at {icons}: {exc}", file=sys.stderr)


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
        # Older versions removed the SVG without invalidating its cached path.
        # Running --remove again must repair those profiles as well.
        refresh_icon_cache(icons)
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

    refresh_icon_cache(icons)
    print(f"Installed {launcher}\nInstalled {icon}")


if __name__ == "__main__":
    main()
