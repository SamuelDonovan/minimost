"""Tests for the "What is MiniMost?" page and the silent tour on it."""

import re


def _tour(client):
    html = client.get("/about").get_data(as_text=True)
    return re.search(r"<video id=\"about-tour\".*?</video>", html, re.S).group(0)


def test_tour_is_served_from_this_server(client):
    # Installs without internet access must be able to show it.
    urls = re.findall(r"(?:src|poster)=\"([^\"]+)\"", _tour(client))
    # The still, the video and its description.
    assert len(urls) == 3
    for url in urls:
        assert url.startswith("/static/")
        assert client.get(url).status_code == 200


def test_tour_can_be_fetched_in_parts(client):
    # Safari plays a video only from a server that answers range requests.
    url = re.search(r"<source src=\"([^\"]+)\"", _tour(client)).group(1)
    r = client.get(url, headers={"Range": "bytes=0-1"})
    assert r.status_code == 206
    assert len(r.data) == 2


def test_tour_is_silent_and_can_be_paused(client):
    tag = _tour(client).split(">", 1)[0]
    assert " muted" in tag
    assert " controls" in tag
    # Starting it is left to the script, which respects reduced motion.
    assert "autoplay" not in tag
