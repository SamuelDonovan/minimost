Installation
============

Requirements
------------

- **Python 3.6 or later** — MiniMost uses only standard-library modules plus
  Flask. No C extensions are required.
- **Flask** — the only runtime dependency. It is installed automatically along
  with MiniMost.
- **SQLite** — bundled with Python; no separate installation needed.

Optional (for production):

- **Gunicorn** — recommended WSGI server for multi-user deployments. See
  :doc:`deployment`.

From PyPI (Recommended)
-----------------------

Install with `pipx <https://pipx.pypa.io/>`_, which gives MiniMost its own
environment and puts the ``minimost`` command on your ``PATH``::

    pipx install minimost

Without pipx, use a virtual environment::

    python3 -m venv ~/minimost-venv
    ~/minimost-venv/bin/pip install minimost
    ~/minimost-venv/bin/minimost

A plain ``pip install minimost`` also works where the system allows it.
Debian, Ubuntu, Arch and other recent distributions refuse it with an
``externally-managed-environment`` error, so use one of the two above there.

On Red Hat / Fedora
-------------------

MiniMost is packaged as an RPM with a hardened systemd service; see
:ref:`copr-install`.

From Source
-----------

Clone the repository and install in editable mode::

    git clone https://github.com/SamuelDonovan/minimost.git
    cd minimost
    pip install -e .

Editable mode (``-e``) means changes to the source files take effect
immediately without reinstalling. To run from the checkout without installing
anything but Flask::

    PYTHONPATH=src python3 -m minimost

Without Internet Access
-----------------------

On a machine with internet access, download MiniMost and everything it
needs::

    pip download minimost -d minimost-wheels

Copy the ``minimost-wheels`` folder to the offline machine and install from
it without contacting PyPI::

    pip install --no-index --find-links minimost-wheels minimost

Run ``pip download`` with the same Python version and operating system as the
offline machine, since some of Flask's dependencies ship platform-specific
wheels. To install a development build, put its ``.whl`` (from the ``dev``
release on GitHub) in the folder and name that file in place of ``minimost``.

Running for the First Time
--------------------------

Start the server::

    minimost

It prints where it keeps its data and settings, then the address it is
serving::

     * Data folder: /home/you/.local/share/minimost
     * Settings: /home/you/.local/share/minimost/settings.json
     * Running on https://127.0.0.1:5000

Open https://127.0.0.1:5000. The browser warns that the connection is not
private; see `The Certificate Warning`_ below. Then click **Sign up** and
create an account. Passwords need at least 15 characters, including an
uppercase letter, a lowercase letter, a digit and a special character (see
``password_min_length`` in :doc:`configuration`). Anyone who can reach the
server signs up the same way; there are no accounts to create in advance and
the first account has no special rights.

To let other machines connect, listen on all interfaces and have users open
``https://<server-ip>:5000``::

    minimost --host 0.0.0.0

Use ``--port`` to change the port.

.. _data-folder:

Where Data Lives
----------------

Everything MiniMost stores lives in one folder, the *data folder*:

- ``auth.db`` — accounts and sessions.
- ``presence.db`` — shared real-time state (who is online, typing, calls).
- ``users/`` — the shared ``messages.db`` message store.
- ``uploads/``, ``avatars/``, ``emojis/`` — attachments, profile pictures and
  custom emoji.
- ``secret.key`` — signs session cookies; losing it signs everyone out.
- ``ca.pem``, ``ca-key.pem``, ``cert.pem``, ``key.pem`` — the generated TLS
  certificate authority and server certificate.
- ``settings.json`` — configuration (see :doc:`configuration`).
- ``tokens.json`` and ``audit.log`` — link-preview tokens and the security
  audit log, once used.

Which folder that is depends on how MiniMost runs, checked in this order:

1. ``$MINIMOST_DATA_DIR``, when set. The RPM's systemd unit sets it to
   ``/var/lib/minimost``.
2. **A git checkout** (including ``pip install -e .``): the checkout itself,
   next to ``src/``. Settings stay in ``src/minimost/settings.json``, the file
   tracked in git.
3. **Data left by an older release** (see `Upgrading`_): that folder, inside
   the Python installation.
4. Otherwise a per-user folder: ``~/.local/share/minimost`` on Linux (or
   ``$XDG_DATA_HOME/minimost``), ``~/Library/Application Support/MiniMost`` on
   macOS, and ``%LOCALAPPDATA%\MiniMost`` on Windows.

The folder is created when needed. Administrative commands
(``minimost reset-password``, ``minimost tokens``) must run with the same
``MINIMOST_DATA_DIR`` as the server, so they find the same accounts. To back
MiniMost up, back up this folder; :doc:`administration` describes doing it
while the server runs.

.. _The Certificate Warning:

The Certificate Warning
-----------------------

MiniMost always serves HTTPS, because browsers only allow the microphone,
camera and screen sharing on secure pages. Public certificate authorities only
issue certificates for public domain names, so a server on a private network
cannot get one from them. Instead, on first run MiniMost creates its own small
certificate authority (``ca.pem``) and signs the server's certificate with it.

The connection is encrypted either way. But no browser has heard of that CA,
so the first visit shows a warning: "Your connection is not private" in Chrome
and Edge, "Warning: Potential Security Risk Ahead" in Firefox, or "This
Connection Is Not Private" in Safari. There are two ways past it:

- **Continue anyway.** In Chrome or Edge, click **Advanced** → **Proceed to …
  (unsafe)**. In Firefox, click **Advanced…** → **Accept the Risk and
  Continue**. In Safari, click **Show Details** → **visit this website**. Fine
  for trying MiniMost out, but the address bar keeps saying "Not secure", some
  browsers ask again later, and an installed app cannot hide its address bar.
- **Trust MiniMost's CA** — recommended for regular use. Download it from
  ``https://<server>:<port>/ca.pem``, or press ``?`` in MiniMost and click
  **Download certificate** under **Trusting this site**, then import it as
  described in :ref:`Trusting the Certificate`. This is done once per device:
  the server certificate renews itself, signed by the same CA, so there is
  nothing to re-import.

Only trust the CA of a MiniMost server you run or trust: a trusted CA can vouch
for any website on that device. That is why its private key, ``ca-key.pem``,
is readable only by the account MiniMost runs as and is never served. To use a
certificate from your own organisation's CA instead, see
:ref:`Using a public CA instead`.

Verifying the Installation
--------------------------

After ``minimost`` starts you should see the startup lines shown in
`Running for the First Time`_. Open the address and you should reach the login
page. If you see a Python traceback instead, check:

1. Python version: ``python3 --version`` (must be 3.6+).
2. Flask is installed: ``python3 -c "import flask; print(flask.__version__)"``
3. The data folder printed at startup is writable by the account running
   MiniMost (needed for database creation).

Development Dependencies
------------------------

To run the formatters, linters and tests::

    pip install -e ".[dev]"

The checks are enforced as pre-commit hooks::

    pip install pre-commit
    pre-commit install

A commit that touches ``docs/`` or a Python source also builds this
documentation, and any warning stops it, as in CI. That needs the packages
below.

Sphinx Documentation Dependencies
---------------------------------

To build this documentation locally::

    pip install -e ".[docs]"
    cd docs
    make html

The generated HTML will be in ``docs/_build/html/``.

Upgrading
---------

Upgrade the package the way you installed it::

    pipx upgrade minimost            # pipx
    pip install -U minimost          # pip or a virtual environment
    git pull && pip install -e .     # a git checkout

The data folder and your ``settings.json`` are kept. Because MiniMost uses
``CREATE TABLE IF NOT EXISTS`` and adds new columns on startup, database
migrations are handled automatically.

**Upgrading from 0.0.4 or earlier.** Those releases kept their data inside the
Python installation (two folders above the installed package, such as
``.../lib/python3.12/``), where upgrading Python or uninstalling MiniMost could
delete it. If MiniMost finds data there it keeps using it, so nothing is lost,
and prints a warning at startup naming the folder and the files to move. To
move it: stop MiniMost, move the listed files and folders to the per-user
folder named in the warning (or to a folder of your choice, then set
``MINIMOST_DATA_DIR``), and start it again. Settings you had edited in the
package's own ``settings.json`` were already replaced by the upgrade; set them
again in the new ``settings.json``.
