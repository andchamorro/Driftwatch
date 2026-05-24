"""OS service manager integration for the Driftwatch daemon.

Manages the user-scoped service unit on Linux (systemd) and macOS (launchd).
System-scope units are intentionally out of scope — user-scope is sufficient
for a personal sync tool and avoids requiring root.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

from . import CONFIG_PATH, DATA_DIR, LOG_PATH

_PACKAGING_DIR = Path(__file__).resolve().parent.parent.parent / "packaging" / "services"

# ── Linux ──────────────────────────────────────────────────────────────────

_LINUX_UNIT_SRC = _PACKAGING_DIR / "linux" / "driftwatch.user.service"
_LINUX_UNIT_DST = Path.home() / ".config" / "systemd" / "user" / "driftwatch.service"
_LINUX_SERVICE_NAME = "driftwatch"


class _LinuxService:
    def install(self, *, force: bool = False) -> None:
        if not _LINUX_UNIT_SRC.exists():
            raise RuntimeError(f"template not found: {_LINUX_UNIT_SRC}")

        drift_bin = shutil.which("drift") or str(Path.home() / ".local" / "bin" / "drift")
        content = _LINUX_UNIT_SRC.read_text()
        # The systemd %h macro handles $HOME expansion natively — no substitution needed.
        # Substitute the drift binary path in case it's installed somewhere unusual.
        content = content.replace(
            "ExecStart=%h/.local/bin/drift serve",
            f"ExecStart={drift_bin} serve",
        )

        _LINUX_UNIT_DST.parent.mkdir(parents=True, exist_ok=True)
        if _LINUX_UNIT_DST.exists() and not force:
            raise FileExistsError(
                f"{_LINUX_UNIT_DST} already exists. Use --force to overwrite."
            )
        _LINUX_UNIT_DST.write_text(content)
        print(f"Installed: {_LINUX_UNIT_DST}")
        _run("systemctl", "--user", "daemon-reload")
        print("Run `drift service enable` to start at login.")

    def uninstall(self) -> None:
        self.disable(quiet=True)
        if _LINUX_UNIT_DST.exists():
            _LINUX_UNIT_DST.unlink()
            print(f"Removed: {_LINUX_UNIT_DST}")
        _run("systemctl", "--user", "daemon-reload")

    def enable(self) -> None:
        _run("systemctl", "--user", "enable", "--now", _LINUX_SERVICE_NAME)

    def disable(self, quiet: bool = False) -> None:
        try:
            _run("systemctl", "--user", "disable", "--now", _LINUX_SERVICE_NAME)
        except subprocess.CalledProcessError:
            if not quiet:
                raise

    def start(self) -> None:
        _run("systemctl", "--user", "start", _LINUX_SERVICE_NAME)

    def stop(self) -> None:
        _run("systemctl", "--user", "stop", _LINUX_SERVICE_NAME)

    def restart(self) -> None:
        _run("systemctl", "--user", "restart", _LINUX_SERVICE_NAME)

    def status(self) -> None:
        subprocess.run(
            ["systemctl", "--user", "status", _LINUX_SERVICE_NAME, "--no-pager"],
            check=False,
        )

    def logs(self, *, follow: bool = False, lines: int = 50) -> None:
        cmd = ["journalctl", "--user", "-u", _LINUX_SERVICE_NAME, f"-n{lines}", "--no-pager"]
        if follow:
            cmd.append("-f")
        subprocess.run(cmd, check=False)


# ── macOS ──────────────────────────────────────────────────────────────────

_MACOS_PLIST_SRC = _PACKAGING_DIR / "macos" / "dev.driftwatch.daemon.user.plist"
_MACOS_PLIST_DST = Path.home() / "Library" / "LaunchAgents" / "dev.driftwatch.daemon.plist"
_MACOS_LABEL = "dev.driftwatch.daemon"


def _macos_domain() -> str:
    import os
    return f"gui/{os.getuid()}"


class _MacService:
    def install(self, *, force: bool = False) -> None:
        if not _MACOS_PLIST_SRC.exists():
            raise RuntimeError(f"template not found: {_MACOS_PLIST_SRC}")

        import os
        username = os.environ.get("USER", Path.home().name)
        home = str(Path.home())
        drift_bin = shutil.which("drift") or str(Path.home() / ".local" / "bin" / "drift")
        log_path = str(LOG_PATH)

        content = _MACOS_PLIST_SRC.read_text()
        content = content.replace("/Users/USERNAME/.local/bin/drift", drift_bin)
        content = content.replace("/Users/USERNAME/.config/driftwatch/driftwatch.toml",
                                  str(CONFIG_PATH))
        content = content.replace("/Users/USERNAME/.local/share/driftwatch/driftwatch.log",
                                  log_path)
        content = content.replace("/Users/USERNAME/.local/bin", str(Path.home() / ".local" / "bin"))
        content = content.replace("/Users/USERNAME", home)

        _MACOS_PLIST_DST.parent.mkdir(parents=True, exist_ok=True)
        if _MACOS_PLIST_DST.exists() and not force:
            raise FileExistsError(
                f"{_MACOS_PLIST_DST} already exists. Use --force to overwrite."
            )
        _MACOS_PLIST_DST.write_text(content)
        print(f"Installed: {_MACOS_PLIST_DST}")
        print("Run `drift service enable` to load at login.")

    def uninstall(self) -> None:
        self.disable(quiet=True)
        if _MACOS_PLIST_DST.exists():
            _MACOS_PLIST_DST.unlink()
            print(f"Removed: {_MACOS_PLIST_DST}")

    def enable(self) -> None:
        _run("launchctl", "bootstrap", _macos_domain(), str(_MACOS_PLIST_DST))
        print(f"Loaded: {_MACOS_LABEL}")

    def disable(self, quiet: bool = False) -> None:
        try:
            _run("launchctl", "bootout", _macos_domain(), str(_MACOS_PLIST_DST))
        except subprocess.CalledProcessError:
            if not quiet:
                raise

    def start(self) -> None:
        _run("launchctl", "kickstart", f"{_macos_domain()}/{_MACOS_LABEL}")

    def stop(self) -> None:
        _run("launchctl", "kill", "SIGTERM", f"{_macos_domain()}/{_MACOS_LABEL}")

    def restart(self) -> None:
        _run("launchctl", "kickstart", "-k", f"{_macos_domain()}/{_MACOS_LABEL}")

    def status(self) -> None:
        subprocess.run(
            ["launchctl", "print", f"{_macos_domain()}/{_MACOS_LABEL}"],
            check=False,
        )

    def logs(self, *, follow: bool = False, lines: int = 50) -> None:
        LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
        if follow:
            subprocess.run(["tail", "-f", str(LOG_PATH)], check=False)
        else:
            subprocess.run(["tail", f"-n{lines}", str(LOG_PATH)], check=False)


# ── Factory ────────────────────────────────────────────────────────────────

def get_service_manager():
    """Return the appropriate service manager for the current OS."""
    if sys.platform.startswith("linux"):
        return _LinuxService()
    if sys.platform == "darwin":
        return _MacService()
    raise RuntimeError(
        f"Service manager integration is not supported on {sys.platform}. "
        "Run the daemon manually with: drift serve"
    )


# ── Helpers ────────────────────────────────────────────────────────────────

def _run(*cmd: str) -> None:
    subprocess.run(list(cmd), check=True)
