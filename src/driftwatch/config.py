"""Configuration loading.

Config lives in a single TOML file (default: ~/.config/driftwatch/driftwatch.toml).
Each [watches.<name>] section defines one watch. The [global] section holds
daemon-wide defaults. Rules are currently a minimal inline dict per watch; the
DSL can be enriched later without changing this API.
"""

from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass, field
from datetime import timedelta
from pathlib import Path

from . import CONFIG_DIR

_SIZE_UNITS = {"B": 0, "K": 10, "M": 20, "G": 30, "T": 40}
_SIZE_RE = re.compile(r"^\s*(?P<num>\d+(?:\.\d+)?)\s*(?P<unit>[KMGT]?)B?\s*$", re.I)
_INTERVAL_RE = re.compile(
    r"^\s*(?:(?P<d>\d+)\s*d(?:ays?)?)?\s*"
    r"(?:(?P<h>\d+)\s*h(?:ours?)?)?\s*"
    r"(?:(?P<m>\d+)\s*m(?:in(?:utes?)?)?)?\s*$",
    re.I,
)

VALID_MODES = {"mirror", "archive", "versioned"}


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
    destination: str  # rclone remote spec, e.g. "backup:home"
    mode: str = "archive"  # mirror | archive | versioned
    interval: timedelta | None = None
    filters_file: Path | None = None
    bwlimit: str | None = None
    rules: Rules = field(default_factory=Rules)
    hooks: dict[str, str] = field(default_factory=dict)  # event -> shell command

    def __post_init__(self):
        if self.mode not in VALID_MODES:
            raise ConfigError(
                f"watch {self.name!r}: mode must be one of {sorted(VALID_MODES)}"
            )


@dataclass
class GlobalConfig:
    rclone: str = "rclone"
    bwlimit: str | None = None
    api_host: str = "127.0.0.1"
    api_port: int = 7733
    api_token: str | None = None
    keep_all_days: int = 7
    keep_daily: int = 31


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
        return cls(path=path, globals=globals_, watches=watches)


def _load_globals(data: dict) -> GlobalConfig:
    g = GlobalConfig()
    for k, v in data.items():
        if not hasattr(g, k):
            raise ConfigError(f"[global]: unknown key {k!r}")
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

    return Watch(
        name=name,
        source=source,
        destination=destination,
        mode=data.get("mode", "archive"),
        interval=parse_interval(data.get("interval")),
        filters_file=filters_file,
        bwlimit=data.get("bwlimit", globals_.bwlimit),
        rules=rules,
        hooks=dict(data.get("hooks", {})),
    )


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
# mode = "archive"            # mirror | archive | versioned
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
