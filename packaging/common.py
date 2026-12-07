"""Shared package metadata and native installation layout."""

from pathlib import Path
import runpy
import shutil


ROOT = Path(__file__).resolve().parent.parent
PACKAGE = "hymnro-linux-launcher"
VERSION = runpy.run_path(str(ROOT / "src/hymnro_version.py"))["VERSION"]
REQUIRED_MODULES = (
    "hymnro_check.py", "hymnro_distro.py", "hymnro_install.py", "hymnro_launcher.py",
    "hymnro_play.py", "hymnro_priv.py", "hymnro_probe.py", "hymnro_profile.py", "hymnro_progress.py",
    "hymnro_relay.py", "hymnro_session.py", "hymnro_setup.py", "hymnro_update.py", "hymnro_version.py",
    "hymnro_wine.py",
)


def stage_payload(stage):
    lib = stage / "usr/lib/hymnro"
    bin_dir = stage / "usr/bin"
    apps = stage / "usr/share/applications"
    icons = stage / "usr/share/icons/hicolor/scalable/apps"
    doc = stage / f"usr/share/doc/{PACKAGE}"
    for directory in (lib, bin_dir, apps, icons, doc):
        directory.mkdir(parents=True)
    stage.chmod(0o755)
    for directory in stage.rglob("*"):
        if directory.is_dir():
            directory.chmod(0o755)
    for name in REQUIRED_MODULES:
        if not (ROOT / "src" / name).is_file():
            raise RuntimeError(f"Missing required source file: {ROOT / 'src' / name}")
    for module in sorted((ROOT / "src").glob("hymnro_*.py")):
        shutil.copyfile(module, lib / module.name)
        (lib / module.name).chmod(0o644)
    (lib / "hymnro_launcher.py").chmod(0o755)
    (bin_dir / PACKAGE).symlink_to("../lib/hymnro/hymnro_launcher.py")
    shutil.copyfile(ROOT / "packaging/io.github.vavedev.HymnRO.desktop",
                    apps / "io.github.vavedev.HymnRO.desktop")
    shutil.copyfile(ROOT / "packaging/hymnro.svg", icons / "hymnro.svg")
    shutil.copyfile(ROOT / "LICENSE", doc / "copyright")
    for file in (apps / "io.github.vavedev.HymnRO.desktop", icons / "hymnro.svg", doc / "copyright"):
        file.chmod(0o644)
