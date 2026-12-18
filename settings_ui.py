"""Native centralized preferences, local diagnostics and opt-in event tracing."""
import os
import platform
import shutil
import threading
import time
from pathlib import Path
from gi.repository import Adw,Gtk,GLib,Pango
import event_trace
from terminal_panel import Vte
from supervision import MAX_ROSTER
from preferences_model import (defaults,THEMES,SCROLLBACK,SHORTCUTS,resolve_model,TEXT_SCALES)
from qol_ui import accessible
from diagnostics_model import (probe_version,probe_auth,workspace_check,sample_resources,
                               summarize_resources,mib,gib,usage_text,support_report)


def shortcut_label(accel):
    ok,key,mods=Gtk.accelerator_parse(accel)
    return Gtk.accelerator_get_label(key,mods) if ok else accel


def version_of(module):
    try:return ".".join(str(getattr(module,"get_"+part+"_version")()) for part in ("major","minor","micro"))
    except (AttributeError,TypeError):return "Not installed"


class SettingsWindow(Adw.PreferencesWindow):
    def __init__(self,owner,version):
        super().__init__(title="Settings",transient_for=owner,default_width=690,default_height=650,
                         search_enabled=False,modal=False)
        self.owner=owner;self.version=version;self.closed=False;self.syncing=False
        self.timer=0;self.sampling=False;self.checking=False;self.probing=False
        self.check_epoch=0;self.sample_epoch=0;self.previous_sample=None;self.resources=None
        self.checks={"Codex CLI":"Not checked","Git":"Not checked","auth":"Not checked"}
        self.workspace_result={"selected":False,"git":"Not selected"};self.check_context=None;self.resource_context=None
        self.checked_stamp=None;self.probe_result="Not checked";self.probe_context=None
        self.runtime={"Python":platform.python_version(),"GTK":version_of(Gtk),"Libadwaita":version_of(Adw),"VTE":version_of(Vte) if Vte else "Not installed"}
        self.model_signature=None;self.pref_signature=None
        self.pages={}
        for name,title,icon in (("general","General","preferences-system-symbolic"),("shortcuts","Shortcuts","input-keyboard-symbolic"),("accessibility","Accessibility","preferences-desktop-accessibility-symbolic"),
                                ("diagnostics","Diagnostics","utilities-system-monitor-symbolic")):
            page=Adw.PreferencesPage(name=name,title=title,icon_name=icon)
            self.add(page);self.pages[name]=page
        self.build_general();self.build_shortcuts();self.build_accessibility();self.build_diagnostics()
        self.connect("close-request",self.close_window)
        self.connect("notify::visible-page-name",self.page_changed)
        self.connect("notify::visible",self.visibility_changed)
        self.sync_preferences();self.sync_layout();self.update_live()

    def group(self,page,title,description=None):
        g=Adw.PreferencesGroup(title=title)
        if description:g.set_description(description)
        self.pages[page].add(g);return g

    def row(self,group,title,subtitle=None):
        r=Adw.ActionRow(title=title)
        r.set_use_markup(False);r.set_subtitle_lines(3)
        if subtitle:r.set_subtitle(subtitle)
        group.add(r);return r

    def add_button(self,row,text,callback,tip=None):
        b=Gtk.Button(label=text,valign=Gtk.Align.CENTER);accessible(b,row.get_title()+": "+text)
        if tip:b.set_tooltip_text(tip)
        b.connect("clicked",callback);row.add_suffix(b);return b

    def dropdown(self,row,values,callback):
        d=Gtk.DropDown.new_from_strings(values);d.set_valign(Gtk.Align.CENTER)
        accessible(d,row.get_title());d.connect("notify::selected",callback);row.add_suffix(d);return d

    def switch(self,row,callback):
        s=Gtk.Switch(valign=Gtk.Align.CENTER);accessible(s,row.get_title());s.connect("notify::active",callback)
        row.add_suffix(s);row.set_activatable_widget(s);return s

    def spin(self,row,minimum,maximum,step,callback):
        s=Gtk.SpinButton.new_with_range(minimum,maximum,step)
        s.set_valign(Gtk.Align.CENTER);s.set_numeric(True);accessible(s,row.get_title())
        s.connect("value-changed",callback);row.add_suffix(s);return s

    def update_pref(self,patch):
        if self.syncing or self.closed:return
        if all(self.owner.preferences.get(k)==v for k,v in patch.items()):return
        if not self.owner.change_preferences(patch):self.sync_preferences(force=True)

    def build_general(self):
        app=self.group("general","Application")
        self.theme=self.dropdown(self.row(app,"Appearance","Follow the desktop theme or choose light/dark."),["Follow system","Light","Dark"],
                                 lambda d,*_:self.update_pref({"theme":THEMES[d.get_selected()]}))
        self.notifications=self.switch(self.row(app,"Desktop notifications","Background agent updates and pending requests; same setting as the header bell."),
                                       lambda s,*_:self.owner.notifications_btn.set_active(s.get_active()) if not self.syncing else None)
        self.auto_connect=self.switch(self.row(app,"Connect on startup","Use existing local CLI authentication. Turning this off does not disconnect an active session."),
                                      lambda s,*_:self.update_pref({"auto_connect":s.get_active()}))
        self.agent_limit=self.spin(self.row(app,"Concurrent agents",
            f"Allow 1–{MAX_ROSTER} agents in separate worktrees. Higher limits can increase usage. Lowering the limit leaves running agents alone."),
            1,MAX_ROSTER,1,lambda s:self.update_pref({"agent_limit":s.get_value_as_int()}))
        models=self.group("general","New conversation defaults","Existing sessions and unsent drafts retain their own next-turn selections.")
        self.model_row=self.row(models,"Model")
        self.model=self.dropdown(self.model_row,["Recommended"],self.model_changed)
        self.effort_row=self.row(models,"Reasoning effort")
        self.effort=self.dropdown(self.effort_row,["Recommended"],self.effort_changed)
        self.model_note=self.row(models,"Effective default","The authenticated model catalog is not loaded yet.")
        self.apply_default=self.add_button(self.model_note,"Use in composer",lambda *_:self.apply_current(),"Explicitly apply the new default to the current idle draft")
        self.row(models,"Initial permissions","Read-only · Never ask. Change sandbox and approvals for a particular conversation using the composer; no automatic permission elevation.")
        layout=self.group("general","Workspace layout","Drawer dimensions are preferred sizes; smaller windows clamp them automatically.")
        self.left_visible=self.switch(self.row(layout,"Workspace drawer"),lambda s,*_:self.owner.left_drawer.set_show_sidebar(s.get_active()) if not self.syncing else None)
        self.right_visible=self.switch(self.row(layout,"Inspector drawer"),lambda s,*_:self.owner.right_drawer.set_show_sidebar(s.get_active()) if not self.syncing else None)
        self.width_left=self.spin(self.row(layout,"Workspace width (px)"),245,720,5,lambda s:self.dimension("workspaces",s.get_value_as_int()))
        self.width_right=self.spin(self.row(layout,"Inspector width (px)"),300,850,5,lambda s:self.dimension("inspector",s.get_value_as_int()))
        self.height=self.spin(self.row(layout,"Terminal height (px)"),96,1200,10,lambda s:self.dimension("terminal",s.get_value_as_int()))
        self.add_button(self.row(layout,"Restore layout","Reset widths and visibility; keep shell and drafts running."),"Reset",lambda *_:self.confirm("Restore drawer layout?","The terminal will collapse, but its shell and all drafts remain intact.",self.owner.reset_layout))
        terminal=self.group("general","Integrated terminal")
        self.scrollback=self.dropdown(self.row(terminal,"Scrollback lines","Reducing the limit may discard older terminal output; shell is not restarted."),
                                      [f"{n:,}" for n in SCROLLBACK],lambda d,*_:self.update_pref({"scrollback":SCROLLBACK[d.get_selected()]}))
        resets=self.group("general","Preferences storage","Only non-secret preferences are stored locally.")
        self.storage_note=self.row(resets,"Preferences","Saved independently of Codex authentication, sessions and tasks.")
        self.add_button(self.storage_note,"Restore defaults",lambda *_:self.confirm("Restore application preferences?",
            "Reset theme, startup connection, agent limit, model defaults, scrollback, accessibility and shortcut assignments. Layout, notifications, sessions, tasks, Git and credentials remain unchanged.",
            lambda:self.reset_preferences()))

    def reset_preferences(self):
        self.owner.change_preferences({},reset=True);self.sync_preferences(force=True)

    def confirm(self,title,body,cb):
        if self.closed:return
        d=Adw.MessageDialog(transient_for=self,heading=title,body=body)
        d.add_response("cancel","Cancel");d.add_response("apply","Restore")
        d.set_close_response("cancel");d.set_default_response("cancel")
        d.connect("response",lambda _,resp:cb() if resp=="apply" and not self.closed else None)
        d.present()

    def dimension(self,key,value):
        if not self.syncing:self.owner.set_preferred_dimension(key,value)

    def model_changed(self,d,*_):
        if self.syncing:return
        index=d.get_selected()
        if index>=len(self.model_values):return
        mode,model_id=self.model_values[index];p=self.owner.preferences
        changes={"model_mode":mode,"model_id":model_id}
        if mode!="specific" or model_id!=p["model_id"]:
            if p["effort_mode"]=="specific":changes.update(effort_mode="recommended",effort_id="")
        self.update_pref(changes)

    def effort_changed(self,d,*_):
        if self.syncing:return
        index=d.get_selected()
        if index>=len(self.effort_values):return
        mode,ident=self.effort_values[index]
        self.update_pref({"effort_mode":mode,"effort_id":ident})

    def apply_current(self):
        if self.owner.busy or not self.owner.ready:return
        self.owner.apply_default_model()
        self.owner.save_draft()
        self.update_live()

    def sync_preferences(self,force=False):
        if self.closed or self.syncing:return
        p=self.owner.preferences
        signature=(p["agent_limit"],p["theme"],p["auto_connect"],p["scrollback"],p["model_mode"],p["model_id"],p["effort_mode"],p["effort_id"],tuple(p["shortcuts"].items()),tuple(p[k] for k in ("text_scale","terminal_scale","reduce_motion","strong_focus","follow_responses")),self.owner.preferences_error)
        model_sig=tuple((m["id"],m["label"],m["default"],m["default_effort"],tuple(e["id"] for e in m["efforts"])) for m in self.owner.models)
        if not force and signature==self.pref_signature and model_sig==self.model_signature:return
        self.pref_signature=signature;self.model_signature=model_sig;self.syncing=True
        try:
            self.theme.set_selected(THEMES.index(p["theme"]));self.auto_connect.set_active(p["auto_connect"])
            self.agent_limit.set_value(p["agent_limit"])
            self.scrollback.set_selected(SCROLLBACK.index(p["scrollback"]))
            self.text_scale.set_selected(TEXT_SCALES.index(p["text_scale"]))
            self.terminal_scale.set_selected(TEXT_SCALES.index(p["terminal_scale"]))
            self.reduce_motion.set_active(p["reduce_motion"]);self.strong_focus.set_active(p["strong_focus"])
            self.follow_responses.set_active(p["follow_responses"])
            self.model_values=[("recommended",""),("inherit","")]+[("specific",m["id"]) for m in self.owner.models]
            labels=["Recommended by catalog","Session / CLI default"]+[m["label"] for m in self.owner.models]
            if p["model_mode"]=="specific" and ("specific",p["model_id"]) not in self.model_values:
                self.model_values.append(("specific",p["model_id"]));labels.append("Saved model (unavailable)")
            if tuple(labels)!=getattr(self,"model_labels",None):
                self.model_labels=tuple(labels);self.model.set_model(Gtk.StringList.new(labels))
            self.model.set_selected(self.model_values.index((p["model_mode"],p["model_id"] if p["model_mode"]=="specific" else "")))
            selected=next((m for m in self.owner.models if m["id"]==p["model_id"]),None) if p["model_mode"]=="specific" else None
            self.effort_values=[("recommended",""),("inherit","")]
            labels=["Recommended","CLI default"]
            if selected:
                for e in selected["efforts"]:self.effort_values.append(("specific",e["id"]));labels.append(e["id"].capitalize())
            if p["effort_mode"]=="specific" and ("specific",p["effort_id"]) not in self.effort_values:
                self.effort_values.append(("specific",p["effort_id"]));labels.append("Saved effort (unavailable)")
            if tuple(labels)!=getattr(self,"effort_labels",None):
                self.effort_labels=tuple(labels);self.effort.set_model(Gtk.StringList.new(labels))
            self.effort.set_selected(self.effort_values.index((p["effort_mode"],p["effort_id"] if p["effort_mode"]=="specific" else "")))
            self.effort.set_sensitive(p["model_mode"]!="inherit")
            ident,effort,note=resolve_model(p,self.owner.models)
            title=next((m["label"] for m in self.owner.models if m["id"]==ident),"Session / CLI default")
            description=(title+(" · "+effort.capitalize() if effort else " · CLI reasoning default")) if self.owner.models else "Model catalog unavailable; saved choices retained."
            if note and self.owner.models:description+="\n"+note
            self.model_note.set_subtitle(description)
            self.storage_note.set_subtitle(self.owner.preferences_error or "Saved independently of Codex authentication, sessions and tasks.")
            for key,d in self.shortcuts.items():d.set_selected(SHORTCUTS[key][1].index(p["shortcuts"][key]))
        finally:self.syncing=False

    def sync_layout(self):
        if self.closed or self.syncing:return
        self.syncing=True
        try:
            self.notifications.set_active(self.owner.notifications_enabled)
            self.left_visible.set_active(self.owner.left_drawer.get_show_sidebar())
            self.right_visible.set_active(self.owner.right_drawer.get_show_sidebar())
            self.width_left.set_value(self.owner.side_widths["workspaces"])
            self.width_right.set_value(self.owner.side_widths["inspector"])
            self.height.set_value(self.owner.terminal_height)
        finally:self.syncing=False

    def build_shortcuts(self):
        g=self.group("shortcuts","Navigation shortcuts","Choose a supported alternate combination; changes take effect immediately.")
        self.shortcuts={}
        for key,(title,choices) in SHORTCUTS.items():
            r=self.row(g,title)
            def changed(d,*_,name=key):
                if self.syncing:return
                index=d.get_selected()
                if index>=len(SHORTCUTS[name][1]):return
                mapping=dict(self.owner.preferences["shortcuts"]);mapping[name]=SHORTCUTS[name][1][index]
                self.update_pref({"shortcuts":mapping})
            self.shortcuts[key]=self.dropdown(r,[shortcut_label(x) for x in choices],changed)
        self.add_button(self.row(g,"Restore shortcut defaults"),"Reset",lambda *_:self.update_pref({"shortcuts":defaults()["shortcuts"]}))
        fixed=self.group("shortcuts","Contextual shortcuts","These remain fixed to avoid accidental send or terminal editing conflicts.")
        for title,keys in (("Send / steer (composer focused)","Ctrl+Enter"),("Terminal copy / paste","Ctrl+Shift+C / Ctrl+Shift+V"),
                           ("Resize focused side drawer grip","Left / Right"),("Resize focused terminal grip","Up / Down"),("Cycle visible workspace regions","F6 / Shift+F6"),("Conversation zoom","Ctrl++ / Ctrl+- / Ctrl+0"),("Find (chat or composer focused)","Ctrl+F")):
            self.row(fixed,title,keys)

    def build_accessibility(self):
        text=self.group("accessibility","Reading and writing","Text size changes do not alter saved messages or drafts.")
        self.text_scale=self.dropdown(self.row(text,"Conversation and composer size"),[f"{n}%" for n in TEXT_SCALES],lambda d,*_:self.update_pref({"text_scale":TEXT_SCALES[d.get_selected()]}))
        self.terminal_scale=self.dropdown(self.row(text,"Terminal text size"),[f"{n}%" for n in TEXT_SCALES],lambda d,*_:self.update_pref({"terminal_scale":TEXT_SCALES[d.get_selected()]}))
        self.follow_responses=self.switch(self.row(text,"Auto-follow responses","Follow only near the bottom; searching or selecting text always pauses scrolling."),lambda s,*_:self.update_pref({"follow_responses":s.get_active()}))
        motion=self.group("accessibility","Focus and motion")
        self.reduce_motion=self.switch(self.row(motion,"Reduce motion","Disable application animations; desktop-wide settings are not changed."),lambda s,*_:self.update_pref({"reduce_motion":s.get_active()}))
        self.strong_focus=self.switch(self.row(motion,"Stronger keyboard focus","Show a thicker focus outline in addition to the system theme."),lambda s,*_:self.update_pref({"strong_focus":s.get_active()}))
        navigation=self.group("accessibility","Keyboard navigation")
        self.row(navigation,"Tab / Shift+Tab","Move between controls; Tab leaves the composer instead of inserting a tab.")
        self.row(navigation,"F6 / Shift+F6","Cycle between visible workspace drawer, conversation, composer, inspector and terminal.")
        self.row(navigation,"Quick actions","Open from the header or use the configurable shortcut. Search never executes CLI input.")

    def build_diagnostics(self):
        connection=self.group("diagnostics","Connection","Local CLI and transport checks; no model prompts, sign-in or configuration changes.")
        self.cli=self.row(connection,"Codex CLI","Not checked")
        self.auth=self.row(connection,"CLI login status","Not checked")
        self.rpc=self.row(connection,"App-server","Disconnected")
        self.transport=self.row(connection,"Transport requests","Unavailable")
        self.phase=self.row(connection,"Active supervision")
        self.probe=self.add_button(self.row(connection,"Read-only app-server probe","Uses one scoped thread/list request without displaying its results."),"Probe",self.probe_connection)
        self.probe_row=self.row(connection,"Probe result","Not checked")
        recovery=self.row(connection,"Connection recovery","Normal recheck/reconnect; no active agent is restarted or resent.")
        self.recover=self.add_button(recovery,"Reconnect",self.recover_connection)
        self.refresh=self.add_button(self.row(connection,"Refresh local checks","Reads CLI and Git versions, login status and selected workspace status."),"Refresh",lambda *_:self.refresh_checks())
        trace=self.group("diagnostics","Session trace",
            "Chat and Agents event and decision metadata can be sensitive. Recording continues across workspaces until you choose Stop or quit. Export saves private JSON locally. Clear removes only the in-memory trace.")
        self.trace_row=self.row(trace,"Event recording")
        self.trace_toggle=self.add_button(self.trace_row,"Start",self.toggle_trace)
        self.trace_export=self.add_button(self.trace_row,"Export",self.export_trace,"Save a snapshot in the Workbench data folder")
        self.trace_clear=self.add_button(self.trace_row,"Clear",self.clear_trace,"Stop recording and clear memory. Saved files are kept.")
        self.trace_result=Gtk.Label(selectable=True,wrap=True,wrap_mode=Pango.WrapMode.WORD_CHAR,xalign=0,visible=False)
        trace.add(self.trace_result)
        self.update_trace()
        workspace=self.group("diagnostics","Workspace")
        self.workspace=self.row(workspace,"Selected workspace","No workspace selected")
        self.host_access=self.row(workspace,"Host-account access","Not checked")
        self.git=self.row(workspace,"Git","Not checked")
        self.permissions=self.row(workspace,"Agent permissions","Next-turn posture")
        self.local_state=self.row(workspace,"Local state","Not checked")
        runtime=self.group("diagnostics","Runtime")
        self.row(runtime,"Workbench",self.version)
        for key,value in self.runtime.items():self.row(runtime,key,value)
        self.git_version=self.row(runtime,"Git version","Not checked")
        resources=self.group("diagnostics","Resources","Sampled locally every 2 seconds while this page is visible. CPU is per logical core and RSS sums may double-count shared pages.")
        self.ui_usage=self.row(resources,"Workbench process","Waiting for sample")
        self.rpc_usage=self.row(resources,"Codex process tree","Waiting for sample")
        self.host_memory=self.row(resources,"System memory","Waiting for sample")
        self.disk=self.row(resources,"Free space","Waiting for sample")
        self.tokens=self.row(resources,"Foreground thread usage","No token report received")
        self.agent_tokens=self.row(resources,"Active agent thread usage","No token report received")
        report=self.group("diagnostics","Support report","Copy a sanitized summary; no paths, branch names, accounts, message text, raw logs, environment, credentials or session IDs.")
        self.report=self.add_button(self.row(report,"Copy diagnostics"),"Copy",self.copy_report)

    def update_trace(self):
        trace=event_trace.current(self.owner)
        recording=trace is not None and trace.recording
        action="Stop" if recording else "Start" if trace is None else "Resume"
        if self.trace_toggle.get_label()!=action:
            self.trace_toggle.set_label(action)
            accessible(self.trace_toggle,action+" event recording")
        status="Off"
        if trace is not None:
            status=("Recording" if recording else "Stopped")+f" · {trace.count:,} recorded"
            if trace.dropped:
                status+=f" · {trace.dropped:,} dropped. Clear to start a fresh trace."
        self.trace_row.set_subtitle(status)
        self.trace_export.set_sensitive(trace is not None and trace.count>0)
        self.trace_clear.set_sensitive(trace is not None)

    def toggle_trace(self,*_):
        if self.closed:return
        trace=event_trace.current(self.owner)
        if trace is not None and trace.recording:event_trace.stop(self.owner)
        else:event_trace.start(self.owner)
        self.update_trace()

    def clear_trace(self,*_):
        if self.closed:return
        event_trace.clear(self.owner)
        self.update_trace()

    def export_trace(self,*_):
        if self.closed:return
        trace=event_trace.current(self.owner)
        if trace is None or not trace.count:return
        try:message="Saved private trace in "+str(event_trace.export(self.owner))
        except (OSError,ValueError):message="Could not save the trace. Check the Workbench data folder and try again."
        self.trace_result.set_text(message)
        self.trace_result.set_visible(True)
        if self.is_active() and hasattr(self.trace_result,"announce"):
            self.trace_result.announce(message,Gtk.AccessibleAnnouncementPriority.LOW)

    def open(self,name):
        self.set_visible_page_name(name)
        self.present()
        self.visibility_changed()

    def page_active(self):
        return not self.closed and self.get_visible() and self.get_visible_page_name()=="diagnostics"

    def visibility_changed(self,*_):
        if self.closed:return
        if self.page_active():self.page_changed()
        else:self.stop_sampling()

    def page_changed(self,*_):
        if not self.page_active():
            self.stop_sampling();return
        self.update_live()
        context=self.context()
        if not self.checking and (self.check_context!=context or self.checked_stamp is None):self.refresh_checks()
        if not self.timer:
            self.previous_sample=None;self.resource_context=None
            self.sample_tick()
            self.timer=GLib.timeout_add_seconds(2,self.sample_tick)

    def context(self):
        return (str(Path(self.owner.project).resolve()) if self.owner.workspace_selected else None,
                self.owner.executable,self.owner.transport_generation)

    def refresh_checks(self):
        if self.closed or self.checking:return
        context=self.context();self.check_epoch+=1;epoch=self.check_epoch
        self.checking=True;self.refresh.set_sensitive(False);self.cli.set_subtitle("Checking…")
        workspace,executable,_=context
        def worker():
            checks={"Codex CLI":probe_version(executable),"Git":probe_version(shutil.which("git")),"auth":probe_auth(executable)}
            info=workspace_check(workspace)
            def done():
                if self.closed or epoch!=self.check_epoch:return False
                self.checking=False;self.refresh.set_sensitive(True)
                if self.context()==context:
                    self.check_context=context;self.checks=checks;self.workspace_result=info;self.checked_stamp=time.monotonic()
                elif self.page_active():
                    self.refresh_checks();return False
                self.update_live()
                return False
            GLib.idle_add(done)
        threading.Thread(target=worker,daemon=True).start()

    def stop_sampling(self):
        if self.timer:GLib.source_remove(self.timer);self.timer=0
        self.sample_epoch+=1
        self.sampling=False;self.previous_sample=None

    def sample_tick(self):
        if not self.page_active():
            self.timer=0;return False
        if self.sampling:return True
        self.sampling=True;epoch=self.sample_epoch;context=self.context()
        proc=getattr(self.owner.rpc,"proc",None)
        pid=proc.pid if proc and proc.poll() is None else None
        data_dir=self.owner.preferences_store.path.parent
        scope=(context,pid)
        prior=self.previous_sample if self.resource_context==scope else None
        def worker():
            try:current=sample_resources(os.getpid(),pid,context[0],data_dir)
            except Exception:current=None
            def done():
                if self.closed or epoch!=self.sample_epoch:return False
                self.sampling=False
                if self.page_active() and self.context()==context and current is not None:
                    self.previous_sample=current;self.resource_context=scope
                    self.resources=summarize_resources(prior,current);self.update_live()
                return False
            GLib.idle_add(done)
        threading.Thread(target=worker,daemon=True).start()
        return True

    def connection_snapshot(self):
        o=self.owner
        health=getattr(o.rpc,"health",None)
        stats=health.snapshot() if health else o.last_transport_health
        return dict(state="Connected" if o.ready else "Connecting" if o.rpc else "Disconnected",
                    phase=o.session.phase,active_agents=len(o.agents.active),
                    pending=len(o.pending)+len(o.agents.pending),stats=stats)

    def probe_connection(self,*_):
        o=self.owner
        if self.probing or self.closed or not o.ready or not o.rpc or not o.workspace_selected:return
        # Do not request model inference or inspect the returned session contents.
        self.probing=True;self.probe_result="Checking…";self.update_live()
        generation=o.transport_generation;context=self.context();self.probe_context=context;start=time.monotonic()
        def done(result):
            if self.closed:return
            self.probing=False
            if generation!=o.transport_generation or context!=self.context():self.probe_result="Connection changed; recheck"
            elif not isinstance(result.get("data"),list):self.probe_result="Unverified response"
            else:self.probe_result=f"Responded in {round((time.monotonic()-start)*1000)} ms"
            self.update_live()
        def failed(kind):
            if self.closed:return
            self.probing=False;self.probe_result="No verified response ("+kind+")";self.update_live()
        o.request("thread/list",{"cwd":context[0],"limit":1,"archived":False},done,failed)

    def recover_connection(self,*_):
        o=self.owner
        if o.agents.blocking and o.ready:
            o.open_agents();self.close();return
        if o.ready:
            if o.session.phase=="uncertain" and o.session.operation is None:o.recover_session()
        elif o.rpc is None and o.auth_state!="checking":o.recover_clicked()

    def update_live(self):
        if self.closed:return
        self.sync_preferences()
        self.apply_default.set_sensitive(self.owner.ready and self.owner.workspace_selected and not self.owner.busy and bool(self.owner.models))
        if not self.page_active():return
        self.update_trace()
        o=self.owner;context=self.context();current=self.check_context==context
        if not current and not self.checking:self.refresh_checks()
        checked=self.checks if current else {}
        self.cli.set_subtitle(("Checking…" if self.checking else checked.get("Codex CLI","Not checked"))+("\n"+str(o.executable) if o.executable else ""))
        self.auth.set_subtitle(("Checking…" if self.checking else checked.get("auth","Not checked"))+" · app state: "+o.auth_state.replace("_"," "))
        c=self.connection_snapshot();stats=c["stats"]
        self.rpc.set_subtitle(c["state"]+" · "+str(c["pending"])+" pending RPC request(s)")
        if stats:
            last=stats.get("last_latency_ms")
            self.transport.set_subtitle(("Current transport" if o.rpc else "Last transport")+
                f" · {stats['sent']} sent / {stats['ok']} OK · {stats['errors']+stats['delivery_errors']} error(s) · {stats['timeouts']} timeout(s)"+
                (f" · last reply {last} ms" if last is not None else ""))
        else:self.transport.set_subtitle("No transport measurements")
        self.phase.set_subtitle(f"Foreground: {c['phase']} · {c['active_agents']} active agent(s) · {len(o.approvals)+len(o.questions)+sum(len(j.requests) for j in o.agents.jobs.values())} pending human request(s)")
        if self.probing and not o.ready:self.probing=False;self.probe_result="Connection lost; recheck"
        self.probe.set_sensitive(bool(o.ready and o.rpc and o.workspace_selected and not self.probing))
        self.probe_row.set_subtitle(self.probe_result if self.probe_context==context or self.probe_context is None else "Context changed; recheck")
        self.recover.set_label("Open Agents" if o.agents.blocking and o.ready else "Recheck session" if o.ready else "Reconnect")
        self.recover.set_sensitive(bool((o.ready and (o.agents.blocking or (o.session.phase=="uncertain" and o.session.operation is None))) or (not o.ready and not o.rpc and o.auth_state!="checking")))
        self.workspace.set_subtitle(context[0] or "No workspace selected")
        errors=[name for name,failed in (("layout",o.layout_state_error),("workspaces",o.workspace_state_error),("preferences",bool(o.preferences_error))) if failed]
        self.local_state.set_subtitle("Existing state preserved; check "+", ".join(errors) if errors else "Private local state · no known errors")
        info=self.workspace_result if current else {}
        self.host_access.set_subtitle(("Read "+("yes" if info["readable"] else "no")+" · write "+("yes" if info["writable"] else "no")+" (OS access check only; no write attempted)") if info.get("available") else "Not checked or unavailable")
        git=info.get("git","Not checked")
        if info.get("dirty") is not None:git+=" · "+str(info["dirty"])+" changed paths"+(" (partial)" if info.get("partial") else "")
        if info.get("branch"):git+="\n"+info["branch"]
        self.git.set_subtitle(git)
        self.permissions.set_subtitle(o.mode.get_text()+" · "+("current turn" if o.session.busy else "next turn"))
        self.git_version.set_subtitle(checked.get("Git","Not checked"))
        r=self.resources if self.resource_context and self.resource_context[0]==context else None
        self.ui_usage.set_subtitle(usage_text(r["ui"]) if r else "Waiting for sample")
        self.rpc_usage.set_subtitle(usage_text(r["rpc"])+f" · {r['rpc']['count']} process(es)" if r and r["rpc"]["count"] else "Unavailable / waiting")
        self.host_memory.set_subtitle(gib(r["available"])+" available of "+gib(r["total"]) if r else "Waiting for sample")
        self.disk.set_subtitle("Workspace: "+gib(r["workspace_free"])+" · app data: "+gib(r["data_free"]) if r else "Waiting for sample")
        usage=o.foreground_usage
        self.tokens.set_subtitle(f"{usage['totalTokens']:,} total reported thread tokens"+(f" · {usage['outputTokens']:,} output" if "outputTokens" in usage else "") if usage else "No token report received")
        known=[j.tokens for j in o.agents.active if j.tokens is not None]
        self.agent_tokens.set_subtitle(f"{sum(known):,} reported tokens · {len(known)}/{len(o.agents.active)} active threads" if known else "No token report received")

    def report_text(self):
        context=self.context()
        return support_report(self.version,self.runtime,self.checks if self.check_context==context else {},
                              self.workspace_result if self.check_context==context else {"selected":bool(context[0])},
                              self.connection_snapshot(),self.resources if self.resource_context and self.resource_context[0]==context else None,
                              self.owner.foreground_usage)

    def copy_report(self,*_):
        self.get_clipboard().set(self.report_text())
        self.owner.set_status("Sanitized diagnostics copied")

    def close_window(self,*_):
        if self.closed:return False
        self.closed=True;self.check_epoch+=1;self.stop_sampling()
        if self.owner.settings_window is self:self.owner.settings_window=None
        return False
