#!/usr/bin/env python3
"""build_menu_pages.py — Intervalian の公開カタログから、サイトのメニュー紹介ページを生成する。

使い方（リポジトリのルートで実行）:
  python3 scripts/intervalian-catalog/build_menu_pages.py fetch   # 公開カタログを取得して写し(snapshot/)を更新
  python3 scripts/intervalian-catalog/build_menu_pages.py build   # 写しから content/apps/ のページを生成

ビルド(hugo)がネットワークに依存せず、差分をレビューできるように、取得と生成は別の操作にする。
build は、ブラウザーで使うタイマーの設定(data/intervalian_timer.json)も、同じ写しから作る。
カタログの文字列は信頼しない入力として扱い、本文は ASCII の記号をすべてバックスラッシュで
エスケープする。URL とファイル名には、検証した id だけを使う。
生成する対象・書かないもの・更新の手順は docs/site-structure-runbook.md §4。
"""
from __future__ import annotations

import argparse
import http.client
import json
import re
import string
import sys
import urllib.parse
import urllib.request
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Callable

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT_REL = "scripts/intervalian-catalog/build_menu_pages.py"
SNAPSHOT_REL = "scripts/intervalian-catalog/snapshot"
DEFAULT_SNAPSHOT_DIR = REPO_ROOT / SNAPSHOT_REL
DEFAULT_OUT_DIR = REPO_ROOT / "content" / "apps"

CATALOG_BASE_URL = "https://hlabsworks.com/docs/intervalian/catalog/v1/"
# 連絡先を含まない一般的な名前。urllib 既定の名前は配信元(Cloudflare)に 403 で拒否される。
USER_AGENT = "intervalian-catalog-fetch/1.0"
MAX_DOWNLOAD_BYTES = 5 * 1024 * 1024

# このコメント行があるファイルだけを、生成スクリプトが上書き・削除する。
MARKER_LINE = f'generatedBy: "{SCRIPT_REL}"'
INDEX_PAGE_NAME = "intervalian-menus.md"
MENU_PAGE_PREFIX = "intervalian-menu-"

# id と entryPath は、生成するページと写しのファイル名になる。長すぎると書き出しの途中で OSError に
# なるので上限を置く(いまのカタログの id は最長 30 文字。ファイル名の上限は 255 バイト)。
MAX_ID_LENGTH = 100
ID_RE = re.compile(rf"[a-z0-9][a-z0-9-]{{0,{MAX_ID_LENGTH - 1}}}\Z")
ENTRY_PATH_RE = re.compile(rf"entries/[a-z0-9][a-z0-9-]{{0,{MAX_ID_LENGTH - 1}}}\.json\Z")

APP_URL = "/apps/intervalian/"
MENUS_URL = "/apps/intervalian/menus/"
GUIDES_URL = "/apps/intervalian/guides/"
ICON_PATH = "/images/apps/intervalian/icon.png"
DISCLOSURE = "> このページは、Intervalian の開発元である H Labs Works が書いています。"
APP_STORE_URL = "https://apps.apple.com/jp/app/id6795600024"
PLAY_STORE_URL = "https://play.google.com/store/apps/details?id=com.hlabsworks.intervalian"
PLAY_CAMPAIGN = "intervalian_menus"

# ブラウザーで使うタイマー(layouts/_shortcodes/intervalian-timer.html と assets/js/intervalian-timer*.js)。
TIMER_URL = "/apps/intervalian/timer/"
TIMER_HEADING = "## ブラウザーで使う"
TIMER_OPEN = "{{< intervalian-timer >}}"
TIMER_CLOSE = "{{< /intervalian-timer >}}"
TIMER_CAMPAIGN = "intervalian_web_timer"
DEFAULT_DATA_PATH = REPO_ROOT / "data" / "intervalian_timer.json"
# タイマーのページの「よく使う設定」(やり方ページの部品も同じ)。設定の名前に出す数値は、このメニューの写しから作る。
TIMER_PRESETS = (
    ("tabata", "tabata-basic"),
    ("hiit", "fatburn-lowimpact-circuit"),
    ("walking", "interval-walking-30"),
    ("pomodoro", "study-pomodoro-4"),
    ("emom", "emom-10"),
    ("stretch", "stretch-30s-fullbody-10"),
)

# 表示名はアプリの画面の文言(IntervalMenuEditor の lib/l10n/app_ja.arb)に合わせる。
CATEGORY_LABELS = {
    "hiit": "HIIT",
    "strength": "筋力トレーニング",
    "cardio": "有酸素運動",
    "stretch": "ストレッチ",
    "study": "学習",
    "life": "生活",
    "sports": "スポーツ",
    "music": "音楽",
    "health": "健康",
}
TAG_LABELS = {
    **CATEGORY_LABELS,
    "cycling": "サイクリング",
    "mobility": "モビリティ",
    "running": "ランニング",
    "cooking": "料理",
}
LEVEL_LABELS = {"beginner": "初級", "intermediate": "中級", "advanced": "上級"}
# lib/domain/value_objects/segment_type.dart の値(0〜3)と画面の呼び名。
SEGMENT_KIND_LABELS = {0: "準備", 1: "アクション", 2: "休憩", 3: "クールダウン"}
WORK_KIND = SEGMENT_KIND_LABELS[1]
REST_KIND = SEGMENT_KIND_LABELS[2]
# タイマー(intervalian-timer-core.js)が受け取る種類の名前。
SEGMENT_TYPE_KEYS = {SEGMENT_KIND_LABELS[n]: key for n, key in enumerate(("prepare", "work", "rest", "cooldown"))}

# 一覧と「同じ種類のメニュー」の分類。category がある項目はそれを使い、無い項目は tags を
# この順に調べて最初に一致したものにする。
TAG_GROUP_PRIORITY = (
    ("study", "study"),
    ("cycling", "cycling"),
    ("hiit", "hiit"),
    ("strength", "strength"),
    ("cardio", "cardio"),
    ("mobility", "stretch"),
    ("stretch", "stretch"),
    ("health", "health"),
    ("life", "life"),
    ("sports", "sports"),
    ("music", "music"),
)
GROUP_ORDER = (
    "hiit", "strength", "cardio", "cycling", "stretch", "study",
    "health", "life", "sports", "music", "other",
)
GROUP_LABELS = {**CATEGORY_LABELS, "cycling": "サイクリング", "other": "その他"}

# 時間配分の表の囲みのクラス。assets/css/extended/apps.css が、狭い画面でも全部の列が収まるようにする。
TIMING_TABLE_CLASS = "app-timing"
STEPS_TABLE_CLASS = "app-steps"

# やり方ページの title と同じ(test_build_menu_pages.py が実ページと照合する)。
GUIDES = {
    "tabata": ("/apps/intervalian/guides/tabata/", "タバタ式トレーニングのやり方とタイマーの設定（20 秒・10 秒 × 8）"),
    "hiit-40-20": ("/apps/intervalian/guides/hiit-40-20/", "HIIT のタイマーの設定（運動 40 秒・休憩 20 秒）"),
    "pomodoro": ("/apps/intervalian/guides/pomodoro/", "ポモドーロ・テクニックのやり方とタイマーの設定（25 分・5 分）"),
    "interval-walking": (
        "/apps/intervalian/guides/interval-walking/",
        "インターバルウォーキングのやり方とタイマーの設定（速歩 3 分・ゆっくり 3 分 × 5）",
    ),
}
# やり方ページと、そのページの本文が扱っている公開メニューの対応表(名前からは推測しない)。
# build は、メニューのページが作られないか、やり方ページのファイルが無いと失敗する。
GUIDE_MENUS = {
    "tabata": ("tabata-basic", "tabata-burpee-4", "fatburn-tabata-2r"),
    "hiit-40-20": ("fatburn-lowimpact-circuit",),
    "pomodoro": ("pomodoro-25-5", "study-pomodoro-4"),
    "interval-walking": ("interval-walking-30",),
}
GUIDE_DIR = REPO_ROOT / "content" / "apps"
MAX_RELATED = 5

# 曜日つきの項目の id の先頭。この順に並べる。
WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")

# 運動のメニューの分類。学習・生活・音楽のメニューには CAUTION_NOTE を出さない。
EXERCISE_GROUPS = frozenset({"hiit", "strength", "cardio", "stretch", "cycling", "sports", "health"})
# アプリの心拍計の注意書き(app_ja.arb の heartRateDisclaimer)をもとにした固定の文。
CAUTION_NOTE = (
    "※ Intervalian は医療機器ではなく、病気の診断・治療・予防を目的としていません。効果には個人差があります。"
    "運動の強度は体調に合わせて調整し、体調に異常を感じたら中止して医師に相談してください。"
)

# 名前に合計時間が入っている(「…(12分)」「…30分」「…(2時間)」)。「3分割」は分け方、「3分×6ラウンド」の
# 「3分」は 1 回の長さで、合計ではないので数えない。
_TIME_IN_NAME_RE = re.compile(r"\d\s*(?:分(?!割|\s*×)|時間)")
_PUNCTUATION_RE = re.compile("([" + re.escape(string.punctuation) + "])")
# 改行とタブ以外の制御文字と、表示の向きを変える文字。
_CONTROL_RE = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\u200b\u200e\u200f\u202a-\u202e\u2066-\u2069\ufeff]")
_PARAGRAPH_BREAKS = ("\r\n", "\r", "\u2028", "\u2029")
_LANG_RE = re.compile(r"[a-z]{2,3}(-[A-Za-z0-9]{1,8})*\Z")


class CatalogError(Exception):
    """カタログの内容か写しに問題があり、ページを生成できない。"""


@dataclass(frozen=True)
class Segment:
    kind: str
    name: str
    seconds: int
    note: str
    # ステップ名を読み上げる言語(ttsLang)。無ければ空。
    lang: str = ""


@dataclass(frozen=True)
class Menu:
    name: str
    sets: int
    prepare: int
    rest_between_sets: int
    cooldown: int
    segments: tuple[Segment, ...]
    description: str
    caution: str

    def total_seconds(self) -> int:
        # アプリの MenuDurationCalculator と同じ式。セット間休憩は最後のセットのあとには入らない。
        steps = sum(s.seconds for s in self.segments)
        return self.prepare + self.sets * steps + (self.sets - 1) * self.rest_between_sets + self.cooldown

    def is_gap(self) -> bool:
        """休憩だけでできたメニュー(ルーティンの合間の休憩)。"""
        return all(s.kind == REST_KIND for s in self.segments)

    def has_same_steps(self, other: Menu) -> bool:
        """セット数を除いた中身が同じか。ルーティンは setsOverride でセット数だけを変えられる。"""
        def steps(menu: Menu) -> tuple:
            return (
                menu.prepare, menu.rest_between_sets, menu.cooldown,
                tuple((s.kind, s.seconds, s.name) for s in menu.segments),
            )
        return steps(self) == steps(other)


@dataclass(frozen=True)
class Item:
    id: str
    kind: str  # "menu" か "routine"
    title: str
    lead: str
    seconds: int
    category: str | None
    level: str | None
    tags: tuple[str, ...]
    entry_path: str
    menus: tuple[Menu, ...]  # menu は 1 件、routine は実行順
    menu_entry_ids: tuple[str, ...]

    @property
    def group(self) -> str:
        if self.category in CATEGORY_LABELS:
            return self.category
        for tag, group in TAG_GROUP_PRIORITY:
            if tag in self.tags:
                return group
        return "other"

    @property
    def url(self) -> str:
        return f"{MENUS_URL}{self.id}/"


# --- 写しの読み取りと検証 ------------------------------------------------------------------------
def _fail(where: str, message: str) -> None:
    raise CatalogError(f"{where}: {message}")


def _object(value: object, where: str) -> dict:
    if not isinstance(value, dict):
        _fail(where, "オブジェクトではありません")
    return value


def _text(obj: dict, key: str, where: str) -> str:
    value = obj.get(key)
    if not isinstance(value, str) or not _one_line(value):
        _fail(where, f"{key} が無いか、空でない文字列ではありません")
    return value


def _optional_text(obj: dict, key: str, where: str) -> str:
    value = obj.get(key)
    if value is None:
        return ""
    if not isinstance(value, str):
        _fail(where, f"{key} が文字列ではありません")
    return value


def _number(obj: dict, key: str, where: str, minimum: int = 0) -> int:
    value = obj.get(key)
    if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
        _fail(where, f"{key} が無いか、{minimum} 以上の整数ではありません")
    return value


def _array(obj: dict, key: str, where: str) -> list:
    value = obj.get(key)
    if not isinstance(value, list) or not value:
        _fail(where, f"{key} が無いか、空でない配列ではありません")
    return value


def _ja_text(obj: dict, key: str, where: str) -> str:
    """`{"ja": "...", "en": "..."}` 形式の欄の ja。欄が無ければ空文字。"""
    value = obj.get(key)
    if value is None:
        return ""
    return _optional_text(_object(value, f"{where}.{key}"), "ja", f"{where}.{key}")


def _display_name(obj: dict, where: str) -> str:
    # アプリの日本語表示に合わせる(names に ja が無いときにアプリが出す en は、日本語のページなので出さない)。
    name = _text(obj, "name", where)
    localized = _ja_text(obj, "names", where)
    return localized if _one_line(localized) else name


def parse_menu(raw: object, where: str) -> Menu:
    menu = _object(raw, where)
    segments = []
    for position, raw_segment in enumerate(_array(menu, "segments", where)):
        label = f"{where}.segments[{position}]"
        segment = _object(raw_segment, label)
        kind = _number(segment, "type", label)
        if kind not in SEGMENT_KIND_LABELS:
            _fail(label, f"type が未知の値です: {kind}")
        lang = _optional_text(segment, "ttsLang", label)
        if lang and not _LANG_RE.match(lang):
            _fail(label, f"ttsLang が言語の指定ではありません: {lang!r}")
        segments.append((
            _number(segment, "orderIndex", label),
            Segment(
                kind=SEGMENT_KIND_LABELS[kind],
                name=_display_name(segment, label),
                seconds=_number(segment, "durationSeconds", label),
                note=_optional_text(segment, "description", label),
                lang=lang,
            ),
        ))
    if len({order for order, _ in segments}) != len(segments):
        _fail(where, "segments の orderIndex が重複しています")

    caution = _ja_text(menu, "caution", where).strip()
    # アプリの日本語表示は descriptions.ja(注意書きを含まない本文)に caution.ja を続けたもの。
    # 無ければ、注意書き込みの description を使い、注意書きは二重に出さない。
    description = _ja_text(menu, "descriptions", where) or _optional_text(menu, "description", where)
    if caution:
        description = description.replace(caution, "")

    return Menu(
        name=_display_name(menu, where),
        sets=_number(menu, "sets", where, minimum=1),
        prepare=_number(menu, "prepareSeconds", where),
        rest_between_sets=_number(menu, "restBetweenSetsSeconds", where),
        cooldown=_number(menu, "cooldownSeconds", where),
        segments=tuple(segment for _, segment in sorted(segments, key=lambda pair: pair[0])),
        description=description.strip(),
        caution=caution,
    )


def _parse_routine(document: dict, where: str) -> tuple[Menu, ...]:
    routine = _object(document.get("routine"), f"{where}.routine")
    menus_by_id = {}
    for position, raw_menu in enumerate(_array(document, "menus", where)):
        label = f"{where}.menus[{position}]"
        menu_id = _text(_object(raw_menu, label), "id", label)
        if menu_id in menus_by_id:
            _fail(label, f"menus の id が重複しています: {menu_id!r}")
        menus_by_id[menu_id] = parse_menu(raw_menu, label)

    ordered = []
    for position, raw_item in enumerate(_array(routine, "items", f"{where}.routine")):
        label = f"{where}.routine.items[{position}]"
        item = _object(raw_item, label)
        menu_id = _text(item, "menuId", label)
        if menu_id not in menus_by_id:
            _fail(label, f"menuId が menus にありません: {menu_id!r}")
        menu = menus_by_id[menu_id]
        if item.get("setsOverride") is not None:
            menu = replace(menu, sets=_number(item, "setsOverride", label, minimum=1))
        ordered.append((_number(item, "orderIndex", label), menu))
    if len({order for order, _ in ordered}) != len(ordered):
        _fail(where, "routine.items の orderIndex が重複しています")
    return tuple(menu for _, menu in sorted(ordered, key=lambda pair: pair[0]))


def select_japanese(index: object) -> list[dict]:
    """index.json の項目のうち language が ja のものを返す。id・type・entryPath は検証する。"""
    entries = _object(index, "index.json").get("entries")
    if not isinstance(entries, list):
        _fail("index.json", "entries が配列ではありません")
    selected = []
    seen: set[str] = set()
    for position, raw in enumerate(entries):
        where = f"index.json entries[{position}]"
        entry = _object(raw, where)
        if entry.get("language") != "ja":
            continue
        entry_id = _text(entry, "id", where)
        if not ID_RE.match(entry_id):
            _fail(where, f"id が不正です: {entry_id!r}")
        if entry_id in seen:
            _fail(where, f"id が重複しています: {entry_id!r}")
        seen.add(entry_id)
        if entry.get("type") not in ("menu", "routine"):
            _fail(where, f"type が menu でも routine でもありません: {entry.get('type')!r}")
        entry_path = _text(entry, "entryPath", where)
        if not ENTRY_PATH_RE.match(entry_path):
            _fail(where, f"entryPath が不正です: {entry_path!r}")
        selected.append(entry)
    # 空の index で build すると全ページが消えるので、取り違えとして止める。
    if not selected:
        _fail("index.json", "language が ja の項目がありません")
    return selected


def parse_item(entry: dict, document: object) -> Item:
    where = f"index.json の {entry['id']}"
    title = _object(entry.get("title"), f"{where}.title")
    description = _object(entry.get("description"), f"{where}.description")
    tags = entry.get("tags")
    if not isinstance(tags, list) or not all(isinstance(tag, str) for tag in tags):
        _fail(where, "tags が文字列の配列ではありません")
    menu_entry_ids = entry.get("menuEntryIds", [])
    if not isinstance(menu_entry_ids, list) or not all(isinstance(i, str) for i in menu_entry_ids):
        _fail(where, "menuEntryIds が文字列の配列ではありません")

    body = _object(document, entry["entryPath"])
    if entry["type"] == "menu":
        menus: tuple[Menu, ...] = (parse_menu(body.get("menu"), f"{entry['entryPath']}.menu"),)
    else:
        menus = _parse_routine(body, entry["entryPath"])

    # 題名と説明には目録の秒数が、表にはステップから計算した合計が出る。食い違うページは作らない。
    seconds = _number(entry, "estimatedSeconds", where, minimum=1)
    total = sum(menu.total_seconds() for menu in menus)
    if seconds != total:
        _fail(where, f"estimatedSeconds({seconds} 秒)がステップから計算した合計({total} 秒)と違います")

    return Item(
        id=entry["id"],
        kind=entry["type"],
        title=_one_line(_text(title, "ja", f"{where}.title")),
        lead=_text(description, "ja", f"{where}.description"),
        seconds=seconds,
        category=_optional_text(entry, "category", where) or None,
        level=_optional_text(entry, "level", where) or None,
        tags=tuple(tags),
        entry_path=entry["entryPath"],
        menus=menus,
        menu_entry_ids=tuple(menu_entry_ids),
    )


def parse_json(data: bytes, where: str) -> object:
    try:
        document = json.loads(data.decode("utf-8"))
        # "\ud800" のような単独サロゲートは JSON としては読めるが UTF-8 に書けないので、ここで断る。
        json.dumps(document, ensure_ascii=False).encode("utf-8")
    except UnicodeEncodeError as error:
        raise CatalogError(f"{where}: UTF-8 にできない文字(単独サロゲート)があります") from error
    except (UnicodeDecodeError, ValueError, RecursionError) as error:
        raise CatalogError(f"{where}: JSON として読めません: {error}") from error
    return document


def read_catalog(index: object, read_entry: Callable[[str], bytes]) -> list[Item]:
    """index と、entryPath を受け取って本文を返す関数から、日本語の項目を index の順で組み立てる。"""
    return [
        parse_item(entry, parse_json(read_entry(entry["entryPath"]), entry["entryPath"]))
        for entry in select_japanese(index)
    ]


def load_snapshot(snapshot_dir: Path) -> list[Item]:
    def read(relative: str) -> bytes:
        try:
            return (snapshot_dir / relative).read_bytes()
        except FileNotFoundError as error:
            raise CatalogError(f"写しに {relative} がありません(fetch をやり直してください)") from error

    return read_catalog(parse_json(read("index.json"), "index.json"), read)


# --- 文字列の整形 --------------------------------------------------------------------------------
def _clean(text: str) -> str:
    for separator in _PARAGRAPH_BREAKS:
        text = text.replace(separator, "\n")
    return _CONTROL_RE.sub("", text.replace("\t", " "))


def _one_line(text: str) -> str:
    return re.sub(r"[ \n]+", " ", _clean(text)).strip()


def md_escape(text: str) -> str:
    """Markdown / HTML / Hugo の shortcode として解釈されないようにする(1 行にまとめる)。"""
    return _PUNCTUATION_RE.sub(r"\\\1", _one_line(text))


def _paragraphs(text: str) -> list[str]:
    return [md_escape(line) for line in _clean(text).split("\n") if line.strip()]


def format_exact(seconds: int) -> str:
    minutes, rest = divmod(seconds, 60)
    if minutes == 0:
        return f"{rest} 秒"
    return f"{minutes} 分" if rest == 0 else f"{minutes} 分 {rest} 秒"


def format_about(seconds: int) -> str:
    if seconds < 60 or seconds % 60 == 0:
        return format_exact(seconds)
    return f"約 {(seconds + 30) // 60} 分"


def format_total(seconds: int) -> str:
    exact = format_exact(seconds)
    about = format_about(seconds)
    return exact if about == exact else f"{exact}（{about}）"


def page_title(kind: str, name: str, seconds: int) -> str:
    """探され方(「<名前> メニュー」「<名前> タイマー」)に合わせた題名。名前は省かずに使う。"""
    noun = "ルーティン" if kind == "routine" else "メニュー"
    # 「就寝前ルーティン」のように名前がその語で終わるときは、「ルーティンのルーティン」と重ねない。
    joint = "と" if name.endswith(noun) else f"の{noun}と"
    total = "" if _TIME_IN_NAME_RE.search(name) else f"（{format_about(seconds)}）"
    # 名前に「タイマー」があるとき(「片付けタイマー」)は、後ろで重ねない。
    subject = "" if "タイマー" in name else "タイマー"
    return f"{name}{joint}{subject}設定{total}"


def first_sentence(text: str, limit: int = 80) -> str:
    line = _one_line(text)
    end = line.find("。")
    sentence = line if end < 0 else line[: end + 1]
    if len(sentence) <= limit:
        return sentence
    # 語の途中で切らないように、上限より前の最後の読点で区切る。読点が無ければ上限で切る。
    head = sentence[: limit - 1]
    comma = head.rfind("、")
    return (head[:comma] if comma > 0 else head) + "…"


# --- ページの組み立て ----------------------------------------------------------------------------
# Google Play の流入元の印。referrer の値は全体をパーセントエンコードする。
# 書式の出典: https://developer.android.com/games/playgames/user-acquisition (2026-12-24 取得)
def play_url(campaign: str) -> str:
    referrer = f"utm_source=hlabsworks.com&utm_medium=referral&utm_campaign={campaign}"
    return f"{PLAY_STORE_URL}&referrer={urllib.parse.quote(referrer, safe='')}"


# --- ブラウザーで使うタイマー ----------------------------------------------------------------------
def _timer_menu(menu: Menu) -> dict:
    segments = []
    for segment in menu.segments:
        step = {"type": SEGMENT_TYPE_KEYS[segment.kind], "name": _one_line(segment.name), "seconds": segment.seconds}
        if segment.lang:
            step["lang"] = segment.lang
        segments.append(step)
    return {
        "name": _one_line(menu.name), "sets": menu.sets, "prepare": menu.prepare,
        "restBetweenSets": menu.rest_between_sets, "cooldown": menu.cooldown, "segments": segments,
    }


def timer_menus(item: Item) -> dict:
    return {"v": 1, "routine": item.kind == "routine", "menus": [_timer_menu(menu) for menu in item.menus]}


def script_json(value: object) -> str:
    """<script type="application/json"> の中身にする 1 行の JSON。< > & は終了タグやコメントを作らないために、
    % は Hugo の shortcode の開き({{%)を作らないために、\\uXXXX にする({{< は < を逃がすので作られない)。"""
    text = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    for char in ("<", ">", "&", "%", "\u2028", "\u2029"):
        text = text.replace(char, f"\\u{ord(char):04x}")
    return text


def _timer_section(item: Item) -> list[str]:
    return [TIMER_HEADING, "", TIMER_OPEN, script_json(timer_menus(item)), TIMER_CLOSE, ""]


def _preset_label(key: str, menu: Menu, where: str) -> tuple[str, str]:
    """設定のボタンの名前と、その下の数値の行。数値はメニューから作る。そろっていなければ失敗する。"""
    works = [s for s in menu.segments if s.kind == WORK_KIND]
    rests = [s for s in menu.segments if s.kind == REST_KIND]

    def one(values: list, what: str):
        if len(set(values)) != 1:
            _fail(where, f"{what}がそろっていないので、設定の名前を作れません(TIMER_PRESETS を見直してください)")
        return values[0]

    def work() -> str:
        return format_exact(one([s.seconds for s in works], "運動の長さ"))

    def rest() -> str:
        if not rests and menu.sets > 1 and menu.rest_between_sets:
            return format_exact(menu.rest_between_sets)
        return format_exact(one([s.seconds for s in rests], "休憩の長さ"))

    rounds = len(works) * menu.sets
    if key == "tabata":
        return "タバタ", f"{work()} / {rest()} × {rounds}"
    if key == "hiit":
        return "HIIT", f"{work()} / {rest()}"
    if key == "walking":
        names = one([s.name for s in works], "運動の名前"), one([s.name for s in rests], "休憩の名前")
        return f"{work()}ウォーキング", f"{names[0]} {work()}・{names[1]} {rest()} × {rounds}"
    if key == "pomodoro":
        return "ポモドーロ", f"{work()} / {rest()}"
    if key == "emom":
        return "EMOM", ""
    if key == "stretch":
        return f"{work()}ストレッチ", ""
    _fail(where, f"名前の作り方が決まっていない設定です: {key}")


def render_timer_data(items: list[Item]) -> str:
    """data/intervalian_timer.json の内容。タイマーのページとやり方ページの部品が読む。"""
    by_id = {item.id: item for item in items if item.kind == "menu"}
    parts = component_ids(items)
    presets = []
    for key, menu_id in TIMER_PRESETS:
        item = by_id.get(menu_id)
        if item is None or menu_id in parts:
            raise CatalogError(f"タイマーの設定のメニューのページがありません({key}): {menu_id}")
        name, detail = _preset_label(key, item.menus[0], f"タイマーの設定 {key}({menu_id})")
        presets.append({
            "key": key, "name": name, "detail": detail, "menuName": item.title, "menuUrl": item.url,
            "total": format_exact(item.seconds), "data": timer_menus(item),
        })
    document = {
        "generatedBy": SCRIPT_REL, "appStore": APP_STORE_URL, "playStore": play_url(TIMER_CAMPAIGN),
        "appUrl": APP_URL, "presets": presets,
    }
    return json.dumps(document, ensure_ascii=False, indent=2) + "\n"


def _store_links() -> list[str]:
    play = play_url(PLAY_CAMPAIGN).replace("&", "&amp;")
    return [
        '<p class="app-store-links">',
        f'  <a href="{APP_STORE_URL}" rel="noopener">App Store で見る</a>',
        f'  <a href="{play}" rel="noopener">Google Play で見る</a>',
        "</p>",
    ]


def _front_matter(title: str, url: str, summary: str, source: str, showtoc: bool = False) -> list[str]:
    # title は Hugo がそのまま文字として扱うが、summary は Markdown として解釈されるのでエスケープする。
    return [
        "---",
        "# 自動生成ファイルです。手で編集しないでください(次の生成で上書きされます)。",
        f"# 再生成: python3 {SCRIPT_REL} build",
        f"title: {json.dumps(title, ensure_ascii=False)}",
        f"url: {url}",
        f"summary: {json.dumps(md_escape(summary), ensure_ascii=False)}",
        f'images: ["{ICON_PATH}"]',
        "hiddenInRss: true",
        f"showtoc: {'true' if showtoc else 'false'}",
        "ShowReadingTime: false",
        "ShowShareButtons: false",
        MARKER_LINE,
        f'generatedFrom: "{SNAPSHOT_REL}/{source}"',
        "---",
    ]


def _table(header: list[str], rows: list[list[str]]) -> list[str]:
    lines = ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
    lines += ["| " + " | ".join(row) + " |" for row in rows]
    return lines


def _wrapped(css_class: str, table: list[str]) -> list[str]:
    # 開きタグの後と閉じタグの前の空行で、中身は Markdown の表として解釈される。
    return [f'<div class="{css_class}">', "", *table, "", "</div>"]


def _timing_tables(menu: Menu, heading_level: int) -> list[str]:
    settings = []
    if menu.prepare:
        settings.append(["準備", format_exact(menu.prepare)])
    settings.append(["セット数", str(menu.sets)])
    if menu.sets > 1 and menu.rest_between_sets:
        settings.append(["セット間休憩", f"{format_exact(menu.rest_between_sets)}（最後のセットのあとには入りません）"])
    if menu.cooldown:
        settings.append(["クールダウン", format_exact(menu.cooldown)])
    settings.append(["合計", format_total(menu.total_seconds())])

    steps = [
        [str(number), segment.kind, md_escape(segment.name), format_exact(segment.seconds), md_escape(segment.note)]
        for number, segment in enumerate(menu.segments, start=1)
    ]
    heading = "ステップ（1 セット分）" if menu.sets > 1 else "ステップ"
    return [
        *_wrapped(TIMING_TABLE_CLASS, _table(["項目", "内容"], settings)),
        "",
        f"{'#' * heading_level} {heading}",
        "",
        *_wrapped(STEPS_TABLE_CLASS, _table(["順", "種類", "ステップ名", "時間", "説明"], steps)),
    ]


def _summary_lines(item: Item) -> list[str]:
    kinds = (
        CATEGORY_LABELS[item.category]
        if item.category in CATEGORY_LABELS
        else "・".join(md_escape(TAG_LABELS.get(tag, tag)) for tag in item.tags)
    )
    lines = [f"- 合計時間: {format_total(item.seconds)}"]
    if kinds:
        lines.append(f"- 種類: {kinds}")
    if item.level in LEVEL_LABELS:
        lines.append(f"- レベル: {LEVEL_LABELS[item.level]}")
    return lines


def _howto(item: Item, folded_under: list[Item]) -> list[str]:
    noun = "ルーティン" if item.kind == "routine" else "メニュー"
    # ルーティンのボタンは「取得(1pt)」のように、使うポイント数が添えられることがある
    # (app_ja.arb の catalogDetailInstallActionWithPoints)。
    install = "「取得」のボタン" if item.kind == "routine" else "「取得」"
    pick = f"2. 「{md_escape(item.title)}」を選びます。"
    if folded_under:
        # アプリのカタログは、ルーティンに含まれるメニューを親の中に折りたたむ。検索しても、説明にメニュー名が
        # ある親は開かないので、展開ボタンを案内する(IntervalMenuEditor の catalog_list_screen.dart と
        # catalog_filter.dart、commit 60f17e8)。
        names = "か".join(f"「{md_escape(routine.title)}」" for routine in folded_under)
        pick += (
            "一覧では、このメニューはルーティンの中に折りたたまれています。"
            f"ルーティン{names}の展開ボタン（下向きの矢印）をタップすると出てきます。"
        )
    return [
        f"## Intervalian でこの{noun}を使う",
        "",
        f"公開{noun}は、アプリから取り込んで使えます。",
        "",
        "1. メニューの一覧の上部にあるカタログのアイコン（地球と虫めがねの絵）をタップします。",
        pick,
        f"3. {install}をタップします。",
        "",
        f"Intervalian は iPhone / iPad と Android で使えます。料金とそのほかの機能は [Intervalian のページ]({APP_URL}) に書いています。",
        "",
        *_store_links(),
    ]


def _guides_for(item: Item) -> list[tuple[str, str]]:
    keys = []
    if "タバタ" in item.title:
        keys.append("tabata")
    if "hiit" in item.tags or item.group == "hiit":
        keys.append("hiit-40-20")
    if "ポモドーロ" in item.title:
        keys.append("pomodoro")
    if "ウォーキング" in item.title:
        keys.append("interval-walking")
    return [GUIDES[key] for key in keys]


def _own_guides(item: Item) -> list[tuple[str, str]]:
    return [GUIDES[slug] for slug, menu_ids in GUIDE_MENUS.items() if item.id in menu_ids]


def _own_guide_line(item: Item) -> list[str]:
    links = " ／ ".join(f"[{title}]({url})" for url, title in _own_guides(item))
    return ["", f"このメニューのやり方: {links}"] if links else []


def _link(item: Item) -> str:
    return f"[{md_escape(item.title)}]({item.url})"


def component_ids(items: list[Item]) -> set[str]:
    """ルーティンの部品のメニューの id。部品は個別ページを作らず、ルーティンのページに中身を載せる。
    部品は、ルーティンの menuEntryIds にあり、id がそのルーティンの id + "-" で始まるメニュー。"""
    menus = {item.id for item in items if item.kind == "menu"}
    return {
        member
        for routine in items if routine.kind == "routine"
        for member in routine.menu_entry_ids
        if member in menus and member.startswith(f"{routine.id}-")
    }


def _related_menus(item: Item, items: list[Item], parts: set[str]) -> list[Item]:
    same = [other for other in items if other.kind == "menu" and other.group == item.group and other.id not in parts]
    if item.kind == "menu":
        # 自分の次から一周する。どのメニューにも、ほかのページからのリンクが付くようにする。
        position = next(i for i, other in enumerate(same) if other.id == item.id)
        candidates = same[position + 1:] + same[:position]
    else:
        candidates = [other for other in same if other.id not in item.menu_entry_ids]
    return candidates[:MAX_RELATED]


def _containing_routines(item: Item, items: list[Item]) -> list[Item]:
    """item を menuEntryIds に持つルーティン(目録の順)。"""
    return [other for other in items if other.kind == "routine" and item.id in other.menu_entry_ids]


def _related_section(item: Item, items: list[Item], parts: set[str]) -> list[str]:
    lines = ["## 関連", ""]
    if item.kind == "menu":
        routines = _containing_routines(item, items)
        if routines:
            lines += ["### このメニューを含むルーティン", ""]
            lines += [f"- {_link(other)}（{format_exact(other.seconds)}）" for other in routines]
            lines.append("")
    related = _related_menus(item, items, parts)
    if related:
        lines += ["### 同じ種類のメニュー", ""]
        lines += [f"- {_link(other)}（{format_exact(other.seconds)}）" for other in related]
        lines.append("")
    lines += ["### やり方ページ", ""]
    # 本文の「このメニューのやり方」に出したページは、ここでは繰り返さない。
    own = _own_guides(item)
    lines += [f"- [{title}]({url})" for url, title in _guides_for(item) if (url, title) not in own]
    lines += [f"- [やり方ページの一覧]({GUIDES_URL})", ""]
    lines.append(f"[公開メニューの一覧]({MENUS_URL}) ／ [Intervalian のページ]({APP_URL})")
    return lines


def _routine_targets(routine: Item, items_by_id: dict[str, Item]) -> list[Item | None]:
    """routine.menus の順に、同じメニューの目録の項目を返す(対応が付かない位置と合間の休憩は None)。

    menuEntryIds は、合間の休憩(休憩だけのメニュー)を除いた routine.items の順に並ぶ。数が合わない
    ときは全体を対応なしにする(名前からは推測しない)。順番が合っても、セット数以外の中身が違う項目
    には対応させない。
    """
    targets: list[Item | None] = [None] * len(routine.menus)
    positions = [index for index, menu in enumerate(routine.menus) if not menu.is_gap()]
    if len(positions) != len(routine.menu_entry_ids):
        return targets
    for position, entry_id in zip(positions, routine.menu_entry_ids):
        target = items_by_id.get(entry_id)
        if target is not None and target.kind == "menu" and target.menus[0].has_same_steps(routine.menus[position]):
            targets[position] = target
    return targets


def unresolved_routines(items: list[Item]) -> list[str]:
    """含まれるメニューのどれかに、目録の項目の対応が付かないルーティンの id。"""
    by_id = {item.id: item for item in items}
    return [
        routine.id
        for routine in items if routine.kind == "routine"
        if any(
            target is None and not menu.is_gap()
            for menu, target in zip(routine.menus, _routine_targets(routine, by_id))
        )
    ]


def _needs_caution_note(item: Item, items_by_id: dict[str, Item]) -> bool:
    """運動のページか。ルーティンは、含まれるメニューがすべて学習のものだけ対象外にする
    (含まれるメニューの分類が分からないときは、ルーティンの分類で決める)。"""
    if item.kind == "menu":
        return item.group in EXERCISE_GROUPS
    members = [items_by_id.get(member) for member in item.menu_entry_ids]
    if members and all(members):
        return any(member.group != "study" for member in members)
    return item.group != "study"


def _caution_section(cautions: list[str]) -> list[str]:
    paragraphs = [p for caution in dict.fromkeys(cautions) for p in _paragraphs(caution)]
    if not paragraphs:
        return []
    return ["## 注意書き", "", *[line for p in paragraphs for line in (p, "")]]


def _sentences(line: str) -> list[str]:
    return [s for s in re.split(r"(?<=。)", line) if s.strip()]


def _description_paragraphs(lead: str, description: str) -> list[str]:
    """index の説明に続けて、項目の説明(時間の流れや注意)を足す。lead と同じ文は繰り返さない。"""
    said = {s.strip() for line in _clean(lead).split("\n") for s in _sentences(line)}
    detail = "\n".join(
        "".join(s for s in _sentences(line) if s.strip() not in said)
        for line in _clean(description).split("\n")
    )
    return [line for text in (lead, detail) for p in _paragraphs(text) for line in (p, "")]


def _render_menu_page(item: Item, items: list[Item], parts: set[str]) -> str:
    menu = item.menus[0]
    by_id = {other.id: other for other in items}
    lines = [
        *_front_matter(
            title=page_title(item.kind, item.title, item.seconds),
            url=item.url,
            summary=f"{item.title}の時間配分（合計 {format_exact(item.seconds)}）。{first_sentence(item.lead)}",
            source=item.entry_path,
        ),
        "",
        DISCLOSURE,
        "",
        *_description_paragraphs(item.lead, menu.description),
        *_summary_lines(item),
        *_own_guide_line(item),
        "",
        *_timer_section(item),
        "## 時間配分",
        "",
        *_timing_tables(menu, heading_level=3),
        "",
        *_caution_section([menu.caution]),
        *_howto(item, _containing_routines(item, items)),
        "",
        *([CAUTION_NOTE, ""] if _needs_caution_note(item, by_id) else []),
        *_related_section(item, items, parts),
    ]
    return "\n".join(lines) + "\n"


def _render_routine_page(item: Item, items: list[Item], parts: set[str]) -> str:
    by_id = {other.id: other for other in items}
    contents = []
    details = []
    for number, (menu, target) in enumerate(zip(item.menus, _routine_targets(item, by_id)), start=1):
        total = format_exact(menu.total_seconds())
        if menu.is_gap():
            contents.append(f"{number}. {md_escape(menu.name)}（{total}）")
            continue
        own_page = target is not None and target.id not in parts
        contents.append(f"{number}. {_link(target) if own_page else md_escape(menu.name)}（{total}）")
        details += [f"### {number}. {md_escape(menu.name)}", ""]
        if own_page:
            details += [f"このメニューだけのページ: {_link(target)}", ""]
        elif target is not None:
            details += [f"カタログでは『{md_escape(target.title)}』として、単体のメニューでも公開しています。", ""]
        details += [line for p in _paragraphs(menu.description) for line in (p, "")]
        details += _timing_tables(menu, heading_level=4)
        details.append("")

    lines = [
        *_front_matter(
            title=page_title(item.kind, item.title, item.seconds),
            url=item.url,
            summary=f"{item.title}の時間配分（合計 {format_exact(item.seconds)}）。{first_sentence(item.lead)}",
            source=item.entry_path,
        ),
        "",
        DISCLOSURE,
        "",
        *_description_paragraphs(item.lead, ""),
        *_summary_lines(item),
        "",
        *_timer_section(item),
        "## 含まれるメニュー（実行する順）",
        "",
        *contents,
        "",
        "## 時間配分",
        "",
        *details,
        *_caution_section([menu.caution for menu in item.menus]),
        *_howto(item, []),
        "",
        *([CAUTION_NOTE, ""] if _needs_caution_note(item, by_id) else []),
        *_related_section(item, items, parts),
    ]
    return "\n".join(lines) + "\n"


def _index_line(item: Item) -> str:
    facts = [format_exact(item.seconds)]
    if item.level in LEVEL_LABELS:
        facts.append(LEVEL_LABELS[item.level])
    return f"- {_link(item)}（{'・'.join(facts)}）— {md_escape(first_sentence(item.lead))}"


def _week_position(item: Item) -> tuple[int, int] | None:
    """曜日つきの項目(id が mon- などで始まる)の並び順。同じ曜日は午前(-am-)が午後(-pm-)より先。
    曜日つきでなければ None。"""
    day, separator, _ = item.id.partition("-")
    if not separator or day not in WEEKDAYS:
        return None
    half = 0 if "-am-" in item.id else 2 if "-pm-" in item.id else 1
    return WEEKDAYS.index(day), half


def _render_index_page(items: list[Item], parts: set[str]) -> str:
    listed = [item for item in items if item.id not in parts]
    menus = [item for item in listed if item.kind == "menu"]
    routines = [item for item in listed if item.kind == "routine"]
    single = [item for item in menus if _week_position(item) is None]
    combined = [item for item in routines if _week_position(item) is None]
    weekly = sorted((item for item in listed if _week_position(item) is not None), key=_week_position)
    counts = f"メニュー {len(menus)} 件とルーティン {len(routines)} 件"
    lines = [
        *_front_matter(
            title="Intervalian の公開メニュー一覧（時間配分とタイマー設定）",
            url=MENUS_URL,
            summary=f"インターバルタイマー Intervalian の公開カタログから、日本語の{counts}を紹介する一覧。合計時間とレベル、各ステップの時間配分を確認できます。",
            source="index.json",
            showtoc=True,
        ),
        "",
        DISCLOSURE,
        "",
        f"Intervalian の公開カタログから、日本語の{counts}を紹介します。名前を選ぶと、時間配分と取り込み方を見られます。ルーティンに含まれるメニューの時間配分は、各ルーティンのページにも載せています。",
        "",
        f"タイマーの設定のしかたは、[やり方ページの一覧]({GUIDES_URL}) にまとめています。",
        "",
        f"ブラウザーで使える、読み上げつきの[インターバルタイマー]({TIMER_URL})もあります。",
        "",
    ]
    for group in GROUP_ORDER:
        members = [item for item in single if item.group == group]
        if not members:
            continue
        lines += [f"## {GROUP_LABELS[group]}", "", *[_index_line(item) for item in members], ""]
    if combined:
        lines += [
            "## 組み合わせのルーティン",
            "",
            "ルーティンは、複数のメニューを順に実行する組み合わせです。",
            "",
            *[_index_line(item) for item in combined],
            "",
        ]
    if weekly:
        lines += [
            "## 1 週間のトレーニング（月曜〜日曜）",
            "",
            "曜日ごとのルーティンとメニューを、月曜から順に並べています。",
            "",
            *[_index_line(item) for item in weekly],
            "",
        ]
    lines += [
        "## Intervalian を入れる",
        "",
        f"Intervalian は iPhone / iPad と Android で使えます。料金とそのほかの機能は [Intervalian のページ]({APP_URL}) に書いています。",
        "",
        *_store_links(),
    ]
    return "\n".join(lines) + "\n"


def render_pages(items: list[Item]) -> dict[str, str]:
    """ファイル名 -> 内容。並びと内容は items だけで決まる。ルーティンの部品のメニューはページにしない。"""
    parts = component_ids(items)
    pages = {INDEX_PAGE_NAME: _render_index_page(items, parts)}
    for item in items:
        if item.id in parts:
            continue
        render = _render_menu_page if item.kind == "menu" else _render_routine_page
        pages[f"{MENU_PAGE_PREFIX}{item.id}.md"] = render(item, items, parts)
    return pages


# --- ファイルの読み書き --------------------------------------------------------------------------
def is_generated(path: Path) -> bool:
    if path.is_symlink() or not path.is_file():
        return False
    lines = path.read_text(encoding="utf-8", errors="replace").split("\n")
    if lines[0] != "---" or "---" not in lines[1:]:
        return False
    return MARKER_LINE in lines[1: lines.index("---", 1)]


def _write_if_changed(path: Path, data: bytes) -> None:
    if not path.is_file() or path.read_bytes() != data:
        path.write_bytes(data)


def write_pages(pages: dict[str, str], out_dir: Path) -> None:
    # 書けない文字があれば、削除や書き込みを始める前に止まるように、先に全ページを bytes にする。
    encoded = {name: content.encode("utf-8") for name, content in pages.items()}
    out_dir.mkdir(parents=True, exist_ok=True)
    # 印の無いファイルは、同じ名前でも上書きしない。何も書く前にまとめて確かめる。
    blocked = sorted(
        name for name in pages
        if (out_dir / name).exists() or (out_dir / name).is_symlink()
        if not is_generated(out_dir / name)
    )
    if blocked:
        raise CatalogError(f"生成の印が無いファイルは上書きしません: {', '.join(blocked)}")
    for path in sorted(out_dir.glob("intervalian-menu*.md")):
        if path.name not in pages and is_generated(path):
            path.unlink()
    for name, data in encoded.items():
        _write_if_changed(out_dir / name, data)


def check_guide_menus(items: list[Item]) -> None:
    """対応表のやり方ページのファイルがあり、メニューがページを持つことを確かめる。"""
    with_page = {item.id for item in items if item.kind == "menu"} - component_ids(items)
    for slug, menu_ids in GUIDE_MENUS.items():
        name = f"intervalian-guide-{slug}.md"
        if slug not in GUIDES or not (GUIDE_DIR / name).is_file():
            raise CatalogError(f"対応表のやり方ページがありません: {name}")
        missing = [menu_id for menu_id in menu_ids if menu_id not in with_page]
        if missing:
            raise CatalogError(f"対応表のメニューのページがありません({name}): {', '.join(missing)}")


def _is_generated_data(path: Path) -> bool:
    if path.is_symlink() or not path.is_file():
        return False
    try:
        return json.loads(path.read_text(encoding="utf-8")).get("generatedBy") == SCRIPT_REL
    except (ValueError, AttributeError):
        return False


def build(snapshot_dir: Path, out_dir: Path, data_path: Path | None = None) -> list[Item]:
    """data_path を渡したときだけ、タイマーの設定も書く(試しの生成で data/ を書き換えない)。"""
    items = load_snapshot(snapshot_dir)
    check_guide_menus(items)
    pages = render_pages(items)
    data = None
    if data_path is not None:
        data = render_timer_data(items).encode("utf-8")
        if (data_path.exists() or data_path.is_symlink()) and not _is_generated_data(data_path):
            raise CatalogError(f"生成の印が無いファイルは上書きしません: {data_path}")
    write_pages(pages, out_dir)
    if data is not None:
        data_path.parent.mkdir(parents=True, exist_ok=True)
        _write_if_changed(data_path, data)
    return items


class _SameHostRedirect(urllib.request.HTTPRedirectHandler):
    """転送は、https で同じホストのときだけ従う(写しに別の場所の内容を入れない)。"""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        origin, target = urllib.parse.urlsplit(req.full_url), urllib.parse.urlsplit(newurl)
        if target.scheme != "https" or target.netloc.lower() != origin.netloc.lower():
            raise CatalogError(f"転送先が https の同じホストではありません: {newurl}")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def http_get(url: str) -> bytes:
    opener = urllib.request.build_opener(_SameHostRedirect())
    try:
        request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        with opener.open(request, timeout=30) as response:
            data = response.read(MAX_DOWNLOAD_BYTES + 1)
    # ValueError: base-url や転送先(Location)の URL が壊れていると、urllib が投げる。
    except (OSError, http.client.HTTPException, ValueError) as error:
        raise CatalogError(f"取得できませんでした: {url}: {error}") from error
    if len(data) > MAX_DOWNLOAD_BYTES:
        raise CatalogError(f"大きすぎます: {url}")
    return data


def _indented(data: bytes, where: str) -> bytes:
    # 公開中の index.json は字下げの無い 1 行で配信される。写しの差分を行ごとに読めるようにそろえる。
    document = parse_json(data, where)
    try:
        text = json.dumps(document, ensure_ascii=False, indent=2)
    except RecursionError as error:
        # 字下げ付きの書き出しは、読み取りより浅い入れ子で失敗する版の Python がある。
        raise CatalogError(f"{where}: 入れ子が深すぎて字下げできません") from error
    return (text + "\n").encode("utf-8")


def fetch(snapshot_dir: Path, base_url: str, get: Callable[[str], bytes] = http_get) -> list[Item]:
    """日本語の項目を取得し、すべて検証できたときだけ写しを置き換える。"""
    if not base_url.startswith("https://") or not base_url.endswith("/"):
        raise CatalogError(f"base-url は https:// で始まり / で終わる URL にしてください: {base_url}")
    index_data = get(base_url + "index.json")
    downloaded: dict[str, bytes] = {}

    def download(entry_path: str) -> bytes:
        downloaded[entry_path] = get(base_url + entry_path)
        return downloaded[entry_path]

    items = read_catalog(parse_json(index_data, "index.json"), download)
    # 途中で失敗して写しが半端に置き換わらないように、書き始める前にすべてそろえる。
    files = {name: _indented(data, name) for name, data in {**downloaded, "index.json": index_data}.items()}

    entries_dir = snapshot_dir / "entries"
    entries_dir.mkdir(parents=True, exist_ok=True)
    for name, data in files.items():
        _write_if_changed(snapshot_dir / name, data)
    for path in sorted(entries_dir.glob("*.json")):
        relative = f"entries/{path.name}"
        # この関数が保存する形の名前だけを消す。
        if relative not in downloaded and ENTRY_PATH_RE.match(relative):
            path.unlink()
    return items


def _counts(items: list[Item]) -> str:
    menus = sum(1 for item in items if item.kind == "menu")
    return f"メニュー {menus} 件、ルーティン {len(items) - menus} 件"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    fetch_parser = commands.add_parser("fetch", help="公開カタログを取得して写しを更新する")
    fetch_parser.add_argument("--base-url", default=CATALOG_BASE_URL)
    build_parser = commands.add_parser("build", help="写しからページを生成する")
    build_parser.add_argument("--out", type=Path, default=DEFAULT_OUT_DIR)
    build_parser.add_argument(
        "--data", type=Path, default=None,
        help=f"タイマーの設定の書き出し先(省略すると、--out が既定のときだけ {DEFAULT_DATA_PATH} に書く)",
    )
    for sub in (fetch_parser, build_parser):
        sub.add_argument("--snapshot", type=Path, default=DEFAULT_SNAPSHOT_DIR)
    args = parser.parse_args(argv)

    try:
        if args.command == "fetch":
            items = fetch(args.snapshot, args.base_url)
            print(f"fetch: {_counts(items)}を {args.snapshot} に保存しました")
        else:
            data_path = args.data
            if data_path is None and args.out.resolve() == DEFAULT_OUT_DIR.resolve():
                data_path = DEFAULT_DATA_PATH
            items = build(args.snapshot, args.out, data_path)
            parts = component_ids(items)
            written = f"。タイマーの設定は {data_path} に書きました" if data_path else "。タイマーの設定は書いていません"
            print(
                f"build: {_counts(items)}を読み、ページ {len(items) - len(parts)} 件"
                f"(ルーティンの部品のメニュー {len(parts)} 件は作らない)と一覧 1 件を {args.out} に生成しました{written}"
            )
            for routine_id in unresolved_routines(items):
                print(
                    f"build_menu_pages.py: 注意: {routine_id} は menuEntryIds と含まれるメニューの対応が付かない"
                    "ため、対応の付かないメニューのリンクと案内を出していません",
                    file=sys.stderr,
                )
    except CatalogError as error:
        print(f"build_menu_pages.py: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
