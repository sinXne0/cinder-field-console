# Wardrive Files

**Recon → Wardrive → Wardrive files** (also **Nightrider → `f`** or the
command palette → **Wardrive files**) is the local WiGLE CSV manager.

## What it shows

Each row displays:

- selection checkbox (`[ ]` / `[x]`)
- short recording date/time and size
- `W✓` / `W✗` / `W–` — WiGLE uploaded / failed / not uploaded
- `D✓` / `D✗` / `D–` — WDGWars uploaded / failed / not uploaded
- `Q` — the file has a pending retry-queue entry
- `REC` — currently recording; upload and delete are locked

The header subtitle summarises `N files · X uploaded · Y partial · Z queued ·
S selected`.

## Keys

| Key | Action |
|---|---|
| Space | Toggle selection of the highlighted file |
| `A` | Select all non-recording files, or clear the selection |
| `U` | Upload selected files (or the highlighted file if none selected) |
| `D` | Delete selected files (or the highlighted file) |
| `Enter` | Open file details / upload messages / per-file actions |
| `R` | Refresh |
| `?` | On-screen help |
| `Esc` | Back |

## Upload behavior

- Batch uploads are sequential in one confirmed Output job showing per-file
  progress (`[1/3] …`) and live curl percentages.
- Only configured services receive the file; missing keys are reported.
- Large CSVs are split into same-header parts under service limits
  (WDGWars ≤30 MiB, WiGLE ≤160 MiB) and progress is mapped across parts.
- Results persist in `wardrive/uploads.json` (mode 0600) with status,
  timestamp and message per service, so uploaded badges survive restarts.
- Failed/partial files are added to the persistent retry queue; `Q` appears
  until a retry succeeds.

## Delete behavior

Deleting asks for confirmation and removes:

1. the `wardrive-*.csv` file,
2. its entry in `wardrive/uploads.json`,
3. any retry-queue entry.

The active recording file is skipped with a message; stop Wardrive/Nightrider
first. Deletes cannot be undone.

## Details screen

Press `Enter` on a file to see size/mtime, WiGLE and WDGWars status/messages,
retry-queue state and attempts, and to upload this file, toggle its selection,
delete it, or open the full upload-details text view.
