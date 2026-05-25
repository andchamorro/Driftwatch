from pathlib import Path

from driftwatch.config import Rules, Watch
from driftwatch.engine.rclone import RcloneClient, _log_to_entry


def _watch(tmp_path: Path) -> Watch:
    return Watch(
        name="test",
        source=tmp_path,
        destination="remote:dst",
        mode="sync",
        rules=Rules(),
    )


class TestSyncArgsProjectExcludes:
    def test_no_project_config_no_extra_excludes(self, tmp_path: Path):
        client = RcloneClient()
        watch = _watch(tmp_path)
        args = client._sync_args(watch, backup_dir=None, dry_run=False)
        assert "--exclude" not in args

    def test_project_excludes_injected(self, tmp_path: Path):
        (tmp_path / ".driftwatch.toml").write_text(
            '[sync]\nexclude = [".pixi/", ".snakemake/"]\n'
        )
        client = RcloneClient()
        watch = _watch(tmp_path)
        args = client._sync_args(watch, backup_dir=None, dry_run=False)
        excludes = [args[i + 1] for i, a in enumerate(args) if a == "--exclude"]
        assert ".pixi/" in excludes
        assert ".snakemake/" in excludes

    def test_extra_excludes_appended_after_project(self, tmp_path: Path):
        (tmp_path / ".driftwatch.toml").write_text('[sync]\nexclude = ["*.pyc"]\n')
        client = RcloneClient()
        watch = _watch(tmp_path)
        args = client._sync_args(
            watch, backup_dir=None, dry_run=False, extra_excludes=["*.log"]
        )
        excludes = [args[i + 1] for i, a in enumerate(args) if a == "--exclude"]
        assert excludes == ["*.pyc", "*.log"]

    def test_non_list_exclude_value_ignored(self, tmp_path: Path):
        (tmp_path / ".driftwatch.toml").write_text('[sync]\nexclude = "not-a-list"\n')
        client = RcloneClient()
        watch = _watch(tmp_path)
        args = client._sync_args(watch, backup_dir=None, dry_run=False)
        assert "--exclude" not in args


def test_add_entry_parsed_from_dryrun_log():
    log = {
        "level": "notice",
        "msg": "Skipped copy as --dry-run is set (size 1.5Mi)",
        "object": "docs/notes.txt",
        "objectType": "*local.Object",
    }
    entry = _log_to_entry(log)
    assert entry is not None
    assert entry.op == "add"
    assert entry.path == "docs/notes.txt"
    assert entry.size == int(1.5 * 1024**2)


def test_modify_entry_parsed():
    log = {"msg": "Skipped update as --dry-run is set (size 200)", "object": "x.txt"}
    entry = _log_to_entry(log)
    assert entry is not None and entry.op == "modify" and entry.size == 200


def test_delete_entry_parsed():
    log = {"msg": "Skipped delete as --dry-run is set", "object": "stale.bin"}
    entry = _log_to_entry(log)
    assert entry is not None and entry.op == "delete" and entry.size == 0


def test_non_dryrun_log_is_ignored():
    log = {"msg": "There was nothing to transfer", "level": "info"}
    assert _log_to_entry(log) is None


def test_size_field_fallback():
    # rclone occasionally emits size as a separate field
    log = {"msg": "Skipped copy as --dry-run is set", "object": "a", "size": 512}
    entry = _log_to_entry(log)
    assert entry is not None and entry.size == 512
