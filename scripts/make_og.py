#!/usr/bin/env python3
"""共有用画像（static/og.png）を作り直す。サイト名を変えたときだけ手で実行する。
要 Pillow と日本語フォント。例: python3 scripts/make_og.py"""
import json
import sys
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent.parent
FONT = sys.argv[1] if len(sys.argv) > 1 else "/usr/share/fonts/truetype/fonts-japanese-gothic.ttf"
cfg = json.loads((ROOT / "site.config.json").read_text(encoding="utf-8"))
W, H, M = 1200, 630, 82
GREEN, INK, MUTED, BG = (15, 107, 92), (31, 41, 55), (75, 85, 99), (251, 250, 247)

im = Image.new("RGB", (W, H), BG)
d = ImageDraw.Draw(im)
d.rectangle([0, 0, W, 18], fill=GREEN)
d.text((M, 108), "保護者向け", font=ImageFont.truetype(FONT, 40), fill=GREEN)
size = 124
while d.textlength(cfg["site_name"], font=ImageFont.truetype(FONT, size)) > W - 2 * M:
    size -= 2
d.text((M, 172 + (124 - size) // 2), cfg["site_name"], font=ImageFont.truetype(FONT, size), fill=INK)
sub = ImageFont.truetype(FONT, 46)
d.text((M, 340), "こまもろうマークのある塾・習い事を", font=sub, fill=INK)
d.text((M, 406), "地域とジャンルで探す", font=sub, fill=INK)
host = cfg["default_base_url"].split("//", 1)[1]
d.text((M, 540), host, font=ImageFont.truetype(FONT, 28), fill=MUTED)
im.save(ROOT / "static" / "og.png", optimize=True)
print("wrote static/og.png", size)
