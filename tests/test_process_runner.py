import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from PyQt6.QtCore import QEventLoop, QPoint, QProcess, QTimer, Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QLabel, QMessageBox, QPlainTextEdit, QScrollArea
from hymnro_launcher import ProcessRunner
import hymnro_launcher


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

    def test_play_button_stops_running_command_and_returns_to_play(self):
        with tempfile.TemporaryDirectory() as temporary, \
             patch.object(hymnro_launcher, "CONF", Path(temporary) / "linux.env"), \
             patch.object(hymnro_launcher.HymnROLauncher, "active_hymnro_processes", return_value=[]), \
             patch.object(hymnro_launcher.QMessageBox, "warning") as warning:
            window = hymnro_launcher.HymnROLauncher()
            runner = window.process_runner
            runner.on_finished = Mock(wraps=window.command_finished)
            window.run_script = Mock(side_effect=lambda args: runner.start(
                [sys.executable, "-c", "import time; time.sleep(30)"], isolate=True
            ))
            window.play_button.click()
            self.assertTrue(runner.is_running())
            self.assertEqual(window.play_button.text(), "Stop")
            self.assertTrue(window.play_button.isEnabled())
            loop = QEventLoop()
            runner.process.finished.connect(loop.quit)
            window.play_button.click()
            self.assertEqual(window.play_button.text(), "Stopping…")
            self.assertFalse(window.play_button.isEnabled())
            QTimer.singleShot(5000, loop.quit)
            loop.exec()
            self.assertFalse(runner.is_running())
            self.assertEqual(window.play_button.text(), "Play HymnRO")
            self.assertTrue(window.play_button.isEnabled())
            warning.assert_not_called()
            runner.on_finished.assert_called_once()
            window.close()

    def test_stop_timeout_does_not_kill_new_command(self):
        runner = ProcessRunner(QPlainTextEdit(), QLabel(), Mock(), Mock(), Mock())
        old_process = Mock()
        runner.process = Mock()
        runner.process.state.return_value = QProcess.ProcessState.Running
        runner.kill_if_running(old_process)
        runner.process.kill.assert_not_called()

    def test_command_input_is_not_echoed_into_the_log(self):
        log = QPlainTextEdit()
        runner = ProcessRunner(log, QLabel(), Mock(), Mock(), Mock())
        runner.process = Mock()
        runner.process.state.return_value = QProcess.ProcessState.Running
        runner.process.write.return_value = 15
        runner.send_input("example-secret")
        runner.process.write.assert_called_once_with(b"example-secret\n")
        self.assertNotIn("example-secret", log.toPlainText())

    def test_failed_start_reports_error_once_and_restores_play(self):
        with tempfile.TemporaryDirectory() as temporary, \
             patch.object(hymnro_launcher, "CONF", Path(temporary) / "linux.env"), \
             patch.object(hymnro_launcher.HymnROLauncher, "active_hymnro_processes", return_value=[]), \
             patch.object(hymnro_launcher.QMessageBox, "warning") as warning:
            window = hymnro_launcher.HymnROLauncher()
            runner = window.process_runner
            loop = QEventLoop()
            runner.on_finished = Mock(side_effect=lambda code: (window.command_finished(code), loop.quit()))
            runner.start([str(Path(temporary) / "missing-command")])
            QTimer.singleShot(5000, loop.quit)
            if runner.is_running():
                loop.exec()
            self.assertFalse(runner.is_running())
            self.assertEqual(window.play_button.text(), "Play HymnRO")
            runner.on_finished.assert_called_once_with(-1)
            self.assertIn("Process error:", warning.call_args.args[2])
            window.close()

    def test_play_disabled_for_unmanaged_game_but_stop_available_for_own_command(self):
        with tempfile.TemporaryDirectory() as temporary, \
             patch.object(hymnro_launcher, "CONF", Path(temporary) / "linux.env"), \
             patch.object(hymnro_launcher.HymnROLauncher, "active_hymnro_processes", return_value=["client"]):
            window = hymnro_launcher.HymnROLauncher()
            window.update_action_states()
            self.assertEqual(window.play_button.text(), "Play HymnRO")
            self.assertFalse(window.play_button.isEnabled())
            window.process_runner = Mock()
            window.process_runner.is_running.return_value = True
            window.process_runner.stopping = False
            window.update_action_states()
            self.assertEqual(window.play_button.text(), "Stop")
            self.assertTrue(window.play_button.isEnabled())
            window.close()

    def test_gpu_switch_supports_mouse_and_keyboard(self):
        switch = hymnro_launcher.ToggleSwitch("Use NVIDIA GPU offload")
        switch.show()
        QTest.mouseClick(switch, Qt.MouseButton.LeftButton, pos=QPoint(10, switch.height() // 2))
        self.assertTrue(switch.isChecked())
        switch.setFocus()
        QTest.keyClick(switch, Qt.Key.Key_Space)
        self.assertFalse(switch.isChecked())
        switch.close()

    def test_about_links_to_project_release_and_developer(self):
        with tempfile.TemporaryDirectory() as temporary, \
             patch.object(hymnro_launcher, "CONF", Path(temporary) / "linux.env"), \
             patch.object(hymnro_launcher.HymnROLauncher, "active_hymnro_processes", return_value=[]):
            window = hymnro_launcher.HymnROLauncher()
            labels = [label for label in window.findChildren(QLabel) if label.openExternalLinks()]
            texts = [label.text() for label in labels]
            self.assertTrue(any("https://github.com/vavedev/hymnro-linux-launcher/releases" in text for text in texts))
            self.assertTrue(any('href="https://github.com/vavedev/hymnro-linux-launcher"' in text for text in texts))
            self.assertTrue(any('href="https://github.com/vavedev"' in text for text in texts))
            window.close()

    def test_about_scrolls_without_clipping_feature_and_credit_text(self):
        with tempfile.TemporaryDirectory() as temporary, \
             patch.object(hymnro_launcher, "CONF", Path(temporary) / "linux.env"), \
             patch.object(hymnro_launcher.HymnROLauncher, "active_hymnro_processes", return_value=[]):
            window = hymnro_launcher.HymnROLauncher()
            window.install_progress.show()
            window.tabs.setCurrentIndex(1)
            window.show()
            self.application.processEvents()
            scroll = window.tabs.currentWidget()
            self.assertIsInstance(scroll, QScrollArea)
            self.assertGreater(scroll.verticalScrollBar().maximum(), 0)
            labels = [
                label for label in scroll.findChildren(QLabel)
                if "Launch and manage" in label.text() or "Launcher and Python implementation" in label.text()
            ]
            self.assertEqual(len(labels), 2)
            for label in labels:
                self.assertGreaterEqual(label.height(), label.heightForWidth(label.width()))
            scroll.verticalScrollBar().setValue(scroll.verticalScrollBar().maximum())
            self.application.processEvents()
            for label in labels:
                self.assertLess(label.mapTo(scroll.viewport(), label.rect().bottomRight()).y(),
                                scroll.viewport().height())
            window.close()

    def test_gpu_preference_persists_without_running_checks(self):
        with tempfile.TemporaryDirectory() as temporary, \
             patch.object(hymnro_launcher, "CONF", Path(temporary) / "linux.env"), \
             patch.object(hymnro_launcher.HymnROLauncher, "active_hymnro_processes", return_value=[]), \
             patch.object(hymnro_launcher, "gpu_vendors", return_value=["nvidia"]), \
             patch.object(hymnro_launcher.HymnROLauncher, "check") as check:
            window = hymnro_launcher.HymnROLauncher()
            window.requirement_labels["gpu"].setText("✓ Passed")
            window.nvidia.setChecked(True)
            self.assertEqual(window.nvidia_args(), ["--nvidia"])
            self.assertEqual(window.gpu_preference_file().read_text(), "nvidia")
            self.assertEqual(window.requirement_labels["gpu"].text(), "Not checked")
            check.assert_not_called()
            window.close()
            restarted = hymnro_launcher.HymnROLauncher()
            self.assertTrue(restarted.nvidia.isChecked())
            self.assertEqual(restarted.nvidia_args(), ["--nvidia"])
            check.assert_not_called()
            restarted.nvidia.setChecked(False)
            self.assertEqual(restarted.gpu_preference_file().read_text(), "auto")
            restarted.close()
            restarted = hymnro_launcher.HymnROLauncher()
            self.assertFalse(restarted.nvidia.isChecked())
            self.assertEqual(restarted.nvidia_args(), [])
            check.assert_not_called()
            restarted.close()

    def test_saved_nvidia_can_be_disabled_if_gpu_is_no_longer_detected(self):
        with tempfile.TemporaryDirectory() as temporary, \
             patch.object(hymnro_launcher, "CONF", Path(temporary) / "linux.env"), \
             patch.object(hymnro_launcher.HymnROLauncher, "active_hymnro_processes", return_value=[]), \
             patch.object(hymnro_launcher, "gpu_vendors", return_value=[]):
            Path(temporary, "linux.env.gpu").write_text("nvidia")
            window = hymnro_launcher.HymnROLauncher()
            self.assertTrue(window.nvidia.isChecked())
            self.assertFalse(window.nvidia.isHidden())
            window.nvidia.setChecked(False)
            self.assertEqual(window.gpu_preference_file().read_text(), "auto")
            window.close()

    def test_gpu_save_failure_restores_previous_selection(self):
        with tempfile.TemporaryDirectory() as temporary, \
             patch.object(hymnro_launcher, "CONF", Path(temporary) / "linux.env"), \
             patch.object(hymnro_launcher.HymnROLauncher, "active_hymnro_processes", return_value=[]), \
             patch.object(hymnro_launcher, "gpu_vendors", return_value=["nvidia"]), \
             patch.object(hymnro_launcher, "write_preference", side_effect=OSError("read-only")), \
             patch.object(hymnro_launcher.QMessageBox, "critical") as error:
            window = hymnro_launcher.HymnROLauncher()
            window.nvidia.setChecked(True)
            self.assertFalse(window.nvidia.isChecked())
            self.assertEqual(window.nvidia_args(), [])
            self.assertIn("read-only", error.call_args.args[2])
            window.close()

    def test_manual_check_uses_saved_gpu_preference(self):
        with tempfile.TemporaryDirectory() as temporary, \
             patch.object(hymnro_launcher, "CONF", Path(temporary) / "linux.env"), \
             patch.object(hymnro_launcher.HymnROLauncher, "active_hymnro_processes", return_value=[]), \
             patch.object(hymnro_launcher, "gpu_vendors", return_value=["nvidia"]):
            Path(temporary, "linux.env.gpu").write_text("nvidia")
            window = hymnro_launcher.HymnROLauncher()
            with patch.object(window, "run_script") as run:
                window.check()
                run.assert_called_once_with(["--check", "--nvidia"])
                run.reset_mock()
                window.play()
                run.assert_called_once_with(["--nvidia"])
                run.reset_mock()
                window.setup()
                run.assert_called_once_with(["--setup", "--nvidia"])
            window.close()

    def test_invalid_gpu_preference_is_reported(self):
        with tempfile.TemporaryDirectory() as temporary, \
             patch.object(hymnro_launcher, "CONF", Path(temporary) / "linux.env"), \
             patch.object(hymnro_launcher.HymnROLauncher, "active_hymnro_processes", return_value=[]), \
             patch.object(hymnro_launcher.QMessageBox, "warning") as warning:
            preference = Path(temporary, "linux.env.gpu")
            preference.write_text("invalid")
            window = hymnro_launcher.HymnROLauncher()
            self.assertFalse(window.nvidia.isChecked())
            self.assertEqual(preference.read_text(), "invalid")
            warning.assert_called_once()
            window.close()

    def test_main_schedules_update_but_not_requirement_check(self):
        window = Mock()
        window.detect_game_directory.return_value = Path("/game")
        with patch.object(hymnro_launcher.sys, "argv", ["launcher"]), \
             patch.object(hymnro_launcher, "QApplication") as app, \
             patch.object(hymnro_launcher, "HymnROLauncher", return_value=window), \
             patch.object(hymnro_launcher.QTimer, "singleShot") as schedule:
            app.return_value.exec.return_value = 0
            with self.assertRaises(SystemExit):
                hymnro_launcher.main()
            schedule.assert_called_once_with(0, window.check_for_updates)
            window.check_when_ready.assert_not_called()
            window.choose_game_directory.assert_not_called()

    def test_update_check_runs_asynchronously_and_reports_current_version(self):
        with tempfile.TemporaryDirectory() as temporary, \
             patch.object(hymnro_launcher, "CONF", Path(temporary) / "linux.env"), \
             patch.object(hymnro_launcher.HymnROLauncher, "active_hymnro_processes", return_value=[]), \
             patch.object(hymnro_launcher, "backend_command",
                          return_value=[sys.executable, "-c", 'print(\'{"version": null}\')']), \
             patch.object(hymnro_launcher.QMessageBox, "information") as info:
            window = hymnro_launcher.HymnROLauncher()
            window.check_for_updates(manual=True)
            self.assertEqual(window.update_label.text(), "Checking…")
            loop = QEventLoop()
            window.update_process.finished.connect(loop.quit)
            QTimer.singleShot(5000, loop.quit)
            loop.exec()
            self.assertIsNone(window.update_process)
            self.assertTrue(window.update_button.isEnabled())
            self.assertEqual(window.update_label.text(), "Up to date")
            info.assert_called_once()
            window.close()

    def test_automatic_update_check_failure_is_visible_with_details(self):
        with tempfile.TemporaryDirectory() as temporary, \
             patch.object(hymnro_launcher, "CONF", Path(temporary) / "linux.env"), \
             patch.object(hymnro_launcher.HymnROLauncher, "active_hymnro_processes", return_value=[]), \
             patch.object(hymnro_launcher.QMessageBox, "warning") as warning:
            window = hymnro_launcher.HymnROLauncher()
            window.update_process = Mock()
            window.finish_update_process(1, "Connection failed")
            self.assertEqual(window.update_label.text(), "Check failed")
            self.assertEqual(window.update_label.toolTip(), "Connection failed")
            warning.assert_not_called()
            window.close()

    def test_update_controls_are_on_launcher_tab_and_show_version(self):
        with tempfile.TemporaryDirectory() as temporary, \
             patch.object(hymnro_launcher, "CONF", Path(temporary) / "linux.env"), \
             patch.object(hymnro_launcher.HymnROLauncher, "active_hymnro_processes", return_value=[]):
            window = hymnro_launcher.HymnROLauncher()
            window.show()
            self.application.processEvents()
            self.assertTrue(window.update_button.isVisible())
            self.assertEqual(window.version_label.text(), f"v{hymnro_launcher.VERSION}")
            self.assertEqual(window.update_label.text(), "Not checked")
            title_right = window.heading.mapTo(window, window.heading.rect().topRight())
            version_left = window.version_label.mapTo(window, window.version_label.rect().topLeft())
            title_center = window.heading.mapTo(window, window.heading.rect().center())
            button_center = window.update_button.mapTo(window, window.update_button.rect().center())
            self.assertGreater(version_left.x(), title_right.x())
            self.assertLessEqual(abs(title_center.y() - button_center.y()), 2)
            window.check_for_updates = Mock()
            window.update_button.click()
            window.check_for_updates.assert_called_once_with(manual=True)
            window.tabs.setCurrentIndex(1)
            self.application.processEvents()
            self.assertFalse(window.update_button.isVisible())
            window.close()

    def test_setup_progress_tracks_completed_stages_and_download_bytes(self):
        with tempfile.TemporaryDirectory() as temporary, \
             patch.object(hymnro_launcher, "CONF", Path(temporary) / "linux.env"), \
             patch.object(hymnro_launcher.HymnROLauncher, "active_hymnro_processes", return_value=[]):
            window = hymnro_launcher.HymnROLauncher()
            window.install_progress_active = True
            window.handle_process_output("== 4/6 Proton builds\nHYMNRO_DOWNLOAD 50 ")
            self.assertEqual((window.install_progress.value(), window.install_progress.maximum()), (3, 6))
            self.assertIn(window.install_progress.format(), window.status.text())
            window.handle_process_output("100\n")
            self.assertEqual(window.install_progress.value(), 50)
            self.assertIn("50 B / 100 B", window.install_progress.format())
            window.handle_process_output("HYMNRO_DOWNLOAD 262144 0\n")
            self.assertEqual(window.install_progress.value(), 0)
            self.assertIn("size unknown", window.install_progress.format())
            window.handle_process_output("HYMNRO_DOWNLOAD_END\n== 5/6 prefixes\n")
            self.assertEqual((window.install_progress.value(), window.install_progress.maximum()), (4, 6))
            self.assertIn("4/6 stages complete", window.status.text())
            self.assertNotIn("5/6", window.status.text())
            window.handle_process_output("setup complete; the game is not started automatically\n")
            self.assertEqual(window.install_progress.value(), 6)
            window.close()

    def test_update_download_progress_handles_partial_output_and_verification(self):
        with tempfile.TemporaryDirectory() as temporary, \
             patch.object(hymnro_launcher, "CONF", Path(temporary) / "linux.env"), \
             patch.object(hymnro_launcher.HymnROLauncher, "active_hymnro_processes", return_value=[]):
            window = hymnro_launcher.HymnROLauncher()
            window.update_installing = True
            window.update_process = Mock()
            window.update_process.readAll.side_effect = [
                b"HYMNRO_DOWNLOAD 25 ", b"100\nHYMNRO_DOWNLOAD 100 100\nHYMNRO_DOWNLOAD_END\n",
            ]
            window.read_update_output()
            self.assertEqual(window.update_output, "")
            window.read_update_output()
            self.assertEqual(window.install_progress.value(), 100)
            self.assertEqual(window.install_progress.format(), "Download verified")
            self.assertEqual(window.update_output, "")
            window.update_process = None
            window.update_installing = False
            window.close()

    def test_update_process_streams_progress_before_it_finishes(self):
        script = (
            "import time; "
            "print('HYMNRO_DOWNLOAD 25 100', flush=True); time.sleep(.2); "
            "print('HYMNRO_DOWNLOAD 100 100', flush=True); time.sleep(.2); "
            "print('HYMNRO_DOWNLOAD_END', flush=True)"
        )
        with tempfile.TemporaryDirectory() as temporary, \
             patch.object(hymnro_launcher, "CONF", Path(temporary) / "linux.env"), \
             patch.object(hymnro_launcher.HymnROLauncher, "active_hymnro_processes", return_value=[]), \
             patch.object(hymnro_launcher, "backend_command", return_value=[sys.executable, "-c", script]), \
             patch.object(hymnro_launcher.QMessageBox, "information"):
            window = hymnro_launcher.HymnROLauncher()
            window.update_installing = True
            window.start_update_process(["install", "1.3.0"])
            process = window.update_process
            observed = []
            process.readyRead.connect(lambda: observed.append(window.install_progress.value()))
            loop = QEventLoop()
            process.finished.connect(loop.quit)
            QTimer.singleShot(5000, loop.quit)
            loop.exec()
            self.assertIn(25, observed)
            self.assertIn(100, observed)
            self.assertTrue(window.update_restart_required)
            window.close()

    def test_update_requires_confirmation_and_idle_game(self):
        with tempfile.TemporaryDirectory() as temporary, \
             patch.object(hymnro_launcher, "CONF", Path(temporary) / "linux.env"), \
             patch.object(hymnro_launcher.HymnROLauncher, "active_hymnro_processes", return_value=["game"]), \
             patch.object(hymnro_launcher, "native_installation", return_value=True), \
             patch.object(hymnro_launcher.QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes), \
             patch.object(hymnro_launcher.QMessageBox, "warning") as warning:
            window = hymnro_launcher.HymnROLauncher()
            window.update_process = Mock()
            window.start_update_process = Mock()
            window.finish_update_process(0, '{"version": "1.3.0"}')
            window.start_update_process.assert_not_called()
            self.assertEqual(window.update_label.text(), "v1.3.0 available")
            self.assertFalse(window.update_installing)
            warning.assert_called_once()
            window.close()

    def test_successful_update_requires_restart_before_actions(self):
        with tempfile.TemporaryDirectory() as temporary, \
             patch.object(hymnro_launcher, "CONF", Path(temporary) / "linux.env"), \
             patch.object(hymnro_launcher.HymnROLauncher, "active_hymnro_processes", return_value=[]), \
             patch.object(hymnro_launcher.QMessageBox, "information"):
            window = hymnro_launcher.HymnROLauncher()
            window.update_process = Mock()
            window.update_installing = True
            window.finish_update_process(0, "")
            self.assertTrue(window.update_restart_required)
            self.assertFalse(window.play_button.isEnabled())
            self.assertFalse(window.update_button.isEnabled())
            window.close()

    def test_confirmed_update_disables_actions_and_blocks_closing(self):
        with tempfile.TemporaryDirectory() as temporary, \
             patch.object(hymnro_launcher, "CONF", Path(temporary) / "linux.env"), \
             patch.object(hymnro_launcher.HymnROLauncher, "active_hymnro_processes", return_value=[]), \
             patch.object(hymnro_launcher, "native_installation", return_value=True), \
             patch.object(hymnro_launcher.QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes) as question, \
             patch.object(hymnro_launcher.QMessageBox, "warning") as warning:
            window = hymnro_launcher.HymnROLauncher()
            window.update_process = Mock()
            window.start_update_process = Mock()
            window.finish_update_process(0, '{"version": "1.3.0"}')
            self.assertIn("A new update has been found", question.call_args.args[2])
            self.assertIn("Would you like to update to the latest version?", question.call_args.args[2])
            window.start_update_process.assert_called_once_with(["install", "1.3.0"])
            self.assertTrue(window.update_installing)
            self.assertFalse(window.play_button.isEnabled())
            event = Mock()
            window.closeEvent(event)
            event.ignore.assert_called_once()
            warning.assert_called_once()
            window.update_installing = False
            window.close()

    def test_source_update_opens_release_page_without_installing(self):
        with tempfile.TemporaryDirectory() as temporary, \
             patch.object(hymnro_launcher, "CONF", Path(temporary) / "linux.env"), \
             patch.object(hymnro_launcher.HymnROLauncher, "active_hymnro_processes", return_value=[]), \
             patch.object(hymnro_launcher, "native_installation", return_value=False), \
             patch.object(hymnro_launcher.QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes), \
             patch.object(hymnro_launcher.QDesktopServices, "openUrl", return_value=True) as open_url:
            window = hymnro_launcher.HymnROLauncher()
            window.update_process = Mock()
            window.start_update_process = Mock()
            window.finish_update_process(0, '{"version": "1.3.0"}')
            window.start_update_process.assert_not_called()
            self.assertEqual(open_url.call_args.args[0].toString(), hymnro_launcher.REPOSITORY + "/releases")
            window.close()

    def test_selects_game_folder_when_not_detected(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            game = root / "HymnRO's $HOME"
            game.mkdir()
            (game / "HymnRO.exe").touch()
            (game / "HymnRO Patcher.exe").touch()
            with patch.object(hymnro_launcher, "CONF", root / "config/linux.env"), \
                 patch.object(hymnro_launcher.HymnROLauncher, "active_hymnro_processes", return_value=[]), \
                 patch.object(hymnro_launcher.QFileDialog, "getExistingDirectory", side_effect=[temporary, str(game)]), \
                 patch.object(hymnro_launcher.QMessageBox, "warning") as warning:
                window = hymnro_launcher.HymnROLauncher()
                self.assertTrue(window.choose_game_directory())
                self.assertEqual(window.detect_game_directory(), game)
                self.assertEqual(window.game_directory_file().read_text(), str(game))
                warning.assert_called_once()
                window.close()
                restarted = hymnro_launcher.HymnROLauncher()
                self.assertEqual(restarted.detect_game_directory(), game)
                restarted.close()

    def test_selected_game_folder_is_detected(self):
        with tempfile.TemporaryDirectory() as temporary:
            game = Path(temporary)
            (game / "HymnRO.exe").touch()
            (game / "HymnRO Patcher.exe").touch()
            window = Mock()
            window.selected_game_directory = game
            window.is_game_directory.side_effect = hymnro_launcher.HymnROLauncher.is_game_directory
            self.assertEqual(hymnro_launcher.HymnROLauncher.detect_game_directory(window), game)

    def test_detects_configured_and_nearby_game_folders(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            configured = root / "player's game"
            nearby = root / "nearby"
            for game in (configured, nearby):
                game.mkdir()
                (game / "HymnRO.exe").touch()
                (game / "HymnRO Patcher.exe").touch()
            conf = root / "linux.env"
            conf.write_text("export HYMNRO_GAME=" + hymnro_launcher.shlex.quote(str(configured)) + "\n")
            with patch.object(hymnro_launcher, "CONF", conf), \
                 patch.object(hymnro_launcher, "ROOT", root), \
                 patch.object(hymnro_launcher.HymnROLauncher, "active_hymnro_processes", return_value=[]), \
                 patch.object(hymnro_launcher.Path, "cwd", return_value=root), \
                 patch.dict(os.environ, {"APPIMAGE": ""}):
                window = hymnro_launcher.HymnROLauncher()
                self.assertEqual(window.detect_game_directory(), configured)
                conf.write_text("HYMNRO_GAME=/missing\n")
                (configured / "HymnRO.exe").unlink()
                self.assertEqual(window.detect_game_directory(), nearby)
                window.close()

    def test_folder_picker_only_appears_when_game_is_missing(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            game = root / "game"
            moved = root / "moved" / "game"
            game.mkdir()
            moved.mkdir(parents=True)
            for directory in (game, moved):
                (directory / "HymnRO.exe").touch()
                (directory / "HymnRO Patcher.exe").touch()
            conf = root / "linux.env"
            conf.write_text("HYMNRO_GAME=" + hymnro_launcher.shlex.quote(str(game)) + "\n")
            with patch.object(hymnro_launcher, "CONF", conf), \
                 patch.object(hymnro_launcher, "ROOT", root / "other"), \
                 patch.object(hymnro_launcher.Path, "cwd", return_value=root / "other"), \
                 patch.object(hymnro_launcher.sys, "argv", [str(root / "other/launcher")]), \
                 patch.dict(os.environ, {"APPIMAGE": ""}), \
                 patch.object(hymnro_launcher.HymnROLauncher, "active_hymnro_processes", return_value=[]), \
                 patch.object(hymnro_launcher.QFileDialog, "getExistingDirectory", return_value=str(moved)):
                window = hymnro_launcher.HymnROLauncher()
                self.assertTrue(window.choose_game_button.isHidden())
                (game / "HymnRO.exe").unlink()
                window.update_action_states()
                self.assertFalse(window.choose_game_button.isHidden())
                self.assertIn("(not found)", window.config_summary.text())
                self.assertTrue(window.choose_game_directory())
                self.assertTrue(window.choose_game_button.isHidden())
                self.assertEqual(window.detect_game_directory(), moved)
                window.close()

    def test_missing_game_does_not_start_commands(self):
        with tempfile.TemporaryDirectory() as temporary, \
             patch.object(hymnro_launcher, "CONF", Path(temporary) / "linux.env"), \
             patch.object(hymnro_launcher.HymnROLauncher, "active_hymnro_processes", return_value=[]), \
             patch.object(hymnro_launcher.HymnROLauncher, "detect_game_directory", return_value=None):
            window = hymnro_launcher.HymnROLauncher()
            window.process_runner = Mock()
            window.process_runner.is_running.return_value = False
            window.play()
            window.install()
            window.check()
            window.process_runner.start.assert_not_called()
            self.assertFalse(window.choose_game_button.isHidden())
            self.assertFalse(window.requirement_check_pending)
            self.assertEqual(window.check_button.text(), "Check")
            self.assertEqual(window.requirement_labels["game"].text(), "Game folder not found")
            window.close()

    def test_canceling_folder_selection_does_not_open_window(self):
        window = Mock()
        window.detect_game_directory.return_value = None
        with patch.object(hymnro_launcher.sys, "argv", ["launcher"]), \
             patch.object(hymnro_launcher, "QApplication"), \
             patch.object(hymnro_launcher, "HymnROLauncher", return_value=window), \
             patch.object(window, "choose_game_directory", return_value=False):
            hymnro_launcher.main()
        window.show.assert_not_called()

    def test_selected_folder_is_forwarded_to_setup_and_play(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            game = root / "new game"
            game.mkdir()
            (game / "HymnRO.exe").touch()
            (game / "HymnRO Patcher.exe").touch()
            with patch.object(hymnro_launcher, "CONF", root / "linux.env"), \
                 patch.object(hymnro_launcher.HymnROLauncher, "active_hymnro_processes", return_value=[]):
                window = hymnro_launcher.HymnROLauncher()
                window.selected_game_directory = game
                window.process_runner = Mock()
                window.process_runner.is_running.return_value = False
                window.run_script(["--wine", "winecfg"])
                args = window.process_runner.start.call_args.args[0]
                self.assertEqual(args[-4:], ["--game-dir", str(game), "--wine", "winecfg"])
                window.install()
                args = window.process_runner.start.call_args.args[0]
                self.assertEqual(args[-3:], ["--no-run", "--dir", str(game)])
                window.close()

    def test_save_failure_does_not_change_selected_folder(self):
        with tempfile.TemporaryDirectory() as temporary:
            game = Path(temporary) / "game"
            game.mkdir()
            (game / "HymnRO.exe").touch()
            (game / "HymnRO Patcher.exe").touch()
            with patch.object(hymnro_launcher, "CONF", Path(temporary) / "linux.env"), \
                 patch.object(hymnro_launcher.HymnROLauncher, "active_hymnro_processes", return_value=[]), \
                 patch.object(hymnro_launcher.QFileDialog, "getExistingDirectory", return_value=str(game)), \
                 patch.object(hymnro_launcher.tempfile, "NamedTemporaryFile", side_effect=OSError("read-only")), \
                 patch.object(hymnro_launcher.QMessageBox, "critical") as error:
                window = hymnro_launcher.HymnROLauncher()
                self.assertFalse(window.choose_game_directory())
                self.assertIsNone(window.selected_game_directory)
                self.assertIn("read-only", error.call_args.args[2])
                window.close()


if __name__ == "__main__":
    unittest.main()
