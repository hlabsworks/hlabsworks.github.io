#!/usr/bin/env python3
"""build_menu_pages.py の unittest。ネットワークは使わない。

実行方法:
  cd scripts/intervalian-catalog && python3 -m unittest test_build_menu_pages -v
"""
from __future__ import annotations

import contextlib
import io
import json
import re
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import build_menu_pages as bmp  # noqa: E402

BASE_URL = "https://example.invalid/catalog/v1/"


def step(name: str, seconds: int, kind: int = 1, order: int = 0, description: str | None = None) -> dict:
    segment = {"orderIndex": order, "name": name, "durationSeconds": seconds, "type": kind}
    if description is not None:
        segment["description"] = description
    return segment


def menu_body(name: str = "テストメニュー", steps: list | None = None, sets: int = 1, **extra) -> dict:
    if steps is None:
        steps = [step("スクワット", 40, order=0), step("休憩", 20, kind=2, order=1)]
    menu = {
        "id": f"cat-{name}",
        "name": name,
        "sets": sets,
        "prepareSeconds": 10,
        "restBetweenSetsSeconds": 30,
        "cooldownSeconds": 0,
        "description": f"{name}の流れ",
        "segments": steps,
    }
    menu.update(extra)
    return menu


def total_of(menu: dict) -> int:
    steps = sum(s["durationSeconds"] for s in menu["segments"])
    sets = menu["sets"]
    return menu["prepareSeconds"] + sets * steps + (sets - 1) * menu["restBetweenSetsSeconds"] + menu["cooldownSeconds"]


def index_entry(entry_id: str, title: str, seconds: int, type_: str = "menu", **extra) -> dict:
    entry = {
        "id": entry_id,
        "type": type_,
        "title": {"ja": title, "en": "t"},
        "description": {"ja": f"{title}の紹介。二文目。", "en": "d"},
        "tags": ["strength"],
        "estimatedSeconds": seconds,
        "language": "ja",
        "entryPath": f"entries/{entry_id}.json",
    }
    entry.update(extra)
    return entry


def menu_entry(entry_id: str, title: str, menu: dict | None = None, **extra) -> tuple[dict, dict]:
    menu = menu or menu_body(title)
    return index_entry(entry_id, title, total_of(menu), **extra), {"schemaVersion": 6, "menu": menu}


def routine_entry(entry_id: str, title: str, menus: list[dict], member_ids: list[str], **extra) -> tuple[dict, dict]:
    items = [
        {"id": f"i{n}", "orderIndex": n, "menuId": menu["id"], "setsOverride": None}
        for n, menu in enumerate(menus)
    ]
    body = {"schemaVersion": 6, "routine": {"id": "r", "name": title, "items": items}, "menus": menus}
    entry = index_entry(
        entry_id, title, sum(total_of(m) for m in menus), "routine", menuEntryIds=member_ids, **extra
    )
    return entry, body


def sample_catalog() -> list[tuple[dict, dict]]:
    """分類が同じメニュー 2 件、tags だけで分類するメニュー 1 件、合間の休憩を含むルーティン 1 件。"""
    squat = menu_body("スクワット 3分(3分)", sets=2)
    bike = menu_body("自転車 タバタ", steps=[step("こぐ", 20, order=0), step("休憩", 10, kind=2, order=1)], sets=8,
                     caution={"ja": "無理をしないでください。"},
                     description="こぐ→休む。無理をしないでください。")
    gap = menu_body("合間の休憩 30秒", steps=[step("休憩", 30, kind=2)], prepareSeconds=0)
    gap["id"] = "cat-gap"
    return [
        menu_entry("squat", "スクワット(3分)", squat, category="strength", level="beginner"),
        menu_entry("push", "腕立て", menu_body("腕立て"), category="strength"),
        menu_entry("bike-tabata", "自転車 タバタ", bike, tags=["cycling", "hiit"]),
        routine_entry("day-set", "1日セット", [squat, gap, bike], ["squat", "bike-tabata"],
                      category="strength", level="intermediate"),
    ]


def write_snapshot(root: Path, catalog: list[tuple[dict, dict]], extra_entries: list[dict] | None = None) -> Path:
    entries = [entry for entry, _ in catalog] + (extra_entries or [])
    (root / "entries").mkdir(parents=True, exist_ok=True)
    (root / "index.json").write_text(
        json.dumps({"catalogVersion": 1, "entries": entries}, ensure_ascii=False), encoding="utf-8"
    )
    for entry, body in catalog:
        (root / entry["entryPath"]).write_text(json.dumps(body, ensure_ascii=False), encoding="utf-8")
    return root


class TempDirTestCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.snapshot = self.tmp / "snapshot"
        self.out = self.tmp / "out"
        self.out.mkdir()

    def pages(self, catalog: list[tuple[dict, dict]], **kwargs) -> dict[str, str]:
        return bmp.render_pages(bmp.load_snapshot(write_snapshot(self.snapshot, catalog, **kwargs)))


class FormatTest(unittest.TestCase):
    def test_exact_and_approximate_time_notation(self):
        cases = [
            (45, "45 秒", "45 秒"),
            (60, "1 分", "1 分"),
            (90, "1 分 30 秒", "約 2 分"),
            (700, "11 分 40 秒", "約 12 分"),
            (720, "12 分", "12 分"),
            (7200, "120 分", "120 分"),
        ]
        for seconds, exact, about in cases:
            with self.subTest(seconds=seconds):
                self.assertEqual(bmp.format_exact(seconds), exact)
                self.assertEqual(bmp.format_about(seconds), about)
        self.assertEqual(bmp.format_total(700), "11 分 40 秒（約 12 分）")
        self.assertEqual(bmp.format_total(720), "12 分")

    def test_base_name_drops_only_a_trailing_time_note(self):
        self.assertEqual(bmp.base_name("脂肪燃焼タバタ 2ラウンド(12分)"), "脂肪燃焼タバタ 2ラウンド")
        self.assertEqual(bmp.base_name("背中（自宅33分）"), "背中")
        self.assertEqual(bmp.base_name("勉強フルセット（ポモドーロ×4）"), "勉強フルセット（ポモドーロ×4）")
        self.assertEqual(bmp.base_name("コア10分"), "コア10分")

    def test_first_sentence_is_cut_at_the_full_stop_or_the_limit(self):
        self.assertEqual(bmp.first_sentence("一文目。二文目。"), "一文目。")
        self.assertEqual(bmp.first_sentence("あ" * 100), "あ" * 79 + "…")

    def test_play_store_referrer_is_percent_encoded(self):
        self.assertEqual(
            bmp.play_url("intervalian_menus"),
            "https://play.google.com/store/apps/details?id=com.hlabsworks.intervalian"
            "&referrer=utm_source%3Dhlabsworks.com%26utm_medium%3Dreferral%26utm_campaign%3Dintervalian_menus",
        )


class MenuPageTest(TempDirTestCase):
    def test_menu_page_shows_timing_howto_and_links(self):
        page = self.pages(sample_catalog())["intervalian-menu-squat.md"]

        self.assertIn('title: "スクワットの時間配分（約 3 分）"\n', page)
        self.assertIn("url: /apps/intervalian/menus/squat/\n", page)
        self.assertIn("hiddenInRss: true\n", page)
        self.assertIn(bmp.MARKER_LINE + "\n", page)
        self.assertLess(page.index(bmp.DISCLOSURE), page.index("\n## "))
        self.assertIn("- 合計時間: 2 分 40 秒（約 3 分）\n- 種類: 筋力トレーニング\n- レベル: 初級\n", page)
        self.assertIn("| セット間休憩 | 30 秒（最後のセットのあとには入りません） |", page)
        self.assertIn("| 1 | アクション | スクワット | 40 秒 |  |", page)
        self.assertIn("| 2 | 休憩 | 休憩 | 20 秒 |  |", page)
        self.assertIn("2. 「スクワット\\(3分\\)」を選びます。", page)
        self.assertIn("3. 「取得」をタップします。", page)
        self.assertIn(f'href="{bmp.APP_STORE_URL}"', page)
        self.assertIn("utm_campaign%3Dintervalian_menus", page)
        self.assertIn("[公開メニューの一覧](/apps/intervalian/menus/)", page)
        self.assertNotIn("kcal", page.lower())

    def test_index_lead_and_menu_description_are_both_shown_when_they_differ(self):
        page = self.pages(sample_catalog())["intervalian-menu-squat.md"]
        self.assertIn("スクワット\\(3分\\)の紹介。二文目。", page)
        self.assertIn("スクワット 3分\\(3分\\)の流れ", page)

    def test_a_sentence_already_in_the_lead_is_not_repeated(self):
        menu = menu_body("x", description="流れの説明。体調に合わせて調整してください。")
        entry, body = menu_entry("x", "x", menu)
        entry["description"] = {"ja": "紹介の一文。体調に合わせて調整してください。", "en": "d"}
        page = self.pages([(entry, body)])["intervalian-menu-x.md"]
        self.assertIn("紹介の一文。体調に合わせて調整してください。\n\n流れの説明。\n\n- 合計時間", page)

    def test_caution_is_listed_once_under_its_own_heading(self):
        page = self.pages(sample_catalog())["intervalian-menu-bike-tabata.md"]
        self.assertIn("## 注意書き\n\n無理をしないでください。\n", page)
        self.assertEqual(page.count("無理をしないでください"), 1)

    def test_guide_links_follow_the_title_and_tags(self):
        pages = self.pages(sample_catalog())
        bike = pages["intervalian-menu-bike-tabata.md"]
        self.assertIn("(/apps/intervalian/guides/tabata/)", bike)
        self.assertIn("(/apps/intervalian/guides/hiit-40-20/)", bike)
        self.assertNotIn("(/apps/intervalian/guides/pomodoro/)", bike)
        self.assertNotIn("### やり方ページ", pages["intervalian-menu-squat.md"])

    def test_related_menus_stay_in_the_group_and_exclude_itself(self):
        catalog = [menu_entry(f"m{n}", f"筋トレ{n}", category="strength") for n in range(8)]
        catalog.append(menu_entry("other", "勉強", category="study"))
        pages = self.pages(catalog)
        related = re.findall(r"- \[[^\]]*\]\(/apps/intervalian/menus/([^/]+)/\)", pages["intervalian-menu-m6.md"])
        self.assertEqual(related, ["m7", "m0", "m1", "m2", "m3"])
        self.assertNotIn("同じ種類のメニュー", pages["intervalian-menu-other.md"])


class RoutinePageTest(TempDirTestCase):
    def test_routine_page_lists_menus_in_order_and_links_the_matching_pages(self):
        page = self.pages(sample_catalog())["intervalian-menu-day-set.md"]
        self.assertIn(
            "1. [スクワット\\(3分\\)](/apps/intervalian/menus/squat/)（2 分 40 秒）\n"
            "2. 合間の休憩 30秒（30 秒）\n"
            "3. [自転車 タバタ](/apps/intervalian/menus/bike-tabata/)（",
            page,
        )
        self.assertIn("### 1. スクワット 3分\\(3分\\)\n", page)
        self.assertNotIn("### 2.", page)
        self.assertIn("### 3. 自転車 タバタ\n", page)
        self.assertIn("## Intervalian でこのルーティンを使う", page)
        self.assertIn("3. 「取得」のボタンをタップします。", page)
        self.assertIn("## 注意書き\n\n無理をしないでください。\n", page)
        self.assertLess(page.index(bmp.DISCLOSURE), page.index("\n## "))

    def test_a_menu_that_differs_from_the_linked_entry_is_not_linked(self):
        catalog = sample_catalog()
        entry, body = catalog[3]
        body["menus"][0] = dict(body["menus"][0], segments=[step("別のステップ", 40)])
        entry["estimatedSeconds"] = sum(total_of(m) for m in body["menus"])
        page = self.pages(catalog)["intervalian-menu-day-set.md"]
        self.assertNotIn("](/apps/intervalian/menus/squat/)（2 分", page)
        self.assertIn("1. スクワット 3分\\(3分\\)（", page)

    def test_sets_override_is_applied_and_keeps_the_link(self):
        catalog = sample_catalog()
        entry, body = catalog[3]
        body["routine"]["items"][0]["setsOverride"] = 1
        page = self.pages(catalog)["intervalian-menu-day-set.md"]
        self.assertIn("1. [スクワット\\(3分\\)](/apps/intervalian/menus/squat/)（1 分 10 秒）", page)


class IndexPageTest(TempDirTestCase):
    def test_index_groups_menus_and_lists_routines_separately(self):
        page = self.pages(sample_catalog())["intervalian-menus.md"]
        self.assertIn("url: /apps/intervalian/menus/\n", page)
        self.assertIn("日本語のメニュー 3 件とルーティン 1 件", page)
        self.assertLess(page.index(bmp.DISCLOSURE), page.index("\n## "))
        headings = re.findall(r"^## (.+)$", page, re.M)
        self.assertEqual(headings, ["筋力トレーニング", "サイクリング", "ルーティン", "Intervalian を入れる"])
        self.assertIn("- [スクワット\\(3分\\)](/apps/intervalian/menus/squat/)（2 分 40 秒・初級）— ", page)
        for entry_id in ("squat", "push", "bike-tabata", "day-set"):
            self.assertIn(f"(/apps/intervalian/menus/{entry_id}/)", page)

    def test_group_falls_back_to_tags_in_priority_order(self):
        cases = [
            (["hiit", "cycling", "cardio"], "cycling"),
            (["strength", "study"], "study"),
            (["cardio", "mobility"], "cardio"),
            (["mobility"], "stretch"),
            (["unknown"], "other"),
        ]
        for tags, group in cases:
            with self.subTest(tags=tags):
                entry, body = menu_entry("x", "x", tags=tags)
                self.assertEqual(bmp.parse_item(entry, body).group, group)


class EscapeTest(TempDirTestCase):
    HOSTILE = (
        'a|b "c" <script>alert(1)</script> {{< figure >}} {{% x %}} [x](javascript:alert(1)) '
        "https://evil.invalid : \\ `code`\n改行\r\n## 見出し"
    )

    def hostile_pages(self) -> dict[str, str]:
        menu = menu_body("名前", steps=[step(self.HOSTILE, 30, description=self.HOSTILE)],
                         description=self.HOSTILE, caution={"ja": self.HOSTILE})
        menu["name"] = self.HOSTILE[:60]
        entry, body = menu_entry("hostile", self.HOSTILE, menu, tags=[self.HOSTILE], category="?")
        entry["description"] = {"ja": self.HOSTILE, "en": "d"}
        return self.pages([(entry, body)])

    def test_untrusted_text_cannot_open_markup_links_or_shortcodes(self):
        for name, page in self.hostile_pages().items():
            with self.subTest(page=name):
                body = page.split("\n---\n", 1)[1]
                own_html = bmp._store_links()
                text = "\n".join(line for line in body.split("\n") if line not in own_html)
                unescaped = re.sub(r"\\.", "", text)
                for forbidden in ("<", "{{", "{%", "](javascript", "://", "`"):
                    self.assertNotIn(forbidden, unescaped)
                self.assertNotRegex(unescaped, r"(?m)^## 見出し")

    def test_table_rows_keep_their_column_count(self):
        page = self.hostile_pages()["intervalian-menu-hostile.md"]
        rows = [line for line in page.split("\n") if line.startswith("|")]
        self.assertGreater(len(rows), 4)
        step_row = next(line for line in rows if line.startswith("| 1 |"))
        self.assertEqual(re.sub(r"\\.", "", step_row).count("|"), 6)
        for line in rows:
            self.assertTrue(line.endswith("|"), line)

    def test_front_matter_strings_stay_on_one_line_and_parse(self):
        page = self.hostile_pages()["intervalian-menu-hostile.md"]
        front = page.split("\n---\n", 1)[0].split("\n")
        values = {line.split(":", 1)[0]: line.split(":", 1)[1].strip() for line in front[1:] if not line.startswith("#")}
        self.assertEqual(
            set(values),
            {"title", "url", "summary", "images", "hiddenInRss", "showtoc", "ShowReadingTime",
             "ShowShareButtons", "generatedBy", "generatedFrom"},
        )
        title = json.loads(values["title"])
        self.assertIn('a|b "c" <script>', title)
        self.assertNotIn("\n", title)
        summary = json.loads(values["summary"])
        self.assertNotIn("<", re.sub(r"\\.", "", summary))
        self.assertEqual(values["url"], "/apps/intervalian/menus/hostile/")

    def test_invisible_direction_characters_are_removed(self):
        self.assertEqual(bmp.md_escape("a\u202eb\u200bc\ufeffd\x07e"), "abcde")


class ValidationTest(TempDirTestCase):
    def assert_build_fails(self, catalog, message: str, **kwargs):
        write_snapshot(self.snapshot, catalog, **kwargs)
        with self.assertRaisesRegex(bmp.CatalogError, message):
            bmp.build(self.snapshot, self.out)
        self.assertEqual(list(self.out.iterdir()), [], "失敗したときは何も書かない")

    def test_invalid_id_is_rejected(self):
        for bad in ("../escape", "Upper", "-lead", "a b", "", "a\n"):
            with self.subTest(id=bad):
                entry, body = menu_entry("ok", "ok")
                entry["id"] = bad
                self.assert_build_fails([(entry, body)], "id")

    def test_entry_path_cannot_leave_the_snapshot(self):
        entry, body = menu_entry("ok", "ok")
        write_snapshot(self.snapshot, [(entry, body)])
        entry["entryPath"] = "entries/../../secret.json"
        (self.snapshot / "index.json").write_text(json.dumps({"entries": [entry]}), encoding="utf-8")
        with self.assertRaisesRegex(bmp.CatalogError, "entryPath"):
            bmp.load_snapshot(self.snapshot)

    def test_required_index_fields(self):
        for key in ("title", "description", "tags", "estimatedSeconds", "entryPath", "id", "type"):
            with self.subTest(missing=key):
                entry, body = menu_entry("ok", "ok")
                write_snapshot(self.snapshot, [(entry, body)])
                del entry[key]
                (self.snapshot / "index.json").write_text(json.dumps({"entries": [entry]}), encoding="utf-8")
                with self.assertRaises(bmp.CatalogError):
                    bmp.build(self.snapshot, self.out)
                self.assertEqual(list(self.out.iterdir()), [])

    def test_required_menu_fields(self):
        for key in ("name", "sets", "prepareSeconds", "restBetweenSetsSeconds", "cooldownSeconds", "segments"):
            with self.subTest(missing=key):
                entry, body = menu_entry("ok", "ok")
                del body["menu"][key]
                self.assert_build_fails([(entry, body)], key)

    def test_required_segment_fields_and_unknown_type(self):
        for key, value in (("name", None), ("durationSeconds", None), ("type", None), ("type", 9),
                           ("durationSeconds", -1), ("orderIndex", True)):
            with self.subTest(key=key, value=value):
                entry, body = menu_entry("ok", "ok")
                segment = body["menu"]["segments"][0]
                if value is None:
                    del segment[key]
                else:
                    segment[key] = value
                self.assert_build_fails([(entry, body)], key)

    def test_routine_item_pointing_at_a_missing_menu(self):
        catalog = sample_catalog()
        catalog[3][1]["routine"]["items"][0]["menuId"] = "cat-nowhere"
        self.assert_build_fails(catalog, "menuId")

    def test_index_entry_without_its_snapshot_file(self):
        entry, _ = menu_entry("ghost", "ghost")
        self.assert_build_fails(sample_catalog(), "entries/ghost.json", extra_entries=[entry])

    def test_duplicate_id_and_empty_japanese_index_are_rejected(self):
        catalog = [menu_entry("dup", "a"), menu_entry("dup", "b")]
        self.assert_build_fails(catalog, "重複")
        english, body = menu_entry("en-only", "x", language="en")
        self.assert_build_fails([(english, body)], "ja の項目がありません")

    def test_cli_reports_the_error_and_exits_with_1(self):
        entry, body = menu_entry("ok", "ok")
        del body["menu"]["sets"]
        write_snapshot(self.snapshot, [(entry, body)])
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            code = bmp.main(["build", "--snapshot", str(self.snapshot), "--out", str(self.out)])
        self.assertEqual(code, 1)
        self.assertIn("sets", stderr.getvalue())


class WriteSafetyTest(TempDirTestCase):
    def build(self, catalog):
        write_snapshot(self.snapshot, catalog)
        return bmp.build(self.snapshot, self.out)

    def test_hand_written_files_are_never_overwritten(self):
        for name in ("intervalian-menus.md", "intervalian-menu-squat.md"):
            with self.subTest(name=name):
                target = self.out / name
                target.write_text("---\ntitle: \"手書き\"\n---\n\n本文\n", encoding="utf-8")
                with self.assertRaisesRegex(bmp.CatalogError, name):
                    self.build(sample_catalog())
                self.assertEqual(target.read_text(encoding="utf-8"), "---\ntitle: \"手書き\"\n---\n\n本文\n")
                self.assertEqual([p.name for p in self.out.iterdir()], [name], "ほかのページも書かない")
                target.unlink()

    def test_marker_in_the_body_does_not_count(self):
        target = self.out / "intervalian-menus.md"
        target.write_text(f"---\ntitle: \"手書き\"\n---\n\n{bmp.MARKER_LINE}\n", encoding="utf-8")
        with self.assertRaises(bmp.CatalogError):
            self.build(sample_catalog())

    def test_only_generated_pages_that_left_the_catalog_are_deleted(self):
        self.build(sample_catalog())
        hand_written = self.out / "intervalian-menu-notes.md"
        hand_written.write_text("---\ntitle: \"メモ\"\n---\n", encoding="utf-8")
        other = self.out / "intervalian.md"
        other.write_text(f"---\n{bmp.MARKER_LINE}\n---\n", encoding="utf-8")

        self.build([menu_entry("push", "腕立て", category="strength")])

        self.assertEqual(
            sorted(p.name for p in self.out.iterdir()),
            ["intervalian-menu-notes.md", "intervalian-menu-push.md", "intervalian-menus.md", "intervalian.md"],
        )

    def test_same_input_gives_the_same_bytes(self):
        self.build(sample_catalog())
        first = {p.name: p.read_bytes() for p in self.out.iterdir()}
        second = self.tmp / "second"
        bmp.build(self.snapshot, second)
        self.assertEqual({p.name: p.read_bytes() for p in second.iterdir()}, first)


class FetchTest(TempDirTestCase):
    def files(self, catalog, extra_entries=()) -> dict[str, bytes]:
        index = {"catalogVersion": 1, "entries": [e for e, _ in catalog] + list(extra_entries)}
        files = {"index.json": json.dumps(index, ensure_ascii=False).encode("utf-8")}
        for entry, body in catalog:
            files[entry["entryPath"]] = json.dumps(body, ensure_ascii=False).encode("utf-8")
        return files

    def getter(self, files, requested=None):
        def get(url):
            self.assertTrue(url.startswith(BASE_URL))
            name = url[len(BASE_URL):]
            if requested is not None:
                requested.append(name)
            if name not in files:
                raise bmp.CatalogError(f"404 {name}")
            return files[name]
        return get

    def read_snapshot(self) -> dict[str, bytes]:
        return {p.relative_to(self.snapshot).as_posix(): p.read_bytes()
                for p in self.snapshot.rglob("*") if p.is_file()}

    def test_fetch_stores_japanese_entries_byte_for_byte_and_drops_stale_ones(self):
        english = index_entry("english", "en", 10, language="en")
        files = self.files(sample_catalog(), [english])
        (self.snapshot / "entries").mkdir(parents=True)
        (self.snapshot / "entries" / "retired.json").write_text("{}", encoding="utf-8")
        requested = []

        items = bmp.fetch(self.snapshot, BASE_URL, self.getter(files, requested))

        self.assertEqual([i.id for i in items], ["squat", "push", "bike-tabata", "day-set"])
        self.assertNotIn("entries/english.json", requested)
        self.assertEqual(self.read_snapshot(), files)

    def test_a_failed_download_or_broken_entry_leaves_the_snapshot_untouched(self):
        bmp.fetch(self.snapshot, BASE_URL, self.getter(self.files(sample_catalog())))
        before = self.read_snapshot()
        renamed = self.files(sample_catalog())
        renamed["entries/push.json"] = renamed["entries/squat.json"].replace("スクワット".encode("utf-8"), b"x")

        missing = dict(renamed)
        del missing["entries/bike-tabata.json"]
        broken = dict(renamed)
        broken["entries/day-set.json"] = b"{not json"
        for label, files in (("missing", missing), ("broken", broken)):
            with self.subTest(label):
                with self.assertRaises(bmp.CatalogError):
                    bmp.fetch(self.snapshot, BASE_URL, self.getter(files))
                self.assertEqual(self.read_snapshot(), before)

    def test_only_https_base_urls(self):
        with self.assertRaisesRegex(bmp.CatalogError, "https"):
            bmp.fetch(self.snapshot, "file:///etc/", self.getter({}))


class RepositorySnapshotTest(unittest.TestCase):
    """リポジトリの写しと content/apps/ の生成物・サイトの設定が食い違っていないこと。"""

    @classmethod
    def setUpClass(cls):
        cls.items = bmp.load_snapshot(bmp.DEFAULT_SNAPSHOT_DIR)
        cls.pages = bmp.render_pages(cls.items)

    def test_committed_pages_match_the_snapshot(self):
        committed = {p.name for p in bmp.DEFAULT_OUT_DIR.glob("intervalian-menu*.md")}
        self.assertEqual(committed, set(self.pages), "build をやり直してください")
        for name, content in self.pages.items():
            with self.subTest(page=name):
                self.assertEqual((bmp.DEFAULT_OUT_DIR / name).read_text(encoding="utf-8"), content,
                                 "手で編集したか、build をやり直していません")

    def test_one_page_per_japanese_entry_in_the_index(self):
        index = json.loads((bmp.DEFAULT_SNAPSHOT_DIR / "index.json").read_text(encoding="utf-8"))
        japanese = [e for e in index["entries"] if e.get("language") == "ja"]
        self.assertEqual(len(self.pages), len(japanese) + 1)
        for kind in ("menu", "routine"):
            self.assertEqual(sum(1 for i in self.items if i.kind == kind),
                             sum(1 for e in japanese if e["type"] == kind))

    def test_every_snapshot_entry_file_is_listed_in_the_index(self):
        files = {f"entries/{p.name}" for p in (bmp.DEFAULT_SNAPSHOT_DIR / "entries").glob("*.json")}
        self.assertEqual(files, {i.entry_path for i in self.items})

    def test_the_word_for_home_comes_only_from_catalog_text(self):
        # scripts/tests/site-structure-test.sh の住居表現の検査は、生成したページの「自宅」だけを
        # 対象外にする。その「自宅」が固定の文言ではなく、カタログの文字列から来ていることを確かめる。
        def scrub(value):
            if isinstance(value, str):
                return value.replace("自宅", "")
            if isinstance(value, list):
                return [scrub(v) for v in value]
            return {k: scrub(v) for k, v in value.items()} if isinstance(value, dict) else value

        def scrubbed(relative: str) -> object:
            return scrub(json.loads((bmp.DEFAULT_SNAPSHOT_DIR / relative).read_text(encoding="utf-8")))

        items = bmp.read_catalog(
            scrubbed("index.json"), lambda path: json.dumps(scrubbed(path), ensure_ascii=False).encode("utf-8")
        )
        for name, page in bmp.render_pages(items).items():
            with self.subTest(page=name):
                self.assertNotIn("自宅", page)

    def test_page_titles_are_unique(self):
        titles = [re.search(r"^title: (.+)$", page, re.M).group(1) for page in self.pages.values()]
        self.assertEqual(len(titles), len(set(titles)))


class SiteWiringTest(unittest.TestCase):
    """生成スクリプトの定数がサイトの内容とずれていないこと。CI がこのテストを呼ぶことは
    scripts/blog-metrics/test_render_monthly_posts.py の PipelineWiringTest が確かめる。"""

    def read(self, relative: str) -> str:
        return (bmp.REPO_ROOT / relative).read_text(encoding="utf-8")

    def test_guide_links_use_the_real_titles_and_urls(self):
        for slug, (url, title) in bmp.GUIDES.items():
            with self.subTest(slug=slug):
                page = self.read(f"content/apps/intervalian-guide-{slug}.md")
                self.assertIn(f'title: "{title}"\n', page)
                self.assertIn(f"url: {url}\n", page)

    def test_store_urls_match_the_app_page(self):
        app = self.read("content/apps/intervalian.md")
        self.assertIn(f'url: "{bmp.APP_STORE_URL}"', app)
        self.assertIn(f'url: "{bmp.PLAY_STORE_URL}"', app)


if __name__ == "__main__":
    unittest.main()
