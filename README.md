# HymnRO Linux Launcher

An unofficial desktop launcher for running HymnRO on Linux. It sets up the Linux compatibility
environment and starts the official HymnRO Patcher, which handles game updates and login.
The launcher does not include or download the game.

## Requirements

- Linux on x86-64 with a working 32-bit Vulkan driver. The installer detects the distribution:

  | Distribution | Package manager | Status |
  | --- | --- | --- |
  | Debian, Ubuntu and derivatives | `apt` | Tested |
  | Arch and derivatives | `pacman` | Supported, untested |
  | Fedora | `dnf` | Supported, untested |
  | openSUSE | `zypper` | Supported, untested |

- An existing HymnRO folder containing `HymnRO.exe` and `HymnRO Patcher.exe`.
- An X11 session or XWayland. Native Wayland operation has not been verified.
- Enough disk space for the game, Proton runners and WebView2 runtime.
- Internet access for the initial setup and game updates.

Setup uses the distribution's package manager for system dependencies and may request administrator authorization. It downloads
umu-launcher, Proton builds and the WebView2 runtime as needed.

## Getting started

1. Put the AppImage beside the HymnRO game files, or run it where the game folder can be detected.
2. Make the AppImage executable and start it:

   ```bash
   chmod +x HymnRO-Linux-x86_64.AppImage
   ./HymnRO-Linux-x86_64.AppImage
   ```

3. Select **Install HymnRO Runners** and follow the prompts. The game files must already exist.
4. Use **Check** to verify the requirements, then select **Play HymnRO**.
5. Log in and start the game from the official HymnRO Patcher.

The launcher detects the game folder from its saved configuration, the AppImage location, or the
current folder and their immediate subfolders. If the game is moved, run the installer again to
update the configured path.

## Launcher controls

- **Play HymnRO** opens the official patcher and starts the client after login.
- **Patch Only** updates the game without entering it.
- **Game Setup** opens the game's own resolution and graphics settings.
- **Install HymnRO Runners** installs or repairs the compatibility environment.
- **Check** verifies the installed components and graphics requirements.


When an NVIDIA GPU is detected, the launcher offers NVIDIA offload for the game client. Otherwise it
prefers an integrated Vulkan GPU when one is detected.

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
game itself.

## Building from source

The desktop interface requires Python 3 and PyQt6. To build the AppImage:

```bash
sudo apt install python3-venv libxcb-cursor0
packaging/package_appimage.sh
```

The result is `dist/HymnRO-Linux-x86_64.AppImage`. Installation, the preflight check and game
operations run as Python backends inside the same program
(`hymnro_launcher.py --backend setup|play`), so no shell scripts are bundled. Run the tests with
`python3 -m unittest discover -s tests`.

## Version and credits

Launcher version: **1.1.0**.

The original Linux installation and run scripts were created by
[Dundell2](https://github.com/ETomberg391). The launcher and subsequent development are maintained
by [vavedev](https://github.com/vavedev). See [LICENSE](LICENSE).
