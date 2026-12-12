"""Disposable PostgreSQL roles; administrative credentials never run application commands."""
from contextlib import ExitStack, closing, contextmanager
from datetime import datetime
from hashlib import sha256
from http.client import HTTPConnection
import io
import json
import os
from secrets import token_urlsafe
from threading import Thread
from time import monotonic, sleep
from urllib.parse import urlsplit
from urllib.request import HTTPCookieProcessor
from uuid import uuid4

import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo
from psycopg.rows import dict_row

from foundation.material_requests import Scope
from foundation.migrate import apply, MIGRATIONS
from foundation.runtime_roles import configure_runtime, connect_migration, connect_runtime


class PostgresFixture:
    """One owner, runtime login and schema per test, with independently authenticated connections."""

    def __init__(self, testcase, *, create_schema=True):
        self.stack=ExitStack()
        testcase.addCleanup(self.stack.close)
        self.admin_dsn=os.environ.get("CRM_TEST_ADMIN_DSN")
        if not self.admin_dsn:
            raise RuntimeError("Set CRM_TEST_ADMIN_DSN to an administrator of a disposable PostgreSQL 17 database")
        self.admin=self.stack.enter_context(closing(psycopg.connect(
            self.admin_dsn,autocommit=True,connect_timeout=5,row_factory=dict_row)))
        admin=self.admin.execute("SELECT rolsuper FROM pg_roles WHERE rolname=current_user").fetchone()
        if not admin["rolsuper"]:
            raise RuntimeError("The disposable test bootstrap requires an administrator to create/drop isolated roles")
        suffix=uuid4().hex
        self.schema="crm_test_"+suffix
        self.owner_role="crm_test_owner_"+suffix
        self.runtime_role="crm_test_runtime_"+suffix
        self.roles=[]
        self.stack.callback(self._drop_roles)
        passwords={role:token_urlsafe(32) for role in (self.owner_role,self.runtime_role)}
        for role in (self.owner_role,self.runtime_role):
            self.admin.execute(sql.SQL("""CREATE ROLE {} LOGIN PASSWORD {} NOSUPERUSER NOCREATEDB
                NOCREATEROLE NOREPLICATION NOBYPASSRLS NOINHERIT""").format(
                    sql.Identifier(role),sql.Literal(passwords[role])))
            self.roles.append(role)
        database=self.admin.execute("SELECT current_database() AS name").fetchone()["name"]
        self.admin.execute(sql.SQL("GRANT CONNECT,CREATE ON DATABASE {} TO {}").format(
            sql.Identifier(database),sql.Identifier(self.owner_role)))
        self.admin.execute(sql.SQL("GRANT CONNECT ON DATABASE {} TO {}").format(
            sql.Identifier(database),sql.Identifier(self.runtime_role)))
        self.owner_dsn=make_conninfo(self.admin_dsn,user=self.owner_role,password=passwords[self.owner_role])
        self.runtime_dsn=make_conninfo(self.admin_dsn,user=self.runtime_role,password=passwords[self.runtime_role])
        self.owner=self.migration()
        if create_schema:
            self.owner.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(self.schema)))

    def _drop_roles(self):
        # Only names generated above are eligible; all application/listener connections close first.
        self.admin.execute(sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(sql.Identifier(self.schema)))
        for role in reversed(self.roles):
            self.admin.execute(sql.SQL("DROP OWNED BY {} CASCADE").format(sql.Identifier(role)))
            self.admin.execute(sql.SQL("DROP ROLE {}").format(sql.Identifier(role)))

    def migration(self):
        return self.stack.enter_context(closing(connect_migration(self.owner_dsn,self.schema)))

    def migrate(self, directory=MIGRATIONS):
        apply(self.owner,directory)

    def configure(self):
        configure_runtime(self.owner,self.schema,self.runtime_role)

    def runtime(self, *, row_factory=None):
        connection=self.stack.enter_context(closing(connect_runtime(self.runtime_dsn,self.schema)))
        if row_factory is not None:
            connection.row_factory=row_factory
        return connection

    @contextmanager
    def fixed_audit_default(self, table, column, instant):
        """Temporarily pin one server default for a serial, disposable test call."""
        allowed = {
            ("certification_certificates", "decided_at"),
            ("claim_decisions", "decided_at"),
            ("payables", "recognized_at"),
            ("payment_evidence", "verified_at"),
            ("payable_allocations", "allocated_at"),
        }
        if ((table, column) not in allowed
                or not self.schema.startswith("crm_test_")
                or self.owner.info.user != self.owner_role
                or not self.owner.autocommit):
            raise ValueError("Audit clock control is only for a disposable fixture owner")
        if instant is None:
            yield
            return
        when = datetime.fromisoformat(instant)
        if when.utcoffset() is None:
            raise ValueError("Fixture clock must have an explicit offset")
        field = sql.SQL("ALTER TABLE {}.{} ALTER COLUMN {} SET DEFAULT ").format(
            sql.Identifier(self.schema), sql.Identifier(table), sql.Identifier(column))
        self.owner.execute(field + sql.SQL("{}::timestamptz").format(
            sql.Literal(when.isoformat())))
        try:
            yield
        finally:
            self.owner.execute(field + sql.SQL("pg_catalog.clock_timestamp()"))


def wait_until_blocked(admin, blocker_pid, message="request never blocked on the held lock", count=1):
    """Poll PostgreSQL's real wait graph instead of guessing with a sleep."""
    deadline = monotonic() + 5
    while True:
        waiting = admin.execute(
            "SELECT pid FROM pg_stat_activity WHERE %s = ANY(pg_blocking_pids(pid))",
            (blocker_pid,)).fetchall()
        if len(waiting) >= count:
            return waiting
        if monotonic() > deadline:
            raise AssertionError(message)
        sleep(0.01)


def arm_expiry_for_lock_wait(admin, account):
    """Leave time to observe expiry and release the blocker before the 2 s lock timeout."""
    # The request holds a share lock on its session before it blocks. Set the
    # deadline up front and still require both the wait graph and database
    # clock checks before releasing the second lock.
    updated = admin.execute("""UPDATE sandbox_sessions
        SET expires_at=clock_timestamp()+make_interval(secs=>1)
        WHERE account_id=%s""", (account,))
    if updated.rowcount != 1:
        raise AssertionError("Expected one active fixture session")


def wait_until_expired(admin, account, message="session did not reach its expiry"):
    """Wait on the database clock, not a fixed sleep."""
    deadline = monotonic() + 5
    while True:
        row = admin.execute("SELECT clock_timestamp() > expires_at AS expired FROM sandbox_sessions"
                            " WHERE account_id=%s", (account,)).fetchone()
        if row is not None and row["expired"]:
            return
        if monotonic() > deadline:
            raise AssertionError(message)
        sleep(0.01)


@contextmanager
def session_token(fixture, account):
    """Create the account's only valid session and yield its raw cookie token."""
    token = token_urlsafe(32)
    fixture.owner.execute(
        "INSERT INTO sandbox_sessions VALUES (%s,%s,clock_timestamp()+make_interval(secs=>3600))"
        " ON CONFLICT (account_id) DO UPDATE SET token_hash=EXCLUDED.token_hash,"
        " expires_at=EXCLUDED.expires_at",
        (account, sha256(token.encode()).digest()))
    yield token


def app_body_read_post(app, path, payload, token, invalidate):
    """POST straight into the WSGI app and invalidate on the body read.

    Waitress buffers the whole request body before dispatching WSGI, so a TCP
    split-body request only proves invalidation during network buffering. This
    gate proves the application itself read the body (the documented
    body-before-identity ordering) before the independent invalidation commits.
    Returns (status, decoded JSON, gate_reached).
    """
    raw = json.dumps(payload).encode()
    inner = io.BytesIO(raw)
    armed = {"done": False}

    class InvalidatingReader:
        def read(self, size=-1):
            if not armed["done"]:
                armed["done"] = True
                invalidate()
            return inner.read(size)

    env = {
        "REQUEST_METHOD": "POST",
        "PATH_INFO": path,
        "QUERY_STRING": "",
        "HTTP_HOST": app.host,
        "HTTP_ORIGIN": app.origin,
        "CONTENT_TYPE": "application/json",
        "CONTENT_LENGTH": str(len(raw)),
        "HTTP_COOKIE": f"crm_sandbox={token}",
        "wsgi.input": InvalidatingReader(),
    }
    captured = {}

    def respond(status, headers):
        captured["status"] = status

    body = b"".join(app(env, respond))
    try:
        data = json.loads(body.decode())
    except ValueError:
        data = None
    return int(captured["status"].split()[0]), data, armed["done"]


@contextmanager
def held_membership(fixture, workspace, project, account):
    """Hold one membership row in an independent owner transaction.

    The caller releases the lock by committing its state change on the yielded
    connection; the context manager rolls back if the block exits early.
    """
    blocker = fixture.migration()
    blocker.execute("BEGIN")
    try:
        blocker.execute("""SELECT role FROM project_members
            WHERE workspace_id=%s AND project_id=%s AND account_id=%s FOR UPDATE""",
                        (workspace, project, account))
        yield blocker
    finally:
        try:
            blocker.execute("ROLLBACK")
        except Exception:
            pass


class SplitBodyPost:
    """A JSON POST whose body is sent in two writes.

    The application reads a feature POST body before identity(), so a session
    logout/rotation/expiry committed between the two writes is observed by the
    same identity/authorization path a slow network body would hit.
    """

    def __init__(self, base, path, payload, client, *, headers=None):
        parts = urlsplit(base)
        self.connection = HTTPConnection(parts.hostname, parts.port or 80, timeout=15)
        self.body = json.dumps(payload).encode()
        cookie = next((item.value for handler in client.handlers
                       if isinstance(handler, HTTPCookieProcessor)
                       for item in handler.cookiejar if item.name == "crm_sandbox"), None)
        self.connection.putrequest("POST", path)
        self.connection.putheader("Origin", base)
        self.connection.putheader("Content-Type", "application/json")
        self.connection.putheader("Content-Length", str(len(self.body)))
        if cookie:
            self.connection.putheader("Cookie", f"crm_sandbox={cookie}")
        for name, value in (headers or {}).items():
            self.connection.putheader(name, value)
        self.connection.endheaders()
        self.split = max(1, len(self.body) // 2)
        self.connection.send(self.body[:self.split])

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def finish(self):
        self.connection.send(self.body[self.split:])
        response = self.connection.getresponse()
        raw = response.read()
        try:
            return response.status, json.loads(raw)
        except ValueError:
            return response.status, None

    def close(self):
        self.connection.close()


def historical_material(owner):
    """Populate the documented001/002 format directly; no post003 service runs before migration003.

    Four historical commands preserve the canonical fingerprints, two submitted revisions,
    and their original receipts, including an earlier receipt whose aggregate is now approved.
    """
    workspace, project, author, manager, request=(uuid4() for _ in range(5))
    author_scope=Scope(workspace,project,author)
    manager_scope=Scope(workspace,project,manager)
    commands=[
        (author_scope,dict(action="submit",title="Bản gốc",justification="Căn cứ gốc",estimate=1000),
         dict(id=request,version=1,revision=1,state="submitted")),
        (manager_scope,dict(action="return",request=request,version=1,reason="Cần giải trình"),
         dict(id=request,version=2,revision=1,state="returned")),
        (author_scope,dict(action="resubmit",request=request,version=2,title="Bản bổ sung",
                           justification="Căn cứ bổ sung",estimate=1250),
         dict(id=request,version=3,revision=2,state="submitted")),
        (manager_scope,dict(action="approve",request=request,version=3,reason="Đã đối chiếu"),
         dict(id=request,version=4,revision=2,state="approved")),
    ]
    with owner.transaction():
        owner.execute("INSERT INTO workspaces (id) VALUES (%s)",(workspace,))
        owner.execute("INSERT INTO accounts (id) VALUES (%s),(%s)",(author,manager))
        owner.execute("INSERT INTO projects (workspace_id,id) VALUES (%s,%s)",(workspace,project))
        owner.execute("""INSERT INTO project_members VALUES (%s,%s,%s,'member'),(%s,%s,%s,'manager')""",
                      (workspace,project,author,workspace,project,manager))
        owner.execute("""INSERT INTO material_requests
            (workspace_id,project_id,id,author_id,state,version,revision)
            VALUES (%s,%s,%s,%s,'approved',4,2)""",(workspace,project,request,author))
        previous=None
        for scope, payload, receipt in commands:
            payload["key"]=uuid4()
            if payload["action"] in ("submit","resubmit"):
                owner.execute("""INSERT INTO material_revisions
                    (workspace_id,project_id,request_id,revision,title,justification,estimate_vnd)
                    VALUES (%s,%s,%s,%s,%s,%s,%s)""",
                              (workspace,project,request,receipt["revision"],payload["title"],
                               payload["justification"],payload["estimate"]))
            owner.execute("""INSERT INTO material_events
                (workspace_id,project_id,request_id,version,revision,actor_id,previous_state,state,policy_version,reason)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,1,%s)""",
                          (workspace,project,request,receipt["version"],receipt["revision"],scope.actor,
                           previous,receipt["state"],payload.get("reason")))
            fingerprint=sha256(json.dumps([
                payload["action"],str(payload["request"]) if payload.get("request") else None,
                payload.get("version"),payload.get("title"),payload.get("justification"),
                payload.get("estimate"),payload.get("reason")],ensure_ascii=False,separators=(",",":")).encode()).digest()
            owner.execute("""INSERT INTO material_commands
                (workspace_id,project_id,actor_id,key,fingerprint,request_id,version)
                VALUES (%s,%s,%s,%s,%s,%s,%s)""",
                          (workspace,project,scope.actor,payload["key"],fingerprint,request,receipt["version"]))
            previous=receipt["state"]
    return author_scope, manager_scope, commands


def historical_snapshot(owner, include_dossiers=False):
    """Compare the same explicit historical set before/after each upgrade.

    Material tables are always compared. Dossier tables are only compared in the
    populated-dossier (006->007) and recovery checks where dossiers are populated;
    001/002 baselines run before 006 exists, so they use the material-only set.
    technical_revisions uses explicit 006 columns (excluding 007 file_*), so a 006
    snapshot compares equal after the 007 upgrade; file bytes are verified via the
    authenticated download route, not the snapshot.
    """
    pairs = [
        ("material_requests", "id"), ("material_revisions", "request_id,revision"),
        ("material_events", "request_id,version"), ("material_commands", "request_id,version"),
    ]
    if include_dossiers:
        pairs += [
            ("technical_dossiers", "id"),
            ("technical_events", "dossier_id,version"),
        ]
        dossiers = {
            table: owner.execute(sql.SQL("SELECT * FROM {} ORDER BY {}").format(
                sql.Identifier(table), sql.SQL(order))).fetchall()
            for table, order in pairs if table.startswith("technical_") and table != "technical_revisions"
        }
        # Explicit 006 columns for cross-version (006->007) comparability.
        dossiers["technical_revisions"] = owner.execute(
            """SELECT workspace_id,project_id,dossier_id,revision,reference,scope,evidence,submitted_at
               FROM technical_revisions ORDER BY dossier_id,revision""").fetchall()
        material = {
            table: owner.execute(sql.SQL("SELECT * FROM {} ORDER BY {}").format(
                sql.Identifier(table), sql.SQL(order))).fetchall()
            for table, order in pairs if not table.startswith("technical_")
        }
        return {**material, **dossiers}
    return {
        table: owner.execute(sql.SQL("SELECT * FROM {} ORDER BY {}").format(
            sql.Identifier(table), sql.SQL(order))).fetchall()
        for table, order in pairs
    }
