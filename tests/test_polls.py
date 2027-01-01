"""Tests for polls."""

import json
import time

import pytest

import minimost.chat as chat_mod
import minimost.presence as presence_mod
from minimost.clean import _prune_orphan_rows
from tests.conftest import _ensure_user


@pytest.fixture
def people(app):
    """Return a function that signs *username* in."""

    def sign_in(username):
        _ensure_user(username)
        client = app.test_client()
        with client.session_transaction() as sess:
            sess["user"] = username
        return client

    return sign_in


@pytest.fixture
def ann(people):
    return people("ann")


@pytest.fixture
def bo(people):
    return people("bo")


def _post(client, channel="general", **form):
    data = {"question": "Lunch?", "option": ["Pizza", "Tacos", "Soup"]}
    data.update(form)
    return client.post("/polls/" + channel, data=data)


def _polls(client, channel="general"):
    return [m for m in client.get("/messages/" + channel).get_json() if m.get("poll")]


def _new(client, channel="general", **form):
    """Post a poll and return its message id and option ids."""
    assert _post(client, channel, **form).status_code == 200
    message = _polls(client, channel)[-1]
    return message["id"], [o["id"] for o in message["poll"]["options"]]


def _vote(client, msg_id, options):
    return client.post("/polls/{0}/vote".format(msg_id), json={"options": options})


def _tally(client):
    return [o["votes"] for o in _polls(client)[-1]["poll"]["options"]]


def test_poll_is_a_message_with_its_options(ann, bo):
    _new(ann)
    message = _polls(bo)[0]
    assert (message["content"], message["sender"]) == ("Lunch?", "ann")
    poll = message["poll"]
    assert [o["label"] for o in poll["options"]] == ["Pizza", "Tacos", "Soup"]
    assert poll["voters"] == 0
    assert not poll["ended"]


def test_same_poll_sent_twice_is_posted_once(ann):
    for _ in range(2):
        assert _post(ann, client_id="abcdefgh1").status_code == 200
    assert len(_polls(ann)) == 1


@pytest.mark.parametrize(
    "form",
    [
        {"question": "  "},
        {"question": "q" * 301},
        {"option": ["only", " "]},
        {"option": ["same", "SAME"]},
        {"option": ["a", "b" * 101]},
        {"option": [str(n) for n in range(21)]},
        {"duration": "-1"},
        {"duration": "inf"},
    ],
)
def test_unusable_polls_are_refused(ann, form):
    response = _post(ann, **form)
    assert response.status_code == 400
    assert response.get_json()["error"]
    assert _polls(ann) == []


def test_votes_can_be_changed_and_taken_back(ann, bo):
    msg_id, (pizza, tacos, _) = _new(ann)
    assert _vote(bo, msg_id, [pizza]).get_json()["options"][0]["voters"] == ["bo"]
    assert _vote(bo, msg_id, [tacos]).status_code == 200
    assert _tally(ann) == [0, 1, 0]
    assert _polls(bo)[0]["poll"]["options"][1]["mine"]
    assert not _polls(ann)[0]["poll"]["options"][1]["mine"]
    assert _vote(bo, msg_id, []).get_json()["voters"] == 0


def test_several_votes_only_where_allowed(ann, bo):
    msg_id, options = _new(ann)
    assert _vote(bo, msg_id, options[:2]).status_code == 400
    msg_id, options = _new(ann, multiple="1")
    poll = _vote(bo, msg_id, options[:2]).get_json()
    assert poll["voters"] == 1
    assert [o["votes"] for o in poll["options"]] == [1, 1, 0]


@pytest.mark.parametrize("options", [[999], "x", None, [True], ["1"], [[1]]])
def test_votes_for_anything_else_are_refused(ann, options):
    msg_id, _ = _new(ann)
    assert _vote(ann, msg_id, options).status_code == 400


def test_option_of_another_poll_is_refused(ann):
    _, (other, *_) = _new(ann)
    msg_id, _ = _new(ann)
    assert _vote(ann, msg_id, [other]).status_code == 400


def test_anonymous_poll_sends_no_names(ann, bo):
    msg_id, (pizza, *_) = _new(ann, anonymous="1")
    _vote(bo, msg_id, [pizza])
    poll = _polls(ann)[0]["poll"]
    assert poll["options"][0]["votes"] == 1
    assert '"bo"' not in json.dumps(poll)


def test_who_may_add_options(ann, bo):
    def add(client, msg_id, label):
        url = "/polls/{0}/options".format(msg_id)
        return client.post(url, json={"label": label}).status_code

    msg_id, _ = _new(ann)
    assert add(bo, msg_id, "Ramen") == 403
    assert add(ann, msg_id, "Ramen") == 200
    assert add(ann, msg_id, " ramen ") == 400
    assert add(ann, msg_id, "") == 400
    msg_id, _ = _new(ann, open_options="1")
    assert add(bo, msg_id, "Ramen") == 200


def test_only_the_author_ends_a_poll_and_only_once(ann, bo):
    msg_id, (pizza, *_) = _new(ann)
    url = "/polls/{0}/close".format(msg_id)
    assert bo.post(url).status_code == 403
    assert ann.post(url).get_json()["ended"]
    assert _vote(bo, msg_id, [pizza]).status_code == 409
    assert ann.post(url).status_code == 409


def test_poll_ends_when_its_time_comes(ann, monkeypatch):
    msg_id, (pizza, *_) = _new(ann, duration="3600")
    assert _vote(ann, msg_id, [pizza]).status_code == 200
    later = time.time() + 3601
    monkeypatch.setattr(chat_mod, "time", lambda: later)
    assert _vote(ann, msg_id, []).status_code == 409
    assert _polls(ann)[0]["poll"]["ended"]


def test_outsiders_cannot_reach_a_poll(ann, bo, people):
    cy = people("cy")
    msg_id, (pizza, *_) = _new(ann, "dm:ann:bo")
    assert _post(cy, "dm:ann:bo").status_code == 403
    assert _vote(cy, msg_id, [pizza]).status_code == 404
    assert _vote(bo, msg_id, [pizza]).status_code == 200


def test_poll_cannot_be_edited_but_can_be_deleted(ann):
    msg_id, (pizza, *_) = _new(ann)
    edit = ann.post("/edit/{0}".format(msg_id), data={"text": "Dinner?"})
    assert edit.status_code == 409
    assert ann.post("/delete/{0}".format(msg_id)).status_code == 200
    assert _vote(ann, msg_id, [pizza]).status_code == 404
    assert _polls(ann) == []


def test_vote_reaches_open_pages(ann, bo):
    msg_id, (pizza, *_) = _new(ann)
    since = _polls(ann)[0]["ts"]
    signal = presence_mod.read_event_signal()
    _vote(bo, msg_id, [pizza])
    assert presence_mod.read_event_signal() > signal
    changed = ann.get("/messages/general?after={0}".format(since)).get_json()
    assert [m["id"] for m in changed] == [msg_id]


def test_deleted_accounts_still_count_as_one_vote_each(ann, bo, people):
    msg_id, (pizza, *_) = _new(ann)
    for client in (bo, people("cy")):
        _vote(client, msg_id, [pizza])
    for name in ("bo", "cy"):
        chat_mod._apply_delete_to_messages(name, "soft")
    option = _polls(ann)[0]["poll"]["options"][0]
    assert option["voters"] == ["Deleted User", "Deleted User"]


def test_retention_takes_the_poll_with_the_message(ann):
    msg_id, (pizza, *_) = _new(ann)
    _vote(ann, msg_id, [pizza])
    db = chat_mod.get_db()
    db.execute("DELETE FROM messages WHERE id = ?", (msg_id,))
    _prune_orphan_rows(db)
    for table in ("polls", "poll_options", "poll_votes"):
        count = db.execute("SELECT COUNT(*) FROM " + table).fetchone()[0]
        assert count == 0, table
    db.close()
