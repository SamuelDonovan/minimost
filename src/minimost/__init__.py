"""
minimost
========

Flask application factory for the MiniMost chat platform.

This module is the primary entry point for the MiniMost application. It exposes
:func:`create_app`, which constructs a fully-configured :class:`flask.Flask`
instance ready to serve HTTP requests.

Typical usage in development::

    from minimost import create_app

    app = create_app()
    app.run(host="127.0.0.1", port=5000)

Typical usage with a WSGI server such as Gunicorn::

    gunicorn "minimost:create_app()" --config gunicorn.conf.py

Module-level attributes
-----------------------
_APP_VERSION : str
    The package version string, resolved once at import time by
    :func:`_read_version`.  Available in every Jinja2 template as
    ``{{ app_version }}``.
"""

import hashlib
import os
import secrets
import threading
import time
from contextlib import suppress
from datetime import timedelta
from pathlib import Path

from flask import (
    Flask,
    abort,
    current_app,
    g,
    jsonify,
    render_template,
    request,
    send_file,
    session,
)

from . import audit
from . import auth as auth_mod
from . import calls as calls_mod
from . import chat as chat_mod
from . import common, presence

# Imported for its import-time side effect: it initialises auth.db at module
# load. Not referenced directly, so ruff/pyflakes would otherwise flag it.
from . import database  # noqa: F401
from .auth import auth_bp
from .calls import calls_bp
from .chat import chat_bp
from .events import events_bp
from .meetings import meetings_bp
from .polls import polls_bp
from .rooms import rooms_bp
from .paths import data_dir, settings_file
from .presence import presence_bp
from .scheduled import scheduled_bp, start_dispatcher

# Fail-safe fallback for the session inactivity timeout, used only when
# settings.json cannot be read. It is the ASD STIG APSC-DV-000070 value (15
# minutes), so an unreadable config fails closed to the compliant baseline
# rather than to a permissive window. The operative window is configured via
# ``session_idle_minutes`` in settings.json (see :func:`_session_idle_seconds`).
# With a single, non-privileged user role the 10-minute privileged bound
# (APSC-DV-000080) collapses onto the same value.
_SESSION_IDLE_SECONDS = 15 * 60

# Generic, non-revealing error messages shown to users (ASD STIG APSC-DV-002880:
# error messages must not reveal information an adversary could exploit, and
# APSC-DV-002890: detail is for administrators only). The detail — stack traces
# and the like — stays in the server logs, never the response body.
_GENERIC_ERROR_MESSAGES = {
    400: "Bad request.",
    403: "You do not have permission to access this resource.",
    404: "The requested resource was not found.",
    405: "Method not allowed.",
    413: "The request is too large.",
    429: "Too many requests. Please slow down and try again.",
    500: "An internal error occurred. Please try again later.",
}

# Endpoints the frontend hits automatically on timers — the SSE stream (and its
# periodic reconnect), the presence heartbeat, the sidebar badge pollers, and
# the in-call signal/state pollers. These are background traffic, NOT user
# interaction, so they must not refresh the inactivity timer; otherwise an
# unattended-but-open tab would never time out. Every *other* authenticated
# endpoint counts as activity. A newly added poller must be listed here.
_PASSIVE_ENDPOINTS = frozenset(
    {
        "static",
        "events.events",
        "presence.presence",
        "presence.typing_get",
        "presence.presence_override_get",
        "chat.online_users",
        "chat.unread_count",
        "chat.channel_unreads",
        "chat.mentions",
        "chat.dms",
        "chat.preview_image",
        "calls.incoming_calls",
        "calls.get_signals",
        "calls.call_state",
        "calls.get_share_signals",
        "rooms.list_rooms",
    }
)


def _read_version() -> str:
    """Return the package version string.

    The version lives in :mod:`minimost._version`, which ships inside the
    package and is therefore importable from an installed wheel and on every
    supported Python version (unlike ``importlib.metadata``, which is 3.8+).
    The same module is the build-time source of truth via the dynamic-version
    config in ``pyproject.toml``.

    If the module cannot be imported for any reason, the string ``"unknown"``
    is returned so the application always has a displayable value.

    :returns: The version string, for example ``"0.1.0"``, or ``"unknown"``
              if the version cannot be determined.
    :rtype: str
    """
    with suppress(Exception):
        from ._version import __version__

        return __version__
    return "unknown"


_APP_VERSION = _read_version()

# settings.json in the data root (the bundled one in a source checkout); see
# minimost.paths.settings_file.
_SETTINGS_FILE = settings_file()


def _max_upload_size_mb() -> int:
    """Return the configured max upload size in MB, read from ``settings.json``."""
    import json

    with suppress(Exception):
        data = json.loads(_SETTINGS_FILE.read_text())
        value = data.get("max_upload_size_mb")
        if isinstance(value, (int, float)) and value > 0:
            return int(value)
    return 25


def _max_avatar_size_mb() -> int:
    """Return the configured max avatar size in MB, read from ``settings.json``."""
    import json

    with suppress(Exception):
        data = json.loads(_SETTINGS_FILE.read_text())
        value = data.get("max_avatar_size_mb")
        if isinstance(value, (int, float)) and value > 0:
            return int(value)
    return 5


def _ratelimit_enabled() -> bool:
    """Return whether abuse rate limiting is on.

    Read from the ``rate_limit_enabled`` key in ``settings.json`` so an operator
    can disable the in-process DoS throttles (e.g. when a reverse proxy already
    enforces stricter limits). A read/parse error fails safe by keeping the
    throttles on.
    """
    import json

    with suppress(Exception):
        data = json.loads(_SETTINGS_FILE.read_text())
        value = data.get("rate_limit_enabled")
        if isinstance(value, bool):
            return value
    return True


def _stun_port() -> int:
    """Return the configured STUN UDP port, read from ``settings.json``.

    The bundled STUN server lets LAN WebRTC peers gather a real-IP
    server-reflexive candidate, avoiding the mDNS ``.local`` host-candidate
    resolution that otherwise breaks calls on LANs without avahi/Bonjour.
    """
    import json

    from .stun import DEFAULT_STUN_PORT

    with suppress(Exception):
        data = json.loads(_SETTINGS_FILE.read_text())
        value = data.get("stun_port")
        if isinstance(value, int) and 0 < value < 65536:
            return value
    return DEFAULT_STUN_PORT


def _session_idle_seconds() -> int:
    """Return the session inactivity timeout in seconds.

    Read from the ``session_idle_minutes`` key in ``settings.json`` so an
    operator can lengthen (or shorten) the idle window without code changes. A
    value of ``0`` (or any non-positive value) **disables** the idle logout
    entirely and returns ``0``. A missing or malformed value falls back to
    :data:`_SESSION_IDLE_SECONDS`. ``bool`` is rejected explicitly because
    ``True``/``False`` are ``int`` instances in Python.

    See ``settings.json`` for the shipped default and the STIG Compliance page
    in the docs for the value required by APSC-DV-000070 (disabling the timeout
    does not satisfy that control).
    """
    import json

    with suppress(Exception):
        data = json.loads(_SETTINGS_FILE.read_text())
        value = data.get("session_idle_minutes")
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            # 0 (or any non-positive value) disables the idle logout entirely.
            return int(value * 60) if value > 0 else 0
    return _SESSION_IDLE_SECONDS


def _provision_tls(app) -> None:
    """Generate the self-signed TLS cert/key once, for any WSGI server.

    Historically only the development server and the bundled Gunicorn config
    generated certificates, so running MiniMost under another WSGI server
    (waitress, uWSGI, mod_wsgi, …) silently meant no HTTPS — and therefore no
    voice/video calling.  Doing it here means *any* server that loads
    ``minimost:create_app()`` gets certificates provisioned, with no
    server-specific glue.

    Generation is idempotent (see :func:`minimost.certs.ensure_certs`) and the
    resolved paths are stored in ``app.config['TLS_CERT_FILE']`` and
    ``['TLS_KEY_FILE']`` so a launcher can point its TLS listener at them.  Note
    that generating the files does **not** terminate TLS — the WSGI server still
    has to be configured to serve HTTPS using these paths.

    Set ``MINIMOST_SKIP_TLS=1`` to skip generation entirely, e.g. when TLS is
    terminated upstream by a reverse proxy, or under the test suite.

    :param app: The Flask application whose config receives the cert paths.
    """
    if os.environ.get("MINIMOST_SKIP_TLS"):
        return
    from .certs import default_cert_dir, ensure_certs

    # Provision into the fixed data root (the same place secret.key and the
    # users/ databases live), NOT the process working directory. A fixed
    # location means the CA a client imported keeps validating the served leaf
    # no matter which directory the server is later launched from.
    cert, key = ensure_certs(default_cert_dir())
    if cert and key:
        app.config["TLS_CERT_FILE"] = str(cert)
        app.config["TLS_KEY_FILE"] = str(key)


def _register_template_globals(app, upload_mb, avatar_mb, stun):
    """Register the Jinja globals and the static cache-busting/inlining helpers.

    Kept together (and holding the per-app inline cache as a closure) so the
    application factory can wire up template support in a single call.
    """

    # Cache-bust tokens, keyed by path and refreshed when the file's mtime
    # changes so the (relatively expensive) content hash is computed only after
    # an edit rather than on every ``url_for``.
    _asset_version_cache: dict[str, tuple[float, str]] = {}

    def _asset_version(asset: Path) -> str:
        """Return a short content hash used to bust a static asset's cache.

        A hash of the file's bytes changes exactly when the content changes,
        which is all cache-busting needs. It is deliberately *not* the file's
        modification time: an mtime is a Unix timestamp that leaks the
        deploy/build time into every page (flagged by DAST as an information
        disclosure), whereas a content digest reveals nothing.
        """
        stat = asset.stat()
        cached = _asset_version_cache.get(str(asset))
        if cached is None or cached[0] != stat.st_mtime:
            digest = hashlib.sha256(asset.read_bytes()).hexdigest()[:12]
            cached = (stat.st_mtime, digest)
            _asset_version_cache[str(asset)] = cached
        return cached[1]

    @app.url_defaults
    def _static_cache_bust(endpoint, values):
        """Append ``?v=<hash>`` to ``static`` URLs for cache-busting.

        With assets cached for a day (see ``SEND_FILE_MAX_AGE_DEFAULT``), a
        plain ``/static/styles.css`` URL could serve a stale copy after an edit
        or upgrade. Keying the URL on a hash of the file's contents changes it
        the instant the file changes, so the browser fetches the new bytes
        immediately while still caching aggressively in between. Applies to every
        ``url_for('static', filename=...)`` call, so all templates benefit.
        """
        static_folder = app.static_folder
        if endpoint != "static" or "filename" not in values or not static_folder:
            return
        with suppress(Exception):
            asset = Path(static_folder) / values["filename"]
            values["v"] = _asset_version(asset)

    # Inline a static asset's bytes directly into the page (see the
    # ``stylesheet`` macro in templates/_assets.html). On the built-in dev
    # server every response carries ``Connection: close`` and Chrome can still
    # lose a *separate* asset request to a connection reset under heavy refresh
    # stress — a separate request is the only thing that can be lost. The HTML
    # document request is the one the navigation is already riding on, so it
    # never fails; CSS carried *inside* that document therefore cannot fail to
    # load. The result is keyed on mtime so an edit is picked up immediately,
    # and only ever used on the dev server (``dev_server`` is True), so Gunicorn
    # keeps serving cacheable, separately-requested stylesheets.
    # Returns the raw file text; the template marks it safe with ``| safe`` so
    # there is no need to import a Markup wrapper.
    _inline_cache: dict[str, tuple[float, str]] = {}

    def _inline_static(filename: str) -> str:
        path = Path(app.static_folder or "") / filename
        mtime = path.stat().st_mtime
        cached = _inline_cache.get(filename)
        if cached is None or cached[0] != mtime:
            cached = (mtime, path.read_text(encoding="utf-8"))
            _inline_cache[filename] = cached
        return cached[1]

    # Exposed as environment globals (not a context processor) so the
    # ``stylesheet`` macro can use them even though it is imported without
    # context. ``dev_server`` is a *function* read live at render time rather
    # than a bare value: Jinja caches imported macros and would otherwise freeze
    # whatever the value happened to be at the first render, so the dev-server
    # entry point (minimost.__main__) must be able to flip ``app.config`` and
    # have every subsequent render see it regardless of import timing.
    app.config.setdefault("DEV_SERVER", False)
    app.jinja_env.globals["inline_static"] = _inline_static
    app.jinja_env.globals["csp_nonce"] = _csp_nonce
    app.jinja_env.globals["dev_server"] = lambda: app.config["DEV_SERVER"]

    def _csrf_token() -> str:
        """Return a per-session CSRF token, generating one if absent."""
        if "_csrf_token" not in session:
            session["_csrf_token"] = secrets.token_hex(32)
        return session["_csrf_token"]  # type: ignore[return-value]

    app.jinja_env.globals["csrf_token"] = _csrf_token

    @app.context_processor
    def inject_globals():
        """Inject global template variables."""
        return {
            "app_version": _APP_VERSION,
            "max_upload_mb": upload_mb,
            "max_avatar_mb": avatar_mb,
            "max_message_chars": chat_mod.MAX_MESSAGE_LEN,
            "stun_port": stun,
        }


def _enforce_idle_timeout():
    """Terminate an authenticated session after inactivity (APSC-DV-000070).

    Runs before every request. For a logged-in session it compares the
    time since the last *user-initiated* request against the configured
    idle window (``SESSION_IDLE_SECONDS``, from ``session_idle_minutes`` in
    settings.json); once exceeded, the session is cleared (logging the user
    out) and the timeout is audited. The check fires on background polls too
    — so an idle, unattended tab is logged out by its own next heartbeat —
    but only genuine interaction (any endpoint not in
    :data:`_PASSIVE_ENDPOINTS`) refreshes the timer.

    A configured window of ``0`` disables the idle logout entirely: the
    session is kept (and marked permanent) and never terminated for
    inactivity.
    """
    user = session.get("user")
    if not user:
        return
    session.permanent = True
    idle_seconds = current_app.config["SESSION_IDLE_SECONDS"]
    if idle_seconds <= 0:
        return
    now = time.time()
    last = session.get("_last_active")
    if last is not None and (now - last) > idle_seconds:
        session.clear()
        audit.log_event("session_timeout", "success", user=user)
        # Mirror login_required's behaviour: send the caller to /login. A
        # fetch() poll follows the redirect, sees the login page, and the
        # frontend navigates there — the same path as any invalid session.
        return auth_mod.redirect_to_login()
    if request.endpoint not in _PASSIVE_ENDPOINTS:
        session["_last_active"] = now


def _enforce_session_epoch():
    """Reject a session revoked by "sign out everywhere", or whose account is gone.

    Runs before every request. A logged-in session whose ``_epoch`` no longer
    matches the account's (see :func:`minimost.auth.session_epoch`) was issued
    before the user signed out everywhere, or for an account since deleted: it
    is cleared, the revocation is audited, and the caller is sent to ``/login``
    — the same response as an idle timeout.
    """
    user = session.get("user")
    if not user or auth_mod.session_is_current(user, session.get("_epoch")):
        return None
    session.clear()
    audit.session_revoked(user)
    return auth_mod.redirect_to_login()


def _require_json_object():
    """Refuse a JSON body that is not an object.

    Every endpoint reads named fields from one; a list or a bare number made
    each of them fail with a server error.
    """
    if request.is_json and request.content_length:
        data = request.get_json(silent=True)
        if data is not None and not isinstance(data, dict):
            abort(400)


def _enforce_csrf():
    # Only validate on state-changing methods and only when CSRF is enabled.
    if not current_app.config.get("CSRF_ENABLED", True):
        return
    if request.method in ("GET", "HEAD", "OPTIONS", "TRACE"):
        return
    # Chat and presence routes are API endpoints protected by session auth;
    # CSRF validation applies only to the HTML form routes in the auth blueprint.
    if request.blueprint != "auth":
        return
    expected = session.get("_csrf_token", "")
    submitted = request.form.get("csrf_token", "")
    if not expected or not secrets.compare_digest(expected, submitted):
        abort(403)


def _audit_access_denied(response):
    """Record access-control denials (forbidden resource / failed CSRF).

    A single hook on the response captures every 401/403 the app emits —
    the CSRF rejection in :func:`_enforce_csrf`, the explicit
    ``"forbidden", 403`` returns guarding channel/DM access, and any
    ``abort(403)`` — without threading an audit call through each route.
    Only the method and path are logged (no bodies, no query string), so
    no message content or token is written to the trail.
    """
    if response.status_code in (401, 403):
        audit.access_denied(
            session.get("user"),
            "{0} {1}".format(request.method, request.path),
        )
    return response


def _csp_nonce() -> str:
    """Return the current response's CSP nonce, creating it on first use.

    Templates put it on their inline ``<script>`` and ``<style>`` elements, and
    :func:`_security_headers` names it in the policy.
    """
    if "csp_nonce" not in g:
        g.csp_nonce = secrets.token_urlsafe(16)
    return g.csp_nonce


def _security_headers(response):
    """Add defensive HTTP response headers (APSC-DV-002500 and related).

    - ``X-Frame-Options: DENY`` and ``frame-ancestors 'none'`` in the CSP
      stop the UI being framed (clickjacking).
    - ``X-Content-Type-Options: nosniff`` stops MIME sniffing.
    - ``Referrer-Policy`` keeps the (token-bearing) URL out of referrers.
    - A conservative ``Content-Security-Policy`` constrains where scripts,
      styles, images, media and connections may come from. Inline ``<script>``
      and ``<style>`` elements run only if they carry this response's nonce
      (:func:`_csp_nonce`); inline event handlers and ``style`` attributes
      never do, so injected markup cannot execute.
    - ``Cache-Control: no-store`` keeps pages and API responses, which hold
      private messages and CSRF tokens, out of browser and proxy caches. Static
      files and uploads set their own value and stay cacheable.
    - The ``Cross-Origin-*-Policy`` trio isolates MiniMost's browsing context
      and resources from other origins (Spectre-class side channels and
      cross-origin embedding). Everything the app loads is same-origin (the CSP
      is ``'self'``) or a same-origin ``data:``/``blob:`` URL, so
      ``require-corp``/``same-origin`` do not block any legitimate request.
    - ``Permissions-Policy`` denies the browser features MiniMost never uses
      and scopes the ones it does (camera, microphone and screen capture for
      the WebRTC calling feature) to same-origin documents only.
    - ``Strict-Transport-Security`` is sent only when MiniMost actually
      serves TLS (the same condition that gates the Secure cookie), so a
      plain-HTTP reverse-proxy or the test suite is unaffected.

    ``setdefault`` is used so a route that sets its own value (e.g. the
    service worker's ``Content-Type``) is never overridden.
    """
    nonce = g.get("csp_nonce")
    inline = " 'nonce-{0}'".format(nonce) if nonce else ""
    response.headers.setdefault("Cache-Control", "no-store")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    response.headers.setdefault(
        "Content-Security-Policy",
        "default-src 'self'; "
        "script-src 'self'{0}; "
        "style-src 'self'{0}; "
        "img-src 'self' data: blob:; "
        "media-src 'self' blob:; "
        "connect-src 'self'; "
        "worker-src 'self'; "
        "base-uri 'self'; "
        "form-action 'self'; "
        "frame-ancestors 'none'".format(inline),
    )
    response.headers.setdefault("Cross-Origin-Opener-Policy", "same-origin")
    response.headers.setdefault("Cross-Origin-Embedder-Policy", "require-corp")
    response.headers.setdefault("Cross-Origin-Resource-Policy", "same-origin")
    response.headers.setdefault(
        "Permissions-Policy",
        "camera=(self), microphone=(self), display-capture=(self), "
        "geolocation=(), payment=(), usb=(), interest-cohort=()",
    )
    if not os.environ.get("MINIMOST_SKIP_TLS"):
        response.headers.setdefault(
            "Strict-Transport-Security",
            "max-age=31536000; includeSubDomains",
        )
    return response


def _signal_state_change(response):
    """Wake held-open SSE streams after a state-changing request.

    The push stream (:mod:`minimost.events`) watches a shared counter rather
    than re-querying on a timer; bumping it here is what turns a write into
    a near-immediate push. Over-signalling is harmless — a stream just
    re-runs its diff and finds nothing new — so we gate on method, success,
    and blueprint instead of enumerating every mutating route. ``/events``
    itself is a GET and never triggers this.
    """
    if (
        request.method in ("POST", "PUT", "PATCH", "DELETE")
        and response.status_code < 400
        and request.blueprint
        in ("chat", "presence", "calls", "meetings", "polls", "rooms", "scheduled")
        and not g.get("skip_event_signal")
    ):
        presence.bump_event_signal()
    return response


def _wants_json() -> bool:
    """Return ``True`` when the caller is an API/fetch request, not a browser.

    Used to decide whether an error is returned as a JSON object or a small
    HTML page. A request counts as wanting JSON when it carries a JSON body,
    is an ``XMLHttpRequest``, or its ``Accept`` header prefers JSON over HTML.
    """
    if request.is_json or request.headers.get("X-Requested-With") == "XMLHttpRequest":
        return True
    accept = request.accept_mimetypes
    return accept.quality("application/json") > accept.quality("text/html")


def _error_response(status: int, message: str):
    """Build a generic error response, content-negotiated, never revealing.

    No stack trace, framework version, or request detail reaches the body —
    only the status and a fixed generic message. Falls back to plain text if
    the HTML template cannot be rendered, so the error handler can never
    itself raise.
    """
    if _wants_json():
        return jsonify(error=message), status, {}
    try:
        return render_template("error.html", status=status, message=message), status, {}
    except Exception:  # nosec B110 - degrade to plain text; never re-raise
        return message, status, {"Content-Type": "text/plain; charset=utf-8"}


def _handle_http_error(error):
    """Generic handler for expected HTTP errors (404, 405, 413, …)."""
    status = getattr(error, "code", 500) or 500
    message = _GENERIC_ERROR_MESSAGES.get(status, _GENERIC_ERROR_MESSAGES[500])
    return _error_response(status, message)


def _handle_server_error(error):
    """Return a generic 500 without leaking the exception.

    Flask has already logged the traceback to the application logger (which
    only administrators can read — APSC-DV-002890); here we additionally drop
    a generic marker in the audit trail and return a non-revealing body.
    """
    audit.log_event(
        "server_error",
        "failure",
        detail="{0} {1}".format(request.method, request.path),
    )
    return _error_response(500, _GENERIC_ERROR_MESSAGES[500])


def service_worker():
    """Serve the PWA service worker from the root scope.

    The ``Service-Worker-Allowed: /`` header lets a script served from
    ``/sw.js`` control the entire origin, so the installed PWA hides the
    browser URL bar across all routes.
    """
    return (
        current_app.send_static_file("sw.js"),
        200,
        {
            "Content-Type": "application/javascript",
            "Service-Worker-Allowed": "/",
        },
    )


def download_ca_cert():
    """Serve the local CA certificate so clients can trust this server.

    Importing this public certificate into the browser/OS trust store makes
    the self-signed TLS leaf MiniMost serves trusted, which clears the
    "Not secure" warning and lets the installed PWA hide the URL bar. Only
    the public CA cert is exposed; the signing key (``ca-key.pem``) never
    leaves the server. ``ca.pem`` lives in the fixed data root alongside
    ``cert.pem``/``key.pem`` (see :func:`minimost.certs.default_cert_dir`).
    """
    from .certs import default_cert_dir

    ca_path = default_cert_dir() / "ca.pem"
    if not ca_path.is_file():
        abort(404)
    return common.send_attachment(
        send_file,
        ca_path,
        mimetype="application/x-pem-file",
        as_attachment=True,
        name="minimost-ca.pem",
    )


def create_app():
    """Create and configure the MiniMost Flask application.

    This is the canonical *application factory* used by every execution path —
    the CLI entry point (:mod:`minimost.__main__`), the Gunicorn WSGI
    configuration, and any test suite that imports the package.

    The factory performs the following steps in order:

    1. **Instantiate** a :class:`flask.Flask` application object.
    2. **Provision the secret key** — read from ``secret.key`` in the project
       root, generating a fresh 64-character hex token if the file does not
       exist.  The secret key is required for Flask's signed session cookies.
    3. **Set upload limit** via ``MAX_CONTENT_LENGTH`` from ``max_upload_size_mb``
       in ``settings.json``.  Requests that exceed this size are rejected by
       Flask before the route handler runs.
    4. **Inject the version** into every Jinja2 template context via a context
       processor, making ``{{ app_version }}`` available in all templates.
    5. **Register blueprints** — :data:`auth_bp <minimost.auth.auth_bp>`,
       :data:`calls_bp <minimost.calls.calls_bp>`,
       :data:`chat_bp <minimost.chat.chat_bp>`,
       :data:`events_bp <minimost.events.events_bp>`,
       :data:`meetings_bp <minimost.meetings.meetings_bp>`,
       :data:`rooms_bp <minimost.rooms.rooms_bp>`,
       :data:`presence_bp <minimost.presence.presence_bp>`, and
       :data:`scheduled_bp <minimost.scheduled.scheduled_bp>`.
    6. **Start the background threads** — the STUN server, the retention cleanup
       and the scheduled-message dispatcher
       (:func:`minimost.scheduled.start_dispatcher`).

    The ``auth.db`` and ``presence.db`` databases are also initialised as a
    side effect of importing :mod:`minimost.database` and
    :mod:`minimost.presence` at module load time.

    :returns: A configured :class:`flask.Flask` application instance.
    :rtype: flask.Flask

    Example::

        app = create_app()
        with app.test_client() as client:
            response = client.get("/login")
            assert response.status_code == 200
    """
    app = Flask(__name__)

    key_file = data_dir() / "secret.key"
    if not key_file.exists():
        key_file.write_text(secrets.token_hex(32))
    app.secret_key = key_file.read_text().strip()

    _upload_mb = _max_upload_size_mb()
    _avatar_mb = _max_avatar_size_mb()
    _stun = _stun_port()
    # A megabyte more than the files may be: the text and the form around them
    # count too, and a file of exactly the allowed size was refused.
    app.config["MAX_CONTENT_LENGTH"] = (_upload_mb + 1) * 1024 * 1024

    # Session-cookie hardening. SameSite=Lax stops the cookie riding along on
    # cross-site POSTs, which is the real defence behind the chat/calls/presence
    # blueprints being CSRF-exempt (only the auth HTML forms carry a CSRF token).
    # HttpOnly keeps the cookie out of reach of any (e.g. injected) JavaScript.
    # Secure is set only when we actually serve TLS — the test suite and any
    # plain-HTTP reverse-proxy setup set MINIMOST_SKIP_TLS, where a Secure cookie
    # would never be sent and would break the session entirely.
    app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
    app.config["SESSION_COOKIE_HTTPONLY"] = True
    app.config["SESSION_COOKIE_SECURE"] = not os.environ.get("MINIMOST_SKIP_TLS")

    # Bound the signed session cookie to the inactivity window so the cookie
    # itself expires alongside the server-side idle check in
    # ``_enforce_idle_timeout`` (see APSC-DV-000070). Sessions are marked
    # permanent at login so this lifetime applies. The window is operator-tunable
    # via ``session_idle_minutes`` in settings.json; ``0`` disables the idle
    # logout, in which case the cookie keeps Flask's default permanent lifetime.
    _idle_seconds = _session_idle_seconds()
    app.config["SESSION_IDLE_SECONDS"] = _idle_seconds
    if _idle_seconds > 0:
        app.config["PERMANENT_SESSION_LIFETIME"] = timedelta(seconds=_idle_seconds)

    # In-process DoS throttles (per-IP/per-user rate limits and the per-user
    # concurrent SSE-stream cap). Default on; an operator can disable via the
    # ``rate_limit_enabled`` key in settings.json, and the test suite turns it
    # off so functional tests are not throttled.
    app.config["RATELIMIT_ENABLED"] = _ratelimit_enabled()

    # Cache static assets instead of serving them with the Flask default of
    # ``Cache-Control: no-cache``. Under the built-in dev server (the `minimost`
    # command, used without Gunicorn) every response is sent with
    # ``Connection: close`` — Werkzeug deliberately disables HTTP keep-alive.
    # ``no-cache`` forces the browser to *revalidate* every static asset on each
    # navigation, so a refresh fires a burst of brand-new TLS connections. Chrome
    # reuses/pre-opens connections aggressively and occasionally sends a request
    # on one the dev server has already closed; that request resets and the asset
    # (typically styles.css) silently fails, leaving the page unstyled. Firefox
    # reuses connections far less aggressively and rarely hits this. A real
    # max-age lets the browser serve the stylesheet from cache on refresh with no
    # network request at all, so there is no connection left to lose. One day
    # bounds how long any unversioned asset (e.g. manifest icons) can be stale.
    app.config["SEND_FILE_MAX_AGE_DEFAULT"] = 86400  # seconds (1 day)

    _register_template_globals(app, _upload_mb, _avatar_mb, _stun)

    app.before_request(_enforce_idle_timeout)
    app.before_request(_enforce_session_epoch)
    app.before_request(_enforce_csrf)
    app.before_request(_require_json_object)
    app.after_request(_audit_access_denied)
    app.after_request(_security_headers)
    app.after_request(_signal_state_change)
    app.teardown_appcontext(common.close_connections)

    for _code in (400, 403, 404, 405, 413, 429):
        app.register_error_handler(_code, _handle_http_error)
    app.register_error_handler(500, _handle_server_error)
    # Half a surrogate pair, which JSON can carry but no database can store.
    app.register_error_handler(
        UnicodeEncodeError,
        lambda _error: _error_response(400, _GENERIC_ERROR_MESSAGES[400]),
    )

    app.add_url_rule("/sw.js", view_func=service_worker, methods=["GET"])
    app.add_url_rule("/ca.pem", view_func=download_ca_cert, methods=["GET"])

    app.register_blueprint(auth_bp)
    app.register_blueprint(calls_bp)
    app.register_blueprint(chat_bp)
    app.register_blueprint(events_bp)
    app.register_blueprint(meetings_bp)
    app.register_blueprint(polls_bp)
    app.register_blueprint(rooms_bp)
    app.register_blueprint(presence_bp)
    app.register_blueprint(scheduled_bp)

    presence.reset_all_offline()
    calls_mod.reset_all_calls_ended()
    calls_mod.reset_all_screenshares_ended()
    _migrate_search_indexes()
    _backfill_username_tombstones(app)
    _provision_tls(app)

    from .stun import start_stun_server

    start_stun_server(_stun)

    _start_cleanup_scheduler()
    start_dispatcher()

    return app


def _migrate_search_indexes() -> None:
    """Ensure the shared message database and its search index exist at boot.

    :func:`~minimost.common.init_messages_db` is idempotent and builds (then
    rebuilds, once) the FTS5 trigram index if it is missing, so calling it at
    startup transparently upgrades a database that predates the index. Runs once
    per worker at boot.
    """
    with suppress(Exception):
        common.init_messages_db()


def _backfill_username_tombstones(app) -> None:
    """Retire usernames freed by deletions made before tombstones existed.

    See :func:`minimost.auth.backfill_username_tombstones`. A failure must not
    stop the server from booting, but unlike the index migration it is logged
    rather than suppressed: a missed backfill leaves a deleted account's DMs
    claimable by whoever registers its old name.
    """
    try:
        added = auth_mod.backfill_username_tombstones()
    except Exception:  # noqa: BLE001 — never block boot; surface it instead
        app.logger.exception("Could not backfill deleted-username tombstones")
        return
    if added:
        app.logger.warning(
            "Retired %d username(s) of previously deleted accounts", added
        )


def _start_cleanup_scheduler(
    interval_hours: int = 24,
    days: int = 30,
    message_days: int = 770,
    initial_delay_seconds: int = 5,
) -> None:
    """Start a daemon thread that periodically purges old upload files.

    Runs :func:`minimost.clean.delete_files_older_than` once shortly after
    startup and then every *interval_hours* hours.  The thread is a daemon so
    it exits automatically when the server process shuts down — no teardown
    required.

    The retention period is read from the ``"image_retention_days"`` key in
    ``settings.json`` at each run, so changes to the file take effect on the
    next scheduled cleanup without restarting the server.  If the key is
    absent or the file cannot be read, *days* is used as the fallback.

    Two optional size caps are also honoured each run: ``"max_upload_dir_size_mb"``
    bounds the total size of ``uploads/`` (oldest files deleted first), and
    ``"max_message_db_size_mb"`` bounds the shared ``messages.db`` (oldest
    messages deleted first).  Either is disabled when its key is absent or
    non-positive.

    Multiple Gunicorn workers each start their own thread; concurrent runs are
    safe because :func:`~minimost.clean.delete_files_older_than` tolerates
    ``FileNotFoundError`` on files already removed by another worker.

    :param interval_hours: Hours between cleanup runs.  Defaults to ``24``.
    :param days: Fallback retention period in days if ``settings.json`` does
        not specify ``"image_retention_days"``.  Defaults to ``30``.
    :param message_days: Fallback retention period in days for messages if
        ``settings.json`` does not specify ``"message_retention_days"``.
    :param initial_delay_seconds: Seconds to wait after startup before the first
        cleanup run, giving the server time to finish booting.  Defaults to
        ``5``.
    """
    # Set ``MINIMOST_SKIP_CLEANUP=1`` to skip the daemon entirely. The test suite
    # sets this: the thread is a daemon that outlives the test that created it and
    # its size-cap pass reaches the *live* ``common.shared_db_path()``, so a leaked
    # thread would open a concurrent WAL connection on whichever test's messages.db
    # is current 5s later and intermittently lock it.
    if os.environ.get("MINIMOST_SKIP_CLEANUP"):
        return

    # Resolve the data directories from the live module attributes (rather than
    # re-deriving them) so the worker honours any monkeypatched paths — this is
    # what keeps the test suite's cleanup runs confined to their temp dirs
    # instead of touching the real ``users/`` and ``uploads/`` directories.
    upload_dir = chat_mod.UPLOAD_DIR
    users_dir = common.DB_DIR
    settings_path = _SETTINGS_FILE

    def _loop() -> None:
        time.sleep(initial_delay_seconds)  # let the server finish starting
        while True:
            # A cleanup failure must not crash the daemon thread.
            with suppress(Exception):
                retention = _read_retention(settings_path, days, message_days)
                _run_cleanup_once(upload_dir, users_dir, retention)
            time.sleep(interval_hours * 3600)

    thread = threading.Thread(target=_loop, daemon=True, name="minimost-cleanup")
    thread.start()


def _cap(value):
    """Normalise a configured size cap: positive numbers pass, else ``None``.

    A cap of ``0``, a missing key, or a non-numeric value all disable the
    corresponding size check.
    """
    return value if isinstance(value, (int, float)) and value > 0 else None


def _read_retention(settings_file, days: int, message_days: int) -> tuple:
    """Read retention/size-cap settings from ``settings.json`` for one run.

    Re-read on every cleanup run so edits to the file take effect without a
    restart. Any read/parse error falls back to the supplied defaults.

    :returns: ``(image_days, file_days, message_days, max_upload_mb, max_db_mb)``.
    :rtype: tuple
    """
    with suppress(Exception):
        import json

        data = json.loads(settings_file.read_text())
        img = data.get("image_retention_days")
        fil = data.get("file_retention_days")
        msg = data.get("message_retention_days")
        img = img if isinstance(img, int) and img > 0 else days
        fil = fil if isinstance(fil, int) and fil > 0 else days
        msg = msg if isinstance(msg, int) and msg > 0 else message_days
        return (
            img,
            fil,
            msg,
            _cap(data.get("max_upload_dir_size_mb")),
            _cap(data.get("max_message_db_size_mb")),
        )
    return days, days, message_days, None, None


def _run_cleanup_once(upload_dir, users_dir, retention: tuple) -> None:
    """Perform one cleanup pass: age-based purge first, then size caps.

    :param upload_dir: The ``uploads/`` directory to prune.
    :param users_dir: Directory holding the shared message database.
    :param retention: The tuple returned by :func:`_read_retention`.
    """
    from .clean import (
        delete_files_older_than,
        delete_files_over_size,
        delete_messages_older_than,
        delete_messages_over_size,
    )

    image_days, file_days, msg_days, max_upload_mb, max_db_mb = retention
    delete_files_older_than(
        str(upload_dir),
        image_days=image_days,
        file_days=file_days,
        owner_db=str(common.shared_db_path()),
    )
    if max_upload_mb:
        # Pass the shared message DB so eviction is fair across uploaders (a
        # file's owner is the sender of the message that references it), rather
        # than purging the globally oldest files regardless of who uploaded them.
        delete_files_over_size(
            str(upload_dir),
            max_size_mb=max_upload_mb,
            owner_db=str(common.shared_db_path()),
        )
    delete_messages_older_than(str(users_dir), days=msg_days)
    if max_db_mb:
        delete_messages_over_size(str(common.shared_db_path()), max_size_mb=max_db_mb)
