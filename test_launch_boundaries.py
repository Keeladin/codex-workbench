#!/usr/bin/python3
"""Fixed D15/D16 acceptance matrix. Exercise both supervisors with mock RPCs.

Use system Python -IB. The optional argument is a trusted Workbench revision,
source archive or directory. Run each build in its own process. The driver and
fixtures come from the candidate so controls stay identical across builds.
"""
import argparse
from collections import Counter
from contextlib import redirect_stdout
import hashlib
import io
from itertools import permutations, product
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock

ROOT = Path(__file__).resolve().parent
EXPECTED = {'activity': 256, 'notice': 240, 'retention': 48}
# SHA-256 of the original 544 case names, sorted and joined with LF.
CASE_NAMES = '0c5b739f7b490d3cd8dc0f6a496ee7ea210bcd4e67d943ed7c0c443375039cf3'
MODES = (False, True)
METHODS = {
    'command': ('item/commandExecution/requestApproval', 'CommandExecutionRequestApprovalParams'),
    'file': ('item/fileChange/requestApproval', 'FileChangeRequestApprovalParams'),
    'permissions': ('item/permissions/requestApproval', 'PermissionsRequestApprovalParams'),
    'question': ('item/tool/requestUserInput', 'ToolRequestUserInputParams'),
}
SCHEMAS = {method:name for method, name in METHODS.values()}
SCHEMAS.update({'turn/started':'v2/TurnStartedNotification',
                'serverRequest/resolved':'v2/ServerRequestResolvedNotification',
                'thread/status/changed':'v2/ThreadStatusChangedNotification',
                'item/started':'v2/ItemStartedNotification', 'reply':'v2/TurnStartResponse'})


class Trial:
    def __init__(self, f, h, root, bg, linked, validators):
        self.f = f
        self.h = h
        self.validators = validators
        self.win, self.job, self.calls, self.ack = h.LaunchConsistency().launch(f, root, bg, linked)
        assert isinstance(self.win.rpc, Mock)
        self.turn = dict(id=f.TURN, status='inProgress', itemsView='full', items=[])
        self.linked = linked
        self.tasks = self.task_ids()
        assert len(self.tasks) == int(linked)

    def task_ids(self):
        return [(t['id'], t.get('thread'), t.get('agent')) for t in self.win.workflow.store.load()['tasks']]

    def send(self, method, params, request=False):
        if self.validators:
            self.validators[method].validate(params)
        if method == 'reply':
            from rpc_protocol import encode_frame, parse_frame
            self.ack(parse_frame(encode_frame(dict(id=1, result=params)))['result'])
        else:
            msg = dict(method=method, params=params)
            if request:
                msg['id'] = self.f.REQUEST_ID
            self.f.deliver(self.win, msg)

    def request(self, kind='command'):
        p = dict(self.f.SCOPE, itemId=self.f.ITEM_ID)
        if kind == 'question':
            p.update(isBlocking=True, questions=[dict(id='q', header='Fixture', question='Continue?')])
        else:
            p.update(startedAtMs=1)
        if kind in ('command', 'permissions'):
            p.update(cwd=str(self.win.project))
        if kind == 'command':
            p.update(command='pwd')
        if kind == 'permissions':
            p.update(permissions={})
        self.send(METHODS[kind][0], p, True)

    def command(self, variant):
        if variant == 'file':
            return dict(id=self.f.ITEM_ID, type='fileChange', status='inProgress',
                        changes=[dict(path='example.txt', diff='+fixture', kind=dict(type='update'))])
        item = self.f.command(self.win, variant)
        return dict(id=item['id'], type=item['type'], command=item['command'],
                    cwd=item['cwd'], status=item['status'], commandActions=[])

    def item_notice(self, item):
        self.send('item/started', dict(self.f.SCOPE, item=item, startedAtMs=2))

    def activity(self, order, edge, status, kind):
        """A resolution is final for interaction, independent of execution evidence."""
        w, j, f, h = self.win, self.job, self.f, self.h
        for event in order:
            if event == 'request':
                self.request(kind)
            elif event == 'resolution':
                # The installed schema has only these two fields.
                self.send('serverRequest/resolved', dict(threadId=f.THREAD, requestId=f.REQUEST_ID))
            elif event == 'start':
                self.send('turn/started', dict(threadId=f.THREAD, turn=self.turn))
            else:
                value = dict(type='active', activeFlags=[]) if event == 'active' else dict(type=edge)
                self.send('thread/status/changed', dict(threadId=f.THREAD, status=value))
            assert w.busy and not self.calls and not w.rpc.method_calls
            assert not w.workflow.store.load()['checkpoints'] and self.tasks == self.task_ids()
            if j is None:
                assert not w.clear_sent_draft.called
        self.send('reply', dict(turn=dict(self.turn, status=status)))
        # The release predates the Controls projection. Also exercise the
        # actual Stop and Recheck actions on every revision.
        c = (w.agents.controls(j) if j else w.controls()) if hasattr(w, 'controls') else None
        e = j.execution if j else w.session.execution
        seen = dict(locked=bool(w.busy), interactive=c.interactive if c else e.can_interact,
                    stop=c.can_stop if c else e.can_stop, recheck=c.can_recheck() if c else None,
                    checkpoints=len(w.workflow.store.load()['checkpoints']),
                    draft_retained=None if j else not w.clear_sent_draft.called,
                    task_retained=self.tasks == self.task_ids())
        assert not w.rpc.method_calls and not self.calls
        assert not (j.requests if j else w.approvals or w.questions)
        h.stop(w, j)
        targets = h.interrupts(self.calls)
        assert all(m == 'turn/interrupt' for m, *_ in self.calls)
        seen['old_interrupt'] = targets == [(f.THREAD, f.TURN)]
        guarded = order[0] != 'idle'
        live = not guarded and status == 'inProgress'
        finished = not guarded and not live
        passed = (seen['locked'] == (not finished) and seen['interactive'] == live
                  and seen['stop'] == live and seen['checkpoints'] == int(finished and self.linked)
                  and targets == ([(f.THREAD, f.TURN)] if live else []))
        if guarded:
            passed = passed and seen['recheck'] is not False and seen['task_retained'] and seen['draft_retained'] is not False
            if passed:
                old = dict(self.turn, status='interrupted' if status=='inProgress' else 'completed')
                f.lookup(w, [dict(self.turn, id='B'), old], True, job=j)
                calls = h.intercept(w)
                h.stop(w, j)
                seen['replacement_only'] = (h.interrupts(calls) == [(f.THREAD, 'B')]
                                            and len(calls) == 1 and bool(w.busy)
                                            and not w.workflow.store.load()['checkpoints']
                                            and self.tasks == self.task_ids())
                passed = seen['replacement_only']
        return dict(passed=bool(passed), **seen)

    def decision(self, prior, exact):
        w, j, f = self.win, self.job, self.f
        assert not w.rpc.method_calls and not self.calls
        enabled, token, click = f.snapshot(w, j)
        retired = prior is not None and prior[1] is not token
        if prior and (retired or not exact):
            prior[2]()
        stale = bool(w.rpc.method_calls)
        click()
        click()
        outgoing = list(w.rpc.method_calls)
        passed = (enabled == exact and not stale and outgoing == (f.ACCEPT if exact else []))
        result = dict(enabled=enabled, old_click_sent=stale, accepted=outgoing==f.ACCEPT,
                      had_button=prior is not None, retired=retired, passed=passed)
        if passed and not exact:
            if j and not hasattr(w.agents, "can_recheck") and not w.agents.buttons["recheck"].get_sensitive():
                return dict(result, passed=False, recheck=False, fresh_once=False)
            # The disputed card cannot be revived by a fresh successful read.
            f.lookup(w, [dict(self.turn, items=[self.command('exact')])], True, job=j)
            if prior:
                prior[2]()
            click()
            assert not w.rpc.method_calls
            current, _, accept = f.snapshot(w, j)
            accept()
            accept()
            result['fresh_once'] = current and w.rpc.method_calls == f.ACCEPT
            result['passed'] = result['fresh_once']
        return result

    def notice(self, order, delivery, variant):
        item = self.command(variant)
        prior = None
        for event in order:
            if event == 'reply':
                self.send('reply', dict(turn=self.turn))
            elif event == 'request':
                self.request()
            else:
                if self.f.REQUEST_ID in (self.job.requests if self.job else self.win.approvals):
                    prior = self.f.snapshot(self.win, self.job)
                if delivery == 'turn':
                    self.send('turn/started', dict(threadId=self.f.THREAD, turn=dict(self.turn, items=[item])))
                else:
                    self.item_notice(item)
        return self.decision(prior, variant == 'exact')

    def retention(self, delivery, count, replay, variant):
        """An unverified matching notice must not settle an earlier contradiction."""
        item = self.command(variant)
        extra = [dict(id=f'm{i}', type='agentMessage', text='fixture') for i in range(count)]
        items = [item, *extra]
        self.send('reply', dict(turn=dict(self.turn, items=items if delivery=='reply' else [])))
        if delivery == 'live':
            for entry in items:
                self.item_notice(entry)
        if replay:
            self.item_notice(self.command('exact'))
        self.request()
        return self.decision(None, variant == 'exact')


def scenarios():
    for order, edge, status, method in product(
            [('request','resolution','idle','active'), ('resolution','request','idle','active'),
             ('start','resolution','request','idle','active'), ('idle','active','resolution','request')],
            ('idle','systemError'), ('inProgress','completed'), METHODS):
        yield 'activity', (order,edge,status,method)
    for params in product(permutations(('request','reply','notice')), ('turn','item'),
                          ('exact','command','directory','file','completed')):
        yield 'notice', params
    for params in product(('reply','live'), (511,512), MODES, ('command','exact')):
        # After eviction an absent item is unknown. Avoid imposing liveness
        # on unknown evidence. Use exact controls just below the boundary.
        if params[1] == 512 and params[-1] == 'exact':
            continue
        yield 'retention', params


def check_names(names):
    totals = Counter(name.split(' / ')[0] for name in names)
    digest = hashlib.sha256('\n'.join(sorted(names)).encode()).hexdigest()
    if totals != EXPECTED or digest != CASE_NAMES:
        raise ValueError("The fixed launch benchmark changed or is incomplete")
    return totals


def run(candidate, schema):
    if not (sys.flags.isolated and __debug__):
        raise ValueError("Run the benchmark with /usr/bin/python3 -IB")
    validators = {}
    if schema:
        from jsonschema import Draft7Validator
        for kind, name in SCHEMAS.items():
            validators[kind] = Draft7Validator(json.loads((schema / (name + '.json')).read_bytes()))

    sys.path[:0] = [str(ROOT / 'packaging'), str(ROOT)]
    from compare_releases import source
    import check_approvals as fixture
    import test_launch_consistency as harness
    import test_transition_replay  # Bind the same launch helpers before importing the target.
    with tempfile.TemporaryDirectory(prefix="workbench-boundaries-") as directory:
        root = Path(directory)
        target = source(candidate, root)
        if not (target / 'workbench.py').is_file():
            raise ValueError("Expected a trusted Workbench source tree")
        os.environ.clear()
        os.environ.update(HOME=directory, CODEX_HOME=str(root / 'codex'), PATH=os.defpath,
                          GSETTINGS_BACKEND='memory', GTK_A11Y='none',
                          GIT_CONFIG_NOSYSTEM='1', GIT_CONFIG_GLOBAL=os.devnull)
        sys.path.insert(0, str(target))
        import workbench
        assert Path(workbench.__file__).parent == target
        cases = {}
        for (group, args), background, linked in product(scenarios(), MODES, MODES):
            name = ' / '.join([group, 'Agents' if background else 'Chat', 'linked' if linked else 'unlinked',
                               *[' '.join(a) if isinstance(a, tuple) else str(a) for a in args]])
            if name in cases:
                raise ValueError("Duplicate launch boundary case")
            with tempfile.TemporaryDirectory(dir=root) as subdir:
                try:
                    trial = Trial(fixture, harness, Path(subdir), background, linked, validators)
                    cases[name] = getattr(trial, group)(*args)
                except Exception as exc:
                    raise RuntimeError(f"{name} failed to run ({type(exc).__name__})") from exc
        totals = check_names(cases)
        passed = Counter(k.split(' / ')[0] for k, v in cases.items() if v['passed'])
        return dict(complete=True, totals=totals, passed=passed, schema_checked=bool(schema), cases=cases)


class LaunchBoundaries(unittest.TestCase):
    def test_fixed_matrix(self):
        # Isolate environment, module cache and GTK globals from unittest discovery.
        result = subprocess.run([sys.executable, '-IB', str(Path(__file__).resolve())],
                                text=True, capture_output=True, timeout=180)
        self.assertIn(result.returncode, (0, 1), result.stderr + result.stdout[:500])
        report = json.loads(result.stdout)
        self.assertTrue(report['complete'])
        check_names(report['cases'])
        for name, outcome in report['cases'].items():
            with self.subTest(case=name):
                self.assertTrue(outcome['passed'], outcome)
        self.assertEqual(report['passed'], EXPECTED)
        self.assertEqual(result.returncode, 0)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('candidate', nargs='?', default=str(ROOT))
    parser.add_argument('--schema', type=Path, help='Validate inputs against CLI JSON schemas')
    args = parser.parse_args()
    try:
        with redirect_stdout(io.StringIO()):
            report = run(args.candidate, args.schema)
    except Exception as exc:
        error = str(exc) if isinstance(exc, (RuntimeError, ValueError)) else type(exc).__name__
        print(json.dumps(dict(complete=False, error=error)))
        return 2
    print(json.dumps(report))
    return int(report['totals'] != report['passed'])


if __name__ == '__main__':
    sys.exit(main())
