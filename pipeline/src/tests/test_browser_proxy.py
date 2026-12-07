"""The headless browser's filtering proxy (`sources/websites/browser_proxy.py`):
every connection is checked, hosts are resolved once and only public
addresses are reached."""

from __future__ import annotations

import socket
import socketserver
import threading
from collections.abc import Iterator
from urllib.parse import urlsplit

import pytest

from camsocs_pipeline.sources.websites.browser_proxy import FilteringProxy
from camsocs_pipeline.sources.websites.render import host_refusal


class _Origin(socketserver.ThreadingTCPServer):
    daemon_threads = True
    allow_reuse_address = True


@pytest.fixture
def origin() -> Iterator[tuple[int, list[bytes]]]:
    """A local server answering every request with a small page; the
    requests it received, raw."""
    seen: list[bytes] = []

    class Handler(socketserver.BaseRequestHandler):
        def handle(self) -> None:
            data = b""
            while b"\r\n\r\n" not in data:
                chunk = self.request.recv(4096)
                if not chunk:
                    return
                data += chunk
            seen.append(data)
            if data.startswith(b"TUNNEL"):
                self.request.sendall(b"TUNNELLED")
                return
            body = b"<p>hello</p>"
            self.request.sendall(
                b"HTTP/1.1 200 OK\r\nContent-Length: %d\r\nConnection: close\r\n\r\n%s"
                % (len(body), body)
            )

    server = _Origin(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield server.server_address[1], seen
    server.shutdown()
    server.server_close()


def proxy_for(addresses: dict[str, list[str]], public: set[str]) -> FilteringProxy:
    def resolve(host: str, _port: int) -> list[str]:
        if host not in addresses:
            raise OSError("does not resolve")
        return addresses[host]

    return FilteringProxy(host_refusal, resolve, is_public=lambda address: address in public)


def ask(proxy: FilteringProxy, request: bytes) -> bytes:
    port = int(urlsplit(proxy.address).port or 0)
    with socket.create_connection(("127.0.0.1", port), timeout=5) as conn:
        conn.sendall(request)
        out = b""
        while chunk := conn.recv(65536):
            out += chunk
        return out


def test_a_plain_request_goes_to_the_checked_address_without_proxy_headers(origin) -> None:
    port, seen = origin
    proxy = proxy_for({"society.example": ["127.0.0.1"]}, public={"127.0.0.1"})
    try:
        answer = ask(
            proxy,
            b"GET http://society.example:%d/join?x=1 HTTP/1.1\r\nHost: society.example\r\n"
            b"Proxy-Connection: keep-alive\r\n\r\n" % port,
        )
    finally:
        proxy.close()
    assert answer.startswith(b"HTTP/1.1 200") and b"hello" in answer
    (request,) = seen
    assert request.startswith(b"GET /join?x=1 HTTP/1.1\r\n")
    assert b"Proxy-Connection" not in request and b"Connection: close" in request


def test_a_tunnel_is_opened_to_an_allowed_host(origin) -> None:
    port, _seen = origin
    proxy = proxy_for({"society.example": ["127.0.0.1"]}, public={"127.0.0.1"})
    try:
        answer = ask(proxy, b"CONNECT society.example:%d HTTP/1.1\r\n\r\nTUNNEL x\r\n\r\n" % port)
    finally:
        proxy.close()
    assert answer.startswith(b"HTTP/1.1 200 Connection established")
    assert answer.endswith(b"TUNNELLED")


@pytest.mark.parametrize(
    "request_line",
    [
        b"CONNECT www.instagram.com:443 HTTP/1.1",
        b"CONNECT connect.facebook.net:443 HTTP/1.1",
        b"CONNECT talks.cam.ac.uk:443 HTTP/1.1",
        b"GET http://www.linkedin.com/ HTTP/1.1",
    ],
)
def test_social_networks_and_talks_are_refused(request_line: bytes, origin) -> None:
    _port, seen = origin
    everything = {
        host: ["127.0.0.1"]
        for host in (
            "www.instagram.com",
            "connect.facebook.net",
            "talks.cam.ac.uk",
            "www.linkedin.com",
        )
    }
    proxy = proxy_for(everything, public={"127.0.0.1"})
    try:
        answer = ask(proxy, request_line + b"\r\n\r\n")
    finally:
        proxy.close()
    assert answer.startswith(b"HTTP/1.1 403")
    assert seen == []


def test_a_host_with_any_private_address_is_refused(origin) -> None:
    # A redirect hop or a rebinding name: the proxy resolves it itself.
    port, seen = origin
    proxy = proxy_for({"rebind.example": ["93.184.216.34", "127.0.0.1"]}, public={"93.184.216.34"})
    try:
        answer = ask(proxy, b"CONNECT rebind.example:%d HTTP/1.1\r\n\r\n" % port)
        plain = ask(proxy, b"GET http://127.0.0.1:%d/ HTTP/1.1\r\n\r\n" % port)
    finally:
        proxy.close()
    assert answer.startswith(b"HTTP/1.1 403")
    assert plain.startswith(b"HTTP/1.1 403")
    assert seen == []
    assert "rebind.example" in proxy.refused


def test_a_name_that_does_not_resolve_is_refused() -> None:
    proxy = proxy_for({}, public=set())
    try:
        answer = ask(proxy, b"CONNECT nowhere.example:443 HTTP/1.1\r\n\r\n")
    finally:
        proxy.close()
    assert answer.startswith(b"HTTP/1.1 403")


def test_a_malformed_request_is_answered_bad_request() -> None:
    proxy = proxy_for({}, public=set())
    try:
        answer = ask(proxy, b"NONSENSE\r\n\r\n")
        ftp = ask(proxy, b"GET ftp://society.example/file HTTP/1.1\r\n\r\n")
    finally:
        proxy.close()
    assert answer.startswith(b"HTTP/1.1 400")
    assert ftp.startswith(b"HTTP/1.1 400")


def test_a_kept_alive_connection_carries_only_one_request(origin) -> None:
    # A second request on the same connection would reach this upstream
    # unchecked: the proxy relays only the first.
    port, seen = origin
    proxy = proxy_for({"society.example": ["127.0.0.1"]}, public={"127.0.0.1"})
    try:
        answer = ask(
            proxy,
            b"GET http://society.example:%d/a HTTP/1.1\r\nHost: society.example\r\n\r\n"
            b"GET http://www.instagram.com/b HTTP/1.1\r\nHost: www.instagram.com\r\n\r\n" % port,
        )
    finally:
        proxy.close()
    assert answer.count(b"HTTP/1.1 200") == 1
    assert len(seen) == 1 and seen[0].startswith(b"GET /a ")
    assert b"instagram" not in seen[0]


def test_a_request_body_is_forwarded_by_its_length(origin) -> None:
    port, seen = origin
    proxy = proxy_for({"society.example": ["127.0.0.1"]}, public={"127.0.0.1"})
    try:
        answer = ask(
            proxy,
            b"POST http://society.example:%d/form HTTP/1.1\r\nHost: society.example\r\n"
            b"Content-Length: 5\r\n\r\nhello" % port,
        )
    finally:
        proxy.close()
    assert answer.startswith(b"HTTP/1.1 200")
    assert seen[0].startswith(b"POST /form ")


def test_the_next_checked_address_is_tried_when_one_does_not_answer(origin) -> None:
    port, seen = origin
    # Nothing listens on the first (a closed port on a test address).
    proxy = proxy_for({"society.example": ["127.0.0.1"]}, public={"127.0.0.1"})
    proxy._resolve = lambda _host, _port: ["192.0.2.1", "127.0.0.1"]  # type: ignore[method-assign]
    proxy._is_public = lambda address: address in {"192.0.2.1", "127.0.0.1"}  # type: ignore[method-assign]
    import camsocs_pipeline.sources.websites.browser_proxy as module

    old = module.CONNECT_TIMEOUT
    module.CONNECT_TIMEOUT = 0.5
    try:
        answer = ask(proxy, b"GET http://society.example:%d/ HTTP/1.1\r\n\r\n" % port)
    finally:
        module.CONNECT_TIMEOUT = old
        proxy.close()
    assert answer.startswith(b"HTTP/1.1 200")
    assert len(seen) == 1


def test_a_server_that_keeps_the_connection_is_answered_as_closing() -> None:
    # The browser must not send its next request on this connection: the
    # proxy would neither check nor answer it.
    server = socket.create_server(("127.0.0.1", 0))
    port = server.getsockname()[1]

    def serve() -> None:
        conn, _ = server.accept()
        conn.recv(65536)
        conn.sendall(
            b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\nConnection: keep-alive\r\n"
            b"Keep-Alive: timeout=60\r\n\r\nok"
        )
        threading.Event().wait(3)  # keeps it open
        conn.close()

    threading.Thread(target=serve, daemon=True).start()
    proxy = proxy_for({"society.example": ["127.0.0.1"]}, public={"127.0.0.1"})
    try:
        with socket.create_connection(("127.0.0.1", int(urlsplit(proxy.address).port or 0))) as c:
            c.settimeout(5)
            c.sendall(b"GET http://society.example:%d/ HTTP/1.1\r\n\r\n" % port)
            answer = b""
            while not answer.endswith(b"ok"):
                answer += c.recv(4096)
    finally:
        proxy.close()
        server.close()
    head = answer.split(b"\r\n\r\n")[0].lower()
    assert b"connection: close" in head and b"keep-alive" not in head
