#!/usr/bin/python3
"""Codex Workbench 0.1 — native GTK4 desktop client."""
import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gtk, Gdk, Gio, GLib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import threading
from backend import DATA, CLI_PREFIX, locate_codex, run, Rpc
from catalog import STARTER, discover
from model_catalog import normalize_models, preferred_model, selected_options
from inspector_views import FileExplorer, GitInspector
from chat_markdown import configure_markdown, insert_markdown
from permission_policy import (SANDBOX_MODES, APPROVAL_POLICIES, REVIEWABLE,
    COMMAND_APPROVAL, FILE_APPROVAL, PERMISSION_APPROVAL, turn_permissions, approval_preview)

VERSION = "0.1.6"
HOME = Path.home()
PROJECTS = HOME / "Workspace/Projects"
STATE = DATA / "workspaces.json"
LAYOUT_STATE = DATA / "layout.json"
DOCS = "https://learn.chatgpt.com/docs/developer-commands?surface=cli"
CSS = b"""
window { background: @window_bg_color; }
.sidebar { background: @sidebar_bg_color; }
.inspector { background: @sidebar_bg_color; }
.inspector-tabs > button { min-width: 0; padding: 6px 8px; }
.section-label { font-weight: 700; font-size: 11px; letter-spacing: 1px; opacity: .72; }
.heading { font-size: 19px; font-weight: 650; }
.statusbar { padding: 6px 12px; background: @headerbar_bg_color; }
.composer { padding: 12px; border-radius: 12px; background: @card_bg_color; }
.message-composer { padding: 8px; border-radius: 14px; background: @card_bg_color; border: 1px solid alpha(@window_fg_color, 0.12); }
textview.prompt-input, textview.prompt-input text { background-color: transparent; }
.composer-toolbar { margin-top: 2px; }
.composer-toolbar .permission-write { color: @warning_color; font-weight: 600; }
.turn-settings { padding: 14px; }

.command { font-family: monospace; font-size: 12px; font-weight: 600; }
.transcript { padding: 12px; }
.brand { color: @accent_color; font-weight: 700; }
"""
def label(text="", css=None, wrap=False):
    w = Gtk.Label(label=text, xalign=0)
    w.set_wrap(wrap)
    if css: w.add_css_class(css)
    return w

def box(orientation=Gtk.Orientation.VERTICAL, spacing=8, margin=0):
    w = Gtk.Box(orientation=orientation, spacing=spacing)
    for setter in (w.set_margin_top,w.set_margin_bottom,w.set_margin_start,w.set_margin_end):
        setter(margin)
    return w

def button(text, callback, tooltip=None, icon=None):
    w = Gtk.Button(label=text) if not icon else Gtk.Button(icon_name=icon)
    w.connect("clicked", callback)
    if tooltip: w.set_tooltip_text(tooltip)
    return w

def scroll(child):
    w = Gtk.ScrolledWindow()
    w.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
    w.set_child(child)
    w.set_vexpand(True)
    return w

def clear_list(widget):
    while (child := widget.get_first_child()):
        widget.remove(child)

def safe_project(p):
    return p.is_dir() and not p.name.startswith(".")

class Workbench(Adw.ApplicationWindow):
    def __init__(self, app):
        super().__init__(application=app, title="Codex Workbench")
        self.set_default_size(1440, 900)
        self.rpc = None
        self.ready = False
        self.pending = {}
        self.thread_id = None
        self.turn_id = None
        self.busy = False
        self.stream_segments = {}
        self.executable = locate_codex()
        self.auth_state = "unknown"
        self.auth_generation = 0
        self.projects = []
        self.project = HOME
        self.catalog = list(STARTER)
        self.models=[]
        self.efforts=[]
        self.updating_picker=False
        self.approvals={}
        self.reviewed_request_ids=set()
        self.review_items={}
        self.active_approval_policy="never"
        self.active_sandbox_mode="read-only"
        self.session_data = []
        self.build()
        self.connect("close-request", self.quit_client)
        self.load_projects()
        self.refresh_reference()
        self.check_cli(connect_after=True)

    def build(self):
        root = box(spacing=0)
        self.set_content(root)
        head = Adw.HeaderBar()
        title = Adw.WindowTitle(title="Codex Workbench", subtitle="Local engineering workspace · "+VERSION)
        head.set_title_widget(title)
        self.left_toggle=Gtk.ToggleButton(icon_name="sidebar-show-symbolic")
        self.left_toggle.set_tooltip_text("Toggle workspace drawer (Ctrl+B)")
        head.pack_start(self.left_toggle)
        head.pack_start(button("Getting Started", self.open_wizard, "Install, sign in and verify Codex"))
        self.connect_btn = button("Connect Codex", self.connect_codex, "Connect to local app-server")
        head.pack_end(self.connect_btn)
        head.pack_end(button("", self.open_docs, "Official Codex commands", "help-browser-symbolic"))
        self.right_toggle=Gtk.ToggleButton(icon_name="sidebar-show-right-symbolic")
        self.right_toggle.set_tooltip_text("Toggle inspector drawer (Ctrl+Shift+B)")
        head.pack_end(self.right_toggle)
        root.append(head)
        self.left_drawer=Adw.OverlaySplitView()
        self.left_drawer.set_vexpand(True)
        self.left_drawer.set_min_sidebar_width(235)
        self.left_drawer.set_max_sidebar_width(310)
        self.left_drawer.set_sidebar_width_fraction(0.21)
        self.left_drawer.set_collapsed(False)
        root.append(self.left_drawer)
        side=box(margin=10);side.add_css_class("sidebar")
        self.left_drawer.set_sidebar(side)
        row = box(Gtk.Orientation.HORIZONTAL)
        heading=label("WORKSPACES","section-label"); heading.set_hexpand(True); row.append(heading)
        row.append(button("",self.add_project,"Open an additional project","folder-open-symbolic"))
        side.append(row)
        self.project_list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.SINGLE)
        self.project_list.add_css_class("navigation-sidebar")
        self.project_list.connect("row-selected",self.select_project)
        side.append(scroll(self.project_list))
        row = box(Gtk.Orientation.HORIZONTAL)
        h=label("SESSIONS","section-label");h.set_hexpand(True);row.append(h)
        row.append(button("", self.refresh_sessions, "Refresh saved sessions", "view-refresh-symbolic"))
        side.append(row)
        self.session_list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.SINGLE)
        self.session_list.add_css_class("navigation-sidebar")
        self.session_list.connect("row-activated", self.resume_session)
        side.append(scroll(self.session_list))
        self.new_btn=button("New session",self.new_session,"Start a new session with the selected sandbox and approval policy")
        side.append(self.new_btn)
        self.right_drawer=Adw.OverlaySplitView()
        self.right_drawer.set_sidebar_position(Gtk.PackType.END)
        self.right_drawer.set_min_sidebar_width(340)
        self.right_drawer.set_max_sidebar_width(450)
        self.right_drawer.set_sidebar_width_fraction(0.30)
        self.right_drawer.set_collapsed(False)
        self.left_drawer.set_content(self.right_drawer)
        center=box(margin=16);center.set_hexpand(True)
        self.right_drawer.set_content(center)
        self.project_title=label("Workspace","heading");center.append(self.project_title)
        self.project_path=label(str(HOME),"dim-label",True);center.append(self.project_path)
        self.transcript=Gtk.TextView(editable=False,cursor_visible=False,wrap_mode=Gtk.WrapMode.WORD_CHAR)
        self.transcript.add_css_class("transcript")
        self.transcript.set_top_margin(10);self.transcript.set_bottom_margin(10)
        self.transcript.set_left_margin(14);self.transcript.set_right_margin(14)
        self.buffer=self.transcript.get_buffer()
        self.buffer.create_tag("speaker",weight=700)
        self.buffer.create_tag("dim",foreground="#8b98a8")
        configure_markdown(self.buffer)
        center.append(scroll(self.transcript))
        self.composer=box(margin=6,spacing=4);self.composer.add_css_class("message-composer")
        composer=self.composer
        # Compact, growing input: the message takes priority over controls.
        self.prompt=Gtk.TextView(wrap_mode=Gtk.WrapMode.WORD_CHAR)
        self.prompt.add_css_class("prompt-input")
        self.prompt.set_top_margin(6);self.prompt.set_bottom_margin(6)
        self.prompt.set_left_margin(8);self.prompt.set_right_margin(8)
        prompt_scroll=Gtk.ScrolledWindow()
        prompt_scroll.set_policy(Gtk.PolicyType.NEVER,Gtk.PolicyType.AUTOMATIC)
        prompt_scroll.set_min_content_height(60)
        prompt_scroll.set_max_content_height(165)
        prompt_scroll.set_propagate_natural_height(True)
        prompt_scroll.set_child(self.prompt)
        prompt_overlay=Gtk.Overlay()
        prompt_overlay.set_child(prompt_scroll)
        self.prompt_placeholder=label("Ask Codex…","dim-label")
        self.prompt_placeholder.set_halign(Gtk.Align.START)
        self.prompt_placeholder.set_valign(Gtk.Align.START)
        self.prompt_placeholder.set_margin_start(8)
        self.prompt_placeholder.set_margin_top(6)
        self.prompt_placeholder.set_can_target(False)
        prompt_overlay.add_overlay(self.prompt_placeholder)
        composer.append(prompt_overlay)

        # One understated button opens all four turn settings.
        ctr=box(Gtk.Orientation.HORIZONTAL,spacing=6);ctr.add_css_class("composer-toolbar")
        self.settings_btn=Gtk.MenuButton(label="Session default",has_frame=False)
        self.settings_btn.set_direction(Gtk.ArrowType.UP)
        self.settings_btn.set_always_show_arrow(True)
        self.settings_btn.set_tooltip_text("Turn settings: model, reasoning, sandbox and approvals")
        self.settings_btn.add_css_class("flat")
        self.settings_popover=Gtk.Popover()
        self.settings_popover.set_position(Gtk.PositionType.TOP)
        settings=box(spacing=10);settings.add_css_class("turn-settings")
        settings.set_size_request(290,-1)
        settings.append(label("Turn settings","heading"))
        grid=Gtk.Grid(column_spacing=12,row_spacing=10)
        settings.append(grid)
        self.model_dropdown=Gtk.DropDown.new_from_strings(["Session default"])
        self.model_dropdown.set_hexpand(True)
        self.model_dropdown.set_tooltip_text("Model used for the next turn; populated from your authenticated Codex account")
        self.effort_dropdown=Gtk.DropDown.new_from_strings(["Default"])
        self.effort_dropdown.set_hexpand(True)
        self.effort_dropdown.set_tooltip_text("Choose reasoning depth supported by the selected model")
        self.sandbox_dropdown=Gtk.DropDown.new_from_strings(["Read-only","Workspace write"])
        self.sandbox_dropdown.set_hexpand(True)
        self.approval_dropdown=Gtk.DropDown.new_from_strings(["Never ask","On request","Untrusted"])
        self.approval_dropdown.set_hexpand(True)
        for i,(title,control) in enumerate((
            ("Model",self.model_dropdown),("Reasoning",self.effort_dropdown),
            ("Sandbox",self.sandbox_dropdown),("Approvals",self.approval_dropdown))):
            grid.attach(label(title,"dim-label"),0,i,1,1)
            grid.attach(control,1,i,1,1)
        settings.append(label("Changes apply to the next turn. Network access is restricted by default.","dim-label",True))
        self.settings_popover.set_child(settings)
        self.settings_btn.set_popover(self.settings_popover)
        ctr.append(self.settings_btn)
        # Keep the actual permission posture visible even when settings are closed.
        self.mode=label("Read-only · Never ask","dim-label")
        self.mode.set_hexpand(True)
        self.mode.set_ellipsize(3)
        ctr.append(self.mode)
        terminal_btn=button("",self.open_terminal,"Open terminal in selected workspace","utilities-terminal-symbolic")
        terminal_btn.add_css_class("flat");ctr.append(terminal_btn)
        self.stop_btn=button("",self.stop_turn,"Stop the current turn","media-playback-stop-symbolic")
        self.stop_btn.add_css_class("flat");ctr.append(self.stop_btn)
        self.send_btn=button("",self.send_prompt,"Send message (Ctrl+Enter)","go-up-symbolic")
        self.send_btn.add_css_class("suggested-action")
        self.send_btn.add_css_class("circular")
        ctr.append(self.send_btn)
        composer.append(ctr);center.append(composer)
        self.model_dropdown.connect("notify::selected",self.model_changed)
        self.effort_dropdown.connect("notify::selected",self.effort_changed)
        self.sandbox_dropdown.connect("notify::selected",self.permissions_changed)
        self.approval_dropdown.connect("notify::selected",self.permissions_changed)
        self.prompt.get_buffer().connect("changed",self.prompt_changed)
        keys=Gtk.EventControllerKey.new()
        keys.connect("key-pressed",self.prompt_key)
        self.prompt.add_controller(keys)
        inspect=box(margin=12);inspect.add_css_class("inspector")
        self.right_drawer.set_sidebar(inspect)
        self.tabs=Gtk.Stack();self.tabs.set_vexpand(True)
        switch=Gtk.StackSwitcher(stack=self.tabs);switch.add_css_class("inspector-tabs");switch.set_halign(Gtk.Align.CENTER);inspect.append(switch)
        inspect.append(self.tabs)
        ref=box()
        self.ref_search=Gtk.SearchEntry(placeholder_text="Search commands, flags and slash actions")
        self.ref_search.connect("search-changed",lambda *_:self.refresh_reference())
        ref.append(self.ref_search)
        bar=box(Gtk.Orientation.HORIZONTAL)
        self.ref_status=label("Starter reference","dim-label",True);self.ref_status.set_hexpand(True);bar.append(self.ref_status)
        bar.append(button("",self.scan_reference,"Discover commands from installed CLI help","view-refresh-symbolic"));ref.append(bar)
        self.ref_list=Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        self.ref_list.add_css_class("boxed-list")
        ref.append(scroll(self.ref_list))
        self.file_explorer=FileExplorer(self)
        self.git_inspector=GitInspector(self)
        self.tabs.add_titled(self.file_explorer,"files","Files").set_icon_name("folder-symbolic")
        self.tabs.add_titled(self.git_inspector,"git","Git").set_icon_name("document-edit-symbolic")
        self.tabs.add_titled(ref,"reference","Reference").set_icon_name("help-browser-symbolic")
        act=box();act.append(label("SESSION ACTIVITY","section-label"))
        self.activity=Gtk.TextView(editable=False,cursor_visible=False,wrap_mode=Gtk.WrapMode.WORD_CHAR);act.append(scroll(self.activity))
        self.tabs.add_titled(act,"activity","Activity").set_icon_name("view-list-symbolic")
        approval_panel=box()
        approval_panel.append(label("APPROVAL QUEUE","section-label"))
        self.approval_summary=label("No pending approvals.","dim-label",True)
        approval_panel.append(self.approval_summary)
        self.approval_rows=box(spacing=12)
        approval_panel.append(scroll(self.approval_rows))
        self.approval_page=self.tabs.add_titled(approval_panel,"approvals","Approvals")
        self.approval_page.set_icon_name("security-high-symbolic")
        self.tabs.set_visible_child_name("reference")
        self.configure_drawers()
        foot=box(Gtk.Orientation.HORIZONTAL);foot.add_css_class("statusbar")
        self.status=label("Not connected");self.status.set_hexpand(True);foot.append(self.status)
        foot.append(label("Codex Workbench "+VERSION,"dim-label"));root.append(foot)
        self.say("Welcome to Codex Workbench", "Choose a workspace and connect your local Codex CLI. The reference library works offline.")
        self.permissions_changed()
        self.update_controls()

    def configure_drawers(self):
        """Independent animated drawers, with saved visibility."""
        try:
            state=json.loads(LAYOUT_STATE.read_text())
            if not isinstance(state,dict):state={}
        except (OSError,ValueError):
            state={}
        pairs=((self.left_drawer,self.left_toggle,"workspaces"),(self.right_drawer,self.right_toggle,"inspector"))
        for drawer,toggle,key in pairs:
            visible=state.get(key,True) is not False
            drawer.set_show_sidebar(visible)
            toggle.set_active(visible)
            toggle.connect("toggled",lambda control,d=drawer:d.set_show_sidebar(control.get_active()))
            drawer.connect("notify::show-sidebar",lambda source,_pspec,t=toggle:self.drawer_changed(source,t))

    def drawer_changed(self,drawer,toggle):
        if toggle.get_active()!=drawer.get_show_sidebar():
            toggle.set_active(drawer.get_show_sidebar())
        try:
            LAYOUT_STATE.parent.mkdir(parents=True,exist_ok=True)
            temp=LAYOUT_STATE.with_name(LAYOUT_STATE.name+".tmp")
            temp.write_text(json.dumps({"workspaces":self.left_drawer.get_show_sidebar(),"inspector":self.right_drawer.get_show_sidebar()},indent=2))
            temp.replace(LAYOUT_STATE)
        except OSError:
            pass

    def toggle_workspace_drawer(self):
        self.left_drawer.set_show_sidebar(not self.left_drawer.get_show_sidebar())

    def toggle_inspector_drawer(self):
        self.right_drawer.set_show_sidebar(not self.right_drawer.get_show_sidebar())

    def open_reference(self):
        self.right_drawer.set_show_sidebar(True)
        self.tabs.set_visible_child_name("reference")
        self.ref_search.grab_focus()

    def update_controls(self):
        self.connect_btn.set_sensitive(not self.ready and self.rpc is None and self.auth_state == "authenticated")
        self.new_btn.set_sensitive(self.ready and not self.busy)
        prompt_buffer=self.prompt.get_buffer()
        has_text=bool(prompt_buffer.get_text(prompt_buffer.get_start_iter(),prompt_buffer.get_end_iter(),False).strip())
        self.send_btn.set_sensitive(self.ready and not self.busy and has_text)
        self.send_btn.set_visible(not self.busy)
        self.stop_btn.set_sensitive(self.busy and bool(self.turn_id))
        self.stop_btn.set_visible(self.busy)
        self.settings_btn.set_sensitive(not self.busy)
        self.project_list.set_sensitive(not self.busy)
        self.session_list.set_sensitive(not self.busy)
        self.model_dropdown.set_sensitive(self.ready and not self.busy and bool(self.models))
        self.effort_dropdown.set_sensitive(self.ready and not self.busy and bool(self.efforts))
        self.sandbox_dropdown.set_sensitive(not self.busy)
        self.approval_dropdown.set_sensitive(not self.busy)

    def prompt_changed(self,buffer):
        self.prompt_placeholder.set_visible(buffer.get_char_count()==0)
        self.update_controls()

    def prompt_key(self,_controller,keyval,_keycode,state):
        if keyval in (Gdk.KEY_Return,Gdk.KEY_KP_Enter) and state & Gdk.ModifierType.CONTROL_MASK:
            if self.send_btn.get_sensitive():self.send_prompt()
            return True
        return False

    def update_composer_summary(self):
        model=self.current_model()
        effort=self.current_effort()
        text=model["label"] if model else "Session default"
        if effort:text+=" · "+effort.capitalize()
        self.settings_btn.set_label(text)

    def permission_selection(self):
        si=self.sandbox_dropdown.get_selected()
        ai=self.approval_dropdown.get_selected()
        sandbox=SANDBOX_MODES[si] if si<len(SANDBOX_MODES) else "read-only"
        approval=APPROVAL_POLICIES[ai] if ai<len(APPROVAL_POLICIES) else "never"
        return sandbox,approval

    def permissions_changed(self,*_):
        sandbox,approval=self.permission_selection()
        descriptions={
            "read-only":"Files are read-only. A separately approved exception may allow more access.",
            "workspace-write":"Project and normal temporary directories are writable without individual approval. Network is restricted by default.",
        }
        policies={
            "never":"No escalation approval requests will be accepted.",
            "on-request":"Codex may request explicit approval when it needs additional access.",
            "untrusted":"Codex asks for review of commands outside its trusted command policy.",
        }
        self.sandbox_dropdown.set_tooltip_text(descriptions[sandbox])
        self.approval_dropdown.set_tooltip_text(policies[approval])
        policy_label={"never":"Never ask","on-request":"On request","untrusted":"Untrusted"}
        self.mode.set_text(("Read-only" if sandbox=="read-only" else "Workspace write")+" · "+policy_label[approval])
        self.mode.set_tooltip_text(descriptions[sandbox]+" "+policies[approval])
        if sandbox=="workspace-write":
            self.mode.remove_css_class("dim-label")
            self.mode.add_css_class("permission-write")
        else:
            self.mode.remove_css_class("permission-write")
            self.mode.add_css_class("dim-label")

    def reset_permissions(self):
        self.sandbox_dropdown.set_selected(0)
        self.approval_dropdown.set_selected(0)
        self.permissions_changed()

    def render_approvals(self, show=False):
        while (child:=self.approval_rows.get_first_child()):
            self.approval_rows.remove(child)
        count=len(self.approvals)
        self.approval_summary.set_text(f"{count} request(s) awaiting your decision." if count else "No pending approvals.")
        self.approval_page.set_title(f"Approvals ({count})" if count else "Approvals")
        for request_id,record in self.approvals.items():
            entry=box(margin=6,spacing=8);entry.add_css_class("composer")
            entry.append(label(record["title"],"heading",True))
            entry.append(label(record["warning"],"dim-label",True))
            preview=Gtk.TextView(editable=False,cursor_visible=False,monospace=True,wrap_mode=Gtk.WrapMode.WORD_CHAR)
            preview.get_buffer().set_text(record["preview"])
            preview_scroll=Gtk.ScrolledWindow()
            preview_scroll.set_policy(Gtk.PolicyType.AUTOMATIC,Gtk.PolicyType.AUTOMATIC)
            preview_scroll.set_min_content_height(160)
            preview_scroll.set_max_content_height(260)
            preview_scroll.set_propagate_natural_height(True)
            preview_scroll.set_child(preview)
            entry.append(preview_scroll)
            actions=box(Gtk.Orientation.HORIZONTAL)
            allow=button("Approve once",lambda _,rid=request_id:self.decide_approval(rid,"accept"),
                         "Approve this exact request only; no persistent policy change")
            allow.set_sensitive(record["accept"])
            actions.append(allow)
            decline=button("Decline",lambda _,rid=request_id:self.decide_approval(rid,"decline"),"Decline this request, continue the turn")
            actions.append(decline)
            cancel=button("Cancel turn",lambda _,rid=request_id:self.decide_approval(rid,"cancel"),"Decline and interrupt this turn")
            actions.append(cancel)
            entry.append(actions)
            self.approval_rows.append(entry)
        if show and count:
            self.right_drawer.set_show_sidebar(True)
            self.tabs.set_visible_child_name("approvals")

    def decide_approval(self,request_id,decision):
        record=self.approvals.get(request_id)
        if not record or decision not in ("accept","decline","cancel"):return
        if decision=="accept" and not record["accept"]:return
        if record["threadId"]!=self.thread_id or record["turnId"]!=self.turn_id or not self.busy:return
        if decision=="accept" and self.active_approval_policy=="never":return
        # Remove before sending to make the callback one-shot; never replay an uncertain result.
        self.approvals.pop(request_id,None)
        self.reviewed_request_ids.add(request_id)
        self.render_approvals()
        try:
            if not self.rpc:raise RuntimeError("App-server disconnected")
            self.rpc.respond(request_id,{"decision":decision})
            self.log("Approval decision sent: "+decision+" · "+record["title"])
        except Exception:
            self.log("Approval delivery failed or uncertain. Do not retry automatically.")

    def clear_turn_reviews(self):
        self.approvals.clear()
        self.reviewed_request_ids.clear()
        self.review_items.clear()
        self.render_approvals()

    def handle_server_request(self,message):
        method=message["method"]; ident=message["id"];params=message.get("params") or {}
        # No implicit grants. Only exact requests belonging to the current active turn can wait for review.
        if method==PERMISSION_APPROVAL:
            self.rpc.respond(ident,{"permissions":{},"scope":"turn"})
            self.log("Additional permission profile declined: no automatic or broad grants")
        elif method in REVIEWABLE:
            if ident in self.reviewed_request_ids:return
            active=(self.busy and self.thread_id and self.turn_id and
                    params.get("threadId")==self.thread_id and params.get("turnId")==self.turn_id)
            if not active or self.active_approval_policy=="never":
                self.reviewed_request_ids.add(ident)
                self.rpc.respond(ident,{"decision":"decline"})
                self.log("Approval declined by policy or inactive turn")
            elif ident not in self.approvals:
                key=(params.get("threadId"),params.get("turnId"),params.get("itemId"))
                title,preview,allow,warning=approval_preview(method,params,self.review_items.get(key))
                self.approvals[ident]={"title":title,"preview":preview,"accept":allow,"warning":warning,
                                       "threadId":params["threadId"],"turnId":params["turnId"],
                                       "method":method,"params":dict(params),"item_key":key}
                self.log("Approval awaiting review: "+title)
                self.render_approvals(show=True)
        else:
            self.rpc.reject(ident)
            self.log("Unsupported server request declined: "+method)

    def current_model(self):
        i=self.model_dropdown.get_selected()
        return self.models[i-1] if 1<=i<=len(self.models) else None

    def current_effort(self):
        i=self.effort_dropdown.get_selected()
        return self.efforts[i-1]["id"] if 1<=i<=len(self.efforts) else None

    def model_changed(self,*_):
        if self.updating_picker:return
        self.populate_efforts()
        self.update_controls()

    def effort_changed(self,*_):
        if self.updating_picker:return
        i=self.effort_dropdown.get_selected()
        tip=self.efforts[i-1]["description"] if 1<=i<=len(self.efforts) else "Use the model's default reasoning depth"
        self.effort_dropdown.set_tooltip_text(tip)
        self.update_composer_summary()

    def populate_efforts(self,desired=None,inherit=False):
        model=self.current_model()
        self.efforts=model["efforts"] if model else []
        self.updating_picker=True
        labels=["Default"]+[e["id"].capitalize() for e in self.efforts]
        self.effort_dropdown.set_model(Gtk.StringList.new(labels))
        wanted=None if inherit else (desired or (model["default_effort"] if model else None))
        self.effort_dropdown.set_selected(next((i+1 for i,e in enumerate(self.efforts) if e["id"]==wanted),0))
        self.updating_picker=False
        self.effort_changed()

    def apply_model(self,model_id,effort=None,inherit_effort=False):
        self.updating_picker=True
        self.model_dropdown.set_selected(next((i+1 for i,m in enumerate(self.models) if m["id"]==model_id),0))
        self.updating_picker=False
        self.populate_efforts(effort,inherit_effort)
        self.update_controls()

    def refresh_models(self):
        if not self.ready:return
        entries=[]
        def page(result):
            entries.extend(result.get("data") or [])
            cursor=result.get("nextCursor")
            if cursor and len(entries)<500:
                self.request("model/list",{"limit":100,"includeHidden":False,"cursor":cursor},page)
                return
            self.models=normalize_models(entries)
            self.updating_picker=True
            self.model_dropdown.set_model(Gtk.StringList.new(["Session default"]+[m["label"] for m in self.models]))
            self.updating_picker=False
            self.apply_model(preferred_model(self.models))
            self.log("Model catalog loaded: "+str(len(self.models))+" available models")
        self.request("model/list",{"limit":100,"includeHidden":False},page)

    def selection_options(self):
        return selected_options(self.current_model(),self.current_effort())

    def say(self, who, message):
        end=self.buffer.get_end_iter()
        self.buffer.insert_with_tags_by_name(end,who+"\n","speaker")
        if who in ("Codex","You"):
            insert_markdown(self.buffer,self.buffer.get_end_iter(),message)
        else:
            self.buffer.insert(self.buffer.get_end_iter(),message)
        self.append_text("\n\n")

    def scroll_transcript(self):
        self.buffer.place_cursor(self.buffer.get_end_iter())
        self.transcript.scroll_mark_onscreen(self.buffer.get_insert())

    def append_text(self, message):
        self.buffer.insert(self.buffer.get_end_iter(),message)
        self.scroll_transcript()

    def append_stream(self,ident,delta):
        if ident not in self.stream_segments:
            self.buffer.insert_with_tags_by_name(self.buffer.get_end_iter(),"Codex\n","speaker")
            start=self.buffer.create_mark(None,self.buffer.get_end_iter(),True)
            stop=self.buffer.create_mark(None,self.buffer.get_end_iter(),True)
            self.buffer.insert(self.buffer.get_end_iter(),"\n\n")
            self.stream_segments[ident]=(start,stop,[])
        start,stop,parts=self.stream_segments[ident]
        pos=self.buffer.get_iter_at_mark(stop)
        self.buffer.insert(pos,delta)
        self.buffer.move_mark(stop,pos)
        parts.append(delta)
        self.scroll_transcript()

    def finish_stream(self,ident,message=None):
        segment=self.stream_segments.pop(ident,None)
        if segment is None:
            if isinstance(message,str):self.say("Codex",message)
            return
        start,stop,parts=segment
        text=message if isinstance(message,str) else "".join(parts)
        self.buffer.delete(self.buffer.get_iter_at_mark(start),self.buffer.get_iter_at_mark(stop))
        insert_markdown(self.buffer,self.buffer.get_iter_at_mark(start),text)
        self.buffer.delete_mark(start);self.buffer.delete_mark(stop)
        self.scroll_transcript()

    def finish_streams(self):
        for ident in list(self.stream_segments):self.finish_stream(ident)

    def reset_transcript(self):
        for start,stop,_ in self.stream_segments.values():
            self.buffer.delete_mark(start);self.buffer.delete_mark(stop)
        self.stream_segments.clear()
        self.buffer.set_text("")

    def log(self,message):
        buf=self.activity.get_buffer();buf.insert(buf.get_end_iter(),str(message)+"\n")
        self.activity.scroll_to_iter(buf.get_end_iter(),0.0,False,0,0)

    def set_status(self,text):
        self.status.set_text(text)

    def check_cli(self, connect_after=False):
        self.executable=locate_codex()
        self.auth_generation+=1
        generation=self.auth_generation
        executable=self.executable
        if not executable:
            self.auth_state="missing"
            self.set_status("Codex CLI not installed · use Getting Started")
            self.update_controls()
            return
        if self.ready:
            self.auth_state="authenticated"
            self.set_status("Connected · authenticated with Codex")
            self.update_controls()
            return
        self.auth_state="checking"
        self.set_status("Codex detected · checking authentication…")
        self.update_controls()
        def work():
            try:
                result=run([executable,"login","status"])
                authenticated=result.returncode==0
                error=False
            except Exception:
                authenticated=False
                error=True
            def done():
                if generation!=self.auth_generation:return False
                self.auth_state="authenticated" if authenticated else ("error" if error else "signed_out")
                if self.ready:
                    self.set_status("Connected · authenticated with Codex")
                elif authenticated:
                    self.set_status("Authenticated · ready to connect")
                elif error:
                    self.set_status("Could not verify authentication · try Getting Started")
                else:
                    self.set_status("Codex installed · sign in through Getting Started")
                self.update_controls()
                if authenticated and connect_after and not self.ready and not self.rpc:
                    self.connect_codex()
                return False
            GLib.idle_add(done)
        threading.Thread(target=work,daemon=True).start()

    def load_projects(self):
        paths=[]
        if PROJECTS.is_dir():
            paths.extend(p for p in sorted(PROJECTS.iterdir()) if safe_project(p))
        try:
            paths.extend(Path(p) for p in json.loads(STATE.read_text()).get("projects",[]) if Path(p).is_dir())
        except (OSError, ValueError, TypeError):
            pass
        self.projects=list(dict.fromkeys(paths)) or [HOME]
        self.draw_projects()
        self.project_list.select_row(self.project_list.get_row_at_index(0))

    def draw_projects(self):
        clear_list(self.project_list)
        for p in self.projects:
            w=Gtk.ListBoxRow();w.path=p
            r=box(Gtk.Orientation.HORIZONTAL,margin=8)
            r.append(Gtk.Image.new_from_icon_name("folder-symbolic"))
            n=label(p.name);n.set_ellipsize(3);n.set_hexpand(True);r.append(n);w.set_tooltip_text(str(p));w.set_child(r);self.project_list.append(w)

    def add_project(self,*_):
        chooser=Gtk.FileChooserNative(title="Open workspace",transient_for=self,action=Gtk.FileChooserAction.SELECT_FOLDER,accept_label="Open")
        def response(dialog,result):
            if result==Gtk.ResponseType.ACCEPT:
                path=Path(dialog.get_file().get_path()).resolve()
                if path not in self.projects:
                    self.projects.append(path);DATA.mkdir(parents=True,exist_ok=True)
                    STATE.write_text(json.dumps({"projects":[str(p) for p in self.projects]},indent=2))
                    self.draw_projects()
                self.project_list.select_row(self.project_list.get_row_at_index(self.projects.index(path)))
            dialog.destroy()
        chooser.connect("response",response);chooser.show()

    def select_project(self,_,row):
        if not row: return
        self.project=row.path;self.thread_id=None;self.turn_id=None
        self.reset_permissions()
        self.clear_turn_reviews()
        self.project_title.set_text(self.project.name)
        self.project_path.set_text(str(self.project))
        self.reset_transcript()
        self.say("Workspace ready", "Start a new session or select a saved conversation.")
        self.file_explorer.set_root(self.project);self.refresh_git();self.refresh_sessions()

    def refresh_git(self,*_):
        self.git_inspector.set_workspace(self.project)

    def refresh_reference(self):
        clear_list(self.ref_list)
        query=self.ref_search.get_text().lower()
        for syntax,category,description in self.catalog:
            if query not in " ".join((syntax,category,description)).lower():continue
            row=Gtk.ListBoxRow()
            row.set_tooltip_text(category+" — "+description)
            horizontal=box(Gtk.Orientation.HORIZONTAL,spacing=6,margin=4)
            name=label(syntax,"command",True);name.set_hexpand(True)
            horizontal.append(name)
            copy=button("",lambda _,s=syntax:self.get_clipboard().set(s),"Copy command","edit-copy-symbolic")
            copy.add_css_class("flat");horizontal.append(copy)
            row.set_child(horizontal);self.ref_list.append(row)

    def scan_reference(self,*_):
        if not self.executable:
            self.open_wizard();return
        self.ref_status.set_text("Reading installed CLI help…")
        def work():
            entries=discover(self.executable)
            def done():
                merged={x[0]:x for x in STARTER}
                merged.update({x[0]:x for x in entries})
                self.catalog=list(merged.values());self.ref_status.set_text(f"{len(entries)} discovered CLI entries · slash reference");self.refresh_reference()
                return False
            GLib.idle_add(done)
        threading.Thread(target=work,daemon=True).start()

    def request(self,method,params,callback):
        if not self.rpc:return
        try:
            ident=self.rpc.request(method,params);self.pending[ident]=callback
        except Exception as e:
            self.set_status(str(e))

    def connect_codex(self,*_):
        if self.rpc or not self.executable or self.auth_state!="authenticated":return
        self.set_status("Connecting to local app-server…")
        try:
            self.rpc=Rpc(self.executable,lambda m:GLib.idle_add(self.handle_message,m),lambda:GLib.idle_add(self.disconnected),str(self.project))
            self.request("initialize",{"clientInfo":{"name":"codex_workbench","title":"Codex Workbench","version":VERSION}},self.initialized)
        except Exception as e:
            self.rpc=None;self.set_status("Connection failed: "+str(e))
        self.update_controls()

    def initialized(self,result):
        self.rpc.notify("initialized");self.ready=True
        self.set_status("Connected · authenticated with Codex")
        self.log("Connected to Codex app-server")
        self.update_controls();self.refresh_models();self.refresh_sessions();self.scan_reference()

    def disconnected(self):
        self.finish_streams()
        self.ready=False;self.rpc=None;self.busy=False;self.pending.clear();self.thread_id=None;self.turn_id=None
        self.clear_turn_reviews()
        self.reset_permissions()
        self.set_status("App-server disconnected");self.update_controls()
        return False

    def refresh_sessions(self,*_):
        if not self.ready:return
        cwd=str(self.project)
        def done(result):
            if cwd!=str(self.project):return
            clear_list(self.session_list)
            for thread in result.get("data",[]):
                if thread.get("cwd") and Path(thread["cwd"])!=Path(cwd):continue
                row=Gtk.ListBoxRow();row.thread=thread
                t=label((thread.get("name") or thread.get("preview") or "Untitled session")[:100],wrap=True)
                t.set_margin_top(9);t.set_margin_bottom(9);t.set_margin_start(9);t.set_margin_end(9)
                row.set_child(t);self.session_list.append(row)
        self.request("thread/list",{"cwd":cwd,"limit":50,"sourceKinds":["cli","vscode","appServer"]},done)

    def new_session(self,*_,after=None):
        if not self.ready or self.busy:return
        self.busy=True;self.update_controls()
        def done(result):
            self.thread_id=result["thread"]["id"];self.busy=False
            self.reset_transcript()
            self.say("New session","Sandbox: "+sandbox+" · approvals: "+approval+". Send a message to begin.")
            self.update_controls();self.refresh_sessions()
            if after:after()
        sandbox,approval=self.permission_selection()
        params={"cwd":str(self.project),"sandbox":sandbox,"approvalPolicy":approval}
        selected=self.selection_options()
        if "model" in selected:params["model"]=selected["model"]
        self.request("thread/start",params,done)

    def resume_session(self,_,row):
        if not self.ready or self.busy:return
        self.busy=True;self.update_controls()
        def done(result):
            thread=result["thread"];self.thread_id=thread["id"];self.reset_transcript()
            self.say("Resumed session",thread.get("name") or thread.get("preview") or self.thread_id)
            # Inherit stored settings when the response does not expose a model.
            model_id=result.get("model") or thread.get("model")
            effort=result.get("reasoningEffort") or thread.get("reasoningEffort")
            self.apply_model(model_id,effort,inherit_effort=not bool(effort))
            for turn in thread.get("turns",[]):
                for item in turn.get("items",[]):
                    if item.get("type")=="userMessage":
                        self.say("You","\n".join(x.get("text","") for x in item.get("content",[]) if x.get("type")=="text"))
                    elif item.get("type")=="agentMessage":self.say("Codex",item.get("text",""))
            self.busy=False;self.update_controls()
        sandbox,approval=self.permission_selection()
        self.request("thread/resume",{"threadId":row.thread["id"],"cwd":str(self.project),"sandbox":sandbox,"approvalPolicy":approval},done)

    def send_prompt(self,*_):
        if not self.ready or self.busy:return
        buf=self.prompt.get_buffer();text=buf.get_text(buf.get_start_iter(),buf.get_end_iter(),False).strip()
        if not text:return
        if text.startswith("/"):
            self.say("Workbench","Slash commands are not sent as prompts in 0.1. Use the integrated reference and terminal for these commands.")
            return
        def send():
            self.busy=True;self.finish_streams();self.clear_turn_reviews();self.update_controls()
            self.say("You",text);buf.set_text("")
            options=self.selection_options()
            self.active_sandbox_mode,self.active_approval_policy=self.permission_selection()
            params={"threadId":self.thread_id,"input":[{"type":"text","text":text}],"cwd":str(self.project)}
            params.update(turn_permissions(self.active_sandbox_mode,self.active_approval_policy,self.project))
            params.update(options)
            self.log("Turn permissions: "+self.active_sandbox_mode+" · "+self.active_approval_policy)
            if options:self.log("Turn settings: "+options["model"]+" · "+options.get("effort","default"))
            self.request("turn/start",params,lambda r:self.turn_started(r.get("turn",{})))
        if self.thread_id:send()
        else:self.new_session(after=send)

    def turn_started(self,turn):
        if self.busy:self.turn_id=turn.get("id")
        self.update_controls()

    def stop_turn(self,*_):
        if self.turn_id and self.thread_id:
            self.request("turn/interrupt",{"threadId":self.thread_id,"turnId":self.turn_id},lambda _: self.log("Interrupt requested"))

    def handle_message(self,m):
        if "id" in m and "method" in m:
            try:self.handle_server_request(m)
            except Exception:
                self.log("Server request handling failed. No approval was granted.")
            return False
        if "id" in m:
            callback=self.pending.pop(m["id"],None)
            if "error" in m:
                self.busy=False;self.update_controls()
                self.say("Codex error",str(m["error"].get("message","Unknown error")))
                self.set_status("Request failed; see conversation")
            elif callback:
                try:callback(m.get("result",{}))
                except Exception as e:self.busy=False;self.update_controls();self.log("Response error: "+str(e))
            return False
        method=m.get("method","");p=m.get("params",{})
        if p.get("threadId") and p["threadId"]!=self.thread_id:return False
        if method=="turn/started":
            if self.busy:self.turn_started(p.get("turn",{}))
        elif method=="serverRequest/resolved":
            self.approvals.pop(p.get("requestId"),None)
            self.reviewed_request_ids.add(p.get("requestId"))
            self.render_approvals()
        elif method=="item/agentMessage/delta":
            self.append_stream(p.get("itemId"),p.get("delta",""))
        elif method=="item/completed":
            item=p.get("item",{})
            if item.get("type")=="agentMessage":
                self.finish_stream(item.get("id"),item.get("text"))
            self.log("Completed: "+str(item.get("type","item")))
        elif method=="item/started":
            item=p.get("item",{})
            if item.get("type") in ("commandExecution","fileChange"):
                self.review_items[(p.get("threadId"),p.get("turnId"),item.get("id"))]=item
            self.log("Started: "+str(item.get("type","item")))
        elif method=="item/fileChange/patchUpdated":
            key=(p.get("threadId"),p.get("turnId"),p.get("itemId"))
            if key in self.review_items and isinstance(p.get("changes"),list):
                self.review_items[key]["changes"]=p["changes"]
                updated=False
                for review in self.approvals.values():
                    if review["method"]==FILE_APPROVAL and review["item_key"]==key:
                        title,preview,allow,warning=approval_preview(FILE_APPROVAL,review["params"],self.review_items[key])
                        review.update(title=title,preview=preview,accept=allow,warning="Proposed changes updated. Review the latest preview. "+warning)
                        updated=True
                if updated:self.render_approvals()
        elif method=="turn/completed":
            self.finish_streams()
            self.busy=False;self.turn_id=None;self.clear_turn_reviews();self.update_controls();self.refresh_sessions();self.refresh_git()
            self.log("Turn completed: "+str(p.get("turn",{}).get("status","unknown")))
        return False

    def open_docs(self,*_):
        Gio.AppInfo.launch_default_for_uri(DOCS,None)

    def terminal(self,args=None,cwd=None):
        executable=shutil.which("ptyxis")
        if not executable:raise RuntimeError("Ptyxis terminal is not installed.")
        command=[executable,"--new-window","--working-directory",str(cwd or self.project)]
        if args:command.extend(["--",*args])
        subprocess.Popen(command,start_new_session=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)

    def open_terminal(self,*_):
        try:self.terminal()
        except Exception as e:self.say("Terminal",str(e))

    def open_wizard(self,*_):
        wizard=Gtk.Window(title="Getting Started with Codex",transient_for=self,modal=True,default_width=600,default_height=520)
        page=box(margin=24,spacing=15);wizard.set_child(page)
        page.append(label("Set up your local Codex environment","heading",True))
        page.append(label("Workbench uses the official CLI and your existing Codex sign-in. No credentials are stored by Workbench.",wrap=True))
        steps=Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=12);page.append(steps)
        node=label("",wrap=True);steps.append(node)
        cli=label("",wrap=True);steps.append(cli)
        auth=label("3. Sign in, then verify authentication.",wrap=True);steps.append(auth)
        details=label("",wrap=True);details.set_selectable(True);page.append(details)
        install=button("Install official Codex CLI",lambda *_:install_cli())
        login=button("Open Codex sign-in in terminal",lambda *_:login_cli())
        device_login=button("Sign in with a device code",lambda *_:login_cli(True),"Use another browser or phone to complete authentication")
        verify=button("Verify installation and sign-in",lambda *_:verify_cli())
        finish=button("Finish & connect",lambda *_:(wizard.close(),self.check_cli(connect_after=True)))
        finish.add_css_class("suggested-action")
        for w in (install,login,device_login,verify,finish):page.append(w)
        verification_running=False
        login_polling=False
        verified=False
        def update():
            executable=locate_codex()
            node.set_text("1. Node.js and npm: "+("available" if shutil.which("node") and shutil.which("npm") else "missing; install prerequisites using official instructions."))
            cli.set_text("2. Codex CLI: "+(executable or "not installed. Install into your personal app-data folder; no sudo required."))
            install.set_sensitive(not executable and bool(shutil.which("npm") and shutil.which("node")))
            login.set_sensitive(bool(executable));device_login.set_sensitive(bool(executable));verify.set_sensitive(bool(executable) and not verification_running)
        def install_cli():
            install.set_sensitive(False);login.set_sensitive(False);verify.set_sensitive(False);details.set_text("Installing @openai/codex in your user-local directory…")
            def work():
                try:
                    CLI_PREFIX.mkdir(parents=True,exist_ok=True)
                    r=subprocess.run(["npm","install","--prefix",str(CLI_PREFIX),"--no-audit","--no-fund","@openai/codex"],capture_output=True,text=True,timeout=180)
                    message="Installation complete." if r.returncode==0 else "Installation failed. "+r.stderr[-1500:]
                except Exception as e:message=str(e)
                def done():
                    details.set_text(message);update();self.check_cli();return False
                GLib.idle_add(done)
            threading.Thread(target=work,daemon=True).start()
        def login_cli(device=False):
            nonlocal login_polling,verified
            exe=locate_codex()
            if exe:
                try:
                    args=[exe,"login"]+(["--device-auth"] if device else [])
                    self.terminal(args,HOME)
                    verified=False
                    details.set_text("Complete sign-in in the terminal or browser. Workbench will detect it automatically.")
                    if not login_polling:
                        login_polling=True
                        GLib.timeout_add_seconds(3,poll_login)
                except Exception as e:details.set_text(str(e))
        def poll_login():
            nonlocal login_polling
            if not wizard.get_visible() or verified:
                login_polling=False
                return False
            verify_cli(automatic=True)
            return True
        def verify_cli(automatic=False):
            nonlocal verification_running
            if verification_running or not locate_codex():return
            verification_running=True
            verify.set_sensitive(False)
            if not automatic:details.set_text("Checking version and sign-in…")
            def work():
                try:
                    exe=locate_codex()
                    version=run([exe,"--version"])
                    status=run([exe,"login","status"])
                    success=status.returncode==0
                    result=version.stdout.strip()+"\n"+("Authenticated. Choose Finish & connect." if success else "Not signed in. Complete Codex login first.")
                except Exception as e:
                    success=False
                    result="Could not check Codex authentication."
                def done():
                    nonlocal verification_running,verified
                    verification_running=False
                    verified=success
                    if wizard.get_visible():
                        if success:
                            auth.set_text("3. Authentication verified ✓")
                        else:
                            auth.set_text("3. Waiting for Codex sign-in.")
                        if success or not automatic:details.set_text(result)
                        update()
                        self.check_cli()
                    return False
                GLib.idle_add(done)
            threading.Thread(target=work,daemon=True).start()
        update();wizard.present()
        if locate_codex():verify_cli()

    def quit_client(self,*_):
        if self.rpc:self.rpc.close()
        return False

class Application(Adw.Application):
    def __init__(self,smoke=False):
        super().__init__(application_id="za.co.jacomvp.CodexWorkbench",flags=Gio.ApplicationFlags.NON_UNIQUE if smoke else Gio.ApplicationFlags.DEFAULT_FLAGS)
        self.smoke=smoke
    def do_activate(self):
        provider=Gtk.CssProvider();provider.load_from_data(CSS)
        Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(),provider,Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        window=Workbench(self);window.present()
        action=Gio.SimpleAction.new("reference",None)
        action.connect("activate",lambda *_:window.open_reference())
        self.add_action(action);self.set_accels_for_action("app.reference",["<Control>k"])
        for name,shortcut,callback in (
            ("toggle-workspaces","<Control>b",window.toggle_workspace_drawer),
            ("toggle-inspector","<Control><Shift>b",window.toggle_inspector_drawer),
        ):
            action=Gio.SimpleAction.new(name,None)
            action.connect("activate",lambda *_,cb=callback:cb())
            self.add_action(action)
            self.set_accels_for_action("app."+name,[shortcut])
        if self.smoke:
            window.open_wizard()
            GLib.timeout_add(1200,lambda:(print("GUI smoke PASS",flush=True),self.quit(),False)[2])

if __name__=="__main__":
    smoke="--smoke-test" in sys.argv
    app=Application(smoke)
    raise SystemExit(app.run([sys.argv[0]]))
