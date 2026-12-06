import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest


SCRIPT = Path(__file__).with_name('merge.py').resolve()
HEAD = 'a' * 40


class MergeTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.directory = Path(self.temp.name)
        self.payload = {
            'repository': {'id': 42, 'full_name': 'owner/project', 'default_branch': 'main',
                           'owner': {'id': 7, 'login': 'owner'}},
            'workflow_run': {'id': 98, 'run_attempt': 2, 'pull_requests': []},
        }
        self.run = {'run_attempt': 2, 'head_repository': {'id': 42}, 'head_sha': HEAD,
                    'head_branch': 'fix/one', 'event': 'pull_request', 'status': 'completed',
                    'conclusion': 'success', 'path': '.github/workflows/ci.yml'}
        self.pull = {'number': 11, 'state': 'open', 'draft': False, 'user': {'id': 7},
                     'title': 'Fix the thing', 'head': {'ref': 'fix/one', 'sha': HEAD, 'repo': {'id': 42}},
                     'base': {'ref': 'main', 'repo': {'id': 42}}}
        self.responses = {'run': self.run, 'pulls': [self.pull], 'merge': {'merged': True, 'sha': 'b' * 40}}
        fake = self.directory / 'gh'
        fake.write_text('''#!/usr/bin/env python3
import json, os, sys
from pathlib import Path
folder = Path(os.environ['FAKE_GITHUB'])
arguments = sys.argv[1:]
with (folder / 'calls').open('a') as calls:
    print(json.dumps(arguments), file=calls)
data = json.loads((folder / 'responses').read_text())
if arguments[0] == 'workflow':
    sys.exit(0)
route = arguments[1] if arguments[1] != '--method' else arguments[3]
key = 'run' if '/actions/runs/' in route else 'merge' if route.endswith('/merge') else 'pulls'
print(json.dumps(data[key]))
''')
        fake.chmod(0o755)

    def execute(self, event='workflow_run'):
        event_file = self.directory / 'event.json'
        event_file.write_text(json.dumps(self.payload))
        (self.directory / 'responses').write_text(json.dumps(self.responses))
        calls = self.directory / 'calls'
        calls.write_text('')
        env = dict(os.environ, GITHUB_EVENT_NAME=event, GITHUB_EVENT_PATH=str(event_file),
                   FAKE_GITHUB=str(self.directory), PATH=f'{self.directory}{os.pathsep}{os.environ["PATH"]}')
        process = subprocess.run(['python3', str(SCRIPT)], env=env, capture_output=True, text=True)
        return process, [json.loads(line) for line in calls.read_text().splitlines()]

    def test_exact_owner_head_merges_and_dispatches_nightly(self):
        process, calls = self.execute()
        self.assertEqual(process.returncode, 0, process.stderr)
        self.assertEqual(calls[2], [
            'api', '--method', 'PUT', 'repos/owner/project/pulls/11/merge',
            '-f', f'sha={HEAD}', '-f', 'merge_method=squash', '-f', 'commit_title=* Fix the thing (#11)',
        ])
        self.assertEqual(calls[3], ['workflow', 'run', 'nightly.yml', '--repo', 'owner/project', '--ref', 'main'])

    def test_stale_unsuccessful_or_foreign_ci_never_reads_or_merges_pr(self):
        for field, value in [('run_attempt', 3), ('status', 'in_progress'), ('conclusion', 'failure'),
                             ('event', 'workflow_dispatch'), ('path', '.github/workflows/other.yml'),
                             ('head_repository', {'id': 44})]:
            with self.subTest(field=field):
                self.responses['run'] = dict(self.run, **{field: value})
                process, calls = self.execute()
                self.assertEqual(process.returncode, 0, process.stderr)
                self.assertEqual(len(calls), 1)

    def test_stale_ineligible_or_ambiguous_pull_request_never_merges(self):
        for field, value in [('draft', True), ('state', 'closed'), ('user', {'id': 8}),
                             ('head', dict(self.pull['head'], sha='c' * 40)),
                             ('head', dict(self.pull['head'], repo={'id': 43})),
                             ('base', dict(self.pull['base'], ref='develop'))]:
            with self.subTest(field=field, value=value):
                self.responses['pulls'] = [dict(self.pull, **{field: value})]
                process, calls = self.execute()
                self.assertEqual(process.returncode, 0, process.stderr)
                self.assertEqual(len(calls), 2)
        self.responses['pulls'] = [self.pull, dict(self.pull, number=12)]
        process, calls = self.execute()
        self.assertEqual(process.returncode, 0, process.stderr)
        self.assertEqual(len(calls), 2)

    def test_merge_refusal_does_not_dispatch_nightly(self):
        self.responses['merge'] = {'merged': False}
        process, calls = self.execute()
        self.assertNotEqual(process.returncode, 0)
        self.assertEqual(len(calls), 3)

    def test_other_events_do_nothing(self):
        process, calls = self.execute('pull_request')
        self.assertEqual(process.returncode, 0, process.stderr)
        self.assertEqual(calls, [])


if __name__ == '__main__':
    unittest.main()
