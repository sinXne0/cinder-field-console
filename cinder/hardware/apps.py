"""Installed launcher applications for the Apps and Store modules."""

from __future__ import annotations

import shlex
from dataclasses import dataclass
from pathlib import Path


@dataclass
class AppEntry:
    name: str
    exec: str
    categories: list[str]
    icon: str
    source: str
    desktop: str
    path: str = ""

    @property
    def category(self) -> str:
        return self.categories[0] if self.categories else "Other"

    @property
    def detail(self) -> str:
        return f"{self.category}  {self.source}"


# System desktop entries are normally hidden once APPLaunch entries exist, so
# Cinder's Apps screen is not flooded with the whole desktop.  These are the
# native, device-facing apps that must still be listed even when installed as
# system packages.
NATIVE_SYSTEM_APPS = ("planes", "planes-overhead", "raspyjack")


def _is_native_system_app(entry: "AppEntry") -> bool:
    haystack = f"{entry.name} {entry.desktop}".lower()
    return any(token in haystack for token in NATIVE_SYSTEM_APPS)


def _roots() -> list[Path]:
    home = Path.home()
    return [
        Path("/usr/share/APPLaunch/applications"),
        Path("/usr/share/applications"),
        home / ".local/share/applications",
    ]


def _parse(path: Path) -> dict[str, str]:
    fields: dict[str, str] = {}
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return fields
    for line in lines:
        if line.startswith("[") and line.strip() != "[Desktop Entry]":
            break
        if "=" not in line or line.lstrip().startswith("#"):
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        if key in ("Name", "Exec", "Icon", "Categories", "Type",
                   "NoDisplay", "Hidden", "Terminal", "Path"):
            fields.setdefault(key, value.strip())
    return fields


def installed_apps() -> list[AppEntry]:
    seen: set[str] = set()
    out: list[AppEntry] = []
    for root in _roots():
        if not root.exists():
            continue
        for path in sorted(root.glob("*.desktop")):
            fields = _parse(path)
            if fields.get("Type", "Application") != "Application":
                continue
            if fields.get("NoDisplay", "").lower() == "true":
                continue
            if fields.get("Hidden", "").lower() == "true":
                continue
            name = fields.get("Name", "").strip()
            if not name or name in seen:
                continue
            seen.add(name)
            categories = [c for c in fields.get("Categories", "").split(";") if c]
            out.append(AppEntry(
                name=name,
                exec=fields.get("Exec", ""),
                categories=categories,
                icon=fields.get("Icon", ""),
                source="APPLaunch" if "APPLaunch" in str(root) else (
                    "local" if root == Path.home() / ".local/share/applications"
                    else "system"),
                desktop=path.name,
                path=fields.get("Path", ""),
            ))
    if any(app.source == "APPLaunch" for app in out):
        # Keep APPLaunch and local apps, but drop general desktop apps.  Still
        # surface the device-native system apps such as Planes Overhead.
        out = [app for app in out
               if app.source != "system" or _is_native_system_app(app)]
    out.sort(key=lambda app: (app.category.lower(), app.name.lower()))
    return out


def find_app(query: str) -> AppEntry | None:
    """Find an installed app by name, regardless of its desktop source."""
    needle = str(query or "").strip().lower()
    if not needle:
        return None
    for entry in installed_apps():
        if needle in entry.name.lower():
            return entry
    return None


def launch_argv(entry: AppEntry) -> list[str]:
    """Split a desktop Exec line and drop field codes such as %U."""
    try:
        parts = shlex.split(entry.exec)
    except ValueError:
        return []
    return [part for part in parts if not part.startswith("%")]


def launch(app, query: str) -> bool:
    """Launch an installed native app on the device framebuffer by name."""
    if app.sim:
        app.toast(f"simulator: would launch {query}")
        return True
    entry = find_app(query)
    if entry is None:
        app.toast(f"{query} app not installed")
        return False
    argv = launch_argv(entry)
    if not argv:
        app.toast("this app has no launch command")
        return False
    if app.launch_fullscreen(argv, entry.name, cwd=entry.path or None):
        return True
    app.toast("app did not start")
    return False


def categories() -> list[str]:
    return sorted({app.category for app in installed_apps()})
