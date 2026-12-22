"""Single-instance process lock preventing duplicate Sightline tray/overlay/hotkey processes."""

from __future__ import annotations

import ctypes
import logging
import sys
from ctypes import wintypes
from pathlib import Path
from typing import IO

ERROR_ALREADY_EXISTS = 183


class SingleInstanceLock:
    """Guarantees only one Sightline desktop instance runs per Windows user session.

    - On Windows: uses a kernel Named Mutex (`Local\\Sightline_SingleInstance_Mutex`), which
      the OS automatically releases if the process terminates or crashes (zero stale locks).
    - On POSIX: uses a non-blocking `fcntl.flock` lockfile under `lock_dir`.
    """

    def __init__(
        self,
        name: str = "Local\\Sightline_SingleInstance_Mutex",
        lock_dir: Path | None = None,
    ) -> None:
        self.name = name
        self.lock_dir = lock_dir
        self._mutex_handle: int | None = None
        self._file_handle: IO[str] | None = None
        self._acquired = False

    @property
    def acquired(self) -> bool:
        return self._acquired

    def acquire(self) -> bool:
        """Attempt to acquire the single-instance lock. Returns False if already running."""
        if self._acquired:
            return True

        if sys.platform == "win32":
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            create_mutex = kernel32.CreateMutexW
            create_mutex.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR]
            create_mutex.restype = wintypes.HANDLE

            handle = create_mutex(None, False, self.name)
            err = ctypes.get_last_error()
            if not handle:
                return False
            if err == ERROR_ALREADY_EXISTS:
                kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
                kernel32.CloseHandle.restype = wintypes.BOOL
                kernel32.CloseHandle(handle)
                return False
            self._mutex_handle = int(handle)
            self._acquired = True
            return True

        # POSIX fallback (Linux sandbox/tests)
        import fcntl

        base = self.lock_dir or Path("/tmp")
        base.mkdir(parents=True, exist_ok=True)
        safe_name = self.name.replace("\\", "_").replace("/", "_")
        lock_path = base / f"{safe_name}.lock"
        fh = lock_path.open("w", encoding="utf-8")
        try:
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            fh.close()
            return False
        self._file_handle = fh
        self._acquired = True
        return True

    def release(self) -> None:
        """Release the single-instance lock cleanly."""
        self._acquired = False
        if sys.platform == "win32" and self._mutex_handle is not None:
            try:
                kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
                kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
                kernel32.CloseHandle.restype = wintypes.BOOL
                kernel32.CloseHandle(wintypes.HANDLE(self._mutex_handle))
            except Exception:
                logging.getLogger(__name__).debug("Instance lock cleanup failed", exc_info=True)
            self._mutex_handle = None
        if self._file_handle is not None:
            try:
                self._file_handle.close()
            except Exception:
                logging.getLogger(__name__).debug("Instance lock cleanup failed", exc_info=True)
            self._file_handle = None
