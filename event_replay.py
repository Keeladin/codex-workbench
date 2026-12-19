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
from replay_policy import check_decision, checkpoint_intent, decide, owns_checkpoint, request_allowed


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


_BUTTONS = frozenset(("accept", "decline", "cancel", "answer", "skip"))


def _verify_bindings(frame, prior):
    """Check the selected decisions against the ordered effects of this frame.

    Rebuild obligations from the click, one-shot ledger, task ownership and
    terminal policy. Never infer user authority from an outgoing response.
    """
    for rows in (frame["assignments"], frame["reservations"], frame["checkpoints"]):
        require(type(rows) is list and len(rows) <= MAX_INTENTS)
    _verify_responses(frame, prior)
    _verify_checkpoints(frame)


def _verify_responses(frame, prior):
    seq = frame["seq"]
    event, selection = frame["event"], frame["selection"]
    require(optional(selection) and (event in _BUTTONS) == (selection is not None))
    reservations = frame["reservations"]
    expected = []
    for row in reservations:
        fields(row, "user request action")
        action, request = row["action"], row["request"]
        require(type(row["user"]) is bool and identifier(request) and action in RESPONSES)
        if row["user"]:
            if (event != action or selection != request or
                    not request_allowed(prior, request, action) or
                    any(r["request"] == request for r in frame["after"]["requests"])):
                raise Divergence(seq, "response authority")
        elif selection is not None or action not in ("decline", "deny", "reject"):
            raise Divergence(seq, "automatic refusal")
        expected.append(dict(kind="response", request=request, action=action))
    require(optional(frame["conflict"]))
    if frame["conflict"] is not None:
        refusal = dict(kind="response", action="reject", request=frame["conflict"])
        if refusal not in frame["intents"]:
            raise Divergence(seq, "missing conflict rejection")
        expected.append(refusal)
    responses = [i for i in frame["intents"] if i["kind"] == "response"]
    if responses != expected:
        raise Divergence(seq, "reserved response")
    if selection is not None and not responses:
        def pending(side):
            return any(r["request"] == selection for r in frame[side]["requests"])
        if pending("before") and not pending("after"):
            raise Divergence(seq, "missing selected response")


def _verify_checkpoints(frame):
    seq, event, before = frame["seq"], frame["event"], frame["before"]
    links = frame["assignments"]
    launch = frame["launch"]
    for link in links + ([launch] if launch is not None else []):
        fields(link, "thread turn task")
        require(all(identifier(v) for v in link.values()))
    if launch is not None and (event != "reply" or not before["state"]["launching"] or
                               launch["thread"] != before["state"]["thread"]):
        raise Divergence(seq, "launch binding")
    require(len({(r["thread"], r["turn"]) for r in links}) == len(links))

    writes = [i for i in frame["intents"] if i["kind"] == "checkpoint"]
    require(len(writes) == len(frame["checkpoints"]))
    if len({(i["mode"], i["thread"], i["turn"], i["task"]) for i in writes}) != len(writes):
        raise Divergence(seq, "duplicate checkpoint")
    for effect, proof in zip(writes, frame["checkpoints"]):
        permitted = checkpoint_intent(proof, before["surface"], before["controls"]["connection"])
        if permitted != effect:
            raise Divergence(seq, "checkpoint assignment")
        if effect["mode"] == "refresh":
            # A late Git observation belongs to its original stored entry.
            continue
        if not owns_checkpoint(before, effect, links, launch):
            raise Divergence(seq, "checkpoint ownership")
        after = frame["after"]
        if after["evidence"]["interrupt"] == effect["turn"]:
            raise Divergence(seq, "unfinished interruption")
        # A successful Stop reply alone does not mean the turn has ended.
        # If its identity remains present, the terminal outcome must agree.
        if (after["state"]["turn"] == effect["turn"] and
                after["evidence"]["outcome"] != effect["outcome"]):
            raise Divergence(seq, "unfinished execution")
        if event == "turn/completed":
            route = next((r for r in frame["intents"] if r["kind"] == "route"), None)
            if not route or route["turn"] != effect["turn"] or route["thread"] != effect["thread"]:
                raise Divergence(seq, "completion ownership")


def _intent(effect, frame, surface, prior, replied):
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
        require(effect["mode"] in ("create", "refresh"))
    else:
        raise ValueError("Invalid intent")


_V3 = "workbench-events-v3"


def _projection(data, version):
    if version == _V3:
        # v3 always admitted up to four agents. Upgrade a copy only, leaving
        # the trace intact and rejecting mixed schemas even within one frame.
        require(type(data) is dict and type(data.get("workspace")) is dict)
        require("capacity" not in data["workspace"])
        data = dict(data, workspace=dict(data["workspace"], capacity=4))
    return decide(data)


_NO_ORACLE = object()


def replay(record, expected=_NO_ORACLE):
    """Return observations only. An independent oracle must cover every step."""
    fields(record, "format dropped frames")
    version = record["format"]
    require(version in (_V3, FORMAT) and type(record["dropped"]) is int and record["dropped"] == 0)
    frames = record["frames"]
    require(type(frames) is list and 1 <= len(frames) <= MAX_FRAMES)
    if expected is not _NO_ORACLE:
        require(type(expected) is list and len(expected) == len(frames))
    results, replied, segment = [], set(), 0
    for seq, frame in enumerate(frames, 1):
        fields(frame, "seq segment event replayed before after decision intents checkpoints conflict "
                      "selection reservations assignments launch")
        require(type(frame["segment"]) is int and max(1, segment) <= frame["segment"] <= segment + 1)
        segment = frame["segment"]
        require(type(frame["seq"]) is int and frame["seq"] == seq and type(frame["replayed"]) is bool)
        require(type(frame["event"]) is str and frame["event"] in EVENTS)
        require(type(frame["intents"]) is list and len(frame["intents"]) <= MAX_INTENTS)
        before = _projection(frame["before"], version)
        after = _projection(frame["after"], version)
        surface = frame["before"]["surface"]
        require(frame["after"]["surface"] == surface)
        if after != check_decision(frame["decision"]):
            raise Divergence(seq, "supervision policy")
        require(all(type(effect) is dict for effect in frame["intents"]))
        for effect in frame["intents"]:
            _intent(effect, frame, surface, before, replied)
        _verify_bindings(frame, before)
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
        print("Invalid, incomplete or unreadable input. Use a v3 or v4 trace and a complete expectations array if supplied.", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
