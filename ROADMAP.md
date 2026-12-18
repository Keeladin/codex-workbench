# Codex Workbench official roadmap

Adopted 18 December 2026 · [Project library](README.md#project-library)

Workbench is a human-supervised engineering environment. An operator should be able to tell which agent is working, what it was authorised to do, what changed and which evidence supports the next decision. Chat and Agents must give the same answer for the same evidence.

## Sequence and acceptance

Phase numbers describe engineering dependencies. Each phase needs evidence before the owner decides to advance. A roadmap entry grants no permission to execute work, merge a branch or publish a release.

| Phase | Objective | What demonstrates readiness |
| --- | --- | --- |
| 2.2 | Evidence ingestion and retention | A resolved request still identifies the running turn. Equivalent operation details produce the same approval decision across delivery orders. Evicted details require fresh verification. |
| 3 | Unified live event processing and recorded event replay | Chat and Agents use one event pipeline. Replaying a sanitised trace reproduces each intermediate permission, lock and intended action against independent expectations, with no external effects. |
| 4 | Persistent execution and decision ledger | After a restart, Workbench distinguishes queued, dispatched, uncertain and confirmed actions. It reconciles uncertain delivery before any retry and prevents duplicate replies and checkpoints. |
| 5 | Structured agent assignments and verified handovers | An assignment records the role, scope, worktree, starting revision, permissions and acceptance checks. A handover ties commands, changed files, test outcomes and outstanding work to the exact turn and final workspace snapshot. |
| 6 | Project knowledge library | A search returns an approved decision, its rationale, supporting tests and applicable revisions. Superseded advice points to its replacement. Private review evidence stays private. |
| 7 | Director in observation and advisory mode | The Director identifies stalled or overlapping work, cites evidence and proposes a correction, assignment or handover. It has no execution privileges. |
| 8 | Director learning and controlled coordination | The owner can inspect, edit and revoke learned guidance. Only explicitly delegated transitions can run within their original scope. A policy change or uncertain execution pauses coordination. |
| 9 | Multi-provider agent integration | Each provider declares its capabilities and maps its events into the common supervision model. Unsupported operations remain disabled. Adapters pass the same safety tests. |
| 10 | Distributed execution through Gateway | Each action is bound to an authorised device, workspace and execution. A disconnect or duplicate delivery cannot cause a second dispatch or transfer authority to a different device. |

## Current decision

At adoption, Phase 2.2 was awaiting independent review of `6b77ef8` on `architecture/supervision`. D15 covers execution evidence after decision resolution. D16 covers consistent operation validation and retention. The [findings register](FINDINGS_REGISTER.md) and [release criteria](RELEASE_ACCEPTANCE.md#release-decision) govern current status. Keep the Windows port on hold pending Linux acceptance and owner approval.

For supervision changes, retain the original tests and the fixed **544-case benchmark**. Run the same cases against pinned control and candidate revisions. Require all 256 execution-order, 240 operation-notification and 48 retention cases to pass on the candidate. Report exploratory cases separately and preserve any new failure of a [recovery guarantee](RECOVERY_GUARANTEES.md) with a matched control. A passing benchmark alone cannot close a finding.

## Authority and project memory

- The deterministic supervision code decides which actions are permitted. Keep connection, conversation, turn, operation, request and assignment identities distinct. Check current policy and the exact evidence shown to the operator at the moment of action.
- The Director may propose a library update. Keep the operator's original correction separate from its interpretation and record whether it applies to a conversation, a project or all projects. Human approval is required to promote guidance. A learned preference can never grant permission.
- The Director cannot expand its sandbox, approve its own actions, answer permission prompts or submit interactive answers on the operator's behalf. Integration, deployment and publication remain owner decisions.
- Use the existing project library, findings register and verification matrix now. Phase 6 adds retrieval and curation. Storage engine, indexing method and hosting location remain open decisions.

## Maintaining this roadmap

For each phase, record the pinned candidate, evidence, unresolved risks and owner decision. In handovers and reviews, distinguish checks that passed, failed, were blocked or never ran. Independent reviewers verify and close findings. Update the roadmap when the owner changes the sequence or accepts a phase. Keep raw traces, private prompts, credentials and machine-specific details out of versioned documentation.
