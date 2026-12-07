"""Run the package-manager steps that need root, asking for authorization once."""

import os
import shlex
import subprocess
import threading
import time
from pathlib import Path

ROOT_PATH = "/usr/sbin:/usr/bin:/sbin:/bin"


def private_directory(directory):
    directory = Path(directory)
    if directory.is_symlink():
        raise OSError(f"Private directory must not be a symlink: {directory}")
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    directory.chmod(0o700)


def open_private_log(path):
    path = Path(path)
    private_directory(path.parent)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
    try:
        os.fchmod(fd, 0o600)
        return os.fdopen(fd, "wb")
    except BaseException:
        os.close(fd)
        raise


class Step:
    def __init__(self, argv, required=True, label=""):
        self.argv = list(argv)
        self.required = required
        self.label = label or " ".join(argv[-1:])


def pkexec_script(steps):
    """Shell text for one pkexec call. The argv lists come from this program's own package tables."""
    lines = [f"export PATH={ROOT_PATH} DEBIAN_FRONTEND=noninteractive"]
    for step in steps:
        command = shlex.join(step.argv)
        if step.required:
            lines.append(f"{command} || exit 1")
        else:
            lines.append(f"{command} || echo {shlex.quote('  ..    not installable: ' + step.label)}")
    return "\n".join(lines)


class Privileged:
    def __init__(self, method, run=subprocess.run):
        self.method = method
        self.run = run
        self._keepalive = None
        self._stop = threading.Event()

    def _sudo_keepalive(self):
        while not self._stop.wait(50):
            if self.run(["sudo", "-n", "-v"], capture_output=True).returncode != 0:
                return

    def run_steps(self, steps):
        """Run every step; stop at the first failed required step. Returns True on success."""
        if not steps:
            return True
        if self.method == "pkexec":
            result = self.run(["pkexec", "/bin/sh", "-c", pkexec_script(steps)])
            return result.returncode == 0
        if self.method != "sudo":
            raise RuntimeError("no way to obtain administrator rights")
        if self.run(["sudo", "-v"]).returncode != 0:
            return False
        if self._keepalive is None:
            self._keepalive = threading.Thread(target=self._sudo_keepalive, daemon=True)
            self._keepalive.start()
        env = {**os.environ, "DEBIAN_FRONTEND": "noninteractive"}
        for step in steps:
            result = self.run(["sudo", "-E", *step.argv], env=env)
            if result.returncode != 0:
                if step.required:
                    return False
                print(f"  ..    not installable: {step.label}", flush=True)
        return True

    def close(self):
        self._stop.set()
