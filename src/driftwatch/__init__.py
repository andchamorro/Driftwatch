"""Driftwatch — a plan-then-apply personal sync orchestrator built on rclone."""

from pathlib import Path

__version__ = "0.1.0"

CONFIG_DIR = Path.home() / ".config" / "driftwatch"
DATA_DIR = Path.home() / ".local" / "share" / "driftwatch"
CONFIG_PATH = CONFIG_DIR / "driftwatch.toml"
DB_PATH = DATA_DIR / "driftwatch.db"
PID_PATH = DATA_DIR / "driftwatch.pid"
LOG_PATH = DATA_DIR / "driftwatch.log"
BACKUP_DIR = CONFIG_DIR / "backups"
HOOKS_PATH = CONFIG_DIR / "hooks.toml"
