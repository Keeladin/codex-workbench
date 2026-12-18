"""D16. History loss cannot grant permission to a replayed operation."""
import unittest

from permission_policy import COMMAND_APPROVAL, FILE_APPROVAL, FilePreviews


SCOPE = dict(threadId="thread", turnId="turn")
REQUEST = dict(SCOPE, itemId="op", command="pwd", cwd="/tmp")
COMMAND = dict(id="op", type="commandExecution", command="pwd", cwd="/tmp", status="inProgress")


def notice(cache, item):
    cache.observe("item/started", dict(SCOPE, item=item))


def turn(*items):
    return dict(id="turn", status="inProgress", items=list(items))


def fill(cache, count, offset=0):
    for n in range(offset, offset + count):
        notice(cache, dict(id=f"m{n}", type="agentMessage"))


class EvidenceRetentionTests(unittest.TestCase):
    def test_replay_does_not_repair_lost_command_evidence(self):
        for count in (511, 512, 1024, 1025):
            for replay in ("item", "turn"):
                with self.subTest(count=count, replay=replay):
                    cache = FilePreviews()
                    notice(cache, dict(COMMAND, cwd="/other"))
                    fill(cache, count)
                    if replay == "item":
                        notice(cache, COMMAND)
                    else:
                        cache.observe_turn("thread", turn(COMMAND))
                    self.assertFalse(cache.preview(COMMAND_APPROVAL, REQUEST)[2])
                    self.assertTrue(cache.blocked(REQUEST))
                    self.assertIsNone(cache.command(REQUEST))
                    self.assertTrue(cache.needs_capture("thread", dict(id="turn")))
                    for incomplete in (turn(), turn(dict(COMMAND, turnId="foreign")),
                                       dict(turn(COMMAND), itemsView="summary"),
                                       turn(dict(COMMAND, status="completed")),
                                       turn({k:v for k,v in COMMAND.items() if k!="status"})):
                        cache.reconcile("thread", incomplete)
                        self.assertFalse(cache.preview(COMMAND_APPROVAL, REQUEST)[2])
                    cache.reconcile("thread", turn(COMMAND))
                    self.assertTrue(cache.preview(COMMAND_APPROVAL, REQUEST)[2])

    def test_marker_capacity_and_scoped_recovery(self):
        cache = FilePreviews()
        fill(cache, 1024)
        self.assertEqual(len(cache.observed), 512)
        self.assertEqual(len(cache.evicted), 512)
        # Replaying the identical set moves markers without exceeding capacity.
        fill(cache, 1024)
        self.assertEqual(len(cache.evicted), 512)
        self.assertTrue(cache.evicted.isdisjoint(cache.observed))
        notice(cache, COMMAND)
        self.assertIsNone(cache.evicted)
        self.assertFalse(cache.preview(COMMAND_APPROVAL, REQUEST)[2])
        started = cache.start_check()
        fill(cache, 600, 1024)
        cache.reconcile("thread", turn(COMMAND), started=started)
        self.assertTrue(cache.preview(COMMAND_APPROVAL, REQUEST)[2])
        cache.clear()
        notice(cache, COMMAND)
        self.assertTrue(cache.preview(COMMAND_APPROVAL, REQUEST)[2])
        self.assertFalse(cache.evicted)
        self.assertFalse(cache.unverified)

    def test_no_room_to_observe_a_command_preserves_the_loss(self):
        cache = FilePreviews()
        for n in range(512):
            params = dict(REQUEST, itemId=f"p{n}")
            notice(cache, dict(COMMAND, id=params["itemId"]))
            self.assertTrue(cache.preview(COMMAND_APPROVAL, params)[2])
        notice(cache, dict(COMMAND, command="other"))
        self.assertEqual(set(cache.expected), set(cache.observed))
        self.assertIn(cache.key(REQUEST), cache.evicted)
        cache.retire(params, [])
        notice(cache, COMMAND)
        self.assertFalse(cache.preview(COMMAND_APPROVAL, REQUEST)[2])
        cache.reconcile("thread", turn(COMMAND))
        self.assertTrue(cache.preview(COMMAND_APPROVAL, REQUEST)[2])

    def test_long_turn_protects_pinned_commands_and_allows_verified_new_work(self):
        cache = FilePreviews()
        notice(cache, COMMAND)
        shown = cache.preview(COMMAND_APPROVAL, REQUEST)
        token = object()
        self.assertTrue(shown[2])
        fill(cache, 8192)
        # Across another full cache rotation a new request cannot be silently
        # authorised. A complete Recheck should still let the operator act.
        for n in range(600):
            command = dict(COMMAND, id=f"cmd-{n}")
            params = dict(REQUEST, itemId=command["id"])
            notice(cache, command)
            self.assertFalse(cache.preview(COMMAND_APPROVAL, params)[2])
            cache.reconcile("thread", turn(COMMAND, command))
            current = cache.preview(COMMAND_APPROVAL, params)
            self.assertTrue(current[2])
            self.assertTrue(cache.can_accept(COMMAND_APPROVAL, params, cache.command(params),
                                             current, token, token))
            cache.retire(params, [])
        self.assertTrue(cache.can_accept(COMMAND_APPROVAL, REQUEST, cache.command(REQUEST),
                                         shown, token, token))
        self.assertEqual(len(cache.observed), 512)
        self.assertTrue(cache.unverified <= cache.observed.keys())
        self.assertIsNone(cache.evicted)
        self.assertFalse(cache.conflicts)
        self.assertEqual(set(cache.expected), {cache.key(REQUEST)})

    def test_recheck_started_before_loss_cannot_admit_a_replay(self):
        cache = FilePreviews()
        notice(cache, dict(COMMAND, command="other"))
        started = cache.start_check()
        fill(cache, 512)
        notice(cache, COMMAND)
        cache.reconcile("thread", turn(COMMAND), started=started)
        self.assertFalse(cache.preview(COMMAND_APPROVAL, REQUEST)[2])
        cache.reconcile("thread", turn(COMMAND))
        self.assertTrue(cache.preview(COMMAND_APPROVAL, REQUEST)[2])

    def test_file_update_and_replayed_start_cannot_clear_lost_identity(self):
        cache = FilePreviews()
        params = dict(SCOPE, itemId="op")
        notice(cache, COMMAND)
        fill(cache, 512)
        patch = dict(id="op", type="fileChange", status="inProgress",
                     changes=[dict(path="demo", diff="+new")])
        cache.observe("item/fileChange/patchUpdated", dict(params, changes=patch["changes"]))
        notice(cache, patch)
        self.assertIsNone(cache.item(params))
        self.assertFalse(cache.preview(FILE_APPROVAL, params)[2])
        cache.reconcile("thread", turn(dict(patch, changes=[dict(path="demo", diff="+old")])))
        self.assertFalse(cache.preview(FILE_APPROVAL, params)[2])
        cache.reconcile("thread", turn(patch))
        self.assertTrue(cache.preview(FILE_APPROVAL, params)[2])
