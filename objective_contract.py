"""Immutable, private owner specifications for the Phase 4 execution ledger.

Only the owner contract belongs here. Never populate it from an agent prompt,
a transcript, a tool response or an approval payload. A stored contract gives
no authority to dispatch. The supervisor must still check the live policy.
"""
from dataclasses import dataclass, fields
import json
from pathlib import PurePosixPath
import re

from permission_policy import APPROVAL_POLICIES, SANDBOX_MODES


_SCHEMA = 1
_MAX_BYTES = 256 * 1024
_LISTS = ("deliverables", "criteria", "authority", "exclusions")


def _unique_object(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Duplicate contract field")
    return result


def _text(value, limit):
    if (type(value) is not str or not 0 < len(value) <= limit or not value.strip()
            or re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\ud800-\udfff]", value)):
        raise ValueError("Invalid contract text")


def _integer(value, minimum, maximum=2**63 - 1):
    if type(value) is not int or not minimum <= value <= maximum:
        raise ValueError("Invalid contract version or resource limit")


@dataclass(frozen=True, slots=True, kw_only=True, repr=False)
class ObjectiveContract:
    """An owner-approved revision. Criteria are numbered in order per version.

    Authority describes the owner's scope in addition to the sandbox ceiling.
    Text is never interpreted as a permission grant. Limits describe the entire
    objective across amendments, replacements and restarts.
    """
    objective_id: str
    workspace: str
    objective: str
    deliverables: tuple[str, ...]
    criteria: tuple[str, ...]
    authority: tuple[str, ...]
    max_assignments: int
    max_seconds: int
    version: int = 1
    owner: str = "local-owner"
    exclusions: tuple[str, ...] = ()
    baseline: str | None = None
    sandbox: str = "read-only"
    approval: str = "never"
    max_agents: int = 4
    max_depth: int = 0
    max_corrections: int = 0
    max_retries: int = 0
    max_units: int = 0

    def __post_init__(self):
        for identifier in (self.objective_id, self.owner):
            _text(identifier, 128)
            if not identifier.isprintable() or re.search(r"\s", identifier):
                raise ValueError("Invalid objective or owner identity")
        _text(self.workspace, 4096)
        # Lexical only. Reading an old contract must not follow a changed symlink.
        path = PurePosixPath(self.workspace)
        if (path.anchor != "/" or ".." in path.parts or str(path) != self.workspace
                or not self.workspace.isprintable()):
            raise ValueError("Expected a normalised absolute workspace")
        if self.baseline is not None and (type(self.baseline) is not str
                or not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", self.baseline)):
            raise ValueError("Expected a complete baseline revision")
        if (type(self.sandbox) is not str or self.sandbox not in SANDBOX_MODES
                or type(self.approval) is not str or self.approval not in APPROVAL_POLICIES):
            raise ValueError("Unsupported contract permissions")

        _text(self.objective, 32768)
        for name in _LISTS:
            entries = getattr(self, name)
            if type(entries) is not tuple or len(entries) > 256 or (not entries and name != "exclusions"):
                raise ValueError("Invalid contract " + name)
            for entry in entries:
                _text(entry, 4096)
            if len(set(entries)) != len(entries):
                raise ValueError("Duplicate contract " + name)
        for limit in (self.version, self.max_assignments, self.max_seconds):
            _integer(limit, 1)
        _integer(self.max_agents, 1, 100)
        for limit in (self.max_depth, self.max_corrections, self.max_retries, self.max_units):
            _integer(limit, 0)
        if len(self.to_json().encode("utf-8")) > _MAX_BYTES:
            raise ValueError("Oversized objective contract")

    def validate_successor(self, updated):
        """Check lineage. Owner authentication and spent budgets belong to the ledger."""
        if (type(updated) is not ObjectiveContract or updated.version != self.version + 1
                or updated.objective_id != self.objective_id or updated.owner != self.owner
                or updated.objective != self.objective or updated.workspace != self.workspace):
            raise ValueError("Invalid objective amendment")

    def to_json(self) -> str:
        """Return private canonical JSON, never suitable for public diagnostics."""
        record = {field.name: getattr(self, field.name) for field in fields(self)}
        return json.dumps({"schema": _SCHEMA, **record}, ensure_ascii=False,
                          sort_keys=True, separators=(",", ":"))

    @classmethod
    def from_json(cls, raw: str) -> "ObjectiveContract":
        """Require the entire saved schema. Defaults are only for new records."""
        try:
            if type(raw) is not str or len(raw) > _MAX_BYTES or len(raw.encode("utf-8")) > _MAX_BYTES:
                raise ValueError
            record = json.loads(raw, object_pairs_hook=_unique_object)
            if type(record) is not dict or type(record.get("schema")) is not int or record.pop("schema") != _SCHEMA:
                raise ValueError
            if set(record) != {field.name for field in fields(cls)}:
                raise ValueError
            for name in _LISTS:
                if type(record[name]) is not list:
                    raise ValueError
                record[name] = tuple(record[name])
            return cls(**record)
        except (ValueError, RecursionError):
            raise ValueError("Invalid saved objective contract") from None
