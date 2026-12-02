"""Configuration plus Wine/umu process control shared by every launcher mode.

Every Wine process is an umu-run call: GAMEID=umu-0 keeps Steam emulation (and steam.exe) out of the
process tree Gepard inspects, and WINEPREFIX = STEAM_COMPAT_DATA_PATH makes that folder the prefix.
Nothing is injected into either process: no gamemode, no mangohud, no overlay, no LD_PRELOAD.
"""

import glob
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

from hymnro_distro import host_lib32_dir
from hymnro_setup import find_umu, real_prefix
from hymnro_wine import cursor_settings, display_dpi, strip_bundled_libs

COMPAT_LAYERS = r"HKCU\Software\Microsoft\Windows NT\CurrentVersion\AppCompatFlags\Layers"
DPI_KEYS = (
    r"HKLM\System\CurrentControlSet\Hardware Profiles\Current\Software\Fonts",
    r"HKCU\Control Panel\Desktop",
    r"HKCU\Software\Wine\Fonts",
)
GRAPHICS_VARIABLES = (
    "__NV_PRIME_RENDER_OFFLOAD", "__NV_PRIME_RENDER_OFFLOAD_PROVIDER", "__GLX_VENDOR_LIBRARY_NAME",
    "__VK_LAYER_NV_optimus", "DXVK_FILTER_DEVICE_NAME", "VK_ICD_FILENAMES", "VK_DRIVER_FILES",
)
GAME_FILES = ("HymnRO.exe", "HymnRO Patcher.exe")
GEPARD_CLIENT_RUNNER = "GE-Proton10-22"


class ConfigError(Exception):
    pass


def parse_config(text):
    """Read the KEY=value lines of the shell-style config without executing it."""
    values = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:].strip()
        key, separator, value = line.partition("=")
        if not separator or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key):
            continue
        try:
            parts = shlex.split(value)
        except ValueError as error:
            raise ConfigError(f"cannot read the config (quoting error in {key}): {error}") from None
        values[key] = os.path.expandvars(parts[0]) if parts else ""
    return values


def parse_integrated_gpu(summary):
    """Name of the first integrated GPU in `vulkaninfo --summary` output, or None."""
    name = ""
    integrated = False
    seen_gpu = False
    for line in summary.splitlines():
        if re.match(r"^GPU\s*[0-9]+:", line):
            if seen_gpu and integrated and name:
                return name
            seen_gpu, integrated, name = True, False, ""
        elif re.search(r"deviceType\s*=\s*PHYSICAL_DEVICE_TYPE_INTEGRATED_GPU", line):
            integrated = True
        elif re.search(r"deviceName\s*=", line):
            name = re.sub(r'^\s*deviceName\s*=\s*', "", line).strip().strip('"')
    return name if integrated and name else None


def log_pixels(user_reg):
    """The Wine LogPixels value in a prefix's user.reg (Wine's default is 96)."""
    try:
        lines = Path(user_reg).read_text(errors="replace").splitlines()
    except OSError:
        return 96
    in_fonts = False
    for line in lines:
        if line.startswith("["):
            in_fonts = line.startswith("[Software\\\\Wine\\\\Fonts]")
        elif in_fonts and line.startswith('"LogPixels"='):
            match = re.search(r"dword:([0-9a-fA-F]+)", line)
            if match:
                return int(match.group(1), 16)
    return 96


def compat_flags(registry):
    """(found, type, flags) for HymnRO.exe in `reg query ...\\Layers` output."""
    for line in registry.splitlines():
        match = re.match(r"\s*hymnro\.exe\s+(\S+)\s*(.*?)\s*$", line, re.I)
        if match:
            return True, match.group(1), match.group(2)
    return False, "", ""


class Session:
    def __init__(self, config, environ=None, *, proc=Path("/proc")):
        base = strip_bundled_libs(os.environ if environ is None else environ)
        self.config = dict(config)
        self.env = {**base, **self.config}
        self.proc = Path(proc)
        for key in ("HYMNRO_GAME", "HYMNRO_CLIENT_RUNNER", "HYMNRO_LAUNCHER_RUNNER",
                    "HYMNRO_CLIENT_PFX", "HYMNRO_LAUNCHER_PFX"):
            if not self.env.get(key):
                raise ConfigError(f"config has no {key}")
        self.game = Path(self.env["HYMNRO_GAME"])
        self.client_runner = self.env["HYMNRO_CLIENT_RUNNER"]
        self.launcher_runner = self.env["HYMNRO_LAUNCHER_RUNNER"]
        self.client_pfx = self.env["HYMNRO_CLIENT_PFX"]
        self.launcher_pfx = self.env["HYMNRO_LAUNCHER_PFX"]
        self.wv2_folder = self.env.get("HYMNRO_WV2_FOLDER", "")
        self.wv2_override = self.env.get("HYMNRO_WV2_TEST_FOLDER", "")
        self.relay = self.env.get("HYMNRO_RELAY", "1") != "0"
        self.state = Path(self.env.get("HYMNRO_STATE") or Path.home() / ".local/share/hymnro")
        self.logs = self.state / "logs"
        self.umu = None
        self.gpu_env = {}
        self.gpu_description = ""
        self.gpu_active = False
        self.devtools_args = ""
        self.jobs = []
        self._cursor = None

    # ---------------------------------------------------------------- output
    def say(self, message=""):
        print(message, flush=True)

    def complain(self, message):
        print(message, file=sys.stderr, flush=True)

    # ---------------------------------------------------------------- tools
    def find_umu(self):
        self.umu = find_umu(self.env.get("HYMNRO_UMU", ""))
        if not self.umu:
            raise ConfigError("umu-run not found: install umu-launcher or set HYMNRO_UMU=<path>")
        return self.umu

    def host_run(self, argv, timeout=30):
        """Output of a host tool, or None when it is missing or fails."""
        try:
            done = subprocess.run(argv, env=self.env, text=True, stdout=subprocess.PIPE,
                                  stderr=subprocess.DEVNULL, timeout=timeout)
        except (OSError, subprocess.SubprocessError):
            return None
        return done.stdout if done.returncode == 0 else None

    def vulkan_summary(self):
        env = {k: v for k, v in self.env.items() if k not in GRAPHICS_VARIABLES}
        try:
            done = subprocess.run(["vulkaninfo", "--summary"], env=env, text=True,
                                  stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=60)
        except (OSError, subprocess.SubprocessError):
            return None
        return done.stdout if done.returncode == 0 else None

    # ---------------------------------------------------------------- graphics
    def select_graphics(self, nvidia, *, report_nvidia=False):
        """Choose the GPU the client will use; False when --nvidia cannot work on this host."""
        if nvidia:
            if not self.configure_nvidia():
                return False
            model = self.env.get("HYMNRO_NVIDIA_DEVICE") or self.gpu_env.get("DXVK_FILTER_DEVICE_NAME", "")
            model = model.removeprefix("NVIDIA ")
            self.gpu_description = f"{model} (NVIDIA PRIME)" if model else "NVIDIA GPU (PRIME offload)"
        else:
            name = self.env.get("HYMNRO_INTEGRATED_GPU_DEVICE")
            if not name and shutil.which("vulkaninfo", path=self.env.get("PATH")):
                name = parse_integrated_gpu(self.vulkan_summary() or "")
            if name:
                self.gpu_env = {"DXVK_FILTER_DEVICE_NAME": name}
                self.gpu_description = f"{re.sub(r' [(]RADV.*$', '', name)} (integrated)"
            else:
                self.gpu_description = "DXVK automatic selection (no integrated GPU detected)"
        self.say(f"graphics target: {self.gpu_description}")
        if report_nvidia and shutil.which("nvidia-smi"):
            first = (self.host_run(["nvidia-smi", "--query-gpu=name", "--format=csv,noheader"]) or "").strip()
            if first:
                self.say(f"graphics nvidia: {first.splitlines()[0]}")
        return True

    def configure_nvidia(self):
        lib32 = host_lib32_dir()
        if not lib32 or not glob.glob(f"{lib32}/libGLX_nvidia.so*"):
            version = (self.host_run(["nvidia-smi", "--query-gpu=driver_version",
                                      "--format=csv,noheader"]) or "").strip().splitlines()
            branch = version[0].split(".")[0] if version else ""
            self.complain("--nvidia needs 32-bit NVIDIA driver libraries, missing: libGLX_nvidia.so")
            self.complain(
                "install your distribution's matching 32-bit NVIDIA driver package"
                + (f" (driver branch {branch}; e.g. libnvidia-gl-{branch}:i386 on Debian/Ubuntu, "
                   "lib32-nvidia-utils on Arch)" if branch.isdigit() else ""))
            self.complain("Host nvidia-smi/vulkaninfo results do not confirm 32-bit driver support.")
            return False
        env = {"__NV_PRIME_RENDER_OFFLOAD": "1", "__GLX_VENDOR_LIBRARY_NAME": "nvidia",
               "__VK_LAYER_NV_optimus": "NVIDIA_only", "PROTON_USE_XALIA": "0"}
        provider = self.env.get("HYMNRO_NVIDIA_PROVIDER", "")
        if not provider and shutil.which("xrandr"):
            match = re.search(r"name:(NVIDIA\S*)", self.host_run(["xrandr", "--listproviders"]) or "")
            provider = match.group(1) if match else ""
        if provider:
            env["__NV_PRIME_RENDER_OFFLOAD_PROVIDER"] = provider
            self.say(f"NVIDIA PRIME offload provider: {provider}")
        device = self.env.get("HYMNRO_NVIDIA_DEVICE", "")
        if not device and shutil.which("nvidia-smi"):
            lines = (self.host_run(["nvidia-smi", "--query-gpu=name", "--format=csv,noheader"]) or "").strip()
            device = lines.splitlines()[0] if lines else ""
        if device:
            env["DXVK_FILTER_DEVICE_NAME"] = device
            self.say(f"DXVK device filter: {device}")
        self.gpu_env = env
        return True

    @property
    def nvidia_selected(self):
        return "__NV_PRIME_RENDER_OFFLOAD" in self.gpu_env

    def activate_graphics(self):
        self.gpu_active = True

    # ---------------------------------------------------------------- umu
    def pfx_root(self, prefix):
        return real_prefix(prefix)

    def wv2_present(self, prefix):
        relative = self.wv2_folder.replace("\\", "/").removeprefix("C:")
        host = Path(f"{self.pfx_root(prefix)}/drive_c{relative}")
        return (host / "msedgewebview2.exe").is_file() and (host / "EBWebView/x86/EmbeddedBrowserWebView.dll").is_file()

    def umu_env(self, runner, prefix, verb, extra=None):
        env = {k: v for k, v in self.env.items() if k not in GRAPHICS_VARIABLES}
        if self.gpu_active:
            env.update(self.gpu_env)
        if self._cursor is None:
            self._cursor = cursor_settings(self.env, display_dpi(self.env))
        overrides = self.env.get("HYMNRO_DLL_OVERRIDES", "")
        env.update({
            "XCURSOR_THEME": self._cursor[0], "XCURSOR_SIZE": str(self._cursor[1]),
            "PROTON_USE_XALIA": "0", "WINEPREFIX": str(prefix), "STEAM_COMPAT_DATA_PATH": str(prefix),
            "STEAM_COMPAT_CLIENT_INSTALL_PATH": str(Path.home() / ".local/share/Steam"),
            "PROTONPATH": str(runner), "GAMEID": "umu-0", "PROTON_VERB": verb,
            "WINEDLLOVERRIDES": "winemenubuilder.exe=d" + (f",{overrides}" if overrides else ""),
            "WINEDEBUG": self.env.get("HYMNRO_WINEDEBUG") or "-all",
            "WEBVIEW2_BROWSER_EXECUTABLE_FOLDER": self.wv2_override or self.wv2_folder,
            "WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS": self.devtools_args,
        })
        env.update(extra or {})
        return env

    def umu_run(self, runner, prefix, verb, *args, timeout=300):
        """Run a Wine command through umu and return (exit status, stdout); status None on failure to run."""
        try:
            done = subprocess.run(
                [self.umu or self.find_umu(), *args], cwd=self.game,
                env=self.umu_env(runner, prefix, verb), text=True,
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=timeout)
        except (OSError, subprocess.SubprocessError):
            return None, ""
        return done.returncode, done.stdout

    def pfx_run(self, runner, prefix, log, *args, extra_env=None):
        """GUI launch: output goes to the log, and the process is remembered for teardown."""
        self.logs.mkdir(parents=True, exist_ok=True)
        with open(log, "wb") as stream:
            job = subprocess.Popen(
                [self.umu or self.find_umu(), *args], cwd=self.game,
                env=self.umu_env(runner, prefix, "waitforexitandrun", extra_env),
                stdout=stream, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)
        self.jobs.append(job)
        return job

    # ---------------------------------------------------------------- DPI
    def apply_dpi(self):
        dpi = str(display_dpi(self.env))
        if not (dpi.isascii() and dpi.isdigit() and 96 <= int(dpi) <= 480):
            self.complain(f"HYMNRO_DPI={dpi} is not 96-480; ignored")
            return
        client_dpi = self.env.get("HYMNRO_CLIENT_DPI") or dpi
        seen = None
        for prefix, runner, wanted in (
            (self.client_pfx, self.client_runner, client_dpi),
            (self.launcher_pfx, self.launcher_runner, dpi),
        ):
            root = self.pfx_root(prefix)
            if not (root / "user.reg").is_file() or root == seen:
                continue
            seen = root
            current = log_pixels(root / "user.reg")
            if str(current) == str(wanted):
                continue
            self.say(f"setting Wine DPI {wanted} in {Path(prefix).name} (was {current})")
            for key in DPI_KEYS:
                status, _ = self.umu_run(runner, prefix, "run", "reg", "add", key, "/v", "LogPixels",
                                         "/t", "REG_DWORD", "/d", str(wanted), "/f")
                if status != 0:
                    self.complain(f"  could not set the DPI in {Path(prefix).name}")

    def ensure_client_dpi_compat(self, registry=None):
        """Mark HymnRO.exe DPI-unaware so Wine scales the client like the setup; False on any problem."""
        if registry is None:
            status, registry = self.umu_run(self.client_runner, self.client_pfx, "run",
                                            "reg", "query", COMPAT_LAYERS)
            if status != 0:
                self.complain("Could not read the client compatibility settings.")
                return False
        found, kind, flags = compat_flags(registry)
        if found and kind != "REG_SZ":
            self.complain("The HymnRO.exe compatibility setting is not a string.")
            return False
        if "DPIUNAWARE" in flags.split():
            return True
        status, _ = self.umu_run(self.client_runner, self.client_pfx, "run", "reg", "add", COMPAT_LAYERS,
                                 "/v", "HymnRO.exe", "/t", "REG_SZ", "/d",
                                 f"{flags} DPIUNAWARE".strip(), "/f")
        if status != 0:
            self.complain("Could not enable DPI scaling for the HymnRO client.")
            return False
        return True

    # ---------------------------------------------------------------- processes
    def _alive(self, pid):
        try:
            return (self.proc / str(pid) / "stat").read_text().rpartition(")")[2].split()[0] != "Z"
        except (OSError, IndexError):
            return False

    def prefix_pids(self, prefix):
        """Processes whose environment names this prefix: wine, the host wrappers and WebView2 alike."""
        root = self.pfx_root(prefix)
        markers = {f"{name}={path}".encode()
                   for name in ("WINEPREFIX", "STEAM_COMPAT_DATA_PATH") for path in (root, prefix)}
        mine = {os.getpid(), os.getppid()}
        pids = []
        for entry in self.proc.iterdir():
            if not entry.name.isdecimal() or int(entry.name) in mine:
                continue
            try:
                if markers.intersection((entry / "environ").read_bytes().split(b"\0")):
                    pids.append(int(entry.name))
            except OSError:
                continue
        return pids

    def descendants(self, pid):
        children = {}
        for entry in self.proc.iterdir():
            if not entry.name.isdecimal():
                continue
            try:
                parent = int((entry / "stat").read_text().rpartition(")")[2].split()[1])
            except (OSError, IndexError, ValueError):
                continue
            children.setdefault(parent, []).append(int(entry.name))
        found = []
        stack = [pid]
        while stack:
            for child in children.get(stack.pop(), []):
                found.append(child)
                stack.append(child)
        return found

    def _signal(self, pids, number):
        for pid in pids:
            try:
                os.kill(pid, number)
            except OSError:
                pass

    def _wait_gone(self, pids, seconds):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline and any(self._alive(pid) for pid in pids):
            time.sleep(0.25)
        return [pid for pid in pids if self._alive(pid)]

    def kill_prefix(self, runner, prefix):
        """Tear down the Wine session that owns this prefix and every host process launched into it."""
        pids = self.prefix_pids(prefix)
        job_pids = [job.pid for job in self.jobs if job.poll() is None]
        for pid in job_pids:
            pids += self.descendants(pid) + [pid]
        pids = sorted(set(pids), reverse=True)
        self._signal(pids, signal.SIGTERM)
        wineserver = Path(runner) / "files/bin/wineserver"
        if wineserver.is_file():
            try:
                subprocess.run([str(wineserver), "-k"], env=self.umu_env(runner, prefix, "run"),
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=15)
            except (OSError, subprocess.SubprocessError):
                pass
        self._signal(self._wait_gone(pids, 8), signal.SIGKILL)
        for job in self.jobs:
            try:
                job.wait(timeout=3)
            except subprocess.TimeoutExpired:
                pass
        self.jobs = [job for job in self.jobs if job.poll() is None]
