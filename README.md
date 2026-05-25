# Driftwatch

**Watch your folders drift. Choose what floats.**

Driftwatch is a personal sync/backup orchestrator built on [rclone] and
[rsync]. It is *plan-then-apply*: before moving any bytes it runs a dry-run
scout, computes the exact change set, checks your rules, and — depending on
how you configured it — either proceeds automatically or waits for your
approval from a local dashboard, CLI, or API.

> **Status:** v0.2 alpha. Core sync, daemon, CLI, API, and TUI are functional for personal use.
> Do not rely on it as your only backup yet — restore workflow and snapshot-consistent reads are still on the roadmap.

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
[rsync]: https://rsync.samba.org
[`rclone_jobber`]: https://github.com/wolfv6/rclone_jobber
[`thriftybackup`]: https://github.com/brechtm/thriftybackup

## Features

- **Scout-before-sync** for every run; structured change plan stored per run.
- **Rule-gated approval**: threshold (bytes), max-deletes, glob patterns.
- **Four sync modes**: `sync`, `copy` (additive, never deletes), `archive`
  (reverse-incremental via `--backup-dir`), `versioned` (dated suffixes).
- **Pluggable backends**: `rclone` (cloud remotes, SFTP, S3, etc.) and `rsync`
  (local paths and SSH targets via `~/.ssh/config`). Chosen per watch.
- **Device & network triggers** — watches fire automatically when a USB drive
  or SSH volume mounts, or when a network connection appears. Native OS APIs
  only (IOKit + SystemConfiguration on macOS; udev + NetworkManager on Linux):
  no polling loops.
- **Pluggable notifications** — desktop (OS-native), log-only, or silent.
  Per-watch opt-out via `notify = false`.
- **OS service manager integration** — `drift service install/enable/start/…`
  manages a systemd user unit (Linux) or a launchd LaunchAgent (macOS).
  Ready-to-use unit templates ship in `packaging/services/`.
- **Secrets in the OS keyring** — `drift secrets set api_token` stores
  credentials in macOS Keychain / GNOME Keyring / KWallet. The TOML value
  overrides the keyring when both are set.
- **Dashboard** at `http://localhost:7733` — watches, recent runs, live event
  stream, interactive diff tree.
- **HTTP API** (FastAPI) + **SSE** event stream.
- **CLI** (`drift`) — thin client over the API.
- **TUI** (`drift tui`) — full-featured Textual terminal dashboard. See [TUI](#tui) below.
- **Hooks** per watch: `pre_scout`, `pre_sync`, `post_sync`, `on_error`.
- **Config hot-reload** on file save (or via `drift reset`).
- **Background daemon mode** (`drift daemon`) with PID management and safe
  stop/reload lifecycle.
- **Versioned config backups** — `drift reset` saves a timestamped snapshot
  before installing a new config; `drift reset --rollback` restores the last
  good backup.
- **Per-watch exclude patterns** — inline via `extra_excludes` or in a local
  TOML file (`excludes_file`) that lives next to the source and can be
  version-controlled with the project.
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

`rclone` must be on your `$PATH` and configured (`rclone config`) with at
least one remote. `rsync` is required only for watches with `backend = "rsync"`.

**Optional platform extras** (for device/network monitoring):

```bash
pip install -e ".[linux]"   # pyudev + dbus-next (Linux)
pip install -e ".[macos]"   # pyobjc-framework-{IOKit,SystemConfiguration,…} (macOS)
```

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

### OS service manager

Run Driftwatch as a persistent user-scoped service that starts on login,
restarts on crash, and integrates with system log tooling.

**Linux (systemd user unit)**

```bash
drift service install               # writes ~/.config/systemd/user/driftwatch.service
drift service enable                # enable auto-start on login
drift service start                 # start now
drift service status
drift service logs                  # journalctl -u driftwatch --user -f
drift service stop
drift service disable
```

**macOS (launchd LaunchAgent)**

```bash
drift service install               # writes ~/Library/LaunchAgents/dev.driftwatch.daemon.user.plist
drift service enable                # launchctl bootstrap
drift service start
drift service status
drift service logs                  # tails ~/.local/share/driftwatch/driftwatch.log
drift service stop
drift service disable               # launchctl bootout
```

No secrets go in the unit file. The daemon reads the API token from the OS
keyring at startup (see [Secrets](#secrets) below).

### Secrets

Store sensitive values in the OS keyring (macOS Keychain, GNOME Keyring,
KWallet) instead of the TOML config:

```bash
drift secrets set api_token         # prompted securely; stored in OS keyring
drift secrets get api_token         # print current value
drift secrets delete api_token
drift secrets list                  # list known keys
```

The daemon resolves `api_token` from the keyring automatically when it is
absent from `driftwatch.toml`. A value in the TOML file always takes
precedence over the keyring.

## Configuration

`drift init` writes a starter file to `~/.config/driftwatch/driftwatch.toml`.
Every key below is optional unless marked **required**.

```toml
# ── Global daemon settings ────────────────────────────────────────────────────
[global]
rclone       = "rclone"       # path/name of the rclone binary
rsync        = "rsync"        # path/name of the rsync binary (enables the rsync backend)
api_host     = "127.0.0.1"   # bind address for the HTTP API / dashboard
api_port     = 7733           # bind port
api_token    = ""             # if set, all API routes require  Authorization: Bearer <token>
                              # prefer: drift secrets set api_token
bwlimit      = "10M"          # global rclone bandwidth limit (e.g. "1M", "500K", off = omit)
keep_all_days = 7             # retention: keep every snapshot for this many days
keep_daily   = 31             # retention: keep one snapshot per day beyond keep_all_days

# Desktop notification transport: "desktop" | "log" | "null"
[global.notifications]
backend = "desktop"


# ── Watch definition ──────────────────────────────────────────────────────────
# One [watches.<name>] section per sync pair. Name must be unique.
[watches.documents]
source         = "~/Documents"          # REQUIRED  local path (~ expanded)
destination    = "backup:documents"     # REQUIRED  rclone remote, or absolute/SSH path for rsync
backend        = "rclone"               # "rclone" (default) | "rsync"
mode           = "archive"              # sync | copy | archive | versioned  (default: archive)
interval       = "6h"                   # schedule: "30m", "2h", "1d 6h", …  (omit = manual only)
filters_file   = "~/.config/driftwatch/documents.filters"  # rclone --filter-from / rsync --filter-from
bwlimit        = "500K"                 # per-watch override of [global].bwlimit
extra_excludes = [".DS_Store", "*.pyc"] # extra exclude patterns (appended to filters_file)
excludes_file  = "~/Documents/.driftwatch.toml"  # local TOML with excludes = [...]; merged at load time


# ── Auto-approval rules ───────────────────────────────────────────────────────
# A run is auto-approved unless ANY rule below triggers.
# If triggered the run enters awaiting_approval until you approve/skip it.
[watches.documents.rules]
threshold              = "500M"         # require approval if planned transfer exceeds this size
max_deletes            = 50             # require approval if more than N files would be deleted
require_approval_globs = ["Secrets/**", "*.key"]  # require approval if any path matches


# ── Device & network triggers ─────────────────────────────────────────────────
# Fire a run automatically when a device connects or a network link appears.
# Uses native OS APIs — no polling.
[watches.documents.triggers]
on_device_connect = true    # fire when a USB/external drive mounts
on_network        = false   # fire when a network connection appears
debounce_seconds  = 30      # ignore repeated events within this window
require_idle      = true    # skip if a sync is already running for this watch
notify            = true    # send a desktop notification when triggered


# ── Hooks ─────────────────────────────────────────────────────────────────────
# Shell commands run at lifecycle events. Executed with Popen (no shell expansion).
# Available events: pre_scout  pre_sync  post_sync  on_error
[watches.documents.hooks]
pre_scout = "echo starting scout"
pre_sync  = "caffeinate -i &"          # example: prevent macOS sleep during sync
post_sync = "terminal-notifier -message 'Documents backed up'"
on_error  = "osascript -e 'display notification \"Sync failed\" with title \"Driftwatch\"'"


# ── rsync watch example ───────────────────────────────────────────────────────
# rsync supports "sync" and "copy" modes only (no archive/versioned).
# Destinations: absolute local path, or SSH form  host:/abs/path  user@host:/abs/path
[watches.projects]
backend        = "rsync"
source         = "~/Development/Projects"
destination    = "/Volumes/ExternalSSD/Development/Projects"
mode           = "sync"
interval       = "1h"
extra_excludes = [".DS_Store", ".venv", ".pytest_cache"]

[watches.projects.triggers]
on_device_connect = true
debounce_seconds  = 30
require_idle      = true
notify            = true


# ── Second watch (minimal rclone example) ─────────────────────────────────────
[watches.photos]
source      = "~/Pictures"
destination = "backup:photos"
mode        = "copy"                    # additive only — never delete from remote
```

### Sync modes

| Mode | Backend | Deletes at destination? | Notes |
|---|---|---|---|
| `sync` | rclone / rsync | Yes | Exact mirror — destination always matches source |
| `copy` | rclone / rsync | **No** | Additive only — new/changed files copied, nothing removed |
| `archive` | rclone only | Soft (moved) | Superseded files moved to `destination/archive/<timestamp>/` before sync |
| `versioned` | rclone only | Soft (renamed) | Superseded files renamed with a timestamp suffix in a dated backup dir |

Use `copy` when you want a pure accumulation remote — good for append-only
logs, photo imports, or any destination you never want files removed from.

### rsync backend

Set `backend = "rsync"` on any watch and `rsync = "rsync"` (or an absolute
path) in `[global]`.

**Supported destination forms:**

```
/Volumes/ExternalSSD/backups       # absolute local path
~/Backups                          # ~ expanded at daemon startup
host:/absolute/path                # SSH via ~/.ssh/config (must use absolute path after :)
user@host:/absolute/path           # SSH with explicit user
```

Cloud remotes (`backup:photos`) are rclone-only. `archive` and `versioned`
modes are rclone-only (`--backup-dir` has no rsync equivalent).

**Filter files** — if `filters_file` is not set, Driftwatch automatically
uses `~/.config/driftwatch/<watch-name>.filters` if that file exists.
For rclone watches the file is passed as `--filter-from`; for rsync watches
as `--filter-from` (rsync filter syntax, one rule per line).

### Exclude patterns

Three ways to exclude paths from a watch, applied in order:

1. **`filters_file`** — a full rclone or rsync filter file for complex rules.
2. **`extra_excludes`** — inline list in the watch config:
   ```toml
   extra_excludes = [".DS_Store", ".venv", "*.pyc"]
   ```
3. **`excludes_file`** — path to a local TOML file with `excludes = [...]`.
   Relative paths are resolved from the watch source directory:
   ```toml
   excludes_file = ".driftwatch.toml"
   ```
   The file format:
   ```toml
   # ~/Development/MyProject/.driftwatch.toml
   excludes = [
       ".DS_Store",
       ".pytest_cache",
       ".venv",
   ]
   ```
   `excludes_file` keeps project-specific patterns in the project's own
   repository so they travel with the code.

All three sources are merged and applied to both the scout (dry-run) and the
actual sync, so the change plan always reflects what will actually transfer.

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

# ── Sync exclusions (used by excludes_file in driftwatch.toml) ────────────────
# Patterns are passed to the backend as --exclude arguments.
# Applied to both the scout dry-run and the actual sync.
excludes = [
    ".DS_Store",
    ".pytest_cache",
    ".venv",
    ".ruff_cache",
]

# ── Compression targets ───────────────────────────────────────────────────────
# Directories (relative to the project root) that are compressed into tarballs
# before each sync by the hook command in hooks.toml.
# Paths are anchored to the project root — no recursive glob matching.
[compress]
targets = [
    "results",       # model outputs, figures
    "data",          # raw datasets
]

# ── rclone sync exclusions (legacy, rclone-only) ──────────────────────────────
# rclone --exclude patterns applied automatically to every scout and sync run
# for rclone-backed watches. Additive to the watch's filters_file.
[sync]
exclude = [
    ".pixi/",        # matches any .pixi/ dir anywhere in the tree (recursive)
    ".snakemake/",
    "/.venv/",       # leading / anchors to the project root only
    "*.pyc",
]
```

**Exclusion pattern syntax** (rclone filter rules, similar to `.gitignore`):

| Pattern | Matches |
|---|---|
| `.pixi/` | Any directory named `.pixi` **anywhere** in the tree |
| `/.pixi/` | Only the **root-level** `.pixi/` directory |
| `*.pyc` | Any file ending in `.pyc` at any depth |
| `build/**` | Everything inside any `build/` directory |

## TUI

```bash
drift tui
```

A full Textual terminal dashboard that talks to the running daemon over HTTP + SSE.
No daemon → the status bar shows the connection error; the rest of the UI is still navigable.

### Screens

| Screen | Open with |
|---|---|
| **Dashboard** | default on launch |
| **Settings** | `2` or `:settings` |
| **Secrets** | `:secrets` |
| **Service** | `4` or `:service` |
| **Watch editor** | `e` / `n` / `:watch edit <name>` / `:watch new` |
| **Project excludes** | `p` / `:project excludes` |
| **Help** | `?` / `F1` / `:help` |

### Dashboard keyboard shortcuts

| Key | Action |
|---|---|
| `r` | Trigger run for selected watch |
| `a` | Approve selected awaiting-approval run |
| `s` | Skip selected awaiting-approval run |
| `d` | Delete selected run |
| `R` | Refresh watches + runs from daemon |
| `n` | New watch (opens watch editor) |
| `e` | Edit selected watch |
| `p` | Edit project excludes for selected watch |
| `q` | Quit |
| `?` / `F1` | Open help screen |

### Commands (colon bar)

Press `:` (or `M-x`) to open the command bar at the bottom of the screen.
Tab-completes command names and argument values (watch names, run IDs, theme names).

```
:watch run <name>        trigger a run
:watch new               open the watch editor (new watch)
:watch edit [name]       open the watch editor (existing watch)
:watch delete <name>     delete a watch from config
:run approve <id>        approve a run
:run skip <id>           skip a run
:run delete <id>         delete a run
:theme <name>            switch theme immediately
:settings                open settings screen
:secrets                 open secrets screen
:service                 open service screen
:help [query]            open help screen (optional filter)
:quit                    quit
```

### Command palette (`ctrl+p`)

Press `ctrl+p` to open a fuzzy-search overlay over all available commands.
Start typing any part of a command name to narrow the list; Enter runs it.
For commands that require arguments (e.g. `watch run <name>`), the palette
opens the command with the required argument prompt in the command bar.

### Emacs-style chords

Two-key chord sequences for power users:

| Chord | Action |
|---|---|
| `C-x C-w` | Edit selected watch |
| `C-x C-n` | New watch |
| `C-x C-d` | Delete selected watch |
| `C-x C-p` | Project excludes |
| `C-x C-r` | Refresh |
| `C-x C-c` | Quit |
| `C-c C-r` | Trigger run |
| `C-c C-a` | Approve run |
| `C-c C-k` | Skip run |
| `C-c C-d` | Delete run |
| `C-c C-t` | Cycle theme |
| `C-g` | Cancel pending chord |

### Themes

Built-in themes: `textual-dark` (default), `textual-light`, `monokai`, `dracula`,
`nord`, `gruvbox`, `solarized-light`, `tokyo-night`.

Switch with `:theme <name>`, `C-c C-t` (cycle), or via the Settings screen.
The chosen theme is persisted to `~/.config/driftwatch/driftwatch.toml` under `[global.tui]`.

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
| GET      | `/api/triggers`                   | list pending device/network trigger events   |
| DELETE   | `/api/triggers/{watch}`           | dismiss pending triggers for a watch         |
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
  cli.py               # Typer CLI (drift service, drift secrets, …)
  daemon.py            # lifecycle + uvicorn + DeviceMonitor wiring
  config.py            # TOML loader, watch model, excludes_file support
  service.py           # OS service manager (systemd / launchd)
  api/app.py           # FastAPI routes + SSE  (/api/triggers included)
  engine/
    backends/
      base.py          # SyncBackend protocol, Progress, BackendError
      rclone.py        # rclone subprocess + JSON-log parser
      rsync.py         # rsync subprocess + itemize-changes parser
    monitor/
      __init__.py      # DeviceMonitor facade (debounce, idle-guard)
      base.py          # MonitorBackend protocol, DeviceEvent
      linux.py         # pyudev (udev/Netlink) + dbus-next (NetworkManager)
      macos.py         # IOKit DiskArbitration + SystemConfiguration
      null.py          # no-op fallback
    notify/
      __init__.py      # get_notifier() factory
      base.py          # Notifier protocol, Urgency type
      desktop.py       # osascript / terminal-notifier / notify-send
      log.py           # log line notifier
      null.py          # silent no-op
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
    app.py             # Textual app — entry point, global key routing, chord dispatch
    api_client.py      # async HTTP client (shared pool + SSE streaming)
    state.py           # AppState shared across screens
    theme.py           # theme apply/cycle/save helpers
    config_io.py       # read/write driftwatch.toml from TUI
    discovery.py       # scan for .driftwatch.toml project files
    chords/
      recognizer.py    # two-key chord state machine
      defaults.py      # DEFAULT_CHORD_MAP
    commands/
      base.py          # Command, CommandArg, CommandResult dataclasses
      registry.py      # CommandRegistry singleton (REGISTRY)
      builtins.py      # all built-in :commands registered at import time
      parser.py        # tokenizer for the colon command bar
      palette_provider.py  # Textual CommandPalette provider (ctrl+p)
    screens/
      dashboard.py     # main screen — watches, runs, live progress, SSE
      watch_edit.py    # watch editor (create / modify)
      project_excludes.py  # per-project .driftwatch.toml excludes editor
      settings.py      # global daemon settings + theme picker
      secrets.py       # OS keyring secrets management
      service.py       # systemd / launchd service control
      help.py          # live help screen (auto-generated from registry + chords)
    widgets/
      command_bar.py   # colon command input with tab-completion
  web/                 # dashboard (vanilla HTML + JS)
packaging/
  services/
    linux/driftwatch.user.service          # systemd user unit template
    macos/dev.driftwatch.daemon.user.plist # launchd LaunchAgent template
    validate.sh                            # smoke-test script
```

## Roadmap

- Snapshot-consistent reads (APFS, btrfs, ZFS)
- Retention engine with declarative keep policies
- `bisync` mode for bidirectional folders
- Restore workflow (`drift restore <watch> --at <timestamp>`)
- Prometheus `/metrics` endpoint
- Packaged SvelteKit dashboard with history charts
- Remote notifications (ntfy, Slack) as pluggable notifier backends

## License

MIT.
