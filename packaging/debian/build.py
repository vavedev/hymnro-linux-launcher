#!/usr/bin/env python3
"""Build a native Debian package without bundling Python or Qt."""

from pathlib import Path
import shutil
import subprocess
import sys
import tempfile


sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from common import PACKAGE, ROOT, VERSION, stage_payload

OUTPUT = ROOT / "dist" / f"{PACKAGE}_{VERSION}_amd64.deb"


def build():
    if not shutil.which("dpkg-deb"):
        raise RuntimeError("dpkg-deb is required; install the dpkg package")

    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="hymnro-deb-") as temporary:
        stage = Path(temporary) / "package"
        stage_payload(stage)
        control = stage / "DEBIAN"
        control.mkdir(mode=0o755)
        control.chmod(0o755)

        (control / "control").write_text(
            f"Package: {PACKAGE}\n"
            f"Version: {VERSION}\n"
            "Section: games\n"
            "Priority: optional\n"
            "Architecture: amd64\n"
            "Maintainer: HymnRO Linux Launcher contributors <noreply@github.com>\n"
            "Depends: python3 (>= 3.12), python3-pyqt6 (>= 6.6)\n"
            "Homepage: https://github.com/vavedev/hymnro-linux-launcher\n"
            "Description: Linux launcher for HymnRO\n"
            " Installs and manages the compatibility environment and launches the\n"
            " official HymnRO patcher. Game files are not included.\n"
        )
        (control / "control").chmod(0o644)
        # Stage the archive next to its destination so replacement is atomic.
        with tempfile.TemporaryDirectory(prefix=f".{PACKAGE}-", dir=OUTPUT.parent) as output_dir:
            archive = Path(output_dir) / OUTPUT.name
            subprocess.run(["dpkg-deb", "--root-owner-group", "--build", str(stage), str(archive)], check=True)
            archive.replace(OUTPUT)
    print(f"Built {OUTPUT}")


if __name__ == "__main__":
    try:
        build()
    except (OSError, RuntimeError, subprocess.CalledProcessError) as error:
        sys.exit(f"Debian package build failed: {error}")
