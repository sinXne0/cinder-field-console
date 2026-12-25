"""Licenses and SBOM summary screen."""

from __future__ import annotations

from ..version import BUILD_DATE, CODENAME, __version__
from .base import TextScreen

COMPONENTS = [
    ("Cinder application", "MIT", "sinXne0 / Cinder project"),
    ("PAGERCTL (lib/pagerctl.py, libpagerctl.so)", "MIT",
     "brAinphreAk / pineapple-pager-projects"),
    ("Bumble Bluetooth stack (assets/vendor)", "Apache-2.0",
     "Google / Bumble contributors"),
    ("Pillow imaging", "HPND", "Python Imaging Library contributors"),
    ("Pwnagotchi runtime (vendor/pwnagotchi-src)", "GPL-3.0",
     "evilsocket and contributors (separate component)"),
    ("Kali Linux / Debian packages", "Various free licenses",
     "external system packages"),
    ("WiFi Pineapple Pager themes/assets", "MIT/author terms",
     "sinXne0 / original authors"),
]


def lines() -> list[str]:
    out = [
        "# Licenses / SBOM",
        f"product    CINDER {__version__} ({CODENAME})",
        f"build      {BUILD_DATE}",
        "",
        "# components",
    ]
    for name, licence, author in COMPONENTS:
        out += [name, f"  license  {licence}", f"  author   {author}", ""]
    out += [
        "# notes",
        "Cinder itself is MIT licensed. Vendored or upstream",
        "components keep their own licenses and notices:",
        "  LICENSE, lib/NOTICE.txt, deps/README.md,",
        "  assets/themes/, vendor/, secrets excluded.",
        "",
        "Installed external tools are audited under System ->",
        "Toolchain health; the diagnostics bundle records their versions.",
    ]
    return out


def screen(app):
    return TextScreen(app, "Licenses / SBOM", lines(), "System / Licenses")
