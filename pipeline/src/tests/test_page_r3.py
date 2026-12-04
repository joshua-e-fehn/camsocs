"""Page parsing rules added after the 2026-12-04 harvest's misses: links a
builder draws without <a>, calendar subscriptions, escaped JSON hrefs, a
card grid of <article>s, plugin forms, and JSON served as a page."""

from __future__ import annotations

from pathlib import Path

import httpx
import respx

from camsocs_pipeline.sources.base import FetchResult, PoliteClient
from camsocs_pipeline.sources.websites.enrich import _fetch
from camsocs_pipeline.sources.websites.links import feed_of
from camsocs_pipeline.sources.websites.page import parse_page

HOME = "https://club.example.org/"


def test_a_clickable_card_or_panel_is_a_link_but_a_share_button_is_not() -> None:
    page = parse_page(
        HOME,
        '<html><body><div class="panel clickable" data-url="/membership">Membership</div>'
        '<div class="share" data-url="https://club.example.org/">Share</div>'
        '<span role="link" data-href="/events">Events</span></body></html>',
    )
    urls = [link.url for link in page.links]
    assert f"{HOME}membership" in urls
    assert f"{HOME}events" in urls
    assert HOME not in urls


def test_a_webcal_link_is_kept_for_the_feed_reader() -> None:
    page = parse_page(
        HOME,
        '<html><body><a href="webcal://club.example.org/events.ics">Subscribe</a></body></html>',
    )
    (link,) = page.links
    assert link.url == "webcal://club.example.org/events.ics"
    assert feed_of(link.url).value == "https://club.example.org/events.ics"


def test_an_href_of_escaped_json_is_no_link() -> None:
    page = parse_page(
        HOME, '<html><body><a href="\\&quot;https://x.org/a\\&quot;">x</a></body></html>'
    )
    assert page.links == []


def test_a_grid_of_articles_is_read_as_the_page_not_its_first_card() -> None:
    card = "A card about one event with enough words to count as text. " * 3
    page = parse_page(
        HOME,
        f"<html><body><p>Training is on Tuesdays at 7pm.</p><article>{card}</article>"
        f"<article>{card}</article></body></html>",
    )
    assert "Training is on Tuesdays" in page.text


def test_a_contact_plugin_form_with_only_a_text_area_is_a_message_form() -> None:
    page = parse_page(
        HOME,
        '<html><body><form class="wpcf7-form"><textarea name="your-message"></textarea>'
        "<button>Send</button></form></body></html>",
    )
    assert page.message_form
    # Without a plugin's mark, a lone text area is no message form.
    page = parse_page(
        HOME, "<html><body><form><textarea name='notes'></textarea></form></body></html>"
    )
    assert not page.message_form


def test_a_wix_sites_routes_are_links_without_text() -> None:
    html = (
        '<html><head><meta name="generator" content="Wix.com Website Builder"></head><body>'
        '<script>{"pageUriSEO":"join-us"},{"pageUriSEO":"about"}</script>'
        '<a href="https://club.example.org/about">About</a></body></html>'
    )
    page = parse_page(HOME, html)
    assert page.platform == "wix"
    joins = [link for link in page.links if link.url.endswith("/join-us")]
    assert joins and joins[0].text == "" and joins[0].region == "main"
    assert sum(link.url.endswith("/about") for link in page.links) == 1


def test_a_page_served_as_json_is_asked_for_again_as_html(
    tmp_path: Path, net: respx.MockRouter
) -> None:
    site = "https://json.example.org"
    net.get(f"{site}/robots.txt").respond(404)
    route = net.get(f"{site}/")
    route.side_effect = [
        httpx.Response(200, text='{"html": "<p>x</p>"}', headers={"content-type": "text/html"}),
        httpx.Response(
            200,
            text="<html><body><p>The Json Society meets weekly.</p>"
            '<a href="mailto:hello@json.example.org">Email</a></body></html>',
            headers={"content-type": "text/html"},
        ),
    ]
    client = PoliteClient(
        user_agent="camsocs-test/0.1 (+https://example.org/camsocs)",
        cache_dir=tmp_path / "cache",
        min_interval=0.0,
        max_retries=0,
        sleep=lambda _s: None,
    )
    with client:
        fetched = _fetch(client, "home", f"{site}/")
    assert fetched.page is not None and "meets weekly" in fetched.page.text
    assert route.call_count == 2
    assert "text/html" in route.calls[0].request.headers["accept"]
    assert "json" not in route.calls[0].request.headers["accept"]


def test_an_address_the_page_gives_as_the_societys_is_attributed() -> None:
    page = parse_page(
        HOME,
        "<html><body><main><p>Get in touch by emailing the society at "
        "camsocsoc@gmail.com with any questions.</p>"
        '<a href="mailto:cu.build.ai@gmail.com">Email the club</a>'
        '<a href="mailto:ab123@cam.ac.uk">Alex</a></main></body></html>',
    )
    assert page.attributed_emails == ["cu.build.ai@gmail.com", "camsocsoc@gmail.com"]


def test_a_lone_article_holding_little_of_the_page_is_not_the_page() -> None:
    welcome = "Welcome to the Spanish Society. We hold weekly socials and talks. " * 8
    post = "A past talk by a visiting speaker about politics and history. " * 2
    page = parse_page(
        HOME,
        f"<html><body><section><p>{welcome}</p></section><article>{post}</article></body></html>",
    )
    assert "weekly socials" in page.text
    # An article that is the page's content is still read alone.
    page = parse_page(
        HOME, f"<html><body><div>Menu</div><article><p>{welcome}</p></article></body></html>"
    )
    assert page.text.startswith("Welcome")


def test_a_faq_pages_message_form_is_the_contact_form() -> None:
    from camsocs_pipeline.sources.websites.enrich import _contact_form
    from camsocs_pipeline.sources.websites.site import Fetched

    def fetched(kind: str, url: str, html: str) -> Fetched:
        result = FetchResult(
            url=url,
            final_url=url,
            outcome="fetched",
            status=200,
            fetched_at="2026-12-04T00:00:00+00:00",
            content=html.encode(),
            content_type="text/html",
        )
        return Fetched(kind, result, parse_page(url, html))

    form = (
        "<html><body><h2>Any other questions?</h2><form><input type='email' name='email'>"
        "<textarea name='message'></textarea></form></body></html>"
    )
    pages = [
        fetched("home", HOME, "<html><body><p>Welcome.</p></body></html>"),
        fetched("faq", f"{HOME}faq", form),
    ]
    assert _contact_form(pages, sub_page=False) == (f"{HOME}faq", f"{HOME}faq")
