"""Pet-screen wardriving controls.

The Pet screen drives the same Nightrider engine as the full Field screen so a
recording made from Cinder's companion uses the same Wi-Fi/BLE scan, GPS source
selection, WiGLE CSV format and WiGLE + WDGWars upload path.

Everything here is explicit: starting a drive requires the normal Cinder
confirmation, uploads require a second confirmation, and no API key is ever
rendered on screen or written to a log.
"""

from __future__ import annotations

import time

from . import nightrider, upload_queue, wardrive

GPS_ORDER = ("auto", "phone", "cap", "dongle")


class PetWardrive:
    """Small controller shared by the Pet screen and its tests."""

    def __init__(self, paths, settings, app=None):
        self.paths = paths
        self.settings = settings
        self.app = app
        self._status_at = 0.0
        self._status_cache: dict | None = None
        self._creds_at = 0.0
        self._creds_cache = {"wigle": False, "wdgwars": False}
        self._files_at = 0.0
        self._files_cache: tuple | None = None

    # -- current session -------------------------------------------------
    @property
    def session(self):
        if self.app is None:
            return None
        return getattr(self.app, "nightrider_session", None)

    def gps_source(self) -> str:
        return wardrive.GpsReader.normalize_source(
            getattr(self.settings, "gps_source", "auto"))

    # -- cached, read-only status ---------------------------------------
    def credentials(self, max_age: float = 8.0) -> dict:
        now = time.monotonic()
        if self._creds_at and now - self._creds_at < max_age:
            return dict(self._creds_cache)
        creds = wardrive.load_credentials(self.paths)
        name = str(creds.get("name") or "").strip()
        token = str(creds.get("token") or "").strip()
        key = wardrive.load_wdgwars_key(self.paths)
        self._creds_cache = {
            "wigle": bool(name and token),
            "wdgwars": bool(key),
            "wigle_name": name,
            "wdgwars_valid": bool(
                len(key) == 64 and all(ch in "0123456789abcdefABCDEF"
                                       for ch in key)),
        }
        self._creds_at = now
        return dict(self._creds_cache)

    def _latest(self, max_age: float = 1.0):
        now = time.monotonic()
        if self._files_cache is not None and now - self._files_at < max_age:
            return self._files_cache
        path = wardrive.latest_file(self.paths)
        if path is None:
            result = (None, 0)
        else:
            try:
                result = (path, path.stat().st_size)
            except OSError:
                result = (None, 0)
        self._files_cache = result
        self._files_at = now
        return result

    def status(self, max_age: float = 0.45) -> dict:
        now = time.monotonic()
        if self._status_cache is not None and now - self._status_at < max_age:
            return dict(self._status_cache)
        session = self.session
        live = {}
        if session is not None:
            try:
                live = session.status()
            except Exception as exc:  # a stopped/failed session must not kill UI
                live = {"error": str(exc)}
        running = bool(session is not None and session.running)
        latest, latest_size = self._latest()
        creds = self.credentials()
        gps_text = str(live.get("gps") or "")
        gps_fresh = bool(live.get("gps_fresh"))
        if not running and session is None:
            gps_fresh = False
        active = str(live.get("file") or "") if running else ""
        data = {
            "running": running,
            "rows": int(live.get("rows") or 0),
            "wifi": int(live.get("wifi") or 0),
            "ble": int(live.get("ble") or 0),
            "open": int(live.get("open") or 0),
            "elapsed": float(live.get("elapsed") or 0.0),
            "file": active,
            "error": str(live.get("error") or ""),
            "gps_source": self.gps_source(),
            "gps_text": gps_text,
            "gps_fix": gps_fresh,
            "latest": latest,
            "latest_name": latest.name if latest is not None else "",
            "latest_size": latest_size,
            "wigle": bool(creds.get("wigle")),
            "wdgwars": bool(creds.get("wdgwars")),
            "keys_ok": bool(creds.get("wigle") and creds.get("wdgwars")),
            "uploadable": bool(
                latest is not None and not (running and latest.name == active)),
        }
        self._status_cache = data
        self._status_at = now
        return dict(data)

    # -- actions ---------------------------------------------------------
    def start(self) -> tuple[bool, str]:
        session = self.session
        if session is not None and session.running:
            return False, "wardriving is already running"
        source = self.gps_source()
        if source in ("auto", "dongle", "cap"):
            ok, message = wardrive.ensure_gpsd(restart=True, source=source)
            if not ok and source != "auto":
                return False, message
            if not ok and source == "auto":
                # Auto can still use phone GPS when no receiver is attached.
                message = "phone GPS only"
        else:
            message = "phone GPS"
        session = nightrider.NightriderSession(
            self.paths, gps_source=source,
            wait_for_fix=getattr(self.settings, "wardrive_wait_fix", True),
            wifi_mode=("auto" if getattr(self.settings,
                                         "wardrive_monitor", True)
                       else "managed"))
        if not session.start():
            error = session.error or "the wardrive engine did not start"
            return False, f"wardrive failed: {error}"
        if self.app is not None:
            self.app.nightrider_session = session
        self._status_cache = None
        self._files_cache = None
        return True, f"wardriving · GPS {source} · {message}"

    def stop(self) -> tuple[bool, str]:
        session = self.session
        if session is None or not session.running:
            return False, "wardriving is not running"
        session.stop()
        self._status_cache = None
        self._files_cache = None
        return True, "wardriving stopped"

    def upload(self, job=None) -> tuple[bool, str]:
        target = wardrive.latest_file(self.paths)
        if target is None:
            return False, "no wardrive CSV to upload"
        session = self.session
        if session is not None and session.running:
            active = str(session.status().get("file") or "")
            if target.name == active:
                return False, "stop wardriving before uploading the active CSV"
        ok, message = wardrive.upload_both(self.paths, target, job)
        if not ok and wardrive.has_observations(target):
            upload_queue.enqueue(self.paths, target.name)
            message += "\nQueued for retry when online."
        if self.app is not None and getattr(self.app, "log", None) is not None:
            self.app.log.event(
                "pet", "upload", file=target.name, ok=ok,
                detail=str(message)[:160])
        self._status_cache = None
        self._creds_cache = {}
        self._creds_at = 0.0
        return ok, message

    def cycle_gps(self) -> tuple[bool, str]:
        """Cycle Auto → Phone → Cap → Dongle, skipping absent receivers."""
        current = self.gps_source()
        try:
            start = GPS_ORDER.index(current)
        except ValueError:
            start = 0
        skipped: list[str] = []
        value = "auto"
        for step in range(1, len(GPS_ORDER) + 1):
            candidate = GPS_ORDER[(start + step) % len(GPS_ORDER)]
            if candidate == "cap" and not wardrive.cap_gps_present():
                skipped.append("cap")
                continue
            if candidate == "dongle" and not wardrive.serial_gps_devices():
                skipped.append("dongle")
                continue
            value = candidate
            break
        suffix = ""
        if value in ("auto", "dongle", "cap"):
            ok, message = wardrive.ensure_gpsd(restart=True, source=value)
            if not ok and value != "auto":
                return False, message
            suffix = " · gpsd ready" if ok else " · phone only"
        if skipped:
            suffix += " · skipped " + "/".join(skipped)
        self.settings.gps_source = value
        try:
            from ..config import save_settings
            save_settings(self.paths, self.settings)
        except OSError as exc:
            return False, str(exc)
        session = self.session
        if session is not None:
            session.set_gps_source(value)
        self._status_cache = None
        return True, f"GPS source: {value}{suffix}"

    # -- UI helpers ------------------------------------------------------
    @staticmethod
    def gps_short(source: str) -> str:
        return {"auto": "AUTO", "phone": "PHONE", "cap": "CAP",
                "dongle": "USB"}.get(source, "AUTO")

    def summary(self) -> str:
        data = self.status(max_age=0.45)
        if data["running"]:
            fix = "FIX" if data["gps_fix"] else "NO FIX"
            return (f"REC {data['rows']} rows · GPS {fix} · "
                    f"{data['wifi']} Wi-Fi / {data['ble']} BLE")
        latest = data["latest_name"]
        state = f"{latest} · {data['latest_size']} B" if latest else "no CSV yet"
        keys = "keys OK" if data["keys_ok"] else "keys missing"
        return f"READY · {state} · {keys}"
