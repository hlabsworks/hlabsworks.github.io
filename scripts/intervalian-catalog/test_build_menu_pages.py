#!/usr/bin/env python3
"""build_menu_pages.py の unittest。ネットワークは使わない。

実行方法:
  cd scripts/intervalian-catalog && python3 -m unittest test_build_menu_pages -v
"""
from __future__ import annotations

import contextlib
import email.message
import http.client
import io
import json
import re
import sys
import tempfile
import unittest
import urllib.request
import urllib.response
import warnings
from pathlib import Path
from unittest import mock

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
    # 実際のカタログと同じく、menus は重複なしで持ち、順番と繰り返しは routine.items が表す。
    unique = list({menu["id"]: menu for menu in menus}.values())
    body = {"schemaVersion": 6, "routine": {"id": "r", "name": title, "items": items}, "menus": unique}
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


def component_catalog() -> list[tuple[dict, dict]]:
    """曜日つきのルーティン 1 件と、その中の 3 件(部品 2 件と単体のメニュー 1 件)のメニュー。"""
    warmup = menu_body("ウォームアップ", steps=[step("足踏み", 60)])
    main = menu_body("メイン", sets=3)
    plank = menu_body("体幹", steps=[step("プランク", 60)])
    return [
        menu_entry("mon-push-warmup", "月曜ウォームアップ(1分)", warmup, category="strength"),
        menu_entry("mon-push-main", "月曜メイン: 押す(3分)", main, category="strength"),
        menu_entry("plank", "プランク 1分", plank, category="strength"),
        routine_entry("mon-push", "月曜: 押す（自宅10分）", [warmup, main, plank],
                      ["mon-push-warmup", "mon-push-main", "plank"], category="strength"),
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


@contextlib.contextmanager
def fake_network(answer):
    """urllib の下回り(HTTP と HTTPS の接続)を差し替え、ネットワークに出ずに応答させる。

    answer(url) は (状態コード, 本文, ヘッダー) を返すか、例外を送出する。本文は bytes か、
    read() を持つもの。urllib の転送の処理はそのまま動く。
    """
    def opened(_handler, request):
        code, body, headers = answer(request.full_url)
        message = email.message.Message()
        for key, value in headers.items():
            message[key] = value
        stream = body if hasattr(body, "read") else io.BytesIO(body)
        response = urllib.response.addinfourl(stream, message, request.full_url, code)
        response.msg = "OK" if code == 200 else "Found"
        return response

    with mock.patch.object(urllib.request.HTTPSHandler, "https_open", opened), \
            mock.patch.object(urllib.request.HTTPHandler, "http_open", opened):
        yield


class TempDirTestCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.snapshot = self.tmp / "snapshot"
        self.out = self.tmp / "out"
        self.out.mkdir()
        # やり方ページとメニューの対応表は実際の id を持つので、合成カタログのテストでは空にする。
        self.use_guide_menus({})

    def use_guide_menus(self, table: dict[str, tuple[str, ...]]) -> None:
        patcher = mock.patch.object(bmp, "GUIDE_MENUS", table)
        patcher.start()
        self.addCleanup(patcher.stop)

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

    def test_title_names_what_is_on_the_page_and_the_total_time(self):
        cases = [
            ("menu", "腕立て", 150, "腕立てのメニューとタイマー設定（約 3 分）"),
            ("menu", "腕立て", 180, "腕立てのメニューとタイマー設定（3 分）"),
            ("routine", "朝のフルセット", 2000, "朝のフルセットのルーティンとタイマー設定（約 33 分）"),
            ("routine", "就寝前ルーティン", 840, "就寝前ルーティンとタイマー設定（14 分）"),
        ]
        for kind, name, seconds, title in cases:
            with self.subTest(name=name, seconds=seconds):
                self.assertEqual(bmp.page_title(kind, name, seconds), title)

    def test_a_time_already_in_the_name_is_not_repeated(self):
        for name in ("脂肪燃焼タバタ 2ラウンド(12分)", "背中（自宅33分）", "インターバルウォーキング 30分", "学習ブロック(2時間)",
                     "プランク 1分×3セット(4分)"):
            with self.subTest(name=name):
                self.assertEqual(bmp.page_title("menu", name, 100), f"{name}のメニューとタイマー設定")

    def test_a_split_count_is_not_a_time(self):
        self.assertEqual(bmp.page_title("menu", "3分割メニュー例", 90), "3分割メニュー例のメニューとタイマー設定（約 2 分）")

    def test_the_length_of_one_round_or_set_is_not_the_total_time(self):
        for name, seconds, about in (
            ("ボクシング 3分×12ラウンド", 2850, "約 48 分"),
            ("プランク 1分×3セット", 250, "約 4 分"),
            ("ボクシング 3分 × 6ラウンド", 1470, "約 25 分"),
        ):
            with self.subTest(name=name):
                self.assertEqual(bmp.page_title("menu", name, seconds), f"{name}のメニューとタイマー設定（{about}）")

    def test_timer_in_the_name_is_not_repeated_in_the_title(self):
        for kind, name, seconds, title in (
            ("menu", "15分片付けタイマー", 900, "15分片付けタイマーのメニューと設定"),
            ("routine", "朝タイマールーティン", 600, "朝タイマールーティンと設定（10 分）"),
        ):
            with self.subTest(name=name):
                self.assertEqual(bmp.page_title(kind, name, seconds), title)

    def test_first_sentence_is_cut_at_the_full_stop_or_the_limit(self):
        self.assertEqual(bmp.first_sentence("一文目。二文目。"), "一文目。")
        self.assertEqual(bmp.first_sentence("あ" * 79 + "。い"), "あ" * 79 + "。")
        self.assertEqual(bmp.first_sentence("あ" * 100), "あ" * 79 + "…")

    def test_a_long_sentence_is_cut_at_the_last_comma_before_the_limit(self):
        # 語の途中で切らない。上限より後の読点は使わない。
        text = "あ" * 30 + "、" + "い" * 20 + "、" + "う" * 40 + "、え"
        self.assertEqual(bmp.first_sentence(text), "あ" * 30 + "、" + "い" * 20 + "…")

    def test_play_store_referrer_is_percent_encoded(self):
        self.assertEqual(
            bmp.play_url("intervalian_menus"),
            "https://play.google.com/store/apps/details?id=com.hlabsworks.intervalian"
            "&referrer=utm_source%3Dhlabsworks.com%26utm_medium%3Dreferral%26utm_campaign%3Dintervalian_menus",
        )


class MenuPageTest(TempDirTestCase):
    def test_menu_page_shows_timing_howto_and_links(self):
        page = self.pages(sample_catalog())["intervalian-menu-squat.md"]

        self.assertIn('title: "スクワット(3分)のメニューとタイマー設定"\n', page)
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
        self.assertNotIn("(/apps/intervalian/guides/interval-walking/)", bike)
        # 当てはまるやり方ページが無くても、一覧へのリンクは出す。
        self.assertIn("### やり方ページ\n\n- [やり方ページの一覧](/apps/intervalian/guides/)\n", pages["intervalian-menu-squat.md"])

    def test_walking_menus_link_the_interval_walking_guide(self):
        catalog = [menu_entry("walk", "脂肪燃焼ウォーキング インターバル(35分)", tags=["cardio"])]
        page = self.pages(catalog)["intervalian-menu-walk.md"]
        self.assertIn("(/apps/intervalian/guides/interval-walking/)", page)

    def test_related_menus_stay_in_the_group_and_exclude_itself(self):
        catalog = [menu_entry(f"m{n}", f"筋トレ{n}", category="strength") for n in range(8)]
        catalog.append(menu_entry("other", "勉強", category="study"))
        pages = self.pages(catalog)
        related = re.findall(r"- \[[^\]]*\]\(/apps/intervalian/menus/([^/]+)/\)", pages["intervalian-menu-m6.md"])
        self.assertEqual(related, ["m7", "m0", "m1", "m2", "m3"])
        self.assertNotIn("同じ種類のメニュー", pages["intervalian-menu-other.md"])


class FoldedMenuTest(TempDirTestCase):
    def test_a_menu_folded_under_a_routine_says_how_to_reveal_it(self):
        pages = self.pages(sample_catalog())
        self.assertIn(
            "2. 「スクワット\\(3分\\)」を選びます。一覧では、このメニューはルーティンの中に折りたたまれています。"
            "ルーティン「1日セット」の展開ボタン（下向きの矢印）をタップすると出てきます。\n",
            pages["intervalian-menu-squat.md"],
        )

    def test_a_menu_outside_any_routine_and_a_routine_page_have_no_such_note(self):
        pages = self.pages(sample_catalog())
        self.assertIn("2. 「腕立て」を選びます。\n", pages["intervalian-menu-push.md"])
        self.assertNotIn("折りたたまれて", pages["intervalian-menu-day-set.md"])

    def test_every_routine_that_folds_the_menu_is_named_in_catalog_order(self):
        catalog = sample_catalog()
        catalog.append(routine_entry("night-set", "夜セット", [catalog[0][1]["menu"]], ["squat"]))
        self.assertIn("ルーティン「1日セット」か「夜セット」の展開ボタン", self.pages(catalog)["intervalian-menu-squat.md"])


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
        squat = body["menus"][0]
        entry["estimatedSeconds"] += total_of(dict(squat, sets=1)) - total_of(squat)
        page = self.pages(catalog)["intervalian-menu-day-set.md"]
        self.assertIn("1. [スクワット\\(3分\\)](/apps/intervalian/menus/squat/)（1 分 10 秒）", page)


class DisplayNameTest(TempDirTestCase):
    """ルーティンに含まれるメニューの名前とステップ名は、names.ja(無ければ name)を出す。"""

    def test_the_japanese_names_replace_the_plain_ones(self):
        segment = step("原名ステップ", 60)
        segment["names"] = {"ja": "表示ステップ", "en": "Step"}
        menu = menu_body("原名メニュー", steps=[segment], description="流れ", names={"ja": "表示メニュー", "en": "Menu"})
        pages = self.pages([menu_entry("solo", "単体", menu), routine_entry("set", "セット", [menu], [])])
        routine = pages["intervalian-menu-set.md"]
        self.assertIn("1. 表示メニュー（1 分 10 秒）\n", routine)
        self.assertIn("### 1. 表示メニュー\n", routine)
        for name in ("intervalian-menu-set.md", "intervalian-menu-solo.md"):
            with self.subTest(page=name):
                self.assertIn("| 1 | アクション | 表示ステップ | 1 分 |  |", pages[name])
                self.assertNotIn("原名", pages[name])

    def test_the_plain_name_is_used_without_a_japanese_one(self):
        # "no ja" のときアプリは en を出すが、日本語のページなので name にする。
        for label, names in (("no names", None), ("no ja", {"en": "x"}), ("empty", {"ja": ""}), ("blank", {"ja": " "})):
            with self.subTest(label):
                segment = step("原名ステップ", 60)
                menu = menu_body("原名メニュー", steps=[segment])
                if names is not None:
                    menu["names"] = segment["names"] = names
                page = self.pages([routine_entry("set", "セット", [menu], [])])["intervalian-menu-set.md"]
                self.assertIn("### 1. 原名メニュー\n", page)
                self.assertIn("| 1 | アクション | 原名ステップ | 1 分 |  |", page)


class ComponentTest(TempDirTestCase):
    """ルーティンの部品のメニュー(個別ページを作らない)と、ルーティンとメニューの相互リンク。"""

    def test_components_get_no_page_and_nothing_links_to_them(self):
        pages = self.pages(component_catalog())
        self.assertEqual(sorted(pages), ["intervalian-menu-mon-push.md", "intervalian-menu-plank.md", "intervalian-menus.md"])
        for name, page in pages.items():
            with self.subTest(page=name):
                self.assertNotRegex(page, r"/apps/intervalian/menus/mon-push-(warmup|main)/")

    def test_a_component_needs_both_the_id_prefix_and_the_reference(self):
        # id の形だけ(mon-push-extra)のメニューも、参照されるだけ(plank)のメニューも部品ではない。
        catalog = component_catalog() + [menu_entry("mon-push-extra", "月曜の追加", category="strength")]
        pages = self.pages(catalog)
        self.assertIn("intervalian-menu-mon-push-extra.md", pages)
        self.assertIn("intervalian-menu-plank.md", pages)

    def test_routine_page_says_where_each_member_is_published_on_its_own(self):
        page = self.pages(component_catalog())["intervalian-menu-mon-push.md"]
        self.assertIn("### 1. ウォームアップ\n\nカタログでは『月曜ウォームアップ\\(1分\\)』として、単体のメニューでも公開しています。\n", page)
        self.assertIn("### 2. メイン\n\nカタログでは『月曜メイン\\: 押す\\(3分\\)』として、", page)
        self.assertIn("### 3. 体幹\n\nこのメニューだけのページ: [プランク 1分](/apps/intervalian/menus/plank/)\n", page)
        self.assertIn("1. ウォームアップ（", page)
        self.assertIn("3. [プランク 1分](/apps/intervalian/menus/plank/)（", page)

    def test_breaks_between_menus_are_not_counted_in_menu_entry_ids(self):
        # menuEntryIds は、合間の休憩(休憩だけのメニュー)を除いた routine.items の順に並ぶ。
        page = self.pages(sample_catalog())["intervalian-menu-day-set.md"]
        self.assertEqual(page.count("このメニューだけのページ: "), 2)
        self.assertNotIn("カタログでは", page, "部品を持たないルーティンには出さない")

    def test_menu_page_links_the_routines_that_include_it(self):
        pages = self.pages(component_catalog())
        self.assertIn(
            "### このメニューを含むルーティン\n\n- [月曜\\: 押す（自宅10分）](/apps/intervalian/menus/mon-push/)（",
            pages["intervalian-menu-plank.md"],
        )
        self.assertNotIn("このメニューを含むルーティン", self.pages(sample_catalog())["intervalian-menu-push.md"])

    def test_references_that_cannot_be_matched_give_no_sentence_and_no_link(self):
        english = index_entry("en-plank", "plank", 70, language="en")
        cases = [
            # (内容, menuEntryIds, 部品の文の数, 単体ページへの行の数)
            ("menuEntryIds が無い", None, 0, 0),
            ("目録に無い id", ["nowhere-a", "nowhere-b", "plank"], 0, 1),
            ("別の言語の項目", ["mon-push-warmup", "mon-push-main", "en-plank"], 2, 0),
            ("数が足りない", ["mon-push-warmup", "mon-push-main"], 0, 0),
            ("数が多い", ["mon-push-warmup", "mon-push-main", "plank", "plank"], 0, 0),
            ("順番が違い中身が合わない", ["mon-push-main", "mon-push-warmup", "plank"], 0, 1),
            ("ルーティンを指す", ["mon-push", "mon-push-main", "plank"], 1, 1),
        ]
        for label, member_ids, sentences, lines in cases:
            with self.subTest(label):
                catalog = component_catalog()
                if member_ids is None:
                    del catalog[3][0]["menuEntryIds"]
                else:
                    catalog[3][0]["menuEntryIds"] = member_ids
                page = self.pages(catalog, extra_entries=[english])["intervalian-menu-mon-push.md"]
                self.assertEqual(page.count("として、単体のメニューでも公開しています。"), sentences)
                self.assertEqual(page.count("このメニューだけのページ: "), lines)

    def test_build_warns_about_routines_it_cannot_match(self):
        for member_ids, warned in ((["mon-push-warmup", "mon-push-main", "plank"], False), (["plank"], True)):
            with self.subTest(member_ids=member_ids):
                catalog = component_catalog()
                catalog[3][0]["menuEntryIds"] = member_ids
                write_snapshot(self.snapshot, catalog)
                stderr = io.StringIO()
                with contextlib.redirect_stderr(stderr), contextlib.redirect_stdout(io.StringIO()):
                    code = bmp.main(["build", "--snapshot", str(self.snapshot), "--out", str(self.out)])
                self.assertEqual(code, 0)
                self.assertEqual("mon-push" in stderr.getvalue(), warned, stderr.getvalue())

    def test_a_page_that_turned_into_a_component_is_deleted(self):
        catalog = component_catalog()
        del catalog[3][0]["menuEntryIds"]
        write_snapshot(self.snapshot, catalog)
        bmp.build(self.snapshot, self.out)
        self.assertTrue((self.out / "intervalian-menu-mon-push-main.md").is_file())

        write_snapshot(self.snapshot, component_catalog())
        bmp.build(self.snapshot, self.out)

        self.assertEqual(
            sorted(p.name for p in self.out.iterdir()),
            ["intervalian-menu-mon-push.md", "intervalian-menu-plank.md", "intervalian-menus.md"],
        )


class GuideMenuTest(TempDirTestCase):
    """やり方ページとメニューの明示の対応表。"""

    def setUp(self):
        super().setUp()
        self.guides = self.tmp / "guides"
        self.guides.mkdir()
        (self.guides / "intervalian-guide-tabata.md").write_text("---\n---\n", encoding="utf-8")
        patcher = mock.patch.object(bmp, "GUIDE_DIR", self.guides)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_a_mapped_menu_shows_one_line_to_its_guide(self):
        self.use_guide_menus({"tabata": ("bike-tabata", "push")})
        pages = self.pages(sample_catalog())
        url, title = bmp.GUIDES["tabata"]
        line = f"このメニューのやり方: [{title}]({url})"
        for name in ("intervalian-menu-bike-tabata.md", "intervalian-menu-push.md"):
            with self.subTest(page=name):
                self.assertIn(f"\n\n{line}\n\n{bmp.TIMER_HEADING}\n", pages[name])
                # 関連の欄で同じページへのリンクを繰り返さない。
                self.assertEqual(pages[name].count(f"]({url})"), 1)
        self.assertNotIn("このメニューのやり方", pages["intervalian-menu-squat.md"])

    def assert_build_fails(self, catalog, message: str):
        write_snapshot(self.snapshot, catalog)
        with self.assertRaisesRegex(bmp.CatalogError, message):
            bmp.build(self.snapshot, self.out)
        self.assertEqual(list(self.out.iterdir()), [], "失敗したときは何も書かない")

    def test_the_build_fails_when_a_mapped_menu_has_no_page(self):
        for label, catalog, menu_id in (
            ("unknown id", sample_catalog(), "nowhere"),
            ("a routine", sample_catalog(), "day-set"),
            ("a part of a routine", component_catalog(), "mon-push-warmup"),
        ):
            with self.subTest(label):
                self.use_guide_menus({"tabata": (menu_id,)})
                self.assert_build_fails(catalog, menu_id)

    def test_the_build_fails_when_the_guide_page_is_missing(self):
        self.use_guide_menus({"pomodoro": ("push",)})
        self.assert_build_fails(sample_catalog(), "intervalian-guide-pomodoro.md")

    def test_the_build_succeeds_when_the_table_matches(self):
        self.use_guide_menus({"tabata": ("bike-tabata",)})
        write_snapshot(self.snapshot, sample_catalog())
        bmp.build(self.snapshot, self.out)
        self.assertTrue((self.out / "intervalian-menu-bike-tabata.md").is_file())


class CautionNoteTest(TempDirTestCase):
    def test_exercise_menus_show_it_before_the_related_links(self):
        catalog = [menu_entry(g, g, category=g) for g in ("hiit", "strength", "cardio", "stretch", "sports", "health")]
        catalog.append(menu_entry("bike", "bike", tags=["cycling"]))
        pages = self.pages(catalog)
        for entry, _ in catalog:
            with self.subTest(entry["id"]):
                page = pages[f"intervalian-menu-{entry['id']}.md"]
                self.assertIn(bmp.CAUTION_NOTE, page)
                self.assertLess(page.index(bmp.CAUTION_NOTE), page.index("\n## 関連"))
        self.assertNotIn(bmp.CAUTION_NOTE, pages["intervalian-menus.md"])

    def test_study_life_and_music_menus_do_not_show_it(self):
        catalog = [menu_entry(g, g, category=g) for g in ("study", "life", "music")]
        catalog.append(menu_entry("unclassified", "u", tags=["unknown"]))
        pages = self.pages(catalog)
        for entry, _ in catalog:
            with self.subTest(entry["id"]):
                self.assertNotIn(bmp.CAUTION_NOTE, pages[f"intervalian-menu-{entry['id']}.md"])

    def test_routines_show_it_unless_every_menu_is_for_study(self):
        study = menu_body("暗記", steps=[step("暗記", 60)])
        stretch = menu_body("体操", steps=[step("伸ばす", 60)])
        gap = menu_body("合間", steps=[step("休憩", 30, kind=2)], prepareSeconds=0)
        no_ids_study = routine_entry("no-ids-study", "参照なし学習", [study], ["s1"], category="study")
        no_ids_strength = routine_entry("no-ids-strength", "参照なし筋トレ", [stretch], ["h1"], category="strength")
        del no_ids_study[0]["menuEntryIds"]
        del no_ids_strength[0]["menuEntryIds"]
        catalog = [
            menu_entry("s1", "暗記", study, category="study"),
            menu_entry("h1", "体操", stretch, category="health"),
            routine_entry("study-only", "勉強だけ", [study, gap, study], ["s1", "s1"], category="study"),
            routine_entry("mixed", "勉強と体操", [study, stretch], ["s1", "h1"], category="study"),
            no_ids_study,
            no_ids_strength,
        ]
        pages = self.pages(catalog)
        for routine_id, shown in (("study-only", False), ("mixed", True),
                                  ("no-ids-study", False), ("no-ids-strength", True)):
            with self.subTest(routine_id):
                self.assertEqual(bmp.CAUTION_NOTE in pages[f"intervalian-menu-{routine_id}.md"], shown)


class IndexPageTest(TempDirTestCase):
    def test_index_groups_menus_and_lists_routines_separately(self):
        page = self.pages(sample_catalog())["intervalian-menus.md"]
        self.assertIn('title: "Intervalian の公開メニュー一覧（時間配分とタイマー設定）"\n', page)
        self.assertIn("url: /apps/intervalian/menus/\n", page)
        self.assertIn("日本語のメニュー 3 件とルーティン 1 件", page)
        self.assertLess(page.index(bmp.DISCLOSURE), page.index("\n## "))
        self.assertEqual(page.count("](/apps/intervalian/guides/)"), 1)
        headings = re.findall(r"^## (.+)$", page, re.M)
        self.assertEqual(headings, ["筋力トレーニング", "サイクリング", "組み合わせのルーティン", "Intervalian を入れる"])
        self.assertIn("- [スクワット\\(3分\\)](/apps/intervalian/menus/squat/)（2 分 40 秒・初級）— ", page)
        for entry_id in ("squat", "push", "bike-tabata", "day-set"):
            self.assertIn(f"(/apps/intervalian/menus/{entry_id}/)", page)

    def test_weekday_items_have_their_own_section_in_week_order(self):
        ride = menu_body("ライド", steps=[step("こぐ", 60)])
        push = menu_body("押す")
        catalog = [
            menu_entry("sat-pm-recovery", "土曜午後: リカバリー", category="health"),
            routine_entry("sat-am-ride", "土曜午前: ライド", [ride], ["sat-am-ride-main"], category="cycling"),
            menu_entry("sat-am-ride-main", "土曜午前メイン", ride, tags=["cycling"]),
            routine_entry("mon-push", "月曜: 押す", [push], ["squat"], category="strength"),
            menu_entry("squat", "スクワット", push, category="strength"),
            routine_entry("weekend", "週末セット", [push], ["squat"], category="strength"),
        ]
        page = self.pages(catalog)["intervalian-menus.md"]

        headings = re.findall(r"^## (.+)$", page, re.M)
        self.assertEqual(
            headings,
            ["筋力トレーニング", "組み合わせのルーティン", "1 週間のトレーニング（月曜〜日曜）", "Intervalian を入れる"],
        )
        week = page.split("## 1 週間のトレーニング（月曜〜日曜）", 1)[1].split("## Intervalian を入れる", 1)[0]
        self.assertEqual(
            re.findall(r"\(/apps/intervalian/menus/([a-z0-9-]+)/\)", week),
            ["mon-push", "sat-am-ride", "sat-pm-recovery"],
        )
        self.assertEqual(page.count("(/apps/intervalian/menus/sat-pm-recovery/)"), 1, "分類の節に重ねて並べない")
        self.assertIn("日本語のメニュー 2 件とルーティン 3 件", page)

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
        "https://evil.invalid : \\ `code`\n改行\r\n## 見出し\n</div>\n<div class=\"app-steps\">"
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
                own_html = [*bmp._store_links(), "</div>",
                            *(f'<div class="{c}">' for c in (bmp.TIMING_TABLE_CLASS, bmp.STEPS_TABLE_CLASS))]
                lines = body.split("\n")
                # タイマーの手順のデータは Markdown ではない(test_intervalian_timer.py が中身を確かめる)。
                if bmp.TIMER_OPEN in lines:
                    start = lines.index(bmp.TIMER_OPEN)
                    del lines[start:start + 3]
                text = "\n".join(line for line in lines if line not in own_html)
                unescaped = re.sub(r"\\.", "", text)
                for forbidden in ("<", "{{", "{%", "](javascript", "://", "`"):
                    self.assertNotIn(forbidden, unescaped)
                self.assertNotRegex(unescaped, r"(?m)^## 見出し")
                # 上で除いた囲みの行に紛れて、カタログの文字列が囲みを閉じたり開いたりしていない。
                lines = body.split("\n")
                tables = sum(line.startswith(("| 項目 |", "| 順 |")) for line in lines)
                self.assertEqual((lines.count("</div>"), sum(line.startswith("<div") for line in lines)),
                                 (tables, tables))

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

    def test_names_must_be_a_map_of_strings(self):
        for holder in ("menu", "step"):
            for names, message in (("x", "names: オブジェクトではありません"), ({"ja": 1}, "names: ja が文字列ではありません")):
                with self.subTest(holder=holder, names=names):
                    entry, body = menu_entry("ok", "ok")
                    target = body["menu"] if holder == "menu" else body["menu"]["segments"][0]
                    target["names"] = names
                    self.assert_build_fails([(entry, body)], message)

    def test_a_japanese_name_does_not_replace_the_required_plain_name(self):
        for holder in ("menu", "step"):
            with self.subTest(holder):
                entry, body = menu_entry("ok", "ok")
                target = body["menu"] if holder == "menu" else body["menu"]["segments"][0]
                target["names"] = {"ja": "表示名"}
                del target["name"]
                self.assert_build_fails([(entry, body)], "name が無い")

    def test_estimated_seconds_must_match_the_steps(self):
        # 目録の秒数(題名と説明に出る)と、ステップから計算した合計(表に出る)が食い違うページは作らない。
        for label, position, entry_id in (("menu", 0, "squat"), ("routine", 3, "day-set")):
            with self.subTest(label):
                catalog = sample_catalog()
                catalog[position][0]["estimatedSeconds"] += 1
                self.assert_build_fails(catalog, f"{entry_id}.*estimatedSeconds")

    def test_too_deeply_nested_json_is_reported(self):
        write_snapshot(self.snapshot, [menu_entry("ok", "ok")])
        (self.snapshot / "entries" / "ok.json").write_bytes(b"[" * 200_000 + b"]" * 200_000)
        with self.assertRaisesRegex(bmp.CatalogError, "JSON"):
            bmp.load_snapshot(self.snapshot)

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

    def test_a_string_that_cannot_be_written_as_utf8_leaves_the_output_untouched(self):
        # "\ud800" は JSON としては読めるが UTF-8 に書けない。読み取りで断らないと、書き出しの途中で落ちる。
        write_snapshot(self.snapshot, sample_catalog())
        bmp.build(self.snapshot, self.out)
        before = {p.name: p.read_bytes() for p in self.out.iterdir()}

        def in_step_name():
            entry, body = sample_catalog()[0]
            body["menu"]["segments"][0]["name"] = "\ud800"
            return entry["entryPath"], body

        def in_index_title():
            index = json.loads((self.snapshot / "index.json").read_text(encoding="utf-8"))
            index["entries"][1]["title"]["ja"] = "\ud800"
            return "index.json", index

        for label, broken in (("step name", in_step_name), ("index title", in_index_title)):
            with self.subTest(label):
                write_snapshot(self.snapshot, sample_catalog())
                path, document = broken()
                # ensure_ascii(既定)なら、"\ud800" の表記のまま書ける。
                (self.snapshot / path).write_text(json.dumps(document), encoding="utf-8")
                stderr = io.StringIO()
                with contextlib.redirect_stderr(stderr):
                    code = bmp.main(["build", "--snapshot", str(self.snapshot), "--out", str(self.out)])
                self.assertEqual(code, 1)
                self.assertRegex(stderr.getvalue(), r"\Abuild_menu_pages\.py: [^\n]*UTF-8[^\n]*\n\Z")
                self.assertEqual({p.name: p.read_bytes() for p in self.out.iterdir()}, before)

    def test_an_id_too_long_for_a_file_name_is_rejected(self):
        for length in (101, 260):
            with self.subTest(length=length):
                entry, body = menu_entry("ok", "ok")
                entry["id"] = "a" * length
                self.assert_build_fails([(entry, body)], "id が不正")

    def test_the_longest_allowed_id_is_written(self):
        entry, body = menu_entry("ok", "ok")
        entry["id"] = "a" * 100
        write_snapshot(self.snapshot, [(entry, body)])
        bmp.build(self.snapshot, self.out)
        self.assertTrue((self.out / f"intervalian-menu-{'a' * 100}.md").is_file())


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

    def test_nothing_is_deleted_or_written_when_a_page_cannot_be_encoded(self):
        self.build(sample_catalog())
        before = {p.name: p.read_bytes() for p in self.out.iterdir()}
        pages = {"intervalian-menu-new.md": "new\n", "intervalian-menus.md": "\ud800"}
        with self.assertRaises(UnicodeEncodeError):
            bmp.write_pages(pages, self.out)
        self.assertEqual({p.name: p.read_bytes() for p in self.out.iterdir()}, before)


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

    def test_fetch_stores_japanese_entries_indented_and_drops_stale_ones(self):
        english = index_entry("english", "en", 10, language="en")
        files = self.files(sample_catalog(), [english])
        # 公開中の index.json と同じ、字下げの無い 1 行。
        self.assertFalse(any(b"\n" in data for data in files.values()))
        (self.snapshot / "entries").mkdir(parents=True)
        (self.snapshot / "entries" / "retired.json").write_text("{}", encoding="utf-8")
        requested = []

        items = bmp.fetch(self.snapshot, BASE_URL, self.getter(files, requested))

        self.assertEqual([i.id for i in items], ["squat", "push", "bike-tabata", "day-set"])
        self.assertNotIn("entries/english.json", requested)
        expected = {
            name: (json.dumps(json.loads(data), ensure_ascii=False, indent=2) + "\n").encode("utf-8")
            for name, data in files.items()
        }
        self.assertEqual(self.read_snapshot(), expected)
        bmp.fetch(self.snapshot, BASE_URL, self.getter(files))
        self.assertEqual(self.read_snapshot(), expected)

    def test_a_file_that_cannot_be_indented_leaves_the_snapshot_untouched(self):
        # 字下げ付きの書き出しは、読み取りより浅い入れ子で失敗する版の Python(3.12)がある。
        # 最後にそろえる index.json だけを失敗させて、先の項目も書き換わらないことを確かめる。
        bmp.fetch(self.snapshot, BASE_URL, self.getter(self.files(sample_catalog())))
        before = self.read_snapshot()
        renamed = self.files(sample_catalog())
        renamed["entries/push.json"] = renamed["entries/push.json"].replace("腕立て".encode("utf-8"), b"x")
        real_dumps = json.dumps

        def dumps(value, **options):
            if options.get("indent") and "catalogVersion" in value:
                raise RecursionError
            return real_dumps(value, **options)

        with mock.patch.object(json, "dumps", dumps):
            with self.assertRaisesRegex(bmp.CatalogError, "index.json: 入れ子"):
                bmp.fetch(self.snapshot, BASE_URL, self.getter(renamed))
        self.assertEqual(self.read_snapshot(), before)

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
        for url in ("file:///etc/", "http://example.invalid/catalog/v1/"):
            with self.subTest(url):
                with self.assertRaisesRegex(bmp.CatalogError, "https"):
                    bmp.fetch(self.snapshot, url, self.getter({}))

    def served(self, files, redirects=None):
        """fake_network の answer。redirects にある URL は 302、ほかはファイル名で応える。"""
        redirects = redirects or {}

        def answer(url):
            if url in redirects:
                return 302, b"", {"Location": redirects[url]}
            return 200, files[url.split("/catalog/v1/", 1)[1]], {}
        return answer

    def test_redirects_are_followed_only_to_https_on_the_same_host(self):
        files = self.files(sample_catalog())
        with fake_network(self.served(files)):
            bmp.fetch(self.snapshot, BASE_URL)
        before = self.read_snapshot()
        renamed = dict(files)
        renamed["entries/push.json"] = renamed["entries/push.json"].replace("腕立て".encode("utf-8"), b"x")
        for label, source, target in (
            ("other host", "index.json", "https://other.invalid/catalog/v1/index.json"),
            ("plain http", "index.json", "http://example.invalid/catalog/v1/index.json"),
            ("entry to another host", "entries/push.json", "https://other.invalid/catalog/v1/entries/push.json"),
        ):
            with self.subTest(label):
                with fake_network(self.served(renamed, {BASE_URL + source: target})):
                    with self.assertRaisesRegex(bmp.CatalogError, "転送"):
                        bmp.fetch(self.snapshot, BASE_URL)
                self.assertEqual(self.read_snapshot(), before)

    def fetch_cli(self, answer) -> tuple[int, str]:
        stderr = io.StringIO()
        with fake_network(answer), contextlib.redirect_stderr(stderr), warnings.catch_warnings():
            # 転送の途中で失敗すると urllib が応答を閉じないまま捨てる。通常の実行では ResourceWarning は
            # 表示されないので、ここでも止める(unittest は表示する設定にする)。
            warnings.simplefilter("ignore", ResourceWarning)
            code = bmp.main(["fetch", "--snapshot", str(self.snapshot), "--base-url", BASE_URL])
        return code, stderr.getvalue()

    def assert_fetch_cli_fails_and_keeps_the_snapshot(self, answer, message: str) -> None:
        with fake_network(self.served(self.files(sample_catalog()))):
            bmp.fetch(self.snapshot, BASE_URL)
        before = self.read_snapshot()
        code, stderr = self.fetch_cli(answer)
        self.assertEqual(code, 1)
        self.assertRegex(stderr, rf"\Abuild_menu_pages\.py: [^\n]*{message}[^\n]*\n\Z")
        self.assertEqual(self.read_snapshot(), before)

    def test_fetching_a_string_that_cannot_be_written_as_utf8_is_reported(self):
        files = self.files(sample_catalog())
        files["entries/squat.json"] = files["entries/squat.json"].replace("スクワット".encode("utf-8"), rb"\ud800")
        self.assert_fetch_cli_fails_and_keeps_the_snapshot(self.served(files), "UTF-8")

    def test_a_broken_redirect_target_is_reported(self):
        files = self.files(sample_catalog())
        answer = self.served(files, {BASE_URL + "index.json": "https://[::1"})
        self.assert_fetch_cli_fails_and_keeps_the_snapshot(answer, "取得できませんでした")

    def test_a_broken_base_url_is_reported(self):
        with fake_network(lambda url: self.fail("通信しない")):
            with self.assertRaisesRegex(bmp.CatalogError, "取得できませんでした"):
                bmp.fetch(self.snapshot, "https://[::1/")
        self.assertEqual(self.read_snapshot(), {})

    def test_an_entry_path_too_long_for_a_file_name_is_rejected_before_anything_is_written(self):
        entry, body = menu_entry("ok", "ok")
        entry["entryPath"] = f"entries/{'a' * 260}.json"
        with self.assertRaisesRegex(bmp.CatalogError, "entryPath が不正"):
            bmp.fetch(self.snapshot, BASE_URL, self.getter(self.files([(entry, body)])))
        self.assertEqual(self.read_snapshot(), {})

    def test_a_redirect_on_the_same_host_is_followed(self):
        files = self.files(sample_catalog())
        files["moved.json"] = files["index.json"]
        with fake_network(self.served(files, {BASE_URL + "index.json": BASE_URL + "moved.json"})):
            items = bmp.fetch(self.snapshot, BASE_URL)
        self.assertEqual(len(items), 4)

    def test_broken_connections_are_reported_and_leave_the_snapshot_untouched(self):
        files = self.files(sample_catalog())
        with fake_network(self.served(files)):
            bmp.fetch(self.snapshot, BASE_URL)
        before = self.read_snapshot()

        class Truncated(io.BytesIO):
            def read(self, *args):
                raise http.client.IncompleteRead(b"x")

        class Slow(io.BytesIO):
            def read(self, *args):
                raise TimeoutError("timed out")

        def raising(error):
            def answer(url):
                raise error
            return answer

        for label, answer in (
            ("timeout on open", raising(TimeoutError("timed out"))),
            ("bad status line", raising(http.client.BadStatusLine("garbage"))),
            ("truncated body", lambda url: (200, Truncated(), {})),
            ("timeout while reading", lambda url: (200, Slow(), {})),
        ):
            with self.subTest(label):
                with fake_network(answer):
                    with self.assertRaisesRegex(bmp.CatalogError, "取得できませんでした"):
                        bmp.fetch(self.snapshot, BASE_URL)
                self.assertEqual(self.read_snapshot(), before)

    def test_a_response_over_the_limit_is_rejected(self):
        for size, rejected in ((bmp.MAX_DOWNLOAD_BYTES, False), (bmp.MAX_DOWNLOAD_BYTES + 1, True)):
            with self.subTest(size=size):
                with fake_network(lambda url: (200, b"x" * size, {})):
                    if rejected:
                        with self.assertRaisesRegex(bmp.CatalogError, "大きすぎます"):
                            bmp.http_get(BASE_URL + "index.json")
                    else:
                        self.assertEqual(len(bmp.http_get(BASE_URL + "index.json")), size)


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

    def test_one_page_per_japanese_entry_except_routine_parts(self):
        index = json.loads((bmp.DEFAULT_SNAPSHOT_DIR / "index.json").read_text(encoding="utf-8"))
        japanese = [e for e in index["entries"] if e.get("language") == "ja"]
        menu_ids = {e["id"] for e in japanese if e["type"] == "menu"}
        parts = {
            member for e in japanese if e["type"] == "routine" for member in e.get("menuEntryIds", [])
            if member in menu_ids and member.startswith(f"{e['id']}-")
        }
        expected = {f"intervalian-menu-{e['id']}.md" for e in japanese if e["id"] not in parts}
        self.assertEqual(set(self.pages), expected | {"intervalian-menus.md"})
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

    def test_the_committed_snapshot_is_indented(self):
        snapshot = bmp.DEFAULT_SNAPSHOT_DIR
        for path in [snapshot / "index.json", *sorted((snapshot / "entries").glob("*.json"))]:
            with self.subTest(path.name):
                data = path.read_bytes()
                self.assertEqual(data, bmp._indented(data, path.name), "fetch をやり直してください")

    def test_every_table_is_wrapped_as_markdown(self):
        # 開きタグの後と閉じタグの前に空行が無いと、中身が表にならず文字のまま出る。
        classes = {"| 項目 | 内容 |": "app-timing", "| 順 | 種類 | ステップ名 | 時間 | 説明 |": "app-steps"}
        problems, tables = [], 0
        for name, page in self.pages.items():
            lines = page.split("\n")
            starts = [i for i, line in enumerate(lines) if line.startswith("|") and not lines[i - 1].startswith("|")]
            for start in starts:
                end = next(i for i in range(start, len(lines)) if not lines[i].startswith("|"))
                opened = [f'<div class="{classes.get(lines[start])}">', ""]
                if lines[start - 2:start] != opened or lines[end:end + 2] != ["", "</div>"]:
                    problems.append(f"{name}:{start + 1}")
            if lines.count("</div>") != len(starts):
                problems.append(f"{name}: </div> の数が表の数と違う")
            tables += len(starts)
        self.assertEqual(problems, [])
        self.assertGreater(tables, 0)

    def test_page_titles_are_unique(self):
        titles = [re.search(r"^title: (.+)$", page, re.M).group(1) for page in self.pages.values()]
        self.assertEqual(len(titles), len(set(titles)))

    def test_the_guide_table_matches_the_catalog_and_the_guide_pages(self):
        bmp.check_guide_menus(self.items)

    def test_guides_and_their_menus_link_each_other(self):
        self.assertEqual(set(bmp.GUIDE_MENUS), set(bmp.GUIDES))
        for slug, menu_ids in bmp.GUIDE_MENUS.items():
            url, title = bmp.GUIDES[slug]
            guide = (bmp.GUIDE_DIR / f"intervalian-guide-{slug}.md").read_text(encoding="utf-8")
            linked = re.findall(r"\]\(/apps/intervalian/menus/([a-z0-9-]+)/\)", guide)
            with self.subTest(guide=slug):
                self.assertIn(len(menu_ids), (1, 2, 3))
                # 手書きのページのリンクは対応表と同じ集まり(片方だけを直して食い違わないように)。
                self.assertEqual(sorted(linked), sorted(menu_ids))
            for menu_id in menu_ids:
                with self.subTest(guide=slug, menu=menu_id):
                    self.assertIn(f"このメニューのやり方: [{title}]({url})", self.pages[f"intervalian-menu-{menu_id}.md"])

    def test_exercise_names_copied_into_guide_pages_match_the_catalog(self):
        # 手書きのページの種目名は build で直らないので、カタログで名前が変わったら気づけるようにする。
        menus = {item.id: item.menus[0] for item in self.items}
        found = 0
        for slug, menu_ids in bmp.GUIDE_MENUS.items():
            exercises = {
                menu_id: list(dict.fromkeys(
                    s.name for s in menus[menu_id].segments if s.kind == bmp.SEGMENT_KIND_LABELS[1]))
                for menu_id in menu_ids
            }
            page = f"intervalian-guide-{slug}.md"
            for number, line in enumerate((bmp.GUIDE_DIR / page).read_text(encoding="utf-8").split("\n"), 1):
                listed = re.match(r"- ((?:「[^」]+」)+)の\s*(\d+)\s*種目", line)
                if not listed:
                    continue
                found += 1
                names = re.findall(r"「([^」]+)」", listed.group(1))
                # どのメニューとも違うときは、名前がいちばん多く重なるメニューと比べて違いを出す。
                menu_id = max(menu_ids, key=lambda m: (exercises[m] == names, len(set(names) & set(exercises[m]))))
                with self.subTest(page=page, line=number, menu=menu_id):
                    self.assertEqual(names, exercises[menu_id], "やり方ページの種目名を直してください")
                    self.assertEqual(int(listed.group(2)), len(names), "種目の数が名前の数と違います")
        self.assertGreater(found, 0)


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

    def play_links(self, text: str) -> list[str]:
        pattern = re.escape(bmp.PLAY_STORE_URL) + r'[^"\')\s<]*'
        return [link.replace("&amp;", "&") for link in re.findall(pattern, text)]

    def test_store_urls_on_the_app_page_say_where_the_visitor_came_from(self):
        app = self.read("content/apps/intervalian.md")
        front, body = app.split("\n---\n", 1)
        self.assertIn(f'url: "{bmp.APP_STORE_URL}"', front)
        # front matter の appStores は事業トップのカードに出る。本文のリンクとは印を分ける。
        self.assertEqual(self.play_links(front), [bmp.play_url("intervalian_home")])
        self.assertEqual(self.play_links(body), [bmp.play_url("intervalian_app_page")] * 2)

    def test_hand_written_pages_tag_every_play_link(self):
        pages = [f"intervalian-guide-{slug}" for slug in bmp.GUIDES] + ["intervalian-guides", "intervalian-import"]
        for name in pages:
            with self.subTest(page=name):
                campaign = "intervalian_qr" if name == "intervalian-import" else "intervalian_guides"
                links = self.play_links(self.read(f"content/apps/{name}.md"))
                self.assertTrue(links)
                self.assertEqual(set(links), {bmp.play_url(campaign)})

    def css_rules(self, relative: str, media: str = "") -> list[tuple[list[str], str]]:
        """コメントを除いた CSS の規則。media が空なら @media の外の規則、指定があればその条件の @media の中の規則。"""
        css = re.sub(r"/\*.*?\*/", "", self.read(relative), flags=re.S)
        if media:
            block = rf"@media {re.escape(media)}\s*\{{((?:[^{{}}]*\{{[^{{}}]*\}})*)\s*\}}"
            css = "".join(re.findall(block, css))
        else:
            css = re.sub(r"@media[^{]*\{(?:[^{}]*\{[^{}]*\})*[^{}]*\}", "", css)
        return [([s.strip() for s in selectors.split(",")], body)
                for selectors, body in re.findall(r"([^{}]+)\{([^{}]*)\}", css)]

    @staticmethod
    def declared(rules: list[tuple[list[str], str]], selector: str, declaration: str) -> bool:
        return any(selector in selectors and declaration in body for selectors, body in rules)

    def test_the_table_wrappers_are_styled(self):
        # 表のある側と CSS でクラス名が食い違うと、狭い画面で表の右の列が画面の外に出る。
        pages = [*bmp.render_pages(bmp.load_snapshot(bmp.DEFAULT_SNAPSHOT_DIR)).values(),
                 *(self.read(f"content/apps/intervalian-guide-{slug}.md") for slug in bmp.GUIDES)]
        classes = {name for page in pages for name in re.findall(r'^<div class="([^"]+)">$', page, re.M)}
        expected = ("app-timing", "app-steps", "app-table")
        with self.subTest("classes"):
            self.assertEqual(classes, set(expected))
        # どの画面の幅でも効く指定だけを見る。
        tables = self.css_rules("assets/css/extended/tables.css")
        # テーマの word-break: keep-all は日本語を区切らないので、記事を含むすべての表で打ち消す。
        with self.subTest("word-break"):
            self.assertTrue(self.declared(tables, ".post-content table", "word-break: normal;"))
        # 記事の表は数字と単位や英単語を途中で切らないので、どこでも折り返す指定は付けない。
        with self.subTest("no overflow-wrap on every table"):
            self.assertFalse(any("overflow-wrap" in body for _, body in tables))
        rules = self.css_rules("assets/css/extended/apps.css")
        for css_class in expected:
            with self.subTest(css_class=css_class):
                self.assertTrue(self.declared(rules, f".post-content .{css_class} table", "overflow-wrap: anywhere;"))
        for cell in ("th", "td"):
            target = f".post-content.md-content .app-steps table {cell}"
            for selector, declaration in (
                (target, "min-width: 0;"),
                # Safari は短い列を 1 文字の幅まで縮めるので、ステップ名と説明の列には最小幅が要る。
                (f"{target}:nth-child(3)", "min-width: 5em;"),
                (f"{target}:nth-child(5)", "min-width: 4em;"),
            ):
                with self.subTest(selector=selector):
                    self.assertTrue(self.declared(rules, selector, declaration))

    def test_narrow_screens_move_the_step_description_to_a_second_line(self):
        # 5 列を横に並べたままだと、縦向きのスマホでは説明が 1 行に数文字になる。
        narrow = self.css_rules("assets/css/extended/apps.css", "(max-width: 600px)")
        for selector, declaration in (
            # 行を grid にするには、行を囲む要素も表の組み方から外す必要がある。
            (".post-content .app-steps thead", "display: block;"),
            (".post-content .app-steps tbody", "display: block;"),
            (".post-content .app-steps tr", "display: grid;"),
            (".post-content .app-steps th:nth-child(5)", "grid-column: 2 / -1;"),
            (".post-content .app-steps td:nth-child(5)", "grid-column: 2 / -1;"),
            (".post-content .app-steps td:nth-child(5):empty", "display: none;"),
        ):
            with self.subTest(selector=selector, declaration=declaration):
                self.assertTrue(self.declared(narrow, selector, declaration))
        with self.subTest("wide screens keep the table"):
            changed = [selectors for selectors, body in self.css_rules("assets/css/extended/apps.css")
                       if any(".app-steps" in s for s in selectors) and re.search(r"(^|[\s;])(display|grid[a-z-]*):", body)]
            self.assertEqual(changed, [])

    def test_the_kind_column_fits_every_kind_label(self):
        # 行ごとに別の grid になるので、ふだんの行はそろう固定の幅にし、長い種類名の行だけ広げる。
        narrow = self.css_rules("assets/css/extended/apps.css", "(max-width: 600px)")
        widths = [float(width) for selectors, body in narrow if ".post-content .app-steps tr" in selectors
                  for width in re.findall(r"grid-template-columns: [\d.]+em minmax\(([\d.]+)em, max-content\)", body)]
        self.assertEqual(len(widths), 1)
        self.assertGreaterEqual(widths[0], max(len(bmp.SEGMENT_KIND_LABELS[1]), len(bmp.REST_KIND)))

    def test_the_guide_tables_wrap_evenly_and_keep_the_total_on_one_line(self):
        rules = self.css_rules("assets/css/extended/apps.css")
        narrow = self.css_rules("assets/css/extended/apps.css", "(max-width: 600px)")
        for cell in ("th", "td"):
            for selector, declaration in (
                # 合計の「7 分 40 秒」が「7 分 40」と「秒」に分かれないようにする。
                (f".post-content .app-table {cell}:last-child", "white-space: nowrap;"),
                (f".post-content .app-table {cell}", "text-wrap: balance;"),
                (f".post-content .app-timing {cell}", "text-wrap: balance;"),
            ):
                with self.subTest(selector=selector, declaration=declaration):
                    self.assertTrue(self.declared(rules, selector, declaration))
            with self.subTest(narrow=cell):
                self.assertTrue(self.declared(narrow, f".post-content.md-content .app-table table {cell}",
                                              "padding: 6px 4px;"))
                # Safari は短い列を縮めるので、1 列目には「サーキット」が入る最小幅が要る。
                self.assertTrue(self.declared(narrow, f".post-content.md-content .app-table table {cell}:nth-child(1)",
                                              "min-width: 6em;"))
        with self.subTest("narrow font size"):
            self.assertTrue(self.declared(narrow, ".post-content .app-table table", "font-size: 0.85em;"))

    def test_every_guide_page_is_in_the_guide_table(self):
        files = {p.stem.removeprefix("intervalian-guide-") for p in bmp.DEFAULT_OUT_DIR.glob("intervalian-guide-*.md")}
        self.assertEqual(files, set(bmp.GUIDES))


if __name__ == "__main__":
    unittest.main()
