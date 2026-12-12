"""Daily field diary journeys in desktop and mobile Chromium viewports."""
from uuid import uuid4

from playwright.sync_api import expect

from test_postgres_browser_app import BrowserFixture, VIEWPORTS


class DiaryBrowserTests(BrowserFixture):
    def setUp(self):
        super().setUp()
        self.path = self.path.removesuffix('/materials') + '/diary'
        manager = self.user(self.manager)
        boq = self.path.removesuffix('/diary') + '/boq'
        status, result = self.http(manager, 'POST', boq, {
            'key': str(uuid4()), 'base_version': 0, 'rows': [
                {'code': 'MONG', 'parent_code': '', 'name': 'Móng mẫu', 'unit': 'm3',
                 'quantity': '10.125', 'rate_vnd': '1000'}]})
        self.assertEqual(201, status, result)
        status, detail = self.http(manager, 'GET', boq + '/1')
        self.assertEqual(200, status, detail)
        self.work_item = str(uuid4())
        status, receipt = self.http(manager, 'POST', self.path.removesuffix('/diary') + '/schedule', {
            'key': str(uuid4()), 'base_revision': 0, 'boq_version': 1, 'items': [
                {'id': self.work_item, 'title': 'Đổ bê tông móng', 'kind': 'task',
                 'boq_item_id': detail['items'][0]['id'], 'predecessor_ids': [],
                 'start_on': '2026-12-01', 'finish_on': '2026-12-31'}]})
        self.assertEqual(201, status, receipt)

    def open_diary(self, page, account):
        self.browser_login(page, account)
        page.locator('#open-diary').click()
        expect(page.locator('#workspace')).to_be_visible()
        expect(page.locator('#context')).to_have_text('Công trường A · Mẫu')

    def fill_new_day(self, page, day, crew="Tổ móng A", work="Đổ bê tông móng trục A"):
        page.locator('#new').click()
        expect(page.locator('#editor')).to_be_visible()
        page.locator('#diary-date').fill(day)
        page.locator('#schedule-item').select_option(self.work_item)
        page.locator('#crew').fill(crew)
        page.locator('#work-done').fill(work)
        page.locator('#weather').select_option('rain')
        page.locator('#temperature').fill('27')
        page.locator('#conditions').fill('Mưa nhẹ cuối buổi')
        first = page.locator('#labor-rows fieldset').first
        first.locator('[name=trade]').fill('Thợ chính')
        first.locator('[name=workers]').fill('4')
        first.locator('[name=hours]').fill('8')
        page.locator('#add-labor').click()
        second = page.locator('#labor-rows fieldset').nth(1)
        second.locator('[name=trade]').fill('Phụ hồ')
        second.locator('[name=workers]').fill('3')
        second.locator('[name=hours]').fill('7.5')
        page.locator('#add-material').click()
        material = page.locator('#material-rows fieldset').first
        material.locator('[name=name]').fill('Bê tông tươi')
        material.locator('[name=unit]').select_option('m3')
        material.locator('[name=quantity]').fill('20.000')
        page.locator('#save').click()
        expect(page.locator('#day-heading')).to_contain_text(f'Ngày {"/".join(reversed(day.split("-")))}')
        expect(page.locator('#day-state')).to_have_text('Nháp')
        expect(page.locator('#day-content')).to_contain_text('Bê tông tươi · 20.000 m³')
        expect(page.locator('#day-content')).to_contain_text('Thợ chính · 4 người · 8.00 giờ')

    def test_mobile_capture_and_desktop_review_reopen_correction_on_both_viewports(self):
        with self.chromium() as browser:
            for index, viewport in enumerate(VIEWPORTS):
                day = ('2026-12-02', '2026-12-03')[index]
                with self.subTest(viewport=viewport), browser.new_context(viewport=viewport) as author_context, browser.new_context(viewport=viewport) as manager_context:
                    author, manager = author_context.new_page(), manager_context.new_page()
                    self.open_diary(author, self.author)
                    self.fill_new_day(author, day)
                    self.assertTrue(author.evaluate('document.documentElement.scrollWidth <= innerWidth'))
                    author.locator('#submit').click()
                    expect(author.locator('#day-state')).to_have_text('Đã trình')
                    expect(author.locator('#editor')).to_be_hidden()
                    author.locator('#reload').click()
                    expect(author.locator('#day-state')).to_have_text('Đã trình')
                    self.open_diary(manager, self.manager)
                    manager.locator('#days button').first.click()
                    expect(manager.locator('#day-state')).to_have_text('Đã trình')
                    expect(manager.locator('#approve')).to_be_visible()
                    manager.locator('#decision-note').fill('Đã đối chiếu hiện trường')
                    manager.locator('#approve').click()
                    expect(manager.locator('#day-state')).to_have_text('Đã duyệt')
                    expect(manager.locator('#reopen')).to_be_visible()
                    manager.locator('#decision-note').fill('Bổ sung nhân công ca chiều')
                    manager.locator('#reopen').click()
                    expect(manager.locator('#day-state')).to_have_text('Mở lại')
                    author.locator('#reload').click()
                    expect(author.locator('#editor')).to_be_visible()
                    author.locator('#work-done').fill('Đổ bê tông móng trục A và vệ sinh')
                    author.locator('#add-labor').click()
                    third = author.locator('#labor-rows fieldset').nth(2)
                    third.locator('[name=trade]').fill('Thợ vệ sinh')
                    third.locator('[name=workers]').fill('2')
                    third.locator('[name=hours]').fill('4')
                    author.locator('#save').click()
                    expect(author.locator('#day-heading')).to_contain_text('bản 2')
                    expect(author.locator('#day-content')).to_contain_text('Thợ vệ sinh')
                    author.locator('#revision').fill('1')
                    author.locator('#revision-picker button').click()
                    expect(author.locator('#day-heading')).to_contain_text('bản 1')
                    expect(author.locator('#day-content')).not_to_contain_text('Thợ vệ sinh')
                    expect(author.locator('#day-content')).to_contain_text('Thợ chính · 4 người · 8.00 giờ')
                    expect(author.locator('#editor')).to_be_hidden()
                    author.locator('#revision').fill('2')
                    author.locator('#revision-picker button').click()
                    expect(author.locator('#editor')).to_be_visible()
                    author.locator('#submit').click()
                    expect(author.locator('#day-state')).to_have_text('Đã trình')
                    manager.locator('#reload').click()
                    expect(manager.locator('#approve')).to_be_visible()
                    manager.locator('#decision-note').fill('Duyệt bản bổ sung')
                    manager.locator('#approve').click()
                    expect(manager.locator('#day-state')).to_have_text('Đã duyệt')
                    expect(manager.locator('#history')).to_contain_text('Bản 1 · Duyệt')
                    expect(manager.locator('#history')).to_contain_text('Bản 2 · Duyệt')
                    self.assertTrue(manager.evaluate('document.documentElement.scrollWidth <= innerWidth'))

    def test_older_history_preserves_draft_and_historical_selection(self):
        member = self.user(self.author)
        for n in range(21):
            draft = dict(action="save", key=str(uuid4()), diary_date="2026-12-02",
                         base_revision=n, version=n, schedule_item_id=self.work_item,
                         crew="Tổ A", work_done=f"Bản {n + 1}", weather="sunny", temperature_c=28,
                         conditions_note=None, labor=[], materials=[])
            self.assertEqual(201, self.http(member, "POST", self.path, draft)[0])
        with self.chromium() as browser:
            for viewport in VIEWPORTS:
                with self.subTest(viewport=viewport), browser.new_context(viewport=viewport) as context:
                    page = context.new_page()
                    self.open_diary(page, self.author)
                    history = page.locator("#history li")
                    older = page.locator("#older-history")
                    expect(history).to_have_count(20)
                    page.locator("#work-done").fill("Đang sửa")
                    older.click()
                    expect(history).to_have_count(21)
                    expect(history.last).to_have_attribute("data-version", "1")
                    expect(older).to_be_hidden()
                    expect(page.locator("#work-done")).to_have_value("Đang sửa")
                    page.locator("#revision").fill("1")
                    page.locator("#revision-picker button").click()
                    expect(history).to_have_count(20)
                    older.click()
                    expect(history).to_have_count(21)
                    expect(page.locator("#revision")).to_have_value("1")
                    expect(page.locator("#day-heading")).to_contain_text("bản 1")
                    expect(page.locator("#editor")).to_be_hidden()
                    expect(page.locator("#decision")).to_be_hidden()

    def test_lost_receipt_retries_the_same_day_command_once(self):
        with self.chromium() as browser, browser.new_context(viewport=VIEWPORTS[1]) as context:
            page = context.new_page()
            self.open_diary(page, self.author)
            page.locator('#new').click()
            page.locator('#diary-date').fill('2026-12-02')
            page.locator('#schedule-item').select_option(self.work_item)
            page.locator('#crew').fill('Tổ thử lại')
            page.locator('#work-done').fill('Công việc thử lại')
            attempts = []

            def lose_first(route):
                if route.request.method != 'POST':
                    route.continue_()
                    return
                attempts.append(route.request.post_data_json)
                result = route.fetch()
                if len(attempts) == 1:
                    route.abort()
                else:
                    route.fulfill(response=result)

            page.route(self.primary + self.path, lose_first)
            page.locator('#save').click()
            expect(page.locator('#retry')).to_be_visible()
            page.locator('#retry').click()
            expect(page.locator('#day-heading')).to_contain_text('02/12/2026')
            self.assertEqual(2, len(attempts))
            self.assertEqual(attempts[0], attempts[1])
            self.assertEqual(1, self.db.execute(
                "SELECT count(*) AS n FROM diary_days WHERE diary_date='2026-12-02'").fetchone()['n'])

    def test_historical_revision_hides_decision_controls_and_restores_only_at_current(self):
        manager = self.user(self.manager)
        member = self.user(self.author)
        draft = dict(action="save", key=str(uuid4()), diary_date="2026-12-02", base_revision=0,
                     version=0,
                     schedule_item_id=self.work_item, crew="Tổ móng A", work_done="Bản một",
                     weather="sunny", temperature_c=28, conditions_note=None,
                     labor=[], materials=[])
        self.assertEqual(201, self.http(member, "POST", self.path, draft)[0])
        self.assertEqual(200, self.http(member, "POST", self.path, dict(
            action="submit", key=str(uuid4()), diary_date="2026-12-02", revision=1, version=1))[0])
        self.assertEqual(200, self.http(manager, "POST", self.path, dict(
            action="approve", key=str(uuid4()), diary_date="2026-12-02", revision=1,
            version=2, note="Duyệt bản một"))[0])
        self.assertEqual(200, self.http(manager, "POST", self.path, dict(
            action="reopen", key=str(uuid4()), diary_date="2026-12-02", revision=1,
            version=3, reason="Bổ sung bản hai"))[0])
        self.assertEqual(201, self.http(member, "POST", self.path,
                                        draft | {"key": str(uuid4()), "base_revision": 1,
                                                 "version": 4,
                                                 "work_done": "Bản hai"})[0])
        self.assertEqual(200, self.http(member, "POST", self.path, dict(
            action="submit", key=str(uuid4()), diary_date="2026-12-02", revision=2,
            version=5))[0])
        with self.chromium() as browser, browser.new_context(viewport=VIEWPORTS[0]) as context:
            page = context.new_page()
            self.open_diary(page, self.manager)
            page.locator("#days button").first.click()
            expect(page.locator("#day-heading")).to_contain_text("bản 2")
            expect(page.locator("#decision")).to_be_visible()
            expect(page.locator("#approve")).to_be_visible()
            page.locator("#revision").fill("1")
            page.locator("#revision-picker button").click()
            expect(page.locator("#day-heading")).to_contain_text("bản 1")
            expect(page.locator("#decision")).to_be_hidden()
            expect(page.locator("#approve")).to_be_hidden()
            expect(page.locator("#reopen")).to_be_hidden()
            expect(page.locator("#editor")).to_be_hidden()
            page.locator("#revision").fill("2")
            page.locator("#revision-picker button").click()
            expect(page.locator("#day-heading")).to_contain_text("bản 2")
            expect(page.locator("#decision")).to_be_visible()
            expect(page.locator("#approve")).to_be_visible()

    def test_membership_revocation_clears_diary_workspace(self):
        with self.chromium() as browser, browser.new_context(viewport=VIEWPORTS[1]) as context:
            page = context.new_page()
            self.open_diary(page, self.author)
            self.fill_new_day(page, '2026-12-02')
            expect(page.locator('#day-content')).to_contain_text('Đổ bê tông móng trục A')
            self.db.execute('DELETE FROM project_members WHERE account_id=%s', (self.author['account'],))
            page.locator('#reload').click()
            expect(page.locator('#workspace')).to_be_hidden()
            expect(page.locator('#account')).to_be_empty()
            expect(page.locator('#days')).to_be_empty()
            expect(page.locator('#day-content')).to_be_empty()
            expect(page.locator('#editor')).to_be_hidden()
