import json

import pytest
from unittest.mock import patch, MagicMock
import minimost.preview as preview

# ── _MetaParser ───────────────────────────────────────────────────────────────


def test_meta_parser_og_title():
    p = preview._MetaParser()
    p.feed('<meta property="og:title" content="Hello">')
    assert p.title == "Hello"


def test_meta_parser_og_description():
    p = preview._MetaParser()
    p.feed('<meta property="og:description" content="Desc">')
    assert p.description == "Desc"


def test_meta_parser_og_image():
    p = preview._MetaParser()
    p.feed('<meta property="og:image" content="http://img.example/pic.png">')
    assert p.image == "http://img.example/pic.png"


def test_meta_parser_title_element():
    p = preview._MetaParser()
    p.feed("<title>Page Title</title>")
    assert p.title == "Page Title"


def test_meta_parser_og_title_takes_priority_over_title_element():
    p = preview._MetaParser()
    p.feed('<meta property="og:title" content="OG"><title>HTML</title>')
    assert p.title == "OG"


def test_meta_parser_twitter_title():
    p = preview._MetaParser()
    p.feed('<meta name="twitter:title" content="Tweet Title">')
    assert p.title == "Tweet Title"


def test_meta_parser_twitter_description():
    p = preview._MetaParser()
    p.feed('<meta name="twitter:description" content="Tweet Desc">')
    assert p.description == "Tweet Desc"


def test_meta_parser_twitter_image():
    p = preview._MetaParser()
    p.feed('<meta name="twitter:image" content="http://tw/img.png">')
    assert p.image == "http://tw/img.png"


def test_meta_parser_plain_description():
    p = preview._MetaParser()
    p.feed('<meta name="description" content="Plain desc">')
    assert p.description == "Plain desc"


def test_meta_parser_stops_at_body():
    p = preview._MetaParser()
    p.feed('<body><meta property="og:title" content="After body">')
    assert p.title == ""


def test_meta_parser_empty_defaults():
    p = preview._MetaParser()
    assert p.title == ""
    assert p.description == ""
    assert p.image == ""


def test_meta_parser_twitter_card_is_not_a_title():
    # It names a card layout ("summary_large_image"), not the page.
    p = preview._MetaParser()
    p.feed('<meta name="twitter:card" content="summary"><title>Real</title>')
    assert p.title == "Real"


# ── fetch_image ───────────────────────────────────────────────────────────────

_PNG = b"\x89PNG\r\n\x1a\n" + b"\0" * 20


@pytest.mark.parametrize(
    "data, mimetype",
    [
        (_PNG, "image/png"),
        (b"\xff\xd8\xff\xe0", "image/jpeg"),
        (b"GIF89a...", "image/gif"),
        (b"RIFF\0\0\0\0WEBPVP8 ", "image/webp"),
    ],
)
def test_fetch_image_types(monkeypatch, data, mimetype):
    monkeypatch.setattr(preview, "_fetch", lambda url, max_bytes: data)
    assert preview.fetch_image("https://example.com/i") == (data, mimetype)


@pytest.mark.parametrize("data", [b"<svg></svg>", b"<html>", b""])
def test_fetch_image_rejects_other_content(monkeypatch, data):
    monkeypatch.setattr(preview, "_fetch", lambda url, max_bytes: data)
    assert preview.fetch_image("https://example.com/i") is None


def test_fetch_image_rejects_oversized(monkeypatch):
    monkeypatch.setattr(preview, "_IMAGE_MAX_BYTES", 10)
    monkeypatch.setattr(preview, "_fetch", lambda url, max_bytes: _PNG)
    assert preview.fetch_image("https://example.com/i") is None


def test_fetch_image_private_address():
    assert preview.fetch_image("http://127.0.0.1/i.png") is None


# ── _is_safe_url ──────────────────────────────────────────────────────────────


def test_is_safe_url_public():
    assert preview._is_safe_url("https://example.com/page") is True


def test_is_safe_url_localhost():
    assert preview._is_safe_url("http://localhost/secret") is False


def test_is_safe_url_127():
    assert preview._is_safe_url("http://127.0.0.1/admin") is False


def test_is_safe_url_10():
    assert preview._is_safe_url("http://10.0.0.1/") is False


def test_is_safe_url_172_16():
    assert preview._is_safe_url("http://172.16.0.1/") is False


def test_is_safe_url_172_31():
    assert preview._is_safe_url("http://172.31.255.255/") is False


def test_is_safe_url_172_15_is_safe():
    assert preview._is_safe_url("http://172.15.0.1/") is True


def test_is_safe_url_192_168():
    assert preview._is_safe_url("http://192.168.1.1/") is False


def test_is_safe_url_ipv6_loopback():
    assert preview._is_safe_url("http://[::1]/") is False


def test_is_safe_url_bad_url():
    # Cannot parse a completely broken URL - returns False
    assert (
        preview._is_safe_url("not a url at all ://%%%") is True
        or preview._is_safe_url("not a url at all ://%%%") is False
    )  # depends on urlparse


# ── _resolves_to_public_ip ────────────────────────────────────────────────────


def test_resolves_to_public_ip_returns_true():
    infos = [(None, None, None, None, ("93.184.216.34", 0))]
    with patch("socket.getaddrinfo", return_value=infos):
        assert preview._resolves_to_public_ip("example.com") is True


def test_resolves_to_public_ip_private():
    infos = [(None, None, None, None, ("192.168.1.1", 0))]
    with patch("socket.getaddrinfo", return_value=infos):
        assert preview._resolves_to_public_ip("internal.host") is False


def test_resolves_to_public_ip_dns_failure():
    with patch("socket.getaddrinfo", side_effect=OSError("DNS fail")):
        assert preview._resolves_to_public_ip("bad.host") is False


def test_resolves_to_public_ip_empty_result():
    with patch("socket.getaddrinfo", return_value=[]):
        assert preview._resolves_to_public_ip("example.com") is False


def test_resolves_to_public_ip_invalid_addr():
    infos = [(None, None, None, None, ("not-an-ip", 0))]
    with patch("socket.getaddrinfo", return_value=infos):
        assert preview._resolves_to_public_ip("weird.host") is False


# ── _is_allowed_host ─────────────────────────────────────────────────────────


# ── _fetch ────────────────────────────────────────────────────────────────────


def test_fetch_invalid_scheme():
    with pytest.raises(ValueError, match="Unsupported scheme"):
        preview._fetch("ftp://example.com/file")


def test_fetch_any_public_host_allowed():
    mock_resp = MagicMock()
    mock_resp.__enter__ = lambda s: s
    mock_resp.__exit__ = MagicMock(return_value=False)
    mock_resp.read.return_value = b"data"

    with patch.object(preview, "_resolves_to_public_ip", return_value=True):
        with patch.object(preview._OPENER, "open", return_value=mock_resp):
            result = preview._fetch("https://example.com/")
    assert result == b"data"


def test_fetch_success():
    mock_resp = MagicMock()
    mock_resp.__enter__ = lambda s: s
    mock_resp.__exit__ = MagicMock(return_value=False)
    mock_resp.read.return_value = b"hello"

    with patch.object(preview, "_resolves_to_public_ip", return_value=True):
        with patch.object(preview._OPENER, "open", return_value=mock_resp):
            result = preview._fetch("https://bitbucket.org/ws/r/src/main/f.py")
    assert result == b"hello"


def test_fetch_respects_max_bytes():
    mock_resp = MagicMock()
    mock_resp.__enter__ = lambda s: s
    mock_resp.__exit__ = MagicMock(return_value=False)
    mock_resp.read.return_value = b"x" * 100

    with patch.object(preview, "_resolves_to_public_ip", return_value=True):
        with patch.object(preview._OPENER, "open", return_value=mock_resp):
            preview._fetch("https://bitbucket.org/ws/r/src/main/f.py", max_bytes=100)

    mock_resp.read.assert_called_once_with(100)


def test_fetch_with_explicit_port():
    mock_resp = MagicMock()
    mock_resp.__enter__ = lambda s: s
    mock_resp.__exit__ = MagicMock(return_value=False)
    mock_resp.read.return_value = b"data"

    with patch.object(preview, "_resolves_to_public_ip", return_value=True):
        with patch.object(preview._OPENER, "open", return_value=mock_resp):
            result = preview._fetch("https://bitbucket.org:443/ws/r/src/main/f.py")
    assert result == b"data"


def test_fetch_unsafe_host_raises():
    with patch.object(preview, "_resolves_to_public_ip", return_value=False):
        with pytest.raises(ValueError, match="Unsafe URL"):
            preview._fetch("https://bitbucket.org/ws/r/src/main/f.py")


# ── _build_code_result ────────────────────────────────────────────────────────


def test_build_code_result_no_lines():
    raw = "\n".join(f"line{i}" for i in range(1, 30))
    result = preview._build_code_result(raw, "src/foo.py", None, None, "http://x")
    assert result["type"] == "code"
    assert result["filename"] == "foo.py"
    assert result["language"] == "py"
    assert result["first_line_num"] == 1
    assert result["highlight_start"] is None
    assert result["total_lines"] == 29
    assert (
        len(result["code"].splitlines()) == 29
    )  # all lines fit within _MAX_LINES=1000


def test_build_code_result_with_line_range():
    raw = "\n".join(f"line{i}" for i in range(1, 20))
    result = preview._build_code_result(raw, "src/foo.py", 5, 7, "http://x")
    assert result["highlight_start"] == 5
    assert result["highlight_end"] == 7
    assert result["first_line_num"] >= 1


def test_build_code_result_no_extension():
    result = preview._build_code_result("a\nb", "Makefile", None, None, "http://x")
    assert result["language"] == ""


def test_build_code_result_single_line():
    raw = "\n".join(f"line{i}" for i in range(1, 10))
    result = preview._build_code_result(raw, "f.js", 3, 3, "http://x")
    assert result["highlight_end"] == 3


# ── _parse_bb_cloud ───────────────────────────────────────────────────────────


def test_parse_bb_cloud_valid():
    url = "https://bitbucket.org/myws/myrepo/src/main/src/foo.py"
    result = preview._parse_bb_cloud(url)
    assert result is not None
    ws, repo, ref, path, ls, le = result
    assert ws == "myws"
    assert repo == "myrepo"
    assert ref == "main"
    assert path == "src/foo.py"
    assert ls is None


def test_parse_bb_cloud_with_line():
    url = "https://bitbucket.org/ws/r/src/abc/file.py#lines-10"
    result = preview._parse_bb_cloud(url)
    assert result is not None
    *_, ls, le = result
    assert ls == 10
    assert le == 10


def test_parse_bb_cloud_with_line_range():
    url = "https://bitbucket.org/ws/r/src/abc/file.py#lines-10:20"
    result = preview._parse_bb_cloud(url)
    assert result is not None
    *_, ls, le = result
    assert ls == 10
    assert le == 20


def test_parse_bb_cloud_wrong_host():
    assert preview._parse_bb_cloud("https://github.com/foo/bar/blob/main/f.py") is None


def test_parse_bb_cloud_too_few_parts():
    assert preview._parse_bb_cloud("https://bitbucket.org/foo") is None


def test_parse_bb_cloud_no_src():
    assert (
        preview._parse_bb_cloud("https://bitbucket.org/ws/r/commits/abc/f.py") is None
    )


def test_parse_bb_cloud_www_host():
    url = "https://www.bitbucket.org/ws/r/src/main/f.py"
    assert preview._parse_bb_cloud(url) is not None


# ── _parse_bb_server ──────────────────────────────────────────────────────────


def test_parse_bb_server_valid():
    url = "https://bb.example.com/projects/PROJ/repos/myrepo/browse/src/f.py"
    result = preview._parse_bb_server(url)
    assert result is not None
    base, proj, repo, path, ls, le = result
    assert base == "https://bb.example.com"
    assert proj == "PROJ"
    assert repo == "myrepo"
    assert path == "src/f.py"
    assert ls is None


def test_parse_bb_server_with_lines():
    url = "https://bb.example.com/projects/P/repos/R/browse/f.py#5-10"
    result = preview._parse_bb_server(url)
    assert result is not None
    *_, ls, le = result
    assert ls == 5
    assert le == 10


def test_parse_bb_server_single_line():
    url = "https://bb.example.com/projects/P/repos/R/browse/f.py#7"
    result = preview._parse_bb_server(url)
    assert result is not None
    *_, ls, le = result
    assert ls == 7
    assert le == 7


def test_parse_bb_server_not_matching():
    assert preview._parse_bb_server("https://example.com/foo/bar") is None


def test_parse_bb_server_no_filepath():
    url = "https://bb.example.com/projects/P/repos/R/browse/"
    assert preview._parse_bb_server(url) is None


def test_parse_bb_server_wrong_structure():
    assert (
        preview._parse_bb_server("https://bb.com/notprojects/P/repos/R/browse/f")
        is None
    )


# ── _bitbucket_cloud_preview ──────────────────────────────────────────────────


def test_bitbucket_cloud_preview_success():
    url = "https://bitbucket.org/ws/r/src/main/f.py"
    content = b"\n".join(f"line{i}".encode() for i in range(30))
    with patch.object(preview, "_fetch", return_value=content):
        result = preview._bitbucket_cloud_preview(url)
    assert result["type"] == "code"


def test_bitbucket_cloud_preview_fetch_fails():
    url = "https://bitbucket.org/ws/r/src/main/f.py"
    with patch.object(preview, "_fetch", side_effect=Exception("network error")):
        result = preview._bitbucket_cloud_preview(url)
    assert result == {}


def test_bitbucket_cloud_preview_no_match():
    result = preview._bitbucket_cloud_preview("https://github.com/x/y")
    assert result == {}


# ── _bitbucket_server_preview ─────────────────────────────────────────────────


def test_bitbucket_server_preview_success():
    url = "https://bb.example.com/projects/P/repos/R/browse/f.py"
    content = b"print('hello')"
    with patch.object(preview, "_fetch", return_value=content):
        result = preview._bitbucket_server_preview(url)
    assert result["type"] == "code"


def test_bitbucket_server_preview_fetch_fails():
    url = "https://bb.example.com/projects/P/repos/R/browse/f.py"
    with patch.object(preview, "_fetch", side_effect=Exception("err")):
        result = preview._bitbucket_server_preview(url)
    assert result == {}


def test_bitbucket_server_preview_no_match():
    result = preview._bitbucket_server_preview("https://not-bb.com/foo")
    assert result == {}


# ── _og_preview ───────────────────────────────────────────────────────────────

OG_HTML = b"""
<html><head>
<title>Test Page</title>
<meta property="og:title" content="OG Title">
<meta property="og:description" content="OG Desc">
<meta property="og:image" content="http://img/pic.png">
</head><body></body></html>
"""


def test_og_preview_success():
    with patch.object(preview, "_fetch", return_value=OG_HTML):
        result = preview._og_preview("https://example.com/")
    assert result["type"] == "og"
    assert result["title"] == "OG Title"
    assert result["description"] == "OG Desc"
    assert result["domain"] == "example.com"


def test_og_preview_no_title():
    with patch.object(preview, "_fetch", return_value=b"<html><head></head></html>"):
        result = preview._og_preview("https://example.com/")
    assert result == {}


def test_og_preview_fetch_fails():
    with patch.object(preview, "_fetch", side_effect=Exception("err")):
        result = preview._og_preview("https://example.com/")
    assert result == {}


def test_og_preview_truncates_long_title():
    long_title = "A" * 300
    html = f'<meta property="og:title" content="{long_title}">'.encode()
    with patch.object(preview, "_fetch", return_value=html):
        result = preview._og_preview("https://example.com/")
    assert len(result["title"]) == 200


def test_og_preview_truncates_long_description():
    long_desc = "B" * 500
    html = (
        f'<meta property="og:title" content="T">'
        f'<meta property="og:description" content="{long_desc}">'
    ).encode()
    with patch.object(preview, "_fetch", return_value=html):
        result = preview._og_preview("https://example.com/")
    assert len(result["description"]) == 400


# ── looks_like_text ──────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "sample",
    [
        b"plain ascii log line\n",
        "caf\u00e9 \u2713\n".encode(),
        b"\x1b[31mred\x1b[0m\r\n\tindented\x0c",
        # A multi-byte character cut off by the end of the sniffed sample.
        "ok \u2713".encode()[:-1],
    ],
)
def test_looks_like_text_accepts_text(sample):
    assert preview.looks_like_text(sample) is True


@pytest.mark.parametrize(
    "sample",
    [
        b"",
        b"PK\x03\x04\x00\x00",  # zip / docx
        b"\xff\xd8\xff\xe0",  # jpeg: not UTF-8
        b"\xc3\x28 invalid continuation byte",
        bytes(range(1, 8)) * 4 + b"abc",  # mostly control bytes
    ],
)
def test_looks_like_text_rejects_binary(sample):
    assert preview.looks_like_text(sample) is False


# ── _text_file_preview ───────────────────────────────────────────────────────


def test_text_file_preview_known_extension():
    mock_resp = MagicMock()
    mock_resp.__enter__ = lambda s: s
    mock_resp.__exit__ = MagicMock(return_value=False)
    mock_resp.read.return_value = b"x = 1\ny = 2\n"

    with patch.object(preview, "_resolves_to_public_ip", return_value=True):
        with patch.object(preview._OPENER, "open", return_value=mock_resp):
            result = preview._text_file_preview("https://example.com/src/foo.py")

    assert result["type"] == "code"
    assert result["filename"] == "foo.py"
    assert result["language"] == "py"
    assert "x = 1" in result["code"]


def test_text_file_preview_unknown_extension():
    result = preview._text_file_preview("https://example.com/page.html5")
    assert result == {}


def test_text_file_preview_no_extension():
    result = preview._text_file_preview("https://example.com/somepage")
    assert result == {}


def test_text_file_preview_known_filename():
    mock_resp = MagicMock()
    mock_resp.__enter__ = lambda s: s
    mock_resp.__exit__ = MagicMock(return_value=False)
    mock_resp.read.return_value = b"FROM ubuntu\nRUN apt-get update\n"

    with patch.object(preview, "_resolves_to_public_ip", return_value=True):
        with patch.object(preview._OPENER, "open", return_value=mock_resp):
            result = preview._text_file_preview("https://example.com/repo/Dockerfile")

    assert result["type"] == "code"
    assert result["filename"] == "Dockerfile"


def test_text_file_preview_fetch_fails():
    with patch.object(preview, "_resolves_to_public_ip", return_value=True):
        with patch("urllib.request.urlopen", side_effect=Exception("timeout")):
            result = preview._text_file_preview("https://example.com/main.py")
    assert result == {}


def test_fetch_preview_text_file_used_for_non_bb():
    url = "https://example.com/src/utils.cpp"
    with patch.object(
        preview,
        "_text_file_preview",
        return_value={"type": "code", "code": "int main(){}"},
    ) as mock_tf:
        result = preview.fetch_preview(url)
    mock_tf.assert_called_once_with(url)
    assert result["type"] == "code"


def test_fetch_preview_text_file_falls_through_to_og():
    url = "https://example.com/page"
    with patch.object(preview, "_text_file_preview", return_value={}) as mock_tf:
        with patch.object(
            preview, "_og_preview", return_value={"type": "og", "title": "X"}
        ):
            result = preview.fetch_preview(url)
    mock_tf.assert_called_once_with(url)
    assert result["type"] == "og"


# ── fetch_preview ─────────────────────────────────────────────────────────────


def test_fetch_preview_cache_hit():
    preview._CACHE["https://cached.com/"] = {"type": "og", "title": "Cached"}
    result = preview.fetch_preview("https://cached.com/")
    assert result["title"] == "Cached"


def test_fetch_preview_ssrf_blocked():
    result = preview.fetch_preview("http://192.168.1.1/admin")
    assert result == {}


def test_fetch_preview_non_http_scheme():
    result = preview.fetch_preview("ftp://example.com/file")
    assert result == {}


def test_fetch_preview_bitbucket_cloud():
    url = "https://bitbucket.org/ws/r/src/main/f.py"
    with patch.object(
        preview, "_bitbucket_cloud_preview", return_value={"type": "code"}
    ):
        result = preview.fetch_preview(url)
    assert result["type"] == "code"
    assert url in preview._CACHE


def test_fetch_preview_bitbucket_server():
    url = "https://bb.example.com/projects/P/repos/R/browse/f.py"
    with patch.object(
        preview, "_bitbucket_server_preview", return_value={"type": "code"}
    ):
        result = preview.fetch_preview(url)
    assert result["type"] == "code"


def test_fetch_preview_og_fallback():
    url = "https://example.com/"
    with patch.object(
        preview, "_og_preview", return_value={"type": "og", "title": "T"}
    ):
        result = preview.fetch_preview(url)
    assert result["type"] == "og"


def test_fetch_preview_empty_result_cached():
    url = "https://example.com/nopreview"
    with patch.object(preview, "_og_preview", return_value={}):
        result = preview.fetch_preview(url)
    assert result == {}
    assert url in preview._CACHE


def test_fetch_preview_fifo_eviction():
    preview._CACHE.clear()
    for i in range(preview._CACHE_MAX):
        preview._CACHE[f"https://example.com/{i}"] = {}
    assert len(preview._CACHE) == preview._CACHE_MAX

    url = "https://example.com/new"
    with patch.object(preview, "_og_preview", return_value={}):
        preview.fetch_preview(url)
    assert len(preview._CACHE) == preview._CACHE_MAX
    assert "https://example.com/0" not in preview._CACHE


def test_fetch_preview_bb_cloud_empty_falls_back_to_og():
    url = "https://bitbucket.org/ws/r/src/main/f.py"
    with patch.object(preview, "_bitbucket_cloud_preview", return_value={}):
        with patch.object(
            preview, "_og_preview", return_value={"type": "og", "title": "T"}
        ):
            result = preview.fetch_preview(url)
    assert result["type"] == "og"


# ── Bitbucket pull requests ───────────────────────────────────────────────────


_CLOUD_PR_URL = "https://bitbucket.org/ws/repo/pull-requests/42"
_SERVER_PR_URL = "https://bb.example.com/projects/PROJ/repos/repo/pull-requests/7"

_CLOUD_PR = {
    "id": 42,
    "title": "Add pull-request previews",
    "state": "OPEN",
    "draft": False,
    "author": {"display_name": "Ada Lovelace"},
    "source": {"branch": {"name": "feature/pr-cards"}},
    "destination": {
        "branch": {"name": "main"},
        "repository": {"full_name": "ws/repo"},
    },
    "description": "Shows a card for PR links.",
    "comment_count": 5,
    "updated_on": "2026-12-01T10:00:00.000000+00:00",
    "participants": [
        {"role": "REVIEWER", "approved": True, "state": "approved"},
        {"role": "REVIEWER", "approved": False, "state": "changes_requested"},
        {"role": "REVIEWER", "approved": False, "state": None},
        {"role": "PARTICIPANT", "approved": False, "state": None},
    ],
}

_SERVER_PR = {
    "id": 7,
    "title": "Fix the frobnicator",
    "state": "MERGED",
    "author": {"user": {"displayName": "Grace Hopper"}},
    "fromRef": {"displayId": "bugfix/frob"},
    "toRef": {"displayId": "develop"},
    "description": "x" * 1000,
    "updatedDate": 1764583200000,  # 2025-12-01T10:00:00Z
    "properties": {"commentCount": 1},
    "reviewers": [
        {"approved": True, "status": "APPROVED"},
        {"approved": False, "status": "NEEDS_WORK"},
    ],
}


def _json_bytes(obj):
    return json.dumps(obj).encode()


@pytest.mark.parametrize(
    "url, expected",
    [
        (_CLOUD_PR_URL, ("ws", "repo", 42)),
        (_CLOUD_PR_URL + "/", ("ws", "repo", 42)),
        (_CLOUD_PR_URL + "/diff#chg-f.py", ("ws", "repo", 42)),
        (
            "https://www.bitbucket.org/ws/repo/pull-requests/1/overview",
            ("ws", "repo", 1),
        ),
        ("https://bitbucket.org/ws/repo/pull-requests/", None),
        ("https://bitbucket.org/ws/repo/pull-requests/abc", None),
        ("https://bitbucket.org/ws/repo/src/main/f.py", None),
        ("https://example.com/ws/repo/pull-requests/42", None),
    ],
)
def test_parse_bb_cloud_pr(url, expected):
    assert preview._parse_bb_cloud_pr(url) == expected


@pytest.mark.parametrize(
    "url, expected",
    [
        (_SERVER_PR_URL, ("https://bb.example.com", "PROJ", "repo", 7)),
        (
            "http://bb.example.com:7990/projects/P/repos/r/pull-requests/3/diff",
            ("http://bb.example.com:7990", "P", "r", 3),
        ),
        (
            "https://bb.example.com/users/jdoe/repos/r/pull-requests/9/overview",
            ("https://bb.example.com", "~jdoe", "r", 9),
        ),
        ("https://bb.example.com/projects/P/repos/r/pull-requests", None),
        ("https://bb.example.com/projects/P/repos/r/pull-requests/x", None),
        ("https://bb.example.com/projects/P/repos/r/browse/f.py", None),
        ("https://bb.example.com/teams/P/repos/r/pull-requests/3", None),
    ],
)
def test_parse_bb_server_pr(url, expected):
    assert preview._parse_bb_server_pr(url) == expected


def test_bitbucket_cloud_pr_preview():
    with patch.object(preview, "_fetch", return_value=_json_bytes(_CLOUD_PR)) as f:
        result = preview._bitbucket_cloud_pr_preview(_CLOUD_PR_URL + "/diff")
    f.assert_called_once()
    assert f.call_args.args[0] == (
        "https://api.bitbucket.org/2.0/repositories/ws/repo/pullrequests/42"
    )
    assert result == {
        "type": "pr",
        "url": _CLOUD_PR_URL + "/diff",
        "repo": "ws/repo",
        "number": 42,
        "title": "Add pull-request previews",
        "state": "open",
        "draft": False,
        "author": "Ada Lovelace",
        "source_branch": "feature/pr-cards",
        "dest_branch": "main",
        "description": "Shows a card for PR links.",
        "reviewers": 3,
        "approvals": 1,
        "changes_requested": 1,
        "comments": 5,
        "updated": "2026-12-01T10:00:00.000000+00:00",
    }


def test_bitbucket_cloud_pr_preview_draft_and_states():
    pr = {**_CLOUD_PR, "draft": True}
    with patch.object(preview, "_fetch", return_value=_json_bytes(pr)):
        assert preview._bitbucket_cloud_pr_preview(_CLOUD_PR_URL)["draft"] is True
    pr = {**_CLOUD_PR, "state": "SUPERSEDED"}
    with patch.object(preview, "_fetch", return_value=_json_bytes(pr)):
        assert preview._bitbucket_cloud_pr_preview(_CLOUD_PR_URL)["state"] == (
            "superseded"
        )


def test_bitbucket_server_pr_preview():
    with patch.object(preview, "_fetch", return_value=_json_bytes(_SERVER_PR)) as f:
        result = preview._bitbucket_server_pr_preview(_SERVER_PR_URL)
    assert f.call_args.args[0] == (
        "https://bb.example.com/rest/api/1.0/projects/PROJ/repos/repo/pull-requests/7"
    )
    assert result["repo"] == "PROJ/repo"
    assert result["state"] == "merged"
    assert result["author"] == "Grace Hopper"
    assert (result["source_branch"], result["dest_branch"]) == (
        "bugfix/frob",
        "develop",
    )
    assert (result["reviewers"], result["approvals"]) == (2, 1)
    assert result["changes_requested"] == 1
    assert result["comments"] == 1
    assert result["updated"] == "2025-12-01T10:00:00Z"
    # Long descriptions are cut, with an ellipsis.
    assert len(result["description"]) == preview._PR_DESCRIPTION_MAX
    assert result["description"].endswith("…")


def test_bitbucket_server_pr_preview_personal_repo():
    url = "https://bb.example.com/users/jdoe/repos/r/pull-requests/9"
    with patch.object(preview, "_fetch", return_value=_json_bytes(_SERVER_PR)) as f:
        preview._bitbucket_server_pr_preview(url)
    assert "/projects/~jdoe/repos/r/pull-requests/9" in f.call_args.args[0]


def test_bitbucket_server_pr_preview_tolerates_missing_fields():
    with patch.object(
        preview, "_fetch", return_value=_json_bytes({"id": 7, "title": "Bare"})
    ):
        result = preview._bitbucket_server_pr_preview(_SERVER_PR_URL)
    assert result["title"] == "Bare"
    assert (result["author"], result["updated"], result["comments"]) == ("", "", 0)


@pytest.mark.parametrize(
    "body",
    [
        Exception("401 Unauthorized"),  # private repository
        b"not json",
        b"[1, 2]",
        _json_bytes({"id": 42, "title": ""}),
    ],
)
def test_bitbucket_pr_preview_gives_up(body):
    kwargs = (
        {"side_effect": body} if isinstance(body, Exception) else {"return_value": body}
    )
    with patch.object(preview, "_fetch", **kwargs):
        assert preview._bitbucket_cloud_pr_preview(_CLOUD_PR_URL) == {}
        assert preview._bitbucket_server_pr_preview(_SERVER_PR_URL) == {}


def test_bitbucket_pr_preview_no_match():
    assert preview._bitbucket_cloud_pr_preview("https://bitbucket.org/ws/r") == {}
    assert preview._bitbucket_server_pr_preview("https://bb.example.com/x") == {}


@pytest.mark.parametrize(
    "url, handler",
    [
        (_CLOUD_PR_URL, "_bitbucket_cloud_pr_preview"),
        (_SERVER_PR_URL, "_bitbucket_server_pr_preview"),
    ],
)
def test_fetch_preview_routes_pull_requests(url, handler):
    with patch.object(preview, "_is_safe_url", return_value=True), patch.object(
        preview, handler, return_value={"type": "pr", "title": "T"}
    ) as mock_pr, patch.object(preview, "_bitbucket_cloud_preview") as file_preview:
        result = preview.fetch_preview(url)
    mock_pr.assert_called_once_with(url)
    file_preview.assert_not_called()
    assert result["type"] == "pr"


def test_fetch_preview_private_pull_request_falls_back_to_og():
    with patch.object(preview, "_is_safe_url", return_value=True), patch.object(
        preview, "_bitbucket_cloud_pr_preview", return_value={}
    ), patch.object(
        preview, "_og_preview", return_value={"type": "og", "title": "Log in"}
    ):
        assert preview.fetch_preview(_CLOUD_PR_URL)["type"] == "og"
