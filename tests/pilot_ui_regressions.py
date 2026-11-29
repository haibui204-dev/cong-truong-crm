"""UI regressions against a fresh, loopback-only synthetic CRM database.

The browser uses a different timezone from Vietnam and a fixed clock to exercise
deadline boundaries. Network failures and delayed responses are test fixtures;
all real requests remain on this temporary local server.
"""
from contextlib import closing
import importlib.util
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import threading
import time
from urllib.parse import urlsplit

from playwright.sync_api import Error as PlaywrightError, expect, sync_playwright
from pilot_browser_support import failure_screenshot

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "pilot"))
SPEC = importlib.util.spec_from_file_location("ui_sandbox", ROOT / "pilot/server.py")
P = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(P)

FIXED_CLOCK = """(() => {
  const NativeDate = Date;
  const now = NativeDate.parse('2026-11-29T18:30:00Z');
  window.Date = class extends NativeDate {
    constructor(...args) { super(...(args.length ? args : [now])); }
    static now() { return now; }
  };
})();"""


def seed(path):
    passwords = P.init(path)
    with closing(P.db(path)) as con, con:
        con.execute("INSERT INTO members VALUES ('B','pm-a','worker')")
        for index, (title, due, status) in enumerate([
            ("Bê tông quá hạn", "2026-11-29", "todo"),
            ("Kiểm tra hôm nay", "2026-11-30", "doing"),
            ("Bàn giao ngày thứ bảy", "2026-12-06", "todo"),
            ("Kế hoạch sau bảy ngày", "2026-12-07", "todo"),
            ("Việc đã hoàn tất", "2026-11-29", "done"),
        ], 1):
            con.execute("INSERT INTO tasks VALUES (?,?,?,?,?,?,?,?,1)",
                        (f"{index:024x}", "A", title, "Phạm vi giả", "Đầu ra giả", due, "pm-a", status))
        proposal = "f" * 24
        con.execute("INSERT INTO proposals VALUES (?,?,?,?,?,?,'submitted',2,1)",
                    (proposal, "A", "site-a", "Vật tư chưa có hạn", "Căn cứ giả", 900))
        con.execute("INSERT INTO proposal_revisions VALUES (?,1,?,?,?,?)",
                    (proposal, "Vật tư chưa có hạn", "Căn cứ giả", 900, 1))
        con.execute("INSERT INTO proposals VALUES (?,?,?,?,?,?,'draft',1,0)",
                    ("e" * 24, "A", "pm-a", "Nháp đề xuất của quản lý", "Căn cứ nháp", 1200))
    return passwords


def wait_held(page, held):
    deadline = time.monotonic() + 5
    while not held and time.monotonic() < deadline:
        page.wait_for_timeout(20)
    assert held, "Expected the deliberately delayed request to arrive"


def seed_pagination(path):
    """Add only synthetic read fixtures after the small-dashboard screenshots."""
    with closing(P.db(path)) as connection, connection:
        connection.executemany("INSERT INTO tasks VALUES(?,?,?,?,?,?,?,?,1)", [
            (f"{0x1000 + number:024x}", "A", f"Việc phân trang {number:03d}", "Phạm vi giả",
             "Đầu ra giả", "2026-11-28", "pm-a", "todo")
            for number in range(120)])
        connection.executemany("INSERT INTO suppliers VALUES('A',?,?)", [
            (f"{0x2000 + number:024x}", f"Nhà cung cấp phân trang {number:03d}")
            for number in range(1, 76)])
        for number in range(1, 62):
            proposal = f"{0x3000 + number:024x}"
            connection.execute("INSERT INTO proposals VALUES(?,?,?,?,?,900,'approved',3,1)",
                               (proposal, "A", "site-a", f"Vật tư lựa chọn {number:03d}", "Căn cứ giả"))
            connection.execute("INSERT INTO proposal_revisions VALUES(?,1,?,?,900,1)",
                               (proposal, f"Vật tư lựa chọn {number:03d}", "Căn cứ giả"))
            connection.execute("INSERT INTO proposal_decisions VALUES(?,1,'pm-a','approved','Đủ',2)", (proposal,))
            technical = f"{0x4000 + number:024x}"
            connection.execute("INSERT INTO technical_cases VALUES(?,?,?,?,?,?,1,2,'approved')",
                               (technical, "A", "site-a", f"Nghiệm thu lựa chọn {number:03d}", "acceptance", "2026-12-01"))
            connection.execute("INSERT INTO technical_revisions VALUES(?,1,?,?,?,1)",
                               (technical, f"MAU-NT-{number:03d}", "Phạm vi giả", "Minh chứng giả"))
            connection.execute("INSERT INTO technical_decisions VALUES(?,1,'pm-a','approved','Đủ',2)", (technical,))


def exercise(browser, width, height, mobile):
    with tempfile.TemporaryDirectory() as temporary:
        path = Path(temporary) / "ui-regression.sqlite"
        passwords = seed(path)
        with P.Sandbox(path, business_date=lambda: "2026-11-30") as server:
            worker = threading.Thread(target=server.serve_forever, daemon=True)
            worker.start()
            try:
                url = f"http://127.0.0.1:{server.server_port}"
                with browser.new_context(viewport={"width": width, "height": height},
                                         is_mobile=mobile, has_touch=mobile, locale="vi-VN",
                                         timezone_id="America/Los_Angeles") as context, failure_screenshot(context, "ui", width, height):
                    context.add_init_script(FIXED_CLOCK)
                    errors, outbound = [], []

                    def only_local(route):
                        if route.request.url.startswith(url + "/"):
                            route.continue_()
                        else:
                            outbound.append(route.request.url)
                            route.abort()

                    context.route("**/*", only_local)
                    page = context.new_page()
                    page.on("pageerror", lambda error: errors.append(str(error)))
                    requests = []
                    page.on("request", lambda request: requests.append((request.method, request.url)))

                    def reads_since(index):
                        return [urlsplit(address).path for method, address in requests[index:]
                                if method == "GET" and urlsplit(address).path.startswith("/api/")
                                and urlsplit(address).path != "/api/me"]

                    def finish_obsolete(route, **response):
                        try:
                            route.fulfill(**response)
                        except PlaywrightError:
                            # An obsolete GET may already have been cancelled by
                            # AbortController; this is also a valid stale-read path.
                            assert "ERR_ABORTED" in (route.request.failure or "")

                    def ready(project="A"):
                        expect(page.locator("#desk")).to_be_visible()
                        expect(page.locator("#project")).to_have_value(project)
                        expect(page.locator("#load-state")).to_be_hidden()
                        panel = page.locator(".workspace-content > .panel:visible")
                        expect(panel).to_have_count(1)
                        expect(panel).to_have_attribute("data-load-state", "ready")

                    def section(name):
                        if mobile:
                            page.locator("#section-switcher").select_option(name)
                        else:
                            page.locator('[data-section="' + name + '"]').click()
                        expect(page.locator("#" + name)).to_be_visible()
                        expect(page.locator("#" + name)).to_have_attribute("data-load-state", "ready")
                        expect(page.locator(".workspace-content > .panel:visible")).to_have_count(1)

                    def login(user="pm-a", project="A"):
                        expect(page.locator("#login")).to_be_visible()
                        page.get_by_label("Tài khoản thử", exact=True).fill(user)
                        page.get_by_label("Mật khẩu sinh lúc khởi tạo", exact=True).fill(passwords[user])
                        page.get_by_role("button", name="Đăng nhập", exact=True).click()
                        ready(project)
                        expect(page.locator("#inbox-box")).to_be_visible()

                    def project_reload():
                        page.locator("#project").dispatch_event("change")

                    def inbox_count(count):
                        expect(page.locator("#inbox button")).to_have_count(count)

                    def screenshot(label):
                        directory = os.environ.get("CRM_SCREENSHOTS")
                        if directory:
                            destination = Path(directory)
                            destination.mkdir(parents=True, exist_ok=True)
                            page.screenshot(path=str(destination / f"{label}-{width}x{height}.png"))

                    page.goto(url)
                    screenshot("login")
                    initial = len(requests)
                    login()
                    initial_reads = reads_since(initial)
                    assert len(initial_reads) <= 3, initial_reads
                    assert set(initial_reads) <= {"/api/projects", "/api/inbox"}, initial_reads
                    for selector in ("#tasks", "#technical", "#commercial", "#finance"):
                        expect(page.locator(selector)).to_be_empty()
                    screenshot("manager")
                    if mobile:
                        first_item = page.locator("#inbox button").first.bounding_box()
                        assert first_item and first_item["y"] >= 0 and first_item["y"] + first_item["height"] <= height, (
                            "The initial mobile dashboard must show at least one complete actionable inbox row", first_item)
                        for selector in ["#logout", "#project", "#section-switcher", "#inbox-search", "#inbox-filter", "#inbox button"]:
                            bounds = page.locator(selector).first.bounding_box()
                            assert bounds and bounds["width"] >= 44 and bounds["height"] >= 44, (
                                "Primary mobile controls must retain a 44px touch target", selector, bounds)
                        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")

                    # Vietnam is already November 30 while the browser timezone
                    # is still November 29; undated and finished work are distinct.
                    inbox_count(5)
                    expect(page.locator("#metric-total")).to_have_text("5")
                    expect(page.locator("#metric-overdue")).to_have_text("1")
                    expect(page.locator("#metric-today")).to_have_text("1")
                    for filter_value, count, title in [
                        ("overdue", 1, "Bê tông quá hạn"),
                        ("today", 1, "Kiểm tra hôm nay"),
                        ("week", 2, "Bàn giao ngày thứ bảy"),
                        ("undated", 1, "Vật tư chưa có hạn"),
                    ]:
                        page.locator("#inbox-filter").select_option(filter_value)
                        inbox_count(count)
                        expect(page.locator("#inbox")).to_contain_text(title)
                    page.locator("#inbox-filter").select_option("all")
                    page.locator("#inbox-search").fill("be tong")
                    inbox_count(1)
                    expect(page.locator("#inbox")).to_contain_text("Bê tông quá hạn")
                    page.locator("#inbox-search").fill("không có kết quả này")
                    inbox_count(0)
                    expect(page.locator("#inbox")).not_to_be_empty()
                    page.locator("#inbox-search").fill("")
                    inbox_count(5)
                    expect(page.locator("#inbox")).not_to_contain_text("Việc đã hoàn tất")

                    # The keyboard path reaches the selected record, not just its
                    # scroll position. This also checks that navigation is local.
                    first = page.locator("#inbox button").first
                    first.focus()
                    page.keyboard.press("Enter")
                    expect(page.locator("#task-000000000000000000000001")).to_be_focused()
                    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                    expect(page.locator('[data-section="finance-box"]')).to_have_js_property("hidden", False)
                    expect(page.locator('#section-switcher option[value="finance-box"]')).to_have_count(1)
                    if mobile:
                        page.locator("#section-switcher").select_option("technical-box")
                        expect(page.locator("#technical-box")).to_be_focused()
                        page.locator("#section-switcher").select_option("inbox-box")
                        expect(page.locator("#inbox-box")).to_be_focused()

                    # Editing a different record must not discard a partially
                    # written form or a selected proposal's unsent review reason.
                    section("proposals-box")
                    new_proposal = page.locator("#proposal-new")
                    new_proposal_details = new_proposal.locator("xpath=..")
                    new_proposal_details.locator("summary").click()
                    new_proposal.get_by_label("Tên đề xuất", exact=True).fill("Nháp vật tư chưa gửi")
                    new_proposal.get_by_label("Nhu cầu và căn cứ", exact=True).fill("Căn cứ còn đang soạn")
                    section("tasks-box")
                    page.locator("#assign-form").get_by_label("Tên việc", exact=True).fill("Giao việc đang soạn")
                    section("technical-box")
                    technical_draft = page.locator("#technical > details").first
                    technical_draft.locator("summary").click()
                    technical_draft.get_by_label("Tên hồ sơ kỹ thuật", exact=True).fill("Hồ sơ đang soạn")
                    section("proposals-box")
                    page.get_by_role("button", name="Vật tư chưa có hạn · Chờ duyệt", exact=True).click()
                    proposal_detail = page.locator("#proposal-detail")
                    proposal_detail.get_by_label("Lý do quyết định (bắt buộc)", exact=True).fill("Ý kiến chưa gửi")
                    # Selecting another proposal is also a view change: keep
                    # both unsent review text and unsaved author edits by record.
                    page.get_by_role("button", name="Nháp đề xuất của quản lý · Nháp", exact=True).click()
                    proposal_detail.get_by_label("Tên đề xuất", exact=True).fill("Nháp đang sửa chưa lưu")
                    page.get_by_role("button", name="Vật tư chưa có hạn · Chờ duyệt", exact=True).click()
                    expect(proposal_detail.get_by_label("Lý do quyết định (bắt buộc)", exact=True)).to_have_value("Ý kiến chưa gửi")
                    page.get_by_role("button", name="Nháp đề xuất của quản lý · Nháp", exact=True).click()
                    expect(proposal_detail.get_by_label("Tên đề xuất", exact=True)).to_have_value("Nháp đang sửa chưa lưu")
                    page.get_by_role("button", name="Vật tư chưa có hạn · Chờ duyệt", exact=True).click()
                    section("tasks-box")
                    task = page.locator("#task-000000000000000000000002")
                    task.get_by_label("Trạng thái", exact=True).select_option("blocked")
                    mutation = len(requests)
                    task.get_by_role("button", name="Cập nhật", exact=True).click()
                    expect(page.locator("#notice")).to_have_text("Đã cập nhật.")
                    expect(task.get_by_label("Trạng thái", exact=True)).to_have_value("blocked")
                    mutation_reads = reads_since(mutation)
                    assert set(mutation_reads) <= {"/api/projects/A/tasks", "/api/projects/A/members"}, mutation_reads
                    assert len(mutation_reads) <= 3, mutation_reads
                    expect(page.locator("#assign-form").get_by_label("Tên việc", exact=True)).to_have_value("Giao việc đang soạn")
                    section("proposals-box")
                    expect(new_proposal.get_by_label("Tên đề xuất", exact=True)).to_have_value("Nháp vật tư chưa gửi")
                    expect(new_proposal.get_by_label("Nhu cầu và căn cứ", exact=True)).to_have_value("Căn cứ còn đang soạn")
                    expect(new_proposal_details).to_have_js_property("open", True)
                    expect(proposal_detail.get_by_label("Lý do quyết định (bắt buộc)", exact=True)).to_have_value("Ý kiến chưa gửi")
                    page.get_by_role("button", name="Nháp đề xuất của quản lý · Nháp", exact=True).click()
                    expect(proposal_detail.get_by_label("Tên đề xuất", exact=True)).to_have_value("Nháp đang sửa chưa lưu")
                    # A mutation of A can finish after B has been selected.
                    # Persist A without reopening it over B's unfinished form.
                    pending_proposal = []
                    author_path = "/api/proposals/" + "e" * 24
                    page.route("**" + author_path, lambda route: pending_proposal.append(route), times=1)
                    saved_title = "Nháp được lưu sau khi đổi hồ sơ"
                    proposal_detail.get_by_label("Tên đề xuất", exact=True).fill(saved_title)
                    proposal_detail.get_by_role("button", name="Lưu nội dung", exact=True).click()
                    wait_held(page, pending_proposal)
                    page.get_by_role("button", name="Vật tư chưa có hạn · Chờ duyệt", exact=True).click()
                    reviewer = proposal_detail.get_by_label("Lý do quyết định (bắt buộc)", exact=True)
                    reviewer.fill("Ý kiến B chưa gửi khi A lưu")
                    with page.expect_response(lambda response: urlsplit(response.url).path == author_path
                                              and response.request.method == "PATCH") as saved_proposal:
                        pending_proposal.pop().continue_()
                    assert saved_proposal.value.status == 200
                    expect(proposal_detail.get_by_role("heading", name="Vật tư chưa có hạn", exact=True)).to_be_visible()
                    expect(reviewer).to_have_value("Ý kiến B chưa gửi khi A lưu")
                    page.get_by_role("button", name="Nháp đề xuất của quản lý · Nháp", exact=True).click()
                    expect(proposal_detail.get_by_label("Tên đề xuất", exact=True)).to_have_value(saved_title)
                    pending_failure = []
                    page.route("**" + author_path, lambda route: pending_failure.append(route), times=1)
                    failed_title = "Bản soạn phải còn khi lưu thất bại"
                    proposal_detail.get_by_label("Tên đề xuất", exact=True).fill(failed_title)
                    proposal_detail.get_by_role("button", name="Lưu nội dung", exact=True).click()
                    wait_held(page, pending_failure)
                    section("technical-box")
                    with page.expect_response(lambda response: urlsplit(response.url).path == author_path
                                              and response.request.method == "PATCH") as failed_proposal:
                        pending_failure.pop().fulfill(status=503, content_type="application/json",
                                                     body=json.dumps({"error": "CONTROLLED SAVE FAILURE"}))
                    assert failed_proposal.value.status == 503
                    section("proposals-box")
                    expect(proposal_detail.get_by_label("Tên đề xuất", exact=True)).to_have_value(failed_title)
                    section("technical-box")
                    expect(technical_draft.get_by_label("Tên hồ sơ kỹ thuật", exact=True)).to_have_value("Hồ sơ đang soạn")
                    expect(technical_draft).to_have_js_property("open", True)

                    # These drafts are temporary and tied to the current project
                    # and session; they must not leak across either boundary.
                    page.locator("#project").select_option("B")
                    ready("B")
                    expect(page.locator('[data-section="finance-box"]')).to_have_js_property("hidden", True)
                    expect(page.locator('#section-switcher option[value="finance-box"]')).to_have_count(0)
                    expect(page.locator("#finance-box")).to_be_hidden()
                    page.locator("#project").select_option("A")
                    ready()
                    section("proposals-box")
                    expect(new_proposal.get_by_label("Tên đề xuất", exact=True)).to_have_value("")
                    expect(proposal_detail).to_be_empty()
                    expect(new_proposal_details).to_have_js_property("open", False)
                    section("tasks-box")
                    expect(page.locator("#assign-form").get_by_label("Tên việc", exact=True)).to_have_value("")
                    section("technical-box")
                    expect(technical_draft.get_by_label("Tên hồ sơ kỹ thuật", exact=True)).to_have_value("")
                    section("proposals-box")
                    new_proposal_details.locator("summary").click()
                    new_proposal.get_by_label("Tên đề xuất", exact=True).fill("Nháp trước khi đăng xuất")
                    section("tasks-box")
                    page.locator("#assign-form").get_by_label("Tên việc", exact=True).fill("Việc trước khi đăng xuất")
                    page.get_by_role("button", name="Đăng xuất", exact=True).click()
                    login()
                    section("proposals-box")
                    expect(new_proposal.get_by_label("Tên đề xuất", exact=True)).to_have_value("")
                    expect(new_proposal_details).to_have_js_property("open", False)
                    section("tasks-box")
                    expect(page.locator("#assign-form").get_by_label("Tên việc", exact=True)).to_have_value("")

                    # A response that is not JSON produces a retryable load error;
                    # retrying restores current project content without a reload.
                    tasks_a = re.compile(r".*/api/projects/A/tasks(?:\?.*)?$")
                    tasks_b = re.compile(r".*/api/projects/B/tasks(?:\?.*)?$")
                    page.route(tasks_a, lambda route: route.fulfill(
                        status=503, content_type="text/html", body="<h1>Temporarily unavailable</h1>"), times=1)
                    project_reload()
                    expect(page.locator("#retry-load")).to_be_visible()
                    page.locator("#retry-load").click()
                    ready()
                    expect(page.locator("#tasks article")).to_have_count(5)

                    # An older project request may fail after the user has already
                    # selected another project. It must not erase that newer view.
                    held = []
                    page.route(tasks_a, lambda route: held.append(route), times=1)
                    project_reload()
                    wait_held(page, held)
                    page.locator("#project").select_option("B")
                    ready("B")
                    # Navigation may abort the obsolete GET before its deliberately
                    # delayed response arrives; either path must leave B intact.
                    finish_obsolete(held.pop(), status=401, content_type="application/json",
                                    body=json.dumps({"error": "OLD PROJECT RESPONSE"}))
                    page.wait_for_timeout(50)
                    ready("B")
                    expect(page.locator("#notice")).not_to_contain_text("OLD PROJECT RESPONSE")

                    # A current 401 is different: the private workspace must be
                    # cleared and the user returned to the login form.
                    page.route(tasks_b, lambda route: route.fulfill(
                        status=401, content_type="application/json",
                        body=json.dumps({"error": "Phiên đã hết hạn."})), times=1)
                    project_reload()
                    expect(page.locator("#login")).to_be_visible()
                    expect(page.locator("#desk")).to_be_hidden()
                    expect(page.locator("#tasks")).to_be_empty()

                    # A delayed bootstrap /api/me response must not change a user
                    # who has completed an explicit login in the meantime.
                    delayed_identity = []
                    page.route("**/api/me", lambda route: delayed_identity.append(route), times=1)
                    page.reload(wait_until="domcontentloaded")
                    wait_held(page, delayed_identity)
                    login("site-b", "B")
                    finish_obsolete(delayed_identity.pop(), status=200, content_type="application/json",
                                    body=json.dumps({"user": "pm-a", "name": "Quản lý A"}))
                    page.wait_for_timeout(50)
                    ready("B")
                    expect(page.locator("#identity")).to_have_text("Hiện trường B")
                    expect(page.locator("#finance-box")).to_be_hidden()
                    expect(page.locator("#inbox button")).to_have_count(0)
                    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                    screenshot("worker")

                    # A large fixture exercises actual page boundaries rather
                    # than assuming that a selected inbox record is on page one.
                    page.get_by_role("button", name="Đăng xuất", exact=True).click()
                    seed_pagination(path)
                    login()
                    inbox_count(50)
                    expect(page.locator("#metric-total")).to_have_text("125")
                    inbox_nav = page.get_by_role("navigation", name="Phân trang hộp việc", exact=True)
                    inbox_nav.get_by_role("button", name="Trang sau", exact=True).click()
                    ready()
                    inbox_count(50)
                    inbox_nav.get_by_role("button", name="Trang sau", exact=True).click()
                    ready()
                    inbox_count(25)
                    expect(inbox_nav.get_by_role("button", name="Trang sau", exact=True)).to_be_disabled()
                    expect(page.locator("#metric-total")).to_have_text("125")
                    page.locator("#inbox-search").fill("be tong")
                    inbox_count(1)
                    expect(inbox_nav.get_by_role("button", name="Trang trước", exact=True)).to_be_disabled()
                    opened = len(requests)
                    page.locator("#inbox button").click()
                    expect(page.locator("#task-000000000000000000000001")).to_be_focused()
                    ready()
                    opened_reads = reads_since(opened)
                    assert "/api/tasks/000000000000000000000001" in opened_reads, opened_reads
                    assert opened_reads.count("/api/projects/A/tasks") == 1, opened_reads
                    assert len(opened_reads) <= 3, opened_reads
                    assert page.locator("#tasks article").count() <= 51

                    # A pinned detail can become inaccessible between visits.
                    # Its404 must not poison an otherwise authorized collection.
                    pinned_path = "/api/tasks/000000000000000000000001"
                    section("technical-box")
                    page.route("**" + pinned_path, lambda route: route.fulfill(
                        status=404, content_type="application/json",
                        body=json.dumps({"error": "Hồ sơ đã chọn không còn truy cập được."})), times=1)
                    section("tasks-box")
                    expect(page.locator("#task-000000000000000000000001")).to_have_count(0)
                    expect(page.locator("#tasks article")).to_have_count(50)
                    expect(page.locator("#retry-load")).to_be_hidden()
                    after_missing_pin = len(requests)

                    # Unsubmitted controls retain their values across page and
                    # module replacement, including the static assignment form.
                    first_id = f"{0x1000:024x}"
                    first_task = page.locator("#task-" + first_id)
                    first_task.get_by_label("Trạng thái", exact=True).select_option("blocked")
                    page.locator("#assign-form").get_by_label("Tên việc", exact=True).fill("Nháp qua trang")
                    tasks_nav = page.get_by_role("navigation", name="Phân trang công việc", exact=True)
                    tasks_nav.get_by_role("button", name="Trang sau", exact=True).click()
                    ready()
                    expect(first_task).to_have_count(0)
                    tasks_nav.get_by_role("button", name="Trang trước", exact=True).click()
                    ready()
                    expect(first_task.get_by_label("Trạng thái", exact=True)).to_have_value("blocked")
                    expect(page.locator("#assign-form").get_by_label("Tên việc", exact=True)).to_have_value("Nháp qua trang")
                    assert pinned_path not in reads_since(after_missing_pin), reads_since(after_missing_pin)
                    tasks_nav.scroll_into_view_if_needed()
                    screenshot("paged-tasks")

                    # Cancelling a stale read is safe; cancelling an accepted
                    # write on navigation could lose its acknowledgement.
                    pending_write = []
                    write_id = f"{0x1001:024x}"
                    write_path = "/api/tasks/" + write_id
                    page.route("**" + write_path, lambda route: pending_write.append(route), times=1)
                    changed = page.locator("#task-" + write_id)
                    changed.get_by_label("Trạng thái", exact=True).select_option("doing")
                    changed.get_by_role("button", name="Cập nhật", exact=True).click()
                    wait_held(page, pending_write)
                    section("technical-box")
                    with page.expect_response(lambda response: urlsplit(response.url).path == write_path
                                              and response.request.method == "PATCH") as completed_write:
                        pending_write.pop().continue_()
                    assert completed_write.value.status == 200
                    expect(page.locator("#technical-box")).to_be_visible()
                    section("tasks-box")
                    expect(changed.get_by_label("Trạng thái", exact=True)).to_have_value("doing")
                    expect(first_task.get_by_label("Trạng thái", exact=True)).to_have_value("blocked")
                    expect(page.locator("#assign-form").get_by_label("Tên việc", exact=True)).to_have_value("Nháp qua trang")

                    pending_page = []
                    page.route(tasks_a, lambda route: pending_page.append(route), times=1)
                    tasks_nav.get_by_role("button", name="Trang sau", exact=True).click()
                    wait_held(page, pending_page)
                    section("technical-box")
                    finish_obsolete(pending_page.pop(), status=503, content_type="application/json",
                                    body=json.dumps({"error": "OLD PAGE RESPONSE"}))
                    expect(page.locator("#technical-box")).to_have_attribute("data-load-state", "ready")
                    expect(page.locator("#notice")).not_to_contain_text("OLD PAGE RESPONSE")

                    # Creation options are bounded and searchable on demand.
                    # A selected option must survive a different search result.
                    before_finance = len(requests)
                    section("finance-box")
                    assert reads_since(before_finance) == ["/api/projects/A/finance"], reads_since(before_finance)
                    recognition = page.locator("#finance > details").filter(
                        has=page.get_by_text("Ghi nghĩa vụ theo bản được duyệt", exact=True))
                    recognition.locator("summary").click()
                    supplier_search = recognition.get_by_label("Tìm nhà cung cấp", exact=True)
                    supplier_search.fill("phân trang 075")
                    supplier_search.press("Enter")
                    supplier_select = recognition.get_by_label("Nhà cung cấp", exact=True)
                    supplier_select.select_option(label="Nhà cung cấp phân trang 075")
                    selected_supplier = supplier_select.input_value()
                    supplier_search.fill("phân trang 001")
                    supplier_search.press("Enter")
                    expect(supplier_select.get_by_role("option", name="Nhà cung cấp phân trang 001", exact=True)).to_have_count(1)
                    expect(supplier_select).to_have_value(selected_supplier)
                    supplier_summary = supplier_select.locator("xpath=ancestor::div[contains(@class,'remote-field')]").locator(
                        ".selected-option-summary")
                    expect(supplier_summary).to_have_text("Đã chọn: Nhà cung cấp phân trang 075")
                    expect(supplier_summary).to_be_visible()
                    approved_search = recognition.get_by_label("Tìm bản duyệt", exact=True)
                    approved_search.fill("lựa chọn 061")
                    approved_search.press("Enter")
                    approved_select = recognition.get_by_label("Bản duyệt", exact=True)
                    approved_select.select_option(value=f"{0x3000 + 61:024x}:1")
                    expect(approved_select).to_have_value(f"{0x3000 + 61:024x}:1")
                    approved_summary = approved_select.locator("xpath=ancestor::div[contains(@class,'remote-field')]").locator(
                        ".selected-option-summary")
                    expect(approved_summary).to_have_text(re.compile(
                        r"^Đã chọn: Vật tư lựa chọn 061 · Bản 1 · 900\s*₫$"))
                    expect(approved_summary).to_be_visible()
                    for summary in (supplier_summary, approved_summary):
                        layout = summary.evaluate("""element => {
                            const range = document.createRange();
                            range.selectNodeContents(element);
                            const bounds = element.getBoundingClientRect();
                            const lines = [...range.getClientRects()];
                            return {lines: lines.length, fits: lines.every(line =>
                                line.left >= bounds.left - 1 && line.right <= bounds.right + 1 &&
                                line.top >= bounds.top - 1 && line.bottom <= bounds.bottom + 1 &&
                                line.left >= 0 && line.right <= innerWidth)};
                        }""")
                        assert layout["lines"] and layout["fits"], (
                            "The complete selected identity must fit or wrap without clipping", layout)
                    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                    recognition.scroll_into_view_if_needed()
                    screenshot("finance-options")
                    recognition.get_by_role("button", name="Ghi nhận nghĩa vụ", exact=True).click()
                    expect(page.locator("#notice")).to_have_text("Đã lưu vào sổ đối soát thử.")
                    obligation = page.locator("#finance article").filter(has_text="Vật tư lựa chọn 061")
                    expect(obligation).to_contain_text("Nhà cung cấp phân trang 075")
                    expect(obligation).to_contain_text("Còn phải trả: 900")
                    before_history = len(requests)
                    obligation.get_by_text("Chứng từ đã ghi", exact=True).click()
                    expect(obligation).to_contain_text("Chưa có mục nào.")
                    assert len(reads_since(before_history)) == 1, reads_since(before_history)
                    assert reads_since(before_history)[0].endswith("/payments")

                    section("commercial-box")
                    settlement = page.locator("#commercial > details").filter(
                        has=page.get_by_text("Lập Quyết toán/hóa đơn", exact=True))
                    settlement.locator("summary").click()
                    acceptance_search = settlement.get_by_label("Tìm bản nghiệm thu đã duyệt", exact=True)
                    acceptance_search.fill("MAU-NT-061")
                    acceptance_search.press("Enter")
                    settlement.get_by_label("Bản nghiệm thu đã duyệt", exact=True).select_option(
                        label="Nghiệm thu lựa chọn 061 · Bản 1 · MAU-NT-061")
                    expect(page.locator(".workspace-content > .panel:visible")).to_have_count(1)
                    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                    assert not errors, errors
                    assert not outbound, outbound
                    print(f"PASS UI regressions Chromium {browser.version}: {width}x{height}")
            finally:
                server.shutdown()
                worker.join(timeout=3)


if __name__ == "__main__":
    executable = os.environ.get("CRM_CHROMIUM")
    with sync_playwright() as playwright:
        options = {"executable_path": executable} if executable else {}
        with playwright.chromium.launch(headless=True, **options) as chromium:
            exercise(chromium, 1440, 900, False)
            exercise(chromium, 390, 844, True)
