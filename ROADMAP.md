# Codex Workbench official roadmap

Adopted 18 December 2026 · [Project library](README.md#project-library)

The owner delegates an objective, sets the boundaries and reviews an independently verified deliverable. Workbench coordinates focused assignments, tests, corrections and packaging. The owner can inspect or stop work at any time. Chat and Agents must give the same answer for the same evidence.

The [orchestration design and contract template](ORCHESTRATION.md) define the Phase 4 foundation and the acceptance exercises for later phases.

## Sequence and acceptance

Phase numbers describe engineering dependencies. Each phase needs evidence before the owner decides to advance. A roadmap entry grants no permission to execute work, merge a branch or publish a release.

| Phase | Objective | What demonstrates readiness |
| --- | --- | --- |
| 2.2 | Evidence ingestion and retention | A resolved request still identifies the running turn. Equivalent operation details produce the same approval decision across delivery orders. Evicted details require fresh verification. |
| 2.3 | File revision integrity and preview retention | Stale verification cannot replace a newer patch. Completed operations release their preview slots. |
| 2.4 | Operation lifecycle finality | An exact completed operation stays closed through failed Rechecks and late replay. Unverifiable commands show why approval is disabled. |
| 3 | Unified live event processing and recorded event replay | Chat and Agents use one event pipeline. Replaying a sanitised trace reproduces each intermediate permission, lock and intended action against independent expectations, with no external effects. |
| 4 | Objective contracts, internal Orchestration API and persistent execution ledger | UI and API decisions agree. Restart preserves scope, authority, outstanding work and budgets. Repeated failed approaches and recursive delegation stop within the contract. |
| 5 | Scheduled assignments, automated workflows and verified handovers | A predefined implementation, test, independent review, correction and packaging workflow finishes across a restart without manual handoffs. Work stays within the configured capacity and worktree boundaries. |
| 6 | Project knowledge library | Each worker receives relevant approved decisions, previous failed approaches, supporting tests and applicable revisions. Superseded advice points to its replacement. Private evidence stays private. |
| 7 | Director in observation and advisory mode | With read-only API access the Director identifies stalled, repetitive or overlapping work, cites evidence and proposes bounded assignments. It has no execution privileges. |
| 8 | Director learning and controlled coordination | The Director plans and reassigns work within the original delegation. The owner can inspect, edit and revoke learned guidance. A policy change or uncertain execution pauses affected work. |
| 8.1 | Autonomous artifact delivery | From a fresh objective, recover from a defect, restart and packaging failure. Deliver the independently verified artifact and evidence with zero routine owner interventions. |
| 9 | Multi-provider agent integration | Providers declare capabilities, map events into common supervision and share objective budgets. Unsupported operations stay disabled. Adapters pass the same safety tests. |
| 10 | Distributed execution through Gateway | Bind work to an authorised device, workspace and execution. Reconcile a disconnect without duplicate dispatch, a fresh budget or transfer of authority. |

## Phase 4 milestones

1. **4.1 — Contract and ledger.** Pin the original objective, deliverables, exclusions, acceptance checks, authority and resource limits. Persist authorised intent and observed effects. Reconcile uncertain dispatch before retry. Prevent duplicate replies and checkpoints.
2. **4.2 — Internal Orchestration API.** Route Chat and Agents through the same versioned commands for assignments, execution, evidence and artifacts. Recheck supervision policy and reserve capacity at dispatch. Start in process.
3. **4.3 — Cycle prevention and acceptance.** Compare UI and API effects. Test dependency cycles, repeated failed remedies, replacements, budget exhaustion and restart. Preserve useful evidence when escalation is necessary.

The owner sets the concurrent agent limit. Four is the compatibility default inherited from v0.6.0. The 100-record roster, available worktrees and objective budgets are separate constraints. Lower limits govern new launches and leave active work under supervision. Phase 5 queues eligible assignments beyond available slots.

## Current decision

On 19 December 2026 the owner accepted **Phase 4.3 — Cycle prevention and acceptance** at `97bbea7c155a34fb0b79457a8f9b5d2c6122e49e` on `architecture/cycles`. **Phase 4 is complete.** This revision is the accepted engineering baseline. The [Phase 4.3 acceptance record](ORCHESTRATION.md#phase-43-acceptance) summarises the independent evidence and remaining limits.

On 19 December 2026 the owner accepted **Linux v1.2.0** at `fbbf399297c8d1d84b509d79559a8e077b7e71de` after the desktop upgrade and all 68 checks passed. Merge `af42e5b` integrated Phases 3 and 4. Use the [accepted Linux reference](RECOVERY_GUARANTEES.md#accepted-linux-reference) for comparisons. D20 and D21 remain deferred to Linux maintenance. The owner authorised publication of v1.2.0 and it was published to the private repository. Windows remains on hold.

On 19 December 2026 the owner authorised Phase 5. Start from the accepted Linux v1.2.0 runtime on `architecture/scheduler`. Keep the published build unchanged during development.

On 19 December 2026 the owner accepted **Phase 5.1** at `8e0f4fda452de236aaa782df6fc78194566bd2c5` and authorised **Phase 5.2** on `architecture/workflows`. The [scheduler acceptance record](ORCHESTRATION.md#phase-51-acceptance) covers independent verification. Demonstrate automatic implementation-to-test handover across restart before advancing to review automation.

On 19 December 2026 the owner accepted **Phase 5.2** at `0ba58e7a3938f3b97c0a43c3d91f123f286e6646`. See the [workflow acceptance record](ORCHESTRATION.md#phase-52-acceptance). Address D50 Stop latency before automated correction routing. Phase 5.3 and distribution remain separate decisions.

On 19 December 2026 the owner authorised local integration of the accepted workflow code and the Antigravity UI with the adjustable drawer at `d76ecdd`.

On 19 December 2026 the owner accepted [Linux v1.3.0](https://github.com/Keeladin/codex-workbench/releases/tag/v1.3.0) at `68a81ae1209d1a20be56d41cb817b7145231a137`. All 68 checks passed, including the desktop upgrade. All 77 installed files matched the package. The three published assets matched the reviewed files after download. Resolve D50 before automated correction routing in Phase 5.3.

## Phase 5 engineering checkpoints

1. **5.1 — Persistent assignment queue.** Exercise 25 assignments with four slots, changing capacity, priority, dependencies, occupied worktrees, owner withdrawal and restart. Recover from recorded execution evidence without replaying uncertain work.
2. **5.2 — Workflow and verified handovers.** Connect implementation and testing workers, verify scoped results, detect overlapping edits and pin the assembled candidate.
3. **5.3 — Independent review and corrections.** Route findings directly to the responsible worker. Preserve budgets, invalidate stale approvals and require fresh independent review after correction.
4. **5.4 — Packaging and owner review.** Bind mandatory verification to exact artifact digests. Demonstrate the complete [workflow](ORCHESTRATION.md#phase-5-workflow) across a restart with no routine manual handoffs. Leave acceptance, integration, deployment and publication to the owner.

### Phase 4.2 acceptance and original Phase 4.3 brief

On 18 December 2026 the owner accepted **Phase 4.2 — Internal Orchestration API** at `9e361748d643fa668f35cde841f79061949536e2` on `architecture/orchestration`. Independent review closed D35 and D36 with zero recorded blockers. The [Phase 4.2 acceptance record](ORCHESTRATION.md#phase-42-acceptance) covers the evidence, limitations and an observation on the previous build.

The owner authorised **Phase 4.3 — Cycle prevention and acceptance** on `architecture/cycles` from that exact revision. Apply the [cycle prevention rules](ORCHESTRATION.md#cycle-prevention) and [acceptance exercise](ORCHESTRATION.md#phase-43-acceptance-plan) to both desktop callers and the internal API. Renaming work, replacing an agent, delegating the same work or restarting Workbench must never restore an exhausted budget.

### Phase 4.1 acceptance and original Phase 4.2 brief

On 18 December 2026 the owner accepted **Phase 4.1** at `1e32bc0fb04598dd030a07b81d576176a1de10a0` on `architecture/ledger` as the engineering baseline for Phase 4.2. Independent review closed D29, D30 and D31 with zero recorded blockers. The [ledger acceptance record](ORCHESTRATION.md#phase-41-acceptance) preserves the evidence and limitations.

The owner authorised **Phase 4.2 — Internal Orchestration API** on a separate `architecture/orchestration` branch from that baseline. The [integration checks](ORCHESTRATION.md#phase-42-integration) covered three steps.

1. **4.2.1** — Introduce a versioned in-process API and move ledger access onto a worker.
2. **4.2.2** — Use the same commands for Chat and Agents. Begin with launch and exact Stop, then cover steering and replies.
3. **4.2.3** — Verify reconciliation, restart recovery and desktop responsiveness with both callers.

Linux v1.1.0 remains the release reference. D20 and D21 stay deferred to Linux maintenance. Merge, publication and distribution require separate owner decisions.

### Phase 3 acceptance

On 18 December 2026 the owner accepted **Phase 3** at `e9816ae062bb9413a994e21756e99b3207f70b57` on `architecture/events`. Independent Linux review passed all 544 launch cases and 96 recovered completions. Replay covered 16,260 frames with no drops. D20 and D21 remain deferred to Linux maintenance.

This commit is the engineering baseline for Phase 4, which covers persistent execution and decision recovery. Linux v1.1.0 remains the release reference. Merge and distribution require separate owner decisions.

### Reference build and original Phase 3 brief

On 18 December 2026 the owner accepted [Linux v1.1.0](RECOVERY_GUARANTEES.md#accepted-linux-reference) at `190521e` as the reference build. Phases 2.2–2.4 are complete. The supervision branch joined `main` in `a4ce98a`. The release tag and its three artifacts remain the reference for comparisons. Rebuilding from a later checkout includes subsequent project library changes.

The owner authorised Phase 3 on the separate `architecture/events` branch. Unify live delivery for Chat and Agents and make sanitised event traces replayable offline. Verify intermediate locks, authority, checkpoint eligibility and intended actions against independent expectations. Keep persistent action recovery in Phase 4. Windows remains on hold pending a separate owner decision.

The [findings register](FINDINGS_REGISTER.md) tracks D20 and D21 for maintenance. Use the [release criteria](RELEASE_ACCEPTANCE.md#release-decision) for subsequent candidates.

For supervision changes, retain the original tests and the fixed **544-case benchmark**. Run the same cases against pinned control and candidate revisions. Require all 256 execution-order, 240 operation-notification and 48 retention cases to pass on the candidate. Report exploratory cases separately and preserve any new failure of a [recovery guarantee](RECOVERY_GUARANTEES.md) with a matched control. A passing benchmark alone cannot close a finding.

## Authority and project memory

- The deterministic supervision code decides which actions are permitted. Keep connection, conversation, turn, operation, request and assignment identities distinct. Check current policy and the exact evidence shown to the operator at the moment of action.
- The Director may propose a library update. Keep the operator's original correction separate from its interpretation and record whether it applies to a conversation, a project or all projects. Human approval is required to promote guidance. A learned preference can never grant permission.
- The Director cannot expand its sandbox, approve its own actions, answer permission prompts or submit interactive answers on the operator's behalf. Integration, deployment and publication remain owner decisions.
- Use the existing project library, findings register and verification matrix now. Phase 6 adds retrieval and curation. Storage engine, indexing method and hosting location remain open decisions.

## Maintaining this roadmap

For each phase, record the pinned candidate, evidence, unresolved risks and owner decision. In handovers and reviews, distinguish checks that passed, failed, were blocked or never ran. Independent reviewers verify and close findings. Update the roadmap when the owner changes the sequence or accepts a phase. Keep raw traces, private prompts, credentials and machine-specific details out of versioned documentation.
