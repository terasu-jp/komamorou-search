#!/usr/bin/env python3
"""静的サイトを dist/ に生成する。標準ライブラリだけで動く。

    python build.py [--base-url https://example.com/sub]

データ（data/*.json）と記事（content/*.html）を読み、全ページを毎回作り直す。
認定事業者（data/businesses.json）が 0 件なら「準備中」の受け皿ページ、
1 件以上あれば一覧ページとして出力する。
"""
import argparse
import datetime as dt
import html
import json
import os
import re
import shutil
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).parent
DIST = ROOT / "dist"
JST = dt.timezone(dt.timedelta(hours=9))
esc = html.escape


def strip_tags(s):
    return " ".join(html.unescape(re.sub(r"<[^>]+>", "", s)).split())


def load(name):
    return json.loads((ROOT / "data" / name).read_text(encoding="utf-8"))


def jdate(s):
    """'2026-11-18' -> '2026年11月18日'"""
    try:
        d = dt.date.fromisoformat(s[:10])
    except (ValueError, TypeError):
        return s or ""
    return f"{d.year}年{d.month}月{d.day}日"


class Site:
    def __init__(self, base_url):
        self.cfg = json.loads((ROOT / "site.config.json").read_text(encoding="utf-8"))
        self.base_url = (base_url or os.environ.get("SITE_BASE_URL") or self.cfg["default_base_url"]).rstrip("/")
        self.base = urlparse(self.base_url).path.rstrip("/")  # "" か "/repo"
        self.prefs = load("prefectures.json")
        self.genres = load("genres.json")
        self.businesses = [b for b in load("businesses.json") if b.get("status", "active") == "active"]
        self.timeline = load("timeline.json")
        self.detected = load("detected_updates.json")
        self.state = load("watch_state.json")
        self.today = dt.datetime.now(JST).date()
        self.pages = []  # (path, lastmod, indexable)
        self.articles = self.load_articles()
        self.has_data = bool(self.businesses)
        self.by_pref, self.by_genre, self.by_combo = {}, {}, {}
        for b in self.businesses:
            p = b.get("prefecture")
            self.by_pref.setdefault(p, []).append(b)
            for g in b.get("genres") or ["other"]:
                self.by_genre.setdefault(g, []).append(b)
                self.by_combo.setdefault((p, g), []).append(b)

    # ---------- 記事 ----------
    def load_articles(self):
        arts = []
        for f in sorted((ROOT / "content").glob("*.html")):
            head, body = f.read_text(encoding="utf-8").split("\n---\n", 1)
            meta = dict(line.split(": ", 1) for line in head.strip().splitlines())
            meta["body"] = body
            meta["order"] = int(meta.get("order", 50))
            arts.append(meta)
        return sorted(arts, key=lambda a: a["order"])

    # ---------- 共通部品 ----------
    def url(self, path):
        return f"{self.base}{path}"

    def analytics_tag(self):
        gid = self.cfg.get("ga4_measurement_id", "")
        if re.fullmatch(r"GTM-[A-Z0-9]+", gid or ""):
            # Google が発行する新しい形式の Google タグ（発行されたコードのまま）
            return (f'<script async src="https://www.googletagmanager.com/gtm.js?id={gid}"></script>\n'
                    "<script>window.dataLayer=window.dataLayer||[];function gtag(){dataLayer.push(arguments);}"
                    "gtag('js',new Date());</script>\n")
        if not re.fullmatch(r"(G|GT|AW)-[A-Z0-9]+", gid or ""):
            return ""
        return (f'<script async src="https://www.googletagmanager.com/gtag/js?id={gid}"></script>\n'
                "<script>window.dataLayer=window.dataLayer||[];function gtag(){dataLayer.push(arguments);}"
                f"gtag('js',new Date());gtag('config','{gid}');</script>\n")

    def analytics_note(self):
        if not self.analytics_tag():
            return ""
        return ('<h2>アクセス解析について</h2>'
                '<p>当サイトは、利用状況を把握してサイトを改善するために、Google アナリティクスを利用しています。'
                'Google アナリティクスは Cookie を使って、閲覧したページ、利用環境などの情報を Google に送信します。'
                'この情報に、氏名など個人を特定する情報は含まれません。'
                '収集を望まない場合は、Google が提供する'
                '<a href="https://tools.google.com/dlpage/gaoptout?hl=ja" rel="noopener">オプトアウト アドオン</a>で無効にできます。'
                'データの扱いは<a href="https://policies.google.com/technologies/partner-sites?hl=ja" rel="noopener">Google のポリシー</a>をご覧ください。</p>')

    def last_checked(self):
        times = [t.get("last_checked") for t in self.state.values() if isinstance(t, dict) and t.get("last_checked")]
        return max(times)[:10] if times else None

    def status_banner(self):
        if self.has_data:
            return (f'<div class="banner ok"><strong>掲載中の認定事業所：{len(self.businesses):,}件</strong>'
                    f'（こども家庭庁の公表にもとづく）</div>')
        return ('<div class="banner"><strong>認定事業者の一覧は、まだ公表されていません。</strong>'
                '公表され次第、このサイトに掲載します。'
                f'<a href="{self.url("/status/")}">最新状況を見る</a></div>')

    def related_sites_html(self):
        sites = self.cfg.get("related_sites") or []
        if not sites:
            return ""
        items = "".join(
            f'<li><a href="{esc(s["url"])}">{esc(s["name"])}</a>'
            + (f'<br><span class="related-desc">{esc(s["desc"])}</span>' if s.get("desc") else "")
            + "</li>"
            for s in sites
        )
        return f'<section class="related-sites" aria-labelledby="related-sites-h"><h2 id="related-sites-h">関連サイト</h2><ul>{items}</ul></section>'

    def breadcrumb(self, crumbs):
        items = [("ホーム", "/")] + crumbs
        htmls, ld = [], []
        for i, (name, path) in enumerate(items):
            last = i == len(items) - 1
            htmls.append(f'<span aria-current="page">{esc(name)}</span>' if last
                         else f'<a href="{self.url(path)}">{esc(name)}</a>')
            ld.append({"@type": "ListItem", "position": i + 1, "name": name, "item": self.base_url + path})
        script = json.dumps({"@context": "https://schema.org", "@type": "BreadcrumbList", "itemListElement": ld},
                            ensure_ascii=False)
        return (f'<nav class="crumbs" aria-label="パンくずリスト">{" › ".join(htmls)}</nav>'
                f'<script type="application/ld+json">{script}</script>')

    def page(self, path, title, description, body, crumbs=None, index=True, lastmod=None, is_home=False):
        cfg = self.cfg
        full_title = title if is_home else f"{title}｜{cfg['site_name']}"
        canonical = self.base_url + path
        robots = "" if index else '<meta name="robots" content="noindex,follow">\n'
        verify = "".join(f'<meta name="google-site-verification" content="{esc(v)}">\n'
                         for v in cfg.get("google_site_verification", []))
        verify += "".join(f'<meta name="msvalidate.01" content="{esc(v)}">\n'
                          for v in cfg.get("bing_site_verification", []))
        nav = "".join(f'<a href="{self.url(p)}">{esc(n)}</a>' for n, p in [
            ("都道府県から探す", "/area/"), ("こまもろうマークとは", "/about-mark/"),
            ("確かめ方", "/how-to-check/"), ("対象の習い事", "/taisho/"), ("よくある質問", "/faq/"),
            ("最新状況", "/status/")])
        checked = self.last_checked()
        checked_html = f"公式ページの最終確認：{jdate(checked)}（自動）｜" if checked else ""
        out = f"""<!doctype html>
<html lang="ja">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{esc(full_title)}</title>
<meta name="description" content="{esc(description)}">
{robots}<link rel="canonical" href="{esc(canonical)}">
<meta property="og:type" content="{'website' if is_home else 'article'}">
<meta property="og:title" content="{esc(full_title)}">
<meta property="og:description" content="{esc(description)}">
<meta property="og:url" content="{esc(canonical)}">
<meta property="og:site_name" content="{esc(cfg['site_name'])}">
<meta property="og:locale" content="ja_JP">
<meta property="og:image" content="{self.base_url}/og.png">
<meta property="og:image:width" content="1200">
<meta property="og:image:height" content="630">
<meta name="twitter:card" content="summary_large_image">
{verify}<link rel="icon" href="{self.url('/favicon.svg')}" type="image/svg+xml">
<link rel="apple-touch-icon" href="{self.url('/apple-touch-icon.png')}">
<meta name="theme-color" content="#0f6b5c">
<link rel="stylesheet" href="{self.url('/style.css')}">
{self.analytics_tag()}</head>
<body>
<a class="skip" href="#main">本文へ</a>
<header class="site-header">
<div class="wrap">
<a class="brand" href="{self.url('/')}">{esc(cfg['site_name'])}</a>
<nav class="gnav" aria-label="メインメニュー">{nav}</nav>
</div>
</header>
<main id="main" class="wrap">
{self.breadcrumb(crumbs) if crumbs else ''}
{body}
</main>
<footer class="site-footer">
<div class="wrap">
{self.related_sites_html()}
<p>当サイトは民間が運営する非公式のサイトで、こども家庭庁など国の機関とは関係ありません。当サイト自身は認定事業者ではなく、こまもろうマークの画像は使用していません。正確な情報は<a href="https://www.cfa.go.jp/policies/child-safety/efforts/koseibouhou" rel="noopener">こども家庭庁のウェブサイト</a>でご確認ください。</p>
<p>出典：こども家庭庁ウェブサイト、e-Gov法令検索。掲載内容は{esc(cfg['operator'])}が編集・加工したものです。</p>
<p>{checked_html}<a href="{self.url('/about/')}">このサイトについて</a>｜<a href="{self.url('/sitemap/')}">サイトマップ</a></p>
<p>© {self.today.year} {esc(cfg['operator'])}</p>
</div>
</footer>
</body>
</html>
"""
        dest = DIST / path.lstrip("/")
        if path.endswith("/"):
            dest = dest / "index.html"
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(out, encoding="utf-8")
        if path != "/404.html":
            self.pages.append((path, lastmod or self.today.isoformat(), index))

    # ---------- 事業者の表示 ----------
    def business_cards(self, items):
        gname = {g["slug"]: g["short"] for g in self.genres}
        cards = []
        for b in sorted(items, key=lambda x: (x.get("address") or "", x.get("office_name") or x.get("name") or "")):
            title = b.get("office_name") or b.get("name") or "（名称不明）"
            sub = b.get("name") if b.get("office_name") and b.get("name") != b.get("office_name") else ""
            certified = f"（{jdate(b['certified_on'])}認定）" if b.get("certified_on") else ""
            tags = "".join(f'<span class="tag">{esc(gname.get(g, g))}</span>' for g in b.get("genres") or [])
            rows = []
            if sub:
                rows.append(("事業者", sub))
            if b.get("address"):
                rows.append(("所在地", b["address"]))
            if b.get("law_category"):
                rows.append(("事業の種類", b["law_category"]))
            if b.get("overview"):
                rows.append(("事業の概要", b["overview"]))
            dl = "".join(f"<dt>{esc(k)}</dt><dd>{esc(v)}</dd>" for k, v in rows)
            cards.append(f'<li class="biz" data-text="{esc((title + " " + (b.get("address") or "") + " " + sub).lower())}">'
                         f'<h3>{esc(title)}</h3>'
                         f'<p class="cert">こども家庭庁の認定あり{esc(certified)}</p>'
                         f'<div class="tags">{tags}</div><dl>{dl}</dl></li>')
        filt = ""
        if len(items) > 10:
            filt = ('<p class="filter"><label>このページ内をしぼり込む（市区町村名・教室名）'
                    '<input type="search" id="q" autocomplete="off"></label></p>'
                    '<script>document.getElementById("q").addEventListener("input",function(e){'
                    'var v=e.target.value.trim().toLowerCase();'
                    'document.querySelectorAll(".biz").forEach(function(li){'
                    'li.hidden=v&&li.dataset.text.indexOf(v)<0;});});</script>')
        return f'{filt}<ul class="biz-list">{"".join(cards)}</ul>'

    def waiting_box(self, what):
        return (f'<div class="waiting"><p><strong>{esc(what)}は、まだ掲載がありません。</strong></p>'
                '<p>こども家庭庁による認定事業者の一覧が、まだ公表されていないためです。'
                '公表され次第、このページに自動で掲載します。'
                '一般の塾・習い事の認定申請は、2028年4月ごろを目途に受付が始まる見込みとされています。</p>'
                f'<p><a href="{self.url("/status/")}">いつ公表される？最新状況を見る</a></p></div>')

    def source_note(self):
        if not self.has_data:
            return ""
        return ('<p class="small">出典：こども家庭庁が公表した認定事業者の情報。'
                f'所在地とジャンルの整理は{esc(self.cfg["operator"])}が行ったもので、ジャンルは公式の分類ではありません。'
                'マークの画像は使用せず、文字で表示しています。</p>')

    def pref_links(self, genre=None, current=None):
        out, region = [], None
        for p in self.prefs:
            if p["region"] != region:
                if region is not None:
                    out.append("</ul></div>")
                region = p["region"]
                out.append(f'<div class="region"><h3>{esc(region)}</h3><ul>')
            path = f'/area/{p["slug"]}/' + (f'{genre}/' if genre else '')
            n = len(self.by_combo.get((p["slug"], genre), [])) if genre else len(self.by_pref.get(p["slug"], []))
            count = f'<span class="n">{n}</span>' if self.has_data else ""
            cur = ' aria-current="true"' if p["slug"] == current else ""
            out.append(f'<li><a href="{self.url(path)}"{cur}>{esc(p["name"])}{count}</a></li>')
        out.append("</ul></div>")
        return f'<div class="regions">{"".join(out)}</div>'

    def genre_links(self, pref=None, current=None):
        lis = []
        for g in self.genres:
            path = f'/area/{pref}/{g["slug"]}/' if pref else f'/genre/{g["slug"]}/'
            n = len(self.by_combo.get((pref, g["slug"]), [])) if pref else len(self.by_genre.get(g["slug"], []))
            count = f'<span class="n">{n}</span>' if self.has_data else ""
            cur = ' aria-current="true"' if g["slug"] == current else ""
            lis.append(f'<li><a href="{self.url(path)}"{cur}>{esc(g["name"])}{count}</a></li>')
        return f'<ul class="chips">{"".join(lis)}</ul>'

    def guide_links(self):
        lis = "".join(f'<li><a href="{self.url("/" + a["slug"] + "/")}">{esc(a["nav"])}</a></li>'
                      for a in self.articles if a["order"] < 9)
        return f'<h2>あわせて読みたい</h2><ul class="guide-links">{lis}</ul>'

    # ---------- 各ページ ----------
    def build_home(self):
        cfg = self.cfg
        popts = "".join(f'<option value="{p["slug"]}">{esc(p["name"])}</option>' for p in self.prefs)
        gopts = '<option value="">すべてのジャンル</option>' + "".join(
            f'<option value="{g["slug"]}">{esc(g["name"])}</option>' for g in self.genres)
        latest = sorted(self.timeline, key=lambda t: t["date"], reverse=True)
        past = [t for t in latest if t["label"] != "予定"][:2]
        news = "".join(f'<li><time>{esc(t.get("date_text") or jdate(t["date"]))}</time>{esc(t["title"])}</li>' for t in past)
        cards = "".join(
            f'<a class="card" href="{self.url("/" + a["slug"] + "/")}"><strong>{esc(a["nav"])}</strong>'
            f'<span>{esc(a["description"])}</span></a>' for a in self.articles if a["order"] < 9)
        body = f"""
<section class="hero">
<h1>{esc(cfg['site_headline'])}</h1>
<p>{esc(cfg['site_tagline'])}です。</p>
</section>
{self.status_banner()}
<section class="search" aria-labelledby="search-h">
<h2 id="search-h">地域とジャンルで探す</h2>
<form id="finder" class="finder">
<label>都道府県<select id="f-pref" required><option value="">選んでください</option>{popts}</select></label>
<label>ジャンル<select id="f-genre">{gopts}</select></label>
<button type="submit">このページを見る</button>
</form>
<script>
document.getElementById("finder").addEventListener("submit",function(e){{
e.preventDefault();var p=document.getElementById("f-pref").value,g=document.getElementById("f-genre").value;
if(p)location.href="{self.base}/area/"+p+"/"+(g?g+"/":"");}});
</script>
<p class="small"><a href="{self.url('/area/')}">都道府県の一覧から選ぶ</a></p>
</section>
<section>
<h2>いまの状況</h2>
<ul class="news">{news}</ul>
<p><a href="{self.url('/status/')}">最新状況をくわしく見る</a></p>
</section>
<section>
<h2>保護者向けガイド</h2>
<div class="cards">{cards}</div>
</section>
<section>
<h2>ジャンルから探す</h2>
{self.genre_links()}
</section>
"""
        ld = json.dumps({"@context": "https://schema.org", "@type": "WebSite", "name": cfg["site_name"],
                         "alternateName": [cfg["site_headline"]] + list(cfg["site_former_name"]),
                         "url": self.base_url + "/", "inLanguage": "ja"}, ensure_ascii=False)
        body += f'<script type="application/ld+json">{ld}</script>'
        self.page("/", cfg["site_home_title"],
                  "こまもろうマーク（日本版DBSの認定）を受けた塾・習い事・学童を、都道府県とジャンルで探せる保護者向けの検索サイトです。マークの意味、認定の確かめ方、最新状況もまとめています。民間運営。",
                  body, is_home=True)

    def build_articles(self):
        contact = (f'<p><a href="{esc(self.cfg["contact_url"])}">お問い合わせ</a></p>'
                   if self.cfg.get("contact_url") else "")
        for a in self.articles:
            body = (a["body"].replace("{{base}}", self.base)
                    .replace("{{operator}}", esc(self.cfg["operator"])).replace("{{contact}}", contact).replace("{{analytics}}", self.analytics_note()))
            checked = jdate(self.cfg["facts_checked_on"])
            meta = f'<p class="meta">内容の確認日：{checked}</p>' if a["order"] < 9 else ""
            extra = self.guide_links() if a["order"] < 9 else ""
            lds = [{"@context": "https://schema.org", "@type": "Article", "headline": a["title"],
                    "description": a["description"], "inLanguage": "ja",
                    "datePublished": a.get("published", self.cfg["facts_checked_on"]),
                    "dateModified": max(a.get("published", ""), self.cfg["facts_checked_on"]),
                    "image": f"{self.base_url}/og.png",
                    "mainEntityOfPage": f'{self.base_url}/{a["slug"]}/',
                    "author": {"@type": "Organization", "name": self.cfg["operator"]},
                    "publisher": {"@type": "Organization", "name": self.cfg["operator"]}}]
            if a.get("faq") == "yes":
                qa = re.findall(r"<summary>(.*?)</summary>\s*(.*?)</details>", body, re.S)
                lds.append({"@context": "https://schema.org", "@type": "FAQPage", "mainEntity": [
                    {"@type": "Question", "name": strip_tags(q),
                     "acceptedAnswer": {"@type": "Answer", "text": strip_tags(ans)}} for q, ans in qa]})
            ld = "</script><script type=\"application/ld+json\">".join(json.dumps(x, ensure_ascii=False) for x in lds)
            self.page(f'/{a["slug"]}/', a["title"], a["description"],
                      f'<article><h1>{esc(a["title"])}</h1>{meta}{body}{extra}</article>'
                      f'<script type="application/ld+json">{ld}</script>',
                      crumbs=[(a["nav"], f'/{a["slug"]}/')], lastmod=max(a.get("published", ""), self.cfg["facts_checked_on"]))

    def build_status(self):
        tl = sorted(self.timeline, key=lambda t: t["date"], reverse=True)
        items = "".join(
            f'<li class="tl-{"plan" if t["label"] == "予定" else "done"}">'
            f'<time>{esc(t.get("date_text") or jdate(t["date"]))}</time><span class="label">{esc(t["label"])}</span>'
            f'<h3>{esc(t["title"])}</h3><p>{esc(t["body"])}</p>'
            + (f'<p class="small"><a href="{esc(t["source"])}" rel="noopener">出典：こども家庭庁</a></p>' if t.get("source") else "")
            + '</li>' for t in tl)
        det = sorted(self.detected, key=lambda d: d["detected_at"], reverse=True)[:30]
        if det:
            rows = []
            for d in det:
                links = "".join(f'<li><a href="{esc(l["href"])}" rel="noopener">{esc(l["text"] or l["href"])}</a></li>'
                                for l in d.get("new_links", [])[:8])
                links = f'<ul>{links}</ul>' if links else ""
                rows.append(f'<li><time>{jdate(d["detected_at"])}</time>'
                            f'<a href="{esc(d["url"])}" rel="noopener">{esc(d["name"])}</a>に更新がありました。{links}</li>')
            det_html = f'<ul class="detected">{"".join(rows)}</ul>'
        else:
            det_html = '<p>自動確認を始めてから、まだ更新は見つかっていません。</p>'
        checked = self.last_checked()
        checked_html = f'<p class="meta">公式ページの最終確認：{jdate(checked)}（毎日自動で確認）</p>' if checked else ""
        lastmod = max([self.cfg["facts_checked_on"]] + [d["detected_at"][:10] for d in det])
        if self.has_data:
            summary = (f'<p class="lead">こども家庭庁が公表した認定事業者のうち、当サイトでは<strong>{len(self.businesses):,}件</strong>の事業所を掲載しています。'
                       f'<a href="{self.url("/area/")}">都道府県から探す</a></p>')
        else:
            summary = ('<p class="lead">2026年12月1日時点で、<strong>認定を受けた事業者はまだなく、一覧も公表されていません</strong>。'
                       'こども家庭庁は12月1日に、国のシステムを使わないあいだの進め方（代替方策の骨子）を公表しました。'
                       '一般の塾・習い事の認定申請は、新しいシステムが動き出す時期を目途に受付を始めるとされ、例として2028年4月が挙げられています。</p>')
        body = f"""<article>
<h1>こまもろう認定の最新状況</h1>
{checked_html}
{summary}
<h2>2026年12月1日の発表のポイント</h2>
<p>こども家庭庁は12月1日、国のシステムを当面使わないあいだの進め方をまとめた「代替方策（骨子）」を公表しました。保護者に関係するところを当サイトで整理すると、次のとおりです。</p>
<ul>
<li>法律の施行日（2026年12月25日）は変わりません。当面は、紙などを使って運用するとされています。</li>
<li>国は、新しいシステムを作り直す方針です。従事者の性犯罪歴を確認するための申請機能を先に作り、令和10年度（2028年度）の初めに動かすことを目指すとされています。</li>
<li>塾や習い事などの認定申請は、当面、自治体から事業を受ける条件として認定が必要な場合など、<strong>特別な事情があるときに限って個別に受け付ける</strong>とされています。</li>
<li>それ以外の一般の申請は、<strong>新しいシステムが動き出す時期を目途に受付を始める</strong>とされています。資料では、例として令和10年4月（2028年4月）が挙げられています。さらに早められないかは、検討を続けるとされています。</li>
<li>申請から認定までの期間は、もとの「1〜2か月」より長くなるとされています。どのくらい延びるかは示されていません。</li>
<li>認定までのあいだ、事業者には、子どもを性暴力から守る取り組みを進め、自社のウェブサイトなどで表明することが勧められています。</li>
</ul>
<p class="small">これは「骨子」の段階の資料で、細かい手続きは今後示されます。内容が変わる可能性があります。出典：<a href="https://www.cfa.go.jp/assets/contents/node/basic_page/field_ref_resources/4f4713c0-6de4-417c-a2aa-59a33ff8bdf6/b221165a/20261201_policies_child-safety_efforts_koseibouhou_system_03.pdf" rel="noopener">こども家庭庁「代替方策（骨子）」（2026年12月1日公表、PDF）</a></p>
<h2>これまでの動きと今後の予定</h2>
<ol class="timeline">{items}</ol>
<h2>いつ一覧が見られるようになるか</h2>
<p>認定事業者の一覧をいつ、どんな形で公表するかは、2026年12月1日の資料でも示されていません。</p>
<p>当面のあいだ認定を受けるのは、特別な事情がある一部の事業者に限られる見込みです。そのため、多くの塾や習い事が一覧に載り始めるのは、一般の申請受付が始まったあと、つまり2028年の春以降になる可能性が高い、というのが当サイトの見立てです。受付の時期が早まれば、その分早くなります。</p>
<h2>一覧が出るまでのあいだ、保護者にできること</h2>
<p>国は、認定までのあいだも、事業者が子どもを性暴力から守る取り組みを進め、自社のウェブサイトなどで表明することを勧めています。気になる教室のウェブサイトやお知らせに、取り組みが書かれているかを見てみてください。直接たずねるときの<a href="{self.url('/how-to-check/')}">質問の例はこちら</a>です。</p>
<h2>公式ページの更新記録（自動）</h2>
<p>当サイトは、こども家庭庁の関連ページを毎日自動で確認しています。更新を見つけた日を下に記録します。内容は各リンク先の公式ページでご確認ください。</p>
{det_html}
{self.guide_links()}
</article>"""
        self.page("/status/", "こまもろう認定の最新状況（認定はいつから？一覧の公表は？）",
                  "こまもろう認定（日本版DBS）の最新状況です。2026年12月1日に公表された代替方策（骨子）の内容、認定申請の受付時期、認定事業者一覧の公表見込みを、こども家庭庁の発表をもとに毎日確認してまとめています。",
                  body, crumbs=[("最新状況", "/status/")], lastmod=lastmod)

    def build_area(self):
        body = f"""<h1>都道府県から探す</h1>
{self.status_banner()}
<p>お住まいの都道府県を選んでください。都道府県のページから、ジャンルでしぼり込めます。</p>
{self.pref_links()}
<h2>ジャンルから探す</h2>
{self.genre_links()}"""
        self.page("/area/", "都道府県から探す",
                  "こども家庭庁の認定（こまもろう認定）を受けた塾・習い事・学童を、47都道府県から探せます。",
                  body, crumbs=[("都道府県から探す", "/area/")])

        for p in self.prefs:
            items = self.by_pref.get(p["slug"], [])
            listing = self.business_cards(items) if items else self.waiting_box(f'{p["name"]}の認定事業所')
            count = f'<p>{p["name"]}の認定事業所：<strong>{len(items):,}件</strong></p>' if self.has_data else ""
            ichiran = "一覧" if items else ""
            body = f"""<h1>{esc(p["name"])}のこまもろうマーク認定の塾・習い事{ichiran}</h1>
<p class="lead">{esc(p["name"])}で、こども家庭庁の認定（こども性暴力防止法にもとづく認定）を受けた塾・習い事・学童などを掲載するページです。</p>
{count}
<h2>ジャンルでしぼり込む</h2>
{self.genre_links(pref=p["slug"])}
<h2>{esc(p["name"])}の認定事業所</h2>
{listing}
{self.source_note()}
<h2>一覧が出るまでに、いま確かめられること</h2>
<p>通っている教室や検討中の教室には、認定を申請する予定があるか、先生の採用時にどんな確認をしているかを直接たずねることができます。<a href="{self.url('/how-to-check/')}">質問の例はこちら</a>をご覧ください。</p>
{self.guide_links()}"""
            self.page(f'/area/{p["slug"]}/', f'{p["name"]}のこまもろうマーク認定の塾・習い事{ichiran}',
                      f'{p["name"]}で、こども家庭庁の認定（こまもろう認定・日本版DBS）を受けた塾・習い事・学童を探せます。ジャンル別のしぼり込みと、認定の確かめ方も案内します。',
                      body, crumbs=[("都道府県から探す", "/area/"), (p["name"], f'/area/{p["slug"]}/')])

            for g in self.genres:
                items = self.by_combo.get((p["slug"], g["slug"]), [])
                what = f'{p["name"]}の{g["name"]}'
                listing = self.business_cards(items) if items else self.waiting_box(f'{what}の認定事業所')
                count = f'<p>掲載：<strong>{len(items):,}件</strong></p>' if self.has_data else ""
                body = f"""<h1>{esc(what)}｜こまもろうマーク認定{"一覧" if items else ""}</h1>
<p class="lead">{esc(p["name"])}で、こども家庭庁の認定を受けた「{esc(g["name"])}」を掲載するページです。</p>
{count}
{listing}
{self.source_note()}
<h2>このジャンルに含まれるもの</h2>
<p>{esc(g["examples"])}。法律上の区分は{esc(g["law"])}です。</p>
<h2>{esc(p["name"])}のほかのジャンル</h2>
{self.genre_links(pref=p["slug"], current=g["slug"])}
<p><a href="{self.url(f'/genre/{g["slug"]}/')}">「{esc(g["name"])}」をほかの都道府県で探す</a></p>
{self.guide_links()}"""
                index = bool(items) or self.cfg.get("index_empty_combo_pages", False)
                self.page(f'/area/{p["slug"]}/{g["slug"]}/', f'{what}｜こまもろうマーク認定{"一覧" if items else ""}',
                          f'{what}で、こども家庭庁の認定（こまもろう認定・日本版DBS）を受けた事業所を探せます。',
                          body, index=index,
                          crumbs=[("都道府県から探す", "/area/"), (p["name"], f'/area/{p["slug"]}/'),
                                  (g["name"], f'/area/{p["slug"]}/{g["slug"]}/')])

    def build_genres(self):
        for g in self.genres:
            n = len(self.by_genre.get(g["slug"], []))
            count = f'<p>全国の掲載：<strong>{n:,}件</strong></p>' if self.has_data else ""
            cond = ""
            if g["law"].startswith("3号"):
                cond = (f'<h2>認定を受けられる条件</h2><p>習い事（民間教育事業）は、6か月以上の継続、対面での指導、事業者が用意した場所での指導、'
                        f'教える人が3人以上、という条件をすべて満たす場合に認定の対象になります。先生が1人や2人の教室は、認定を申請できません。'
                        f'<a href="{self.url("/taisho/")}">くわしい条件を見る</a></p>')
            body = f"""<h1>こまもろうマーク認定の{esc(g["name"])}を探す</h1>
<p class="lead">こども家庭庁の認定を受けた「{esc(g["name"])}」を、都道府県から探せます。</p>
{self.status_banner()}
{count}
<h2>このジャンルに含まれるもの</h2>
<p>{esc(g["examples"])}。法律上の区分は{esc(g["law"])}です。</p>
{cond}
<h2>都道府県を選ぶ</h2>
{self.pref_links(genre=g["slug"])}
<h2>ほかのジャンル</h2>
{self.genre_links(current=g["slug"])}
{self.guide_links()}"""
            self.page(f'/genre/{g["slug"]}/', f'こまもろうマーク認定の{g["name"]}を探す',
                      f'こども家庭庁の認定（こまもろう認定・日本版DBS）を受けた{g["name"]}を、都道府県から探せます。{g["examples"]}が対象です。',
                      body, crumbs=[(g["name"], f'/genre/{g["slug"]}/')])

    def build_misc(self):
        arts = "".join(f'<li><a href="{self.url("/" + a["slug"] + "/")}">{esc(a["title"])}</a></li>' for a in self.articles)
        body = f"""<h1>サイトマップ</h1>
<h2>ガイド</h2><ul>{arts}<li><a href="{self.url('/status/')}">最新状況</a></li></ul>
<h2>ジャンル</h2>{self.genre_links()}
<h2>都道府県</h2>{self.pref_links()}"""
        self.page("/sitemap/", "サイトマップ", "このサイトのページ一覧です。", body, crumbs=[("サイトマップ", "/sitemap/")])
        self.page("/404.html", "ページが見つかりません", "お探しのページは見つかりませんでした。",
                  f'<h1>ページが見つかりません</h1><p><a href="{self.url("/")}">ホームへ戻る</a></p>', index=False)

        urls = "".join(f"<url><loc>{esc(self.base_url + p)}</loc><lastmod>{m}</lastmod></url>\n"
                       for p, m, idx in self.pages if idx)
        (DIST / "sitemap.xml").write_text(
            f'<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n{urls}</urlset>\n',
            encoding="utf-8")
        (DIST / "robots.txt").write_text(f"User-agent: *\nAllow: /\n\nSitemap: {self.base_url}/sitemap.xml\n", encoding="utf-8")
        (DIST / ".nojekyll").write_text("")

    def build(self):
        if DIST.exists():
            shutil.rmtree(DIST)
        DIST.mkdir()
        for f in (ROOT / "static").iterdir():
            shutil.copy(f, DIST / f.name)
        self.build_home()
        self.build_articles()
        self.build_status()
        self.build_area()
        self.build_genres()
        self.build_misc()
        indexed = sum(1 for p in self.pages if p[2])
        print(f"built {len(self.pages)} pages ({indexed} indexable), businesses={len(self.businesses)}, base={self.base_url}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--base-url", default=None, help="公開URL（例 https://komamorou.terasu.jpn.com）")
    Site(ap.parse_args().base_url).build()
