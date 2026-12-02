import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from hymnro_wine import prepare_wine_command


class PrepareWineCommandTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        root = Path(self.temporary.name)
        self.game = root / "game"
        self.game.mkdir()
        for name in ("HymnRO.exe", "HymnRO Patcher.exe"):
            (self.game / name).touch()
        self.umu = root / "umu-run"
        self.umu.write_text("#!/bin/sh\nexit 0\n")
        self.umu.chmod(0o755)
        self.config = {
            "HYMNRO_GAME": str(self.game),
            "HYMNRO_LAUNCHER_RUNNER": str(root / "runner"),
            "HYMNRO_LAUNCHER_PFX": str(root / "prefix"),
            "HYMNRO_UMU": str(self.umu),
            "HYMNRO_WV2_FOLDER": r"C:\WebView2",
        }
        self.env = {
            "PATH": os.defpath,
            "HOME": str(root),
            "XCURSOR_THEME": "example",
            "XCURSOR_SIZE": "24",
            "HYMNRO_DPI": "192",
            "APPDIR": "/tmp/app",
            "LD_LIBRARY_PATH": "/tmp/app/usr/lib/hymnro/_internal:/host/libs",
            "VK_DRIVER_FILES": "/unwanted",
        }

    def test_wine_command_uses_launcher_prefix_and_sanitized_environment(self):
        argv, cwd, env = prepare_wine_command(self.config, ["winecfg", "-v"], self.env)
        self.assertEqual(argv, [str(self.umu), "winecfg", "-v"])
        self.assertEqual(cwd, self.game)
        self.assertEqual(env["WINEPREFIX"], self.config["HYMNRO_LAUNCHER_PFX"])
        self.assertEqual(env["STEAM_COMPAT_DATA_PATH"], self.config["HYMNRO_LAUNCHER_PFX"])
        self.assertEqual(env["PROTONPATH"], self.config["HYMNRO_LAUNCHER_RUNNER"])
        self.assertEqual(env["PROTON_VERB"], "run")
        self.assertEqual(env["XCURSOR_SIZE"], "48")
        self.assertEqual(env["LD_LIBRARY_PATH"], "/host/libs")
        self.assertNotIn("VK_DRIVER_FILES", env)
        self.assertEqual(env["WEBVIEW2_BROWSER_EXECUTABLE_FOLDER"], r"C:\WebView2")

    def test_display_width_sets_default_cursor_scaling(self):
        del self.env["HYMNRO_DPI"]
        with patch("hymnro_wine._output", return_value="  2560x1600  60.00*+"):
            _, _, env = prepare_wine_command(self.config, ["winecfg"], self.env)
        self.assertEqual(env["XCURSOR_SIZE"], "36")

    def test_missing_game_file_is_reported(self):
        (self.game / "HymnRO.exe").unlink()
        with self.assertRaisesRegex(ValueError, "Game file not found"):
            prepare_wine_command(self.config, ["winecfg"], self.env)

    def test_missing_umu_is_reported(self):
        self.umu.unlink()
        with self.assertRaisesRegex(FileNotFoundError, "umu-run not found"):
            prepare_wine_command(self.config, ["winecfg"], self.env)


if __name__ == "__main__":
    unittest.main()
