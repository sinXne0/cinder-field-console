# AFTERMATH

**Network → Aftermath** picks up after an ONSLAUGHT breach. Given the target
login URL, username and password, it logs in once through the discovered HTML
form, keeps the session cookie in a local in-memory HTTP opener, and performs a
read-only, same-origin crawl of the authenticated area.

Forms and links are recorded but never submitted. Logout links, static assets
and external hosts are skipped. The sitemap stays on the device.

> AFTERMATH is only for systems you own or have explicit written permission to
> test. It logs in with a supplied credential and follows links as that user.

![AFTERMATH running](screenshots/43-aftermath-running.png)

## Start

### From ONSLAUGHT

After a successful ONSLAUGHT breach, the footer switches to
`a Aftermath`. Press `a` to open AFTERMATH with the target URL, username and
found password prefilled in memory. Press `x`, review scope, confirm **Map**
and the authenticated surface crawl starts.

### Standalone

1. Open **Network → Aftermath**.
2. `t` — target login URL (`http://` / `https://`).
3. `u` — username.
4. `p` — password (kept in memory only; the prompt is masked).
5. `l` — load the newest ONSLAUGHT breach from `loot/onslaught/` instead of
   entering credentials by hand.
6. `m` — page cap, 1–200 (default 80).
7. `x` — launch. Cinder checks the target host against **Settings → Scope**
   and shows one explicit **Map** confirmation click.

Only the target, username and page cap are saved to
`<data>/cache/aftermath.json` (mode `0600`). The password is not written there.

## What it does

1. Discovers the target's HTML login form (hidden/CSRF fields and submit
   inputs included) and submits the credential once.
2. Treats a returned login form on the login page, HTTP 401/403 or a login
   HTTP 5xx as authentication failure.
3. Starts from the post-login landing page and crawls same-origin links in
   breadth-first order with read-only GET requests:
   - max 80 pages by default, hard cap 200;
   - depth cap 4;
   - up to 120 links considered per page;
   - 0.12 s between page requests;
   - aborts on HTTP 429 rate limiting or three unreachable pages in a row.
4. For every page records URL/path, depth, parent page, HTTP status, title,
   size, links count, forms (action, method, field names, password/file flags)
   and risk hints. Form actions are recorded only — AFTERMATH never submits
   them, uploads files or clicks destructive buttons.
5. Skips `logout` / `signout` paths, static asset extensions (CSS/JS/images/
   fonts/media/archives) and any link outside the target host, including
   off-host redirects.

## API surface discovery

During the same read-only GET crawl AFTERMATH also builds an API map:

- `<script src>` bundles from crawled pages are fetched once (up to 10 files,
  512 KiB each) and scanned for quoted endpoint paths; inline scripts are
  scanned in place.
- OpenAPI/Swagger documents are parsed when a page returns a JSON or simple
  YAML spec (`openapi`/`swagger` keys and `paths`).
- API-like form actions (`/api`, `/graphql`, `/v1`–`/v3`, `/rest`) are recorded
  as endpoint candidates — forms are still never submitted.
- Detected GraphQL endpoints get one read-only GET probe with an introspection
  query (up to 4 endpoints) to list query/mutation fields and schema types.
- Press `a` to open the **API Surface** view: endpoint list by kind, OpenAPI
  documents and paths, GraphQL fields/types and scanned JS bundles.
- The sitemap JSON includes an `api` object with `endpoints`, `openapi`,
  `graphql` and `js_files`. Everything remains same-origin GET; the password is
  still never written.

## Dashboard

![AFTERMATH pivot ready](screenshots/44-aftermath-pivot.png)

- **Web map** — root target at the centre with discovered pages on rings.
  Normal nodes are cyan, risky nodes pulse amber/red, unreachable/4xx nodes
  are red, the newest page has a pulsing ring and the scan beam sweeps while
  the crawl is active.
- **Page stream** — current path on a dark plate, page title, risk flags or
  latest log line, plus the HTTP status/size chip. After completion it shows
  the saved sitemap path.
- **Surface map** — progress bar, top risky endpoints ledger, pages/forms/
  risky counts, stage and rate. On completion, a risky surface shows
  `PIVOT READY` with an acid frame; a clean surface shows `MAPPED`.

## Risk hints

AFTERMATH flags paths and page content containing words such as `admin`,
`users`, `settings`, `config`, `backup`, `upload`, `debug`, `console`,
`shell`, `exec`, `sql`, `export`, `import`, `password`, `secret`, `token`,
`/api/`, `delete`, `destroy` and `remove`. Forms are flagged for password
fields, file uploads and action paths with risky verbs or settings/admin
words. These are hints for operator review, not exploit findings.

## Controls

| Key | Action |
|---|---|
| `x` / `Enter` / `space` | Start mapping, or confirm stop while running |
| `t` | Target login URL |
| `u` | Username |
| `p` | Password (memory only) |
| `l` | Load latest ONSLAUGHT breach |
| `m` | Page cap (1–200) |
| `a` | API surface view |
| `?` / `h` | On-screen help |
| `Esc` | Back, or confirm abort while running |

Stop, abort, panic stop and shutdown all stop the crawl worker.

## Storage and logging

```text
/var/lib/cinder/loot/aftermath/sitemap-YYYYMMDD-HHMMSS.json
```

The `loot/aftermath` directory is mode `0700` and each sitemap is mode `0600`.
The JSON contains the target, start URL, username, state, summary counts,
elapsed time and the list of pages/forms/links/flags. The password is never
written to the sitemap or logs.

The activity feed records **Aftermath** with the target host, page count and
risky node count (or the failure reason). Cancelled sessions keep any partial
pages and save a partial sitemap when at least one page was read.

## Limits

- Only links present in HTML are discovered. JavaScript-rendered navigation,
  single-page apps and pages behind additional prompts or forms may not be
  found; JS bundle scanning and GraphQL GET introspection cover common API
  endpoints, but websocket messages and GraphQL servers that reject GET
  introspection are not enumerated.
- Redirects leaving the target host are recorded but not crawled.
- Only form metadata and field names are stored; field values are not read
  or submitted.
- A failed login is detected from a returned login form / HTTP 401/403/5xx.
  Targets that return a generic page for wrong passwords and a dashboard for
  right ones work normally; unusual login flows may need the target URL to
  point directly at the post-login landing page or may not be supported.
