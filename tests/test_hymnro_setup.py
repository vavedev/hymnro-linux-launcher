import io
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import hymnro_distro as d
import hymnro_priv as priv
import hymnro_setup as s


def touch(path, text=""):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


class PackageStepTests(unittest.TestCase):
    def plan(self, key, vendors=("amd",)):
        distro = d.DISTROS[key]
        plan = d.package_plan(distro, list(vendors))
        plan["probes"] = []
        return distro, plan

    def test_everything_installed_needs_no_steps(self):
        distro, plan = self.plan("fedora")
        steps, base, optional = s.package_steps(distro, plan, lambda _p: True)
        self.assertEqual((steps, base, optional), ([], [], []))

    def test_debian_enables_i386_before_refreshing_and_installing(self):
        distro, plan = self.plan("debian")
        steps, _base, _optional = s.package_steps(distro, plan, lambda _p: False, i386_enabled=False)
        self.assertEqual(steps[0].argv, ["dpkg", "--add-architecture", "i386"])
        self.assertEqual(steps[1].argv[:2], ["apt-get", "update"])
        self.assertTrue(steps[0].required and steps[1].required)

    def test_missing_base_is_required_but_32bit_libraries_are_best_effort(self):
        distro, plan = self.plan("arch")
        installed = set(plan["base"]) - {"curl"}
        steps, base, optional = s.package_steps(distro, plan, lambda p: p in installed)
        self.assertEqual(base, ["curl"])
        self.assertTrue(steps[0].required)
        self.assertTrue(all(not step.required for step in steps[1:]))
        self.assertEqual(len(steps) - 1, len(optional))

    def test_debian_nvidia_32bit_branch_is_added_only_when_valid(self):
        distro, plan = self.plan("debian", ("nvidia",))
        _steps, _base, optional = s.package_steps(
            distro, plan, lambda p: p != "libnvidia-gl-580:i386", nvidia_branch="580")
        self.assertEqual(optional, ["libnvidia-gl-580:i386"])


class PrivilegeTests(unittest.TestCase):
    def test_existing_logs_are_private_and_log_symlinks_are_rejected(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary) / "logs"
            directory.mkdir(mode=0o755)
            directory.chmod(0o755)
            log = directory / "client.log"
            log.write_text("old")
            log.chmod(0o644)
            with priv.open_private_log(log) as stream:
                stream.write(b"new")
            self.assertEqual(directory.stat().st_mode & 0o777, 0o700)
            self.assertEqual(log.stat().st_mode & 0o777, 0o600)
            target = Path(temporary) / "target"
            target.write_text("keep")
            link = directory / "linked.log"
            link.symlink_to(target)
            with self.assertRaises(OSError):
                priv.open_private_log(link)
            self.assertEqual(target.read_text(), "keep")

    def test_pkexec_script_quotes_arguments_and_marks_optional_steps(self):
        steps = [priv.Step(["apt-get", "install", "a b"], True), priv.Step(["apt-get", "install", "x"], False, "x")]
        text = priv.pkexec_script(steps)
        self.assertIn("'a b' || exit 1", text)
        self.assertIn("apt-get install x || echo", text)
        self.assertIn("DEBIAN_FRONTEND=noninteractive", text)

    def test_pkexec_runs_one_authorized_batch(self):
        calls = []
        runner = priv.Privileged("pkexec", lambda command, **_k: calls.append(command) or SimpleNamespace(returncode=0))
        self.assertTrue(runner.run_steps([priv.Step(["a"]), priv.Step(["b"])]))
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][:3], ["pkexec", "/bin/sh", "-c"])

    def test_sudo_stops_at_failed_required_step_but_continues_after_optional_failure(self):
        calls = []

        def run(command, **_k):
            calls.append(command)
            return SimpleNamespace(returncode=1 if command[-1] == "bad" else 0)

        runner = priv.Privileged("sudo", run)
        try:
            self.assertTrue(runner.run_steps([priv.Step(["x", "bad"], False), priv.Step(["x", "ok"], True)]))
            self.assertFalse(runner.run_steps([priv.Step(["x", "bad"], True), priv.Step(["x", "never"], True)]))
        finally:
            runner.close()
        self.assertNotIn(["sudo", "-E", "x", "never"], calls)


class RunnerTests(unittest.TestCase):
    def test_runner_sources(self):
        self.assertEqual(s.runner_spec("dwproton-11.0-16-x86_64")[0],
                         "https://github.com/dawn-winery/dwproton-mirror/releases/download/dwproton-11.0-16/"
                         "dwproton-11.0-16-x86_64.tar.xz")
        self.assertTrue(s.runner_spec("dwproton-11.0-16-x86_64")[1])
        self.assertEqual(s.runner_spec("dwproton-11.0-18-x86_64")[0],
                         "https://github.com/dawn-winery/dwproton-mirror/releases/download/dwproton-11.0-18/"
                         "dwproton-11.0-18-x86_64.tar.xz")
        self.assertIsNone(s.runner_spec("dwproton-11.0-18-x86_64")[1])
        self.assertTrue(s.runner_spec("GE-Proton10-22")[1])
        self.assertTrue(s.runner_spec("GE-Proton10-30")[0].endswith("GE-Proton10-30/GE-Proton10-30.tar.gz"))
        self.assertIsNone(s.runner_spec("../evil"))
        self.assertIsNone(s.runner_spec("Proton-CachyOS"))

    def test_wine_major_reads_the_binary_not_the_name(self):
        with tempfile.TemporaryDirectory() as directory:
            wine = Path(directory, "files/bin/wine")
            touch(wine, "#!/bin/sh\necho wine-10.0.2\n")
            wine.chmod(0o755)
            self.assertEqual(s.wine_major(directory), 10)
            self.assertIsNone(s.wine_major(Path(directory, "missing")))


class FileTests(unittest.TestCase):
    def test_game_is_found_in_a_sibling_folder_but_not_in_cache_folders(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for folder in ("logs", ".hidden", "HymnRO"):
                touch(root / folder / "HymnRO.exe")
                touch(root / folder / "HymnRO Patcher.exe")
            self.assertEqual(s.find_game_near(root), root / "HymnRO")

    def test_webview2_search_prefers_the_newest_complete_runtime(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            for version in ("9.0.1", "10.0.2"):
                base = home / ".local/share/x/drive_c/EdgeWebView/Application" / version
                touch(base / "msedgewebview2.exe")
                touch(base / "EBWebView/x86/EmbeddedBrowserWebView.dll")
            broken = home / "y/EdgeWebView/Application/99.0.0"
            touch(broken / "msedgewebview2.exe")
            self.assertEqual(s.find_webview2(home).name, "10.0.2")

    def test_config_survives_sourcing_by_bash_even_with_spaces(self):
        text = s.render_config(
            game=Path("/games/Hymn RO"), state=Path("/state"), runners=Path("/state/runners"),
            pfx=Path("/state/pfx"), client="GE", launcher="DW",
            wv2_win=r"C:\Program Files (x86)\Microsoft\EdgeWebView\Application\1.2", relay=1,
            umu="/usr/bin/umu-run", now="now",
        )
        out = subprocess.run(["bash", "-c", f"{text}\nprintf '%s|%s' \"$HYMNRO_GAME\" \"$HYMNRO_WV2_FOLDER\""],
                             capture_output=True, text=True, check=True).stdout
        self.assertEqual(out, r"/games/Hymn RO|C:\Program Files (x86)\Microsoft\EdgeWebView\Application\1.2")

    def test_pins_and_paths(self):
        self.assertEqual(s.count_win7_pins("a REG_SZ ~ WIN7SP1\nb REG_SZ ~ WIN7SP1\nc x"), 2)
        self.assertEqual(s.wine_path("/home/u/Games/HymnRO"), r"Z:\home\u\Games\HymnRO")

    def test_ask_reports_closed_input_instead_of_looping(self):
        with self.assertRaises(EOFError):
            s.ask("Game folder", "", io.StringIO(""))
        self.assertEqual(s.ask("Game folder", "/x", io.StringIO("\n")), "/x")

    def test_download_reports_bytes_and_rejects_truncated_response(self):
        class Response(io.BytesIO):
            def __init__(self, content, length):
                super().__init__(content)
                self.headers = {"Content-Length": length} if length else {}

        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "runner"
            for length in ("524288", ""):
                output = io.StringIO()
                with self.subTest(length=length), \
                     unittest.mock.patch("sys.stdout", output):
                    s.download("https://example.test/runner", target,
                               opener=lambda *_args, **_kwargs: Response(b"x" * 524288, length))
                    self.assertIn(f"HYMNRO_DOWNLOAD 262144 {length or '0'}", output.getvalue())
                    self.assertIn("HYMNRO_DOWNLOAD_END", output.getvalue())
                    self.assertEqual(target.stat().st_size, 524288)
            output = io.StringIO()
            with unittest.mock.patch("sys.stdout", output):
                with self.assertRaisesRegex(OSError, "size mismatch"):
                    s.download("https://example.test/runner", target,
                               opener=lambda *_args, **_kwargs: Response(b"short", "100"))
            self.assertNotIn("HYMNRO_DOWNLOAD_END", output.getvalue())
            self.assertEqual(target.stat().st_size, 524288)
            self.assertFalse(target.with_name("runner.part").exists())


class CoreFontsTests(unittest.TestCase):
    def test_installs_in_client_proton_prefix_and_skips_when_complete(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            setup = s.Setup(s.build_parser().parse_args([]), env={"HOME": directory})
            setup.logs = root / "logs"
            setup.logs.mkdir()
            prefix = root / "client"
            fonts = prefix / "pfx/drive_c/windows/Fonts"
            fonts.mkdir(parents=True)

            def install(*_args, **_kwargs):
                for name in (*s.CORE_FONTS, "corefonts.installed"):
                    touch(fonts / name)
                return SimpleNamespace(returncode=0)

            setup.umu_run = Mock(side_effect=install)
            setup.install_corefonts(prefix)
            setup.umu_run.assert_called_once_with(
                setup.client_runner, prefix, "waitforexitandrun", "winetricks", "corefonts",
                log=setup.logs / "corefonts.log",
            )
            setup.install_corefonts(prefix)
            self.assertEqual(setup.umu_run.call_count, 1)

    def test_reports_failed_or_incomplete_installation(self):
        for returncode in (0, 1):
            with self.subTest(returncode=returncode), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                setup = s.Setup(s.build_parser().parse_args([]), env={"HOME": directory})
                setup.logs = root
                setup.umu_run = Mock(return_value=SimpleNamespace(returncode=returncode))
                with self.assertRaisesRegex(s.SetupError, "corefonts.log"):
                    setup.install_corefonts(root / "client")


if __name__ == "__main__":
    unittest.main()
