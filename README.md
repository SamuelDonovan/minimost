<p align="center">
    <img src="https://raw.githubusercontent.com/SamuelDonovan/minimost/main/docs/_static/minimost-banner.jpg" alt="MiniMost" width="720">
</p>

<p align="center">
  <b>Team chat that's truly yours.</b><br>
  Channels, DMs, voice rooms, screen sharing and search, on your own network.<br>
  Two commands to get going. No cloud, no database server, no seat limits.
</p>

<p align="center">
  <a href="https://minimost.readthedocs.io/en/latest/overview.html#trailer"><img src="https://raw.githubusercontent.com/SamuelDonovan/minimost/main/docs/_static/minimost-trailer.webp" alt="A short tour of MiniMost: live chat, Ctrl+K, code, voice rooms and screen sharing" width="860"></a>
</p>

<p align="center">
  <a href="https://minimost.readthedocs.io/en/latest/overview.html#trailer"><b>▶ Watch the full trailer</b></a> (76 seconds, with sound)
  &nbsp;·&nbsp; <a href="#quick-start"><b>Quick start</b></a>
  &nbsp;·&nbsp; <a href="https://minimost.readthedocs.io/en/latest/"><b>Documentation</b></a>
</p>

[![PyPI](https://img.shields.io/pypi/v/minimost.svg)](https://pypi.org/project/minimost/)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](https://github.com/SamuelDonovan/minimost/blob/main/LICENSE)
[![Python: 3.6+](https://img.shields.io/badge/python-3.6%20%7C%203.7%20%7C%203.8%20%7C%203.9%20%7C%203.10%20%7C%203.11%20%7C%203.12%20%7C%203.13-blue.svg)](https://www.python.org/)
[![Build](https://github.com/SamuelDonovan/minimost/actions/workflows/build.yml/badge.svg)](https://github.com/SamuelDonovan/minimost/actions/workflows/build.yml)
[![Documentation Status](https://readthedocs.org/projects/minimost/badge/?version=latest)](https://minimost.readthedocs.io/en/latest/)

**MiniMost** is a lightweight, self-hosted chat platform built for private networks. It runs entirely on Python and SQLite — no external database, no root access, no infrastructure required. Just Flask and a browser.

---

## See it in action

<table>
  <tr>
    <td width="50%" valign="top"><img src="https://raw.githubusercontent.com/SamuelDonovan/minimost/main/docs/_static/screenshot-chat.png" alt="The MiniMost chat window"><br><b>Every conversation, live</b><br>Channels, DMs, replies, reactions, typing dots and read receipts.</td>
    <td width="50%" valign="top"><img src="https://raw.githubusercontent.com/SamuelDonovan/minimost/main/docs/_static/screenshot-jump.webp" alt="The Jump to box, opened with Ctrl+K"><br><b>Go anywhere with Ctrl+K</b><br>Type a few letters to reach any person, channel, voice room or action.</td>
  </tr>
  <tr>
    <td width="50%" valign="top"><img src="https://raw.githubusercontent.com/SamuelDonovan/minimost/main/docs/_static/screenshot-code.webp" alt="A Python code block with line 4 highlighted"><br><b>Made for people who write code</b><br>Pasted code is recognized and highlighted, and you can link to a single line.</td>
    <td width="50%" valign="top"><img src="https://raw.githubusercontent.com/SamuelDonovan/minimost/main/docs/_static/screenshot-message-search.png" alt="Search results for the word thermal"><br><b>Find anything</b><br>Full-text search across every message you can read, in an instant.</td>
  </tr>
  <tr>
    <td width="50%" valign="top"><img src="https://raw.githubusercontent.com/SamuelDonovan/minimost/main/docs/_static/screenshot-voice.webp" alt="A voice room with a shared screen"><br><b>Drop in and talk</b><br>Voice rooms and screen sharing, sent straight between computers.</td>
    <td width="50%" valign="top"><img src="https://raw.githubusercontent.com/SamuelDonovan/minimost/main/docs/_static/screenshot-phone.webp" alt="MiniMost on a desktop and a phone"><br><b>On every screen</b><br>Works in any modern browser and installs as an app on phones.</td>
  </tr>
  <tr>
    <td width="50%" valign="top"><img src="https://raw.githubusercontent.com/SamuelDonovan/minimost/main/docs/_static/screenshot-themes.webp" alt="The dark, light and high-contrast themes side by side"><br><b>Dark, light or high contrast</b><br>Pick a theme, or follow your system's.</td>
    <td width="50%" valign="top"><img src="https://raw.githubusercontent.com/SamuelDonovan/minimost/main/docs/_static/screenshot-login.png" alt="The sign-in page"><br><b>In within seconds</b><br>A username and a password. No email, no approval, no waiting.</td>
  </tr>
</table>

---

## Quick start

```bash
pipx install minimost   # 1. install (needs Python 3.6+; Flask comes with it)
minimost                # 2. run → https://127.0.0.1:5000
```

No `pipx`? Use a virtual environment instead. Plain `pip install minimost` also works where your system allows it, but Debian, Ubuntu, Arch and other recent distributions refuse it with an "externally-managed-environment" error:

```bash
python3 -m venv ~/minimost-venv
~/minimost-venv/bin/pip install minimost
~/minimost-venv/bin/minimost
```

Then:

1. **Open [https://127.0.0.1:5000](https://127.0.0.1:5000).** Your browser warns that the connection isn't private. That's expected the first time: see [About the certificate warning](#about-the-certificate-warning).
2. **Click Sign up** and pick a username and password. Passwords need **at least 15 characters**, including an uppercase letter, a lowercase letter, a digit and a special character.
3. **Start chatting.** Anyone who can reach the server can sign up the same way; there are no accounts to create in advance.

To let others on your network join, listen on all interfaces and have them open `https://<server-ip>:5000`:

```bash
minimost --host 0.0.0.0
```

MiniMost keeps everything (accounts, messages, uploads, its certificate and `settings.json`) in one folder, which it prints when it starts. See [Where your data lives](#where-your-data-lives).

> On Red Hat / Fedora? Skip pip and install the packaged systemd service straight from COPR — see [On Red Hat / Fedora (COPR)](#on-red-hat--fedora-copr).

---

## Features

- ⚡ **Sign up in seconds** — pick a username and password and you're in; no email verification, no waiting. Changed your mind? Accounts can be deleted just as quickly.
- 🔒 **Your password stays secret** — passwords are hashed and salted (PBKDF2) with enforced complexity (15+ characters by default), so not even the server admin can see what you typed.
- 📁 **Messages are read-protected** — the message database is locked down on disk, so your conversations aren't sitting around for anyone to open.
- 💬 **Channels & direct messages** — public channels (configurable), invite-only private channels you can rename and manage, and one-on-one or group DMs that keep going so anyone can catch up on what they missed.
- ⌨️ **Go anywhere with Ctrl+K** — type a few letters to jump to any person, channel, voice room or action, or to search messages, without leaving the keyboard.
- 🔍 **Every message is saved & searchable** — nothing disappears, and full-text search finds any message in an instant. New users see the history from day one.
- 📷 **Images show up inline** — paste, drag-and-drop, or use the paperclip button to attach any file. Images (`.png`, `.jpg`, `.jpeg`, `.webp`, and animated `.gif`) embed right in the conversation; everything else becomes a download link. Whether a file is an image is decided by its extension.
- ✏️ **Replies, edits & reactions** — quote any message to reply in context, edit or delete your own messages, and react with emoji, including custom emoji anyone can upload. Messages support bold, italic, links, code blocks with syntax highlighting, quotes and lists. Every change syncs to everyone in real time.
- 🧑‍💻 **Built for people who write code** — paste code and MiniMost offers to format it in the right language. Longer blocks get line numbers, and clicking one copies a link to that exact line.
- 🎫 **Auto-links** — `#channel` becomes a link by itself, and an admin can teach it your ticket numbers and commit hashes in `settings.json`.
- 📡 **Keeps going when the network doesn't** — a message sent while you're disconnected waits in the conversation and sends itself, in order, when the connection returns.
- 📌 **Pinned messages** — pin the message that matters to the top of a channel so it stops scrolling away. Pins are public: they belong to the channel, not to you, so everyone sees the same list, anyone can pin anyone's message, and the header shows a count that opens the list — click any entry to jump straight to it.
- 🔖 **Private bookmarks** — save any message for yourself. Bookmarks are private: only you ever see them, and one list gathers them from every channel and DM, so you can jump back to anything you saved.
- 🕒 **Scheduled messages** — write a message now and have it sent later: click the clock beside Send and pick a time. It waits at the bottom of the conversation where only you can see it, clearly marked as not sent yet, and you can move or cancel it. You don't need to be online when it goes out, and if the server is down at that moment the message is sent as soon as it is back. Everyone can see that it was scheduled.
- 📊 **Polls** — ask a question and watch the votes come in. Let people pick several options or add their own, keep it anonymous, or set when it ends. Typing `/poll Lunch?` works too.
- ⏰ **Reminders** — choose **⋯ → Remind me…** on any message to be reminded about it later: in 20 minutes, in an hour, tomorrow morning, next week, or any date and time you pick. When the time comes you get a notification that jumps straight to the message. Only you are reminded; nobody else is told.
- 🔗 **Message links** — choose **⋯ → Copy link** on any message to get an address that opens the conversation right there: paste it in a ticket, a commit or another channel. A link works only for people who can already read the message, even if they have to log in first.
- 👀 **Presence, status & @mentions** — see who's online, watch the typing dots, and ping the right person with an @mention (or `@everyone` / `@here` for the whole channel). Set a status message with an emoji ("In a meeting", "Out sick") that clears itself after a time you choose. Mentions alert you with a sound and desktop notification even while the tab is focused, and read receipts show who's seen your messages.
- 📬 **Unread tracking** — channels with new messages stand out in the sidebar, and you can mark a message unread to come back to it later.
- 📞 **Voice & screen sharing** — jump on a call or share your screen right from the chat in any DM or private channel. Calls grow into group calls with the in-call "Add person" button, and participant tiles reflow automatically with live speaking indicators.
- 🔊 **Drop-in voice rooms** — always-open rooms in the sidebar that show who's inside. One click joins, and nobody's phone rings. Make private ones for just the people you choose.
- 🔗 **Meeting links** — create a link that anyone with an account can use to join a voice and screen-share meeting, even if they have to log in or sign up first. Links last an hour, a day or a week, and can be revoked at any time.
- 🛡️ **LAN-first, peer-to-peer media** — call and screen-share media is sent directly between participants over WebRTC and never touches the server. A small bundled STUN server means there's nothing external to configure — it even works on fully air-gapped LANs.
- 🎨 **Make it yours** — upload a profile avatar (or use the default initials), pick a display-name colour and a dark, light or high-contrast theme, and hide DM threads you're done with (they reappear if a new message arrives).
- 🔔 **Notifications, your way** — choose per channel whether to be notified of every message, only mentions, or nothing, and mute noisy channels entirely. Desktop and sound alerts can be switched off with one click, and you can pick your new-message sound from thirty originals.
- 🖥️ **Works everywhere** — runs in any modern browser on Linux, Windows, macOS, Android and iOS, and installs as an app (PWA). Phones get a touch-friendly layout with a drawer sidebar, and pinching resizes the text instead of zooming the page.
- 🧹 **Tidies up after itself** — a background thread automatically removes old messages and attachments past a configurable age (default: 770 days for messages, 30 for files) and trims the oldest content once the database or uploads grow past a size cap. Runs every 24 hours, no cron job required.
- 🚪 **Sign out everywhere** — one button ends every session on every device, for when you leave a computer signed in.
- 🗑️ **Account self-deletion** — delete your own account from Settings. A soft delete re-attributes your messages to "Deleted User" while preserving chat history; a hard delete removes every message you ever sent. Both require password confirmation.
- 🔑 **Admin password reset** — generate a one-time, time-limited reset URL from the CLI; the user gets an in-app notification when a reset is requested.

---

## Free, MIT licensed, and fully auditable

MiniMost is released under the [MIT License](https://github.com/SamuelDonovan/minimost/blob/main/LICENSE) — free to use, free to modify, and free to redistribute, with no strings attached. The one exception is the bundled emoji font, which has its own [free licenses](src/minimost/static/fonts/README.txt) that ask for credit.

- 💯 **Truly free** — there's no license to set up, no activation key, no seat count to track, and no paid tier hiding features behind a paywall.
- 👥 **No user limit** — invite your whole team, your whole company, or your whole LAN. The software never counts heads or asks you to upgrade.
- 🔍 **Every line is open to inspect & audit** — all of the code is right here in this repository. Unlike "open core" products that ship a stripped-down public version while keeping the real functionality closed, there is no hidden enterprise edition and nothing held back. What you read is exactly what you run.

---

## How MiniMost compares

MiniMost trades breadth of features for something most chat platforms can't offer: it's fully open, runs on your own private network with no external services, and installs in one command. Here's how it lines up against common alternatives.

|                              | **MiniMost**                                      | **Mattermost**                           | **Cisco Jabber**                  | **Microsoft Teams**        | **Slack**                        | **Skype**¹                               |
| ---------------------------- | ------------------------------------------------- | ---------------------------------------- | --------------------------------- | -------------------------- | -------------------------------- | ---------------------------------------- |
| **License**                  | MIT                                               | Open core (source-available + paid EE)   | Proprietary                       | Proprietary                | Proprietary                      | Proprietary                              |
| **Source open & auditable**  | ✅ Fully — every line public                      | ⚠️ Core only; enterprise features closed | ❌                                | ❌                         | ❌                               | ❌                                       |
| **Cost**                     | Free, forever                                     | Free core; paid tiers                    | Paid (Cisco licensing)            | Paid (Microsoft 365 plans) | Freemium; paid per-seat tiers    | Was free                                 |
| **User / seat limit**        | Unlimited                                         | Free Team Ed. capped (≤250 users)        | Per-license                       | Per-license                | Free tier limited; paid per-seat | n/a                                      |
| **Self-host on private LAN** | ✅                                                | ✅                                       | ⚠️ On-prem, needs Cisco UC infra  | ❌ Cloud (SaaS)            | ❌ Cloud (SaaS)                  | ⚠️ Consumer cloud; SfB Server is on-prem |
| **Works fully air-gapped**   | ✅                                                | ⚠️ Possible, with effort                 | ⚠️                                | ❌                         | ❌                               | ❌                                       |
| **Database**                 | SQLite (bundled, file-based)                      | PostgreSQL (external, you run it)        | Cisco UC backend                  | Microsoft cloud            | Slack cloud                      | Microsoft cloud                          |
| **Runtime dependencies**     | Python + Flask                                    | Go binary + DB + reverse proxy           | CUCM / IM&P servers               | Microsoft 365 tenant       | Internet account                 | Internet account                         |
| **Ease of setup**            | One `pip`/`dnf` command                           | Moderate (DB, config, proxy)             | Heavy (enterprise infrastructure) | Account signup             | Account signup                   | n/a                                      |
| **Voice / video / screen**   | ✅ Voice & screen, P2P over LAN (no camera video) | ⚠️ Via calls plugin / integrations       | ✅                                | ✅                         | ✅                               | ✅                                       |

¹ Consumer Skype retired May 2025; Skype for Business Server is on-prem (end of support Oct 2025).

This isn't a feature-count contest — the big platforms have far more functionality (see the [FAQ](#faq)). MiniMost wins only where it's designed to: zero infrastructure, full auditability, and running on a network with no internet at all.

---

## Requirements

- Python 3.6+
- Flask, which is installed along with MiniMost

That's it: no database server, no `openssl`, no internet connection.

---

## Installation

### From PyPI (recommended)

```bash
pipx install minimost
```

[pipx](https://pipx.pypa.io/) installs MiniMost in its own environment and puts the `minimost` command on your `PATH`. Without it, use a virtual environment as shown in the [Quick start](#quick-start), or `pip install minimost` where your system allows it. Upgrade later with `pipx upgrade minimost` (or `pip install -U minimost`); your data and settings are kept.

### From source

```bash
git clone https://github.com/SamuelDonovan/minimost.git
cd minimost
pip install -e .
```

### On Red Hat / Fedora (COPR)

MiniMost is packaged for Fedora, RHEL, and their rebuilds (Rocky, Alma, CentOS Stream) via [COPR](https://copr.fedorainfracloud.org/coprs/samuel-donovan-fas/Minimost/). This installs MiniMost as a proper RPM with a hardened systemd service — no `pip`, no virtualenv.

```bash
# Enable the COPR repository (one-time). On RHEL/EL, first install the plugin:
#   sudo dnf install -y dnf-plugins-core
sudo dnf copr enable samuel-donovan-fas/Minimost

# Install the package
sudo dnf install minimost

# Start it now and on every boot
sudo systemctl enable --now minimost
```

The RPM ships a locked-down systemd unit that runs MiniMost under a transient `DynamicUser`, keeping all state (databases, uploads, TLS material) under `/var/lib/minimost`. Its settings are in `/var/lib/minimost/settings.json`. The service listens on **HTTPS port 6767** by default:

```bash
systemctl status minimost          # check it's running
sudo systemctl restart minimost    # apply settings.json changes
journalctl -u minimost -f          # follow the logs
```

Browse to `https://<server-ip>:6767`. Clients can fetch the CA certificate to trust at `https://<server-ip>:6767/ca.pem`. Remember to open the port (and UDP `3478` for calls) in `firewalld`:

```bash
sudo firewall-cmd --permanent --add-port=6767/tcp
sudo firewall-cmd --permanent --add-port=3478/udp
sudo firewall-cmd --reload
```

### From wheel (latest dev build)

Download the latest `.whl` from the [releases page](https://github.com/SamuelDonovan/minimost/releases/tag/dev), then:

```bash
pip install minimost-*.whl
```

### Without internet access

On a machine with internet access, download MiniMost and everything it needs:

```bash
pip download minimost -d minimost-wheels
```

Copy the `minimost-wheels` folder to the offline machine, then install from it without contacting PyPI:

```bash
pip install --no-index --find-links minimost-wheels minimost
```

Run `pip download` with the same Python version and operating system as the offline machine, since a few of Flask's dependencies are platform-specific. To install the latest dev build offline, add the downloaded `.whl` from the [releases page](https://github.com/SamuelDonovan/minimost/releases/tag/dev) to the folder and name it in place of `minimost`.

---

## Running

```bash
minimost
```

Or, from a git checkout without installing it:

```bash
PYTHONPATH=src python3 -m minimost
```

On first run MiniMost generates its own TLS certificate in pure Python (no `openssl` binary required) and serves over **HTTPS**. The server starts at [https://127.0.0.1:5000](https://127.0.0.1:5000) by default. Use `--host` and `--port` to change the bind address:

```bash
# Listen on all interfaces (accessible from other machines on the network)
minimost --host 0.0.0.0

# Listen on a specific IP and port
minimost --host 192.168.1.10 --port 8080
```

To reach the server from another machine, navigate to `https://<server-ip>:<port>` in a browser.

### About the certificate warning

The first time you open MiniMost, your browser warns you: "Your connection is not private" in Chrome and Edge, "Warning: Potential Security Risk Ahead" in Firefox, or "This Connection Is Not Private" in Safari. That's expected, and here's why.

MiniMost always serves HTTPS, because browsers only allow the microphone, camera and screen sharing on secure pages. Public certificate authorities only issue certificates for public domain names, so a server on a private network can't get one from them. Instead, on first run MiniMost creates its own small certificate authority (CA) and uses it to sign the server's certificate. Your connection is encrypted either way; the warning only means your browser has never heard of that CA, so it can't confirm who issued the certificate.

You have two ways past it:

- **Continue anyway.** In Chrome or Edge, click **Advanced** → **Proceed to … (unsafe)**. In Firefox, click **Advanced…** → **Accept the Risk and Continue**. In Safari, click **Show Details** → **visit this website**. Quick for trying MiniMost out, but the address bar keeps saying "Not secure", some browsers ask again later, and an installed app can't hide its address bar.
- **Trust MiniMost's CA (recommended for regular use).** Download it from `https://<server-ip>:<port>/ca.pem`, or in MiniMost press `?` and click **Download certificate** under **Trusting this site**. Then import it:
  - **Chrome / Edge:** open `chrome://certificate-manager` → **Local certificates** → **Trusted Certificates** → **Import**, choose the file, and restart the browser.
  - **Firefox:** **Settings** → **Privacy & Security** → **Certificates** → **View Certificates…** → **Authorities** → **Import…**, then tick **Trust this CA to identify websites**.
  - **Other devices and system-wide:** see [Trusting the certificate](https://minimost.readthedocs.io/en/latest/deployment.html#trusting-the-certificate) in the docs.

  You only do this once per device. The server certificate renews itself, signed by the same CA, so there's nothing to re-import.

Only trust a CA from a MiniMost server you run or trust. A trusted CA can vouch for any website on that device, which is why its private key (`ca-key.pem` in the data folder) is readable only by the account MiniMost runs as, and is never served. To use a certificate from your organisation's own CA instead, put it and its key in the data folder as `cert.pem` and `key.pem`, and delete MiniMost's `ca.pem` and `ca-key.pem` if it has already made them. While those two files exist, MiniMost replaces any certificate its CA didn't sign.

### Where your data lives

MiniMost keeps everything it stores in one folder: accounts (`auth.db`), messages (`users/`), uploads, avatars, custom emoji, the TLS certificate and its key, the session-signing `secret.key`, and `settings.json`. It prints the folder when it starts:

```text
 * Data folder: /home/you/.local/share/minimost
 * Settings: /home/you/.local/share/minimost/settings.json
```

Where that is depends on how you installed it:

- **`pipx`, `pip` or a virtual environment:** `~/.local/share/minimost` on Linux (or `$XDG_DATA_HOME/minimost`), `~/Library/Application Support/MiniMost` on macOS, and `%LOCALAPPDATA%\MiniMost` on Windows.
- **A git checkout:** the checkout itself, next to `src/`. Settings stay in `src/minimost/settings.json`.
- **The COPR / RPM package:** `/var/lib/minimost`.

Set `MINIMOST_DATA_DIR` to use any other folder, for example `MINIMOST_DATA_DIR=/srv/minimost minimost`. Run `minimost reset-password` and `minimost tokens` with the same value, so they find the same accounts. Back up this folder to back up MiniMost, and keep `secret.key` with it: losing it signs everyone out.

> **Upgrading from 0.0.4 or earlier?** Those releases kept data inside the Python installation, where upgrading Python or uninstalling MiniMost could delete it. MiniMost keeps using that folder if it finds data there, and prints a warning at startup that says where it is and how to move it.

> **Note:** HTTPS is required for voice calling and screen sharing (browsers only allow microphone, screen capture and WebRTC access in secure contexts). The certificate is generated in pure Python (standard library only — no `openssl` binary required), so this works the same on Linux, macOS, and Windows.

> **Note:** Calls and screen shares connect peers directly over WebRTC. For this to work, peers must be on the **same LAN/subnet** and able to reach each other (and the bundled STUN server on UDP `3478`, configurable via `stun_port` in `settings.json`) over UDP. No public STUN/TURN server is used, so calls work on air-gapped networks, but they will not traverse the public internet or connect peers on different subnets.

### Ports & firewall

| Port                                  | Protocol | Open on          | Required for                                            | Notes                                                                                              |
| ------------------------------------- | -------- | ---------------- | ------------------------------------------------------- | -------------------------------------------------------------------------------------------------- |
| `6767` (Gunicorn) / `5000` (dev)      | TCP      | Server (inbound) | Everything — web UI, chat, file uploads, call signaling | The only port needed for text chat. Set via `--port` or `gunicorn.conf.py`.                        |
| `3478`                                | UDP      | Server (inbound) | Voice calls & screen sharing                            | Bundled STUN server. Set via `stun_port` in `settings.json`.                                       |
| Ephemeral UDP (Linux `32768`–`60999`) | UDP      | Between clients  | WebRTC media (audio/screen)                             | Peer-to-peer, browser-chosen; only matters if clients run host firewalls or sit on segmented LANs. |

No outbound internet access is required (no external database, no public STUN/TURN) — MiniMost runs fully air-gapped. There is **no TURN relay**, so peers must be on the same LAN/subnet, and SQLite is file-based so there is no database port. See the [deployment docs](https://github.com/SamuelDonovan/minimost/blob/main/docs/deployment.rst) for an administrator setup checklist plus `firewalld` / `ufw` examples.

### Production deployment

The built-in Flask server is suitable for development and small private networks. For a more robust deployment, run MiniMost behind a WSGI server such as Gunicorn:

```bash
pip install gunicorn   # with pipx: pipx inject --include-apps minimost gunicorn

# From an installed package (wheel or `pip install -e .`) — uses the config
# module shipped inside the package, so no source checkout is required:
gunicorn "minimost:create_app()" -c python:minimost.gunicorn_conf

# From a source checkout — equivalent thin shim that re-exports the same config:
gunicorn "minimost:create_app()" --config gunicorn.conf.py
```

Both forms handle automatic TLS certificate generation before Gunicorn starts, and listen on port **6767** (add `--bind 0.0.0.0:<port>` to change it). The bundled `gunicorn.conf.py` is a thin shim around the packaged `minimost.gunicorn_conf` module, so the two are interchangeable.

### Configuration

MiniMost works without any configuration. To change something, edit `settings.json` in the [data folder](#where-your-data-lives); the startup output prints its path. MiniMost creates it from the shipped defaults the first time it runs, and upgrades leave your copy alone. In a git checkout it's `src/minimost/settings.json` instead. Every key is optional: delete one to get the built-in default back.

The shipped file:

```json
{
  "channels": ["general", "software", "firmware", "systems", "off-topic"],
  "image_retention_days": 30,
  "file_retention_days": 30,
  "message_retention_days": 770,
  "max_message_db_size_mb": 1024,
  "max_upload_dir_size_mb": 2048,
  "max_upload_size_mb": 25,
  "max_avatar_size_mb": 5,
  "max_emoji_size_kb": 512,
  "stun_port": 3478,
  "voice_rooms": ["Lounge", "Pairing"],
  "auto_links": [],
  "meetings_enabled": true,
  "meeting_max_participants": 10,
  "max_login_attempts": 5,
  "lockout_duration_minutes": 15,
  "password_min_length": 15,
  "password_history_count": 5,
  "password_min_age_hours": 0,
  "password_max_age_days": 0,
  "session_idle_minutes": 20160,
  "audit_log_max_size_mb": 10,
  "audit_log_max_age_days": 30,
  "audit_log_backups": 12,
  "rate_limit_enabled": true,
  "max_event_streams_per_user": 12,
  "rate_limits": {
    "login": [60, 60],
    "signup": [20, 3600],
    "password_reset": [30, 3600],
    "send": [240, 60],
    "avatar": [60, 3600],
    "emoji": [60, 3600],
    "create_channel": [60, 3600],
    "create_meeting": [60, 3600]
  }
}
```

MiniMost bounds disk usage two complementary ways: **age-based** retention deletes content once it gets old enough, and **size-based** caps delete content once a store grows past a limit (whichever triggers first). Size-cap eviction is **fair** — the account consuming the most space is trimmed first — so one user flooding messages or uploads cannot delete everyone else's data. Note the difference between the two upload settings: `max_upload_size_mb` is a per-file ceiling enforced at upload time, while `max_upload_dir_size_mb` caps the _total_ size of all stored attachments.

MiniMost also includes built-in **denial-of-service throttles** (no external dependency): per-IP/per-user [rate limits](docs/security.rst) on abuse-prone routes (login, signup, message send, uploads) and a cap on concurrent live-update streams per user. They are generous enough that normal use never trips them; tune or disable them with the `rate_limit_enabled`, `max_event_streams_per_user`, and `rate_limits` keys.

| Key                          | Shipped value           | Description                                                                                                                                |
| ---------------------------- | ----------------------- | ------------------------------------------------------------------------------------------------------------------------------------------ |
| `channels`                   | five channels           | Public channel names shown in the sidebar, in order. If the key is missing, just `general`. Restart required.                              |
| `image_retention_days`       | `30`                    | Days before image attachments (GIFs included) are deleted. No restart needed.                                                              |
| `file_retention_days`        | `30`                    | Days before other attachments are deleted. No restart needed.                                                                              |
| `message_retention_days`     | `770`                   | Days before messages are permanently deleted. No restart needed.                                                                           |
| `max_message_db_size_mb`     | `1024`                  | Size cap (MB) for the message database; the heaviest sender's oldest messages go first. `0` disables. No restart needed.                   |
| `max_upload_dir_size_mb`     | `2048`                  | Size cap (MB) for all stored attachments together; the heaviest uploader's oldest files go first. `0` disables. No restart needed.         |
| `max_upload_size_mb`         | `25`                    | Largest single attachment, in MB. Restart required.                                                                                        |
| `max_avatar_size_mb`         | `5`                     | Largest profile picture upload, in MB. Restart required.                                                                                   |
| `max_emoji_size_kb`          | `512`                   | Largest custom emoji image, in KB. Restart required.                                                                                       |
| `stun_port`                  | `3478`                  | UDP port of the bundled STUN server used by calls and screen sharing (`1`–`65535`). Restart required.                                      |
| `voice_rooms`                | `["Lounge", "Pairing"]` | Always-open voice rooms in the sidebar. `[]` removes them. No restart needed.                                                              |
| `auto_links`                 | `[]`                    | Patterns to turn into links, such as ticket numbers and commit hashes. See the configuration docs for examples. No restart needed.         |
| `meetings_enabled`           | `true`                  | Whether meeting links can be created and used. `false` turns them all off. No restart needed.                                              |
| `meeting_max_participants`   | `10`                    | Most people in one meeting (at least 2). Everyone connects to everyone else, so raise it with care. No restart needed.                     |
| `max_login_attempts`         | `5`                     | Failed logins in a row before an account is locked. `0` disables lockout. No restart needed.                                               |
| `lockout_duration_minutes`   | `15`                    | How long a locked account stays locked. No restart needed.                                                                                 |
| `password_min_length`        | `15`                    | Minimum password length. Can be raised, never lowered below 15. No restart needed.                                                         |
| `password_history_count`     | `5`                     | How many previous passwords can't be reused. `0` disables. No restart needed.                                                              |
| `password_min_age_hours`     | `0`                     | Hours before a user may change their password again. `0` disables. No restart needed.                                                      |
| `password_max_age_days`      | `0`                     | Days before a password expires. `0` disables. No restart needed.                                                                           |
| `session_idle_minutes`       | `20160`                 | Minutes of inactivity before a user is signed out (two weeks). `0` disables. Restart required.                                             |
| `audit_log_max_size_mb`      | `10`                    | Rotate the security audit log at this size. `0` disables. Restart required.                                                                |
| `audit_log_max_age_days`     | `30`                    | Rotate the security audit log after this many days. `0` disables. Restart required.                                                        |
| `audit_log_backups`          | `12`                    | Rotated audit logs to keep. `0` keeps all. Takes effect at the next rotation.                                                              |
| `rate_limit_enabled`         | `true`                  | Master switch for the built-in DoS throttles (request rate limits and the live-update stream cap). Restart required.                       |
| `max_event_streams_per_user` | `12`                    | Live-update (`/events`) streams one user may hold open; more get `429`. No restart needed.                                                 |
| `rate_limits`                | _(see above)_           | Per-route limits as `{action: [max, window_seconds]}`. Omitted actions keep their default; exceeding one returns `429`. No restart needed. |

The [configuration docs](https://minimost.readthedocs.io/en/latest/configuration.html) explain each key in full, including the [STIG](https://minimost.readthedocs.io/en/latest/stig_compliance.html) values for the password and session keys.

---

## Keyboard Shortcuts

### Messaging

| Key             | Action                                                             |
| --------------- | ------------------------------------------------------------------ |
| `Enter`         | Send message                                                       |
| `Shift + Enter` | New line                                                           |
| `↑`             | Edit your last message (with the message box empty)                |
| `@`             | Open the mention dropdown (`↑`/`↓` navigate, `Enter`/`Tab` accept) |
| `Esc`           | Unfocus input / close menus / cancel an edit                       |

When editing a message, `Enter` saves, the same as sending. If you set **Enter key** to **New line** in Settings, both sending and saving use `Ctrl + Enter` instead.

### Navigation

| Key                   | Action                                      |
| --------------------- | ------------------------------------------- |
| `i`                   | Focus message input                         |
| `o`                   | Start a new DM                              |
| `/` or `f`            | Search messages                             |
| `j` / `k`             | Scroll down / up                            |
| `d` / `u`             | Scroll down / up (2×)                       |
| `G`                   | Jump to bottom                              |
| `gg`                  | Jump to top                                 |
| `Ctrl + K`            | Jump to any person, channel, room or action |
| `Alt + ↑` / `Alt + ↓` | Previous / next conversation                |
| `?`                   | Open help menu                              |

### Visual Mode

Press `v` in normal mode (input unfocused) to enter visual mode, which highlights a single message for direct keyboard actions. The topbar shows `-- visual --` while active.

| Key       | Action                                          |
| --------- | ----------------------------------------------- |
| `v`       | Enter visual mode (selects most recent message) |
| `j` / `↓` | Move selection to next (newer) message          |
| `k` / `↑` | Move selection to previous (older) message      |
| `d` `d`   | Delete highlighted message (press twice)        |
| `c`       | Edit highlighted message                        |
| `o`       | Reply to highlighted message                    |
| `y`       | Copy highlighted message text to clipboard      |
| `l`       | Copy a link to the highlighted message          |
| `e`       | React to highlighted message with emoji         |
| `p`       | Pin / unpin highlighted message (public)        |
| `b`       | Bookmark / un-bookmark message (private)        |
| `m`       | Mark unread from the highlighted message        |
| `Esc`     | Exit visual mode                                |

### Text Formatting

| Key        | Action            |
| ---------- | ----------------- |
| `Ctrl + B` | **Bold**          |
| `Ctrl + I` | _Italic_          |
| `Ctrl + U` | Underline         |
| `Ctrl + S` | ~~Strikethrough~~ |

All formatting uses Markdown syntax (underline uses `__text__`). Shortcuts work on selected text or toggle the format on/off while typing. You can also type the marks by hand: `` `code` ``, three backticks for a code block (add a language such as ` ```python ` for highlighting), `> ` for a quote, and `- ` or `1. ` for lists.

### Media & Display

- **Attach files** — paste from clipboard, drag onto the message box, or use the paperclip button; any file type is accepted
- **Images** are displayed inline; all other file types appear as a download link showing the original filename
- **File size limit** — configurable per-upload maximum (default 25 MB); the browser warns before attempting an oversized upload
- **Font size** — pinch (mobile) or `Ctrl + Scroll` (desktop), between 11 and 22 px; the size is saved to your account

---

## Security

- Passwords are salted and hashed with PBKDF2 via Werkzeug — no plaintext or bare SHA-256 storage
- Password complexity is enforced on both frontend and backend: 15+ characters with an uppercase letter, a lowercase letter, a digit and a special character, and none of your last 5 passwords
- Accounts lock for 15 minutes after 5 failed logins in a row, and every security event is recorded in an audit log
- All database queries use parameterized statements — no SQL injection surface
- Messages live in a single shared SQLite database; every read enforces channel access control (public channels, private-channel membership, and DM participation)
- SAST scanning via [Bandit](https://bandit.readthedocs.io/), [Semgrep](https://semgrep.dev/), [CodeQL](https://codeql.github.com/), and [SonarCloud](https://sonarcloud.io/) in CI
- Dependency vulnerabilities audited on every push with [pip-audit](https://github.com/pypa/pip-audit)
- Flask debug mode is disabled in production

---

## FAQ

**Are messages encrypted?**

Messages are not end-to-end encrypted. All data lives in SQLite files on the server filesystem. These files are not world-readable, but an administrator with filesystem access can read/audit them. Treat this as an internal LAN tool, not a secure messenger.

**What if a user forgets their password?**

An administrator can generate a one-time reset link from the command line:

```bash
minimost reset-password <username> --base-url https://<server-ip>:<port>
```

Run it as the account MiniMost runs as, with the same `MINIMOST_DATA_DIR`, so it finds the same accounts (for the RPM: `sudo MINIMOST_DATA_DIR=/var/lib/minimost minimost reset-password …`). It prints a URL valid for 60 minutes (configurable with `--expires`) and sends the user an in-app notification via a system DM. Share the URL with the user through another channel (email, phone, etc.). When they open it, they can set a new password. The link expires after use or when the timer runs out — whichever comes first. Run `minimost reset-password --help` for all options.

**Why does a Jira / Confluence / Jenkins link preview just say "Log in"?**

The server fetches previews without logging in. Give it a token for that site and it sends it with its requests there:

```bash
minimost tokens add jira.example.com:7990            # Bearer token (Jira, Confluence, Bitbucket DC)
minimost tokens add https://ci.example.com --basic   # user:token (Jenkins, Nexus)
```

The token is prompted for, and is only sent to URLs on that host (and port). Everyone who can see a message sees its preview, so use a read-only service account. See `minimost tokens --help` and the administration docs.

**Does it have feature X from Slack/Discord/Mattermost?**

Probably not. Those products have hundreds of engineers and years of development. MiniMost is intentionally minimal — the goal is something that runs anywhere with zero infrastructure overhead.

**Where do the notification and call sounds come from?**

Nowhere — they are synthesised from scratch by [`tools/gen_sounds.py`](tools/gen_sounds.py), which is committed alongside the audio it produces. Nothing was taken from a sample library, so every MP3 is original work with no third-party licence and no attribution requirement: MiniMost can be redistributed and used commercially without tracking terms for a handful of UI blips. To retune one, edit its recipe in that script and re-run it (needs `numpy` and `ffmpeg`; neither is a runtime dependency). See the [Sound Design](https://minimost.readthedocs.io/en/latest/frontend.html#sound-design) docs for the full set and how they are built.

---

## Project status

[![Downloads](https://static.pepy.tech/badge/minimost)](https://pepy.tech/project/minimost)
[![Built with Flask](https://img.shields.io/badge/built%20with-Flask-000000.svg?logo=flask)](https://flask.palletsprojects.com/)
[![Database: SQLite](https://img.shields.io/badge/database-SQLite%20only-003b57.svg?logo=sqlite&logoColor=white)](https://www.sqlite.org/)
[![PWA](https://img.shields.io/badge/PWA-installable-5a0fc8.svg)](https://developer.mozilla.org/en-US/docs/Web/Progressive_web_apps)
[![Code style: black](https://img.shields.io/badge/code%20style-black-000000.svg)](https://github.com/psf/black)
[![Code style: prettier](https://img.shields.io/badge/code%20style-prettier-ff69b4.svg)](https://github.com/prettier/prettier)
[![Ruff](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/astral-sh/ruff/main/assets/badge/v2.json)](https://github.com/astral-sh/ruff)
[![Ruff](https://github.com/SamuelDonovan/minimost/actions/workflows/ruff.yml/badge.svg)](https://github.com/SamuelDonovan/minimost/actions/workflows/ruff.yml)
[![ESLint](https://github.com/SamuelDonovan/minimost/actions/workflows/eslint.yml/badge.svg)](https://github.com/SamuelDonovan/minimost/actions/workflows/eslint.yml)
[![Bandit](https://github.com/SamuelDonovan/minimost/actions/workflows/bandit.yml/badge.svg)](https://github.com/SamuelDonovan/minimost/actions/workflows/bandit.yml)
[![Semgrep](https://github.com/SamuelDonovan/minimost/actions/workflows/semgrep.yml/badge.svg)](https://github.com/SamuelDonovan/minimost/actions/workflows/semgrep.yml)
[![pip-audit](https://github.com/SamuelDonovan/minimost/actions/workflows/pip-audit.yml/badge.svg)](https://github.com/SamuelDonovan/minimost/actions/workflows/pip-audit.yml)
[![CodeQL](https://github.com/SamuelDonovan/minimost/actions/workflows/codeql.yml/badge.svg)](https://github.com/SamuelDonovan/minimost/actions/workflows/codeql.yml)
[![Quality Gate](https://sonarcloud.io/api/project_badges/measure?project=SamuelDonovan_minimost&metric=alert_status)](https://sonarcloud.io/summary/overall?id=SamuelDonovan_minimost)
[![Maintainability](https://sonarcloud.io/api/project_badges/measure?project=SamuelDonovan_minimost&metric=sqale_rating)](https://sonarcloud.io/summary/overall?id=SamuelDonovan_minimost)
[![Reliability](https://sonarcloud.io/api/project_badges/measure?project=SamuelDonovan_minimost&metric=reliability_rating)](https://sonarcloud.io/summary/overall?id=SamuelDonovan_minimost)
[![Security Rating](https://sonarcloud.io/api/project_badges/measure?project=SamuelDonovan_minimost&metric=security_rating)](https://sonarcloud.io/summary/overall?id=SamuelDonovan_minimost)
[![RPM](https://github.com/SamuelDonovan/minimost/actions/workflows/rpm.yml/badge.svg)](https://github.com/SamuelDonovan/minimost/actions/workflows/rpm.yml)
[![Copr build status](https://img.shields.io/badge/dynamic/json?label=Copr&logo=fedora&logoColor=white&color=blue&query=%24.builds.latest.state&url=https%3A%2F%2Fcopr.fedorainfracloud.org%2Fapi_3%2Fpackage%3Fownername%3Dsamuel-donovan-fas%26projectname%3DMinimost%26packagename%3DMinimost%26with_latest_build%3Dtrue)](https://copr.fedorainfracloud.org/coprs/samuel-donovan-fas/Minimost/package/Minimost/)
