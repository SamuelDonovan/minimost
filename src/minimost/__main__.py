"""
minimost.__main__
=================

Command-line entry point for the MiniMost development server.

This module is invoked either through the ``minimost`` console script
installed by ``pip``, or directly with ``python -m minimost``.  It parses
command-line arguments and starts the Flask built-in WSGI server.

.. note::

   The built-in server is intended for **development and small private
   networks** only.  For production use, run MiniMost behind Gunicorn or
   another WSGI server — see :doc:`/deployment`.

Usage::

    # Default: binds to 127.0.0.1:5000
    minimost

    # Accessible from the local network on port 8080
    minimost --host 0.0.0.0 --port 8080

    # Equivalent without installation
    python -m minimost --host 0.0.0.0 --port 8080

    # Generate a password reset URL for a user (admin command)
    minimost reset-password <username> [--expires MINUTES] [--base-url URL]

    # Store a token for a service that needs a login, used e.g. by link
    # previews (admin command)
    minimost tokens add jira.example.com:7990
    minimost tokens list | remove <match> | test <url>
"""

import argparse
import getpass
import logging
import secrets
import sqlite3
import sys
import time

from minimost import create_app


class _DisconnectLogFilter(logging.Filter):
    """Suppress the dev server's traceback for client disconnects mid-stream.

    The SSE endpoint (``GET /events``) holds a long-lived response open. When a
    browser closes it — on tab close, navigation, or the stream's periodic
    recycle — the dev server's next socket write raises ``BrokenPipeError`` and
    draining the request then raises ``ssl.SSLError`` (UNEXPECTED_EOF). On
    OpenSSL 3 that EOF surfaces as a plain ``ssl.SSLError`` rather than the
    ``ssl.SSLEOFError`` Werkzeug lists in ``connection_dropped_errors``, so
    ``run_wsgi`` falls through to its generic handler and logs the full
    traceback via the ``werkzeug`` logger — on *every* disconnect.

    That log call happens inside ``run_wsgi``, so it cannot be intercepted by a
    request handler; we drop it at the logger instead. Only records that are
    BOTH an "Error on request" AND carry a client-disconnect signature are
    suppressed, so genuine application tracebacks are still logged in full.
    """

    _DISCONNECT_SIGNS = (
        "UNEXPECTED_EOF_WHILE_READING",
        "BrokenPipeError",
        "Broken pipe",
        "ConnectionResetError",
        "ConnectionAbortedError",
    )

    def filter(self, record: logging.LogRecord) -> bool:
        message = record.getMessage()
        if "Error on request" not in message:
            return True
        return not any(sign in message for sign in self._DISCONNECT_SIGNS)


def _silence_stream_disconnect_logs() -> None:
    """Attach :class:`_DisconnectLogFilter` to the ``werkzeug`` logger once."""
    logger = logging.getLogger("werkzeug")
    if not any(isinstance(f, _DisconnectLogFilter) for f in logger.filters):
        logger.addFilter(_DisconnectLogFilter())


def main():
    """Parse arguments and dispatch to the appropriate command.

    With no subcommand (or unrecognised first argument), starts the MiniMost
    development server.  Pass ``reset-password`` as the first argument to
    generate a password reset URL instead.

    Command-line arguments (server mode):

    ``--host`` : str, optional
        The IP address or hostname to bind to.  Defaults to ``127.0.0.1``
        (loopback only).  Use ``0.0.0.0`` to accept connections on all
        network interfaces.

    ``--port`` : int, optional
        The TCP port to listen on.  Defaults to ``5000``.

    :raises SystemExit: If unrecognised arguments are passed.
    """
    if len(sys.argv) > 1 and sys.argv[1] == "reset-password":
        _cmd_reset_password(sys.argv[2:])
        return
    if len(sys.argv) > 1 and sys.argv[1] == "tokens":
        sys.exit(_cmd_tokens(sys.argv[2:]))

    parser = argparse.ArgumentParser(
        description="Run the MiniMost server",
        epilog=(
            "Admin commands (run without starting the server):\n"
            "  minimost reset-password <username> [--expires MINUTES] [--base-url URL]\n"
            "                        Generate a one-time password reset URL for a user\n"
            "  minimost tokens add|list|remove|test ...\n"
            "                        Manage tokens for services that need a login\n"
            "                        (Jira, Confluence, Jenkins, ...)\n"
            "\n"
            "Run 'minimost reset-password --help' or\n"
            "'minimost tokens --help' for details."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "--host", default="127.0.0.1", help="Address to listen on (default: 127.0.0.1)"
    )
    parser.add_argument(
        "--port", type=int, default=5000, help="Port to listen on (default: 5000)"
    )
    args = parser.parse_args()

    # create_app() provisions the TLS certificate (shared by every WSGI server)
    # and records the resolved paths in app.config; the dev server just consumes
    # them. Set MINIMOST_SKIP_TLS=1 to serve plain HTTP.
    app = create_app()
    _print_locations()
    # Tell templates they are being served by the connection-closing built-in
    # server so the ``stylesheet`` macro inlines CSS into the page instead of
    # linking it. Under the dev server a separate stylesheet request can be lost
    # to a connection reset on heavy refresh; inlining removes the request
    # entirely. Gunicorn never sets this, so it keeps serving cacheable links.
    app.config["DEV_SERVER"] = True
    cert = app.config.get("TLS_CERT_FILE")
    key = app.config.get("TLS_KEY_FILE")
    ssl_context = (cert, key) if cert and key else None
    # Swallow the BrokenPipe/SSL-EOF traceback the dev server would otherwise log
    # every time a browser closes the long-lived /events SSE connection.
    _silence_stream_disconnect_logs()
    # threaded=True gives every connection its own thread. Without it the
    # built-in server handles one connection at a time — the long-lived /events
    # SSE stream would then block every other request for that tab, and a burst
    # of parallel asset/API requests on load would serialise behind it.
    app.run(
        host=args.host,
        port=args.port,
        debug=False,
        ssl_context=ssl_context,
        threaded=True,
    )


def _print_locations() -> None:
    """Tell the operator where data and settings live, before serving.

    Printed to stderr so it sits with Flask's own startup lines.  Also passes on
    :func:`minimost.paths.legacy_data_notice` when data is still inside the
    Python installation.
    """
    from minimost.paths import data_dir, legacy_data_notice, settings_file

    print(" * Data folder: {0}".format(data_dir()), file=sys.stderr)
    print(" * Settings: {0}".format(settings_file()), file=sys.stderr)
    notice = legacy_data_notice()
    if notice:
        print("WARNING: " + notice, file=sys.stderr)


def _send_reset_dm(username: str, expires_minutes: int) -> None:
    """Insert a system notification DM into the shared message database."""
    from minimost.common import shared_db_path, init_messages_db

    init_messages_db()
    channel = "dm:" + ":".join(sorted(["system", username]))
    minutes_word = "minute" if expires_minutes == 1 else "minutes"
    message = (
        f"A password reset has been requested for your account. "
        f"The reset link will expire in {expires_minutes} {minutes_word}. "
        f"If you did not request this, please contact your administrators."
    )
    db = sqlite3.connect(str(shared_db_path()))
    db.execute("PRAGMA journal_mode=WAL")
    db.execute(
        "INSERT INTO messages (channel, sender, content, content_type, ts)"
        " VALUES (?, ?, ?, ?, ?)",
        (channel, "system", message, "system", time.time()),
    )
    db.commit()
    db.close()


def _cmd_reset_password(argv):
    """Generate a one-time password reset URL for a registered user.

    Stores a cryptographically secure token in ``auth.db``, sends the user a
    system DM notifying them that a reset was requested, and prints the reset
    URL to stdout.

    :param argv: Argument list (everything after ``reset-password``).
    :type argv: list of str
    """
    parser = argparse.ArgumentParser(
        prog="minimost reset-password",
        description="Generate a password reset URL for a registered user",
    )
    parser.add_argument("username", help="Username to generate a reset link for")
    parser.add_argument(
        "--expires",
        type=int,
        default=60,
        metavar="MINUTES",
        help="Minutes until the link expires (default: 60)",
    )
    parser.add_argument(
        "--base-url",
        default="https://127.0.0.1:5000",
        help="Base URL of the server (default: https://127.0.0.1:5000)",
    )
    args = parser.parse_args(argv)

    # Import here to avoid pulling Flask into the top-level import just for the
    # reset-password path, and to ensure auth.db schema is initialised.
    from minimost.database import init_auth_db
    from minimost.auth import AUTH_DB

    _WAL = "PRAGMA journal_mode=WAL"
    init_auth_db()

    db = sqlite3.connect(AUTH_DB)
    db.execute(_WAL)
    # Match case-insensitively and use the stored spelling for the token so the
    # generated link targets the account regardless of the case typed.
    row = db.execute(
        "SELECT username FROM users WHERE username = ? COLLATE NOCASE",
        (args.username,),
    ).fetchone()
    if not row:
        print(f"Error: user '{args.username}' does not exist", file=sys.stderr)
        db.close()
        sys.exit(1)
    username = row[0]

    token = secrets.token_urlsafe(32)
    expires_ts = time.time() + args.expires * 60

    db.execute(
        "INSERT INTO password_reset_tokens (token, username, expires_ts, used)"
        " VALUES (?, ?, ?, 0)",
        (token, username, expires_ts),
    )
    db.commit()
    db.close()

    _send_reset_dm(username, args.expires)

    url = f"{args.base_url.rstrip('/')}/reset-password/{token}"
    minutes_word = "minute" if args.expires == 1 else "minutes"
    print(
        f"Password reset URL for '{username}'"
        f" (expires in {args.expires} {minutes_word}):"
    )
    print(url)


_TOKENS_EPILOG = """\
MiniMost sends a token with its requests to URLs on the matched host — and
port and path, when given. Link previews use them today, so links to sites
that need a login unfurl properly. MATCH is [scheme://]host[:port][/path], e.g.

  minimost tokens add jira.example.com:7990
  minimost tokens add https://ci.example.com/jenkins --basic
  minimost tokens add '*.example.com' --header PRIVATE-TOKEN

The token is prompted for (or read from standard input), never taken as an
argument, so it stays out of your shell history and the process list.

Kinds of token:
  (default)       Authorization: Bearer <token>   Jira / Confluence /
                                                  Bitbucket Data Center PATs
  --basic         user:token as HTTP Basic auth    Jenkins, Nexus, Atlassian Cloud
  --header NAME   the token as the value of NAME

The running server picks up changes by itself. Run this as the account the
server runs as (or as root), with the same MINIMOST_DATA_DIR.
"""


def _read_token(prompt):
    """Read a token without echoing it, or from stdin when that is piped."""
    if sys.stdin.isatty():
        return getpass.getpass(prompt)
    return sys.stdin.readline().strip()


def _tokens_parser():
    """The argument parser for ``minimost tokens``."""
    parser = argparse.ArgumentParser(
        prog="minimost tokens",
        description="Manage the tokens MiniMost uses for services that need a login",
        epilog=_TOKENS_EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    sub = parser.add_subparsers(dest="action", metavar="ACTION")
    sub.required = True

    add = sub.add_parser("add", help="add or replace the token for a site")
    add.add_argument("match", help="[scheme://]host[:port][/path]")
    kind = add.add_mutually_exclusive_group()
    kind.add_argument(
        "--basic",
        action="store_true",
        help="the token is user:token, sent as HTTP Basic auth",
    )
    kind.add_argument(
        "--header", metavar="NAME", help="send the token as the value of header NAME"
    )
    sub.add_parser("list", help="show the stored tokens (masked)")
    rm = sub.add_parser("remove", help="delete the token for a site")
    rm.add_argument("match", help="the match, as shown by 'list'")
    test = sub.add_parser(
        "test", help="show which token a URL would use, and fetch its link preview"
    )
    test.add_argument("url")
    return parser


def _tokens_add(args):
    from minimost import tokens

    if args.header:
        kind_name = "header"
    elif args.basic:
        kind_name = "basic"
    else:
        kind_name = "bearer"
    prompt = "user:token for {0}: " if args.basic else "Token for {0}: "
    token = _read_token(prompt.format(args.match))
    norm = tokens.add_rule(args.match, token, kind_name, args.header)
    print("Saved {0} token for {1}.".format(kind_name, norm))
    if not norm.startswith("https://"):
        print(
            "Note: it is also sent to plain http:// URLs on that host. "
            "Use https://{0} to prevent that.".format(norm.split("://")[-1])
        )
    return 0


def _tokens_list(args):
    from minimost import tokens

    rules = tokens.load_rules()
    if not rules:
        print("No tokens.")
    for rule in rules:
        kind_label = rule["kind"]
        if rule["kind"] == "header":
            kind_label = "header " + rule["header"]
        print(
            "{0}  {1}  {2}".format(
                rule["match"], kind_label, tokens.mask(rule["token"])
            )
        )
    return 0


def _tokens_remove(args):
    from minimost import tokens

    if not tokens.remove_rule(args.match):
        print("No token stored for {0}.".format(args.match), file=sys.stderr)
        return 1
    print("Removed the token for {0}.".format(args.match))
    return 0


def _cmd_tokens(argv):
    """Add, list, remove or test the tokens MiniMost sends to services that
    need a login. See :mod:`minimost.tokens`.

    :param argv: Argument list (everything after ``tokens``).
    :returns: The process exit status.
    """
    from minimost import tokens

    args = _tokens_parser().parse_args(argv)
    actions = {
        "add": _tokens_add,
        "list": _tokens_list,
        "remove": _tokens_remove,
        "test": lambda a: _tokens_test(a.url) or 0,
    }
    try:
        return actions[args.action](args)
    except ValueError as exc:
        print("Error: {0}".format(exc), file=sys.stderr)
        return 2
    except OSError as exc:
        print(
            "Error: could not access {0}: {1}".format(tokens.tokens_path(), exc),
            file=sys.stderr,
        )
        return 1


def _tokens_test(url):
    from minimost import preview, tokens

    rule = tokens.rule_for(url)
    if rule:
        print("Token: {0} ({1})".format(rule["match"], rule["kind"]))
    else:
        print("Token: none matches this URL")
    result = preview.fetch_preview(url)
    if not result:
        print("Preview: none (fetch failed, blocked, or nothing to show)")
        return
    print("Preview: {0}".format(result.get("type")))
    for key in ("title", "state", "filepath", "domain", "description"):
        if result.get(key):
            print("  {0}: {1}".format(key, str(result[key])[:200]))


if __name__ == "__main__":
    main()
