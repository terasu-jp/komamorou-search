#!/usr/bin/env python3
"""こども家庭庁の関連ページを取得し、前回との違いを検知する。標準ライブラリのみ。

- data/watch_targets.json のページを取得し、本文テキストとリンクを抜き出す
- 前回（data/watch_state.json）と違えば data/detected_updates.json に記録
- 知らせる価値がある変化（更新・一覧らしきリンク・取得失敗の連続）があれば
  out/issue.md を書く（ワークフローがこれを GitHub Issue にする）

    python scripts/watch.py            # 本番
    python scripts/watch.py --fixture DIR   # テスト：DIR/<id>.html を読む
"""
import argparse
import datetime as dt
import hashlib
import json
import re
import sys
import urllib.request
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urljoin

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
JST = dt.timezone(dt.timedelta(hours=9))
UA = "Mozilla/5.0 (compatible; komamorou-update-checker/1.0; daily check)"
# 一覧の公表を示していそうなリンク（文言または拡張子）
LIST_HINT = re.compile(r"認定事業者.{0,12}(一覧|公表|検索|リスト)|認定.{0,6}(一覧|公表状況)|\.(csv|xlsx?|ods)(\?|$)", re.I)
FAIL_ALERT = 3  # この回数つづけて取得に失敗したら知らせる


class Extract(HTMLParser):
    SKIP = {"script", "style", "noscript", "template", "svg"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.skip = 0
        self.main_depth = 0
        self.has_main = False
        self.text_all, self.text_main = [], []
        self.links, self._a = [], None

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self.skip += 1
        if tag == "main":
            self.has_main = True
            self.main_depth += 1
        if tag == "a":
            href = dict(attrs).get("href")
            if href and not href.startswith(("#", "javascript:", "mailto:", "tel:")):
                self._a = {"href": href, "text": "", "main": self.main_depth > 0}

    def handle_endtag(self, tag):
        if tag in self.SKIP and self.skip:
            self.skip -= 1
        if tag == "main" and self.main_depth:
            self.main_depth -= 1
        if tag == "a" and self._a:
            self._a["text"] = " ".join(self._a["text"].split())
            self.links.append(self._a)
            self._a = None

    def handle_data(self, data):
        if self.skip:
            return
        self.text_all.append(data)
        if self.main_depth:
            self.text_main.append(data)
        if self._a is not None:
            self._a["text"] += data


def extract(html_text, base_url):
    p = Extract()
    p.feed(html_text)
    use_main = p.has_main and len("".join(p.text_main).strip()) > 200
    text = " ".join("".join(p.text_main if use_main else p.text_all).split())
    links = {}
    for l in p.links:
        if use_main and not l["main"]:
            continue
        href = urljoin(base_url, l["href"])
        links.setdefault(href, l["text"])
    return text, links


def fetch(url):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "ja"})
    with urllib.request.urlopen(req, timeout=40) as r:
        raw = r.read()
        charset = r.headers.get_content_charset() or "utf-8"
    return raw.decode(charset, errors="replace")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--fixture")
    args = ap.parse_args()

    targets = json.loads((DATA / "watch_targets.json").read_text(encoding="utf-8"))
    state = json.loads((DATA / "watch_state.json").read_text(encoding="utf-8"))
    detected = json.loads((DATA / "detected_updates.json").read_text(encoding="utf-8"))
    now = dt.datetime.now(JST).replace(microsecond=0).isoformat()
    notes = []       # Issue に書く内容
    changed = False  # サイトに載せる更新があったか

    for t in targets:
        st = state.setdefault(t["id"], {})
        try:
            raw = (Path(args.fixture) / f'{t["id"]}.html').read_text(encoding="utf-8") if args.fixture else fetch(t["url"])
            text, links = extract(raw, t["url"])
            if len(text) < 100:
                raise ValueError(f"本文が短すぎます（{len(text)}文字）")
        except Exception as e:  # 取得失敗では状態を変えない
            st["fail_count"] = st.get("fail_count", 0) + 1
            st["last_error"] = f"{now} {type(e).__name__}: {e}"[:300]
            print(f'[fail] {t["id"]}: {e}', file=sys.stderr)
            if st["fail_count"] == FAIL_ALERT:
                notes.append(f'### 取得に{FAIL_ALERT}回つづけて失敗：{t["name"]}\n{t["url"]}\n\n`{st["last_error"]}`\n\n'
                             'URL が変わったか、アクセスが拒否されている可能性があります。')
            continue

        st["fail_count"] = 0
        st["last_checked"] = now
        digest = hashlib.sha256(text.encode()).hexdigest()
        first = "hash" not in st
        old_links = st.get("links", {})
        new_links = [{"href": h, "text": tx} for h, tx in links.items() if h not in old_links]

        if first:
            print(f'[init] {t["id"]}: {len(text)}文字, リンク{len(links)}件')
        elif digest != st["hash"]:
            changed = True
            cands = [l for l in new_links if LIST_HINT.search(l["text"] + " " + l["href"])]
            detected.append({"detected_at": now, "target": t["id"], "name": t["name"], "url": t["url"],
                             "new_links": new_links[:20], "list_candidates": cands})
            lines = [f'### 更新を検知：{t["name"]}', t["url"], ""]
            if cands:
                lines.append("**認定事業者の一覧かもしれないリンクがあります。** 確認して、一覧なら `data/sources.json` の `list_urls` に入れてください。")
                lines += [f'- ⭐ [{l["text"] or l["href"]}]({l["href"]})' for l in cands]
                lines.append("")
            if new_links:
                lines.append("新しく増えたリンク：")
                lines += [f'- [{l["text"] or l["href"]}]({l["href"]})' for l in new_links[:20]]
            else:
                lines.append("リンクの増減はなく、本文の文言が変わりました。")
            notes.append("\n".join(lines))
            print(f'[changed] {t["id"]}: 新規リンク{len(new_links)}件, 一覧候補{len(cands)}件')
        else:
            print(f'[same] {t["id"]}')
        st["hash"] = digest
        st["links"] = links
        st["length"] = len(text)

    (DATA / "watch_state.json").write_text(json.dumps(state, ensure_ascii=False, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    (DATA / "detected_updates.json").write_text(json.dumps(detected[-200:], ensure_ascii=False, indent=1) + "\n", encoding="utf-8")

    out = ROOT / "out"
    out.mkdir(exist_ok=True)
    issue = out / "issue.md"
    if notes:
        title = "公式ページに更新がありました" if changed else "公式ページの自動確認に失敗しています"
        (out / "issue_title.txt").write_text(f"{title}（{now[:10]}）", encoding="utf-8")
        issue.write_text("\n\n".join(notes) + "\n\n---\nこの Issue は毎日の自動確認が作成しました。サイトの「最新状況」ページには自動で記録済みです。"
                         "日付入りの出来事として年表に載せる場合は `data/timeline.json` に追記してください。\n", encoding="utf-8")
    elif issue.exists():
        issue.unlink()


if __name__ == "__main__":
    main()
