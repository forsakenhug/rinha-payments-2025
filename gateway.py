"""Dispatch against the two challenge processors, never their admin APIs."""

from enum import Enum, auto
from http.client import HTTPException
import json
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener


class Outcome(Enum):
    ACCEPTED = auto()
    REJECTED = auto()
    AMBIGUOUS = auto()


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class Gateway:
    def __init__(self, default, fallback, timeout):
        self.processors = {"default": default.rstrip("/"), "fallback": fallback.rstrip("/")}
        self.timeout = timeout
        self.opener = build_opener(ProxyHandler({}), NoRedirect)

    def send(self, route, payment, replay):
        req = Request(self.processors[route] + "/payments", data=payment.processor_body(),
                      headers={"Content-Type": "application/json"}, method="POST")
        try:
            with self.opener.open(req, timeout=self.timeout) as response:
                return Outcome.ACCEPTED if 200 <= response.status < 300 else Outcome.AMBIGUOUS
        except HTTPError as response:
            with response:
                try:
                    if response.code == 429 or (response.code == 500 and not response.read(1)):
                        # The official simulator's empty 500 is returned before writing.
                        return Outcome.REJECTED
                    if replay and response.code == 422:
                        body = json.loads(response.read(8192))
                        message = body.get("message", "")
                        expected = f"Payment could not be processed. CorrelationId already exists: {payment.key}."
                        if message.startswith(expected):
                            return Outcome.ACCEPTED
                except (OSError, HTTPException, ValueError, AttributeError):
                    pass
                return Outcome.AMBIGUOUS
        except (URLError, OSError, HTTPException):
            return Outcome.AMBIGUOUS

    def process(self, ledger, incoming):
        payment, route, owner, fresh = ledger.claim(incoming)
        if owner is None:
            return True
        result = self.send(route, payment, not fresh)
        if fresh and route == "default" and result is Outcome.REJECTED:
            route = "fallback"
            ledger.update(payment.key, owner, route)
            result = self.send(route, payment, False)
        accepted = result is Outcome.ACCEPTED
        # A first attempt rejected by both simulators never recorded anything.
        next_route = "new" if fresh and result is Outcome.REJECTED else route
        ledger.update(payment.key, owner, next_route, release=True, complete=accepted)
        return accepted
