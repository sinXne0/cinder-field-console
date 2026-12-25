"""Workspace profiles: quick persistence/posture presets."""

from __future__ import annotations

PROFILES = {
    "field": {
        "label": "Field",
        "description": "Balanced passive capture; monitor wardrive on, auto-upload off",
        "values": {
            "privacy_blur": False,
            "wardrive_monitor": True,
            "wardrive_auto_upload": False,
            "reduced_motion": False,
            "scope_enabled": True,
        },
    },
    "lab": {
        "label": "Lab",
        "description": "Authorized lab testing; broad scope, auto-upload off",
        "values": {
            "privacy_blur": False,
            "wardrive_monitor": True,
            "wardrive_auto_upload": False,
            "reduced_motion": False,
            "scope_enabled": True,
        },
    },
    "passive": {
        "label": "Passive",
        "description": "Receiving only; manage-only Wi-Fi, no auto-upload",
        "values": {
            "privacy_blur": False,
            "wardrive_monitor": False,
            "wardrive_auto_upload": False,
            "reduced_motion": True,
            "scope_enabled": True,
        },
    },
    "travel": {
        "label": "Travel",
        "description": "Privacy-focused, quiet UI and auto-upload when charging",
        "values": {
            "privacy_blur": True,
            "privacy_hostnames": True,
            "wardrive_monitor": True,
            "wardrive_auto_upload": True,
            "reduced_motion": True,
            "scope_enabled": True,
        },
    },
}
ORDER = ("field", "lab", "passive", "travel")


def apply(settings, name: str) -> tuple[str, str]:
    key = str(name or "").strip().lower()
    if key not in PROFILES:
        key = "field"
    profile = PROFILES[key]
    for field, value in profile["values"].items():
        if hasattr(settings, field):
            setattr(settings, field, value)
    settings.workspace_profile = key
    return key, profile["description"]


def label(name: str) -> str:
    return PROFILES.get(str(name or ""), PROFILES["field"])["label"]
