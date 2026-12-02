"""Preflight report: the lines the launcher GUI parses to tick its requirement list."""

import re
import shutil
import subprocess
from pathlib import Path

from hymnro_distro import host_lib32_dir
from hymnro_probe import pick_measurer
from hymnro_session import COMPAT_LAYERS, GAME_FILES
from hymnro_setup import count_win7_pins, wine_major


def wine_version_line(runner):
    wine = Path(runner) / "files/bin/wine"
    try:
        done = subprocess.run([str(wine), "--version"], text=True, stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return ""
    return (done.stdout.splitlines() or [""])[0]


def newest_runtime_name(application):
    versions = [p.name for p in application.iterdir() if re.fullmatch(r"[0-9]+(\.[0-9]+)+", p.name)] \
        if application.is_dir() else []
    return max(versions, key=lambda v: tuple(map(int, v.split("."))), default="")


def check(session):
    """Print the preflight report. Returns 0 when everything needed to play is present."""
    s, say = session, session.say
    fail = False
    s.client_compat_layers = ""
    seen = []
    for runner in (s.client_runner, s.launcher_runner):
        if runner in seen:  # one build for both stages: list it once
            continue
        seen.append(runner)
        if (Path(runner) / "proton").is_file():
            say(f"  runner   {Path(runner).name:<58} {wine_version_line(runner)}")
        else:
            say(f"  runner   {runner} MISSING")
            fail = True
    client_major, launcher_major = wine_major(s.client_runner), wine_major(s.launcher_runner)
    if client_major is not None and client_major >= 11:
        say(f"  client    {Path(s.client_runner).name} is wine {client_major} - Gepard rejects wine 11+: HymnRO.exe dies at ~8 s")
        say("           HYMNRO_CLIENT_RUNNER must be wine 10 or older, e.g. GE-Proton10-22")
        fail = True
    if (launcher_major is not None and launcher_major <= 10
            and Path(s.launcher_runner).resolve() != Path(s.client_runner).resolve()):
        say(f"  patcher   {Path(s.launcher_runner).name} is wine {launcher_major} - the login page has only ever been seen on")
        say("           a wine 11 build; a flat panel here is expected (reset the profile, then open the patcher to look at it)")
    for prefix in (s.client_pfx, s.launcher_pfx):
        if (s.pfx_root(prefix) / "user.reg").is_file():
            version = Path(prefix, "version")
            say(f"  prefix   {prefix:<40} version={version.read_text().strip() if version.is_file() else ''}")
        else:
            say(f"  prefix   {prefix} MISSING")
            fail = True
    # The configured Windows path is what the launcher actually reads (WEBVIEW2_BROWSER_EXECUTABLE_FOLDER);
    # "Application/SetupMetrics" is the bootstrapper's telemetry folder, not a runtime.
    root = s.pfx_root(s.launcher_pfx)
    application = root / "drive_c/Program Files (x86)/Microsoft/EdgeWebView/Application"
    newest = newest_runtime_name(application)
    relative = s.wv2_folder.replace("\\", "/").removeprefix("C:")
    host = Path(f"{root}/drive_c{relative}")
    dll = host / "EBWebView/x86/EmbeddedBrowserWebView.dll"
    if (host / "msedgewebview2.exe").is_file() and dll.is_file():
        say(f"  webview2 {host.name} (env: {s.wv2_folder})  x86 EBWebView {dll.stat().st_size} B")
        if newest and newest != host.name:
            say(f"           note: {application} also holds {newest} (newer) - re-run Install HymnRO Runners to repoint")
    elif newest:
        say(f"  webview2 env points at '{s.wv2_folder or 'nothing'}', which is not a runtime; {application} holds {newest}")
        say("           re-run Install HymnRO Runners in the launcher to repoint it")
        fail = True
    else:
        say(f"  webview2 MISSING in {s.launcher_pfx} - the launcher page will throw WebView2RuntimeNotFoundException")
        fail = True
    if not s.relay and not s.wv2_present(s.client_pfx):
        say(f"  webview2 not inside {s.client_pfx} - --single/--no-relay could not run the patcher there")
        fail = True
    # Each prefix carries its own two pins (the client's keeps Gepard off the game, the launcher's keeps
    # its page rendering), so both are queried - the same folder twice under --single.
    previous = None
    for prefix, runner in ((s.client_pfx, s.client_runner), (s.launcher_pfx, s.launcher_runner)):
        prefix_root = s.pfx_root(prefix)
        if not (prefix_root / "user.reg").is_file() or prefix_root == previous:
            continue
        previous = prefix_root
        status, registry = s.umu_run(runner, prefix, "run", "reg", "query", COMPAT_LAYERS)
        name = Path(prefix).name
        if status != 0:
            say(f"  appcompat {name}: could not query compatibility settings")
            fail = True
            continue
        if prefix == s.client_pfx:
            s.client_compat_layers = registry
        pins = count_win7_pins(registry)
        if pins >= 2:
            say(f"  appcompat {name:<16} {pins} WIN7SP1 pins, both executables (Wine bug 58921)")
        else:
            say(f"  appcompat {name:<16} has {pins} WIN7SP1 pin(s) - re-run Install HymnRO Runners (game folder {s.game})")
            fail = True
    say("  ntsync    /dev/ntsync present" if Path("/dev/ntsync").exists() else "  ntsync    absent (fine)")
    dri = Path("/dev/dri")
    if dri.exists():
        say(f"  gpu       /dev/dri present: {' '.join(sorted(p.name for p in dri.iterdir()))} ")
    else:
        say("  gpu       no /dev/dri")
        fail = True
    # DXVK is loaded inside a 32-bit process (both the client and the patcher are 32-bit), so a 32-bit
    # Vulkan ICD is as necessary as /dev/dri: without one the launch dies with 'dxvk::DxvkError' before any
    # window appears. 64-bit-only Vulkan looks fine to vulkaninfo and still fails here.
    lib32 = host_lib32_dir()
    if not lib32:
        say("  vulkan    no 32-bit library directory (Debian/Ubuntu: dpkg --add-architecture i386; Arch: enable [multilib])")
        fail = True
    else:
        icds = sorted([p.name for p in Path(lib32).glob("libvulkan_*.so")]
                      + [p.name for p in Path(lib32).glob("libGLX_nvidia.so.0")])
        if icds:
            say(f"  vulkan    32-bit ICD: {' '.join(icds)}")
        else:
            say(f"  vulkan    NO 32-bit ICD in {lib32} - DXVK throws dxvk::DxvkError; install your distribution's "
                "32-bit Vulkan driver (mesa vulkan :i386 / lib32-vulkan-* / *.i686 / *-32bit)")
            fail = True
    # A Vulkan device answering is a separate question from a 32-bit ICD being installed. vulkan-tools is a
    # probe package, so no vulkaninfo means no line; the exit status decides, the names are best effort.
    if shutil.which("vulkaninfo", path=s.env.get("PATH")):
        summary = s.vulkan_summary()
        if summary is not None:
            names = [m.group(1) for line in summary.splitlines()
                     if (m := re.search(r"deviceName[^A-Za-z0-9]*(.*)$", line))]
            say(f"  vulkan    device: {','.join(names)}")
        else:
            say("  vulkan    vulkaninfo got no device - expect dxvk::DxvkError")
            fail = True
    say(f"  probe     {pick_measurer(s.env)}")
    say(f"  game      {s.game}")
    missing = [name for name in GAME_FILES if not (s.game / name).is_file()]
    if missing:
        say(f"  game-files MISSING: {' '.join(missing)}")
        fail = True
    else:
        say("  game-files present: HymnRO.exe and HymnRO Patcher.exe")
    relay = "on" if s.relay else "off"
    if Path(s.launcher_runner).resolve() == Path(s.client_runner).resolve():
        say(f"  mode      one build: {Path(s.client_runner).name} for patcher and client (token relay: {relay})")
    else:
        say(f"  mode      split: patcher on {Path(s.launcher_runner).name}, client on {Path(s.client_runner).name} (token relay: {relay})")
    say("  => fix the items above" if fail else "  => looks complete")
    return 1 if fail else 0
