"""Native VTE terminal drawer for the user's local shell."""
import os
from pathlib import Path
import gi
gi.require_version("Gtk","4.0")
from gi.repository import Gtk,GLib,Gio,Gdk
from backend import DATA
from qol_ui import accessible
Vte=None
try:
    gi.require_version("Vte","3.91")
    from gi.repository import Vte
except (ImportError,ValueError):
    # Prefer the distribution-provided typelib; retain the pre-package source
    # launcher's compatibility fallback for users with an older local setup.
    try:
        gi.require_version("GIRepository","3.0")
        from gi.repository import GIRepository
        local=DATA/"typelibs"
        if local.is_dir():GIRepository.Repository.dup_default().prepend_search_path(str(local))
        gi.require_version("Vte","3.91")
        from gi.repository import Vte
    except (ImportError,ValueError,AttributeError):
        pass

class TerminalPanel(Gtk.Box):
    def __init__(self,owner):
        super().__init__(orientation=Gtk.Orientation.VERTICAL,spacing=0)
        self.owner=owner;self.project=Path.home();self.shell_project=None
        self.pid=None;self.starting=False;self.cancel=None
        self.add_css_class("terminal-drawer")
        self.grip=Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        self.grip.add_css_class("terminal-grip")
        self.grip.set_cursor_from_name("row-resize")
        self.grip.set_tooltip_text("Drag to resize terminal height (Up/Down when focused)")
        self.grip.set_focusable(True);accessible(self.grip,"Resize terminal drawer","Use Up and Down arrow keys.")
        bar=Gtk.Box();bar.add_css_class("terminal-grip-bar")
        bar.set_size_request(56,4);bar.set_halign(Gtk.Align.CENTER);bar.set_valign(Gtk.Align.CENTER)
        bar.set_hexpand(True);self.grip.append(bar);self.append(self.grip)
        resize_keys=Gtk.EventControllerKey.new()
        def resize_key(_ctrl,key,_code,_mods):
            if key==Gdk.KEY_Up:owner.resize_terminal(self.body_height+24);return True
            if key==Gdk.KEY_Down:owner.resize_terminal(self.body_height-24);return True
            return False
        resize_keys.connect("key-pressed",resize_key);self.grip.add_controller(resize_keys)
        self.body_height=225;self.terminal_scroll=None
        header=Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL,spacing=3)
        header.add_css_class("wb-term-header")
        self.title=Gtk.Label(label="Terminal",xalign=0,hexpand=True,ellipsize=3)
        self.title.add_css_class("wb-sb-meta");header.append(self.title)
        def action(icon,tip,callback):
            b=Gtk.Button(icon_name=icon,tooltip_text=tip);b.add_css_class("flat");accessible(b,tip)
            b.connect("clicked",callback);header.append(b);return b
        self.start=action("media-playback-start-symbolic","Start shell in selected workspace",lambda *_:self.spawn())
        self.copy=action("edit-copy-symbolic","Copy terminal selection",lambda *_:self.term.copy_clipboard_format(Vte.Format.TEXT) if self.term else None)
        self.paste=action("edit-paste-symbolic","Paste into terminal",lambda *_:self.term.paste_clipboard() if self.term else None)
        action("window-new-symbolic","Open external terminal",self.open_external)
        action("pan-down-symbolic","Collapse terminal",lambda *_:owner.set_terminal_visible(False))
        self.append(header)
        self.term=None
        if Vte:
            self.term=Vte.Terminal();accessible(self.term,"Integrated terminal","Local interactive shell. Use Ctrl+Shift+C and Ctrl+Shift+V to copy and paste.")
            self.term.set_scrollback_lines(getattr(owner,"preferences",{}).get("scrollback",5000))
            self.term.set_mouse_autohide(True)
            self.refresh_palette()
            self.term.set_vexpand(True);self.term.set_hexpand(True)
            self.term.connect("child-exited",self.exited)
            keys=Gtk.EventControllerKey.new();keys.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
            keys.connect("key-pressed",self.keypress);self.term.add_controller(keys)
            sc=Gtk.ScrolledWindow();sc.set_policy(Gtk.PolicyType.NEVER,Gtk.PolicyType.AUTOMATIC)
            sc.set_min_content_height(self.body_height);sc.set_propagate_natural_height(False)
            sc.set_child(self.term);self.append(sc);self.terminal_scroll=sc
        else:
            msg=Gtk.Label(label="Native VTE bindings unavailable. Use the external terminal button.",wrap=True,xalign=0)
            self.append(msg);self.start.set_sensitive(False);self.copy.set_sensitive(False);self.paste.set_sensitive(False)
            self.grip.set_visible(False)
        self.update_title()
    def refresh_palette(self,dark=None):
        if not self.term:return
        try:
            from gi.repository import Adw
            from ui_theme import palette as theme_palette
            if dark is None:dark=Adw.StyleManager.get_default().get_dark()
            p=theme_palette(dark)
            def rgba(spec):
                c=Gdk.RGBA();c.parse(spec);return c
            self.term.set_colors(rgba(p["fg"]),rgba(p["code_bg"]),[rgba(h) for h in p["ansi"]])
            self.term.set_color_cursor(rgba(p["accent"]))
            self.term.set_color_cursor_foreground(rgba(p["accent_fg"]))
        except Exception:
            pass
    def set_body_height(self,height):
        self.body_height=int(height)
        if self.terminal_scroll:self.terminal_scroll.set_min_content_height(self.body_height)
    def keypress(self,_keys,key,_code,mods):
        mask=Gdk.ModifierType.CONTROL_MASK|Gdk.ModifierType.SHIFT_MASK
        if mods&mask==mask:
            if key in (Gdk.KEY_C,Gdk.KEY_c):self.term.copy_clipboard_format(Vte.Format.TEXT);return True
            if key in (Gdk.KEY_V,Gdk.KEY_v):self.term.paste_clipboard();return True
        return False
    def open_external(self,*_):
        try:self.owner.terminal(cwd=self.project)
        except Exception as e:self.owner.set_status(str(e))
    def set_project(self,path):
        self.project=Path(path);self.update_title()
    def update_title(self):
        if self.shell_project and (self.pid or self.starting):
            suffix=" · previous workspace (exit, then start new shell)" if self.shell_project!=self.project else ""
            text="Terminal · "+str(self.shell_project)+suffix
        else:text="Terminal · "+str(self.project)+" · shell stopped"
        self.title.set_text(text);self.title.set_tooltip_text(text+"\nLocal user shell; separate from Codex permissions.")
    def show_shell(self):
        if self.term and not self.pid and not self.starting:self.spawn()
        if self.term:self.term.grab_focus()
    def spawn(self):
        if not self.term or self.starting or self.pid:return
        self.starting=True;self.shell_project=self.project;self.cancel=Gio.Cancellable()
        self.start.set_sensitive(False);self.update_title()
        shell=os.environ.get("SHELL") or "/bin/bash"
        if not os.path.isabs(shell) or not os.access(shell,os.X_OK):shell="/bin/bash"
        def done(_terminal,pid,error,*_data):
            self.starting=False;self.cancel=None
            if error or pid<=0:
                self.pid=None;self.start.set_sensitive(True)
                self.title.set_text("Terminal could not start: "+str(error))
                return
            self.pid=pid;self.update_title()
        try:
            self.term.spawn_async(Vte.PtyFlags.DEFAULT,str(self.shell_project),[shell],None,
                                  GLib.SpawnFlags.DEFAULT,None,None,5000,self.cancel,done,None)
        except Exception as e:
            self.starting=False;self.cancel=None;self.start.set_sensitive(True)
            self.title.set_text("Terminal could not start: "+str(e))
    def exited(self,_term,_status):
        self.pid=None;self.update_title();self.start.set_sensitive(True)
    def close(self):
        if self.cancel:self.cancel.cancel()
