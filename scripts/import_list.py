#!/usr/bin/env python3
"""こども家庭庁が公表する認定事業者一覧を data/businesses.json に取り込む。

対応形式：CSV / TSV、Excel（.xlsx）、HTML の表、PDF の表。
CSV と HTML は標準ライブラリだけで動く。Excel は openpyxl、PDF は pdfplumber が必要。

    python scripts/import_list.py --from-config        # data/sources.json の list_urls を取得して取り込む
    python scripts/import_list.py FILE_OR_URL [...]    # 手動で指定
    python scripts/import_list.py --dry-run FILE       # 書き込まずに結果だけ表示

列の対応は見出しの語から推定する。推定できない列があるとき、件数が前回より
大きく減ったときは、既存データを上書きせずに終了コード 2 で止まる。
"""
import argparse
import csv
import hashlib
import io
import json
import re
import sys
import unicodedata
import urllib.request
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
UA = "Mozilla/5.0 (compatible; komamorou-update-checker/1.0; daily check)"

# 見出し -> 項目。上から順に判定する（先に当たったものが勝つ）
HEADER_RULES = [
    ("office_address", lambda h: "事業所" in h and re.search("所在地|住所", h)),
    ("office_name", lambda h: "事業所" in h and re.search("名称|名", h)),
    ("staff_overview", lambda h: "従事者" in h),
    ("representative", lambda h: "代表者" in h),
    ("certified_on", lambda h: re.search("認定.*(年月日|日)$|認定日", h)),
    ("cert_number", lambda h: re.search("認定番号|番号|^no\\.?$", h, re.I)),
    ("law_category", lambda h: re.search("事業の種類|種類|区分|第2条|第二条|号$", h)),
    ("overview", lambda h: "概要" in h),
    ("address", lambda h: re.search("住所|所在地", h)),
    ("name", lambda h: re.search("事業者|氏名|名称|法人名", h)),
]
PREF_RE = None
ERA = {"令和": 2018, "平成": 1988}


def norm(s):
    return " ".join(unicodedata.normalize("NFKC", str(s or "")).split())


def map_headers(headers):
    mapping = {}
    for i, h in enumerate(headers):
        h = norm(h).replace(" ", "")
        for field, rule in HEADER_RULES:
            if field not in mapping.values() and rule(h):
                mapping[i] = field
                break
    return mapping


def parse_date(s):
    s = norm(s)
    m = re.search(r"(令和|平成)\s*(元|\d+)\s*年\s*(\d+)\s*月\s*(\d+)\s*日", s)
    if m:
        y = ERA[m.group(1)] + (1 if m.group(2) == "元" else int(m.group(2)))
        return f"{y:04d}-{int(m.group(3)):02d}-{int(m.group(4)):02d}"
    m = re.search(r"(\d{4})\s*[年/\-.]\s*(\d{1,2})\s*[月/\-.]\s*(\d{1,2})", s)
    if m:
        return f"{int(m.group(1)):04d}-{int(m.group(2)):02d}-{int(m.group(3)):02d}"
    return None


# ---------- 形式ごとの読み込み：どれも「行のリスト（表ごと）」を返す ----------
def tables_from_csv(raw):
    for enc in ("utf-8-sig", "cp932", "utf-16"):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    else:
        text = raw.decode("utf-8", errors="replace")
    delim = "\t" if text.count("\t") > text.count(",") else ","
    return [list(csv.reader(io.StringIO(text), delimiter=delim))]


class TableParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.tables, self.row, self.cell = [], None, None

    def handle_starttag(self, tag, attrs):
        if tag == "table":
            self.tables.append([])
        elif tag == "tr" and self.tables:
            self.row = []
        elif tag in ("td", "th") and self.row is not None:
            self.cell = ""
        elif tag == "br" and self.cell is not None:
            self.cell += " "

    def handle_endtag(self, tag):
        if tag in ("td", "th") and self.cell is not None:
            self.row.append(self.cell)
            self.cell = None
        elif tag == "tr" and self.row is not None:
            self.tables[-1].append(self.row)
            self.row = None

    def handle_data(self, data):
        if self.cell is not None:
            self.cell += data


def tables_from_html(raw):
    m = re.search(rb'charset=["\']?([\w-]+)', raw[:3000])
    p = TableParser()
    p.feed(raw.decode(m.group(1).decode() if m else "utf-8", errors="replace"))
    return p.tables


def tables_from_xlsx(raw):
    import openpyxl
    wb = openpyxl.load_workbook(io.BytesIO(raw), read_only=True, data_only=True)
    return [[["" if c is None else c for c in row] for row in ws.iter_rows(values_only=True)] for ws in wb.worksheets]


def tables_from_pdf(raw):
    import pdfplumber
    tables = []
    with pdfplumber.open(io.BytesIO(raw)) as pdf:
        for page in pdf.pages:
            tables += page.extract_tables()
    return tables


def detect_format(name, raw, content_type=""):
    n = name.lower().split("?")[0]
    if raw[:5] == b"%PDF-" or n.endswith(".pdf"):
        return "pdf"
    if raw[:2] == b"PK" or n.endswith(".xlsx"):
        return "xlsx"
    head = raw[:2000].lower()
    if b"<html" in head or b"<!doctype html" in head or b"<table" in head or "html" in content_type:
        return "html"
    return "csv"


READERS = {"csv": tables_from_csv, "html": tables_from_html, "xlsx": tables_from_xlsx, "pdf": tables_from_pdf}


# ---------- 正規化 ----------
def find_header(rows):
    """最初の 15 行から、いちばん多く項目に当たる行を見出しとみなす"""
    best = (0, None, {})
    for i, row in enumerate(rows[:15]):
        m = map_headers(row)
        if len(m) > best[0]:
            best = (len(m), i, m)
    return best[1], best[2]


def classify(rec, genres):
    cat = rec.get("law_category", "")
    text = " ".join(rec.get(k, "") for k in ("overview", "office_name", "name", "law_category"))
    num = re.search(r"(\d+)\s*号", cat)
    num = int(num.group(1)) if num else None
    is_edu = num == 3 or "民間教育" in cat
    hits = []
    for g in genres:
        if g["slug"] in ("gakudo", "hoiku") and is_edu:
            continue  # 3号と明記されていれば、預かり系には入れない
        if any(k.lower() in text.lower() for k in g["keywords"]):
            hits.append(g["slug"])
    if num == 9 and "gakudo" not in hits:
        hits.append("gakudo")
    if num in (11, 13, 17) and "hoiku" not in hits:
        hits.append("hoiku")
    if num is not None and not is_edu:  # 3号以外は、習い事ジャンルに誤って入れない
        hits = [h for h in hits if h in ("gakudo", "hoiku")]
    return hits or ["other"]


def normalize(tables, source, prefs, genres):
    global PREF_RE
    PREF_RE = PREF_RE or re.compile("|".join(re.escape(p["name"]) for p in prefs))
    slug = {p["name"]: p["slug"] for p in prefs}
    records, last_map = [], None
    for rows in tables:
        rows = [[norm(c) for c in r] for r in rows if r and any(norm(c) for c in r)]
        if not rows:
            continue
        hi, mapping = find_header(rows)
        if len(mapping) >= 2 and {"name", "office_name"} & set(mapping.values()):
            last_map, body = mapping, rows[hi + 1:]
        elif last_map:          # PDF の2ページ目以降など、見出しのない続きの表
            mapping, body = last_map, rows
        else:
            continue
        for r in body:
            rec = {f: r[i] for i, f in mapping.items() if i < len(r) and r[i]}
            if map_headers(r) == mapping or not (rec.get("name") or rec.get("office_name")):
                continue        # ページごとに繰り返される見出し行、空行
            addr = rec.get("office_address") or rec.get("address") or ""
            m = PREF_RE.search(addr)
            out = {
                "name": rec.get("name") or rec.get("office_name"),
                "office_name": rec.get("office_name", ""),
                "address": addr,
                "prefecture": slug[m.group(0)] if m else "unknown",
                "law_category": rec.get("law_category", ""),
                "overview": rec.get("overview", ""),
                "certified_on": parse_date(rec.get("certified_on", "")),
                "cert_number": rec.get("cert_number", ""),
                "status": "active",
                "source": source,
            }
            out["genres"] = classify(out, genres)
            key = "|".join([out["cert_number"], out["name"], out["office_name"], out["address"]])
            out["id"] = hashlib.sha1(key.encode()).hexdigest()[:12]
            records.append(out)
    uniq = {r["id"]: r for r in records}
    return list(uniq.values())


def read_source(src):
    if re.match(r"https?://", src):
        req = urllib.request.Request(src, headers={"User-Agent": UA})
        with urllib.request.urlopen(req, timeout=120) as r:
            return r.read(), r.headers.get("Content-Type", "")
    return Path(src).read_bytes(), ""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("sources", nargs="*")
    ap.add_argument("--from-config", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--force", action="store_true", help="件数が大きく減っても上書きする")
    args = ap.parse_args()

    sources = list(args.sources)
    if args.from_config:
        sources += json.loads((DATA / "sources.json").read_text(encoding="utf-8")).get("list_urls") or []
    if not sources:
        print("一覧の URL が未設定です（data/sources.json の list_urls）。取り込みは行いません。")
        return 0

    prefs = json.loads((DATA / "prefectures.json").read_text(encoding="utf-8"))
    genres = json.loads((DATA / "genres.json").read_text(encoding="utf-8"))
    records = []
    for src in sources:
        raw, ctype = read_source(src)
        fmt = detect_format(src, raw, ctype)
        recs = normalize(READERS[fmt](raw), src, prefs, genres)
        print(f"{src}: 形式={fmt}, {len(recs)}件")
        records += recs
    records = list({r["id"]: r for r in records}.values())

    path = DATA / "businesses.json"
    old = json.loads(path.read_text(encoding="utf-8"))
    unknown = sum(1 for r in records if r["prefecture"] == "unknown")
    other = sum(1 for r in records if r["genres"] == ["other"])
    print(f"合計 {len(records)}件（前回 {len(old)}件）／都道府県不明 {unknown}件／ジャンル「その他」 {other}件")

    problems = []
    if not records:
        problems.append("1件も読み取れませんでした（形式や見出しが想定と違う可能性）。")
    elif len(records) < len(old) * 0.5:
        problems.append(f"件数が前回の半分未満です（{len(old)} → {len(records)}）。")
    elif unknown > len(records) * 0.3:
        problems.append(f"都道府県を判定できない行が多すぎます（{unknown}/{len(records)}）。列の対応が違う可能性。")
    if problems and not args.force:
        print("取り込みを中止しました（既存データはそのまま）：" + " ".join(problems), file=sys.stderr)
        out = ROOT / "out"
        out.mkdir(exist_ok=True)
        (out / "import_problem.md").write_text("### 一覧の取り込みに失敗しました\n\n" + "\n".join(f"- {p}" for p in problems)
                                               + "\n\n取り込み元：\n" + "\n".join(f"- {s}" for s in sources)
                                               + "\n\nサイトは前回のデータのまま公開を続けています。\n", encoding="utf-8")
        return 2
    if args.dry_run:
        print(json.dumps(records[:5], ensure_ascii=False, indent=1))
        return 0
    records.sort(key=lambda r: (r["prefecture"], r["address"], r["name"]))
    path.write_text(json.dumps(records, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
