import hashlib

import psycopg

from .config import MIGRATIONS


def connect(settings):
    return psycopg.connect(**settings.db, autocommit=True, connect_timeout=5,
                           options='-c statement_timeout=15000 -c lock_timeout=10000')


def migrate(conn, directory=MIGRATIONS):
    """Serialize startup and reject edits to an already-applied migration."""
    with conn.transaction():
        conn.execute('SELECT pg_advisory_xact_lock(%s)', (732014513108,))
        conn.execute('''CREATE TABLE IF NOT EXISTS worker_schema_migrations (
            version text PRIMARY KEY, checksum text NOT NULL,
            applied_at timestamptz NOT NULL DEFAULT now())''')
        applied = dict(conn.execute('SELECT version, checksum FROM worker_schema_migrations'))
        files = sorted(directory.glob('V[0-9]*__*.sql'),
                       key=lambda path: int(path.name.split('__')[0][1:]))
        if not files:
            raise RuntimeError('No worker migrations found')
        if set(applied) - {path.name for path in files}:
            raise RuntimeError('An applied migration is missing')
        for path in files:
            content = path.read_text(encoding='utf-8')
            checksum = hashlib.sha256(content.encode('utf-8')).hexdigest()
            if path.name in applied:
                if applied[path.name] != checksum:
                    raise RuntimeError('Applied migration checksum mismatch')
                continue
            conn.execute(content, prepare=False)
            conn.execute('INSERT INTO worker_schema_migrations(version, checksum) VALUES (%s, %s)',
                         (path.name, checksum))
