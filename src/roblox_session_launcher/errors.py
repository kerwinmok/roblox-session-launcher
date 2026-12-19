"""Typed exceptions with optional user-facing hints."""


class LauncherError(Exception):
    """Base error raised by launcher operations."""

    def __init__(self, message: str, hint: str | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.hint = hint

    def format_message(self) -> str:
        if self.hint:
            return f"{self.message}\nHint: {self.hint}"
        return self.message


class PlatformError(LauncherError):
    """Raised when a Windows-only action is called on another OS."""


class ConfigError(LauncherError):
    """Raised when the slot config file cannot be read or validated."""


class SlotNotFoundError(LauncherError):
    """Raised when a requested slot ID does not exist."""


class SlotExistsError(LauncherError):
    """Raised when adding a slot ID that already exists."""


class SlotRunningError(LauncherError):
    """Raised when trying to start or remove a slot that is already running."""


class AppNotInstalledError(LauncherError):
    """Raised when Roblox or Chrome cannot be found on this PC."""


class InvalidPathError(LauncherError):
    """Raised when a configured executable path does not exist."""


class PermissionDeniedError(LauncherError):
    """Raised when Windows denies permission for a requested operation."""


class LaunchError(LauncherError):
    """Raised when starting an official app or browser fails."""
