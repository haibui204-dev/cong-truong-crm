"""Scoped technical dossier review with immutable evidence and decisions."""
from datetime import date
from hashlib import sha256
import json
import logging
import re
from uuid import UUID, uuid4

from psycopg.pq import TransactionStatus
from psycopg.rows import dict_row

from . import project_files
from .material_requests import MaterialError, _membership, _session, _short
from .tasks import identifier


CATEGORIES = ("drawing", "inspection", "acceptance", "handover")
POLICY_VERSION = 1
HISTORY_PAGE_SIZE = 20
EVIDENCE_FIELDS = {"reference", "scope", "evidence"}
TARGET_FIELDS = {"dossier", "version"}
COMMAND_FIELDS = {
    "submit": EVIDENCE_FIELDS | {"title", "category", "due"},
    "resubmit": EVIDENCE_FIELDS | TARGET_FIELDS,
    "return": TARGET_FIELDS | {"reason"},
    "approve": TARGET_FIELDS | {"reason"},
}
TRANSITIONS = {"resubmit": ("returned", "submitted"), "return": ("submitted", "returned"),
               "approve": ("submitted", "approved")}
TEXT_LIMITS = {"title": 150, "reference": 48, "scope": 1500, "evidence": 1500, "reason": 1000}

logger = logging.getLogger(__name__)


def _idle(db):
    if not db.autocommit or db.info.transaction_status != TransactionStatus.IDLE:
        raise RuntimeError("Use an idle autocommit connection")


def _draft(record):
    if not isinstance(record, dict):
        raise MaterialError(400, "Invalid dossier command")
    action = record.get("action")
    if not isinstance(action, str) or action not in COMMAND_FIELDS:
        raise MaterialError(400, "Unknown dossier action")
    fields = COMMAND_FIELDS[action] | {"action", "key"}
    if "file" in record and action in ("submit", "resubmit"):
        fields.add("file")
    if set(record) != fields:
        raise MaterialError(400, "Unexpected dossier command fields")
    text = {name: _short(record[name], limit) for name, limit in TEXT_LIMITS.items() if name in record}
    draft = {**record, **text}
    if action in ("submit", "resubmit") and not re.fullmatch(r"MAU-[A-Z0-9_-]{2,44}", draft["reference"]):
        raise MaterialError(400, "Use a synthetic reference beginning MAU-")
    if action == "submit":
        if draft["category"] not in CATEGORIES:
            raise MaterialError(400, "Invalid dossier category")
        try:
            due = date.fromisoformat(draft["due"])
            if due.isoformat() != draft["due"]:
                raise ValueError
        except (TypeError, ValueError) as error:
            raise MaterialError(400, "Invalid due date") from error
    elif type(draft["version"]) is not int or not 1 <= draft["version"] < 2**31 - 1:
        raise MaterialError(400, "Invalid dossier version")
    return draft


def _current(cur, scope, role, dossier, action):
    row = cur.execute("""SELECT author_id, state, version, revision, policy_version
        FROM technical_dossiers WHERE workspace_id=%s AND project_id=%s AND id=%s
        AND (author_id=%s OR %s='manager') FOR UPDATE""",
                      (scope.workspace, scope.project, dossier, scope.actor, role)).fetchone()
    if row is None:
        raise MaterialError(404, "Unknown dossier")
    own = row["author_id"] == scope.actor
    can_act = own if action == "resubmit" else role == "manager" and not own
    if not can_act:
        raise MaterialError(403, "Dossier action not permitted")
    return row


def change(db, scope, record, *, object_store=None, session_hash=None):
    draft = _draft(record)
    action = draft["action"]
    key = identifier(draft.pop("key"))
    dossier = uuid4() if action == "submit" else identifier(draft["dossier"])
    attachment = project_files.upload(draft["file"]) if "file" in draft else None
    if attachment:
        draft["file"] = {"filename": attachment.filename, "media_type": attachment.media_type,
                         "size": len(attachment.content), "sha256": attachment.digest.hex()}
    canonical = json.dumps(draft, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    fingerprint = sha256(canonical.encode()).digest()
    project = (scope.workspace, scope.project)
    _idle(db)
    with db.transaction(), db.cursor(row_factory=dict_row) as cur:
        cur.execute("SET TRANSACTION ISOLATION LEVEL READ COMMITTED")
        cur.execute("SET LOCAL lock_timeout = '2s'")
        cur.execute("SET LOCAL statement_timeout = '5s'")
        if session_hash is not None:
            _session(cur, scope, session_hash)
        role = _membership(cur, scope)
        # Same scoped key has one writer even before its dossier ID is known.
        cur.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 4705))",
                    (f"{scope.workspace}/{scope.project}/{scope.actor}/{key}",))
        current = _current(cur, scope, role, dossier, action) if action != "submit" else None
        if session_hash is not None:
            # FOR SHARE serializes logout/rotation but not wall-clock expiry
            # during the membership/advisory/record waits above. Recheck with a
            # fresh clock_timestamp() while retaining the session share lock,
            # before any receipt return or business/history write.
            _session(cur, scope, session_hash)
        receipt = cur.execute("""SELECT dossier_id AS id, state, version, revision, fingerprint
            FROM technical_events WHERE workspace_id=%s AND project_id=%s AND actor_id=%s AND command_key=%s""",
                              (*project, scope.actor, key)).fetchone()
        if receipt:
            if receipt.pop("fingerprint") != fingerprint:
                raise MaterialError(409, "Command key already used for different input")
            return receipt
        if attachment is not None:
            # The filesystem cap is schema-global, so enforce the quota per project here:
            # one project's uploads must not deny another project's attachments.
            # Same-project with-file commands serialize on this lock so the count
            # cannot slip past the quota between concurrent transactions.
            cur.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 4706))",
                        (f"{scope.workspace}/{scope.project}",))
            stored = cur.execute("""SELECT count(DISTINCT file_id) AS files FROM technical_revisions
                WHERE workspace_id=%s AND project_id=%s AND file_id IS NOT NULL""",
                                 project).fetchone()["files"]
            quota = project_files.MAX_OBJECTS
            if stored >= (quota * 4) // 5:
                logger.warning("Project attachment quota at %s of %s files", stored, quota)
            if stored >= quota:
                raise MaterialError(503, "Private attachment store is full")
        if attachment and object_store is None:
            raise MaterialError(503, "Private attachment store is unavailable")
        if attachment is not None and session_hash is not None:
            # The quota lock above can also wait; expiry during that wait must
            # deny before any business/history write or durable object store.
            _session(cur, scope, session_hash)
        file_id = uuid4() if attachment else None

        if current is None:
            author, previous, state, version, revision = scope.actor, None, "submitted", 1, 1
            policy = POLICY_VERSION
            cur.execute("""INSERT INTO technical_dossiers (workspace_id,project_id,id,author_id,title,category,due,
                state,version,revision) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                        (*project, dossier, author, draft["title"], draft["category"], draft["due"],
                         state, version, revision))
        else:
            previous, state = TRANSITIONS[action]
            if current["version"] != draft["version"] or current["state"] != previous:
                raise MaterialError(409, "Review the current dossier")
            version = current["version"] + 1
            revision = current["revision"] + (action == "resubmit")
            author, policy = current["author_id"], current["policy_version"]
            cur.execute("""UPDATE technical_dossiers SET state=%s,version=%s,revision=%s
                WHERE workspace_id=%s AND project_id=%s AND id=%s""", (state, version, revision, *project, dossier))
        if state == "submitted":
            link = ((file_id, attachment.filename, attachment.media_type, len(attachment.content), attachment.digest)
                    if attachment else (None,) * 5)
            cur.execute("""INSERT INTO technical_revisions (workspace_id,project_id,dossier_id,revision,reference,
                scope,evidence,file_id,file_name,file_media_type,file_size,file_sha256)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                        (*project, dossier, revision, draft["reference"], draft["scope"], draft["evidence"], *link))
        receipt = cur.execute("""INSERT INTO technical_events (workspace_id,project_id,dossier_id,version,revision,author_id,
            actor_id,previous_state,state,policy_version,reason,command_key,fingerprint)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING dossier_id AS id,state,version,revision""",
                              (*project, dossier, version, revision, author, scope.actor, previous, state, policy,
                               draft.get("reason"), key, fingerprint)).fetchone()
        if attachment:
            # Check deferred SQL invariants before durably writing the small, local object.
            # A commit of unknown outcome can leave an unlinked object for offline reconciliation.
            cur.execute("SET CONSTRAINTS technical_current_event IMMEDIATE")
            object_store.put(file_id, attachment.content)
        return receipt


def _project(cur, scope):
    row = cur.execute("""SELECT p.name,m.role FROM projects p JOIN project_members m
        ON (m.workspace_id,m.project_id)=(p.workspace_id,p.id)
        WHERE p.workspace_id=%s AND p.id=%s AND m.account_id=%s""",
                      (scope.workspace, scope.project, scope.actor)).fetchone()
    if row is None:
        raise MaterialError(404, "Project not found")
    return row


def list_dossiers(db, scope, *, limit=50, after=None, actionable=False):
    if type(limit) is not int or not 1 <= limit <= 100 or (after is not None and not isinstance(after, UUID)):
        raise MaterialError(400, "Invalid dossier page")
    _idle(db)
    with db.transaction(), db.cursor(row_factory=dict_row) as cur:
        cur.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        project = _project(cur, scope)
        args = (scope.workspace, scope.project)
        query = """SELECT id,title,category,due,state,version,revision FROM technical_dossiers
            WHERE workspace_id=%s AND project_id=%s"""
        if after is not None:
            query += " AND id>%s"
            args += (after,)
        end = " ORDER BY id LIMIT %s"
        size = limit + 1
        if actionable:
            returned = query + " AND author_id=%s AND state='returned'" + end
            if project["role"] == "manager":
                submitted = query + " AND author_id<>%s AND state='submitted'" + end
                # Each branch uses its own scoped index and bounded result before the merge.
                rows = cur.execute(f"({returned}) UNION ALL ({submitted})" + end,
                                   (*args, scope.actor, size, *args, scope.actor, size, size)).fetchall()
            else:
                rows = cur.execute(returned, (*args, scope.actor, size)).fetchall()
        else:
            if project["role"] != "manager":
                query += " AND author_id=%s"
                args += (scope.actor,)
            rows = cur.execute(query + end, (*args, size)).fetchall()
        return {"project_name": project["name"], "items": rows[:limit],
                "after": rows[limit - 1]["id"] if len(rows) > limit else None}


def detail(db, scope, dossier, *, before=None):
    if not isinstance(dossier, UUID) or (before is not None and (type(before) is not int or not 1 <= before < 2**31)):
        raise MaterialError(400, "Invalid dossier history page")
    _idle(db)
    with db.transaction(), db.cursor(row_factory=dict_row) as cur:
        cur.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        role = _project(cur, scope)["role"]
        target = (scope.workspace, scope.project, dossier)
        row = cur.execute("""SELECT d.id,d.author_id,d.title,d.category,d.due,d.state,d.version,d.revision,d.policy_version,
            r.reference,r.scope,r.evidence,r.file_id,r.file_name,r.file_media_type,r.file_size,r.file_sha256
            FROM technical_dossiers d JOIN technical_revisions r
            ON (r.workspace_id,r.project_id,r.dossier_id,r.revision)=(d.workspace_id,d.project_id,d.id,d.revision)
            WHERE d.workspace_id=%s AND d.project_id=%s AND d.id=%s AND (d.author_id=%s OR %s='manager')""",
                          (*target, scope.actor, role)).fetchone()
        if row is None:
            raise MaterialError(404, "Unknown dossier")
        own = row.pop("author_id") == scope.actor
        row["file"] = project_files.take_metadata(row)
        row["actions"] = []
        if own and row["state"] == "returned":
            row["actions"] = ["resubmit"]
        elif not own and role == "manager" and row["state"] == "submitted":
            row["actions"] = ["return", "approve"]
        revisions = cur.execute("""WITH page AS (
                SELECT workspace_id,project_id,dossier_id,revision,reference,scope,evidence,submitted_at,
                    file_id,file_name,file_media_type,file_size,file_sha256
                FROM technical_revisions WHERE workspace_id=%s AND project_id=%s AND dossier_id=%s AND revision<%s
                ORDER BY revision DESC LIMIT %s
            )
            SELECT r.revision,r.reference,r.scope,r.evidence,r.submitted_at,s.policy_version,
            r.file_id,r.file_name,r.file_media_type,r.file_size,r.file_sha256,
            e.state AS outcome,e.reason,e.occurred_at AS decided_at,
            CASE WHEN e.actor_id IS NOT NULL THEN COALESCE(c.display_name,'Tài khoản cũ') END AS reviewer
            FROM page r JOIN technical_events s
            ON (s.workspace_id,s.project_id,s.dossier_id,s.version)=
               (r.workspace_id,r.project_id,r.dossier_id,2::bigint*r.revision-1)
            LEFT JOIN technical_events e
            ON (e.workspace_id,e.project_id,e.dossier_id,e.version)=
               (r.workspace_id,r.project_id,r.dossier_id,2::bigint*r.revision)
            LEFT JOIN sandbox_credentials c ON c.account_id=e.actor_id
            ORDER BY r.revision DESC""",
                                (*target, before if before is not None else 2**31, HISTORY_PAGE_SIZE + 1)).fetchall()
        row["history"] = revisions[:HISTORY_PAGE_SIZE]
        for revision in row["history"]:
            revision["file"] = project_files.take_metadata(revision)
        row["after"] = revisions[HISTORY_PAGE_SIZE - 1]["revision"] if len(revisions) > HISTORY_PAGE_SIZE else None
        return row


def revision_files(db, scope, dossier, revision, file_id=None, *, object_store=None, session_hash=None):
    if (not isinstance(dossier, UUID) or type(revision) is not int or not 1 <= revision < 2**31
            or (file_id is not None and not isinstance(file_id, UUID))):
        raise MaterialError(400, "Invalid dossier revision or file")
    _idle(db)
    with db.transaction(), db.cursor(row_factory=dict_row) as cur:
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
            # before any metadata or byte return.
            _session(cur, scope, session_hash)
        row = cur.execute("""SELECT r.file_id,r.file_name,r.file_media_type,r.file_size,r.file_sha256
            FROM technical_revisions r JOIN technical_dossiers d
            ON (r.workspace_id,r.project_id,r.dossier_id)=(d.workspace_id,d.project_id,d.id)
            WHERE r.workspace_id=%s AND r.project_id=%s AND r.dossier_id=%s AND r.revision=%s
            AND (d.author_id=%s OR %s='manager')""",
                          (scope.workspace, scope.project, dossier, revision, scope.actor, role)).fetchone()
        if row is None:
            raise MaterialError(404, "Unknown dossier revision")
        metadata = project_files.take_metadata(row)
        if file_id is None:
            return {"items": [metadata] if metadata else []}
        if metadata is None or metadata["id"] != file_id:
            raise MaterialError(404, "Unknown attachment")
        if object_store is None:
            raise MaterialError(503, "Private attachment store is unavailable")
        return metadata, object_store.read(file_id, metadata["size"], metadata["sha256"])
