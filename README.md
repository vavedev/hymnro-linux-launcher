# HymnRO on Linux

Run the **HymnRO** client (a 32-bit Ragnarok Online–family MMO) and its launcher
`HymnRO Patcher.exe` on Linux with **two Proton builds, one prefix each**: the launcher's WebView2
login page runs on a Wine 11 build (`dwproton-11.0-16-x86_64`), the game client on **GE-Proton 10-22**
(Wine 10.0.2) — the build the anti-cheat (`Gepard Shield 3.0`) accepts, since it rejects Wine 11 and late Wine 10.

Nothing is patched, injected or preloaded. The launcher is driven exactly the way a Windows user
drives it, and the one piece of information the game needs from it (the SSO launch token) is read
from `/proc` the way any process inspector would read it.

* Verified working: 2026-12-01, Pop!_OS 24.04 (Ubuntu 24.04 family), X11/XWayland, NVIDIA + AMD GPU.
* Measurement notes: [`hymnro-webview2-notes.md`](hymnro-webview2-notes.md) — per-build rendering
  measurements, WebView2 runtime acquisition facts, Proton/umu plumbing that cost time.

## Contents

- [Why this needs help at all](#why-this-needs-help-at-all)
- [Supported systems](#supported-systems)
- [Install](#install)
- [Run](#run)
- [What happens during a play session](#what-happens-during-a-play-session)
- [Why each piece is required](#why-each-piece-is-required)
- [Verified build matrix](#verified-build-matrix)
- [Dependencies](#dependencies)
- [Files in this folder](#files-in-this-folder)
- [Troubleshooting](#troubleshooting)
- [Provenance and integrity](#provenance-and-integrity)
- [Known limits](#known-limits)

## Why this needs help at all

There is no Linux build. Under Wine, two independent things break, and one Wine build can satisfy
both only if the setup is arranged around them:

| Component | What breaks | Fix used here |
|---|---|---|
| `HymnRO Patcher.exe` (launcher, updater, login UI) | self-contained .NET 8 WPF app whose whole UI is a **WebView2** page — a *local* HTML skin the app unpacks into `%TEMP%\HymnROPatcher_Main_Skin`, not a web page. Without the WebView2 runtime + its registry keys the app dies with `WebView2RuntimeNotFoundException`; with them it needs the Win7 appcompat pins, and it ignores every Chromium flag handed from outside | install the runtime as a *fixed-version* folder + `WEBVIEW2_BROWSER_EXECUTABLE_FOLDER` + the mirrored registry keys + `~ WIN7SP1` pins, and run this stage on the Wine 11 build (`dwproton-11.0-17`) — see [Verified build matrix](#verified-build-matrix) for what has actually been observed |
| `HymnRO.exe` (game client) | `gepard.dll` (Gepard Shield 3.0) aborts with `A debugger has been found running in your system.` on Wine 11 and on late Wine 10 builds | run it on **GE-Proton 10-22** (Wine 10.0.2), which Gepard accepts |

So the launcher and the game run in **two prefixes** (WebView2 state and login state stay out of the
client prefix, and each prefix belongs to one build), and `run_hymnro.sh` hands the launch command
(which carries the SSO token) from one to the other. The two prefixes get **different** builds by
default — that split is what has actually been played on, not a fallback: the patcher page has only
ever been *seen* painting on the Wine 11 build, while the client prefix has to stay on Wine 10 for
Gepard. `--launcher-runner` / `--client-runner` in the installer
(`HYMNRO_LAUNCHER_RUNNER` / `HYMNRO_CLIENT_RUNNER` in the config) move either half, and the installer
refuses a Wine 11 client outright rather than installing one that dies at ~8 s.

## Supported systems

| Requirement | Detail |
|---|---|
| Distribution | Debian-family (the installer uses `apt`). Verified: Pop!_OS 24.04; expected: Ubuntu 22.04/24.04, Debian 12/13 |
| Launcher | **umu-launcher** (`umu-run`) — the only thing that starts Wine here. No Steam client, no Heroic, no Lutris |
| Architecture | x86_64 **with i386 multiarch** — `HymnRO.exe` and `HymnRO Patcher.exe` are PE32 (32-bit) |
| Display server | X11 or XWayland (Chromium inside Wine needs an X display). Wayland-native: untested |
| GPU | any Vulkan driver (Proton's DXVK translates the client's D3D9 calls). The launcher page is software-composited, GPU irrelevant there |
| Kernel | optional `/dev/ntsync` (ntsync module). Without it Wine falls back to esync/fsync — measured working |
| Disk | ~7 GB client (measured 6.7 GB extracted) + ~1 GB WebView2 runtime per launcher prefix + ~1.6 GB per Proton build |

## Install

```bash
cd ~/Games/hymnro              # anywhere; the two scripts find each other
scripts/installer_hymnro_debian.sh
```

It is interactive, and idempotent — re-running it after a failure continues where it stopped.

Non-interactive form (existing client files, pinned WebView2 folder):

```bash
scripts/installer_hymnro_debian.sh \
    --dir     ~/Games/HymnRO/HymnRO \
    --webview2-dir "/path/to/EdgeWebView/Application/158.0.4370.45" \
    --no-run
```

| Flag / env | Meaning |
|---|---|
| `--dir PATH` | game folder that already contains `HymnRO.exe` **and** `HymnRO Patcher.exe` |
| `--webview2-dir DIR` | a WebView2 runtime tree (the folder holding `msedgewebview2.exe`); if omitted, the installer searches existing prefixes, and only then tries Microsoft's Evergreen bootstrapper |
| `--launcher-runner NAME` / `--client-runner NAME` | change only the patcher's / only the client's build. Defaults: patcher `dwproton-11.0-16-x86_64` (Wine 11), client `GE-Proton10-22` (Wine 10) — i.e. the split. `NAME` is a `GE-Proton*` or `dwproton-*` release name; the installer reads the Wine major **inside** the runner and refuses a Wine 11 client, because Gepard rejects those |
| `--runner NAME` | the **same** Proton build for both stages (still two prefixes, one per stage). Not the default and not known to work: a Wine 10 build leaves the launcher a flat panel, a Wine 11 build is refused for the client |
| `--single` | one prefix for both stages (`HYMNRO_RELAY=0`): forces one build (the client's) and installs the WebView2 runtime into `pfx/client` as well. Kept because `run_hymnro.sh --single` exists — never made to work, since the patcher page does not paint on a Wine 10 build |
| `--skip-probes` | install none of the diagnostic packages or screenshot tools (`x11-utils`, `ffmpeg`, `vulkan-tools`, and the session-appropriate screenshot tool). `--render-test` / `--gepard-test` and the Vulkan device test then cannot run; patching, login and the client need none of them |
| `--no-run` | skip the automatic `run_hymnro.sh --check` after setup. The installer never starts the game; launch it yourself afterwards |
| `HYMNRO_PATCHER_GPU` | `1` lets the patcher page use WebView2's D3D11 GPU path again. Default `0`: the patcher runs with `PROTON_NO_D3D11=1`, which paints the page in seconds instead of ~5 minutes and keeps the cursor on top. The client is never affected |
| `HYMNRO_DPI` | Wine DPI that `run_hymnro.sh` applies to the patcher prefix (the client stays at 96, which keeps its game window full-size; `HYMNRO_CLIENT_DPI` overrides) before `play`/`--ui`/`--patch`/`--setup`/`--client`. Default: 192 on panels 3200 px wide or more, 144 from 2560 px, otherwise 96. Set `96` to turn scaling off |
| `HYMNRO_STATE` | where runners/prefixes/logs live (default `~/.local/share/hymnro`) |
| `HYMNRO_CONF` | config file (default `~/.config/hymnro/linux.env`) |

What the installer does, in order:

1. checks the distro, installs host packages and enables i386 multiarch. The probe packages
   (`x11-utils`, `ffmpeg`, `vulkan-tools`) are optional and can never fail setup; `--skip-probes`
   leaves them out entirely;
2. locates and validates the game folder you provide; it never downloads HymnRO game files;
3. downloads and **sha512-verifies both** Proton builds, reads the Wine major inside each one and
   refuses a Wine 11 client, then extracts them into `$HYMNRO_STATE/runners`;
4. creates one prefix per stage with `umu-run … cmd /c ver` (under umu the prefix is that
   directory itself: `$HYMNRO_STATE/pfx/{client,launcher}`);
5. writes the `~ WIN7SP1` appcompat pin for `HymnRO Patcher.exe` and `HymnRO.exe` in **both** prefixes;
6. installs the WebView2 runtime into the launcher prefix (into `pfx/client` too with `--single`) and
   mirrors the four `EdgeUpdate`/`CLSID` registry keys from wherever the runtime came from;
7. writes `~/.config/hymnro/linux.env` and prints a report.

## Run

```bash
scripts/run_hymnro.sh                # play: patcher on the Wine 11 build, then the client on Wine 10
```

## Desktop launcher

A PyQt6 desktop interface can run the same installer and launch operations:

```bash
python3 -m pip install --user -r requirements.txt
scripts/run_hymnro_gui.sh
```

On Ubuntu/Debian, the distro package is simpler:

```bash
sudo apt install python3-pyqt6
scripts/run_hymnro_gui.sh
```

To add a system application-menu entry for the current user:

```bash
packaging/install_desktop_linux.sh
```

## AppImage

To build a single-file Linux GUI bundle that includes Python and PyQt6:

```bash
sudo apt install python3-venv
packaging/package_appimage.sh
chmod +x dist/HymnRO-Linux-x86_64.AppImage
dist/HymnRO-Linux-x86_64.AppImage
```

The AppImage bundles the desktop interface and both Bash scripts. It does not bundle Proton,
umu-launcher, Wine prefixes, or distribution libraries. The first **Install HymnRO Runners** action performs that
one-time system setup through the existing Debian/Ubuntu installer. The AppImage therefore removes
the need to install Python/PyQt just to use the launcher, while Proton and graphics libraries remain
managed outside the GUI bundle.

The GUI's main actions are Play HymnRO, Patch Only, Game Setup, and Install/Repair HymnRO Runners.
Play uses the HymnRO Patcher relay by default; there is no relay toggle in the GUI. It also
uses a two-column Launcher layout with actions on the left, live requirements on the right, and
integrated command logs along the bottom, hidden by default behind a **Show logs** button. Opening
logs expands the window to make room when the screen allows, and reveals the Clear, Respond, and Stop
Command controls. The requirements panel shows the expected GPU for setup/game beside the game,
client, and patcher paths. The NVIDIA offload option appears only when an NVIDIA GPU is detected,
and the graphics requirement tooltip lists detected devices. Requirements are checked
automatically at startup and can be rechecked there; rows show a checking state and update as each
preflight result arrives.
Tools and About remain separate tabs. Installation shows an active progress bar and updates its
current stage in the Launcher tab; the bar completes when setup finishes. New actions are disabled
while a command or HymnRO process is running. The About tab summarizes launcher features
and includes version and credits. The launcher wraps `installer_hymnro_debian.sh` and
`run_hymnro.sh`; it is a practical Linux control panel, not a recreation of the Windows patcher.
This is an unofficial launcher and does not replace the HymnRO Patcher; the patcher remains
responsible for authentication, updates, and
producing the SSO launch token.

Installer prompts open a response dialog with Yes/No options where applicable, a default response,
and a custom text field for folder paths. Use **Respond** in the logs header to reopen the dialog
while a command is waiting.

The About tab lists version 1.0.1 and credits Dundell2 with the original Linux installation and run
scripts. vavedev is credited for the launcher, ongoing maintenance, and subsequent updates.

When the GUI needs system packages, the installer uses `pkexec` to request desktop administrator
authorization, or passwordless `sudo` if available. If neither is available, it prints the
`apt-get` command to run manually; install those packages and run Install HymnRO Runners again. The
installer downloads and configures Proton runners and Linux runtime components, but not the game.

The launcher requires a valid HymnRO directory containing both `HymnRO.exe` and `HymnRO Patcher.exe`
before it opens. It looks in the saved game folder, beside the AppImage, in the current folder, and
one level below those locations. If found, Install/Repair HymnRO Runners passes that folder to the installer
automatically, so you can keep the AppImage beside the game. The runner also blocks launch and setup
commands when either executable is missing; `--check` reports the missing files.

The patcher window is a software-composited WebView2 page: the window maps at once but its page can
take 1 to 6 minutes to appear, so a flat blue window at first is normal. The patcher owns the login
and SSO token flow; there is no supported launcher-side switch to skip WebView2 initialization and
start the client directly. The safe path is the configured Wine 11 patcher runner, its in-prefix
WebView2 runtime, and the compatibility settings checked by preflight. Wait for the news list and
login form instead of clicking, moving or restarting it. The launcher status explains when WebView2
is loading; the render probe begins sampling as soon as the window appears and reports while it
waits. When the patcher exits by itself it has just finished an update, so the script restarts it
(up to twice).

The installer can be invoked from any folder. It finds the client when it sits **inside** the game
folder or **one level above** it (subfolders named `Prefixes`, `runtimes`, `downloads`, `logs` and
dot-folders are skipped); otherwise it asks, or pass `--dir PATH`. The Launcher itself only opens
when it finds a valid HymnRO directory. The game path is stored in `~/.config/hymnro/linux.env`, and
`run_hymnro.sh` reads it rather than searching — if you move the client, re-run the installer with
`--dir` (or edit that one line).

Login happens **only** inside `HymnRO Patcher.exe`: it authenticates, receives the SSO token and
spawns `HymnRO.exe` with it as a child. There is no way around it — `token.php` refuses scripted
logins (`{"code":"launcher_outdated"}`), and a `HymnRO.exe` started without that token reaches the
login screen and quits by itself after ~30 s. So the script never logs in on your behalf: it lets the
patcher run, then copies the patcher's own spawn command line onto the Gepard-friendly build, where
the game window appears (`HymnRO: Requiem of Dreams`).

| Command | What it does |
|---|---|
| `run_hymnro.sh --check` | preflight report: runners + wine versions, prefixes, WebView2 files and env, appcompat pins **in each prefix**, ntsync, GPU, which measurement path `--render-test` will use. A Wine 11 client is reported as a failure and `play` refuses to start. Starts nothing |
| `run_hymnro.sh --ui` | launcher window only (login, `SETUP`, news, `Run`) |
| `run_hymnro.sh --setup` | open `Setup.exe` (or `opensetup.exe`) from the configured game folder in the client prefix |
| `run_hymnro.sh --patch` | update only: runs the patcher, watches `HymnPatch.log`, tears the Wine tree down when the log settles |
| `run_hymnro.sh --client FILE` | replay a launch the relay already captured (`FILE` holds `token userid`, token shredded after reading). Not a login shortcut — the patcher is the only source of a token |
| `run_hymnro.sh --gepard-test DIR` | is that Proton build usable for `HymnRO.exe`? launches it with no arguments and watches for Gepard's rejection box (a small window titled `gepard.dll`) or an early death; exit 1 = rejected. Probe only — no token, no login |
| `run_hymnro.sh --render-test DIR` | does the patcher page actually paint under that Proton build? starts the patcher in a probe prefix, screenshots the largest *viewable* window it owns and counts colours: `>200` painted, `~5` blank, `0` = the grab failed and says nothing. The crop is saved to `~/.local/share/hymnro/logs/render-crop.png` — read the image, not the number |
| `run_hymnro.sh --reset-profile` | parks the launcher's WebView2 (Chromium) profile — the fast fix when the panel never fills in. Login survives: it lives in `…\HymnROPatcher\login.protected`, not in this profile |
| `run_hymnro.sh --single` | run both stages in the client prefix, no token relay. Needs the WebView2 runtime inside `pfx/client` — `--check` reports whether it is there. Not the default: the patcher page has never been seen to paint on the Wine 10 client build |
| `run_hymnro.sh --devtools` | asks WebView2 for a CDP port (currently ignored by this app — see [Known limits](#known-limits)) |
| `run_hymnro.sh --nvidia` | use NVIDIA PRIME render offload for the game client, `--setup`, and `--gepard-test`; when omitted, a detected integrated Vulkan GPU is preferred via DXVK's device filter, falling back to DXVK's automatic selection if no integrated GPU is found. The patcher remains on its normal renderer. NVIDIA game-client launches use GE-Proton10-22 to avoid Gepard's debugger prompt; install it with `scripts/installer_hymnro_debian.sh --client-runner GE-Proton10-22` if missing. When enabled, DXVK is filtered to the first GPU reported by `nvidia-smi` (when available). Requires the matching 32-bit NVIDIA GLX/Vulkan ICD (`libGLX_nvidia.so.0`). Override the detected X provider or GPU model with `HYMNRO_NVIDIA_PROVIDER` or `HYMNRO_NVIDIA_DEVICE`; override the integrated GPU name with `HYMNRO_INTEGRATED_GPU_DEVICE`. Cannot be combined with `--single` |
| `run_hymnro.sh --wine CMD…` | run a Wine command in the launcher prefix (`winecfg`, `regedit`, `reg`, `cmd`), also through umu |

Everything Wine-facing is one `umu-run` call: `PROTONPATH` is the chosen runner, `WINEPREFIX` =
`STEAM_COMPAT_DATA_PATH` = the prefix directory (under umu that directory *is* the prefix — no
`<compatdata>/pfx` layer), `GAMEID=umu-0` keeps `steam.exe`/`steamclient` out of the tree Gepard
inspects, and `PROTON_VERB` is `run` where output is read, `waitforexitandrun` for the two GUI
launches. umu wraps Proton in its pressure-vessel runtime (`steamrt3` for Proton 10, `steamrt4` for
11) and Gepard's verdict is the same inside it as running `proton` directly; another umu checkout:
`HYMNRO_UMU=/path/to/umu-run`.

## What happens during a play session

```mermaid
flowchart LR
    A["run_hymnro.sh play"] --> B["dwproton-11.0-16<br/>pfx/launcher<br/>HymnRO Patcher.exe"]
    B --> C["user: login, pick account, press Run"]
    C --> D["patcher spawns<br/>HymnRO.exe 1rag1 -t:SSO_… user G Ragnarok"]
    D --> E["run_hymnro.sh reads /proc/&lt;pid&gt;/cmdline"]
    E --> F["stops the launcher's wine tree<br/>(that prefix keeps the login state, not the game)"]
    F --> G["GE-Proton 10-22<br/>pfx/client<br/>same argv, same cwd"]
    G --> H["game runs"]
```

1. The patcher updates the client (`HymnPatch.log`: `Up to date. Ready to play.`) and shows the login
   page, which is a **local** skin: `%TEMP%\HymnROPatcher_Main_Skin\index.html`. The
   `https://account.ragnarokonline.tw/Membership/Login?ReturnUrl=…` URL the older notes named is dead —
   the whole zone is NXDOMAIN as of 2026-12-01 (see [`hymnro-webview2-notes.md`](hymnro-webview2-notes.md)).
2. `Run` makes the patcher itself call `POST …/modules/api/token.php` and then exec
   `X:\...\HymnRO.exe 1rag1 -t:SSO_xxxxxxxx <account> G Ragnarok`.
3. `run_hymnro.sh` waits up to 15 minutes for that exact process, copies its **whole argv** from
   `/proc/<pid>/cmdline`, and stops the launcher's Wine tree.
4. The identical argv is replayed from the same working directory on GE-Proton 10-22. The token is
   short-lived, so this happens within seconds.

Why the token cannot simply be scripted: `token.php` answers `{"code":"launcher_outdated"}` to any
scripted request while the launcher's own call succeeds (`login.php` itself works normally), so
replaying the launcher's own child process is the only route that does not modify the launcher.

## Why each piece is required

**Launcher / WebView2 chain**

1. `HymnRO Patcher.exe` is self-contained .NET 8 — no .NET framework has to be installed in the
   prefix; it carries its own `WebView2Loader.dll`.
2. The loader needs a **WebView2 runtime**. Measured both ways: under a bare `proton run` the Evergreen
   bootstrapper installs *nothing*; as `umu-run … /silent /install` it installs correctly (962 MB for
   `158.0.4370.45`) — that is the installer's fallback, while `--webview2-dir` copies a fixed-version
   folder. Either way `EBWebView/x86` must exist: the patcher is 32-bit.
3. Discovery: `WEBVIEW2_BROWSER_EXECUTABLE_FOLDER` points the loader at that folder, and the installer
   also mirrors four keys (`HKLM\Software\{,WOW6432Node\}Microsoft\EdgeUpdate`,
   `HKLM\Software\{,WOW6432Node\}Classes\CLSID\{daa52b27-8897-50af-ada5-c6c71bb64e17}`) from the prefix
   that installed the runtime. For a fixed-version folder the env var alone is enough (verified
   end-to-end in a brand-new prefix); the keys are how an installer-style runtime gets found.
4. `~ WIN7SP1` per-exe appcompat pins (`HKCU\...\AppCompatFlags\Layers`). WebView2 misbehaves at
   Windows 8.1+ under Wine (Wine bug 58921); the pin is what makes the page usable.
5. Chromium in Wine runs without its own sandbox (`--service-sandbox-type=none` appears in the
   child argv by itself) and software-composited. No `WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS` is
   needed — and none is honoured (see [Known limits](#known-limits)).
6. The Wine build is not known to decide whether the page paints: the colour counts quoted earlier on
   2026-12-01 (84 059 / 65 375) were taken over an **unmapped** window and counted the desktop, so they
   prove nothing. Items 2-4 are what the page needs; the Wine 11 default is simply the stage the player
   logs in on.

**Client / Gepard chain**

1. `gepard.dll` scans the process for injected/debug modules and for API behaviour that differs
   between Wine versions; Wine 11 and late Wine 10 builds trip it (`A debugger has been found
   running in your system.`), GE-Proton 10-22 / 10-20 / GE-Proton 9-26 do not. The exact trigger
   is not identified — see [Known limits](#known-limits).
2. Consequence: **no injection, no preloading, no overlay, no gamemode, no `LD_PRELOAD`** anywhere
   in the process tree. `run_hymnro.sh` deliberately keeps the tree vanilla
   (`WINEDLLOVERRIDES=winemenubuilder.exe=d`, `LD_PRELOAD=` emptied, `PROTON_USE_XALIA=0`).
3. One prefix per Proton build: Proton refuses a prefix written by another build
   (`Prefix has an invalid version`).

## Verified build matrix

`HymnRO.exe` with no arguments (Gepard verdict):

| Proton build | Wine | result |
|---|---|---|
| GE-Proton 9-26 | 9.x | client survives |
| GE-Proton 10-20 / **10-22** | 10.0.x | client survives (10-22 is the default) |
| GE-Proton 10-34, Proton-CachyOS 11.0, GE-Proton 11-16, **dwproton-11.0-17** | 10-late / 11 | Gepard error box at ~8 s, client dies |
| dwproton-10.0-26 | 10.0 | client dies at ~8 s, no dialog |

Launcher page (`HymnRO Patcher.exe`), one runtime (`158.0.4370.45`, what the installer ships), same pins,
same prefix recipe, Wine the only variable — measured 2026-12-01 evening with the probe fixed to use only
`Map State: IsViewable` windows and to save its crop (`--render-test <dir>` keeps `logs/render-crop.png`):

| build (Wine) | launcher window | pixels inside it |
|---|---|---|
| **dwproton-11.0-17** (11.0 CachyOS) — the prefix the player logs in with | `0x7a00009` 900×600, `IsViewable`, `WM_STATE: Normal` | flat `#153454`; 55-64 distinct colours across 540 000 px |
| GE-Proton 10-22 (10.0 Staging) — a launcher prefix rebuilt for it | same shape, same result | the flat panel the player reported |

Not a probe artifact: the same method captures `notepad` (menu bar, caret, `Ln 1, Col 1`) and `winecfg`
(410×446), and that patcher run finished its patch phase (`HymnPatch.log`: `patch.inf=211, 0 pending`,
`Up to date.`) with six `msedgewebview2.exe` processes alive — the window is simply empty.

Every "paints / 84 059 colours" line written earlier that day is void — the probe counted the desktop
behind an unmapped 1432×776 decoy window — and those void tables are kept, marked as such, in
`hymnro-webview2-notes.md`. What stands as measured fact is the Gepard line above; the split is the
default because it is what the player actually plays on, not because any measurement separates the two
builds for the patcher.

## Dependencies

**umu-launcher** (`umu-run`; measured on 1.4.4): `sudo apt-get install -y umu-launcher` on distros
that carry it, otherwise
`git clone https://github.com/Open-Wine-Components/umu-launcher && cd umu-launcher && ./setup.sh -p ~/.local`.
The installer looks for `umu-run` and prints exactly this if it is missing.

Host packages the installer needs (it installs what is missing): `curl`, `ca-certificates`, `tar`,
`xz-utils`, `unzip`, `zstd`, `libvulkan1`, `mesa-vulkan-drivers`, plus
`libc6:i386`, `libasound2t64:i386`, `libgnutls30t64:i386`, `libgpg-error0:i386`, `libgcrypt20:i386`,
`libvulkan1:i386`, `mesa-vulkan-drivers:i386`, `libosmesa6:i386`, `libx11-6:i386`, `libgl1:i386`,
`libncurses6:i386` and the native counterparts Proton's Wine links against (`libgnutls30`,
`libgstreamer1.0-0`, `libgstreamer-plugins-base1.0-0`, `libopenal1`, `librtmp1`, `libpcre2-16-0`, …).
When `nvidia-smi` detects an NVIDIA driver, the installer also installs the matching
`libnvidia-gl-<driver-branch>:i386` package required by 32-bit Proton apps.

**The 32-bit Vulkan ICD is not optional.** `HymnRO.exe` and `HymnRO Patcher.exe` are both 32-bit, so
DXVK loads its driver from `/usr/lib/i386-linux-gnu` (`libvulkan_radeon.so`, `libvulkan_lvp.so`, or
NVIDIA's `libGLX_nvidia.so.0` from `libnvidia-gl-<version>:i386`). A 64-bit-only Vulkan stack passes
`vulkaninfo --summary` and still dies at startup with `dxvk::DxvkError`. `run_hymnro.sh --check` prints
both halves: `vulkan 32-bit ICD: …` and, when `vulkan-tools` is installed, `vulkan device: …`.

Inside the prefixes: **nothing else**. No `.NET`, no VC++ redistributables, no winetricks verbs,
no DirectX install — the launcher is self-contained, the client ships its own `D3DX9_43.dll`, and
DXVK comes with the Proton build.

**No Python anywhere.** Nothing that installs, patches, logs in or plays touches it, and `--render-test`
does not either: geometry from `xwininfo`, window state from `xprop`, pixels from the compositor's
screenshot tool, crop and colour count by `ffmpeg` + `od`. The crop is kept at
`~/.local/share/hymnro/logs/render-crop.png` and `--check` names the tool it will measure with, or the
tool that is missing.

The window rectangle is checked against the desktop rectangle from `xwininfo -root` before cropping: this
launcher habitually sits at `-620,-201`, and cropping the desktop beside it would otherwise read as a
painted page (an output placed left of or above the primary one legitimately has negative coordinates, so
only a rectangle that is not fully on the desktop is refused).

Optional: the [ntsync](https://github.com/Etsukara/ntsync) kernel module (`/dev/ntsync`). Where `sudo`
is available the probe packages (`x11-utils` for `xwininfo`/`xprop`, `ffmpeg` for the crop, `vulkan-tools`
for the device test) are installed too, and they can never fail setup. The installer also selects a
screenshot tool for the active session: `grim` on Wayland (unless `grim` or `cosmic-screenshot` is
already available), or ImageMagick's `import` on X11. If no graphical session is detected, or package
installation is unavailable, `--check` reports the missing probe tools. `--skip-probes` leaves the
probe packages and screenshot tool untouched.

## Repository layout

| Path | Purpose |
|---|---|
| `scripts/installer_hymnro_debian.sh` | one-shot setup (packages, **both** runners + their Wine-major check, prefixes, pins, WebView2, config) |
| `scripts/run_hymnro.sh` | daily driver: play / `--ui` / `--setup` / `--patch` / `--client` / `--check` / `--gepard-test` / `--render-test` / `--reset-profile` / `--wine` / `--single` / `--devtools` / `--nvidia` |
| `scripts/run_hymnro_gui.sh` | starts the PyQt6 launcher from source |
| `src/hymnro_launcher.py` | the desktop launcher |
| `packaging/` | `package_appimage.sh` (build), `install_desktop_linux.sh`, the `.desktop` entry |
| `assets/` | images |
| `build/`, `dist/` | build scratch space and output (git-ignored); the AppImage is written to `dist/` |

The installer and the run script are the whole runtime; the launcher only wraps them.

Runtime state (created by the installer, not in this folder):
`~/.local/share/hymnro/{runners,pfx,logs,downloads}` and `~/.config/hymnro/linux.env`.

umu keeps its own state: `~/.local/share/umu` (`steamrt3`, `steamrt4`, `umu-shim`).

## Troubleshooting

| Symptom | Cause / fix |
|---|---|
| launcher window exists but is a flat navy/blank panel | the page is a **local** file (`%TEMP%\HymnROPatcher_Main_Skin\index.html`), so this is not a website failing to load — the window has no content. Measured 2026-12-01: the 900×600 launcher window is `IsViewable` and fully opaque but its pixels are one flat colour (`#153454`, 55-64 distinct colours in 540 000 px) on **both** the Wine 11 and the Wine 10 build, and the patch phase itself runs normally (`HymnPatch.log` advances). Not solved: see [Known limits](#known-limits) |
| `terminate called after throwing an instance of 'dxvk::DxvkError'` — the patcher opens and closes immediately, no window | DXVK got no Vulkan device. `run_hymnro.sh --check` now separates the two causes: `vulkan 32-bit ICD: …` (empty on a fresh install — fix with `sudo apt-get install -y mesa-vulkan-drivers:i386`, or `libnvidia-gl-<version>:i386` on NVIDIA) and `vulkan device: …` (missing driver — check the GPU driver, and the lines above the throw in `~/.local/share/hymnro/logs/patcher.log`). Temporary way past it for the *patcher* only: `PROTON_USE_WINED3D=1 scripts/run_hymnro.sh --ui` (OpenGL path, no Vulkan; honoured by both runners) |
| dialog: `Microsoft.Web.WebView2.Core.WebView2RuntimeNotFoundException` | runtime missing in the **launcher** prefix, or `x86/EBWebView` absent (32-bit launcher). Re-run the installer with `--webview2-dir` |
| `Prefix has an invalid version` | a prefix was opened by a different Proton build — one prefix per build, use `$HYMNRO_STATE/pfx/{client,launcher}` |
| `A debugger has been found running in your system.` then client exits | that build is rejected by Gepard; put the client on GE-Proton 10-22 (`--gepard-test <dir>` to check a candidate) |
| `umu-run not found: install umu-launcher …` | install it (see [Dependencies](#dependencies)) or set `HYMNRO_UMU=/path/to/umu-run` in `~/.config/hymnro/linux.env` |
| nothing captured after pressing Run | the patcher never spawned the client (login failed, or the patch phase is still running); see `~/.local/share/hymnro/logs/patcher.log` and `HymnPatch.log` |
| `{"code":"launcher_outdated"}` from `token.php` | expected for any scripted call — the token only comes from the launcher's own child process |
| modal `C:\windows\system32\reg.exe … Do you want to overwrite it?` windows | fixed: `reg export` now gets `/y` and the target file is removed first. If you see one, you are running an old copy of the installer |
| config error `syntax error near unexpected token '('` | old config file: the WebView2 path contains `(x86)`. Re-run the installer (it now writes the value single-quoted) |
| launcher window partly off-screen / unusable | known: it opens at a negative offset (`@-620,-201`). Drag it down or maximise; the WM ignores programmatic moves |
| typed text appears but symbols are wrong (e.g. `@` → `2`) | reported on this machine with a real keyboard; not yet diagnosed. See [Known limits](#known-limits) |

## Provenance and integrity

| Artifact | Source | sha512 | Size |
|---|---|---|---|
| GE-Proton 10-22 | `github.com/GloriousEggroll/proton-ge-custom/releases/download/GE-Proton10-22/GE-Proton10-22.tar.gz` | `819ae20d…be7d7408` | 513 203 278 B |
| dwproton-11.0-17 | `git.dawn.wine/dawn-winery/dwproton/releases/download/dwproton-11.0-17/dwproton-11.0-17-x86_64.tar.xz` | `4cba612f…f46488a8` | 342 043 716 B |
| dwproton-11.0-16 | `git.dawn.wine/dawn-winery/dwproton/releases/download/dwproton-11.0-16/dwproton-11.0-16-x86_64.tar.xz` | `37fdb1c2…54601ec5` | default patcher build: page paints quickly and the cursor draws on top of it (checked by hand, 2026-12-02) |
| dwproton-11.0-18 | `git.dawn.wine/dawn-winery/dwproton/releases/download/dwproton-11.0-18/dwproton-11.0-18-x86_64.tar.xz` | `0da303b7…b72e9d` | paints with the cursor on top, but takes much longer to appear |
| dwproton-11.0-14 / 11.0-15 | — | — | paint quickly, but the cursor is drawn below the page |
| WebView2 runtime | Microsoft Edge CDN — Evergreen bootstrapper installed under wine — or a copied fixed-version tree | bootstrapper `111d3b45…6710d91d` | 294 302 984 B download, 962 MB installed (`158.0.4370.45`) |
| client archive | `hymnro.com` downloads page; MediaFire mirror, Google Drive mirror (URLs in the installer) | n/a | several GB |

Both Proton checksums are pinned in the installer and verified before extraction.

## Known limits

* **CDP / DevTools route is unavailable.** This app passes its own `AdditionalBrowserArguments`
  (`--noerrdialogs`), so WebView2 ignores `WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS` and the Edge
  policy registry key: no `--remote-debugging-port` listener appears and no `DevToolsActivePort`
  file is written. Verified by reading the browser process argv.
* **Keyboard symbols.** A real-keyboard test landed text in the login field but produced `2` where
  `@` (Shift+2) was intended — reported, not yet reproduced under measurement, not yet worked
  around. Synthetic XTEST keystrokes did not land at all, but that test is inconclusive because the
  launcher window cannot be moved on-screen programmatically here, so no click could focus the field.
* **Gepard trigger is not identified.** The pass/fail line between Wine builds is empirical. It does
  not depend on the launcher stack: running Proton directly or inside umu-launcher's pressure-vessel
  container gives the same verdict (measured both ways, 2026-12-01). A future Wine/Proton update may
  need re-testing: `run_hymnro.sh --gepard-test <dir>`, whose rejection signal is a small window
  titled `gepard.dll` — the *healthy* client window is titled `HymnRO | Gepard Shield 3.0 (build …)`,
  so grepping window titles for "Gepard" alone is not enough.

* **Pixel measurement depends on the session type.** On a Wayland session (COSMIC/Smithay here) the
   game's windows are XWayland windows: `XGetImage` on them returns `BadDrawable`, `COMPOSITE` is not
   advertised, and the X11 root window is empty, so every X11 screen-grab method silently returns a
   blank image. `--render-test` therefore measures through the compositor's own screenshot tool — `grim`
   or `cosmic-screenshot` on Wayland, ImageMagick's `import` under X11 — crops with ffmpeg, and prints `0`
   plus a reason instead of a fake "blank" when no tool answers.
* **The probe picks a window, and the wrong window reads as success.** The patcher puts up a 1432×776
  top-level that stays `IsUnMapped` under COSMIC while its 900×600 page window is `IsViewable`;
  screenshotting the unmapped one's rectangle photographs the desktop and returns ~22 000 colours — a
  confident "it paints" about a page nobody saw. `launcher_window` therefore filters on
  `Map State: IsViewable`, and the saved crop — not the count — is the verdict. Nothing is raised or
  focused before the grab, so a window buried under another one measures the covering pixels: put it
  where you can see it first.
* **Server-side launcher pin.** `token.php` rejects non-launcher clients, so the token handoff
  depends on the patcher keeping the same spawn command line. If the launcher changes its
  client invocation, `run_hymnro.sh` needs its capture pattern updated (it copies the argv verbatim
  today, so only a change in *how the child is spawned* would break it).
* The 3D client under GE-Proton 10-22 uses DXVK; HDR/wayland-native/path of `proton-ge-custom`
  11-series builds is unavailable because Gepard rejects them.
