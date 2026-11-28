"""Playwright E2E for an isolated localhost CRM, using generated synthetic credentials."""
import importlib.util
import os
import re
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'pilot'))
import tempfile
import threading

from playwright.sync_api import sync_playwright, expect

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("sandbox", ROOT / "pilot/server.py")
P = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(P)

def exercise(browser, width, height, mobile):
    with tempfile.TemporaryDirectory() as tmp:
        db = Path(tmp) / "preview.sqlite"
        passwords = P.init(db)
        with P.Sandbox(db) as server:
            worker = threading.Thread(target=server.serve_forever, daemon=True)
            worker.start()
            try:
                with browser.new_context(viewport={"width": width, "height": height}, is_mobile=mobile,
                                         has_touch=mobile, locale="vi-VN") as ctx:
                    url = f"http://127.0.0.1:{server.server_port}"
                    page = ctx.new_page()
                    errors, outbound = [], []
                    page.on("pageerror", lambda err: errors.append(str(err)))
                    def allow_only_local(route):
                        if route.request.url.startswith(url + "/"):
                            route.continue_()
                        else:
                            outbound.append(route.request.url)
                            route.abort()
                    ctx.route("**/*", allow_only_local)

                    def click(name, area=page):
                        area.get_by_role("button", name=name, exact=True).click()
                    def label(name, value, area=page):
                        area.get_by_label(name, exact=True).fill(value)
                    def take(name, value, area=page):
                        select = area.get_by_label(name, exact=True)
                        if isinstance(value, dict):
                            select.select_option(**value)
                        else:
                            select.select_option(value)
                    def shown(text):
                        expect(page.get_by_text(text, exact=True).first).to_be_visible()
                    def login(user):
                        expect(page.locator("#login")).to_be_visible()
                        label("Tài khoản thử", user)
                        label("Mật khẩu sinh lúc khởi tạo", passwords[user])
                        click("Đăng nhập")
                        expect(page.locator("#tasks")).not_to_be_empty()
                        expect(page.locator("#inbox")).not_to_be_empty()
                    def details(name, area=page):
                        area.get_by_text(name, exact=True).click()
                    def card(container, title):
                        return page.locator(container).get_by_role("article").filter(has_text=title)

                    page.goto(url)
                    login("pm-a")
                    assign = page.locator("#assign-form")
                    label("Tên việc","Việc E2E",assign)
                    take("Người nhận","site-a",assign)
                    label("Hạn","2027-01-02",assign)
                    label("Phạm vi","Phạm vi mẫu",assign)
                    label("Tiêu chí hoàn thành","Ký nhận mẫu",assign)
                    click("Giao việc",assign)
                    shown("Đã giao việc.")
                    click("Đăng xuất")
                    login("site-a")
                    click("Công việc · Việc E2E · A · 2027-01-02")
                    task=card("#tasks","Việc E2E")
                    take("Trạng thái","done",task)
                    click("Cập nhật",task)
                    shown("Đã cập nhật.")
                    expect(page.locator("#inbox")).not_to_contain_text("Việc E2E")

                    details("Lập đề xuất mới")
                    draft=page.locator("#proposal-new")
                    label("Tên đề xuất","Vật tư E2E",draft)
                    label("Nhu cầu và căn cứ","Căn cứ mẫu lần một",draft)
                    label("Số tiền dự kiến (đồng)","900000",draft)
                    click("Tạo bản nháp",draft)
                    shown("Đã lưu.")
                    click("Gửi duyệt",page.locator("#proposal-detail"))
                    shown("Đã gửi quản lý duyệt.")
                    details("Lập đơn không kèm chi phí")
                    label("Tên đơn","Đi công tác E2E")
                    label("Mục đích","Kiểm tra mẫu")
                    label("Ngày công tác","2027-01-03")
                    click("Gửi đơn")
                    shown("Đã gửi đơn.")
                    click("Đăng xuất")
                    login("pm-a")
                    click("Đề xuất vật tư · Vật tư E2E · A · Chưa có hạn riêng")
                    proposal=page.locator("#proposal-detail")
                    label("Lý do quyết định (bắt buộc)","Bổ sung căn cứ mẫu",proposal)
                    click("Trả bổ sung",proposal)
                    shown("Đã trả bổ sung.")
                    travel=card("#office","Đi công tác E2E")
                    label("Lý do","Duyệt công tác mẫu",travel)
                    click("Duyệt đơn",travel)
                    shown("Đã lưu quyết định về đơn.")
                    details("Giao công văn")
                    label("Tên công văn","Công văn E2E")
                    label("Hạn xử lý","2027-01-04")
                    take("Người xử lý","site-a")
                    click("Giao xử lý")
                    shown("Đã giao công văn.")
                    click("Đăng xuất")
                    login("site-a")
                    click("Công văn · Công văn E2E · A · 2027-01-04")
                    click("Xác nhận đã xử lý",card("#office","Công văn E2E"))
                    shown("Đã đánh dấu công văn xử lý xong.")
                    click("Vật tư E2E · Trả bổ sung")
                    label("Nhu cầu và căn cứ","Căn cứ mẫu lần hai",proposal)
                    click("Gửi duyệt",proposal)
                    shown("Đã gửi quản lý duyệt.")
                    click("Đăng xuất")
                    login("pm-a")
                    click("Vật tư E2E · Chờ duyệt")
                    label("Lý do quyết định (bắt buộc)","Đủ căn cứ mẫu",proposal)
                    click("Duyệt đề xuất",proposal)
                    shown("Đã ghi nhận quyết định duyệt.")
                    history=proposal.locator("details")
                    expect(history).to_have_count(2)
                    history.nth(1).locator("summary").click()
                    expect(history.nth(1)).to_contain_text("Bổ sung căn cứ mẫu")
                    shown("Chưa ghi nhận nghĩa vụ nào.")
                    details("Thêm nhà cung cấp")
                    label("Nhà cung cấp mẫu","NCC E2E")
                    click("Lưu nhà cung cấp")
                    shown("Đã lưu vào sổ đối soát thử.")
                    details("Ghi nghĩa vụ theo bản được duyệt")
                    take("Bản duyệt",{"index":1})
                    take("Nhà cung cấp",{"label":"NCC E2E"})
                    click("Ghi nhận nghĩa vụ")
                    shown("Đã lưu vào sổ đối soát thử.")
                    for voucher, amount, balance in (("E2E-01","400000","500.000"),("E2E-02","500000","0")):
                        details("Ghi thực chi theo chứng từ")
                        label("Mã chứng từ thử",voucher)
                        label("Số thực chi (đồng)",amount)
                        click("Ghi nhận thực chi")
                        shown("Đã lưu vào sổ đối soát thử.")
                        expect(card("#finance","Vật tư E2E")).to_contain_text("Còn phải trả: "+balance)
                    page.reload()
                    expect(card("#finance","Vật tư E2E")).to_contain_text("E2E-02")

                    take("Lập phạm vi công việc","handover")
                    expect(page.get_by_label("Xem trước mẫu: Lập phạm vi công việc")).to_have_value(
                        re.compile("Bàn giao"))
                    expect(page.get_by_label("Xem trước mẫu: Rà soát hồ sơ")).not_to_have_value(re.compile("Vật tư E2E"))

                    click("Đăng xuất")
                    login("site-a")
                    details("Lập hồ sơ thanh toán mẫu")
                    label("Tên hồ sơ mẫu","Hồ sơ thanh toán E2E")
                    label("Mã hóa đơn thử (MAU-…)","MAU-HD-E2E")
                    label("Mã kỳ thử (MAU-…)","MAU-KY-E2E")
                    label("Hạn hồ sơ","2027-01-06")
                    click("Gửi rà soát kỹ thuật")
                    shown("Đã gửi hồ sơ thanh toán mẫu.")
                    for actor, decision in (("pm-a","Xác nhận rà soát kỹ thuật"),
                                            ("finance-a","Xác nhận kiểm tra tài chính"),
                                            ("director-a","Phê duyệt hồ sơ"),
                                            ("archive-a","Xác nhận hoàn thành")):
                        click("Đăng xuất")
                        login(actor)
                        click("Hồ sơ thanh toán · Hồ sơ thanh toán E2E · A · 2027-01-06")
                        flow=card("#payment-cases","Hồ sơ thanh toán E2E")
                        if actor=="archive-a":
                            expect(flow).to_contain_text("Đã phê duyệt, chưa hoàn thành")
                        label("Căn cứ xử lý","Căn cứ thử E2E",flow)
                        click(decision,flow)
                        shown("Đã ghi nhận bước xử lý.")
                    expect(card("#payment-cases","Hồ sơ thanh toán E2E")).to_contain_text("Hoàn thành")

                    click("Đăng xuất")
                    login("site-a")
                    details("Lập hồ sơ kỹ thuật")
                    label("Tên hồ sơ kỹ thuật","Hồ sơ kỹ thuật E2E")
                    take("Loại hồ sơ kỹ thuật","acceptance")
                    label("Hạn hồ sơ kỹ thuật","2027-01-07")
                    label("Mã bản kỹ thuật thử (MAU-…)","MAU-KT-E2E-1")
                    label("Phạm vi kỹ thuật","Nghiệm thu mẫu")
                    label("Bằng chứng mô phỏng","Minh chứng v1")
                    click("Trình hồ sơ kỹ thuật")
                    shown("Đã trình hồ sơ kỹ thuật.")
                    click("Đăng xuất")
                    login("pm-a")
                    click("Hồ sơ kỹ thuật · Hồ sơ kỹ thuật E2E · A · 2027-01-07")
                    tech=card("#technical","Hồ sơ kỹ thuật E2E")
                    label("Lý do xét kỹ thuật","Bổ sung minh chứng",tech)
                    click("Trả bổ sung kỹ thuật",tech)
                    shown("Đã cập nhật hồ sơ kỹ thuật.")
                    click("Đăng xuất")
                    login("site-a")
                    click("Hồ sơ kỹ thuật · Hồ sơ kỹ thuật E2E · A · 2027-01-07")
                    label("Mã bản kỹ thuật thử (MAU-…)","MAU-KT-E2E-2",tech)
                    label("Bằng chứng mô phỏng","Minh chứng v2",tech)
                    click("Trình lại hồ sơ kỹ thuật",tech)
                    shown("Đã cập nhật hồ sơ kỹ thuật.")
                    click("Đăng xuất")
                    login("pm-a")
                    label("Lý do xét kỹ thuật","Đủ minh chứng",tech)
                    click("Duyệt hồ sơ kỹ thuật",tech)
                    shown("Đã cập nhật hồ sơ kỹ thuật.")
                    details("Bản 1 · MAU-KT-E2E-1",tech)
                    expect(tech).to_contain_text("Bổ sung minh chứng")
                    expect(tech).to_contain_text("Đủ minh chứng")
                    expect(tech).to_contain_text("Minh chứng v1")
                    expect(tech).to_contain_text("Minh chứng v2")

                    click("Đăng xuất")
                    login("site-b")
                    expect(page.locator("#project")).to_have_value("B")
                    expect(page.locator("#inbox")).to_have_text("Không có mục cần xử lý.")
                    expect(page.locator("#finance-box")).to_be_hidden()
                    assert not page.locator("#desk").get_by_text("Vật tư E2E", exact=True).count()
                    assert not page.locator("#technical").get_by_text("Hồ sơ kỹ thuật E2E", exact=True).count()
                    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                    assert not errors, errors
                    assert not outbound, outbound
                    print(f"PASS Chromium {browser.version}: {width}x{height} ({'mobile viewport' if mobile else 'desktop'})")
            finally:
                server.shutdown()
                worker.join(timeout=3)

if __name__ == "__main__":
    executable=os.environ.get("CRM_CHROMIUM")
    with sync_playwright() as pw:
        kwargs={"executable_path":executable} if executable else {}
        with pw.chromium.launch(headless=True, **kwargs) as browser:
            exercise(browser, 1440, 900, False)
            exercise(browser, 390, 844, True)
