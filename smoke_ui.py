"""Opt-in GTK smoke: isolated local fixture, no live Codex requests."""
import os
from pathlib import Path
import subprocess
import tempfile
import time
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
        w.PROJECTS=projects;w.STATE=root/"workspaces.json";w.LAYOUT_STATE=root/"layout.json"
        w.Workbench.check_cli=lambda *a,**k:None
        app=Adw.Application(application_id="local.codex.WorkbenchSmoke",flags=Gio.ApplicationFlags.NON_UNIQUE)
        assert app.register(None)
        css=Gtk.CssProvider();css.load_from_data(w.CSS)
        Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(),css,Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        win=w.Workbench(app)
        assert not win.workspace_selected and not win.new_btn.get_sensitive()
        assert not win.terminal_drawer.get_visible()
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
        # Exercise session protocol callbacks with a fake transport.
        calls=[];thread={"id":"fixture-thread","cwd":str(project),"name":"Fixture"}
        def request(method,params,cb):
            calls.append((method,params))
            if method=="thread/list":cb({"data":[thread],"nextCursor":"next"})
            else:cb({})
            return len(calls)
        win.request=request;win.ready=True;win.update_controls()
        win.refresh_sessions();assert len(win.session_data)==1
        win.session_search.set_text("Fixture");win.refresh_sessions()
        assert calls[-1][1]["searchTerm"]=="Fixture"
        win.session_change("thread/name/set",{"threadId":"fixture-thread","name":"Renamed"})
        win.thread_id="fixture-thread"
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
            delete.emit("clicked");dialog=dialogs[-1];win.thread_id="second-fixture"
            dialog.emit("response","delete")
            assert ("thread/delete",{"threadId":"second-fixture"}) in calls
            assert win.thread_id is None and "Session deleted" in names(win.buffer)
            assert not any(m=="thread/delete" and p["threadId"]=="fixture-thread" for m,p in calls)
        finally:
            Adw.MessageDialog.present=original_dialog_present
            for dialog in dialogs:dialog.destroy()
        print("PASS session search, rename, archive/restore, delete menu and cancel/confirm RPC wiring",flush=True)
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
        win.quit_client();win.destroy()
        restored=w.Workbench(app)
        assert restored.terminal_height==340 and restored.terminal_panel.body_height==340
        assert restored.side_widths=={"workspaces":360,"inspector":460}
        assert not restored.terminal_drawer.get_visible()
        restored.quit_client();restored.destroy()
        print('PASS terminal height resize, measured layout and saved preference',flush=True)
    print("GTK smoke passed",flush=True)

if __name__=="__main__":main()
