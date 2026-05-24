"""Unit tests for the rsync scout output parser."""

from __future__ import annotations

from driftwatch.engine.backends.rsync import (
    RsyncClient,
    _itemize_to_op,
    _parse_bwlimit_to_kbps,
    _parse_itemize_line,
)
from driftwatch.engine.tree import ChangeEntry


class TestParseItemizeLine:
    def test_new_file(self):
        entry = _parse_itemize_line(">f+++++++++|1024|path/to/new.txt")
        assert entry is not None
        assert entry.op == "add"
        assert entry.path == "path/to/new.txt"
        assert entry.size == 1024

    def test_modified_file(self):
        entry = _parse_itemize_line(">f.st......|2048|subdir/changed.txt")
        assert entry is not None
        assert entry.op == "modify"
        assert entry.size == 2048

    def test_deleted_file(self):
        entry = _parse_itemize_line("*deleting   path/to/old.txt")
        assert entry is not None
        assert entry.op == "delete"
        assert entry.path == "path/to/old.txt"
        assert entry.size == 0

    def test_directory_skipped(self):
        assert _parse_itemize_line(".d..t......|4096|subdir/") is None

    def test_symlink_skipped(self):
        assert _parse_itemize_line(">L+++++++++|0|link.txt") is None

    def test_attribute_only_change_skipped(self):
        # Leading '.' means no data transfer — skip
        assert _parse_itemize_line(".f..t......|512|unchanged.txt") is None

    def test_deleting_directory_skipped(self):
        # Directories ending with '/' should be ignored
        entry = _parse_itemize_line("*deleting   some/dir/")
        assert entry is None

    def test_non_matching_line_returns_none(self):
        assert _parse_itemize_line("building file list...") is None
        assert _parse_itemize_line("") is None
        assert _parse_itemize_line("sent 1234 bytes") is None


class TestItemizeToOp:
    def test_add(self):
        assert _itemize_to_op(">f+++++++++") == "add"

    def test_modify_size_and_time(self):
        assert _itemize_to_op(">f.st......") == "modify"

    def test_attribute_only_returns_none(self):
        assert _itemize_to_op(".f..t......") is None

    def test_empty_returns_none(self):
        assert _itemize_to_op("") is None


class TestParseBwlimit:
    def test_megabytes(self):
        kbps = _parse_bwlimit_to_kbps("10M")
        assert kbps == 10 * 1024  # 10M = 10*1024*1024 bytes/s = 10240 KBps

    def test_kilobytes(self):
        kbps = _parse_bwlimit_to_kbps("512K")
        assert kbps == 512

    def test_no_unit(self):
        # Bare number treated as bytes/s → KBps
        kbps = _parse_bwlimit_to_kbps("2048")
        assert kbps == 2  # 2048 bytes/s = 2 KBps

    def test_invalid_returns_none(self):
        assert _parse_bwlimit_to_kbps("fast") is None


class TestRsyncBaseArgs:
    def _make_watch(self, tmp_path, mode="sync", bwlimit=None):
        from pathlib import Path
        from driftwatch.config import Rules, Watch
        return Watch(
            name="test",
            source=tmp_path,
            destination="/backup/test",
            mode=mode,
            backend="rsync",
            rules=Rules(),
            bwlimit=bwlimit,
        )

    def test_sync_mode_has_delete(self, tmp_path):
        client = RsyncClient.__new__(RsyncClient)
        client.binary = "rsync"
        watch = self._make_watch(tmp_path, mode="sync")
        args = client._base_args(watch, dry_run=False)
        assert "--delete" in args

    def test_copy_mode_no_delete(self, tmp_path):
        client = RsyncClient.__new__(RsyncClient)
        client.binary = "rsync"
        watch = self._make_watch(tmp_path, mode="copy")
        args = client._base_args(watch, dry_run=False)
        assert "--delete" not in args

    def test_dry_run_flag(self, tmp_path):
        client = RsyncClient.__new__(RsyncClient)
        client.binary = "rsync"
        watch = self._make_watch(tmp_path)
        args = client._base_args(watch, dry_run=True)
        assert "--dry-run" in args

    def test_bwlimit_converted(self, tmp_path):
        client = RsyncClient.__new__(RsyncClient)
        client.binary = "rsync"
        watch = self._make_watch(tmp_path, bwlimit="5M")
        args = client._base_args(watch, dry_run=False)
        bwlimit_args = [a for a in args if a.startswith("--bwlimit=")]
        assert len(bwlimit_args) == 1
        assert bwlimit_args[0] == "--bwlimit=5120"

    def test_source_has_trailing_slash(self, tmp_path):
        client = RsyncClient.__new__(RsyncClient)
        client.binary = "rsync"
        watch = self._make_watch(tmp_path)
        args = client._base_args(watch, dry_run=False)
        # source is always the second-to-last argument
        src = args[-2]
        assert src.endswith("/")
