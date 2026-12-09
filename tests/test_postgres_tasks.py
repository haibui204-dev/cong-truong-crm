"""Task assignment guards through a separate restricted PostgreSQL login; isolated owner fixtures."""
from secrets import token_bytes
import unittest
from uuid import uuid4

from foundation.material_requests import MaterialError, Scope
from foundation.tasks import change, read as read_task
from postgres_fixture import PostgresFixture


class TaskTests(unittest.TestCase):
    def setUp(self):
        self.fixture=PostgresFixture(self)
        self.owner=self.fixture.owner
        self.fixture.migrate()
        workspace, project = uuid4(), uuid4()
        manager, member, stranger = (uuid4() for _ in range(3))
        with self.owner.cursor() as cur:
            cur.execute("INSERT INTO workspaces VALUES (%s)",(workspace,))
            cur.executemany("INSERT INTO accounts VALUES (%s)",[(manager,),(member,),(stranger,)])
            cur.execute("INSERT INTO projects VALUES (%s,%s)",(workspace,project))
            cur.executemany("INSERT INTO project_members VALUES (%s,%s,%s,%s)",[
                (workspace,project,manager,"manager"),(workspace,project,member,"member")])
            for account, login in ((manager,"task-manager"),(member,"task-member"),(stranger,"task-stranger")):
                cur.execute("""INSERT INTO sandbox_credentials (account_id,login,display_name,salt,verifier)
                    VALUES (%s,%s,%s,%s,%s)""",(account,login,login,token_bytes(16),token_bytes(32)))
        self.manager, self.member = (Scope(workspace,project,actor) for actor in (manager,member))
        self.stranger = stranger
        self.fixture.configure()
        self.db=self.fixture.runtime()

    def assign(self, actor, assignee, key=None, **fields):
        return change(self.db, actor, {"key":str(key or uuid4()),"title":"Việc thử",
            "assignee":str(assignee),"scope":"Khu A","acceptance":"Có biên bản",
            "due":"2026-12-02"} | fields)

    def update(self, actor, task, version, status, key=None):
        return change(self.db, actor, {"key":str(key or uuid4()),"task":str(task),
            "version":version,"status":status})

    def expect(self, status, fn, *args, **kwargs):
        with self.assertRaises(MaterialError) as out:
            fn(*args, **kwargs)
        self.assertEqual(status, out.exception.status)

    def counts(self):
        row=self.owner.execute("""SELECT (SELECT count(*) FROM project_tasks) AS tasks,
            (SELECT count(*) FROM task_events) AS events""").fetchone()
        return (row["tasks"],row["events"])

    def test_create_rejects_disabled_assignee(self):
        assigned=self.assign(self.manager,self.member.actor)
        self.assertEqual("todo",assigned["status"])
        self.owner.execute("UPDATE sandbox_credentials SET enabled=false WHERE account_id=%s",
                           (self.member.actor,))
        self.expect(404,self.assign,self.manager,self.member.actor)
        self.expect(404,self.assign,self.manager,self.stranger)
        tasks, events = self.counts()
        self.assertEqual((1,1),(tasks,events))

    def test_noop_update_reserves_its_command_key(self):
        assigned=self.assign(self.manager,self.member.actor)
        key=uuid4()
        first=self.update(self.member,assigned["id"],1,"todo",key=key)
        self.assertEqual({"id":assigned["id"],"version":2,"status":"todo"},first)
        self.assertEqual({"status":"todo","version":2},self.owner.execute(
            "SELECT status,version FROM project_tasks WHERE id=%s",(assigned["id"],)).fetchone())
        # Same key with a different payload conflicts instead of executing as new.
        self.expect(409,self.update,self.member,assigned["id"],1,"doing",key=key)
        # An identical retry returns the reserved receipt without further writes.
        self.assertEqual(first,self.update(self.member,assigned["id"],1,"todo",key=key))
        # A stale version still conflicts even when the status matches.
        self.expect(409,self.update,self.member,assigned["id"],1,"todo")
        tasks, events = self.counts()
        self.assertEqual((1,2),(tasks,events))

    def test_history_capped_at_task_version_when_update_commits_between_reads(self):
        from foundation.tasks import change as task_change
        assigned=self.assign(self.manager,self.member.actor)
        self.update(self.member,assigned["id"],1,"doing")
        other=self.fixture.runtime()

        def commit_between_reads():
            task_change(other,self.manager,{"key":str(uuid4()),"task":str(assigned["id"]),
                "version":2,"status":"blocked"})

        inner=self.db
        class ReadProbe:
            def __init__(self, hooked):
                self._hooked=hooked
                self._fired=False
            def transaction(self):
                return inner.transaction()
            def execute(self, query, params=None):
                result=inner.execute(query,params) if params is not None else inner.execute(query)
                if not self._fired and isinstance(query,str) and "FROM project_tasks t JOIN" in query:
                    self._fired=True
                    self._hooked()
                return result
        result,after=read_task(ReadProbe(commit_between_reads),self.member,str(assigned["id"]),None)
        # The task row observed version 2; the concurrent version 3 commit
        # between the two READ COMMITTED statements must not skew history.
        self.assertEqual(2,result["version"])
        self.assertEqual([2,1],[e["version"] for e in result["history"]])
        self.assertIsNone(after)
        self.assertEqual(3,self.owner.execute(
            "SELECT version FROM project_tasks WHERE id=%s",(assigned["id"],)).fetchone()["version"])
