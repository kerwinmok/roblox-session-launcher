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

DESKTOP_ROBLOX_EXES = frozenset({"robloxplayerbeta.exe", "robloxplayerlauncher.exe"})
STORE_HOST_EXE = "windows10universal.exe"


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
    if lower_name == STORE_HOST_EXE or "windowsapps\\roblox" in lower_exe:
        return "store"
    if lower_name in DESKTOP_ROBLOX_EXES:
        return "desktop"
    return None


class WindowsProcessBackend:
    """Windows 10/11 process backend using psutil and subprocess."""

    def __init__(self, store_poll_timeout: float = 4.0, poll_interval: float = 0.25) -> None:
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
        for proc in psutil.process_iter(["pid", "name", "exe", "create_time"]):
            try:
                info = proc.info
                name = info.get("name") or ""
                exe = info.get("exe") or ""
                if not is_roblox_process(name, exe):
                    continue
                snapshots.append(
                    ProcessSnapshot(
                        pid=int(info["pid"]),
                        name=name,
                        exe=exe,
                        started_at=float(info.get("create_time") or 0.0),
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
            proc.terminate()
            try:
                proc.wait(timeout=timeout)
            except psutil.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=timeout)
            return True
        except psutil.NoSuchProcess:
            return True
        except psutil.AccessDenied as exc:
            raise PermissionDeniedError(
                f"permission denied stopping pid {pid}",
                hint="close the window manually or run the launcher with elevated permissions",
            ) from exc

    def start_store(self, aumid: str) -> list[int]:
        self._require_windows()
        existing = {
            proc.pid
            for proc in self.list_roblox_processes()
            if proc.kind_hint == "store"
        }
        try:
            subprocess.Popen(
                ["explorer.exe", f"shell:AppsFolder\\{aumid}"],
                close_fds=True,
            )
        except OSError as exc:
            raise LaunchError(
                f"could not launch microsoft store roblox ({aumid}): {exc}",
                hint="make sure roblox is installed from the microsoft store",
            ) from exc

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
        args.extend(["--no-first-run", "--new-window", url])

        creationflags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(
            subprocess, "CREATE_NEW_PROCESS_GROUP", 0
        )
        try:
            proc = subprocess.Popen(
                args,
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
                close_fds=True,
                creationflags=creationflags,
            )
            return int(proc.pid)
        except OSError as exc:
            raise LaunchError(
                f"could not launch roblox player ({roblox_exe}): {exc}",
                hint="reinstall roblox from roblox.com or fix the custom path",
            ) from exc
