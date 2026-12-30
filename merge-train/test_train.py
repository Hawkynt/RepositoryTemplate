"""Behaviour of the merge train (CONTRIBUTING.md, "The merge train").

Git is real: a bare `origin` with `refs/pull/<n>/head` refs, and a clone the train works in. GitHub is
an in-memory fake whose merge endpoint performs a real squash on `origin`, so the tree comparison the
train makes after landing is checked against what a merge actually produces.
"""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import train  # noqa: E402

OWNER, STRANGER, REPO_ID, FORK_ID = 7, 99, 42, 4242
BOT = train.ACTIONS_BOT_ID


def git(cwd, *arguments, env=None):
    return subprocess.run(['git', *arguments], cwd=cwd, check=True, capture_output=True, text=True,
                          env=env).stdout.strip()


class FakeGitHub:
    def __init__(self, origin):
        self.origin = origin
        self.pulls = {}
        self.green = set()
        self.pushed_at = {}
        self.merge_comments = {}
        self.statuses = {}
        self.workflow_files = set()
        self.runs = []
        self.labels = {}
        self.comments = []
        self.dispatched = []
        self.reruns = []
        self.cancelled = []
        self.failed_jobs = set()
        self.merged = []
        self.approved_runs = []
        self.reactions = []
        self.pending_approval = {}
        self.refuse_merge = {}
        self.landed = []  # (number, head_ref, head_sha), newest first
        self.refuse_push = set()
        self.signed = []

    # -- pull requests
    def _labelled(self, pull):
        return pull._replace(labels=tuple(pull.labels) + tuple(sorted(self.labels.get(pull.number, ()))))

    def open_pulls(self, base):
        return [self._labelled(p) for p in self.pulls.values() if p.base_ref == base]

    def pull(self, number):
        return self._labelled(self.pulls[number]) if number in self.pulls else None

    def stacked_pulls(self, default_branch):
        return [self._labelled(p) for p in self.pulls.values() if p.base_ref != default_branch]

    def landed_heads(self):
        return [train.Landed(*landed) for landed in self.landed]

    def retarget(self, number, base):
        self.pulls[number] = self.pulls[number]._replace(base_ref=base)

    def commit_signed(self, tree, parents, message):
        self.signed.append(message)
        return git(self.origin, 'commit-tree', tree, *[a for p in parents for a in ('-p', p)], '-m', message)

    def advance_branch(self, name, sha):
        if name in self.refuse_push:
            return False
        for number, pull in self.pulls.items():
            if pull.head_ref == name:
                git(self.origin, 'merge-base', '--is-ancestor', pull.head_sha, sha)
                self.pulls[number] = pull._replace(head_sha=sha)
                git(self.origin, 'update-ref', f'refs/pull/{number}/head', sha)
        return True

    def gate_ok(self, pull):
        return pull.head_sha in self.green

    def head_pushed_at(self, pull):
        return self.pushed_at.get(pull.head_sha)

    def owner_merge_comments(self, number):
        return self.merge_comments.get(number, [])

    def touches_workflows(self, number):
        return number in self.workflow_files

    def add_label(self, number, name):
        self.labels.setdefault(number, set()).add(name)

    def remove_label(self, number, name):
        self.labels.setdefault(number, set()).discard(name)

    def comment(self, number, body):
        self.comments.append((number, body))

    def react(self, comment_id, content):
        self.reactions.append((comment_id, content))

    # -- statuses
    def latest_status(self, sha):
        return (self.statuses.get(sha) or [None])[-1]

    def set_status(self, sha, state, description, url=None):
        self.statuses.setdefault(sha, []).append(state)

    # -- refs
    def branch_sha(self, name):
        try:
            return git(self.origin, 'rev-parse', '--verify', f'refs/heads/{name}')
        except subprocess.CalledProcessError:
            return None

    def delete_branch(self, name):
        git(self.origin, 'update-ref', '-d', f'refs/heads/{name}')

    def tree_of(self, sha):
        return git(self.origin, 'rev-parse', f'{sha}^{{tree}}')

    # -- actions
    def dispatch(self, workflow, ref):
        self.dispatched.append((workflow, ref))

    def latest_run(self, workflow, branch, sha):
        matching = [r for r in self.runs if r['workflow'] == workflow and r['head_sha'] == sha]
        return matching[-1] if matching else None

    def rerun_failed(self, run_id):
        self.reruns.append(run_id)

    def cancel(self, run_id):
        self.cancelled.append(run_id)

    def has_failed_job(self, run_id):
        return run_id in self.failed_jobs

    def approve_pending_runs(self, sha):
        self.approved_runs.extend(self.pending_approval.pop(sha, []))

    def merge(self, number, sha, title, body):
        if number in self.refuse_merge:
            raise train.MergeRefused(self.refuse_merge[number])
        pull = self.pulls[number]
        assert pull.head_sha == sha, 'merge must be pinned to the tested head'
        main = git(self.origin, 'rev-parse', 'refs/heads/main')
        tree = git(self.origin, 'merge-tree', '--write-tree', main, sha)
        commit = git(self.origin, 'commit-tree', tree, '-p', main, '-m', f'{title}\n\n{body}')
        git(self.origin, 'update-ref', 'refs/heads/main', commit)
        self.merged.append((number, title, body))
        self.landed.insert(0, (number, pull.head_ref, pull.head_sha))
        del self.pulls[number]
        return commit


class TrainTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        self.env = dict(os.environ, GIT_AUTHOR_NAME='t', GIT_AUTHOR_EMAIL='t@t', GIT_COMMITTER_NAME='t',
                        GIT_COMMITTER_EMAIL='t@t', GIT_CONFIG_GLOBAL=str(root / 'gitconfig'),
                        GIT_CONFIG_NOSYSTEM='1')
        os.environ.update({k: self.env[k] for k in ('GIT_CONFIG_GLOBAL', 'GIT_CONFIG_NOSYSTEM',
                                                     'GIT_AUTHOR_NAME', 'GIT_AUTHOR_EMAIL',
                                                     'GIT_COMMITTER_NAME', 'GIT_COMMITTER_EMAIL')})
        (root / 'gitconfig').write_text('[commit]\n\tgpgsign = false\n[init]\n\tdefaultBranch = main\n')
        self.origin = root / 'origin.git'
        self.author = root / 'author'
        self.work = root / 'work'
        git(root, 'init', '--bare', '-q', str(self.origin))
        git(root, 'clone', '-q', str(self.origin), str(self.author))
        self.write('a.txt', 'one\ntwo\nthree\n')
        self.write('b.txt', 'b\n')
        git(self.author, 'add', '.')
        git(self.author, 'commit', '-q', '-m', 'base')
        git(self.author, 'push', '-q', 'origin', 'HEAD:main')
        git(root, 'clone', '-q', str(self.origin), str(self.work))
        self.github = FakeGitHub(self.origin)
        self.repo = train.Repository(id=REPO_ID, full_name='owner/project', owner_id=OWNER,
                                     default_branch='main')
        self.now = 10_000_000_000

    def write(self, name, text):
        (self.author / name).write_text(text)

    def open_pull(self, number, files, author=OWNER, title=None, body='', head_repo=None, green=True,
                  head_ref='', on=None):
        """`on`: the number of the pull request this one is stacked on."""
        git(self.author, 'checkout', '-q', '-B', f'pr{number}', f'pr{on}' if on else 'origin/main')
        for name, text in files.items():
            self.write(name, text)
        git(self.author, 'add', '.')
        git(self.author, 'commit', '-q', '-m', f'change {number}')
        sha = git(self.author, 'rev-parse', 'HEAD')
        git(self.author, 'push', '-q', '-f', 'origin', f'HEAD:refs/pull/{number}/head')
        git(self.author, 'checkout', '-q', '--detach', 'origin/main')
        self.github.pulls[number] = train.Pull(
            number=number, title=title or f'+ change {number}', body=body, author_id=author,
            head_sha=sha, head_repo_id=head_repo or (REPO_ID if author in (OWNER, BOT) else FORK_ID),
            base_ref=f'pr{on}' if on else 'main', draft=False, labels=(), head_ref=head_ref or f'pr{number}')
        if green:
            self.github.green.add(sha)
        return sha

    def advance_main(self, name, text):
        git(self.author, 'fetch', '-q', 'origin')
        git(self.author, 'checkout', '-q', '--detach', 'origin/main')
        self.write(name, text)
        git(self.author, 'add', '.')
        git(self.author, 'commit', '-q', '-m', 'manual')
        git(self.author, 'push', '-q', 'origin', 'HEAD:main')

    def make_train(self, app=False, max_batch=8):
        config = train.Config(gate_workflow='smoke.yml', full_workflow='ci.yml',
                              nightly_workflow='nightly.yml', max_batch=max_batch,
                              can_write_workflows=app, dispatch_nightly=not app,
                              refresh_workflows=('generate.yml', 'screenshots.yml'))
        return train.Train(self.github, train.Git(self.work), self.repo, config, now=lambda: self.now)

    def cars(self):
        tip = self.github.branch_sha(train.TRAIN_BRANCH)
        if tip is None:
            return []
        log = git(self.origin, 'log', '--reverse', '--format=%B%x1e', f'refs/heads/main..{tip}')
        return [train.parse_car(message)[0] for message in log.split('\x1e') if message.strip()]

    def finish_run(self, conclusion, attempt=1):
        tip = self.github.branch_sha(train.TRAIN_BRANCH)
        self.github.runs.append({'id': len(self.github.runs) + 1, 'workflow': 'ci.yml', 'head_sha': tip,
                                 'status': 'completed', 'conclusion': conclusion, 'run_attempt': attempt,
                                 'html_url': 'https://run'})

    # -- boarding ------------------------------------------------------------------------------

    def test_owner_pull_with_green_gate_boards_and_full_battery_is_dispatched(self):
        head = self.open_pull(1, {'b.txt': 'b1\n'})
        self.make_train().tick()
        self.assertEqual(self.cars(), [1])
        self.assertEqual(self.github.dispatched, [('ci.yml', train.TRAIN_BRANCH)])
        self.assertEqual(self.github.latest_status(head), 'pending')

    def test_pull_requests_that_are_not_eligible_stay_off_the_train(self):
        self.open_pull(1, {'b.txt': 'draft\n'})
        self.github.pulls[1] = self.github.pulls[1]._replace(draft=True)
        self.open_pull(2, {'c.txt': 'held\n'})
        self.github.pulls[2] = self.github.pulls[2]._replace(labels=('train:hold',))
        self.open_pull(3, {'d.txt': 'red gate\n'}, green=False)
        failed = self.open_pull(4, {'e.txt': 'failed before\n'})
        self.github.set_status(failed, 'failure', 'x')
        self.open_pull(5, {'f.txt': 'stranger\n'}, author=STRANGER)
        self.open_pull(6, {'g.txt': 'owner, but from a fork\n'}, head_repo=FORK_ID)
        self.make_train().tick()
        self.assertEqual(self.cars(), [])
        self.assertEqual(self.github.dispatched, [])

    def test_stranger_pull_boards_after_owner_merge_comment_on_its_current_head(self):
        head = self.open_pull(5, {'f.txt': 'stranger\n'}, author=STRANGER)
        self.github.pushed_at[head] = '2026-12-06T10:00:00Z'
        self.github.merge_comments[5] = ['2026-12-06T10:05:00Z']
        self.make_train().tick()
        self.assertEqual(self.cars(), [5])

    def test_push_after_the_merge_comment_voids_the_approval(self):
        head = self.open_pull(5, {'f.txt': 'stranger\n'}, author=STRANGER)
        self.github.pushed_at[head] = '2026-12-06T10:10:00Z'
        self.github.merge_comments[5] = ['2026-12-06T10:05:00Z']
        self.make_train().tick()
        self.assertEqual(self.cars(), [])

    def test_pull_that_conflicts_with_the_batch_waits_and_one_that_conflicts_with_main_is_labelled(self):
        self.open_pull(1, {'a.txt': 'one\nTWO\nthree\n'})
        self.open_pull(2, {'a.txt': 'one\nzwei\nthree\n'})
        self.open_pull(3, {'b.txt': 'b3\n'})
        self.make_train().tick()
        self.assertEqual(self.cars(), [1, 3])
        self.assertNotIn('needs-rebase', self.github.labels.get(2, set()))

        self.advance_main('b.txt', 'conflicting main\n')
        self.github.delete_branch(train.TRAIN_BRANCH)
        self.make_train().tick()
        self.assertIn('needs-rebase', self.github.labels[3])

    def test_batch_is_capped(self):
        for number in range(1, 5):
            self.open_pull(number, {f'f{number}.txt': 'x\n'})
        self.make_train(max_batch=3).tick()
        self.assertEqual(self.cars(), [1, 2, 3])

    def test_workflow_change_needs_the_app_token(self):
        self.open_pull(1, {'b.txt': 'b1\n'})
        self.github.workflow_files.add(1)
        self.make_train().tick()
        self.assertEqual(self.cars(), [])
        self.assertIn('merge-manually', self.github.labels[1])

        self.make_train(app=True).tick()
        self.assertEqual(self.cars(), [1])
        self.assertNotIn('merge-manually', self.github.labels[1])

    # -- running ------------------------------------------------------------------------------

    def test_running_train_is_left_alone(self):
        self.open_pull(1, {'b.txt': 'b1\n'})
        self.make_train().tick()
        tip = self.github.branch_sha(train.TRAIN_BRANCH)
        self.github.runs.append({'id': 1, 'workflow': 'ci.yml', 'head_sha': tip, 'status': 'in_progress',
                                 'conclusion': None, 'run_attempt': 1, 'html_url': 'u'})
        self.open_pull(2, {'c.txt': 'c\n'})
        self.make_train().tick()
        self.assertEqual(self.cars(), [1])
        self.assertEqual(len(self.github.dispatched), 1)

    def test_lost_dispatch_is_repeated_after_ten_minutes(self):
        self.open_pull(1, {'b.txt': 'b1\n'})
        self.now = int(subprocess.check_output(['date', '+%s']).strip())
        self.make_train().tick()
        self.make_train().tick()
        self.assertEqual(len(self.github.dispatched), 1)
        self.now += 11 * 60
        self.make_train().tick()
        self.assertEqual(len(self.github.dispatched), 2)

    def test_main_moving_under_the_train_cancels_and_reassembles(self):
        self.open_pull(1, {'b.txt': 'b1\n'})
        self.make_train().tick()
        old_tip = self.github.branch_sha(train.TRAIN_BRANCH)
        self.github.runs.append({'id': 1, 'workflow': 'ci.yml', 'head_sha': old_tip, 'status': 'in_progress',
                                 'conclusion': None, 'run_attempt': 1, 'html_url': 'u'})
        self.advance_main('z.txt', 'z\n')
        self.make_train().tick()
        self.assertEqual(self.github.cancelled, [1])
        self.assertEqual(self.cars(), [1])
        self.assertNotEqual(self.github.branch_sha(train.TRAIN_BRANCH), old_tip)

    # -- landing ------------------------------------------------------------------------------

    def test_green_train_lands_in_order_and_main_holds_the_tested_tree(self):
        first = self.open_pull(1, {'b.txt': 'b1\n'}, title='a feature',
                               body='+ thing\n\nCo-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>\n'
                                    '🤖 Generated with [Claude Code](https://claude.com/claude-code)\n'
                                    'Closes #9')
        second = self.open_pull(2, {'c.txt': 'c\n'}, title='# crash')
        self.make_train().tick()
        tested = self.github.tree_of(self.github.branch_sha(train.TRAIN_BRANCH))
        self.finish_run('success')
        self.make_train().tick()
        self.assertEqual([m[0] for m in self.github.merged], [1, 2])
        self.assertEqual(self.github.merged[0][1], '* a feature (#1)')
        self.assertEqual(self.github.merged[1][1], '# crash (#2)')
        self.assertEqual(self.github.merged[0][2], '+ thing\n\nCloses #9')
        self.assertEqual(self.github.tree_of(self.github.branch_sha('main')), tested)
        self.assertEqual(self.github.statuses[first][-1], 'success')
        self.assertEqual(self.github.statuses[second][-1], 'success')
        self.assertIsNone(self.github.branch_sha(train.TRAIN_BRANCH))
        self.assertIn(('nightly.yml', 'main'), self.github.dispatched)

    def test_landing_dispatches_the_refresh_workflows_on_main(self):
        self.open_pull(1, {'b.txt': 'b1\n'})
        self.make_train().tick()
        self.finish_run('success')
        self.make_train().tick()
        self.assertIn(('generate.yml', 'main'), self.github.dispatched)
        self.assertIn(('screenshots.yml', 'main'), self.github.dispatched)

    def test_a_landing_of_nothing_but_a_refresh_does_not_refresh_again(self):
        self.open_pull(1, {'shot.png': 'new\n'}, author=BOT, head_ref=train.REFRESH_BRANCH)
        self.make_train().tick()
        self.assertEqual(self.cars(), [1])
        self.finish_run('success')
        self.make_train().tick()
        self.assertEqual([m[0] for m in self.github.merged], [1])
        self.assertNotIn(('generate.yml', 'main'), self.github.dispatched)

    def test_automation_pull_from_a_fork_is_not_eligible(self):
        self.open_pull(1, {'shot.png': 'new\n'}, author=BOT, head_repo=FORK_ID)
        self.make_train().tick()
        self.assertEqual(self.cars(), [])

    def test_pull_that_changed_after_boarding_stops_the_landing_there(self):
        self.open_pull(1, {'b.txt': 'b1\n'})
        self.open_pull(2, {'c.txt': 'c\n'})
        self.open_pull(3, {'d.txt': 'd\n'})
        self.make_train().tick()
        self.finish_run('success')
        self.github.pulls[2] = self.github.pulls[2]._replace(head_sha='f' * 40)
        self.make_train().tick()
        self.assertEqual([m[0] for m in self.github.merged], [1])

    def test_refresh_boards_last_so_its_new_commit_keeps_nobody_from_landing(self):
        self.open_pull(1, {'shot.png': 'new\n'}, author=BOT, head_ref=train.REFRESH_BRANCH)
        self.open_pull(2, {'b.txt': 'b1\n'})
        self.open_pull(3, {'c.txt': 'c\n'})
        self.make_train().tick()
        self.assertEqual(self.cars(), [2, 3, 1])
        self.finish_run('success')
        self.github.pulls[1] = self.github.pulls[1]._replace(head_sha='f' * 40)
        self.make_train().tick()
        self.assertEqual([m[0] for m in self.github.merged], [2, 3])

    def test_merge_github_refuses_rejects_that_pull_and_leaves_the_rest_for_the_next_train(self):
        self.open_pull(1, {'b.txt': 'b1\n'})
        refused = self.open_pull(2, {'c.txt': 'c\n'}, author=STRANGER)
        self.github.pushed_at[refused] = '2026-12-06T10:00:00Z'
        self.github.merge_comments[2] = ['2026-12-06T10:05:00Z']
        self.open_pull(3, {'d.txt': 'd\n'})
        self.make_train().tick()
        self.finish_run('success')
        self.github.refuse_merge[2] = 'Commits must have verified signatures.'
        self.make_train().tick()
        self.assertEqual([m[0] for m in self.github.merged], [1])
        self.assertEqual(self.github.statuses[refused][-1], 'failure')
        self.assertIn('verified signatures', self.github.comments[0][1])
        self.assertEqual(self.cars(), [3])

    # -- failure ------------------------------------------------------------------------------

    def test_first_failure_reruns_the_failed_jobs(self):
        self.open_pull(1, {'b.txt': 'b1\n'})
        self.make_train().tick()
        self.finish_run('failure', attempt=1)
        self.make_train().tick()
        self.assertEqual(self.github.reruns, [1])
        self.assertEqual(self.cars(), [1])

    def test_lone_pull_that_fails_twice_is_marked_and_told(self):
        head = self.open_pull(1, {'b.txt': 'b1\n'})
        self.make_train().tick()
        self.finish_run('failure', attempt=2)
        self.make_train().tick()
        self.assertEqual(self.github.statuses[head][-1], 'failure')
        self.assertEqual(self.github.comments[0][0], 1)
        self.assertIn('https://run', self.github.comments[0][1])
        self.assertEqual(self.cars(), [])

    def test_failing_batch_is_halved_at_once(self):
        for number in range(1, 5):
            self.open_pull(number, {f'f{number}.txt': 'x\n'})
        self.make_train().tick()
        self.finish_run('failure', attempt=1)
        self.make_train().tick()
        self.assertEqual(self.cars(), [1, 2])
        self.assertEqual(self.github.reruns, [])

    def start_run(self, number_of_pulls):
        for number in range(1, number_of_pulls + 1):
            self.open_pull(number, {f'f{number}.txt': 'x\n'})
        self.make_train().tick()
        self.github.runs.append({'id': 1, 'workflow': 'ci.yml', 'status': 'in_progress', 'conclusion': None,
                                 'head_sha': self.github.branch_sha(train.TRAIN_BRANCH), 'run_attempt': 1,
                                 'html_url': 'u'})
        self.github.failed_jobs.add(1)

    def test_running_batch_with_a_failed_job_is_stopped_and_halved(self):
        self.start_run(4)
        self.make_train().tick()
        self.assertEqual(self.github.cancelled, [1])
        self.assertEqual(self.cars(), [1, 2])
        self.assertEqual(self.github.merged, [])

    def test_running_lone_pull_with_a_failed_job_finishes_its_run(self):
        self.start_run(1)
        self.make_train().tick()
        self.assertEqual(self.github.cancelled, [])
        self.assertEqual(self.cars(), [1])

    # -- stacks ---------------------------------------------------------------------------------

    def land_parent_of_a_stack(self):
        """#1 changes a line, #2 stacked on it changes that line again; #1 lands as a squash."""
        self.open_pull(1, {'a.txt': 'one\nTWO\nthree\n'})
        child = self.open_pull(2, {'a.txt': 'one\nTWO and a half\nthree\n'}, on=1)
        self.make_train().tick()
        self.assertEqual(self.cars(), [1])
        self.finish_run('success')
        self.make_train().tick()
        self.assertEqual([m[0] for m in self.github.merged], [1])
        return child

    def test_stacked_pull_is_retargeted_and_replayed_once_its_parent_landed(self):
        child = self.land_parent_of_a_stack()
        pull = self.github.pull(2)
        self.assertEqual(pull.base_ref, 'main')
        self.assertNotEqual(pull.head_sha, child)
        parents = git(self.origin, 'rev-list', '--parents', '-1', pull.head_sha).split()[1:]
        self.assertEqual(parents, [child, self.github.branch_sha('main')])
        self.assertEqual(git(self.origin, 'show', f'{pull.head_sha}:a.txt'), 'one\nTWO and a half\nthree')
        self.assertIn(('smoke.yml', 'pr2'), self.github.dispatched)
        self.assertNotIn(train.REBASE_LABEL, self.github.labels.get(2, set()))
        self.assertIsNone(self.github.branch_sha(train.REPLAY_BRANCH))
        # its gate passes on the new head: it rides the next train
        self.github.green.add(pull.head_sha)
        self.make_train().tick()
        self.assertEqual(self.cars(), [2])

    def test_stacked_pull_waits_while_its_parent_is_open(self):
        self.open_pull(1, {'a.txt': 'x\n'}, green=False)
        head = self.open_pull(2, {'a.txt': 'y\n'}, on=1)
        self.make_train().tick()
        self.assertEqual((self.github.pull(2).base_ref, self.github.pull(2).head_sha), ('pr1', head))
        self.assertEqual(self.cars(), [])

    def test_replay_that_conflicts_still_asks_for_a_rebase(self):
        self.open_pull(1, {'a.txt': 'one\nTWO\nthree\n'})
        self.open_pull(2, {'a.txt': 'one\nTWO and a half\nthree\n'}, on=1)
        self.make_train().tick()
        self.finish_run('success')
        tick = self.make_train()
        # main changes the very line after the parent lands and before the child is replayed
        land = tick.land

        def land_then_move(cars, run):
            land(cars, run)
            self.advance_main('a.txt', 'one\nsomething else\nthree\n')
        tick.land = land_then_move
        tick.tick()
        self.assertIn(train.REBASE_LABEL, self.github.labels[2])
        self.assertEqual(self.github.signed, [])

    def test_replay_github_refuses_asks_for_a_rebase(self):
        self.github.refuse_push.add('pr2')
        child = self.land_parent_of_a_stack()
        self.assertEqual(self.github.pull(2).head_sha, child)
        self.assertIn(train.REBASE_LABEL, self.github.labels[2])

    def test_pull_of_a_stranger_is_never_replayed(self):
        self.open_pull(1, {'a.txt': 'one\nTWO\nthree\n'})
        child = self.open_pull(2, {'a.txt': 'one\nTWO and a half\nthree\n'}, on=1, author=STRANGER)
        self.github.pulls[2] = self.github.pulls[2]._replace(base_ref='main')
        self.make_train().tick()
        self.finish_run('success')
        self.make_train().tick()
        self.assertEqual(self.github.pull(2).head_sha, child)
        self.assertEqual(self.github.signed, [])

    def test_draft_on_a_landed_parent_is_retargeted_but_not_replayed(self):
        self.open_pull(1, {'a.txt': 'one\nTWO\nthree\n'})
        child = self.open_pull(2, {'a.txt': 'one\nTWO and a half\nthree\n'}, on=1)
        self.github.pulls[2] = self.github.pulls[2]._replace(draft=True)
        self.make_train().tick()
        self.finish_run('success')
        self.make_train().tick()
        self.assertEqual((self.github.pull(2).base_ref, self.github.pull(2).head_sha), ('main', child))

    # -- documents ----------------------------------------------------------------------------

    ROW = '| Kotlin | reads classes, reads lambdas, reads generics, and refuses all of the rest |\n'

    def table(self, **clauses):
        row = self.ROW
        for word, clause in clauses.items():
            assert row.count(word) == 1
            row = row.replace(word, clause)
        return '# Status\n\n| Language | Notes |\n|---|---|\n' + row

    def main_with_a_table(self):
        self.advance_main('README.md', self.table())

    def land_the_train(self):
        self.finish_run('success')
        self.make_train().tick()

    def test_pulls_that_change_other_words_of_one_table_row_ride_together_and_land(self):
        self.main_with_a_table()
        self.open_pull(1, {'README.md': self.table(classes='classes (#1)'), 'one.txt': '1\n'})
        self.open_pull(2, {'README.md': self.table(generics='generics (#2)'), 'two.txt': '2\n'})
        self.make_train().tick()
        self.assertEqual(self.cars(), [1, 2])
        tested = self.github.tree_of(self.github.branch_sha(train.TRAIN_BRANCH))
        self.land_the_train()
        self.assertEqual([m[0] for m in self.github.merged], [1, 2])
        self.assertEqual(self.github.tree_of(self.github.branch_sha('main')), tested)
        self.assertEqual(git(self.origin, 'show', 'main:README.md') + '\n',
                         self.table(classes='classes (#1)', generics='generics (#2)'))
        self.assertNotIn(('ci.yml', 'main'), self.github.dispatched)

    def test_pull_that_conflicts_with_main_in_a_table_row_only_boards_and_loses_the_rebase_label(self):
        self.main_with_a_table()
        self.open_pull(1, {'README.md': self.table(generics='generics (#1)')})
        self.github.labels[1] = {train.REBASE_LABEL}
        self.advance_main('README.md', self.table(classes='classes (#9)'))
        self.make_train().tick()
        self.assertEqual(self.cars(), [1])
        self.assertNotIn(train.REBASE_LABEL, self.github.labels[1])

    def test_the_merge_commit_of_a_document_landing_keeps_the_head_and_gets_the_required_status(self):
        self.main_with_a_table()
        head = self.open_pull(1, {'README.md': self.table(generics='generics (#1)')})
        self.advance_main('README.md', self.table(classes='classes (#9)'))
        main = self.github.branch_sha('main')
        self.make_train().tick()
        self.land_the_train()
        advanced = self.github.landed[0][2]
        self.assertEqual(git(self.origin, 'rev-list', '--parents', '-1', advanced).split()[1:], [head, main])
        self.assertEqual(self.github.statuses[advanced][-1], 'success')
        self.assertEqual(len(self.github.signed), 1)

    def test_same_words_changed_differently_stay_a_conflict(self):
        self.main_with_a_table()
        self.open_pull(1, {'README.md': self.table(generics='generic classes')})
        self.advance_main('README.md', self.table(generics='generic functions'))
        self.make_train().tick()
        self.assertEqual(self.cars(), [])
        self.assertIn(train.REBASE_LABEL, self.github.labels[1])

    def test_clauses_added_at_one_place_stay_a_conflict(self):
        self.main_with_a_table()
        self.open_pull(1, {'README.md': self.table(lambdas='lambdas, reads (#1)')})
        self.open_pull(2, {'README.md': self.table(lambdas='lambdas, reads (#2)')})
        self.make_train().tick()
        self.assertEqual(self.cars(), [1])
        self.assertNotIn(train.REBASE_LABEL, self.github.labels.get(2, set()))

    def test_a_conflict_in_code_beside_the_document_stays_a_conflict(self):
        self.main_with_a_table()
        self.open_pull(1, {'README.md': self.table(generics='generics (#1)'), 'b.txt': 'mine\n'})
        self.advance_main('README.md', self.table(classes='classes (#9)'))
        self.advance_main('b.txt', 'theirs\n')
        self.make_train().tick()
        self.assertEqual(self.cars(), [])
        self.assertIn(train.REBASE_LABEL, self.github.labels[1])

    def test_a_document_one_side_deleted_stays_a_conflict(self):
        self.main_with_a_table()
        self.open_pull(1, {'README.md': self.table(generics='generics (#1)')})
        git(self.author, 'fetch', '-q', 'origin')
        git(self.author, 'checkout', '-q', '--detach', 'origin/main')
        git(self.author, 'rm', '-q', 'README.md')
        git(self.author, 'commit', '-q', '-m', 'gone')
        git(self.author, 'push', '-q', 'origin', 'HEAD:main')
        self.make_train().tick()
        self.assertEqual(self.cars(), [])
        self.assertIn(train.REBASE_LABEL, self.github.labels[1])

    def test_a_fork_is_not_merged_by_word_because_its_branch_cannot_be_written(self):
        self.main_with_a_table()
        head = self.open_pull(1, {'README.md': self.table(generics='generics (#1)')}, author=STRANGER)
        self.github.pushed_at[head] = '2026-12-06T10:00:00Z'
        self.github.merge_comments[1] = ['2026-12-06T10:05:00Z']
        self.advance_main('README.md', self.table(classes='classes (#9)'))
        self.make_train().tick()
        self.assertEqual(self.cars(), [])
        self.assertIn(train.REBASE_LABEL, self.github.labels[1])

    def test_a_branch_github_does_not_let_the_train_write_is_rejected_not_retried_for_ever(self):
        self.main_with_a_table()
        head = self.open_pull(1, {'README.md': self.table(generics='generics (#1)')})
        self.advance_main('README.md', self.table(classes='classes (#9)'))
        self.make_train().tick()
        self.github.refuse_push.add('pr1')
        self.land_the_train()
        self.assertEqual(self.github.merged, [])
        self.assertEqual(self.github.statuses[head][-1], 'failure')
        self.assertEqual(self.cars(), [])

    def test_a_push_while_the_document_lands_rides_the_next_train(self):
        self.main_with_a_table()
        head = self.open_pull(1, {'README.md': self.table(generics='generics (#1)')})
        self.advance_main('README.md', self.table(classes='classes (#9)'))
        self.make_train().tick()

        def push_first(name, sha):
            self.github.pulls[1] = self.github.pulls[1]._replace(head_sha='f' * 40)
            return False
        self.github.advance_branch = push_first
        self.land_the_train()
        self.assertEqual(self.github.merged, [])
        self.assertNotEqual(self.github.statuses[head][-1], 'failure')
        self.assertEqual(self.github.comments, [])

    def test_a_change_of_main_between_the_check_and_the_landing_is_never_reverted(self):
        self.main_with_a_table()
        self.open_pull(1, {'README.md': self.table(generics='generics (#1)')})
        self.advance_main('README.md', self.table(classes='classes (#9)'))
        self.make_train().tick()
        self.finish_run('success')
        tick = self.make_train()
        land = tick.land

        def move_then_land(cars, run):
            self.advance_main('by-hand.txt', 'keep me\n')
            land(cars, run)
        tick.land = move_then_land
        tick.tick()
        self.assertEqual(git(self.origin, 'show', 'main:by-hand.txt'), 'keep me')
        self.assertEqual(self.github.merged, [])

    # -- /merge ---------------------------------------------------------------------------------

    def test_owner_merge_command_approves_runs_requeues_and_acknowledges(self):
        head = self.open_pull(5, {'f.txt': 'stranger\n'}, author=STRANGER)
        self.github.set_status(head, 'failure', 'x')
        self.github.pending_approval[head] = [77]
        self.make_train().command(pull_number=5, comment_id=123, commenter_id=OWNER, body='/merge')
        self.assertEqual(self.github.approved_runs, [77])
        self.assertEqual(self.github.latest_status(head), 'pending')
        self.assertEqual(self.github.reactions, [(123, '+1')])

    def test_merge_command_from_anybody_else_is_ignored(self):
        head = self.open_pull(5, {'f.txt': 'stranger\n'}, author=STRANGER)
        self.github.pending_approval[head] = [77]
        self.make_train().command(pull_number=5, comment_id=123, commenter_id=STRANGER, body='/merge')
        self.assertEqual(self.github.approved_runs, [])
        self.assertEqual(self.github.reactions, [])


class WakeTest(unittest.TestCase):
    """The `wake` job: waits for dispatched gate/full runs, then dispatches the caller's train."""

    class Fake:
        def __init__(self, in_flight, done_after, self_waking=(), finished=(), unreachable=()):
            self.in_flight, self.done_after, self.polls, self.dispatched = in_flight, done_after, 0, []
            self.self_waking, self.finished, self.unreachable = set(self_waking), dict(finished), set(unreachable)

        def wakes_train(self, workflow):
            return workflow in self.self_waking

        def dispatched_in_flight(self, workflow):
            return list(self.in_flight.get(workflow, ()))

        def dispatched_finished_since(self, workflow, moment):
            return [run for run, at in self.finished.get(workflow, ()) if at >= moment]

        def run_done(self, run_id):
            self.polls += 1
            if self.polls in self.unreachable:
                raise RuntimeError('GET actions/runs/11: dial tcp 192.0.2.1:443: i/o timeout')
            return self.polls >= self.done_after

        def dispatch(self, workflow, ref):
            self.dispatched.append((workflow, ref))

    def wake(self, fake, deadline=3000):
        clock = {'t': 0}
        def sleep(seconds):
            clock['t'] += seconds
        return train.wake(fake, ('smoke.yml', 'ci.yml', ''), 'train.yml', 'main', since='2026-01-01T00:10:00Z',
                          sleep=sleep, now=lambda: clock['t'], deadline=deadline), clock['t']

    def test_nothing_in_flight_ends_at_once_without_a_dispatch(self):
        fake = self.Fake({}, 1)
        self.assertEqual(self.wake(fake), (False, 0))
        self.assertEqual(fake.dispatched, [])

    def test_waits_for_a_dispatched_full_run_then_dispatches_the_train(self):
        fake = self.Fake({'ci.yml': [11]}, 3)
        woke, waited = self.wake(fake)
        self.assertTrue(woke)
        self.assertGreater(waited, 0)
        self.assertEqual(fake.dispatched, [('train.yml', 'main')])

    def test_waits_for_every_run_of_gate_and_full(self):
        fake = self.Fake({'smoke.yml': [5], 'ci.yml': [11]}, 4)
        self.assertTrue(self.wake(fake)[0])
        self.assertGreaterEqual(fake.polls, 4)
        self.assertEqual(fake.dispatched, [('train.yml', 'main')])

    def test_a_run_that_never_ends_still_wakes_the_train_at_the_deadline(self):
        fake = self.Fake({'ci.yml': [11]}, 10 ** 9)
        woke, waited = self.wake(fake, deadline=600)
        self.assertTrue(woke)
        self.assertGreaterEqual(waited, 600)
        self.assertEqual(fake.dispatched, [('train.yml', 'main')])

    def test_a_workflow_that_wakes_the_train_itself_holds_no_runner(self):
        fake = self.Fake({'ci.yml': [11]}, 3, self_waking={'ci.yml'})
        self.assertEqual(self.wake(fake), (False, 0))
        self.assertEqual(fake.dispatched, [])

    def test_a_run_that_finished_while_the_waiter_was_replaced_wakes_the_train_at_once(self):
        # The older waiter was cancelled a second before the run ended; the newer one saw nothing in flight.
        fake = self.Fake({}, 1, finished={'ci.yml': [(11, '2026-01-01T00:12:00Z')]})
        self.assertEqual(self.wake(fake), (True, 0))
        self.assertEqual(fake.dispatched, [('train.yml', 'main')])

    def test_a_run_that_finished_before_this_train_run_was_seen_by_its_tick(self):
        # Otherwise every train would dispatch the next one, for ever.
        fake = self.Fake({}, 1, finished={'ci.yml': [(11, '2026-01-01T00:09:59Z')]})
        self.assertEqual(self.wake(fake), (False, 0))
        self.assertEqual(fake.dispatched, [])

    def test_a_finished_run_does_not_wait_for_the_others(self):
        fake = self.Fake({'smoke.yml': [5]}, 3, finished={'ci.yml': [(11, '2026-01-01T00:12:00Z')]})
        self.assertEqual(self.wake(fake), (True, 0))

    def test_a_finished_run_of_a_workflow_that_wakes_the_train_itself_is_left_to_it(self):
        fake = self.Fake({}, 1, self_waking={'ci.yml'}, finished={'ci.yml': [(11, '2026-01-01T00:12:00Z')]})
        self.assertEqual(self.wake(fake), (False, 0))

    def test_a_poll_github_does_not_answer_does_not_end_the_wait(self):
        fake = self.Fake({'ci.yml': [11]}, 4, unreachable={1, 2})
        self.assertTrue(self.wake(fake)[0])
        self.assertEqual(fake.polls, 4)
        self.assertEqual(fake.dispatched, [('train.yml', 'main')])

    def test_the_caller_is_read_from_the_workflow_ref(self):
        self.assertEqual(train.caller_workflow('owner/project/.github/workflows/train.yml@refs/heads/main'),
                         'train.yml')
        self.assertEqual(train.caller_workflow(''), 'train.yml')


class GitHubAdapterTest(unittest.TestCase):
    """The production gateway, against a fake `gh` that answers from a route table."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name)
        fake = self.folder / 'gh'
        fake.write_text("""#!/usr/bin/env python3
import json, os, sys
from pathlib import Path
folder = Path(os.environ['FAKE_GH'])
arguments = sys.argv[1:]
with (folder / 'calls').open('a') as calls:
    print(json.dumps(arguments), file=calls)
routes = json.loads((folder / 'routes').read_text())
path = arguments[arguments.index('--method') + 2]
for prefix, answers in routes.items():
    if path.startswith(prefix):
        answer = answers.pop(0) if len(answers) > 1 else answers[0]
        (folder / 'routes').write_text(json.dumps(routes))
        if isinstance(answer, str):
            print('gh: ' + answer, file=sys.stderr); sys.exit(1)
        print(json.dumps(answer)); sys.exit(0)
print('gh: HTTP 404 ' + path, file=sys.stderr); sys.exit(1)
""")
        fake.chmod(0o755)
        self.saved = dict(os.environ)
        os.environ['FAKE_GH'] = str(self.folder)
        os.environ['PATH'] = f'{self.folder}{os.pathsep}{os.environ["PATH"]}'
        self.addCleanup(lambda: (os.environ.clear(), os.environ.update(self.saved)))
        repo = train.Repository(REPO_ID, 'owner/project', OWNER, 'main')
        self.github = train.GitHub(repo, 'smoke.yml')
        self.own = train.Pull(1, 't', '', OWNER, 'a' * 40, REPO_ID, 'main', False, (), 'topic')
        self.fork = self.own._replace(author_id=STRANGER, head_repo_id=FORK_ID)

    def routes(self, table):
        (self.folder / 'routes').write_text(json.dumps(table))
        (self.folder / 'calls').write_text('')

    def calls(self):
        return [json.loads(line) for line in (self.folder / 'calls').read_text().splitlines()]

    @staticmethod
    def run_of(event, conclusion, created, branch='topic', repo=REPO_ID, status='completed'):
        return {'event': event, 'status': status, 'conclusion': conclusion, 'created_at': created,
                'head_branch': branch, 'head_repository': {'id': repo}}

    def test_gate_ignores_a_skipped_run_and_takes_the_newest_real_one(self):
        # smoke.yml skips its job on the pull_request event of a branch of this repo: such a run says
        # nothing about the head, whichever is newest.
        self.routes({'repos/owner/project/actions/workflows/smoke.yml/runs': [{'workflow_runs': [
            self.run_of('push', 'success', '2026-01-01T00:00:00Z'),
            self.run_of('pull_request', 'skipped', '2026-01-01T00:01:00Z')]}]})
        self.assertTrue(self.github.gate_ok(self.own))

    def test_gate_ignores_a_run_waiting_for_approval(self):
        # A pull_request run for a head pushed by automation (Generate's refresh commit) waits for an
        # approval nobody gives; the dispatched smoke run on the same head is the one that answers.
        self.routes({'repos/owner/project/actions/workflows/smoke.yml/runs': [{'workflow_runs': [
            self.run_of('workflow_dispatch', 'success', '2026-01-01T00:00:00Z'),
            self.run_of('pull_request', 'action_required', '2026-01-01T00:01:00Z')]}]})
        self.assertTrue(self.github.gate_ok(self.own))

    def test_gate_of_a_fork_waiting_for_approval_is_red(self):
        self.routes({'repos/owner/project/actions/workflows/smoke.yml/runs': [{'workflow_runs': [
            self.run_of('pull_request', 'action_required', '2026-01-01T00:01:00Z', repo=99)]}]})
        self.assertFalse(self.github.gate_ok(self.fork))

    def test_gate_is_red_when_the_newest_real_run_failed(self):
        self.routes({'repos/owner/project/actions/workflows/smoke.yml/runs': [{'workflow_runs': [
            self.run_of('push', 'success', '2026-01-01T00:00:00Z'),
            self.run_of('pull_request', 'failure', '2026-01-01T00:01:00Z')]}]})
        self.assertFalse(self.github.gate_ok(self.fork))

    def test_gate_waits_for_a_run_in_progress(self):
        self.routes({'repos/owner/project/actions/workflows/smoke.yml/runs': [{'workflow_runs': [
            self.run_of('push', 'success', '2026-01-01T00:00:00Z'),
            self.run_of('workflow_dispatch', None, '2026-01-01T00:05:00Z', status='in_progress')]}]})
        self.assertFalse(self.github.gate_ok(self.own))

    def test_gate_counts_a_pull_request_run_for_an_own_branch(self):
        # A repo whose ci.yml is its gate runs it on the pull_request event for its own branches too.
        self.routes({'repos/owner/project/actions/workflows/smoke.yml/runs': [{'workflow_runs': [
            self.run_of('pull_request', 'success', '2026-01-01T00:01:00Z')]}]})
        self.assertTrue(self.github.gate_ok(self.own))

    def test_in_flight_runs_are_the_dispatched_ones_not_yet_completed(self):
        self.routes({'repos/owner/project/actions/workflows/ci.yml/runs': [{'workflow_runs': [
            dict(self.run_of('workflow_dispatch', None, '2026-01-01T00:05:00Z', status='in_progress'), id=1),
            dict(self.run_of('workflow_dispatch', None, '2026-01-01T00:06:00Z', status='queued'), id=2),
            dict(self.run_of('workflow_dispatch', 'success', '2026-01-01T00:00:00Z'), id=3),
            dict(self.run_of('push', None, '2026-01-01T00:07:00Z', status='in_progress'), id=4)]}]})
        self.assertEqual(sorted(self.github.dispatched_in_flight('ci.yml')), [1, 2])
        self.assertIn('event=workflow_dispatch', self.calls()[0][3])

    def test_a_workflow_with_a_wake_train_job_wakes_the_train(self):
        import base64
        text = 'jobs:\n  wake-train:\n    steps:\n      - run: gh workflow run train.yml\n'
        self.routes({'repos/owner/project/contents/.github/workflows/ci.yml': [
            {'content': base64.b64encode(text.encode()).decode()}]})
        self.assertTrue(self.github.wakes_train('ci.yml'))
        self.routes({'repos/owner/project/contents/.github/workflows/ci.yml': [
            {'content': base64.b64encode(b'jobs:\n  check: {}\n').decode()}]})
        self.assertFalse(self.github.wakes_train('ci.yml'))

    def test_finished_runs_are_the_dispatched_ones_completed_since(self):
        self.routes({'repos/owner/project/actions/workflows/ci.yml/runs': [{'workflow_runs': [
            dict(self.run_of('workflow_dispatch', None, '2026-01-01T00:05:00Z', status='in_progress'), id=1,
                 updated_at='2026-01-01T00:20:00Z'),
            dict(self.run_of('workflow_dispatch', 'success', '2026-01-01T00:00:00Z'), id=2,
                 updated_at='2026-01-01T00:20:00Z'),
            dict(self.run_of('workflow_dispatch', 'success', '2026-01-01T00:00:00Z'), id=3,
                 updated_at='2026-01-01T00:09:00Z'),
            dict(self.run_of('push', 'success', '2026-01-01T00:07:00Z'), id=4,
                 updated_at='2026-01-01T00:20:00Z')]}]})
        self.assertEqual(self.github.dispatched_finished_since('ci.yml', '2026-01-01T00:10:00Z'), [2])

    def patient(self):
        waits = []
        saved = train.time.sleep
        train.time.sleep = waits.append
        self.addCleanup(lambda: setattr(train.time, 'sleep', saved))
        return waits

    def test_a_read_is_repeated_after_a_network_error_or_a_server_error(self):
        waits = self.patient()
        for error in ('dial tcp 192.0.2.1:443: i/o timeout', 'read: connection reset by peer', 'HTTP 502 Bad Gateway'):
            self.routes({'repos/owner/project/actions/runs/7': [error, {'status': 'completed'}]})
            self.assertTrue(self.github.run_done(7), error)
        self.assertEqual(len(waits), 3)

    def test_a_read_github_answers_with_a_refusal_is_not_repeated(self):
        waits = self.patient()
        self.routes({'repos/owner/project/actions/runs/7': ['HTTP 404 Not Found', {'status': 'completed'}]})
        with self.assertRaises(RuntimeError):
            self.github.run_done(7)
        self.assertEqual(waits, [])

    def test_a_write_is_repeated_only_when_it_never_left(self):
        waits = self.patient()
        path = 'repos/owner/project/actions/workflows/train.yml/dispatches'
        self.routes({path: ['dial tcp 192.0.2.1:443: i/o timeout', {}]})
        self.github.dispatch('train.yml', 'main')
        self.assertEqual(len(waits), 1)
        # GitHub may have carried this one out: a second merge or comment would be wrong
        self.routes({path: ['read: connection reset by peer', {}]})
        with self.assertRaises(RuntimeError):
            self.github.dispatch('train.yml', 'main')
        self.assertEqual(len(waits), 1)

    def test_an_outage_ends_in_the_error(self):
        waits = self.patient()
        self.routes({'repos/owner/project/actions/runs/7': ['dial tcp 192.0.2.1:443: i/o timeout'] * 20})
        with self.assertRaises(RuntimeError):
            self.github.run_done(7)
        self.assertEqual(waits, list(train.RETRY_DELAYS))

    def test_a_run_is_done_once_completed(self):
        self.routes({'repos/owner/project/actions/runs/7': [{'status': 'in_progress'}, {'status': 'completed'}]})
        self.assertFalse(self.github.run_done(7))
        self.assertTrue(self.github.run_done(7))

    def test_gate_without_any_run_is_red(self):
        self.routes({'repos/owner/project/actions/workflows/smoke.yml/runs': [{'workflow_runs': [
            self.run_of('pull_request', 'skipped', '2026-01-01T00:01:00Z')]}]})
        self.assertFalse(self.github.gate_ok(self.own))

    def test_push_time_comes_only_from_runs_of_this_pull_requests_branch(self):
        self.routes({'repos/owner/project/actions/runs': [{'workflow_runs': [
            self.run_of('pull_request', 'success', '2026-01-01T00:00:00Z', repo=FORK_ID),
            self.run_of('pull_request', 'success', '2026-01-01T09:00:00Z', branch='other', repo=FORK_ID),
            self.run_of('pull_request', 'success', '2026-01-01T09:00:00Z', repo=REPO_ID)]}]})
        self.assertEqual(self.github.head_pushed_at(self.fork), '2026-01-01T00:00:00Z')

    def test_merge_retries_while_github_recomputes_mergeability(self):
        train.time.sleep, saved = (lambda seconds: None), train.time.sleep
        self.addCleanup(lambda: setattr(train.time, 'sleep', saved))
        self.routes({'repos/owner/project/pulls/1/merge': ['HTTP 405 Base branch was modified',
                                                           {'merged': True, 'sha': 'b' * 40}]})
        self.assertEqual(self.github.merge(1, 'a' * 40, 'title (#1)', 'body'), 'b' * 40)
        self.assertEqual(len(self.calls()), 2)

    def test_latest_train_status_wins(self):
        self.routes({'repos/owner/project/commits/': [[
            {'context': 'other', 'state': 'failure'}, {'context': 'train/full', 'state': 'pending'},
            {'context': 'train/full', 'state': 'failure'}]]})
        self.assertEqual(self.github.latest_status('a' * 40), 'pending')


class PureTest(unittest.TestCase):
    def test_merge_command_is_recognised_on_its_first_line_only(self):
        self.assertTrue(train.is_merge_command('/merge'))
        self.assertTrue(train.is_merge_command('  /merge  \nthanks'))
        self.assertFalse(train.is_merge_command('please /merge'))
        self.assertFalse(train.is_merge_command('/merged'))

    def merged(self, base, ours, theirs):
        with tempfile.TemporaryDirectory() as directory:
            return train.Git(directory).merge_words(ours, base, theirs)

    def test_words_merge_when_enough_unchanged_ones_lie_between(self):
        self.assertEqual(self.merged('a b c d e f\n', 'A b c d e f\n', 'a b c d e F\n'), 'A b c d e F\n')
        self.assertEqual(self.merged('a b c d e\n', 'a b c d e x\n', 'y a b c d e\n'), 'y a b c d e x\n')
        self.assertEqual(self.merged('a b c d\r\n', 'A b c d\r\n', 'a b c d\r\n'), 'A b c d\r\n')

    def test_words_changed_alike_on_both_sides_are_taken_once(self):
        self.assertEqual(self.merged('a b c d e\n', 'a X c d e\n', 'a X c d e\n'), 'a X c d e\n')

    def test_words_changed_too_close_together_are_a_conflict(self):
        self.assertIsNone(self.merged('a b c d\n', 'A b c d\n', 'a b C d\n'))
        self.assertIsNone(self.merged('a b c\n', 'a b x c\n', 'a b y c\n'))

    def test_car_trailer_round_trips(self):
        message = train.car_message(train.Pull(3, '+ x', '', 1, 'a' * 40, 1, 'main', False, ()), 'b' * 40)
        self.assertEqual(train.parse_car(message), (3, 'a' * 40, 'b' * 40))
        self.assertFalse(train.merged_by_word(message))
        message = train.car_message(train.Pull(3, '+ x', '', 1, 'a' * 40, 1, 'main', False, ()), 'b' * 40, True)
        self.assertEqual(train.parse_car(message), (3, 'a' * 40, 'b' * 40))
        self.assertTrue(train.merged_by_word(message))


if __name__ == '__main__':
    unittest.main()
