"""Check official releases and install verified native package updates."""

import argparse
import fcntl
import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
from contextlib import contextmanager
from pathlib import Path

from hymnro_distro import UnsupportedDistro, detect_distro, installed_checker
from hymnro_priv import open_private_log, private_directory
from hymnro_progress import DownloadProgress, download_finished
from hymnro_version import VERSION

REPOSITORY = "https://github.com/vavedev/hymnro-linux-launcher"
PACKAGE = "hymnro-linux-launcher"
INSTALLED_LAUNCHER = Path("/usr/lib/hymnro/hymnro_launcher.py")
MAX_MANIFEST = 64 * 1024
MAX_PACKAGE = 100 * 1024 * 1024


class UpdateError(Exception):
    pass


class HTTPSRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not newurl.startswith("https://"):
            raise UpdateError("Refusing an insecure update redirect")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def version_tuple(version):
    if not isinstance(version, str) or not re.fullmatch(r"[0-9]{1,6}\.[0-9]{1,6}\.[0-9]{1,6}", version):
        raise UpdateError(f"Invalid release version: {version!r}")
    return tuple(map(int, version.split(".")))


def open_url(url):
    request = urllib.request.Request(url, headers={"User-Agent": f"{PACKAGE}/{VERSION}"})
    return urllib.request.build_opener(HTTPSRedirectHandler()).open(request, timeout=30)


def network_error(action, error):
    if isinstance(error, urllib.error.HTTPError):
        if error.code in (403, 429):
            return UpdateError(f"{action}: GitHub temporarily refused the request (HTTP {error.code}); try again later")
        return UpdateError(f"{action}: GitHub returned HTTP {error.code}")
    return UpdateError(f"{action}: network request failed; check your connection and try again")


def latest_version():
    request = urllib.request.Request(
        f"{REPOSITORY}/releases/latest",
        headers={"User-Agent": f"{PACKAGE}/{VERSION}"}, method="HEAD",
    )
    try:
        with urllib.request.build_opener(NoRedirectHandler()).open(request, timeout=30):
            raise UpdateError("GitHub did not return a latest-release redirect")
    except urllib.error.HTTPError as error:
        with error:
            if error.code not in (301, 302, 303, 307, 308):
                raise network_error("Could not check for updates", error) from error
            location = error.headers.get("Location", "")
    except OSError as error:
        raise network_error("Could not check for updates", error) from error
    prefix = f"{REPOSITORY}/releases/tag/v"
    if not location.startswith(prefix):
        raise UpdateError("GitHub returned an invalid latest-release redirect")
    version = location.removeprefix(prefix)
    version_tuple(version)
    return version


def available_version(version):
    return version if version_tuple(version) > version_tuple(VERSION) else None


def native_installation(launcher=INSTALLED_LAUNCHER):
    if Path(__file__).with_name("hymnro_launcher.py").resolve() != launcher:
        return False
    distro = detect_distro()
    return installed_checker(distro)(PACKAGE)


def package_asset(version, family):
    version_tuple(version)
    names = {
        "debian": f"{PACKAGE}_{version}_amd64.deb",
        "arch": f"{PACKAGE}-{version}-1-x86_64.pkg.tar.zst",
        "fedora": f"{PACKAGE}-{version}-1.x86_64.rpm",
    }
    if family not in names:
        raise UpdateError(f"Unsupported distribution family: {family}")
    name = names[family]
    base = f"{REPOSITORY}/releases/download/v{version}"
    try:
        with open_url(f"{base}/SHA256SUMS") as response:
            data = response.read(MAX_MANIFEST + 1)
    except OSError as error:
        raise network_error("Could not download release checksums", error) from error
    if len(data) > MAX_MANIFEST:
        raise UpdateError("Release checksum manifest is too large")
    try:
        lines = data.decode("ascii").splitlines()
    except UnicodeDecodeError as error:
        raise UpdateError("Release checksum manifest is invalid") from error
    matches = [match.group(1).lower() for line in lines
               if (match := re.fullmatch(r"([0-9a-fA-F]{64}) [ *](.+)", line))
               and match.group(2) == name]
    if len(matches) != 1:
        raise UpdateError(f"Release checksum manifest does not contain exactly one {name} entry")
    return name, f"{base}/{name}", matches[0]


def download_package(asset, destination):
    name, url, expected_digest = asset
    digest = hashlib.sha256()
    total = 0
    path = destination / name
    try:
        with open_url(url) as response, path.open("xb") as file:
            length = response.headers.get("Content-Length", "")
            expected_size = int(length) if length.isascii() and length.isdigit() else 0
            if expected_size > MAX_PACKAGE:
                raise UpdateError("Release package is too large")
            progress = DownloadProgress(expected_size)
            progress.report(0)
            while chunk := response.read(64 * 1024):
                total += len(chunk)
                if total > MAX_PACKAGE or (expected_size and total > expected_size):
                    raise UpdateError("Downloaded package exceeds the allowed size")
                digest.update(chunk)
                file.write(chunk)
                progress.report(total)
    except OSError as error:
        raise network_error("Could not download update", error) from error
    if not total or (expected_size and total != expected_size) or digest.hexdigest() != expected_digest:
        raise UpdateError("Downloaded package size or SHA-256 digest does not match GitHub")
    progress.report(total, force=True)
    download_finished()
    return path


def install_command(family, path):
    if family == "debian":
        return ["apt-get", "install", "-y", str(path)]
    if family == "arch":
        return ["pacman", "-U", "--noconfirm", str(path)]
    if family == "fedora":
        return ["dnf", "install", "-y", str(path)]
    raise UpdateError(f"Unsupported distribution family: {family}")


@contextmanager
def update_lock():
    cache = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "hymnro"
    private_directory(cache)
    fd = os.open(cache / "update.lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        os.fchmod(fd, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise UpdateError("Another launcher update is already in progress") from error
        yield
    finally:
        os.close(fd)


def install_update(expected_version):
    if not native_installation():
        raise UpdateError("Automatic installation is only available for the installed native package")
    if platform.machine() != "x86_64":
        raise UpdateError("Updates are available only for x86-64")
    if not shutil.which("pkexec"):
        raise UpdateError("pkexec is required to authorize the package update")
    with update_lock():
        distro = detect_distro()
        if available_version(latest_version()) != expected_version:
            raise UpdateError("The latest release changed; check for updates again")
        asset = package_asset(expected_version, distro.family)
        with tempfile.TemporaryDirectory(prefix="hymnro-update-") as directory:
            print(f"Downloading and verifying version {expected_version}...", flush=True)
            package = download_package(asset, Path(directory))
            print("Requesting administrator authorization...", flush=True)
            log = Path(os.environ.get("HYMNRO_STATE") or Path.home() / ".local/share/hymnro") / "logs/update.log"
            with open_private_log(log) as stream:
                result = subprocess.run(["pkexec", *install_command(distro.family, package)],
                                        stdout=stream, stderr=subprocess.STDOUT)
            if result.returncode:
                raise UpdateError(f"Package installation failed or authorization was cancelled "
                                  f"(exit {result.returncode}); see {log}")


def main(argv=None):
    parser = argparse.ArgumentParser(prog="hymnro-update")
    parser.add_argument("action", choices=("check", "install"))
    parser.add_argument("version", nargs="?")
    args = parser.parse_args(argv)
    try:
        if args.action == "check":
            print(json.dumps({"version": available_version(latest_version())}))
        else:
            if not args.version:
                raise UpdateError("No update version was specified")
            version_tuple(args.version)
            install_update(args.version)
    except (UpdateError, UnsupportedDistro, OSError) as error:
        print(f"Update error: {error}", file=sys.stderr, flush=True)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
