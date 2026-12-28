"""Pure offline static-path acceptance for the production Vue Workbench."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from workbench.http.vue_assets import resolve_vue_asset


class VueAssetTests(unittest.TestCase):
    def test_legacy_html_entrypoint_is_removed(self):
        legacy = Path(__file__).resolve().parents[1] / "workbench" / "AlphaResearchWorkbench.html"
        self.assertFalse(legacy.exists(), "The Vue Workbench is the only supported frontend")

    def test_manual_fixture_serves_root_assets_redirect_and_paged_scope(self):
        import io
        import json
        from unittest.mock import Mock, patch
        from tests.manual_ui_fixture import Handler

        def response(path, expected=200):
            handler = Mock(spec=Handler)
            handler.path = path
            handler.wfile = io.BytesIO()
            handler.json = lambda *args: Handler.json(handler, *args)
            Handler.do_GET(handler)
            handler.send_response.assert_called_once_with(expected)
            return handler, handler.wfile.getvalue()

        with TemporaryDirectory() as directory, patch("workbench.http.vue_assets.DIST_ROOT", Path(directory)):
            root = Path(directory)
            (root / "assets").mkdir()
            (root / "index.html").write_bytes(b"Vue")
            (root / "assets" / "main-hash.js").write_bytes(b"export {}")
            self.assertEqual(response("/")[1], b"Vue")
            self.assertEqual(response("/assets/main-hash.js")[1], b"export {}")
            response("/assets/missing.js", 404)
            response("/vue/", 308)[0].send_header.assert_any_call("Location", "/")
            body = json.loads(response("/api/catalog/datasets?region=USA&delay=1&page=1&page_size=20")[1])
            self.assertIsNone(body["universe"])
            self.assertEqual((body["region"], body["delay"], body["total"]), ("USA", 1, 2))
            self.assertEqual(body["items"], body["datasets"])

    def test_root_entrypoint_and_fingerprinted_assets(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "assets").mkdir()
            (root / "index.html").write_text("<html>Vue</html>", encoding="utf-8")
            (root / "assets" / "index-ab12.js").write_text("export {}", encoding="utf-8")
            (root / "assets" / "style-1234.css").write_text("body {}", encoding="utf-8")
            self.assertEqual(resolve_vue_asset("/", dist_root=root)[1], "text/html; charset=utf-8")
            self.assertEqual(resolve_vue_asset("/?v=1", dist_root=root)[0].name, "index.html")
            self.assertEqual(resolve_vue_asset("/assets/index-ab12.js?v=1", dist_root=root)[1],
                             "text/javascript; charset=utf-8")
            self.assertEqual(resolve_vue_asset("/assets/style-1234.css", dist_root=root)[1],
                             "text/css; charset=utf-8")

    def test_traversal_hidden_files_legacy_paths_and_unbuilt_output_fail_closed(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "index.html").write_text("Vue", encoding="utf-8")
            for url in ("/vue", "/vue/", "/vue/index.html", "/index.html",
                        "/assets/../index.html", "/assets/%2e%2e%2findex.html",
                        "/assets/.secrets.js", "/assets/%2fetc%2fpasswd.js",
                        "/assets/file.txt"):
                with self.subTest(url=url), self.assertRaises(ValueError):
                    resolve_vue_asset(url, dist_root=root)
            with self.assertRaises(FileNotFoundError):
                resolve_vue_asset("/assets/unknown.js", dist_root=root)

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
                resolve_vue_asset("/assets/leak.js", dist_root=root)


if __name__ == "__main__":
    unittest.main()
