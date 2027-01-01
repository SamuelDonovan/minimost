Deployment
==========

Ports and Firewall
------------------

MiniMost listens on a small, fixed set of ports. Only the application port and
the STUN port are opened *on the server*; WebRTC call/screen-share media flows
directly between the participating clients and never touches the server.

.. list-table::
   :header-rows: 1
   :widths: 24 8 20 48

   * - Port
     - Protocol
     - Where to open it
     - Purpose
   * - ``6767`` (Gunicorn) / ``5000`` (dev server)
     - TCP
     - Inbound on the **server**
     - The HTTPS web app: page loads, chat polling, file uploads, and all
       call/screen-share **signalling** (offer/answer/ICE). This is the only
       port required for text chat. Change it with the ``--port`` flag (dev
       server) or the ``bind`` line in ``gunicorn.conf.py``.
   * - ``3478``
     - UDP
     - Inbound on the **server**
     - The bundled STUN server, used by WebRTC to discover each peer's real LAN
       IP. Required for voice calls and screen sharing. Change it with
       ``stun_port`` in ``settings.json`` (must be ``1``–``65535``; avoid the OS
       ephemeral range).
   * - Ephemeral UDP (Linux default ``32768``–``60999``)
     - UDP
     - **Between clients**, both directions
     - The peer-to-peer WebRTC media path (audio, video, and screen frames). The
       browser picks these ports dynamically per connection; they cannot be
       pinned without a TURN server, which MiniMost does not use. Relevant only
       if clients sit on segmented LANs or run host firewalls.

Key points:

- **Text chat needs only the one TCP application port.** Everything else is for
  calls and screen sharing.
- **No outbound internet access is required.** There is no external database and
  no public STUN/TURN server, so MiniMost runs fully air-gapped.
- **No TURN relay.** Peers must be on the same LAN/subnet and able to reach one
  another over UDP; connections across different subnets or the public internet
  will not establish.
- **SQLite is file-based** — there is no database port to open.
- The dev server defaults to ``127.0.0.1`` (loopback only); pass
  ``--host 0.0.0.0`` to accept LAN connections. Gunicorn binds ``0.0.0.0`` by
  default.

Example — opening the required ports with ``firewalld`` (adjust the application
port to match your deployment)::

    # Application (HTTPS) — Gunicorn default
    sudo firewall-cmd --permanent --add-port=6767/tcp
    # Bundled STUN server
    sudo firewall-cmd --permanent --add-port=3478/udp
    # WebRTC media (ephemeral UDP range) — only if a host firewall is active
    sudo firewall-cmd --permanent --add-port=32768-60999/udp
    sudo firewall-cmd --reload

Or with ``ufw``::

    sudo ufw allow 6767/tcp
    sudo ufw allow 3478/udp
    sudo ufw allow 32768:60999/udp

Administrator Setup Checklist
-----------------------------

A complete first-time setup on a fresh host:

1. **Install Python 3.6+ and MiniMost** — from COPR on Red Hat / Fedora (see
   `Red Hat / Fedora (COPR)`_, which covers steps 2, 4 and 5 for you), or with
   ``pipx``/``pip`` as in :doc:`installation`. The only runtime dependency is
   Flask; install ``gunicorn`` separately for production. The TLS certificate
   is generated in pure Python on first run, so no ``openssl`` binary (or any
   other external tool) is required. See `TLS Certificates`_.
2. **Choose a data folder the service account can write to**, and point
   ``MINIMOST_DATA_DIR`` at it (``/var/lib/minimost`` is a good choice). All
   runtime state — ``auth.db``, ``presence.db``, ``users/``, ``uploads/``,
   ``avatars/``, ``emojis/``, ``secret.key``, the generated TLS files and
   ``settings.json`` — is written there. Without the variable MiniMost uses the
   service account's per-user folder; see :ref:`data-folder`.
3. **Open the firewall ports** listed in `Ports and Firewall`_ — the TCP
   application port for everyone, plus UDP ``3478`` and the ephemeral UDP range
   if you want calls and screen sharing.
4. **Preserve ``secret.key`` across restarts.** It is generated automatically on
   first run and signs session cookies; deleting it logs every user out.
5. **(Production) Run behind Gunicorn**, optionally as a systemd service, and
   review the ``bind`` address/port in ``gunicorn.conf.py``. See
   `Gunicorn (Recommended for Production)`_ and `Systemd Service`_.
6. **On each client**, browse to ``https://<server-ip>:<port>`` and trust the
   certificate authority once (see `Trusting the Certificate`_).

TLS Certificates
----------------

Calls and screen sharing require a **secure context** — browsers will not
grant microphone or screen-capture access over plain HTTP.  MiniMost handles this
automatically by generating its own certificate authority and a server
certificate signed by it:

- On first run, both the development server (``minimost`` / ``python3 -m
  minimost``) and the Gunicorn configuration file (``gunicorn.conf.py``)
  generate, in pure Python (standard library only — no ``openssl`` binary):

  - ``ca.pem`` / ``ca-key.pem`` — a long-lived **local certificate authority**
    (valid for 10 years).  ``ca.pem`` is the file clients import to trust the
    server; ``ca-key.pem`` is its private signing key and must never leave the
    server.
  - ``cert.pem`` / ``key.pem`` — the **server (leaf) certificate** actually
    served to clients, signed by the CA.  It covers ``localhost``, the
    server's short hostname, its FQDN, its Avahi/mDNS ``.local`` name, and its
    local IP via Subject Alternative Names so it is valid for LAN access.

- The leaf is capped at **398 days**, because Chrome rejects any server
  certificate valid for longer (``NET::ERR_CERT_VALIDITY_TOO_LONG``) regardless
  of whether it is trusted.  The leaf is **regenerated automatically** when it
  is missing, no longer chains to the CA, or within 30 days of expiry — so a
  routine restart silently renews it.  Because it is re-signed by the *same*
  CA, clients never need to re-import anything.
- If certificate generation fails for any reason, a warning is printed
  to stderr and the server starts over plain HTTP.  Chat will work normally
  but calling will not.

.. _Trusting the Certificate:

Trusting the certificate
~~~~~~~~~~~~~~~~~~~~~~~~~~

Because the CA is self-generated, browsers do not trust it until you import
``ca.pem`` once per device.  Until you do, the site shows a **"Not secure"**
warning and an installed PWA cannot hide the address bar.

The easiest way to obtain the file is the in-app download link: open the
**Help** menu (``?``) and, under **Trusting this site**, click **Download
certificate**.  This downloads ``ca.pem`` from the server's ``/ca.pem``
endpoint.  (Only the public CA certificate is served there; the signing key is
never exposed.)

Then import it:

- **Chrome / Edge:** open ``chrome://certificate-manager`` →
  **Local certificates** → **Trusted Certificates** → **Import**, select the
  downloaded file, and restart the browser.
- **Firefox:** Settings → Privacy & Security → Certificates →
  **View Certificates…** → **Authorities** → **Import…**, then tick
  *Trust this CA to identify websites*.
- **System-wide (Linux):** copy ``ca.pem`` to
  ``/usr/local/share/ca-certificates/minimost.crt`` and run
  ``sudo update-ca-certificates``.

You only need to do this once per device.  Subsequent leaf renewals are
trusted automatically because they are signed by the CA you already imported.

.. _Using a public CA instead:

Using a public CA instead
~~~~~~~~~~~~~~~~~~~~~~~~~~~

To replace the generated certificate with one from your organisation's CA or a
public CA (such as Let's Encrypt, for a server with a public name), put it and
its key in the data folder as ``cert.pem`` and ``key.pem``, then delete
``ca.pem`` and ``ca-key.pem`` if MiniMost has already created them.  A leaf
with no MiniMost CA beside it is used as-is and never touched.  While
``ca.pem``/``ca-key.pem`` exist, MiniMost treats any leaf that its CA did not
sign as stale and replaces it on the next start.

Networking for Calls and Screen Sharing
----------------------------------------

Call and screen-share **media** flows peer-to-peer over WebRTC; it never
passes through the server.  Only the page, the HTTP signalling
(``/calls/<id>/signal[s]``), and the STUN server involve the server.  For
calls to connect:

- **Peers must be on the same LAN/subnet** and able to reach each other over
  **UDP** (WebRTC opens ephemeral UDP ports for the direct media path).  There
  is no TURN relay, so peers on different subnets or across the public internet
  will not connect.
- **The bundled STUN server must be reachable** on UDP ``3478`` (configurable
  via ``stun_port`` in ``settings.json``).  It is started automatically with
  the app and bound to all interfaces.  It lets each peer discover its real LAN
  IP, which is what avoids the ``*.local`` mDNS resolution that otherwise breaks
  calls on LANs without avahi/Bonjour — so **no external/public STUN/TURN
  server is needed and calls work air-gapped**.
- If a host firewall is enabled, allow inbound UDP on ``3478`` and the
  ephemeral UDP range on the LAN interface — see `Ports and Firewall`_ for the
  full list and ``firewalld`` / ``ufw`` examples.

If a call fails to connect, open the browser console: ``_logPeerState()`` logs
the ICE state and, on failure, whether the STUN/UDP path is the likely cause.

Development Server
------------------

The built-in Flask development server is the fastest way to get started and
is suitable for **personal use or very small teams** (1–5 users) on a trusted
local network::

    minimost

From a source checkout, without installing::

    PYTHONPATH=src python3 -m minimost

By default this binds to ``127.0.0.1:5000`` (loopback only) over HTTPS.
To allow access from other machines on your network::

    minimost --host 0.0.0.0

To use a non-default port::

    minimost --host 0.0.0.0 --port 8080

Other machines can then reach the server at ``https://<server-ip>:8080``.

.. warning::

   Flask's built-in server runs a thread per connection but is not designed
   for production use. For more than a handful of simultaneous users, use
   Gunicorn.

Gunicorn (Recommended for Production)
--------------------------------------

`Gunicorn <https://gunicorn.org/>`_ is a production-grade WSGI server that
handles multiple simultaneous requests using multiple worker processes.
MiniMost ships a Gunicorn configuration **both** as a top-level
``gunicorn.conf.py`` (for source checkouts) and as an importable module inside
the wheel (``minimost.gunicorn_conf``), so an installed copy needs no checkout.

Install Gunicorn into the same environment as MiniMost::

    pip install gunicorn                              # pip or a virtual environment
    pipx inject --include-apps minimost gunicorn      # pipx

From a **pip-installed** package, point Gunicorn at the packaged config module
(handles TLS cert generation automatically)::

    gunicorn "minimost:create_app()" -c python:minimost.gunicorn_conf

From a **source checkout**, the top-level config file is equivalent — it simply
puts ``src/`` on the path and re-exports the packaged settings::

    gunicorn "minimost:create_app()" --config gunicorn.conf.py

Or specify options directly::

    gunicorn "minimost:create_app()" \
        --workers 4 \
        --bind 0.0.0.0:6767 \
        --access-logfile - \
        --error-logfile -

.. note::

   Gunicorn workers are created by forking the master process. Because each
   worker has its own SQLite connection(s), WAL journal mode (enabled on all
   databases) is essential for preventing write contention between workers.

.. note::

   MiniMost pushes live updates over a single Server-Sent Events stream
   (``GET /events``), so the bundled config uses the ``gthread`` worker class
   with ``threads = 100``. Each connected browser tab holds one stream — and
   therefore one thread — open for its lifetime, so concurrent-tab capacity is
   ``workers × threads``. Raise ``threads`` if you expect more simultaneous
   tabs than the default allows.

   If you put MiniMost behind a reverse proxy, **disable response buffering for
   the event stream** or updates will be delayed until the buffer fills. For
   Nginx, on a ``location`` that proxies ``/events`` set
   ``proxy_buffering off;`` and ``proxy_read_timeout`` comfortably above the
   5-minute stream lifetime (e.g. ``360s``). The stream already sends the
   ``X-Accel-Buffering: no`` header, which Nginx honours.

Other WSGI Servers
------------------

MiniMost is a standard WSGI application exposed through the
``minimost:create_app()`` factory, so it runs under any WSGI server — useful on
Windows, where Gunicorn is unavailable (it relies on ``fork``/``fcntl``).

Certificate provisioning is **not** tied to Gunicorn: :func:`minimost.create_app`
generates the self-signed cert/key on first run (idempotently) and records the
resolved paths in ``app.config['TLS_CERT_FILE']`` and ``['TLS_KEY_FILE']``.
This happens for whatever server loads the factory, in the data folder (see
:ref:`data-folder`).

Generating the files does **not** terminate TLS, however — that is the server's
job.  Two common options:

- **`waitress <https://github.com/Pylons/waitress>`_** (pure-Python, runs on
  Windows) does not terminate TLS itself, so put it behind a TLS-terminating
  reverse proxy (nginx, Caddy), or use it only on a trusted loopback.  Because
  TLS is handled upstream, set ``MINIMOST_SKIP_TLS=1`` to skip local cert
  generation::

      pip install waitress
      MINIMOST_SKIP_TLS=1 waitress-serve --listen=0.0.0.0:6767 --call minimost:create_app

- **`uWSGI <https://uwsgi-docs.readthedocs.io/>`_** can terminate TLS directly
  using the generated files::

      cd /var/lib/minimost   # the data folder
      uwsgi --https 0.0.0.0:6767,cert.pem,key.pem --module "minimost:create_app()"

.. note::

   ``MINIMOST_SKIP_TLS=1`` disables certificate generation entirely — set it
   whenever TLS is terminated upstream (reverse proxy) so MiniMost does not
   write unused cert files into the data folder.

.. _copr-install:

Red Hat / Fedora (COPR)
-----------------------

MiniMost is packaged for Fedora, RHEL and their rebuilds (Rocky, Alma, CentOS
Stream) in `COPR <https://copr.fedorainfracloud.org/coprs/samuel-donovan-fas/Minimost/>`_.
The RPM installs MiniMost with Gunicorn and the hardened systemd unit described
below, so there is nothing else to set up::

    # On RHEL and its rebuilds, first: sudo dnf install -y dnf-plugins-core
    sudo dnf copr enable samuel-donovan-fas/Minimost
    sudo dnf install minimost
    sudo systemctl enable --now minimost

The service listens on HTTPS port **6767** and keeps all of its state, including
``settings.json``, in ``/var/lib/minimost``. After editing the settings, apply
them with ``sudo systemctl restart minimost``. Open the ports as shown in
`Ports and Firewall`_, and run the admin commands as root with the same data
folder::

    sudo MINIMOST_DATA_DIR=/var/lib/minimost minimost reset-password <username> \
        --base-url https://<server>:6767

Systemd Service
---------------

Running MiniMost as a systemd service ensures it starts automatically on
boot and is restarted if it crashes. The repository's ``minimost.service`` is
the unit the RPM installs: it runs MiniMost under a transient ``DynamicUser``
with an aggressive sandbox and its data folder at ``/var/lib/minimost``. To use
it with a ``pip``-installed MiniMost, install Gunicorn system-wide, check that
the ``ExecStart=`` path matches ``which gunicorn``, and install the unit::

    sudo install -m644 minimost.service /etc/systemd/system/minimost.service
    sudo systemctl daemon-reload
    sudo systemctl enable --now minimost

To run it as an existing account from a virtual environment instead, a
minimal unit looks like this. ``MINIMOST_DATA_DIR`` matters: without it
MiniMost would look for a per-user folder under the account's home directory,
which ``ProtectSystem=strict`` makes read-only.

.. code-block:: ini

    [Unit]
    Description=MiniMost Chat Server
    After=network-online.target
    Wants=network-online.target

    [Service]
    Type=simple
    User=minimost
    Group=minimost
    Environment=MINIMOST_DATA_DIR=/srv/minimost
    WorkingDirectory=/srv/minimost
    ExecStart=/opt/minimost-venv/bin/gunicorn \
        "minimost:create_app()" \
        --config python:minimost.gunicorn_conf
    Restart=on-failure
    RestartSec=5s

    # Security hardening (optional)
    NoNewPrivileges=true
    PrivateTmp=true
    ProtectSystem=strict
    ReadWritePaths=/srv/minimost

    [Install]
    WantedBy=multi-user.target

Enable and start the service::

    sudo systemctl daemon-reload
    sudo systemctl enable --now minimost

Check the logs::

    sudo journalctl -u minimost -f

Nginx Reverse Proxy
-------------------

Placing Nginx in front of Gunicorn provides TLS termination, static file
caching, and better connection handling.

**Gunicorn configuration** — use a Unix socket instead of a TCP port:

.. code-block:: python

    # gunicorn.conf.py
    bind = "unix:/run/gunicorn/minimost.sock"

Create the socket directory::

    sudo mkdir -p /run/gunicorn
    sudo chown minimost:minimost /run/gunicorn

**Nginx site configuration**
(``/etc/nginx/sites-available/minimost``):

.. code-block:: nginx

    server {
        listen 80;
        server_name chat.example.com;

        # Redirect HTTP to HTTPS
        return 301 https://$host$request_uri;
    }

    server {
        listen 443 ssl http2;
        server_name chat.example.com;

        ssl_certificate     /etc/letsencrypt/live/chat.example.com/fullchain.pem;
        ssl_certificate_key /etc/letsencrypt/live/chat.example.com/privkey.pem;

        # Match Flask's MAX_CONTENT_LENGTH: max_upload_size_mb (default 25 MiB)
        # and one more for the text and the form around the files
        client_max_body_size 26M;

        # Serve uploaded images directly (bypasses Gunicorn for static files)
        location /files/ {
            alias /srv/minimost/uploads/;
            expires 30d;
            add_header Cache-Control "public, immutable";
        }

        # Proxy all other requests to Gunicorn
        location / {
            proxy_pass http://unix:/run/gunicorn/minimost.sock;
            proxy_set_header Host $host;
            proxy_set_header X-Real-IP $remote_addr;
            proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
            proxy_set_header X-Forwarded-Proto $scheme;

            # Increase timeouts for link preview requests
            proxy_read_timeout 60s;
        }
    }

Enable the site::

    sudo ln -s /etc/nginx/sites-available/minimost /etc/nginx/sites-enabled/
    sudo nginx -t && sudo systemctl reload nginx

Docker
------

MiniMost does not ship a Dockerfile, but containerising it is straightforward.
Point ``MINIMOST_DATA_DIR`` at a volume so accounts, messages, uploads, the TLS
files and ``settings.json`` survive rebuilds. A minimal ``Dockerfile``:

.. code-block:: dockerfile

    FROM python:3.12-slim

    RUN pip install --no-cache-dir minimost gunicorn

    # Everything MiniMost writes goes here; keep it on a volume.
    ENV MINIMOST_DATA_DIR=/data
    VOLUME ["/data"]

    EXPOSE 6767 3478/udp

    CMD ["gunicorn", "minimost:create_app()", "--config", "python:minimost.gunicorn_conf"]

Build and run::

    docker build -t minimost .
    docker run -d \
        -p 6767:6767 \
        -p 3478:3478/udp \
        -v minimost_data:/data \
        --name minimost \
        minimost

Edit settings with ``docker exec -it minimost vi /data/settings.json`` (or
mount a host folder at ``/data``), then restart the container.

.. note::

   Publish UDP ``3478`` as above for calls. Call media still flows directly
   between browsers, so the clients must be able to reach each other; see
   `Networking for Calls and Screen Sharing`_.

Security Checklist for Production
----------------------------------

Before exposing MiniMost to a network:

1. **Use HTTPS** — MiniMost generates its own CA and certificate automatically;
   have clients trust the CA (see `Trusting the Certificate`_), or replace the
   certificate with one from your organisation's CA (see
   `Using a public CA instead`_).  HTTPS is also required for calls and
   screen sharing.
2. **Run as a non-root user** — the RPM's unit uses a ``DynamicUser``;
   otherwise create a dedicated ``minimost`` account.
3. **Restrict filesystem permissions** — only the account MiniMost runs as
   should be able to read the data folder.  It holds the databases, uploads,
   ``secret.key``, and the TLS private keys ``key.pem`` and ``ca-key.pem``.
4. **Keep Flask debug mode off** — the ``minimost`` command always passes
   ``debug=False`` to ``app.run()``, but verify the ``FLASK_DEBUG`` variable is
   not set.
5. **Check the retention and size limits** — MiniMost's built-in cleanup
   thread deletes old messages and attachments daily; review the
   ``*_retention_days`` and ``max_*_size_mb`` settings (see
   :doc:`configuration`) so they match how much history you need.
6. **Back up regularly** — back up the whole data folder; see
   :doc:`administration`.
