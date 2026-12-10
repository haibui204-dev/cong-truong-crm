"""Synthetic schedule journeys in desktop and mobile Chromium viewports."""
from uuid import uuid4

from playwright.sync_api import expect

from test_postgres_browser_app import BrowserFixture, VIEWPORTS


class ScheduleBrowserTests(BrowserFixture):
    def setUp(self):
        super().setUp()
        self.path = self.path.removesuffix('/materials') + '/schedule'
        manager = self.user(self.manager)
        boq = self.path.removesuffix('/schedule') + '/boq'
        payload = {'key': str(uuid4()), 'base_version': 0, 'rows': [
            {'code': 'MONG', 'parent_code': '', 'name': 'Móng mẫu', 'unit': 'm3',
             'quantity': '1.000', 'rate_vnd': '1000'}]}
        status, result = self.http(manager, 'POST', boq, payload)
        self.assertEqual(201, status, result)

    def open_schedule(self, page, account):
        self.browser_login(page, account)
        page.locator('#open-schedule').click()
        expect(page.locator('#workspace')).to_be_visible()
        expect(page.locator('#context')).to_have_text('Công trường A · Mẫu')

    def test_create_revise_and_review_baseline_on_desktop_and_mobile(self):
        with self.chromium() as browser:
            for index, viewport in enumerate(VIEWPORTS):
                with self.subTest(viewport=viewport), browser.new_context(viewport=viewport) as manager_context, browser.new_context(viewport=viewport) as member_context:
                    manager, member = manager_context.new_page(), member_context.new_page()
                    self.open_schedule(manager, self.manager)
                    expect(manager.locator('#account')).to_have_text('Quản lý A')
                    if index == 0:
                        row = manager.locator('#edit-rows fieldset').nth(0)
                        row.locator('[name=title]').fill('Thi công móng')
                        row.locator('[name=boq_item_id]').select_option(label='MONG · Móng mẫu')
                        row.locator('[name=start_on]').fill('2026-12-01')
                        row.locator('[name=finish_on]').fill('2026-12-03')
                        manager.locator('#add-row').click()
                        milestone = manager.locator('#edit-rows fieldset').nth(1)
                        milestone.locator('[name=title]').fill('Nghiệm thu móng')
                        milestone.locator('[name=kind]').select_option('milestone')
                        milestone.locator('[name=predecessors]').fill('1')
                        milestone.locator('[name=start_on]').fill('2026-12-03')
                        milestone.locator('[name=finish_on]').fill('2026-12-03')
                        manager.locator('#submit').click()
                        expect(manager.locator('#summary')).to_contain_text('Phiên bản 1')
                    row = manager.locator('#edit-rows fieldset').nth(0)
                    milestone = manager.locator('#edit-rows fieldset').nth(1)
                    finish = f'2026-12-0{4 + index}'
                    row.locator('[name=finish_on]').fill(finish)
                    milestone.locator('[name=start_on]').fill(finish)
                    milestone.locator('[name=finish_on]').fill(finish)
                    manager.locator('#submit').click()
                    expect(manager.locator('#summary')).to_contain_text(f'Phiên bản {index + 2}')
                    expect(manager.locator('#chart')).to_contain_text('Phụ thuộc: Thi công móng')
                    expect(manager.locator('#chart')).to_contain_text('BoQ: MONG')
                    expect(manager.locator('#chart')).to_contain_text('Gốc: 2026-12-01 → 2026-12-03')
                    expect(manager.locator('#timeline time').first).to_have_text('2026-12-01')
                    expect(manager.locator('#timeline time').last).to_have_text(finish)
                    expect(manager.locator('.schedule-key')).to_contain_text('Kế hoạch gốc')
                    expect(manager.locator('.schedule-key')).to_contain_text('Bản đang xem')
                    expect(manager.locator('.schedule-dependency')).to_have_text('Phụ thuộc: Thi công móng')
                    task = manager.locator('#chart article').first
                    task_widths = task.locator('.schedule-mark.task').evaluate_all(
                        'marks => marks.map(mark => parseFloat(mark.style.width))')
                    self.assertGreater(task_widths[0], task_widths[1])
                    marker = manager.locator('.schedule-mark.selected.milestone')
                    self.assertNotEqual('none', marker.evaluate('mark => getComputedStyle(mark).transform'))
                    marker_positions = manager.locator('.schedule-mark.milestone').evaluate_all(
                        'marks => marks.map(mark => parseFloat(mark.style.left))')
                    self.assertGreater(marker_positions[0], marker_positions[1])
                    self.assertTrue(manager.evaluate('document.documentElement.scrollWidth <= innerWidth'))
                    self.open_schedule(member, self.author)
                    expect(member.locator('#editor')).to_be_hidden()
                    expect(member.locator('#chart')).to_contain_text('Nghiệm thu móng · Mốc')
                    member.locator('#revision').fill('1')
                    member.locator('#revision-picker button').click()
                    expect(member.locator('#summary')).to_contain_text('Phiên bản 1')
                    expect(member.locator('#chart')).to_contain_text('Bản đang xem: 2026-12-01 → 2026-12-03')
                    self.assertTrue(member.evaluate('document.documentElement.scrollWidth <= innerWidth'))

    def test_lost_receipt_retries_same_command_once(self):
        with self.chromium() as browser, browser.new_context(viewport=VIEWPORTS[1]) as context:
            page = context.new_page()
            self.open_schedule(page, self.manager)
            row = page.locator('#edit-rows fieldset').first
            row.locator('[name=title]').fill('Công việc thử lại')
            row.locator('[name=start_on]').fill('2026-12-01')
            row.locator('[name=finish_on]').fill('2026-12-02')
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
            page.locator('#submit').click()
            expect(page.locator('#retry')).to_be_visible()
            page.locator('#retry').click()
            expect(page.locator('#summary')).to_contain_text('Phiên bản 1')
            self.assertEqual(2, len(attempts))
            self.assertEqual(attempts[0], attempts[1])
            expect(page.locator('#chart')).to_contain_text('Công việc thử lại')

    def test_lost_request_then_stale_retry_restores_conflict_controls(self):
        with self.chromium() as browser, browser.new_context(viewport=VIEWPORTS[1]) as context:
            page = context.new_page()
            self.open_schedule(page, self.manager)
            row = page.locator('#edit-rows fieldset').first
            row.locator('[name=title]').fill('Kế hoạch chưa gửi')
            row.locator('[name=start_on]').fill('2026-12-01')
            row.locator('[name=finish_on]').fill('2026-12-02')
            attempts = []

            def abort_first(route):
                if route.request.method == 'POST':
                    attempts.append(route.request.post_data_json)
                    if len(attempts) == 1:
                        route.abort()
                        return
                route.continue_()

            page.route(self.primary + self.path, abort_first)
            page.locator('#submit').click()
            expect(page.locator('#retry')).to_be_visible()
            self.db.execute("UPDATE project_members SET role='manager' WHERE account_id=%s", (self.author['account'],))
            second_manager = self.user(self.author)
            competing = attempts[0] | {'key': str(uuid4()), 'items': [
                attempts[0]['items'][0] | {'title': 'Kế hoạch đã lưu'}]}
            status, receipt = self.http(second_manager, 'POST', self.path, competing, base=self.replica)
            self.assertEqual(201, status, receipt)
            page.locator('#retry').click()
            expect(page.locator('#retry-panel')).to_be_hidden()
            expect(page.locator('#conflict')).to_be_visible()
            self.assertEqual([attempts[0], attempts[0]], attempts)
            page.locator('#latest').click()
            expect(page.locator('#summary')).to_contain_text('Phiên bản 1 / 1')
            expect(page.locator('#chart')).to_contain_text('Kế hoạch đã lưu')
            expect(row.locator('[name=title]')).to_have_value('Kế hoạch chưa gửi')
            expect(page.locator('#submit')).to_be_disabled()
            page.locator('#reload').click()
            expect(page.locator('#submit')).to_be_enabled()

    def test_membership_revocation_clears_schedule(self):
        with self.chromium() as browser, browser.new_context(viewport=VIEWPORTS[1]) as context:
            page = context.new_page()
            self.open_schedule(page, self.manager)
            page.locator('[name=title]').fill('Nội dung riêng')
            page.locator('[name=start_on]').fill('2026-12-01')
            page.locator('[name=finish_on]').fill('2026-12-02')
            page.locator('#submit').click()
            expect(page.locator('#chart')).to_contain_text('Nội dung riêng')
            expect(page.locator('#timeline time').first).to_be_visible()
            self.db.execute('DELETE FROM project_members WHERE account_id=%s', (self.manager['account'],))
            page.locator('#reload').click()
            expect(page.locator('#workspace')).to_be_hidden()
            expect(page.locator('#account')).to_be_empty()
            expect(page.locator('#edit-rows')).to_be_empty()
            expect(page.locator('#chart')).to_be_empty()
            expect(page.locator('#timeline')).to_be_empty()
            expect(page.locator('#schedule-plot')).to_be_hidden()
