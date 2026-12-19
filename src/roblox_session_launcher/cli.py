"""Simple CLI (`rsl`) for managing Roblox session slots."""

from __future__ import annotations

import argparse
import json
import sys
import time
from typing import Sequence

from .errors import LauncherError
from .manager import SessionManager
from .models import DEFAULT_ROBLOX_URL, SessionState, SlotConfig, SlotKind


def _format_uptime(seconds: float | None) -> str:
    if seconds is None:
        return "-"
    total = max(0, int(seconds))
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    if hours > 0:
        return f"{hours}h {minutes:02d}m"
    if minutes > 0:
        return f"{minutes}m {secs:02d}s"
    return f"{secs}s"


def _session_dict(state: SessionState) -> dict:
    return {
        "id": state.slot.id,
        "name": state.slot.name,
        "kind": state.slot.kind.value,
        "status": state.status.value,
        "roblox_pid": state.roblox_pid,
        "browser_pid": state.browser_pid,
        "uptime_seconds": state.uptime_seconds,
        "last_error": state.last_error,
    }


def _print_table(headers: list[str], rows: list[list[str]]) -> None:
    widths = [len(h) for h in headers]
    for row in rows:
        for idx, cell in enumerate(row):
            widths[idx] = max(widths[idx], len(cell))
    fmt = "  ".join(f"{{:<{w}}}" for w in widths)
    print(fmt.format(*headers))
    for row in rows:
        print(fmt.format(*row))


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="rsl",
        description="Local Windows launcher for running two official Roblox sessions side by side.",
    )
    parser.add_argument("--debug", action="store_true", help="show tracebacks on unexpected errors")
    sub = parser.add_subparsers(dest="command", required=True)

    status_p = sub.add_parser("status", aliases=["ps"], help="show session slots and running status")
    status_p.add_argument("--json", action="store_true", help="print JSON output")

    start_p = sub.add_parser("start", help="start a session slot")
    start_p.add_argument("slot_id", help="slot id (e.g. slot-a or slot-b)")
    start_p.add_argument("--url", dest="url_override", help="override URL for chrome slots")
    start_p.add_argument(
        "--hold",
        action="store_true",
        help="keep holding the session lock in the foreground until Ctrl+C",
    )

    sub.add_parser(
        "start-both",
        help="hold the session lock and start slot-a (Store) and slot-b (Chrome) together",
    )

    stop_p = sub.add_parser("stop", help="stop one slot or all running slots")
    stop_p.add_argument("slot_id", nargs="?", help="slot id to stop")
    stop_p.add_argument("--all", action="store_true", help="stop all running slots")

    add_p = sub.add_parser("add-slot", help="add an extra session slot")
    add_p.add_argument("id", help="slot id (e.g. slot-c)")
    add_p.add_argument(
        "--kind",
        required=True,
        choices=[kind.value for kind in SlotKind],
        help="official launch source",
    )
    add_p.add_argument("--name", help="display label")
    add_p.add_argument("--url", default=DEFAULT_ROBLOX_URL, help="start URL for chrome slots")
    add_p.add_argument("--path", dest="custom_path", help="optional custom exe path or Store AUMID")
    add_p.add_argument(
        "--no-isolate",
        action="store_true",
        help="skip creating a separate chrome --user-data-dir profile",
    )
    add_p.add_argument("--notes", default="", help="optional notes")

    rm_p = sub.add_parser("remove-slot", help="remove a stopped slot")
    rm_p.add_argument("id", help="slot id to remove")

    sub.add_parser("doctor", help="check whether Store Roblox, desktop Roblox, and Chrome are installed")
    sub.add_parser("ui", help="open the desktop GUI window")
    return parser


def _cmd_status(manager: SessionManager, as_json: bool) -> int:
    sessions = manager.refresh(force_scan=True)
    lock_status = manager.lock.status()
    unmanaged = manager.list_unmanaged_roblox()

    if as_json:
        print(
            json.dumps(
                {
                    "lock": {
                        "active": lock_status.active,
                        "held_names": lock_status.held_names,
                        "message": lock_status.message,
                    },
                    "slots": [_session_dict(s) for s in sessions],
                    "unmanaged": [
                        {"pid": p.pid, "name": p.name, "kind_hint": p.kind_hint}
                        for p in unmanaged
                    ],
                },
                indent=2,
            )
        )
        return 0

    print(f"lock: {'active' if lock_status.active else 'inactive'}")
    rows = [
        [
            s.slot.id,
            s.slot.name,
            s.slot.kind.value,
            s.status.value,
            str(s.roblox_pid or "-"),
            str(s.browser_pid or "-"),
            _format_uptime(s.uptime_seconds),
        ]
        for s in sessions
    ]
    _print_table(
        ["SLOT", "NAME", "TYPE", "STATUS", "ROBLOX PID", "BROWSER PID", "UPTIME"],
        rows,
    )
    if unmanaged:
        print("\nunmanaged roblox windows:")
        for proc in unmanaged:
            print(f"  pid {proc.pid}  {proc.name}  ({proc.kind_hint or 'unknown'})")
    return 0


def _hold_loop(manager: SessionManager) -> None:
    print("holding session lock — press Ctrl+C to exit (running games stay open)")
    try:
        while True:
            time.sleep(2.5)
            manager.refresh()
    except KeyboardInterrupt:
        print("\nreleasing session lock and exiting")
        manager.shutdown()


def _cmd_start(
    manager: SessionManager,
    slot_id: str,
    url_override: str | None,
    hold: bool,
) -> int:
    state = manager.start_slot(slot_id, url_override=url_override)
    print(
        f"started {state.slot.id} ({state.slot.kind.value}) [{state.status.value}] "
        f"roblox_pid={state.roblox_pid or '-'} browser_pid={state.browser_pid or '-'}"
    )
    if hold:
        _hold_loop(manager)
    return 0


def _cmd_start_both(manager: SessionManager) -> int:
    lock_status = manager.ensure_lock()
    if not lock_status.active:
        print(f"error: {lock_status.message}", file=sys.stderr)
        return 1
    started, errors = manager.start_both()
    for state in started:
        print(
            f"started {state.slot.id} ({state.slot.kind.value}) [{state.status.value}] "
            f"roblox_pid={state.roblox_pid or '-'} browser_pid={state.browser_pid or '-'}"
        )
    for slot_id, exc in errors:
        print(f"error starting {slot_id}: {exc.format_message()}", file=sys.stderr)
    has_active = any(
        s.status.value in ("starting", "running") for s in manager.refresh()
    )
    if has_active:
        _hold_loop(manager)
        return 0
    return 1 if errors else 0


def _cmd_stop(manager: SessionManager, slot_id: str | None, stop_all: bool) -> int:
    if stop_all:
        stopped = manager.stop_all()
        if not stopped:
            print("no running slots to stop")
        for state in stopped:
            print(f"stopped {state.slot.id}")
        return 0
    if not slot_id:
        print("error: specify a slot id or pass --all", file=sys.stderr)
        return 2
    state = manager.stop_slot(slot_id)
    print(f"stopped {state.slot.id}")
    return 0


def _cmd_doctor(manager: SessionManager) -> int:
    report, lock_status = manager.check_setup()
    print(f"platform: {sys.platform}")
    print(
        f"microsoft store roblox: {'found' if report.store_found else 'missing'}"
        + (f" ({report.store_aumid})" if report.store_aumid else "")
    )
    print(
        f"desktop roblox player:  {'found' if report.desktop_found else 'missing'}"
        + (f" ({report.desktop_exe})" if report.desktop_exe else "")
    )
    print(
        f"google chrome:          {'found' if report.chrome_found else 'missing'}"
        + (f" ({report.chrome_exe})" if report.chrome_exe else "")
    )
    print(
        f"session lock:           {'active' if lock_status.active else 'inactive'}"
        + (f" ({lock_status.message})" if lock_status.message else "")
    )
    for warning in report.warnings:
        print(f"warning: {warning}")
    return 0


def main(
    argv: Sequence[str] | None = None,
    manager: SessionManager | None = None,
) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    mgr = manager or SessionManager()

    try:
        if args.command in ("status", "ps"):
            return _cmd_status(mgr, args.json)
        if args.command == "start":
            return _cmd_start(mgr, args.slot_id, args.url_override, args.hold)
        if args.command == "start-both":
            return _cmd_start_both(mgr)
        if args.command == "stop":
            return _cmd_stop(mgr, args.slot_id, args.all)
        if args.command == "add-slot":
            slot = SlotConfig(
                id=args.id,
                name=args.name or args.id,
                kind=SlotKind(args.kind),
                url=args.url,
                isolate_profile=not args.no_isolate,
                custom_path=args.custom_path,
                notes=args.notes,
            )
            created = mgr.add_slot(slot)
            print(f"added slot {created.id} ({created.kind.value})")
            return 0
        if args.command == "remove-slot":
            mgr.remove_slot(args.id)
            print(f"removed slot {args.id}")
            return 0
        if args.command == "doctor":
            return _cmd_doctor(mgr)
        if args.command == "ui":
            from .gui import main as gui_main

            return gui_main(manager=mgr)
        return 2
    except LauncherError as exc:
        print(f"error: {exc.format_message()}", file=sys.stderr)
        return 1
    except Exception as exc:
        if args.debug:
            raise
        print(f"unexpected error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
