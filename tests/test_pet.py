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


def test_quick_feed_uses_favourite(tmp_path):
    service = _service(tmp_path)
    service.pet.food_inventory = {"heat_berries": 2}
    result = service.feed_favourite()
    assert result["animation"] == "feeding"
    assert service.pet.food_inventory["heat_berries"] == 1
    service.pet.food_inventory.clear()
    empty = service.feed_favourite()
    assert empty.get("ignored") is True


class _FakeLog:
    def __init__(self):
        self.listener = None


class _FakePwn:
    running = True

    def __init__(self):
        self.files = []

    def handshake_files(self):
        return list(self.files)


class _FakeAP:
    def __init__(self, bssid):
        self.bssid = bssid


class _FakeScanner:
    running = True

    def __init__(self):
        self.aps = []

    def snapshot(self):
        return {"aps": list(self.aps)}


def test_pet_reactions_to_pwnagotchi_and_new_aps(tmp_path):
    pwn = _FakePwn()
    scanner = _FakeScanner()
    app = SimpleNamespace(pwnagotchi=pwn, recon_scanner=scanner)
    service = PetService(SimpleNamespace(app=ROOT, data=tmp_path), app)
    try:
        scanner.aps = [_FakeAP("11:22:33:44:55:66")]
        service._watch_step()  # initialise existing state
        pwn.files = [Path("new-handshake.pcapng")]
        scanner.aps = [_FakeAP("11:22:33:44:55:66"),
                       _FakeAP("aa:bb:cc:dd:ee:ff")]
        service._watch_step()
        categories = [entry["category"] for entry in service.pet.journal]
        assert "discovery" in categories
        assert "new_alert" in categories
    finally:
        service.close()


def test_upload_events_map_to_task_reactions(tmp_path):
    app = SimpleNamespace(log=_FakeLog())
    service = PetService(SimpleNamespace(app=ROOT, data=tmp_path), app)
    try:
        service.log_event("nightrider", "upload", {"ok": True})
        assert service.pet.journal[-1]["category"] == "task_complete"
        service.log_event("wardrive", "upload", {"ok": False})
        assert service.pet.journal[-1]["category"] == "task_failed"
    finally:
        service.close()


def test_need_decay_is_gentle():
    pet = Pet()
    pet.hunger = 100
    pet.energy = 100
    pet.tick(60)
    assert 99.4 <= pet.hunger <= 99.7
    assert 99.4 <= pet.energy <= 99.7


def test_nap_refills_energy_in_minutes():
    pet = Pet()
    pet.energy = 0
    pet._napping = True
    pet.tick(60)
    assert 20.5 <= pet.energy <= 21.5


def test_training_starts_with_a_little_energy():
    pet = Pet()
    pet.hunger = 60
    pet.energy = 11
    result = pet.interact("train")
    assert result.get("training_started") is True


def test_training_rounds_drop_food():
    pet = Pet()
    pet.hunger = 100
    pet.energy = 100
    result = None
    for round_no in (1, 2):
        pet.interact("train")
        for _ in range(pet.hits_required):
            result = pet.interact("train_hit")
    assert pet.training_wins == 2
    assert pet.food_inventory["charcoal_kibble"] >= 2
    assert pet.food_inventory["heat_berries"] >= 1
    assert "kibble" in result["message"]


def test_offline_floor_prevents_zeroed_pet():
    pet = Pet()
    pet.hunger = 21
    pet.energy = 16
    pet.bond = 21
    state = pet.save_state(now=1000)
    pet.restore_state(state, now=1000 + 100000)
    assert pet.hunger == 20.0
    assert pet.energy == 15.0
    assert pet.bond == 20.0


def test_empty_save_gets_one_care_package():
    pet = Pet()
    pet.food_inventory = {}
    pet.settings.pop("balance_rev", None)
    state = pet.save_state(now=1000)
    pet.restore_state(state, now=1000)
    assert pet.food_inventory["charcoal_kibble"] == 2
    assert pet.food_inventory["heat_berries"] == 1
    assert pet.food_inventory["water_flask"] == 1
    pet.food_inventory = {}
    saved = pet.save_state(now=1000)
    pet.restore_state(saved, now=1000)
    assert pet.food_inventory == {}


def test_food_reports_energy_restore():
    pet = Pet()
    pet.food_inventory["water_flask"] = 1
    pet.energy = 20
    result = pet.interact("feed", "water_flask")
    assert "energy" in result["message"]


def test_offline_rate_migrates_to_gentler_cap():
    pet = Pet()
    pet.hunger = 100
    pet.energy = 100
    pet.bond = 100
    state = pet.save_state(now=1000)
    state["settings"]["offline_rate_multiplier"] = 0.2
    pet.restore_state(state, now=1000 + 28800)
    assert pet.settings["offline_rate_multiplier"] == 0.08
    assert pet.hunger > 80
    assert pet.energy > 80
