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
import sys
import tempfile
import threading
import time

from playwright.sync_api import expect, sync_playwright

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


def exercise(browser, width, height, mobile):
    with tempfile.TemporaryDirectory() as temporary:
        path = Path(temporary) / "ui-regression.sqlite"
        passwords = seed(path)
        with P.Sandbox(path) as server:
            worker = threading.Thread(target=server.serve_forever, daemon=True)
            worker.start()
            try:
                url = f"http://127.0.0.1:{server.server_port}"
                with browser.new_context(viewport={"width": width, "height": height},
                                         is_mobile=mobile, has_touch=mobile, locale="vi-VN",
                                         timezone_id="America/Los_Angeles") as context:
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

                    def ready(project="A"):
                        expect(page.locator("#desk")).to_be_visible()
                        expect(page.locator("#project")).to_have_value(project)
                        expect(page.locator("#tasks")).not_to_be_empty()
                        expect(page.locator("#load-state")).to_be_hidden()
                        expect(page.locator(".workspace-content > .panel:visible")).to_have_count(1)

                    def section(name):
                        if mobile:
                            page.locator("#section-switcher").select_option(name)
                        else:
                            page.locator('[data-section="' + name + '"]').click()
                        expect(page.locator("#" + name)).to_be_visible()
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
                    login()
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
                    task.get_by_role("button", name="Cập nhật", exact=True).click()
                    expect(page.locator("#notice")).to_have_text("Đã cập nhật.")
                    expect(task.get_by_label("Trạng thái", exact=True)).to_have_value("blocked")
                    expect(new_proposal.get_by_label("Tên đề xuất", exact=True)).to_have_value("Nháp vật tư chưa gửi")
                    expect(new_proposal.get_by_label("Nhu cầu và căn cứ", exact=True)).to_have_value("Căn cứ còn đang soạn")
                    expect(new_proposal_details).to_have_js_property("open", True)
                    expect(technical_draft.get_by_label("Tên hồ sơ kỹ thuật", exact=True)).to_have_value("Hồ sơ đang soạn")
                    expect(technical_draft).to_have_js_property("open", True)
                    expect(page.locator("#assign-form").get_by_label("Tên việc", exact=True)).to_have_value("Giao việc đang soạn")
                    expect(proposal_detail.get_by_label("Lý do quyết định (bắt buộc)", exact=True)).to_have_value("Ý kiến chưa gửi")
                    section("proposals-box")
                    page.get_by_role("button", name="Nháp đề xuất của quản lý · Nháp", exact=True).click()
                    expect(proposal_detail.get_by_label("Tên đề xuất", exact=True)).to_have_value("Nháp đang sửa chưa lưu")

                    # These drafts are temporary and tied to the current project
                    # and session; they must not leak across either boundary.
                    page.locator("#project").select_option("B")
                    ready("B")
                    expect(page.locator('[data-section="finance-box"]')).to_have_js_property("hidden", True)
                    expect(page.locator('#section-switcher option[value="finance-box"]')).to_have_count(0)
                    expect(page.locator("#finance-box")).to_be_hidden()
                    page.locator("#project").select_option("A")
                    ready()
                    expect(new_proposal.get_by_label("Tên đề xuất", exact=True)).to_have_value("")
                    expect(page.locator("#assign-form").get_by_label("Tên việc", exact=True)).to_have_value("")
                    expect(proposal_detail).to_be_empty()
                    expect(new_proposal_details).to_have_js_property("open", False)
                    expect(technical_draft.get_by_label("Tên hồ sơ kỹ thuật", exact=True)).to_have_value("")
                    section("proposals-box")
                    new_proposal_details.locator("summary").click()
                    new_proposal.get_by_label("Tên đề xuất", exact=True).fill("Nháp trước khi đăng xuất")
                    section("tasks-box")
                    page.locator("#assign-form").get_by_label("Tên việc", exact=True).fill("Việc trước khi đăng xuất")
                    page.get_by_role("button", name="Đăng xuất", exact=True).click()
                    login()
                    expect(new_proposal.get_by_label("Tên đề xuất", exact=True)).to_have_value("")
                    expect(page.locator("#assign-form").get_by_label("Tên việc", exact=True)).to_have_value("")
                    expect(new_proposal_details).to_have_js_property("open", False)

                    # A response that is not JSON produces a retryable load error;
                    # retrying restores current project content without a reload.
                    page.route("**/api/projects/A/tasks", lambda route: route.fulfill(
                        status=503, content_type="text/html", body="<h1>Temporarily unavailable</h1>"), times=1)
                    project_reload()
                    expect(page.locator("#retry-load")).to_be_visible()
                    page.locator("#retry-load").click()
                    ready()
                    expect(page.locator("#tasks article")).to_have_count(5)

                    # An older project request may fail after the user has already
                    # selected another project. It must not erase that newer view.
                    held = []
                    page.route("**/api/projects/A/tasks", lambda route: held.append(route), times=1)
                    project_reload()
                    wait_held(page, held)
                    page.locator("#project").select_option("B")
                    ready("B")
                    held.pop().fulfill(status=401, content_type="application/json",
                                       body=json.dumps({"error": "OLD PROJECT RESPONSE"}))
                    page.wait_for_timeout(50)
                    ready("B")
                    expect(page.locator("#notice")).not_to_contain_text("OLD PROJECT RESPONSE")

                    # A current 401 is different: the private workspace must be
                    # cleared and the user returned to the login form.
                    page.route("**/api/projects/B/tasks", lambda route: route.fulfill(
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
                    delayed_identity.pop().fulfill(status=200, content_type="application/json",
                                                   body=json.dumps({"user": "pm-a", "name": "Quản lý A"}))
                    page.wait_for_timeout(50)
                    ready("B")
                    expect(page.locator("#identity")).to_have_text("Hiện trường B")
                    expect(page.locator("#finance-box")).to_be_hidden()
                    expect(page.locator("#inbox button")).to_have_count(0)
                    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                    screenshot("worker")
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
