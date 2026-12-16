"""Build a portable static site from reviewed Markdown and release descriptors."""
import json
import math
import os
import re
import shutil
from html import escape
from pathlib import Path
from markdown_it import MarkdownIt


def render(path):
    source = path.read_text("utf8")
    if re.search(r"(?i)file:|[A-Z]:[\\/]|\.agents-home|task-context|\[!agent-", source.replace("https://", "")):
        raise ValueError(f"Local reference in {path}")
    return MarkdownIt("commonmark", {"html": False}).enable("table").render(source)


def artwork():
    bars = []
    for i in range(100):
        level = abs(math.sin(i*.25)*math.cos(i*.071))**.72
        h = 2 + level * (52 + 34*abs(math.sin(i*2.6)))
        bars.append(f'<path d="M{i*5+2} {50-h/2:.1f}v{h:.1f}"/>')
    return '<svg aria-hidden="true" viewBox="0 0 500 100">' + "".join(bars) + '</svg>'


def build(root, out, repo=None):
    repo = repo or (root/"assets/repository.txt").read_text().strip()
    if not re.fullmatch(r"[\w.-]+/[\w.-]+", repo):
        raise ValueError("Invalid GitHub repository")
    github = "https://github.com/" + repo
    out.mkdir(exist_ok=True)
    shutil.copyfile(Path(__file__).with_name("site.css"), out/"site.css")

    def page(filename, title, content):
        html = f"""<!doctype html>
<html lang="ru"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{escape(title)} · Кадр</title><link rel="stylesheet" href="site.css"></head>
<body><header><nav><a class="logo" href="index.html"><i>▶</i> Кадр</a>
<a href="{github}">GitHub ↗</a></nav></header><main>{content}</main>
<footer><span>Кадр · Windows x64</span><a href="{github}/releases">Все выпуски ↗</a></footer></body></html>"""
        (out/filename).write_text(html, "utf8")

    cards = []
    records = [(json.loads(p.read_text("utf8")), p.parent) for p in (root/"assets").glob("*/release.json")]
    for meta, folder in sorted(records, key=lambda pair: pair[0]["order"]):
        name = folder.name + ".html"
        title, summary, tag = (escape(meta[k]) for k in ("title", "summary", "tag"))
        links = []
        for file in meta["files"]:
            asset, size, digest = file["name"], file["size"], file["sha256"]
            if not re.fullmatch(r"[\w.-]+", asset) or not re.fullmatch("[a-f0-9]{64}", digest):
                raise ValueError(asset)
            url = f"{github}/releases/download/{tag}/{asset}"
            weight = f"{size/1e6:.1f} МБ" if size >= 1000000 else f"{size/1000:.1f} КБ"
            links.append(f'<section><a href="{url}">↓ {asset}</a> · {weight}<small>SHA-256</small><code>{digest}</code></section>')
        cards.append(f'<a class="entry" href="{name}"><b>{title} ↗</b><span>{summary}</span></a>')
        page(name, title, '<a href="index.html">← Все компоненты</a><article>' +
             render(folder/"README.md") + '</article><h2>Скачать</h2>' + "".join(links) +
             f'<a href="{github}/releases/tag/{tag}">Выпуск {tag} ↗</a>')
    intro = render(root/"docs/README.md")
    if cards:
        first, sep, rest = intro.partition("<h2>")
        intro = first + "<h2>Пакеты и примеры</h2>" + "".join(cards) + sep + rest
    page("index.html", "Аудиоперевод видео", artwork() + intro)


if __name__ == "__main__":
    build(Path.cwd(), Path("_site"), os.getenv("GITHUB_REPOSITORY"))
