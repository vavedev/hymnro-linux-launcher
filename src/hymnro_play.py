"""HymnRO launcher backend: play, patch, setup, check and the probes. Config: ~/.config/hymnro/linux.env.

Two builds, two prefixes: gepard.dll rejects Wine 11 (the client needs Wine 10 or older) while the
patcher's WebView2 page has only ever been seen painting on a Wine 11 build (dwproton-11.0-16). The
patcher spawns the client with its launch arguments and those arguments carry the SSO token, so the
token is captured from /proc and the same command line is replayed in the client prefix.
"""

import argparse
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

from hymnro_check import check
from hymnro_probe import Probe
from hymnro_profile import reset_profile
from hymnro_relay import find_client_launch, run_split_session
from hymnro_session import (GAME_FILES, GEPARD_CLIENT_RUNNER, ConfigError, Session,
                            parse_config)


def build_parser():
    parser = argparse.ArgumentParser(prog="hymnro-run", description=__doc__.splitlines()[0])
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--ui", action="store_true", help="patcher UI only (login, SETUP, Run)")
    mode.add_argument("--setup", action="store_true", help="open Setup.exe / opensetup.exe in the client prefix")
    mode.add_argument("--patch", action="store_true",
                      help="update only: watch HymnPatch.log, then tear the wine tree down (no login)")
    mode.add_argument("--client", metavar="FILE",
                      help='replay a captured launch: FILE holds "token userid"')
    mode.add_argument("--check", action="store_true", help="preflight report, starts nothing")
    mode.add_argument("--reset-profile", action="store_true", help="park the patcher's WebView2 profile; login survives")
    mode.add_argument("--gepard-test", metavar="DIR", help="is this Proton build accepted by Gepard? exit 1 = no")
    mode.add_argument("--render-test", metavar="DIR", help="does the patcher's WebView2 page paint under this build?")
    mode.add_argument("--wine", nargs=argparse.REMAINDER, metavar="CMD", help="run a wine command in the launcher prefix")
    parser.add_argument("--single", action="store_true", help="one prefix for patcher and client (no token relay)")
    parser.add_argument("--game-dir", help="use this game folder instead of the configured path")
    parser.add_argument("--devtools", action="store_true", help="ask WebView2 for a CDP port on 127.0.0.1:9222")
    parser.add_argument("--nvidia", action="store_true", help="use NVIDIA PRIME offload for the client")
    return parser


def mode_of(args):
    for name in ("ui", "setup", "patch", "check", "reset_profile"):
        if getattr(args, name):
            return name
    for name in ("client", "gepard_test", "render_test", "wine"):
        if getattr(args, name) is not None:
            return name
    return "play"


def line_count(path):
    try:
        return len(Path(path).read_text(errors="replace").splitlines())
    except OSError:
        return 0


def new_lines(path, before):
    try:
        return Path(path).read_text(errors="replace").splitlines()[before:]
    except OSError:
        return []


def tail(path, count):
    try:
        return Path(path).read_text(errors="replace").splitlines()[-count:]
    except OSError:
        return []


def hide_token(arguments):
    return " ".join("-t:<hidden>" if argument.startswith("-t:") else argument for argument in arguments)


class Launcher:
    def __init__(self, session):
        self.s = session
        self.say = session.say

    def start_patcher(self, runner, prefix):
        s = self.s
        log = s.logs / "patcher.log"
        # Chromium's D3D11 (ANGLE) path under Wine/DXVK is what makes the WebView2 page take ~5 minutes to
        # paint; hiding D3D11 from the patcher makes it paint in software within seconds. Patcher only.
        no_d3d11 = "0" if s.env.get("HYMNRO_PATCHER_GPU") == "1" else "1"
        job = s.pfx_run(runner, prefix, log, s.game / "HymnRO Patcher.exe",
                        extra_env={"PROTON_NO_D3D11": no_d3d11})
        self.say(f"patcher starting on {Path(runner).name} (log {log})")
        self.say("  The patcher page is drawn in software and should appear within a few seconds.")
        return job

    def run_client(self, arguments):
        s = self.s
        log = s.logs / "client.log"
        s.activate_graphics()
        job = s.pfx_run(s.client_runner, s.client_pfx, log, s.game / "HymnRO.exe", *arguments)
        job.wait()
        return log

    # ---------------------------------------------------------------- modes
    def setup(self):
        s = self.s
        exe = next((s.game / name for name in ("Setup.exe", "opensetup.exe", "OpenSetup.exe")
                    if (s.game / name).is_file()), None)
        if not exe:
            s.complain(f"no Setup.exe or opensetup.exe found in {s.game}")
            return 1
        self.say(f"starting HymnRO setup on {Path(s.client_runner).name}")
        s.activate_graphics()
        s.pfx_run(s.client_runner, s.client_pfx, s.logs / "setup.log", exe).wait()
        return 0

    def ui(self):
        s = self.s
        runner, prefix = (s.launcher_runner, s.launcher_pfx) if s.relay else (s.client_runner, s.client_pfx)
        self.start_patcher(runner, prefix).wait()
        # closing the patcher must leave nothing behind: stray WebView2/wine processes would make the
        # launcher report "patcher is already running"
        s.kill_prefix(runner, prefix)
        return 0

    def patch(self):
        s = self.s
        log = s.game / "HymnPatch.log"
        before = line_count(log)
        self.start_patcher(s.launcher_runner, s.launcher_pfx)
        # this patcher build keeps running after patching (it waits on its login UI), which would hold the
        # prefix forever, so watch the log and then tear the tree down
        for _ in range(900):
            time.sleep(2)
            if any(re.search(r"Up to date|pending|complete|failed|error", line) for line in new_lines(log, before)):
                break
        s.kill_prefix(s.launcher_runner, s.launcher_pfx)
        self.say("patch phase:")
        for line in new_lines(log, before)[-5:]:
            self.say(line)
        return 0

    def client(self, token_file):
        s = self.s
        token_path = Path(token_file)
        if not os.access(token_path, os.R_OK):
            s.complain(f"no launch file at {token_file} - the patcher is the only source of a token")
            return 1
        if not s.ensure_client_dpi_compat():
            return 1
        parts = token_path.read_text().split()
        if len(parts) < 2:
            s.complain(f"{token_file} must hold a token and a user id")
            return 1
        token, user_id = parts[0], parts[1]
        if shutil.which("shred"):
            subprocess.run(["shred", "-u", str(token_path)], stderr=subprocess.DEVNULL, check=False)
        token_path.unlink(missing_ok=True)
        self.say(f"starting HymnRO.exe on {Path(s.client_runner).name}")
        self.say("(this token came from HymnRO Patcher.exe; a client without one quits by itself)")
        log = self.run_client(["1rag1", f"-t:{token}", user_id, "G", "Ragnarok"])
        self.say("client exited; tail:")
        for line in tail(log, 5):
            self.say(line)
        return 0

    def play(self):
        s = self.s
        if check(s) != 0:
            self.say("  not starting - fix those first.")
            self.say("  WebView2 folder wrong or missing: re-run Install HymnRO Runners, or run the launcher backend "
                     "with --webview2-dir <folder holding msedgewebview2.exe>")
            return 1
        if not s.ensure_client_dpi_compat(s.client_compat_layers):
            return 1
        self.say()
        if not s.relay:
            return self.play_single()
        return self.play_split()

    def play_single(self):
        s = self.s
        if not s.wv2_present(s.client_pfx):
            self.say(f"--single/--no-relay needs the WebView2 runtime inside {s.client_pfx}; the installer puts it in {s.launcher_pfx}.")
            self.say("copy it across (~1 GB):")
            self.say(f"  cp -a '{s.pfx_root(s.launcher_pfx)}/drive_c/Program Files (x86)/Microsoft/EdgeWebView' "
                     f"'{s.pfx_root(s.client_pfx)}/drive_c/Program Files (x86)/Microsoft/'")
            self.say("or drop --single: the default is two prefixes on one build with the token relayed.")
            return 1
        s.activate_graphics()
        self.start_patcher(s.client_runner, s.client_pfx).wait()
        return 0

    def play_split(self):
        s = self.s
        backend = SplitBackend(self)
        self.say("log in, pick the account, press Run.")
        self.say("waiting up to 15 min for the patcher to spawn HymnRO.exe")
        self.say("(once an update finishes the patcher exits and asks to be restarted - this restarts it)")
        try:
            return run_split_session(backend, s.game / "HymnPatch.log")
        except (TimeoutError, RuntimeError, ValueError) as error:
            s.complain(f"{error}. Patcher log tail:")
            for line in tail(s.logs / "patcher.log", 8):
                s.complain(line)
            return 1

    def reset_profile(self):
        s = self.s
        if Probe(s).pids_matching(r"HymnRO Patcher\.exe"):
            s.complain("the patcher is still running - close it first, it holds the profile")
            return 1
        try:
            parked = reset_profile(Path(s.launcher_pfx))
        except (OSError, RuntimeError) as error:
            s.complain(str(error))
            return 1
        self.say(f"  WebView2 profile parked in {parked}")
        self.say("  the launcher builds a new one on its next start; login untouched (login.protected, not this folder)")
        return 0

    def wine(self, command):
        s = self.s
        if not command:
            s.complain("usage: --wine CMD...")
            return 1
        return subprocess.call([s.umu, *command], cwd=s.game,
                               env=s.umu_env(s.launcher_runner, s.launcher_pfx, "run"))


class SplitBackend:
    """What run_split_session needs: the patcher and client run in separate prefixes."""

    def __init__(self, launcher):
        self.launcher = launcher
        self.s = launcher.s
        self.announced = False

    def start_patcher(self):
        s = self.s
        return self.launcher.start_patcher(s.launcher_runner, s.launcher_pfx)

    def find_client(self):
        s = self.s
        argv = find_client_launch(s.proc, Path(s.launcher_pfx))
        if argv and not self.announced:
            self.announced = True
            self.launcher.say(f"captured launch: HymnRO.exe {hide_token(argv[1:])}")
        return argv

    def stop_patcher(self):
        s = self.s
        self.launcher.say("stopping the patcher and its wine tree ...")
        s.kill_prefix(s.launcher_runner, s.launcher_pfx)

    def start_client(self, arguments):
        s = self.s
        time.sleep(3)
        self.launcher.say(f"relaunching the same command line on {Path(s.client_runner).name} ...")
        log = self.launcher.run_client(arguments)
        self.launcher.say("client exited; log tail:")
        for line in tail(log, 8):
            self.launcher.say(line)
        return 0

    def report(self, message):
        self.launcher.say(message)


def load_session(args, environ=None):
    environ = os.environ if environ is None else environ
    conf = Path(environ.get("HYMNRO_CONF") or Path.home() / ".config/hymnro/linux.env")
    if not os.access(conf, os.R_OK):
        raise ConfigError(f"no config at {conf} - run Install HymnRO Runners in the launcher first")
    config = parse_config(conf.read_text(errors="replace"))
    if args.game_dir:
        config["HYMNRO_GAME"] = args.game_dir
    session = Session(config, environ)
    if not session.game.is_dir():
        raise ConfigError(
            f"HYMNRO_GAME={session.game} (from {conf}) does not exist. The client folder moved or was renamed:\n"
            "  choose the game folder in the launcher (or edit the config)")
    session.relay = session.relay and not args.single
    if args.devtools:
        port = session.env.get("HYMNRO_DEVTOOLS_PORT", "9222")
        session.devtools_args = f"--remote-debugging-port={port} --remote-allow-origins=*"
    session.find_umu()
    return session


def main(argv=None):
    try:
        sys.stdout.reconfigure(line_buffering=True)
    except (AttributeError, ValueError):
        pass
    args = build_parser().parse_args(argv)
    mode = mode_of(args)
    try:
        session = load_session(args)
        if mode in ("setup", "client", "play", "gepard_test", "check"):
            if not session.select_graphics(args.nvidia, report_nvidia=mode == "check"):
                return 1
        elif args.nvidia and not session.select_graphics(True):
            return 1
        if args.devtools:
            session.say(f"patcher Chromium on http://127.0.0.1:{session.env.get('HYMNRO_DEVTOOLS_PORT', '9222')}/ (chrome://inspect)")
        if session.nvidia_selected and mode in ("play", "client"):
            nvidia_runner = session.state / "runners" / GEPARD_CLIENT_RUNNER
            if not (nvidia_runner / "proton").is_file():
                session.complain("NVIDIA client launches require GE-Proton10-22 to avoid Gepard's debugger prompt.")
                session.complain("Install it with Install HymnRO Runners in the launcher (client runner GE-Proton10-22)")
                return 1
            session.client_runner = str(nvidia_runner)
            session.say("NVIDIA client runner: GE-Proton10-22 (Gepard-compatible)")
        if mode != "check":
            for name in GAME_FILES:
                if not (session.game / name).is_file():
                    session.complain(f"recognized HymnRO game file missing: {session.game / name}")
                    return 1
        if mode == "play" and not session.relay and session.nvidia_selected:
            session.complain("--nvidia cannot be used with --single: the patcher and client share one Wine launch.")
            session.complain("Use the default token-relay mode so only HymnRO.exe is launched with NVIDIA offload.")
            return 1
        session.logs.mkdir(parents=True, exist_ok=True)
        if mode in ("ui", "patch", "play", "setup", "client"):
            session.apply_dpi()
        launcher = Launcher(session)
        if mode == "check":
            return check(session)
        if mode == "gepard_test":
            session.activate_graphics()
            return Probe(session).gepard_test(args.gepard_test)
        if mode == "render_test":
            return Probe(session).render_test(args.render_test)
        if mode == "client":
            return launcher.client(args.client)
        if mode == "wine":
            return launcher.wine(args.wine)
        return getattr(launcher, mode)()
    except ConfigError as error:
        print(error, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
