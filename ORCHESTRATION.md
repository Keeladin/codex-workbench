# Orchestration and objective contracts

Owner decision · 18 December 2026 · [Official roadmap](ROADMAP.md) · [Project library](README.md#project-library)

This is the design for Phase 4 onward. The accepted Linux v1.1.0 build remains the reference. A planning decision gives no agent runtime access.

The owner describes a deliverable, sets limits and reviews the result. Workbench handles routine handovers and correction cycles. A specialist receives the part of the objective it can verify, the constraints it must obey and the evidence it needs. The durable contract keeps the original objective visible when a conversation ends or an agent is replaced.

## Phase 4.1 acceptance

The owner accepted `1e32bc0` on 18 December 2026. Independent review closed D29–D31. Live execution and history verification now share the admission rules for the original start time, contract version, parent chain, worktree and conversation ownership, capacity and lifetime spending. A tighter amendment applies to later decisions. A protective Stop still requires a fresh check of its exact target.

| Independent check | Accepted evidence |
| --- | --- |
| Stop recovery, unsent decision replacement and original integrity cases | 122/122 |
| Contradictory histories | All 32 rejected before authorisation, send or database change. All 44 matched controls and four legal histories passed. |
| Process interruption and concurrent decisions | 47/47 interruption cases and 42/42 races |
| Additional boundaries and earlier writers | 38/38 and 12/12 |
| Engineering comparisons | 327/327 offline, 63/63 ledger, 544/544 launch, 96/96 recovered completions, 89/89 GTK and 43/43 CLI. Packages rebuilt byte for byte. |

Counts overlap. The reviewer repeated the history checks on the Git export, source archive and extracted Debian runtime. The desktop still used Phase 3 paths in this review. The ledger detects internal contradictions. It cannot authenticate a consistently replaced profile. Earlier schemas record the effective capacity only. Preserve each known input when explaining a capacity decision and leave missing inputs unknown.

## Phase 4.2 acceptance

The owner accepted `9e361748d643fa668f35cde841f79061949536e2` on `architecture/orchestration` on 18 December 2026. This is the engineering baseline for Phase 4.3. Independent review verified and closed D35 and D36. D32–D34 remained closed and the register reported zero blockers.

| Independent check | Accepted evidence |
| --- | --- |
| Dispatch and recovery | 77/77 earlier controls and 68/68 corrective cases, up from 60/68. All three build formats agreed. |
| Concurrent worktrees | 28/28 packed-branch controls. A peer commit permitted one valid launch under the original reservation. Changes to the target or loss of monitoring blocked the affected send. |
| Decision history | Both callers distinguished a withheld reply, a withdrawal after reservation and a safer replacement after reopening. All eight status checks passed. |
| Additional scenarios | 16/16 fresh authority checks and 4/4 chained decision histories passed per format. |
| Automated and native checks | 424/424 offline, 89/89 orchestration and recovery, 82/82 ledger, 90/90 native GTK, 7/7 native orchestration and 43/43 installed CLI. |
| Fixed comparisons | 544/544 launches with unchanged effects against the previous build, Phase 4.1 and Phase 3. Replay covered 16,260 frames without drops. Source and Debian packages rebuilt byte for byte. |

These groups overlap. With 500 prior actions, the median longest interval of a 10 ms UI timer was about 10.6 ms in each caller during simulated steering. Tests used isolated Linux profiles and simulated provider responses. The worktree guard covers local filesystem notifications through the final send check. Live providers, remote writes, Windows and a public desktop upgrade were outside this review. Linux v1.1.0 remains the distribution reference. D20 and D21 remain deferred.

**Earlier build observation.** The first source run of the packed-branch comparison on `b15effa` passed 15/28 instead of the usual 16/28. The extra failure involved a peer commit followed by a target change at prompt dispatch. Its cause remains unknown. Sixteen focused repetitions on each revision passed. The accepted build passed every run of that case.

## Phase 4.2 integration

Retain the following checks for subsequent engineering reviews. Compare outgoing calls, saved effects and permissions with the accepted baselines. Keep raw receipts and private review data outside version control.

| Stage | Required exercise | Evidence to inspect |
| --- | --- | --- |
| 4.2.1 · Worker | Submit commands through a versioned local interface. Delay validation and storage, change the selected scope and close with work pending. | Keep ledger access off the GTK thread. Deliver results on the UI thread only to the matching caller and execution. An abandoned callback cannot dispatch. |
| 4.2.2 · Chat and Agents | Compare API and desktop launches. Race for a final slot, lower the capacity or change permissions while queued. Repeat Stop after a definitive refusal and fresh verification. Replace an unsent approval with a refusal. | Recheck authority at dispatch. Only one caller can claim a slot or answer a request. Both interfaces enforce the same scope, decision and limits. Exact Stop and Recheck remain available for verified targets. |
| 4.2.3 · Recovery | Restart after a lost launch reply while another agent finishes. Repeat with a lost decision receipt, a saved checkpoint and conflicting history. | Reconcile runs separately. Uncertainty never causes automatic resubmission. Establish original ownership before writing a checkpoint and verify the stored result. Preserve contradictory records for investigation. Measure responsiveness during actual desktop use. |

In the independent scheduling simulation with 500 prior actions, a whole action took about 96 ms inline. A 10 ms GLib timer showed a median longest gap of 95.6 ms inline and 10.3 ms with a worker. Repeat this comparison with both desktop callers. Report timer gaps separately from action duration and provider latency.

## Phase 4.3 acceptance

On 19 December 2026 the owner accepted `97bbea7c155a34fb0b79457a8f9b5d2c6122e49e` on `architecture/cycles`, completing Phase 4. Independent review verified and closed D39, D41 and D44. The register showed zero release blockers and the review identified no new findings.

A second worker could recover an assignment after abrupt client termination while respecting a live client's ownership. Recovery incurred no duplicate dispatch or additional assignment charge. Renaming, replacement, delegation and restart preserved exhausted limits. Uncertain delivery prevented automatic replay. Unrelated eligible work continued while blocked work retained its evidence for escalation.

Git export, rebuilt source and extracted Debian runtime each passed 44 supplied checks, 134 previous independent comparisons and 164 additional checks. The review also reported 468 offline tests, 544 fixed benchmark cases, 90 native GTK checks, 7 native orchestration checks and 43 installed CLI checks passing. Replay covered 16,260 frames with zero drops. Packages reproduced. Debian filesystem stress passed 102 of 102 synthetic trials. Results depend on workload.

Desktop portal behaviour, live provider spending and autonomous Director execution remain unverified. See the [roadmap](ROADMAP.md#current-decision) for release and integration decisions.

## Phase 4.3 acceptance plan

The following criteria governed work from the accepted Phase 4.2 baseline `9e36174`.

1. Bind failed attempts and remaining limits to the same objective across renames, delegation, replacement and restart. Reject dependency cycles and a return to an ancestor for the same unresolved work.
2. Try a failed remedy twice and then alternate remedies A → B → A. Compare the same failed criterion and evidence across agents. Test a genuinely new diagnostic or changed evidence while budget remains. Exhausting a hard limit must stop another attempt even with new evidence.
3. Restart near the limit and again after exhaustion. Compare the UI and API decisions, actual sends, persisted history and remaining budget. Reconcile uncertain delivery before considering another attempt. Preserve exact Stop and Recheck for verified work.
4. On escalation, identify the unmet criterion, attempted remedies, observed effects, available artifacts, remaining limits and the specific decision needed. Keep unrelated eligible work independent.

## Phase 4 foundation

### Objective contract

Keep the original instruction and every accepted revision in private project state. Give each objective a stable ID and every amendment a distinct version. Use this template at intake.

| Contract field | Required decision |
| --- | --- |
| Objective | Owner, original instruction, desired outcome, exclusions and unresolved material choices |
| Deliverables | Required artifacts, formats, target platform and the evidence the owner needs for review |
| Acceptance | Numbered criteria, checks, required independent roles, passing conditions and how to handle blocked checks |
| Authority | Allowed workspace, baseline revision, worktrees, tools, network, data access and actions requiring a separate owner decision |
| Resources | Concurrent agents, total assignments including replacements, permitted delegation depth, elapsed time, usage or expenditure ceilings and correction attempts |
| Completion | Required final checks, independent review, known limitations, recovery instructions and delivery destination |
| Escalation | Who can decide an exception, when to pause, and what evidence to present |

Validate the contract before dispatch. If an essential boundary is missing or cannot be enforced, pause the affected action. Agents may propose amendments. Only the owner can approve a new contract version. Recheck affected work and invalidate incompatible evidence. An amendment cannot silently reset spent budgets. An owner may pause or revoke delegation at any time.

Every assignment references its objective and contract version, parent, role, exact scope, permitted effects, starting revision and worktree, inputs, applicable criterion IDs, expected outputs and remaining budget. Give the worker relevant decisions and failed attempts. Keep unrelated conversations and private review material outside its context. A worker cannot weaken a criterion, expand permissions or certify its own output.

### Internal Orchestration API

Design the versioned in-process interface and persistent ledger together. Chat and Agents are the first callers. Any later Director, MCP client or Gateway adapter uses the same supervision rules. The private ledger uses local SQLite. This interface requires no network listener or external credential.

| Boundary | Responsibility |
| --- | --- |
| Owner | Sets the contract and operating limits, accepts or rejects delivery and controls publication |
| Director | Proposes work in Phase 7 and chooses authorised transitions in Phase 8 |
| Orchestration API and scheduler | Validate scope, reserve capacity and budget, record intent, dispatch, reconcile and route results |
| Supervision core | Recheck the exact execution, current permissions, evidence, approvals and worktree isolation at action time |
| Independent verifier | Compare observed effects, test results and the actual artifact against the pinned criteria |

| Initial operation family | Required behaviour |
| --- | --- |
| `objective.register`, `objective.inspect`, `objective.amend` | Preserve the owner instruction, version history and remaining limits. Enforce owner authority on changes. |
| `task.create`, `task.assign`, `task.inspect` | Bind a bounded assignment to a contract version and starting snapshot. |
| `agent.create`, `agent.start`, `agent.status`, `agent.stop`, `agent.reconcile` | Separate identity creation from execution. Stop only an exact verified turn. Reconcile uncertain delivery before retry. |
| `event.subscribe`, `artifact.register` | Read scoped evidence and register an immutable artifact digest against its producing assignment. Registration alone cannot satisfy a check. |

Record caller, contract version, scope, stable action ID and intended effect before dispatch. Bind the observed reply and actual effect to that ID. Distinguish queued, dispatched, uncertain, confirmed and definitively rejected actions. The same ID with a different payload is a conflict. Replaying an identical request returns the recorded state. Never resend an uncertain action merely because a timer expired. A crash after dispatch must trigger reconciliation with the authoritative execution or task store. Keep offline diagnostic replay free of side effects.

### Agent capacity

Parallel worktrees arrived in v0.6.0 (`4aaa298`) with four simultaneous agents and a separate 100-record roster. Preserve four as the default for existing profiles. Make concurrency owner-configurable from 1 to 100 within that roster. The roster includes inactive records. Available worktrees, backend limits and machine resources can lower practical concurrency.

Reserve a slot before launching. Apply the tightest applicable owner, objective, provider and device limits across all callers. Count starting and uncertain executions conservatively. A higher limit never overrides uncertainty, isolation, review or permission rules. Lowering a limit blocks new admissions until usage falls below it. Preserve running work, Stop and Recheck. Record the effective capacity with each decision. Neither workers nor the Director may raise the owner's ceiling.

### Cycle prevention

Apply these rules to workers, reviewers and the Director. Maintain one durable budget per objective across handovers, nested assignments and restarts.

1. Reject dependency cycles and delegation back to an ancestor for the same unresolved work. Reserve total assignments and depth before creating children. A correction is a bounded new attempt on the same assignment.
2. Track the failed criterion, normalised failure, attempted remedy, relevant input revision and observed effect. Compare against earlier attempts across agents, including alternating A → B → A loops. A new agent, renamed task or longer transcript alone is no progress.
3. Require a different diagnostic approach or material new evidence before repeating a failed remedy. Record the hypothesis and expected change. Bound transient retries separately. A timeout with unknown delivery always requires reconciliation first.
4. On context exhaustion, hand over verified results, failed approaches, remaining checks and budget to a replacement. Preserve the original objective and history. Pause dependent work when its evidence is missing or disputed.
5. On repeated failure without progress or exhaustion of a hard limit, stop scheduling affected work. Preserve partial artifacts, show the failed criterion, evidence, attempts and remaining options. Escalate only the decision that requires owner authority. No recursive retry resets the budget.

## Phase 5.1 acceptance

The owner accepted `8e0f4fd` on 19 December 2026. Independent review closed D45, D46 and D47 with no new findings or recorded blockers. All 25 assignments completed once under changing capacity and restart. The review passed 485 offline tests, 61 focused checks and 60 additional independent challenges per format. Transport and spending were simulated.

## Phase 5.2 acceptance

The owner accepted `0ba58e7` on 19 December 2026. Independent review closed D48 and D49 with no acceptance blockers. Two producers and two testers preserved the same candidate across four versions and restarts, with one charge per assignment. The review passed 497 offline tests and 73 focused checks per format. Provider dispatch and spending were simulated.

D50 remains exploratory. All 64 Stop requests reached the correct execution once, but 2,049 distinct files increased median latency to 1,623 ms. Preserve exact blob verification and pre-admission checks when improving responsiveness. The separate interface branch was outside this review.

## Phase 5 workflow

The owner can delegate a predefined workflow before autonomous planning is available. Queue more assignments than there are execution slots. Dispatch eligible tasks by dependencies, priority, capacity and isolated worktree. Route structured results directly between teams through the API.

1. Assign implementation and tests to scoped workers. Assemble a pinned candidate, checking overlapping edits and conflicts.
2. Commission a separate reviewer against that exact candidate and contract. Return defects directly to the responsible assignment within its correction budget. Preserve earlier passing controls.
3. Rebuild after corrections. Tie reviews to the candidate revision and final verification to the exact package digest. Changed inputs invalidate affected approvals and checks. A blocked or missing mandatory check cannot pass.
4. Derive **ready for owner review** from required evidence. Deliver the artifact, source reference, checksums, verification report, known limitations and installation or recovery instructions. The owner can accept, request changes or reject. Integration, deployment and publication remain separate owner decisions.

A verified handover identifies the original assignment, execution turn, workspace snapshot, commands, changed files, test outcomes, unresolved work and evidence references. Losing interactive authority does not transfer or erase valid task ownership.

## Acceptance exercises

| Phase | Exercise | Required observation |
| --- | --- | --- |
| 4.1 | Crash before dispatch, after dispatch and after confirmation. Replay a duplicate with and without changed inputs. | Known outcomes survive. Uncertainty blocks resend. No duplicate launch, reply, charge reservation or checkpoint. |
| 4.2 | Submit equivalent operations through the UI and internal API. Change permissions or capacity during preflight. | Identical decisions, effective limits, effects and evidence. Old controls cannot bypass the latest decision. |
| 4.3 | Try a dependency cycle, renamed retry, alternating remedies, replacement and restart near a budget limit. | No unbounded work. New evidence permits a bounded attempt. Exhaustion pauses the affected work with a useful explanation. |
| 5 | Run 25 queued assignments with four slots, adjust the limit during execution and inject a review failure. | Scope and budgets hold. A corrected candidate gets fresh independent review, with no manual transfer of findings. |
| 6–7 | Retrieve a superseded decision and ask the advisory Director to repair stalled work. | It cites current approved guidance and proposes a change without dispatch or privilege escalation. |
| 8–8.1 | Give a fresh objective, inject a defect, restart mid-correction and introduce a packaging failure. | Within budget, the Director delivers the independently verified artifact with zero routine owner interventions. An out-of-scope action pauses for the owner. |
| 9–10 | Change provider capabilities or disconnect an authorised device after dispatch. | Unsupported operations remain disabled. Reconcile the original execution before reassignment. No duplicate execution or authority transfer. |

Keep these design checks separate from achieved results. Preserve the [Linux acceptance criteria](RELEASE_ACCEPTANCE.md) and [recovery guarantees](RECOVERY_GUARANTEES.md). Store actual prompts, raw traces and findings privately. Publish only sanitised rules and reproducible controls in the project library.
