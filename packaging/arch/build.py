#!/usr/bin/env python3
"""Build an Arch Linux package from the shared Python application."""

import gzip
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time


sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from common import PACKAGE, ROOT, VERSION, stage_payload

OUTPUT = ROOT / "dist" / f"{PACKAGE}-{VERSION}-1-x86_64.pkg.tar.zst"


def build():
    for tool in ("bsdtar", "zstd"):
        if not shutil.which(tool):
            raise RuntimeError(f"{tool} is required to build the Arch package")
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="hymnro-arch-") as temporary:
        stage = Path(temporary) / "package"
        stage_payload(stage)
        installed_size = sum(path.stat().st_size for path in stage.rglob("*") if path.is_file() and not path.is_symlink())
        (stage / ".PKGINFO").write_text(
            f"pkgname = {PACKAGE}\n"
            f"pkgbase = {PACKAGE}\n"
            f"pkgver = {VERSION}-1\n"
            "pkgdesc = Linux launcher for HymnRO\n"
            "url = https://github.com/vavedev/hymnro-linux-launcher\n"
            f"builddate = {int(time.time())}\n"
            "packager = HymnRO Linux Launcher contributors\n"
            f"size = {installed_size}\n"
            "arch = x86_64\n"
            "license = Apache-2.0\n"
            "depend = python>=3.12\n"
            "depend = python-pyqt6>=6.6\n"
        )
        (stage / ".PKGINFO").chmod(0o644)
        entries = [".", *(f"./{path.relative_to(stage)}" for path in sorted(stage.rglob("*")))]
        mtree = subprocess.run(
            ["bsdtar", "-cnf", "-", "--format=mtree",
             "--options=!all,use-set,type,uid,gid,mode,time,size,sha256,link",
             "--uid", "0", "--gid", "0", "--null", "--files-from", "-"],
            cwd=stage, input=b"\0".join(os.fsencode(entry) for entry in entries) + b"\0",
            stdout=subprocess.PIPE, check=True,
        ).stdout
        (stage / ".MTREE").write_bytes(gzip.compress(mtree, mtime=0))
        (stage / ".MTREE").chmod(0o644)

        def root_owned(info):
            info.uid = info.gid = 0
            info.uname = info.gname = "root"
            return info

        with tempfile.TemporaryDirectory(prefix=f".{PACKAGE}-", dir=OUTPUT.parent) as output_dir:
            archive = Path(output_dir) / "package.tar"
            compressed = Path(output_dir) / OUTPUT.name
            with tarfile.open(archive, "w") as tar:
                paths = [stage / ".PKGINFO", stage / ".MTREE", *sorted((stage / "usr").rglob("*"))]
                paths.insert(2, stage / "usr")
                for path in paths:
                    tar.add(path, arcname=str(path.relative_to(stage)), recursive=False, filter=root_owned)
            subprocess.run(["zstd", "-q", "-o", str(compressed), str(archive)], check=True)
            compressed.chmod(0o644)
            compressed.replace(OUTPUT)
    print(f"Built {OUTPUT}")


if __name__ == "__main__":
    try:
        build()
    except (OSError, RuntimeError, subprocess.CalledProcessError) as error:
        sys.exit(f"Arch package build failed: {error}")
