"""Answer every HTTP request from made-up responses; never open a socket.

The stub sits below ``requests.get``, ``requests.post`` and ``Session``, so it
keeps working however the collector's modules import or call ``requests``.
"""
from __future__ import annotations

import io
import json
import socket
import threading
from collections import Counter
from dataclasses import dataclass, field
from email.message import Message
from types import SimpleNamespace

import requests
from requests.structures import CaseInsensitiveDict

ERRORS = {
    "ConnectionError": requests.ConnectionError,
    "ReadTimeout": requests.ReadTimeout,
}
# Errors the collector does not expect, so it must not repeat their text. Requests
# raises a plain OSError when, for example, the certificate file is missing. A
# RuntimeError ends the worker process.
PLAIN_ERRORS = {"OSError": OSError, "RuntimeError": RuntimeError}


class UnexpectedRequest(RuntimeError):
    """The collector asked for something the scenario does not define."""


@dataclass(frozen=True)
class Reply:
    body: bytes = b""
    status: int = 200
    headers: dict = field(default_factory=dict)
    error: str | None = None


def reply(value, *, status: int = 200, content_type: str | None = None, **headers) -> Reply:
    """Encode a JSON value, or HTML/XML given as text."""

    if isinstance(value, str):
        body, kind = value.encode("utf-8"), "text/html; charset=utf-8"
    else:
        body, kind = json.dumps(value).encode("utf-8"), "application/json"
    return Reply(body, status, {
        "Content-Type": content_type or kind,
        **{name.replace("_", "-"): text for name, text in headers.items()},
    })


def canonical_body(body) -> str:
    """Show JSON bodies with sorted keys; leave form bodies as sent."""

    if not body:
        return ""
    text = body.decode("utf-8") if isinstance(body, bytes) else str(body)
    try:
        return json.dumps(json.loads(text), sort_keys=True)
    except ValueError:
        return text


class Routes:
    """The replies one source can get on one night, keyed by the exact request.

    Several replies for one request answer its successive attempts. Keying on
    the request, not on arrival order, keeps threaded fetches repeatable.
    """

    def __init__(self):
        self.replies: dict[tuple[str, str, str], list[Reply]] = {}
        self.partial = False  # True when a failure means some routes stay unused

    def add(self, method: str, url: str, *replies: Reply, params=None, json=None, data=None):
        prepared = requests.Request(method, url, params=params, json=json, data=data).prepare()
        key = (method, prepared.url, canonical_body(prepared.body))
        if key in self.replies:
            raise ValueError(f"route defined twice: {key}")
        self.replies[key] = list(replies)

    def get(self, url: str, *replies: Reply, **request):
        self.add("GET", url, *replies, **request)

    def post(self, url: str, *replies: Reply, **request):
        self.add("POST", url, *replies, **request)


class Transport:
    """Stands in for ``HTTPAdapter.send`` and logs what the collector sent."""

    # Set by the installed ``requests`` version, not by the collector.
    LIBRARY_HEADERS = frozenset({"Accept-Encoding", "Connection", "Content-Length"})

    def __init__(self):
        self.lock = threading.Lock()
        self.begin(None, Routes())

    def begin(self, name: str | None, routes) -> None:
        self.name = name
        self.routes = routes
        self.sent: list[dict] = []
        self.sleeps: list[float] = []
        self.used: Counter = Counter()
        self.unexpected: list[str] = []

    def install(self) -> None:
        transport, session_send, call = self, requests.Session.send, threading.local()

        def session(caller, request, **options):
            call.redirects = options.get("allow_redirects", True)
            return session_send(caller, request, **options)

        def send(_adapter, request, stream=False, timeout=None, verify=True, cert=None,
                 proxies=None):
            return transport.answer(request, stream=stream, timeout=timeout, verify=verify,
                                    redirects=call.redirects)

        def refuse(*_args, **_kwargs):
            transport.unexpected.append(f"{transport.name}: tried to use the network")
            raise UnexpectedRequest("the parity test must not use the network")

        requests.Session.send = session
        requests.adapters.HTTPAdapter.send = send
        for name in ("connect", "connect_ex", "sendto", "sendmsg"):
            setattr(socket.socket, name, refuse)
        for name in ("create_connection", "getaddrinfo", "getnameinfo", "gethostbyname",
                     "gethostbyname_ex", "gethostbyaddr"):
            setattr(socket, name, refuse)

    def sleep(self, seconds: float) -> None:
        with self.lock:
            self.sleeps.append(seconds)

    def answer(self, request, *, stream, timeout, verify, redirects):
        key = (request.method, request.url, canonical_body(request.body))
        with self.lock:
            self.sent.append({
                "request": " ".join(part for part in key if part),
                "sender": {
                    "headers": {name: value for name, value in request.headers.items()
                                if name not in self.LIBRARY_HEADERS},
                    "stream": bool(stream), "timeout": timeout, "verify": verify,
                    "allow_redirects": redirects,
                },
            })
            if callable(self.routes):
                chosen = self.routes(request)
            else:
                replies = self.routes.replies.get(key)
                if replies is None or self.used[key] >= len(replies):
                    problem = "undefined" if replies is None else "repeated"
                    message = f"{self.name}: {problem} request {' '.join(key)}"
                    self.unexpected.append(message)
                    raise UnexpectedRequest(message)
                chosen = replies[self.used[key]]
                self.used[key] += 1
        if chosen.error in PLAIN_ERRORS:
            raise PLAIN_ERRORS[chosen.error]("made-up failure nobody expected")
        if chosen.error:
            raise ERRORS[chosen.error]("made-up network failure", request=request)
        return _response(request, chosen)

    def unused(self) -> list[str]:
        return [
            " ".join(part for part in key if part)
            for key, replies in self.routes.replies.items()
            if self.used[key] < len(replies)
        ]


class _Raw(io.BytesIO):
    """Response stream that also exposes ``Set-Cookie`` the way urllib3 does."""

    def __init__(self, chosen: Reply):
        super().__init__(chosen.body)
        message = Message()
        for name, value in chosen.headers.items():
            message[name] = value
        self._original_response = SimpleNamespace(msg=message)


def _response(request, chosen: Reply) -> requests.Response:
    response = requests.Response()
    response.status_code = chosen.status
    response.reason = {200: "OK", 301: "Moved Permanently", 307: "Temporary Redirect"}.get(chosen.status, "Made up")
    response.headers = CaseInsensitiveDict(
        {"Content-Length": str(len(chosen.body)), **chosen.headers})
    response.encoding = requests.utils.get_encoding_from_headers(response.headers)
    response.raw = _Raw(chosen)
    response.url = request.url
    response.request = request
    requests.cookies.extract_cookies_to_jar(response.cookies, request, response.raw)
    return response
