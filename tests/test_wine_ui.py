import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from hymnro_launcher import HymnROLauncher


class WineCommandUiTests(unittest.TestCase):
    def make_window(self):
        return SimpleNamespace(
            tabs=Mock(),
            launcher_tab_index=0,
            config_value=Mock(return_value="configured"),
            process_runner=Mock(),
            status=Mock(),
            log=Mock(),
            prompt_buffer="old",
            last_prompt="old",
            command_activity_buffer="old",
        )

    @patch("hymnro_launcher.prepare_wine_command")
    @patch("hymnro_launcher.QInputDialog.getText", return_value=('reg query "some path"', True))
    def test_runs_python_prepared_wine_tool(self, dialog, prepare):
        window = self.make_window()
        prepare.return_value = (["umu-run", "reg", "query", "some path"], Path("/game"), {"A": "B"})

        HymnROLauncher.wine_command(window)

        self.assertEqual(prepare.call_args.args[1], ["reg", "query", "some path"])
        window.process_runner.start.assert_called_once_with(
            ["umu-run", "reg", "query", "some path"], cwd=Path("/game"),
            env={"A": "B"}, isolate=True,
        )
        self.assertEqual(window.prompt_buffer, "")

    @patch("hymnro_launcher.prepare_wine_command")
    @patch("hymnro_launcher.QInputDialog.getText", return_value=("'unterminated", True))
    def test_invalid_command_reports_error_without_starting(self, dialog, prepare):
        window = self.make_window()

        HymnROLauncher.wine_command(window)

        prepare.assert_not_called()
        window.process_runner.start.assert_not_called()
        window.status.setText.assert_called_with("Wine command failed; see logs")
        self.assertIn("No closing quotation", window.log.appendPlainText.call_args.args[0])


if __name__ == "__main__":
    unittest.main()
