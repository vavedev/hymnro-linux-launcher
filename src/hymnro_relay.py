"""Coordinate the patcher-to-client handoff for a split-prefix launch."""

import re
import time
from pathlib import Path
from typing import Protocol


class PatcherProcess(Protocol):
    def poll(self) -> int | None: ...


class RelayBackend(Protocol):
    def start_patcher(self) -> PatcherProcess: ...
    def find_client(self) -> list[str] | None: ...
    def stop_patcher(self) -> None: ...
    def start_client(self, arguments: list[str]) -> int: ...
    def report(self, message: str) -> None: ...


def _patch_log_position(path: Path) -> int:
    try:
        return path.stat().st_size
    except FileNotFoundError:
        return 0


def _updates_pending(path: Path, position: int) -> bool:
    try:
        with path.open("rb") as log:
            if log.seek(0, 2) < position:
                position = 0
            log.seek(position)
            return bool(re.search(rb"\b[1-9][0-9]* pending\b", log.read()))
    except FileNotFoundError:
        return False


def run_split_session(
    backend: RelayBackend, patch_log: Path, *, timeout: float = 900,
    max_restarts: int = 2,
) -> int:
    """Run a split-prefix session, returning the client or patcher exit status."""
    deadline = time.monotonic() + timeout
    restarts = 0
    position = _patch_log_position(patch_log)
    patcher = backend.start_patcher()
    try:
        while time.monotonic() < deadline:
            argv = backend.find_client()
            if argv:
                if len(argv) < 2:
                    raise ValueError("Captured client command has no arguments")
                backend.report("Patcher login complete; preparing the game client.")
                break
            code = patcher.poll()
            if code is not None:
                # Wine reports odd statuses when the window is simply closed; only the log says whether it updated
                if not _updates_pending(patch_log, position):
                    backend.report("Patcher closed.")
                    return 0
                if restarts >= max_restarts:
                    raise RuntimeError("Patcher exited after the maximum update restarts")
                restarts += 1
                backend.report(f"Patcher update completed; restarting ({restarts}/{max_restarts}).")
                position = _patch_log_position(patch_log)
                patcher = backend.start_patcher()
                continue
            time.sleep(1)
        else:
            raise TimeoutError("Timed out waiting for the patcher to start the game")
    finally:
        backend.stop_patcher()
    backend.report("Starting the HymnRO client.")
    return backend.start_client(argv[1:])


def find_client_launch(proc: Path, prefix: Path) -> list[str] | None:
    """Return a client argv only when it belongs to the given Proton prefix."""
    root = prefix
    if not (root / "drive_c").is_dir() and (root / "pfx" / "drive_c").is_dir():
        root = root / "pfx"
    expected = {
        f"WINEPREFIX={root}".encode(),
        f"STEAM_COMPAT_DATA_PATH={prefix}".encode(),
    }
    for entry in sorted(proc.iterdir(), key=lambda path: path.name):
        if not entry.name.isdecimal():
            continue
        try:
            if (entry / "comm").read_bytes().strip() != b"HymnRO.exe":
                continue
            environment = set((entry / "environ").read_bytes().split(b"\0"))
            if not environment.intersection(expected):
                continue
            raw = (entry / "cmdline").read_bytes().split(b"\0")
        except FileNotFoundError:
            continue
        if raw and not raw[-1]:
            raw.pop()
        if not any(arg.startswith(b"-t:") and len(arg) > 3 for arg in raw[1:]):
            continue
        return [arg.decode("utf-8", "surrogateescape") for arg in raw]
    return None
