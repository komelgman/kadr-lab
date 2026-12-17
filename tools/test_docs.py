"""Check a fresh site with and without packages, including a repository rename."""
import json
import tempfile
import unittest
from pathlib import Path
from build_docs import build, update_readme


class Site(unittest.TestCase):
    def test_theme_on_every_page(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "docs/adr").mkdir(parents=True)
            (root / "docs/README.md").write_text("# Guide\n[Note](adr/note.md)")
            (root / "docs/adr/note.md").write_text("# Note")
            out = root / "_site"
            build(root, out, "example/project")
            self.assertTrue((out / "theme.js").is_file())
            for file in out.rglob("*.html"):
                page = file.read_text("utf8")
                script = "../theme.js" if file.parent != out else "theme.js"
                self.assertIn(f'<script src="{script}"></script>', page.partition("</head>")[0])
                self.assertEqual(page.count('id="theme"'), 1)
                for option in ("system", "light", "dark"):
                    self.assertIn(f'<option value="{option}">', page)

    def test_site(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            folder = root / "assets/example"
            folder.mkdir(parents=True)
            (root / "docs").mkdir()
            (root / "docs/README.md").write_text("# Guide")
            (root / "assets/repository.txt").write_text("example/project")
            out = root / "_site"
            build(root, out)
            self.assertIn("Guide", (out / "index.html").read_text("utf8"))
            (folder / "README.md").write_text("# Test")
            (folder / "release.json").write_text(json.dumps(dict(
                title="Test", order=1, summary="Example", tag="v1",
                files=[dict(name="file.zip", size=123, sha256="f"*64)])))
            build(root, out, "other/renamed")
            page = (out / "example.html").read_text("utf8")
            self.assertIn("github.com/other/renamed/releases/download/v1/file.zip", page)
            self.assertNotIn("example/project", page)
            self.assertIn("packages.html", (out / "index.html").read_text("utf8"))
            self.assertIn("example.html", (out / "packages.html").read_text("utf8"))
            self.assertNotIn("example.html", (out / "index.html").read_text("utf8"))
            description = folder / "release.json"
            original = description.read_text()
            description.write_text(original.replace("Example", "C:/local/file"))
            with self.assertRaises(ValueError):
                build(root, out)
            description.write_text(original)
            (folder / "README.md").write_text("# Test\n[missing](guide.md)")
            with self.assertRaises(ValueError):
                build(root, out)
            (folder / "README.md").write_text("# Test\n[bad](file:///C:/private)")
            with self.assertRaises(ValueError):
                build(root, out)


    def test_only_linked_materials_are_published(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            out = root / "_site"
            docs = root / "docs"
            docs.mkdir()
            (docs / "README.md").write_text("# Docs")
            unexpected = docs / "scratch.md"
            unexpected.write_text("# Scratch")
            with self.assertRaisesRegex(ValueError, "Unlinked"):
                build(root, out, "example/project")
            unexpected.unlink()
            out = root / "stale"
            out.mkdir()
            (out / "old.zip").touch()
            with self.assertRaisesRegex(ValueError, "Unexpected.*old[.]zip"):
                build(root, out, "example/project")

    def test_windows_downloads(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "docs").mkdir()
            (root / "docs/README.md").write_text("# Guide\n[Setup](../infra/setup/README.md)", "utf8")
            folder = root / "infra/setup"
            folder.mkdir(parents=True)
            (folder / "README.md").write_text("# Install", "utf8")
            (root / "README.md").write_text("# Project\n\n[Download][setup]\n", "utf8")
            release = folder / "release.json"
            record = dict(tag="v1.2.3", files=[
                dict(name="KadrSetup.exe", size=100, sha256="a"*64),
                dict(name="KadrSetup.exe.sha256", size=80, sha256="b"*64)])
            release.write_text(json.dumps(record))
            out = root / "_site"
            for repo in ("example/project", "other/renamed"):
                update_readme(root, repo)
                build(root, out, repo)
                for path in [root/"README.md", out/"index.html", out/"setup.html"]:
                    text = path.read_text("utf8")
                    for item in record["files"]:
                        url = f"https://github.com/{repo}/releases/download/v1.2.3/{item['name']}"
                        self.assertEqual(text.count(url + ("\"" if path.suffix == ".html" else "\n")), 1)
                    if repo.startswith("other"):
                        self.assertNotIn("example/project", text)
            for key, value in (("tag", "../v1"), ("files", record["files"][:1])):
                release.write_text(json.dumps({**record, key: value}))
                with self.assertRaises(ValueError):
                    build(root, out, repo)

    def test_nested_docs(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            out = root / "_site"
            docs = root / "docs"
            for folder in ("api-reference", "images", "presentations"):
                (docs / folder).mkdir(parents=True)
            (docs / "README.md").write_text("# Docs\n[Read](api-reference/README.md#первый-шаг)", "utf8")
            page = docs / "api-reference/README.md"
            (docs / "images/chart.svg").write_text('<svg xmlns="http://www.w3.org/2000/svg"/>')
            (docs / "presentations/README.md").write_text("# Unreleased")
            (root / "LICENSE").write_text("License")
            def render(body):
                page.write_text("---\nstatus: draft\n---\n# API\n## Первый шаг\n" + body, "utf8")
                build(root, out, "other/renamed")
            render("[Home](../README.md) [License](../../LICENSE) ![Flow](../images/chart.svg)")
            html = (out / "api-reference/index.html").read_text("utf8")
            self.assertIn('id="первый-шаг"', html)
            self.assertIn('href="../index.html"', html)
            self.assertIn('src="../images/chart.svg"', html)
            self.assertIn("github.com/other/renamed/blob/main/LICENSE", html)
            self.assertNotIn("status: draft", html)
            self.assertTrue((out / "images/chart.svg").is_file())
            self.assertFalse((out / "presentations").exists())
            for bad in ("[bad](#unknown)", "[bad](../wrong.md)", "[bad](../../../secret)",
                        "[bad](../presentations/README.md)", "task-context", "C:/Users/local/file"):
                with self.subTest(bad=bad), self.assertRaises(ValueError):
                    render(bad)


if __name__ == "__main__":
    unittest.main()
