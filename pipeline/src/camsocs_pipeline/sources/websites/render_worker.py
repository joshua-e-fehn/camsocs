"""One page rendered in a headless Chromium, in a process of its own
(`render.Renderer` starts it and kills it when its time is up, so a page
whose scripts never stop cannot hold the harvest).

Reads a JSON request on stdin — ``{"url", "user_agent", "proxy"}`` — and
writes one JSON answer on stdout: ``{"final_url", "html"}``, or
``{"error", "unavailable"}`` (``unavailable``: no Playwright or no browser).

Every connection goes through ``proxy`` (`browser_proxy.FilteringProxy`),
loopback included. Images, media and fonts are not loaded, nor Cloudflare's
email-decoding script (AGENTS.md: an obfuscated address is never decoded),
nor any request the browser-side check refuses (`render.host_refusal`).
"""

from __future__ import annotations

import contextlib
import json
import re
import sys
from collections.abc import Iterable, Iterator
from typing import Any

from camsocs_pipeline.sources.websites.render import (
    NAVIGATION_TIMEOUT_MS,
    SETTLE_TIMEOUT_MS,
    blocked_resource,
)

#: Chromium flags: everything through the proxy (loopback too), no WebRTC
#: that could leave around it, no background services.
CHROMIUM_ARGS = [
    "--proxy-bypass-list=<-loopback>",
    "--force-webrtc-ip-handling-policy=disable_non_proxied_udp",
    "--webrtc-ip-handling-policy=disable_non_proxied_udp",
    "--disable-background-networking",
    "--disable-features=DnsOverHttps,PrefetchPrivacyChanges,NetworkPrediction",
]


#: Responses whose bodies are searched for addresses written in plain text,
#: and the most of them read.
_TEXT_RESOURCES = frozenset({"document", "script", "xhr", "fetch"})
MAX_BODY_BYTES = 30 * 1024 * 1024
#: An address, whole: not the tail of a longer local part or the head of a
#: longer domain.
_ADDRESS = r"(?<![a-z0-9._%+-])[a-z0-9][a-z0-9._%+-]{0,63}@[a-z0-9-]+(?:\.[a-z0-9-]+)+"
_EMAIL = re.compile(_ADDRESS.encode(), re.IGNORECASE)
_EMAIL_TEXT = re.compile(_ADDRESS, re.IGNORECASE)


def render(url: str, user_agent: str, proxy: str) -> dict[str, Any]:
    """The answer for one page (module docstring). ``plain_emails``: the
    addresses written in plain text in a body the browser received (the
    page, its scripts, its data); one the page shows that is in none of them
    was decoded by a script and is never read (AGENTS.md). ``settled``: the
    network went quiet before the page was read."""
    try:
        from playwright.sync_api import Error as PlaywrightError
        from playwright.sync_api import sync_playwright
    except ImportError:
        return {"error": "Playwright is not installed", "unavailable": True}
    try:
        manager = sync_playwright()
        playwright = manager.start()
    except Exception as error:
        first = str(error).splitlines()[0] if str(error) else type(error).__name__
        return {"error": f"Playwright did not start: {first}", "unavailable": True}
    try:
        try:
            browser = playwright.chromium.launch(
                headless=True, proxy={"server": proxy}, args=CHROMIUM_ARGS
            )
        except PlaywrightError as error:
            first = str(error).splitlines()[0] if str(error) else type(error).__name__
            return {"error": f"Chromium did not start: {first}", "unavailable": True}
        try:
            return _visit(browser, url, user_agent, PlaywrightError)
        except PlaywrightError as error:
            first = str(error).splitlines()[0] if str(error) else type(error).__name__
            return {"error": first, "unavailable": False}
        finally:
            with contextlib.suppress(Exception):
                browser.close()
    finally:
        with contextlib.suppress(Exception):
            playwright.stop()


#: When the network never goes quiet (a live channel, analytics), how long
#: apart the page's text is read twice: the same text both times is a page
#: that has finished drawing.
STABLE_AFTER_MS = 1_500
#: What a script-decoded address is replaced with in the HTML returned.
WITHHELD = "[email withheld]"


def _visit(browser: Any, url: str, user_agent: str, error_type: type[Exception]) -> dict[str, Any]:
    context = browser.new_context(
        user_agent=user_agent, service_workers="block", accept_downloads=False
    )
    page = context.new_page()
    # Only requests that finished: a streaming or long-poll response (a live
    # channel) never ends, and reading its body would wait forever.
    finished: list[Any] = []

    def route(request_route: Any) -> None:
        request = request_route.request
        if blocked_resource(request.resource_type, request.url):
            request_route.abort()
        else:
            request_route.continue_()

    context.route("**/*", route)
    page.on(
        "requestfinished",
        lambda request: (
            finished.append(request) if request.resource_type in _TEXT_RESOURCES else None
        ),
    )
    page.goto(url, wait_until="domcontentloaded", timeout=NAVIGATION_TIMEOUT_MS)
    settled = True
    try:
        page.wait_for_load_state("networkidle", timeout=SETTLE_TIMEOUT_MS)
    except error_type:
        # The network never went quiet: the page counts as drawn when its
        # text no longer changes.
        before = _text(page)
        page.wait_for_timeout(STABLE_AFTER_MS)
        settled = before is not None and before == _text(page)
    html = page.content()
    plain = plain_addresses(html, _bodies(list(finished)))
    return {
        "final_url": page.url,
        "html": withhold_decoded(html, plain),
        "settled": settled,
        "plain_emails": sorted(plain),
    }


def _text(page: Any) -> str | None:
    try:
        return str(page.inner_text("body", timeout=2_000))
    except Exception:
        return None


def _bodies(requests: list[Any]) -> Iterator[bytes]:
    """The bodies of finished requests, up to `MAX_BODY_BYTES` in all."""
    read = 0
    for request in requests:
        if read > MAX_BODY_BYTES:
            return
        try:
            response = request.response()
            body = response.body() if response is not None else b""
        except Exception:
            continue
        read += len(body)
        yield body


def _addresses(data: bytes) -> set[str]:
    return {match.group(0).decode("ascii", "replace").lower() for match in _EMAIL.finditer(data)}


def plain_addresses(html: str, bodies: Iterable[bytes]) -> set[str]:
    """The addresses `html` shows that one of `bodies` writes in plain text,
    whole (``president@`` inside ``vicepresident@`` is not written), in
    lower case; stops reading bodies once every address is found."""
    shown = _addresses(html.encode("utf-8", "replace"))
    plain: set[str] = set()
    for body in bodies:
        if not shown - plain:
            break
        plain |= shown & _addresses(body)
    return plain


def withhold_decoded(html: str, plain: set[str]) -> str:
    """`html` with every address not in `plain` (one a script decoded)
    replaced by `WITHHELD`: it reaches no parser, prompt or cache."""

    def swap(match: re.Match[str]) -> str:
        return match.group(0) if match.group(0).lower() in plain else WITHHELD

    return _EMAIL_TEXT.sub(swap, html)


def main() -> int:
    request = json.loads(sys.stdin.read())
    answer = render(request["url"], request["user_agent"], request["proxy"])
    sys.stdout.write(json.dumps(answer))
    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
