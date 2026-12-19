"""Compact local task, native review and checkpoint controls for the inspector."""
import copy
import event_trace
import threading
from pathlib import Path

from gi.repository import Adw, Gtk, GLib
from inspector_views import column, row, label, action, scrolled, clear_list, expanded_preview
from agent_activity import TurnActivity
from execution_evidence import complete_activity
from supervision import Capture
from workflow_model import (WorkflowStore, STATES, TERMINAL, record, active_task, link_task, valid_guard,
                            review_target, report_text, checkpoint, add_checkpoint, refresh_checkpoint,
                            transfer_replacement_task, pending_tasks, retire_pending)


class WorkflowPanel(Gtk.Box):
    def __init__(self, owner, directory):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.owner = owner
        self.directory = directory
        self.store = None
        self.board = None
        self.error = ""
        self.blocking = False
        self.closed = False
        self.capture = {}
        self.launch_review_id = None
        self.dialog = None
        self.selected = {}
        self.stack = Gtk.Stack(vexpand=True)
        switch = Gtk.StackSwitcher(stack=self.stack, halign=Gtk.Align.CENTER)
        switch.add_css_class("agent-subtabs")
        self.append(switch)
        self.pages = {}
        for key, title in (("tasks", "Tasks"), ("reviews", "Reviews"), ("checkpoints", "Handovers")):
            page = column()
            bar = row(2)
            hint = label("", True)
            hint.set_hexpand(True)
            bar.append(hint)
            buttons = {}
            for name, icon, tip, handler in self.tools(key):
                buttons[name] = action(icon, tip, handler)
                bar.append(buttons[name])
            page.append(bar)
            listing = Gtk.ListBox(selection_mode=Gtk.SelectionMode.SINGLE)
            listing.add_css_class("boxed-list")
            listing.connect("row-selected", self.select, key)
            page.append(scrolled(listing))
            detail = label("", True, True)
            detail.set_selectable(True)
            page.append(detail)
            self.stack.add_titled(page, key, title)
            self.pages[key] = (listing, hint, detail, buttons)
        self.append(self.stack)
        self.status = label("Select a workspace.", True, True)
        self.append(self.status)
        self.context_changed()

    def tools(self, key):
        if key == "tasks":
            return (
                ("add", "list-add-symbolic", "New task", lambda *_: self.edit_task()),
                ("edit", "document-edit-symbolic", "Edit task and status", lambda *_: self.edit_task(self.item("tasks"))),
                ("link", "insert-link-symbolic", "Link selected task to current session", lambda *_: self.link()),
                ("unlink", "edit-clear-symbolic", "Unlink task", lambda *_: self.unlink()),
                ("open", "go-jump-symbolic", "Open linked conversation", lambda *_: self.open_record("tasks")),
                ("delete", "user-trash-symbolic", "Delete task", lambda *_: self.delete("tasks")),
            )
        if key == "reviews":
            return (
                ("add", "list-add-symbolic", "Start native read-only code review", lambda *_: self.review_dialog()),
                ("open", "go-jump-symbolic", "Open review conversation", lambda *_: self.open_record("reviews")),
                ("preview", "document-preview-symbolic", "View and copy review report", lambda *_: self.preview("reviews")),
                ("delete", "user-trash-symbolic", "Remove local review record", lambda *_: self.delete("reviews")),
            )
        return (
            ("add", "document-save-symbolic", "Create checkpoint for selected task", lambda *_: self.manual_checkpoint()),
            ("preview", "document-preview-symbolic", "Preview and copy checkpoint", lambda *_: self.preview("checkpoints")),
            ("handover", "go-next-symbolic", "Prepare draft in fresh read-only session", lambda *_: self.handover()),
            ("delete", "user-trash-symbolic", "Delete checkpoint", lambda *_: self.delete("checkpoints")),
        )

    def context_changed(self):
        if self.closed:
            return
        workspace = str(Path(self.owner.project).resolve()) if self.owner.workspace_selected else None
        if workspace != (self.store.workspace if self.store else None):
            self.board = None
            self.store = WorkflowStore(self.directory, workspace) if workspace else None
            self.selected.clear()
            self.capture.clear()
            self.launch_review_id = None
            self.error = ""
            if self.store:
                try:
                    self.board = self.store.load()
                except Exception:
                    self.error = "Cannot read local workflow records. Existing data was preserved."
        self.render()

    def idle(self):
        return bool(self.board is not None and not self.closed and not self.owner.busy
                    and not self.owner.git_inspector.operation)

    def connected(self):
        return self.idle() and self.owner.ready and self.owner.rpc is not None

    def message(self, text):
        self.status.set_text(text)
        self.owner.set_status(text)

    def mutate(self, fn):
        if self.board is None or self.closed:
            return False
        candidate = copy.deepcopy(self.board)
        try:
            if fn(candidate) is False:
                return False
            self.store.save(candidate)
        except Exception as exc:
            self.message("Workflow not saved: " + str(exc)[:200])
            return False
        self.board = candidate
        self.render()
        return True

    def replace_session_task(self,source,destination):
        if self.board is None:return not self.error
        try:
            candidate=copy.deepcopy(self.board)
            if not transfer_replacement_task(candidate,source,destination):return True
        except ValueError as exc:
            self.message(str(exc));return False
        return self.mutate(lambda board:transfer_replacement_task(board,source,destination))

    def item(self, key):
        if self.board is None:
            return None
        return next((r for r in self.board[key] if r["id"] == self.selected.get(key)), None)

    def select(self, _, selected, key):
        if getattr(self, "rendering", False):
            return
        self.selected[key] = selected.ident if selected else None
        self.update_actions()

    def render(self):
        self.rendering = True
        try:
            for key, (listing, hint, detail, buttons) in self.pages.items():
                clear_list(listing)
                values = self.board[key] if self.board else []
                hint.set_text(str(len(values)) + {"tasks": " tasks", "reviews": " reviews", "checkpoints": " checkpoints"}[key])
                choose = None
                for item in values:
                    itemrow = Gtk.ListBoxRow()
                    itemrow.ident = item["id"]
                    body = column(2)
                    body.set_margin_top(5); body.set_margin_bottom(5)
                    body.set_margin_start(7); body.set_margin_end(7)
                    title = label(item["title"])
                    title.set_ellipsize(3)
                    body.append(title)
                    thread = item.get("thread")
                    if key == "tasks":
                        subtitle = item["status"] + (" · current session" if thread and thread == self.owner.thread_id else " · linked" if thread else " · delegated" if item.get("agent") else "")
                        if (item.get("pending") or {}).get("outcome"):
                            subtitle+=" · checkpoint incomplete"
                    elif key == "reviews":
                        subtitle = item["status"].capitalize() + (" · report" if item["report"] else "")
                    else:
                        subtitle = item["created"][:16].replace("T", " ") + " UTC"
                    body.append(label(subtitle, True))
                    itemrow.set_child(body)
                    listing.append(itemrow)
                    if item["id"] == self.selected.get(key):
                        choose = itemrow
                if not choose and values:
                    choose = listing.get_row_at_index(0)
                listing.select_row(choose)
                self.selected[key] = choose.ident if choose else None
        finally:
            self.rendering = False
        self.status.set_text(self.error or ("Linked in-progress tasks checkpoint after each completed turn." if self.board is not None else "Select a workspace."))
        self.update_actions()

    def update_actions(self):
        if not getattr(self, "pages", None):
            return
        idle, connected = self.idle(), self.connected()
        for key, (_, _, detail, buttons) in self.pages.items():
            item = self.item(key)
            if item and key == "tasks":
                summary = item["notes"][:240] or "No task notes."
                if item["thread"]:
                    summary += "\nSession: " + item["thread"][:14]
            elif item and key == "reviews":
                summary = "Native review · " + item["status"]
                if not item["report"]:
                    summary += "\nNo explicit review report received."
            elif item:
                summary = "Checkpoint only. Preview before preparing a handover; nothing is sent automatically."
            else:
                summary = {"tasks": "Add a task, then link it to a conversation.", "reviews": "Review uncommitted changes, a branch, a commit or custom instructions.", "checkpoints": "Checkpoints from linked tasks or a manual snapshot appear here."}[key]
            detail.set_text(summary)
            for name, button in buttons.items():
                enabled = idle and bool(item)
                if name == "add":
                    enabled = idle if key == "tasks" else connected if key == "reviews" else idle and bool(self.item("tasks"))
                elif name in ("open", "handover"):
                    enabled = connected and bool(item and (name == "handover" or item["thread"]))
                elif name == "link":
                    enabled = idle and bool(item and self.owner.thread_id)
                elif name == "unlink":
                    enabled = idle and bool(item and item["thread"])
                elif name == "preview":
                    enabled = bool(item and (key == "checkpoints" or item["report"]))
                button.set_sensitive(enabled)

    def ask(self, title, body, extra, callback, affirmative="Apply"):
        if self.dialog is not None:
            return
        context = self.owner.draft_key()
        dialog = Adw.MessageDialog(transient_for=self.owner, heading=title, body=body)
        if extra is not None:
            dialog.set_extra_child(extra)
        dialog.add_response("cancel", "Cancel")
        dialog.add_response("apply", affirmative)
        dialog.set_default_response("cancel")
        dialog.set_close_response("cancel")
        self.dialog = dialog
        def answer(_, response):
            self.dialog = None
            if response == "apply" and self.idle() and context == self.owner.draft_key():
                callback()
        dialog.connect("response", answer)
        dialog.present()

    def edit_task(self, existing=None):
        if not self.idle():
            return
        fields = column()
        title = Gtk.Entry(max_length=150, placeholder_text="Task title")
        notes = Gtk.TextView(wrap_mode=Gtk.WrapMode.WORD_CHAR)
        notes.set_size_request(-1, 100)
        notes.get_buffer().set_text(existing["notes"] if existing else "")
        title.set_text(existing["title"] if existing else "")
        status = Gtk.DropDown.new_from_strings(STATES)
        status.set_selected(STATES.index(existing["status"]) if existing else 0)
        fields.append(title); fields.append(label("Notes", True)); fields.append(scrolled(notes, False)); fields.append(status)
        def apply():
            buf = notes.get_buffer()
            name = title.get_text().strip()
            text = buf.get_text(buf.get_start_iter(), buf.get_end_iter(), False).strip()
            if not name or len(text) > 4000:
                self.message("Task title is required; notes limited to 4000 characters.")
                return
            def change(board):
                if existing:
                    target = next(t for t in board["tasks"] if t["id"] == existing["id"])
                    target.update(title=name, notes=text, status=STATES[status.get_selected()])
                else:
                    target = record(title=name, notes=text, status=STATES[status.get_selected()], thread="")
                    board["tasks"].insert(0, target)
                self.selected["tasks"] = target["id"]
            self.mutate(change)
        self.ask("Edit task" if existing else "New task", "Local to this workspace.", fields, apply, "Save")

    def link(self):
        item = self.item("tasks")
        thread = self.owner.thread_id
        if not self.idle() or not item or not thread:
            return
        self.ask("Link task?", "Link this task to the current conversation and mark it In progress. Each completed turn will create a checkpoint.", None,
                 lambda: self.mutate(lambda b: link_task(b, item["id"], thread)), "Link")

    def unlink(self):
        item = self.item("tasks")
        if item and self.idle():
            self.ask("Unlink task?", "The task and existing checkpoints will remain.", None,
                     lambda: self.mutate(lambda b: next(t for t in b["tasks"] if t["id"] == item["id"]).update(thread="")), "Unlink")

    def delete(self, key):
        item = self.item(key)
        if item and self.idle():
            self.ask("Remove local record?", "This does not delete any Codex session, files or Git history.", None,
                     lambda: self.mutate(lambda b: b[key].remove(next(t for t in b[key] if t["id"] == item["id"]))), "Remove")

    def open_record(self, key):
        item = self.item(key)
        if self.connected() and item and item["thread"] and item["thread"] != self.owner.thread_id:
            self.owner.open_thread(item["thread"])

    def preview(self, key):
        item = self.item(key)
        if item:
            expanded_preview(self.owner, item["title"], item.get("report") or item.get("text") or "No report.")

    def manual_checkpoint(self):
        task = self.item("tasks")
        if not task or not self.idle():
            return
        model = self.owner.agent_activity
        matching = bool(model and model.phase in TERMINAL and task["thread"] == self.owner.thread_id
                        and model.context == (self.store.workspace, task["thread"]))
        entry = checkpoint(task, self.store.workspace, task["thread"], model.turn_id if matching else "",
                           model.phase if matching else "manual", model if matching else None)
        if not self.mutate(lambda b: add_checkpoint(b, entry)):
            self.message("Checkpoint already exists for this turn, or could not be saved.")
        else:
            self.selected["checkpoints"] = entry["id"]
            self.render()

    def handover(self):
        item = self.item("checkpoints")
        if not item or not self.connected():
            return
        destination=item.get("workspace",self.store.workspace)
        def prepare():
            if destination!=self.store.workspace:
                if not Path(destination).is_dir():
                    self.message("The checkpoint's worktree no longer exists.");return
                self.owner.open_workspace_path(destination)
                if str(Path(self.owner.project).resolve())!=str(Path(destination).resolve()):return
            self.owner.open_workflow_session(draft=item["text"])
        self.ask("Prepare handover?", "Create a fresh read-only conversation containing an editable draft in "+destination+". The source session, task link and draft remain unchanged. Nothing will be sent until you press Send.", None,
                 prepare, "Prepare")

    def review_dialog(self):
        if not self.connected():
            return
        kinds = ("uncommittedChanges", "baseBranch", "commit", "custom")
        fields = column()
        kind = Gtk.DropDown.new_from_strings(("Uncommitted changes", "Against local branch", "Specific commit", "Custom review"))
        value = Gtk.Entry(max_length=4000, placeholder_text="Branch, commit hash or instructions")
        value.set_sensitive(False)
        kind.connect("notify::selected", lambda *_: value.set_sensitive(kind.get_selected() != 0))
        fields.append(kind); fields.append(value)
        self.ask("Code review", "Choose what Codex should inspect. Reviews run in a separate read-only session.", fields,
                 lambda: self.preflight(kinds[kind.get_selected()], value.get_text()), "Inspect target")

    def preflight(self, kind, value):
        if not self.connected():
            return
        context = self.owner.draft_key()
        self.blocking = True
        self.owner.update_controls()
        self.message("Inspecting review target…")
        def worker():
            try:
                result = review_target(context[0], kind, value)
                error = ""
            except Exception as exc:
                result = None; error = str(exc)[:200]
            GLib.idle_add(done, result, error)
        def done(result, error):
            self.blocking = False
            if self.closed:
                return False
            self.owner.update_controls()
            if context != self.owner.draft_key() or not self.connected():
                return False
            if error:
                self.message(error)
                return False
            target, title, detail = result
            self.ask("Start " + title + "?", detail + "\n\nRead-only shell sandbox · never ask. Configured MCP tools may have separate permissions. Target is a live observation, not a frozen snapshot. The current draft is retained.", None,
                     lambda: self.owner.open_workflow_session(review=(target, title)), "Start review")
            return False
        threading.Thread(target=worker, daemon=True).start()

    def prepare_review(self, title, source):
        entry = record(title=title, source=source or "", thread=self.owner.thread_id, turn="", event_turn="", status="starting", report="")
        if self.mutate(lambda b: b["reviews"].insert(0, entry)):
            self.selected["reviews"] = entry["id"]
            self.launch_review_id = entry["id"]
            self.render()
            return entry["id"]
        return None

    def review_record(self, turn=None, pending=False):
        if not self.board:
            return None
        for entry in self.board["reviews"]:
            if entry["thread"] != self.owner.thread_id:
                continue
            if turn and turn in (entry["turn"], entry.get("event_turn")):
                return entry
            if pending and not entry["turn"] and entry["status"] in ("starting", "unverified"):
                return entry
        return None

    def note_review_alias(self, alias, record_id=None):
        """Native review item/terminal IDs can differ from the actual active turn."""
        if not isinstance(alias,str) or not alias:
            return False
        entry=self.review_record(alias)
        if entry and entry.get("event_turn")==alias:
            return not record_id or entry["id"]==record_id
        # Only a locally launched review in its dedicated conversation can establish
        # an alias; the acknowledgement must match any earlier enteredReviewMode.
        ident=record_id or self.launch_review_id
        entry=next((r for r in self.board["reviews"] if r["id"]==ident and r["thread"]==self.owner.thread_id),None) if self.board and ident else None
        if not entry or (entry.get("event_turn") and entry["event_turn"]!=alias):
            return False
        return self.mark_review(entry["id"],event_turn=alias)

    def canonical_review_turn(self, alias):
        entry=self.review_record(alias)
        if entry and entry.get("event_turn")==alias and entry["turn"]:
            return entry["turn"]
        return alias

    def review_running(self):
        return bool(self.owner.session.busy and self.review_record(self.owner.turn_id, pending=True))

    def mark_review(self, ident, **fields):
        if not self.board:
            return False
        entry = next((r for r in self.board["reviews"] if r["id"] == ident), None)
        if not entry:
            return False
        if entry["status"] in TERMINAL and fields.get("status") not in TERMINAL:
            fields.pop("status", None)
        if all(entry.get(k) == v for k, v in fields.items()):
            return True
        return self.mutate(lambda b: next(r for r in b["reviews"] if r["id"] == ident).update(fields))

    def match_review(self, turn):
        entry = self.review_record(turn.get("id"))
        if entry:
            return entry
        pending = self.review_record(pending=True)
        if pending and (pending["id"] == self.launch_review_id or any(isinstance(i,dict) and i.get("type") in ("enteredReviewMode","exitedReviewMode") for i in turn.get("items") or [])):
            return pending
        return None

    def pending_outcomes(self,thread):
        if not self.board:return {}
        return {p["turn"]:p["outcome"] for task in self.board["tasks"]
                if (p:=task.get("pending")) and p["thread"]==thread and p.get("outcome")}

    def pending_verifications(self,thread):
        """Every pending capture must still be newest, even after unseen work."""
        if not self.board:return {}
        # An empty set means no competing ID was known before disconnect.
        # The key still makes Recheck inspect the original turn and the head.
        return {p["turn"]:set(p.get("verify_turns",())) for task in self.board["tasks"]
                if (p:=task.get("pending")) and p["thread"]==thread}

    def guard_checkpoint(self,thread,ident,others):
        """Keep only execution IDs on disk until scoped history proves ownership."""
        if not self.board or not pending_tasks(self.board,thread,{ident}):return True
        existing=self.pending_verifications(thread).get(ident,set())
        required=(existing | set(others))-{ident} if others is not None else set()
        if required==existing:return True
        if required and not valid_guard(list(required)):
            # Never truncate evidence and then attribute a mixed snapshot.
            return self.retire_disputed(thread,ident)
        def update(board):
            for task in pending_tasks(board,thread,{ident}):
                if required:task["pending"]["verify_turns"]=sorted(required)
                else:task["pending"].pop("verify_turns",None)
        return self.mutate(update)

    def retain_outcome(self,thread,ident,status):
        """Store a single outcome only while all observations agree."""
        if not self.board or status not in TERMINAL:return True
        matches=pending_tasks(self.board,thread,{ident})
        if any(t["pending"].get("outcome",status)!=status for t in matches):
            return self.retire_disputed(thread,ident)
        if all("outcome" in t["pending"] for t in matches):return True
        def store(board):
            for task in pending_tasks(board,thread,{ident}):
                task["pending"]["outcome"]=status
        return self.mutate(store)

    def _retire_captures(self,thread,turns):
        for ident in turns:
            self.capture.pop((thread,ident),None)
        if not self.board or not pending_tasks(self.board,thread,turns):return True
        return self.mutate(lambda board:retire_pending(board,thread,turns))

    def retire_disputed(self,thread,ident):
        """Withdraw ownership now, even while the interrupt reply is outstanding."""
        if thread==self.owner.thread_id:
            self.owner.session.excluded_turns.add(ident)
        return self._retire_captures(thread,{ident})

    def exclude_ambiguous_turns(self):
        return self._retire_captures(self.owner.thread_id,self.owner.session.excluded_turns)

    def turn_started(self, turn):
        ident = turn.get("id")
        if not self.board or not ident:
            return
        review = self.match_review(turn)
        if review:
            self.mark_review(review["id"], turn=ident, status="running")
        task = active_task(self.board, self.owner.thread_id)
        if task and not review and ident not in self.owner.session.excluded_turns:
            self.capture[(self.owner.thread_id, ident)] = copy.deepcopy(task)
            pending=dict(thread=self.owner.thread_id,turn=ident,title=task["title"],notes=task["notes"],status=task["status"])
            if task.get("pending")!=pending:
                self.mutate(lambda b: next(t for t in b["tasks"] if t["id"]==task["id"]).update(pending=pending))

    def turn_completed(self, turn, model):
        ident = turn.get("id")
        if not self.board or not ident:
            return
        review = self.match_review(turn)
        if review:
            reports = [report_text(i) for i in turn.get("items") or [] if isinstance(i, dict) and i.get("type") == "exitedReviewMode"]
            fields = dict(turn=ident, status=turn["status"])
            if any(reports):
                fields["report"] = next(r for r in reversed(reports) if r)
            self.mark_review(review["id"], **fields)
            self.launch_review_id = None
            return
        self.save_task_checkpoint(turn,model)

    def pending_task(self,ident):
        if not self.board:return None
        matches=pending_tasks(self.board,self.owner.thread_id,{ident})
        if len(matches)==1:
            return {**matches[0],**matches[0]["pending"]}
        return None

    def save_task_checkpoint(self,turn,model,recovery=False):
        ident=turn["id"]
        # Only the task captured at a verified start or its exact persisted
        # association can own the result. A newer task link proves nothing.
        key=(self.owner.thread_id,ident)
        pending=self.pending_task(ident)
        if pending and pending.get("verify_turns"):return
        task=self.capture.get(key) or pending
        expected=self.pending_outcomes(self.owner.thread_id).get(ident)
        if expected and expected!=turn["status"]:
            self.retire_disputed(self.owner.thread_id,ident)
            return
        if not task:return
        # A fast Stop may complete before the live inspector binds. An
        # explicit, validated item list can supply the missing model.
        if model is None and complete_activity(turn,self.owner.thread_id):
            model=TurnActivity(self.owner.draft_key(),observed=False)
            model.bind(turn,turn["status"])
            model.hydrate_items(turn)
        activity=(model.context[1],model.turn_id) if model else None
        complete=bool(model and (not model.checkpoint_details_pending or
                      (turn.get("itemsView")=="full" and complete_activity(turn,self.owner.thread_id))))
        session=self.owner.session
        state=session.checkpoint_state(turn,assigned=bool(task),complete=complete)
        capture=state.decide(session.evidence).checkpoint(
            key[0],turn,task["id"],activity=activity,complete=complete)
        if capture is Capture.WITHHOLD:return
        if capture is Capture.PENDING:
            # Reconnected with lifecycle evidence only. Keep the original task
            # pending until a verified read can recover the entire execution.
            if self.retain_outcome(key[0],ident,turn["status"]):
                self.message("Checkpoint incomplete · retry to verify saved activity.")
            else:self.message("Could not save checkpoint status · recheck before closing.")
            return
        self.capture.pop(key,None)
        entry=checkpoint(task,self.store.workspace,self.owner.thread_id,ident,turn["status"],model)
        def change(board):
            added=add_checkpoint(board,entry)
            if added:
                event_trace.checkpoint(self.owner,None,entry,outcome=turn["status"],
                                       activity=activity,task=task["id"],state=state)
            current=next((t for t in board["tasks"] if t["id"]==task["id"]),None)
            if current and (current.get("pending") or {}).get("turn")==ident and current["pending"]["thread"]==self.owner.thread_id:
                current.pop("pending")
                return True
            return added
        if self.mutate(change):
            from desktop_orchestration import observe_checkpoint
            observe_checkpoint(self.owner,None,key[0],ident,task["id"])
            if model and not recovery and any(c["id"]==entry["id"] for c in self.board["checkpoints"]):
                model.final_checkpoint=(copy.deepcopy(entry),copy.deepcopy(task),turn["status"])
            self.message("Task checkpoint saved." if not recovery else "Recovered task checkpoint from saved history.")

    def refresh_task_checkpoint(self,model):
        if self.closed or not model.final_checkpoint:return
        original,task,phase=model.final_checkpoint
        workspace,thread=model.context
        if original["thread"]!=thread or original["turn"]!=model.turn_id:return
        updated=checkpoint(task,workspace,thread,model.turn_id,phase,model)
        local=self.board is not None and self.store.workspace==workspace
        def change(board):
            if not refresh_checkpoint(board,original,updated):return False
            event_trace.checkpoint(self.owner,None,updated,outcome=phase,task=task["id"],
                                   activity=(thread,model.turn_id),original=original)
            return True
        try:
            if local:self.mutate(change)
            else:
                store=WorkflowStore(self.directory,workspace);board=store.load()
                if change(board):store.save(board)
        except Exception:
            self.message("Final checkpoint observation could not be saved. Recheck Git state.")
        finally:model.final_checkpoint=None

    def review_item(self, turn, item):
        entry = self.review_record(turn, pending=False)
        if not entry and self.launch_review_id and self.owner.turn_id==turn:
            pending=self.review_record(pending=True)
            if pending and pending["id"]==self.launch_review_id:entry=pending
        text = report_text(item)
        if entry and text:
            self.mark_review(entry["id"], report=text)
        return text

    def observe_history(self, turns, *, verified=False):
        if not self.board:
            return
        for turn in turns:
            ident = turn.get("id")
            entry = self.match_review(turn)
            if entry and turn.get("status") in TERMINAL and entry["turn"]==ident:
                self.turn_completed(turn, None)
            elif entry and turn.get("status") == "inProgress":
                self.mark_review(entry["id"], turn=ident, status="running")
            elif verified and not entry and turn.get("status") in TERMINAL and self.pending_task(ident):
                self.save_task_checkpoint(turn,None,recovery=True)

    def disconnected(self):
        if self.board:
            entry = self.review_record(self.owner.turn_id, pending=True)
            if entry and entry["status"] not in TERMINAL:
                self.mark_review(entry["id"], status="unverified")
        self.capture.clear()
        self.launch_review_id = None

    def close(self):
        self.closed = True
        if self.dialog:
            self.dialog.close()
