import hashlib
import io
import os
import subprocess
import sys
import tempfile
import unittest
import urllib.error
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import hymnro_update as u
import hymnro_distro as d


NAMES = {
    "debian": f"{u.PACKAGE}_1.3.0_amd64.deb",
    "arch": f"{u.PACKAGE}-1.3.0-1-x86_64.pkg.tar.zst",
    "fedora": f"{u.PACKAGE}-1.3.0-1.x86_64.rpm",
}


class Response(io.BytesIO):
    def __init__(self, content, length=True):
        super().__init__(content)
        self.headers = {"Content-Length": str(len(content))} if length else {}


def manifest(content=b"package"):
    digest = hashlib.sha256(content).hexdigest()
    return "".join(f"{digest}  {name}\n" for name in NAMES.values()).encode()


def redirect(location, code=302):
    return urllib.error.HTTPError(u.REPOSITORY, code, "response", {"Location": location}, io.BytesIO())


class ReleaseTests(unittest.TestCase):
    def test_numeric_version_order_and_strict_release_redirect(self):
        with patch.object(u, "VERSION", "1.2.0"):
            self.assertEqual(u.available_version("1.10.0"), "1.10.0")
            self.assertIsNone(u.available_version("1.1.99"))
            self.assertIsNone(u.available_version("1.2.0"))
        opener = SimpleNamespace(open=lambda *_a, **_kw: (_ for _ in ()).throw(
            redirect(f"{u.REPOSITORY}/releases/tag/v1.3.0")))
        with patch.object(u.urllib.request, "build_opener", return_value=opener):
            self.assertEqual(u.latest_version(), "1.3.0")
        for location in ("https://example.test/releases/tag/v1.3.0",
                         f"{u.REPOSITORY}/releases/tag/v1.3.0-beta"):
            opener = SimpleNamespace(open=lambda *_a, **_kw: (_ for _ in ()).throw(redirect(location)))
            with self.subTest(location=location), patch.object(u.urllib.request, "build_opener", return_value=opener):
                with self.assertRaises(u.UpdateError):
                    u.latest_version()

    def test_startup_check_uses_no_api_or_credentials(self):
        from unittest.mock import Mock

        opener = Mock()
        opener.open.side_effect = redirect(f"{u.REPOSITORY}/releases/tag/v1.3.0")
        with patch.object(u.urllib.request, "build_opener", return_value=opener):
            self.assertEqual(u.latest_version(), "1.3.0")
        request = opener.open.call_args.args[0]
        self.assertEqual(request.full_url, f"{u.REPOSITORY}/releases/latest")
        self.assertEqual(request.get_method(), "HEAD")
        self.assertIsNone(request.get_header("Authorization"))
        self.assertIsNone(request.get_header("Cookie"))

    def test_rate_limit_reports_retry_without_exposing_response(self):
        opener = SimpleNamespace(open=lambda *_a, **_kw: (_ for _ in ()).throw(
            urllib.error.HTTPError(u.REPOSITORY, 429, "private data", {}, io.BytesIO())))
        with patch.object(u.urllib.request, "build_opener", return_value=opener):
            with self.assertRaises(u.UpdateError) as raised:
                u.latest_version()
        self.assertIn("try again later", str(raised.exception))
        self.assertNotIn("private data", str(raised.exception))

    def test_selects_exact_distro_asset_from_manifest(self):
        for family in NAMES:
            with self.subTest(family=family), patch.object(u, "open_url", return_value=Response(manifest())):
                asset = u.package_asset("1.3.0", family)
                self.assertEqual(asset[0], NAMES[family])
                self.assertEqual(asset[1], f"{u.REPOSITORY}/releases/download/v1.3.0/{NAMES[family]}")
        for content in (b"", manifest() + manifest(), b"broken checksum"):
            with self.subTest(content=content), patch.object(u, "open_url", return_value=Response(content)):
                with self.assertRaises(u.UpdateError):
                    u.package_asset("1.3.0", "arch")

    def test_derivative_selects_family_package_and_installer(self):
        for os_release, family, manager in (
            ('ID=linuxmint\nID_LIKE="ubuntu debian"', "debian", "apt-get"),
            ('ID=manjaro\nID_LIKE=arch', "arch", "pacman"),
            ('ID=other\nID_LIKE=fedora', "fedora", "dnf"),
        ):
            with self.subTest(family=family), patch.object(u, "open_url", return_value=Response(manifest())):
                detected = d.detect_family(d.parse_os_release(os_release))
                asset = u.package_asset("1.3.0", detected)
                self.assertEqual(asset[0], NAMES[family])
                self.assertEqual(u.install_command(detected, asset[0])[0], manager)

    def test_release_workflow_manifest_is_accepted_for_each_package(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            for family, name in NAMES.items():
                directory = root / family
                directory.mkdir()
                (directory / name).write_bytes(b"package")
            result = subprocess.run(
                ["sh", "-c", "sha256sum */* | sed 's@  [^/]*/@  @'"],
                cwd=root, capture_output=True, check=True,
            )
            for family in NAMES:
                with self.subTest(family=family), \
                     patch.object(u, "open_url", return_value=Response(result.stdout)):
                    self.assertEqual(u.package_asset("1.3.0", family)[2],
                                     hashlib.sha256(b"package").hexdigest())

    def test_download_requires_matching_digest_with_or_without_length(self):
        asset = (NAMES["arch"], "https://example.test", hashlib.sha256(b"package").hexdigest())
        for content, length, succeeds in ((b"package", True, True), (b"package", False, True),
                                          (b"tamper!", True, False), (b"", False, False)):
            with self.subTest(content=content, length=length), tempfile.TemporaryDirectory() as directory, \
                 patch.object(u, "open_url", return_value=Response(content, length)):
                if succeeds:
                    self.assertEqual(u.download_package(asset, Path(directory)).read_bytes(), content)
                else:
                    with self.assertRaises(u.UpdateError):
                        u.download_package(asset, Path(directory))

    def test_download_reports_real_progress_before_verification(self):
        content = b"x" * (128 * 1024)
        asset = (NAMES["arch"], "https://example.test", hashlib.sha256(content).hexdigest())
        output = io.StringIO()
        with tempfile.TemporaryDirectory() as directory, \
             patch.object(u, "open_url", return_value=Response(content)), \
             patch("sys.stdout", output):
            u.download_package(asset, Path(directory))
        lines = output.getvalue().splitlines()
        self.assertIn("HYMNRO_DOWNLOAD 0 131072", lines)
        self.assertIn("HYMNRO_DOWNLOAD 65536 131072", lines)
        self.assertIn("HYMNRO_DOWNLOAD 131072 131072", lines)
        self.assertEqual(lines[-1], "HYMNRO_DOWNLOAD_END")

    def test_source_checkout_is_not_a_native_installation(self):
        self.assertFalse(u.native_installation())


class InstallationTests(unittest.TestCase):
    def test_install_checks_and_uses_native_package_manager(self):
        for family, manager in (("debian", "apt-get"), ("arch", "pacman"), ("fedora", "dnf")):
            def open_release(url):
                return Response(manifest() if url.endswith("/SHA256SUMS") else b"package")

            with self.subTest(family=family), tempfile.TemporaryDirectory() as temporary, \
                 patch.dict(u.os.environ, {"XDG_CACHE_HOME": temporary}), \
                 patch.object(u, "native_installation", return_value=True), \
                 patch.object(u.platform, "machine", return_value="x86_64"), \
                 patch.object(u.shutil, "which", return_value="/usr/bin/pkexec"), \
                 patch.object(u, "detect_distro", return_value=SimpleNamespace(family=family)), \
                 patch.object(u, "latest_version", return_value="1.3.0"), \
                 patch.object(u, "open_url", side_effect=open_release), \
                 patch.object(u, "open_private_log", return_value=io.BytesIO()), \
                 patch.object(u.subprocess, "run", return_value=subprocess.CompletedProcess([], 0)) as run:
                u.install_update("1.3.0")
                command = run.call_args.args[0]
                self.assertEqual(command[:2], ["pkexec", manager])
                self.assertTrue(command[-1].endswith(NAMES[family]))

    def test_stale_release_or_unverified_package_is_not_installed(self):
        with tempfile.TemporaryDirectory() as temporary, \
             patch.dict(u.os.environ, {"XDG_CACHE_HOME": temporary}), \
             patch.object(u, "native_installation", return_value=True), \
             patch.object(u.platform, "machine", return_value="x86_64"), \
             patch.object(u.shutil, "which", return_value="/usr/bin/pkexec"), \
             patch.object(u, "detect_distro", return_value=SimpleNamespace(family="arch")), \
             patch.object(u, "latest_version", return_value="1.3.0"), \
             patch.object(u, "open_url", side_effect=lambda url: Response(
                 manifest() if url.endswith("/SHA256SUMS") else b"tamper!")), \
             patch.object(u.subprocess, "run") as run:
            with self.assertRaisesRegex(u.UpdateError, "changed"):
                u.install_update("1.2.5")
            with self.assertRaisesRegex(u.UpdateError, "SHA-256"):
                u.install_update("1.3.0")
            run.assert_not_called()

    def test_failed_authorization_is_reported_without_package_manager_output(self):
        with tempfile.TemporaryDirectory() as temporary, \
             patch.dict(u.os.environ, {"XDG_CACHE_HOME": temporary}), \
             patch.object(u, "native_installation", return_value=True), \
             patch.object(u.platform, "machine", return_value="x86_64"), \
             patch.object(u.shutil, "which", return_value="/usr/bin/pkexec"), \
             patch.object(u, "detect_distro", return_value=SimpleNamespace(family="arch")), \
             patch.object(u, "latest_version", return_value="1.3.0"), \
             patch.object(u, "open_url", side_effect=lambda url: Response(
                 manifest() if url.endswith("/SHA256SUMS") else b"package")), \
             patch.object(u, "open_private_log", return_value=io.BytesIO()), \
             patch.object(u.subprocess, "run", return_value=subprocess.CompletedProcess([], 126)):
            with self.assertRaisesRegex(u.UpdateError, "authorization was cancelled"):
                u.install_update("1.3.0")

    def test_missing_authorization_tool_stops_before_downloading(self):
        with patch.object(u, "native_installation", return_value=True), \
             patch.object(u.platform, "machine", return_value="x86_64"), \
             patch.object(u.shutil, "which", return_value=None), \
             patch.object(u, "latest_version") as latest:
            with self.assertRaisesRegex(u.UpdateError, "pkexec"):
                u.install_update("1.3.0")
            latest.assert_not_called()

    def test_concurrent_updates_do_not_run_together(self):
        with tempfile.TemporaryDirectory() as temporary, patch.dict(u.os.environ, {"XDG_CACHE_HOME": temporary}):
            with u.update_lock():
                with self.assertRaisesRegex(u.UpdateError, "already in progress"):
                    with u.update_lock():
                        self.fail("second update acquired the lock")
            with u.update_lock():
                pass

    def test_another_process_cannot_install_while_lock_is_held(self):
        with tempfile.TemporaryDirectory() as temporary, patch.dict(u.os.environ, {"XDG_CACHE_HOME": temporary}):
            with u.update_lock():
                result = subprocess.run(
                    [sys.executable, "-c",
                     "import hymnro_update as u\nwith u.update_lock(): pass"],
                    env={**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src")},
                    text=True, capture_output=True, timeout=10,
                )
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("already in progress", result.stderr)


if __name__ == "__main__":
    unittest.main()
