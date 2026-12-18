# Shared execution supervision

The accepted Linux 1.1.0 reference (`190521e`) packages the supervision changes reviewed at
`59f7e65`. Earlier engineering builds shared the 1.0.18 version string with
the original Linux package (`8a5385e`). Use commit IDs and artifact hashes
when comparing those builds. This change requires no state migration,
new service or database.

## Decision

Chat and Agents previously interpreted the same events in separate control
handlers. A correct preview check could be bypassed when either handler
discarded a repeated request ID before examining the payload. Conversely,
tying workspace recovery to successful activity capture stranded idle work.
The recurring problem was which evidence a specific action requires.

Use one decision model for both interfaces. Separate the following identities.

- A connection owns outstanding RPC IDs. A reconnect creates a new request
  ledger. A callback for an old Stop must match both generation and ticket.
- A conversation owns a history of turns. Reading a page can retire an old
  identity. It cannot assign that turn to a newly linked task.
- A turn identifies execution. A delegated assignment names its original
  turn. A verified foreground session may adopt a live turn without acquiring
  a task for it.
- An operation belongs to a thread, turn and item. Approval also depends on
  the exact request, current policy, latest evidence and displayed revision.
- A task owns a checkpoint only through the original capture or its verified
  persisted association. A later link to the same thread is insufficient.

## Execution evidence consistency

**Equivalent evidence in the same execution state must produce the same
safety decision in Chat and Agents.** Compare the permitted effects with an
independent expectation. Agreement between two callers of a shared function
can conceal a defect in that function.

- Count a scoped request as evidence that its turn ran, even when the server
  has already resolved the request. Resolution removes permission to answer.
  An idle or error transition followed by renewed activity requires fresh
  verification before Stop, approval, release or checkpoint attribution.
  Preserve the ordinary initial idle case.
- After binding a launch, `ExecutionFlow.prepare_reviews` feeds validated
  inline items and matching buffered updates to `FilePreviews` before any
  queued decision is displayed. The later UI replay updates Activity without
  applying the approval evidence twice. Explicit patch updates take precedence
  over late starts. A launch snapshot cannot settle an existing dispute.
- A summary, a completion time or an operation of another type cannot
  establish an active command. Once the bounded cache has evicted evidence,
  a miss cannot establish that the request was unopposed. Require fresh
  verification. Keep the existing limit and the current pending bindings.

When adding an input path, send equivalent observations through each path in
both request orders. Check the target, workspace, replies, old callbacks and
task records before and after Recheck. See the [Phase 2.1 cases](test_launch_consistency.py).

### Resolution and retention

Record a request's scoped execution identity before deciding whether it can be answered. Only the connection ledger controls reply eligibility. A thread-scoped resolution can precede the request and omit the turn ID. The subsequent request still establishes execution activity. The ledger must still veto replay, duplicate replies and old buttons.

The launch buffer and the live adapters both use `observe_review_event` for operation evidence. Validate the whole matching start before applying items, refresh affected pending reviews and leave assignment ownership unchanged. Preserve explicit patch updates. An observation can expose a dispute. Only a fresh complete verification can resolve one.

Retain up to 512 live observations and 512 evicted keys without payloads. Never displace a pending binding. When a lost key returns, mark its observation unverified. If the keys overflow, require verification of every new admission until the scope is cleared. A read begun before loss cannot validate the replay. An unchanged, pinned operation can still recover while unrelated observations rotate.

### File revisions during verification

Chat and Agents apply each scoped file notification once in arrival order, before reducing a resume event to a lifecycle header. While Chat opens a different thread, it holds incoming previews separately until the selection changes. These observations cannot assign a turn or change permissions.

A Recheck snapshots immutable revisions alongside the command observations. Compare the exact path, diff, change metadata and file order before replacing a preview. If live B arrives while a read of A is pending, the reply cannot approve A. Retain B through failure or missing data. A fresh complete read must agree with B. A matching first reply may confirm an uncontested B. Explicit patch updates outrank delayed starts. The click must still match the current request, policy and button token.

A live preview uses one of 512 payload slots. An observed completion or uncontested terminal history releases the payload immediately, even if the server has yet to resolve the decision. Preserve the request binding until resolution. Remember up to 8,192 SHA-256 digests of scoped thread, turn and item identities, with no file content. A retired identity cannot reopen through a start, patch update, history read or change of operation type. If every payload slot is live, withhold the unretained file identity. If retirement evidence fills, withhold unfamiliar operations until reset. Existing reviews keep their evidence. The operator can decline and start a new turn.

### Operation lifecycle finality

Verify the lifetime of an operation separately from its eligibility for approval. A failed read can leave a patch pinned before it was ever actionable. When fresh, complete history confirms the exact pinned revision ended, retire its scoped identity immediately. A previous dispute may already have existed when the read began. A revision change or a new dispute during that read prevents it from retiring the live patch. Preserve the request until resolution or decline. Neither later active history nor a new button can revive a retired operation.

Both supervisors use the shared event path to refresh reviews when evidence limits change. On overflow, an affected request awaiting its first item must show the reason and disable acceptance immediately. Decline stays available. An observed command with unchanged evidence retains its approval control. Duplicate completions use no additional slots.

Run the [fixed benchmark](test_launch_boundaries.py) and [long-turn controls](test_evidence_retention.py) in addition to the original [launch tests](test_launch_consistency.py). Keep new adversarial traces separate from the original benchmark.

## Decision boundary

| Responsibility | Owner | Adapter responsibility |
| --- | --- | --- |
| Incoming request, repeat, conflict, resolution and single response | `RequestLedger` in `execution_evidence.py` | Bind at the connection entrance, withdraw disputed cards, perform the one permitted send |
| Correlated Stop, buffered completion, terminal evidence | `ExecutionEvidence` | Run the RPC, persist observations and render the returned outcome |
| Runtime and paged history agreement | `reconciliation.py` | Supply transport, freshness checks and the bounded reader from `session_history.py` |
| Exact command and patch evidence | `FilePreviews` in `permission_policy.py` | Render the preview and pass its token back unchanged |
| Execution, interaction, workspace and capture decisions | `ExecutionState`, `Authority`, `Controls` and `Workspace` in `supervision.py` | Project the session or job facts, recompute at dispatch and perform allowed effects |
| Durable associations and worktree selection | Workflow and agent stores | Check the task and repository identity before committing, deduplicate writes |

The core imports neither GTK nor the transport or private storage adapters.
A decision is a snapshot. Never keep it across an asynchronous callback.
Render controls from the same rules used to execute them. A sensitive GTK
button is presentation only.

| Observation | Workspace | Available action |
| --- | --- | --- |
| Awaiting launch, conflicting runtime or incomplete identity | Occupied | Verify before selecting an execution |
| Exact running turn, incomplete activity or unexpected permissions | Occupied | Exact Stop and Recheck when the binding is fresh |
| Verified running turn, policy and activity agree | Occupied | Interact within the verified scope. Blocking decisions prevent steering |
| Confirmed terminal turn with owned but unavailable activity | Idle after finalization | Keep the capture pending and retry exact details |
| Unassigned, disputed or superseded result | Follow verified runtime | Withhold automatic attribution and keep the task link |

An occupied worktree prevents switching the shared workspace. An independent
verified agent can run concurrently within capacity. Unresolved supervision
blocks another launch. The worktree adapter still checks path isolation.

The saved concurrency limit applies when admitting a new job, including after
an asynchronous worktree check. A creating job already occupies its slot.
Lowering the limit leaves all admitted jobs and their exact controls intact.
The roster also counts inactive records. A full roster blocks new launches
even when execution slots remain. Both Chat and Agents record the current
limit in each workspace snapshot for offline replay.

## Transitions with safety implications

1. **Request admission** happens before routing or buffering. Preserve a
   connection-local digest of method and every JSON parameter with sorted
   object keys. Repeating the same content is idempotent. Changed content on
   a pending ID invalidates all callbacks for that ID before a single rejection
   attempt. A failed send cannot make the ID actionable again. No request text
   or digest is written to disk. A conflict on this ID cannot be cleared by
   refreshing the history of its item. A fresh request needs a fresh ID.
2. **Stop** consumes the exact outstanding ticket. Ignore an obsolete reply,
   require Recheck on rejection, contradiction or changed execution, commit a
   matching buffered completion, or wait if only the acknowledgement arrived.
3. **Capture** returns `SAVE`, `PENDING` or `WITHHOLD`. The exact activity
   thread and turn must match. A complete inline list can reconstruct a
   missing activity model, including an explicitly empty list. Missing data
   cannot establish zero commands. Lifecycle recovery and capture have
   separate budgets and may finish at different times.

## How to extend the model

Start with the relevant [guarantee](RECOVERY_GUARANTEES.md) and a matched
control. Express the permitted observable effects before editing a handler.
Exercise the rule in both adapters with and without a linked task. Compare
the same events on the previous build. Record a regression only if an
earlier build passes the same case. Preserve the failing trace and the
positive control. Never trade an incorrect approval for a higher pass count.

```sh
/usr/bin/python3 -B -m unittest test_supervision test_supervision_sequences
/usr/bin/python3 -IB packaging/check_request_replay.py "$trusted_source_archive"
```

The pure tests enumerate 1,024 active combinations and 32 Stop combinations.
The sequence tests drive an independent expected-state model through 258
ordered traces on each interface and linkage mode. They check intermediate
states, retired clicks and actual mock responses, including uncertain
delivery. The archive runner covers 120 additional cases. Use trusted local
source archives only because the runner imports their code.

## Launch and reconnect transactions

Phase two moves the launch and recovery buffers, acknowledgement checks,
retry ordering and replay selection into [execution_flow.py](execution_flow.py).
The UI starts one transaction for the target conversation and connection.
Every operation has its own lifetime even if the next operation selects
the same conversation on the same connection.

| Input | Shared decision | Allowed effects |
| --- | --- | --- |
| Start, completion or human request before the launch reply | Retain scoped evidence within the existing queue limit | Preserve the draft and withhold newly assigned controls |
| Valid acknowledgement, one execution | Bind the exact returned turn | Apply its matching activity once and route unresolved requests through policy |
| Unfamiliar execution during launch | Inspect history in an existing conversation or require Recheck on a fresh delegated thread | No transfer of assignment to another turn |
| Contradictory completion or renewed activity without an identity | Withhold authority and require verification | Preserve observations, suppress ambiguous checkpoints |
| Reconnect or Recheck | Start a fresh attempt on the same transaction | Reconcile current runtime with scoped history and all observations to date |
| New evidence while paging | Scan or retry under the existing limits | Revalidate the head and retire the previous attempt before requesting another |
| Verification succeeds | Close the buffer before dispatch | Replay only exact activity and unanswered requests. Keep connection notifications such as MCP startup separate |
| Failure or disconnect | Invalidate the operation and discard buffered payloads | Retain necessary identity and outcome evidence under the existing recovery policy |

Each RPC callback can settle once. A callback must match the transaction,
connection and current retry. A timed-out history reply cannot complete a
later Recheck. There are at most three attempts. Each attempt records the
runtime epoch and starting position in the event window. Earlier evidence
can be checked against newer history without replaying obsolete lifecycle
notifications.

Initial idle followed by active can be normal launch initialization. Once
the turn has started, a subsequent idle followed by active may belong to a
different execution. An acknowledgement for the first turn cannot resolve
that ambiguity.

The main chat can use verified inline history and adopt running work.
A delegated launch starts a fresh conversation and must prove its
assignment from the launch reply. Agents still verify a fresh listing.
These are deliberate differences in provenance. Neither path resends a
prompt during recovery.

### Verification

Run the display-independent contracts and paired controller tests with
`/usr/bin/python3 -B -m unittest test_execution_flow test_transition_replay`.
The paired tests compare requested RPCs, Stop targets, steering, approval
state, outgoing decisions and task linkage at every observation. The adapter
fixtures use mock transports and disposable profiles. See the
[comparison matrix](RECOVERY_GUARANTEES.md#phase-two-event-ordering).

## Phase 3 · Shared live delivery and replay

Both supervisors enter through `live_events.dispatch`. Validate the envelope, choose the owning surface, bind a request once per connection and plan its delivery before changing controls. Thread, turn, request and operation identities remain distinct. A resolution retires the decision while execution evidence still matters. An invalid item cannot become a usable preview. Draining a buffered decision preserves its original owner and skips new request admission.

The adapters continue to apply effects to GTK, transport requests, drafts, worktrees and local stores. The recorder observes the same boundaries, including re-entrant callbacks. It remains optional and isolated from permission decisions. The offline verifier reuses the live routing plan, execution authority and controls with sanitised inputs. It evaluates actions without contacting the server or modifying a task.

Use [event replay](EVENT_REPLAY.md) to compare every step against independent expectations. Retain the original paired suites alongside recorded tests. Phase 4 owns durable action recovery. No trace confers live authority.

### Phase 3.1 decision evidence

The request ledger reserves each response before the shared dispatch hook records the attempt. An ID conflict is already reserved when adjudicated. A second reservation would suppress the rejection. The verifier independently checks that a conflict produced one refusal. A stale question card is bound to its original owner and cannot submit after replacement.

For checkpoints, retain the authorising state and task binding at the instant the adapter schedules a write. An observer records the actual candidate entry separately. Recompute permission with the same execution policy offline and compare the two. Bare capability at event entry or exit cannot substitute for this decision. A refresh uses the original stored association, even when the operator has moved to a different conversation.

A supplied expectations array is mandatory for the independent comparison verdict. The [developer matrix](RECOVERY_GUARANTEES.md#phase-31-decision-evidence) and original benchmark remain separate gates.

### Phase 3.2 decision verification

Both adapters report the selected request at callback entry. The shared ledger records whether a response is reserved on behalf of a user or by automatic policy. The transport hook observes the actual attempt. Offline verification requires that all three agree, including permission to decline or cancel. A detached callback can remain inert. A conflict has its own reservation and must produce one rejection.

Freeze task associations before dispatch. A terminal launch reply may create a new association during the same callback, so record it immediately after the supervisor accepts the launch. Verify an attempted checkpoint against its capture policy and the independent assignment on every event path. A pending Stop or a still-running execution cannot establish completion. A recovered assignment may outlive the foreground turn. Only a previously stored entry can authorise a Git refresh.

The [paired checks](RECOVERY_GUARANTEES.md#phase-32-decision-verification) compare both surfaces. Keep independent expectations and store or transport observations separate from self-consistency checks.

### Phase 3.3 recovered task ownership

A resumed turn can have two different answers to these questions. May the operator steer or approve work? Which task owns the finished result?

`owns_checkpoint` checks the association frozen at entry or established by a verified launch. An existing live assignment must match the turn. A Chat turn adopted on resume can lack that assignment. In that case the task board must identify the exact conversation and turn. A transient capture alone cannot supply this link. Agents still require their delegated assignment.

`checkpoint_intent` independently verifies terminal status, activity and eligibility at the time of the attempted write. Both checks must pass for a new checkpoint, whichever callback carries it. Neither check grants live authority. The [recovery matrix](RECOVERY_GUARANTEES.md#phase-33-recovered-task-ownership) compares the replayed attempts against the store.
