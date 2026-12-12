"""Tests for custom emoji: upload, list, delete, serving, and reacting."""

import io
import sqlite3

import pytest

import minimost.chat as chat_mod
import minimost.common as common_mod

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
GIF = b"GIF89a" + b"\x00" * 32
WEBP = b"RIFF\x00\x00\x00\x00WEBPVP8 " + b"\x00" * 32


def _upload(client, name="blobcat", data=PNG, filename="blobcat.png"):
    return client.post(
        "/emojis",
        data={"name": name, "image": (io.BytesIO(data), filename)},
        content_type="multipart/form-data",
    )


def _as(app, user):
    c = app.test_client()
    with c.session_transaction() as sess:
        sess["user"] = user
    return c


def _send(client, text="hello"):
    client.post("/send/general", data={"text": text})
    db = sqlite3.connect(str(common_mod.shared_db_path()))
    msg_id = db.execute("SELECT MAX(id) FROM messages").fetchone()[0]
    db.close()
    return msg_id


# ── upload ────────────────────────────────────────────────────────────────────


def test_upload_requires_login(client):
    assert _upload(client).status_code == 302


def test_upload_success(alice):
    resp = _upload(alice)
    assert resp.status_code == 201
    body = resp.get_json()
    assert body["name"] == "blobcat"
    assert body["creator"] == "alice"
    assert body["url"].startswith("/emoji_files/")
    assert body["url"].endswith(".png")
    stored = list(chat_mod.EMOJI_DIR.iterdir())
    assert len(stored) == 1


@pytest.mark.parametrize(
    "data,ext",
    [
        (PNG, ".png"),
        (GIF, ".gif"),
        (WEBP, ".webp"),
        (b"\xff\xd8\xff" + b"\x00" * 8, ".jpg"),
    ],
)
def test_upload_type_comes_from_content(alice, data, ext):
    # The browser-supplied filename is ignored; the bytes decide the type.
    resp = _upload(alice, data=data, filename="whatever.txt")
    assert resp.status_code == 201
    assert resp.get_json()["url"].endswith(ext)


def test_upload_rejects_non_image(alice):
    resp = _upload(alice, data=b"<svg onload=alert(1)>", filename="x.svg")
    assert resp.status_code == 400
    assert list(chat_mod.EMOJI_DIR.iterdir()) == []


def test_upload_rejects_missing_file(alice):
    resp = alice.post(
        "/emojis", data={"name": "blobcat"}, content_type="multipart/form-data"
    )
    assert resp.status_code == 400


@pytest.mark.parametrize(
    "name",
    ["a", "x" * 33, "has space", "dots.dots", "_lead", "trail_", "dou__ble", "émoji"],
)
def test_upload_rejects_bad_names(alice, name):
    assert _upload(alice, name=name).status_code == 400


def test_upload_normalises_name(alice):
    resp = _upload(alice, name=":Party_Parrot:")
    assert resp.status_code == 201
    assert resp.get_json()["name"] == "party_parrot"


def test_upload_rejects_builtin_name(alice):
    assert _upload(alice, name="thumbsup").status_code == 400


def test_upload_rejects_duplicate(alice):
    assert _upload(alice).status_code == 201
    assert _upload(alice).status_code == 409
    assert len(list(chat_mod.EMOJI_DIR.iterdir())) == 1


def test_upload_rejects_too_large(alice, monkeypatch):
    monkeypatch.setattr(chat_mod, "_max_emoji_size_bytes", lambda: 16)
    assert _upload(alice).status_code == 413


def test_upload_enforces_total_cap(alice, monkeypatch):
    monkeypatch.setattr(chat_mod, "MAX_CUSTOM_EMOJIS", 1)
    assert _upload(alice, name="one").status_code == 201
    assert _upload(alice, name="two").status_code == 409


# ── list / serve ──────────────────────────────────────────────────────────────


def test_list_requires_login(client):
    assert client.get("/emojis").status_code == 302


def test_list_sorted_by_name(alice):
    _upload(alice, name="zz_zebra")
    _upload(alice, name="aa_alpha")
    names = [e["name"] for e in alice.get("/emojis").get_json()]
    assert names == ["aa_alpha", "zz_zebra"]


def test_serve_file(alice):
    url = _upload(alice).get_json()["url"]
    resp = alice.get(url)
    assert resp.status_code == 200
    assert resp.data == PNG
    assert resp.headers["X-Content-Type-Options"] == "nosniff"


def test_serve_file_requires_login(alice, client):
    url = _upload(alice).get_json()["url"]
    assert client.get(url).status_code == 302


def test_index_embeds_initial_list(alice):
    _upload(alice, name="blobcat")
    html = alice.get("/").get_data(as_text=True)
    assert "INITIAL_CUSTOM_EMOJIS" in html
    assert '"name": "blobcat"' in html


# ── delete ────────────────────────────────────────────────────────────────────


def test_delete_by_creator(alice):
    _upload(alice)
    assert alice.delete("/emojis/blobcat").status_code == 200
    assert alice.get("/emojis").get_json() == []
    assert list(chat_mod.EMOJI_DIR.iterdir()) == []


def test_delete_by_other_user_forbidden(app, alice_and_bob):
    _upload(alice_and_bob)
    bob = _as(app, "bob")
    assert bob.delete("/emojis/blobcat").status_code == 403
    assert len(alice_and_bob.get("/emojis").get_json()) == 1


def test_delete_missing(alice):
    assert alice.delete("/emojis/nope").status_code == 404


def test_delete_removes_reactions_and_bumps_message(alice):
    _upload(alice)
    msg_id = _send(alice)
    alice.post(f"/react/{msg_id}", data={"reaction": ":blobcat:"})
    db = sqlite3.connect(str(common_mod.shared_db_path()))
    before = db.execute(
        "SELECT reactions_ts FROM messages WHERE id=?", (msg_id,)
    ).fetchone()[0]
    db.close()

    alice.delete("/emojis/blobcat")

    db = sqlite3.connect(str(common_mod.shared_db_path()))
    rows = db.execute(
        "SELECT * FROM reactions WHERE message_id=?", (msg_id,)
    ).fetchall()
    after = db.execute(
        "SELECT reactions_ts FROM messages WHERE id=?", (msg_id,)
    ).fetchone()[0]
    db.close()
    assert rows == []
    assert after > before


# ── reactions ─────────────────────────────────────────────────────────────────


def test_react_with_custom_emoji(alice):
    _upload(alice)
    msg_id = _send(alice)
    resp = alice.post(f"/react/{msg_id}", data={"reaction": ":blobcat:"})
    assert resp.status_code == 200
    assert resp.get_json() == {":blobcat:": ["alice"]}
    # Toggles off again.
    resp = alice.post(f"/react/{msg_id}", data={"reaction": ":blobcat:"})
    assert resp.get_json() == {}


def test_react_with_unknown_custom_emoji(alice):
    msg_id = _send(alice)
    resp = alice.post(f"/react/{msg_id}", data={"reaction": ":nope:"})
    assert resp.status_code == 400


@pytest.mark.parametrize("reaction", [":Bad:", "::", ":a b:", "blobcat"])
def test_react_rejects_malformed_custom_key(alice, reaction):
    _upload(alice)
    msg_id = _send(alice)
    resp = alice.post(f"/react/{msg_id}", data={"reaction": reaction})
    assert resp.status_code == 400


def test_react_can_remove_reaction_for_deleted_emoji(alice):
    # A leftover row (e.g. from a race with the delete) can still be toggled off.
    msg_id = _send(alice)
    db = sqlite3.connect(str(common_mod.shared_db_path()))
    db.execute(
        "INSERT INTO reactions (message_id, emoji, reactor) VALUES (?, ':gone:', 'alice')",
        (msg_id,),
    )
    db.commit()
    db.close()
    resp = alice.post(f"/react/{msg_id}", data={"reaction": ":gone:"})
    assert resp.status_code == 200
    assert resp.get_json() == {}


def test_builtin_reactions_still_work(alice):
    msg_id = _send(alice)
    resp = alice.post(f"/react/{msg_id}", data={"reaction": "thumbsup"})
    assert resp.get_json() == {"thumbsup": ["alice"]}
