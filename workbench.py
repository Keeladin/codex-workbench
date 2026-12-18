#!/usr/bin/python3
"""Codex Workbench — native GTK4 desktop client."""
import os
import sys
from release_info import VERSION, APP_ID, ICON_NAME, TESTED_CODEX_VERSION

# Version and dependency queries work from a terminal without a display.
if __name__=="__main__":
    if sys.argv[1:]==["--version"]:
        print("Codex Workbench "+VERSION);raise SystemExit(0)
    if sys.argv[1:]==["--check-dependencies"]:
        from runtime_check import check_dependencies
        raise SystemExit(check_dependencies())
    if sys.argv[1:]==["--smoke-test"]:
        import tempfile
        from pathlib import Path
        _smoke_home=tempfile.TemporaryDirectory(prefix="workbench-smoke-")
        root=Path(_smoke_home.name)
        os.environ.update(HOME=str(root),XDG_DATA_HOME=str(root/"data"),XDG_CONFIG_HOME=str(root/"config"),
                          XDG_CACHE_HOME=str(root/"cache"),XDG_STATE_HOME=str(root/"state"),
                          CODEX_HOME=str(root/"codex"),GH_CONFIG_DIR=str(root/"gh"),GSETTINGS_BACKEND="memory")
    elif sys.argv[1:]:
        print("Usage: codex-workbench [--version | --check-dependencies | --smoke-test]",file=sys.stderr)
        raise SystemExit(2)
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
import time
import uuid
from backend import DATA, CLI_PREFIX, locate_codex, run, Rpc
from rpc_protocol import ProtocolError,HistoryOverflow
from execution_evidence import valid_live_item,ResolvedRequests,validated_page,validate_turns,unresolved_events,complete_activity
from private_state import read_json, write_json, private_directory
from session_controller import (SessionController, DraftStore, PendingRequest, is_reference_slash_command,
                                archived_resume_error, writer_resume_error, disputed_outcomes, execution_identity, TERMINAL)
from session_history import HistoryLimits, HistoryPager, PAGE_SIZE, page_messages, message_text, request_turn_page
from interaction import (QUESTION_METHOD,attachment,validate_attachments,build_input,display_input,parse_questions,question_response)
from interaction_ui import AttachmentBar,QuestionCard
from integrations_ui import IntegrationsPanel
from workflow_ui import WorkflowPanel
from agent_pool_ui import AgentPool
from agent_pool_model import inspect_turn_history, inspect_execution_history, reconcile_agent, terminal_conflict
from workflow_model import report_text
from integrations_model import INTEGRATION_METHODS,MAX_SELECTED_SKILLS
from agent_activity import TurnActivity
from agent_inspector import AgentInspector
from agent_snapshot import snapshot_workspace, WorkspaceSnapshot
from catalog import STARTER, discover, merge_reference
from model_catalog import normalize_models, selected_options
from inspector_views import FileExplorer, GitInspector
from terminal_panel import TerminalPanel
from chat_markdown import configure_markdown, insert_markdown, refresh_markdown_palette
from inspector_views import refresh_diff_palette
from preferences_model import PreferencesStore, defaults as preference_defaults, resolve_model, SHORTCUTS, TEXT_SCALES
from qol_ui import accessible, name_controls, icon_button, ConversationFind, ActionPalette
from settings_ui import SettingsWindow, shortcut_label
from diagnostics_model import token_usage
from permission_policy import (SANDBOX_MODES, APPROVAL_POLICIES, REVIEWABLE,
    COMMAND_APPROVAL, FILE_APPROVAL, PERMISSION_APPROVAL, turn_permissions, verified_resume_policy, FilePreviews)

DEFAULT_SIDE_WIDTHS = {"workspaces":300,"inspector":400}
MIN_SIDE_WIDTHS = {"workspaces":245,"inspector":300}
MAX_SIDE_WIDTHS = {"workspaces":720,"inspector":850}
MIN_CHAT_WIDTH = 360
DEFAULT_TERMINAL_HEIGHT = 225
MIN_TERMINAL_HEIGHT = 96
MAX_TERMINAL_HEIGHT = 1200
HOME = Path.home()
PROJECTS = HOME / "Workspace/Projects"
STATE = DATA / "workspaces.json"
LAYOUT_STATE = DATA / "layout.json"
PREFERENCES_STATE = DATA / "preferences.json"
WORKFLOW_STATE = DATA / "workflow"
AGENT_STATE = DATA / "agents"
DOCS = "https://learn.chatgpt.com/docs/developer-commands?surface=cli"
CSS = b"""
window { background: @window_bg_color; }
.sidebar { background: @sidebar_bg_color; }
.inspector { background: @sidebar_bg_color; }
.inspector-tabs > button { min-width: 0; padding: 6px 5px; }
.agent-pool-tools > button { min-width: 0; padding: 4px; }
.github-auth { min-height: 0; padding: 3px 5px; font-size: 11px; }
.github-auth-ok { color: @success_color; }
.github-auth-warning { color: @warning_color; }
.section-label { font-weight: 700; font-size: 11px; letter-spacing: 1px; opacity: .72; }
.heading { font-size: 19px; font-weight: 650; }
.statusbar { padding: 6px 12px; background: @headerbar_bg_color; }
.composer { padding: 12px; border-radius: 12px; background: @card_bg_color; }
.message-composer { padding: 8px; border-radius: 14px; background: @card_bg_color; border: 1px solid alpha(@window_fg_color, 0.12); }
textview.prompt-input, textview.prompt-input text { background-color: transparent; }
.composer-toolbar { margin-top: 2px; }
.attachment-chip { background: alpha(@window_fg_color, 0.07); border-radius: 8px; padding: 2px 5px; }
.attachment-chip button { min-width: 0; min-height: 0; padding: 3px; }
.composer-toolbar .permission-write { color: @warning_color; font-weight: 600; }
.turn-settings { padding: 14px; }

.command { font-family: monospace; font-size: 12px; font-weight: 600; }
.transcript { padding: 12px; }
.terminal-drawer { background: @sidebar_bg_color; padding: 4px 10px 6px; }
.terminal-grip { min-height: 10px; border-radius: 4px; }
.terminal-grip:hover, .terminal-grip:focus-visible { background: alpha(@window_fg_color, 0.09); }
.terminal-grip-bar { background: alpha(@window_fg_color, 0.35); border-radius: 2px; }
.side-grip { min-width: 9px; border-radius: 4px; }
.side-grip:hover, .side-grip:focus-visible { background: alpha(@window_fg_color, 0.10); }
.side-grip-bar { background: alpha(@window_fg_color, 0.26); border-radius: 2px; }
.session-tools button { min-width: 0; padding: 4px; }
.brand { color: @accent_color; font-weight: 700; }
.agent-subtabs > button { padding: 4px 8px; min-width: 0; }
.agent-ok { color: @success_color; }
.agent-error { color: @error_color; }
.agent-warning { color: @warning_color; }
.agent-running { color: @accent_color; }
.agent-muted { opacity: .65; }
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
    if tooltip:
        w.set_tooltip_text(tooltip)
        if icon:accessible(w,tooltip)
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
        self.preferences_store=PreferencesStore(PREFERENCES_STATE)
        self.preferences_error=""
        self.layout_state_error=False;self.workspace_state_error=False
        try:
            os.close(private_directory(PREFERENCES_STATE.parent))
            self.preferences=self.preferences_store.load()
        except Exception:
            self.preferences=preference_defaults()
            self.preferences_error="Preferences could not be read. Existing file preserved; restore defaults explicitly."
        self.settings_window=None;self.last_transport_health=None;self.foreground_usage=None
        self.palette=None;self.a11y_css=None;self.motion_override=False;self.a11y_signature=None
        self.apply_theme()
        theme = Gtk.IconTheme.get_for_display(Gdk.Display.get_default())
        assets = str(Path(__file__).resolve().parent / "assets")
        if assets not in theme.get_search_path():
            theme.add_search_path(assets)
        self.set_icon_name(ICON_NAME)
        self.set_default_size(1440, 900)
        self.rpc = None
        self.ready = False
        self.pending = {}
        self.session = SessionController()
        self.drafts = DraftStore()
        self.archived_draft_keys=set()
        self.draft_permissions = {}
        self.draft_models={};self.server_models={}
        self.pending_submission = None
        self.pending_steer=None
        self.attachments=();self.attachment_drafts={};self.attachment_chooser=None
        self.selected_skills=();self.skill_drafts={}
        self.questions={};self.notifications_enabled=True;self.attention_signature=None
        self.deferred_events = []
        self.launch_events = []
        self.transport_generation = 0
        self.closing = False
        self.stream_segments = {}
        self.stream_entries = {}
        self.history = HistoryPager()
        self.history_limits=HistoryLimits(STATE.with_name('history-limits.json'))
        self.history_items = {}
        self.local_user_messages = {}
        self.history_boundary = None
        self.history_view_context = None
        self.reference_scanning = False
        self.agent_activity = None
        self.executable = locate_codex()
        self.auth_state = "unknown"
        self.auth_generation = 0
        self.projects = []
        self.project = HOME
        self.workspace_selected=False;self.setup_window=None;self.setup_update=None
        self.catalog = list(STARTER)
        self.models=[]
        self.efforts=[]
        self.updating_picker=False
        self.approvals={}
        self.resolved_requests=ResolvedRequests()
        self.review_items={}
        self.file_previews=FilePreviews()
        self.active_approval_policy="never"
        self.active_sandbox_mode="read-only"
        self.session_data = []
        self.session_generation=0;self.session_cursor=None
        self.session_results_scope=None;self.session_results_state="unloaded"
        self.build()
        self.apply_accessibility()
        self.connect("close-request", self.quit_client)
        self.load_projects()
        self.refresh_reference()
        self.theme_signal=Adw.StyleManager.get_default().connect("notify::dark",lambda *_:self.refresh_theme_colors())
        self.check_cli(connect_after=self.preferences["auto_connect"])
        self.git_poll=GLib.timeout_add_seconds(8,self.poll_git)
        self.agent_poll=GLib.timeout_add_seconds(5,self.poll_activity_snapshot)

    @property
    def thread_id(self):return self.session.thread_id

    @property
    def turn_id(self):return self.session.turn_id

    @property
    def busy(self):return self.session.busy or self.pending_steer is not None or bool(getattr(self,"integrations",None) and self.integrations.blocking) or bool(getattr(self,"workflow",None) and self.workflow.blocking) or bool(getattr(self,"agents",None) and self.agents.blocking)

    def draft_key(self):
        return self.drafts.key(self.project,self.thread_id)

    def prompt_text(self):
        buf=self.prompt.get_buffer()
        return buf.get_text(buf.get_start_iter(),buf.get_end_iter(),False)

    def save_draft(self):
        if self.workspace_selected:
            self.drafts.save(self.draft_key(),self.prompt_text())
            self.drafts.remember_recovery(self.draft_key(),self.session.local_recovery_state())
            if self.attachments:self.attachment_drafts[self.draft_key()]=self.attachments
            else:self.attachment_drafts.pop(self.draft_key(),None)
            if self.selected_skills:self.skill_drafts[self.draft_key()]=self.selected_skills
            else:self.skill_drafts.pop(self.draft_key(),None)
            self.draft_permissions[self.draft_key()]=self.permission_selection()
            if self.models:self.draft_models[self.draft_key()]=self.model_choice()

    def restore_draft(self,permissions=None):
        self.attachments=self.attachment_drafts.get(self.draft_key(),()) if self.workspace_selected else ()
        self.selected_skills=self.skill_drafts.get(self.draft_key(),()) if self.workspace_selected else ()
        self.prompt.get_buffer().set_text(self.drafts.load(self.draft_key()) if self.workspace_selected else "")
        self.attachment_bar.render()
        sandbox,approval=permissions or self.draft_permissions.get(self.draft_key(),("read-only","never"))
        self.sandbox_dropdown.set_selected(SANDBOX_MODES.index(sandbox))
        self.approval_dropdown.set_selected(APPROVAL_POLICIES.index(approval))
        self.permissions_changed()
        if self.models:self.restore_model_choice()

    def switch_thread(self,ident,migrate=False,permissions=None):
        if ident==self.thread_id:return
        old=self.draft_key()
        self.save_draft()
        self.pending_steer=None
        self.session.select(ident)
        self.launch_events.clear()
        self.session.restore_local_recovery(self.drafts.recovery.get(self.draft_key()))
        self.foreground_usage=None
        self.reset_agent_activity()
        self.reset_transcript()
        self.clear_turn_reviews()
        if migrate:
            self.drafts.move(old,self.draft_key())
            if old in self.attachment_drafts:self.attachment_drafts[self.draft_key()]=self.attachment_drafts.pop(old)
            if old in self.skill_drafts:self.skill_drafts[self.draft_key()]=self.skill_drafts.pop(old)
            if old in self.draft_models:self.draft_models[self.draft_key()]=self.draft_models.pop(old)
            self.draft_permissions.pop(old,None)
        self.restore_draft(permissions)
        if hasattr(self,"integrations"):self.integrations.context_changed()
        if hasattr(self,"workflow"):self.workflow.context_changed()

    def build(self):
        root = box(spacing=0)
        self.set_content(root)
        self.side_widths=dict(DEFAULT_SIDE_WIDTHS);self.side_effective=dict(DEFAULT_SIDE_WIDTHS)
        self.side_grips={};self.side_drag_origin=None
        head = Adw.HeaderBar()
        title = Adw.WindowTitle(title="Codex Workbench", subtitle="Local engineering workspace · "+VERSION)
        head.set_title_widget(title)
        self.left_toggle=Gtk.ToggleButton(icon_name="sidebar-show-symbolic")
        self.left_toggle.set_tooltip_text("Toggle workspace drawer (Ctrl+B)")
        head.pack_start(self.left_toggle)
        head.pack_start(button("Getting Started", self.open_wizard, "Choose workspace, install, sign in and connect"))
        self.notifications_btn=Gtk.ToggleButton(icon_name="preferences-system-notifications-symbolic",active=True)
        self.notifications_btn.add_css_class("flat")
        self.notifications_btn.set_tooltip_text("Desktop notifications enabled")
        head.pack_end(self.notifications_btn)
        self.preferences_btn=button("",lambda *_:self.open_preferences(),"Open Settings (Ctrl+,)","preferences-system-symbolic")
        self.preferences_btn.add_css_class("flat");head.pack_end(self.preferences_btn)
        self.palette_btn=icon_button("system-search-symbolic","Quick actions (Ctrl+Shift+P)",lambda *_:self.open_palette());head.pack_end(self.palette_btn)
        head.pack_end(button("", self.open_docs, "Official Codex commands", "help-browser-symbolic"))
        self.right_toggle=Gtk.ToggleButton(icon_name="sidebar-show-right-symbolic")
        self.right_toggle.set_tooltip_text("Toggle inspector drawer (Ctrl+Shift+B)")
        head.pack_end(self.right_toggle)
        root.append(head)
        self.left_drawer=Adw.OverlaySplitView()
        self.left_drawer.set_vexpand(True)
        self.left_drawer.set_sidebar_width_unit(Adw.LengthUnit.PX)
        self.left_drawer.set_min_sidebar_width(MIN_SIDE_WIDTHS["workspaces"])
        self.left_drawer.set_max_sidebar_width(DEFAULT_SIDE_WIDTHS["workspaces"])
        self.left_drawer.set_sidebar_width_fraction(1.0)
        self.left_drawer.set_collapsed(False)
        root.append(self.left_drawer)
        side=box(margin=10);side.add_css_class("sidebar");side.set_hexpand(True)
        left_shell=box(Gtk.Orientation.HORIZONTAL,spacing=0);left_shell.add_css_class("sidebar")
        left_shell.append(side);left_shell.append(self.make_side_grip("workspaces"))
        self.left_drawer.set_sidebar(left_shell)
        row = box(Gtk.Orientation.HORIZONTAL)
        heading=label("WORKSPACES","section-label"); heading.set_hexpand(True); row.append(heading)
        row.append(button("",self.add_project,"Open an additional project","folder-open-symbolic"))
        side.append(row)
        self.project_list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.SINGLE)
        self.project_list.add_css_class("navigation-sidebar")
        self.project_list.connect("row-selected",self.select_project)
        side.append(scroll(self.project_list))
        row = box(Gtk.Orientation.HORIZONTAL,spacing=3)
        row.add_css_class("session-tools")
        h=label("SESSIONS","section-label");h.set_hexpand(True);row.append(h)
        self.new_btn=button("",self.new_session,"New session","list-add-symbolic")
        self.new_btn.add_css_class("flat");row.append(self.new_btn)
        refresh=button("",self.refresh_sessions,"Refresh sessions","view-refresh-symbolic")
        refresh.add_css_class("flat");row.append(refresh)
        self.archived_toggle=Gtk.ToggleButton(label="Archived",tooltip_text="Switch between active and archived sessions")
        self.archived_toggle.add_css_class("flat");self.archived_toggle.connect("toggled",lambda *_:self.refresh_sessions());row.append(self.archived_toggle)
        side.append(row)
        self.session_search=Gtk.SearchEntry(placeholder_text="Search sessions")
        self.session_search.connect("search-changed",lambda *_:self.refresh_sessions())
        side.append(self.session_search)
        self.session_list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.SINGLE)
        self.session_list.add_css_class("navigation-sidebar")
        self.session_list.connect("row-activated", self.resume_session)
        self.session_list.connect("row-selected",lambda *_:self.update_session_actions())
        side.append(scroll(self.session_list))
        session_tools=box(Gtk.Orientation.HORIZONTAL,spacing=3)
        session_tools.add_css_class("session-tools")
        self.session_menu=Gtk.MenuButton(label="Actions",tooltip_text="Actions for the selected session")
        self.session_menu.add_css_class("flat")
        popover,self.session_menu_rename,self.session_menu_archive,self.session_menu_delete=self.make_session_menu()
        self.session_menu.set_popover(popover);session_tools.append(self.session_menu)
        self.session_more=button("",lambda *_:self.refresh_sessions(more=True),"Load more matching sessions","go-down-symbolic")
        self.session_more.add_css_class("flat");session_tools.append(self.session_more)
        self.unsent_menu=Gtk.MenuButton(label="Drafts",tooltip_text="Unsent drafts in this workspace")
        self.unsent_menu.add_css_class("flat");self.unsent_menu.set_visible(False)
        self.unsent_popover=Gtk.Popover()
        self.unsent_popover.connect("notify::visible",lambda pop,*_:self.populate_unsent_drafts() if pop.get_visible() else None)
        self.unsent_menu.set_popover(self.unsent_popover);session_tools.append(self.unsent_menu)
        self.session_hint=label("","dim-label");self.session_hint.set_hexpand(True);self.session_hint.set_ellipsize(3)
        session_tools.append(self.session_hint);side.append(session_tools)
        self.right_drawer=Adw.OverlaySplitView()
        self.right_drawer.set_sidebar_position(Gtk.PackType.END)
        self.right_drawer.set_sidebar_width_unit(Adw.LengthUnit.PX)
        self.right_drawer.set_min_sidebar_width(MIN_SIDE_WIDTHS["inspector"])
        self.right_drawer.set_max_sidebar_width(DEFAULT_SIDE_WIDTHS["inspector"])
        self.right_drawer.set_sidebar_width_fraction(1.0)
        self.right_drawer.set_collapsed(False)
        self.left_drawer.set_content(self.right_drawer)
        center=box(margin=16);center.set_hexpand(True)
        self.right_drawer.set_content(center)
        project_header=box(Gtk.Orientation.HORIZONTAL,spacing=3)
        self.project_title=label("Workspace","heading");self.project_title.set_hexpand(True);self.project_title.set_ellipsize(3);project_header.append(self.project_title)
        self.find_btn=icon_button("edit-find-symbolic","Find in conversation (Ctrl+Shift+F)",lambda *_:self.find_conversation());project_header.append(self.find_btn)
        self.follow_btn=Gtk.ToggleButton(icon_name="media-playback-pause-symbolic",active=self.preferences["follow_responses"])
        self.follow_btn.add_css_class("flat");project_header.append(self.follow_btn)
        self.follow_btn.connect("toggled",self.follow_changed)
        self.latest_btn=icon_button("go-bottom-symbolic","Jump to latest message (Ctrl+Shift+J)",lambda *_:self.jump_latest());project_header.append(self.latest_btn)
        center.append(project_header)
        self.project_path=label(str(HOME),"dim-label",True);center.append(self.project_path)
        self.transcript=Gtk.TextView(editable=False,cursor_visible=True,wrap_mode=Gtk.WrapMode.WORD_CHAR)
        accessible(self.transcript,"Conversation transcript","Read-only loaded messages. Use keyboard selection and copy, or find text.")
        self.transcript.add_css_class("transcript")
        find_keys=Gtk.EventControllerKey.new();find_keys.connect("key-pressed",self.find_key);self.transcript.add_controller(find_keys)
        self.transcript.set_top_margin(10);self.transcript.set_bottom_margin(10)
        self.transcript.set_left_margin(14);self.transcript.set_right_margin(14)
        self.buffer=self.transcript.get_buffer()
        self.transcript_end_mark=self.buffer.create_mark("workbench-end",self.buffer.get_end_iter(),False)
        self.buffer.create_tag("speaker",weight=700)
        self.buffer.create_tag("dim",foreground="#8b98a8")
        configure_markdown(self.buffer)
        self.history_bar=box(Gtk.Orientation.HORIZONTAL,spacing=6)
        self.history_button=button("Load older messages",self.load_history,"Load the preceding page of saved conversation turns")
        self.history_button.add_css_class("flat")
        self.history_bar.append(self.history_button)
        self.history_retry=button("Retry details",lambda *_:self.load_history(retry=True),
                                  "Retry the next omitted turn by its exact ID")
        self.history_retry.add_css_class("flat")
        self.history_bar.append(self.history_retry)
        self.history_hint=label("","dim-label");self.history_hint.set_hexpand(True);self.history_hint.set_ellipsize(3)
        self.history_bar.append(self.history_hint);center.append(self.history_bar)
        self.history_bar.set_visible(False)
        self.find=ConversationFind(self);center.append(self.find)
        self.transcript_scroll=scroll(self.transcript);center.append(self.transcript_scroll)
        self.composer=box(margin=6,spacing=4);self.composer.add_css_class("message-composer")
        composer=self.composer
        # Compact, growing input: the message takes priority over controls.
        self.prompt=Gtk.TextView(wrap_mode=Gtk.WrapMode.WORD_CHAR,accepts_tab=False)
        accessible(self.prompt,"Message composer","Enter adds a line; Ctrl+Enter sends or steers when available. Tab moves focus out.")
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
        self.attachment_bar=AttachmentBar(self);composer.append(self.attachment_bar)
        composer.append(prompt_overlay)
        if hasattr(Gdk,"FileList"):
            drop=Gtk.DropTarget.new(Gdk.FileList.__gtype__,Gdk.DragAction.COPY)
            drop.connect("drop",self.drop_attachments);composer.add_controller(drop)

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
            accessible(control,title)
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
        self.attach_btn=button("",self.choose_attachments,"Attach local images or file references","mail-attachment-symbolic")
        self.attach_btn.add_css_class("flat");ctr.append(self.attach_btn)
        self.stop_btn=button("",self.stop_turn,"Stop the current turn","media-playback-stop-symbolic")
        self.stop_btn.add_css_class("flat");ctr.append(self.stop_btn)
        self.send_btn=button("",self.send_prompt,"Send message (Ctrl+Enter)","go-up-symbolic")
        self.send_btn.add_css_class("suggested-action")
        self.send_btn.add_css_class("circular");self.steer_mode=False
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
        inspect=box(margin=12);inspect.add_css_class("inspector");inspect.set_hexpand(True)
        right_shell=box(Gtk.Orientation.HORIZONTAL,spacing=0);right_shell.add_css_class("inspector")
        right_shell.append(self.make_side_grip("inspector"));right_shell.append(inspect)
        self.right_drawer.set_sidebar(right_shell)
        self.tabs=Gtk.Stack();self.tabs.set_vexpand(True)
        switch=Gtk.StackSwitcher(stack=self.tabs);switch.add_css_class("inspector-tabs");switch.set_halign(Gtk.Align.CENTER);inspect.append(switch)
        inspect.append(self.tabs)
        ref=box()
        self.ref_search=Gtk.SearchEntry(placeholder_text="Search commands, flags and slash actions")
        self.ref_search.connect("search-changed",lambda *_:self.refresh_reference())
        ref.append(self.ref_search)
        bar=box(Gtk.Orientation.HORIZONTAL)
        self.ref_status=label("Starter reference","dim-label",True);self.ref_status.set_hexpand(True);bar.append(self.ref_status)
        self.ref_scan_btn=button("",self.scan_reference,"Discover commands from installed CLI help","view-refresh-symbolic")
        bar.append(self.ref_scan_btn);ref.append(bar)
        self.ref_list=Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        self.ref_list.add_css_class("boxed-list")
        ref.append(scroll(self.ref_list))
        self.file_explorer=FileExplorer(self)
        self.git_inspector=GitInspector(self)
        self.tabs.add_titled(self.file_explorer,"files","Files").set_icon_name("folder-symbolic")
        self.tabs.add_titled(self.git_inspector,"git","Git").set_icon_name("document-edit-symbolic")
        self.tabs.add_titled(ref,"reference","Reference").set_icon_name("help-browser-symbolic")
        self.agent_inspector=AgentInspector(self)
        self.activity=self.agent_inspector.diagnostic_view
        self.tabs.add_titled(self.agent_inspector,"activity","Activity").set_icon_name("view-list-symbolic")
        approval_panel=box()
        self.question_summary=label("","section-label",True)
        self.question_rows=box(spacing=8)
        self.question_summary.set_visible(False)
        approval_panel.append(self.question_summary)
        requests=box(spacing=10);requests.append(self.question_rows)
        requests.append(label("APPROVALS","section-label"))
        self.approval_summary=label("No pending approvals.","dim-label",True)
        requests.append(self.approval_summary)
        self.approval_rows=box(spacing=12)
        requests.append(self.approval_rows);approval_panel.append(scroll(requests))
        self.approval_page=self.tabs.add_titled(approval_panel,"approvals","Requests")
        self.approval_page.set_icon_name("security-high-symbolic")
        self.integrations=IntegrationsPanel(self)
        self.tabs.add_titled(self.integrations,"integrations","Integrations").set_icon_name("application-x-addon-symbolic")
        self.workflow=WorkflowPanel(self,WORKFLOW_STATE)
        self.tabs.add_titled(self.workflow,"workflow","Workflow").set_icon_name("view-list-bullet-symbolic")
        self.agents=AgentPool(self,AGENT_STATE)
        self.agent_page=self.tabs.add_titled(self.agents,"agents","Agents")
        self.agent_page.set_icon_name("system-users-symbolic")
        self.tabs.set_visible_child_name("reference")
        self.terminal_height=DEFAULT_TERMINAL_HEIGHT;self.terminal_drag_origin=None
        self.terminal_panel=TerminalPanel(self)
        self.terminal_drawer=Gtk.Revealer(transition_type=Gtk.RevealerTransitionType.SLIDE_UP,transition_duration=180)
        self.terminal_drawer.set_child(self.terminal_panel)
        self.terminal_drawer.set_vexpand(False);self.terminal_drawer.set_visible(False)
        self.terminal_drawer.connect("notify::child-revealed",self.terminal_reveal_finished)
        root.append(self.terminal_drawer)
        # Track drag coordinates on the stable root rather than the moving grip.
        drag=Gtk.GestureDrag();drag.set_button(1)
        drag.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        drag.connect("drag-begin",self.drawer_drag_begin,root)
        drag.connect("drag-update",self.drawer_drag_update)
        drag.connect("drag-end",self.drawer_drag_end)
        root.add_controller(drag)
        self.tabs.connect("notify::visible-child-name",lambda *_:(self.poll_git_once(),self.integrations.on_visible()))
        self.configure_drawers()
        self.connect("realize",self.watch_window_size)
        foot=box(Gtk.Orientation.HORIZONTAL,spacing=8);foot.add_css_class("statusbar")
        self.terminal_toggle=Gtk.ToggleButton(tooltip_text="Toggle terminal drawer (Ctrl+grave)")
        self.terminal_toggle.add_css_class("flat")
        term_control=box(Gtk.Orientation.HORIZONTAL,spacing=4)
        term_control.append(Gtk.Image.new_from_icon_name("utilities-terminal-symbolic"))
        term_control.append(label("Terminal"))
        self.terminal_chevron=Gtk.Image.new_from_icon_name("pan-up-symbolic");term_control.append(self.terminal_chevron)
        self.terminal_toggle.set_child(term_control)
        self.terminal_toggle.connect("toggled",lambda b:self.set_terminal_visible(b.get_active()))
        foot.append(self.terminal_toggle)
        self.requests_btn=button("Requests",lambda *_:self.open_requests(),"Open pending questions and approvals")
        self.requests_btn.add_css_class("flat");self.requests_btn.set_visible(False);foot.append(self.requests_btn)
        self.agents_btn=button("Agents",lambda *_:self.open_agents(),"Open parallel agents and their pending requests")
        self.agents_btn.add_css_class("flat");self.agents_btn.set_visible(False);foot.append(self.agents_btn)
        self.status=label("Not connected");self.status.set_hexpand(True);self.status.set_ellipsize(3);foot.append(self.status)
        self.writer_retry_btn=button("Retry",self.retry_writer,"Close this conversation in the other Codex client, then retry opening it without resending a prompt")
        self.writer_retry_btn.add_css_class("flat");self.writer_retry_btn.set_visible(False);foot.append(self.writer_retry_btn)
        self.reconnect_btn=button("Reconnect",self.recover_clicked,"Reconnect and reconcile the current conversation without resending prompts")
        self.reconnect_btn.add_css_class("flat");foot.append(self.reconnect_btn)
        foot.append(label("Codex Workbench "+VERSION,"dim-label"));root.append(foot)
        self.notifications_btn.connect("toggled",self.notifications_changed)
        self.connect("notify::is-active",self.window_activity_changed)
        self.say("Welcome to Codex Workbench", "Choose a workspace and connect your local Codex CLI. The reference library works offline.")
        self.permissions_changed()
        name_controls(root)
        accessible(self.project_list,"Workspaces");accessible(self.session_list,"Sessions")
        accessible(self.terminal_toggle,"Toggle integrated terminal")
        self.update_follow_icon()
        self.update_controls()

    def configure_drawers(self):
        """Independent animated drawers, with saved visibility."""
        try:
            state=read_json(LAYOUT_STATE,{})
        except (OSError,ValueError,RecursionError):
            self.layout_state_error=True;state={}
        self.notifications_enabled=state.get("desktop_notifications",True) is not False
        self.notifications_btn.set_active(self.notifications_enabled)
        self.update_notification_icon()
        for key,default in DEFAULT_SIDE_WIDTHS.items():
            value=state.get(key+"_width",default)
            if type(value) is int:self.side_widths[key]=max(MIN_SIDE_WIDTHS[key],min(MAX_SIDE_WIDTHS[key],value))
        height=state.get("terminal_height",DEFAULT_TERMINAL_HEIGHT)
        if type(height) is int:self.terminal_height=max(MIN_TERMINAL_HEIGHT,min(MAX_TERMINAL_HEIGHT,height))
        self.apply_terminal_height()
        pairs=((self.left_drawer,self.left_toggle,"workspaces"),(self.right_drawer,self.right_toggle,"inspector"))
        for drawer,toggle,key in pairs:
            visible=state.get(key,True) is not False
            drawer.set_show_sidebar(visible)
            toggle.set_active(visible)
            toggle.connect("toggled",lambda control,d=drawer:d.set_show_sidebar(control.get_active()))
            drawer.connect("notify::show-sidebar",lambda source,_pspec,t=toggle:self.drawer_changed(source,t))
        self.apply_side_widths()

    def drawer_changed(self,drawer,toggle):
        if toggle.get_active()!=drawer.get_show_sidebar():
            toggle.set_active(drawer.get_show_sidebar())
        self.apply_side_widths()
        self.save_layout()
        if drawer is self.right_drawer and drawer.get_show_sidebar():
            self.poll_git_once();self.integrations.on_visible()

    def save_layout(self):
        if not self.layout_state_error:
            try:
                write_json(LAYOUT_STATE,{"workspaces":self.left_drawer.get_show_sidebar(),"inspector":self.right_drawer.get_show_sidebar(),"terminal_height":self.terminal_height,
                    "workspaces_width":self.side_widths["workspaces"],"inspector_width":self.side_widths["inspector"],"desktop_notifications":self.notifications_enabled})
            except (OSError,ValueError):self.layout_state_error=True
        if self.settings_window:self.settings_window.sync_layout()

    def set_preferred_dimension(self,key,value):
        if key=="terminal":
            self.terminal_height=max(MIN_TERMINAL_HEIGHT,min(MAX_TERMINAL_HEIGHT,int(value)))
            self.apply_terminal_height()
        elif key in DEFAULT_SIDE_WIDTHS:
            self.side_widths[key]=max(MIN_SIDE_WIDTHS[key],min(MAX_SIDE_WIDTHS[key],int(value)))
            self.apply_side_widths()
        self.save_layout()

    def reset_layout(self):
        self.layout_state_error=False
        self.side_widths=dict(DEFAULT_SIDE_WIDTHS)
        self.terminal_height=DEFAULT_TERMINAL_HEIGHT
        self.left_drawer.set_show_sidebar(True);self.right_drawer.set_show_sidebar(True)
        self.set_terminal_visible(False);self.apply_side_widths();self.apply_terminal_height();self.save_layout()

    def apply_theme(self):
        scheme={"system":Adw.ColorScheme.DEFAULT,"light":Adw.ColorScheme.FORCE_LIGHT,"dark":Adw.ColorScheme.FORCE_DARK}
        Adw.StyleManager.get_default().set_color_scheme(scheme[self.preferences["theme"]])

    def refresh_theme_colors(self):
        def visit(widget):
            if isinstance(widget,Gtk.TextView):
                buf=widget.get_buffer();refresh_markdown_palette(buf);refresh_diff_palette(buf)
            child=widget.get_first_child()
            while child:
                visit(child);child=child.get_next_sibling()
        for win in Gtk.Window.list_toplevels():
            if win is self or win.get_application() is self.get_application() or win.get_transient_for() is self:visit(win)

    def apply_accessibility(self):
        p=self.preferences
        signature=tuple(p[k] for k in ("text_scale","terminal_scale","reduce_motion","strong_focus"))
        if signature==self.a11y_signature:return
        self.a11y_signature=signature
        if self.a11y_css is None:
            self.a11y_css=Gtk.CssProvider()
            Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(),self.a11y_css,Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION+1)
        scale=p["text_scale"]
        css=f"textview.transcript, textview.prompt-input {{ font-size: {scale}%; }}"
        if p["strong_focus"]:css+=" :focus-visible { outline: 3px solid @accent_color; outline-offset: -2px; }"
        self.a11y_css.load_from_data(css.encode())
        self.terminal_drawer.set_transition_duration(0 if p["reduce_motion"] else 180)
        settings=Gtk.Settings.get_default()
        if p["reduce_motion"] and not self.motion_override:
            settings.set_property("gtk-enable-animations",False);self.motion_override=True
        elif not p["reduce_motion"] and self.motion_override:
            settings.reset_property("gtk-enable-animations");self.motion_override=False
        term=self.terminal_panel.term
        if term is not None:term.set_font_scale(p["terminal_scale"]/100)

    def adjust_text_scale(self,delta):
        current=TEXT_SCALES.index(self.preferences["text_scale"])
        target=100 if delta==0 else TEXT_SCALES[max(0,min(len(TEXT_SCALES)-1,current+delta))]
        if target!=self.preferences["text_scale"]:self.change_preferences({"text_scale":target})

    def update_follow_icon(self):
        active=self.follow_btn.get_active()
        self.follow_btn.set_icon_name("media-playback-pause-symbolic" if active else "media-playback-start-symbolic")
        text="Pause auto-follow" if active else "Resume auto-follow"
        self.follow_btn.set_tooltip_text(text+" (does not interrupt the agent)")
        accessible(self.follow_btn,text)

    def follow_changed(self,b):
        if getattr(self,"sync_follow",False):return
        if not self.change_preferences({"follow_responses":b.get_active()}):
            self.sync_follow=True;b.set_active(self.preferences["follow_responses"]);self.sync_follow=False
        self.update_follow_icon()

    def find_conversation(self):
        self.find.show_find()

    def find_key(self,_ctrl,key,_code,mods):
        if key in (Gdk.KEY_f,Gdk.KEY_F) and mods & Gtk.accelerator_get_default_mod_mask()==Gdk.ModifierType.CONTROL_MASK:
            self.find_conversation();return True
        return False

    def jump_latest(self):
        if self.find.get_visible():self.find.hide_find()
        self.buffer.place_cursor(self.buffer.get_end_iter())
        self.scroll_transcript()

    def loaded_transcript_text(self):
        return self.buffer.get_text(self.buffer.get_start_iter(),self.buffer.get_end_iter(),False)

    def copy_loaded_transcript(self):
        self.get_clipboard().set(self.loaded_transcript_text())
        self.set_status("Loaded conversation copied (plain text)")

    def focus_composer(self):
        self.prompt.grab_focus()

    def open_inspector_tab(self,name):
        self.right_drawer.set_show_sidebar(True);self.tabs.set_visible_child_name(name)
        child=self.tabs.get_visible_child()
        if child:child.child_focus(Gtk.DirectionType.TAB_FORWARD)

    def focus_sessions(self):
        self.left_drawer.set_show_sidebar(True);self.session_search.grab_focus()

    def focus_cycle(self,reverse=False):
        regions=[]
        if self.left_drawer.get_show_sidebar():regions.append((self.left_drawer.get_sidebar(),self.session_search))
        regions.extend(((self.transcript,self.transcript),(self.composer,self.prompt)))
        if self.right_drawer.get_show_sidebar():regions.append((self.right_drawer.get_sidebar(),self.tabs.get_visible_child()))
        if self.terminal_drawer.get_reveal_child() and self.terminal_panel.term:regions.append((self.terminal_panel,self.terminal_panel.term))
        focus=self.get_focus()
        index=next((i for i,(root,_target) in enumerate(regions) if focus is not None and (focus is root or focus.is_ancestor(root))),-1)
        if index==-1 and reverse:index=0
        for step in range(1,len(regions)+1):
            _,target=regions[(index+(-step if reverse else step))%len(regions)]
            if target and target.is_sensitive() and (target.grab_focus() or target.child_focus(Gtk.DirectionType.TAB_FORWARD)):return

    def palette_workspace(self,path):
        if self.busy or self.git_inspector.operation or path not in self.projects:return
        for i,p in enumerate(self.projects):
            if p==path:
                row=self.project_list.get_row_at_index(i)
                if row:self.project_list.select_row(row)
                return

    def palette_entries(self):
        shortcuts=self.preferences["shortcuts"]
        def key(action):return shortcut_label(shortcuts[action]) if action in shortcuts else ""
        entries=[
            ("Find in conversation","search messages chat",key("find-conversation"),self.find_conversation,True),
            ("Focus composer","write prompt message",key("focus-composer"),self.focus_composer,True),
            ("Jump to latest message","scroll bottom",key("latest"),self.jump_latest,True),
            ("Copy loaded conversation as plain text","clipboard transcript","",self.copy_loaded_transcript,bool(self.buffer.get_char_count())),
            ("Search sessions","workspace history","",self.focus_sessions,True),
            ("Toggle workspace drawer","sidebar left",key("toggle-workspaces"),self.toggle_workspace_drawer,True),
            ("Toggle inspector drawer","sidebar right",key("toggle-inspector"),self.toggle_inspector_drawer,True),
            ("Toggle terminal drawer","shell bottom",key("toggle-terminal"),self.toggle_terminal_drawer,self.workspace_selected),
            ("Search CLI reference","commands help flags",key("reference"),self.open_reference,True),
            ("Open settings","preferences appearance",key("preferences"),self.open_preferences,True),
            ("Open diagnostics","health resources",key("diagnostics"),self.open_diagnostics,True),
            ("Increase conversation text size","zoom larger accessibility","Ctrl++",lambda:self.adjust_text_scale(1),self.preferences["text_scale"]<TEXT_SCALES[-1]),
            ("Decrease conversation text size","zoom smaller accessibility","Ctrl+-",lambda:self.adjust_text_scale(-1),self.preferences["text_scale"]>100),
            ("Reset conversation text size","zoom default","Ctrl+0",lambda:self.adjust_text_scale(0),self.preferences["text_scale"]!=100)]
        for name,title in (("files","Files"),("git","Git"),("activity","Activity"),("approvals","Requests"),("integrations","Integrations"),("workflow","Workflow"),("agents","Agents")):
            entries.append(("Open "+title,"inspector "+name,"",lambda page=name:self.open_inspector_tab(page),True))
        for path in self.projects:
            entries.append(("Workspace: "+path.name,str(path),"",lambda p=path:self.palette_workspace(p),not self.busy and not self.git_inspector.operation and path!=self.project))
        return entries

    def open_palette(self):
        if self.closing:return
        if self.palette is None:self.palette=ActionPalette(self)
        self.palette.present();self.palette.entry.grab_focus()

    def apply_shortcuts(self):
        for name,accel in self.preferences["shortcuts"].items():
            self.get_application().set_accels_for_action("app."+name,[accel])
        for name,btn in (("toggle-workspaces",self.left_toggle),("toggle-inspector",self.right_toggle),
                         ("toggle-terminal",self.terminal_toggle),("preferences",self.preferences_btn),("palette",self.palette_btn),("find-conversation",self.find_btn),("latest",self.latest_btn)):
            tip=SHORTCUTS[name][0]+" ("+shortcut_label(self.preferences["shortcuts"][name])+")"
            btn.set_tooltip_text(tip);accessible(btn,SHORTCUTS[name][0],tip)

    def change_preferences(self,changes,reset=False):
        if self.preferences_error and not reset:
            self.set_status(self.preferences_error);return False
        previous=self.preferences
        candidate=preference_defaults() if reset else {**previous,**changes}
        try:self.preferences=self.preferences_store.save(candidate)
        except Exception:
            self.preferences_error="Could not save preferences. Existing values retained; reopen if changed externally."
            self.set_status(self.preferences_error);return False
        self.preferences_error=""
        self.apply_theme();self.apply_shortcuts();self.apply_accessibility()
        self.sync_follow=True;self.follow_btn.set_active(self.preferences["follow_responses"]);self.sync_follow=False;self.update_follow_icon()
        if self.terminal_panel.term is not None:self.terminal_panel.term.set_scrollback_lines(self.preferences["scrollback"])
        if any(previous[k]!=self.preferences[k] for k in ("model_mode","model_id","effort_mode","effort_id")):
            for key in list(self.draft_models):
                if key[1] is None and key!=self.draft_key() and not self.drafts.load(key).strip() and not self.attachment_drafts.get(key) and not self.skill_drafts.get(key):
                    self.draft_models.pop(key,None)
            if self.workspace_selected and not self.thread_id and not self.busy and not self.prompt_text().strip() and not self.attachments and not self.selected_skills:
                self.apply_default_model();self.save_draft()
        self.set_status("Preferences saved");self.update_controls();return True

    def open_preferences(self,page="general"):
        if self.settings_window is None:self.settings_window=SettingsWindow(self,VERSION)
        self.settings_window.open(page)

    def open_diagnostics(self):
        self.open_preferences("diagnostics")

    def make_side_grip(self,key):
        grip=Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        grip.add_css_class("side-grip");grip.set_cursor_from_name("col-resize")
        grip.set_tooltip_text("Drag to resize drawer width (Left/Right when focused)")
        grip.set_focusable(True);grip.set_vexpand(True);accessible(grip,"Resize "+key+" drawer","Use Left and Right arrow keys.")
        mark=Gtk.Box();mark.add_css_class("side-grip-bar");mark.set_size_request(3,42)
        mark.set_halign(Gtk.Align.CENTER);mark.set_valign(Gtk.Align.CENTER);mark.set_vexpand(True)
        grip.append(mark);self.side_grips[key]=grip
        keys=Gtk.EventControllerKey.new()
        def keypress(_keys,val,_code,_state):
            if val not in (Gdk.KEY_Left,Gdk.KEY_Right):return False
            sign=1 if val==Gdk.KEY_Right else -1
            if key=="inspector":sign=-sign
            self.resize_side(key,self.side_effective[key]+24*sign);return True
        keys.connect("key-pressed",keypress);grip.add_controller(keys)
        return grip

    def watch_window_size(self,*_):
        surface=self.get_surface()
        if surface:surface.connect("layout",lambda _surface,width,_height:self.apply_side_widths(width))

    def side_drawers(self):
        return {"workspaces":self.left_drawer,"inspector":self.right_drawer}

    def apply_side_widths(self,window_width=None):
        # Keep both preferred widths, but proportionally fit the visible drawers.
        total=window_width or self.get_width() or self.get_default_size()[0]
        drawers=self.side_drawers()
        active=[key for key,drawer in drawers.items() if drawer.get_show_sidebar()]
        widths=dict(self.side_widths)
        minima=sum(MIN_SIDE_WIDTHS[key] for key in active)
        desired=sum(widths[key] for key in active)
        budget=max(minima,total-MIN_CHAT_WIDTH)
        if desired>budget and desired>minima:
            ratio=(budget-minima)/(desired-minima)
            for key in active:widths[key]=MIN_SIDE_WIDTHS[key]+int((widths[key]-MIN_SIDE_WIDTHS[key])*ratio)
        self.side_effective=widths
        for key,drawer in drawers.items():
            drawer.set_max_sidebar_width(widths[key])

    def resize_side(self,key,width,save=True):
        total=self.get_width() or self.get_default_size()[0]
        other="inspector" if key=="workspaces" else "workspaces"
        other_width=self.side_effective[other] if self.side_drawers()[other].get_show_sidebar() else 0
        max_width=max(MIN_SIDE_WIDTHS[key],min(MAX_SIDE_WIDTHS[key],total-MIN_CHAT_WIDTH-other_width))
        self.side_widths[key]=max(MIN_SIDE_WIDTHS[key],min(int(width),max_width))
        self.apply_side_widths()
        if save:self.save_layout()

    def drawer_drag_begin(self,gesture,x,y,root):
        self.side_drag_origin=None;self.terminal_drag_origin=None
        for key,grip in self.side_grips.items():
            if not self.side_drawers()[key].get_show_sidebar():continue
            ok,bounds=grip.compute_bounds(root)
            if ok and bounds.get_x()<=x<=bounds.get_x()+bounds.get_width() and bounds.get_y()<=y<=bounds.get_y()+bounds.get_height():
                sidebar=self.side_drawers()[key].get_sidebar()
                self.side_drag_origin=(key,sidebar.get_width() or self.side_effective[key])
                grip.grab_focus();gesture.set_state(Gtk.EventSequenceState.CLAIMED);return
        self.terminal_drag_begin(gesture,x,y,root)

    def drawer_drag_update(self,gesture,dx,dy):
        if self.side_drag_origin is not None:
            key,start=self.side_drag_origin
            self.resize_side(key,start+(dx if key=="workspaces" else -dx),save=False)
        else:self.terminal_drag_update(gesture,dx,dy)

    def drawer_drag_end(self,gesture,dx,dy):
        if self.side_drag_origin is not None:
            self.side_drag_origin=None;self.save_layout()
        else:self.terminal_drag_end(gesture,dx,dy)

    def terminal_height_limit(self):
        # Leave space for the composer and main workspace on smaller displays.
        window_height=self.get_height() or self.get_default_size()[1]
        return max(MIN_TERMINAL_HEIGHT,min(MAX_TERMINAL_HEIGHT,window_height-340))

    def apply_terminal_height(self):
        effective=max(MIN_TERMINAL_HEIGHT,min(self.terminal_height,self.terminal_height_limit()))
        self.terminal_panel.set_body_height(effective)

    def resize_terminal(self,height,save=True):
        self.terminal_height=max(MIN_TERMINAL_HEIGHT,min(int(height),self.terminal_height_limit()))
        self.apply_terminal_height()
        if save:self.save_layout()

    def terminal_drag_begin(self,gesture,x,y,root):
        self.terminal_drag_origin=None
        if not self.terminal_drawer.get_reveal_child() or not self.terminal_panel.grip.get_visible():
            gesture.set_state(Gtk.EventSequenceState.DENIED);return
        ok,bounds=self.terminal_panel.grip.compute_bounds(root)
        if not ok or not (bounds.get_x()<=x<=bounds.get_x()+bounds.get_width()
                          and bounds.get_y()<=y<=bounds.get_y()+bounds.get_height()):
            gesture.set_state(Gtk.EventSequenceState.DENIED);return
        self.terminal_drag_origin=self.terminal_panel.body_height
        self.terminal_panel.grip.grab_focus()
        gesture.set_state(Gtk.EventSequenceState.CLAIMED)

    def terminal_drag_update(self,_gesture,_x,dy):
        if self.terminal_drag_origin is not None:
            self.resize_terminal(self.terminal_drag_origin-dy,save=False)

    def terminal_drag_end(self,_gesture,_x,_dy):
        if self.terminal_drag_origin is not None:
            self.terminal_drag_origin=None;self.save_layout()

    def set_terminal_visible(self,visible):
        if visible and not self.workspace_selected:
            self.set_status("Choose a workspace first in Getting Started");return
        if visible:
            self.apply_terminal_height();self.terminal_drawer.set_visible(True)
        self.terminal_drawer.set_reveal_child(visible)
        if not visible and not self.terminal_drawer.get_child_revealed():self.terminal_drawer.set_visible(False)
        self.terminal_chevron.set_from_icon_name("pan-down-symbolic" if visible else "pan-up-symbolic")
        if self.terminal_toggle.get_active()!=visible:self.terminal_toggle.set_active(visible)
        if visible:self.terminal_panel.show_shell()

    def terminal_reveal_finished(self,*_):
        if not self.terminal_drawer.get_reveal_child() and not self.terminal_drawer.get_child_revealed():
            self.terminal_drawer.set_visible(False)

    def toggle_terminal_drawer(self):
        self.set_terminal_visible(not self.terminal_drawer.get_reveal_child())

    def poll_git_once(self):
        if self.right_drawer.get_show_sidebar() and self.tabs.get_visible_child_name()=="git":
            self.git_inspector.refresh(quiet=True)
            self.git_inspector.repo_controls.refresh_auth()

    def poll_git(self):
        self.poll_git_once()
        return True

    def toggle_workspace_drawer(self):
        self.left_drawer.set_show_sidebar(not self.left_drawer.get_show_sidebar())

    def toggle_inspector_drawer(self):
        self.right_drawer.set_show_sidebar(not self.right_drawer.get_show_sidebar())
        self.poll_git_once()

    def open_reference(self):
        self.right_drawer.set_show_sidebar(True)
        self.tabs.set_visible_child_name("reference")
        self.ref_search.grab_focus()

    def unsent_draft_keys(self):
        if not self.workspace_selected:return []
        keys=set(self.drafts.keys(self.project,self.attachment_drafts,self.skill_drafts))
        key=self.draft_key()
        if self.prompt_text().strip() or self.attachments or self.selected_skills:keys.add(key)
        else:keys.discard(key)
        if self.session.phase=="archived" and self.thread_id:keys.add(key)
        return sorted(keys,key=lambda k:(k[1] is not None,k[1] or ""))

    def archived_recovery_available(self,key):
        # Narrow exception to the busy guard: only the exact archived source,
        # and never while some other subsystem still owns the workspace lock.
        return bool(self.ready and self.workspace_selected and self.session.phase=="archived"
                    and self.session.operation is None and key==self.draft_key()
                    and key in self.archived_draft_keys and self.pending_steer is None
                    and not self.git_inspector.operation and not self.agents.blocking
                    and not self.integrations.blocking and not self.workflow.blocking)

    def draft_action_available(self,key):
        return bool(not self.git_inspector.operation and (not self.busy or self.archived_recovery_available(key)))

    def draft_has_content(self,key):
        if key==self.draft_key():return bool(self.prompt_text().strip() or self.attachments or self.selected_skills)
        return bool(self.drafts.load(key).strip() or self.attachment_drafts.get(key) or self.skill_drafts.get(key))

    def update_unsent_menu(self):
        if not hasattr(self,"unsent_menu") or not hasattr(self,"prompt"):return
        count=len(self.unsent_draft_keys())
        self.unsent_menu.set_visible(bool(count))
        self.unsent_menu.set_sensitive(bool(count and ((not self.busy and not (getattr(self,"git_inspector",None) and self.git_inspector.operation))
                    or (self.session.phase=="archived" and self.archived_recovery_available(self.draft_key())))))
        if self.session.phase=="archived":
            self.unsent_menu.set_tooltip_text("Archived session recovery · restore or copy a retained draft")
            accessible(self.unsent_menu,"Archived session recovery","Restore or copy the archived conversation's retained draft")
        else:
            self.unsent_menu.set_tooltip_text(f"{count} unsent draft(s) in this workspace · held in memory")
            accessible(self.unsent_menu,"Unsent drafts",f"{count} local draft(s)")

    def populate_unsent_drafts(self):
        self.save_draft()
        content=box(spacing=4,margin=6)
        content.append(label("Unsent drafts · this workspace","dim-label"))
        rows=box(spacing=2)
        for key in self.unsent_draft_keys():
            preview=" ".join(self.drafts.load(key).split())[:80] or ("Attachments / skills" if self.draft_has_content(key) else "Archived conversation")
            state=self.drafts.recovery.get(key)
            detail="New session" if key[1] is None else "Replacement needed" if state=="replacement" else "Empty session" if state in ("unsent","rejected") else "Session "+key[1][-8:]
            if key in self.archived_draft_keys:detail="Archived · restore to open"
            attachments=len(self.attachment_drafts.get(key,()))
            if attachments:detail+=f" · {attachments} attachment(s)"
            btn=Gtk.Button();btn.add_css_class("flat")
            fields=box(spacing=2,margin=3)
            title=label(preview);title.set_ellipsize(3);title.set_max_width_chars(34);fields.append(title)
            subtitle=label(detail,"dim-label");subtitle.set_ellipsize(3);fields.append(subtitle)
            btn.set_child(fields);btn.connect("clicked",lambda _,k=key:self.open_unsent_draft(k))
            line=Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL,spacing=2)
            btn.set_hexpand(True);btn.set_sensitive(self.draft_action_available(key));line.append(btn)
            if key[1] is not None:
                copy=Gtk.Button.new_from_icon_name("edit-copy-symbolic");copy.add_css_class("flat")
                copy.set_tooltip_text("Copy draft to a new read-only session")
                accessible(copy,"Copy draft to new session","Keep the original and its attachments; do not send")
                copy.set_sensitive(self.ready and self.draft_action_available(key) and self.draft_has_content(key))
                copy.connect("clicked",lambda _,k=key:self.copy_unsent_draft(k));line.append(copy)
            rows.append(line)
        sc=Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER,max_content_height=260,propagate_natural_height=True)
        sc.set_child(rows);content.append(sc);self.unsent_popover.set_child(content)

    def open_unsent_draft(self,key):
        if not self.draft_action_available(key) or key not in self.unsent_draft_keys():return
        self.unsent_popover.popdown()
        if key in self.archived_draft_keys:
            self.restore_unsent_draft(key);return
        if key==self.draft_key():self.prompt.grab_focus();return
        if key[1] is None:
            self.switch_thread(None);self.say("Unsent draft","Review this draft before sending.");self.update_controls()
        elif self.drafts.recovery.get(key)=="replacement":
            self.switch_thread(key[1]);self.say("Recovered draft","Send or New session will create a verified replacement. Nothing has been replayed.");self.update_controls()
        elif self.ready:self.open_thread(key[1])
        else:self.set_status("Connect to Codex to reopen this draft. It is retained locally.")
        self.prompt.grab_focus()

    def restore_unsent_draft(self,key):
        if not self.ready or not self.draft_action_available(key) or key not in self.unsent_draft_keys() or key not in self.archived_draft_keys:return
        source=self.draft_key();generation=self.transport_generation;recovering=self.archived_recovery_available(key)
        dialog=Adw.MessageDialog(transient_for=self,heading="Restore and open draft?",
            body="Return the archived conversation to active sessions and open its retained draft. Nothing will be sent.")
        dialog.add_response("cancel","Cancel");dialog.add_response("restore","Restore and open")
        dialog.set_default_response("cancel");dialog.set_close_response("cancel")
        dialog.set_response_appearance("restore",Adw.ResponseAppearance.SUGGESTED)
        def response(_,action):
            if (action!="restore" or source!=self.draft_key() or generation!=self.transport_generation
                    or not self.ready or not self.draft_action_available(key)
                    or key not in self.unsent_draft_keys() or key not in self.archived_draft_keys):return
            self.session.begin_operation("session-change");self.update_controls()
            def done(_):
                self.archived_draft_keys.discard(key)
                self.session.end_operation();self.update_controls();self.refresh_sessions()
                self.open_thread(key[1],recover=recovering)
            self.request("thread/unarchive",{"threadId":key[1]},done,lambda _:self.session.end_operation())
        dialog.connect("response",response);dialog.present()

    def copy_unsent_draft(self,key):
        if not self.ready or not self.draft_action_available(key) or key not in self.unsent_draft_keys() or key[1] is None or not self.draft_has_content(key):return
        self.unsent_popover.popdown()
        self.open_workflow_session(copy_key=key)

    def update_controls(self):
        git_busy=bool(getattr(self,"git_inspector",None) and self.git_inspector.operation)
        available=self.ready and self.workspace_selected and not self.busy and not git_busy
        self.new_btn.set_sensitive(available)
        prompt_buffer=self.prompt.get_buffer()
        has_text=bool(prompt_buffer.get_text(prompt_buffer.get_start_iter(),prompt_buffer.get_end_iter(),False).strip())
        steering=bool(self.ready and self.session.execution.can_interact
                      and not (hasattr(self,"workflow") and self.workflow.review_running()))
        if steering!=self.steer_mode:
            self.steer_mode=steering
            if steering:
                self.send_btn.set_label("Steer");self.send_btn.remove_css_class("circular")
            else:
                self.send_btn.set_icon_name("go-up-symbolic");self.send_btn.add_css_class("circular")
        self.send_btn.set_tooltip_text("Send guidance into the exact active turn (Ctrl+Enter)" if steering else "Send message (Ctrl+Enter)")
        accessible(self.send_btn,"Steer active turn" if steering else "Send message","Ctrl+Enter")
        has_input=has_text or bool(self.attachments) or bool(self.selected_skills)
        self.send_btn.set_sensitive(has_input and (self.can_steer() if steering else available))
        self.send_btn.set_visible(not self.busy or steering)
        self.prompt_placeholder.set_text("Steer the running agent…" if steering else "Agents active · draft retained" if getattr(self,"agents",None) and self.agents.blocking else "Ask Codex…")
        self.attach_btn.set_sensitive(self.can_edit_attachments())
        self.attachment_bar.set_sensitive(self.can_edit_attachments())
        self.approval_rows.set_sensitive(self.ready and self.session.execution.can_interact)
        for record in self.questions.values():record["card"].changed()
        self.stop_btn.set_sensitive(self.ready and self.rpc is not None and self.session.execution.can_stop)
        self.stop_btn.set_visible(self.session.phase in ("starting","running","interrupting","uncertain"))
        self.stop_btn.set_tooltip_text("Interrupt current turn" if self.session.execution.can_stop else "Waiting for server to confirm the turn identity")
        self.prompt.set_editable(self.pending_steer is None and self.session.phase!="starting" and self.session.operation not in ("start","resume","reconcile","snapshot"))
        if hasattr(self,"reconnect_btn"):
            incomplete=bool(self.thread_id and not self.session.busy and hasattr(self,"workflow")
                            and self.workflow.pending_outcomes(self.thread_id))
            uncertain=(incomplete or self.session.activity_incomplete or self.session.phase in ("uncertain","archived") or self.session.required_policy is not None
                       or any(self.file_previews.blocked(r["params"]) or
                              (r["method"]==FILE_APPROVAL and not self.file_previews.available(r["params"]))
                              for r in self.approvals.values()))
            self.reconnect_btn.set_label(("Retry checkpoint" if incomplete else "Recheck session") if self.ready else "Reconnect")
            writer=self.ready and self.session.writer_target is not None
            self.writer_retry_btn.set_visible(writer)
            self.writer_retry_btn.set_sensitive(self.can_retry_writer())
            self.reconnect_btn.set_visible((uncertain and self.ready and not writer) or (not self.ready and self.rpc is None and self.workspace_selected))
            self.reconnect_btn.set_sensitive(self.session.operation is None and not self.session.evidence.interrupt
                                             and self.auth_state!="checking")
        self.settings_btn.set_sensitive(not self.busy)
        self.project_list.set_sensitive((not self.busy or not self.workspace_selected) and not git_busy)
        self.session_list.set_sensitive(not self.busy and not git_busy)
        self.update_session_actions();self.update_unsent_menu()
        if getattr(self,"git_inspector",None):self.git_inspector.update_actions()
        self.model_dropdown.set_sensitive(self.ready and not self.busy and bool(self.models))
        self.effort_dropdown.set_sensitive(self.ready and not self.busy and bool(self.efforts))
        self.sandbox_dropdown.set_sensitive(not self.busy)
        self.approval_dropdown.set_sensitive(not self.busy)
        self.terminal_toggle.set_sensitive(self.workspace_selected)
        self.permissions_changed()
        self.update_history_controls()
        if hasattr(self,"integrations"):self.integrations.update_actions()
        if hasattr(self,"workflow"):self.workflow.update_actions()
        if hasattr(self,"agents"):self.agents.update_actions()
        if getattr(self,"worktree_window",None):self.worktree_window.update_actions()
        if self.setup_update:self.setup_update()
        if self.settings_window:self.settings_window.update_live()

    def can_steer(self):
        return bool(self.ready and self.rpc and self.workspace_selected and self.thread_id and self.turn_id
                    and self.session.execution.can_interact and self.active_sandbox_mode!="unknown"
                    and self.pending_steer is None and not self.git_inspector.operation
                    and not (hasattr(self,"workflow") and self.workflow.review_running())
                    and not self.approvals and not any(r["blocking"] for r in self.questions.values()))

    def can_edit_attachments(self):
        return bool(self.workspace_selected and self.pending_steer is None and self.session.phase!="starting"
                    and self.session.operation not in ("start","resume","reconcile","snapshot"))

    def add_attachments(self,paths):
        if not self.can_edit_attachments():return False
        added=list(self.attachments);errors=[]
        for path in paths:
            if path is None:errors.append("Only local files are supported.");continue
            try:
                value=attachment(path)
                if any(a.path==value.path for a in added):continue
                added=list(validate_attachments((*added,value)))
            except (OSError,ValueError,RuntimeError) as e:errors.append(str(e))
        self.attachments=tuple(added);self.attachment_bar.render();self.update_controls()
        if errors:self.set_status("Attachment: "+errors[0][:180])
        return not errors

    def remove_attachment(self,path):
        if not self.can_edit_attachments():return
        self.attachments=tuple(a for a in self.attachments if a.path!=path)
        self.attachment_bar.render();self.update_controls()

    def add_skill(self,ref):
        if not self.can_edit_attachments() or ref in self.selected_skills or len(self.selected_skills)>=MAX_SELECTED_SKILLS:return
        try:self.integrations.validated_skills((ref,))
        except ValueError as e:self.set_status(str(e));return
        self.selected_skills=(*self.selected_skills,ref)
        self.attachment_bar.render();self.update_controls()

    def remove_skill(self,ref):
        if not self.can_edit_attachments():return
        self.selected_skills=tuple(s for s in self.selected_skills if s!=ref)
        self.attachment_bar.render();self.update_controls()

    def choose_attachments(self,*_):
        if not self.can_edit_attachments() or self.attachment_chooser:return
        context=self.draft_key()
        dialog=Gtk.FileChooserNative.new("Attach images or reference local files",self,Gtk.FileChooserAction.OPEN,"Attach","Cancel")
        dialog.set_select_multiple(True);dialog.set_current_folder(Gio.File.new_for_path(str(self.project)))
        self.attachment_chooser=dialog
        def done(chooser,response):
            self.attachment_chooser=None
            if response==Gtk.ResponseType.ACCEPT and context==self.draft_key() and not self.closing:
                files=chooser.get_files();self.add_attachments([files.get_item(i).get_path() for i in range(files.get_n_items())])
            chooser.destroy()
        dialog.connect("response",done);dialog.show()

    def drop_attachments(self,_target,files,_x,_y):
        if not self.can_edit_attachments():return False
        try:return self.add_attachments([f.get_path() for f in files.get_files()])
        except (AttributeError,TypeError):return False

    def prompt_changed(self,buffer):
        self.prompt_placeholder.set_visible(buffer.get_char_count()==0)
        self.update_controls()

    def prompt_key(self,_controller,keyval,_keycode,state):
        if self.find_key(_controller,keyval,_keycode,state):return True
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
        if self.session.phase=="archived":
            self.mode.set_text("Archived · restore or copy draft")
            self.mode.set_tooltip_text("Execution is locked until the archived conversation is recovered or a safe draft copy is opened.")
        elif self.session.phase=="uncertain":
            self.mode.set_text("Active state unverified")
            self.mode.set_tooltip_text("Recheck the conversation before sending another prompt or granting approval.")
        elif self.session.phase in ("running","interrupting","starting"):
            active_sandbox=self.active_sandbox_mode
            active_approval=self.active_approval_policy
            sandbox_label={"read-only":"Read-only","workspace-write":"Workspace write"}.get(active_sandbox,"Sandbox unverified")
            self.mode.set_text(sandbox_label+" · "+policy_label[active_approval])
            self.mode.set_tooltip_text("Active turn · "+descriptions.get(active_sandbox,"The active sandbox profile is not controlled or verified by Workbench.")+" "+policies[active_approval])
        else:
            self.mode.set_text(("Read-only" if sandbox=="read-only" else "Workspace write")+" · "+policy_label[approval])
            self.mode.set_tooltip_text(descriptions[sandbox]+" "+policies[approval])
        displayed=self.active_sandbox_mode if self.session.phase in ("running","interrupting","starting") else sandbox
        if displayed!="read-only" or self.session.phase in ("uncertain","archived"):
            self.mode.remove_css_class("dim-label")
            self.mode.add_css_class("permission-write")
        else:
            self.mode.remove_css_class("permission-write")
            self.mode.add_css_class("dim-label")

    def reset_permissions(self):
        self.sandbox_dropdown.set_selected(0)
        self.approval_dropdown.set_selected(0)
        self.permissions_changed()

    def refresh_item_reviews(self,key=None):
        changed=False
        for record in self.approvals.values():
            if key and key!=record["item_key"]:continue
            params=record["params"]
            title,preview,allow,warning=self.file_previews.review(
                record["method"],params,self.review_items.get(record["item_key"]))
            if (key and record["method"]==COMMAND_APPROVAL and allow and
                    (title,preview,allow,warning)==(record["title"],record["preview"],record["accept"],record["warning"])):
                continue
            record.update(token=object(),title=title,preview=preview,accept=allow,warning=warning)
            changed=True
        if changed:
            self.render_approvals();self.update_controls()

    def render_approvals(self, show=False):
        while (child:=self.approval_rows.get_first_child()):
            self.approval_rows.remove(child)
        count=len(self.approvals)
        self.approval_summary.set_text(f"{count} request(s) awaiting your decision." if count else "No pending approvals.")
        self.refresh_request_controls()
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
            allow=button("Approve once",lambda _,rid=request_id,token=record["token"]:self.decide_approval(rid,"accept",token),
                         "Approve this exact request only; no persistent policy change")
            allow.set_sensitive(record["accept"])
            actions.append(allow)
            decline=button("Decline",lambda _,rid=request_id,token=record["token"]:self.decide_approval(rid,"decline",token),"Decline this request, continue the turn")
            actions.append(decline)
            cancel=button("Cancel turn",lambda _,rid=request_id,token=record["token"]:self.decide_approval(rid,"cancel",token),"Decline and interrupt this turn")
            actions.append(cancel)
            entry.append(actions)
            self.approval_rows.append(entry)
        if show and count:self.open_requests()

    def decide_approval(self,request_id,decision,reviewed_token=None):
        record=self.approvals.get(request_id)
        if not record or decision not in ("accept","decline","cancel"):return
        if reviewed_token is not None and reviewed_token is not record["token"]:
            self.set_status("Approval changed · review the latest request");return
        if decision=="accept":
            shown=record["title"],record["preview"],record["accept"],record["warning"]
            if not self.file_previews.can_accept(record["method"],record["params"],
                    self.review_items.get(record["item_key"]),shown,reviewed_token,record["token"]):
                return
        if record["threadId"]!=self.thread_id or record["turnId"]!=self.turn_id or not self.busy:return
        if not self.ready or not self.session.execution.can_interact:return
        if decision=="accept" and (self.active_approval_policy=="never" or self.active_sandbox_mode=="unknown"):return
        # Remove before sending to make the callback one-shot; never replay an uncertain result.
        self.approvals.pop(request_id,None)
        self.file_previews.retire(record["params"],self.approvals.values())
        self.render_approvals();self.update_controls()
        try:
            if not self.rpc:raise RuntimeError("App-server disconnected")
            if not self.resolved_requests.reply_once(self.rpc,request_id,record,{"decision":decision}):return
            self.log("Approval decision sent: "+decision+" · "+record["title"])
        except Exception:
            self.log("Approval delivery failed or uncertain. Do not retry automatically.")
            self.session.phase="uncertain"
            self.render_approvals()
            self.set_status("Approval delivery uncertain · recheck session")
            self.update_controls()

    def open_agents(self):
        self.right_drawer.set_show_sidebar(True)
        self.tabs.set_visible_child_name("agents")

    def open_requests(self):
        self.right_drawer.set_show_sidebar(True)
        self.tabs.set_visible_child_name("approvals")

    def can_answer_questions(self,ident):
        record=self.questions.get(ident)
        return bool(record and self.ready and self.rpc and self.session.operation is None
                    and self.session.execution.can_interact and self.active_sandbox_mode!="unknown" and record["threadId"]==self.thread_id
                    and record["turnId"]==self.turn_id)

    def can_queue_request(self,params):
        # A confirmed Stop-only turn can retain a decision during a detail
        # outage. The decision buttons still require full execution authority.
        session=self.session
        execution=session.execution
        held=(session.activity_incomplete and execution.can_stop and session.phase=="running"
              and session.required_policy is None and self.turn_id not in session.excluded_turns)
        return bool(self.ready and self.thread_id and self.turn_id and self.active_sandbox_mode!="unknown"
                    and params.get("threadId")==self.thread_id and params.get("turnId")==self.turn_id
                    and (execution.can_interact or held))

    def receive_questions(self,ident,params):
        if self.resolved_requests.matches(ident,params) or ident in self.questions or ident in self.approvals:return
        if not self.can_queue_request(params) or len(self.questions)>=8:
            self.resolved_requests.reply_once(self.rpc,ident,params)
            return
        try:questions=parse_questions(params)
        except ValueError:
            self.resolved_requests.reply_once(self.rpc,ident,params)
            self.log("Unsupported interactive question declined.");return
        blocking=params.get("isBlocking",True) is not False
        card=QuestionCard(self,ident,questions,blocking)
        self.questions[ident]={"threadId":self.thread_id,"turnId":self.turn_id,"questions":questions,"card":card,"blocking":blocking}
        self.question_rows.append(card);card.changed()
        self.log("Agent questions awaiting answer.")
        self.refresh_request_controls();self.open_requests();self.update_controls()

    def remove_questions(self,ident):
        record=self.questions.pop(ident,None)
        if record:
            record["card"].erase();self.question_rows.remove(record["card"])

    def answer_questions(self,ident,values,skip=False):
        if not self.can_answer_questions(ident):return
        record=self.questions[ident]
        try:payload={"answers":{}} if skip else question_response(record["questions"],values)
        except ValueError as e:self.set_status(str(e));return
        self.remove_questions(ident)
        self.refresh_request_controls()
        try:
            if not self.resolved_requests.reply_once(self.rpc,ident,record,payload):return
            self.log("Agent questions skipped." if skip else "Agent answers submitted.")
        except Exception:
            self.session.phase="uncertain"
            self.log("Question response delivery uncertain; not retried.")
            self.set_status("Question response delivery uncertain · recheck session")
        self.update_controls()

    def refresh_request_controls(self):
        count=len(self.approvals)+len(self.questions)
        self.question_summary.set_visible(bool(self.questions))
        self.question_summary.set_text(f"QUESTIONS · {len(self.questions)}")
        self.approval_page.set_title(f"Requests ({count})" if count else "Requests")
        if hasattr(self,"requests_btn"):
            self.requests_btn.set_visible(bool(count));self.requests_btn.set_label(f"Requests · {count}")
        self.refresh_attention()

    def update_notification_icon(self):
        self.notifications_btn.set_icon_name("preferences-system-notifications-symbolic" if self.notifications_enabled else "notifications-disabled-symbolic")
        self.notifications_btn.set_tooltip_text("Desktop notifications enabled (click to mute)" if self.notifications_enabled else "Desktop notifications muted (click to enable)")

    def notifications_changed(self,button):
        self.notifications_enabled=button.get_active();self.update_notification_icon();self.save_layout()
        self.refresh_attention()
        if not self.notifications_enabled:self.clear_notice("workbench-turn")

    def native_notify(self,ident,title,body,action):
        # No prompt text, project names, paths or secret answers on the desktop.
        try:
            note=Gio.Notification.new(title);note.set_body(body)
            note.set_icon(Gio.ThemedIcon.new(ICON_NAME));note.set_default_action(action)
            self.get_application().send_notification(ident,note)
        except Exception:self.log("Desktop notification unavailable.")

    def clear_notice(self,ident):
        try:self.get_application().withdraw_notification(ident)
        except Exception:pass

    def window_activity_changed(self,*_):
        if self.is_active():self.clear_notice("workbench-turn")
        self.refresh_attention()

    def refresh_attention(self):
        if self.closing:return
        count=len(self.approvals)+len(self.questions)
        signature=(self.draft_key(),tuple(self.approvals),tuple(self.questions))
        if not self.notifications_enabled or self.is_active() or not count:
            if self.attention_signature is not None:self.clear_notice("workbench-attention")
            self.attention_signature=None
            return
        if signature!=self.attention_signature:
            self.attention_signature=signature
            self.native_notify("workbench-attention","Codex needs your attention",f"{count} pending request(s). Open Workbench to review.","app.show-requests")

    def notify_turn(self,title,body):
        if self.notifications_enabled and not self.is_active() and not self.closing:
            self.native_notify("workbench-turn",title,body,"app.open-workbench")

    def prune_turn_requests(self):
        if not self.turn_id:return
        changed=False
        for ident,record in list(self.questions.items()):
            if record["threadId"]!=self.thread_id or record["turnId"]!=self.turn_id:
                self.remove_questions(ident);changed=True
        for ident,record in list(self.approvals.items()):
            if record["threadId"]!=self.thread_id or record["turnId"]!=self.turn_id:
                self.approvals.pop(ident);changed=True
        if changed:self.render_approvals()

    def clear_turn_reviews(self):
        for ident in list(self.questions):self.remove_questions(ident)
        self.approvals.clear()
        self.review_items.clear();self.file_previews.clear()
        self.render_approvals()

    def resolve_server_request(self,params):
        """A failed resume or history RPC cannot undo a server decision."""
        ident=params.get("requestId")
        record=self.approvals.get(ident) or self.questions.get(ident)
        if record and record["threadId"]==params.get("threadId") and not params.get("turnId"):
            params={**params,"turnId":record["turnId"]}
        self.resolved_requests.remember(params)
        if not record or not self.resolved_requests.matches(ident,record):return
        if self.approvals.pop(ident,None) is not None:
            self.file_previews.retire(record["params"],self.approvals.values())
        self.remove_questions(ident)
        self.render_approvals();self.update_controls()

    def known_request(self,ident,params):
        # A request already awaiting review must not be auto-declined
        # because a repeated notification reached disabled controls.
        if params.get("threadId")!=self.thread_id:return False
        record=self.approvals.get(ident) or self.questions.get(ident)
        return bool(record and record["turnId"]==params.get("turnId"))

    def unresolved_requests(self,events):
        for event in unresolved_events(events,resolutions=self.resolved_requests):
            if ("id" in event and "method" in event
                    and self.known_request(event["id"],event.get("params") or {})):continue
            yield event

    def reject_deferred_requests(self):
        # Keep identity evidence even when verification fails. A duplicate
        # already awaiting human review must stay unanswered.
        self.session.defer_requests(self.deferred_events)
        for event in self.unresolved_requests(self.deferred_events):
            if "id" in event and "method" in event and self.rpc:
                try:self.resolved_requests.reply_once(self.rpc,event["id"],event.get("params") or {})
                except Exception:self.log("Request rejection delivery uncertain. No retry.")
        self.deferred_events.clear()

    def handle_server_request(self,message):
        method=message["method"]; ident=message["id"];params=message.get("params") or {}
        if self.resolved_requests.matches(ident,params) or self.known_request(ident,params):return
        # No implicit grants. Only exact requests belonging to the current active turn can wait for review.
        if method==QUESTION_METHOD:self.receive_questions(ident,params)
        elif method==PERMISSION_APPROVAL:
            self.resolved_requests.reply_once(self.rpc,ident,params,{"permissions":{},"scope":"turn"})
            self.log("Additional permission profile declined: no automatic or broad grants")
        elif method in REVIEWABLE:
            if ident in self.questions:return
            if not self.can_queue_request(params) or self.active_approval_policy=="never" or (ident not in self.approvals and len(self.approvals)>=8):
                self.resolved_requests.reply_once(self.rpc,ident,params,{"decision":"decline"})
                self.log("Approval declined by policy or inactive turn")
            elif ident not in self.approvals:
                key=(params.get("threadId"),params.get("turnId"),params.get("itemId"))
                title,preview,allow,warning=self.file_previews.review(method,params,self.review_items.get(key))
                self.approvals[ident]={"token":object(),"title":title,"preview":preview,"accept":allow,"warning":warning,
                                       "threadId":params["threadId"],"turnId":params["turnId"],
                                       "method":method,"params":dict(params),"item_key":key}
                self.log("Approval awaiting review: "+title)
                self.render_approvals(show=True);self.update_controls()
        else:
            self.resolved_requests.reply_once(self.rpc,ident,params)
            self.log("Unsupported server request declined: "+method)
            self.set_status("Unsupported agent request · see Activity")
            self.say("Workbench","This client does not yet support "+method+". The request was declined; no permission was granted.")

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

    def model_choice(self):
        model=self.current_model()
        return (model["id"] if model else None,self.current_effort())

    def apply_default_model(self):
        ident,effort,_=resolve_model(self.preferences,self.models)
        self.apply_model(ident,effort,inherit_effort=effort is None)

    def restore_model_choice(self):
        choice=self.draft_models.get(self.draft_key()) or self.server_models.get(self.draft_key())
        if choice is None:self.apply_default_model()
        else:
            ident,effort=choice
            self.apply_model(ident,effort,inherit_effort=effort is None)

    def refresh_models(self):
        if not self.ready:return
        entries=[]
        def page(result):
            entries.extend(result.get("data") or [])
            cursor=result.get("nextCursor")
            if cursor and len(entries)<500:
                self.request("model/list",{"limit":100,"includeHidden":False,"cursor":cursor},page)
                return
            prior=self.model_choice() if self.models else None
            self.models=normalize_models(entries)
            self.updating_picker=True
            self.model_dropdown.set_model(Gtk.StringList.new(["Session default"]+[m["label"] for m in self.models]))
            self.updating_picker=False
            if prior is None:self.restore_model_choice()
            elif prior[0] is None or any(m["id"]==prior[0] for m in self.models):
                self.apply_model(*prior,inherit_effort=prior[1] is None)
            elif self.thread_id:self.apply_model(None,None,inherit_effort=True)
            else:self.apply_default_model()
            self.log("Model catalog loaded: "+str(len(self.models))+" available models")
        self.request("model/list",{"limit":100,"includeHidden":False},page)

    def selection_options(self):
        return selected_options(self.current_model(),self.current_effort())

    def following_transcript(self):
        if not self.follow_btn.get_active() or self.find.get_visible() or self.buffer.get_has_selection():return False
        adj=self.transcript_scroll.get_vadjustment()
        return adj.get_upper()-adj.get_page_size()-adj.get_value()<48

    def scroll_transcript(self):
        self.transcript.scroll_to_mark(self.transcript_end_mark,0.0,True,0.0,1.0)

    def insert_message(self,position,who,message,record=False):
        offset=position.get_offset()
        self.buffer.insert_with_tags_by_name(position,who+"\n","speaker")
        if who in ("Codex","You","Codex review"):
            insert_markdown(self.buffer,position,message,self.transcript)
        else:self.buffer.insert(position,message)
        self.buffer.insert(position,"\n\n")
        if record:
            start=self.buffer.create_mark(None,self.buffer.get_iter_at_offset(offset),False)
            end=self.buffer.create_mark(None,position,True)
            return (start,end,False,message)

    def say(self,who,message,record=False,force_follow=False):
        follow=self.following_transcript() or (force_follow and self.follow_btn.get_active() and not self.find.get_visible() and not self.buffer.get_has_selection())
        result=self.insert_message(self.buffer.get_end_iter(),who,message,record)
        if follow:self.scroll_transcript()
        return result

    def replace_history_item(self,key,who,text):
        old=self.history_items[key]
        offset=self.buffer.get_iter_at_mark(old[0]).get_offset()
        self.buffer.delete(self.buffer.get_iter_at_mark(old[0]),self.buffer.get_iter_at_mark(old[1]))
        self.buffer.delete_mark(old[0]);self.buffer.delete_mark(old[1])
        record=self.insert_message(self.buffer.get_iter_at_offset(offset),who,text,True)
        if self.history_boundary==old[0]:self.history_boundary=record[0]
        self.history_items[key]=record
        return record

    def user_history_record(self,key,text,client_id=None):
        if key in self.history_items:return self.history_items[key]
        local_key=(key[0],client_id) if client_id else next((k for k,r in self.local_user_messages.items() if k[0]==key[0] and r[3]==text),None)
        local=self.local_user_messages.pop(local_key,None)
        if local:
            self.history_items[key]=local
            if local[3]!=text:return self.replace_history_item(key,"You",text)
            return local
        return None

    def append_stream(self,ident,delta,key=None):
        if key and key in self.history_items:return
        follow=self.following_transcript()
        if ident not in self.stream_segments:
            offset=self.buffer.get_char_count()
            self.buffer.insert_with_tags_by_name(self.buffer.get_end_iter(),"Codex\n","speaker")
            start=self.buffer.create_mark(None,self.buffer.get_end_iter(),True)
            stop=self.buffer.create_mark(None,self.buffer.get_end_iter(),True)
            self.buffer.insert(self.buffer.get_end_iter(),"\n\n")
            self.stream_segments[ident]=(start,stop,[])
            self.stream_entries[ident]=(self.buffer.create_mark(None,self.buffer.get_iter_at_offset(offset),False),key)
        start,stop,parts=self.stream_segments[ident]
        pos=self.buffer.get_iter_at_mark(stop)
        self.buffer.insert(pos,delta)
        self.buffer.move_mark(stop,pos)
        parts.append(delta)
        if follow:self.scroll_transcript()

    def finish_stream(self,ident,message=None,key=None):
        segment=self.stream_segments.pop(ident,None)
        entry=self.stream_entries.pop(ident,None)
        key=key or (entry[1] if entry else None)
        follow=self.following_transcript()
        if segment is None:
            if isinstance(message,str):
                if key and key in self.history_items:
                    if self.history_items[key][2]:self.replace_history_item(key,"Codex",message)
                elif key:self.history_items[key]=self.say("Codex",message,record=True)
                else:self.say("Codex",message)
            if follow:self.scroll_transcript()
            return
        start,stop,parts=segment
        text=message if isinstance(message,str) else "".join(parts)
        end_iter=self.buffer.get_iter_at_mark(stop);end_iter.forward_chars(2)
        end=self.buffer.create_mark(None,end_iter,True)
        self.buffer.delete(self.buffer.get_iter_at_mark(start),self.buffer.get_iter_at_mark(stop))
        insert_markdown(self.buffer,self.buffer.get_iter_at_mark(start),text,self.transcript)
        self.buffer.delete_mark(start);self.buffer.delete_mark(stop)
        if key and entry:
            self.history_items[key]=(entry[0],end,message is None,text)
        else:
            if entry:self.buffer.delete_mark(entry[0])
            self.buffer.delete_mark(end)
        if follow:self.scroll_transcript()

    def finish_streams(self):
        for ident in list(self.stream_segments):self.finish_stream(ident)

    def remember_user_item(self,turn_id,item):
        pair=message_text(item)
        if not pair or not pair[1] or not item.get("id") or not turn_id:return
        key=(turn_id,item["id"])
        client_id=item.get("clientId")
        if key in self.history_items:return
        steering=self.pending_steer
        if steering and client_id==steering["client_id"] and turn_id==steering["turn"]:
            self.accept_steer(steering)
        if not self.user_history_record(key,pair[1],client_id):
            self.history_items[key]=self.say("You",pair[1],record=True)

    def reset_transcript(self):
        self.find.reset_context()
        marks=set()
        for start,stop,_ in self.stream_segments.values():marks.update((start,stop))
        for start,_ in self.stream_entries.values():marks.add(start)
        for record in [*self.history_items.values(),*self.local_user_messages.values()]:marks.update(record[:2])
        if self.history_boundary:marks.add(self.history_boundary)
        for mark in marks:
            if not mark.get_deleted():self.buffer.delete_mark(mark)
        self.stream_segments.clear();self.stream_entries.clear()
        self.history_items.clear();self.local_user_messages.clear()
        self.history.reset();self.history_boundary=None;self.history_view_context=None
        self.buffer.set_text("")
        self.update_history_controls()

    def update_history_controls(self):
        if not hasattr(self,"history_bar"):return
        relevant=self.thread_id and self.history.context==self.draft_key()
        self.history_bar.set_visible(bool(relevant and (self.history.available or self.history.pending or self.history.error or self.history.omitted)))
        if not relevant:return
        loading=self.history.pending is not None
        self.history_retry.set_visible(bool(self.history.omitted))
        self.history_retry.set_sensitive(self.ready and not loading and self.session.operation is None)
        self.history_button.set_visible(self.history.available)
        self.history_button.set_label("Loading…" if loading else "Retry history" if self.history.error else "Load older messages" if not self.history.first else "Load messages")
        self.history_button.set_sensitive(self.ready and self.history.available and not loading and self.session.operation is None)
        status=("Loading recent history…" if self.history.first else "Loading older history…") if loading else (
            self.history.error or (f"{len(self.history.loaded)} saved turns loaded" if self.history.loaded else "Conversation history"))
        if self.history.omitted and not loading:
            status=f"Lightweight history · {len(self.history.omitted)} oversized turn(s) omitted"
            if self.history.error:status+=" · last read failed"
        self.history_hint.set_text(status)
        self.history_hint.set_tooltip_text(status)

    def prepare_history(self,cursor=None,catchup=False):
        # Preserve existing transcript on recovery; request a fresh, deduplicated page.
        context=self.draft_key()
        self.history.prepare(context,cursor,catchup)
        self.history_view_context=context
        if self.history_boundary and not self.history_boundary.get_deleted():
            if not any(self.history_boundary is r[0] for r in self.history_items.values()):
                self.buffer.delete_mark(self.history_boundary)
        self.history_boundary=self.buffer.create_mark(None,self.buffer.get_end_iter(),True)
        self.update_history_controls()

    def restore_history_viewport(self,context,epoch,mark):
        if not mark.get_deleted():
            if self.draft_key()==context and self.history.epoch==epoch and not self.closing:
                self.transcript.scroll_to_mark(mark,0.0,True,0.0,0.0)
            self.buffer.delete_mark(mark)
        return False

    def render_history(self,turns,mode):
        if mode!="details":self.workflow.observe_history(turns)
        if not self.history_boundary:
            self.history_boundary=self.buffer.create_mark(None,self.buffer.get_end_iter(),True)
        # Retry details has its own insertion point. Only advance the older-page
        # anchor if the replaced notice was itself the start of that page.
        boundary=self.history_boundary
        if mode=="details":
            notice=self.history_items.get((turns[0]["id"],None)) if len(turns)==1 else None
            if not notice:return
            boundary=notice[0]
        advance_page=boundary==self.history_boundary
        follow=self.following_transcript()
        viewport=None
        if mode in ("older","details") or (mode=="catchup" and not follow):
            rect=self.transcript.get_visible_rect()
            _,visible=self.transcript.get_iter_at_location(rect.x+1,rect.y+1)
            viewport=self.buffer.create_mark(None,visible,False)
        # Prepend in chronological order, using surviving message marks as anchors
        # for overlapping pages and messages already received from the live stream.
        client_ids={(turn["id"],item["id"]):item.get("clientId") for turn in turns for item in turn.get("items") or [] if isinstance(item,dict) and item.get("id") and item.get("type")=="userMessage"}
        messages=[]
        for turn in reversed(turns):
            if turn["id"] in self.history.omitted:
                # Preserve chronological placement even if newer messages
                # arrive or the user loads earlier pages before retrying.
                messages.append(((turn["id"],None),"Workbench","Oversized turn omitted · use Retry details."))
            else:
                visible=list(page_messages([turn]))
                if not visible and (turn["id"],None) in self.history_items:
                    messages.append(((turn["id"],None),"Workbench","No saved text for this turn."))
                messages.extend(visible)
        for key,who,text in reversed(messages):
            placeholder=(key[0],None)
            if key[1] is not None and placeholder in self.history_items and key not in self.history_items:
                record=self.replace_history_item(placeholder,who,text)
                self.history_items.pop(placeholder)
                self.history_items[key]=record
                boundary=record[0]
                continue
            existing=self.user_history_record(key,text,client_ids.get(key)) if key and who=="You" else self.history_items.get(key) if key else None
            if existing:
                if existing[2] or (key[1] is None and existing[3]!=text):
                    existing=self.replace_history_item(key,who,text)
                boundary=existing[0]
                continue
            if key and key[1] in self.stream_segments:
                # A saved completed message can finish the exact live segment.
                self.finish_stream(key[1],text,key)
                boundary=self.history_items[key][0]
                continue
            record=self.insert_message(self.buffer.get_iter_at_mark(boundary),who,text,True)
            self.history_items[key]=record
            boundary=record[0]
        if advance_page:
            old=self.history_boundary
            self.history_boundary=boundary
            if old!=boundary and not any(old is r[0] for r in self.history_items.values()):
                self.buffer.delete_mark(old)
        if viewport:GLib.idle_add(self.restore_history_viewport,self.draft_key(),self.history.epoch,viewport)
        elif follow or (mode=="initial" and self.follow_btn.get_active() and not self.find.get_visible() and not self.buffer.get_has_selection()):self.scroll_transcript()

    def load_history(self,*_,retry=False):
        if not self.ready or not self.thread_id or self.session.operation:return
        context=self.draft_key()
        token=self.history.retry_details(context) if retry else self.history.begin(context)
        if token is None:return
        self.update_history_controls()
        params={"threadId":self.thread_id,"limit":1 if retry else PAGE_SIZE,"sortDirection":"desc","itemsView":"full"}
        if token.cursor:params["cursor"]=token.cursor
        def failed(kind):
            if self.history.fail(token,self.draft_key(),"History unavailable · retry"):
                self.update_history_controls()
        def done(result):
            if not self.history.current(token,self.draft_key()):return
            turns,_,_=validated_page(result,token.context[1],PAGE_SIZE)
            if not self.history.accept(token,self.draft_key(),result):return
            if self.history.error:
                self.update_history_controls();return
            # A detail retry only replaces a visible placeholder. It cannot
            # retire an execution, authorize controls or trigger a handover.
            if not retry and not self.session.remember_page(token.context[1],turns):return
            self.render_history(turns,token.mode)
            if turns and turns[0]["id"] not in self.history.omitted and not retry:
                self.observe_saved_activity(turns,token.mode)
            self.update_history_controls()
        request_turn_page(self.request,params,lambda:self.history.current(token,self.draft_key()),
                          done,failed,transcript=True,limits=self.history_limits,detail=token.detail)

    def log(self,message):
        buf=self.activity.get_buffer();buf.insert(buf.get_end_iter(),str(message)[:5000]+"\n")
        if buf.get_char_count()>60000:
            buf.delete(buf.get_start_iter(),buf.get_iter_at_offset(buf.get_char_count()-40000))
        self.activity.scroll_to_iter(buf.get_end_iter(),0.0,False,0,0)

    def reset_agent_activity(self):
        self.agent_activity=None
        if hasattr(self,"agent_inspector"):
            self.agent_inspector.set_model(None)
            self.activity.get_buffer().set_text("")

    def set_agent_activity(self,model):
        self.agent_activity=model
        self.agent_inspector.set_model(model)

    def ensure_agent_turn(self,turn,phase="running"):
        ident=turn.get("id")
        if not ident or not self.thread_id:return None
        context=self.draft_key()
        model=self.agent_activity
        if model is None or model.context!=context or model.turn_id not in (None,ident):
            objective=self.pending_submission[3] if self.pending_submission else ""
            model=TurnActivity(context,objective,observed=False)
            self.set_agent_activity(model)
        if model.turn_id==ident and model.phase in TERMINAL and phase not in TERMINAL:
            model.hydrate_items(turn);return model
        if model.bind(turn,phase):
            model.hydrate_items(turn)
            return model
        return None

    def observe_agent_event(self,method,params):
        if not self.thread_id or params.get("threadId")!=self.thread_id or not params.get("turnId"):return
        ident=params["turnId"]
        if self.session.operation=="snapshot":return
        # An event may arrive while the resume response is being reconciled.
        # Telemetry never confirms agent lifecycle or unlocks the composer.
        active=self.turn_id==ident
        hinted=(not self.turn_id and self.session.phase in ("starting","uncertain") and self.session.active_hint)
        if not (active or hinted):return
        model=self.agent_activity
        if model is None or model.context!=self.draft_key() or model.turn_id!=ident:
            model=self.ensure_agent_turn({"id":ident},"running" if active else "uncertain")
        if model and model.event(method,params):
            if method=="turn/diff/updated" or method=="item/fileChange/patchUpdated" or (
                method=="item/completed" and (params.get("item") or {}).get("type")=="fileChange"):
                self.request_activity_snapshot()

    def observe_saved_activity(self,turns,mode):
        if mode=="older" or not self.thread_id or not turns:return
        model=self.agent_activity
        if self.turn_id:
            turn=next((t for t in turns if t.get("id")==self.turn_id),None)
            if turn:
                model=self.ensure_agent_turn(turn,"running" if self.session.phase=="running" else self.session.phase)
                if model:self.request_activity_snapshot()
            return
        if self.session.phase=="uncertain" and self.session.active_hint and self.session.operation!="snapshot":
            active=[t for t in turns if t.get("status")=="inProgress"]
            if len(active)==1:self.ensure_agent_turn(active[0],"uncertain")
            return
        if self.session.phase=="uncertain" or self.session.busy:return
        # Only the newest saved turn; older-page reads remain history-only.
        turn=turns[0]
        if turn.get("status") not in TERMINAL:return
        if model and model.context==self.draft_key() and model.turn_id==turn.get("id") and model.phase in TERMINAL:
            model.hydrate_items(turn);return
        model=self.ensure_agent_turn(turn,turn["status"])
        if model:self.request_activity_snapshot(force=True)

    def poll_activity_snapshot(self):
        model=self.agent_activity
        if self.ready and model and model.context==self.draft_key() and model.phase in ("running","uncertain"):
            self.request_activity_snapshot()
        return True

    def request_activity_snapshot(self,force=False):
        model=self.agent_activity
        if not model or model.context!=self.draft_key() or self.closing:return
        if model.phase=="preparing" or model.final_snapshot_pending or model.final_snapshot_done:return
        if model.snapshot_busy:
            if force:model.snapshot_again=True
            return
        now=time.monotonic()
        if not force and now-model.last_snapshot_request<1.5:return
        model.last_snapshot_request=now;model.snapshot_busy=True;model.changed()
        def work():
            try:snapshot=snapshot_workspace(model.context[0])
            except Exception:snapshot=WorkspaceSnapshot(model.context[0],note="Workspace observation failed.")
            def done():
                if model.final_snapshot_pending or model.final_snapshot_done:return False
                model.snapshot_busy=False
                if self.closing or self.agent_activity is not model or self.draft_key()!=model.context:return False
                model.current=snapshot;model.changed()
                if model.snapshot_again:
                    model.snapshot_again=False;self.request_activity_snapshot(force=True)
                return False
            GLib.idle_add(done)
        threading.Thread(target=work,daemon=True).start()

    def final_activity_snapshot(self,model):
        # Independent of the current inspector selection and any in-flight pre-completion
        # poll. Always capture after completion, and update only this checkpoint.
        if model.final_snapshot_pending or model.final_snapshot_done:return
        model.final_snapshot_pending=True;model.snapshot_busy=True;model.changed()
        def work():
            try:snapshot=snapshot_workspace(model.context[0])
            except Exception:snapshot=WorkspaceSnapshot(model.context[0],note="Post-turn observation failed.")
            def done():
                model.final_snapshot_pending=False;model.final_snapshot_done=True;model.snapshot_busy=False
                if self.closing:return False
                model.current=snapshot;model.changed()
                self.workflow.refresh_task_checkpoint(model)
                return False
            GLib.idle_add(done)
        threading.Thread(target=work,daemon=True).start()

    def prepare_agent_submission(self,text,raw,callback):
        context=self.draft_key();transport=self.transport_generation
        model=TurnActivity(context,text,observed=True)
        self.set_agent_activity(model)
        self.session.begin_operation("snapshot")
        model.snapshot_busy=True;model.changed()
        self.set_status("Recording pre-turn workspace state…");self.update_controls()
        def work():
            try:baseline=snapshot_workspace(context[0])
            except Exception:baseline=WorkspaceSnapshot(context[0],note="Pre-turn observation failed.")
            def done():
                model.snapshot_busy=False
                if self.closing or self.draft_key()!=context or self.transport_generation!=transport or self.session.operation!="snapshot":
                    if self.agent_activity is model:model.changed()
                    return False
                self.session.end_operation()
                if self.agent_activity is not model:
                    self.update_controls();return False
                model.snapshot_busy=False;model.baseline=baseline;model.current=baseline
                model.last_snapshot_request=time.monotonic();model.changed()
                if not self.ready or self.busy or self.prompt_text()!=raw:
                    model.phase="unknown";model.changed();self.update_controls();return False
                model.phase="starting";model.changed()
                callback()
                return False
            GLib.idle_add(done)
        threading.Thread(target=work,daemon=True).start()

    def set_status(self,text):
        changed=self.status.get_text()!=text
        self.status.set_text(text);self.status.set_tooltip_text(text)
        if changed and self.is_active() and hasattr(self.status,"announce"):
            self.status.announce(text,Gtk.AccessibleAnnouncementPriority.LOW)

    def check_cli(self, connect_after=False):
        if getattr(self.get_application(),"smoke",False):
            self.auth_state="missing";self.executable=None;self.update_controls();return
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
            if not self.busy:self.set_status("Connected · authenticated with Codex")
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
                if self.closing or generation!=self.auth_generation:return False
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
        paths=[];saved=None
        if PROJECTS.is_dir():
            paths.extend(p.resolve() for p in sorted(PROJECTS.iterdir()) if safe_project(p))
        try:
            state=read_json(STATE,{})
            entries=state.get("projects",[]);selected=state.get("selected_project")
            if not isinstance(entries,list) or len(entries)>1000 or any(not isinstance(p,str) or not Path(p).is_absolute() or "\0" in p for p in entries):raise ValueError("Invalid workspace state")
            if selected is not None and (not isinstance(selected,str) or not Path(selected).is_absolute() or "\0" in selected):raise ValueError("Invalid selected workspace")
            paths.extend(Path(p).resolve() for p in entries if Path(p).is_dir())
            if selected:saved=Path(selected).resolve()
        except (OSError,ValueError,TypeError,RecursionError):self.workspace_state_error=True
        self.projects=list(dict.fromkeys(paths))
        self.draw_projects()
        if self.projects:
            index=self.projects.index(saved) if saved in self.projects else 0
            self.project_list.select_row(self.project_list.get_row_at_index(index))
        else:
            self.project_title.set_text("Choose a workspace");self.project_path.set_text("No workspace selected")
            self.reset_transcript()
            self.say("Welcome to Codex Workbench","Choose or create a local project folder in Getting Started. Codex sessions need an explicit workspace.")
            self.update_controls()

    def persist_projects(self):
        if not self.workspace_state_error:
            try:
                write_json(STATE,{"projects":[str(p) for p in self.projects],
                          "selected_project":str(self.project) if self.workspace_selected else None})
            except (OSError,ValueError):self.workspace_state_error=True
        if self.workspace_state_error:self.set_status("Workspace state could not be saved · existing state preserved")

    def draw_projects(self):
        clear_list(self.project_list)
        for p in self.projects:
            w=Gtk.ListBoxRow();w.path=p
            r=box(Gtk.Orientation.HORIZONTAL,margin=8)
            r.append(Gtk.Image.new_from_icon_name("folder-symbolic"))
            n=label(p.name);n.set_ellipsize(3);n.set_hexpand(True);r.append(n);w.set_tooltip_text(str(p));w.set_child(r);self.project_list.append(w)

    def add_project(self,*_,parent=None,on_selected=None):
        if (self.busy and self.workspace_selected) or self.git_inspector.operation:return
        chooser=Gtk.FileChooserNative(title="Choose or create workspace",transient_for=parent or self,
                    action=Gtk.FileChooserAction.SELECT_FOLDER,accept_label="Select workspace")
        chooser.set_create_folders(True)
        if self.workspace_selected:chooser.set_current_folder(Gio.File.new_for_path(str(self.project)))
        elif PROJECTS.is_dir():chooser.set_current_folder(Gio.File.new_for_path(str(PROJECTS)))
        def response(dialog,result):
            if result==Gtk.ResponseType.ACCEPT:
                selected=dialog.get_file()
                value=selected.get_path() if selected else None
                if value and Path(value).is_dir():
                    self.open_workspace_path(Path(value))
                    if on_selected:on_selected()
                else:self.set_status("Choose an existing local folder or create one in the chooser.")
            dialog.destroy()
        chooser.connect("response",response);chooser.show()

    def open_workspace_path(self,path):
        path=Path(path).resolve()
        if not path.is_dir() or (self.busy and self.workspace_selected) or self.git_inspector.operation:return
        if path not in self.projects:
            self.projects.append(path);self.draw_projects()
        self.project_list.select_row(self.project_list.get_row_at_index(self.projects.index(path)))

    def select_project(self,_,row):
        if not row:return
        if self.workspace_selected and row.path==self.project:return
        if (self.busy and self.workspace_selected) or self.git_inspector.operation:
            if self.workspace_selected and self.project in self.projects:
                self.project_list.select_row(self.project_list.get_row_at_index(self.projects.index(self.project)))
            return
        self.save_draft()
        self.project=row.path;self.workspace_selected=True;self.session.select(None);self.foreground_usage=None
        self.reset_agent_activity()
        self.pending_submission=None;self.pending_steer=None
        self.restore_draft()
        self.integrations.context_changed()
        self.workflow.context_changed()
        self.clear_turn_reviews()
        self.project_title.set_text(self.project.name)
        self.project_path.set_text(str(self.project))
        self.reset_transcript()
        self.say("Workspace ready", "Start a new session or select a saved conversation.")
        self.file_explorer.set_root(self.project);self.terminal_panel.set_project(self.project)
        self.session_data=[];self.session_cursor=None;self.session_results_scope=None;self.session_results_state="unloaded";self.render_sessions()
        self.persist_projects();self.refresh_git();self.refresh_sessions();self.update_controls()

    def refresh_git(self,*_):
        if self.workspace_selected:self.git_inspector.set_workspace(self.project)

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
        if self.reference_scanning:return
        self.reference_scanning=True
        executable=self.executable
        self.ref_scan_btn.set_sensitive(False)
        self.ref_status.set_text("Reading installed CLI help…")
        def work():
            try:entries=discover(executable)
            except Exception:entries=[]
            def done():
                self.reference_scanning=False
                if self.closing:return False
                self.ref_scan_btn.set_sensitive(True)
                if entries:
                    self.catalog=merge_reference(entries)
                    commands=sum(cat=="CLI" for _,cat,_ in entries)
                    flags=sum(cat=="Flags" for _,cat,_ in entries)
                    self.ref_status.set_text(f"{commands} commands · {flags} flags")
                    self.ref_status.set_tooltip_text("Bounded discovery from installed CLI --help; slash actions remain reference-only.")
                    self.refresh_reference()
                else:self.ref_status.set_text("Help scan unavailable · using existing reference")
                return False
            GLib.idle_add(done)
        threading.Thread(target=work,daemon=True).start()

    def report_failure(self,method,message,kind,context):
        if method in INTEGRATION_METHODS:
            # Config/OAuth/MCP server errors may echo credentials or arguments.
            # The panel shows a bounded, generic failure state instead.
            self.log("Integration request "+kind+": "+method)
            self.set_status("Integration request "+kind+" · see Integrations")
            return
        detail=str(message)[:3000]
        text=method+" · "+detail
        self.log("Request "+kind+": "+text)
        self.set_status("Request "+kind+": "+method+" · see Activity")
        if method not in ("thread/list","model/list","thread/turns/list","thread/items/list") and context==self.draft_key():
            self.say("Codex error",text)

    def request_failed(self,record,message,kind):
        # A session archived outside Workbench is discovered on an exact
        # resume rejection; the restore action still needs user confirmation.
        target=self.session.target
        key=self.drafts.key(self.project,target) if target else None
        writer=(record.method=="thread/resume" and kind=="rpc" and writer_resume_error(message,record.resume_target))
        if writer and (record.resume_target!=target or record.context!=self.draft_key()):return
        archived=bool(record.method=="thread/resume" and kind=="rpc" and key
                      and archived_resume_error(message,target))
        if archived:self.archived_draft_keys.add(key)
        if record.on_error:
            try:record.on_error("writer" if writer else "archived" if archived else kind)
            except Exception as e:self.log("Error recovery failed: "+str(e)[:500])
        if writer:
            self.set_status("Conversation open in another Codex client · close it there, then retry here")
        else:self.report_failure(record.method,message,kind,record.context)
        if archived:self.set_status("Archived conversation · use Drafts to restore and open, or copy a retained draft." if key in self.unsent_draft_keys() else "Conversation archived · restore it under Archived sessions.")
        self.update_controls()

    def request_timeout(self,ident,generation):
        if generation!=self.transport_generation:return False
        record=self.pending.pop(ident,None)
        if record:
            record.timeout=0
            health=getattr(self.rpc,"health",None)
            if health:health.timeout(ident)
            self.request_failed(record,"No response received. Delivery may be uncertain; no automatic retry.","timeout")
        return False

    def request(self,method,params,callback,on_error=None):
        record=PendingRequest(method,callback,on_error,context=self.draft_key(),
                              resume_target=params.get("threadId") if method=="thread/resume" else None)
        if not self.rpc:
            self.request_failed(record,"App-server is disconnected.","delivery")
            return None
        try:
            ident=self.rpc.request(method,params)
            self.pending[ident]=record
            record.timeout=GLib.timeout_add_seconds(90 if method in ("thread/start","thread/resume","turn/start","review/start") else 45,
                                                   self.request_timeout,ident,self.transport_generation)
            return ident
        except Exception as e:
            self.request_failed(record,str(e),"delivery")
            return None

    def cancel_pending(self):
        for record in self.pending.values():
            if record.timeout:GLib.source_remove(record.timeout)
        self.pending.clear()

    def receive_message(self,generation,message):
        if generation==self.transport_generation and not self.closing:
            try:self.handle_message(message)
            except Exception:
                rpc=self.rpc
                self.disconnected(generation)
                self.set_status("Invalid app-server event · reconnect and reconcile")
                self.log("App-server event rejected; connection closed without replay")
                if rpc:threading.Thread(target=rpc.close,daemon=True).start()
        return False

    def connect_codex(self,*_):
        if self.rpc or not self.executable or self.auth_state!="authenticated" or self.closing:return
        self.set_status("Connecting to local app-server…")
        self.transport_generation+=1;generation=self.transport_generation
        self.resolved_requests=ResolvedRequests()
        try:
            slots=threading.BoundedSemaphore(16)
            def enqueue(message):
                if not slots.acquire(timeout=3):raise ProtocolError("App-server event queue overloaded")
                def deliver():
                    try:return self.receive_message(generation,message)
                    finally:slots.release()
                try:GLib.idle_add(deliver)
                except Exception:slots.release();raise
            self.rpc=Rpc(self.executable,enqueue,
                         lambda:GLib.idle_add(self.disconnected,generation),str(self.project))
            self.request("initialize",{"clientInfo":{"name":"codex_workbench","title":"Codex Workbench","version":VERSION},"capabilities":{"experimentalApi":True,"requestAttestation":False}},
                         self.initialized,lambda _:self.connection_failed())
        except Exception as e:
            rpc=self.rpc;self.rpc=None;self.set_status("Connection failed · check diagnostics")
            if rpc:threading.Thread(target=rpc.close,daemon=True).start()
        self.update_controls()

    def connection_failed(self):
        rpc=self.rpc
        self.disconnected(self.transport_generation)
        if rpc:threading.Thread(target=rpc.close,daemon=True).start()

    def initialized(self,result):
        self.rpc.notify("initialized");self.ready=True
        self.integrations.context_changed()
        self.set_status("Connected · authenticated with Codex")
        self.log("Connected to Codex app-server")
        if self.thread_id:self.recover_session()
        self.update_controls();self.refresh_models();self.refresh_sessions();self.scan_reference()

    def disconnected(self,generation=None):
        if self.closing or (generation is not None and generation!=self.transport_generation):return False
        self.transport_generation+=1
        self.resolved_requests=ResolvedRequests()
        was_busy=self.busy
        self.finish_streams();self.save_draft()
        if self.pending_steer:
            self.pending_steer=None
            self.say("Workbench","Steering delivery was uncertain. The draft and attachments were preserved; check the conversation before resending.")
        reason=getattr(self.rpc,"failure_reason",None)
        oversized=getattr(self.rpc,"oversized_turn",None)
        if isinstance(oversized,tuple):self.history_limits.remember(*oversized,0)
        health=getattr(self.rpc,"health",None)
        if health:self.last_transport_health=health.snapshot()
        self.ready=False;self.rpc=None;self.cancel_pending();self.history.cancel()
        self.session_results_scope=None;self.session_results_state="unloaded"
        self.integrations.disconnected()
        self.workflow.disconnected()
        self.agents.disconnected()
        previous=self.thread_id
        self.session.disconnected()
        self.session.defer_requests(self.deferred_events)
        self.session.defer_launch(self.launch_events)
        self.launch_events.clear()
        if previous!=self.thread_id:
            self.foreground_usage=None
            self.reset_agent_activity()
            self.restore_draft();self.reset_transcript()
            self.say("Workbench","Connection lost while opening this conversation. Reconnect to restore its history.")
        self.deferred_events.clear();self.clear_turn_reviews()
        if self.agent_activity and self.agent_activity.phase not in TERMINAL:
            self.agent_activity.phase="uncertain" if self.thread_id else "unknown"
            self.agent_activity.changed()
        self.set_status("Disconnected · conversation retained; reconnect before sending" if self.thread_id else "App-server disconnected")
        self.log("App-server disconnected. No pending request will be replayed.")
        if reason:self.log("Transport stopped: "+reason)
        if was_busy:self.notify_turn("Codex connection lost","Open Workbench to reconcile the active conversation.")
        self.update_controls()
        return False

    def can_retry_writer(self):
        target=self.session.writer_target
        return bool(target and self.ready and self.workspace_selected and self.auth_state!="checking"
                    and self.session.operation is None and not self.session.evidence.interrupt
                    and not self.git_inspector.operation and (not self.busy or
                        (target==self.thread_id and self.session.phase=="uncertain")))

    def retry_writer(self,*_):
        if not self.can_retry_writer():return
        target=self.session.writer_target
        self.open_thread(target,recover=target==self.thread_id)

    def recover_clicked(self,*_):
        if self.ready:self.recover_session()
        elif self.auth_state=="authenticated":self.connect_codex()
        else:self.check_cli(connect_after=True)

    def recover_session(self):
        if not self.ready or not self.thread_id or self.session.operation or self.session.replacement_required:return
        self.open_thread(self.thread_id,recover=True)

    def selected_session(self):
        row=self.session_list.get_selected_row()
        return row.thread if row else None

    def session_filters_available(self):
        return bool(self.ready and self.workspace_selected and not self.busy and not (getattr(self,"git_inspector",None) and self.git_inspector.operation))

    def session_filter_scope(self):
        return (str(self.project),self.archived_toggle.get_active(),self.session_search.get_text().strip())

    def session_actions_available(self):
        return bool(self.session_filters_available() and self.session_results_state=="ready" and self.session_results_scope==self.session_filter_scope())

    def make_session_menu(self,thread=None):
        """Labelled commands; a row menu targets that exact session."""
        popover=Gtk.Popover()
        actions=box(spacing=3,margin=5);popover.set_child(actions)
        archived=self.archived_toggle.get_active()
        def item(text,icon,callback,destructive=False):
            control=Gtk.Button();control.add_css_class("flat")
            line=box(Gtk.Orientation.HORIZONTAL,spacing=9,margin=5)
            line.append(Gtk.Image.new_from_icon_name(icon));line.append(label(text))
            control.set_child(line);control.set_hexpand(True)
            if destructive:control.add_css_class("destructive-action")
            def clicked(*_):
                popover.popdown();callback(thread=thread)
            control.connect("clicked",clicked);actions.append(control)
            return control
        rename=item("Rename","document-edit-symbolic",self.rename_session)
        archive=item("Restore" if archived else "Archive","edit-undo-symbolic" if archived else "folder-download-symbolic",self.archive_session)
        delete=item("Delete permanently…","user-trash-symbolic",self.delete_session,True)
        rename.set_visible(not archived)
        return popover,rename,archive,delete

    def update_session_actions(self):
        if not hasattr(self,"session_menu"):return
        available=self.session_actions_available()
        selected=bool(self.selected_session())
        archived=self.archived_toggle.get_active()
        self.session_menu.set_sensitive(available and selected)
        self.session_menu_rename.set_visible(not archived)
        archive_line=self.session_menu_archive.get_child()
        archive_icon=archive_line.get_first_child();archive_text=archive_line.get_last_child()
        archive_text.set_text("Restore" if archived else "Archive")
        archive_icon.set_from_icon_name("edit-undo-symbolic" if archived else "folder-download-symbolic")
        self.session_more.set_visible(bool(self.session_cursor))
        self.session_more.set_sensitive(available and bool(self.session_cursor))
        filters=self.session_filters_available()
        self.session_search.set_sensitive(filters);self.archived_toggle.set_sensitive(filters)
        self.session_list.set_sensitive(available)
        state=self.session_results_state
        hint=str(len(self.session_data)) if state=="ready" and self.session_results_scope==self.session_filter_scope() else "Loading…" if state=="loading" else "Refresh failed · retry" if state=="failed" else "Refresh needed"
        self.session_hint.set_text(("Archived" if archived else "Active")+" · "+hint)
        row=self.session_list.get_first_child()
        while row:
            if hasattr(row,"session_menu"):row.session_menu.set_sensitive(available)
            row=row.get_next_sibling()

    def render_sessions(self):
        prior=self.session_list.get_selected_row()
        selected=prior.thread["id"] if prior else self.thread_id
        clear_list(self.session_list)
        chosen=None
        for thread in self.session_data:
            row=Gtk.ListBoxRow();row.thread=thread
            title=thread.get("name") or thread.get("preview") or "Untitled session"
            line=box(Gtk.Orientation.HORIZONTAL,spacing=4,margin=4)
            t=label(title[:120],wrap=True);t.set_tooltip_text(title);t.set_hexpand(True)
            t.set_lines(2);t.set_ellipsize(3);t.set_margin_start(4)
            line.append(t)
            menu=Gtk.MenuButton(icon_name="view-more-symbolic",tooltip_text="Session actions")
            menu.add_css_class("flat");menu.set_valign(Gtk.Align.CENTER)
            popover,*_=self.make_session_menu(thread)
            menu.set_popover(popover);line.append(menu);row.session_menu=menu
            row.set_child(line);self.session_list.append(row)
            if thread.get("id")==selected:chosen=row
        if chosen:self.session_list.select_row(chosen)
        self.update_session_actions()

    def refresh_sessions(self,*_,more=False):
        if not self.ready or not self.workspace_selected:return
        scope=self.session_filter_scope();cwd,archived,query=scope
        if more and not (self.session_actions_available() and self.session_cursor):return
        self.session_generation+=1;generation=self.session_generation
        params={"cwd":cwd,"limit":50,"archived":archived,"sourceKinds":["cli","vscode","appServer"]}
        if query:params["searchTerm"]=query
        if more:params["cursor"]=self.session_cursor
        else:
            self.session_cursor=None;self.session_data=[]
        self.session_results_scope=None;self.session_results_state="loading"
        self.render_sessions()
        def current():
            return generation==self.session_generation and scope==self.session_filter_scope()
        def failed(_):
            if not current():return
            self.session_results_state="failed"
            self.update_session_actions()
        def done(result):
            if not current():return
            data=result.get("data")
            if not isinstance(data,list):raise ValueError("Invalid session list")
            known={t["id"] for t in self.session_data}
            values=list(self.session_data)
            for thread in data:
                if not isinstance(thread,dict) or not isinstance(thread.get("id"),str):raise ValueError("Invalid session identity")
                if thread.get("cwd") and Path(thread["cwd"])!=Path(cwd):continue
                if thread["id"] not in known:values.append(thread);known.add(thread["id"])
            # Only successful scoped results establish archive membership.
            draft_keys=set(self.unsent_draft_keys())
            for thread in values:
                key=self.drafts.key(cwd,thread["id"])
                if archived and key in draft_keys:self.archived_draft_keys.add(key)
                elif not archived:self.archived_draft_keys.discard(key)
            self.session_data=values;self.session_cursor=result.get("nextCursor")
            self.session_results_scope=scope;self.session_results_state="ready"
            self.render_sessions()
        self.request("thread/list",params,done,failed)

    def session_change(self,method,params,generation=None):
        if not self.session_actions_available() or (generation is not None and generation!=self.session_generation):return
        if method not in ("thread/name/set","thread/archive","thread/unarchive","thread/delete"):return
        if not any(t.get("id")==params.get("threadId") for t in self.session_data):return
        self.session.begin_operation("session-change");self.update_controls()
        def done(_result):
            key=self.drafts.key(self.project,params["threadId"])
            if method=="thread/archive" and key in self.unsent_draft_keys():self.archived_draft_keys.add(key)
            elif method in ("thread/unarchive","thread/delete"):self.archived_draft_keys.discard(key)
            if method in ("thread/archive","thread/delete") and self.thread_id==params["threadId"] and self.session.phase in ("idle","failed"):
                old_key=self.draft_key()
                self.switch_thread(None);self.reset_transcript()
                if method=="thread/delete":self.drafts.forget(old_key)
                if method=="thread/delete":
                    self.say("Session deleted","Start a new session or select another conversation.")
                else:self.say("Session archived","Start a new session or restore it from archived sessions.")
            if method=="thread/delete":self.set_status("Session deleted by Codex.")
            elif method=="thread/archive":self.set_status("Session archived.")
            elif method=="thread/unarchive":self.set_status("Session restored.")
            elif method=="thread/name/set":self.set_status("Session renamed.")
            if method=="thread/delete":
                key=self.drafts.key(self.project,params["threadId"])
                self.drafts.forget(key);self.draft_permissions.pop(key,None)
                self.attachment_drafts.pop(key,None);self.skill_drafts.pop(key,None);self.draft_models.pop(key,None)
            self.session.end_operation();self.update_controls();self.refresh_sessions()
        self.request(method,params,done,lambda _:self.session.end_operation())

    def rename_session(self,*_,thread=None):
        thread=thread or self.selected_session()
        if not thread or self.archived_toggle.get_active() or not self.session_actions_available():return
        ident=thread["id"];generation=self.session_generation
        dialog=Adw.MessageDialog(transient_for=self,heading="Rename session")
        entry=Gtk.Entry(text=thread.get("name") or "",placeholder_text="Session name")
        dialog.set_extra_child(entry)
        dialog.add_response("cancel","Cancel");dialog.add_response("rename","Rename")
        dialog.set_response_appearance("rename",Adw.ResponseAppearance.SUGGESTED)
        dialog.set_close_response("cancel");dialog.set_default_response("cancel")
        dialog.set_response_enabled("rename",bool(entry.get_text().strip()))
        entry.connect("changed",lambda *_:dialog.set_response_enabled("rename",bool(entry.get_text().strip())))
        dialog.connect("response",lambda _d,r:self.session_change("thread/name/set",{"threadId":ident,"name":entry.get_text().strip()},generation) if r=="rename" else None)
        dialog.present()

    def archive_session(self,*_,thread=None):
        thread=thread or self.selected_session()
        if not thread or not self.session_actions_available():return
        ident=thread["id"];restore=self.archived_toggle.get_active();generation=self.session_generation
        verb="Restore" if restore else "Archive"
        title=thread.get("name") or thread.get("preview") or "Untitled session"
        dialog=Adw.MessageDialog(transient_for=self,heading=verb+" session?",body=title+"\n\n"+("Return this conversation to active sessions." if restore else "Hide this conversation from active sessions. It can be restored later."))
        dialog.add_response("cancel","Cancel");dialog.add_response("confirm",verb)
        dialog.set_default_response("cancel");dialog.set_close_response("cancel")
        dialog.connect("response",lambda _d,r:self.session_change("thread/unarchive" if restore else "thread/archive",{"threadId":ident},generation) if r=="confirm" else None)
        dialog.present()

    def delete_session(self,*_,thread=None):
        thread=thread or self.selected_session()
        if not thread or not self.session_actions_available():return
        ident=thread["id"];generation=self.session_generation
        title=thread.get("name") or thread.get("preview") or "Untitled session"
        # Use the official single-session delete operation; never edit Codex history files.
        dialog=Adw.MessageDialog(transient_for=self,heading="Permanently delete session?",
            body=title[:250]+"\n\nThis requests deletion of this Codex conversation and its history. It cannot be restored from Archived. Project files are not deleted.")
        dialog.add_response("cancel","Cancel");dialog.add_response("delete","Delete permanently")
        dialog.set_default_response("cancel");dialog.set_close_response("cancel")
        dialog.set_response_appearance("delete",Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.connect("response",lambda _d,r:self.session_change("thread/delete",{"threadId":ident},generation) if r=="delete" else None)
        dialog.present()

    def new_session(self,*_,after=None):
        if not self.ready or not self.workspace_selected or self.busy or self.git_inspector.operation:return
        replacing=self.session.replacement_required;source=self.draft_key()
        choice=self.model_choice() if not self.thread_id or after or replacing else resolve_model(self.preferences,self.models)[:2]
        self.session.begin_operation("start");self.update_controls()
        sandbox,approval=self.permission_selection()
        def done(result):
            thread=result["thread"];ident=thread["id"]
            if Path(thread.get("cwd") or self.project).resolve()!=Path(self.project).resolve():
                raise RuntimeError("Server returned a different workspace")
            if not isinstance(ident,str) or not ident or ident==self.thread_id or self.draft_key()!=source:raise ValueError("Fresh session identity was reused or source changed")
            destination=(source[0],ident)
            if self.drafts.load(destination) or self.attachment_drafts.get(destination) or self.skill_drafts.get(destination) or destination in self.drafts.recovery:
                raise ValueError("Destination has an existing local draft or session identity. Nothing was overwritten.")
            if replacing:
                if (not self.session.replacement_required or self.session.phase!="idle" or not thread.get("cwd")
                        or (thread.get("status") or {}).get("type")!="idle" or thread.get("turns")):
                    raise ValueError("Replacement is not a verified fresh session. No prompt sent.")
                if not self.workflow.replace_session_task(source[1],ident):
                    raise ValueError("Task linkage could not be transferred. Original draft and task retained; no prompt sent.")
            self.switch_thread(ident,migrate=after is not None or replacing,permissions=(sandbox,approval))
            if thread.get("cwd") and (thread.get("status") or {}).get("type")=="idle" and not thread.get("turns"):self.session.mark_fresh()
            self.apply_model(*choice,inherit_effort=choice[1] is None)
            self.session.end_operation()
            self.reset_transcript()
            self.say("New session","Sandbox: "+sandbox+" · approvals: "+approval+". Send a message to begin.")
            self.history_view_context=self.draft_key()
            self.update_controls();self.refresh_sessions()
            if after:after()
        params={"cwd":str(self.project),"sandbox":sandbox,"approvalPolicy":approval}
        if choice[0]:params["model"]=choice[0]
        self.request("thread/start",params,done,lambda _:self.session.end_operation())

    def open_workflow_session(self,draft=None,review=None,copy_key=None):
        recovering=bool(copy_key is not None and review is None and self.archived_recovery_available(copy_key))
        if not self.ready or not self.workspace_selected or (self.busy and not recovering) or self.git_inspector.operation:return
        source=self.draft_key()
        attachments=skills=()
        if copy_key is not None:
            if copy_key not in self.unsent_draft_keys() or copy_key[0]!=source[0] or review is not None:return
            self.save_draft()
            draft=self.drafts.load(copy_key)
            attachments=self.attachment_drafts.get(copy_key,())
            skills=self.skill_drafts.get(copy_key,())
        choice=resolve_model(self.preferences,self.models)[:2]
        self.session.begin_operation("start");self.update_controls()
        def done(result):
            thread=result.get("thread") or {};ident=thread.get("id")
            policy=result.get("sandbox") or {}
            cwd=thread.get("cwd") or result.get("cwd")
            if (not isinstance(ident,str) or not ident or ident==source[1] or not cwd
                    or Path(cwd).resolve()!=Path(source[0]).resolve()
                    or not isinstance(policy,dict) or policy.get("type")!="readOnly"
                    or policy.get("networkAccess") is not False or result.get("approvalPolicy")!="never"
                    or (thread.get("status") or {}).get("type")!="idle"):
                raise ValueError("Fresh read-only, network-disabled, idle session could not be verified. No turn sent.")
            if self.draft_key()!=source:raise ValueError("Source conversation changed. No turn sent.")
            if copy_key is not None and (ident==copy_key[1] or thread.get("turns")
                    or result.get("approvalsReviewer")!="user"
                    or any(t.get("id")==ident for t in self.session_data)
                    or any(j.data["thread"]==ident for j in self.agents.jobs.values())):
                raise ValueError("Copy destination is not a verified fresh session. Original draft retained.")
            if self.drafts.load((source[0],ident)) or self.attachment_drafts.get((source[0],ident)) or self.skill_drafts.get((source[0],ident)):
                raise ValueError("Destination has an existing draft. No turn sent.")
            if recovering and (not self.session.archived_copy_can_open or self.pending_submission is not None):
                # Never abandon uncertain prior execution to open a copy.
                # Retain a distinct verified unsent destination in memory.
                destination=(source[0],ident)
                self.drafts.save(destination,draft)
                self.drafts.remember_recovery(destination,"unsent")
                if attachments:self.attachment_drafts[destination]=attachments
                if skills:self.skill_drafts[destination]=skills
                self.draft_permissions[destination]=("read-only","never")
                self.session.end_operation();self.update_controls()
                self.set_status("Draft copied · restore and reconcile the original before opening the copy. Nothing sent.")
                return
            self.switch_thread(ident,permissions=("read-only","never"))
            if not thread.get("turns"):self.session.mark_fresh()
            self.apply_model(*choice,inherit_effort=choice[1] is None)
            self.session.end_operation()
            self.say("New session","Read-only · never ask. "+("Review conversation." if review else "Copied draft; review it before sending." if copy_key is not None else "Handover draft prepared; review it before sending."))
            self.history_view_context=self.draft_key()
            self.update_controls();self.refresh_sessions()
            if draft is not None:
                if copy_key is not None:
                    self.attachments=attachments;self.selected_skills=skills
                    self.attachment_bar.render()
                self.prompt.get_buffer().set_text(draft)
                self.save_draft();self.update_controls()
                self.set_status("Copied draft ready · original preserved · not sent" if copy_key is not None else "Handover draft ready · not sent")
            elif review:
                target,title=review
                self.start_native_review(target,title,source[1])
        params={"cwd":source[0],"sandbox":"read-only","approvalPolicy":"never"}
        if copy_key is not None:params["approvalsReviewer"]="user"
        if choice[0]:params["model"]=choice[0]
        self.request("thread/start",params,done,lambda _:self.session.end_operation())

    def start_native_review(self,target,title,source):
        if self.busy or not self.thread_id or not self.ready:return
        record_id=self.workflow.prepare_review(title,source)
        if not record_id:return # Do not submit an untracked review.
        context=self.draft_key()
        generation=self.session.begin_turn()
        self.active_sandbox_mode="read-only";self.active_approval_policy="never"
        self.finish_streams();self.clear_turn_reviews()
        self.set_agent_activity(TurnActivity(context,title,observed=False))
        self.say("Review",title+" · read-only · never ask")
        self.update_controls()
        def done(result):
            if self.draft_key()!=context or self.session.generation!=generation:return
            turn=result.get("turn") or {}
            if result.get("reviewThreadId")!=context[1] or not turn.get("id"):
                raise ValueError("Review identity could not be verified. Recheck session before continuing.")
            if not self.workflow.note_review_alias(turn["id"],record_id):
                raise ValueError("Review event identity does not match the local record.")
            # review/start acknowledges an event ID, not necessarily the active RPC turn.
            # Only turn/started or explicit reconciliation can establish the interrupt ID.
            def check_started():
                if (not self.closing and self.draft_key()==context and self.session.generation==generation
                        and self.session.phase=="starting" and not self.turn_id):
                    self.session.phase="uncertain"
                    self.workflow.mark_review(record_id,status="unverified")
                    self.set_status("Review acknowledged · recheck session for confirmed running turn")
                    self.update_controls()
                return False
            GLib.timeout_add_seconds(8,check_started)
        def failed(kind):
            self.session.start_failed(generation,kind=="rpc")
            if self.session.phase=="failed":
                self.workflow.mark_review(record_id,status="failed")
            elif self.session.phase=="uncertain":
                self.workflow.mark_review(record_id,status="unverified")
        self.request("review/start",{"threadId":context[1],"target":target,"delivery":"inline"},done,failed)

    def resume_session(self,_,row):
        if not self.session_actions_available() or not any(t is row.thread for t in self.session_data):return
        if self.archived_toggle.get_active():
            self.set_status("Restore the archived session before resuming.")
            return
        if not self.ready or not self.workspace_selected or self.busy or self.git_inspector.operation:return
        if Path(row.thread.get("cwd") or self.project).resolve()!=Path(self.project).resolve():return
        self.open_thread(row.thread["id"])

    def hold_foreground(self):
        """Lock controls while evidence is incomplete. Retire only proven ambiguity."""
        if self.session.provisional_turn:
            saved=self.workflow.guard_checkpoint(self.thread_id,self.session.provisional_turn,self.session.pending_turns)
            self.set_status("Unfamiliar turn · Recheck session to verify ownership" if saved else
                            "Checkpoint verification could not be saved · Recheck before closing")
            self.update_controls()
            return
        self.active_sandbox_mode="unknown";self.active_approval_policy="never"
        self.clear_turn_reviews()
        if self.launch_events:
            self.session.defer_launch(self.launch_events)
            self.drain_launch_events(None)
        self.workflow.exclude_ambiguous_turns()
        self.set_status("Execution changed · Recheck session to verify the active turn")
        self.update_controls()

    def open_thread(self,ident,recover=False):
        if self.session.operation or self.session.awaiting_launch or self.session.evidence.interrupt:return
        key=self.drafts.key(self.project,ident)
        if ident!=self.thread_id and self.drafts.recovery.get(key):
            self.switch_thread(ident);recover=True
            if self.session.replacement_required:
                self.say("Recovered draft","Send or New session will create a replacement. No prompt was replayed.")
                self.update_controls();return
        self.save_draft()
        self.session.begin_operation("reconcile" if recover else "resume",ident)
        self.deferred_events.clear()
        approval_check=self.file_previews.start_check()
        def need_file_history():
            return (any(r["method"]==FILE_APPROVAL or self.file_previews.blocked(r["params"])
                        for r in self.approvals.values())
                    or any(e.get("method") in (FILE_APPROVAL,"item/fileChange/patchUpdated")
                           for e in self.deferred_events))
        self.update_controls()
        def failed(kind):
            if kind=="writer":
                # A rejected first open leaves the previous selection intact.
                # A reconnect cannot release an uncertain execution or replace
                # a supposedly unsent draft just because another client owns it.
                if recover or ident==self.thread_id or self.deferred_events:
                    self.switch_thread(ident)
                    self.session.suspend_execution()
                self.session.end_operation()
                self.reject_deferred_requests()
                self.session.writer_target=ident
                return
            if kind=="archived":
                if ident==self.thread_id:
                    self.session.mark_archived(activity_uncertain=bool(self.deferred_events or self.pending_submission))
                    self.active_sandbox_mode="unknown";self.active_approval_policy="never";self.clear_turn_reviews()
                self.session.end_operation()
                self.reject_deferred_requests()
                return
            if recover and kind=="rpc" and not self.deferred_events and ident==self.thread_id and self.session.abandon_unsent():
                self.save_draft()
                self.say("Workbench","The empty or rejected-first-prompt session could not be resumed. Your draft and attachments are retained; Send or New session will create a replacement. Nothing was replayed.")
                return
            if recover or kind!="rpc" or self.deferred_events:
                self.switch_thread(ident)
                self.session.suspend_execution()
            self.session.end_operation()
            self.reject_deferred_requests()
        attempts=0
        previously_excluded=set(self.session.excluded_turns) if self.thread_id==ident else set()
        def check():
            nonlocal attempts
            attempts+=1
            round_start=len(self.deferred_events)
            epoch=self.session.runtime_epoch
            def resumed(result):
                thread=result["thread"]
                if thread["id"]!=ident or Path(thread.get("cwd") or self.project).resolve()!=Path(self.project).resolve():
                    raise RuntimeError("Server returned a different conversation or workspace")
                saved=self.workflow.pending_outcomes(ident)
                guards=self.workflow.pending_verifications(ident)
                if saved or guards:
                    self.switch_thread(ident)
                    self.session.begin_operation("reconcile",ident)
                    for assignment,others in guards.items():
                        self.session.pending_turns.update(others | {assignment})
                    for turn_id,outcome in saved.items():
                        self.session.retain_terminal(turn_id,outcome)
                same=self.thread_id==ident
                known=(self.session.provisional_turn or self.turn_id) if same else None
                inline=thread.get("turns",[])
                validate_turns(inline,ident)
                retired={t["id"] for t in inline if t["status"] in TERMINAL}
                if same:retired.update(self.session.finished)
                active={t["id"] for t in inline if t["status"]=="inProgress"}
                if known:active.add(known)
                events=self.deferred_events
                # A pending request is evidence to verify. It must never select
                # a turn, suppress the real assignment or enable Stop by itself.
                for event in events:
                    if event.get("method")=="turn/started":
                        observed=execution_identity(event)
                        if observed and observed not in retired:active.add(observed)
                status=(thread.get("status") or {}).get("type")
                requests=any("id" in e and execution_identity(e) not in retired for e in events)
                if same and len(active)>1:
                    for observed in active:
                        if self.session.guard_assignment(observed):self.hold_foreground()
                mixed=((same and self.session.unbound_activity) or terminal_conflict(inline,events)
                       or (len(active)>1 and not (same and self.session.provisional_turn)))
                needs_history=(mixed or requests or need_file_history()
                               or (same and (self.session.activity_incomplete or self.session.awaiting_history
                                             or self.session.evidence.requests or self.session.pending_turns))
                               or any(e.get("method") in ("turn/started","turn/completed") for e in events)
                               or (status=="active" and not any(t["status"]=="inProgress" for t in inline))
                               or (known and any(e.get("method")=="thread/status/changed" for e in events)))
                if not needs_history:
                    finish(result,thread);return
                self.switch_thread(ident)
                self.session.begin_operation("reconcile",ident)
                # We have joined the target thread. A failed listing is never
                # equivalent to a rejected resume of an unopened conversation.
                self.session.suspend_execution()
                if status=="active":self.session.observe_activity()
                self.session.defer_requests(events)
                self.session.evidence.requests.difference_update(retired)
                if mixed:
                    self.session.require_recheck(*active)
                    self.hold_foreground()
                def current():
                    return self.session.operation=="reconcile" and self.session.target==ident and self.ready
                def incomplete(kind):
                    if not current():return
                    failed("history")
                    self.set_status("Execution history not confirmed · Recheck session before continuing")
                    self.update_controls()
                def retry():
                    if attempts<3:check()
                    else:incomplete("conflict")
                def classify(history):
                    if not thread.get("cwd") or self.session.runtime_epoch!=epoch:return "retry",None
                    # A later manual check may prove idle for a disputed turn,
                    # but can never restore its privileges or create a handover.
                    disputes=disputed_outcomes(history.turns,events,self.session.terminal_outcomes,
                                                withheld=previously_excluded)
                    if disputes:
                        self.session.dispute(disputes)
                        self.hold_foreground()
                        return "retry",None
                    if self.session.awaiting_history-history.ids:
                        return ("scan" if history.cursor else "retry"),None
                    if any(t["status"]=="inProgress" and t["id"] in self.session.finished for t in history.turns):
                        return "retry",None
                    pending=self.session.pending_turns | self.session.evidence.requests
                    return reconcile_agent(status,history.turns,history.cursor,events,round_start,known,pending,retired)
                def commit(state,turn,history):
                    original=self.session.provisional_turn
                    held=set(guards)
                    if original:held.add(original)
                    required=self.session.pending_turns | self.session.evidence.requests
                    for assignment in held:
                        ownership=self.session.assignment_status(assignment,history,required)
                        if ownership=="mixed":
                            # Even a newer finished turn invalidates a snapshot
                            # of the original task. A running replacement is Stop-only.
                            self.session.excluded_turns.add(assignment)
                            self.session.require_recheck(assignment,*required)
                            self.hold_foreground()
                        elif ownership!="verified":
                            incomplete("history");return
                        elif not self.workflow.guard_checkpoint(ident,assignment,None):
                            incomplete("workflow");return
                    if state=="active" and (known or self.session.awaiting_history) and turn["id"]!=known:
                        self.session.require_recheck(turn["id"])
                        self.hold_foreground()
                    if self.session.unbound_activity:
                        if not self.workflow.exclude_ambiguous_turns():incomplete("workflow");return
                        self.session.confirm_runtime(history.turns)
                    self.session.provisional_turn=None
                    verified=[t for t in history.turns if t["id"] in self.session.awaiting_history
                              or (t["id"] in held and t["status"] in TERMINAL)]
                    self.session.awaiting_history.clear()
                    self.session.pending_turns.clear()
                    self.session.evidence.requests.clear()
                    self.session.evidence.history(ident,[t for t in inline if t["status"] in TERMINAL])
                    self.session.evidence.history(ident,history.turns)
                    # Lifecycle evidence has already been reconciled. Replaying it
                    # here would replay the stale transition we just ruled out.
                    self.deferred_events=[e for e in events if e.get("method") not in
                                          ("turn/started","turn/completed","thread/status/changed")]
                    finish(result,{**thread,"turns":[turn] if state=="active" else []})
                    if verified and state!="active":
                        self.workflow.observe_history(verified,verified=True)
                        self.update_controls()
                # Workflow ownership is separate from the current execution.
                # Restrict item reads up front, including on a deep head recheck.
                scope={turn_id:saved.get(turn_id) for turn_id in guards} if guards else None
                def completion_during_read():
                    outstanding=set(guards)|self.session.awaiting_history
                    return any(e.get("method")=="turn/completed"
                            and ((e.get("params") or {}).get("turn") or {}).get("id") in outstanding
                            for e in events[round_start:])
                inspect_execution_history(ident,self.request,current,classify,commit,retry,incomplete,self.set_status,
                    limits=getattr(self,"history_limits",None),
                    details=bool(status=="active" or scope or mixed or self.session.awaiting_history
                                 or need_file_history() or self.session.activity_incomplete),
                    retry_on_change=completion_during_read,capture_scope=scope)
            self.request("thread/resume",{"threadId":ident,"excludeTurns":True},resumed,failed)
        def finish(result,thread):
            self.archived_draft_keys.discard(key)
            conflicts={k:v for k,v in self.file_previews.conflicts.items() if k[0]==ident}
            self.switch_thread(ident)
            self.file_previews.conflicts.update(conflicts)
            self.session.hydrate(thread)
            limited=self.session.activity_incomplete
            actual=verified_resume_policy(result,self.project)
            self.session.verify_policy(actual)
            self.active_sandbox_mode,self.active_approval_policy=actual
            if self.turn_id in self.session.excluded_turns:
                self.active_sandbox_mode="unknown";self.active_approval_policy="never"
            current=None
            if not self.session.busy:self.clear_turn_reviews()
            elif self.turn_id:
                self.prune_turn_requests()
                # Pending assignments may have switched the thread before
                # finish. Include revisions buffered before that switch too.
                for event in self.deferred_events:
                    p=event.get("params") or {}
                    if p.get("threadId")==ident and p.get("turnId")==self.turn_id:
                        self.file_previews.observe(event.get("method"),p,checking=True)
                current=next((t for t in thread.get("turns",[]) if t.get("id")==self.turn_id),None)
                restored=self.file_previews.reconcile(ident,current or {"id":self.turn_id},started=approval_check)
                for command_key,item in restored.items():
                    self.file_previews.cache_command(self.review_items,command_key,item)
                self.refresh_item_reviews()
            preserve=recover and self.history_view_context==self.draft_key()
            if not preserve:
                self.reset_transcript()
                self.say("Recovered session" if recover else "Resumed session",thread.get("name") or thread.get("preview") or ident)
            else:self.log("Reconnected to "+ident+"; visible history preserved")
            self.prepare_history(result.get("turnsBackwardsCursor"),catchup=preserve)
            model_id=result.get("model") or thread.get("model")
            effort=result.get("reasoningEffort") or thread.get("reasoningEffort")
            self.server_models[self.draft_key()]=(model_id,effort)
            if self.models:self.restore_model_choice()
            # Older servers may still return inline turns despite excludeTurns.
            if thread.get("turns"):
                turns=list(reversed(thread["turns"]))
                self.render_history(turns,"catchup" if preserve else "initial")
                self.observe_saved_activity(turns,"catchup" if preserve else "initial")
                if self.turn_id and self.workflow.pending_task(self.turn_id):
                    model=self.agent_activity
                    if model and model.turn_id==self.turn_id:
                        model.checkpoint_details_pending=not complete_activity(current or {},ident)
            if recover and self.pending_submission:
                self.say("Workbench","A previous prompt had uncertain delivery. Its draft was preserved; check this conversation before sending it again. Workbench did not retry.")
                self.pending_submission=None
            self.set_status("Activity incomplete · Stop only · Recheck session" if limited else
                            "Permissions changed · Stop only · Recheck session" if self.session.required_policy else
                            "Active turn recovered · Stop is available" if self.session.execution.can_stop else
                            "Turn identity unconfirmed · recheck session before sending" if self.session.phase=="uncertain" else
                            "Connected · conversation ready")
            queued,self.deferred_events=self.deferred_events,[]
            # Resume verification is complete before any pending request
            # becomes actionable. Resolved requests receive no second reply.
            for event in self.unresolved_requests(queued):self.handle_message(event,replayed=True)
            if self.turn_id:
                self.ensure_agent_turn({"id":self.turn_id},self.session.phase)
                if self.session.execution.can_interact and self.workflow.pending_task(self.turn_id):
                    self.session.assignment_turn=self.turn_id
            for record in self.approvals.values():record["token"]=object()
            self.render_approvals()
            self.update_controls()
            self.load_history()
        # Rejoin without overwriting the existing thread's permissions; future turns explicitly set them.
        # A normal resume keeps the user's selected policy for subsequent turns only.
        check()

    def send_prompt(self,*_):
        if self.can_steer():return self.steer_prompt()
        if not self.ready or not self.workspace_selected or self.busy or self.git_inspector.operation:return
        raw=self.prompt_text();text=raw.strip();attachments=self.attachments;skills=self.selected_skills
        if not text and not attachments and not skills:return
        if is_reference_slash_command(text,self.catalog):
            self.say("Workbench","This reference-only slash command is not supported in the GUI. Use the integrated terminal.")
            return
        try:inputs=build_input(text,attachments,self.integrations.validated_skills(skills))
        except (OSError,ValueError,RuntimeError) as e:self.set_status("Attachment: "+str(e)[:180]);return
        display=display_input(inputs)
        workspace=self.project
        def send():
            if self.project!=workspace or not self.thread_id or self.prompt_text()!=raw or self.attachments!=attachments or self.selected_skills!=skills:return
            self.prepare_agent_submission(display,raw,submit)
        def submit():
            if self.project!=workspace or not self.thread_id or self.prompt_text()!=raw or self.attachments!=attachments or self.selected_skills!=skills:return
            try:inputs=build_input(text,attachments,self.integrations.validated_skills(skills))
            except (OSError,ValueError,RuntimeError) as e:
                if self.agent_activity:self.agent_activity.phase="unknown";self.agent_activity.changed()
                self.set_status("Attachment: "+str(e)[:180]);self.update_controls();return
            client_id=str(uuid.uuid4())
            generation=self.session.begin_submission()
            self.clear_notice("workbench-turn")
            self.pending_submission=(generation,self.draft_key(),raw,display_input(inputs),attachments,client_id,skills)
            self.finish_streams();self.clear_turn_reviews()
            options=self.selection_options()
            policy=self.permission_selection()
            self.active_sandbox_mode,self.active_approval_policy=policy
            self.update_controls()
            params={"threadId":self.thread_id,"input":inputs,"clientUserMessageId":client_id,"cwd":str(self.project)}
            params.update(turn_permissions(self.active_sandbox_mode,self.active_approval_policy,self.project));params["approvalsReviewer"]="user"
            params.update(options)
            self.log("Turn permissions: "+self.active_sandbox_mode+" · "+self.active_approval_policy)
            if options:self.log("Turn settings: "+options["model"]+" · "+options.get("effort","default"))
            def done(result):
                if self.session.generation!=generation:return
                turn=result["turn"]
                if result.get("threadId",self.thread_id)!=self.thread_id:
                    raise ValueError("Launch acknowledgement belongs to another conversation")
                self.verify_submission(generation,turn,policy)
            def failed(kind):
                self.session.start_failed(generation,kind=="rpc")
                if generation==self.session.generation and not self.turn_id:
                    self.session.defer_launch(self.launch_events)
                    self.drain_launch_events(None)
                if self.session.phase=="failed":self.pending_submission=None
                elif self.session.phase=="uncertain":self.log("Prompt delivery uncertain; draft preserved. Recheck session; never automatically resend.")
                if self.agent_activity and self.agent_activity.turn_id is None:
                    self.agent_activity.phase=self.session.phase;self.agent_activity.changed()
            self.request("turn/start",params,done,failed)
        if self.thread_id and not self.session.replacement_required:send()
        else:self.new_session(after=send)

    def accept_submission(self,turn_id=None):
        submission=self.pending_submission
        if not submission:return
        generation,key,raw,text,attachments,client_id,skills=submission
        if generation!=self.session.generation or key!=self.draft_key():return
        self.pending_submission=None
        record=self.say("You",text,record=bool(turn_id),force_follow=True)
        if turn_id:self.local_user_messages[(turn_id,client_id)]=record
        self.clear_sent_draft(key,raw,attachments,skills)

    def clear_sent_draft(self,key,raw,attachments,skills=()):
        if self.draft_key()!=key:return
        self.drafts.forget(key);self.attachment_drafts.pop(key,None);self.skill_drafts.pop(key,None)
        if self.attachments==attachments:self.attachments=()
        if self.selected_skills==skills:self.selected_skills=()
        self.attachment_bar.render()
        if self.prompt_text()==raw:self.prompt.get_buffer().set_text("")
        self.update_controls()

    def steer_prompt(self):
        if not self.can_steer():return
        raw=self.prompt_text();attachments=self.attachments;skills=self.selected_skills
        if not raw.strip() and not attachments and not skills:return
        if is_reference_slash_command(raw,self.catalog):
            self.set_status("Reference-only slash command; not sent as steering.");return
        try:inputs=build_input(raw,attachments,self.integrations.validated_skills(skills))
        except (OSError,ValueError,RuntimeError) as e:self.set_status("Attachment: "+str(e)[:180]);return
        context=self.draft_key();ident=self.turn_id;client_id=str(uuid.uuid4())
        record={"context":context,"turn":ident,"client_id":client_id,"raw":raw,
                "attachments":attachments,"skills":skills,"text":display_input(inputs),"generation":self.transport_generation}
        self.pending_steer=record;self.update_controls();self.set_status("Sending steering guidance…")
        def done(result):
            if self.pending_steer is not record:return
            if result.get("turnId")!=ident:raise ValueError("Steering acknowledgement did not match the exact turn")
            self.accept_steer(record)
        def failed(kind):
            if self.pending_steer is not record:return
            self.pending_steer=None
            if kind!="rpc":
                if self.turn_id==ident:self.session.phase="uncertain"
                self.say("Workbench","Steering delivery is uncertain. Your draft and attachments were preserved; check the conversation before resending. No automatic retry.")
            self.update_controls()
        record["request_id"]=self.request("turn/steer",{"threadId":self.thread_id,"expectedTurnId":ident,
                    "clientUserMessageId":client_id,"input":inputs},done,failed)

    def accept_steer(self,record):
        if self.pending_steer is not record or record["context"]!=self.draft_key() or record["generation"]!=self.transport_generation:return
        # Exact RPC acknowledgement or client-message identity is delivery evidence,
        # even if the turn completed or was reconciled before that acknowledgement.
        self.pending_steer=None
        # A matching server user item independently confirms delivery; suppress
        # a later redundant timeout or RPC error for that exact request.
        pending=self.pending.pop(record.get("request_id"),None)
        if pending and pending.timeout:GLib.source_remove(pending.timeout)
        self.local_user_messages[(record["turn"],record["client_id"])]=self.say("You",record["text"],record=True,force_follow=True)
        self.log("Steering guidance accepted for the active turn.")
        self.clear_sent_draft(record["context"],record["raw"],record["attachments"],record["skills"])
        if self.turn_id==record["turn"]:self.set_status("Steering accepted · agent running")

    def verify_submission(self,generation,turn,policy):
        """Keep the launch provisional until all other observed identities are scoped."""
        thread=self.thread_id
        transport=self.transport_generation
        validate_turns([turn],thread)
        ident=turn["id"]
        if ident in self.session.finished:raise ValueError("Launch returned a finished identity")
        def current():
            return (self.ready and self.thread_id==thread and self.transport_generation==transport
                    and self.session.generation==generation and self.session.awaiting_launch)
        def bind(confirmed):
            if not current() or self.disputed_launch(confirmed):return
            if not self.session.acknowledge_submission(generation,confirmed,self.launch_events,policy=policy):
                if self.session.unbound_activity:self.hold_foreground()
                return
            self.active_sandbox_mode,self.active_approval_policy=policy
            terminal=confirmed["status"] in TERMINAL
            self.turn_started({"id":ident,"status":"inProgress"} if terminal else confirmed,
                              acknowledged=True)
            if terminal:self.complete_turn(confirmed)

        if not current() or self.disputed_launch(turn):return
        candidates=self.session.launch_candidates(ident,self.launch_events)
        if not candidates:
            bind(turn)
            return
        # A second, still running turn may already exist. A declined or
        # resolved approval does not tell us whether that turn is older.
        self.session.pending_turns.update(candidates | {ident})
        self.set_status("Verifying launch against conversation history…")
        attempts=0
        def failed(kind):
            if not current():return
            others=self.session.launch_candidates(ident,self.launch_events)
            self.session.require_recheck(ident,*others)
            self.hold_foreground()
        def classify(history):
            return self.session.classify_launch(turn,self.launch_events,history)
        def commit(state,confirmed,history):
            if not current():return
            if state!="verified":
                failed(state)
                return
            self.session.evidence.history(thread,history.turns[1:])
            self.session.pending_turns.difference_update(history.ids)
            bind(confirmed)
        def check():
            nonlocal attempts
            if not current():return
            if attempts>=3:
                failed("conflict")
                return
            attempts+=1
            def page(params,listed,error):
                request_turn_page(self.request,params,current,listed,error,limits=self.history_limits)
            inspect_turn_history(thread,page,current,classify,commit,check,failed,self.set_status)
        check()

    def disputed_launch(self,turn):
        if not self.launch_events:return False
        ident=turn.get("id")
        conflicts=disputed_outcomes([turn],self.launch_events,fresh=False)
        if ident not in conflicts:return False
        for event in self.launch_events:
            observed=(event.get("params") or {}).get("turn") or {}
            if event.get("method")=="turn/completed" and observed.get("id")==ident:
                self.session.retain_terminal(ident,observed.get("status"))
        self.session.dispute({ident})
        self.hold_foreground()
        return True

    def drain_launch_events(self,ident):
        queued,self.launch_events=self.launch_events,[]
        for event in self.unresolved_requests(queued):
            params=event.get("params") or {}
            method=event["method"]
            observed=(params.get("turn") or {}).get("id") if method in ("turn/started","turn/completed") else params.get("turnId")
            if "id" in event:
                # A request for a different turn is denied by the exact-ID
                # policy. Do not feed it back as a new execution after the reply.
                self.handle_server_request(event)
            elif ident and method!="turn/started" and observed==ident:
                self.handle_message(event)

    def turn_started(self,turn,*,acknowledged=False):
        # Repeated start notifications cannot capture a newly linked task.
        if self.turn_id and self.turn_id==turn.get("id"):return
        external=self.session.phase in ("idle","failed") or self.session.operation=="snapshot"
        if self.session.observe_started(turn):
            if external:
                self.session.excluded_turns.add(turn["id"])
                self.active_approval_policy="never"
                self.active_sandbox_mode="unknown"
            # An externally started turn must cancel a baseline capture that has not submitted.
            if self.session.operation=="snapshot":
                self.session.end_operation();self.reset_agent_activity()
                self.log("An active turn was observed before submission; the unsent draft was preserved.")
            if not external and self.workflow.review_running():
                self.session.bound_policy=(turn["id"],("read-only","never"))
            self.ensure_agent_turn(turn,"running")
            self.workflow.turn_started(turn)
            self.prune_turn_requests()
            if acknowledged:self.accept_submission(turn["id"])
            self.set_status("Agent running")
            if acknowledged:self.drain_launch_events(turn["id"])
        elif self.session.unbound_activity or self.session.provisional_turn:
            self.hold_foreground();return
        self.update_controls()

    def stop_turn(self,*_):
        if not self.ready or not self.rpc or not self.session.execution.can_stop:return
        session=self.session
        ticket=session.evidence.begin_interrupt(self.turn_id,self.transport_generation)
        session.phase="interrupting";self.update_controls()
        def settle(accepted):
            if not session.evidence.finish_interrupt(ticket,self.transport_generation):return
            if (not accepted or ticket.conflict or session.verification_required
                    or self.turn_id!=ticket.turn_id or session.unbound_activity):
                if ticket.completion:
                    session.retain_terminal(ticket.turn_id,ticket.completion["status"])
                if ticket.conflict:session.dispute({ticket.turn_id})
                session.suspend_execution()
                self.set_status("Interrupt not confirmed · Recheck session")
            elif ticket.completion:
                self.complete_turn(ticket.completion)
            elif session.phase=="interrupting":
                session.phase="running"
                self.set_status("Interrupt requested · waiting for turn completion")
                self.log("Interrupt requested")
            self.update_controls()
        self.request("turn/interrupt",{"threadId":ticket.thread_id,"turnId":ticket.turn_id},
                     lambda _:settle(True),lambda _:settle(False))

    def complete_turn(self,turn):
        if not self.session.observe_completed(turn):
            ident=turn.get("id")
            ticket=self.session.evidence.interrupt
            if ((ticket and ticket.turn_id==ident and ticket.completion)
                    or ident in self.session.awaiting_history):
                # Retire a disputed capture before the Stop callback, Recheck
                # or shutdown can recover it from the first persisted label.
                if ident in self.session.excluded_turns:
                    saved=self.workflow.retire_disputed(self.thread_id,ident)
                    self.update_controls()
                    if not saved:self.set_status("Checkpoint dispute could not be saved · Recheck before closing")
                else:self.workflow.retain_outcome(self.thread_id,ident,turn.get("status"))
            return
        if self.session.operation=="snapshot":
            self.session.end_operation();self.reset_agent_activity()
            self.log("An external turn completed before submission; the unsent draft was preserved.")
        model=self.ensure_agent_turn(turn,turn.get("status","completed"))
        if model and self.file_previews.needs_capture(self.thread_id,turn):
            model.checkpoint_details_pending=True
        self.workflow.turn_completed(turn,model)
        if model:self.final_activity_snapshot(model)
        self.finish_streams()
        self.clear_turn_reviews()
        status=turn.get("status","unknown")
        error=turn.get("error")
        if error:self.show_agent_error(error,False)
        self.set_status("Turn "+status+(" · see conversation" if error else ""))
        self.update_controls();self.refresh_sessions();self.refresh_git();self.file_explorer.refresh(preserve=True)
        self.log("Turn completed: "+status)
        self.notify_turn("Codex turn "+status,"Open Workbench to review the conversation.")

    def show_agent_error(self,error,will_retry):
        if not isinstance(error,dict):error={"message":str(error)}
        message=str(error.get("message") or "Unknown agent error")[:2000]
        detail=error.get("additionalDetails")
        if detail:message+="\n"+str(detail)[:1500]
        reason=error.get("codexErrorInfo")
        if reason:message+="\nError type: "+str(reason)[:500]
        message+="\n"+("Codex will retry this operation." if will_retry else "See Activity; no request was automatically resent by Workbench.")
        self.say("Codex error",message);self.log(message)
        self.set_status("Agent error · "+("retrying" if will_retry else "see conversation"))

    def handle_message(self,m,*,replayed=False):
        if hasattr(self,"agents") and self.agents.message(m):return False
        p=m.get("params") or {}
        deferred=(self.session.operation in ("resume","reconcile") and p.get("threadId")==self.session.target)
        # Discard conflicting payloads before launch/resume buffering, rendering,
        # or mutation of activity and approval caches. Invalidate existing cards.
        if not valid_live_item(m.get("method"),p):
            if deferred or (self.thread_id and p.get("threadId")==self.thread_id and
                            (p.get("turnId")==self.turn_id or self.session.awaiting_launch)):
                for disputed in self.file_previews.invalidate(p):
                    self.review_items.pop(disputed,None)
                    self.refresh_item_reviews(disputed)
                model=self.agent_activity
                if model and model.context[1]==p.get("threadId") and model.turn_id==p.get("turnId"):
                    model.checkpoint_details_pending=True
            return False
        if m.get("method")=="serverRequest/resolved":
            # Resolve before either buffer. Leave any queued request as
            # execution evidence, but never present or answer it again.
            if p.get("threadId") and (deferred or p["threadId"]==self.thread_id):
                self.resolve_server_request(p)
            return False
        if p.get("threadId") and p.get("threadId")!=self.thread_id and (
                p.get("turnId") or m.get("method") in ("turn/started","turn/completed") or
                (m.get("method")=="thread/status/changed" and (p.get("status") or {}).get("type")=="active")):
            for key in tuple(self.drafts.recovery):
                if key[1]==p["threadId"]:self.drafts.remember_recovery(key,None)
        request="id" in m and "method" in m
        if request and self.known_request(m["id"],p):return False
        method=m.get("method")
        if (not deferred and self.thread_id and p.get("threadId")==self.thread_id
                and self.session.awaiting_launch and self.pending_submission):
            observed=(p.get("turn") or {}).get("id") if method in ("turn/started","turn/completed") else p.get("turnId")
            if observed and observed not in self.session.finished:
                if len(self.launch_events)>=128:raise ProtocolError("Launch event buffer full")
                if request or method in ("turn/started","turn/completed"):self.session.active_hint=True
                self.launch_events.append(m)
                return False
        # A failed history lookup must never roll back a revision. Process
        # updates before buffering and do not replay them over verified history.
        if (not replayed and self.thread_id and p.get("threadId")==self.thread_id
                and (deferred or (self.turn_id and p.get("turnId")==self.turn_id))):
            key=self.file_previews.observe(method,p,checking=deferred or not self.session.execution.can_interact)
            if key:
                item=p.get("item") if method=="item/started" else None
                self.file_previews.cache_command(self.review_items,key,item or {})
                self.refresh_item_reviews(key)
        # Inspect identity before dispatch, including a question or approval
        # which precedes both the turn/start notice and the runtime edge.
        if self.thread_id and p.get("threadId")==self.thread_id and (request or deferred):
            observed=execution_identity(m)
            if observed:
                observed=self.workflow.canonical_review_turn(observed)
                if observed not in self.session.finished:self.session.observe_activity()
                if deferred and request:
                    self.session.defer_requests([m])
                    if self.session.guard_assignment(observed):self.hold_foreground()
                elif self.session.observe_identity(observed,request=request):
                    self.hold_foreground()
            elif deferred and method=="thread/status/changed" and (self.turn_id or self.session.unbound_activity):
                self.session.observe_runtime((p.get("status") or {}).get("type"))
                if self.session.unbound_activity:self.hold_foreground()
        if deferred:
            if self.session.target==self.thread_id and method in ("turn/started","turn/completed"):
                old=p.get("turn") or {}
                if old.get("id") in self.session.finished and (method=="turn/started" or
                        self.session.terminal_outcomes[old["id"]]==old.get("status")):
                    return False
            # MCP startup uses a string status. Only a thread lifecycle
            # notification carries runtime status or proves active work.
            active_notice=method=="thread/status/changed" and (p.get("status") or {}).get("type")=="active"
            if self.session.target==self.thread_id and (p.get("turnId") or method in ("turn/started","turn/completed") or active_notice):
                self.session.observe_activity()
            if method=="turn/completed":
                turn=p.get("turn") or {}
                ident,status=turn.get("id"),turn.get("status")
                if isinstance(ident,str) and ident and status in TERMINAL:
                    if self.session.target==self.thread_id:
                        ident=self.workflow.canonical_review_turn(ident)
                        self.session.retain_terminal(ident,status)
                        if self.session.unbound_activity:self.hold_foreground()
                    self.workflow.retain_outcome(self.session.target,ident,status)
            if len(self.deferred_events)<500:
                self.deferred_events.append(m);return False
            raise ProtocolError("Resume event buffer full")
        if request:
            try:self.handle_server_request(m)
            except Exception:
                self.log("Server request handling failed. No approval was granted.")
                self.set_status("Server request failed · see Activity")
            return False
        if "id" in m:
            record=self.pending.pop(m["id"],None)
            if not record:return False
            if record.timeout:GLib.source_remove(record.timeout)
            if record.method=="thread/items/list" and isinstance(m.get("error"),HistoryOverflow):
                if record.on_error:record.on_error("oversized")
            elif "error" in m:
                self.request_failed(record,(m["error"] or {}).get("message","Unknown error"),"rpc")
            else:
                try:record.callback(m.get("result",{}))
                except Exception as e:self.request_failed(record,str(e),"response")
            return False
        method=m.get("method","")
        if method in ("skills/changed","mcpServer/oauthLogin/completed","mcpServer/startupStatus/updated"):
            self.integrations.event(method,p);return False
        if p.get("threadId") and p["threadId"]!=self.thread_id:return False
        if self.session.phase=="archived" and p.get("threadId")==self.thread_id and self.thread_id:
            if (method.startswith(("turn/","item/")) or (method=="thread/status/changed" and (p.get("status") or {}).get("type")=="active")):
                self.session.observe_activity()
            return False
        if method.startswith(("item/","turn/","thread/")) and (not self.thread_id or p.get("threadId")!=self.thread_id):return False
        if p.get("threadId")==self.thread_id and self.thread_id:
            item=p.get("item")
            raw_id=p.get("turnId")
            if (method in ("item/started","item/completed") and isinstance(item,dict)
                    and item.get("type")=="enteredReviewMode" and raw_id):
                if self.workflow.note_review_alias(raw_id) and self.session.phase=="starting":
                    self.session.active_hint=True
            if raw_id:
                canonical=self.workflow.canonical_review_turn(raw_id)
                if canonical!=raw_id:p={**p,"turnId":canonical}
            if method=="turn/completed":
                turn=p.get("turn") or {};raw_id=turn.get("id")
                entry=self.workflow.review_record(raw_id) if raw_id else None
                if entry and entry.get("event_turn")==raw_id:
                    canonical=self.workflow.canonical_review_turn(raw_id)
                    if not entry["turn"]:
                        # No confirmed active identity: never unlock on an alias alone.
                        if self.session.phase=="starting":
                            self.session.phase="uncertain"
                            self.workflow.mark_review(entry["id"],status="unverified")
                            self.set_status("Review ended before turn identity was confirmed · recheck session")
                            self.update_controls()
                        return False
                    p={**p,"turn":{**turn,"id":canonical}}
        if (method=="item/completed" and p.get("threadId")==self.thread_id and self.thread_id
                and p.get("turnId") and isinstance(p.get("item"),dict) and p["item"].get("type")=="exitedReviewMode"):
            item=p["item"];key=(p["turnId"],item.get("id"))
            if item.get("id") and (self.turn_id==p["turnId"] or p["turnId"] in self.session.finished or self.workflow.review_record(p["turnId"])):
                report=self.workflow.review_item(p["turnId"],item)
                if report and key not in self.history_items:
                    self.history_items[key]=self.say("Codex review",report,record=True)
            return False
        if method not in ("turn/started","turn/completed") and p.get("turnId") and (p["turnId"] in self.session.finished or
                               (self.turn_id and p["turnId"]!=self.turn_id)):return False
        if method=="thread/tokenUsage/updated":
            if p.get("threadId")==self.thread_id and self.turn_id and p.get("turnId")==self.turn_id:
                usage=token_usage(p)
                if usage is not None:self.foreground_usage=usage
                if self.settings_window:self.settings_window.update_live()
            return False
        if method.startswith("item/") and (not self.turn_id or p.get("turnId")!=self.turn_id):return False
        self.observe_agent_event(method,p)
        if method=="turn/started":
            if p.get("threadId")==self.thread_id and self.thread_id:self.turn_started(p.get("turn",{}))
        elif method=="thread/status/changed":
            status=p.get("status") or {}
            if isinstance(status,dict):self.session.observe_runtime(status.get("type"))
            if self.session.unbound_activity:self.hold_foreground()
            elif self.session.active_hint and self.session.phase=="starting":
                self.set_status("Thread active · waiting for confirmed turn identity")
                self.update_controls()
        elif method=="error":
            if not p.get("threadId"):
                self.log("Unscoped app-server error received");return False
            retry=bool(p.get("willRetry"))
            self.show_agent_error(p.get("error") or {},retry)
            if not retry and self.session.phase in ("starting","running","interrupting"):
                self.session.phase="uncertain"
                if self.agent_activity and self.agent_activity.phase not in TERMINAL:
                    self.agent_activity.phase="uncertain";self.agent_activity.changed()
                self.render_approvals();self.update_controls()
        elif method=="item/agentMessage/delta":
            key=(p.get("turnId"),p.get("itemId")) if p.get("turnId") and p.get("itemId") else None
            self.append_stream(p.get("itemId"),p.get("delta",""),key)
        elif method=="item/completed":
            item=p.get("item",{})
            if item.get("type")=="agentMessage":
                key=(p.get("turnId"),item.get("id")) if p.get("turnId") and item.get("id") else None
                self.finish_stream(item.get("id"),item.get("text"),key)
            elif item.get("type")=="userMessage":self.remember_user_item(p.get("turnId"),item)
            self.log("Completed: "+str(item.get("type","item")))
        elif method=="item/started":
            item=p.get("item",{})
            if item.get("type")=="userMessage":self.remember_user_item(p.get("turnId"),item)
            self.log("Started: "+str(item.get("type","item")))
        elif method=="turn/completed":
            if p.get("threadId")==self.thread_id and self.thread_id:self.complete_turn(p.get("turn",{}))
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
        self.toggle_terminal_drawer()

    def open_wizard(self,*_):
        if self.setup_window:
            self.setup_window.present();return
        wizard=Adw.Window(title="Getting Started",transient_for=self,modal=True,default_width=640,default_height=550)
        self.setup_window=wizard
        root=box(spacing=0);wizard.set_content(root)
        header=Adw.HeaderBar();header.set_title_widget(Adw.WindowTitle(title="Getting Started",subtitle="Codex Workbench"));root.append(header)
        page=box(margin=20,spacing=18)
        root.append(scroll(page))
        intro=label("Set up your workspace", "heading",True);page.append(intro)
        def group(title):
            g=Adw.PreferencesGroup(title=title);page.append(g);return g
        def row(g,title):
            r=Adw.ActionRow(title=title);r.set_subtitle_lines(2);g.add(r);return r
        def suffix(r,text,cb,tip=None):
            b=button(text,cb,tip);b.set_valign(Gtk.Align.CENTER);r.add_suffix(b);return b
        workspace=group("Workspace")
        folder=row(workspace,"Project folder")
        choose=suffix(folder,"Choose…",lambda *_:self.add_project(parent=wizard,on_selected=update),
                      "Choose an existing folder or create a folder in the chooser")
        prerequisites=group("Codex CLI")
        node=row(prerequisites,"Node.js and npm")
        cli=row(prerequisites,"Official Codex CLI")
        install=suffix(cli,"Install",lambda *_:install_cli())
        connection=group("Account and connection")
        account=row(connection,"Codex sign-in")
        login=suffix(account,"Sign in",lambda *_:login_cli(False))
        device_login=suffix(account,"Device code",lambda *_:login_cli(True),"Sign in from another browser or device")
        service=row(connection,"Local app-server")
        verify=suffix(service,"Refresh",lambda *_:self.check_cli(connect_after=True))
        details=label("","dim-label",True);page.append(details)
        footer=box(Gtk.Orientation.HORIZONTAL,margin=12)
        footer.append(label("Uses your existing CLI authentication.","dim-label",True))
        spacer=Gtk.Box(hexpand=True);footer.append(spacer)
        finish=button("Finish",lambda *_:finish_setup());finish.add_css_class("suggested-action");footer.append(finish);root.append(footer)
        installing=False;login_polling=False;finish_requested=False
        def closed(*_):
            self.setup_window=None;self.setup_update=None
            return False
        wizard.connect("close-request",closed)
        def update():
            if self.setup_window is not wizard:return
            exe=None if getattr(self.get_application(),"smoke",False) else locate_codex()
            has_node=not getattr(self.get_application(),"smoke",False) and bool(shutil.which("npm") and shutil.which("node"))
            folder.set_subtitle(str(self.project) if self.workspace_selected else "Choose or create a local project folder.")
            choose.set_sensitive(not self.busy and not self.git_inspector.operation)
            node.set_subtitle("Available" if has_node else "Required for user-local npm installation.")
            cli.set_subtitle("Installed · "+str(exe) if exe else "Not installed; install locally without administrator access.")
            cli.set_tooltip_text(str(exe) if exe else None)
            install.set_sensitive(not exe and has_node and not installing)
            auth={"unknown":"Not checked","missing":"Install Codex first","checking":"Checking authentication…",
                  "authenticated":"Signed in","signed_out":"Not signed in","error":"Could not verify sign-in"}
            account.set_subtitle(auth.get(self.auth_state,"Not checked"))
            login.set_sensitive(bool(exe) and not self.ready and not installing and self.auth_state!="authenticated")
            device_login.set_sensitive(login.get_sensitive())
            service.set_subtitle("Connected" if self.ready else "Connecting…" if self.rpc else "Not connected")
            verify.set_sensitive(bool(exe) and not installing and self.auth_state!="checking" and not self.rpc)
            finish.set_label("Open Workbench" if self.ready else "Connect & open")
            finish.set_sensitive(self.workspace_selected and (self.ready or (self.auth_state=="authenticated" and self.rpc is None)))
            if finish_requested and self.ready and self.workspace_selected:wizard.close()
        def finish_setup():
            nonlocal finish_requested
            if not self.workspace_selected:return
            if self.ready:wizard.close()
            elif self.auth_state=="authenticated":
                finish_requested=True;self.connect_codex();update()
        def install_cli():
            nonlocal installing
            if installing or locate_codex():return
            installing=True;details.set_text("Installing tested Codex CLI "+TESTED_CODEX_VERSION+" into your user-local app-data directory…");update()
            def work():
                try:
                    CLI_PREFIX.mkdir(parents=True,exist_ok=True)
                    r=subprocess.run(["npm","install","--prefix",str(CLI_PREFIX),"--no-audit","--no-fund","@openai/codex@"+TESTED_CODEX_VERSION],capture_output=True,text=True,timeout=180)
                    message="Installation complete." if r.returncode==0 else "Installation failed. "+r.stderr[-1000:]
                except Exception as e:message=str(e)
                def done():
                    nonlocal installing
                    installing=False
                    if self.setup_window is wizard:details.set_text(message);update()
                    self.check_cli(connect_after=True);return False
                GLib.idle_add(done)
            threading.Thread(target=work,daemon=True).start()
        def login_cli(device=False):
            nonlocal login_polling
            exe=locate_codex()
            if not exe:return
            try:
                self.terminal([exe,"login"]+(["--device-auth"] if device else []),HOME)
                details.set_text("Complete sign-in in the terminal or browser. Workbench checks automatically.")
                if not login_polling:
                    login_polling=True;GLib.timeout_add_seconds(3,poll_login)
            except Exception as e:details.set_text(str(e))
        def poll_login():
            nonlocal login_polling
            if self.setup_window is not wizard or self.ready or self.auth_state=="authenticated":
                login_polling=False;return False
            if self.auth_state!="checking":self.check_cli(connect_after=True)
            return True
        self.setup_update=update
        update();wizard.present()
        if not self.ready and self.auth_state!="checking":self.check_cli(connect_after=True)

    def quit_client(self,*_):
        self.closing=True;self.cancel_pending();self.history.cancel();self.transport_generation+=1
        if self.palette:self.palette.close()
        self.find.shutdown()
        if self.a11y_css:Gtk.StyleContext.remove_provider_for_display(Gdk.Display.get_default(),self.a11y_css);self.a11y_css=None
        if self.motion_override:Gtk.Settings.get_default().reset_property("gtk-enable-animations");self.motion_override=False
        if self.settings_window:self.settings_window.close()
        if self.theme_signal:Adw.StyleManager.get_default().disconnect(self.theme_signal);self.theme_signal=0
        self.integrations.close()
        self.workflow.close()
        self.agents.close()
        if getattr(self,"worktree_window",None):self.worktree_window.close()
        if self.attachment_chooser:self.attachment_chooser.destroy();self.attachment_chooser=None
        for ident in list(self.questions):self.remove_questions(ident)
        if self.attention_signature is not None:self.clear_notice("workbench-attention")
        self.clear_notice("workbench-turn")
        if getattr(self,"git_poll",0):GLib.source_remove(self.git_poll);self.git_poll=0
        if getattr(self,"agent_poll",0):GLib.source_remove(self.agent_poll);self.agent_poll=0
        self.agent_inspector.close()
        self.file_explorer.stop_monitors();self.terminal_panel.close();self.git_inspector.repo_controls.close()
        if self.rpc:self.rpc.close()
        return False

class Application(Adw.Application):
    def __init__(self,smoke=False):
        super().__init__(application_id=APP_ID,flags=Gio.ApplicationFlags.NON_UNIQUE if smoke else Gio.ApplicationFlags.DEFAULT_FLAGS)
        self.smoke=smoke
    def do_activate(self):
        existing=next((w for w in self.get_windows() if isinstance(w,Workbench)),None)
        if existing:existing.present();return
        provider=Gtk.CssProvider();provider.load_from_data(CSS)
        Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(),provider,Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        window=Workbench(self);window.present()
        if not window.workspace_selected and not self.smoke:window.open_wizard()
        for name,show_requests in (("open-workbench",False),("show-requests",True)):
            action=Gio.SimpleAction.new(name,None)
            def open_window(*_,show=show_requests):
                active=next((w for w in self.get_windows() if isinstance(w,Workbench)),None)
                if not active:
                    self.activate();active=next((w for w in self.get_windows() if isinstance(w,Workbench)),None)
                if active:
                    active.present()
                    if show:active.open_requests()
            action.connect("activate",open_window);self.add_action(action)
        for name,callback in (
            ("toggle-workspaces",window.toggle_workspace_drawer),
            ("toggle-inspector",window.toggle_inspector_drawer),
            ("toggle-terminal",window.toggle_terminal_drawer),
            ("reference",window.open_reference),
            ("preferences",window.open_preferences),
            ("diagnostics",window.open_diagnostics),
            ("palette",window.open_palette),("find-conversation",window.find_conversation),
            ("focus-composer",window.focus_composer),("latest",window.jump_latest),
            ("cycle-focus",window.focus_cycle),("cycle-focus-back",lambda:window.focus_cycle(True)),
            ("zoom-in",lambda:window.adjust_text_scale(1)),("zoom-out",lambda:window.adjust_text_scale(-1)),
            ("zoom-reset",lambda:window.adjust_text_scale(0)),
        ):
            action=Gio.SimpleAction.new(name,None)
            action.connect("activate",lambda *_,cb=callback:cb())
            self.add_action(action)
        window.apply_shortcuts()
        for name,keys in (("cycle-focus",["F6"]),("cycle-focus-back",["<Shift>F6"]),("zoom-in",["<Control>plus","<Control>equal"]),("zoom-out",["<Control>minus"]),("zoom-reset",["<Control>0"])):
            self.set_accels_for_action("app."+name,keys)
        if self.smoke:
            window.open_wizard()
            GLib.timeout_add(1200,lambda:(print("GUI smoke PASS",flush=True),self.quit(),False)[2])

if __name__=="__main__":
    smoke="--smoke-test" in sys.argv
    app=Application(smoke)
    raise SystemExit(app.run([sys.argv[0]]))
