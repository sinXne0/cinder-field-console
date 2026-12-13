# Cinder - Companion Game Asset Pack

An integration-ready companion kit for Cinder: mood loops, care actions, timed drone training, three personalities, no-deadline goals, a private local milestone journal, rare idle moments, 16 foods, pet cosmetics, four animated drone looks, XP and level-ups, optional sounds, small-screen exports, save code, and a local browser demo.

## Try the demo

Extract the ZIP and open `preview/pet_lab.html`. The demo autosaves in browser storage and supports schema v2 JSON export and import. It includes food inventory, needs, timed strike and dodge drills, accuracy, personality effects, ember glow, three key layouts, no-deadline goals with rewards, a ten-entry local journal, rare tail/sneeze/play moments, XP, unlocks, drone skins, event reactions, optional sound, reduced motion, high contrast, and in-app reminders. Offline needs are capped at eight hours and advance at one-fifth rate. No network requests are made.

Keyboard presets: F/T/Z, A/S/D, or J/K/L for feed/train/nap. Space strikes in a live cue; X or Down dodges (D in the F/T/Z and J/K/L layouts). `preview/index.html` has the original mood-only preview and a link to Pet Lab.

## What's included

- `assets/source_atlases/` - original transparent 4x4 source atlases.
- `assets/frames/` and `assets/strips/` - eight moods, 32 individual 320x320 RGBA frames, and eight horizontal strips.
- `assets/animations/` - feeding, training, target practice, level-up, miss, exhausted, victory, recovery, task-complete, alert, task-failed, and discovery loops. One-shot versus looping behavior and frame durations are in the manifest.
- `assets/training/` - target drone idle, hit, spar, and reboot animations, plus four animated colorways: ember, verdant, frost, and nova.
- `assets/cosmetics/` - four pet idle looks: scarf, goggles, crown, and headset.
- `assets/ui/icons/` - 16 separate 128x128 action, menu, status, and training icons.
- `assets/ui/food/` - 16 separate 128x128 food/item images.
- `assets/audio/` - five optional short PCM WAV effects. Sound is off by default.
- `assets/optimized/64/` - 64x64 transparent animation frames for small-screen rendering.
- `assets/optimized/32/ui/` - 32x32 transparent action icons and food images.
- `runtime/pwnagachi_pet.py` - Python reference for needs, inventory, training, level rewards, JSON save/load, and capped offline progress.
- `runtime/cinder_event_hooks.py` - local event adapter example; it performs no network calls.
- `runtime/*.json` - animation, food, progression, unlock, settings, small-screen, and event maps.
- `preview/pet_lab.html` and `preview/pet_lab.js` - interactive local demo and mock Cinder event buttons.
- `runtime/companion_features.json` - personality tuning, keyboard presets, goal rewards, glow choices, and journal privacy limits.
- The browser lab includes timed strike/dodge drills, training accuracy, Curious/Bold/Mellow behavior, non-expiring goals, a ten-entry local journal, and rare tail-chase, ember-sneeze, and spark-play moments.

## Pet loop and progression

Hunger, energy, bond, and curiosity change over time. Feeding consumes an item; napping restores energy; petting builds bond. Training has a telegraph, a level-sensitive strike window, and a dodge action. A clean hit earns 18 XP (Bold personality adds 2), plus a 12 XP round bonus. Misses spend a little energy but never remove XP. Curious Cinder loses curiosity more slowly and finds rare idle moments more often; Bold Cinder gets an easier cue and a small XP boost; Mellow Cinder needs decay more slowly. A tired pet gets an exhausted animation and can rest.

The XP threshold starts at 75 and rises by 25 per level, up to level 50. Training starts with three hits per round and gets harder every eight levels, up to six hits. Each level grants five ember bits and small energy/bond restoration. Milestones unlock food, the scarf/goggles/crown/headset looks, the verdant/frost/nova drones, and medals. See `runtime/unlocks.json` for the schedule.

The browser demo stores progress locally, tracks three non-expiring goals, records only generic local milestones (never task content), and imports or exports a schema v2 JSON save. Firmware can use `Pet.save_to_file(path)` and `Pet.load_from_file(path)` for atomic JSON save/restore. Offline simulation is limited to eight hours at 20% rate. It has no death state or permanent loss.

## Event reactions and settings

The local event map handles task complete, new alert, task failed, and discovery. Cinder can call `route_event(pet, event_name)` after its own local UI event dispatcher fires. Users can disable reactions, sounds, reminders, or animation; high-contrast mode is available too. Reminders stay inside the UI.

## Small-screen rendering

The target display is 320x170. Render a pet sprite around 64-96 px square and use the 32 px icons in action menus. PNG alpha is preserved. The `small_screen_assets.json` map identifies the compact files. Convert to RGB565 in the firmware build using the target renderer's actual byte order rather than assuming it here.

## Integration status

This is a complete standalone asset pack and behavior reference; it has not been merged into Cinder firmware. The Python event adapter and manifest provide the names and state transitions to connect to Cinder's current input, rendering, save, and event APIs.

Original companion art created for this pack. No third-party character art or existing Cinder theme assets are included.




