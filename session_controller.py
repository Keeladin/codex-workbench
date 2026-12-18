"""Pure state and draft isolation for the Codex app-server session lifecycle."""
from dataclasses import dataclass
from pathlib import Path
from uuid import UUID

from execution_evidence import ExecutionEvidence, TERMINAL, validate_turns, complete_activity

def execution_identity(event):
    """Requests and starts both identify work. Telemetry and RPC replies do not."""
    params=event.get("params") or {}
    if event.get("method")=="turn/started":
        return (params.get("turn") or {}).get("id")
    if "id" in event and event.get("method"):
        return params.get("turnId")
    return None


def disputed_outcomes(turns,events=(),retained=None,*,fresh=True,withheld=()):
    """A withheld outcome stays terminal even after a later manual check.

    Once checkpoint attribution is excluded, inconsistent terminal labels
    need not strand another execution. The same ID can never resume running.
    An old launch acknowledgement, unlike fresh history, can lag completion.
    """
    retained=retained or {}
    outcomes={i:status for i,status in retained.items() if i not in withheld}
    disputed=set()
    for event in events:
        if event.get("method")!="turn/completed":continue
        turn=(event.get("params") or {}).get("turn") or {}
        ident,status=turn.get("id"),turn.get("status")
        if isinstance(ident,str) and status in TERMINAL and outcomes.setdefault(ident,status)!=status:
            disputed.add(ident)
    for turn in turns:
        ident,status=turn.get("id"),turn.get("status")
        if status in TERMINAL:
            if outcomes.setdefault(ident,status)!=status:disputed.add(ident)
        elif fresh and status=="inProgress" and (ident in outcomes or ident in retained):
            disputed.add(ident)
    return disputed


def new_runtime_activity(previous,status,already_active,initial=False):
    """An idle-to-active edge can precede the identity of the next turn."""
    return (status=="active" and not initial and
            (previous in ("idle","systemError") or (previous!="active" and not already_active)))


def writer_resume_error(message,thread_id):
    """Only a writer conflict for the exact requested conversation is retryable."""
    if not isinstance(thread_id,str) or not isinstance(message,str):return False
    try:canonical=str(UUID(thread_id))
    except ValueError:return False
    return (canonical==thread_id.lower() and
            message.strip().removeprefix("thread/resume: ")==f"thread {thread_id} already has an active writer")


def archived_resume_error(message,thread_id):
    """Accept the CLI's exact resume error, including older unqualified variants."""
    description=str(message).removeprefix("thread/resume: ").strip().lower()
    for noun in ("thread","session"):
        for prefix in (noun,f"{noun} {str(thread_id).lower()}"):
            phrase=prefix+" is archived"
            if description==phrase or description.startswith(tuple(phrase+x for x in ".;: ")):
                return True
    return False


@dataclass
class PendingRequest:
    method: str
    callback: object
    on_error: object = None
    timeout: int = 0
    context: object = None
    resume_target: str | None = None

class SessionController:
    def __init__(self):
        self.thread_id = None
        self.turn_id = None
        self.phase = "idle"
        self.active_hint = False
        self.operation = None
        self.target = None
        self.generation = 0
        self.writer_target = None
        self.evidence = ExecutionEvidence(None)
        self.awaiting_history = set()
        self.runtime_epoch = 0
        self.pending_turns = set()
        self.unbound_activity = False
        self.verification_required = False
        self.awaiting_launch = False
        self.assignment_turn = None
        self.provisional_turn = None
        self.required_policy = None
        self.activity_incomplete = False
        self.bound_policy = None
        self.lost_launch = False
        self.runtime_status = "unknown"
        self.fresh_unsent = False
        self.rejected_first = False
        self.first_attempt = False
        self.replacement_required = False
        self.recovery_was_idle = False

    @property
    def finished(self):return self.evidence.outcomes.keys()

    @property
    def terminal_outcomes(self):return self.evidence.outcomes

    @property
    def excluded_turns(self):return self.evidence.excluded

    @property
    def execution(self):
        verified=(not self.verification_required and not self.awaiting_launch
                  and self.operation is None and self.phase in ("running","uncertain")
                  and not self.unbound_activity and not self.awaiting_history and not self.evidence.requests)
        return self.evidence.record(self.turn_id,"inProgress",verified=verified,
                                    assigned=self.phase=="running" and self.required_policy is None and not self.activity_incomplete)

    def remember_page(self,thread_id,turns):
        protected=self.pending_turns | self.awaiting_history | self.evidence.requests | {self.turn_id}
        return self.evidence.history(thread_id,turns,protected)

    def defer_requests(self,events):
        for event in events:
            p=event.get("params") or {}
            if "id" in event and event.get("method") and p.get("threadId")==self.thread_id:
                ident=p.get("turnId")
                if ident and ident not in self.finished:self.evidence.requests.add(ident)

    @property
    def busy(self):
        return bool(self.evidence.interrupt or self.verification_required or self.awaiting_launch or self.awaiting_history
                    or self.evidence.requests or self.unbound_activity or self.operation is not None
                    or self.phase in {"starting","running","interrupting","uncertain","archived"})

    def select(self, thread_id):
        self.thread_id = thread_id
        self.turn_id = None
        self.phase = "idle"
        self.active_hint = False
        self.operation = self.target = None
        self.generation += 1
        self.writer_target = None
        self.evidence = ExecutionEvidence(thread_id)
        self.awaiting_history.clear()
        self.pending_turns.clear()
        self.unbound_activity = False
        self.verification_required = False
        self.awaiting_launch = False
        self.assignment_turn = None
        self.provisional_turn = None
        self.required_policy = None
        self.activity_incomplete = False
        self.bound_policy = None
        self.lost_launch = False
        self.runtime_status = "unknown"
        self.fresh_unsent = False
        self.rejected_first = False
        self.first_attempt = False
        self.replacement_required = False
        self.recovery_was_idle = False

    def mark_fresh(self):
        """Only a locally created, verified idle thread is known never submitted."""
        self.fresh_unsent = bool(self.thread_id and not self.turn_id and self.phase == "idle")

    def abandon_unsent(self):
        """Keep its draft identity, but require a new thread before sending."""
        if self.phase=="archived" or not (self.fresh_unsent or self.rejected_first) or self.turn_id or self.active_hint:
            return False
        self.end_operation()
        self.phase = "idle"
        self.replacement_required = True
        self.verification_required = False
        self.generation += 1
        return True

    def observe_activity(self):
        self.recovery_was_idle = False
        self.fresh_unsent = False
        self.rejected_first = False
        self.first_attempt = False
        self.replacement_required = False

    def local_recovery_state(self):
        if self.replacement_required:return "replacement"
        if self.fresh_unsent:return "unsent"
        if self.rejected_first:return "rejected"
        return None

    def restore_local_recovery(self,state):
        if self.thread_id and self.phase=="idle":
            self.fresh_unsent=state in ("unsent","replacement")
            self.rejected_first=state=="rejected"
            self.replacement_required=state=="replacement"

    def begin_operation(self, operation, target=None):
        self.writer_target = None
        self.operation, self.target = operation, target

    def end_operation(self):
        self.operation = self.target = None

    def begin_turn(self):
        if self.busy or not self.thread_id or self.replacement_required:
            raise RuntimeError("Conversation is not ready for a new turn")
        self.generation += 1
        self.turn_id = None
        self.phase = "starting"
        self.assignment_turn = self.provisional_turn = None
        self.writer_target = None
        self.required_policy = None
        self.activity_incomplete = False
        self.bound_policy = None
        self.runtime_status = "unknown"
        first=self.fresh_unsent or self.rejected_first
        self.observe_activity()
        self.first_attempt=first
        self.active_hint = False
        return self.generation

    def begin_submission(self):
        """Ordinary turn/start has an exact RPC reply. Native reviews use a separate alias."""
        generation=self.begin_turn()
        self.awaiting_launch=True
        return generation

    def launch_candidates(self,ident,events):
        """An RPC decision and the execution it refers to have separate lifetimes."""
        candidates=set()
        for event in events:
            if (event.get("params") or {}).get("threadId")!=self.thread_id:continue
            other=execution_identity(event)
            if other and other!=ident and other not in self.finished:
                candidates.add(other)
        return candidates

    def defer_launch(self,events):
        """Carry IDs, never request payloads, across a lost launch or history reply."""
        self.defer_requests(events)
        self.pending_turns.update(self.launch_candidates(None,events))

    @staticmethod
    def assignment_status(ident,history,required):
        """Before or after acknowledgement, only proven older turns are harmless."""
        if not history.turns or history.turns[0]["id"]!=ident:
            return "mixed"
        if any(t["status"] not in TERMINAL for t in history.turns[1:]):
            return "mixed"
        if required-history.ids:return "scan" if history.cursor else "incomplete"
        return "verified"

    def classify_launch(self,turn,events,history):
        ident=turn["id"]
        required=self.launch_candidates(ident,events) | self.pending_turns | {ident}
        state=self.assignment_status(ident,history,required)
        if state!="verified":return state,None
        retained=dict(self.terminal_outcomes)
        if turn["status"] in TERMINAL:retained[ident]=turn["status"]
        if disputed_outcomes(history.turns,events,retained):return "retry",None
        head=history.turns[0]
        return "verified",head if head["status"] in TERMINAL else turn

    def acknowledge_submission(self,generation,turn,events=(),*,policy=None):
        """Only a scoped RPC result can own input. Inspect the entire batch first."""
        if (generation!=self.generation or not self.awaiting_launch or self.verification_required
                or self.unbound_activity or self.operation is not None):
            return False
        validate_turns([turn],self.thread_id)
        if turn["id"] in self.finished:
            raise ValueError("Submission refers to an already finished turn")
        outstanding=self.launch_candidates(turn["id"],events)
        if outstanding:
            self.require_recheck(turn["id"],*outstanding)
            return False
        self.awaiting_launch=False
        self.assignment_turn=turn["id"]
        if policy is not None:self.bound_policy=(turn["id"],policy)
        return True

    def verify_policy(self,actual):
        """Pin authority to the turn, independently of its pending decisions."""
        self.required_policy=None
        if not self.turn_id:
            if not self.busy:self.bound_policy=None
            return
        if self.turn_id in self.excluded_turns:return
        if self.bound_policy and self.bound_policy[0]==self.turn_id:
            original=self.bound_policy[1]
            if actual!=original or actual[0]=="unknown":self.required_policy=original
        elif actual[0]=="unknown":
            self.required_policy=actual
        else:
            # A conversation first opened mid-turn has no local launch reply.
            # Pin the first verified policy for subsequent same-turn checks.
            self.bound_policy=(self.turn_id,actual)

    def guard_assignment(self,ident):
        """Suspend authority while preserving a known assignment for verification."""
        owned=self.assignment_turn
        if (not owned or owned in self.excluded_turns or self.unbound_activity
                or (self.turn_id!=owned and self.provisional_turn!=owned)
                or not ident or ident==owned or ident in self.finished):
            return False
        self.provisional_turn=owned
        self.pending_turns.update((owned,ident))
        self.suspend_execution()
        return True

    def suspend_execution(self):
        """Keep the last identity for comparison, never as authority to act."""
        if self.awaiting_launch:
            self.lost_launch=True
            self.awaiting_launch=False
        self.verification_required=True
        self.phase="uncertain"

    def require_recheck(self,*identities):
        """No single completion can settle overlapping execution evidence."""
        if not self.unbound_activity:
            self.generation += 1
        self.observe_activity()
        self.unbound_activity = self.active_hint = True
        self.excluded_turns.update(self.awaiting_history)
        for ident in (self.turn_id,self.provisional_turn,*identities):
            if ident and ident not in self.finished:
                self.pending_turns.add(ident)
                self.excluded_turns.add(ident)
        self.turn_id = None
        self.assignment_turn = self.provisional_turn = None
        self.suspend_execution()

    def observe_identity(self,ident,*,request=False):
        """Return True if execution evidence requires an explicit Recheck."""
        if not ident or ident in self.finished or self.phase=="archived":return False
        if self.guard_assignment(ident):return True
        if (self.unbound_activity or (self.turn_id and self.turn_id!=ident)
                or (request and not self.turn_id and self.phase!="starting")):
            self.require_recheck(ident)
            return True
        return False

    def retain_terminal(self,ident,status):
        """Keep only identity and outcome while a resume can still be interrupted."""
        if not ident or status not in TERMINAL:return
        self.observe_activity()
        self.evidence.requests.discard(ident)
        self.awaiting_history.add(ident)
        if self.unbound_activity:self.excluded_turns.add(ident)
        self.pending_turns.discard(ident)
        if self.turn_id==ident:self.turn_id=None
        if self.terminal_outcomes.setdefault(ident,status)!=status:
            self.dispute({ident})

    def dispute(self,identities):
        self.excluded_turns.update(identities)
        self.require_recheck()

    def can_checkpoint(self,turn,*,assigned=False):
        ident=turn["id"]
        verified=(not self.verification_required and not self.awaiting_launch
                  and not self.unbound_activity and ident not in self.awaiting_history
                  and not self.evidence.requests and ident!=self.turn_id and self.operation not in ("resume","reconcile"))
        return self.evidence.record(ident,turn["status"],verified=verified,assigned=assigned).can_checkpoint

    def observe_runtime(self,status):
        if status not in ("idle","systemError","active"):return
        if status=="active":
            self.observe_activity()
            # An early request or start may precede the first runtime notice.
            initial=self.phase=="starting" and (not self.active_hint or
                                               (self.awaiting_launch and self.runtime_status=="unknown"))
            if new_runtime_activity(self.runtime_status,status,bool(self.turn_id),initial):
                self.runtime_epoch+=1
                self.require_recheck()
            self.active_hint=True
        self.runtime_status=status

    def confirm_runtime(self,turns):
        """Called only after fresh runtime and paginated history agree."""
        self.evidence.history(self.thread_id,turns)
        self.excluded_turns.update(t["id"] for t in turns if t["status"]=="inProgress")
        self.pending_turns.clear()
        self.unbound_activity=False

    def observe_started(self, turn):
        if self.awaiting_launch:return False
        if self.phase=="archived":
            self.observe_activity();return False
        ident = turn.get("id")
        if not ident or ident in self.finished:
            return False
        if turn.get("status") in TERMINAL:
            return False
        if self.observe_identity(ident):return False
        if self.verification_required:
            if ident!=self.turn_id:self.pending_turns.add(ident)
            self.observe_activity()
            return False
        self.observe_activity()
        if not self.turn_id:self.runtime_status="active"
        self.turn_id = ident
        self.active_hint = True
        if self.phase != "interrupting":
            self.phase = "running"
        return True

    def observe_completed(self, turn):
        if self.awaiting_launch:return False
        if self.evidence.defer_completion(turn):
            if self.evidence.interrupt.conflict:self.dispute({turn["id"]})
            return False
        if self.phase=="archived":
            self.observe_activity();return False
        ident = turn.get("id")
        if not ident or turn.get("status") not in TERMINAL:return False
        if ident in self.finished:
            if ident in self.awaiting_history and self.terminal_outcomes[ident]!=turn["status"]:
                self.dispute({ident})
            return False
        if self.verification_required and not self.unbound_activity:
            if ident==self.turn_id or ident in self.pending_turns or ident in self.evidence.requests:
                self.retain_terminal(ident,turn["status"])
            return False
        if self.phase=="uncertain" and not self.turn_id and self.active_hint:
            self.require_recheck()
        if self.unbound_activity:
            self.pending_turns.discard(ident)
            self.evidence.remember(ident,turn["status"])
            self.excluded_turns.add(ident)
            return False
        if self.turn_id and ident != self.turn_id:
            return False
        # Completion alone cannot identify a submission awaiting acknowledgement.
        if not self.turn_id:return False
        self.observe_activity()
        self.evidence.remember(ident,turn["status"])
        self.runtime_status="idle"
        self.phase = "failed" if turn["status"] == "failed" else "idle"
        self.turn_id = self.assignment_turn = None
        self.required_policy = None
        self.activity_incomplete = False
        self.bound_policy = None
        self.active_hint = False
        return True

    def start_failed(self, generation, definitive):
        if generation != self.generation or self.phase not in ("starting", "running", "interrupting", "uncertain"):
            return
        if self.turn_id:
            return  # observed server activity takes precedence over request failure
        if definitive and not self.active_hint and not self.verification_required:
            self.phase="failed"
            self.awaiting_launch=False
        else:
            self.suspend_execution()
        self.rejected_first = self.phase=="failed" and self.first_attempt
        self.first_attempt=False

    def mark_archived(self,activity_uncertain=False):
        """An exact archive rejection permits recovery actions, never execution."""
        if self.phase in ("idle","failed") and not self.turn_id and not self.active_hint:
            self.recovery_was_idle=True
        if activity_uncertain or self.turn_id or self.active_hint:self.recovery_was_idle=False
        self.phase="archived";self.end_operation();self.generation+=1

    @property
    def archived_copy_can_open(self):
        return self.phase=="archived" and self.recovery_was_idle and not self.turn_id and not self.active_hint

    def disconnected(self):
        self.writer_target = None
        interrupt=self.evidence.interrupt
        self.evidence.interrupt=None
        if interrupt and interrupt.completion:
            self.retain_terminal(interrupt.turn_id,interrupt.completion["status"])
        # Preserve whether local execution was known idle before the loss.
        if self.phase in ("idle","failed"):
            self.recovery_was_idle=not self.turn_id and not self.active_hint and self.operation is None
        elif self.phase not in ("uncertain","archived") or self.turn_id or self.active_hint:
            self.recovery_was_idle=False
        # The same thread (or a thread being resumed) must be reconciled before sending.
        if self.target and self.target != self.thread_id:
            self.select(self.target)
        self.end_operation()
        if self.thread_id and not self.replacement_required:self.suspend_execution()
        else:self.phase="idle"
        self.active_hint = False
        self.generation += 1

    def hydrate(self, thread):
        """Trust current runtime status over a stale historical inProgress turn."""
        ident = thread.get("id")
        if not ident:
            raise ValueError("Missing thread identity")
        if self.thread_id != ident:
            self.select(ident)
        else:
            self.end_operation()
        self.recovery_was_idle=False
        if self.unbound_activity or self.awaiting_history or self.evidence.requests or self.awaiting_launch or self.provisional_turn:
            self.suspend_execution()
            return
        turns = thread.get("turns") or []
        self.evidence.history(ident,turns)
        active = [t for t in turns if t.get("id") and t.get("status") == "inProgress"
                  and t["id"] not in self.finished]
        status = thread.get("status") or {}
        status = status.get("type") if isinstance(status, dict) else status
        self.runtime_status=status
        if turns or status != "idle":self.observe_activity()
        else:self.replacement_required = False
        self.active_hint = status=="active" or bool(active) and status not in ("idle","systemError")
        if status in ("idle", "systemError"):
            self.turn_id = None
            self.phase = "failed" if status == "systemError" else "idle"
        elif status == "active" or active:
            self.turn_id = active[0]["id"] if len(active) == 1 else None
            self.phase = "running" if self.turn_id else "uncertain"
        else:
            self.turn_id = None
            self.phase = "uncertain"
        # An exact identity permits Stop. Only a complete, scoped activity
        # list can restore interaction, regardless of how the reply arrived.
        self.activity_incomplete=bool(self.turn_id and not complete_activity(active[0],ident))
        self.verification_required=self.phase=="uncertain"
        if not self.verification_required:
            if self.assignment_turn!=self.turn_id:self.assignment_turn=None
            if self.lost_launch and self.turn_id:
                self.excluded_turns.add(self.turn_id)
            self.lost_launch=False

class DraftStore:
    """In-memory only: never write potentially sensitive unsent prompts to disk."""
    def __init__(self):
        self.values = {}
        self.recovery = {}

    @staticmethod
    def key(workspace, thread_id):
        return (str(Path(workspace).resolve()), thread_id)

    def save(self, key, text):
        if text:
            self.values[key] = text
        else:
            self.values.pop(key, None)

    def load(self, key):
        return self.values.get(key, "")

    def move(self, source, destination):
        if source != destination:
            self.save(destination, self.values.pop(source, ""))
            self.recovery.pop(source,None)

    def remember_recovery(self,key,state):
        if key[1] and state:self.recovery[key]=state
        else:self.recovery.pop(key,None)

    def keys(self,workspace,*collections):
        root=str(Path(workspace).resolve())
        keys={k for k,v in self.values.items() if v.strip()}
        for collection in collections:keys.update(k for k,v in collection.items() if v)
        return sorted((k for k in keys if k[0]==root),key=lambda k:(k[1] is not None,k[1] or ""))

    def forget(self, key):
        self.values.pop(key, None)
        self.recovery.pop(key,None)

def is_reference_slash_command(text, catalog):
    # Only explicit reference commands, never arbitrary absolute paths.
    first = text.strip().split(maxsplit=1)
    return bool(first and any(category == "Slash" and command == first[0]
                              for command, category, _ in catalog))
