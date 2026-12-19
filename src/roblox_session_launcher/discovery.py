"""Auto-discovery for Microsoft Store Roblox, desktop Roblox Player, and Chrome."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

from .errors import InvalidPathError
from .models import CheckReport


def _desktop_search_roots() -> list[Path]:
    roots: list[Path] = []
    for env_var in ("LOCALAPPDATA", "ProgramFiles(x86)", "ProgramFiles"):
        base = os.environ.get(env_var)
        if base:
            roots.append(Path(base) / "Roblox" / "Versions")
    return roots


_store_cache: tuple[str | None, str | None] | None = None
_desktop_exe_cache: str | None = None
_chrome_exe_cache: str | None = None


def package_family_from_full_name(full_name: str) -> str | None:
    """Derive PackageFamilyName from a Windows PackageFullName string."""
    parts = full_name.strip().split("_")
    if len(parts) < 5 or not parts[0] or not parts[-1]:
        return None
    return f"{parts[0]}_{parts[-1]}"


def find_desktop_roblox_exe(
    custom_path: str | None = None,
    search_roots: list[Path] | None = None,
) -> str | None:
    """Return the newest installed RobloxPlayerBeta.exe, or validate custom_path."""
    global _desktop_exe_cache
    if custom_path:
        path = Path(custom_path).expanduser()
        if not path.is_file():
            raise InvalidPathError(
                f"roblox executable not found: {path}",
                hint="point custom_path to an existing RobloxPlayerBeta.exe",
            )
        return str(path)

    if search_roots is None and _desktop_exe_cache and Path(_desktop_exe_cache).is_file():
        return _desktop_exe_cache

    roots = search_roots if search_roots is not None else _desktop_search_roots()
    candidates: list[tuple[float, Path]] = []
    for root in roots:
        if not root.is_dir():
            continue
        for entry in root.iterdir():
            if not entry.is_dir():
                continue
            exe = entry / "RobloxPlayerBeta.exe"
            if exe.is_file():
                try:
                    candidates.append((exe.stat().st_mtime, exe))
                except OSError:
                    continue

    if not candidates:
        return None
    candidates.sort(key=lambda pair: pair[0], reverse=True)
    found = str(candidates[0][1])
    if search_roots is None:
        _desktop_exe_cache = found
    return found


def parse_appx_json(raw: str) -> list[dict]:
    """Parse ConvertTo-Json output from Get-AppxPackage (single object or list)."""
    text = raw.strip()
    if not text:
        return []
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        return []
    if isinstance(parsed, dict):
        return [parsed]
    if isinstance(parsed, list):
        return [item for item in parsed if isinstance(item, dict)]
    return []


def extract_app_id_from_manifest(xml_text: str) -> str:
    """Return the first Application Id from AppxManifest.xml, defaulting to 'App'."""
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return "App"
    for elem in root.iter():
        if elem.tag.split("}", 1)[-1] == "Application":
            app_id = elem.attrib.get("Id")
            if app_id:
                return app_id
    return "App"


def _app_id_from_install_dir(install_dir: str | None) -> str:
    if not install_dir:
        return "App"
    manifest = Path(install_dir) / "AppxManifest.xml"
    if manifest.is_file():
        try:
            return extract_app_id_from_manifest(
                manifest.read_text(encoding="utf-8", errors="ignore")
            )
        except OSError:
            pass
    return "App"


def _find_store_roblox_via_registry() -> tuple[str | None, str | None]:
    if sys.platform != "win32":
        return None, None
    import winreg

    packages_key = (
        r"Software\Classes\Local Settings\Software\Microsoft\Windows"
        r"\CurrentVersion\AppModel\Repository\Packages"
    )
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, packages_key) as root_key:
            idx = 0
            while True:
                try:
                    sub_name = winreg.EnumKey(root_key, idx)
                except OSError:
                    break
                idx += 1
                if not sub_name.lower().startswith("robloxcorporation.roblox"):
                    continue
                family = package_family_from_full_name(sub_name)
                if not family:
                    continue
                install_dir: str | None = None
                try:
                    with winreg.OpenKey(root_key, sub_name) as pkg_key:
                        root_val, _ = winreg.QueryValueEx(pkg_key, "PackageRootFolder")
                        if root_val:
                            install_dir = str(root_val)
                except OSError:
                    pass
                app_id = _app_id_from_install_dir(install_dir)
                return f"{family}!{app_id}", install_dir
    except OSError:
        return None, None
    return None, None


def find_store_roblox(
    custom_aumid: str | None = None,
    use_cache: bool = True,
) -> tuple[str | None, str | None]:
    """Return (aumid, install_dir) for Microsoft Store Roblox if installed."""
    global _store_cache
    if custom_aumid:
        return custom_aumid.strip(), None
    if sys.platform != "win32":
        return None, None
    if use_cache and _store_cache is not None and _store_cache[0]:
        return _store_cache

    reg_aumid, reg_dir = _find_store_roblox_via_registry()
    if reg_aumid:
        _store_cache = (reg_aumid, reg_dir)
        return _store_cache

    ps_cmd = (
        "Get-AppxPackage -Name '*ROBLOX*' "
        "| Select-Object Name, PackageFamilyName, InstallLocation "
        "| ConvertTo-Json -Compress"
    )
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        result = subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps_cmd],
            capture_output=True,
            text=True,
            timeout=8,
            creationflags=creationflags,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None, None

    if result.returncode != 0:
        return None, None

    packages = parse_appx_json(result.stdout)
    if not packages:
        return None, None

    pkg = packages[0]
    family = pkg.get("PackageFamilyName")
    install_dir = pkg.get("InstallLocation") or None
    if not family:
        return None, install_dir

    app_id = _app_id_from_install_dir(install_dir)
    found = (f"{family}!{app_id}", install_dir)
    _store_cache = found
    return found


def _chrome_registry_path() -> str | None:
    if sys.platform != "win32":
        return None
    import winreg

    subkey = r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\chrome.exe"
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        try:
            with winreg.OpenKey(hive, subkey) as key:
                value, _ = winreg.QueryValueEx(key, "")
                if value and Path(value).is_file():
                    return value
        except OSError:
            continue
    return None


def _default_chrome_paths() -> list[Path]:
    paths: list[Path] = []
    for env_var in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA"):
        base = os.environ.get(env_var)
        if base:
            paths.append(Path(base) / "Google" / "Chrome" / "Application" / "chrome.exe")
    return paths


def find_chrome_exe(
    custom_path: str | None = None,
    search_paths: list[Path] | None = None,
) -> str | None:
    """Locate Google Chrome executable, or validate custom_path."""
    global _chrome_exe_cache
    if custom_path:
        path = Path(custom_path).expanduser()
        if not path.is_file():
            raise InvalidPathError(
                f"chrome executable not found: {path}",
                hint="point custom_path to an existing chrome.exe",
            )
        return str(path)

    if search_paths is None and _chrome_exe_cache and Path(_chrome_exe_cache).is_file():
        return _chrome_exe_cache

    if search_paths is None:
        reg_path = _chrome_registry_path()
        if reg_path:
            _chrome_exe_cache = reg_path
            return reg_path
        candidates = _default_chrome_paths()
    else:
        candidates = search_paths

    for candidate in candidates:
        if candidate.is_file():
            found = str(candidate)
            if search_paths is None:
                _chrome_exe_cache = found
            return found
    return None


def check_environment() -> CheckReport:
    """Check whether Store Roblox, desktop Roblox Player, and Chrome are installed."""
    warnings: list[str] = []
    if sys.platform != "win32":
        warnings.append("running outside windows — launching requires windows 10/11")
        return CheckReport(warnings=warnings)

    store_aumid, _ = find_store_roblox(use_cache=False)
    desktop_exe = find_desktop_roblox_exe()
    chrome_exe = find_chrome_exe()

    if not store_aumid:
        warnings.append("microsoft store roblox not found — install it from the microsoft store")
    if not desktop_exe:
        warnings.append("desktop roblox player not found — click play on roblox.com once to install it")
    if not chrome_exe:
        warnings.append("google chrome not found — install chrome or set a custom browser path")

    return CheckReport(
        store_found=bool(store_aumid),
        store_aumid=store_aumid,
        desktop_found=bool(desktop_exe),
        desktop_exe=desktop_exe,
        chrome_found=bool(chrome_exe),
        chrome_exe=chrome_exe,
        warnings=warnings,
    )
