---
title: "タグ"
# タグ一覧(/labs/tags/)とタグ個別ページ(/labs/tags/<tag>/、cascade で継承)は本文がほぼ空のため、
# サイト内ナビゲーション用にページは残しつつ、検索対象から外す: robots メタは noindex, follow
# (layouts/_partials/head.html が出力。リンクはたどらせる)、sitemap.xml からは除外する
# (Hugo 内蔵の sitemap テンプレートが .Sitemap.Disable を見る。出典:
# https://gohugo.io/templates/sitemap/ 取得日 2026-12-17)。docs/ads-analytics-runbook.md §3-5 参照。
robots: "noindex, follow"
sitemap:
  disable: true
cascade:
  robots: "noindex, follow"
  sitemap:
    disable: true
---
