"""Queued wardrive uploads waiting for network or a specific service."""

from __future__ import annotations

import time

from ..hardware import upload_queue
from ..ui.widgets import MenuItem
from .base import ListScreen


class UploadQueueScreen(ListScreen):
    title = "Upload queue"
    breadcrumb = "Field / Upload queue"
    empty_text = "No queued uploads."
    key_hints = (("enter", "Retry"), ("d", "Remove"), ("r", "Retry all"),
                 ("esc", "Back"))

    def on_enter(self) -> None:
        self.refresh()

    def refresh(self) -> None:
        rows = []
        for item in upload_queue.load(self.app.paths):
            wigle = "OK" if item.get("wigle_ok") else "pending"
            wdg = "OK" if item.get("wdg_ok") else "pending"
            try:
                added = float(item.get("added") or 0)
            except (TypeError, ValueError):
                added = 0.0
            age = int(max(0, time.time() - added))
            detail = f"WiGLE {wigle} · WDGWars {wdg} · {age // 60}m"
            status = "available" if item.get("wigle_ok") or item.get("wdg_ok") else "degraded"
            rows.append(MenuItem(str(item.get("file") or "?"), detail,
                                 status=status, icon="wifi", data=item))
        self.set_items(rows, keep=False)

    def on_activate(self, item: MenuItem) -> None:
        self._retry_one(item.data)

    def on_key(self, event) -> bool:
        if event.key == "d" and not event.ctrl:
            item = self.menu.selected
            if item is not None and item.data is not None:
                upload_queue.remove(self.app.paths, str(item.data.get("file")))
                self.app.toast("removed from queue")
                self.refresh()
            return True
        if event.key == "r" and not event.ctrl:
            self._retry_all()
            return True
        return super().on_key(event)

    def _retry_one(self, item: dict | None) -> None:
        if not item:
            return
        name = str(item.get("file") or "")
        if not upload_queue.online():
            self.app.toast("no internet · queue kept")
            return

        target_path = upload_queue.wardrive.find_file(self.app.paths, name)
        try:
            timeout = upload_queue.wardrive.upload_job_timeout(
                target_path.stat().st_size) if target_path is not None else 380
        except OSError:
            timeout = 380

        purpose = (
            f"Retry upload of {name} to WiGLE and WDGWars?\n\n"
            "This sends the recorded SSID/BSSID/GPS observations to those "
            "external services and uses the saved API keys.")
        self.app.require_active(
            "", purpose, lambda: self._start_retry_one(name, timeout),
            confirm_label="Retry")

    def _start_retry_one(self, name: str, timeout: float) -> None:
        def work(job):
            job.log("$ retry " + name)
            job.progress(0.0, "connecting...")
            target = upload_queue.load(self.app.paths)
            match = next((row for row in target
                          if row.get("file") == name), None)
            if match is None:
                return "missing", False, "not queued"
            state, ok, message = upload_queue.process_item(
                self.app.paths, match, job)
            remaining = [row for row in upload_queue.load(self.app.paths)
                         if row.get("file") != name]
            if state == "pending":
                remaining.append(match)
            upload_queue.save(self.app.paths, remaining)
            return state, ok, message

        def done(result):
            state, ok, message = result if isinstance(result, tuple) else ("", False, "")
            self.app.toast(message[:64])
            self.refresh()

        self.start("Retry upload", work, on_done=done, timeout=timeout)

    def _retry_all(self) -> None:
        if not upload_queue.load(self.app.paths):
            self.app.toast("queue is empty")
            return
        if not upload_queue.online():
            self.app.toast("no internet · queue kept")
            return
        self.app.require_active(
            "", "Retry every queued wardrive upload? This sends the recorded "
                "observations to WiGLE and WDGWars using the saved API keys.",
            self._start_retry_all, confirm_label="Retry all")

    def _start_retry_all(self) -> None:
        timeout = 380.0
        for row in upload_queue.load(self.app.paths):
            target_path = upload_queue.wardrive.find_file(
                self.app.paths, str(row.get("file") or ""))
            if target_path is not None:
                try:
                    timeout += upload_queue.wardrive.upload_job_timeout(
                        target_path.stat().st_size)
                except OSError:
                    pass

        def work(job):
            job.log("$ retry upload queue")
            results = upload_queue.process_pending(
                self.app.paths, job=job, log=self.app.log, log_results=True)
            return results

        def done(results):
            rows = results if isinstance(results, list) else []
            done_count = sum(1 for row in rows if row.get("state") == "done")
            self.app.toast(f"retried {len(rows)} · {done_count} done")
            self.refresh()

        self.start("Retry queue", work, on_done=done, timeout=timeout)
