"""Tests for the presence heartbeat, state_since tracking and /presence_status."""

import sqlite3
import time
import types

import pytest

import minimost.chat as chat_mod
import minimost.presence as presence_mod

T0 = 1_000_000


class _Clock:
    """A controllable clock: ``clock(30)`` advances it, ``clock.now()`` reads it."""

    def __init__(self):
        self.t = T0

    def __call__(self, seconds):
        self.t += seconds

    def now(self):
        return self.t


@pytest.fixture
def clock(monkeypatch):
    """Freeze time for presence.py and chat.online_users."""
    c = _Clock()
    # Swap in a stand-in for presence.py's `time` module only, so Flask and
    # everything else keep the real clock.
    fake_module = types.SimpleNamespace(
        **{name: getattr(time, name) for name in dir(time) if not name.startswith("_")}
    )
    fake_module.time = c.now
    monkeypatch.setattr(presence_mod, "time", fake_module)
    monkeypatch.setattr(chat_mod, "time", c.now)
    return c


def _row(user="alice"):
    db = sqlite3.connect(presence_mod.PRESENCE_DB)
    row = db.execute(
        "SELECT state, last_seen, state_since, active_seen FROM presence"
        " WHERE user = ?",
        (user,),
    ).fetchone()
    db.close()
    return row


# ── update_presence: change detection and state_since ─────────────────────────


def test_first_report_is_a_change(clock):
    assert presence_mod.update_presence("alice", "active") is True
    assert _row() == ("active", T0, T0, T0)


def test_same_state_is_not_a_change_but_refreshes_last_seen(clock):
    presence_mod.update_presence("alice", "active")
    clock(30)
    assert presence_mod.update_presence("alice", "active", heartbeat=True) is False
    state, last_seen, since, _ = _row()
    assert (state, last_seen, since) == ("active", T0 + 30, T0)


def test_group_change_restarts_since(clock):
    presence_mod.update_presence("alice", "active")
    clock(400)
    assert presence_mod.update_presence("alice", "idle") is True
    assert _row()[2] == T0 + 400


def test_idle_to_hidden_keeps_away_since(clock):
    presence_mod.update_presence("alice", "idle")
    clock(60)
    assert presence_mod.update_presence("alice", "hidden") is True
    assert _row()[:3] == ("hidden", T0 + 60, T0)


def test_invalid_state_writes_nothing(clock):
    assert presence_mod.update_presence("alice", "invisible") is False
    assert _row() is None


def test_return_after_timeout_is_a_change_and_restarts_since(clock):
    presence_mod.update_presence("alice", "active")
    clock(presence_mod.PRESENCE_TIMEOUT + 10)
    assert presence_mod.update_presence("alice", "active", heartbeat=True) is True
    assert _row()[2] == clock.now()


def test_offline_after_timeout_counts_from_last_beat(clock):
    presence_mod.update_presence("alice", "active")
    clock(presence_mod.PRESENCE_TIMEOUT + 10)
    presence_mod.update_presence("alice", "offline")
    assert _row()[2] == T0


def test_legacy_row_without_since_falls_back_to_last_seen(clock):
    db = sqlite3.connect(presence_mod.PRESENCE_DB)
    db.execute(
        "INSERT INTO presence (user, last_seen, state) VALUES ('alice', ?, 'idle')",
        (T0,),
    )
    db.commit()
    db.close()
    clock(30)
    presence_mod.update_presence("alice", "hidden")
    assert _row()[2] == T0


# ── multi-tab hold ────────────────────────────────────────────────────────────


def test_background_tab_heartbeat_does_not_demote_active_user(clock):
    presence_mod.update_presence("alice", "active")  # tab A in use
    clock(10)
    presence_mod.update_presence("alice", "hidden", heartbeat=True)  # tab B
    assert _row()[0] == "active"


def test_heartbeat_demotes_once_no_tab_reports_active(clock):
    presence_mod.update_presence("alice", "active")
    clock(presence_mod.ACTIVE_HOLD + 1)
    presence_mod.update_presence("alice", "hidden", heartbeat=True)
    assert _row()[0] == "hidden"


def test_real_change_demotes_immediately(clock):
    presence_mod.update_presence("alice", "active")
    clock(5)
    presence_mod.update_presence("alice", "hidden")
    assert _row()[0] == "hidden"


def test_active_heartbeat_promotes(clock):
    presence_mod.update_presence("alice", "hidden")
    clock(5)
    assert presence_mod.update_presence("alice", "active", heartbeat=True) is True
    assert _row()[0] == "active"


# ── presence_status ───────────────────────────────────────────────────────────


def test_status_never_seen(clock):
    assert presence_mod.presence_status("ghost") == {
        "status": "offline",
        "for_seconds": None,
    }


def test_status_active(clock):
    presence_mod.update_presence("alice", "active")
    clock(90)
    presence_mod.update_presence("alice", "active", heartbeat=True)
    assert presence_mod.presence_status("alice") == {
        "status": "active",
        "for_seconds": 90,
    }


def test_status_away_counts_from_going_away(clock):
    presence_mod.update_presence("alice", "active")
    clock(100)
    presence_mod.update_presence("alice", "idle")
    clock(120)
    presence_mod.update_presence("alice", "hidden", heartbeat=True)
    assert presence_mod.presence_status("alice") == {
        "status": "away",
        "for_seconds": 120,
    }


def test_status_offline_after_silence_counts_from_last_beat(clock):
    presence_mod.update_presence("alice", "active")
    clock(3 * 86400)
    assert presence_mod.presence_status("alice") == {
        "status": "offline",
        "for_seconds": 3 * 86400,
    }


def test_status_explicit_offline(clock):
    presence_mod.update_presence("alice", "active")
    clock(50)
    presence_mod.update_presence("alice", "offline")
    clock(600)
    assert presence_mod.presence_status("alice") == {
        "status": "offline",
        "for_seconds": 600,
    }


@pytest.mark.parametrize(
    "override,status", [("offline", "offline"), ("idle", "away"), ("active", "active")]
)
def test_status_withholds_time_under_override(clock, override, status):
    presence_mod.update_presence("alice", "active")
    presence_mod.set_override("alice", override)
    clock(600)
    assert presence_mod.presence_status("alice") == {
        "status": status,
        "for_seconds": None,
    }


def test_restart_reset_dates_offline_from_last_beat(clock):
    presence_mod.update_presence("alice", "active")
    clock(40)
    presence_mod.update_presence("alice", "active", heartbeat=True)
    clock(500)
    presence_mod.reset_all_offline()
    assert _row()[:3] == ("offline", T0 + 40, T0 + 40)


# ── routes ────────────────────────────────────────────────────────────────────


def test_presence_status_route(alice, clock):
    presence_mod.update_presence("bob", "idle")
    # Half an hour of 30-second beats: still there, still away.
    for _ in range(60):
        clock(30)
        presence_mod.update_presence("bob", "idle", heartbeat=True)
    assert alice.get("/presence_status/bob").get_json() == {
        "status": "away",
        "for_seconds": 1800,
    }


def test_presence_status_requires_login(client):
    assert client.get("/presence_status/bob").status_code == 302


def test_online_users_drops_silent_users(alice, clock):
    presence_mod.update_presence("bob", "active")
    assert alice.get("/online_users").get_json() == {"bob": "active"}
    clock(presence_mod.PRESENCE_TIMEOUT + 1)
    assert alice.get("/online_users").get_json() == {}


def test_heartbeat_does_not_wake_event_streams(alice):
    alice.post("/presence", json={"state": "active"})
    before = presence_mod.read_event_signal()
    alice.post("/presence", json={"state": "active", "heartbeat": True})
    assert presence_mod.read_event_signal() == before


def test_state_change_wakes_event_streams(alice):
    alice.post("/presence", json={"state": "active"})
    before = presence_mod.read_event_signal()
    alice.post("/presence", json={"state": "idle"})
    assert presence_mod.read_event_signal() == before + 1


def test_heartbeat_flag_must_be_true(alice, clock):
    # Only a literal true marks a heartbeat; anything else is a real change.
    alice.post("/presence", json={"state": "active"})
    clock(5)
    alice.post("/presence", json={"state": "hidden", "heartbeat": "yes"})
    assert _row()[0] == "hidden"
