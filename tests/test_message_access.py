"""Tests for who may reach a message by its ID or link, late joiners above all."""

import json
import re
import sqlite3
import time
from pathlib import Path

import pytest

import minimost.common as common_mod
import minimost.presence as presence_mod
from tests.conftest import _add_user

PRIVATE = "private:1"
JOINED = 2000.0


@pytest.fixture
def people(app):
    """Clients for a founder, a late joiner and an outsider of private:1."""
    import minimost.auth as auth_mod

    pdb = sqlite3.connect(presence_mod.PRESENCE_DB)
    pdb.execute(
        "INSERT INTO private_channels (id, name, created_by, created_ts)"
        " VALUES (1, 'plans', 'founder', 1)"
    )
    pdb.executemany(
        "INSERT INTO private_channel_members"
        " (channel_id, username, joined_ts, history_start_ts) VALUES (1, ?, ?, ?)",
        [("founder", 1, None), ("late", JOINED, JOINED)],
    )
    pdb.commit()
    pdb.close()

    clients = {}
    for name in ("founder", "late", "outsider"):
        _add_user(auth_mod.AUTH_DB, name)
        clients[name] = app.test_client()
        with clients[name].session_transaction() as sess:
            sess["user"] = name
    return clients


def _message(ts, channel=PRIVATE, filename=None, deleted=0):
    db = sqlite3.connect(str(common_mod.shared_db_path()))
    cur = db.execute(
        "INSERT INTO messages (channel, sender, content, filename, ts, deleted)"
        " VALUES (?, 'founder', ?, ?, ?, ?)",
        (channel, None if filename else "text", filename, ts, deleted),
    )
    db.commit()
    db.close()
    return cur.lastrowid


def _by_id(client, msg_id):
    """The status of every route that takes a message ID from any reader."""
    remind = {"message_id": msg_id, "remind_at": time.time() + 600}
    return {
        "message": client.get(f"/message/{msg_id}").status_code,
        "react": client.post(
            f"/react/{msg_id}", data={"reaction": "heart"}
        ).status_code,
        "pin": client.post(f"/pin/{msg_id}").status_code,
        "bookmark": client.post(f"/bookmark/{msg_id}").status_code,
        "remind": client.post("/reminders", json=remind).status_code,
        "unread": client.post(f"/mark_unread/{msg_id}").status_code,
    }


def test_late_joiner_cannot_reach_earlier_messages_by_id(people):
    before = _message(JOINED - 1)
    assert set(_by_id(people["late"], before).values()) == {404}
    assert set(_by_id(people["founder"], before).values()) == {200}


def test_late_joiner_reaches_messages_from_when_they_joined(people):
    assert set(_by_id(people["late"], _message(JOINED)).values()) == {200}
    assert set(_by_id(people["late"], _message(JOINED + 1)).values()) == {200}


def test_public_channels_have_no_cutoff(people):
    old = _message(1.0, channel="general")
    assert set(_by_id(people["late"], old).values()) == {200}


@pytest.mark.parametrize("msg_id", [0, 999, 2**63 - 1, 2**63, 10**40])
def test_ids_that_name_nothing_are_not_found(people, msg_id):
    assert set(_by_id(people["founder"], msg_id).values()) == {404}


def test_outsider_is_told_the_same_as_for_a_missing_message(people):
    private = people["outsider"].get(f"/message/{_message(JOINED + 1)}")
    missing = people["outsider"].get("/message/999")
    assert private.status_code == missing.status_code == 404
    assert private.data == missing.data


def test_quoted_parent_may_be_deleted(people):
    gone = _message(JOINED + 1, deleted=1)
    resp = people["late"].get(f"/message/{gone}")
    assert resp.status_code == 200
    assert resp.get_json()["deleted"] == 1
    # The channel stays out of the answer, as it always has.
    assert set(resp.get_json()) == {"id", "sender", "content", "filename", "deleted"}


def test_late_joiner_sees_only_later_pins(people):
    before, after = _message(JOINED - 1), _message(JOINED + 1)
    people["founder"].post(f"/pin/{before}")
    toggled = people["late"].post(f"/pin/{after}").get_json()

    assert [p["id"] for p in toggled] == [after]
    seen = {
        name: {p["id"] for p in people[name].get(f"/pins/{PRIVATE}").get_json()}
        for name in ("founder", "late")
    }
    assert seen == {"founder": {before, after}, "late": {after}}


def test_late_joiner_cannot_fetch_earlier_attachments(people):
    import minimost.chat as chat_mod

    for name, ts in (("old.png", JOINED - 1), ("new.png", JOINED + 1)):
        (chat_mod.UPLOAD_DIR / name).write_bytes(b"x")
        _message(ts, filename=name)
    late, founder = people["late"], people["founder"]
    assert late.get("/files/old.png").status_code == 404
    assert late.get("/files/new.png").status_code == 200
    assert founder.get("/files/old.png").status_code == 200

    # Posted again after they joined, the same file is theirs to see.
    _message(JOINED + 2, filename="old.png")
    assert late.get("/files/old.png").status_code == 200


# ── Message links: GET /m/<id> and GET /message/<id>/location ─────────────────


def _open_link(client, msg_id):
    """Open a link both ways; return the location, or None if both refuse it."""
    page = client.get(f"/m/{msg_id}")
    resp = client.get(f"/message/{msg_id}/location")
    assert page.status_code == resp.status_code
    embedded = re.search(
        r"const PENDING_MESSAGE = (.*);", page.get_data(as_text=True)
    ).group(1)
    assert json.loads(embedded) == resp.get_json()
    if resp.status_code == 404:
        assert resp.get_json() == {
            "error": "That message was deleted, or you don't have access to it."
        }
        return None
    assert resp.status_code == 200
    return resp.get_json()


def test_link_opens_for_those_who_can_read_the_message(people):
    dm = "dm:founder:late"
    cases = [
        ("outsider", "general", 5.5),
        ("late", PRIVATE, JOINED + 1),
        ("founder", PRIVATE, JOINED - 1),
        ("late", dm, 7.25),
    ]
    for name, channel, ts in cases:
        msg_id = _message(ts, channel=channel)
        assert _open_link(people[name], msg_id) == {
            "id": msg_id,
            "channel": channel,
            "ts": ts,
        }


def test_every_unreadable_message_is_refused_alike(people):
    outsider = people["outsider"]
    assert _open_link(outsider, _message(JOINED + 1)) is None  # private channel
    assert _open_link(outsider, _message(1.0, channel="dm:founder:late")) is None
    assert _open_link(outsider, _message(1.0, "general", deleted=1)) is None
    assert _open_link(outsider, 999) is None
    assert _open_link(outsider, 2**63) is None
    assert _open_link(people["late"], _message(JOINED - 1)) is None

    # The whole page is the same too, not only the part the client reads.
    # The CSP nonce differs on every response, so it gives nothing away.
    nonce = re.compile(rb'nonce="[^"]+"')
    private = outsider.get(f"/m/{_message(JOINED + 1)}")
    missing = outsider.get("/m/999")
    assert nonce.sub(b"", private.data) == nonce.sub(b"", missing.data)


def test_a_refused_link_is_not_an_access_denied_event(people):
    import minimost.audit as audit_mod

    people["outsider"].get(f"/m/{_message(JOINED + 1)}")
    log = Path(audit_mod.AUDIT_LOG)
    assert not log.exists() or "access_denied" not in log.read_text()


def test_links_need_an_account(client):
    for path in ("/m/1", "/message/1/location"):
        resp = client.get(path)
        assert (resp.status_code, resp.location) == (302, "/login")


def test_the_app_itself_has_no_target(people):
    page = people["late"].get("/").get_data(as_text=True)
    assert "const PENDING_MESSAGE = null;" in page
