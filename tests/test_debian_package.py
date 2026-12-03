import importlib.util
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("debian_build", ROOT / "packaging/debian/build.py")
build = importlib.util.module_from_spec(spec)
spec.loader.exec_module(build)


@unittest.skipUnless(shutil.which("dpkg-deb"), "dpkg-deb is required")
class DebianPackageTests(unittest.TestCase):
    def test_build_and_run_extracted_package(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            output = root / "package.deb"
            old_umask = os.umask(0o002)
            try:
                with patch.object(build, "OUTPUT", output):
                    build.build()
            finally:
                os.umask(old_umask)
            fields = subprocess.run(
                ["dpkg-deb", "-f", str(output)], capture_output=True, text=True, check=True
            ).stdout
            self.assertIn(f"Version: {build.VERSION}", fields)
            self.assertIn("Architecture: amd64", fields)
            self.assertIn("python3-pyqt6 (>= 6.6)", fields)
            extracted = root / "extracted"
            subprocess.run(["dpkg-deb", "-x", str(output), str(extracted)], check=True)
            self.assertEqual((extracted / "usr").stat().st_mode & 0o777, 0o755)
            self.assertEqual((extracted / "usr/lib/hymnro").stat().st_mode & 0o777, 0o755)
            launcher = extracted / "usr/bin/hymnro-linux-launcher"
            self.assertTrue(launcher.is_symlink())
            self.assertTrue(os.access(launcher, os.X_OK))
            self.assertTrue((extracted / "usr/share/applications/io.github.vavedev.HymnRO.desktop").is_file())
            self.assertTrue((extracted / "usr/share/icons/hicolor/scalable/apps/hymnro.svg").is_file())
            result = subprocess.run(
                [str(launcher), "--backend", "play", "--help"],
                cwd=root, capture_output=True, text=True,
                env={**os.environ, "PATH": f"{Path(sys.executable).parent}{os.pathsep}{os.environ.get('PATH', '')}"},
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("usage:", result.stdout.lower())

    def test_failed_build_preserves_existing_package(self):
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary) / "package.deb"
            output.write_bytes(b"previous")
            with patch.object(build, "OUTPUT", output), \
                 patch.object(build.subprocess, "run", side_effect=subprocess.CalledProcessError(1, "dpkg-deb")):
                with self.assertRaises(subprocess.CalledProcessError):
                    build.build()
            self.assertEqual(output.read_bytes(), b"previous")


if __name__ == "__main__":
    unittest.main()
