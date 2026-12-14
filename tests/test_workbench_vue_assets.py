"""Pure offline static-path acceptance for the optional Vue preview."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from workbench.http.vue_assets import resolve_vue_asset


class VueAssetTests(unittest.TestCase):
    def test_known_routes_and_content_types(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "assets").mkdir()
            (root / "index.html").write_text("<html>Vue</html>", encoding="utf-8")
            (root / "assets" / "index-ab12.js").write_text("export {}", encoding="utf-8")
            (root / "assets" / "style-1234.css").write_text("body {}", encoding="utf-8")
            self.assertEqual(resolve_vue_asset("/vue/", dist_root=root)[1], "text/html; charset=utf-8")
            self.assertEqual(resolve_vue_asset("/vue", dist_root=root)[0].name, "index.html")
            self.assertEqual(resolve_vue_asset("/vue/assets/index-ab12.js?v=1", dist_root=root)[1],
                             "text/javascript; charset=utf-8")
            self.assertEqual(resolve_vue_asset("/vue/assets/style-1234.css", dist_root=root)[1],
                             "text/css; charset=utf-8")

    def test_traversal_hidden_files_and_unbuilt_output_fail_closed(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "index.html").write_text("Vue", encoding="utf-8")
            for url in ("/", "/vue/index.html", "/vue/assets/../index.html",
                        "/vue/assets/%2e%2e%2findex.html",
                        "/vue/assets/.secrets.js",
                        "/vue/assets/%2fetc%2fpasswd.js",
                        "/vue/assets/file.txt"):
                with self.subTest(url=url), self.assertRaises(ValueError):
                    resolve_vue_asset(url, dist_root=root)
            with self.assertRaises(FileNotFoundError):
                resolve_vue_asset("/vue/assets/unknown.js", dist_root=root)

    def test_symlink_rejected(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "index.html").write_text("Vue", encoding="utf-8")
            (root / "assets").mkdir()
            try:
                (root / "assets" / "leak.js").symlink_to(root / "index.html")
            except (OSError, NotImplementedError):
                self.skipTest("symlink unavailable on this platform")
            with self.assertRaises((ValueError, FileNotFoundError)):
                resolve_vue_asset("/vue/assets/leak.js", dist_root=root)


if __name__ == "__main__":
    unittest.main()
