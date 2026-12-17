"""Compact, human-operated worktree manager in the Git repository menu."""
from pathlib import Path
import threading
from gi.repository import Adw,Gtk,GLib
from inspector_views import column,row,label,action,scrolled,clear_list,expanded_preview
import worktree_model as model


class WorktreeWindow(Gtk.Window):
    def __init__(self,owner):
        super().__init__(title="Git worktrees",transient_for=owner,default_width=630,default_height=390)
        self.owner=owner
        self.anchor=Path(owner.project).resolve()
        self.inspector=owner.git_inspector
        self.trees=[]
        self.loading=False
        self.closed=False
        self.dialog=None
        self.connect("close-request",self.close_window)
        content=column(8)
        for setter in (content.set_margin_top,content.set_margin_bottom,content.set_margin_start,content.set_margin_end):setter(10)
        bar=row(3);heading=label("Registered worktrees");heading.set_hexpand(True);bar.append(heading)
        self.buttons={}
        for key,icon,tip,cb in (
            ("refresh","view-refresh-symbolic","Refresh worktrees",self.refresh),
            ("add","list-add-symbolic","Create worktree",self.create_dialog),
            ("open","go-jump-symbolic","Open selected worktree as a workspace",self.open_selected),
            ("inspect","dialog-information-symbolic","Inspect selected worktree status",self.inspect_selected),
            ("compare","document-preview-symbolic","Compare selected branch with current branch",lambda *_:self.compare(False)),
            ("merge","object-select-symbolic","Review and merge selected worktree branch",lambda *_:self.compare(True)),
            ("remove","user-trash-symbolic","Remove a pristine linked worktree (keep branch)",self.remove_dialog)):
            b=action(icon,tip,cb);bar.append(b);self.buttons[key]=b
        content.append(bar)
        self.list=Gtk.ListBox(selection_mode=Gtk.SelectionMode.SINGLE)
        self.list.add_css_class("boxed-list")
        self.list.connect("row-selected",lambda *_:self.update_actions())
        content.append(scrolled(self.list));self.status=label("",True,True);content.append(self.status)
        self.set_child(content);self.refresh()

    def close_window(self,*_):
        self.closed=True
        return False

    def selected(self):
        r=self.list.get_selected_row()
        return r.tree if r else None

    def free(self):
        return not self.closed and not self.owner.closing and self.owner.workspace_selected and Path(self.owner.project).resolve()==self.anchor and not self.owner.busy and not self.inspector.operation and not self.loading

    def update_actions(self):
        if self.closed:return
        free=self.free();tree=self.selected();usable=bool(tree and not tree.bare and not tree.prunable)
        self.buttons["refresh"].set_sensitive(free)
        self.buttons["add"].set_sensitive(free and bool(self.trees))
        self.buttons["open"].set_sensitive(free and usable)
        self.buttons["inspect"].set_sensitive(free and usable)
        self.buttons["compare"].set_sensitive(free and usable and bool(tree.branch) and tree.path!=str(self.anchor))
        self.buttons["merge"].set_sensitive(free and usable and bool(tree.branch) and tree.path!=str(self.anchor))
        self.buttons["remove"].set_sensitive(free and usable and not tree.main and not tree.locked and tree.path!=str(self.anchor))

    def worker(self,func,done):
        if not self.free():return
        self.loading=True;self.update_actions();self.status.set_text("Inspecting Git…")
        def work():
            try:result=func();error=None
            except Exception as e:result=None;error=str(e)[:1000]
            def finish():
                self.loading=False
                if self.closed:return False
                self.update_actions()
                if error:self.status.set_text(error)
                elif self.free():done(result)
                return False
            GLib.idle_add(finish)
        threading.Thread(target=work,daemon=True).start()

    def refresh(self,*_):
        def done(values):
            old=self.selected();self.trees=values;clear_list(self.list);selection=None
            for item in values:
                line=Gtk.ListBoxRow();line.tree=item;body=column(2)
                for setter in (body.set_margin_top,body.set_margin_bottom,body.set_margin_start,body.set_margin_end):setter(7)
                name=label((item.branch or ("Detached HEAD" if item.detached else "Bare repository"))+(" · primary" if item.main else ""))
                name.set_ellipsize(3);body.append(name)
                meta=label(item.path+" · "+item.head[:10]+(" · locked" if item.locked else "")+(" · unavailable" if item.prunable else ""),True,True)
                body.append(meta);line.set_child(body);self.list.append(line)
                if old and old.path==item.path:selection=line
            self.list.select_row(selection or self.list.get_row_at_index(0))
            self.status.set_text(f"{len(values)} worktree(s) · branches remain shared across this repository.")
            self.update_actions()
        self.worker(lambda:model.inventory(self.anchor),done)

    def confirm(self,title,body,callback,affirmative="Apply",extra=None):
        if self.dialog or not self.free():return
        d=Adw.MessageDialog(transient_for=self,heading=title,body=body)
        if extra is not None:d.set_extra_child(extra)
        d.add_response("cancel","Cancel");d.add_response("apply",affirmative)
        d.set_default_response("cancel");d.set_close_response("cancel")
        self.dialog=d
        def response(_,resp):
            self.dialog=None
            if resp=="apply" and self.free():callback()
        d.connect("response",response);d.present()

    def perform(self,message,fn):
        if not self.free() or Path(self.inspector.repo or "/").resolve()!=self.anchor:return
        self.inspector.perform(message,lambda repo:fn(),lambda *_:self.refresh())

    def create_dialog(self,*_):
        fields=column()
        branch=Gtk.Entry(placeholder_text="Branch name",max_length=200)
        path=Gtk.Entry(placeholder_text="Absolute new directory",max_length=1024)
        path.set_text(str(self.anchor.parent/(self.anchor.name+"-agent")))
        existing=Gtk.CheckButton(label="Use an existing unchecked-out local branch")
        fields.append(branch);fields.append(path);fields.append(existing)
        def inspect():
            name=branch.get_text();dest=path.get_text();use_existing=existing.get_active()
            def reviewed(plan):
                dest,name,existing,base,tip=plan
                self.confirm("Create worktree?",f"Directory: {dest}\nBranch: {name}\nCommit: {tip}\n"+("Use existing branch." if existing else "Create a new branch at "+base+".")+"\nOnly the reviewed branch and new directory will be created.",
                             lambda:self.perform("Creating worktree",lambda:model.create(self.anchor,plan)),"Create")
            self.worker(lambda:model.create_plan(self.anchor,dest,name,use_existing),reviewed)
        self.confirm("New worktree","Choose a separate directory and branch.",inspect,"Inspect",fields)

    def open_selected(self,*_):
        tree=self.selected()
        if not tree:return
        def opened(item):
            self.owner.open_workspace_path(item.path)
            if Path(self.owner.project).resolve()==Path(item.path):self.close()
        self.worker(lambda:model.validate_target(self.anchor,tree.path,tree),opened)

    def inspect_selected(self,*_):
        tree=self.selected()
        if tree:self.worker(lambda:model.status_report(self.anchor,tree),lambda text:expanded_preview(self,"Worktree status",text))

    def remove_dialog(self,*_):
        tree=self.selected()
        if not tree or tree.main or tree.locked or tree.path==str(self.anchor):return
        def verified(item):
            self.confirm("Remove linked worktree?",f"{item.path}\nBranch: {item.branch or 'detached'} · {item.head}\nThe pristine directory and registration will be removed. The branch and commits are retained; existing Codex sessions may no longer have a working directory. No force removal.",
                         lambda:self.perform("Removing worktree",lambda:model.remove(self.anchor,item)),"Remove")
        def inspect():
            item=model.validate_target(self.anchor,tree.path,tree);model.ensure_pristine(item.path);return item
        self.worker(inspect,verified)

    def compare(self,merging):
        tree=self.selected()
        if not tree:return
        def reviewed(plan):
            branch,head,item,commits,stat=plan
            title=f"{item.branch} → {branch}"
            text=f"Current: {branch} {head}\nSource: {item.branch} {item.head}\nOnly committed changes are included.\n\nCommits (up to 100):\n{commits or '(none)'}\nDiff statistics:\n{stat or '(none)'}"
            if not merging:expanded_preview(self,title,text);return
            preview=Gtk.TextView(editable=False,cursor_visible=False,monospace=True,wrap_mode=Gtk.WrapMode.WORD_CHAR)
            preview.get_buffer().set_text(text)
            scroll=scrolled(preview,False);scroll.set_min_content_height(180);scroll.set_max_content_height(250)
            self.confirm("Merge selected branch?",title+"\nBoth worktrees must be clean. Conflicts require manual resolution; no push, branch deletion or worktree removal.",lambda:self.perform("Merging worktree branch",lambda:model.merge(self.anchor,plan)),"Merge",scroll)
        self.worker(lambda:model.compare(self.anchor,tree),reviewed)
