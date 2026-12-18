# Recovery guarantees

Use this register before changing execution supervision, saved history, approvals or agent activity. Each row identifies a failure that has a permanent test. For a new defect, first reproduce it on the reported build with a control case. Record the first failing version only when an earlier version passed the same test. Keep the original fixture when adding neighbouring cases.

## Release comparison

Run the same candidate-owned tests on two trusted builds from a Linux desktop. In a Git checkout, pass the previous release commit as the baseline. For an extracted source distribution, pass both source archives.

```sh
/usr/bin/python3 -B packaging/compare_releases.py --baseline 45dc805
/usr/bin/python3 -B packaging/compare_releases.py \
  --baseline /path/to/codex-workbench-1.0.14.tar.gz \
  --candidate /path/to/codex-workbench-1.0.15.tar.gz
```

The [comparison runner](packaging/compare_releases.py) uses disposable profiles, simulated RPC responses and GTK widgets. It imports and runs code from both builds. Only use trusted source. It leaves the checked-out branch alone. Pair it with the installed CLI integration suite for real transport limits and opaque cursors.

| Result | Interpretation |
| --- | --- |
| PASS | Both builds meet the guarantee. |
| FIXED | Only the candidate meets the guarantee. |
| REGRESSION | Only the baseline meets the guarantee. Block the release. |
| FAIL BOTH | Neither build meets the guarantee. Check whether the feature existed in the baseline and investigate before shipping. |

A failing candidate returns exit status 1. An interrupted or unavailable comparison cannot establish a pass. Record the two revisions, results and any blocked tests in the release handover. Run all gates in [release acceptance](RELEASE_ACCEPTANCE.md), including tests that require a display, loopback and an isolated package root.

## Reproductions for 1.0.15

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
