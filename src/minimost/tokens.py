"""
minimost.tokens
===============

Credentials MiniMost sends when it makes requests to other services that need
a login — Jira, Confluence, Jenkins, Nexus, a private Bitbucket.

Today the one user is the link-preview fetcher (:mod:`minimost.preview`), so
such links unfurl into a real preview instead of a sign-in page. Anything else
that calls out to a service later should look its credentials up here too
(:func:`auth_header_for`), so one ``minimost tokens add`` covers every use.

Tokens are managed with the ``minimost tokens`` command and stored in
``tokens.json`` in the data root (see :mod:`minimost.paths`), readable
by the server's user only. The running server notices changes on its own; no
restart is needed.

**Matching.** Each token is tied to a *match* of the form::

    [scheme://]host[:port][/path]

e.g. ``jira.example.com:7990``, ``https://ci.example.com/jenkins`` or
``*.example.com``. A URL matches when its host is that host (``*.`` matches
any subdomain), its port is that port (when one is given), its path is under
that path (when one is given) and its scheme is that scheme (when one is
given). When several match, the most specific wins.

This is deliberately *not* a substring test on the URL. Anyone in the chat can
post a link, and the server fetches it: with substring matching, a link such as
``https://attacker.example/?jira:7990`` would carry the Jira token straight to
the attacker. Matching the parsed host and port means a token is only ever
sent to the server it was issued for — and redirects are checked again hop by
hop (see :func:`minimost.preview._SafeRedirectHandler`).

**Kinds of token:**

* ``bearer`` (default) — ``Authorization: Bearer <token>``. Jira / Confluence
  / Bitbucket Data Center personal access tokens.
* ``basic`` — ``Authorization: Basic …`` from a ``user:token`` pair. Jenkins
  API tokens, Nexus user tokens, Atlassian Cloud (``email:api_token``).
* ``header`` — the token as the value of a header you name, for services that
  use their own (e.g. ``PRIVATE-TOKEN`` for GitLab).
"""

import base64
import json
import logging
import os
import re
import urllib.parse

from .paths import data_dir

_log = logging.getLogger(__name__)

# A file name, not a secret: bandit flags any "token" string constant.
TOKEN_FILE_NAME = "tokens.json"  # nosec B105
KINDS = ("bearer", "basic", "header")

_HOST_RE = re.compile(
    r"^(\*\.)?[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)*$"
)
# RFC 7230 token characters: what a header name may be made of.
_HEADER_NAME_RE = re.compile(r"^[!#$%&'*+.^_`|~0-9A-Za-z-]+$")

# (mtime_ns, size) of the file the rules were last read from, and the rules.
_cache = {"stamp": None, "rules": []}


def tokens_path():
    """Absolute path of the token file."""
    return data_dir() / TOKEN_FILE_NAME


# ── Matches ───────────────────────────────────────────────────────────────────


def parse_match(text):
    """Parse a match string into ``{"scheme", "host", "port", "path"}``.

    ``scheme``, ``port`` and ``path`` are ``None`` when not given. The host is
    lower-cased; a trailing ``/`` on the path is dropped.

    :raises ValueError: If *text* is not a usable match.
    """
    text = (text or "").strip()
    if not text:
        raise ValueError("match is empty")
    if "?" in text or "#" in text or "@" in text:
        raise ValueError("match may not contain a query, fragment or user")
    if "://" not in text:
        scheme = None
        parsed = urllib.parse.urlsplit("//" + text)
    else:
        parsed = urllib.parse.urlsplit(text)
        scheme = parsed.scheme.lower()
        if scheme not in ("http", "https"):
            raise ValueError("scheme must be http or https")
    host = (parsed.hostname or "").lower()
    if not _HOST_RE.match(host):
        raise ValueError("'{0}' is not a host name".format(host or text))
    try:
        port = parsed.port
    except ValueError:
        raise ValueError("invalid port") from None
    path = parsed.path.rstrip("/") or None
    return {"scheme": scheme, "host": host, "port": port, "path": path}


def normalise_match(text):
    """Canonical spelling of a match, used as its identity in the file."""
    m = parse_match(text)
    out = "{0}://".format(m["scheme"]) if m["scheme"] else ""
    out += m["host"]
    if m["port"] is not None:
        out += ":{0}".format(m["port"])
    return out + (m["path"] or "")


def _specificity(m):
    """Sort key: a longer, more exact match beats a looser one."""
    return (
        not m["host"].startswith("*."),
        len(m["host"]),
        m["port"] is not None,
        len(m["path"] or ""),
        m["scheme"] is not None,
    )


def _host_matches(pattern, host):
    """*host* is *pattern*, or for ``*.example.com`` any subdomain of it."""
    if pattern.startswith("*."):
        return host.endswith(pattern[1:])
    return host == pattern


def _port_matches(port, scheme, url_port):
    """No port in the rule matches any; otherwise compare the effective port."""
    if port is None:
        return True
    return (url_port or (443 if scheme == "https" else 80)) == port


def _path_matches(prefix, path):
    """Whole path segments only: ``/jenkins`` must not match ``/jenkins-old``."""
    if not prefix:
        return True
    path = path or "/"
    return path == prefix or path.startswith(prefix + "/")


def _matches(m, url):
    try:
        parsed = urllib.parse.urlsplit(url)
        url_port = parsed.port
    except ValueError:
        return False
    scheme = parsed.scheme.lower()
    host = (parsed.hostname or "").lower()
    if scheme not in ("http", "https") or not host:
        return False
    return (
        (not m["scheme"] or m["scheme"] == scheme)
        and _host_matches(m["host"], host)
        and _port_matches(m["port"], scheme, url_port)
        and _path_matches(m["path"], parsed.path)
    )


# ── Storage ───────────────────────────────────────────────────────────────────


def _valid_rule(rule):
    try:
        parse_match(rule["match"])
        return (
            rule["kind"] in KINDS
            and isinstance(rule["token"], str)
            and rule["token"]
            and (rule["kind"] != "header" or _HEADER_NAME_RE.match(rule["header"]))
        )
    except (KeyError, TypeError, ValueError):
        return False


def load_rules():
    """Return the stored rules, re-reading the file only when it changed.

    A missing file means no tokens. An unreadable or malformed file is logged
    and treated as no tokens, so a bad edit can never break previews outright.
    """
    path = tokens_path()
    try:
        st = path.stat()
    except FileNotFoundError:
        _cache.update(stamp=None, rules=[])
        return []
    stamp = (st.st_mtime_ns, st.st_size)
    if stamp == _cache["stamp"]:
        return _cache["rules"]
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        rules = [r for r in data.get("tokens", []) if _valid_rule(r)]
    except (OSError, ValueError, AttributeError) as exc:
        _log.warning("Ignoring unreadable %s: %s", path, exc)
        rules = []
    _cache.update(stamp=stamp, rules=rules)
    return rules


def generation():
    """An opaque value that changes whenever the token file does.

    :mod:`minimost.preview` compares it to drop cached previews fetched
    with the old tokens (typically "please log in" cards).
    """
    load_rules()
    return _cache["stamp"]


def _save_rules(rules):
    """Write *rules* atomically, readable by the owner only.

    Run as root (e.g. ``sudo minimost tokens …``), the file is handed to
    the owner of the data directory — the server's account — so the server can
    read it.
    """
    path = tokens_path()
    tmp = path.with_name(path.name + ".tmp")
    body = json.dumps({"tokens": rules}, indent=2, sort_keys=True) + "\n"
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(body)
        os.chmod(str(tmp), 0o600)
        # POSIX only: Windows has neither, and no root to hand the file over
        # from. Looked up with getattr so the module still imports there.
        geteuid = getattr(os, "geteuid", None)
        chown = getattr(os, "chown", None)
        if geteuid and chown and geteuid() == 0:
            owner = path.parent.stat()
            chown(str(tmp), owner.st_uid, owner.st_gid)
        os.replace(str(tmp), str(path))
    except BaseException:
        if tmp.exists():
            tmp.unlink()
        raise


def add_rule(match, token, kind="bearer", header=None):
    """Store *token* for *match*, replacing any token already stored for it.

    :returns: The normalised match.
    :raises ValueError: If the match, kind, header name or token is invalid.
    """
    norm = normalise_match(match)
    if kind not in KINDS:
        raise ValueError("kind must be one of: " + ", ".join(KINDS))
    token = (token or "").strip()
    if not token:
        raise ValueError("token is empty")
    if any(c in token for c in "\r\n\0"):
        raise ValueError("token may not contain line breaks")
    if kind == "basic" and ":" not in token:
        raise ValueError("a basic token must be given as user:token")
    if kind == "header":
        if not header or not _HEADER_NAME_RE.match(header):
            raise ValueError("--header must name a valid HTTP header")
    else:
        header = None
    rules = [r for r in load_rules() if r["match"] != norm]
    rules.append({"match": norm, "kind": kind, "header": header, "token": token})
    rules.sort(key=lambda r: r["match"])
    _save_rules(rules)
    return norm


def remove_rule(match):
    """Delete the token stored for *match*. Returns ``False`` if there was none."""
    norm = normalise_match(match)
    rules = load_rules()
    kept = [r for r in rules if r["match"] != norm]
    if len(kept) == len(rules):
        return False
    _save_rules(kept)
    return True


# ── Lookup ────────────────────────────────────────────────────────────────────


def rule_for(url):
    """The most specific stored rule matching *url*, or ``None``."""
    best = None
    best_key = None
    for rule in load_rules():
        m = parse_match(rule["match"])
        if _matches(m, url):
            key = _specificity(m)
            if best_key is None or key > best_key:
                best, best_key = rule, key
    return best


def auth_header(rule):
    """The ``(name, value)`` HTTP header that carries *rule*'s token."""
    kind = rule["kind"]
    if kind == "basic":
        raw = base64.b64encode(rule["token"].encode("utf-8")).decode("ascii")
        return "Authorization", "Basic " + raw
    if kind == "header":
        return rule["header"], rule["token"]
    return "Authorization", "Bearer " + rule["token"]


def auth_header_for(url):
    """The ``(name, value)`` header to send with a request to *url*, or ``None``."""
    rule = rule_for(url)
    return auth_header(rule) if rule else None


def mask(token):
    """A token with all but its last four characters hidden, for listings."""
    if len(token) <= 8:
        return "*" * len(token)
    return "*" * 8 + token[-4:]
