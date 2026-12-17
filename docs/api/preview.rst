minimost.preview
================

.. automodule:: minimost.preview
   :members:
   :undoc-members: False
   :show-inheritance:

Preview Type Reference
----------------------

**Code preview** (returned for Bitbucket URLs):

.. code-block:: python

    {
        "type": "code",
        "filename": "chat.py",          # basename of the file
        "filepath": "src/chat.py",      # full path within the repo
        "language": "py",               # file extension (for highlighting)
        "first_line_num": 47,           # line number of the first snippet line
        "highlight_start": 50,          # first highlighted line (1-based), or None
        "highlight_end": 60,            # last highlighted line (1-based), or None
        "code": "def send(channel):\n...",  # snippet text
        "total_lines": 616,             # total lines in the full file
        "url": "https://bitbucket.org/...", # original URL
    }

**Pull-request preview** (returned for Bitbucket pull-request URLs):

.. code-block:: python

    {
        "type": "pr",
        "url": "https://bitbucket.org/ws/repo/pull-requests/42",
        "repo": "ws/repo",              # workspace/repo, or PROJECT/repo on Server
        "number": 42,
        "title": "Add pull-request previews",
        "state": "open",                # open, merged, declined or superseded
        "draft": False,
        "author": "Ada Lovelace",
        "source_branch": "feature/x",
        "dest_branch": "main",
        "description": "...",           # truncated to 400 chars
        "reviewers": 3,
        "approvals": 2,
        "changes_requested": 1,
        "comments": 5,
        "updated": "2026-12-01T10:00:00Z",  # ISO-8601, or ""
    }

**OpenGraph preview** (returned for generic web pages):

.. code-block:: python

    {
        "type": "og",
        "title": "Page Title",          # truncated to 200 chars
        "description": "...",           # truncated to 400 chars
        "image": "https://...",         # og:image URL
        "domain": "example.com",        # hostname only
        "url": "https://example.com/page",  # original URL
    }

**No preview available**:

.. code-block:: python

    {}

Supported Bitbucket URL Formats
--------------------------------

**Bitbucket Cloud:**

.. code-block:: text

    https://bitbucket.org/{workspace}/{repo}/src/{ref}/{path}
    https://bitbucket.org/{workspace}/{repo}/src/{ref}/{path}#lines-N
    https://bitbucket.org/{workspace}/{repo}/src/{ref}/{path}#lines-N:M

**Bitbucket Server / Data Center:**

.. code-block:: text

    https://{host}/projects/{PROJECT}/repos/{repo}/browse/{path}
    https://{host}/projects/{PROJECT}/repos/{repo}/browse/{path}#{line}
    https://{host}/projects/{PROJECT}/repos/{repo}/browse/{path}#{start}-{end}
    http://{host}/projects/{PROJECT}/repos/{repo}/browse/{path}   (plain HTTP also works)

**Pull requests** (Cloud and Server / Data Center, any tab of the PR):

.. code-block:: text

    https://bitbucket.org/{workspace}/{repo}/pull-requests/{id}[/diff|/commits|...]
    https://{host}/projects/{PROJECT}/repos/{repo}/pull-requests/{id}[/...]
    https://{host}/users/{user}/repos/{repo}/pull-requests/{id}[/...]

Sites that need a login get a token from :mod:`minimost.tokens`.
