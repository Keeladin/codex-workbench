# Shared execution supervision

This is an engineering branch based on Linux 1.0.18 (`8a5385e`). Its version
string remains the baseline version. Build into a disposable directory and
keep the signed-off release files separate. This change has no state migration
and creates no service or database.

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

## Remaining migration

The adapters still own launch and reconnect buffers, some lifecycle mutations,
GTK scheduling and persistence. This phase shares decision rules and selected
transitions. It does not yet implement one event loop for all execution.

Move launch and reconnect ordering into explicit transitions next. Compare
their requested effects against recorded traces before removing existing
handlers. Keep foreground adoption and delegated ownership distinct. Preserve
the existing file formats and the release checklist. Merge and distribution
are separate decisions after independent review.
