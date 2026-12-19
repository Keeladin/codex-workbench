# Supervision event replay

Configurable agent capacity · Linux reference v1.1.0 at `190521e`

Use a short trace to answer a specific question. For example, did a delayed completion release the workspace, which execution could Stop target, and did a stale approval button cause a reply?

## Recording compatibility

New recordings use `workbench-events-v4`. Each Chat and Agents observation records the configured concurrent agent limit in `workspace.capacity` before and after the event. Replay uses that integer (1–100) even if the owner later changes the setting. Lowering the limit can leave more agents active than the new limit. Launch remains unavailable until occupancy falls below it.

The verifier also reads original Phase 3.2 and 3.3 `workbench-events-v3` traces using their fixed limit of four. A missing limit in v4 or a supplied limit in v3 invalidates the recording. Versions 1 and 2 lack decision evidence and require a new capture.

## Record a private trace

1. Open **Settings → Diagnostics → Session trace** in the Phase 3 build. Choose **Start** shortly before the event of interest. Recording is off on launch.
2. Reproduce the sequence in Chat or Agents. Use disposable workspaces and synthetic input for tests. Recording covers all workspaces in the window while enabled.
3. Choose **Stop**. Check the recorded and dropped counts. **Resume** starts a separate segment. Events between segments are unknown.
4. Choose **Export** for a new local JSON snapshot. The application shows the full path. The file has owner-only permissions in the private `traces` directory beside preferences. It is excluded from support reports and distribution builds.
5. **Clear** stops recording and releases the in-memory data. It leaves exported files in place. Remove those files when finished.

The recorder keeps up to 1,024 frames, up to 64 intents, reservations and task links each per frame, and 4 MiB of encoded data. Excess or failed observations count as dropped. Replay refuses incomplete snapshots. Clear and capture a shorter interval if any frames were dropped.

## Verify offline

Run from the development checkout with the path shown by Export. The commands below assume a private working copy named `trace.json`.

```sh
/usr/bin/python3 -B event_replay.py trace.json
/usr/bin/python3 -B event_replay.py trace.json --json
/usr/bin/python3 -B event_replay.py trace.json --expect expected.json
```

A consistency check recomputes event routing, control permissions, occupancy, launch availability, Stop targets, pending decisions and checkpoint eligibility from sanitised observations. It also checks for duplicate replies and wrong-target Stop or Steer requests. Use `--json` to inspect each boundary. Nested deliveries are listed in entry order. The outer frame spans its nested callbacks. A queued delivery has `replayed` set. A duplicated request may have no effects.

Use `--expect` for independent verification. Supply a JSON array with one object per step, created from the intended scenario before examining the observed results. Each object specifies `seq`, `segment`, `surface`, `event`, `replayed`, `before`, `after` and `intents`. Both control records must include every flag, the exact Stop target when available and the decision list. An intent identifies a route, outgoing RPC, reserved response or checkpoint attempt. The source test `test_event_trace.py` includes a hand-written example for both supervisors. A successful click there produces one simulated reply, and the repeated click produces none.

| Exit | Meaning |
| --- | --- |
| 0 | Policy consistency passed. With an expectations file, every intermediate observation also matched. |
| 1 | A policy discrepancy or expectation mismatch was found. Review the first differing step. |
| 2 | Input was unreadable, malformed, oversized or incomplete. |

## Interpreting an observation

- A click records the selected request alias separately from the ledger reservation and the transport attempt. Approve, Decline, Cancel, Answer and Skip must match the selection and its permissions. A stale click can produce no response. Automatic refusals have no button selection. A conflict requires a single recorded rejection, including when transport fails. A server resolution can legitimately produce no outgoing action.
- Submit and Skip share the same permission check and have distinct action labels. A delayed click on a detached question card cannot respond to a replacement with the same request ID.
- A checkpoint uses the decision at the store boundary. Replay compares its task, execution, terminal outcome and activity with that decision and the original assignment. This applies whether completion arrives before or after the Stop reply. A fast launch can establish its own binding within the reply. A recovered task needs the exact persisted association. A later Git refresh can update the original checkpoint. Deleted or unchanged records do not generate new write attempts.
- A recovered Chat turn can allow Stop while withholding steering and approvals. Its original saved task can still receive a checkpoint once complete terminal evidence matches. If a Phase 3.2 verifier rejected that recording, recheck it with Phase 3.3 and inspect the saved task before repeating any work.
- Consistency alone cannot authenticate a trace. An attempt cannot establish delivery or durable storage. Independent tests compare the recorder with the simulated transport and disposable task store.

If you supply `--expect`, the entire array must be present. An empty array, JSON `null` or an incomplete set of steps returns exit code 2. Omitting the option runs the consistency check alone.

## Limits and privacy

Traces carry typed aliases, policy settings, operation classifications, comparison results, counts and flags. A fresh recording after Clear starts a new alias map. Raw prompts, answers, commands, file paths, patches, credentials, identifiers, attachments and RPC payloads stay out of the trace. The order of work and permission settings can still be sensitive. Keep exports and comparison evidence private.

Offline replay has no GTK, app-server, workflow store or action executor. It rebuilds policy inputs at each boundary. It cannot reconstruct a missing payload, prove that the server applied an action or establish the authenticity of an edited trace. A matching self-check establishes consistency only. Independently authored expectations and the unchanged controller comparisons remain necessary. Never use a trace to restore authority or retry work.
