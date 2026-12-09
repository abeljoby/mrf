"""Serve the demo's existing routes in the browser, without opening a socket."""

from io import BytesIO
import json
from pathlib import Path
from types import SimpleNamespace

from app import DemoHandler, initialize

DATABASE = Path("/demo.sqlite3")


class BrowserHandler(DemoHandler):
    def __init__(self, path):
        self.path = path
        self.server = SimpleNamespace(database_path=DATABASE)
        self.location = None

    def redirect(self, location):
        self.location = location

    def respond(self, body, content_type, status=200):
        self.body = body

    def send_error(self, code, message=None):
        self.body = "<h1>Page unavailable</h1>"


def dispatch(path, form, initialize_schema):
    if initialize_schema:
        initialize(DATABASE)
    handler = BrowserHandler(path)
    if form is not None:
        payload = form.encode()
        handler.headers = {"Content-Length": str(len(payload))}
        handler.rfile = BytesIO(payload)
        handler.do_POST()
    else:
        handler.render(*handler.route())
    if handler.location:
        handler.path = handler.location
        handler.render(*handler.route())
    return json.dumps({"html": handler.body, "path": handler.path})
