"""Deterministic reading of society sites: page text, links, emails,
platform, page discovery, Linktree.

Fixtures (``fixtures/websites/``) are real pages recorded 2026-10-07 with
the polite client — a WordPress site (CUATS), a Squarespace site (Catz JCR)
and a Wix site (CUAC) — trimmed (scripts other than JSON-LD, styles and
inline SVG dropped) and with every committee member's name replaced by a
placeholder ("Sam Sample", "Alex Example"): fixtures carry no personal data.
The Linktree page is synthetic: Linktree's robots.txt answers our
User-Agent with 403, so its pages are never fetched (source-research §13).
"""

from __future__ import annotations

from pathlib import Path

import pytest

from camsocs_pipeline.sources.links import classify_email, name_tokens, social_link
from camsocs_pipeline.sources.websites.discover import choose_pages, choose_second_hop, in_scope
from camsocs_pipeline.sources.websites.links import feed_of, is_join_link, mailing_list_of
from camsocs_pipeline.sources.websites.linktree import linktree_links
from camsocs_pipeline.sources.websites.page import Link, detect_platform, parse_page

FIXTURES = Path(__file__).parent / "fixtures" / "websites"


def fixture(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


# --- recorded pages -------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "url", "platform"),
    [
        ("cuats_wordpress.html", "https://www.cuats.co.uk/", "wordpress"),
        ("catzjcr_squarespace.html", "https://www.catzjcr.com/", "squarespace"),
        ("cuac_wix.html", "https://www.cuac.org.uk/", "wix"),
    ],
)
def test_platform_is_detected_on_recorded_sites(name: str, url: str, platform: str) -> None:
    assert parse_page(url, fixture(name)).platform == platform


def test_wordpress_page_text_keeps_sentences_and_drops_navigation() -> None:
    page = parse_page("https://www.cuats.co.uk/", fixture("cuats_wordpress.html"))
    assert "is the first student society in Cambridge to promote the understanding" in page.text
    # Inline markup stays inside its sentence, with no stray spaces.
    assert "research in quant finance, and industry experts" in page.text
    assert page.title.startswith("Cambridge University Algorithmic Trading Society")
    # mailto: links as written on the site: "Name <address/>", a trailing slash.
    assert page.emails == [
        "president@cuats.co.uk",
        "vice-president@cuats.co.uk",
        "secretary@cuats.co.uk",
        "treasurer@cuats.co.uk",
    ]
    assert {link.region for link in page.links} >= {"main"}


def test_discovery_picks_one_page_per_kind_inside_the_site() -> None:
    page = parse_page("https://www.catzjcr.com/", fixture("catzjcr_squarespace.html"))
    chosen = choose_pages(page.url, page.links)
    assert chosen["committee"] == "https://www.catzjcr.com/committee"
    assert chosen["contact"] == "https://www.catzjcr.com/contact"
    assert all(url.startswith("https://www.catzjcr.com/") for url in chosen.values())
    assert len(set(chosen.values())) == len(chosen)
    assert choose_pages(page.url, page.links, nofollow=True) == {}


def test_discovery_reads_the_pages_that_hold_membership_access_and_novice_facts() -> None:
    home = "https://cuxc.org.uk/"
    links = [
        Link(f"{home}{path}", text, "nav")
        for path, text in [
            ("join", "Join"),
            ("membership/fees", "Fees"),
            ("faq", "FAQ"),
            ("novices", "Learn to row"),
            ("welfare/disabilities", "Disabilities"),
            ("kit-and-stash", "Kit"),
            ("mailing-lists", "Mailing lists"),
            ("events", "Events"),
            ("whats-on", "What's on"),
            ("feedback", "Anonymous feedback"),
        ]
    ]
    chosen = choose_pages(home, links)
    assert chosen["join"] == f"{home}join"
    assert chosen["membership"] == f"{home}membership/fees"
    assert chosen["faq"] == f"{home}faq"
    assert chosen["novices"] == f"{home}novices"
    assert chosen["access"] == f"{home}welfare/disabilities"
    assert chosen["kit"] == f"{home}kit-and-stash"
    assert chosen["lists"] == f"{home}mailing-lists"
    # Two kinds that match one kind of page each read their own.
    assert {chosen["events"], chosen["termcard"]} == {f"{home}events", f"{home}whats-on"}
    # "feedback" is a page, not a feed.
    assert chosen["feedback"] == f"{home}feedback"


def test_discovery_prefers_a_current_page_to_an_alumni_one() -> None:
    home = "https://cuxc.org.uk/"
    links = [Link(f"{home}alumni/join", "Join", "nav"), Link(f"{home}join/", "Sign up", "main")]
    assert choose_pages(home, links)["join"] == f"{home}join"


def test_the_second_hop_looks_one_link_further_for_kinds_not_found() -> None:
    home = "https://cuxc.org.uk/"
    further = [
        Link(f"{home}join/mailing-lists", "Mailing lists", "main"),
        Link(f"{home}join", "Join", "nav"),
        Link(f"{home}about/faqs", "FAQs", "main"),
    ]
    more = choose_second_hop(
        home, further, found={"home", "about", "join", "faq"}, read={f"{home}join"}
    )
    assert more == {"lists": f"{home}join/mailing-lists"}


def test_a_home_page_file_name_is_not_a_sub_site() -> None:
    assert in_scope("https://cadenza.com/contact", "https://www.cadenza.com/home")
    assert in_scope("https://x.soc.srcf.net/about/", "https://x.soc.srcf.net/index.html/")
    assert in_scope(
        "https://sites.google.com/cam.ac.uk/girton-mcr/events",
        "https://sites.google.com/cam.ac.uk/girton-mcr/home",
    )
    assert not in_scope(
        "https://sites.google.com/cam.ac.uk/other/events",
        "https://sites.google.com/cam.ac.uk/girton-mcr/home",
    )
    assert in_scope("https://thejcr.co.uk/get-involved/feedback", "https://thejcr.co.uk/")
    assert not in_scope("https://thejcr.co.uk/feed/", "https://thejcr.co.uk/")


def test_discovery_stays_under_a_sub_page_site() -> None:
    home = "https://www.phy.cam.ac.uk/students/physoc"
    assert in_scope("https://www.phy.cam.ac.uk/students/physoc/committee", home)
    assert not in_scope("https://www.phy.cam.ac.uk/about", home)
    assert not in_scope("https://www.phy.cam.ac.uk/students/physoc/login", home)
    assert not in_scope("https://www.phy.cam.ac.uk/students/physoc/termcard.pdf", home)


# --- emails --------------------------------------------------------------------------------


def test_obfuscated_emails_are_never_decoded() -> None:
    html = """<html><body><main>
      <p>Write to <a href="/cdn-cgi/l/email-protection#6800071d1b0d">[email&#160;protected]</a>
      or <span class="__cf_email__" data-cfemail="6800071d1b0d">[email protected]</span>.</p>
      <p>Or president [at] example [dot] org.</p>
      <p><a href="mailto:Secretary@Example.org?subject=Hi">email us</a></p>
    </main></body></html>"""
    page = parse_page("https://example.org/", html)
    assert page.emails == ["secretary@example.org"]
    assert page.obfuscated_emails == 2


@pytest.mark.parametrize(
    ("email", "kind", "role"),
    [
        ("president@cuats.co.uk", "role", "president"),
        ("vicepresident@cambridgeacs.org", "role", "other"),
        ("caribbeanofficer@cambridgeacs.org", "role", "other"),
        ("sponsorship@cuxyz.org", "role", "sponsorship"),
        ("info@cuxyz.org", "general", None),
        ("cuxyz@cambridgesu.co.uk", "general", None),
        ("stcatharinesjcr@gmail.com", "general", None),
        ("ab123@cam.ac.uk", "personal", None),
        ("ab123@jesus.cam.ac.uk", "personal", None),
        ("ab123@srcf.net", "personal", None),
        ("jane.smith@gmail.com", "unknown", None),
        ("jane@cuxyz.org", "unknown", None),
        ("chess@cambridgesu.co.uk", "general", None),
        ("support@sport.cam.ac.uk", "unknown", None),
    ],
)
def test_emails_are_role_or_general_never_personal(email: str, kind: str, role: str | None) -> None:
    words = name_tokens("Cambridge University XYZ Society", "St Catharine's JCR", "CUXYZ")
    reading = classify_email(email, words, site_host="cuxyz.org")
    assert (reading.kind, reading.role) == (kind, role)
    assert reading.kept == (kind in ("role", "general"))


# --- links ---------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("url", "platform", "handle"),
    [
        ("https://www.instagram.com/catz.jcr/", "instagram", "catz.jcr"),
        ("https://www.facebook.com/groups/795160471728479/", "facebook_group", None),
        ("https://twitter.com/stcatharinesjcr", "x", "stcatharinesjcr"),
        ("https://www.linkedin.com/company/cuats/", "linkedin", None),
        ("https://www.youtube.com/@cucats", "youtube", "cucats"),
        ("https://linktr.ee/cuwes", "linktree", "cuwes"),
    ],
)
def test_social_profiles_are_recognised(url: str, platform: str, handle: str | None) -> None:
    social = social_link(url)
    assert social is not None
    assert (social["platform"], social.get("handle")) == (platform, handle)


@pytest.mark.parametrize(
    "url",
    [
        "https://www.linkedin.com/in/jane-smith",
        "https://www.facebook.com/sharer/sharer.php?u=x",
        "https://twitter.com/intent/tweet?text=x",
        "https://www.instagram.com/p/Cx123/",
        "https://www.youtube.com/watch?v=abc",
    ],
)
def test_people_and_share_buttons_are_not_socials(url: str) -> None:
    assert social_link(url) is None


def test_feeds_and_mailing_lists() -> None:
    assert feed_of("webcal://example.org/cal.ics").kind == "ics_urls"
    google = feed_of(
        "https://calendar.google.com/calendar/embed?src=abc%40group.calendar.google.com"
    )
    assert (google.kind, google.value) == ("google_calendar_ids", "abc@group.calendar.google.com")
    assert feed_of("https://lu.ma/cue").value == "cue"
    assert feed_of("https://lu.ma/abcd1234") is None  # a single event
    assert feed_of("https://talks.cam.ac.uk/show/index/12345").value == "12345"
    assert feed_of("https://www.camdram.net/societies/cuadc").kind == "camdram_slug"
    assert feed_of("https://fixr.co/organiser/cuxyz?x=1").value == "https://fixr.co/organiser/cuxyz"
    value, sympa = mailing_list_of("https://lists.cam.ac.uk/sympa/subscribe/soc-cuxyz")
    assert value["platform"] == "sympa" and sympa == "soc-cuxyz"
    assert is_join_link("https://forms.gle/abc", "Membership form")
    assert not is_join_link("https://forms.gle/abc", "Feedback")


def test_platform_from_host_and_markers() -> None:
    assert detect_platform("https://sites.google.com/view/x", "") == "google_sites"
    assert detect_platform("https://x.org/", '<div id="root"></div>') == "spa"
    assert detect_platform("https://x.org/", "<html></html>") is None


def test_linktree_links_come_from_next_data() -> None:
    links = linktree_links(fixture("linktree_synthetic.html"))
    assert [link.url for link in links][:2] == [
        "https://forms.gle/AbCdEfGh123",
        "https://www.cuexamplesoc.org/",
    ]
    assert "https://www.instagram.com/cuexamplesoc/" in {link.url for link in links}


def test_google_sites_click_through_links_are_read_as_their_target() -> None:
    # Google Sites wraps every outbound link in google.com/url?q=…
    html = (
        "<html><body><main><p>Cambridge Romanian Society</p>"
        '<a href="https://www.google.com/url?q=https%3A%2F%2Fwww.facebook.com%2F'
        'CambridgeRomanianSociety%2F&amp;sa=D&amp;sntz=1&amp;usg=AOvVaw2">Facebook</a>'
        '<a href="https://www.google.com/url?q=javascript%3Aalert(1)&amp;sa=D">odd</a>'
        "</main></body></html>"
    )
    page = parse_page("https://sites.google.com/view/cam-rosoc/home", html)
    urls = [link.url for link in page.links]
    assert "https://www.facebook.com/CambridgeRomanianSociety/" in urls
    # A wrapper around something that is not a web link stays the wrapper.
    assert any(url.startswith("https://www.google.com/url?q=javascript") for url in urls)


def test_chat_invites_are_told_from_other_chat_links() -> None:
    from camsocs_pipeline.sources.websites.links import chat_invite

    assert chat_invite("https://chat.whatsapp.com/AbCdEf123") == "whatsapp"
    assert chat_invite("https://whatsapp.com/channel/0029VaX") == "whatsapp"
    assert chat_invite("https://discord.gg/abc123") == "discord"
    assert chat_invite("https://discord.com/invite/abc123") == "discord"
    assert chat_invite("https://t.me/cuchess") == "telegram"
    assert chat_invite("https://join.slack.com/t/cusoc/shared_invite/zt-1") == "slack"
    assert chat_invite("https://groupme.com/join_group/123/abc") == "groupme"
    # One person's phone, a server's channel page, a platform's home: no invite.
    assert chat_invite("https://wa.me/447700900123") is None
    assert chat_invite("https://discord.com/channels/123/456") is None
    assert chat_invite("https://discord.com/") is None
    assert chat_invite("https://t.me/share/url?url=x") is None


def test_contact_form_links_must_say_contact() -> None:
    from camsocs_pipeline.sources.websites.links import is_contact_form_link, is_form_service

    form = "https://docs.google.com/forms/d/e/1FAIpQLSf/viewform"
    assert is_form_service(form) and is_form_service("https://forms.gle/abc")
    assert not is_form_service("https://docs.google.com/document/d/1/edit")
    assert is_contact_form_link(form, "Contact us")
    assert is_contact_form_link("https://forms.gle/abc", "Get in touch")
    assert is_contact_form_link("https://tally.so/r/abc", "Enquiries")
    # A membership or sign-up form is no contact form.
    assert not is_contact_form_link(form, "Join the society")
    assert not is_contact_form_link("https://www.cuchess.org/contact", "Contact us")


def test_message_forms_are_told_from_comment_search_and_newsletter_forms() -> None:
    def form(markup: str) -> bool:
        return parse_page(
            "https://soc.example/", f"<html><body>{markup}</body></html>"
        ).message_form

    assert form(
        '<form class="wpcf7-form" action="/contact/"><input type="text" name="your-name">'
        '<input type="email" name="your-email"><textarea name="your-message"></textarea></form>'
    )
    # WordPress comments, a newsletter box, a search box, a log-in form.
    assert not form(
        '<form id="commentform" action="/wp-comments-post.php"><input type="text" name="author">'
        '<textarea id="comment"></textarea></form>'
    )
    assert not form('<form class="newsletter"><input type="email"><textarea></textarea></form>')
    assert not form('<form role="search"><input type="text" name="s"></form>')
    assert not form('<form><input type="text"><input type="password"><textarea></textarea></form>')
    # A text area alone (no field to say who writes) is no message form.
    assert not form("<form><textarea></textarea></form>")
    page = parse_page(
        "https://soc.example/contact",
        '<html><body><iframe src="https://docs.google.com/forms/d/e/1/viewform?embedded=true">'
        "</iframe></body></html>",
    )
    assert page.embedded_forms == ["https://docs.google.com/forms/d/e/1/viewform?embedded=true"]


def test_logo_candidates_rank_json_ld_then_header_and_skip_others_marks() -> None:
    html_text = (
        '<html><head><script type="application/ld+json">'
        '{"@context":"https://schema.org","@type":"SportsOrganization",'
        '"logo":{"@type":"ImageObject","url":"https://club.example/ld-logo.png"}}'
        "</script></head><body>"
        '<header><div class="site-logo"><img src="/head.png"></div>'
        '<img src="/svg-logo.svg" class="logo"><img src="data:image/png;base64,AA" class="logo">'
        '<a href="https://instagram.com/x"><img src="/instagram-logo.png"></a></header>'
        '<main><p>Hello</p><img src="/photo.jpg"><img src="/body-logo.png" alt="Club logo"></main>'
        '<footer><img src="/foot-logo.png" class="logo"></footer></body></html>'
    )
    page = parse_page("https://club.example/", html_text)
    assert page.logo_candidates == [
        "https://club.example/ld-logo.png",
        "https://club.example/head.png",
        "https://club.example/body-logo.png",
    ]


def test_logo_candidates_unwrap_wix_sizes_and_skip_icons_and_college_logos() -> None:
    html_text = (
        '<html><body><header class="site-header">'
        '<img src="https://www.sel.cam.ac.uk/files/logo4.png" class="logo">'
        '<img src="/favicon.ico" class="logo">'
        '<img class="logo" src="https://static.wixstatic.com/media/ab12~mv2.png/v1/fill/'
        'w_50,h_59,al_c/club%20logo.png">'
        "</header><main>Hi</main></body></html>"
    )
    page = parse_page("https://club.example/", html_text)
    assert page.logo_candidates == [
        "https://static.wixstatic.com/media/ab12~mv2.png",
        "https://static.wixstatic.com/media/ab12~mv2.png/v1/fill/w_50,h_59,al_c/club%20logo.png",
    ]


def test_logo_candidates_keep_builder_cdn_logos_and_lazy_sources() -> None:
    page = parse_page(
        "https://club.example/",
        "<html><body><header>"
        '<img class="custom-logo" src="https://images.squarespace-cdn.com/content/v1/a/logo.png">'
        '<img class="custom-logo" src="data:image/svg+xml,%3Csvg%3E" '
        'data-lazy-src="/wp-content/uploads/club-logo.png">'
        "</header><main>Hi</main></body></html>",
    )
    assert page.logo_candidates == [
        "https://images.squarespace-cdn.com/content/v1/a/logo.png",
        "https://club.example/wp-content/uploads/club-logo.png",
    ]


def test_logo_candidates_skip_sponsor_grids_crest_alts_and_bad_urls() -> None:
    page = parse_page(
        "https://club.example/",
        "<html><body><main><h2>Our sponsors</h2>"
        '<div class="logo-grid"><img src="/img/janestreet.png"></div>'
        '<div class="sponsor-logos"><img src="/img/b.png" alt="Bank logo"></div>'
        '<img class="logo" src="/img/shield.png" alt="University of Cambridge">'
        '<img class="logo" src="http://[bad/x.png">'
        '<img class="logo" src="/img/club.png"><img class="logo" src="/img/second.png">'
        "</main></body></html>",
    )
    assert page.logo_candidates == ["https://club.example/img/club.png"]


def test_an_embedded_newsletter_sign_up_is_no_message_form() -> None:
    page = parse_page(
        "https://club.example/contact",
        '<html><body><main><iframe title="Newsletter signup form" '
        'src="https://docs.google.com/forms/d/e/abc/viewform"></iframe>'
        '<iframe title="Contact us" src="https://forms.gle/xyz"></iframe></main></body></html>',
    )
    assert page.embedded_forms == ["https://forms.gle/xyz"]


def test_a_pasted_links_tracking_parameters_are_dropped() -> None:
    from camsocs_pipeline.sources.websites.enrich import _clean_url

    assert (
        _clean_url("https://camcaving.uk/index.html/?%20utm_source=ig&%20amp;fbclid=PAcG")
        == "https://camcaving.uk/index.html/"
    )
