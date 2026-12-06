import json
import os
from pathlib import Path
import re
import subprocess


def github(*arguments):
    return subprocess.check_output(['gh', *arguments], text=True)


def main():
    if os.environ['GITHUB_EVENT_NAME'] != 'workflow_run':
        return

    event = json.loads(Path(os.environ['GITHUB_EVENT_PATH']).read_text())
    repository = event['repository']
    repo_name = repository['full_name']
    repo_id = repository['id']
    base = repository['default_branch']
    owner = repository['owner']
    completed = event['workflow_run']
    run = json.loads(github('api', f'repos/{repo_name}/actions/runs/{completed["id"]}'))

    # An earlier successful attempt can arrive after a rerun has begun.
    if (run['run_attempt'] != completed['run_attempt'] or
            (run['head_repository'] or {}).get('id') != repo_id or
            run['event'] != 'pull_request' or run['status'] != 'completed' or
            run['conclusion'] != 'success' or run['path'] != '.github/workflows/ci.yml'):
        return

    head, branch = run['head_sha'], run['head_branch']
    # Actions does not always populate workflow_run.pull_requests for an internal PR.
    pulls = json.loads(github('api', '--method', 'GET', f'repos/{repo_name}/pulls',
                              '-f', 'state=open', '-f', f'base={base}', '-f', f'head={owner["login"]}:{branch}'))
    eligible = [pr for pr in pulls if pr['state'] == 'open' and not pr['draft'] and
                pr['user']['id'] == owner['id'] and (pr['head']['repo'] or {}).get('id') == repo_id and
                pr['base']['repo']['id'] == repo_id and pr['head']['ref'] == branch and
                pr['head']['sha'] == head and pr['base']['ref'] == base]
    if len(eligible) != 1:
        return

    pr = eligible[0]
    number, title = pr['number'], pr['title']
    if not re.match(r'^[+*#!-]\s', title):
        title = f'* {title}'

    # The merge endpoint checks the head atomically and enforces the base branch rules.
    result = json.loads(github('api', '--method', 'PUT', f'repos/{repo_name}/pulls/{number}/merge',
                               '-f', f'sha={head}', '-f', 'merge_method=squash',
                               '-f', f'commit_title={title} (#{number})'))
    if not result['merged']:
        raise SystemExit(result.get('message', f'GitHub refused to merge #{number}'))
    print(f'Merged #{number} at {result["sha"]}', flush=True)

    # A merge made with GITHUB_TOKEN does not fire the push-triggered workflow.
    print(github('workflow', 'run', 'nightly.yml', '--repo', repo_name, '--ref', base), end='')


if __name__ == '__main__':
    main()
