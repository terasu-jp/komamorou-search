"""取り込みと更新検知の基本動作を確かめる。公開前に毎回走る。"""
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import import_list  # noqa: E402
import watch  # noqa: E402

FX = ROOT / "tests" / "fixtures"
PREFS = json.loads((ROOT / "data" / "prefectures.json").read_text(encoding="utf-8"))
GENRES = json.loads((ROOT / "data" / "genres.json").read_text(encoding="utf-8"))


def run_import(name):
    raw = (FX / name).read_bytes()
    fmt = import_list.detect_format(name, raw)
    return fmt, import_list.normalize(import_list.READERS[fmt](raw), name, PREFS, GENRES)


class ImportTest(unittest.TestCase):
    def check(self, recs):
        self.assertEqual(len(recs), 5)
        by = {r["office_name"]: r for r in recs}
        r = by["サンプル進学教室 横浜校"]
        self.assertEqual((r["prefecture"], r["genres"], r["certified_on"]), ("kanagawa", ["juku"], "2027-02-01"))
        self.assertEqual(r["name"], "株式会社サンプル学習")
        self.assertEqual(by["テストスイミング梅田"]["genres"], ["sports"])
        self.assertEqual(by["れい学童クラブ"]["genres"], ["gakudo"])
        self.assertEqual(by["例ピアノ教室"]["prefecture"], "hokkaido")

    def test_csv_utf8(self):
        fmt, recs = run_import("sample.csv")
        self.assertEqual(fmt, "csv")
        self.check(recs)

    def test_csv_shift_jis(self):
        self.check(run_import("sample_sjis.csv")[1])

    def test_html_table(self):
        fmt, recs = run_import("sample.html")
        self.assertEqual(fmt, "html")
        self.check(recs)

    def test_xlsx(self):
        try:
            import openpyxl  # noqa: F401
        except ImportError:
            self.skipTest("openpyxl なし")
        self.check(run_import("sample.xlsx")[1])

    def test_pdf(self):
        try:
            import pdfplumber  # noqa: F401
        except ImportError:
            self.skipTest("pdfplumber なし")
        self.check(run_import("sample.pdf")[1])

    def test_tokyo_fuchu_is_not_kyoto(self):
        tables = [[["事業者の名称", "事業所の名称", "事業所の所在地"], ["A社", "A教室", "東京都府中市1-1"]]]
        self.assertEqual(import_list.normalize(tables, "t", PREFS, GENRES)[0]["prefecture"], "tokyo")

    def test_dates(self):
        self.assertEqual(import_list.parse_date("令和9年2月1日"), "2027-02-01")
        self.assertEqual(import_list.parse_date("2027/2/10"), "2027-02-10")
        self.assertIsNone(import_list.parse_date(""))


class WatchTest(unittest.TestCase):
    def test_extract_ignores_scripts_and_nav(self):
        html = ("<html><body><header><a href='/menu'>メニュー</a></header><main><p>" + "本文" * 150 +
                "</p><a href='list.csv'>認定事業者の一覧</a></main><script>var token=123</script></body></html>")
        text, links = watch.extract(html, "https://example.go.jp/a/")
        self.assertNotIn("token", text)
        self.assertEqual(links, {"https://example.go.jp/a/list.csv": "認定事業者の一覧"})
        self.assertTrue(watch.LIST_HINT.search("認定事業者の一覧"))
        self.assertFalse(watch.LIST_HINT.search("認定申請の手引き"))


if __name__ == "__main__":
    unittest.main()
