#!/usr/bin/env python3
"""Native desktop frontend for the HymnRO Linux installer and launcher scripts."""

import os
import re
import shlex
import signal
import shutil
import sys
from pathlib import Path

from hymnro_profile import reset_profile
from hymnro_wine import prepare_wine_command

from PyQt6.QtCore import QProcess, QProcessEnvironment, QSize, QTimer, Qt
from PyQt6.QtWidgets import (
    QApplication,
    QCheckBox,
    QFileDialog,
    QDialog,
    QFormLayout,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)


FROZEN = hasattr(sys, "_MEIPASS")
ROOT = Path(sys._MEIPASS) if FROZEN else Path(__file__).resolve().parent.parent
SCRIPTS = ROOT if FROZEN else ROOT / "scripts"
RUNNER = SCRIPTS / "run_hymnro.sh"
INSTALLER = SCRIPTS / "installer_hymnro_debian.sh"
CONF = Path(os.environ.get("HYMNRO_CONF", Path.home() / ".config/hymnro/linux.env"))
VERSION = "1.0.2"


class ProcessRunner:
    def __init__(self, log, status, on_changed, on_finished, on_output):
        self.log = log
        self.status = status
        self.on_changed = on_changed
        self.on_finished = on_finished
        self.on_output = on_output
        self.process = None
        self.process_group_id = None
        self.uses_setsid = False

    def start(self, args, *, cwd=None, env=None, isolate=False):
        if self.is_running():
            self.status.setText("Another command is still running")
            return

        self.append_log_line("$ " + " ".join(shlex.quote(arg) for arg in args))
        self.status.setText("Running...")
        self.process = QProcess(self.log)
        self.process.setWorkingDirectory(str(cwd or ROOT))
        if env is not None:
            process_env = QProcessEnvironment()
            for key, value in env.items():
                process_env.insert(key, value)
            self.process.setProcessEnvironment(process_env)
        self.process.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
        self.process.setInputChannelMode(QProcess.InputChannelMode.ManagedInputChannel)
        self.process.readyRead.connect(self.read_output)
        self.process.started.connect(self.started)
        self.process.finished.connect(self.finished)
        self.process.errorOccurred.connect(self.process_error)
        setsid = shutil.which("setsid")
        self.uses_setsid = bool(setsid and (args[0] == "bash" or isolate))
        if self.uses_setsid:
            self.process.start(setsid, args)
        else:
            self.process.start(args[0], args[1:])
        self.on_changed()

    def started(self):
        if self.uses_setsid:
            self.process_group_id = self.process.processId()
        self.on_changed()

    def read_output(self):
        if self.process:
            text = bytes(self.process.readAll()).decode("utf-8", "replace")
            self.log.moveCursor(self.log.textCursor().MoveOperation.End)
            self.log.insertPlainText(text)
            self.log.verticalScrollBar().setValue(self.log.verticalScrollBar().maximum())
            self.on_output(text)

    def finished(self, code, _exit_status):
        self.read_output()
        self.process_group_id = None
        self.status.setText(f"Finished (exit code {code})")
        self.on_changed()
        self.on_finished(code)

    def process_error(self, _error):
        if self.process:
            self.status.setText(f"Could not start process: {self.process.errorString()}")
            self.process_group_id = None
        self.on_changed()
        self.on_finished(-1)

    def is_running(self):
        return self.process is not None and self.process.state() != QProcess.ProcessState.NotRunning

    def send_input(self, text):
        if not self.is_running() or not self.process:
            return
        payload = (text + "\n").encode("utf-8")
        if self.process.write(payload) == -1:
            self.log.appendPlainText("Could not send input to the running command.")
            return
        self.append_log_line("> " + text)

    def append_log_line(self, text):
        self.log.moveCursor(self.log.textCursor().MoveOperation.End)
        current = self.log.toPlainText()
        if current and not current.endswith("\n"):
            self.log.insertPlainText("\n")
        self.log.insertPlainText(text + "\n")
        self.log.verticalScrollBar().setValue(self.log.verticalScrollBar().maximum())

    def stop(self):
        if self.process and self.process.state() != QProcess.ProcessState.NotRunning:
            if self.process_group_id:
                try:
                    os.killpg(self.process_group_id, signal.SIGTERM)
                except ProcessLookupError:
                    pass
                except PermissionError as error:
                    self.log.appendPlainText(f"Could not stop command: {error}")
                    self.process.terminate()
            else:
                self.process.terminate()
            self.status.setText("Stopping...")
            QTimer.singleShot(3000, self.kill_if_running)
        self.on_changed()

    def kill_if_running(self):
        if self.process and self.process.state() != QProcess.ProcessState.NotRunning:
            if self.process_group_id:
                try:
                    os.killpg(self.process_group_id, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                except PermissionError as error:
                    self.log.appendPlainText(f"Could not force-stop command: {error}")
            self.process.kill()


class HymnROLauncher(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("HymnRO Linux Launcher")
        self.setWindowFlag(Qt.WindowType.WindowMaximizeButtonHint, False)
        self.compact_window_size = QSize(900, 650)
        self.expanded_window_size = QSize(1000, 700)
        self.setFixedSize(self.compact_window_size)

        central = QWidget()
        layout = QVBoxLayout(central)
        layout.setContentsMargins(18, 18, 18, 12)

        heading = QLabel("HymnRO Linux Launcher")
        heading.setObjectName("heading")
        layout.addWidget(heading)

        description = QLabel("Install and manage the Linux runtime, then launch HymnRO.")
        description.setObjectName("description")
        layout.addWidget(description)

        self.status = QLabel("Ready")
        self.status.setObjectName("status")

        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.log.setMaximumBlockCount(10000)
        self.logs_visible = False
        self.expected_gpu_description = "Checking…"
        self.process_runner = ProcessRunner(
            self.log,
            self.status,
            self.update_action_states,
            self.command_finished,
            self.handle_process_output,
        )
        self.command_controls = []
        self.stop_buttons = []
        self.input_controls = []
        self.requirement_check_pending = False
        self.install_check_pending = False
        self.install_progress_active = False
        self.install_progress_buffer = ""
        self.install_progress_step = 0
        self.install_progress_total = 0
        self.requirement_output_buffer = ""
        self.requirement_progress_lines = []
        self.command_activity_buffer = ""
        self.prompt_buffer = ""
        self.last_prompt = ""
        self.prompt_dialog = None

        self.tabs = QTabWidget()
        self.launcher_tab_index = self.tabs.addTab(self.build_launch_tab(), "Launcher")
        self.tabs.addTab(self.build_tools_tab(), "Tools")
        self.tabs.addTab(self.build_about_tab(), "About")
        layout.addWidget(self.tabs, 1)
        layout.addWidget(self.status)
        self.setCentralWidget(central)

        self.apply_theme()
        self.refresh_status()

        self.process_timer = QTimer(self)
        self.process_timer.timeout.connect(self.update_action_states)
        self.process_timer.start(1000)
        QTimer.singleShot(100, self.check_on_startup)

    def apply_theme(self):
        self.setStyleSheet("""
            QWidget {
                background: #202a35;
                color: #e7edf3;
                font-size: 13px;
            }
            QLabel#heading {
                font-size: 25px;
                font-weight: 700;
            }
            QLabel#description, QLabel#status {
                color: #b7c1cc;
            }
            QLabel#configSummary {
                background: #18212b;
                border: 1px solid #3b4855;
                border-radius: 5px;
                padding: 6px;
                color: #c5d0dc;
                font-size: 11px;
            }
            QFrame#launcherPanel {
                background: #252f3a;
                border: 1px solid #3b4855;
                border-radius: 5px;
            }
            QFrame#aboutCard {
                background: #252f3a;
                border: 1px solid #3b4855;
                border-radius: 7px;
            }
            QLabel#aboutNotice {
                background: #183044;
                border: 1px solid #3b6785;
                border-radius: 6px;
                padding: 10px;
                font-weight: 600;
            }
            QLabel#aboutSectionTitle {
                font-size: 19px;
                font-weight: 700;
            }
            QTabWidget::pane {
                border: 1px solid #3b4855;
                background: #252f3a;
            }
            QTabBar::tab {
                background: #2a3744;
                padding: 9px 18px;
                margin-right: 2px;
            }
            QTabBar::tab:selected {
                background: #3b5268;
            }
            QPushButton {
                background: #344656;
                border: 1px solid #526575;
                border-radius: 5px;
                padding: 9px 12px;
            }
            QPushButton:hover {
                background: #40596e;
            }
            QPushButton:disabled {
                color: #8795a1;
            }
            QPushButton#primaryAction {
                background: #315d7b;
                border: 1px solid #6688a3;
                font-size: 16px;
                font-weight: 700;
            }
            QPushButton#primaryAction:hover {
                background: #3b6d90;
            }
            QLineEdit, QPlainTextEdit {
                background: #171f27;
                border: 1px solid #3b4855;
                border-radius: 4px;
                padding: 6px;
                selection-background-color: #527a9c;
            }
            QPlainTextEdit {
                font-family: monospace;
                font-size: 11px;
            }
            QProgressBar {
                background: #171f27;
                border: 1px solid #3b4855;
                border-radius: 4px;
                color: #e7edf3;
                text-align: center;
                min-height: 16px;
            }
            QProgressBar::chunk {
                background: #4b8db5;
                border-radius: 3px;
            }
            QCheckBox { spacing: 8px; }
        """)

    def build_launch_tab(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(8)

        columns = QHBoxLayout()
        columns.setSpacing(10)

        actions_panel = QFrame()
        actions_panel.setObjectName("launcherPanel")
        actions_layout = QVBoxLayout(actions_panel)
        actions_layout.setContentsMargins(10, 10, 10, 10)
        actions_layout.setSpacing(8)

        self.nvidia = QCheckBox("Use NVIDIA GPU offload")
        self.nvidia.setToolTip(
            "When enabled, use NVIDIA PRIME offload. When unchecked, prefer the "
            "integrated GPU if one is detected."
        )
        self.nvidia.toggled.connect(self.gpu_selection_changed)

        actions_title = QLabel("Quick actions")
        actions_title.setStyleSheet("font-weight: 700;")
        actions_layout.addWidget(actions_title)

        play = QPushButton("Play HymnRO")
        play.setMinimumHeight(42)
        play.setObjectName("primaryAction")
        play.clicked.connect(self.play)
        actions_layout.addWidget(play)
        self.command_controls.append(play)

        action_buttons = QHBoxLayout()
        for title, callback in (("Patch Only", self.patch), ("Game Setup", self.setup)):
            button = QPushButton(title)
            button.setMinimumHeight(36)
            button.clicked.connect(callback)
            action_buttons.addWidget(button)
            self.command_controls.append(button)
        actions_layout.addLayout(action_buttons)

        install = QPushButton("Install HymnRO Runners")
        install.setToolTip("Install or repair HymnRO runners and Linux runtime components.")
        install.setMinimumHeight(36)
        install.clicked.connect(self.install)
        actions_layout.addWidget(install)
        self.install_button = install
        self.command_controls.append(install)

        self.install_progress_status = QLabel("Installation progress")
        self.install_progress_status.setObjectName("description")
        self.install_progress_status.setVisible(False)
        actions_layout.addWidget(self.install_progress_status)
        self.install_progress = QProgressBar()
        self.install_progress.setRange(0, 100)
        self.install_progress.setValue(0)
        self.install_progress.setToolTip(
            "The bar stays active during setup; the label shows the current installer stage."
        )
        self.install_progress.setVisible(False)
        actions_layout.addWidget(self.install_progress)

        actions_layout.addStretch()
        columns.addWidget(actions_panel, 1)

        requirements_panel = QFrame()
        requirements_panel.setObjectName("launcherPanel")
        requirements_layout = QVBoxLayout(requirements_panel)
        requirements_layout.setContentsMargins(10, 10, 10, 10)
        requirements_layout.setSpacing(8)

        requirements_header = QHBoxLayout()
        requirements_title = QLabel("Requirements")
        requirements_title.setStyleSheet("font-weight: 700;")
        requirements_header.addWidget(requirements_title)
        requirements_header.addStretch()
        check = QPushButton("Check")
        self.check_button = check
        check.clicked.connect(self.check)
        check.setMinimumHeight(30)
        requirements_header.addWidget(check)
        requirements_layout.addLayout(requirements_header)
        self.command_controls.append(check)

        grid = QGridLayout()
        grid.setVerticalSpacing(6)
        grid.setColumnStretch(0, 1)
        self.requirement_labels = {}
        requirements = (
            ("game", "Game files"),
            ("runners", "Proton runners"),
            ("prefixes", "Wine prefixes"),
            ("webview2", "WebView2 runtime"),
            ("appcompat", "Application compatibility"),
            ("gpu", "Graphics device"),
            ("vulkan", "32-bit Vulkan driver"),
            ("render_tools", "Render probe tools"),
            ("overall", "Overall preflight"),
        )
        for row, (key, title) in enumerate(requirements):
            name = QLabel(title)
            state = QLabel("Not checked")
            state.setMinimumWidth(116)
            state.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            state.setToolTip("Run Check to inspect this requirement.")
            grid.addWidget(name, row, 0)
            grid.addWidget(state, row, 1)
            self.requirement_labels[key] = state
        requirements_layout.addLayout(grid)
        self.config_summary = QLabel()
        self.config_summary.setObjectName("configSummary")
        self.config_summary.setWordWrap(False)
        self.config_summary.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.config_summary.setMinimumHeight(78)
        self.config_summary.setMaximumHeight(86)
        requirements_layout.addWidget(self.config_summary)
        requirements_layout.addWidget(self.nvidia)
        self.nvidia.setVisible(False)
        self.command_controls.append(self.nvidia)
        requirements_layout.addStretch()
        columns.addWidget(requirements_panel, 1)
        layout.addLayout(columns, 1)

        self.log_panel = QFrame()
        self.log_panel.setObjectName("launcherPanel")
        log_panel_layout = QVBoxLayout(self.log_panel)
        log_panel_layout.setContentsMargins(14, 12, 14, 12)
        log_panel_layout.setSpacing(10)

        log_header = QHBoxLayout()
        log_header.setSpacing(10)
        log_title = QLabel("Command logs")
        log_title.setStyleSheet("font-weight: 700;")
        log_header.addWidget(log_title)
        log_header.addStretch()
        clear = QPushButton("Clear")
        clear.clicked.connect(self.log.clear)
        clear.setMinimumSize(72, 36)
        respond = QPushButton("Respond")
        respond.setToolTip("Answer the current installer or command prompt.")
        respond.clicked.connect(self.open_prompt_dialog)
        respond.setMinimumSize(90, 36)
        stop = QPushButton("Stop Command")
        stop.clicked.connect(self.stop)
        stop.setMinimumSize(126, 36)
        log_header.addWidget(clear)
        log_header.addWidget(respond)
        log_header.addWidget(stop)
        log_panel_layout.addLayout(log_header)
        self.stop_buttons.append(stop)
        self.input_controls.append(respond)

        self.log.setMinimumHeight(118)
        self.log.setMaximumHeight(180)
        log_panel_layout.addWidget(self.log)
        self.log_panel.setVisible(False)
        layout.addWidget(self.log_panel)

        logs_toggle_layout = QHBoxLayout()
        logs_toggle_layout.addStretch()
        self.logs_toggle_button = QPushButton("Show logs")
        self.logs_toggle_button.clicked.connect(self.toggle_logs)
        logs_toggle_layout.addWidget(self.logs_toggle_button)
        layout.addLayout(logs_toggle_layout)
        return page

    def build_tools_tab(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(18, 18, 18, 18)
        layout.setSpacing(12)

        reset = QPushButton("Reset WebView2 profile")
        reset.clicked.connect(self.reset_profile)
        wine = QPushButton("Run Wine command...")
        wine.clicked.connect(self.wine_command)
        stop = QPushButton("Stop current command")
        stop.clicked.connect(self.stop)
        for button in (reset, wine, stop):
            button.setMinimumHeight(38)
            layout.addWidget(button)

        form = QFormLayout()
        self.probe_runner = QLineEdit(self.config_value("HYMNRO_CLIENT_RUNNER"))
        self.probe_runner.setPlaceholderText("Path to Proton runner directory")
        browse_runner = QPushButton("Browse...")
        browse_runner.clicked.connect(self.choose_probe_runner)
        runner_row = QHBoxLayout()
        runner_row.addWidget(self.probe_runner, 1)
        runner_row.addWidget(browse_runner)
        form.addRow("Probe runner:", runner_row)

        probe_buttons = QHBoxLayout()
        render = QPushButton("WebView2 render probe")
        render.clicked.connect(self.render_test)
        gepard = QPushButton("Gepard compatibility probe")
        gepard.clicked.connect(self.gepard_test)
        probe_buttons.addWidget(render)
        probe_buttons.addWidget(gepard)
        layout.addLayout(form)
        layout.addLayout(probe_buttons)

        token_form = QFormLayout()
        self.token_file = QLineEdit()
        self.token_file.setPlaceholderText("Select a captured launch file")
        browse_token = QPushButton("Browse...")
        browse_token.clicked.connect(self.choose_token_file)
        token_row = QHBoxLayout()
        token_row.addWidget(self.token_file, 1)
        token_row.addWidget(browse_token)
        token_form.addRow("Client launch file:", token_row)
        replay = QPushButton("Replay captured client launch")
        replay.clicked.connect(self.replay_client)
        layout.addLayout(token_form)
        layout.addWidget(replay)
        self.command_controls.extend(
            (
                reset,
                wine,
                browse_runner,
                self.probe_runner,
                render,
                gepard,
                browse_token,
                self.token_file,
                replay,
            )
        )
        self.stop_buttons.append(stop)
        layout.addStretch()
        return page

    def build_about_tab(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(18, 18, 18, 18)
        layout.setSpacing(10)

        heading = QLabel("HymnRO Linux Launcher")
        heading.setObjectName("heading")
        layout.addWidget(heading)
        subtitle = QLabel("Your control center for running HymnRO on Linux.")
        subtitle.setObjectName("description")
        layout.addWidget(subtitle)

        notice = QLabel(
            "<b>Unofficial community launcher.</b> This does not replace the HymnRO Patcher. "
            "The official patcher still handles game updates, authentication, and launching."
        )
        notice.setObjectName("aboutNotice")
        notice.setWordWrap(True)
        layout.addWidget(notice)

        cards = QHBoxLayout()
        cards.setSpacing(12)
        features_card = QFrame()
        features_card.setObjectName("aboutCard")
        features_layout = QVBoxLayout(features_card)
        features_layout.setContentsMargins(16, 14, 16, 14)
        features_layout.setSpacing(8)
        features_title = QLabel("Features")
        features_title.setObjectName("aboutSectionTitle")
        features_layout.addWidget(features_title)
        features = QLabel(
            "<b>Launch and manage</b>"
            "<ul>"
            "<li>Play, patch, or open Game Setup from one launcher.</li>"
            "<li>Relay launches through the HymnRO Patcher by default.</li>"
            "<li>Find and validate your existing local game files; never downloads the game.</li>"
            "</ul>"
            "<b>Choose your graphics</b>"
            "<ul>"
            "<li>Switch between the detected integrated GPU and NVIDIA PRIME offload.</li>"
            "<li>See the expected GPU for setup and game before launching.</li>"
            "</ul>"
            "<b>Stay informed</b>"
            "<ul>"
            "<li>Install or repair runners, prefixes, WebView2, and compatibility settings.</li>"
            "<li>Check requirements, probe WebView2 and Gepard, and reset the WebView2 profile.</li>"
            "<li>Follow setup progress, logs, prompts, and running commands.</li>"
            "</ul>"
        )
        features.setTextFormat(Qt.TextFormat.RichText)
        features.setWordWrap(True)
        features_layout.addWidget(features)
        features_layout.addStretch()
        cards.addWidget(features_card, 2)

        credits_card = QFrame()
        credits_card.setObjectName("aboutCard")
        credits_layout = QVBoxLayout(credits_card)
        credits_layout.setContentsMargins(16, 14, 16, 14)
        credits_layout.setSpacing(8)
        credits_title = QLabel("Credits")
        credits_title.setObjectName("aboutSectionTitle")
        credits_layout.addWidget(credits_title)
        version = QLabel(f"Version {VERSION}")
        version.setObjectName("description")
        credits_layout.addWidget(version)
        credits = QLabel(
            "<b>Initial Linux scripts</b><br>"
            '<a style="color:#7dc8ff;" href="https://github.com/ETomberg391">Dundell2</a>'
            "<p>Original installation and run scripts.</p>"
            "<b>Launcher and continued development</b><br>"
            '<a style="color:#7dc8ff;" href="https://github.com/vavedev">vavedev</a>'
            "<p>Launcher, maintenance, and subsequent updates.</p>"
        )
        credits.setOpenExternalLinks(True)
        credits.setTextFormat(Qt.TextFormat.RichText)
        credits.setWordWrap(True)
        credits_layout.addWidget(credits)
        credits_layout.addStretch()
        cards.addWidget(credits_card, 1)
        layout.addLayout(cards, 1)
        layout.addStretch()
        return page

    def config_value(self, key):
        if not CONF.exists():
            return ""
        for raw in CONF.read_text(encoding="utf-8", errors="replace").splitlines():
            line = raw.strip()
            if line.startswith(key + "="):
                value = line.split("=", 1)[1].strip()
                if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
                    value = value[1:-1]
                return value
        return ""

    def refresh_status(self):
        if not hasattr(self, "config_summary"):
            return
        detected_game = self.detect_game_directory()
        configured_game = self.config_value("HYMNRO_GAME")
        game_path = str(detected_game or configured_game or "(not detected)")
        client_runner = self.config_value("HYMNRO_CLIENT_RUNNER")
        launcher_runner = self.config_value("HYMNRO_LAUNCHER_RUNNER")
        umu = self.config_value("HYMNRO_UMU") or "umu-run"
        self.config_summary.setText(
            f"Game: {game_path}\n"
            f"Client: {Path(client_runner).name or '(not configured)'}\n"
            f"Patcher: {Path(launcher_runner).name or '(not configured)'}\n"
            f"Expected GPU: {self.expected_gpu_description}"
        )
        self.config_summary.setToolTip(
            f"Game: {game_path}\nClient Proton: {client_runner or '(not configured)'}\n"
            f"Launcher Proton: {launcher_runner or '(not configured)'}\n"
            f"Expected GPU: {self.expected_gpu_description}\numu-run: {umu}"
        )
        if hasattr(self, "probe_runner"):
            self.probe_runner.setText(client_runner)
        self.update_install_button_text()
        self.update_action_states()

    def center_on_screen(self):
        screen = self.screen() or QApplication.primaryScreen()
        if screen:
            frame = self.frameGeometry()
            frame.moveCenter(screen.availableGeometry().center())
            self.move(frame.topLeft())

    @staticmethod
    def is_game_directory(path):
        return (path / "HymnRO.exe").is_file() and (path / "HymnRO Patcher.exe").is_file()

    def detect_game_directory(self):
        appimage_path = os.environ.get("APPIMAGE")
        if appimage_path:
            appimage_dir = Path(appimage_path).resolve().parent
            if self.is_game_directory(appimage_dir):
                return appimage_dir

        configured = self.config_value("HYMNRO_GAME")
        candidates = []
        if configured:
            candidates.append(Path(configured))
        appimage_path = os.environ.get("APPIMAGE")
        if appimage_path:
            candidates.append(Path(appimage_path).resolve().parent)
        candidates.extend(
            (
                Path.cwd(),
                Path(sys.argv[0]).resolve().parent,
                ROOT.resolve().parent if getattr(sys, "_MEIPASS", None) else ROOT.resolve(),
            )
        )

        seen = set()
        skipped = {".", "prefixes", "runtimes", "downloads", "logs"}
        for candidate in candidates:
            try:
                candidate = candidate.expanduser().resolve()
            except OSError:
                continue
            if candidate in seen:
                continue
            seen.add(candidate)
            if self.is_game_directory(candidate):
                return candidate
            try:
                children = sorted(candidate.iterdir())
            except OSError:
                continue
            for child in children:
                if child.name.startswith(".") or child.name.casefold() in skipped or not child.is_dir():
                    continue
                if self.is_game_directory(child):
                    return child.resolve()
        return None

    @staticmethod
    def active_hymnro_processes():
        active = []
        try:
            entries = os.scandir("/proc")
        except OSError:
            return active
        with entries:
            for entry in entries:
                if not entry.name.isdigit() or int(entry.name) == os.getpid():
                    continue
                try:
                    command = Path(entry.path, "cmdline").read_bytes().replace(b"\0", b" ").decode(
                        "utf-8", "replace"
                    ).casefold()
                except OSError:
                    continue
                if "hymnro patcher.exe" in command:
                    active.append("patcher")
                elif "hymnro.exe" in command:
                    active.append("game")
        return active

    def update_action_states(self):
        if not hasattr(self, "command_controls"):
            return
        command_running = self.process_runner.is_running()
        active_processes = self.active_hymnro_processes()
        blocked = command_running or bool(active_processes)
        for control in self.command_controls:
            control.setEnabled(not blocked)
        for button in self.stop_buttons:
            button.setEnabled(command_running)
        if active_processes and not command_running:
            names = " and ".join(sorted(set(active_processes)))
            self.status.setText(f"HymnRO {names} is already running; close it to enable actions.")
        elif not blocked and (
            "already running" in self.status.text()
            or self.status.text() in ("Running...", "Stopping...")
        ):
            self.status.setText("Ready")
        for control in self.input_controls:
            control.setEnabled(command_running)

    def run_script(self, args):
        self.tabs.setCurrentIndex(self.launcher_tab_index)
        if not RUNNER.is_file():
            self.log.appendPlainText(f"Launcher script not found: {RUNNER}")
            self.expected_gpu_description = "Unavailable (runner script missing)"
            self.refresh_status()
            if self.requirement_check_pending:
                self.requirement_check_pending = False
                self.check_button.setText("Check")
                for key, state in self.requirement_labels.items():
                    if key == "overall":
                        continue
                    state.setText("Not checked")
                    state.setStyleSheet("color: #b7c1cc;")
                    state.setToolTip("The preflight script is unavailable.")
                self.set_requirement_status(
                    "overall", False, f"Launcher script not found: {RUNNER}"
                )
                self.update_install_button_text()
                self.status.setText("Preflight script is missing")
            return
        self.prompt_buffer = ""
        self.last_prompt = ""
        self.command_activity_buffer = ""
        self.process_runner.start(["bash", str(RUNNER), *args])

    def toggle_logs(self):
        self.logs_visible = not self.logs_visible
        self.log_panel.setVisible(self.logs_visible)
        self.logs_toggle_button.setText("Hide logs" if self.logs_visible else "Show logs")
        target_size = (
            self.expanded_window_size if self.logs_visible else self.compact_window_size
        )
        if self.logs_visible:
            screen = self.screen() or QApplication.primaryScreen()
            if screen:
                available = screen.availableGeometry()
                target_size = QSize(
                    min(
                        target_size.width(),
                        max(self.compact_window_size.width(), available.width() - 32),
                    ),
                    min(
                        target_size.height(),
                        max(self.compact_window_size.height(), available.height() - 40),
                    ),
                )
        self.setFixedSize(target_size)
        self.center_on_screen()

    def install(self):
        self.tabs.setCurrentIndex(self.launcher_tab_index)
        if not INSTALLER.is_file():
            self.log.appendPlainText(f"Installer script not found: {INSTALLER}")
            self.status.setText("Installer script is missing")
            return
        args = ["--no-run"]  # the GUI runs its own check afterwards
        game_dir = self.detect_game_directory()
        if game_dir:
            args += ["--dir", str(game_dir)]
        self.prompt_buffer = ""
        self.last_prompt = ""
        self.command_activity_buffer = ""
        self.install_check_pending = True
        self.install_progress_active = True
        self.install_progress_buffer = ""
        self.install_progress_step = 0
        self.install_progress_total = 0
        self.install_progress_status.setText("Preparing installation…")
        self.install_progress.setRange(0, 0)
        self.install_progress.setFormat("")
        self.install_progress_status.setVisible(True)
        self.install_progress.setVisible(True)
        self.process_runner.start(["bash", str(INSTALLER), *args])
        if self.process_runner.is_running():
            self.status.setText("Installing HymnRO runners…")

    def nvidia_args(self):
        return ["--nvidia"] if self.nvidia.isChecked() else []

    def play(self):
        args = self.nvidia_args()
        self.run_script(args)

    def patch(self):
        self.run_script(["--patch", *self.nvidia_args()])

    def setup(self):
        self.run_script(["--setup", *self.nvidia_args()])

    def check(self):
        self.requirement_check_pending = True
        self.requirement_output_buffer = ""
        self.requirement_progress_lines = []
        self.reset_requirement_status()
        self.expected_gpu_description = "Checking…"
        self.refresh_status()
        self.run_script(["--check", *self.nvidia_args()])
        if self.process_runner.is_running():
            self.status.setText("Checking requirements…")

    def gpu_selection_changed(self):
        self.check()

    def check_on_startup(self):
        if not self.detect_game_directory():
            self.expected_gpu_description = "Unavailable (game folder not found)"
            self.refresh_status()
            for state in self.requirement_labels.values():
                state.setText("Game folder not found")
                state.setStyleSheet("color: #f08a8a;")
                state.setToolTip(
                    "The launcher requires HymnRO.exe and HymnRO Patcher.exe "
                    "in a configured or detected game folder."
                )
            self.status.setText("HymnRO game folder not found")
            self.update_install_button_text()
            return
        if self.active_hymnro_processes():
            self.expected_gpu_description = "Close HymnRO to check"
            self.refresh_status()
            for state in self.requirement_labels.values():
                state.setText("Close game to check")
                state.setStyleSheet("color: #f5cb70;")
                state.setToolTip("Requirements are not checked while HymnRO is running.")
            self.status.setText("Close HymnRO to check requirements")
            self.update_install_button_text()
            return
        self.check()

    def reset_profile(self):
        self.tabs.setCurrentIndex(self.launcher_tab_index)
        if self.process_runner.is_running() or self.active_hymnro_processes():
            self.status.setText("Close HymnRO before resetting the WebView2 profile")
            return
        prefix = self.config_value("HYMNRO_LAUNCHER_PFX")
        if not prefix:
            self.status.setText("Launcher prefix is not configured")
            self.log.appendPlainText("Cannot reset WebView2 profile: launcher prefix is not configured.")
            return
        try:
            parked = reset_profile(Path(prefix))
        except (OSError, RuntimeError) as error:
            self.log.appendPlainText(f"Could not reset WebView2 profile: {error}")
            self.status.setText("WebView2 profile reset failed; see logs")
            return
        self.log.appendPlainText(f"WebView2 profile parked in {parked}")
        self.log.appendPlainText("The patcher will create a new profile on its next start.")
        self.status.setText("WebView2 profile reset")

    def wine_command(self):
        text, accepted = QInputDialog.getText(
            self, "Wine command", "Command and arguments:", text="winecfg"
        )
        if accepted and text.strip():
            self.tabs.setCurrentIndex(self.launcher_tab_index)
            config = {
                key: self.config_value(key)
                for key in (
                    "HYMNRO_GAME", "HYMNRO_LAUNCHER_RUNNER", "HYMNRO_LAUNCHER_PFX",
                    "HYMNRO_UMU", "HYMNRO_WV2_FOLDER",
                )
            }
            try:
                args, game, env = prepare_wine_command(config, shlex.split(text), os.environ)
            except (OSError, ValueError) as error:
                self.log.appendPlainText(f"Could not start Wine command: {error}")
                self.status.setText("Wine command failed; see logs")
                return
            self.prompt_buffer = ""
            self.last_prompt = ""
            self.command_activity_buffer = ""
            self.process_runner.start(args, cwd=game, env=env, isolate=True)

    def stop(self):
        self.process_runner.stop()

    def handle_process_output(self, text):
        if self.install_progress_active:
            self.install_progress_buffer += text.replace("\r", "\n")
            while "\n" in self.install_progress_buffer:
                line, self.install_progress_buffer = self.install_progress_buffer.split("\n", 1)
                self.update_install_progress(line)
        else:
            self.update_command_activity(text)

        if self.requirement_check_pending:
            self.requirement_output_buffer += text.replace("\r", "\n")
            while "\n" in self.requirement_output_buffer:
                line, self.requirement_output_buffer = self.requirement_output_buffer.split("\n", 1)
                self.update_requirement_progress(line)

        self.prompt_buffer = (self.prompt_buffer + text)[-2000:]
        if not self.process_runner.is_running() or self.prompt_dialog:
            return
        line = self.prompt_buffer.rsplit("\n", 1)[-1]
        prompt = re.sub(r"\x1b\[[0-?]*[ -/]*[@-~]", "", line).strip()
        lowered = prompt.casefold()
        known_prompt = "game folder (needs hymnro.exe" in lowered
        if known_prompt and prompt.endswith(":") and prompt != self.last_prompt:
            self.last_prompt = prompt
            QTimer.singleShot(0, self.open_prompt_dialog)

    def update_install_progress(self, raw_line):
        line = re.sub(r"\x1b\[[0-?]*[ -/]*[@-~]", "", raw_line).strip()
        match = re.match(r"^==\s*(\d+)\s*/\s*(\d+)\s*(.*)$", line)
        if match:
            self.install_progress_step = int(match.group(1))
            self.install_progress_total = int(match.group(2))
            title = match.group(3).strip()
            self.install_progress.setRange(0, 0)
            self.install_progress.setFormat("")
            self.install_progress_status.setText(
                f"Installing · step {self.install_progress_step}/"
                f"{self.install_progress_total}: {title}"
            )
            self.status.setText(
                f"Installing: step {self.install_progress_step}/"
                f"{self.install_progress_total} — {title}"
            )
        elif "setup complete" in line.casefold():
            total = self.install_progress_total
            if total:
                self.install_progress.setRange(0, total)
                self.install_progress.setValue(total)
                self.install_progress.setFormat(f"All {total} stages complete")
            self.install_progress_status.setText(
                "Installation complete; starting the launcher…" if "starting run_hymnro" in line
                else "Installation complete."
            )
            self.status.setText(self.install_progress_status.text())
            self.install_progress_active = False

    def update_command_activity(self, text):
        self.command_activity_buffer = (self.command_activity_buffer + text)[-4000:]
        lowered = self.command_activity_buffer.casefold()
        activities = (
            ("patcher starting on", "Starting HymnRO Patcher…"),
            (
                "rendering takes 1 to 6 minutes here",
                "Patcher WebView2 is loading; this can take 1–6 minutes…",
            ),
            (
                "waiting up to 15 min for the patcher to spawn",
                "Waiting for Patcher login; WebView2 may need up to 6 minutes…",
            ),
            ("captured launch:", "Patcher login complete; preparing the game client…"),
            ("relaunching the same command line", "Starting the HymnRO client…"),
            ("starting hymnro.exe", "Starting the HymnRO client…"),
        )
        matches = [
            (lowered.rfind(marker), status)
            for marker, status in activities
            if marker in lowered
        ]
        if matches:
            self.status.setText(max(matches)[1])

    def update_requirement_progress(self, raw_line):
        line = re.sub(r"\x1b\[[0-?]*[ -/]*[@-~]", "", raw_line).strip()
        if not line:
            return
        self.requirement_progress_lines.append(line)

        def checking(key, description, detail=""):
            state = self.requirement_labels[key]
            state.setText("Checking…")
            state.setStyleSheet("color: #f5cb70;")
            state.setToolTip(detail or f"Checking {description}.")
            self.status.setText(f"Checking {description}…")

        def finish(key, passed, detail):
            self.set_requirement_status(key, passed, detail)

        lines = self.requirement_progress_lines
        if line.startswith("graphics target:"):
            self.expected_gpu_description = line.partition(":")[2].strip()
            self.refresh_status()
            return
        if line.startswith("graphics nvidia:"):
            self.nvidia.setVisible(bool(line.partition(":")[2].strip()))
            return
        if line.startswith("vulkan ") and "device:" in line:
            self.nvidia.setVisible("nvidia" in line.casefold())

        if line.startswith("runner "):
            expected = {
                Path(value).name
                for value in (
                    self.config_value("HYMNRO_CLIENT_RUNNER"),
                    self.config_value("HYMNRO_LAUNCHER_RUNNER"),
                )
                if value
            }
            results = [item for item in lines if item.startswith("runner ")]
            found = {
                parts[1]
                for item in results
                if len(parts := item.split()) > 1 and "MISSING" not in item
            }
            if expected and len(results) >= len(expected):
                client_issues = [item for item in lines if item.startswith("client ")]
                missing = sorted(expected - found)
                finish(
                    "runners",
                    not missing and not client_issues,
                    "\n".join(results + client_issues)
                    + (f"\nNot found: {', '.join(missing)}" if missing else ""),
                )
            else:
                checking(
                    "runners",
                    "Proton runners",
                    f"Found {len(results)} of {len(expected)} configured runner result(s).",
                )
            return

        if line.startswith("client "):
            client_issues = [item for item in lines if item.startswith("client ")]
            if client_issues:
                finish("runners", False, "\n".join(client_issues))
            return

        if line.startswith("prefix "):
            expected = (
                1
                if self.config_value("HYMNRO_RELAY").casefold() in ("0", "false")
                else 2
            )
            results = [item for item in lines if item.startswith("prefix ")]
            valid = [item for item in results if "MISSING" not in item]
            if len(results) >= expected:
                finish(
                    "prefixes",
                    len(valid) >= expected,
                    f"Expected {expected} prefix(es); found {len(valid)}.\n" + "\n".join(results),
                )
            else:
                checking(
                    "prefixes",
                    "Wine prefixes",
                    f"Found {len(results)} of {expected} configured prefix result(s).",
                )
            return

        if line.startswith("webview2 "):
            if "x86 EBWebView" in line:
                finish("webview2", True, line)
            elif any(term in line for term in ("MISSING", "env points at", "not inside")):
                finish("webview2", False, line)
            else:
                checking("webview2", "WebView2 runtime", line)
            return

        if line.startswith("appcompat "):
            expected = (
                1
                if self.config_value("HYMNRO_RELAY").casefold() in ("0", "false")
                else 2
            )
            results = [item for item in lines if item.startswith("appcompat ")]
            if len(results) >= expected:
                finish(
                    "appcompat",
                    all("both executables" in item for item in results),
                    "\n".join(results),
                )
            else:
                checking(
                    "appcompat",
                    "application compatibility",
                    f"Checked {len(results)} of {expected} prefix(es).",
                )
            return

        if line.startswith("gpu "):
            finish("gpu", "/dev/dri present" in line, line)
            self.status.setText("Checking 32-bit Vulkan driver…")
            return

        if line.startswith("vulkan "):
            if any(term in line for term in ("32-bit ICD:", "NO 32-bit ICD", "no /usr/lib/i386-linux-gnu")):
                finish(
                    "vulkan",
                    "32-bit ICD:" in line and "NO 32-bit ICD" not in line,
                    line,
                )
                self.status.setText("Checking render probe tools…")
            elif "vulkaninfo got no device" in line:
                finish("vulkan", False, line)
            return

        if line.startswith("probe "):
            ready = (
                "xwininfo + xprop +" in line
                and "+ ffmpeg colour count" in line
            )
            finish("render_tools", ready, line)
            self.status.setText("Checking HymnRO game files…")
            return

        if line.startswith("game-files "):
            finish(
                "game",
                "present: HymnRO.exe and HymnRO Patcher.exe" in line,
                "\n".join(
                    item
                    for item in lines
                    if item.startswith(("game ", "game-files "))
                ),
            )
            return

        if "=> looks complete" in line or "=> fix the items above" in line:
            finish("overall", "=> looks complete" in line, line)

    def open_prompt_dialog(self):
        if not self.process_runner.is_running() or self.prompt_dialog:
            return

        prompt = self.last_prompt or "Enter a response for the running command."
        dialog = QDialog(self)
        dialog.setWindowTitle("Command input")
        dialog.setWindowModality(Qt.WindowModality.WindowModal)
        dialog.setMinimumWidth(420)
        dialog_layout = QVBoxLayout(dialog)
        prompt_label = QLabel(prompt)
        prompt_label.setWordWrap(True)
        dialog_layout.addWidget(prompt_label)

        custom_input = QLineEdit()
        custom_input.setPlaceholderText("Custom response, such as a folder path")
        dialog_layout.addWidget(custom_input)
        if "[y/n]" in prompt.casefold():
            yes_no_buttons = QHBoxLayout()
            yes = QPushButton("Yes")
            yes.clicked.connect(lambda: self.submit_prompt_response("y", dialog))
            no = QPushButton("No")
            no.clicked.connect(lambda: self.submit_prompt_response("n", dialog))
            yes_no_buttons.addWidget(yes)
            yes_no_buttons.addWidget(no)
            yes_no_buttons.addStretch()
            dialog_layout.addLayout(yes_no_buttons)

        buttons = QHBoxLayout()
        default = QPushButton("Use default")
        default.clicked.connect(lambda: self.submit_prompt_response("", dialog))
        buttons.addWidget(default)
        send = QPushButton("Send custom response")
        send.clicked.connect(
            lambda: self.submit_prompt_response(custom_input.text(), dialog)
        )
        buttons.addWidget(send)
        dialog_layout.addLayout(buttons)
        custom_input.returnPressed.connect(send.click)

        self.prompt_dialog = dialog
        dialog.finished.connect(
            lambda _result, current=dialog: setattr(self, "prompt_dialog", None)
            if self.prompt_dialog is current
            else None
        )
        dialog.open()
        dialog.raise_()
        dialog.activateWindow()
        custom_input.setFocus()

    def submit_prompt_response(self, response, dialog):
        self.process_runner.send_input(response)
        self.last_prompt = ""
        dialog.accept()

    def reset_requirement_status(self):
        for state in self.requirement_labels.values():
            state.setText("Checking…")
            state.setStyleSheet("color: #f5cb70;")
            state.setToolTip("Requirement check is running.")
        self.check_button.setText("Checking…")
        self.status.setText("Checking requirements…")
        self.update_install_button_text()

    def update_install_button_text(self):
        if not hasattr(self, "install_button"):
            return
        core_requirements = (
            "game",
            "runners",
            "prefixes",
            "webview2",
            "appcompat",
            "gpu",
            "vulkan",
            "overall",
        )
        ready = all(
            self.requirement_labels[key].text() == "✓ Passed"
            for key in core_requirements
        )
        self.install_button.setText(
            "Repair HymnRO Runners" if ready else "Install HymnRO Runners"
        )
        self.install_button.setToolTip(
            "Repair or reconfigure HymnRO runners and Linux runtime components."
            if ready
            else "Install HymnRO runners and configure prefixes, WebView2, and compatibility."
        )

    def set_requirement_status(self, key, passed, tooltip):
        state = self.requirement_labels[key]
        state.setText("✓ Passed" if passed else "✗ Needs attention")
        state.setStyleSheet("color: #75d49a;" if passed else "color: #f08a8a;")
        state.setToolTip(tooltip)

    def command_finished(self, exit_code):
        if self.prompt_dialog:
            self.prompt_dialog.reject()
        if self.install_progress_active:
            if self.install_progress_buffer.strip():
                self.update_install_progress(self.install_progress_buffer)
            self.install_progress_buffer = ""
            self.install_progress_active = False
            if exit_code == 0:
                self.install_progress.setRange(0, 100)
                self.install_progress.setValue(100)
                self.install_progress.setFormat("Installation complete")
                self.install_progress_status.setText("Installation complete.")
            else:
                total = self.install_progress_total
                completed = max(0, self.install_progress_step - 1)
                self.install_progress.setRange(0, 100)
                self.install_progress.setValue(
                    int(completed * 100 / total) if total else 0
                )
                self.install_progress.setFormat("Installation stopped")
                self.install_progress_status.setText(
                    f"Installation stopped at step {self.install_progress_step}/"
                    f"{total or '?'} (exit code {exit_code})."
                )
        check_after_install = self.install_check_pending
        self.install_check_pending = False
        self.prompt_buffer = ""
        self.last_prompt = ""
        self.refresh_status()
        if self.requirement_check_pending:
            if self.requirement_output_buffer.strip():
                self.update_requirement_progress(self.requirement_output_buffer)
            self.requirement_output_buffer = ""
            if self.expected_gpu_description == "Checking…":
                self.expected_gpu_description = "Unavailable (preflight did not report a target)"
                self.refresh_status()
            report = "\n".join(self.requirement_progress_lines)
            self.update_requirement_status(report, exit_code)
            self.requirement_progress_lines = []
            self.requirement_check_pending = False
            self.check_button.setText("Check")
            self.status.setText(
                "Requirements checked"
                if exit_code == 0
                else "Requirements need attention"
            )
        if check_after_install and exit_code == 0:
            QTimer.singleShot(100, self.check_on_startup)

    def update_requirement_status(self, report, exit_code):
        lines = [
            re.sub(r"\x1b\[[0-?]*[ -/]*[@-~]", "", line).strip()
            for line in report.splitlines()
        ]
        runner_lines = [line for line in lines if line.startswith("runner ")]
        runners_found = {
            parts[1]
            for line in runner_lines
            if len(parts := line.split()) > 1 and "MISSING" not in line
        }
        client_runner = self.config_value("HYMNRO_CLIENT_RUNNER")
        launcher_runner = self.config_value("HYMNRO_LAUNCHER_RUNNER")
        expected_runners = {
            Path(value).name for value in (client_runner, launcher_runner) if value
        }
        missing_runners = sorted(expected_runners - runners_found)
        client_issues = [
            line for line in lines
            if line.startswith("client ") and " is wine " in line
        ]
        runners_ok = bool(expected_runners) and not missing_runners and not client_issues
        runner_details = [
            f"Client runner: {client_runner or '(not configured)'}",
            f"Patcher runner: {launcher_runner or '(not configured)'}",
        ]
        runner_details.extend(runner_lines or ["No runner results were reported."])
        if missing_runners:
            runner_details.append("Not found: " + ", ".join(missing_runners))
        if client_issues:
            runner_details.extend(client_issues)
        self.set_requirement_status("runners", runners_ok, "\n".join(runner_details))

        prefix_lines = [line for line in lines if line.startswith("prefix ")]
        expected_prefixes = (
            1
            if self.config_value("HYMNRO_RELAY").casefold() in ("0", "false")
            else 2
        )
        valid_prefixes = [line for line in prefix_lines if "MISSING" not in line]
        prefixes_ok = len(valid_prefixes) >= expected_prefixes
        prefix_details = [
            f"Expected {expected_prefixes} prefix(es); found {len(valid_prefixes)}."
        ]
        prefix_details.extend(prefix_lines or ["No prefix results were reported."])
        self.set_requirement_status("prefixes", prefixes_ok, "\n".join(prefix_details))

        configured_game_dir = self.config_value("HYMNRO_GAME")
        game_dir = Path(configured_game_dir) if configured_game_dir else None
        if not game_dir or not game_dir.is_dir():
            game_line = next(
                (line for line in lines if line.startswith("game ") and len(line.split(None, 1)) == 2),
                None,
            )
            game_dir = Path(game_line.split(None, 1)[1]) if game_line else None
        if not game_dir or not game_dir.is_dir():
            game_dir = self.detect_game_directory()
        missing_game_files = (
            [
                name for name in ("HymnRO.exe", "HymnRO Patcher.exe")
                if not game_dir or not (game_dir / name).is_file()
            ]
        )
        game_ok = bool(game_dir) and not missing_game_files
        game_details = [f"Game folder: {game_dir or '(not detected or configured)'}"]
        if missing_game_files:
            game_details.append("Missing: " + ", ".join(missing_game_files))
        else:
            game_details.append("Both HymnRO executables are present.")
        self.set_requirement_status("game", game_ok, "\n".join(game_details))

        webview_lines = [line for line in lines if line.startswith("webview2 ")]
        webview_ok = (
            any("x86 EBWebView" in line for line in webview_lines)
            and not any(
                "MISSING" in line or "env points at" in line or "not inside" in line
                for line in webview_lines
            )
        )
        self.set_requirement_status(
            "webview2",
            webview_ok,
            "\n".join(webview_lines or ["No WebView2 results were reported."]),
        )

        appcompat_lines = [line for line in lines if line.startswith("appcompat ")]
        self.set_requirement_status(
            "appcompat",
            bool(appcompat_lines)
            and all("both executables" in line for line in appcompat_lines),
            "\n".join(appcompat_lines or ["No application compatibility results were reported."]),
        )
        gpu_lines = [line for line in lines if line.startswith("gpu ")]
        gpu_devices = [
            line for line in lines
            if line.startswith("vulkan ") and "device:" in line
        ]
        self.set_requirement_status(
            "gpu",
            any("/dev/dri present" in line for line in gpu_lines),
            "\n".join(
                gpu_lines + gpu_devices
                or ["No graphics device result was reported."]
            ),
        )
        vulkan_lines = [line for line in lines if line.startswith("vulkan ")]
        self.set_requirement_status(
            "vulkan",
            any("32-bit ICD:" in line for line in vulkan_lines)
            and not any(
                term in line
                for line in vulkan_lines
                for term in ("NO 32-bit ICD", "vulkaninfo got no device")
            ),
            "\n".join(vulkan_lines or ["No Vulkan driver results were reported."]),
        )
        probe_lines = [line for line in lines if line.startswith("probe ")]
        probe_ready = any(
            "xwininfo +" in line and "+ ffmpeg colour count" in line
            for line in probe_lines
        )
        self.set_requirement_status(
            "render_tools",
            probe_ready,
            "\n".join(probe_lines or ["No render probe tool check was reported."]),
        )
        overall_line = next(
            (line for line in lines if "=> looks complete" in line),
            None,
        )
        self.set_requirement_status(
            "overall",
            exit_code == 0 and overall_line is not None,
            overall_line or "\n".join(lines[-5:]) or "The preflight check produced no output.",
        )
        self.update_install_button_text()

    def choose_probe_runner(self):
        path = QFileDialog.getExistingDirectory(self, "Choose Proton runner")
        if path:
            self.probe_runner.setText(path)

    def choose_token_file(self):
        path, _ = QFileDialog.getOpenFileName(self, "Choose captured launch file")
        if path:
            self.token_file.setText(path)

    def replay_client(self):
        path = self.token_file.text().strip()
        if path:
            self.run_script(["--client", path])

    def render_test(self):
        path = self.probe_runner.text().strip()
        if path:
            self.run_script(["--render-test", path])

    def gepard_test(self):
        path = self.probe_runner.text().strip()
        if path:
            self.run_script(["--gepard-test", path])


def main():
    app = QApplication(sys.argv)
    app.setApplicationName("HymnRO Linux Launcher")
    window = HymnROLauncher()
    if not window.detect_game_directory():
        QMessageBox.critical(
            None,
            "HymnRO folder not found",
            "The launcher needs a folder containing both HymnRO.exe and "
            "HymnRO Patcher.exe. Configure HYMNRO_GAME or select a location "
            "where the game folder can be detected.",
        )
        return
    window.show()
    window.center_on_screen()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
