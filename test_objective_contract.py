"""Phase 4.1 contract isolation, recovery and amendment checks."""
from dataclasses import FrozenInstanceError, replace
import json
import unittest

from objective_contract import ObjectiveContract


class ObjectiveContractTests(unittest.TestCase):
    def setUp(self):
        self.contract = ObjectiveContract(
            objective_id="desktop:objective-1", workspace="/work/Project One",
            objective="Build a portable tool.\nPreserve naïve input exactly.",
            deliverables=("tool.deb", "Checksums"), exclusions=("Publication",),
            criteria=("Tests pass", "The package installs"), authority=("Local tests",),
            max_assignments=12, max_seconds=3600,
        )

    def test_json_preserves_order_and_values_without_normalising_owner_text(self):
        value = replace(self.contract, max_agents=100, max_depth=2, max_corrections=3,
                        max_retries=1, baseline="a" * 40, approval="on-request",
                        sandbox="workspace-write")
        raw = value.to_json()
        data = dict(reversed(list(json.loads(raw).items())))
        restored = ObjectiveContract.from_json(json.dumps(data))
        self.assertEqual(value, restored)
        self.assertEqual(restored.to_json(), raw)
        self.assertNotEqual(replace(value, criteria=value.criteria[::-1]).to_json(), raw)
        self.assertEqual(ObjectiveContract.from_json(self.contract.to_json()), self.contract)

    def test_contract_and_collections_are_immutable(self):
        with self.assertRaises(FrozenInstanceError):
            self.contract.version = 2
        with self.assertRaises(TypeError):
            self.contract.criteria[0] = "Changed"
        for name in ("criteria", "authority", "deliverables", "exclusions"):
            for malformed in (["Mutable"], ("",), ("A", "A"), (None,), "Test", ([],)):
                with self.subTest(name=name, value=malformed), self.assertRaises(ValueError):
                    replace(self.contract, **{name: malformed})
        self.assertEqual(replace(self.contract, exclusions=()).exclusions, ())
        for name in ("criteria", "deliverables", "authority"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                replace(self.contract, **{name: ()})

    def test_amendment_requires_exact_predecessor_and_original_scope(self):
        updated = replace(self.contract, version=2, max_agents=6, criteria=("Check binary",))
        self.contract.validate_successor(updated)
        self.assertEqual(self.contract.max_agents, 4)
        for change in ({"version": 1}, {"version": 3}, {"owner": "other"},
                       {"workspace": "/elsewhere"}, {"objective_id": "other"},
                       {"objective": "Changed original"}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.contract.validate_successor(replace(updated, **change))

    def test_scope_and_permission_choices_are_bounded(self):
        invalid = {
            "workspace": ("", "relative", "//host", "/a/", "/a/./b", "/a/../b", "/a//b", "/a\n"),
            "owner": ("", "name with spaces", "a" * 129),
            "objective_id": (None, "a\tb", " id", "a\u200bb"),
            "objective": (False, " ", "\0", "\udfff"),
            "baseline": ("main", "", "a" * 39, "z" * 40),
            "sandbox": ("danger-full-access", None),
            "approval": ("automatic", []),
        }
        for name, cases in invalid.items():
            for value in cases:
                with self.subTest(name=name, value=value), self.assertRaises(ValueError):
                    replace(self.contract, **{name: value})

    def test_limits_reject_bools_overflow_and_unsupported_capacity(self):
        for name in ("version", "max_assignments", "max_seconds", "max_agents",
                     "max_depth", "max_corrections", "max_retries", "max_units"):
            for bad in (-1, True, False, 1.0, "1", 2**63):
                with self.subTest(name=name, bad=bad), self.assertRaises(ValueError):
                    replace(self.contract, **{name: bad})
        for name in ("version", "max_agents", "max_assignments", "max_seconds"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                replace(self.contract, **{name: 0})
        self.assertEqual(replace(self.contract, max_agents=1).max_agents, 1)
        with self.assertRaises(ValueError):
            replace(self.contract, max_agents=101)

    def test_saved_schema_cannot_silently_default_or_override_a_limit(self):
        raw = self.contract.to_json()
        data = json.loads(raw)
        for name in data:
            remaining = dict(data)
            del remaining[name]
            with self.subTest(missing=name), self.assertRaises(ValueError):
                ObjectiveContract.from_json(json.dumps(remaining))
        for malformed in (None, "", "null", "[]", '{"version":2,' + raw[1:],
                          json.dumps({**data, "prompt": "No transcript"}),
                          json.dumps({**data, "max_agents": True}),
                          json.dumps({**data, "schema": 2}),
                          json.dumps({**data, "schema": True}),
                          json.dumps({**data, "authority": "Local tests"})):
            with self.assertRaises(ValueError):
                ObjectiveContract.from_json(malformed)

    def test_private_values_are_absent_from_repr_and_errors(self):
        raw = self.contract.to_json()
        with self.assertRaises(ValueError) as error:
            ObjectiveContract.from_json(raw[:-1] + ', "owner": "duplicate"}')
        for secret in (self.contract.objective_id, self.contract.workspace, self.contract.objective):
            self.assertNotIn(secret, repr(self.contract))
            self.assertNotIn(secret, str(error.exception))

    def test_record_limit_counts_utf8_bytes(self):
        entries = tuple(str(i) + "é" * 4000 for i in range(34))
        with self.assertRaises(ValueError):
            replace(self.contract, criteria=entries)
        with self.assertRaises(ValueError):
            ObjectiveContract.from_json(" " * (256 * 1024) + self.contract.to_json())
