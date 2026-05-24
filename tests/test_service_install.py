"""Tests for service unit template rendering and install logic."""

from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

# ── helpers ────────────────────────────────────────────────────────────────

def _make_linux_svc(unit_src: Path, unit_dst: Path):
    """Construct a _LinuxService with paths redirected to tmp_path."""
    from driftwatch.service import _LinuxService
    svc = _LinuxService.__new__(_LinuxService)
    # Monkey-patch the module-level constants used inside the class methods
    import driftwatch.service as svc_mod
    svc._unit_src = unit_src
    svc._unit_dst = unit_dst
    return svc, svc_mod


def _make_macos_svc(plist_src: Path, plist_dst: Path):
    from driftwatch.service import _MacService
    svc = _MacService.__new__(_MacService)
    return svc


# ── Template content tests ─────────────────────────────────────────────────

class TestLinuxTemplate:
    def _template(self) -> Path:
        from driftwatch.service import _LINUX_UNIT_SRC
        return _LINUX_UNIT_SRC

    def test_template_exists(self):
        assert self._template().exists(), "linux unit template not found"

    def test_template_contains_required_keys(self):
        content = self._template().read_text()
        assert "ExecStart=" in content
        assert "Restart=on-failure" in content
        assert "WantedBy=default.target" in content
        assert "SIGTERM" in content

    def test_template_has_no_hardcoded_credentials(self):
        """Unit file must not contain hardcoded credential values.
        Comments may reference 'secrets' or 'token' as documentation."""
        import re
        content = self._template().read_text()
        # Look for assignment patterns like `Environment=API_TOKEN=somevalue`
        # or any non-comment line with an `=` after a known secret key name.
        lines = [l for l in content.splitlines() if not l.strip().startswith("#")]
        for line in lines:
            assert "api_token=" not in line.lower(), f"Found api_token assignment: {line!r}"
            assert "password=" not in line.lower(), f"Found password assignment: {line!r}"


class TestMacOSTemplate:
    def _template(self) -> Path:
        from driftwatch.service import _MACOS_PLIST_SRC
        return _MACOS_PLIST_SRC

    def test_template_exists(self):
        assert self._template().exists(), "macOS plist template not found"

    def test_template_is_valid_plist_xml(self):
        content = self._template().read_text()
        assert "<?xml" in content
        assert "<key>Label</key>" in content
        assert "dev.driftwatch.daemon" in content
        assert "KeepAlive" in content

    def test_template_has_no_hardcoded_credentials(self):
        """Unit file must not contain hardcoded credential values.
        Comments may reference 'secrets' or 'token' as documentation."""
        import re
        content = self._template().read_text()
        # Look for assignment patterns like `Environment=API_TOKEN=somevalue`
        # or any non-comment line with an `=` after a known secret key name.
        lines = [l for l in content.splitlines() if not l.strip().startswith("#")]
        for line in lines:
            assert "api_token=" not in line.lower(), f"Found api_token assignment: {line!r}"
            assert "password=" not in line.lower(), f"Found password assignment: {line!r}"

    def test_template_has_placeholder_not_real_path(self):
        content = self._template().read_text()
        assert "USERNAME" in content, "plist must use USERNAME placeholder"


# ── Linux install logic ────────────────────────────────────────────────────

class TestLinuxInstall:
    @pytest.mark.skipif(sys.platform != "linux", reason="linux only")
    def test_install_writes_unit_file(self, tmp_path):
        from driftwatch.service import _LINUX_UNIT_SRC, _LinuxService
        dst = tmp_path / "driftwatch.service"

        with (
            patch("driftwatch.service._LINUX_UNIT_DST", dst),
            patch("driftwatch.service._run"),
            patch("shutil.which", return_value="/usr/local/bin/drift"),
        ):
            svc = _LinuxService()
            svc.install()

        assert dst.exists()
        content = dst.read_text()
        assert "/usr/local/bin/drift" in content

    @pytest.mark.skipif(sys.platform != "linux", reason="linux only")
    def test_install_refuses_overwrite_without_force(self, tmp_path):
        from driftwatch.service import _LINUX_UNIT_SRC, _LinuxService
        dst = tmp_path / "driftwatch.service"
        dst.write_text("existing")

        with (
            patch("driftwatch.service._LINUX_UNIT_DST", dst),
            patch("driftwatch.service._run"),
            patch("shutil.which", return_value="/usr/bin/drift"),
        ):
            svc = _LinuxService()
            with pytest.raises(FileExistsError):
                svc.install(force=False)

    @pytest.mark.skipif(sys.platform != "linux", reason="linux only")
    def test_install_force_overwrites(self, tmp_path):
        from driftwatch.service import _LINUX_UNIT_SRC, _LinuxService
        dst = tmp_path / "driftwatch.service"
        dst.write_text("old content")

        with (
            patch("driftwatch.service._LINUX_UNIT_DST", dst),
            patch("driftwatch.service._run"),
            patch("shutil.which", return_value="/usr/bin/drift"),
        ):
            svc = _LinuxService()
            svc.install(force=True)

        assert dst.read_text() != "old content"


# ── macOS install logic ────────────────────────────────────────────────────

class TestMacOSInstall:
    @pytest.mark.skipif(sys.platform != "darwin", reason="macOS only")
    def test_install_substitutes_username(self, tmp_path):
        from driftwatch.service import _MacService
        dst = tmp_path / "dev.driftwatch.daemon.plist"

        with (
            patch("driftwatch.service._MACOS_PLIST_DST", dst),
            patch("driftwatch.service._run"),
            patch("shutil.which", return_value="/usr/local/bin/drift"),
        ):
            svc = _MacService()
            svc.install()

        content = dst.read_text()
        # Comments in the template may reference USERNAME as documentation,
        # but actual <string> values must have the placeholder replaced.
        import re as _re
        string_values = _re.findall(r"<string>(.*?)</string>", content)
        for val in string_values:
            assert "USERNAME" not in val, f"USERNAME not substituted in <string>: {val!r}"
        # Home dir must appear in the rendered strings
        home = str(Path.home())
        assert any(home in v for v in string_values)

    @pytest.mark.skipif(sys.platform != "darwin", reason="macOS only")
    def test_install_refuses_overwrite_without_force(self, tmp_path):
        from driftwatch.service import _MacService
        dst = tmp_path / "dev.driftwatch.daemon.plist"
        dst.write_text("existing")

        with (
            patch("driftwatch.service._MACOS_PLIST_DST", dst),
            patch("driftwatch.service._run"),
            patch("shutil.which", return_value="/usr/bin/drift"),
        ):
            svc = _MacService()
            with pytest.raises(FileExistsError):
                svc.install(force=False)


# ── get_service_manager factory ────────────────────────────────────────────

class TestFactory:
    def test_linux_returns_linux_service(self):
        from driftwatch.service import _LinuxService, get_service_manager
        with patch("sys.platform", "linux"):
            svc = get_service_manager()
        assert isinstance(svc, _LinuxService)

    def test_macos_returns_mac_service(self):
        from driftwatch.service import _MacService, get_service_manager
        with patch("sys.platform", "darwin"):
            svc = get_service_manager()
        assert isinstance(svc, _MacService)

    def test_windows_raises(self):
        from driftwatch.service import get_service_manager
        with patch("sys.platform", "win32"):
            with pytest.raises(RuntimeError, match="not supported"):
                get_service_manager()
