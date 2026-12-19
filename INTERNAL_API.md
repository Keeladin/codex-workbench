# Phase 4.2 · Internal Orchestration API

The owner accepted the [Phase 4.1 ledger](EXECUTION_LEDGER.md) at `1e32bc0` and the [Phase 4.2 API](ORCHESTRATION.md#phase-42-acceptance) at `9e36174`. Linux v1.2.0 is the distribution reference.

## Calling version 1

Workbench constructs one `OrchestrationAPI(directory, post)` per window using the private profile and GLib main context. Its version is 1. Only trusted local adapters may call it. The queue runs on explicit requests from a trusted adapter. There is no network listener, background polling or external identity provider.

Each method receives a canonical project workspace and two callbacks, `done(value)` and `failed(error)`. The return value reports queue admission. A full or closed queue fails immediately. At most 256 jobs, including posted results, may be pending by default. The FIFO worker owns SQLite access, validation, file hashing and receipt storage. GTK owns widgets and transport. Closing cancels pending transport callbacks. Never join the worker from a GTK handler.

| Purpose | Methods | Rule |
| --- | --- | --- |
| Manage objectives | `register_objective`, `amend_objective`, `inspect_objective`, `set_mode`, `usage` | Only the owner can change the contract. Prior versions retain their history. |
| Define bounded work | `define_plan`, `assess`, `plan_status` | Bind dependencies before assigning work. Only trusted owner observations can satisfy a criterion. |
| Assign and inspect | `assign`, `get_run`, `list_runs`, `changes_since`, `status` | A cursor is local to a project. Assignment never launches a provider. |
| Reserve and attempt | `dispatch` | Supply an immutable Action, current authority and a one-shot adapter. Session creation, launch, steer, Stop and interactive replies share this path. |
| Reconcile | `reconcile`, `receipt`, `reject`, `finish`, `reconcile_checkpoint` | Reading an uncertain action never resends it. A definitive reply requires exact correlation. |
| Identify a deliverable | `register_artifact`, `inspect_artifact` | Bind an output digest and size to a completed task and its exact execution. Reject unsafe paths, stale producers and changed claims. The receipt alone cannot prove authorship, test success or permission to publish. |

The internal `submit` hook runs trusted bookkeeping on the worker. It must never receive arbitrary model code. A caller string grants no authority. Artifact registration is available to trusted callers through the API. This phase has no automatic packaging or delivery workflow.

## Phase 4.3 planned work

A trusted adapter can opt an objective into a plan before its first assignment. Use the same workspace, callbacks and worker as the other commands.

1. Register the contract. Call `define_plan(workspace, objective_id, version, dependencies, caller=owner, ...)`. For three numbered criteria, `((), (1,), (1, 2))` means build first, test after build, then package after both checks pass. Cycles, missing entries, duplicate edges and unknown criteria are invalid.
2. Supply a frozen `Attempt` to `assign` or to `dispatch` with the run. Include the same run and attempt on every planned start. Use the opaque input revision as the launch reference. Session creation has its own lease. Admission consumes an assignment once even if dispatch is delayed.
3. Use `PlannedStart(contract, run, attempt, prompt_units=cost)` as the `planned` argument to the desktop RPC adapter. Chat needs a selected thread. A planned Agent carries the same context from session creation to launch. A pinned Git baseline requires a verified worktree. The adapter checks live identity, permissions and unchanged input again before transport.
4. Reconcile the precise terminal result, then use `assess(workspace, assessment, caller=owner, ...)`. The trusted adapter must verify the evidence, including any claimed progress. A worker report, output reference or ordinary turn completion cannot certify success. Preserve a dispute and resolve it with a fresh assessment.
5. Read `plan_status` for the outstanding checks, specific next decisions, run lineage, reports, partial artifact references and remaining budgets. It returns a detached snapshot. A later launch still needs fresh admission, supervision and capacity checks.

Planned work uses the [durable cycle rules](EXECUTION_LEDGER.md#phase-43-attempt-history). Existing manual prompts stay separate. This milestone adds no scheduler, plan editor, independent verifier service or autonomous retry loop.

## Desktop transactions

A manual launch creates a single-assignment objective with the selected permissions and an opaque input reference. Session creation in Chat retires an empty session separately from the prompt. An Agent reserves its worktree across session creation and launch. Workbench keeps prompts, answers and patches out of the ledger. The owner limit in Settings → General defaults to four and supports 1–100. The roster, contract and available worktrees can constrain launches further. A lower limit leaves current work under supervision.

1. Capture the caller, workspace, transport generation and assignment. Validate the worktree off the GTK thread. Recheck the selected draft, policy, scope and capacity in the UI.
2. Under the SQLite writer lock, validate historical admission, authorise the immutable intent and reserve its effect. Commit before invoking transport. GTK never waits on this transaction.
3. Immediately before sending, check the live evidence again. A vetoed, unsent reply can yield to a fresh explicit answer or refusal. Ambiguous delivery blocks automatic repetition. A local write alone never proves remote success.
4. Validate session and turn receipts before exposing launch ownership. Preserve drafts and restrict interaction on conflict. A rejected Stop requires fresh verification before a new exact Stop. When a crash leaves a queued Stop without a reservation, a new explicit click may reclaim only that same verified target. A reserved or uncertain interrupt remains protected from repetition.
5. Read back an eligible checkpoint from the workflow store. The durable observation identifies the original task, execution and stored entry. Missing evidence stays unresolved. Reconciliation cannot manufacture a handover.

For a selected Agent worktree, the worker arms a short-lived Linux inotify watch before UI preflight. It rechecks the registered path, repository, branch, commit and eligibility after that preflight. GTK checks the accumulated changes immediately before transport using a nonblocking read. This covers both session creation and prompt submission. Changed path bindings, lost watches, overflow or unavailable monitoring withhold the launch. Refresh and review the worktree before trying again. This guard assumes local filesystem notifications. It cannot police changes after the send or observe writes made remotely on another host.

When a packed branch shares a missing parent directory with a peer, a peer commit can create that directory. Only its creation qualifies for a fresh check. The worker retains all earlier watches, extends monitoring toward the selected ref, checks that the loose target ref is still absent and repeats Git validation. A target change or loss of monitoring still vetoes the launch.

If GTK observes that creation just before sending, the adapter can return `RECHECK_SCOPE` before calling transport. The worker can renew the evidence once under the same reservation and return to GTK for fresh permission, capacity and identity checks. Repeated ambiguity withholds the launch. An attempted send never takes this path.

An artifact requires the latest eligible producer. Check the durable worktree history on both sides of hashing. An intervening launch reservation blocks an earlier assignment from registering new bytes even after idle recovery, unless that launch was definitively rejected. Existing receipts keep their original identity.

Pre-existing or independently started turns lack a local launch receipt. For those turns the existing supervisor verifies each permitted control without creating a fictitious assignment. Automatic protocol refusals still use the Phase 3 one-shot request policy. Native inline review has its own event identity and remains under the original review controller. The legacy controller harness explicitly disables the asynchronous adapter. Run the separate native API exercise to verify the shipped path.

## Recovery and privacy

A private client file lock protects the interval before a session ID exists. A different client cannot retire an unbound creation while its owner can still receive the callback. Once the owner is gone, a new explicit launch may retire that creation as `abandoned-unbound`. This rule never abandons a prompt sent to a known conversation.

Capture the outstanding claim before probing the runtime. Ignore late, foreign or changed observations. Fresh verified idle can release an unchanged claim as `idle-unattributed` without asserting completion or granting ownership. A recovered Agent thread returns to Recheck. A verified terminal result closes only its own execution. A restart never grants permission to repeat a launch, steer, answer or approval.

Keep all execution state private. Back up the profile before testing. Defining the first plan upgrades that project's private ledger to schema 3. Older engineering builds refuse the upgraded ledger. Never clear a ledger to bypass an integrity error. Retain the profile for examination.

## Engineering checks

Run from a disposable Git export with system Python and a disposable profile. The native exercise requires a working GTK session and uses a simulated transport. Run installed CLI integration separately.

```sh
/usr/bin/python3 -B -m unittest -q test_orchestration_*.py test_ledger_idle.py
dbus-run-session -- /usr/bin/python3 -B smoke_orchestration.py
```

Inspect actual transport calls, workflow records, one-shot decisions and replayed effects. Measure UI timer gaps separately from dispatch time. Repeat with two independent workers, changed limits, lost replies, an unbound creation, a replaced transport and a stale idle result. Retain the [acceptance checklist](RELEASE_ACCEPTANCE.md) and [recovery comparisons](RECOVERY_GUARANTEES.md).


### Phase 4.3 corrective candidate

The trusted adapter supplies a nonnegative integer charge per prompt. A positive objective unit ceiling requires an explicit charge, including zero for free prompts. Session creation is free. The ledger binds the charge to the queued launch and debits it at reservation. This convention cannot infer provider prices or token counts.

Assignment and action binding share one writer transaction. A successor contract invalidates earlier starts. Replay marks a pending attempt with no reservation as `obsolete_unsent` at the amendment and restores its prior criterion predecessor. No assignment, correction or retry is refunded. Submit a fresh run explicitly. A reserved action still requires reconciliation.

A new Agent lease may supersede only the exact queued creation after the old client is fenced. The writer checks both kernel locks before changing the queued identity. The original action remains in history. Chat verifies pinned Git targets on the worker and uses the same change watch as Agents. Only writable Agents require a separate linked branch. Chat verifies its selected project. The monitor checks names in successive notification batches and withholds on lost watches, overflow or sustained saturation of the bounded read loop. Derived desktop IDs over 512 characters are withheld.

Owner changes take an exclusive per-objective lock and invalidate outstanding generations before committing. Each actual non-protective send holds a shared lock and checks its generation and deadline, including after worktree refresh. A busy lock refuses the competing operation. Recheck before retrying an unacknowledged owner change. Pending sends fail closed and can retain an uncertain reservation. Stop and checkpoint remain protective. This requires cooperating updated workers using the same private profile.

## Phase 5.1 assignment queue

This is an opt-in worker interface for predefined launches on existing verified conversations. Ordinary Chat and Agents remain manual. No scheduler starts when a profile opens.

1. Register the exact contract and immutable dependencies as in Phase 4.3. Bind each numbered criterion to one initial `Assignment(run, attempt, action, tree, priority)` from `assignment_queue`. Use a unique task and action identity, explicit prompt units, an opaque input revision and the reviewed Git worktree. Chat targets the selected project. Agents use separate registered worktrees. The adapter owns the input and must check the real thread, input and eligibility before transport.
2. Call `schedule(workspace, contract, jobs, caller=owner, done=..., failed=...)` with a tuple. Retain the returned schedule digest with the trusted workflow record. One schedule per project, objective and contract version is stored under the private execution directory. The existing 256 KiB local state limit applies. The file contains references and planned approaches. Do not include prompts, transcripts or credentials. The digest detects mismatch with the supplied key. It cannot authenticate a replaced profile.
3. Read `queue_view(workspace, contract, key, capacity=n, ...)` without dispatch. Candidate order is descending priority, then submission order. Both project and objective limits apply. The snapshot accounts for active work across the ledger, occupied paths and threads, remaining units and assignment budget. Dependencies need verified assessments. A snapshot grants no authority. Git identity, policy and capacity are rechecked during dispatch.
4. On an authorised scheduling event call `fill_slots` or `dispatch_next` with the same inputs plus `current_capacity()`, `current(job)`, `authorise(run, action, contract)` and `send(job)`. The pure authoriser runs on the worker. Live callbacks run on the UI thread. The send callback must perform the same last checks as manual dispatch and return the API transport outcome. A tick returns a recorded status or a queue view when idle. A fill returns up to n statuses. These may include a concurrent worker's existing claim. Inspect the ledger for actual effects. An error stops the series and preserves earlier effects. Never infer non-delivery from a missing result.
5. On restart reload the trusted digest and inspect the ledger. Only an explicit tick may retry an identical queued intent without a reservation. Unknown delivery requires reconciliation. A reduced ceiling leaves running work intact. A changed Git target is skipped for the tick. A live veto stops the fill. Re-evaluate after a relevant change. Escalate stale work through the owner instead of resetting its budget.

Run `/usr/bin/python3 -B -m unittest -q test_assignment_queue` in a disposable export. The 25-assignment exercise uses four real Git worktrees, simulated sends, explicit receipts, assessments and worker restarts. Workflow triggers, automated review routing, corrections and artifact delivery remain later Phase 5 checks.

### Scheduled launch boundaries

Each schedule requires distinct task, assignment, run, criterion and action identities. Two tasks may use the same thread sequentially. Older schedules with duplicate task IDs fail validation. Preserve the original ledger and use an owner-approved successor contract for replacement work.

The scheduler and ledger apply the same incremental charge check. Free work adds no cost, even when a revised ceiling falls below prior spending. Positive charges must fit within the remaining allowance. Earlier debits remain recorded.

The scheduled launch checks the original absolute deadline under the owner lock after the live capacity, eligibility and Git checks, including a refreshed callback. Expiry before calling transport produces a known rejection. The reservation remains charged and the slot is released. An exception after entering transport still requires reconciliation.

## Phase 5.2 verified workflow

Use verified_workflow.define on the orchestration worker through API submit with the
current owner, a pinned workspace-write contract and an ordered tuple of Step objects.
Supply one initial Assignment per criterion, a distinct worktree per step and mandatory
command names in execution order. Producers declare exact, disjoint output paths.
Each tester depends on every producer. Keep the schedule key and same trusted definition
for restart. The queue commits to the definition and ordinary queue ticks reject this key.

Call verified_workflow.advance on adapter startup and on capacity, evidence or terminal
events. Record the usual authenticated API receipt first. A terminal tuple supplies run,
thread, turn and outcome. The worker reconciles completed executions before filling slots.
The trusted collect callback returns Proof or None pending evidence. The trusted verify
callback must check actual command logs, source, scope and evidence against the execution
and Delivery. Never use an agent assertion as this callback. A missing or negative check
withholds advancement. A rejected proof is not a correction or a successful assessment.
Retain failed observations in the adapter for escalation. Recording corrections is outside
this checkpoint. A durable receipt precedes assessment. After an interruption unassessed
receipts require verification again. Retain Git objects and evidence for the workflow lifetime.

Each producer delivers one direct child commit of the pinned baseline. The worker compares
regular files and executable modes without checkout or merge. Symlinks, gitlinks, overlapping
scopes and unsafe names fail closed. Git listing and individual blob reads are bounded at
8 MiB. The tester receives a combined immutable Snapshot with sorted path, mode and blob
entries, a SHA-256 revision and producer handovers. Use snapshot.read(path) for exact bytes
in isolated testing. The tester worktree is the launch anchor, not the assembled input.
A test Proof must name the combined revision and leave commit empty. Preserve command
exit codes and evidence references. Progress.complete covers verified workflow steps only.

This is an in-process trusted worker API. It does not launch providers on desktop startup,
grant new sandbox rights, execute arbitrary command strings, package results or approve a
release. Exercise both caller directions and abrupt process exit with
/usr/bin/python3 -B -m unittest test_verified_workflow in a disposable export.

### Continuing a verified workflow after a limit amendment

For D48, call define as the current owner with the successor contract and the
full ordered steps. Keep each already verified Step verbatim, including its old
version, and supply current initial assignments for the outstanding criteria.
Keep output scopes, mandatory commands, dependencies and non-limit contract
fields unchanged. Save the new key and definition for startup. Old keys have
no launch authority. The worker resolves the original schedule and checks the
execution, receipt chain and source commits before saving and on subsequent
advances. Only the outstanding jobs enter the current queue. Reconcile active
or uncertain turns separately. There is no refund or automatic reinterpretation
of unverified results.

For D49, after selecting a tester the worker reads each distinct candidate blob
and checks its Git identity before reservation. Missing or oversized inputs fail
the tick through the error callback. Restore a missing object and advance again.
The 8 MiB per-blob ceiling remains. Retain objects through delivery since a later
loss cannot retroactively refund an admitted operation.
