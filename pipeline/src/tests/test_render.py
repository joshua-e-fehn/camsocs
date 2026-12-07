"""Rendering society pages that build their text with JavaScript
(`sources/websites/render.py`), with a fake browser: no test opens Chromium."""

from __future__ import annotations

import json
import os
import re
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from camsocs_pipeline.sources.base import FetchResult, PoliteClient
from camsocs_pipeline.sources.websites import render as render_module
from camsocs_pipeline.sources.websites.enrich import Enricher, Target, _fetch
from camsocs_pipeline.sources.websites.page import parse_page
from camsocs_pipeline.sources.websites.render import (
    RENDERED_NOTE,
    Browsed,
    BrowserUnavailable,
    Renderer,
    RenderFailed,
    blocked_resource,
    browse_in_subprocess,
    complete_render,
    needs_rendering,
    request_refusal,
)

UA = "camsocs-test/0.1 (+https://example.org/camsocs)"
NOW = datetime(2026, 12, 7, 12, 0, tzinfo=UTC)

SHELL = (
    "<!doctype html><html><head><title>Quokka Society</title>"
    '<script type="module" src="/assets/index.js"></script></head>'
    "<body><noscript>You need to enable JavaScript to run this app.</noscript>"
    '<div id="root"></div></body></html>'
)
APP = (
    "<html><head><title>Quokka Society</title></head><body><main>"
    "<h1>Cambridge University Quokka Society</h1>"
    "<p>We are the Cambridge University Quokka Society. Anyone can join: membership is free "
    "and beginners are always welcome at our weekly socials on Thursdays at 7pm.</p>"
    '<p>Email us at <a href="mailto:hello@quokka.example">hello@quokka.example</a>.</p>'
    '<a href="/join">Join</a> <a href="/events">Events</a></main></body></html>'
)


def public(_host: str, _port: int) -> list[str]:
    return ["93.184.216.34"]


def fetched(html: str, url: str = "https://quokka.example/") -> FetchResult:
    return FetchResult(
        url=url,
        final_url=url,
        outcome="fetched",
        status=200,
        fetched_at=NOW.isoformat(),
        content_type="text/html",
        content=html.encode(),
    )


class FakeBrowser:
    """Answers each page from `pages`. The addresses a page shows count as
    written in plain text unless `decoded` (a script built them)."""

    def __init__(
        self,
        pages: dict[str, str],
        *,
        final: dict[str, str] | None = None,
        decoded: bool = False,
        settled: bool = True,
    ) -> None:
        self.pages = pages
        self.final = final or {}
        self.decoded = decoded
        self.settled = settled
        self.opened: list[str] = []

    def __call__(self, url: str, user_agent: str, proxy: str) -> Browsed:
        assert user_agent == UA
        assert proxy.startswith("http://127.0.0.1:")
        self.opened.append(url)
        if url not in self.pages:
            raise RenderFailed(f"{url} timed out")
        html = self.pages[url]
        shown = frozenset(re.findall(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+", html.lower()))
        return Browsed(
            self.final.get(url, url),
            html,
            settled=self.settled,
            plain_emails=frozenset() if self.decoded else shown,
        )


def renderer(tmp_path: Path, browser: FakeBrowser, now=lambda: NOW) -> Renderer:
    return Renderer(
        user_agent=UA, cache_dir=tmp_path / "cache", browse=browser, resolve=public, now=now
    )


# -- which pages are rendered -------------------------------------------------------------------


def test_an_app_shell_is_rendered_and_a_page_with_text_is_not() -> None:
    url = "https://quokka.example/"
    assert needs_rendering(fetched(SHELL), parse_page(url, SHELL))
    assert not needs_rendering(fetched(APP), parse_page(url, APP))


def test_a_page_with_no_text_and_only_scripts_is_rendered_without_an_apps_mark() -> None:
    html = '<html><body class="loading"><script src="/site.js"></script></body></html>'
    assert needs_rendering(fetched(html), parse_page("https://quokka.example/", html))


def test_a_short_page_is_rendered_only_with_an_apps_mark() -> None:
    # A parked domain: a sentence of its own and a script, no app.
    parked = (
        "<html><body><p>This domain may still be available. Try our brokerage service.</p>"
        '<script src="/ads.js"></script></body></html>'
    )
    assert not needs_rendering(fetched(parked), parse_page("https://quokka.example/", parked))
    # A page without scripts has nothing to render.
    bare = "<html><body></body></html>"
    assert not needs_rendering(fetched(bare), parse_page("https://quokka.example/", bare))


def test_a_failed_fetch_is_never_rendered() -> None:
    result = fetched(SHELL)
    failed = FetchResult(**{**result.__dict__, "outcome": "not_found", "status": 404})
    assert not needs_rendering(failed, parse_page("https://quokka.example/", SHELL))


# -- what the browser may load ----------------------------------------------------------------


def test_the_browser_never_loads_social_networks_talks_or_private_addresses() -> None:
    assert request_refusal("https://www.instagram.com/embed.js", public)
    assert request_refusal("https://connect.facebook.net/en_GB/sdk.js", public)
    assert request_refusal("https://platform.twitter.com/widgets.js", public)
    assert request_refusal("https://www.tiktok.com/embed.js", public)
    assert request_refusal("https://nottwitter.com/x.js", public) is None
    assert request_refusal("https://www.facebook.com/plugins/page.php", public)
    assert request_refusal("https://talks.cam.ac.uk/show/index/1", public)
    assert request_refusal("http://127.0.0.1:8080/", public)
    assert request_refusal("http://10.0.0.5/", public)
    assert request_refusal("https://cdn.example/app.js", lambda _h, _p: ["192.168.1.2"])
    assert request_refusal("ftp://quokka.example/file", public)
    assert request_refusal("https://cdn.example/app.js", public) is None
    assert request_refusal("data:image/png;base64,AAAA", public) is None


# -- the renderer -------------------------------------------------------------------------------


def test_a_render_is_cached_and_reused_while_fresh(tmp_path: Path) -> None:
    browser = FakeBrowser({"https://quokka.example/": APP})
    clock = [NOW]
    with renderer(tmp_path, browser, now=lambda: clock[0]) as r:
        first = r.render("https://quokka.example/")
        again = r.render("https://quokka.example/")
        assert first is not None and again is not None
        assert again.from_cache and again.html == APP
        assert browser.opened == ["https://quokka.example/"]
        clock[0] = NOW + timedelta(days=7)
        assert r.render("https://quokka.example/") is not None
        assert browser.opened == ["https://quokka.example/"] * 2
        assert r.rendered == 2


def test_a_refused_page_is_never_opened(tmp_path: Path) -> None:
    browser = FakeBrowser({})
    with renderer(tmp_path, browser) as r:
        assert r.render("https://www.instagram.com/quokkasoc/") is None
        assert r.render("http://127.0.0.1/") is None
    assert browser.opened == []


def test_a_page_that_fails_to_load_is_read_as_served(tmp_path: Path) -> None:
    with renderer(tmp_path, FakeBrowser({})) as r:
        assert r.render("https://quokka.example/") is None
        assert r.failed == 1
        assert r.unavailable is None


def test_a_render_that_ends_on_a_refused_host_is_dropped(tmp_path: Path) -> None:
    browser = FakeBrowser(
        {"https://quokka.example/": APP},
        final={"https://quokka.example/": "https://www.instagram.com/quokkasoc/"},
    )
    with renderer(tmp_path, browser) as r:
        assert r.render("https://quokka.example/") is None
        assert r.failed == 1


def test_without_a_browser_rendering_is_off_and_never_waits(tmp_path: Path) -> None:
    calls: list[str] = []

    def missing(url: str, _user_agent: str, _proxy: str) -> Browsed:
        calls.append(url)
        raise BrowserUnavailable("Chromium did not start: Executable doesn't exist")

    with Renderer(user_agent=UA, cache_dir=tmp_path, browse=missing, resolve=public) as r:
        assert r.render("https://quokka.example/") is None
        assert r.unavailable is not None and "Chromium" in r.unavailable
        assert r.render("https://quokka.example/other") is None
    assert calls == ["https://quokka.example/"]


def test_a_malformed_cache_entry_is_rendered_again(tmp_path: Path) -> None:
    browser = FakeBrowser({"https://quokka.example/": APP})
    with renderer(tmp_path, browser) as r:
        assert r.render("https://quokka.example/") is not None
        path = r._cache_path("https://quokka.example/")
        assert path is not None
        path.write_text('{"rendered_at": null, "html": 3}')
        assert r.render("https://quokka.example/") is not None
    assert len(browser.opened) == 2


def test_images_fonts_and_cloudflares_email_decoder_are_never_loaded() -> None:
    assert blocked_resource("image", "https://quokka.example/logo.png")
    assert blocked_resource("font", "https://fonts.example/a.woff2")
    assert blocked_resource(
        "script",
        "https://quokka.example/cdn-cgi/scripts/5c5dd728/cloudflare-static/email-decode.min.js",
    )
    assert blocked_resource("script", "https://connect.facebook.net/en_GB/sdk.js")
    assert not blocked_resource("script", "https://quokka.example/assets/index.js")
    assert not blocked_resource("xhr", "https://api.quokka.example/events")


# -- the website reader -------------------------------------------------------------------------


def polite(tmp_path: Path) -> PoliteClient:
    return PoliteClient(
        user_agent=UA,
        cache_dir=tmp_path / "cache",
        min_interval=0.0,
        max_retries=0,
        sleep=lambda _s: None,
    )


def test_an_app_shell_is_read_as_rendered(tmp_path: Path, net) -> None:
    net.get("https://quokka.example/robots.txt").respond(404)
    net.get("https://quokka.example/").respond(200, html=SHELL)
    with renderer(tmp_path, FakeBrowser({"https://quokka.example/": APP})) as r:
        page = _fetch(polite(tmp_path), "home", "https://quokka.example/", renderer=r)
    assert page.rendered
    assert page.page is not None and "Anyone can join" in page.page.text
    assert page.page.url == "https://quokka.example/"
    assert "hello@quokka.example" in page.page.emails


def test_a_page_with_text_is_never_rendered(tmp_path: Path, net) -> None:
    net.get("https://quokka.example/robots.txt").respond(404)
    net.get("https://quokka.example/").respond(200, html=APP)
    browser = FakeBrowser({"https://quokka.example/": APP})
    with renderer(tmp_path, browser) as r:
        page = _fetch(polite(tmp_path), "home", "https://quokka.example/", renderer=r)
    assert not page.rendered
    assert browser.opened == []


def test_a_render_that_leaves_the_site_is_not_read(tmp_path: Path, net) -> None:
    net.get("https://quokka.example/robots.txt").respond(404)
    net.get("https://quokka.example/").respond(200, html=SHELL)
    browser = FakeBrowser(
        {"https://quokka.example/": APP},
        final={"https://quokka.example/": "https://elsewhere.example/"},
    )
    with renderer(tmp_path, browser) as r:
        page = _fetch(polite(tmp_path), "home", "https://quokka.example/", renderer=r)
    assert not page.rendered
    assert page.render_failed and page.page is None


def test_a_shell_that_does_not_render_is_not_read_this_run(tmp_path: Path, net) -> None:
    # Read as served, the empty shell would retract what last week's render
    # read; not read, those readings stand.
    net.get("https://quokka.example/robots.txt").respond(404)
    net.get("https://quokka.example/").respond(200, html=SHELL)
    with renderer(tmp_path, FakeBrowser({})) as r:
        result = Enricher(polite(tmp_path), None, renderer=r).enrich(
            Target(key="org-quokka", name="Quokka Society", website="https://quokka.example/")
        )
    (home,) = result.website
    assert home.fields == []
    assert any("did not render" in note for note in result.notes)
    assert not result.website_dead


def test_rendering_off_reads_the_shell_as_served(tmp_path: Path, net) -> None:
    net.get("https://quokka.example/robots.txt").respond(404)
    net.get("https://quokka.example/").respond(200, html=SHELL)
    page = _fetch(polite(tmp_path), "home", "https://quokka.example/")
    assert page.page is not None and not page.rendered and not page.render_failed


def test_addresses_a_page_hides_are_not_read_off_its_render(tmp_path: Path, net) -> None:
    hidden = SHELL.replace(
        '<div id="root"></div>',
        '<div id="root"></div>'
        '<a href="/cdn-cgi/l/email-protection#1234">[email&#160;protected]</a>',
    )
    net.get("https://quokka.example/robots.txt").respond(404)
    net.get("https://quokka.example/").respond(200, html=hidden)
    with renderer(tmp_path, FakeBrowser({"https://quokka.example/": APP})) as r:
        page = _fetch(polite(tmp_path), "home", "https://quokka.example/", renderer=r)
    assert page.rendered and page.page is not None
    assert page.page.emails == [] and page.page.obfuscated_emails >= 1


def test_a_rendered_site_is_read_and_its_sources_row_says_so(tmp_path: Path, net) -> None:
    net.get("https://quokka.example/robots.txt").respond(404)
    net.get("https://quokka.example/").respond(200, html=SHELL)
    net.get("https://quokka.example/join").respond(200, html=SHELL)
    net.get("https://quokka.example/events").respond(200, html=SHELL)
    browser = FakeBrowser(
        {
            "https://quokka.example/": APP,
            "https://quokka.example/join": APP.replace("weekly socials", "join socials"),
            "https://quokka.example/events": APP.replace("weekly socials", "event socials"),
        }
    )
    with renderer(tmp_path, browser) as r:
        result = Enricher(polite(tmp_path), None, renderer=r).enrich(
            Target(key="org-quokka", name="Quokka Society", website="https://quokka.example/")
        )
    home = result.website[0]
    assert home.fetch is not None and RENDERED_NOTE in (home.fetch.access_note or "")
    assert {field.field for field in home.fields} >= {"website", "email"}
    assert "https://quokka.example/join" in browser.opened


# -- second review (2026-12-07) ------------------------------------------------------------------


def test_a_skeleton_is_not_a_complete_render() -> None:
    article = "We are the Cambridge University Quokka Society. " * 5
    assert complete_render(article, settled=True)
    assert not complete_render("Home About Events Contact", settled=True)
    assert not complete_render("Home About Events Contact " + "Loading events… " * 10, settled=True)
    # Never quiet: a render is the page only with plenty of text.
    assert not complete_render(article[:200], settled=False)
    assert complete_render(article * 2, settled=False)


def test_a_skeleton_render_is_not_read(tmp_path: Path, net) -> None:
    skeleton = (
        "<html><body><nav><a href='/'>Quokka Society</a></nav>"
        "<main><p>Quokka Society</p><p>Loading events, please wait…</p></main></body></html>"
    )
    net.get("https://quokka.example/robots.txt").respond(404)
    net.get("https://quokka.example/").respond(200, html=SHELL)
    with renderer(tmp_path, FakeBrowser({"https://quokka.example/": skeleton})) as r:
        page = _fetch(polite(tmp_path), "home", "https://quokka.example/", renderer=r)
    assert page.render_failed and page.page is None


def test_an_address_a_script_decoded_is_not_read(tmp_path: Path, net) -> None:
    net.get("https://quokka.example/robots.txt").respond(404)
    net.get("https://quokka.example/").respond(200, html=SHELL)
    browser = FakeBrowser({"https://quokka.example/": APP}, decoded=True)
    with renderer(tmp_path, browser) as r:
        page = _fetch(polite(tmp_path), "home", "https://quokka.example/", renderer=r)
    assert page.rendered and page.page is not None
    assert "Anyone can join" in page.page.text
    assert page.page.emails == [] and page.page.main_emails == []


def test_an_address_written_in_plain_text_is_read_and_survives_the_cache(
    tmp_path: Path, net
) -> None:
    net.get("https://quokka.example/robots.txt").respond(404)
    net.get("https://quokka.example/").respond(200, html=SHELL)
    with renderer(tmp_path, FakeBrowser({"https://quokka.example/": APP})) as r:
        _fetch(polite(tmp_path), "home", "https://quokka.example/", renderer=r)
    with renderer(tmp_path, FakeBrowser({})) as again:
        page = _fetch(polite(tmp_path), "home", "https://quokka.example/", renderer=again)
    assert page.rendered and page.page is not None
    assert page.page.emails == ["hello@quokka.example"]


def test_more_social_and_ad_hosts_are_never_loaded() -> None:
    for url in (
        "https://static.ads-twitter.com/uwt.js",
        "https://t.co/i/adsct",
        "https://sf16-website-login.neutral.ttwstatic.com/x.js",
        "https://lf16-tiktok-web.tiktokcdn-us.com/a.js",
        "https://www.threads.com/embed.js",
        "https://www.fbsbx.com/x",
    ):
        assert blocked_resource("script", url), url
        assert request_refusal(url, public), url
    assert request_refusal("https://not-t.co.example/", public) is None


def test_the_browser_visits_in_its_hosts_turn(tmp_path: Path, net) -> None:
    net.get("https://quokka.example/robots.txt").respond(404)
    net.get("https://quokka.example/").respond(200, html="<p>hi</p>")
    sleeps: list[float] = []
    clock = [100.0]

    def sleep(seconds: float) -> None:
        sleeps.append(seconds)
        clock[0] += seconds

    client = PoliteClient(
        user_agent=UA,
        cache_dir=tmp_path / "cache",
        min_interval=3.0,
        max_retries=0,
        sleep=sleep,
        clock=lambda: clock[0],
    )
    client.fetch("https://quokka.example/")
    before = len(sleeps)
    with client.paced("https://quokka.example/other"):
        pass
    assert sleeps[before:] == [pytest.approx(3.0)]


def _worker(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str, body: str) -> str:
    (tmp_path / f"{name}.py").write_text(body)
    monkeypatch.setenv("PYTHONPATH", f"{tmp_path}:{os.environ.get('PYTHONPATH', '')}")
    return name


def test_a_worker_answer_is_read(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    module = _worker(
        tmp_path,
        monkeypatch,
        "fake_worker_ok",
        "import json, sys\njson.loads(sys.stdin.read())\n"
        "print(json.dumps({'final_url': 'https://quokka.example/', 'html': '<p>x</p>', "
        "'settled': False, 'plain_emails': ['a@quokka.example']}))\n",
    )
    browsed = browse_in_subprocess(
        "https://quokka.example/", UA, "http://127.0.0.1:1", module=module
    )
    assert browsed.html == "<p>x</p>" and not browsed.settled
    assert browsed.plain_emails == frozenset({"a@quokka.example"})


def test_a_worker_without_a_browser_makes_rendering_unavailable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    module = _worker(
        tmp_path,
        monkeypatch,
        "fake_worker_missing",
        "import json\nprint(json.dumps({'error': 'no Chromium', 'unavailable': True}))\n",
    )
    with pytest.raises(BrowserUnavailable):
        browse_in_subprocess("https://quokka.example/", UA, "http://127.0.0.1:1", module=module)


def test_a_worker_that_hangs_is_killed_with_its_children(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    marker = tmp_path / "child.pid"
    module = _worker(
        tmp_path,
        monkeypatch,
        "fake_worker_hang",
        "import subprocess, sys, time\n"
        "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
        f"open({str(marker)!r}, 'w').write(str(child.pid))\n"
        "time.sleep(60)\n",
    )
    monkeypatch.setattr(render_module, "RENDER_TIMEOUT_SECONDS", 2)
    started = time.monotonic()
    with pytest.raises(RenderFailed, match="timed out"):
        browse_in_subprocess("https://quokka.example/", UA, "http://127.0.0.1:1", module=module)
    assert time.monotonic() - started < 15
    child = int(marker.read_text())
    for _ in range(50):
        try:
            os.kill(child, 0)
        except ProcessLookupError:
            break
        time.sleep(0.1)
    else:
        pytest.fail("the worker's child outlived it")


def test_only_addresses_written_in_plain_text_somewhere_count_as_plain() -> None:
    from camsocs_pipeline.sources.websites.render_worker import plain_addresses

    html = (
        '<a href="mailto:Hello@Quokka.example">Hello@Quokka.example</a>'
        "<p>secretary@quokka.example</p>"
    )
    bundle = b'const contact = "hello@quokka.example";'
    decoded = b'const c = "elpmaxe.akkouq@yraterces".split("").reverse().join("");'
    assert plain_addresses(html, [bundle, decoded]) == {"hello@quokka.example"}
    assert plain_addresses(html, []) == set()
    assert plain_addresses("<p>no address</p>", [bundle]) == set()


# -- verification of the second review (2026-12-07) ------------------------------------------------


def test_a_short_settled_page_with_its_navigation_drawn_is_complete() -> None:
    events = "Upcoming Events. Browse and register for our community events. Contact us."
    assert complete_render(events, settled=True, links=24)
    assert not complete_render(events, settled=False, links=24)
    assert not complete_render("Menu", settled=True, links=24)
    assert not complete_render("Loading… Home About Events Join", settled=True, links=24)


def test_an_address_inside_a_longer_one_is_not_written_in_plain_text() -> None:
    from camsocs_pipeline.sources.websites.render_worker import plain_addresses

    html = "<p>president@soc.example vicepresident@soc.example info@soc.org</p>"
    bundle = b'["vicepresident@soc.example", "info@soc.org.uk"]'
    assert plain_addresses(html, [bundle]) == {"vicepresident@soc.example"}


def test_a_decoded_address_is_withheld_from_the_rendered_html() -> None:
    from camsocs_pipeline.sources.websites.render_worker import WITHHELD, withhold_decoded

    html = "<p>Write to hello@soc.example or President@Soc.example</p>"
    out = withhold_decoded(html, {"hello@soc.example"})
    assert "hello@soc.example" in out and "president@" not in out.lower()
    assert WITHHELD in out


def test_a_decoded_address_reaches_neither_the_text_nor_the_structured_data(
    tmp_path: Path, net
) -> None:
    app = APP.replace(
        "</main>",
        "<p>Treasurer: treasurer@quokka.example</p></main>"
        '<script type="application/ld+json">{"@context": "https://schema.org", '
        '"@type": "Organization", "name": "Quokka Society", '
        '"email": "mailto:president@quokka.example"}</script>',
    )
    net.get("https://quokka.example/robots.txt").respond(404)
    net.get("https://quokka.example/").respond(200, html=SHELL)
    with renderer(tmp_path, FakeBrowser({"https://quokka.example/": app}, decoded=True)) as r:
        page = _fetch(polite(tmp_path), "home", "https://quokka.example/", renderer=r)
    assert page.rendered and page.page is not None
    assert "@quokka.example" not in page.page.text
    assert "president@" not in json.dumps(page.page.structured)
