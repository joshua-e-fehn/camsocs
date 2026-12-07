"""The headless browser's only way out: a local HTTP proxy that checks
every connection it makes (`render.py`).

Chromium is started with this proxy for everything, loopback included
(``--proxy-bypass-list=<-loopback>``), so every request — each hop of a
redirect, a WebSocket, an iframe, a service the page's scripts call — comes
here as a ``CONNECT host:port`` or an absolute ``http://`` request. Each is
refused unless `request_refusal` allows its host, and the host is resolved
here, once, with every address public; the connection then goes to that
very address (no second lookup a rebinding DNS answer could change).
Refusals answer ``403``.

Nothing is cached or logged beyond the hosts refused and counts.
"""

from __future__ import annotations

import logging
import select
import socket
import socketserver
import threading
from collections.abc import Callable
from urllib.parse import urlsplit

from camsocs_pipeline.sources.base import RESOLVE, Resolver, public_address

logger = logging.getLogger(__name__)

#: The most a request head, and a request body, may be.
MAX_HEAD = 64 * 1024
MAX_BODY = 1024 * 1024
#: Seconds a connection may sit idle, and to connect upstream.
IDLE_TIMEOUT = 30.0
CONNECT_TIMEOUT = 10.0
_REFUSED = b"HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\nConnection: close\r\n\r\n"
_BAD = b"HTTP/1.1 400 Bad Request\r\nContent-Length: 0\r\nConnection: close\r\n\r\n"
_GATEWAY = b"HTTP/1.1 502 Bad Gateway\r\nContent-Length: 0\r\nConnection: close\r\n\r\n"
_HOP_HEADERS = (b"proxy-connection", b"proxy-authorization", b"connection", b"keep-alive")


class FilteringProxy:
    """A threaded proxy on 127.0.0.1 (an ephemeral port). `refusal(url)`
    says why a URL may not be fetched (checked before anything is resolved
    or sent); `resolve` gives a host's addresses."""

    def __init__(
        self,
        refusal: Callable[[str], str | None],
        resolve: Resolver = RESOLVE,
        *,
        is_public: Callable[[str], bool] = public_address,
    ) -> None:
        self._refusal = refusal
        self._resolve = resolve
        self._is_public = is_public
        self.refused: dict[str, str] = {}
        self._lock = threading.Lock()
        proxy = self

        class Handler(socketserver.BaseRequestHandler):
            def handle(self) -> None:
                proxy._handle(self.request)

        class Server(socketserver.ThreadingTCPServer):
            daemon_threads = True
            allow_reuse_address = True

        self._server = Server(("127.0.0.1", 0), Handler)
        self._thread = threading.Thread(
            target=self._server.serve_forever, name="camsocs-browser-proxy", daemon=True
        )
        self._thread.start()

    @property
    def address(self) -> str:
        host, port = self._server.server_address[:2]
        return f"http://{host}:{port}"

    def close(self) -> None:
        self._server.shutdown()
        self._server.server_close()

    # -- one connection ------------------------------------------------------------------

    def _handle(self, client: socket.socket) -> None:
        client.settimeout(IDLE_TIMEOUT)
        try:
            head, rest = _read_head(client)
        except (OSError, ValueError):
            return
        try:
            request_line, _, header_block = head.partition(b"\r\n")
            method, target, version = request_line.split(b" ", 2)
        except ValueError:
            client.sendall(_BAD)
            return
        if method.upper() == b"CONNECT":
            host, port = _host_port(target.decode("latin-1"), 443)
            url = f"https://{host}:{port}/" if port != 443 else f"https://{host}/"
        else:
            url = target.decode("latin-1")
            parts = urlsplit(url)
            if parts.scheme != "http" or not parts.hostname:
                client.sendall(_BAD)
                return
            host, port = parts.hostname, parts.port or 80
        addresses = self._checked_addresses(url, host, port)
        if not addresses:
            client.sendall(_REFUSED)
            return
        upstream = _connect(addresses, port)
        if upstream is None:
            client.sendall(_GATEWAY)
            return
        plain = method.upper() != b"CONNECT"
        if plain and b"transfer-encoding:" in header_block.lower():
            # A chunked request body; the browser sends none for a page.
            upstream.close()
            client.sendall(_BAD)
            return
        with upstream:
            upstream.settimeout(IDLE_TIMEOUT)
            if not plain:
                client.sendall(b"HTTP/1.1 200 Connection established\r\n\r\n")
                if rest:
                    upstream.sendall(rest)
            else:
                parts = urlsplit(url)
                path = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
                lines = [b" ".join((method, path.encode("latin-1"), version))]
                for line in header_block.split(b"\r\n"):
                    name = line.split(b":", 1)[0].strip().lower()
                    if line and name not in _HOP_HEADERS:
                        lines.append(line)
                # One request per connection: the browser opens another for
                # the next, which is checked again. The request's body is
                # sent (its Content-Length), then nothing more the browser
                # writes on this connection reaches this upstream.
                lines.append(b"Connection: close")
                length = _content_length(header_block)
                # Bytes past the body are a next request: never forwarded.
                body = rest[:length] + _read_more(client, length - len(rest))
                upstream.sendall(b"\r\n".join(lines) + b"\r\n\r\n" + body)
                _relay(upstream, client)
                return
            _pipe(client, upstream)

    def _checked_addresses(self, url: str, host: str, port: int) -> list[str]:
        """The public addresses to connect to for `host`, in order; none
        when it is refused."""
        reason = self._refusal(url)
        if reason is None:
            try:
                addresses = self._resolve(host, port)
            except OSError:
                addresses = []
            if not addresses:
                reason = "does not resolve"
            elif not all(self._is_public(address) for address in addresses):
                reason = "resolves to a non-public address"
        if reason is not None:
            with self._lock:
                self.refused.setdefault(host, reason)
            logger.debug("browser proxy refused %s: %s", host, reason)
            return []
        return list(addresses)


def _connect(addresses: list[str], port: int) -> socket.socket | None:
    """A connection to the first of the checked `addresses` that answers."""
    for address in addresses:
        try:
            return socket.create_connection((address, port), timeout=CONNECT_TIMEOUT)
        except OSError:
            continue
    return None


def _content_length(header_block: bytes) -> int:
    for line in header_block.split(b"\r\n"):
        name, _, value = line.partition(b":")
        if name.strip().lower() == b"content-length":
            try:
                return max(0, min(int(value.strip()), MAX_BODY))
            except ValueError:
                return 0
    return 0


def _read_more(client: socket.socket, count: int) -> bytes:
    data = b""
    while len(data) < count:
        chunk = client.recv(min(65536, count - len(data)))
        if not chunk:
            break
        data += chunk
    return data


def _relay(source: socket.socket, target: socket.socket) -> None:
    """Copy a response from `source` to `target` until `source` closes or
    sits idle, its head saying ``Connection: close``: the browser never
    sends a next request on this connection, even when the server would
    keep it alive (it would be neither checked nor answered)."""
    data = b""
    while b"\r\n\r\n" not in data and len(data) <= MAX_HEAD:
        try:
            chunk = source.recv(65536)
        except OSError:
            chunk = b""
        if not chunk:
            if data:
                target.sendall(data)
            return
        data += chunk
    head, sep, rest = data.partition(b"\r\n\r\n")
    if sep:
        lines = [
            line
            for line in head.split(b"\r\n")
            if line.split(b":", 1)[0].strip().lower() not in _HOP_HEADERS
        ]
        data = b"\r\n".join([*lines, b"Connection: close", b"Proxy-Connection: close"])
        data += b"\r\n\r\n" + rest
    try:
        target.sendall(data)
    except OSError:
        return
    while True:
        try:
            data = source.recv(65536)
            if not data:
                return
            target.sendall(data)
        except OSError:
            return


def _read_head(client: socket.socket) -> tuple[bytes, bytes]:
    data = b""
    while b"\r\n\r\n" not in data:
        chunk = client.recv(8192)
        if not chunk:
            raise ValueError("closed before the request head")
        data += chunk
        if len(data) > MAX_HEAD:
            raise ValueError("request head too long")
    head, _, rest = data.partition(b"\r\n\r\n")
    return head, rest


def _host_port(authority: str, default: int) -> tuple[str, int]:
    host, sep, port = authority.rpartition(":")
    if not sep or "]" in port:
        return authority.strip("[]").lower(), default
    try:
        return host.strip("[]").lower(), int(port)
    except ValueError:
        return authority.strip("[]").lower(), default


def _pipe(a: socket.socket, b: socket.socket) -> None:
    """Copy bytes both ways until either side closes or both sit idle."""
    sockets = [a, b]
    while True:
        try:
            readable, _, broken = select.select(sockets, [], sockets, IDLE_TIMEOUT)
        except (OSError, ValueError):
            return
        if broken or not readable:
            return
        for source in readable:
            target = b if source is a else a
            try:
                data = source.recv(65536)
                if not data:
                    return
                target.sendall(data)
            except OSError:
                return


__all__ = ["FilteringProxy"]
