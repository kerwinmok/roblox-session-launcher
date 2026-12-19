"""Allow `python -m roblox_session_launcher` to open the GUI or run CLI commands."""

import sys

from .cli import main as cli_main
from .gui import main as gui_main

if __name__ == "__main__":
    if len(sys.argv) > 1:
        raise SystemExit(cli_main())
    raise SystemExit(gui_main())
