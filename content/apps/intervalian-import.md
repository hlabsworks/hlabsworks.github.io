---
title: "Intervalian のメニューを受け取る"
url: /apps/intervalian/import/
summary: "Intervalian で共有されたメニューの QR コードのリンク先です。メニューはアプリの「メニューを読み込む」から読み取ります。"
images: ["/images/apps/intervalian/icon.png"]
hiddenInRss: true
showtoc: false
ShowReadingTime: false
ShowShareButtons: false
# QR コードのリンク先。本文がほぼ無いので検索対象から外し(robots noindex, follow)、sitemap にも
# 載せない。メニューの中身は URL の # 以降(フラグメント)にあり、このサーバーには送られない。
robots: "noindex, follow"
sitemap:
  disable: true
# 解析・広告のスクリプトは表示中の URL を外部へ送るので、このページには読み込まない。配信側で足される
# 分は Content-Security-Policy の meta でブラウザーに止めさせる(docs/ads-analytics-runbook.md §3-6)。
noThirdPartyTags: true
---

> このページは、Intervalian の開発元である H Labs Works が書いています。

このページは、インターバルタイマー Intervalian で共有されたメニューの QR コードが指す場所です。メニューの中身はリンクの `#` 以降に入っています。ブラウザーは、リンクの `#` 以降をサーバーに送りません。このページには、解析や広告のタグを入れていません。外部のスクリプトの読み込みと、スクリプトが使う通信の機能（fetch や sendBeacon など）も、このページではブラウザーの機能で止めています。ページを開いただけでは、メニューは取り込まれません。

## アプリで取り込む

1. Intervalian を開き、メニューの一覧の一番下にある「メニューを読み込む」をタップします（画面の幅がせまい端末では、右上のメニュー（⋮ または ⋯）にもあります）。
2. 「QR を読み取る」を選びます。
3. 共有してくれた相手の画面や印刷物にある QR コードに、カメラを向けます。

読み取ったメニューは自分のメニューとして保存され、名前や時間を変えられます。保存できる数に空きがない場合は、アプリに案内が表示されます。

## Intervalian を入れていない場合

Intervalian は iPhone / iPad と Android で使えます。まだ入れていない場合は、先にインストールしてから、同じ QR コードを読み取ります。アプリの説明は [Intervalian の紹介ページ](/apps/intervalian/) にあります。

<p class="app-store-links">
  <a href="https://apps.apple.com/jp/app/id6795600024" rel="noopener">App Store で見る</a>
  <a href="https://play.google.com/store/apps/details?id=com.hlabsworks.intervalian&amp;referrer=utm_source%3Dhlabsworks.com%26utm_medium%3Dreferral%26utm_campaign%3Dintervalian_qr" rel="noopener">Google Play で見る</a>
</p>
