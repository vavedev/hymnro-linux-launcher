import os
import subprocess
import tempfile
import unittest
from pathlib import Path


RUNNER = Path(__file__).resolve().parents[1] / "scripts" / "run_hymnro.sh"


class ClientDpiCompatibilityTests(unittest.TestCase):
    def run_client(self, value=None, value_type="REG_SZ", query_fails=False, mode="client"):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            game = root / "game"
            game.mkdir()
            for name in ("HymnRO.exe", "HymnRO Patcher.exe", "Setup.exe"):
                (game / name).touch()
            for name in ("client", "launcher"):
                prefix = root / name
                (prefix / "drive_c").mkdir(parents=True)
                (prefix / "system.reg").touch()
                (prefix / "user.reg").write_text(
                    '[Software\\\\Wine\\\\Fonts]\n"LogPixels"=dword:00000060\n'
                )
            calls = root / "calls"
            umu = root / "umu-run"
            umu.write_text(
                '#!/bin/sh\n'
                'printf "%s|%s\\n" "$WINEPREFIX" "$*" >> "$CALLS"\n'
                'if [ "$1" = reg ] && [ "$2" = query ]; then\n'
                '  [ "$QUERY_FAILS" = 1 ] && exit 1\n'
                '  printf "HKEY_CURRENT_USER\\\\Layers\\n"\n'
                '  if [ "$HAS_VALUE" = 1 ]; then\n'
                '    printf "    HymnRO.exe    %s    %s\\n" "$VALUE_TYPE" "$VALUE"\n'
                '  fi\n'
                'fi\n'
            )
            umu.chmod(0o755)
            conf = root / "config"
            conf.write_text(
                f"HYMNRO_GAME={game}\nHYMNRO_STATE={root}/state\n"
                f"HYMNRO_CLIENT_RUNNER={root}/client-runner\n"
                f"HYMNRO_LAUNCHER_RUNNER={root}/launcher-runner\n"
                f"HYMNRO_CLIENT_PFX={root}/client\n"
                f"HYMNRO_LAUNCHER_PFX={root}/launcher\nHYMNRO_UMU={umu}\n"
            )
            token = root / "token"
            token.write_text("test-token test-user\n")
            env = os.environ.copy()
            env.update({
                "HYMNRO_CONF": str(conf),
                "HYMNRO_DPI": "96",
                "HYMNRO_INTEGRATED_GPU_DEVICE": "test GPU",
                "CALLS": str(calls),
                "HAS_VALUE": "1" if value is not None else "0",
                "VALUE": value or "",
                "VALUE_TYPE": value_type,
                "QUERY_FAILS": "1" if query_fails else "0",
            })
            env.pop("HYMNRO_CLIENT_DPI", None)
            args = ["--client", str(token)] if mode == "client" else ["--setup"]
            result = subprocess.run(
                ["bash", str(RUNNER), *args], env=env, text=True,
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30,
            )
            return result, calls.read_text().splitlines(), token.exists()

    def test_adds_client_only_flag_without_changing_other_layers(self):
        result, calls, _ = self.run_client("~ WIN7SP1 OTHERFLAG")
        self.assertEqual(result.returncode, 0, result.stderr)
        writes = [line for line in calls if "|reg add " in line]
        self.assertEqual(len(writes), 1)
        self.assertIn("/client|reg add ", writes[0])
        self.assertIn("/v HymnRO.exe /t REG_SZ /d ~ WIN7SP1 OTHERFLAG DPIUNAWARE /f", writes[0])

    def test_existing_flag_is_not_rewritten(self):
        result, calls, _ = self.run_client("~ WIN7SP1 DPIUNAWARE")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(any("|reg add " in line for line in calls))

    def test_missing_value_is_created(self):
        result, calls, _ = self.run_client()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(any("/v HymnRO.exe /t REG_SZ /d DPIUNAWARE /f" in line for line in calls))

    def test_registry_failure_does_not_consume_token_or_launch_game(self):
        result, calls, token_exists = self.run_client(query_fails=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Could not read the client compatibility settings", result.stderr)
        self.assertTrue(token_exists)
        self.assertFalse(any("HymnRO.exe 1rag1" in line for line in calls))

    def test_non_string_setting_is_not_overwritten(self):
        result, calls, token_exists = self.run_client("1", value_type="REG_DWORD")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("not a string", result.stderr)
        self.assertTrue(token_exists)
        self.assertFalse(any("|reg add " in line for line in calls))

    def test_setup_does_not_change_client_compatibility(self):
        result, calls, _ = self.run_client(mode="setup")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(any("|reg query " in line or "|reg add " in line for line in calls))


if __name__ == "__main__":
    unittest.main()
