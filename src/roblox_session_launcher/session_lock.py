"""Local Windows session mutex lock held strictly inside this launcher process.

Only uses kernel32 CreateMutexW / ReleaseMutex / CloseHandle on mutexes we own.
Does not touch, inspect, or modify Roblox files or processes.
"""

from __future__ import annotations

import atexit
import ctypes
import sys
from typing import Protocol

from .errors import PlatformError
from .models import LockStatus

SINGLETON_NAMES: tuple[str, ...] = ("ROBLOX_singletonEvent", "ROBLOX_singletonMutex")

ERROR_ACCESS_DENIED = 5
ERROR_INVALID_HANDLE = 6
ERROR_ALREADY_EXISTS = 183


class MutexAPI(Protocol):
    """Minimal mutex API surface so SessionLock can be unit-tested on any OS."""

    def create_mutex(self, name: str, initial_owner: bool) -> tuple[int | None, int]:
        """Create or open a named mutex and return (handle_or_none, last_error)."""

    def release_mutex(self, handle: int) -> bool:
        """Release ownership of a mutex handle."""

    def close_handle(self, handle: int) -> bool:
        """Close a handle owned by this process."""


class _Kernel32MutexAPI:
    """Standard Windows kernel32 implementation via ctypes."""

    def __init__(self) -> None:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateMutexW.argtypes = [
            ctypes.c_void_p,
            ctypes.c_int,
            ctypes.c_wchar_p,
        ]
        kernel32.CreateMutexW.restype = ctypes.c_void_p
        kernel32.ReleaseMutex.argtypes = [ctypes.c_void_p]
        kernel32.ReleaseMutex.restype = ctypes.c_int
        kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
        kernel32.CloseHandle.restype = ctypes.c_int
        self._kernel32 = kernel32

    def create_mutex(self, name: str, initial_owner: bool) -> tuple[int | None, int]:
        ctypes.set_last_error(0)
        handle = self._kernel32.CreateMutexW(None, int(initial_owner), name)
        err = ctypes.get_last_error()
        if not handle:
            return None, err
        return int(handle), err

    def release_mutex(self, handle: int) -> bool:
        return bool(self._kernel32.ReleaseMutex(ctypes.c_void_p(handle)))

    def close_handle(self, handle: int) -> bool:
        return bool(self._kernel32.CloseHandle(ctypes.c_void_p(handle)))


class SessionLock:
    """Holds the named session mutexes that coordinate multiple official Roblox sessions."""

    def __init__(
        self,
        api: MutexAPI | None = None,
        names: tuple[str, ...] = SINGLETON_NAMES,
        register_atexit: bool = True,
    ) -> None:
        self._api = api
        self._names = names
        self._handles: dict[str, int] = {}
        self._owned: set[str] = set()
        if register_atexit:
            atexit.register(self.release)

    def _get_api(self) -> MutexAPI:
        if self._api is not None:
            return self._api
        if sys.platform != "win32":
            raise PlatformError(
                "the windows session lock only runs on windows 10/11",
                hint="run this launcher on windows to keep two sessions open",
            )
        self._api = _Kernel32MutexAPI()
        return self._api

    def acquire(self) -> LockStatus:
        """Attempt to create and hold all session lock mutexes atomically."""
        api = self._get_api()
        blocked: list[str] = []
        messages: list[str] = []
        newly_acquired: list[tuple[str, int, bool]] = []

        for name in self._names:
            if name in self._handles:
                continue
            handle, last_error = api.create_mutex(name, True)
            if handle is not None:
                is_owner = last_error != ERROR_ALREADY_EXISTS
                self._handles[name] = handle
                if is_owner:
                    self._owned.add(name)
                newly_acquired.append((name, handle, is_owner))
                continue

            if last_error == ERROR_INVALID_HANDLE:
                blocked.append(name)
                messages.append(
                    f"an existing roblox window already holds {name}; close it first and retry"
                )
            elif last_error == ERROR_ACCESS_DENIED:
                blocked.append(name)
                messages.append(
                    f"windows denied access creating {name}; close existing roblox or check permissions"
                )
            else:
                blocked.append(name)
                messages.append(f"CreateMutexW({name}) failed with windows error {last_error}")

        if blocked and newly_acquired:
            for name, handle, is_owner in newly_acquired:
                self._handles.pop(name, None)
                self._owned.discard(name)
                if is_owner:
                    try:
                        api.release_mutex(handle)
                    except Exception:
                        pass
                try:
                    api.close_handle(handle)
                except Exception:
                    pass

        active = len(self._handles) == len(self._names) and not blocked
        return LockStatus(
            active=active,
            held_names=list(self._handles.keys()),
            blocked_by_existing=blocked,
            message="; ".join(messages) if messages else ("session lock active" if active else ""),
        )

    def status(self) -> LockStatus:
        active = len(self._handles) == len(self._names) and bool(self._names)
        return LockStatus(
            active=active,
            held_names=list(self._handles.keys()),
            blocked_by_existing=[],
            message="session lock active" if active else "session lock inactive",
        )

    def release(self) -> None:
        """Release and close all mutex handles held by this process."""
        if not self._handles:
            return
        api = self._api
        items = list(self._handles.items())
        owned = set(self._owned)
        self._handles.clear()
        self._owned.clear()
        if api is None:
            return
        for name, handle in items:
            if name in owned:
                try:
                    api.release_mutex(handle)
                except Exception:
                    pass
            try:
                api.close_handle(handle)
            except Exception:
                pass

    def __enter__(self) -> SessionLock:
        self.acquire()
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.release()


def try_acquire_app_instance(
    name: str = r"Local\RobloxSessionLauncher_UI",
) -> tuple[int | None, bool]:
    """Acquire a UI single-instance mutex on Windows.

    Returns (handle, acquired). On non-Windows OSes returns (None, True).
    """
    if sys.platform != "win32":
        return None, True
    api = _Kernel32MutexAPI()
    handle, last_error = api.create_mutex(name, False)
    if handle is None:
        return None, True
    if last_error == ERROR_ALREADY_EXISTS:
        api.close_handle(handle)
        return None, False
    return handle, True


def release_handle(handle: int | None) -> None:
    """Close a mutex handle returned by try_acquire_app_instance."""
    if handle is None or sys.platform != "win32":
        return
    try:
        _Kernel32MutexAPI().close_handle(handle)
    except Exception:
        pass
