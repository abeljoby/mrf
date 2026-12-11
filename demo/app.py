"""Run a local demonstration of the complaint-to-delivery MRF workflow."""

import argparse
from contextlib import contextmanager
from datetime import date, datetime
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
# Stored status -> (display label, responsible role), in workflow order.
REQUEST_STAGES = {
    "Engineer review": ("Engineer review", "Engineer"),
    "Manager review": ("Manager review", "Manager"),
    "Approved": ("In fulfilment", "Stockist & purchase executive"),
    "Closed": ("Closed", "System"),
}
STATUSES = tuple(REQUEST_STAGES)
DEPARTMENTS = ("Electrical", "Plumbing", "AC/HVAC", "General Maintenance")
PRIORITIES = ("Low", "Medium", "High")

SCHEMA = """
CREATE TABLE IF NOT EXISTS items (
    id INTEGER PRIMARY KEY, code TEXT NOT NULL UNIQUE, name TEXT NOT NULL,
    unit TEXT NOT NULL, on_hand INTEGER NOT NULL CHECK (on_hand >= 0)
);
CREATE TABLE IF NOT EXISTS catalogue_estimates (
    item INTEGER PRIMARY KEY REFERENCES items(id), unit_cents INTEGER NOT NULL CHECK(unit_cents >= 0)
);
CREATE TABLE IF NOT EXISTS requests (
    id INTEGER PRIMARY KEY, complaint TEXT NOT NULL, site TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'Engineer review'
);
CREATE TABLE IF NOT EXISTS request_details (
    mrf INTEGER PRIMARY KEY REFERENCES requests(id),
    title TEXT NOT NULL, department TEXT NOT NULL, priority TEXT NOT NULL,
    required_on TEXT NOT NULL, remarks TEXT NOT NULL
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
SELECT l.*, i.code, i.name, i.unit, ce.unit_cents,
       COALESCE(SUM(nl.quantity) FILTER (WHERE nl.source = 'stock'), 0) AS issued_stock,
       COALESCE(SUM(nl.quantity) FILTER (WHERE nl.source = 'purchase'), 0) AS issued_purchase,
       COALESCE(SUM(nl.quantity) FILTER (WHERE n.recipient IS NOT NULL), 0) AS delivered
FROM lines l JOIN items i ON i.id = l.item
LEFT JOIN catalogue_estimates ce ON ce.item=i.id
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
        db.execute("INSERT INTO request_details VALUES (?, ?, ?, ?, ?, ?)", (mrf,
                   "Marina Tower maintenance supplies","AC/HVAC","High","",
                   "Deliver to the site supervisor. Air filters and lighting parts are needed for the scheduled maintenance visit."))
        db.executemany("INSERT INTO items VALUES (?, ?, ?, ?, ?)", [
            (4,"WR-12-RED","12AWG Copper Wire (Stranded)","meters",160),
            (5,"SW-20","Standard Switch Plate Covers","pcs",80),
            (6,"PVC-04","PVC Pipe","meters",120)])
        db.executemany("INSERT INTO catalogue_estimates VALUES (?, ?)",
                       [(1,1450),(2,855),(3,4200),(4,290),(5,375),(6,680)])
        for complaint,site,dept,item,qty,review_count in (
                ("CMP-1043","North Workshop","Electrical",4,50,0),
                ("CMP-1044","Plant Room B","Plumbing",6,40,2),
                ("CMP-1045","Assembly Hall","Electrical",5,15,1)):
            sample = create_request(db,"Supervisor",{"complaint":[complaint],"site":[site],
                                    "department":[dept],"priority":["Medium"],f"qty_{item}":[str(qty)]})
            for actor in ("Engineer","Manager")[:review_count]:
                transition(db,sample,actor,{"action":["approve"]})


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


def create_request(db, role, form, mrf=None):
    require(role == "Supervisor", "Switch to Supervisor to submit a request.")
    complaint = label(form, "complaint", "a complaint number")
    site = label(form, "site", "a site name")
    requested = [(item["id"], quantity(form, f"qty_{item['id']}"))
                 for item in db.execute("SELECT id FROM items")]
    require(any(qty for _, qty in requested), "Enter a quantity for at least one item.")
    title, department, priority, required_on, remarks = (
        field(form, key) for key in ("title", "department", "priority", "required_on", "remarks")
    )
    require(len(title) <= 100, "Keep the request title within 100 characters.")
    require(not department or department in DEPARTMENTS, "Choose a department from the list.")
    require(not priority or priority in PRIORITIES, "Choose a priority from the list.")
    require(len(remarks) <= 1000, "Keep remarks within 1000 characters.")
    if required_on:
        try:
            required_on = date.fromisoformat(required_on).isoformat()
        except ValueError:
            raise ValueError("Enter a valid required date.") from None
    if mrf is None:
        mrf = db.execute("INSERT INTO requests (complaint, site) VALUES (?, ?)",
                         (complaint, site)).lastrowid
        event = "Submitted material request"
    else:
        updated = db.execute("""UPDATE requests SET complaint=?, site=?
                                WHERE id=? AND status='Engineer review'""", (complaint, site, mrf))
        require(updated.rowcount == 1, "Only requests awaiting engineer review can be edited.")
        db.execute("DELETE FROM lines WHERE mrf=?", (mrf,))
        event = "Updated material request before review"
    db.execute("INSERT OR REPLACE INTO request_details VALUES (?, ?, ?, ?, ?, ?)",
               (mrf, title, department, priority, required_on, remarks))
    db.executemany("INSERT INTO lines (mrf, item, requested) VALUES (?, ?, ?)",
                   [(mrf, item, qty) for item, qty in requested if qty])
    record(db, mrf, role, event)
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


def panel(title, content, extra="", guide=""):
    symbol = {"Additional Notes":"note_alt","Approval Workflow":"workflow"}.get(title)
    anchor = f' data-guide="{h(guide)}"' if guide else ""
    return f'<section class="panel"{anchor}><div class="panel-title"><h2>{icon(symbol) if symbol else ""}{h(title)}</h2>{extra}</div>{content}</section>'


def post_form(path, role, action, content, classes="action-form"):
    return (f'<form method="post" action="{h(url(path, role))}" class="{classes}">'
            f'<input type="hidden" name="token" value="{token_urlsafe(24)}">'
            f'<input type="hidden" name="action" value="{h(action)}">{content}</form>')


def form_for(path, role, action, fields, submit):
    return post_form(path, role, action, f'{fields}<button type="submit">{h(submit)}</button>')


def input_field(name, title, attrs="required", kind="text"):
    return f'<label>{h(title)}<input type="{kind}" name="{h(name)}" {attrs}></label>'


def quantity_field(name, title, maximum, default):
    return input_field(
        name, title, f'min="0" max="{maximum}" value="{default}" inputmode="numeric"', "number"
    )


def icon(name):
    return f'<svg class="icon" aria-hidden="true"><use href="/icons.svg#{name}"></use></svg>'


def nav_link(path, role, name, symbol, current_path=""):
    current = ' aria-current="page"' if current_path == path else ""
    return f'<a href="{h(url(path, role))}"{current}>{icon(symbol)}{h(name)}</a>'


def search_form(role, placeholder, value="", extra=""):
    return f"""<form class="search" method="get" action="/requests">
<input type="hidden" name="role" value="{h(role)}">{extra}
<button aria-label="Search requests">{icon("search")}</button><input type="search" name="q"
aria-label="Search material requests" placeholder="{placeholder}" value="{h(value)}" maxlength="100"></form>"""


def layout(title, path, role, content, error=""):
    notice = f'<div class="error" role="alert">{h(error)}</div>' if error else ""
    detail = path.startswith("/mrf/")
    current = "/requests" if detail or path == "/new" else path
    links = "".join(
        nav_link(route, role, name, symbol, current)
        for route, name, symbol in (
            ("/dashboard", "Dashboard", "dashboard"),
            ("/requests", "Material Requests", "description"),
            ("/approvals", "Approvals", "approvals"),
            ("/inventory", "Inventory", "inventory"),
        )
    )
    roles = "".join(
        f'<a href="{h(url(path, choice))}">{icon("check") if choice == role else ""}{h(choice)}</a>'
        for choice in ROLES
    )
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Beam MRF Portal</title>
<link rel="stylesheet" href="/style.css"><script defer src="/shell.js"></script><script defer src="/walkthrough.js"></script></head><body class="{'detail-page' if detail else ''}">
<div class="app-viewport"><a class="skip-link" href="#main">Skip to content</a><aside class="sidebar">
<a class="brand" href="{h(url('/dashboard',role))}"><span class="brand-mark">{icon("robot")}</span>
<span><strong>Beam</strong><small>MRF Portal</small></span></a>
<a class="button new-request" href="{h(url('/new','Supervisor'))}">{icon("add")}New Request</a>
<nav aria-label="Workspace">{links}</nav><nav class="utilities" aria-label="Help and preferences">
{nav_link("/settings",role,"Settings","settings",current)}{nav_link("/support",role,"Support","help",current)}</nav></aside>
<div class="workspace"><header class="top">{search_form(role,"Search requests, materials...")}
<a class="icon-link" aria-label="Notifications" href="{h(url('/notifications',role))}">{icon("notifications")}</a>
<a class="icon-link" aria-label="Settings" href="{h(url('/settings',role))}">{icon("settings")}</a>
<details class="profile"><summary aria-label="Demo role: {h(role)}" title="Switch demo role">
<img src="/profile.png" alt="" width="32" height="32"></summary><div><small>Demo role</small>{roles}</div></details>
</header><main id="main" data-page="{h(path)}" data-role="{h(role)}">{notice}{content}</main></div></div></body></html>"""


def item_name(line):
    return f'<strong>{h(line["name"])}</strong><small>{h(line["code"])} · {h(line["unit"])}</small>'


def status_label(status):
    return REQUEST_STAGES[status][0]


def status_pill(status):
    return f'<span class="pill {status.lower().replace(" ", "-")}">{h(status_label(status))}</span>'


def pretty_date(value):
    return date.fromisoformat(value[:10]).strftime("%b %d, %Y") if value else "—"


def request_card_header(req, mrf_reference):
    status = req["status"]
    current = STATUSES.index(status)
    dots = "".join('<i class="filled"></i>' if index <= current else "<i></i>"
                   for index in range(len(STATUSES)))
    title = h(req["title"] or "Untitled request")
    closed = " closed" if status == "Closed" else ""
    return f"""<div class="card-head">
<div class="card-ids"><span>{h(req["complaint"])}</span> <span aria-hidden="true">—</span> <b>{mrf_reference}</b></div>
<h3 class="card-title" title="{title}">{title}</h3><div class="dots" aria-hidden="true">{dots}</div>
<small>{h(req["department"] or "Unassigned")}</small><span class="card-status{closed}">{h(status_label(status))}</span></div>"""


def request_records(db, requester=None):
    return list(db.execute("""
        SELECT r.*, d.title, d.department, MIN(h.at) submitted, h.actor requester
        FROM requests r LEFT JOIN request_details d ON d.mrf = r.id
        LEFT JOIN history h ON h.mrf = r.id AND h.event = 'Submitted material request'
        GROUP BY r.id HAVING :requester IS NULL OR h.actor = :requester
        ORDER BY r.id DESC
    """, {"requester": requester}))


def request_cards(db, requests, role, search="", department="", stage=""):
    materials = {}
    for row in db.execute("""SELECT l.mrf,l.requested,i.name,i.unit,i.code FROM lines l
                             JOIN items i ON i.id=l.item ORDER BY l.id"""):
        materials.setdefault(row["mrf"], []).append(row)
    cards = []
    for req in requests:
        mrf = req["id"]
        number = ref("MRF", mrf)
        items = materials[mrf]
        requester = req["requester"] or "Supervisor"
        dept = req["department"] or "Unassigned"
        searchable = [number, req["complaint"], req["site"], req["title"] or "", dept, requester]
        searchable.extend(f"{item['name']} {item['code']}" for item in items)
        if department and dept != department or stage in STATUSES and req["status"] != stage:
            continue
        if not any(search.casefold() in value.casefold() for value in searchable):
            continue
        preview = ", ".join(f"{i['requested']} {i['unit']} {i['name']}" for i in items[:2])
        if len(items) > 2:
            preview += f", +{len(items)-2} more"
        cards.append(
            f"""<a class="request-card" href="{h(url(f"/mrf/{mrf}", role))}">
{request_card_header(req, number)}
<div class="card-body"><p>{icon("person")}Requested by: <b>{h(requester)}</b><small class="card-date">{pretty_date(req["submitted"])}</small></p><div class="card-items">{h(preview)}</div></div></a>"""
        )
    return "".join(cards)


def show_requests(db, role, params):
    search = field(params, "q")[:100]
    department, stage = field(params, "department"), field(params, "stage")
    requests = request_records(db)
    cards = request_cards(db, requests, role, search, department, stage)
    filters = []
    for value in ("", "AC/HVAC", "Plumbing", "Electrical", "General Maintenance"):
        if value == "General Maintenance" and not any(r["department"] == value for r in requests):
            continue
        href = h(url("/requests", role, q=search, department=value, stage=stage))
        active = ' aria-current="true"' if value == department else ""
        filters.append(
            f'<a href="{href}"{active}>{h("AC" if value == "AC/HVAC" else value or "All Requests")}</a>'
        )
    hidden = f'<input type="hidden" name="department" value="{h(department)}"><input type="hidden" name="stage" value="{h(stage)}">'
    return f"""<section><div class="list-head">
<h1>Material Requests</h1>
{search_form(role,"Search MRF ID, Requester, or Item...",search,hidden)}</div>
<nav class="filters" aria-label="Department">{"".join(filters)}</nav><div class="request-grid">
{cards or '<p class="empty">No requests match these filters.</p>'}</div></section>"""


def weekly_activity(db):
    weekly = db.execute(
        """SELECT count(*), count(*) FILTER (WHERE r.status IN ('Engineer review','Manager review'))
        FROM requests r WHERE EXISTS (SELECT 1 FROM history h WHERE h.mrf=r.id AND
        h.event='Submitted material request' AND date(h.at)>=date('now','weekday 0','-6 days'))"""
    ).fetchone()
    return f"""<section class="panel weekly"><h2>This Week’s Activity</h2><dl class="metrics">
<div><dt>Submitted</dt><dd>{weekly[0]}</dd></div><div><dt>Pending</dt><dd>{weekly[1]}</dd></div></dl></section>"""


def show_inventory(db, role):
    rows = []
    for item in db.execute("SELECT * FROM items ORDER BY id"):
        available = free_stock(db, item["id"])
        rows.append(
            (
                h(item["code"]),
                h(item["name"]),
                h(item["unit"]),
                item["on_hand"],
                item["on_hand"] - available,
                available,
            )
        )
    return (
        page_heading("Inventory")
        + '<div class="page-links">'
        + "".join(
            nav_link(route, role, title, symbol)
            for route, title, symbol in (
                ("/release", "Stock Release", "inventory"),
                ("/purchasing", "Purchasing", "purchase"),
                ("/deliveries", "Deliveries", "delivery"),
            )
        )
        + "</div>"
        + panel(
            "Sample warehouse", table(("Code", "Item", "Unit", "On hand", "Reserved", "Available"), rows)
        )
    )


def select_options(choices, selected):
    return "".join(
        f'<option{" selected" if choice == selected else ""}>{h(choice)}</option>' for choice in choices
    )


def show_new(db, role, submitted, mrf=None):
    path = f"/mrf/{mrf}/edit" if mrf else "/new"
    back = h(url(f"/mrf/{mrf}" if mrf else "/requests", role))
    heading = "Edit Material Request" if mrf else "New Material Request"
    head = page_heading(heading)
    if role != "Supervisor":
        return head + role_link(path, "Supervisor", "Switch to Supervisor")

    def text_field(key, title, placeholder, required=""):
        return input_field(
            key,
            title,
            f'{required} maxlength="100" placeholder="{placeholder}" value="{h(field(submitted,key))}"',
        )

    priority = field(submitted, "priority") or "Medium"
    radios = "".join(
        f'<label><input type="radio" name="priority" value="{p}" {"checked" if p == priority else ""}>{p}</label>'
        for p in PRIORITIES
    )
    overview = f"""<section class="form-section"><h2>{icon("info")}Request Overview</h2><div class="form-grid">
{text_field("title","Request Title","e.g., Facility Maintenance Supplies")}
<label>Department<select name="department"><option value="">Select Department</option>
{select_options(DEPARTMENTS,field(submitted,"department"))}</select></label>
<fieldset><legend>Priority</legend><div class="radios">{radios}</div></fieldset>
{input_field("required_on","Date Required",f'value="{h(field(submitted,"required_on"))}"',"date")}
{text_field("complaint","Complaint No.","e.g., CMP-1042","required")}{text_field("site","Site","e.g., Marina Tower","required")}
</div></section>"""
    options, rows = [], []
    for item in db.execute("SELECT * FROM items ORDER BY name"):
        key = item["id"]
        qty = field(submitted, f"qty_{key}") or "0"
        options.append(
            f'<option value="{h(item["name"])} · {h(item["code"])}" data-id="{key}" '
            f'data-name="{h(item["name"])}" data-code="{h(item["code"])}" data-unit="{h(item["unit"])}"></option>'
        )
        rows.append(f"""<tr data-material="{key}"><td>{h(item["name"])}</td><td>
<input type="number" name="qty_{key}" aria-label="{h(item["name"])} quantity" min="0" max="999999" value="{h(qty)}"></td>
<td>{h(item["unit"])}</td><td class="remove-cell"><button type="button" class="text-button" data-remove
aria-label="Remove {h(item["name"])}">{icon("delete")}</button></td></tr>""")
    materials = f"""<section class="form-section materials"><h2>{icon("list")}Materials List</h2>
<div class="material-picker" hidden><label>Material Name/Description
<input id="material-picker" list="catalogue-items" placeholder="Search or type item..." autocomplete="off">
<datalist id="catalogue-items">{"".join(options)}</datalist></label>
<label>Quantity<input type="number" min="1" max="999999" value="1" id="pick-qty"></label>
<label>Unit<input id="pick-unit" readonly placeholder="—"></label>
<button type="button" class="outline" id="add-material" disabled>{icon("add")}Add Item</button></div>
<div class="table-wrap"><table><thead><tr><th>Description</th><th>Qty</th><th>Unit</th><th class="remove-cell">Action</th></tr></thead>
<tbody>{"".join(rows)}</tbody></table></div><p id="materials-empty" class="empty" hidden>Choose a material to add it to the request.</p></section>"""
    notes = f'''<section class="form-section"><h2>{icon("notes")}Additional Notes</h2><textarea aria-label="Remarks" name="remarks"
rows="4" maxlength="1000" placeholder="Add any special instructions or context for this request...">{h(field(submitted,"remarks"))}</textarea></section>'''
    if not mrf and field(submitted, "walkthrough") == "start":
        overview += '<input type="hidden" name="walkthrough" value="start">'
    actions = f'''<div class="form-footer"><a href="{back}">Cancel</a><button>{"Save Changes" if mrf else "Submit Request"} {icon("send")}</button></div>'''
    return '<div class="form-page">' + head + post_form(path, role, "edit" if mrf else "submit", overview + materials + notes + actions,
                            "panel request-form") + '</div><script src="/materials.js" defer></script>'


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


def approval_action(path, role, status):
    actor = "Engineer" if status == "Engineer review" else "Manager"
    action = (form_for(path, role, "approve", "", "Approve request") if role == actor
              else role_link(path, actor, f"Switch to {actor} to approve"))
    hint = "The stock check runs after manager approval."
    return f'<div class="panel-action"><p>{hint}</p>{action}</div>'


def stock_panel(path, role, lines):
    rows = [(item_name(line), line["stock"], line["stock"] - line["issued_stock"], line["issued_stock"])
            for line in lines if line["stock"]]
    content = (table(("Item", "Allocated", "Ready to release", "Released"), rows)
               if rows else '<p class="empty">No quantities were allocated from stock.</p>')
    action = issue_action(path, role, lines, "stock")
    return panel("Available from stock", content + (f'<div class="panel-action">{action}</div>' if action else ""), guide="stock")


def purchase_panel(db, mrf, path, role, lines, document_path=None):
    shortages = [line for line in lines if line["requested"] > line["stock"]]
    if not shortages:
        return panel("Unavailable at stock check", '<p class="empty">No purchase is needed.</p>')
    rows = [(item_name(line), line["requested"] - line["stock"], line["received"],
             line["received"] - line["issued_purchase"], line["issued_purchase"]) for line in shortages]
    content = table(("Item", "Shortfall", "Received", "Ready to release", "Released"), rows)
    po = db.execute("SELECT * FROM purchases WHERE mrf = ?", (mrf,)).fetchone()
    requisition = record_link("PR", mrf, f"/pr/{mrf}", role)
    document = f'<p class="documents">{requisition} · Draft requisition</p>'
    if po:
        order = record_link("PO", mrf, f"/po/{mrf}", role)
        document = f'<p class="documents">{requisition} · Requisition | {order} · {h(po["supplier"])}</p>'
    actions = []
    if not po:
        actions.append(("order", form_for(path, role, "create_po",
                                input_field("supplier", "Supplier", 'required maxlength="100"'),
                                "Record purchase order") if role == "Purchase executive" else
                       role_link(document_path or path, "Purchase executive", "Switch to Purchase executive")))
    else:
        fields = ""
        for line in shortages:
            pending = line["requested"] - line["stock"] - line["received"]
            if pending:
                fields += quantity_field(f"receive_{line['id']}", f"{line['name']} received", pending, pending)
        if fields:
            actions.append(("receive", form_for(path, role, "receive", fields, "Record goods received") if role == "Stockist"
                           else role_link(document_path or path, "Stockist", "Switch to Stockist to receive")))
        release = issue_action(path, role, shortages, "purchase")
        if release:
            actions.append(("release", release))
    return panel("Unavailable at stock check", document + content + "".join(
        f'<div class="panel-action" data-guide="{step}">{action}</div>' for step, action in actions),
        guide="purchase")


def acknowledgement_action(note, path, role, switch_path):
    if note["recipient"]:
        return f'<span class="pill closed">Acknowledged by {h(note["recipient"])}</span>'
    if role == "Supervisor":
        fields = (f'<input type="hidden" name="note" value="{note["id"]}">' +
                  input_field("recipient", "Site recipient", 'required maxlength="100"'))
        return form_for(path, role, "acknowledge", fields, "Acknowledge delivery")
    return role_link(switch_path, "Supervisor", "Switch to Supervisor to acknowledge")


def show_deliveries(db, mrf, path, role, outstanding):
    notes = db.execute("""
        SELECT n.*, SUM(nl.quantity) quantity FROM notes n JOIN note_lines nl ON nl.note = n.id
        WHERE n.mrf = ? GROUP BY n.id ORDER BY n.id
    """, (mrf,)).fetchall()
    if not notes:
        return panel("Delivery notes", '<p class="empty">Delivery notes appear when items are released.</p>')
    cards = []
    for note in notes:
        note_path = h(url(f"/note/{note['id']}", role))
        headline = f'<a href="{note_path}">{ref("DN", note["id"])}</a> · {h(note["scheduled"])}'
        action = acknowledgement_action(note, path, role, path)
        cards.append(f'<div class="delivery" data-final="{int(note["quantity"] == outstanding)}" data-pending="{int(note["recipient"] is None)}"><strong>{headline}</strong>{action}</div>')
    return panel("Delivery notes", "".join(cards))


def show_mrf(db, req, role, stock_tab=False):
    mrf, status = req["id"], req["status"]
    path = f"/mrf/{mrf}"
    stock_path = path + "/stock"
    lines = list(db.execute(LINE_PROGRESS, (mrf,)))
    history = list(db.execute("SELECT * FROM history WHERE mrf=? ORDER BY id DESC", (mrf,)))
    details = db.execute("SELECT * FROM request_details WHERE mrf=?", (mrf,)).fetchone()

    def detail(key):
        return details[key] if details else ""

    index = STATUSES.index(status)
    edit = (
        f'<a class="button outline" href="{h(url(path+"/edit","Supervisor"))}">{icon("edit")}Edit Request</a>'
        if index == 0
        else ""
    )
    head = f"""<div class="page-head"><div><a class="back" href="{h(url("/requests",role))}">{icon("back")}Back to Requests</a>
<div class="detail-title"><h1>{ref("MRF",mrf)}</h1>{status_pill(status)}</div>
</div>
<div class="detail-actions">{edit}<button class="secondary print-button" onclick="window.print()">{icon("print")}Print</button></div></div>"""
    fields = [
        ("Department", detail("department") or "Unassigned"),
        ("Requested On", pretty_date(history[-1]["at"]) if history else "—"),
        ("Priority", detail("priority") or "Unspecified"),
        ("Requester", history[-1]["actor"] if history else "Supervisor"),
        ("Complaint No.", req["complaint"]),
        ("Site", req["site"]),
    ]
    if detail("title"):
        fields.append(("Request Title", detail("title")))
    if detail("required_on"):
        fields.append(("Date Required", pretty_date(detail("required_on"))))
    summary_cells = []
    for name, value in fields:
        prefix = ""
        if name == "Department":
            prefix = icon("electrical" if value == "Electrical" else "factory")
        elif name == "Priority" and value == "High":
            prefix = icon("priority")
        elif name == "Requester":
            prefix = f'<span class="initial">{h(value[:1])}</span>'
        summary_cells.append(f"<div><span>{h(name)}</span><strong>{prefix}{h(value)}</strong></div>")
    summary = '<div class="summary">' + "".join(summary_cells) + "</div>"
    estimates = []
    rows = []
    for l in lines:
        cents = l["unit_cents"] * l["requested"] if l["unit_cents"] is not None else None
        estimates.append(cents)
        rows.append((h(l["name"]), h(l["code"]), l["requested"], h(l["unit"]), money(cents)))
    total = sum(estimates) if None not in estimates else None
    content = panel(
        "Requested Materials",
        table(("Item / Description", "SKU / Code", "Qty", "Unit", "Est. Cost"), rows)
        + f'<div class="total">Total Estimated Cost: <b>{money(total)}</b></div>',
        f'<span class="count">{len(lines)} Items</span>', guide="materials",
    )
    content += panel(
        "Additional Notes", f'<p class="remarks">{h(detail("remarks") or "No additional notes.")}</p>'
    )
    if index >= 2:
        stock = stock_panel(stock_path, role, lines) + purchase_panel(db, mrf, stock_path, role, lines)
        rows = [
            (item_name(l), l["requested"], l["delivered"], l["requested"] - l["delivered"]) for l in lines
        ]
        stock += panel(
            "Delivery Progress", table(("Item", "Requested", "Acknowledged", "Outstanding"), rows)
        )
        outstanding = sum(line["requested"] - line["delivered"] for line in lines)
        stock += show_deliveries(db, mrf, stock_path, role, outstanding)
    else:
        stock = panel("Stock & delivery", '<p class="empty">Stock availability is checked after manager approval.</p>')
    tabs = "".join(
        f'<a href="{h(url(target, role))}"{current}>{h(label)}</a>'
        for target, label, current in (
            (path, "Request details", '' if stock_tab else ' aria-current="page"'),
            (stock_path, "Stock & delivery", ' aria-current="page"' if stock_tab else ''),
        )
    )
    request_hidden = " hidden" if stock_tab else ""
    stock_hidden = "" if stock_tab else " hidden"
    steps = [("Submitted", "Supervisor"), *REQUEST_STAGES.values()]
    timeline = []
    for i, (step, actor) in enumerate(steps):
        state = (
            "complete" if i <= index or status == "Closed" else "current" if i == index + 1 else "waiting"
        )
        marker = icon("check") if state == "complete" else icon("hourglass") if state == "current" else ""
        hint = {
            "complete": "Complete",
            "current": "Current stage",
            "waiting": "Upcoming",
        }[state]
        timestamp = ""
        if i < 3 and state == "complete":
            event = next(
                (
                    e
                    for e in history
                    if e["actor"] == actor
                    and e["event"] in ("Submitted material request", "Approved material request")
                ),
                None,
            )
            if event:
                timestamp = (
                    "<small>"
                    + datetime.fromisoformat(event["at"]).strftime("%b %d, %H:%M UTC")
                    + "</small>"
                )
        timeline.append(
            f'<li class="{state}"><span class="step-marker">{marker}</span><div>{timestamp}<strong>{step}</strong><small>{actor}</small><span class="step-state">{hint}</span></div></li>'
        )
    action = approval_action(stock_path if stock_tab else path, role, status) if index < 2 else ""
    workflow = panel("Approval Workflow", f'<ol class="timeline">{"".join(timeline)}</ol>{action}')
    events = "".join(
        f'<li><strong>{h(e["event"])}</strong><small>{h(e["actor"])} · {h(e["at"])} UTC</small></li>'
        for e in history
    )
    sample_quantities = {line["code"]: line["requested"] for line in lines} == {"HV-101": 10, "EL-204": 2, "PL-302": 1}
    sample_split = sample_quantities and {line["code"]: line["stock"] for line in lines} == {"HV-101": 6, "EL-204": 2, "PL-302": 0}
    return (
        head + f'<div class="detail-grid" data-stage="{h(status)}" data-sample-quantities="{int(sample_quantities)}" data-sample-split="{int(sample_split)}"><div class="detail-content"><nav class="mrf-tabs" aria-label="Request sections">{tabs}</nav>'
        f'<section class="mrf-section" aria-label="Request details"{request_hidden}>{summary}{content}</section>'
        f'<section class="mrf-section" aria-label="Stock and delivery"{stock_hidden}>{stock}</section></div>'
        f'<aside class="detail-aside">{workflow}{panel("Activity",f"<ol class=activity>{events}</ol>")}</aside></div>'
    )


def money(cents):
    return "—" if cents is None else f"${cents//100:,}.{cents%100:02d}"


def show_note(db, note, role):
    mrf = note["mrf"]
    rows = db.execute(
        """
        SELECT i.code, i.name, i.unit, nl.source, nl.quantity
        FROM note_lines nl JOIN lines l ON l.id = nl.line JOIN items i ON i.id = l.item
        WHERE nl.note = ? ORDER BY l.id, nl.source
    """,
        (note["id"],),
    )
    note_path = "/note/" + str(note["id"])
    remaining = sum(line["requested"] - line["delivered"] for line in db.execute(LINE_PROGRESS, (mrf,)))
    note_quantity = db.execute("SELECT SUM(quantity) FROM note_lines WHERE note=?", (note["id"],)).fetchone()[0]
    print_button = '<button class="print-button" type="button" onclick="window.print()">Print note</button>'
    return (
        f"""<div class="page-head" data-note-mrf="{mrf}" data-final="{int(remaining == note_quantity)}" data-pending="{int(note["recipient"] is None)}"><div><p class="eyebrow">Delivery note</p>
<h1>{ref("DN", note["id"])}</h1></div>{print_button}</div>
<div class="summary">
<div><span>Request</span><a href="{h(url(f"/mrf/{mrf}/stock", role))}">{ref("MRF", mrf)}</a></div>
<div><span>Complaint no.</span><strong>{h(note["complaint"])}</strong></div>
<div><span>Site</span><strong>{h(note["site"])}</strong></div>
<div><span>Scheduled delivery</span><strong>{h(note["scheduled"])}</strong></div>
</div>"""
        + panel(
            "Materials",
            table(
                ("Item", "Source", "Quantity"),
                [
                    (
                        item_name(row),
                        "Existing stock" if row["source"] == "stock" else ref("PO", mrf),
                        row["quantity"],
                    )
                    for row in rows
                ],
            ),
        )
        + panel(
            "Site acknowledgement",
            f'<div class="delivery">{acknowledgement_action(note, f"/mrf/{mrf}", role, note_path)}</div>',
        )
    )


ROLE_TASKS = {
    "Supervisor": "Submit material requests and acknowledge site deliveries.",
    "Engineer": "Review submitted material requests before manager approval.",
    "Manager": "Approve reviewed requests to reserve stock and identify shortages.",
    "Stockist": "Record goods receipts, release materials and schedule deliveries.",
    "Purchase executive": "Review draft requisitions and record supplier purchase orders.",
}


def record_link(prefix, number, path, role):
    return f'<a href="{h(url(path, role))}">{ref(prefix,number)}</a>'


def queue_page(db, path, role):
    pages = {
        "/approvals": "Approvals",
        "/purchasing": "Purchasing",
        "/release": "Stock Release",
        "/deliveries": "Deliveries",
    }
    title = pages[path]
    rows = []
    if path == "/deliveries":
        headers = ("Delivery note", "Request", "Site", "Scheduled", "Acknowledgement")
        for n in db.execute(
            "SELECT n.*, r.site FROM notes n JOIN requests r ON n.mrf=r.id ORDER BY n.id DESC"
        ):
            rows.append(
                (
                    record_link("DN", n["id"], f'/note/{n["id"]}', role),
                    record_link("MRF", n["mrf"], f'/mrf/{n["mrf"]}/stock', role),
                    h(n["site"]),
                    pretty_date(n["scheduled"]),
                    h(n["recipient"] or "Awaiting acknowledgement"),
                )
            )
    else:
        headers = {
            "/approvals": ("Request", "Site", "Review stage"),
            "/purchasing": ("Requisition", "Site", "Purchase order", "Outstanding receipt"),
            "/release": ("Request", "Site", "Material", "Ready to release"),
        }[path]
        for r in db.execute("SELECT * FROM requests ORDER BY id DESC"):
            key = r["id"]
            target = f"/mrf/{key}/stock" if path == "/release" else f"/mrf/{key}"
            link = record_link("MRF", key, target, role)
            site = h(r["site"])
            if path == "/approvals" and r["status"] in STATUSES[:2]:
                rows.append((link, site, status_pill(r["status"])))
            elif path in ("/purchasing", "/release") and r["status"] in STATUSES[2:]:
                lines = list(db.execute(LINE_PROGRESS, (key,)))
                if path == "/release":
                    for l in lines:
                        ready = l["stock"] + l["received"] - l["issued_stock"] - l["issued_purchase"]
                        if ready:
                            rows.append((link, site, h(l["name"]), f'{ready} {h(l["unit"])}'))
                elif any(l["requested"] > l["stock"] for l in lines):
                    po = db.execute("SELECT 1 FROM purchases WHERE mrf=?", (key,)).fetchone()
                    pending = [
                        f'{l["requested"]-l["stock"]-l["received"]} {h(l["unit"])} {h(l["name"])}'
                        for l in lines
                        if l["requested"] > l["stock"] + l["received"]
                    ]
                    rows.append(
                        (
                            record_link("PR", key, f"/pr/{key}", role),
                            site,
                            record_link("PO", key, f"/po/{key}", role) if po else "Awaiting purchase order",
                            ", ".join(pending) or "Received",
                        )
                    )
    breadcrumb = ""
    if path in ("/release", "/purchasing", "/deliveries"):
        breadcrumb = (f'<nav aria-label="Breadcrumb"><a class="back" href="{h(url("/inventory", role))}">'
                      f'{icon("back")}Back to Inventory</a></nav>')
    return title, (
        breadcrumb + page_heading(title)
        + panel(title, table(headers, rows) if rows else '<p class="empty">No records at this stage.</p>')
    )


def page_heading(title):
    return f'<div class="page-head"><h1>{h(title)}</h1></div>'


def dashboard_tasks(db, role):
    if role in ("Engineer", "Manager"):
        for req in db.execute("""
            SELECT r.*, d.title, d.department FROM requests r LEFT JOIN request_details d ON d.mrf = r.id
            WHERE r.status = ? ORDER BY r.id
        """, (f"{role} review",)):
            yield req, "Review request", f'/mrf/{req["id"]}'
        return

    if role == "Supervisor":
        deliveries = db.execute("""
            SELECT r.*, d.title, d.department, n.id AS note FROM notes n JOIN requests r ON r.id = n.mrf
            LEFT JOIN request_details d ON d.mrf = r.id
            WHERE n.recipient IS NULL AND r.status = 'Approved' ORDER BY n.scheduled, n.id
        """)
        for req in deliveries:
            yield req, f'Acknowledge {ref("DN", req["note"])}', f'/note/{req["note"]}'
        return

    requests = db.execute("""
        SELECT r.*, d.title, d.department, p.mrf IS NOT NULL AS has_order
        FROM requests r LEFT JOIN purchases p ON p.mrf = r.id
        LEFT JOIN request_details d ON d.mrf = r.id
        WHERE r.status = 'Approved' ORDER BY r.id
    """)
    for req in requests:
        key = req["id"]
        lines = list(db.execute(LINE_PROGRESS, (key,)))
        outstanding = any(line["requested"] > line["stock"] + line["received"] for line in lines)
        if role == "Purchase executive" and outstanding and not req["has_order"]:
            yield req, f'Record purchase order for {ref("PR", key)}', f"/pr/{key}"
        if role == "Stockist":
            if req["has_order"] and outstanding:
                yield req, f'Record goods received for {ref("PO", key)}', f"/po/{key}"
            if any(line["stock"] + line["received"] > line["issued_stock"] + line["issued_purchase"]
                   for line in lines):
                yield req, "Release materials", f"/mrf/{key}/stock"


def dashboard_followups(db, role):
    cards = []
    for req, action, target in dashboard_tasks(db, role):
        key = req["id"]
        cards.append(f'''<article class="followup-card">
{request_card_header(req, record_link("MRF", key, f"/mrf/{key}", role))}
<p>{h(req["site"])}</p>
<a class="button outline" href="{h(url(target, role))}">{h(action)}</a></article>''')
    content = (f'<div class="followup-grid">{"".join(cards)}</div>' if cards else
               '<p class="empty">No action items for this role.</p>')
    return panel("My action items", content, f'<span class="count">{h(role)}</span>', guide="tasks")


def workspace_page(db, path, role):
    if path in ("/settings", "/users"):
        title = "Settings" if path == "/settings" else "User Management"
        rows = [
            (h(r), h(task), "Current role" if r == role else role_link("/dashboard", r, "Use role"))
            for r, task in ROLE_TASKS.items()
        ]
        guidance = ""
        if path == "/settings":
            switches = "".join(
                f'<label class="guidance-switch"><span>{label}</span>'
                f'<input type="checkbox" role="switch" data-preference="{key}" checked></label>'
                for key, label in (("walkthrough", "Guided walkthrough"), ("hints", "Page hints"))
            )
            guidance = panel("Demo guidance", switches)
        return title, page_heading(title) + guidance + panel(
            "Demo roles", table(("Role", "Responsibilities", "Session"), rows)
        )
    if path == "/support":
        return "Support", page_heading("Support") + panel(
            "Complaint to delivery",
            '<ol class="guide"><li>Submit a complaint number, site and material quantities as Supervisor.</li>'
            "<li>Approve as Engineer, then as Manager. Manager approval reserves available stock and creates a draft requisition for shortages.</li>"
            "<li>Release available stock as Stockist. Use Purchasing to record a supplier PO as Purchase executive and receive goods as Stockist.</li>"
            '<li>Release received items and acknowledge each delivery as Supervisor. The request closes when all quantities are acknowledged.</li></ol>'
            '<div class="panel-action"><button type="button" data-guide="restart">Restart walkthrough</button></div>',
        )
    if path in ("/audit", "/notifications"):
        title = "Audit Logs" if path == "/audit" else "Notifications"
        rows = [
            (
                h(e["at"]),
                record_link("MRF", e["mrf"], f'/mrf/{e["mrf"]}', role),
                h(e["actor"]),
                h(e["event"]),
            )
            for e in db.execute("SELECT * FROM history ORDER BY id DESC")
        ]
        return title, page_heading(title) + panel(
            "Workflow activity", table(("Time (UTC)", "Request", "Actor", "Event"), rows)
        )
    cards = "".join(
        f'<a class="panel route-card" href="{h(url(route,role))}">{icon(symbol)}<h2>{name}</h2></a>'
        for route, name, symbol in (
            ("/requests", "Material Requests", "description"),
            ("/approvals", "Approvals", "approvals"),
            ("/inventory", "Inventory", "inventory"),
            ("/purchasing", "Purchasing", "purchase"),
            ("/release", "Stock Release", "inventory"),
            ("/deliveries", "Deliveries", "delivery"),
        )
    )
    personal = ""
    if role == "Supervisor":
        cards_for_supervisor = request_cards(db, request_records(db, requester=role), role)
        personal = panel("My Material Requests", (
            f'<div class="request-grid personal-requests">{cards_for_supervisor}</div>'
            if cards_for_supervisor else '<p class="empty">You haven’t submitted any material requests yet.</p>'
        ), guide="mine")
    return (
        "Dashboard",
        f'<div class="dashboard-heading"><h1>Dashboard</h1>{weekly_activity(db)}</div>'
        + f'<div class="route-grid">{cards}</div>'
        + dashboard_followups(db, role) + personal,
    )


def purchase_document(db, key, kind, role):
    req = db.execute("SELECT * FROM requests WHERE id=?", (key,)).fetchone()
    order = db.execute("SELECT supplier FROM purchases WHERE mrf=?", (key,)).fetchone()
    lines = [l for l in db.execute(LINE_PROGRESS, (key,)) if l["requested"] > l["stock"]]
    if not req or req["status"] not in STATUSES[2:] or not lines or kind == "po" and not order:
        return "", None
    title = ref(kind.upper(), key)
    path = f"/mrf/{key}/stock"
    back = record_link("MRF", key, path, role)
    summary = f'<div class="summary"><div><span>Request</span>{back}</div><div><span>Site</span>{h(req["site"])}</div><div><span>Supplier</span>{h(order[0]) if order else "Awaiting purchase order"}</div></div>'
    return title, (
        f'<div class="page-head"><div><small>{"Purchase order" if kind=="po" else "Purchase requisition"}</small><h1>{title}</h1></div>'
        f'<button class="secondary print-button" onclick="window.print()">{icon("print")}Print</button></div>'
        + summary
        + purchase_panel(db, key, path, role, lines, document_path=f"/{kind}/{key}")
    )


class DemoHandler(BaseHTTPRequestHandler):
    def route(self):
        target = urlsplit(self.path)
        role = field(parse_qs(target.query), "role")
        return target.path, role if role in ROLES else "Supervisor"

    def respond(self, body, content_type, status=HTTPStatus.OK):
        payload = body if isinstance(body, bytes) else body.encode("utf-8")
        self.send_response(status)
        self.send_header(
            "Content-Type", content_type + ("; charset=utf-8" if content_type.startswith("text/") else "")
        )
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(payload)

    def redirect(self, location):
        self.send_response(HTTPStatus.SEE_OTHER)
        self.send_header("Location", location)
        self.end_headers()

    def render(self, path, role, error="", submitted=None):
        with database(self.server.database_path) as db:
            db.execute("BEGIN")
            mrf_match = re.fullmatch(r"/mrf/([0-9]{1,12})(/stock)?", path)
            note_match = re.fullmatch(r"/note/([0-9]{1,12})", path)
            title = "Material requests"
            content = None
            if path == "/requests":
                content = show_requests(db, role, parse_qs(urlsplit(self.path).query))
            elif path in ("/approvals", "/purchasing", "/release", "/deliveries"):
                title, content = queue_page(db, path, role)
            elif path in ("/dashboard", "/settings", "/users", "/support", "/audit", "/notifications"):
                title, content = workspace_page(db, path, role)
            elif match := re.fullmatch(r"/(pr|po)/([0-9]{1,12})", path):
                title, content = purchase_document(db, int(match[2]), match[1], role)
            elif match := re.fullmatch(r"/mrf/([0-9]{1,12})/edit", path):
                key = int(match[1])
                req = db.execute(
                    "SELECT r.*,d.title,d.department,d.priority,d.required_on,d.remarks FROM requests r LEFT JOIN request_details d ON r.id=d.mrf WHERE r.id=?",
                    (key,),
                ).fetchone()
                if req and req["status"] == "Engineer review":
                    values = {k: [str(req[k] or "")] for k in req.keys()}
                    values.update(
                        {
                            f"qty_{l['item']}": [str(l["requested"])]
                            for l in db.execute(LINE_PROGRESS, (key,))
                        }
                    )
                    title, content = "Edit Material Request", show_new(db, role, submitted or values, key)
                elif req:
                    content = page_heading("This request can no longer be edited") + role_link(f"/mrf/{key}", role, "View request")
            elif path == "/inventory":
                title, content = "Inventory", show_inventory(db, role)
            elif path == "/new":
                values = submitted or {}
                if submitted is None and field(parse_qs(urlsplit(self.path).query), "walkthrough") == "start":
                    values = {"walkthrough": ["start"], "complaint": ["CMP-1042"], "site": ["Marina Tower"],
                              "title": ["Marina Tower maintenance supplies"], "department": ["AC/HVAC"]}
                    quantities = {"HV-101": "10", "EL-204": "2", "PL-302": "1"}
                    for item in db.execute("SELECT id, code FROM items"):
                        if item["code"] in quantities:
                            values[f"qty_{item['id']}"] = [quantities[item["code"]]]
                title, content = "New request", show_new(db, role, values)
            elif mrf_match:
                req = db.execute("SELECT * FROM requests WHERE id = ?", (mrf_match[1],)).fetchone()
                if req:
                    title, content = ref("MRF", req["id"]), show_mrf(db, req, role, bool(mrf_match[2]))
            elif note_match:
                note = db.execute(
                    """
                    SELECT n.*, r.complaint, r.site FROM notes n
                    JOIN requests r ON n.mrf = r.id WHERE n.id = ?
                """,
                    note_match.groups(),
                ).fetchone()
                if note:
                    title, content = ref("DN", note["id"]), show_note(db, note, role)
        if content is None:
            self.respond(
                layout("Page unavailable", "/requests", role, "<h1>Page unavailable</h1>"),
                "text/html",
                HTTPStatus.NOT_FOUND,
            )
        else:
            self.respond(
                layout(title, path, role, content, error),
                "text/html",
                HTTPStatus.BAD_REQUEST if error else HTTPStatus.OK,
            )

    def do_GET(self):
        path, role = self.route()
        if path == "/":
            self.redirect(url("/dashboard", "Supervisor"))
        elif path in ("/icons.svg","/inter.woff2","/profile.png"):
            mime = {"/icons.svg":"image/svg+xml","/inter.woff2":"font/woff2","/profile.png":"image/png"}[path]
            self.respond((ROOT / "static" / path[1:]).read_bytes(), mime)
        elif path == "/style.css":
            self.respond((ROOT / "static" / "style.css").read_text(encoding="utf-8"), "text/css")
        elif path == "/walkthrough-copy.md":
            self.respond((ROOT / "data" / "walkthrough-copy.md").read_text(encoding="utf-8"), "text/plain")
        elif path in ("/materials.js", "/walkthrough.js", "/shell.js"):
            self.respond((ROOT / "static" / path[1:]).read_text(encoding="utf-8"), "text/javascript")
        else:
            self.render(path, role)

    def do_POST(self):
        path, role = self.route()
        mrf_match = re.fullmatch(r"/mrf/([0-9]{1,12})(/stock)?", path)
        edit = re.fullmatch(r"/mrf/([0-9]{1,12})/edit", path)
        if path != "/new" and not mrf_match and not edit:
            self.send_error(HTTPStatus.NOT_FOUND)
            return
        form = {}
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
                elif path == "/new" or edit:
                    mrf = create_request(db, role, form, int(edit[1]) if edit else None)
                else:
                    mrf = int(mrf_match[1])
                    transition(db, mrf, role, form)
                if not previous:
                    db.execute("INSERT INTO submissions VALUES (?, ?)", (token, mrf))
        except ValueError as error:
            self.render(path, role, str(error), submitted=form)
            return
        stock_action = field(form, "action") in ("create_po", "receive", "issue", "acknowledge")
        suffix = "/stock" if mrf_match and (mrf_match[2] or stock_action) else ""
        params = {"walkthrough": "submitted"} if path == "/new" and field(form, "walkthrough") == "start" else {}
        self.redirect(url(f"/mrf/{mrf}{suffix}", role, **params))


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
