# Workbench findings register

Use this register for independent reviews of the Linux project. The [release criteria](RELEASE_ACCEPTANCE.md#release-decision) define severity and the [recovery guarantees](RECOVERY_GUARANTEES.md) preserve previous defects, tests and controls. Refer to historical IDs D01–D08 when relevant. They predate this register and do not count as new open findings.

## Review index

This is the original intake for each issue. Use `list` for the current disposition. Keep one ID throughout investigation, verification, closure and recurrence. During development add sanitised rows to this index for new findings. Never copy private evidence into the versioned table. The release check detects missing indexed records.

| ID | First review | Rule | Reported impact | Initial disposition |
| --- | --- | --- | --- | --- |
| D09 | 1.0.16 | G01, G02 | Incomplete active recovery can restore interaction | High · hold |
| D10 | 1.0.16 | G02 | Conflicting live item ownership can affect previews | High · hold |
| D11 | 1.0.16 | G03 | Foreground retry reads unrelated details | Medium · schedule |
| D12 | 1.0.16 | G01, G03 | Recheck can remain disabled after a retry race | Medium · schedule |
| D13 | 1.0.17 | G02 | A late command or directory change can leave an old approval actionable | High · hold |
| D14 | 1.0.18 | G02 | A changed pending RPC request can leave the original approval actionable | High · hold |
| D15 | Phase 2 | G01, G03 | A delayed acknowledgement can restore an earlier turn after renewed activity | High · hold |
| D16 | Phase 2 | G02 | Inline launch operations can contradict an actionable approval | High · hold |
| D17 | Phase 2.2 | G02 | Conflicting history received during Recheck could enable approval of an older file revision | High · hold |
| D18 | Phase 2.2 | G02 | Completed changes occupied all 512 preview slots and prevented review of fresh work | Medium · schedule |
| D19 | Phase 2.3 | G02 | A command approval button stayed enabled after the operation evidence limit made the command unverifiable | Low · backlog |
| D20 | 1.1.0 | Packaging | Installed documentation refers to files only present in the source archive | Low · documentation pass |
| D21 | 1.1.0 | GTK startup | The optional GUI diagnostic crashed once during icon lookup | Medium · next Linux maintenance build |
| D22 | Phase 3 | G02 | A disputed RPC was rejected without recording the attempt | Medium · failed acceptance |
| D23 | Phase 3 | G02, G03 | Replay allowed a checkpoint aimed at unrelated work or lacking a task binding | Medium · failed acceptance |
| D24 | Phase 3 | Replay inputs | An explicit null expectations file claimed an independent match | Medium · failed acceptance |
| D25 | Phase 3 | G02 | Submit and Skip appeared identical in recordings | Low · exploratory |
| D26 | Phase 3 | G02 | A late question callback invalidated an Agents trace | Medium · exploratory |
| D27 | Phase 3.1 | G02 | Replay accepted a response inconsistent with the selected action, permission or request | Medium · failed acceptance |
| D28 | Phase 3.2 | G02, G03 | Replay rejected valid Chat checkpoints after interaction was restricted during recovery | Medium · failed acceptance |
| D29 | Phase 4.1 | G01 | A definitive refusal prevented a fresh Stop on the same running turn | High · hold |
| D30 | Phase 4.1 | G02 | A queued approval prevented a replacement refusal before dispatch | Medium · exploratory |
| D31 | Phase 4.1 | Ledger integrity | Contradictory rows permitted duplicate steering, excess reservations or impossible assignment histories | High · failed acceptance |
| D32 | Phase 4.2 | Artifact ownership | A completed assignment could register a later worker's output after idle recovery | High · failed acceptance |
| D33 | Phase 4.2 | Decision lifetime | A reply vetoed before reservation could block an explicit correction or refusal | Medium · failed acceptance |
| D34 | Phase 4.2 | Worktree eligibility | A queued writable launch could reach transport after the worktree became locked or detached | High · failed acceptance |
| D35 | Phase 4.2 | Worktree eligibility | A peer commit recreated a shared branch directory and cancelled another valid launch | Medium · failed acceptance |
| D36 | Phase 4.2 | Decision diagnostics | Status hid the difference between a withheld, withdrawn and superseded reply | Low · maintenance |
| D37 | Phase 4.3 | Owner authority | Pending callbacks could send after withdrawal | Critical · hold |
| D38 | Phase 4.3 | Amendment | Unsent work blocked a successor | High · hold |
| D39 | Phase 4.3 | Client lease | Queued session conflicted after reconnect | High · hold |
| D40 | Phase 4.3 | Action identity | Collisions consumed a correction | Medium · hold |
| D41 | Phase 4.3 | Baseline | Chat withheld an exact Git pin | Medium · hold |
| D42 | Phase 4.3 | Identifiers | Derived IDs could exceed the supported length | Low · exploratory |
| D43 | Phase 4.3 | Usage | Desktop prompts lacked an explicit charge | High · hold |
| D44 | Phase 4.3 | Worktree notifications | Unrelated changes in a later batch withheld valid launches | Medium · hold |
| D45 | Phase 5.1 | Deadline | Final live checks could overrun the deadline before send | High · hold |
| D46 | Phase 5.1 | Usage | Reduced ceiling withheld free work after earlier spending | Medium · hold |
| D47 | Phase 5.1 | Task identity | Two initial assignments could share a task ID | Medium · exploratory |

Independent review of `b15effa` closed D32–D34. Keep the [peer worktree and status comparisons](RECOVERY_GUARANTEES.md#phase-42-peer-worktrees-and-retired-decisions) separate from those original cases.

The [Phase 4.2 comparison](RECOVERY_GUARANTEES.md#phase-42-dispatch-and-ownership) covers the three findings on the same engineering builds. Keep independent verification separate from developer retesting.

The [Phase 4.1 correction matrix](RECOVERY_GUARANTEES.md#phase-41-action-lifetime-and-record-consistency) distinguishes the new ledger cases from established desktop behaviour. Independent review of `2cd1756` closed D29 and D30 and reopened D31. The [historical admission checks](RECOVERY_GUARANTEES.md#phase-41-historical-admission) cover the remaining failures. Independent review of `1e32bc0` closed D31. The owner accepted [Phase 4.1](ORCHESTRATION.md#phase-41-acceptance). Preserve D29–D31 during [desktop integration](INTERNAL_API.md).

The [Phase 3.1 developer comparison](RECOVERY_GUARANTEES.md#phase-31-decision-evidence) records the matched tests for D22–D26. Independent review of `0aa55fb` closed D22, D24, D25 and D26. It reopened D23 for completion before a Stop reply and added D27. See the [Phase 3.2 comparison](RECOVERY_GUARANTEES.md#phase-32-decision-verification) for paired controls. Independent review of `cdfae94` closed D27 and confirmed the D23 corrections. The developer has recorded the formal D23 investigation and fix on the original commits for reviewer verification.

D28 appeared between `0aa55fb` and `cdfae94`. The [Phase 3.3 comparison](RECOVERY_GUARANTEES.md#phase-33-recovered-task-ownership) preserves the failing and passing cases. Independent review closed D23 and D28 on the accepted Phase 3 baseline at `e9816ae`. Check the saved task before repeating any work solely because a replay failed.

The independent review of `f9efc63` found the same failures on `29d05c4`. Their introduction is unknown. The original 48 comparisons all passed on the candidate. Another 21 of 38 exploratory cases passed. Keep these groups separate and preserve the original fixtures for the next correction.

The [1.0.17 candidate matrix](RECOVERY_GUARANTEES.md#linux-1017-candidate) records the developer retest. The independent reviewer closed D09, D11 and D12 on `6797036`. D10 reopened as a failed acceptance check because a command could recover from a file change with the same ID. D13 records a separate ordering failure. Both affected 1.0.16 and 1.0.17.

Use [the 1.0.18 matrix](RECOVERY_GUARANTEES.md#linux-1018-candidate) for developer results and the private register for current status. The independent reviewer closed D10 and D13 on `8a5385e`. D14 concerns a second request with changed content. See the [architecture comparison](RECOVERY_GUARANTEES.md#supervision-branch) for developer evidence. The reviewer closed D14 on `2348389` only. Recheck the actual release candidate before distribution.

The [Phase 2.1 comparison](RECOVERY_GUARANTEES.md#phase-21-execution-evidence-consistency) tracks D15 and D16 separately. D15 regressed in Chat and already affected Agents. D16 affected both interfaces on all three reviewed builds. Keep both findings open for independent verification on the corrected commit.

Independent review reopened D15 and D16 on `5149b41`. D15 includes the resolution-before-request order in Agents. D16 includes repeated starts after acknowledgement and reappearance of evicted operations. These cases also failed on older controls. The [Phase 2.2 matrix](RECOVERY_GUARANTEES.md#phase-22-evidence-ingestion-and-retention) records the fixed benchmark. The independent reviewer verified and closed both on `6b77ef8` after all 544 cases passed.

D17 and D18 also reproduced on `5149b41`. The first affected revision is unknown. Keep the [Phase 2.3 comparison](RECOVERY_GUARANTEES.md#phase-23-file-revision-integrity-and-preview-retention) separate from the fixed benchmark. Recheck an established turn with conflicting revisions, then confirm the correct revision. Exercise a fresh request after 511, 512 and 513 completions. Until the independent reviewer verifies the candidate, decline disputed changes and use a fresh turn when the review limit is reached.

Independent review closed D17 on `9c50d7c` and confirmed the D18 capacity fix. The reviewer reopened D18 as a High acceptance failure when a completed file operation reopened after a failed read. D19 covers a separate display inconsistency at the retention limit. The [Phase 2.4 comparison](RECOVERY_GUARANTEES.md#phase-24-operation-lifecycle-finality) records both controls and the developer retest. The reviewer verified and closed D18 and D19 on `59f7e65`. The owner accepted [Linux 1.1.0](RECOVERY_GUARANTEES.md#accepted-linux-reference) on `190521e` after all 67 checks passed. D09 through D19 were closed. D20 and D21 remain deferred under the release criteria.

## Where findings live

The primary development checkout holds one private JSON file per finding in `.workbench-findings/`. Run the [register tool](packaging/findings.py) there. The directory is ignored by Git and excluded from the Debian package and source archive. It survives branch switches in that checkout. Clones, linked worktrees and extracted releases do not share these files.

Back up this directory privately with the project before cleaning ignored files or replacing the checkout. The maintainer initialises the primary directory once with `/usr/bin/python3 -B packaging/findings.py init`. If records disappear, restore the backup before sign-off. Never initialise a replacement just to get a passing result.

## Review workflow

1. Pin the candidate commit and artifact hashes. Run `/usr/bin/python3 -B packaging/findings.py list` before testing. Check for matching symptoms, rules and IDs across versions.
2. Repeat mandatory acceptance cases first. Explore other scenarios independently. Classify a defect as a regression only after the same fixture passes on an earlier build. Distinguish observed failures, injected conditions and proposals. A blocked test belongs in the acceptance report.
3. A reviewer with permission to write logs findings here while leaving tracked files untouched. Use the command below once for each new issue. The tool reserves indexed IDs even if the local evidence is missing. Reuse the assigned ID for later observations or a recurrence. Confirm it with `show` and include the ID, severity, affected build and next action in the review.
4. In read-only mode, outside the primary checkout or after a write failure, include the prepared JSON and intended ID in the review under **Unsaved findings**. Do not claim it was recorded. The maintainer can enter it with the original reviewer attribution. Respect the reviewer's permissions.
5. Report release blockers and deferrals separately from the decision on required checks. If there are no new findings, record that in the review handover only.

## Log a finding

Replace the placeholders before running the example from the project root. Use a 7–40 character Git revision, preferably the full commit. Never save credentials, transcripts, raw payloads, private paths or sensitive exploit details. Store only a short redacted account and safe references to evidence.

```sh
/usr/bin/python3 -B packaging/findings.py add <<'JSON'
{
  "title": "<short distinct symptom>",
  "role": "reviewer",
  "state": "discovered",
  "build": "<tested commit>",
  "severity": "medium",
  "source": "exploratory",
  "rule": "<G01–G07, named gate or proposed new guarantee>",
  "repro": "<minimal steps and relevant component>",
  "expected": "<required behaviour>",
  "actual": "<observed result and impact>",
  "control": "<matched control, prior build result or untested>",
  "evidence": "<test name, environment, evidence and limitations>",
  "next": "<owner, next action, workaround and target if deferred>"
}
JSON
```

Reserve `acceptance` for a failed mandatory check. Use `exploratory` for additional findings, including incidental observations during a required test. Allowed severity values are `critical`, `high`, `medium`, `low` and `improvement`. A reviewer who has already reproduced a finding may start it at `reproduced`. Record a suspected issue as `discovered` and explain what remains uncertain. Search existing records before adding one.

## Update the same ID

Substitute the assigned ID. The example assumes a newly discovered issue.

```sh
/usr/bin/python3 -B packaging/findings.py show D13
/usr/bin/python3 -B packaging/findings.py update D13 <<'JSON'
{
  "role": "reviewer",
  "state": "reproduced",
  "build": "<tested commit>",
  "evidence": "<reproduction, matched control and result>",
  "next": "<developer and next action>"
}
JSON
```

| State | Who records it | Evidence |
| --- | --- | --- |
| Discovered | Reviewer | Initial report and affected build |
| Reproduced | Reviewer | Minimal failing case and a matched control |
| Investigated | Developer | Cause, affected callers and shared rule |
| Fixed | Developer | Fix commit and permanent regression test |
| Verified | Independent reviewer | Retest of the original case and control on the corrected build |
| Closed | Independent reviewer | Confirmation on the exact commit recorded in Verified |
| Reopened | Independent reviewer | Failed retest or recurrence after a fix, verification or closure. Repeat reproduction under this ID. |

A reviewer may use `dismissed` for a demonstrated false positive or duplicate. Document the counterexample or link the original ID. A blocked test or failed reproduction alone is insufficient. Use `reopened` if new evidence reverses the dismissal. For a changed impact, append a reviewer update with `state` set to `reclassified` and include both `severity` and `source` alongside the normal update fields. Explain the change in `evidence`. This preserves the current workflow state and updates the release decision. If impact changes on recurrence, reopen and then reclassify.

Use lower-case states. Either role may append a `note` without changing the state. Every write adds a UTC timestamp and retains previous evidence. Roles are recorded by the operator, with independence enforced through review practice. A developer cannot use the developer role to close a fix.

## Check the backlog

```sh
/usr/bin/python3 -B packaging/findings.py list
/usr/bin/python3 -B packaging/findings.py check
```

The check lists open items. Exit 1 means an unresolved Critical or High finding or a failed mandatory acceptance case. Exit 2 means unavailable or invalid evidence. Exit 0 means no recorded blockers. The full release checklist and owner approval still apply. Carry sanitised conclusions, permanent cases and rule changes into the versioned [defect register](RECOVERY_GUARANTEES.md#defect-register) during development.

## Phase 5.2 corrective checks

D48 and D49 cover verified predecessors across resource amendments and readable inputs before tester admission. See [the continuation protocol](INTERNAL_API.md#continuing-a-verified-workflow-after-a-limit-amendment). Repeat the original amendment, pause, missing-object and size-boundary controls on all three formats. Confirm receipt identity, actual launches and lifetime charges. Independent verification remains pending.

## D51 — Minimum inspector width

The 1.3.0 integration at `1b92c9a` exceeded 340 px on a fresh Adwaita Sans 11
profile. The shared stack included the hidden Workflow page plus the icon rail.
The fix reduces unused rail space and wraps Chat and Agent decision buttons.
Retain equal tab widths and the original GTK assertion. See the [layout checks](RELEASE_ACCEPTANCE.md#inspector-width-control).
