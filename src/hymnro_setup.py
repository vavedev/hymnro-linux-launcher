"""HymnRO setup: host packages, Proton builds, prefixes, WebView2 and configuration.

Prints the same "== N/6" headings and ok/FAIL/.. lines the launcher's progress display reads.
"""

import argparse
import hashlib
import os
import re
import shlex
import shutil
import subprocess
import sys
import tarfile
import urllib.request
from datetime import datetime
from pathlib import Path

import hymnro_distro as distro_mod
from hymnro_install import RUNNERS as PINNED_RUNNERS, newest_webview2
from hymnro_priv import Privileged, Step, open_private_log, private_directory
from hymnro_progress import DownloadProgress, download_finished
from hymnro_wine import strip_bundled_libs

DEFAULT_CLIENT_RUNNER = "GE-Proton10-22"          # Gepard rejects wine 11
DEFAULT_LAUNCHER_RUNNER = "dwproton-11.0-16-x86_64"  # the patcher page has only been seen on wine 11
WV2_EVERGREEN = "https://go.microsoft.com/fwlink/p/?linkid=2124701"
WV2_REL = "drive_c/Program Files (x86)/Microsoft/EdgeWebView/Application"
CORE_FONTS = (
    "andalemo.ttf", "arial.ttf", "arialbd.ttf", "ariblk.ttf", "comic.ttf", "cour.ttf",
    "georgia.ttf", "impact.ttf", "times.ttf", "trebuc.ttf", "verdana.ttf", "webdings.ttf",
)
LAYERS = r"HKCU\Software\Microsoft\Windows NT\CurrentVersion\AppCompatFlags\Layers"
WV2_KEYS = (
    r"HKLM\Software\WOW6432Node\Microsoft\EdgeUpdate",
    r"HKLM\Software\Microsoft\EdgeUpdate",
    r"HKLM\Software\Classes\WOW6432Node\CLSID\{daa52b27-8897-50af-ada5-c6c71bb64e17}",
    r"HKLM\Software\Classes\CLSID\{daa52b27-8897-50af-ada5-c6c71bb64e17}",
)
SKIP_DIRS = {".cache", ".git", "node_modules", "proc"}


class SetupError(Exception):
    pass


def say(text):
    print(f"\n== {text}", flush=True)


def ok(text):
    print(f"  ok    {text}", flush=True)


def bad(text):
    print(f"  FAIL  {text}", flush=True)


def note(text):
    print(f"  ..    {text}", flush=True)


def ask(prompt, default="", stdin=sys.stdin):
    shown = default.replace(str(Path.home()), "~", 1) if default else ""
    hint = f" [{shown}]" if shown else ""
    print(f"  {prompt}{hint}: ", end="", file=sys.stderr, flush=True)
    line = stdin.readline()
    if not line:
        raise EOFError("input closed")
    reply = line.rstrip("\n") or default

    return reply


def looks_installed(path):
    path = Path(path)
    return (path / "HymnRO.exe").is_file() and (path / "HymnRO Patcher.exe").is_file()


def find_game_near(here):
    here = Path(here)
    if looks_installed(here):
        return here
    skipped = {"prefixes", "runtimes", "downloads", "logs"}
    try:
        children = sorted(p for p in here.iterdir() if p.is_dir())
    except OSError:
        return None
    for child in children:
        if child.name.startswith(".") or child.name.lower() in skipped:
            continue
        if looks_installed(child):
            return child
    return None


def runner_spec(name):
    """(url, sha512 or None) for a Proton build name, or None when we do not know where it lives."""
    if name in PINNED_RUNNERS:
        return PINNED_RUNNERS[name]
    match = re.fullmatch(r"(dwproton-[0-9][^/]*?)-x86_64", name)
    if match:
        base = "https://github.com/dawn-winery/dwproton-mirror/releases/download"
        return f"{base}/{match.group(1)}/{name}.tar.xz", None
    if re.fullmatch(r"GE-Proton[0-9][^/]*", name):
        base = "https://github.com/GloriousEggroll/proton-ge-custom/releases/download"
        return f"{base}/{name}/{name}.tar.gz", None
    return None


def wine_major(runner_dir):
    for relative in ("files/bin/wine", "files/wine/bin/wine", "files/lib/wine/wine"):
        wine = Path(runner_dir) / relative
        if wine.is_file() and os.access(wine, os.X_OK):
            try:
                out = subprocess.run([str(wine), "--version"], capture_output=True, text=True, timeout=30).stdout
            except (OSError, subprocess.SubprocessError):
                return None
            match = re.match(r"wine-(\d+)", out.strip())
            return int(match.group(1)) if match else None
    return None


def wine_path(host_path):
    return "Z:" + str(host_path).replace("/", "\\")


def real_prefix(prefix):
    prefix = Path(prefix)
    if (prefix / "drive_c").is_dir() and (prefix / "system.reg").is_file():
        return prefix
    if (prefix / "pfx" / "drive_c").is_dir():
        return prefix / "pfx"
    return prefix


def count_win7_pins(registry_text):
    return sum(1 for line in registry_text.splitlines() if "WIN7SP1" in line)


def render_config(*, game, state, runners, pfx, client, launcher, wv2_win, relay, umu, now):
    values = (
        ("HYMNRO_GAME", game), ("HYMNRO_STATE", state),
        ("HYMNRO_CLIENT_RUNNER", runners / client), ("HYMNRO_LAUNCHER_RUNNER", runners / launcher),
        ("HYMNRO_CLIENT_PFX", pfx / "client"), ("HYMNRO_LAUNCHER_PFX", pfx / "launcher"),
        ("HYMNRO_WV2_FOLDER", wv2_win), ("HYMNRO_RELAY", relay), ("HYMNRO_UMU", umu),
    )
    lines = [
        f"# written by hymnro-linux-launcher on {now}",
        f"# patcher {launcher}, client {client}, HYMNRO_RELAY={relay} (0 = one prefix, no token relay)",
    ]
    lines += [f"{key}={shlex.quote(str(value))}" for key, value in values]
    return "\n".join(lines) + "\n"


def nvidia_driver_branch(run=subprocess.run):
    try:
        out = run(["nvidia-smi", "--query-gpu=driver_version", "--format=csv,noheader"],
                  capture_output=True, text=True, timeout=20).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    first = out.strip().splitlines()[0] if out.strip() else ""
    branch = first.split(".")[0]
    return branch if branch.isdigit() else None


def package_steps(distro, plan, is_installed, *, i386_enabled=True, nvidia_branch=None):
    """Root steps needed to bring the host to the plan, and the packages still missing for the user."""
    steps = []
    missing_base = distro_mod.missing_packages(distro, plan["base"], is_installed)
    optional = []
    for key in ("lib32", "gpu32", "probes"):
        optional += distro_mod.missing_packages(distro, plan.get(key, []), is_installed)
    if distro.family == "debian" and nvidia_branch:
        package = f"libnvidia-gl-{nvidia_branch}:i386"
        if not is_installed(package):
            optional.append(package)
    refresh = distro_mod.refresh_command(distro)
    needs_arch = distro.family == "debian" and not i386_enabled
    if needs_arch:
        steps.append(Step(["dpkg", "--add-architecture", "i386"], True, "i386 multiarch"))
    if refresh and (missing_base or optional or needs_arch):
        steps.append(Step(refresh, True, "package index"))
    if missing_base:
        steps.append(Step(distro_mod.install_command(distro, missing_base), True, " ".join(missing_base)))
    for package in optional:
        steps.append(Step(distro_mod.install_command(distro, [package]), False, package))
    return steps, missing_base, optional


def find_umu(configured, which=shutil.which, home=Path.home()):
    candidates = [configured] if configured else []
    candidates += ["umu-run", str(home / ".local/bin/umu-run"), "/usr/local/bin/umu-run"]
    for candidate in candidates:
        found = which(candidate)
        if found:
            return found
        if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
            return candidate
    return None


def find_webview2(home, max_depth=13):
    """Newest usable runtime tree under home: msedgewebview2.exe plus the x86 EBWebView the patcher needs."""
    best = None
    home = Path(home)
    base_depth = len(home.parts)
    for root, dirs, _files in os.walk(home):
        depth = len(Path(root).parts) - base_depth
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS] if depth < max_depth else []
        path = Path(root)
        if path.parent.name == "Application" and path.parent.parent.name == "EdgeWebView":
            if (path / "msedgewebview2.exe").is_file() and (path / "EBWebView/x86/EmbeddedBrowserWebView.dll").is_file():
                key = tuple(int(n) for n in re.findall(r"\d+", path.name))
                if best is None or key > best[0]:
                    best = (key, path)
            dirs[:] = []
    return best[1] if best else None


def download(url, target, *, opener=urllib.request.urlopen):
    part = Path(str(target) + ".part")
    try:
        with opener(url, timeout=60) as response, part.open("wb") as file:
            length = response.headers.get("Content-Length", "")
            total = int(length) if length.isascii() and length.isdigit() else 0
            progress = DownloadProgress(total)
            received = 0
            progress.report(0)
            while chunk := response.read(256 * 1024):
                file.write(chunk)
                received += len(chunk)
                progress.report(received)
            if total and received != total:
                raise OSError(f"Download size mismatch: received {received} of {total} bytes")
            progress.report(received, force=True)
        part.replace(target)
        download_finished()
    except BaseException:
        part.unlink(missing_ok=True)
        raise


def sha512_of(path):
    digest = hashlib.sha512()
    with Path(path).open("rb") as file:
        for chunk in iter(lambda: file.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


class Setup:
    def __init__(self, args, env=None, stdin=sys.stdin):
        env = os.environ if env is None else env
        self.args = args
        self.stdin = stdin
        self.home = Path(env.get("HOME", str(Path.home())))
        self.state = Path(env.get("HYMNRO_STATE") or self.home / ".local/share/hymnro")
        self.runners = self.state / "runners"
        self.pfx = self.state / "pfx"
        self.logs = self.state / "logs"
        self.conf = Path(env.get("HYMNRO_CONF") or self.home / ".config/hymnro/linux.env")
        self.client_runner = args.client_runner or args.runner or DEFAULT_CLIENT_RUNNER
        self.launcher_runner = args.launcher_runner or args.runner or DEFAULT_LAUNCHER_RUNNER
        self.relay = 0 if args.single else 1
        if self.relay == 0:
            if self.launcher_runner != self.client_runner:
                note("--single: the patcher runs in the client prefix, so the launcher runner is dropped")
            self.launcher_runner = self.client_runner
        self.configured_umu = env.get("HYMNRO_UMU", "")
        self.game = None
        self.umu = None
        self.privileged = None
        self.distro = None
        self.env = dict(env)

    # ------------------------------------------------------------ process helpers
    def umu_env(self, runner, prefix, verb):
        env = dict(self.env)
        env.pop("LD_PRELOAD", None)
        env.update({
            "WINEPREFIX": str(prefix),
            "STEAM_COMPAT_DATA_PATH": str(prefix),
            "STEAM_COMPAT_CLIENT_INSTALL_PATH": str(self.home / ".local/share/Steam"),
            "PROTONPATH": str(self.runners / runner),
            "GAMEID": "umu-0",
            "PROTON_VERB": verb,
            "WINEDLLOVERRIDES": "winemenubuilder.exe=d",
            "PROTON_USE_XALIA": "0",
            "WINEDEBUG": "-all",
        })
        return env

    def umu_run(self, runner, prefix, verb, *args, capture=False, log=None):
        kwargs = {"cwd": str(self.game), "env": self.umu_env(runner, prefix, verb)}
        if capture:
            return subprocess.run([self.umu, *args], capture_output=True, text=True, **kwargs)
        if log:
            with open_private_log(log) as handle:
                return subprocess.run([self.umu, *args], stdout=handle, stderr=subprocess.STDOUT, **kwargs)
        return subprocess.run([self.umu, *args], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **kwargs)

    def wine_at(self, runner, real, *args):
        env = {**self.env, "WINEPREFIX": str(real), "WINEDLLOVERRIDES": "winemenubuilder.exe=d", "WINEDEBUG": "-all"}
        env.pop("LD_PRELOAD", None)
        return subprocess.run([str(self.runners / runner / "files/bin/wine"), *args], cwd=str(self.game),
                              env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    # ------------------------------------------------------------ steps
    def step_platform(self):
        say("1/6  platform")
        if os.geteuid() == 0:
            raise SetupError("run as your normal user (administrator rights are requested where needed)")
        try:
            self.distro = distro_mod.detect_distro()
        except distro_mod.UnsupportedDistro as error:
            raise SetupError(str(error)) from error
        ok(self.distro.name)
        if not shutil.which(self.distro.manager):
            raise SetupError(f"{self.distro.manager} not found")
        passwordless = subprocess.run(["sudo", "-n", "true"], capture_output=True).returncode == 0 \
            if shutil.which("sudo") else False
        method = distro_mod.privilege_method(sys.stdin.isatty(), passwordless)
        if method == "pkexec":
            note("system packages will request authorization through the desktop (once)")
        elif method is None:
            note("no interactive terminal, passwordless sudo, or pkexec: missing system packages must be installed by hand")
        self.privileged = Privileged(method) if method else None

    def step_packages(self):
        say("2/6  host packages")
        distro = self.distro
        if distro.family == "arch" and not distro_mod.multilib_enabled(distro):
            raise SetupError("the multilib repository is disabled: uncomment [multilib] and its Include line in "
                             "/etc/pacman.conf, run 'sudo pacman -Syu', then re-run setup")
        vendors = distro_mod.gpu_vendors()
        plan = distro_mod.package_plan(distro, vendors)
        plan["probes"] = [] if self.args.skip_probes else list(distro.probes)
        is_installed = distro_mod.installed_checker(distro)
        i386 = distro.family != "debian" or distro_mod.debian_i386_enabled()
        branch = nvidia_driver_branch() if "nvidia" in vendors and shutil.which("nvidia-smi") else None
        steps, missing_base, optional = package_steps(distro, plan, is_installed, i386_enabled=i386, nvidia_branch=branch)
        if not steps:
            ok("host packages present")
        else:
            if self.privileged is None:
                command = " ".join(distro_mod.install_command(distro, missing_base + optional))
                print(f"  run this yourself, then re-run the installer:\n    sudo {command}")
                raise SetupError("missing host packages")
            note("installing: " + " ".join(missing_base + optional))
            if not self.privileged.run_steps(steps):
                raise SetupError("package install failed")
            still = distro_mod.missing_packages(distro, missing_base, is_installed)
            if still:
                raise SetupError("could not install: " + " ".join(still))
            ok("host packages installed")
        if distro.family == "fedora" and "nvidia" in vendors and not is_installed("xorg-x11-drv-nvidia-libs.i686"):
            note("NVIDIA detected: install the 32-bit driver libraries from RPM Fusion (xorg-x11-drv-nvidia-libs.i686)")
        if Path("/dev/ntsync").exists():
            ok("/dev/ntsync present")
        else:
            note("/dev/ntsync absent (esync/fsync are used instead; optional)")
        self.check_vulkan()
        self.umu = find_umu(self.configured_umu, home=self.home)
        if not self.umu and self.privileged:
            note(f"installing umu-launcher with {distro.manager}")
            self.privileged.run_steps([Step(distro_mod.install_command(distro, [distro.umu]), False, distro.umu)])
            self.umu = find_umu(self.configured_umu, home=self.home)
        if not self.umu:
            print("  umu-launcher is required. Install it from your distribution, or\n"
                  "    git clone https://github.com/Open-Wine-Components/umu-launcher\n"
                  "    cd umu-launcher && ./setup.sh -p ~/.local\n"
                  "  then re-run setup, or point HYMNRO_UMU at an existing umu-run")
            raise SetupError("umu-run not found")
        ok(f"umu-run {self.umu}")

    def check_vulkan(self):
        if shutil.which("vulkaninfo"):
            result = subprocess.run(["vulkaninfo", "--summary"], capture_output=True)
            if result.returncode == 0:
                ok("Vulkan driver answers")
            else:
                bad("Vulkan present but no device - check GPU driver")
        else:
            note("vulkan-tools not installed: the driver itself is not tested")
        directory = distro_mod.lib32_dir(self.distro)
        icds = []
        if directory:
            base = Path(directory)
            icds = sorted(p.name for p in list(base.glob("libvulkan_*.so")) + list(base.glob("libGLX_nvidia.so.0")))
        if icds:
            ok("32-bit Vulkan ICD: " + " ".join(icds))
        else:
            bad(f"no 32-bit Vulkan ICD in {directory or self.distro.lib32_dirs[0]} - install your distribution's 32-bit Vulkan driver, then re-run")

    def step_game(self):
        say("3/6  game files")
        chosen = self.args.dir
        if chosen:
            if not looks_installed(chosen):
                raise SetupError(f"'{chosen}' must already contain HymnRO.exe and HymnRO Patcher.exe; "
                                 "install the game files manually and pass their folder with --dir")
            ok(f"using {chosen}")
        else:
            near = find_game_near(Path(sys.argv[0]).resolve().parent) or find_game_near(Path.cwd())
            if near:
                chosen = str(near)
                ok(f"detected HymnRO.exe + HymnRO Patcher.exe: {near}")
            else:
                while True:
                    try:
                        chosen = ask("Game folder (needs HymnRO.exe and 'HymnRO Patcher.exe')", "", self.stdin)
                    except EOFError:
                        raise SetupError("no game folder given") from None
                    if chosen and looks_installed(chosen):
                        break
                    if chosen:
                        bad(f"'{chosen}' has no HymnRO.exe / HymnRO Patcher.exe")
                ok(f"using {chosen}")
        self.game = Path(chosen).resolve()

    def install_runner(self, name):
        target = self.runners / name
        if (target / "proton").is_file() and os.access(target / "proton", os.X_OK):
            ok(f"{name} already installed")
            return
        spec = runner_spec(name)
        if spec is None:
            raise SetupError(f"no download known for '{name}' - use a GE-Proton*/dwproton-* build name, "
                             f"or put it in {self.runners} yourself")
        url, digest = spec
        archive = self.runners / (name + (".tar.xz" if url.endswith(".xz") else ".tar.gz"))
        if archive.is_file() and archive.stat().st_size:
            note(f"{name} archive already downloaded")
        else:
            note(f"downloading {name} ...")
            try:
                download(url, archive)
            except (OSError, ValueError) as error:
                raise SetupError(f"download failed: {url} ({error})") from error
        if digest:
            if sha512_of(archive) != digest:
                raise SetupError(f"{name} checksum mismatch; delete {archive} and re-run")
            ok(f"{name} sha512 verified")
        else:
            note(f"{name}: no pinned checksum for this build; size {archive.stat().st_size} bytes")
        note(f"extracting {name} (about 1.6 GB unpacked)")
        staging = self.runners / f".{name}.extracting"
        shutil.rmtree(staging, ignore_errors=True)
        staging.mkdir(parents=True)
        try:
            with tarfile.open(archive, "r:*") as tar:
                tar.extractall(staging, filter="data")
            extracted = staging / name
            if not (extracted / "proton").is_file():
                raise SetupError(f"{archive.name} does not contain {name}/proton")
            extracted.rename(target)
        finally:
            shutil.rmtree(staging, ignore_errors=True)
        ok(f"{name} installed")

    def step_runners(self):
        say("4/6  Proton builds")
        for directory in (self.runners, self.pfx):
            directory.mkdir(parents=True, exist_ok=True)
        private_directory(self.logs)
        for name in dict.fromkeys((self.client_runner, self.launcher_runner)):
            self.install_runner(name)
            wine = self.runners / name / "files/bin/wine"
            version = subprocess.run([str(wine), "--version"], capture_output=True, text=True).stdout.strip()
            print(f"  {name:<26} {version}", flush=True)
        cmaj = wine_major(self.runners / self.client_runner)
        lmaj = wine_major(self.runners / self.launcher_runner)
        if cmaj is None:
            raise SetupError(f"no wine version readable in {self.runners / self.client_runner} - that runner is "
                             "incomplete: remove it and re-run")
        if cmaj >= 11:
            bad(f"{self.client_runner} is wine {cmaj}: gepard.dll answers \"A debugger has been found running in your system.\" "
                "~8 s after HymnRO.exe starts")
            raise SetupError("the client build has to be wine 10 or older")
        ok(f"client  {self.client_runner} = wine {cmaj} (Gepard accepts wine 10 and older)")
        ok(f"patcher {self.launcher_runner} = wine {lmaj}")
        if lmaj is not None and lmaj <= 10:
            note("the patcher's WebView2 page has only ever been seen to paint on a wine 11 build")

    def make_prefix(self, runner, prefix):
        if (real_prefix(prefix) / "user.reg").is_file():
            version = (prefix / "version").read_text().strip() if (prefix / "version").is_file() else ""
            ok(f"prefix {prefix} exists ({version})")
            return
        note(f"creating {prefix} with {runner} (~1 min) ...")
        prefix.mkdir(parents=True, exist_ok=True)
        log = self.logs / f"pfx-{prefix.name}-{runner}.log"
        result = self.umu_run(runner, prefix, "run", "cmd", "/c", "ver", log=log)
        if result.returncode != 0 or not (real_prefix(prefix) / "user.reg").is_file():
            raise SetupError(f"prefix creation failed with {runner}; see {log}")
        ok(f"prefix {prefix}")

    def step_prefixes(self):
        say("5/6  prefixes, core fonts, WebView2, appcompat pins")
        client_pfx, launcher_pfx = self.pfx / "client", self.pfx / "launcher"
        self.make_prefix(self.client_runner, client_pfx)
        self.make_prefix(self.launcher_runner, launcher_pfx)
        self.install_corefonts(client_pfx)
        for prefix, runner in ((client_pfx, self.client_runner), (launcher_pfx, self.launcher_runner)):
            for exe in ("HymnRO Patcher.exe", "HymnRO.exe"):
                self.umu_run(runner, prefix, "run", "reg", "add", LAYERS, "/v", wine_path(self.game / exe),
                             "/t", "REG_SZ", "/d", "~ WIN7SP1", "/f")
            out = self.umu_run(runner, prefix, "run", "reg", "query", LAYERS, capture=True).stdout
            pins = count_win7_pins(out)
            if pins >= 2:
                ok(f"{prefix}: {pins} WIN7SP1 pins ({runner})")
            else:
                bad(f"{prefix}: appcompat pins missing ({pins})")
        self.wv2_dir = self.ensure_webview2(launcher_pfx)
        if self.relay == 0:
            self.fill_webview2(self.client_runner, client_pfx, self.wv2_dir)
        self.wv2_win = "C:\\Program Files (x86)\\Microsoft\\EdgeWebView\\Application\\" + self.wv2_dir.name
        ok(f"WebView2 ready: {self.wv2_win}")

    def install_corefonts(self, prefix):
        fonts = real_prefix(prefix) / "drive_c/windows/Fonts"

        def complete():
            return (fonts / "corefonts.installed").is_file() and all(
                (fonts / name).is_file() for name in CORE_FONTS
            )

        if complete():
            ok(f"{prefix} already has Microsoft core fonts")
            return
        log = self.logs / "corefonts.log"
        note(f"installing Microsoft core fonts in {prefix} with winetricks ...")
        result = self.umu_run(self.client_runner, prefix, "waitforexitandrun",
                              "winetricks", "corefonts", log=log)
        if result.returncode != 0 or not complete():
            raise SetupError(f"core fonts installation failed or is incomplete; see {log}")
        ok(f"Microsoft core fonts installed in {prefix}")

    def regmirror(self, runner, src_prefix, dst_prefix, tag):
        src = real_prefix(src_prefix)
        if not (src / "system.reg").is_file():
            note(f"  {src_prefix} is not a wine prefix - no EdgeUpdate/CLSID keys to mirror (env var route)")
            return
        got = 0
        for index, key in enumerate(WV2_KEYS, 1):
            cached = self.state / f"wv2-{tag}-{index}.reg"
            if not cached.is_file() or not cached.stat().st_size:
                cached.unlink(missing_ok=True)
                self.wine_at(runner, src, "reg", "export", key, wine_path(cached), "/y")
            if cached.is_file() and cached.stat().st_size:
                result = self.umu_run(runner, dst_prefix, "run", "regedit", wine_path(cached))
                if result.returncode == 0:
                    ok(f"  {key}")
                    got += 1
                else:
                    bad(f"  {key}: import failed")
            else:
                note(f"  {key}: not present in {src} (older prefixes may not have it)")
        if not got:
            bad(f"no EdgeUpdate/CLSID keys found in {src}")

    def ensure_webview2(self, prefix):
        destination = real_prefix(prefix) / WV2_REL
        existing = newest_webview2(destination)
        if existing:
            ok(f"{prefix} already has WebView2 {existing.name}")
            return existing
        source = Path(self.args.webview2_dir) if self.args.webview2_dir else find_webview2(self.home)
        if source and (source / "msedgewebview2.exe").is_file():
            note(f"copying WebView2 {source.name} from {source} (~1 GB) ...")
            destination.mkdir(parents=True, exist_ok=True)
            shutil.copytree(source, destination / source.name, symlinks=True, dirs_exist_ok=True)
            found = newest_webview2(destination)
            if not found:
                bad(f"copied {source.name} but it has no msedgewebview2.exe + EBWebView/x86")
                raise SetupError("the launcher page cannot load without a complete WebView2 runtime")
            ok(f"copied {source.name}")
            origin = re.sub(r"/drive_c/.*", "", str(source))
            self.regmirror(self.launcher_runner, origin, prefix, "src")
            return found
        note("no local WebView2 runtime found; trying Microsoft's Evergreen bootstrapper under wine")
        cache = self.state / "cache"
        cache.mkdir(parents=True, exist_ok=True)
        boot = cache / "MicrosoftEdgeWebView2RuntimeInstallerX64.exe"
        if not boot.is_file() or not boot.stat().st_size:
            try:
                request = urllib.request.Request(WV2_EVERGREEN, headers={"User-Agent": "Mozilla/5.0"})
                download(request, boot)
            except (OSError, ValueError) as error:
                raise SetupError(f"could not download the WebView2 bootstrapper: {error}") from error
        self.umu_run(self.launcher_runner, prefix, "waitforexitandrun", wine_path(boot), "/silent", "/install",
                     log=self.logs / "webview2-boot.log")
        found = newest_webview2(destination)
        if found:
            ok(f"installed {found.name} with the Evergreen bootstrapper")
            return found
        bad(f"the Evergreen bootstrapper left no complete version folder in {destination}")
        note("get the fixed-version x64 runtime from https://developer.microsoft.com/microsoft-edge/webview2/ , extract it,")
        note("find the folder holding msedgewebview2.exe, then re-run setup with --webview2-dir <that folder>")
        raise SetupError("WebView2 runtime missing: the launcher page cannot load without it")

    def fill_webview2(self, runner, prefix, source):
        destination = real_prefix(prefix) / WV2_REL
        if newest_webview2(destination):
            ok(f"{prefix} already has WebView2")
            return
        note(f"installing WebView2 {source.name} in {prefix} (~1 GB) ...")
        destination.mkdir(parents=True, exist_ok=True)
        shutil.copytree(source, destination / source.name, symlinks=True, dirs_exist_ok=True)
        if not newest_webview2(destination):
            raise SetupError(f"WebView2 runtime missing in {prefix}: --single cannot run the patcher there")
        ok(f"{prefix} has WebView2 {source.name}")
        self.regmirror(runner, re.sub(r"/drive_c/.*", "", str(source)), prefix, f"into-{prefix.name}")

    def step_config(self):
        say("6/6  config")
        self.conf.parent.mkdir(parents=True, exist_ok=True)
        text = render_config(
            game=self.game, state=self.state, runners=self.runners, pfx=self.pfx,
            client=self.client_runner, launcher=self.launcher_runner, wv2_win=self.wv2_win,
            relay=self.relay, umu=self.umu, now=datetime.now().astimezone().isoformat(timespec="seconds"),
        )
        temporary = self.conf.with_name(self.conf.name + ".tmp")
        temporary.write_text(text)
        temporary.replace(self.conf)
        ok(str(self.conf))
        for leftover in self.state.glob("wv2-*.reg"):
            leftover.unlink(missing_ok=True)
        print(f"\n  game      {self.game}\n  patcher   {self.launcher_runner}  prefix {self.pfx / 'launcher'}\n"
              f"  client    {self.client_runner}  prefix {self.pfx / 'client'}\n  webview2  {self.wv2_win}\n"
              f"  umu       {self.umu}\n  logs      {self.logs}", flush=True)

    def run(self):
        try:
            self.step_platform()
            self.step_packages()
            self.step_game()
            self.step_runners()
            self.step_prefixes()
            self.step_config()
        finally:
            if self.privileged:
                self.privileged.close()
        say("setup complete; the game is not started automatically")


def build_parser():
    parser = argparse.ArgumentParser(prog="hymnro-setup", description="HymnRO Linux one-shot setup")
    parser.add_argument("--dir", help="existing game folder with both HymnRO executables")
    parser.add_argument("--webview2-dir", help="fixed-version WebView2 runtime folder (holds msedgewebview2.exe)")
    parser.add_argument("--launcher-runner", help=f"Proton build for the patcher (default {DEFAULT_LAUNCHER_RUNNER})")
    parser.add_argument("--client-runner", help=f"Proton build for the client (default {DEFAULT_CLIENT_RUNNER}); wine 10 or older")
    parser.add_argument("--runner", help="one build for both stages, still two prefixes")
    parser.add_argument("--single", action="store_true", help="one prefix, no token relay")
    parser.add_argument("--skip-probes", action="store_true", help="install no diagnostic packages")
    parser.add_argument("--no-run", action="store_true", help="accepted for compatibility; setup never starts the game")
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    cleaned = strip_bundled_libs(os.environ)
    os.environ.clear()
    os.environ.update(cleaned)
    try:
        Setup(args).run()
    except (SetupError, OSError) as error:
        print(f"\nERROR: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
