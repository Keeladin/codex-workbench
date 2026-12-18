# Codex Workbench development

Consult the [official roadmap](ROADMAP.md) when planning a phase or proposing a scope change. Record owner decisions there and keep live finding status in the private register.

For any review or fix, read [the findings register](FINDINGS_REGISTER.md), [release criteria](RELEASE_ACCEPTANCE.md) and [recovery guarantees](RECOVERY_GUARANTEES.md). Run `/usr/bin/python3 -B packaging/findings.py list` in the primary checkout. Match related findings and shared rules before changing code. Check the affected paths in both supervisors.

For Phase 4 and later, consult the [orchestration design](ORCHESTRATION.md). Tie each assignment to the owner's versioned objective, criteria and limits. Keep unsuccessful approaches and remaining budgets across handovers. Verify cycle prevention and equivalent UI and API effects before advancing.

## Independent reviewer

- Pin the exact candidate commit and package checksums. Test a disposable copy. Report required checks separately from exploratory testing, including failed and unavailable checks.
- In a writable review, **log each new finding directly** using `packaging/findings.py add`. Add evidence to existing IDs with `update`. Use only the primary checkout's private register. Keep tracked files, application data, branches and release artifacts untouched. Confirm saved IDs with `show` and include them in the handover. Do not log a clean run as an issue.
- Respect explicit read-only instructions, sandbox restrictions and isolated worktrees. If the register is unavailable, return the exact proposed entries marked **unsaved**. Never request wider access just to log a finding.
- Independently retest fixes on the candidate. Record verification and closure or reopen with evidence. Keep editorial judgement independent of earlier test results.

## Developer

For execution changes, use the [shared supervision model](SUPERVISION.md). Define the permitted effects in the core, test both adapters and keep callbacks free of independent policy decisions. Retain the failing trace and its passing control. Check intermediate privileges and outgoing requests as well as the final display.

- Read open findings before planning work. Reproduce the smallest failing case with matched controls on trusted builds. Inspect requested actions as well as final state. Preserve prior reproductions.
- For every supervision change run the [fixed 544-case benchmark](test_launch_boundaries.py) with the original launch suites. Use the same driver on a pinned control and candidate. Require all named cases to pass on the candidate and report per-group deltas. Add new exploratory cases separately so the benchmark stays comparable. A new violation of a required guarantee still blocks sign-off.
- Record the investigation, fix commit and regression test against the same ID. Update the findings index, durable defect history and verification matrix with sanitised evidence. Leave verification and closure to the reviewer.
- Run the [release checklist](RELEASE_ACCEPTANCE.md) before sign-off. Only the project owner approves distribution.

Use isolated profiles and disposable Git repositories, histories and package roots. Keep credentials, private paths, raw logs, prompts and workspace contents out of records. Do not publish or push review data.
