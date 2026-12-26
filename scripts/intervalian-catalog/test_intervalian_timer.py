#!/usr/bin/env python3
"""ブラウザーで使うタイマー(サイトの部品)の unittest。ネットワークは使わない。

JavaScript の計算の単体テスト(intervalian_timer.test.js)と、全ページの手順の合計の確認は Node.js を使う。
Node.js が無いときは、手元では skip し、環境変数 CI があるときは失敗にする(CI で黙って飛ばさない)。
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import build_menu_pages as bmp  # noqa: E402
from test_build_menu_pages import (  # noqa: E402
    TempDirTestCase, menu_body, menu_entry, routine_entry, sample_catalog, step, write_snapshot,
)

HERE = Path(__file__).resolve().parent
# 計算(core)と、画面側(偽の DOM・読み上げ・時計)の単体テスト。
NODE_TESTS = (HERE / "intervalian_timer.test.js", HERE / "intervalian_timer_ui.test.js")
CORE_JS = bmp.REPO_ROOT / "assets/js/intervalian-timer-core.js"
UI_JS = bmp.REPO_ROOT / "assets/js/intervalian-timer.js"
TIMER_PAGE = bmp.DEFAULT_OUT_DIR / "intervalian-timer.md"
SHORTCODE = bmp.REPO_ROOT / "layouts/_shortcodes/intervalian-timer.html"
HEAD = bmp.REPO_ROOT / "layouts/_partials/extend_head.html"

# 標準入力の {"名前": 手順のデータ} を、手順の並びに展開して、合計と読み上げの言葉を返す。
EXPAND_SCRIPT = """
const core = require(process.argv[1]);
let input = "";
process.stdin.on("data", (chunk) => { input += chunk; });
process.stdin.on("end", () => {
  const result = {};
  for (const [name, data] of Object.entries(JSON.parse(input))) {
    const phases = core.expandMenus(data);
    const menuTotals = data.menus.map((_, index) =>
      core.totalSeconds(phases.filter((phase) => phase.menuIndex === index)));
    result[name] = {
      total: core.totalSeconds(phases),
      menuTotals,
      phases: phases.length,
      announcements: phases.map((_, index) => core.announcement(phases, index)),
    };
  }
  process.stdout.write(JSON.stringify(result));
});
"""


def require_node(test: unittest.TestCase) -> str:
    node = shutil.which("node")
    if node:
        return node
    if os.environ.get("CI"):
        test.fail("CI では Node.js が必要です(JavaScript のテストを黙って飛ばさない)")
    test.skipTest("node が無いので、JavaScript のテストを飛ばします")


def timer_data(page: str) -> dict:
    """生成したメニューのページの、埋め込みの手順のデータ。"""
    lines = page.split("\n")
    start = lines.index(bmp.TIMER_OPEN)
    if lines[start + 2] != bmp.TIMER_CLOSE:
        raise AssertionError("データは 1 行で、直後に閉じる行がある")
    return json.loads(lines[start + 1])


def expand(node: str, pages: dict[str, dict]) -> dict[str, dict]:
    done = subprocess.run(
        [node, "-e", EXPAND_SCRIPT, str(CORE_JS)], input=json.dumps(pages, ensure_ascii=False),
        capture_output=True, text=True, encoding="utf-8", check=False,
    )
    if done.returncode != 0:
        raise AssertionError(done.stderr)
    return json.loads(done.stdout)


class NodeBridgeTest(unittest.TestCase):
    def test_the_javascript_unit_tests_pass(self):
        node = require_node(self)
        done = subprocess.run(
            [node, "--test", *map(str, NODE_TESTS)], capture_output=True, text=True, encoding="utf-8", check=False,
        )
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)

    def test_missing_node_is_skipped_locally_and_fails_in_ci(self):
        with mock.patch.object(shutil, "which", return_value=None):
            with mock.patch.dict(os.environ, {"CI": "true"}):
                with self.assertRaises(self.failureException):
                    require_node(self)
            with mock.patch.dict(os.environ, {}, clear=True):
                with self.assertRaises(unittest.SkipTest):
                    require_node(self)


class MenuPageTimerTest(TempDirTestCase):
    def test_the_component_comes_after_the_summary_and_before_the_timing(self):
        pages = self.pages(sample_catalog())
        for name in ("intervalian-menu-squat.md", "intervalian-menu-day-set.md"):
            with self.subTest(page=name):
                page = pages[name]
                heading = page.index(f"\n\n{bmp.TIMER_HEADING}\n\n{bmp.TIMER_OPEN}\n")
                self.assertLess(page.index("- 合計時間: "), heading)
                self.assertLess(heading, page.index("\n## 時間配分\n"))
                self.assertEqual(page.count(bmp.TIMER_OPEN), 1)
                self.assertIn(f"\n{bmp.TIMER_CLOSE}\n\n## ", page)

    def test_the_data_keeps_the_menu_structure_of_the_app(self):
        data = timer_data(self.pages(sample_catalog())["intervalian-menu-squat.md"])
        self.assertEqual(data, {"v": 1, "routine": False, "menus": [{
            "name": "スクワット 3分(3分)", "sets": 2, "prepare": 10, "restBetweenSets": 30, "cooldown": 0,
            "segments": [
                {"type": "work", "name": "スクワット", "seconds": 40},
                {"type": "rest", "name": "休憩", "seconds": 20},
            ],
        }]})

    def test_a_routine_lists_its_menus_in_order_with_their_overridden_sets(self):
        catalog = sample_catalog()
        entry, body = catalog[3]
        body["routine"]["items"][0]["setsOverride"] = 1
        squat = body["menus"][0]
        entry["estimatedSeconds"] += (10 + 60) - (10 + 2 * 60 + 30)
        data = timer_data(self.pages(catalog)["intervalian-menu-day-set.md"])
        self.assertTrue(data["routine"])
        self.assertEqual([menu["name"] for menu in data["menus"]],
                         [squat["name"], "合間の休憩 30秒", "自転車 タバタ"])
        self.assertEqual(data["menus"][0]["sets"], 1)

    def test_a_step_with_its_own_language_keeps_it_and_others_do_not_carry_the_key(self):
        segments = [dict(step("Good morning.", 10), ttsLang="en"), step("繰り返す", 10, order=1)]
        data = timer_data(self.pages([menu_entry("s", "s", menu_body("s", steps=segments))])["intervalian-menu-s.md"])
        self.assertEqual(data["menus"][0]["segments"][0]["lang"], "en")
        self.assertNotIn("lang", data["menus"][0]["segments"][1])

    def test_a_language_that_is_not_a_tag_is_rejected(self):
        for value in (5, "en us", "<script>", "english-language-name"):
            with self.subTest(value=value):
                catalog = [menu_entry("s", "s", menu_body("s", steps=[dict(step("a", 10), ttsLang=value)]))]
                with self.assertRaisesRegex(bmp.CatalogError, "ttsLang"):
                    self.pages(catalog)

    def test_hostile_catalog_text_cannot_close_the_data_block_or_open_a_shortcode(self):
        hostile = (
            'a</script><script>alert(1)</script><!-- c --> {{< figure >}} {{% x %}} &amp; "q" \\ `b` '
            "[x](javascript:alert(1)) %}} >}}"
        )
        menu = menu_body("名前", steps=[step(hostile, 30)])
        menu["name"] = hostile
        entry, body = menu_entry("hostile", "題", menu)
        page = self.pages([(entry, body)])["intervalian-menu-hostile.md"]
        lines = page.split("\n")
        payload = lines[lines.index(bmp.TIMER_OPEN) + 1]
        for forbidden in ("<", ">", "&", "%"):
            with self.subTest(forbidden=forbidden):
                self.assertNotIn(forbidden, payload)
        self.assertEqual(json.loads(payload)["menus"][0]["segments"][0]["name"], hostile)
        self.assertEqual(json.loads(payload)["menus"][0]["name"], hostile)

    def test_control_characters_are_removed_and_names_stay_on_one_line(self):
        menu = menu_body("x", steps=[step("あ\n\u202eい\u2028う", 30)])
        data = timer_data(self.pages([menu_entry("x", "x", menu)])["intervalian-menu-x.md"])
        self.assertEqual(data["menus"][0]["segments"][0]["name"], "あ い う")

    def test_the_index_page_links_the_timer_page_once(self):
        page = self.pages(sample_catalog())["intervalian-menus.md"]
        self.assertEqual(page.count(f"]({bmp.TIMER_URL})"), 1)


def preset_catalog() -> list[tuple[dict, dict]]:
    """タイマーのページの設定に使うのと同じ形のメニュー(数値は実物と違う)。"""
    def interval(entry_id, work_name, work, rest_name, rest, sets):
        menu = menu_body(entry_id, steps=[step(work_name, work), step(rest_name, rest, kind=2, order=1)], sets=sets,
                         prepareSeconds=0, restBetweenSetsSeconds=0)
        return menu_entry(entry_id, f"題名 {entry_id}", menu)

    pomodoro = menu_body("pomodoro", steps=[step("集中", 1800)], sets=2, restBetweenSetsSeconds=600)
    return [
        interval("tabata-basic", "スクワット", 25, "休憩", 15, 6),
        interval("fatburn-lowimpact-circuit", "A", 50, "休憩", 10, 3),
        interval("interval-walking-30", "早足", 150, "ゆったり", 90, 4),
        menu_entry("study-pomodoro-4", "ポモ 2", pomodoro),
        interval("emom-10", "A", 40, "休憩", 20, 5),
        interval("stretch-30s-fullbody-10", "伸び", 45, "休憩", 5, 2),
    ]


class TimerDataTest(TempDirTestCase):
    def data(self, catalog) -> dict:
        return json.loads(bmp.render_timer_data(bmp.load_snapshot(write_snapshot(self.snapshot, catalog))))

    def test_the_preset_labels_are_made_from_the_catalog_numbers(self):
        presets = {p["key"]: p for p in self.data(preset_catalog())["presets"]}
        self.assertEqual(list(presets), ["tabata", "hiit", "walking", "pomodoro", "emom", "stretch"])
        self.assertEqual((presets["tabata"]["name"], presets["tabata"]["detail"]), ("タバタ", "25 秒 / 15 秒 × 6"))
        self.assertEqual((presets["hiit"]["name"], presets["hiit"]["detail"]), ("HIIT", "50 秒 / 10 秒"))
        self.assertEqual((presets["walking"]["name"], presets["walking"]["detail"]),
                         ("2 分 30 秒ウォーキング", "早足 2 分 30 秒・ゆったり 1 分 30 秒 × 4"))
        self.assertEqual((presets["pomodoro"]["name"], presets["pomodoro"]["detail"]), ("ポモドーロ", "30 分 / 10 分"))
        self.assertEqual((presets["emom"]["name"], presets["emom"]["detail"]), ("EMOM", ""))
        self.assertEqual((presets["stretch"]["name"], presets["stretch"]["detail"]), ("45 秒ストレッチ", ""))
        tabata = presets["tabata"]
        self.assertEqual(tabata["menuName"], "題名 tabata-basic")
        self.assertEqual(tabata["menuUrl"], "/apps/intervalian/menus/tabata-basic/")
        self.assertEqual(tabata["total"], "4 分")
        self.assertEqual(tabata["data"]["menus"][0]["segments"][0], {"type": "work", "name": "スクワット", "seconds": 25})

    def test_the_store_links_say_the_visitor_came_from_the_web_timer(self):
        data = self.data(preset_catalog())
        self.assertEqual(data["playStore"], bmp.play_url("intervalian_web_timer"))
        self.assertEqual(data["appStore"], bmp.APP_STORE_URL)
        self.assertEqual(data["generatedBy"], bmp.SCRIPT_REL)

    def test_a_preset_whose_menu_disappeared_or_changed_shape_stops_the_build(self):
        missing = [c for c in preset_catalog() if c[0]["id"] != "emom-10"]
        with self.assertRaisesRegex(bmp.CatalogError, "emom-10"):
            self.data(missing)
        uneven = preset_catalog()
        entry, body = uneven[0]
        body["menu"]["segments"].append(step("別", 30, order=2))
        entry["estimatedSeconds"] = 6 * (25 + 15 + 30)
        with self.assertRaisesRegex(bmp.CatalogError, "tabata"):
            self.data(uneven)


class BuildDataFileTest(TempDirTestCase):
    def setUp(self):
        super().setUp()
        self.default_data = self.tmp / "repo-data" / "intervalian_timer.json"
        patcher = mock.patch.object(bmp, "DEFAULT_DATA_PATH", self.default_data)
        patcher.start()
        self.addCleanup(patcher.stop)

    def main(self, *args: str) -> int:
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            return bmp.main(list(args))

    def test_the_data_file_is_written_when_asked_and_not_for_a_preview_build(self):
        write_snapshot(self.snapshot, preset_catalog())
        self.assertEqual(self.main("build", "--snapshot", str(self.snapshot), "--out", str(self.out)), 0)
        self.assertFalse(self.default_data.exists(), "--out を変えた試しの生成は、リポジトリの data/ に書かない")
        target = self.tmp / "data" / "t.json"
        code = self.main("build", "--snapshot", str(self.snapshot), "--out", str(self.out), "--data", str(target))
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(target.read_text(encoding="utf-8"))["presets"][0]["key"], "tabata")

    def test_a_build_into_the_repository_content_writes_the_default_data_file(self):
        write_snapshot(self.snapshot, preset_catalog())
        with mock.patch.object(bmp, "DEFAULT_OUT_DIR", self.out):
            self.assertEqual(self.main("build", "--snapshot", str(self.snapshot), "--out", str(self.out)), 0)
        self.assertTrue(self.default_data.is_file())

    def test_a_hand_written_data_file_is_not_overwritten_and_nothing_is_built(self):
        write_snapshot(self.snapshot, preset_catalog())
        target = self.tmp / "hand.json"
        target.write_text('{"mine": true}\n', encoding="utf-8")
        with self.assertRaisesRegex(bmp.CatalogError, "hand.json"):
            bmp.build(self.snapshot, self.out, target)
        self.assertEqual(target.read_text(encoding="utf-8"), '{"mine": true}\n')
        self.assertEqual(list(self.out.iterdir()), [])


class RepositoryTimerTest(unittest.TestCase):
    """写しから作ったページと data/ が、アプリの計算と同じ合計・読み上げになること。"""

    @classmethod
    def setUpClass(cls):
        cls.items = bmp.load_snapshot(bmp.DEFAULT_SNAPSHOT_DIR)
        cls.pages = bmp.render_pages(cls.items)
        parts = bmp.component_ids(cls.items)
        cls.listed = [item for item in cls.items if item.id not in parts]

    def test_the_committed_data_file_matches_the_snapshot(self):
        self.assertEqual(bmp.DEFAULT_DATA_PATH.read_text(encoding="utf-8"), bmp.render_timer_data(self.items),
                         "build をやり直してください")

    def test_every_menu_page_has_the_component(self):
        self.assertEqual(len(self.listed), 78)
        for item in self.listed:
            with self.subTest(item=item.id):
                self.assertEqual(self.pages[f"intervalian-menu-{item.id}.md"].count(bmp.TIMER_OPEN), 1)

    def test_the_steps_add_up_to_the_total_on_every_page(self):
        node = require_node(self)
        pages = {item.id: timer_data(self.pages[f"intervalian-menu-{item.id}.md"]) for item in self.listed}
        results = expand(node, pages)
        self.assertEqual(len(results), 78)
        for item in self.listed:
            with self.subTest(item=item.id):
                total = results[item.id]["total"]
                self.assertEqual(total, sum(menu.total_seconds() for menu in item.menus))
                self.assertIn(f"- 合計時間: {bmp.format_total(total)}\n", self.pages[f"intervalian-menu-{item.id}.md"])
                # ルーティンのページは、含まれるメニューの表にも合計がある。合間の休憩は一覧の行に出る。
                for menu, menu_total in zip(item.menus, results[item.id]["menuTotals"]):
                    self.assertEqual(menu_total, menu.total_seconds())

    def test_every_announcement_in_the_catalog_is_a_finished_sentence(self):
        node = require_node(self)
        results = expand(node, {item.id: timer_data(self.pages[f"intervalian-menu-{item.id}.md"]) for item in self.listed})
        for item_id, result in results.items():
            with self.subTest(item=item_id):
                self.assertEqual(len(result["announcements"]), result["phases"])
                for spoken in result["announcements"]:
                    self.assertTrue(spoken["text"].strip())
                    self.assertNotRegex(spoken["text"], r"undefined|null|NaN|\[object")
                    self.assertIn(spoken["lang"], ("ja-JP", "en-US"))


class TimerWiringTest(unittest.TestCase):
    def read(self, path) -> str:
        return (path if isinstance(path, Path) else bmp.REPO_ROOT / path).read_text(encoding="utf-8")

    def test_the_timer_page_says_who_wrote_it_and_carries_the_health_note(self):
        page = self.read(TIMER_PAGE)
        self.assertIn('title: "インターバルタイマー（ブラウザーで使える・読み上げつき）"\n', page)
        self.assertIn(f"url: {bmp.TIMER_URL}\n", page)
        self.assertIn(f"\n{bmp.DISCLOSURE}\n", page)
        self.assertIn(f"\n{bmp.CAUTION_NOTE}\n", page)
        self.assertLess(page.index(bmp.DISCLOSURE), page.index("{{< intervalian-timer"))
        self.assertLess(page.index("{{< intervalian-timer"), page.index("\n## "))
        self.assertEqual(page.count("intervalian-timer"), 1)
        self.assertIn('{{< intervalian-timer selector="true" />}}', page)
        self.assertNotIn("noThirdPartyTags", page)
        for heading in ("## 使い方", "## 声について", "## 画面について", "## ブラウザー版とアプリの違い",
                        "## ほかのメニュー", "## アプリを入れる"):
            with self.subTest(heading=heading):
                self.assertIn(f"\n{heading}\n", page)
        links = re.findall(re.escape(bmp.PLAY_STORE_URL) + r'[^"\')\s<]*', page)
        self.assertEqual({link.replace("&amp;", "&") for link in links}, {bmp.play_url("intervalian_web_timer")})
        self.assertIn(f'href="{bmp.APP_STORE_URL}"', page)

    def test_the_words_avoid_trademarks_claims_and_ai(self):
        # 「インターバル速歩」は登録商標。効能と「AI」は書かない。
        for path in (TIMER_PAGE, SHORTCODE, CORE_JS, UI_JS, bmp.DEFAULT_DATA_PATH):
            text = self.read(path)
            for word in ("インターバル速歩", "AI", "痩せ", "やせ", "治る", "治り", "改善", "解消", "ダイエット"):
                with self.subTest(file=path.name, word=word):
                    pattern = r"(?<![A-Za-z])AI(?![A-Za-z])" if word == "AI" else re.escape(word)
                    self.assertIsNone(re.search(pattern, text))

    def test_every_page_that_should_link_the_timer_links_it_once(self):
        names = ["intervalian", "intervalian-guides", "intervalian-menus"] + [
            f"intervalian-guide-{slug}" for slug in bmp.GUIDES
        ]
        for name in names:
            with self.subTest(page=name):
                page = self.read(bmp.DEFAULT_OUT_DIR / f"{name}.md")
                self.assertEqual(page.count(f"]({bmp.TIMER_URL})"), 1)

    def test_each_guide_page_has_the_timer_of_its_own_menu(self):
        keys = {"tabata": "tabata", "hiit-40-20": "hiit", "pomodoro": "pomodoro", "interval-walking": "walking"}
        self.assertEqual(set(keys), set(bmp.GUIDES))
        presets = dict(bmp.TIMER_PRESETS)
        shown = {p["key"]: p for p in json.loads(self.read(bmp.DEFAULT_DATA_PATH))["presets"]}
        for slug, key in keys.items():
            with self.subTest(guide=slug):
                page = self.read(bmp.DEFAULT_OUT_DIR / f"intervalian-guide-{slug}.md")
                self.assertEqual(re.findall(r'\{\{< intervalian-timer preset="([a-z]+)" />\}\}', page), [key])
                self.assertEqual(page.count("{{< intervalian-timer"), 1)
                self.assertIn(presets[key], bmp.GUIDE_MENUS[slug], "やり方ページが扱うメニューの設定にする")
                self.assertIn(f"\n{bmp.TIMER_HEADING}\n", page)
                # 本文で名前を挙げるメニューは、部品が実行するメニューと同じ。
                self.assertIn(f"公開メニュー「{shown[key]['menuName']}」", page)

    def test_the_component_is_loaded_only_where_it_is_used(self):
        pages = [p for p in bmp.DEFAULT_OUT_DIR.glob("*.md") if "{{< intervalian-timer" in self.read(p)]
        names = {p.name for p in pages}
        self.assertNotIn("intervalian.md", names)
        self.assertNotIn("intervalian-import.md", names)
        self.assertNotIn("intervalian-guides.md", names)
        self.assertNotIn("intervalian-menus.md", names)
        self.assertEqual(len(names), 78 + 4 + 1)
        head = self.read(HEAD)
        self.assertIn('.HasShortcode "intervalian-timer"', head)
        self.assertRegex(head, r"<script defer src=")
        self.assertGreaterEqual(head.count("fingerprint"), 2)

    def test_the_template_has_every_element_and_field_the_script_uses(self):
        # 目印の名前がずれると、部品が動かないまま画面に残る。
        script, template = self.read(UI_JS), self.read(SHORTCODE)
        hooks = set(re.findall(r'find\("([a-z]+)"\)', script))
        hooks |= set(re.findall(r"\[data-itimer-([a-z]+)\]", script))
        self.assertGreaterEqual(len(hooks), 17)
        for name in sorted(hooks):
            with self.subTest(hook=name):
                self.assertRegex(template, rf"data-itimer-{name}(?![-a-z])")
        # ボタンは、テンプレートと JavaScript で過不足が無いこと。
        self.assertEqual(
            set(re.findall(r'data-itimer-action="([a-z]+)"', template)),
            set(re.findall(r"\bbuttons\.([a-z]+)", script)),
        )
        fields = set(re.findall(r"(?m)^    ([a-z]+): \{ min: ", self.read(CORE_JS)))
        self.assertEqual(fields, {"prepare", "work", "rest", "rounds"})
        self.assertEqual(set(re.findall(r'<input [^>]*name="([a-z]+)"', template)), fields)

    def test_the_free_tier_limits_are_worded_like_the_other_pages(self):
        # 無料版の上限は、保存できるメニューの数と実行の回数の 2 つ。
        phrase = "保存できるメニューの数と実行の回数に上限があります。"
        for slug in bmp.GUIDES:
            with self.subTest(guide=slug):
                self.assertIn(phrase, self.read(bmp.DEFAULT_OUT_DIR / f"intervalian-guide-{slug}.md"))
        self.assertIn(f"アプリの無料版は、{phrase}", self.read(TIMER_PAGE))

    def test_the_scripts_neither_send_nor_store_anything(self):
        for path in (CORE_JS, UI_JS):
            code = re.sub(r"(?m)^\s*//.*$", "", self.read(path))
            for forbidden in ("http://", "https://", "fetch(", "XMLHttpRequest", "sendBeacon", "WebSocket",
                              "EventSource", "localStorage", "sessionStorage", "document.cookie", "indexedDB",
                              "import("):
                with self.subTest(file=path.name, forbidden=forbidden):
                    self.assertNotIn(forbidden, code)


if __name__ == "__main__":
    unittest.main()
