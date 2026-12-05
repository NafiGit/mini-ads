"""HTTP server: ad serving, click and view tracking, reporting and a JSON API.

Standard library only. Run with:  python3 -m miniads.server
Port comes from MINIADS_PORT (default 8080).

There is no authentication on the API. That is fine on localhost for
learning, and not fine anywhere else.
"""

import json
import mimetypes
import os
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from . import db, engine

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STATIC = os.path.join(ROOT, "static")

# Columns the JSON API may set for each resource.
RESOURCES = {
    "advertisers": ["name"],
    "campaigns": ["advertiser_id", "name", "daily_budget", "bid_type", "max_cpc",
                  "target_cpm", "start_date", "end_date", "keywords", "categories",
                  "freq_cap", "active"],
    "ads": ["campaign_id", "headline", "description", "display_url", "landing_url"],
}


class Handler(BaseHTTPRequestHandler):
    server_version = "mini-ads/0.1"

    def log_message(self, fmt, *args):
        if os.environ.get("MINIADS_QUIET") != "1":
            super().log_message(fmt, *args)

    # helpers

    def send_json(self, obj, status=200):
        body = json.dumps(obj, indent=2).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def read_json(self):
        n = int(self.headers.get("Content-Length") or 0)
        if not n:
            return {}
        return json.loads(self.rfile.read(n))

    @contextmanager
    def conn(self):
        c = db.connect(self.server.db_path)
        try:
            with c:
                yield c
        finally:
            c.close()

    # routing

    def do_GET(self):
        url = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(url.query).items()}
        path = url.path
        if path == "/serve":
            return self.serve(q)
        if path == "/click":
            return self.click(q)
        if path == "/view":
            return self.view(q)
        if path == "/report":
            with self.conn() as c:
                return self.send_json(engine.report(c, q.get("day")))
        if path in ("/", "/dashboard"):
            return self.static("dashboard.html")
        if path.startswith("/static/"):
            return self.static(path[len("/static/"):])
        if path.startswith("/api/"):
            return self.api("GET", path)
        self.send_json({"error": "not found"}, 404)

    def do_POST(self):
        path = urlparse(self.path).path
        if path == "/view":
            # navigator.sendBeacon sends a POST with the token in the query.
            q = {k: v[0] for k, v in parse_qs(urlparse(self.path).query).items()}
            return self.view(q)
        if path.startswith("/api/"):
            return self.api("POST", path)
        self.send_json({"error": "not found"}, 404)

    def do_PATCH(self):
        self.api("PATCH", urlparse(self.path).path)

    def do_DELETE(self):
        self.api("DELETE", urlparse(self.path).path)

    # ad endpoints

    def serve(self, q):
        try:
            n = max(1, min(4, int(q.get("n", "1"))))
        except ValueError:
            n = 1
        with self.conn() as c:
            out = engine.serve(c, slot=q.get("slot", ""), page=q.get("page", ""),
                               kw=q.get("kw", ""), uid=q.get("uid", ""), n=n,
                               want_debug=q.get("debug") == "1")
        self.send_json(out)

    def click(self, q):
        with self.conn() as c:
            status, landing, note = engine.click(c, q.get("token"))
        if status != 302:
            return self.send_json({"error": note}, status)
        self.send_response(302)
        self.send_header("Location", landing)
        self.send_header("X-MiniAds-Click", note)
        self.end_headers()

    def view(self, q):
        with self.conn() as c:
            ok = engine.view(c, q.get("token"))
        self.send_response(204 if ok else 400)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()

    def static(self, name):
        full = os.path.normpath(os.path.join(STATIC, name))
        if not full.startswith(STATIC + os.sep) or not os.path.isfile(full):
            return self.send_json({"error": "not found"}, 404)
        with open(full, "rb") as f:
            body = f.read()
        self.send_response(200)
        self.send_header("Content-Type", mimetypes.guess_type(full)[0] or "application/octet-stream")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    # JSON CRUD: /api/<resource> and /api/<resource>/<id>

    def api(self, method, path):
        parts = [p for p in path.split("/") if p][1:]
        if not parts or parts[0] not in RESOURCES:
            return self.send_json({"error": "unknown resource"}, 404)
        table, cols = parts[0], RESOURCES[parts[0]]
        rid = int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else None
        with self.conn() as c:
            if method == "GET" and rid is None:
                rows = c.execute("SELECT * FROM %s ORDER BY id" % table).fetchall()
                return self.send_json([dict(r) for r in rows])
            if method == "GET":
                r = c.execute("SELECT * FROM %s WHERE id=?" % table, (rid,)).fetchone()
                return self.send_json(dict(r) if r else {"error": "not found"}, 200 if r else 404)
            if method == "POST" and rid is None:
                data = {k: v for k, v in self.read_json().items() if k in cols}
                if not data:
                    return self.send_json({"error": "no valid fields"}, 400)
                keys = list(data)
                cur = c.execute("INSERT INTO %s (%s) VALUES (%s)" % (table, ",".join(keys), ",".join("?" * len(keys))),
                                [data[k] for k in keys])
                r = c.execute("SELECT * FROM %s WHERE id=?" % table, (cur.lastrowid,)).fetchone()
                return self.send_json(dict(r), 201)
            if method == "PATCH" and rid is not None:
                data = {k: v for k, v in self.read_json().items() if k in cols}
                if not data:
                    return self.send_json({"error": "no valid fields"}, 400)
                c.execute("UPDATE %s SET %s WHERE id=?" % (table, ",".join(k + "=?" for k in data)),
                          list(data.values()) + [rid])
                r = c.execute("SELECT * FROM %s WHERE id=?" % table, (rid,)).fetchone()
                return self.send_json(dict(r) if r else {"error": "not found"}, 200 if r else 404)
            if method == "DELETE" and rid is not None:
                c.execute("DELETE FROM %s WHERE id=?" % table, (rid,))
                return self.send_json({"deleted": rid})
        self.send_json({"error": "bad request"}, 400)


def main():
    port = int(os.environ.get("MINIADS_PORT", "8080"))
    srv = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    srv.db_path = db.DEFAULT_DB
    db.connect(srv.db_path).close()
    print("mini-ads listening on http://127.0.0.1:%d (db: %s)" % (port, srv.db_path), flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
