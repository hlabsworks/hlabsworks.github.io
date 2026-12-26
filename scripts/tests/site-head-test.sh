#!/bin/bash
# GA4 / Google AdSense / Cloudflare Web Analytics のタグが、
#   (a) ID未設定（空文字の上書き設定）なら本番ビルドでも一切出力されない
#   (b) ID設定済みなら本番ビルドでのみ出力される
#   (c) ID設定済みでも development ビルドでは出力されない
# ことを確認する回帰テスト。ネットワークアクセスはしない（hugo build の出力を静的に検査するだけ）。
#
# 作業ツリーには一切書き込まない。site-structure-test.shと同じ「一時ディレクトリへコピーしてから
# ビルドする」方式にそろえる。
# 実行: bash scripts/tests/site-head-test.sh
set -u
HERE=$(cd "$(dirname "$0")" && pwd)
REPO_ROOT=$(cd "$HERE/../.." && pwd)
FAILS=0; PASSES=0
ok()   { PASSES=$((PASSES+1)); }
fail() { FAILS=$((FAILS+1)); echo "FAIL: $*"; }

assert_none_present() { # $1=destdir $2=label
  local label="$2"
  local hits
  hits=$(/usr/bin/grep -ril "adsbygoogle\|google-adsense-account\|cloudflareinsights\|gtag(" "$1" 2>/dev/null || true)
  if [ -z "$hits" ]; then ok; else fail "$label: 出力されないはずのタグが見つかった: $hits"; fi
}

assert_all_present() { # $1=file $2=label
  local file="$1" label="$2"
  local content
  content=$(cat "$file" 2>/dev/null || true)
  if printf '%s' "$content" | /usr/bin/grep -qF "adsbygoogle"; then ok; else fail "$label: adsbygoogle が見つからない"; fi
  if printf '%s' "$content" | /usr/bin/grep -qF 'name="google-adsense-account"'; then ok; else fail "$label: google-adsense-account の meta タグが見つからない"; fi
  if printf '%s' "$content" | /usr/bin/grep -qF "cloudflareinsights"; then ok; else fail "$label: cloudflareinsights が見つからない"; fi
  if printf '%s' "$content" | /usr/bin/grep -qF "gtag("; then ok; else fail "$label: gtag( が見つからない"; fi
}

assert_no_ads_but_ga() { # $1=file $2=label
  # 事業トップ・/about/・/apps/・/contact/・/privacy-policy/ 等(noAds:true)は
  # adsOnBusinessPages=falseのときAdSenseを出さないが、GA4は全ページ共通なので出す。
  local file="$1" label="$2"
  local content
  content=$(cat "$file" 2>/dev/null || true)
  if printf '%s' "$content" | /usr/bin/grep -qF "adsbygoogle"; then fail "$label: 広告を出さないページなのにadsbygoogleが出力されている"; else ok; fi
  # サイト所有権確認用の meta タグは広告の有無に関わらず全ページに出す（extend_head.html 参照）。
  if printf '%s' "$content" | /usr/bin/grep -qF 'name="google-adsense-account"'; then ok; else fail "$label: 広告を出さないページでも google-adsense-account の meta タグは出るはず"; fi
  if printf '%s' "$content" | /usr/bin/grep -qF "gtag("; then ok; else fail "$label: gtag( が見つからない"; fi
}

T=$(mktemp -d)
trap 'rm -rf "$T"' EXIT

# site-structure-test.shと同じ除外方式のコピーでビルドする。
SITE="$T/site"
mkdir -p "$SITE"
rsync -a \
  --exclude '.git' --exclude 'public' --exclude 'resources' \
  --exclude '.hugo_build.lock' --exclude '__pycache__' --exclude '*.pyc' \
  --exclude '.DS_Store' --exclude '*.swp' --exclude '.claude' \
  --exclude 'content/labs/solar/monthly-report' \
  "$REPO_ROOT/" "$SITE/"
mkdir -p "$SITE/content/labs/solar/monthly-report"

cd "$SITE" || exit 1

OVERRIDE="$T/override.toml"
cat > "$OVERRIDE" <<'EOF'
[services.googleAnalytics]
  ID = "G-TEST"

[params.adsense]
  client = "ca-pub-0000000000000000"

[params.cloudflareAnalytics]
  token = "test-token"
EOF

echo "# 1. 既定設定(ID未設定) + 本番ビルド: 3タグとも出力されない"
DEST1="$T/default-production"
BLANK="$T/blank.toml"
cat > "$BLANK" <<'EOF'
[services]
  [services.googleAnalytics]
  ID = ""
[params]
  [params.adsense]
  client = ""
  [params.cloudflareAnalytics]
  token = ""
EOF
hugo --quiet -e production --config "hugo.toml,$BLANK" --destination "$DEST1" >/dev/null 2>"$T/hugo1.log"
RC=$?
if [ "$RC" = 0 ]; then ok; else fail "1 hugo build failed: $(cat "$T/hugo1.log")"; fi
assert_none_present "$DEST1" "1"

echo "# 2. override設定(ID設定済み) + 本番ビルド + 既定のadsOnBusinessPages(true): 全ページで3タグとも出力される"
# AdSense審査対応でadsOnBusinessPagesの既定値をtrueにしているため、
# hugo.tomlを上書きしない既定状態では事業ページ(noAds:true)にも広告が出る。
DEST2="$T/override-production"
hugo --quiet -e production --config "hugo.toml,$OVERRIDE" --destination "$DEST2" >/dev/null 2>"$T/hugo2.log"
RC=$?
if [ "$RC" = 0 ]; then ok; else fail "2 hugo build failed: $(cat "$T/hugo2.log")"; fi
assert_all_present "$DEST2/labs/solar/index.html" "2-labs"
assert_all_present "$DEST2/labs/solar/2026/cloudy-september-portable-batteries/index.html" "2-labs-post"
assert_all_present "$DEST2/labs/tags/index.html" "2-labs-tags"
for rel in index.html about/index.html apps/index.html contact/index.html privacy-policy/index.html; do
  assert_all_present "$DEST2/$rel" "2-${rel}(adsOnBusinessPages既定true)"
done

echo "# 2b. override設定 + adsOnBusinessPages=false: 事業ページはAdSenseを出さないがGA4は出す。Labs配下は変わらず出る"
# noAdsの検査対象は/apps/だけでなく事業ページ全部(index.html, about.md, contact.md,
# privacy-policy.md)に適用し、about.mdのnoAds相当を外す変異でも検出できるようにする。
# Labs側に広告が出ることのassertも追加する。
ADS_OFF_BUSINESS_OVERRIDE="$T/ads-off-business.toml"
cat > "$ADS_OFF_BUSINESS_OVERRIDE" <<'EOF'
[params.business]
  adsOnBusinessPages = false
EOF
DEST2B="$T/override-production-ads-off-business"
hugo --quiet -e production --config "hugo.toml,$OVERRIDE,$ADS_OFF_BUSINESS_OVERRIDE" --destination "$DEST2B" >/dev/null 2>"$T/hugo2b.log"
RC=$?
if [ "$RC" = 0 ]; then ok; else fail "2b hugo build failed: $(cat "$T/hugo2b.log")"; fi
for rel in index.html about/index.html apps/index.html contact/index.html privacy-policy/index.html; do
  assert_no_ads_but_ga "$DEST2B/$rel" "2b-${rel}"
done
assert_all_present "$DEST2B/labs/solar/index.html" "2b-labs(adsOnBusinessPagesの影響を受けない)"

echo "# 2c. noThirdPartyTags のページ(QR の着地ページ): ID 設定済み + 本番ビルドでも解析・広告のスクリプトを出さない"
# URL の # より後ろに利用者のメニューが入るため、表示中の URL を読める外部スクリプトを置かない
# (docs/ads-analytics-runbook.md §3-6)。所有権確認の meta タグは何も送らないので出したままでよい。
IMPORT_PAGE="$DEST2/apps/intervalian/import/index.html"
if [ -s "$IMPORT_PAGE" ]; then ok; else fail "2c: 着地ページが生成されていない"; fi
for tag in adsbygoogle cloudflareinsights 'gtag(' googletagmanager; do
  if /usr/bin/grep -qF "$tag" "$IMPORT_PAGE" 2>/dev/null; then fail "2c: 着地ページに ${tag} が出力されている"; else ok; fi
done
EXTERNAL_SCRIPTS=$(/usr/bin/grep -oE '<script[^>]*[ ]src=["'\'']?(https?:)?//[^ >"'\'']+' "$IMPORT_PAGE" 2>/dev/null || true)
if [ -z "$EXTERNAL_SCRIPTS" ]; then ok; else fail "2c: 着地ページが外部のスクリプトを読み込んでいる: $EXTERNAL_SCRIPTS"; fi
if /usr/bin/grep -qF 'name="google-adsense-account"' "$IMPORT_PAGE" 2>/dev/null; then ok; else fail "2c: 着地ページに google-adsense-account の meta タグが無い"; fi
# 配信側(Cloudflare の自動挿入など)でスクリプトが足されても動かないように、着地ページは
# Content-Security-Policy の meta でブラウザーにも止めさせる。meta は後ろの要素にだけ効くので、
# head の最初の script より前に置く。ページ自体も src 付きの script を読まない(読むと CSP で止まる)。
cat > "$T/csp_check.py" <<'PY'
import sys
from html.parser import HTMLParser


class Page(HTMLParser):
    def __init__(self):
        super().__init__()
        self.in_head = False
        self.csp = []       # (content, head の中か)
        self.order = []     # "csp" と "script" が出た順
        self.script_srcs = []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "head":
            self.in_head = True
        elif tag == "meta" and (a.get("http-equiv") or "").lower() == "content-security-policy":
            self.csp.append((a.get("content"), self.in_head))
            self.order.append("csp")
        elif tag == "script":
            self.order.append("script")
            if a.get("src") is not None:
                self.script_srcs.append(a.get("src"))

    def handle_endtag(self, tag):
        if tag == "head":
            self.in_head = False


page = Page()
with open(sys.argv[1], encoding="utf-8") as f:
    page.feed(f.read())
problems = []
if [c for c, _ in page.csp] != [sys.argv[2]]:
    problems.append("CSP の meta が 1 つで期待の内容になっていない: %r" % page.csp)
elif not page.csp[0][1]:
    problems.append("CSP の meta が head の中に無い")
elif "script" in page.order and page.order.index("csp") > page.order.index("script"):
    problems.append("CSP の meta が最初の script より後にある")
if page.script_srcs:
    problems.append("src 付きの script がある: %r" % page.script_srcs)
print("; ".join(problems))
PY
CSP_PROBLEMS=$(python3 "$T/csp_check.py" "$IMPORT_PAGE" "script-src 'unsafe-inline'; connect-src 'none'" 2>&1)
CSP_RC=$?
if [ "$CSP_RC" = 0 ] && [ -z "$CSP_PROBLEMS" ]; then ok; else fail "2c: 着地ページの CSP (rc=$CSP_RC): $CSP_PROBLEMS"; fi
# 着地ページだけの扱いで、同じ /apps/ 配下のほかのページは今までどおり出ること。
for rel in apps/intervalian/index.html apps/intervalian/menus/index.html; do
  assert_all_present "$DEST2/$rel" "2c-${rel}"
done
# CSP の meta は着地ページだけに出る(プライバシーポリシーの本文は語を含むので、meta の形で探す)。
for rel in index.html apps/intervalian/index.html apps/intervalian/menus/tabata-basic/index.html; do
  if [ -s "$DEST2/$rel" ] && ! /usr/bin/grep -qiE '<meta http-equiv="?content-security-policy' "$DEST2/$rel"; then ok; else fail "2c: $rel が無いか、CSP の meta が出ている"; fi
done
CSP_ELSEWHERE=$(/usr/bin/grep -rliE '<meta http-equiv="?content-security-policy' "$DEST2" 2>/dev/null | /usr/bin/grep -v "^$DEST2/apps/intervalian/import/index.html$" || true)
if [ -z "$CSP_ELSEWHERE" ]; then ok; else fail "2c: 着地ページ以外に CSP の meta がある: $CSP_ELSEWHERE"; fi

echo "# 2d. ブラウザーで使うタイマーの部品があるページ: 広告のタグ(adsbygoogle)を出さない。所有権確認の meta と解析は出す"
# 操作のボタンの近くに自動広告が入ると、誤って押されるため。部品の無いページは今までどおり広告のタグを出す。
for rel in apps/intervalian/timer/index.html apps/intervalian/menus/tabata-basic/index.html apps/intervalian/guides/tabata/index.html; do
  assert_no_ads_but_ga "$DEST2/$rel" "2d-${rel}"
  if /usr/bin/grep -qF "cloudflareinsights" "$DEST2/$rel" 2>/dev/null; then ok; else fail "2d: $rel に cloudflareinsights が無い"; fi
done
# 全ページ: 部品のあるページは広告なし、無いページは広告あり(QR の着地ページと転送用のページは除く)。
# Smart App Banner: /apps/intervalian/ 配下(着地ページを除く)に 1 個だけ、ほかのアプリ・Labs・トップには無い。
cat > "$T/page_tags.py" <<'PY'
import pathlib
import re
import sys

dest = pathlib.Path(sys.argv[1])
refresh = re.compile(r'http-equiv="?refresh')
banner = re.compile(r'<meta name="?apple-itunes-app"? content="app-id=6795600024"\s*/?>')
import_page = "apps/intervalian/import/index.html"
with_timer, targets, wrong_ads, wrong_banner = 0, 0, [], []
for page in sorted(dest.rglob("*.html")):
    html = page.read_text(encoding="utf-8")
    rel = page.relative_to(dest).as_posix()
    if refresh.search(html):
        continue
    if rel != import_page:
        has_timer = "data-itimer-data" in html
        with_timer += has_timer
        if has_timer == ("adsbygoogle" in html):
            wrong_ads.append(rel)
    expected = 1 if rel.startswith("apps/intervalian/") and rel != import_page else 0
    targets += expected
    if html.count("apple-itunes-app") != expected or len(banner.findall(html)) != expected:
        wrong_banner.append(rel)
print(f"ADS {with_timer} {len(wrong_ads)} {','.join(wrong_ads[:3])}")
print(f"BANNER {targets} {len(wrong_banner)} {','.join(wrong_banner[:3])}")
PY
python3 "$T/page_tags.py" "$DEST2" >"$T/page-tags.out" 2>"$T/page-tags.err"
read -r _ TIMER_PAGES ADS_WRONG ADS_EXAMPLES <<<"$(/usr/bin/grep '^ADS ' "$T/page-tags.out")"
if [ "${TIMER_PAGES:-0}" -gt 0 ] && [ "${ADS_WRONG:-1}" = 0 ]; then ok; else fail "2d: 部品のあるページ=${TIMER_PAGES:-?} 件、広告の有無が違うページ=${ADS_WRONG:-?} 件(例 ${ADS_EXAMPLES:-}) $(cat "$T/page-tags.err")"; fi
echo "# 2e. Smart App Banner の meta"
read -r _ BANNER_PAGES BANNER_WRONG BANNER_EXAMPLES <<<"$(/usr/bin/grep '^BANNER ' "$T/page-tags.out")"
if [ "${BANNER_PAGES:-0}" -gt 0 ] && [ "${BANNER_WRONG:-1}" = 0 ]; then ok; else fail "2e: 対象のページ=${BANNER_PAGES:-?} 件、meta の数が違うページ=${BANNER_WRONG:-?} 件(例 ${BANNER_EXAMPLES:-})"; fi
for rel in apps/intervalian/index.html apps/intervalian/menus/index.html apps/intervalian/guides/index.html apps/intervalian/timer/index.html; do
  if /usr/bin/grep -qF 'content="app-id=6795600024"' "$DEST2/$rel" 2>/dev/null; then ok; else fail "2e: $rel に Smart App Banner が無い"; fi
done
for rel in index.html apps/index.html labs/index.html labs/solar/index.html apps/intervalian/import/index.html; do
  if [ -s "$DEST2/$rel" ] && ! /usr/bin/grep -qF 'apple-itunes-app' "$DEST2/$rel"; then ok; else fail "2e: $rel が無いか、Smart App Banner がある"; fi
done

echo "# 3. override設定(ID設定済み) + development ビルド: 3タグとも出力されない"
DEST3="$T/override-development"
hugo --quiet -e development --config "hugo.toml,$OVERRIDE" --destination "$DEST3" >/dev/null 2>"$T/hugo3.log"
RC=$?
if [ "$RC" = 0 ]; then ok; else fail "3 hugo build failed: $(cat "$T/hugo3.log")"; fi
assert_none_present "$DEST3" "3"

echo "# 4. ファビコン: head が参照する 5 ファイル(PaperMod の既定パス)がビルド出力に実在する"
# PaperMod の head.html は site.Params.assets.* 未設定時に favicon.ico などの既定パスを
# 無条件で出力するため、static/ に無いとブラウザが 404 を取りに行く。
for f in favicon.ico favicon-16x16.png favicon-32x32.png apple-touch-icon.png safari-pinned-tab.svg; do
  if [ -s "$DEST1/$f" ]; then ok; else fail "4: $f がビルド出力に無い"; fi
  if /usr/bin/grep -qF "/$f" "$DEST1/index.html"; then ok; else fail "4: index.html の head に /$f の参照が無い"; fi
done

echo "# 5. robots メタ: タグ一覧・タグ個別ページは本番ビルドで noindex, follow、記事・事業ページは index, follow"
# 本文がほぼ空のタグページを検索対象から外す。ただしサイト内ナビゲーション用にページ自体は残し、リンクは
# たどらせる(follow)。テーマの head.html は robotsNoIndex のとき noindex, nofollow を出すため、
# layouts/_partials/head.html の上書きで出し分ける。name= の引用符は minify の有無どちらでも一致させる。
robots_meta() { # $1=file → content 属性の値だけを出力
  /usr/bin/grep -oE '<meta name="?robots"? content="[^"]*"' "$1" 2>/dev/null | /usr/bin/sed -E 's/.*content="([^"]*)"/\1/' | head -n 1
}
ROBOTS_NOINDEX_PAGES='labs/tags/index.html
labs/tags/ポータブル電源/index.html
labs/tags/運用/index.html'
while IFS= read -r rel; do
  [ -z "$rel" ] && continue
  actual=$(robots_meta "$DEST2/$rel")
  if [ "$actual" = "noindex, follow" ]; then ok; else fail "5: $rel の robots メタが noindex, follow でない（実際: ${actual:-なし}）"; fi
done <<< "$ROBOTS_NOINDEX_PAGES"
ROBOTS_INDEX_PAGES='index.html
about/index.html
apps/index.html
apps/intervalian/index.html
apps/intervalian/menus/index.html
contact/index.html
privacy-policy/index.html
labs/index.html
labs/about/index.html
labs/solar/index.html
labs/solar/2026/cloudy-september-portable-batteries/index.html
labs/solar/2026/portable-battery-usable-capacity/index.html
labs/solar/metrics/index.html
labs/solar/solar-charge-controller/index.html'
while IFS= read -r rel; do
  [ -z "$rel" ] && continue
  actual=$(robots_meta "$DEST2/$rel")
  if [ "$actual" = "index, follow" ]; then ok; else fail "5: $rel の robots メタが index, follow でない（実際: ${actual:-なし}）"; fi
done <<< "$ROBOTS_INDEX_PAGES"
# タグページと着地ページ以外に noindex が紛れ込んでいないこと（出力全体を横断検査）。aliases の転送用ページは
# Hugo の版によって内蔵テンプレートが noindex を出すことがあるため対象外にする。Intervalian の
# メニュー QR コードの着地ページ(/apps/intervalian/import/、本文がほぼ無い案内だけ)は意図して
# noindex, follow にしているので対象外にし、値が noindex, follow であることを別に確かめる。
NOINDEX_OUTSIDE_TAGS=$(/usr/bin/grep -rlE '<meta name="?robots"? content="noindex' "$DEST2" 2>/dev/null | /usr/bin/grep -v "^$DEST2/labs/tags/" | /usr/bin/grep -v "^$DEST2/apps/intervalian/import/index.html$" | while IFS= read -r f; do /usr/bin/grep -qE 'http-equiv="?refresh' "$f" || echo "$f"; done || true)
if [ -z "$NOINDEX_OUTSIDE_TAGS" ]; then ok; else fail "5: タグページと着地ページ以外に noindex が出力されている: $NOINDEX_OUTSIDE_TAGS"; fi
IMPORT_ROBOTS=$(robots_meta "$DEST2/apps/intervalian/import/index.html")
if [ "$IMPORT_ROBOTS" = "noindex, follow" ]; then ok; else fail "5: /apps/intervalian/import/ の robots メタが noindex, follow でない（実際: ${IMPORT_ROBOTS:-なし}）"; fi
# development ビルドでは従来どおり全ページ noindex, nofollow（テーマの挙動を変えない）。
actual=$(robots_meta "$DEST3/labs/tags/index.html")
if [ "$actual" = "noindex, nofollow" ]; then ok; else fail "5: development ビルドのタグ一覧の robots メタが noindex, nofollow でない（実際: ${actual:-なし}）"; fi
actual=$(robots_meta "$DEST3/labs/solar/index.html")
if [ "$actual" = "noindex, nofollow" ]; then ok; else fail "5: development ビルドの /labs/solar/ の robots メタが noindex, nofollow でない（実際: ${actual:-なし}）"; fi

echo "passed=$PASSES failed=$FAILS"
[ "$FAILS" = 0 ]
