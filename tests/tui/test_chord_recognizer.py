"""Tests for the chord recognizer FSM."""

from __future__ import annotations

import pytest

from driftwatch.tui.chords.recognizer import (
    ChordRecognizer,
    Idle,
    Invalid,
    Match,
    Pending,
)

MAP = {
    "ctrl+x": {
        "ctrl+w": "watch.edit",
        "ctrl+n": "watch.new",
        "ctrl+c": "app.quit",
    },
    "ctrl+c": {
        "ctrl+r": "watch.run",
    },
}


@pytest.fixture()
def cr():
    return ChordRecognizer(MAP)


class TestIdle:
    def test_unbound_key_returns_idle(self, cr):
        assert isinstance(cr.feed("r"), Idle)

    def test_unknown_prefix_returns_idle(self, cr):
        assert isinstance(cr.feed("ctrl+z"), Idle)

    def test_not_pending_when_idle(self, cr):
        assert not cr.is_pending


class TestPending:
    def test_known_prefix_returns_pending(self, cr):
        result = cr.feed("ctrl+x")
        assert isinstance(result, Pending)
        assert result.prefix == "ctrl+x"

    def test_is_pending_after_prefix(self, cr):
        cr.feed("ctrl+x")
        assert cr.is_pending


class TestMatch:
    def test_complete_chord_returns_match(self, cr):
        cr.feed("ctrl+x")
        result = cr.feed("ctrl+w")
        assert isinstance(result, Match)
        assert result.action == "watch.edit"

    def test_match_resets_pending_state(self, cr):
        cr.feed("ctrl+x")
        cr.feed("ctrl+w")
        assert not cr.is_pending

    def test_idle_after_match(self, cr):
        cr.feed("ctrl+x")
        cr.feed("ctrl+w")
        assert isinstance(cr.feed("r"), Idle)

    def test_different_chord_same_prefix(self, cr):
        cr.feed("ctrl+x")
        assert isinstance(cr.feed("ctrl+n"), Match)
        cr.feed("ctrl+x")
        assert isinstance(cr.feed("ctrl+c"), Match)


class TestInvalid:
    def test_unknown_continuation_returns_invalid(self, cr):
        cr.feed("ctrl+x")
        result = cr.feed("z")
        assert isinstance(result, Invalid)
        assert "ctrl+x" in result.attempted
        assert "z" in result.attempted

    def test_invalid_resets_pending(self, cr):
        cr.feed("ctrl+x")
        cr.feed("z")
        assert not cr.is_pending

    def test_can_start_new_chord_after_invalid(self, cr):
        cr.feed("ctrl+x")
        cr.feed("z")
        result = cr.feed("ctrl+c")
        assert isinstance(result, Pending)


class TestCancel:
    def test_cancel_resets_pending(self, cr):
        cr.feed("ctrl+x")
        cr.cancel()
        assert not cr.is_pending

    def test_cancel_from_idle_is_noop(self, cr):
        cr.cancel()  # should not raise
        assert not cr.is_pending

    def test_idle_after_cancel(self, cr):
        cr.feed("ctrl+x")
        cr.cancel()
        assert isinstance(cr.feed("r"), Idle)
