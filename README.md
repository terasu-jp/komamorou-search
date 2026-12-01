# こまもろうマーク検索（こまもろうマークの塾・習い事検索）

こども性暴力防止法（日本版DBS）の認定を受けた塾・習い事を、保護者が地域とジャンルで探せるようにする静的サイトです。
公開から更新まで GitHub Actions で自動化しており、ふだんの手作業はありません。

## しくみ

```
毎日 06:17（日本時間）に .github/workflows/daily.yml が動く
  1. scripts/watch.py        こども家庭庁の4ページを取得し、前回との違いを検知
  2. scripts/import_list.py  一覧の URL が設定されていれば取り込む（CSV / Excel / HTML の表 / PDF）
  3. data/ の変更をコミット
  4. build.py                全ページを作り直す（標準ライブラリのみ）
  5. GitHub Pages に公開
  6. 更新を検知したら Issue を作成（メールで通知が届く）
```

- 認定事業者が 0 件の間は「準備中」の受け皿ページ、1 件でも入ると一覧ページに自動で切り替わります。
- 都道府県×ジャンルのページ（423 ページ）は、掲載が 0 件の間は `noindex` にしてサイトマップから外しています。
  中身のないページが大量にあると、検索エンジンにサイト全体を低く評価されるおそれがあるためです。
  掲載が入ったページから自動で検索対象になります。最初から検索対象にしたい場合は
  `site.config.json` の `index_empty_combo_pages` を `true` にします。

## 手作業が必要になる場面

| 場面 | すること |
|---|---|
| 公式ページに更新があった（Issue が届く） | 日付入りの出来事として年表に載せたいときだけ `data/timeline.json` に追記。記事の書き直しが要る内容なら `content/` を直す |
| 認定事業者の一覧が公表された（Issue に ⭐ 付きのリンクが出る） | `data/sources.json` の `list_urls` に一覧の URL を入れる。以後は毎日自動で取り込み |
| 取り込みに失敗した（Issue が届く） | 形式が想定と違う。`scripts/import_list.py` の `HEADER_RULES` を直す。サイトは前回のデータのまま公開が続く |

## 手元で動かす

```
python build.py --base-url http://localhost:8000 && python -m http.server -d dist
python -m unittest discover -s tests
python scripts/import_list.py --dry-run tests/fixtures/sample.csv
```

## ファイル

- `site.config.json` サイト名、運営者名、問い合わせ先 URL、既定の公開 URL、Search Console などの確認コード（`google_site_verification` / `bing_site_verification`）、Google アナリティクスの測定 ID（`ga4_measurement_id`）
- `content/*.html` 解説記事（先頭の `key: value` がタイトルなど）
- `data/timeline.json` 最新状況ページの年表（手で書く）
- `data/detected_updates.json` 自動検知した更新の記録（自動）
- `data/watch_targets.json` 見張るページ
- `data/genres.json` ジャンルと、分類に使うキーワード
- `data/businesses.json` 認定事業者（自動）

## 表示のきまり

- こまもろうマークの画像は使いません（法23条2項。認定事業者以外の表示は禁止）。認定は「こども家庭庁の認定あり」と文字で示します。
- 全ページのフッターに、国の機関とは関係のない民間のサイトであることと出典を表示します（ヘッダーのバッジは 2026-12-01 に外しました）（こども家庭庁サイトは公共データ利用規約 PDL1.0）。
- ジャンルは当サイト独自の分類で、公式の区分（法2条5項の号）とは別であることを明記します。
