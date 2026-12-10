"""PostgreSQL service for supplier purchase requests, not stock issue or payments."""
from dataclasses import dataclass
from hashlib import sha256
import json
from uuid import UUID, uuid4

from psycopg.pq import TransactionStatus
from psycopg.rows import dict_row

MAX_VND = 9_007_199_254_740_991


class MaterialError(ValueError):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


@dataclass(frozen=True)
class Scope:
    workspace: UUID
    project: UUID
    actor: UUID  # Must come from a trusted authenticated session, not request JSON.


def _short(value, maximum):
    if not isinstance(value, str) or not (1 <= len(value.strip()) <= maximum) or "\x00" in value:
        raise MaterialError(400, "Invalid text")
    try:
        value.encode("utf-8")
    except UnicodeEncodeError as error:
        raise MaterialError(400, "Invalid text") from error
    return value.strip()


def _membership(cur, scope):
    # The owner-defined helper holds the same row lock without runtime membership UPDATE.
    row = cur.execute("SELECT material_lock_membership(%s,%s,%s) AS role",
                      (scope.workspace, scope.project, scope.actor)).fetchone()
    if row is None or row["role"] is None:
        raise MaterialError(404, "Project not found")
    return row["role"]


def _session(cur, scope, token_hash):
    # Revalidate the already-authenticated token inside the write txn and
    # hold its row lock before any project/record lock: a logout or rotation
    # committing while the writer waits for those locks must deny with 401
    # instead of writing under an invalid token. FOR SHARE OF s locks only the
    # session row and needs no UPDATE grant on credentials (runtime is
    # SELECT-only there); it still conflicts with the concurrent
    # DELETE/UPDATE that invalidates the session. Wall-clock expiry needs no
    # concurrent write, so callers recheck with a fresh clock_timestamp()
    # after blocking locks while still holding this share lock.
    if token_hash is None:
        raise MaterialError(401, "Session required")
    row = cur.execute("""SELECT s.account_id, c.enabled FROM sandbox_sessions s
        JOIN sandbox_credentials c USING (account_id)
        WHERE s.token_hash=%s AND s.expires_at > clock_timestamp() FOR SHARE OF s""",
                      (token_hash,)).fetchone()
    if row is None or not row["enabled"] or row["account_id"] != scope.actor:
        raise MaterialError(401, "Session required")


def _apply(cur, scope, key, action, request, version, title, justification, estimate, reason,
           session_hash=None):
    role = _membership(cur, scope)
    project = (scope.workspace, scope.project)
    if action == "submit":
        if request is not None or version is not None:
            raise MaterialError(400, "Submit has no request or version")
        request_id = uuid4()
        next_version = 1
    else:
        if not isinstance(request, UUID) or type(version) is not int or not 1 <= version < 2**31 - 1:
            raise MaterialError(400, "Request and positive version required")
        request_id = request
        # Use one aggregate lock for all commands attached to an existing request.
        row = cur.execute("""SELECT author_id, state, version, revision FROM material_requests
            WHERE workspace_id=%s AND project_id=%s AND id=%s FOR UPDATE""",
                          (*project, request_id)).fetchone()
        if not row or (row["author_id"] != scope.actor and role != "manager"):
            raise MaterialError(404, "Request not found")
        is_author = row["author_id"] == scope.actor
        if (action == "resubmit" and not is_author) or (
                action in {"approve", "return"} and (role != "manager" or is_author)):
            raise MaterialError(403, "Action not permitted")
        next_version = version + 1

    if session_hash is not None:
        # FOR SHARE serializes logout/rotation but not wall-clock expiry during
        # the membership/record waits above. Recheck with a fresh
        # clock_timestamp() while retaining the session share lock, before any
        # receipt reservation or business/history write.
        _session(cur, scope, session_hash)

    fingerprint = sha256(json.dumps([action, str(request) if request else None, version,
                                     title, justification, estimate, reason],
                                    ensure_ascii=False, separators=(",", ":")).encode()).digest()
    reserved = cur.execute("""INSERT INTO material_commands
        (workspace_id, project_id, actor_id, key, fingerprint, request_id, version)
        VALUES (%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING RETURNING key""",
                           (*project, scope.actor, key, fingerprint, request_id, next_version)).fetchone()
    if session_hash is not None:
        # The receipt reservation above can block on an uncommitted same-key
        # row: a competing commit landing after this session expired must not
        # return the saved receipt, and a competing rollback must not let this
        # transaction reserve and write under an expired session. Recheck with
        # a fresh clock_timestamp() before any replay or business/history
        # write; a 401 rolls the reservation back with the transaction.
        _session(cur, scope, session_hash)
    if not reserved:
        # Separate statement ensures the committed winning row is visible in READ COMMITTED.
        replay = cur.execute("""SELECT c.fingerprint, e.request_id AS id, e.version, e.revision, e.state
            FROM material_commands c JOIN material_events e
            ON (e.workspace_id,e.project_id,e.request_id,e.version) =
               (c.workspace_id,c.project_id,c.request_id,c.version)
            WHERE c.workspace_id=%s AND c.project_id=%s AND c.actor_id=%s AND c.key=%s""",
                             (*project, scope.actor, key)).fetchone()
        if replay is None or replay.pop("fingerprint") != fingerprint:
            raise MaterialError(409, "Command key already used for different input")
        return replay

    if action == "submit":
        revision, state, previous = 1, "submitted", None
        cur.execute("""INSERT INTO material_requests (workspace_id, project_id, id, author_id,
            state, version, revision) VALUES (%s,%s,%s,%s,%s,%s,%s)""",
                    (*project, request_id, scope.actor, state, next_version, revision))
    else:
        previous = row["state"]
        if row["version"] != version:
            raise MaterialError(409, "Request changed; reload before retry")
        expected = "returned" if action == "resubmit" else "submitted"
        if previous != expected:
            raise MaterialError(409, "Action does not match current state")
        revision = row["revision"] + (action == "resubmit")
        state = {"resubmit": "submitted", "approve": "approved", "return": "returned"}[action]
        cur.execute("""UPDATE material_requests SET state=%s, version=%s, revision=%s
            WHERE workspace_id=%s AND project_id=%s AND id=%s""",
                    (state, next_version, revision, *project, request_id))
    if action in {"submit", "resubmit"}:
        cur.execute("""INSERT INTO material_revisions (workspace_id,project_id,request_id,revision,
            title,justification,estimate_vnd) VALUES (%s,%s,%s,%s,%s,%s,%s)""",
                    (*project, request_id, revision, title, justification, estimate))
    return cur.execute("""INSERT INTO material_events (workspace_id,project_id,request_id,version,
        revision,actor_id,previous_state,state,policy_version,reason) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,1,%s)
        RETURNING request_id AS id, version, revision, state""",
                       (*project, request_id, next_version, revision, scope.actor, previous, state, reason)).fetchone()


def command(connection, scope, *, key, action, request=None, version=None, title=None,
            justification=None, estimate=None, reason=None, session_hash=None):
    if not isinstance(key, UUID) or action not in ("submit", "resubmit", "approve", "return"):
        raise MaterialError(400, "Command key or action invalid")
    if action in {"submit", "resubmit"}:
        title, justification = _short(title, 120), _short(justification, 1000)
        if type(estimate) is not int or not 1 <= estimate <= MAX_VND or reason is not None:
            raise MaterialError(400, "Invalid purchase estimate or input")
    else:
        reason = _short(reason, 1000)
        if any(value is not None for value in (title, justification, estimate)):
            raise MaterialError(400, "Decision cannot edit a revision")
    if not connection.autocommit or connection.info.transaction_status != TransactionStatus.IDLE:
        raise RuntimeError("Use an idle autocommit connection")
    with connection.transaction(), connection.cursor(row_factory=dict_row) as cur:
        cur.execute("SET TRANSACTION ISOLATION LEVEL READ COMMITTED")
        cur.execute("SET LOCAL lock_timeout = '2s'")
        cur.execute("SET LOCAL statement_timeout = '5s'")
        if session_hash is not None:
            _session(cur, scope, session_hash)
        return _apply(cur, scope, key, action, request, version, title, justification, estimate, reason,
                      session_hash)


def list_requests(connection, scope, *, limit=50, after=None, actionable=False, session_hash=None):
    """Stable ID-ordered keyset; the anchor is a position, not an authorization grant."""
    if type(limit) is not int or not 1 <= limit <= 100 or (after is not None and not isinstance(after, UUID)):
        raise MaterialError(400, "Invalid page")
    if not connection.autocommit or connection.info.transaction_status != TransactionStatus.IDLE:
        raise RuntimeError("Use an idle autocommit connection")
    with connection.transaction(), connection.cursor(row_factory=dict_row) as cur:
        cur.execute("SET TRANSACTION ISOLATION LEVEL READ COMMITTED")
        cur.execute("SET LOCAL lock_timeout = '2s'")
        cur.execute("SET LOCAL statement_timeout = '5s'")
        if session_hash is not None:
            _session(cur, scope, session_hash)
        role = _membership(cur, scope)
        if session_hash is not None:
            # FOR SHARE serializes logout/rotation but not wall-clock expiry
            # during the membership wait above. Recheck with a fresh
            # clock_timestamp() while retaining the session share lock,
            # before any row return.
            _session(cur, scope, session_hash)
        cursor_sql = "" if after is None else " AND r.id > %s"
        params = (scope.workspace, scope.project, role, scope.actor)
        if actionable:
            cursor_sql = """ AND ((r.author_id=%s AND r.state='returned') OR
                            (%s='manager' AND r.author_id<>%s AND r.state='submitted'))""" + cursor_sql
            params += (scope.actor, role, scope.actor)
        if after is not None:
            params += (after,)
        rows = cur.execute("""SELECT r.id, r.state, r.revision, r.version, v.title, v.estimate_vnd
            FROM material_requests r JOIN material_revisions v
            ON (v.workspace_id,v.project_id,v.request_id,v.revision) =
               (r.workspace_id,r.project_id,r.id,r.revision)
            WHERE r.workspace_id=%s AND r.project_id=%s AND (%s='manager' OR r.author_id=%s)"""
                           + cursor_sql + " ORDER BY r.id LIMIT %s", (*params, limit + 1)).fetchall()
        return {"items": rows[:limit], "after": rows[limit-1]["id"] if len(rows) > limit else None}
