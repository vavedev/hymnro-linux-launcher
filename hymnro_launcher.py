#!/usr/bin/env python3
"""Native desktop frontend for the HymnRO Linux installer and launcher scripts."""

import os
import re
import shlex
import signal
import shutil
import sys
from pathlib import Path

from PyQt6.QtCore import QProcess, QTimer, Qt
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
    QPlainTextEdit,
    QPushButton,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)


ROOT = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
RUNNER = ROOT / "run_hymnro.sh"
INSTALLER = ROOT / "installer_hymnro_debian.sh"
CONF = Path(os.environ.get("HYMNRO_CONF", Path.home() / ".config/hymnro/linux.env"))
VERSION = "1.0.0"


class ProcessRunner:
    def __init__(self, log, status, on_changed, on_finished, on_output):
        self.log = log
        self.status = status
        self.on_changed = on_changed
        self.on_finished = on_finished
        self.on_output = on_output
        self.process = None
        self.process_group_id = None

    def start(self, args):
        if self.is_running():
            self.status.setText("Another command is still running")
            return

        self.append_log_line("$ " + " ".join(shlex.quote(arg) for arg in args))
        self.status.setText("Running...")
        self.process = QProcess(self.log)
        self.process.setWorkingDirectory(str(ROOT))
        self.process.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
        self.process.setInputChannelMode(QProcess.InputChannelMode.ManagedInputChannel)
        self.process.readyRead.connect(self.read_output)
        self.process.started.connect(self.started)
        self.process.finished.connect(self.finished)
        self.process.errorOccurred.connect(self.process_error)
        setsid = shutil.which("setsid")
        if setsid and args[0] == "bash":
            self.process.start(setsid, ["bash", *args[1:]])
        else:
            self.process.start(args[0], args[1:])
        self.on_changed()

    def started(self):
        if shutil.which("setsid"):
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
        self.resize(900, 650)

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
        self.prompt_buffer = ""
        self.last_prompt = ""
        self.prompt_dialog = None

        self.tabs = QTabWidget()
        self.launcher_tab_index = self.tabs.addTab(self.build_launch_tab(), "Launcher")
        self.tabs.addTab(self.build_tools_tab(), "Tools")
        self.tabs.addTab(self.build_credits_tab(), "Credits")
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
                padding: 10px;
                color: #c5d0dc;
            }
            QFrame#launcherPanel {
                background: #252f3a;
                border: 1px solid #3b4855;
                border-radius: 5px;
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

        options = QHBoxLayout()
        self.nvidia = QCheckBox("Use NVIDIA GPU offload")
        self.nvidia.setToolTip("Force NVIDIA PRIME offload for supported client launches.")
        self.relay = QCheckBox("Relay launch from the HymnRO Patcher")
        self.relay.setChecked(True)
        options.addWidget(self.nvidia)
        options.addWidget(self.relay)
        options.addStretch()
        actions_layout.addLayout(options)
        self.command_controls.extend((self.nvidia, self.relay))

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

        install = QPushButton("Install HymnRO")
        install.setToolTip("Install or repair the HymnRO Linux setup.")
        install.setMinimumHeight(36)
        install.clicked.connect(self.install)
        actions_layout.addWidget(install)
        self.command_controls.append(install)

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
        self.config_summary.setWordWrap(True)
        self.config_summary.setMinimumHeight(66)
        self.config_summary.setMaximumHeight(96)
        requirements_layout.addWidget(self.config_summary)
        requirements_layout.addStretch()
        columns.addWidget(requirements_panel, 1)
        layout.addLayout(columns, 1)

        log_header = QHBoxLayout()
        log_title = QLabel("Command logs")
        log_title.setStyleSheet("font-weight: 700;")
        log_header.addWidget(log_title)
        log_header.addStretch()
        clear = QPushButton("Clear")
        clear.clicked.connect(self.log.clear)
        clear.setMinimumHeight(28)
        respond = QPushButton("Respond")
        respond.setToolTip("Answer the current installer or command prompt.")
        respond.clicked.connect(self.open_prompt_dialog)
        respond.setMinimumHeight(28)
        stop = QPushButton("Stop command")
        stop.clicked.connect(self.stop)
        stop.setMinimumHeight(28)
        log_header.addWidget(clear)
        log_header.addWidget(respond)
        log_header.addWidget(stop)
        layout.addLayout(log_header)
        self.stop_buttons.append(stop)
        self.input_controls.append(respond)

        self.log.setMinimumHeight(92)
        self.log.setMaximumHeight(145)
        layout.addWidget(self.log, 1)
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
        gepard = QPushButton("GEPard compatibility probe")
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

    def build_credits_tab(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(18, 18, 18, 18)
        layout.setSpacing(12)

        heading = QLabel("Credits")
        heading.setObjectName("heading")
        layout.addWidget(heading)
        credits = QLabel(
            f'<b>Version:</b> {VERSION}<br><br>'
            '<b>Initial creation of the Linux scripts:</b> '
            '<a href="https://github.com/ETomberg391">Dundell2</a><br><br>'
            '<b>Launcher, subsequent updates, and parts of the implementation approach:</b> '
            '<a href="https://github.com/vavedev">vavedev</a>'
        )
        credits.setOpenExternalLinks(True)
        credits.setTextFormat(Qt.TextFormat.RichText)
        credits.setWordWrap(True)
        layout.addWidget(credits)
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
            f"Client: {Path(client_runner).name or '(not configured)'} | "
            f"Patcher: {Path(launcher_runner).name or '(not configured)'} | "
            f"umu: {Path(umu).name}"
        )
        self.config_summary.setToolTip(
            f"Game: {game_path}\nClient Proton: {client_runner or '(not configured)'}\n"
            f"Launcher Proton: {launcher_runner or '(not configured)'}\numu-run: {umu}"
        )
        if hasattr(self, "probe_runner"):
            self.probe_runner.setText(client_runner)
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
            self.requirement_check_pending = False
            return
        self.prompt_buffer = ""
        self.last_prompt = ""
        self.process_runner.start(["bash", str(RUNNER), *args])

    def install(self):
        self.tabs.setCurrentIndex(self.launcher_tab_index)
        if not INSTALLER.is_file():
            self.log.appendPlainText(f"Installer script not found: {INSTALLER}")
            return
        args = []
        game_dir = self.detect_game_directory()
        if game_dir:
            args = ["--dir", str(game_dir)]
        self.prompt_buffer = ""
        self.last_prompt = ""
        self.process_runner.start(["bash", str(INSTALLER), *args])

    def nvidia_args(self):
        return ["--nvidia"] if self.nvidia.isChecked() else []

    def play(self):
        args = self.nvidia_args()
        if not self.relay.isChecked():
            args.append("--single")
        self.run_script(args)

    def patch(self):
        self.run_script(["--patch", *self.nvidia_args()])

    def setup(self):
        self.run_script(["--setup", *self.nvidia_args()])

    def check(self):
        self.requirement_check_pending = True
        self.requirement_log_start = len(self.log.toPlainText())
        self.reset_requirement_status()
        self.run_script(["--check", *self.nvidia_args()])

    def check_on_startup(self):
        if self.active_hymnro_processes():
            for state in self.requirement_labels.values():
                state.setText("Close game to check")
            return
        self.check()

    def reset_profile(self):
        self.run_script(["--reset-profile"])

    def wine_command(self):
        text, accepted = QInputDialog.getText(
            self, "Wine command", "Command and arguments:", text="winecfg"
        )
        if accepted and text.strip():
            self.run_script(["--wine", *shlex.split(text)])

    def stop(self):
        self.process_runner.stop()

    def handle_process_output(self, text):
        self.prompt_buffer = (self.prompt_buffer + text)[-2000:]
        if not self.process_runner.is_running() or self.prompt_dialog:
            return
        line = self.prompt_buffer.rsplit("\n", 1)[-1]
        prompt = re.sub(r"\x1b\[[0-?]*[ -/]*[@-~]", "", line).strip()
        lowered = prompt.casefold()
        known_prompt = any(
            phrase in lowered
            for phrase in (
                "is hymnro already installed?",
                "install folder (",
                "download the client into which folder",
            )
        )
        if known_prompt and prompt.endswith(":") and prompt != self.last_prompt:
            self.last_prompt = prompt
            QTimer.singleShot(0, self.open_prompt_dialog)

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
            state.setText("Not checked")
            state.setStyleSheet("color: #b7c1cc;")
            state.setToolTip("Requirement check is running.")

    def set_requirement_status(self, key, passed, tooltip):
        state = self.requirement_labels[key]
        state.setText("✓ Passed" if passed else "✗ Needs attention")
        state.setStyleSheet("color: #75d49a;" if passed else "color: #f08a8a;")
        state.setToolTip(tooltip)

    def command_finished(self, exit_code):
        if self.prompt_dialog:
            self.prompt_dialog.reject()
        self.prompt_buffer = ""
        self.last_prompt = ""
        self.refresh_status()
        if self.requirement_check_pending:
            report = self.log.toPlainText()[self.requirement_log_start :]
            self.update_requirement_status(report, exit_code)
            self.requirement_check_pending = False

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
        self.set_requirement_status(
            "gpu",
            any("/dev/dri present" in line for line in gpu_lines),
            "\n".join(gpu_lines or ["No graphics device result was reported."]),
        )
        vulkan_lines = [line for line in lines if line.startswith("vulkan ")]
        self.set_requirement_status(
            "vulkan",
            any("32-bit ICD:" in line for line in vulkan_lines)
            and not any("NO 32-bit ICD" in line for line in vulkan_lines),
            "\n".join(vulkan_lines or ["No Vulkan driver results were reported."]),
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
    window.show()
    window.center_on_screen()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
