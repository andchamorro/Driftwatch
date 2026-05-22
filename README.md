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
- **Four sync modes**: `sync`, `copy` (additive, never deletes), `archive`
  (reverse-incremental via `--backup-dir`), `versioned` (dated suffixes).
- **Dashboard** at `http://localhost:7733` — watches, recent runs, live event
  stream, interactive diff tree.
- **HTTP API** (FastAPI) + **SSE** event stream.
- **CLI** (`drift`) — thin client over the API.
- **TUI** (`drift tui`) — interactive Textual dashboard: watches, live runs with live progress bar, approve/skip/delete, rclone PID column. API error responses surface the human-readable `detail` message in the status bar.
- **Hooks** per watch: `pre_scout`, `pre_sync`, `post_sync`, `on_error`.
- **Config hot-reload** on file save (or via `drift reset`).
- **Background daemon mode** (`drift daemon`) with PID management and safe
  stop/reload lifecycle.
- **Versioned config backups** — `drift reset` saves a timestamped snapshot
  before installing a new config; `drift reset --rollback` restores the last
  good backup.
- **Per-project config** — drop a `.driftwatch.toml` in any watch source dir
  to declare project-specific compression targets (`[compress]`) and rclone
  sync exclusions (`[sync] exclude`), without touching shared config files.
- **Live progress bar** — sync progress (bytes transferred, %, speed, ETA)
  streamed via SSE and rendered in-place in the TUI and web dashboard.
- **rclone PID tracking** — the PID of the active rclone process is stored in
  the run record and exposed via the API, TUI column, and web badge.
- **Run deletion** — completed, failed, skipped, and `awaiting_approval` runs
  can be deleted via `DELETE /api/runs/{id}`, the `d` key in the TUI, or the
  `×` button in the web dashboard. Deleting an `awaiting_approval` run
  automatically skips the executor thread so it exits cleanly. Only actively
  scouting or syncing runs are blocked from deletion.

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
drift serve                             # foreground daemon + dashboard
# — or —
drift daemon                            # detached background daemon
```

Open http://127.0.0.1:7733 in your browser. From another terminal:

```bash
drift watches                           # list watches (reads config directly)
drift run documents                     # trigger an immediate run
drift runs -n 20                        # list the 20 most recent runs
drift events                            # tail the live event stream (Ctrl-C to stop)
drift approve <run_id>                  # approve a run awaiting approval
drift skip    <run_id>                  # skip a run awaiting approval
drift tui                               # open the interactive terminal dashboard
                                        #   r  trigger run   a  approve   s  skip
                                        #   d  delete run    R  refresh   q  quit
```

### Daemon lifecycle

```bash
drift daemon                            # start in background (PID saved automatically)
drift daemon --config /path/to/alt.toml # custom config path
drift stop                              # graceful SIGTERM → waits 30 s → SIGKILL

drift reset                             # send SIGHUP (reload current config in-place)
drift reset --config new.toml           # validate → backup → install new config
drift reset --rollback                  # restore most recent timestamped backup
```

Logs are written to `~/.local/share/driftwatch/driftwatch.log` by default;
override with `drift daemon --log-file /path/to/app.log`.

Config backups live in `~/.config/driftwatch/backups/` and are named
`driftwatch-YYYYMMDD-HHMMSS.toml`.

## Configuration

`drift init` writes a starter file to `~/.config/driftwatch/driftwatch.toml`.
Every key below is optional unless marked **required**.

```toml
# ── Global daemon settings ────────────────────────────────────────────────────
[global]
rclone       = "rclone"       # path/name of the rclone binary
api_host     = "127.0.0.1"   # bind address for the HTTP API / dashboard
api_port     = 7733           # bind port
api_token    = ""             # if set, all API routes require  Authorization: Bearer <token>
bwlimit      = "10M"          # global rclone bandwidth limit (e.g. "1M", "500K", off = omit)
keep_all_days = 7             # retention: keep every snapshot for this many days
keep_daily   = 31             # retention: keep one snapshot per day beyond keep_all_days


# ── Watch definition ──────────────────────────────────────────────────────────
# One [watches.<name>] section per sync pair. Name must be unique.
[watches.documents]
source       = "~/Documents"            # REQUIRED  local path (~ expanded)
destination  = "backup:documents"       # REQUIRED  rclone remote path
mode         = "archive"                # sync | copy | archive | versioned  (default: archive)
interval     = "6h"                     # schedule: "30m", "2h", "1d 6h", …  (omit = manual only)
filters_file = "~/.config/driftwatch/documents.filters"  # rclone --filter-from file (auto-detected if omitted)
bwlimit      = "500K"                   # per-watch override of [global].bwlimit


# ── Auto-approval rules ───────────────────────────────────────────────────────
# A run is auto-approved unless ANY rule below triggers.
# If triggered the run enters awaiting_approval until you approve/skip it.
[watches.documents.rules]
threshold              = "500M"         # require approval if planned transfer exceeds this size
max_deletes            = 50             # require approval if more than N files would be deleted
require_approval_globs = ["Secrets/**", "*.key"]  # require approval if any path matches


# ── Hooks ─────────────────────────────────────────────────────────────────────
# Shell commands run at lifecycle events. Executed with Popen (no shell expansion).
# Available events: pre_scout  pre_sync  post_sync  on_error
[watches.documents.hooks]
pre_scout = "echo starting scout"
pre_sync  = "caffeinate -i &"          # example: prevent macOS sleep during sync
post_sync = "terminal-notifier -message 'Documents backed up'"
on_error  = "osascript -e 'display notification \"Sync failed\" with title \"Driftwatch\"'"


# ── Second watch (minimal example) ───────────────────────────────────────────
[watches.photos]
source      = "~/Pictures"
destination = "backup:photos"
mode        = "copy"                    # additive only — never delete from remote
```

### Sync modes

| Mode | rclone command | Deletes at destination? | Notes |
|---|---|---|---|
| `sync` | `rclone sync` | Yes | Exact mirror — destination always matches source |
| `copy` | `rclone copy` | **No** | Additive only — new/changed files copied, nothing removed |
| `archive` | `rclone sync … --backup-dir` | Soft (moved) | Superseded files moved to `destination/archive/<timestamp>/` before sync |
| `versioned` | `rclone sync … --backup-dir --suffix` | Soft (renamed) | Superseded files renamed with a timestamp suffix in a dated backup dir |

Use `copy` when you want a pure accumulation remote — good for append-only logs,
photo imports, or any destination you never want files removed from.

**Filter files** — if `filters_file` is not set, Driftwatch automatically uses
`~/.config/driftwatch/<watch-name>.filters` if that file exists.
The file is passed to rclone as `--filter-from` and follows standard
[rclone filter syntax](https://rclone.org/filtering/).

### Hook rules (`hooks.toml`)

For more complex, reusable hooks — running commands against specific directories
or globs, parallel execution, watching multiple watches — create
`~/.config/driftwatch/hooks.toml`.  The legacy `[watches.<name>.hooks]` keys in
`driftwatch.toml` are still supported and run first; `hooks.toml` rules are
additive.

```toml
# ~/.config/driftwatch/hooks.toml

# ── Commands run before the sync phase ───────────────────────────────────────
[pre_sync]
parallel = false          # run commands sequentially (default)

  # Inline target list — compress specific dirs before syncing
  [pre_sync.commands.compress-projects]
  watches  = ["documents"]          # omit to apply to all watches
  targets  = [
      "~/Documents/Projects",
      "~/Documents/Work",
  ]
  run      = "tar -czf {target}.tar.gz {target}"
  wait     = true                   # block until tar finishes (default)
  timeout  = 120                    # seconds; omit for no timeout

  # Per-project target list — reads targets from the project's own .driftwatch.toml
  # instead of hardcoding them here. Adding a dir to compress means editing only
  # the project file.
  [pre_sync.commands.compress-myproject]
  watches        = ["myproject"]
  project_config = "{source}/.driftwatch.toml"  # path template; supports all variables
  targets_key    = "compress.targets"            # dotted TOML key; default "compress.targets"
  run            = "tar -czf {target}.tar.gz -C {source} {target_name}"
  wait           = true
  timeout        = 300

# ── Commands run after sync completes ────────────────────────────────────────
[post_sync]
parallel = true           # notify and index at the same time

  [post_sync.commands.desktop-notify]
  run  = "terminal-notifier -message '{watch} synced'"
  wait = false            # fire-and-forget

  [post_sync.commands.update-spotlight]
  watches = ["documents"]
  run     = "mdimport {source}"
  wait    = false

# ── Commands run on any error ─────────────────────────────────────────────────
[on_error]
  [on_error.commands.alert]
  run = "osascript -e 'display notification \"Sync failed: {watch}\" with title \"Driftwatch\"'"
```

**Template variables** available in `run` and `project_config`:

| Variable | Value |
|---|---|
| `{target}` | Resolved path for each glob match (one command invocation per match) |
| `{target_name}` | Basename of `{target}` |
| `{watch}` | Watch name |
| `{source}` | Watch source path |
| `{destination}` | Watch destination remote |
| `{event}` | Lifecycle event (`pre_sync`, etc.) |
| `{run_id}` | Run ID (integer as string) |

Unknown variables are left as-is (`{my_var}` → `{my_var}`).

**`project_config` + `targets_key`** — instead of listing targets in `hooks.toml`,
point at a `.driftwatch.toml` inside the watch source directory. The engine reads
the value at `targets_key` (a dotted TOML path) and merges it with any inline
`targets`. This keeps project-specific lists in the project's own repository.

**Execution order per event:**

1. Inline hook from `[watches.<name>.hooks]` in `driftwatch.toml` (fire-and-forget, unchanged).
2. `hooks.toml` commands in definition order (sequential) or concurrently (`parallel = true`).

Hook rules are reloaded automatically whenever the daemon reloads its config
(file save, `drift reset`, or `SIGHUP`).

### Per-project config (`.driftwatch.toml`)

Drop a `.driftwatch.toml` file in a watch's source directory to declare
project-specific settings.  Only keys that your hook rules or watch config
reference are ever consumed; everything else is ignored and available for future
sections.

```toml
# ~/MyProject/.driftwatch.toml

# ── Compression targets ───────────────────────────────────────────────────────
# Directories (relative to the project root) that are compressed into tarballs
# before each sync by the hook command in hooks.toml.
# Paths are anchored to the project root — no recursive glob matching.
[compress]
targets = [
    "results",       # model outputs, figures
    "data",          # raw datasets
]

# ── Sync exclusions ───────────────────────────────────────────────────────────
# rclone --exclude patterns applied automatically to every scout and sync run
# for the watch whose source dir contains this file.
# These are additive to the watch's filters_file.
[sync]
exclude = [
    ".pixi/",        # matches any .pixi/ dir anywhere in the tree (recursive)
    ".snakemake/",   # matches any .snakemake/ dir anywhere in the tree
    "/.venv/",       # leading / anchors to the project root only
    "*.pyc",         # matches any .pyc file at any depth
]
```

**Exclusion pattern syntax** (rclone filter rules, similar to `.gitignore`):

| Pattern | Matches |
|---|---|
| `.pixi/` | Any directory named `.pixi` **anywhere** in the tree |
| `/.pixi/` | Only the **root-level** `.pixi/` directory |
| `*.pyc` | Any file ending in `.pyc` at any depth |
| `build/**` | Everything inside any `build/` directory |

`[sync] exclude` entries are read at scout time as well, so the dry-run change
plan already reflects what will actually be uploaded.

## HTTP API

| Method   | Path                              | Purpose                                      |
|---------:|-----------------------------------|----------------------------------------------|
| GET      | `/api/health`                     | liveness                                     |
| GET      | `/api/watches`                    | list watches                                 |
| GET      | `/api/watches/{name}`             | watch detail                                 |
| POST     | `/api/watches/{name}/run`         | trigger run                                  |
| GET      | `/api/runs?watch=&limit=`         | recent runs (includes `rclone_pid`)          |
| GET      | `/api/runs/{id}`                  | run detail + progress samples                |
| GET      | `/api/runs/{id}/tree`             | change tree                                  |
| POST     | `/api/runs/{id}/approve`          | approve an awaiting run                      |
| POST     | `/api/runs/{id}/skip`             | skip an awaiting run                         |
| DELETE   | `/api/runs/{id}`                  | delete a completed/failed/skipped/awaiting_approval run |
| GET      | `/api/events`                     | SSE stream                                   |

**409 semantics**

| Endpoint | 409 condition |
|---|---|
| `POST /api/runs/{id}/approve` | Run is not currently awaiting approval in this daemon session (e.g. already approved, timed out, or daemon was restarted and the in-memory queue was lost). Re-trigger the run if needed. |
| `DELETE /api/runs/{id}` | Run is actively `scouting` or `syncing` — rclone is running. Wait for it to finish, or stop the daemon first. `awaiting_approval` runs *can* be deleted (the executor thread is unblocked automatically). |

### SSE event kinds

| Event | Payload fields |
|---|---|
| `run.started` | `run_id`, `watch`, `trigger` |
| `run.scouting` | `run_id`, `watch` |
| `run.scouted` | `run_id`, `watch`, `bytes`, `added`, `modified`, `deleted` |
| `run.awaiting_approval` | `run_id`, `watch`, `reasons`, `bytes` |
| `run.syncing` | `run_id`, `watch`, `total_bytes` |
| `run.progress` | `run_id`, `watch`, `transferred_bytes`, `total_bytes`, `eta_seconds`, `speed_bps` |
| `run.rclone_pid` | `run_id`, `watch`, `pid` |
| `run.completed` | `run_id` |
| `run.failed` | `run_id`, `error` |
| `run.skipped` | `run_id` |
| `run.deleted` | `run_id` |
| `config.applied` | — |
| `daemon.started` | — |
| `daemon.stopped` | — |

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
  config.py            # TOML loader, watch model, load_project_config
  api/app.py           # FastAPI routes + SSE
  engine/
    rclone.py          # subprocess + JSON-log parser
    tree.py            # change plan + hierarchical tree
    rules.py           # auto-approval rule evaluation
    executor.py        # scout → rule → sync state machine
    hook_rules.py      # declarative hooks.toml engine
    scheduler.py       # APScheduler wiring
    events.py          # in-process pubsub
  state/
    models.py          # SQLModel tables (Run, ProgressSample)
    db.py
  tui/
    app.py             # Textual terminal dashboard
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
