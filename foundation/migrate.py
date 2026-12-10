"""Forward-only migrations for the isolated PostgreSQL foundation."""
from hashlib import sha256
from pathlib import Path

from psycopg.rows import tuple_row

MIGRATIONS = Path(__file__).with_name("migrations")


def apply(connection, directory=MIGRATIONS):
    """Run against a solely owned schema using the migration role; no auto-migration."""
    with connection.transaction():
        connection.execute("SET LOCAL lock_timeout = '5s'")
        connection.execute("SET LOCAL statement_timeout = '30s'")
        connection.execute("SELECT pg_advisory_xact_lock(hashtextextended(current_schema(), 20304))")
        connection.execute("""CREATE TABLE IF NOT EXISTS schema_migrations (
            name text PRIMARY KEY, sha256 text NOT NULL, applied_at timestamptz NOT NULL DEFAULT now()
        )""")
        with connection.cursor(row_factory=tuple_row) as cursor:
            applied = dict(cursor.execute("SELECT name, sha256 FROM schema_migrations").fetchall())
        paths = sorted(directory.glob("[0-9][0-9][0-9]_*.sql"))
        if set(applied) - {path.name for path in paths}:
            raise RuntimeError("Unknown previously applied migration")
        for path in paths:
            contents = path.read_bytes()
            digest = sha256(contents).hexdigest()
            if path.name in applied:
                if applied[path.name] != digest:
                    raise RuntimeError(f"Applied migration was edited: {path.name}")
                continue
            if any(name > path.name for name in applied):
                raise RuntimeError(f"Out-of-order migration: {path.name}")
            connection.execute(contents.decode("utf-8"), prepare=False)
            connection.execute("INSERT INTO schema_migrations (name, sha256) VALUES (%s,%s)",
                               (path.name, digest))
