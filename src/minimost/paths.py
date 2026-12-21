"""
minimost.paths
==============

Single source of truth for where MiniMost keeps its **data** and reads its
**settings**.

Every piece of mutable server state — the ``auth.db``/``presence.db`` SQLite
files, the per-user ``users/`` databases, uploaded files and avatars, the
generated TLS material (``ca.pem``/``cert.pem``/``key.pem``) and the Flask
``secret.key`` — lives under one directory, the *data root*.  This module
resolves that directory, and the ``settings.json`` that goes with it, in one
place so the rest of the package never has to recompute either.

Data root, in order of precedence
---------------------------------
1. ``$MINIMOST_DATA_DIR`` if set.  This is how a packaged install points the
   server at an FHS location such as ``/var/lib/minimost`` (the bundled systemd
   unit sets it via ``StateDirectory=``), and how anyone can choose their own.
2. Running from a **source checkout** (a git clone, including an editable
   ``pip install -e .``): the checkout root, next to ``src/``.  This is the
   historical zero-config behaviour the test suite and existing checkouts rely
   on.
3. An installed package with data already in the **legacy location** — the
   directory two levels above the package, inside the Python installation,
   where releases before this one put it.  It keeps being used, so upgrading
   never looks like losing every account and message; startup prints how to
   move it (see :func:`legacy_data_notice`).
4. Otherwise a **per-user data directory**: ``$XDG_DATA_HOME/minimost``
   (``~/.local/share/minimost``) on Linux, ``~/Library/Application
   Support/MiniMost`` on macOS, ``%LOCALAPPDATA%\\MiniMost`` on Windows.

Whichever is chosen is created (with parents) if it does not exist yet.

Settings
--------
:func:`settings_file` is ``settings.json`` *in the data root*, seeded from the
defaults shipped inside the package the first time it is needed, so an
operator edits a file that survives upgrades instead of one buried in
``site-packages``.  A source checkout is the exception: there it stays the
tracked ``src/minimost/settings.json``, as before.
"""

import os
import shutil
import sys
from pathlib import Path

_PACKAGE_DIR = Path(__file__).resolve().parent
SETTINGS_NAME = "settings.json"
# The settings that ship with the package: the defaults, and in a source
# checkout the live settings file itself.
BUNDLED_SETTINGS = _PACKAGE_DIR / SETTINGS_NAME
# src/minimost/paths.py -> parents[2] is the checkout root (the directory that
# holds src/, tests/, pyproject.toml). From an installed wheel the same
# expression lands inside the Python installation (``.../lib/python3.X``), which
# is where data went before per-user directories: the *legacy* location.
_CHECKOUT_ROOT = _PACKAGE_DIR.parents[1]
# A file MiniMost always creates in its data root, used to recognise one.
_DATA_MARKER = "auth.db"
# Everything MiniMost keeps in a data root, for anyone moving one by hand. The
# legacy location can be the interpreter's own lib directory, so "move the
# whole folder" is never the advice.
DATA_ENTRIES = (
    "auth.db",
    "presence.db",
    "secret.key",
    "tokens.json",
    SETTINGS_NAME,
    "ca.pem",
    "ca-key.pem",
    "cert.pem",
    "key.pem",
    "audit.log*",
    "users/",
    "uploads/",
    "avatars/",
    "emojis/",
)


def _is_source_checkout() -> bool:
    """Whether this package is running from a git checkout's ``src/`` tree."""
    return _PACKAGE_DIR.parent.name == "src" and (
        (_CHECKOUT_ROOT / "setup.cfg").is_file()
        or (_CHECKOUT_ROOT / "pyproject.toml").is_file()
    )


def user_data_dir() -> Path:
    """Return the platform's per-user data directory for MiniMost.

    :returns: e.g. ``~/.local/share/minimost`` on Linux.
    :rtype: pathlib.Path
    """
    home = Path.home()
    if sys.platform.startswith("win"):
        base = os.environ.get("LOCALAPPDATA")
        return (Path(base) if base else home / "AppData" / "Local") / "MiniMost"
    if sys.platform == "darwin":
        return home / "Library" / "Application Support" / "MiniMost"
    xdg = os.environ.get("XDG_DATA_HOME")
    return (Path(xdg) if xdg else home / ".local" / "share") / "minimost"


def _legacy_data_dir():
    """The pre-per-user data location of an installed package, if it has data.

    :returns: The legacy directory when it holds MiniMost data, else ``None``.
    :rtype: pathlib.Path or None
    """
    if _is_source_checkout():
        return None
    return _CHECKOUT_ROOT if (_CHECKOUT_ROOT / _DATA_MARKER).is_file() else None


def data_dir() -> Path:
    """Return the absolute path of the writable data root.

    See the module docstring for the resolution order.  The directory is
    created (parents included) if it does not yet exist, so callers can rely on
    it being present.

    :returns: Absolute path to the data root.
    :rtype: pathlib.Path
    """
    env = os.environ.get("MINIMOST_DATA_DIR")
    if env:
        path = Path(env).expanduser()
    elif _is_source_checkout():
        return _CHECKOUT_ROOT
    else:
        path = _legacy_data_dir() or user_data_dir()
    path.mkdir(parents=True, exist_ok=True)
    return path.resolve()


def settings_file() -> Path:
    """Return the ``settings.json`` MiniMost reads its configuration from.

    In a source checkout that is the bundled file.  Everywhere else it is
    ``settings.json`` in :func:`data_dir`, copied from the bundled defaults the
    first time this is called; if that copy cannot be made (a read-only data
    root, say) the bundled defaults are used as they are.

    :returns: Path of the settings file to read.
    :rtype: pathlib.Path
    """
    if _is_source_checkout() and not os.environ.get("MINIMOST_DATA_DIR"):
        return BUNDLED_SETTINGS
    path = data_dir() / SETTINGS_NAME
    if not path.exists():
        try:
            shutil.copyfile(str(BUNDLED_SETTINGS), str(path))
        except OSError:
            return BUNDLED_SETTINGS
    return path


def legacy_data_notice():
    """Explain how to move data out of the legacy location, if it is in use.

    :returns: A message for the operator, or ``None`` when there is nothing to
        say (data is not in the legacy location, or ``MINIMOST_DATA_DIR`` picks
        the directory explicitly).
    :rtype: str or None
    """
    if os.environ.get("MINIMOST_DATA_DIR"):
        return None
    legacy = _legacy_data_dir()
    if legacy is None:
        return None
    return (
        "MiniMost data is inside the Python installation at {0}, where older "
        "releases kept it; it can be lost when Python is upgraded or MiniMost "
        "is uninstalled. To move it, stop MiniMost and move these from there "
        "to {1} (or set MINIMOST_DATA_DIR to choose another directory): "
        "{2}.".format(legacy, user_data_dir(), ", ".join(DATA_ENTRIES))
    )
