"""Compact native MCP and skill inspector. All mutations are explicit."""
import subprocess
import threading
from pathlib import Path
import gi
gi.require_version("Gtk","4.0")
gi.require_version("Adw","1")
from gi.repository import Gtk,Adw,Gio,GLib,Pango
from inspector_views import column,row,label,action,scrolled,clear_list
from integrations_model import (config_view,write_params,runtime_servers,skills_view,valid_name,
    validate_url,command_args,command_value,environment_names,ENV,MAX_SERVERS,MAX_SELECTED_SKILLS)

STATUS={"notStarted":"Not started","starting":"Starting","ready":"Ready","connected":"Connected",
        "authenticationRequired":"Sign-in required","failed":"Failed","cancelled":"Cancelled",
        "disabled":"Disabled","unknown":"Unverified"}
AUTH={"unknown":"Auth unverified","unsupported":"Auth unsupported","notLoggedIn":"Not signed in",
      "bearerToken":"Bearer token reported","oAuth":"OAuth signed in"}

def compact(text="",dim=False):
    w=label(text,dim);w.set_ellipsize(Pango.EllipsizeMode.END);w.set_hexpand(True);w.set_max_width_chars(32);return w

def wrapped(text="",dim=False):
    w=label(text,dim,True);w.set_wrap_mode(Pango.WrapMode.WORD_CHAR);w.set_xalign(0);return w

def text_button(title,tip,callback):
    w=Gtk.Button(label=title);w.add_css_class("flat");w.set_tooltip_text(tip);w.connect("clicked",callback);return w

class IntegrationsPanel(Gtk.Box):
    def __init__(self,owner):
        super().__init__(orientation=Gtk.Orientation.VERTICAL,spacing=7)
        self.owner=owner;self.workspace_scope=None;self.runtime_scope=None
        self.config=None;self.skills=();self.skills_loaded=False;self.skill_errors=0
        self.runtime={};self.startup={};self.runtime_loaded=False;self.runtime_limited=False
        self.config_token=None;self.skill_token=None;self.operation=None;self.oauth=None;self.early_oauth=None
        self.closed=False;self.dialog=None;self.mcp_key=None;self.skill_key=None
        self.stack=Gtk.Stack(vexpand=True);self.stack.set_hhomogeneous(False);self.stack.set_vhomogeneous(False)
        switch=Gtk.StackSwitcher(stack=self.stack);switch.add_css_class("agent-subtabs");switch.set_halign(Gtk.Align.CENTER)
        self.append(switch);self.append(self.stack)
        self.build_mcp();self.build_skills()
        self.stack.set_visible_child_name("mcp")
        self.stack.connect("notify::visible-child-name",lambda *_:self.on_visible())

    @property
    def blocking(self):return self.operation is not None

    def scope(self):
        return (str(self.owner.project),self.owner.transport_generation)

    def thread_scope(self):return (*self.scope(),self.owner.thread_id)

    def connected(self):
        return bool(not self.closed and not self.owner.closing and self.owner.workspace_selected and self.owner.ready and self.owner.rpc)

    def visible(self):
        return self.owner.tabs.get_visible_child_name()=="integrations" and self.owner.right_drawer.get_show_sidebar()

    def idle(self):
        git=getattr(self.owner,"git_inspector",None)
        return bool(self.connected() and not self.owner.session.busy and self.owner.pending_steer is None
                    and not (git and git.operation) and not self.blocking)

    def build_mcp(self):
        page=column(6);toolbar=row(3)
        self.mcp_refresh=action("view-refresh-symbolic","Refresh configured MCP servers (does not start discovery)",lambda *_:self.refresh_config())
        self.mcp_add=action("list-add-symbolic","Add MCP server to user configuration",lambda *_:self.open_editor())
        self.mcp_discover=text_button("Discover","Explicitly discover tools, resources and authentication status",lambda *_:self.confirm_discovery())
        toolbar.append(self.mcp_refresh);toolbar.append(self.mcp_add);toolbar.append(self.mcp_discover)
        toolbar.append(Gtk.Box(hexpand=True))
        menu=Gtk.MenuButton(icon_name="view-more-symbolic",has_frame=False,tooltip_text="MCP server and runtime actions")
        pop=Gtk.Popover();actions=column(3);actions.set_margin_top(6);actions.set_margin_bottom(6);actions.set_margin_start(6);actions.set_margin_end(6)
        self.mcp_edit=text_button("Edit server","Edit connection fields without exposing existing secret values",lambda *_:(pop.popdown(),self.open_editor(self.selected_config())))
        self.mcp_toggle=text_button("Enable / disable","Change an editable server's enabled setting",lambda *_:(pop.popdown(),self.toggle_server()))
        self.mcp_remove=text_button("Remove server","Remove only this server from user configuration",lambda *_:(pop.popdown(),self.remove_server()))
        self.mcp_reload=text_button("Reload runtime","Explicitly reload MCP configuration for the app-server",lambda *_:(pop.popdown(),self.confirm_reload()))
        self.mcp_login=text_button("Sign in (OAuth)","Begin explicit OAuth login for selected HTTP server",lambda *_:(pop.popdown(),self.confirm_oauth()))
        self.mcp_logout=text_button("Sign out","Sign out selected user-configured HTTP server with official CLI",lambda *_:(pop.popdown(),self.confirm_logout()))
        for b in (self.mcp_edit,self.mcp_toggle,self.mcp_remove,self.mcp_reload,self.mcp_login,self.mcp_logout):
            b.set_halign(Gtk.Align.FILL);actions.append(b)
        pop.set_child(actions);menu.set_popover(pop);toolbar.append(menu);page.append(toolbar)
        self.mcp_search=Gtk.SearchEntry(placeholder_text="Search MCP servers")
        self.mcp_search.connect("search-changed",lambda *_:self.render_mcp());page.append(self.mcp_search)
        self.mcp_status=wrapped("Open to load configured servers.",True);page.append(self.mcp_status)
        self.oauth_bar=row(4)
        self.open_auth=text_button("Open sign-in","Open the authorization page in your default browser",lambda *_:self.open_authorization())
        self.close_auth=text_button("Dismiss","Dismiss local tracking; this does not revoke an OAuth attempt",lambda *_:self.dismiss_oauth())
        self.oauth_bar.append(self.open_auth);self.oauth_bar.append(self.close_auth);self.oauth_bar.set_visible(False);page.append(self.oauth_bar)
        self.mcp_list=Gtk.ListBox(selection_mode=Gtk.SelectionMode.SINGLE);self.mcp_list.add_css_class("boxed-list")
        self.mcp_list.connect("row-selected",self.mcp_selected);page.append(scrolled(self.mcp_list))
        self.mcp_detail=Gtk.Expander(label="Server details");self.mcp_detail.set_expanded(True)
        details=column(4);self.mcp_details=wrapped("",True);details.append(self.mcp_details)
        self.tool_box=column(3);tools=scrolled(self.tool_box,False,Gtk.PolicyType.NEVER)
        tools.set_min_content_height(75);tools.set_max_content_height(190);tools.set_propagate_natural_height(True)
        details.append(tools);self.mcp_detail.set_child(details);self.mcp_detail.set_visible(False);page.append(self.mcp_detail)
        self.stack.add_titled(page,"mcp","MCP")

    def build_skills(self):
        page=column(6);toolbar=row(4)
        self.skill_refresh=action("view-refresh-symbolic","Rescan skills for selected workspace",lambda *_:self.refresh_skills(force=True))
        self.skill_attach=text_button("Use skill","Add selected enabled skill to the composer",lambda *_:self.attach_selected())
        self.skill_toggle=text_button("Enable / disable","Change the selected user or repository skill setting",lambda *_:self.toggle_skill())
        toolbar.append(self.skill_refresh);toolbar.append(self.skill_attach);toolbar.append(Gtk.Box(hexpand=True));toolbar.append(self.skill_toggle)
        page.append(toolbar)
        self.skill_search=Gtk.SearchEntry(placeholder_text="Search available skills");self.skill_search.connect("search-changed",lambda *_:self.render_skills());page.append(self.skill_search)
        self.skill_status=wrapped("Open to discover workspace skills.",True);page.append(self.skill_status)
        self.skill_list=Gtk.ListBox(selection_mode=Gtk.SelectionMode.SINGLE);self.skill_list.add_css_class("boxed-list");self.skill_list.connect("row-selected",self.skill_selected);page.append(scrolled(self.skill_list))
        self.skill_detail=Gtk.Expander(label="Skill details");self.skill_detail.set_expanded(True)
        detail=column(5);self.skill_description=wrapped("",True);detail.append(self.skill_description)
        self.skill_open=text_button("Open skill folder","Open the selected local skill directory in the file manager",lambda *_:self.open_skill_folder())
        self.skill_open.set_halign(Gtk.Align.START);detail.append(self.skill_open)
        box=scrolled(detail,False,Gtk.PolicyType.NEVER);box.set_max_content_height(210);box.set_min_content_height(60);box.set_propagate_natural_height(True)
        self.skill_detail.set_child(box);self.skill_detail.set_visible(False);page.append(self.skill_detail)
        self.stack.add_titled(page,"skills","Skills")

    def context_changed(self):
        scope=self.scope();thread=self.thread_scope()
        if scope!=self.workspace_scope:
            self.workspace_scope=scope;self.config=None;self.skills=();self.skills_loaded=False
            self.config_token=None;self.skill_token=None;self.skill_errors=0
            self.mcp_key=None;self.skill_key=None
            self.mcp_status.set_text("Refresh configuration for this workspace." if self.connected() else "Connect Codex to manage integrations.")
            self.skill_status.set_text("Refresh skills for this workspace.")
            self.render_mcp();self.render_skills()
        if thread!=self.runtime_scope:
            self.runtime_scope=thread;self.runtime={};self.startup={};self.runtime_loaded=False;self.runtime_limited=False
            self.oauth=None;self.early_oauth=None;self.oauth_bar.set_visible(False)
            self.render_mcp()
        if self.connected() and self.owner.selected_skills and not self.skills_loaded:self.refresh_skills()
        if self.visible():self.on_visible()
        self.update_actions()

    def on_visible(self):
        if not self.connected():
            self.update_actions();return
        if self.workspace_scope!=self.scope() or self.runtime_scope!=self.thread_scope():
            self.context_changed();return
        if not self.visible():return
        if self.stack.get_visible_child_name()=="mcp" and self.config is None and not self.config_token and not self.blocking:self.refresh_config()
        if self.stack.get_visible_child_name()=="skills" and not self.skills_loaded and not self.skill_token:self.refresh_skills()
        self.update_actions()

    def disconnected(self):
        self.operation=None;self.config_token=None;self.skill_token=None
        self.config=None;self.skills=();self.skills_loaded=False;self.runtime={};self.startup={};self.runtime_loaded=False
        self.oauth=None;self.early_oauth=None;self.oauth_bar.set_visible(False)
        self.mcp_status.set_text("Disconnected · configuration and status unverified.")
        self.skill_status.set_text("Disconnected · refresh skills after reconnect.")
        self.render_mcp();self.render_skills();self.update_actions()

    def refresh_config(self):
        if not self.connected() or self.config_token:return
        scope=self.scope();token=object();self.config_token=token
        self.mcp_status.set_text("Reading effective configuration…");self.update_actions()
        def current():return self.config_token is token and self.scope()==scope and self.connected()
        def failed(_):
            if current():
                self.config_token=None;self.config=None;self.mcp_status.set_text("Could not verify configuration. Refresh before editing.")
                self.render_mcp();self.update_actions()
        def done(result):
            if not current():return
            view=config_view(result)
            if self.config and self.config.version!=view.version:self.runtime={};self.runtime_loaded=False;self.startup={}
            self.config_token=None;self.config=view
            msg=f"{len(view.servers)} configured · user settings" if view.file else f"{len(view.servers)} configured · read-only"
            if view.limited:msg+=" · list truncated"
            if self.runtime_loaded:msg+=" · runtime inventory loaded"
            self.mcp_status.set_text(msg);self.render_mcp();self.update_actions()
        self.owner.request("config/read",{"cwd":scope[0],"includeLayers":True},done,failed)

    def refresh_skills(self,force=False):
        if not self.connected() or self.skill_token:return
        scope=self.scope();token=object();self.skill_token=token
        self.skill_status.set_text("Discovering skills…");self.update_actions()
        def current():return self.skill_token is token and self.scope()==scope and self.connected()
        def failed(_):
            if current():
                self.skill_token=None;self.skills_loaded=False;self.skill_status.set_text("Skill discovery unavailable. Refresh before using selected skills.")
                self.render_skills();self.owner.update_controls()
        def done(result):
            if not current():return
            skills,errors,limited=skills_view(result,scope[0])
            self.skill_token=None;self.skills=skills;self.skills_loaded=True;self.skill_errors=errors
            msg=f"{len(skills)} skills · {sum(s.enabled for s in skills)} enabled"
            if errors:msg+=f" · {errors} discovery error(s)"
            if limited:msg+=" · truncated"
            self.skill_status.set_text(msg);self.render_skills();self.owner.update_controls()
        self.owner.request("skills/list",{"cwds":[scope[0]],"forceReload":bool(force)},done,failed)

    def validated_skills(self,refs):
        if not refs:return ()
        if not self.connected() or self.workspace_scope!=self.scope() or not self.skills_loaded or self.skill_token:
            raise ValueError("Refresh Integrations → Skills before sending the selected skills.")
        enabled={s.ref for s in self.skills if s.enabled}
        if any(ref not in enabled for ref in refs):raise ValueError("A selected skill is disabled or unavailable. Remove it or refresh and enable it.")
        return refs

    def render_mcp(self):
        previous=self.mcp_key
        clear_list(self.mcp_list)
        query=self.mcp_search.get_text().strip().casefold()
        entries=[];used=set()
        if self.config:
            for cfg in self.config.servers:
                matching=[r for r in self.runtime.values() if r.name==cfg.name and not r.plugin and
                          (not cfg.environment or not r.environment or cfg.environment==r.environment)]
                rt=matching[0] if self.owner.thread_id and len(matching)==1 else None
                if rt:used.add(rt.key)
                entries.append((("config",cfg.name),cfg,rt))
        for key,rt in self.runtime.items():
            if key not in used:entries.append((("runtime",*key),None,rt))
        selected=None
        for key,cfg,rt in entries:
            name=cfg.name if cfg else rt.name
            origin=cfg.origin if cfg else rt.origin
            if query and query not in (name+" "+origin+" "+(cfg.kind if cfg else "")).casefold():continue
            r=Gtk.ListBoxRow();r.entry=(key,cfg,rt)
            h=row(5);h.set_margin_top(5);h.set_margin_bottom(5);h.set_margin_start(7);h.set_margin_end(7)
            name_label=compact(name if cfg else name+" · runtime");h.append(name_label)
            state=self.server_state(cfg,rt);status=compact(state,True);status.set_hexpand(False);status.set_max_width_chars(20);h.append(status)
            r.set_tooltip_text(name+" · "+state+(" · "+origin if origin else ""));r.set_child(h);self.mcp_list.append(r)
            if key==previous:selected=r
        if selected:self.mcp_list.select_row(selected)
        else:self.mcp_selected(None,None)

    def server_state(self,cfg,rt):
        if cfg and not cfg.enabled:return "Disabled"
        if rt:
            state=self.startup.get((rt.name,rt.environment),rt.state)
            return STATUS.get(state,"Unverified")
        if cfg and (cfg.name,cfg.environment) in self.startup:return STATUS.get(self.startup[(cfg.name,cfg.environment)],"Unverified")
        return "Enabled · unverified" if cfg else "Unverified"

    def mcp_selected(self,_list,selected):
        if not selected:
            self.mcp_key=None;self.mcp_detail.set_visible(False);clear_list(self.tool_box)
        else:
            self.mcp_key,cfg,rt=selected.entry
            self.mcp_detail.set_visible(True)
            lines=[]
            if cfg:
                lines.extend((cfg.kind+" · "+cfg.scope+(" · editable" if cfg.editable else " · read-only"),cfg.origin))
                if cfg.auth_hint:lines.append(cfg.auth_hint)
                if cfg.kind=="stdio":lines.append("Executable, arguments and environment values hidden. Review local configuration before enabling.")
            if rt:
                if rt.plugin:lines.append("Plugin: "+rt.plugin)
                if rt.environment:lines.append("Environment: "+rt.environment)
                lines.append(AUTH.get(rt.auth,"Auth unverified"))
                lines.append(f"{len(rt.tools)} tool(s) · {rt.resources} resource(s) · {rt.templates} template(s)")
                if rt.failed:lines.append("Tool discovery failed; no server error text retained.")
                if rt.limited:lines.append("Tool list truncated.")
            else:lines.append("Discover to inspect available tools and reported authentication.")
            self.mcp_details.set_text("\n".join(x for x in lines if x))
            clear_list(self.tool_box)
            if rt:
                for name,desc in rt.tools:
                    item=compact(name);item.set_tooltip_text(desc or name);self.tool_box.append(item)
        self.update_actions()

    def selected_mcp(self):
        r=self.mcp_list.get_selected_row()
        return r.entry if r else (None,None,None)

    def selected_config(self):return self.selected_mcp()[1]

    def render_skills(self):
        previous=self.skill_key;clear_list(self.skill_list)
        query=self.skill_search.get_text().strip().casefold();selected=None
        for skill in self.skills:
            if query and query not in (skill.title+" "+skill.ref.name+" "+skill.description+" "+skill.scope).casefold():continue
            r=Gtk.ListBoxRow();r.skill=skill
            h=row(5);h.set_margin_top(5);h.set_margin_bottom(5);h.set_margin_start(7);h.set_margin_end(7)
            title=compact(skill.title);h.append(title)
            state=compact(skill.scope.capitalize() if skill.enabled else "Disabled",True);state.set_hexpand(False);state.set_max_width_chars(13);h.append(state)
            r.set_tooltip_text(skill.description or skill.ref.name);r.set_child(h);self.skill_list.append(r)
            if skill.ref==previous:selected=r
        if selected:self.skill_list.select_row(selected)
        else:self.skill_selected(None,None)

    def skill_selected(self,_list,selected):
        self.skill_key=selected.skill.ref if selected else None
        self.skill_detail.set_visible(bool(selected))
        if selected:
            s=selected.skill
            lines=[s.description,s.ref.name+" · "+s.scope,("Plugin: "+s.plugin) if s.plugin else "",
                   ("Dependencies: "+", ".join(s.dependencies)) if s.dependencies else ""]
            self.skill_description.set_text("\n\n".join(x for x in lines if x));self.skill_open.set_tooltip_text(s.ref.path)
        self.update_actions()

    def selected_skill(self):
        selected=self.skill_list.get_selected_row()
        return selected.skill if selected else None

    def update_actions(self):
        if not hasattr(self,"skill_toggle"):return
        idle=self.idle();connected=self.connected()
        cfg=self.selected_config();_,_,rt=self.selected_mcp()
        editable=bool(idle and self.config and not self.config_token and cfg and cfg.editable)
        self.mcp_refresh.set_sensitive(connected and not self.config_token and not self.blocking)
        self.mcp_add.set_sensitive(bool(idle and self.config and self.config.file and not self.config_token))
        self.mcp_discover.set_sensitive(idle)
        self.mcp_edit.set_sensitive(editable and cfg.kind in ("HTTP","stdio") if cfg else False)
        self.mcp_remove.set_sensitive(editable);self.mcp_toggle.set_sensitive(editable)
        self.mcp_toggle.set_label("Disable server" if cfg and cfg.enabled else "Enable server")
        self.mcp_reload.set_sensitive(idle)
        self.mcp_login.set_sensitive(bool(idle and self.owner.thread_id and not self.oauth and cfg and cfg.enabled and cfg.kind=="HTTP" and valid_name(cfg.name)))
        self.mcp_login.set_tooltip_text("Sign in to the selected conversation’s HTTP server" if self.owner.thread_id else "Create or select a conversation first so OAuth targets the exact runtime.")
        self.mcp_logout.set_sensitive(bool(idle and cfg and cfg.editable and cfg.kind=="HTTP" and self.owner.executable))
        self.open_auth.set_sensitive(bool(self.oauth and self.oauth.get("url")))
        s=self.selected_skill()
        self.skill_refresh.set_sensitive(connected and not self.skill_token and not self.blocking)
        self.skill_attach.set_sensitive(bool(connected and not self.blocking and self.skills_loaded and not self.skill_token and s and s.enabled
                                            and self.owner.can_edit_attachments() and s.ref not in self.owner.selected_skills and len(self.owner.selected_skills)<MAX_SELECTED_SKILLS))
        self.skill_toggle.set_sensitive(bool(idle and self.skills_loaded and not self.skill_token and s and s.scope in ("user","repo") and not s.plugin))
        self.skill_toggle.set_label("Disable" if s and s.enabled else "Enable")
        self.skill_open.set_sensitive(bool(s))

    def confirm(self,title,body,action_title,callback,destructive=False):
        if self.dialog:return
        scope=self.scope()
        d=Adw.MessageDialog(transient_for=self.owner,modal=True,heading=title,body=body)
        self.dialog=d;d.add_response("cancel","Cancel");d.add_response("apply",action_title)
        d.set_default_response("cancel");d.set_close_response("cancel")
        if destructive:d.set_response_appearance("apply",Adw.ResponseAppearance.DESTRUCTIVE)
        def done(_dialog,response):
            self.dialog=None
            if response=="apply" and self.idle() and self.scope()==scope:callback()
        d.connect("response",done);d.present()

    def open_editor(self,cfg=None):
        view=self.config
        if not self.idle() or self.dialog or not view or not view.file or self.config_token or (cfg and not cfg.editable):return
        scope=self.scope();d=Adw.MessageDialog(transient_for=self.owner,modal=True,heading="Edit MCP server" if cfg else "Add MCP server",
            body="Existing credentials and arguments are not displayed. Only explicitly changed fields are written." if cfg else
                 "New servers are saved disabled. Enabling or discovering a server may run local code or connect to a remote service outside Codex's workspace sandbox.")
        self.dialog=d
        form=column(7)
        name=Gtk.Entry(placeholder_text="Server name",text=cfg.name if cfg else "",editable=not bool(cfg))
        form.append(name)
        mode=Gtk.DropDown.new_from_strings(["Streamable HTTP","Local stdio"])
        mode.set_selected(1 if cfg and cfg.kind=="stdio" else 0);mode.set_sensitive(not bool(cfg));form.append(mode)
        endpoint=Gtk.Entry(placeholder_text="HTTPS endpoint")
        executable=Gtk.Entry(placeholder_text="Executable name or absolute path")
        args=Gtk.Entry(placeholder_text="Arguments, shell-style quoting (no shell)")
        args_replace=Gtk.CheckButton(label="Replace arguments",active=not bool(cfg))
        env_names=Gtk.Entry(placeholder_text="Forward environment names, comma-separated")
        env_replace=Gtk.CheckButton(label="Replace forwarded names",active=not bool(cfg))
        bearer=Gtk.Entry(placeholder_text="Bearer token environment variable name")
        bearer_replace=Gtk.CheckButton(label="Replace bearer variable (blank clears)",active=not bool(cfg))
        http=column(4);http.append(endpoint);http.append(bearer_replace);http.append(bearer)
        stdio=column(4);stdio.append(executable);stdio.append(args_replace);stdio.append(args);stdio.append(env_replace);stdio.append(env_names)
        form.append(http);form.append(stdio)
        form.append(wrapped("Use environment variable names for secrets, not command arguments or embedded tokens.",True))
        error=wrapped("");error.add_css_class("error");form.append(error)
        def adjust(*_):
            http.set_visible(mode.get_selected()==0);stdio.set_visible(mode.get_selected()==1)
            args.set_sensitive(args_replace.get_active());env_names.set_sensitive(env_replace.get_active());bearer.set_sensitive(bearer_replace.get_active())
        for control in (mode,args_replace,env_replace,bearer_replace):control.connect("notify::selected" if control is mode else "toggled",adjust)
        adjust()
        d.set_extra_child(form);d.add_response("cancel","Cancel");d.add_response("save","Save")
        d.set_default_response("cancel");d.set_close_response("cancel")
        # Keep validation errors before the dialog's response closes it.
        def fields():
            ident=name.get_text().strip()
            if not valid_name(ident):raise ValueError("Use 1–64 letters, numbers, hyphens or underscores.")
            changes={} if cfg else {"enabled":False}
            if mode.get_selected()==0:
                url=endpoint.get_text().strip()
                if url or not cfg:changes["url"]=validate_url(url)
                if bearer_replace.get_active():
                    val=bearer.get_text().strip()
                    if val and not ENV.fullmatch(val):raise ValueError("Enter the bearer environment variable name, not the token.")
                    if val or cfg:changes["bearer_token_env_var"]=val or None
            else:
                exe=executable.get_text().strip()
                if exe or not cfg:changes["command"]=command_value(exe)
                if args_replace.get_active():changes["args"]=command_args(args.get_text())
                if env_replace.get_active():changes["env_vars"]=environment_names(env_names.get_text())
            return ident,write_params(view,ident,changes,add=not bool(cfg))
        def check(*_):
            try:fields();error.set_text("");d.set_response_enabled("save",True)
            except ValueError as e:error.set_text(str(e));d.set_response_enabled("save",False)
        for control in (name,endpoint,executable,args,env_names,bearer):control.connect("changed",check)
        for control in (mode,args_replace,env_replace,bearer_replace):control.connect("notify::selected" if control is mode else "toggled",check)
        check()
        def response(_d,value):
            self.dialog=None
            if value!="save" or not self.idle() or self.scope()!=scope or self.config is not view:return
            try:ident,payload=fields()
            except ValueError:return
            self.write_config(view,payload)
        d.connect("response",response);d.present()

    def begin(self,kind):
        if not self.idle():return None
        token=object();self.operation=(kind,token,self.thread_scope())
        self.owner.update_controls();return token

    def operation_current(self,token):
        return bool(self.operation and self.operation[1] is token and self.operation[2]==self.thread_scope() and self.connected())

    def finish(self,token):
        if not self.operation_current(token):return False
        self.operation=None;self.owner.update_controls();return True

    def write_config(self,view,payload):
        if view is not self.config or self.config_token:return
        token=self.begin("config")
        if not token:return
        self.mcp_status.set_text("Writing reviewed user configuration…")
        method,params=payload
        def failed(_):
            if not self.finish(token):return
            self.config=None;self.runtime={};self.runtime_loaded=False
            self.mcp_status.set_text("Write not confirmed. Refresh configuration; no automatic retry.")
            self.render_mcp();self.update_actions()
        def done(result):
            if not self.operation_current(token):return
            if result.get("status") not in ("ok","okOverridden") or result.get("filePath")!=view.file:
                failed("response");return
            self.finish(token);self.config=None;self.runtime={};self.runtime_loaded=False;self.startup={}
            self.mcp_status.set_text("Saved · reload runtime explicitly to apply to loaded sessions." if result["status"]=="ok" else "Saved, but effective value overridden by another layer.")
            self.render_mcp();self.refresh_config()
            self.owner.set_status("MCP configuration saved · reload runtime to apply")
        self.owner.request(method,params,done,failed)

    def toggle_server(self):
        cfg=self.selected_config();view=self.config
        if not cfg or not cfg.editable or not self.idle():return
        enabled=not cfg.enabled
        text=("Enable this server for future Codex use? It may execute local code or make network requests outside the agent workspace sandbox."
              if enabled else "Disable this server in user configuration? Reload the runtime explicitly afterward.")
        self.confirm(("Enable " if enabled else "Disable ")+cfg.name,text,"Enable" if enabled else "Disable",
                     lambda:self.write_config(view,write_params(view,cfg.name,{"enabled":enabled})))

    def remove_server(self):
        cfg=self.selected_config();view=self.config
        if not cfg or not cfg.editable or not self.idle():return
        self.confirm("Remove "+cfg.name,"Remove this exact user configuration entry, including its stored connection settings. This does not uninstall the server or revoke its OAuth session.",
                     "Remove",lambda:self.write_config(view,write_params(view,cfg.name,remove=True)),True)

    def confirm_discovery(self):
        self.confirm("Discover MCP inventory","This asks Codex to obtain the live tool, resource and authentication catalog. Enabled MCP servers may start local executables or connect to remote services. No tool is invoked.","Discover",self.discover_runtime)

    def discover_runtime(self):
        token=self.begin("discover")
        if not token:return
        self.mcp_status.set_text("Discovering MCP inventory…")
        self.runtime={};self.runtime_loaded=False;self.render_mcp()
        data={};cursors=set();pages=0
        def failed(_):
            if not self.finish(token):return
            self.mcp_status.set_text("Discovery incomplete or unavailable. No connection status assumed.");self.render_mcp()
        def page(cursor=None):
            nonlocal pages
            if not self.operation_current(token):return
            pages+=1;params={"limit":25,"detail":"full"}
            if self.owner.thread_id:params["threadId"]=self.owner.thread_id
            if cursor:params["cursor"]=cursor
            def done(result):
                if not self.operation_current(token):return
                for record in runtime_servers(result.get("data")):
                    if len(data)<MAX_SERVERS:data[record.key]=record
                nxt=result.get("nextCursor")
                if nxt is not None and (not isinstance(nxt,str) or not nxt):raise ValueError("Invalid inventory cursor")
                if nxt and nxt not in cursors and pages<8 and len(data)<MAX_SERVERS:
                    cursors.add(nxt);page(nxt);return
                self.runtime=data;self.runtime_loaded=True;self.runtime_limited=bool(nxt)
                self.finish(token)
                self.mcp_status.set_text(f"{len(data)} runtime registration(s) · "+("partial inventory" if nxt else "discovery complete")+("" if self.owner.thread_id else " · app-server defaults"))
                self.render_mcp()
            self.owner.request("mcpServerStatus/list",params,done,failed)
        page()

    def confirm_reload(self):
        self.confirm("Reload MCP runtime","Apply the current MCP configuration to the local app-server. Enabled servers may start or connect. No agent tool call is made.","Reload",self.reload_runtime)

    def reload_runtime(self):
        token=self.begin("reload")
        if not token:return
        self.mcp_status.set_text("Reloading MCP configuration…")
        def failed(_):
            if self.finish(token):self.mcp_status.set_text("Reload not confirmed. No retry was made.")
        def done(_):
            if not self.finish(token):return
            self.runtime={};self.runtime_loaded=False;self.startup={};self.render_mcp()
            self.mcp_status.set_text("Runtime reload acknowledged · Discover to verify status.")
        self.owner.request("config/mcpServer/reload",{},done,failed)

    def confirm_oauth(self):
        cfg=self.selected_config()
        if not self.owner.thread_id or not cfg or not cfg.enabled or cfg.kind!="HTTP" or not valid_name(cfg.name) or self.oauth:return
        self.confirm("Sign in to "+cfg.name,(cfg.origin+"\n\n" if cfg.origin else "")+"Request an OAuth authorization link from Codex for the selected conversation. Open the link and approve access yourself.","Start sign-in",lambda:self.start_oauth(cfg))

    def start_oauth(self,cfg):
        if not self.owner.thread_id or not self.config or cfg not in self.config.servers or not cfg.enabled or cfg.kind!="HTTP" or not valid_name(cfg.name):return
        token=self.begin("oauth")
        if not token:return
        scope=self.thread_scope();params={"name":cfg.name}
        if self.owner.thread_id:
            params["threadId"]=self.owner.thread_id
            if cfg.environment:params["environmentId"]=cfg.environment
        self.early_oauth=None
        self.mcp_status.set_text("Requesting authorization link…")
        def failed(_):
            if self.finish(token):self.mcp_status.set_text("OAuth request failed or was not confirmed.")
        def done(result):
            if not self.operation_current(token):return
            try:url=validate_url(result.get("authorizationUrl"),authorization=True)
            except ValueError:
                self.finish(token);self.mcp_status.set_text("OAuth authorization URL was invalid or insecure. Not opened.");return
            ident=result.get("loginId")
            if not isinstance(ident,str) or not ident:
                self.finish(token);self.mcp_status.set_text("OAuth attempt identity unavailable; use official CLI sign-in.");return
            self.oauth={"scope":scope,"name":cfg.name,"loginId":ident,"url":url}
            self.finish(token);self.oauth_bar.set_visible(True);self.update_actions()
            self.mcp_status.set_text("Authorization link ready. Open sign-in and complete it in your browser.")
            event=self.early_oauth;self.early_oauth=None
            if event:self.oauth_completed(event)
        self.owner.request("mcpServer/oauth/login",params,done,failed)

    def open_authorization(self):
        if not self.oauth or self.oauth["scope"]!=self.thread_scope():return
        try:Gio.AppInfo.launch_default_for_uri(self.oauth["url"],None)
        except Exception:self.mcp_status.set_text("Could not open authorization page.")
        else:self.mcp_status.set_text("Waiting for Codex OAuth completion…")

    def dismiss_oauth(self):
        self.oauth=None;self.oauth_bar.set_visible(False);self.update_actions()
        self.mcp_status.set_text("Local tracking dismissed; Discover to check status. This does not cancel or revoke OAuth.")

    def oauth_completed(self,params):
        attempt=self.oauth
        if not attempt:
            if self.operation and self.operation[0]=="oauth" and isinstance(params.get("loginId"),str):
                self.early_oauth={k:params.get(k) for k in ("name","threadId","loginId","success")}
            return
        if attempt["scope"]!=self.thread_scope() or params.get("loginId")!=attempt["loginId"] or params.get("name")!=attempt["name"]:return
        if params.get("threadId") not in (None,self.owner.thread_id):return
        success=params.get("success") is True;self.oauth=None;self.oauth_bar.set_visible(False)
        self.runtime={};self.runtime_loaded=False;self.render_mcp();self.update_actions()
        self.mcp_status.set_text("OAuth completed · Discover to verify authentication." if success else "OAuth failed or was cancelled · no token displayed.")

    def confirm_logout(self):
        cfg=self.selected_config()
        if not cfg or not cfg.editable or cfg.kind!="HTTP" or not valid_name(cfg.name) or not self.owner.executable:return
        self.confirm("Sign out of "+cfg.name,"Use the installed Codex CLI to sign out of this named MCP server. Reload or Discover afterward to verify the runtime.","Sign out",lambda:self.logout(cfg))

    def logout(self,cfg):
        if not self.config or cfg not in self.config.servers or not cfg.editable or not valid_name(cfg.name):return
        token=self.begin("logout")
        if not token:return
        executable=self.owner.executable;cwd=str(self.owner.project)
        self.mcp_status.set_text("Signing out…")
        def work():
            try:ok=subprocess.run([executable,"mcp","logout",cfg.name],cwd=cwd,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=25).returncode==0
            except Exception:ok=False
            def done():
                if self.finish(token):
                    self.runtime={};self.runtime_loaded=False;self.render_mcp()
                    self.mcp_status.set_text("Sign-out succeeded · reload or Discover to verify runtime." if ok else "Sign-out failed or unverified.")
                return False
            GLib.idle_add(done)
        threading.Thread(target=work,daemon=True).start()

    def attach_selected(self):
        skill=self.selected_skill()
        if not skill or not self.skill_attach.get_sensitive():return
        try:self.validated_skills((skill.ref,))
        except ValueError as e:self.skill_status.set_text(str(e));return
        self.owner.add_skill(skill.ref)
        self.skill_status.set_text("Skill added to the composer.")

    def toggle_skill(self):
        s=self.selected_skill()
        if not s or not self.skill_toggle.get_sensitive():return
        self.confirm(("Disable " if s.enabled else "Enable ")+s.title,
                     "Change Codex's user-level skill setting for this exact path. This may affect other sessions using the same skill. No skill code runs now.",
                     "Disable" if s.enabled else "Enable",lambda:self.write_skill(s,not s.enabled))

    def write_skill(self,skill,enabled):
        if not self.skills_loaded or skill not in self.skills or skill.scope not in ("repo","user") or skill.plugin:return
        token=self.begin("skill")
        if not token:return
        self.skill_status.set_text("Writing skill setting…")
        def failed(_):
            if self.finish(token):
                self.skills_loaded=False;self.skill_status.set_text("Skill setting not confirmed. Refresh before retrying.")
        def done(result):
            if not self.operation_current(token):return
            if type(result.get("effectiveEnabled")) is not bool:failed("response");return
            self.finish(token);self.skills_loaded=False;self.skill_token=None
            self.skill_status.set_text("Skill setting updated." if result["effectiveEnabled"]==enabled else "Skill setting overridden by effective configuration.")
            self.refresh_skills(force=True)
        self.owner.request("skills/config/write",{"path":skill.ref.path,"enabled":enabled},done,failed)

    def open_skill_folder(self):
        s=self.selected_skill()
        if not s:return
        try:
            path=Path(s.ref.path)
            if path.name!="SKILL.md" or not path.is_absolute() or not path.is_file():raise ValueError()
            Gio.AppInfo.launch_default_for_uri(Gio.File.new_for_path(str(path.parent)).get_uri(),None)
        except Exception:self.skill_status.set_text("Local skill folder unavailable.")

    def event(self,method,params):
        if method=="skills/changed":
            self.skills_loaded=False
            if self.skill_token:self.skill_token=None
            if self.connected() and (self.owner.selected_skills or (self.visible() and self.stack.get_visible_child_name()=="skills")):self.refresh_skills(force=True)
            else:self.skill_status.set_text("Skill catalog changed · refresh to verify.")
            self.update_actions()
        elif method=="mcpServer/oauthLogin/completed":self.oauth_completed(params)
        elif method=="mcpServer/startupStatus/updated":
            name=params.get("name");status=params.get("status");environment=params.get("environmentId")
            if (self.owner.thread_id and params.get("threadId")==self.owner.thread_id
                    and isinstance(name,str) and name and isinstance(status,str) and status in STATUS
                    and (environment is None or isinstance(environment,str))):
                self.startup[(name,environment)]=status
                if self.visible():self.render_mcp()

    def close(self):
        self.closed=True;self.operation=None;self.config_token=None;self.skill_token=None;self.oauth=None;self.early_oauth=None
        if self.dialog:self.dialog.destroy();self.dialog=None
