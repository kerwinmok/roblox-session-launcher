"""Local Windows desktop launcher for running separate official Roblox sessions."""

from .errors import (
    AppNotInstalledError,
    ConfigError,
    InvalidPathError,
    LauncherError,
    LaunchError,
    PermissionDeniedError,
    PlatformError,
    SlotExistsError,
    SlotNotFoundError,
    SlotRunningError,
)

__version__ = "0.1.0"

__all__ = [
    "__version__",
    "AppNotInstalledError",
    "ConfigError",
    "InvalidPathError",
    "LauncherError",
    "LaunchError",
    "PermissionDeniedError",
    "PlatformError",
    "SlotExistsError",
    "SlotNotFoundError",
    "SlotRunningError",
]
