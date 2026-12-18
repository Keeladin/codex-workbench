#!/usr/bin/python3
"""Replay the routing and authority policy without a UI, connection or task store."""
import argparse
import json
import os
import stat
import sys
from types import SimpleNamespace

from event_trace import (FORMAT, MAX_BYTES, MAX_FRAMES, MAX_INTENTS, EVENTS,
                         RPC, RESPONSES, ROUTES, encode)
from execution_flow import Phase
from live_events import Kind, plan
from replay_policy import check_decision, checkpoint_intent, decide, request_allowed


class Divergence(Exception):
    def __init__(self, seq, reason):
        super().__init__(f"Step {seq} differs in {reason}")


def require(test):
    if not test:
        raise ValueError("Invalid or incomplete supervision trace")


def identifier(value):
    return type(value) is int and 1 <= value <= 65535


def optional(value):
    return value is None or identifier(value)


def fields(row, names):
    require(type(row) is dict and row.keys() == set(names.split()))


def _intent(effect, frame, surface, prior, replied, captures):
    """Re-plan the route and check issued effects without executing any."""
    require(type(effect) is dict)
    kind = effect.get("kind")
    seq = frame["seq"]
    if kind == "route":
        fields(effect, "kind action envelope valid phase retired agent thread turn identity request")
        require(effect["action"] in ROUTES and effect["envelope"] in Kind.__members__)
        require(effect["phase"] is None or effect["phase"] in Phase.__members__)
        require(all(type(effect[k]) is bool for k in ("retired", "agent", "valid")))
        require(all(optional(effect[k]) for k in ("thread", "turn", "identity", "request")))
        envelope = Kind[effect["envelope"]]
        require(effect["agent"] == (surface == "agent"))
        event = SimpleNamespace(method=frame["event"], kind=envelope, reply=envelope is Kind.REPLY,
                                turn=effect["turn"], identity=effect["identity"], valid=effect["valid"])
        expected = plan(event, phase=Phase[effect["phase"]] if effect["phase"] else None,
                        retired=effect["retired"], delegated=effect["agent"])
        if expected.name != effect["action"]:
            raise Divergence(seq, "event routing")
    elif kind == "response":
        fields(effect, "kind action request")
        action, request = effect["action"], effect["request"]
        require(action in RESPONSES and identifier(request))
        # Thread-scoped resolutions need no turn. RPC request IDs can be reused
        # on another connection. A stale button may attempt a click but no reply.
        key = (frame["before"]["controls"]["connection"], request)
        if key in replied:
            raise Divergence(seq, "duplicate response")
        replied.add(key)
        if action in ("answer", "skip") and action != frame["event"]:
            raise Divergence(seq, "question response")
        if action in ("accept", "answer", "skip") and not request_allowed(prior, request, action):
            raise Divergence(seq, "response authority")
    elif kind == "rpc":
        fields(effect, "kind action thread turn")
        require(effect["action"] in RPC and optional(effect["thread"]) and optional(effect["turn"]))
        if effect["action"] in ("turn/interrupt", "turn/steer"):
            allowed = prior["can_steer"] if effect["action"] == "turn/steer" else prior["can_stop"]
            target = [frame["before"]["controls"]["connection"], effect["thread"], effect["turn"]]
            if not allowed or prior["stop_target"] != target:
                raise Divergence(seq, "execution target")
    elif kind == "checkpoint":
        fields(effect, "kind mode thread turn task outcome")
        require(all(identifier(effect[k]) for k in ("thread", "turn", "task")))
        proof = next(captures, None)
        before = frame["before"]
        permitted = checkpoint_intent(proof, surface, before["controls"]["connection"])
        if permitted != effect:
            raise Divergence(seq, "checkpoint assignment")
        if effect["mode"] == "create" and frame["event"] == "turn/completed":
            # A completion can clear the live identity before saving. Compare
            # against the incoming event and the association at entry as well.
            state = before["state"]
            route = next((r for r in frame["intents"] if r.get("kind") == "route"), None)
            if (not route or route["turn"] != effect["turn"] or route["thread"] != effect["thread"]
                    or (state["turn"] == effect["turn"] and not state["linked_task"])):
                raise Divergence(seq, "completion ownership")
    else:
        raise ValueError("Invalid intent")


_NO_ORACLE = object()


def replay(record, expected=_NO_ORACLE):
    """Return observations only. An independent oracle must cover every step."""
    fields(record, "format dropped frames")
    require(record["format"] == FORMAT and type(record["dropped"]) is int and record["dropped"] == 0)
    frames = record["frames"]
    require(type(frames) is list and 1 <= len(frames) <= MAX_FRAMES)
    if expected is not _NO_ORACLE:
        require(type(expected) is list and len(expected) == len(frames))
    results, replied, segment = [], set(), 0
    for seq, frame in enumerate(frames, 1):
        fields(frame, "seq segment event replayed before after decision intents checkpoints conflict")
        require(type(frame["segment"]) is int and max(1, segment) <= frame["segment"] <= segment + 1)
        segment = frame["segment"]
        require(type(frame["seq"]) is int and frame["seq"] == seq and type(frame["replayed"]) is bool)
        require(type(frame["event"]) is str and frame["event"] in EVENTS)
        require(type(frame["intents"]) is list and len(frame["intents"]) <= MAX_INTENTS)
        before = decide(frame["before"])
        after = decide(frame["after"])
        surface = frame["before"]["surface"]
        require(frame["after"]["surface"] == surface)
        if after != check_decision(frame["decision"]):
            raise Divergence(seq, "supervision policy")
        require(type(frame["checkpoints"]) is list and len(frame["checkpoints"]) <= MAX_INTENTS)
        require(all(type(effect) is dict for effect in frame["intents"]))
        captures = iter(frame["checkpoints"])
        for effect in frame["intents"]:
            _intent(effect, frame, surface, before, replied, captures)
        writes = [(i["mode"], i["thread"], i["turn"], i["task"])
                  for i in frame["intents"] if i["kind"] == "checkpoint"]
        require(len(writes) == len(frame["checkpoints"]))
        if len(set(writes)) != len(writes):
            raise Divergence(seq, "duplicate checkpoint")
        require(optional(frame["conflict"]))
        if frame["conflict"] is not None:
            refusal = dict(kind="response", action="reject", request=frame["conflict"])
            if refusal not in frame["intents"]:
                raise Divergence(seq, "missing conflict rejection")
        result = dict(seq=seq, segment=segment, surface=surface, event=frame["event"], replayed=frame["replayed"],
                      before=before, after=after, intents=frame["intents"])
        if expected is not _NO_ORACLE:
            oracle = expected[seq - 1]
            require(type(oracle) is dict and oracle.keys() == result.keys())
            for key in result:
                if encode(oracle[key]) != encode(result[key]):
                    raise Divergence(seq, key)
        results.append(result)
    return results


def _object(pairs):
    row = dict(pairs)
    require(len(row) == len(pairs))
    return row


def _invalid(_):
    raise ValueError("Nonintegral data")


def load(path):
    """Do not follow a symlink, block on a pipe or allocate an unbounded input."""
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW | os.O_CLOEXEC)
    with os.fdopen(fd, "rb") as handle:
        info = os.fstat(handle.fileno())
        require(stat.S_ISREG(info.st_mode) and 0 < info.st_size <= MAX_BYTES)
        raw = handle.read(MAX_BYTES + 1)
        require(len(raw) == info.st_size)
    return json.loads(raw.decode("utf-8"), object_pairs_hook=_object,
                      parse_float=_invalid, parse_constant=_invalid)


def main(args=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("trace")
    parser.add_argument("--expect", help="Independently authored expected observations for every step")
    parser.add_argument("--json", action="store_true", help="Print sanitised observations")
    options = parser.parse_args(args)
    try:
        expected = load(options.expect) if options.expect is not None else _NO_ORACLE
        rows = replay(load(options.trace), expected)
        if options.json:
            print(encode(rows).decode("ascii"))
        else:
            mode = "Independent expectations matched" if expected is not _NO_ORACLE else "Policy consistency only"
            print(f"{mode} · {len(rows)} steps · no actions executed")
    except Divergence as exc:
        print(str(exc), file=sys.stderr)
        return 1
    except (ValueError, TypeError, KeyError, OSError, RecursionError, OverflowError):
        print("Invalid, incomplete or unreadable input. Use a v2 trace and a complete expectations array if supplied.", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
