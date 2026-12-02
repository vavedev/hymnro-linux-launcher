import os
import subprocess
import tempfile
import unittest
from pathlib import Path


RUNNER = Path(__file__).resolve().parents[1] / "scripts" / "run_hymnro.sh"


class RunnerDpiTests(unittest.TestCase):
    def run_setup(self, client_dpi=None, shared_prefix=False):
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
                (prefix / "user.reg").write_text(
                    '[Software\\\\Wine\\\\Fonts]\n"LogPixels"=dword:00000060\n'
                )
                (prefix / "system.reg").touch()
            log = root / "calls"
            umu = root / "umu-run"
            umu.write_text(
                '#!/bin/sh\nprintf "%s|%s\\n" "$WINEPREFIX" "$*" >> "$CALLS"\n'
            )
            umu.chmod(0o755)
            conf = root / "config"
            conf.write_text(
                f"HYMNRO_GAME={game}\nHYMNRO_STATE={root}/state\n"
                f"HYMNRO_CLIENT_RUNNER={root}/client-runner\n"
                f"HYMNRO_LAUNCHER_RUNNER={root}/launcher-runner\n"
                f"HYMNRO_CLIENT_PFX={client}\nHYMNRO_LAUNCHER_PFX={launcher}\n"
                f"HYMNRO_UMU={umu}\n"
            )
            env = os.environ.copy()
            env.update({
                "HYMNRO_CONF": str(conf),
                "HYMNRO_DPI": "192",
                "HYMNRO_INTEGRATED_GPU_DEVICE": "test GPU",
                "CALLS": str(log),
            })
            env.pop("HYMNRO_CLIENT_DPI", None)
            if client_dpi is not None:
                env["HYMNRO_CLIENT_DPI"] = str(client_dpi)
            result = subprocess.run(
                ["bash", str(RUNNER), "--setup"], env=env, text=True,
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30, check=True,
            )
            calls = log.read_text().splitlines()
            return result.stdout, [
                (Path(prefix).name, arguments)
                for prefix, arguments in (call.split("|", 1) for call in calls)
                if arguments.startswith("reg add ")
            ]

    def test_default_scales_both_prefixes(self):
        output, calls = self.run_setup()
        self.assertIn("setting Wine DPI 192 in client", output)
        self.assertIn("setting Wine DPI 192 in launcher", output)
        self.assertEqual(len(calls), 6)
        self.assertTrue(all("/d 192 /f" in arguments for _, arguments in calls))

    def test_client_override_does_not_change_patcher(self):
        _, calls = self.run_setup(client_dpi=144)
        client = [arguments for prefix, arguments in calls if prefix == "client"]
        launcher = [arguments for prefix, arguments in calls if prefix == "launcher"]
        self.assertEqual(len(client), 3)
        self.assertEqual(len(launcher), 3)
        self.assertTrue(all("/d 144 /f" in arguments for arguments in client))
        self.assertTrue(all("/d 192 /f" in arguments for arguments in launcher))

    def test_shared_prefix_is_set_once_using_client_override(self):
        _, calls = self.run_setup(client_dpi=144, shared_prefix=True)
        self.assertEqual(len(calls), 3)
        self.assertTrue(all("/d 144 /f" in arguments for _, arguments in calls))


if __name__ == "__main__":
    unittest.main()
