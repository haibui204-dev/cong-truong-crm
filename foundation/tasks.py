"""Project task assignment and versioned status changes in the synthetic pilot."""
from datetime import date
from hashlib import sha256
import json
from uuid import UUID, uuid4

import psycopg.errors

from .material_requests import MaterialError, Scope, _membership, _session, _short


def identifier(value):
    try:
        parsed = UUID(value) if isinstance(value, str) else None
    except ValueError:
        parsed = None
    if parsed is None or str(parsed) != value:
        raise MaterialError(400, "Invalid identifier")
    return parsed


def change(db, scope, record, session_hash=None):
    fields = set(record)
    create = fields == {"key","title","assignee","scope","due","acceptance"}
    if not create and fields != {"key","task","version","status"}:
        raise MaterialError(400, "Unexpected task fields")
    key = identifier(record["key"])
    if create:
        assignee = identifier(record["assignee"])
        title, description, acceptance = (_short(record[k],limit) for k,limit in
                                         (("title",150),("scope",2000),("acceptance",1500)))
        try:
            due = date.fromisoformat(record["due"])
            if due.isoformat() != record["due"]:
                raise ValueError
        except (TypeError, ValueError) as error:
            raise MaterialError(400,"Invalid due date") from error
    else:
        task = identifier(record["task"])
        version, status = record["version"], record["status"]
        if type(version) is not int or not 1 <= version < 2**31-1 or status not in ("todo","doing","blocked","done"):
            raise MaterialError(400,"Invalid task update")
    fingerprint = sha256(json.dumps(record,sort_keys=True,separators=(",",":")).encode()).hexdigest()
    project = (scope.workspace,scope.project)
    with db.transaction():
        if session_hash is not None:
            _session(db, scope, session_hash)
        role = _membership(db,scope)
        if create:
            if role != "manager":
                raise MaterialError(403,"Manager required")
            _membership(db,Scope(*project,assignee))
            member = db.execute("""SELECT c.enabled FROM project_members m
                JOIN sandbox_credentials c USING (account_id)
                WHERE m.workspace_id=%s AND m.project_id=%s AND m.account_id=%s""",
                                (*project,assignee)).fetchone()
            if member is None or not member["enabled"]:
                raise MaterialError(404,"Project not found")
        # Identical commands serialize even before a new task has an ID.
        db.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 4704))",
                   (f"{scope.workspace}/{scope.project}/{scope.actor}/{key}",))
        if not create:
            current = db.execute("""SELECT status,version FROM project_tasks
                WHERE workspace_id=%s AND project_id=%s AND id=%s AND (%s='manager' OR assignee=%s)
                FOR UPDATE""",(*project,task,role,scope.actor)).fetchone()
            if current is None:
                raise MaterialError(404,"Unknown task")
        if session_hash is not None:
            # FOR SHARE serializes logout/rotation but not wall-clock expiry
            # during the membership/advisory/record waits above. Recheck with a
            # fresh clock_timestamp() while retaining the session share lock,
            # before any receipt return or business/history write.
            _session(db, scope, session_hash)
        receipt = db.execute("""SELECT task_id AS id,version,status,fingerprint FROM task_events
            WHERE workspace_id=%s AND project_id=%s AND actor=%s AND command_key=%s""",
                             (*project,scope.actor,key)).fetchone()
        if receipt:
            if receipt.pop("fingerprint") != fingerprint:
                raise MaterialError(409,"Command key reused")
            return receipt
        if create:
            task,version,status,previous = uuid4(),1,"todo",None
            db.execute("""INSERT INTO project_tasks (workspace_id,project_id,id,assignee,title,scope,acceptance,due)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s)""",(*project,task,assignee,title,description,acceptance,due))
        else:
            previous = current["status"]
            if version != current["version"]:
                raise MaterialError(409,"Review current task")
            if status == previous:
                # A no-op still advances the version and records a receipt so the
                # command key is reserved against later conflicting reuse.
                version += 1
                db.execute("""UPDATE project_tasks SET version=%s WHERE workspace_id=%s
                    AND project_id=%s AND id=%s""",(version,*project,task))
            else:
                if previous == "done" and role != "manager":
                    raise MaterialError(403,"Manager required to reopen")
                version += 1
                db.execute("""UPDATE project_tasks SET status=%s,version=%s WHERE workspace_id=%s
                    AND project_id=%s AND id=%s""",(status,version,*project,task))
        db.execute("""INSERT INTO task_events (workspace_id,project_id,task_id,version,actor,
            command_key,fingerprint,previous_status,status) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                   (*project,task,version,scope.actor,key,fingerprint,previous,status))
        return {"id":task,"version":version,"status":status}


def read(db, scope, item, anchor, session_hash=None, *, mine=False):
    if mine and item is not None:
        raise MaterialError(400, "Invalid task view")
    project = (scope.workspace,scope.project)
    # Task reads hold the FOR SHARE membership lock but must observe a
    # concurrent revocation/demotion as 404. REPEATABLE READ would raise
    # SerializationFailure when the locked membership row changes
    # concurrently, and the browser would keep stale private state on 503.
    # READ COMMITTED sees the committed revocation while retaining the lock.
    for attempt in range(2):
        try:
            with db.transaction():
                db.execute("SET TRANSACTION ISOLATION LEVEL READ COMMITTED")
                db.execute("SET LOCAL lock_timeout = '2s'")
                db.execute("SET LOCAL statement_timeout = '5s'")
                if session_hash is not None:
                    _session(db, scope, session_hash)
                role = _membership(db,scope)
                if session_hash is not None:
                    # FOR SHARE serializes logout/rotation but not wall-clock
                    # expiry during the membership wait above. Recheck with a
                    # fresh clock_timestamp() while retaining the session
                    # share lock, before any row return.
                    _session(db, scope, session_hash)
                if item == "members":
                    if role != "manager":
                        raise MaterialError(403,"Manager required")
                    rows = db.execute("""SELECT m.account_id AS id,c.display_name AS name FROM project_members m
                        JOIN sandbox_credentials c USING (account_id) WHERE m.workspace_id=%s AND m.project_id=%s
                        AND c.enabled AND (%s::uuid IS NULL OR m.account_id>%s) ORDER BY m.account_id LIMIT 51""",
                                      (*project,anchor,anchor)).fetchall()
                elif mine:
                    # Assignment, not update authority: managers also see only their own open work.
                    rows = db.execute("""SELECT id,title,status,due,version FROM project_tasks
                        WHERE workspace_id=%s AND project_id=%s AND assignee=%s AND status<>'done'
                        AND (%s::uuid IS NULL OR id>%s) ORDER BY id LIMIT 51""",
                        (*project,scope.actor,anchor,anchor)).fetchall()
                elif item is None:
                    rows = db.execute("""SELECT id,title,status,due,version FROM project_tasks WHERE workspace_id=%s
                        AND project_id=%s AND (%s::uuid IS NULL OR id>%s)
                        ORDER BY id LIMIT 51""",(*project,anchor,anchor)).fetchall()
                else:
                    task = identifier(item)
                    row = db.execute("""SELECT t.id,t.title,t.scope,t.acceptance,t.due,t.status,t.version,(t.assignee=%s OR %s='manager') AS can_update,c.display_name AS assignee
                        FROM project_tasks t JOIN sandbox_credentials c ON c.account_id=t.assignee
                        WHERE t.workspace_id=%s AND t.project_id=%s AND t.id=%s""",
                                     (scope.actor,role,*project,task)).fetchone()
                    if row is None:
                        raise MaterialError(404,"Unknown task")
                    # READ COMMITTED evaluates each statement at its own
                    # snapshot, so a concurrent update committing between the
                    # task and event reads would otherwise skew N vs N+1.
                    # Cap the history at the observed task version.
                    events = db.execute("""SELECT e.version,e.previous_status,e.status,e.occurred_at,c.display_name AS actor
                        FROM task_events e JOIN sandbox_credentials c ON c.account_id=e.actor
                        WHERE workspace_id=%s AND project_id=%s AND task_id=%s AND e.version<%s AND e.version<=%s
                        ORDER BY version DESC LIMIT 21""",(*project,task,anchor or 2**31,row["version"])).fetchall()
                    return {**row,"role":role,"history":events[:20]}, events[19]["version"] if len(events)>20 else None
                project_name = db.execute("SELECT name FROM projects WHERE workspace_id=%s AND id=%s",project).fetchone()["name"]
                return {"role":role,"project_name":project_name,"items":rows[:50]}, rows[49]["id"] if len(rows)>50 else None
        except psycopg.errors.SerializationFailure:
            # A residual serialization means the membership row changed under
            # the read; retry once in a fresh transaction so a committed
            # revocation/demotion is observed as 404 and the browser clears.
            if attempt:
                raise MaterialError(404,"Project not found")
            continue
