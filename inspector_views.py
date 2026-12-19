"""Native read-only file tree and Git diff inspector widgets."""
import gi
gi.require_version("Gtk","4.0")
gi.require_version("Adw","1")
from gi.repository import Adw,Gtk,Gio,GLib,GObject
from pathlib import Path
import threading
from workspace_data import directory_entries,preview_file,git_status,git_diff,display_path
import git_actions
from repository_ui import RepositoryControls

def column(spacing=7):
    return Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=spacing)

def row(spacing=6):
    return Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL,spacing=spacing)

def label(text="",dim=False,wrap=False):
    w=Gtk.Label(label=text,xalign=0,wrap=wrap)
    if dim:w.add_css_class("dim-label")
    return w

def action(icon,tip,cb):
    from qol_ui import accessible
    b=Gtk.Button(icon_name=icon)
    b.add_css_class("flat");b.set_tooltip_text(tip);accessible(b,tip);b.connect("clicked",cb)
    return b

def scrolled(widget,expand=True,horizontal=Gtk.PolicyType.AUTOMATIC):
    s=Gtk.ScrolledWindow()
    s.set_policy(horizontal,Gtk.PolicyType.AUTOMATIC)
    s.set_vexpand(expand);s.set_child(widget)
    return s

def text_view():
    v=Gtk.TextView(editable=False,cursor_visible=False,monospace=True,wrap_mode=Gtk.WrapMode.NONE)
    v.add_css_class("wb-mono-view")
    v.set_top_margin(8);v.set_bottom_margin(8);v.set_left_margin(10);v.set_right_margin(10)
    return v

def clear_list(widget):
    while (child:=widget.get_first_child()):widget.remove(child)

def refresh_diff_palette(buf,create=False):
    from ui_theme import palette as theme_palette
    dark=Adw.StyleManager.get_default().get_dark()
    p=theme_palette(dark)
    styles=(
        ("added",{"foreground":p["ok"],"paragraph_background":p["diff_add_bg"]}),
        ("deleted",{"foreground":p["err"],"paragraph_background":p["diff_del_bg"]}),
        ("hunk",{"foreground":p["info"],"paragraph_background":p["diff_hunk_bg"],"weight":600}),
        ("header",{"foreground":p["fg2"],"paragraph_background":p["diff_head_bg"],"weight":700}),
    )
    tt=buf.get_tag_table()
    for name,props in styles:
        tag=tt.lookup(name)
        if tag:
            for k,v in props.items():tag.set_property(k,v)
        elif create:buf.create_tag(name,**props)

def apply_diff(view,text):
    buf=view.get_buffer()
    refresh_diff_palette(buf,True)
    buf.set_text("")
    for line in text.splitlines(keepends=True):
        tag="header" if line.startswith(("diff --git ","index ","--- ","+++ ","rename ","new file ","deleted file ")) else "hunk" if line.startswith("@@") else "added" if line.startswith("+") else "deleted" if line.startswith("-") else None
        end=buf.get_end_iter()
        if tag:buf.insert_with_tags_by_name(end,line,tag)
        else:buf.insert(end,line)

def expanded_preview(parent,title,content,is_diff=False):
    win=Gtk.Window(title=title,transient_for=parent,default_width=950,default_height=720)
    view=text_view()
    if is_diff:apply_diff(view,content)
    else:view.get_buffer().set_text(content)
    wrap=column()
    bar=row()
    heading=label(title);heading.set_hexpand(True);heading.set_ellipsize(3);bar.append(heading)
    bar.append(action("edit-copy-symbolic","Copy preview",lambda *_:win.get_clipboard().set(content)))
    for setter in (bar.set_margin_top,bar.set_margin_start,bar.set_margin_end):setter(10)
    sc=scrolled(view);sc.add_css_class("wb-mono-frame")
    for setter in (sc.set_margin_bottom,sc.set_margin_start,sc.set_margin_end):setter(10)
    wrap.append(bar);wrap.append(sc);win.set_child(wrap);win.present()

class FileNode(GObject.Object):
    def __init__(self,path,kind,name=None):
        super().__init__()
        self.path=Path(path) if path is not None else None
        self.kind=kind
        self.name=name if name is not None else display_path(self.path.name)

class FileExplorer(Gtk.Box):
    def __init__(self,parent):
        super().__init__(orientation=Gtk.Orientation.VERTICAL,spacing=8)
        self.owner=parent;self.root=None;self.node=None;self.preview="";self.preview_generation=0
        self.monitors={};self.monitor_timer=0
        toolbar=row()
        self.root_label=label("Workspace files",True);self.root_label.set_hexpand(True);self.root_label.set_ellipsize(3)
        toolbar.append(self.root_label)
        self.hidden=Gtk.ToggleButton(icon_name="view-reveal-symbolic")
        self.hidden.set_tooltip_text("Show hidden files (Git metadata stays hidden)")
        self.hidden.add_css_class("flat");self.hidden.connect("toggled",lambda *_:self.refresh())
        toolbar.append(self.hidden)
        toolbar.append(action("view-refresh-symbolic","Refresh file tree",lambda *_:self.refresh()))
        self.append(toolbar)
        panes=Gtk.Paned(orientation=Gtk.Orientation.VERTICAL,wide_handle=True)
        panes.set_position(280);panes.set_vexpand(True);self.append(panes)
        factory=Gtk.SignalListItemFactory()
        factory.connect("setup",self.setup_item);factory.connect("bind",self.bind_item);factory.connect("unbind",self.unbind_item)
        self.list_view=Gtk.ListView(factory=factory);self.list_view.add_css_class("navigation-sidebar")
        self.list_view.connect("activate",self.activate_node)
        panes.set_start_child(scrolled(self.list_view,horizontal=Gtk.PolicyType.NEVER))
        lower=column()
        preview_bar=row()
        self.preview_label=label("Select a file to preview",True);self.preview_label.set_hexpand(True);self.preview_label.set_ellipsize(3)
        preview_bar.append(self.preview_label)
        self.copy_path=action("edit-copy-symbolic","Copy selected relative path",self.copy_selected_path)
        self.expand=action("view-fullscreen-symbolic","Open larger read-only preview",self.open_preview)
        preview_bar.append(self.copy_path);preview_bar.append(self.expand)
        lower.append(preview_bar)
        self.view=text_view();pv_scroll=scrolled(self.view);pv_scroll.add_css_class("wb-mono-frame");lower.append(pv_scroll)
        panes.set_end_child(lower)
        self.copy_path.set_sensitive(False);self.expand.set_sensitive(False)
        self.selection=None;self.tree=None

    def set_root(self,root):
        new_root=Path(root).resolve()
        if new_root!=self.root:self.stop_monitors()
        self.root=new_root
        self.root_label.set_text(self.root.name)
        self.root_label.set_tooltip_text(str(self.root))
        self.refresh(preserve=False)

    def store_for(self,directory):
        self.watch(directory)
        store=Gio.ListStore.new(FileNode)
        try:
            entries,limited=directory_entries(self.root,directory,self.hidden.get_active())
            for e in entries:store.append(FileNode(e.path,e.kind))
            if limited:store.append(FileNode(None,"notice","More entries not shown (directory limit)"))
        except (OSError,ValueError):
            store.append(FileNode(None,"notice","Directory unavailable"))
        return store

    def children(self,node,*_):
        return self.store_for(node.path) if node.kind=="directory" else None

    def watch(self,directory):
        if directory in self.monitors or len(self.monitors)>=128:return
        try:
            monitor=Gio.File.new_for_path(str(directory)).monitor_directory(Gio.FileMonitorFlags.WATCH_MOVES,None)
            monitor.connect("changed",self.monitor_changed);self.monitors[directory]=monitor
        except GLib.Error:pass

    def monitor_changed(self,*_):
        if not self.monitor_timer:self.monitor_timer=GLib.timeout_add(400,self.monitor_refresh)

    def monitor_refresh(self):
        self.monitor_timer=0;self.refresh(preserve=True)
        if getattr(self.owner,"git_inspector",None):self.owner.git_inspector.refresh(quiet=True)
        return False

    def stop_monitors(self):
        if self.monitor_timer:GLib.source_remove(self.monitor_timer);self.monitor_timer=0
        for monitor in self.monitors.values():monitor.cancel()
        self.monitors.clear()

    def refresh(self,preserve=True):
        if not self.root:return
        expanded=set();selected=self.node.path if preserve and self.node else None
        if preserve and self.tree:
            for i in range(self.tree.get_n_items()):
                r=self.tree.get_row(i)
                if r.get_expanded():expanded.add(r.get_item().path)
        self.preview_generation+=1
        self.node=None;self.preview=""
        self.preview_label.set_text("Select a file to preview")
        self.view.get_buffer().set_text("")
        self.copy_path.set_sensitive(False);self.expand.set_sensitive(False)
        self.tree=Gtk.TreeListModel.new(self.store_for(self.root),False,False,self.children)
        self.selection=Gtk.SingleSelection(model=self.tree,autoselect=False,can_unselect=True)
        self.selection.connect("notify::selected-item",self.select_node)
        self.list_view.set_model(self.selection)
        self.selection.set_selected(Gtk.INVALID_LIST_POSITION)
        i=0
        while i<self.tree.get_n_items():
            r=self.tree.get_row(i);path=r.get_item().path
            if path in expanded:r.set_expanded(True)
            if selected is not None and path==selected:self.selection.set_selected(i)
            i+=1

    def setup_item(self,_factory,item):
        expander=Gtk.TreeExpander()
        line=row()
        item.file_icon=Gtk.Image();line.append(item.file_icon)
        item.file_name=label();item.file_name.set_hexpand(True);item.file_name.set_ellipsize(3)
        line.append(item.file_name);expander.set_child(line);item.set_child(expander)

    def bind_item(self,_factory,item):
        tree_row=item.get_item();node=tree_row.get_item()
        item.get_child().set_list_row(tree_row)
        item.file_name.set_text(node.name)
        item.file_name.set_tooltip_text(display_path(node.path) if node.path else node.name)
        icon={"directory":"folder-symbolic","file":"text-x-generic-symbolic","link":"emblem-symbolic-link-symbolic","special":"dialog-warning-symbolic","notice":"dialog-information-symbolic"}
        item.file_icon.set_from_icon_name(icon.get(node.kind,"text-x-generic-symbolic"))

    def unbind_item(self,_factory,item):
        item.get_child().set_list_row(None)

    def activate_node(self,_list,position):
        tree_row=self.tree.get_row(position)
        if tree_row:
            node=tree_row.get_item()
            if node.kind=="directory":tree_row.set_expanded(not tree_row.get_expanded())
            elif node.kind=="file" and self.expand.get_sensitive():self.open_preview()

    def select_node(self,selection,*_):
        tree_row=selection.get_selected_item()
        self.preview_generation+=1;generation=self.preview_generation
        self.node=tree_row.get_item() if tree_row else None
        node=self.node
        self.preview="";self.expand.set_sensitive(False)
        self.copy_path.set_sensitive(bool(node and node.path))
        if not node or not node.path:
            self.preview_label.set_text("Select a file to preview");self.view.get_buffer().set_text("");return
        relative=display_path(node.path.relative_to(self.root))
        self.preview_label.set_text(relative);self.preview_label.set_tooltip_text(relative)
        if node.kind!="file":
            self.view.get_buffer().set_text("Folder — expand to explore." if node.kind=="directory" else "Symbolic link or special file — not followed.")
            return
        self.view.get_buffer().set_text("Loading preview…")
        root=self.root
        def work():
            text,limited=preview_file(root,node.path)
            if limited:text+="\n\n[Preview truncated at 256 KiB]"
            def done():
                if generation!=self.preview_generation:return False
                self.preview=text
                self.view.get_buffer().set_text(text)
                self.expand.set_sensitive(True)
                return False
            GLib.idle_add(done)
        threading.Thread(target=work,daemon=True).start()

    def copy_selected_path(self,*_):
        if self.node and self.node.path:
            self.owner.get_clipboard().set(str(self.node.path.relative_to(self.root)))

    def open_preview(self,*_):
        if self.node and self.node.path and self.expand.get_sensitive():
            expanded_preview(self.owner,display_path(self.node.path.relative_to(self.root)),self.preview)

class GitInspector(Gtk.Box):
    def __init__(self,parent):
        super().__init__(orientation=Gtk.Orientation.VERTICAL,spacing=8)
        self.owner=parent;self.workspace=None;self.repo=None;self.entries=[];self.selected=None
        self.status_generation=0;self.diff_generation=0;self.preview=""
        self.operation=False;self.refreshing=False
        top=row()
        self.branch=label("Git",True);self.branch.set_hexpand(True);self.branch.set_ellipsize(3)
        top.append(self.branch);top.append(action("view-refresh-symbolic","Refresh Git status and changes",lambda *_:self.refresh()))
        self.append(top)
        ops=row(4)
        self.stage_btn=action("list-add-symbolic","Stage selected file",lambda *_:self.change_index(True))
        self.unstage_btn=action("list-remove-symbolic","Unstage selected file",lambda *_:self.change_index(False))
        self.commit_btn=action("object-select-symbolic","Review and commit all staged files",self.review_commit)
        for b in (self.stage_btn,self.unstage_btn,self.commit_btn):ops.append(b)
        self.repo_controls=RepositoryControls(self,top,ops)
        self.push_btn=action("go-up-symbolic","Review and push current branch",self.repo_controls.review_push)
        ops.append(self.push_btn)
        self.operation_label=label("",True);self.operation_label.set_hexpand(True);self.operation_label.set_ellipsize(3)
        ops.append(self.operation_label);self.append(ops)
        status_row=row(4)
        self.summary=label("Choose a workspace",True,True);self.summary.set_hexpand(True)
        status_row.append(self.summary);status_row.append(self.repo_controls.auth_button);self.append(status_row)
        panes=Gtk.Paned(orientation=Gtk.Orientation.VERTICAL,wide_handle=True)
        panes.set_position(200);panes.set_vexpand(True);self.append(panes)
        self.file_list=Gtk.ListBox(selection_mode=Gtk.SelectionMode.SINGLE)
        self.file_list.add_css_class("boxed-list");self.file_list.connect("row-selected",self.select_entry)
        panes.set_start_child(scrolled(self.file_list,horizontal=Gtk.PolicyType.NEVER))
        bottom=column()
        controls=row()
        self.mode=Gtk.DropDown.new_from_strings(["Working tree","Staged"]);self.mode.set_hexpand(True)
        self.mode.connect("notify::selected",lambda *_:self.refresh_diff())
        controls.append(self.mode)
        self.expand=action("view-fullscreen-symbolic","Open larger diff",self.open_preview)
        self.copy=action("edit-copy-symbolic","Copy diff",lambda *_:self.owner.get_clipboard().set(self.preview))
        controls.append(self.copy);controls.append(self.expand);bottom.append(controls)
        self.file_label=label("Select a changed file",True);self.file_label.set_ellipsize(3)
        bottom.append(self.file_label);self.view=text_view();git_sc=scrolled(self.view);git_sc.add_css_class("wb-mono-frame");bottom.append(git_sc)
        panes.set_end_child(bottom)
        self.expand.set_sensitive(False);self.copy.set_sensitive(False);self.mode.set_sensitive(False)
        self.update_actions()

    def set_workspace(self,path):
        path=Path(path).resolve()
        if path!=self.workspace:
            self.workspace=path;self.selected=None;self.preview="";self.diff_generation+=1
            self.refreshing=False;self.status_generation+=1
            self.repo=None;self.entries=[]
            clear_list(self.file_list)
            self.view.get_buffer().set_text("")
        self.refresh()

    def refresh(self,quiet=False):
        if not self.workspace or self.operation or self.refreshing:return
        self.refreshing=True
        self.status_generation+=1;generation=self.status_generation
        workspace=self.workspace
        if not quiet:self.summary.set_text("Refreshing Git status…")
        def work():
            try:result=git_status(workspace);error=None
            except Exception as e:result=None;error=str(e)
            def done():
                if generation!=self.status_generation:return False
                self.refreshing=False
                if error:
                    self.summary.set_text("Git inspection failed: "+error)
                    return False
                old_entries=self.entries;old_repo=self.repo
                self.repo,branch,self.entries,limited=result
                self.branch.set_text(display_path(branch) if self.repo else "Not a Git repository")
                self.branch.set_tooltip_text((display_path(branch)+"\n"+str(self.repo)) if self.repo else "Not a Git repository")
                self.summary.set_text(f"{len(self.entries)} changed files"+(" · status truncated" if limited else "") if self.repo else "No repository found. Use Repository → Initialise or Clone.")
                if quiet and old_repo==self.repo and old_entries==self.entries:
                    self.update_actions()
                    if self.selected:self.refresh_diff(quiet=True)
                    return False
                previous=self.selected.path if self.selected else None
                previous_mode=self.mode.get_selected()
                self.selected=None
                clear_list(self.file_list)
                chosen=None
                for entry in self.entries:
                    r=Gtk.ListBoxRow();r.entry=entry
                    line=row()
                    for setter in (line.set_margin_start,line.set_margin_end,line.set_margin_top,line.set_margin_bottom):setter(6)
                    badge=label(entry.status.replace(" ","·"));badge.add_css_class("monospace")
                    line.append(badge)
                    title=label(display_path(entry.path));title.set_hexpand(True);title.set_ellipsize(3);line.append(title)
                    r.set_tooltip_text((display_path(entry.old_path)+" → " if entry.old_path else "")+display_path(entry.path))
                    r.set_child(line);self.file_list.append(r)
                    if entry.path==previous:chosen=r
                if chosen is not None:
                    self.file_list.select_row(chosen)
                    if chosen.entry.status!="??":self.mode.set_selected(previous_mode)
                elif self.entries:self.file_list.select_row(self.file_list.get_row_at_index(0))
                else:self.select_entry(self.file_list,None)
                self.update_actions()
                return False
            GLib.idle_add(done)
        threading.Thread(target=work,daemon=True).start()

    def select_entry(self,_list,selected):
        old=self.selected
        self.selected=selected.entry if selected else None
        if self.selected:
            self.file_label.set_text(display_path(self.selected.path))
            self.file_label.set_tooltip_text(display_path(self.selected.path))
            self.mode.set_sensitive(self.selected.status!="??")
            if not old or old.path!=self.selected.path:
                staged=self.selected.status!="??" and self.selected.status[0]!=" " and self.selected.status[1]==" "
                self.mode.set_selected(1 if staged else 0)
        else:
            self.file_label.set_text("Select a changed file");self.mode.set_sensitive(False)
        self.update_actions();self.refresh_diff()

    def refresh_diff(self,quiet=False):
        self.diff_generation+=1;generation=self.diff_generation
        entry=self.selected;repo=self.repo
        if not quiet:
            self.preview="";self.expand.set_sensitive(False);self.copy.set_sensitive(False)
        if not entry or not repo:
            self.view.get_buffer().set_text("");return
        staged=self.mode.get_selected()==1
        if not quiet:self.view.get_buffer().set_text("Loading diff…")
        def work():
            try:
                text,limited=git_diff(repo,entry,staged)
                if limited:text+="\n\n[Diff truncated to a bounded preview]"
            except Exception as e:text="Diff unavailable: "+str(e)
            def done():
                if generation!=self.diff_generation:return False
                if text!=self.preview: self.preview=text;apply_diff(self.view,text)
                self.copy.set_sensitive(True);self.expand.set_sensitive(True)
                return False
            GLib.idle_add(done)
        threading.Thread(target=work,daemon=True).start()

    def update_actions(self):
        ready=bool(self.repo and not self.operation and not getattr(self.owner,"busy",False))
        st=self.selected.status if self.selected else ""
        self.stage_btn.set_sensitive(ready and bool(st) and (st=="??" or st[1]!=" "))
        self.unstage_btn.set_sensitive(ready and bool(st) and st!="??" and st[0]!=" ")
        self.commit_btn.set_sensitive(ready)
        self.push_btn.set_sensitive(ready)
        if hasattr(self,"repo_controls"):self.repo_controls.update()

    def perform(self,message,func,callback=None,refresh=True,workspace=False):
        if self.operation or getattr(self.owner,"busy",False):return
        context=self.workspace
        repo=(context or Path.home()) if workspace else self.repo
        if not repo:return
        self.operation=True;self.status_generation+=1;self.refreshing=False;self.operation_label.set_text(message)
        self.update_actions();self.owner.update_controls()
        def work():
            try:result=func(repo);error=None
            except Exception as e:result=None;error=str(e)
            def done():
                self.operation=False;self.operation_label.set_text("")
                self.update_actions();self.owner.update_controls()
                if error:
                    self.owner.set_status(error)
                    d=Adw.MessageDialog(transient_for=self.owner,heading="Git operation",body=error[:3000])
                    d.add_response("ok","OK");d.present()
                elif self.workspace==context and (workspace or self.repo==repo):
                    if callback:callback(repo,result)
                    else:self.owner.set_status(message+" completed")
                if refresh:self.refresh()
                return False
            GLib.idle_add(done)
        threading.Thread(target=work,daemon=True).start()

    def change_index(self,staging):
        entry=self.selected
        if not entry:return
        self.perform("Staging" if staging else "Unstaging",
                     lambda repo:(git_actions.stage if staging else git_actions.unstage)(repo,entry))

    def review_commit(self,*_):
        def review(repo,plan):
            fingerprint,files=plan
            body=str(repo)+"\n\nCommit all staged files in this repository ("+str(len(files))+"):\n"+"\n".join(files[:20])
            if len(files)>20:body+="\n… and "+str(len(files)-20)+" more"
            d=Adw.MessageDialog(transient_for=self.owner,heading="Commit staged changes",body=body)
            name=Gtk.Entry(placeholder_text="Commit message");d.set_extra_child(name)
            d.add_response("cancel","Cancel");d.add_response("commit","Commit")
            d.set_default_response("cancel");d.set_close_response("cancel")
            d.set_response_appearance("commit",Adw.ResponseAppearance.SUGGESTED)
            d.set_response_enabled("commit",False)
            name.connect("changed",lambda *_:d.set_response_enabled("commit",bool(name.get_text().strip())))
            def response(_d,choice):
                if choice=="commit" and self.repo==repo:self.perform("Committing",lambda r,message=name.get_text():git_actions.commit(r,message,fingerprint))
            d.connect("response",response);d.present()
        self.perform("Reviewing staged files",git_actions.commit_plan,review,False)

    def review_push(self,*_):
        self.repo_controls.review_push()

    def open_preview(self,*_):
        if self.selected and self.preview:
            expanded_preview(self.owner,display_path(self.selected.path)+" · "+("Staged" if self.mode.get_selected()==1 else "Working tree"),self.preview,True)
