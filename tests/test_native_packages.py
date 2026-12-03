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


def load_builder(family):
    spec = importlib.util.spec_from_file_location(f"{family}_build", ROOT / f"packaging/{family}/build.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


arch = load_builder("arch")
rpm = load_builder("rpm")


def run_launcher(root):
    launcher = root / "usr/bin/hymnro-linux-launcher"
    if not launcher.is_symlink() or not os.access(launcher, os.X_OK):
        raise AssertionError("Package launcher is missing or not executable")
    return subprocess.run(
        [str(launcher), "--backend", "play", "--help"], cwd=root,
        capture_output=True, text=True, check=True,
        env={**os.environ, "PATH": f"{Path(sys.executable).parent}{os.pathsep}{os.environ.get('PATH', '')}"},
    ).stdout


@unittest.skipUnless(shutil.which("bsdtar") and shutil.which("zstd"), "bsdtar and zstd are required")
class ArchPackageTests(unittest.TestCase):
    def test_build_and_run_extracted_package(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            output = root / "package.pkg.tar.zst"
            with patch.object(arch, "OUTPUT", output):
                arch.build()
            metadata = subprocess.run(
                ["bsdtar", "-xOf", str(output), ".PKGINFO"], capture_output=True, text=True, check=True
            ).stdout
            self.assertIn(f"pkgver = {arch.VERSION}-1\n", metadata)
            self.assertIn("arch = x86_64\n", metadata)
            self.assertIn("depend = python-pyqt6>=6.6\n", metadata)
            extracted = root / "extracted"
            extracted.mkdir()
            subprocess.run(["bsdtar", "-xf", str(output), "-C", str(extracted)], check=True)
            self.assertTrue((extracted / ".MTREE").is_file())
            self.assertIn("usage:", run_launcher(extracted).lower())

            if shutil.which("pacman") and shutil.which("fakeroot"):
                install_root = root / "install"
                database = install_root / "var/lib/pacman"
                database.mkdir(parents=True)
                config = root / "pacman.conf"
                config.write_text("[options]\nArchitecture = x86_64\nSigLevel = Never\n")
                command = [
                    "fakeroot", "pacman", "--config", str(config), "--root", str(install_root),
                    "--dbpath", str(database), "--logfile", str(root / "pacman.log"),
                ]
                subprocess.run(
                    [*command, "--noconfirm", "--noscriptlet", "-Udd", str(output)],
                    capture_output=True, text=True, check=True,
                )
                result = subprocess.run(
                    [*command, "-Qkk", arch.PACKAGE], capture_output=True, text=True, check=True,
                )
                self.assertIn("0 altered files", result.stdout)
                self.assertIn("usage:", run_launcher(install_root).lower())

    def test_failed_build_preserves_existing_package(self):
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary) / "package.pkg.tar.zst"
            output.write_bytes(b"previous")
            mtree = subprocess.CompletedProcess("bsdtar", 0, stdout=b"mtree")
            with patch.object(arch, "OUTPUT", output), \
                 patch.object(arch.subprocess, "run", side_effect=[mtree, subprocess.CalledProcessError(1, "zstd")]):
                with self.assertRaises(subprocess.CalledProcessError):
                    arch.build()
            self.assertEqual(output.read_bytes(), b"previous")


@unittest.skipUnless(
    shutil.which("rpmbuild") and shutil.which("rpm") and shutil.which("bsdtar"),
    "rpmbuild, rpm and bsdtar are required",
)
class RpmPackageTests(unittest.TestCase):
    def test_build_and_run_extracted_package(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            output = root / f"{rpm.PACKAGE}-{rpm.VERSION}-1.x86_64.rpm"
            with patch.object(rpm, "OUTPUT", output):
                rpm.build()
            database = root / "rpmdb"
            database.mkdir()
            fields = subprocess.run(
                ["rpm", "--dbpath", str(database), "-qp", "--qf",
                 "%{VERSION} %{ARCH} %{LICENSE} %{PAYLOADFORMAT} %{PAYLOADCOMPRESSOR}", str(output)],
                capture_output=True, text=True, check=True,
            ).stdout
            self.assertEqual(fields, f"{rpm.VERSION} x86_64 Apache-2.0 cpio gzip")
            requires = subprocess.run(
                ["rpm", "--dbpath", str(database), "-qpR", str(output)],
                capture_output=True, text=True, check=True,
            ).stdout
            self.assertIn("python3-pyqt6 >= 6.6", requires)
            extracted = root / "extracted"
            extracted.mkdir()
            subprocess.run(["bsdtar", "-xf", str(output), "-C", str(extracted)], check=True)
            self.assertIn("usage:", run_launcher(extracted).lower())

    def test_failed_build_preserves_existing_package(self):
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary) / "package.rpm"
            output.write_bytes(b"previous")
            with patch.object(rpm, "OUTPUT", output), \
                 patch.object(rpm.subprocess, "run", side_effect=subprocess.CalledProcessError(1, "rpmbuild")):
                with self.assertRaises(subprocess.CalledProcessError):
                    rpm.build()
            self.assertEqual(output.read_bytes(), b"previous")


if __name__ == "__main__":
    unittest.main()
