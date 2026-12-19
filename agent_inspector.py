"""Compact native Activity / Plan / Changes views for the inspector drawer."""
import time
import gi
gi.require_version("Gtk","4.0")
gi.require_version("Adw","1")
from gi.repository import Gtk,Adw,GLib

from agent_activity import KINDS,TERMINAL,diff_summary,abbreviated
from agent_snapshot import compare_snapshots,format_comparison
from inspector_views import column,row,label,action,scrolled,text_view,clear_list,apply_diff,expanded_preview

STATUS={
    "inProgress":("Running","process-working-symbolic","agent-running"),
    "running":("Running","process-working-symbolic","agent-running"),
    "preparing":("Preparing","document-open-recent-symbolic","agent-running"),
    "interrupting":("Interrupting","process-stop-symbolic","agent-warning"),
    "starting":("Starting","process-working-symbolic","agent-running"),
    "completed":("Completed","emblem-ok-symbolic","agent-ok"),
    "failed":("Failed","dialog-error-symbolic","agent-error"),
    "declined":("Declined","process-stop-symbolic","agent-error"),
    "interrupted":("Interrupted","process-stop-symbolic","agent-muted"),
    "uncertain":("Unverified","dialog-warning-symbolic","agent-warning"),
    "pending":("Pending","appointment-soon-symbolic","agent-muted"),
    "unknown":("Unknown","dialog-question-symbolic","agent-muted"),
}

def duration_text(seconds):
    if seconds is None:return ""
    seconds=max(0,int(seconds))
    mins,sec=divmod(seconds,60);hours,mins=divmod(mins,60)
    return (f"{hours}:{mins:02}:{sec:02}" if hours else f"{mins}:{sec:02}")

def status_icon(widget,state):
    title,icon,css=STATUS.get(state,(str(state),"dialog-information-symbolic","agent-muted"))
    widget.set_from_icon_name(icon)
    for kind in ("agent-running","agent-ok","agent-error","agent-warning","agent-muted"):widget.remove_css_class(kind)
    widget.add_css_class(css);widget.set_tooltip_text(title)
    return title

def line_label(text="",dim=False):
    w=label(text,dim=dim);w.set_ellipsize(3);w.set_hexpand(True);w.set_max_width_chars(45);return w

def bounded_scroll(view,height=160):
    s=Gtk.ScrolledWindow(min_content_height=65,max_content_height=height,propagate_natural_height=True)
    s.set_policy(Gtk.PolicyType.AUTOMATIC,Gtk.PolicyType.AUTOMATIC);s.set_child(view);return s

class OperationRow:
    def __init__(self,inspector,operation):
        self.inspector=inspector
        self.operation=operation
        self.widget=Gtk.Expander()
        self.widget.set_hexpand(True)
        head=row(7)
        self.icon=Gtk.Image();head.append(self.icon)
        self.title=line_label();head.append(self.title)
        self.meta=label("",dim=True);self.meta.set_ellipsize(3);head.append(self.meta)
        self.widget.set_label_widget(head)
        self.detail_box=None;self.text=""
        self.widget.connect("notify::expanded",self.expanded)
        self.update(operation)

    def expanded(self,*_):
        if self.widget.get_expanded() and self.detail_box is None:
            self.detail_box=column(4)
            self.detail_box.set_margin_start(12);self.detail_box.set_margin_bottom(5)
            tools=row(4)
            spacer=Gtk.Box(hexpand=True);tools.append(spacer)
            tools.append(action("edit-copy-symbolic","Copy operation details",lambda *_:self.inspector.owner.get_clipboard().set(self.text)))
            tools.append(action("view-fullscreen-symbolic","Open larger operation details",lambda *_:expanded_preview(self.inspector.owner,"Agent operation",self.text)))
            if self.operation.kind=="fileChange":
                view=Gtk.Button(label="Review patches");view.add_css_class("flat")
                view.connect("clicked",lambda *_:self.inspector.show_patch(self.operation.ident));tools.append(view)
            self.detail_box.append(tools)
            self.view=text_view();self.view.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
            self.detail_box.append(bounded_scroll(self.view,220))
            self.widget.set_child(self.detail_box)
        self.refresh_detail()

    def details(self,op):
        parts=[KINDS.get(op.kind,op.kind)+" · "+STATUS.get(op.status,(op.status,))[0]]
        if op.details_truncated:parts.append("[Operation details truncated]")
        if op.command:parts.extend(("Command:",op.command))
        if op.cwd:parts.append("Working directory: "+op.cwd)
        if op.name:parts.append(op.name)
        if op.exit_code is not None:parts.append("Exit code: "+str(op.exit_code))
        elif op.kind=="commandExecution" and op.status in TERMINAL:parts.append("Exit code: not reported")
        elapsed=op.duration()
        if elapsed is not None:parts.append("Duration: "+f"{elapsed:.2f} s"+(" (observed)" if op.duration_ms is None and op.completed_ms is None else ""))
        if op.progress:parts.extend(("Progress:",op.progress))
        if op.patches:
            parts.append("Reported paths:")
            parts.extend(f"  {p.kind}: {p.path}"+(" → "+p.move_path if p.move_path else "") for p in op.patches)
        if op.patches_truncated:parts.append("Some patch data was truncated.")
        if op.kind=="commandExecution":
            parts.append("Output (stdout / stderr):")
            parts.append(("[Earlier output truncated]\n" if op.output_truncated else "")+(op.output or "(No output reported)"))
        return "\n".join(parts)

    def refresh_detail(self):
        if self.detail_box is None or not self.widget.get_expanded():return
        text=self.details(self.operation)
        if text!=self.text:
            self.text=text;self.view.get_buffer().set_text(text)

    def update(self,operation):
        self.operation=operation
        visually_failed=operation.kind=="commandExecution" and operation.exit_code not in (None,0)
        state=status_icon(self.icon,"failed" if visually_failed else operation.status)
        title=operation.title.replace("\n"," ↵ ")
        if operation.details_truncated or operation.patches_truncated:title="Truncated · "+title
        self.title.set_text(abbreviated(title,160));self.title.set_tooltip_text(abbreviated(title,1800))
        elapsed=duration_text(operation.duration())
        if operation.kind=="commandExecution" and operation.exit_code is not None:
            meta=f"exit {operation.exit_code}"
        else:meta=state
        if elapsed:meta+=" · "+elapsed
        self.meta.set_text(meta);self.meta.set_tooltip_text(state)
        self.refresh_detail()

class AgentInspector(Gtk.Box):
    def __init__(self,owner):
        super().__init__(orientation=Gtk.Orientation.VERTICAL,spacing=8)
        self.owner=owner
        self.model=None;self.rows={};self.revision=-1;self.last_second=-1
        self.plan_signature=None;self.patch_choices=[];self.patch_key=None;self.patch_text=""
        self.comparison_text="";self.diff_signature=None;self.updating_patches=False
        top=row(7)
        self.phase_icon=Gtk.Image.new_from_icon_name("dialog-information-symbolic");top.append(self.phase_icon)
        self.phase_label=line_label("No active turn");top.append(self.phase_label)
        self.elapsed_label=label("",dim=True);top.append(self.elapsed_label);self.append(top)
        self.objective=label("",wrap=True);self.objective.set_lines(2);self.objective.set_ellipsize(3)
        self.objective.set_visible(False);self.append(self.objective)
        self.summary=line_label("",True);self.append(self.summary)
        self.stack=Gtk.Stack(vexpand=True)
        self.stack.set_hhomogeneous(False);self.stack.set_vhomogeneous(False)
        nav=Gtk.StackSwitcher(stack=self.stack);nav.add_css_class("agent-subtabs");nav.set_halign(Gtk.Align.CENTER)
        self.append(nav);self.append(self.stack)

        timeline=column(5)
        self.timeline_empty=label("Operations appear as Codex works.",dim=True,wrap=True)
        timeline.append(self.timeline_empty)
        self.operations_box=column(4)
        timeline.append(scrolled(self.operations_box))
        self.diagnostic_view=text_view();self.diagnostic_view.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        diagnostics=Gtk.Expander(label="Diagnostics")
        diagnostics.set_child(bounded_scroll(self.diagnostic_view,150));timeline.append(diagnostics)
        self.stack.add_titled(timeline,"timeline","Timeline")

        plan=column(8)
        self.plan_caption=label("No plan reported for this turn.",dim=True,wrap=True);plan.append(self.plan_caption)
        self.plan_progress=Gtk.ProgressBar(show_text=False);self.plan_progress.set_visible(False);plan.append(self.plan_progress)
        self.plan_explanation=label("",dim=True,wrap=True);self.plan_explanation.set_visible(False);plan.append(self.plan_explanation)
        self.plan_rows=column(8);plan.append(scrolled(self.plan_rows))
        self.stack.add_titled(plan,"plan","Plan")

        changes=column(6)
        # Keep observation and agent patches distinct by labeling the source.
        self.change_summary=label("No turn diff reported.",dim=True,wrap=True);changes.append(self.change_summary)
        observation=Gtk.Expander(label="Workspace comparison")
        self.observation=observation
        obs=column(4);tools=row(4)
        self.observation_time=line_label("",True);tools.append(self.observation_time)
        self.refresh_snapshot=action("view-refresh-symbolic","Refresh read-only workspace comparison",lambda *_:self.owner.request_activity_snapshot(force=True))
        tools.append(self.refresh_snapshot);obs.append(tools)
        self.observation_view=text_view();self.observation_view.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        obs.append(bounded_scroll(self.observation_view,230));observation.set_child(obs);changes.append(observation)

        controls=row(4)
        self.patch_dropdown=Gtk.DropDown.new_from_strings(["No reported patches"])
        self.patch_dropdown.set_hexpand(True)
        factory=Gtk.SignalListItemFactory()
        def setup(_,item):
            text=line_label();text.set_max_width_chars(24);item.set_child(text)
        def bind(_,item):
            text=item.get_item().get_string();item.get_child().set_text(text);item.get_child().set_tooltip_text(text)
        factory.connect("setup",setup);factory.connect("bind",bind)
        self.patch_dropdown.set_factory(factory)
        self.patch_dropdown.set_enable_search(True)
        self.patch_dropdown.connect("notify::selected",self.patch_selected)
        controls.append(self.patch_dropdown)
        self.copy_patch=action("edit-copy-symbolic","Copy selected reported patch",lambda *_:self.owner.get_clipboard().set(self.patch_text))
        self.expand_patch=action("view-fullscreen-symbolic","Open selected patch in a larger viewer",lambda *_:expanded_preview(self.owner,"Agent-reported patch",self.patch_text,True))
        controls.append(self.copy_patch);controls.append(self.expand_patch);changes.append(controls)
        self.patch_provenance=label("",dim=True,wrap=True);changes.append(self.patch_provenance)
        self.diff_view=text_view();diff_sc=scrolled(self.diff_view);diff_sc.add_css_class("wb-mono-frame");changes.append(diff_sc)
        self.stack.add_titled(changes,"changes","Changes")
        self.stack.set_visible_child_name("timeline")
        self.stack.connect("notify::visible-child-name",lambda *_:self.render(force=True))
        self.timer=GLib.timeout_add(250,self.tick)
        self.render(force=True)

    def close(self):
        if self.timer:GLib.source_remove(self.timer);self.timer=0

    def set_model(self,model):
        if model is self.model:return
        self.model=model;self.revision=-1;self.plan_signature=None;self.diff_signature=None
        self.patch_choices=[];self.patch_key=None;self.patch_text="";self.comparison_text=""
        self.rows.clear();clear_list(self.operations_box);clear_list(self.plan_rows)
        self.updating_patches=True
        self.patch_dropdown.set_model(Gtk.StringList.new(["No reported patches"]))
        self.updating_patches=False
        self.render(force=True)

    def tick(self):
        self.render()
        return True

    def render(self,force=False):
        model=self.model
        rev=model.revision if model else -1
        second=int(time.monotonic())
        if not force and rev==self.revision and second==self.last_second:return
        dirty=force or rev!=self.revision
        self.last_second=second;self.revision=rev
        if not model:
            status_icon(self.phase_icon,"unknown")
            self.phase_label.set_text("No turn observed");self.elapsed_label.set_text("")
            self.objective.set_visible(False);self.summary.set_text("Start or resume a conversation.")
            self.timeline_empty.set_visible(True)
        else:
            phase=model.phase
            if model.turn_id and model.turn_id==self.owner.turn_id and self.owner.session.phase in ("running","interrupting","uncertain"):
                phase=self.owner.session.phase
            pending=len(getattr(self.owner,"approvals",{}))
            questions=getattr(self.owner,"questions",{})
            blocking=sum(bool(q["blocking"]) for q in questions.values())
            state=status_icon(self.phase_icon,phase)
            if pending and phase in ("running","uncertain"):
                state=f"Awaiting approval · {pending}" if phase=="running" else state+f" · {pending} approval(s)"
            if questions and phase in ("running","uncertain"):
                state=(f"Awaiting answers · {blocking}" if phase=="running" and blocking else state+f" · {len(questions)} question request(s)")
                if pending and blocking:state+=f" · {pending} approval(s)"
            self.phase_label.set_text(state)
            self.elapsed_label.set_text(duration_text(model.elapsed()))
            self.objective.set_text(model.objective);self.objective.set_tooltip_text(model.objective);self.objective.set_visible(bool(model.objective))
            summary=model.activity_summary()
            self.summary.set_text(summary);self.summary.set_tooltip_text(summary)
            self.timeline_empty.set_visible(not model.operations)
        if self.stack.get_visible_child_name()=="timeline" and model:
            self.sync_rows(model)
        elif not model:self.rows.clear();clear_list(self.operations_box)
        if dirty:self.render_plan(model)
        if dirty:self.render_changes(model)

    def sync_rows(self,model):
        for ident in list(self.rows):
            if ident not in model.operations:
                self.operations_box.remove(self.rows.pop(ident).widget)
        # Newest operations first; preserve expanded rows during streamed updates.
        for ident,op in model.operations.items():
            existing=self.rows.get(ident)
            if existing:existing.update(op)
            else:
                existing=OperationRow(self,op);self.rows[ident]=existing;self.operations_box.prepend(existing.widget)

    def render_plan(self,model):
        signature=(tuple(model.plan),model.plan_explanation,model.plan_text,model.plan_truncated) if model else None
        if signature==self.plan_signature and model:return
        self.plan_signature=signature;clear_list(self.plan_rows)
        plan=model.plan if model else []
        self.plan_progress.set_visible(bool(plan))
        explanation=model.plan_explanation if model else ""
        self.plan_explanation.set_text(explanation);self.plan_explanation.set_visible(bool(explanation))
        if plan:
            done=sum(status=="completed" for _,status in plan)
            self.plan_caption.set_text(f"{done} of {len(plan)} reported steps complete"+(" · truncated" if model.plan_truncated else ""))
            self.plan_progress.set_fraction(done/len(plan))
            for step,status in plan:
                item=row(8);image=Gtk.Image();status_icon(image,status);image.set_valign(Gtk.Align.START);item.append(image)
                text=label(step,wrap=True);text.set_hexpand(True);text.set_tooltip_text(STATUS.get(status,(status,))[0]);item.append(text)
                self.plan_rows.append(item)
        elif model and model.plan_text:
            self.plan_caption.set_text("Agent-reported plan text"+(" · truncated" if model.plan_truncated else ""))
            self.plan_rows.append(label(model.plan_text,wrap=True))
        else:self.plan_caption.set_text("No structured plan reported for this turn.")

    def choices(self,model):
        entries=[]
        if not model:return entries
        if model.diff is not None:
            entries.append((("aggregate",),"Turn diff",model.diff,model.diff_truncated,
                "Latest aggregated patch from Codex. Reported diff, not independently verified authorship."))
        for op in reversed(list(model.operations.values())):
            if op.kind!="fileChange":continue
            for index,patch in enumerate(op.patches):
                status=STATUS.get(op.status,(op.status,))[0]
                name=f"{status} · {patch.path}"
                provenance=f"Agent file-change item · {status} · {patch.kind}"
                if patch.move_path:provenance+=" → "+patch.move_path
                if op.status!="completed":provenance+=" · proposed or unsuccessful; not confirmed applied"
                entries.append(((op.ident,index,patch.path),name,patch.diff,patch.truncated,provenance))
        return entries

    def render_changes(self,model):
        if model and model.diff is not None:
            files,added,removed=diff_summary(model.diff)
            summary=f"Reported net diff · {len(files)} file(s) · +{added} −{removed}"
            if model.diff_truncated:summary+=" · truncated"
        elif model and model.reported_paths():
            summary=f"{len(model.reported_paths())} reported path(s) · aggregate diff not reported"
        else:summary="No turn diff reported."
        if model and model.summary_partial:summary="Partial activity · "+summary
        if model and any(op.patches_truncated for op in model.operations.values()):
            summary+=" · patch details truncated"
        self.change_summary.set_text(summary)
        self.refresh_snapshot.set_sensitive(bool(model and not model.snapshot_busy and model.phase!="preparing"))
        if model:
            comparison=compare_snapshots(model.baseline,model.current,model.reported_paths(completed_only=True))
            content=format_comparison(comparison,model.context[0])
            if comparison.comparable:
                self.observation.set_label(f"Workspace comparison · {len(comparison.changed)+len(comparison.unattributed)} changed")
            else:self.observation.set_label("Workspace comparison")
            self.observation_time.set_text("Checking…" if model.snapshot_busy else
                ("Observed "+time.strftime("%H:%M:%S",time.localtime(model.current.captured)) if model.current else "No observation"))
        else:
            content="Start a turn to capture a pre-turn baseline."
            self.observation.set_label("Workspace comparison");self.observation_time.set_text("")
        if content!=self.comparison_text:
            self.comparison_text=content;self.observation_view.get_buffer().set_text(content)
        entries=self.choices(model)
        previous=[(x[0],x[1]) for x in self.patch_choices]
        self.patch_choices=entries
        if previous!=[(x[0],x[1]) for x in entries] or self.patch_dropdown.get_model().get_n_items()!=(len(entries) or 1):
            self.updating_patches=True
            self.patch_dropdown.set_model(Gtk.StringList.new([x[1] for x in entries] or ["No reported patches"]))
            index=next((i for i,x in enumerate(entries) if x[0]==self.patch_key),0)
            self.patch_dropdown.set_selected(index);self.updating_patches=False
        self.patch_dropdown.set_sensitive(bool(entries))
        if self.stack.get_visible_child_name()=="changes":self.patch_selected()
        elif not entries:
            self.patch_key=None;self.patch_text="";self.diff_signature=None
            self.copy_patch.set_sensitive(False);self.expand_patch.set_sensitive(False)

    def patch_selected(self,*_):
        if self.updating_patches:return
        index=self.patch_dropdown.get_selected()
        if index<len(self.patch_choices):
            key,name,text,cut,source=self.patch_choices[index]
            self.patch_key=key
            shown=text or "(No textual patch reported)"
            if cut:shown+="\n\n[Patch preview truncated]"
            provenance=source+(" · truncated" if cut else "")
            self.patch_text=shown if text else ""
            self.patch_provenance.set_text(provenance)
            self.copy_patch.set_sensitive(bool(text));self.expand_patch.set_sensitive(bool(text))
            signature=(key,shown)
        else:
            self.patch_key=None;self.patch_text=""
            self.patch_provenance.set_text("Agent patches will appear when reported.")
            self.copy_patch.set_sensitive(False);self.expand_patch.set_sensitive(False)
            shown="No reported diff.";signature=(None,shown)
        if signature!=self.diff_signature:
            self.diff_signature=signature;apply_diff(self.diff_view,shown)

    def show_patch(self,ident):
        self.stack.set_visible_child_name("changes")
        self.render(force=True)
        for i,entry in enumerate(self.patch_choices):
            if entry[0][0]==ident:
                self.patch_dropdown.set_selected(i);break
