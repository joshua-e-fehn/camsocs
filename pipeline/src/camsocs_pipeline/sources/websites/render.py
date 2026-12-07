"""Rendering a society page that builds its text with JavaScript.

Some society sites are single-page apps (React, Vue, Canva, Notion): the HTML
they serve holds an empty ``<div id="root">`` and scripts, so the parsed page
has no text and no links. Such a page — and only such a page — is opened in
a headless Chromium and its rendered DOM is parsed instead (`needs_rendering`).

The browser only ever opens a page the `PoliteClient` already fetched for the
society purpose (robots.txt, never-fetched hosts and public-address checks
held there). Inside the browser every request is checked again: never-fetched
hosts (social networks), talks.cam / tbc.xyz and non-public addresses are
refused, and images, media and fonts are not loaded. Cookies and storage are
never kept between pages (a fresh context per page), and the client's
User-Agent is sent.

Renders are cached beside the client's copies (``<host>/<sha256(url)>.rendered``)
and reused while fresh, so a weekly run opens each app once.

The browser is optional: without Playwright or its Chromium the renderer
reports itself unavailable once and pages are read as served.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import queue
import re
import threading
from collections.abc import Callable
from concurrent.futures import Future
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from camsocs_pipeline.sources.base import RESOLVE, FetchResult, Resolver, address_refusal
from camsocs_pipeline.sources.policy import never_fetched, never_overridden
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
#: How long a caller waits for its render (pages queue behind each other).
RENDER_WAIT_SECONDS = 180
#: Resource types never loaded: they add nothing to the text.
_SKIPPED_RESOURCES = frozenset({"image", "media", "font"})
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
    "threads.net",
)


def request_refusal(url: str, resolve: Resolver = RESOLVE) -> str | None:
    """Why the browser may not make a request for `url`, or None."""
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
    return address_refusal(url, resolve)


@dataclass(frozen=True)
class Rendered:
    """A page as the browser left it."""

    url: str
    final_url: str
    html: str
    rendered_at: datetime
    from_cache: bool = False


class _Host:
    """Refusals, once per origin (the browser asks for many resources)."""

    def __init__(self, resolve: Resolver) -> None:
        self._resolve = resolve
        self._seen: dict[str, str | None] = {}
        self._lock = threading.Lock()

    def refusal(self, url: str) -> str | None:
        parts = urlsplit(url)
        if parts.scheme not in ("http", "https"):
            return request_refusal(url, self._resolve)
        origin = f"{parts.scheme}://{parts.netloc.lower()}"
        with self._lock:
            if origin in self._seen:
                return self._seen[origin]
        refused = request_refusal(url, self._resolve)
        with self._lock:
            self._seen[origin] = refused
        return refused


#: Opens `url` with the given User-Agent and request filter, returns
#: (final URL, HTML). The default drives Playwright's Chromium; tests pass
#: their own.
Browse = Callable[[str, str, Callable[[str], str | None]], tuple[str, str]]


class Renderer:
    """Renders app-shell pages in one headless Chromium. Thread-safe: every
    render runs on the renderer's own thread (Playwright's sync API is bound
    to the thread that started it), one page at a time."""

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
        self._browse = browse
        self._hosts = _Host(resolve)
        self._now = now
        self._jobs: queue.Queue[tuple[str, Future[tuple[str, str]]] | None] = queue.Queue()
        self._thread: threading.Thread | None = None
        self._start_lock = threading.Lock()
        self._unavailable: str | None = None
        self.rendered = 0
        self.failed = 0

    # -- lifecycle -------------------------------------------------------------

    def __enter__(self) -> Renderer:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def close(self) -> None:
        if self._thread is not None:
            self._jobs.put(None)
            self._thread.join(timeout=30)
            self._thread = None

    @property
    def unavailable(self) -> str | None:
        """Why no page can be rendered (no Playwright, no Chromium), once known."""
        return self._unavailable

    # -- rendering -------------------------------------------------------------

    def render(self, url: str) -> Rendered | None:
        """`url` rendered, from the cache while fresh; None when the browser
        is unavailable, the page is refused or it fails to load."""
        cached = self._cached(url)
        if cached is not None:
            return cached
        refused = self._hosts.refusal(url)
        if refused is not None:
            logger.info("not rendered: %s (%s)", url, refused)
            return None
        future: Future[tuple[str, str]] = Future()
        with self._start_lock:
            # Under the lock that `_drain` holds: a job is never queued after
            # the thread has given up.
            if self._unavailable is not None:
                return None
            if self._thread is None:
                self._thread = threading.Thread(
                    target=self._run, name="camsocs-renderer", daemon=True
                )
                self._thread.start()
            self._jobs.put((url, future))
        try:
            final_url, html = future.result(timeout=RENDER_WAIT_SECONDS)
        except _Unavailable:
            return None
        except Exception as error:
            self.failed += 1
            logger.warning("rendering %s failed: %s", url, error)
            return None
        if self._hosts.refusal(final_url) is not None:
            self.failed += 1
            return None
        self.rendered += 1
        rendered = Rendered(url, final_url, html, self._now())
        self._write_cache(rendered)
        return rendered

    def _run(self) -> None:
        browse = self._browse
        session: _PlaywrightSession | None = None
        if browse is None:
            try:
                session = _PlaywrightSession(self.user_agent)
            except Exception as error:
                first = str(error).splitlines()[0] if str(error) else ""
                self._drain(_Unavailable(f"{type(error).__name__}: {first}"))
                return
            browse = session.browse
        try:
            while (job := self._jobs.get()) is not None:
                url, future = job
                try:
                    future.set_result(browse(url, self.user_agent, self._hosts.refusal))
                except Exception as error:
                    future.set_exception(error)
        finally:
            if session is not None:
                session.close()

    def _drain(self, error: Exception) -> None:
        """Fail every waiting and later render with `error` (the thread ends)."""
        with self._start_lock:
            if self._unavailable is None:
                self._unavailable = str(error)
                logger.warning("headless rendering unavailable: %s", error)
            while True:
                try:
                    job = self._jobs.get_nowait()
                except queue.Empty:
                    break
                if job is not None:
                    job[1].set_exception(error)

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
            when = datetime.fromisoformat(data["rendered_at"])
        except (OSError, ValueError, KeyError):
            return None
        if self._now() - when > RENDER_FRESH_FOR:
            return None
        return Rendered(url, data["final_url"], data["html"], when, from_cache=True)

    def _write_cache(self, rendered: Rendered) -> None:
        path = self._cache_path(rendered.url)
        if path is None:
            return
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".tmp")
            tmp.write_text(
                json.dumps(
                    {
                        "url": rendered.url,
                        "final_url": rendered.final_url,
                        "rendered_at": rendered.rendered_at.isoformat(),
                        "html": rendered.html,
                    }
                ),
                encoding="utf-8",
            )
            tmp.replace(path)
        except OSError as error:
            logger.warning("could not cache the render of %s: %s", rendered.url, error)


class _Unavailable(RuntimeError):
    """Playwright or its Chromium is missing."""


class _PlaywrightSession:
    """One Chromium for the renderer's thread."""

    def __init__(self, user_agent: str) -> None:
        try:
            from playwright.sync_api import sync_playwright
        except ImportError as error:
            raise _Unavailable("Playwright is not installed") from error
        self._playwright = sync_playwright().start()
        try:
            self._browser = self._playwright.chromium.launch(headless=True)
        except Exception:
            self._playwright.stop()
            raise
        self._user_agent = user_agent

    def browse(
        self, url: str, user_agent: str, refusal: Callable[[str], str | None]
    ) -> tuple[str, str]:
        # A fresh context per page: no cookies, storage or service workers
        # carried from one society's site to the next.
        context = self._browser.new_context(
            user_agent=user_agent,
            java_script_enabled=True,
            service_workers="block",
            accept_downloads=False,
        )
        try:
            page = context.new_page()

            def route(request_route: Any) -> None:
                request = request_route.request
                if request.resource_type in _SKIPPED_RESOURCES or refusal(request.url):
                    request_route.abort()
                else:
                    request_route.continue_()

            context.route("**/*", route)
            page.goto(url, wait_until="domcontentloaded", timeout=NAVIGATION_TIMEOUT_MS)
            # A page that keeps polling is read as it stands.
            with contextlib.suppress(Exception):
                page.wait_for_load_state("networkidle", timeout=SETTLE_TIMEOUT_MS)
            return page.url, page.content()
        finally:
            context.close()

    def close(self) -> None:
        try:
            self._browser.close()
        finally:
            self._playwright.stop()


__all__ = [
    "RENDERED_NOTE",
    "Rendered",
    "Renderer",
    "needs_rendering",
    "request_refusal",
]
