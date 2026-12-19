# Recovery guarantees

Use this register before changing execution supervision, saved history, approvals or agent activity. Each row identifies a failure that has a permanent test. For a new defect, first reproduce it on the reported build with a control case. Record the first failing version only when an earlier version passed the same test. Keep the original fixture when adding neighbouring cases.

## Phase 4.3 planned attempts

The owner defines prerequisites once. After a failed build, changing the assignee, alternating earlier remedies or restarting cannot authorise an extra attempt. A missing or disputed result pauses dependent criteria. A confirmed result and the remaining allowances survive a handover. Check the [shared rules](cycle_policy.py) against the [policy tests](test_cycle_policy.py), [process and storage tests](test_cycle_integrity.py), [worker races](test_cycle_api.py) and [desktop comparison](test_cycle_desktop.py). Preserve the existing launch benchmark unchanged.

## Architectural guarantees

Each independent review starts with this table. Each row describes an observable result, shared code that enforces it and the point at which the operator can act. Keep the IDs stable across releases.

| ID | Rule | Where to check |
| --- | --- | --- |
| G01 | A matching request is execution evidence even after resolution. Require Recheck after renewed activity makes a launch reply ambiguous. Foreground and background recovery must verify execution independently of activity size or task linkage. A fresh, matching idle observation releases the workspace. Incomplete active recovery permits only exact Stop and Recheck. | [ExecutionFlow](execution_flow.py), `inspect_execution_history` in [reconciliation.py](reconciliation.py), [supervision.py](supervision.py) and the two UI adapters |
| G02 | Apply equivalent launch and live operation evidence before any approval. Validate live item ownership before rendering, caching or enabling decisions. Bind decisions to their operation type and exact command and directory or current patch. Revalidate on click in both supervisors. Fresh verification can settle conflicting item evidence. Contradictory pending request content permanently retires that RPC ID for the connection. Require explicit complete activity and matching thread, turn and item identities for a recovered checkpoint. A missing list is unknown. An explicit full empty list can establish zero activity. | `validate_item`, `validate_activity` and `complete_activity` in [execution_evidence.py](execution_evidence.py), [session_history.py](session_history.py), [workflow_ui.py](workflow_ui.py) and Agents |
| G03 | A retry reads details only for the confirmed original assignment. Withhold superseded handovers and preserve the task link for manual review. Never resend a prompt. | `request_turn_page` and `AgentPool.retry_checkpoint` |
| G04 | Recognise a competing writer only for the target of the failed resume. Keep uncertain work locked and retry manually after the other client releases the conversation. | `writer_resume_error` in [session_controller.py](session_controller.py), foreground Retry and agent Recheck |
| G05 | Retrying details can replace the selected placeholder only. Pagination must preserve message order. | `HistoryPager` and `Workbench.render_history` |
| G06 | Replaying identical work preserves visible operations, failures, totals and omission counts within the tracking budget. | `TurnActivity` in [agent_activity.py](agent_activity.py) |
| G07 | Bound activity previews, prioritise recent failures and make omissions visible. | `AgentPool.preview` and [agent_inspector.py](agent_inspector.py) |

## Defect register

The first observed version is evidence of a failure by that version. A regression requires a passing control on an earlier build. Keep the historical rows even when a finding reopens. The correction column identifies the candidate containing the change. Independent sign-off belongs in the review handover.

| ID | Rule | Evidence and cause | Correction |
| --- | --- | --- | --- |
| D01 | G01 | Background recovery at 2,049 items passed in 1.0.12 and failed in 1.0.13 after smaller batches exhausted 256 reads. The 6,145-item and 9 MiB cases already failed in 1.0.12. | 1.0.15 separated detail limits from lifecycle confirmation. |
| D02 | G01 | With no linked task, losing the Stop reply after completion exposed the same 2,049-item regression from 1.0.13. The oversized reply failed by 1.0.12. Fallback depended on checkpoint capture. | 1.0.16 removed the task-dependent fallback switch. |
| D03 | G02 | Injected foreign inline activity and missing details entered delegated handovers as early as 0.6.0. Main chat also accepted foreign items in 1.0.15. Normal paged replies rejected them. | 1.0.16 validates the full batch before using any items. |
| D04 | G03 | 1.0.15 introduced passive retries. They checked ownership after reading the newer turn. The earlier test checked only what was saved. | 1.0.16 checks before reading and again after paging. Confirmed supersession persists across restarts. |
| D05 | G04 | Agents displayed a generic writer failure by 1.0.12. Main chat gained exact writer handling in 1.0.15. | 1.0.16 shares the exact detector and retains Recheck. |
| D06 | G05 | 1.0.14 reused the position of a retried notice for older pages after 15 new turns. | 1.0.15 separated the insertion positions. |
| D07 | G06 | Replay hid a failed command in 1.0.14 after passing in 1.0.13. Omission counts were already unstable in 1.0.12. | 1.0.15 deduplicates retired operation identities. |
| D08 | G07 | Previews silently dropped command 101 and path 81 by 1.0.12. | 1.0.15 labels partial results and prioritises failures. |
| D09 | G01, G02 | Main chat can restore steering and pending decisions with incomplete active history. `Workbench.open_thread` treats only a failed detail read as limited. A metadata-only lookup or inline turn without `items` can bypass that flag. | Independently closed on 1.0.17. Require `complete_activity` for the matching active turn on every resume path. Preserve exact Stop and Recheck while fetching missing details, regardless of task linkage. |
| D10 | G02 | A live item can contradict the thread or turn in its envelope. In 1.0.16 `TurnActivity.event` rejects it, but both supervisors still process the message, command and file preview. A matching outer request can then offer the wrong patch for approval. | 1.0.17 passed the original checks. A reused ID still allowed a file change to restore a command. 1.0.18 also checks the active operation and complete details. Check nested ownership before preview updates, buffering, replay, rendering or caching in `Workbench.handle_message` and `AgentPool.message`. Invalidate ambiguous reviews until a matching revision is verified. |
| D11 | G03 | Main chat's Retry checkpoint reads the newest turn's items before checking whether the pending task still owns the head. Revalidating page one can repeat that read. The stale checkpoint is withheld. | Independently closed on 1.0.17. For an idle checkpoint retry in `Workbench.open_thread`, verify ownership from headers before fetching any details. Keep ordinary transcript loading separate. |
| D12 | G01, G03 | A new turn arriving during an agent checkpoint retry invalidates the read. `AgentPool.retry_checkpoint.current` clears the ticket without refreshing the disabled Recheck button. The workspace stays locked. | Independently closed on 1.0.17. Refresh actions when the matching ticket is retired for a still registered job. Discard stale results without changing a newer ticket or granting control of the new turn. |
| D13 | G02 | A command or directory mismatch arriving after the request updated the cache without changing the pending approval. The old callbacks accepted it on 1.0.16 and 1.0.17. | 1.0.18 binds the requested operation, retires contradicted buttons and repeats the shared preview check on click. |
| D14 | G02 | A repeat with a different command, directory, item ID or method was discarded before either adapter compared the content. The old button could approve an ambiguous request. | The [supervision branch](SUPERVISION.md) binds requests in the shared connection ledger before buffering. Independently closed on architecture commit `2348389`. Repeat for release. |
| D15 | G01, G03 | A request preceded idle, renewed activity and a delayed reply for the same turn. Chat passed these orders on `a275a4b` and regressed on `2348389`. Agents already failed on `8a5385e`. | Record execution identity before filtering decisions, even if the resolution preceded the request in Agents. Require fresh verification. Keep initial idle and uninterrupted launches as controls. |
| D16 | G02 | Activity saw the operation in the launch reply, but approval checks only saw live notices. The same injected command, directory, type and completion conflicts failed on all three reviewed builds. Introduction unknown. | Stage launch evidence once. Validate later start snapshots through the same path and retain uncertainty across eviction. Only fresh matching verification can settle a dispute. Protect newer patches and stale controls. |
| D17 | G02 | An in-flight read could overwrite live patch B with stale A. The operation check compared the file type after replacing the revision. | Phase 2.3 compares exact immutable revisions before replacement, keeps conflicts across reads and applies resume notices once in order. |
| D18 | G02 | Completed file operations exhausted 512 preview slots. A separate path ignored a fresh completion for a pinned patch after a failed read. | Phase 2.3 frees payloads. Phase 2.4 retires the exact completed revision even if it never became actionable. Test late active replay and a racing older completion separately. |
| D19 | G02 | When retention filled, the click guard rejected a command that still looked actionable. | Refresh requests without item evidence at the transition. Show why acceptance is unavailable, preserve decline and keep observed commands usable. |
| D22 | G02 | Conflict retirement skipped the trace hook on the direct rejection path. | Record both transport paths after reservation. Match each conflict to its one rejection even when dispatch fails. |
| D23 | G02, G03 | General execution capability at frame boundaries did not describe the exact write. | Match task, activity, thread, turn and outcome to authorisation at capture and to the assignment before dispatch or at launch. Apply the same check to a delayed Stop reply. Match a refresh to its original saved record. |
| D24 | Replay | A null document was treated as omission of the expectations argument. | Use an explicit sentinel for absence and require a complete array for a supplied oracle. |
| D25 | G02 | Two valid question actions were represented by the same class. | Distinguish answer and skip while omitting all answer content. |
| D26 | G02 | A queued callback lost its originating job after request retirement. | Use the original question card and job. Never apply a stale callback to a replacement. |
| D27 | G02 | A response could agree with an available action while contradicting the actual click. | Check every user choice against the selected request, permission, ledger reservation and matching attempt. Check automatic refusals separately. |
| D28 | G02, G03 | The entry check conflated interactive assignment with ownership of a recovered result. | Require exact persisted task, thread and turn evidence for a resumed Chat turn without a live assignment. Verify terminal eligibility separately. Never grant interaction from task ownership. |
| D29 | G01 | A Stop attempt occupied the run's only slot after a definitive refusal. | Retain the refused receipt. Require a new attempt and fresh supervision of the exact running turn, including after revocation. |
| D30 | G02 | The queued intention and the irreversible reply reservation shared a lifetime. | Atomically supersede only the scoped unsent decision with a refusal. Preserve the original ID and one-shot dispatch. |
| D31 | Ledger integrity | Storage checks accepted inconsistent dispatch states or understated reservations. | Replay each assignment and reservation against the rules in force at that point. Check scope, identity, lifetime, capacity, worktree and conversation ownership, releases, units and receipts before acting. |
| D32 | Artifact ownership | Recovery released a later worker's slot and erased the practical effect of its worktree use. | Consult launch reservations before and after hashing. An idle observation without a verified outcome cannot return authorship to a previous worker. |
| D33 | Decision lifetime | A queued, obsolete reply blocked the next explicit selection. | Retire the exact unreserved intent atomically. Preserve request ownership, reservations, uncertain sends and concurrent winners. |
| D34 | Worktree eligibility | The approved Git identity could change between worker validation and transport. | Repeat Git validation on the worker and check for intervening changes at the final UI send for session creation and launch. |
| D35 | Concurrent worktrees | A peer agent on a packed branch recreated a shared directory and blocked a valid launch. | Extend the watch and verify the approved branch on the worker. Check UI authority again under the original reservation before any send. |
| D36 | Decision diagnostics | The status summary lost the cause of a reply's retirement. | Match the last event for the exact action in the ordered ledger before and after reopening. Keep the retired state. |
| D37 | Owner authority | Pending callbacks could send after withdrawal | Hold both UI hops and change authority. Compare Stop and unchanged controls. |
| D38 | Amendment | Unsent work blocked a successor | Reopen after amendment. Replace only unreserved attempts without refunds. |
| D39 | Client lease | Queued session conflicted after reconnect | Fence the old client and retry explicitly. Require one session. |
| D40 | Action identity | Collisions consumed a correction | Race identical and distinct IDs. Count sends and debits. |
| D41 | Baseline | Chat withheld an exact Git pin | Compare exact, incorrect and changed heads across callers. |
| D42 | Identifiers | Derived IDs could exceed the supported length | Exercise both sides of each prefix limit. |
| D43 | Usage | Desktop prompts lacked an explicit charge | Compare metered, free, omitted and exhausted costs after reopening. |
| D44 | Concurrent worktrees | A second unrelated event blocked a valid launch. | Classify all batches. Preserve vetoes for target changes, overflow and lost watches. |
| D45 | Scheduled dispatch | Checks crossed the owner deadline before transport. | Cross expiry on the last live and refreshed Git checks. Require no send. |
| D46 | Incremental costs | A lower ceiling excluded zero-cost work. | Preserve historical spending and compare both callers with direct admission. |
| D47 | Schedule identity | Duplicate task IDs made assignment ownership ambiguous. | Reject duplicate task IDs before saving a queue. Preserve distinct tasks sharing a thread. |

## Supervision branch

The 1.0.18 independent reviewer closed D10 and D13. D14 exercises a separate path under G02. The developer used the same 120 cases in `packaging/check_request_replay.py` on the trusted 1.0.18 archive and the architecture branch. Both builds use the same version string. Identify builds by revision and archive digest.

| D14 delivery | 1.0.18 baseline | Architecture branch |
| --- | ---: | ---: |
| During ordinary interaction | 8/40 | 40/40 |
| Pending before Recheck, repeated during verification | 8/40 | 40/40 |
| Both deliveries during verification | 8/40 | 40/40 |
| Native buttons, two separate controls per supervisor | 2/4 | 4/4 |

All 24 identical controls remained answerable once. All 96 conflicting cases on the branch withheld acceptance. These are deliberately injected requests to a mock transport. There was no live approval. The introduction version is unknown. For shared execution and decision tests see [the design](SUPERVISION.md). These results are developer evidence only.

## Phase two event ordering

Use the same mock callbacks and temporary profiles with both revisions.
Phase one is `a275a4b`. Phase two is the architecture branch containing
`execution_flow.py`. Both use the 1.0.18 version string. These are
developer comparisons, separate from independent release verification.

| G01, G02 and G03 checks | Phase one | Phase two |
| --- | ---: | ---: |
| Paired launch, reconnect and decision ordering | 320/320 | 320/320 |
| Acknowledgement scope, malformed or duplicate items | 8/16 | 16/16 |
| Completion before a rejected start reply | 2/4 | 4/4 |
| New activity before acknowledgement, active or terminal reply | 4/8 | 8/8 |
| Initial idle followed by normal launch | 4/4 | 4/4 |
| Old history callbacks during a later check | 0/4 | 4/4 |

The first group has 80 ordered traces across both supervisors and both
task modes, giving 2,784 intermediate observations. The other 36 cases
inject individual adverse conditions and matched controls. A stale callback
is invoked directly, bypassing normal transport filtering. This checks the
controller boundary and does not establish the frequency of such events in
the installed CLI. The first failing release is unknown.

Keep the original 48 recovery comparisons, the 38 D09–D12 checks, 76 D10
and D13 checks, and all 120 D14 cases as separate acceptance groups.
The four groups passed on each architecture snapshot using the candidate's
runners. The independent reviewer subsequently closed D14 on `2348389`.

## Phase 2.1 execution evidence consistency

Keep the two launch suites separate from the original comparisons. All
revisions use the 1.0.18 version string. Pin the Git revision and archive
digest. The first three columns are independent results. The last column
records developer checks on the Phase 2.1 source.

| Controller fixture | Main `8a5385e` | Phase 1 `a275a4b` | Phase 2 `2348389` | Phase 2.1 |
| --- | ---: | ---: | ---: | ---: |
| D15 request first, including resolved | 8/16 | 8/16 | 0/16 | 16/16 |
| D15 start first | 4/8 | 4/8 | 8/8 | 8/8 |
| D15 initial idle or uninterrupted | 16/16 | 16/16 | 16/16 | 16/16 |
| D16 inline launch items | 8/40 | 8/40 | 8/40 | 40/40 |
| D16 matching notification fixtures | 40/40 | 40/40 | 40/40 | 40/40 |

Run `/usr/bin/python3 -B -m unittest test_launch_consistency test_execution_flow`.
The [controller suite](test_launch_consistency.py) crosses both supervisors
with both task modes. Its 40 D15 cases include eight follow-up verifications
where Stop must target only the replacement. Its 80 D16 cases include 32
follow-ups where stale clicks stay inert and one fresh approval succeeds.
These are mock responses and deliberately ordered events. They do not
establish how often these events occur with a live provider.

The [core tests](test_execution_flow.py) also cover four request methods,
system errors, scoped evidence, summary and completed items, delayed patches,
and eviction at the 512-entry cache boundary. Keep the [GTK cases](smoke_ui.py)
for the replacement Stop target and old and current buttons in both panels.
Independent review confirmed the original cases and reopened both IDs on additional event orders.

## Phase 2.2 evidence ingestion and retention

The [fixed benchmark](test_launch_boundaries.py) reproduces the 544 independent cases from the review of `5149b41`. Its fixture crosses Chat and Agents, with and without an assigned task. The original launch tests, native smoke checks and long-turn tests remain separate. Keep this matrix fixed and add new controls outside it. Compare each named result before rounding or adding totals.

| Rule and observation | Main `8a5385e` | Phase 2 `2348389` | Phase 2.1 `5149b41` | Phase 2.2 developer run |
| --- | ---: | ---: | ---: | ---: |
| D15 activity order and Stop target | 160/256 | 128/256 | 224/256 | 256/256 |
| D16 approval and notification orders | 144/240 | 144/240 | 192/240 | 240/240 |
| D16 retained and reintroduced identities | 26/48 | 24/48 | 40/48 | 48/48 |
| Total | 330/544 | 296/544 | 456/544 | 544/544 |

The first three columns are independent results. In the developer comparison the same driver reproduced every recorded outcome on `5149b41`. All 88 previous failures also occurred on the two older controls. The 32 activity failures were in Agents. The 48 late snapshot failures and eight eviction failures affected both supervisors. These are deliberately ordered, synthetic cases with mock transport. The figures measure coverage of those scenarios, not production incidence.

- **G01 and G03.** Resolve a thread-scoped request before its delayed arrival. Test four request types with idle or error followed by renewed activity. Prevent stale interruption, release and checkpoint attribution. Recheck must target only the replacement. Keep initial-idle controls.
- **G02.** Permute request, acknowledgement and item or turn notification. Check the current and detached callbacks against exact and conflicting command, directory, type and completion evidence. Only fresh verified controls may answer a dispute once.
- **G02 retention.** Test 511 and 512 intervening items with and without replay. Separately exhaust the marker set, retain pinned approvals and recover actions through fresh, matching history in [extended tests](test_evidence_retention.py).

Run `/usr/bin/python3 -IB test_launch_boundaries.py` from the checkout or extracted source. The driver checks a digest of the sorted case names and all three counts. Use the [acceptance procedure](RELEASE_ACCEPTANCE.md#linux-commands) for archive comparisons. Developer results do not close findings.

## Phase 2.3 file revision integrity and preview retention

The independent review closed D15 and D16 on `6b77ef8`. The two new findings also occurred on `5149b41`. Neither has a known passing earlier revision. The same independent driver runs against both pinned Git trees with isolated sessions, schema-checked synthetic events and mock replies. Compare named cases, callback effects and checkpoint ownership. Store case-level output privately.

| Suite | Phase 2.2 control | Phase 2.3 developer |
| --- | ---: | ---: |
| Fixed D15 and D16 benchmark | 544/544 | 544/544 |
| D17 established turn, inline and paged | 32/48 | 48/48 |
| D17 after launch | 16/24 | 24/24 |
| D17 rejected Stop and pending preview | 20/28 | 28/28 |
| D18 file capacity and command controls | 32/48 | 48/48 |
| Replacement and Stop ordering | 128/128 | 128/128 |
| Explicit revision order | 48/48 | 48/48 |
| Evidence saturation | 48/48 | 48/48 |
| Live file notifications | 16/16 | 16/16 |
| Separate exploratory total | 340/388 | 388/388 |

The [revision tests](test_file_revisions.py) cover failed and incomplete reads, a new item and a repeated turn start during the same read, conflicting retries, retention limits, terminal replay and request resolution after completion. The [GTK tests](smoke_ui.py) exercise detached and freshly rendered buttons in both panels. No real operation is authorised. Review the [shared rules](SUPERVISION.md#file-revisions-during-verification) before changing cache bounds or approval handling. Developer results require independent verification.

## Phase 2.4 operation lifecycle finality

The independent review of `9c50d7c` closed D17 and confirmed that capacity recovered at 512 previews. It reopened D18 because an operation with a pinned patch could reappear after fresh history confirmed completion. D19 affected the command button at the retirement limit. Both findings also occurred on `6b77ef8`. The first affected revision is unknown.

| Separate suites and lifecycle groups | Phase 2.3 control | Phase 2.4 developer |
| --- | ---: | ---: |
| Fixed benchmark | 544/544 | 544/544 |
| Previous exploratory suite | 388/388 | 388/388 |
| Completion after failed verification | 20/32 | 32/32 |
| Completion after retry | 24/48 | 48/48 |
| Completion racing a new patch | 12/12 | 12/12 |
| Retirement limit and command controls | 12/16 | 16/16 |
| Resolution order | 16/16 | 16/16 |
| Revision retries | 192/192 | 192/192 |
| Mixed notification sources | 16/16 | 16/16 |
| Retired identity replay | 48/48 | 48/48 |
| Separate lifecycle suite total | 340/380 | 380/380 |

Compare the same named cases and simulated callback effects on both revisions. All 1,272 previously passing cases retained their recorded effects. The [policy tests](test_file_revisions.py) cover exact and stale completions, fresh disputes, request resolution, overflow and reset. The [native tests](smoke_ui.py) check both supervisors with detached and current buttons. Expect zero accepts for ended work and exactly one decline. These developer results require independent verification before sign-off.

### Independent review of Phase 2.4

The reviewer verified and closed D18 and D19 on `59f7e65`. All three suites above passed. A separate set of 296 checks improved from 112 passes on `9c50d7c` to 296 on `59f7e65`. These included retention warnings, one-shot decline, pending approvals for unrelated operations and replay after resolution. Preserve these cases separately. The Linux 1.1.0 candidate has its own build and acceptance record.

## Accepted Linux reference

On 19 December 2026 the owner accepted [Linux v1.3.0](https://github.com/Keeladin/codex-workbench/releases/tag/v1.3.0) at `68a81ae1209d1a20be56d41cb817b7145231a137`. All 68 checks passed, including the desktop upgrade. All 77 installed files matched the package. The three published assets matched the reviewed files after download. Rebuild from the tag to preserve the packaging inputs. D51 is closed. Large input checks can delay Stop (D50). D20 and D21 remain deferred.

| Artifact | SHA-256 |
| --- | --- |
| `SHA256SUMS` | `7706b60b53fed451a4b5199dfe80921f5e541d6fae6a7fde3fe2456aff09b5be` |
| `codex-workbench-1.3.0.tar.gz` | `65e8c884a0f3fdad3636221b4063b71414fa1703d8a32f2a30442ebe905a770f` |
| `codex-workbench_1.3.0_all.deb` | `22f6d978837b114cffdaa2689cc8b091fd44cf4b35ad84fc4e1cde486a93bf9f` |

### Previous Linux reference · v1.2.0

On 19 December 2026 the owner accepted Linux v1.2.0 at `fbbf399297c8d1d84b509d79559a8e077b7e71de` on Ubuntu 26.04.1 LTS with GNOME Wayland and Codex CLI 0.178.0. Pin this exact revision for rebuilds. Later documentation changes affect package hashes.

Independent review passed 67 of 68 checks. The upgrade from v1.1.0 matched all 74 package files and passed dependency checks. The owner confirmed ordinary GNOME launch, dock and application icons, account access, workspaces, saved conversations and normal Chat and Agent operation. This completed installation lifecycle check 67 and brought the total to 68 of 68. No blockers were recorded. D20 and D21 remain deferred.

| Artifact | SHA-256 |
| --- | --- |
| `codex-workbench_1.2.0_all.deb` | `fe2b9830803230bf97478264ba88b39a3a609b7694d37fec8f8aa467e32aaad2` |
| `codex-workbench-1.2.0.tar.gz` | `a0a6ccf09a2c7972d3955b357af0adc88390ca61825efc219571f70fe296d73b` |

### Previous Linux reference · v1.1.0

On 18 December 2026 the owner accepted [v1.1.0](https://github.com/Keeladin/codex-workbench/releases/tag/v1.1.0) for Ubuntu 26.04.1 LTS, GNOME Wayland and Codex CLI 0.178.0. Pin `190521efee898fe52fdac39049687a6f4ab19eff` for v1.1.0 comparisons. The merge into main preserves the roadmap, which changes the packaging inputs. Use the tagged archive for reproducible rebuilds.

| Acceptance evidence | Verified result |
| --- | --- |
| Independent release checklist | 67 passed, zero failed, blocked or unrun. Includes all 15 previously blocked and 31 previously incomplete checks. |
| Packaging and installation | 55 installed files and modes matched. Reproducible archive, desktop launcher, upgrade, reinstall, removal and saved user state passed. Owner confirmed ordinary desktop use. |
| Offline, native, protocol | 209 offline tests, 88 native GTK checks on each of two runs, 43 CLI loopback checks and 15 distribution tests passed. |
| Supervision | 544 fixed cases and separate 388, 380 and 296 case suites passed. Recorded effects matched the engineering control. |
| Additional comparisons | 48 recovery comparisons on both controls, 38 recovery cases, 76 approval checks and 120 request replay checks passed. |

Counts overlap. Retain the independent expectations and prior passing effects. Store raw traces, individual results and diagnostic data privately.

| Artifact | SHA-256 |
| --- | --- |
| `SHA256SUMS` | `e9808eed00441771d59e9f26b32bf9959a52d04aa626445ee66812ef687cdc0a` |
| `codex-workbench-1.1.0.tar.gz` | `18a2c152e09daee203e3ec73eb6a3fedd10d1149a6814a4a3868f24273806523` |
| `codex-workbench_1.1.0_all.deb` | `5dcc35db66f0172f83e4022d132fcbbd340c727579bcc0702e73c56bd2d4d5d2` |

D20 stays with the packaging maintainer for the next documentation pass. Use the source archive for missing references. D21 stays with the Linux desktop maintainer for the next maintenance build. One optional self-test crashed during GTK icon lookup. Ten repeats and five normal starts passed. The cause is unknown. Retest ordinary startup and the mandatory GTK suite if it recurs. Escalate a failure in normal use or a required check.

## Verification matrix

### Phase 5.1 scheduled assignments

Review of `9f43fce` identified two required corrections and one exploratory defect. Run `test_assignment_queue` on Git, rebuilt source and Debian modules. Compare the reservation history with actual transport calls after expiry, including the second callback following Git refresh. Compare paid and free work under limits above, equal to and below historical charges. Confirm task uniqueness on submission and reload. Keep the 25-assignment workload, crash, contention and monitor controls.

### Phase 4.3 corrective checks

Review of `3dc6df2` placed six acceptance issues on hold. D42 is exploratory. Keep independent closure separate from developer checks.

| Tests | Required evidence |
| --- | --- |
| test_cycle_desktop | D39 live peer cannot displace a queued client, D41 exact writable Chat pin, D44 target versus unrelated changes in later batches |
| test_cycle_desktop | D37 no send after revocation, D39 one creation, D41 exact pin, D42 controlled rejection, D43 durable prompt units |
| test_cycle_policy | D38 amended history without refunds, D40 conflicting ID without a second assignment |
| Independent comparison | Repeat the original review across Git, rebuilt source and Debian payload. Pass explicit prompt costs for the metered comparison and retain omitted-cost controls. |

### Phase 4.1 historical admission

Independent review of `2cd1756` closed D29 and D30. D31 remained open when individually plausible records described an impossible sequence. Run the same checks against both schemas, both callers and both existing and reopened stores. Compare each Git export, packaged source and extracted Debian runtime separately.

| Developer comparison | `2cd1756` | Shared admission |
| --- | --- | --- |
| Rejected impossible histories across four injected faults | 0/32 | 32/32 |
| Matched controls | 44/44 | 44/44 |
| Legitimate reuse, tighter contracts and protective Stop | 4/4 | 4/4 |
| Concurrent decisions per build format | 14/14 | 14/14 |

Keep `test_ledger_admission.py` and `test_ledger_integrity.py` in the permanent suite. Test overlapping worktrees and conversations even after the first holder finishes. Compare the registration timestamp with the original start. Check the effective capacity when each launch was reserved and the delegation depth under the contract that authorised it. Reject a reservation that crosses expiry. Confirm a warm read still detects a one-bit change. Require zero new sends, zero policy callbacks and unchanged database bytes on a contradiction. Retain the previous comparison below. Independent retesting decides closure.

### Phase 4.1 action lifetime and record consistency

The original ledger was isolated from the working desktop. The independent fixtures failed on `8d58486` while the corresponding desktop controls passed. These are foundation defects. The storage cases inject damage into a disposable profile. Ordinary process interruption passed.

| Matched check | Original developer reproduction | Required result |
| --- | ---: | ---: |
| D29 fresh Stop, definitive rejection and uncertain delivery | 32/48 | 48/48 |
| D30 new refusal, queued or vetoed approval, possible delivery | 32/64 | 64/64 |
| D31 accounting, state rollback, single-bit changes and controls | 4/10 | 10/10 |
| Process interruption across the six action families | 47/47 | 47/47 |

Keep both callers and linkage modes. Race two fresh Stops after rejection, and race the original approval against its replacement. Assert the actual transport count and retained outcomes after reopening. Verify that a late receipt cannot change the winning action. For a contradictory store, require zero additional sends, no change to the original bytes and no permission callback. Repeat the previous schema cases with and without damage. Use `test_ledger_lifetime.py` and `test_ledger_integrity.py` alongside the original crash and storage controls. Independent review determines closure.


### Phase 3.3 recovered task ownership

The independent reviewer reproduced a regression in `cdfae94`. On a limited Chat resume, a matching checkpoint reached the task store, but offline replay rejected the unedited trace. The same fixtures passed on `0aa55fb`. The original v3 recordings from the 96 developer control runs also replay successfully with the corrected verifier. No recapture or permission change is required.

| Developer comparison | `0aa55fb` | `cdfae94` | Phase 3.3 |
| --- | ---: | ---: | ---: |
| Original reviewer setting | 48/48 | 45/48 | 48/48 |
| Reviewer changed during resume | 48/48 | 39/48 | 48/48 |
| Chat | 48/48 | 36/48 | 48/48 |
| Agents | 48/48 | 48/48 | 48/48 |

The rows group the same 96 cases in two ways. Cross both surfaces with linked and unlinked work, successful and failed activity reads, full and metadata-only completions, direct completion and both Stop orders. Each of the three builds recorded the same 30 task writes. All 96 allowed exact Stop after recovery, 72 withheld interaction and none sent an approval or rejection. Compare the individual records as well as the totals.

Keep `RecoveredCheckpointTrace` in `test_checkpoint_trace.py` as a required test. For each restriction and each completion order, change one of 17 facts in an otherwise valid Chat recording. All 102 copies must fail. Keep the original D23 and D27 cases, independent expectations and the fixed benchmark separate. Require independent confirmation on the exact candidate.

### Phase 3.2 decision verification

Independent review of `0aa55fb` confirmed the original 158 cases and found two further offline verification failures. Both live adapters issued the expected replies and task writes in the same fixtures. Developer retest used the unchanged private drivers with the same disposable stores and mock transports. Each altered copy must fail without an external expectations file.

| Required observation | `0aa55fb` | Phase 3.2 |
| --- | ---: | ---: |
| D23 reject altered checkpoints at direct completion | 8/8 | 8/8 |
| D23 reject altered checkpoints at a delayed Stop reply | 4/8 | 8/8 |
| D27 reject a stale reply, unknown target or changed action | 4/18 | 18/18 |
| D27 reject held or retired permissions | 4/12 | 12/12 |
| D27 reject redirection to another eligible request | 0/6 | 6/6 |
| D27 reject duplicate responses | 6/6 | 6/6 |
| Original Phase 3 comparison | 158/158 | 158/158 |
| Native question reuse controls | 16/16 | 16/16 |

Keep the launch benchmark separate. `test_checkpoint_trace.py` also moves a write and proof to each earlier Stop boundary. All eight premature writes must fail. A terminal launch can bind and finish within one reply. Recovered assignments and exact stored refreshes must still work. `test_decision_trace.py` includes detached buttons, automatic refusals and failed delivery. Independent retesting on the exact candidate is required.

### Phase 3.1 decision evidence

The independent review used `f026e57` as its candidate. Developer reproduction and retest used that commit as the control. Each entry below counts a passing observation on the same private driver. The rows total 158 checks. The ten modified checkpoint copies are assertions within the four checkpoint cases. The native question rows include both D25 and D26.

| Check | Original | Corrected | Permanent coverage |
| --- | ---: | ---: | --- |
| Response attempts and transport calls | 24/120 | 120/120 | `test_response_trace.py` |
| Direct decline, conflict and uncertain delivery | 2/6 | 6/6 | `test_response_trace.py` |
| Checkpoint scope and task binding | 0/4 | 4/4 | `test_checkpoint_trace.py` |
| Independent oracle handling | 16/20 | 20/20 | `test_event_trace.py` |
| Native question controls and retired callbacks | 3/8 | 8/8 | `test_question_trace.py` plus native review |

Compare store attempts before persistence. Recovery may save a previously verified turn after the live binding is cleared. A final Git refresh updates only an existing checkpoint. Include refused writes, duplicate evidence, mismatched targets, unlinked and superseded work, request-ID reuse and recorder failure. Keep this group separate from the 544-case benchmark. Independent review confirmed all 158 original cases on the Phase 3.1 commit.

### Earlier desktop comparison

The desktop comparison below uses the 1.0.16 runner on both releases. Counts are passing cases out of the cases in that group. These fixtures exercise selected boundaries. Continue running the other checks below and the full [release checklist](RELEASE_ACCEPTANCE.md).

| ID | Required cases | 1.0.15 | 1.0.16 | Scope |
| --- | ---: | ---: | ---: | --- |
| G01 | 16 | 14/16 | 16/16 | Background 2,048, 2,049, 6,145 and 9 MiB. Foreground 2,048, 2,049 and 9 MiB crossed with linked or unlinked and acknowledged or lost Stop reply. |
| G02 | 20 | 15/20 | 20/20 | Main chat and Agents, inline and paged activity, each with valid, empty, missing, wrong-thread and wrong-turn evidence. |
| G03 | 2 | 1/2 | 2/2 | Exact and superseded assignments. Check requested IDs, saved records and available controls. GTK additionally checks a moved head across multiple pages. |
| G04 | 2 | 1/2 | 2/2 | Exact and foreign writer errors in Agents. GTK checks both clients, including double clicks. |
| G05 | 2 | 2/2 | 2/2 | Retry versus no retry after 15 new turns. |
| G06 | 4 | 4/4 | 4/4 | Row identities, newest failure, omissions and command totals after replay. |
| G07 | 2 | 2/2 | 2/2 | Command 101 and path 81. |

### Linux 1.0.18 candidate

The 1.0.17 independent review closed D09, D11 and D12. D10 reopened under G02 and D13 was reproduced on both 1.0.16 and 1.0.17. The earliest failing build is unknown. These are developer results on the same fixtures, separate from independent verification.

| Check | 1.0.17 | 1.0.18 | Scope |
| --- | ---: | ---: | --- |
| Original comparisons | 48/48 | 48/48 | Preserve G01–G07. |
| Additional recovery cases | 38/38 | 38/38 | Preserve the original D09–D12 checks. |
| D10 command recovery | 32/40 | 40/40 | Conflicting turn identity before and after the request. Verify empty, wrong operation, changed command, completed and exact history. |
| D13 live command evidence | 20/36 | 36/36 | Matching, changed command and changed directory before the request, after it and after a matching start. |

The [approval comparison](packaging/check_approvals.py) uses the real controllers, simulated events and a mock transport. The 76 cases cover chat and Agents with and without a linked task. The 24 failing baseline cases sent an incorrect acceptance to the mock. All 52 passing controls must continue to pass. No live command or approval is required.

Both supervisors use the same decision checks in [permission_policy.py](permission_policy.py). The [GTK tests](smoke_ui.py) keep old buttons across a conflict, a wrong response, a repeated conflict during Recheck and a fresh exact response. Only the new button can send a single approval. [Offline tests](test_core.py) also exercise details supplied by the item, changes at click time, reversed operation types and cache limits during a long turn.

### Linux 1.0.17 candidate

The developer repeated the 48 original comparisons on 1.0.16 and 1.0.17. Both passed all 48 cases. The [38 additional cases](packaging/check_recovery.py) are a separate required suite, derived from the 1.0.16 review. Its headless fixtures run the actual controllers with simulated messages. The previous 17 failures occurred on both 1.0.15 and 1.0.16. The first failing version is unknown.

| Finding | Rules | 1.0.16 | 1.0.17 | Correction and additional evidence |
| --- | --- | ---: | ---: | --- |
| D09 | G01, G02 | 15/20 | 20/20 | `SessionController.hydrate` uses the exact active turn's full activity to restore interaction. Test missing, metadata-only, summary and explicit empty lists. GTK checks a held approval and question. The CLI suite checks the transition from metadata to full activity. |
| D10 | G02 | 4/12 | 12/12 | Both supervisors validate the live item against the envelope before dispatch. A conflict invalidates its preview and any old approval callback. GTK tests a conflict after a card is already visible. |
| D11 | G03 | 1/3 | 3/3 | Foreground checkpoint verification checks the assignment before fetching any items. Keep paging and revalidating headers even for superseded work. The CLI suite checks zero unrelated reads at 11, 12 and 13 newer turns. |
| D12 | G01, G03 | 1/3 | 3/3 | A new execution retires the passive checkpoint read and refreshes Recheck. The native test also clicks Recheck before the late reply and verifies that the old callback cannot reset the new operation. |
| **Additional cases** | | **21/38** | **38/38** | All 21 previously passing controls stayed green. |

Independent verification and manual installation acceptance remain separate. Check the [findings register](FINDINGS_REGISTER.md) for the current disposition. Original reviewer files referenced below are local evidence. The source package includes the repeatable checks without the private reports.

### Independent Linux review of 1.0.16

**Hold Linux sign-off.** On 2026-12-18 the review compared 1.0.15 (`29d05c4`) and 1.0.16 (`f9efc63`) on Ubuntu 26.04.1 LTS x86-64 with system Python 3.14.4 and Codex CLI 0.178.0. Both source archives matched their commits. Tests used disposable profiles, histories and repositories. The review files are in the source checkout under `reviews/1.0.16/`. The original archives and comparison cases are unchanged.

The native comparison was **BLOCKED** before its first case. The runner returned exit 2 without a GTK display. A separate run of the same 48 cases with substitute widgets reproduced every group total above, from **39/48** to **48/48**. D02 through D05 passed their original candidate cases. The new tests below keep G01, G02 and G03 open. All candidate failures also occurred on 1.0.15. Earlier passing builds and the point of introduction are unknown.

| Check | 1.0.15 | 1.0.16 | Matched evidence |
| --- | ---: | ---: | --- |
| D09 · active recovery | 12/20 | 15/20 | Both supervisors, linked and unlinked. Compare an item outage, a retry and inline resume. Omit `items` or return an explicit full empty list. Observe the exact Stop target, interaction and a pending command decision. |
| D10 · live item ownership | 4/12 | 4/12 | Both supervisors, linked and unlinked. Match both IDs, then change only the nested thread or turn. Check activity, message dispatch, command cache, file preview and eligibility for a decision. |
| D11 · foreground checkpoint retry | 1/3 | 1/3 | With zero newer turns, read A once and save A once. With one newer turn, read B once. With 13, read the newest turn twice. Both newer cases should read zero items. Both withheld the handover and kept the task link. |
| D12 · agent retry timing | 1/3 | 1/3 | Start B after a failed retry of A and Recheck sends one resume for the original thread. Start B before the reply or error and the button stays disabled. Clicking sends nothing. No stale checkpoint or unverified Stop. |
| **Additional cases** | **18/38** | **21/38** | Headless controllers, simulated events and RPC replies. No approvals sent. |

**What the controls establish**

- **D09**. In 1.0.16 the initial linked outage leaves decisions inactive. A subsequent `itemsView="full"` response with no list enables them. An unlinked foreground reconnect can enable interaction from `notLoaded` metadata before the transcript read. The installed CLI supplied that metadata in a separate test. An injected transcript error left interaction enabled. Agents kept Stop and Recheck on incomplete evidence in all candidate cases. A complete empty list restored interaction in both supervisors.
- **D10**. The conflicting inner IDs were simulated. The candidate rejected the item for its activity record but still offered the file revision for approval. Matching events remained usable. No malformed event was observed from the installed CLI.
- **D11**. The same extra reads occurred with the installed CLI on reopening and via the visible Retry checkpoint action. Verification was measured before delivering transcript results. With the same newer histories, the candidate's delegated retry made zero unrelated item reads, persisted manual review across reload and offered Open. No prompt was replayed.
- **D12**. A separate control refreshed the action state and restored Recheck. The event ordering was simulated, including a registry reload. Verify the button in a native window after the fix.

Run the supplemental checks from the checkout with trusted archives. Exit 1 indicates failed checks on these builds. The per-case observations, full commits, hashes, native `--json` result and gate statuses are in `reviews/1.0.16/comparison.json`.

```sh
/usr/bin/python3 -IB reviews/1.0.16/check_recovery.py dist/v1.0.15/codex-workbench-1.0.15.tar.gz
/usr/bin/python3 -IB reviews/1.0.16/check_recovery.py dist/v1.0.16/codex-workbench-1.0.16.tar.gz
```

**Release evidence**

| Status | Scope |
| --- | --- |
| PASS | Clean starting tree, compilation, whitespace, version, dependency and payload checks, both checksum manifests and byte-identical 1.0.16 rebuild. Replay and preview controls passed. Exact and foreign writer errors stayed scoped. Two isolated CLI processes confirmed manual retry after release, draft retention and one request per double click. |
| PASS | Targeted CLI checks. All 18 candidate Stop cases recovered at 2,048 items, 2,049 items and 9 MiB. Only the two larger unlinked foreground lost-reply cases failed on 1.0.15. A real 45-second GLib timeout on 1.0.16 required fresh idle evidence before checkpoint retry. |
| FAIL | D09 to D12. Prioritise decision integrity in D09 and D10, then retry ownership and control refresh. |
| BLOCKED | Native comparison and GTK smoke suite lacked a display. The full app-server suite could not bind a loopback listener. Of 144 offline tests, 143 passed and the isolated dpkg test failed at the sandbox ownership change. Rerun all four gates on an unrestricted Linux desktop. |
| NOT RUN | Manual package upgrade, launcher and desktop acceptance, plus remaining full scenarios identified in the JSON. The focused CLI and headless checks establish only the cases described here. |

### After every review

1. Match each finding to a rule. Distinguish an existing gap from a regression or an incomplete new feature. Reproduce the smallest failing case and its control on the affected and prior versions.
2. Trace all callers of the shared code. Compare foreground and background behaviour, with and without a task, across normal operation, disconnect and restart. Check both actions attempted and persistent results.
3. Add a defect row and a permanent test before closing the finding. Preserve the original case when adding a variant. If a new rule is needed, add its ID, checks and affected components together.
4. Run the same fixtures on both trusted archives. Update the matrix and record any untested boundaries, the commit and the test environment. A rule with a failed check stays open. An unavailable check stays unverified. Never report a percentage as proof of complete coverage.

## Release comparison

Run the same candidate-owned tests on two trusted builds from a Linux desktop. In a Git checkout, pass the previous release commit as the baseline. For an extracted source distribution, pass both source archives.

```sh
/usr/bin/python3 -B packaging/compare_releases.py --baseline 6797036
previous=dist/v1.0.17/codex-workbench-1.0.17.tar.gz
candidate=dist/v1.0.18/codex-workbench-1.0.18.tar.gz
/usr/bin/python3 -B packaging/compare_releases.py --baseline "$previous" --candidate "$candidate" --json
/usr/bin/python3 -IB packaging/check_recovery.py "$previous"
/usr/bin/python3 -IB packaging/check_recovery.py "$candidate"
/usr/bin/python3 -IB packaging/check_approvals.py "$previous"
/usr/bin/python3 -IB packaging/check_approvals.py "$candidate"
```

Keep all three comparisons separate. The 38-case suite must pass on both builds. The approval suite returns 1 on the 1.0.17 baseline with 52 of 76 passing. Require 76 passes and exit 0 on the candidate. Exit 2 indicates incomplete evidence.

The [comparison runner](packaging/compare_releases.py) uses disposable profiles, simulated RPC responses and GTK widgets. It imports and runs code from both builds. Only use trusted source. It leaves the checked-out branch alone. Pair it with the installed CLI integration suite for real transport limits and opaque cursors.

| Result | Interpretation |
| --- | --- |
| PASS | Both builds meet the guarantee. |
| FIXED | Only the candidate meets the guarantee. |
| REGRESSION | Only the baseline meets the guarantee. Block the release. |
| FAIL BOTH | Neither build meets the guarantee. Check whether the feature existed in the baseline and investigate before shipping. |

The text report groups results by rule. The optional `--json` report includes the baseline and candidate versions, both outcomes per case, the guarantee IDs and group totals. Exit status 0 requires all candidate cases to pass. A failing candidate returns exit status 1. A missing case, unknown mapping or incomplete run returns status 2. An interrupted or unavailable comparison cannot establish a pass. Record the two revisions, results and any blocked tests in the release handover. Run all gates in [release acceptance](RELEASE_ACCEPTANCE.md), including tests that require a display, loopback and an isolated package root.

## Earlier reproductions and controls from 1.0.15

| What happened | Behaviour to preserve | Permanent check |
| --- | --- | --- |
| In 1.0.12, 2,049 small items took 86 reads. In 1.0.13, smaller batches exhausted 256 reads. The 6,145-item and single 9 MiB cases already failed in 1.0.12. | Verify the runtime and turn separately from item retrieval. Keep the workspace locked until a fresh matching observation confirms idle. Reject missing or foreign evidence. A verified active agent with missing details gets exact Stop and Recheck only. | Comparison `recovery` at 2,048, 2,049, 6,145 and 9 MiB. [CLI](test_app_server_lifecycle.py) checks both sides of 2,048 and one oversized item. [Offline](test_agents_worktrees.py) checks `test_lifecycle_fallback_requires_fresh_consistent_headers`. |
| A failed item read can leave a linked task without its evidence. | Keep the pending handover across restart. Retry only the original assigned turn without resuming or resending. Ignore a changed result or a different execution. Save one verified checkpoint with its failed command and path. | [GTK](smoke_ui.py) checks `delegated recovery` and `active agent metadata fallback`. |
| In 1.0.14, retrying an omitted turn after 15 new turns moved the pagination position. | Replace only the omitted entry. Loading older messages next must yield the same complete sequence as the no-retry control. | Comparison `chronology` and [GTK](smoke_ui.py) check `chronological retry`. |
| In 1.0.14, replay of 200 MCP calls and a failed command evicted the failure. Omission counts already drifted in 1.0.12. | Replaying identical operations keeps 200 rows, the newest failure, one omission and one failure in the handover. Bound tracking and disclose partial coverage. | Comparison `replay` and [workflow](test_workflow.py) check `test_all_evicted_operation_types_stay_retired_on_replay`. |
| Previews silently hid command 101 and path 81 in every tested build from 1.0.12 through 1.0.14. | Prioritise failed operations, then recent operations. Report the 100-row preview limit and flag partial path coverage at 80 paths per change. | Comparison `previews` and [workflow](test_workflow.py) check `test_activity_preview_prioritizes_failures_and_labels_limits`. |
| A second client can hold the conversation open for writing. | Preserve the draft. Offer manual Retry for that exact failed resume only. Keep uncertain work locked and avoid transcript spam. | [Core](test_core.py) checks `test_writer_conflicts_are_exact_and_scoped`. [GTK](smoke_ui.py) checks `active writer conflict`. |

## Earlier guarantees that still apply

| What to protect | Test to rerun |
| --- | --- |
| A delayed completion cannot unlock a different turn. Missing acknowledgements, old starts and unsolicited requests cannot establish assignment ownership. | [GTK](smoke_ui.py) checks `provisional launch`, `foreground Stop in all six orders` and `background Stop in all six orders`. |
| Approval requires the original policy, a live unresolved decision and the current full preview. A failed Recheck cannot revive a resolved question. | [GTK](smoke_ui.py) checks `bound permissions`, `resolved foreground decisions` and `agent file approval`. |
| Conflicting evidence, missing ownership and later independent work cannot generate handovers after restart. | [Workflow](test_workflow.py) checks `test_disputed_capture_stays_retired_in_fresh_process` and `test_newer_work_during_shutdown_retires_only_pending_checkpoint`. |
| Follow cursors to pending turns. Reject repeated cursors, conflicting pages and expired checks. Preserve the transport and memory limits. | [Offline](test_agents_worktrees.py) checks `test_paginated_recheck_boundary_and_bounded_history`. [CLI](test_app_server_lifecycle.py) checks `adaptive CLI history` over 2,288 messages and 27 MB. [GTK](smoke_ui.py) checks `isolated lifecycle deadline`. |
| Restore archived agents only after explicit confirmation of the same record. Keep drafts and task links scoped to their workspace. | [GTK](smoke_ui.py) checks `archived agent exact restore` and `draft menu`. |

### Phase 4.2 desktop recovery

Independent review closed D31 at `1e32bc0`. All 32 inconsistent histories were rejected without an authorisation callback, transport attempt or database change. The owner accepted this Phase 4.1 baseline. Keep the earlier negative cases and matched controls on all three distribution formats.

| Boundary | Required guarantee |
| --- | --- |
| Session creation and lost launch | Keep live client ownership, fence a replaced transport and never automatically repeat a prompt. |
| Uncertain or conflicting evidence | Check the exact pre-probe claim before releasing capacity. Unattributed idle produces no completion or task receipt. |
| Reused turn ID | Withhold ownership until the durable receipt and current execution agree. |
| Decision changed while waiting | Revalidate at the final send. A proven unsent decision can yield to refusal. Uncertain delivery remains reserved. |
| Saved handover | Verify the original task, workspace and stored entry before recording a receipt. |

Run the [internal API checks](INTERNAL_API.md#engineering-checks) alongside the fixed comparisons. Inspect intermediate controls and effects on both desktop surfaces.

Two developer controls protect the desktop integration. First, reopen without loading the older turn page, inject an already used turn ID as a launch reply and compare it with a fresh ID. A premature callback used to expose success before the ledger rejected the duplicate. Both supervisors now wait for the durable receipt (`test_orchestration_receipts.py`). Second, close between queueing Stop and reserving transport. A fresh click used to collide with the queued intent. Preserve that identical unsent intent across restart, require another explicit click and leave an already reserved Stop alone (`test_orchestration_recovery.py`). These checks extend the D29 safeguards.

### Phase 4.2 dispatch and ownership

The first confirmed failing build is `b1df1c1`. The original 77 independent cases form a separate comparison from the 544 launch cases. Repeat them against each Git export, unpacked source and Debian runtime. Compare the effects for each named case. The corrective column records the developer retest. Closure requires independent verification.

| Case | b1df1c1 | Corrective build |
| --- | ---: | ---: |
| D34 · worktree changes and controls | 4/8 | 8/8 |
| D32 · producer identity and reuse | 28/36 | 36/36 |
| D33 · edited answers | 10/12 | 12/12 |
| D33 · changed evidence and refusals | 14/18 | 18/18 |
| Exact Stop and capacity controls | 3/3 | 3/3 |
| Total | 59/77 | 77/77 |

- [Worktree dispatch](test_orchestration_agents.py) covers both UI waits and both Git launch steps. Include temporary locks, replaced parents and packed branches. Unchanged worktrees and unrelated branch updates must remain usable.
- [Artifact tests](test_orchestration_artifacts.py) include reuse during hashing and an earlier immutable receipt. Check confirmed launches and lost acknowledgements across restart. Contrast them with a queued or definitively rejected launch.
- [Worker tests](test_orchestration_api.py) and [ledger tests](test_ledger_idle.py) check the new selection, competing claims and replay. Require zero sends for an obsolete reply, one for a valid fresh choice and no release after uncertain delivery.

### Phase 4.2 peer worktrees and retired decisions

The original D32–D34 comparison passed independent review on `b15effa`. That revision introduced D35. After packing and pruning the refs for `codex/review` and `codex/peer`, the peer's first commit creates a shared directory. It previously caused the reviewed launch to stop even though Git still reported an eligible worktree. Before monitoring, those four valid launches passed on `b1df1c1`, but eight actual target changes escaped detection. Require both outcomes to be correct together.

| Independent driver group | b15effa | Developer correction |
| --- | ---: | ---: |
| Packed peer updates | 0/4 | 4/4 |
| Other valid worktree controls | 12/12 | 12/12 |
| Changed target or missing monitor | 12/12 | 12/12 |
| Artifact ownership and reply controls | 32/32 | 32/32 |
| Status and reconciliation | 4/8 | 8/8 |
| Total | 60/68 | 68/68 |

Test all three build formats. The [desktop launch tests](test_orchestration_agents.py) hold session creation and prompt launch at preflight and at the final UI callback. Repeat with a deeper prefix, simultaneous changes and a target commit at the extra callback. [Monitor tests](test_agents_worktrees.py) cover a peer update during Git validation, a new loose target ref at the same commit and a transient lock. The [API tests](test_orchestration_api.py) check the single reservation, the refresh limit, loss of monitoring and ambiguous transport.

D36 affected the summary of a retired reply. The detailed history kept the original facts. The [ledger tests](test_ledger_idle.py) compare both callers before and after reopening. An old decision must retain its own last event after a fresh refusal. The underlying state remains `superseded` in all three retirement cases. Keep independent closure in the private register.

## Phase 5.2 handover continuity

After limit-only amendments the owner may retain verified predecessors by identity. A new schedule authorises only remaining work. Recovery reconstructs the original evidence and checks every candidate blob before tester admission. Exercise both caller directions and missing-object restoration with test_verified_workflow. See [continuation](INTERNAL_API.md#continuing-a-verified-workflow-after-a-limit-amendment).

## D51 — Inspector layout continuity

Keep the saved 340 px width across tab changes and pending approval display.
The original Agents width check failed on 1b92c9a after 63 passes at the default
font. The new smoke_ui.py coverage also checks all tabs and decision bounds.
The change requires no saved-state migration or new execution authority.
