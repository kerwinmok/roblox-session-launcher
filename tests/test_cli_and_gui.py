"""Unit tests for CLI subcommands, process classifiers, and GUI formatting helpers."""

import json
from pathlib import Path

from roblox_session_launcher import cli, gui
from roblox_session_launcher.config import SlotStore
from roblox_session_launcher.launcher import is_roblox_process
from roblox_session_launcher.manager import SessionManager
from roblox_session_launcher.models import (
    CheckReport,
    ProcessSnapshot,
    SessionState,
    SlotConfig,
    SlotKind,
    SlotStatus,
)
from roblox_session_launcher.session_lock import SessionLock


class _StubMutex:
    def __init__(self) -> None:
        self._h = 1

    def create_mutex(self, name: str, initial_owner: bool) -> tuple[int | None, int]:
        h = self._h
        self._h += 1
        return h, 0

    def release_mutex(self, handle: int) -> bool:
        return True

    def close_handle(self, handle: int) -> bool:
        return True


class _StubBackend:
    def __init__(self) -> None:
        self.alive: dict[int, ProcessSnapshot] = {}

    def is_windows(self) -> bool:
        return True

    def list_roblox_processes(self) -> list[ProcessSnapshot]:
        return [p for p in self.alive.values() if p.kind_hint in ("store", "desktop")]

    def is_pid_alive(self, pid: int) -> bool:
        return pid in self.alive

    def stop_pid(self, pid: int, timeout: float = 3.0) -> bool:
        self.alive.pop(pid, None)
        return True

    def start_store(self, aumid: str) -> list[int]:
        self.alive[101] = ProcessSnapshot(pid=101, name="Windows10Universal.exe", kind_hint="store")
        return [101]

    def start_chrome(self, chrome_exe: str, url: str, profile_dir: Path | None) -> int:
        self.alive[202] = ProcessSnapshot(pid=202, name="chrome.exe")
        return 202

    def start_desktop(self, roblox_exe: str) -> int:
        self.alive[303] = ProcessSnapshot(pid=303, name="RobloxPlayerBeta.exe", kind_hint="desktop")
        return 303


def _stub_manager(tmp_path: Path) -> SessionManager:
    return SessionManager(
        store=SlotStore(config_path=tmp_path / "slots.json", data_dir=tmp_path / "data"),
        backend=_StubBackend(),
        lock=SessionLock(api=_StubMutex(), register_atexit=False),
        find_store=lambda custom: ("ROBLOXCORPORATION.ROBLOX!App", None),
        find_chrome=lambda custom: r"C:\Chrome\chrome.exe",
        find_desktop=lambda custom: r"C:\Roblox\RobloxPlayerBeta.exe",
        env_checker=lambda: CheckReport(
            store_found=True,
            store_aumid="ROBLOXCORPORATION.ROBLOX!App",
            desktop_found=True,
            desktop_exe=r"C:\Roblox\RobloxPlayerBeta.exe",
            chrome_found=True,
            chrome_exe=r"C:\Chrome\chrome.exe",
        ),
    )


def test_cli_status_and_json(tmp_path: Path, capsys) -> None:
    mgr = _stub_manager(tmp_path)
    assert cli.main(["status"], manager=mgr) == 0
    out = capsys.readouterr().out
    assert "slot-a" in out and "slot-b" in out

    assert cli.main(["status", "--json"], manager=mgr) == 0
    payload = json.loads(capsys.readouterr().out)
    assert [s["id"] for s in payload["slots"]] == ["slot-a", "slot-b"]


def test_cli_start_stop_slot_management_and_doctor(tmp_path: Path, capsys) -> None:
    mgr = _stub_manager(tmp_path)
    assert cli.main(["add-slot", "slot-c", "--kind", "desktop", "--name", "Alt"], manager=mgr) == 0
    assert cli.main(["start", "slot-a"], manager=mgr) == 0
    assert cli.main(["start", "slot-b"], manager=mgr) == 0
    assert cli.main(["stop", "slot-a"], manager=mgr) == 0
    assert cli.main(["stop", "--all"], manager=mgr) == 0
    assert cli.main(["doctor"], manager=mgr) == 0
    assert cli.main(["remove-slot", "slot-c"], manager=mgr) == 0
    assert cli.main(["start", "missing"], manager=mgr) == 1
    assert "not found" in capsys.readouterr().err


def test_process_classifier_and_gui_helpers() -> None:
    assert is_roblox_process("RobloxPlayerBeta.exe", r"C:\Roblox\RobloxPlayerBeta.exe") is True
    assert is_roblox_process("RobloxPlayerLauncher.exe", r"C:\Roblox\RobloxPlayerLauncher.exe") is False
    assert is_roblox_process("Windows10Universal.exe", r"C:\WindowsApps\ROBLOX\app.exe") is True
    assert is_roblox_process("Windows10Universal.exe", "") is True
    assert is_roblox_process("Windows10Universal.exe", r"C:\WindowsApps\Other\app.exe") is False

    assert gui.format_uptime(None) == "-"
    assert gui.format_uptime(95) == "1m 35s"
    assert gui.format_uptime(3660) == "1h 01m"

    state = SessionState(
        slot=SlotConfig(id="slot-a", name="Microsoft Store Roblox", kind=SlotKind.STORE),
        status=SlotStatus.RUNNING,
        roblox_pid=777,
    )
    assert "Running" in gui.format_slot_summary(state)
    assert "777" in gui.format_slot_summary(state)


def test_next_poll_interval_ms() -> None:
    store_stopped = SessionState(
        slot=SlotConfig(id="slot-a", name="Store", kind=SlotKind.STORE),
        status=SlotStatus.STOPPED,
    )
    store_starting = SessionState(
        slot=SlotConfig(id="slot-a", name="Store", kind=SlotKind.STORE),
        status=SlotStatus.STARTING,
    )
    chrome_waiting = SessionState(
        slot=SlotConfig(id="slot-b", name="Chrome", kind=SlotKind.CHROME),
        status=SlotStatus.RUNNING,
        browser_pid=202,
        roblox_pid=None,
    )
    chrome_attached = SessionState(
        slot=SlotConfig(id="slot-b", name="Chrome", kind=SlotKind.CHROME),
        status=SlotStatus.RUNNING,
        browser_pid=202,
        roblox_pid=404,
    )

    assert gui.next_poll_interval_ms([store_stopped], lock_active=True) == 3000
    assert gui.next_poll_interval_ms([store_stopped], lock_active=False) == 1500
    assert gui.next_poll_interval_ms([store_starting], lock_active=True) == 1500
    assert gui.next_poll_interval_ms([chrome_waiting], lock_active=True) == 1500
    assert gui.next_poll_interval_ms([chrome_attached], lock_active=True) == 3000


def test_cli_start_both_skips_already_running_slot(tmp_path: Path, monkeypatch, capsys) -> None:
    mgr = _stub_manager(tmp_path)
    mgr.start_slot("slot-a")
    held = False

    def fake_hold(_mgr: SessionManager) -> None:
        nonlocal held
        held = True

    monkeypatch.setattr(cli, "_hold_loop", fake_hold)
    assert cli.main(["start-both"], manager=mgr) == 0
    out = capsys.readouterr().out
    assert "slot-b" in out
    assert "slot-a" not in out
    assert held is True

