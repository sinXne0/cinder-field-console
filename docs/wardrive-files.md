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


## Web UI file manager

The Cinder web UI keys panel mirrors the file manager with a checkbox per
file, **SELECT ALL**, **UPLOAD SELECTED (N)** and **DELETE SELECTED (N)**
buttons. Batch uploads run sequentially and the status line shows
`uploading <file> (done/total)`. Each file shows `WiGLE OK/FAIL/-`,
`WDGWars OK/FAIL/-`, `queued` and `uploaded` badges.

## Upload speed, ETA and server stats

During upload, progress labels include transfer speed and ETA
(`WiGLE 42% · 1.8 MB/s · ETA 0:45`). After WiGLE/WDGWars responds, numeric
fields such as `imported`, `duplicates`, `bad_rows`, `no_gps`, `total` and
any `quota_*` fields are appended to the message and saved in the upload
ledger/details view.

## Key testing

- Web UI: **TEST WiGLE** and **TEST WDGWARS** buttons (or
  `POST /api/nightrider/test-keys` with `{"service":"wigle"|"wdgwars"}`).
- Device: **Wardrive files → `T`** tests configured keys.
- WiGLE uses `GET /api/v2/profile/user`; WDGWars uses `GET /api/me` with the
  saved key. No CSV is uploaded and keys are never echoed back.

## Auto-upload, retention and CSV tools

Settings → **Auto-upload wardrives** queues a finished recording on stop and
uploads in the background when on Wi-Fi + charging (otherwise it stays queued
with the reason). **Wardrive retention** deletes uploaded CSVs older than N
days; **Wardrive storage cap** removes the oldest uploaded files until total
CSV storage fits. Only files uploaded to all configured services are removed,
and active recordings are skipped.

**Wardrive files → `C`** opens CSV tools: summary, export summary to
`loot/wardrive/summary-*.txt`, merge/dedupe into a new CSV, compact/dedupe in
place (clears upload history/queue for changed files), strip BLE rows into
new `-wifi.csv` copies, remove BLE-only files, and apply retention now.
