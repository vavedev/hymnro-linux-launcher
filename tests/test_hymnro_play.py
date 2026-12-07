import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

SRC = Path(__file__).resolve().parents[1] / "src"
sys.path.insert(0, str(SRC))
import hymnro_session as session_mod
import hymnro_play as play_mod
from hymnro_probe import count_colours, pick_measurer
from hymnro_session import Session, compat_flags, log_pixels, parse_config, parse_integrated_gpu


class ConfigTests(unittest.TestCase):
    def test_captured_client_arguments_are_never_reported(self):
        launcher = Mock()
        launcher.s.proc = Path("/proc")
        launcher.s.launcher_pfx = "/prefix"
        backend = play_mod.SplitBackend(launcher)
        argv = ["HymnRO.exe", "-t:example-secret", "example-user", "another-sensitive-argument"]
        with patch.object(play_mod, "find_client_launch", return_value=argv):
            self.assertEqual(backend.find_client(), argv)
        logged = str(launcher.say.call_args_list)
        self.assertIn("arguments omitted", logged)
        self.assertNotIn("example-secret", logged)
        self.assertNotIn("example-user", logged)
        self.assertNotIn("another-sensitive-argument", logged)

    def test_reads_quoted_values_without_executing_them(self):
        values = parse_config("# note\nexport A='x y'\nB=\"$HOME/z\"\nC=$(touch /tmp/never)\nbad line\n")
        self.assertEqual(values["A"], "x y")
        self.assertEqual(values["B"], str(Path.home() / "z"))
        self.assertEqual(values["C"], "$(touch")
        self.assertNotIn("bad line", values)

    def test_unbalanced_quote_is_reported(self):
        with self.assertRaises(session_mod.ConfigError):
            parse_config("A='open\n")

    def test_game_directory_override_supersedes_stale_config(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            game = root / "New $HOME's game"
            game.mkdir()
            config = root / "linux.env"
            config.write_text(
                "HYMNRO_GAME=/missing\nHYMNRO_CLIENT_RUNNER=/client\nHYMNRO_LAUNCHER_RUNNER=/launcher\n"
                "HYMNRO_CLIENT_PFX=/client-prefix\nHYMNRO_LAUNCHER_PFX=/launcher-prefix\n"
            )
            args = play_mod.build_parser().parse_args(["--game-dir", str(game), "--check"])
            with patch.object(session_mod.Session, "find_umu"):
                session = play_mod.load_session(args, {"HYMNRO_CONF": str(config)})
            self.assertEqual(session.game, game)
            self.assertEqual(session.env["HYMNRO_GAME"], str(game))

    def test_play_still_stops_when_preflight_fails(self):
        session = Mock()
        launcher = play_mod.Launcher(session)
        with patch.object(play_mod, "check", return_value=1) as check:
            self.assertEqual(launcher.play(), 1)
        check.assert_called_once_with(session)
        session.ensure_client_dpi_compat.assert_not_called()


class ParserTests(unittest.TestCase):
    def test_integrated_gpu_is_the_first_integrated_device(self):
        summary = (
            "GPU0:\n\tdeviceType = PHYSICAL_DEVICE_TYPE_DISCRETE_GPU\n\tdeviceName = NVIDIA GeForce\n"
            "GPU1:\n\tdeviceType = PHYSICAL_DEVICE_TYPE_INTEGRATED_GPU\n\tdeviceName = AMD Radeon (RADV RENOIR)\n"
        )
        self.assertEqual(parse_integrated_gpu(summary), "AMD Radeon (RADV RENOIR)")
        self.assertIsNone(parse_integrated_gpu("GPU0:\n\tdeviceType = PHYSICAL_DEVICE_TYPE_DISCRETE_GPU\n"))

    def test_log_pixels_reads_the_fonts_section_only(self):
        with tempfile.TemporaryDirectory() as temporary:
            reg = Path(temporary) / "user.reg"
            reg.write_text('[Other]\n"LogPixels"=dword:00000001\n[Software\\\\Wine\\\\Fonts] 17\n"LogPixels"=dword:000000c0\n')
            self.assertEqual(log_pixels(reg), 192)
            self.assertEqual(log_pixels(Path(temporary) / "missing"), 96)

    def test_compat_flags(self):
        self.assertEqual(compat_flags("    hymnro.exe    REG_SZ    ~ WIN7SP1\n"), (True, "REG_SZ", "~ WIN7SP1"))
        self.assertEqual(compat_flags("    Other.exe    REG_SZ    X\n"), (False, "", ""))

    def test_colour_count_samples_pixels(self):
        self.assertEqual(count_colours(bytes([1, 2, 3]) * 30), 1)
        self.assertGreater(count_colours(bytes(range(256)) * 12), 50)

    def test_measurer_names_the_missing_piece(self):
        self.assertIn("no graphical session", pick_measurer({}))


class ProcessTests(unittest.TestCase):
    def make_session(self, root, proc):
        game = root / "game"
        game.mkdir()
        config = {
            "HYMNRO_GAME": str(game), "HYMNRO_CLIENT_RUNNER": str(root / "cr"),
            "HYMNRO_LAUNCHER_RUNNER": str(root / "lr"), "HYMNRO_CLIENT_PFX": str(root / "c"),
            "HYMNRO_LAUNCHER_PFX": str(root / "l"), "HYMNRO_STATE": str(root / "state"),
        }
        return Session(config, {}, proc=proc)

    def add_process(self, proc, pid, environ):
        entry = proc / str(pid)
        entry.mkdir()
        (entry / "environ").write_bytes(b"\0".join(environ) + b"\0")
        (entry / "stat").write_text(f"{pid} (x) S 1 1 1 0\n")

    def test_only_processes_of_the_prefix_are_selected(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            proc = root / "proc"
            proc.mkdir()
            self.add_process(proc, 4001, [f"WINEPREFIX={root}/l".encode()])
            self.add_process(proc, 4002, [f"STEAM_COMPAT_DATA_PATH={root}/l".encode()])
            self.add_process(proc, 4003, [f"WINEPREFIX={root}/c".encode()])
            self.add_process(proc, 4004, [b"HOME=/x"])
            self.assertEqual(sorted(self.make_session(root, proc).prefix_pids(root / "l")), [4001, 4002])

    def test_kill_prefix_signals_the_prefix_and_leaves_others(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            proc = root / "proc"
            proc.mkdir()
            self.add_process(proc, 4001, [f"WINEPREFIX={root}/l".encode()])
            self.add_process(proc, 4003, [f"WINEPREFIX={root}/c".encode()])
            session = self.make_session(root, proc)
            sent = []
            with patch.object(Session, "_signal", lambda self, pids, number: sent.append((tuple(pids), number))), \
                 patch.object(Session, "_wait_gone", lambda self, pids, seconds: []):
                session.kill_prefix(root / "lr", root / "l")
            self.assertEqual(sent[0][0], (4001,))
            self.assertNotIn(4003, sent[0][0])


class RunnerCliTests(unittest.TestCase):
    """Runs `hymnro_play.py` against a fake umu-run that records every call."""

    def run_play(self, *args, registry_value=None, value_type="REG_SZ", query_fails=False,
                 client_dpi=None, shared_prefix=False, dpi="192", token=False):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            game = root / "game"
            game.mkdir()
            for name in ("HymnRO.exe", "HymnRO Patcher.exe", "Setup.exe"):
                (game / name).touch()
            client = root / "client"
            launcher = client if shared_prefix else root / "launcher"
            for prefix in {client, launcher}:
                (prefix / "drive_c").mkdir(parents=True)
                (prefix / "system.reg").touch()
                (prefix / "user.reg").write_text('[Software\\\\Wine\\\\Fonts]\n"LogPixels"=dword:00000060\n')
            calls = root / "calls"
            umu = root / "umu-run"
            umu.write_text(
                '#!/bin/sh\nprintf "%s|%s\\n" "$WINEPREFIX" "$*" >> "$CALLS"\n'
                'if [ "$1" = reg ] && [ "$2" = query ]; then\n'
                '  [ "$QUERY_FAILS" = 1 ] && exit 1\n'
                '  printf "HKEY_CURRENT_USER\\\\Layers\\n"\n'
                '  [ "$HAS_VALUE" = 1 ] && printf "    HymnRO.exe    %s    %s\\n" "$VALUE_TYPE" "$VALUE"\n'
                'fi\nexit 0\n'
            )
            umu.chmod(0o755)
            conf = root / "config"
            conf.write_text(
                f"HYMNRO_GAME='{game}'\nHYMNRO_STATE='{root}/state'\n"
                f"HYMNRO_CLIENT_RUNNER='{root}/client-runner'\nHYMNRO_LAUNCHER_RUNNER='{root}/launcher-runner'\n"
                f"HYMNRO_CLIENT_PFX='{client}'\nHYMNRO_LAUNCHER_PFX='{launcher}'\nHYMNRO_UMU='{umu}'\n"
            )
            token_file = root / "token"
            token_file.write_text("test-token test-user\n")
            env = {k: v for k, v in os.environ.items() if k != "HYMNRO_CLIENT_DPI"}
            env.update({
                "HYMNRO_CONF": str(conf), "HYMNRO_DPI": dpi, "HYMNRO_INTEGRATED_GPU_DEVICE": "test GPU",
                "CALLS": str(calls), "HAS_VALUE": "1" if registry_value is not None else "0",
                "VALUE": registry_value or "", "VALUE_TYPE": value_type,
                "QUERY_FAILS": "1" if query_fails else "0", "PYTHONPATH": str(SRC),
            })
            if client_dpi is not None:
                env["HYMNRO_CLIENT_DPI"] = str(client_dpi)
            arguments = [str(token_file) if a == "TOKEN" else a for a in args]
            result = subprocess.run([sys.executable, str(SRC / "hymnro_play.py"), *arguments], env=env,
                                    text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60)
            recorded = calls.read_text().splitlines() if calls.exists() else []
            return result, recorded, token_file.exists()

    @staticmethod
    def registry_adds(calls):
        return [(Path(p).name, a) for p, a in (c.split("|", 1) for c in calls) if a.startswith("reg add ")]

    def test_dpi_scales_both_prefixes(self):
        result, calls, _ = self.run_play("--setup")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("setting Wine DPI 192 in client", result.stdout)
        self.assertIn("setting Wine DPI 192 in launcher", result.stdout)
        adds = self.registry_adds(calls)
        self.assertEqual(len(adds), 6)
        self.assertTrue(all("/d 192 /f" in a for _, a in adds))

    def test_client_dpi_override_leaves_the_patcher_alone(self):
        _, calls, _ = self.run_play("--setup", client_dpi=144)
        adds = self.registry_adds(calls)
        self.assertTrue(all("/d 144 /f" in a for p, a in adds if p == "client"))
        self.assertTrue(all("/d 192 /f" in a for p, a in adds if p == "launcher"))

    def test_shared_prefix_is_set_once(self):
        _, calls, _ = self.run_play("--setup", client_dpi=144, shared_prefix=True)
        adds = self.registry_adds(calls)
        self.assertEqual(len(adds), 3)
        self.assertTrue(all("/d 144 /f" in a for _, a in adds))

    def test_client_flag_is_added_without_touching_other_layers(self):
        result, calls, _ = self.run_play("--client", "TOKEN", registry_value="~ WIN7SP1 OTHERFLAG", dpi="96")
        self.assertEqual(result.returncode, 0, result.stderr)
        writes = [c for c in calls if "|reg add " in c]
        self.assertEqual(len(writes), 1)
        self.assertIn("/client|reg add ", writes[0])
        self.assertIn("/v HymnRO.exe /t REG_SZ /d ~ WIN7SP1 OTHERFLAG DPIUNAWARE /f", writes[0])
        self.assertTrue(any("HymnRO.exe 1rag1 -t:test-token test-user G Ragnarok" in c for c in calls))

    def test_existing_flag_is_not_rewritten_and_missing_value_is_created(self):
        _, calls, _ = self.run_play("--client", "TOKEN", registry_value="~ WIN7SP1 DPIUNAWARE", dpi="96")
        self.assertFalse(any("|reg add " in c for c in calls))
        _, calls, _ = self.run_play("--client", "TOKEN", dpi="96")
        self.assertTrue(any("/v HymnRO.exe /t REG_SZ /d DPIUNAWARE /f" in c for c in calls))

    def test_registry_failure_keeps_the_token_and_does_not_launch(self):
        result, calls, token_exists = self.run_play("--client", "TOKEN", query_fails=True, dpi="96")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Could not read the client compatibility settings", result.stderr)
        self.assertTrue(token_exists)
        self.assertFalse(any("HymnRO.exe 1rag1" in c for c in calls))

    def test_non_string_setting_is_not_overwritten(self):
        result, calls, token_exists = self.run_play("--client", "TOKEN", registry_value="1",
                                                    value_type="REG_DWORD", dpi="96")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("not a string", result.stderr)
        self.assertTrue(token_exists)
        self.assertFalse(any("|reg add " in c for c in calls))

    def test_token_is_consumed_after_a_successful_replay(self):
        _, _, token_exists = self.run_play("--client", "TOKEN", registry_value="~ DPIUNAWARE", dpi="96")
        self.assertFalse(token_exists)

    def test_setup_does_not_change_client_compatibility(self):
        _, calls, _ = self.run_play("--setup", dpi="96")
        self.assertFalse(any("|reg query " in c or "|reg add " in c for c in calls))

    def test_missing_config_is_explained(self):
        with tempfile.TemporaryDirectory() as temporary:
            env = {**os.environ, "HYMNRO_CONF": f"{temporary}/none", "PYTHONPATH": str(SRC)}
            result = subprocess.run([sys.executable, str(SRC / "hymnro_play.py"), "--check"], env=env,
                                    text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30)
            self.assertEqual(result.returncode, 1)
            self.assertIn("Install HymnRO Runners", result.stderr)


if __name__ == "__main__":
    unittest.main()
