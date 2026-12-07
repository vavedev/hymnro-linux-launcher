#!/usr/bin/env python3
"""Native desktop frontend for the HymnRO Linux installer and launcher scripts."""

import json
import os
import re
import shlex
import signal
import shutil
import sys
import tempfile
from pathlib import Path


from PyQt6.QtCore import QProcess, QProcessEnvironment, QRectF, QSignalBlocker, QSize, QTimer, Qt, QUrl
from PyQt6.QtGui import QColor, QDesktopServices, QPainter, QPen
from PyQt6.QtWidgets import (
    QApplication,
    QCheckBox,
    QDialog,
    QFileDialog,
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
    QScrollArea,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from hymnro_version import VERSION
from hymnro_distro import UnsupportedDistro, gpu_vendors
from hymnro_session import ConfigError, parse_config
from hymnro_setup import find_game_near, looks_installed
from hymnro_update import REPOSITORY, UpdateError, native_installation, version_tuple

FROZEN = hasattr(sys, "_MEIPASS")
ROOT = Path(sys._MEIPASS) if FROZEN else Path(__file__).resolve().parent.parent
CONF = Path(os.environ.get("HYMNRO_CONF", Path.home() / ".config/hymnro/linux.env"))


def backend_command(name, args):
    """argv that runs a Python backend through this program, frozen or from source."""
    base = [sys.executable] if FROZEN else [sys.executable, str(Path(__file__).resolve())]
    return [*base, "--backend", name, *args]


def write_preference(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                     prefix=f".{path.name}-", delete=False) as file:
        temporary = Path(file.name)
        try:
            file.write(value)
            file.close()
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)


class ToggleSwitch(QCheckBox):
    def sizeHint(self):
        return QSize(52 + self.fontMetrics().horizontalAdvance(self.text()), 28)

    def hitButton(self, pos):
        return self.rect().contains(pos)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rtl = self.layoutDirection() == Qt.LayoutDirection.RightToLeft
        x = self.width() - 40 if rtl else 0
        track = QRectF(x, (self.height() - 22) / 2, 40, 22)
        enabled = self.isEnabled()
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#315d7b" if self.isChecked() else "#526575") if enabled else QColor("#3b4855"))
        painter.drawRoundedRect(track, 11, 11)
        knob_right = self.isChecked() != rtl
        knob_x = track.right() - 19 if knob_right else track.left() + 3
        painter.setBrush(QColor("#ffffff" if enabled else "#8795a1"))
        painter.drawEllipse(QRectF(knob_x, track.top() + 3, 16, 16))
        painter.setPen(QColor("#e7edf3" if enabled else "#8795a1"))
        text_rect = self.rect().adjusted(0 if rtl else 52, 0, -52 if rtl else 0, 0)
        alignment = Qt.AlignmentFlag.AlignVCenter | (Qt.AlignmentFlag.AlignRight if rtl else Qt.AlignmentFlag.AlignLeft)
        painter.drawText(text_rect, alignment, self.text())
        if self.hasFocus():
            pen = QPen(QColor("#b7c1cc"))
            pen.setStyle(Qt.PenStyle.DotLine)
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(QRectF(self.rect().adjusted(0, 1, -1, -2)), 3, 3)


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
        self.stopping = False

    def start(self, args, *, cwd=None, env=None, isolate=False):
        if self.is_running():
            self.status.setText("Another command is still running")
            return
        self.stopping = False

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

    def process_error(self, error):
        if self.process:
            message = f"Process error: {self.process.errorString()}"
            self.log.appendPlainText(message)
            self.status.setText(message)
        if error == QProcess.ProcessError.FailedToStart:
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

    def append_log_line(self, text):
        self.log.moveCursor(self.log.textCursor().MoveOperation.End)
        current = self.log.toPlainText()
        if current and not current.endswith("\n"):
            self.log.insertPlainText("\n")
        self.log.insertPlainText(text + "\n")
        self.log.verticalScrollBar().setValue(self.log.verticalScrollBar().maximum())

    def stop(self):
        if self.process and self.process.state() != QProcess.ProcessState.NotRunning:
            self.stopping = True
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
            process = self.process
            QTimer.singleShot(3000, lambda: self.kill_if_running(process))
        self.on_changed()

    def kill_if_running(self, process):
        if self.process is process and process.state() != QProcess.ProcessState.NotRunning:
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
        self.setFixedSize(QSize(900, 600))

        central = QWidget()
        layout = QVBoxLayout(central)
        layout.setContentsMargins(18, 18, 18, 12)

        header = QHBoxLayout()
        self.heading = QLabel("HymnRO Linux Launcher")
        self.heading.setObjectName("heading")
        header.addWidget(self.heading)
        header.addStretch()
        self.update_controls = QWidget()
        updates = QHBoxLayout(self.update_controls)
        updates.setContentsMargins(0, 0, 0, 0)
        self.version_label = QLabel(f"v{VERSION}")
        self.version_label.setObjectName("updateInfo")
        updates.addWidget(self.version_label)
        self.update_label = QLabel("Not checked")
        self.update_label.setObjectName("updateInfo")
        updates.addWidget(self.update_label)
        self.update_button = QPushButton("Check for updates")
        self.update_button.setObjectName("updateButton")
        self.update_button.clicked.connect(lambda: self.check_for_updates(manual=True))
        updates.addWidget(self.update_button)
        header.addWidget(self.update_controls)
        layout.addLayout(header)

        description = QLabel("Install and manage the Linux runtime, then launch HymnRO.")
        description.setObjectName("description")
        layout.addWidget(description)

        self.status = QLabel("Ready")
        self.status.setObjectName("status")

        # Never shown: command output is parsed for progress and prompts only.
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.log.setMaximumBlockCount(10000)
        self.saved_nvidia = self.load_gpu_preference()
        self.nvidia_available = "nvidia" in gpu_vendors()
        self.expected_gpu_description = self.unchecked_gpu_description()
        self.process_runner = ProcessRunner(
            self.log,
            self.status,
            self.update_action_states,
            self.command_finished,
            self.handle_process_output,
        )
        self.command_controls = []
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
        self.selected_game_directory = self.load_selected_game_directory()
        self.update_process = None
        self.update_installing = False
        self.update_restart_required = False
        self.update_manual = False
        self.update_output = ""
        self.update_output_buffer = ""

        self.tabs = QTabWidget()
        self.launcher_tab_index = self.tabs.addTab(self.build_launch_tab(), "Launcher")
        self.tabs.addTab(self.build_about_tab(), "About")
        self.tabs.currentChanged.connect(
            lambda index: self.update_controls.setVisible(index == self.launcher_tab_index)
        )
        layout.addWidget(self.tabs, 1)
        layout.addWidget(self.status)
        self.install_progress = QProgressBar()
        self.install_progress.setRange(0, 100)
        self.install_progress.setValue(0)
        self.install_progress.setVisible(False)
        layout.addWidget(self.install_progress)
        self.setCentralWidget(central)

        self.apply_theme()
        self.refresh_status()

        self.process_timer = QTimer(self)
        self.process_timer.timeout.connect(self.update_action_states)
        self.process_timer.start(1000)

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
            QScrollArea#aboutScroll {
                border: none;
            }
            QScrollArea#aboutScroll QScrollBar:vertical {
                background: #18212b;
                width: 10px;
                margin: 4px 1px;
                border-radius: 4px;
            }
            QScrollArea#aboutScroll QScrollBar::handle:vertical {
                background: #526e82;
                min-height: 32px;
                border-radius: 4px;
            }
            QScrollArea#aboutScroll QScrollBar::handle:vertical:hover {
                background: #6b8da4;
            }
            QScrollArea#aboutScroll QScrollBar::add-line:vertical,
            QScrollArea#aboutScroll QScrollBar::sub-line:vertical {
                height: 0;
            }
            QScrollArea#aboutScroll QScrollBar::add-page:vertical,
            QScrollArea#aboutScroll QScrollBar::sub-page:vertical {
                background: transparent;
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
            QPushButton#updateButton {
                padding: 4px 8px;
                font-size: 11px;
            }
            QLabel#updateInfo {
                color: #b7c1cc;
                font-size: 11px;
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

        self.nvidia = ToggleSwitch("Use NVIDIA GPU offload")
        self.nvidia.setToolTip(
            "When enabled, use NVIDIA PRIME offload. When unchecked, prefer the "
            "integrated GPU if one is detected."
        )
        self.nvidia.setChecked(self.saved_nvidia)
        self.nvidia.toggled.connect(self.gpu_selection_changed)

        actions_title = QLabel("Quick actions")
        actions_title.setStyleSheet("font-weight: 700;")
        actions_layout.addWidget(actions_title)

        self.play_button = QPushButton("Play HymnRO")
        self.play_button.setMinimumHeight(42)
        self.play_button.setObjectName("primaryAction")
        self.play_button.clicked.connect(self.play_or_stop)
        actions_layout.addWidget(self.play_button)

        setup = QPushButton("Game Setup")
        setup.setMinimumHeight(36)
        setup.clicked.connect(self.setup)
        actions_layout.addWidget(setup)
        self.command_controls.append(setup)

        install = QPushButton("Install HymnRO Runners")
        install.setToolTip("Install or repair HymnRO runners and Linux runtime components.")
        install.setMinimumHeight(36)
        install.clicked.connect(self.install)
        actions_layout.addWidget(install)
        self.install_button = install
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
        self.choose_game_button = QPushButton("Choose Game Folder")
        self.choose_game_button.clicked.connect(self.choose_game_directory)
        requirements_layout.addWidget(self.choose_game_button)
        self.command_controls.append(self.choose_game_button)
        requirements_layout.addWidget(self.nvidia)
        self.nvidia.setVisible(self.nvidia_available or self.saved_nvidia)
        self.command_controls.append(self.nvidia)
        requirements_layout.addStretch()
        columns.addWidget(requirements_panel, 1)
        layout.addLayout(columns, 1)
        return page

    def build_about_tab(self):
        scroll = QScrollArea()
        scroll.setObjectName("aboutScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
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
            "<li>Follow setup progress, prompts, and running commands.</li>"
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
        version = QLabel(
            f'Version <a style="color:#7dc8ff;" '
            f'href="https://github.com/vavedev/hymnro-linux-launcher/releases">{VERSION}</a>'
            '<br><a style="color:#7dc8ff;" href="https://github.com/vavedev/hymnro-linux-launcher">Source repository</a>'
        )
        version.setObjectName("description")
        version.setOpenExternalLinks(True)
        version.setTextFormat(Qt.TextFormat.RichText)
        credits_layout.addWidget(version)
        credits = QLabel(
            "<b>Launcher and Python implementation</b><br>"
            '<a style="color:#7dc8ff;" href="https://github.com/vavedev">vavedev</a>'
            "<br>Created and maintains the launcher.<br><br>"
            "<b>Original shell scripts</b><br>"
            '<a style="color:#7dc8ff;" href="https://github.com/ETomberg391">Dundell2</a>'
            "<br>Baseline for parts of the project."
        )
        credits.setOpenExternalLinks(True)
        credits.setTextFormat(Qt.TextFormat.RichText)
        credits.setWordWrap(True)
        credits_layout.addWidget(credits)
        credits_layout.addStretch()
        cards.addWidget(credits_card, 1)
        layout.addLayout(cards, 1)
        layout.addStretch()
        scroll.setWidget(page)
        return scroll

    def check_for_updates(self, manual=False):
        if self.update_process or self.update_restart_required:
            return
        self.update_manual = manual
        self.update_label.setText("Checking…")
        self.update_label.setToolTip("")
        self.start_update_process(["check"])

    def start_update_process(self, args):
        self.update_button.setEnabled(False)
        self.update_output = ""
        self.update_output_buffer = ""
        process = QProcess(self)
        self.update_process = process
        process.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
        process.readyRead.connect(self.read_update_output)
        process.finished.connect(self.update_process_finished)
        process.errorOccurred.connect(self.update_process_error)
        command = backend_command("update", args)
        process.start(command[0], command[1:])

    def update_process_error(self, error):
        if error == QProcess.ProcessError.FailedToStart and self.update_process:
            self.finish_update_process(-1, self.update_process.errorString())

    def update_process_finished(self, code, _status):
        if self.update_process:
            self.read_update_output()
            if self.update_output_buffer:
                self.handle_update_line(self.update_output_buffer)
                self.update_output_buffer = ""
            self.finish_update_process(code, self.update_output.strip())

    def read_update_output(self):
        if not self.update_process:
            return
        self.update_output_buffer += bytes(self.update_process.readAll()).decode("utf-8", "replace")
        while "\n" in self.update_output_buffer:
            line, self.update_output_buffer = self.update_output_buffer.split("\n", 1)
            self.handle_update_line(line.rstrip("\r"))

    def handle_update_line(self, line):
        if self.update_installing and self.show_download_progress(line):
            return
        if self.update_installing and line == "HYMNRO_DOWNLOAD_END":
            self.install_progress.setFormat("Download verified")
            return
        self.update_output = (self.update_output + line + "\n")[-20000:]
        if self.update_installing and line.startswith(("Downloading and verifying", "Requesting administrator")):
            self.status.setText(line)

    def finish_update_process(self, code, output):
        process = self.update_process
        self.update_process = None
        process.deleteLater()
        installing = self.update_installing
        self.update_installing = False
        self.update_button.setEnabled(not self.update_restart_required)
        self.update_action_states()
        if code != 0:
            message = output or f"Update command failed (exit {code})."
            self.update_label.setText("Update failed" if installing else "Check failed")
            self.update_label.setToolTip(message)
            if installing or self.update_manual:
                QMessageBox.warning(self, "Launcher update", message)
            if installing:
                self.status.setText("Launcher update failed.")
                self.install_progress.setFormat("Update failed")
            return
        if installing:
            self.update_restart_required = True
            self.update_button.setEnabled(False)
            self.update_label.setText("Restart to finish")
            self.status.setText("Launcher update installed; restart the launcher.")
            self.install_progress.setRange(0, 100)
            self.install_progress.setValue(100)
            self.install_progress.setFormat("Update installed")
            self.update_action_states()
            QMessageBox.information(self, "Launcher update", "Update installed. Close and reopen the launcher.")
            return
        try:
            result = json.loads(output)
            version = result["version"]
            if version is not None:
                version_tuple(version)
        except (ValueError, KeyError, TypeError, UpdateError) as error:
            self.update_label.setText("Check failed")
            self.update_label.setToolTip(f"Invalid update response: {error}")
            if self.update_manual:
                QMessageBox.warning(self, "Launcher update", f"Invalid update response: {error}")
            return
        if not version:
            self.update_label.setText("Up to date")
            if self.update_manual:
                QMessageBox.information(self, "Launcher update", f"Version {VERSION} is up to date.")
            return
        self.update_label.setText(f"v{version} available")
        try:
            installed = native_installation()
        except (OSError, UnsupportedDistro) as error:
            QMessageBox.warning(self, "Launcher update", f"Could not identify the installation: {error}")
            return
        if not installed:
            answer = QMessageBox.question(
                self, "Launcher update",
                f"A new update has been found (version {version}). Automatic installation is only available for the "
                "installed native package. Open the releases page?",
            )
            if answer == QMessageBox.StandardButton.Yes:
                if not QDesktopServices.openUrl(QUrl(f"{REPOSITORY}/releases")):
                    QMessageBox.warning(self, "Launcher update", "Could not open the releases page.")
            return
        answer = QMessageBox.question(
            self, "Launcher update",
            f"A new update has been found (version {version}). "
            "Would you like to update to the latest version?\n\n"
            "The package is unsigned. Its SHA-256 digest will be checked against GitHub's release "
            "checksum manifest. Administrator authorization and a launcher restart are required.",
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        if self.process_runner.is_running() or self.active_hymnro_processes():
            QMessageBox.warning(self, "Launcher update", "Close HymnRO and stop running commands before updating.")
            return
        self.update_installing = True
        self.update_label.setText(f"Installing v{version}…")
        self.status.setText(f"Preparing launcher update {version}…")
        self.install_progress.setRange(0, 100)
        self.install_progress.setValue(0)
        self.install_progress.setFormat("Preparing update")
        self.install_progress.setVisible(True)
        self.update_action_states()
        self.start_update_process(["install", version])

    def closeEvent(self, event):
        if self.update_installing:
            QMessageBox.warning(self, "Launcher update", "Wait for the package update to finish before closing.")
            event.ignore()
            return
        if self.update_process:
            process = self.update_process
            self.update_process = None
            process.kill()
            process.waitForFinished(3000)
        super().closeEvent(event)

    def config_value(self, key):
        if not CONF.exists():
            return ""
        return parse_config(CONF.read_text(encoding="utf-8", errors="replace")).get(key, "")

    def refresh_status(self):
        if not hasattr(self, "config_summary"):
            return
        detected_game = self.detect_game_directory()
        self.detected_game_directory = detected_game
        self.choose_game_button.setVisible(detected_game is None)
        configured_game = self.config_value("HYMNRO_GAME")
        game_path = str(detected_game) if detected_game else "(not detected)"
        if not detected_game and configured_game:
            game_path = f"{configured_game} (not found)"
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
        return looks_installed(path)

    @staticmethod
    def game_directory_file():
        return CONF.with_name(CONF.name + ".game-directory")

    @staticmethod
    def gpu_preference_file():
        return CONF.with_name(CONF.name + ".gpu")

    def load_gpu_preference(self):
        path = self.gpu_preference_file()
        try:
            value = path.read_text(encoding="utf-8").strip()
        except FileNotFoundError:
            return False
        except (OSError, UnicodeError) as error:
            QMessageBox.warning(self, "GPU preference", f"Could not read the saved GPU preference: {error}")
            return False
        if value not in ("auto", "nvidia"):
            QMessageBox.warning(self, "GPU preference", f"The saved GPU preference in {path} is invalid.")
            return False
        return value == "nvidia"

    def unchecked_gpu_description(self):
        return "NVIDIA PRIME offload (not checked)" if self.saved_nvidia else "Automatic selection (not checked)"

    def load_selected_game_directory(self):
        path = self.game_directory_file()
        try:
            value = path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return None
        except (OSError, UnicodeError) as error:
            QMessageBox.warning(self, "Game folder", f"Could not read the saved game folder: {error}")
            return None
        if not value or not Path(value).is_absolute():
            QMessageBox.warning(self, "Game folder", f"The saved game folder in {path} is invalid.")
            return None
        return Path(value)

    def choose_game_directory(self):
        while True:
            selected = QFileDialog.getExistingDirectory(self, "Select the HymnRO game folder")
            if not selected:
                return False
            try:
                directory = Path(selected).resolve()
            except OSError as error:
                QMessageBox.warning(self, "Game folder", f"Could not access the selected folder: {error}")
                continue
            if not self.is_game_directory(directory):
                QMessageBox.warning(
                    self, "HymnRO folder not found",
                    "Select a folder containing both HymnRO.exe and HymnRO Patcher.exe.",
                )
                continue
            path = self.game_directory_file()
            try:
                write_preference(path, str(directory))
            except OSError as error:
                QMessageBox.critical(self, "Game folder", f"Could not save the game folder: {error}")
                return False
            self.selected_game_directory = directory
            self.refresh_status()
            if self.isVisible():
                self.check_when_ready()
            return True

    def detect_game_directory(self):
        if self.selected_game_directory and self.is_game_directory(self.selected_game_directory):
            return self.selected_game_directory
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
        for candidate in candidates:
            try:
                candidate = candidate.expanduser().resolve()
            except OSError:
                continue
            if candidate in seen:
                continue
            seen.add(candidate)
            found = find_game_near(candidate)
            if found:
                return found.resolve()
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
        game_dir = getattr(self, "detected_game_directory", None)
        if not command_running and game_dir and not self.is_game_directory(game_dir):
            self.refresh_status()
            return
        active_processes = self.active_hymnro_processes()
        update_blocked = self.update_installing or self.update_restart_required
        blocked = command_running or bool(active_processes) or update_blocked
        for control in self.command_controls:
            control.setEnabled(not blocked)
        stopping = command_running and self.process_runner.stopping
        self.play_button.setText("Stopping…" if stopping else "Stop" if command_running else "Play HymnRO")
        self.play_button.setEnabled(not update_blocked and not stopping and (command_running or not active_processes))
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
        self.prompt_buffer = ""
        self.last_prompt = ""
        self.command_activity_buffer = ""
        game_dir = self.detect_game_directory()
        if not game_dir:
            self.refresh_status()
            self.status.setText("HymnRO game folder not found; choose a game folder.")
            return False
        args = ["--game-dir", str(game_dir), *args]
        self.process_runner.start(backend_command("play", args), isolate=True)
        return True

    def install(self):
        self.tabs.setCurrentIndex(self.launcher_tab_index)
        args = ["--no-run"]  # the GUI runs its own check afterwards
        game_dir = self.detect_game_directory()
        if not game_dir:
            self.refresh_status()
            self.status.setText("HymnRO game folder not found; choose a game folder.")
            return
        args += ["--dir", str(game_dir)]
        self.prompt_buffer = ""
        self.last_prompt = ""
        self.command_activity_buffer = ""
        self.install_check_pending = True
        self.install_progress_active = True
        self.install_progress_buffer = ""
        self.install_progress_step = 0
        self.install_progress_total = 0
        self.status.setText("Preparing installation…")
        self.install_progress.setRange(0, 100)
        self.install_progress.setValue(0)
        self.install_progress.setFormat("Preparing installation")
        self.install_progress.setVisible(True)
        self.process_runner.start(backend_command("setup", args), isolate=True)
        if self.process_runner.is_running():
            self.status.setText("Installing HymnRO runners…")

    def nvidia_args(self):
        return ["--nvidia"] if self.nvidia.isChecked() else []

    def play(self):
        args = self.nvidia_args()
        self.run_script(args)

    def play_or_stop(self):
        if self.process_runner.is_running():
            if not self.process_runner.stopping:
                self.stop()
        else:
            self.play()

    def setup(self):
        self.run_script(["--setup", *self.nvidia_args()])

    def check(self):
        self.requirement_check_pending = True
        self.requirement_output_buffer = ""
        self.requirement_progress_lines = []
        self.reset_requirement_status()
        self.expected_gpu_description = "Checking…"
        self.refresh_status()
        if not self.run_script(["--check", *self.nvidia_args()]):
            self.requirement_check_pending = False
            self.check_button.setText("Check")
            self.expected_gpu_description = "Unavailable (game folder not found)"
            self.refresh_status()
            for state in self.requirement_labels.values():
                state.setText("Game folder not found")
                state.setStyleSheet("color: #f08a8a;")
                state.setToolTip("Choose a folder containing HymnRO.exe and HymnRO Patcher.exe.")
            return
        if self.process_runner.is_running():
            self.status.setText("Checking requirements…")

    def gpu_selection_changed(self):
        selected = self.nvidia.isChecked()
        try:
            write_preference(self.gpu_preference_file(), "nvidia" if selected else "auto")
        except OSError as error:
            blocker = QSignalBlocker(self.nvidia)
            self.nvidia.setChecked(self.saved_nvidia)
            del blocker
            QMessageBox.critical(self, "GPU preference", f"Could not save the GPU preference: {error}")
            return
        self.saved_nvidia = selected
        self.expected_gpu_description = self.unchecked_gpu_description()
        for state in self.requirement_labels.values():
            state.setText("Not checked")
            state.setStyleSheet("")
            state.setToolTip("Run Check to inspect this requirement.")
        self.refresh_status()
        self.status.setText("GPU preference saved; run Check to refresh requirements.")

    def check_when_ready(self):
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
        if self.show_download_progress(line):
            return
        if line == "HYMNRO_DOWNLOAD_END":
            self.show_install_stages()
            return
        match = re.match(r"^==\s*(\d+)\s*/\s*(\d+)\s*(.*)$", line)
        if match:
            self.install_progress_step = int(match.group(1))
            self.install_progress_total = int(match.group(2))
            title = match.group(3).strip()
            self.show_install_stages()
            self.status.setText(f"Installing: {self.install_progress.format()} — {title}")
        elif line.startswith(".."):
            self.status.setText(f"Installing: {line.removeprefix('..').strip()}")
        elif "setup complete" in line.casefold():
            total = self.install_progress_total
            if total:
                self.install_progress.setRange(0, total)
                self.install_progress.setValue(total)
                self.install_progress.setFormat(f"All {total} stages complete")
            self.status.setText("Installation complete.")
            self.install_progress_active = False

    def show_install_stages(self):
        total = self.install_progress_total
        if total:
            completed = max(0, min(self.install_progress_step - 1, total))
            self.install_progress.setRange(0, total)
            self.install_progress.setValue(completed)
            self.install_progress.setFormat(f"{completed}/{total} stages complete")

    def show_download_progress(self, line):
        match = re.fullmatch(r"HYMNRO_DOWNLOAD (\d+) (\d+)", line)
        if not match:
            return False
        received, total = map(int, match.groups())

        def display_size(size):
            if size < 1024:
                return f"{size} B"
            if size < 1024 * 1024:
                return f"{size / 1024:.1f} KiB"
            return f"{size / 1048576:.1f} MiB"

        self.install_progress.setRange(0, 100)
        if total and received <= total:
            self.install_progress.setValue(received * 100 // total)
            self.install_progress.setFormat(
                f"Downloading {display_size(received)} / {display_size(total)} (%p%)"
            )
        else:
            self.install_progress.setValue(0)
            self.install_progress.setFormat(f"Downloaded {display_size(received)} (size unknown)")
        return True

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
            self.nvidia_available = bool(line.partition(":")[2].strip())
            self.nvidia.setVisible(self.nvidia_available or self.nvidia.isChecked())
            return
        if line.startswith("vulkan ") and "device:" in line:
            self.nvidia_available = self.nvidia_available or "nvidia" in line.casefold()
            self.nvidia.setVisible(self.nvidia_available or self.nvidia.isChecked())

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
            if any(term in line for term in ("32-bit ICD:", "NO 32-bit ICD", "no 32-bit library directory")):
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
                self.status.setText("Installation complete.")
            else:
                self.show_install_stages()
                self.install_progress.setFormat("Installation stopped")
                self.status.setText(
                    f"Installation stopped at step {self.install_progress_step}/"
                    f"{self.install_progress_total or '?'} (exit code {exit_code})."
                )
        check_after_install = self.install_check_pending
        self.install_check_pending = False
        if (
            exit_code not in (0, -15, -9, 143, 137)
            and not self.requirement_check_pending
            and not self.process_runner.stopping
        ):
            tail = "\n".join(self.log.toPlainText().strip().splitlines()[-12:])
            QMessageBox.warning(
                self,
                "Command failed",
                f"The command exited with code {exit_code}.\n\n{tail}",
            )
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
            QTimer.singleShot(100, self.check_when_ready)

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

        game_dir = self.detect_game_directory()
        if not game_dir or not game_dir.is_dir():
            game_line = next(
                (line for line in lines if line.startswith("game ") and len(line.split(None, 1)) == 2),
                None,
            )
            game_dir = Path(game_line.split(None, 1)[1]) if game_line else None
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



def main():
    if len(sys.argv) >= 3 and sys.argv[1] == "--backend":
        if sys.argv[2] == "setup":
            from hymnro_setup import main as setup_main
            sys.exit(setup_main(sys.argv[3:]))
        if sys.argv[2] == "play":
            from hymnro_play import main as play_main
            sys.exit(play_main(sys.argv[3:]))
        if sys.argv[2] == "update":
            from hymnro_update import main as update_main
            sys.exit(update_main(sys.argv[3:]))
        sys.exit(f"unknown backend {sys.argv[2]!r}")
    app = QApplication(sys.argv)
    app.setApplicationName("HymnRO Linux Launcher")
    try:
        window = HymnROLauncher()
    except (OSError, ConfigError) as error:
        QMessageBox.critical(None, "Configuration error", str(error))
        return
    if not window.detect_game_directory() and not window.choose_game_directory():
        return
    window.show()
    window.center_on_screen()
    QTimer.singleShot(0, window.check_for_updates)
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
