"""JSON-backed config store for Roblox session slots."""

from __future__ import annotations

import json
import os
import tempfile
from dataclasses import replace
from pathlib import Path

from .errors import ConfigError, SlotExistsError, SlotNotFoundError
from .models import DEFAULT_ROBLOX_URL, SlotConfig, SlotKind


def default_data_dir() -> Path:
    env_home = os.environ.get("RSL_HOME")
    if env_home:
        return Path(env_home).expanduser()
    return Path.home() / ".roblox-session-launcher"


def default_config_path() -> Path:
    env_config = os.environ.get("RSL_CONFIG")
    if env_config:
        return Path(env_config).expanduser()
    return default_data_dir() / "slots.json"


def default_slots() -> list[SlotConfig]:
    """Return the two default slots: Microsoft Store Roblox and Chrome / Browser Roblox."""
    return [
        SlotConfig(
            id="slot-a",
            name="Microsoft Store Roblox",
            kind=SlotKind.STORE,
            isolate_profile=False,
            notes="account 1 via microsoft store app",
        ),
        SlotConfig(
            id="slot-b",
            name="Chrome / Browser Roblox",
            kind=SlotKind.CHROME,
            url=DEFAULT_ROBLOX_URL,
            isolate_profile=True,
            notes="account 2 via isolated chrome profile",
        ),
    ]


class SlotStore:
    """Loads, validates, and atomically saves configured session slots."""

    def __init__(
        self,
        config_path: Path | str | None = None,
        data_dir: Path | str | None = None,
    ) -> None:
        self.config_path = (
            Path(config_path).expanduser() if config_path else default_config_path()
        )
        self.data_dir = (
            Path(data_dir).expanduser() if data_dir else self.config_path.parent
        )
        self._cached_stat: tuple[int, int] | None = None
        self._cached_slots: list[SlotConfig] | None = None

    def load(self) -> list[SlotConfig]:
        try:
            st = self.config_path.stat()
        except FileNotFoundError:
            slots = default_slots()
            self.save(slots)
            return [replace(slot) for slot in slots]
        except OSError as exc:
            raise ConfigError(
                f"failed to read config at {self.config_path}: {exc}",
                hint="fix file permissions or delete the file to recreate defaults",
            ) from exc

        stat_key = (st.st_mtime_ns, st.st_size)
        if self._cached_stat == stat_key and self._cached_slots is not None:
            return [replace(slot) for slot in self._cached_slots]

        try:
            payload = json.loads(self.config_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ConfigError(
                f"failed to read config at {self.config_path}: {exc}",
                hint="fix the JSON syntax or delete the file to recreate defaults",
            ) from exc

        raw_slots = payload.get("slots") if isinstance(payload, dict) else payload
        if not isinstance(raw_slots, list):
            raise ConfigError(
                f"invalid config format in {self.config_path}",
                hint="expected a JSON object with a 'slots' list",
            )

        slots: list[SlotConfig] = []
        seen: set[str] = set()
        for item in raw_slots:
            slot = SlotConfig.from_dict(item)
            if slot.id in seen:
                raise ConfigError(f"duplicate slot id {slot.id!r} in {self.config_path}")
            seen.add(slot.id)
            slots.append(slot)

        self._cached_stat = stat_key
        self._cached_slots = [replace(slot) for slot in slots]
        return slots

    def save(self, slots: list[SlotConfig]) -> None:
        self.config_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {"version": 1, "slots": [slot.to_dict() for slot in slots]}
        serialized = json.dumps(payload, indent=2) + "\n"

        fd, tmp_name = tempfile.mkstemp(
            dir=str(self.config_path.parent),
            prefix=".slots-",
            suffix=".tmp",
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(serialized)
            os.replace(tmp_name, self.config_path)
            st = self.config_path.stat()
            self._cached_stat = (st.st_mtime_ns, st.st_size)
            self._cached_slots = [replace(slot) for slot in slots]
        except OSError as exc:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise ConfigError(f"failed to write config to {self.config_path}: {exc}") from exc

    def get(self, slot_id: str) -> SlotConfig:
        for slot in self.load():
            if slot.id == slot_id:
                return slot
        raise SlotNotFoundError(
            f"slot {slot_id!r} not found",
            hint="run 'rsl status' to see configured slots",
        )

    def add(self, slot: SlotConfig) -> SlotConfig:
        slots = self.load()
        if any(existing.id == slot.id for existing in slots):
            raise SlotExistsError(
                f"slot {slot.id!r} already exists",
                hint="pick a different id or remove the existing slot first",
            )
        slots.append(slot)
        self.save(slots)
        return slot

    def remove(self, slot_id: str) -> None:
        slots = self.load()
        remaining = [slot for slot in slots if slot.id != slot_id]
        if len(remaining) == len(slots):
            raise SlotNotFoundError(f"slot {slot_id!r} not found")
        self.save(remaining)

    def profile_dir_for(self, slot: SlotConfig) -> Path:
        if slot.profile_dir:
            return Path(slot.profile_dir).expanduser()
        return self.data_dir / "profiles" / slot.id
