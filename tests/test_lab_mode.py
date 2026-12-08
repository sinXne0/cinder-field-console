"""The virtual-device lab guard blocks active actions."""

from __future__ import annotations

from cinder.app import App
from cinder.screens.dialogs import DialogScreen


def test_lab_mode_blocks_active_actions(tmp_path):
    app = App(sim=True, data_dir=tmp_path)
    try:
        app.lab_mode = True
        called = []
        assert app.require_active("", "test action",
                                  lambda: called.append(True)) is False
        assert called == []
        assert isinstance(app.screen, DialogScreen)
    finally:
        app.shutdown()
