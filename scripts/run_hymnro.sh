#!/usr/bin/env bash
# HymnRO launcher for Debian/Ubuntu. Config: ~/.config/hymnro/linux.env, written by
# installer_hymnro_debian.sh.
#
#   ./run_hymnro.sh                 play: patcher (Wine 11 prefix), then the game client (Wine 10
#                                   prefix), handing the SSO token from one to the other
#   ./run_hymnro.sh --ui            patcher UI only (login, SETUP, "Run")
#   ./run_hymnro.sh --setup         open Setup.exe / opensetup.exe in the client prefix
#   ./run_hymnro.sh --patch         update only: patcher runs, HymnPatch.log is watched, the
#                                    wine tree is torn down once the log settles (no login)
#   ./run_hymnro.sh --client FILE   replay a captured launch: FILE holds "token userid", i.e. the
#                                    token the patcher produced - it is the only source of one
#   ./run_hymnro.sh --check         preflight report, starts nothing
#   ./run_hymnro.sh --reset-profile  park the launcher's WebView2 (Chromium) profile - the cheap way
#                                   out of a launcher window that stays a flat panel. Login survives.
#   ./run_hymnro.sh --gepard-test DIR
#                                   is this Proton build usable for HymnRO.exe? Watches for
#                                   Gepard's "A debugger has been found running in your
#                                   system" box and for the client dying early; exit 1 = no.
#                                   Probe only: no token, no login, not a way into the game.
#   ./run_hymnro.sh --render-test DIR
#                                   does HymnRO Patcher.exe's WebView2 page paint under this
#                                   Proton build? Launches the patcher in a probe prefix, measures
#                                   the window's colours (>200 = painted, ~5 = blank): xwininfo for
#                                   the rectangle, the compositor's screenshot tool for the pixels,
#                                   ffmpeg + od to crop and count. No Python anywhere.
#                                   HYMNRO_WV2_TEST_FOLDER=<windows path> tests a runtime other
#                                   than the configured one.
#   ./run_hymnro.sh --devtools      ask WebView2 for a CDP port on 127.0.0.1:9222. Measured: this
#                                    app passes its own browser arguments, so the env var is
#                                    ignored and no port opens - kept for future runtimes.
#   ./run_hymnro.sh --wine CMD…     run a wine command in the launcher prefix (winecfg,
#                                    regedit, reg, cmd …), through umu
#   ./run_hymnro.sh --nvidia        use NVIDIA PRIME offload; otherwise prefer a detected iGPU
#
# Two builds, two prefixes: gepard.dll rejects Wine 11 (the client needs Wine 10 or older) while the
# patcher's WebView2 page has only ever been seen painting on a Wine 11 build (dwproton-11.0-16).
# The patcher spawns the client with its launch arguments and those arguments carry the SSO token,
# so the token is captured from /proc and the same command line is replayed in the client prefix.
# Nothing is injected into either process: Gepard scans for injected/debug modules, so the process
# tree is kept vanilla (no gamemode, no mangohud, no overlay, no LD_PRELOAD).
set -uo pipefail

# The AppImage prepends its bundled libs (libcrypto etc.) to LD_LIBRARY_PATH; host tools such as
# curl then fail against the system libssl. Drop those entries for everything these scripts spawn.
if [ -n "${LD_LIBRARY_PATH:-}" ]; then
  _ld=""
  IFS=: read -ra _ld_parts <<< "$LD_LIBRARY_PATH"
  for _p in "${_ld_parts[@]}"; do
    case "$_p" in */usr/lib/hymnro/_internal*|"${APPDIR:-/nonexistent}"/*) continue ;; esac
    _ld="${_ld:+$_ld:}$_p"
  done
  if [ -n "$_ld" ]; then export LD_LIBRARY_PATH="$_ld"; else unset LD_LIBRARY_PATH; fi
  unset _ld _ld_parts _p
fi

CONF=${HYMNRO_CONF:-$HOME/.config/hymnro/linux.env}
[ -r "$CONF" ] || { echo "no config at $CONF - run installer_hymnro_debian.sh first" >&2; exit 1; }
. "$CONF" || { echo "cannot read $CONF as a shell file (quoting error?)" >&2; exit 1; }
STATE=${HYMNRO_STATE:-$HOME/.local/share/hymnro}
LOGS=$STATE/logs
GAME=${HYMNRO_GAME:?config has no HYMNRO_GAME}
[ -d "$GAME" ] || {
  echo "HYMNRO_GAME=$GAME (from $CONF) does not exist. The client folder moved or was renamed:" >&2
  echo "  ./installer_hymnro_debian.sh --dir <new path>   (or edit $CONF)" >&2
  exit 1
}
CLIENT_RUNNER=${HYMNRO_CLIENT_RUNNER:?}
LAUNCHER_RUNNER=${HYMNRO_LAUNCHER_RUNNER:?}
CLIENT_PFX=${HYMNRO_CLIENT_PFX:?}
LAUNCHER_PFX=${HYMNRO_LAUNCHER_PFX:?}
WV2_FOLDER=${HYMNRO_WV2_FOLDER:-}
RELAY=${HYMNRO_RELAY:-1}
MODE=play
DEVTOOLS_ARGS=""
NVIDIA_ENV=()
NVIDIA_ACTIVE=0
INTEGRATED_ENV=()
INTEGRATED_ACTIVE=0
MEASURER=''    # what --render-test measures with; set by pick_measurer
PFX_JOBS=''    # pids of the backgrounded pfx_run launches; kill_pfx ends these too

# window probing: xwininfo (x11-utils) for geometry, xprop for window state, a compositor screenshot
# (grim/cosmic-screenshot on Wayland, ImageMagick import on X11) for pixels, and ffmpeg/od/sort to
# crop and count colours. Nothing is raised or focused: the crop is the screen exactly as it stands.

# Wine is driven through umu-launcher only: no Heroic, no Lutris, no Steam.
UMU=${HYMNRO_UMU:-}
if [ -z "$UMU" ]; then
  for c in umu-run "$HOME/.local/bin/umu-run" /usr/local/bin/umu-run; do
    if command -v "$c" >/dev/null 2>&1 || [ -x "$c" ]; then UMU=$c; break; fi
  done
fi
[ -n "$UMU" ] || { echo "umu-run not found: install umu-launcher or set HYMNRO_UMU=<path>" >&2; exit 1; }

vulkan_summary() {
  env -u __NV_PRIME_RENDER_OFFLOAD -u __NV_PRIME_RENDER_OFFLOAD_PROVIDER \
    -u __GLX_VENDOR_LIBRARY_NAME -u __VK_LAYER_NV_optimus \
    -u VK_ICD_FILENAMES -u VK_DRIVER_FILES vulkaninfo --summary 2>/dev/null
}

find_integrated_gpu() {
  if [ -n "${HYMNRO_INTEGRATED_GPU_DEVICE:-}" ]; then
    printf '%s\n' "$HYMNRO_INTEGRATED_GPU_DEVICE"
    return 0
  fi
  command -v vulkaninfo >/dev/null 2>&1 || return 1
  vulkan_summary | awk '
    function emit_device() {
      if (integrated && name != "") {
        print name
        found = 1
        exit
      }
    }
    /^GPU[[:space:]]*[0-9]+:/ {
      if (seen_gpu) emit_device()
      seen_gpu = 1
      integrated = 0
      name = ""
      next
    }
    /deviceType[[:space:]]*=[[:space:]]*PHYSICAL_DEVICE_TYPE_INTEGRATED_GPU/ {
      integrated = 1
    }
    /deviceName[[:space:]]*=/ {
      name = $0
      sub(/^[[:space:]]*deviceName[[:space:]]*=[[:space:]]*/, "", name)
      gsub(/^"/, "", name)
      gsub(/"$/, "", name)
    }
    END {
      if (!found && integrated && name != "") print name
    }
  '
}

while [ $# -gt 0 ]; do
  case "$1" in
    --ui)         MODE=ui ;;
    --setup)      MODE=setup ;;
    --patch)      MODE=patch ;;
    --client)     MODE=client; tokenfile=$2; shift ;;
    --check)      MODE=check ;;
    --reset-profile) MODE=resetprofile ;;
    --gepard-test) MODE=gepard; cand=${2:?usage: --gepard-test <proton-dir>}; shift ;;
    --render-test) MODE=render; cand=${2:?usage: --render-test <proton-dir>}; shift ;;
    --single)     RELAY=0 ;;
    --devtools)   DEVTOOLS_ARGS="--remote-debugging-port=${HYMNRO_DEVTOOLS_PORT:-9222} --remote-allow-origins=*" ;;
    --nvidia)
      missing_nvidia_libs=()
      compgen -G '/usr/lib/i386-linux-gnu/libGLX_nvidia.so*' >/dev/null ||
        missing_nvidia_libs+=(libGLX_nvidia.so)
      if [ ${#missing_nvidia_libs[@]} -gt 0 ]; then
        nvidia_version=$(nvidia-smi --query-gpu=driver_version --format=csv,noheader 2>/dev/null | head -1)
        nvidia_branch=${nvidia_version%%.*}
        echo "--nvidia needs 32-bit NVIDIA driver libraries, missing: ${missing_nvidia_libs[*]}" >&2
        if [ -n "$nvidia_branch" ]; then
          echo "install the matching package, e.g. libnvidia-gl-${nvidia_branch}:i386" >&2
        else
          echo "install the matching libnvidia-gl-<version>:i386 package" >&2
        fi
        echo "Host nvidia-smi/vulkaninfo results do not confirm 32-bit driver support." >&2
        exit 1
      fi
      NVIDIA_ENV=(__NV_PRIME_RENDER_OFFLOAD=1 __GLX_VENDOR_LIBRARY_NAME=nvidia
        __VK_LAYER_NV_optimus=NVIDIA_only PROTON_USE_XALIA=0)
      nvidia_provider=${HYMNRO_NVIDIA_PROVIDER:-}
      if [ -z "$nvidia_provider" ] && command -v xrandr >/dev/null 2>&1; then
        nvidia_provider=$(xrandr --listproviders 2>/dev/null |
          sed -n 's/.*name:\(NVIDIA[^[:space:]]*\).*/\1/p' | head -1)
      fi
      if [ -n "$nvidia_provider" ]; then
        NVIDIA_ENV+=(__NV_PRIME_RENDER_OFFLOAD_PROVIDER="$nvidia_provider")
        echo "NVIDIA PRIME offload provider: $nvidia_provider"
      fi
      nvidia_device=${HYMNRO_NVIDIA_DEVICE:-}
      if [ -z "$nvidia_device" ] && command -v nvidia-smi >/dev/null 2>&1; then
        nvidia_device=$(nvidia-smi --query-gpu=name --format=csv,noheader 2>/dev/null | head -1)
      fi
      if [ -n "$nvidia_device" ]; then
        NVIDIA_ENV+=(DXVK_FILTER_DEVICE_NAME="$nvidia_device")
        echo "DXVK device filter: $nvidia_device"
      fi
      ;;
    --wine)       MODE=wine; shift; break ;;
    -h|--help)    awk 'NR>1 { if (!/^#/) exit; sub(/^# ?/, ""); print }' "$0"; exit 0 ;;
    *)            echo "unknown option $1" >&2; exit 1 ;;
  esac
  shift
done

case "$MODE" in
  setup|client|play|gepard|check)
    if [ ${#NVIDIA_ENV[@]} -gt 0 ]; then
      gpu_model=${HYMNRO_NVIDIA_DEVICE:-${nvidia_device:-}}
      gpu_model=${gpu_model#NVIDIA }
      GPU_TARGET_DESCRIPTION="${gpu_model:+$gpu_model (NVIDIA PRIME)}"
      [ -n "$GPU_TARGET_DESCRIPTION" ] || GPU_TARGET_DESCRIPTION="NVIDIA GPU (PRIME offload)"
    else
      integrated_gpu=$(find_integrated_gpu || true)
      if [ -n "$integrated_gpu" ]; then
        INTEGRATED_ENV=(DXVK_FILTER_DEVICE_NAME="$integrated_gpu")
        gpu_display_name=$(printf '%s' "$integrated_gpu" | sed 's/ (RADV.*$//')
        GPU_TARGET_DESCRIPTION="$gpu_display_name (integrated)"
      else
        GPU_TARGET_DESCRIPTION="DXVK automatic selection (no integrated GPU detected)"
      fi
    fi
    echo "graphics target: $GPU_TARGET_DESCRIPTION"
    if [ "$MODE" = check ] && command -v nvidia-smi >/dev/null 2>&1; then
      nvidia_gpu=$(nvidia-smi --query-gpu=name --format=csv,noheader 2>/dev/null | head -1)
      [ -z "$nvidia_gpu" ] || echo "graphics nvidia: $nvidia_gpu"
    fi
    ;;
esac

if [ ${#NVIDIA_ENV[@]} -gt 0 ] && { [ "$MODE" = play ] || [ "$MODE" = client ]; }; then
  nvidia_client_runner="$STATE/runners/GE-Proton10-22"
  if [ ! -x "$nvidia_client_runner/proton" ]; then
    echo "NVIDIA client launches require GE-Proton10-22 to avoid Gepard's debugger prompt." >&2
    echo "Install it with: ./installer_hymnro_debian.sh --client-runner GE-Proton10-22" >&2
    exit 1
  fi
  CLIENT_RUNNER=$nvidia_client_runner
  echo "NVIDIA client runner: GE-Proton10-22 (Gepard-compatible)"
fi

if [ "$MODE" != check ]; then
  for game_exe in "HymnRO.exe" "HymnRO Patcher.exe"; do
    [ -f "$GAME/$game_exe" ] || {
      echo "recognized HymnRO game file missing: $GAME/$game_exe" >&2
      exit 1
    }
  done
fi

[ -n "$DEVTOOLS_ARGS" ] &&
  echo "patcher Chromium on http://127.0.0.1:${HYMNRO_DEVTOOLS_PORT:-9222}/ (chrome://inspect)"
if [ "$MODE" = play ] && [ "$RELAY" = 0 ] && [ ${#NVIDIA_ENV[@]} -gt 0 ]; then
  echo "--nvidia cannot be used with --single: the patcher and client share one Wine launch." >&2
  echo "Use the default token-relay mode so only HymnRO.exe is launched with NVIDIA offload." >&2
  exit 1
fi
mkdir -p "$LOGS"

# HYMNRO_WV2_TEST_FOLDER overrides the configured runtime for probing (Windows path, e.g. a
# Z:\home\dundell\... fixed-version tree), so one probe prefix can test several runtime versions.
WV2_OVERRIDE=${HYMNRO_WV2_TEST_FOLDER:-}

# Every Wine process is an umu-run call: GAMEID=umu-0 keeps Steam emulation (and steam.exe) out of
# the process tree Gepard inspects, and WINEPREFIX = STEAM_COMPAT_DATA_PATH makes that folder the
# prefix itself.
realpfx() {
  if [ -d "$1/drive_c" ] && [ -f "$1/system.reg" ]; then printf '%s' "$1"
  elif [ -d "$1/pfx/drive_c" ]; then printf '%s/pfx' "$1"
  else printf '%s' "$1"; fi
}

wv2_present() { # wv2_present <prefix-root> -> 0 when the configured runtime tree lives inside it
  local rel=${WV2_FOLDER:-} host
  rel=${rel//\\//}; rel=${rel#C:}
  host=$(realpfx "$1")/drive_c$rel
  [ -f "$host/msedgewebview2.exe" ] && [ -f "$host/EBWebView/x86/EmbeddedBrowserWebView.dll" ]
}

reset_profile() { # park the launcher's WebView2 (Chromium) profile
  # Safe because the login does not live in this profile (it is …\HymnROPatcher\login.protected).
  local d parked
  pgrep -f 'HymnRO Patcher\.exe' >/dev/null &&
    { echo "the patcher is still running - close it first, it holds the profile" >&2; return 1; }
  d=$(find "$(realpfx "$LAUNCHER_PFX")/drive_c/users" -maxdepth 4 -type d -name EBWebView 2>/dev/null |
      head -1)
  [ -n "$d" ] || { echo "no WebView2 profile under $(realpfx "$LAUNCHER_PFX")/drive_c/users" >&2; return 1; }
  parked="$d.parked-$(date +%Y%m%d-%H%M%S)"
  mv "$d" "$parked" || return 1
  echo "  WebView2 profile parked in $parked"
  echo "  the launcher builds a new one on its next start; login untouched (login.protected, not this folder)"
}
# Wine windows run under XWayland, which draws their cursor from XCURSOR_*: with those unset the
# pointer can vanish over them, and at a 192 dpi scale a 24 px cursor is tiny. Use the desktop's
# theme and scale its size like the window DPI.
cursor_env() {
  [ -n "${CURSOR_SIZE:-}" ] && return
  CURSOR_THEME=${XCURSOR_THEME:-$(gsettings get org.gnome.desktop.interface cursor-theme 2>/dev/null | tr -d "'")}
  CURSOR_THEME=${CURSOR_THEME:-default}
  local base=${XCURSOR_SIZE:-$(gsettings get org.gnome.desktop.interface cursor-size 2>/dev/null)} dpi
  [[ ${base:-} =~ ^[0-9]+$ ]] || base=24
  dpi=$(display_dpi); [[ $dpi =~ ^[0-9]+$ ]] || dpi=96
  CURSOR_SIZE=$(( base * dpi / 96 ))
}
umu_run() { # umu_run <proton-dir> <prefix-root> <verb> <args...>
  local runner=$1 prefix=$2 verb=$3; shift 3
  local -a gpu_env=()
  if [ "$NVIDIA_ACTIVE" = 1 ]; then
    gpu_env=("${NVIDIA_ENV[@]}")
  elif [ "$INTEGRATED_ACTIVE" = 1 ]; then
    gpu_env=("${INTEGRATED_ENV[@]}")
  fi
  cursor_env
  ( cd "$GAME" && env \
      -u __NV_PRIME_RENDER_OFFLOAD -u __NV_PRIME_RENDER_OFFLOAD_PROVIDER \
      -u __GLX_VENDOR_LIBRARY_NAME -u __VK_LAYER_NV_optimus -u DXVK_FILTER_DEVICE_NAME \
      -u VK_ICD_FILENAMES -u VK_DRIVER_FILES \
      "${gpu_env[@]}" XCURSOR_THEME="$CURSOR_THEME" XCURSOR_SIZE="$CURSOR_SIZE" PROTON_USE_XALIA=0 WINEPREFIX="$prefix" STEAM_COMPAT_DATA_PATH="$prefix" \
      STEAM_COMPAT_CLIENT_INSTALL_PATH=$HOME/.local/share/Steam \
      PROTONPATH=$runner GAMEID=umu-0 PROTON_VERB=$verb \
      WINEDLLOVERRIDES="winemenubuilder.exe=d${HYMNRO_DLL_OVERRIDES:+,$HYMNRO_DLL_OVERRIDES}" \
      WINEDEBUG="${HYMNRO_WINEDEBUG:--all}" \
      WEBVIEW2_BROWSER_EXECUTABLE_FOLDER="${WV2_OVERRIDE:-$WV2_FOLDER}" \
      WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS="$DEVTOOLS_ARGS" \
      "$UMU" "$@" )
}
activate_graphics_selection() {
  if [ ${#NVIDIA_ENV[@]} -gt 0 ]; then
    NVIDIA_ACTIVE=1
  elif [ ${#INTEGRATED_ENV[@]} -gt 0 ]; then
    INTEGRATED_ACTIVE=1
  fi
}
pfx_run() { # pfx_run <proton-dir> <prefix-root> <logfile> <args...> - GUI launch, output unread
  local runner=$1 prefix=$2 log=$3; shift 3
  umu_run "$runner" "$prefix" waitforexitandrun "$@" >"$log" 2>&1
}
kill_tree() { # kill_tree <pid> - end a backgrounded launch plus the umu wrappers under it
  # Killing the wineserver does not reach the host-side wrappers (umu-run, srt-bwrap, pv-adverb,
  # proton's python): they outlive their wineserver and wait for it forever. Deepest first.
  local p=$1 c
  { [ -n "$p" ] && kill -0 "$p" 2>/dev/null; } || return 0
  for c in $(pgrep -P "$p" 2>/dev/null); do kill_tree "$c"; done
  kill -TERM "$p" 2>/dev/null
}
kill_pfx() { # kill_pfx <proton-dir> <prefix-root> - tear down the wine session that owns this prefix
  # pressure-vessel starts its own wineserver, so a host `wineserver -k` misses it: signal the
  # wineserver whose environment names this prefix and its wines die with it.
  local root=$1 runner=$2 pid env j killed=0
  root=$(realpfx "$2"); runner=$(basename "$1")
  for pid in $(pgrep -x wineserver 2>/dev/null); do
    env=$(tr '\0' '\n' < "/proc/$pid/environ" 2>/dev/null)
    if printf '%s\n' "$env" | grep -qxF -e "WINEPREFIX=$root" -e "STEAM_COMPAT_DATA_PATH=$root"; then
      kill -TERM "$pid" 2>/dev/null && killed=1
    fi
  done
  if [ $killed = 0 ]; then   # environ unreadable: argv is the fallback (one runner, one prefix here)
    for pid in $(pgrep -x wineserver 2>/dev/null); do
      if tr '\0' '\n' < "/proc/$pid/cmdline" 2>/dev/null | grep -qF "runners/$runner/"; then
        kill -TERM "$pid" 2>/dev/null
      fi
    done
  fi
  "$1/files/bin/wineserver" -p "$root" -k >/dev/null 2>&1
  pkill -x 'HymnRO.exe' >/dev/null 2>&1
  pkill -f 'HymnRO Patcher.exe' >/dev/null 2>&1
  # WebView2's browser processes are separate host processes, not children of the wine session, so
  # they survive it; give them a second to go with it, then sweep.
  for _ in 1 2 3 4 5; do
    pgrep -f 'msedgewebview2.exe' >/dev/null 2>&1 || break
    sleep 1
  done
  pkill -f 'msedgewebview2.exe' >/dev/null 2>&1
  # Last, the host-side wrappers of the launch itself: measured 2026-12-01, four --gepard-test runs
  # still held umu-run/pressure-vessel/proton trees 9 h later with no wineserver left.
  for j in $PFX_JOBS; do kill_tree "$j"; done
  for j in $PFX_JOBS; do
    for _ in 1 2 3; do kill -0 "$j" 2>/dev/null || break; sleep 1; done
    kill -KILL "$j" 2>/dev/null; wait "$j" 2>/dev/null
  done
  PFX_JOBS=''
  return 0
}

# ------------------------------------------------------------------ preflight
check() {
  local fail=0 r p seen pp rp n prev vi game_exe registry
  local -a missing_game_files=()
  CLIENT_COMPAT_LAYERS=''
  seen=''
  for r in "$CLIENT_RUNNER" "$LAUNCHER_RUNNER"; do
    case " $seen " in *" $r "*) continue ;; esac      # one build for both stages: list it once
    seen="$seen $r"
    if [ -x "$r/proton" ]; then
      printf '  runner   %-58s %s\n' "$(basename "$r")" "$("$r/files/bin/wine" --version 2>&1 | head -1)"
    else printf '  runner   %s MISSING\n' "$r"; fail=1; fi
  done
  # The configured Wine major per stage: Wine 11 is fatal for the client half (Gepard), which is also
  # the case the installer refuses at install time.
  cmaj=$(wine_major "$CLIENT_RUNNER"); lmaj=$(wine_major "$LAUNCHER_RUNNER")
  if [ -n "$cmaj" ] && [ "$cmaj" -ge 11 ]; then
    echo "  client    $(basename "$CLIENT_RUNNER") is wine $cmaj - Gepard rejects wine 11+: HymnRO.exe dies at ~8 s"
    echo "           HYMNRO_CLIENT_RUNNER must be wine 10 or older: ./installer_hymnro_debian.sh --client-runner GE-Proton10-22"
    fail=1
  fi
  if [ -n "$lmaj" ] && [ "$lmaj" -le 10 ] &&
     [ "$(realpath "$LAUNCHER_RUNNER" 2>/dev/null)" != "$(realpath "$CLIENT_RUNNER" 2>/dev/null)" ]; then
    echo "  patcher   $(basename "$LAUNCHER_RUNNER") is wine $lmaj - the login page has only ever been seen on"
    echo "           a wine 11 build; a flat panel here is expected (--reset-profile, then --ui to look at it)"
  fi
  for p in "$CLIENT_PFX" "$LAUNCHER_PFX"; do
    if [ -f "$(realpfx "$p")/user.reg" ]; then
      printf '  prefix   %-40s version=%s\n' "$p" "$(cat "$p/version" 2>/dev/null)"
    else printf '  prefix   %s MISSING\n' "$p"; fail=1; fi
  done
  # The configured Windows path is what the launcher actually reads (WEBVIEW2_BROWSER_EXECUTABLE_FOLDER),
  # so check that path instead of guessing a folder from the prefix: "Application/SetupMetrics" is the
  # bootstrapper's telemetry folder, not a runtime, and `ls | sort -V | tail -1` used to pick it.
  pfxroot=$(realpfx "$LAUNCHER_PFX")
  adir="$pfxroot/drive_c/Program Files (x86)/Microsoft/EdgeWebView/Application"
  newest=$(ls "$adir" 2>/dev/null | grep -E '^[0-9]+(\.[0-9]+)+$' | sort -V | tail -1)
  rel=${WV2_FOLDER:-}; rel=${rel//\\//}; rel=${rel#C:}
  host="$pfxroot/drive_c$rel"
  if [ -f "$host/msedgewebview2.exe" ] && [ -f "$host/EBWebView/x86/EmbeddedBrowserWebView.dll" ]; then
    printf '  webview2 %s (env: %s)  x86 EBWebView %s B\n' "$(basename "$host")" "$WV2_FOLDER" \
      "$(stat -c %s "$host/EBWebView/x86/EmbeddedBrowserWebView.dll")"
    [ -z "$newest" ] || [ "$newest" = "$(basename "$host")" ] ||
      echo "           note: $adir also holds $newest (newer) - re-run the installer to repoint"
  elif [ -n "$newest" ]; then
    echo "  webview2 env points at '${WV2_FOLDER:-nothing}', which is not a runtime; $adir holds $newest"
    echo "           re-run ./installer_hymnro_debian.sh --dir \"$GAME\" to repoint it"; fail=1
  else
    echo "  webview2 MISSING in $LAUNCHER_PFX - the launcher page will throw WebView2RuntimeNotFoundException"; fail=1
  fi
  if [ "$RELAY" = 0 ] && ! wv2_present "$CLIENT_PFX"; then
    echo "  webview2 not inside $CLIENT_PFX - --single/--no-relay could not run the patcher there"; fail=1
  fi
  # Each prefix carries its own two pins (the client's keeps Gepard off the game, the launcher's
  # keeps its page rendering), so both are queried - the same folder twice under --single.
  prev=''
  for pp in "$CLIENT_PFX:$CLIENT_RUNNER" "$LAUNCHER_PFX:$LAUNCHER_RUNNER"; do
    p=${pp%%:*}; r=${pp##*:}; rp=$(realpfx "$p")
    [ -f "$rp/user.reg" ] || continue
    [ "$rp" = "$prev" ] && continue
    prev=$rp
    if ! registry=$(umu_run "$r" "$p" run reg query \
        'HKCU\Software\Microsoft\Windows NT\CurrentVersion\AppCompatFlags\Layers' 2>/dev/null); then
      echo "  appcompat $(basename "$p"): could not query compatibility settings"
      fail=1
      continue
    fi
    [ "$p" = "$CLIENT_PFX" ] && CLIENT_COMPAT_LAYERS=$registry
    n=$(printf '%s\n' "$registry" | grep -ac WIN7SP1)
    if [ "${n:-0}" -ge 2 ]; then
      printf '  appcompat %-16s %s WIN7SP1 pins, both executables (Wine bug 58921)\n' \
        "$(basename "$p")" "$n"
    else
      printf '  appcompat %-16s has %s WIN7SP1 pin(s) - re-run ./installer_hymnro_debian.sh --dir "%s"\n' \
        "$(basename "$p")" "${n:-0}" "$GAME"; fail=1
    fi
  done
  [ -e /dev/ntsync ] && echo "  ntsync    /dev/ntsync present" || echo "  ntsync    absent (fine)"
  if [ -e /dev/dri ]; then echo "  gpu       /dev/dri present: $(ls /dev/dri | tr '\n' ' ')"; else echo "  gpu       no /dev/dri"; fail=1; fi
  # DXVK is loaded inside a 32-bit process (both the client and the patcher are 32-bit), so a 32-bit
  # Vulkan ICD is as necessary as /dev/dri: without one the launch dies with 'dxvk::DxvkError' before
  # any window appears. 64-bit-only Vulkan looks fine to vulkaninfo and still fails here.
  if [ ! -d /usr/lib/i386-linux-gnu ]; then
    echo "  vulkan    no /usr/lib/i386-linux-gnu (dpkg --add-architecture i386 is required)"; fail=1
  else
    icd32=$(ls /usr/lib/i386-linux-gnu/libvulkan_*.so /usr/lib/i386-linux-gnu/libGLX_nvidia.so.0 2>/dev/null |
            xargs -r -n1 basename | paste -sd' ')
    if [ -n "$icd32" ]; then echo "  vulkan    32-bit ICD: $icd32"
    else echo "  vulkan    NO 32-bit ICD - DXVK throws dxvk::DxvkError; install mesa-vulkan-drivers:i386 (NVIDIA: libnvidia-gl-<ver>:i386)"; fail=1; fi
  fi
  # A Vulkan device answering is a separate question from a 32-bit ICD being installed. vulkan-tools
  # is a probe package, so no vulkaninfo means no line, and vulkaninfo's summary layout varies - the
  # exit status decides, the names are only quoted best-effort.
  if command -v vulkaninfo >/dev/null 2>&1; then
    if vi=$(vulkan_summary); then
      echo "  vulkan    device: $(printf '%s\n' "$vi" | sed -n 's/.*deviceName[^A-Za-z0-9]*//p' | paste -sd,)"
    else
      echo "  vulkan    vulkaninfo got no device - expect dxvk::DxvkError"; fail=1
    fi
  fi
  pick_measurer; printf '  probe     %s\n' "$MEASURER"   # --render-test only; nothing else needs it
  echo "  game      $GAME"
  for game_exe in "HymnRO.exe" "HymnRO Patcher.exe"; do
    [ -f "$GAME/$game_exe" ] || missing_game_files+=("$game_exe")
  done
  if [ ${#missing_game_files[@]} -gt 0 ]; then
    printf '  game-files MISSING: %s\n' "${missing_game_files[*]}"
    fail=1
  else
    echo "  game-files present: HymnRO.exe and HymnRO Patcher.exe"
  fi
  relay=on; [ "$RELAY" = 1 ] || relay=off
  if [ "$(realpath "$LAUNCHER_RUNNER" 2>/dev/null)" = "$(realpath "$CLIENT_RUNNER" 2>/dev/null)" ]; then
    echo "  mode      one build: $(basename "$CLIENT_RUNNER") for patcher and client (token relay: $relay)"
  else
    echo "  mode      split: patcher on $(basename "$LAUNCHER_RUNNER"), client on $(basename "$CLIENT_RUNNER") (token relay: $relay)"
  fi
  [ $fail = 0 ] && echo "  => looks complete" || echo "  => fix the items above"
  return $fail
}

# ------------------------------------------------------------------ Gepard probe
gepard_test() {
  local dir=$1
  local log=$LOGS/gepard-$(basename "$dir").log
  [ -x "$dir/proton" ] || { echo "$dir has no proton script"; return 1; }
  local pfx=$STATE/pfx/probe-$(basename "$dir")
  [ -f "$(realpfx "$pfx")/user.reg" ] || { mkdir -p "$pfx"; pfx_run "$dir" "$pfx" "$LOGS/probe-pfx.log" cmd /c ver; }
  local save=0 newsave=0 dialog='' clientwin='' wins='' alive=0 ever=0 everwin=0 diedat='' t
  [ -d "$GAME/savedata" ] && save=$(stat -c %Y "$GAME/savedata")
  echo "launching HymnRO.exe with no arguments under $(basename "$dir") ..."
  echo "(a client started without its token leaves the login screen by itself after ~30 s;"
  echo " that is not a rejection - Gepard's objection is the dialog or an early death)"
  pfx_run "$dir" "$pfx" "$log" "$GAME/HymnRO.exe" &
  PFX_JOBS="$PFX_JOBS $!"
  for t in 5 10 15 20 25 30 35 40 45; do
    sleep 5
    if pgrep -x 'HymnRO.exe' >/dev/null 2>&1; then
      alive=1; ever=1
    else
      alive=0
      [ $ever = 1 ] && [ -z "$diedat" ] && diedat=$t
    fi
    # the rejection box is a small window titled "gepard.dll" (WM_CLASS "hymnro.exe"); a *healthy*
    # client window is titled "HymnRO | Gepard Shield 3.0 (build …)". Match the **title** only:
    # matching the class as well reports a client window on a rejected run.
    wins=$(xwininfo -root -tree 2>/dev/null)
    dialog=$(printf '%s\n' "$wins" | grep -iE '"gepard\.dll"|debugger has been found' || true)
    clientwin=$(printf '%s\n' "$wins" | grep -iE '0x[0-9a-f]+ +"[^"]*hymnro[^"]*"' | head -1)
    [ -n "$clientwin" ] && everwin=1
    printf '  t=%-3s client=%-6s %s%s\n' "$t" "$([ $alive = 1 ] && echo alive || echo gone)" \
      "${dialog:+Gepard dialog}" "${clientwin:+ client-window}"
    [ -n "$dialog" ] && break
  done
  kill_pfx "$dir" "$pfx"; pkill -x 'HymnRO.exe' >/dev/null 2>&1
  [ -d "$GAME/savedata" ] && newsave=$(stat -c %Y "$GAME/savedata")
  if [ -n "$dialog" ]; then
    echo "  verdict: $(basename "$dir") REJECTED - Gepard dialog: $(printf '%s' "$dialog" | head -1)"
    return 1
  fi
  if [ $ever = 0 ]; then
    echo "  verdict: $(basename "$dir") REJECTED - the client never started; log tail:"
    tail -5 "$log" | sed 's/^/    /'; return 1
  fi
  if [ $newsave -gt $save ]; then
    echo "  verdict: $(basename "$dir") usable - no dialog, and the client got far enough to"
    echo "           write savedata/ (past Gepard); it then exits on its own for want of a token"
    return 0
  fi
  if [ -n "$diedat" ] && [ "${diedat:-99}" -le 20 ]; then
    echo "  verdict: $(basename "$dir") REJECTED - silent kill: the client died after ${diedat}s with"
    echo "           no Gepard dialog, $([ $everwin = 1 ] && echo 'only a transient window' || echo 'no window at all'),"
    echo "           and no savedata write. Log tail:"
    tail -5 "$log" | sed 's/^/    /'; return 1
  fi
  if [ $everwin = 1 ] && [ $alive = 1 ]; then
    echo "  verdict: $(basename "$dir") usable - client window mapped and process alive at ${t}s, no dialog"
    return 0
  fi
  echo "  verdict: $(basename "$dir") INCONCLUSIVE - no dialog, but no client window and no savedata"
  echo "           write (process gone at ${diedat:-?}s). Confirm with a real login on this build:"
  echo "           set HYMNRO_LAUNCHER_RUNNER and HYMNRO_CLIENT_RUNNER to it and run play."
  return 1
}

# ------------------------------------------------------------------ X11 probe helpers
# Window matching here is easy to get wrong: every wine window shares the class "steam_app_0" and a
# hymnro-ish title, and dead sessions leave their windows in the tree.
# So match on _NET_WM_PID and Map State: the launcher is the largest *viewable* window owned by the
# patcher or its msedgewebview2 children - an unmapped window's rectangle photographs the desktop.
launcher_window() { # -> largest viewable window owned by the patcher or its WebView2 processes
  local w pids pid ax ay aw ah best=0 bestid=''
  pids=$( { pgrep -f 'HymnRO Patcher\.exe'; pgrep -f 'msedgewebview2\.exe'; } 2>/dev/null |
          while read -r p; do printf '%s|' "$p"; done )
  [ -n "$pids" ] || return 1
  for w in $(xwininfo -root -tree 2>/dev/null | awk '/^[[:space:]]+0x[0-9a-f]+ /{print $1}'); do
    pid=$(xprop -id "$w" _NET_WM_PID 2>/dev/null | awk 'NF{print $NF}')
    case "$pid" in ''|*[!0-9]*) continue ;; esac
    case "|$pids" in *"|$pid|"*) ;; *) continue ;; esac
    xwininfo -id "$w" 2>/dev/null | grep -q 'Map State: IsViewable' || continue
    read -r ax ay aw ah <<<"$(window_geom "$w")"
    (( aw * ah > best )) && { best=$((aw * ah)); bestid=$w; }
  done
  [ -n "$bestid" ] && printf '%s' "$bestid"
}
window_census() { # every mapped window with pid, class and name - printed when matching fails
  local w
  for w in $(xwininfo -root -tree 2>/dev/null | awk '/^[[:space:]]+0x[0-9a-f]+ /{print $1}'); do
    printf '    %s pid=%-8s %s\n' "$w" \
      "$(xprop -id "$w" _NET_WM_PID 2>/dev/null | awk 'NF{print $NF}')" \
      "$(xprop -id "$w" WM_CLASS WM_NAME 2>/dev/null | tr '\n' ' ' | cut -c1-80)"
  done
}
window_geom() { # <id> -> "x y w h" absolute position and size
  xwininfo -id "$1" 2>/dev/null | awk '
    /Absolute upper-left X:/ {x=$4} /Absolute upper-left Y:/ {y=$4}
    /^[[:space:]]*Width:/ {W=$2}   /^[[:space:]]*Height:/ {H=$2}
    END {print x+0, y+0, W+0, H+0}'
}
pick_measurer() { # -> MEASURER: the one measurement path, or what is missing from it
  # Geometry, window state, pixels and colour counting each need a different tool; --check names
  # the gap instead of promising a probe that cannot measure.
  local shot=''
  MEASURER=''
  if [ -z "${WAYLAND_DISPLAY:-}" ] && [ -z "${DISPLAY:-}" ]; then
    MEASURER='cannot measure: no graphical session (DISPLAY or WAYLAND_DISPLAY unset)'
  elif [ -n "${WAYLAND_DISPLAY:-}" ]; then
    command -v grim >/dev/null 2>&1 && shot=grim
    [ -n "$shot" ] || { command -v cosmic-screenshot >/dev/null 2>&1 && shot=cosmic-screenshot; }
    [ -n "$shot" ] || { command -v gdbus >/dev/null 2>&1 && shot='xdg-desktop-portal (GNOME)'; }
  elif command -v import >/dev/null 2>&1; then shot='import (ImageMagick)'; fi
  if [ -z "$MEASURER" ] && [ -z "$shot" ]; then
    MEASURER='cannot measure: no screenshot tool (Wayland needs grim/cosmic-screenshot, X11 needs import)'
  elif [ -n "$MEASURER" ]; then
    return
  elif ! command -v xwininfo >/dev/null 2>&1; then MEASURER='cannot measure: xwininfo missing (x11-utils)'
  elif ! command -v xprop >/dev/null 2>&1; then MEASURER='cannot measure: xprop missing (x11-utils)'
  elif ! command -v ffmpeg >/dev/null 2>&1; then MEASURER='cannot measure: ffmpeg missing'
  else MEASURER="xwininfo + xprop + $shot + ffmpeg colour count"; fi
}
count_pixels() { # <png> [step] -> distinct colours, every <step>-th pixel, with ffmpeg + coreutils
  # A lower bound from sampled pixels: every 3rd one, ~0.4 s per 900x600, and render_test's threshold
  # is set for that sampling.
  local png=$1 step=${2:-3}
  [ -s "$png" ] || return 1
  command -v ffmpeg >/dev/null 2>&1 || return 1
  ffmpeg -loglevel error -i "$png" -f rawvideo -pix_fmt rgb24 - 2>/dev/null |
    od -An -v -tx1 -w3 | sed 's/^ //' | awk -v s="$step" 's < 2 || NR % s == 1' |
    sort -u | wc -l
}

desk_geom() { # the desktop rectangle as "x y w h", the same space window_geom reports in
  # Bounds are checked against this rectangle, never against 0, because an output placed left of or
  # above the primary one legitimately has negative global coordinates.
  command -v xwininfo >/dev/null 2>&1 || return 1
  xwininfo -root 2>/dev/null | awk '
    /Absolute upper-left X:/ {x=$4} /Absolute upper-left Y:/ {y=$4}
    /^[[:space:]]*Width:/ {W=$2} /^[[:space:]]*Height:/ {H=$2}
    END {print x+0, y+0, W+0, H+0}'
}
window_shot() { # <window-id> <out.png> - that window's rectangle as a PNG
  # X11 reads a window's own pixels through ImageMagick; on Wayland/XWayland the window owns no
  # picture, so the compositor takes the shot and ffmpeg crops it - every grab has a timeout.
  local id=$1 out=$2 x y w h dx dy dW dH ox oy shot=$LOGS/.shot.png cropped=0 f
  read -r x y w h <<<"$(window_geom "$id")"
  (( w > 2 && h > 2 )) || { echo "  window $id has no geometry" >&2; return 1; }
  read -r dx dy dW dH <<<"$(desk_geom)"; dx=${dx:-0}; dy=${dy:-0}; dW=${dW:-0}; dH=${dH:-0}
  if (( dW > 2 && dH > 2 )); then
    if (( x + w <= dx || y + h <= dy || x >= dx + dW || y >= dy + dH )); then
      echo "  window $id is nowhere near the desktop rectangle $dx,$dy ${dW}x${dH} (xwininfo -root):" >&2
      echo "  cropping that rectangle photographs the desktop, not the page. Move it on screen first" >&2
      echo "  (this launcher opens at a negative offset)." >&2
      return 1
    fi
    if (( x < dx || y < dy || x + w > dx + dW || y + h > dy + dH )); then
      echo "  window $id hangs off the desktop rectangle $dx,$dy ${dW}x${dH}: the crop would mix in" >&2
      echo "  pixels that are not the page. Put the whole window on one output, then measure again." >&2
      return 1
    fi
    # Offsets inside the whole-desktop screenshot, whose top-left is the desktop origin - which is
    # not (0,0) whenever an output sits left of or above the primary one.
    ox=$(( x - dx )); oy=$(( y - dy ))
  elif (( x < 0 || y < 0 )); then
    # No desktop rectangle to check against: a negative coordinate is the only out-of-bounds case
    # still nameable, so refuse instead of guessing where the page is.
    echo "  window $id is at $x,$y and xwininfo -root gave no desktop rectangle to check that" >&2
    echo "  against - refusing to crop a rectangle that may not be on any output." >&2
    return 1
  else ox=$x; oy=$y; fi
  command -v ffmpeg >/dev/null 2>&1 ||
    { echo "  ffmpeg missing: cannot crop or count pixels" >&2; return 1; }
  rm -f "$shot"
  if [ -n "${WAYLAND_DISPLAY:-}" ] && command -v grim >/dev/null 2>&1; then
    # grim wants compositor coordinates. X coordinates are the same numbers only when the X root
    # starts at 0,0 (the usual XWayland arrangement); otherwise take the whole layout and crop it
    # below with the desktop-relative offsets.
    if (( dx == 0 && dy == 0 )); then
      timeout 25 grim -g "${w}x${h}+${x}+${y}" "$shot" >/dev/null 2>&1 && cropped=1
    else
      timeout 25 grim "$shot" >/dev/null 2>&1
    fi
  elif [ -n "${WAYLAND_DISPLAY:-}" ] && command -v cosmic-screenshot >/dev/null 2>&1; then
    timeout 25 cosmic-screenshot --interactive=false --notify=false --save-dir "$(dirname "$shot")" >/dev/null 2>&1
    f=$(ls -t "$(dirname "$shot")"/*.png 2>/dev/null | grep -v '/\.shot\.png$' | head -1)
    [ -n "$f" ] && mv -f "$f" "$shot"
  fi
  if [ ! -s "$shot" ] && [ -n "${WAYLAND_DISPLAY:-}" ] && command -v gdbus >/dev/null 2>&1; then
    cropped=0
    # grim does not work on GNOME and GNOME refuses direct screenshots; the portal takes one without a dialog and saves it under
    # ~/Pictures, so take the newest file that appears and remove it again.
    local pics ref
    pics=$(xdg-user-dir PICTURES 2>/dev/null || echo "$HOME/Pictures"); mkdir -p "$pics"
    ref=$(mktemp)
    timeout 10 gdbus call --session --dest org.freedesktop.portal.Desktop \
      --object-path /org/freedesktop/portal/desktop --method org.freedesktop.portal.Screenshot.Screenshot \
      '' "{'interactive': <false>}" >/dev/null 2>&1
    for _ in $(seq 1 20); do
      f=$(find "$pics" -maxdepth 1 -name '*.png' -newer "$ref" 2>/dev/null | head -1)
      [ -n "$f" ] && break; sleep 0.5
    done
    rm -f "$ref"
    [ -n "$f" ] && { sleep 0.3; mv -f "$f" "$shot"; }
  fi
  if [ ! -s "$shot" ] && [ -n "${DISPLAY:-}" ] && command -v import >/dev/null 2>&1; then
    timeout 25 import -window "$id" "$shot" 2>/dev/null && cropped=1
  fi
  if [ ! -s "$shot" ]; then
    echo "  no screenshot tool answered: Wayland needs grim or cosmic-screenshot, X11 needs" >&2
    echo "  ImageMagick (import). ffmpeg cannot grab pixels by itself." >&2
    rm -f "$shot"; return 1
  fi
  if [ "$cropped" = 1 ]; then mv -f "$shot" "$out"
  else ffmpeg -y -loglevel error -i "$shot" -vf "crop=$w:$h:$ox:$oy" "$out" 2>/dev/null; rm -f "$shot"; fi
  [ -s "$out" ] || { echo "  ffmpeg produced no crop of ${w}x${h} at $x,$y" >&2; return 1; }
}
count_colours() { # <window-id> -> distinct colours inside that window's rectangle
  # Only a viewable window id and its own rectangle make the count mean anything; a failed grab
  # prints 0 with a reason on stderr, so render_test says UNTESTED rather than BLANK.
  local crop=$LOGS/render-crop.png
  window_shot "$1" "$crop" || { echo 0; return 1; }
  count_pixels "$crop" 3
}

wine_version() { # <proton-dir> -> the wine build inside that runner, e.g. "wine-10.0.2"
  local w
  for w in "$1"/files/wine/bin/wine "$1"/files/bin/wine "$1"/files/lib/wine/wine; do
    [ -x "$w" ] && { "$w" --version 2>/dev/null | head -1; return; }
  done
  printf 'unknown\n'
}

wine_major() { # <proton-dir> -> major version number, the number the Gepard/WebView2 rules are about
  local v=$(wine_version "$1"); v=${v#wine-}; printf '%s' "${v%%[!0-9]*}"
}
browser_argv() { # one line per WebView2 process: its --type= and every GPU/sandbox switch it has.
  # Compared between runs (wine 10 vs wine 11, runtime versions, Local State settings) to see which
  # switches Chromium picks for itself versus what the app/loader passed to the browser process.
  local p a sw
  for p in $(pgrep -f 'msedgewebview2.exe' 2>/dev/null); do
    a=$(tr '\0' '\n' <"/proc/$p/cmdline" 2>/dev/null)
    printf '    pid %-8s type=%-13s %s\n' "$p" \
      "$(printf '%s\n' "$a" | sed -n 's/^--type=\([a-z-]*\)$/\1/p')" \
      "$(printf '%s\n' "$a" | grep -E '^--(disable-gpu|disable-gpu-compositing|in-process-gpu|use-gl|use-angle|angle|gpu-preference|gpu-rasterization|enable-gpu|software-rasterizer|sandbox|service-sandbox-type|vulkan|d3d|gl)[a-z-]*' | tr '\n' ' ')"
    sw=$(printf '%s\n' "$a" | grep -E '^--' | tr '\n' ' ')
    case "$sw" in
      *--type=*) ;;
      *) [ -n "$sw" ] && printf '      browser process flags: %s\n' "${sw:0:700}" ;;
    esac
  done
}

render_test() { # render_test <proton-dir> - does the patcher's WebView2 page actually paint?
  local dir=$1
  [ -x "$dir/proton" ] || { echo "$dir has no proton script"; return 1; }
  pick_measurer
  case "$MEASURER" in
    "cannot measure:"*)
      echo "  render probe unavailable: $MEASURER" >&2
      return 2
      ;;
  esac
  local pfx=$STATE/pfx/render-$(basename "$dir") log=$LOGS/render-$(basename "$dir").log
  if [ ! -f "$(realpfx "$pfx")/user.reg" ]; then
    # A fresh prefix has no WebView2 runtime or appcompat pins, so the patcher would never show a
    # window. Start from a copy of the configured launcher prefix and let Proton upgrade it.
    rm -rf "$pfx"
    if [ -f "$(realpfx "$LAUNCHER_PFX")/user.reg" ]; then cp -a --reflink=auto "$LAUNCHER_PFX" "$pfx"
    else mkdir -p "$pfx"; pfx_run "$dir" "$pfx" "$LOGS/render-pfx-$(basename "$dir").log" cmd /c ver; fi
  fi
  printf 'launcher under %s, runtime: %s\n' "$(basename "$dir")" "${WV2_OVERRIDE:-$WV2_FOLDER}"
  pick_measurer
  echo "  measure: $MEASURER"
  echo "  crop:    $LOGS/render-crop.png - look at the image before believing the number"
  PROTON_NO_D3D11=$(patcher_no_d3d11) pfx_run "$dir" "$pfx" "$log" "$GAME/HymnRO Patcher.exe" &
  PFX_JOBS="$PFX_JOBS $!"
  local id='' t ax ay aw ah cols best=0 n
  # wine 10 + the 109 runtime needs 5-9 minutes just to bring the window up (measured 2026-12-01),
  # so the ceiling is deliberately generous - a slow start must not read as a dead run.
  for t in $(seq 0 10 600); do
    [ "$t" -eq 0 ] || sleep 10
    # the launcher is the window whose class or name mentions patcher - see launcher_window()
    id=$(launcher_window)
    [ -n "$id" ] && break
    if [ $((t % 60)) -eq 0 ]; then
      printf '  waiting for WebView2 window: %ss elapsed (browser processes=%s)\n' \
        "$t" "$(pgrep -cf msedgewebview2.exe)"
    fi
  done
  if [ -z "$id" ]; then
    echo "  verdict: BLANK - no launcher window after ${t}s (webview2 procs=$(pgrep -cf msedgewebview2.exe))"
    echo "  windows on screen (why nothing matched):"; window_census
    tail -5 "$log" | sed 's/^/    /'; kill_pfx "$dir" "$pfx"; return 1
  fi
  echo "  launcher window detected after ${t}s; measuring immediately"
  # Sample repeatedly and keep the best count, printing the window id and geometry on every line so a
  # desktop-behind-an-unmapped-window reading is visible instead of being counted as paint.
  for n in $(seq 1 20); do
    [ "$n" = 1 ] || sleep 30
    read -r ax ay aw ah <<<"$(window_geom "$id")"
    cols=$(count_colours "$id")
    (( cols > best )) && best=$cols
    printf '  t=%-4s window %s at %s,%s %sx%s colours=%s (best %s) webview2 procs=%s\n' \
      "$(((n - 1) * 30))" "$id" "$ax" "$ay" "$aw" "$ah" "$cols" "$best" "$(pgrep -cf msedgewebview2.exe)"
    if [ $n = 1 ]; then echo "  wine: $(wine_version "$dir")"; browser_argv; fi
    (( best > 1500 )) && break
  done
  browser_argv
  kill_pfx "$dir" "$pfx"
  if (( best == 0 )); then
    echo "  verdict: UNTESTED - the pixel grab returned nothing; the reason is printed above (needs"
    echo "           ffmpeg plus grim/cosmic-screenshot on Wayland, or ImageMagick import on X11)"
    return 2
  fi
  if (( best > 200 )); then
    echo "  verdict: $(basename "$dir") PAINTS (best $best colours; blank page measures ~5)"; return 0
  fi
  echo "  verdict: $(basename "$dir") BLANK (best $best colours)"; return 1
}

# ------------------------------------------------------------------ phases
bold() { # bold <line> - highlighted line of advice; plain text when stdout is not a terminal
  if [ -t 1 ]; then printf '  \033[1;33m%s\033[0m\n' "$*"
  else printf '  %s\n' "$*"; fi
}
# Chromium's D3D11 (ANGLE) path under Wine/DXVK is what makes the WebView2 page take ~5 minutes to
# paint. Hiding D3D11 from the patcher makes it fall back to software and paint in seconds, with the
# pointer still on top. HYMNRO_PATCHER_GPU=1 restores the slow GPU path. Patcher only: never the client.
patcher_no_d3d11() { [ "${HYMNRO_PATCHER_GPU:-0}" = 1 ] && echo 0 || echo 1; }
start_patcher() { # start_patcher <runner> <prefix> -> backgrounds the patcher UI, remembers its pid
  PROTON_NO_D3D11=$(patcher_no_d3d11) pfx_run "$1" "$2" "$LOGS/patcher.log" "$GAME/HymnRO Patcher.exe" &
  PATCHER_PID=$!   # the umu-run wrapper: it exits when the wine app exits
  PFX_JOBS="$PFX_JOBS $PATCHER_PID"
  printf 'patcher starting on %s (log %s)\n' "$(basename "$1")" "$LOGS/patcher.log"
  bold 'The patcher page is drawn in software and should appear within a few seconds.'
}

# Wine draws at 96 dpi regardless of the desktop scale, so on a high-resolution panel (XWayland
# reports native pixels) the patcher and client come up tiny. Raise Wine's DPI in each prefix;
# HYMNRO_DPI=<n> overrides the guess (96 = leave Wine alone).
display_dpi() {
  [ -n "${HYMNRO_DPI:-}" ] && { printf '%s' "$HYMNRO_DPI"; return; }
  local w
  w=$(xrandr 2>/dev/null | awk '/\*/ {split($1, a, "x"); print a[1]; exit}')
  case "${w:-0}" in
    ''|*[!0-9]*) w=0 ;;
  esac
  if   (( w >= 3200 )); then echo 192
  elif (( w >= 2560 )); then echo 144
  else echo 96; fi
}
apply_dpi() {
  local dpi cur p r rp prev='' pdpi
  dpi=$(display_dpi)
  [[ $dpi =~ ^[0-9]+$ ]] && (( dpi >= 96 && dpi <= 480 )) || { echo "HYMNRO_DPI=$dpi is not 96-480; ignored" >&2; return 0; }
  for pp in "$CLIENT_PFX:$CLIENT_RUNNER:${HYMNRO_CLIENT_DPI:-$dpi}" "$LAUNCHER_PFX:$LAUNCHER_RUNNER:$dpi"; do
    pdpi=${pp##*:}; pp=${pp%:*}
    p=${pp%%:*}; r=${pp##*:}; rp=$(realpfx "$p")
    [ -f "$rp/user.reg" ] || continue
    [ "$rp" = "$prev" ] && continue
    prev=$rp
    cur=$(awk '/^\[Software\\\\Wine\\\\Fonts\]/ {f=1; next} /^\[/ {f=0} f && /^"LogPixels"=/ {sub(/.*dword:/, ""); print $0; exit}' "$rp/user.reg" 2>/dev/null)
    cur=$((16#${cur:-60}))
    [ "$cur" = "$pdpi" ] && continue
    echo "setting Wine DPI $pdpi in $(basename "$p") (was $cur)"
    # Wine takes the system DPI from the hardware-profile key and rewrites the other two from it
    for k in 'HKLM\System\CurrentControlSet\Hardware Profiles\Current\Software\Fonts' \
             'HKCU\Control Panel\Desktop' 'HKCU\Software\Wine\Fonts'; do
      umu_run "$r" "$p" run reg add "$k" /v LogPixels /t REG_DWORD /d "$pdpi" /f >/dev/null 2>&1 ||
        echo "  could not set the DPI in $(basename "$p")" >&2
    done
  done
}

ensure_client_dpi_compat() {
  local layers='HKCU\Software\Microsoft\Windows NT\CurrentVersion\AppCompatFlags\Layers'
  local registry flags
  if [ $# -gt 0 ]; then
    registry=$1
  else
    registry=$(umu_run "$CLIENT_RUNNER" "$CLIENT_PFX" run reg query "$layers") || {
      echo "Could not read the client compatibility settings." >&2
      return 1
    }
  fi
  flags=$(printf '%s\n' "$registry" | awk '
    tolower($1) == "hymnro.exe" {
      if ($2 != "REG_SZ") exit 1
      $1 = $2 = ""
      sub(/^[[:space:]]+/, "")
      print
      exit
    }') || {
    echo "The HymnRO.exe compatibility setting is not a string." >&2
    return 1
  }
  case " $flags " in *" DPIUNAWARE "*) return 0 ;; esac
  flags="${flags:+$flags }DPIUNAWARE"
  umu_run "$CLIENT_RUNNER" "$CLIENT_PFX" run reg add "$layers" \
    /v 'HymnRO.exe' /t REG_SZ /d "$flags" /f >/dev/null || {
      echo "Could not enable DPI scaling for the HymnRO client." >&2
      return 1
    }
}

case "$MODE" in ui|patch|play|setup|client) apply_dpi ;; esac

case "$MODE" in
check)   check; exit $? ;;
gepard)
  activate_graphics_selection
  gepard_test "$cand"
  exit $?
  ;;
render)  render_test "$cand"; exit $? ;;

resetprofile) reset_profile; exit $? ;;

setup)
  setup_exe=''
  for name in Setup.exe opensetup.exe OpenSetup.exe; do
    if [ -f "$GAME/$name" ]; then setup_exe="$GAME/$name"; break; fi
  done
  [ -n "$setup_exe" ] || {
    echo "no Setup.exe or opensetup.exe found in $GAME" >&2
    exit 1
  }
  echo "starting HymnRO setup on $(basename "$CLIENT_RUNNER")"
  activate_graphics_selection
  pfx_run "$CLIENT_RUNNER" "$CLIENT_PFX" "$LOGS/setup.log" "$setup_exe"
  ;;

wine)
  umu_run "$LAUNCHER_RUNNER" "$LAUNCHER_PFX" run "$@"
  ;;

ui)
  if [ "$RELAY" = 0 ]; then ui_runner=$CLIENT_RUNNER ui_pfx=$CLIENT_PFX; else ui_runner=$LAUNCHER_RUNNER ui_pfx=$LAUNCHER_PFX; fi
  start_patcher "$ui_runner" "$ui_pfx"
  wait "$PATCHER_PID"
  # closing the patcher must leave nothing behind: stray WebView2/wine processes would make the
  # launcher report "patcher is already running"
  kill_pfx "$ui_runner" "$ui_pfx"
  ;;

patch)
  before=$(wc -l < "$GAME/HymnPatch.log" 2>/dev/null || echo 0)
  start_patcher "$LAUNCHER_RUNNER" "$LAUNCHER_PFX"
  # the 2026-11-25 build keeps running after patching (it waits on its login UI), which
  # would hold the prefix forever, so watch the log and then tear the tree down.
  for _ in $(seq 1 900); do
    sleep 2
    tail -n +"$((before + 1))" "$GAME/HymnPatch.log" 2>/dev/null |
      grep -qE "Up to date|pending|complete|failed|error" && break
  done
  kill_pfx "$LAUNCHER_RUNNER" "$LAUNCHER_PFX"
  echo "patch phase:"; tail -n +$((before + 1)) "$GAME/HymnPatch.log" 2>/dev/null | tail -5
  ;;

client)
  [ -r "$tokenfile" ] || { echo "no launch file at $tokenfile - the patcher is the only source of a token" >&2; exit 1; }
  ensure_client_dpi_compat || exit 1
  read -r token userid < "$tokenfile"
  shred -u "$tokenfile" 2>/dev/null || rm -f "$tokenfile"
  echo "starting HymnRO.exe on $(basename "$CLIENT_RUNNER")"
  echo "(this token came from HymnRO Patcher.exe; a client without one quits by itself)"
  activate_graphics_selection
  pfx_run "$CLIENT_RUNNER" "$CLIENT_PFX" "$LOGS/client.log" \
      "$GAME/HymnRO.exe" 1rag1 "-t:$token" "$userid" G Ragnarok
  echo "client exited; tail:"; tail -5 "$LOGS/client.log"
  ;;

play)
  check || {
    echo "  not starting - fix those first."
    echo "  WebView2 folder wrong or missing: ./installer_hymnro_debian.sh --webview2-dir <folder holding msedgewebview2.exe>"
    exit 1
  }
  ensure_client_dpi_compat "$CLIENT_COMPAT_LAYERS" || exit 1
  echo
  if [ "$RELAY" = 0 ]; then
    # one prefix for both stages: it then has to carry the WebView2 runtime too, and the installer
    # only fills the launcher prefix - say so instead of letting the patcher throw on start.
    wv2_present "$CLIENT_PFX" || {
      echo "--single/--no-relay needs the WebView2 runtime inside $CLIENT_PFX; the installer puts it in $LAUNCHER_PFX."
      echo "copy it across (~1 GB):"
      echo "  cp -a '$(realpfx "$LAUNCHER_PFX")/drive_c/Program Files (x86)/Microsoft/EdgeWebView' '$(realpfx "$CLIENT_PFX")/drive_c/Program Files (x86)/Microsoft/'"
      echo "or drop --single: the default is two prefixes on one build with the token relayed."
      exit 1
    }
    activate_graphics_selection
    start_patcher "$CLIENT_RUNNER" "$CLIENT_PFX"
    echo "log in, pick the account, press Run; the client starts in the same prefix."
    wait
    exit
  fi
  logmark=$(wc -l < "$GAME/HymnPatch.log" 2>/dev/null || echo 0)
  start_patcher "$LAUNCHER_RUNNER" "$LAUNCHER_PFX"
  echo "log in, pick the account, press Run."
  echo "waiting up to 15 min for the patcher to spawn HymnRO.exe"
  echo "(once an update finishes the patcher exits and asks to be restarted - this script restarts it)"
  argv=(); restarts=0
  for _ in $(seq 1 900); do
    for p in $(pgrep -x 'HymnRO.exe' 2>/dev/null); do
      [ -r "/proc/$p/cmdline" ] || continue
      cl=$(tr '\0' '\n' < "/proc/$p/cmdline" 2>/dev/null)
      printf '%s\n' "$cl" | grep -q -- '-t:' || continue
      mapfile -t argv < <(printf '%s\n' "$cl")
      break 2
    done
    if ! kill -0 "$PATCHER_PID" 2>/dev/null; then
      # only an update that actually applied files justifies a restart; a patcher the player
      # closed (nothing pending) ends the session
      if ! tail -n +"$((logmark + 1))" "$GAME/HymnPatch.log" 2>/dev/null | grep -qE '[1-9][0-9]* pending'; then
        echo "patcher closed - nothing was updated, not restarting it."
        kill_pfx "$LAUNCHER_RUNNER" "$LAUNCHER_PFX"
        exit 0
      fi
      if [ $restarts -ge 2 ]; then
        echo "the patcher exited again after $restarts restarts; giving up. Patcher log tail:"
        tail -8 "$LOGS/patcher.log"
        break
      fi
      restarts=$((restarts + 1))
      echo "patcher exited (that is what it does when an update completes) - restarting it ($restarts/2) ..."
      sleep 2
      logmark=$(wc -l < "$GAME/HymnPatch.log" 2>/dev/null || echo 0)
      start_patcher "$LAUNCHER_RUNNER" "$LAUNCHER_PFX"
    fi
    sleep 1
  done
  if [ ${#argv[@]} -eq 0 ]; then
    echo "nothing captured. Patcher log tail:"; tail -8 "$LOGS/patcher.log"
    kill_pfx "$LAUNCHER_RUNNER" "$LAUNCHER_PFX"
    exit 1
  fi
  args=("${argv[@]:1}")
  echo "captured launch: HymnRO.exe ${args[*]/-t:SSO_*/-t:SSO_<hidden>}"
  echo "stopping the wine-11 client (Gepard rejects it) and the patcher ..."
  kill_pfx "$LAUNCHER_RUNNER" "$LAUNCHER_PFX"
  sleep 3
  echo "relaunching the same command line on $(basename "$CLIENT_RUNNER") ..."
  activate_graphics_selection
  pfx_run "$CLIENT_RUNNER" "$CLIENT_PFX" "$LOGS/client.log" "$GAME/HymnRO.exe" "${args[@]}"
  echo "client exited; log tail:"; tail -8 "$LOGS/client.log"
  ;;
esac
