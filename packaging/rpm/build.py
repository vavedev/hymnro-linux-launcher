#!/usr/bin/env python3
"""Build a Fedora-compatible RPM using rpmbuild."""

from pathlib import Path
import shutil
import subprocess
import sys
import tempfile


sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from common import PACKAGE, ROOT, VERSION, stage_payload

OUTPUT = ROOT / "dist" / f"{PACKAGE}-{VERSION}-1.x86_64.rpm"


def build():
    if not shutil.which("rpmbuild"):
        raise RuntimeError("rpmbuild is required; install the rpm-build package")
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="hymnro-rpm-") as temporary:
        top = Path(temporary)
        for directory in ("SOURCES", "RPMS", "BUILD", "BUILDROOT", "SPECS", "SRPMS"):
            (top / directory).mkdir()
        stage_payload(top / "SOURCES/payload")
        subprocess.run([
            "rpmbuild", "-bb", "--nodeps", "--target", "x86_64",
            "--define", f"_topdir {top}",
            "--define", f"hymnro_version {VERSION}",
            "--define", "_rpmformat 4",
            "--define", "_binary_payload w9.gzdio",
            str(ROOT / "packaging/rpm/hymnro.spec"),
        ], check=True)
        package = top / "RPMS/x86_64" / OUTPUT.name
        with tempfile.TemporaryDirectory(prefix=f".{PACKAGE}-", dir=OUTPUT.parent) as output_dir:
            archive = Path(output_dir) / OUTPUT.name
            shutil.copyfile(package, archive)
            archive.chmod(0o644)
            archive.replace(OUTPUT)
    print(f"Built {OUTPUT}")


if __name__ == "__main__":
    try:
        build()
    except (OSError, RuntimeError, subprocess.CalledProcessError) as error:
        sys.exit(f"RPM build failed: {error}")
