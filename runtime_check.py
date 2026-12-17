"""Local, read-only dependency check; no sign-in, network or GUI startup."""
import importlib
import shutil
from release_info import VERSION, TESTED_CODEX_VERSION
from backend import locate_codex, DATA

def check_dependencies():
    print("Codex Workbench "+VERSION)
    failed=False
    try:
        import gi
    except ImportError:
        print("MISSING: python3-gi")
        return 1
    for namespace,version,package in (("Gtk","4.0","gir1.2-gtk-4.0"),("Adw","1","gir1.2-adw-1"),("Vte","3.91","gir1.2-vte-3.91")):
        try:
            gi.require_version(namespace,version)
            importlib.import_module("gi.repository."+namespace)
            print("OK: "+namespace+" "+version)
        except (ImportError,ValueError):
            # Source-mode compatibility for the existing user-local GTK4 VTE typelib.
            if namespace=="Vte" and (DATA/"typelibs"/"Vte-3.91.typelib").is_file():
                try:
                    gi.require_version("GIRepository","3.0")
                    from gi.repository import GIRepository
                    GIRepository.Repository.dup_default().prepend_search_path(str(DATA/"typelibs"))
                    gi.require_version("Vte","3.91")
                    importlib.import_module("gi.repository.Vte")
                    print("OK: Vte 3.91 (legacy user-local typelib)")
                    continue
                except (ImportError,ValueError,AttributeError):
                    pass
            print("MISSING: "+package);failed=True
    for module,package in (("markdown_it","python3-markdown-it"),("pygments","python3-pygments")):
        try:importlib.import_module(module);print("OK: "+package)
        except ImportError:print("MISSING: "+package);failed=True
    if shutil.which("git"):print("OK: Git")
    else:print("MISSING: git");failed=True
    for name,present in (("Codex CLI",bool(locate_codex())),("Node.js",bool(shutil.which("node"))),
                         ("npm",bool(shutil.which("npm"))),("GitHub CLI",bool(shutil.which("gh"))),
                         ("Ptyxis",bool(shutil.which("ptyxis")))):
        print(("OK: " if present else "OPTIONAL / not detected: ")+name)
    print("Validated app-server CLI version: "+TESTED_CODEX_VERSION+" (use Getting Started for sign-in)")
    return int(failed)
