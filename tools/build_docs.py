"""Build the public documentation with relative links for GitHub Pages."""
import json
import math
import os
import posixpath
import re
import shutil
from html import escape
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit, urlunsplit
from urllib.request import urlopen

from markdown_it import MarkdownIt


def check(source, path):
    # Only the documented Windows examples may contain drive letters.
    sample = re.sub(r"C:/Media/|D:\\Kadr(?:Test|Data|Release)\b|C:\\Program Files\\Inno Setup 7\\", "", source)
    if re.search(r"(?i)file:/|(?<!\w)[a-z]:[\\/]|\.agents(?:-home)?\b|task-context|\[!agent-|"
                 r"AGENTS\.md|\.codex\b|otus-ai-architect|nextcloud|/Users/|\\Users\\", sample):
        raise ValueError(f"Local reference in {path}")


def external(url):
    return url.startswith("https://") or re.fullmatch(r"http://127\.0\.0\.1:13000(?:/d/kadr-[a-z-]+)?", url)


class Links(HTMLParser):
    """Validate rendered links, including navigation and cross-page anchors."""

    def __init__(self, path, pages, anchors):
        super().__init__()
        self.path, self.pages, self.anchors = path, pages, anchors
        self.destinations = set()

    def handle_starttag(self, tag, attrs):
        for key, url in attrs:
            if key not in ("href", "src") or external(url):
                continue
            parts = urlsplit(url)
            dest = posixpath.normpath(posixpath.join(posixpath.dirname(self.path), unquote(parts.path))) if parts.path else self.path
            if (parts.scheme or parts.netloc or dest not in self.pages or
                    (parts.fragment and unquote(parts.fragment) not in self.anchors.get(dest, set()))):
                raise ValueError(f"{self.path}: unknown link {url}")
            self.destinations.add(dest)


def relative(page, target):
    return quote(posixpath.relpath(target, posixpath.dirname(page) or "."))


def rewrite(root, source, target, routes, github):
    if external(target):
        return target
    parts = urlsplit(target)
    path = unquote(parts.path)
    if parts.scheme or parts.netloc or "\\" in path or path.startswith("/"):
        raise ValueError(f"{source}: unexpected URL {target}")
    resolved = (source.parent / path).resolve() if path else source
    if not resolved.is_relative_to(root) or not resolved.exists():
        raise ValueError(f"{source}: missing or private link {target}")
    if resolved.is_dir() and resolved / "README.md" in routes:
        resolved /= "README.md"
    if resolved in routes:
        href = relative(routes[source], routes[resolved]) if path else ""
    else:
        name = resolved.relative_to(root).as_posix()
        if name != "LICENSE" and not name.startswith(("src/", "infra/", "assets/", ".github/workflows/")):
            raise ValueError(f"{source}: unpublished link {target}")
        kind = "tree" if resolved.is_dir() else "blob"
        href = f"{github}/{kind}/main/{quote(name)}"
    return urlunsplit(("", "", href, parts.query, parts.fragment))


def render(source, root, routes, github):
    raw = source.read_text("utf-8-sig")
    check(raw, source)
    raw = re.sub(r"\A---\n.*?\n---\n", "", raw, count=1, flags=re.S)
    md = MarkdownIt("commonmark", {"html": False}).enable("table")
    tokens = md.parse(raw)
    anchors, toc = set(), []
    title = ""
    for i, token in enumerate(tokens):
        if token.type == "heading_open":
            text = "".join(x.content for x in tokens[i+1].children if x.type in ("text", "code_inline"))
            base = re.sub(r"[^\w\- ]", "", text.lower()).replace(" ", "-")
            slug, n = base, 0
            while slug in anchors:
                n += 1
                slug = f"{base}-{n}"
            token.attrSet("id", slug)
            anchors.add(slug)
            if token.tag == "h1":
                title = text
            if token.tag == "h2":
                toc.append(f'<a href="#{escape(slug)}">{escape(text)}</a>')
        for child in token.children or []:
            if child.type in ("link_open", "image"):
                key = "href" if child.type == "link_open" else "src"
                child.attrSet(key, rewrite(root, source, child.attrGet(key), routes, github))
    body = md.renderer.render(tokens, md.options, {})
    body = body.replace("<table>", '<div class="scroll" tabindex="0"><table>').replace("</table>", "</table></div>")
    return title, body, anchors, "".join(toc)


def verify_release(repo, meta):
    url = f'https://api.github.com/repos/{repo}/releases/tags/{meta["tag"]}'
    with urlopen(url, timeout=30) as response:
        release = json.load(response)
    assets = {asset["name"]: asset for asset in release["assets"]}
    for item in meta["files"]:
        actual = assets.get(item["name"])
        if (not actual or actual["state"] != "uploaded" or actual["size"] != item["size"]
                or actual["digest"] != "sha256:" + item["sha256"]):
            raise ValueError(f"Unverified public asset: {item['name']}")


def windows_release(root, repo, verify=False):
    manifest = root / "infra/setup/release.json"
    if not manifest.is_file():
        return None
    meta = json.loads(manifest.read_text("utf8"))
    tag = meta["tag"]
    files = meta["files"]
    if (not re.fullmatch(r"v\d+\.\d+\.\d+", tag) or
            [f["name"] for f in files] != ["KadrSetup.exe", "KadrSetup.exe.sha256"] or
            any(not re.fullmatch("[a-f0-9]{64}", f["sha256"]) or
                type(f["size"]) is not int or f["size"] < 1 for f in files)):
        raise ValueError("Invalid Windows release")
    if verify:
        verify_release(repo, meta)
    base = f"https://github.com/{repo}/releases/download/{tag}/"
    return tag, base + files[0]["name"], base + files[1]["name"]


def update_readme(root, repo):
    """Refresh GitHub Markdown references when the repository or release changes."""
    if not re.fullmatch(r"[\w.-]+/[\w.-]+", repo):
        raise ValueError("Invalid GitHub repository")
    owner, project = repo.split("/")
    _, setup, checksum = windows_release(root, repo)
    path = root / "README.md"
    source = re.sub(r"(?m)^\[(?:setup|checksum|site)\]: .*\n?", "", path.read_text("utf8"))
    refs = f"[site]: https://{owner}.github.io/{project}/\n[setup]: {setup}\n[checksum]: {checksum}\n"
    path.write_text(source.rstrip() + "\n\n" + refs, encoding="utf8", newline="\n")


def artwork():
    bars = []
    for i in range(100):
        level = abs(math.sin(i*.25)*math.cos(i*.071))**.72
        h = 2 + level * (52 + 34*abs(math.sin(i*2.6)))
        bars.append(f'<path d="M{i*5+2} {50-h/2:.1f}v{h:.1f}"/>')
    return '<svg aria-hidden="true" viewBox="0 0 500 100">' + "".join(bars) + '</svg>'


def build(root, out, repo=None, verify=False):
    root = root.resolve()
    repo = repo or (root/"assets/repository.txt").read_text().strip()
    if not re.fullmatch(r"[\w.-]+/[\w.-]+", repo):
        raise ValueError("Invalid GitHub repository")
    github = "https://github.com/" + repo
    windows = windows_release(root, repo, verify)
    docs = root / "docs"
    routes = {}
    for pattern in ("*.md", "adr/*.md", "api-reference/*.md", "images/*.svg", "images/*.mmd"):
        for path in sorted(docs.glob(pattern)):
            name = path.relative_to(docs)
            if path.suffix == ".md":
                name = name.with_name("index.html") if name.name == "README.md" else name.with_suffix(".html")
            routes[path] = name.as_posix()
    for source, name in {
        "infra/README.md": "install.html", "infra/setup/README.md": "setup.html",
        "infra/observability/README.md": "monitoring.html", "src/README.md": "source.html",
        "src/lab/README.md": "lab.html",
    }.items():
        if (root/source).is_file():
            routes[root/source] = name

    records = [(json.loads(p.read_text("utf8")), p.parent) for p in (root/"assets").glob("*/release.json")]
    for _, folder in records:
        routes[folder/"README.md"] = folder.name + ".html"
    static = ("site.css", "theme.js")
    pages = {*static, "packages.html", *routes.values()}
    if len(pages) != len(routes) + len(static) + 1:
        raise ValueError("Duplicate output name")
    if out.is_symlink():
        raise ValueError("Unexpected output link")
    out.mkdir(exist_ok=True)
    for path in out.rglob("*"):
        if path.is_symlink() or (path.is_file() and path.relative_to(out).as_posix() not in pages):
            raise ValueError(f"Unexpected file in site output: {path}")
    for file in static:
        shutil.copyfile(Path(__file__).with_name(file), out/file)
    anchors = {}
    navigation = [("install.html", "Установка"), ("architecture.html", "Архитектура"),
                  ("api-reference/index.html", "API"), ("load-report.html", "Испытания"),
                  ("packages.html", "Пакеты")]

    def page(filename, title, body, toc=""):
        def url(dest):
            return relative(filename, dest)
        menu = "".join(f'<a href="{url(dest)}">{label}</a>' for dest, label in navigation if dest in pages)
        sidebar = ""
        if windows and filename in {"index.html", "install.html", "setup.html"}:
            version, setup, checksum = windows
            download = (f'<div class="download"><a href="{setup}">↓ Скачать KadrSetup.exe</a>'
                        f'<span>Windows x64 · {version}</span><a href="{checksum}">SHA-256</a></div>')
            body = body.replace("</h1>", "</h1>" + download, 1)
        if filename == "index.html":
            title = "Аудиоперевод видео"
            intro, separator, rest = body.partition("<h2")
            body = '<div class="hero">' + artwork() + intro + '</div>' + separator + rest
        else:
            sidebar = f'<aside><a href="{url("index.html")}">← Все документы</a>{toc}</aside>'
        html = f"""<!doctype html>
<html lang="ru"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<script src="{url('theme.js')}"></script>
<title>{escape(title)} · Кадр</title><link rel="stylesheet" href="{url('site.css')}"></head>
<body><header><nav><a class="logo" href="{url('index.html')}"><i>▶</i> Кадр</a>{menu}
<a class="github" href="{github}">GitHub ↗</a>
<select hidden id="theme" aria-label="Тема оформления">
<option value="system">Как в системе</option><option value="light">Светлая</option><option value="dark">Тёмная</option>
</select></nav></header><main>{sidebar}<article>{body}</article></main>
<footer><span>Кадр · Windows x64</span><a href="{github}/releases">Все выпуски ↗</a></footer></body></html>"""
        dest = out / filename
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(html, "utf8")

    for source, filename in routes.items():
        if source.is_symlink() or not source.resolve().is_relative_to(root):
            raise ValueError(source)
        if source.suffix != ".md":
            data = source.read_text("utf-8-sig")
            check(data, source)
            if re.search(r"(?i)<(?:script|foreignObject)\b|\bon\w+\s*=|(?:href|src)\s*=\s*['\"](?!#)", data):
                raise ValueError(f"Active content in {source}")
            (out/filename).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, out/filename)
        elif not source.is_relative_to(root/"assets"):
            title, body, anchors[filename], toc = render(source, root, routes, github)
            page(filename, title, body, toc)

    cards = []
    for meta, folder in sorted(records, key=lambda pair: pair[0]["order"]):
        for field in ("title", "summary", "tag"):
            check(meta[field], folder)
        if not re.fullmatch(r"[a-zA-Z0-9_.-]+", meta["tag"]):
            raise ValueError(folder)
        if verify:
            verify_release(repo, meta)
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
        _, body, anchors[name], _ = render(folder/"README.md", root, routes, github)
        page(name, title, '<a href="packages.html">← Все пакеты</a>' + body +
             '<h2>Файлы выпуска</h2>' + "".join(links) +
             f'<a href="{github}/releases/tag/{tag}">Выпуск {tag} ↗</a>')
    page("packages.html", "Пакеты и примеры", "<h1>Пакеты и примеры</h1>" + "".join(cards))
    links_by_page = {}
    for filename in sorted(pages):
        if filename.endswith(".html"):
            document = (out/filename).read_text("utf8")
            check(document, filename)
            parser = Links(filename, pages, anchors)
            parser.feed(document)
            links_by_page[filename] = parser.destinations
    reached = set()
    pending = {"index.html"}
    while pending:
        current = pending.pop()
        reached.add(current)
        pending.update(links_by_page.get(current, set()) - reached)
    if pages - reached:
        raise ValueError(f"Unlinked files: {sorted(pages - reached)}")


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--update-readme", action="store_true")
    args = parser.parse_args()
    root = Path.cwd()
    if args.update_readme:
        update_readme(root, (root/"assets/repository.txt").read_text().strip())
    build(root, root/"_site", os.getenv("GITHUB_REPOSITORY"), os.getenv("VERIFY_RELEASES") == "1")
