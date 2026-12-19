"""Process tracking and official app launching backend for Windows 10/11."""

from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path
from typing import Protocol

import psutil

from .errors import LaunchError, PermissionDeniedError, PlatformError
from .models import ProcessSnapshot

DESKTOP_ROBLOX_EXES = frozenset({"robloxplayerbeta.exe"})
STORE_HOST_EXE = "windows10universal.exe"
_CANDIDATE_EXE_NAMES = DESKTOP_ROBLOX_EXES | {STORE_HOST_EXE}


class ProcessBackend(Protocol):
    """OS abstraction for inspecting, launching, and stopping Roblox sessions."""

    def is_windows(self) -> bool: ...

    def list_roblox_processes(self) -> list[ProcessSnapshot]: ...

    def is_pid_alive(self, pid: int) -> bool: ...

    def stop_pid(self, pid: int, timeout: float = 3.0) -> bool: ...

    def start_store(self, aumid: str) -> list[int]: ...

    def start_chrome(
        self,
        chrome_exe: str,
        url: str,
        profile_dir: Path | None,
    ) -> int: ...

    def start_desktop(self, roblox_exe: str) -> int: ...


def is_roblox_process(name: str, exe: str) -> bool:
    """Return True if a process belongs to desktop Roblox or Microsoft Store Roblox."""
    lower_name = (name or "").lower()
    lower_exe = (exe or "").lower()
    if lower_name in DESKTOP_ROBLOX_EXES:
        return True
    if lower_name == STORE_HOST_EXE and (not lower_exe or "roblox" in lower_exe):
        return True
    return False


def classify_kind_hint(name: str, exe: str) -> str | None:
    lower_name = (name or "").lower()
    lower_exe = (exe or "").lower()
    if (
        lower_name == STORE_HOST_EXE
        or "windowsapps\\roblox" in lower_exe
        or "robloxcorporation.roblox" in lower_exe
    ):
        return "store"
    if lower_name in DESKTOP_ROBLOX_EXES:
        return "desktop"
    return None


class WindowsProcessBackend:
    """Windows 10/11 process backend using psutil and subprocess."""

    def __init__(self, store_poll_timeout: float = 0.0, poll_interval: float = 0.25) -> None:
        self._store_poll_timeout = store_poll_timeout
        self._poll_interval = poll_interval

    def is_windows(self) -> bool:
        return sys.platform == "win32"

    def _require_windows(self) -> None:
        if not self.is_windows():
            raise PlatformError(
                "starting roblox requires windows 10/11",
                hint="run this launcher on windows where roblox is installed",
            )

    def list_roblox_processes(self) -> list[ProcessSnapshot]:
        snapshots: list[ProcessSnapshot] = []
        # Only fetch pid + name across all processes; query exe/create_time only for matches.
        for proc in psutil.process_iter(["pid", "name"]):
            try:
                name = proc.info.get("name") or ""
                if name.lower() not in _CANDIDATE_EXE_NAMES:
                    continue
                exe = ""
                try:
                    exe = proc.exe() or ""
                except (psutil.AccessDenied, psutil.NoSuchProcess, psutil.ZombieProcess):
                    exe = ""
                if not is_roblox_process(name, exe):
                    continue
                started_at = 0.0
                try:
                    started_at = float(proc.create_time() or 0.0)
                except (psutil.AccessDenied, psutil.NoSuchProcess, psutil.ZombieProcess):
                    started_at = 0.0
                snapshots.append(
                    ProcessSnapshot(
                        pid=int(proc.info["pid"]),
                        name=name,
                        exe=exe,
                        started_at=started_at,
                        kind_hint=classify_kind_hint(name, exe),
                    )
                )
            except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
                continue
        return snapshots

    def is_pid_alive(self, pid: int) -> bool:
        if pid <= 0 or not psutil.pid_exists(pid):
            return False
        try:
            return psutil.Process(pid).status() != psutil.STATUS_ZOMBIE
        except (psutil.NoSuchProcess, psutil.ZombieProcess):
            return False
        except psutil.AccessDenied:
            return True

    def stop_pid(self, pid: int, timeout: float = 3.0) -> bool:
        if pid <= 0:
            return True
        try:
            proc = psutil.Process(pid)
        except psutil.NoSuchProcess:
            return True
        except psutil.AccessDenied as exc:
            raise PermissionDeniedError(
                f"permission denied accessing pid {pid}",
                hint="close the window manually or run the launcher with elevated permissions",
            ) from exc

        try:
            children = proc.children(recursive=True)
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            children = []

        targets = [*children, proc]
        for target in targets:
            try:
                target.terminate()
            except psutil.NoSuchProcess:
                continue
            except psutil.AccessDenied as exc:
                if target is proc:
                    raise PermissionDeniedError(
                        f"permission denied stopping pid {pid}",
                        hint="close the window manually or run the launcher with elevated permissions",
                    ) from exc

        _, alive = psutil.wait_procs(targets, timeout=timeout)
        for survivor in alive:
            try:
                survivor.kill()
            except psutil.NoSuchProcess:
                continue
            except psutil.AccessDenied as exc:
                if survivor is proc:
                    raise PermissionDeniedError(
                        f"permission denied stopping pid {pid}",
                        hint="close the window manually or run the launcher with elevated permissions",
                    ) from exc
        if alive:
            psutil.wait_procs(alive, timeout=1.0)
        return True

    def start_store(self, aumid: str) -> list[int]:
        self._require_windows()
        existing = set()
        if self._store_poll_timeout > 0:
            existing = {
                proc.pid
                for proc in self.list_roblox_processes()
                if proc.kind_hint == "store"
            }
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        try:
            subprocess.Popen(
                ["explorer.exe", f"shell:AppsFolder\\{aumid}"],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                close_fds=True,
                creationflags=creationflags,
            )
        except OSError as exc:
            raise LaunchError(
                f"could not launch microsoft store roblox ({aumid}): {exc}",
                hint="make sure roblox is installed from the microsoft store",
            ) from exc

        if self._store_poll_timeout <= 0:
            return []

        deadline = time.monotonic() + self._store_poll_timeout
        while time.monotonic() < deadline:
            time.sleep(self._poll_interval)
            started = [
                proc.pid
                for proc in self.list_roblox_processes()
                if proc.kind_hint == "store" and proc.pid not in existing
            ]
            if started:
                return started
        return []

    def start_chrome(
        self,
        chrome_exe: str,
        url: str,
        profile_dir: Path | None,
    ) -> int:
        self._require_windows()
        if profile_dir is not None:
            try:
                profile_dir.mkdir(parents=True, exist_ok=True)
            except OSError as exc:
                raise LaunchError(
                    f"could not create chrome profile folder {profile_dir}: {exc}"
                ) from exc

        args = [chrome_exe]
        if profile_dir is not None:
            args.append(f"--user-data-dir={profile_dir}")
        args.extend(["--no-first-run", "--disable-background-mode", "--new-window", url])

        creationflags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(
            subprocess, "CREATE_NEW_PROCESS_GROUP", 0
        )
        try:
            proc = subprocess.Popen(
                args,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                close_fds=True,
                creationflags=creationflags,
            )
            return int(proc.pid)
        except OSError as exc:
            raise LaunchError(
                f"could not launch chrome ({chrome_exe}): {exc}",
                hint="check your chrome installation or set a custom path",
            ) from exc

    def start_desktop(self, roblox_exe: str) -> int:
        self._require_windows()
        creationflags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(
            subprocess, "CREATE_NEW_PROCESS_GROUP", 0
        )
        try:
            proc = subprocess.Popen(
                [roblox_exe, "--app"],
                cwd=str(Path(roblox_exe).parent),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                close_fds=True,
                creationflags=creationflags,
            )
            return int(proc.pid)
        except OSError as exc:
            raise LaunchError(
                f"could not launch roblox player ({roblox_exe}): {exc}",
                hint="reinstall roblox from roblox.com or fix the custom path",
            ) from exc
