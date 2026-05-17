# Driftwatch

**Watch your folders drift. Choose what floats.**

Driftwatch is a personal sync/backup orchestrator built on [rclone]. It is
*plan-then-apply*: before moving any bytes it runs a dry-run scout, computes
the exact change set, checks your rules, and — depending on how you configured
it — either proceeds automatically or waits for your approval from a local
dashboard, CLI, or API.

> **Status:** v0.1 alpha. Do not rely on it as your only backup yet.

## Why

Two existing tools inspired it:

- [`rclone_jobber`] — a tiny POSIX shell wrapper around `rclone sync`. Simple
  and portable, but no UI, no state, no awareness of *what* is about to move.
- [`thriftybackup`] — a macOS menu-bar app with a great idea: *size-threshold
  approval* before a backup runs. But macOS-only, menu-only, and alpha.

Driftwatch keeps the "approve before large transfers" idea and generalizes it.
State lives in SQLite. A local HTTP + SSE API drives a web dashboard, a CLI,
and anything else you want to script. It runs on macOS and Linux.

[rclone]: https://rclone.org
[`rclone_jobber`]: https://github.com/wolfv6/rclone_jobber
[`thriftybackup`]: https://github.com/brechtm/thriftybackup

## Features

- **Scout-before-sync** for every run; structured change plan stored per run.
- **Rule-gated approval**: threshold (bytes), max-deletes, glob patterns.
- **Three sync modes**: `mirror`, `archive` (reverse-incremental via
  `--backup-dir`), `versioned` (dated suffixes).
- **Dashboard** at `http://localhost:7733` — watches, recent runs, live event
  stream, interactive diff tree.
- **HTTP API** (FastAPI) + **SSE** event stream.
- **CLI** (`drift`) — thin client over the API.
- **Hooks** per watch: `pre_scout`, `pre_sync`, `post_sync`, `on_error`.
- **Config hot-reload** on file save.

## Install

```bash
# from a checkout
pip install -e .
# or with uv
uv pip install -e .
```

`rclone` itself must be on your `$PATH` and configured
(`rclone config`) with at least one remote.

## Quick start

```bash
drift init                              # writes ~/.config/driftwatch/driftwatch.toml
$EDITOR ~/.config/driftwatch/driftwatch.toml
drift serve                             # runs daemon + dashboard in foreground
```

Open http://127.0.0.1:7733 in your browser. From another terminal:

```bash
drift watches
drift run documents
drift runs -n 20
drift events                            # tail live event stream
```

## Configuration

```toml
[global]
api_port = 7733
bwlimit  = "10M"

[watches.documents]
source      = "~/Documents"
destination = "backup:documents"         # rclone remote
mode        = "archive"                  # mirror | archive | versioned
interval    = "6h"

[watches.documents.rules]
threshold   = "500M"                     # require approval above this size
max_deletes = 50
require_approval_globs = ["Secrets/**"]

[watches.documents.hooks]
post_sync = "terminal-notifier -message 'Documents backed up'"
```

Filter rules go in `~/.config/driftwatch/<watch>.filters` and are passed to
rclone via `--filter-from`.

## HTTP API

| Method | Path                              | Purpose                         |
|-------:|-----------------------------------|---------------------------------|
| GET    | `/api/health`                     | liveness                        |
| GET    | `/api/watches`                    | list watches                    |
| GET    | `/api/watches/{name}`             | watch detail                    |
| POST   | `/api/watches/{name}/run`         | trigger run                     |
| GET    | `/api/runs?watch=&limit=`         | recent runs                     |
| GET    | `/api/runs/{id}`                  | run detail + progress samples   |
| GET    | `/api/runs/{id}/tree`             | change tree                     |
| POST   | `/api/runs/{id}/approve`          | approve an awaiting run         |
| POST   | `/api/runs/{id}/skip`             | skip an awaiting run            |
| GET    | `/api/events`                     | SSE stream                      |

## Hook environment

Every hook command is invoked with the following env vars:

- `DRIFTWATCH_EVENT` — one of `pre_scout`, `pre_sync`, `post_sync`, `on_error`
- `DRIFTWATCH_WATCH`, `DRIFTWATCH_RUN_ID`
- `DRIFTWATCH_SOURCE`, `DRIFTWATCH_DESTINATION`

## Layout

```
src/driftwatch/
  cli.py               # Typer CLI
  daemon.py            # lifecycle + uvicorn
  config.py            # TOML loader, watch model
  api/app.py           # FastAPI routes + SSE
  engine/
    rclone.py          # subprocess + JSON-log parser
    tree.py            # change plan + hierarchical tree
    rules.py           # auto-approval rule evaluation
    executor.py        # scout → rule → sync state machine
    scheduler.py       # APScheduler wiring
    events.py          # in-process pubsub
  state/
    models.py          # SQLModel tables (Run, ProgressSample)
    db.py
  web/                 # dashboard (vanilla HTML + JS)
```

## Roadmap

- Snapshot-consistent reads (APFS, btrfs, ZFS)
- Retention engine with declarative keep policies
- `bisync` mode for bidirectional folders
- Restore workflow (`drift restore <watch> --at <timestamp>`)
- Prometheus `/metrics` endpoint
- Packaged SvelteKit dashboard with history charts

## License

MIT.
