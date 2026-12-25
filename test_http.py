"""Run real HTTP tests against the CLI and disposable local processors."""

from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Lock, Thread
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from uuid import uuid4
import unittest


ROOT = Path(__file__).resolve().parent


def request(url, value=None):
    body = None if value is None else json.dumps(value).encode()
    try:
        response = urlopen(Request(url, data=body, headers={"Content-Type": "application/json"}), timeout=10)
    except HTTPError as e:
        response = e
    with response:
        payload = response.read()
        return response.status, json.loads(payload, parse_float=Decimal) if payload else None


class Processor:
    def __init__(self):
        self.mode = "normal"
        self.saved = {}
        self.calls = []
        self.lock = Lock()
        state = self

        class Mock(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                if self.path != "/payments":
                    self.send_error(404)
                    return
                data = json.loads(self.rfile.read(int(self.headers["Content-Length"])), parse_float=Decimal)
                key = data["correlationId"]
                with state.lock:
                    state.calls.append(data)
                    if state.mode == "reject":
                        status, response = 500, b""
                    elif key in state.saved:
                        status = 422
                        response = json.dumps({"message":
                            f"Payment could not be processed. CorrelationId already exists: {key}. Error details: test"
                        }).encode()
                    else:
                        state.saved[key] = data
                        if state.mode == "store_then_disconnect":
                            self.connection.shutdown(socket.SHUT_RDWR)
                            self.close_connection = True
                            return
                        status, response = 200, b'{"message":"ok"}'
                self.send_response(status)
                self.send_header("Content-Length", str(len(response)))
                self.end_headers()
                self.wfile.write(response)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Mock)
        self.thread = Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.url = f"http://127.0.0.1:{self.server.server_port}"

    def close(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)


class IntegrationTests(unittest.TestCase):
    def setUp(self):
        testdir = ROOT / ".qa"
        testdir.mkdir(exist_ok=True)
        tmp = TemporaryDirectory(dir=testdir)
        self.addCleanup(tmp.cleanup)
        self.db = str(Path(tmp.name) / "test.sqlite3")
        self.default, self.fallback = Processor(), Processor()
        self.addCleanup(self.default.close)
        self.addCleanup(self.fallback.close)
        _, self.api = self.start()
        _, self.other = self.start()

    def start(self):
        process = subprocess.Popen(
            [sys.executable, "-B", str(ROOT / "server.py"), "--port", "0",
             "--db", self.db, "--default", self.default.url, "--fallback", self.fallback.url],
            cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, encoding="utf-8",
        )
        self.addCleanup(self.stop, process)
        # Fail the test quickly instead of hanging if startup fails.
        with ThreadPoolExecutor(max_workers=1) as pool:
            first = pool.submit(process.stdout.readline)
            try:
                ready = first.result(timeout=8)
            except TimeoutError:
                self.stop(process)
                raise
        self.assertTrue(ready.startswith("LISTEN "), ready)
        return process, "http://127.0.0.1:" + ready.split()[1]

    def stop(self, process):
        if process.poll() is None:
            process.terminate()
        process.communicate(timeout=5)

    def post(self, key=None, amount=19.90, base=None):
        return request((base or self.api) + "/payments", {
            "correlationId": key or str(uuid4()), "amount": amount,
        })

    def summary(self, base=None, **query):
        return request((base or self.api) + "/payments-summary?" + urlencode(query))

    def test_default_fallback_and_exact_summary_across_instances(self):
        self.assertEqual(self.post(amount=0.1)[0], 201)
        self.assertEqual(self.post(amount=0.2, base=self.other)[0], 201)
        self.default.mode = "reject"
        self.assertEqual(self.post(amount=8.35)[0], 201)
        code, summary = self.summary(self.other)
        self.assertEqual(code, 200)
        self.assertEqual(summary, {"default": {"totalRequests": 2, "totalAmount": Decimal("0.30")},
                                   "fallback": {"totalRequests": 1, "totalAmount": Decimal("8.35")}})
        self.assertEqual(len(self.fallback.calls), 1)
        t = next(iter(self.fallback.saved.values()))["requestedAt"]
        self.assertEqual(self.summary(self.api, **{"from": t, "to": t})[1]["fallback"]["totalRequests"], 1)
        self.assertEqual(self.summary(self.api, **{"to": "2000-01-01T00:00:00Z"})[1]["fallback"]["totalRequests"], 0)

    def test_idempotency_and_conflict_survive_restart(self):
        key = str(uuid4())
        process, dedicated = self.start()
        self.assertEqual(self.post(key, base=dedicated)[0], 201)
        self.stop(process)
        _, restarted = self.start()
        self.assertEqual(self.post(key, base=restarted)[0], 201)
        self.assertEqual(self.post(key, amount=21.11, base=self.other)[0], 409)
        self.assertEqual(len(self.default.calls), 1)

    def test_ambiguous_commit_replays_only_same_processor(self):
        self.default.mode = "store_then_disconnect"
        key = str(uuid4())
        self.assertEqual(self.post(key)[0], 503)
        self.assertEqual(self.summary()[1]["default"]["totalRequests"], 0)
        self.default.mode = "normal"
        self.assertEqual(self.post(key, base=self.other)[0], 201)
        self.assertEqual(self.default.calls[0]["requestedAt"], self.default.calls[1]["requestedAt"])
        self.assertEqual(len(self.default.saved), 1)
        self.assertEqual(self.fallback.calls, [])
        self.assertEqual(self.summary()[1]["default"]["totalRequests"], 1)

    def test_two_rejections_reopen_default_for_retry(self):
        self.default.mode = self.fallback.mode = "reject"
        key = str(uuid4())
        self.assertEqual(self.post(key)[0], 503)
        self.assertEqual(self.summary()[1]["fallback"]["totalRequests"], 0)
        self.default.mode = "normal"
        self.assertEqual(self.post(key, base=self.other)[0], 201)
        self.assertEqual(len(self.default.saved), 1)
        self.assertEqual(len(self.fallback.saved), 0)

    def test_concurrent_same_key_across_instances(self):
        key = str(uuid4())
        with ThreadPoolExecutor(max_workers=8) as pool:
            jobs = [pool.submit(self.post, key, 19.90, self.other if i % 2 else self.api) for i in range(16)]
            statuses = [job.result()[0] for job in jobs]
        self.assertIn(201, statuses)
        self.assertTrue(all(s in (201, 503) for s in statuses), statuses)
        self.assertEqual(len(self.default.calls), 1)
        self.assertEqual(self.summary()[1]["default"]["totalRequests"], 1)

    def test_invalid_payload_and_bounds(self):
        self.assertEqual(self.post("not-a-uuid")[0], 400)
        self.assertEqual(self.post(amount=0.001)[0], 400)
        self.assertEqual(self.summary(self.api, **{"from": "2025-01-01"})[0], 400)
        self.assertEqual(self.summary(self.api, **{"from": "2025-02-01T00:00:00Z", "to": "2025-01-01T00:00:00Z"})[0], 400)
        self.assertEqual(self.default.calls, [])


if __name__ == "__main__":
    unittest.main()
