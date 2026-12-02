#!/usr/bin/env bash
# HymnRO on Debian/Ubuntu - one-shot setup.
#   ./installer_hymnro_debian.sh              drop it into the HymnRO folder and run it,
#                                             or run it anywhere and answer the prompts
#   ./installer_hymnro_debian.sh --dir PATH   game folder (installed or to be created)
#   ./installer_hymnro_debian.sh --download DIR   fetch + extract the client into DIR
#   ./installer_hymnro_debian.sh --webview2-dir DIR
#                       fixed-version WebView2 runtime folder (the one containing
#                       msedgewebview2.exe, i.e. ...\EdgeWebView\Application\<version>)
#   ./installer_hymnro_debian.sh --launcher-runner NAME
#                       Proton build for the patcher only (default dwproton-11.0-17-x86_64)
#   ./installer_hymnro_debian.sh --client-runner NAME
#                       Proton build for the game client only (default GE-Proton10-22); must be
#                       wine 10 or older - the installer reads the wine version inside the runner
#                       and refuses 11 or newer rather than installing a client that cannot run
#   ./installer_hymnro_debian.sh --runner NAME
#                       one build for both stages, still two prefixes. Kept for probing: no single
#                       build does both jobs (see the measurements below)
#   ./installer_hymnro_debian.sh --single     one prefix, no token relay: patcher and client both
#                       run in $HYMNRO_STATE/pfx/client, so one build has to do both jobs - it
#                       forces --client-runner's build onto the patcher and installs the WebView2
#                       runtime into the client prefix too. Not the default, and not known to work
#                       end to end: the patcher page has never painted on a wine 10 build.
#   ./installer_hymnro_debian.sh --skip-probes
#                       install nothing the diagnostics use (x11-utils, ffmpeg, python3, python-xlib,
#                       no venv): run_hymnro.sh --render-test and --gepard-test then cannot run.
#                       Play is unaffected - no Python is needed to patch, log in or run the client.
#   ./installer_hymnro_debian.sh --no-run     set up but do not start the game
#
# What it does, in order:
#   1. refuses non-Debian/Ubuntu systems;
#   2. installs the host packages Proton needs (idempotent); the probe/diagnostic packages are
#      optional and never block setup - without Python --render-test measures with ffmpeg instead;
#   3. finds the game (drag-and-drop case: it is next to this script) or downloads it;
#   4. downloads + sha512-verifies **both** Proton builds and checks each one's wine major
#      against what its stage can run, then creates one prefix per stage;
#   5. puts the WebView2 runtime into the launcher prefix (both prefixes with --single) and pins
#      the Win7 appcompat layer on both executables in both prefixes (Wine bug 58921);
#   6. writes ~/.config/hymnro/linux.env, prints a report, and execs run_hymnro.sh.
#
# Two wine majors, one per stage, measured with run_hymnro.sh --gepard-test / --render-test: gepard
# rejects wine 11+ and late wine 10 for the client, while the patcher's WebView2 page has only ever
# been seen painting on wine 11 - so both builds are installed, one prefix each.
# The patcher ignores WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS and the WebView2 registry policy, so no
# Chromium flag handed from outside reaches the page.
#
# Every Wine process is started by umu-launcher (umu-run, GAMEID=umu-0 so no Steam emulation):
# no Steam client, no Heroic, no Lutris. The Proton tarballs are downloaded and driven by
# this script; umu only picks them up through PROTONPATH.
set -uo pipefail

STATE=${HYMNRO_STATE:-$HOME/.local/share/hymnro}
RUNNERS=$STATE/runners
PFX=$STATE/pfx
LOGS=$STATE/logs
CONF=${HYMNRO_CONF:-$HOME/.config/hymnro/linux.env}
CLIENT_RUNNER=GE-Proton10-22              # gepard rejects wine 11: wine 10 or older only
LAUNCHER_RUNNER=dwproton-11.0-17-x86_64   # the patcher's WebView2 page has only been seen on wine 11
GE_URL=https://github.com/GloriousEggroll/proton-ge-custom/releases/download/GE-Proton10-22
DW_URL=https://git.dawn.wine/dawn-winery/dwproton/releases/download/dwproton-11.0-17/dwproton-11.0-17-x86_64.tar.xz
DW_SHA512=4cba612f9e4ba0cf6c8bcc5349f319d07b19fdf4699180215c73d0ac8ffe59a0d0325713b74d1e5d43af1a52e0fd3f2be8bf404898b90a314847c113f46488a8
GE_SHA512=819ae20da80fb8b3ff77a012c373ff4ae5a9bf9a56f68673601a664e5fbf971cdf348607ecc12c5a471fcc707fa01b4d7b762b803f410450e05c93b6be7d7408
GAME_ZIP_MIRROR=https://www.mediafire.com/file/6o7csbn6jt2gxm1/HymnRO.zip/file
GAME_ZIP_GDRIVE="https://drive.usercontent.google.com/download?id=1VEAr2_biiyEgzgLHpZ8JzGvWxoFnkxkY&export=download&confirm=t"
WV2_EVERGREEN=https://go.microsoft.com/fwlink/p/?linkid=2124701
SUDO=""
RUN_AT_END=1
RELAY=1                             # 0 = --single: one prefix (client), patcher and client together
SKIP_PROBES=0                     # 1 = install no probe/diagnostic packages, no venv
GAMEDIR=""
WV2_SRC=""
DOWNLOAD_DIR=""

say()  { printf '\n\033[1m== %s\033[0m\n' "$*"; }
ok()   { printf '  ok    %s\n' "$*"; }
bad()  { printf '  FAIL  %s\n' "$*"; }
note() { printf '  ..    %s\n' "$*"; }
die()  { printf '\nERROR: %s\n' "$*" >&2; exit 1; }

ask() { # ask <prompt> <default> - the question and the echoed answer go to **stderr**, stdout
# carries only the reply: inside $(ask …) stdout is captured, and printing the prompt there made the
# question invisible (and the reply unparseable). A default is shown in brackets, $HOME collapsed to
# ~, and empty input takes it.
  local reply hint="" d
  if [ -n "$2" ]; then d=$2; [ "${d#"$HOME"}" != "$d" ] && d="~${d#"$HOME"}"; hint=" [$d]"; fi
  printf '  %s%s: ' "$1" "$hint" >&2
  IFS= read -r reply || reply=""
  [ -n "$reply" ] || reply=$2
  printf '%s\n' "$reply" >&2
  printf '%s' "$reply"
}
ask_yn() { # ask_yn <question> <default y|n> - "[Y/n]" / "[y/N]": the capital is the default. Replies
# are accepted case-insensitively (y/Y/yes), anything else re-prompts instead of guessing.
  local hint d=${2:-y} reply
  case $d in y) hint='Y/n' ;; *) hint='y/N' ;; esac
  while :; do
    printf '  %s [%s]: ' "$1" "$hint" >&2
    IFS= read -r reply || reply=""
    case ${reply,,} in
      y|yes) reply=y; break ;;
      n|no)  reply=n; break ;;
      '')    reply=$d; break ;;
      *)     printf '  ?? "%s" is not y or n\n' "$reply" >&2 ;;
    esac
  done
  printf '%s\n' "$reply" >&2
  printf '%s' "$reply"
}

# ------------------------------------------------------------------ arguments
while [ $# -gt 0 ]; do
  case "$1" in
    --dir)      GAMEDIR=$2; shift 2 ;;
    --download) DOWNLOAD_DIR=$2; shift 2 ;;
    --webview2-dir) WV2_SRC=$2; shift 2 ;;
    --launcher-runner) LAUNCHER_RUNNER=$2; shift 2 ;;
    --client-runner)   CLIENT_RUNNER=$2; shift 2 ;;
    --runner)   CLIENT_RUNNER=$2; LAUNCHER_RUNNER=$2; shift 2 ;;
    --single)   RELAY=0; shift ;;
    --skip-probes) SKIP_PROBES=1; shift ;;
    --no-run)   RUN_AT_END=0; shift ;;
    -h|--help)  awk 'NR>1 { if (!/^#/) exit; sub(/^# ?/, ""); print }' "$0"; exit 0 ;;
    *) die "unknown option $1 (try --help)" ;;
  esac
done

# --single runs the patcher in the client prefix, so one build has to serve both stages and the
# client's rule (wine 10 or older, gepard) is the binding one. Say it out loud if --launcher-runner
# asked for something else instead of quietly dropping a 1.6 GB runner.
if [ "$RELAY" = 0 ] && [ "$LAUNCHER_RUNNER" != "$CLIENT_RUNNER" ]; then
  note "--single: the patcher runs in the client prefix, so --launcher-runner $LAUNCHER_RUNNER is"
  note "  dropped; both stages use $CLIENT_RUNNER"
fi
[ "$RELAY" = 0 ] && LAUNCHER_RUNNER=$CLIENT_RUNNER

# ------------------------------------------------------------------ platform
say "1/6  platform"
[ "$(id -u)" != 0 ] || die "run as your normal user (sudo is used where needed)"
[ -r /etc/os-release ] || die "/etc/os-release missing - not a Debian-family system"
. /etc/os-release
case " ${ID:-} ${ID_LIKE:-} " in
  *debian*|*ubuntu*|*pop*) ok "$(printf '%s' "${PRETTY_NAME:-Debian}")" ;;
  *) die "${PRETTY_NAME:-unknown distro} is not Debian-family; this script only handles apt systems" ;;
esac
command -v apt-get >/dev/null || die "apt-get not found"
if [ -t 0 ] || sudo -n true 2>/dev/null; then
  SUDO=sudo
else
  SUDO=""
  note "no interactive terminal and no passwordless sudo: anything missing must be installed by hand"
fi

# ------------------------------------------------------------------ packages
say "2/6  host packages"
PKGS_MIN=(curl ca-certificates tar xz-utils unzip zstd libvulkan1 mesa-vulkan-drivers)
MISSING=()
for p in "${PKGS_MIN[@]}"; do
  dpkg-query -W -f='${Status}' "$p" 2>/dev/null | grep -q 'install ok installed' || MISSING+=("$p")
done
if [ ${#MISSING[@]} -eq 0 ]; then
  ok "curl, ca-certificates, tar, xz-utils, unzip, zstd, libvulkan1, mesa-vulkan-drivers present"
else
  if [ -z "$SUDO" ]; then
    printf '  run this yourself, then re-run the installer:\n    sudo apt-get install -y --no-install-recommends %s\n' "${MISSING[*]}"
    die "missing host packages"
  fi
  note "installing: ${MISSING[*]}"
  $SUDO apt-get update -qq || die "apt-get update failed"
  $SUDO apt-get install -y --no-install-recommends "${MISSING[@]}" || die "package install failed"
fi
# Proton's wine links against a handful of system libraries; a bare Debian image lacks
# some of them, and the 32-bit HymnRO client + patcher need i386 multiarch.
MULTI=(libgnutls30 libgpg-error0 libgcrypt20 libgstreamer1.0-0 libgstreamer-plugins-base1.0-0
       libosmesa6 libopenal1 librtmp1 libncurses6 libpcre2-16-0)
if ! dpkg --print-foreign-architectures | grep -qx i386; then
  note "enabling i386 multiarch (the client and patcher are 32-bit)"
  $SUDO dpkg --add-architecture i386 && $SUDO apt-get update -qq
fi
I386=(libc6:i386 libasound2t64:i386 libgnutls30t64:i386 libgpg-error0:i386 libgcrypt20:i386
      libvulkan1:i386 libosmesa6:i386 libx11-6:i386 libgl1:i386 libncurses6:i386)
for p in "${MULTI[@]}" "${I386[@]}"; do
  dpkg-query -W -f='${Status}' "$p" 2>/dev/null | grep -q 'install ok installed' ||
    $SUDO apt-get install -y --no-install-recommends "$p" >/dev/null 2>&1 ||
    note "$p not installable (package name differs on this release) - continuing"
done
if [ -e /dev/ntsync ]; then ok "/dev/ntsync present"; else note "/dev/ntsync absent (esync/fsync are used instead; optional)"; fi
if command -v vulkaninfo >/dev/null 2>&1; then
  vulkaninfo --summary >/dev/null 2>&1 && ok "Vulkan driver answers" || bad "Vulkan present but no device - check GPU driver"
else
  note "vulkan-tools not installed; skipping driver probe (install vulkan-tools to check)"
fi
# Probe/diagnostic packages only: nothing that patches, logs in or plays needs them, so nothing here
# can stop setup, and --render-test falls back to ffmpeg + coreutils when there is no python3.
PROBE_PKGS=(x11-utils ffmpeg)
PY_PKGS=(python3 python3-xlib python3-venv)
if [ "$SKIP_PROBES" = 1 ]; then
  note "--skip-probes: nothing probe-related is installed by this run - --render-test (and --gepard-test if xwininfo is absent) cannot work; play is unaffected"
  PROBE_NOTE="skipped (--skip-probes)"
else
  if [ -n "$SUDO" ]; then
    for p in "${PROBE_PKGS[@]}"; do
      dpkg-query -W -f='${Status}' "$p" 2>/dev/null | grep -q 'install ok installed' ||
        $SUDO apt-get install -y --no-install-recommends "$p" >/dev/null 2>&1 ||
        note "$p not installable (package name differs on this release) - continuing"
    done
    # apt may be offline or the pocket may not carry these: python is a convenience here, so this
    # loop has no MISSING list and no die - the ffmpeg path in run_hymnro.sh covers it.
    for p in "${PY_PKGS[@]}"; do
      dpkg-query -W -f='${Status}' "$p" 2>/dev/null | grep -q 'install ok installed' ||
        $SUDO apt-get install -y --no-install-recommends "$p" >/dev/null 2>&1 ||
        note "$p not installable - --render-test will use the ffmpeg + coreutils count"
    done
  else
    printf '  the probes need these (play does not); install them by hand:\n    sudo apt-get install -y --no-install-recommends %s\n' "${PROBE_PKGS[*]}"
    note "python3 + python3-xlib are optional even for the probes: --render-test counts pixels with ffmpeg + coreutils when Python is missing"
  fi
  XV=$STATE/xvenv
  if ! command -v python3 >/dev/null 2>&1; then
    note "no python3: --render-test measures with ffmpeg + coreutils instead of wingrab.py - it still works, it just cannot raise the window first"
  elif python3 -c 'import Xlib' 2>/dev/null; then
    ok "python-xlib present (system python): wingrab.py raises the window before measuring"
  elif [ -x "$XV/bin/python" ] && "$XV/bin/python" -c 'import Xlib' 2>/dev/null; then
    ok "python-xlib present in $XV: wingrab.py raises the window before measuring"
  elif python3 -m venv -h >/dev/null 2>&1; then
    # Debian splits venv out of python3 (python3-venv, tried above); the run script looks in
    # $STATE/xvenv as well as in system python, so a venv needs no root and no distro package.
    note "no python-xlib: building $XV (python3 -m venv + pip install python-xlib) ..."
    python3 -m venv "$XV" >/dev/null 2>&1 && "$XV/bin/pip" install -q python-xlib >/dev/null 2>&1 &&
      ok "python-xlib installed in $XV" ||
      note "python-xlib unavailable: --render-test falls back to the ffmpeg + coreutils count"
  else
    note "python3 cannot make a venv (apt-get install python3-venv): --render-test uses the ffmpeg + coreutils count"
  fi
  for t in xwininfo xprop ffmpeg; do
    command -v "$t" >/dev/null 2>&1 ||
      note "$t missing - the probes need it (x11-utils gives xwininfo + xprop; ffmpeg crops the screenshot)"
  done
  # On a Wayland session the pixels have to come from the compositor: XGetImage on an XWayland window
  # returns BadDrawable, so with no screenshot tool no probe can measure anything (ffmpeg cannot grab).
  if [ -n "${WAYLAND_DISPLAY:-}" ] &&
     ! { command -v cosmic-screenshot >/dev/null 2>&1 || command -v grim >/dev/null 2>&1; }; then
    note "Wayland session with no cosmic-screenshot/grim: --render-test reports UNTESTED (it cannot measure)"
  fi
  # report the same choice run_hymnro.sh will make: system python first, then the venv, and
  # python-xlib only decides whether wingrab.py can raise the window first.
  pc='' px=''
  for c in python3 "$XV/bin/python"; do
    { command -v "$c" >/dev/null 2>&1 || [ -x "$c" ]; } || continue
    pc=$c
    "$c" -c 'import Xlib' 2>/dev/null && { px=1; break; }
  done
  if [ -n "$pc" ] && [ -f "$(dirname "$(realpath "$0")")/wingrab.py" ]; then
    PROBE_NOTE="wingrab.py via $pc$([ -n "$px" ] && echo ' + python-xlib' || echo ', no python-xlib')"
  elif command -v ffmpeg >/dev/null 2>&1; then
    PROBE_NOTE='ffmpeg + coreutils colour count (no Python)'
  else
    PROBE_NOTE='cannot measure pixels (no ffmpeg)'
  fi
fi

# umu-launcher is the only thing that starts Wine here.
UMU=${HYMNRO_UMU:-}
if [ -z "$UMU" ]; then
  for c in umu-run "$HOME/.local/bin/umu-run" /usr/local/bin/umu-run; do
    if command -v "$c" >/dev/null 2>&1 || [ -x "$c" ]; then UMU=$c; break; fi
  done
fi
if [ -z "$UMU" ] && [ -n "$SUDO" ]; then
  note "installing umu-launcher from apt"
  $SUDO apt-get install -y --no-install-recommends umu-launcher >/dev/null 2>&1 || true
  command -v umu-run >/dev/null 2>&1 && UMU=$(command -v umu-run)
fi
if [ -z "$UMU" ]; then
  printf '  umu-launcher is required. Either\n    sudo apt-get install -y umu-launcher\n  or\n    git clone https://github.com/Open-Wine-Components/umu-launcher\n    cd umu-launcher && ./setup.sh -p ~/.local\n  then re-run this installer, or point HYMNRO_UMU at an existing umu-run\n'
  die "umu-run not found"
fi
ok "umu-run $UMU"

# ------------------------------------------------------------------ game folder
say "3/6  game files"
here=$(cd "$(dirname "$0")" && pwd)
looks_installed() {
  [ -f "$1/HymnRO.exe" ] && [ -f "$1/HymnRO Patcher.exe" ]
}

# Usual layout: these scripts sit one level above the client folder - picked up without prompting.
if [ -z "$GAMEDIR" ] && [ -z "$DOWNLOAD_DIR" ] && ! looks_installed "$here"; then
  for d in "$here"/*/; do
    b=${d%/}; b=${b##*/}
    case "$b" in .*|Prefixes|prefixes|runtimes|downloads|logs) continue ;; esac
    if looks_installed "${d%/}"; then GAMEDIR=${d%/}; break; fi
  done
fi
download_client() { # download_client <dest-dir> - fetch (or reuse) and unpack the client archive
  GAMEDIR=$1
  mkdir -p "$GAMEDIR" || die "cannot create $GAMEDIR"
  zip=$STATE/downloads/HymnRO.zip
  mkdir -p "$(dirname "$zip")"
  note "official page: https://hymnro.com/?module=pages&action=content&path=downloads"
  got=0
  if [ -s "$zip" ] && [ "$(head -c 2 "$zip")" = 'PK' ]; then
    ok "reusing the archive already in $zip ($(stat -c %s "$zip") bytes)"
    got=1
  fi
  for url in "$GAME_ZIP_MIRROR" "$GAME_ZIP_GDRIVE"; do
    [ $got = 1 ] && break
    note "trying ${url%%\?*} ..."
    if curl -fL --retry 2 -m 7200 --progress-bar -o "$zip" "$url" && [ -s "$zip" ] &&
       [ "$(head -c 2 "$zip")" = 'PK' ]; then got=1; break; fi
    note "that source gave no usable zip"
    rm -f "$zip"
  done
  if [ $got = 0 ]; then
    note "automated download failed - fetch it in a browser from the page above, or"
    printf '        %s\n' "https://drive.google.com/file/d/1VEAr2_biiyEgzgLHpZ8JzGvWxoFnkxkY/view"
    printf '        then re-run: %s --dir <folder you extracted it into>\n' "$0"
    die "client download failed"
  fi
  note "unzipping into $GAMEDIR (this is the whole client, several GB)"
  # unzip's exit status 1 means "warnings", and this archive always warns: a dozen entries carry
  # Korean CP949 names whose local-header spelling differs from the central directory, and unzip
  # keeps the central spelling. Everything still extracts, so only >=2 is a real failure.
  unzip -q -o "$zip" -d "$GAMEDIR"; rc=$?
  [ $rc -le 1 ] || die "unzip failed with exit $rc - is the file a complete zip?"
  [ $rc = 1 ] && note "unzip warnings (CP949 names in the archive) - extraction continued"
  # the archive holds a top-level HymnRO/ folder, so the client usually lands one level deeper
  looks_installed "$GAMEDIR" ||
    GAMEDIR=$(find "$GAMEDIR" -maxdepth 3 -name 'HymnRO Patcher.exe' -printf '%h\n' -quit 2>/dev/null | head -1)
  looks_installed "$GAMEDIR" || die "extracted tree has no HymnRO.exe / HymnRO Patcher.exe"
  ok "game at $GAMEDIR"
  note "that archive is a snapshot, not necessarily the newest build: run run_hymnro.sh --patch"
  note "once so the client updates itself (your working install is a newer build than this zip)"
  note "archive kept at $zip - delete it to reclaim $(du -h "$zip" | cut -f1)"
}
if [ -n "$DOWNLOAD_DIR" ]; then
  download_client "$DOWNLOAD_DIR"
elif [ -z "$GAMEDIR" ] && looks_installed "$here"; then
  GAMEDIR=$here
  ok "detected HymnRO.exe + HymnRO Patcher.exe next to this script: $GAMEDIR"
elif [ -n "$GAMEDIR" ] && looks_installed "$GAMEDIR"; then
  ok "using $GAMEDIR"
else
  installed=$(ask_yn "Is HymnRO already installed?" y)
  case "$installed" in
    y)
      until { GAMEDIR=$(ask "Install folder (needs HymnRO.exe and 'HymnRO Patcher.exe')" "")
              looks_installed "$GAMEDIR"; }; do
        [ -n "$GAMEDIR" ] || continue
        if [ -f "$GAMEDIR/HymnRO.exe" ] && [ ! -f "$GAMEDIR/HymnRO Patcher.exe" ]; then
          bad "$GAMEDIR has HymnRO.exe but no 'HymnRO Patcher.exe' - that file is the launcher+updater added by the 2026-11-25 patch. Let it patch once (run_hymnro.sh --patch) and re-run."
        else
          bad "'$GAMEDIR' has no HymnRO.exe / HymnRO Patcher.exe"
        fi
      done
      ok "using $GAMEDIR" ;;
    n)
      dest=$(ask "Download the client into which folder" "$HOME/Games/HymnRO")
      download_client "$dest" ;;
  esac
fi
GAMEDIR=$(realpath "$GAMEDIR")

# ------------------------------------------------------------------ runners
say "4/6  Proton builds"
mkdir -p "$RUNNERS" "$PFX" "$LOGS"
fetch_runner() { # fetch_runner <name> <url> <sha512 or ''>
  local name=$1 url=$2 sha=$3 target
  if [ -x "$RUNNERS/$name/proton" ]; then ok "$name already installed"; return 0; fi
  case "$url" in
    *.xz)  target=$RUNNERS/$name.tar.xz ;;
    *.zst) target=$RUNNERS/$name.tar.zst ;;
    *)     target=$RUNNERS/$name.tar.gz ;;
  esac
  if [ -s "$target" ]; then
    note "$name archive already downloaded"
  else
    note "downloading $name ..."
    curl -fsSL --retry 3 -m 3600 -o "$target.part" "$url" && mv "$target.part" "$target" ||
      { rm -f "$target.part"; bad "download failed: $url"; return 1; }
  fi
  if [ -n "$sha" ]; then
    printf '%s  %s\n' "$sha" "$target" | sha512sum -c - >/dev/null ||
      { bad "$name checksum mismatch"; return 1; }
    ok "$name sha512 verified"
  else
    note "$name: fetching upstream sha512sum"
    if curl -fsSL -m 60 -o "$target.sha512" "${url}.sha512sum" 2>/dev/null ||
       curl -fsSL -m 60 -o "$target.sha512" "${url}.sha512sum.txt" 2>/dev/null ||
       curl -fsSL -m 60 -o "$target.sha512" "${url%.*}.sha512sum" 2>/dev/null; then
      (cd "$(dirname "$target")" && sha512sum -c "$(basename "$target").sha512" >/dev/null) &&
        ok "$name sha512 verified" || bad "$name checksum could not be verified"
    else
      note "$name: no sha512sum asset; size $(stat -c %s "$target") bytes"
    fi
  fi
  note "extracting $name (about 1.6 GB unpacked)"
  case "$target" in
    *.xz)  tar -xf "$target" -C "$RUNNERS" ;;
    *.zst) tar --zstd -xf "$target" -C "$RUNNERS" ;;
    *)     tar -xzf "$target" -C "$RUNNERS" ;;
  esac || return 1
  [ -x "$RUNNERS/$name/proton" ] || return 1
  ok "$name installed"
}
runner_spec() { # runner_spec <name> -> "<url> [sha512]": where a build is published
  local v
  case "$1" in
    GE-Proton10-22)          printf '%s %s\n' "$GE_URL/GE-Proton10-22.tar.gz" "$GE_SHA512" ;;
    dwproton-11.0-17-x86_64) printf '%s %s\n' "$DW_URL" "$DW_SHA512" ;;
    dwproton-*-x86_64)       v=${1%-x86_64}
      printf '%s/%s/%s.tar.xz\n' "https://git.dawn.wine/dawn-winery/dwproton/releases/download/$v" "$1" ;;
    GE-Proton*)              printf '%s/%s/%s.tar.gz\n' \
      "https://github.com/GloriousEggroll/proton-ge-custom/releases/download/$1" "$1" "$1" ;;
    *) return 1 ;;
  esac
}
seen=""
for r in "$CLIENT_RUNNER" "$LAUNCHER_RUNNER"; do
  case " $seen " in *" $r "*) continue ;; esac        # single-runner mode: fetch it once
  seen="$seen $r"
  spec=$(runner_spec "$r") ||
    die "no download known for '$r' - use a GE-Proton*/dwproton-* build name, or put it in $RUNNERS yourself"
  fetch_runner "$r" ${spec% *} ${spec#* } || die "could not install $r"
  printf '  %-26s %s\n' "$r" "$("$RUNNERS/$r/files/bin/wine" --version 2>&1 | head -1)"
done

# The wine major actually inside each runner, not the name: GE-Proton 10-34 is "10" and gepard still
# rejects it, and no name pattern recognises Proton-CachyOS. gepard rejects wine 11+ for the client,
# the patcher page has only been seen on wine 11 - both facts are in the header.
wine_major() { # wine_major <runner-name> -> major version of the wine inside that runner
  local w v=''
  for w in "$RUNNERS/$1/files/bin/wine" "$RUNNERS/$1/files/wine/bin/wine" \
           "$RUNNERS/$1/files/lib/wine/wine"; do
    [ -x "$w" ] && { v=$("$w" --version 2>/dev/null | head -1); break; }
  done
  v=${v#wine-}; printf '%s' "${v%%[!0-9]*}"
}
cmaj=$(wine_major "$CLIENT_RUNNER"); lmaj=$(wine_major "$LAUNCHER_RUNNER")
[ -n "$cmaj" ] ||
  die "no wine version readable in $RUNNERS/$CLIENT_RUNNER - that runner is incomplete: rm -rf it and re-run (the archive is kept in $STATE/runners)"
if [ "${cmaj:-0}" -ge 11 ]; then
  bad "$CLIENT_RUNNER is wine $cmaj: gepard.dll answers \"A debugger has been found running in"
  bad "your system.\" ~8 s after HymnRO.exe starts, and the client dies. The client half is fixed:"
  printf '        ./installer_hymnro_debian.sh --client-runner GE-Proton10-22   the verified default\n'
  printf '        ./run_hymnro.sh --gepard-test <proton-dir>                    test another build first\n'
  die "the client build has to be wine 10 or older"
fi
ok "client  $CLIENT_RUNNER = wine $cmaj (gepard accepts wine 10 and older)"
ok "patcher $LAUNCHER_RUNNER = wine $lmaj"
if [ "${lmaj:-0}" -le 10 ]; then
  note "the patcher's WebView2 page has only ever been seen to paint on a wine 11 build; on wine 10"
  note "  the window stayed the flat navy panel. Setup finishes anyway - look at the login page with"
  note "  ./run_hymnro.sh --ui  before trusting it, and see run_hymnro.sh --reset-profile if it stays flat."
fi

# ------------------------------------------------------- prefixes + webview2
say "5/6  prefixes, WebView2, appcompat pins"
# Under umu, WINEPREFIX = STEAM_COMPAT_DATA_PATH makes that directory the prefix itself, and the
# registry commands go through umu-run as well because it passes the child's stdout back.
realpfx() { # realpfx <prefix-root>
  if [ -d "$1/drive_c" ] && [ -f "$1/system.reg" ]; then printf '%s' "$1"
  elif [ -d "$1/pfx/drive_c" ]; then printf '%s/pfx' "$1"
  else printf '%s' "$1"; fi
}
umu_run() { # umu_run <runner> <prefix-root> <verb> <args...>
  local runner=$1 prefix=$2 verb=$3; shift 3
  ( cd "$GAMEDIR" && WINEPREFIX=$prefix STEAM_COMPAT_DATA_PATH=$prefix \
      STEAM_COMPAT_CLIENT_INSTALL_PATH=$HOME/.local/share/Steam \
      PROTONPATH=$RUNNERS/$runner GAMEID=umu-0 PROTON_VERB=$verb \
      WINEDLLOVERRIDES=winemenubuilder.exe=d LD_PRELOAD= PROTON_USE_XALIA=0 WINEDEBUG=-all \
      "$UMU" "$@" )
}
pfx_run() { # pfx_run <runner> <prefix-root> <args...> - GUI launch, output is not read
  local runner=$1 prefix=$2; shift 2
  umu_run "$runner" "$prefix" waitforexitandrun "$@"
}
wine_run() { # wine_run <runner> <prefix-root> <args...> - reg/file commands, output readable
  local runner=$1 prefix=$2; shift 2
  umu_run "$runner" "$prefix" run "$@"
}
wine_at() { # wine_at <runner> <real-prefix> <args...> - raw wine, for foreign prefixes
  local runner=$1 prefix=$2; shift 2
  ( cd "$GAMEDIR" && WINEPREFIX=$prefix \
      WINEDLLOVERRIDES=winemenubuilder.exe=d LD_PRELOAD= WINEDEBUG=-all \
      "$RUNNERS/$runner/files/bin/wine" "$@" 2>/dev/null )
}
make_prefix() { # make_prefix <runner> <prefix>
  local runner=$1 prefix=$2 lf
  if [ -f "$(realpfx "$prefix")/user.reg" ]; then
    ok "prefix $prefix exists ($(cat "$prefix/version" 2>/dev/null))"; return 0
  fi
  note "creating $prefix with $runner (~1 min) ..."
  lf=$LOGS/pfx-$(basename "$prefix")-$runner.log   # per prefix: --single gives both the same runner
  mkdir -p "$prefix"
  umu_run "$runner" "$prefix" run cmd /c ver > "$lf" 2>&1 ||
    { tail -5 "$lf"; die "prefix creation failed with $runner"; }
  [ -f "$(realpfx "$prefix")/user.reg" ] ||
    { tail -5 "$lf"; die "$runner created no prefix at $(realpfx "$prefix")"; }
  ok "prefix $prefix ($(cat "$prefix/version" 2>/dev/null))"
}
make_prefix "$CLIENT_RUNNER" "$PFX/client"
make_prefix "$LAUNCHER_RUNNER" "$PFX/launcher"

# Win7 appcompat layer on both executables: WebView2 misbehaves at Win 8.1+ (Wine bug 58921).
wpath() { printf 'Z:%s' "$(printf '%s' "$1" | sed 's#/#\\#g')"; }   # host path -> wine Z: path
LAYERS='HKCU\Software\Microsoft\Windows NT\CurrentVersion\AppCompatFlags\Layers'
for pair in "client:$CLIENT_RUNNER" "launcher:$LAUNCHER_RUNNER"; do
  p=$PFX/${pair%%:*}; r=${pair#*:}
  for exe in 'HymnRO Patcher.exe' 'HymnRO.exe'; do
    wine_run "$r" "$p" reg add "$LAYERS" /v "$(wpath "$GAMEDIR/$exe")" /t REG_SZ /d '~ WIN7SP1' /f >/dev/null
  done
  n=$(wine_run "$r" "$p" reg query "$LAYERS" | grep -ac WIN7SP1)
  [ "${n:-0}" -ge 2 ] && ok "$p: $n WIN7SP1 pins ($r)" ||
    bad "$p: appcompat pins missing (${n:-0})"
done

# WebView2 runtime. The launcher prefix always needs a complete tree; with --single the patcher
# starts in the client prefix, so that one needs one too (run_hymnro.sh --check validates the
# configured HYMNRO_WV2_FOLDER against the prefix the patcher actually runs in).
WV2_REL='drive_c/Program Files (x86)/Microsoft/EdgeWebView/Application'
WV2_KEYS=('HKLM\Software\WOW6432Node\Microsoft\EdgeUpdate'
          'HKLM\Software\Microsoft\EdgeUpdate'
          'HKLM\Software\Classes\WOW6432Node\CLSID\{daa52b27-8897-50af-ada5-c6c71bb64e17}'
          'HKLM\Software\Classes\CLSID\{daa52b27-8897-50af-ada5-c6c71bb64e17}')
WV2_PREFIXES=("$PFX/launcher")
[ "$RELAY" = 0 ] && WV2_PREFIXES+=("$PFX/client")
find_wv2() { # newest usable runtime tree in any local prefix (x86 EBWebView: the patcher is 32-bit)
  find "$HOME" -maxdepth 9 -type f \
        -path '*Microsoft/EdgeWebView/Application/*/EBWebView/x86/EmbeddedBrowserWebView.dll' \
        -printf '%h\n' 2>/dev/null | sed 's#/EBWebView/x86$##' | sort -V | tail -1
}
wv2_pick() { # wv2_pick <Application-dir> -> newest complete version folder, or nothing.
# That directory also holds "SetupMetrics" (the bootstrapper's telemetry, not a runtime) and
# `sort -V` puts it *after* the versions, so "ls | sort -V | tail -1" used to pick it and the config
# ended up pointing the launcher at a folder with no msedgewebview2.exe.
  local v
  for v in $(ls "$1" 2>/dev/null | grep -E '^[0-9]+(\.[0-9]+)+$' | sort -V -r); do
    if [ -f "$1/$v/msedgewebview2.exe" ] && [ -f "$1/$v/EBWebView/x86/EmbeddedBrowserWebView.dll" ]; then
      printf '%s/%s' "$1" "$v"; return 0
    fi
  done
  return 1
}
wv2_regmirror() { # wv2_regmirror <runner> <src-prefix> <dst-prefix> <cache-tag>
# An installer-style (Evergreen) runtime is located by registry lookup as well as by
# WEBVIEW2_BROWSER_EXECUTABLE_FOLDER, and the keys live in the prefix that installed it, so filling
# a second prefix mirrors them from the first. A fixed-version folder needs no keys at all (measured
# 2026-12-01: a brand-new prefix + the folder + the env var painted), so a non-prefix source is fine.
  local runner=$1 src dst=$3 tag=$4 key f got=0 i=0
  src=$(realpfx "$2")
  [ -f "$src/system.reg" ] ||
    { note "  $2 is not a wine prefix - no EdgeUpdate/CLSID keys to mirror (env var route)"; return 0; }
  for key in "${WV2_KEYS[@]}"; do
    i=$((i + 1)); f=$STATE/wv2-$tag-$i.reg
    [ -s "$f" ] || { rm -f "$f"; wine_at "$runner" "$src" reg export "$key" "$(wpath "$f")" /y >/dev/null; }
    if [ -s "$f" ]; then
      wine_run "$runner" "$dst" regedit "$(wpath "$f")" >/dev/null &&
        { ok "  $key"; got=$((got + 1)); } || bad "  $key: import failed"
    else
      note "  $key: not present in $src (older prefixes may not have it)"
    fi
  done
  [ $got -gt 0 ] || bad "no EdgeUpdate/CLSID keys found in $src"
}
wv2_fill() { # wv2_fill <runner> <prefix-root> <src-tree> - copy a runtime tree in, mirror its keys
  local runner=$1 pfx=$2 src=$3 ver dst got
  ver=$(basename "$3")
  dst=$(realpfx "$pfx")/$WV2_REL
  got=$(wv2_pick "$dst") && { ok "$pfx already has WebView2 $(basename "$got")"; return 0; }
  note "installing WebView2 $ver in $pfx (~1 GB) ..."
  mkdir -p "$dst" && cp -a "$src" "$dst/$ver" || { bad "copy into $dst failed"; return 1; }
  wv2_pick "$dst" >/dev/null || { bad "$dst/$ver has no msedgewebview2.exe + EBWebView/x86"; return 1; }
  ok "$pfx has WebView2 $ver"
  wv2_regmirror "$runner" "$(printf '%s' "$src" | sed 's#/drive_c/.*##')" "$pfx" "into-$(basename "$pfx")"
}
WV2_DST=$(realpfx "${WV2_PREFIXES[0]}")/$WV2_REL
WV2_DIR=""
if WV2_DIR=$(wv2_pick "$WV2_DST"); then
  ok "${WV2_PREFIXES[0]} already has WebView2 $(basename "$WV2_DIR")"
else
  [ -n "$WV2_SRC" ] || WV2_SRC=$(find_wv2)
  if [ -n "$WV2_SRC" ] && [ -f "$WV2_SRC/msedgewebview2.exe" ]; then
    ver=$(basename "$WV2_SRC")
    note "copying WebView2 $ver from $WV2_SRC (~1 GB) ..."
    mkdir -p "$WV2_DST"
    cp -a "$WV2_SRC" "$WV2_DST/$ver"
    WV2_DIR=$(wv2_pick "$WV2_DST") && ok "copied $ver" ||
      bad "copied $ver but it has no msedgewebview2.exe + EBWebView/x86"
    wv2_regmirror "$LAUNCHER_RUNNER" "$(printf '%s' "$WV2_SRC" | sed 's#/drive_c/.*##')" \
      "${WV2_PREFIXES[0]}" "src"
  else
    note "no local WebView2 runtime found; trying Microsoft's Evergreen bootstrapper under wine"
    mkdir -p "$STATE/cache"
    boot=$STATE/cache/MicrosoftEdgeWebView2RuntimeInstallerX64.exe
    [ -s "$boot" ] || curl -fL -A 'Mozilla/5.0' -m 3600 -o "$boot" "$WV2_EVERGREEN"
    pfx_run "$LAUNCHER_RUNNER" "${WV2_PREFIXES[0]}" "$(wpath "$boot")" /silent /install > "$LOGS/webview2-boot.log" 2>&1
    if WV2_DIR=$(wv2_pick "$WV2_DST"); then
      ok "installed $(basename "$WV2_DIR") with the Evergreen bootstrapper"
    else
      bad "the Evergreen bootstrapper left no complete version folder in $WV2_DST"
      note "get the fixed-version runtime from"
      note "  https://developer.microsoft.com/en-us/microsoft-edge/webview2/  (WebView2 Runtime - Fixed Version, x64)"
      note "extract it (7z x MicrosoftEdgeWebView2RuntimeInstallerX64.exe), find the folder holding"
      note "  msedgewebview2.exe, then re-run:  $0 --webview2-dir <that folder>"
      die "WebView2 runtime missing: the launcher page cannot load without it"
    fi
  fi
fi
WV2_WIN="C:\\Program Files (x86)\\Microsoft\\EdgeWebView\\Application\\$(basename "${WV2_DIR:-none}")"
if [ -n "$WV2_DIR" ] && [ -f "$WV2_DIR/msedgewebview2.exe" ] &&
   [ -f "$WV2_DIR/EBWebView/x86/EmbeddedBrowserWebView.dll" ]; then
  ok "WebView2 ready: $WV2_WIN"
  note "         x86 EBWebView $(stat -c %s "$WV2_DIR/EBWebView/x86/EmbeddedBrowserWebView.dll") B, x64 $(stat -c %s "$WV2_DIR/EBWebView/x64/EmbeddedBrowserWebView.dll" 2>/dev/null || echo '-') B"
else
  bad "no usable WebView2 runtime: ${WV2_DIR:-nothing} lacks msedgewebview2.exe or EBWebView/x86/EmbeddedBrowserWebView.dll"
  die "the launcher page cannot load without a complete runtime - see the fixed-version route above"
fi
# --single: the client prefix carries the patcher too. Copying the tree beats running the 294 MB
# bootstrapper a second time, and the registry keys come from the prefix that now holds them.
for p in "${WV2_PREFIXES[@]:1}"; do
  wv2_fill "$CLIENT_RUNNER" "$p" "$WV2_DIR" || die "WebView2 runtime missing in $p: --single cannot run the patcher there"
done

# ------------------------------------------------------------------ config + go
say "6/6  config"
mkdir -p "$(dirname "$CONF")"
cat > "$CONF" <<EOF
# written by installer_hymnro_debian.sh on $(date -Is)
# patcher $LAUNCHER_RUNNER, client $CLIENT_RUNNER, HYMNRO_RELAY=$RELAY (0 = one prefix, no token relay)
HYMNRO_GAME=$GAMEDIR
HYMNRO_STATE=$STATE
HYMNRO_CLIENT_RUNNER=$RUNNERS/$CLIENT_RUNNER
HYMNRO_LAUNCHER_RUNNER=$RUNNERS/$LAUNCHER_RUNNER
HYMNRO_CLIENT_PFX=$PFX/client
HYMNRO_LAUNCHER_PFX=$PFX/launcher
HYMNRO_WV2_FOLDER='$WV2_WIN'
HYMNRO_RELAY=$RELAY
HYMNRO_UMU=$UMU
EOF
ok "$CONF"
{
  printf '\n  game      %s\n' "$GAMEDIR"
  if [ "$RELAY" = 0 ]; then
    printf '  one build %s (wine %s)  single prefix %s, no token relay\n' "$CLIENT_RUNNER" "$cmaj" "$PFX/client"
  elif [ "$CLIENT_RUNNER" = "$LAUNCHER_RUNNER" ]; then
    printf '  one build %s (wine %s)  patcher prefix %s, client prefix %s\n' "$CLIENT_RUNNER" "$cmaj" "$PFX/launcher" "$PFX/client"
  else
    printf '  patcher   %s (wine %s)  prefix %s\n' "$LAUNCHER_RUNNER" "$lmaj" "$PFX/launcher"
    printf '  client    %s (wine %s)  prefix %s\n' "$CLIENT_RUNNER" "$cmaj" "$PFX/client"
  fi
  printf '  webview2  %s\n' "${WV2_WIN:-missing}"
  for p in "${WV2_PREFIXES[@]}"; do printf '            inside %s\n' "$p"; done
  printf '  umu       %s\n' "$UMU"
  printf '  probes    %s\n' "${PROBE_NOTE:-not checked}"
  printf '  logs      %s\n' "$LOGS"
}
rm -f "$STATE"/wv2-*.reg

if [ "$RUN_AT_END" = 1 ]; then
  runner=$(dirname "$(realpath "$0")")/run_hymnro.sh
  [ -x "$runner" ] ||
    die "setup is done, but run_hymnro.sh is not next to this script - it is the file that plays the game (the installer only writes $CONF); copy it here and run it, or re-run with --no-run"
  say "setup complete - starting run_hymnro.sh"
  exec "$runner"
fi
say "setup complete; run $(dirname "$(realpath "$0")")/run_hymnro.sh when you want to play"
