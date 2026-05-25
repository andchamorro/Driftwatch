from pathlib import Path

import pytest

from driftwatch.config import (
    Config,
    ConfigError,
    get_nested,
    load_project_config,
    parse_interval,
    parse_size,
)


def test_parse_size():
    assert parse_size("100") == 100
    assert parse_size("1K") == 1024
    assert parse_size("2 MB") == 2 * 1024**2
    assert parse_size("1.5 GB") == int(1.5 * 1024**3)
    assert parse_size(None) is None
    assert parse_size(42) == 42


def test_parse_size_invalid():
    with pytest.raises(ConfigError):
        parse_size("big")


def test_parse_interval():
    assert parse_interval("6h").total_seconds() == 6 * 3600
    assert parse_interval("1d 2h").total_seconds() == 26 * 3600
    assert parse_interval("30m").total_seconds() == 1800
    assert parse_interval(None) is None


def test_parse_interval_invalid():
    with pytest.raises(ConfigError):
        parse_interval("later")


def test_config_load_roundtrip(tmp_path: Path):
    cfg_path = tmp_path / "driftwatch.toml"
    cfg_path.write_text(
        """
[global]
api_port = 9000
bwlimit = "1M"

[watches.home]
source = "~/Documents"
destination = "backup:home"
mode = "archive"
interval = "4h"

[watches.home.rules]
threshold = "500M"
max_deletes = 10
"""
    )
    cfg = Config.load(cfg_path)
    assert cfg.globals.api_port == 9000
    assert "home" in cfg.watches
    w = cfg.watches["home"]
    assert w.mode == "archive"
    assert w.interval.total_seconds() == 4 * 3600
    assert w.rules.threshold_bytes == 500 * 1024 * 1024
    assert w.rules.max_deletes == 10


def test_load_project_config_reads_file(tmp_path: Path):
    (tmp_path / ".driftwatch.toml").write_text('[sync]\nexclude = [".pixi/"]\n')
    cfg = load_project_config(tmp_path)
    assert cfg == {"sync": {"exclude": [".pixi/"]}}


def test_load_project_config_missing_returns_empty(tmp_path: Path):
    assert load_project_config(tmp_path) == {}


def test_load_project_config_invalid_toml_returns_empty(tmp_path: Path):
    (tmp_path / ".driftwatch.toml").write_text("not { valid toml")
    assert load_project_config(tmp_path) == {}


def test_get_nested_simple():
    assert get_nested({"a": {"b": [1, 2]}}, "a.b") == [1, 2]


def test_get_nested_missing_key():
    assert get_nested({"a": {}}, "a.b") is None


def test_get_nested_stops_at_non_dict():
    assert get_nested({"a": "string"}, "a.b") is None


def test_get_nested_single_segment():
    assert get_nested({"x": 42}, "x") == 42


def test_config_rejects_bad_mode(tmp_path: Path):
    cfg_path = tmp_path / "driftwatch.toml"
    cfg_path.write_text(
        """
[watches.x]
source = "/tmp"
destination = "r:x"
mode = "bogus"
"""
    )
    with pytest.raises(ConfigError):
        Config.load(cfg_path)


# ---------------------------------------------------------------------------
# Backend field tests
# ---------------------------------------------------------------------------

def test_config_defaults_to_rclone_backend(tmp_path: Path):
    cfg_path = tmp_path / "driftwatch.toml"
    cfg_path.write_text("""
[watches.home]
source = "/tmp"
destination = "backup:home"
mode = "sync"
""")
    cfg = Config.load(cfg_path)
    assert cfg.watches["home"].backend == "rclone"


def test_config_rsync_backend_local_dest(tmp_path: Path):
    cfg_path = tmp_path / "driftwatch.toml"
    cfg_path.write_text("""
[global]
rsync = "rsync"

[watches.local]
source = "/tmp/src"
destination = "/backup/local"
mode = "sync"
backend = "rsync"
""")
    cfg = Config.load(cfg_path)
    assert cfg.watches["local"].backend == "rsync"


def test_config_rsync_backend_ssh_dest(tmp_path: Path):
    cfg_path = tmp_path / "driftwatch.toml"
    cfg_path.write_text("""
[global]
rsync = "rsync"

[watches.remote]
source = "/tmp/src"
destination = "user@backup.local:/data"
mode = "sync"
backend = "rsync"
""")
    cfg = Config.load(cfg_path)
    assert cfg.watches["remote"].backend == "rsync"


def test_config_rsync_rejects_archive_mode(tmp_path: Path):
    cfg_path = tmp_path / "driftwatch.toml"
    cfg_path.write_text("""
[global]
rsync = "rsync"

[watches.bad]
source = "/tmp/src"
destination = "/backup/bad"
mode = "archive"
backend = "rsync"
""")
    with pytest.raises(ConfigError, match="archive"):
        Config.load(cfg_path)


def test_config_rsync_rejects_versioned_mode(tmp_path: Path):
    cfg_path = tmp_path / "driftwatch.toml"
    cfg_path.write_text("""
[global]
rsync = "rsync"

[watches.bad]
source = "/tmp/src"
destination = "/backup/bad"
mode = "versioned"
backend = "rsync"
""")
    with pytest.raises(ConfigError, match="versioned"):
        Config.load(cfg_path)


def test_config_rsync_rejects_cloud_destination(tmp_path: Path):
    """rclone-style cloud remotes (e.g. 'backup:home') are not valid rsync destinations."""
    cfg_path = tmp_path / "driftwatch.toml"
    cfg_path.write_text("""
[global]
rsync = "rsync"

[watches.cloud]
source = "/tmp/src"
destination = "backup:home"
mode = "sync"
backend = "rsync"
""")
    with pytest.raises(ConfigError):
        Config.load(cfg_path)


def test_config_rsync_requires_global_rsync_setting(tmp_path: Path):
    """If a watch uses rsync backend but [global] rsync is not set, raise ConfigError."""
    cfg_path = tmp_path / "driftwatch.toml"
    cfg_path.write_text("""
[watches.local]
source = "/tmp/src"
destination = "/backup/local"
mode = "sync"
backend = "rsync"
""")
    with pytest.raises(ConfigError, match="rsync"):
        Config.load(cfg_path)


def test_config_rejects_unknown_backend(tmp_path: Path):
    cfg_path = tmp_path / "driftwatch.toml"
    cfg_path.write_text("""
[watches.x]
source = "/tmp"
destination = "r:x"
mode = "sync"
backend = "borgbackup"
""")
    with pytest.raises(ConfigError):
        Config.load(cfg_path)
