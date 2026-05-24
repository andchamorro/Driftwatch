"""The `drift` CLI.

Commands:
  drift init                  create config file at ~/.config/driftwatch/driftwatch.toml
  drift serve                 run the daemon (API + scheduler) in the foreground
  drift daemon                run the daemon detached in the background
  drift stop                  gracefully stop a background daemon
  drift reset [--config F]    reload config (optionally installing a new one)
  drift watches               list watches from config
  drift run <name>            trigger a one-off run
  drift runs [--watch] [-n]   list recent runs
  drift approve <run_id>      approve a run that is awaiting approval
  drift skip <run_id>         skip a run that is awaiting approval
  drift events                tail the live event stream

The CLI talks to the daemon over its HTTP API for mutating commands.
`drift init`, `drift serve`, and `drift daemon` work without a running daemon.
"""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import httpx
import typer
from rich.console import Console
from rich.table import Table

from . import BACKUP_DIR, CONFIG_DIR, CONFIG_PATH, LOG_PATH, PID_PATH
from .config import CONFIG_TEMPLATE, Config, ConfigError, backup_config, latest_backup

app = typer.Typer(help="Driftwatch — plan-then-apply folder sync built on rclone.")
console = Console()


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _api_base(host: str | None, port: int | None) -> str:
    if host and port:
        return f"http://{host}:{port}"
    try:
        cfg = Config.load(CONFIG_PATH)
        return f"http://{cfg.globals.api_host}:{cfg.globals.api_port}"
    except Exception:
        return "http://127.0.0.1:7733"


def _api(method: str, path: str, *, host=None, port=None, **kwargs) -> dict:
    url = _api_base(host, port) + path
    headers = kwargs.pop("headers", {})
    try:
        cfg = Config.load(CONFIG_PATH)
        if cfg.globals.api_token:
            headers["Authorization"] = f"Bearer {cfg.globals.api_token}"
    except Exception:
        pass
    try:
        with httpx.Client(timeout=10.0) as c:
            r = c.request(method, url, headers=headers, **kwargs)
    except httpx.HTTPError as exc:
        console.print(f"[red]API unreachable at {url}: {exc}[/red]")
        raise typer.Exit(1) from None
    if r.status_code >= 400:
        console.print(f"[red]{r.status_code}: {r.text}[/red]")
        raise typer.Exit(1)
    try:
        return r.json()
    except Exception:
        return {}


def _read_pid() -> int | None:
    try:
        return int(PID_PATH.read_text().strip())
    except Exception:
        return None


def _is_running(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except (ProcessLookupError, PermissionError, OSError):
        return False


# ---------------------------------------------------------------------------
# init
# ---------------------------------------------------------------------------

@app.command()
def init(force: bool = typer.Option(False, "--force", help="overwrite existing config")) -> None:
    """Create a starter config file if one does not yet exist."""
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    if CONFIG_PATH.exists() and not force:
        console.print(f"[yellow]Config already exists at {CONFIG_PATH}[/yellow]")
        raise typer.Exit(0)
    CONFIG_PATH.write_text(CONFIG_TEMPLATE)
    console.print(f"[green]Wrote starter config to {CONFIG_PATH}[/green]")
    console.print("Edit it, then run [bold]drift serve[/bold].")


# ---------------------------------------------------------------------------
# serve  (foreground)
# ---------------------------------------------------------------------------

@app.command()
def serve(
    config: Path = typer.Option(CONFIG_PATH, "--config", "-c", help="path to config file"),  # noqa: B008
) -> None:
    """Run the Driftwatch daemon in the foreground."""
    from .daemon import Daemon, setup_logging

    if not config.exists():
        console.print(f"[red]No config at {config}. Run `drift init` first.[/red]")
        raise typer.Exit(1)

    setup_logging()
    # Guard against duplicate instances when run by a service manager that doesn't
    # enforce uniqueness itself (e.g. running `drift serve` twice manually).
    existing = _read_pid()
    if existing is not None and _is_running(existing):
        console.print(f"[red]Daemon already running (PID {existing}). Use `drift stop` first.[/red]")
        raise typer.Exit(1)
    daemon = Daemon(config_path=config)
    console.print(
        f"[green]Driftwatch listening on "
        f"http://{daemon.current_config().globals.api_host}"
        f":{daemon.current_config().globals.api_port}[/green]"
    )
    daemon.serve()


# ---------------------------------------------------------------------------
# daemon  (background)
# ---------------------------------------------------------------------------

@app.command()
def daemon(
    config: Path = typer.Option(CONFIG_PATH, "--config", "-c", help="path to config file"),  # noqa: B008
    log_file: Path = typer.Option(LOG_PATH, "--log-file", "-l", help="log output path"),  # noqa: B008
) -> None:
    """Start the Driftwatch daemon in the background."""
    if not config.exists():
        console.print(f"[red]No config at {config}. Run `drift init` first.[/red]")
        raise typer.Exit(1)

    # Reject duplicate instances unless the old one is already dead
    existing_pid = _read_pid()
    if existing_pid is not None and _is_running(existing_pid):
        console.print(
            f"[yellow]Daemon is already running (PID {existing_pid}). "
            "Use `drift stop` first.[/yellow]"
        )
        raise typer.Exit(1)

    log_file.parent.mkdir(parents=True, exist_ok=True)
    PID_PATH.parent.mkdir(parents=True, exist_ok=True)

    with open(log_file, "a") as lf:
        proc = subprocess.Popen(
            [sys.executable, "-m", "driftwatch", "serve", "--config", str(config)],
            stdout=lf,
            stderr=lf,
            start_new_session=True,
            close_fds=True,
        )

    # Give the child a moment to start, then verify it's alive
    time.sleep(0.3)
    if proc.poll() is not None:
        console.print(f"[red]Daemon exited immediately (exit code {proc.returncode}). "
                      f"Check logs: {log_file}[/red]")
        raise typer.Exit(1)

    console.print(f"[green]Daemon started (PID {proc.pid}).[/green]")
    console.print(f"  Config : {config}")
    console.print(f"  Logs   : {log_file}")
    console.print("  Stop   : drift stop")


# ---------------------------------------------------------------------------
# stop
# ---------------------------------------------------------------------------

_STOP_TIMEOUT = 30  # seconds to wait for graceful shutdown


@app.command()
def stop() -> None:
    """Gracefully stop a running Driftwatch daemon."""
    pid = _read_pid()
    if pid is None:
        console.print("[yellow]No PID file found — daemon does not appear to be running.[/yellow]")
        raise typer.Exit(1)

    if not _is_running(pid):
        console.print(f"[yellow]Stale PID file (PID {pid} is not running). Cleaning up.[/yellow]")
        PID_PATH.unlink(missing_ok=True)
        raise typer.Exit(1)

    console.print(f"Sending SIGTERM to daemon (PID {pid})…")
    try:
        os.kill(pid, signal.SIGTERM)
    except ProcessLookupError:
        console.print("[yellow]Process vanished before SIGTERM was sent.[/yellow]")
        PID_PATH.unlink(missing_ok=True)
        raise typer.Exit(0) from None

    # Wait for graceful shutdown
    deadline = time.monotonic() + _STOP_TIMEOUT
    while time.monotonic() < deadline:
        if not _is_running(pid):
            console.print(f"[green]Daemon (PID {pid}) stopped.[/green]")
            PID_PATH.unlink(missing_ok=True)
            raise typer.Exit(0)
        time.sleep(0.5)

    # Timed out — escalate to SIGKILL
    console.print(
        f"[yellow]Daemon did not stop after {_STOP_TIMEOUT}s. Sending SIGKILL.[/yellow]"
    )
    try:
        os.kill(pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    PID_PATH.unlink(missing_ok=True)
    console.print("[green]Daemon killed.[/green]")


# ---------------------------------------------------------------------------
# reset
# ---------------------------------------------------------------------------

@app.command()
def reset(
    config_file: Path | None = typer.Option(  # noqa: B008
        None, "--config", "-c",
        help="New config to install. Omit to reload the current config in-place.",
    ),
    rollback: bool = typer.Option(  # noqa: B008
        False, "--rollback",
        help="Restore the most recent config backup instead of installing a new one.",
    ),
) -> None:
    """Reload the daemon config, optionally installing a new or rolled-back config.

    When --config is given the new file is validated first; if validation fails
    the current config is left untouched and the daemon keeps running. On
    success the current config is backed up before the new one is installed.

    When --rollback is given the most recent timestamped backup is restored.

    With no options a reload signal is sent to the running daemon so it re-reads
    the existing config file.
    """
    if rollback and config_file:
        console.print("[red]Error: --rollback and --config are mutually exclusive.[/red]")
        raise typer.Exit(1)

    if rollback:
        _reset_rollback()
        return

    if config_file:
        _reset_install(config_file)
        return

    # No args: just signal the daemon to reload
    _signal_reload()


def _signal_reload() -> None:
    """Send SIGHUP (or a best-effort equivalent) to the running daemon."""
    if not hasattr(signal, "SIGHUP"):
        console.print(
            "[yellow]SIGHUP not available on this platform. "
            "Edit the config file to trigger an auto-reload.[/yellow]"
        )
        raise typer.Exit(1)

    pid = _read_pid()
    if pid is None:
        console.print("[yellow]No running daemon found (no PID file).[/yellow]")
        raise typer.Exit(1)

    if not _is_running(pid):
        console.print(f"[yellow]Stale PID file — PID {pid} is not running.[/yellow]")
        raise typer.Exit(1)

    os.kill(pid, signal.SIGHUP)
    console.print(f"[green]Reload signal sent to daemon (PID {pid}).[/green]")


def _reset_install(new_config: Path) -> None:
    """Validate, backup, and install a new config; daemon picks it up automatically."""
    if not new_config.exists():
        console.print(f"[red]Error: {new_config} does not exist.[/red]")
        raise typer.Exit(1)

    # --- Validate ---
    try:
        Config.load(new_config)
    except ConfigError as exc:
        console.print(f"[red]Error: config validation failed:[/red] {exc}")
        raise typer.Exit(1) from None
    except Exception as exc:
        console.print(f"[red]Error: could not parse config:[/red] {exc}")
        raise typer.Exit(1) from None

    # --- Backup current ---
    if CONFIG_PATH.exists():
        try:
            backed_up = backup_config(CONFIG_PATH)
            console.print(f"[dim]Backed up current config → {backed_up}[/dim]")
        except Exception as exc:
            console.print(f"[yellow]Warning: could not create backup: {exc}[/yellow]")

    # --- Install ---
    import shutil
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    shutil.copy2(new_config, CONFIG_PATH)
    console.print(f"[green]Installed new config from {new_config}.[/green]")
    console.print("[dim]The daemon will reload automatically (config file watcher).[/dim]")


def _reset_rollback() -> None:
    """Restore the most recently backed-up config and signal the daemon to reload."""
    backup = latest_backup(BACKUP_DIR)
    if backup is None:
        console.print("[yellow]No config backups found.[/yellow]")
        raise typer.Exit(1)

    # Validate the backup (should always pass, but be safe)
    try:
        Config.load(backup)
    except Exception as exc:
        console.print(f"[red]Backup {backup} failed validation: {exc}[/red]")
        raise typer.Exit(1) from None

    import shutil
    shutil.copy2(backup, CONFIG_PATH)
    console.print(f"[green]Rolled back config from {backup}.[/green]")
    console.print("[dim]The daemon will reload automatically (config file watcher).[/dim]")


# ---------------------------------------------------------------------------
# tui
# ---------------------------------------------------------------------------

@app.command()
def tui(
    host: str | None = typer.Option(None, help="daemon host"),
    port: int | None = typer.Option(None, help="daemon port"),
) -> None:
    """Open the interactive terminal dashboard (requires a running daemon)."""
    from .tui.app import DriftwatchTUI
    DriftwatchTUI(host=host, port=port).run()


# ---------------------------------------------------------------------------
# watches
# ---------------------------------------------------------------------------

@app.command()
def watches() -> None:
    """List watches (reads config directly; does not require a daemon)."""
    if not CONFIG_PATH.exists():
        console.print(f"[red]No config at {CONFIG_PATH}.[/red]")
        raise typer.Exit(1)
    cfg = Config.load(CONFIG_PATH)
    t = Table(title="Watches")
    t.add_column("Name")
    t.add_column("Source")
    t.add_column("Destination")
    t.add_column("Mode")
    t.add_column("Interval")
    t.add_column("Threshold")
    for name, w in cfg.watches.items():
        t.add_row(
            name,
            str(w.source),
            w.destination,
            w.mode,
            str(w.interval) if w.interval else "manual",
            str(w.rules.threshold_bytes) if w.rules.threshold_bytes else "—",
        )
    console.print(t)


# ---------------------------------------------------------------------------
# run
# ---------------------------------------------------------------------------

@app.command()
def run(
    name: str = typer.Argument(..., help="watch name"),
    host: str | None = typer.Option(None), port: int | None = typer.Option(None),
) -> None:
    """Trigger a one-off run via the daemon."""
    resp = _api("POST", f"/api/watches/{name}/run", host=host, port=port, json={"trigger": "cli"})
    console.print(f"[green]Triggered:[/green] {resp}")


# ---------------------------------------------------------------------------
# runs
# ---------------------------------------------------------------------------

@app.command()
def runs(
    watch: str | None = typer.Option(None, help="filter by watch name"),
    limit: int = typer.Option(20, "-n", "--limit"),
    host: str | None = typer.Option(None), port: int | None = typer.Option(None),
) -> None:
    """List recent runs."""
    params = {"limit": str(limit)}
    if watch:
        params["watch"] = watch
    data = _api("GET", "/api/runs?" + "&".join(f"{k}={v}" for k, v in params.items()),
                host=host, port=port)
    t = Table(title="Recent runs")
    t.add_column("ID", justify="right")
    t.add_column("Watch")
    t.add_column("Phase")
    t.add_column("Planned", justify="right")
    t.add_column("Started")
    for r in data:
        t.add_row(
            str(r["id"]), r["watch"], r["phase"],
            str(r["planned_bytes"]),
            r["started_at"],
        )
    console.print(t)


# ---------------------------------------------------------------------------
# approve / skip
# ---------------------------------------------------------------------------

@app.command()
def approve(
    run_id: int = typer.Argument(...),
    host: str | None = typer.Option(None), port: int | None = typer.Option(None),
) -> None:
    """Approve an awaiting run."""
    _api("POST", f"/api/runs/{run_id}/approve", host=host, port=port, json={})
    console.print(f"[green]Run {run_id} approved.[/green]")


@app.command()
def skip(
    run_id: int = typer.Argument(...),
    host: str | None = typer.Option(None), port: int | None = typer.Option(None),
) -> None:
    """Skip an awaiting run."""
    _api("POST", f"/api/runs/{run_id}/skip", host=host, port=port, json={})
    console.print(f"[yellow]Run {run_id} skipped.[/yellow]")


# ---------------------------------------------------------------------------
# events
# ---------------------------------------------------------------------------

@app.command()
def events(
    host: str | None = typer.Option(None), port: int | None = typer.Option(None),
) -> None:
    """Tail the live event stream (Ctrl-C to stop)."""
    url = _api_base(host, port) + "/api/events"
    try:
        with httpx.stream("GET", url, timeout=None) as r:
            for line in r.iter_lines():
                if line.startswith("data:"):
                    payload = line[5:].strip()
                    try:
                        console.print_json(data=json.loads(payload))
                    except json.JSONDecodeError:
                        console.print(payload)
    except KeyboardInterrupt:
        pass
    except httpx.HTTPError as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(1) from None


# ---------------------------------------------------------------------------
# version
# ---------------------------------------------------------------------------

@app.command()
def version() -> None:
    from . import __version__
    console.print(f"Driftwatch {__version__}")


# ---------------------------------------------------------------------------
# service
# ---------------------------------------------------------------------------

service_app = typer.Typer(help="Manage the Driftwatch daemon as an OS service.")
app.add_typer(service_app, name="service")


def _svc():
    from .service import get_service_manager
    try:
        return get_service_manager()
    except RuntimeError as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(1) from None


@service_app.command("install")
def service_install(
    force: bool = typer.Option(False, "--force", help="overwrite existing unit"),
) -> None:
    """Install the service unit file (does not start the daemon)."""
    try:
        _svc().install(force=force)
    except FileExistsError as exc:
        console.print(f"[yellow]{exc}[/yellow]")
        raise typer.Exit(1) from None


@service_app.command("uninstall")
def service_uninstall() -> None:
    """Disable and remove the service unit file."""
    _svc().uninstall()


@service_app.command("enable")
def service_enable() -> None:
    """Enable and start the daemon at login."""
    _svc().enable()


@service_app.command("disable")
def service_disable() -> None:
    """Stop and disable the daemon from starting at login."""
    _svc().disable()


@service_app.command("start")
def service_start() -> None:
    """Start the daemon via the service manager."""
    _svc().start()


@service_app.command("stop")
def service_stop() -> None:
    """Stop the daemon via the service manager."""
    _svc().stop()


@service_app.command("restart")
def service_restart() -> None:
    """Restart the daemon via the service manager."""
    _svc().restart()


@service_app.command("status")
def service_status() -> None:
    """Show daemon service status."""
    _svc().status()


@service_app.command("logs")
def service_logs(
    follow: bool = typer.Option(False, "--follow", "-f", help="tail -f the log"),
    lines: int = typer.Option(50, "--lines", "-n", help="number of lines to show"),
) -> None:
    """Show daemon logs."""
    _svc().logs(follow=follow, lines=lines)


# ---------------------------------------------------------------------------
# secrets
# ---------------------------------------------------------------------------

secrets_app = typer.Typer(help="Manage Driftwatch secrets in the OS keyring.")
app.add_typer(secrets_app, name="secrets")

_KNOWN_KEYS = ["api_token"]
_KEYRING_SERVICE = "driftwatch"


def _keyring():
    try:
        import keyring
        return keyring
    except ImportError:
        console.print(
            "[red]The 'keyring' package is not installed. "
            "Run: pip install keyring[/red]"
        )
        raise typer.Exit(1) from None


@secrets_app.command("set")
def secrets_set(
    key: str = typer.Argument(..., help="secret key, e.g. api_token"),
) -> None:
    """Store a secret in the OS keyring (prompted; no echo)."""
    import getpass
    kr = _keyring()
    value = getpass.getpass(f"{key}: ")
    if not value:
        console.print("[yellow]Empty value not stored.[/yellow]")
        raise typer.Exit(1)
    kr.set_password(_KEYRING_SERVICE, key, value)
    console.print(f"[green]Stored {key!r} in keyring.[/green]")
    if key == "api_token":
        console.print(
            "[dim]If you had api_token in driftwatch.toml, remove that line "
            "— the TOML value overrides the keyring.[/dim]"
        )


@secrets_app.command("get")
def secrets_get(
    key: str = typer.Argument(..., help="secret key to retrieve"),
) -> None:
    """Print a stored secret (to stdout; be careful in shared terminals)."""
    kr = _keyring()
    value = kr.get_password(_KEYRING_SERVICE, key)
    if value is None:
        console.print(f"[yellow]{key!r} is not set in the keyring.[/yellow]")
        raise typer.Exit(1)
    console.print(value)


@secrets_app.command("delete")
def secrets_delete(
    key: str = typer.Argument(..., help="secret key to remove"),
) -> None:
    """Remove a secret from the OS keyring."""
    kr = _keyring()
    try:
        kr.delete_password(_KEYRING_SERVICE, key)
        console.print(f"[green]Deleted {key!r} from keyring.[/green]")
    except Exception:
        console.print(f"[yellow]{key!r} was not found in the keyring.[/yellow]")


@secrets_app.command("list")
def secrets_list() -> None:
    """List known secret keys and whether they are present in the keyring."""
    kr = _keyring()
    t = Table(title="Driftwatch secrets")
    t.add_column("Key")
    t.add_column("Status")
    for key in _KNOWN_KEYS:
        present = kr.get_password(_KEYRING_SERVICE, key) is not None
        t.add_row(key, "[green]set[/green]" if present else "[dim]not set[/dim]")
    console.print(t)


def main() -> None:  # pragma: no cover
    app()


if __name__ == "__main__":  # pragma: no cover
    sys.exit(app())
