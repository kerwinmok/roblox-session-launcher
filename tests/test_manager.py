"""Unit tests for SessionManager behavior with Store and Chrome slots."""

from pathlib import Path

import pytest

from roblox_session_launcher.config import SlotStore
from roblox_session_launcher.errors import AppNotInstalledError, LauncherError, SlotRunningError
from roblox_session_launcher.manager import SessionManager
from roblox_session_launcher.models import ProcessSnapshot, SlotStatus
from roblox_session_launcher.session_lock import ERROR_INVALID_HANDLE, SessionLock


class FakeMutexAPI:
    def __init__(self, fail_event_until_cleared: bool = False) -> None:
        self.blocked = fail_event_until_cleared
        self._next = 10

    def create_mutex(self, name: str, initial_owner: bool) -> tuple[int | None, int]:
        if name == "ROBLOX_singletonEvent" and self.blocked:
            return None, ERROR_INVALID_HANDLE
        handle = self._next
        self._next += 1
        return handle, 0

    def release_mutex(self, handle: int) -> bool:
        return True

    def close_handle(self, handle: int) -> bool:
        return True


class FakeBackend:
    def __init__(self, mutex_api: FakeMutexAPI) -> None:
        self._mutex_api = mutex_api
        self.alive: dict[int, ProcessSnapshot] = {}
        self.stopped: list[int] = []
        self.chrome_profiles: list[Path | None] = []
        self.scan_calls = 0

    def is_windows(self) -> bool:
        return True

    def list_roblox_processes(self) -> list[ProcessSnapshot]:
        self.scan_calls += 1
        return [p for p in self.alive.values() if p.kind_hint in ("store", "desktop")]

    def is_pid_alive(self, pid: int) -> bool:
        return pid in self.alive

    def stop_pid(self, pid: int, timeout: float = 3.0) -> bool:
        self.stopped.append(pid)
        self.alive.pop(pid, None)
        if pid == 555:
            self._mutex_api.blocked = False
        return True

    def start_store(self, aumid: str) -> list[int]:
        pid = 1001
        self.alive[pid] = ProcessSnapshot(
            pid=pid,
            name="Windows10Universal.exe",
            kind_hint="store",
        )
        return [pid]

    def start_chrome(self, chrome_exe: str, url: str, profile_dir: Path | None) -> int:
        self.chrome_profiles.append(profile_dir)
        pid = 2001
        self.alive[pid] = ProcessSnapshot(pid=pid, name="chrome.exe")
        return pid

    def start_desktop(self, roblox_exe: str) -> int:
        pid = 3001
        self.alive[pid] = ProcessSnapshot(
            pid=pid,
            name="RobloxPlayerBeta.exe",
            kind_hint="desktop",
        )
        return pid


def _make_manager(
    tmp_path: Path,
    *,
    blocked: bool = False,
    store_aumid: str | None = "ROBLOXCORPORATION.ROBLOX!App",
    chrome_exe: str | None = r"C:\Chrome\chrome.exe",
    desktop_exe: str | None = r"C:\Roblox\RobloxPlayerBeta.exe",
) -> tuple[SessionManager, FakeBackend]:
    mutex_api = FakeMutexAPI(fail_event_until_cleared=blocked)
    backend = FakeBackend(mutex_api)
    store = SlotStore(config_path=tmp_path / "slots.json", data_dir=tmp_path / "data")
    lock = SessionLock(api=mutex_api, register_atexit=False)
    mgr = SessionManager(
        store=store,
        backend=backend,
        lock=lock,
        find_store=lambda custom: (custom or store_aumid, None),
        find_chrome=lambda custom: custom or chrome_exe,
        find_desktop=lambda custom: custom or desktop_exe,
    )
    return mgr, backend


def test_start_store_and_chrome_simultaneously(tmp_path: Path) -> None:
    mgr, backend = _make_manager(tmp_path)

    state_a = mgr.start_slot("slot-a")
    state_b = mgr.start_slot("slot-b")

    assert state_a.status == SlotStatus.RUNNING
    assert state_a.roblox_pid == 1001
    assert state_b.status == SlotStatus.RUNNING
    assert state_b.browser_pid == 2001
    assert backend.chrome_profiles == [tmp_path / "data" / "profiles" / "slot-b"]
    assert mgr.lock.status().active is True

    with pytest.raises(SlotRunningError):
        mgr.start_slot("slot-a")


def test_chrome_slot_correlates_new_desktop_roblox_process(tmp_path: Path) -> None:
    mgr, backend = _make_manager(tmp_path)
    mgr.start_slot("slot-b")

    backend.alive[4444] = ProcessSnapshot(
        pid=4444,
        name="RobloxPlayerBeta.exe",
        kind_hint="desktop",
    )
    sessions = {s.slot.id: s for s in mgr.refresh()}
    assert sessions["slot-b"].roblox_pid == 4444


def test_stop_one_slot_keeps_other_running_and_external_exit(tmp_path: Path) -> None:
    mgr, backend = _make_manager(tmp_path)
    mgr.start_slot("slot-a")
    mgr.start_slot("slot-b")

    mgr.stop_slot("slot-a")
    assert mgr.get_session("slot-a").status == SlotStatus.STOPPED
    assert mgr.get_session("slot-b").status == SlotStatus.RUNNING

    # Simulate Chrome closing externally.
    backend.alive.pop(2001)
    assert mgr.get_session("slot-b").status == SlotStatus.STOPPED


def test_blocked_lock_cleared_by_closing_existing_roblox(tmp_path: Path) -> None:
    mgr, backend = _make_manager(tmp_path, blocked=True)
    backend.alive[555] = ProcessSnapshot(
        pid=555,
        name="RobloxPlayerBeta.exe",
        kind_hint="desktop",
    )

    with pytest.raises(LauncherError):
        mgr.start_slot("slot-b")

    closed = mgr.close_external_roblox()
    assert closed == 1
    assert mgr.lock.status().active is True
    assert mgr.start_slot("slot-b").status == SlotStatus.RUNNING


def test_missing_installs_raise_and_record_error(tmp_path: Path) -> None:
    mgr, _ = _make_manager(tmp_path, store_aumid=None, chrome_exe=None)

    with pytest.raises(AppNotInstalledError):
        mgr.start_slot("slot-a")
    assert mgr.get_session("slot-a").status == SlotStatus.ERROR

    with pytest.raises(AppNotInstalledError):
        mgr.start_slot("slot-b")
    assert mgr.get_session("slot-b").status == SlotStatus.ERROR


def test_steady_state_refresh_skips_process_scans(tmp_path: Path) -> None:
    mgr, backend = _make_manager(tmp_path)
    backend.scan_calls = 0

    # All slots stopped -> zero scans.
    mgr.refresh()
    mgr.refresh()
    assert backend.scan_calls == 0

    # Start both; Chrome slot awaits Roblox PID -> scans run until attached.
    mgr.start_slot("slot-a")
    mgr.start_slot("slot-b")
    backend.scan_calls = 0
    mgr.refresh()
    assert backend.scan_calls == 1

    # Once RobloxPlayerBeta.exe attaches to slot-b, steady-state refresh skips scanning.
    backend.alive[4444] = ProcessSnapshot(pid=4444, name="RobloxPlayerBeta.exe", kind_hint="desktop")
    mgr.refresh()
    assert mgr.get_session("slot-b").roblox_pid == 4444

    backend.scan_calls = 0
    for _ in range(10):
        mgr.refresh()
    assert backend.scan_calls == 0


def test_seen_pids_pruned_allows_pid_reuse(tmp_path: Path) -> None:
    mgr, backend = _make_manager(tmp_path)
    mgr.start_slot("slot-b")
    backend.alive[4444] = ProcessSnapshot(pid=4444, name="RobloxPlayerBeta.exe", kind_hint="desktop")
    mgr.refresh()
    assert mgr.get_session("slot-b").roblox_pid == 4444

    # Stop slot-b and remove old PID; relaunching Chrome and reusing PID 4444 must re-attach.
    mgr.stop_slot("slot-b")
    backend.alive.pop(4444, None)
    mgr.start_slot("slot-b")
    mgr.refresh()  # prunes dead PID 4444 from _seen_pids

    backend.alive[4444] = ProcessSnapshot(pid=4444, name="RobloxPlayerBeta.exe", kind_hint="desktop")
    mgr.refresh()
    assert mgr.get_session("slot-b").roblox_pid == 4444


def test_start_both_skips_running_slot(tmp_path: Path) -> None:
    mgr, _ = _make_manager(tmp_path)
    mgr.start_slot("slot-a")

    started, errors = mgr.start_both()
    assert errors == []
    assert [s.slot.id for s in started] == ["slot-b"]
    assert mgr.get_session("slot-a").status == SlotStatus.RUNNING
    assert mgr.get_session("slot-b").status == SlotStatus.RUNNING


def test_refresh_micro_benchmark_steady_state(tmp_path: Path) -> None:
    import time

    mgr, backend = _make_manager(tmp_path)
    mgr.start_slot("slot-a")
    mgr.start_slot("slot-b")
    backend.alive[4444] = ProcessSnapshot(pid=4444, name="RobloxPlayerBeta.exe", kind_hint="desktop")
    mgr.refresh()

    start = time.perf_counter()
    for _ in range(500):
        mgr.refresh()
    elapsed = time.perf_counter() - start
    assert elapsed < 0.5

