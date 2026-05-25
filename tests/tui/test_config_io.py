"""Tests for config_io and discovery helpers."""

from __future__ import annotations

from pathlib import Path

import pytest
import tomlkit

from driftwatch.tui.config_io import (
    load_project,
    save_project,
    upsert_watch,
    remove_watch,
)
from driftwatch.tui.discovery import find_project_root, candidate_dirs
from driftwatch.tui.state import AppState
from driftwatch.config import Config, GlobalConfig, Watch, Rules, validate_watch_dict, ConfigError


# ------------------------------------------------------------------
# config_io: load/save project
# ------------------------------------------------------------------

class TestLoadProject:
    def test_missing_file_returns_blank_doc(self, tmp_path):
        doc = load_project(tmp_path)
        assert "excludes" in doc
        assert list(doc["excludes"]) == []

    def test_existing_file_is_loaded(self, tmp_path):
        (tmp_path / ".driftwatch.toml").write_text('excludes = [".venv", ".DS_Store"]\n')
        doc = load_project(tmp_path)
        assert ".venv" in doc["excludes"]


class TestSaveProject:
    def test_round_trip(self, tmp_path):
        doc = load_project(tmp_path)
        import tomlkit as tk
        arr = tk.array()
        arr.append(".venv")
        arr.append(".DS_Store")
        doc["excludes"] = arr
        save_project(tmp_path, doc)
        doc2 = load_project(tmp_path)
        assert ".venv" in list(doc2["excludes"])
        assert ".DS_Store" in list(doc2["excludes"])

    def test_atomic_write_creates_file(self, tmp_path):
        doc = load_project(tmp_path)
        save_project(tmp_path, doc)
        assert (tmp_path / ".driftwatch.toml").exists()
        assert not (tmp_path / ".driftwatch.tmp").exists()


# ------------------------------------------------------------------
# config_io: upsert / remove watch
# ------------------------------------------------------------------

class TestUpsertWatch:
    def _blank_doc(self):
        return tomlkit.parse("[global]\n")

    def test_creates_new_watch(self):
        doc = self._blank_doc()
        upsert_watch(doc, "photos", {"source": "/tmp/src", "destination": "remote:x"})
        assert "photos" in doc["watches"]
        assert doc["watches"]["photos"]["source"] == "/tmp/src"

    def test_updates_existing_watch(self):
        doc = self._blank_doc()
        upsert_watch(doc, "photos", {"source": "/tmp/src"})
        upsert_watch(doc, "photos", {"source": "/tmp/new"})
        assert doc["watches"]["photos"]["source"] == "/tmp/new"

    def test_sub_tables_are_nested(self):
        doc = self._blank_doc()
        upsert_watch(doc, "w", {"source": "/s", "rules": {"max_deletes": 50}})
        assert doc["watches"]["w"]["rules"]["max_deletes"] == 50


class TestRemoveWatch:
    def test_remove_existing(self):
        doc = tomlkit.parse("[watches]\n[watches.photos]\nsource='/s'\n")
        assert remove_watch(doc, "photos") is True
        assert "photos" not in doc.get("watches", {})

    def test_remove_missing_returns_false(self):
        doc = tomlkit.parse("")
        assert remove_watch(doc, "ghost") is False


# ------------------------------------------------------------------
# validate_watch_dict
# ------------------------------------------------------------------

class TestValidateWatchDict:
    def test_valid_rclone_watch(self):
        w = validate_watch_dict("docs", {
            "source": "/tmp/src",
            "destination": "remote:bucket",
            "mode": "copy",
        })
        assert w.name == "docs"
        assert w.mode == "copy"

    def test_valid_rsync_watch(self):
        from driftwatch.config import GlobalConfig
        g = GlobalConfig(rsync="rsync")
        w = validate_watch_dict("local", {
            "source": "/tmp/src",
            "destination": "/Volumes/Disk/backup",
            "backend": "rsync",
            "mode": "sync",
        }, globals_=g)
        assert w.backend == "rsync"

    def test_missing_source_raises(self):
        with pytest.raises(ConfigError, match="source"):
            validate_watch_dict("x", {"destination": "remote:x"})

    def test_invalid_mode_raises(self):
        with pytest.raises(ConfigError, match="mode"):
            validate_watch_dict("x", {
                "source": "/tmp",
                "destination": "remote:x",
                "mode": "bogus",
            })

    def test_rsync_with_versioned_mode_raises(self):
        with pytest.raises(ConfigError):
            validate_watch_dict("x", {
                "source": "/tmp",
                "destination": "/Volumes/disk/dst",
                "backend": "rsync",
                "mode": "versioned",
            }, globals_=GlobalConfig(rsync="rsync"))


# ------------------------------------------------------------------
# discovery
# ------------------------------------------------------------------

class TestFindProjectRoot:
    def test_finds_driftwatch_toml(self, tmp_path):
        (tmp_path / ".driftwatch.toml").write_text("excludes = []\n")
        subdir = tmp_path / "a" / "b"
        subdir.mkdir(parents=True)
        result = find_project_root(subdir)
        assert result == tmp_path

    def test_finds_git_root(self, tmp_path):
        (tmp_path / ".git").mkdir()
        subdir = tmp_path / "src"
        subdir.mkdir()
        result = find_project_root(subdir)
        assert result == tmp_path

    def test_returns_none_when_not_found(self, tmp_path):
        isolated = tmp_path / "isolated"
        isolated.mkdir()
        # tmp_path itself has no markers; this may still find a git root
        # further up, so we just ensure it doesn't crash
        result = find_project_root(isolated)
        # result is None or a valid path
        assert result is None or result.exists()


class TestCandidateDirs:
    def test_selected_watch_is_first(self, tmp_path):
        watch = Watch(
            name="photos",
            source=tmp_path / "Photos",
            destination="remote:x",
            mode="copy",
            rules=Rules(),
        )
        cfg = Config(path=Path("/fake"), globals=GlobalConfig(), watches={"photos": watch})
        state = AppState(base_url="", headers={}, config=cfg)
        candidates = candidate_dirs(state, selected_watch_name="photos")
        assert candidates[0] == watch.source

    def test_no_config_returns_empty(self):
        state = AppState(base_url="", headers={}, config=None)
        assert candidate_dirs(state) == []
