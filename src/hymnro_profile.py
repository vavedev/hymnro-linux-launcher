"""Operations on the patcher's WebView2 profile."""

from datetime import datetime
from pathlib import Path


def reset_profile(prefix: Path) -> Path:
    """Park a WebView2 profile without deleting its contents."""
    root = prefix
    if not (root / "drive_c").is_dir() and (root / "pfx" / "drive_c").is_dir():
        root = root / "pfx"
    users = root / "drive_c" / "users"
    profiles = sorted(
        path for path in users.glob("*/AppData/Local/HymnROPatcher/EBWebView")
        if path.is_dir() and not path.is_symlink()
    )
    if not profiles:
        raise FileNotFoundError(f"No WebView2 profile found under {users}")
    if len(profiles) != 1:
        raise RuntimeError(f"Multiple WebView2 profiles found under {users}; reset aborted")

    profile = profiles[0]
    parked = profile.with_name(f"{profile.name}.parked-{datetime.now():%Y%m%d-%H%M%S}")
    if parked.exists():
        raise FileExistsError(f"Profile backup already exists: {parked}")
    profile.rename(parked)
    return parked
