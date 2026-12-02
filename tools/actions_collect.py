"""One-shot GitHub collection into the private urp schema, followed by a DB report."""
import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path

import psycopg

from backend.worker import activities, backfill
from backend.worker.github import GitHubApp, GitHubError
from tools.monthly_report import EXCLUDED_REPOSITORIES, monthly_counts

START = datetime(2026, 9, 30, 15, tzinfo=timezone.utc)


class RetryingGitHubApp(GitHubApp):
    def _request(self, method, path, token):
        for attempt in range(4):
            try:
                return super()._request(method, path, token)
            except GitHubError as error:
                if error.status not in (None, 403, 429, 500, 502, 503, 504) or attempt == 3:
                    print(f'GitHub request failed: {path.split("?")[0]} status={error.status}', flush=True)
                    raise
                time.sleep(2 ** attempt)


def fetch_snapshot(github):
    print('Reading app installations', flush=True)
    installations = list(github.installations())
    print(f'Found {len(installations)} installations', flush=True)
    snapshot = []
    for item in installations:
        repos = []
        if not item.get('suspended_at') and item['repository_selection'] == 'selected':
            for repo in github.repositories(item['id']):
                if repo['full_name'].casefold() in EXCLUDED_REPOSITORIES:
                    print(f"Skipping test repository {repo['full_name']}", flush=True)
                    repos.append((repo, None))
                    continue
                print(f"Reading {repo['full_name']}", flush=True)
                notes = {}
                fetched = backfill.fetch(github, item['id'], repo['full_name'], START, notes)
                if notes.get('truncated'):
                    raise RuntimeError('Collection limit reached; previous snapshot retained')
                rows = [row for row in fetched if row[6] >= START]
                print(f"Fetched {len(rows)} activities from {repo['full_name']}", flush=True)
                repos.append((repo, rows))
        snapshot.append((item, repos))
    return installations, snapshot


def collect(conn, github, fetched=None):
    # Finish remote reads before opening a transaction: the pooler closes idle sessions.
    installations, snapshot = fetched if fetched is not None else fetch_snapshot(github)
    # Serialize database writes. A failed fetch leaves the previous snapshot intact.
    with conn.transaction():
        conn.execute("SET LOCAL search_path TO urp")
        conn.execute("SELECT pg_advisory_xact_lock(732014513109)")
        seen_repos = []
        for item, repos in snapshot:
            account = item['account']
            status = 'SUSPENDED' if item.get('suspended_at') else 'ACTIVE'
            conn.execute("""
                INSERT INTO installations(installation_id, account_login, account_id,
                    account_type, repo_selection, status, installed_at)
                VALUES (%s,%s,%s,%s,%s,%s,%s)
                ON CONFLICT (installation_id) DO UPDATE SET
                    account_login=EXCLUDED.account_login, repo_selection=EXCLUDED.repo_selection,
                    status=EXCLUDED.status, removed_at=NULL""",
                (item['id'], account['login'], account['id'], account['type'],
                 item['repository_selection'], status, item['created_at']))
            for repo, rows in repos:
                seen_repos.append(repo['id'])
                conn.execute("""
                    INSERT INTO repos(repo_id, installation_id, full_name, is_private, status)
                    VALUES (%s,%s,%s,%s,'LINKED')
                    ON CONFLICT (repo_id) DO UPDATE SET
                        installation_id=EXCLUDED.installation_id, full_name=EXCLUDED.full_name,
                        is_private=EXCLUDED.is_private, status='LINKED'""",
                    (repo['id'], item['id'], repo['full_name'], repo['private']))
                if rows is not None:
                    activities.upsert(conn, repo['id'], rows, reopened=True)
                    conn.execute("UPDATE repos SET last_synced_at=now() WHERE repo_id=%s", (repo['id'],))
        conn.execute("""UPDATE installations SET status='REMOVED', removed_at=now()
                        WHERE installation_id <> ALL(%s) AND status <> 'REMOVED'""",
                     ([item['id'] for item in installations],))
        conn.execute("UPDATE repos SET status='UNLINKED' WHERE repo_id <> ALL(%s)", (seen_repos,))
        repos = conn.execute("""SELECT repo_id,full_name FROM repos WHERE status='LINKED'
                                ORDER BY full_name""").fetchall()
        report = {'version': 1, 'generated_at': datetime.now(timezone.utc).isoformat(), 'repositories': []}
        for rid, name in repos:
            if name.casefold() in EXCLUDED_REPOSITORIES:
                continue
            rows = conn.execute("""SELECT kind,ref,actor_github_id,actor_login,title,state,
                                   occurred_at,url,merged_at,parent_ref FROM activities
                                   WHERE repo_id=%s AND occurred_at >= %s""", (rid, START)).fetchall()
            report['repositories'].append({'name': name, 'truncated': False, 'months': monthly_counts(rows)})
        return report


def main():
    key = os.environ['GITHUB_APP_PRIVATE_KEY']
    github = RetryingGitHubApp(os.environ['GITHUB_APP_ID'], key)
    fetched = fetch_snapshot(github)
    with psycopg.connect(os.environ['DATABASE_URL'], autocommit=True, connect_timeout=30,
                        prepare_threshold=None) as conn:
        report = collect(conn, github, fetched)
    output = Path(os.environ.get('REPORT_OUTPUT', 'report/monthly.json'))
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, ensure_ascii=False), encoding='utf-8')
    print(f"Stored and exported {len(report['repositories'])} repositories.")


if __name__ == '__main__':
    main()
