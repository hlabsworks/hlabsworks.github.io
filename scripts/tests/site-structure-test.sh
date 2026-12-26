#!/bin/bash
# Labsのテーマ別パス移設（/labs/<テーマ>/）の回帰テスト。
#   (a) 新URL側の必須ファイルが生成されること
#   (b) 旧URL側に http-equiv="refresh" のリダイレクトページが残り、新URLを指していること
#   (c) 全ページの内部リンク(<a href>)が、移設後の出力に実在する場所を指していること
#   (d) 2つ目のテーマを注入しても、Labsトップの一覧・各テーマの記事一覧が正しく分離されること
# 本番の `hugo --gc --minify` 相当（--minify）でビルドし、minify後のHTML（属性値の引用符省略等）
# でも各検査が機能することを確認する。
# ネットワークアクセスはしない（hugo build の出力を静的に検査するだけ）。
#
# 作業ツリーには一切書き込まない: リポジトリを一時ディレクトリに
# コピーし、月次レポートの生成・hugo buildはすべてそのコピー上で行う。旧実装は
# `content/labs/solar/monthly-report/` を trap で無条件に rm -rf していたため、実行前から
# 存在した運営者のファイルや他プロセスの生成物を消しうるバグがあった。
#
# bash 3.2（macOS標準）でも bash 5.x でも構文エラーなく動くこと:
# `$(... <<'PYEOF' ... PYEOF)` のようにヒアドキュメントをコマンド置換の中に直接書くと、
# ヒアドキュメント本文に含まれる `'` の解釈をbash 3.2が誤り、構文エラー(rc=2)になる。
# ヒアドキュメントは必ず単独の文としてファイルへ出力し、その後 `$(cat file)` で読む。
# 実行: bash scripts/tests/site-structure-test.sh
set -u
MIN_CHECKED=100    # (c)内部リンク検査の「検査漏れ」下限件数(<a href>の総数)
MIN_PAGES=30       # 言語設定検査の「検査漏れ」下限件数(index.htmlの総数)
# REPO_ROOT配下のPythonスクリプトをimport/実行する際に __pycache__/*.pyc を
# 作業ツリーへ書き込ませない（バイトコードキャッシュも「一切書き込まない」の対象）。
export PYTHONDONTWRITEBYTECODE=1
HERE=$(cd "$(dirname "$0")" && pwd)
REPO_ROOT=$(cd "$HERE/../.." && pwd)
FAILS=0; PASSES=0
ok()   { PASSES=$((PASSES+1)); }
fail() { FAILS=$((FAILS+1)); echo "FAIL: $*"; }
# Intervalian の Google Play のリンクが 1 件以上あり、すべてに指定の utm_campaign の referrer が
# 付いていること。書式の出典: https://developer.android.com/games/playgames/user-acquisition (2026-12-24 取得)
play_tagged() { # $1=HTML $2=utm_campaign
  local links tagged
  links=$(printf '%s' "$1" | /usr/bin/grep -oE "https://play\.google\.com/store/apps/details\?id=com\.hlabsworks\.intervalian[^\"' >]*")
  [ -n "$links" ] || return 1
  tagged="^https://play\.google\.com/store/apps/details\?id=com\.hlabsworks\.intervalian&(amp;)?referrer=utm_source%3Dhlabsworks\.com%26utm_medium%3Dreferral%26utm_campaign%3D$2\$"
  ! printf '%s\n' "$links" | /usr/bin/grep -qvE "$tagged"
}
# ブラウザーで使うタイマーの部品(<section class=itimer>)。部品の中の Google Play のリンクは
# intervalian_web_timer の印を付けるので、ページ本体のリンクの印と分けて確かめる。
timer_sections() { # $1=HTML $2=keep(部品だけ)|drop(部品を除いた残り)
  printf '%s' "$1" | python3 -X utf8 -c '
import re, sys
pattern = re.compile(r"(?s)<section class=\"?itimer\"?[ >].*?</section>")
html = sys.stdin.read()
sys.stdout.write("".join(pattern.findall(html)) if sys.argv[1] == "keep" else pattern.sub("", html))
' "$2"
}

T=$(mktemp -d)
trap 'rm -rf "$T"' EXIT

# hugoのビルドに必要な範囲を一時ディレクトリにコピーする。
# コピー対象を固定のディレクトリ名一覧にすると、将来 i18n/・
# archetypes/・config/ 等を追加したときにテストと本番ビルドの対象が食い違う
# （言語設定で追加したi18n/を拾えない、等）。生成物・VCS・作業ツリー限定ファイルだけを除外して
# リポジトリルート全体をコピーする方式にする。
SITE="$T/site"
mkdir -p "$SITE"
rsync -a \
  --exclude '.git' --exclude 'public' --exclude 'resources' \
  --exclude '.hugo_build.lock' --exclude '__pycache__' --exclude '*.pyc' \
  --exclude '.DS_Store' --exclude '*.swp' --exclude '.claude' \
  --exclude 'content/labs/solar/monthly-report' --exclude '_incoming' \
  "$REPO_ROOT/" "$SITE/"
# CIが生成する月次レポート(content/labs/solar/monthly-report/)は実リポジトリではなく
# コピー側に生成する。コピー側のディレクトリなので削除してもよい。
MONTHLY_REPORT_DIR="$SITE/content/labs/solar/monthly-report"
mkdir -p "$MONTHLY_REPORT_DIR"

cd "$SITE" || exit 1

echo "# 記事のtags: 記事本文(content/labs/*/YYYY/*.md)が全て空でないtagsを持つこと"
# post_nav_links.html/layouts/labs/list.html/layouts/labshome/rss.xmlはいずれも
# 「tagsを持つ=記事」という判定で記事一覧・前後リンク・RSS・最新記事一覧を組み立てている。
# tags未設定/空配列の記事は、front matterのミスだけでこれらから静かに消えるため、
# 記事ファイル側でtagsが空でないことを機械的に確認する。
ARTICLE_FILES=$(find content/labs -mindepth 3 -maxdepth 3 -path '*/[0-9][0-9][0-9][0-9]/*.md')
while IFS= read -r f; do
  [ -z "$f" ] && continue
  if /usr/bin/grep -qE '^tags: *\[[^]]*"' "$f"; then ok; else fail "記事のtags: ${f} が空でないtagsを持たない"; fi
done <<< "$ARTICLE_FILES"

# site-head-test.sh と同じ理由（本番判定に影響する値を無効化してノイズを消す）でoverrideを使う。
# GA4だけはテスト用IDを設定する: layouts/index.html等へのレイアウト
# 差し替えでも<head>(google_analytics.html)が欠落していないことを(d)で確認するため。
# gtagのscriptタグは<a href>を持たないため、(c)の内部リンク検査には影響しない。
OVERRIDE="$T/override.toml"
cat > "$OVERRIDE" <<'EOF'
[services.googleAnalytics]
  ID = "G-TEST"

[params.adsense]
  client = ""

[params.cloudflareAnalytics]
  token = ""
EOF

DEST="$T/public"

echo "# (0) CI相当の月次レポート生成"
# .github/workflows/hugo.yml の「Render monthly report posts」を模す。フィクスチャは
# test_render_monthly_posts.py の base_snapshot() をそのまま使い、期待値を二重管理しない。
POSTS_DIR="$T/incoming-posts"
mkdir -p "$POSTS_DIR"
python3 - "$REPO_ROOT" <<'PYEOF' > "$T/fixture.json"
import sys, json
sys.path.insert(0, sys.argv[1] + "/scripts/blog-metrics")
import test_render_monthly_posts as t
print(json.dumps(t.base_snapshot(), ensure_ascii=False))
PYEOF
FIXTURE_JSON=$(cat "$T/fixture.json")
FIXTURE_BILLING_MONTH=$(printf '%s' "$FIXTURE_JSON" | python3 -c "import json,sys; print(json.load(sys.stdin)['billing_month'])")
FIXTURE_REPORT_MONTH=$(printf '%s' "$FIXTURE_JSON" | python3 -c "import json,sys; print(json.load(sys.stdin)['report_month'])")
printf '%s' "$FIXTURE_JSON" > "$POSTS_DIR/${FIXTURE_BILLING_MONTH}.json"
python3 "$REPO_ROOT/scripts/blog-metrics/render_monthly_posts.py" --posts-dir "$POSTS_DIR" --out "$MONTHLY_REPORT_DIR" >"$T/render.log" 2>&1
RC=$?
if [ "$RC" = 0 ]; then ok; else fail "render_monthly_posts.py failed: $(cat "$T/render.log")"; fi
MONTHLY_REPORT_URL="labs/solar/monthly-report/${FIXTURE_REPORT_MONTH}/index.html"

hugo --gc --minify --quiet -e production --config "hugo.toml,$OVERRIDE" --buildFuture --destination "$DEST" >/dev/null 2>"$T/hugo.log"
RC=$?
if [ "$RC" = 0 ]; then ok; else fail "hugo build failed: $(cat "$T/hugo.log")"; fi

echo "# (a) 新URL側の必須ファイル"
REQUIRED_FILES='index.html
labs/index.html
labs/solar/index.html
labs/solar/index.xml
labs/solar/2026/cloudy-september-portable-batteries/index.html
labs/solar/metrics/index.html
labs/solar/metrics/methodology/index.html
labs/solar/solar-charge-controller/index.html
labs/tags/index.html
labs/tags/ポータブル電源/index.html
labs/tags/月次実績/index.html
apps/intervalian/index.html
apps/intervalian/guides/index.html
apps/intervalian/guides/tabata/index.html
apps/intervalian/guides/hiit-40-20/index.html
apps/intervalian/guides/pomodoro/index.html
apps/intervalian/guides/interval-walking/index.html
apps/intervalian/menus/index.html
apps/intervalian/import/index.html
ads.txt
app-ads.txt
robots.txt
sitemap.xml'
while IFS= read -r rel; do
  if [ -s "$DEST/$rel" ]; then ok; else fail "必須ファイルが無い、または空: $rel"; fi
done <<< "$REQUIRED_FILES"

# categoriesタクソノミーを無効化しているため、Hugo既定の空の/categories/ページが
# 生成されないこと(hugo.tomlの[taxonomies]がtagのみになっていることの回帰テスト)。
if [ ! -e "$DEST/categories" ]; then ok; else fail "categoriesタクソノミーが無効化されていない(/categories/が生成されている)"; fi

if [ -s "$DEST/$MONTHLY_REPORT_URL" ]; then ok; else fail "CI生成の月次レポートが無い、または空: $MONTHLY_REPORT_URL"; fi

echo "# RSSへの月次レポート混入: CI生成の月次レポートが /labs/solar/index.xml と /labs/index.xml の両方にlinkとして入ること"
MONTHLY_REPORT_LINK="https://hlabsworks.com/labs/solar/monthly-report/${FIXTURE_REPORT_MONTH}/"
SOLAR_RSS=$(cat "$DEST/labs/solar/index.xml" 2>/dev/null || true)
if printf '%s' "$SOLAR_RSS" | /usr/bin/grep -qF "<link>${MONTHLY_REPORT_LINK}</link>"; then ok; else fail "RSS: /labs/solar/index.xml に月次レポート(${MONTHLY_REPORT_LINK})のlinkが無い"; fi
LABS_RSS=$(cat "$DEST/labs/index.xml" 2>/dev/null || true)
if printf '%s' "$LABS_RSS" | /usr/bin/grep -qF "<link>${MONTHLY_REPORT_LINK}</link>"; then ok; else fail "RSS: /labs/index.xml に月次レポート(${MONTHLY_REPORT_LINK})のlinkが無い"; fi

# [permalinks] が効いていないと tags/ が旧URL構成(ルート直下)のまま残る。
if [ ! -e "$DEST/tags" ]; then ok; else fail "旧URL構成の tags/ ディレクトリが生成されている（[permalinks] が効いていない疑い）: $DEST/tags"; fi

TAGS_INDEX=$(cat "$DEST/labs/tags/index.html" 2>/dev/null || true)
if printf '%s' "$TAGS_INDEX" | /usr/bin/grep -qE '<h1[^>]*>タグ</h1>'; then ok; else fail "labs/tags/index.html の見出しが「タグ」になっていない(content/tags/_index.mdのtitle参照)"; fi

# アプリ(AdMob)の販売者確認はストアに登録したデベロッパーサイトのドメイン直下の app-ads.txt を読む。
# AdSense と AdMob は同じ発行者 ID なので、ads.txt と同じ行が入っていること。
ADS_LINE=$(/usr/bin/grep -E '^google\.com, pub-[0-9]{16}, DIRECT, f08c47fec0942fa0$' "$DEST/ads.txt" 2>/dev/null || true)
if [ -n "$ADS_LINE" ] && /usr/bin/grep -qxF "$ADS_LINE" "$DEST/app-ads.txt" 2>/dev/null; then ok; else fail "app-ads.txt に ads.txt と同じ発行者 ID の行が無い"; fi

if /usr/bin/grep -q '^Sitemap:' "$DEST/robots.txt" 2>/dev/null; then ok; else fail "robots.txt に Sitemap 行が無い"; fi
if /usr/bin/grep -qx 'Disallow: /' "$DEST/robots.txt" 2>/dev/null; then fail "robots.txt が Disallow: / になっている（本番ビルドなのに全面禁止）"; else ok; fi

SITEMAP=$(cat "$DEST/sitemap.xml" 2>/dev/null || true)
if printf '%s' "$SITEMAP" | /usr/bin/grep -qF 'https://hlabsworks.com/labs/solar/'; then ok; else fail "sitemap.xml に /labs/solar/ が含まれない"; fi
# 旧URLのルート(/posts/,/tags/,/metrics/,/solar-charge-controller/)、および
# R1'でテーマなしになった/labs/metrics/等の中間URLがsitemapに残っていないことをまとめて確認する。
for old_root in posts tags metrics solar-charge-controller blog labs/metrics labs/monthly-report labs/2026 labs/solar-charge-controller; do
  if printf '%s' "$SITEMAP" | /usr/bin/grep -qF "https://hlabsworks.com/${old_root}/"; then
    fail "sitemap.xml に旧/中間URL https://hlabsworks.com/${old_root}/ がまだ含まれている"
  else
    ok
  fi
done

echo "# sitemap の除外: タグ一覧・タグ個別ページ(/labs/tags/...)と開設告知(hello)が sitemap.xml に含まれないこと"
# タグページは本文がほぼ空のため
# content/tags/_index.md の sitemap.disable(cascade で個別タグにも継承)で sitemap から外し、
# hello は draft: true で非公開にした。タグページ自体はサイト内ナビゲーション用に出力は残す
# (上の必須ファイル検査で labs/tags/index.html 等の存在を確認している)。
if printf '%s' "$SITEMAP" | /usr/bin/grep -qF 'https://hlabsworks.com/labs/tags/'; then
  fail "sitemap.xml にタグページ(https://hlabsworks.com/labs/tags/...)が含まれている"
else
  ok
fi
if printf '%s' "$SITEMAP" | /usr/bin/grep -qF 'https://hlabsworks.com/labs/solar/2026/hello/'; then
  fail "sitemap.xml に開設告知(/labs/solar/2026/hello/)が含まれている"
else
  ok
fi
# 除外が効きすぎて記事・事業ページまで消えていないこと。
for keep_url in / /labs/ /about/ /apps/intervalian/ /labs/solar/2026/cloudy-september-portable-batteries/ /labs/solar/metrics/ "/labs/solar/monthly-report/${FIXTURE_REPORT_MONTH}/"; do
  if printf '%s' "$SITEMAP" | /usr/bin/grep -qF "<loc>https://hlabsworks.com${keep_url}</loc>"; then ok; else fail "sitemap.xml に https://hlabsworks.com${keep_url} が含まれない（除外が効きすぎている疑い）"; fi
done

echo "# 旧/中間URLのパス: 出力ディレクトリそのものに旧/中間URLのパスが存在しないこと(文字列一致だけだとaliasで生成されたファイルを見逃す)"
# sitemap.xmlの文字列不一致だけでは、hugoのaliasで
# `/blog/index.html` のような旧URL側のリダイレクトスタブが実在ファイルとして生成されて
# いても検出できない。出力ディレクトリを直接検索し、0件であることを確認する。
for old_path in blog labs/metrics labs/monthly-report labs/2026; do
  hits=$(find "$DEST" -path "*/${old_path}/*" -o -path "*/${old_path}" 2>/dev/null)
  if [ -z "$hits" ]; then ok; else fail "出力に旧/中間URLのパス ${old_path} が実在する: $(printf '%s' "$hits" | head -3)"; fi
done

echo "# 旧名称/旧URL: 出力(HTML/XML)に「ブログ」という語や /blog/ を含むURLが残っていないこと"
# 「ブログ」への改称後、記事本文中に文脈上必要な「ブログ」が残っていれば
# 報告する方針だが、現状の全記事・固定ページの文面は「Labs」「記事」に統一済みのため、
# 出力全体でゼロ件であることをassertする（0件でなくなった場合は運営者判断が必要）。
BLOG_WORD_OUT=$(find "$DEST" \( -name '*.html' -o -name '*.xml' \) -print)
BLOG_WORD_HITS=0
BLOG_URL_HITS=0
while IFS= read -r page; do
  [ -z "$page" ] && continue
  text=$(cat "$page" 2>/dev/null || true)
  if printf '%s' "$text" | /usr/bin/grep -qF "ブログ"; then
    BLOG_WORD_HITS=$((BLOG_WORD_HITS+1))
    fail "旧名称/旧URL: ${page#"$DEST"/} に「ブログ」という語が含まれている"
  fi
  if printf '%s' "$text" | /usr/bin/grep -qE '(https://hlabsworks\.com)?/blog/'; then
    BLOG_URL_HITS=$((BLOG_URL_HITS+1))
    fail "旧名称/旧URL: ${page#"$DEST"/} に /blog/ を含むURLが含まれている"
  fi
done <<< "$BLOG_WORD_OUT"
if [ "$BLOG_WORD_HITS" = 0 ]; then ok; fi
if [ "$BLOG_URL_HITS" = 0 ]; then ok; fi

echo "# 住居表現: 出力全体に住居・個人を示す禁止語が含まれないこと"
# 数量を表す「〜のうち」(例:「カタログ値14.3kWhのうち実際に」)は
# 住居と無関係なので、「うちで/うちには/うちでは/うちも/うちは」を禁止語に追加しても
# 誤検出しないことをフィクスチャで確認する（下のNOT-MATCHフィクスチャ参照）。
V4_OUT=$(find "$DEST" -name 'index.html' -print)
while IFS= read -r page; do
  [ -z "$page" ] && continue
  html=$(cat "$page" 2>/dev/null || true)
  rel="${page#"$DEST"/}"
  for word in "個人事業" "自宅" "我が家" "わが家" "うちの" "書き手の家" "うちで" "うちには" "うちでは" "うちも" "うちは"; do
    # 公開カタログのメニュー名と説明の「自宅」は「自宅でできる」の意味で、事業者の住居を示さないため、
    # /apps/intervalian/menus/ だけは対象外にする。カタログの文字列以外から来ていないことは
    # scripts/intervalian-catalog の unittest が確かめる。
    if [ "$word" = "自宅" ]; then
      case "$rel" in apps/intervalian/menus/*) continue ;; esac
    fi
    if printf '%s' "$html" | /usr/bin/grep -qF "$word"; then
      fail "住居表現: ${rel} に「${word}」が含まれている"
    else
      ok
    fi
  done
done <<< "$V4_OUT"
# フィクスチャ(mutation対象): 数量の「〜のうち」を誤検出しないこと。
V4_NOT_MATCH_SAMPLE="ポータブル電源4台、カタログ値14.3kWhのうち実際に使えるのは何kWhなのか"
V4_FALSE_POSITIVE=0
for word in "うちで" "うちには" "うちでは" "うちも" "うちは"; do
  if printf '%s' "$V4_NOT_MATCH_SAMPLE" | /usr/bin/grep -qF "$word"; then
    V4_FALSE_POSITIVE=1
    fail "住居表現: 数量の「のうち」フィクスチャ(${V4_NOT_MATCH_SAMPLE})が禁止語「${word}」に誤反応した"
  fi
done
if [ "$V4_FALSE_POSITIVE" = 0 ]; then ok; fi

echo "# 未完成記事: 未完成の予約記事2本(draft: true)と開設告知(hello、draft: true)が出力に含まれないこと"
# hello は「公開予定」を並べただけの開設告知で、役目を終えたため非公開にした。draft のページは aliases も生成されないため、旧URL
# (/posts/2026/hello/)のリダイレクトページも出力に無いことを併せて確認する。
DRAFT_PATHS='labs/solar/2026/soc-4percent-deep-discharge
labs/solar/2026/voltage-only-sell-detection
labs/solar/2026/hello
posts/2026/hello'
while IFS= read -r p; do
  [ -z "$p" ] && continue
  if [ ! -e "$DEST/$p" ]; then ok; else fail "draft: true の記事が出力されている: $p"; fi
done <<< "$DRAFT_PATHS"
# 「下書きメモ」「TODO」を含む未完成記事が出力に1件も無いこと(draft検査の取りこぼし対策)。
DRAFT_MARKER_HITS=$(find "$DEST" -name 'index.html' -exec /usr/bin/grep -lF -e "下書きメモ" -e "TODO" {} + 2>/dev/null)
if [ -z "$DRAFT_MARKER_HITS" ]; then ok; else fail "出力に「下書きメモ」または「TODO」を含むページがある: $DRAFT_MARKER_HITS"; fi

echo "# 強調の印: 書き出した全ページの本文に Markdown の ** が文字のまま出ていないこと"
# 印の内側が記号で外側が日本語だと、Markdown は強調と見ないで ** をそのまま出す。
# コード(pre と code)の中の ** と、数字に挟まれた ** (2**10 など)は対象外。
python3 - "$DEST" <<'PYEOF' > "$T/boldcheck.out" 2>"$T/boldcheck.err"
import pathlib
import re
import sys
from html.parser import HTMLParser

MARK = re.compile(r"(?<!\d)\*\*|\*\*(?!\d)")


class Text(HTMLParser):
    SKIPPED = ("pre", "code", "script", "style")

    def __init__(self):
        super().__init__()
        self.skipped = 0
        self.chunks = []

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIPPED:
            self.skipped += 1

    def handle_endtag(self, tag):
        if tag in self.SKIPPED and self.skipped:
            self.skipped -= 1

    def handle_data(self, data):
        if not self.skipped:
            self.chunks.append(data)


def marks_in(html):
    parser = Text()
    parser.feed(html)
    parser.close()
    found = []
    for chunk in parser.chunks:
        mark = MARK.search(chunk)
        if mark:
            found.append(chunk[max(0, mark.start() - 10):mark.start() + 20].strip())
    return found


bad = 0
# 検査そのものの見本: 累乗の書き方とコードの中は通し、そのまま出た強調の印は見つけること。
for sample, expected in (("<p>2**10 は 1024 です。</p>", False),
                         ("<p><code>a**b</code></p>", False),
                         ("<p>今月は**+370円**（差）でした。</p>", True),
                         ("<p>**10%**で止める。</p>", True)):
    if bool(marks_in(sample)) != expected:
        bad += 1
        print(f"FAIL:検査の見本の結果が違う: {sample}")
dest = pathlib.Path(sys.argv[1])
checked = 0
for page in sorted(dest.rglob("*.html")):
    checked += 1
    for found in marks_in(page.read_text(encoding="utf-8", errors="replace")):
        bad += 1
        print(f"FAIL:{page.relative_to(dest)}: {found}")
print(f"SUMMARY:{checked}:{bad}")
PYEOF
BOLD_CHECK_RC=$?
if [ "$BOLD_CHECK_RC" = 0 ]; then ok; else fail "強調の印の検査のPythonが異常終了した(rc=$BOLD_CHECK_RC): $(cat "$T/boldcheck.err")"; fi
SAW_BOLD_SUMMARY=0
while IFS= read -r line; do
  case "$line" in
    FAIL:*) fail "強調の印がそのまま出ている: ${line#FAIL:}" ;;
    SUMMARY:*)
      SAW_BOLD_SUMMARY=1
      rest="${line#SUMMARY:}"
      bold_checked_n="${rest%%:*}"; bold_bad_n="${rest#*:}"
      echo "  強調の印の検査対象: ${bold_checked_n} 件、該当: ${bold_bad_n} 件"
      if [ "$bold_checked_n" -lt "$MIN_PAGES" ]; then
        fail "強調の印の検査対象が${MIN_PAGES}件未満(${bold_checked_n}件)。検査漏れの疑い"
      elif [ "$bold_bad_n" = "0" ]; then
        ok
      fi
      ;;
  esac
done < "$T/boldcheck.out"
if [ "$SAW_BOLD_SUMMARY" = 1 ]; then ok; else fail "強調の印の検査のSUMMARY行が出力されなかった"; fi

echo "# 言語設定: 全HTMLページの<html lang>がjaであること"
# defaultContentLanguage/[languages.ja]を外すと<html lang="en">
# に戻る（PaperModのbaseof.htmlは.Site.Language.Langを出す。languageCodeパラメータだけでは
# 決まらない）。全index.htmlを対象に走査し、1件でもja以外があればfailする。
python3 - "$DEST" <<'PYEOF' > "$T/langcheck.out" 2>"$T/langcheck.err"
import re
import sys
import pathlib

dest = pathlib.Path(sys.argv[1])
# --minify後は属性値に空白が無ければ引用符が省略される(<html lang=ja>)ため両対応する。
lang_re = re.compile(r'<html\b[^>]*\blang=(?:"([^"]*)"|\'([^\']*)\'|([^\s>]+))', re.IGNORECASE)
checked = 0
bad = []
for page in sorted(dest.rglob("index.html")):
    text = page.read_text(encoding="utf-8", errors="replace")
    m = lang_re.search(text)
    checked += 1
    if not m:
        bad.append(f"{page.relative_to(dest)} に <html lang=...> が見つからない")
    else:
        lang = m.group(1) if m.group(1) is not None else (m.group(2) if m.group(2) is not None else m.group(3))
        if lang != "ja":
            bad.append(f"{page.relative_to(dest)} の lang が ja ではない: {lang!r}")
for b in bad:
    print(f"FAIL:{b}")
print(f"SUMMARY:{checked}:{len(bad)}")
PYEOF
LANG_CHECK_RC=$?
if [ "$LANG_CHECK_RC" = 0 ]; then ok; else fail "lang検査のPythonが異常終了した(rc=$LANG_CHECK_RC): $(cat "$T/langcheck.err")"; fi
SAW_LANG_SUMMARY=0
while IFS= read -r line; do
  case "$line" in
    FAIL:*) fail "${line#FAIL:}" ;;
    SUMMARY:*)
      SAW_LANG_SUMMARY=1
      rest="${line#SUMMARY:}"
      lang_checked_n="${rest%%:*}"; lang_bad_n="${rest#*:}"
      echo "  lang検査対象: ${lang_checked_n} 件、ja以外: ${lang_bad_n} 件"
      if [ "$lang_checked_n" -lt "$MIN_PAGES" ]; then
        fail "lang検査対象が${MIN_PAGES}件未満(${lang_checked_n}件)。検査漏れの疑い"
      elif [ "$lang_bad_n" = "0" ]; then
        ok
      fi
      ;;
  esac
done < "$T/langcheck.out"
if [ "$SAW_LANG_SUMMARY" = 1 ]; then ok; else fail "lang検査のSUMMARY行が出力されなかった（検査が実行されなかった疑い）"; fi

echo "# og:locale: トップページのog:localeがja_JPであること"
INDEX_HTML=$(cat "$DEST/index.html" 2>/dev/null || true)
if printf '%s' "$INDEX_HTML" | /usr/bin/grep -qE '<meta property="?og:locale"? content="?ja_JP"?'; then ok; else fail "og:locale: index.html のog:localeがja_JPでない"; fi

echo "# (b) 旧URLのリダイレクト（http-equiv=refresh で新URLへ）"
# 「旧パス 新パス」の対応表。読み込みは while read で1行ずつ。
# soc-4percent-deep-discharge/voltage-only-sell-detectionは
# 本文に下書きメモ・TODOが残る未完成記事のため draft: true にした(本番未公開)。
# 一度も公開されていない旧URLのalias検査対象からは外す(下の draft 検査で別途確認する)。
# hello(開設告知)も 2026-12-18 に draft: true にしたため alias は生成されない(旧URL
# /posts/2026/hello/ は Cloudflare の redirect-posts ルールが /labs/solar/2026/hello/ へ
# 転送するが、転送先も非公開のため 404 になる。runbook §2 参照)。
OLD_NEW_MAP='posts/ /labs/solar/
posts/2026/cloudy-september-portable-batteries/ /labs/solar/2026/cloudy-september-portable-batteries/
posts/2026/portable-battery-usable-capacity/ /labs/solar/2026/portable-battery-usable-capacity/
metrics/ /labs/solar/metrics/
metrics/methodology/ /labs/solar/metrics/methodology/
solar-charge-controller/ /labs/solar/solar-charge-controller/'
# alias（旧URLのリダイレクトスタブ）自体は実在ファイルなので、(c)の内部リンク
# 検査でリンク先として"実在する"扱いになってしまう。旧URLの集合を作って(c)側で弾く。
ALIAS_PATHS=""
while IFS=' ' read -r old new; do
  [ -z "$old" ] && continue
  page="$DEST/$old/index.html"
  content=$(cat "$page" 2>/dev/null || true)
  if [ -f "$page" ]; then ok; else fail "旧URLの index.html が無い: $old"; continue; fi
  # minify後は値に空白を含まない属性の引用符が省略される(http-equiv=refresh)ため両対応する。
  if printf '%s' "$content" | /usr/bin/grep -qE 'http-equiv="?refresh"?'; then ok; else fail "旧URL $old のページに http-equiv=refresh が無い"; fi
  # 部分一致(grep -F)だと、newが別ページのURLの接頭辞になっている場合に誤って
  # 合格してしまう。content="0; url=X" のXを抽出し、新URLと完全一致で比較する。
  printf '%s' "$content" > "$T/redirect-page.html"
  python3 - "$T/redirect-page.html" <<'PYEOF' > "$T/redirect-target.txt"
import sys, re
text = open(sys.argv[1], encoding="utf-8").read()
m = re.search(r'content="0; url=([^"]+)"', text)
print(m.group(1) if m else "")
PYEOF
  actual=$(cat "$T/redirect-target.txt")
  expected="https://hlabsworks.com${new}"
  old_url="https://hlabsworks.com/${old}"
  if [ "$actual" = "$expected" ]; then ok; else fail "旧URL $old のリダイレクト先が新URL $new と完全一致しない（実際: ${actual:-なし}）"; fi
  if [ "$actual" != "$old_url" ]; then ok; else fail "旧URL $old のリダイレクト先が自分自身になっている（自己ループ）"; fi
  ALIAS_PATHS="${ALIAS_PATHS}/${old}
"
done <<< "$OLD_NEW_MAP"

echo "# (c) 内部リンク検査: 全ページの <a href> が出力に実在する場所を指しているか"
# HTML解析はbashの正規表現より堅牢な標準ライブラリ(re)に任せる。
# alias（旧URLの http-equiv=refresh リダイレクトページ）自体は <a> を持たないので検査対象から除外する。
# Pythonが例外で異常終了しても、このシェルはヒアドキュメント経由の値を素通りさせて
# しまい、SUMMARY行が出ないまま「検査なしで合格」する恐れがある。exit codeを確認し、
# SUMMARY行を実際に見たかどうかのフラグを立てて、見ていなければ明示的にfailさせる。
ALIAS_PATHS="$ALIAS_PATHS" python3 - "$DEST" <<'PYEOF' > "$T/linkcheck.out" 2>"$T/linkcheck.err"
import os
import re
import sys
import pathlib
import urllib.parse

dest = pathlib.Path(sys.argv[1])
domain = "https://hlabsworks.com"
alias_paths = set(p for p in os.environ.get("ALIAS_PATHS", "").splitlines() if p)
# 引用符つきhrefしか拾えないと、minify後(属性値に空白が無ければ引用符が省略される)は
# 検査対象が0件になり、リンク切れがあっても素通りしてしまう。引用符あり/なし両方を拾う。
a_href_re = re.compile(
    r'<a\b[^>]*?\bhref=(?:"([^"]*)"|\'([^\']*)\'|([^\s>]+))', re.IGNORECASE | re.DOTALL
)
refresh_re = re.compile(r'http-equiv="?refresh"?', re.IGNORECASE)

checked = 0
broken = []
for page in sorted(dest.rglob("index.html")):
    text = page.read_text(encoding="utf-8", errors="replace")
    if refresh_re.search(text):
        continue  # 旧URLのリダイレクトページ
    for m in a_href_re.finditer(text):
        href = m.group(1) if m.group(1) is not None else (m.group(2) if m.group(2) is not None else m.group(3))
        if href.startswith(domain + "/"):
            target = href[len(domain):]
        elif href.startswith(("http://", "https://", "mailto:", "tel:", "#")):
            continue
        elif href.startswith("/"):
            target = href
        else:
            continue  # 相対パス等、内部絶対リンクではないものは対象外
        target = target.split("#", 1)[0].split("?", 1)[0]
        if target == "":
            target = "/"
        target = urllib.parse.unquote(target)  # タグ名(日本語)がURLエンコードされているため、実ディレクトリ名に戻す
        if target.startswith("/docs/"):
            # /docs/ 配下は別リポジトリ(hlabsworks/docs、GitHub Pages のプロジェクトサイト)が
            # 同じドメインで配信するアプリ向けの文書(プライバシーポリシー・公開メニューカタログ)。
            # このリポジトリのビルド出力には含まれないため実在検査の対象外にする
            # (docs/site-structure-runbook.md §4)。
            continue
        checked += 1
        if target in alias_paths:
            # alias先(旧URL)自体は実在するが、本文からのリンク先としては不正
            # （新URLへ直接リンクすべき）。
            broken.append(f"{page.relative_to(dest)} が {href} (-> 旧URL {target}、リダイレクトスタブ) を指している。新URLへ直接リンクすべき")
            continue
        if target.endswith("/"):
            dest_file = dest / target.lstrip("/") / "index.html"
        else:
            dest_file = dest / target.lstrip("/")
        if not dest_file.is_file():
            broken.append(f"{page.relative_to(dest)} が {href} (-> {dest_file}) を指しているが実在しない")

for b in broken:
    print(f"FAIL:{b}")
print(f"SUMMARY:{checked}:{len(broken)}")
PYEOF
LINKCHECK_RC=$?
if [ "$LINKCHECK_RC" = 0 ]; then ok; else fail "内部リンク検査のPythonが異常終了した(rc=$LINKCHECK_RC): $(cat "$T/linkcheck.err")"; fi
SAW_SUMMARY=0
while IFS= read -r line; do
  case "$line" in
    FAIL:*) fail "内部リンク切れ: ${line#FAIL:}" ;;
    SUMMARY:*)
      SAW_SUMMARY=1
      rest="${line#SUMMARY:}"
      checked_n="${rest%%:*}"; broken_n="${rest#*:}"
      echo "  内部リンク検査対象: ${checked_n} 件、切れていたリンク: ${broken_n} 件"
      # href抽出が想定通り機能していないと checked_n が0近くまで落ち、
      # broken_nも0のまま「合格」してしまう。下限を設けて検査漏れそのものを検出する。
      if [ "$checked_n" -lt "$MIN_CHECKED" ]; then
        fail "内部リンク検査対象が${MIN_CHECKED}件未満(${checked_n}件)。<a href>の抽出漏れの疑い"
      elif [ "$broken_n" = "0" ]; then
        ok
      fi
      ;;
  esac
done < "$T/linkcheck.out"
# SUMMARY行を一度も見ていなければ、Pythonが例外で終了した等の理由で検査自体が
# 行われなかった疑いがある。rc=0でもSUMMARYが無ければ検査漏れとしてfailさせる。
if [ "$SAW_SUMMARY" = 1 ]; then ok; else fail "内部リンク検査のSUMMARY行が出力されなかった（検査が実行されなかった疑い）"; fi

echo "# (d) テーマ別パス化: 2つ目のテーマを注入しても一覧が正しく分離されること"
# フィクスチャで2つ目のテーマ(fixture-theme)をLabs直下に注入する。
mkdir -p "$SITE/content/labs/fixture-theme/2026"
cat > "$SITE/content/labs/fixture-theme/_index.md" <<'EOF'
---
title: "フィクスチャテーマ"
description: "R1'回帰テスト用の2つ目のテーマ(フィクスチャ)"
summary: "R1'回帰テスト用の2つ目のテーマ(フィクスチャ)"
---
フィクスチャテーマの概要文。
EOF
# 最新記事一覧: 事業トップの最新記事一覧(home-latest-posts)は新しい順に3件を拾うため、フィクスチャの
# 日付が既存記事より古いと最新3件に入らず、「両テーマの記事が出ること」の検査が機能しない。
# --buildFutureでこのブロックはビルドしているため、既存記事より確実に新しい未来日付にする。
cat > "$SITE/content/labs/fixture-theme/2026/fixture-article.md" <<'EOF'
---
title: "フィクスチャテーマの記事"
date: 2099-01-01T00:00:00+09:00
tags: ["フィクスチャ"]
---
フィクスチャテーマの記事本文。
EOF
DEST_MULTI="$T/public-multi-theme"
hugo --quiet -e production --config "hugo.toml,$OVERRIDE" --buildFuture --destination "$DEST_MULTI" >/dev/null 2>"$T/hugo-multi.log"
RC=$?
if [ "$RC" = 0 ]; then ok; else fail "(d) 2テーマ構成のhugo buildが失敗: $(cat "$T/hugo-multi.log")"; fi

LABS_INDEX=$(cat "$DEST_MULTI/labs/index.html" 2>/dev/null || true)
if printf '%s' "$LABS_INDEX" | /usr/bin/grep -qF 'href="/labs/solar/"'; then ok; else fail "(d) Labsトップに太陽光テーマへのリンクが無い"; fi
if printf '%s' "$LABS_INDEX" | /usr/bin/grep -qF 'href="/labs/fixture-theme/"'; then ok; else fail "(d) Labsトップにフィクスチャテーマへのリンクが無い（2テーマ目がテーマ一覧に出ていない）"; fi

SOLAR_INDEX=$(cat "$DEST_MULTI/labs/solar/index.html" 2>/dev/null || true)
if printf '%s' "$SOLAR_INDEX" | /usr/bin/grep -qF "フィクスチャテーマの記事"; then
  fail "(d) 太陽光テーマの記事一覧に他テーマ(フィクスチャテーマ)の記事が混ざっている"
else
  ok
fi
FIXTURE_THEME_INDEX=$(cat "$DEST_MULTI/labs/fixture-theme/index.html" 2>/dev/null || true)
if printf '%s' "$FIXTURE_THEME_INDEX" | /usr/bin/grep -qF "フィクスチャテーマの記事"; then ok; else fail "(d) フィクスチャテーマの記事一覧に自テーマの記事が出ていない"; fi
if printf '%s' "$FIXTURE_THEME_INDEX" | /usr/bin/grep -qE 'href="?/labs/solar/2026/[a-z-]+/"?'; then
  fail "(d) フィクスチャテーマの記事一覧に太陽光テーマの記事が混ざっている"
else
  ok
fi

echo "# 最新記事一覧: 事業トップの最新記事一覧に両テーマの記事が出ること"
INDEX_MULTI=$(cat "$DEST_MULTI/index.html" 2>/dev/null || true)
if printf '%s' "$INDEX_MULTI" | /usr/bin/grep -qF "/labs/fixture-theme/2026/fixture-article/"; then ok; else fail "最新記事一覧: 事業トップの最新記事一覧にフィクスチャテーマの記事が無い(他テーマの記事が混ざっていない)"; fi
if printf '%s' "$INDEX_MULTI" | /usr/bin/grep -qF "/labs/solar/2026/"; then ok; else fail "最新記事一覧: 事業トップの最新記事一覧に太陽光テーマの記事が無い"; fi

echo "# (d) 事業トップ(index.html)の表示内容"
INDEX_HTML=$(cat "$DEST/index.html" 2>/dev/null || true)
if printf '%s' "$INDEX_HTML" | /usr/bin/grep -qF "H Labs Works"; then ok; else fail "index.html に「H Labs Works」が無い"; fi
if printf '%s' "$INDEX_HTML" | /usr/bin/grep -qF "エイチラボワークス"; then ok; else fail "index.html に「エイチラボワークス」が無い"; fi
if printf '%s' "$INDEX_HTML" | /usr/bin/grep -qF "スマートフォン・タブレット・パソコン向けアプリケーションの開発・運営"; then ok; else fail "index.html に事業内容(アプリ開発・運営)の行が無い"; fi
if printf '%s' "$INDEX_HTML" | /usr/bin/grep -qF "3Dプリンター等を利用したオリジナル雑貨・小物の企画・製造・販売"; then ok; else fail "index.html に事業内容(3Dプリンター雑貨)の行が無い"; fi
# テーマが増えると成り立たなくなる固定文言(「現在のテーマ（太陽光）の実績は…」)を削除し、
# 事業トップからのリンクはテーマ一覧(/labs/<テーマ>/)への導線だけにした。個別テーマの
# ダッシュボードへのリンクは各テーマトップ自身(例: /labs/solar/)に掲載する。
for href in '/about/' '/apps/' '/labs/' '/labs/solar/' '/contact/' '/privacy-policy/'; do
  if printf '%s' "$INDEX_HTML" | /usr/bin/grep -qE "href=\"?${href//\//\\/}\"?"; then
    ok
  else
    fail "index.html に ${href} へのリンクが無い"
  fi
done
# 事業トップはPaperMod既定の記事一覧(post-entry)を使い回さず独自マークアップにしている
# （最新3件の見せ方をブログ記事一覧と区別するため）。`class="post-entry"`（引用符つき）
# しか探していないと、--minify後の `class=post-entry`（値に空白が無いため引用符が省略される）
# を検出できず、常に合格してしまう。class属性値の単語境界でpost-entryを探す。
if printf '%s' "$INDEX_HTML" | /usr/bin/grep -qE 'class="?[^">]*\bpost-entry\b'; then fail "index.html にPaperMod既定の post-entry クラスの記事一覧が漏れている"; else ok; fi
# レイアウト差し替え(layouts/index.html)でも<head>(GA4等)が欠落していないことを確認する。
if printf '%s' "$INDEX_HTML" | /usr/bin/grep -qF "gtag("; then ok; else fail "index.html にGA4タグ(gtag()が無い（レイアウト差し替えでheadが欠落した疑い）"; fi

echo "# home RSS: /index.xmlに事業ページが無く、Labsの記事が入ること"
HOME_RSS=$(cat "$DEST/index.xml" 2>/dev/null || true)
if printf '%s' "$HOME_RSS" | /usr/bin/grep -qF "<link>https://hlabsworks.com/labs/solar/2026/cloudy-september-portable-batteries/</link>"; then ok; else fail "home RSS: /index.xml にLabsの記事(cloudy-september-portable-batteries)が無い"; fi
for bad_link in "https://hlabsworks.com/about/" "https://hlabsworks.com/contact/" "https://hlabsworks.com/privacy-policy/" "https://hlabsworks.com/labs/about/"; do
  if printf '%s' "$HOME_RSS" | /usr/bin/grep -qF "<link>${bad_link}</link>"; then
    fail "home RSS: /index.xml に事業ページ(${bad_link})が混入している"
  else
    ok
  fi
done

echo "# (e) 事業サイトのページが揃っていること"
for rel in about/index.html contact/index.html privacy-policy/index.html apps/index.html labs/about/index.html; do
  if [ -s "$DEST/$rel" ]; then ok; else fail "必須ページが無い、または空: $rel"; fi
done
if [ -s "$DEST/privacy-policy/index.html" ] && /usr/bin/grep -qF "H Labs Works" "$DEST/privacy-policy/index.html"; then
  ok
else
  fail "privacy-policy/index.html に「H Labs Works」が無い"
fi

echo "# 旧URLリダイレクト: 旧URL /page/1/ がcontent/_index.mdのaliasで事業トップへリダイレクトされること"
PAGE1_HTML=$(cat "$DEST/page/1/index.html" 2>/dev/null || true)
if printf '%s' "$PAGE1_HTML" | /usr/bin/grep -qE 'http-equiv="?refresh"?'; then ok; else fail "旧URLリダイレクト: page/1/index.html に http-equiv=refresh が無い"; fi
if printf '%s' "$PAGE1_HTML" | /usr/bin/grep -qF 'content="0; url=https://hlabsworks.com/"'; then ok; else fail "旧URLリダイレクト: page/1/ のリダイレクト先が事業トップ(/)でない"; fi

echo "# メニュー: メニューが4項目であること、全ページのフッターに /privacy-policy/ へのリンクがあること"
MENU_ITEM_COUNT=$(python3 -c "
import re
html = open('$DEST/index.html', encoding='utf-8').read()
# --minify後は属性値の引用符が省略される(id=menu)ため両対応する。
m = re.search(r'<ul id=\"?menu\"?[^>]*>(.*?)</ul>', html, re.S)
body = m.group(1) if m else ''
print(len(re.findall(r'<li>', body)))
")
if [ "$MENU_ITEM_COUNT" = "4" ]; then ok; else fail "メニュー: メニューが4項目ではない(実際: ${MENU_ITEM_COUNT}項目)"; fi

echo "# フッター: 全ページの<footer class=footer>の中にプライバシーポリシー・事業者情報へのリンクがあること"
# params.footer.text(hugo.toml)経由でPaperMod本来の<footer>の中に描画されることを確認する。
# 対象を固定8ページではなく、alias(http-equiv=refreshのリダイレクトページ)を除く全index.htmlと
# 404.htmlにする。minify後は属性値の引用符が省略される(class=footer)ため両対応する。
FOOTER_CHECK_OUT=$(python3 -c "
import re
import pathlib

dest = pathlib.Path('$DEST')
refresh_re = re.compile(r'http-equiv=\"?refresh\"?', re.IGNORECASE)
footer_re = re.compile(r'<footer\b[^>]*\bclass=\"?footer\"?[^>]*>(.*?)</footer>', re.IGNORECASE | re.DOTALL)
checked = 0
bad = []
pages = sorted(dest.rglob('index.html'))
p404 = dest / '404.html'
if p404.is_file():
    pages.append(p404)
for page in pages:
    text = page.read_text(encoding='utf-8', errors='replace')
    if refresh_re.search(text):
        continue
    checked += 1
    m = footer_re.search(text)
    if not m:
        bad.append(f'{page.relative_to(dest)}: <footer class=footer>が見つからない')
        continue
    body = m.group(1)
    if not re.search(r'href=\"?/privacy-policy/\"?', body):
        bad.append(f'{page.relative_to(dest)}: footer内に/privacy-policy/へのリンクが無い')
    if not re.search(r'href=\"?/about/\"?', body):
        bad.append(f'{page.relative_to(dest)}: footer内に/about/へのリンクが無い')
for b in bad:
    print(f'FAIL:{b}')
print(f'SUMMARY:{checked}:{len(bad)}')
")
SAW_FOOTER_SUMMARY=0
while IFS= read -r line; do
  case "$line" in
    FAIL:*) fail "フッター: ${line#FAIL:}" ;;
    SUMMARY:*)
      SAW_FOOTER_SUMMARY=1
      rest="${line#SUMMARY:}"
      footer_checked_n="${rest%%:*}"; footer_bad_n="${rest#*:}"
      echo "  footer検査対象: ${footer_checked_n} 件、不備: ${footer_bad_n} 件"
      if [ "$footer_checked_n" -lt 10 ]; then
        fail "フッター: footer検査対象が10件未満(${footer_checked_n}件)。検査漏れの疑い"
      elif [ "$footer_bad_n" = "0" ]; then
        ok
      fi
      ;;
  esac
done <<< "$FOOTER_CHECK_OUT"
if [ "$SAW_FOOTER_SUMMARY" = 1 ]; then ok; else fail "フッター: footer検査のSUMMARY行が出力されなかった"; fi

echo "# 事業者情報の表: 事業者情報の表(dl.business-info)のレイアウト崩れ対策CSSが出力に含まれること"
# PaperModの .md-content dl が display:flex のため、dl.business-info をblock化して打ち消す
# 上書きルール(assets/css/extended/business.css)が、連結・minify後のCSSにも残っていることを
# 確認する。見た目そのものはシェルテストでは検証できないため、
# 依頼元がブラウザで最終確認する（本タスクの報告に確認先URLとチェックポイントを記載）。
CSS_TEXT=$(find "$DEST" -name '*.css' -exec cat {} + 2>/dev/null || true)
CSS_OK=$(printf '%s' "$CSS_TEXT" | python3 -c "
import re, sys
css = sys.stdin.read()
print('1' if re.search(r'dl\.business-info[^{}]*\{[^{}]*display\s*:\s*block', css) else '0')
")
if [ "$CSS_OK" = "1" ]; then ok; else fail "事業者情報の表: 出力CSSに dl.business-info の display:block 上書きルールが見つからない"; fi

echo "# 本文の表の折り返し: テーマの word-break: keep-all を打ち消す .post-content table の指定が出力CSSに含まれること"
# テーマの reset.css の table { word-break: keep-all } のままだと日本語が区切れず、スマホで表が
# 画面の外に切れる。上書き(assets/css/extended/tables.css)が、連結・minify後のCSSにも残ること。
TABLE_CSS_OK=$(printf '%s' "$CSS_TEXT" | python3 -c "
import re, sys
css = sys.stdin.read()
print('1' if re.search(r'\.post-content\s+table\s*\{[^{}]*word-break\s*:\s*normal', css) else '0')
")
if [ "$TABLE_CSS_OK" = "1" ]; then ok; else fail "本文の表の折り返し: 出力CSSに .post-content table の word-break:normal が見つからない"; fi

echo "# 記事の表の幅: 幅600px以下で字を小さくし、セルの最小幅は余白と罫線を引いても 2 文字が入ること"
# 最小幅が 2 文字に足りないと、端末の字体によっては短い見出し(「発電」など)が 1 文字ずつ縦に並ぶ。
printf '%s' "$CSS_TEXT" > "$T/all.css"
python3 - "$T/all.css" <<'PYEOF' > "$T/narrowtable.out" 2>&1
import re
import sys

css = open(sys.argv[1], encoding="utf-8").read()
base = float(re.search(r"(?<![\w.-])body\{[^{}]*?font-size:\s*([\d.]+)px", css).group(1))
scale = re.search(r"\.post-content\s*>\s*table\s*\{[^{}]*font-size:\s*(0?\.\d+)em", css)
cell = re.search(r"\.md-content\s*>\s*table\s+td\s*\{([^{}]*)\}", css)
if not scale or not cell:
    sys.exit("出力CSSに、記事の表の字を小さくする指定か、セルの指定が無い")
min_width = float(re.search(r"min-width:\s*([\d.]+)em", cell.group(1)).group(1))
side_padding = float(re.search(r"padding:\s*[\d.]+px\s+([\d.]+)px", cell.group(1)).group(1))
font = base * float(scale.group(1))
usable = min_width * font - 2 * side_padding - 2
if usable < 2 * font:
    sys.exit(f"最小幅から余白と罫線を引くと {usable:.1f}px で、2 文字({2 * font:.1f}px)が入らない")
PYEOF
NARROW_TABLE_RC=$?
if [ "$NARROW_TABLE_RC" = 0 ]; then ok; else fail "記事の表の幅: $(cat "$T/narrowtable.out")"; fi

echo "# 計測のページの 4 列の表: 幅600px以下で字を 0.8em 以下にする指定が出力CSSに含まれること"
# SolarChargeController を含む見出しが 2 列に入るので、大きくすると幅 360px の画面で横に動く。
L1S_NARROW_OK=$(printf '%s' "$CSS_TEXT" | python3 -c "
import re, sys
css = sys.stdin.read()
sizes = [float(m) for block in re.findall(r'#metrics-l1s-branch-table td\{([^{}]*)\}', css)
         for m in re.findall(r'font-size:\s*(0?\.\d+)em', block)]
print('1' if sizes and sizes[-1] <= 0.8 else '0')
")
if [ "$L1S_NARROW_OK" = "1" ]; then ok; else fail "計測のページの4列の表: 出力CSSの #metrics-l1s-branch-table td の字が 0.8em より大きい"; fi

echo "# 表の折り返し方: 月ごとの比較表を601px以上で詰める指定と、行の頭の禁則・行の長さの指定が出力CSSにあること"
# 本文の幅 720px では、字と余白を詰めないと 9 列が入りきらず、右の列が隠れる。
python3 - "$T/all.css" <<'PYEOF' > "$T/wrapcheck.out" 2>&1
import re
import sys

css = re.sub(r"/\*.*?\*/", "", open(sys.argv[1], encoding="utf-8").read(), flags=re.S)


def rules(text, media=""):
    """(@media の条件, セレクタの一覧, 宣言) を書かれた順に返す。"""
    start = 0
    while (brace := text.find("{", start)) >= 0:
        depth, end = 1, brace + 1
        while depth and end < len(text):
            depth += {"{": 1, "}": -1}.get(text[end], 0)
            end += 1
        head, body = text[start:brace].split(";")[-1].strip(), text[brace + 1:end - 1]
        if head.startswith("@media"):
            yield from rules(body, head)
        elif not head.startswith("@"):
            yield media, [re.sub(r"\s*>\s*", ">", part.strip()) for part in head.split(",")], body
        start = end


RULES = list(rules(css))


def declared(selector, applies):
    values = {}
    for media, selectors, body in RULES:
        if selector in selectors and applies(media):
            for part in body.split(";"):
                name, _, value = part.partition(":")
                values[name.strip()] = value.strip()
    return values


def over_600(media):
    return not re.search(r"max-width:\s*600px", media)


def any_width(media):
    return media == ""


def up_to_540(media):
    return re.search(r"max-width:\s*540px", media) is not None


def over_540(media):
    return not up_to_540(media)


def side_paddings(style):
    """(左, 右) の padding の指定。"""
    values = style.get("padding", "").split()
    right = values[1] if len(values) > 1 else "".join(values)
    left = values[3] if len(values) > 3 else right
    return style.get("padding-left", left), style.get("padding-right", right)


def at_most_03em(value):
    match = re.fullmatch(r"0|(\d*\.?\d+)em", value)
    return bool(match) and float(match.group(1) or 0) <= 0.3


problems = []
cell = declared("#metrics-layer-cumulative-table td", over_600)
size = re.fullmatch(r"(0?\.\d+)em", cell.get("font-size", ""))
if cell.get("min-width") != "0" or not size or float(size.group(1)) > 0.75:
    problems.append("月ごとの比較表のセルが、601px以上で min-width:0 と 0.75em 以下の字になっていない")
# 左右の余白を広げると、パソコンで右の列がまた隠れる。
for tag in ("th", "td"):
    paddings = side_paddings(declared("#metrics-layer-cumulative-table " + tag, over_600))
    if not all(at_most_03em(value) for value in paddings):
        problems.append(f"月ごとの比較表の {tag} の左右の余白が、601px以上で 0.3em 以下になっていない")
if declared("#metrics-layer-cumulative-table table", any_width).get("text-wrap") != "balance":
    problems.append("月ごとの比較表に text-wrap:balance が無い")
if declared(".post-content table", any_width).get("line-break") != "strict":
    problems.append("本文の表に line-break:strict が無い")
if declared(".post-content>table td", any_width).get("text-wrap") != "balance":
    problems.append("記事の表の本文のセルに text-wrap:balance が無い")
if declared(".post-content>table th", up_to_540).get("text-wrap") != "balance":
    problems.append("記事の表の見出しに、540px以下の text-wrap:balance が無い")
# 広い画面で見出しまでそろえると、「（売電16 / 円で計算）」のように数と単位が割れる。
if any(declared(selector, over_540).get("text-wrap") for selector in (".post-content>table", ".post-content>table th")):
    problems.append("記事の表の見出しが、541px以上でも行の長さをそろえる指定になっている")
if "text-wrap:pretty" in re.sub(r"\s", "", css):
    problems.append("text-wrap:pretty がある(Safari で表の文字が 1 文字ずつ縦に並ぶことがある)")
if problems:
    sys.exit(" / ".join(problems))
PYEOF
WRAP_CHECK_RC=$?
if [ "$WRAP_CHECK_RC" = 0 ]; then ok; else fail "表の折り返し方: $(cat "$T/wrapcheck.out")"; fi

echo "# 計測のページの表: CSSの表の指定が、JSが表を作る囲みのidに当たっていること"
# 囲みの id と同じ名前の class を指定してしまうと、どの表にも当たらないまま気づけない。
python3 - "$DEST" "$REPO_ROOT/layouts/metrics/list.html" <<'PYEOF' > "$T/metricscheck.out" 2>"$T/metricscheck.err"
import pathlib
import re
import sys

dest = pathlib.Path(sys.argv[1])
css = "".join(path.read_text(encoding="utf-8") for path in sorted(dest.rglob("*.css")))
script = "".join(path.read_text(encoding="utf-8") for path in sorted(dest.glob("js/metrics-dashboard*.js")))
sources = script + pathlib.Path(sys.argv[2]).read_text(encoding="utf-8")
# 表を作る関数の中で getElementById している要素が、表の入る囲み。
containers = sorted({
    element for body in re.split(r"\n  function ", script) if "<table" in body
    for element in re.findall(r'getElementById\("([^"]+)"\)', body)
})
selectors = [
    selector.strip() for group in re.findall(r"([^{}]+)\{[^{}]*\}", css) for selector in group.split(",")
    if re.search(r"[#.]metrics-[\w-]+\s(?:.*\s)?(?:table|th|td)\b", selector.strip())
]
problems = []
for element in containers:
    if not re.search(rf'id=\\?"{element}\\?"', sources):
        problems.append(f"id={element} の要素が list.html にも JS にも無い")
    if not any(selector.split()[0] == f"#{element}" for selector in selectors):
        problems.append(f"#{element} の表に当たる指定が無い")
for selector in selectors:
    if selector.split()[0] not in [f"#{element}" for element in containers]:
        problems.append(f"どの表にも当たらない指定: {selector}")
if "Solar<wbr>Charge<wbr>Controller" not in script:
    problems.append("表の SolarChargeController に語の切れ目の折り返し位置が無い")
if not (re.search(r"\.metrics-nowrap\s*\{[^{}]*white-space\s*:\s*nowrap", css) and "metrics-nowrap" in script):
    problems.append("金額と請求月を折らない .metrics-nowrap が、CSS と JS の両方にそろっていない")
for problem in problems:
    print(f"FAIL:{problem}")
print(f"SUMMARY:{len(containers)}:{len(problems)}")
PYEOF
METRICS_CHECK_RC=$?
if [ "$METRICS_CHECK_RC" = 0 ]; then ok; else fail "計測のページの表の検査のPythonが異常終了した(rc=$METRICS_CHECK_RC): $(cat "$T/metricscheck.err")"; fi
SAW_METRICS_SUMMARY=0
while IFS= read -r line; do
  case "$line" in
    FAIL:*) fail "計測のページの表: ${line#FAIL:}" ;;
    SUMMARY:*)
      SAW_METRICS_SUMMARY=1
      rest="${line#SUMMARY:}"
      containers_n="${rest%%:*}"; metrics_bad_n="${rest#*:}"
      echo "  表の囲みの id: ${containers_n} 個、不備: ${metrics_bad_n} 件"
      if [ "$containers_n" -lt 4 ]; then
        fail "計測のページの表: 表の囲みの id が4個未満(${containers_n}個)。検査漏れの疑い"
      elif [ "$metrics_bad_n" = "0" ]; then
        ok
      fi
      ;;
  esac
done < "$T/metricscheck.out"
if [ "$SAW_METRICS_SUMMARY" = 1 ]; then ok; else fail "計測のページの表の検査のSUMMARY行が出力されなかった"; fi

echo "# 計測のページのグラフ: 専用の囲みに入り、縦横比を保たずに描かれ、隠し方・凡例の幅・明るい暗いの指定がそろうこと"
# 縦横比を保つと、狭い画面では下に並ぶ凡例が枠の高さを使い切り、グラフを描く部分が無くなる。
python3 - "$DEST" <<'PYEOF' > "$T/chartcheck.out" 2>"$T/chartcheck.err"
import pathlib
import re
import sys
import unicodedata

dest = pathlib.Path(sys.argv[1])
css = "".join(path.read_text(encoding="utf-8") for path in sorted(dest.rglob("*.css")))
css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
html = (dest / "labs/solar/metrics/index.html").read_text(encoding="utf-8")
# 名前に中身の印が無いと、HTML より長く控えに残る古い JS が、新しい HTML と組み合わさる。
loaded = re.search(r"<script\b[^>]*\ssrc=[\"']?[^\"'\s>]*/(js/metrics-dashboard\.[0-9a-f]{64}\.js)\b", html)
hashed = loaded is not None and (dest / loaded.group(1)).is_file()
source = dest / (loaded.group(1) if hashed else "js/metrics-dashboard.js")
problems = [] if hashed else ["計測のページが、名前に中身の印が付いた JS を読んでいない(前に見た人に古い JS が最大 4 時間残り、グラフが崩れる)"]
# 行ごとのコメントは除いて読む。コメントにした指定で通ったり、説明の文で止まったりしないように。
script = re.sub(r"^\s*//.*$", "", source.read_text(encoding="utf-8"), flags=re.M)


def function_body(name):
    found = re.search(rf"function {name}\(.*?^  \}}", script, flags=re.S | re.M)
    return found.group(0) if found else ""


# 囲み。JS が innerHTML で作る分は、文字列のつなぎ目と \" をほどいて、HTML と同じ形で調べる。
markup = re.sub(r'"\s*\+\s*"', "", script).replace('\\"', '"')
frame = r'<div\b[^>]*\sclass=(?:["\'][^"\'>]*(?<![\w-])|)metrics-chart(?![\w-])[^>]*>\s*$'
canvases = 0
for name, text in (("/labs/solar/metrics/", html), ("metrics-dashboard.js", markup)):
    for tag in re.finditer(r"<canvas\b[^>]*>", text):
        canvases += 1
        if not (re.search(frame, text[:tag.start()]) and re.match(r"[^<]*</canvas>\s*</div>", text[tag.end():])):
            problems.append(f"{name} の canvas が、専用の .metrics-chart の囲みのすぐ中に無い(大きさが決まらない): {tag.group(0)}")

# 囲みの高さ。狭い画面向けの指定で低くしても気づけるように、当たる指定を全部見る。
rules = [([selector.strip() for selector in head.split(";")[-1].split(",")], body)
         for head, body in re.findall(r"([^{}]+)\{([^{}]*)\}", css)]
styles = [
    dict(part.split(":", 1) for part in body.split(";") if ":" in part)
    for selectors, body in rules
    if any(re.search(r"\.metrics-chart(?![\w-])[^\s>+~]*$", selector) for selector in selectors)
]
if not any(style.get("position") == "relative" for style in styles):
    problems.append("出力CSSの .metrics-chart に position:relative が無い(グラフが囲みの大きさに合わせられない)")
heights = [re.fullmatch(r"([\d.]+)px", style[key]) for style in styles for key in ("height", "max-height") if key in style]
if not any("height" in style for style in styles) or not all(height and float(height.group(1)) >= 300 for height in heights):
    problems.append("出力CSSの .metrics-chart の高さが 300px 以上の px で決まっていない(線や棒を描く部分が足りなくなる)")

# 縦横比。どのグラフも chartOptions() の結果をそのまま使い、その中で縦横比を保たないこと。
charts = len(re.findall(r"\bnew\s+Chart\s*\(", script))
chart_options = function_body("chartOptions")
if len(re.findall(r"\boptions:\s*chartOptions\(", script)) != charts:
    problems.append("options に chartOptions() をそのまま使っていないグラフがある(狭い画面で凡例だけで枠が埋まる)")
if not re.search(r"^[ \t]*maintainAspectRatio: false,?\s*$", chart_options, flags=re.M):
    problems.append("chartOptions() に maintainAspectRatio: false が無い(狭い画面で凡例だけで枠が埋まる)")

# Chart.js は、動きの最後のコマと重なった大きさの変更を次に描くまで適用しないので、終わったら描く。
if not re.search(r"\banimation:\s*\{[^}]*\bonComplete:[^}]*\.draw\(\)", chart_options):
    problems.append("chartOptions() の onComplete が draw() を呼んでいない(画面を回したとき、グラフが前の幅のまま残ることがある)")

# 描けないときは囲みごと隠し、凡例を押して隠した系列は、作り直しても隠したままにする。
if not re.search(r"canvas\.parentNode\.style\.display\s*=", function_body("canDraw")):
    problems.append("canDraw() が囲みごと隠していない(描けないとき、高さのある空きが残る)")
if len(re.findall(r"(?<!function )\bcanDraw\(", script)) != charts:
    problems.append("canDraw() を使っていないグラフがある(描けないとき、高さのある空きが残る)")
if len(re.findall(r"\bhidden: isHidden\(", script)) != charts:
    problems.append("hidden: isHidden() の無いグラフがある(単価や明るい・暗いを切り替えると、隠した系列がまた出る)")

# 明るい・暗いを切り替えたら、テーマの色で描き直す。
if "bindChartsToTheme(" not in function_body("init") or '"data-theme"' not in function_body("bindChartsToTheme"):
    problems.append("init() が data-theme の見張りを始めていない(明るい・暗いを切り替えても、グラフの色が前のまま)")
for target, variable in (("color", "--secondary"), ("borderColor", "--tertiary")):
    if not re.search(rf'Chart\.defaults\.{target}\s*=[^\n]*"{variable}"', chart_options):
        problems.append(f"chartOptions() が Chart.defaults.{target} に {variable} を入れていない(暗い表示で文字や線が読みにくくなる)")
    for root in (":root", ":root[data-theme=dark]"):
        if not any(f"{variable}:" in body for selectors, body in rules if root in [s.replace('"', "") for s in selectors]):
            problems.append(f"出力CSSの {root} に {variable} が無い(グラフの色が決まらない)")

# 凡例の名前は全角 2・半角 1 と数えて 49 まで。超えると、幅の狭い画面で左右が切れる。
for key, rule, what in (("boxWidth", r"isNarrow\(context\) \? 12 :", "色見本を 12px に"), ("font", r"\? 11 :", "字を 11px に")):
    if not re.search(rf"\b{key}:[^\n]*{rule}", chart_options):
        problems.append(f"狭い画面で凡例の{what}する指定が無い(長い名前が左右に切れる)")
names = re.search(r"var LAYER_NAMES = \{(.*?)\};", script, flags=re.S)
widths = {label: sum(2 if unicodedata.east_asian_width(char) in "FW" else 1 for char in label)
          for label in re.findall(r'"([^"]*)"', names.group(1) if names else "")}
if not widths or max(widths.values()) > 49:
    longest = max(widths, key=widths.get, default="(LAYER_NAMES が読めない)")
    problems.append(f"凡例の名前が長すぎる(幅の狭い画面で左右が切れる。全角 2・半角 1 で 49 まで): {longest}")

if charts > canvases:
    problems.append("new Chart より canvas が少ない(囲みを確かめられないグラフがある)")
for problem in problems:
    print(f"FAIL:{problem}")
print(f"SUMMARY:{charts}:{canvases}:{len(problems)}")
PYEOF
CHART_CHECK_RC=$?
if [ "$CHART_CHECK_RC" = 0 ]; then ok; else fail "計測のページのグラフの検査のPythonが異常終了した(rc=$CHART_CHECK_RC): $(cat "$T/chartcheck.err")"; fi
SAW_CHART_SUMMARY=0
while IFS= read -r line; do
  case "$line" in
    FAIL:*) fail "計測のページのグラフ: ${line#FAIL:}" ;;
    SUMMARY:*)
      SAW_CHART_SUMMARY=1
      IFS=: read -r _ charts_n canvases_n chart_bad_n <<<"$line"
      echo "  グラフ: ${charts_n} 個、canvas: ${canvases_n} 個、不備: ${chart_bad_n} 件"
      if [ "$charts_n" -lt 2 ] || [ "$canvases_n" -lt 2 ]; then
        fail "計測のページのグラフ: グラフが2つ未満(new Chart ${charts_n}個、canvas ${canvases_n}個)。検査漏れの疑い"
      elif [ "$chart_bad_n" = "0" ]; then
        ok
      fi
      ;;
  esac
done < "$T/chartcheck.out"
if [ "$SAW_CHART_SUMMARY" = 1 ]; then ok; else fail "計測のページのグラフの検査のSUMMARY行が出力されなかった"; fi

echo "# 数字の列: 記事と月次レポートの数の列が、右寄せで折り返さない指定に当たること"
# 数字の列は Markdown の区切りの行を ---: にする。CSS は Hugo が右寄せのセルに付ける style を
# 見るので、Hugo の版(CI は 0.148.2)が変わって書き方が変わったら気づけるようにする。
# この検査は公開の前に走るので、行の見出しや、数と文がまざる列は対象にしない(正しい表で公開が
# 止まらないように、列ごとに見る)。
python3 - "$DEST" "$MONTHLY_REPORT_URL" <<'PYEOF' > "$T/numbercheck.out" 2>"$T/numbercheck.err"
import pathlib
import re
import sys
from html.parser import HTMLParser

# 数。単位と、かっこ書きの注(例「14,336Wh（14.3kWh）」)が付いてもよい。1 つ目のグループが単位。
NUMBER = re.compile(r"[−+\-]?\d[\d,.]*(\s?(?:円|Wh|kWh|kW|W|kg|%|V))?(?:（[^）]*）)?")


class Columns(HTMLParser):
    """td を (表の番号, 列の番号) ごとにためる。"""

    def __init__(self):
        super().__init__()
        self.columns = {}
        self.table = self.column = -1
        self.open = None

    def handle_starttag(self, tag, attrs):
        if tag in ("td", "th", "tr"):
            self.close_cell()
        if tag == "table":
            self.table += 1
        elif tag == "tr":
            self.column = -1
        elif tag in ("td", "th"):
            self.column += 1
        if tag == "td":
            self.open = [dict(attrs).get("style") or "", ""]

    def handle_endtag(self, tag):
        if tag in ("td", "tr", "table"):
            self.close_cell()

    def handle_data(self, data):
        if self.open:
            self.open[1] += data

    def close_cell(self):
        if self.open:
            cell = (self.open[0], self.open[1].strip())
            self.columns.setdefault((self.table, self.column), []).append(cell)
        self.open = None


def check_tables(html, needle):
    """(数の列のセルの数, 不備) を返す。数の列は、1 列目を除き、空と「―」だけのセル以外がすべて数で、
    単位のあるセルを含む列。needle は右寄せのセルの style に含まれるはずの文字列。"""
    parser = Columns()
    parser.feed(html)
    parser.close()
    count, found = 0, []
    for (_, column), cells in parser.columns.items():
        filled = [(style, text) for style, text in cells if text.strip("―—–-")]
        numbers = [NUMBER.fullmatch(text) for _, text in filled]
        if column == 0 or not all(numbers) or not any(number.group(1) for number in numbers):
            continue
        count += len(filled)
        if any(needle not in style for style, _ in filled):
            found.append(f"「{filled[0][1]}」の列が右寄せ(---:)でない")
    return count, found


def sample_table(header, *rows):
    body = "".join("<tr>" + "".join(f"<td>{cell}</td>" for cell in row) + "</tr>" for row in rows)
    head = "".join(f"<th>{cell}</th>" for cell in header)
    return f"<table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>"


dest = pathlib.Path(sys.argv[1])
css = "".join(path.read_text(encoding="utf-8") for path in sorted(dest.rglob("*.css")))
rule = re.search(r'\.post-content\s+td\[style\*=("[^"]*"|[^\]]*)\]\s*\{[^{}]*white-space\s*:\s*nowrap', css)
monthly = dest / sys.argv[2]
problems = []
checked = {"monthly": 0, "article": 0}
# 検査そのものの見本: 正しい表は通し、数の列が左寄せの表は落ちること。
for name, sample, expected in (
    ("行の見出しが数と単位の表", sample_table(("出力", "表示"), ("1200 W", "黄色で知らせる"), ("1400 W", "赤で知らせる")), False),
    ("数の行と文の行がまざる表", sample_table(("項目", "内容"), ("定格の出力", "1500W"), ("差し込み口", "4 口とも同じ")), False),
    ("数の列が左寄せの表", sample_table(("機器", "容量"), ("A", "2,048Wh"), ("合計", "")), True),
    ("「―」がまざる数の列が左寄せの表", sample_table(("機器", "容量"), ("A", "2,048Wh"), ("B", "―")), True),
    ("kW の列が左寄せの表", sample_table(("機器", "出力"), ("A", "1.5kW"), ("B", "3 kW")), True),
):
    if bool(check_tables(sample, "text-align:right")[1]) != expected:
        problems.append(f"検査の見本の結果が違う: {name}")
if not rule:
    problems.append("出力CSSに右寄せのセルを折り返さない指定が無い")
else:
    needle = rule.group(1).strip('"')
    pages = [monthly, *sorted(dest.glob("labs/*/20[0-9][0-9]/*/index.html"))]
    for page in pages:
        count, found = check_tables(page.read_text(encoding="utf-8"), needle)
        checked["monthly" if page == monthly else "article"] += count
        problems.extend(f"{page.relative_to(dest)}: {problem}" for problem in found)
for problem in problems:
    print(f"FAIL:{problem}")
print(f"SUMMARY:{checked['monthly']}:{checked['article']}:{len(problems)}")
PYEOF
NUMBER_CHECK_RC=$?
if [ "$NUMBER_CHECK_RC" = 0 ]; then ok; else fail "数字の列の検査のPythonが異常終了した(rc=$NUMBER_CHECK_RC): $(cat "$T/numbercheck.err")"; fi
SAW_NUMBER_SUMMARY=0
while IFS= read -r line; do
  case "$line" in
    FAIL:*) fail "数字の列: ${line#FAIL:}" ;;
    SUMMARY:*)
      SAW_NUMBER_SUMMARY=1
      IFS=: read -r _ monthly_cells_n article_cells_n number_bad_n <<<"$line"
      echo "  数の列のセル: 月次レポート ${monthly_cells_n} 個、記事 ${article_cells_n} 個、不備: ${number_bad_n} 件"
      if [ "$number_bad_n" = "0" ]; then
        # 月次レポートは固定の見本から作るので、数の列がすべて数えられる(項目・値の 8 と、構成別の
        # 4 行 × 4 列)。記事は増減するので、下限は低くする。
        if [ "$monthly_cells_n" -lt 24 ] || [ "$article_cells_n" -lt 5 ]; then
          fail "数字の列: 調べたセルが少ない(月次レポート ${monthly_cells_n}、記事 ${article_cells_n})。検査漏れの疑い"
        else
          ok
        fi
      fi
      ;;
  esac
done < "$T/numbercheck.out"
if [ "$SAW_NUMBER_SUMMARY" = 1 ]; then ok; else fail "数字の列の検査のSUMMARY行が出力されなかった"; fi

echo "# スマホ幅レイアウト: スマホ幅(480px以下)のメディアクエリ内にdtの高さ崩れ対策が含まれること"
# メディアクエリ内の `.business-info-row dt { flex-basis: auto }`
# (詳細度0,1,1)が、本文内で効く `.md-content .business-info-row dt { flex: 0 0 6em }`
# (詳細度0,2,1)に負けて縦積み時のdtの高さが6em(108px)になっていた。メディアクエリ内にも
# 同じ詳細度のセレクタがあることを確認する。
M1_CSS_OK=$(printf '%s' "$CSS_TEXT" | python3 -c "
import re, sys
css = sys.stdin.read()
m = re.search(r'@media[^{]*max-width:\s*480px[^{]*\{(.*)', css, re.S)
if not m:
    print('0')
else:
    # メディアクエリの中身をブレースの対応を数えて取り出す（ネストしたルールを含むため単純な
    # 最初の}までの切り出しでは足りない）。
    body = m.group(1)
    depth = 1
    end = 0
    for i, ch in enumerate(body):
        if ch == '{':
            depth += 1
        elif ch == '}':
            depth -= 1
            if depth == 0:
                end = i
                break
    inner = body[:end]
    print('1' if re.search(r'\.md-content\s+\.business-info-row\s+dt', inner) else '0')
")
if [ "$M1_CSS_OK" = "1" ]; then ok; else fail "スマホ幅レイアウト: @media (max-width:480px) 内に .md-content .business-info-row dt を含むセレクタが見つからない"; fi

echo "# 読了時間: 事業ページ(about/contact/privacy-policy/apps)に読了時間が表示されないこと"
# 'min'（英語表記）しか探していないと、言語設定後の実際の出力表記「1 分」を見逃す。
# 分/minどちらでも検出する。
for rel in about/index.html contact/index.html privacy-policy/index.html apps/index.html; do
  html=$(cat "$DEST/$rel" 2>/dev/null || true)
  if printf '%s' "$html" | /usr/bin/grep -qE '>[0-9]+[[:space:]]*(分|min)<'; then
    fail "読了時間: $rel に読了時間が表示されている(ShowReadingTime: falseのはず)"
  else
    ok
  fi
done

echo "# 個人情報の混入防止（対象はビルド出力全体）"
# テストコードには実際の番地・電話番号・氏名を書かない。hugo.tomlの設定値との一致・
# owner/phone行の不在だけを機械的に確認する。about本文の<dt>行だけでなく、
# ビルド出力(HTML/XML/JSON/txt)全体を走査し、index.html等への混入も検出できるようにする。
# 型注釈 `-> str | None` はPython 3.9(macOS標準/usr/bin/python3)ではTypeErrorになり、
# この検査全体が実行されずにスキップされる(のにシェル側はexit codeもSUMMARY行の有無も
# 見ていなかったため「検査なしで合格」していた)。`from __future__ import annotations` で
# 型注釈を実行時評価しないようにし(Python 3.9でも動作する)、シェル側は
# exit codeとSUMMARY行を見たかどうかのフラグの両方で検査漏れを検出する。
# ヒアドキュメントはコマンド置換の外で単独の文として実行し、ファイル経由で読む。
python3 - "$DEST" "$SITE/hugo.toml" <<'PYEOF' > "$T/privacycheck.out" 2>"$T/privacycheck.err"
from __future__ import annotations

import re
import sys
import pathlib

dest = pathlib.Path(sys.argv[1])
toml_text = pathlib.Path(sys.argv[2]).read_text(encoding="utf-8")

problems = []


def toml_value(key: str) -> str | None:
    m = re.search(rf'^\s*{re.escape(key)}\s*=\s*"([^"]*)"', toml_text, re.MULTILINE)
    return m.group(1) if m else None


expected_address = toml_value("address")
if expected_address is None:
    problems.append("hugo.toml に params.business.address が見つからない")

for key, label in (("owner", "owner"), ("phone", "phone")):
    v = toml_value(key)
    if v is None:
        problems.append(f"hugo.toml に params.business.{key} が見つからない")
    elif v != "":
        problems.append(f"hugo.toml の params.business.{key} が非空(運営者判断により空欄運用のはず): {v!r}")

about_path = dest / "about/index.html"
if not about_path.is_file():
    problems.append("about/index.html が無いため個人情報チェックを実施できない")
else:
    about_html = about_path.read_text(encoding="utf-8", errors="replace")
    m = re.search(r"<dt>所在地</dt>\s*<dd>\s*([^<]*?)\s*</dd>", about_html)
    if not m:
        problems.append("about/index.html に所在地の行が見つからない")
    elif expected_address is not None:
        shown = m.group(1).strip()
        if shown != expected_address:
            problems.append(f"所在地の表示値がhugo.tomlのaddressと一致しない(表示:{shown!r})")
        if re.search(r"[0-9０-９]", shown):
            problems.append(f"所在地の表示値に数字が含まれている(番地の混入疑い): {shown!r}")

# about本文の<dt>行だけでなく、ビルド出力全体(HTML/XML/JSON/txt/js)を走査する。index.htmlに
# 代表者・電話番号を挿入しても、about本文に番地を追記しても、自前のJS(metrics-dashboard.js等)に
# 電話番号を書いても検出できるようにする。
# 電話番号らしき文字列の判定は、検査本体とその回帰テスト(電話番号パターンフィクスチャ検査)の
# 両方から同じ定義を使うため scripts/tests/phone_patterns.py に切り出してある。
sys.path.insert(0, "scripts/tests")
from phone_patterns import is_phone_like  # noqa: E402

TEL_LINK_RE = re.compile(r'href=["\']?tel:', re.IGNORECASE)
scan_exts = {".html", ".xml", ".json", ".txt", ".js"}
# vendor配下(js/vendor/、assets/js/vendor/chart.umd.min.jsのビルド出力)はMaven webjarからの
# 未編集の外部ライブラリで、数字の密度が高く電話番号パターンに偶然一致しうるため対象外にする。
scan_exclude_dirnames = {"vendor"}
address_follow_re = re.compile(re.escape(expected_address) + r'[^<"\s]') if expected_address else None

for path in sorted(dest.rglob("*")):
    if not path.is_file() or path.suffix.lower() not in scan_exts:
        continue
    if scan_exclude_dirnames & set(path.relative_to(dest).parts[:-1]):
        continue
    text = path.read_text(encoding="utf-8", errors="replace")
    # ファイル名に付く中身の印(64 桁の 16 進)は、数字が続くと電話番号と見分けられないので除いて調べる。
    text = re.sub(r"(?<=\.)[0-9a-f]{64}(?=\.(?:js|css)\b)", "", text)
    rel = path.relative_to(dest)
    if is_phone_like(text):
        problems.append(f"{rel} に電話番号らしき文字列が含まれている(phoneは非掲載のはず)")
    if TEL_LINK_RE.search(text):
        problems.append(f"{rel} に tel: リンクが含まれている(phoneは非掲載のはず)")
    if "代表者" in text:
        problems.append(f"{rel} に「代表者」の文字列が含まれている(ownerは非掲載のはず)")
    if "<dt>電話</dt>" in text:
        problems.append(f"{rel} に <dt>電話</dt> の行が出力されている(phoneは非掲載のはず)")
    if address_follow_re and address_follow_re.search(text):
        problems.append(f"{rel} の所在地の直後に文字が続いている(番地等の混入疑い)")

for p in problems:
    print(f"FAIL:{p}")
print(f"SUMMARY:{len(problems)}")
PYEOF
PRIVACY_CHECK_RC=$?
if [ "$PRIVACY_CHECK_RC" = 0 ]; then ok; else fail "個人情報検査のPythonが異常終了した(rc=$PRIVACY_CHECK_RC): $(cat "$T/privacycheck.err")"; fi
SAW_PRIVACY_SUMMARY=0
while IFS= read -r line; do
  case "$line" in
    FAIL:*) fail "${line#FAIL:}" ;;
    SUMMARY:*)
      SAW_PRIVACY_SUMMARY=1
      n="${line#SUMMARY:}"
      if [ "$n" = "0" ]; then ok; fi
      ;;
  esac
done < "$T/privacycheck.out"
if [ "$SAW_PRIVACY_SUMMARY" = 1 ]; then ok; else fail "個人情報検査のSUMMARY行が出力されなかった（検査が実行されなかった疑い）"; fi

echo "# 電話番号パターン: 電話番号パターンの見逃し例・誤検出例（ダミー値のみ、フィクスチャで検証）"
# 見逃し例(ハイフンなし/空白区切り/+81表記/国番号の後の(0)/市外局番を括弧で囲む/ドット区切り/
# 全角数字)を検出し、誤検出例(日付+連番、data-属性風の文字列、日付(月-日-年)、フリーダイヤル)
# を誤検出しないことを、個人情報検査本体と同じ scripts/tests/phone_patterns.py の
# is_phone_like() を直接呼び出して確認する（ダミー値のみ使用、実在の電話番号は書かない。
# 検査ロジックをモジュールに切り出し、検査本体・回帰テストの両方がロジックの複製ではなく
# 同じ実装を呼ぶようにした）。
python3 - <<'PYEOF' > "$T/phoneregex.out" 2>"$T/phoneregex.err"
import sys

sys.path.insert(0, "scripts/tests")
from phone_patterns import is_phone_like

matches = is_phone_like

# ダミーの電話番号らしき文字列（見逃してはいけない）
must_detect = [
    "電話: 09900000000",            # ハイフンなし
    "電話: 099 000 0000",           # 空白区切り
    "電話: +81-99-000-0000",        # 国際表記
    "電話: 03-0000-0000",           # 標準的なハイフン区切り
    "電話: +81 99 000 0000",        # 国番号の後が空白区切り
    "電話: +81(0)99-000-0000",      # 国番号の後に(0)
    "電話: (03) 1234-5678",         # 市外局番を括弧で囲む
    "電話: 099.000.0000",           # ドット区切り
    "電話: ０９９－０００－００００",  # 全角数字・全角ハイフン
    "電話: (099)000-0000",          # 市外局番の括弧の直後に区切り無し
    "電話: 099ー000ー0000",          # 長音符区切り
    "電話: 099−000−0000",  # U+2212(数学的マイナス記号)区切り
    "電話: 099–000–0000",  # enダッシュ区切り
]
# 誤検出してはいけないダミー文字列
must_not_detect = [
    "記事ID 20260927-001-0001",   # 日付+連番
    'data-2026-09-001をご覧ください',  # data-属性風
    "05-10-2026 に更新",           # 日付(月-日-年)
    "0120-000-000 のフリーダイヤル",  # フリーダイヤル
    "静岡県沼津市の日照時間は長い",  # 通常の文(数字を含まない)
    "ポータブル電源4台、カタログ値14.3kWhのうち実際に使えるのは何kWhなのか",  # 数量の「のうち」
    "12.0123456789",               # 小数部(桁数の多い小数)
    "0.00 0.00 0.000",             # 小数の羅列(区切りが電話番号のパターンに偶然一致する)
]

problems = []
for s in must_detect:
    if not matches(s):
        problems.append(f"見逃し: {s!r} を検出できなかった")
for s in must_not_detect:
    if matches(s):
        problems.append(f"誤検出: {s!r} を電話番号として誤検出した")

for p in problems:
    print(f"FAIL:{p}")
print(f"SUMMARY:{len(problems)}")
PYEOF
PHONE_REGEX_RC=$?
if [ "$PHONE_REGEX_RC" = 0 ]; then ok; else fail "電話番号パターン: フィクスチャ検査のPythonが異常終了した(rc=$PHONE_REGEX_RC): $(cat "$T/phoneregex.err")"; fi
SAW_PHONE_SUMMARY=0
while IFS= read -r line; do
  case "$line" in
    FAIL:*) fail "${line#FAIL:}" ;;
    SUMMARY:*)
      SAW_PHONE_SUMMARY=1
      n="${line#SUMMARY:}"
      if [ "$n" = "0" ]; then ok; fi
      ;;
  esac
done < "$T/phoneregex.out"
if [ "$SAW_PHONE_SUMMARY" = 1 ]; then ok; else fail "電話番号パターン: フィクスチャ検査のSUMMARY行が出力されなかった"; fi

echo "# (f) 所在地未設定/設定時の表示切り替え（home_address_fallback、事業トップも対象）"
ADDR_BLANK_OVERRIDE="$T/addr-blank.toml"
cat > "$ADDR_BLANK_OVERRIDE" <<'EOF'
[params.business]
  address = ""
EOF
DEST_ADDR_BLANK="$T/public-addr-blank"
hugo --quiet -e production --config "hugo.toml,$OVERRIDE,$ADDR_BLANK_OVERRIDE" --destination "$DEST_ADDR_BLANK" >/dev/null 2>"$T/hugo-addr-blank.log"
RC=$?
if [ "$RC" = 0 ]; then ok; else fail "(f) address=空 のhugo buildが失敗: $(cat "$T/hugo-addr-blank.log")"; fi
ABOUT_BLANK=$(cat "$DEST_ADDR_BLANK/about/index.html" 2>/dev/null || true)
if printf '%s' "$ABOUT_BLANK" | /usr/bin/grep -qF "ご請求いただければ遅滞なく開示いたします"; then ok; else fail "(f) address=空 のとき開示文が出ない"; fi
# 所在地フォールバックのロジックは business_address.html に共通化してあるため、
# layouts/index.html(事業トップ)側もaboutと同様に検査する。
INDEX_BLANK=$(cat "$DEST_ADDR_BLANK/index.html" 2>/dev/null || true)
if printf '%s' "$INDEX_BLANK" | /usr/bin/grep -qF "ご請求いただければ遅滞なく開示いたします"; then ok; else fail "(f) address=空 のとき事業トップ(index.html)に開示文が出ない"; fi

ADDR_SET_OVERRIDE="$T/addr-set.toml"
cat > "$ADDR_SET_OVERRIDE" <<'EOF'
[params.business]
  address = "テスト県テスト市"
EOF
DEST_ADDR_SET="$T/public-addr-set"
hugo --quiet -e production --config "hugo.toml,$OVERRIDE,$ADDR_SET_OVERRIDE" --destination "$DEST_ADDR_SET" >/dev/null 2>"$T/hugo-addr-set.log"
RC=$?
if [ "$RC" = 0 ]; then ok; else fail "(f) address=テスト県テスト市 のhugo buildが失敗: $(cat "$T/hugo-addr-set.log")"; fi
ABOUT_SET=$(cat "$DEST_ADDR_SET/about/index.html" 2>/dev/null || true)
if printf '%s' "$ABOUT_SET" | /usr/bin/grep -qF "テスト県テスト市"; then ok; else fail "(f) address=テスト県テスト市 のとき設定値が出ない"; fi
if printf '%s' "$ABOUT_SET" | /usr/bin/grep -qF "ご請求いただければ遅滞なく開示いたします"; then fail "(f) address設定済みなのに開示文が出ている"; else ok; fi
INDEX_SET=$(cat "$DEST_ADDR_SET/index.html" 2>/dev/null || true)
if printf '%s' "$INDEX_SET" | /usr/bin/grep -qF "テスト県テスト市"; then ok; else fail "(f) address=テスト県テスト市 のとき事業トップ(index.html)に設定値が出ない"; fi

echo "# 未来日付記事: no_future_posts_on_home_production（--buildFutureなしの本番ビルドで未来日付の記事が事業トップに出ない）"
# 実在の記事の日付は時間経過で「未来」でなくなるため、日付をnowから動的に計算したフィクスチャ
# 記事を追加コピー先に注入して検証する（実行時点の日付に依存しない回帰テスト）。
FUTURE_DATE=$(python3 -c "import datetime; print((datetime.date.today()+datetime.timedelta(days=730)).isoformat())")
FIXTURE_SLUG="n9-future-fixture-post"
mkdir -p "$SITE/content/labs/solar/2099-n9-fixture"
cat > "$SITE/content/labs/solar/2099-n9-fixture/${FIXTURE_SLUG}.md" <<EOF
---
title: "n9フィクスチャ: 未来日付テスト記事"
date: ${FUTURE_DATE}T00:00:00+09:00
tags: ["テスト"]
---

no_future_posts_on_home_production の回帰テスト用フィクスチャ記事。
EOF
DEST_NOFUTURE="$T/public-nofuture"
hugo --quiet -e production --config "hugo.toml,$OVERRIDE" --destination "$DEST_NOFUTURE" >/dev/null 2>"$T/hugo-nofuture.log"
RC=$?
if [ "$RC" = 0 ]; then ok; else fail "未来日付記事: --buildFutureなしのhugo buildが失敗: $(cat "$T/hugo-nofuture.log")"; fi
INDEX_NOFUTURE=$(cat "$DEST_NOFUTURE/index.html" 2>/dev/null || true)
if printf '%s' "$INDEX_NOFUTURE" | /usr/bin/grep -qF "$FIXTURE_SLUG"; then
  fail "未来日付記事: --buildFutureなしの本番ビルドなのに、未来日付の記事(${FIXTURE_SLUG})が事業トップに出ている"
else
  ok
fi
# フィクスチャ自体が正しく「未来の記事」として振る舞うこと（buildFutureありでは出る）の
# サニティチェック。falseで壊れていたら上のfail検出が無意味になるため。
DEST_WITHFUTURE="$T/public-withfuture"
hugo --quiet -e production --config "hugo.toml,$OVERRIDE" --buildFuture --destination "$DEST_WITHFUTURE" >/dev/null 2>"$T/hugo-withfuture.log"
RC=$?
if [ "$RC" = 0 ]; then ok; else fail "未来日付記事: --buildFutureありのhugo buildが失敗: $(cat "$T/hugo-withfuture.log")"; fi
INDEX_WITHFUTURE=$(cat "$DEST_WITHFUTURE/index.html" 2>/dev/null || true)
if printf '%s' "$INDEX_WITHFUTURE" | /usr/bin/grep -qF "$FIXTURE_SLUG"; then ok; else fail "未来日付記事: フィクスチャ記事が --buildFuture ありでも出ない(フィクスチャ自体が壊れている疑い)"; fi

echo "# アプリ一覧(事業トップ): /apps/<slug>/privacy/ 等の子ページが事業トップのアプリ一覧に混入しないこと"
# アプリ本体・privacyページは、docs/site-structure-runbook.md §4の規約どおり
# content/apps/ 直下のフラットな.mdファイル(url:で個別URLを指定)として追加される想定。
# アプリ本体だけに appEntry: true を付け、privacyページには付けない構成をフィクスチャで再現する。
mkdir -p "$SITE/content/apps"
cat > "$SITE/content/apps/apps-fixture-app.md" <<'EOF'
---
title: "appsフィクスチャアプリ"
appEntry: true
---
no_apps_subpages_leak_to_homeの回帰テスト用フィクスチャ。
EOF
cat > "$SITE/content/apps/apps-fixture-app-privacy.md" <<'EOF'
---
title: "appsフィクスチャアプリのプライバシーポリシー"
url: /apps/apps-fixture-app/privacy/
---
アプリ一覧の回帰テスト用フィクスチャ。
EOF
DEST_APPS_FIXTURE="$T/public-apps-fixture"
hugo --quiet -e production --config "hugo.toml,$OVERRIDE" --destination "$DEST_APPS_FIXTURE" >/dev/null 2>"$T/hugo-apps-fixture.log"
RC=$?
if [ "$RC" = 0 ]; then ok; else fail "アプリ一覧(事業トップ): フィクスチャ込みのhugo buildが失敗: $(cat "$T/hugo-apps-fixture.log")"; fi
INDEX_APPS_FIXTURE=$(cat "$DEST_APPS_FIXTURE/index.html" 2>/dev/null || true)
if printf '%s' "$INDEX_APPS_FIXTURE" | /usr/bin/grep -qF "appsフィクスチャアプリ"; then ok; else fail "アプリ一覧(事業トップ): アプリ本体(appsフィクスチャアプリ)が事業トップのアプリ一覧に出ていない"; fi
if printf '%s' "$INDEX_APPS_FIXTURE" | /usr/bin/grep -qF "appsフィクスチャアプリのプライバシーポリシー"; then
  fail "アプリ一覧(事業トップ): アプリの子ページ(プライバシーポリシー)が事業トップのアプリ一覧に混入している"
else
  ok
fi

echo "# アプリ一覧(/apps/): /apps/ 一覧ページ自体にも appEntry のページだけが並ぶこと"
# 同じフィクスチャで、事業トップ(index.html)だけでなく /apps/ 一覧ページ自体
# (layouts/apps/list.html)も検査する。
APPS_PAGE_FIXTURE=$(cat "$DEST_APPS_FIXTURE/apps/index.html" 2>/dev/null || true)
if printf '%s' "$APPS_PAGE_FIXTURE" | /usr/bin/grep -qF "appsフィクスチャアプリ"; then ok; else fail "アプリ一覧(/apps/): /apps/ 一覧にアプリ本体(appsフィクスチャアプリ)が出ていない"; fi
if printf '%s' "$APPS_PAGE_FIXTURE" | /usr/bin/grep -qF "appsフィクスチャアプリのプライバシーポリシー"; then
  fail "アプリ一覧(/apps/): /apps/ 一覧にアプリの子ページ(プライバシーポリシー)が混入している"
else
  ok
fi

echo "# アプリ(Intervalian): 事業トップ・/apps/ 一覧に /apps/intervalian/ への導線があり、アプリページにストア・プライバシーポリシーのリンクと画像が揃っていること"
# content/apps/intervalian.md(appEntry: true)が事業トップ(layouts/index.html)と /apps/ 一覧
# (layouts/apps/list.html)の両方に並ぶこと。ストアのリンクは外部URLのため(c)の内部リンク検査の
# 対象外、プライバシーポリシー(/docs/配下、別リポジトリ配信)も対象外なので、ここで文字列として
# 確認する。<img src>は(c)が見ないため、アプリページの画像の実在もここで確認する。
# 事業トップは .RelPermalink(/apps/intervalian/)、/apps/ 一覧は PaperMod 既定の .Permalink
# (https://hlabsworks.com/apps/intervalian/)でリンクするため、ドメインの有無を問わない。
for rel in index.html apps/index.html; do
  html=$(cat "$DEST/$rel" 2>/dev/null || true)
  if printf '%s' "$html" | /usr/bin/grep -qE 'href="?(https://hlabsworks\.com)?/apps/intervalian/"?'; then ok; else fail "アプリ(Intervalian): $rel に /apps/intervalian/ へのリンクが無い"; fi
done
APP_HTML=$(cat "$DEST/apps/intervalian/index.html" 2>/dev/null || true)
if printf '%s' "$APP_HTML" | /usr/bin/grep -qF 'https://apps.apple.com/jp/app/id6795600024'; then ok; else fail "アプリ(Intervalian): App Store へのリンクが無い"; fi
if play_tagged "$APP_HTML" intervalian_app_page; then ok; else fail "アプリ(Intervalian): Google Play へのリンクが無いか、utm_campaign=intervalian_app_page の印が無い"; fi
# 事業トップにも両ストアのリンクと訴求点(front matter の appStores / appHighlights)が出ること。
# ストアのリンクは外部URLのため(c)の内部リンク検査では拾えず、ここで直接検査する。
HOME_HTML=$(cat "$DEST/index.html" 2>/dev/null || true)
if printf '%s' "$HOME_HTML" | /usr/bin/grep -qF 'https://apps.apple.com/jp/app/id6795600024'; then ok; else fail "アプリ(Intervalian): 事業トップに App Store へのリンクが無い"; fi
if play_tagged "$HOME_HTML" intervalian_home; then ok; else fail "アプリ(Intervalian): 事業トップに Google Play へのリンクが無いか、utm_campaign=intervalian_home の印が無い"; fi
for kw in 'メニューを作れる' '公開カタログ' '心拍ゾーン' '音声ガイド'; do
  if printf '%s' "$HOME_HTML" | /usr/bin/grep -qF "$kw"; then ok; else fail "アプリ(Intervalian): 事業トップの訴求点に「$kw」が無い"; fi
done
if printf '%s' "$APP_HTML" | /usr/bin/grep -qE 'href="?/docs/intervalian/privacy\.html"?'; then ok; else fail "アプリ(Intervalian): プライバシーポリシー(/docs/intervalian/privacy.html)へのリンクが無い"; fi
printf '%s' "$APP_HTML" > "$T/app-intervalian.html"
python3 - "$DEST" "$T/app-intervalian.html" <<'PYEOF' > "$T/appimg.out" 2>"$T/appimg.err"
import re
import sys
import pathlib

dest = pathlib.Path(sys.argv[1])
text = pathlib.Path(sys.argv[2]).read_text(encoding="utf-8")
# --minify後は属性値の引用符が省略されうる(src=/images/...)ため両対応する。
img_src_re = re.compile(r'<img\b[^>]*?\bsrc=(?:"([^"]*)"|\'([^\']*)\'|([^\s>]+))', re.IGNORECASE | re.DOTALL)
checked = 0
missing = []
for m in img_src_re.finditer(text):
    src = m.group(1) if m.group(1) is not None else (m.group(2) if m.group(2) is not None else m.group(3))
    if not src.startswith("/"):
        continue
    checked += 1
    if not (dest / src.lstrip("/")).is_file():
        missing.append(src)
for s in missing:
    print(f"FAIL:{s}")
print(f"SUMMARY:{checked}:{len(missing)}")
PYEOF
APPIMG_RC=$?
if [ "$APPIMG_RC" = 0 ]; then ok; else fail "アプリ(Intervalian): 画像検査のPythonが異常終了した(rc=$APPIMG_RC): $(cat "$T/appimg.err")"; fi
SAW_APPIMG_SUMMARY=0
while IFS= read -r line; do
  case "$line" in
    FAIL:*) fail "アプリ(Intervalian): 画像が出力に無い: ${line#FAIL:}" ;;
    SUMMARY:*)
      SAW_APPIMG_SUMMARY=1
      rest="${line#SUMMARY:}"
      appimg_checked_n="${rest%%:*}"; appimg_missing_n="${rest#*:}"
      echo "  アプリ画像検査対象: ${appimg_checked_n} 件、無い画像: ${appimg_missing_n} 件"
      # アイコン + スクリーンショット4枚の計5件以上を期待する。0件は<img>抽出漏れの疑い。
      if [ "$appimg_checked_n" -lt 5 ]; then
        fail "アプリ(Intervalian): 画像検査対象が5件未満(${appimg_checked_n}件)。<img src>の抽出漏れの疑い"
      elif [ "$appimg_missing_n" = "0" ]; then
        ok
      fi
      ;;
  esac
done < "$T/appimg.out"
if [ "$SAW_APPIMG_SUMMARY" = 1 ]; then ok; else fail "アプリ(Intervalian): 画像検査のSUMMARY行が出力されなかった"; fi

echo "# アプリ(Intervalian)のやり方ページ: 開発元の明記・ストアのリンク・出典・アプリページとの相互リンクが揃い、一覧やRSSに混入しないこと"
# content/apps/intervalian-guide-*.md(url: /apps/intervalian/guides/<slug>/、appEntry なし)。
# 開発元が自分のアプリを紹介するページなので、開発元が書いたことの明記を必須にする
# (景品表示法のステマ告示、2023-10-01 施行。事業者の表示だと読む人に分かるようにする)。
# 出典は外部URLで(c)の内部リンク検査の対象外のため、ここで文字列として確認する。
GUIDE_APP_HTML=$(cat "$DEST/apps/intervalian/index.html" 2>/dev/null || true)
GUIDE_APPS_LIST_HTML=$(cat "$DEST/apps/index.html" 2>/dev/null || true)
GUIDE_HOME_HTML=$(cat "$DEST/index.html" 2>/dev/null || true)
GUIDE_HOME_RSS=$(cat "$DEST/index.xml" 2>/dev/null || true)
while IFS='|' read -r slug source; do
  [ -z "$slug" ] && continue
  ghtml=$(cat "$DEST/apps/intervalian/guides/$slug/index.html" 2>/dev/null || true)
  if printf '%s' "$ghtml" | /usr/bin/grep -qF 'Intervalian の開発元である H Labs Works が書いています'; then ok; else fail "やり方ページ($slug): 開発元が書いたことの明記が無い"; fi
  # 明記は本文の冒頭(最初の見出し <h2 より前)に置く。末尾に移すと、読む人が広告だと気づく前に
  # 本文を読み終えてしまう。
  gbody="${ghtml#*post-content}"
  ghead="${gbody%%<h2*}"
  if [ "$gbody" != "$ghtml" ] && [ "$ghead" != "$gbody" ] && printf '%s' "$ghead" | /usr/bin/grep -qF 'Intervalian の開発元である H Labs Works が書いています'; then ok; else fail "やり方ページ($slug): 開発元の明記が本文の冒頭(最初の見出しより前)に無い"; fi
  if printf '%s' "$ghtml" | /usr/bin/grep -qF 'https://apps.apple.com/jp/app/id6795600024'; then ok; else fail "やり方ページ($slug): App Store へのリンクが無い"; fi
  if play_tagged "$(timer_sections "$ghtml" drop)" intervalian_guides; then ok; else fail "やり方ページ($slug): Google Play へのリンクが無いか、utm_campaign=intervalian_guides の印が無い"; fi
  if play_tagged "$(timer_sections "$ghtml" keep)" intervalian_web_timer; then ok; else fail "やり方ページ($slug): タイマーの部品の Google Play へのリンクが無いか、utm_campaign=intervalian_web_timer の印が無い"; fi
  if printf '%s' "$ghtml" | /usr/bin/grep -qE 'href="?/apps/intervalian/"?[ >]'; then ok; else fail "やり方ページ($slug): アプリページ(/apps/intervalian/)へのリンクが無い"; fi
  if printf '%s' "$ghtml" | /usr/bin/grep -qF "$source"; then ok; else fail "やり方ページ($slug): 出典のURL($source)が無い"; fi
  if printf '%s' "$GUIDE_APP_HTML" | /usr/bin/grep -qE "href=\"?/apps/intervalian/guides/$slug/\"?[ >]"; then ok; else fail "やり方ページ($slug): アプリページから /apps/intervalian/guides/$slug/ へのリンクが無い"; fi
  if printf '%s' "$ghtml" | /usr/bin/grep -qE 'href="?/apps/intervalian/guides/"?[ >]'; then ok; else fail "やり方ページ($slug): やり方ページの一覧(/apps/intervalian/guides/)へのリンクが無い"; fi
  for other in tabata hiit-40-20 pomodoro interval-walking; do
    [ "$other" = "$slug" ] && continue
    if printf '%s' "$ghtml" | /usr/bin/grep -qE "href=\"?/apps/intervalian/guides/$other/\"?[ >]"; then ok; else fail "やり方ページ($slug): ほかのやり方ページ($other)へのリンクが無い"; fi
  done
done <<'GUIDES'
tabata|https://pubmed.ncbi.nlm.nih.gov/8897392/
hiit-40-20|https://www.mhlw.go.jp/stf/seisakunitsuite/bunya/kenkou_iryou/kenkou/undou/index.html
pomodoro|https://www.pomodorotechnique.com/
interval-walking|https://pubmed.ncbi.nlm.nih.gov/17605959/
GUIDES
# やり方ページの一覧(/apps/intervalian/guides/): 開発元の明記・4本へのリンク・ストアのリンク・アプリページとの相互リンク
GUIDE_INDEX_HTML=$(cat "$DEST/apps/intervalian/guides/index.html" 2>/dev/null || true)
if printf '%s' "$GUIDE_INDEX_HTML" | /usr/bin/grep -qF 'Intervalian の開発元である H Labs Works が書いています'; then ok; else fail "やり方ページの一覧: 開発元が書いたことの明記が無い"; fi
gi_body="${GUIDE_INDEX_HTML#*post-content}"
gi_head="${gi_body%%<h2*}"
if [ "$gi_body" != "$GUIDE_INDEX_HTML" ] && [ "$gi_head" != "$gi_body" ] && printf '%s' "$gi_head" | /usr/bin/grep -qF 'Intervalian の開発元である H Labs Works が書いています'; then ok; else fail "やり方ページの一覧: 開発元の明記が本文の冒頭(最初の見出しより前)に無い"; fi
# 一覧に載せる slug は content/apps/intervalian-guide-*.md の url: から作る。固定の 4 本を並べると、
# 5 本目のやり方ページを足して一覧に足し忘れたときに検出できない。空振り防止に件数の下限も見る。
GUIDE_SLUGS=$(sed -n 's#^url: /apps/intervalian/guides/\([^/][^/]*\)/.*#\1#p' content/apps/intervalian-guide-*.md)
GUIDE_SLUG_COUNT=$(printf '%s\n' "$GUIDE_SLUGS" | /usr/bin/grep -c .)
if [ "$GUIDE_SLUG_COUNT" -ge 4 ]; then ok; else fail "やり方ページの一覧: content/apps/intervalian-guide-*.md から slug を $GUIDE_SLUG_COUNT 件しか取れなかった(4 件以上のはず)"; fi
for g in $GUIDE_SLUGS; do
  if printf '%s' "$GUIDE_INDEX_HTML" | /usr/bin/grep -qE "href=\"?/apps/intervalian/guides/$g/\"?[ >]"; then ok; else fail "やり方ページの一覧: /apps/intervalian/guides/$g/ へのリンクが無い"; fi
done
# 検索流入のためのページなので sitemap に入っていること(sitemap.disable で消えていないこと)。
if printf '%s' "$SITEMAP" | /usr/bin/grep -qF '<loc>https://hlabsworks.com/apps/intervalian/guides/</loc>'; then ok; else fail "やり方ページの一覧: sitemap.xml に https://hlabsworks.com/apps/intervalian/guides/ が無い"; fi
if printf '%s' "$GUIDE_INDEX_HTML" | /usr/bin/grep -qF 'https://apps.apple.com/jp/app/id6795600024'; then ok; else fail "やり方ページの一覧: App Store へのリンクが無い"; fi
if play_tagged "$GUIDE_INDEX_HTML" intervalian_guides; then ok; else fail "やり方ページの一覧: Google Play へのリンクが無いか、utm_campaign=intervalian_guides の印が無い"; fi
if printf '%s' "$GUIDE_INDEX_HTML" | /usr/bin/grep -qE 'href="?/apps/intervalian/"?[ >]'; then ok; else fail "やり方ページの一覧: アプリページ(/apps/intervalian/)へのリンクが無い"; fi
if printf '%s' "$GUIDE_APP_HTML" | /usr/bin/grep -qE 'href="?/apps/intervalian/guides/"?[ >]'; then ok; else fail "やり方ページの一覧: アプリページから /apps/intervalian/guides/ へのリンクが無い"; fi
# やり方ページは appEntry を持たないので、アプリ一覧(事業トップ・/apps/)にアプリとして並ばず、
# tags を持たないので事業トップのRSSにも入らない。
if printf '%s' "$GUIDE_APPS_LIST_HTML" | /usr/bin/grep -qF '/apps/intervalian/guides/'; then fail "やり方ページ: /apps/ 一覧にやり方ページが混入している"; else ok; fi
if printf '%s' "$GUIDE_HOME_HTML" | /usr/bin/grep -qF '/apps/intervalian/guides/'; then fail "やり方ページ: 事業トップにやり方ページが混入している"; else ok; fi
if printf '%s' "$GUIDE_HOME_RSS" | /usr/bin/grep -qF '/apps/intervalian/guides/'; then fail "やり方ページ: 事業トップのRSSにやり方ページが混入している"; else ok; fi
# /apps/ のRSS(/apps/ ページの <link rel=alternate> から案内される)にも入れない(hiddenInRss: true)。
# 空振り防止に、同じRSSにアプリ本体(/apps/intervalian/)が入っていることも確かめる。
GUIDE_APPS_RSS=$(cat "$DEST/apps/index.xml" 2>/dev/null || true)
if printf '%s' "$GUIDE_APPS_RSS" | /usr/bin/grep -qF '/apps/intervalian/</link>'; then ok; else fail "やり方ページ: /apps/ のRSSにアプリ本体(/apps/intervalian/)が無い(検査が空振りしている疑い)"; fi
if printf '%s' "$GUIDE_APPS_RSS" | /usr/bin/grep -qF '/apps/intervalian/guides/'; then fail "やり方ページ: /apps/ のRSSにやり方ページが混入している"; else ok; fi

echo "# アプリ(Intervalian)の公開メニューのページと QR の着地ページ: 件数・開発元の明記・ストアのリンク・内部リンク・検索の除外"
# content/apps/intervalian-menus.md と intervalian-menu-*.md は scripts/intervalian-catalog の写しから
# 生成する(docs/site-structure-runbook.md §4)。content/apps/intervalian-import.md は手書き。
python3 - "$DEST" "$SITE/scripts/intervalian-catalog/snapshot/index.json" $GUIDE_SLUGS <<'PYEOF' > "$T/menupages.out" 2>"$T/menupages.err"
import json
import pathlib
import re
import sys

dest = pathlib.Path(sys.argv[1])
index = json.loads(pathlib.Path(sys.argv[2]).read_text(encoding="utf-8"))
japanese = [entry for entry in index["entries"] if entry.get("language") == "ja"]
menu_ids = {entry["id"] for entry in japanese if entry["type"] == "menu"}
# ルーティンの部品のメニュー(menuEntryIds にあり、id がルーティンの id + "-" で始まる)はページにしない。
parts = {
    member for entry in japanese if entry["type"] == "routine" for member in entry.get("menuEntryIds", [])
    if member in menu_ids and member.startswith(entry["id"] + "-")
}
ids = sorted(entry["id"] for entry in japanese if entry["id"] not in parts)
app = dest / "apps/intervalian"
problems = []

DISCLOSURE = "Intervalian の開発元である H Labs Works が書いています"
APP_STORE = "https://apps.apple.com/jp/app/id6795600024"
REFERRER = "referrer=utm_source%3Dhlabsworks.com%26utm_medium%3Dreferral%26utm_campaign%3D"
# --minify後は属性値の引用符が省略されうる(href=/apps/...)ため両対応する。
MENU_HREF = re.compile(r'href=["\']?/apps/intervalian/menus/([a-z0-9-]+)/["\']?[ >]')
LIST_HREF = re.compile(r'href=["\']?/apps/intervalian/menus/["\']?[ >]')
# 表の囲み(assets/css/extended/apps.css)の中は、Markdown のまま文字として出ず <table> になる。
WRAPPER = re.compile(r'<div class=["\']?app-(?:timing|steps|table)["\']?>')
WRAPPED_TABLE = re.compile(WRAPPER.pattern + r'\s*<table[ >].*?</table>\s*</div>', re.S)
# ブラウザーで使うタイマーの手順のデータ。本文にある <script> は、この形の JSON だけ。
TIMER_DATA = re.compile(r'<script type=["\']?application/json["\']? data-itimer-data(?:="")?>(.*?)</script>', re.S)
TIMER_HREF = re.compile(r'href=["\']?/apps/intervalian/timer/["\']?[ >]')
TIMER_JS = re.compile(r'<script defer[^>]* src=["\']?/js/intervalian-timer\.bundle\.(?:min\.)?[0-9a-f]{64}\.js')
TIMER_CSS = re.compile(r'<link rel=["\']?stylesheet["\']? href=["\']?/css/intervalian-timer\.(?:min\.)?[0-9a-f]{64}\.css')


def check_page(path, campaign):
    html = path.read_text(encoding="utf-8")
    rel = path.relative_to(dest)
    body = html.split("post-content", 1)[-1].split("</article>", 1)[0]
    head_of_body = body.split("<h2", 1)[0]
    if DISCLOSURE not in head_of_body or head_of_body == body:
        problems.append(f"{rel}: 開発元の明記が本文の冒頭(最初の見出しより前)に無い")
    if APP_STORE not in body:
        problems.append(f"{rel}: App Store へのリンクが無い")
    if not re.search(r'play\.google\.com/store/apps/details\?id=com\.hlabsworks\.intervalian&(amp;)?'
                     + re.escape(REFERRER + campaign) + r'["\' >]', body):
        problems.append(f"{rel}: Google Play へのリンク(utm_campaign={campaign})が無い")
    if "<script" in TIMER_DATA.sub("", body):
        problems.append(f"{rel}: 本文に <script がある")
    return body


def check_timer(body, rel, expected):
    payloads = TIMER_DATA.findall(body)
    if len(payloads) != expected:
        problems.append(f"{rel}: タイマーの部品の数が {expected} でない")
    for payload in payloads:
        try:
            json.loads(payload)
        except ValueError:
            problems.append(f"{rel}: タイマーの手順のデータが JSON として読めない")
        if "<" in payload:
            problems.append(f"{rel}: タイマーの手順のデータに生の < がある")


if not ids:
    problems.append("写しの index.json に日本語の項目が無い")
built = sorted(path.parent.name for path in app.glob("menus/*/index.html"))
if built != ids:
    problems.append(f"メニューのページが index の日本語の項目(部品を除く)と一致しない(index {len(ids)} 件、出力 {len(built)} 件)")

list_body = check_page(app / "menus/index.html", "intervalian_menus")
check_timer(list_body, "menus", 0)
listed = set(MENU_HREF.findall(list_body))
if listed != set(ids):
    problems.append(f"一覧ページのリンクが項目と一致しない(不足 {sorted(set(ids) - listed)[:3]}、余分 {sorted(listed - set(ids))[:3]})")
for item_id in built:
    body = check_page(app / f"menus/{item_id}/index.html", "intervalian_menus")
    check_timer(body, f"menus/{item_id}", 1)
    if not LIST_HREF.search(body):
        problems.append(f"menus/{item_id}: 一覧ページへのリンクが無い")
    wrappers = len(WRAPPER.findall(body))
    if not wrappers or not wrappers == len(WRAPPED_TABLE.findall(body)) == len(re.findall(r"<table[ >]", body)):
        problems.append(f"menus/{item_id}: 表が app-timing / app-steps の囲みの中の <table> になっていない")

# 手書きのやり方ページの表も、同じ囲みで狭い画面に収める(slug は引数の 3 つ目以降)。
for slug in sys.argv[3:]:
    html = (app / f"guides/{slug}/index.html").read_text(encoding="utf-8")
    body = html.split("post-content", 1)[-1].split("</article>", 1)[0]
    check_timer(body, f"guides/{slug}", 1)
    if not len(WRAPPER.findall(body)) == len(WRAPPED_TABLE.findall(body)) == len(re.findall(r"<table[ >]", body)):
        problems.append(f"apps/intervalian/guides/{slug}: 表が app-timing / app-table の囲みの中の <table> になっていない")

timer_body = check_page(app / "timer/index.html", "intervalian_web_timer")
check_timer(timer_body, "timer", 1)
if not len(WRAPPER.findall(timer_body)) == len(WRAPPED_TABLE.findall(timer_body)) == len(re.findall(r"<table[ >]", timer_body)) == 1:
    problems.append("apps/intervalian/timer: 表が app-table の囲みの中の <table> になっていない")
for rel in ("index.html", "menus/index.html", "guides/index.html", "guides/tabata/index.html",
            "guides/hiit-40-20/index.html", "guides/pomodoro/index.html", "guides/interval-walking/index.html"):
    if not TIMER_HREF.search((app / rel).read_text(encoding="utf-8")):
        problems.append(f"apps/intervalian/{rel}: タイマーのページへのリンクが無い")

# 部品のスクリプトと CSS は、部品のあるページ(メニュー・やり方・タイマー)だけで、中身で決まる名前で読み込む。
with_assets = {
    path.relative_to(dest).as_posix()
    for path in dest.rglob("index.html")
    if "intervalian-timer" in path.read_text(encoding="utf-8").split("</head>", 1)[0]
}
expected_assets = (
    {f"apps/intervalian/menus/{item_id}/index.html" for item_id in ids}
    | {f"apps/intervalian/guides/{slug}/index.html" for slug in sys.argv[3:]}
    | {"apps/intervalian/timer/index.html"}
)
if with_assets != expected_assets:
    problems.append(f"タイマーのスクリプトを読み込むページが違う(余分 {sorted(with_assets - expected_assets)[:3]}、"
                    f"不足 {sorted(expected_assets - with_assets)[:3]})")
for rel in sorted(expected_assets):
    head = (dest / rel).read_text(encoding="utf-8").split("</head>", 1)[0]
    if not TIMER_JS.search(head) or not TIMER_CSS.search(head):
        problems.append(f"{rel}: タイマーのスクリプトと CSS が、中身で決まる名前で defer 読み込みになっていない")

# JavaScript が切のときと、部品のスクリプトを読み込めなかったときは、部品と見出しと案内の文を出さない。
HIDDEN = (".itimer", '[id=ブラウザーで使う]', "[data-itimer-lead]")
TITLE_TAG = re.compile(r"<title>(.*?)</title>", re.S)
for rel in sorted(expected_assets):
    html = (dest / rel).read_text(encoding="utf-8")
    head = html.split("</head>", 1)[0]
    tag = re.search(r"<script defer[^>]*intervalian-timer\.bundle[^>]*>", head)
    if not tag or "onerror=" not in tag.group(0) or "itimer-unavailable" not in tag.group(0):
        problems.append(f"{rel}: スクリプトを読み込めなかったときに部品を隠す onerror が無い")
    styles = "".join(re.findall(r"<style>(.*?)</style>", head, re.S)).replace('"', "")
    for selector in HIDDEN:
        if f".itimer-unavailable {selector}" not in styles:
            problems.append(f"{rel}: 読み込みに失敗したとき {selector} を隠さない")
    noscript = "".join(re.findall(r"<noscript>(.*?)</noscript>", head, re.S)).replace('"', "")
    for selector in HIDDEN:
        if selector not in noscript:
            problems.append(f"{rel}: JavaScript が切のとき {selector} を隠さない")
    # 検索向けの本文(articleBody)には、部品の文字(ボタンなど)を入れない。
    bodies = [json.loads(block).get("articleBody", "") for block in
              re.findall(r'<script type=["\']?application/ld\+json["\']?>(.*?)</script>', head, re.S)]
    article = "".join(bodies)
    if not article or "声：オン" in article or "残り全体" in article:
        problems.append(f"{rel}: JSON-LD の本文が無いか、タイマーの部品の文字が入っている")
    if "/guides/" in rel:
        body = html.split("post-content", 1)[-1].split("</article>", 1)[0]
        lead = re.findall(r'<div data-itimer-lead(?:="")?>(.*?)</div>', body, re.S)
        if len(lead) != 1 or "下のタイマー" not in lead[0] or body.count("下のタイマー") != 1:
            problems.append(f"{rel}: 「下のタイマー」の文が data-itimer-lead の囲みに入っていない")
        if "下のタイマー" not in article:
            problems.append(f"{rel}: 案内の文まで検索向けの本文から消えている")

timer_html = (app / "timer/index.html").read_text(encoding="utf-8")
TIMER_TITLE = "インターバルタイマー（ブラウザーで使える・読み上げつき）"
heading = re.search(r"<h1[^>]*>\s*(.*?)\s*</h1>", timer_html, re.S)
if not heading or heading.group(1) != "インターバルタイマー":
    problems.append("apps/intervalian/timer: 大見出しが「インターバルタイマー」でない")
if "ブラウザーで使えて、次の動きを声で知らせます" not in timer_html:
    problems.append("apps/intervalian/timer: 大見出しの下の一言が無い")
title = TITLE_TAG.search(timer_html)
if not title or not title.group(1).startswith(TIMER_TITLE + " | "):
    problems.append("apps/intervalian/timer: 検索に出る題名(<title>)が変わった")
menus_heading = re.search(r"<h1[^>]*>\s*(.*?)\s*</h1>", (app / "menus/tabata-basic/index.html").read_text(encoding="utf-8"), re.S)
menus_title = TITLE_TAG.search((app / "menus/tabata-basic/index.html").read_text(encoding="utf-8"))
if not menus_heading or not menus_title or not menus_title.group(1).startswith(menus_heading.group(1) + " | "):
    problems.append("apps/intervalian/menus/tabata-basic: ほかのページの大見出しが題名と違う")

import_body = check_page(app / "import/index.html", "intervalian_qr")
for wording in ("「メニューを読み込む」", "「QR を読み取る」"):
    if wording not in import_body:
        problems.append(f"着地ページに {wording} の手順が無い")

for rel in ("index.html", "guides/index.html", "guides/tabata/index.html", "guides/hiit-40-20/index.html",
            "guides/pomodoro/index.html", "guides/interval-walking/index.html"):
    if not LIST_HREF.search((app / rel).read_text(encoding="utf-8")):
        problems.append(f"apps/intervalian/{rel}: 公開メニューの一覧へのリンクが無い")

sitemap = (dest / "sitemap.xml").read_text(encoding="utf-8")
for url in ["timer/", "menus/"] + [f"menus/{item_id}/" for item_id in ids]:
    if f"<loc>https://hlabsworks.com/apps/intervalian/{url}</loc>" not in sitemap:
        problems.append(f"sitemap.xml に /apps/intervalian/{url} が無い")
if "/apps/intervalian/import/" in sitemap:
    problems.append("sitemap.xml に QR の着地ページが含まれている")
if "/apps/intervalian/import/" not in (dest / "privacy-policy/index.html").read_text(encoding="utf-8"):
    problems.append("プライバシーポリシーに、タグを設置しないページ(/apps/intervalian/import/)の記載が無い")

# appEntry を持たないのでアプリとして並ばず、hiddenInRss: true なので RSS にも入らない。
for rel in ("index.html", "apps/index.html", "index.xml", "apps/index.xml"):
    text = (dest / rel).read_text(encoding="utf-8")
    for url in ("/apps/intervalian/menus/", "/apps/intervalian/import/", "/apps/intervalian/timer/"):
        if url in text:
            problems.append(f"{rel} に {url} が混入している")

for problem in problems:
    print(f"FAIL:{problem}")
print(f"SUMMARY:{len(ids)}:{len(problems)}")
PYEOF
MENUPAGES_RC=$?
if [ "$MENUPAGES_RC" = 0 ]; then ok; else fail "公開メニューのページ: 検査のPythonが異常終了した(rc=$MENUPAGES_RC): $(cat "$T/menupages.err")"; fi
SAW_MENUPAGES_SUMMARY=0
while IFS= read -r line; do
  case "$line" in
    FAIL:*) fail "公開メニューのページ: ${line#FAIL:}" ;;
    SUMMARY:*)
      SAW_MENUPAGES_SUMMARY=1
      rest="${line#SUMMARY:}"
      menu_ids_n="${rest%%:*}"; menu_bad_n="${rest#*:}"
      echo "  公開メニューの検査対象: ${menu_ids_n} 件、不備: ${menu_bad_n} 件"
      if [ "$menu_bad_n" = "0" ]; then ok; fi
      ;;
  esac
done < "$T/menupages.out"
if [ "$SAW_MENUPAGES_SUMMARY" = 1 ]; then ok; else fail "公開メニューのページ: 検査のSUMMARY行が出力されなかった"; fi

echo "# 構造化データ(JSON-LD)と説明の meta: 日付の無いページに 0001 年の日付を出さない。公開メニューのページの説明に Markdown のバックスラッシュや実体参照の文字を残さない"
# テーマの JSON-LD は日付が無くても datePublished / dateModified を出し、本文から作る説明の &amp; などを
# 戻さない(layouts/_partials/templates/schema_json.html の上書きで直している)。
python3 - "$DEST" <<'PYEOF' > "$T/ldjson.out" 2>"$T/ldjson.err"
import json
import pathlib
import re
import sys
from html.parser import HTMLParser

dest = pathlib.Path(sys.argv[1])
ENTITY = re.compile(r"&(?:[a-zA-Z][a-zA-Z0-9]*|#\d+|#x[0-9a-fA-F]+);")


class Meta(HTMLParser):
    """説明の meta と、JSON-LD のブロックを取り出す。"""

    def __init__(self):
        super().__init__()
        self.metas, self.blocks, self.script = {}, [], None

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "meta" and (a.get("name") or a.get("property")) in ("description", "og:description"):
            self.metas[a.get("name") or a.get("property")] = a.get("content") or ""
        elif tag == "script" and a.get("type") == "application/ld+json":
            self.script = ""

    def handle_data(self, data):
        if self.script is not None:
            self.script += data

    def handle_endtag(self, tag):
        if tag == "script" and self.script is not None:
            self.blocks.append(self.script)
            self.script = None


def texts(value, key=""):
    if isinstance(value, dict):
        for k, v in value.items():
            yield from texts(v, k)
    elif isinstance(value, list):
        for v in value:
            yield from texts(v, key)
    elif isinstance(value, str):
        yield key, value


problems, menu_pages = [], 0
for path in sorted(dest.rglob("*.html")):
    rel = path.relative_to(dest).as_posix()
    is_menu = rel.startswith("apps/intervalian/menus/")
    page = Meta()
    page.feed(path.read_text(encoding="utf-8"))
    values = []
    for block in page.blocks:
        try:
            values.extend(texts(json.loads(block)))
        except ValueError:
            problems.append(f"{rel}: JSON-LD が壊れている")
    for key, text in values:
        if key in ("datePublished", "dateModified") and text.startswith("0001-"):
            problems.append(f"{rel}: JSON-LD の {key} が {text[:10]}")
    if not is_menu:
        continue
    menu_pages += 1
    if not page.blocks:
        problems.append(f"{rel}: JSON-LD が無い")
    for name in ("description", "og:description"):
        if "\\" in page.metas.get(name, "\\"):
            problems.append(f"{rel}: {name} の meta が無いか、バックスラッシュがある")
    for key, text in values:
        if "\\" in text:
            problems.append(f"{rel}: JSON-LD の {key} にバックスラッシュがある")
        if key == "description" and ENTITY.search(text):
            problems.append(f"{rel}: JSON-LD の説明に {ENTITY.search(text).group(0)} の文字が残っている")

# 日付のある記事の日付は出たままであること(条件の書き間違いで全ページから消えないように)。
post = Meta()
post.feed((dest / "labs/solar/2026/cloudy-september-portable-batteries/index.html").read_text(encoding="utf-8"))
dated = dict(pair for block in post.blocks for pair in texts(json.loads(block)) if pair[0].startswith("date"))
for key in ("datePublished", "dateModified"):
    if not dated.get(key, "").startswith("2026-"):
        problems.append(f"日付のある記事の JSON-LD に {key} が無い: {dated.get(key)!r}")

if not menu_pages:
    problems.append("公開メニューのページが無い")
for problem in problems[:20]:
    print(f"FAIL:{problem}")
print(f"SUMMARY:{menu_pages}:{len(problems)}")
PYEOF
LDJSON_RC=$?
if [ "$LDJSON_RC" = 0 ]; then ok; else fail "構造化データ: 検査のPythonが異常終了した(rc=$LDJSON_RC): $(cat "$T/ldjson.err")"; fi
SAW_LDJSON_SUMMARY=0
while IFS= read -r line; do
  case "$line" in
    FAIL:*) fail "構造化データ: ${line#FAIL:}" ;;
    SUMMARY:*)
      SAW_LDJSON_SUMMARY=1
      rest="${line#SUMMARY:}"
      echo "  構造化データの検査対象のメニューのページ: ${rest%%:*} 件、不備: ${rest#*:} 件"
      if [ "${rest#*:}" = "0" ]; then ok; fi
      ;;
  esac
done < "$T/ldjson.out"
if [ "$SAW_LDJSON_SUMMARY" = 1 ]; then ok; else fail "構造化データ: 検査のSUMMARY行が出力されなかった"; fi

echo "# 前後リンク: 記事の前後リンク(paginav)が同一テーマ内に閉じ、記事以外のページ(Labsについて等)や他テーマを含まないこと"
# PaperMod既定の前後リンクは.Type(ルートセクション名)だけで絞るため、
# テーマ別パス化後は content/labs/ 配下の全ページ(Labsについて等の非記事ページ・他テーマの記事)が
# 同じ.Typeとして混ざる。layouts/_partials/post_nav_links.html のオーバーライドで
# .CurrentSection配下かつtagsを持つページだけに絞ったことを、2テーマ構成のフィクスチャで確認する。
ARTICLE_MULTI=$(cat "$DEST_MULTI/labs/solar/2026/cloudy-september-portable-batteries/index.html" 2>/dev/null || true)
if printf '%s' "$ARTICLE_MULTI" | /usr/bin/grep -qE 'class="?paginav"?'; then
  if printf '%s' "$ARTICLE_MULTI" | /usr/bin/grep -qF "/labs/about/"; then
    fail "前後リンク: 記事(cloudy-september-portable-batteries)の前後リンクに記事以外のページ(/labs/about/)が混ざっている"
  else
    ok
  fi
  if printf '%s' "$ARTICLE_MULTI" | /usr/bin/grep -qF "/labs/fixture-theme/"; then
    fail "前後リンク: 記事(cloudy-september-portable-batteries)の前後リンクに他テーマ(フィクスチャテーマ)が混ざっている"
  else
    ok
  fi
else
  fail "前後リンク: 記事(cloudy-september-portable-batteries)にpaginavが出力されていない(前後リンク検査ができない)"
fi

echo "# RSS: RSSに記事以外のページが混入しないこと。/labs/index.xmlは全テーマの記事、/labs/solar/index.xmlはそのテーマの記事(月次レポート含む)だけが入ること"
LABS_RSS_MULTI=$(cat "$DEST_MULTI/labs/index.xml" 2>/dev/null || true)
if printf '%s' "$LABS_RSS_MULTI" | /usr/bin/grep -qF "<link>https://hlabsworks.com/labs/solar/2026/cloudy-september-portable-batteries/</link>"; then ok; else fail "RSS: /labs/index.xml に太陽光テーマの記事が無い"; fi
if printf '%s' "$LABS_RSS_MULTI" | /usr/bin/grep -qF "<link>https://hlabsworks.com/labs/fixture-theme/2026/fixture-article/</link>"; then ok; else fail "RSS: /labs/index.xml にフィクスチャテーマの記事が無い(全テーマの記事が入っていない)"; fi
if printf '%s' "$LABS_RSS_MULTI" | /usr/bin/grep -qF "/labs/about/"; then fail "RSS: /labs/index.xml に記事以外のページ(/labs/about/)が混入している"; else ok; fi

SOLAR_RSS_MULTI=$(cat "$DEST_MULTI/labs/solar/index.xml" 2>/dev/null || true)
if printf '%s' "$SOLAR_RSS_MULTI" | /usr/bin/grep -qF "/labs/solar/solar-charge-controller/"; then
  fail "RSS: /labs/solar/index.xml に記事以外のページ(SolarChargeControllerとは)が混入している"
else
  ok
fi
if printf '%s' "$SOLAR_RSS_MULTI" | /usr/bin/grep -qF "/labs/fixture-theme/"; then
  fail "RSS: /labs/solar/index.xml に他テーマ(フィクスチャテーマ)の記事が混入している"
else
  ok
fi

echo "# 個人情報の混入防止(GitHubリンク): 出力にgithub.com/hlabsworksへのリンクが無いこと"
# 事業サイトからリポジトリのコミット履歴(過去の作成者情報)に到達できる経路を無くすため、
# content/・layouts/にgithub.com/hlabsworksへのリンクを置かない(content/contact.md参照)。
GITHUB_LINK_HITS=$(find "$DEST" \( -name '*.html' -o -name '*.xml' \) -exec /usr/bin/grep -lF "github.com/hlabsworks" {} + 2>/dev/null)
if [ -z "$GITHUB_LINK_HITS" ]; then ok; else fail "個人情報の混入防止(GitHubリンク): github.com/hlabsworksへのリンクを含むページがある: $GITHUB_LINK_HITS"; fi

echo "# 公開カタログの文字列は信頼しない入力: 悪意のある文字列のメニューを生成して hugo でビルドし、タグ・ショートコード・リンクにならないこと"
# unittest は生成した Markdown までしか見られないため、実際の Hugo(CI は 0.148.2)の出力で確かめる。
# このコピー($SITE)にページを足すので、ほかの検査より後(最後)に置く。
python3 - "$T/evil-snapshot" <<'PYEOF'
import json
import pathlib
import sys

root = pathlib.Path(sys.argv[1])
(root / "entries").mkdir(parents=True)
evil = ('a|b "c" \'d\' x" onmouseover="alert(2) y\' onfocus=\'alert(3) </script><script>alert(1)</script> '
        '{{< figure src="x.png" >}} {{% x %}} <img src=x> [x](javascript:alert(1)) https://evil.invalid '
        '\\ `code`\n\n## injected')
menu = {
    "name": evil, "sets": 1, "prepareSeconds": 0, "restBetweenSetsSeconds": 0, "cooldownSeconds": 0,
    "description": evil, "caution": {"ja": evil},
    "segments": [{"orderIndex": 0, "name": evil, "durationSeconds": 60, "type": 1, "description": evil}],
}
entry = {
    "id": "zz-evil", "type": "menu", "title": {"ja": evil}, "description": {"ja": evil}, "tags": [evil],
    "estimatedSeconds": 60, "language": "ja", "entryPath": "entries/zz-evil.json",
}
(root / "index.json").write_text(json.dumps({"entries": [entry]}), encoding="utf-8")
(root / "entries/zz-evil.json").write_text(json.dumps({"menu": menu}), encoding="utf-8")
PYEOF
# 合成カタログには、やり方ページとメニューの対応表(GUIDE_MENUS)の id が無いので、表を空にして生成する。
if python3 - "$SITE/scripts/intervalian-catalog" "$T/evil-snapshot" "$T/evil-out" >"$T/evil-build.log" 2>&1 <<'PYEOF'
import sys

sys.path.insert(0, sys.argv[1])
import build_menu_pages

build_menu_pages.GUIDE_MENUS = {}
sys.exit(build_menu_pages.main(["build", "--snapshot", sys.argv[2], "--out", sys.argv[3]]))
PYEOF
then ok; else fail "悪意のある文字列: 生成に失敗した: $(cat "$T/evil-build.log")"; fi
cp "$T/evil-out/intervalian-menu-zz-evil.md" "$SITE/content/apps/"
DEST_EVIL="$T/public-evil"
hugo --quiet --minify -e production --config "hugo.toml,$OVERRIDE" --destination "$DEST_EVIL" >/dev/null 2>"$T/hugo-evil.log"
RC=$?
if [ "$RC" = 0 ]; then ok; else fail "悪意のある文字列: hugo build に失敗した: $(cat "$T/hugo-evil.log")"; fi
python3 - "$DEST_EVIL/apps/intervalian/menus/zz-evil/index.html" <<'PYEOF' > "$T/evil.out" 2>"$T/evil.err"
import json
import pathlib
import sys
from html.parser import HTMLParser


# 属性値の中の "<script>" は文字であってタグではないため、正規表現ではなくパーサで要素を調べる。
# --minify 後は </td> や </tr> が省略されるので、表の列数は開始タグで数える。
class Collector(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.elements, self.scripts, self.tables, self.headings, self.text = [], [], [], [], []
        self.script = self.heading = None

    def handle_starttag(self, tag, attrs):
        self.elements.append((tag, dict(attrs)))
        if tag == "script":
            self.script = [dict(attrs).get("type"), "", dict(attrs)]
        elif tag == "h2":
            self.heading = ""
        elif tag == "table":
            self.tables.append([])
        elif tag == "tr":
            self.tables[-1].append(0)
        elif tag in ("td", "th"):
            self.tables[-1][-1] += 1

    def handle_data(self, data):
        if self.script is not None:
            self.script[1] += data
            return
        self.text.append(data)
        if self.heading is not None:
            self.heading += data

    def handle_endtag(self, tag):
        if tag == "script" and self.script is not None:
            self.scripts.append(self.script)
            self.script = None
        elif tag == "h2" and self.heading is not None:
            self.headings.append(self.heading)
            self.heading = None


def parse(markup):
    collector = Collector()
    collector.feed(markup)
    collector.close()
    return collector


html = pathlib.Path(sys.argv[1]).read_text(encoding="utf-8")
page = parse(html)
body = parse(html.split("post-content", 1)[-1].split("</article>", 1)[0])
problems = []
for tag, attrs in page.elements:
    if any(name.startswith("on") and "alert" in (value or "") for name, value in attrs.items()):
        problems.append(f"<{tag}> にイベント属性が差し込まれた")
    href = (attrs.get("href") or "").lower()
    if href.startswith("javascript:") or "evil.invalid" in href:
        problems.append(f"リンクになった: {href}")
    if tag == "img" and attrs.get("src") in ("x", "x.png"):
        problems.append("<img> がタグになった")
def is_timer_data(kind, attrs):
    return kind == "application/json" and "data-itimer-data" in attrs


for kind, data, attrs in page.scripts:
    if kind == "application/ld+json":
        try:
            json.loads(data)
        except ValueError:
            problems.append("JSON-LD が壊れた")
        # 上書きした JSON-LD は説明の実体参照を戻すので、< が JSON の中で逃がされていることを確かめる。
        if "<" in data:
            problems.append("JSON-LD に生の < がある")
    elif is_timer_data(kind, attrs):
        if "<" in data or ">" in data:
            problems.append("タイマーの手順のデータに生の < か > がある")
        try:
            name = json.loads(data)["menus"][0]["segments"][0]["name"]
        except (ValueError, KeyError, IndexError):
            problems.append("タイマーの手順のデータが壊れた")
        else:
            if "</script><script>alert(1)</script>" not in name or '{{< figure src="x.png" >}}' not in name:
                problems.append("タイマーの手順のデータの名前が変わった")
    elif "alert(" in data:
        problems.append("<script> が差し込まれた")
if any(tag == "figure" or (tag == "script" and not is_timer_data(attrs.get("type"), attrs))
       for tag, attrs in body.elements):
    problems.append("本文に script か figure の要素がある")
if sum(is_timer_data(kind, attrs) for kind, _, attrs in body.scripts) != 1:
    problems.append("タイマーの手順のデータが 1 つでない")
if any("injected" in heading for heading in body.headings):
    problems.append("見出しになった")
body_text = "".join(body.text)
for wanted in ("<script>alert(1)</script>", "a|b", '{{< figure src="x.png" >}}'):
    if wanted not in body_text:
        problems.append(f"文字として出ていない: {wanted}")
if not body.tables:
    problems.append("表が無い")
for table in body.tables:
    if len(set(table)) != 1:
        problems.append(f"表の列の数が行ごとに違う: {table}")
for problem in problems:
    print(f"FAIL:{problem}")
print(f"SUMMARY:{len(body.tables)}:{len(problems)}")
PYEOF
EVIL_RC=$?
if [ "$EVIL_RC" = 0 ]; then ok; else fail "悪意のある文字列: 検査のPythonが異常終了した(rc=$EVIL_RC): $(cat "$T/evil.err")"; fi
SAW_EVIL_SUMMARY=0
while IFS= read -r line; do
  case "$line" in
    FAIL:*) fail "悪意のある文字列: ${line#FAIL:}" ;;
    SUMMARY:*)
      SAW_EVIL_SUMMARY=1
      if [ "${line##*:}" = "0" ]; then ok; fi
      ;;
  esac
done < "$T/evil.out"
if [ "$SAW_EVIL_SUMMARY" = 1 ]; then ok; else fail "悪意のある文字列: 検査のSUMMARY行が出力されなかった"; fi

echo "passed=$PASSES failed=$FAILS"
[ "$FAILS" = 0 ]
