"""File decisions must outlive delayed history without reviving retired work."""
import unittest
from unittest.mock import patch

from execution_flow import observe_review_event
from permission_policy import COMMAND_APPROVAL, FILE_APPROVAL, FilePreviews

SCOPE = dict(threadId="thread", turnId="turn")
REQUEST = dict(SCOPE, itemId="op")


def file(diff, ident="op", status="inProgress"):
    return dict(id=ident, type="fileChange", status=status,
                changes=[dict(path="demo", diff=diff, kind=dict(type="add"))])


def turn(*items):
    return dict(id="turn", status="inProgress", itemsView="full", items=list(items))


def start(cache, item):
    cache.observe("item/started", dict(SCOPE, item=item))


def finish(cache, ident):
    cache.observe("item/completed", dict(SCOPE, item=file("+done", ident, "completed")))


class RevisionIntegrity(unittest.TestCase):
    def test_only_matching_inflight_history_can_confirm_a_live_revision(self):
        for source in ("item", "turn", "update"):
            for existing in (False, True):
                for matching in (False, True):
                    with self.subTest(source=source, existing=existing, matching=matching):
                        cache = FilePreviews()
                        if existing:
                            start(cache, file("+A"))
                        old = cache.preview(FILE_APPROVAL, REQUEST)
                        self.assertEqual(old[2], existing)
                        read = cache.start_check()
                        live = file("+B")
                        if source == "item":
                            cache.observe("item/started", dict(SCOPE, item=live), checking=True)
                        elif source == "turn":
                            cache.observe_turn("thread", turn(live), checking=True)
                        else:
                            cache.observe("item/fileChange/patchUpdated",
                                          dict(REQUEST, changes=live["changes"]), checking=True)
                        self.assertFalse(cache.available(REQUEST))
                        cache.reconcile("thread", turn(live if matching else file("+A")), started=read)
                        self.assertEqual(cache.preview(FILE_APPROVAL, REQUEST)[2], matching)
                        if not matching:
                            # Neither a repeated start nor another stale read can settle the conflict.
                            start(cache, file("+A"))
                            for items in ([], [file("+A")], [dict(live, turnId="foreign")]):
                                cache.reconcile("thread", turn(*items))
                                self.assertIsNone(cache.item(REQUEST))
                            cache.reconcile("thread", turn(live))
                        self.assertEqual(cache.item(REQUEST)["changes"], live["changes"])
                        token = object()
                        self.assertFalse(cache.can_accept(FILE_APPROVAL, REQUEST, None, old, token, token))

    def test_partial_or_terminal_reply_cannot_replace_racing_live_patch(self):
        for stale in (file("+A", status="completed"), file("+B", status=None), file("+B", status="")):
            with self.subTest(status=stale["status"]):
                cache = FilePreviews()
                read = cache.start_check()
                cache.observe_turn("thread", turn(file("+B")), checking=True)
                cache.reconcile("thread", turn(stale), started=read)
                self.assertFalse(cache.preview(FILE_APPROVAL, REQUEST)[2])
                cache.reconcile("thread", turn(file("+B")))
                self.assertTrue(cache.available(REQUEST))

    def test_failed_read_preserves_live_revision_and_unrelated_controls(self):
        cache = FilePreviews()
        start(cache, file("+A", "other"))
        cache.start_check()  # abandoned before a reply
        cache.observe_turn("thread", turn(file("+B")), checking=True)
        cache.reconcile("thread", turn(file("+A"), file("+C", "other")))
        self.assertFalse(cache.available(REQUEST))
        self.assertEqual(cache.item(dict(REQUEST, itemId="other"))["changes"], file("+C")["changes"])
        cache.reconcile("thread", turn(file("+B")))
        self.assertTrue(cache.available(REQUEST))

    def test_snapshot_protects_even_an_unflagged_notice(self):
        cache = FilePreviews()
        read = cache.start_check()
        start(cache, file("+B"))
        cache.reconcile("thread", turn(file("+A")), started=read)
        self.assertIsNone(cache.item(REQUEST))
        cache.reconcile("thread", turn(file("+B")))
        self.assertTrue(cache.available(REQUEST))

    def test_mixed_start_sources_require_a_fresh_read_after_disagreement(self):
        cache = FilePreviews()
        read = cache.start_check()
        cache.observe("item/started", dict(SCOPE, item=file("+A")), checking=True)
        cache.observe_turn("thread", turn(file("+B")), checking=True)
        cache.reconcile("thread", turn(file("+A")), started=read)
        self.assertFalse(cache.preview(FILE_APPROVAL, REQUEST)[2])
        cache.reconcile("thread", turn(file("+A")))
        self.assertIsNone(cache.item(REQUEST))
        cache.reconcile("thread", turn(file("+B")))
        self.assertTrue(cache.available(REQUEST))

    def test_changed_start_cannot_be_confirmed_by_duplicate_notice(self):
        cache = FilePreviews()
        start(cache, file("+A"))
        for _ in range(3):
            start(cache, file("+B"))
            self.assertIsNone(cache.item(REQUEST))
        cache.reconcile("thread", turn(file("+B")))
        self.assertTrue(cache.available(REQUEST))


class OperationFinality(unittest.TestCase):
    def test_exact_completion_after_failed_or_conflicting_read_is_final(self):
        for source in ("item", "turn", "patch"):
            for prior in ("failed", "conflict"):
                for end in (dict(status="completed"), dict(status="failed"),
                            dict(status="declined"), dict(completedAtMs=123)):
                    with self.subTest(source=source, prior=prior, end=end):
                        cache = FilePreviews()
                        live = file("+B")
                        key = cache.key(REQUEST)
                        self.assertFalse(cache.preview(FILE_APPROVAL, REQUEST)[2])
                        read = cache.start_check()
                        if source == "item":
                            cache.observe("item/started", dict(SCOPE, item=live), checking=True)
                        elif source == "turn":
                            cache.observe_turn("thread", turn(live), checking=True)
                        else:
                            cache.observe("item/fileChange/patchUpdated",
                                          dict(REQUEST, changes=live["changes"]), checking=True)
                        if prior == "conflict":
                            cache.reconcile("thread", turn(file("+A")), started=read)
                        # Otherwise the read failed without producing a snapshot.
                        self.assertFalse(cache.preview(FILE_APPROVAL, REQUEST)[2])
                        cache.reconcile("thread", turn(dict(live, **end)), started=cache.start_check())
                        self.assertNotIn(key, cache.files)
                        self.assertIn(key, cache.expected)
                        self.assertFalse(cache.preview(FILE_APPROVAL, REQUEST)[2])
                        cache.retire(REQUEST, [])
                        self.assertFalse(cache.expected)
                        start(cache, live)
                        cache.observe("item/fileChange/patchUpdated", dict(REQUEST, changes=live["changes"]))
                        cache.reconcile("thread", turn(live))
                        self.assertFalse(cache.preview(FILE_APPROVAL, REQUEST)[2])

    def test_uncontested_terminal_history_still_retires_without_patch_payload(self):
        cache = FilePreviews()
        start(cache, file("+A"))
        cache.reconcile("thread", turn(dict(id="op", type="fileChange", status="completed")))
        cache.reconcile("thread", turn(file("+A")))
        self.assertFalse(cache.preview(FILE_APPROVAL, REQUEST)[2])

    def test_older_read_or_conflict_cannot_end_a_new_revision(self):
        live = file("+B")
        done = dict(live, status="completed")
        for change in ("identical revision", "conflict", "older patch", "foreign", "partial", "missing"):
            with self.subTest(change=change):
                cache = FilePreviews()
                cache.observe_turn("thread", turn(live), checking=True)
                read = cache.start_check()
                reply = turn(done)
                if change == "identical revision":
                    cache.observe_turn("thread", turn(live), checking=True)
                elif change == "conflict":
                    cache.invalidate(REQUEST)
                elif change == "older patch":
                    reply = turn(file("+A", status="completed"))
                elif change == "foreign":
                    reply = turn(dict(done, turnId="other"))
                elif change == "partial":
                    reply["itemsView"] = "summary"
                else:
                    reply = turn(dict(done, changes=[]))
                cache.reconcile("thread", reply, started=read)
                self.assertFalse(cache.preview(FILE_APPROVAL, REQUEST)[2])
                cache.reconcile("thread", turn(live))
                self.assertTrue(cache.preview(FILE_APPROVAL, REQUEST)[2])

    def test_limit_transition_refreshes_only_exposed_requests(self):
        with patch("permission_policy._RETIRED_FILE_LIMIT", 1):
            for inline in (False, True):
                with self.subTest(inline=inline):
                    cache = FilePreviews()
                    seen = dict(REQUEST, command="pwd", cwd="/tmp")
                    pending = dict(seen, itemId="other")
                    start(cache, dict(id="op", type="commandExecution", command="pwd", cwd="/tmp"))
                    self.assertTrue(cache.preview(COMMAND_APPROVAL, seen)[2])
                    shown = cache.preview(COMMAND_APPROVAL, pending)
                    self.assertTrue(shown[2])
                    def end(ident):
                        item = file("+done", ident, "completed")
                        event = (dict(method="turn/started", params=dict(threadId="thread", turn=turn(item)))
                                 if inline else dict(method="item/completed", params=dict(SCOPE, item=item)))
                        return observe_review_event(cache, event, "thread", "turn")
                    self.assertNotIn(cache.key(pending), end("first"))
                    self.assertNotIn(cache.key(pending), end("first"))
                    affected = end("overflow")
                    self.assertIn(cache.key(pending), affected)
                    self.assertNotIn(cache.key(seen), affected)
                    self.assertTrue(cache.preview(COMMAND_APPROVAL, seen)[2])
                    self.assertNotIn(cache.key(pending), end("another"))
                    disabled = cache.preview(COMMAND_APPROVAL, pending)
                    self.assertFalse(disabled[2])
                    self.assertIn("limit", disabled[1])
                    token = object()
                    self.assertFalse(cache.can_accept(COMMAND_APPROVAL, pending, None, shown, token, token))
                    cache.clear()
                    self.assertTrue(cache.preview(COMMAND_APPROVAL, pending)[2])

    def test_first_eviction_also_refreshes_request_only_commands(self):
        cache = FilePreviews()
        pending = dict(REQUEST, command="pwd", cwd="/tmp")
        self.assertTrue(cache.preview(COMMAND_APPROVAL, pending)[2])
        with patch("permission_policy._EVIDENCE_LIMIT", 1):
            for i in range(2):
                event = dict(method="item/started", params=dict(SCOPE, item=dict(id=str(i), type="agentMessage")))
                touched = observe_review_event(cache, event, "thread", "turn")
                self.assertEqual(cache.key(pending) in touched, bool(i))
        self.assertFalse(cache.preview(COMMAND_APPROVAL, pending)[2])


class PreviewRetention(unittest.TestCase):
    def test_new_preview_after_completed_files_and_no_resurrection(self):
        for size in (511, 512, 513, 1025):
            for inline in (True, False):
                with self.subTest(size=size, inline=inline):
                    cache = FilePreviews()
                    done = [file("+done", str(i), "completed") for i in range(size)]
                    if inline:
                        cache.observe_turn("thread", turn(*done))
                    else:
                        for item in done:
                            finish(cache, item["id"])
                    self.assertFalse(cache.preview(FILE_APPROVAL, REQUEST)[2])
                    cache.reconcile("thread", turn(*done, file("+new")))
                    self.assertTrue(cache.preview(FILE_APPROVAL, REQUEST)[2])
                    retired = dict(REQUEST, itemId="0")
                    start(cache, file("+late", "0"))
                    cache.observe("item/fileChange/patchUpdated", dict(retired, changes=file("+late")["changes"]))
                    cache.reconcile("thread", turn(file("+late", "0"), file("+new")))
                    self.assertFalse(cache.preview(FILE_APPROVAL, retired)[2])
                    self.assertTrue(cache.available(REQUEST))
                    self.assertEqual(len(cache.files), 1)
                    self.assertLessEqual(len(cache.observed), 512)

    def test_pinned_preview_survives_retirement_and_cannot_cross_scopes(self):
        cache = FilePreviews()
        start(cache, file("+keep"))
        self.assertTrue(cache.preview(FILE_APPROVAL, REQUEST)[2])
        for i in range(2049):
            finish(cache, str(i))
        self.assertTrue(cache.available(REQUEST))
        finish(cache, "op")
        cache.retire(REQUEST, [])
        start(cache, file("+replay"))
        self.assertFalse(cache.available(REQUEST))
        command = dict(id="op", type="commandExecution", status="inProgress", cwd="/tmp", command="pwd")
        cache.reconcile("thread", turn(command))
        self.assertFalse(cache.preview(COMMAND_APPROVAL, dict(REQUEST, cwd="/tmp", command="pwd"))[2])
        cache.observe("item/started", dict(SCOPE, turnId="next", item=file("+new")))
        cache.reconcile("thread", dict(turn(file("+new")), id="next"))
        self.assertTrue(cache.available(dict(REQUEST, turnId="next")))
        cache.clear()
        start(cache, file("+new"))
        self.assertTrue(cache.available(REQUEST))

    def test_completed_history_retires_the_payload_before_the_request_leaves(self):
        for status in ("completed", "failed", "declined"):
            with self.subTest(status=status):
                cache = FilePreviews()
                start(cache, file("+A"))
                self.assertTrue(cache.preview(FILE_APPROVAL, REQUEST)[2])
                cache.reconcile("thread", turn(file("+A", status=status)))
                self.assertFalse(cache.preview(FILE_APPROVAL, REQUEST)[2])
                self.assertIn(cache.key(REQUEST), cache.expected)
                self.assertFalse(cache.files)
                cache.reconcile("thread", turn(file("+A")))
                self.assertFalse(cache.preview(FILE_APPROVAL, REQUEST)[2])
                cache.retire(REQUEST, [])
                self.assertFalse(cache.expected)

    def test_completed_history_cannot_seed_a_late_start(self):
        cache = FilePreviews()
        cache.reconcile("thread", turn(file("+done", status="completed")))
        start(cache, file("+late"))
        cache.reconcile("thread", turn(file("+late")))
        self.assertFalse(cache.preview(FILE_APPROVAL, REQUEST)[2])

    def test_full_active_cache_never_drops_a_revision_then_accepts_old_history(self):
        cache = FilePreviews()
        for i in range(512):
            start(cache, file("+live", str(i)))
        cache.observe("item/fileChange/patchUpdated", dict(REQUEST, changes=file("+new")["changes"]))
        finish(cache, "0")
        cache.reconcile("thread", turn(file("+old")))
        self.assertFalse(cache.preview(FILE_APPROVAL, REQUEST)[2])
        self.assertLessEqual(len(cache.files), 512)

    def test_completion_before_request_resolution_does_not_fill_conflicts(self):
        cache = FilePreviews()
        for n in range(1025):
            ident = str(n)
            params = dict(REQUEST, itemId=ident)
            start(cache, file("+live", ident))
            self.assertTrue(cache.preview(FILE_APPROVAL, params)[2])
            finish(cache, ident)
            self.assertFalse(cache.preview(FILE_APPROVAL, params)[2])
            cache.retire(params, [])
        self.assertEqual(len(cache.retired_files), 1025)
        self.assertFalse(cache.files or cache.conflicts or cache.expected)

    def test_retirement_overflow_remains_bounded_and_keeps_existing_reviews(self):
        with patch("permission_policy._RETIRED_FILE_LIMIT", 3):
            cache = FilePreviews()
            start(cache, file("+keep"))
            self.assertTrue(cache.preview(FILE_APPROVAL, REQUEST)[2])
            for i in range(10):
                finish(cache, str(i))
            self.assertLessEqual(len(cache.retired_files), 3)
            for ident in ("0", "9", "new"):
                start(cache, file("+unsafe", ident))
                self.assertFalse(cache.preview(FILE_APPROVAL, dict(REQUEST, itemId=ident))[2])
            self.assertTrue(cache.available(REQUEST))
            cache.clear()
            start(cache, file("+new"))
            self.assertTrue(cache.available(REQUEST))
