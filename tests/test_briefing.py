"""Browser regression tests. Run with python tests/test_briefing.py (Playwright + Chromium)."""
import os
from pathlib import Path
import shutil
import unittest

from playwright.sync_api import expect, sync_playwright


PAGE_URL = "http://127.0.0.1:3031/briefing/"
APP = (Path(__file__).resolve().parents[1] / "index.html").read_text()
DRIVE_FIXTURE = """
    async function gas(action, options={}) {
      window.qaCalls.push(action);
      if(action === "listProjects") {
        if(window.qaList === "offline") throw new Error("Offline");
        const row = {projectId:"qa-drive",projectName:"검토 현장",revision:4,updatedAt:"2026-10-12T00:00:00Z"};
        return {projects:window.qaList === "listed" ? [row] : [], truncated:window.qaList === "partial"};
      }
      if(action === "loadProject" && window.qaList === "listed")
        return {project:{projectId:"qa-drive",projectName:"검토 현장",revision:4},revision:4};
      throw new Error("Unexpected fixture request: "+action);
    }
    function unusedGas(action,options={}){"""


class BriefingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.playwright = sync_playwright().start()
        executable = os.environ.get("CHROMIUM_PATH") or shutil.which("chromium")
        cls.browser = cls.playwright.chromium.launch(executable_path=executable)

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.playwright.stop()

    def setUp(self):
        self.context = self.browser.new_context(viewport={"width": 1440, "height": 900}, reduced_motion="reduce")
        self.addCleanup(self.context.close)

    def serve(self, cloud=False):
        source = APP
        if cloud:
            self.assertEqual(APP.count("function gas(action,options={}){"), 1)
            source = APP.replace("function gas(action,options={}){", DRIVE_FIXTURE)
            self.context.add_init_script("""
                window.qaList='listed'; window.qaCalls=[];
                const url='https://script.google.com/macros/s/QA/exec';
                localStorage.setItem('hwarim-studio-gas-url',url);
                localStorage.setItem('hwarim-studio-login:'+url,JSON.stringify({url,key:'qa-test',verified:true}));
            """)
        self.context.route("**/*", lambda route: route.fulfill(body=source, content_type="text/html")
                           if route.request.url == PAGE_URL else route.abort())

    def page(self):
        page = self.context.new_page()
        page.on("dialog", lambda dialog: dialog.accept("A탭 수정") if dialog.type == "prompt" else dialog.accept())
        page.goto(PAGE_URL)
        return page

    def new_project(self):
        page = self.page()
        page.locator("#uLibraryNew").click()
        page.locator("#newProjectName").fill("검토 현장")
        page.locator("#createBlankProjectBtn").click()
        expect(page.locator("#uLibrary")).to_be_hidden()
        return page

    def test_two_tabs_keep_both_edits_and_reuse_conflict_copy(self):
        self.serve()
        a = self.new_project()
        a.locator("#uSaveProject").click()
        a.wait_for_function("JSON.parse(localStorage.getItem('hwarim-local-project')||'{}').localSavedAt")
        b = self.page()
        b.locator("button[data-library-open]").click()
        b.locator("#uPresentExit").click()
        a.locator("#uRenameProject").click()
        a.locator("#uSaveProject").click()
        a.wait_for_function("JSON.parse(localStorage.getItem('hwarim-local-project')||'{}').projectName==='A탭 수정'")
        b.locator("#uAddPageTop").click()
        b.locator('[data-u-page-type="ppt"]').click()
        b.locator("#uSaveProject").click()
        expect(b.locator("#uProjectName")).to_have_text("검토 현장 · 동시 편집 보관본")
        b.locator("#uSaveProject").click()
        b.locator("#uLibraryBtn").click()
        items = b.locator('#uLibraryGrid article[data-library-source="local"]')
        expect(items).to_have_count(2)
        expect(items.filter(has_text="A탭 수정")).to_contain_text("4페이지")
        expect(items.filter(has_text="동시 편집 보관본")).to_contain_text("5페이지")

    def test_catalog_distinguishes_offline_partial_and_removed_project(self):
        self.serve(cloud=True)
        page = self.page()
        card = page.locator("#uLibraryGrid article")
        expect(card).to_contain_text("전체 자료 동기화됨")
        for status, text in [("offline", "최신 미확인"), ("partial", "원본 상태 미확인"), ("removed", "목록에서 제외됨")]:
            page.evaluate("status => window.qaList=status", status)
            page.locator("#uLibraryRefresh").click()
            expect(card).to_contain_text(text)
            expect(card).not_to_contain_text("전체 자료 동기화됨")
        expect(card).to_have_attribute("data-library-source", "cached")
        expect(card).to_contain_text("마지막 동기화")
        expect(page.locator("#uSyncStatus")).to_contain_text("0개 프로젝트")
        count = page.evaluate("qaCalls.length")
        card.locator("button[data-library-open]").click()
        expect(page.locator("#uLibrary")).to_be_hidden()
        self.assertEqual(page.locator("#uStorageTarget").input_value(), "local")
        self.assertEqual(page.evaluate("qaCalls.slice("+str(count)+")"), [])
        page.locator("#uPresentProjects").click()
        expect(card).to_have_attribute("data-library-source", "cached")

    def test_tab_moves_focus_and_wide_view_has_its_own_shortcut(self):
        self.serve()
        page = self.new_project()
        button = page.locator("#uLibraryBtn")
        button.focus()
        page.keyboard.press("Tab")
        expect(button).not_to_be_focused()
        page.keyboard.press("Shift+Tab")
        expect(button).to_be_focused()
        page.keyboard.press("Alt+Shift+f")
        self.assertTrue(page.locator("body").evaluate("b=>b.classList.contains('u-focus-workspace')"))


if __name__ == "__main__":
    unittest.main()
