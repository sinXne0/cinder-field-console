# Cinder themes

Cinder uses the same theme-folder model as the Hak5 WiFi Pineapple Pager,
adapted to Cinder's 320×170 Python/Pillow UI.

A theme is a folder:

```text
my-theme/
├── theme.json
├── components/
│   ├── dashboards/dashboard.json
│   ├── status_bars/status_bar.json
│   └── templates/*.json
└── assets/*.png
```

- Built-in themes: `<app>/assets/themes/<name>/`
- User themes: `/var/lib/cinder/themes/<name>/`
- The folder name is the theme id; `theme_name` is the display name.
- Select a theme in **Settings → Theme**.
- **Settings → Dashboard background** selects the static ember-fox art or the
  theme's own background. The static image is the default and draws behind the
  carousel without per-frame animation.
- Changes apply immediately; the previous palette/layout is replaced.

Cinder ships two built-in themes:

- `cinder-default` — the charcoal/teal Cinder look.
- `pager-amber` — a warm Pager-style palette.

## What is data-driven

Cinder adapts the Pager structure where it makes sense:

| Pager concept | Cinder adaptation |
|---|---|
| `theme.json` manifest | Same: metadata, palette, component registration, templates |
| `components/*.json` | Same: dashboard background and status bar |
| layers | Same: `text`, `image`, `variable`; Cinder adds `rect` and `line` |
| templates | Same: named string/toggle/radio/signal templates |
| palette | Same: named `{r,g,b}` colours used by text and recolour |
| status bar | Same: fixed items and state-specific layer lists |
| menu items / pages | Cinder's carousel remains code-driven but reads its geometry and header style from the dashboard component |
| 480×222 canvas | Cinder uses its native 320×170 canvas |

The rest of Cinder's screens keep their existing code layout and pick up the
theme's palette automatically. This gives a consistent look without replacing
every screen with a JSON component.

Component `pages`/`menu_items` are accepted in the folder format but are not
yet rendered by Cinder's native list screens. The current adapter uses
`background`, `status_bar_items`, `home` and templates; future components can
add menu rendering without changing the manifest model.

## `theme.json`

```json
{
  "theme_name": "Cinder Default",
  "author": "Cinder",
  "theme_version": "1.0.0",
  "theme_framework_version": "0.1",
  "status_bars": {
    "default": "components/status_bars/status_bar.json"
  },
  "generic_menus": {
    "dashboard_path": "components/dashboards/dashboard.json"
  },
  "string_templates": {
    "status_clock": "components/templates/status_clock.json"
  },
  "color_palette": {
    "bg": {"r": 13, "g": 15, "b": 18},
    "accent": {"r": 54, "g": 201, "b": 178}
  }
}
```

### Metadata

- `theme_name` — display name; the folder name is the id.
- `author` — shown in the theme picker.
- `theme_version` — your theme version.
- `theme_framework_version` — the Cinder theme schema version. Use `0.1` for
  this release.

### Palette

`color_palette` maps names to `{r, g, b}`. Cinder applies these known names to
the global UI palette:

```text
black  bg  panel  panel_hi  line  line_soft
text  text_dim  text_faint
accent  accent_dim  acid  amber  red  blue
```

Missing names keep Cinder's defaults. The legacy **Settings → Accent colour**
override only applies to the built-in `cinder-default` theme; custom themes
control their accent through the palette. Use palette names in layers:

```json
{"text": "CINDER", "text_color_palette": "accent"}
{"image_path": "assets/logo.png", "recolor_palette": "accent"}
```

Use `text_color_palette` for portable themes. Cinder also accepts
`text_color` as a palette name or RGB tuple for compatibility, but themes
should prefer the palette form.

### Registration

- `status_bars` — maps `default` to a status bar component.
- `generic_menus.dashboard_path` — the home dashboard component.
- `string_templates`, `toggle_templates`, `radio_templates`,
  `signal_templates` — named templates used by `use_template`.

Only files named in `theme.json` are loaded. Missing components fall back
gracefully: the home background/status bar falls back to Cinder's code-drawn
chrome, and the rest of the UI still gets the palette.

## Dashboard component

`components/dashboards/dashboard.json` holds:

```json
{
  "screen_name": "dashboard",
  "status_bar": "default",
  "background": {
    "layers": [
      {"rect": [0, 0, 320, 170], "fill_palette": "bg"},
      {"line": [7, 35, 313, 35], "fill_palette": "line_soft"}
    ]
  },
  "home": {
    "header": {
      "category": {"x": 7, "y": 23, "size": "small", "bold": true, "anchor": "la"},
      "index": {"y": 23, "size": "small", "color": "text_faint", "gap": 6},
      "scope": {"x": 313, "y": 23, "size": "small", "anchor": "ra",
                "color_on": "acid", "color_off": "amber"},
      "rule": {"visible": false}
    },
    "carousel": {
      "center_width": 164,
      "center_height": 86,
      "side_width": 58,
      "side_height": 64,
      "center_x": 160,
      "center_y": 82,
      "spacing": 123,
      "indicator_y": 130,
      "indicator_gap": 2,
      "indicator_height": 4,
      "name_size": 16,
      "sub_size": 10,
      "status_size": 9,
      "side_name_size": 9,
      "side_status_size": 8
    }
  }
}
```

The `home` block is a Cinder extension. It controls the dynamic carousel
without placing every module in JSON. The module list and behaviour remain
code-driven; the theme controls geometry, typography and the header/background.

`home.category_colours` can override the category palette map:

```json
"category_colours": {
  "field": "accent",
  "network": "blue",
  "tools": "amber",
  "system": "acid"
}
```

## Layers

Every layer is one of:

### Text

```json
{"text": "CINDER", "x": 7, "y": 10, "text_size": 12,
 "text_color_palette": "accent", "bold": true, "anchor": "lm"}
```

Supported: `x`, `y`, `text_size` (`small`/`medium`/`large` or a number),
`text_color_palette`, `bold`, `mono`, `anchor`, `max_chars`, `wrap_text`,
`max_lines`, `center_text_within`, `visible`.

### Image

```json
{"image_path": "assets/logo.png", "x": 10, "y": 10,
 "recolor_palette": "accent"}
```

Paths are relative to the theme root. Images are PNGs. `recolor_palette`
tints the image through its alpha channel; `recolor_rgb` is also accepted.

### Variable

```json
{"variable_name": "$_CLOCK", "use_template": "status_clock"}
```

Variables are resolved from the live context:

```text
BRAND  BREADCRUMB  CLOCK  BATTERY  RF  TX  SYM
```

A template can be named with `use_template`, supplied inline with
`string_template`, or be stateful with `toggle_template`, `radio_template` or
`signal_template`.

### Rect / line

Cinder adds two simple layer types for chrome:

```json
{"rect": [0, 0, 320, 19], "fill_palette": "black"}
{"line": [0, 19, 320, 19], "fill_palette": "line"}
```

`rect` also accepts `x`, `y`, `width`, `height`, `fill_palette`,
`outline_palette` and `outline_width`.

All coordinates are pixels on the 320×170 screen. A layer inside a status bar
item is offset by that item's `x`/`y`.

## Status bar

```json
{
  "background": {
    "layers": [
      {"rect": [0, 0, 320, 19], "fill_palette": "black"},
      {"line": [0, 19, 320, 19], "fill_palette": "line"}
    ]
  },
  "status_bar_items": {
    "clock": {
      "x": 195, "y": 10,
      "layers": {
        "default": [
          {"variable_name": "$_CLOCK", "use_template": "status_clock"}
        ]
      }
    },
    "battery": {
      "x": 313, "y": 10,
      "layers": {
        "ok": [{"variable_name": "$_BATTERY",
                "use_template": "status_battery_ok"}],
        "low": [{"variable_name": "$_BATTERY",
                 "use_template": "status_battery_low"}],
        "critical": [{"variable_name": "$_BATTERY",
                      "use_template": "status_battery_critical"}]
      }
    }
  }
}
```

Status bar items use fixed `x`/`y` positions, like the Pager. Cinder selects
the state-specific layer list:

| Item | States |
|---|---|
| `battery` | `ok`, `low`, `critical` |
| `rf` | `on`, `off` |
| `tx` | `active`, `idle` |
| `sym` | `on`, `off` |
| others | `default` |

The default theme also defines `brand`, `breadcrumb`, `clock`, `battery`, `rf`,
`tx` and `sym`. If the status bar component is missing or broken, Cinder falls
back to its code-drawn top bar.

## Templates

```json
{
  "text_size": "small",
  "text_color_palette": "text_dim",
  "anchor": "rm"
}
```

Templates are merged in this order: named template, inline `string_template`,
then the layer's own style properties. Toggle/radio templates switch between
`enabled` and `disabled` layer lists. Signal templates switch between threshold
layer lists.

## Adding a theme

1. Create `/var/lib/cinder/themes/my-theme/`.
2. Add `theme.json`, `components/` and optional `assets/`.
3. Open **Settings → Theme**, select **My Theme**.
4. Press `r` in the picker to rescan after editing files.
5. If the theme has a problem, Cinder falls back to the palette or code-drawn
   chrome; check `/var/log/cinder` for `theme` events.

The built-in themes are useful starting points. Copy one and edit it:

```sh
cp -a /opt/cinder/assets/themes/cinder-default /var/lib/cinder/themes/my-theme
```

## Relationship to the Pager

The manifest, palette, component registration, layer model, templates and
status-bar state model are intentionally close to the Hak5 Pager theme format.
Cinder differs in three ways:

- 320×170 instead of 480×222.
- The dynamic home carousel remains code-driven; JSON supplies its geometry
  and style.
- Cinder adds `rect`/`line` layers and numeric text sizes for its existing
  chrome.

Pager themes cannot be copied in unchanged because their component names,
canvas size and carousel are specific to the Pager. The folder/manifest/layer
structure is the same.
