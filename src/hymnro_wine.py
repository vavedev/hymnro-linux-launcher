"""Prepare Wine tool commands using the launcher's configured Proton prefix."""

import os
import re
import shutil
import subprocess
from pathlib import Path


_GRAPHICS_VARIABLES = (
    "__NV_PRIME_RENDER_OFFLOAD", "__NV_PRIME_RENDER_OFFLOAD_PROVIDER",
    "__GLX_VENDOR_LIBRARY_NAME", "__VK_LAYER_NV_optimus", "DXVK_FILTER_DEVICE_NAME",
    "VK_ICD_FILENAMES", "VK_DRIVER_FILES",
)


def _output(command, env):
    try:
        return subprocess.run(
            command, env=env, text=True, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, check=True, timeout=5,
        ).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def strip_bundled_libs(parent_env):
    """Copy of the environment without the AppImage's bundled libraries, which break host tools."""
    env = dict(parent_env)
    appdir = env.get("APPDIR")
    library_paths = [
        path for path in env.get("LD_LIBRARY_PATH", "").split(":")
        if path and "/usr/lib/hymnro/_internal" not in path
        and not (appdir and path.startswith(appdir + "/"))
    ]
    if library_paths:
        env["LD_LIBRARY_PATH"] = ":".join(library_paths)
    else:
        env.pop("LD_LIBRARY_PATH", None)
    return env


def display_dpi(env):
    """HYMNRO_DPI as given, else a guess from the primary output's width (XWayland reports native pixels)."""
    configured = env.get("HYMNRO_DPI", "")
    if configured:
        return configured
    match = re.search(r"(\d+)x\d+[^\n]*\*", _output(["xrandr"], env))
    width = int(match.group(1)) if match else 0
    return "192" if width >= 3200 else "144" if width >= 2560 else "96"


def cursor_settings(env, dpi):
    """Cursor theme and size for XWayland, which draws Wine's pointer from XCURSOR_*; scaled like the DPI."""
    theme = env.get("XCURSOR_THEME") or _output(
        ["gsettings", "get", "org.gnome.desktop.interface", "cursor-theme"], env
    ).strip("'") or "default"
    size = env.get("XCURSOR_SIZE") or _output(
        ["gsettings", "get", "org.gnome.desktop.interface", "cursor-size"], env
    )
    size = int(size) if size.isascii() and size.isdigit() else 24
    dpi = int(dpi) if str(dpi).isascii() and str(dpi).isdigit() else 96
    return theme, size * dpi // 96


def prepare_wine_command(config, args, parent_env):
    """Return argv, working directory and environment for a Wine tool."""
    for key in ("HYMNRO_GAME", "HYMNRO_LAUNCHER_RUNNER", "HYMNRO_LAUNCHER_PFX"):
        if not config.get(key):
            raise ValueError(f"{key} is not configured; install or repair HymnRO runners")
    if not args:
        raise ValueError("No Wine command was specified")
    game = Path(config["HYMNRO_GAME"])
    if not game.is_dir():
        raise ValueError(f"Game directory not found: {game}")
    for name in ("HymnRO.exe", "HymnRO Patcher.exe"):
        if not (game / name).is_file():
            raise ValueError(f"Game file not found: {game / name}")

    env = strip_bundled_libs(parent_env)
    for name in _GRAPHICS_VARIABLES:
        env.pop(name, None)

    theme, cursor_size = cursor_settings(env, display_dpi(env))
    overrides = env.get("HYMNRO_DLL_OVERRIDES", "")
    env.update({
        "XCURSOR_THEME": theme,
        "XCURSOR_SIZE": str(cursor_size),
        "PROTON_USE_XALIA": "0",
        "WINEPREFIX": config["HYMNRO_LAUNCHER_PFX"],
        "STEAM_COMPAT_DATA_PATH": config["HYMNRO_LAUNCHER_PFX"],
        "STEAM_COMPAT_CLIENT_INSTALL_PATH": str(Path.home() / ".local/share/Steam"),
        "PROTONPATH": config["HYMNRO_LAUNCHER_RUNNER"],
        "GAMEID": "umu-0",
        "PROTON_VERB": "run",
        "WINEDLLOVERRIDES": "winemenubuilder.exe=d" + ("," + overrides if overrides else ""),
        "WINEDEBUG": env.get("HYMNRO_WINEDEBUG") or "-all",
        "WEBVIEW2_BROWSER_EXECUTABLE_FOLDER": (
            env.get("HYMNRO_WV2_TEST_FOLDER") or config.get("HYMNRO_WV2_FOLDER", "")
        ),
        "WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS": "",
    })
    umu = config.get("HYMNRO_UMU") or "umu-run"
    if not shutil.which(umu, path=env.get("PATH")):
        raise FileNotFoundError(f"umu-run not found: {umu}")
    return [umu, *args], game, env
