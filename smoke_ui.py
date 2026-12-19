"""Opt-in GTK smoke: isolated local fixture, no live Codex requests."""
from itertools import permutations
import os
from pathlib import Path
import subprocess
import tempfile
import time
from unittest import mock
import workbench as w
from gi.repository import Adw,Gtk,Gio,GLib,Gdk

def wait_for(check,seconds=7):
    deadline=time.monotonic()+seconds
    while time.monotonic()<deadline:
        while GLib.MainContext.default().pending():
            GLib.MainContext.default().iteration(False)
        if check():return
        time.sleep(.025)
    raise AssertionError("Timed out waiting for widget state")

def names(buf):
    return buf.get_text(buf.get_start_iter(),buf.get_end_iter(),False)

def main():
    with tempfile.TemporaryDirectory() as directory:
        root=Path(directory);projects=root/"projects";projects.mkdir()
        w.PROJECTS=projects;w.STATE=root/"workspaces.json";w.LAYOUT_STATE=root/"layout.json";w.WORKFLOW_STATE=root/"workflow";w.AGENT_STATE=root/"agents";w.PREFERENCES_STATE=root/"preferences.json"
        w.Workbench.check_cli=lambda *a,**k:None
        import git_repository as auth_test
        auth_test.github_auth_status=lambda *_:("authenticated","fixture-user")
        app=Adw.Application(application_id="local.codex.WorkbenchSmoke",flags=Gio.ApplicationFlags.NON_UNIQUE)
        assert app.register(None)
        css=Gtk.CssProvider();css.load_from_data(w.CSS)
        Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(),css,Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        # The protocol fixtures below assert immediate effects from a synchronous
        # mock transport. The orchestration tests exercise the worker separately.
        win=w.Workbench(app,enable_orchestration=False)
        notifications=[];withdrawn=[]
        win.native_notify=lambda *args:notifications.append(args)
        win.clear_notice=lambda ident:withdrawn.append(ident)
        assert win.get_icon_name()==w.ICON_NAME
        # has_icon() alone also succeeds for a stale path in the user cache.
        from gi.repository import GdkPixbuf
        theme=Gtk.IconTheme.get_for_display(Gdk.Display.get_default())
        assert theme.has_icon(w.ICON_NAME)
        icon=theme.lookup_icon(w.ICON_NAME,None,48,1,Gtk.TextDirection.NONE,Gtk.IconLookupFlags(0))
        icon_file=icon.get_file()
        assert icon_file and icon_file.query_exists(None),"Workbench icon path is missing"
        pixels=GdkPixbuf.Pixbuf.new_from_file_at_scale(icon_file.get_path(),48,48,True)
        assert (pixels.get_width(),pixels.get_height())==(48,48)
        print("PASS GTK resolves and decodes the Workbench icon",flush=True)
        assert not win.workspace_selected and not win.new_btn.get_sensitive()
        assert not win.terminal_drawer.get_visible()
        errors=[]
        probe=Gtk.CssProvider()
        probe.connect("parsing-error",lambda provider,section,error:errors.append(str(error)))
        for dark in (False,True):
            probe.load_from_data(w.build_css(dark))
            assert not errors,errors
        print("PASS Light and dark Workbench CSS",flush=True)
        assert len(win.rail_buttons)==8
        for name,title,_,_ in w.INSPECTOR_SECTIONS:
            win.rail_buttons[name].set_active(True)
            assert win.tabs.get_visible_child_name()==name
            assert win.inspector_title.get_text()==title
            assert [k for k,b in win.rail_buttons.items() if b.get_active()]==[name]
            win.rail_buttons[name].set_active(False)
            assert win.rail_buttons[name].get_active()
        for name,title,_,_ in reversed(w.INSPECTOR_SECTIONS):
            win.tabs.set_visible_child_name(name)
            assert win.inspector_title.get_text()==title
            assert [k for k,b in win.rail_buttons.items() if b.get_active()]==[name]
        win.tabs.set_visible_child_name("reference")
        print("PASS All eight inspector buttons follow stack selection in both directions",flush=True)
        # Allocate the real GTK layout without mapping a window or stealing focus.
        layout=win.get_content()
        win.resize_side("workspaces",360);win.resize_side("inspector",460)
        layout.allocate(1440,900,-1,None)
        assert abs(win.left_drawer.get_sidebar().get_width()-360)<=2
        assert abs(win.right_drawer.get_sidebar().get_width()-460)<=2
        class Gesture:
            def set_state(self,state):self.state=state
        for key,dx in (("workspaces",40),("inspector",-40)):
            ok,bounds=win.side_grips[key].compute_bounds(layout);assert ok
            gesture=Gesture()
            before=win.side_effective[key]
            win.drawer_drag_begin(gesture,bounds.get_x()+bounds.get_width()/2,bounds.get_y()+bounds.get_height()/2,layout)
            assert gesture.state==Gtk.EventSequenceState.CLAIMED and win.side_drag_origin[0]==key
            win.drawer_drag_update(gesture,dx,0);win.drawer_drag_end(gesture,dx,0)
            assert win.side_effective[key]>=before+38
            layout.allocate(1440,900,-1,None)
            assert abs(win.side_drawers()[key].get_sidebar().get_width()-win.side_effective[key])<=2
        win.resize_side("workspaces",360);win.resize_side("inspector",460)
        win.left_drawer.set_show_sidebar(False);layout.allocate(1440,900,-1,None)
        assert win.left_drawer.get_content().get_width()==1440
        win.left_drawer.set_show_sidebar(True);layout.allocate(1440,900,-1,None)
        assert abs(win.left_drawer.get_sidebar().get_width()-360)<=2
        old_center=win.right_drawer.get_content().get_width()
        win.right_drawer.set_show_sidebar(False);layout.allocate(1440,900,-1,None)
        assert win.right_drawer.get_content().get_width()-old_center>=450
        win.right_drawer.set_show_sidebar(True);layout.allocate(1440,900,-1,None)
        assert abs(win.right_drawer.get_sidebar().get_width()-460)<=2
        win.apply_side_widths(1000);assert sum(win.side_effective.values())<=640
        assert win.side_widths=={"workspaces":360,"inspector":460}
        win.apply_side_widths()
        print("PASS actual allocated side drawer widths, grip handlers, collapse and responsive clamp",flush=True)
        split=win.workspace_split
        assert split.get_wide_handle() and split.get_position()==w.DEFAULT_WORKSPACE_HEIGHT
        top,bottom=split.get_start_child(),split.get_end_child()
        inset=split.get_position()-top.get_height()
        for height in (410,175,380):
            split.set_position(height)
            layout.allocate(1440,900,-1,None)
            assert abs(top.get_height()+inset-height)<3,(height,top.get_height())
            assert bottom.get_height()>100
        wait_for(lambda:not win.split_save_source)
        assert w.read_json(w.LAYOUT_STATE,{})["workspace_height"]==380
        layout.allocate(1440,490,-1,None)
        assert split.get_position()<=split.props.max_position and bottom.get_height()>100
        layout.allocate(1440,900,-1,None)
        assert split.get_position()==380
        split.set_position(w.DEFAULT_WORKSPACE_HEIGHT)
        wait_for(lambda:not win.split_save_source)
        print("PASS vertical workspace and session split, saved height and temporary clamp",flush=True)
        # D51: hidden pages and pending decisions must fit the same drawer.
        saved=win.side_widths["inspector"]
        win.resize_side("inspector",340)
        win.approvals[17]=dict(token=object(),title="Local change",warning="One operation",
                               accept=False,preview="example")
        win.render_approvals()
        for page,_,_,_ in w.INSPECTOR_SECTIONS:
            win.tabs.set_visible_child_name(page)
            layout.allocate(1440,900,-1,None)
            shell=win.right_drawer.get_sidebar()
            assert win.tabs.get_hhomogeneous() and abs(shell.get_width()-340)<=2,page
            if page=="approvals":
                actions=win.approval_rows.get_first_child().get_last_child()
                child=actions.get_first_child()
                labels=[]
                while child:
                    ok,rect=child.compute_bounds(actions)
                    assert ok and rect.get_width()>0 and rect.get_height()>0
                    assert rect.get_x()>=0 and rect.get_x()+rect.get_width()<=actions.get_width()+1
                    assert rect.get_y()>=0 and rect.get_y()+rect.get_height()<=actions.get_height()+1
                    labels.append(child.get_label())
                    child=child.get_next_sibling()
                assert labels==["Approve once","Decline","Cancel turn"]
        win.approvals.clear()
        win.render_approvals()
        win.resize_side("inspector",saved)
        layout.allocate(1440,900,-1,None)
        # Validate the wizard structure without stealing desktop focus.
        original_present=Adw.Window.present
        Adw.Window.present=lambda self:None
        try:win.open_wizard();assert win.setup_window is not None
        finally:Adw.Window.present=original_present
        win.setup_window.destroy();win.setup_window=None;win.setup_update=None
        assert not hasattr(win,"connect_btn")
        print("PASS empty workspace guard and consolidated setup wizard",flush=True)
        project=projects/"fixture";project.mkdir()
        sub=project/"sub";sub.mkdir();(sub/"nested.txt").write_text("preview")
        tracked=project/"tracked.txt";tracked.write_text("base\n")
        def git(*args):
            return subprocess.run(["git","-C",str(project),"-c","user.name=Test","-c","user.email=test@example.invalid",*args],
                                  check=True,capture_output=True)
        git("init");git("add","tracked.txt");git("commit","-m","fixture")
        tracked.write_text("working\n")
        win.projects=[project];win.draw_projects();win.project_list.select_row(win.project_list.get_row_at_index(0))
        assert win.workspace_selected and win.project==project
        assert str(project) in w.STATE.read_text()
        ex=win.file_explorer;ex.tree.get_row(0).set_expanded(True);ex.selection.set_selected(1)
        wait_for(lambda:ex.preview=="preview")
        (sub/"new.txt").write_text("new")
        wait_for(lambda:ex.tree.get_n_items()==4 and ex.preview=="preview")
        assert ex.tree.get_row(0).get_expanded() and ex.preview=="preview"
        print("PASS live file monitor, expansion and selection preservation",flush=True)
        win.tabs.set_visible_child_name("git");ins=win.git_inspector
        wait_for(lambda:ins.repo==project and bool(ins.entries))
        row=ins.file_list.get_first_child()
        while row and row.entry.path!="tracked.txt":row=row.get_next_sibling()
        ins.file_list.select_row(row);wait_for(lambda:"+working" in ins.preview)
        assert ins.stage_btn.get_sensitive()
        ins.change_index(True)
        wait_for(lambda:not ins.operation and ins.selected and ins.selected.status=="M ")
        assert ins.unstage_btn.get_sensitive()
        ins.change_index(False)
        wait_for(lambda:not ins.operation and ins.selected and ins.selected.status==" M")
        print("PASS Git toolbar stages/unstages only fixture",flush=True)
        # Exercise the new Repository menu dialogs without displaying windows.
        from git_repository import remotes,current_tip,branch_plan
        controls=ins.repo_controls
        wait_for(lambda:controls.auth_state=="authenticated" and not controls.auth_checking)
        assert controls.auth_label.get_text()=="GitHub · fixture-user"
        assert controls.auth_button.has_css_class("github-auth-ok")
        auth_test.github_auth_status=lambda *_:("signed_out",None)
        controls.auth_button.emit("clicked")
        wait_for(lambda:controls.auth_state=="signed_out" and not controls.auth_checking)
        assert "signed out" in controls.auth_label.get_text()
        auth_test.github_auth_status=lambda *_:("unverified",None)
        controls.refresh_auth(force=True)
        wait_for(lambda:controls.auth_state=="unverified" and not controls.auth_checking)
        assert "unverified" in controls.auth_label.get_text()
        auth_test.github_auth_status=lambda *_:("authenticated","fixture-user")
        controls.refresh_auth(force=True)
        wait_for(lambda:controls.auth_state=="authenticated" and not controls.auth_checking)
        print("PASS GitHub account indicator, manual refresh and auth-state distinction",flush=True)
        assert controls.menu.get_sensitive() and controls.fetch_btn.get_sensitive() and controls.pull_btn.get_sensitive()
        assert not controls.buttons["init"].get_sensitive()
        assert all(controls.buttons[k].get_sensitive() for k in ("remotes","clone","history","branch_create","switch","merge","abort","signin","github_create","publish","discard"))
        dialogs=[]
        real_present=Adw.MessageDialog.present
        Adw.MessageDialog.present=lambda dialog:dialogs.append(dialog)
        def widgets(widget,kind):
            result=[widget] if isinstance(widget,kind) else []
            child=widget.get_first_child()
            while child:
                result.extend(widgets(child,kind));child=child.get_next_sibling()
            return result
        def next_dialog(action):
            before=len(dialogs);action();wait_for(lambda:len(dialogs)>before)
            return dialogs[-1]
        try:
            blank=projects/"blank";blank.mkdir()
            win.open_workspace_path(blank)
            wait_for(lambda:ins.workspace==blank and not ins.refreshing and ins.repo is None)
            assert controls.buttons["init"].get_sensitive()
            d=next_dialog(controls.review_init);d.emit("response","cancel")
            assert not (blank/".git").exists()
            d=next_dialog(controls.review_init);d.emit("response","confirm")
            wait_for(lambda:ins.repo==blank)
            win.open_workspace_path(project)
            wait_for(lambda:ins.repo==project and not ins.refreshing)
            bare=root/"ui-fixture.git"
            subprocess.run(["git","init","--bare",str(bare)],check=True,capture_output=True)
            d=next_dialog(controls.manage_remotes);d.emit("response","add")
            d=dialogs[-1];inputs=widgets(d.get_extra_child(),Gtk.Entry)
            assert len(inputs)==2
            inputs[0].set_text("fixture");inputs[1].set_text(str(bare));d.emit("response","confirm")
            wait_for(lambda:not ins.operation and bool(remotes(project)))
            assert remotes(project)[0]["name"]=="fixture"
            d=next_dialog(controls.review_push)
            assert d.get_default_response()=="cancel" and str(bare) in d.get_body()
            d.emit("response","confirm")
            branch,tip=current_tip(project)
            def pushed():
                if ins.operation:return False
                r=subprocess.run(["git","-C",str(bare),"rev-parse","refs/heads/"+branch],capture_output=True,text=True)
                return r.returncode==0 and r.stdout.strip()==tip
            wait_for(pushed)
            d=next_dialog(controls.review_fetch);d.emit("response","confirm");wait_for(lambda:not ins.operation)
            d=next_dialog(controls.review_pull);d.emit("response","cancel")
            d=next_dialog(controls.review_branch_create)
            form=d.get_extra_child();widgets(form,Gtk.Entry)[0].set_text("ui-test-branch")
            widgets(form,Gtk.CheckButton)[0].set_active(False)
            d.emit("response","confirm")
            wait_for(lambda:not ins.operation and "ui-test-branch" in [n for n,_ in branch_plan(project)[2]])
            d=next_dialog(lambda:controls.review_branch_action(False));d.emit("response","cancel")
            d=next_dialog(lambda:controls.review_branch_action(True));d.emit("response","cancel")
            row=ins.file_list.get_first_child()
            while row and row.entry.path!="tracked.txt":row=row.get_next_sibling()
            ins.file_list.select_row(row)
            d=next_dialog(controls.review_discard);d.emit("response","cancel")
            assert tracked.read_text()=="working\n"
            d=next_dialog(controls.manage_remotes);d.emit("response","remove")
            dialogs[-1].emit("response","confirm")
            wait_for(lambda:not ins.operation and not remotes(project))
        finally:
            Adw.MessageDialog.present=real_present
            for d in dialogs:d.destroy()
        print("PASS repository settings, init cancel/confirm, remote setup/removal, local push/fetch, branch and discard dialogs",flush=True)
        # Verify the actual history window and GitHub review forms without network.
        import git_repository as repository
        from unittest.mock import patch
        history_windows=[]
        original_window_present=Gtk.Window.present
        Gtk.Window.present=lambda window:history_windows.append(window)
        try:
            controls.show_history();wait_for(lambda:bool(history_windows))
            history_window=history_windows[-1]
            history_view=history_window.get_child().get_end_child().get_child()
            wait_for(lambda:"fixture" in names(history_view.get_buffer()))
        finally:
            Gtk.Window.present=original_window_present
            for window in history_windows:window.destroy()
        # No GitHub CLI operation is executed by these dialog tests.
        dialogs=[];Adw.MessageDialog.present=lambda dialog:dialogs.append(dialog)
        fake_url="https://github.com/fixture/project.git"
        try:
            with patch.object(repository,"github_account",return_value="fixture"), patch.object(repository,"github_create",return_value=fake_url) as create, patch.object(repository,"github_publish",return_value=fake_url) as publish:
                d=next_dialog(lambda:controls.review_github(False))
                assert widgets(d.get_extra_child(),Gtk.DropDown)[0].get_selected()==0
                d.emit("response","cancel");create.assert_not_called()
                d=next_dialog(lambda:controls.review_github(False));d.emit("response","confirm")
                wait_for(lambda:not ins.operation and create.called)
                create.assert_called_once_with(project,"fixture/fixture","private")
                d=next_dialog(lambda:controls.review_github(True))
                assert str(project) in d.get_body() and "reachable commit history" in d.get_body()
                assert "tracked.txt" in names(widgets(d.get_extra_child(),Gtk.TextView)[0].get_buffer())
                d.emit("response","confirm")
                wait_for(lambda:not ins.operation and publish.called)
                branch,head=current_tip(project)
                publish.assert_called_once_with(project,"fixture/fixture","private","origin",branch,head,workspace=project)
                publish.reset_mock()
                win.open_workspace_path(sub);wait_for(lambda:ins.workspace==sub and ins.repo==project)
                d=next_dialog(lambda:controls.review_github(True))
                assert "repository root" in d.get_heading().lower()
                publish.assert_not_called()
                win.open_workspace_path(project);wait_for(lambda:ins.workspace==project and ins.repo==project)
        finally:
            Adw.MessageDialog.present=real_present
            for d in dialogs:d.destroy()
        print("PASS commit history window and GitHub create/publish review (mocked)",flush=True)
        # Exercise session protocol callbacks with a fake transport.
        calls=[];thread={"id":"fixture-thread","cwd":str(project),"name":"Fixture"}
        def request(method,params,cb,on_error=None):
            calls.append((method,params))
            if method=="thread/list":cb({"data":[thread],"nextCursor":"next"})
            else:cb({})
            return len(calls)
        win.request=request;win.ready=True;win.update_controls()
        win.refresh_sessions();assert len(win.session_data)==1
        win.session_search.set_text("Fixture");win.refresh_sessions()
        assert calls[-1][1]["searchTerm"]=="Fixture"
        win.session_change("thread/name/set",{"threadId":"fixture-thread","name":"Renamed"})
        win.switch_thread("fixture-thread")
        win.session_change("thread/archive",{"threadId":"fixture-thread"})
        assert win.thread_id is None
        win.archived_toggle.set_active(True);assert calls[-1][1]["archived"]
        win.session_change("thread/unarchive",{"threadId":"fixture-thread"})
        assert any(m=="thread/unarchive" for m,_ in calls)
        # The visible row menu must target the row, not the selected conversation.
        win.archived_toggle.set_active(False)
        second={"id":"second-fixture","cwd":str(project),"name":"Second fixture"}
        win.session_data=[thread,second];win.render_sessions()
        win.session_list.select_row(win.session_list.get_row_at_index(0))
        assert win.session_menu.get_sensitive()
        menu=win.session_list.get_row_at_index(1).session_menu
        assert menu.get_sensitive()
        dialogs=[]
        original_dialog_present=Adw.MessageDialog.present
        Adw.MessageDialog.present=lambda dialog:dialogs.append(dialog)
        try:
            # Directly activate the row menu's destructive action.
            delete=menu.get_popover().get_child().get_last_child()
            before=len(calls);delete.emit("clicked")
            dialog=dialogs[-1]
            assert dialog.get_default_response()=="cancel" and "Second fixture" in dialog.get_body()
            dialog.emit("response","cancel");assert len(calls)==before
            delete.emit("clicked");dialog=dialogs[-1];win.switch_thread("second-fixture")
            dialog.emit("response","delete")
            assert ("thread/delete",{"threadId":"second-fixture"}) in calls
            assert win.thread_id is None and "Session deleted" in names(win.buffer)
            assert not any(m=="thread/delete" and p["threadId"]=="fixture-thread" for m,p in calls)
        finally:
            Adw.MessageDialog.present=original_dialog_present
            for dialog in dialogs:dialog.destroy()
        print("PASS session search, rename, archive/restore, delete menu and cancel/confirm RPC wiring",flush=True)
        # Real request dispatcher against an isolated in-memory fake app-server.
        del win.request
        class Transport:
            def __init__(self):
                self.calls=[];self.responses=[];self.fail=None
            def request(self,method,params):
                if self.fail==method:raise OSError("fixture pipe failure")
                ident=len(self.calls)+1
                self.calls.append((ident,method,params));return ident
            def respond(self,ident,result):self.responses.append((ident,result))
            def reject(self,ident):self.responses.append((ident,"rejected"))
            def close(self):pass
        rpc=Transport();win.rpc=rpc;win.ready=True
        win.switch_thread("fixture-thread")
        win.sandbox_dropdown.set_selected(1);win.approval_dropdown.set_selected(1)
        def result(method,payload):
            ident=next(i for i,m,_ in reversed(rpc.calls) if m==method and i in win.pending)
            win.handle_message({"id":ident,"result":payload})
        def error(method):
            ident=next(i for i,m,_ in reversed(rpc.calls) if m==method and i in win.pending)
            win.handle_message({"id":ident,"error":{"message":"fixture rejected request"}})
        def notification(method,params):
            win.handle_message({"method":method,"params":{"threadId":win.thread_id,**params}})
        def send_prompt():
            win.send_prompt();wait_for(lambda:win.session.operation!="snapshot")
        prompt=win.prompt.get_buffer()
        # Regression: an archived-filter failure must not retain actionable active rows.
        win.refresh_sessions();result("thread/list",{"data":[thread],"nextCursor":"next"})
        stale_row=win.session_list.get_row_at_index(0)
        win.refresh_sessions();stale_id=rpc.calls[-1][0]
        win.archived_toggle.set_active(True);error("thread/list")
        win.handle_message({"id":stale_id,"result":{"data":[thread],"nextCursor":None}})
        assert not win.session_data and not win.session_actions_available()
        assert not win.session_menu.get_sensitive() and not win.session_list.get_sensitive()
        assert win.archived_toggle.get_sensitive()
        before=len(rpc.calls);win.session_change("thread/unarchive",{"threadId":thread["id"]});win.resume_session(None,stale_row)
        assert len(rpc.calls)==before
        win.archived_toggle.set_active(False);result("thread/list",{"data":[thread],"nextCursor":None})
        assert win.session_actions_available()
        print("PASS failed archive filter and stale list-response guards",flush=True)
        prompt.set_text("/home/jaco/project inspect")
        send_prompt()
        assert rpc.calls[-1][1]=="turn/start" and win.busy and win.prompt_text()=="/home/jaco/project inspect"
        result("turn/start",{"turn":{"id":"turn-1","status":"inProgress"}})
        assert win.turn_id=="turn-1" and win.busy and win.stop_btn.get_sensitive() and win.prompt_text()==""
        notification("thread/tokenUsage/updated",{"turnId":"turn-1","tokenUsage":{"total":{"totalTokens":75,"outputTokens":20}}})
        assert win.foreground_usage=={"totalTokens":75,"outputTokens":20}
        notification("thread/tokenUsage/updated",{"turnId":"other-turn","tokenUsage":{"total":{"totalTokens":999}}})
        assert win.foreground_usage["totalTokens"]==75
        win.refresh_sessions();error("thread/list")
        assert win.busy and win.turn_id=="turn-1" and win.stop_btn.get_sensitive() and not win.project_list.get_sensitive()
        win.open_workspace_path(sub);assert win.project==project
        request={"id":900,"method":"item/commandExecution/requestApproval","params":{"threadId":win.thread_id,"turnId":"turn-1","itemId":"item","command":"echo fixture","cwd":str(project)}}
        win.handle_message(request)
        assert 900 in win.approvals and not rpc.responses
        stale=win.approvals[900]["token"];win.approvals[900]["token"]=object()
        win.decide_approval(900,"accept",stale);assert 900 in win.approvals and not rpc.responses
        win.decide_approval(900,"decline");assert rpc.responses[-1]==(900,{"decision":"decline"})
        notification("error",{"turnId":"turn-1","error":{"message":"network retry","additionalDetails":"temporary failure"},"willRetry":True})
        assert win.busy and "temporary failure" in names(win.buffer) and "will retry" in names(win.buffer)
        notification("turn/completed",{"turn":{"id":"other","status":"completed"}})
        assert win.busy and win.turn_id=="turn-1"
        win.handle_message({**request,"id":901})
        assert 901 in win.approvals
        win.stop_turn()
        notification("error",{"turnId":"turn-1","error":{"message":"fixture while stopping"},"willRetry":False})
        error("turn/interrupt")
        before=len(rpc.responses)
        for decision in ("decline","accept","cancel"):win.decide_approval(901,decision)
        assert len(rpc.responses)==before and 901 in win.approvals and not win.approval_rows.get_sensitive()
        assert win.busy and not win.stop_btn.get_sensitive() and not win.can_steer() and win.reconnect_btn.get_visible()
        calls=len(rpc.calls);win.stop_turn();win.send_prompt();assert len(rpc.calls)==calls
        win.recover_session()
        result("thread/resume",{"thread":{"id":win.thread_id,"cwd":str(project),"status":{"type":"active"}}})
        result("thread/turns/list",{"data":[{"id":"turn-1","status":"inProgress"}]})
        assert win.stop_btn.get_sensitive() and win.turn_id=="turn-1"
        assert not win.approval_rows.get_sensitive() and win.reconnect_btn.get_visible()
        assert 901 in win.approvals and len(rpc.responses)==before
        win.recover_session()
        result("thread/resume",{"thread":{"id":win.thread_id,"cwd":str(project),"status":{"type":"active"}},
               "sandbox":{"type":"workspaceWrite","networkAccess":False,"writableRoots":[str(project)]},
               "approvalPolicy":"on-request","approvalsReviewer":"user"})
        result("thread/turns/list",{"data":[{"id":"turn-1","status":"inProgress","items":[]}]})
        assert win.stop_btn.get_sensitive() and win.approval_rows.get_sensitive()
        win.decide_approval(901,"decline");assert rpc.responses[-1]==(901,{"decision":"decline"})
        notification("turn/completed",{"turn":{"id":"turn-1","status":"failed","error":{"message":"fixture agent failed"}}})
        assert not win.busy and win.turn_id is None and "fixture agent failed" in names(win.buffer)
        prompt.set_text("/srv/app inspect")
        send_prompt();error("turn/start")
        assert not win.busy and win.prompt_text()=="/srv/app inspect"
        rpc.fail="turn/start";send_prompt()
        assert win.busy and win.session.phase=="uncertain" and win.reconnect_btn.get_visible()
        assert win.prompt_text()=="/srv/app inspect";rpc.fail=None
        win.recover_session()
        result("thread/resume",{"thread":{"id":"fixture-thread","cwd":str(project),"status":{"type":"idle"},"turns":[]},"approvalPolicy":"never"})
        assert not win.busy and win.prompt_text()=="/srv/app inspect"
        # Exact workspace and conversation drafts, including permissions.
        prompt.set_text("draft A");win.switch_thread("second-fixture")
        assert win.prompt_text()=="" and win.permission_selection()==("read-only","never")
        prompt.set_text("draft B");win.switch_thread("fixture-thread")
        assert win.prompt_text()=="draft A" and win.permission_selection()==("workspace-write","on-request")
        win.open_workspace_path(sub);assert win.prompt_text()==""
        prompt.set_text("nested draft");win.open_workspace_path(project)
        assert win.prompt_text()=="" # workspace's new-session slot, not old conversation
        win.switch_thread("fixture-thread");assert win.prompt_text()=="draft A"
        win.switch_thread("second-fixture");assert win.prompt_text()=="draft B"
        win.open_workspace_path(sub);assert win.prompt_text()=="nested draft"
        win.open_workspace_path(project);wait_for(lambda:ins.workspace==project and ins.repo==project)
        # Resume active session, then reconnect without losing history or duplicating a turn.
        win.open_thread("fixture-thread")
        active={"id":"fixture-thread","cwd":str(project),"status":{"type":"active"},"turns":[{"id":"resumed-turn","status":"inProgress","items":[]}]}
        result("thread/resume",{"thread":active,"approvalPolicy":"on-request","sandbox":{"type":"workspaceWrite"}})
        assert win.busy and win.turn_id=="resumed-turn" and win.stop_btn.get_sensitive()
        old_generation=win.transport_generation
        win.disconnected()
        assert not win.ready and win.thread_id=="fixture-thread" and win.turn_id=="resumed-turn" and win.busy
        assert win.prompt_text()=="draft A"
        win.receive_message(old_generation,{"method":"turn/completed","params":{"threadId":"fixture-thread","turn":{"id":"resumed-turn","status":"completed"}}})
        assert win.busy
        rpc=Transport();win.rpc=rpc;win.ready=True;win.recover_session()
        result("thread/resume",{"thread":active,"approvalPolicy":"on-request","sandbox":{"type":"workspaceWrite"}})
        assert win.busy and win.stop_btn.get_sensitive()
        assert not any(m=="turn/start" for _,m,_ in rpc.calls)
        notification("turn/completed",{"turn":{"id":"resumed-turn","status":"completed"}})
        assert not win.busy and win.thread_id=="fixture-thread" and win.prompt_text()=="draft A"
        # A late response after completion cannot revive the old turn.
        send_prompt();start_id=rpc.calls[-1][0]
        notification("turn/started",{"turn":{"id":"fast","status":"inProgress"}})
        notification("turn/completed",{"turn":{"id":"fast","status":"completed"}})
        win.handle_message({"id":start_id,"result":{"turn":{"id":"fast","status":"inProgress"}}})
        assert not win.busy and win.turn_id is None
        # A start notice plus a timeout proves neither delivery nor ownership.
        prompt.set_text("timeout fixture")
        send_prompt()
        notification("turn/started",{"turn":{"id":"slow","status":"inProgress"}})
        ident=next(i for i,m,_ in reversed(rpc.calls) if m=="turn/start" and i in win.pending)
        GLib.source_remove(win.pending[ident].timeout);win.pending[ident].timeout=0
        win.request_timeout(ident,win.transport_generation)
        assert win.busy and not win.turn_id and not win.stop_btn.get_sensitive()
        assert win.reconnect_btn.get_visible() and win.prompt_text()=="timeout fixture"
        notification("turn/started",{"turn":{"id":"slow","status":"inProgress"}})
        assert win.busy and not win.turn_id and not win.stop_btn.get_sensitive() and win.prompt_text()=="timeout fixture"
        win.recover_session()
        result("thread/resume",{"thread":{"id":win.thread_id,"cwd":str(project),"status":{"type":"active"}},
                                 "approvalPolicy":"on-request","sandbox":{"type":"readOnly","networkAccess":False},"approvalsReviewer":"user"})
        result("thread/turns/list",{"data":[{"id":"slow","status":"inProgress"}]})
        assert win.busy and win.turn_id=="slow" and win.stop_btn.get_sensitive() and not win.can_steer()
        assert win.prompt_text()=="timeout fixture"
        notification("turn/completed",{"turn":{"id":"slow","status":"interrupted"}})
        # Failed initial thread creation preserves its draft and releases the opening lock.
        win.switch_thread(None);prompt.set_text("new conversation draft")
        rpc.fail="thread/start";send_prompt();rpc.fail=None
        assert not win.busy and win.thread_id is None and win.prompt_text()=="new conversation draft"
        # Failed resume leaves the old conversation attached.
        win.open_thread("fixture-thread");error("thread/resume")
        assert not win.busy and win.thread_id is None and win.prompt_text()=="new conversation draft"
        # Regression: fresh empty sessions can be replaced, never replayed.
        win.new_session()
        result("thread/start",{"thread":{"id":"empty-foreground","cwd":str(project),"status":{"type":"idle"},"turns":[]}})
        from workflow_model import record
        task=record(title="Replacement task",notes="Check the recovered prompt",status="In progress",thread="empty-foreground")
        wf=win.workflow;assert wf.mutate(lambda board:board["tasks"].insert(0,task))
        prompt.set_text("Unsent recovery fixture")
        assert win.add_attachments([project/"tracked.txt"])
        win.session.begin_operation("snapshot")
        win.disconnected();rpc=Transport();win.rpc=rpc;win.ready=True;win.recover_session()
        error("thread/resume")
        assert not win.busy and win.session.replacement_required and win.prompt_text()=="Unsent recovery fixture"
        assert win.attachments and not any(m=="turn/start" for _,m,_ in rpc.calls)
        # Switching workspaces cannot hide the recovered draft or overwrite the
        # existing new-session draft. Reopen it through the compact local menu.
        recovered_key=win.draft_key()
        win.open_workspace_path(sub);assert recovered_key not in win.unsent_draft_keys()
        win.open_workspace_path(project);wait_for(lambda:ins.workspace==project and ins.repo==project)
        assert win.thread_id is None and win.prompt_text()=="new conversation draft"
        assert recovered_key in win.unsent_draft_keys() and win.unsent_menu.get_visible()
        win.populate_unsent_drafts()
        win.open_unsent_draft(recovered_key)
        assert win.session.replacement_required and win.thread_id=="empty-foreground" and win.attachments
        assert win.prompt_text()=="Unsent recovery fixture"
        # Failed task persistence must not consume the draft or submit to the replacement.
        before=len([c for c in rpc.calls if c[1]=="turn/start"])
        from unittest.mock import patch
        with patch.object(wf.store,"save",side_effect=OSError("fixture store failure")):
            win.send_prompt()
            result("thread/start",{"thread":{"id":"unused-replacement","cwd":str(project),"status":{"type":"idle"},"turns":[]}})
        assert win.thread_id=="empty-foreground" and win.session.replacement_required and win.prompt_text()=="Unsent recovery fixture"
        assert len([c for c in rpc.calls if c[1]=="turn/start"])==before
        win.send_prompt()
        result("thread/start",{"thread":{"id":"replacement-foreground","cwd":str(project),"status":{"type":"idle"},"turns":[]}})
        wait_for(lambda:win.session.operation!="snapshot")
        assert rpc.calls[-1][1]=="turn/start" and rpc.calls[-1][2]["threadId"]=="replacement-foreground"
        assert win.prompt_text()=="Unsent recovery fixture" and win.attachments
        assert next(t for t in wf.board["tasks"] if t["id"]==task["id"])["thread"]=="replacement-foreground"
        error("turn/start");assert win.session.rejected_first
        # A definite first prompt rejection remains recoverable after reconnect.
        win.disconnected();rpc=Transport();win.rpc=rpc;win.ready=True;win.recover_session()
        error("thread/resume")
        assert win.session.replacement_required and not win.busy and not any(m=="turn/start" for _,m,_ in rpc.calls)
        win.send_prompt()
        result("thread/start",{"thread":{"id":"replacement-final","cwd":str(project),"status":{"type":"idle"},"turns":[]}})
        wait_for(lambda:win.session.operation!="snapshot")
        assert rpc.calls[-1][2]["threadId"]=="replacement-final" and len([c for c in rpc.calls if c[1]=="turn/start"])==1
        result("turn/start",{"turn":{"id":"recovered-task-turn","status":"inProgress"}})
        notification("turn/completed",{"turn":{"id":"recovered-task-turn","status":"completed"}})
        assert next(t for t in wf.board["tasks"] if t["id"]==task["id"])["thread"]=="replacement-final"
        wait_for(lambda:any(c["task"]==task["id"] and c["thread"]=="replacement-final" and "Post-turn Git observation" in c["text"] for c in wf.board["checkpoints"]))
        # Real foreground handlers, both orderings, with a linked task.
        for before_id in (False,True):
            first="fg-first-"+str(before_id);later="fg-later-"+str(before_id)
            win.session.begin_turn()
            notification("turn/started",{"turn":{"id":first,"status":"inProgress"}})
            assert wf.pending_task(first)
            active_turn={"id":later,"status":"inProgress","items":[]}
            old_turn={"id":first,"status":"interrupted","items":[]}
            if before_id:
                notification("thread/status/changed",{"status":{"type":"idle"}})
                notification("thread/status/changed",{"status":{"type":"active"}})
            else:notification("turn/started",{"turnId":later,"turn":active_turn})
            notification("turn/completed",{"turn":old_turn})
            assert win.busy and win.session.unbound_activity and not win.turn_id
            assert not win.agents.can_launch() and not win.session_list.get_sensitive()
            assert not win.stop_btn.get_sensitive() and win.reconnect_btn.get_visible()
            assert not wf.pending_task(first)
            if before_id:notification("turn/started",{"turn":active_turn})
            win.recover_session()
            payload={"id":win.thread_id,"cwd":str(project),"status":{"type":"active"}}
            result("thread/resume",{"thread":payload})
            notification("turn/completed",{"turn":old_turn})
            result("thread/turns/list",{"data":[active_turn,old_turn]})
            assert win.busy and win.turn_id==later and win.stop_btn.get_sensitive()
            assert not win.can_steer() and not win.agents.can_launch()
            notification("turn/completed",{"turn":old_turn})
            assert win.busy and win.turn_id==later
            win.stop_turn()
            assert rpc.calls[-1][1:]==("turn/interrupt",{"threadId":win.thread_id,"turnId":later})
            result("turn/interrupt",{})
            notification("turn/completed",{"turn":{**active_turn,"status":"interrupted"}})
            assert not win.busy and not any(c["turn"] in (first,later) for c in wf.board["checkpoints"])
        # Disconnect a second time while Recheck is still reading history.
        win.session.begin_turn()
        notification("turn/started",{"turn":{"id":"between-a","status":"inProgress"}})
        win.disconnected();rpc=Transport();win.rpc=rpc;win.ready=True;win.recover_session()
        result("thread/resume",{"thread":payload})
        notification("thread/status/changed",{"status":{"type":"idle"}})
        notification("thread/status/changed",{"status":{"type":"active"}})
        result("thread/turns/list",{"data":[{"id":"between-a","status":"inProgress"}]})
        assert win.busy and not win.turn_id and rpc.calls[-1][1]=="thread/resume"
        newer={"id":"between-b","status":"inProgress"}
        notification("turn/started",{"turn":newer})
        win.disconnected();rpc=Transport();win.rpc=rpc;win.ready=True
        assert win.busy and win.session.pending_turns=={"between-a","between-b"}
        win.recover_session();result("thread/resume",{"thread":payload})
        result("thread/turns/list",{"data":[newer,{"id":"between-a","status":"completed"}]})
        assert win.turn_id=="between-b" and win.stop_btn.get_sensitive() and not win.can_steer()
        notification("turn/completed",{"turn":{**newer,"status":"completed"}})
        assert not win.busy and not any(c["turn"].startswith("between-") for c in wf.board["checkpoints"])
        print("PASS foreground delayed completions, status-only edge, interrupted Recheck, exact Stop and linked task isolation",flush=True)
        # The only evidence of B is an interactive request. No transient
        # unlock is permissible while A's delayed completion is dispatched.
        for i,method in enumerate(("item/commandExecution/requestApproval","item/tool/requestUserInput",
                                   "item/fileChange/requestApproval","item/permissions/requestApproval")):
            first=f"prior-{i}";later=f"early-{i}"
            win.session.begin_turn()
            notification("turn/started",{"turn":{"id":first,"status":"inProgress"}})
            win.active_sandbox_mode="read-only";win.active_approval_policy="on-request"
            message={"id":6000+i,"method":method,"params":{"threadId":win.thread_id,"turnId":later,
                     "itemId":"item","command":"echo fixture","cwd":str(project)}}
            win.handle_message({**message,"id":6100+i,"params":{**message["params"],"threadId":"elsewhere"}})
            assert win.turn_id==first and not win.session.unbound_activity
            win.handle_message(message)
            assert win.busy and not win.turn_id and win.session.unbound_activity
            assert not win.approvals and not win.questions and not win.can_steer()
            assert rpc.responses[-1]==(6000+i,("rejected" if i==1 else
                    {"permissions":{},"scope":"turn"} if i==3 else {"decision":"decline"}))
            old={"id":first,"status":"completed"};active={"id":later,"status":"inProgress"}
            for event,params in (("turn/completed",{"turn":old}),("turn/started",{"turn":active})):
                notification(event,params)
                assert win.busy and not win.agents.can_launch() and not win.project_list.get_sensitive()
                assert not win.session_list.get_sensitive() and not win.stop_btn.get_sensitive()
                assert not wf.pending_task(first)
            win.recover_session();result("thread/resume",{"thread":payload})
            result("thread/turns/list",{"data":[active,old]})
            assert win.turn_id==later and win.stop_btn.get_sensitive() and not win.can_steer()
            win.stop_turn();assert rpc.calls[-1][2]["turnId"]==later
            result("turn/interrupt",{})
            notification("turn/completed",{"turn":{**active,"status":"interrupted"}})
            assert not win.busy and not any(c["turn"] in (first,later) for c in wf.board["checkpoints"])
        print("PASS early approval, permission and question evidence, foreign-thread isolation and exact Stop",flush=True)

        idle_payload={**payload,"status":{"type":"idle"}}
        for outcome in ("failed","completed","inProgress"):
            ident="interrupted-recheck-"+outcome
            win.session.begin_turn()
            notification("turn/started",{"turn":{"id":ident,"status":"inProgress"}})
            win.disconnected();rpc=Transport();win.rpc=rpc;win.ready=True;win.recover_session()
            result("thread/resume",{"thread":payload})
            failure={"id":ident,"status":"failed","items":[]}
            notification("turn/completed",{"turn":{**failure,"error":{"message":"private fixture"}}})
            win.disconnected();rpc=Transport();win.rpc=rpc;win.ready=True
            assert wf.pending_outcomes(win.thread_id)=={ident:"failed"}
            assert "private fixture" not in wf.store.path.read_text()
            if outcome=="completed":
                # Pending checkpoint metadata must also work after a fresh selection.
                win.session.select(win.thread_id)
            win.recover_session()
            reported={**failure,"status":outcome}
            for attempt in range(1 if outcome=="failed" else 3):
                result("thread/resume",{"thread":payload if outcome=="inProgress" else idle_payload})
                assert win.busy and not win.can_steer()
                result("thread/turns/list",{"data":[reported]})
            if outcome!="failed":
                assert win.busy and not win.session.operation and not win.stop_btn.get_sensitive()
                assert not wf.pending_task(ident)
                win.recover_session();result("thread/resume",{"thread":idle_payload})
                result("thread/turns/list",{"data":[failure]})
            assert not win.busy
            wf.observe_history([reported])
            saved=[c for c in wf.board["checkpoints"] if c["turn"]==ident]
            if outcome=="failed":assert len(saved)==1 and ident+" · failed" in saved[0]["text"]
            else:assert not saved
        # A disputed terminal label on A cannot deny B its verified controls.
        win.session.begin_turn()
        live={"id":"valid-after-dispute","status":"inProgress","items":[]}
        notification("turn/started",{"turn":live})
        win.disconnected();rpc=Transport();win.rpc=rpc;win.ready=True;win.recover_session()
        result("thread/resume",{"thread":payload,"sandbox":{"type":"readOnly","networkAccess":False},
                                "approvalPolicy":"never","approvalsReviewer":"user"})
        result("thread/turns/list",{"data":[live,{"id":ident,"status":"completed"}]})
        assert win.turn_id==live["id"] and win.can_steer() and win.stop_btn.get_sensitive()
        notification("turn/completed",{"turn":{**live,"status":"completed"}})
        wait_for(lambda:any(c["turn"]==live["id"] and "Post-turn Git observation" in c["text"] for c in wf.board["checkpoints"]))
        print("PASS repeated foreground disconnect, consistent failure, disputed history and persisted checkpoint evidence",flush=True)
        # Paginated identities must protect both sides of a new launch. Load
        # history before linking the task, as a user would when resuming a chat.
        from workflow_model import link_task
        def set_fixture_thread(board,thread):
            next(t for t in board["tasks"] if t["id"]==task["id"])["thread"]=thread
        assert wf.mutate(lambda board:set_fixture_thread(board,""))
        retired={"id":"older-interrupted","status":"interrupted","items":[]}
        win.recover_session();result("thread/resume",{"thread":idle_payload})
        result("thread/turns/list",{"data":[{"id":"newer-saved","status":"completed"}],"nextCursor":"page-two"})
        win.load_history()
        result("thread/turns/list",{"data":[retired],"nextCursor":"page-three"})
        assert retired["id"] in win.session.finished
        win.load_history()
        result("thread/turns/list",{"data":[{"id":"invalid-batch","status":"completed"},{"id":"bad","status":"invalid"}]})
        assert "invalid-batch" not in win.session.finished and win.history.error
        assert wf.mutate(lambda board:link_task(board,task["id"],win.thread_id))
        for i,method in enumerate(("item/commandExecution/requestApproval","item/fileChange/requestApproval",
                                   "item/permissions/requestApproval","item/tool/requestUserInput")):
            ident=f"current-after-page-{i}"
            prompt.set_text("After page "+str(i));send_prompt()
            assert win.session.phase=="starting" and win.pending_submission
            stale={"id":8200+i,"method":method,"params":{"threadId":win.thread_id,
                   "turnId":retired["id"],"itemId":"old","command":"echo stale","cwd":str(project)}}
            win.handle_message(stale)
            notification("turn/completed",{"turn":retired})
            notification("turn/started",{"turn":{**retired,"status":"inProgress"}})
            assert win.busy and not win.turn_id and not win.stop_btn.get_sensitive()
            assert not win.project_list.get_sensitive() and not win.session_list.get_sensitive()
            assert not win.agents.can_launch() and win.pending_submission and win.prompt_text()=="After page "+str(i)
            assert not win.approvals and not win.questions and not wf.pending_task(retired["id"])
            result("turn/start",{"turn":{"id":ident,"status":"inProgress"}})
            win.handle_message({**stale,"id":8300+i})
            notification("turn/completed",{"turn":retired})
            assert win.turn_id==ident and win.stop_btn.get_sensitive() and win.can_steer()
            assert not win.approvals and not win.questions and wf.pending_task(ident)
            notification("turn/completed",{"turn":{"id":ident,"status":"completed"}})
            assert not win.busy
            wait_for(lambda:sum(c["turn"]==ident and "Post-turn Git observation" in c["text"] for c in wf.board["checkpoints"])==1)
            assert len([c for c in wf.board["checkpoints"] if c["turn"]==ident])==1
            assert not any(c["turn"]==retired["id"] for c in wf.board["checkpoints"])
        # Neither a completion of unknown origin nor an interactive request
        # may claim a submission before a start or an exact RPC reply.
        win.sandbox_dropdown.set_selected(0);win.approval_dropdown.set_selected(1)
        prompt.set_text("Unconfirmed submission");send_prompt()
        notification("turn/completed",{"turn":{"id":"not-loaded","status":"completed"}})
        live_request={"id":8500,"method":"item/commandExecution/requestApproval","params":{
            "threadId":win.thread_id,"turnId":"genuine","itemId":"live","command":"echo live","cwd":str(project)}}
        win.handle_message(live_request)
        assert not win.turn_id and not win.approvals and not win.stop_btn.get_sensitive() and win.busy
        result("turn/start",{"turn":{"id":"genuine","status":"inProgress"}})
        assert win.turn_id=="genuine" and 8500 in win.approvals
        win.decide_approval(8500,"decline")
        notification("turn/completed",{"turn":{"id":"genuine","status":"completed"}})
        assert not any(c["turn"]=="not-loaded" for c in wf.board["checkpoints"])
        wait_for(lambda:any(c["turn"]=="genuine" and "Post-turn Git observation" in c["text"] for c in wf.board["checkpoints"]))
        # A stale start and request for a known finished ID must not even
        # require it to appear in a later, independently verified live page.
        prompt.set_text("Resume known task");send_prompt()
        current={"id":"known-on-resume","status":"inProgress","items":[]}
        result("turn/start",{"turn":current})
        win.disconnected();rpc=Transport();win.rpc=rpc;win.ready=True;win.recover_session()
        notification("turn/started",{"turn":{**retired,"status":"inProgress"}})
        win.handle_message({**live_request,"id":8501,"params":{**live_request["params"],"turnId":retired["id"]}})
        result("thread/resume",{"thread":payload,"sandbox":{"type":"readOnly","networkAccess":False},
                                "approvalPolicy":"on-request","approvalsReviewer":"user"})
        result("thread/turns/list",{"data":[current],"nextCursor":"another-page"})
        assert win.turn_id==current["id"] and win.can_steer() and not win.approvals
        assert rpc.responses.count((8501,{"decision":"decline"}))==1
        notification("turn/completed",{"turn":{**current,"status":"completed"}})
        wait_for(lambda:any(c["turn"]==current["id"] and "Post-turn Git observation" in c["text"] for c in wf.board["checkpoints"]))
        # Conflicting terminal acknowledgement and buffered completion.
        prompt.set_text("Ambiguous result");send_prompt()
        disputed={"id":"launch-dispute","status":"failed"}
        notification("turn/completed",{"turn":disputed})
        result("turn/start",{"turn":{**disputed,"status":"completed"}})
        assert win.busy and not win.turn_id and win.reconnect_btn.get_visible()
        win.recover_session();result("thread/resume",{"thread":idle_payload})
        result("thread/turns/list",{"data":[disputed]})
        assert not win.busy and not any(c["turn"]==disputed["id"] for c in wf.board["checkpoints"])
        assert win.prompt_text()=="Ambiguous result"
        prompt.set_text("")
        print("PASS history evidence across late completions, all request types, start acknowledgements and task ownership",flush=True)
        # Unopened history. Neither a plausible notice nor a request owns a
        # launch. Exercise both sides of the response with real GTK controls.
        def assert_locked(draft):
            assert win.busy and not win.agents.can_launch() and not win.new_btn.get_sensitive()
            assert not win.project_list.get_sensitive() and not win.session_list.get_sensitive()
            assert not win.stop_btn.get_sensitive() and not win.can_steer() and not win.send_btn.get_sensitive()
            before=len(rpc.calls);win.stop_turn();win.send_prompt()
            assert len(rpc.calls)==before and win.prompt_text()==draft
        for i,method in enumerate(("item/commandExecution/requestApproval","item/fileChange/requestApproval",
                                   "item/permissions/requestApproval","item/tool/requestUserInput")):
            old={"id":f"unopened-{i}","status":"interrupted"}
            new={"id":f"acknowledged-{i}","status":"inProgress"}
            assert old["id"] not in win.session.finished
            draft=f"Deliver once {i}"
            prompt.set_text(draft);send_prompt()
            if i%2==0:notification("turn/started",{"turn":{**old,"status":"inProgress"}})
            assert_locked(draft)
            stale={**live_request,"id":8800+i,"method":method,"params":{**live_request["params"],"turnId":old["id"]}}
            win.handle_message(stale)
            notification("thread/status/changed",{"status":{"type":"active"}})
            if i%2==0:notification("turn/completed",{"turn":old})
            if i!=1:notification("turn/started",{"turn":new})
            if i==0:
                notification("item/agentMessage/delta",{"turnId":new["id"],"itemId":"pre","delta":"Early valid delta"})
                notification("item/completed",{"turnId":new["id"],"item":{"id":"pre","type":"agentMessage","text":"Early valid delta"}})
            if i==3:notification("turn/completed",{"turn":{**new,"status":"completed"}})
            assert_locked(draft)
            assert win.pending_submission and not win.turn_id and not wf.pending_task(old["id"]) and not wf.pending_task(new["id"])
            assert not any(c["turn"]==old["id"] for c in wf.board["checkpoints"])
            result("turn/start",{"turn":new})
            assert_locked(draft)
            head={**new,"status":"completed"} if i==3 else new
            if i==1:
                page={"data":[head]+[{"id":f"prior-item-{j}","status":"completed"} for j in range(11)],
                      "nextCursor":"older-request"}
                result("thread/turns/list",page)
                assert_locked(draft)
                assert rpc.calls[-1][2]["cursor"]=="older-request"
                result("thread/turns/list",{"data":[old]})
                assert_locked(draft)
                result("thread/turns/list",page)
            else:
                result("thread/turns/list",{"data":[head,old]})
            assert not win.pending_submission and not win.prompt_text() and not win.approvals and not win.questions
            expected=("rejected" if i==3 else {"permissions":{},"scope":"turn"} if i==2 else {"decision":"decline"})
            assert rpc.responses.count((8800+i,expected))==1
            if i==0:assert names(win.buffer).count("Early valid delta")==1
            if i!=3:
                if i==1:notification("turn/started",{"turn":new})
                if i==0:
                    notification("turn/started",{"turn":{**old,"status":"inProgress"}})
                    win.handle_message({**stale,"id":8899})
                    assert rpc.responses[-1]==(8899,{"decision":"decline"})
                assert win.turn_id==new["id"] and win.can_steer() and win.stop_btn.get_sensitive()
                assert wf.pending_task(new["id"]) and not wf.pending_task(old["id"])
                notification("turn/completed",{"turn":{**new,"status":"completed"}})
            assert not win.busy
            wait_for(lambda:any(c["turn"]==new["id"] and "Post-turn Git observation" in c["text"] for c in wf.board["checkpoints"]))
            assert [c["turn"] for c in wf.board["checkpoints"] if c["turn"] in (old["id"],new["id"])]==[new["id"]]
        print("PASS provisional launch, unopened stale starts and requests, early output, fast finish and exact checkpoints",flush=True)

        # A later unseen turn cannot inherit the task from an idle thread.
        stray={"id":"external-after-ack","status":"inProgress"}
        notification("turn/started",{"turn":stray})
        assert win.busy and win.stop_btn.get_sensitive() and not win.can_steer() and not wf.pending_task(stray["id"])
        notification("turn/completed",{"turn":{**stray,"status":"completed"}})
        assert not win.busy and not any(c["turn"]==stray["id"] for c in wf.board["checkpoints"])

        def resume_active():
            result("thread/resume",{"thread":{"id":win.thread_id,"cwd":str(project),"status":{"type":"active"}},
                                     "approvalPolicy":"on-request","approvalsReviewer":"user",
                                     "sandbox":{"type":"readOnly","networkAccess":False}})
        # B completed before its launch reply, but C has already started.
        launched={"id":"mid-launch","status":"inProgress"}
        ended={**launched,"status":"completed"}
        newer={"id":"during-ack","status":"inProgress"}
        prompt.set_text("Do not replay");send_prompt()
        notification("turn/started",{"turn":launched})
        notification("turn/completed",{"turn":ended})
        notification("turn/started",{"turn":newer})
        result("turn/start",{"turn":launched})
        assert_locked("Do not replay")
        result("thread/turns/list",{"data":[newer,ended]})
        assert_locked("Do not replay")
        assert win.reconnect_btn.get_visible()
        win.recover_session();resume_active()
        result("thread/turns/list",{"data":[newer,ended]})
        assert win.turn_id==newer["id"] and win.stop_btn.get_sensitive() and not win.can_steer()
        notification("turn/completed",{"turn":{**newer,"status":"interrupted"}})
        assert not win.busy and win.prompt_text()=="Do not replay"
        assert not any(c["turn"] in (launched["id"],newer["id"]) for c in wf.board["checkpoints"])
        prompt.set_text("");win.cancel_pending()
        print("PASS newer activity before launch acknowledgement, unsolicited starts and unowned execution isolation",flush=True)
        def fail_verification(mode):
            rid,method,params=rpc.calls[-1]
            assert method=="thread/turns/list" and params["threadId"]==win.thread_id
            if mode=="rpc":error(method)
            elif mode=="timeout":
                GLib.source_remove(win.pending[rid].timeout);win.pending[rid].timeout=0
                win.request_timeout(rid,win.transport_generation)
                win.handle_message({"id":rid,"result":{"data":[new]}})
            else:result(method,{"threadId":"other-thread","data":[new]})
            assert win.session.verification_required and win.reconnect_btn.get_visible() and win.reconnect_btn.get_sensitive()
        for mode in ("rpc","timeout","foreign"):
            old={"id":"prior-"+mode,"status":"interrupted"}
            new={"id":"now-"+mode,"status":"inProgress"}
            prompt.set_text("Original task");send_prompt()
            result("turn/start",{"turn":{**old,"status":"inProgress"}})
            assert wf.pending_task(old["id"])
            win.disconnected();rpc=Transport();win.rpc=rpc;win.ready=True;win.recover_session()
            resume_active();fail_verification(mode)
            draft="Keep this draft "+mode
            prompt.set_text(draft);assert_locked(draft)
            notification("turn/started",{"turn":{**old,"status":"inProgress"}})
            assert_locked(draft)
            notification("turn/completed",{"turn":old})
            assert_locked(draft)
            assert not any(c["turn"]==old["id"] for c in wf.board["checkpoints"])
            assert wf.pending_outcomes(win.thread_id).get(old["id"])=="interrupted"
            win.recover_session();resume_active()
            result("thread/turns/list",{"data":[new,old]})
            assert win.busy and win.turn_id==new["id"] and win.stop_btn.get_sensitive() and not win.can_steer()
            win.stop_turn();assert rpc.calls[-1][2]["turnId"]==new["id"]
            error("turn/interrupt");assert_locked(draft)
            assert win.reconnect_btn.get_visible()
            win.recover_session();resume_active()
            result("thread/turns/list",{"data":[new,old]})
            assert win.stop_btn.get_sensitive() and not win.can_steer()
            notification("turn/completed",{"turn":{**new,"status":"interrupted"}})
            assert not win.busy and win.prompt_text()==draft
            assert not any(c["turn"] in (new["id"],old["id"]) for c in wf.board["checkpoints"])
            prompt.set_text("");win.cancel_pending()
        print("PASS failed verification, stale Stop, delayed completion, withheld checkpoint and exact recovery",flush=True)
        # An unrelated approval can be the first sign of a newer turn. The
        # two orders where we only see it after completion may already be idle.
        orders=[p for p in permutations(("request","completion","reply")) if p[-1]!="request"]
        methods=("item/commandExecution/requestApproval","item/fileChange/requestApproval",
                 "item/permissions/requestApproval","item/tool/requestUserInput")
        for ix,(method,order) in enumerate((m,p) for m in methods for p in orders):
            launched={"id":f"buffer-launch-{ix}","status":"inProgress"}
            ended=dict(launched,status="completed")
            newer={"id":f"buffer-next-{ix}","status":"inProgress"}
            draft=f"Submission {ix}"
            prompt.set_text(draft);send_prompt()
            req={**live_request,"id":12000+ix,"method":method,
                 "params":{**live_request["params"],"threadId":win.thread_id,"turnId":newer["id"]}}
            for event in order:
                if event=="request":win.handle_message(req)
                elif event=="completion":notification("turn/completed",{"turn":ended})
                else:result("turn/start",{"turn":launched})
                assert win.busy and not win.agents.can_launch() and not win.project_list.get_sensitive(),(ix,order,event)
                assert not win.session_list.get_sensitive() and not win.send_btn.get_sensitive()
                if order[0]!="reply":assert_locked(draft)
                assert not any(c["turn"] in (launched["id"],newer["id"]) for c in wf.board["checkpoints"])
            if order[0]!="reply":
                if ix==0:error("thread/turns/list")
                else:result("thread/turns/list",{"data":[newer,ended]})
            assert win.reconnect_btn.get_visible() and not win.can_steer() and not win.stop_btn.get_sensitive()
            assert not win.approvals and not win.questions
            assert sum(i==req["id"] for i,_ in rpc.responses)==1
            win.recover_session();resume_active()
            result("thread/turns/list",{"data":[newer,ended]})
            assert win.turn_id==newer["id"] and win.stop_btn.get_sensitive() and not win.can_steer()
            notification("turn/completed",{"turn":dict(newer,status="interrupted")})
            assert not win.busy and not any(c["turn"] in (launched["id"],newer["id"]) for c in wf.board["checkpoints"])
            prompt.set_text("");win.cancel_pending()
        print("PASS all four early request types in four launch orders, including a failed history check",flush=True)

        # D15. A resolved request is still proof the earlier turn ran.
        launched={"id":"request-first","status":"inProgress","items":[]}
        newer=dict(launched,id="replacement-after-idle")
        prompt.set_text("Verify replacement");send_prompt()
        scope={"threadId":win.thread_id,"turnId":launched["id"]}
        win.handle_message({**live_request,"id":19642,"params":{**live_request["params"],**scope}})
        notification("serverRequest/resolved",{**scope,"requestId":19642})
        for state in ("idle","active"):notification("thread/status/changed",{"status":{"type":state}})
        result("turn/start",{"turn":launched})
        assert_locked("Verify replacement")
        assert not win.approvals and win.reconnect_btn.is_sensitive() and win.reconnect_btn.get_visible()
        win.reconnect_btn.emit("clicked");resume_active()
        result("thread/turns/list",{"data":[newer,dict(launched,status="completed")]})
        assert win.stop_btn.is_sensitive() and not win.can_steer()
        win.stop_btn.emit("clicked")
        assert rpc.calls[-1][1]=="turn/interrupt" and rpc.calls[-1][2]["turnId"]==newer["id"]
        result("turn/interrupt",{})
        notification("turn/completed",{"turn":dict(newer,status="interrupted")})
        assert not win.busy and not any(c["turn"] in (launched["id"],newer["id"]) for c in wf.board["checkpoints"])
        prompt.set_text("");win.cancel_pending()
        print("PASS D15 resolved launch request requires Recheck before Stop can target the replacement",flush=True)

        # Exercise identical delivery orders through both sets of real controls.
        stop_orders=list(permutations(("error","completion","rejection")))
        def reject_interrupt(thread,live,order):
            rid,method,params=rpc.calls[-1]
            assert method=="turn/interrupt" and params=={"threadId":thread,"turnId":live["id"]}
            failed=dict(live,status="failed")
            for event in order:
                if event=="error":
                    notification("error",{"threadId":thread,"turnId":live["id"],"willRetry":False,"error":{"message":"Fixture failure"}})
                elif event=="completion":notification("turn/completed",{"threadId":thread,"turn":failed})
                else:win.handle_message({"id":rid,"error":{"message":"Active turn mismatch"}})
                assert win.busy and not win.agents.can_launch() and not win.project_list.get_sensitive(),(order,event)
                assert not any(c["turn"]==live["id"] for c in wf.board["checkpoints"])
            return failed
        for ix,order in enumerate(stop_orders):
            live={"id":f"stop-primary-{ix}","status":"inProgress"}
            other={"id":f"next-primary-{ix}","status":"inProgress"}
            prompt.set_text("Stop order fixture");send_prompt()
            result("turn/start",{"turn":live})
            assert wf.pending_task(live["id"])
            win.stop_turn()
            failed=reject_interrupt(win.thread_id,live,order)
            assert win.reconnect_btn.get_visible() and not win.can_steer() and not win.stop_btn.get_sensitive()
            win.recover_session();resume_active()
            result("thread/turns/list",{"data":[other,failed]})
            assert win.turn_id==other["id"] and win.stop_btn.get_sensitive() and not win.can_steer()
            notification("turn/completed",{"turn":dict(other,status="interrupted")})
            assert not win.busy and not any(c["turn"] in (live["id"],other["id"]) for c in wf.board["checkpoints"])
        print("PASS foreground Stop in all six orders of error, completion and rejected interrupt",flush=True)
        # Successful Stop is also order-independent. A duplicate must not
        # checkpoint twice or let another operation consume the first reply.
        live={"id":"confirmed-stop","status":"inProgress"}
        prompt.set_text("Stop cleanly");send_prompt()
        result("turn/start",{"turn":live})
        win.stop_turn()
        for _ in range(2):
            notification("turn/completed",{"turn":dict(live,status="interrupted")})
            assert win.busy and not win.stop_btn.get_sensitive() and not win.can_steer()
            assert not any(c["turn"]==live["id"] for c in wf.board["checkpoints"])
        result("turn/interrupt",{})
        wait_for(lambda:any(c["turn"]==live["id"] and "Post-turn Git observation" in c["text"] for c in wf.board["checkpoints"]))
        assert not win.busy and sum(c["turn"]==live["id"] for c in wf.board["checkpoints"])==1
        print("PASS foreground Stop confirms an early completion exactly once",flush=True)

        # The launch reply arrives, but the verification page is lost. A
        # subsequent request still counts, even though the connection closes.
        live={"id":"scan-live","status":"inProgress"}
        prior={"id":"scan-old","status":"interrupted"}
        other={"id":"scan-next","status":"inProgress"}
        prompt.set_text("Keep on disconnect");send_prompt()
        def during_scan(rid,turn):
            win.handle_message({**live_request,"id":rid,"params":{**live_request["params"],"threadId":win.thread_id,"turnId":turn["id"]}})
        during_scan(14001,prior)
        result("turn/start",{"turn":live})
        assert rpc.calls[-1][1]=="thread/turns/list"
        during_scan(14002,other)
        intervening={"id":"scan-intermediate","status":"inProgress"}
        notification("turn/started",{"turn":intervening})
        win.disconnected();rpc=Transport();win.rpc=rpc;win.ready=True
        assert {t["id"] for t in (live,prior,other,intervening)}<=win.session.pending_turns
        assert_locked("Keep on disconnect")
        win.recover_session();resume_active()
        result("thread/turns/list",{"data":[other,dict(intervening,status="interrupted"),dict(live,status="completed"),prior]})
        assert win.turn_id==other["id"] and win.stop_btn.get_sensitive() and not win.can_steer() and not rpc.responses
        notification("turn/completed",{"turn":dict(other,status="interrupted")})
        assert not win.busy and win.prompt_text()=="Keep on disconnect"
        assert not any(c["turn"] in (live["id"],other["id"],prior["id"]) for c in wf.board["checkpoints"])
        prompt.set_text("");win.cancel_pending()
        print("PASS interrupted launch verification preserves draft and withholds unowned execution controls",flush=True)
        def recovery_request_pair(tag,rid):
            active={"id":tag,"status":"inProgress","items":[]}
            win.sandbox_dropdown.set_selected(0);win.approval_dropdown.set_selected(1)
            prompt.set_text("Recovery fixture "+tag);send_prompt()
            result("turn/start",{"turn":active})
            scope={"threadId":win.thread_id,"turnId":tag}
            approval={**live_request,"id":rid,"params":{**live_request["params"],**scope}}
            question={"id":rid+1,"method":"item/tool/requestUserInput","params":{**scope,"isBlocking":True,
                      "questions":[{"id":"secret","header":"Input","question":"Test value",
                                    "isOther":True,"isSecret":True,"options":None}]}}
            win.handle_message(approval);win.handle_message(question)
            assert wf.pending_task(tag) and rid in win.approvals
            field=win.questions[rid+1]["card"].fields["secret"][2]
            field.set_text("temporary-fixture-only")
            return active,approval,question,field

        # Retire visible and queued decisions immediately on the same connection.
        # A subsequent history error or timeout cannot resurrect their controls.
        for ix,mode in enumerate(("resume","rpc","timeout","foreign")):
            rid=15000+10*ix
            active,approval,question,field=recovery_request_pair("resolve-"+mode,rid)
            scope={"turnId":active["id"]}
            before=len(rpc.responses)
            win.stop_turn();error("turn/interrupt")
            win.recover_session()
            if mode!="resume":resume_active()
            notification("serverRequest/resolved",{"turnId":"elsewhere","requestId":rid})
            notification("serverRequest/resolved",{"threadId":"elsewhere","requestId":rid+1})
            assert rid in win.approvals and rid+1 in win.questions
            queued=[{**approval,"id":rid+2},{**question,"id":rid+3}]
            for msg in queued:win.handle_message(msg)
            for offset in range(4):
                params={"requestId":rid+offset}
                if offset%2==0:params.update(scope)
                notification("serverRequest/resolved",params)
            assert not win.approvals and not win.questions and field.get_text()==""
            if mode=="resume":error("thread/resume")
            else:fail_verification(mode)
            assert win.busy and not win.can_steer() and len(rpc.responses)==before
            win.recover_session();resume_active()
            for msg in [approval,question,*queued]:win.handle_message(msg)
            result("thread/turns/list",{"data":[active]})
            for msg in [approval,question,*queued]:win.handle_message(msg)
            assert win.can_steer() and win.stop_btn.get_sensitive() and not win.approvals and not win.questions
            assert len(rpc.responses)==before
            notification("turn/completed",{"turn":dict(active,status="completed")})
            assert not win.busy
            win.cancel_pending()
        print("PASS resolved foreground decisions, secret erasure, four Recheck failures and duplicate delivery",flush=True)

        # History, not the order of the launch reply and an unrelated request,
        # decides whether the original assignment and its controls may return.
        for ix,method in enumerate((*methods,"turn/started")):
            rid=15100+10*ix
            active,approval,question,field=recovery_request_pair(f"known-assignment-{ix}",rid)
            old={"id":f"unseen-older-{ix}","status":"interrupted"}
            prior_token=win.approvals[rid]["token"]
            if method=="turn/started":notification(method,{"turn":dict(old,status="inProgress")})
            else:
                win.handle_message({**approval,"id":rid+2,"method":method,
                                    "params":{**approval["params"],"turnId":old["id"]}})
                assert sum(i==rid+2 for i,_ in rpc.responses)==1
            assert_locked("")
            assert win.reconnect_btn.get_visible() and wf.pending_task(active["id"])
            assert rid in win.approvals and rid+1 in win.questions and not win.can_answer_questions(rid+1)
            before=len(rpc.responses)
            win.handle_message(approval);win.handle_message(question)
            win.decide_approval(rid,"accept",prior_token);win.answer_questions(rid+1,{},skip=True)
            assert len(rpc.responses)==before and field.get_text()=="temporary-fixture-only"
            if ix==0:
                win.recover_session();resume_active();fail_verification("rpc")
                assert_locked("")
                win.recover_session()
                result("thread/resume",{"thread":payload,"approvalPolicy":"never","approvalsReviewer":"user",
                       "sandbox":{"type":"readOnly","networkAccess":False}})
                result("thread/turns/list",{"data":[active,old]})
                assert win.stop_btn.get_sensitive() and not win.can_answer_questions(rid+1)
                assert not win.approval_rows.get_sensitive() and win.reconnect_btn.get_visible()
            win.recover_session();resume_active()
            if ix==1:
                page={"data":[active]+[{"id":f"earlier-confirmed-{j}","status":"completed"} for j in range(11)],
                      "nextCursor":"old-assignment"}
                result("thread/turns/list",page)
                assert rpc.calls[-1][2]["cursor"]=="old-assignment"
                assert_locked("")
                result("thread/turns/list",{"data":[old]})
                assert_locked("")
                result("thread/turns/list",page)
            else:result("thread/turns/list",{"data":[active,old]})
            assert win.turn_id==active["id"] and win.stop_btn.get_sensitive() and not win.can_steer()
            assert wf.pending_task(active["id"]) and not wf.pending_task(old["id"])
            assert win.can_answer_questions(rid+1) and field.get_text()=="temporary-fixture-only"
            win.decide_approval(rid,"accept",prior_token)
            assert len(rpc.responses)==before and rid in win.approvals
            win.decide_approval(rid,"decline");win.answer_questions(rid+1,{},skip=True)
            assert win.can_steer() and len(rpc.responses)==before+2 and not field.get_text()
            notification("turn/completed",{"turn":dict(active,status="completed")})
            assert not win.busy
            assert [c["turn"] for c in wf.board["checkpoints"] if c["turn"] in (active["id"],old["id"])]==[active["id"]]
            win.cancel_pending()
        print("PASS post-ack stale requests and starts preserve assignment, policy, answers and one checkpoint",flush=True)

        for ix,newer in enumerate((False,True)):
            rid=15200+ix*10
            active,approval,question,field=recovery_request_pair(f"held-completion-{ix}",rid)
            other={"id":f"independent-{ix}","status":"completed"}
            win.handle_message({**approval,"id":rid+2,"params":{**approval["params"],"turnId":other["id"]}})
            terminal=dict(active,status="completed",items=[])
            notification("turn/completed",{"turn":terminal})
            assert_locked("")
            assert not any(c["turn"]==active["id"] for c in wf.board["checkpoints"])
            win.recover_session();result("thread/resume",{"thread":idle_payload})
            result("thread/turns/list",{"data":[other,terminal] if newer else [terminal,other]})
            assert not win.busy and not field.get_text() and not win.approvals and not win.questions
            assert sum(c["turn"]==active["id"] for c in wf.board["checkpoints"])==int(not newer)
            assert not wf.pending_task(active["id"])
            win.cancel_pending()
        print("PASS held foreground completion requires newest verified assignment even when both turns ended",flush=True)
        # Reopen before Recheck. Only the persisted identities and history
        # are available after transport loss. The cards and answers must be gone.
        for ix,newer in enumerate((True,False)):
            rid=15300+ix*10
            live,req,question,field=recovery_request_pair(f"reload-held-{ix}",rid)
            other={"id":f"independent-reload-{ix}","status":"completed","items":[]}
            win.handle_message({**req,"id":rid+2,"params":{**req["params"],"turnId":other["id"]}})
            end=dict(live,status="completed",items=[])
            notification("turn/completed",{"turn":end})
            assert other["id"] in wf.pending_verifications(win.thread_id)[live["id"]]
            assert "temporary-fixture-only" not in wf.store.path.read_text()
            win.disconnected();win.session.select(win.thread_id);wf.board=wf.store.load()
            assert not field.get_text() and not win.approvals and not win.questions
            rpc=Transport();win.rpc=rpc;win.ready=True;win.recover_session()
            result("thread/resume",{"thread":idle_payload})
            assert_locked("")
            history=[other,end] if newer else [end,other]
            result("thread/turns/list",{"data":history})
            wf.observe_history(history)
            assert not win.busy and not wf.pending_task(live["id"])
            assert sum(c["turn"]==live["id"] for c in wf.board["checkpoints"])==int(not newer)
            win.cancel_pending()
        print("PASS held foreground ownership across workflow reload with no stored answers",flush=True)
        def approval_turn(tag,items=()):
            active={"id":"approval-"+tag,"status":"inProgress","items":list(items)}
            win.sandbox_dropdown.set_selected(0);win.approval_dropdown.set_selected(1)
            prompt.set_text("Review "+tag);send_prompt();result("turn/start",{"turn":active})
            assert win.can_steer() and win.session.bound_policy==(active["id"],("read-only","on-request"))
            return active
        def close_approval_turn(active):
            notification("turn/completed",{"turn":dict(active,status="completed")})
            assert not win.busy and not win.session.bound_policy
            win.cancel_pending()
        for ix,case in enumerate(("empty","pending","resolved","buffered")):
            active=approval_turn(case)
            rid=19400+ix
            scope={"threadId":win.thread_id,"turnId":active["id"]}
            msg={**live_request,"id":rid,"params":{**live_request["params"],**scope}}
            if case in ("pending","resolved"):win.handle_message(msg)
            win.stop_turn();error("turn/interrupt");win.recover_session()
            if case=="resolved":notification("serverRequest/resolved",{**scope,"requestId":rid})
            if case=="buffered":win.handle_message(msg)
            result("thread/resume",{"thread":{"id":win.thread_id,"cwd":str(project),"status":{"type":"active"}},
                "sandbox":{"type":"workspaceWrite","networkAccess":False,"writableRoots":[str(project)]},
                "approvalsReviewer":"user","approvalPolicy":"on-request"})
            result("thread/turns/list",{"data":[active]})
            assert not win.session.execution.can_interact and not win.can_steer()
            assert win.stop_btn.get_sensitive() and win.reconnect_btn.get_visible() and win.reconnect_btn.get_sensitive()
            if case=="pending":
                token=win.approvals[rid]["token"]
                win.decide_approval(rid,"accept",token);assert rid in win.approvals
            else:assert rid not in win.approvals
            win.recover_session();resume_active();result("thread/turns/list",{"data":[active]})
            if case=="pending":win.decide_approval(rid,"decline")
            assert win.can_steer() and not win.reconnect_btn.get_visible()
            close_approval_turn(active)
        print("PASS bound permissions keep Stop and Recheck available across four decision queue states",flush=True)

        active=approval_turn("duplicates")
        win.stop_turn();error("turn/interrupt");win.recover_session();resume_active()
        scope={"threadId":win.thread_id,"turnId":active["id"],"itemId":"rejected"}
        duplicates=[{**live_request,"id":19420,"params":{**live_request["params"],**scope}},
                    {"id":19421,"method":"item/fileChange/requestApproval","params":scope},
                    {"id":19422,"method":"item/tool/requestUserInput","params":{**scope,"isBlocking":True,
                     "questions":[{"id":"fixture","header":"Input","question":"Test value","isOther":True,"options":None}]}},
                    {"id":19423,"method":"item/permissions/requestApproval","params":scope}]
        for msg in duplicates:win.handle_message(msg)
        error("thread/turns/list")
        win.recover_session();resume_active()
        for msg in duplicates:win.handle_message(msg)
        result("thread/turns/list",{"data":[active]})
        for msg in duplicates:
            win.handle_message(msg)
            assert sum(i==msg["id"] for i,v in rpc.responses)==1
        assert not win.questions and not win.approvals and win.can_steer()
        close_approval_turn(active)
        print("PASS one reply per rejected decision through failed verification and replay",flush=True)

        def patch_item(content):
            return {"id":"file-op","type":"fileChange","status":"inProgress",
                    "changes":[{"path":"demo.txt","diff":"@@ fixture +"+content,"kind":{"type":"add"}}]}
        for ix,mode in enumerate(("rpc","timeout","foreign")):
            active=approval_turn("patch-"+mode)
            scope={"threadId":win.thread_id,"turnId":active["id"],"itemId":"file-op"}
            rid=19430+ix
            notification("item/started",{**scope,"item":patch_item("ORIGINAL")})
            win.handle_message({"id":rid,"method":"item/fileChange/requestApproval","params":scope})
            card=win.approvals[rid];old=card["token"]
            assert card["accept"] and "ORIGINAL" in card["preview"]
            win.stop_turn();error("turn/interrupt");win.recover_session();resume_active()
            assert rpc.calls[-1][2]["itemsView"]=="notLoaded"
            notification("item/fileChange/patchUpdated",{**scope,"changes":patch_item("REVISED")["changes"]})
            assert old is not card["token"] and not card["accept"] and "ORIGINAL" not in card["preview"]
            fail_verification(mode)
            for items,valid in (([],False),([patch_item("ORIGINAL")],False),([patch_item("REVISED")],True)):
                win.recover_session();resume_active()
                if valid:
                    head={"data":[dict(active,items=[],itemsView="notLoaded")],"itemsRevision":"same"}
                    result("thread/turns/list",head)
                    assert not card["accept"] and not win.session.execution.can_interact
                    result("thread/items/list",{"data":[{"turnId":active["id"],"item":items[0]}]})
                    assert not card["accept"] and not win.session.execution.can_interact
                    result("thread/turns/list",head)
                else:
                    result("thread/turns/list",{"data":[dict(active,items=items)]})
                if not valid:
                    assert not card["accept"] and win.reconnect_btn.get_visible()
            assert card["accept"] and "REVISED" in card["preview"] and "ORIGINAL" not in card["preview"]
            before=len(rpc.responses)
            win.decide_approval(rid,"accept",old);win.decide_approval(rid,"accept")
            assert len(rpc.responses)==before and rid in win.approvals
            win.decide_approval(rid,"decline",card["token"]);assert rid not in win.approvals
            close_approval_turn(active)
        print("PASS revised foreground patches invalidate callbacks across history errors, timeouts and foreign replies",flush=True)
        # A bad live event must revoke an already visible card and its old
        # callback. A valid live replay alone cannot establish fresh evidence.
        active=approval_turn("nested-scope")
        scope={"threadId":win.thread_id,"turnId":active["id"],"itemId":"file-op"}
        before=len(rpc.responses)
        notification("item/started",{**scope,"item":patch_item("KNOWN")})
        win.handle_message({"id":19470,"method":"item/fileChange/requestApproval","params":scope})
        card=win.approvals[19470];token=card["token"]
        assert card["accept"] and "KNOWN" in card["preview"]
        notification("item/started",{**scope,"item":dict(patch_item("FOREIGN"),turnId="wrong")})
        assert not card["accept"] and card["token"] is not token and win.reconnect_btn.get_visible()
        assert "FOREIGN" not in card["preview"] and "KNOWN" not in card["preview"]
        notification("item/started",{**scope,"item":patch_item("CURRENT")})
        win.decide_approval(19470,"accept",token)
        assert not card["accept"] and len(rpc.responses)==before
        win.recover_session();resume_active()
        result("thread/turns/list",{"data":[dict(active,items=[])]})
        assert not card["accept"] and win.reconnect_btn.get_visible()
        win.recover_session();resume_active()
        result("thread/turns/list",{"data":[dict(active,items=[patch_item("CURRENT")])]})
        assert card["accept"] and "CURRENT" in card["preview"]
        win.decide_approval(19470,"accept",token)
        assert len(rpc.responses)==before
        win.decide_approval(19470,"decline",card["token"])
        close_approval_turn(active)
        print("PASS D10 foreground approval revoked until scoped recovery, stale callback remains inert",flush=True)
        # D10 and D13 share the same visible controls. Keep prior buttons
        # alive so a delayed click exercises the original signal handler.
        def approve_once(rows):
            button,=[b for b in widgets(rows,Gtk.Button) if b.get_label()=="Approve once"]
            return button

        def replay_command_request(thread,turn,cwd,rows,pending,base):
            # Same connection and request ID. An identical repeat keeps the
            # original button valid. A conflicting repeat must retire it.
            for ix,changed in enumerate((False,True)):
                rid=base+ix
                params={"threadId":thread,"turnId":turn,"itemId":f"repeat-{rid}",
                        "command":"echo fixture","cwd":cwd}
                request={"id":rid,"method":"item/commandExecution/requestApproval","params":params}
                before=len(rpc.responses)
                win.handle_message(request)
                original=approve_once(rows)
                assert original.is_sensitive()
                win.handle_message(dict(request,params=dict(params)))
                assert rid in pending and len(rpc.responses)==before
                if changed:
                    other=dict(request,params=dict(params,command="echo changed"))
                    win.handle_message(other)
                    original.emit("clicked")
                    win.handle_message(request)
                    win.handle_message(other)
                    assert rpc.responses[before:] in ([(rid,"rejected")],[(rid,{"decision":"decline"})])
                else:
                    original.emit("clicked")
                    win.handle_message(request)
                    assert rpc.responses[before:]==[(rid,{"decision":"accept"})]
                assert rid not in pending and not any(b.get_label()=="Approve once" for b in widgets(rows,Gtk.Button))

        def command_buttons(thread,turn,cwd,rows,recheck,reply,base):
            for ix,case in enumerate(("ownership","command","cwd")):
                rid=base+ix
                scope={"threadId":thread,"turnId":turn,"itemId":"operation-"+case}
                expected={"id":scope["itemId"],"status":"inProgress","type":"commandExecution",
                          "command":"echo fixture","cwd":cwd}
                before=len(rpc.responses)
                if case=="cwd":
                    notification("item/started",{**scope,"item":expected})
                win.handle_message({"id":rid,"method":"item/commandExecution/requestApproval",
                                    "params":{**scope,"command":expected["command"],"cwd":cwd}})
                original=approve_once(rows)
                assert original.is_sensitive()
                mismatch={"ownership":{"turnId":"foreign"},"command":{"command":"echo other"},
                          "cwd":{"cwd":cwd+"/elsewhere"}}[case]
                notification("item/started",{**scope,"item":{**expected,**mismatch}})
                disabled=approve_once(rows)
                original.emit("clicked")
                assert len(rpc.responses)==before and not disabled.is_sensitive(),case

                # A matching ID alone cannot authorise a different operation,
                # a different command or directory, or a completed item.
                for wrong in (dict(patch_item("UNRELATED"),id=expected["id"]),
                              dict(id=expected["id"],type="agentMessage",text="Unrelated"),
                              dict(expected,command="echo other"),dict(expected,cwd=cwd+"/elsewhere"),
                              dict(expected,status="completed")):
                    assert recheck.get_visible() and recheck.is_sensitive(),case
                    recheck.emit("clicked")
                    reply(wrong)
                    blocked=approve_once(rows)
                    blocked.emit("clicked")
                    assert len(rpc.responses)==before and not blocked.is_sensitive(),(case,wrong["type"])

                # An earlier history request cannot clear a newer conflict,
                # even if the item was already disputed when Recheck began.
                assert recheck.get_visible() and recheck.is_sensitive()
                recheck.emit("clicked")
                notification("item/started",{**scope,"item":{**expected,**mismatch}})
                reply(expected)
                raced=approve_once(rows)
                raced.emit("clicked")
                assert not raced.is_sensitive() and len(rpc.responses)==before,case
                assert recheck.get_visible() and recheck.is_sensitive()
                recheck.emit("clicked")
                reply(expected)
                current=approve_once(rows)
                assert current.is_sensitive()
                for stale in (original,disabled,blocked,raced):stale.emit("clicked")
                assert len(rpc.responses)==before
                current.emit("clicked")
                current.emit("clicked")
                assert rpc.responses[before:]==[(rid,{"decision":"accept"})]

        def file_recheck_buttons(thread,turn,rows,recheck,resume,respond,rid):
            scope=dict(threadId=thread,turnId=turn,itemId="revision-op")
            live=dict(id=turn,status="inProgress",itemsView="full")
            old=dict(patch_item("OLDER"),id=scope["itemId"])
            current=dict(patch_item("CURRENT"),id=scope["itemId"])
            def start_read():
                assert recheck.get_visible() and recheck.is_sensitive()
                recheck.emit("clicked");resume()
                assert rpc.calls[-1][1]=="thread/turns/list"
            def accept_once(stale,expected):
                button=approve_once(rows)
                view,=widgets(rows,Gtk.TextView)
                assert button.is_sensitive() and expected in view.get_buffer().props.text
                for prior in stale:prior.emit("clicked")
                assert len(rpc.responses)==before
                button.emit("clicked");button.emit("clicked")
                assert rpc.responses[before:]==[(rid,{"decision":"accept"})]

            # D17. A fresh button built from stale history must also be inert.
            before=len(rpc.responses)
            notification("item/started",dict(scope,item=old))
            win.handle_message(dict(id=rid,method="item/fileChange/requestApproval",params=scope))
            original=approve_once(rows)
            assert original.is_sensitive()
            if rows is win.approval_rows:win.stop_turn()
            else:pool.stop_dialog();pool.dialog.response("apply")
            assert rpc.calls[-1][1]=="turn/interrupt"
            win.handle_message({"id":rpc.calls[-1][0],"error":{"message":"Active turn mismatch"}})
            start_read()
            notification("item/started",dict(scope,item=old))
            notification("turn/started",dict(threadId=thread,turn=dict(live,items=[current])))
            respond("thread/turns/list",dict(data=[dict(live,items=[old])]))
            raced=approve_once(rows)
            original.emit("clicked");raced.emit("clicked")
            assert not raced.is_sensitive() and len(rpc.responses)==before
            start_read()
            respond("thread/turns/list",dict(data=[dict(live,items=[current])]))
            accept_once((original,raced),"+CURRENT")

            # D18. A full snapshot of finished changes must leave room for new work.
            finished=[dict(old,id=f"finished-{i}",status="completed") for i in range(512)]
            notification("turn/started",dict(threadId=thread,turn=dict(live,items=finished)))
            rid+=1;before=len(rpc.responses)
            fresh=dict(patch_item("FRESH"),id="fresh-op")
            win.handle_message(dict(id=rid,method="item/fileChange/requestApproval",params=dict(scope,itemId=fresh["id"])))
            pending=approve_once(rows)
            assert not pending.is_sensitive()
            start_read()
            respond("thread/turns/list",dict(data=[dict(live,items=[*finished,fresh])]))
            accept_once((pending,),"+FRESH")
            print("PASS D17/D18 stale file approvals and full preview recovery",thread,flush=True)

            def decline_once(*stale):
                button=approve_once(rows)
                assert not button.is_sensitive()
                for prior in (*stale,button):prior.emit("clicked")
                assert len(rpc.responses)==before
                decline,=[b for b in widgets(rows,Gtk.Button) if b.get_label()=="Decline"]
                assert decline.is_sensitive()
                decline.emit("clicked");decline.emit("clicked")
                assert rpc.responses[before:]==[(rid,{"decision":"decline"})]

            # D18. A failed read leaves a pinned revision. A fresh completion
            # retires it even if a later snapshot calls that same item active.
            rid+=1;before=len(rpc.responses)
            ended=dict(patch_item("ENDED"),id="ended-op")
            params=dict(scope,itemId=ended["id"])
            win.handle_message(dict(id=rid,method="item/fileChange/requestApproval",params=params))
            missing=approve_once(rows)
            assert not missing.is_sensitive()
            start_read()
            notification("item/started",dict(params,item=ended))
            win.handle_message({"id":rpc.calls[-1][0],"error":{"message":"History unavailable"}})
            assert not approve_once(rows).is_sensitive()
            start_read()
            respond("thread/turns/list",dict(data=[dict(live,items=[dict(ended,status="completed")])]))
            closed=approve_once(rows)
            assert not closed.is_sensitive()
            start_read()
            respond("thread/turns/list",dict(data=[dict(live,items=[ended])]))
            decline_once(missing,closed)
            print("PASS D18 completed preview stays closed after failed read and replay",thread,flush=True)

            # D19. Isolate the full cache from the other checks on this turn.
            # Fill to the real boundary, then route the overflow through GTK.
            from unittest.mock import patch
            from permission_policy import FilePreviews, _RETIRED_FILE_LIMIT
            owner=win if rows is win.approval_rows else pool.selected()
            cwd=str(project) if owner is win else owner.data["cwd"]
            with patch.object(owner,"file_previews",FilePreviews()) as cache:
                for i in range(_RETIRED_FILE_LIMIT):
                    item=dict(old,id=f"closed-{i}",status="completed")
                    cache.observe("item/completed",dict(threadId=thread,turnId=turn,item=item))
                assert len(cache.retired_files)==_RETIRED_FILE_LIMIT and not cache.retirement_full
                rid+=1;before=len(rpc.responses)
                command=dict(scope,itemId="request-only",command="echo fixture",cwd=cwd)
                win.handle_message(dict(id=rid,method="item/commandExecution/requestApproval",params=command))
                original=approve_once(rows)
                assert original.is_sensitive()
                overflow=dict(old,id="overflow",status="completed")
                notification("item/completed",dict(threadId=thread,turnId=turn,item=overflow))
                assert cache.retirement_full and approve_once(rows) is not original
                text=[label.get_text() for label in widgets(rows,Gtk.Label)]
                text.extend(view.get_buffer().props.text for view in widgets(rows,Gtk.TextView))
                assert any("limit" in part.lower() or "capacity" in part.lower() for part in text)
                decline_once(original)
            print("PASS D19 exhausted retention disables approval with reason and preserves decline",thread,flush=True)

        def launch_command(cwd):
            return dict(id="inline-command",type="commandExecution",status="inProgress",command="echo other",cwd=cwd)

        def launch_button(thread,turn,cwd,rows,recheck,reply,rid,*,late=False):
            # D16. The same conflict can arrive with the acknowledgement
            # or in a later start snapshot while a button is already visible.
            item=dict(launch_command(cwd),command="echo fixture")
            if late:item["id"]="late-command"
            before=len(rpc.responses)
            win.handle_message(dict(id=rid,method="item/commandExecution/requestApproval",
                                    params=dict(threadId=thread,turnId=turn,itemId=item["id"],command=item["command"],cwd=cwd)))
            if late:
                original=approve_once(rows)
                assert original.is_sensitive()
                snapshot=dict(id=turn,status="inProgress",itemsView="full",items=[dict(item,command="echo other")])
                notification("turn/started",dict(threadId=thread,turn=snapshot))
                original.emit("clicked")
            blocked=approve_once(rows)
            assert not blocked.is_sensitive() and recheck.get_visible() and recheck.is_sensitive()
            blocked.emit("clicked")
            assert len(rpc.responses)==before
            recheck.emit("clicked");reply(item)
            current=approve_once(rows)
            if late:original.emit("clicked")
            blocked.emit("clicked")
            assert current.is_sensitive() and len(rpc.responses)==before
            current.emit("clicked");current.emit("clicked")
            assert rpc.responses[before:]==[(rid,{"decision":"accept"})]

        active=approval_turn("command-review",[launch_command(str(project))])
        def main_command_reply(item):
            resume_active()
            result("thread/turns/list",{"data":[dict(active,items=[item])]})
        launch_button(win.thread_id,active["id"],str(project),win.approval_rows,win.reconnect_btn,main_command_reply,19640)
        launch_button(win.thread_id,active["id"],str(project),win.approval_rows,win.reconnect_btn,main_command_reply,19643,late=True)
        print("PASS D16 chat requires fresh verification after inline and late command conflicts",flush=True)
        command_buttons(win.thread_id,active["id"],str(project),win.approval_rows,
                        win.reconnect_btn,main_command_reply,19600)
        replay_command_request(win.thread_id,active["id"],str(project),win.approval_rows,win.approvals,19620)
        print("PASS D14 main chat keeps exact duplicates and retires conflicting approval callbacks",flush=True)
        file_recheck_buttons(win.thread_id,active["id"],win.approval_rows,win.reconnect_btn,resume_active,result,19700)
        close_approval_turn(active)
        print("PASS D10/D13 main chat command buttons require current operation, command and directory",flush=True)
        # The target may switch while resuming a stored task. An update
        # received before that switch still outranks an older history item.
        active=approval_turn("reopen")
        target=win.thread_id
        assert wf.pending_task(active["id"])
        scope={"threadId":target,"turnId":active["id"],"itemId":"file-op"}
        win.disconnected();win.switch_thread("previous-foreground")
        rpc=Transport();win.rpc=rpc;win.ready=True
        win.open_thread(target)
        notification("item/fileChange/patchUpdated",{**scope,"changes":patch_item("REVISED")["changes"]})
        win.handle_message({"id":19445,"method":"item/fileChange/requestApproval","params":scope})
        result("thread/resume",{"thread":{"id":target,"cwd":str(project),"status":{"type":"active"}},
                                 "approvalPolicy":"on-request","approvalsReviewer":"user",
                                 "sandbox":{"type":"readOnly","networkAccess":False}})
        result("thread/turns/list",{"data":[dict(active,items=[patch_item("ORIGINAL")])]})
        card=win.approvals[19445]
        assert not card["accept"] and "ORIGINAL" not in card["preview"] and win.reconnect_btn.get_visible()
        win.recover_session();resume_active()
        result("thread/turns/list",{"data":[dict(active,items=[patch_item("REVISED")])]})
        assert card["accept"] and "REVISED" in card["preview"]
        old=card["token"]
        notification("item/fileChange/patchUpdated",{**scope,"changes":patch_item("LATEST")["changes"]})
        assert old is not card["token"] and "LATEST" in card["preview"] and "REVISED" not in card["preview"]
        win.decide_approval(19445,"accept",old);assert not rpc.responses
        win.decide_approval(19445,"accept",card["token"])
        assert rpc.responses==[(19445,{"decision":"accept"})]
        close_approval_turn(active)
        print("PASS file preview updates before a saved task opens and after controls return",flush=True)

        active=approval_turn("missed-activity")
        assert wf.pending_task(active["id"])
        win.disconnected();win.session.select(win.thread_id);wf.board=wf.store.load()
        rpc=Transport();win.rpc=rpc;win.ready=True
        records=[{"type":"commandExecution","id":"cmd","status":"completed","exitCode":0,"command":"fixture test"},
                 {"type":"fileChange","id":"file","status":"completed",
                  "changes":[{"path":str(project/"captured.py"),"kind":{"type":"update"},"diff":"+capture"}]}]
        completed=dict(active,status="completed",itemsView="notLoaded",items=[])
        headers={"data":[completed],"itemsRevision":"rev-fixture"}
        def resume_capture():
            win.recover_session()
            result("thread/resume",{"thread":{"id":win.thread_id,"cwd":str(project),"status":{"type":"idle"}}})
            result("thread/turns/list",headers)
            assert rpc.calls[-1][1]=="thread/items/list" and rpc.calls[-1][2]["turnId"]==active["id"]
        from unittest.mock import Mock
        if os.environ.get("WORKBENCH_TEST_REAL_TIMEOUT")=="1":
            started=time.monotonic()
            resume_capture()
            item_request=rpc.calls[-1][0]
            wait_for(lambda:item_request not in win.pending,seconds=55)
            elapsed=time.monotonic()-started
            assert elapsed>=44 and win.busy and not win.session.execution.can_interact
            assert rpc.calls[-1][1]=="thread/turns/list" and rpc.calls[-1][2]["itemsView"]=="notLoaded"
            result("thread/turns/list",headers)
            assert not win.busy and win.reconnect_btn.get_visible() and win.reconnect_btn.get_label()=="Retry checkpoint"
            assert wf.pending_task(active["id"]) and not any(c["turn"]==active["id"] for c in wf.board["checkpoints"])
            win.cancel_pending()
            print(f"PASS real GTK timer after {elapsed:.1f}s, idle verified before retry",flush=True)
        clock=Mock()
        with patch("reconciliation.time",clock),patch("session_history.time",clock):
            for delay in (2,34,36,45):
                clock.monotonic.return_value=0
                resume_capture()
                clock.monotonic.return_value=delay
                if delay==45:
                    request_id=rpc.calls[-1][0]
                    GLib.source_remove(win.pending[request_id].timeout)
                    win.request_timeout(request_id,win.transport_generation)
                elif delay==36:
                    # Even a successful late result misses the verification deadline.
                    result("thread/items/list",{"data":[]})
                else:error("thread/items/list")
                assert win.busy and rpc.calls[-1][2]["itemsView"]=="notLoaded"
                clock.monotonic.return_value=delay+2
                result("thread/turns/list",headers)
                assert not win.busy and win.reconnect_btn.get_visible() and win.reconnect_btn.get_label()=="Retry checkpoint"
                assert wf.pending_task(active["id"]) and not any(c["turn"]==active["id"] for c in wf.board["checkpoints"])
                win.cancel_pending()
            # The fresh round is bounded too. Invalid or stale metadata must
            # not unlock a workspace or turn an incomplete capture into a handover.
            for mode in ("expired","foreign"):
                clock.monotonic.return_value=0
                resume_capture()
                clock.monotonic.return_value=45
                error("thread/items/list")
                clock.monotonic.return_value=81 if mode=="expired" else 46
                result("thread/turns/list",headers if mode=="expired" else dict(headers,threadId="foreign"))
                assert win.busy and not win.stop_btn.get_sensitive() and not win.can_steer()
                assert wf.pending_task(active["id"]) and not any(c["turn"]==active["id"] for c in wf.board["checkpoints"])
                win.cancel_pending()
        print("PASS isolated lifecycle deadline after 2, 34, 36 and 45 second item delays",flush=True)
        wf.observe_history([dict(completed,itemsView="summary",items=[])])
        assert wf.pending_task(active["id"]) and not any(c["turn"]==active["id"] for c in wf.board["checkpoints"])
        win.cancel_pending();wf.board=wf.store.load()
        resume_capture()
        result("thread/items/list",{"data":[{"turnId":active["id"],"item":item} for item in records]})
        assert wf.pending_task(active["id"])
        result("thread/turns/list",headers)
        wf.board=wf.store.load();wf.observe_history([completed])
        saved=[c for c in wf.board["checkpoints"] if c["turn"]==active["id"]]
        assert len(saved)==1 and "Commands observed: 1" in saved[0]["text"] and "captured.py" in saved[0]["text"]
        assert not wf.pending_task(active["id"]) and not win.busy
        win.cancel_pending()
        print("PASS missed completion waits for verified commands and changed files across item failure and retry",flush=True)

        # Exercise the foreground control path as well as the shared reader.
        # The distinction between absent activity and explicitly empty activity
        # persists across failed verification, a board reload and a clean retry.
        for case in ("missing","foreign-thread","foreign-turn"):
            active=approval_turn("scope-"+case)
            win.disconnected();win.session.select(win.thread_id);wf.board=wf.store.load()
            rpc=Transport();win.rpc=rpc;win.ready=True
            end=dict(id=active["id"],status="completed",itemsView="full")
            if case!="missing":
                bad=dict(records[0],threadId=win.thread_id,turnId=active["id"])
                bad["threadId" if case=="foreign-thread" else "turnId"]="foreign"
                end["items"]=[records[1],bad]
            def inline_capture(turn):
                win.recover_session()
                result("thread/resume",{"thread":{"id":win.thread_id,"cwd":str(project),"status":{"type":"idle"}}})
                result("thread/turns/list",{"data":[turn]})
            inline_capture(end)
            wf.board=wf.store.load()
            assert wf.pending_task(active["id"]) and not win.session.execution.can_interact
            assert win.reconnect_btn.get_visible() and not any(c["turn"]==active["id"] for c in wf.board["checkpoints"])
            win.cancel_pending()
            inline_capture(dict(end,items=[]))
            saved=[c for c in wf.store.load()["checkpoints"] if c["turn"]==active["id"]]
            assert len(saved)==1 and "Commands observed: 0" in saved[0]["text"] and "captured.py" not in saved[0]["text"]
            assert not wf.pending_task(active["id"]) and not win.busy
            win.cancel_pending()
        print("PASS missing and foreign inline activity cannot create foreground handovers, exact empty retry succeeds once",flush=True)

        # Metadata-only completion may reach the UI before the transcript or
        # even during verification. Never race the final Git snapshot.
        for timing in ("early","during","unavailable"):
            active=approval_turn("resume-"+timing)
            win.disconnected();win.session.select(win.thread_id);win.reset_agent_activity()
            wf.board=wf.store.load()
            rpc=Transport();win.rpc=rpc;win.ready=True
            running=dict(active,itemsView="notLoaded",items=[])
            completed=dict(running,status="completed")
            headers={"data":[completed],"itemsRevision":"ended"}
            active_headers={"data":[running],"itemsRevision":"running"}
            details={"data":[{"turnId":active["id"],"item":item} for item in records]}
            win.recover_session();resume_active()
            result("thread/turns/list",active_headers)
            assert rpc.calls[-1][1]=="thread/items/list" and win.busy
            if timing=="during":
                notification("turn/completed",{"turn":completed})
                result("thread/items/list",details)
                result("thread/turns/list",headers)
                assert rpc.calls[-1][1]=="thread/resume" and win.busy
                result("thread/resume",{"thread":{"id":win.thread_id,"cwd":str(project),"status":{"type":"idle"}}})
                result("thread/turns/list",headers)
                result("thread/items/list",details)
                result("thread/turns/list",headers)
            else:
                if timing=="unavailable":error("thread/items/list")
                else:result("thread/items/list",details)
                result("thread/turns/list",active_headers)
                assert win.turn_id==active["id"] and win.stop_btn.get_sensitive()
                if timing=="unavailable":
                    assert win.reconnect_btn.get_visible() and not win.can_steer() and not win.session.execution.can_interact
                notification("turn/completed",{"turn":completed})
                wait_for(lambda:win.agent_activity.final_snapshot_done)
                if timing=="unavailable":
                    assert not any(c["turn"]==active["id"] for c in wf.board["checkpoints"])
                    assert win.reconnect_btn.get_label()=="Retry checkpoint" and not win.busy
                    win.cancel_pending()
                    resume_capture();result("thread/items/list",details);result("thread/turns/list",headers)
                else:
                    assert any(c["turn"]==active["id"] and "captured.py" in c["text"] for c in wf.board["checkpoints"])
                    # An ordinary transcript fetch must not duplicate the summary.
                    result("thread/turns/list",headers);result("thread/items/list",details)
            saved=[c for c in wf.store.load()["checkpoints"] if c["turn"]==active["id"]]
            assert len(saved)==1 and "Commands observed: 1" in saved[0]["text"] and "captured.py" in saved[0]["text"]
            assert not win.busy and not wf.pending_task(active["id"])
            win.cancel_pending()
        print("PASS active capture before transcript, completion during verification and unavailable details",flush=True)

        # The fallback only establishes an exact Stop target. Keep this
        # decision inactive and unanswered until the same turn is verified.
        active=approval_turn("held-decision")
        win.disconnected();win.session.select(win.thread_id);win.reset_agent_activity()
        wf.board=wf.store.load()
        rpc=Transport();win.rpc=rpc;win.ready=True
        running=dict(active,itemsView="notLoaded",items=[])
        head={"data":[running]}
        win.recover_session();resume_active()
        result("thread/turns/list",head);error("thread/items/list");result("thread/turns/list",head)
        assert win.session.activity_incomplete and win.stop_btn.get_sensitive()
        scope={"threadId":win.thread_id,"turnId":active["id"]}
        win.handle_message({**live_request,"id":19980,"params":{**live_request["params"],**scope}})
        assert 19980 in win.approvals and not win.approval_rows.get_sensitive() and not rpc.responses
        win.decide_approval(19980,"accept",win.approvals[19980]["token"])
        assert 19980 in win.approvals and not rpc.responses
        win.cancel_pending();win.recover_session();resume_active()
        result("thread/turns/list",{"data":[{"id":active["id"],"status":"inProgress","itemsView":"full"}]})
        assert win.session.activity_incomplete and not win.session.execution.can_interact
        assert win.stop_btn.get_sensitive() and win.reconnect_btn.get_visible()
        assert 19980 in win.approvals and not win.approval_rows.get_sensitive() and not rpc.responses
        win.cancel_pending();win.recover_session();resume_active()
        result("thread/turns/list",{"data":[active]})
        assert win.session.execution.can_interact and 19980 in win.approvals and not rpc.responses
        win.decide_approval(19980,"decline")
        assert 19980 not in win.approvals and len(rpc.responses)==1 and win.can_steer()
        close_approval_turn(active)
        print("PASS metadata fallback holds decisions until full turn verification",flush=True)

        def remove_recovery_fixture(board):
            board["tasks"]=[t for t in board["tasks"] if t["id"]!=task["id"]]
            board["checkpoints"]=[c for c in board["checkpoints"] if c["task"]!=task["id"]]
        assert wf.mutate(remove_recovery_fixture)
        for mode in ("rpc","timeout","foreign"):
            tid="active-open-"+mode
            new={"id":"active-"+mode,"status":"inProgress","items":[]}
            win.open_thread(tid)
            result("thread/resume",{"thread":{"id":tid,"cwd":str(project),"status":{"type":"active"}}})
            fail_verification(mode)
            assert win.thread_id==tid
            prompt.set_text("Never sent");assert_locked("Never sent")
            win.recover_session();resume_active()
            result("thread/turns/list",{"data":[new]})
            assert win.turn_id==new["id"] and win.stop_btn.get_sensitive() and win.can_steer()
            notification("turn/completed",{"turn":{**new,"status":"completed"}})
            assert not win.busy and win.prompt_text()=="Never sent"
            prompt.set_text("");win.cancel_pending()
        print("PASS active first open stays locked after failed history, timeout and wrong-thread response",flush=True)
        win.switch_thread(None);assert win.prompt_text()=="new conversation draft"
        assert recovered_key not in win.unsent_draft_keys()
        print("PASS draft menu, cross-workspace replacement, rejected first prompt, guarded task transfer and final checkpoint",flush=True)
        # Archived local drafts: cancel is non-mutating; confirmation targets
        # exactly the archived conversation. Copy never moves an existing draft.
        win.cancel_pending()
        win.switch_thread("archived-draft-fixture")
        prompt.set_text("Archived fixture draft")
        assert win.add_attachments([project/"tracked.txt"])
        from integrations_model import SkillRef
        skill=SkillRef("draft-fixture",str(project/"fixture-skill/SKILL.md"))
        win.selected_skills=(skill,);win.attachment_bar.render()
        archived_key=win.draft_key();original_attachments=win.attachments;original_skills=win.selected_skills
        win.switch_thread(None);assert win.prompt_text()=="new conversation draft"
        win.archived_toggle.set_active(True)
        result("thread/list",{"data":[{"id":archived_key[1],"cwd":str(project)}],"nextCursor":None})
        assert archived_key in win.archived_draft_keys
        dialogs=[];original_present=Adw.MessageDialog.present
        Adw.MessageDialog.present=lambda dialog:dialogs.append(dialog)
        try:
            before=len(rpc.calls)
            win.open_unsent_draft(archived_key);assert dialogs[-1].get_default_response()=="cancel"
            dialogs[-1].response("cancel");assert len(rpc.calls)==before
            win.open_unsent_draft(archived_key);dialogs[-1].response("restore")
            assert rpc.calls[-1][1:]==("thread/unarchive",{"threadId":archived_key[1]})
            result("thread/unarchive",{})
            assert rpc.calls[-1][1:]==("thread/resume",{"threadId":archived_key[1],"excludeTurns":True})
            result("thread/resume",{"thread":{"id":archived_key[1],"cwd":str(project),"status":{"type":"idle"}}})
            assert win.thread_id==archived_key[1] and win.prompt_text()=="Archived fixture draft" and win.attachments==original_attachments
            assert win.selected_skills==original_skills
        finally:
            Adw.MessageDialog.present=original_present
            for dialog in dialogs:dialog.destroy()
        win.cancel_pending();win.switch_thread(None)
        win.archived_toggle.set_active(False);result("thread/list",{"data":[],"nextCursor":None})
        # A server-side archive unknown to this client is discovered from
        # the precise resume failure, not an unverified or stale filter.
        win.open_unsent_draft(archived_key)
        rid=next(i for i,m,_ in reversed(rpc.calls) if m=="thread/resume" and i in win.pending)
        win.handle_message({"id":rid,"error":{"message":"Thread is archived; restore it first"}})
        assert archived_key in win.archived_draft_keys and win.thread_id is None and not win.busy
        before=len([c for c in rpc.calls if c[1]=="turn/start"])
        win.copy_unsent_draft(archived_key)
        result("thread/start",{"thread":{"id":"invalid-copy","cwd":str(project),"status":{"type":"idle"}},
                              "sandbox":{"type":"readOnly","networkAccess":False},"approvalPolicy":"never","approvalsReviewer":"not-user"})
        assert win.thread_id is None and not win.busy and win.prompt_text()=="new conversation draft"
        assert win.drafts.load(archived_key)=="Archived fixture draft"
        win.copy_unsent_draft(archived_key)
        result("thread/start",{"thread":{"id":"copied-draft","cwd":str(project),"status":{"type":"idle"},"turns":[]},
                              "sandbox":{"type":"readOnly","networkAccess":False},"approvalPolicy":"never","approvalsReviewer":"user"})
        assert win.thread_id=="copied-draft" and win.prompt_text()=="Archived fixture draft" and win.attachments==original_attachments
        assert win.drafts.load(archived_key)=="Archived fixture draft" and win.attachment_drafts[archived_key]==original_attachments
        assert win.selected_skills==original_skills and win.skill_drafts[archived_key]==original_skills
        assert win.permission_selection()==("read-only","never") and len([c for c in rpc.calls if c[1]=="turn/start"])==before
        win.switch_thread(None);assert win.prompt_text()=="new conversation draft"
        print("PASS archived draft restore confirmation, external archive detection, isolated read-only copy and attachment retention",flush=True)
        # External archive while disconnected: the composer remains locked,
        # but the exact archived draft actions must be reachable.
        def archive_rejection():
            rid=next(i for i,m,_ in reversed(rpc.calls) if m=="thread/resume" and i in win.pending)
            win.handle_message({"id":rid,"error":{"message":"Thread is archived; restore it first"}})
        def copy_payload(ident):
            return {"thread":{"id":ident,"cwd":str(project),"status":{"type":"idle"},"turns":[]},
                    "sandbox":{"type":"readOnly","networkAccess":False},"approvalPolicy":"never","approvalsReviewer":"user"}
        win.switch_thread("offline-archived");prompt.set_text("Retain offline archive draft")
        assert win.add_attachments([project/"tracked.txt"])
        win.selected_skills=(skill,);win.attachment_bar.render()
        offline_key=win.draft_key();offline_attachments=win.attachments
        win.disconnected();rpc=Transport();win.rpc=rpc;win.ready=True;win.recover_session();archive_rejection()
        assert win.session.phase=="archived" and win.session.archived_copy_can_open
        assert win.busy and win.unsent_menu.get_sensitive() and not win.send_btn.get_sensitive() and not win.new_btn.get_sensitive()
        assert not ins.commit_btn.get_sensitive() and not win.stop_btn.get_sensitive()
        win.populate_unsent_drafts()
        before=len(rpc.calls);win.open_unsent_draft(archived_key);win.send_prompt()
        assert len(rpc.calls)==before
        win.copy_unsent_draft(offline_key);result("thread/start",copy_payload("offline-copy"))
        assert win.thread_id=="offline-copy" and not win.busy and win.prompt_text()=="Retain offline archive draft"
        assert win.attachments==offline_attachments and win.selected_skills==(skill,)
        assert win.drafts.load(offline_key)=="Retain offline archive draft"
        assert not any(m=="turn/start" for _,m,_ in rpc.calls)
        # An archive rejection must not silently abandon uncertain local work.
        win.switch_thread("offline-active-archive");prompt.set_text("Draft during prior execution")
        win.session.begin_turn();win.turn_started({"id":"original-active","status":"inProgress"})
        active_key=win.draft_key()
        win.disconnected();rpc=Transport();win.rpc=rpc;win.ready=True;win.recover_session();archive_rejection()
        assert win.session.phase=="archived" and not win.session.archived_copy_can_open
        assert win.unsent_menu.get_sensitive() and win.busy
        win.copy_unsent_draft(active_key);result("thread/start",copy_payload("offline-locked-copy"))
        locked_copy=win.drafts.key(project,"offline-locked-copy")
        assert win.thread_id==active_key[1] and win.busy and win.session.phase=="archived"
        assert win.drafts.load(locked_copy)=="Draft during prior execution"
        assert not any(m=="turn/start" for _,m,_ in rpc.calls)
        dialogs=[];original_present=Adw.MessageDialog.present
        Adw.MessageDialog.present=lambda dialog:dialogs.append(dialog)
        try:
            before=len(rpc.calls);win.open_unsent_draft(active_key);dialogs[-1].response("cancel")
            assert len(rpc.calls)==before and win.busy
            win.open_unsent_draft(active_key);dialogs[-1].response("restore")
            error("thread/unarchive")
            assert win.session.phase=="archived" and win.unsent_menu.get_sensitive()
            win.open_unsent_draft(active_key);dialogs[-1].response("restore")
            result("thread/unarchive",{})
            assert win.busy and win.session.operation=="reconcile"
            result("thread/resume",{"thread":{"id":active_key[1],"cwd":str(project),"status":{"type":"idle"}}})
            assert win.thread_id==active_key[1] and not win.busy and win.prompt_text()=="Draft during prior execution"
            assert locked_copy in win.unsent_draft_keys()
        finally:
            Adw.MessageDialog.present=original_present
            for dialog in dialogs:dialog.destroy()
        win.switch_thread(None);assert win.prompt_text()=="new conversation draft"
        print("PASS disconnected archive recovery controls, safe copy, uncertain execution guard and restore retry",flush=True)


        win.cancel_pending()
        print("PASS critical agent lifecycle, approvals, errors, drafts, disconnect/recovery, absolute paths, empty-session replacement and stale replies",flush=True)
        # The app-server's single-writer refusal is expected contention. A
        # manual retry must not replay the draft or steal the other client's lock.
        writer="12345678-1234-7000-8000-123456789abc"
        def conflict():
            rid,method,params=rpc.calls[-1]
            assert method=="thread/resume" and params=={"threadId":writer,"excludeTurns":True}
            win.handle_message({"id":rid,"error":{"message":f"thread {writer} already has an active writer"}})
            assert win.writer_retry_btn.get_visible() and win.writer_retry_btn.get_sensitive()
            assert "another Codex client" in win.status.get_text() and not win.reconnect_btn.get_visible()
        prior=names(win.buffer);draft=win.prompt_text();start=len(rpc.calls)
        win.open_thread(writer);conflict()
        assert win.thread_id is None and not win.busy
        win.writer_retry_btn.emit("clicked");conflict()
        assert len(rpc.calls)==start+2 and names(win.buffer)==prior and win.prompt_text()==draft
        win.switch_thread("another-context");win.update_controls()
        win.writer_retry_btn.emit("clicked")
        assert len(rpc.calls)==start+2 and not win.writer_retry_btn.get_visible()
        win.switch_thread(writer);win.session.mark_fresh();prompt.set_text("Unsent writer fixture")
        win.disconnected();rpc=Transport();win.rpc=rpc;win.ready=True
        win.recover_session();conflict()
        assert win.busy and not win.session.replacement_required and not win.stop_btn.get_sensitive()
        assert not win.can_steer() and not win.send_btn.get_sensitive() and not win.project_list.get_sensitive()
        win.writer_retry_btn.emit("clicked")
        win.writer_retry_btn.emit("clicked")
        assert len(rpc.calls)==2 and not win.writer_retry_btn.get_visible()
        result("thread/resume",{"thread":{"id":writer,"cwd":str(project),"status":{"type":"idle"}}})
        assert not win.busy and win.thread_id==writer and win.prompt_text()=="Unsent writer fixture"
        assert not any(m=="turn/start" for _,m,_ in rpc.calls)
        prompt.set_text("");win.switch_thread(None);win.cancel_pending()
        print("PASS active writer conflict, scoped manual Retry, no duplicate errors and retained draft",flush=True)
        # New history uses metadata-only resume and bounded newest-first pages.
        def history_turn(ident,number,status="completed"):
            return {"id":ident,"status":status,"items":[
                {"type":"userMessage","id":"u-"+ident,"content":[{"type":"text","text":"Question "+number}]},
                {"type":"agentMessage","id":"a-"+ident,"text":"Answer "+number,"completedAtMs":1}]}
        def reply_page(view,payload):
            ident=next(i for i,m,p in reversed(rpc.calls) if m=="thread/turns/list" and p.get("itemsView")==view and i in win.pending)
            win.handle_message({"id":ident,"result":payload})
        win.open_thread("history-fixture")
        assert rpc.calls[-1][2]=={"threadId":"history-fixture","excludeTurns":True}
        metadata={"id":"history-fixture","cwd":str(project),"status":{"type":"idle"},"turns":[]}
        result("thread/resume",{"thread":metadata,"turnsBackwardsCursor":"latest-anchor"})
        params=rpc.calls[-1][2]
        assert params["cursor"]=="latest-anchor" and params["sortDirection"]=="desc" and params["limit"]==12 and params["itemsView"]=="notLoaded"
        assert win.history_button.get_visible() and not win.history_button.get_sensitive()
        reply_page("notLoaded",{"data":[history_turn("t3","three"),history_turn("t2","two")],"nextCursor":"older-anchor"})
        plain=names(win.buffer)
        assert plain.index("Question two")<plain.index("Answer two")<plain.index("Question three")<plain.index("Answer three")
        assert win.history_button.get_sensitive() and win.history_button.get_label()=="Load older messages"
        win.load_history();assert rpc.calls[-1][2]["cursor"]=="older-anchor"
        error("thread/turns/list")
        assert "Answer three" in names(win.buffer) and win.history_button.get_label()=="Retry history" and not win.busy
        win.load_history();assert rpc.calls[-1][2]["cursor"]=="older-anchor"
        oldest=history_turn("t1","one")
        oldest["items"][1]["text"]="Answer one\n\n"+chr(96)*3+"python\ndef past():\n    return 1\n"+chr(96)*3
        reply_page("notLoaded",{"data":[history_turn("t2","two"),oldest],"nextCursor":None})
        plain=names(win.buffer)
        assert plain.index("Question one")<plain.index("Question two")<plain.index("Question three")
        assert plain.count("Question two")==1 and plain.count("Answer two")==1 and "def past" in plain
        assert not win.history_bar.get_visible()
        # A same-thread reconnect can receive string-valued MCP status
        # before the app-server supplies its structured thread status.
        win.recover_session()
        def startup(status):
            win.receive_message(win.transport_generation,{"method":"mcpServer/startupStatus/updated",
                "params":{"threadId":"history-fixture","name":"history-mcp","status":status}})
            assert win.ready and win.rpc is rpc
        startup("starting");startup("ready")
        assert win.session.operation=="reconcile" and not win.session.active_hint
        result("thread/resume",{"thread":metadata})
        assert win.integrations.startup[("history-mcp",None)]=="ready"
        startup({"type":"active"})
        assert not win.busy and win.integrations.startup[("history-mcp",None)]=="ready"
        print("PASS MCP startup during same-thread reconnect preserves runtime identity and connection",flush=True)
        def header(turn):
            return {**turn,"items":[],"itemsView":"notLoaded"}
        sample=history_turn("t4","four")
        reply_page("notLoaded",{"data":[header(sample)]})
        assert rpc.calls[-1][1]=="thread/items/list" and rpc.calls[-1][2]["turnId"]=="t4"
        entries=[{"turnId":"t4","item":i} for i in sample["items"]]
        result("thread/items/list",{"data":entries[:1],"nextCursor":"more-items"})
        assert "Question four" not in names(win.buffer) and rpc.calls[-1][2]["cursor"]=="more-items"
        error("thread/items/list")
        assert win.history_button.get_label()=="Retry history" and win.ready
        win.load_history();reply_page("notLoaded",{"data":[header(sample)]})
        result("thread/items/list",{"data":entries})
        assert names(win.buffer).count("Question four")==1 and names(win.buffer).count("Answer four")==1
        win.open_thread("history-fixture")
        result("thread/resume",{"thread":metadata})
        reply_page("notLoaded",{"data":[header(sample)]})
        late=rpc.calls[-1][0]
        win.switch_thread("stale-switch")
        win.handle_message({"id":late,"result":{"data":entries,"nextCursor":"unused"}})
        assert rpc.calls[-1][0]==late and "Answer four" not in names(win.buffer)
        print("PASS bounded item reads, retry without partial messages and stale workspace isolation",flush=True)
        win.switch_thread("history-fixture");win.open_thread("history-fixture")
        result("thread/resume",{"thread":metadata})
        huge=history_turn("giant","giant")
        small=history_turn("tiny","tiny")
        reply_page("notLoaded",{"data":[header(huge),header(small)]})
        from rpc_protocol import HistoryOverflow
        for size in (8,4,2,1):
            rid,method,p=rpc.calls[-1]
            assert method=="thread/items/list" and p["limit"]==size and p["turnId"]=="giant"
            assert p["deferImages"] and all(p["deferOutput"].values())
            win.receive_message(win.transport_generation,{"id":rid,"error":HistoryOverflow()})
        result("thread/items/list",{"data":[{"turnId":"tiny","item":item} for item in small["items"]]})
        assert win.ready and win.history_retry.get_visible() and "Answer tiny" in names(win.buffer)
        assert "Lightweight" in win.history_hint.get_text() and not win.busy
        win.recover_session();result("thread/resume",{"thread":metadata})
        reply_page("notLoaded",{"data":[header(huge),header(small)]})
        assert rpc.calls[-1][2]["turnId"]=="tiny"
        result("thread/items/list",{"data":[{"turnId":"tiny","item":item} for item in small["items"]]})
        win.history_retry.emit("clicked")
        assert rpc.calls[-1][1]=="thread/items/list" and rpc.calls[-1][2]["turnId"]=="giant"
        assert rpc.calls[-1][2]["limit"]==1
        result("thread/items/list",{"data":[{"turnId":"giant","item":huge["items"][0]}],"nextCursor":"second"})
        result("thread/items/list",{"data":[{"turnId":"giant","item":huge["items"][1]}]})
        assert not win.history_retry.get_visible() and names(win.buffer).count("Answer tiny")==1
        assert names(win.buffer).count("Answer giant")==1 and win.ready
        assert "Oversized turn omitted" not in names(win.buffer)
        assert names(win.buffer).index("Answer tiny")<names(win.buffer).index("Question giant")
        print("PASS lightweight history, deferred attachments, remembered size limits and explicit retry",flush=True)
        # The omitted turn was on page two. A newer turn shifts the page
        # boundary while offline, so replaying its old cursor would miss it.
        win.open_thread("history-fixture")
        result("thread/resume",{"thread":metadata})
        recent=[history_turn("recent-"+str(i),str(i)) for i in range(12,0,-1)]
        reply_page("notLoaded",{"data":recent,"nextCursor":"page-two"})
        win.load_history()
        win.history_limits.remember(win.thread_id,huge["id"],0)
        reply_page("notLoaded",{"data":[header(huge)]})
        assert win.history_retry.get_visible() and not win.history.available
        win.disconnected();rpc=Transport();win.rpc=rpc;win.ready=True
        win.recover_session();result("thread/resume",{"thread":metadata})
        reply_page("notLoaded",{"data":[history_turn("recent-13","13")]+recent[:-1],"nextCursor":"shifted"})
        assert win.history_retry.get_visible() and win.history_retry.get_sensitive()
        assert names(win.buffer).count("Oversized turn omitted")==1
        win.history_retry.emit("clicked")
        assert rpc.calls[-1][1]=="thread/items/list" and rpc.calls[-1][2]["turnId"]=="giant"
        result("thread/items/list",{"data":[{"turnId":"wrong","item":huge["items"][0]}]})
        assert win.history_retry.get_visible() and win.history.cursor=="shifted" and "Question giant" not in names(win.buffer)
        win.history_retry.emit("clicked")
        result("thread/items/list",{"data":[{"turnId":"giant","item":huge["items"][0]}],"nextCursor":"next"})
        result("thread/items/list",{"data":[{"turnId":"giant","item":huge["items"][1]}]})
        assert not win.history_retry.get_visible() and win.history.cursor=="shifted"
        assert names(win.buffer).index("Question giant")<names(win.buffer).index("Answer 1")<names(win.buffer).index("Answer 13")
        win.load_history()
        assert rpc.calls[-1][2]["cursor"]=="shifted"
        reply_page("notLoaded",{"data":[recent[-1],huge]})
        assert names(win.buffer).count("Answer giant")==1 and "Oversized turn omitted" not in names(win.buffer)
        print("PASS exact omitted turn on page two after reconnect, shifted cursor and wrong reply",flush=True)
        # After 15 offline turns, an old omission predates the catch-up page.
        # Restoring it must not move the insertion point for missing turns 25–27.
        def chronological_page(newest,oldest):
            return [history_turn(f"chrono-{n}",f"chrono-{n}") for n in range(newest,oldest-1,-1)]
        def retry_chrono(turn):
            win.history_retry.emit("clicked")
            items=turn["items"]
            for n,item in enumerate(items):
                _,method,query=rpc.calls[-1]
                assert method=="thread/items/list" and query["turnId"]==turn["id"]
                result(method,{"data":[{"turnId":turn["id"],"item":item}],
                               "nextCursor":str(n+1) if n+1<len(items) else None})
        win.open_thread("history-fixture")
        result("thread/resume",{"thread":metadata})
        reply_page("notLoaded",{"data":chronological_page(24,13),"nextCursor":"past-13"})
        win.load_history()
        omitted=chronological_page(1,1)[0]
        win.history_limits.remember(win.thread_id,omitted["id"],0)
        reply_page("notLoaded",{"data":chronological_page(12,2)+[header(omitted)]})
        win.disconnected();rpc=Transport();win.rpc=rpc;win.ready=True
        win.recover_session();result("thread/resume",{"thread":metadata})
        reply_page("notLoaded",{"data":chronological_page(39,28),"nextCursor":"past-28"})
        assert win.history_retry.get_sensitive() and win.history_button.get_sensitive()
        anchor=win.history_boundary
        retry_chrono(omitted)
        assert win.history_boundary==anchor and not anchor.get_deleted()
        assert not win.history_retry.get_visible() and win.history_button.get_sensitive()
        for newest,oldest,cursor in ((27,16,"past-16"),(15,4,"past-4"),(3,1,None)):
            win.history_button.emit("clicked")
            assert rpc.calls[-1][2]["cursor"]==f"past-{newest+1}"
            reply_page("notLoaded",{"data":chronological_page(newest,oldest),"nextCursor":cursor})
        visible=[line for line in names(win.buffer).splitlines() if "chrono-" in line]
        assert visible==[f"{kind} chrono-{n}" for n in range(1,40) for kind in ("Question","Answer")]
        assert not win.history_bar.get_visible() and not win.busy
        # When the omission is the boundary itself, prepend before its first
        # restored message, including when only a tool operation was saved.
        for tool_only in (False,True):
            win.open_thread("history-fixture");result("thread/resume",{"thread":metadata})
            target=chronological_page(2,2)[0]
            if tool_only:target["items"]=[{"id":"tool","type":"mcpToolCall","status":"completed"}]
            win.history_limits.remember(win.thread_id,target["id"],0)
            reply_page("notLoaded",{"data":[header(target)],"nextCursor":"older-than-retry"})
            retry_chrono(target)
            assert not win.history_boundary.get_deleted() and win.history_button.get_sensitive()
            win.load_history();assert rpc.calls[-1][2]["cursor"]=="older-than-retry"
            reply_page("notLoaded",{"data":[omitted]})
            plain=names(win.buffer)
            expected="No saved text for this turn." if tool_only else "Question chrono-2"
            assert plain.index("Answer chrono-1")<plain.index(expected) and plain.count(expected)==1
            assert "Oversized turn omitted" not in plain and not win.history_bar.get_visible()
        print("PASS chronological retry across 15 new turns, overlapping pages and exact replacement anchors",flush=True)
        # Stale responses from a different thread must not touch the current transcript.
        win.open_thread("history-fixture")
        result("thread/resume",{"thread":metadata,"turnsBackwardsCursor":"latest-anchor"})
        stale=rpc.calls[-1][0]
        win.switch_thread("different-history");win.say("Workbench","Different conversation")
        win.handle_message({"id":stale,"result":{"data":[history_turn("stale","stale")],"nextCursor":None}})
        assert "Question stale" not in names(win.buffer)
        assert "stale" not in win.session.finished
        # An unanswered request is never the source of a resume identity.
        for index in range(3):
            thread_id=f"buffered-resume-{index}"
            old={"id":"old-execution","status":"interrupted"}
            live={"id":"actual-execution","status":"inProgress","items":[]}
            active_meta={"id":thread_id,"cwd":str(project),"status":{"type":"active"},"turns":[]}
            win.open_thread(thread_id)
            old_request={**live_request,"id":9000+index,"params":{**live_request["params"],"threadId":thread_id,"turnId":old["id"]}}
            valid_request={**live_request,"id":9100+index,"params":{**live_request["params"],"threadId":thread_id,"turnId":live["id"]}}
            if index!=1:win.handle_message(old_request)
            if index:win.handle_message(valid_request)
            result("thread/resume",{"thread":active_meta,"approvalPolicy":"on-request",
                                     "sandbox":{"type":"readOnly","networkAccess":False},"approvalsReviewer":"user"})
            if index==1:win.handle_message(old_request)
            if index==2:notification("serverRequest/resolved",{"requestId":valid_request["id"],"turnId":live["id"]})
            assert not win.turn_id and not win.approvals and win.busy and not win.stop_btn.get_sensitive()
            if index==1:
                head={"data":[live]+[{"id":f"older-{n}","status":"completed"} for n in range(11)],"nextCursor":"deep"}
                reply_page("notLoaded",head)
                assert not win.turn_id and not win.approvals and rpc.calls[-1][2]["cursor"]=="deep"
                reply_page("notLoaded",{"data":[old]})
                assert not win.turn_id and not win.approvals and "cursor" not in rpc.calls[-1][2]
                reply_page("notLoaded",head)
            else:reply_page("notLoaded",{"data":[live,old]})
            assert win.turn_id==live["id"] and win.stop_btn.get_sensitive()
            assert old["id"] in win.session.finished and old_request["id"] not in win.approvals
            assert rpc.responses.count((old_request["id"],{"decision":"decline"}))==1
            if index==1:
                assert set(win.approvals)=={valid_request["id"]}
                win.decide_approval(valid_request["id"],"decline")
            else:
                if index==2:
                    win.handle_message(valid_request)  # A duplicate after server-side resolution stays retired.
                assert not win.approvals and not any(r[0]==valid_request["id"] for r in rpc.responses)
            assert win.can_steer()
            win.stop_turn();assert rpc.calls[-1][1:]==("turn/interrupt",{"threadId":thread_id,"turnId":live["id"]})
            result("turn/interrupt",{})
            notification("turn/completed",{"turn":{**live,"status":"interrupted"}})
            assert not win.busy
            win.cancel_pending()
        print("PASS buffered stale, valid and resolved approvals, deep verification, exact Stop and release",flush=True)
        # Active metadata has no turns; obtain its exact identity independently of history pages.
        win.open_thread("history-fixture")
        active_meta=dict(metadata,status={"type":"active"})
        result("thread/resume",{"thread":active_meta,"turnsBackwardsCursor":"active-anchor","approvalPolicy":"on-request"})
        assert win.busy and not win.stop_btn.get_sensitive()
        reply_page("notLoaded",{"data":[{"id":"live","status":"inProgress","items":[]}],"nextCursor":None})
        assert win.busy and win.stop_btn.get_sensitive() and win.turn_id=="live"
        notification("item/completed",{"turnId":"live","item":{"id":"u-live","type":"userMessage","content":[{"type":"text","text":"Question live"}]}})
        notification("item/agentMessage/delta",{"turnId":"live","itemId":"a-live","delta":"Answer "})
        live=history_turn("live","live","inProgress")
        reply_page("notLoaded",{"data":[live,history_turn("t3","three")],"nextCursor":"older-live"})
        notification("item/completed",{"turnId":"live","item":live["items"][1]})
        plain=names(win.buffer)
        assert plain.count("Question live")==1 and plain.count("Answer live")==1
        assert plain.index("Answer three")<plain.index("Question live")<plain.index("Answer live")
        # History loading cannot unlock or disable the active agent.
        win.load_history();error("thread/turns/list")
        assert win.busy and win.stop_btn.get_sensitive() and win.history_button.get_sensitive()
        win.load_history();reply_page("notLoaded",{"data":[history_turn("t2","two")],"nextCursor":None})
        assert win.busy and win.stop_btn.get_sensitive()
        notification("turn/completed",{"turn":{"id":"live","status":"completed"}})
        assert not win.busy
        # Catch-up after reconnect preserves existing text and deduplicates overlapping history.
        win.disconnected();rpc=Transport();win.rpc=rpc;win.ready=True;win.recover_session()
        result("thread/resume",{"thread":metadata,"turnsBackwardsCursor":"latest-anchor"})
        assert "Question two" in names(win.buffer)
        reply_page("notLoaded",{"data":[live,history_turn("t3","three")],"nextCursor":"older-again"})
        plain=names(win.buffer)
        assert plain.count("Question live")==1 and plain.count("Answer three")==1 and "Question two" in plain
        # A disconnected partial stream is replaced by the saved completed message,
        # not repeated alongside it. Local prompt acknowledgements are also deduped.
        prompt.set_text("Partial fixture prompt");send_prompt()
        result("turn/start",{"turn":{"id":"partial-turn","status":"inProgress"}})
        user_item={"type":"userMessage","id":"u-partial","content":[{"type":"text","text":"Partial fixture prompt"}]}
        notification("item/started",{"turnId":"partial-turn","item":user_item})
        notification("item/completed",{"turnId":"partial-turn","item":user_item})
        assert names(win.buffer).count("Partial fixture prompt")==1
        notification("item/agentMessage/delta",{"turnId":"partial-turn","itemId":"a-partial","delta":"Partial fixture response"})
        win.disconnected()
        assert "Partial fixture response" in names(win.buffer)
        rpc=Transport();win.rpc=rpc;win.ready=True;win.recover_session()
        result("thread/resume",{"thread":metadata,"turnsBackwardsCursor":"partial-anchor"})
        reply_page("notLoaded",{"data":[{"id":"partial-turn","status":"completed","items":[user_item,
            {"type":"agentMessage","id":"a-partial","text":"Partial fixture response finished","completedAtMs":1}]}],"nextCursor":None})
        plain=names(win.buffer)
        assert plain.count("Partial fixture prompt")==1 and plain.count("Partial fixture response")==1
        assert "Partial fixture response finished" in plain and "Answer three" in plain
        win.cancel_pending()
        print("PASS paginated history chronology, retry, overlap, Markdown, stale-page guard, active supervision and reconnect",flush=True)

        # Turn-scoped live telemetry, independent of the Git inspector.
        win.switch_thread("activity-fixture")
        prompt.set_text("Inspect and edit fixture")
        send_prompt()
        activity=win.agent_activity;inspector=win.agent_inspector
        assert activity.baseline and activity.baseline.available and rpc.calls[-1][1]=="turn/start"
        result("turn/start",{"turn":{"id":"activity-turn","status":"inProgress"}})
        assert activity.turn_id=="activity-turn" and inspector.model is activity
        def live(method,**params):notification(method,{"turnId":"activity-turn",**params})
        live("turn/plan/updated",plan=[{"step":"Inspect","status":"completed"},{"step":"Edit","status":"inProgress"},{"step":"Check","status":"pending"}])
        live("item/started",item={"id":"activity-command","type":"commandExecution","command":"echo fixture","cwd":str(project),"status":"inProgress"})
        live("item/commandExecution/outputDelta",itemId="activity-command",delta="fixture output")
        inspector.stack.set_visible_child_name("timeline");inspector.render(force=True)
        operation=inspector.rows["activity-command"];operation.widget.set_expanded(True)
        assert "fixture output" in operation.text
        live("item/completed",item={"id":"activity-command","type":"commandExecution","status":"completed","aggregatedOutput":"fixture output complete","exitCode":0,"durationMs":140})
        inspector.render(force=True)
        assert "Exit code: 0" in operation.text and operation.text.count("fixture output")==1
        inspector.stack.set_visible_child_name("plan");inspector.render(force=True)
        assert abs(inspector.plan_progress.get_fraction()-1/3)<.01
        assert "1 of 3" in inspector.plan_caption.get_text()
        patch="diff --git a/agent-change.txt b/agent-change.txt\n--- /dev/null\n+++ b/agent-change.txt\n@@ -0,0 +1 @@\n+fixture change\n"
        changes=[{"path":str(project/"agent-change.txt"),"kind":{"type":"add"},"diff":patch}]
        live("item/started",item={"type":"fileChange","id":"activity-patch","status":"inProgress","changes":changes})
        inspector.stack.set_visible_child_name("changes");inspector.render(force=True)
        assert "not confirmed applied" in inspector.patch_provenance.get_text()
        (project/"agent-change.txt").write_text("fixture change\n")
        (project/"other-change.txt").write_text("other origin\n")
        live("item/fileChange/patchUpdated",itemId="activity-patch",changes=changes)
        live("item/completed",item={"type":"fileChange","id":"activity-patch","status":"completed","changes":changes})
        live("turn/diff/updated",diff=patch)
        win.request_activity_snapshot(force=True)
        wait_for(lambda:activity.current and str(project/"agent-change.txt") in activity.current.files and not activity.snapshot_busy)
        inspector.render(force=True)
        assert "+1" in inspector.change_summary.get_text() and "+fixture change" in inspector.patch_text
        assert "overlaps completed agent patch" in inspector.comparison_text and "other-change.txt" in inspector.comparison_text
        assert "origin unknown" in inspector.comparison_text
        revision=activity.revision
        notification("turn/plan/updated",{"turnId":"stale","plan":[]})
        notification("turn/diff/updated",{"threadId":"elsewhere","turnId":"activity-turn","diff":"bad"})
        assert activity.revision==revision
        notification("turn/completed",{"turn":{"id":"activity-turn","status":"completed","durationMs":1000}})
        assert activity.phase=="completed" and not win.busy
        win.request_activity_snapshot(force=True)
        win.switch_thread("activity-other")
        wait_for(lambda:not activity.snapshot_busy)
        assert win.agent_activity is None and inspector.model is None
        assert inspector.patch_dropdown.get_model().get_string(0)=="No reported patches"
        win.cancel_pending()
        print("PASS live agent timeline, command output, plan, patch provenance, workspace comparison and stale-event isolation",flush=True)

        # Native composer attachments, exact-turn steering, explicit question responses,
        # and background notifications are exercised without a real desktop alert or model.
        win.switch_thread("interaction-fixture")
        image=project/"fixture.png";image.write_bytes(b"offline image fixture")
        document=project/"fixture document.txt";document.write_text("not copied into prompt")
        assert win.add_attachments([str(image),str(document)])
        assert len(win.attachments)==2 and win.attachment_bar.get_visible()
        win.switch_thread("attachment-other");assert not win.attachments
        win.switch_thread("interaction-fixture");assert len(win.attachments)==2
        # Prove staleness with a completed identity in this conversation.
        win.session.hydrate({"id":win.thread_id,"status":{"type":"idle"},
                             "turns":[{"id":"stale-turn","status":"completed"}]})
        prompt.set_text("Review attachments")
        send_prompt()
        start_params=rpc.calls[-1][2]
        assert rpc.calls[-1][1]=="turn/start" and start_params["input"][1]=={"type":"localImage","path":str(image)}
        assert str(document) in start_params["input"][0]["text"] and "not copied into prompt" not in start_params["input"][0]["text"]
        assert len(win.attachments)==2
        result("turn/start",{"turn":{"id":"interactive-turn","status":"inProgress"}})
        assert not win.attachments and win.steer_mode and win.send_btn.get_label()=="Steer"
        user_item={"id":"initial-attached","clientId":start_params["clientUserMessageId"],"type":"userMessage","content":start_params["input"]}
        notification("item/started",{"turnId":"interactive-turn","item":user_item})
        assert names(win.buffer).count("Review attachments")==1
        # Rejected steering retains text and attachment chips; no turn/start fallback.
        prompt.set_text("Focus on tests")
        assert win.add_attachments([str(document)])
        win.send_prompt();params=rpc.calls[-1][2]
        assert rpc.calls[-1][1]=="turn/steer" and params["expectedTurnId"]=="interactive-turn"
        assert "sandboxPolicy" not in params and "model" not in params
        error("turn/steer")
        assert win.turn_id=="interactive-turn" and win.prompt_text()=="Focus on tests" and len(win.attachments)==1
        win.send_prompt();params=rpc.calls[-1][2];steer_request=rpc.calls[-1][0]
        steer_item={"id":"steered-input","clientId":params["clientUserMessageId"],"type":"userMessage","content":params["input"]}
        # User item can arrive before the steer RPC response.
        notification("item/started",{"turnId":"interactive-turn","item":steer_item})
        assert win.pending_steer is None and win.prompt_text()=="" and not win.attachments
        assert steer_request not in win.pending
        win.handle_message({"id":steer_request,"result":{"turnId":"interactive-turn"}})
        notification("item/completed",{"turnId":"interactive-turn","item":steer_item})
        assert names(win.buffer).count("Focus on tests")==1 and win.turn_id=="interactive-turn"
        # Questions use a separate one-shot response, independent of approval policy.
        notifications.clear();withdrawn.clear()
        questions=[{"id":"choice","header":"Approach","question":"Choose an approach","isOther":False,"isSecret":False,
                    "options":[{"label":"Option A","description":"First path"},{"label":"Option B","description":"Second path"}]},
                   {"id":"secret","header":"Input","question":"Optional fixture input","isOther":True,"isSecret":True,"options":None}]
        req={"id":801,"method":"item/tool/requestUserInput","params":{"threadId":win.thread_id,"turnId":"interactive-turn","itemId":"question-item","questions":questions,"isBlocking":True}}
        win.handle_message(req)
        assert 801 in win.questions and win.tabs.get_visible_child_name()=="approvals" and win.requests_btn.get_visible()
        assert notifications and notifications[-1][0]=="workbench-attention"
        assert "fixture input" not in str(notifications[-1])
        card=win.questions[801]["card"]
        assert not card.submit.get_sensitive() and not win.can_steer()
        # No option selected by default; choosing values is a real widget interaction.
        assert not any(c.get_active() for _,c in card.fields["choice"][0])
        card.fields["choice"][0][1][1].set_active(True)
        secret=card.fields["secret"][2];assert not secret.get_visibility()
        secret.set_text(" hidden value ")
        assert card.submit.get_sensitive()
        card.submit.emit("clicked")
        assert rpc.responses[-1]==(801,{"answers":{"choice":{"answers":["Option B"]},"secret":{"answers":[" hidden value "]}}})
        assert not win.questions and secret.get_text()=="" and win.can_steer()
        assert "hidden value" not in names(win.buffer) and "hidden value" not in names(win.activity.get_buffer())
        assert "workbench-attention" in withdrawn
        before=len(rpc.responses);win.handle_message(req);assert len(rpc.responses)==before
        # Stale questions are rejected, nonblocking requests do not block steering,
        # and server resolution clears forms and notification without submitting.
        stale={**req,"id":802,"params":{**req["params"],"turnId":"stale-turn"}}
        win.handle_message(stale);assert 802 not in win.questions and rpc.responses[-1]==(802,"rejected")
        nonblocking={**req,"id":803,"params":{**req["params"],"isBlocking":False}}
        win.handle_message(nonblocking);assert win.can_steer() and 803 in win.questions
        notification("serverRequest/resolved",{"requestId":803});assert not win.questions
        win.handle_message({**req,"id":804});win.questions[804]["card"].skip.emit("clicked")
        assert rpc.responses[-1]==(804,{"answers":{}})
        # Uncertain exact-turn delivery must never retry or silently start a new turn.
        prompt.set_text("Uncertain steering fixture");assert win.add_attachments([str(document)])
        win.send_prompt();rid=rpc.calls[-1][0]
        win.request_timeout(rid,win.transport_generation)
        assert win.session.phase=="uncertain" and win.prompt_text()=="Uncertain steering fixture" and len(win.attachments)==1
        calls=len(rpc.calls);win.send_prompt();assert len(rpc.calls)==calls
        notification("turn/completed",{"turn":{"id":"interactive-turn","status":"completed"}})
        assert not win.busy and not win.steer_mode and win.prompt_text()=="Uncertain steering fixture"
        assert notifications[-1][0]=="workbench-turn"
        win.notifications_btn.set_active(False);assert not win.notifications_enabled
        count=len(notifications);win.notify_turn("Muted fixture","Should not dispatch");assert len(notifications)==count
        assert __import__("json").loads(w.LAYOUT_STATE.read_text())["desktop_notifications"] is False
        win.notifications_btn.set_active(True)
        win.remove_attachment(str(document));prompt.set_text("")
        win.cancel_pending()
        # A metadata-only recheck must not discard a still-pending question for
        # the same active turn, and an acknowledgement after terminal state
        # still consumes the exact steering draft rather than permanently locking UI.
        win.switch_thread("interaction-recovery")
        prompt.set_text("Question recovery fixture");send_prompt()
        result("turn/start",{"turn":{"id":"recovery-turn","status":"inProgress"}})
        req_recover={**req,"id":805,"params":{**req["params"],"threadId":win.thread_id,"turnId":"recovery-turn"}}
        win.handle_message(req_recover)
        card=win.questions[805]["card"];card.fields["choice"][0][0][1].set_active(True)
        win.session.phase="uncertain";win.recover_session()
        result("thread/resume",{"thread":{"id":win.thread_id,"cwd":str(project),"status":{"type":"active"},"turns":[]},"approvalPolicy":"never","approvalsReviewer":"user","sandbox":{"type":"readOnly","networkAccess":False}})
        assert win.questions[805]["card"] is card and not card.skip.get_sensitive()
        header_id=next(i for i,m,p in reversed(rpc.calls) if m=="thread/turns/list" and p.get("itemsView")=="notLoaded" and i in win.pending)
        win.handle_message({"id":header_id,"result":{"data":[{"id":"recovery-turn","status":"inProgress"}]}})
        assert win.turn_id=="recovery-turn" and win.stop_btn.get_sensitive() and not card.skip.get_sensitive()
        assert win.reconnect_btn.get_visible() and not win.can_steer()
        win.cancel_pending();win.recover_session()
        result("thread/resume",{"thread":{"id":win.thread_id,"cwd":str(project),"status":{"type":"active"}},"approvalPolicy":"never","approvalsReviewer":"user","sandbox":{"type":"readOnly","networkAccess":False}})
        full={"data":[{"id":"recovery-turn","status":"inProgress","items":[],"itemsView":"notLoaded"}]}
        result("thread/turns/list",full)
        assert rpc.calls[-1][1]=="thread/items/list" and rpc.calls[-1][2]["turnId"]=="recovery-turn"
        assert not card.skip.get_sensitive()
        result("thread/items/list",{"data":[]})
        assert not card.skip.get_sensitive()
        result("thread/turns/list",full)
        assert win.turn_id=="recovery-turn" and card.fields["choice"][0][0][1].get_active() and card.skip.get_sensitive()
        card.skip.emit("clicked")
        assert rpc.responses[-1]==(805,{"answers":{}})
        prompt.set_text("Late steering acknowledgement");win.send_prompt();late_id=rpc.calls[-1][0]
        notification("turn/completed",{"turn":{"id":"recovery-turn","status":"completed"}})
        assert win.busy and win.pending_steer and win.prompt_text()=="Late steering acknowledgement"
        win.handle_message({"id":late_id,"result":{"turnId":"recovery-turn"}})
        assert not win.busy and win.pending_steer is None and not win.prompt_text()
        win.cancel_pending()
        print("PASS attachment drafts and native payload, steering exact turn and deduplication, question choices/secret/skip/resolution, mute and generic notifications",flush=True)

        # Effective MCP config, reviewed mutations, explicit live discovery,
        # exact-attempt OAuth and workspace-scoped native skill inputs.
        win.switch_thread("integrations-fixture")
        panel=win.integrations
        win.right_drawer.set_show_sidebar(True);win.tabs.set_visible_child_name("integrations")
        assert rpc.calls[-1][1]=="config/read"
        config_file=str(root/"config.toml")
        user={"type":"user","file":config_file,"profile":None}
        repo={"type":"project","dotCodexFolder":str(project/".codex")}
        base={"fixture_local":{"command":"/bin/true","args":["fixture-private-arg"],"env":{"TOKEN":"fixture-private-token"},"enabled":False},
              "fixture_http":{"url":"https://fixture.invalid/mcp?key=fixture-private-url","enabled":True},
              "fixture_plain":{"command":"/bin/true","enabled":False}}
        inherited={"inherited":{"url":"https://inherited.invalid/mcp","enabled":True}}
        def config_payload(version="v1"):
            return {"config":{"mcp_servers":{**base,**inherited}},"origins":{},
                   "layers":[{"name":user,"version":version,"config":{"mcp_servers":base},"disabledReason":None},
                             {"name":repo,"version":"repo","config":{"mcp_servers":inherited},"disabledReason":None}]}
        result("config/read",config_payload())
        assert len(panel.config.servers)==4 and "fixture-private" not in repr(panel.config)
        def select_mcp(name):
            r=panel.mcp_list.get_first_child()
            while r:
                if r.entry[1] and r.entry[1].name==name:panel.mcp_list.select_row(r);return
                r=r.get_next_sibling()
            raise AssertionError("Missing server")
        select_mcp("inherited");assert not panel.mcp_edit.get_sensitive() and not panel.mcp_remove.get_sensitive()
        select_mcp("fixture_local");assert panel.mcp_edit.get_sensitive() and panel.mcp_toggle.get_label()=="Enable server"
        assert "fixture-private" not in panel.mcp_details.get_text()
        original_present=Adw.MessageDialog.present;Adw.MessageDialog.present=lambda *_:None
        try:
            before=len(rpc.calls);panel.toggle_server();d=panel.dialog;d.response("cancel");assert len(rpc.calls)==before
            panel.toggle_server();panel.dialog.response("apply")
            assert rpc.calls[-1][1]=="config/batchWrite" and win.busy
            params=rpc.calls[-1][2]
            assert params["expectedVersion"]=="v1" and params["edits"]==[{"keyPath":"mcp_servers.fixture_local.enabled","value":True,"mergeStrategy":"replace"}]
            base["fixture_local"]["enabled"]=True
            result("config/batchWrite",{"status":"ok","version":"v2","filePath":config_file})
            result("config/read",config_payload("v2"));assert not win.busy
            # Newly added servers are disabled; even an HTTP query token is rejected.
            panel.open_editor();d=panel.dialog
            fields={e.get_placeholder_text():e for e in widgets(d.get_extra_child(),Gtk.Entry)}
            fields["Server name"].set_text("fixture_new")
            fields["HTTPS endpoint"].set_text("https://fixture.invalid/mcp")
            assert d.get_response_enabled("save")
            d.response("save")
            assert rpc.calls[-1][1]=="config/value/write"
            assert rpc.calls[-1][2]["value"]=={"enabled":False,"url":"https://fixture.invalid/mcp"}
            base["fixture_new"]=rpc.calls[-1][2]["value"]
            result("config/value/write",{"status":"ok","version":"v3","filePath":config_file})
            result("config/read",config_payload("v3"))
            select_mcp("fixture_local");panel.open_editor(panel.selected_config());d=panel.dialog
            fields={e.get_placeholder_text():e for e in widgets(d.get_extra_child(),Gtk.Entry)}
            assert fields["Arguments, shell-style quoting (no shell)"].get_text()==""
            fields["Executable name or absolute path"].set_text("/usr/bin/true")
            assert not d.get_response_enabled("save") # hidden credentials must not be rebound to another command
            d.response("cancel")
            select_mcp("fixture_plain");panel.open_editor(panel.selected_config());d=panel.dialog
            fields={e.get_placeholder_text():e for e in widgets(d.get_extra_child(),Gtk.Entry)}
            fields["Executable name or absolute path"].set_text("/usr/bin/true");d.response("save")
            assert rpc.calls[-1][2]["edits"]==[{"keyPath":"mcp_servers.fixture_plain.command","value":"/usr/bin/true","mergeStrategy":"replace"}]
            # A failed write may include secrets in the server error. Never render them.
            req_id=rpc.calls[-1][0];win.handle_message({"id":req_id,"error":{"message":"fixture-private-error"}})
            assert not win.busy and panel.config is None
            assert "fixture-private-error" not in names(win.activity.get_buffer()) and "fixture-private-error" not in names(win.buffer)
            panel.refresh_config();result("config/read",config_payload("v3"))
            select_mcp("fixture_new");panel.remove_server();panel.dialog.response("apply")
            assert rpc.calls[-1][2]["keyPath"]=="mcp_servers.fixture_new" and rpc.calls[-1][2]["value"] is None
            base.pop("fixture_new");result("config/value/write",{"status":"ok","version":"v4","filePath":config_file})
            result("config/read",config_payload("v4"))
            before=len(rpc.calls);panel.confirm_discovery();panel.dialog.response("cancel");assert len(rpc.calls)==before
            panel.confirm_discovery();panel.dialog.response("apply")
            assert rpc.calls[-1][1]=="mcpServerStatus/list" and rpc.calls[-1][2]["threadId"]==win.thread_id
            result("mcpServerStatus/list",{"data":[{"name":"fixture_http","environmentId":"local","runtimeStatus":"connected","authStatus":"oAuth","httpUrl":"https://fixture.invalid/mcp?secret=fixture-private-url",
                "tools":{"fixture_tool":{"description":"Fixture tool","inputSchema":{"secret":"fixture-private-schema"}}},"resources":[],"resourceTemplates":[]}],"nextCursor":"next"})
            assert rpc.calls[-1][2]["cursor"]=="next"
            result("mcpServerStatus/list",{"data":[],"nextCursor":None})
            assert not win.busy and len(panel.runtime)==1 and "fixture-private" not in repr(panel.runtime)
            select_mcp("fixture_http");assert "fixture_tool" in panel.tool_box.get_first_child().get_text()
            panel.confirm_oauth();panel.dialog.response("apply")
            assert rpc.calls[-1][1]=="mcpServer/oauth/login" and rpc.calls[-1][2]["name"]=="fixture_http"
            result("mcpServer/oauth/login",{"authorizationUrl":"https://fixture.invalid/oauth?state=fixture-private-auth","loginId":"login-1"})
            assert panel.oauth_bar.get_visible() and panel.oauth["loginId"]=="login-1"
            notification("mcpServer/oauthLogin/completed",{"name":"fixture_http","loginId":"stale","success":True})
            assert panel.oauth
            notification("mcpServer/oauthLogin/completed",{"name":"fixture_http","loginId":"login-1","success":True})
            assert panel.oauth is None and "OAuth completed" in panel.mcp_status.get_text()
            panel.confirm_reload();panel.dialog.response("apply")
            assert rpc.calls[-1][1]=="config/mcpServer/reload"
            result("config/mcpServer/reload",{})
        finally:Adw.MessageDialog.present=original_present
        panel.stack.set_visible_child_name("skills");assert rpc.calls[-1][1]=="skills/list"
        skill_file=str(project/"fixture-skill"/"SKILL.md")
        def skills_payload(enabled=True):
            return {"data":[{"cwd":str(project),"skills":[{"name":"fixture-skill","description":"Offline skill","path":skill_file,"scope":"repo","enabled":enabled,"pluginId":None},
                    {"name":"system-skill","description":"Managed skill","path":str(root/"system"/"SKILL.md"),"scope":"system","enabled":True,"pluginId":None}],"errors":[]}]}
        result("skills/list",skills_payload())
        def select_skill(name):
            r=panel.skill_list.get_first_child()
            while r:
                if r.skill.ref.name==name:panel.skill_list.select_row(r);return
                r=r.get_next_sibling()
            raise AssertionError("Missing skill")
        select_skill("system-skill");assert not panel.skill_toggle.get_sensitive()
        select_skill("fixture-skill");assert panel.skill_attach.get_sensitive();panel.skill_attach.emit("clicked")
        assert len(win.selected_skills)==1 and win.attachment_bar.get_visible()
        win.switch_thread("other-skill-draft");assert not win.selected_skills
        win.switch_thread("integrations-fixture");assert len(win.selected_skills)==1
        prompt.set_text("Use fixture skill");send_prompt()
        params=rpc.calls[-1][2]
        assert rpc.calls[-1][1]=="turn/start" and params["input"][-1]=={"type":"skill","name":"fixture-skill","path":skill_file}
        result("turn/start",{"turn":{"id":"skill-turn","status":"inProgress"}})
        assert not win.selected_skills and not panel.skill_toggle.get_sensitive()
        notification("turn/completed",{"turn":{"id":"skill-turn","status":"completed"}})
        select_skill("fixture-skill")
        Adw.MessageDialog.present=lambda *_:None
        try:
            panel.toggle_skill();panel.dialog.response("apply")
            assert rpc.calls[-1][1]=="skills/config/write" and rpc.calls[-1][2]=={"path":skill_file,"enabled":False}
            result("skills/config/write",{"effectiveEnabled":False});result("skills/list",skills_payload(False))
            select_skill("fixture-skill");assert not panel.skill_attach.get_sensitive() and panel.skill_toggle.get_label()=="Enable"
        finally:Adw.MessageDialog.present=original_present
        # A stale catalog must not be accepted after changing workspace.
        panel.refresh_skills(force=True);stale_id=rpc.calls[-1][0]
        win.open_workspace_path(sub)
        assert win.project==sub
        win.handle_message({"id":stale_id,"result":skills_payload()})
        assert not panel.skills_loaded and not panel.skills
        win.tabs.set_visible_child_name("reference")
        win.open_workspace_path(project);win.cancel_pending()
        print("PASS MCP redaction, version-checked add/edit/toggle/remove, discovery pagination, OAuth identity, reload and skill discovery/attachment/toggle/stale guard",flush=True)
        # Workflow: task linkage, automatic checkpoint, draft-only fresh handover,
        # and native review with differing event and active turn identifiers.
        wf=win.workflow
        win.switch_thread("task-source")
        win.tabs.set_visible_child_name("workflow")
        previous_width=win.side_widths["inspector"]
        win.resize_side("inspector",w.MIN_SIDE_WIDTHS["inspector"])
        layout.allocate(1440,900,-1,None)
        minimum,natural,_,_=wf.measure(Gtk.Orientation.HORIZONTAL,-1)
        assert minimum<=w.MIN_SIDE_WIDTHS["inspector"],(minimum,natural)
        win.resize_side("inspector",previous_width)
        Adw.MessageDialog.present=lambda *_:None
        try:
            wf.edit_task()
            entries=widgets(wf.dialog.get_extra_child(),Gtk.Entry)
            entries[0].set_text("Fixture task")
            wf.dialog.response("apply")
            task=wf.item("tasks")
            assert task["title"]=="Fixture task" and task["status"]=="To do"
            wf.link();wf.dialog.response("apply")
            assert wf.item("tasks")["thread"]=="task-source" and wf.item("tasks")["status"]=="In progress"
            prompt.set_text("Task fixture prompt");send_prompt()
            result("turn/start",{"turn":{"id":"task-turn","status":"inProgress"}})
            notification("turn/plan/updated",{"turnId":"task-turn","plan":[{"step":"Check fixture","status":"pending"}]})
            git("commit","--allow-empty","-m","Final checkpoint fixture")
            final_head=subprocess.check_output(["git","-C",str(project),"rev-parse","HEAD"],text=True).strip()
            notification("turn/completed",{"turn":{"id":"task-turn","status":"completed"}})
            assert len(wf.board["checkpoints"])==1 and "Check fixture" in wf.board["checkpoints"][0]["text"]
            provisional=wf.board["checkpoints"][0]["id"]
            wait_for(lambda:"Post-turn Git observation" in wf.board["checkpoints"][0]["text"])
            assert wf.board["checkpoints"][0]["id"]==provisional and "HEAD "+final_head in wf.board["checkpoints"][0]["text"]
            assert wf.item("tasks")["status"]=="In progress"
            assert wf.store.load()==wf.board
            prompt.set_text("Unsent source draft")
            def fresh(ident):
                return {"thread":{"id":ident,"cwd":str(project),"status":{"type":"idle"}},"sandbox":{"type":"readOnly","networkAccess":False},"approvalPolicy":"never"}
            before=len([c for c in rpc.calls if c[1]=="turn/start"])
            wf.handover();wf.dialog.response("cancel");assert win.thread_id=="task-source"
            wf.handover();wf.dialog.response("apply")
            assert next(c[2] for c in reversed(rpc.calls) if c[1]=="thread/start")["sandbox"]=="read-only"
            result("thread/start",fresh("handover-thread"))
            assert win.thread_id=="handover-thread" and "Handover: Fixture task" in win.prompt_text()
            assert len([c for c in rpc.calls if c[1]=="turn/start"])==before
            assert wf.item("tasks")["thread"]=="task-source"
            win.switch_thread("task-source");assert win.prompt_text()=="Unsent source draft"
            win.switch_thread("handover-thread");assert "Handover: Fixture task" in win.prompt_text()
            # A persisted pending link is enough to reconstruct an exact missed terminal
            # checkpoint from history, without inventing plan progress.
            win.switch_thread("task-source")
            wf.turn_started({"id":"missed-turn","status":"inProgress"})
            assert wf.item("tasks")["pending"]["turn"]=="missed-turn"
            wf.disconnected();wf.board=wf.store.load()
            wf.observe_history([{"id":"unrelated","status":"completed","items":[]}])
            assert len(wf.board["checkpoints"])==1
            wf.observe_history([{"id":"missed-turn","status":"completed","items":[]}])
            assert len(wf.board["checkpoints"])==1
            wf.observe_history([{"id":"missed-turn","status":"completed","items":[]}],verified=True)
            assert len(wf.board["checkpoints"])==2 and "pending" not in wf.item("tasks")
            wf.observe_history([{"id":"missed-turn","status":"completed","items":[]}])
            assert len(wf.board["checkpoints"])==2
            win.switch_thread("handover-thread")
            # Fail closed if thread policy differs from the requested safe settings.
            win.open_workflow_session(review=({"type":"custom","instructions":"Fixture"},"Custom review"))
            invalid=fresh("bad-thread");invalid["sandbox"]["networkAccess"]=True
            result("thread/start",invalid)
            assert win.thread_id=="handover-thread" and not win.busy and not wf.board["reviews"]
            # Confirm the review target before issuing a single native request.
            wf.review_dialog()
            dropdowns=widgets(wf.dialog.get_extra_child(),Gtk.DropDown)
            dropdowns[0].set_selected(3)
            widgets(wf.dialog.get_extra_child(),Gtk.Entry)[0].set_text("Review fixture only")
            wf.dialog.response("apply");wait_for(lambda:wf.dialog is not None)
            wf.dialog.response("apply")
            result("thread/start",fresh("review-thread"))
            assert rpc.calls[-1][1]=="review/start" and rpc.calls[-1][2]["target"]["type"]=="custom"
            notification("item/started",{"turnId":"review-alias","item":{"type":"enteredReviewMode","id":"entered","review":"fixture"}})
            result("review/start",{"reviewThreadId":"review-thread","turn":{"id":"review-alias","status":"inProgress"}})
            assert win.turn_id is None and win.session.phase=="starting"
            notification("turn/started",{"turn":{"id":"review-actual","status":"inProgress"}})
            assert win.turn_id=="review-actual" and not win.can_steer()
            win.stop_turn()
            assert rpc.calls[-1][2]["turnId"]=="review-actual"
            result("turn/interrupt",{})
            notification("item/completed",{"turnId":"review-alias","item":{"type":"exitedReviewMode","id":"report","review":"**Fixture finding**"}})
            notification("turn/completed",{"turn":{"id":"review-alias","status":"interrupted"}})
            review=wf.item("reviews")
            assert not win.busy and review["status"]=="interrupted" and review["turn"]=="review-actual" and review["event_turn"]=="review-alias"
            assert review["report"]=="**Fixture finding**" and "Fixture finding" in names(win.buffer)
            notification("item/completed",{"threadId":"other-thread","turnId":"review-alias","item":{"type":"exitedReviewMode","id":"spoof","review":"wrong"}})
            assert wf.item("reviews")["report"]=="**Fixture finding**"
            # Workspace board is isolated; returning restores records from disk.
            win.open_workspace_path(sub);assert not wf.board["tasks"] and not wf.board["reviews"]
            win.open_workspace_path(project);assert len(wf.board["tasks"])==1 and len(wf.board["checkpoints"])==2 and len(wf.board["reviews"])==1
            win.cancel_pending()
        finally:Adw.MessageDialog.present=original_present
        win.tabs.set_visible_child_name("reference")
        print("PASS task persistence/link/checkpoints, safe handover draft isolation, verified review sandbox, alias correlation, interruption and scope",flush=True)
        # Actual local linked trees and a fixture-only multi-agent transport.
        import worktree_model as wt
        from worktree_ui import WorktreeWindow
        from workflow_model import record
        tree_a=wt.create(project,wt.create_plan(project,root/"agent-a","smoke-agent-a"))
        tree_b=wt.create(project,wt.create_plan(project,root/"agent-b","smoke-agent-b"))
        manager=WorktreeWindow(win);wait_for(lambda:len(manager.trees)>=3 and not manager.loading)
        assert manager.buttons["add"].get_sensitive()
        primary=next(i for i in manager.trees if i.main)
        assert primary.path==str(project)
        manager.list.select_row(manager.list.get_row_at_index(manager.trees.index(primary)))
        assert not manager.buttons["remove"].get_sensitive()
        manager.close_window()
        pool=win.agents
        wf.mutate(lambda b:b["tasks"].insert(0,record(title="Delegated fixture",notes="Inspect this worktree",status="To do",thread="")))
        win.switch_thread("foreground-fixture");prompt.set_text("Foreground draft")
        win.tabs.set_visible_child_name("agents")
        width=win.side_widths["inspector"];win.resize_side("inspector",w.MIN_SIDE_WIDTHS["inspector"]);layout.allocate(1440,900,-1,None)
        assert pool.measure(Gtk.Orientation.HORIZONTAL,-1)[0]<=w.MIN_SIDE_WIDTHS["inspector"]
        assert abs(win.right_drawer.get_sidebar().get_width()-w.MIN_SIDE_WIDTHS["inspector"])<=2,(win.right_drawer.get_sidebar().get_width(),win.side_effective,win.right_drawer.get_sidebar().measure(Gtk.Orientation.HORIZONTAL,-1),win.right_drawer.get_show_sidebar())
        win.resize_side("inspector",width)
        def pool_result(method,payload):
            rid=next(i for i,m,_ in reversed(rpc.calls) if m==method and i in pool.pending)
            win.handle_message({"id":rid,"result":payload})
        def thread_payload(ident,tree,mode,approval):
            sandbox={"type":"workspaceWrite" if mode=="workspace-write" else "readOnly","networkAccess":False}
            if mode=="workspace-write":sandbox.update(writableRoots=[tree.path],excludeSlashTmp=False,excludeTmpdirEnvVar=False)
            return {"thread":{"id":ident,"cwd":tree.path,"status":{"type":"idle"}},"sandbox":sandbox,"approvalPolicy":approval,"approvalsReviewer":"user"}
        def select_agent(job):
            pool.chosen=job.data["id"];pool.render()
        Adw.MessageDialog.present=lambda *_:None
        try:
            # Launch via visible dialog and target preflight, not by injecting a turn.
            pool.launch_dialog();wait_for(lambda:pool.dialog is not None)
            fields=pool.dialog.get_extra_child();entries=widgets(fields,Gtk.Entry);entries[0].set_text("First fixture")
            dd=widgets(fields,Gtk.DropDown);assert len(dd)==7
            dd[0].set_selected(1)
            dd[1].set_selected(next(i for i in range(dd[1].get_model().get_n_items()) if tree_a.path in dd[1].get_model().get_string(i)))
            dd[2].set_selected(1);dd[3].set_selected(1);dd[6].set_selected(1)
            pool.dialog.response("apply");wait_for(lambda:pool.dialog is not None);pool.dialog.response("apply")
            wait_for(lambda:any(m=="thread/start" and i in pool.pending for i,m,_ in rpc.calls))
            pool_result("thread/start",thread_payload("agent-thread-a",tree_a,"workspace-write","on-request"))
            wait_for(lambda:any(m=="turn/start" and i in pool.pending for i,m,_ in rpc.calls))
            a=next(j for j in pool.jobs.values() if j.data["thread"]=="agent-thread-a")
            assert rpc.calls[-1][1]=="turn/start" and rpc.calls[-1][2]["cwd"]==tree_a.path
            assert rpc.calls[-1][2]["sandboxPolicy"]["writableRoots"]==[tree_a.path] and rpc.calls[-1][2]["approvalsReviewer"]=="user"
            before=len(rpc.responses)
            early={"id":2199,"method":"item/commandExecution/requestApproval","params":{"threadId":a.data["thread"],"turnId":"agent-turn-a","itemId":"early","command":"echo fixture","cwd":tree_a.path}}
            notification("turn/started",{"threadId":a.data["thread"],"turn":{"id":"agent-turn-a","status":"inProgress"}})
            win.handle_message(early)
            assert a.launch_pending and not a.requests and len(rpc.responses)==before and not a.assignment_verified
            pool_result("turn/start",{"turn":{"id":"agent-turn-a","status":"inProgress","items":[launch_command(tree_a.path)]}})
            assert a.data["status"]=="running" and wf.item("tasks") is not None
            assert a.assignment_verified and a.data["assignment_turn"]=="agent-turn-a" and 2199 in a.requests
            pool.decide(a,2199,"decline")
            assert rpc.responses[-1]==(2199,{"decision":"decline"})
            assert win.busy and not win.new_btn.get_sensitive() and not win.git_inspector.commit_btn.get_sensitive()
            assert win.prompt_text()=="Foreground draft" and win.thread_id=="foreground-fixture"
            a_recovered=thread_payload(a.data["thread"],tree_a,"workspace-write","on-request")
            a_recovered["thread"]["status"]={"type":"active"}
            def agent_command_reply(item):
                pool_result("thread/resume",a_recovered)
                pool_result("thread/turns/list",{"data":[{"id":"agent-turn-a","status":"inProgress","items":[item]}]})
            select_agent(a)
            launch_button(a.data["thread"],"agent-turn-a",tree_a.path,pool.request_box,pool.buttons["recheck"],agent_command_reply,19641)
            launch_button(a.data["thread"],"agent-turn-a",tree_a.path,pool.request_box,pool.buttons["recheck"],agent_command_reply,19644,late=True)
            print("PASS D16 Agents requires fresh verification after inline and late command conflicts",flush=True)
            # A second agent can start despite the main composer being locked.
            assert pool.can_launch()
            pool.validate_and_launch(str(project),tree_b,"Second fixture","Reviewer","read-only","never",None,"Inspect fixture",{})
            wait_for(lambda:any(m=="thread/start" and i in pool.pending for i,m,_ in rpc.calls))
            pool_result("thread/start",thread_payload("agent-thread-b",tree_b,"read-only","never"))
            wait_for(lambda:any(m=="turn/start" and i in pool.pending for i,m,_ in rpc.calls))
            b=next(j for j in pool.jobs.values() if j.data["thread"]=="agent-thread-b")
            notification("turn/started",{"threadId":b.data["thread"],"turn":{"id":"agent-turn-b","status":"inProgress"}})
            pool_result("turn/start",{"turn":{"id":"agent-turn-b","status":"inProgress"}})
            assert len(pool.active)==2 and pool.store.load()["agents"][0]["thread"]=="agent-thread-a"
            # A lower limit applies to the next dispatch, including a stale dialog.
            select_agent(b)
            assert win.change_preferences({"agent_limit":1})
            assert len(pool.active)==2 and pool.summary.get_text()=="2/1 active"
            assert pool.buttons["stop"].get_sensitive() and not pool.buttons["add"].get_sensitive()
            sent=len(rpc.calls)
            pool.launch(str(project),primary,"Stale","Reviewer","read-only","never",None,"Inspect",{})
            assert len(rpc.calls)==sent and len(pool.jobs)==2
            # Simulate two other occupied worktrees. Raising the limit must enable
            # a fifth admission without changing existing execution identities.
            from agent_pool_model import AgentJob
            for n in ("c","d"):
                extra=AgentJob(dict(b.data,id=n,thread="thread-"+n,cwd=str(root/n),
                                    turn="turn-"+n,assignment_turn="turn-"+n))
                extra.live=extra.policy_verified=True
                pool.jobs[n]=extra
            assert win.change_preferences({"agent_limit":4})
            assert pool.summary.get_text()=="4/4 active" and not pool.buttons["add"].get_sensitive()
            assert win.change_preferences({"agent_limit":5})
            assert pool.summary.get_text()=="4/5 active" and pool.buttons["add"].get_sensitive()
            pool.launch(str(project),tree_b,"Busy","Reviewer","read-only","never",None,"Inspect",{})
            assert len(rpc.calls)==sent and len(pool.jobs)==4
            with mock.patch.object(pool,"save",return_value=True), mock.patch.object(pool,"rpc_request") as dispatch:
                pool.launch(str(project),primary,"Fifth","Reviewer","read-only","never",None,"Inspect",{})
                assert dispatch.call_count==1 and dispatch.call_args.args[1]=="thread/start"
                assert len(pool.active)==5 and not pool.buttons["add"].get_sensitive()
                del pool.jobs[pool.chosen]
            del pool.jobs["c"],pool.jobs["d"]
            assert win.change_preferences({"agent_limit":4})
            select_agent(b)
            print("PASS live concurrency limit, stale launch refusal, fifth slot and worktree exclusion",flush=True)
            notification("turn/plan/updated",{"threadId":a.data["thread"],"turnId":"agent-turn-a","plan":[{"step":"Fixture plan","status":"inProgress"}]})
            notification("thread/tokenUsage/updated",{"threadId":b.data["thread"],"turnId":"agent-turn-b","tokenUsage":{"total":{"totalTokens":42}}})
            notification("item/agentMessage/delta",{"threadId":b.data["thread"],"turnId":"agent-turn-b","itemId":"msg","delta":"Reviewer fixture"})
            notification("item/agentMessage/delta",{"threadId":a.data["thread"],"turnId":"agent-turn-b","itemId":"wrong","delta":"Wrong agent"})
            assert a.activity.plan==[("Fixture plan","inProgress")] and b.tokens==42 and b.output=="Reviewer fixture" and not a.output
            request={"id":2200,"method":"item/commandExecution/requestApproval","params":{"threadId":a.data["thread"],"turnId":"agent-turn-a","itemId":"approval","command":"echo fixture","cwd":tree_a.path}}
            win.handle_message(request)
            assert 2200 in a.requests and not b.requests and not win.approvals and win.tabs.get_visible_child_name()=="agents"
            assert not pool.buttons["steer"].get_sensitive()
            approve_once(pool.request_box).emit("clicked")
            assert rpc.responses[-1]==(2200,{"decision":"accept"})
            win.handle_message({**request,"id":2201,"params":{**request["params"],"threadId":b.data["thread"],"turnId":"agent-turn-b"}})
            assert rpc.responses[-1]==(2201,{"decision":"decline"}) and not b.requests
            q={"id":2202,"method":"item/tool/requestUserInput","params":{"threadId":b.data["thread"],"turnId":"agent-turn-b","questions":questions,"isBlocking":True}}
            win.handle_message(q)
            card=pool.request_widgets[2202];card.fields["choice"][0][0][1].set_active(True);card.fields["secret"][2].set_text("fixture-secret")
            card.submit.emit("clicked")
            assert not b.requests and card.fields["secret"][2].get_text()=="" and rpc.responses[-1][0]==2202
            # Regression: preserve requests received before resume and turn listing confirm identity.
            pool.disconnected();assert a.data["status"]==b.data["status"]=="unverified"
            select_agent(a);pool.recheck()
            before=len(rpc.responses)
            win.handle_message({**request,"id":2203})
            pool_result("thread/resume",a_recovered)
            win.handle_message({**q,"id":2204,"params":{**q["params"],"threadId":a.data["thread"],"turnId":"agent-turn-a"}})
            win.handle_message({**request,"id":2205})
            notification("serverRequest/resolved",{"threadId":a.data["thread"],"turnId":"agent-turn-a","requestId":2205})
            assert len(rpc.responses)==before and not a.requests
            pool_result("thread/turns/list",{"data":[{"id":"agent-turn-a","status":"inProgress","items":[]}],"nextCursor":None})
            assert win.resolved_requests.matches(2205,dict(threadId=a.data["thread"],turnId="agent-turn-a"))
            assert set(a.requests)=={2203,2204} and len(rpc.responses)==before and pool.can_answer_questions(2204)
            pool.decide(a,2203,"decline");pool.answer_questions(2204,{},skip=True)
            assert not a.requests and rpc.responses[-2:]==[(2203,{"decision":"decline"}),(2204,{"answers":{}})]
            scope={"threadId":a.data["thread"],"turnId":"agent-turn-a","itemId":"file-op"}
            notification("item/started",{**scope,"item":patch_item("ORIGINAL")})
            win.handle_message({"id":19490,"method":"item/fileChange/requestApproval","params":scope})
            file_card=a.requests[19490];prior=file_card["token"]
            assert file_card["preview"][2] and "ORIGINAL" in file_card["preview"][1]
            pool.stop_dialog();pool.dialog.response("apply")
            win.handle_message({"id":rpc.calls[-1][0],"error":{"message":"Active turn mismatch"}})
            pool.recheck();pool_result("thread/resume",a_recovered)
            notification("item/fileChange/patchUpdated",{**scope,"changes":patch_item("REVISED")["changes"]})
            assert prior is not file_card["token"] and not file_card["preview"][2]
            win.handle_message({"id":rpc.calls[-1][0],"error":{"message":"History unavailable"}})
            for items,valid in (([],False),([patch_item("ORIGINAL")],False),([patch_item("REVISED")],True)):
                assert pool.buttons["recheck"].get_sensitive()
                pool.recheck();pool_result("thread/resume",a_recovered)
                head={"data":[{"id":"agent-turn-a","status":"inProgress","items":[],"itemsView":"notLoaded"}]}
                pool_result("thread/turns/list",head)
                assert not a.assignment_verified
                pool_result("thread/items/list",{"data":[{"turnId":"agent-turn-a","item":item} for item in items]})
                assert not a.assignment_verified
                pool_result("thread/turns/list",head)
                if not valid:assert not file_card["preview"][2]
            assert file_card["preview"][2] and "REVISED" in file_card["preview"][1]
            pool.decide(a,19490,"accept",reviewed_token=prior);pool.decide(a,19490,"accept")
            assert 19490 in a.requests
            pool.decide(a,19490,"decline",reviewed_token=file_card["token"]);assert not a.requests
            print("PASS agent file approval requires a matching full patch after failed Recheck",flush=True)
            def next_patch(text):
                return dict(patch_item(text),id="another-patch")
            scope={**scope,"itemId":"another-patch"}
            before=len(rpc.responses)
            notification("item/started",{**scope,"item":next_patch("KNOWN")})
            win.handle_message({"id":19491,"method":"item/fileChange/requestApproval","params":scope})
            file_card=a.requests[19491];prior=file_card["token"]
            assert file_card["preview"][2]
            notification("item/started",{**scope,"item":dict(next_patch("FOREIGN"),threadId="foreign")})
            assert file_card["token"] is not prior and not file_card["preview"][2]
            assert "FOREIGN" not in file_card["preview"][1] and pool.buttons["recheck"].get_sensitive()
            pool.decide(a,19491,"accept",reviewed_token=prior)
            assert len(rpc.responses)==before
            pool.recheck();pool_result("thread/resume",a_recovered)
            pool_result("thread/turns/list",{"data":[{"id":"agent-turn-a","status":"inProgress",
                                                    "items":[next_patch("CURRENT")]}]})
            assert file_card["preview"][2] and "CURRENT" in file_card["preview"][1]
            pool.decide(a,19491,"accept",reviewed_token=prior)
            assert len(rpc.responses)==before and 19491 in a.requests
            pool.decide(a,19491,"decline",reviewed_token=file_card["token"])
            assert not a.requests
            print("PASS D10 agent revokes a visible approval on conflicting live ownership",flush=True)
            command_buttons(a.data["thread"],"agent-turn-a",tree_a.path,pool.request_box,
                            pool.buttons["recheck"],agent_command_reply,19610)
            replay_command_request(a.data["thread"],"agent-turn-a",tree_a.path,pool.request_box,a.requests,19630)
            print("PASS D14 Agents panel keeps exact duplicates and retires conflicting approval callbacks",flush=True)
            assert not a.requests
            print("PASS D10/D13 Agents command buttons require current operation, command and directory",flush=True)
            file_recheck_buttons(a.data["thread"],"agent-turn-a",pool.request_box,pool.buttons["recheck"],
                                 lambda:pool_result("thread/resume",a_recovered),pool_result,19710)
            # A different effective policy is not eligible to present or accept approvals.
            pool.disconnected();select_agent(a);pool.recheck()
            win.handle_message({**request,"id":2206})
            changed_policy={**a_recovered,"approvalPolicy":"never"}
            pool_result("thread/resume",changed_policy)
            pool_result("thread/turns/list",{"data":[{"id":"agent-turn-a","status":"inProgress","items":[]}],"nextCursor":None})
            assert a.data["status"]=="unverified" and not a.requests and rpc.responses[-1]==(2206,{"decision":"decline"})
            select_agent(a);pool.recheck();pool_result("thread/resume",a_recovered)
            pool_result("thread/turns/list",{"data":[{"id":"agent-turn-a","status":"inProgress","items":[]}],"nextCursor":None})
            assert a.data["status"]=="running"
            select_agent(b);pool.recheck()
            b_recovered=thread_payload(b.data["thread"],tree_b,"read-only","never");b_recovered["thread"]["status"]={"type":"active"}
            pool_result("thread/resume",b_recovered)
            pool_result("thread/turns/list",{"data":[{"id":"agent-turn-b","status":"inProgress","items":[]}],"nextCursor":None})
            select_agent(a);pool.steer_dialog();widgets(pool.dialog.get_extra_child(),Gtk.Entry)[0].set_text("Check the fixture")
            pool.dialog.response("apply")
            assert rpc.calls[-1][1]=="turn/steer" and rpc.calls[-1][2]["expectedTurnId"]=="agent-turn-a"
            pool_result("turn/steer",{"turnId":"agent-turn-a"})
            win.handle_message({**request,"id":2210})
            question={**q,"id":2221,"params":{**q["params"],"threadId":a.data["thread"],"turnId":"agent-turn-a"}}
            win.handle_message(question)
            win.handle_message({**request,"id":2222})
            old_token=a.requests[2210]["token"]
            pending_card=pool.request_widgets[2221]
            pending_card.fields["secret"][2].set_text("fixture-only")
            before=len(rpc.responses)
            assert set(a.requests)=={2210,2221,2222}
            pool.stop_dialog();pool.dialog.response("apply")
            win.handle_message({"id":rpc.calls[-1][0],"error":{"message":"Active turn mismatch"}})
            assert a.needs_recheck and not a.assignment_verified and not a.execution.can_stop
            assert b.assignment_verified and pool.buttons["recheck"].get_sensitive()
            assert 2210 in a.requests and not pool.can_answer_questions(2210)
            for attempt in range(2):
                pool.recheck();pool_result("thread/resume",a_recovered)
                if attempt==0:
                    notification("serverRequest/resolved",{"threadId":a.data["thread"],"turnId":"agent-turn-a","requestId":2222})
                    win.handle_message({**request,"id":2223})
                assert rpc.calls[-1][1]=="thread/turns/list"
                win.handle_message({"id":rpc.calls[-1][0],"error":{"message":"History unavailable"}})
                assert a.needs_recheck and not a.execution.can_stop and not pool.buttons["steer"].get_sensitive()
                assert set(a.requests)=={2210,2221,2223} and not any(pool.can_answer_questions(i) for i in a.requests)
                assert len(rpc.responses)==before and b.assignment_verified
            pool.recheck();pool_result("thread/resume",changed_policy)
            pool_result("thread/turns/list",{"data":[{"id":"agent-turn-a","status":"inProgress","items":[]}]})
            assert set(a.requests)=={2210,2221,2223} and not any(pool.can_answer_questions(i) for i in a.requests)
            assert not a.assignment_verified and len(rpc.responses)==before
            pool.recheck();pool_result("thread/resume",a_recovered)
            pool_result("thread/turns/list",{"data":[{"id":"agent-turn-a","status":"inProgress","items":[]}]})
            assert a.assignment_verified and a.execution.can_stop and pool.can_answer_questions(2210)
            win.handle_message({**request,"id":2222})
            pool.decide(a,2210,"accept",reviewed_token=old_token)
            assert set(a.requests)=={2210,2221,2223} and all(pool.can_answer_questions(i) for i in a.requests)
            assert len(rpc.responses)==before and not pool.buttons["steer"].get_sensitive()
            assert pool.request_widgets[2221].fields["secret"][2].get_text()=="fixture-only"
            pool.answer_questions(2221,{},skip=True)
            assert pending_card.fields["secret"][2].get_text()==""
            pool.decide(a,2223,"decline");pool.decide(a,2210,"decline")
            assert not a.requests and len(rpc.responses)==before+3
            print("PASS approvals, draft answers and resolutions survive two failed agent Rechecks",flush=True)
            pool.stop_dialog();pool.dialog.response("apply")
            assert rpc.calls[-1][1]=="turn/interrupt" and rpc.calls[-1][2]=={"threadId":"agent-thread-a","turnId":"agent-turn-a"}
            for _ in range(2):
                notification("turn/completed",{"threadId":a.data["thread"],"turn":{"id":"agent-turn-a","status":"interrupted"}})
                assert a.active and not a.execution.can_stop and not pool.can_launch()
                assert not any(c["turn"]=="agent-turn-a" for c in wf.board["checkpoints"])
            pool_result("turn/interrupt",{})
            assert sum(c["turn"]=="agent-turn-a" for c in wf.board["checkpoints"])==1
            print("PASS background Stop confirms an early completion exactly once",flush=True)
            assert a.data["status"]=="interrupted" and b.data["status"]=="running" and win.busy
            assert any(c.get("workspace")==tree_a.path for c in wf.board["checkpoints"])
            wait_for(lambda:a.data["id"] not in pool.finalizing)
            assert a.activity.baseline.available and a.activity.current.available
            # A disconnect never replays prompts; reconcile the exact saved turn.
            pool.disconnected();assert b.data["status"]=="unverified" and win.busy
            select_agent(b);pool.recheck()
            recovered=thread_payload(b.data["thread"],tree_b,"read-only","never");recovered["thread"]["status"]={"type":"active"}
            pool_result("thread/resume",recovered)
            pool_result("thread/turns/list",{"data":[{"id":"agent-turn-b","status":"inProgress","items":[]}],"nextCursor":None})
            assert b.data["status"]=="running" and pool.buttons["stop"].get_sensitive()
            notification("turn/completed",{"threadId":b.data["thread"],"turn":{"id":"agent-turn-b","status":"completed"}})
            wait_for(lambda:not pool.blocking)
            assert not pool.active and not win.busy and win.prompt_text()=="Foreground draft"
            assert not pool.pending and not pool.store.load()["agents"][0]["status"] in ("running","unverified")
            for ix,order in enumerate(stop_orders):
                tid=f"stop-agent-{ix}"
                live={"id":f"stop-agent-turn-{ix}","status":"inProgress"}
                other={"id":f"next-agent-turn-{ix}","status":"inProgress"}
                linked=record(title="Stop order fixture",notes="",status="Blocked",thread="")
                assert wf.mutate(lambda board:board["tasks"].insert(0,linked))
                meta=thread_payload(tid,tree_a,"read-only","never")
                pool.launch(str(project),tree_a,tid,"Reviewer","read-only","never",linked,"Fixture",{})
                pool_result("thread/start",meta)
                wait_for(lambda:any(m=="turn/start" and i in pool.pending for i,m,_ in rpc.calls))
                pool_result("turn/start",{"turn":live})
                job=next(j for j in pool.jobs.values() if j.data["thread"]==tid)
                select_agent(job)
                assert job.assignment_verified and job.data["task"]==linked["id"]
                pool.stop_dialog();pool.dialog.response("apply")
                failed=reject_interrupt(tid,live,order)
                assert job.needs_recheck and not job.execution.can_stop and not job.assignment_verified
                assert pool.buttons["recheck"].get_sensitive() and not pool.buttons["steer"].get_sensitive()
                pool.recheck();meta["thread"]["status"]={"type":"active"}
                pool_result("thread/resume",meta)
                pool_result("thread/turns/list",{"data":[other,failed]})
                assert job.data["turn"]==other["id"] and job.execution.can_stop and not job.assignment_verified
                notification("turn/completed",{"threadId":tid,"turn":dict(other,status="interrupted")})
                wait_for(lambda:not pool.blocking)
                assert not win.busy and not any(c["task"]==linked["id"] for c in wf.board["checkpoints"])
                pool.jobs.pop(job.data["id"]);pool.changed(True)
                assert wf.mutate(lambda board:board["tasks"].remove(next(t for t in board["tasks"] if t["id"]==linked["id"])))
            print("PASS background Stop in all six orders of error, completion and rejected interrupt",flush=True)
            # D15. The server resolves a request before it reaches Agents.
            # Its delayed identity still guards the launch against a new turn.
            tid="resolution-before-request"
            linked=record(title="Resolved launch",notes="",status="Blocked",thread="")
            assert wf.mutate(lambda board:board["tasks"].insert(0,linked))
            meta=thread_payload(tid,tree_a,"read-only","on-request")
            pool.launch(str(project),tree_a,tid,"Reviewer","read-only","on-request",linked,"Fixture",{})
            pool_result("thread/start",meta)
            wait_for(lambda:any(m=="turn/start" and i in pool.pending for i,m,_ in rpc.calls))
            job=next(j for j in pool.jobs.values() if j.data["thread"]==tid)
            select_agent(job)
            before=len(rpc.responses)
            old=dict(id="resolved-agent-turn",status="completed",items=[])
            replacement=dict(id="next-agent-turn",status="inProgress",items=[])
            notification("serverRequest/resolved",dict(threadId=tid,requestId=19645))
            win.handle_message(dict(id=19645,method="item/commandExecution/requestApproval",
                                    params=dict(threadId=tid,turnId=old["id"],itemId="delayed",
                                                command="pwd",cwd=tree_a.path,startedAtMs=1)))
            for state in ({"type":"idle"},{"type":"active","activeFlags":[]}):
                notification("thread/status/changed",dict(threadId=tid,status=state))
            pool_result("turn/start",{"turn":old})
            assert win.busy and job.needs_recheck and not job.requests and len(rpc.responses)==before
            assert pool.buttons["recheck"].is_sensitive() and not pool.buttons["stop"].is_sensitive()
            assert not any(c["task"]==linked["id"] for c in wf.board["checkpoints"])
            pool.buttons["recheck"].emit("clicked")
            meta["thread"]["status"]={"type":"active"}
            pool_result("thread/resume",meta)
            pool_result("thread/turns/list",{"data":[replacement,old]})
            assert not job.assignment_verified and not job.requests and len(rpc.responses)==before
            assert pool.buttons["stop"].is_sensitive() and not pool.buttons["steer"].is_sensitive()
            pool.buttons["stop"].emit("clicked");pool.dialog.response("apply")
            assert rpc.calls[-1][1:]==("turn/interrupt",{"threadId":tid,"turnId":replacement["id"]})
            pool_result("turn/interrupt",{})
            notification("turn/completed",dict(threadId=tid,turn=dict(replacement,status="interrupted")))
            wait_for(lambda:not pool.blocking)
            assert not win.busy and not any(c["task"]==linked["id"] for c in wf.board["checkpoints"])
            pool.jobs.pop(job.data["id"]);pool.changed(True)
            assert wf.mutate(lambda board:board["tasks"].remove(next(t for t in board["tasks"] if t["id"]==linked["id"])))
            print("PASS D15 Agents keeps resolved evidence and stops only the replacement",flush=True)
            # Regression: definitive launch rejection restores the exact task; a
            # disconnect before dispatch retires a provably unsent agent.
            rejected_task=record(title="Rejected fixture",notes="",status="Blocked",thread="")
            assert wf.mutate(lambda board:board["tasks"].insert(0,rejected_task))
            current_a=next(t for t in wt.inventory(project) if t.path==tree_a.path)
            pool.launch(str(project),current_a,"Rejected fixture","Reviewer","read-only","never",rejected_task,"Fixture",{})
            pool_result("thread/start",thread_payload("rejected-agent",current_a,"read-only","never"))
            wait_for(lambda:any(m=="turn/start" and i in pool.pending for i,m,_ in rpc.calls))
            failed_job=next(j for j in pool.jobs.values() if j.data["thread"]=="rejected-agent")
            rid=next(i for i,m,_ in reversed(rpc.calls) if m=="turn/start" and i in pool.pending)
            win.handle_message({"id":rid,"error":{"message":"fixture rejected start"}})
            actual=next(t for t in wf.board["tasks"] if t["id"]==rejected_task["id"])
            assert actual==rejected_task and failed_job.data["status"]=="failed" and failed_job.data["submission"]=="rejected" and not pool.blocking
            pool.launch(str(project),current_a,"Empty fixture","Reviewer","read-only","never",None,"Never send",{})
            pool_result("thread/start",thread_payload("empty-agent",current_a,"read-only","never"))
            empty=next(j for j in pool.jobs.values() if j.data["thread"]=="empty-agent")
            before=len([c for c in rpc.calls if c[1]=="turn/start"])
            pool.disconnected()
            assert empty.data["status"]=="not-started" and not pool.blocking
            assert next(d for d in pool.store.load()["agents"] if d["id"]==empty.data["id"])["submission"]=="not-sent"
            wait_for(lambda:not pool.blocking)
            assert len([c for c in rpc.calls if c[1]=="turn/start"])==before
            # A late active notification must re-lock even a previously retired
            # record; then idle->active and active->terminal conflicting reads
            # require another pair of observations before any lock is released.
            notification("thread/status/changed",{"threadId":empty.data["thread"],"status":{"type":"active"}})
            assert empty.data["status"]=="unverified" and pool.blocking
            select_agent(empty);pool.recheck()
            idle=thread_payload(empty.data["thread"],current_a,"read-only","never")
            active_payload={**idle,"thread":{**idle["thread"],"status":{"type":"active"}}}
            race_turn={"id":"race-turn","status":"inProgress","items":[]}
            ended={**race_turn,"status":"interrupted"}
            pool_result("thread/resume",idle)
            late=next(i for i,m,_ in reversed(rpc.calls) if m=="thread/turns/list" and i in pool.pending)
            notification("turn/started",{"threadId":empty.data["thread"],"turn":race_turn})
            pool.disconnected()
            win.handle_message({"id":late,"result":{"data":[],"nextCursor":None}})
            assert pool.blocking and empty.data["status"]=="unverified" and "race-turn" in empty.data["pending_turns"]
            select_agent(empty);pool.recheck();pool_result("thread/resume",idle)
            notification("turn/started",{"threadId":empty.data["thread"],"turn":race_turn})
            pool_result("thread/turns/list",{"data":[race_turn],"nextCursor":None})
            assert empty.reconciling and pool.blocking and not pool.buttons["add"].get_sensitive() and not pool.buttons["remove"].get_sensitive()
            pool_result("thread/resume",active_payload)
            pool_result("thread/turns/list",{"data":[race_turn],"nextCursor":None})
            assert pool.blocking and empty.data["turn"]=="race-turn" and pool.buttons["stop"].get_sensitive()
            assert not empty.policy_verified # unexpected work only permits exact Stop
            # Reverse race: completion while the list is pending, then repeat and
            # release automatically on coherent terminal evidence.
            pool.disconnected();select_agent(empty);pool.recheck()
            pool_result("thread/resume",active_payload)
            notification("turn/completed",{"threadId":empty.data["thread"],"turn":ended})
            pool_result("thread/turns/list",{"data":[ended],"nextCursor":None})
            assert pool.blocking and empty.reconciling and not pool.buttons["remove"].get_sensitive()
            pool_result("thread/resume",idle)
            pool_result("thread/turns/list",{"data":[ended],"nextCursor":None})
            wait_for(lambda:not pool.blocking)
            assert empty.data["status"]=="interrupted"
            # Perpetual contradictory reads remain locked and allow a manual
            # Recheck after the bounded retry budget, not an unbounded RPC loop.
            notification("turn/started",{"threadId":empty.data["thread"],"turn":{"id":"next-race","status":"inProgress"}})
            select_agent(empty);pool.recheck()
            for _ in range(3):
                pool_result("thread/resume",idle)
                pool_result("thread/turns/list",{"data":[{"id":"next-race","status":"inProgress"}],"nextCursor":None})
                assert pool.blocking and not pool.buttons["add"].get_sensitive()
            assert not empty.reconciling and empty.data["status"]=="unverified" and pool.buttons["recheck"].get_sensitive()
            # A final consistent active pair exposes exact interruption, without
            # allowing untracked turn approvals, even after Recheck is repeated.
            pool.recheck();pool_result("thread/resume",active_payload)
            pool_result("thread/turns/list",{"data":[{"id":"next-race","status":"inProgress"}],"nextCursor":None})
            assert empty.data["turn"]=="next-race" and not empty.policy_verified and pool.buttons["stop"].get_sensitive()
            notification("turn/completed",{"threadId":empty.data["thread"],"turn":{"id":"next-race","status":"interrupted"}})
            wait_for(lambda:not pool.blocking)
            print("PASS agent Recheck start/complete races, late activity, bounded conflict retry and fail-closed turn identity",flush=True)
            # Delayed original completion after new execution on the same
            # conversation: it must never release the other turn's lock.
            original_checkpoints=list(wf.board["checkpoints"])
            replacement={"id":"later-a","status":"inProgress","items":[]}
            notification("turn/started",{"threadId":a.data["thread"],"turn":replacement})
            notification("turn/completed",{"threadId":a.data["thread"],"turn":{"id":"agent-turn-a","status":"interrupted"}})
            select_agent(a)
            assert a.active and a.unresolved and a.data["pending_turns"]==["later-a"]
            assert a.data["status"]=="unverified" and pool.blocking and win.busy
            assert pool.buttons["recheck"].get_sensitive() and not pool.buttons["stop"].get_sensitive()
            assert not pool.buttons["add"].get_sensitive() and not pool.buttons["remove"].get_sensitive()
            persisted=next(j for j in pool.store.load()["agents"] if j["id"]==a.data["id"])
            assert persisted["assignment_turn"]=="agent-turn-a" and persisted["pending_turns"]==["later-a"]
            pool.disconnected();select_agent(a);pool.recheck()
            pool_result("thread/resume",a_recovered)
            pool_result("thread/turns/list",{"data":[replacement,{"id":"agent-turn-a","status":"interrupted"}],"nextCursor":None})
            assert a.active and a.data["turn"]=="later-a" and pool.buttons["stop"].get_sensitive()
            assert not a.assignment_verified and not pool.buttons["steer"].get_sensitive()
            win.handle_message({**request,"id":2210,"params":{**request["params"],"turnId":"later-a"}})
            assert rpc.responses[-1]==(2210,{"decision":"decline"}) and not a.requests
            notification("turn/completed",{"threadId":a.data["thread"],"turn":{**replacement,"status":"completed"}})
            wait_for(lambda:not pool.blocking)
            assert wf.board["checkpoints"]==original_checkpoints
            # Missing original launch acknowledgement: a newer active turn
            # cannot inherit approvals, questions, steering or task attribution.
            unknown_task=record(title="Unknown assignment fixture",notes="",status="To do",thread="")
            assert wf.mutate(lambda board:board["tasks"].insert(0,unknown_task))
            pool.launch(str(project),current_a,"Unknown assignment","Reviewer","read-only","on-request",unknown_task,"Fixture",{})
            pool_result("thread/start",thread_payload("unknown-agent",current_a,"read-only","on-request"))
            wait_for(lambda:any(m=="turn/start" and i in pool.pending for i,m,_ in rpc.calls))
            unknown=next(j for j in pool.jobs.values() if j.data["thread"]=="unknown-agent")
            pool.disconnected();assert unknown.data["assignment_turn"]=="" and not unknown.data["turn"] and pool.blocking
            select_agent(unknown);pool.recheck()
            resumed=thread_payload("unknown-agent",current_a,"read-only","on-request")
            resumed["thread"]["status"]={"type":"active"}
            pool_result("thread/resume",resumed)
            win.handle_message({**request,"id":2211,"params":{**request["params"],"threadId":"unknown-agent","turnId":"unknown-new"}})
            win.handle_message({**q,"id":2212,"params":{**q["params"],"threadId":"unknown-agent","turnId":"unknown-new"}})
            pool_result("thread/turns/list",{"data":[{"id":"unknown-new","status":"inProgress"},{"id":"unknown-old","status":"interrupted"}],"nextCursor":None})
            assert unknown.data["assignment_turn"]=="" and unknown.data["turn"]=="unknown-new" and not unknown.assignment_verified
            assert pool.buttons["stop"].get_sensitive() and not pool.buttons["steer"].get_sensitive()
            assert not unknown.requests and rpc.responses[-2:]==[(2211,{"decision":"decline"}),(2212,"rejected")]
            notification("turn/completed",{"threadId":"unknown-agent","turn":{"id":"unknown-new","status":"completed"}})
            wait_for(lambda:not pool.blocking)
            assert wf.board["checkpoints"]==original_checkpoints
            # An original assignment completed while disconnected, but another
            # turn also ran before Recheck. Do not label their combined Git
            # observation as a checkpoint for the original task.
            mixed_task=record(title="Mixed history fixture",notes="",status="To do",thread="")
            assert wf.mutate(lambda board:board["tasks"].insert(0,mixed_task))
            pool.launch(str(project),current_a,"Mixed history","Reviewer","read-only","never",mixed_task,"Fixture",{})
            pool_result("thread/start",thread_payload("mixed-agent",current_a,"read-only","never"))
            wait_for(lambda:any(m=="turn/start" and i in pool.pending for i,m,_ in rpc.calls))
            pool_result("turn/start",{"turn":{"id":"mixed-original","status":"inProgress"}})
            mixed=next(j for j in pool.jobs.values() if j.data["thread"]=="mixed-agent")
            pool.disconnected();select_agent(mixed);pool.recheck()
            pool_result("thread/resume",thread_payload("mixed-agent",current_a,"read-only","never"))
            pool_result("thread/turns/list",{"data":[{"id":"mixed-later","status":"completed"},{"id":"mixed-original","status":"completed"}],"nextCursor":None})
            wait_for(lambda:not pool.blocking)
            assert mixed.data["assignment_turn"]=="mixed-original" and mixed.data["untracked_turn"]
            assert wf.board["checkpoints"]==original_checkpoints
            print("PASS delayed completion lock, persisted unresolved IDs, unknown assignment controls and exact delegated checkpoint ownership",flush=True)
            # Persisted unresolved IDs can be older than one history page.
            from agent_pool_model import AgentJob,new_agent,RECHECK_PAGE_SIZE
            for newer in (11,12,13):
                old=f"paginated-old-{newer}"
                data=new_agent(f"Pagination {newer}","Reviewer",str(project),current_a,"read-only","never")
                data.update(thread=f"paged-agent-{newer}",turn=old,assignment_turn=old,status="unverified",
                            submission="attempted",pending_turns=[old],runtime_status="active")
                paged=AgentJob(data);pool.jobs[data["id"]]=paged;pool.changed(True)
                select_agent(paged);pool.recheck()
                idle_payload=thread_payload(data["thread"],current_a,"read-only","never")
                pool_result("thread/resume",idle_payload)
                history=[{"id":f"newer-{newer}-{i}","status":"completed"} for i in range(newer)]+[{"id":old,"status":"interrupted"}]
                head={"data":history[:RECHECK_PAGE_SIZE],"nextCursor":"older" if newer>=12 else None}
                pool_result("thread/turns/list",head)
                if newer>=12:
                    assert paged.reconciling and pool.blocking and not pool.buttons["remove"].get_sensitive()
                    assert rpc.calls[-1][2]["cursor"]=="older" and rpc.calls[-1][2]["itemsView"]=="notLoaded"
                    if newer==13:
                        # A looping cursor is malformed, not evidence of idle.
                        pool_result("thread/turns/list",{"data":history[RECHECK_PAGE_SIZE:],"nextCursor":"older"})
                        assert paged.active and not paged.reconciling and pool.buttons["recheck"].get_sensitive()
                        assert paged.data["pending_turns"]==[old]
                        pool.recheck();pool_result("thread/resume",idle_payload);pool_result("thread/turns/list",head)
                    pool_result("thread/turns/list",{"data":history[RECHECK_PAGE_SIZE:],"nextCursor":None})
                    assert paged.reconciling and pool.blocking and "cursor" not in rpc.calls[-1][2]
                    if newer==12:
                        # A changed newest page while scanning must trigger a
                        # fresh pair of observations, not release the guard.
                        pool_result("thread/turns/list",{"data":[{"id":"changed-head","status":"completed"}]+head["data"][:-1],"nextCursor":"changed"})
                        assert paged.reconciling and pool.blocking and rpc.calls[-1][1]=="thread/resume"
                        pool_result("thread/resume",idle_payload);pool_result("thread/turns/list",head)
                        pool_result("thread/turns/list",{"data":history[RECHECK_PAGE_SIZE:],"nextCursor":None})
                    pool_result("thread/turns/list",head)
                wait_for(lambda:not pool.blocking)
                assert paged.data["status"]=="interrupted" and not paged.data["pending_turns"]
            # A new active status can precede its ID. Old completion must not
            # retire the runtime transition or attribute a mixed checkpoint.
            edge_task=record(title="Status-only edge fixture",notes="",status="To do",thread="")
            assert wf.mutate(lambda board:board["tasks"].insert(0,edge_task))
            pool.launch(str(project),current_a,"Status-only edge","Reviewer","read-only","never",edge_task,"Fixture",{})
            pool_result("thread/start",thread_payload("edge-agent",current_a,"read-only","never"))
            wait_for(lambda:any(m=="turn/start" and i in pool.pending for i,m,_ in rpc.calls))
            # A normal launch may deliver status notifications before acknowledgment.
            notification("thread/status/changed",{"threadId":"edge-agent","status":{"type":"idle"}})
            notification("thread/status/changed",{"threadId":"edge-agent","status":{"type":"active"}})
            notification("turn/started",{"threadId":"edge-agent","turn":{"id":"edge-old","status":"inProgress"}})
            pool_result("turn/start",{"turn":{"id":"edge-old","status":"inProgress"}})
            edge=next(j for j in pool.jobs.values() if j.data["thread"]=="edge-agent")
            assert edge.assignment_verified and not edge.unresolved
            notification("thread/status/changed",{"threadId":"edge-agent","status":{"type":"idle"}})
            notification("thread/status/changed",{"threadId":"edge-agent","status":{"type":"active"}})
            notification("turn/completed",{"threadId":"edge-agent","turn":{"id":"edge-old","status":"completed"}})
            select_agent(edge)
            assert edge.data["unbound_activity"] and not edge.data.get("pending_turns") and edge.active and pool.blocking
            assert pool.buttons["recheck"].get_sensitive() and not pool.buttons["stop"].get_sensitive()
            assert not pool.buttons["add"].get_sensitive() and not pool.buttons["remove"].get_sensitive()
            assert wf.board["checkpoints"]==original_checkpoints
            assert next(x for x in pool.store.load()["agents"] if x["id"]==edge.data["id"])["unbound_activity"]
            pool.disconnected();select_agent(edge);pool.recheck()
            edge_idle=thread_payload("edge-agent",current_a,"read-only","never")
            edge_active={**edge_idle,"thread":{**edge_idle["thread"],"status":{"type":"active"}}}
            pool_result("thread/resume",edge_idle)
            notification("thread/status/changed",{"threadId":"edge-agent","status":{"type":"idle"}})
            notification("thread/status/changed",{"threadId":"edge-agent","status":{"type":"active"}})
            notification("turn/completed",{"threadId":"edge-agent","turn":{"id":"edge-old","status":"completed"}})
            pool_result("thread/turns/list",{"data":[{"id":"edge-old","status":"completed"}],"nextCursor":None})
            assert edge.reconciling and pool.blocking and edge.data["unbound_activity"]
            pool_result("thread/resume",edge_active)
            pool_result("thread/turns/list",{"data":[{"id":"edge-new","status":"inProgress"},{"id":"edge-old","status":"completed"}],"nextCursor":None})
            assert edge.data["turn"]=="edge-new" and not edge.unresolved and pool.buttons["stop"].get_sensitive()
            assert not edge.assignment_verified and not pool.buttons["steer"].get_sensitive()
            notification("turn/completed",{"threadId":"edge-agent","turn":{"id":"edge-new","status":"completed"}})
            wait_for(lambda:not pool.blocking)
            assert wf.board["checkpoints"]==original_checkpoints
            print("PASS paginated Recheck 11/12/13 boundary, cursor loop, head race, persisted status-only transition and delayed completion",flush=True)

            def unverified_agent(key,task=None):
                data=new_agent(key,"Reviewer",str(project),current_a,"read-only","never",task)
                data.update(thread=key,turn=key+"-turn",assignment_turn=key+"-turn",status="unverified",
                            submission="attempted",runtime_status="active")
                job=AgentJob(data);pool.jobs[data["id"]]=job;pool.changed(True);select_agent(job)
                return job
            def pool_error(method,message):
                rid=next(i for i,m,_ in reversed(rpc.calls) if m==method and i in pool.pending)
                win.handle_message({"id":rid,"error":{"message":message}})
            archived=unverified_agent("archived-agent")
            restored=thread_payload("archived-agent",current_a,"read-only","never")
            pool.recheck();pool_error("thread/resume","session archived-agent is archived. Run unarchive first.")
            assert pool.blocking and archived.data["archived"] and not pool.buttons["remove"].get_sensitive()
            stored=next(j for j in pool.store.load()["agents"] if j["id"]==archived.data["id"])
            archived=AgentJob(stored);pool.jobs[stored["id"]]=archived;select_agent(archived)
            assert "Restore" in pool.buttons["recheck"].get_tooltip_text()
            count=len(rpc.calls)
            pool.recheck();pool.dialog.response("cancel")
            assert len(rpc.calls)==count and pool.blocking
            pool.recheck();select_agent(edge);pool.dialog.response("apply")
            assert len(rpc.calls)==count
            select_agent(archived);pool.recheck();pool.dialog.response("recheck")
            assert rpc.calls[-1][1]=="thread/resume"
            pool_error("thread/resume","Thread is archived; restore it first")
            pool.recheck();pool.dialog.response("apply")
            assert rpc.calls[-1][1:]==("thread/unarchive",{"threadId":"archived-agent"})
            pool_result("thread/unarchive",thread_payload("wrong-agent",current_a,"read-only","never"))
            assert archived.data["archived"] and not archived.reconciling and pool.blocking
            pool.recheck();pool.dialog.response("apply")
            pool_error("thread/unarchive","Unavailable")
            assert pool.blocking and archived.data["archived"] and not archived.reconciling
            pool.recheck();pool.dialog.response("apply");pool_result("thread/unarchive",restored)
            assert rpc.calls[-1][1:]==("thread/resume",{"threadId":"archived-agent","excludeTurns":True})
            assert pool.blocking
            pool_result("thread/resume",restored)
            assert pool.blocking
            pool_result("thread/turns/list",{"data":[{"id":stored["turn"],"status":"interrupted"}]})
            wait_for(lambda:not pool.blocking)
            assert not archived.data.get("archived") and archived.data["status"]=="interrupted"
            assert not any(m=="turn/start" for _,m,_ in rpc.calls[count:])
            # Actual delegated task with contradictory notification and history.
            disputed=record(title="Disputed result",notes="",status="In progress",thread="")
            conflict=unverified_agent("conflicting-agent",disputed)
            disputed["agent"]=conflict.data["id"]
            assert wf.mutate(lambda board:board["tasks"].insert(0,disputed))
            idle=thread_payload("conflicting-agent",current_a,"read-only","never")
            completed={"id":conflict.data["turn"],"status":"completed"}
            pool.recheck()
            for attempt in range(3):
                pool_result("thread/resume",idle)
                if not attempt:
                    notification("turn/completed",{"threadId":"conflicting-agent","turn":{**completed,"status":"failed"}})
                pool_result("thread/turns/list",{"data":[completed]})
                assert pool.blocking and wf.board["checkpoints"]==original_checkpoints
            assert conflict.data["outcome_conflict"] and not conflict.reconciling
            stored=next(j for j in pool.store.load()["agents"] if j["id"]==conflict.data["id"])
            conflict=AgentJob(stored);pool.jobs[stored["id"]]=conflict;select_agent(conflict)
            pool.recheck();pool_result("thread/resume",idle)
            pool_result("thread/turns/list",{"data":[completed]})
            assert not pool.blocking and conflict.data["status"]=="idle-unconfirmed"
            assert wf.board["checkpoints"]==original_checkpoints
            # The failure arrived before a second disconnect, not in the
            # successful round's event buffer. The registry must retain it.
            interrupted=unverified_agent("offline-conflict")
            offline_idle=thread_payload("offline-conflict",current_a,"read-only","never")
            pool.recheck();pool_result("thread/resume",offline_idle)
            evidence={"id":interrupted.data["turn"],"status":"failed"}
            notification("turn/completed",{"threadId":"offline-conflict","turn":{**evidence,"items":[{"id":"private"}]}})
            pool.disconnected()
            stored=next(j for j in pool.store.load()["agents"] if j["id"]==interrupted.data["id"])
            assert stored["observed_terminal"]==evidence
            interrupted=AgentJob(stored);pool.jobs[stored["id"]]=interrupted;select_agent(interrupted)
            pool.recheck()
            for attempt in range(3):
                pool_result("thread/resume",offline_idle)
                pool_result("thread/turns/list",{"data":[{**evidence,"status":"completed"}]})
            assert interrupted.active and interrupted.data["outcome_conflict"] and not interrupted.reconciling
            pool.recheck();pool_result("thread/resume",offline_idle)
            pool_result("thread/turns/list",{"data":[evidence]})
            assert not pool.blocking and interrupted.data["status"]=="idle-unconfirmed"
            print("PASS archived agent exact restore, cancel, selection guard, retry, persisted conflict and withheld checkpoint",flush=True)

            # A terminal execution cannot regain control after a transport
            # restart, even with a matching policy and repeated manual checks.
            task=record(title="Terminal identity fixture",notes="",status="In progress",thread="")
            suspect=unverified_agent("terminal-reopened",task)
            task["agent"]=suspect.data["id"]
            assert wf.mutate(lambda board:board["tasks"].insert(0,task))
            suspect.data["approval"]="on-request"
            prior={"id":suspect.data["turn"],"status":"failed"}
            idle=thread_payload("terminal-reopened",current_a,"read-only","on-request")
            active={**idle,"thread":{**idle["thread"],"status":{"type":"active"}}}
            pool.recheck();pool_result("thread/resume",idle)
            notification("turn/completed",{"threadId":"terminal-reopened","turn":prior})
            pool.disconnected()
            for cycle in range(2):
                persisted=next(j for j in pool.store.load()["agents"] if j["id"]==suspect.data["id"])
                assert persisted["observed_terminal"]==prior
                suspect=AgentJob(persisted);pool.jobs[persisted["id"]]=suspect;select_agent(suspect)
                pool.recheck()
                for attempt in range(3):
                    pool_result("thread/resume",active)
                    pool_result("thread/turns/list",{"data":[{**prior,"status":"inProgress"}]})
                    assert pool.blocking and not suspect.assignment_verified and not pool.buttons["steer"].get_sensitive()
                assert not suspect.reconciling and not suspect.live and suspect.data["outcome_conflict"]
                for n,template in enumerate((request,q)):
                    win.handle_message({**template,"id":7000+cycle*2+n,"params":{**template["params"],
                        "threadId":"terminal-reopened","turnId":prior["id"]}})
                assert not suspect.requests and rpc.responses[-2:]==[(7000+cycle*2,{"decision":"decline"}),(7001+cycle*2,"rejected")]
                notification("turn/completed",{"threadId":"terminal-reopened","turn":{**prior,"status":"completed"}})
                assert suspect.active and suspect.data["observed_terminal"]==prior
                assert wf.board["checkpoints"]==original_checkpoints
                pool.disconnected()
            select_agent(suspect);pool.recheck();pool_result("thread/resume",idle)
            pool_result("thread/turns/list",{"data":[prior]})
            assert not pool.blocking and suspect.data["status"]=="idle-unconfirmed"
            assert wf.board["checkpoints"]==original_checkpoints
            print("PASS terminal evidence survives repeated reloads without steering, approvals, questions or checkpoints",flush=True)

            # Agent recovery must establish the lifecycle independently of item
            # size. An incomplete handover survives reload and a failed retry.
            task=record(title="Oversized agent",notes="",status="In progress",thread="")
            large=unverified_agent("oversized-agent",task)
            task["agent"]=large.data["id"]
            assert wf.mutate(lambda board:board["tasks"].insert(0,task))
            idle=thread_payload("oversized-agent",current_a,"read-only","never")
            tid=large.data["turn"]
            headers={"data":[dict(id=tid,status="interrupted",itemsView="notLoaded",items=[])]}
            def missing_details(job,payload,page):
                select_agent(job);pool.recheck();pool_result("thread/resume",payload)
                pool_result("thread/turns/list",page)
                pool_error("thread/items/list","Activity unavailable")
                assert pool.blocking and rpc.calls[-1][1]=="thread/turns/list"
                assert rpc.calls[-1][2]["itemsView"]=="notLoaded"
            missing_details(large,idle,headers)
            pool_result("thread/turns/list",dict(headers,threadId="foreign"))
            assert not large.reconciling and pool.blocking and not large.checkpoint_pending
            missing_details(large,idle,headers)
            pool_result("thread/turns/list",headers)
            assert not pool.blocking and large.checkpoint_pending and not large.execution.can_checkpoint
            assert pool.buttons["recheck"].get_sensitive() and pool.buttons["remove"].get_sensitive()
            stored=next(j for j in pool.store.load()["agents"] if j["id"]==large.data["id"])
            large=AgentJob(stored);pool.jobs[stored["id"]]=large;select_agent(large)
            assert large.checkpoint_pending and not pool.blocking
            offset=len(rpc.calls)
            pool.recheck();pool_error("thread/turns/list","Transient failure")
            assert large.checkpoint_pending and not pool.blocking and pool.buttons["recheck"].get_sensitive()
            # Passive retries can neither adopt a newer execution nor overwrite
            # evidence about the original terminal result.
            for unrelated in (dict(id="newer",status="completed",items=[]),
                              dict(id=tid,status="completed",items=[])):
                pool.recheck();pool_result("thread/turns/list",{"data":[unrelated]})
                assert large.checkpoint_pending and not pool.blocking
            assert not any(c["turn"]==tid for c in wf.board["checkpoints"])
            records=[dict(type="commandExecution",id="cmd",command="false",status="failed",exitCode=1),
                     dict(type="fileChange",id="patch",status="completed",changes=[
                          dict(path="retry.py",kind={"type":"update"},diff="+restored")])]
            pool.recheck();pool_result("thread/turns/list",headers)
            pool_result("thread/items/list",{"data":[{"turnId":tid,"item":item} for item in records]})
            pool_result("thread/turns/list",headers)
            assert all(method in ("thread/turns/list","thread/items/list") for _,method,_ in rpc.calls[offset:])
            assert not large.checkpoint_pending and not pool.blocking and not large.checkpoint_read
            stored=next(j for j in pool.store.load()["agents"] if j["id"]==large.data["id"])
            assert not stored.get("activity_incomplete")
            saved=[c for c in wf.store.load()["checkpoints"] if c["turn"]==tid]
            assert len(saved)==1 and "failed: 1" in saved[0]["text"] and "retry.py" in saved[0]["text"],saved
            print("PASS delegated recovery rejects foreign metadata and retries a pending handover after reload without resume",flush=True)

            limited=unverified_agent("limited-agent")
            idle=thread_payload("limited-agent",current_a,"read-only","never")
            active={**idle,"thread":{**idle["thread"],"status":{"type":"active"}}}
            running={"data":[dict(id=limited.data["turn"],status="inProgress",itemsView="notLoaded",items=[])]}
            missing_details(limited,active,running)
            pool_result("thread/turns/list",running)
            assert pool.blocking and not limited.assignment_verified and not pool.buttons["steer"].get_sensitive()
            assert pool.buttons["stop"].get_sensitive() and pool.buttons["recheck"].get_sensitive()
            pool.recheck();pool_result("thread/resume",active)
            pool_result("thread/turns/list",{"data":[dict(running["data"][0],itemsView="full")]})
            assert pool.blocking and limited.assignment_verified and pool.buttons["steer"].get_sensitive()
            notification("turn/completed",{"threadId":"limited-agent","turn":{"id":limited.data["turn"],"status":"interrupted"}})
            wait_for(lambda:not pool.blocking)
            print("PASS active agent metadata fallback permits exact Stop and withholds authority until full Recheck",flush=True)

            # The exact rejection is per conversation. A mismatched UUID must
            # never be shown as ownership evidence for the selected job.
            writer_id="da943222-c152-41f2-9357-63d292f405f1"
            contended=unverified_agent(writer_id)
            for target in (writer_id[:-1]+"2",writer_id):
                count=len(rpc.calls)
                pool.recheck();pool.recheck()
                assert len(rpc.calls)==count+1 and rpc.calls[-1][1]=="thread/resume"
                pool_error("thread/resume",f"thread {target} already has an active writer")
                assert contended.writer_blocked==(target==writer_id)
                assert ("another Codex client" in pool.detail.get_text())==contended.writer_blocked
                assert pool.blocking and pool.buttons["recheck"].get_sensitive()
                assert not pool.buttons["stop"].get_sensitive() and not pool.can_launch()
            pool.recheck();pool_result("thread/resume",thread_payload(writer_id,current_a,"read-only","never"))
            pool_result("thread/turns/list",dict(data=[dict(id=contended.data["turn"],status="interrupted",items=[])]))
            wait_for(lambda:not pool.blocking)
            assert not contended.writer_blocked and "another Codex client" not in pool.detail.get_text()
            print("PASS agent writer conflict scoped to exact conversation, single manual Recheck and release",flush=True)

            prior_task=record(title="Superseded retry",notes="",status="In progress",thread="")
            earlier=unverified_agent("earlier-agent",prior_task)
            prior_task["agent"]=earlier.data["id"]
            assert wf.mutate(lambda board:board["tasks"].insert(0,prior_task))
            prior_turn=dict(id=earlier.data["turn"],status="interrupted",itemsView="notLoaded",items=[])
            missing_details(earlier,thread_payload("earlier-agent",current_a,"read-only","never"),dict(data=[prior_turn]))
            pool_result("thread/turns/list",dict(data=[prior_turn]))
            assert earlier.checkpoint_pending and not pool.blocking
            count=len(rpc.calls)
            head=dict(data=[dict(prior_turn,id=f"newer-{i}",status="completed") for i in range(12)],nextCursor="more")
            for changed in (True,False):
                pool.recheck();pool_result("thread/turns/list",head)
                pool_result("thread/turns/list",head)
                assert rpc.calls[-1][2]["cursor"]=="more"
                pool_result("thread/turns/list",dict(data=[prior_turn]))
                assert earlier.checkpoint_pending
                pool_result("thread/turns/list",dict(head,nextCursor="changed") if changed else head)
                assert earlier.checkpoint_pending==changed and not pool.blocking
            assert all(m=="thread/turns/list" and p["itemsView"]=="notLoaded" for _,m,p in rpc.calls[count:])
            stored=next(j for j in pool.store.load()["agents"] if j["id"]==earlier.data["id"])
            earlier=AgentJob(stored);pool.jobs[stored["id"]]=earlier;select_agent(earlier)
            assert stored["checkpoint_superseded"] and not earlier.checkpoint_pending
            assert "manual review" in pool.detail.get_text() and pool.buttons["open"].get_sensitive()
            assert not pool.buttons["recheck"].get_sensitive() and not earlier.execution.can_checkpoint
            assert not any(c["turn"]==prior_turn["id"] for c in wf.store.load()["checkpoints"])
            print("PASS superseded checkpoint verifies paginated headers only, rejects changed head and preserves manual review",flush=True)

            # A passive checkpoint read cannot disable operational Recheck
            # after the same conversation moves to another turn (D12).
            for timing in ("after-error","before-reply","before-error","during-recheck"):
                key="retry-"+timing
                linked=record(title=key,notes="",status="In progress",thread="")
                race=unverified_agent(key,linked)
                linked["agent"]=race.data["id"]
                assert wf.mutate(lambda board:board["tasks"].insert(0,linked))
                old=dict(id=race.data["turn"],status="interrupted",items=[])
                next_turn=dict(id=key+"-new",status="inProgress",items=[])
                page=dict(data=[dict(old,itemsView="notLoaded")])
                resume=thread_payload(key,current_a,"read-only","never")
                missing_details(race,resume,page)
                pool_result("thread/turns/list",page)
                entry=next(j for j in pool.store.load()["agents"] if j["id"]==race.data["id"])
                race=AgentJob(entry);pool.jobs[entry["id"]]=race;select_agent(race)
                recheck=pool.buttons["recheck"]
                assert race.checkpoint_pending and recheck.get_sensitive()
                recheck.emit("clicked")
                assert race.checkpoint_read and not recheck.get_sensitive()
                assert rpc.calls[-1][1]=="thread/turns/list"
                if timing=="after-error":pool_error("thread/turns/list","Unavailable")
                notification("turn/started",{"threadId":key,"turn":next_turn})
                if timing=="before-reply":pool_result("thread/turns/list",dict(data=[old]))
                if timing=="before-error":pool_error("thread/turns/list","Unavailable")
                # No explicit refresh or selection change may be needed.
                assert recheck.get_sensitive() and not race.checkpoint_read,timing
                assert pool.blocking and not pool.can_launch() and not race.execution.can_stop
                assert not pool.buttons["steer"].get_sensitive() and not pool.buttons["remove"].get_sensitive()
                count=len(rpc.calls)
                recheck.emit("clicked")
                if timing=="during-recheck":pool_result("thread/turns/list",dict(data=[old]))
                assert race.reconciling and not recheck.get_sensitive()
                assert [call[1:] for call in rpc.calls[count:]]==[("thread/resume",{"threadId":key,"excludeTurns":True})]
                pool_result("thread/resume",{**resume,"thread":{**resume["thread"],"status":{"type":"active"}}})
                pool_result("thread/turns/list",dict(data=[next_turn,old]))
                assert pool.blocking and race.data["turn"]==next_turn["id"] and race.execution.can_stop
                assert not race.assignment_verified and not pool.buttons["steer"].get_sensitive()
                notification("turn/completed",{"threadId":key,"turn":dict(next_turn,status="interrupted")})
                wait_for(lambda:not pool.blocking)
                assert not any(c["task"]==linked["id"] for c in wf.store.load()["checkpoints"])
            print("PASS operational Recheck after a superseded checkpoint reply, error or in-flight retry",flush=True)


            win.cancel_pending()
        finally:Adw.MessageDialog.present=original_present
        win.tabs.set_visible_child_name("reference")
        print("PASS real local worktrees, compact agent controls, two concurrent scoped sessions, delegation/checkpoint, exact approvals/questions/steering/interrupt and recovery",flush=True)
        win.reset_transcript()
        win.append_stream("a","Code:\n\n")
        markdown="Code:\n\n"+chr(96)*3+"python\ndef answer():\n    return 42\n"+chr(96)*3
        win.finish_stream("a",markdown)
        buf=win.buffer;plain=names(buf);assert "def answer" in plain
        # Child anchors are omitted by get_text but included by get_slice.
        sliced=buf.get_slice(buf.get_start_iter(),buf.get_end_iter(),False)
        off=sliced.index("def answer");assert buf.get_iter_at_offset(off).has_tag(buf.get_tag_table().lookup("syntax_keyword"))
        assert "\ufffc" in sliced
        print("PASS streamed Markdown, code copy anchor and syntax tags",flush=True)
        # No shell startup scripts or history during the temporary smoke.
        shell=root/"test-shell";shell.write_text("#!/bin/bash\nexec /bin/bash --noprofile --norc\n");shell.chmod(0o700)
        os.environ["SHELL"]=str(shell);os.environ["HISTFILE"]="/dev/null"
        assert win.terminal_panel.term is not None
        win.set_terminal_visible(True)
        wait_for(lambda:bool(win.terminal_panel.pid))
        pid=win.terminal_panel.pid
        old_measure=win.terminal_panel.measure(Gtk.Orientation.VERTICAL,-1)[0]
        win.resize_terminal(340)
        assert win.terminal_panel.terminal_scroll.get_min_content_height()==340
        assert win.terminal_panel.measure(Gtk.Orientation.VERTICAL,-1)[0]>old_measure
        win.terminal_drag_origin=340
        win.terminal_drag_update(None,0,-60)
        assert win.terminal_panel.body_height==400
        win.terminal_drag_end(None,0,-60)
        win.resize_terminal(340)
        assert '"terminal_height": 340' in w.LAYOUT_STATE.read_text()
        assert Path("/proc").joinpath(str(pid),"cwd").resolve()==project
        win.set_terminal_visible(False)
        wait_for(lambda:not win.terminal_drawer.get_visible())
        assert win.terminal_panel.pid==pid and win.left_drawer.get_vexpand()
        win.set_terminal_visible(True);assert win.terminal_panel.pid==pid
        assert win.terminal_panel.body_height==340
        # Exit only the smoke fixture's own shell.
        win.terminal_panel.term.feed_child(b"exit\n")
        wait_for(lambda:win.terminal_panel.pid is None)
        win.set_terminal_visible(False)
        print("PASS native terminal, workspace cwd, collapse/reopen and shell lifetime",flush=True)
        # Actual native Settings widgets; isolate CLI probes from live login and user files.
        import settings_ui as settings_fixture
        settings_fixture.probe_version=lambda exe:"1.2.3" if exe else "Not installed"
        settings_fixture.probe_auth=lambda exe:"Authenticated" if exe else "Not installed"
        win.models=w.normalize_models([
            {"model":"fixture-default","displayName":"Default fixture","isDefault":True,"defaultReasoningEffort":"medium",
             "supportedReasoningEfforts":[{"reasoningEffort":"medium"}]},
            {"model":"fixture-secondary","displayName":"Second fixture","defaultReasoningEffort":"low",
             "supportedReasoningEfforts":[{"reasoningEffort":"low"},{"reasoningEffort":"high"}]}])
        win.model_dropdown.set_model(Gtk.StringList.new(["Session default"]+[m["label"] for m in win.models]))
        win.apply_model("fixture-default","medium");win.save_draft()
        original_choice=win.model_choice();original_draft=win.prompt_text();original_permission=win.permission_selection()
        settings=w.SettingsWindow(win,w.VERSION);win.settings_window=settings
        settings.theme.set_selected(2)
        assert win.preferences["theme"]=="dark" and Adw.StyleManager.get_default().get_dark()
        settings.theme.set_selected(1);assert not Adw.StyleManager.get_default().get_dark()
        assert settings.agent_limit.get_value_as_int()==4
        settings.agent_limit.set_value(8)
        assert win.preferences["agent_limit"]==8 and win.agents.capacity==8
        with mock.patch.object(win.preferences_store,"save",side_effect=OSError("fixture")):
            settings.agent_limit.set_value(9)
            assert settings.agent_limit.get_value_as_int()==win.agents.capacity==8
        win.preferences_error=""
        settings.auto_connect.set_active(False)
        settings.scrollback.set_selected(2)
        assert win.terminal_panel.term.get_scrollback_lines()==10000
        settings.model.set_selected(3);settings.effort.set_selected(3)
        assert win.preferences["model_id"]=="fixture-secondary" and win.preferences["effort_id"]=="high"
        assert win.model_choice()==original_choice and win.prompt_text()==original_draft and win.permission_selection()==original_permission
        settings.apply_default.emit("clicked")
        assert win.model_choice()==("fixture-secondary","high") and win.prompt_text()==original_draft
        settings.shortcuts["preferences"].set_selected(1)
        assert win.preferences["shortcuts"]["preferences"]=="<Control><Alt>p"
        assert app.get_accels_for_action("app.preferences")
        settings.width_left.set_value(375);assert win.side_widths["workspaces"]==375
        settings.width_left.set_value(360)
        assert settings.width_left.get_value_as_int()==360
        original_animations=Gtk.Settings.get_default().get_property("gtk-enable-animations")
        settings.set_visible_page_name("accessibility")
        win.realize();win.transcript.realize();win.prompt.realize()
        old_font_size=win.transcript.get_pango_context().get_font_description().get_size()
        settings.text_scale.set_selected(2);settings.terminal_scale.set_selected(3)
        while GLib.MainContext.default().pending():GLib.MainContext.default().iteration(False)
        layout.allocate(1440,900,-1,None)
        assert win.transcript.get_pango_context().get_font_description().get_size()>old_font_size
        settings.reduce_motion.set_active(True);settings.strong_focus.set_active(True)
        assert win.preferences["text_scale"]==130 and win.preferences["terminal_scale"]==150
        assert abs(win.terminal_panel.term.get_font_scale()-1.5)<.01
        assert win.terminal_drawer.get_transition_duration()==0 and not Gtk.Settings.get_default().get_property("gtk-enable-animations")
        settings.reduce_motion.set_active(False)
        assert win.terminal_drawer.get_transition_duration()==180 and Gtk.Settings.get_default().get_property("gtk-enable-animations")==original_animations
        settings.follow_responses.set_active(False)
        assert not win.following_transcript() and not win.follow_btn.get_active()
        assert win.prompt_text()==original_draft and win.permission_selection()==original_permission and not win.prompt.get_accepts_tab()
        settings.follow_responses.set_active(True)
        win.adjust_text_scale(1);assert settings.text_scale.get_selected()==3 and win.preferences["text_scale"]==150
        win.adjust_text_scale(-1);assert win.preferences["text_scale"]==130
        before=len(rpc.calls);win.reset_transcript()
        win.set_focus(win.prompt);win.focus_cycle(True);assert win.get_focus() is win.transcript
        win.focus_cycle();assert win.get_focus() is win.prompt
        win.say("Codex","Fixture alpha ALPHA and **alpha**",record=True)
        original=win.loaded_transcript_text()
        assert win.find_key(None,Gdk.KEY_f,0,Gdk.ModifierType.CONTROL_MASK)
        win.find.entry.set_text("alpha")
        win.find.rebuild()
        assert len(win.find.ranges)==3 and win.find.index==0 and not win.following_transcript()
        win.find.navigate(-1);assert win.find.index==2
        win.find.navigate(1);assert win.find.index==0
        start,end=win.find.ranges[0]
        assert win.buffer.get_iter_at_offset(start).has_tag(win.find.current_tag)
        win.append_stream("qol-live","alpha")
        wait_for(lambda:len(win.find.ranges)==4)
        assert win.find.index==0 and not win.following_transcript()
        win.find.hide_find(False);assert not win.find.get_visible() and not win.buffer.get_iter_at_offset(start).has_tag(win.find.all_tag)
        win.buffer.select_range(win.buffer.get_iter_at_offset(start),win.buffer.get_iter_at_offset(end))
        assert win.buffer.get_has_selection() and not win.following_transcript()
        win.say("Codex","More response",force_follow=True)
        assert win.buffer.get_has_selection()
        win.jump_latest();assert not win.buffer.get_has_selection()
        assert original in win.loaded_transcript_text()
        win.find_conversation();win.find.entry.set_text("fixture-search");win.reset_transcript()
        assert not win.find.get_visible() and win.find.entry.get_text()=="" and not win.find.pending
        from qol_ui import matches
        tmp=Gtk.TextBuffer();tmp.set_text("Écho ÉCHO écho")
        assert len(matches(tmp,"écho",2)[0])==2 and matches(tmp,"écho",2)[1]
        tmp.set_text("start end");tmp.create_child_anchor(tmp.get_iter_at_offset(5))
        assert len(matches(tmp,"start",10)[0])==1
        palette=w.ActionPalette(win);win.palette=palette
        palette.entry.set_text("not-a-workbench-action-123")
        assert not palette.rows and palette.list.get_selected_row() is None
        palette.entry.emit("activate");assert not palette.closed
        palette.entry.set_text("open files")
        assert len(palette.rows)==1 and palette.rows[0].entry[0]=="Open Files"
        row=palette.rows[0];palette.close=lambda:palette.closed_action()
        palette.activated(palette.list,row);assert palette.closed and win.tabs.get_visible_child_name()=="files"
        palette.destroy()
        assert len(rpc.calls)==before
        print("PASS accessibility preferences, loaded-chat find, live match update, selection-safe follow, palette filtering and guarded dispatch",flush=True)
        settings.set_visible_page_name("diagnostics")
        settings.page_active=lambda:not settings.closed
        settings.update_live();settings.sample_tick()
        wait_for(lambda:settings.check_context==settings.context() and settings.resources is not None)
        assert settings.workspace_result["git"]=="Repository root"
        assert settings.resources["ui"]["rss"]>0
        settings.probe_connection()
        assert rpc.calls[-1][1]=="thread/list" and rpc.calls[-1][2]=={"cwd":str(project),"limit":1,"archived":False}
        result("thread/list",{"data":[{"id":"private-fixture-session","preview":"private-fixture-message"}]})
        assert "Responded" in settings.probe_result
        report=settings.report_text()
        assert str(project) not in report and "private-fixture" not in report and ("Workbench: "+w.VERSION) in report
        # Capture through the actual notification path. Never contact the CLI or write outside the smoke profile.
        import event_trace,json
        assert win.preferences_store.path.parent==root and win.thread_id
        traces=root/"traces"
        baseline=len(rpc.calls),len(rpc.responses),w.PREFERENCES_STATE.read_bytes()
        assert event_trace.current(win) is None and settings.trace_toggle.get_label()=="Start"
        assert not settings.trace_export.get_sensitive() and not settings.trace_clear.get_sensitive()
        settings.trace_toggle.emit("clicked")
        trace=event_trace.current(win)
        assert trace.recording and settings.trace_toggle.get_label()=="Stop" and not settings.trace_export.get_sensitive()
        notification("thread/status/changed",{"status":{"type":"idle"}})
        settings.update_live()
        assert trace.count==1 and settings.trace_export.get_sensitive() and "1 recorded" in settings.trace_row.get_subtitle()
        settings.trace_toggle.emit("clicked")
        notification("thread/status/changed",{"status":{"type":"idle"}})
        assert not trace.recording and trace.count==1 and not traces.exists()
        traces.touch(exist_ok=False)
        settings.trace_export.emit("clicked")
        assert "Could not save" in settings.trace_result.get_text() and trace.count==1
        traces.unlink()
        settings.trace_export.emit("clicked")
        saved,=traces.glob("*.json")
        assert saved.stat().st_mode & 0o777==0o600 and str(saved) in settings.trace_result.get_text()
        content=saved.read_text()
        assert len(json.loads(content)["frames"])==1 and win.thread_id not in content and str(project) not in content
        assert str(saved) not in settings.report_text()
        settings.trace_toggle.emit("clicked")
        assert event_trace.current(win).recording and event_trace.current(win).count==1
        with mock.patch.object(event_trace,"MAX_FRAMES",1):
            notification("thread/status/changed",{"status":{"type":"idle"}})
        settings.update_live()
        assert "1 dropped" in settings.trace_row.get_subtitle() and trace.count==1
        settings.trace_clear.emit("clicked")
        assert event_trace.current(win) is None and not settings.trace_export.get_sensitive()
        assert saved.read_text()==content and (len(rpc.calls),len(rpc.responses),w.PREFERENCES_STATE.read_bytes())==baseline
        print("PASS opt-in event recording, Stop, private export failure and retry, resume and memory-only Clear",flush=True)
        # Closing invalidates diagnostic callbacks and leaves the parent's conversation intact.
        settings.close_window();settings.destroy()
        assert win.settings_window is None and not settings.timer
        assert win.preferences_store.path.stat().st_mode & 0o777 == 0o600
        print("PASS native Settings controls, draft-safe model defaults, theme, scrollback, shortcuts, read-only checks and sanitized support report",flush=True)
        win.quit_client();win.destroy()
        restored=w.Workbench(app,enable_orchestration=False)
        assert event_trace.current(restored) is None
        assert restored.preferences["agent_limit"]==restored.agents.capacity==8
        assert restored.preferences["theme"]=="light" and restored.preferences["auto_connect"] is False
        assert restored.preferences["effort_id"]=="high" and restored.terminal_panel.term.get_scrollback_lines()==10000
        assert restored.preferences["text_scale"]==130 and restored.preferences["terminal_scale"]==150 and restored.preferences["strong_focus"]
        assert abs(restored.terminal_panel.term.get_font_scale()-1.5)<.01
        assert restored.terminal_height==340 and restored.terminal_panel.body_height==340
        assert restored.side_widths=={"workspaces":360,"inspector":460}
        assert not restored.terminal_drawer.get_visible()
        restored.quit_client();restored.destroy()
        print('PASS terminal height resize, measured layout and saved preference',flush=True)
    print("GTK smoke passed",flush=True)

if __name__=="__main__":main()
