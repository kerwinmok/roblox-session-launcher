"""Unit tests for SlotStore config loading, validation, and saving."""

from pathlib import Path

import pytest

from roblox_session_launcher.config import SlotStore
from roblox_session_launcher.errors import ConfigError, SlotExistsError, SlotNotFoundError
from roblox_session_launcher.models import SlotConfig, SlotKind


def test_creates_default_store_and_chrome_slots(tmp_path: Path) -> None:
    store = SlotStore(config_path=tmp_path / "slots.json")
    slots = store.load()

    assert [s.id for s in slots] == ["slot-a", "slot-b"]
    assert slots[0].kind == SlotKind.STORE
    assert slots[1].kind == SlotKind.CHROME
    assert slots[1].isolate_profile is True
    assert store.config_path.is_file()


def test_add_get_remove_and_duplicate_checks(tmp_path: Path) -> None:
    store = SlotStore(config_path=tmp_path / "slots.json")
    store.load()

    extra = SlotConfig(id="slot-c", name="Extra Desktop", kind=SlotKind.DESKTOP)
    store.add(extra)
    assert store.get("slot-c").kind == SlotKind.DESKTOP

    with pytest.raises(SlotExistsError):
        store.add(extra)

    store.remove("slot-c")
    with pytest.raises(SlotNotFoundError):
        store.get("slot-c")
    with pytest.raises(SlotNotFoundError):
        store.remove("slot-c")


def test_invalid_json_and_duplicate_ids_raise_config_error(tmp_path: Path) -> None:
    cfg = tmp_path / "slots.json"
    cfg.write_text("{bad json", encoding="utf-8")
    with pytest.raises(ConfigError):
        SlotStore(config_path=cfg).load()

    cfg.write_text(
        '{"slots": ['
        '{"id": "slot-a", "name": "One", "kind": "store"},'
        '{"id": "slot-a", "name": "Two", "kind": "desktop"}'
        "]}",
        encoding="utf-8",
    )
    with pytest.raises(ConfigError):
        SlotStore(config_path=cfg).load()


def test_profile_dir_default_and_custom(tmp_path: Path) -> None:
    store = SlotStore(config_path=tmp_path / "slots.json", data_dir=tmp_path / "data")
    slot = SlotConfig(id="slot-b", name="Chrome", kind=SlotKind.CHROME)
    assert store.profile_dir_for(slot) == tmp_path / "data" / "profiles" / "slot-b"

    custom = tmp_path / "my-chrome"
    slot_custom = SlotConfig(
        id="slot-c",
        name="Chrome 2",
        kind=SlotKind.CHROME,
        profile_dir=str(custom),
    )
    assert store.profile_dir_for(slot_custom) == custom


def test_load_uses_stat_cache_and_returns_copies(tmp_path: Path, monkeypatch) -> None:
    cfg = tmp_path / "slots.json"
    store = SlotStore(config_path=cfg)
    store.load()

    reads = 0
    real_read_text = Path.read_text

    def counting_read_text(self: Path, *args, **kwargs) -> str:
        nonlocal reads
        if self == cfg:
            reads += 1
        return real_read_text(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", counting_read_text)

    first = store.load()
    assert reads == 0  # populated by save() when defaults were created
    first[0].name = "MUTATED"
    second = store.load()
    assert reads == 0
    assert second[0].name == "Microsoft Store Roblox"

    # External rewrite with changed size invalidates the cache.
    cfg.write_text(
        '{"version": 1, "slots": [{"id": "slot-z", "name": "External Slot", "kind": "desktop"}]}',
        encoding="utf-8",
    )
    reloaded = store.load()
    assert reads == 1
    assert [s.id for s in reloaded] == ["slot-z"]

