"""Run the portfolio API: python server.py --port 9999."""

import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
import socket
import sqlite3
from urllib.parse import parse_qs, urlsplit

from domain import Payment, make_json, parse_time
from gateway import Gateway
from ledger import Busy, Conflict, Ledger


def handler(ledger, gateway):
    class Handler(BaseHTTPRequestHandler):
        def setup(self):
            self.request.settimeout(5)
            super().setup()

        def reply(self, status, body=None):
            content = make_json(body).encode() if body is not None else b""
            self.send_response(status)
            if content:
                self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(content)))
            self.end_headers()
            if content:
                self.wfile.write(content)

        def log_message(self, fmt, *args):
            # Keep container output uncluttered; tests verify via the API.
            pass

        def do_POST(self):
            if self.path != "/payments":
                return self.reply(404)
            try:
                size = int(self.headers.get("Content-Length", "0"))
                if not 0 < size <= 4096:
                    return self.reply(400, {"message": "invalid body size"})
                payment = Payment.read(self.rfile.read(size))
            except (ValueError, UnicodeError, socket.timeout):
                return self.reply(400, {"message": "invalid payment"})
            try:
                accepted = gateway.process(ledger, payment)
            except Conflict:
                return self.reply(409, {"message": "correlationId already used for a different amount"})
            except (Busy, sqlite3.Error):
                accepted = False
            return self.reply(201 if accepted else 503)

        def do_GET(self):
            url = urlsplit(self.path)
            if url.path != "/payments-summary":
                return self.reply(404)
            try:
                query = parse_qs(url.query, keep_blank_values=True, max_num_fields=8)
                for key in ("from", "to"):
                    if len(query.get(key, [])) > 1:
                        raise ValueError("duplicate bounds")
                start = parse_time(query["from"][0]) if "from" in query else None
                end = parse_time(query["to"][0]) if "to" in query else None
                if start is not None and end is not None and start > end:
                    raise ValueError("end precedes start")
            except (ValueError, OverflowError):
                return self.reply(400, {"message": "invalid window"})
            try:
                output = ledger.summary(start, end)
            except sqlite3.Error:
                return self.reply(503)
            return self.reply(200, output)
    return Handler


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--host", default=os.getenv("HOST", "127.0.0.1"))
    p.add_argument("--port", type=int, default=int(os.getenv("PORT", "9999")))
    p.add_argument("--db", default=os.getenv("DB", "ledger.sqlite3"))
    p.add_argument("--default", default=os.getenv("PROCESSOR_DEFAULT", "http://127.0.0.1:8001"))
    p.add_argument("--fallback", default=os.getenv("PROCESSOR_FALLBACK", "http://127.0.0.1:8002"))
    p.add_argument("--timeout", type=float, default=float(os.getenv("PROCESSOR_TIMEOUT", "0.8")))
    args = p.parse_args()
    if not 0 < args.timeout <= 5:
        p.error("--timeout must be positive and at most 5 seconds")
    store = Ledger(args.db)
    gateway = Gateway(args.default, args.fallback, args.timeout)
    with ThreadingHTTPServer((args.host, args.port), handler(store, gateway)) as httpd:
        print(f"LISTEN {httpd.server_port}", flush=True)
        httpd.serve_forever()


if __name__ == "__main__":
    main()
