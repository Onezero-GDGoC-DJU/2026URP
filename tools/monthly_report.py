"""Export a private, browser-local report using the worker's existing backfill rules."""

import argparse
import json
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import NamedTemporaryFile

from backend.worker import backfill
from backend.worker.github import GitHubApp


KST = timezone(timedelta(hours=9))
FIELDS = {'COMMIT': 'commits', 'PR': 'prs', 'ISSUE': 'issues', 'REVIEW': 'reviews'}
# A team member installed this personal repository only for a setup test.
EXCLUDED_REPOSITORIES = frozenset({'liu-sky/fastunnel'})


def monthly_counts(rows):
    counts = defaultdict(Counter)
    seen = set()
    for kind, ref, _, login, _, _, occurred_at, *_ in rows:
        if (kind, ref) in seen:
            continue
        seen.add((kind, ref))
        month = occurred_at.astimezone(KST).strftime('%Y-%m')
        counts[month, login.lower() if login else None][kind] += 1
    return [
        {'month': month, 'login': login, **{field: values[kind] for kind, field in FIELDS.items()}}
        for (month, login), values in sorted(counts.items(), key=lambda item: (item[0][0], item[0][1] or ''))
    ]


def collect(github):
    repos = []
    for app in github.installations():
        if app['repository_selection'] != 'selected' or app['suspended_at']:
            continue
        for repo in github.repositories(app['id']):
            if repo['full_name'].casefold() in EXCLUDED_REPOSITORIES:
                continue
            notes = {}
            rows = backfill.fetch(github, app['id'], repo['full_name'], None, notes)
            repos.append({'name': repo['full_name'], 'months': monthly_counts(rows),
                          'truncated': bool(notes.get('truncated'))})
    return {'version': 1, 'generated_at': datetime.now(timezone.utc).isoformat(),
            'repositories': sorted(repos, key=lambda repo: repo['name'].lower())}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--app-id', required=True, type=int)
    parser.add_argument('--key', required=True, type=Path)
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args()
    github = GitHubApp.from_file(args.app_id, args.key)
    if github is None:
        parser.error('GitHub App key could not be loaded')
    report = collect(github)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=args.output.parent, delete=False, mode='w', encoding='utf-8') as f:
        temp = Path(f.name)
        try:
            json.dump(report, f, ensure_ascii=False)
            f.close()
            temp.replace(args.output)
        finally:
            temp.unlink(missing_ok=True)
    print(f"Exported {len(report['repositories'])} repositories.")


if __name__ == '__main__':
    main()
