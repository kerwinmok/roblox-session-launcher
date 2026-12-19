"""Session manager coordinating slots, live processes, and the local session lock."""

from __future__ import annotations

import time
from collections.abc import Callable

from .config import SlotStore
from .discovery import (
    check_environment,
    find_chrome_exe,
    find_desktop_roblox_exe,
    find_store_roblox,
)
from .errors import (
    AppNotInstalledError,
    LauncherError,
    PlatformError,
    SlotNotFoundError,
    SlotRunningError,
)
from .launcher import ProcessBackend, WindowsProcessBackend
from .models import (
    CheckReport,
    LockStatus,
    ProcessSnapshot,
    SessionState,
    SlotConfig,
    SlotKind,
    SlotStatus,
)
from .session_lock import SessionLock

StoreFinder = Callable[[str | None], tuple[str | None, str | None]]
PathFinder = Callable[[str | None], str | None]
EnvChecker = Callable[[], CheckReport]


class SessionManager:
    """Starts, tracks, and stops separate official Roblox sessions."""

    def __init__(
        self,
        store: SlotStore | None = None,
        backend: ProcessBackend | None = None,
        lock: SessionLock | None = None,
        find_store: StoreFinder | None = None,
        find_desktop: PathFinder | None = None,
        find_chrome: PathFinder | None = None,
        env_checker: EnvChecker | None = None,
    ) -> None:
        self.store = store or SlotStore()
        self.backend: ProcessBackend = backend or WindowsProcessBackend()
        self.lock = lock or SessionLock()
        self._find_store: StoreFinder = find_store or find_store_roblox
        self._find_desktop: PathFinder = find_desktop or find_desktop_roblox_exe
        self._find_chrome: PathFinder = find_chrome or find_chrome_exe
        self._env_checker: EnvChecker = env_checker or check_environment

        self._sessions: dict[str, SessionState] = {}
        self._seen_pids: set[int] = set()
        self._pending_store_slots: list[str] = []
        self._pending_chrome_slots: list[str] = []
        self._sync_slots()

    def _sync_slots(self) -> list[SlotConfig]:
        slots = self.store.load()
        valid_ids = {slot.id for slot in slots}
        for slot in slots:
            if slot.id not in self._sessions:
                self._sessions[slot.id] = SessionState(slot=slot)
            else:
                self._sessions[slot.id].slot = slot
        for slot_id in list(self._sessions.keys()):
            if slot_id not in valid_ids:
                del self._sessions[slot_id]
        return slots

    def _managed_pids(self) -> set[int]:
        managed: set[int] = set()
        for state in self._sessions.values():
            if state.roblox_pid:
                managed.add(state.roblox_pid)
            managed.update(state.tracked_pids)
        return managed

    def ensure_lock(self) -> LockStatus:
        """Acquire the local Windows session mutex if running on Windows."""
        if not self.backend.is_windows():
            return LockStatus(
                active=False,
                message="non-windows environment (session lock inactive)",
            )
        return self.lock.acquire()

    def close_external_roblox(self) -> int:
        """Close unmanaged Roblox windows so the launcher can acquire a clean session lock."""
        if not self.backend.is_windows():
            raise PlatformError(
                "closing roblox requires windows 10/11",
                hint="run this launcher on windows",
            )
        managed = self._managed_pids()
        targets = [
            proc.pid
            for proc in self.backend.list_roblox_processes()
            if proc.pid not in managed
        ]
        closed = 0
        for pid in targets:
            self.backend.stop_pid(pid)
            closed += 1
        self._seen_pids.difference_update(targets)
        self.lock.acquire()
        return closed

    def list_unmanaged_roblox(self) -> list[ProcessSnapshot]:
        managed = self._managed_pids()
        return [
            proc
            for proc in self.backend.list_roblox_processes()
            if proc.pid not in managed
        ]

    def needs_process_scan(self) -> bool:
        """Return True only when a slot is actively waiting for a new Roblox PID."""
        for state in self._sessions.values():
            if state.status == SlotStatus.STARTING:
                return True
            if (
                state.slot.kind == SlotKind.CHROME
                and state.status == SlotStatus.RUNNING
                and state.roblox_pid is None
            ):
                return True
        return False

    def refresh(self, force_scan: bool = False) -> list[SessionState]:
        """Reconcile tracked PIDs against live OS processes without wasted scans."""
        slots = self._sync_slots()

        for state in self._sessions.values():
            if state.status not in (SlotStatus.STARTING, SlotStatus.RUNNING):
                continue

            alive_pids = [pid for pid in state.tracked_pids if self.backend.is_pid_alive(pid)]
            if state.browser_pid and not self.backend.is_pid_alive(state.browser_pid):
                state.browser_pid = None
            if state.roblox_pid and not self.backend.is_pid_alive(state.roblox_pid):
                state.roblox_pid = None

            state.tracked_pids = alive_pids
            if not alive_pids and state.browser_pid is None and state.roblox_pid is None:
                if (
                    state.slot.kind == SlotKind.STORE
                    and state.status == SlotStatus.STARTING
                    and state.started_at is not None
                    and (time.time() - state.started_at) < 20.0
                ):
                    continue
                state.status = SlotStatus.STOPPED
                state.started_at = None
                if state.slot.id in self._pending_store_slots:
                    self._pending_store_slots.remove(state.slot.id)
                if state.slot.id in self._pending_chrome_slots:
                    self._pending_chrome_slots.remove(state.slot.id)

        if force_scan or self.needs_process_scan():
            live = self.backend.list_roblox_processes()
            live_pid_set = {proc.pid for proc in live}
            # Prune dead PIDs so Windows PID reuse never hides a new Roblox window.
            self._seen_pids.intersection_update(live_pid_set)

            managed = self._managed_pids()
            new_procs = [
                proc
                for proc in live
                if proc.pid not in managed and proc.pid not in self._seen_pids
            ]
            for proc in new_procs:
                attached = False
                if proc.kind_hint == "store":
                    attached = self._attach_pending(self._pending_store_slots, proc)
                elif proc.kind_hint == "desktop":
                    attached = self._attach_pending(self._pending_chrome_slots, proc)
                    if not attached:
                        attached = self._attach_open_chrome_slot(proc)
                if attached:
                    self._seen_pids.add(proc.pid)

        return [self._sessions[slot.id] for slot in slots]

    def _attach_pending(self, queue: list[str], proc: ProcessSnapshot) -> bool:
        while queue:
            slot_id = queue[0]
            state = self._sessions.get(slot_id)
            if state is None or state.status not in (SlotStatus.STARTING, SlotStatus.RUNNING):
                queue.pop(0)
                continue
            if proc.pid not in state.tracked_pids:
                state.tracked_pids.append(proc.pid)
            state.roblox_pid = proc.pid
            state.status = SlotStatus.RUNNING
            state.started_at = state.started_at or (proc.started_at or time.time())
            queue.pop(0)
            return True
        return False

    def _attach_open_chrome_slot(self, proc: ProcessSnapshot) -> bool:
        candidates = [
            state
            for state in self._sessions.values()
            if state.slot.kind == SlotKind.CHROME
            and state.status == SlotStatus.RUNNING
            and state.roblox_pid is None
        ]
        if not candidates:
            return False
        candidates.sort(key=lambda s: s.started_at or 0.0, reverse=True)
        chosen = candidates[0]
        if proc.pid not in chosen.tracked_pids:
            chosen.tracked_pids.append(proc.pid)
        chosen.roblox_pid = proc.pid
        return True

    def get_session(self, slot_id: str) -> SessionState:
        self.refresh()
        state = self._sessions.get(slot_id)
        if state is None:
            raise SlotNotFoundError(
                f"slot {slot_id!r} not found",
                hint="run 'rsl status' to see configured slots",
            )
        return state

    def start_slot(
        self,
        slot_id: str,
        url_override: str | None = None,
    ) -> SessionState:
        """Start one configured slot independently while holding the session lock."""
        if not self.backend.is_windows():
            raise PlatformError(
                "starting roblox requires windows 10/11",
                hint="run this launcher on windows where roblox is installed",
            )

        self.refresh()
        state = self._sessions.get(slot_id)
        if state is None:
            raise SlotNotFoundError(
                f"slot {slot_id!r} not found",
                hint="run 'rsl status' to see configured slots",
            )
        if state.status in (SlotStatus.STARTING, SlotStatus.RUNNING):
            raise SlotRunningError(
                f"slot {slot_id!r} is already running",
                hint=f"stop {slot_id!r} first if you want to restart it",
            )

        slot = state.slot
        state.last_error = None
        state.tracked_pids = []
        state.roblox_pid = None
        state.browser_pid = None

        lock_status = self.ensure_lock()
        if not lock_status.active and slot.kind in (SlotKind.CHROME, SlotKind.DESKTOP):
            msg = lock_status.message or "could not acquire the session lock"
            state.status = SlotStatus.ERROR
            state.last_error = msg
            raise LauncherError(
                msg,
                hint="close any already-open roblox window first, then try starting again",
            )

        self._seen_pids.update(proc.pid for proc in self.backend.list_roblox_processes())

        try:
            if slot.kind == SlotKind.STORE:
                aumid, _ = self._find_store(slot.custom_path)
                if not aumid:
                    raise AppNotInstalledError(
                        "microsoft store roblox is not installed",
                        hint="install roblox from the microsoft store or set custom_path",
                    )
                pids = self.backend.start_store(aumid)
                state.started_at = time.time()
                if pids:
                    state.tracked_pids = list(pids)
                    state.roblox_pid = pids[0]
                    state.status = SlotStatus.RUNNING
                    self._seen_pids.update(pids)
                else:
                    state.status = SlotStatus.STARTING
                    self._pending_store_slots.append(slot.id)

            elif slot.kind == SlotKind.CHROME:
                chrome_exe = self._find_chrome(slot.custom_path)
                if not chrome_exe:
                    raise AppNotInstalledError(
                        "google chrome is not installed",
                        hint="install google chrome or set custom_path on this slot",
                    )
                target_url = (url_override or slot.url).strip()
                profile_dir = (
                    self.store.profile_dir_for(slot) if slot.isolate_profile else None
                )
                browser_pid = self.backend.start_chrome(chrome_exe, target_url, profile_dir)
                state.browser_pid = browser_pid
                state.tracked_pids = [browser_pid]
                state.started_at = time.time()
                state.status = SlotStatus.RUNNING
                if slot.id in self._pending_chrome_slots:
                    self._pending_chrome_slots.remove(slot.id)
                self._pending_chrome_slots.append(slot.id)

            elif slot.kind == SlotKind.DESKTOP:
                roblox_exe = self._find_desktop(slot.custom_path)
                if not roblox_exe:
                    raise AppNotInstalledError(
                        "desktop roblox player is not installed",
                        hint="press play on roblox.com once to install it, or set custom_path",
                    )
                roblox_pid = self.backend.start_desktop(roblox_exe)
                state.roblox_pid = roblox_pid
                state.tracked_pids = [roblox_pid]
                state.started_at = time.time()
                state.status = SlotStatus.RUNNING
                self._seen_pids.add(roblox_pid)

        except LauncherError as exc:
            state.status = SlotStatus.ERROR
            state.last_error = exc.message
            state.started_at = None
            raise

        return state

    def start_both(
        self,
        slot_ids: tuple[str, ...] = ("slot-a", "slot-b"),
    ) -> tuple[list[SessionState], list[tuple[str, LauncherError]]]:
        """Start the requested slots, skipping any that are already running."""
        self.refresh()
        started: list[SessionState] = []
        errors: list[tuple[str, LauncherError]] = []
        for slot_id in slot_ids:
            state = self._sessions.get(slot_id)
            if state is not None and state.status in (SlotStatus.STARTING, SlotStatus.RUNNING):
                continue
            try:
                started.append(self.start_slot(slot_id))
            except LauncherError as exc:
                errors.append((slot_id, exc))
        return started, errors

    def stop_slot(self, slot_id: str, include_browser: bool = True) -> SessionState:
        """Stop all tracked processes for one slot."""
        self.refresh()
        state = self._sessions.get(slot_id)
        if state is None:
            raise SlotNotFoundError(f"slot {slot_id!r} not found")

        to_stop: list[int] = []
        if state.roblox_pid:
            to_stop.append(state.roblox_pid)
        for pid in state.tracked_pids:
            if pid == state.browser_pid and not include_browser:
                continue
            if pid not in to_stop:
                to_stop.append(pid)
        if include_browser and state.browser_pid and state.browser_pid not in to_stop:
            to_stop.append(state.browser_pid)

        for pid in to_stop:
            self.backend.stop_pid(pid)

        state.tracked_pids = []
        state.roblox_pid = None
        state.browser_pid = None
        state.started_at = None
        state.status = SlotStatus.STOPPED
        state.last_error = None
        if slot_id in self._pending_store_slots:
            self._pending_store_slots.remove(slot_id)
        if slot_id in self._pending_chrome_slots:
            self._pending_chrome_slots.remove(slot_id)
        return state

    def stop_all(self) -> list[SessionState]:
        """Stop all running or starting managed slots."""
        self.refresh()
        stopped: list[SessionState] = []
        for state in list(self._sessions.values()):
            if state.status in (SlotStatus.STARTING, SlotStatus.RUNNING):
                stopped.append(self.stop_slot(state.slot.id))
        return stopped

    def add_slot(self, slot: SlotConfig) -> SlotConfig:
        created = self.store.add(slot)
        self._sessions[created.id] = SessionState(slot=created)
        return created

    def remove_slot(self, slot_id: str) -> None:
        self.refresh()
        state = self._sessions.get(slot_id)
        if state is None:
            raise SlotNotFoundError(f"slot {slot_id!r} not found")
        if state.status in (SlotStatus.STARTING, SlotStatus.RUNNING):
            raise SlotRunningError(
                f"cannot remove running slot {slot_id!r}",
                hint=f"stop {slot_id!r} before removing it",
            )
        self.store.remove(slot_id)
        self._sessions.pop(slot_id, None)

    def check_setup(self) -> tuple[CheckReport, LockStatus]:
        report = self._env_checker()
        lock_status = self.lock.status()
        if not self.backend.is_windows():
            lock_status.message = "non-windows environment (lock inactive)"
        return report, lock_status

    def shutdown(self) -> None:
        """Release the session lock cleanly without closing running Roblox games."""
        self.lock.release()
