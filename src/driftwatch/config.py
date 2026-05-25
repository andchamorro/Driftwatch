"""Configuration loading.

Config lives in a single TOML file (default: ~/.config/driftwatch/driftwatch.toml).
Each [watches.<name>] section defines one watch. The [global] section holds
daemon-wide defaults. Rules are currently a minimal inline dict per watch; the
DSL can be enriched later without changing this API.
"""

from __future__ import annotations

import re
import shutil
import tomllib
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

from . import BACKUP_DIR, CONFIG_DIR

_SIZE_UNITS = {"B": 0, "K": 10, "M": 20, "G": 30, "T": 40}
_SIZE_RE = re.compile(r"^\s*(?P<num>\d+(?:\.\d+)?)\s*(?P<unit>[KMGT]?)B?\s*$", re.I)
_INTERVAL_RE = re.compile(
    r"^\s*(?:(?P<d>\d+)\s*d(?:ays?)?)?\s*"
    r"(?:(?P<h>\d+)\s*h(?:ours?)?)?\s*"
    r"(?:(?P<m>\d+)\s*m(?:in(?:utes?)?)?)?\s*$",
    re.I,
)

# "mirror" was the original name for "sync". Keep it as an alias to avoid
# breaking existing configs.
VALID_MODES = {"sync", "mirror", "copy", "archive", "versioned"}

VALID_BACKENDS = {"rclone", "rsync"}

# Modes that require rclone-specific features (--backup-dir) and therefore
# cannot be used with the rsync backend.
_RCLONE_ONLY_MODES = {"archive", "versioned"}

# SSH rsync destinations must use an absolute path after the colon so they are
# unambiguous: "host:/abs/path" or "user@host:/abs/path".  Rclone-style remotes
# like "backup:home" (no leading slash) are therefore correctly rejected.
import re as _re
_RE_SSH_DEST = _re.compile(r"^([\w.\-]+@)?[\w.\-]+:/.+")


class ConfigError(ValueError):
    pass


def parse_size(text: str | int | None) -> int | None:
    if text is None:
        return None
    if isinstance(text, int):
        return text
    m = _SIZE_RE.match(text)
    if not m:
        raise ConfigError(f"invalid size: {text!r}")
    num = float(m.group("num"))
    unit = m.group("unit").upper() or "B"
    return int(num * (1 << _SIZE_UNITS[unit]))


def parse_interval(text: str | None) -> timedelta | None:
    if text is None:
        return None
    m = _INTERVAL_RE.match(text)
    if not m or not any(m.groupdict().values()):
        raise ConfigError(f"invalid interval: {text!r}")
    parts = {k: int(v or 0) for k, v in m.groupdict().items()}
    return timedelta(days=parts["d"], hours=parts["h"], minutes=parts["m"])


VALID_NOTIFY_BACKENDS = {"desktop", "log", "null"}

_DEBOUNCE_RE = re.compile(r"^\s*(?P<n>\d+)\s*(?P<u>s|m|h)?\s*$", re.I)


def _parse_debounce(text: str | int | None) -> int:
    """Parse a debounce string like '30s', '2m', '1h' or a bare integer (seconds)."""
    if text is None:
        return 30
    if isinstance(text, int):
        return max(1, text)
    m = _DEBOUNCE_RE.match(str(text))
    if not m:
        raise ConfigError(f"invalid debounce: {text!r} (expected e.g. '30s', '2m', '1h')")
    n = int(m.group("n"))
    unit = (m.group("u") or "s").lower()
    return n * {"s": 1, "m": 60, "h": 3600}[unit]


@dataclass
class TriggerConfig:
    """Opt-in device / network triggers for a watch.

    Triggers fire events that the daemon turns into desktop notifications
    and pending-trigger records visible in the TUI/web UI.
    """
    on_device_connect: str | None = None  # e.g. "uuid:1234-ABCD", "label:Photos"
    on_network: str | None = None         # e.g. "ssid:CorpWifi", "subnet:10.20.0.0/16"
    debounce_seconds: int = 30
    require_idle: bool = True             # suppress if the watch is already running
    notify: bool = True                   # send a desktop notification when triggered


@dataclass
class NotifyConfig:
    backend: str = "desktop"   # "desktop" | "log" | "null"


@dataclass
class Rules:
    """Auto-approval rules.

    Simple v1: a plan is auto-approved unless it exceeds `threshold_bytes`,
    or contains more than `max_deletes` deletions, or touches any path
    matching a `require_approval_glob` (evaluated by the rules engine).
    """

    threshold_bytes: int | None = None
    max_deletes: int | None = None
    require_approval_globs: list[str] = field(default_factory=list)


@dataclass
class Watch:
    name: str
    source: Path
    destination: str  # rclone remote spec or rsync local/SSH path
    mode: str = "archive"  # sync | copy | archive | versioned
    backend: str = "rclone"  # "rclone" | "rsync"
    interval: timedelta | None = None
    filters_file: Path | None = None
    bwlimit: str | None = None
    rules: Rules = field(default_factory=Rules)
    hooks: dict[str, str] = field(default_factory=dict)  # event -> shell command
    triggers: TriggerConfig | None = None
    extra_excludes: list[str] = field(default_factory=list)

    def __post_init__(self):
        if self.mode == "mirror":
            self.mode = "sync"
        if self.mode not in VALID_MODES:
            raise ConfigError(
                f"watch {self.name!r}: mode must be one of {sorted(VALID_MODES)}"
            )
        if self.backend not in VALID_BACKENDS:
            raise ConfigError(
                f"watch {self.name!r}: backend must be one of {sorted(VALID_BACKENDS)}"
            )
        if self.backend == "rsync":
            if self.mode in _RCLONE_ONLY_MODES:
                raise ConfigError(
                    f"watch {self.name!r}: mode {self.mode!r} requires the rclone backend "
                    f"(rsync does not support --backup-dir)"
                )
            dst = self.destination
            is_local = dst.startswith("/") or dst.startswith("~")
            is_ssh = _RE_SSH_DEST.match(dst) is not None
            if not is_local and not is_ssh:
                raise ConfigError(
                    f"watch {self.name!r}: rsync destination must be an absolute local path "
                    f"or SSH form (host:path, user@host:path); got {dst!r}"
                )


VALID_THEMES = frozenset({
    "textual-dark", "textual-light", "monokai", "dracula",
    "nord", "gruvbox", "solarized-light", "tokyo-night",
})


@dataclass
class TuiConfig:
    theme: str = "textual-dark"
    accent: str = "cyan"
    chord_timeout_ms: int = 1500
    command_history: int = 100
    show_chord_hint: bool = True


@dataclass
class GlobalConfig:
    rclone: str = "rclone"
    rsync: str | None = None   # path to rsync binary; None disables the rsync backend
    bwlimit: str | None = None
    api_host: str = "127.0.0.1"
    api_port: int = 7733
    api_token: str | None = None
    keep_all_days: int = 7
    keep_daily: int = 31
    notifications: NotifyConfig = field(default_factory=NotifyConfig)
    tui: TuiConfig = field(default_factory=TuiConfig)


@dataclass
class Config:
    path: Path
    globals: GlobalConfig
    watches: dict[str, Watch]

    @classmethod
    def load(cls, path: Path) -> Config:
        if not path.exists():
            raise ConfigError(f"config not found: {path}")
        with path.open("rb") as f:
            data = tomllib.load(f)
        globals_ = _load_globals(data.get("global", {}))
        watches_data = data.get("watches", {})
        if not isinstance(watches_data, dict):
            raise ConfigError("[watches] must be a table of tables")
        watches = {
            name: _load_watch(name, section, globals_)
            for name, section in watches_data.items()
        }
        # Ensure rsync binary is configured when any watch uses that backend.
        for name, w in watches.items():
            if w.backend == "rsync" and globals_.rsync is None:
                raise ConfigError(
                    f"watch {name!r}: backend = \"rsync\" requires [global] rsync = \"<path>\""
                )
        return cls(path=path, globals=globals_, watches=watches)


def _load_globals(data: dict) -> GlobalConfig:
    g = GlobalConfig()
    for k, v in data.items():
        if k == "notifications":
            if not isinstance(v, dict):
                raise ConfigError("[global].notifications must be a table")
            backend = v.get("backend", "desktop")
            if backend not in VALID_NOTIFY_BACKENDS:
                raise ConfigError(
                    f"[global].notifications.backend must be one of {sorted(VALID_NOTIFY_BACKENDS)}"
                )
            g.notifications = NotifyConfig(backend=backend)
        elif k == "tui":
            if not isinstance(v, dict):
                raise ConfigError("[global].tui must be a table")
            tui = TuiConfig()
            theme = v.get("theme", tui.theme)
            if theme not in VALID_THEMES:
                # Unknown theme — warn-and-default rather than error so configs
                # written with future Textual versions still load.
                theme = "textual-dark"
            tui.theme = theme
            tui.accent = str(v.get("accent", tui.accent))
            tui.chord_timeout_ms = int(v.get("chord_timeout_ms", tui.chord_timeout_ms))
            tui.command_history = int(v.get("command_history", tui.command_history))
            tui.show_chord_hint = bool(v.get("show_chord_hint", tui.show_chord_hint))
            g.tui = tui
        elif not hasattr(g, k):
            raise ConfigError(f"[global]: unknown key {k!r}")
        else:
            setattr(g, k, v)
    return g


def _load_watch(name: str, data: dict, globals_: GlobalConfig) -> Watch:
    try:
        source = Path(data["source"]).expanduser()
        destination = data["destination"]
    except KeyError as exc:
        raise ConfigError(f"watch {name!r}: missing {exc.args[0]!r}") from None

    rules_data = data.get("rules", {}) or {}
    rules = Rules(
        threshold_bytes=parse_size(rules_data.get("threshold")),
        max_deletes=rules_data.get("max_deletes"),
        require_approval_globs=list(rules_data.get("require_approval_globs", [])),
    )

    filters_file = data.get("filters_file")
    if filters_file is None:
        default = CONFIG_DIR / f"{name}.filters"
        filters_file = default if default.exists() else None
    else:
        filters_file = Path(filters_file).expanduser()

    triggers = _load_triggers(data.get("triggers"))

    return Watch(
        name=name,
        source=source,
        destination=destination,
        mode=data.get("mode", "archive"),
        backend=data.get("backend", "rclone"),
        interval=parse_interval(data.get("interval")),
        filters_file=filters_file,
        bwlimit=data.get("bwlimit", globals_.bwlimit),
        rules=rules,
        hooks=dict(data.get("hooks", {})),
        triggers=triggers,
        extra_excludes=_load_extra_excludes(data, source),
    )


def _load_extra_excludes(data: dict, source: Path) -> list[str]:
    """Merge inline extra_excludes with any patterns from an excludes_file."""
    inline = list(data.get("extra_excludes", []))
    excludes_file = data.get("excludes_file")
    if not excludes_file:
        return inline
    path = Path(excludes_file).expanduser()
    if not path.is_absolute():
        path = source / path
    if not path.exists():
        return inline
    try:
        import tomllib
    except ImportError:
        import tomli as tomllib  # type: ignore[no-redef]
    with path.open("rb") as fh:
        local = tomllib.load(fh)
    return inline + list(local.get("excludes", []))


def _load_triggers(data: dict | None) -> TriggerConfig | None:
    if not data:
        return None
    return TriggerConfig(
        on_device_connect=data.get("on_device_connect") or None,
        on_network=data.get("on_network") or None,
        debounce_seconds=_parse_debounce(data.get("debounce", 30)),
        require_idle=bool(data.get("require_idle", True)),
        notify=bool(data.get("notify", True)),
    )


def validate_watch_dict(name: str, data: dict, globals_: GlobalConfig | None = None) -> Watch:
    """Validate *data* as a [watches.<name>] table without disk I/O.

    Returns a fully-constructed Watch on success; raises ConfigError on failure.
    Used by the TUI watch editor for inline validation.
    """
    return _load_watch(name, data, globals_ or GlobalConfig())


PROJECT_CONFIG_NAME = ".driftwatch.toml"


def load_project_config(source: Path) -> dict:
    """Load the per-project .driftwatch.toml from *source* directory.

    Returns the parsed TOML dict, or an empty dict if the file is absent or
    unreadable.  Never raises — callers treat a missing project config as a
    no-op.
    """
    path = source / PROJECT_CONFIG_NAME
    if not path.exists():
        return {}
    try:
        with path.open("rb") as f:
            return tomllib.load(f)
    except Exception:
        return {}


def get_nested(data: dict, dotted_key: str) -> object:
    """Walk *dotted_key* (e.g. 'sync.exclude') into *data*.

    Returns the value at that key path, or ``None`` if any segment is missing
    or the traversal hits a non-dict node before the final key.
    """
    node: object = data
    for segment in dotted_key.split("."):
        if not isinstance(node, dict):
            return None
        node = node.get(segment)
    return node


def backup_config(config_path: Path, backup_dir: Path = BACKUP_DIR) -> Path:
    """Copy *config_path* into *backup_dir* with a timestamp suffix.

    Returns the path of the backup file. Creates *backup_dir* if needed.
    Raises *ConfigError* if *config_path* does not exist.
    """
    if not config_path.exists():
        raise ConfigError(f"config not found: {config_path}")
    backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    dest = backup_dir / f"{config_path.stem}-{stamp}{config_path.suffix}"
    shutil.copy2(config_path, dest)
    return dest


def latest_backup(backup_dir: Path = BACKUP_DIR) -> Path | None:
    """Return the most recently created backup file, or None if the backup dir is empty.

    Sorting is by filename (which contains the creation timestamp) so it is not
    affected by ``shutil.copy2`` preserving the source file's mtime.
    """
    if not backup_dir.exists():
        return None
    backups = sorted(backup_dir.glob("*.toml"), reverse=True)
    return backups[0] if backups else None


CONFIG_TEMPLATE = """\
# Driftwatch configuration
# Docs: https://github.com/<you>/driftwatch

[global]
# rclone = "rclone"
# bwlimit = "10M"
# api_host = "127.0.0.1"
# api_port = 7733
# api_token = ""   # set to require Bearer token auth on all API routes
# keep_all_days = 7
# keep_daily = 31

# Example watch. Uncomment and edit.
# [watches.documents]
# source = "~/Documents"
# destination = "backup:documents"
# mode = "archive"            # sync | copy | archive | versioned
# interval = "6h"
# filters_file = "~/.config/driftwatch/documents.filters"
#
# [watches.documents.rules]
# threshold = "500M"          # require approval if scouted transfer exceeds this
# max_deletes = 50            # require approval if more than N files would be deleted
# require_approval_globs = ["Secrets/**"]
#
# [watches.documents.hooks]
# post_sync = "terminal-notifier -message 'Documents backed up'"
"""
