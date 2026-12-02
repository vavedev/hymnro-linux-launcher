import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from hymnro_launcher import HymnROLauncher


class ResetProfileUiTests(unittest.TestCase):
    def make_window(self, active=None, prefix="/prefix"):
        window = SimpleNamespace(
            tabs=Mock(),
            launcher_tab_index=0,
            process_runner=Mock(),
            active_hymnro_processes=Mock(return_value=active or []),
            config_value=Mock(return_value=prefix),
            status=Mock(),
            log=Mock(),
        )
        window.process_runner.is_running.return_value = False
        return window

    @patch("hymnro_launcher.reset_profile")
    def test_running_patcher_prevents_reset(self, reset):
        window = self.make_window(active=["patcher"])
        HymnROLauncher.reset_profile(window)
        reset.assert_not_called()
        window.status.setText.assert_called_with(
            "Close HymnRO before resetting the WebView2 profile"
        )

    @patch("hymnro_launcher.reset_profile", side_effect=OSError("cannot rename"))
    def test_reset_failure_is_visible(self, reset):
        window = self.make_window()
        HymnROLauncher.reset_profile(window)
        reset.assert_called_once_with(Path("/prefix"))
        window.log.appendPlainText.assert_called_with(
            "Could not reset WebView2 profile: cannot rename"
        )
        window.status.setText.assert_called_with("WebView2 profile reset failed; see logs")


if __name__ == "__main__":
    unittest.main()
