"""Command line entry point for CINDER."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .app import App
from .version import __version__


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="cinder",
        description="CINDER field console for the M5Stack CardputerZero.",
    )
    parser.add_argument("--sim", action="store_true",
                        help="simulator mode: do not open /dev/fb0 or evdev")
    parser.add_argument("--stdin", action="store_true",
                        help="with --sim, read key commands from stdin")
    parser.add_argument("--snapshot", type=Path, default=None,
                        help="with --sim, write the latest frame to this PNG")
    parser.add_argument("--data-dir", type=Path, default=None,
                        help="override the runtime data directory")
    parser.add_argument("--webui", action="store_true",
                        help="start the virtual Cardputer web UI")
    parser.add_argument("--webui-port", type=int, default=None,
                        help="web UI TCP port (default: settings, 8081)")
    parser.add_argument("--webui-host", default="0.0.0.0",
                        help="web UI bind address (default: 0.0.0.0)")
    parser.add_argument("--version", action="version", version=f"CINDER {__version__}")
    return parser


def _report_crash(app, exc: BaseException) -> Path | None:
    """Write a redacted local crash report; never raise from the handler."""
    try:
        from .crash import write_crash_report
        return write_crash_report(app.paths, exc, app=app)
    except Exception as report_exc:  # noqa: BLE001 - last-resort handler
        print(f"cinder: could not write crash report: {report_exc}",
              file=sys.stderr)
        return None


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        app = App(sim=args.sim, stdin=args.stdin, snapshot=args.snapshot,
                  data_dir=args.data_dir)
    except Exception as exc:  # a bad framebuffer must fail with a clear message
        print(f"cinder: cannot start: {exc}", file=sys.stderr)
        return 1
    # Reaching App construction means the new install is healthy enough to
    # run.  Clear the marker the update screen left behind.
    try:
        from .hardware import update
        update.confirm_health(app.paths)
    except Exception:
        pass
    if args.webui:
        try:
            ui = app.start_webui(port=args.webui_port or app.settings.webui_port,
                                 host=args.webui_host)
        except OSError as exc:
            print(f"cinder: virtual web UI failed: {exc}", file=sys.stderr)
        else:
            for url in ui.urls:
                print(f"CINDER virtual web UI: {url}", flush=True)
    try:
        return app.run()
    except KeyboardInterrupt:
        return 0
    except Exception as exc:  # noqa: BLE001 - top-level crash boundary
        report = _report_crash(app, exc)
        print(f"cinder: crashed: {type(exc).__name__}: {exc}", file=sys.stderr)
        if report is not None:
            print(f"cinder: crash report saved to {report}", file=sys.stderr)
            print("cinder: next start shows a recovery notice; "
                  "use System -> Cinder Doctor -> Diagnostics for support.",
                  file=sys.stderr)
        try:
            app.shutdown()
        except Exception:
            pass
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
