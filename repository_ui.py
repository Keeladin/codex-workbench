"""Compact Git repository administration menu and reviewed dialogs."""
from pathlib import Path
import threading
import time
import gi
gi.require_version("Gtk","4.0")
gi.require_version("Adw","1")
from gi.repository import Gtk,Adw,Gio,GLib
import git_repository as git

def label(text,wrap=False):
    return Gtk.Label(label=text,xalign=0,wrap=wrap)

def fields(*children):
    result=Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=8)
    for child in children:result.append(child)
    return result

def entry(prompt,text=""):
    return Gtk.Entry(placeholder_text=prompt,text=text,hexpand=True)

def field(title,widget):
    return fields(label(title),widget)

def summary(remotes,key="fetch"):
    if not remotes:return "No remotes configured."
    return "\n".join(r["name"]+"  ·  "+r[key][:180] for r in remotes[:12])+("\n… more remotes" if len(remotes)>12 else "")

class RepositoryControls:
    def __init__(self,inspector,top,toolbar):
        self.inspector=inspector;self.owner=inspector.owner
        self.buttons={}
        self.auth_state="unchecked";self.auth_login=None;self.auth_checking=False
        self.auth_checked_at=0.0;self.login_poll=0;self.login_deadline=0.0;self.closed=False
        self.auth_button=Gtk.Button(tooltip_text="Refresh GitHub sign-in status")
        self.auth_button.add_css_class("flat");self.auth_button.add_css_class("github-auth")
        line=Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL,spacing=4)
        self.auth_icon=Gtk.Image.new_from_icon_name("dialog-information-symbolic")
        self.auth_label=label("GitHub · not checked");self.auth_label.set_ellipsize(3);self.auth_label.set_max_width_chars(22)
        line.append(self.auth_icon);line.append(self.auth_label);self.auth_button.set_child(line)
        self.auth_button.connect("clicked",lambda *_:self.refresh_auth(force=True))
        self.menu=Gtk.MenuButton(label="Repository",tooltip_text="Repository settings, remotes, branches and history")
        self.menu.add_css_class("flat");top.append(self.menu)
        pop=Gtk.Popover();content=Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=3)
        for setter in (content.set_margin_top,content.set_margin_bottom,content.set_margin_start,content.set_margin_end):setter(5)
        def group(title,items):
            head=label(title);head.add_css_class("dim-label");head.add_css_class("caption")
            if title=="GitHub":self.auth_menu_header=head
            content.append(head)
            for key,title,icon,callback in items:
                b=Gtk.Button();b.add_css_class("flat")
                line=Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL,spacing=8)
                line.append(Gtk.Image.new_from_icon_name(icon));line.append(label(title));b.set_child(line)
                def chosen(_b,cb=callback):
                    pop.popdown();cb()
                b.connect("clicked",chosen);content.append(b);self.buttons[key]=b
        group("Repository",[
            ("init","Initialise repository…","folder-new-symbolic",self.review_init),
            ("clone","Clone repository…","folder-download-symbolic",self.review_clone),
            ("remotes","Manage remotes…","network-server-symbolic",self.manage_remotes),
            ("history","Commit history…","document-open-recent-symbolic",self.show_history),
            ("worktrees","Worktrees…","folder-visiting-symbolic",self.manage_worktrees)])
        content.append(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL))
        group("Branches",[
            ("branch_create","Create branch…","list-add-symbolic",self.review_branch_create),
            ("switch","Switch branch…","go-next-symbolic",lambda:self.review_branch_action(False)),
            ("merge","Merge branch…","object-select-symbolic",lambda:self.review_branch_action(True)),
            ("abort","Abort merge…","edit-undo-symbolic",self.review_abort)])
        content.append(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL))
        group("GitHub",[
            ("auth_refresh","Refresh GitHub status","view-refresh-symbolic",lambda:self.refresh_auth(force=True)),
            ("signin","GitHub sign in…","system-users-symbolic",self.github_signin),
            ("github_create","Create GitHub repository…","folder-new-symbolic",lambda:self.review_github(False)),
            ("publish","Publish current branch…","go-up-symbolic",lambda:self.review_github(True))])
        content.append(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL))
        group("Working tree",[
            ("discard","Discard selected changes…","edit-delete-symbolic",self.review_discard)])
        scroll=Gtk.ScrolledWindow();scroll.set_policy(Gtk.PolicyType.NEVER,Gtk.PolicyType.AUTOMATIC)
        scroll.set_max_content_height(530);scroll.set_min_content_width(250);scroll.set_propagate_natural_width(True);scroll.set_propagate_natural_height(True);scroll.set_child(content)
        pop.set_child(scroll);self.menu.set_popover(pop)
        pop.connect("show",lambda *_:self.refresh_auth())
        def action(icon,tip,cb):
            b=Gtk.Button(icon_name=icon,tooltip_text=tip);b.add_css_class("flat")
            b.connect("clicked",lambda *_:cb());toolbar.append(b);return b
        self.fetch_btn=action("network-transmit-receive-symbolic","Fetch remote changes",self.review_fetch)
        self.pull_btn=action("go-down-symbolic","Review and pull (fast-forward only)",self.review_pull)
        self.render_auth_status()

    def update(self):
        ins=self.inspector
        free=not ins.operation and not getattr(self.owner,"busy",False)
        ready=bool(ins.repo and free)
        self.menu.set_sensitive(free)
        for key in ("remotes","history","worktrees","branch_create","switch","merge","abort","publish"):
            self.buttons[key].set_sensitive(ready)
        self.buttons["worktrees"].set_sensitive(ready and ins.repo==self.owner.project)
        self.buttons["worktrees"].set_tooltip_text("Select the Git worktree root to manage worktrees.")
        self.buttons["init"].set_sensitive(free and bool(ins.workspace) and not ins.repo and not ins.refreshing)
        for key in ("clone","signin","github_create"):self.buttons[key].set_sensitive(free)
        self.buttons["auth_refresh"].set_sensitive(not self.auth_checking)
        ent=ins.selected
        discardable=bool(ent and (ent.status=="??" or ent.status[1] in ("M","D","T") and ent.status not in ("UU","UD","DU","AA","DD","AU","UA")))
        self.buttons["discard"].set_sensitive(ready and discardable)
        self.fetch_btn.set_sensitive(ready);self.pull_btn.set_sensitive(ready)

    def render_auth_status(self):
        states={
            "unchecked":("GitHub · not checked","dialog-information-symbolic","GitHub authentication has not been checked."),
            "checking":("GitHub · checking…","view-refresh-symbolic","Verifying the active GitHub account…"),
            "authenticated":("GitHub · "+str(self.auth_login),"emblem-ok-symbolic","Verified GitHub CLI account: @"+str(self.auth_login)+"."),
            "signed_out":("GitHub · signed out","dialog-warning-symbolic","Sign in through Repository → GitHub sign in."),
            "unverified":("GitHub · unverified","dialog-information-symbolic","Could not verify authentication. Check connectivity or sign in again."),
            "missing":("GitHub · CLI missing","dialog-warning-symbolic","Install GitHub CLI (gh) to use GitHub actions.")
        }
        state="checking" if self.auth_checking else self.auth_state
        text,icon,tip=states.get(state,states["unchecked"])
        self.auth_label.set_text(text);self.auth_icon.set_from_icon_name(icon)
        self.auth_button.set_tooltip_text(tip+" Click to refresh.")
        self.auth_button.set_sensitive(not self.auth_checking)
        self.auth_menu_header.set_text(text)
        self.auth_menu_header.set_tooltip_text(tip)
        for name in ("github-auth-ok","github-auth-warning"):self.auth_button.remove_css_class(name)
        if state=="authenticated":self.auth_button.add_css_class("github-auth-ok")
        elif state in ("signed_out","missing"):self.auth_button.add_css_class("github-auth-warning")
        self.buttons["auth_refresh"].set_sensitive(not self.auth_checking)

    def refresh_auth(self,force=False):
        if self.closed or self.auth_checking:return
        if not force and self.auth_checked_at and time.monotonic()-self.auth_checked_at<60:return
        self.auth_checking=True;self.render_auth_status()
        cwd=self.inspector.workspace or Path.home()
        def work():
            try:state,login=git.github_auth_status(cwd)
            except Exception:state,login="unverified",None
            def done():
                if self.closed:return False
                self.auth_state=state;self.auth_login=login
                self.auth_checked_at=time.monotonic();self.auth_checking=False
                self.render_auth_status()
                return False
            GLib.idle_add(done)
        threading.Thread(target=work,daemon=True).start()

    def poll_login(self):
        if self.closed or time.monotonic()>self.login_deadline or self.auth_state=="authenticated" and not self.auth_checking:
            self.login_poll=0;return False
        self.refresh_auth(force=True)
        return True

    def close(self):
        self.closed=True
        if self.login_poll:GLib.source_remove(self.login_poll);self.login_poll=0

    def dialog(self,title,body,confirm,callback,child=None,destructive=False):
        d=Adw.MessageDialog(transient_for=self.owner,heading=title,body=body)
        if child:d.set_extra_child(child)
        d.add_response("cancel","Cancel");d.add_response("confirm",confirm)
        d.set_default_response("cancel");d.set_close_response("cancel")
        d.set_response_appearance("confirm",Adw.ResponseAppearance.DESTRUCTIVE if destructive else Adw.ResponseAppearance.SUGGESTED)
        d.connect("response",lambda _d,r:callback() if r=="confirm" else None)
        d.present();return d

    def perform(self,message,func,callback=None,refresh=True,workspace=False):
        self.inspector.perform(message,func,callback,refresh,workspace=workspace)

    def action_for(self,repo,message,func):
        if self.inspector.repo==repo:self.perform(message,func)

    def inform(self,title,body):
        d=Adw.MessageDialog(transient_for=self.owner,heading=title,body=body)
        d.add_response("ok","OK");d.set_close_response("ok");d.present()

    def manage_worktrees(self):
        if self.inspector.operation or self.owner.busy or self.inspector.repo!=self.owner.project:return
        from worktree_ui import WorktreeWindow
        existing=getattr(self.owner,"worktree_window",None)
        if existing and not existing.closed:existing.present();return
        win=WorktreeWindow(self.owner)
        self.owner.worktree_window=win
        win.present()

    def review_init(self):
        path=self.inspector.workspace
        if not path:return
        self.dialog("Initialise Git repository?",str(path)+"\nCreate local Git metadata in this folder. Existing files will not be staged or committed.",
                    "Initialise",lambda:self.perform("Initialising repository",git.init_repo,workspace=True)
                    if self.inspector.workspace==path else None)

    def review_clone(self):
        chooser=Gtk.FileChooserNative(title="Choose parent folder for clone",transient_for=self.owner,
            action=Gtk.FileChooserAction.SELECT_FOLDER,accept_label="Choose parent folder")
        if self.inspector.workspace:chooser.set_current_folder(Gio.File.new_for_path(str(self.inspector.workspace.parent)))
        def selected(dialog,response):
            item=dialog.get_file() if response==Gtk.ResponseType.ACCEPT else None
            path=item.get_path() if item else None;dialog.destroy()
            if not path:return
            parent=Path(path);url=entry("https://github.com/owner/repository.git")
            name=entry("New directory name")
            def suggest(*_):
                if not name.get_text():
                    value=url.get_text().strip().rstrip("/").rsplit("/",1)[-1].removesuffix(".git")
                    if value and value not in (".",".."):name.set_text(value)
            url.connect("activate",suggest)
            def clone():
                self.perform("Cloning repository",lambda _,n=name.get_text(),u=url.get_text():git.clone_repo(parent,n,u),
                     lambda _,dest:self.owner.open_workspace_path(dest),workspace=True)
            self.dialog("Clone repository",str(parent)+"\nClone into a new folder under this parent. No existing directory is overwritten.",
                "Clone",clone,fields(field("Repository URL",url),field("New folder",name)))
        chooser.connect("response",selected);chooser.show()

    def manage_remotes(self):
        def show(repo,remotes):
            d=Adw.MessageDialog(transient_for=self.owner,heading="Repository remotes",body=str(repo)+"\n\n"+summary(remotes))
            names=Gtk.DropDown.new_from_strings([r["name"] for r in remotes])
            if remotes:d.set_extra_child(names)
            for choice,title in (("close","Close"),("add","Add"),("edit","Edit"),("remove","Remove")):d.add_response(choice,title)
            d.set_default_response("close");d.set_close_response("close")
            d.set_response_enabled("edit",bool(remotes));d.set_response_enabled("remove",bool(remotes))
            d.set_response_appearance("remove",Adw.ResponseAppearance.DESTRUCTIVE)
            def response(_d,choice):
                idx=names.get_selected();target=remotes[idx] if idx<len(remotes) else None
                if choice=="add":self.remote_form(repo,None,remotes)
                elif choice=="edit" and target:self.remote_form(repo,target,remotes)
                elif choice=="remove" and target:
                    self.dialog("Remove remote?",target["name"]+"\n"+target["fetch"]+"\n\nRemove the local remote configuration and its tracking references. The hosted repository is not deleted.",
                        "Remove",lambda:self.action_for(repo,"Removing remote",lambda r:git.remove_remote(r,target["name"],target["fingerprint"])),destructive=True)
            d.connect("response",response);d.present()
        self.perform("Reading remotes",git.remotes,show,False)

    def remote_form(self,repo,target,remotes):
        url=entry("HTTPS, SSH or absolute local repository URL")
        if target:
            if target["multiple"]:
                self.inform("Multiple URLs","This remote uses multiple URLs. Edit it in the terminal.");return
            extra=entry("Optional new, separate push URL")
            body=target["name"]+"\nFetch: "+target["fetch"]+"\nPush: "+target["push"]+"\n\nEnter a new fetch URL. Leave push URL blank to keep the existing push configuration."
            self.dialog("Edit remote",body,"Save",lambda:self.action_for(repo,"Updating remote",
                lambda r,u=url.get_text(),p=extra.get_text().strip() or None:git.edit_remote(r,target["name"],u,target["fingerprint"],p)),
                fields(field("Fetch URL",url),field("Separate push URL",extra)))
        else:
            used={r["name"] for r in remotes};name=entry("Remote name","origin" if "origin" not in used else "")
            self.dialog("Add remote",str(repo)+"\nConfigure a remote without sending any files.", "Add",
                lambda:self.action_for(repo,"Adding remote",lambda r,n=name.get_text(),u=url.get_text():git.add_remote(r,n,u)),
                fields(field("Remote name",name),field("Repository URL",url)))

    def choose_remote(self,remotes,prefer=""):
        if not remotes:raise ValueError("No configured remote. Use Repository → Manage remotes.")
        drop=Gtk.DropDown.new_from_strings([r["name"] for r in remotes])
        selected=next((i for i,r in enumerate(remotes) if r["name"]==prefer),None)
        drop.set_selected(selected if selected is not None else 0 if len(remotes)==1 else Gtk.INVALID_LIST_POSITION)
        return drop

    def review_fetch(self):
        def show(repo,remotes):
            if not remotes:self.inform("No remotes","Add a remote in Repository settings first.");return
            drop=self.choose_remote(remotes)
            def fetch():
                idx=drop.get_selected()
                if idx<len(remotes):
                    r=remotes[idx];self.action_for(repo,"Fetching",lambda p:git.fetch(p,r["name"],r["fingerprint"]))
            d=self.dialog("Fetch remote changes",summary(remotes)+"\nFetch updates remote-tracking references without changing checked-out files.",
                          "Fetch",fetch,drop)
            d.set_response_enabled("confirm",drop.get_selected()<len(remotes))
            drop.connect("notify::selected",lambda *_:d.set_response_enabled("confirm",drop.get_selected()<len(remotes)))
        self.perform("Checking remotes",git.remotes,show,False)

    def review_pull(self):
        def show(repo,plan):
            branch,head,remotes,upstream,remote_branch=plan
            drop=self.choose_remote(remotes,upstream);name=entry("Remote branch",remote_branch or branch)
            def pull():
                idx=drop.get_selected()
                if idx<len(remotes):
                    r=remotes[idx];self.action_for(repo,"Pulling",lambda p,n=name.get_text():git.pull(p,r["name"],n,branch,head,r["fingerprint"]))
            d=self.dialog("Pull into "+branch,summary(remotes)+"\n\nRequires a clean working tree. Only fast-forward updates are allowed; divergent history is not merged automatically.",
                "Pull",pull,fields(field("Remote",drop),field("Remote branch",name)))
            d.set_response_enabled("confirm",drop.get_selected()<len(remotes))
            drop.connect("notify::selected",lambda *_:d.set_response_enabled("confirm",drop.get_selected()<len(remotes)))
        self.perform("Reviewing pull",git.sync_plan,show,False)

    def review_push(self,*_):
        def show(repo,plan):
            branch,head,remotes,upstream,_remote_branch=plan
            drop=self.choose_remote(remotes,upstream);track=Gtk.CheckButton(label="Set upstream tracking if none",active=not bool(upstream))
            def push():
                idx=drop.get_selected()
                if idx<len(remotes):
                    r=remotes[idx]
                    self.action_for(repo,"Pushing",lambda p,t=track.get_active():git.push_reviewed(p,r["name"],branch,head,r["fingerprint"],t))
            d=self.dialog("Push current branch?",str(repo)+"\nBranch: "+branch+" · "+head[:12]+"\n\n"+summary(remotes,"push")+
                "\nSend this branch and its missing commits to the selected remote. No forced updates.",
                "Push",push,fields(field("Remote",drop),track))
            d.set_response_enabled("confirm",drop.get_selected()<len(remotes))
            drop.connect("notify::selected",lambda *_:d.set_response_enabled("confirm",drop.get_selected()<len(remotes)))
        self.perform("Checking push target",git.sync_plan,show,False)

    def review_branch_create(self):
        def show(repo,plan):
            branch,head,_branches=plan;name=entry("New branch name")
            switch=Gtk.CheckButton(label="Switch to new branch",active=True)
            self.dialog("Create branch",str(repo)+"\nFrom "+branch+" at "+head[:12]+". Switching requires a clean working tree.",
                "Create",lambda:self.action_for(repo,"Creating branch",lambda p,n=name.get_text(),sw=switch.get_active():git.create_branch(p,n,branch,head,sw)),
                fields(field("Branch name",name),switch))
        self.perform("Reading branches",git.branch_plan,show,False)

    def review_branch_action(self,merging):
        def show(repo,plan):
            branch,head,branches=plan
            options=[(n,tip) for n,tip in branches if n!=branch]
            if not options:self.inform("No other local branches","Create another branch first.");return
            drop=Gtk.DropDown.new_from_strings([n for n,_ in options])
            action="Merge" if merging else "Switch"
            def confirm():
                idx=drop.get_selected()
                if idx<len(options):
                    target,tip=options[idx];fn=git.merge_branch if merging else git.switch_branch
                    self.action_for(repo,action+" branch",lambda p:fn(p,target,tip,branch,head))
            self.dialog(action+" branch",str(repo)+"\nCurrent: "+branch+"\n"+(
                "Merge the selected local branch into the current branch. Requires a clean working tree; conflicts require manual resolution or Abort merge."
                if merging else "Check out the selected local branch. Requires a clean working tree."),
                action,confirm,drop)
        self.perform("Reading branches",git.branch_plan,show,False)

    def review_abort(self):
        repo=self.inspector.repo
        if not repo:return
        self.dialog("Abort merge?",str(repo)+"\nReturn to the pre-merge state. Conflict-resolution edits may be lost.",
                    "Abort merge",lambda:self.action_for(repo,"Aborting merge",git.abort_merge),destructive=True)

    def review_discard(self):
        ent=self.inspector.selected
        if not ent:return
        def show(repo,fingerprint):
            text="Permanently remove this single untracked file." if ent.status=="??" else "Discard unstaged changes by restoring this file from the index. Staged changes remain."
            self.dialog("Discard selected changes?",str(repo)+"\n"+ent.path+"\n\n"+text+"\nThis cannot be undone in Workbench.",
                "Discard",lambda:self.action_for(repo,"Discarding changes",lambda p:git.discard(p,ent,fingerprint)),destructive=True)
        self.perform("Reviewing discard",lambda repo:git.discard_plan(repo,ent),show,False)

    def show_history(self):
        def show(repo,commits):
            from inspector_views import scrolled,text_view,apply_diff
            win=Gtk.Window(title="Git history · "+repo.name,transient_for=self.owner,default_width=950,default_height=700)
            panes=Gtk.Paned(orientation=Gtk.Orientation.VERTICAL,wide_handle=True)
            panes.set_position(230)
            listing=Gtk.ListBox(selection_mode=Gtk.SelectionMode.SINGLE);listing.add_css_class("boxed-list")
            view=text_view();panes.set_start_child(scrolled(listing,horizontal=Gtk.PolicyType.NEVER));panes.set_end_child(scrolled(view))
            win.set_child(panes);generation=[0];alive=[True]
            win.connect("close-request",lambda *_:(alive.__setitem__(0,False),False)[1])
            for sha,short,date,subject in commits:
                r=Gtk.ListBoxRow();r.sha=sha
                line=label(short+"  "+date+"  "+subject);line.set_ellipsize(3)
                for setter in (line.set_margin_start,line.set_margin_end,line.set_margin_top,line.set_margin_bottom):setter(7)
                r.set_child(line);listing.append(r)
            def selected(_list,row):
                generation[0]+=1;serial=generation[0]
                if not row:return
                view.get_buffer().set_text("Loading commit…")
                def work():
                    try:text=git.commit_detail(repo,row.sha)
                    except Exception as e:text=str(e)
                    def done():
                        if alive[0] and generation[0]==serial:apply_diff(view,text)
                        return False
                    GLib.idle_add(done)
                threading.Thread(target=work,daemon=True).start()
            listing.connect("row-selected",selected)
            if commits:listing.select_row(listing.get_row_at_index(0))
            win.present()
        self.perform("Reading commit history",git.history,show,False)

    def github_signin(self):
        try:
            executable=git.github_cli()
            self.owner.terminal([executable,"auth","login","--hostname","github.com"],cwd=self.inspector.workspace or Path.home())
            self.owner.set_status("Complete GitHub sign-in in the terminal; checking automatically.")
            self.login_deadline=time.monotonic()+180
            self.refresh_auth(force=True)
            if not self.login_poll:self.login_poll=GLib.timeout_add_seconds(4,self.poll_login)
        except Exception as e:self.inform("GitHub sign in",str(e))

    def review_github(self,publish):
        workspace=self.inspector.workspace
        repo=self.inspector.repo
        if publish and (not workspace or not repo or Path(workspace).resolve()!=Path(repo).resolve()):
            self.inform("Select the repository root",
                        "Publishing a nested workspace would upload its entire parent repository. No files uploaded. Select the repository root first:\n"+str(repo or workspace))
            return
        def prepare(repo):
            if publish:
                branch,head,files=git.publication_plan(repo,workspace)
                names={r["name"] for r in git.remotes(repo)}
                return git.github_account(repo),branch,head,names,files
            return git.github_account(repo),None,None,set(),[]
        def show(repo,plan):
            account,branch,head,names,files=plan
            project=workspace or repo
            default=project.name if workspace else ""
            name=entry("owner/repository",account+"/"+default)
            visibility=Gtk.DropDown.new_from_strings(["Private","Public"])
            remote=entry("Remote name","origin" if "origin" not in names else "github")
            form=fields(field("GitHub owner / repository",name),field("Visibility",visibility))
            if publish:
                form.append(field("New local remote",remote))
                listing=Gtk.TextView(editable=False,cursor_visible=False,monospace=True,wrap_mode=Gtk.WrapMode.CHAR)
                listing.get_buffer().set_text("\n".join(files))
                scroll=Gtk.ScrolledWindow(min_content_height=130,max_content_height=230,propagate_natural_height=True)
                scroll.set_policy(Gtk.PolicyType.AUTOMATIC,Gtk.PolicyType.AUTOMATIC)
                scroll.set_child(listing);form.append(field(f"Files at reviewed commit ({len(files)})",scroll))
            def confirm():
                if self.inspector.workspace!=workspace or (publish and self.inspector.repo!=repo):
                    self.inform("Workspace changed","Review the publication again from the intended workspace.")
                    return
                vis="public" if visibility.get_selected()==1 else "private"
                if publish:
                    self.perform("Publishing to GitHub",lambda p,n=name.get_text(),r=remote.get_text():git.github_publish(p,n,vis,r,branch,head,workspace=workspace),
                        lambda _,url:self.inform("Published to GitHub",url))
                else:self.perform("Creating GitHub repository",lambda p,n=name.get_text():git.github_create(p,n,vis),
                    lambda _,url:self.inform("GitHub repository created",url+"\nNo local files were uploaded."),workspace=True)
            body=("Signed in as "+account+"\nWorkspace: "+str(project)+"\n\nPublic repositories expose their contents to anyone. Private is the default.\n"+
                ("Repository root: "+str(repo)+"\nBranch: "+branch+"\nReviewed commit: "+head+"\n\nPublish the entire committed branch, including all reachable commit history (which may contain previously deleted files). Uncommitted changes are not pushed. No other branches or tags are requested." if publish
                 else "Create an empty GitHub repository without pushing local files."))
            self.dialog("Publish to GitHub" if publish else "Create GitHub repository",body,
                "Create and push" if publish else "Create",confirm,form)
        self.perform("Checking GitHub authentication",prepare,show,False,workspace=not publish)
