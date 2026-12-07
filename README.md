# HymnRO Linux Launcher

An unofficial desktop launcher for running HymnRO on Linux. It sets up the Linux compatibility
environment and starts the official HymnRO Patcher, which handles game updates and login.
The launcher does not include or download the game.

## Requirements

- Linux on x86-64 with a working 32-bit Vulkan driver. The installer detects the distribution:

  | Distribution | Package manager |
  | --- | --- |
  | Debian, Ubuntu, Pop!_OS | `apt` |
  | Arch Linux, CachyOS | `pacman` |
  | Fedora, Nobara | `dnf` |

  Only these distributions are detected. The packages require Python 3.12 or newer and PyQt6
  6.6 or newer from the distribution. Debian-based setup also requires the `libasound2t64` and
  `libgnutls30t64` i386 packages; older releases without these dependencies are not supported.
  Arch-based systems need the multilib repository enabled.

- An existing HymnRO folder containing `HymnRO.exe` and `HymnRO Patcher.exe`.
- An X11 or Wayland desktop session. On Wayland, XWayland is required for the game and diagnostics.
- Enough disk space for the game, Proton runners and WebView2 runtime.
- Internet access for the initial setup and game updates.

Setup uses the distribution's package manager for system dependencies and may request administrator authorization. It downloads
umu-launcher, Proton builds, Microsoft core fonts and the WebView2 runtime as needed. Core fonts
are installed in the game client prefix through the GE-Proton/UMU-Proton winetricks integration;
their availability may improve game text, but does not guarantee a particular font weight.

## Getting started

1. Download the package for your distribution from the
   [GitHub releases](https://github.com/vavedev/hymnro-linux-launcher/releases) and install it:

   Debian, Ubuntu, Pop!_OS:
   ```sh
   sudo apt install ./hymnro-linux-launcher_1.2.0_amd64.deb
   ```

   Arch Linux, CachyOS:
   ```sh
   sudo pacman -U ./hymnro-linux-launcher-1.2.0-1-x86_64.pkg.tar.zst
   ```

   Fedora, Nobara:
   ```sh
   sudo dnf install ./hymnro-linux-launcher-1.2.0-1.x86_64.rpm
   ```

2. Start **HymnRO Linux Launcher** from the applications menu, or run `hymnro-linux-launcher`.
   If the game is not detected, select the existing game folder when prompted.
3. Select **Install HymnRO Runners** and follow the prompts.
4. Use **Check** to verify the requirements, then select **Play HymnRO**.
5. Log in and start the game from the official HymnRO Patcher.

The launcher detects the game folder from its saved configuration, the current folder, or their
immediate subfolders. If it cannot find the game, select its location when prompted, or use
**Choose Game Folder** if the game is moved while the launcher is open. The selection is remembered
across launches and used for setup, checks and game operations.

## Launcher controls

- **Play HymnRO** opens the official patcher and starts the client after login. While a launcher
  command is running, the button changes to **Stop** and stops that command.
- **Game Setup** opens the game's own resolution and graphics settings.
- **Install HymnRO Runners** installs or repairs the compatibility environment.
- **Check** verifies the installed components and graphics requirements.
- **Check for updates** opposite the launcher title checks for a newer launcher release.

The progress bar at the bottom shows completed setup stages, switching to byte-based download
progress when the download size is known. If a server does not report a size, it shows downloaded
bytes instead. Package installation and other setup stages do not have a measurable percentage.


When an NVIDIA GPU is detected, the launcher offers NVIDIA offload for the game client. Otherwise it
prefers an integrated Vulkan GPU when one is detected. The switch is remembered across launches;
changing it does not run a check. Use **Check** to refresh the displayed requirements. Play still
checks the environment before launching.

## Launcher updates

The launcher checks GitHub for a newer stable release at startup; you can also check from the
Launcher tab. The current version and check status are displayed beside the button.
For an installed native package, it offers to download and install the matching package after
confirmation. Close the game and stop launcher commands first. Installation requires `pkexec`,
administrator authorization and a launcher restart. Source runs only offer the releases page and
never modify the installed package.

Startup checks use GitHub's latest-release redirect rather than its rate-limited REST API. Update
downloads are checked against the release's `SHA256SUMS` manifest, but packages are unsigned:
this verifies the download against GitHub, not an independent publisher signature. Distribution
package-signature policies still apply and may reject an unsigned package. GitHub may still
temporarily throttle requests; retry later if a check fails. Network, authorization and
package-manager errors are reported in the update dialog. Versions before 1.2.0 must be updated
manually to gain this feature. Checks do not use a GitHub account or send a token; GitHub receives
the normal connection details, including the user's IP address.

## Display and troubleshooting

The patcher and client use separate Proton builds and Wine prefixes by default. The patcher uses
`dwproton-11.0-16`, while the client uses `GE-Proton10-22` for Gepard compatibility. Login remains
inside the official patcher; the launcher relays its client launch arguments to the client prefix.

Wine DPI is selected from the display width: 192 for widths of at least 3200 pixels, 144 for at
least 2560 pixels, and 96 otherwise. `HYMNRO_DPI` overrides both prefixes, and
`HYMNRO_CLIENT_DPI` overrides only the client prefix, including Game Setup. The game's own
resolution is configured separately in Game Setup. Before starting the game, the launcher enables
Wine's `DPIUNAWARE` compatibility setting for `HymnRO.exe` so Wine can scale the client; this
does not apply to the patcher or Game Setup.

The patcher uses `PROTON_NO_D3D11=1` to avoid a long WebView2 rendering delay. If the patcher stays
blank, check the launcher logs and use the WebView2 render probe or profile reset in **Tools**.
`HYMNRO_PATCHER_GPU=1` opts out of this setting for diagnosis.

The installer stores its configuration in `~/.config/hymnro/linux.env`; runners, prefixes and
logs default to `~/.local/share/hymnro`. Installing or repairing the runners does not download the
game itself. A manually selected game folder is stored alongside the configuration in
`linux.env.game-directory`, and the GPU preference in `linux.env.gpu`.
The launcher restricts its logs directory to the current user; third-party logs can still contain
sensitive data, so review them before sharing. The logs directory must not be a symlink.
The game's login token must be passed as a client
process argument, which may be visible to local users depending on system `/proc` permissions.

## Building from source

The launcher installs game compatibility dependencies separately during setup. To build packages,
install Python 3 and the tools listed below, then run the corresponding command:

```sh
# Debian: dpkg-deb (dpkg)
python3 packaging/debian/build.py
# Arch: bsdtar (libarchive) and zstd
python3 packaging/arch/build.py
# Fedora: rpmbuild (rpm-build)
python3 packaging/rpm/build.py
```

The packages are written to `dist/`. Each contains the Python application, desktop entry and icon;
none bundles Python, Qt or game files. They are unsigned. The package formats have been built and
inspected on Ubuntu, including an isolated pacman install with dependency checks disabled;
installation and gameplay on Arch, CachyOS, Fedora and Nobara have not yet been verified.

Remove the launcher with `sudo apt remove hymnro-linux-launcher`,
`sudo pacman -R hymnro-linux-launcher`, or `sudo dnf remove hymnro-linux-launcher`.
User configuration and game data remain in place.

For development, create a virtual environment and install the dependencies:

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python src/hymnro_launcher.py
```

On Debian-based systems, install `python3-venv` if the `venv` module is unavailable.
Installation, the preflight check and game operations run as
Python backends in the same program (`hymnro_launcher.py --backend setup|play`). Run the tests
with `.venv/bin/python -m unittest discover -s tests`.

## Preparing a release

Set the version in `src/hymnro_version.py`, update the documentation, and optionally add
`release-notes/<version>.md` with highlights and limitations. Push a matching tag, for example:

```sh
git tag v1.2.0
git push origin v1.2.0
```

GitHub Actions tests and builds each package in a Debian, Arch or Fedora environment, then creates
a draft GitHub release with the packages, `SHA256SUMS` and generated notes. Review the notes and test the
packages before publishing the draft. A tag that does not match the application version fails.

## Version and credits

Launcher version: **1.2.0**. Find the source and official downloads in the
[GitHub repository](https://github.com/vavedev/hymnro-linux-launcher) and its
[releases](https://github.com/vavedev/hymnro-linux-launcher/releases).

The launcher, its Python implementation, and subsequent development were created by
[vavedev](https://github.com/vavedev). The original Linux installation and run scripts by
[Dundell2](https://github.com/ETomberg391) provided a starting point for parts of the project.
Their [original scripts](https://github.com/ETomberg391/HymnRO-on-Linux) are available on GitHub.

## License and distribution

This project is licensed under the [Apache License 2.0](LICENSE), which permits commercial use,
sale, and redistribution subject to its terms. As a non-binding request, please use the official
GitHub repository and releases rather than reselling or redistributing the project. This request
does not limit the rights granted by the license.
