"""Runner probes: does a Proton build paint the patcher's WebView2 page, and does Gepard accept it.

Measuring needs a window rectangle (xwininfo), window ownership (xprop), pixels (a compositor
screenshot: grim/cosmic-screenshot or the GNOME portal on Wayland, ImageMagick `import` on X11) and
ffmpeg to crop. Nothing is raised or focused: the crop is the screen exactly as it stands.
"""

import os
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path


def _which(name):
    return shutil.which(name)


def pick_measurer(env=None):
    """One line naming the measurement path, or what is missing from it (`cannot measure: ...`)."""
    env = os.environ if env is None else env
    wayland, display = env.get("WAYLAND_DISPLAY"), env.get("DISPLAY")
    shot = ""
    if not wayland and not display:
        return "cannot measure: no graphical session (DISPLAY or WAYLAND_DISPLAY unset)"
    if wayland:
        if _which("grim"):
            shot = "grim"
        elif _which("cosmic-screenshot"):
            shot = "cosmic-screenshot"
        elif _which("gdbus"):
            shot = "xdg-desktop-portal (GNOME)"
    elif _which("import"):
        shot = "import (ImageMagick)"
    if not shot:
        return "cannot measure: no screenshot tool (Wayland needs grim/cosmic-screenshot, X11 needs import)"
    for tool, package in (("xwininfo", "xwininfo missing (x11-utils)"), ("xprop", "xprop missing (x11-utils)"),
                          ("ffmpeg", "ffmpeg missing")):
        if not _which(tool):
            return f"cannot measure: {package}"
    return f"xwininfo + xprop + {shot} + ffmpeg colour count"


def count_colours(rgb, step=3):
    """Distinct colours among every step-th pixel of raw rgb24 data (a lower bound)."""
    return len({rgb[i:i + 3] for i in range(0, len(rgb) - 2, 3 * step)})


def _geometry(info):
    def number(label):
        match = re.search(rf"^\s*{label}:\s*(-?\d+)", info, re.M)
        return int(match.group(1)) if match else 0
    return (number("Absolute upper-left X"), number("Absolute upper-left Y"),
            number("Width"), number("Height"))


class Probe:
    def __init__(self, session):
        self.s = session
        self.say = session.say

    def tool(self, argv, timeout=15):
        try:
            return subprocess.run(argv, env=self.s.env, text=True, stdout=subprocess.PIPE,
                                  stderr=subprocess.DEVNULL, timeout=timeout).stdout
        except (OSError, subprocess.SubprocessError):
            return ""

    # ------------------------------------------------------------ processes
    def pids_matching(self, pattern):
        regex = re.compile(pattern)
        found = []
        for entry in self.s.proc.iterdir():
            if entry.name.isdecimal():
                try:
                    cmdline = (entry / "cmdline").read_bytes().replace(b"\0", b" ").decode("utf-8", "replace")
                except OSError:
                    continue
                if regex.search(cmdline) and int(entry.name) != os.getpid():
                    found.append(int(entry.name))
        return found

    def webview_count(self):
        return len(self.pids_matching(r"msedgewebview2\.exe"))

    def process_named(self, name):
        for entry in self.s.proc.iterdir():
            if entry.name.isdecimal():
                try:
                    if (entry / "comm").read_text().strip() == name[:15]:
                        return True
                except OSError:
                    continue
        return False

    # ------------------------------------------------------------ windows
    def window_ids(self):
        return re.findall(r"^\s+(0x[0-9a-f]+) ", self.tool(["xwininfo", "-root", "-tree"]), re.M)

    def window_pid(self, wid):
        tokens = self.tool(["xprop", "-id", wid, "_NET_WM_PID"]).split()
        return int(tokens[-1]) if tokens and tokens[-1].isdecimal() else None

    def launcher_window(self):
        """Largest viewable window owned by the patcher or its WebView2 processes."""
        pids = set(self.pids_matching(r"HymnRO Patcher\.exe") + self.pids_matching(r"msedgewebview2\.exe"))
        if not pids:
            return None
        best, best_id = 0, None
        for wid in self.window_ids():
            if self.window_pid(wid) not in pids:
                continue
            info = self.tool(["xwininfo", "-id", wid])
            if "Map State: IsViewable" not in info:
                continue
            _, _, width, height = _geometry(info)
            if width * height > best:
                best, best_id = width * height, wid
        return best_id

    def census(self):
        for wid in self.window_ids():
            names = " ".join(self.tool(["xprop", "-id", wid, "WM_CLASS", "WM_NAME"]).split("\n"))[:80]
            self.say(f"    {wid} pid={self.window_pid(wid)!s:<8} {names}")

    def window_geom(self, wid):
        return _geometry(self.tool(["xwininfo", "-id", wid]))

    def desk_geom(self):
        return _geometry(self.tool(["xwininfo", "-root"]))

    # ------------------------------------------------------------ pixels
    def screenshot(self, wid, geometry, desktop, target):
        """Fill target with a screenshot; returns 'window' for a ready crop or 'desktop' for a full grab."""
        env = self.s.env
        x, y, width, height = geometry
        wayland = bool(env.get("WAYLAND_DISPLAY"))
        if wayland and _which("grim"):
            if desktop[0] == 0 and desktop[1] == 0:
                if self.run_timeout(["grim", "-g", f"{width}x{height}+{x}+{y}", str(target)], 25) and target.stat().st_size:
                    return "window"
            else:
                self.run_timeout(["grim", str(target)], 25)
        elif wayland and _which("cosmic-screenshot"):
            folder = target.parent
            before = set(folder.glob("*.png"))
            self.run_timeout(["cosmic-screenshot", "--interactive=false", "--notify=false",
                              "--save-dir", str(folder)], 25)
            new = sorted(set(folder.glob("*.png")) - before - {target}, key=lambda p: p.stat().st_mtime)
            if new:
                new[-1].replace(target)
        if wayland and not (target.exists() and target.stat().st_size) and _which("gdbus"):
            if self.portal_screenshot(target):
                return "desktop"
        if env.get("DISPLAY") and not (target.exists() and target.stat().st_size) and _which("import"):
            if self.run_timeout(["import", "-window", wid, str(target)], 25):
                return "window"
        return "desktop" if target.exists() and target.stat().st_size else None

    def run_timeout(self, argv, timeout):
        try:
            return subprocess.run(argv, env=self.s.env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                  timeout=timeout).returncode == 0
        except (OSError, subprocess.SubprocessError):
            return False

    def portal_screenshot(self, target):
        """GNOME refuses direct screenshots; the portal saves one under ~/Pictures, which is moved away."""
        pictures = Path((self.tool(["xdg-user-dir", "PICTURES"]).strip()) or Path.home() / "Pictures")
        pictures.mkdir(parents=True, exist_ok=True)
        marker = time.time()
        self.run_timeout(["gdbus", "call", "--session", "--dest", "org.freedesktop.portal.Desktop",
                          "--object-path", "/org/freedesktop/portal/desktop",
                          "--method", "org.freedesktop.portal.Screenshot.Screenshot",
                          "", "{'interactive': <false>}"], 10)
        for _ in range(20):
            new = [p for p in pictures.glob("*.png") if p.stat().st_mtime >= marker]
            if new:
                time.sleep(0.3)
                new[0].replace(target)
                return True
            time.sleep(0.5)
        return False

    def window_pixels(self, wid):
        """Raw rgb24 of the window's rectangle, or None with the reason printed."""
        x, y, width, height = geometry = self.window_geom(wid)
        if width <= 2 or height <= 2:
            self.say(f"  window {wid} has no geometry")
            return None
        desktop = self.desk_geom()
        dx, dy, dw, dh = desktop
        if dw > 2 and dh > 2:
            if x + width <= dx or y + height <= dy or x >= dx + dw or y >= dy + dh:
                self.say(f"  window {wid} is nowhere near the desktop rectangle {dx},{dy} {dw}x{dh}:"
                         " move it on screen first")
                return None
            if x < dx or y < dy or x + width > dx + dw or y + height > dy + dh:
                self.say(f"  window {wid} hangs off the desktop rectangle {dx},{dy} {dw}x{dh}:"
                         " put the whole window on one output")
                return None
        elif x < 0 or y < 0:
            self.say(f"  window {wid} is at {x},{y} and there is no desktop rectangle to check that against")
            return None
        if not _which("ffmpeg"):
            self.say("  ffmpeg missing: cannot crop or count pixels")
            return None
        with tempfile.TemporaryDirectory(prefix="hymnro-shot-") as temporary:
            target = Path(temporary) / "shot.png"
            kind = self.screenshot(wid, geometry, desktop, target)
            if not kind:
                self.say("  no screenshot tool answered: Wayland needs grim or cosmic-screenshot, X11 needs"
                         " ImageMagick (import). ffmpeg cannot grab pixels by itself.")
                return None
            crop = [] if kind == "window" else ["-vf", f"crop={width}:{height}:{x - dx}:{y - dy}"]
            crop_png = self.s.logs / "render-crop.png"
            subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(target), *crop, str(crop_png)],
                           stderr=subprocess.DEVNULL, stdout=subprocess.DEVNULL, timeout=60)
            if not crop_png.is_file() or not crop_png.stat().st_size:
                self.say(f"  ffmpeg produced no crop of {width}x{height} at {x},{y}")
                return None
            return subprocess.run(
                ["ffmpeg", "-loglevel", "error", "-i", str(crop_png), "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=60).stdout

    def colours(self, wid):
        pixels = self.window_pixels(wid)
        return count_colours(pixels) if pixels else 0

    # ------------------------------------------------------------ probes
    def make_probe_prefix(self, runner, prefix, log, *, copy_launcher):
        if (self.s.pfx_root(prefix) / "user.reg").is_file():
            return
        if copy_launcher and (self.s.pfx_root(self.s.launcher_pfx) / "user.reg").is_file():
            # a fresh prefix has no WebView2 runtime or appcompat pins, so the patcher would never show a window
            shutil.rmtree(prefix, ignore_errors=True)
            subprocess.run(["cp", "-a", "--reflink=auto", str(self.s.launcher_pfx), str(prefix)], check=False)
        else:
            Path(prefix).mkdir(parents=True, exist_ok=True)
            self.s.pfx_run(runner, prefix, log, "cmd", "/c", "ver").wait()

    def render_test(self, runner):
        s = self.s
        runner = Path(runner)
        if not (runner / "proton").is_file():
            self.say(f"{runner} has no proton script")
            return 1
        measurer = pick_measurer(s.env)
        if measurer.startswith("cannot measure:"):
            s.complain(f"  render probe unavailable: {measurer}")
            return 2
        prefix = s.state / "pfx" / f"render-{runner.name}"
        log = s.logs / f"render-{runner.name}.log"
        self.make_probe_prefix(runner, prefix, s.logs / f"render-pfx-{runner.name}.log", copy_launcher=True)
        self.say(f"launcher under {runner.name}, runtime: {s.wv2_override or s.wv2_folder}")
        self.say(f"  measure: {measurer}")
        self.say(f"  crop:    {s.logs / 'render-crop.png'} - look at the image before believing the number")
        s.pfx_run(runner, prefix, log, s.game / "HymnRO Patcher.exe",
                  extra_env={"PROTON_NO_D3D11": "0" if s.env.get("HYMNRO_PATCHER_GPU") == "1" else "1"})
        wid, waited = None, 0
        # wine 10 + the 109 runtime needs 5-9 minutes to bring the window up, so a slow start must not read as a dead run
        for waited in range(0, 601, 10):
            if waited:
                time.sleep(10)
            wid = self.launcher_window()
            if wid:
                break
            if waited % 60 == 0:
                self.say(f"  waiting for WebView2 window: {waited}s elapsed (browser processes={self.webview_count()})")
        if not wid:
            self.say(f"  verdict: BLANK - no launcher window after {waited}s (webview2 procs={self.webview_count()})")
            self.say("  windows on screen (why nothing matched):")
            self.census()
            s.kill_prefix(runner, prefix)
            return 1
        self.say(f"  launcher window detected after {waited}s; measuring immediately")
        best = 0
        for n in range(1, 21):
            if n > 1:
                time.sleep(30)
            x, y, width, height = self.window_geom(wid)
            count = self.colours(wid)
            best = max(best, count)
            self.say(f"  t={(n - 1) * 30:<4} window {wid} at {x},{y} {width}x{height} colours={count} "
                     f"(best {best}) webview2 procs={self.webview_count()}")
            if best > 1500:
                break
        s.kill_prefix(runner, prefix)
        if best == 0:
            self.say("  verdict: UNTESTED - the pixel grab returned nothing; the reason is printed above (needs")
            self.say("           ffmpeg plus grim/cosmic-screenshot on Wayland, or ImageMagick import on X11)")
            return 2
        if best > 200:
            self.say(f"  verdict: {runner.name} PAINTS (best {best} colours; blank page measures ~5)")
            return 0
        self.say(f"  verdict: {runner.name} BLANK (best {best} colours)")
        return 1

    def gepard_test(self, runner):
        s = self.s
        runner = Path(runner)
        log = s.logs / f"gepard-{runner.name}.log"
        if not (runner / "proton").is_file():
            self.say(f"{runner} has no proton script")
            return 1
        prefix = s.state / "pfx" / f"probe-{runner.name}"
        self.make_probe_prefix(runner, prefix, s.logs / "probe-pfx.log", copy_launcher=False)
        savedir = s.game / "savedata"
        saved = savedir.stat().st_mtime if savedir.is_dir() else 0
        self.say(f"launching HymnRO.exe with no arguments under {runner.name} ...")
        self.say("(a client started without its token leaves the login screen by itself after ~30 s;")
        self.say(" that is not a rejection - Gepard's objection is the dialog or an early death)")
        s.pfx_run(runner, prefix, log, s.game / "HymnRO.exe")
        alive = ever = everwin = False
        died_at = dialog = None
        t = 0
        for t in range(5, 50, 5):
            time.sleep(5)
            alive = self.process_named("HymnRO.exe")
            ever = ever or alive
            if not alive and ever and died_at is None:
                died_at = t
            # the rejection box is titled "gepard.dll"; a healthy client window is "HymnRO | Gepard Shield ...".
            # Match titles only: the window class is "hymnro.exe" on a rejected run too.
            tree = self.tool(["xwininfo", "-root", "-tree"])
            dialog = next((line.strip() for line in tree.splitlines()
                           if re.search(r'"gepard\.dll"|debugger has been found', line, re.I)), None)
            clientwin = any(re.search(r'0x[0-9a-f]+ +"[^"]*hymnro[^"]*"', line, re.I) for line in tree.splitlines())
            everwin = everwin or clientwin
            self.say(f"  t={t:<3} client={'alive' if alive else 'gone':<6} "
                     f"{'Gepard dialog' if dialog else ''}{' client-window' if clientwin else ''}")
            if dialog:
                break
        s.kill_prefix(runner, prefix)
        new_saved = savedir.stat().st_mtime if savedir.is_dir() else 0
        tail = "\n".join("    " + line for line in log.read_text(errors="replace").splitlines()[-5:]) if log.exists() else ""
        if dialog:
            self.say(f"  verdict: {runner.name} REJECTED - Gepard dialog: {dialog}")
            return 1
        if not ever:
            self.say(f"  verdict: {runner.name} REJECTED - the client never started; log tail:")
            self.say(tail)
            return 1
        if new_saved > saved:
            self.say(f"  verdict: {runner.name} usable - no dialog, and the client got far enough to")
            self.say("           write savedata/ (past Gepard); it then exits on its own for want of a token")
            return 0
        if died_at is not None and died_at <= 20:
            self.say(f"  verdict: {runner.name} REJECTED - silent kill: the client died after {died_at}s with")
            self.say(f"           no Gepard dialog, {'only a transient window' if everwin else 'no window at all'},")
            self.say("           and no savedata write. Log tail:")
            self.say(tail)
            return 1
        if everwin and alive:
            self.say(f"  verdict: {runner.name} usable - client window mapped and process alive at {t}s, no dialog")
            return 0
        self.say(f"  verdict: {runner.name} INCONCLUSIVE - no dialog, but no client window and no savedata")
        self.say(f"           write (process gone at {died_at or '?'}s). Confirm with a real login on this build:")
        self.say("           set HYMNRO_LAUNCHER_RUNNER and HYMNRO_CLIENT_RUNNER to it and run play.")
        return 1
