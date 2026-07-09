"""Tests for the local web app (app.py) — runs a real server on an ephemeral port."""
import threading
import urllib.parse
import urllib.request
from pathlib import Path

import pytest

import app as webapp
import leadpack as lp

ROOT = Path(lp.__file__).resolve().parent
FIX = ROOT / "tests" / "fixtures"
JOHAN_DATE = "2026-07-07"


@pytest.fixture()
def server(tmp_path):
    app = webapp.LeadpackApp(config_dir=ROOT / "config",
                             leads_dir=tmp_path / "leads",
                             inbox_dir=tmp_path / "inbox")
    srv = webapp.make_server(app, port=0)
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    yield base, app
    srv.shutdown()


def post(base, path, **fields):
    data = urllib.parse.urlencode(fields).encode()
    with urllib.request.urlopen(base + path, data=data, timeout=10) as resp:
        return resp.geturl(), resp.read().decode("utf-8")


def get(base, path, expect=200):
    try:
        with urllib.request.urlopen(base + path, timeout=10) as resp:
            return resp.status, resp.read().decode("utf-8")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8")


def test_paste_generates_and_renders_pack(server):
    base, app = server
    text = (FIX / "johan.txt").read_text(encoding="utf-8")
    url, body = post(base, "/generate", email_text=text, date=JOHAN_DATE)
    assert url.endswith(f"/pack/{JOHAN_DATE}-johan.md")
    assert "wa.me/2348143514237" in body
    assert "Future-Hot" in body
    assert "<h2>" in body and "<table>" in body and "<pre" in body   # rendered, not raw
    assert (app.leads_dir / f"{JOHAN_DATE}-johan.md").exists()
    assert (app.leads_dir / "INDEX.md").exists()
    assert list(app.inbox_dir.glob("web-*.txt"))                     # provenance record kept


def test_duplicate_paste_is_skipped_not_duplicated(server):
    base, app = server
    text = (FIX / "johan.txt").read_text(encoding="utf-8")
    post(base, "/generate", email_text=text, date=JOHAN_DATE)
    url, body = post(base, "/generate", email_text=text, date=JOHAN_DATE)
    assert "already=1" in url
    assert len(list(app.leads_dir.glob("*johan*.md"))) == 1


def test_dashboard_lists_leads_and_status_updates_index(server):
    base, app = server
    text = (FIX / "johan.txt").read_text(encoding="utf-8")
    post(base, "/generate", email_text=text, date=JOHAN_DATE)
    _, body = post(base, "/status", pack=f"{JOHAN_DATE}-johan.md", status="Booked")
    assert "<option selected>Booked</option>" in body
    index = (app.leads_dir / "INDEX.md").read_text(encoding="utf-8")
    assert "| Booked |" in index


def test_empty_paste_shows_error_not_crash(server):
    base, _ = server
    url, body = post(base, "/generate", email_text="   ")
    assert "err=" in url
    assert "Paste the email text first." in body


def test_pack_path_is_locked_down(server):
    base, _ = server
    assert get(base, "/pack/../config/scoring.yaml")[0] == 404
    assert get(base, "/pack/%2e%2e%2fleadpack.py")[0] == 404
    assert get(base, "/pack/does-not-exist.md")[0] == 404
