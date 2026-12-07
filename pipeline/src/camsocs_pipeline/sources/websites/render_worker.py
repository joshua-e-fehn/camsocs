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
_EMAIL = re.compile(rb"[a-z0-9][a-z0-9._%+-]{0,63}@[a-z0-9-]+(?:\.[a-z0-9-]+)+", re.IGNORECASE)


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


def _visit(browser: Any, url: str, user_agent: str, error_type: type[Exception]) -> dict[str, Any]:
    context = browser.new_context(
        user_agent=user_agent, service_workers="block", accept_downloads=False
    )
    page = context.new_page()
    responses: list[Any] = []

    def route(request_route: Any) -> None:
        request = request_route.request
        if blocked_resource(request.resource_type, request.url):
            request_route.abort()
        else:
            request_route.continue_()

    context.route("**/*", route)
    page.on(
        "response",
        lambda response: (
            responses.append(response)
            if response.request.resource_type in _TEXT_RESOURCES
            else None
        ),
    )
    page.goto(url, wait_until="domcontentloaded", timeout=NAVIGATION_TIMEOUT_MS)
    settled = True
    try:
        page.wait_for_load_state("networkidle", timeout=SETTLE_TIMEOUT_MS)
    except error_type:
        settled = False  # a page that keeps polling is read as it stands
    html = page.content()
    return {
        "final_url": page.url,
        "html": html,
        "settled": settled,
        "plain_emails": sorted(plain_addresses(html, _bodies(responses))),
    }


def _bodies(responses: list[Any]) -> Iterator[bytes]:
    """The bodies the browser received, up to `MAX_BODY_BYTES` in all."""
    read = 0
    for response in responses:
        if read > MAX_BODY_BYTES:
            return
        try:
            body = response.body()
        except Exception:
            continue
        read += len(body)
        yield body


def plain_addresses(html: str, bodies: Iterable[bytes]) -> set[str]:
    """The addresses `html` shows that one of `bodies` writes in plain text
    (lower case); stops reading bodies once every address is found."""
    shown = {match.group(0).decode("ascii").lower() for match in _EMAIL.finditer(html.encode())}
    plain: set[str] = set()
    for body in bodies:
        if not shown - plain:
            break
        lowered = body.lower()
        plain |= {address for address in shown - plain if address.encode() in lowered}
    return plain


def main() -> int:
    request = json.loads(sys.stdin.read())
    answer = render(request["url"], request["user_agent"], request["proxy"])
    sys.stdout.write(json.dumps(answer))
    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
