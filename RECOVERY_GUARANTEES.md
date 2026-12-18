# Recovery guarantees

Use this register before changing execution supervision, saved history, approvals or agent activity. Each row identifies a failure that has a permanent test. For a new defect, first reproduce it on the reported build with a control case. Record the first failing version only when an earlier version passed the same test. Keep the original fixture when adding neighbouring cases.

## Architectural guarantees

Each independent review starts with this table. Each row describes an observable result, shared code that enforces it and the point at which the operator can act. Keep the IDs stable across releases.

| ID | Rule | Where to check |
| --- | --- | --- |
| G01 | Foreground and background recovery must verify execution independently of activity size or task linkage. A fresh, matching idle observation releases the workspace. Incomplete active recovery permits only exact Stop and Recheck. | `inspect_execution_history` in [agent_pool_model.py](agent_pool_model.py), [workbench.py](workbench.py) and [agent_pool_ui.py](agent_pool_ui.py) |
| G02 | Require explicit complete activity and matching thread, turn and item identities for a recovered checkpoint. A missing list is unknown. An explicit full empty list can establish zero activity. | `validate_item`, `validate_activity` and `complete_activity` in [execution_evidence.py](execution_evidence.py), [session_history.py](session_history.py), [workflow_ui.py](workflow_ui.py) and Agents |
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

## Verification matrix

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

### After every review

1. Match each finding to a rule. Distinguish an existing gap from a regression or an incomplete new feature. Reproduce the smallest failing case and its control on the affected and prior versions.
2. Trace all callers of the shared code. Compare foreground and background behaviour, with and without a task, across normal operation, disconnect and restart. Check both actions attempted and persistent results.
3. Add a defect row and a permanent test before closing the finding. Preserve the original case when adding a variant. If a new rule is needed, add its ID, checks and affected components together.
4. Run the same fixtures on both trusted archives. Update the matrix and record any untested boundaries, the commit and the test environment. A rule with a failed check stays open. An unavailable check stays unverified. Never report a percentage as proof of complete coverage.

## Release comparison

Run the same candidate-owned tests on two trusted builds from a Linux desktop. In a Git checkout, pass the previous release commit as the baseline. For an extracted source distribution, pass both source archives.

```sh
/usr/bin/python3 -B packaging/compare_releases.py --baseline 29d05c4
/usr/bin/python3 -B packaging/compare_releases.py \
  --baseline dist/v1.0.15/codex-workbench-1.0.15.tar.gz \
  --candidate dist/v1.0.16/codex-workbench-1.0.16.tar.gz --json
```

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
