"""Rendering a society page that builds its text with JavaScript.

Some society sites are single-page apps (React, Vue, Canva, Notion): the HTML
they serve holds an empty ``<div id="root">`` and scripts, so the parsed page
has no text and no links. Such a page — and only such a page — is opened in
a headless Chromium and its rendered DOM is parsed instead (`needs_rendering`).

The browser only ever opens a page the `PoliteClient` already fetched for the
society purpose (robots.txt, never-fetched hosts and public-address checks
held there), in the client's turn for its host (`PoliteClient.paced`). Every
connection the browser makes goes through a local proxy that checks it
(`browser_proxy.py`: every redirect hop and WebSocket too, each host resolved
once and only to public addresses): never-fetched hosts and the social
networks' CDNs, talks.cam / tbc.xyz and non-public addresses are refused.
Images, media, fonts and Cloudflare's email-decoding script are not loaded.
Each page is rendered by a process of its own (`render_worker.py`) with a
fresh browser — no cookies or storage kept — and killed when its time is up.

Renders are cached beside the client's copies (``<host>/<sha256(url)>.rendered``)
and reused while fresh, so a weekly run opens each app once.

With rendering on, a page that needs it and does not render (the browser
is missing or the page timed out) is not read this run, so what earlier runs
read on it stands; with it off (``CAMSOCS_RENDER=0``) pages are read as served.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import os
import re
import signal
import subprocess
import sys
import threading
from collections.abc import Callable
from contextlib import AbstractContextManager as ContextManager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from camsocs_pipeline.sources.base import RESOLVE, FetchResult, Resolver, address_refusal
from camsocs_pipeline.sources.policy import never_fetched, never_overridden
from camsocs_pipeline.sources.websites.browser_proxy import FilteringProxy
from camsocs_pipeline.sources.websites.page import Page

logger = logging.getLogger(__name__)

#: A page whose parsed text is shorter than this, with no more links than
#: `THIN_LINKS`, may be an app shell.
THIN_TEXT = 150
THIN_LINKS = 3
#: Below this a page with scripts is rendered without an app's mark (a site
#: builder that writes its whole page from a script).
EMPTY_TEXT = 30
#: What marks the served HTML as an app that renders itself: a mount point,
#: a framework's data, a "turn on JavaScript" notice, a site builder that
#: renders in the browser.
_APP_SHELL = re.compile(
    rb"""<div[^>]+id=["'](root|app|__next|__nuxt|svelte|q-app)["']"""
    rb"""|window\.__NUXT__|data-reactroot|ng-version=|<app-root"""
    rb"""|<noscript>[^<]{0,300}(enable|turn on|requires?)\s+javascript"""
    rb"""|notion-app|canva\.site|carrd\.co""",
    re.IGNORECASE,
)
_SCRIPT = re.compile(rb"<script\b", re.IGNORECASE)

#: How long a page may take to load, and to settle after it loads.
NAVIGATION_TIMEOUT_MS = 25_000
SETTLE_TIMEOUT_MS = 8_000
#: A render is reused for as long as the client's copies (`enrich.FRESH_FOR`).
RENDER_FRESH_FOR = timedelta(days=6)
#: The most one render may take, browser start included; then it is killed.
RENDER_TIMEOUT_SECONDS = 60
#: Renders at once (each is a Chromium of its own).
MAX_RENDERS = 2
#: Resource types never loaded: they add nothing to the text.
_SKIPPED_RESOURCES = frozenset({"image", "media", "font"})
#: Cloudflare's script that decodes the addresses its email protection hides.
_EMAIL_DECODER = re.compile(r"/cdn-cgi/scripts/[^?#]*email-decode", re.IGNORECASE)
#: The note on a rendered page's `sources` row.
RENDERED_NOTE = "rendered with a headless browser (the page builds its text with JavaScript)"


def needs_rendering(result: FetchResult, page: Page | None) -> bool:
    """Whether a fetched HTML page is an app shell to render: it parsed to
    (almost) no text and links, and its HTML carries scripts — and an app's
    mark (`_APP_SHELL`), unless it has no text at all."""
    if page is None or not result.ok:
        return False
    text = len(page.text.strip())
    if text >= THIN_TEXT or len(page.links) > THIN_LINKS:
        return False
    body = result.content or b""
    if not _SCRIPT.search(body):
        return False
    return text < EMPTY_TEXT or bool(_APP_SHELL.search(body))


#: Social networks' scripts, embeds and CDNs a page may pull in: never
#: loaded either (AGENTS.md: no fetching Instagram, Facebook, LinkedIn, X or
#: TikTok), beyond the hosts `policy.never_fetched` names.
SOCIAL_HOSTS = (
    "facebook.net",
    "fbcdn.net",
    "cdninstagram.com",
    "licdn.com",
    "twitter.com",
    "x.com",
    "twimg.com",
    "tiktok.com",
    "tiktokcdn.com",
    "tiktokcdn-us.com",
    "tiktokv.com",
    "ttwstatic.com",
    "ads-twitter.com",
    "t.co",
    "fbsbx.com",
    "threads.net",
    "threads.com",
)


#: A render showing only this, briefly, is still loading its content.
_LOADING = re.compile(r"\bloading\b|please wait|\bfetching\b|one moment", re.IGNORECASE)
#: A loading notice is the page's state only on a render this short.
LOADING_TEXT = 600


def complete_render(text: str, *, settled: bool, links: int = 0) -> bool:
    """Whether a render's parsed text is the page, not a skeleton. Never
    under `EMPTY_TEXT` characters, nor a short one with a "Loading…" notice.
    A settled render (the network went quiet, or its text stopped changing)
    is the page with `THIN_TEXT` characters or more than `THIN_LINKS` links
    (a short page with its navigation drawn: an events page whose events are
    an embed); an unsettled one only with twice `THIN_TEXT`. A skeleton read
    as the page would retract what earlier runs read there."""
    text = text.strip()
    if len(text) < EMPTY_TEXT:
        return False
    if len(text) < LOADING_TEXT and _LOADING.search(text):
        return False
    if settled:
        return len(text) >= THIN_TEXT or links > THIN_LINKS
    return len(text) >= 2 * THIN_TEXT


def host_refusal(url: str) -> str | None:
    """Why the browser may not make a request for `url` whatever its host's
    addresses, or None."""
    parts = urlsplit(url)
    if parts.scheme in ("data", "blob", "about"):
        return None
    if parts.scheme not in ("http", "https"):
        return f"scheme {parts.scheme or '(none)'}"
    reason = never_fetched(url)
    if reason is not None:
        return reason
    host = (parts.hostname or "").lower().rstrip(".")
    if any(host == social or host.endswith("." + social) for social in SOCIAL_HOSTS):
        return "a social network: never loaded"
    if never_overridden(url):
        return "never read for a society page"
    return None


def request_refusal(url: str, resolve: Resolver = RESOLVE) -> str | None:
    """`host_refusal`, then the public-address check (`address_refusal`)."""
    if urlsplit(url).scheme in ("data", "blob", "about"):
        return None
    return host_refusal(url) or address_refusal(url, resolve)


def blocked_resource(resource_type: str, url: str) -> bool:
    """Whether the browser skips a request outright: an image, media or font,
    Cloudflare's email decoder, or a host `host_refusal` refuses (the proxy
    would refuse it too; this spares the connection)."""
    if resource_type in _SKIPPED_RESOURCES or _EMAIL_DECODER.search(url):
        return True
    return urlsplit(url).scheme in ("http", "https") and host_refusal(url) is not None


@dataclass(frozen=True)
class Rendered:
    """A page as the browser left it."""

    url: str
    final_url: str
    html: str
    rendered_at: datetime
    from_cache: bool = False
    #: The network went quiet before the page was read.
    settled: bool = True
    #: The addresses the page shows that a body the browser received (the
    #: page, a script, its data) wrote in plain text; any other was decoded
    #: by a script and is never read. None: not known (every one dropped).
    plain_emails: frozenset[str] | None = None


@dataclass(frozen=True)
class Browsed:
    """What the browser answers for one page (`render_worker`)."""

    final_url: str
    html: str
    settled: bool = True
    plain_emails: frozenset[str] = frozenset()


class RenderFailed(Exception):
    """One page did not render (it timed out, its browser crashed)."""


class BrowserUnavailable(Exception):
    """No page can render: Playwright or its Chromium is missing."""


#: Renders `url` with the given User-Agent through the proxy at the given
#: address. The default runs `render_worker` in a process of its own; tests
#: pass their own.
Browse = Callable[[str, str, str], Browsed]
WORKER_MODULE = "camsocs_pipeline.sources.websites.render_worker"


def browse_in_subprocess(
    url: str, user_agent: str, proxy: str, *, module: str = WORKER_MODULE
) -> Browsed:
    """`render_worker` for one page, killed after `RENDER_TIMEOUT_SECONDS`
    with its process group (the Playwright driver; the browser it started
    exits when its pipe to the driver closes)."""
    request = json.dumps({"url": url, "user_agent": user_agent, "proxy": proxy})
    process = subprocess.Popen(
        [sys.executable, "-m", module],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    try:
        out, _ = process.communicate(request.encode(), timeout=RENDER_TIMEOUT_SECONDS)
    except subprocess.TimeoutExpired as error:
        _kill_group(process)
        raise RenderFailed(f"timed out after {RENDER_TIMEOUT_SECONDS} s") from error
    finally:
        # Whatever the worker left behind in its group.
        _kill_group(process)
    try:
        answer = json.loads(out or b"{}")
    except ValueError as error:
        raise RenderFailed(f"worker exited {process.returncode} without an answer") from error
    if "html" in answer:
        return Browsed(
            str(answer["final_url"]),
            str(answer["html"]),
            settled=bool(answer.get("settled", True)),
            plain_emails=frozenset(str(e) for e in answer.get("plain_emails") or ()),
        )
    if answer.get("unavailable"):
        raise BrowserUnavailable(answer.get("error") or "no browser")
    raise RenderFailed(answer.get("error") or f"worker exited {process.returncode}")


def _kill_group(process: subprocess.Popen[bytes]) -> None:
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(process.pid, signal.SIGKILL)
    with contextlib.suppress(subprocess.TimeoutExpired):
        process.wait(timeout=5)


class Renderer:
    """Renders app-shell pages, at most `MAX_RENDERS` at once, each in a
    process of its own behind the filtering proxy. Thread-safe."""

    def __init__(
        self,
        *,
        user_agent: str,
        cache_dir: Path | None,
        browse: Browse | None = None,
        resolve: Resolver = RESOLVE,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self.user_agent = user_agent
        self.cache_dir = cache_dir
        self._browse = browse or browse_in_subprocess
        self._resolve = resolve
        self._now = now
        self._slots = threading.BoundedSemaphore(MAX_RENDERS)
        self._lock = threading.Lock()
        self._proxy: FilteringProxy | None = None
        self._unavailable: str | None = None
        self.rendered = 0
        self.failed = 0

    # -- lifecycle -------------------------------------------------------------

    def __enter__(self) -> Renderer:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def close(self) -> None:
        with self._lock:
            if self._proxy is not None:
                self._proxy.close()
                self._proxy = None

    @property
    def unavailable(self) -> str | None:
        """Why no page can be rendered (no Playwright, no Chromium), once known."""
        return self._unavailable

    @property
    def refused_hosts(self) -> dict[str, str]:
        """Hosts the proxy refused the browser, and why."""
        return dict(self._proxy.refused) if self._proxy is not None else {}

    # -- rendering -------------------------------------------------------------

    def render(
        self, url: str, paced: Callable[[], ContextManager[object]] | None = None
    ) -> Rendered | None:
        """`url` rendered, from the cache while fresh; None when the browser
        is unavailable, the page is refused or it fails to render. `paced`:
        the host's turn to hold while the browser visits (`PoliteClient.paced`)."""
        cached = self._cached(url)
        if cached is not None:
            return cached
        if self._unavailable is not None:
            return None
        refused = request_refusal(url, self._resolve)
        if refused is not None:
            logger.info("not rendered: %s (%s)", url, refused)
            return None
        proxy = self._proxy_address()
        with self._slots, paced() if paced is not None else contextlib.nullcontext():
            if self._unavailable is not None:
                return None
            try:
                browsed = self._browse(url, self.user_agent, proxy)
            except BrowserUnavailable as error:
                with self._lock:
                    if self._unavailable is None:
                        self._unavailable = str(error)
                        logger.warning("headless rendering unavailable: %s", error)
                return None
            except Exception as error:
                with self._lock:
                    self.failed += 1
                logger.warning("rendering %s failed: %s", url, error)
                return None
        if host_refusal(browsed.final_url) is not None:
            with self._lock:
                self.failed += 1
            return None
        with self._lock:
            self.rendered += 1
        rendered = Rendered(
            url,
            browsed.final_url,
            browsed.html,
            self._now(),
            settled=browsed.settled,
            plain_emails=browsed.plain_emails,
        )
        self._write_cache(rendered)
        return rendered

    def _proxy_address(self) -> str:
        with self._lock:
            if self._proxy is None:
                self._proxy = FilteringProxy(host_refusal, self._resolve)
            return self._proxy.address

    # -- cache -----------------------------------------------------------------

    def _cache_path(self, url: str) -> Path | None:
        if self.cache_dir is None:
            return None
        host = urlsplit(url).netloc.lower().replace(":", "_") or "_"
        key = hashlib.sha256(url.encode("utf-8")).hexdigest()
        return Path(self.cache_dir) / host / f"{key}.rendered"

    def _cached(self, url: str) -> Rendered | None:
        path = self._cache_path(url)
        if path is None or not path.exists():
            return None
        try:
            data: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
            when = datetime.fromisoformat(str(data["rendered_at"]))
            final_url, html = str(data["final_url"]), str(data["html"])
            settled = bool(data.get("settled", True))
            plain = data.get("plain_emails")
            plain_emails = None if plain is None else frozenset(str(e) for e in plain)
        except (OSError, ValueError, KeyError, TypeError):
            return None
        if when.tzinfo is None or self._now() - when > RENDER_FRESH_FOR:
            return None
        return Rendered(
            url, final_url, html, when, from_cache=True, settled=settled, plain_emails=plain_emails
        )

    def _write_cache(self, rendered: Rendered) -> None:
        path = self._cache_path(rendered.url)
        if path is None:
            return
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_name(f"{path.name}.{threading.get_ident()}.tmp")
            tmp.write_text(
                json.dumps(
                    {
                        "url": rendered.url,
                        "final_url": rendered.final_url,
                        "rendered_at": rendered.rendered_at.isoformat(),
                        "html": rendered.html,
                        "settled": rendered.settled,
                        "plain_emails": (
                            None if rendered.plain_emails is None else sorted(rendered.plain_emails)
                        ),
                    }
                ),
                encoding="utf-8",
            )
            tmp.replace(path)
        except OSError as error:
            logger.warning("could not cache the render of %s: %s", rendered.url, error)


__all__ = [
    "RENDERED_NOTE",
    "Browsed",
    "BrowserUnavailable",
    "RenderFailed",
    "Rendered",
    "Renderer",
    "blocked_resource",
    "complete_render",
    "host_refusal",
    "needs_rendering",
    "request_refusal",
]
