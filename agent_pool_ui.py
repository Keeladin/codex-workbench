"""Human-supervised parallel Codex conversations with exact session/turn routing."""
from rpc_protocol import ProtocolError,HistoryOverflow
from session_history import request_turn_page
from execution_evidence import valid_live_item,ExecutionEvidence,unresolved_events,complete_activity
import copy
from pathlib import Path
import threading
import uuid
from gi.repository import Adw,Gtk,GLib
from inspector_views import column,row,label,action,scrolled,clear_list,expanded_preview
from agent_pool_model import (AgentJob,AgentStore,ACTIVE,ROLES,MAX_AGENTS,RECHECK_PAGE_SIZE,new_agent,verify_thread,
                              disconnected_status,restore_failed_delegation,reconcile_agent,
                              inspect_execution_history,inspect_turn_history,terminal_conflict)
from agent_activity import abbreviated,TurnActivity
from agent_snapshot import snapshot_workspace,compare_snapshots,format_comparison
from session_controller import TERMINAL,archived_resume_error,writer_resume_error,execution_identity
from qol_ui import accessible
from interaction import QUESTION_METHOD,parse_questions,question_response
from interaction_ui import QuestionCard
from permission_policy import (SANDBOX_MODES,APPROVAL_POLICIES,PERMISSION_APPROVAL,REVIEWABLE,
                               FILE_APPROVAL,turn_permissions,verified_resume_policy)
from workflow_model import WorkflowStore,checkpoint,add_checkpoint
import worktree_model as worktrees


class AgentPool(Gtk.Box):
    def __init__(self,owner,directory):
        super().__init__(orientation=Gtk.Orientation.VERTICAL,spacing=6)
        self.owner=owner;self.store=AgentStore(directory)
        self.jobs={};self.pending={};self.finalizing=set();self.working=False;self.closed=False;self.error="";self.dialog=None
        self.chosen=None;self.rendering=False;self.request_widgets={};self.view_request_key=None
        try:
            board=self.store.load();changed=False
            for data in board["agents"]:
                if data["status"] in ACTIVE or data.get("pending_turns") or data.get("pending_overflow") or data.get("unbound_activity"):
                    data["status"]=disconnected_status(data);changed=True
                self.jobs[data["id"]]=AgentJob(data)
                if data["status"] in ("not-started","failed"):self.restore_launch_task(data)
            if changed:self.save()
        except Exception:
            self.error="Agent registry unavailable. Existing data was preserved; launches disabled."
        bar=row(2);bar.add_css_class("agent-pool-tools");self.summary=label("Agents",True);self.summary.set_hexpand(True);self.summary.set_ellipsize(3);bar.append(self.summary)
        self.buttons={}
        for key,icon,tip,cb in (
            ("add","list-add-symbolic","Launch an independent Codex agent",self.launch_dialog),
            ("steer","go-next-symbolic","Steer selected running agent",self.steer_dialog),
            ("stop","media-playback-stop-symbolic","Interrupt exact selected turn",self.stop_dialog),
            ("recheck","view-refresh-symbolic","Reconcile selected unverified session",self.recheck),
            ("open","go-jump-symbolic","Open selected session when pool is idle",self.open_selected),
            ("remove","user-trash-symbolic","Remove selected inactive local agent record",self.remove_dialog)):
            b=action(icon,tip,cb);bar.append(b);self.buttons[key]=b
        self.append(bar)
        self.list=Gtk.ListBox(selection_mode=Gtk.SelectionMode.SINGLE);self.list.add_css_class("boxed-list")
        self.list.connect("row-selected",self.select)
        scroll=scrolled(self.list);scroll.set_min_content_height(100);self.append(scroll)
        self.detail=label("",True,True);self.detail.set_selectable(True);self.append(self.detail)
        controls=row(2)
        self.activity_btn=action("document-preview-symbolic","Inspect selected agent's activity, plan and reported changes",self.preview)
        controls.append(self.activity_btn)
        self.output_btn=action("utilities-terminal-symbolic","View selected agent's bounded response",self.preview_output);controls.append(self.output_btn)
        self.append(controls)
        self.request_box=column();self.request_scroll=scrolled(self.request_box,False)
        self.request_scroll.set_max_content_height(310);self.request_scroll.set_propagate_natural_height(True);self.append(self.request_scroll)
        self.status=label("",True,True);self.append(self.status)
        self.render()

    @property
    def active(self):
        return [j for j in self.jobs.values() if j.active]

    @property
    def blocking(self):
        return self.working or bool(self.active) or bool(self.finalizing) or any(j.reconciling for j in self.jobs.values())

    def selected(self):return self.jobs.get(self.chosen)

    def save(self):
        if self.closed:return False
        try:
            self.store.save(dict(version=1,workspace=self.store.workspace,agents=[j.data for j in self.jobs.values()]))
            return True
        except Exception as e:
            self.error="Agent registry could not be saved. No new launches: "+str(e)[:160]
            return False

    def restore_launch_task(self,data):
        if data.get("submission") not in ("not-sent","rejected") or not data.get("task_before"):return
        wf=self.owner.workflow
        local=wf.board is not None and wf.store.workspace==data["origin"]
        try:
            if local:
                candidate=copy.deepcopy(wf.board)
                if restore_failed_delegation(candidate,data) and not wf.mutate(lambda b:restore_failed_delegation(b,data)):
                    raise RuntimeError("Task assignment could not be restored.")
            else:
                store=WorkflowStore(wf.directory,data["origin"]);board=store.load()
                if restore_failed_delegation(board,data):store.save(board)
        except Exception:
            self.error="Could not restore the rejected or unsent agent task. Review the task board before launching."

    def connected(self):
        return bool(not self.closed and self.owner.ready and self.owner.rpc)

    def free_primary(self):
        o=self.owner
        return bool(not self.closed and o.workspace_selected and not o.session.busy and not o.pending_steer
                    and not o.git_inspector.operation and not o.integrations.blocking and not o.workflow.blocking)

    def can_launch(self):
        return bool(self.connected() and self.free_primary() and not self.working and not self.finalizing and not self.error
                    and len(self.active)<MAX_AGENTS and len(self.jobs)<100 and not any(j.evidence.interrupt or j.reconciling or j.needs_recheck for j in self.jobs.values()))

    def say(self,text):
        self.status.set_text(text);self.owner.set_status(text)

    def changed(self,persist=False):
        if persist:self.save()
        self.render()
        if not self.closed:self.owner.update_controls()

    def select(self,_,r):
        if self.rendering:return
        self.chosen=r.ident if r else None
        self.view_request_key=None;self.update_actions()

    def render(self):
        if self.closed:return
        self.rendering=True
        try:
            clear_list(self.list);selection=None
            for job in self.jobs.values():
                d=job.data;item=Gtk.ListBoxRow();item.ident=d["id"];body=column(1)
                for setter in (body.set_margin_top,body.set_margin_bottom,body.set_margin_start,body.set_margin_end):setter(5)
                title=label(d["name"]+" · "+d["role"]);title.set_ellipsize(3);body.append(title)
                subtitle=d["status"].capitalize()+" · "+(d["branch"] or Path(d["cwd"]).name)
                if job.requests:subtitle+=f" · {len(job.requests)} request(s)"
                if job.checkpoint_pending:subtitle+=" · checkpoint pending"
                elif d.get("checkpoint_superseded"):subtitle+=" · manual review"
                short=label(subtitle,True);short.set_ellipsize(3);body.append(short)
                item.set_child(body);self.list.append(item)
                if d["id"]==self.chosen:selection=item
            selection=selection or self.list.get_row_at_index(0)
            self.list.select_row(selection);self.chosen=selection.ident if selection else None
        finally:self.rendering=False
        self.update_actions()

    def update_actions(self):
        if self.closed:return
        job=self.selected();active=len(self.active);requests=sum(len(j.requests) for j in self.jobs.values())
        self.summary.set_text(f"{active}/{MAX_AGENTS} active"+(" · checking" if self.finalizing else ""))
        if hasattr(self.owner,"agent_page"):
            self.owner.agent_page.set_title(f"Agents ({active}{', '+str(requests)+' requests' if requests else ''})" if active or requests else "Agents")
        if hasattr(self.owner,"agents_btn"):
            self.owner.agents_btn.set_visible(bool(active or requests or self.finalizing))
            self.owner.agents_btn.set_label(f"Agents · {active}"+(f" / {requests} requests" if requests else ""))
        self.buttons["add"].set_sensitive(self.can_launch())
        self.buttons["open"].set_sensitive(bool(job and job.data["thread"] and job.data["status"]!="not-started" and job.data.get("submission")!="rejected" and not self.blocking and self.free_primary() and self.connected()))
        self.buttons["remove"].set_sensitive(bool(job and not job.active and not job.reconciling and not self.working and job.data["id"] not in self.finalizing))
        archived=bool(job and job.data.get("archived"))
        tip="Restore and Recheck archived agent…" if archived else "Reconcile selected unverified session"
        if job and job.checkpoint_pending:tip="Retry checkpoint from verified activity"
        button=self.buttons["recheck"]
        button.set_icon_name("edit-undo-symbolic" if archived else "view-refresh-symbolic")
        button.set_tooltip_text(tip);accessible(button,tip)
        missing_preview=job and any(r["method"] in REVIEWABLE and (job.file_previews.blocked(r["params"]) or
                                  (r["method"]==FILE_APPROVAL and not job.file_previews.available(r["params"])))
                                  for r in job.requests.values())
        self.buttons["recheck"].set_sensitive(bool(job and (job.needs_recheck or job.checkpoint_pending or missing_preview) and not job.checkpoint_read and job.data["thread"] and self.connected() and not job.reconciling and not job.launch_pending and not job.evidence.interrupt))
        running=bool(job and job.assignment_verified and self.connected())
        self.buttons["steer"].set_sensitive(running and not job.steering and not job.requests if job else False)
        self.buttons["stop"].set_sensitive(bool(job and self.connected() and job.execution.can_stop))
        self.activity_btn.set_sensitive(bool(job and job.activity))
        self.output_btn.set_sensitive(bool(job and job.output))
        if job:
            d=job.data;a=job.activity
            text=f"{d['cwd']}\n{d['sandbox']} · {d['approval']}"
            if d["task_title"]:text+="\nTask: "+d["task_title"]
            if a:
                done=sum(s=="completed" for _,s in a.plan)
                counts=a.command_counts()
                text+=f"\nPlan {done}/{len(a.plan)} · {counts[0]} commands · {len(a.reported_paths(True))} reported paths"
                current=next((step for step,status in a.plan if status=="inProgress"),None)
                if current:text+="\nNow: "+abbreviated(current,160)
                if a.summary_partial:text+="\nPartial activity · some details may be missing."
                if a.plan_truncated:text+="\nPlan truncated."
            if job.tokens is not None:text+=f"\nThread tokens: {job.tokens:,}"
            if job.writer_blocked:
                text+="\nOpen in another Codex client. Close it there, then select Recheck."
            elif d.get("archived"):
                text+="\nArchived · choose Restore and Recheck to recover this agent."
            elif job.needs_recheck:
                text+="\nExact turn verified · Stop only." if job.live and not job.unresolved and not job.reconciling else "\nRecheck before starting or changing repositories."
            if job.checkpoint_pending:
                text+="\nReading checkpoint activity…" if job.checkpoint_read else "\nCheckpoint incomplete · use Recheck to retry."
            elif d.get("checkpoint_superseded"):
                text+="\nNewer work in this session. Automatic checkpoint withheld. Select Open for manual review."
            elif d.get("activity_incomplete"):text+="\nActivity incomplete."
            if d.get("outcome_conflict"):text+="\nConflicting outcomes · automatic checkpoint withheld."
            if d.get("pending_overflow"):text+="\nExcess unresolved turn identities; inspect the runtime before any further work."
            self.detail.set_text(text)
        else:self.detail.set_text("Launch agents into separate registered worktrees. The main composer and Git mutations are locked during pool activity.")
        if self.error:self.status.set_text(self.error)
        self.render_requests()

    def confirm(self,title,body,callback,affirmative="Apply",extra=None,recheck_only=None):
        if self.dialog is not None or self.closed:return
        d=Adw.MessageDialog(transient_for=self.owner,heading=title,body=body)
        if extra is not None:d.set_extra_child(extra)
        d.add_response("cancel","Cancel")
        if recheck_only:d.add_response("recheck","Recheck only")
        d.add_response("apply",affirmative)
        d.set_default_response("cancel");d.set_close_response("cancel")
        self.dialog=d
        def response(_,resp):
            self.dialog=None
            if resp=="apply" and not self.closed:callback()
            elif resp=="recheck" and recheck_only and not self.closed:recheck_only()
        d.connect("response",response);d.present()

    def inspect(self,func,done):
        if not self.can_launch():return
        anchor=str(Path(self.owner.project).resolve())
        self.working=True;self.changed();self.say("Inspecting registered worktrees…")
        def worker():
            try:result=func(anchor);error=None
            except Exception as e:result=None;error=str(e)[:400]
            def finish():
                if self.closed:return False
                self.working=False;self.changed()
                if error:self.say(error)
                elif self.can_launch() and str(Path(self.owner.project).resolve())==anchor:done(anchor,result)
                return False
            GLib.idle_add(finish)
        threading.Thread(target=worker,daemon=True).start()

    def launch_dialog(self,*_):
        def show(anchor,trees):
            occupied={j.data["cwd"] for j in self.active}
            choices=[t for t in trees if not t.prunable and not t.bare and t.path not in occupied and t.head and Path(t.path).is_dir()]
            if not choices:self.say("No available worktree. Create one in Git → Repository → Worktrees.");return
            fields=column(5)
            name=Gtk.Entry(placeholder_text="Agent name",max_length=80)
            role=Gtk.DropDown.new_from_strings(ROLES)
            paths=Gtk.DropDown.new_from_strings(tuple((t.branch or "Detached")+" · "+t.path for t in choices))
            # Gtk.DropDown's natural width can be long; the dialog alone may expand.
            sandbox=Gtk.DropDown.new_from_strings(SANDBOX_MODES)
            approval=Gtk.DropDown.new_from_strings(APPROVAL_POLICIES)
            models=[None]+list(self.owner.models)
            models_dd=Gtk.DropDown.new_from_strings(["CLI default"]+[m["label"] for m in models[1:]])
            from preferences_model import resolve_model
            default_model,default_effort,_=resolve_model(self.owner.preferences,self.owner.models)
            models_dd.set_selected(next((i for i,m in enumerate(models) if m and m["id"]==default_model),0))
            effort=Gtk.DropDown()
            def populate(*_):
                selected=models[models_dd.get_selected()]
                efforts=selected["efforts"] if selected else []
                effort.set_model(Gtk.StringList.new(["Default"]+[e["id"] for e in efforts]));effort.set_selected(0)
            models_dd.connect("notify::selected",populate);populate()
            selected=models[models_dd.get_selected()]
            if selected:effort.set_selected(next((i+1 for i,e in enumerate(selected["efforts"]) if e["id"]==default_effort),0))
            board=self.owner.workflow.board
            tasks=[None]+[copy.deepcopy(t) for t in (board["tasks"] if board else []) if not t["thread"] and t["status"]!="Done" and not any(j.active and j.data["task"]==t["id"] and j.data["origin"]==anchor for j in self.jobs.values())]
            task_dd=Gtk.DropDown.new_from_strings(["No linked task"]+[t["title"] for t in tasks[1:]])
            prompt=Gtk.TextView(wrap_mode=Gtk.WrapMode.WORD_CHAR);prompt.set_size_request(-1,110)
            def choose(*_):
                task=tasks[task_dd.get_selected()]
                if task:prompt.get_buffer().set_text("Task: "+task["title"]+"\n"+task["notes"])
            task_dd.connect("notify::selected",choose)
            for key,w in (("Name",name),("Role",role),("Worktree",paths),("Sandbox",sandbox),("Approvals",approval),("Model",models_dd),("Reasoning effort",effort),("Delegate task",task_dd)):
                line=row(5);l=label(key,True);l.set_size_request(105,-1);line.append(l);w.set_hexpand(True);line.append(w);fields.append(line)
            fields.append(label("Instructions",True));fields.append(scrolled(prompt,False))
            def review():
                if not self.can_launch() or str(Path(self.owner.project).resolve())!=anchor:return
                buf=prompt.get_buffer();raw=buf.get_text(buf.get_start_iter(),buf.get_end_iter(),False).strip()
                role_name=ROLES[role.get_selected()];agent_name=name.get_text().strip() or role_name
                tree=choices[paths.get_selected()];mode=SANDBOX_MODES[sandbox.get_selected()];policy=APPROVAL_POLICIES[approval.get_selected()]
                task=tasks[task_dd.get_selected()]
                if not raw or len(raw)>12000:self.say("Enter agent instructions (1–12000 characters).");return
                model=models[models_dd.get_selected()]
                options={}
                if model:
                    options["model"]=model["id"];idx=effort.get_selected()
                    if idx and idx<=len(model["efforts"]):options["effort"]=model["efforts"][idx-1]["id"]
                def checked(origin,item):
                    body=f"{agent_name} · {role_name}\nWorktree: {item.path}\nBranch: {item.branch or 'detached'} · {item.head}\n{mode} · {policy}\nOne separate Codex turn will start and may consume usage. MCP tools may have independent permissions."
                    if task:body+="\nTask: "+task["title"]
                    self.confirm("Launch agent?",body,lambda:self.validate_and_launch(origin,item,agent_name,role_name,mode,policy,task,raw,options),"Launch")
                self.inspect(lambda a:worktrees.validate_target(a,tree.path,tree,mode=="workspace-write"),checked)
            self.confirm("New agent","Independent session; each active agent needs a different worktree.",review,"Review",fields)
        self.inspect(worktrees.inventory,show)

    def validate_and_launch(self,anchor,tree,name,role,mode,approval,task,raw,options):
        if not self.can_launch() or str(Path(self.owner.project).resolve())!=anchor:return
        self.inspect(lambda a:worktrees.validate_target(a,tree.path,tree,mode=="workspace-write"),
                     lambda origin,item:self.launch(origin,item,name,role,mode,approval,task,raw,options))

    def launch(self,anchor,tree,name,role,mode,approval,task,raw,options):
        if not self.can_launch() or str(Path(self.owner.project).resolve())!=anchor or any(j.data["cwd"]==tree.path for j in self.active):return
        if task:
            board=self.owner.workflow.board
            current=next((t for t in board["tasks"] if t["id"]==task["id"]),None) if board else None
            if not current or current!=task or current["thread"] or current["status"]=="Done" or any(j.active and j.data["task"]==task["id"] and j.data["origin"]==anchor for j in self.jobs.values()):
                self.say("Task changed or is already assigned. Review again.");return
        data=new_agent(name,role,anchor,tree,mode,approval,task)
        job=AgentJob(data);self.jobs[data["id"]]=job;self.chosen=data["id"]
        if not self.save():
            self.jobs.pop(data["id"]);self.changed();return
        self.changed()
        params={"cwd":tree.path,"sandbox":mode,"approvalPolicy":approval,"approvalsReviewer":"user"}
        if options.get("model"):params["model"]=options["model"]
        def failed(kind):
            job.data["status"]="not-started";self.changed(True)
            self.say("Agent session could not be created or verified. No prompt submitted.")
        def ready(result):
            ident=verify_thread(result,data,[j.data["thread"] for j in self.jobs.values() if j is not job]+[self.owner.thread_id])
            data.update(thread=ident,status="starting",runtime_status="idle")
            job.evidence=ExecutionEvidence(ident)
            if not self.save():
                data["status"]="not-started";self.changed();return
            self.changed()
            generation=self.owner.transport_generation
            def dispatch(baseline):
                if (self.closed or generation!=self.owner.transport_generation or not self.connected()
                        or data["status"]!="starting"):return False
                if job.active_hint or self.owner.session.busy:
                    data["status"]="unverified" if job.active_hint else "not-started";self.changed(True);return False
                if task:
                    board=self.owner.workflow.board
                    current=next((t for t in board["tasks"] if t["id"]==task["id"]),None) if board else None
                    if current!=task or not self.owner.workflow.mutate(lambda b:next(t for t in b["tasks"] if t["id"]==task["id"]).update(status="In progress",agent=data["id"])):
                        data["status"]="not-started";self.changed(True);return False
                # Persist the delivery boundary before calling turn/start. A crash after
                # this write is uncertain, even if the transport never received the prompt.
                data["submission"]="attempted"
                if not self.save():
                    data.update(submission="not-sent",status="not-started")
                    self.restore_launch_task(data);self.changed(True);return False
                job.activity=TurnActivity((tree.path,ident),role,observed=True)
                job.activity.baseline=baseline;job.activity.current=baseline
                job.live=True;job.policy_verified=True;job.launch_pending=True;job.launch_runtime_seen=False;self.changed()
                prompt=f"Role: {role}. Work independently in the selected worktree. Do not modify other worktrees or push/merge branches. Follow local project instructions.\n\n{raw}"
                turn_params={"threadId":ident,"cwd":tree.path,"input":[{"type":"text","text":prompt,"text_elements":[]}],"clientUserMessageId":uuid.uuid4().hex}
                turn_params.update(turn_permissions(mode,approval,tree.path));turn_params["approvalsReviewer"]="user";turn_params.update(options)
                def started(res):
                    turn=res.get("turn") or {}
                    if not turn.get("id") or turn.get("status") not in TERMINAL|{"inProgress"}:raise ValueError("Unverified turn identity")
                    if not job.acknowledge_launch(turn):raise ValueError("Unverified original assignment identity")
                    # Lifecycle events or requests may precede the RPC response.
                    # Use the response to bind the assignment, not the first event.
                    buffered,job.buffer=job.buffer,[]
                    def event_turn(event):
                        p=event.get("params") or {}
                        return (p.get("turn") or {}).get("id") if event.get("method") in ("turn/started","turn/completed") else p.get("turnId") if "id" in event else None
                    foreign=any(event_turn(e) not in (None,turn["id"]) for e in buffered)
                    if terminal_conflict([turn],buffered,fresh=False):
                        data.update(outcome_conflict=True,status="unverified",turn=turn["id"])
                        job.live=False;job.policy_verified=False
                        job.buffer=buffered;self.drain_reconciliation(job,False);self.changed(True)
                        self.say("Conflicting launch outcomes · Recheck before continuing.")
                        return
                    if foreign or any(t!=turn["id"] for t in data.get("pending_turns",[])) or data.get("pending_overflow") or data.get("unbound_activity"):
                        data.update(status="unverified",untracked_turn=True);job.live=False;job.policy_verified=False
                        self.changed(True)
                        for event in buffered:
                            if "id" in event and "method" in event:self.server_request(job,event)
                        return
                    self.turn(job,turn)
                    if turn["status"] in TERMINAL:
                        # A terminal acknowledgment already supersedes matching
                        # pre-response starts; do not resurrect the finished turn.
                        for event in buffered:
                            if "id" in event and "method" in event:self.server_request(job,event)
                    else:
                        # Runtime status transitions were observed on arrival;
                        # replaying them would fabricate a second idle-to-active edge.
                        for event in buffered:
                            if event.get("method")!="thread/status/changed":self.message(event)
                def turn_failed(kind):
                    buffered,job.buffer=job.buffer,[]
                    job.launch_pending=False
                    if job.data["status"]=="starting":
                        if kind=="rpc" and not job.active_hint and not data["turn"]:
                            data.update(status="failed",submission="rejected")
                            self.save();self.restore_launch_task(data)
                        else:data["status"]="unverified"
                        self.changed(True)
                    for event in buffered:
                        if "id" in event and "method" in event:self.server_request(job,event)
                    self.say("Agent start request failed or uncertain. No retry was sent.")
                self.rpc_request(job,"turn/start",turn_params,started,turn_failed)
                return False
            def revalidate():
                baseline=None
                try:
                    worktrees.validate_target(anchor,tree.path,tree,mode=="workspace-write")
                    baseline=snapshot_workspace(tree.path)
                    worktrees.validate_target(anchor,tree.path,tree,mode=="workspace-write")
                    error=None
                except Exception as exc:error=str(exc)[:220]
                def checked():
                    if self.closed or generation!=self.owner.transport_generation or data["status"]!="starting":return False
                    if error:
                        data["status"]="not-started";self.changed(True);self.say("Worktree changed before dispatch: "+error)
                    else:dispatch(baseline)
                    return False
                GLib.idle_add(checked)
            threading.Thread(target=revalidate,daemon=True).start()
        self.rpc_request(job,"thread/start",params,ready,failed)

    def rpc_request(self,job,method,params,done,failed):
        if not self.connected():failed("delivery");return
        try:ident=self.owner.rpc.request(method,params)
        except Exception:failed("delivery");return
        generation=self.owner.transport_generation
        def timeout():
            record=self.pending.pop(ident,None)
            if record:
                health=getattr(self.owner.rpc,"health",None)
                if health:health.timeout(ident)
                failed("timeout")
            return False
        timer=GLib.timeout_add_seconds(90 if method in ("thread/start","turn/start","thread/resume") else 45,timeout)
        self.pending[ident]=(job,done,failed,timer,generation,method)

    def turn(self,job,turn):
        if turn.get("status") in TERMINAL:
            if job.completed(turn):
                if job.file_previews.needs_capture(job.data["thread"],turn):
                    job.activity.checkpoint_details_pending=True
                self.clear_requests(job);job.steering=False;job.live=False;job.items.clear();job.file_previews.clear();job.messages.clear()
                if job.needs_recheck:
                    # Neither an unverified completion nor an older completion
                    # can establish quiescence. Never checkpoint a mixed snapshot.
                    job.policy_verified=False
                    self.changed(True)
                    return
                if job.data.get("activity_incomplete") or job.activity.checkpoint_details_pending:
                    job.data["activity_incomplete"]=True
                    # Only lifecycle evidence was verified. An idle worktree
                    # can be reused without attributing an empty activity log.
                    job.activity.checkpoint_details_pending=True
                    self.changed(True)
                    if job.checkpoint_pending:self.say("Agent stopped · checkpoint incomplete. Use Recheck to retry.")
                    return
                self.finalizing.add(job.data["id"])
                self.changed(True);self.task_checkpoint(job,turn)
                self.final_snapshot(job,turn)
                self.owner.notify_turn("Codex agent "+turn["status"],"Open the Agents inspector to review the result.")
            elif job.evidence.interrupt:
                # Persist the scoped status only, never the buffered payload.
                self.changed(True)
        elif job.started(turn):self.changed(True)

    def final_snapshot(self,job,turn):
        ident=job.data["id"];model=job.activity;workspace=job.data["cwd"]
        def worker():
            try:
                worktrees.validate_target(job.data["origin"],workspace)
                observation=snapshot_workspace(workspace)
            except Exception:observation=None
            def finish():
                if self.closed:return False
                if self.jobs.get(ident) is job and model is job.activity and model.turn_id==turn["id"]:
                    if observation:
                        model.current=observation;model.final_snapshot_done=True;model.changed()
                        self.task_checkpoint(job,turn,refresh=True)
                self.finalizing.discard(ident)
                # Keep only the eight most recent completed activity buffers.
                previous=[j for j in self.jobs.values() if not j.active and j.data["id"] not in self.finalizing]
                for older in previous[:-8]:
                    older.activity=None;older.output="";older.messages.clear()
                self.changed()
                return False
            GLib.idle_add(finish)
        threading.Thread(target=worker,daemon=True).start()

    def task_checkpoint(self,job,turn,refresh=False):
        d=job.data
        wf=self.owner.workflow
        execution=job.execution
        if (not execution.can_checkpoint or not d["task"] or execution.status!=turn.get("status")
                or execution.turn_id!=turn.get("id") or not job.activity
                or job.activity.turn_id!=turn.get("id")):return
        local=wf.board is not None and wf.store.workspace==d["origin"]
        try:
            store=wf.store if local else WorkflowStore(wf.directory,d["origin"])
            board=wf.board if local else store.load()
            task=next((t for t in board["tasks"] if t["id"]==d["task"] and t.get("agent")==d["id"]),None)
            if not task:return
            entry=checkpoint(task,d["cwd"],d["thread"],turn["id"],turn["status"],job.activity)
            entry["workspace"]=d["cwd"]
            def change(value):
                if not refresh:return add_checkpoint(value,entry)
                # Update only the existing exact auto-checkpoint; never recreate a deleted record.
                existing=next((c for c in value["checkpoints"] if (c["task"],c["thread"],c["turn"])==(entry["task"],entry["thread"],entry["turn"])),None)
                if not existing:return False
                if existing["text"]==entry["text"]:return False
                existing["text"]=entry["text"];existing["workspace"]=entry["workspace"];return True
            if not refresh and any((c["task"],c["thread"],c["turn"])==(entry["task"],entry["thread"],entry["turn"])
                                   for c in board["checkpoints"]):return True
            if local:return wf.mutate(change)
            if change(board):store.save(board);return True
        except Exception:self.say("Could not save delegated task checkpoint. Review the agent session.")
        return False

    def message(self,m,*,replayed=False):
        if "id" in m and "method" not in m and m["id"] in self.pending:
            job,done,failed,timer,generation,method=self.pending.pop(m["id"])
            GLib.source_remove(timer)
            if generation==self.owner.transport_generation and not self.closed:
                if method=="thread/items/list" and isinstance(m.get("error"),HistoryOverflow):
                    failed("oversized")
                elif "error" in m:
                    error=m.get("error") or {}
                    message=error.get("message","") if isinstance(error,dict) else ""
                    kind="rpc"
                    if method=="thread/resume":
                        if writer_resume_error(message,job.data["thread"]):kind="writer"
                        elif archived_resume_error(message,job.data["thread"]):kind="archived"
                    failed(kind)
                else:
                    try:done(m.get("result") or {})
                    except Exception:failed("response")
            return True
        p=m.get("params") or {};tid=p.get("threadId")
        if not tid:return False
        job=next((j for j in self.jobs.values() if j.data["thread"]==tid),None)
        if not job or (not job.active and tid==self.owner.thread_id):return False
        method=m.get("method")
        if not valid_live_item(method,p):
            if job.event_scope(p) or job.launch_pending or job.reconciling:
                for disputed in job.file_previews.invalidate(p):
                    if disputed[1]==job.data["turn"]:job.items.pop(disputed[2],None)
                    self.refresh_item_reviews(job,disputed)
                if job.activity and job.activity.turn_id==p.get("turnId"):
                    job.activity.checkpoint_details_pending=True
            return True
        # Request IDs belong to this job and connection. A resolution stays
        # final even if the history lookup currently in flight later fails.
        if method=="serverRequest/resolved":
            rid=p.get("requestId");req=job.requests.get(rid)
            target=req["turn"] if req else job.data["turn"]
            self.owner.resolved_requests.remember({**p,"turnId":target} if req and not p.get("turnId") else p)
            if rid is not None and (not p.get("turnId") or p["turnId"]==target):
                job.reviewed.add(rid)
                if req:self.remove_request(job,rid);self.changed()
                return True
            if not (job.reconciling or job.launch_pending):return True
        if "id" in m and m["id"] in job.reviewed and self.owner.resolved_requests.matches(m["id"],p):return True
        completed=(p.get("turn") or {}).get("id") if method=="turn/completed" else None
        active_notice=method=="thread/status/changed" and (p.get("status") or {}).get("type")=="active"
        active_evidence=execution_identity(m)
        if active_evidence and active_evidence in job.evidence.outcomes:
            if "id" in m:self.server_request(job,m)
            return True
        changed=False
        was_active=job.active
        if method=="thread/status/changed":
            changed=job.observe_runtime((p.get("status") or {}).get("type"))
            if job.data.get("unbound_activity") and not job.reconciling:self.clear_requests(job)
        if was_active and (active_evidence or active_notice):
            job.active_hint=True
            if job.data.get("submission")=="not-sent":
                job.data.update(submission="attempted",untracked_turn=True);changed=True
        # Preserve outstanding identity evidence across a failed Recheck or
        # transport restart, without storing request content or history payloads.
        pending=list(job.data.get("pending_turns",[]))
        if active_evidence and (job.reconciling or not job.live or active_evidence!=job.data["turn"]):
            if not isinstance(active_evidence,str) or not active_evidence or len(active_evidence)>256:
                raise ProtocolError("Invalid active turn identity")
            if active_evidence not in pending:
                if len(pending)>=32:
                    job.data["pending_overflow"]=True;job.data["status"]="unverified";self.save()
                    raise ProtocolError("Unreconciled turn identity limit reached")
                pending.append(active_evidence);changed=True
        if completed and completed in pending:
            pending.remove(completed);changed=True
        # A disconnect can discard the in-memory event buffer before history
        # arrives. Retain only the exact outcome, never the turn's contents.
        if (completed and was_active and (job.reconciling or not job.live)
                and completed in (job.data["turn"],job.data["assignment_turn"])
                and p["turn"].get("status") in TERMINAL):
            evidence={"id":completed,"status":p["turn"]["status"]}
            if terminal_conflict([evidence],[],job.data.get("observed_terminal")):
                job.data["outcome_conflict"]=True
            else:job.data["observed_terminal"]=evidence
            job.evidence.remember(completed,evidence["status"])
            changed=True
        if changed:
            job.data["pending_turns"]=pending;self.save()
        if not replayed and not job.launch_pending and job.event_scope(p):
            key=job.file_previews.observe(method,p,checking=job.reconciling or not job.assignment_verified)
            if key:self.refresh_item_reviews(job,key)
        if (job.reconciling or job.launch_pending) and method:
            if len(job.buffer)>=200:raise ProtocolError("Agent reconciliation buffer full")
            job.buffer.append(m)
            if changed:self.changed()
            return True
        # Late activity after an idle decision must re-lock the workspace. An
        # unexpected turn is not eligible for approval or interruption until verified.
        unexpected=bool(active_evidence and active_evidence!=job.data["turn"])
        if (not was_active and (active_evidence or active_notice)) or unexpected:
            job.data.update(status="unverified",submission="attempted",untracked_turn=True)
            # New execution supersedes the passive read immediately. Its
            # late callback cannot own this job or delay operational Recheck.
            job.checkpoint_read=None
            job.live=False;job.policy_verified=False;job.active_hint=True
            self.clear_requests(job)
            self.changed(True)
            if "id" not in m:return True
        if changed:self.changed()
        if "id" in m and method:self.server_request(job,m);return True
        if not job.active:return True
        if method=="thread/status/changed" and (p.get("status") or {}).get("type")=="active":
            job.active_hint=True
            if job.data.get("submission")=="not-sent":
                job.data["submission"]="attempted";self.save()
        if method in ("turn/started","turn/completed"):
            self.turn(job,p.get("turn") or {});return True
        if not job.event_scope(p):return True
        if job.activity:job.activity.event(method,p)
        if method=="item/agentMessage/delta":job.message_text(p.get("itemId"),p.get("delta"))
        elif method=="thread/tokenUsage/updated":job.usage(p)
        elif method in ("item/started","item/completed"):
            item=p.get("item") or {}
            if item.get("type")=="commandExecution" and item.get("id"):
                if len(job.items)<512 or item["id"] in job.items:job.items[item["id"]]=self.approval_item(item)
            if method=="item/completed" and item.get("type")=="agentMessage":job.message_text(item.get("id"),item.get("text"),True)
        elif method=="error" and not p.get("willRetry"):
            job.data["status"]="unverified";self.changed(True);return True
        self.update_actions()
        return True

    @staticmethod
    def approval_item(item):
        if item.get("type")=="commandExecution":
            return {k:item.get(k) for k in ("command","cwd") if isinstance(item.get(k),str) and len(item[k])<=80000}
        return {}

    def refresh_item_reviews(self,job,key):
        for req in job.requests.values():
            if req["method"] in REVIEWABLE and job.file_previews.key(req["params"])==key:
                req["preview"]=self.request_preview(job,req["method"],req["params"])
                req["token"]=object()
                self.view_request_key=None
        self.update_actions()

    def request_preview(self,job,method,params):
        return job.file_previews.review(method,params,job.items.get(params.get("itemId")))

    def server_request(self,job,m):
        p=m.get("params") or {};ident=m["id"];method=m["method"]
        if self.owner.resolved_requests.matches(ident,p) or ident in job.requests:return
        active=job.assignment_verified and job.event_scope(p)
        # A decision first seen during an unsuccessful check stays in memory
        # only for the original assignment. Never show it until verified.
        d=job.data
        hold=((not job.live or d.get("activity_incomplete")) and job.needs_recheck and job.event_scope(p)
              and d["turn"]==d["assignment_turn"] and d["turn"] not in job.evidence.outcomes
              and not d.get("untracked_turn") and not d.get("outcome_conflict"))
        try:
            if method==PERMISSION_APPROVAL:
                self.owner.resolved_requests.reply_once(self.owner.rpc,ident,p,{"permissions":{},"scope":"turn"})
                return
            if method in REVIEWABLE and (not (active or hold) or d["approval"]=="never"):
                self.owner.resolved_requests.reply_once(self.owner.rpc,ident,p,{"decision":"decline"})
                return
            if not (active or hold) or len(job.requests)>=8 or method not in REVIEWABLE|{QUESTION_METHOD}:
                self.owner.resolved_requests.reply_once(self.owner.rpc,ident,p)
                return
            if method==QUESTION_METHOD:
                try:questions=parse_questions(p)
                except ValueError:
                    self.owner.resolved_requests.reply_once(self.owner.rpc,ident,p)
                    return
                job.requests[ident]={"method":method,"turn":job.data["turn"],"questions":questions,"blocking":p.get("isBlocking",True) is not False}
            else:
                job.requests[ident]={"method":method,"turn":job.data["turn"],"params":p,"item":p.get("itemId"),
                                     "preview":self.request_preview(job,method,p),"token":object()}
            if hold:
                job.requests[ident]["held"]=True
                self.changed()
            else:self.show_decisions(job)
        except Exception:
            if job.active:job.data["status"]="unverified";self.changed(True)

    def show_decisions(self,job):
        self.chosen=job.data["id"];self.view_request_key=None
        self.changed();self.owner.open_agents()
        self.owner.notify_turn("Codex agent needs attention","Open Agents to review the exact request.")

    def request_job(self,ident):
        return next((j for j in self.jobs.values() if ident in j.requests),None)

    def can_answer_questions(self,ident):
        job=self.request_job(ident)
        return bool(job and self.connected() and job.assignment_verified
                    and not job.requests[ident].get("held") and job.requests[ident]["turn"]==job.data["turn"])

    def answer_questions(self,ident,values,skip=False):
        job=self.request_job(ident)
        if not self.can_answer_questions(ident):return
        req=job.requests[ident]
        if req["method"]!=QUESTION_METHOD:return
        try:payload={"answers":{}} if skip else question_response(req["questions"],values)
        except ValueError as e:self.say(str(e));return
        self.respond(job,ident,payload)

    def respond(self,job,ident,payload):
        if not self.can_answer_questions(ident) or self.request_job(ident) is not job:return
        scope={"threadId":job.data["thread"],"turnId":job.requests[ident]["turn"]}
        self.remove_request(job,ident)
        try:self.owner.resolved_requests.reply_once(self.owner.rpc,ident,scope,payload)
        except Exception:job.data["status"]="unverified";self.changed(True);return
        self.changed()

    def decide(self,job,ident,decision,reviewed_preview=None,reviewed_token=None):
        req=job.requests.get(ident)
        if not req or req["method"] not in REVIEWABLE or decision not in ("accept","decline","cancel"):return
        if reviewed_token is not None and reviewed_token is not req["token"]:return
        if decision=="accept" and job.file_previews.blocked(req["params"]):return
        if decision=="accept" and req["method"]==FILE_APPROVAL:
            if reviewed_token is not req["token"] or self.request_preview(job,FILE_APPROVAL,req["params"])!=req["preview"]:return
        if decision=="accept" and (not req["preview"][2] or job.data["approval"]=="never" or (reviewed_preview is not None and reviewed_preview!=req["preview"])):return
        self.respond(job,ident,{"decision":decision})

    def remove_request(self,job,ident):
        job.requests.pop(ident,None)
        widget=self.request_widgets.pop(ident,None)
        if isinstance(widget,QuestionCard):widget.erase()
        self.view_request_key=None

    def clear_requests(self,job):
        for ident in list(job.requests):self.remove_request(job,ident)

    def render_requests(self):
        job=self.selected();key=(job.data["id"],job.data["status"],job.live,job.reconciling,tuple(job.requests)) if job else None
        if self.view_request_key==key:
            for ident in (job.requests if job else {}):
                w=self.request_widgets.get(ident)
                if isinstance(w,QuestionCard):w.changed()
            return
        clear_list(self.request_box);self.view_request_key=key
        if not job:return
        for ident,req in job.requests.items():
            if req.get("held"):continue
            if req["method"]==QUESTION_METHOD:
                card=self.request_widgets.get(ident)
                if not isinstance(card,QuestionCard):
                    card=QuestionCard(self,ident,req["questions"],req["blocking"]);self.request_widgets[ident]=card
                self.request_box.append(card);card.changed()
            else:
                title,preview,allow,warning=req["preview"]
                card=column(3);card.add_css_class("composer")
                card.append(label(title,False,True));card.append(label(warning,True,True))
                content=Gtk.TextView(editable=False,cursor_visible=False,monospace=True,wrap_mode=Gtk.WrapMode.WORD_CHAR)
                content.get_buffer().set_text(preview);s=scrolled(content,False);s.set_min_content_height(80);s.set_max_content_height(160);card.append(s)
                actions=row(3)
                for name,decision in (("Approve once","accept"),("Decline","decline"),("Cancel","cancel")):
                    b=Gtk.Button(label=name)
                    b.set_sensitive(self.can_answer_questions(ident) and (decision!="accept" or allow))
                    b.connect("clicked",lambda _,j=job,i=ident,d=decision,v=req["preview"],t=req["token"]:self.decide(j,i,d,v,t));actions.append(b)
                card.append(actions);self.request_box.append(card)

    def steer_dialog(self,*_):
        job=self.selected()
        if not job or not self.buttons["steer"].get_sensitive():return
        entry=Gtk.Entry(placeholder_text="Guidance for this exact turn",max_length=4000,text=job.steer_draft)
        turn=job.data["turn"]
        def apply():
            text=entry.get_text().strip()
            if not text or not job.assignment_verified or job.data["turn"]!=turn or job.requests or job.steering or not self.connected():return
            job.steer_draft=text;job.steering=True;self.changed()
            def done(result):
                job.steering=False
                if result.get("turnId")!=turn and job.active:job.data["status"]="unverified"
                elif result.get("turnId")==turn:job.steer_draft=""
                self.changed(True)
            def failed(kind):
                job.steering=False
                if kind!="rpc" and job.active:job.data["status"]="unverified"
                self.changed(True);self.say("Steer failed or uncertain. Guidance was not automatically resent.")
            self.rpc_request(job,"turn/steer",{"threadId":job.data["thread"],"expectedTurnId":turn,"clientUserMessageId":uuid.uuid4().hex,"input":[{"type":"text","text":text,"text_elements":[]}]},done,failed)
        self.confirm("Steer "+job.data["name"],"Send guidance to the confirmed running turn only.",apply,"Steer",entry)

    def stop_dialog(self,*_):
        job=self.selected()
        if not job or not self.buttons["stop"].get_sensitive():return
        turn=job.data["turn"]
        def stop():
            if not job.execution.can_stop or job.data["turn"]!=turn or not self.connected():return
            ticket=job.evidence.begin_interrupt(turn,self.owner.transport_generation)
            job.data["status"]="interrupting";self.changed(True)
            def settle(accepted):
                if not job.evidence.finish_interrupt(ticket,self.owner.transport_generation):return
                if (not accepted or ticket.conflict or job.data["turn"]!=turn
                        or not job.live or job.unresolved):
                    if ticket.completion:job.evidence.remember(turn,ticket.completion["status"])
                    job.live=job.policy_verified=False
                    job.data["status"]="unverified"
                    self.say("Interrupt not confirmed · Recheck the agent")
                elif ticket.completion:
                    self.turn(job,ticket.completion)
                elif job.data["status"]=="interrupting":
                    job.data["status"]="running" if job.policy_verified else "unverified"
                self.changed(True)
            self.rpc_request(job,"turn/interrupt",{"threadId":ticket.thread_id,"turnId":turn},
                             lambda _:settle(True),lambda _:settle(False))
        self.confirm("Interrupt "+job.data["name"]+"?","Interrupt only this agent's confirmed turn. Other agents continue.",stop,"Interrupt")

    def drain_reconciliation(self,job,verified):
        # A resolution may have arrived in the same batch; never answer it again.
        buffer,job.buffer=job.buffer,[]
        job.reconciling=False
        restored=False
        if verified and job.assignment_verified:
            for req in job.requests.values():
                if req["turn"]!=job.data["turn"]:continue
                if req.pop("held",False):restored=True
                if req["method"] in REVIEWABLE:
                    req["preview"]=self.request_preview(job,req["method"],req["params"])
                    self.view_request_key=None
                    req["token"]=object()
        for event in unresolved_events(buffer,job.reviewed,resolutions=self.owner.resolved_requests):
            if "id" in event and "method" in event:
                self.server_request(job,event)
            elif verified and event.get("method") not in ("turn/started","turn/completed","thread/status/changed"):self.message(event,replayed=True)
        if restored and job.requests:self.show_decisions(job)
        else:self.changed()

    def recheck(self,*_):
        job=self.selected()
        if not job or not self.buttons["recheck"].get_sensitive():return
        d=job.data
        if job.checkpoint_pending:
            self.retry_checkpoint(job);return
        if not d.get("archived"):
            self.check_job(job);return
        ident,thread,cwd=d["id"],d["thread"],d["cwd"]
        generation=self.owner.transport_generation
        def proceed(restore):
            if (generation!=self.owner.transport_generation or self.selected() is not job
                    or self.jobs.get(ident) is not job or d["thread"]!=thread or d["cwd"]!=cwd
                    or not d.get("archived") or not self.buttons["recheck"].get_sensitive()):return
            self.check_job(job,restore)
        self.confirm("Restore archived agent?",f"{d['name']}\n{cwd}\nConversation {thread}\n\nRestore only this conversation and verify its runtime. No prompt will be sent.",
                     lambda:proceed(True),"Restore and Recheck",recheck_only=lambda:proceed(False))

    def retry_checkpoint(self,job):
        """Passively read an already settled turn. Do not restart or relock it."""
        if not job.checkpoint_pending or job.checkpoint_read or not self.connected():return
        d=job.data
        thread,turn,status,task=d["thread"],d["turn"],d["status"],d["task"]
        ticket=job.checkpoint_read=object()
        generation=self.owner.transport_generation
        self.changed()
        def current():
            if job.checkpoint_read is not ticket:return False
            if (generation==self.owner.transport_generation and self.connected()
                    and self.jobs.get(d["id"]) is job and job.checkpoint_pending
                    and (d["thread"],d["turn"],d["status"],d["task"])==(thread,turn,status,task)):
                return True
            job.checkpoint_read=None
            if self.jobs.get(d["id"]) is job and self.selected() is job:
                self.update_actions()
            return False
        def incomplete(kind):
            if not current():return
            job.checkpoint_read=None
            self.say("Checkpoint still incomplete · retry later or select Open for manual review.")
            self.changed()
        def failed(kind):
            if not current():return
            if kind!="ownership":incomplete(kind);return
            # A different head is a reason to inspect metadata only. Retire
            # the automatic retry only after finding the exact old outcome
            # behind newer work, even when it moved beyond the first page.
            def headers(params,listed,error):
                self.rpc_request(job,"thread/turns/list",dict(params,itemsView="notLoaded"),listed,error)
            def classify(history):
                for index,row in enumerate(history.turns):
                    if row["id"]==turn:
                        return ("superseded" if index>0 and row["status"]==status else "unknown"),None
                return ("scan" if history.cursor else "unknown"),None
            def settled(state,_,history):
                if not current():return
                if state!="superseded":incomplete("history");return
                d["checkpoint_superseded"]=True
                job.checkpoint_read=None
                self.changed(True)
                self.say("Newer work found · select Open to review the original assignment manually.")
            inspect_turn_history(thread,headers,current,classify,settled,lambda:incomplete("changed"),incomplete,self.say)
        def received(result):
            if not current():return
            rows=result.get("data",[])
            if (len(rows)!=1 or result.get("nextCursor") or rows[0]["id"]!=turn
                    or rows[0]["status"]!=status or not complete_activity(rows[0],thread)):
                failed("history");return
            # No fresh Git snapshot: other work may have started since this turn.
            model=TurnActivity((d["cwd"],thread),observed=False)
            model.bind(rows[0],status);model.hydrate_items(rows[0])
            job.activity=model
            d.pop("activity_incomplete",None)
            if not self.task_checkpoint(job,rows[0]):
                d["activity_incomplete"]=True
                failed("workflow");return
            job.checkpoint_read=None
            self.changed(True);self.say("Agent checkpoint recovered from verified activity.")
        request_turn_page(lambda *args:self.rpc_request(job,*args),
                          {"threadId":thread,"itemsView":"full","limit":RECHECK_PAGE_SIZE,"sortDirection":"desc"},
                          current,received,failed,limits=self.owner.history_limits,checkpoint=(turn,status))

    def check_job(self,job,restore=False):
        if job.evidence.interrupt:return
        d=job.data;thread_id=d["thread"];workspace=d["cwd"]
        previously_disputed=d.get("outcome_conflict",False)
        job.writer_blocked=False
        job.reconciling=True;job.buffer=[];d["status"]="unverified"
        job.live=False;job.policy_verified=False;self.changed(True)
        generation=self.owner.transport_generation
        attempts=0
        def current():
            return (job.reconciling and self.connected() and generation==self.owner.transport_generation
                    and self.jobs.get(d["id"]) is job and d["thread"]==thread_id and d["cwd"]==workspace)
        def failed(kind):
            if not current():return
            job.live=False;job.policy_verified=False
            job.writer_blocked=kind=="writer"
            if job.writer_blocked:d.pop("archived",None)
            if kind=="archived":d["archived"]=True
            d["status"]=disconnected_status(d,job.active_hint or bool(job.buffer)) if kind=="rpc" else "unverified"
            if d["status"] in ("not-started","failed"):self.restore_launch_task(d)
            # A failed lookup does not settle an outstanding server request.
            # Keep existing question cards and answers disabled on this connection.
            if not job.active:self.clear_requests(job)
            self.drain_reconciliation(job,False);self.changed(True)
            if job.writer_blocked:
                self.say("Agent session open in another Codex client · close it there, then select Recheck.");return
            if d.get("archived"):
                self.say("Archived agent · choose Restore and Recheck, or Recheck only if already restored.");return
            if d.get("outcome_conflict"):
                self.say("Conflicting agent results · workspace locked. Recheck to verify the runtime. No checkpoint saved.");return
            self.say("Recheck history incomplete · workspace remains locked; inspect the runtime or retry." if kind in ("limit","history") else "Could not establish agent runtime identity. Workspace remains locked if delivery is uncertain; no work replayed.")
        def check():
            nonlocal attempts
            if not current():return
            attempts+=1;round_start=len(job.buffer);epoch=job.runtime_epoch
            def retry():
                if attempts<3:
                    self.say("Agent changed during Recheck · verifying again")
                    check()
                else:failed("conflict")
            def resumed(result):
                if not current():return
                thread=result.get("thread") or {};status=(thread.get("status") or {}).get("type")
                if thread.get("id")!=d["thread"] or not thread.get("cwd") or str(Path(thread["cwd"]).resolve())!=d["cwd"] or status not in ("active","idle","systemError"):
                    failed("response");return
                d.pop("archived",None)
                if status=="active":
                    job.active_hint=True
                    if d.get("submission")=="not-sent":d.update(submission="attempted",untracked_turn=True);self.save()
                resumed_policy=verified_resume_policy(result,d["cwd"])
                def classify(history):
                    # A manual retry can establish idle after a dispute. A
                    # running listing can never erase a recorded completion.
                    if terminal_conflict(history.turns,job.buffer,d.get("observed_terminal"),
                                         withheld=previously_disputed):
                        d["outcome_conflict"]=True
                        self.save()
                        return "retry",None
                    if job.runtime_epoch!=epoch or d.get("pending_overflow"):return "retry",None
                    return reconcile_agent(status,history.turns,history.cursor,job.buffer,round_start,d["turn"],d.get("pending_turns",[]))
                def commit(state,turn,history):
                    if not current():return
                    if not d.get("outcome_conflict") and state=="terminal":
                        d["observed_terminal"]={"id":turn["id"],"status":turn["status"]}
                    job.evidence.history(thread_id,history.turns)
                    d["pending_turns"]=[];job.confirm_runtime(status)
                    # A later clean observation can establish quiescence without
                    # establishing which disputed outcome belongs in a handover.
                    if d.get("outcome_conflict"):
                        if state!="active":state="idle"
                        else:d["untracked_turn"]=True
                    # Even if the original turn finished, a later independent
                    # history entry makes a post-turn workspace snapshot ambiguous.
                    # Never recover an automatic checkpoint from mixed history.
                    if d["assignment_turn"] and any(t["id"]!=d["assignment_turn"] for t in history.turns):
                        d["untracked_turn"]=True
                    if state in ("active","terminal"):
                        if history.details_unavailable or not complete_activity(turn,thread_id):
                            d["activity_incomplete"]=True
                        else:
                            d.pop("activity_incomplete",None)
                            if job.activity and job.activity.turn_id==turn["id"]:
                                job.activity.checkpoint_details_pending=False
                    if state=="active":
                        prior=d["turn"]
                        # New work on an existing thread may have different per-turn
                        # permissions. Confirm the live identity for Stop, not approvals.
                        changed_turn=bool(prior and prior!=turn["id"])
                        if changed_turn:
                            d["turn"]="";d["untracked_turn"]=True;job.activity=None;job.items.clear();job.file_previews.clear();self.clear_requests(job)
                        # A missing launch acknowledgement is not proof of ownership,
                        # even when the current turn is uniquely identifiable. Never
                        # infer assignment provenance from a paginated history.
                        if d["assignment_turn"]!=turn["id"]:d["untracked_turn"]=True
                        job.policy_verified=(not d.get("untracked_turn") and not d.get("activity_incomplete")
                                             and resumed_policy==(d["sandbox"],d["approval"]))
                        job.live=True
                        job.file_previews.reconcile(thread_id,turn)
                        for item in turn.get("items") or []:
                            if isinstance(item,dict) and item.get("id") and item.get("type")=="commandExecution" and len(job.items)<512:
                                job.items[item["id"]]=self.approval_item(item)
                        self.turn(job,turn)
                        if d.get("activity_incomplete"):self.say("Activity incomplete · Stop only. Recheck for controls.")
                        elif not job.policy_verified:self.say("Active identity verified, but original turn or permissions differ. Only interruption is available.")
                    elif state=="terminal":self.turn(job,turn)
                    elif state=="empty" and not job.active_hint:
                        d.update(status="not-started",submission="not-sent")
                        self.restore_launch_task(d);self.changed(True)
                    else:
                        d["status"]="idle-unconfirmed";self.clear_requests(job);self.changed(True)
                    self.drain_reconciliation(job,True)
                    self.owner.update_controls()
                inspect_execution_history(thread_id,lambda *args:self.rpc_request(job,*args),current,
                    classify,commit,retry,failed,self.say,limits=self.owner.history_limits)
            self.rpc_request(job,"thread/resume",{"threadId":thread_id,"excludeTurns":True},resumed,failed)
        def restored(result):
            if not current():return
            thread=result.get("thread") or {}
            if (thread.get("id")!=thread_id or not thread.get("cwd")
                    or str(Path(thread["cwd"]).resolve())!=workspace):
                failed("response");return
            check()
        if restore:self.rpc_request(job,"thread/unarchive",{"threadId":thread_id},restored,failed)
        else:check()

    def open_selected(self,*_):
        job=self.selected()
        if not job or not self.buttons["open"].get_sensitive():return
        if not Path(job.data["cwd"]).is_dir():self.say("The session's worktree no longer exists.");return
        self.owner.open_workspace_path(job.data["cwd"])
        if str(Path(self.owner.project).resolve())==job.data["cwd"]:self.owner.open_thread(job.data["thread"])

    def remove_dialog(self,*_):
        job=self.selected()
        if not job or job.active or job.reconciling or job.data["id"] in self.finalizing:return
        def remove():
            if job.active or job.reconciling or job.data["id"] in self.finalizing:return
            self.jobs.pop(job.data["id"],None)
            if not self.save():self.jobs[job.data["id"]]=job
            self.changed()
        message="The Codex session, branch, worktree and saved checkpoints are retained."
        if job.checkpoint_pending:message+=" Removing this record also discards the pending checkpoint retry."
        self.confirm("Remove agent record?",message,remove,"Remove")

    def preview(self,*_):
        job=self.selected()
        if not job or not job.activity:return
        a=job.activity;d=job.data
        lines=[d["name"],d["cwd"],"Turn: "+d["turn"]+" · "+d["status"],a.activity_summary(),"","Plan"]
        lines.extend(f"[{status}] {step}" for step,status in a.plan)
        if a.plan_truncated:lines.append("[Plan truncated]")
        operations=a.preview_operations()
        lines.extend(["","Operations · failures first, newest first within each group"])
        total=len(a.operations)+a.omitted
        if total>len(operations):lines.append(f"[Showing {len(operations)} of {total} operations · {total-len(operations)} omitted]")
        for op in operations:
            state="failed" if op.failed and op.status=="completed" else op.status
            title=abbreviated(op.title,300)
            if op.details_truncated or op.patches_truncated:title="[Truncated] "+title
            lines.append(f"{op.kind} · {state} · {title}")
        paths=sorted(a.reported_paths(True))
        lines.extend(["","Reported completed file paths"])
        if a.summary_partial:lines.append("[Partial activity · some paths may be missing]")
        if len(paths)>100:lines.append(f"[Showing 100 of {len(paths)} paths · file list truncated]")
        lines.extend(paths[:100])
        if a.diff:
            lines.extend(["","Server-reported turn diff",a.diff[:32000]])
            if a.diff_truncated or len(a.diff)>32000:lines.append("[Turn diff truncated]")
        comparison=format_comparison(compare_snapshots(a.baseline,a.current,set(paths)),d["cwd"])
        lines.extend(["","Workspace comparison (observed, not proof of authorship)",comparison[:24000]])
        if len(comparison)>24000:lines.append("[Workspace comparison truncated]")
        expanded_preview(self.owner,"Agent activity", "\n".join(lines))

    def preview_output(self,*_):
        job=self.selected()
        if job:expanded_preview(self.owner,job.data["name"]+" · response",job.output or "No response received.")

    def disconnected(self):
        for _,_,_,timer,_,_ in self.pending.values():GLib.source_remove(timer)
        self.pending.clear()
        for job in self.jobs.values():
            job.checkpoint_read=None
            if job.active:
                ticket=job.evidence.interrupt
                job.evidence.interrupt=None
                if ticket and ticket.completion:job.evidence.remember(ticket.turn_id,ticket.completion["status"])
                job.data["status"]=disconnected_status(job.data,job.active_hint or bool(job.buffer))
                if job.data["status"] in ("not-started","failed"):self.restore_launch_task(job.data)
                job.live=False;job.policy_verified=False;job.steering=False;job.reconciling=False;job.launch_pending=False;job.buffer=[]
            self.clear_requests(job)
            job.reviewed.clear();job.items.clear();job.file_previews.clear()
        self.changed(True)

    def close(self):
        self.disconnected();self.closed=True
        if self.dialog:self.dialog.close()
