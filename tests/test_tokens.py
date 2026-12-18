"""Tests for minimost.tokens and its use by the link-preview fetcher."""

import base64
import io
import json
import os
import stat
import urllib.request
from unittest.mock import MagicMock, patch

import pytest

import minimost.__main__ as main_mod
import minimost.preview as preview
import minimost.tokens as tokens

# ── Matches ───────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "text, expected",
    [
        ("jira:7990", {"scheme": None, "host": "jira", "port": 7990, "path": None}),
        (
            "HTTPS://Jira.Example.com/",
            {"scheme": "https", "host": "jira.example.com", "port": None, "path": None},
        ),
        (
            "ci.example.com/jenkins/",
            {
                "scheme": None,
                "host": "ci.example.com",
                "port": None,
                "path": "/jenkins",
            },
        ),
        (
            "*.example.com",
            {"scheme": None, "host": "*.example.com", "port": None, "path": None},
        ),
    ],
)
def test_parse_match(text, expected):
    assert tokens.parse_match(text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "",
        "ftp://jira",
        "jira:notaport",
        "jira:99999",
        "jira/?q=1",
        "jira#frag",
        "user@jira",
        "bad host",
        "*",
        "a.*.com",
    ],
)
def test_parse_match_rejects(text):
    with pytest.raises(ValueError):
        tokens.parse_match(text)


@pytest.mark.parametrize(
    "match, url, expected",
    [
        ("jira:7990", "http://jira:7990/browse/X-1", True),
        ("jira:7990", "https://jira:7990/", True),
        ("jira:7990", "http://jira:8080/", False),
        ("jira:7990", "http://jira/", False),
        ("jira", "http://jira:8080/x", True),
        ("jira.example.com:443", "https://jira.example.com/x", True),
        ("jira.example.com:80", "http://jira.example.com/x", True),
        ("https://jira", "http://jira/x", False),
        ("https://jira", "https://jira/x", True),
        ("ci/jenkins", "https://ci/jenkins", True),
        ("ci/jenkins", "https://ci/jenkins/job/a", True),
        ("ci/jenkins", "https://ci/jenkins-old/job/a", False),
        ("ci/jenkins", "https://ci/", False),
        ("*.example.com", "https://jira.example.com/", True),
        ("*.example.com", "https://a.b.example.com/", True),
        ("*.example.com", "https://example.com/", False),
        ("*.example.com", "https://badexample.com/", False),
        ("JIRA", "https://jira/", True),
        # Never a substring test: the match text anywhere else in the URL
        # must not send the token to another host.
        ("jira:7990", "https://evil.example/?jira:7990", False),
        ("jira:7990", "https://evil.example/jira:7990/", False),
        ("jira:7990", "https://jira:7990@evil.example/", False),
        ("jira", "https://jira.evil.example/", False),
        ("jira", "https://evil-jira/", False),
        ("jira", "ftp://jira/", False),
    ],
)
def test_matching(match, url, expected):
    assert tokens._matches(tokens.parse_match(match), url) is expected


def test_most_specific_rule_wins():
    tokens.add_rule("*.example.com", "wild")
    tokens.add_rule("ci.example.com", "host")
    tokens.add_rule("ci.example.com/jenkins", "path")
    tokens.add_rule("https://ci.example.com:443/jenkins", "exact")
    assert tokens.rule_for("https://ci.example.com/jenkins/x")["token"] == "exact"
    assert tokens.rule_for("http://ci.example.com/jenkins/x")["token"] == "path"
    assert tokens.rule_for("http://ci.example.com/other")["token"] == "host"
    assert tokens.rule_for("http://wiki.example.com/")["token"] == "wild"
    assert tokens.rule_for("http://elsewhere.org/") is None


# ── Storage ───────────────────────────────────────────────────────────────────


def test_add_list_remove_round_trip():
    assert tokens.load_rules() == []
    assert tokens.add_rule("Jira:7990/", "tok") == "jira:7990"
    assert tokens.load_rules() == [
        {"match": "jira:7990", "kind": "bearer", "header": None, "token": "tok"}
    ]
    # Same match (spelled differently) replaces rather than duplicates.
    tokens.add_rule("jira:7990", "tok2")
    assert [r["token"] for r in tokens.load_rules()] == ["tok2"]
    assert tokens.remove_rule("JIRA:7990") is True
    assert tokens.remove_rule("jira:7990") is False
    assert tokens.load_rules() == []


@pytest.mark.skipif(
    os.name == "nt", reason="Windows has no POSIX permission bits to check"
)
def test_token_file_is_private():
    tokens.add_rule("jira", "tok")
    mode = stat.S_IMODE(tokens.tokens_path().stat().st_mode)
    assert mode == 0o600


@pytest.mark.parametrize(
    "args",
    [
        ("jira", ""),
        ("jira", "a\nb"),
        ("jira", "nocolon", "basic"),
        ("jira", "tok", "header", None),
        ("jira", "tok", "header", "Bad Header"),
        ("jira", "tok", "magic"),
        ("not a host", "tok"),
    ],
)
def test_add_rule_rejects(args):
    with pytest.raises(ValueError):
        tokens.add_rule(*args)
    assert not tokens.tokens_path().exists()


def test_malformed_file_means_no_tokens():
    tokens.tokens_path().write_text("{not json")
    assert tokens.load_rules() == []
    tokens.tokens_path().write_text(
        json.dumps(
            {
                "tokens": [
                    {"match": "ok", "kind": "bearer", "header": None, "token": "t"},
                    {"match": "bad host", "kind": "bearer", "token": "t"},
                    {"match": "x", "kind": "nope", "token": "t"},
                    "junk",
                ]
            }
        )
    )
    assert [r["match"] for r in tokens.load_rules()] == ["ok"]


def test_generation_changes_with_the_file():
    before = tokens.generation()
    tokens.add_rule("jira", "tok")
    after = tokens.generation()
    assert after != before
    assert tokens.generation() == after


# ── Headers ───────────────────────────────────────────────────────────────────


def test_auth_headers():
    tokens.add_rule("a", "pat")
    tokens.add_rule("b", "bob:secret", "basic")
    tokens.add_rule("c", "glpat", "header", "PRIVATE-TOKEN")
    assert tokens.auth_header_for("https://a/") == ("Authorization", "Bearer pat")
    basic = base64.b64encode(b"bob:secret").decode()
    assert tokens.auth_header_for("https://b/") == ("Authorization", "Basic " + basic)
    assert tokens.auth_header_for("https://c/") == ("PRIVATE-TOKEN", "glpat")
    assert tokens.auth_header_for("https://d/") is None


def test_mask():
    assert tokens.mask("abcdefghijkl1234") == "********1234"
    assert tokens.mask("short") == "*****"


# ── Use by the fetcher ────────────────────────────────────────────────────────


def _captured_request(url):
    """Run preview._fetch(url) and return the Request it sent."""
    resp = MagicMock()
    resp.read.return_value = b"ok"
    resp.__enter__ = lambda s: s
    resp.__exit__ = lambda s, *a: False
    with patch.object(
        preview, "_resolves_to_public_ip", return_value=True
    ), patch.object(preview._OPENER, "open", return_value=resp) as opener:
        preview._fetch(url)
    return opener.call_args.args[0]


def test_fetch_sends_the_matching_token_only():
    tokens.add_rule("jira.example.com:7990", "pat")
    req = _captured_request("https://jira.example.com:7990/browse/X-1")
    assert req.unredirected_hdrs.get("Authorization") == "Bearer pat"
    req = _captured_request("https://other.example.com/?jira.example.com:7990")
    assert "Authorization" not in req.unredirected_hdrs
    assert "Authorization" not in req.headers


def _redirected(from_url, to_url):
    """Build the request urllib would send after *from_url* redirects to
    *to_url*, through the preview opener's redirect handler."""
    req = urllib.request.Request(from_url, headers=preview._HEADERS)
    preview._add_token_header(req, from_url)
    handler = preview._SafeRedirectHandler()
    with patch.object(preview, "_resolves_to_public_ip", return_value=True):
        return handler.redirect_request(req, io.BytesIO(), 302, "Found", {}, to_url)


def test_redirect_to_another_host_drops_the_token():
    tokens.add_rule("jira.example.com", "pat")
    new = _redirected("https://jira.example.com/x", "https://sso.example.org/login")
    assert "Authorization" not in new.unredirected_hdrs
    assert "Authorization" not in new.headers


def test_redirect_within_the_host_keeps_its_token():
    tokens.add_rule("jira.example.com", "pat")
    new = _redirected("https://jira.example.com/x", "https://jira.example.com/y")
    assert new.unredirected_hdrs.get("Authorization") == "Bearer pat"


def test_redirect_to_another_tokened_host_gets_that_hosts_token():
    tokens.add_rule("a.example.com", "token-a")
    tokens.add_rule("b.example.com", "token-b")
    new = _redirected("https://a.example.com/", "https://b.example.com/")
    assert new.unredirected_hdrs.get("Authorization") == "Bearer token-b"


def test_cache_is_dropped_when_tokens_change():
    url = "https://jira.example.com/browse/X-1"
    with patch.object(preview, "_is_safe_url", return_value=True), patch.object(
        preview,
        "_og_preview",
        side_effect=[{"type": "og", "title": "Log in"}, {"type": "og", "title": "X-1"}],
    ), patch.object(preview, "_text_file_preview", return_value={}):
        assert preview.fetch_preview(url)["title"] == "Log in"
        assert preview.fetch_preview(url)["title"] == "Log in"  # cached
        tokens.add_rule("jira.example.com", "pat")
        assert preview.fetch_preview(url)["title"] == "X-1"


# ── CLI ───────────────────────────────────────────────────────────────────────


def _cli(argv, stdin=""):
    with patch("sys.stdin", io.StringIO(stdin)):
        return main_mod._cmd_tokens(argv)


def test_cli_add_list_remove(capsys):
    assert _cli(["add", "jira:7990"], "pat-1234567890\n") == 0
    assert _cli(["add", "https://ci/jenkins", "--basic"], "bob:tok12345678\n") == 0
    assert _cli(["add", "git", "--header", "PRIVATE-TOKEN"], "glpat-abcdefgh\n") == 0
    out = capsys.readouterr().out
    assert "Saved bearer token for jira:7990." in out
    # Warn when the token may go over plain HTTP; not when pinned to https.
    assert "Use https://jira:7990 to prevent that." in out
    assert "Use https://ci/jenkins" not in out

    assert _cli(["list"]) == 0
    out = capsys.readouterr().out
    assert "jira:7990  bearer  ********7890" in out
    assert "https://ci/jenkins  basic  ********5678" in out
    assert "git  header PRIVATE-TOKEN  ********efgh" in out
    assert "pat-1234567890" not in out

    assert _cli(["remove", "jira:7990"]) == 0
    assert _cli(["remove", "jira:7990"]) == 1
    assert [r["match"] for r in tokens.load_rules()] == ["git", "https://ci/jenkins"]


def test_cli_rejects_bad_input(capsys):
    assert _cli(["add", "jira/?x"], "tok\n") == 2
    assert _cli(["add", "jira"], "\n") == 2
    assert "Error:" in capsys.readouterr().err
    assert tokens.load_rules() == []


def test_cli_token_never_taken_as_an_argument():
    with pytest.raises(SystemExit):
        _cli(["add", "jira", "the-token"])


def test_cli_test_reports_rule_and_preview(capsys):
    tokens.add_rule("jira", "pat")
    with patch.object(
        preview, "fetch_preview", return_value={"type": "og", "title": "X-1 Fix it"}
    ):
        assert _cli(["test", "https://jira/browse/X-1"]) == 0
    out = capsys.readouterr().out
    assert "Token: jira (bearer)" in out
    assert "title: X-1 Fix it" in out


def test_main_dispatches_tokens():
    with patch("sys.argv", ["minimost", "tokens", "list"]), patch.object(
        main_mod, "_cmd_tokens", return_value=0
    ) as cmd:
        with pytest.raises(SystemExit) as exc:
            main_mod.main()
    cmd.assert_called_once_with(["list"])
    assert exc.value.code == 0
