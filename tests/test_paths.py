"""Tests for minimost.paths: where data and settings live."""

import json
import sys

import pytest

import minimost.paths as paths


@pytest.fixture
def installed(tmp_path, monkeypatch):
    """Pretend the package is installed in site-packages, not a checkout.

    Lays out ``<tmp>/lib/python3.X/site-packages/minimost`` with a bundled
    settings.json and returns the ``lib/python3.X`` directory, which is the
    legacy data location for that layout.
    """
    lib = tmp_path / "lib" / "python3.X"
    package = lib / "site-packages" / "minimost"
    package.mkdir(parents=True)
    bundled = package / "settings.json"
    bundled.write_text(json.dumps({"channels": ["general"]}))
    monkeypatch.setattr(paths, "_PACKAGE_DIR", package)
    monkeypatch.setattr(paths, "_CHECKOUT_ROOT", lib)
    monkeypatch.setattr(paths, "BUNDLED_SETTINGS", bundled)
    monkeypatch.delenv("MINIMOST_DATA_DIR", raising=False)
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "xdg"))
    return lib


def test_checkout_uses_checkout_root_and_bundled_settings(monkeypatch):
    monkeypatch.delenv("MINIMOST_DATA_DIR", raising=False)
    assert paths._is_source_checkout()
    assert paths.data_dir() == paths._CHECKOUT_ROOT
    assert paths.settings_file() == paths.BUNDLED_SETTINGS
    assert paths.legacy_data_notice() is None


def test_installed_defaults_to_user_data_dir(installed, tmp_path):
    expected = tmp_path / "xdg" / "minimost"
    assert paths.data_dir() == expected.resolve()
    assert expected.is_dir()
    assert paths.legacy_data_notice() is None


def test_installed_keeps_using_legacy_data(installed):
    (installed / "auth.db").write_bytes(b"")
    assert paths.data_dir() == installed.resolve()
    notice = paths.legacy_data_notice()
    assert str(installed) in notice
    assert str(paths.user_data_dir()) in notice
    assert "users/" in notice


def test_env_var_wins_over_legacy_data(installed, tmp_path, monkeypatch):
    (installed / "auth.db").write_bytes(b"")
    target = tmp_path / "chosen" / "nested"
    monkeypatch.setenv("MINIMOST_DATA_DIR", str(target))
    assert paths.data_dir() == target.resolve()
    assert target.is_dir()
    assert paths.legacy_data_notice() is None


def test_env_var_in_checkout_moves_settings_too(tmp_path, monkeypatch):
    monkeypatch.setenv("MINIMOST_DATA_DIR", str(tmp_path))
    assert paths.settings_file() == (tmp_path / "settings.json").resolve()


def test_settings_seeded_from_bundled_once(installed, tmp_path):
    settings = paths.settings_file()
    assert settings == (tmp_path / "xdg" / "minimost" / "settings.json").resolve()
    assert json.loads(settings.read_text()) == {"channels": ["general"]}
    # An operator's edit survives: the copy is never re-seeded.
    settings.write_text(json.dumps({"channels": ["mine"]}))
    assert json.loads(paths.settings_file().read_text()) == {"channels": ["mine"]}


def test_settings_fall_back_to_bundled_when_copy_fails(installed, monkeypatch):
    def refuse(*_args):
        raise PermissionError("read-only")

    monkeypatch.setattr(paths.shutil, "copyfile", refuse)
    assert paths.settings_file() == paths.BUNDLED_SETTINGS


@pytest.mark.parametrize(
    "platform, env, expected",
    [
        ("linux", {"XDG_DATA_HOME": "/x"}, "/x/minimost"),
        ("linux", {}, "~/.local/share/minimost"),
        ("darwin", {}, "~/Library/Application Support/MiniMost"),
        ("win32", {"LOCALAPPDATA": "/appdata"}, "/appdata/MiniMost"),
        ("win32", {}, "~/AppData/Local/MiniMost"),
    ],
)
def test_user_data_dir_per_platform(monkeypatch, tmp_path, platform, env, expected):
    monkeypatch.setattr(sys, "platform", platform)
    monkeypatch.setattr(paths.Path, "home", staticmethod(lambda: tmp_path))
    for name in ("XDG_DATA_HOME", "LOCALAPPDATA"):
        monkeypatch.delenv(name, raising=False)
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    # Compare with forward slashes on both sides: on Windows str(tmp_path) uses
    # backslashes, while the expected tails are written with "/".
    want = tmp_path.as_posix() + expected[1:] if expected.startswith("~") else expected
    assert str(paths.user_data_dir()).replace("\\", "/") == want
