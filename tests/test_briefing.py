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
      if(window.qaOverride) return window.qaOverride(action,options);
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
            source = source.replace("    uStartProjectLibrary();", """
                window.qa = {
                    hydrateDriveMedia, resolveSrc, materializeDriveRefs, loadDrive, saveDrive,
                    get project(){return project}, get dirty(){return dirty},
                    setDirty, listProjects, uGetDriveSyncState, uReadSyncedProject,
                    uReadDriveProjectForOpen
                };
                uStartProjectLibrary();
            """)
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

    def synced_page(self):
        self.serve(cloud=True)
        page = self.page()
        expect(page.locator("#uLibraryGrid article")).to_contain_text("전체 자료 동기화됨")
        return page

    def test_reject_another_project_and_an_older_revision(self):
        page = self.synced_page()
        for response in [
            {"projectId": "other", "revision": 6},
            {"projectId": "qa-drive", "revision": 3},
        ]:
            state = page.evaluate("""async response=>{
                const previous=qa.project;
                window.qaOverride=async action=>action==="listProjects"
                    ? {projects:[{projectId:"qa-drive",projectName:"검토 현장",revision:5}]}
                    : {project:response,revision:response.revision};
                await qa.listProjects();
                const opened=await qa.loadDrive("qa-drive");
                return [opened,qa.project===previous];
            }""", response)
            self.assertEqual(state, [False, True])
            page.wait_for_function("qa.uGetDriveSyncState().status==='error'")
            self.assertEqual(page.evaluate("qa.uReadSyncedProject('qa-drive').then(p=>p.revision)"), 4)

    def test_same_revision_with_newer_timestamp_bypasses_cache(self):
        page = self.synced_page()
        state = page.evaluate("""async ()=>{
            const fresh={projectId:"qa-drive",revision:4,projectName:"갱신본",updatedAt:"2026-10-13T00:00:00Z"};
            window.qaOverride=async action=>action==="listProjects"?{projects:[fresh]}:
                {project:{...fresh,updatedAt:"2026-10-12T23:59:59Z"}};
            await qa.listProjects();
            const opened=await qa.uReadDriveProjectForOpen("qa-drive");
            return opened.result.project.projectName;
        }""")
        self.assertEqual(state,"갱신본")

    def test_unconfirmed_save_keeps_edit_and_original_revision(self):
        page = self.synced_page()
        self.assertTrue(page.evaluate("qa.loadDrive('qa-drive')"))
        for response in [{}, {"projectId": "wrong", "revision": 5}, {"revision": 4}]:
            state = page.evaluate("""async response=>{
                window.qaOverride=async action=>{
                    if(action!=="updateProject")throw new Error(action);
                    return response;
                };
                qa.project.projectName="보존할 수정";qa.setDirty();
                const saved = await qa.saveDrive();
                return [saved,qa.dirty,qa.project.revision,qa.project.projectName];
            }""", response)
            self.assertEqual(state, [False, True, 4, "보존할 수정"])
        state = page.evaluate("""async ()=>{
            window.qaOverride=async ()=>({projectId:"qa-drive",revision:5});
            return [await qa.saveDrive(),qa.dirty,qa.project.revision];
        }""")
        self.assertEqual(state, [True, False, 5])

    def test_media_isolated_by_project_and_drive_for_render_and_backup(self):
        page = self.synced_page()
        images = page.evaluate("""async ()=>{
            const results=[],source="drive://same-key";
            window.qaOverride=async (action, options)=>{
                if(action!=="batchDownloadMedia")throw new Error(action);
                const value=options.projectId + document.querySelector("#gasUrl").value.split("/").at(-2);
                return {items:[{mediaId:"same-key",base64:btoa(value),mimeType:"image/png"}]};
            };
            for(const [id,server] of [["one","QA"],["two","QA"],["two","QB"]]){
                const endpoint='https://script.google.com/macros/s/'+server+'/exec';
                document.querySelector("#gasUrl").value=endpoint;
                qa.project.projectId=id;
                qa.project._driveEndpoint=endpoint;
                await qa.hydrateDriveMedia(source,id);
                const copy=qa.materializeDriveRefs({projectId:id,_driveEndpoint:endpoint,source});
                results.push([qa.resolveSrc(source),copy.source].map(url=>atob(url.split(",")[1])));
            }
            return results;
        }""")
        self.assertEqual(images, [["oneQA"]*2,["twoQA"]*2,["twoQB"]*2])

    def test_deferred_download_cannot_supply_a_different_image(self):
        page = self.synced_page()
        state = page.evaluate("""async ()=>{
            window.qaOverride=async action=>action==="batchDownloadMedia"
                ? {deferred:["expected"]} : {mediaId:"different",base64:btoa("unrelated")};
            const missing=await qa.hydrateDriveMedia("drive://expected");
            return [missing,qa.resolveSrc("drive://expected"),qa.resolveSrc("drive://different")];
        }""")
        self.assertEqual(state,[["expected"],"",""])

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

    def test_phone_gallery_presentation_and_save_controls_fit(self):
        self.serve(cloud=True)
        page = self.page()
        page.set_viewport_size({"width": 390, "height": 844})
        card = page.locator("#uLibraryGrid article")
        expect(card).to_contain_text("검토 현장")
        search = page.locator("#uLibrarySearch")
        search.fill("없는 현장")
        expect(page.locator(".u-library-empty")).to_contain_text("검색 결과")
        search.clear()
        card.locator("button[data-library-open]").click()
        expect(page.locator("#uLibrary")).to_be_hidden()
        page.locator("#uPresentCategories").click()
        expect(page.locator("#uSpatialNav")).to_be_visible()
        # The app rotates the stage in portrait. In either orientation the
        # expanded navigation and the slide must occupy disjoint rectangles.
        for width, height in [(390, 844), (844, 390)]:
            page.set_viewport_size({"width": width, "height": height})
            page.wait_for_function("""() => {
              const slide = document.querySelector('#uCanvasViewport').getBoundingClientRect();
              return slide.width > 100 && slide.height > 100 &&
                ['#uSpatialNav', '.u-presentation-nav'].every(selector => {
                  const bar = document.querySelector(selector).getBoundingClientRect();
                  return bar.bottom <= slide.top + 1 || bar.top >= slide.bottom - 1 ||
                    bar.right <= slide.left + 1 || bar.left >= slide.right - 1;
                });
            }""", timeout=3000)
        page.locator("#uPresentExit").click()
        for width, height in [(844, 390), (390, 844), (320, 568)]:
            page.set_viewport_size({"width": width, "height": height})
            for control in ["#uSaveProject", "#uExportPdf", "#uExportPpt"]:
                expect(page.locator(control)).to_be_in_viewport(ratio=0.99)


if __name__ == "__main__":
    unittest.main()
