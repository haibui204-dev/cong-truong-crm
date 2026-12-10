"""Exercise the shipped loopback launcher in independent processes with synthetic data."""
from base64 import b64encode
from concurrent.futures import ThreadPoolExecutor
from http.client import RemoteDisconnected
from math import ceil
from http.cookiejar import CookieJar
import json
import os
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
import unittest
from urllib.error import HTTPError, URLError
from urllib.request import build_opener, HTTPCookieProcessor, Request
from uuid import uuid4

from foundation.browser_app import MAX_DOSSIER_BODY
from foundation.seed_browser import seed
from postgres_fixture import PostgresFixture


class LoopbackProcessFixture:
    def start_process(self, fixture, key, *, object_root=None):
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        base = f"http://127.0.0.1:{port}"
        env = os.environ.copy()
        env.pop("CRM_TEST_ADMIN_DSN", None)
        env.pop("CRM_SANDBOX_OBJECT_ROOT", None)
        env.update(CRM_RUNTIME_DSN=fixture.runtime_dsn, CRM_SANDBOX_CURSOR_KEY=key)
        if object_root is not None:
            env["CRM_SANDBOX_OBJECT_ROOT"] = object_root
        proc = subprocess.Popen([sys.executable, "-m", "foundation.run_browser", "--port",
                                 str(port), "--pool-size", "1", "--schema", fixture.schema], env=env)
        self.addCleanup(self.stop_process, proc)
        for _ in range(150):
            if proc.poll() is not None:
                self.fail("Preview exited during startup")
            try:
                with build_opener().open(base, timeout=1) as response:
                    if response.status == 200:
                        return proc, base
            except URLError:
                time.sleep(0.1)
        self.fail("Preview did not start")

    @staticmethod
    def stop_process(proc):
        if proc.poll() is None:
            proc.kill()
        proc.wait(timeout=10)


class ProcessTests(LoopbackProcessFixture, unittest.TestCase):
    def test_file_body_bound_and_shared_object_across_independent_launchers(self):
        """The dossier body cap and one shared private object store across two launchers.

        Both launchers point at the same object root, so a receipt committed by the
        first must replay byte-identically from the second and its retained object must
        download there after the writer process is gone.
        """
        fixture = PostgresFixture(self, create_schema=False)
        author, _, _ = seed(fixture.owner, fixture.schema)
        fixture.configure()
        root = self.enterContext(TemporaryDirectory())
        key = os.urandom(32).hex()
        primary, first = self.start_process(fixture, key, object_root=root)
        _, replica = self.start_process(fixture, key, object_root=root)
        client = build_opener(HTTPCookieProcessor(CookieJar()))
        dossier_path = f"/api/workspaces/{author['workspace']}/projects/{author['project']}/dossiers"

        def post(base, route, body):
            request = Request(base + route, data=body, headers={"Origin": base, "Content-Type": "application/json"})
            try:
                return client.open(request, timeout=8)
            except HTTPError as error:
                return error

        credentials = json.dumps(dict(login=author["login"], password=author["password"])).encode()
        with post(first, "/api/session", credentials) as session:
            self.assertEqual(200, session.status)
        content = "Nội dung giả lập\n".encode()
        command = json.dumps(dict(action="submit", key=str(uuid4()), title="Hồ sơ hai tiến trình", category="drawing",
                                  due="2026-12-02", reference="MAU-TEP01", scope="Tầng 1", evidence="Bản giả lập",
                                  file=dict(filename="minh-chung.txt", media_type="text/plain",
                                            content=b64encode(content).decode()))).encode()
        # The cap is exact: one byte past MAX_DOSSIER_BODY is refused, the limit itself is accepted.
        at_limit = command.ljust(MAX_DOSSIER_BODY, b" ")
        with post(first, dossier_path, at_limit + b" ") as too_large:
            self.assertEqual(413, too_large.status)
        with post(first, dossier_path, at_limit) as created:
            self.assertEqual(201, created.status, created.read() if created.status != 201 else None)
            record = json.load(created)
        self.stop_process(primary)

        # An independent launcher sharing the store replays the receipt with no new row.
        with post(replica, dossier_path, command) as replayed:
            self.assertEqual(201, replayed.status)
            self.assertEqual(record, json.load(replayed))
        files_url = f"{replica}{dossier_path}/{record['id']}/revisions/{record['revision']}/files"
        with client.open(files_url, timeout=8) as response:
            self.assertEqual(200, response.status)
            [item] = json.load(response)["items"]
        with client.open(files_url + "/" + item["id"], timeout=8) as response:
            self.assertEqual(200, response.status)
            self.assertEqual(content, response.read())

    def test_process_loss_and_bounded_admission(self):
        fixture = PostgresFixture(self, create_schema=False)
        author, _, _ = seed(fixture.owner, fixture.schema)
        fixture.configure()
        key = os.urandom(32).hex()
        primary, one = self.start_process(fixture,key)
        _, two = self.start_process(fixture,key)
        client = build_opener(HTTPCookieProcessor(CookieJar()))
        path = f"/api/workspaces/{author['workspace']}/projects/{author['project']}/materials"

        def request(base, route, data=None):
            req = Request(base+route, data=None if data is None else json.dumps(data).encode(),
                          headers={"Origin":base, "Content-Type":"application/json"})
            try:
                response = client.open(req, timeout=8)
            except HTTPError as error:
                response = error
            with response:
                return response.status, json.load(response)

        self.assertEqual(200, request(one,"/api/session",{"login":author["login"],
                                                          "password":author["password"]})[0])
        payload = dict(action="submit",key=str(uuid4()),title="Hai tiến trình",
                       justification="Khôi phục lần gửi",estimate=1000)
        def measured_read(index):
            base = (one,two)[index % 2]
            started = time.monotonic()
            status, _ = request(base,path)
            self.assertEqual(200,status)
            return (time.monotonic()-started)*1000

        started = time.monotonic()
        with ThreadPoolExecutor(max_workers=4) as readers:
            latencies = sorted(readers.map(measured_read,range(64)))
        elapsed = time.monotonic()-started
        self.assertEqual(2,fixture.admin.execute(
            "SELECT count(*) AS n FROM pg_stat_activity WHERE usename=%s",
            (fixture.runtime_role,)).fetchone()["n"])
        print(f"Two-process synthetic reads: n=64 clients=4 rate={64/elapsed:.1f}/s "
              f"p95={latencies[ceil(.95*len(latencies))-1]:.2f}ms "
              f"p99={latencies[ceil(.99*len(latencies))-1]:.2f}ms")
        with ThreadPoolExecutor(max_workers=2) as executor:
            with fixture.owner.transaction():
                fixture.owner.execute("SELECT 1 FROM project_members WHERE account_id=%s FOR UPDATE",
                                      (author["account"],))
                running = executor.submit(request,one,path,payload)
                for _ in range(100):
                    row = fixture.admin.execute("""SELECT count(*) AS n FROM pg_stat_activity
                        WHERE usename=%s AND wait_event_type='Lock'""",(fixture.runtime_role,)).fetchone()
                    if row["n"]:
                        break
                    time.sleep(0.01)
                self.assertGreater(row["n"],0)
                self.assertEqual(503,request(one,"/api/session")[0])
                self.assertEqual(200,request(two,"/api/session")[0])
                self.stop_process(primary)
                with self.assertRaises((URLError, RemoteDisconnected, ConnectionResetError)):
                    running.result(timeout=5)
        status, saved = request(two,path,payload)
        self.assertEqual(201,status)
        self.assertEqual((201,saved),request(two,path,payload))
        for table in ("material_requests","material_events","material_commands"):
            self.assertEqual(1,fixture.owner.execute("SELECT count(*) AS n FROM "+table).fetchone()["n"])
        timings=[]
        for _ in range(32):
            start=time.monotonic()
            self.assertEqual(200,request(two,path)[0])
            timings.append((time.monotonic()-start)*1000)
        sessions=fixture.admin.execute("SELECT count(*) AS n FROM pg_stat_activity WHERE usename=%s",
                                       (fixture.runtime_role,)).fetchone()["n"]
        self.assertLessEqual(sessions,2)
        print(f"Post-failure synthetic loopback reads: n=32 p95={sorted(timings)[30]:.2f}ms")
