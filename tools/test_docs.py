"""Check a fresh site with and without packages, including a repository rename."""
import json
import tempfile
import unittest
from pathlib import Path
from build_docs import build


class Site(unittest.TestCase):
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
            self.assertIn("example.html", (out / "index.html").read_text("utf8"))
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


if __name__ == "__main__":
    unittest.main()
