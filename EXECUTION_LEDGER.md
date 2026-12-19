# Phase 4.1 · Objective contracts and execution records

The owner accepted [Phase 4.3](ORCHESTRATION.md#phase-43-acceptance) at `97bbea7` following Phase 3 at `e9816ae`. Linux v1.1.0 remains the release reference. The owner accepted the Phase 4.1 ledger at `1e32bc0`. [Phase 4.2](INTERNAL_API.md) connects both desktop callers through an asynchronous worker. The interface remains local to the application. See the [project library](ORCHESTRATION.md) for the acceptance record and contract template.

## Trust boundary

A trusted local adapter supplies the authenticated caller, owner-approved contract, canonical project and worktree, immutable input references and live supervision checks. A caller name is an identifier. It cannot authenticate an external client. Never expose this interface directly to a model. A parent run groups work and confers no authority. The accepted supervision rules still decide whether a particular operation is permitted.

- Register a new objective at version 1. Only the owner can amend, pause, resume or revoke it. Preserve the original objective, workspace, owner and earlier versions. Criteria are numbered in order within each version. An amendment prevents new launches, steering and replies under an earlier version.
- Create an assignment once with a stable run ID, before the runtime returns thread or turn IDs. Each run consumes one lifetime assignment. A replacement requires a new assignment. Depth and elapsed time are checked against the original start and parent chain. The same objective retains its spending across amendments and restarts.
- Pass an opaque immutable input revision to each action. The transport adapter must bind it to the exact submitted input. Changing that input requires a new revision. If the original input is unavailable, the adapter must withhold dispatch. The ledger cannot compare two bodies hidden behind a reused reference.
- Keep the private owner specification in the contract table. Exclude runtime prompts, tool arguments, answers, patch contents, credentials, raw events and request-body hashes from all ledger inputs. The change feed carries identities and state transitions. Treat it as private. Diagnostic replay has no path to dispatch.
- Use a newly minted UUID per live connection. A numeric request ID and a textual one are distinct. A response is bound to the connection, request, exact decision and revision. A recorded response can never grant permission on reconnection.

## Dispatch and recovery

The caller queues an immutable action, then requests dispatch explicitly. The adapter supplies a pure, synchronous `authorise(run, action, contract)` check based on current evidence. No RPC or UI waits belong inside this check. The SQLite writer transaction validates scope, checks limits, reserves the intended effect and commits before the transport or task adapter is called. Only that claimant can send.

| Last durable observation | Recovery |
| --- | --- |
| Queued | No send was reserved. Require the original input and a new supervision check. |
| Superseded | An unsent decision was replaced atomically. Its original ID stays retired and a stale callback cannot send. |
| Reserved | Delivery is uncertain, including a crash immediately before I/O. |
| Dispatched | The local call returned. Remote delivery remains uncertain. |
| Uncertain | An exception interrupted delivery. Never infer refusal from elapsed time. |
| Confirmed | Return the already observed effect without executing again. |
| Rejected | Preserve a definitive correlated refusal. A transport exception alone is insufficient. |

A definitively rejected Stop allows a new Stop with a different action ID and input revision on the same running turn. The adapter must freshly verify the target when authorising it, even if delegation has been revoked. Every earlier receipt remains available. A pending or confirmed Stop prevents another attempt.

A worker veto before reservation records `withheld` for the exact queued reply under the writer lock. A veto after reservation requires the original adapter to confirm no attempt, recorded as `withdrawn`. Both retire that action ID as `superseded`. Preserve the same run and typed request on the original connection. A fresh choice requires a new action ID and fresh authorisation. A competing reservation, an uncertain send or a missing receipt cannot prove non-delivery. Older readers that do not understand `withheld` must refuse the history.

A queued Accept can yield to Decline, Cancel, Deny or automatic rejection. An unsent answer can yield to Skip or rejection. The replacement must target the same caller, run, thread, turn, connection and typed request ID. It requires its own current authorisation. A reservation wins against a later replacement even if delivery times out or the server ultimately refuses the reply.

The `state` field describes current eligibility. Both `status` and `reconcile` expose the most recent event for that exact action in `last_event`. For a reply in state `superseded`, the event distinguishes a preflight veto (`withheld`), proven non-delivery after reservation (`withdrawn`) and direct replacement by a safer decision (`superseded`). A later action for the same request has its own history.

Inspect `status` for the action and its last event, `get_run` for the execution, `usage` for objective-wide reservations and `changes_since` for ordered recovery. The cursor is project-local. Resolve an outstanding action only with its exact correlated receipt or definitive refusal. Running work in the same conversation alone cannot establish attribution. When correlation is unavailable, leave the action uncertain. At-most-once dispatch can sacrifice progress if the process died before the write.

Session creation and launch are separate actions. An unlaunched session can release its reservation only with fresh idle verification. A Stop reply leaves the run occupied until a verified exact terminal observation. Independent supervision must resolve contradictory evidence before calling `finish`. Legitimate automatic checkpoints require an original task, exact terminal execution and permission to save. A trace or attempted mutation is insufficient. Read back the stable entry ID, task, thread, turn and workspace from the private workflow store. Only the origin workspace may omit its workspace field. Reconciliation never saves or recreates a checkpoint. A receipt describes what was verified at that time and does not attest that an entry still exists.

## Limits and storage

The contract sets an objective ceiling of 1–100 concurrent runs, default four. A lower supplied project ceiling spans objectives in this ledger. Starting, ready and running executions occupy worktrees. The caller remains responsible for machine-wide capacity, repository isolation and provider policy. Usage reservations are non-negative integer units with a common owner-defined meaning per objective. The default allowance is zero. Reservations are conservative and never automatically refunded. They do not represent measured provider charges. Time limits govern admission. No background process stops running work on expiry.

Supply a trusted application data root outside any checkout. The database lives under `executions/<project hash>/ledger.sqlite3` with owner-only directories and file permissions. SQLite transactions use full synchronisation. Missing databases in known project directories, schema drift, wrong project scope and unsafe storage fail closed. Keep this state private and back it up with the profile. Losing the whole profile also loses deduplication evidence. Linux file permissions provide isolation, without encryption or protection against other code running as the owner.

Schema 2 preserves existing action IDs and receipts. Reading a schema 1 database leaves it untouched. Its first successful write upgrades the action tables within the same transaction. Treat an upgraded profile as incompatible with the earlier engineering build.

Before reading state or reserving dispatch, Workbench checks the ordered changes against contract versions, execution identities, action transitions, targets, slot ownership and usage. Contradictory records raise `InconsistentLedger` before supervision or transport. Preserve the affected database for reconciliation. Never repair it by clearing reservations. The check detects internal disagreement and cannot authenticate a consistently replaced history. A previously accepted entry that records a reservation at or after expiry requires reconciliation, including when an older writer sampled its clock after a slow callback.

### Historical admission

Each writer replays the ordered changes under the same lock used to admit the next action. Live and historical decisions share the rules in `ledger_admission.py`. Replay reconstructs the contract in force at each assignment, the parent chain, lifetime assignment count and reserved units. Every version uses the original start time. A tighter amendment governs subsequent work. An exact Stop or a verified checkpoint remains possible after expiry. A grant that crosses the deadline during supervision cannot reserve new work.

Reserve a worktree and any known conversation before sending. Carry the same slot from session creation through launch. A correlated refusal, verified retirement or verified terminal observation releases the slot. The original thread and turn pair remains claimed. Historical worktrees need no filesystem access.

Schemas 1 and 2 record the lower of the objective and supplied project ceilings. Replay always enforces the objective limit. A recorded ceiling below that limit also proves a project-wide limit at that reservation. When the two values match, the historical record cannot distinguish a higher external ceiling from an equal one or an omitted one. Live admission always enforces any supplied project limit.

For repeated reads only, each store may retain a SHA-256 digest of a successfully checked SQLite image up to 8 MiB. Schema, project and file checks still run. A changed image, a larger store or unavailable serialisation triggers full validation. No digest persists on disk. Every write replays the history regardless of earlier reads. Reading and hashing still scales with image size. Keep validation off the GTK event loop during desktop integration.

## Phase 4.3 attempt history

Within an owner plan the stable unit of work is the objective and its numbered criterion. A replacement has a new run and assignment ID and names the latest predecessor. Changing the caller, display label, transcript or worktree never resets the history. Amendments may adjust limits, but the plan pins the numbered criteria, deliverables, baseline and dependency graph.

- Each initial assignment requires verified prerequisites. An unfinished criterion can have only one current attempt. The parent chain cannot delegate back to its own criterion.
- A verified failure can lead to a correction. Record the hypothesis, expected effect, input revision and remedy. Compare remedies across the full criterion history using Unicode normalisation, case folding and collapsed spaces. A repeated remedy needs a separate, fresh progress receipt attached to the immediately preceding failed result. Different wording alone cannot establish semantic progress. Trusted adapters must use stable remedy identifiers and verify the underlying observations.
- A confirmed transient problem can lead to an exact retry of the same input and remedy. A rejected start or verified retirement can be assessed as transient. A timeout, uncertain send, unattributed idle or abandoned session cannot establish a retryable failure. A dispute blocks its dependants until the owner supplies a new, conclusive receipt.
- Every admitted attempt spends one lifetime assignment. Corrections and retries also spend separate objective-wide allowances. A new receipt never refunds an allowance. The plan explains which limit needs an owner decision. Only a new owner contract revision can raise that limit. Stop and checkpoint protections remain in force.
- Assessment references describe independent observations. The ledger cannot establish the truth of an external claim or the equivalence of two free-text remedies. An artifact reference in an assessment confers no ownership or release rights. Check the separate artifact receipt before relying on its bytes.

The first successful plan definition adds schema 3 in the same transaction. A failed transaction leaves the earlier schema intact. Existing manual histories remain readable. Older readers must refuse schema 3. Each plan, planned assignment, subsequent amendment and assessment is paired with one ordered change and a checksum over the record and its immutable scope. Reconstruct the plan in event order using the same dependency, assessment and budget rules as live admission. A checksum detects accidental edits. It cannot authenticate an entire rewritten database.

## Verification

Run the focused suites with system Python from the source tree.

```sh
/usr/bin/python3 -B -m unittest -v test_objective_contract test_execution_ledger test_ledger_storage test_ledger_crash test_ledger_lifetime test_ledger_integrity test_ledger_admission test_ledger_idle
```

The crash suite ends disposable child processes abruptly and reads an independent transport witness or the real task store. Repeat with two processes claiming one action and two competing for the final slot. Run the comparisons in the [acceptance checklist](RELEASE_ACCEPTANCE.md) separately. Passing these tests establishes the storage and adapter contract. See the [desktop comparisons](INTERNAL_API.md#engineering-checks) and the [cycle acceptance exercise](ORCHESTRATION.md#phase-43-acceptance-plan).
