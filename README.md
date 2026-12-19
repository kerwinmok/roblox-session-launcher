# roblox-session-launcher

A small local Windows 10/11 desktop launcher for running two official Roblox sessions side by side — built for playing on two accounts at the same time (e.g. tower defense games):

- **slot-a (`store`)**: Microsoft Store Roblox app (Account 1)
- **slot-b (`chrome`)**: Google Chrome / browser-launched Roblox client with an isolated Chrome profile (Account 2)

You can also add more desktop or browser slots later from the GUI (**+ Add Slot**) or CLI (`rsl add-slot`).

## Scope

This project only launches the official apps and holds its own local Windows session mutex:

- Does **not** modify any Roblox files
- Does **not** touch anti-cheat
- Does **not** inject into Roblox or inspect/modify Roblox process memory or handles

## Quick start (Windows 10/11)

Requirements: Python 3.10+ on Windows 10 or 11 (Tkinter comes with the standard Windows Python installer).

### Option A: one-click `run.bat`

Clone the repo and double-click **`run.bat`**. On first run it creates `.venv`, installs dependencies, and opens the launcher window with no leftover console.

### Option B: terminal (one command to install, one to run)

```powershell
git clone https://github.com/kerwinmok/roblox-session-launcher.git
cd roblox-session-launcher
pip install -e .
```

Run the desktop GUI:

```powershell
roblox-session-launcher
```

*(Or `python -m roblox_session_launcher` if the Python Scripts folder isn't on `PATH`.)*

## How to start the Store session and Chrome session together

1. Make sure **Microsoft Store Roblox**, **Google Chrome**, and the **desktop Roblox Player** (installed once by clicking Play on roblox.com) are installed. Click **Check Setup** in the app (or run `rsl doctor`) to verify.
2. Open `roblox-session-launcher` (or double-click `run.bat`).
   - If the top-right badge says **Session Lock: Ready** (green), you're good to go.
   - If a Roblox window was already open before you started the launcher, the banner will show **Existing Roblox Open** — click **Close Existing & Retry** (or close that window manually) so the launcher can grab a clean lock first.
3. **Slot A (Microsoft Store Roblox)**:
   - Click **Start** on `slot-a` (or click **Start Both**).
   - Sign into **Account 1** inside the Microsoft Store Roblox app.
4. **Slot B (Chrome / Browser Roblox)**:
   - Click **Start** on `slot-b`.
   - This opens a separate Chrome window with its own profile folder at `~/.roblox-session-launcher/profiles/slot-b`, so logins stay separate from your regular browser.
   - Sign into **Account 2** on roblox.com and click Play on a game. The launcher picks up the spawned `RobloxPlayerBeta.exe` PID and shows it live on `slot-b`.
5. Each slot has its own **Start** and **Stop** buttons (plus **Start Both** and **Stop All**).
6. When you're done, click **Exit** (or the window **X**). The launcher releases its mutex handles and exits right away — no background tray app stays running.

## How it works

On Windows, the desktop Roblox client normally checks for two named kernel objects (`ROBLOX_singletonEvent` and `ROBLOX_singletonMutex`) and closes itself if another Roblox instance is already running.

While this launcher is open, it calls standard Windows `kernel32.CreateMutexW` inside its own process to create and hold those mutex names (and releases/closes them with `ReleaseMutex` + `CloseHandle` on exit). Because it holds the lock before the clients start, both official sessions can stay open together without modifying any game files or touching Roblox processes.

- **slot-a** launches the installed Microsoft Store package via `explorer.exe shell:AppsFolder\<AUMID>` (auto-detected via `Get-AppxPackage` and `AppxManifest.xml`).
- **slot-b** launches Chrome with `--user-data-dir` so Account 2 stays logged in separately.
- Extra slots (`slot-c`, etc.) can use `chrome` or `desktop` (direct `RobloxPlayerBeta.exe --app`) and are saved in `~/.roblox-session-launcher/slots.json` (override with `RSL_HOME` or `RSL_CONFIG`).

## CLI option

| Command | What it does |
| --- | --- |
| `rsl status` (or `rsl ps`) | Show session lock state, slots, PIDs, and uptime (`--json` supported) |
| `rsl start <slot>` | Start one slot (`--url` overrides Chrome URL, `--hold` keeps lock until Ctrl+C) |
| `rsl start-both` | Hold the lock and start `slot-a` + `slot-b` together until Ctrl+C |
| `rsl stop <slot>` / `rsl stop --all` | Stop one slot or all managed slots |
| `rsl add-slot <id> --kind {store,chrome,desktop}` | Add another slot (`--name`, `--url`, `--path`, `--no-isolate`) |
| `rsl remove-slot <id>` | Remove a stopped slot |
| `rsl doctor` | Check Store Roblox, desktop Roblox Player, Chrome, and lock status |
| `rsl ui` | Open the desktop GUI |

## Troubleshooting

- **Microsoft Store Roblox missing**: install Roblox from the Microsoft Store once, or pass `--path "<PackageFamilyName>!<AppId>"`.
- **Desktop Roblox Player missing**: open roblox.com in Chrome and press Play on any game once so the official installer runs.
- **Chrome missing**: install Google Chrome or set a custom `chrome.exe` path on the slot.
- **Existing Roblox Open banner**: close any Roblox window started outside the launcher (or click **Close Existing & Retry**).
- **Missing permissions**: if Windows denies stopping a window or creating the lock, close Roblox manually or run the launcher with elevated permissions.
- **Linux / macOS**: tests and UI preview work, but launching and the Windows session lock require Windows 10/11.

## Running tests

```powershell
pip install -e ".[dev]"
pytest -v
```

## Limitations and risks

- Windows only allows **one** Microsoft Store app instance per Windows user account (additional slots beyond `slot-a` use Chrome or the desktop client).
- Roblox does not officially support running multiple sessions at once on one PC. Future updates can change the singleton lock names or how the Microsoft Store package is bundled.
- Keep it to normal personal play on your own machine. Pairing multiple accounts with macros, bots, or automation carries a much higher risk of account enforcement.
- No warranties — use at your own risk.
