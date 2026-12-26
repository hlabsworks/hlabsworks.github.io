# アクセス解析（GA4 / Cloudflare Web Analytics）・Google AdSense 導入手順

hlabsworks.com に GA4・Cloudflare Web Analytics・Google AdSense を「ID を設定すれば有効になる」
形で組み込んである（`hugo.toml` の `services.googleAnalytics.ID` /
`params.cloudflareAnalytics.token` / `params.adsense.client`）。いずれも値が空文字の間は
本番ビルドでも一切タグを出力しない。本ドキュメントは各サービスの ID・token を取得したあとの
設定手順のみをまとめる。公開リポジトリのため、実際の測定 ID・token・pub ID はこのファイルには
書かない（取得後に各自 `hugo.toml` に直接記入する。これらは公開 HTML に載る値であり秘匿情報では
ないため、GitHub Actions Secret 化は不要）。

実装箇所:
- GA4: `hugo.toml` の `[services.googleAnalytics]` `ID`（Hugo 内蔵の
  `google_analytics.html` テンプレートが本番ビルドでのみ出力する。テーマの
  `head.html` を上書きした `layouts/_partials/head.html` が `hugo.IsProduction` 判定の内側で呼ぶ）
- Cloudflare Web Analytics / AdSense: `hugo.toml` の `[params.cloudflareAnalytics]` `token` /
  `[params.adsense]` `client`。`layouts/_partials/extend_head.html`（このリポジトリ側の
  上書き partial）が同じ本番判定（`hugo.IsProduction | or (eq site.Params.env "production")`）
  の内側で出力する
- 回帰テスト: `scripts/tests/site-head-test.sh`（ID未設定/設定済み × production/development の
  3パターンを `hugo` の実ビルド出力で検証。CI では `.github/workflows/hugo.yml` の
  「Run blog-metrics unit tests」「Run intervalian-catalog unit tests」の後に実行される）。URL移設(Phase 1、2026-09-27。テーマ別
  パス化R1'、2026-09-28)後は`scripts/tests/site-structure-test.sh`
  （`docs/site-structure-runbook.md` §6）がその直後に続けて実行され、GA4/AdSense/Cloudflare
  のタグ出力とは別に、`/labs/<テーマ>/` 配下への移設・旧URLのリダイレクト・内部リンクの
  整合性を検証する。CIが生成する月次レポートページ（`content/labs/solar/monthly-report/`）も
  フィクスチャ経由で同スクリプト内で生成・検査する。

## 1. GA4（Google アナリティクス）

1. Google アナリティクスでプロパティを新規作成する
2. データストリーム（種類: ウェブ、URL: `https://hlabsworks.com`）を追加し、発行された
   測定 ID（`G-XXXXXXXXXX` 形式）を確認する
3. `hugo.toml` の `[services.googleAnalytics]` `ID` にその測定 ID を設定する
4. main に push し、`.github/workflows/hugo.yml` のビルド・デプロイ完了を待つ
5. 本番 HTML に反映されたことを確認する:
   ```sh
   curl -s https://hlabsworks.com/ | grep gtag
   ```
   `gtag('config', 'G-XXXXXXXXXX')` が出力されていれば反映済み
6. GA4 の「レポート → ユーザー属性」「テクノロジー（ブラウザ・OS）」で、想定読者の
   属性・利用環境を確認できる。初日はデータが少なくグラフが安定しないため、判断は
   数日分のデータが溜まってから行う

## 2. Cloudflare Web Analytics

**現状（2026-09-26 確認）**: hlabsworks.com は Cloudflare のプロキシ経由で配信されており、
Cloudflare ダッシュボードの Web Analytics で既に「Enable, excluding visitor data in the EU」
（ビーコンをエッジで自動挿入、EU からの訪問者は除外）が有効になっている。**このため
`params.cloudflareAnalytics.token` は空のままにする**（token を設定すると自動挿入分と
二重にビーコンが入り、計測が重複する）。以下の手順は、将来プロキシを外す・自動挿入を
「Enable with JS Snippet installation」に切り替える場合にだけ使う。


1. Cloudflare ダッシュボード → 左メニュー「Analytics & Logs」→「Web Analytics」
2. 「サイトを追加」で `hlabsworks.com` を追加する
3. セットアップ方式の選択肢が出るが、コードで管理する方針のため **JS スニペット方式** を選ぶ
   （プロキシ済みサイト向けの「自動セットアップ（HTML への自動挿入）」は使わない。挿入箇所が
   `hugo.toml` の値から追えなくなるため）
4. 発行された JS スニペット中の `token` の値を `hugo.toml` の
   `[params.cloudflareAnalytics]` `token` に設定する
5. main に push し、デプロイ後に本番 HTML に `cloudflareinsights` を含むタグが
   出力されていることを確認する（GA4 の §1-5 と同様に `curl | grep` で確認できる）

## 3. Google AdSense

### 3-1. 申請前の前提

AdSense の審査は独自コンテンツの量・質を見る。2026-09-26 時点で記事は3本＋固定ページのみのため、
今後の記事・月次レポート等の投稿が数本たまり、コンテンツが一定量に育ってから申請することを
推奨する（時期はオーナー判断）。

### 3-2. 申請〜有効化

1. AdSense に申請し、サイト（`https://hlabsworks.com`）を登録する
2. サイト所有権確認: AdSense が提示する確認用 `<script>` タグは、
   `hugo.toml` の `[params.adsense]` `client` に発行された `ca-pub-XXXXXXXXXXXXXXXX` を
   設定すれば、`extend_head.html` が出力する自動広告タグで同じ確認要件を満たせる
   （確認用に別のタグを追加する必要はない）。加えて `extend_head.html` は所有権確認専用の
   `<meta name="google-adsense-account" content="ca-pub-…">` を、`noAds` /
   `adsOnBusinessPages` に関わらず本番ビルドの全ページに出す（2026-12-07 追加。広告タグを
   事業ページで止めた後も、AdSense の「メタタグ」方式で所有権確認が維持される）。
   **前提**: この確認方法はトップページ（`/`）等の事業ページで広告タグが出力されていること
   （§3-3の `adsOnBusinessPages` が `true`）が前提。`false` にしている間は事業ページに
   広告タグが出ないため、サイト所有権確認にトップページを使う場合は事前に `true` であることを
   確認すること（`/labs/` 配下の記事ページでは `adsOnBusinessPages` の値に関わらず常に出力
   されるため、そちらを確認先にしてもよい）
3. `static/ads.txt` を新規作成し、以下の1行を書く（`XXXXXXXXXXXXXXXX` は発行された pub ID に
   置き換える）:
   ```
   google.com, pub-XXXXXXXXXXXXXXXX, DIRECT, f08c47fec0942fa0
   ```
4. main に push し、`https://hlabsworks.com/ads.txt` が公開されていることを確認する
5. 承認されたら AdSense 管理画面の「広告 → 概要」で「自動広告」を ON にする
6. AdSense 管理画面の「プライバシーとメッセージ」で EEA/UK 向けの同意メッセージ
   （Consent Management Platform）を有効化する（EU 圏の利用者に対する同意取得ポリシー対応。
   `client` を設定した時点でタグは出力されるが、同意メッセージの表示自体は AdSense 側の
   この設定に依存する）
7. 審査中・広告非表示の間も `client` を空文字のままにしておけば、他の挙動
   （ページ表示・GA4・Cloudflare Web Analytics）に影響しない

### 3-3. 事業ページへの広告表示について（noAds / adsOnBusinessPages）

事業トップ（`/`）・事業者情報（`/about/`）・お問い合わせ（`/contact/`）・プライバシーポリシー・
`/apps/` 配下は front matter の `noAds: true`（`content/apps/_index.md` は cascade で配下にも
継承）を持つ（`layouts/_partials/extend_head.html`）。ただし `noAds: true` だけを見て
「事業ページには広告が出ない」と早合点しないこと。`hugo.toml` の
`[params.business] adsOnBusinessPages` が `true` の間（**現状の既定値**）は、AdSense の審査・
サイト所有権確認のためにトップページ等のコードが確認される場合があるのを踏まえ、`noAds`
ページでも広告タグを出力する。つまり `noAds: true` は
「`adsOnBusinessPages` が `false` になったときに広告を止める」ためのフラグであり、単独では
広告出力の有無を決めない。

- **現状（2026-12-07確認）**: AdSense 管理画面の「サイト」で hlabsworks.com は登録済み・
  承認状況「要審査」。「サイトの所有権を確認」は完了（方法: AdSense コードスニペット）、
  残りはオーナーが「審査をリクエスト」を押す段階。ads.txt のステータスは「不明」（配信は
  `https://hlabsworks.com/ads.txt` で 200、AdSense 側の取得待ち）。
  `adsOnBusinessPages` の既定値は `true`（審査対応のため事業ページにも広告コードを出す）
- **AdSense 承認後**: `hugo.toml` の `adsOnBusinessPages` を `false` に変更し、main に push する
  （事業ページ（`/`, `/about/`, `/contact/`, `/privacy-policy/`, `/apps/` 配下）には広告を
  出さない運用に戻す。Labs（`/labs/` 配下）は `noAds` を付けていないため、この設定に関わらず
  常に広告が出る）
- 回帰テスト: `scripts/tests/site-head-test.sh` が `adsOnBusinessPages` true/false 両方の
  ケースを検証する
- **例外: ブラウザーで使うタイマーの部品があるページ**（`intervalian-timer` ショートコードを使うページ。
  タイマーのページ・公開メニューのページ・やり方ページ）には、`adsOnBusinessPages` の値に関わらず
  広告タグ（`adsbygoogle.js`）を出さない。操作のボタンの近くに自動広告が入ると誤って押されるため
  （出典: https://support.google.com/adsense/answer/1346295 、2026-12-27 取得）。所有権確認の meta と
  GA4・Cloudflare の計測は、これまでどおり出す。`site-head-test.sh` の 2d が検査する
- `content/privacy-policy.md` の広告配信についての記述は、事業ページでの表示有無を断定しない
  表現にしてある（フラグの値によって内容が事実と食い違わないようにするため）

### 3-4. アプリ広告（AdMob）の app-ads.txt

H Labs Works のアプリ（Intervalian・EcoLoop 等）の AdMob 販売者確認用に `static/app-ads.txt` を置いている
（2026-11-01 設置）。AdMob と AdSense は同じ発行者 ID なので、中身は `static/ads.txt` と同じ1行。

- AdMob のクローラーは、**ストアのデベロッパー情報に登録したウェブサイトのドメイン直下**
  （`https://<ドメイン>/app-ads.txt`）を読む。ストア側のウェブサイト欄は `https://hlabsworks.com/` にする
  （`hlabsworks.github.io` は別ドメインへの 301 になるため、そこを登録すると確認できない可能性がある）
- 発行者 ID を変えるときは `ads.txt` と `app-ads.txt` を同時に直す。
  `scripts/tests/site-structure-test.sh` が両者の行の一致を検証する

### 3-5. 本文の薄いページを検索対象から外す設定（2026-12-18）

2026-12-16 時点の sitemap の公開 URL 39 件のうち 14 件がタグ一覧（`/labs/tags/`）・タグ個別ページ
（`/labs/tags/<tag>/`）で本文がほぼ空（83〜955 文字）、さらに `/labs/solar/2026/hello/` は
「公開予定」を並べただけの開設告知（本文約 440 文字）だった。
記事本文は変えず、これらの薄いページを検索対象から外した:

- **タグページ**: `content/tags/_index.md` の front matter で `robots: "noindex, follow"` と
  `sitemap.disable: true` を設定し、`cascade` で個別タグページにも継承する。
  `layouts/_partials/head.html`（テーマの `head.html` の上書き。差分は robots メタの出し分けと
  §3-6 の分岐だけ）が本番ビルドで `Params.robots` の値をそのまま `<meta name="robots">` に出す
  （テーマ本来の `robotsNoIndex` は `noindex, nofollow` しか出せないため、リンクをたどらせる
  `follow` にできない）。sitemap からの除外は Hugo 内蔵の sitemap テンプレートが
  `.Sitemap.Disable` を見る仕組みをそのまま使う。ページ自体はサイト内ナビゲーション用に
  残す（個別タグページへのリンクは記事ページの tags 欄から張られている）
- **開設告知 `hello`**: `content/labs/solar/2026/hello.md` を `draft: true` にして非公開にした。
  draft のページは `aliases`（`/posts/2026/hello/`）のリダイレクトページも生成されない
- **回帰テスト**: `scripts/tests/site-head-test.sh`（§5: タグページが `noindex, follow`、
  記事・事業ページが `index, follow`、development ビルドは従来どおり全ページ
  `noindex, nofollow`）、`scripts/tests/site-structure-test.sh`（sitemap にタグページ・hello が
  含まれず記事・事業ページは残ること、hello と旧URLが出力に無いこと）、
  `scripts/tests/no-draft-leak-test.sh`（`--buildFuture` でも hello が出ないこと）
- 本番反映後に、`/sitemap.xml` にタグページと hello が無いこと、
  `/labs/tags/` の `<meta name="robots">` が `noindex, follow` であることを curl で確認する

### 3-6. URL に利用者のデータが入るページには解析・広告のタグを出さない（2026-12-24）

`/apps/intervalian/import/`（Intervalian の QR 共有の着地ページ）は、URL の `#` より後ろに
共有されたメニューの中身が入る。`#` より後ろはサーバーには送られないが、ページ上の解析・広告の
スクリプトは表示中の URL を読めて、外部へ送りうる。そのため front matter の
`noThirdPartyTags: true` を付けたページでは、ほかの設定（`noAds` / `adsOnBusinessPages` / ID の
有無）に関わらず GA4（`layouts/_partials/head.html`）・AdSense の広告タグ・Cloudflare の
ビーコン（`layouts/_partials/extend_head.html`）を出さない。何も送らない所有権確認の meta タグ
（`google-adsense-account`）は出したままにする。

さらに `head` の charset の直後に
`<meta http-equiv="Content-Security-Policy" content="script-src 'unsafe-inline'; connect-src 'none'">`
を出し（`layouts/_partials/head.html`）、次をブラウザーに止めさせる。

- 止まる: `src` 付きのスクリプト（同じオリジンのファイルも）の読み込み、eval、動的 import、
  スクリプトが使う通信の機能（fetch、XHR、sendBeacon、WebSocket、EventSource）
- 止まらない: 画像、スタイルシート、フォント、動画、iframe、object、embed の読み込み、フォーム送信、
  ページの移動など（この CSP は `script-src` と `connect-src` しか指定していないので、この 2 つに
  当たらない読み込みと送信は、ここに挙げていないものも止まらない）

このページに `src` 付きのスクリプトや、通信するスクリプトを足しても動かないので、足すときは CSP も
見直す。「止まらない」に挙げた方法で外へ送るコードは、CSP では防げないので、このページに足さない。

- このページの閲覧数は GA4 に入らない。QR からのインストールは、ストアのリンクの
  `utm_campaign=intervalian_qr`（Google Play の referrer）で分かる
- Cloudflare の自動挿入（RUM、§2）はリポジトリからは止められないので、このページは CSP の meta で
  ブラウザー側から止めている。公開後に本番で、このページから外部への通信が無いことを確かめる
  （ブラウザーの開発者ツールのネットワーク欄で見る）
- 2026-12-24 の確認: 日本から取得した `/apps/intervalian/` の HTML には、Cloudflare のビーコン
  （`cloudflareinsights`、`/cdn-cgi/`）は入っていなかった（配信は Cloudflare 経由。応答ヘッダーに
  `server: cloudflare` と `cf-ray` がある）。Cloudflare の設定しだいで入りうる
- プライバシーポリシー（`content/privacy-policy.md`）の「外部送信される利用者情報について」にも、
  この例外を書いている
- 回帰テスト: `scripts/tests/site-head-test.sh` の 2c

## 4. ロールバック

いずれのサービスも、対応する値を空文字に戻して main に push すれば、次のビルドから
タグの出力が停止する（`static/ads.txt` は残るが実害はない。気になる場合は削除する）:

- GA4 停止: `services.googleAnalytics.ID = ""`
- Cloudflare Web Analytics 停止: `params.cloudflareAnalytics.token = ""`
- AdSense 停止: `params.adsense.client = ""`
