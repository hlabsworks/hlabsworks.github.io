---
title: "HIIT のタイマーの設定（運動 40 秒・休憩 20 秒）"
url: /apps/intervalian/guides/hiit-40-20/
summary: "運動 40 秒・休憩 20 秒をくり返す HIIT のメニューを、インターバルタイマー Intervalian で作る手順。同じ運動をくり返す場合と、種目を順に回すサーキットの場合を説明します。"
images: ["/images/apps/intervalian/icon.png"]
hiddenInRss: true
showtoc: false
ShowReadingTime: false
ShowShareButtons: false
---

> このページは、Intervalian の開発元である H Labs Works が書いています。手順の説明には、自社のアプリ Intervalian を使います。

HIIT（高強度インターバルトレーニング）は、強い運動と休憩を交互にくり返すトレーニングの総称です。このページでは、運動 40 秒・休憩 20 秒の配分を例に、インターバルタイマーでの設定のしかたを説明します。

## 時間配分の例

HIIT の時間配分に、決まった 1 つの形はありません。運動 40 秒・休憩 20 秒にすると、1 種目がちょうど 1 分になるので、全体の時間を計算しやすくなります。なお、20 秒・10 秒を 8 回くり返すタバタ式も、HIIT の 1 つです（[タバタ式のページ](/apps/intervalian/guides/tabata/)）。

<div class="app-table">

| 例 | 中身 | 合計 |
|---|---|---|
| 同じ運動をくり返す | 運動 40 秒 × 8 回、間の休憩 20 秒 | 7 分 40 秒 |
| サーキット | 6 種目を 40 秒ずつ、間の休憩 20 秒。これを 3 セット、セットの間に 60 秒休む | 19 分 |

</div>

合計には、最初の準備と最後のクールダウンの時間を含めていません。

## ブラウザーで使う

<div data-itimer-lead>

下のタイマーは、公開メニュー「脂肪燃焼 低衝撃サーキット(21分)」を、そのままブラウザーで実行します。ほかの時間配分は、[インターバルタイマー](/apps/intervalian/timer/)のページで選べます。

</div>

{{< intervalian-timer preset="hiit" />}}

## Intervalian での設定

### 同じ運動をくり返す場合

1. メニューの一覧で「＋」（メニューを作成）をタップします。
2. 「名前」にメニューの名前を入れます。
3. 「ステップを追加」をタップします。ステップ名に運動の名前を入れ、継続時間を 40 秒にします。時間は「−」と「＋」で変えられます。数字をタップすると、分と秒を直接入力できます。
4. 「メニュー設定」の「セット数」を 8、「セット間休憩」を 20 秒にします。
5. 右下のチェックのボタンで保存します。

### 種目を順に回す場合（サーキット）

1. 「ステップを追加」で 1 つ目の種目を作り、継続時間を 40 秒にします。
2. もう一度「ステップを追加」をタップします。前の種目との間に、休憩が自動で入ります（初期設定では 10 秒）。この休憩の継続時間を 20 秒に直し、新しい種目の継続時間を 40 秒にします。
3. 種目の数だけ 2 をくり返します。
4. 「メニュー設定」の「セット数」に回す回数（例：3）、「セット間休憩」にセットの間の休憩（例：60 秒）を入れます。
5. 右下のチェックのボタンで保存します。

実行中は、音声ガイドが次の種目の名前を読み上げます。種目の順番を覚えていなくても、画面を見ずに続けられます。

## 公開メニューを取り込む

メニューの一覧の上部にあるカタログのアイコン（地球と虫めがねの絵）をタップすると、公開メニューを取り込めます。40 秒・20 秒のメニューには「脂肪燃焼 低衝撃サーキット」があります。選んで「取得」をタップします。

このメニューの中身は次のとおりです。

- 「スクワット」「フロントランジ」「マウンテンクライマー(ゆっくり)」「プランクから立ち上がり」「その場足踏み(膝高く)」「ヒップリフト」の 6 種目
- 運動 40 秒、休憩 20 秒
- 3 セット行い、セットの間に 60 秒休む
- 最初に 60 秒の準備、最後に 60 秒のクールダウンが入り、合計は 21 分

「脂肪燃焼 低衝撃サーキット」の時間配分は、[このメニューのページ](/apps/intervalian/menus/fatburn-lowimpact-circuit/) で確かめられます。

ほかの公開メニューの時間配分は、[公開メニューの一覧](/apps/intervalian/menus/) にまとめています。

## 強さの目安に心拍計を使う

Bluetooth の心拍計をつなぐと、実行中の画面に心拍数と心拍ゾーンが色で表示されます。運動のあいだにどこまで上がり、休憩でどこまで下がったかを見ながら、強さを調整できます。対応する心拍計は [Intervalian のページ](/apps/intervalian/) に書いています。

## 気をつけること

- 始める前に、軽い準備運動をします。
- 体調が悪い日は休みます。途中で痛みや強い息苦しさを感じたら、そこでやめます。
- 運動の習慣がない人は、回数や強さを減らして始め、少しずつ増やします。
- 持病がある人、治療中の人は、始める前に医師に相談してください。

運動の量や強さの目安は、厚生労働省の「[健康づくりのための身体活動・運動ガイド 2023](https://www.mhlw.go.jp/stf/seisakunitsuite/bunya/kenkou_iryou/kenkou/undou/index.html)」にまとめられています。

## 出典

- 厚生労働省「身体活動・運動の推進」: <https://www.mhlw.go.jp/stf/seisakunitsuite/bunya/kenkou_iryou/kenkou/undou/index.html>（2026 年 12 月 11 日に確認）

## Intervalian を入れる

Intervalian は iPhone / iPad と Android で使えます。無料版では、保存できるメニューの数と実行の回数に上限があります。料金とそのほかの機能は [Intervalian のページ](/apps/intervalian/) に書いています。

<p class="app-store-links">
  <a href="https://apps.apple.com/jp/app/id6795600024" rel="noopener">App Store で見る</a>
  <a href="https://play.google.com/store/apps/details?id=com.hlabsworks.intervalian&amp;referrer=utm_source%3Dhlabsworks.com%26utm_medium%3Dreferral%26utm_campaign%3Dintervalian_guides" rel="noopener">Google Play で見る</a>
</p>

## ほかのやり方ページ

- [タバタ式トレーニングのやり方とタイマーの設定（20 秒・10 秒 × 8）](/apps/intervalian/guides/tabata/)
- [ポモドーロ・テクニックのやり方とタイマーの設定（25 分・5 分）](/apps/intervalian/guides/pomodoro/)
- [インターバルウォーキングのやり方とタイマーの設定（速歩 3 分・ゆっくり 3 分 × 5）](/apps/intervalian/guides/interval-walking/)

すべてのやり方ページは [やり方ページの一覧](/apps/intervalian/guides/) にまとめています。
