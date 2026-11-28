"""Detect changes to the config file."""

from __future__ import annotations

import os
from pathlib import Path

# What identifies one version of the file: a new inode means it was replaced
# (editors that save via rename); mtime/size catch in-place writes.
Signature = tuple[int, int, int] | None


class FileWatcher:
    """Polls a file's metadata and reports when a new version has settled.

    Polling (rather than inotify) keeps working through Docker bind mounts and
    whichever way an editor saves. A change is only reported once the file
    looks the same on two consecutive polls, so a save caught half-written
    isn't loaded.
    """

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self._loaded = self._last_seen = self._signature()

    def _signature(self) -> Signature:
        try:
            st = os.stat(self.path)
        except OSError:
            return None
        return (st.st_ino, st.st_mtime_ns, st.st_size)

    def poll(self) -> bool:
        """Return True once per settled change to the file."""
        sig = self._signature()
        if sig != self._last_seen:
            self._last_seen = sig  # still changing (or just changed): wait for it to settle
            return False
        if sig is None or sig == self._loaded:
            return False  # missing (e.g. mid-save), or unchanged
        self._loaded = sig
        return True
