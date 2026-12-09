# HymnRO Linux Launcher

An unofficial desktop launcher for running HymnRO on Linux. It sets up the Linux compatibility
environment and starts the official HymnRO Patcher, which handles game updates and login.
The launcher does not include or download the game.

## Requirements

- Linux on x86-64 with a working 32-bit Vulkan driver. The installer detects the distribution:

  | Distribution | Package manager |
  | --- | --- |
  | Debian, Ubuntu, Pop!_OS and derivatives | `apt` |
  | Arch Linux, CachyOS, Omarchy and derivatives | `pacman` |
  | Fedora, Nobara and derivatives | `dnf` |

  Derivatives are detected using `ID` and `ID_LIKE` in `/etc/os-release`; automatic updates
  select the package for the detected family. Detection does not guarantee compatibility:
  derivatives must provide the same package manager and required packages. The packages require
  Python 3.12 or newer and PyQt6 6.6 or newer from the distribution. Debian-based setup also
  requires the `libasound2t64` and `libgnutls30t64` i386 packages; older releases without these
  dependencies are not supported.
  Arch-based systems need the multilib repository enabled.

- An existing HymnRO folder containing `HymnRO.exe` and `HymnRO Patcher.exe`.
- An X11 or Wayland desktop session. On Wayland, XWayland is required for the game and diagnostics.
- Enough disk space for the game, Proton runners and WebView2 runtime.
- Internet access for the initial setup and game updates.

Setup installs system dependencies and downloads the required compatibility components.
It may request administrator authorization.

## Install the launcher

Download the package for your distribution from the
[GitHub releases](https://github.com/vavedev/hymnro-linux-launcher/releases) and install it.
Replace the example filename with the version you downloaded.

Debian, Ubuntu, Pop!_OS and derivatives:
```sh
sudo apt install ./hymnro-linux-launcher_1.2.0_amd64.deb
```

Arch Linux, CachyOS, Omarchy and derivatives:
```sh
sudo pacman -U ./hymnro-linux-launcher-1.2.0-1-x86_64.pkg.tar.zst
```

Fedora, Nobara and derivatives:
```sh
sudo dnf install ./hymnro-linux-launcher-1.2.0-1.x86_64.rpm
```

## Set up and play

1. Start **HymnRO Linux Launcher** from the applications menu, or run `hymnro-linux-launcher`.
   If the game is not detected, select the existing game folder when prompted.
2. Select **Install HymnRO Runners** and follow the prompts.
3. Use **Check** to verify the requirements, then select **Play HymnRO**.
4. Log in and start the game from the official HymnRO Patcher.

## License

This project is licensed under the [Apache License 2.0](LICENSE), which permits commercial use,
sale, and redistribution subject to its terms. As a non-binding request, please use the official
GitHub repository and releases rather than reselling or redistributing the project. This request
does not limit the rights granted by the license.
