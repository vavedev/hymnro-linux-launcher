import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from PyQt6.QtCore import QEventLoop, QTimer
from PyQt6.QtWidgets import QApplication, QLabel, QPlainTextEdit
from hymnro_launcher import ProcessRunner


class ProcessRunnerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.application = QApplication.instance() or QApplication([])

    def test_isolated_native_command_receives_environment_and_working_directory(self):
        with tempfile.TemporaryDirectory() as temporary:
            log = QPlainTextEdit()
            status = QLabel()
            loop = QEventLoop()
            finished = Mock(side_effect=lambda code: loop.quit())
            runner = ProcessRunner(log, status, Mock(), finished, Mock())
            runner.start(
                ["/bin/sh", "-c", 'printf "%s|%s" "$PWD" "$TEST_VALUE"'],
                cwd=Path(temporary),
                env={"PATH": os.defpath, "TEST_VALUE": "expected"},
                isolate=True,
            )
            QTimer.singleShot(5000, loop.quit)
            loop.exec()
            self.assertFalse(runner.is_running())
            finished.assert_called_once_with(0)
            self.assertIn(f"{temporary}|expected", log.toPlainText())


if __name__ == "__main__":
    unittest.main()
