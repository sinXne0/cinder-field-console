# Cinder Strike

**Cinder Strike** is a scope-aware web engagement workflow. It runs
non-destructive recon and validation, streams the real requests to a live
console, and records findings and evidence. A local dashboard on port 8095
mirrors the timeline, terminal and findings to a laptop or phone.

It does **not** extract credentials from responses, dump credential stores,
capture authentication traffic, open a remote session, or change target state.
A finding is evidence; the next action is an operator decision.

## Start

1. Open **Network → Cinder Strike**.
2. Set a target: `https://example.test`, `example.test`, or `10.0.0.5:8080`.
   If the scheme is omitted, Cinder uses HTTPS for 443/8443 and HTTP for other
   ports. A failed HTTPS request on an inferred target is retried once over
   HTTP.
3. Choose **Start workflow** and type `STRIKE`.
4. Watch the live console or open the dashboard URL on a laptop/phone.

The normal Cinder scope check applies. Add non-private targets in **Settings →
Scope** before starting.

## Phases

| Phase | What runs |
|---|---|
| Recon | Common TCP ports with a short connect scan |
| Web | HTTP status, title, server, framework, headers, cookies, TLS |
| Exposure | Admin/login paths, Git metadata, `.env`, backups, server-status, actuator |
| Report | Findings, attack graph, evidence and a Markdown report |

Every phase streams its requests and results. The workflow pauses between
phases and can be paused at any time with **space**.

## Findings

Each finding has:

- ID, title and severity
- asset
- confidence
- evidence lines (request, status, headers, TLS)
- a saved Markdown note action (`s` on the finding screen)

High and medium findings appear as degraded/unverified rows in the findings
list. Nothing is executed from a finding.

Exposure findings for `.env` and backup files are deliberately limited to
status and metadata. Their bodies are **not stored**; the finding says
“manual review required”.

## Dashboard

While the workflow runs, the dashboard is available at:

```text
http://<device-ip>:8095/?token=<per-run-token>
```

It shows:

- phase timeline
- live terminal output
- findings cards
- attack graph

The token is generated per run. The dashboard is read-only.

## Report

At the end, a Markdown report is written to:

```text
/var/lib/cinder/loot/strike/strike-<timestamp>.md
```

It includes the target, severity summary, findings, evidence, attack graph and
a safety note.

## Controls

| Key | Action |
|---|---|
| `space` | Pause / resume |
| `f` | Findings |
| `x` | Stop workflow |
| `s` | Save a finding note |
| `esc` | Back |

Ctrl+X / **System → Stop all radio** also stops an active workflow.

## Limits

- The port scan covers a fixed common-port list (including 3000, 5000, 8000,
  8080 and 8081), not a full 65k sweep. The target port is always included.
- The target must be reachable from the CardputerZero. Juice Shop on a laptop
  must bind `0.0.0.0:3000` and the laptop firewall must allow the device.
- HTTP checks do not follow redirects.
- TLS certificates are not validated by the scanner.
- No credential extraction, password auditing, remote session or lateral
  movement is performed.
- Some rule sets will flag exposure paths as informational; review the status
  and evidence before treating them as findings.
