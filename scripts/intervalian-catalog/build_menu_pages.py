#!/usr/bin/env python3
"""build_menu_pages.py — Intervalian の公開カタログから、サイトのメニュー紹介ページを生成する。

使い方（リポジトリのルートで実行）:
  python3 scripts/intervalian-catalog/build_menu_pages.py fetch   # 公開カタログを取得して写し(snapshot/)を更新
  python3 scripts/intervalian-catalog/build_menu_pages.py build   # 写しから content/apps/ のページを生成

ビルド(hugo)がネットワークに依存せず、差分をレビューできるように、取得と生成は別の操作にする。
カタログの文字列は信頼しない入力として扱い、本文は ASCII の記号をすべてバックスラッシュで
エスケープする。URL とファイル名には、検証した id だけを使う。
生成する対象・書かないもの・更新の手順は docs/site-structure-runbook.md §4。
"""
from __future__ import annotations

import argparse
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

ID_RE = re.compile(r"[a-z0-9][a-z0-9-]*\Z")
ENTRY_PATH_RE = re.compile(r"entries/[a-z0-9][a-z0-9-]*\.json\Z")

APP_URL = "/apps/intervalian/"
MENUS_URL = "/apps/intervalian/menus/"
ICON_PATH = "/images/apps/intervalian/icon.png"
DISCLOSURE = "> このページは、Intervalian の開発元である H Labs Works が書いています。"
APP_STORE_URL = "https://apps.apple.com/jp/app/id6795600024"
PLAY_STORE_URL = "https://play.google.com/store/apps/details?id=com.hlabsworks.intervalian"
PLAY_CAMPAIGN = "intervalian_menus"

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
REST_KIND = SEGMENT_KIND_LABELS[2]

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

# やり方ページの title と同じ(test_build_menu_pages.py が実ページと照合する)。
GUIDES = {
    "tabata": ("/apps/intervalian/guides/tabata/", "タバタ式トレーニングのやり方とタイマーの設定（20 秒・10 秒 × 8）"),
    "hiit-40-20": ("/apps/intervalian/guides/hiit-40-20/", "HIIT のタイマーの設定（運動 40 秒・休憩 20 秒）"),
    "pomodoro": ("/apps/intervalian/guides/pomodoro/", "ポモドーロ・テクニックのやり方とタイマーの設定（25 分・5 分）"),
}
MAX_RELATED = 5

# 「(12分)」「（自宅33分）」のような、名前の末尾の時間表記。ページの title では合計時間と重なるので外す。
_TIME_SUFFIX_RE = re.compile(r"\s*[（(]\s*(?:自宅)?\s*\d+(?:\.\d+)?\s*(?:分|秒|時間)\s*[）)]\s*\Z")
_PUNCTUATION_RE = re.compile("([" + re.escape(string.punctuation) + "])")
# 改行とタブ以外の制御文字と、表示の向きを変える文字。
_CONTROL_RE = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\u200b\u200e\u200f\u202a-\u202e\u2066-\u2069\ufeff]")
_PARAGRAPH_BREAKS = ("\r\n", "\r", "\u2028", "\u2029")


class CatalogError(Exception):
    """カタログの内容か写しに問題があり、ページを生成できない。"""


@dataclass(frozen=True)
class Segment:
    kind: str
    name: str
    seconds: int
    note: str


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


def parse_menu(raw: object, where: str) -> Menu:
    menu = _object(raw, where)
    segments = []
    for position, raw_segment in enumerate(_array(menu, "segments", where)):
        label = f"{where}.segments[{position}]"
        segment = _object(raw_segment, label)
        kind = _number(segment, "type", label)
        if kind not in SEGMENT_KIND_LABELS:
            _fail(label, f"type が未知の値です: {kind}")
        segments.append((
            _number(segment, "orderIndex", label),
            Segment(
                kind=SEGMENT_KIND_LABELS[kind],
                name=_text(segment, "name", label),
                seconds=_number(segment, "durationSeconds", label),
                note=_optional_text(segment, "description", label),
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
        name=_text(menu, "name", where),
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

    return Item(
        id=entry["id"],
        kind=entry["type"],
        title=_one_line(_text(title, "ja", f"{where}.title")),
        lead=_text(description, "ja", f"{where}.description"),
        seconds=_number(entry, "estimatedSeconds", where, minimum=1),
        category=_optional_text(entry, "category", where) or None,
        level=_optional_text(entry, "level", where) or None,
        tags=tuple(tags),
        entry_path=entry["entryPath"],
        menus=menus,
        menu_entry_ids=tuple(menu_entry_ids),
    )


def parse_json(data: bytes, where: str) -> object:
    try:
        return json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as error:
        raise CatalogError(f"{where}: JSON として読めません: {error}") from error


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


def base_name(title: str) -> str:
    return _TIME_SUFFIX_RE.sub("", title).strip() or title


def first_sentence(text: str, limit: int = 80) -> str:
    line = _one_line(text)
    end = line.find("。")
    sentence = line if end < 0 else line[: end + 1]
    return sentence if len(sentence) <= limit else sentence[: limit - 1] + "…"


# --- ページの組み立て ----------------------------------------------------------------------------
def play_url(campaign: str) -> str:
    referrer = f"utm_source=hlabsworks.com&utm_medium=referral&utm_campaign={campaign}"
    return f"{PLAY_STORE_URL}&referrer={urllib.parse.quote(referrer, safe='')}"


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
        *_table(["項目", "内容"], settings),
        "",
        f"{'#' * heading_level} {heading}",
        "",
        *_table(["順", "種類", "ステップ名", "時間", "説明"], steps),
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


def _howto(item: Item) -> list[str]:
    noun = "ルーティン" if item.kind == "routine" else "メニュー"
    # ルーティンのボタンは「取得(1pt)」のように、使うポイント数が添えられることがある
    # (app_ja.arb の catalogDetailInstallActionWithPoints)。
    install = "「取得」のボタン" if item.kind == "routine" else "「取得」"
    return [
        f"## Intervalian でこの{noun}を使う",
        "",
        f"公開{noun}は、アプリから取り込んで使えます。",
        "",
        "1. メニューの一覧の上部にあるカタログのアイコン（地球と虫めがねの絵）をタップします。",
        f"2. 「{md_escape(item.title)}」を選びます。",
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
    return [GUIDES[key] for key in keys]


def _related_menus(item: Item, items: list[Item]) -> list[Item]:
    same = [other for other in items if other.kind == "menu" and other.group == item.group]
    if item.kind == "menu":
        # 自分の次から一周する。どのメニューにも、ほかのページからのリンクが付くようにする。
        position = next(i for i, other in enumerate(same) if other.id == item.id)
        candidates = same[position + 1:] + same[:position]
    else:
        candidates = [other for other in same if other.id not in item.menu_entry_ids]
    return candidates[:MAX_RELATED]


def _related_section(item: Item, items: list[Item]) -> list[str]:
    lines = ["## 関連", ""]
    related = _related_menus(item, items)
    if related:
        lines += ["### 同じ種類のメニュー", ""]
        lines += [f"- [{md_escape(other.title)}]({other.url})（{format_exact(other.seconds)}）" for other in related]
        lines.append("")
    guides = _guides_for(item)
    if guides:
        lines += ["### やり方ページ", ""]
        lines += [f"- [{title}]({url})" for url, title in guides]
        lines.append("")
    lines.append(f"[公開メニューの一覧]({MENUS_URL}) ／ [Intervalian のページ]({APP_URL})")
    return lines


def _routine_menu_links(routine: Item, items_by_id: dict[str, Item]) -> list[Item | None]:
    """routine.menus の順に、同じ中身の単体メニューの項目を対応させる(合間の休憩は None)。"""
    entry_ids = iter(routine.menu_entry_ids)
    links: list[Item | None] = []
    for menu in routine.menus:
        target = None if menu.is_gap() else items_by_id.get(next(entry_ids, ""))
        matches = target is not None and target.kind == "menu" and target.menus[0].has_same_steps(menu)
        links.append(target if matches else None)
    return links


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


def _render_menu_page(item: Item, items: list[Item]) -> str:
    menu = item.menus[0]
    name = base_name(item.title)
    lines = [
        *_front_matter(
            title=f"{name}の時間配分（{format_about(item.seconds)}）",
            url=item.url,
            summary=f"{name}の時間配分（合計 {format_exact(item.seconds)}）。{first_sentence(item.lead)}",
            source=item.entry_path,
        ),
        "",
        DISCLOSURE,
        "",
        *_description_paragraphs(item.lead, menu.description),
        *_summary_lines(item),
        "",
        "## 時間配分",
        "",
        *_timing_tables(menu, heading_level=3),
        "",
        *_caution_section([menu.caution]),
        *_howto(item),
        "",
        *_related_section(item, items),
    ]
    return "\n".join(lines) + "\n"


def _render_routine_page(item: Item, items: list[Item]) -> str:
    name = base_name(item.title)
    links = _routine_menu_links(item, {other.id: other for other in items})
    contents = []
    details = []
    for number, (menu, target) in enumerate(zip(item.menus, links), start=1):
        total = format_exact(menu.total_seconds())
        if menu.is_gap():
            contents.append(f"{number}. {md_escape(menu.name)}（{total}）")
            continue
        label = f"[{md_escape(target.title)}]({target.url})" if target else md_escape(menu.name)
        contents.append(f"{number}. {label}（{total}）")
        details += [f"### {number}. {md_escape(menu.name)}", ""]
        details += [line for p in _paragraphs(menu.description) for line in (p, "")]
        details += _timing_tables(menu, heading_level=4)
        details.append("")

    lines = [
        *_front_matter(
            title=f"{name}の時間配分（{format_about(item.seconds)}）",
            url=item.url,
            summary=f"{name}の時間配分（合計 {format_exact(item.seconds)}）。{first_sentence(item.lead)}",
            source=item.entry_path,
        ),
        "",
        DISCLOSURE,
        "",
        *_description_paragraphs(item.lead, ""),
        *_summary_lines(item),
        "",
        "## 含まれるメニュー（実行する順）",
        "",
        *contents,
        "",
        "## 時間配分",
        "",
        *details,
        *_caution_section([menu.caution for menu in item.menus]),
        *_howto(item),
        "",
        *_related_section(item, items),
    ]
    return "\n".join(lines) + "\n"


def _index_line(item: Item) -> str:
    facts = [format_exact(item.seconds)]
    if item.level in LEVEL_LABELS:
        facts.append(LEVEL_LABELS[item.level])
    return f"- [{md_escape(item.title)}]({item.url})（{'・'.join(facts)}）— {md_escape(first_sentence(item.lead))}"


def _render_index_page(items: list[Item]) -> str:
    menus = [item for item in items if item.kind == "menu"]
    routines = [item for item in items if item.kind == "routine"]
    counts = f"メニュー {len(menus)} 件とルーティン {len(routines)} 件"
    lines = [
        *_front_matter(
            title="Intervalian の公開メニュー一覧（時間配分つき）",
            url=MENUS_URL,
            summary=f"インターバルタイマー Intervalian の公開カタログにある、日本語の{counts}の一覧。合計時間とレベル、各ステップの時間配分を確認できます。",
            source="index.json",
            showtoc=True,
        ),
        "",
        DISCLOSURE,
        "",
        f"Intervalian の公開カタログにある、日本語の{counts}の一覧です。名前を選ぶと、時間配分と取り込み方を見られます。",
        "",
    ]
    for group in GROUP_ORDER:
        members = [item for item in menus if item.group == group]
        if not members:
            continue
        lines += [f"## {GROUP_LABELS[group]}", "", *[_index_line(item) for item in members], ""]
    if routines:
        lines += [
            "## ルーティン",
            "",
            "ルーティンは、複数のメニューを順に実行する組み合わせです。",
            "",
            *[_index_line(item) for item in routines],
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
    """ファイル名 -> 内容。並びと内容は items だけで決まる。"""
    pages = {INDEX_PAGE_NAME: _render_index_page(items)}
    for item in items:
        render = _render_menu_page if item.kind == "menu" else _render_routine_page
        pages[f"{MENU_PAGE_PREFIX}{item.id}.md"] = render(item, items)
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
    for name, content in pages.items():
        _write_if_changed(out_dir / name, content.encode("utf-8"))


def build(snapshot_dir: Path, out_dir: Path) -> list[Item]:
    items = load_snapshot(snapshot_dir)
    write_pages(render_pages(items), out_dir)
    return items


def http_get(url: str) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            data = response.read(MAX_DOWNLOAD_BYTES + 1)
    except OSError as error:
        raise CatalogError(f"取得できませんでした: {url}: {error}") from error
    if len(data) > MAX_DOWNLOAD_BYTES:
        raise CatalogError(f"大きすぎます: {url}")
    return data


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

    entries_dir = snapshot_dir / "entries"
    entries_dir.mkdir(parents=True, exist_ok=True)
    for entry_path, data in downloaded.items():
        _write_if_changed(snapshot_dir / entry_path, data)
    _write_if_changed(snapshot_dir / "index.json", index_data)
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
    for sub in (fetch_parser, build_parser):
        sub.add_argument("--snapshot", type=Path, default=DEFAULT_SNAPSHOT_DIR)
    args = parser.parse_args(argv)

    try:
        if args.command == "fetch":
            items = fetch(args.snapshot, args.base_url)
            print(f"fetch: {_counts(items)}を {args.snapshot} に保存しました")
        else:
            items = build(args.snapshot, args.out)
            print(f"build: {_counts(items)}と一覧 1 件を {args.out} に生成しました")
    except CatalogError as error:
        print(f"build_menu_pages.py: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
