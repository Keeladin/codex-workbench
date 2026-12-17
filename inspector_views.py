"""Native read-only file tree and Git diff inspector widgets."""
import gi
gi.require_version("Gtk","4.0")
gi.require_version("Adw","1")
from gi.repository import Adw,Gtk,Gio,GLib,GObject
from pathlib import Path
import threading
from workspace_data import directory_entries,preview_file,git_status,git_diff,display_path

def column(spacing=7):
    return Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=spacing)

def row(spacing=6):
    return Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL,spacing=spacing)

def label(text="",dim=False,wrap=False):
    w=Gtk.Label(label=text,xalign=0,wrap=wrap)
    if dim:w.add_css_class("dim-label")
    return w

def action(icon,tip,cb):
    b=Gtk.Button(icon_name=icon)
    b.add_css_class("flat");b.set_tooltip_text(tip);b.connect("clicked",cb)
    return b

def scrolled(widget,expand=True,horizontal=Gtk.PolicyType.AUTOMATIC):
    s=Gtk.ScrolledWindow()
    s.set_policy(horizontal,Gtk.PolicyType.AUTOMATIC)
    s.set_vexpand(expand);s.set_child(widget)
    return s

def text_view():
    v=Gtk.TextView(editable=False,cursor_visible=False,monospace=True,wrap_mode=Gtk.WrapMode.NONE)
    v.set_top_margin(8);v.set_bottom_margin(8);v.set_left_margin(8);v.set_right_margin(8)
    return v

def clear_list(widget):
    while (child:=widget.get_first_child()):widget.remove(child)

def apply_diff(view,text):
    buf=view.get_buffer()
    if not buf.get_tag_table().lookup("added"):
        dark=Adw.StyleManager.get_default().get_dark()
        buf.create_tag("added",foreground="#70dca3" if dark else "#17663d")
        buf.create_tag("deleted",foreground="#ff8e9b" if dark else "#ad2134")
        buf.create_tag("hunk",foreground="#91bafa" if dark else "#215bb2",weight=600)
        buf.create_tag("header",weight=700)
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
    wrap.append(bar);wrap.append(scrolled(view));win.set_child(wrap);win.present()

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
        self.view=text_view();lower.append(scrolled(self.view))
        panes.set_end_child(lower)
        self.copy_path.set_sensitive(False);self.expand.set_sensitive(False)
        self.selection=None;self.tree=None

    def set_root(self,root):
        self.root=Path(root).resolve()
        self.root_label.set_text(self.root.name)
        self.root_label.set_tooltip_text(str(self.root))
        self.refresh()

    def store_for(self,directory):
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

    def refresh(self):
        if not self.root:return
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
        top=row()
        self.branch=label("Git",True);self.branch.set_hexpand(True);self.branch.set_ellipsize(3)
        top.append(self.branch);top.append(action("view-refresh-symbolic","Refresh Git status and changes",lambda *_:self.refresh()))
        self.append(top)
        self.summary=label("Choose a workspace",True,True);self.append(self.summary)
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
        bottom.append(self.file_label);self.view=text_view();bottom.append(scrolled(self.view))
        panes.set_end_child(bottom)
        self.expand.set_sensitive(False);self.copy.set_sensitive(False);self.mode.set_sensitive(False)

    def set_workspace(self,path):
        path=Path(path).resolve()
        if path!=self.workspace:
            self.workspace=path;self.selected=None;self.preview="";self.diff_generation+=1
            self.repo=None;self.entries=[]
            clear_list(self.file_list)
            self.view.get_buffer().set_text("")
        self.refresh()

    def refresh(self):
        if not self.workspace:return
        self.status_generation+=1;generation=self.status_generation
        workspace=self.workspace
        self.summary.set_text("Refreshing Git status…")
        def work():
            try:result=git_status(workspace);error=None
            except Exception as e:result=None;error=str(e)
            def done():
                if generation!=self.status_generation:return False
                if error:
                    self.summary.set_text("Git inspection failed: "+error)
                    return False
                self.repo,branch,self.entries,limited=result
                self.branch.set_text(display_path(branch) if self.repo else "Not a Git repository")
                self.branch.set_tooltip_text(str(self.repo) if self.repo else "Not a Git repository")
                self.summary.set_text(f"{len(self.entries)} changed files"+(" · status truncated" if limited else "") if self.repo else "No repository found for this workspace.")
                previous=self.selected.path if self.selected else None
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
                if chosen is not None:self.file_list.select_row(chosen)
                elif self.entries:self.file_list.select_row(self.file_list.get_row_at_index(0))
                else:self.select_entry(self.file_list,None)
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
        self.refresh_diff()

    def refresh_diff(self):
        self.diff_generation+=1;generation=self.diff_generation
        entry=self.selected;repo=self.repo
        self.preview="";self.expand.set_sensitive(False);self.copy.set_sensitive(False)
        if not entry or not repo:
            self.view.get_buffer().set_text("");return
        staged=self.mode.get_selected()==1
        self.view.get_buffer().set_text("Loading diff…")
        def work():
            try:
                text,limited=git_diff(repo,entry,staged)
                if limited:text+="\n\n[Diff truncated to a bounded preview]"
            except Exception as e:text="Diff unavailable: "+str(e)
            def done():
                if generation!=self.diff_generation:return False
                self.preview=text;apply_diff(self.view,text)
                self.copy.set_sensitive(True);self.expand.set_sensitive(True)
                return False
            GLib.idle_add(done)
        threading.Thread(target=work,daemon=True).start()

    def open_preview(self,*_):
        if self.selected and self.preview:
            expanded_preview(self.owner,display_path(self.selected.path)+" · "+("Staged" if self.mode.get_selected()==1 else "Working tree"),self.preview,True)
