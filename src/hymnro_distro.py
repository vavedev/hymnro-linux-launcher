"""Distribution detection and the host packages HymnRO needs on each supported family."""

import os
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

PCI_VENDORS = {"0x1002": "amd", "0x8086": "intel", "0x10de": "nvidia"}


class UnsupportedDistro(Exception):
    pass


@dataclass(frozen=True)
class Distro:
    family: str
    name: str
    manager: str
    lib32_dirs: tuple
    base: tuple
    lib32: tuple
    gpu32: dict = field(default_factory=dict)
    probes: tuple = ()
    umu: str = "umu-launcher"
    prepare_note: str = ""


DISTROS = {
    "debian": Distro(
        family="debian",
        name="Debian/Ubuntu",
        manager="apt-get",
        lib32_dirs=("/usr/lib/i386-linux-gnu",),
        base=("curl", "ca-certificates", "tar", "xz-utils", "unzip", "zstd",
              "libvulkan1", "mesa-vulkan-drivers"),
        lib32=("libc6:i386", "libasound2t64:i386", "libgnutls30t64:i386", "libgpg-error0:i386",
               "libgcrypt20:i386", "libvulkan1:i386", "libx11-6:i386", "libgl1:i386",
               "libncurses6:i386", "libosmesa6:i386"),
        gpu32={"amd": ("mesa-vulkan-drivers:i386",), "intel": ("mesa-vulkan-drivers:i386",)},
        probes=("x11-utils", "ffmpeg", "vulkan-tools"),
        prepare_note="i386 multiarch must be enabled",
    ),
    "arch": Distro(
        family="arch",
        name="Arch Linux",
        manager="pacman",
        lib32_dirs=("/usr/lib32",),
        base=("curl", "ca-certificates", "tar", "xz", "unzip", "zstd", "vulkan-icd-loader"),
        lib32=("lib32-glibc", "lib32-alsa-lib", "lib32-gnutls", "lib32-libgpg-error",
               "lib32-libgcrypt", "lib32-vulkan-icd-loader", "lib32-libx11", "lib32-libglvnd",
               "lib32-ncurses", "lib32-mesa"),
        gpu32={"amd": ("lib32-vulkan-radeon",), "intel": ("lib32-vulkan-intel",),
               "nvidia": ("lib32-nvidia-utils",)},
        probes=("xorg-xwininfo", "xorg-xprop", "ffmpeg", "vulkan-tools"),
        prepare_note="the multilib repository must be enabled in /etc/pacman.conf",
    ),
    "fedora": Distro(
        family="fedora",
        name="Fedora",
        manager="dnf",
        lib32_dirs=("/usr/lib",),
        base=("curl", "ca-certificates", "tar", "xz", "unzip", "zstd",
              "vulkan-loader", "mesa-vulkan-drivers"),
        lib32=("glibc.i686", "alsa-lib.i686", "gnutls.i686", "libgpg-error.i686",
               "libgcrypt.i686", "vulkan-loader.i686", "libX11.i686", "mesa-libGL.i686",
               "ncurses-libs.i686", "mesa-libOSMesa.i686"),
        gpu32={"amd": ("mesa-vulkan-drivers.i686",), "intel": ("mesa-vulkan-drivers.i686",),
               "nvidia": ("xorg-x11-drv-nvidia-libs.i686",)},
        probes=("xorg-x11-utils", "ffmpeg-free", "vulkan-tools"),
    ),
    "suse": Distro(
        family="suse",
        name="openSUSE",
        manager="zypper",
        lib32_dirs=("/usr/lib",),
        base=("curl", "ca-certificates", "tar", "xz", "unzip", "zstd", "libvulkan1"),
        lib32=("glibc-32bit", "libasound2-32bit", "libgnutls30-32bit", "libgpg-error0-32bit",
               "libgcrypt20-32bit", "libvulkan1-32bit", "libX11-6-32bit", "Mesa-libGL1-32bit",
               "libncurses6-32bit"),
        gpu32={"amd": ("libvulkan_radeon-32bit",), "intel": ("libvulkan_intel-32bit",),
               "nvidia": ("nvidia-compute-G06-32bit",)},
        probes=("xwininfo", "xprop", "ffmpeg", "vulkan-tools"),
    ),
}

FAMILY_IDS = {
    "debian": "debian", "ubuntu": "debian", "pop": "debian", "linuxmint": "debian",
    "arch": "arch", "manjaro": "arch", "endeavouros": "arch", "cachyos": "arch",
    "fedora": "fedora", "nobara": "fedora", "rhel": "fedora",
    "opensuse": "suse", "suse": "suse", "sles": "suse",
}


def parse_os_release(text):
    values = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        values[key] = value.strip().strip("\"'")
    return values


def detect_family(os_release):
    ids = [os_release.get("ID", "").lower(), *os_release.get("ID_LIKE", "").lower().split()]
    for ident in ids:
        if ident in FAMILY_IDS:
            return FAMILY_IDS[ident]
        if ident.startswith("opensuse"):
            return "suse"
    return None


def detect_distro(os_release_path="/etc/os-release"):
    try:
        values = parse_os_release(Path(os_release_path).read_text())
    except OSError as error:
        raise UnsupportedDistro(f"cannot read {os_release_path}: {error}") from error
    family = detect_family(values)
    if family is None:
        name = values.get("PRETTY_NAME") or values.get("ID") or "this distribution"
        raise UnsupportedDistro(
            f"{name} is not supported yet; supported: Debian/Ubuntu, Arch, Fedora and openSUSE"
        )
    return DISTROS[family]


def gpu_vendors(drm_root="/sys/class/drm"):
    vendors = []
    for path in sorted(Path(drm_root).glob("card[0-9]*/device/vendor")):
        try:
            vendor = PCI_VENDORS.get(path.read_text().strip().lower())
        except OSError:
            continue
        if vendor and vendor not in vendors:
            vendors.append(vendor)
    return vendors


def package_plan(distro, vendors):
    """Packages needed, ordered: required base first, then 32-bit libraries, then GPU libraries."""
    gpu = []
    for vendor in vendors:
        for package in distro.gpu32.get(vendor, ()):
            if package not in gpu:
                gpu.append(package)
    return {"base": list(distro.base), "lib32": list(distro.lib32), "gpu32": gpu}


def installed_checker(distro, run=subprocess.run):
    def check(package):
        if distro.family == "debian":
            command = ["dpkg-query", "-W", "-f=${Status}", package]
        elif distro.family == "arch":
            command = ["pacman", "-Qq", package]
        else:
            command = ["rpm", "-q", package]
        try:
            result = run(command, capture_output=True, text=True)
        except OSError:
            return False
        if result.returncode != 0:
            return False
        return "install ok installed" in result.stdout if distro.family == "debian" else True
    return check


def missing_packages(distro, packages, is_installed):
    return [package for package in packages if not is_installed(package)]


def install_command(distro, packages):
    packages = list(packages)
    if distro.family == "debian":
        return ["apt-get", "install", "-y", "--no-install-recommends", *packages]
    if distro.family == "arch":
        return ["pacman", "-S", "--needed", "--noconfirm", *packages]
    if distro.family == "fedora":
        return ["dnf", "install", "-y", "--setopt=install_weak_deps=False", *packages]
    return ["zypper", "--non-interactive", "install", "--no-recommends", *packages]


def refresh_command(distro):
    # pacman has no safe refresh-only step (a partial upgrade breaks Arch); dnf and zypper refresh themselves
    return ["apt-get", "update", "-qq"] if distro.family == "debian" else None


def lib32_dir(distro, exists=os.path.isdir):
    for directory in distro.lib32_dirs:
        if exists(directory):
            return directory
    return None


def host_lib32_dir(exists=os.path.isdir):
    """Where this host keeps 32-bit libraries, without needing to know the distribution."""
    for directory in ("/usr/lib/i386-linux-gnu", "/usr/lib32"):
        if exists(directory):
            return directory
    # Fedora and openSUSE put 32-bit libraries in /usr/lib beside a separate /usr/lib64
    return "/usr/lib" if exists("/usr/lib64") and exists("/usr/lib") else None


def multilib_enabled(distro, pacman_conf="/etc/pacman.conf"):
    if distro.family != "arch":
        return True
    try:
        lines = Path(pacman_conf).read_text().splitlines()
    except OSError:
        return False
    return any(line.strip() == "[multilib]" for line in lines)


def debian_i386_enabled(run=subprocess.run):
    try:
        result = run(["dpkg", "--print-foreign-architectures"], capture_output=True, text=True)
    except OSError:
        return False
    return "i386" in result.stdout.split()


def privilege_method(is_tty, passwordless_sudo, which=shutil.which):
    """How to run privileged commands: a terminal sudo prompt, or the desktop's pkexec dialog."""
    if is_tty or passwordless_sudo:
        return "sudo"
    if which("pkexec"):
        return "pkexec"
    return None
