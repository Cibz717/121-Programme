#!/usr/bin/env python3
"""Leadpack as a launchable local app.

Double-click "Start Leadpack.command" (Mac) or "Start Leadpack.bat" (Windows),
or run `python3 app.py` — a browser opens at http://127.0.0.1:8377 where you
paste an application email, get the pack rendered with copy buttons, and
manage lead statuses. Everything runs locally; nothing leaves the machine.

Same engine as the CLI (leadpack.py) — packs, INDEX.md and inbox/ records are
shared, so CLI and app can be mixed freely.
"""

import argparse
import html
import re
import threading
import urllib.parse
import webbrowser
from datetime import date, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import leadpack as lp

DEFAULT_PORT = 8377
STATUSES = ["New", "Contacted", "Booked", "Closed", "Lost", "Future-dated"]
PACK_NAME = re.compile(r"^[A-Za-z0-9._-]+\.md$")

# ---------------------------------------------------------------------------
# Minimal markdown -> HTML for the pack subset leadpack.py generates
# (headings, tables, fenced code, blockquotes, lists, hr, bold/links/code)
# ---------------------------------------------------------------------------

_LINK = re.compile(r"\[([^\]]+)\]\(([^)\s]+)\)")
_BOLD = re.compile(r"\*\*(.+?)\*\*")
_CODE = re.compile(r"`([^`]+)`")
_ITALIC = re.compile(r"(?<!\*)\*([^*\n]+)\*(?!\*)")
_PIPE_ESC = "\x00"


def _inline(s):
    s = html.escape(s, quote=False)
    s = _LINK.sub(lambda m: '<a href="{}" target="_blank" rel="noopener">{}</a>'.format(
        html.escape(m.group(2), quote=True), m.group(1)), s)
    s = _BOLD.sub(r"<strong>\1</strong>", s)
    s = _CODE.sub(r"<code>\1</code>", s)
    s = _ITALIC.sub(r"<em>\1</em>", s)
    return s


def _table(rows):
    split = []
    for r in rows:
        r = r.strip().strip("|").replace("\\|", _PIPE_ESC)
        split.append([c.strip().replace(_PIPE_ESC, "|") for c in r.split("|")])
    body = [r for r in split if not all(set(c) <= set("-: ") for c in r)]
    if not body:
        return ""
    head, rest = body[0], body[1:]
    out = ["<table><thead><tr>"]
    out += [f"<th>{_inline(c)}</th>" for c in head]
    out.append("</tr></thead><tbody>")
    for r in rest:
        out.append("<tr>" + "".join(f"<td>{_inline(c)}</td>" for c in r) + "</tr>")
    out.append("</tbody></table>")
    return "".join(out)


def md_to_html(md):
    out, lines, i, n = [], md.splitlines(), 0, len(md.splitlines())
    while i < n:
        s = lines[i].strip()
        if s.startswith("```"):
            j, buf = i + 1, []
            while j < n and not lines[j].strip().startswith("```"):
                buf.append(lines[j])
                j += 1
            out.append("<pre class='copy'><code>" + html.escape("\n".join(buf)) + "</code></pre>")
            i = j + 1
            continue
        if not s:
            i += 1
            continue
        if s.startswith("|"):
            j, tbl = i, []
            while j < n and lines[j].strip().startswith("|"):
                tbl.append(lines[j])
                j += 1
            out.append(_table(tbl))
            i = j
            continue
        if s.startswith("## "):
            out.append(f"<h2>{_inline(s[3:])}</h2>")
        elif s.startswith("# "):
            out.append(f"<h1>{_inline(s[2:])}</h1>")
        elif s.startswith(">"):
            j, buf = i, []
            while j < n and lines[j].strip().startswith(">"):
                buf.append(lines[j].strip().lstrip(">").strip())
                j += 1
            out.append("<blockquote>" + "<br>".join(_inline(x) for x in buf) + "</blockquote>")
            i = j
            continue
        elif re.fullmatch(r"-{3,}", s):
            out.append("<hr>")
        elif s.startswith("- "):
            j, buf = i, []
            while j < n and lines[j].strip().startswith("- "):
                buf.append(lines[j].strip()[2:])
                j += 1
            out.append("<ul>" + "".join(f"<li>{_inline(x)}</li>" for x in buf) + "</ul>")
            i = j
            continue
        else:
            cls = " class='next'" if s.startswith("⚡") else ""
            out.append(f"<p{cls}>{_inline(s)}</p>")
        i += 1
    return "\n".join(out)


# ---------------------------------------------------------------------------
# Page shell
# ---------------------------------------------------------------------------

CSS = """
:root{--bg:#f6f7f9;--card:#fff;--ink:#1c2330;--mut:#68718033;--sub:#5b6472;--acc:#0f62fe}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);
font:15px/1.55 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif}
header{position:sticky;top:0;background:var(--card);border-bottom:1px solid var(--mut);
padding:10px 20px;display:flex;gap:14px;align-items:center;z-index:5}
.brand{font-weight:700;font-size:17px;text-decoration:none;color:var(--ink)}
main{max-width:980px;margin:22px auto;padding:0 16px}
.card{background:var(--card);border:1px solid var(--mut);border-radius:12px;padding:18px 20px;margin-bottom:18px}
h1{font-size:24px;margin:.4em 0}h2{font-size:18px;margin:1.2em 0 .5em}
textarea{width:100%;border:1px solid var(--mut);border-radius:8px;padding:10px;font:13px/1.5 ui-monospace,Menlo,monospace;resize:vertical}
button{background:var(--acc);color:#fff;border:0;border-radius:8px;padding:8px 16px;font-weight:600;cursor:pointer}
button.ghost{background:transparent;color:var(--acc);border:1px solid var(--acc)}
.row{display:flex;gap:12px;align-items:center;margin-top:10px;flex-wrap:wrap}
table{border-collapse:collapse;width:100%;margin:.6em 0;font-size:14px}
th,td{border:1px solid var(--mut);padding:6px 10px;text-align:left;vertical-align:top}
th{background:#eef0f4}
blockquote{border-left:4px solid var(--acc);margin:.6em 0;padding:.4em 12px;background:#eef3ff;border-radius:0 8px 8px 0}
pre{position:relative;background:#101623;color:#e8edf7;border-radius:10px;padding:14px;overflow-x:auto;font-size:13px}
pre code{white-space:pre-wrap}
.copybtn{position:absolute;top:8px;right:8px;background:#ffffff22;color:#fff;padding:3px 10px;font-size:12px}
.next{background:#fff7e0;border:1px solid #f2d98c;border-radius:10px;padding:10px 14px;font-weight:600}
.chip{display:inline-block;border-radius:999px;padding:1px 10px;font-size:12.5px;font-weight:600;white-space:nowrap}
.chip.hot{background:#ffe3dc;color:#a02c10}.chip.warm{background:#fff0cc;color:#8a6100}
.chip.future{background:#dde9ff;color:#1b4dbb}.chip.low{background:#e8eaee;color:#5b6472}
.chip.dq{background:#2b2f36;color:#ffb4a8}
.msg{border-radius:10px;padding:10px 14px;margin-bottom:14px}
.msg.ok{background:#e2f5e8;color:#116329}.msg.err{background:#ffe3dc;color:#a02c10}
select{border:1px solid var(--mut);border-radius:8px;padding:4px 6px}
.sub{color:var(--sub);font-size:13px}
a{color:var(--acc)}hr{border:0;border-top:1px solid var(--mut);margin:1.2em 0}
@media(prefers-color-scheme:dark){:root{--bg:#12151b;--card:#1a1f28;--ink:#e8edf7;--sub:#9aa4b2}
th{background:#232936}blockquote{background:#1b2436}.next{background:#332c14;border-color:#5c4d1d}}
"""

JS = """
document.querySelectorAll('pre.copy').forEach(function(p){
  var b=document.createElement('button');b.textContent='Copy';b.className='copybtn';
  b.onclick=function(){navigator.clipboard.writeText(p.querySelector('code').innerText);
    b.textContent='Copied ✓';setTimeout(function(){b.textContent='Copy'},1500);};
  p.prepend(b);});
"""


def page(title, body):
    return ("<!doctype html><html><head><meta charset='utf-8'>"
            "<meta name='viewport' content='width=device-width, initial-scale=1'>"
            f"<title>{html.escape(title)}</title><style>{CSS}</style></head><body>"
            "<header><a class='brand' href='/'>🏋️ Leadpack</a>"
            "<span class='sub'>@cibzzzzzzz lead desk — local only</span></header>"
            f"<main>{body}</main><script>{JS}</script></body></html>").encode("utf-8")


def _chip(band):
    b = band or ""
    cls = ("dq" if "DISQUALIFIED" in b else "hot" if "Hot" in b else
           "warm" if "Warm" in b else "future" if b.startswith("Future") else "low")
    return f"<span class='chip {cls}'>{html.escape(b)}</span>"


# ---------------------------------------------------------------------------
# App
# ---------------------------------------------------------------------------

class LeadpackApp:
    def __init__(self, config_dir=None, leads_dir=None, inbox_dir=None):
        self.config_dir = Path(config_dir or lp.ROOT / "config")
        self.leads_dir = Path(leads_dir or lp.ROOT / "leads")
        self.inbox_dir = Path(inbox_dir or lp.ROOT / "inbox")
        self.lock = threading.Lock()

    # -- pipeline ----------------------------------------------------------
    def generate(self, text, submitted=None):
        """Returns (pack_filename, skipped, warnings). Thread-safe."""
        with self.lock:
            cfg = lp.load_config(self.config_dir)   # re-read: config edits apply live
            composer = lp.RuleComposer(cfg)
            self.leads_dir.mkdir(parents=True, exist_ok=True)
            state = lp.load_state(self.leads_dir)
            res = lp.process_text(text, cfg, state, self.leads_dir, composer,
                                  submitted_override=submitted, source="webapp")
            if not res["skipped"]:
                self._save_inbox_record(text)
                lp.save_state(self.leads_dir, state)
                lp.write_index(self.leads_dir, state)
            warnings = res["lead"].warnings if not res["skipped"] else []
            return res["pack"], res["skipped"], warnings

    def process_inbox(self):
        with self.lock:
            cfg = lp.load_config(self.config_dir)
            composer = lp.RuleComposer(cfg)
            self.leads_dir.mkdir(parents=True, exist_ok=True)
            state = lp.load_state(self.leads_dir)
            done = skipped = 0
            if self.inbox_dir.is_dir():
                for f in sorted(self.inbox_dir.iterdir()):
                    if not f.is_file() or f.name.startswith("."):
                        continue
                    try:
                        res = lp.process_text(f.read_text(encoding="utf-8", errors="replace"),
                                              cfg, state, self.leads_dir, composer, source=f.name)
                        skipped += res["skipped"]
                        done += not res["skipped"]
                    except Exception:
                        skipped += 1
            lp.save_state(self.leads_dir, state)
            lp.write_index(self.leads_dir, state)
            return done, skipped

    def set_status(self, pack, status):
        with self.lock:
            state = lp.load_state(self.leads_dir)
            lp.write_index(self.leads_dir, state, status_overrides={pack: status})

    def leads(self):
        state = lp.load_state(self.leads_dir)
        statuses = lp._existing_statuses(self.leads_dir / "INDEX.md")
        rows = [(f, m, statuses.get(f, "New")) for f, m in state["leads"].items()
                if (self.leads_dir / f).exists()]
        rows.sort(key=lambda x: (-x[1].get("score", 0), x[0]))
        return rows

    def _save_inbox_record(self, text):
        self.inbox_dir.mkdir(parents=True, exist_ok=True)
        base = datetime.now().strftime("web-%Y%m%d-%H%M%S")
        p, n = self.inbox_dir / f"{base}.txt", 2
        while p.exists():
            p, n = self.inbox_dir / f"{base}-{n}.txt", n + 1
        p.write_text(text, encoding="utf-8")

    # -- views -------------------------------------------------------------
    def dashboard(self, params):
        msgs = []
        if params.get("err"):
            msgs.append(f"<div class='msg err'>⚠️ {html.escape(params['err'][0])}</div>")
        if params.get("already"):
            msgs.append("<div class='msg ok'>That email was already processed — showing nothing new. "
                        "Use the CLI with --force to regenerate a pack.</div>")
        if params.get("processed"):
            msgs.append("<div class='msg ok'>Inbox processed: {} new pack(s), {} skipped.</div>".format(
                html.escape(params['processed'][0]), html.escape(params.get('skipped', ['0'])[0])))

        form = """<section class='card'><h2>➕ New lead</h2>
<form method='post' action='/generate'>
<textarea name='email_text' rows='9' placeholder='Paste the whole application email here — messy is fine.'></textarea>
<div class='row'><label class='sub'>Submission date (optional) <input type='date' name='date'></label>
<button type='submit'>⚡ Generate pack</button></div></form>
<form method='post' action='/process-inbox' class='row'>
<button class='ghost' type='submit'>📥 Process inbox/ folder</button></form></section>"""

        rows = self.leads()
        if rows:
            body_rows = []
            for f, meta, status in rows:
                opts = ([status] if status not in STATUSES else []) + STATUSES
                sel = "".join("<option{}>{}</option>".format(
                    " selected" if o == status else "", html.escape(o)) for o in opts)
                body_rows.append(
                    "<tr><td><form method='post' action='/status'>"
                    f"<input type='hidden' name='pack' value='{html.escape(f, quote=True)}'>"
                    f"<select name='status' onchange='this.form.submit()'>{sel}</select></form></td>"
                    f"<td>{meta.get('score', '—')}</td><td>{_chip(meta.get('band', ''))}</td>"
                    f"<td><a href='/pack/{urllib.parse.quote(f)}'>{html.escape(meta.get('name', f))}</a></td>"
                    f"<td>{html.escape(meta.get('submitted', ''))}</td>"
                    f"<td>{html.escape(meta.get('package', ''))}</td>"
                    f"<td>{html.escape(meta.get('resurrection') or '—')}</td></tr>")
            table = ("<section class='card'><h2>📇 Leads</h2><table><thead><tr>"
                     "<th>Status</th><th>Score</th><th>Band</th><th>Name</th><th>Submitted</th>"
                     "<th>Package</th><th>Resurrection</th></tr></thead><tbody>"
                     + "".join(body_rows) + "</tbody></table>"
                     "<p class='sub'>Status changes are saved straight into leads/INDEX.md.</p></section>")
        else:
            table = "<section class='card'><p class='sub'>No leads yet — paste your first application above.</p></section>"
        return page("Leadpack", "".join(msgs) + form + table)

    def pack_page(self, name):
        target = (self.leads_dir / name)
        if not PACK_NAME.match(name) or not target.is_file() \
                or target.resolve().parent != self.leads_dir.resolve():
            return None
        body = ("<p><a href='/'>← back to leads</a></p><article class='card'>"
                + md_to_html(target.read_text(encoding="utf-8")) + "</article>")
        return page(name, body)


class Handler(BaseHTTPRequestHandler):
    app: LeadpackApp = None

    def log_message(self, *a):  # keep the terminal quiet for the setter
        pass

    def _send(self, content, code=200, ctype="text/html; charset=utf-8"):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(content)))
        self.end_headers()
        self.wfile.write(content)

    def _redirect(self, location):
        self.send_response(303)
        self.send_header("Location", location)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _form(self):
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length).decode("utf-8", "replace")
        return urllib.parse.parse_qs(raw)

    def do_GET(self):
        url = urllib.parse.urlparse(self.path)
        if url.path == "/":
            self._send(self.app.dashboard(urllib.parse.parse_qs(url.query)))
        elif url.path.startswith("/pack/"):
            name = urllib.parse.unquote(url.path[len("/pack/"):])
            content = self.app.pack_page(name)
            if content is None:
                self._send(page("Not found", "<p>Pack not found. <a href='/'>Back</a></p>"), 404)
            else:
                self._send(content)
        else:
            self._send(page("Not found", "<p>Nothing here. <a href='/'>Back</a></p>"), 404)

    def do_POST(self):
        form = self._form()
        try:
            if self.path == "/generate":
                text = (form.get("email_text") or [""])[0]
                if not text.strip():
                    return self._redirect("/?err=" + urllib.parse.quote("Paste the email text first."))
                submitted = None
                if (form.get("date") or [""])[0]:
                    try:
                        submitted = date.fromisoformat(form["date"][0])
                    except ValueError:
                        return self._redirect("/?err=" + urllib.parse.quote("Date must be YYYY-MM-DD."))
                pack, skipped, _ = self.app.generate(text, submitted)
                if skipped:
                    return self._redirect("/?already=1")
                return self._redirect(f"/pack/{urllib.parse.quote(pack)}")
            if self.path == "/status":
                pack = (form.get("pack") or [""])[0]
                status = (form.get("status") or ["New"])[0][:40]
                if PACK_NAME.match(pack):
                    self.app.set_status(pack, status)
                return self._redirect("/")
            if self.path == "/process-inbox":
                done, skipped = self.app.process_inbox()
                return self._redirect(f"/?processed={done}&skipped={skipped}")
            self._send(page("Not found", "<p>Nothing here. <a href='/'>Back</a></p>"), 404)
        except Exception as e:  # surface, never crash the app
            self._redirect("/?err=" + urllib.parse.quote(f"{e.__class__.__name__}: {e}"))


def make_server(app, port=DEFAULT_PORT):
    Handler.app = app
    return ThreadingHTTPServer(("127.0.0.1", port), Handler)


def main(argv=None):
    ap = argparse.ArgumentParser(prog="app.py", description="Run the Leadpack local web app.")
    ap.add_argument("--port", type=int, default=DEFAULT_PORT)
    ap.add_argument("--no-browser", action="store_true", help="don't auto-open the browser")
    ap.add_argument("--config", default=None)
    ap.add_argument("--leads", default=None)
    ap.add_argument("--inbox", default=None)
    args = ap.parse_args(argv)

    app = LeadpackApp(config_dir=args.config, leads_dir=args.leads, inbox_dir=args.inbox)
    server = make_server(app, args.port)
    url = f"http://127.0.0.1:{server.server_address[1]}"
    print(f"🏋️ Leadpack is running at {url}")
    print("   Keep this window open while you work. Press Ctrl+C to quit.")
    if not args.no_browser:
        threading.Timer(0.6, webbrowser.open, [url]).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nBye 👋")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
