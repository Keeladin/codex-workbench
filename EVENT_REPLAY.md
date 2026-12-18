# Supervision event replay

Phase 3 development · Linux reference v1.1.0 at `190521e`

Use a short trace to answer a specific question. For example, did a delayed completion release the workspace, which execution could Stop target, and did a stale approval button cause a reply?

## Record a private trace

1. Open **Settings → Diagnostics → Session trace** in the Phase 3 build. Choose **Start** shortly before the event of interest. Recording is off on launch.
2. Reproduce the sequence in Chat or Agents. Use disposable workspaces and synthetic input for tests. Recording covers all workspaces in the window while enabled.
3. Choose **Stop**. Check the recorded and dropped counts. **Resume** starts a separate segment. Events between segments are unknown.
4. Choose **Export** for a new local JSON snapshot. The application shows the full path. The file has owner-only permissions in the private `traces` directory beside preferences. It is excluded from support reports and distribution builds.
5. **Clear** stops recording and releases the in-memory data. It leaves exported files in place. Remove those files when finished.

The recorder keeps up to 1,024 frames, 64 intents per frame and 4 MiB of encoded data. Excess or failed observations count as dropped. Replay refuses incomplete snapshots. Clear and capture a shorter interval if any frames were dropped.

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

## Limits and privacy

Traces carry typed aliases, policy settings, operation classifications, comparison results, counts and flags. A fresh recording after Clear starts a new alias map. Raw prompts, answers, commands, file paths, patches, credentials, identifiers, attachments and RPC payloads stay out of the trace. The order of work and permission settings can still be sensitive. Keep exports and comparison evidence private.

Offline replay has no GTK, app-server, workflow store or action executor. It rebuilds policy inputs at each boundary. It cannot reconstruct a missing payload, prove that the server applied an action or establish the authenticity of an edited trace. A matching self-check establishes consistency only. Independently authored expectations and the unchanged controller comparisons remain necessary. Never use a trace to restore authority or retry work.
