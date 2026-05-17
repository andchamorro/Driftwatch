"""The `drift` CLI.

Commands:
  drift init                  create config file at ~/.config/driftwatch/driftwatch.toml
  drift serve                 run the daemon (API + scheduler) in the foreground
  drift watches               list watches from config
  drift run <name>            trigger a one-off run
  drift runs [--watch] [-n]   list recent runs
  drift approve <run_id>      approve a run that is awaiting approval
  drift skip <run_id>         skip a run that is awaiting approval
  drift events                tail the live event stream

The CLI talks to the daemon over its HTTP API for mutating commands.
`drift init` and `drift serve` work without a running daemon.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import httpx
import typer
from rich.console import Console
from rich.table import Table

from . import CONFIG_DIR, CONFIG_PATH
from .config import CONFIG_TEMPLATE, Config

app = typer.Typer(help="Driftwatch — plan-then-apply folder sync built on rclone.")
console = Console()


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


# ------------------------------------------------------------------ init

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


# ----------------------------------------------------------------- serve

@app.command()
def serve(
    config: Path = typer.Option(CONFIG_PATH, "--config", "-c", help="path to config file"),  # noqa: B008
) -> None:
    """Run the Driftwatch daemon in the foreground."""
    from .daemon import Daemon

    if not config.exists():
        console.print(f"[red]No config at {config}. Run `drift init` first.[/red]")
        raise typer.Exit(1)
    daemon = Daemon(config_path=config)
    console.print(f"[green]Driftwatch listening on http://{daemon.current_config().globals.api_host}:{daemon.current_config().globals.api_port}[/green]")
    daemon.serve()


# -------------------------------------------------------------- watches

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


# ------------------------------------------------------------------ run

@app.command()
def run(
    name: str = typer.Argument(..., help="watch name"),
    host: str | None = typer.Option(None), port: int | None = typer.Option(None),
) -> None:
    """Trigger a one-off run via the daemon."""
    resp = _api("POST", f"/api/watches/{name}/run", host=host, port=port, json={"trigger": "cli"})
    console.print(f"[green]Triggered:[/green] {resp}")


# ----------------------------------------------------------------- runs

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


# -------------------------------------------------------------- approve

@app.command()
def approve(
    run_id: int = typer.Argument(...),
    host: str | None = typer.Option(None), port: int | None = typer.Option(None),
) -> None:
    """Approve an awaiting run."""
    _api("POST", f"/api/runs/{run_id}/approve", host=host, port=port)
    console.print(f"[green]Run {run_id} approved.[/green]")


@app.command()
def skip(
    run_id: int = typer.Argument(...),
    host: str | None = typer.Option(None), port: int | None = typer.Option(None),
) -> None:
    """Skip an awaiting run."""
    _api("POST", f"/api/runs/{run_id}/skip", host=host, port=port)
    console.print(f"[yellow]Run {run_id} skipped.[/yellow]")


# -------------------------------------------------------------- events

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


# -------------------------------------------------------------- version

@app.command()
def version() -> None:
    from . import __version__
    console.print(f"Driftwatch {__version__}")


def main() -> None:  # pragma: no cover
    app()


if __name__ == "__main__":  # pragma: no cover
    sys.exit(app())
