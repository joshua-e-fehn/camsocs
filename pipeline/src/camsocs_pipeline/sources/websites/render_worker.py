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
import sys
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


def render(url: str, user_agent: str, proxy: str) -> dict[str, Any]:
    try:
        from playwright.sync_api import Error as PlaywrightError
        from playwright.sync_api import sync_playwright
    except ImportError:
        return {"error": "Playwright is not installed", "unavailable": True}
    with sync_playwright() as playwright:
        try:
            browser = playwright.chromium.launch(
                headless=True, proxy={"server": proxy}, args=CHROMIUM_ARGS
            )
        except PlaywrightError as error:
            first = str(error).splitlines()[0] if str(error) else type(error).__name__
            return {"error": f"Chromium did not start: {first}", "unavailable": True}
        try:
            context = browser.new_context(
                user_agent=user_agent,
                service_workers="block",
                accept_downloads=False,
            )
            page = context.new_page()

            def route(request_route: Any) -> None:
                request = request_route.request
                if blocked_resource(request.resource_type, request.url):
                    request_route.abort()
                else:
                    request_route.continue_()

            context.route("**/*", route)
            page.goto(url, wait_until="domcontentloaded", timeout=NAVIGATION_TIMEOUT_MS)
            # A page that keeps polling is read as it stands.
            with contextlib.suppress(PlaywrightError):
                page.wait_for_load_state("networkidle", timeout=SETTLE_TIMEOUT_MS)
            return {"final_url": page.url, "html": page.content()}
        except PlaywrightError as error:
            first = str(error).splitlines()[0] if str(error) else type(error).__name__
            return {"error": first, "unavailable": False}
        finally:
            with contextlib.suppress(Exception):
                browser.close()


def main() -> int:
    request = json.loads(sys.stdin.read())
    answer = render(request["url"], request["user_agent"], request["proxy"])
    sys.stdout.write(json.dumps(answer))
    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
