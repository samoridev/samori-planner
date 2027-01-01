"""Pages kept on the phone (static/sw.js, static/js/fast.js): the server's side of it.

What happens in the browser was checked by hand with two phones and a slow connection; the
steps are in the README.
"""

import re
from datetime import datetime

from app import clock


def worker(client) -> str:
    return client.get("/app/sw.js").text


def test_a_page_says_how_long_its_copy_may_live(auth):
    for mode in ("gregorian", "jalali"):
        clock.set_mode(mode)
        until = datetime.fromtimestamp(int(auth.get("/app/").headers["x-good-until"]) / 1000, clock.tz())
        assert (until.hour, until.minute) == (0, 0)
        assert (until.date() - clock.today()).days == 1


def test_redirects_and_files_say_nothing_about_copies(client):
    assert "x-good-until" not in client.get("/app/", follow_redirects=False).headers
    assert "x-good-until" not in client.get("/app/static/css/app.css").headers


def test_every_tab_is_kept_but_private_answers_are_not(auth):
    pattern = re.compile(re.search(r"const PAGE = /(.+)/;", worker(auth)).group(1).replace("\\/", "/"))
    tabs = re.findall(r'<a href="([^"]+)" class="tab', auth.get("/app/").text)
    assert len(tabs) == 5 and all(pattern.match(t) for t in tabs)
    for path in ("/app/settings", "/app/review", "/app/day/2027-01-01", "/app/practice/topic/variables"):
        assert pattern.match(path), path
    for path in ("/app/login", "/app/offline", "/app/health", "/app/settings/backup/download", "/app/push/seen"):
        assert not pattern.match(path), path


def test_the_worker_keeps_the_scripts_the_pages_ask_for(client):
    code = worker(client)
    page = client.get("/app/login").text
    for script in ("app.js", "fast.js"):
        assert f"/app/static/js/{script}?v=" in code and f"/app/static/js/{script}?v=" in page
