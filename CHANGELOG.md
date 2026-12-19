# Changelog

## 1.3.0 — 2026-12-19

- Resize Workspaces and Sessions independently of drawer width and retain the split on restart.
- Navigate eight inspector sections from a vertical rail. The new graphite and amber interface includes light and dark palettes for conversations, diffs and the terminal.
- Schedule work through the internal API with dependency, priority, deadline and budget checks.
- Deliver verified Git snapshots to testing workers and preserve completed work across compatible limit amendments. Check input readability before reserving a tester.
- Known limitation D50: checking many distinct blobs can delay Stop on the shared orchestration worker.

## 1.2.0 — 2026-12-19

- Record supervision events on request and replay them offline to check decisions in Chat and Agents.
- Keep execution history, outstanding requests and owner authority in a private ledger. Reconcile uncertain delivery before retrying.
- Use the internal orchestration API to bind planned work to objectives, dependencies and budgets. Preserve prior attempts across replacements and restarts.
- Verify pinned Git revisions for writable Chat projects and linked Agent worktrees. Preserve live session ownership during recovery and ignore unrelated filesystem changes.


## 1.1.0 — 2026-12-18

- Apply the same execution and permission checks in Chat and Agents during launch, interruption and reconnection. Keep workspace locks and task checkpoints tied to the correct turn.
- Check each approval request against the operation shown to the user. Repeated or resolved requests cannot authorise a second action.
- Keep the latest file revision through failed verification. A stale history response cannot replace it, and a confirmed completion keeps the operation closed.
- Free completed file previews for new work. When evidence limits prevent verification, disable approval, explain why and keep Decline available.

## 1.0.18 — 2026-12-18

- Verify command approvals in chat and Agents against the operation type, command text and working directory. Recheck cannot restore a command approval from an unrelated file change with the same ID.
- Disable approval when a later event contradicts the displayed operation. Check the current preview again when the user clicks Approve once. Old buttons stay invalid after recovery.
- Add 76 repeatable approval checks alongside the 48 original comparisons and 38 recovery checks. Exercise the native approval buttons with mock responses.

## 1.0.17 — 2026-12-18

- Keep steering and decisions disabled until the exact active turn returns complete activity. A verified running turn still permits Stop and Recheck.
- Reject live items with conflicting identities before displaying their contents or using them for approvals. Invalidate affected previews and old callbacks.
- Verify foreground checkpoint ownership before reading saved activity, including when a pending turn has moved to an older page.
- Restore Recheck immediately when new agent work supersedes a pending checkpoint retry. Ignore late replies for the retired request.
- Preserve the 38 independent recovery cases alongside the original 48 release comparisons.

## 1.0.16 — 2026-12-18

- Recover a stopped foreground turn after a lost Stop reply even without a linked task. Require a fresh matching lifecycle check when activity exceeds a read limit.
- Validate the ownership of inline and paginated activity before using it. Keep incomplete checkpoints pending when details are missing.
- Check delegated assignment ownership before reading activity. When newer work supersedes a checkpoint, offer manual review instead of repeating the retry.
- Identify the exact agent conversation held by another writer and explain how to retry without taking over that conversation.
- Link review findings to architectural guarantees and compare 48 cases across seven groups, with machine-readable results and coverage checks.

## 1.0.15 — 2026-12-18

- Verify execution independently of oversized or unavailable activity for both foreground sessions and background agents. Keep delegated checkpoints pending until the saved items can be verified.
- Preserve chronological order when retrying an omitted turn after a reconnect and then loading older messages.
- Deduplicate replayed activity across operation types. Prioritise failures and recent operations in agent previews and flag partial summaries and truncated details.
- Offer a scoped manual Retry when another client has the conversation open for writing. Preserve drafts and avoid repeated transcript errors.
- Document recovery guarantees and compare trusted releases against the same disposable fixtures.

## 1.0.14 — 2026-12-17

- Reduce the number of turns per page when history reaches the request or memory limit. Use a verified cursor for older messages and mark single turns that exceed the budget.
- Keep Retry details available across same-session reconnects and retrieve the exact omitted turn when new messages shift the page boundaries.
- Load activity for a resumed assignment before saving a handover. Give the fallback lifecycle check its own deadline after an item timeout and leave incomplete checkpoints available for retry.
- Preserve command totals and reported paths beyond the 200 visible operations. Flag incomplete summaries and truncated handovers.

## 1.0.13 — 2026-12-17

- Adapt saved history requests to observed item sizes. Defer images and eligible tool output. Retry a rejected item page at the same cursor with smaller batches while keeping the 8 MiB reply limit.
- Keep other turns accessible when one item is too large. Mark the omission in the transcript, remember a per-turn size hint and offer Retry details.
- Retrieve verified commands and file changes before creating a recovered handover. Keep incomplete checkpoints pending for retry and withhold disputed or superseded results.

## 1.0.12 — 2026-12-17

- Fix a disconnect when an MCP server reports startup progress during conversation recovery. Only conversation status events can establish runtime activity.
- Load long conversations in small batches of saved items. Preserve progress updates, final responses and the existing 8 MiB limit per reply. Retry a failed page without showing partial results.
- Check the turn identities and saved revision again after loading details for Recheck. Keep approvals and agent controls unavailable if the evidence changes during the read.

## 1.0.11 — 2026-12-17

- Invalidate old file approval buttons as soon as a revised patch arrives. Require a complete matching preview after recovery for foreground sessions and background agents.
- Bind sandbox and approval permissions to each acknowledged turn. Keep only Stop and Recheck available when recovered permissions differ, including when the last decision has already been resolved.
- Check the newest turn before saving a pending checkpoint after restart. Keep the task linked if newer work finished while Workbench was closed.
- Record each reply before sending it. Replaying a rejected approval or question on the same connection cannot reopen it or send a second response.

## 1.0.10 — 2026-12-17

- Retire disputed foreground checkpoints as soon as completion reports conflict. Keep the task linked and prevent reopening the conversation from recreating the checkpoint.
- Remove resolved approvals and questions immediately. A failed resume, timeout or invalid history response cannot restore a resolved decision on retry.
- Verify unfamiliar turns before and after launch acknowledgement using the same history checks. Preserve the original assignment and pending decisions while verifying older activity. Keep steering and decisions inactive if permissions changed.
- Remember which turn IDs need verification after restart. Withhold the original checkpoint if a newer execution has already finished. No approval text or answers are stored in this record.

## 1.0.9 — 2026-12-17

- Match each Stop reply to its connection, conversation, turn and interrupt attempt. Hold early completions until the reply arrives. A failed interrupt requires Recheck even if an error arrived first.
- Check unfamiliar starts, approvals and questions against conversation history before accepting a foreground launch. Preserve the draft and withhold automatic task checkpoints while ownership is uncertain.
- Keep pending agent approvals and draft answers inactive across failed Rechecks on the same connection. Restore them only when the original assignment and permissions match. Retire requests resolved by the server.
- Test all six delivery orders of errors, completions and rejected interrupts in both foreground and background work. Exercise four request types on both sides of the launch reply and verify recovery against the installed CLI.

## 1.0.8 — 2026-12-17

- Keep the workspace locked when execution history verification fails. Retain the previous turn ID for recovery and require fresh verification before enabling controls or saving a checkpoint.
- Return failed interruptions to Recheck for foreground conversations and background agents. Preserve pending decisions without granting access to an unverified turn.
- Bind foreground prompts and linked tasks only after the matching launch acknowledgement. Preserve uncertain drafts and isolate stale events from unopened history.
- Cover delayed starts, completions and requests, lost replies, history errors and independent agent interruption in automated tests.

## 1.0.7 — 2026-12-17

- Share execution identity, outcome and assignment checks across foreground sessions and background agents. Validate history pages against the selected conversation before recording finished turns.
- Keep a new launch locked when an old completion arrives before acknowledgement. Save automatic checkpoints only for the task linked to that execution.
- Verify the running turn during resume before enabling Stop or showing a buffered request. Decline stale requests and skip requests already resolved by the server.
- Test metadata-only resume, delayed notifications, mixed approvals and conflicting launch results with offline, native GTK and installed CLI checks.

## 1.0.6 — 2026-12-17

- Treat early approval and question requests as execution evidence before dispatch. Keep the workspace locked when an older completion arrives and verify the new identity before enabling Stop.
- Preserve foreground terminal outcomes across interrupted checks and retain the status on the exact pending task. Recover consistent failures once and withhold disputed checkpoints.
- Reject history that reports a finished execution as running. Preserve background failure evidence through repeated checks and registry reloads while allowing independent turns to recover.
- Exercise reordered lifecycle events, repeated disconnects, task storage and control permissions with offline, GTK and installed CLI tests.

## 1.0.5 — 2026-12-17

- Keep the foreground workspace locked when a new turn or runtime transition precedes an older completion. Verify execution history before enabling Stop and exclude ambiguous turns from task checkpoints.
- Recover an externally archived agent from the compact Agents drawer with a confirmed Restore and Recheck action for the exact conversation and worktree.
- Retry conflicting terminal outcomes, retain evidence across interrupted checks and withhold disputed automatic handovers.
- Include the source launcher icon cache repair and extend desktop, CLI and recovery regression coverage.

## 1.0.4 — 2026-12-17

Linux recovery maintenance:
- Follow opaque turn-history cursors during Recheck until outstanding identities are accounted for, up to 20 pages of 12 turns per verification round. Revalidate the newest page after deep inspection; keep incomplete, malformed or contradictory evidence locked.
- Persist idle-to-active runtime transitions independently of the next turn identity, preventing older completions from releasing workspace guards or producing ambiguous checkpoints.
- Add an archived-session recovery state that exposes exact Restore and Copy actions after disconnection without enabling unverified execution. A copy of a previously active or uncertain source remains a separate unsent draft until the original is reconciled.
- Add real app-server pagination boundary checks (11, 12 and 13 newer turns), native GTK recovery regressions, registry and state tests, and a repeatable release acceptance checklist.

## 1.0.3 — 2026-12-17

Linux agent-supervision reliability patch:
- Keep workspace and launch guards locked by unresolved execution identities, even when an older turn completes; permit Recheck until runtime evidence is coherent.
- Store the original delegated turn separately from the current supervised turn. Only an acknowledged launch establishes assignment ownership; missing or legacy provenance permits exact interruption after Recheck, not steering or interactive responses.
- Attribute automatic delegated-task checkpoints only to the exact original assignment, and suppress ambiguous mixed-turn observations.
- Restore archived drafts with confirmation, or copy a draft and its attachments and skills to a separate verified read-only session without sending or moving the original.
- Add targeted model, GTK and installed app-server regression checks.

## 1.0.2 — 2026-12-17

Linux reliability maintenance:
- Reconcile conflicting runtime status, turn history and lifecycle events while retaining agent supervision and workspace locks; bound repeated verification.
- Transfer the exact linked task when replacing a verified unsent or rejected-first-prompt session; abort if the association cannot be safely saved.
- Recover in-memory drafts from the compact workspace-scoped Drafts menu, including attachment and skill-only drafts; never persist private draft contents.
- Distinguish definite first-prompt rejection from uncertain delivery; do not replay prompts.
- Generate accurate Debian changelog entries from this version's release notes.
- Add lifecycle interleaving, draft recovery, task linkage and package regression tests.

## 1.0.1 — 2026-12-17

Reliability maintenance release:
- Recover newly created empty foreground sessions without replaying prompts; preserve drafts and attachments. Persist the independent-agent submission boundary so known unsent records can safely release their locks. Legacy or attempted deliveries remain unverified until reconciled.
- Buffer independent-agent server requests during reconciliation. Restore them only after verification of the exact turn and original permissions; fail closed otherwise.
- Restore the original task status and previous agent association on a definitively rejected or unsent delegated launch.
- Prevent session actions on failed, pending or stale filter results.
- Refresh the exact saved task checkpoint with a post-completion workspace observation, even if the inspector selection changes.
- Add offline regression and GTK failure-path tests for each correction.

## 1.0.0 — 2026-12-17

First packaged release:
- Native Ubuntu package, desktop launcher, scalable icon, AppStream metadata, declared dependencies and source archive with SHA-256 checksums.
- Shared version, local version/dependency checks, source-to-package migration and uninstall guidance. Getting Started installs the validated Codex CLI version without changing existing installations.
- Deterministic allowlisted builder, distribution regression tests and MIT license.

Includes the full feature set established during development:
- 0.9: security and stability; bounded transport, scoped approvals, verified recovery, Git scoping, private state and safe file/attachment handling.
- 0.8: quick actions, conversation search and accessibility.
- 0.7: settings, read-only diagnostics and support reports.
- 0.6: supervised parallel agents and Git worktrees.
- 0.5: tasks, native code reviews and handover drafts.
- 0.4: MCP and skills management.
- 0.3: steering, questions, attachments and notifications.
- 0.2: live agent activity, plans and change tracking.
- 0.1: native GTK workbench, setup wizard, sessions, reference, Git, Markdown, file explorer and resizable drawers/terminal.

See INSTALL.md for prerequisites, upgrade, remove and rebuilding. Known trust boundaries remain in SECURITY.md.
