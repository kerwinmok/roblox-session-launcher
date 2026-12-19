# roblox-session-launcher

A small local Windows 10/11 desktop launcher for running two Roblox sessions side by side — built for playing on two accounts at once (e.g. tower defense games):

- **slot-a**: Microsoft Store Roblox app (Account 1)
- **slot-b**: Google Chrome / browser-launched Roblox client with an isolated Chrome profile (Account 2)

You can also add more desktop/browser slots later from the GUI or CLI.

## Scope

This tool only launches the official apps and manages its own local Windows session lock:

- Does **not** modify any Roblox files
- Does **not** touch anti-cheat
- Does **not** inject into or inspect Roblox process memory or handles

## How it works (short version)

On Windows, the desktop Roblox client normally checks for a named mutex/event (`ROBLOX_singletonEvent` and `ROBLOX_singletonMutex`) and exits if another client is already open. While this launcher is running, it creates and holds those named mutexes inside its own process using standard Windows `kernel32.CreateMutexW`, so both official sessions can stay open together. When you click **Exit** (or close the window), the launcher releases its lock and exits right away.

The Microsoft Store version runs in its own Windows app container, and the Chrome slot launches Chrome with a separate `--user-data-dir` so your browser logins stay separate.

## Setup

Target platform: Windows 10/11 with Python 3.10+. Full install, GUI/CLI commands, and troubleshooting steps are coming as the modules land.

## Limitations and risks

- Windows only allows one Microsoft Store app instance per Windows user account.
- Roblox does not officially support running multiple sessions at once, and future updates could change the singleton check or Store app packaging.
- Keep it to normal personal gameplay on your own PC (avoid macros/botting). Use at your own risk.
