import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from hymnro_install import newest_webview2


class WebViewSelectionTests(unittest.TestCase):
    def test_selects_newest_complete_numeric_version(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            for name in ("9.0.0.1", "10.0.0.1", "11.0.0.1", "SetupMetrics"):
                version = root / name
                (version / "EBWebView/x86").mkdir(parents=True)
                (version / "msedgewebview2.exe").touch()
                if name != "11.0.0.1":
                    (version / "EBWebView/x86/EmbeddedBrowserWebView.dll").touch()
            self.assertEqual(newest_webview2(root), root / "10.0.0.1")

    def test_missing_directory_has_no_runtime(self):
        with tempfile.TemporaryDirectory() as temporary:
            self.assertIsNone(newest_webview2(Path(temporary) / "missing"))


if __name__ == "__main__":
    unittest.main()
