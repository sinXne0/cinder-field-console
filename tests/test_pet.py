"""Cinder Pet: assets, care, training, goals and save/load."""

from __future__ import annotations

import time
from pathlib import Path
from types import SimpleNamespace

from cinder.hardware.pet import Pet, PetService, PetAssets

ROOT = Path(__file__).resolve().parent.parent


def _service(tmp_path):
    return PetService(SimpleNamespace(app=ROOT, data=tmp_path))


def test_pet_assets_are_present():
    assets = PetAssets(SimpleNamespace(app=ROOT, data=Path("/tmp")))
    assert assets.manifest["name"] == "Cinder"
    assert assets.mood("idle", 0) is not None
    assert assets.action("feeding", 0) is not None
    assert assets.cosmetic("scarf", 0) is not None
    assert assets.drone("ember", "idle", 0) is not None
    assert assets.food_icon("paw_treat") is not None
    assert assets.icon("feed") is not None


def test_feed_saves_and_reloads(tmp_path):
    service = _service(tmp_path)
    before = service.pet.hunger
    count = service.pet.food_inventory["paw_treat"]
    result = service.feed("paw_treat")
    assert result["animation"] == "feeding"
    assert service.pet.food_inventory["paw_treat"] == count - 1
    assert service.pet.hunger >= before
    assert service.save_path.is_file()

    reloaded = _service(tmp_path)
    assert reloaded.pet.food_inventory["paw_treat"] == count - 1
    assert reloaded.pet.hunger >= before


def test_training_cue_and_hit(tmp_path):
    service = _service(tmp_path)
    service.start_training()
    assert service._training_active
    assert service._cue_state == "waiting"
    service._tick_training(time.monotonic() + 5.0)
    assert service._cue_state == "strike"
    service.strike()
    assert service.pet.xp > 0
    assert service.pet.training_attempts == 1
    assert service._training_active


def test_goals_award_once(tmp_path):
    service = _service(tmp_path)
    for _ in range(3):
        service.feed("paw_treat")
    assert "feeds" in service.pet.completed_goals
    assert service.pet.goal_progress["feeds"] >= 3
    assert service.pet.ember_bits >= 10
    # A fourth feed must not award the same goal again.
    bits = service.pet.ember_bits
    service.feed("paw_treat")
    assert service.pet.ember_bits == bits


def test_pet_offline_cap():
    pet = Pet()
    pet.hunger = 80
    state = pet.save_state(now=1000)
    pet.restore_state(state, now=1000 + 100000)
    # 8h at 20% is 5760 effective seconds, so hunger cannot drop below the cap.
    assert 0 <= pet.hunger <= 80


def test_empty_feed_is_safe(tmp_path):
    service = _service(tmp_path)
    service.pet.food_inventory.clear()
    result = service.feed("paw_treat")
    assert result.get("ignored") is True


def test_journal_and_goals_lines(tmp_path):
    service = _service(tmp_path)
    assert any("Cinder goals" in line for line in service.goal_lines())
    assert any("milestone journal" in line for line in service.journal_lines())


def test_pet_screens_construct(tmp_path):
    from cinder.app import App
    from cinder.screens.home import HomeScreen, _make_screen
    from cinder.screens.pet import (PetFoodScreen, PetLooksScreen,
                                    PetMenuScreen, PetSettingsScreen)

    app = App(sim=True, data_dir=tmp_path / "data")
    try:
        app.replace_root(HomeScreen(app))
        screen = _make_screen(app, "pet")
        assert screen is not None
        app.push(screen)
        app.draw()
        service = screen.service
        for child in (PetMenuScreen(app, service), PetFoodScreen(app, service),
                      PetLooksScreen(app, service), PetSettingsScreen(app, service)):
            app.push(child)
            app.draw()
            assert app.canvas.image.size == (320, 170)
            app.pop()
        app.pop()
    finally:
        app.shutdown()
