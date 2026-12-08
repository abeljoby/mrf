"""Run a local demonstration of the complaint-to-delivery MRF workflow."""

import argparse
from contextlib import contextmanager
from datetime import date
from html import escape
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import re
from secrets import token_urlsafe
import sqlite3
from urllib.parse import parse_qs, urlencode, urlsplit

ROOT = Path(__file__).resolve().parent
ROLES = ("Supervisor", "Engineer", "Manager", "Stockist", "Purchase executive")

SCHEMA = """
CREATE TABLE IF NOT EXISTS items (
    id INTEGER PRIMARY KEY, code TEXT NOT NULL UNIQUE, name TEXT NOT NULL,
    unit TEXT NOT NULL, on_hand INTEGER NOT NULL CHECK (on_hand >= 0)
);
CREATE TABLE IF NOT EXISTS requests (
    id INTEGER PRIMARY KEY, complaint TEXT NOT NULL, site TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'Engineer review'
);
CREATE TABLE IF NOT EXISTS lines (
    id INTEGER PRIMARY KEY, mrf INTEGER NOT NULL REFERENCES requests(id),
    item INTEGER NOT NULL REFERENCES items(id), requested INTEGER NOT NULL CHECK (requested > 0),
    stock INTEGER NOT NULL DEFAULT 0, received INTEGER NOT NULL DEFAULT 0,
    UNIQUE (mrf, item), CHECK (stock >= 0 AND stock + received <= requested)
);
CREATE TABLE IF NOT EXISTS purchases (
    mrf INTEGER PRIMARY KEY REFERENCES requests(id), supplier TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS notes (
    id INTEGER PRIMARY KEY, mrf INTEGER NOT NULL REFERENCES requests(id),
    scheduled TEXT NOT NULL, recipient TEXT
);
CREATE TABLE IF NOT EXISTS note_lines (
    note INTEGER NOT NULL REFERENCES notes(id), line INTEGER NOT NULL REFERENCES lines(id),
    source TEXT NOT NULL, quantity INTEGER NOT NULL CHECK (quantity > 0),
    PRIMARY KEY (note, line, source)
);
CREATE TABLE IF NOT EXISTS history (
    id INTEGER PRIMARY KEY, mrf INTEGER NOT NULL REFERENCES requests(id),
    actor TEXT NOT NULL, event TEXT NOT NULL, at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS submissions (
    token TEXT PRIMARY KEY, mrf INTEGER NOT NULL REFERENCES requests(id)
);
"""

LINE_PROGRESS = """
SELECT l.*, i.code, i.name, i.unit,
       COALESCE(SUM(nl.quantity) FILTER (WHERE nl.source = 'stock'), 0) AS issued_stock,
       COALESCE(SUM(nl.quantity) FILTER (WHERE nl.source = 'purchase'), 0) AS issued_purchase,
       COALESCE(SUM(nl.quantity) FILTER (WHERE n.recipient IS NOT NULL), 0) AS delivered
FROM lines l JOIN items i ON i.id = l.item
LEFT JOIN note_lines nl ON nl.line = l.id
LEFT JOIN notes n ON n.id = nl.note
WHERE l.mrf = ? GROUP BY l.id ORDER BY l.id
"""


@contextmanager
def database(path, write=False):
    db = sqlite3.connect(path)
    db.row_factory = sqlite3.Row
    try:
        db.execute("PRAGMA foreign_keys = ON")
        if write:
            db.execute("BEGIN IMMEDIATE")
        with db:
            yield db
    finally:
        db.close()


def initialize(path):
    with database(path) as db:
        db.executescript(SCHEMA)
    with database(path, write=True) as db:
        if db.execute("SELECT 1 FROM items LIMIT 1").fetchone():
            return
        db.executemany("INSERT INTO items VALUES (?, ?, ?, ?, ?)", [
            (1, "HV-101", "Air filter", "pcs", 6),
            (2, "EL-204", "LED driver", "pcs", 12),
            (3, "PL-302", "Pressure valve", "pcs", 0),
        ])
        mrf = db.execute(
            "INSERT INTO requests (complaint, site) VALUES (?, ?)",
            ("CMP-1042", "Marina Tower"),
        ).lastrowid
        db.executemany("INSERT INTO lines (mrf, item, requested) VALUES (?, ?, ?)",
                       [(mrf, 1, 10), (mrf, 2, 2), (mrf, 3, 1)])
        record(db, mrf, "Supervisor", "Submitted material request")


def record(db, mrf, role, event):
    db.execute("INSERT INTO history (mrf, actor, event) VALUES (?, ?, ?)", (mrf, role, event))


def ref(prefix, number):
    return f"{prefix}-{number:04d}"


def require(condition, message):
    if not condition:
        raise ValueError(message)


def field(form, name):
    return form.get(name, [""])[0].strip()


def quantity(form, name):
    raw = field(form, name) or "0"
    require(re.fullmatch(r"[0-9]{1,6}", raw), "Enter whole quantities from 0 to 999999.")
    return int(raw)


def label(form, name, description):
    value = field(form, name)
    require(0 < len(value) <= 100, f"Enter {description} of up to 100 characters.")
    return value


def create_request(db, role, form):
    require(role == "Supervisor", "Switch to Supervisor to submit a request.")
    complaint = label(form, "complaint", "a complaint number")
    site = label(form, "site", "a site name")
    requested = [(item["id"], quantity(form, f"qty_{item['id']}"))
                 for item in db.execute("SELECT id FROM items")]
    require(any(qty for _, qty in requested), "Enter a quantity for at least one item.")
    mrf = db.execute("INSERT INTO requests (complaint, site) VALUES (?, ?)",
                     (complaint, site)).lastrowid
    db.executemany("INSERT INTO lines (mrf, item, requested) VALUES (?, ?, ?)",
                   [(mrf, item, qty) for item, qty in requested if qty])
    record(db, mrf, role, "Submitted material request")
    return mrf


def free_stock(db, item):
    return db.execute("""
        SELECT i.on_hand
             - COALESCE((SELECT SUM(stock + received) FROM lines WHERE item = i.id), 0)
             + COALESCE((SELECT SUM(nl.quantity) FROM note_lines nl
                         JOIN lines l ON l.id = nl.line WHERE l.item = i.id), 0)
        FROM items i WHERE i.id = ?
    """, (item,)).fetchone()[0]


def approve(db, mrf, role, status, lines):
    if role == "Engineer" and status == "Engineer review":
        db.execute("UPDATE requests SET status = 'Manager review' WHERE id = ?", (mrf,))
        record(db, mrf, role, "Approved material request")
        return
    require(role == "Manager" and status == "Manager review",
            "The request needs approval from the role currently assigned to review it.")
    for line in lines:
        reserved = min(line["requested"], free_stock(db, line["item"]))
        db.execute("UPDATE lines SET stock = ? WHERE id = ?", (reserved, line["id"]))
    db.execute("UPDATE requests SET status = 'Approved' WHERE id = ?", (mrf,))
    record(db, mrf, role, "Approved material request")
    record(db, mrf, "System", "Checked stock and reserved available quantities")
    if db.execute("SELECT 1 FROM lines WHERE mrf = ? AND requested > stock", (mrf,)).fetchone():
        record(db, mrf, "System", f"Created draft {ref('PR', mrf)} for the shortfall")


def create_po(db, mrf, role, form, lines):
    require(role == "Purchase executive", "Switch to Purchase executive to create a PO.")
    require(any(line["requested"] > line["stock"] for line in lines), "There is no stock shortfall.")
    require(not db.execute("SELECT 1 FROM purchases WHERE mrf = ?", (mrf,)).fetchone(),
            "A purchase order already exists for this request.")
    supplier = label(form, "supplier", "a supplier name")
    db.execute("INSERT INTO purchases VALUES (?, ?)", (mrf, supplier))
    record(db, mrf, role, f"Recorded {ref('PO', mrf)} for {supplier}")


def receive(db, mrf, role, form, lines):
    require(role == "Stockist", "Switch to Stockist to record goods received.")
    require(db.execute("SELECT 1 FROM purchases WHERE mrf = ?", (mrf,)).fetchone(),
            "Record a PO before receiving goods.")
    receipts = []
    for line in lines:
        qty = quantity(form, f"receive_{line['id']}")
        remaining = line["requested"] - line["stock"] - line["received"]
        require(qty <= remaining, f"{line['name']} quantity exceeds the outstanding PO balance.")
        if qty:
            receipts.append(f"{qty} {line['unit']} {line['name']}")
            db.execute("UPDATE lines SET received = received + ? WHERE id = ?", (qty, line["id"]))
            db.execute("UPDATE items SET on_hand = on_hand + ? WHERE id = ?", (qty, line["item"]))
    require(receipts, "Enter a received quantity for at least one item.")
    record(db, mrf, role, f"Received against {ref('PO', mrf)} · " + ", ".join(receipts))


def issue(db, mrf, role, form, lines):
    require(role == "Stockist", "Switch to Stockist to release materials.")
    try:
        scheduled = date.fromisoformat(field(form, "scheduled")).isoformat()
    except ValueError:
        raise ValueError("Enter a valid delivery date.") from None
    batch = []
    for line in lines:
        for source, available in (("stock", line["stock"] - line["issued_stock"]),
                                  ("purchase", line["received"] - line["issued_purchase"])):
            qty = quantity(form, f"issue_{source}_{line['id']}")
            require(qty <= available, f"{line['name']} quantity exceeds the ready-to-release balance.")
            if qty:
                batch.append((line["id"], line["item"], source, qty))
    require(batch, "Enter a quantity to release for at least one item.")
    note = db.execute("INSERT INTO notes (mrf, scheduled) VALUES (?, ?)", (mrf, scheduled)).lastrowid
    for line, item, source, qty in batch:
        db.execute("INSERT INTO note_lines VALUES (?, ?, ?, ?)", (note, line, source, qty))
        db.execute("UPDATE items SET on_hand = on_hand - ? WHERE id = ?", (qty, item))
    record(db, mrf, role, f"Released materials and scheduled {ref('DN', note)} for {scheduled}")


def acknowledge(db, mrf, role, form):
    require(role == "Supervisor", "Switch to Supervisor to acknowledge site delivery.")
    recipient = label(form, "recipient", "a recipient name")
    note = quantity(form, "note")
    updated = db.execute("UPDATE notes SET recipient = ? WHERE id = ? AND mrf = ? AND recipient IS NULL",
                         (recipient, note, mrf))
    require(updated.rowcount == 1, "This delivery note is unavailable or already acknowledged.")
    record(db, mrf, role, f"{ref('DN', note)} acknowledged by {recipient}")
    if all(line["delivered"] == line["requested"] for line in db.execute(LINE_PROGRESS, (mrf,))):
        db.execute("UPDATE requests SET status = 'Closed' WHERE id = ?", (mrf,))
        record(db, mrf, "System", "Closed after all requested quantities were acknowledged")


def transition(db, mrf, role, form):
    request = db.execute("SELECT * FROM requests WHERE id = ?", (mrf,)).fetchone()
    require(request, "Material request not found.")
    lines = list(db.execute(LINE_PROGRESS, (mrf,)))
    status = request["status"]
    action = field(form, "action")
    if action == "approve":
        approve(db, mrf, role, status, lines)
        return
    require(status == "Approved", "This action requires an approved, open request.")
    if action == "create_po":
        create_po(db, mrf, role, form, lines)
    elif action == "receive":
        receive(db, mrf, role, form, lines)
    elif action == "issue":
        issue(db, mrf, role, form, lines)
    elif action == "acknowledge":
        acknowledge(db, mrf, role, form)
    else:
        raise ValueError("Unknown action.")


def h(value):
    return escape(str(value), quote=True)


def url(path, role, **params):
    return path + "?" + urlencode({"role": role, **params})


def role_link(path, role, text):
    return f'<a class="button" href="{h(url(path, role))}">{h(text)}</a>'


def table(headers, rows):
    header = "".join(f"<th scope='col'>{h(name)}</th>" for name in headers)
    body = "".join("<tr>" + "".join(f"<td>{cell}</td>" for cell in row) + "</tr>" for row in rows)
    return f'<div class="table-wrap"><table><thead><tr>{header}</tr></thead><tbody>{body}</tbody></table></div>'


def panel(title, content, extra=""):
    return f'<section class="panel"><div class="panel-title"><h2>{h(title)}</h2>{extra}</div>{content}</section>'


def form_for(path, role, action, fields, submit):
    return (f'<form method="post" action="{h(url(path, role))}" class="action-form">'
            f'<input type="hidden" name="token" value="{token_urlsafe(24)}">'
            f'<input type="hidden" name="action" value="{h(action)}">{fields}'
            f'<button type="submit">{h(submit)}</button></form>')


def input_field(name, title, attrs="required", kind="text"):
    return f'<label>{h(title)}<input type="{kind}" name="{h(name)}" {attrs}></label>'


def quantity_field(name, title, maximum, default):
    return input_field(name, title, f'min="0" max="{maximum}" value="{default}" inputmode="numeric"', "number")


def layout(title, path, role, content, error=""):
    options = "".join(f'<option{" selected" if choice == role else ""}>{h(choice)}</option>'
                      for choice in ROLES)
    notice = f'<div class="error" role="alert">{h(error)}</div>' if error else ""
    return f'''<!doctype html>
<html lang="en">
<head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{h(title)} | MRF workspace</title><link rel="stylesheet" href="/style.css"></head>
<body>
<header class="top"><div class="top-inner">
<a class="brand" href="{h(url("/requests", role))}"><span class="brand-mark" aria-hidden="true">M</span> MRF workspace</a>
<nav aria-label="Workspace"><a href="{h(url("/requests", role))}">Requests</a><a href="{h(url("/inventory", role))}">Inventory</a></nav>
<form class="roles" action="{h(path)}" method="get">
<label for="role">Demo role</label><select id="role" name="role">{options}</select><button>Switch</button>
</form>
</div></header>
<main>{notice}{content}</main>
</body></html>'''


def item_name(line):
    return f'<strong>{h(line["name"])}</strong><small>{h(line["code"])} · {h(line["unit"])}</small>'


def show_requests(db, role):
    rows = []
    for req in db.execute("SELECT * FROM requests ORDER BY id DESC"):
        link = h(url(f"/mrf/{req['id']}", role))
        rows.append((f'<a href="{link}">{ref("MRF", req["id"])}</a>',
                     h(req["complaint"]), h(req["site"]), h(req["status"])))
    button = role_link("/new", "Supervisor", "New request")
    return ('<div class="page-head"><h1>Material requests</h1>' + button + "</div>" +
            panel("Requests", table(("MRF no.", "Complaint no.", "Site", "Status"), rows)))


def show_inventory(db):
    rows = []
    for item in db.execute("SELECT * FROM items ORDER BY id"):
        available = free_stock(db, item["id"])
        rows.append((h(item["code"]), h(item["name"]), h(item["unit"]),
                     item["on_hand"], item["on_hand"] - available, available))
    return ('<div class="page-head"><h1>Stock register</h1></div>' +
            panel("Sample warehouse", table(("Code", "Item", "Unit", "On hand", "Reserved", "Available"), rows)))


def show_new(db, role):
    fields = input_field("complaint", "Complaint no.", 'required maxlength="100"') + input_field(
        "site", "Site", 'required maxlength="100"')
    for item in db.execute("SELECT * FROM items ORDER BY id"):
        fields += quantity_field(f"qty_{item['id']}", f"{item['name']} ({item['unit']})", 999999, 0)
    content = form_for("/new", role, "submit", fields, "Submit request")
    if role != "Supervisor":
        content = role_link("/new", "Supervisor", "Switch to Supervisor")
    return '<div class="page-head"><h1>New material request</h1></div>' + panel("Request details", content)


def issue_fields(lines, source):
    fields = ""
    for line in lines:
        allocated = line["stock"] if source == "stock" else line["received"]
        ready = allocated - line[f"issued_{source}"]
        if ready:
            fields += quantity_field(f"issue_{source}_{line['id']}",
                                     f"{line['name']} ({line['unit']})", ready, ready)
    return fields


def issue_action(path, role, lines, source):
    fields = issue_fields(lines, source)
    if not fields:
        return ""
    if role != "Stockist":
        return role_link(path, "Stockist", "Switch to Stockist to release")
    fields += input_field("scheduled", "Delivery date", f'required value="{date.today().isoformat()}"', "date")
    return form_for(path, role, "issue", fields, "Release & create delivery note")


def approvals_panel(path, role, status, lines):
    actor = "Engineer" if status == "Engineer review" else "Manager"
    action = (form_for(path, role, "approve", "", "Approve request") if role == actor
              else role_link(path, actor, f"Switch to {actor} to approve"))
    hint = "The stock check runs after manager approval."
    rows = [(item_name(line), line["requested"]) for line in lines]
    return panel("Requested items", table(("Item", "Requested"), rows) +
                 f'<div class="panel-action"><p>{hint}</p>{action}</div>')


def stock_panel(path, role, lines):
    rows = [(item_name(line), line["stock"], line["stock"] - line["issued_stock"], line["issued_stock"])
            for line in lines if line["stock"]]
    content = (table(("Item", "Allocated", "Ready to release", "Released"), rows)
               if rows else '<p class="empty">No quantities were allocated from stock.</p>')
    action = issue_action(path, role, lines, "stock")
    return panel("Available from stock", content + (f'<div class="panel-action">{action}</div>' if action else ""))


def purchase_panel(db, mrf, path, role, lines):
    shortages = [line for line in lines if line["requested"] > line["stock"]]
    if not shortages:
        return panel("Unavailable at stock check", '<p class="empty">No purchase is needed.</p>')
    rows = [(item_name(line), line["requested"] - line["stock"], line["received"],
             line["received"] - line["issued_purchase"], line["issued_purchase"]) for line in shortages]
    content = table(("Item", "Shortfall", "Received", "Ready to release", "Released"), rows)
    po = db.execute("SELECT * FROM purchases WHERE mrf = ?", (mrf,)).fetchone()
    document = f'<p class="documents"><strong>{ref("PR", mrf)}</strong> · Draft requisition</p>'
    if po:
        document = (f'<p class="documents"><strong>{ref("PR", mrf)}</strong> · Requisition '
                    f'<span>|</span> <strong>{ref("PO", mrf)}</strong> · {h(po["supplier"])}</p>')
    actions = []
    if not po:
        actions.append(form_for(path, role, "create_po",
                                input_field("supplier", "Supplier", 'required maxlength="100"'),
                                "Record purchase order") if role == "Purchase executive" else
                       role_link(path, "Purchase executive", "Switch to Purchase executive"))
    else:
        fields = ""
        for line in shortages:
            pending = line["requested"] - line["stock"] - line["received"]
            if pending:
                fields += quantity_field(f"receive_{line['id']}", f"{line['name']} received", pending, pending)
        if fields:
            actions.append(form_for(path, role, "receive", fields, "Record goods received") if role == "Stockist"
                           else role_link(path, "Stockist", "Switch to Stockist to receive"))
        release = issue_action(path, role, shortages, "purchase")
        if release:
            actions.append(release)
    return panel("Unavailable at stock check", document + content + "".join(
        f'<div class="panel-action">{action}</div>' for action in actions))


def show_deliveries(db, mrf, path, role):
    notes = list(db.execute("SELECT * FROM notes WHERE mrf = ? ORDER BY id", (mrf,)))
    if not notes:
        return panel("Delivery notes", '<p class="empty">Delivery notes appear when items are released.</p>')
    cards = []
    for note in notes:
        note_path = h(url(f"/note/{note['id']}", role))
        headline = f'<a href="{note_path}">{ref("DN", note["id"])}</a> · {h(note["scheduled"])}'
        if note["recipient"]:
            action = f'<span class="pill closed">Acknowledged by {h(note["recipient"])}</span>'
        elif role == "Supervisor":
            fields = (f'<input type="hidden" name="note" value="{note["id"]}">' +
                      input_field("recipient", "Site recipient", 'required maxlength="100"'))
            action = form_for(path, role, "acknowledge", fields, "Acknowledge delivery")
        else:
            action = role_link(path, "Supervisor", "Switch to Supervisor to acknowledge")
        cards.append(f'<div class="delivery"><strong>{headline}</strong>{action}</div>')
    return panel("Delivery notes", "".join(cards))


def show_mrf(db, req, role):
    mrf = req["id"]
    path = f"/mrf/{mrf}"
    status = req["status"]
    lines = list(db.execute(LINE_PROGRESS, (mrf,)))
    delivered = sum(line["delivered"] == line["requested"] for line in lines)
    steps = ("Engineer review", "Manager review", "Fulfilment", "Closed")
    index = ("Engineer review", "Manager review", "Approved", "Closed").index(status)
    progress = "".join(f'<li class="{"complete" if i < index else "current" if i == index else ""}"'
                       f'{" aria-current=step" if i == index else ""}>{h(step)}</li>'
                       for i, step in enumerate(steps))
    req_status = "In fulfilment" if status == "Approved" else status
    head = f'''<div class="page-head">
<div><p class="eyebrow">Material request</p><h1>{ref("MRF", mrf)}</h1></div>
<span class="pill {"closed" if status == "Closed" else ""}">{h(req_status)}</span></div>
<div class="summary">
<div><span>Complaint no.</span><strong>{h(req["complaint"])}</strong></div>
<div><span>Site</span><strong>{h(req["site"])}</strong></div>
<div><span>Delivery progress</span><strong>{delivered} of {len(lines)} items acknowledged</strong></div>
</div><ol class="progress" aria-label="Workflow">{progress}</ol>'''
    if index < 2:
        content = approvals_panel(path, role, status, lines)
    else:
        rows = [(item_name(line), line["requested"], line["delivered"],
                 line["requested"] - line["delivered"]) for line in lines]
        content = stock_panel(path, role, lines) + purchase_panel(db, mrf, path, role, lines)
        content += panel("Delivery progress", table(("Item", "Requested", "Acknowledged", "Outstanding"), rows))
        content += show_deliveries(db, mrf, path, role)
    history = db.execute("SELECT * FROM history WHERE mrf = ? ORDER BY id DESC", (mrf,))
    events = "".join(f'<li><div><strong>{h(event["event"])}</strong>'
                     f'<small>{h(event["actor"])}</small></div><time>{h(event["at"])} UTC</time></li>'
                     for event in history)
    return head + content + panel("Activity", f'<ol class="activity">{events}</ol>')


def show_note(db, note, role):
    mrf = note["mrf"]
    rows = db.execute("""
        SELECT i.code, i.name, i.unit, nl.source, nl.quantity
        FROM note_lines nl JOIN lines l ON l.id = nl.line JOIN items i ON i.id = l.item
        WHERE nl.note = ? ORDER BY l.id, nl.source
    """, (note["id"],))
    print_button = '<button class="print-button" type="button" onclick="window.print()">Print note</button>'
    return f'''<div class="page-head"><div><p class="eyebrow">Delivery note</p>
<h1>{ref("DN", note["id"])}</h1></div>{print_button}</div>
<div class="summary">
<div><span>Request</span><a href="{h(url(f"/mrf/{mrf}", role))}">{ref("MRF", mrf)}</a></div>
<div><span>Complaint no.</span><strong>{h(note["complaint"])}</strong></div>
<div><span>Site</span><strong>{h(note["site"])}</strong></div>
<div><span>Scheduled delivery</span><strong>{h(note["scheduled"])}</strong></div>
</div>''' + panel("Materials", table(("Item", "Source", "Quantity"), [
        (item_name(row), "Existing stock" if row["source"] == "stock" else ref("PO", mrf), row["quantity"])
        for row in rows
    ])) + panel("Site acknowledgement", f'<p class="empty">{h(note["recipient"] or "Awaiting acknowledgement")}</p>')


class DemoHandler(BaseHTTPRequestHandler):
    def route(self):
        target = urlsplit(self.path)
        role = field(parse_qs(target.query), "role")
        return target.path, role if role in ROLES else "Supervisor"

    def respond(self, body, content_type, status=HTTPStatus.OK):
        payload = body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", content_type + "; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(payload)

    def redirect(self, location):
        self.send_response(HTTPStatus.SEE_OTHER)
        self.send_header("Location", location)
        self.end_headers()

    def render(self, path, role, error=""):
        with database(self.server.database_path) as db:
            db.execute("BEGIN")
            mrf_match = re.fullmatch(r"/mrf/([0-9]{1,12})", path)
            note_match = re.fullmatch(r"/note/([0-9]{1,12})", path)
            title = "Material requests"
            content = None
            if path == "/requests":
                content = show_requests(db, role)
            elif path == "/inventory":
                title, content = "Inventory", show_inventory(db)
            elif path == "/new":
                title, content = "New request", show_new(db, role)
            elif mrf_match:
                req = db.execute("SELECT * FROM requests WHERE id = ?", mrf_match.groups()).fetchone()
                if req:
                    title, content = ref("MRF", req["id"]), show_mrf(db, req, role)
            elif note_match:
                note = db.execute("""
                    SELECT n.*, r.complaint, r.site FROM notes n
                    JOIN requests r ON n.mrf = r.id WHERE n.id = ?
                """, note_match.groups()).fetchone()
                if note:
                    title, content = ref("DN", note["id"]), show_note(db, note, role)
        if content is None:
            self.respond(layout("Page unavailable", "/requests", role, "<h1>Page unavailable</h1>"),
                         "text/html", HTTPStatus.NOT_FOUND)
        else:
            self.respond(layout(title, path, role, content, error), "text/html",
                         HTTPStatus.BAD_REQUEST if error else HTTPStatus.OK)

    def do_GET(self):
        path, role = self.route()
        if path == "/":
            self.redirect(url("/mrf/1", "Engineer"))
        elif path == "/style.css":
            self.respond((ROOT / "static" / "style.css").read_text(encoding="utf-8"), "text/css")
        else:
            self.render(path, role)

    def do_POST(self):
        path, role = self.route()
        mrf_match = re.fullmatch(r"/mrf/([0-9]{1,12})", path)
        if path != "/new" and not mrf_match:
            self.send_error(HTTPStatus.NOT_FOUND)
            return
        try:
            size = int(self.headers.get("Content-Length", "0"))
            require(0 < size <= 32_768, "Invalid form size.")
            form = parse_qs(self.rfile.read(size).decode("utf-8"), max_num_fields=100)
            token = field(form, "token")
            require(re.fullmatch(r"[A-Za-z0-9_-]{32}", token), "Reload the page and try again.")
            with database(self.server.database_path, write=True) as db:
                previous = db.execute("SELECT mrf FROM submissions WHERE token = ?", (token,)).fetchone()
                if previous:
                    mrf = previous["mrf"]
                elif path == "/new":
                    mrf = create_request(db, role, form)
                else:
                    mrf = int(mrf_match[1])
                    transition(db, mrf, role, form)
                if not previous:
                    db.execute("INSERT INTO submissions VALUES (?, ?)", (token, mrf))
        except ValueError as error:
            self.render(path, role, str(error))
            return
        self.redirect(url(f"/mrf/{mrf}", role))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--db", type=Path, default=ROOT / "data" / "mrf-demo.sqlite3")
    options = parser.parse_args()
    options.db.parent.mkdir(parents=True, exist_ok=True)
    initialize(options.db)
    with ThreadingHTTPServer(("127.0.0.1", options.port), DemoHandler) as server:
        server.database_path = options.db
        print(f"MRF demo running at http://127.0.0.1:{server.server_port}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
