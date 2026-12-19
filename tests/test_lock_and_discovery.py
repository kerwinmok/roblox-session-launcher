"""Unit tests for SessionLock and app discovery helpers."""

import os
import sys
from pathlib import Path

import pytest

from roblox_session_launcher.discovery import (
    extract_app_id_from_manifest,
    find_chrome_exe,
    find_desktop_roblox_exe,
    package_family_from_full_name,
    parse_appx_json,
)
from roblox_session_launcher.errors import InvalidPathError, PlatformError
from roblox_session_launcher.session_lock import (
    ERROR_ACCESS_DENIED,
    ERROR_ALREADY_EXISTS,
    ERROR_INVALID_HANDLE,
    SINGLETON_NAMES,
    SessionLock,
)


class FakeMutexAPI:
    def __init__(self, responses: dict[str, tuple[int | None, int]] | None = None) -> None:
        self.responses = responses or {}
        self.created: list[tuple[str, bool]] = []
        self.released: list[int] = []
        self.closed: list[int] = []
        self._next = 100

    def create_mutex(self, name: str, initial_owner: bool) -> tuple[int | None, int]:
        self.created.append((name, initial_owner))
        if name in self.responses:
            return self.responses[name]
        handle = self._next
        self._next += 1
        return handle, 0

    def release_mutex(self, handle: int) -> bool:
        self.released.append(handle)
        return True

    def close_handle(self, handle: int) -> bool:
        self.closed.append(handle)
        return True


def test_lock_acquire_idempotent_and_release() -> None:
    api = FakeMutexAPI()
    lock = SessionLock(api=api, register_atexit=False)

    status = lock.acquire()
    assert status.active is True
    assert status.held_names == list(SINGLETON_NAMES)
    assert api.created == [
        ("ROBLOX_singletonEvent", True),
        ("ROBLOX_singletonMutex", True),
    ]

    # Calling acquire again reuses existing handles.
    assert lock.acquire().active is True
    assert len(api.created) == 2

    lock.release()
    assert sorted(api.released) == [100, 101]
    assert sorted(api.closed) == [100, 101]
    assert lock.status().active is False


def test_lock_already_exists_invalid_handle_and_access_denied() -> None:
    api_exists = FakeMutexAPI(
        {
            "ROBLOX_singletonEvent": (200, ERROR_ALREADY_EXISTS),
            "ROBLOX_singletonMutex": (201, 0),
        }
    )
    lock_exists = SessionLock(api=api_exists, register_atexit=False)
    assert lock_exists.acquire().active is True
    lock_exists.release()
    # We don't call ReleaseMutex on a mutex we didn't initially create.
    assert api_exists.released == [201]

    api_blocked = FakeMutexAPI(
        {
            "ROBLOX_singletonEvent": (None, ERROR_INVALID_HANDLE),
            "ROBLOX_singletonMutex": (300, 0),
        }
    )
    status_blocked = SessionLock(api=api_blocked, register_atexit=False).acquire()
    assert status_blocked.active is False
    assert status_blocked.blocked_by_existing == ["ROBLOX_singletonEvent"]

    api_denied = FakeMutexAPI(
        {
            "ROBLOX_singletonEvent": (None, ERROR_ACCESS_DENIED),
            "ROBLOX_singletonMutex": (None, ERROR_ACCESS_DENIED),
        }
    )
    status_denied = SessionLock(api=api_denied, register_atexit=False).acquire()
    assert status_denied.active is False
    assert status_denied.blocked_by_existing == list(SINGLETON_NAMES)


@pytest.mark.skipif(sys.platform == "win32", reason="non-Windows check only")
def test_lock_raises_platform_error_on_non_windows() -> None:
    with pytest.raises(PlatformError):
        SessionLock(register_atexit=False).acquire()


def test_find_desktop_roblox_exe_picks_newest(tmp_path: Path) -> None:
    versions = tmp_path / "Versions"
    old_dir = versions / "version-1"
    new_dir = versions / "version-2"
    empty_dir = versions / "version-empty"
    for d in (old_dir, new_dir, empty_dir):
        d.mkdir(parents=True)

    old_exe = old_dir / "RobloxPlayerBeta.exe"
    new_exe = new_dir / "RobloxPlayerBeta.exe"
    old_exe.write_bytes(b"old")
    new_exe.write_bytes(b"new")
    os.utime(old_exe, (1000, 1000))
    os.utime(new_exe, (2000, 2000))

    assert find_desktop_roblox_exe(search_roots=[versions]) == str(new_exe)
    assert find_desktop_roblox_exe(custom_path=str(new_exe)) == str(new_exe)
    with pytest.raises(InvalidPathError):
        find_desktop_roblox_exe(custom_path=str(tmp_path / "missing.exe"))


def test_appx_json_and_manifest_helpers() -> None:
    assert parse_appx_json("") == []
    assert parse_appx_json("bad") == []
    assert len(parse_appx_json('{"PackageFamilyName":"ROBLOX_abc"}')) == 1
    assert len(parse_appx_json('[{"Name":"a"},{"Name":"b"}]')) == 2

    manifest = """<?xml version="1.0"?>
    <Package xmlns="http://schemas.microsoft.com/appx/manifest/foundation/windows10">
      <Applications><Application Id="RobloxApp" /></Applications>
    </Package>"""
    assert extract_app_id_from_manifest(manifest) == "RobloxApp"
    assert extract_app_id_from_manifest("<broken") == "App"


def test_find_chrome_exe(tmp_path: Path) -> None:
    missing = tmp_path / "none" / "chrome.exe"
    real = tmp_path / "chrome.exe"
    real.write_bytes(b"chrome")

    assert find_chrome_exe(search_paths=[missing, real]) == str(real)
    assert find_chrome_exe(search_paths=[missing]) is None
    assert find_chrome_exe(custom_path=str(real)) == str(real)
    with pytest.raises(InvalidPathError):
        find_chrome_exe(custom_path=str(missing))


def test_lock_acquire_rolls_back_partial_handle() -> None:
    api = FakeMutexAPI(
        {
            "ROBLOX_singletonEvent": (500, 0),
            "ROBLOX_singletonMutex": (None, ERROR_ACCESS_DENIED),
        }
    )
    lock = SessionLock(api=api, register_atexit=False)
    status = lock.acquire()

    assert status.active is False
    assert status.held_names == []
    assert api.released == [500]
    assert api.closed == [500]
    assert lock.status().active is False


def test_package_family_from_full_name() -> None:
    full = "ROBLOXCORPORATION.ROBLOX_2.650.0.0_x64__55nm5eh3cm0pr"
    assert package_family_from_full_name(full) == "ROBLOXCORPORATION.ROBLOX_55nm5eh3cm0pr"
    assert package_family_from_full_name("too_short") is None
    assert package_family_from_full_name("") is None

