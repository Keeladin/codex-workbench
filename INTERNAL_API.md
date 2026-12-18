# Phase 4.2 · Internal Orchestration API

The owner accepted the [Phase 4.1 ledger](EXECUTION_LEDGER.md) at `1e32bc0`. This engineering candidate implements the [desktop integration plan](ORCHESTRATION.md#phase-42-integration). Linux v1.1.0 remains the distribution reference.

## Calling version 1

Workbench constructs one `OrchestrationAPI(directory, post)` per window using the private profile and GLib main context. Its version is 1. Only trusted local adapters may call it. There is no network listener, autonomous scheduler or external identity provider.

Each method receives a canonical project workspace and two callbacks, `done(value)` and `failed(error)`. The return value reports queue admission. A full or closed queue fails immediately. At most 256 jobs, including posted results, may be pending by default. The FIFO worker owns SQLite access, validation, file hashing and receipt storage. GTK owns widgets and transport. Closing cancels pending transport callbacks. Never join the worker from a GTK handler.

| Purpose | Methods | Rule |
| --- | --- | --- |
| Manage objectives | `register_objective`, `amend_objective`, `inspect_objective`, `set_mode`, `usage` | Only the owner can change the contract. Prior versions retain their history. |
| Assign and inspect | `assign`, `get_run`, `list_runs`, `changes_since`, `status` | A cursor is local to a project. Assignment never launches a provider. |
| Reserve and attempt | `dispatch` | Supply an immutable Action, current authority and a one-shot adapter. Session creation, launch, steer, Stop and interactive replies share this path. |
| Reconcile | `reconcile`, `receipt`, `reject`, `finish`, `reconcile_checkpoint` | Reading an uncertain action never resends it. A definitive reply requires exact correlation. |
| Identify a deliverable | `register_artifact`, `inspect_artifact` | Bind an output digest and size to a completed task and its exact execution. Reject unsafe paths, stale producers and changed claims. The receipt alone cannot prove authorship, test success or permission to publish. |

The internal `submit` hook runs trusted bookkeeping on the worker. It must never receive arbitrary model code. A caller string grants no authority. Artifact registration is available to trusted callers through the API. This phase has no automatic packaging or delivery workflow.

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

Keep all execution state private. Back up the profile before testing. New lifecycle events extend schema 2 and older engineering readers may refuse a profile written by this revision. Never clear a ledger to bypass an integrity error. Retain the profile for examination.

## Engineering checks

Run from a disposable Git export with system Python and a disposable profile. The native exercise requires a working GTK session and uses a simulated transport. Run installed CLI integration separately.

```sh
/usr/bin/python3 -B -m unittest -q test_orchestration_*.py test_ledger_idle.py
dbus-run-session -- /usr/bin/python3 -B smoke_orchestration.py
```

Inspect actual transport calls, workflow records, one-shot decisions and replayed effects. Measure UI timer gaps separately from dispatch time. Repeat with two independent workers, changed limits, lost replies, an unbound creation, a replaced transport and a stale idle result. Retain the [acceptance checklist](RELEASE_ACCEPTANCE.md) and [recovery comparisons](RECOVERY_GUARANTEES.md).
