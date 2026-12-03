"""Installer helpers for identifying a usable WebView2 runtime."""

import hashlib
import os
import re
import shutil
import tarfile
import tempfile
import urllib.request
from pathlib import Path


_VERSION = re.compile(r"[0-9]+(?:\.[0-9]+)+\Z")

RUNNERS = {
    "GE-Proton10-22": (
        "https://github.com/GloriousEggroll/proton-ge-custom/releases/download/"
        "GE-Proton10-22/GE-Proton10-22.tar.gz",
        "819ae20da80fb8b3ff77a012c373ff4ae5a9bf9a56f68673601a664e5fbf971c"
        "df348607ecc12c5a471fcc707fa01b4d7b762b803f410450e05c93b6be7d7408",
    ),
    "dwproton-11.0-16-x86_64": (
        "https://github.com/dawn-winery/dwproton-mirror/releases/download/"
        "dwproton-11.0-16/dwproton-11.0-16-x86_64.tar.xz",
        "37fdb1c223461bc11b1db64550266c90b75759146fbee6f9e56f5282632c8f37"
        "4dba6e51f624ab8f279eb8426a2c56150ed9f4c7c4977b7741e3ebdd54601ec5",
    ),
}


def newest_webview2(application_dir: Path) -> Path | None:
    """Find the newest complete fixed-version runtime in an Application directory."""
    if not application_dir.exists():
        return None
    candidates = []
    for path in application_dir.iterdir():
        if not path.is_dir() or not _VERSION.fullmatch(path.name):
            continue
        if not (path / "msedgewebview2.exe").is_file():
            continue
        if not (path / "EBWebView/x86/EmbeddedBrowserWebView.dll").is_file():
            continue
        candidates.append(path)
    return max(candidates, key=lambda path: tuple(map(int, path.name.split("."))), default=None)


def install_pinned_runner(runners_dir: Path, name: str) -> Path:
    """Download, verify and install a pinned Proton build without replacing an existing runner."""
    try:
        url, digest = RUNNERS[name]
    except KeyError:
        raise ValueError(f"No pinned download available for runner {name!r}") from None
    runners_dir.mkdir(parents=True, exist_ok=True)
    target = runners_dir / name
    if target.exists():
        if (target / "proton").is_file() and os.access(target / "proton", os.X_OK):
            return target
        raise RuntimeError(f"Runner exists but is incomplete: {target}")
    archive = runners_dir / f"{name}{'.tar.xz' if url.endswith('.tar.xz') else '.tar.gz'}"
    if not archive.exists():
        with tempfile.NamedTemporaryFile(dir=runners_dir, prefix=f".{name}-", delete=False) as file:
            temporary = Path(file.name)
            try:
                with urllib.request.urlopen(url, timeout=60) as response:
                    shutil.copyfileobj(response, file, length=1024 * 1024)
            except BaseException:
                temporary.unlink(missing_ok=True)
                raise
        os.replace(temporary, archive)
    sha = hashlib.sha512()
    with archive.open("rb") as file:
        for chunk in iter(lambda: file.read(1024 * 1024), b""):
            sha.update(chunk)
    if sha.hexdigest() != digest:
        raise ValueError(f"Runner archive checksum mismatch: {archive}")
    with tempfile.TemporaryDirectory(prefix=f".{name}-", dir=runners_dir) as temporary:
        with tarfile.open(archive, "r:*") as tar:
            tar.extractall(temporary, filter="data")
        extracted = Path(temporary) / name
        if not (extracted / "proton").is_file() or not os.access(extracted / "proton", os.X_OK):
            raise RuntimeError(f"Archive does not contain an executable {name}/proton")
        extracted.rename(target)
    return target
