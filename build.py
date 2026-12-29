#!/usr/bin/env python3
"""Build the ChanaUnleashed static site from 9 podcast RSS feeds.

Stdlib only. Output: dist/
Config: SITE_URL env var (no trailing slash), e.g.
  SITE_URL=https://chanaunleashed.github.io/chanaunleashed-site python3 build.py
"""
import hashlib
import html
import json
import os
import re
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlparse

SITE_URL = os.environ.get(
    "SITE_URL", "https://chanaunleashed.github.io/chanaunleashed-site"
).rstrip("/")
OUT = Path(__file__).parent / "dist"
LINKTREE = "https://linktr.ee/chanaunleashed"
ITUNES = "{http://www.itunes.com/dtds/podcast-1.0.dtd}"
DISCLOSURE = (
    "Some links on this site are affiliate links. If you buy through them, "
    "ChanaUnleashed may earn a small commission at no extra cost to you. "
    "We only recommend products our episodes honestly teach about."
)

CSS = """
:root{--bg:#0d0b08;--card:#1a160f;--card2:#221c12;--text:#f5efe3;--muted:#c9b995;
--gold:#d4a72c;--gold2:#f2c94c;--border:#3a2f1a}
*{box-sizing:border-box;margin:0;padding:0}
body{font-family:system-ui,-apple-system,"Segoe UI",sans-serif;background:var(--bg);
color:var(--text);line-height:1.65}
a{color:var(--gold2)}
a:focus-visible{outline:3px solid var(--gold2);outline-offset:2px}
header{border-bottom:1px solid var(--border);background:#120e07}
.bar{max-width:1100px;margin:0 auto;padding:1rem 1.25rem;display:flex;flex-wrap:wrap;
gap:.75rem;justify-content:space-between;align-items:center}
.brand{font-weight:900;font-size:1.35rem;color:var(--gold2);text-decoration:none;letter-spacing:.02em}
nav a{margin-left:1.25rem;color:var(--muted);text-decoration:none;font-weight:600}
nav a:hover{color:var(--text)}
main{max-width:1100px;margin:0 auto;padding:2.25rem 1.25rem 3rem}
h1{font-size:clamp(1.8rem,5vw,2.6rem);line-height:1.15;margin-bottom:.6rem}
h2{font-size:1.45rem;margin:2.25rem 0 1rem;color:var(--gold2)}
.subtitle{color:var(--muted);max-width:760px;margin-bottom:1.75rem}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(240px,1fr));gap:1.1rem}
.card{background:var(--card);border:1px solid var(--border);border-radius:14px;
padding:1rem;display:flex;flex-direction:column;gap:.6rem;text-decoration:none;color:var(--text)}
.card:hover{border-color:var(--gold)}
.cover{width:100%;aspect-ratio:1/1;object-fit:cover;border-radius:10px;background:#000}
.card-title{font-weight:800;font-size:1.02rem;line-height:1.3}
.card-meta{font-size:.88rem;color:var(--muted)}
.ep-list{display:flex;flex-direction:column;gap:.65rem}
.ep-item{background:var(--card);border:1px solid var(--border);border-radius:12px;
padding:.9rem 1.1rem;display:flex;justify-content:space-between;gap:1rem;
text-decoration:none;color:var(--text)}
.ep-item:hover{border-color:var(--gold)}
.ep-date{color:var(--muted);font-size:.88rem;white-space:nowrap}
.hero{display:grid;grid-template-columns:minmax(180px,300px) 1fr;gap:1.75rem;align-items:start}
@media(max-width:640px){.hero{grid-template-columns:1fr}.ep-item{flex-direction:column;gap:.2rem}}
audio{width:100%;margin:1.25rem 0}
.notes{max-width:760px;color:#e9e0cd}
.notes p{margin:0 0 1rem}
.notes ul,.notes ol{margin:0 0 1rem 1.4rem}
.back{color:var(--muted);text-decoration:none;display:inline-block;margin-bottom:1.1rem}
.btn{display:inline-block;background:var(--gold);color:#171106;font-weight:800;
padding:.65rem 1.3rem;border-radius:10px;text-decoration:none}
.disclosure{background:var(--card2);border:1px solid var(--border);border-radius:12px;
padding:1rem 1.15rem;max-width:760px;margin:1.5rem 0;color:var(--muted);font-size:.93rem}
footer{border-top:1px solid var(--border);color:var(--muted);font-size:.88rem;
padding:2rem 1.25rem;text-align:center}
footer p{max-width:820px;margin:0 auto .6rem}
"""

ALLOWED_TAGS = {"p", "br", "a", "strong", "b", "em", "i", "ul", "ol", "li", "blockquote"}
URL_RE = re.compile(r"(https?://[^\s<\"')]+)")


def is_amazon(url):
    host = (urlparse(url).hostname or "").lower()
    return (
        host == "link.amazon"
        or host == "amzn.to"
        or host == "a.co"
        or "amazon." in host
    )


def link_attrs(url):
    if is_amazon(url):
        return ' target="_blank" rel="sponsored nofollow noopener"'
    return ' target="_blank" rel="noopener"'


def linkify(escaped_text):
    def repl(m):
        url = m.group(1)
        trail = ""
        while url and url[-1] in ".,;:!?":
            trail = url[-1] + trail
            url = url[:-1]
        return f'<a href="{url}"{link_attrs(html.unescape(url))}>{url}</a>{trail}'

    return URL_RE.sub(repl, escaped_text)


class Sanitizer(HTMLParser):
    """Keep a small safe tag set; drop everything else, keep its text."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out = []
        self.in_link = False

    def handle_starttag(self, tag, attrs):
        if tag == "br":
            self.out.append("<br>")
        elif tag == "a":
            href = dict(attrs).get("href", "")
            if href.startswith(("https://", "http://")):
                self.out.append(f'<a href="{html.escape(href, quote=True)}"{link_attrs(href)}>')
                self.in_link = True
            else:
                self.in_link = False
        elif tag in ALLOWED_TAGS:
            self.out.append(f"<{tag}>")

    def handle_endtag(self, tag):
        if tag == "a" and self.in_link:
            self.out.append("</a>")
            self.in_link = False
        elif tag in ALLOWED_TAGS and tag != "br":
            self.out.append(f"</{tag}>")

    def handle_data(self, data):
        text = html.escape(data)
        self.out.append(text if self.in_link else linkify(text))


def sanitize(raw):
    if not raw:
        return ""
    # RSS descriptions are often entity-escaped HTML; unescape once if needed.
    if "&lt;" in raw and "<p" not in raw:
        raw = html.unescape(raw)
    if "<" not in raw:
        paras = [p.strip() for p in re.split(r"\n\s*\n", raw) if p.strip()]
        return "".join(f"<p>{linkify(html.escape(p))}</p>" for p in paras)
    s = Sanitizer()
    s.feed(raw)
    result = "".join(s.out).strip()
    if "<p" not in result:
        result = f"<p>{result}</p>"
    return result


def plain_text(raw, limit=300):
    text = re.sub(r"<[^>]+>", " ", html.unescape(raw or ""))
    text = re.sub(r"\s+", " ", text).strip()
    return text[:limit].rsplit(" ", 1)[0] if len(text) > limit else text


def slugify(text):
    text = text.lower().replace("'", "").replace("\u2019", "")
    text = re.sub(r"[^a-z0-9]+", "-", text).strip("-")
    return text[:70].strip("-")


def unique_slug(title, guid, date_iso, used):
    base = slugify(title)
    if len(base) < 3:  # non-Latin / very short titles
        digest = hashlib.sha1((guid or title).encode("utf-8")).hexdigest()[:8]
        base = f"episode-{date_iso[:10] if date_iso else 'undated'}-{digest}"
    slug, n = base, 2
    while slug in used:
        slug = f"{base}-{n}"
        n += 1
    used.add(slug)
    return slug


def shell(title, description, path, body, og_image="", json_ld=None):
    canonical = f"{SITE_URL}/{path}" if path else f"{SITE_URL}/"
    depth = path.count("/") if path else 0
    root = "../" * depth if depth else "./"
    og = f'<meta property="og:image" content="{html.escape(og_image, quote=True)}">' if og_image else ""
    ld = ""
    if json_ld:
        ld = f'<script type="application/ld+json">{json.dumps(json_ld, ensure_ascii=False)}</script>'
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>{html.escape(title)} | ChanaUnleashed</title>
<meta name="description" content="{html.escape(description, quote=True)}">
<link rel="canonical" href="{html.escape(canonical, quote=True)}">
<meta property="og:type" content="website">
<meta property="og:site_name" content="ChanaUnleashed">
<meta property="og:title" content="{html.escape(title, quote=True)}">
<meta property="og:description" content="{html.escape(description, quote=True)}">
<meta property="og:url" content="{html.escape(canonical, quote=True)}">
{og}
{ld}
<style>{CSS}</style>
</head>
<body>
<header><div class="bar">
<a class="brand" href="{root}index.html">ChanaUnleashed</a>
<nav aria-label="Main">
<a href="{root}index.html">Podcasts</a>
<a href="{root}music.html">Music</a>
<a href="{root}about.html">About</a>
<a href="{LINKTREE}" target="_blank" rel="noopener">All Links</a>
</nav></div></header>
<main>
{body}
</main>
<footer>
<p>{html.escape(DISCLOSURE)}</p>
<p>&copy; {datetime.now(timezone.utc).year} ChanaUnleashed &middot; Podcasts for your day and your night &middot;
<a href="{LINKTREE}" target="_blank" rel="noopener">linktr.ee/chanaunleashed</a></p>
</footer>
</body>
</html>
"""


def fetch(url):
    req = urllib.request.Request(url, headers={"User-Agent": "ChanaUnleashedSiteBuilder/1.0"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        return ET.fromstring(resp.read())


def child_text(elem, tag):
    node = elem.find(tag)
    return node.text.strip() if node is not None and node.text else ""


def parse_date(raw):
    try:
        dt = parsedate_to_datetime(raw)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except Exception:
        return None


def build():
    feeds = json.loads((Path(__file__).parent / "feeds.json").read_text(encoding="utf-8"))
    if OUT.exists():
        for old in sorted(OUT.rglob("*"), reverse=True):
            if old.is_file():
                old.unlink()
            elif old.is_dir():
                try:
                    old.rmdir()
                except OSError:
                    pass
    OUT.mkdir(parents=True, exist_ok=True)

    sitemap = ["", "music.html", "about.html"]
    show_cards = []
    latest = []
    report = {}

    for show in feeds:
        slug, title = show["slug"], show["title"]
        show_dir = OUT / "shows" / slug
        show_dir.mkdir(parents=True, exist_ok=True)
        cover, episodes, error = "", [], ""
        try:
            channel = fetch(show["rss"]).find("channel")
            img = channel.find(f"{ITUNES}image")
            if img is not None:
                cover = img.attrib.get("href", "")
            if not cover:
                cover = child_text(channel, "image/url")
            used = set()
            for item in channel.findall("item"):
                ep_title = child_text(item, "title") or "Untitled episode"
                raw_desc = child_text(item, "description")
                dt = parse_date(child_text(item, "pubDate"))
                date_iso = dt.date().isoformat() if dt else ""
                date_label = dt.strftime("%d %b %Y") if dt else ""
                enc = item.find("enclosure")
                audio = enc.attrib.get("url", "") if enc is not None else ""
                ep_img = item.find(f"{ITUNES}image")
                ep_cover = ep_img.attrib.get("href", "") if ep_img is not None else cover
                ep_slug = unique_slug(ep_title, child_text(item, "guid"), date_iso, used)
                ep = {
                    "title": ep_title, "slug": ep_slug, "date_iso": date_iso,
                    "date_label": date_label, "dt": dt, "audio": audio,
                    "cover": ep_cover or cover, "desc_html": sanitize(raw_desc),
                    "desc_plain": plain_text(raw_desc),
                    "duration": child_text(item, f"{ITUNES}duration"),
                    "show_slug": slug, "show_title": title,
                }
                episodes.append(ep)
                latest.append(ep)
        except Exception as exc:  # keep building other shows
            error = f"{type(exc).__name__}: {exc}"
            print(f"WARNING feed failed {slug}: {error}")

        episodes.sort(key=lambda e: e["dt"] or datetime.min.replace(tzinfo=timezone.utc), reverse=True)
        report[slug] = {"episodes": len(episodes), "error": error}

        for ep in episodes:
            path = f"shows/{slug}/{ep['slug']}.html"
            sitemap.append(path)
            player = (
                f'<audio controls preload="none" src="{html.escape(ep["audio"], quote=True)}"></audio>'
                if ep["audio"] else ""
            )
            cover_tag = (
                f'<img class="cover" src="{html.escape(ep["cover"], quote=True)}" '
                f'alt="{html.escape(title, quote=True)} cover art" loading="lazy">'
                if ep["cover"] else ""
            )
            disclosure_box = (
                f'<div class="disclosure"><strong>Affiliate disclosure:</strong> {html.escape(DISCLOSURE)}</div>'
                if slug == "fat-loss-healthy-food-and-fasting" else ""
            )
            meta_bits = " &middot; ".join(
                b for b in [html.escape(ep["date_label"]), html.escape(ep["duration"])] if b
            )
            body = f"""
<a class="back" href="index.html">&larr; {html.escape(title)}</a>
<div class="hero"><div>{cover_tag}</div><div>
<h1>{html.escape(ep['title'])}</h1>
<p class="subtitle">{html.escape(title)}{' &middot; ' + meta_bits if meta_bits else ''}</p>
{player}
</div></div>
{disclosure_box}
<div class="notes">{ep['desc_html']}</div>
<p style="margin-top:2rem"><a class="btn" href="{LINKTREE}" target="_blank" rel="noopener">Follow ChanaUnleashed everywhere</a></p>
"""
            json_ld = {
                "@context": "https://schema.org",
                "@type": "PodcastEpisode",
                "name": ep["title"],
                "description": ep["desc_plain"],
                "url": f"{SITE_URL}/{path}",
                "datePublished": ep["date_iso"],
                "partOfSeries": {"@type": "PodcastSeries", "name": title},
                "author": {"@type": "Person", "name": "ChanaUnleashed"},
            }
            if ep["audio"]:
                json_ld["associatedMedia"] = {"@type": "MediaObject", "contentUrl": ep["audio"]}
            if ep["cover"]:
                json_ld["image"] = ep["cover"]
            (show_dir / f"{ep['slug']}.html").write_text(
                shell(ep["title"], ep["desc_plain"] or show["description"], path, body,
                      og_image=ep["cover"], json_ld=json_ld),
                encoding="utf-8",
            )

        sitemap.append(f"shows/{slug}/index.html")
        rows = "".join(
            f'<a class="ep-item" href="{ep["slug"]}.html"><span>{html.escape(ep["title"])}</span>'
            f'<span class="ep-date">{html.escape(ep["date_label"])}</span></a>'
            for ep in episodes
        ) or '<p class="subtitle">Episodes are being synced. Please check back soon.</p>'
        show_body = f"""
<a class="back" href="../../index.html">&larr; All podcasts</a>
<h1>{html.escape(title)}</h1>
<p class="subtitle">{html.escape(show['description'])}<br>{len(episodes)} episodes</p>
<div class="ep-list">{rows}</div>
"""
        (show_dir / "index.html").write_text(
            shell(title, show["description"], f"shows/{slug}/index.html", show_body, og_image=cover),
            encoding="utf-8",
        )
        cover_tag = (
            f'<img class="cover" src="{html.escape(cover, quote=True)}" '
            f'alt="{html.escape(title, quote=True)} cover art" loading="lazy">' if cover else ""
        )
        show_cards.append(f"""
<a class="card" href="shows/{slug}/index.html">{cover_tag}
<span class="card-title">{html.escape(title)}</span>
<span class="card-meta">{html.escape(show['description'])}</span>
<span class="card-meta">{len(episodes)} episodes</span></a>""")

    latest.sort(key=lambda e: e["dt"] or datetime.min.replace(tzinfo=timezone.utc), reverse=True)
    latest_rows = "".join(
        f'<a class="ep-item" href="shows/{ep["show_slug"]}/{ep["slug"]}.html">'
        f'<span>{html.escape(ep["title"])}<br><span class="card-meta">{html.escape(ep["show_title"])}</span></span>'
        f'<span class="ep-date">{html.escape(ep["date_label"])}</span></a>'
        for ep in latest[:12]
    )
    home_body = f"""
<h1>Podcasts for your day and your night</h1>
<p class="subtitle">Nine original ChanaUnleashed shows: health, sleep, mystery, psychology,
wonders, money, Buddhism, friendly company, and personal safety. Every episode has its own
page here, updated automatically.</p>
<div class="grid">{''.join(show_cards)}</div>
<h2>Latest episodes</h2>
<div class="ep-list">{latest_rows}</div>
<p style="margin-top:2rem"><a class="btn" href="{LINKTREE}" target="_blank" rel="noopener">All ChanaUnleashed links</a></p>
"""
    (OUT / "index.html").write_text(
        shell("ChanaUnleashed Podcast Network",
              "Nine original podcasts by ChanaUnleashed: health, sleep, mystery, psychology, wonders, money, Buddhism, company and safety.",
              "", home_body),
        encoding="utf-8",
    )

    music_body = """
<h1>Music</h1>
<p class="subtitle">Original instrumental music by ChanaUnleashed — lo-fi, ambient and piano
for study, calm evenings and sleep. New releases are announced on our social pages first.</p>
<p><a class="btn" href="https://linktr.ee/chanaunleashed" target="_blank" rel="noopener">Follow for music releases</a></p>
"""
    (OUT / "music.html").write_text(
        shell("Music", "Original lo-fi, ambient and piano instrumental music by ChanaUnleashed.",
              "music.html", music_body),
        encoding="utf-8",
    )

    about_body = """
<h1>About ChanaUnleashed</h1>
<p class="notes">Podcaster, entrepreneur &amp; creator covering health, sleep, mystery,
psychology, wonders, money &amp; Buddhism, daily media, and original lo-fi &amp; ambient music.</p>
<p class="notes" style="margin-top:1rem">Podcasts for your day and your night — nine shows,
made with care, spreading to listeners all over the world.</p>
<p style="margin-top:1.75rem"><a class="btn" href="https://linktr.ee/chanaunleashed" target="_blank" rel="noopener">All Links</a></p>
"""
    (OUT / "about.html").write_text(
        shell("About", "Podcaster, entrepreneur and creator covering health, sleep, mystery, psychology, wonders, money and Buddhism.",
              "about.html", about_body),
        encoding="utf-8",
    )

    urls = "".join(
        f"  <url><loc>{html.escape(SITE_URL + '/' + p if p else SITE_URL + '/')}</loc></url>\n"
        for p in sitemap
    )
    (OUT / "sitemap.xml").write_text(
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
        f"{urls}</urlset>\n",
        encoding="utf-8",
    )
    (OUT / "robots.txt").write_text(
        f"User-agent: *\nAllow: /\nSitemap: {SITE_URL}/sitemap.xml\n", encoding="utf-8"
    )
    total = sum(v["episodes"] for v in report.values())
    print(json.dumps({"site_url": SITE_URL, "shows": report, "total_episodes": total}, indent=2))


if __name__ == "__main__":
    build()
