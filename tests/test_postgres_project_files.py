"""Synthetic project evidence files through current authorization and real PostgreSQL."""
from base64 import b64decode, b64encode
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from hashlib import sha256
from pathlib import Path
from stat import S_IMODE
from tempfile import TemporaryDirectory
from threading import Barrier, Event
from time import monotonic, sleep
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, build_opener
from uuid import uuid4

from playwright.sync_api import expect

from foundation import project_files
from foundation.project_files import MAX_FILE_BYTES, ObjectStore
from test_postgres_browser_app import BrowserFixture, VIEWPORTS


NOTE = "Minh chứng giả lập · tầng 1\n".encode()
PHOTO = b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGNgYPgPAAEDAQAIicLsAAAAAElFTkSuQmCC")


class ProjectFileTests(BrowserFixture):
    def app_options(self):
        self.object_root = Path(self.stack.enter_context(TemporaryDirectory()))
        return {"object_store": ObjectStore(self.object_root)}

    def setUp(self):
        super().setUp()
        self.path = self.path.removesuffix("/materials") + "/dossiers"

    @staticmethod
    def attachment(filename="du-lieu.txt", content=NOTE, media_type="text/plain"):
        return dict(filename=filename, media_type=media_type, content=b64encode(content).decode("ascii"))

    @staticmethod
    def submission(**fields):
        return dict(action="submit", key=str(uuid4()), category="drawing", due="2026-12-02",
                    title="Kiểm tra minh chứng", reference="MAU-TEP01", scope="Tầng 1",
                    evidence="Minh chứng giả lập") | fields

    @staticmethod
    def transition(record, action, **fields):
        return dict(action=action, dossier=record["id"], version=record["version"],
                    key=str(uuid4()), **fields)

    def send(self, client, payload, **options):
        return self.http(client, "POST", self.path, payload, **options)

    def write(self, client, payload, **options):
        status, result = self.send(client, payload, **options)
        self.assertEqual(201 if payload["action"] == "submit" else 200, status, result)
        return result

    def read(self, client, path, **options):
        status, result = self.http(client, "GET", path, **options)
        self.assertEqual(200, status, result)
        return result

    def file_list(self, record, *, revision=None):
        revision = record["revision"] if revision is None else revision
        return f"{self.path}/{record['id']}/revisions/{revision}/files"

    @staticmethod
    def binary(client, url, *, headers=None):
        try:
            response = client.open(Request(url, headers=headers or {}), timeout=10)
        except HTTPError as error:
            response = error
        with response:
            return response.status, response.headers, response.read()

    def assert_download(self, client, path, base, content, media_type):
        status, headers, downloaded = self.binary(client, base + path)
        self.assertEqual(200, status)
        self.assertEqual(content, downloaded)
        self.assertEqual(len(content), int(headers["Content-Length"]))
        self.assertEqual(media_type, headers.get_content_type())
        self.assertEqual("attachment", headers.get_content_disposition())
        self.assertEqual("no-store", headers["Cache-Control"])
        self.assertEqual("nosniff", headers["X-Content-Type-Options"])

    def test_revision_history_keeps_the_original_bytes_and_metadata(self):
        author, manager = map(self.user, (self.author, self.manager))
        first = self.write(author, self.submission(file=self.attachment("biên-bản.txt")))
        returned = self.write(manager, self.transition(first, "return", reason="Thêm ảnh hiện trường"))
        second = self.write(author, self.transition(returned, "resubmit", reference="MAU-TEP02",
                            scope="Tầng 1", evidence="Đã bổ sung ảnh kiểm tra",
                            file=self.attachment("hien-truong.png", PHOTO, "image/png")), base=self.replica)
        approved = self.write(manager, self.transition(second, "approve", reason="Đã đối chiếu ảnh"))
        self.assertEqual(("approved", 4, 2), (approved["state"], approved["version"], approved["revision"]))

        original, replacement = [self.read(manager, self.file_list(record), base=self.replica)["items"][0]
                                 for record in (first, second)]
        for metadata, filename, media, content in ((original, "biên-bản.txt", "text/plain", NOTE),
                                                   (replacement, "hien-truong.png", "image/png", PHOTO)):
            self.assertEqual(dict(id=metadata["id"], filename=filename, media_type=media, size=len(content),
                                  sha256=sha256(content).hexdigest()), metadata)
        detail = self.read(author, self.path + "/" + first["id"])
        self.assertEqual(replacement, detail["file"])
        self.assertEqual([(2, replacement, "approved"), (1, original, "returned")],
                         [(row["revision"], row["file"], row["outcome"]) for row in detail["history"]])
        self.assert_download(manager, self.file_list(first) + "/" + original["id"], self.replica, NOTE, "text/plain")
        self.assert_download(author, self.file_list(second) + "/" + replacement["id"], self.primary, PHOTO, "image/png")

        other_dossier = self.write(author, self.submission(reference="MAU-KHAC"))
        self.assertEqual({"items": []}, self.read(author, self.file_list(other_dossier)))
        for wrong_list in (self.file_list(second), self.file_list(other_dossier), self.file_list(first, revision=3)):
            self.assertEqual(404, self.binary(manager, self.replica + wrong_list + "/" + original["id"])[0])
        self.assertEqual(404, self.http(manager, "GET", self.file_list(first, revision=3))[0])

    def test_current_access_applies_to_previously_obtained_download_and_retry(self):
        author, manager, outside = map(self.user, (self.author, self.manager, self.outsider))
        command = self.submission(file=self.attachment())
        first = self.write(author, command)
        file_list = self.file_list(first)
        file = self.read(manager, file_list)["items"][0]
        download = file_list + "/" + file["id"]
        self.assert_download(manager, download, self.primary, NOTE, "text/plain")
        self.assertEqual(401, self.binary(build_opener(), self.replica + download)[0])
        self.assertEqual(404, self.binary(outside, self.replica + download)[0])
        self.assertEqual(403, self.binary(manager, self.replica + download,
                                         headers={"X-CRM-Account": str(self.author["account"])})[0])

        self.db.execute("INSERT INTO project_members VALUES (%s,%s,%s,'member')",
                        (self.author["workspace"], self.author["project"], self.outsider["account"]))
        self.assertEqual(404, self.http(outside, "GET", file_list)[0])
        self.assertEqual(404, self.binary(outside, self.primary + download)[0])
        other_project = uuid4()
        self.db.execute("INSERT INTO projects VALUES (%s,%s,'Công trường C · Mẫu')",
                        (self.author["workspace"], other_project))
        self.db.execute("INSERT INTO project_members VALUES (%s,%s,%s,'manager')",
                        (self.author["workspace"], other_project, self.manager["account"]))
        self.assertEqual(404, self.binary(manager, self.primary + download.replace(
            str(self.author["project"]), str(other_project)))[0])
        self.db.execute("INSERT INTO project_members VALUES (%s,%s,%s,'manager')",
                        (self.outsider["workspace"], self.outsider["project"], self.manager["account"]))
        other_path = f"/api/workspaces/{self.outsider['workspace']}/projects/{self.outsider['project']}/dossiers"
        self.assertEqual(200, self.http(manager, "GET", other_path)[0])
        self.assertEqual(404, self.binary(manager, self.primary + download.replace(self.path, other_path))[0])

        self.db.execute("UPDATE project_members SET role='member' WHERE (workspace_id,project_id,account_id)=(%s,%s,%s)",
                        (self.manager["workspace"], self.manager["project"], self.manager["account"]))
        self.assertEqual(404, self.http(manager, "GET", file_list, base=self.replica)[0])
        self.assertEqual(404, self.binary(manager, self.replica + download)[0])
        self.assertEqual(404, self.http(manager, "GET", self.path + "/" + first["id"], base=self.replica)[0])

        self.db.execute("DELETE FROM project_members WHERE account_id=%s", (self.author["account"],))
        self.assertEqual(404, self.send(author, command, base=self.replica)[0])
        self.assertEqual(404, self.http(author, "GET", file_list, base=self.replica)[0])
        self.assertEqual(404, self.binary(author, self.replica + download)[0])
        self.db.execute("INSERT INTO project_members VALUES (%s,%s,%s,'member')",
                        (self.author["workspace"], self.author["project"], self.author["account"]))
        self.assertEqual(first, self.write(author, command, base=self.replica))
        self.assertEqual([file], self.read(author, file_list)["items"])
        self.assertEqual([self.object_root / (file["id"] + ".blob")], list(self.object_root.glob("*.blob")))

    def test_concurrent_duplicate_and_competing_files_commit_once(self):
        author, manager = map(self.user, (self.author, self.manager))

        def race(first, second):
            ready = Barrier(2, timeout=8)

            def submit(payload, base):
                ready.wait()
                return self.send(author, payload, base=base)

            with ThreadPoolExecutor(max_workers=2) as pool:
                calls = (pool.submit(submit, first, self.primary), pool.submit(submit, second, self.replica))
                return [call.result(timeout=12) for call in calls]

        command = self.submission(file=self.attachment())
        first, retry = race(command, command)
        self.assertEqual(201, first[0], first[1])
        self.assertEqual(first, retry)
        self.assertEqual(409, self.send(author, command | {"file": self.attachment(content=b"Changed bytes")})[0])
        returned = self.write(manager, self.transition(first[1], "return", reason="Bổ sung minh chứng"))
        edits = [self.transition(returned, "resubmit", reference=f"MAU-TEP0{index}", scope="Tầng 1",
                                 evidence="Bản sửa", file=self.attachment(f"sua-{index}.txt")) for index in (2, 3)]
        outcomes = race(*edits)
        self.assertEqual([200, 409], sorted(status for status, _ in outcomes), outcomes)
        winner = next(index for index, outcome in enumerate(outcomes) if outcome[0] == 200)
        saved = outcomes[winner][1]
        self.assertEqual(saved, self.write(author, edits[winner], base=self.replica))
        metadata = self.read(author, self.file_list(saved))["items"]
        self.assertEqual([edits[winner]["file"]["filename"]], [file["filename"] for file in metadata])
        self.assertEqual([1, 2, 3], [row["version"] for row in self.db.execute(
            "SELECT version FROM technical_events WHERE dossier_id=%s ORDER BY version", (saved["id"],)).fetchall()])
        self.assertEqual([1, 2], [row["revision"] for row in self.db.execute(
            "SELECT revision FROM technical_revisions WHERE dossier_id=%s ORDER BY revision", (saved["id"],)).fetchall()])
        linked = self.db.execute("SELECT file_id FROM technical_revisions WHERE dossier_id=%s", (saved["id"],)).fetchall()
        self.assertEqual({f"{row['file_id']}.blob" for row in linked},
                         {blob.name for blob in self.object_root.glob("*.blob")})

    def test_file_commit_and_membership_revocation_are_ordered(self):
        author = self.user(self.author)
        command = self.submission(file=self.attachment())
        writing, release = Event(), Event()
        put = ObjectStore.put

        def pause(object_store, file_id, content):
            writing.set()
            if not release.wait(8):
                raise TimeoutError("The test did not release the file write")
            return put(object_store, file_id, content)

        with (closing(self.fixture.migration()) as revoker, patch.object(ObjectStore, "put", pause),
              ThreadPoolExecutor(max_workers=2) as pool):
            pending = pool.submit(self.send, author, command)
            try:
                self.assertTrue(writing.wait(8))
                revoke = pool.submit(revoker.execute, "DELETE FROM project_members WHERE account_id=%s",
                                     (self.author["account"],))
                deadline = monotonic() + 1
                while monotonic() < deadline:
                    if self.db.execute("SELECT pg_blocking_pids(%s) AS blocked_by",
                                       (revoker.info.backend_pid,)).fetchone()["blocked_by"]:
                        break
                    sleep(0.01)
                else:
                    self.fail("Revocation did not observe the file writer's PostgreSQL membership lock")
            finally:
                release.set()
            status, record = pending.result(timeout=8)
            self.assertEqual(201, status, record)
            self.assertEqual(1, revoke.result(timeout=8).rowcount)

        self.assertEqual(404, self.send(author, command, base=self.replica)[0])
        self.assertEqual(404, self.http(author, "GET", self.file_list(record), base=self.replica)[0])
        manager = self.user(self.manager)
        [item] = self.read(manager, self.file_list(record))["items"]
        self.assert_download(manager, self.file_list(record) + "/" + item["id"], self.replica, NOTE, "text/plain")

    def test_download_promotion_plus_expiry_denies_without_bytes(self):
        """Promotion pending + expiry during membership wait must 401 (synthetic only).

        The download txn locks the session before the membership SHARE lock and
        rechecks expiry after the membership wait. A member promoted to manager
        while blocked must not receive another author's bytes under an expired
        token that was never simultaneously valid with the new role.
        Separate connections: promotion holds the membership row on an owner
        connection while the runtime download waits; expiry lands via the clock.
        """
        import threading
        import time
        from secrets import token_bytes
        from uuid import UUID
        from foundation import dossiers as dossier_service
        from foundation.material_requests import MaterialError, Scope
        from foundation.project_files import ObjectStore
        author, manager = self.user(self.author), self.user(self.manager)
        record = self.write(author, self.submission(file=self.attachment()))
        [item] = self.read(manager, self.file_list(record))["items"]
        dossier_id, file_id = UUID(record["id"]), UUID(item["id"])
        # Viewer is a project-A member but not the author: a fresh valid token
        # still cannot read another author's attachment before promotion.
        self.db.execute("INSERT INTO project_members VALUES (%s,%s,%s,'member')",
                        (self.author["workspace"], self.author["project"], self.outsider["account"]))
        viewer_scope = Scope(self.author["workspace"], self.author["project"], self.outsider["account"])
        valid_hash = token_bytes(32)
        self.db.execute(
            "INSERT INTO sandbox_sessions VALUES (%s,%s,clock_timestamp()+make_interval(secs=>3600))"
            " ON CONFLICT (account_id) DO UPDATE SET token_hash=EXCLUDED.token_hash,"
            " expires_at=EXCLUDED.expires_at",
            (self.outsider["account"], valid_hash))
        store = ObjectStore(self.object_root)
        with self.assertRaises(MaterialError) as denied:
            dossier_service.revision_files(self.fixture.runtime(), viewer_scope, dossier_id,
                                           record["revision"], file_id,
                                           object_store=store, session_hash=valid_hash)
        self.assertEqual(404, denied.exception.status)
        # Short-lived token for the race: expiry lands while blocked, so no
        # concurrent DELETE is needed (and it would deadlock against the
        # download's FOR SHARE session lock).
        short_hash = token_bytes(32)
        self.db.execute(
            "UPDATE sandbox_sessions SET token_hash=%s,"
            " expires_at=clock_timestamp()+make_interval(secs=>1)"
            " WHERE account_id=%s",
            (short_hash, self.outsider["account"]))
        with closing(self.fixture.migration()) as promoter, \
                closing(self.fixture.runtime()) as downloader:
            downloader_pid = downloader.execute("SELECT pg_backend_pid() AS pid").fetchone()["pid"]
            promoter_pid = promoter.info.backend_pid
            outcome = {}

            def run():
                try:
                    result = dossier_service.revision_files(
                        downloader, viewer_scope, dossier_id, record["revision"], file_id,
                        object_store=store, session_hash=short_hash)
                    outcome["ok"] = result
                except Exception as error:  # noqa: BLE001 - captured for assertion
                    outcome["error"] = error

            with promoter.transaction():
                promoter.execute(
                    "SELECT role FROM project_members WHERE workspace_id=%s AND project_id=%s"
                    " AND account_id=%s FOR UPDATE",
                    (viewer_scope.workspace, viewer_scope.project, viewer_scope.actor))
                thread = threading.Thread(target=run, daemon=True)
                thread.start()
                deadline = monotonic() + 5
                while monotonic() < deadline:
                    blocking = self.db.execute(
                        "SELECT pg_blocking_pids(%s::int) AS pids", (downloader_pid,)).fetchone()["pids"]
                    if blocking and promoter_pid in blocking:
                        break
                    sleep(0.01)
                else:
                    self.fail("download never blocked on promotion membership lock")
                time.sleep(1.3)
                promoter.execute(
                    "UPDATE project_members SET role='manager' WHERE workspace_id=%s AND project_id=%s"
                    " AND account_id=%s",
                    (viewer_scope.workspace, viewer_scope.project, viewer_scope.actor))
            thread.join(timeout=8)
            self.assertIn("error", outcome, "expired download must not return bytes")
            self.assertIsInstance(outcome["error"], MaterialError)
            self.assertEqual(401, outcome["error"].status)
            self.assertNotIn("ok", outcome)
        # A fresh manager session after promotion can read; the expired attempt leaked nothing.
        fresh_hash = token_bytes(32)
        self.db.execute(
            "UPDATE sandbox_sessions SET token_hash=%s,"
            " expires_at=clock_timestamp()+make_interval(secs=>3600)"
            " WHERE account_id=%s",
            (fresh_hash, self.outsider["account"]))
        metadata, content = dossier_service.revision_files(
            self.fixture.runtime(), viewer_scope, dossier_id, record["revision"], file_id,
            object_store=store, session_hash=fresh_hash)
        self.assertEqual(NOTE, content)
        self.assertEqual(item["id"], str(metadata["id"]))

    def test_rejects_invalid_files_and_reads_at_most_the_declared_limit(self):
        author = self.user(self.author)
        bad_files = (
            ("array", [self.attachment()]),
            ("unrecognized field", self.attachment() | {"id": str(uuid4())}),
            ("base64", self.attachment() | {"content": "not base64"}),
            ("filename", self.attachment("a" * 97 + ".txt")),
            ("empty bytes", self.attachment(content=b"")),
            ("text encoding", self.attachment(content=b"\xff")),
            ("type mismatch", self.attachment("sample.png", NOTE, "image/png")),
            ("truncated PNG", self.attachment("sample.png", PHOTO[:-1], "image/png")),
            ("unsupported type", self.attachment("sample.pdf", NOTE, "application/pdf")),
        )
        for case, file in bad_files:
            with self.subTest(case=case):
                self.assertEqual(400, self.send(author, self.submission(file=file))[0])
        self.assertEqual(413, self.send(author, self.submission(file=self.attachment(content=b"x" * 50_000)))[0])
        self.assertEqual(413, self.send(author, self.submission(
            file=self.attachment(content=b"x" * (MAX_FILE_BYTES + 1))))[0])
        self.assertEqual([], self.read(author, self.path)["items"])
        self.assertEqual([], list(self.object_root.glob("*.blob")))

        content = b"x" * MAX_FILE_BYTES
        record = self.write(author, self.submission(file=self.attachment(content=content)))
        item = self.read(author, self.file_list(record))["items"][0]
        blob = self.object_root / (item["id"] + ".blob")
        self.assertEqual(0o600, S_IMODE(blob.stat().st_mode))
        self.assertEqual(content, blob.read_bytes())
        self.assertEqual(MAX_FILE_BYTES, item["size"])
        self.assert_download(author, self.file_list(record) + "/" + item["id"], self.replica, content, "text/plain")

    def test_missing_or_changed_object_fails_closed(self):
        author, outside = map(self.user, (self.author, self.outsider))
        record = self.write(author, self.submission(file=self.attachment()))
        path = self.file_list(record)
        item = self.read(author, path)["items"][0]
        blob = self.object_root / (item["id"] + ".blob")
        download = self.replica + path + "/" + item["id"]
        blob.write_bytes(b"x" * len(NOTE))
        for missing in (False, True):
            with self.subTest(missing=missing):
                if missing:
                    blob.unlink()
                status, headers, data = self.binary(author, download)
                self.assertEqual(503, status)
                self.assertEqual("no-store", headers["Cache-Control"])
                self.assertEqual("application/json", headers.get_content_type())
                self.assertNotIn(sha256(NOTE).hexdigest().encode(), data)
                self.assertEqual(404, self.binary(outside, download)[0])
                self.assertEqual([item], self.read(author, path)["items"])

    def test_full_store_rolls_back_the_new_revision_and_allows_retry(self):
        author, manager = map(self.user, (self.author, self.manager))
        original = self.write(author, self.submission(file=self.attachment()))
        returned = self.write(manager, self.transition(original, "return", reason="Bổ sung ảnh"))
        resubmit = self.transition(returned, "resubmit", reference="MAU-TEP02", scope="Tầng 1",
                                   evidence="Ảnh mới", file=self.attachment("anh.png", PHOTO, "image/png"))
        with patch.object(project_files, "MAX_OBJECTS", 1):
            self.assertEqual(503, self.send(author, resubmit, base=self.replica)[0])
        detail = self.read(author, self.path + "/" + original["id"])
        self.assertEqual(("returned", 2, 1), (detail["state"], detail["version"], detail["revision"]))
        self.assertEqual(1, len(detail["history"]))
        self.assertEqual(1, len(list(self.object_root.glob("*.blob"))))
        revised = self.write(author, resubmit)
        [file] = self.read(manager, self.file_list(revised))["items"]
        self.assert_download(manager, self.file_list(revised) + "/" + file["id"], self.replica, PHOTO, "image/png")
        self.assertEqual(revised, self.write(author, resubmit, base=self.replica))
        self.assertEqual(2, len(list(self.object_root.glob("*.blob"))))

    def test_project_quota_blocks_only_the_full_project(self):
        author = self.user(self.author)
        other_project = uuid4()
        self.db.execute("INSERT INTO projects VALUES (%s,%s,'Công trường C · Mẫu')",
                        (self.author["workspace"], other_project))
        self.db.execute("INSERT INTO project_members VALUES (%s,%s,%s,'member')",
                        (self.author["workspace"], other_project, self.author["account"]))
        other_path = f"/api/workspaces/{self.author['workspace']}/projects/{other_project}/dossiers"
        with patch.object(project_files, "MAX_OBJECTS", 2):
            first = self.write(author, self.submission(reference="MAU-TEP01", file=self.attachment("mot.txt")))
            with self.assertLogs("foundation.dossiers", level="WARNING"):
                self.write(author, self.submission(reference="MAU-TEP02", file=self.attachment("hai.txt")))
            listed = self.read(author, self.path)["items"]
            self.assertEqual(503, self.send(author, self.submission(reference="MAU-TEP03",
                             file=self.attachment("ba.txt")))[0])
            # The denied submit rolls back: no dossier row and no new object.
            self.assertEqual(listed, self.read(author, self.path)["items"])
            self.assertEqual(2, len(list(self.object_root.glob("*.blob"))))
            # The sibling project still accepts attachments under its own quota.
            self.assertEqual(201, self.http(author, "POST", other_path, self.submission(
                reference="MAU-KHAC01", file=self.attachment("khac.txt")))[0])
        self.write(author, self.submission(reference="MAU-TEP03", file=self.attachment("ba.txt")))
        self.assertEqual(4, len(list(self.object_root.glob("*.blob"))))
        # Previously stored files remain readable after quota pressure.
        item = self.read(author, self.file_list(first))["items"][0]
        self.assert_download(author, self.file_list(first) + "/" + item["id"], self.primary, NOTE, "text/plain")

    def test_desktop_and_mobile_upload_retry_review_and_download_exact_file(self):
        with self.chromium() as browser:
            for viewport in VIEWPORTS:
                with (self.subTest(viewport=viewport), browser.new_context(viewport=viewport) as author_context,
                      browser.new_context(viewport=viewport) as manager_context):
                    self.browser_flow(author_context.new_page(), manager_context.new_page(), viewport["width"])

    def test_browser_revocation_clears_visible_attachment_and_denies_download(self):
        record = self.write(self.user(self.author), self.submission(file=self.attachment()))
        with self.chromium() as browser, browser.new_context(viewport=VIEWPORTS[1]) as context:
            page = context.new_page()
            self.browser_login(page, self.manager, base=self.replica)
            page.get_by_role("link", name="Hồ sơ kỹ thuật", exact=True).click()
            page.locator("#list").get_by_role("button", name="Kiểm tra minh chứng").click()
            download = page.get_by_role("button", name="Tải xuống du-lieu.txt của bản 1")
            expect(download).to_be_visible()
            self.db.execute("DELETE FROM project_members WHERE account_id=%s", (self.manager["account"],))
            downloads = []
            page.on("download", lambda event: downloads.append(event))
            with page.expect_response(lambda response: response.url.startswith(self.replica + self.file_list(record) + "/")) as denied:
                download.click()
            self.assertEqual(404, denied.value.status)
            expect(page.locator("#workspace")).to_be_hidden()
            expect(page.locator("#events")).to_be_empty()
            self.assertEqual([], downloads)

    def browser_flow(self, author, manager, width):
        for page, account, origin in ((author, self.author, self.primary), (manager, self.manager, self.replica)):
            self.browser_login(page, account, base=origin)
            page.get_by_role("link", name="Hồ sơ kỹ thuật", exact=True).click()
            expect(page.locator("#workspace")).to_be_visible()
            expect(page.locator("#record-view")).to_have_value("mine")

        title = f"Hồ sơ tệp kiểm tra {width}"
        filename = "biên-bản.txt"
        author.get_by_role("button", name="Lập hồ sơ mới").click()
        editor = author.locator("#editor")
        for field, value in (("title", title), ("due", "2026-12-02"), ("reference", f"MAU-TEP{width}"),
                             ("scope", "Tầng 1"), ("evidence", "Mô tả ảnh kiểm tra")):
            editor.locator(f"[name={field}]").fill(value)
        upload = editor.get_by_label("Tệp đính kèm (không bắt buộc)")
        upload.set_input_files(dict(name=filename, mimeType="text/plain", buffer=NOTE))
        self.assertTrue(author.evaluate("document.documentElement.scrollWidth <= innerWidth"))

        attempts, receipts = [], []

        def lose_first_receipt(route):
            if route.request.method != "POST":
                route.continue_()
                return
            attempts.append(route.request.post_data_json)
            response = route.fetch()
            receipts.append((response.status, response.json()))
            if len(attempts) == 1:
                route.abort()
            else:
                route.fulfill(response=response)

        author.route(self.primary + self.path, lose_first_receipt)
        editor.get_by_role("button", name="Trình hồ sơ").click()
        retry = author.get_by_role("button", name="Thử lại lần gửi")
        expect(retry).to_be_visible()
        retry.click()
        expect(author.get_by_role("button", name=f"Tải xuống {filename} của bản 1")).to_be_visible()
        author.unroute(self.primary + self.path, lose_first_receipt)
        self.assertEqual(2, len(attempts))
        self.assertEqual(attempts[0], attempts[1])
        self.assertEqual(self.attachment(filename), attempts[0]["file"])
        self.assertEqual(receipts[0], receipts[1])
        self.assertEqual(201, receipts[0][0])

        manager.locator("#reload").click()
        manager.locator("#list").get_by_role("button", name=title).click()
        self.browser_download(manager, filename, 1, NOTE)
        manager.locator("#review [name=reason]").fill("Bổ sung ảnh hiện trường")
        manager.get_by_role("button", name="Trả bổ sung").click()
        expect(manager.locator("#summary")).to_contain_text("Đã trả bổ sung")

        author.locator("#reload").click()
        author.locator("#list").get_by_role("button", name=title).click()
        expect(upload).to_have_value("")
        editor.locator("[name=reference]").fill(f"MAU-ANH{width}")
        photo_name = "ảnh-hiện-trường.png"
        upload.set_input_files(dict(name=photo_name, mimeType="image/png", buffer=PHOTO))
        editor.locator("#submit").click()
        expect(author.locator("#summary")).to_contain_text("Bản 2")

        manager.locator("#reload").click()
        manager.locator("#list").get_by_role("button", name=title).click()
        self.browser_download(manager, filename, 1, NOTE)
        self.browser_download(manager, photo_name, 2, PHOTO)
        self.assertTrue(manager.evaluate("document.documentElement.scrollWidth <= innerWidth"))
        manager.locator("#review [name=reason]").fill("Đã rà soát ảnh bản 2")
        manager.get_by_role("button", name="Duyệt hồ sơ").click()
        expect(manager.locator("#summary")).to_contain_text("Đã duyệt")

    def browser_download(self, page, filename, revision, content):
        with page.expect_download() as download:
            page.get_by_role("button", name=f"Tải xuống {filename} của bản {revision}").click()
        self.assertEqual(filename, download.value.suggested_filename)
        self.assertEqual(content, download.value.path().read_bytes())
