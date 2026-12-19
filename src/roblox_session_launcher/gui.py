"""Clean Tkinter desktop GUI for launching and stopping Roblox sessions."""

from __future__ import annotations

import tkinter as tk
from tkinter import messagebox, ttk

from .errors import LauncherError
from .manager import SessionManager
from .models import DEFAULT_ROBLOX_URL, SessionState, SlotConfig, SlotKind, SlotStatus

BG = "#0f172a"
CARD = "#1e293b"
BTN_BG = "#334155"
FG = "#f8fafc"
MUTED = "#94a3b8"
BLUE = "#38bdf8"
GREEN = "#22c55e"
AMBER = "#f59e0b"
RED = "#ef4444"
DEFAULT_SLOTS = frozenset({"slot-a", "slot-b"})


def format_uptime(seconds: float | None) -> str:
    """Format elapsed seconds into a compact string."""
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


def format_slot_summary(state: SessionState) -> str:
    """Return a concise status string for one slot card."""
    if state.status == SlotStatus.RUNNING:
        pid = state.roblox_pid or state.browser_pid
        parts = ["Running"]
        if pid:
            parts.append(f"PID {pid}")
        up = format_uptime(state.uptime_seconds)
        if up != "-":
            parts.append(up)
        return " · ".join(parts)
    if state.status == SlotStatus.STARTING:
        return "Starting..."
    if state.status == SlotStatus.ERROR:
        return f"Error: {state.last_error or 'launch failed'}"
    return "Stopped"


class AddSlotDialog(tk.Toplevel):
    """Simple modal dialog to add another session slot."""

    def __init__(self, parent: tk.Misc, on_create) -> None:
        super().__init__(parent)
        self._on_create = on_create
        self.title("Add Slot")
        self.configure(bg=BG)
        self.resizable(False, False)
        self.transient(parent)
        self.grab_set()

        self.id_var = tk.StringVar(value="slot-c")
        self.name_var = tk.StringVar(value="Chrome Account 3")
        self.kind_var = tk.StringVar(value=SlotKind.CHROME.value)
        self.url_var = tk.StringVar(value=DEFAULT_ROBLOX_URL)
        self.path_var = tk.StringVar(value="")
        self.isolate_var = tk.BooleanVar(value=True)

        body = tk.Frame(self, bg=BG, padx=16, pady=14)
        body.pack(fill="both", expand=True)

        rows = [
            ("Slot ID", tk.Entry(body, textvariable=self.id_var, bg=CARD, fg=FG, insertbackground=FG, relief="flat")),
            ("Name", tk.Entry(body, textvariable=self.name_var, bg=CARD, fg=FG, insertbackground=FG, relief="flat")),
            (
                "Type",
                ttk.Combobox(
                    body,
                    textvariable=self.kind_var,
                    values=[k.value for k in SlotKind],
                    state="readonly",
                ),
            ),
            ("URL (chrome)", tk.Entry(body, textvariable=self.url_var, bg=CARD, fg=FG, insertbackground=FG, relief="flat")),
            ("Custom Path (opt)", tk.Entry(body, textvariable=self.path_var, bg=CARD, fg=FG, insertbackground=FG, relief="flat")),
        ]
        for idx, (label, widget) in enumerate(rows):
            tk.Label(body, text=label, bg=BG, fg=MUTED, anchor="w", font=("Segoe UI", 9, "bold")).grid(
                row=idx, column=0, sticky="w", padx=(0, 12), pady=5
            )
            widget.grid(row=idx, column=1, sticky="ew", pady=5, ipady=3)

        tk.Checkbutton(
            body,
            text="Use separate Chrome profile (--user-data-dir)",
            variable=self.isolate_var,
            bg=BG,
            fg=FG,
            selectcolor=CARD,
            activebackground=BG,
            activeforeground=FG,
        ).grid(row=len(rows), column=0, columnspan=2, sticky="w", pady=(6, 10))

        btns = tk.Frame(body, bg=BG)
        btns.grid(row=len(rows) + 1, column=0, columnspan=2, sticky="e")
        tk.Button(btns, text="Cancel", command=self.destroy, bg=BTN_BG, fg=FG, relief="flat", padx=12, pady=5).pack(
            side="left", padx=(0, 8)
        )
        tk.Button(
            btns,
            text="Add Slot",
            command=self._submit,
            bg=BLUE,
            fg=BG,
            relief="flat",
            padx=12,
            pady=5,
            font=("Segoe UI", 9, "bold"),
        ).pack(side="left")

        body.columnconfigure(1, minsize=230)

    def _submit(self) -> None:
        try:
            slot = SlotConfig(
                id=self.id_var.get(),
                name=self.name_var.get(),
                kind=SlotKind(self.kind_var.get()),
                url=self.url_var.get(),
                isolate_profile=bool(self.isolate_var.get()),
                custom_path=self.path_var.get().strip() or None,
            )
            self._on_create(slot)
        except LauncherError as exc:
            messagebox.showerror("Invalid Slot", exc.format_message(), parent=self)
            return
        self.destroy()


class SessionLauncherApp:
    """Compact two-slot desktop launcher window."""

    def __init__(self, root: tk.Tk, manager: SessionManager | None = None) -> None:
        self.root = root
        self.manager = manager or SessionManager()
        self._after_id: str | None = None
        self._card_widgets: dict[str, dict[str, tk.Widget]] = {}

        self.root.title("Roblox Session Launcher")
        self.root.geometry("640x460")
        self.root.minsize(560, 380)
        self.root.configure(bg=BG)
        self.root.protocol("WM_DELETE_WINDOW", self.on_exit)

        self._build_layout()
        self._acquire_initial_lock()
        self.refresh_ui()
        self._schedule_poll()

    def _btn(
        self,
        parent: tk.Widget,
        text: str,
        command,
        bg: str = BTN_BG,
        fg: str = FG,
        padx: int = 12,
    ) -> tk.Button:
        return tk.Button(
            parent,
            text=text,
            command=command,
            bg=bg,
            fg=fg,
            activebackground=BLUE,
            activeforeground=BG,
            relief="flat",
            padx=padx,
            pady=5,
            cursor="hand2",
            font=("Segoe UI", 9, "bold"),
        )

    def _build_layout(self) -> None:
        header = tk.Frame(self.root, bg=BG, padx=18, pady=14)
        header.pack(fill="x")

        title_col = tk.Frame(header, bg=BG)
        title_col.pack(side="left")
        tk.Label(
            title_col,
            text="Roblox Session Launcher",
            bg=BG,
            fg=FG,
            font=("Segoe UI", 15, "bold"),
        ).pack(anchor="w")
        tk.Label(
            title_col,
            text="official apps only — close this window anytime to exit",
            bg=BG,
            fg=MUTED,
            font=("Segoe UI", 9),
        ).pack(anchor="w")

        self.lock_badge = tk.Label(
            header,
            text="Lock Inactive",
            bg=AMBER,
            fg=BG,
            padx=10,
            pady=4,
            font=("Segoe UI", 9, "bold"),
        )
        self.lock_badge.pack(side="right", pady=4)

        self.alert_frame = tk.Frame(self.root, bg="#451a03", padx=14, pady=8)
        self.alert_label = tk.Label(
            self.alert_frame,
            text="Another Roblox window was already open before starting the launcher.",
            bg="#451a03",
            fg="#fde68a",
            font=("Segoe UI", 9),
        )
        self.alert_label.pack(side="left")
        self._btn(
            self.alert_frame,
            "Close Existing & Retry",
            self.on_close_existing,
            bg=AMBER,
            fg=BG,
            padx=10,
        ).pack(side="right")

        self.slots_container = tk.Frame(self.root, bg=BG, padx=18, pady=6)
        self.slots_container.pack(fill="both", expand=True)

        bottom = tk.Frame(self.root, bg=BG, padx=18, pady=10)
        bottom.pack(fill="x")
        self._btn(bottom, "Start Both", self.on_start_both, bg=GREEN, fg=BG).pack(side="left", padx=(0, 6))
        self._btn(bottom, "Stop All", self.on_stop_all, bg=RED, fg=FG).pack(side="left", padx=(0, 6))
        self._btn(bottom, "+ Add Slot", self.on_add_slot, bg=BLUE, fg=BG).pack(side="left", padx=(0, 6))
        self._btn(bottom, "Check Setup", self.on_check_setup).pack(side="left")
        self._btn(bottom, "Exit", self.on_exit).pack(side="right")

        self.status_var = tk.StringVar(value="Ready.")
        tk.Label(
            self.root,
            textvariable=self.status_var,
            bg="#0b1220",
            fg=MUTED,
            anchor="w",
            padx=18,
            pady=6,
            font=("Segoe UI", 9),
        ).pack(fill="x", side="bottom")

    def _set_status(self, message: str) -> None:
        self.status_var.set(message)

    def _acquire_initial_lock(self) -> None:
        if not self.manager.backend.is_windows():
            self._set_status("Preview mode (non-Windows OS). Launching requires Windows 10/11.")
            return
        lock = self.manager.ensure_lock()
        if lock.active:
            self._set_status("Session lock active — you can start Slot A and Slot B now.")
        elif lock.message:
            self._set_status(lock.message)

    def _update_lock_banner(self) -> None:
        if not self.manager.backend.is_windows():
            self.lock_badge.configure(text="Non-Windows Preview", bg="#64748b", fg=FG)
            self.alert_frame.pack_forget()
            return
        status = self.manager.lock.status()
        if status.active:
            self.lock_badge.configure(text="Session Lock: Ready", bg=GREEN, fg=BG)
            self.alert_frame.pack_forget()
        else:
            retry = self.manager.ensure_lock()
            if retry.active:
                self.lock_badge.configure(text="Session Lock: Ready", bg=GREEN, fg=BG)
                self.alert_frame.pack_forget()
            else:
                self.lock_badge.configure(text="Existing Roblox Open", bg=AMBER, fg=BG)
                self.alert_frame.pack(fill="x", padx=18, pady=(0, 6), before=self.slots_container)

    def _rebuild_cards(self, sessions: list[SessionState]) -> None:
        for child in self.slots_container.winfo_children():
            child.destroy()
        self._card_widgets.clear()

        for state in sessions:
            slot = state.slot
            card = tk.Frame(self.slots_container, bg=CARD, padx=14, pady=12)
            card.pack(fill="x", pady=5)

            left = tk.Frame(card, bg=CARD)
            left.pack(side="left", fill="x", expand=True)

            title_row = tk.Frame(left, bg=CARD)
            title_row.pack(anchor="w")
            tk.Label(
                title_row,
                text=slot.name,
                bg=CARD,
                fg=FG,
                font=("Segoe UI", 11, "bold"),
            ).pack(side="left")
            tk.Label(
                title_row,
                text=f"  {slot.id} · {slot.kind.value}",
                bg=CARD,
                fg=MUTED,
                font=("Segoe UI", 9),
            ).pack(side="left")

            status_lbl = tk.Label(
                left,
                text=format_slot_summary(state),
                bg=CARD,
                fg=self._status_color(state.status),
                font=("Segoe UI", 9, "bold"),
            )
            status_lbl.pack(anchor="w", pady=(3, 0))

            right = tk.Frame(card, bg=CARD)
            right.pack(side="right")

            start_btn = self._btn(
                right,
                "Start",
                lambda sid=slot.id: self.on_start_slot(sid),
                bg=BLUE,
                fg=BG,
            )
            start_btn.pack(side="left", padx=(0, 6))
            stop_btn = self._btn(
                right,
                "Stop",
                lambda sid=slot.id: self.on_stop_slot(sid),
            )
            stop_btn.pack(side="left")

            if slot.id not in DEFAULT_SLOTS:
                self._btn(
                    right,
                    "×",
                    lambda sid=slot.id: self.on_remove_slot(sid),
                    bg=CARD,
                    fg=MUTED,
                    padx=8,
                ).pack(side="left", padx=(4, 0))

            self._card_widgets[slot.id] = {
                "status": status_lbl,
                "start": start_btn,
                "stop": stop_btn,
            }

    def _status_color(self, status: SlotStatus) -> str:
        if status == SlotStatus.RUNNING:
            return GREEN
        if status == SlotStatus.STARTING:
            return AMBER
        if status == SlotStatus.ERROR:
            return RED
        return MUTED

    def refresh_ui(self) -> None:
        try:
            sessions = self.manager.refresh()
        except LauncherError as exc:
            self._set_status(exc.message)
            return

        current_ids = [s.slot.id for s in sessions]
        if current_ids != list(self._card_widgets.keys()):
            self._rebuild_cards(sessions)

        for state in sessions:
            widgets = self._card_widgets.get(state.slot.id)
            if not widgets:
                continue
            status_lbl: tk.Label = widgets["status"]  # type: ignore[assignment]
            start_btn: tk.Button = widgets["start"]  # type: ignore[assignment]
            stop_btn: tk.Button = widgets["stop"]  # type: ignore[assignment]

            running = state.status in (SlotStatus.STARTING, SlotStatus.RUNNING)
            status_lbl.configure(
                text=format_slot_summary(state),
                fg=self._status_color(state.status),
            )
            start_btn.configure(state="disabled" if running else "normal")
            stop_btn.configure(state="normal" if running else "disabled")

        self._update_lock_banner()

    def _schedule_poll(self) -> None:
        self._after_id = self.root.after(1500, self._poll)

    def _poll(self) -> None:
        self.refresh_ui()
        self._schedule_poll()

    def on_start_slot(self, slot_id: str) -> None:
        try:
            state = self.manager.start_slot(slot_id)
            self._set_status(f"Started {slot_id} ({format_slot_summary(state)}).")
        except LauncherError as exc:
            self._set_status(exc.message)
            messagebox.showerror("Could Not Start Session", exc.format_message(), parent=self.root)
        finally:
            self.refresh_ui()

    def on_stop_slot(self, slot_id: str) -> None:
        try:
            self.manager.stop_slot(slot_id)
            self._set_status(f"Stopped {slot_id}.")
        except LauncherError as exc:
            self._set_status(exc.message)
            messagebox.showerror("Could Not Stop Session", exc.format_message(), parent=self.root)
        finally:
            self.refresh_ui()

    def on_start_both(self) -> None:
        for slot_id in ("slot-a", "slot-b"):
            self.on_start_slot(slot_id)

    def on_stop_all(self) -> None:
        try:
            stopped = self.manager.stop_all()
            self._set_status(
                f"Stopped {len(stopped)} session(s)." if stopped else "No running sessions."
            )
        except LauncherError as exc:
            self._set_status(exc.message)
            messagebox.showerror("Stop Failed", exc.format_message(), parent=self.root)
        finally:
            self.refresh_ui()

    def on_close_existing(self) -> None:
        if not messagebox.askyesno(
            "Close Existing Roblox",
            "Close already-open Roblox windows so the launcher can acquire the session lock?",
            parent=self.root,
        ):
            return
        try:
            count = self.manager.close_external_roblox()
            self._set_status(f"Closed {count} existing Roblox window(s).")
        except LauncherError as exc:
            self._set_status(exc.message)
            messagebox.showerror("Could Not Close Roblox", exc.format_message(), parent=self.root)
        finally:
            self.refresh_ui()

    def on_add_slot(self) -> None:
        def _create(slot: SlotConfig) -> None:
            self.manager.add_slot(slot)
            self._set_status(f"Added slot {slot.id}.")
            self.refresh_ui()

        AddSlotDialog(self.root, on_create=_create)

    def on_remove_slot(self, slot_id: str) -> None:
        if not messagebox.askyesno("Remove Slot", f"Remove '{slot_id}'?", parent=self.root):
            return
        try:
            self.manager.remove_slot(slot_id)
            self._set_status(f"Removed {slot_id}.")
        except LauncherError as exc:
            self._set_status(exc.message)
            messagebox.showerror("Remove Failed", exc.format_message(), parent=self.root)
        finally:
            self.refresh_ui()

    def on_check_setup(self) -> None:
        report, lock_status = self.manager.check_setup()
        lines = [
            f"Microsoft Store Roblox: {'OK' if report.store_found else 'Missing'}"
            + (f"\n  {report.store_aumid}" if report.store_aumid else ""),
            f"Desktop Roblox Player: {'OK' if report.desktop_found else 'Missing'}"
            + (f"\n  {report.desktop_exe}" if report.desktop_exe else ""),
            f"Google Chrome: {'OK' if report.chrome_found else 'Missing'}"
            + (f"\n  {report.chrome_exe}" if report.chrome_exe else ""),
            f"Session Lock: {'Active' if lock_status.active else 'Inactive'}"
            + (f"\n  {lock_status.message}" if lock_status.message else ""),
        ]
        if report.warnings:
            lines.append("\nNotes:")
            for warning in report.warnings:
                lines.append(f"- {warning}")
        messagebox.showinfo("Setup Check", "\n".join(lines), parent=self.root)

    def on_exit(self) -> None:
        if self._after_id is not None:
            try:
                self.root.after_cancel(self._after_id)
            except tk.TclError:
                pass
            self._after_id = None
        self.manager.shutdown()
        self.root.destroy()


def main(manager: SessionManager | None = None) -> int:
    root = tk.Tk()
    SessionLauncherApp(root, manager=manager)
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
