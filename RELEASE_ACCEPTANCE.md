# Codex Workbench — release acceptance checklist

Use this checklist for every release candidate. Record the exact Git commit, target OS, CLI version, package version, test environment and results. Mark each gate PASS, FAIL, BLOCKED or NOT RUN. Never count a blocked check as passing; repeat it on a supported unrestricted desktop. Test with disposable workspaces, accounts/fixtures and package roots wherever possible. Never change production work or send actual prompts merely to run an automated test.

## Release decision

Run two separate parts of the review. **Acceptance** repeats the required checks below on the exact candidate. **Exploratory testing** challenges assumptions and searches for new failure modes. Record each finding in the [findings register](FINDINGS_REGISTER.md). Judge severity by the observed impact and safe recovery options. Record how the issue was reproduced, including any simulated conditions.

| Severity | Meaning | Release decision |
| --- | --- | --- |
| Critical | Data loss, unauthorised execution or a security compromise | Block distribution until independently verified and closed. |
| High | Wrong execution ownership, an unrecoverable workspace, or another failure of a core safety guarantee | Block distribution until independently verified and closed. |
| Medium | Recoverable disruption or incomplete functionality with a safe path forward | Schedule a fix. Record impact, workaround, owner and target in the handover. |
| Low | Presentation issue, minor inconvenience or small usability defect | Keep in the prioritised backlog. |
| Improvement | Proposed enhancement with no broken promise | Consider in future planning. |

A failed mandatory check always blocks sign-off, regardless of the severity assigned to an associated finding. A blocked or unrun check remains unverified. Retest unavailable checks in a suitable environment. Keep an issue detected during exploration in the backlog when it is Medium, Low or Improvement and all required checks still pass. Promote a newly discovered failure of a required guarantee to the corresponding acceptance check and preserve its reproduction.

### Sign-off

1. Record the candidate version, full Git revision, artifact hashes, test environment and pass, fail, blocked or unrun counts. Verify the immutable candidate even if review documentation advances on the development branch.
2. Run `/usr/bin/python3 -B packaging/findings.py check` in the primary checkout. Report each open blocker ID, all deferrals and any findings that could not be saved. Include previous builds' unresolved findings. A fix awaiting independent verification stays open.
3. Report **HOLD** for open blockers or failed required checks. Report **PENDING EVIDENCE** for missing checks, unavailable register, outstanding independent review or untriaged findings. When both apply, report HOLD and list missing evidence too.
4. Report **ELIGIBLE FOR OWNER REVIEW** only when required checks pass, independent review is complete, all findings are accounted for and no blockers remain. Include manual desktop upgrade and launch evidence for public distribution. Only the project owner authorises publication. A passing register check alone never grants approval.

## Review and release procedure

Use the [architectural guarantees, defect register and verification matrix](RECOVERY_GUARANTEES.md) together. For every finding, record the rule ID, affected paths, last passing and first failing builds when known, reproduction and control, and the test that protects the correction. Report changes in passing cases by rule. Keep the original cases when broadening the matrix.

Use the primary checkout for the findings check. Run build and application checks from the pinned candidate in an isolated checkout with its original release artifacts available. Run the candidate's comparison tool on the previous and candidate source archives. Capture the `--json` result for the handover. Missing or unclassified cases make the comparison incomplete. Repeat all other acceptance checks separately.

## Gates

| Gate | Required evidence |
| --- | --- |
| Build and source integrity | Clean intended branch, Python compilation, whitespace check, allowlisted package/source payload, matching version metadata, checksum verification and byte-identical rebuild from the source archive. |
| Cross-version recovery | Run the [same fixtures](RECOVERY_GUARANTEES.md) against the previous and candidate source archives. Record the two versions and every result. Resolve all candidate failures before sign-off. |
| Distinct D09–D12 cases | Run the candidate's `packaging/check_recovery.py` against the previous and candidate source archives. Validate all 38 case names and results. Preserve both reports and rerun the original 48 comparisons separately. |
| D09 • Active authority | Confirm exact Stop and Recheck without interaction when activity is missing, including unlinked foreground recovery. Verify that a held decision stays inactive through incomplete retries and recovers after a full read. |
| D10 • Live item ownership | Test both supervisors before and after a request. Inject a conflicting thread, turn or item ID. Verify no foreign rendering or caching, no actionable preview, and no approval from a stale callback after a successful Recheck. |
| D10 and D13 • Command approvals | Run the candidate's `packaging/check_approvals.py` on both source archives, covering 40 recovery cases and 36 command update cases. Save the two JSON results. Require every case to run and the candidate to pass all 76. Use simulated requests and a mock transport. |
| D10 • Recheck scope | A command cannot recover from a file change, message, different command, wrong directory, completed operation or missing details with the same ID. Test the reverse type mismatch too. Recheck must begin after the last conflict. |
| Launch and reconnect | Run `test_execution_flow` and `test_transition_replay`. Require all 320 paired traces and 36 boundary cases, including obsolete callbacks during the next attempt, initial idle, new activity and malformed acknowledgements. Test both task modes. |
| D15 • Launch activity | Run `test_launch_consistency`. Require 40/40, including the eight replacement Stop checks. On native GTK, resolve the first request before idle and renewed activity. Keep the draft and lock through the delayed reply. Recheck must target only the replacement with no disputed checkpoint. |
| D16 • Launch evidence | Require all 80 operation cases, including both delivery methods and request orders. Keep all 32 fresh verification checks. In both GTK panels an old button must remain inert after Recheck. Only the current exact approval can respond once. |
| D15 and D16 • Fixed benchmark | Use the [same 544 cases](RECOVERY_GUARANTEES.md#phase-22-evidence-ingestion-and-retention) on both source archives. Require the candidate to pass 256 activity, 240 notification and 48 retention cases. Check the exact case names, outcomes and effects. Missing, skipped or substituted cases leave acceptance incomplete. Require native checks for a resolution before a delayed request in Agents and conflicting post-acknowledgement buttons in both panels. |
| D16 • Extended retention | Run `test_evidence_retention` separately. Cross the 512 observation and 512 marker limits. Unverified replay cannot enable a decision. Retain pinned controls, reject stale history, recover exact actions after fresh verification and reset on retirement. |
| D17 • Exact file revision | Run `test_file_revisions` and the native Chat and Agents button checks. Return stale A after live B during a read. Neither old nor new controls may accept A. Require a complete matching B before one response. Repeat with paginated history, a failed read and mixed sources. |
| D18 • Preview retention | Compare 511, 512 and 513 completed changes with equivalent commands. A new exact preview remains usable. Closed IDs stay closed. Repeat with completion before request resolution and at the retirement limit. Verify decline remains available. |
| D18 • Finality after a failed read | Observe a patch during a failing Recheck. Confirm its exact completion with fresh inline or paged history. Replay it as active. Both new and old buttons must refuse acceptance in Chat and Agents. Repeat for failed and declined items. A completion from a read that predates a new patch must leave that patch recoverable. |
| D19 • Retention feedback | Keep a command request open through 8,192 distinct file completions and one more. A request without an observed item must immediately show why approval is disabled. Verify one decline, no stale acceptance and an unchanged observed command control in both panels. |
| Shared supervision | Run `test_supervision` and `test_supervision_sequences`. Require matching effects in chat and Agents, linked and unlinked. Check intermediate authority and stale callbacks. |
| D14 • Request identity | Use the same candidate-owned `packaging/check_request_replay.py` on both trusted source archives. Require all 24 identical controls and all 96 conflicting cases on the candidate. Verify old and new native callbacks, failed rejection delivery and all three delivery timings. Keep independent verification separate. |
| D13 • Decision freshness | Deliver changed commands and directories before, after and repeatedly around a request in both supervisors with and without tasks. Use real GTK controls to click old and current buttons before and after a fresh Recheck. Expect no stale approvals and one response to the current valid decision. Verify a change to cached details at click time also prevents acceptance. |
| D11 • Foreground checkpoint | Count verification requests before transcript loading. An exact pending assignment reads its own activity. With 1, 11, 12 or 13 newer turns require zero unrelated item reads, no stale handover and a retained task link. |
| D12 • Agent retry race | Start the next turn during a passive read. Click Recheck before and after a late success or error. Confirm that no stale result can unlock or replace the new operation. |
| G01 • Foreground recovery | Lose the Stop reply after completion with and without a linked task. Repeat at 2,048 and 2,049 items and 9 MiB. Test acknowledged controls too. Keep the lock through uncertain or changed evidence and verify a fresh matching idle result before release. |
| G02 • Evidence integrity | Run equivalent inline and paged responses through both supervisors. Reject wrong item ownership and duplicates. Distinguish missing activity from an explicit empty full list. Confirm no partial handover or interactive authority on invalid evidence. |
| G03 • Passive retry | Confirm the original assignment before reading details and after the read. On a later turn, record the requested turn IDs. Require zero unrelated reads and no automatic checkpoint. Confirm manual review across reload, including page two. |
| G04 • Writer scope | Use exact and foreign writer errors for each supervisor. Retry manually after release. Check retained drafts, a single request on double click and no accidental unlock. |
| Background activity limits | Exercise 2,048 and 2,049 small items and a 9 MiB item through the CLI. Confirm exact Stop for active work and release only on verified idle. Restart, fail a passive retry and recover the exact assigned handover once. Reject changed or foreign evidence. |
| Activity replay and previews | Replay 200 MCP operations and the last failed command. Expect stable rows, one omission and one failure. Verify the latest failed command at 101 and visible partial coverage at 81 paths. |
| Offline tests | All tests in `python3 -m unittest discover -q` pass, including isolated dpkg unpack/reinstall/remove and preservation of user data. |
| Native desktop | Run the real GTK smoke suite using an isolated temporary profile; verify compact controls, resize/collapse, Markdown, keyboard focus, accessibility, terminal, Git, workflows, reference, attachments and skills. |
| Normal execution | Exact session/turn IDs for start, resume, completion, interrupt, steering, approval and questions; no implicit sends or approvals. |
| Unexpected disconnection | Known unsent or rejected first prompt remains recoverable, uncertain delivery is never replayed, draft/attachment/skill and task linkage stay scoped, failed RPCs keep appropriate locks. |
| Archived agents | Verify archive detection across restart, cancel and selection changes, failed or mismatched restore, Recheck only, exact restore and fresh runtime verification before unlocking. |
| Interactive execution evidence | Deliver approval, permission and question requests for B before its start, then A's completion. Check switching, launch, Stop and checkpoint ownership after each event. Confirm stale and foreign requests leave a known active turn intact. |
| Conflicting outcomes | Disconnect twice, including after a failure but before receiving history. Verify a consistent failure produces one checkpoint. Check contradictory terminal and running results, bounded retries and registry reloads. Verify the same ID never regains privileges and the dispute generates no checkpoint. Verify a different active turn can recover on the same page. |
| Adaptive history | Read 2,288 messages over 13 turns and 27 MB across 12 turns. Check text, order and cursor continuity. Verify a single over-budget turn leaves both neighbors readable. Reject mismatched smaller pages. |
| Exact history retry | Omit a turn on page two, reconnect and add a new turn. Retrieve only the omitted ID without moving the older cursor. Repeat with 15 new turns, retry first, then load older messages and compare the whole sequence with a no-retry control. Reject a foreign response and discard late results after switching sessions. |
| Resumed assignment | Finish the linked turn during verification and before the transcript arrives. Check that a single saved handover includes verified commands and files. Withhold incomplete captures until retry. |
| Checkpoint timeouts | Simulate 2, 34, 36 and 45 seconds. Repeat the real desktop timeout. Verify idle recovery and Retry checkpoint only after fresh metadata. Keep the lock on expired or foreign fallback results. |
| Activity retention | Check 200, 201, 202 and 2,288 operations, including an early failure, rename and repeated hydration. Keep totals stable, limit visible operations and flag truncation. |
| Concentrated history | Read 20 messages of 450 KB in one turn. Verify exact text, chronological order, reduced batch size and continued connection. Test image deferral, a single 9 MiB item, suppression on reconnect and explicit retry. |
| Oversized reply isolation | Reject only the correlated saved-item reply. A wrong turn, unrelated method, malformed stream or incomplete frame must stop the transport. Never repeat a prompt or decision. |
| Missed completion | Reopen a pending assignment after a missed completion. Fail the item read and verify the incomplete state. Retry with exact command and file items. Verify one correct handover after reload and none if newer work intervened. |
| Long conversation recovery | Open a saved page containing more than 8 MiB of command output in total. Reconnect to the selected thread with MCP startup notifications in flight. Verify intermediate messages and final replies, older pages, failed item reads, and a switch away before the last reply arrives. |
| Item verification | Supply mismatched turn IDs, repeated item cursors and a changed revision during Recheck. Confirm no partial history, approval or restored controls. With matching evidence, verify the latest file preview in both the chat and the agent drawer. |
| File approval integrity | Change a patch before resume and during Recheck in the main chat and Agents. Fail history, then return missing, older and matching items. Only a full matching preview can enable approval. Earlier buttons must stay invalid. |
| Execution permissions | Change the sandbox or approval policy with no decisions, an existing decision, a resolution or a new request. Verify only exact Stop and Recheck remain available until the original policy returns. Check writable roots and temporary folder access. |
| Request replay | Repeat rejected commands, file changes, permissions and questions during and after retry. Expect one reply per request on that connection, even after a transport error. |
| Unseen work | Close during a pending checkpoint, then finish another turn before reopening. Check one and thirteen newer turns. Preserve the task link, withhold the stale checkpoint and verify the no-newer-work control saves just once. |
| Checkpoint continuity | Deliver matching and conflicting completions during Stop. Exit before and after the interrupt reply without Recheck. Reopen in a fresh process. Verify one checkpoint for the matching pair, zero for the dispute and the task link intact in both cases. |
| Decision resolution | Resolve a foreground approval and a blocking question during Recheck. Fail resume, fail history, time out and return a foreign page. Retry with duplicate requests. Verify immediate removal, erased answers, no responses, no reappearance and correct steering. |
| Delayed historical activity | Send unseen historical requests and starts after launch acknowledgement. Verify the same assignment, policy and exact pending decisions before restoring controls. Check older pages, policy changes, failed retries and a newer replacement. Reopen before verification and confirm that newer finished work prevents the original checkpoint. |
| Stop event ordering | Run all six orders of error, completion and interrupt rejection for foreground and background turns. Check the lock after every event. Verify the new turn before enabling Stop. A successful interrupt with duplicate early completions must save exactly one eligible checkpoint. |
| Launch event ordering | For each command, file, permission and question request, permute the request, completion and launch reply. When the request arrives before the launch settles, verify continuous locking and no mixed checkpoint. Repeat with an older request on the second page, a failed history lookup and a disconnect during verification. |
| Pending agent decisions | Fail two history checks and change the returned permissions. Keep approvals and draft answers inactive. Restore only on a matching assignment and policy. Check server resolutions, duplicate request IDs, stale approval buttons, steering and answer erasure. |
| Failed execution verification | On first open and reconnect, return active metadata followed by an RPC error, a timeout or a wrong-thread page. Verify that Recheck remains available while Send, workspace switching, launches, Stop and steering stay disabled. Replay an old completion. Verify no checkpoint or unlock before fresh verification. |
| Interrupted controls | Reject Stop with an identity mismatch, including after a scoped error notification. Keep pending decisions inert. Check a fresh same-turn recovery and a different verified turn. Verify independent background agents retain their controls. |
| Launch ownership | Leave page two unopened. Replay old starts, completions and each request type while a prompt awaits acknowledgement. Verify draft retention, no premature assignment, one correct checkpoint for a fast turn, and Recheck on a lost reply or a different outstanding start. Exercise both sides of acknowledgement. |
| Historical identities | Resume with metadata only. Load interrupted A on page two, link a task, then launch B. Replay A's completion and each request type before and after B's acknowledgement. Verify continuous locking and one checkpoint for B only. Reject malformed or foreign pages without retiring any ID. |
| Buffered requests | Resume with B running and A interrupted. Buffer stale A, valid B and already resolved requests. Verify no premature controls, Stop targets B, only B's pending request appears once and B's completion releases the workspace. Repeat with a delayed start for A. |
| Out-of-order events | Test both foreground and background execution. Old completion after a newer turn starts; old completion after an idle-to-active status but before the new ID; events during reconciliation; bounded conflict retries; no unrelated workspace unlock or checkpoint. |
| Long history | Confirm old pending identity at the 11/12/13 newer-turn boundary; follow opaque cursors; validate head again after scanning; reject repeated cursor, duplicate IDs, conflicting responses, cap exhaustion and incomplete evidence without unlocking. |
| Configurable concurrency | Check legacy profiles default to four, failed saves retain the previous value and a raised limit permits a fifth slot. Lower the limit below active usage. Stop and Recheck remain available under their existing rules. Recheck capacity at dispatch and replay against the recorded value. Keep the roster, worktree and uncertainty checks independent. |
| Concurrent agents | Distinct worktrees, exact interruption, lock retained across restarts, no steering/approval/questions for unidentified or untracked assignments, normal acknowledged assignment still works. |
| Task ownership | Rejected launch rollback, verified replacement transfers linked task, exact original delegated turn generates one checkpoint; subsequent or ambiguous work generates none automatically. |
| Archived drafts | Confirm/cancel restore; external archive during disconnection; copy text, attachments and skills without moving original or automatically sending; preserve another new-session draft; previously active/uncertain source remains locked until reconciled. |
| Isolated real app-server | Run loopback integration against the supported installed CLI without live model, GitHub or MCP account changes. Include actual protocol history pagination, archive APIs, native inputs and exact-turn interruption. |
| Installation lifecycle | Disposable package root install/reinstall/remove, separate fresh-user profile, correct application launcher and runtime dependencies, data preserved. After source launcher removal, verify that GTK resolves and decodes the packaged icon and check the GNOME dock and app grid. Manually verify the supported system package upgrade and ordinary desktop launch before public distribution. |
| Independent review | Reproduce earlier findings, investigate adjacent cases and record any remaining limitation. Record findings by ID. Any open Critical or High issue blocks distribution, including a fix awaiting independent confirmation. |

## Linux commands

From the project checkout, using the system Python and the actual supported desktop session:

```sh
git status --short --branch
git diff --check
/usr/bin/python3 -m compileall -q -x '/dist/|/\.git/' .
/usr/bin/python3 -m unittest discover -q
WORKBENCH_TEST_REAL_TIMEOUT=1 /usr/bin/python3 smoke_ui.py
/usr/bin/python3 test_app_server_lifecycle.py
version=$(/usr/bin/python3 -c 'from release_info import VERSION; print(VERSION)')
# Rebuild a pinned candidate in a fresh directory. Preserve the original artifacts.
rebuilt=$(mktemp -d) || exit 1
trap 'rm -rf -- "$rebuilt"' EXIT
/usr/bin/python3 packaging/build_release.py --output "$rebuilt"
(cd "$rebuilt" && sha256sum --check SHA256SUMS)
diff -qr "dist/v$version" "$rebuilt"
```

The offline suite includes the fixed launch benchmark. For comparable per-case JSON, run the candidate's driver once per trusted build in a fresh process. Define `previous` and `candidate` as source archive paths and `evidence` as a private directory outside the checkout. Keep the control result even when the previous revision has known failures.

```sh
/usr/bin/python3 -IB test_launch_boundaries.py "$previous" > "$evidence/previous.json"
/usr/bin/python3 -IB test_launch_boundaries.py "$candidate" > "$evidence/candidate.json"
```

Exit 0 requires all 544 cases. Exit 1 means the matrix completed with a failure. Exit 2 means the driver could not complete. Verify both JSON reports before comparing. Use `--schema DIR` with an installed CLI schema export to validate the injected inputs. Keep the independent reviewer's original harness and the 40 and 80 case launch suites as separate controls.

For Phase 2.3 also compare the [388 exploratory cases](RECOVERY_GUARANTEES.md#phase-23-file-revision-integrity-and-preview-retention) on the same revisions with the private review driver. Keep their names and outcomes separate from the fixed 544 cases. A new violation of a required guarantee still blocks sign-off.

For Phase 2.4 repeat the [380 lifecycle and retention cases](RECOVERY_GUARANTEES.md#phase-24-operation-lifecycle-finality) separately from the 544 and 388 suites. Compare the exact named cases and mock responses on the pinned control and candidate. Run the native button checks in both supervisors. Leave independent verification to the reviewer.

The release command enables a real 45-second GLib timeout with a deliberately unanswered fixture request. Omit the variable for faster local iterations with simulated deadlines. The GTK suite requires a functioning desktop display (for example the logged-in session's Wayland display). The app-server suite requires a local loopback listener and the installed Codex CLI. Do not use the real user's project or configuration for test fixtures.

The isolated dpkg test may be BLOCKED in a restricted sandbox that disallows file ownership changes; it must pass on the unrestricted supported Linux desktop. Do not weaken the test or use privileged bypasses simply to obtain a green suite.

The automated suite does not replace manual acceptance: finish active turns, close the existing application, upgrade from the verified package, launch through the desktop entry, confirm account and workspace selection, and exercise normal operation before distribution. Keep manual results distinct from automated results.

Windows development stays separate from Linux maintenance until the Linux reference behavior is accepted. On Windows, run equivalent native packaging, filesystem and process integration tests; Linux passing results do not qualify the Windows build.

## Phase 3 event replay

- Keep the Linux v1.1.0 reference immutable. Compare by commit and artifact digest even if builds share a version string.
- Run `/usr/bin/python3 -B -m unittest test_live_events test_event_trace test_replay_policy test_response_trace test_checkpoint_trace test_question_trace test_decision_trace`. Compare the exact intermediate controls and actions with independent expectations on both surfaces. Check the original unmodified benchmark separately with recording off and on.
- Exercise opt-in, pause, clear, export failure, retry and private permissions on a disposable native desktop profile. Confirm support reports and packages exclude trace data.
- Verify that replay rejects dropped, malformed and oversized inputs, mismatched targets, duplicate replies and stale permissions. Require offline replay with no GTK, RPC, account or task-store dependencies.
- Compare all 120 recorded replies against the transport, including the 96 conflicts. Check uncertain delivery separately. Match checkpoint attempts to the disposable task store before saving. Reject the ten altered copies, a duplicated matching proof and a checkpoint copied into an unlinked completion.
- Test direct completion and both Stop orders on linked and unlinked assignments. Move the write and proof together, change the entry association and try a premature write. Check legitimate terminal launch replies, recovery and final Git refreshes.
- Require all 96 recovered completion cases in both supervisors. Vary the reviewer, task link, activity read, final item availability and Stop order. Compare actual writes with attempts. Recheck the original v3 recordings offline and confirm exact Stop remains available without granting interaction to restricted sessions. Reject all 102 single-fact changes and missing delegated assignments.
- Verify the explicit selection, current permissions and one-shot reservation against the actual RPC attempt. Exercise both supervisors with two eligible requests, all buttons, stale cards, automatic refusals and uncertain transport. Reject contradictions with and without independent expectations. Earlier development formats must fail closed.
- Run the four explicit-null CLI checks and the 16 controls. Exercise both question buttons, resolution, late callbacks and reused IDs on both surfaces. Confirm answers never enter a trace.
- Use the [event replay guide](EVENT_REPLAY.md) for reproduction. Report exploratory comparisons separately. Preserve the owner decision for any merge or release.

## Phase 4.1 objective and execution records

- Run the [ledger tests](EXECUTION_LEDGER.md#verification) on a disposable profile and pin the exact candidate. Check the external send count and persisted workflow entries, including crashes on both sides of the write. Verify that reopening alone causes zero sends.
- Compete for one action and for the last project slot from separate processes. Check usage before and after a timeout, a rejected dispatch, a changed objective version and a restart. Verify original ownership and exact Stop targets independently of interactive access.
- Change caller, input revision, worktree, connection, request type and decision. Verify conflicts produce no extra effect. Check missing, corrupted, foreign and insecure storage without destroying the original evidence.
- Keep the 544-case comparison and Phase 3 replay checks unchanged. Verify that private database files, journal files and raw evidence stay out of both packages. Track UI integration and scheduling checks separately.
- Run the [D29–D31 comparison](RECOVERY_GUARANTEES.md#phase-41-action-lifetime-and-record-consistency) on disposable Git exports, source archives and extracted Debian modules. Preserve the original receipt when authorising another Stop. Prove only one reply can reach transport. Recheck both new and already open handles after injected damage, including legacy profiles. The first successful migration must preserve all receipts.
- Run the [historical admission comparison](RECOVERY_GUARANTEES.md#phase-41-historical-admission) on the same three formats. Confirm that worktree reuse, contract amendments and protective Stop remain valid while contradictory histories prevent dispatch. Repeat the one-bit check after a successful read.
- Measure repeated reads on unchanged ledgers at 0, 100 and 500 completed actions. Report the sample count and medians separately from correctness. Measure writer cost and UI responsiveness before routing desktop work through the ledger.

## Phase 4.2 internal API

- Follow the [API exercises](INTERNAL_API.md#engineering-checks) in a disposable profile. Require both desktop callers to preserve the assignment, policy, decision revision and exact Stop target across the worker boundary. Compare ledger observations against transport calls and stored checkpoint IDs.
- Race two workers for the last slot. Lower capacity while a launch is pending. Interrupt session creation and launch separately. Verify a stale callback or idle observation cannot acquire or release newer work.
- Keep the Phase 3 and 4.1 comparisons. Run native GTK with orchestration enabled and an instrumented transport. Measure UI timer gaps during slow ledger work. Check installed CLI integration independently.
- Repeat the [77-case D32–D34 comparison](RECOVERY_GUARANTEES.md#phase-42-dispatch-and-ownership) on all three build formats. Inspect transport calls after worktree changes, verify producer identity after idle recovery and restart, and confirm that edited or refused decisions send exactly once after explicit reselection. Retain the worktree, competing reservation and hashing race controls separately.
- Run the [68 peer worktree, effect and status cases](RECOVERY_GUARANTEES.md#phase-42-peer-worktrees-and-retired-decisions) on the Git export, source archive and Debian runtime. Keep the original 24 worktree controls. Require one initial launch for an unchanged target, zero attempts after a real target change and no second reservation during refresh. Verify reported retirement causes against the exact action in the ledger.

## Phase 4.3 cycle prevention

- Run `/usr/bin/python3 -B -m unittest -q test_cycle_*.py` on a disposable export and source rebuild. Load the same tests against the extracted runtime. Check the [owner exercise](ORCHESTRATION.md#phase-43-acceptance-plan) on both surfaces.
- Compare exact transport attempts, assessment history and remaining allowances across Chat, Agents and the API. Require a matching attempt for both Agent starts. Retain the original manual controls, live authority checks and fixed benchmark.
- Race for the last correction and restart on both sides of commit. An uncertain send permits no automatic retry. An unresolved dispute blocks dependent work. Check usable evidence, partial artifact references and the required owner decision after exhaustion.
- Damage one record in a disposable plan and test an open and reopened handle. Require zero policy callbacks and sends. Recheck the ordered policy even if the row checksum is recomputed. Preserve earlier profiles until a plan is explicitly defined.

## Inspector width control

Repeat smoke_ui.py with the real timeout under separate Adwaita Sans 11 and
Roboto 10 profiles on each runtime. Confirm GTK's actual font, the 340 px
inspector setting and the original two-pixel tolerance. Check all eight tabs
with a pending decision, keyboard resizing, close and reopen, and both palettes.
Confirm that actions remain visible and retain their exact request bindings.
