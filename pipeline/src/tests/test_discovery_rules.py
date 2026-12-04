"""Which pages of a society's site are read (`discover`): the rules added
after the 2026-12-04 harvest's misses. Fictional sites."""

from __future__ import annotations

from pathlib import Path

import respx

from camsocs_pipeline.sources.base import PoliteClient
from camsocs_pipeline.sources.websites.discover import (
    MIN_PAGES,
    choose_pages,
    choose_second_hop,
    fill_from_nav,
    in_scope,
)
from camsocs_pipeline.sources.websites.enrich import Enricher, Target, scope_bases
from camsocs_pipeline.sources.websites.page import Link

HOME = "https://club.example.org/"


def nav(*pairs: tuple[str, str], region: str = "nav") -> list[Link]:
    return [Link(f"{HOME}{path}", text, region) for path, text in pairs]


# --- scope --------------------------------------------------------------------------------


def test_a_phtml_home_file_is_the_whole_site() -> None:
    home = "https://www.firstandthird.org/frontpage/default.phtml"
    assert in_scope("https://www.firstandthird.org/frontpage/news.phtml", home)
    # The redirect target's directory alone would leave the club's other
    # sections out; the stated root brings them back in.
    assert not in_scope("https://www.firstandthird.org/novices/faqs.shtml", home)
    also = ("https://www.firstandthird.org/",)
    assert in_scope("https://www.firstandthird.org/novices/faqs.shtml", home, also=also)


def test_a_root_that_redirects_deeper_is_read_as_the_whole_site() -> None:
    target = Target("org-larp", "LARP Society", website="https://www.camlarp.co.uk/")
    final = "https://www.camlarp.co.uk/Cambridge_Larp_Society"
    also = scope_bases(target, final)
    assert in_scope("https://www.camlarp.co.uk/Frequently_Asked_Questions", final, also=also)
    # Another host's root that redirects to a sibling host keeps its own host.
    penguin = Target("org-penguin", "The Penguin Club", website="https://penguinclub.org.uk/")
    foh = "https://foh.penguinclub.org.uk/"
    also = scope_bases(penguin, foh)
    assert in_scope("https://penguinclub.org.uk/constitution", foh, also=also)
    assert not in_scope("https://other.org.uk/constitution", foh, also=also)


def test_a_sub_page_stated_as_such_keeps_its_narrow_scope() -> None:
    target = Target("org-x", "Physics Society", website="https://www.phy.cam.ac.uk/students/physoc")
    assert scope_bases(target, "https://www.phy.cam.ac.uk/students/physoc") == ()
    # A society's own wordpress.com blog is its whole host.
    camsed = Target("org-camsed", "CamSED", website="https://camsed.wordpress.com/about/")
    also = scope_bases(camsed, "https://camsed.wordpress.com/about/")
    assert in_scope(
        "https://camsed.wordpress.com/subscribe/", "https://camsed.wordpress.com/about/", also=also
    )


def test_category_archives_are_followed_only_for_events() -> None:
    assert in_scope("https://cuwas.soc.srcf.net/category/events/", "https://cuwas.soc.srcf.net/")
    assert not in_scope("https://x.example/category/news/", "https://x.example/")
    assert not in_scope("https://x.example/category/past-events/", "https://x.example/")
    assert not in_scope("https://x.example/tag/events/", "https://x.example/")


def test_legal_pages_and_pages_about_one_person_are_never_read() -> None:
    assert not in_scope("https://emmabc.org/assets/html/javascript-license-information", HOME)
    assert not in_scope(f"{HOME}privacy-policy", HOME)
    assert not in_scope(f"{HOME}results.php?by=rower&rowerid=1544", HOME)
    assert not in_scope(f"{HOME}u/ab123", HOME)
    # A WordPress page id is a page, not a person.
    assert in_scope(f"{HOME}?page_id=1125", HOME)


# --- kinds -------------------------------------------------------------------------------


def test_common_words_for_a_kind_are_recognised() -> None:
    chosen = choose_pages(
        HOME,
        nav(
            ("joining-us", "Joining Us"),
            ("members", "Members"),
            ("connect", "Connecting with us!"),
            ("corpus-ents", "Corpus Ents"),
            ("merch.html", "Shop"),
            ("community-policies", "Community policies"),
            ("club-documents", "Club Documents"),
        ),
    )
    assert chosen["join"] == f"{HOME}joining-us"
    assert chosen["membership"] == f"{HOME}members"
    assert chosen["contact"] == f"{HOME}connect"
    assert f"{HOME}corpus-ents" in (chosen.get("events"), chosen.get("termcard"))
    assert chosen["kit"] == f"{HOME}merch.html"
    assert chosen["faq"] == f"{HOME}community-policies"
    assert chosen["constitution"] == f"{HOME}club-documents"


def test_rosters_licences_and_honorary_lists_fill_no_slot() -> None:
    chosen = choose_pages(
        HOME,
        nav(
            ("crew-lists.php", "Crew lists"),
            ("assets/licence.html", "JavaScript license information"),
            ("honorary-members", "Honorary Members"),
            ("introduction-room-ballot", "Room ballot"),
        ),
    )
    assert chosen == {}


def test_an_anchor_that_names_the_kind_beats_a_generic_path_word() -> None:
    links = [
        Link(f"{HOME}pre-season", "Pre-season", "nav"),
        Link(f"{HOME}about-cuswpc/prospective-members", "FAQs", "nav"),
    ]
    assert choose_pages(HOME, links, kinds=("faq",))["faq"].endswith("prospective-members")


def test_ties_go_to_the_more_specific_word_then_the_more_prominent_link() -> None:
    chosen = choose_pages(
        HOME,
        nav(("welfare", "Welfare"), ("disabilities", "Disabilities"), region="main"),
        kinds=("access",),
    )
    assert chosen["access"] == f"{HOME}disabilities"
    # Same word, same depth: the page the navigation links twice wins, not
    # the one first in alphabetical order.
    links = [
        Link(f"{HOME}learn-to-row.php", "Learn to row", "nav"),
        Link(f"{HOME}learn-to-cox.php", "Learn to cox", "main"),
        Link(f"{HOME}learn-to-row.php", "Learn to row", "main"),
    ]
    assert choose_pages(HOME, links, kinds=("novices",))["novices"] == f"{HOME}learn-to-row.php"


def test_a_listing_anchor_under_a_news_path_is_still_a_listing() -> None:
    links = [Link(f"{HOME}blues/blues-news/", "Fixtures and Results", "nav")]
    assert choose_pages(HOME, links, kinds=("termcard",))
    # Other kinds keep the full penalty: a news post that only mentions
    # membership in its anchor is no membership page.
    links = [Link(f"{HOME}news/annual-report", "News on membership", "main")]
    assert choose_pages(HOME, links, kinds=("membership",)) == {}


def test_the_second_hop_ignores_text_only_matches_in_content() -> None:
    further = [
        # A rower named Price in a results table.
        Link(f"{HOME}results.php?by=event&id=9", "Price", "main"),
        Link(f"{HOME}fees-and-subs", "Club fees", "main"),
    ]
    more = choose_second_hop(HOME, further, found={"home"}, read={HOME})
    assert more == {"membership": f"{HOME}fees-and-subs"}


# --- filling from the navigation ----------------------------------------------------------


def test_a_small_site_is_read_through_its_navigation() -> None:
    links = [
        *nav(
            ("about", "About"),
            ("rowing", "Rowing"),
            ("bicentenary", "Bicentenary"),
            ("news/old-post", "Old post"),
            ("a/b/c", "Deep"),
            ("rowing/", "Rowing again"),
        ),
        Link(f"{HOME}footer-page", "Footer", "footer"),
    ]
    chosen = choose_pages(HOME, links)
    filled = fill_from_nav(HOME, links, read={HOME, *chosen.values()})
    assert filled == [f"{HOME}rowing", f"{HOME}bicentenary"]
    # A site whose kinds already fill the pages read gets nothing more.
    many = {f"{HOME}p{i}" for i in range(MIN_PAGES)}
    assert fill_from_nav(HOME, links, read={HOME, *many}) == []
    assert fill_from_nav(HOME, links, read={HOME}, nofollow=True) == []


# --- fetching -----------------------------------------------------------------------------


def test_a_chosen_page_that_answers_404_is_asked_for_with_its_slash(
    tmp_path: Path, net: respx.MockRouter
) -> None:
    site = "https://slash.example.org"
    net.get(f"{site}/robots.txt").respond(404)
    net.get(f"{site}/").respond(
        200,
        text="<html><head><title>Slash Society</title></head><body><nav>"
        '<a href="/Events">Events</a></nav><main><p>The Slash Society of Cambridge '
        "meets weekly in college.</p></main></body></html>",
        headers={"content-type": "text/html"},
    )
    net.get(f"{site}/Events").respond(404)
    net.get(f"{site}/Events/").respond(
        200,
        text="<html><body><main><p>Michaelmas term card</p></main></body></html>",
        headers={"content-type": "text/html"},
    )
    client = PoliteClient(
        user_agent="camsocs-test/0.1 (+https://example.org/camsocs)",
        cache_dir=tmp_path / "cache",
        min_interval=0.0,
        max_retries=0,
        sleep=lambda _s: None,
    )
    with client:
        result = Enricher(client, None).enrich(
            Target("org-slash-society", "Slash Society", website=f"{site}/")
        )
    assert f"{site}/Events/" in {record.source_url for record in result.website}


def test_an_address_the_page_attributes_to_the_society_is_its_general_email(
    tmp_path: Path, net: respx.MockRouter
) -> None:
    site = "https://www.dept.cam.ac.uk"
    net.get(f"{site}/robots.txt").respond(404)
    net.get(f"{site}/students/socsoc").respond(
        200,
        text="<html><head><title>Sociology Society</title></head><body><main><p>The "
        "Sociology Society runs talks. Get in touch by emailing the society at "
        "cambridgesocsoc@gmail.com.</p><p>Department enquiries: office@dept.cam.ac.uk"
        "</p></main></body></html>",
        headers={"content-type": "text/html"},
    )
    client = PoliteClient(
        user_agent="camsocs-test/0.1 (+https://example.org/camsocs)",
        cache_dir=tmp_path / "cache",
        min_interval=0.0,
        max_retries=0,
        sleep=lambda _s: None,
    )
    with client:
        result = Enricher(client, None).enrich(
            Target("org-sociology-society", "Sociology Society", website=f"{site}/students/socsoc")
        )
    emails = [o.value for r in result.website for o in r.fields if o.field == "email" and o.value]
    assert emails == ["cambridgesocsoc@gmail.com"]


def test_a_name_shaped_address_the_page_attributes_is_never_the_societys(
    tmp_path: Path, net: respx.MockRouter
) -> None:
    """ "Contact the committee at j.smith@gmail.com" makes no person's address
    the society's own, on a college host or anywhere else."""
    site = "https://www.chs.cam.ac.uk"
    net.get(f"{site}/robots.txt").respond(404)
    net.get(f"{site}/chess").respond(
        200,
        text="<html><head><title>Chess Society</title></head><body><main><p>The Chess "
        "Society meets weekly. Contact the committee at j.smith@gmail.com.</p>"
        '<a href="mailto:a.person@hotmail.com">Email the society</a></main></body></html>',
        headers={"content-type": "text/html"},
    )
    client = PoliteClient(
        user_agent="camsocs-test/0.1 (+https://example.org/camsocs)",
        cache_dir=tmp_path / "cache",
        min_interval=0.0,
        max_retries=0,
        sleep=lambda _s: None,
    )
    with client:
        result = Enricher(client, None).enrich(
            Target("org-chess-society", "Chess Society", website=f"{site}/chess")
        )
    emails = [o.value for r in result.website for o in r.fields if o.field == "email" and o.value]
    assert emails == []


def test_wordpress_page_ids_at_the_root_are_pages() -> None:
    links = nav(("?page_id=58", "Contact Us"), ("?page_id=1125", "Auditions"), ("#top", "Top"))
    assert choose_pages(HOME, links)["contact"] == f"{HOME}?page_id=58"
    filled = fill_from_nav(HOME, links, read={HOME, f"{HOME}?page_id=58"})
    assert filled == [f"{HOME}?page_id=1125"]


# --- review fixes (2026-12-04) -------------------------------------------------------------


def test_a_terms_page_is_never_the_membership_page_and_member_is() -> None:
    """German Society's navigation: "Member" is the membership page; its
    "Terms and Conditions" (/terms) is a legal page, never read."""
    links = nav(
        ("about/", "About"), ("team/", "Team"), ("our-events/", "Events"),
        ("member/", "Member"), ("sponsor/", "Sponsor"), ("newsletter/", "Newsletter"),
        ("contact/", "Contact"), ("privacy-policy/", "Privacy Policy"),
        ("terms/", "Terms and Conditions"),
    )  # fmt: skip
    chosen = choose_pages(HOME, links)
    assert chosen["membership"] == f"{HOME}member"
    assert f"{HOME}terms" not in chosen.values()
    filled = fill_from_nav(HOME, links, read={HOME, *chosen.values()})
    assert not any("terms" in url or "privacy" in url for url in filled)


def test_legal_pages_in_camel_case_or_bare_are_never_followed() -> None:
    for path in (
        "PrivacyPolicy", "Home/TermsAndConditions", "terms", "terms-and-conditions",
        "page/terms-and-conditions", "terms.html",
    ):  # fmt: skip
        assert not in_scope(f"{HOME}{path}", HOME), path
    # A site builder's account pages are no membership page.
    assert not in_scope(f"{HOME}my-subscriptions", HOME)
    # A page about a membership's terms is still the society's own page.
    assert in_scope(f"{HOME}terms-of-membership", HOME)
    assert in_scope(f"{HOME}term-card", HOME)
    # Person pages by query keep their own rule.
    assert not in_scope(f"{HOME}results?rowerId=12", HOME)


def test_a_post_linked_twice_does_not_displace_the_sites_own_about_page() -> None:
    post = "the-change-in-organ-donation-law-what-does-it-mean-and-why-must-we-talk-about-it"
    links = [
        Link(f"{HOME}{post}", "The change in the law: why must we talk about it", "header"),
        Link(f"{HOME}about", "About", "nav"),
        Link(f"{HOME}{post}", "The change in the law: why must we talk about it", "main"),
    ]
    assert choose_pages(HOME, links)["about"] == f"{HOME}about"


def test_between_equal_matches_a_link_named_by_the_kind_and_from_the_nav_wins() -> None:
    links = [
        Link(f"{HOME}freshers-guide", "Our guide for freshers", "main"),
        Link(f"{HOME}freshers-guide", "Our guide for freshers", "main"),
        Link(f"{HOME}freshers-week", "Freshers", "main"),
    ]
    # Linked less often, but named by the kind's own word.
    assert choose_pages(HOME, links)["join"] == f"{HOME}freshers-week"
    links = [
        Link(f"{HOME}freshers-guide", "Freshers guide", "main"),
        Link(f"{HOME}freshers-guide", "Freshers guide", "main"),
        Link(f"{HOME}freshers-week", "Freshers week", "header"),
        Link(f"{HOME}freshers-week", "Freshers week", "main"),
    ]
    # Same words and score: the one the navigation links wins.
    picked = choose_pages(HOME, links)
    assert picked["join"] == f"{HOME}freshers-week"


def test_nav_fill_skips_the_home_file_and_past_years() -> None:
    links = nav(
        ("index.html", "Home"), ("home", "Home"), ("2014-2015-productions", "2014-15"),
        ("copy-of-squads", "Squads (old)"), ("squads", "Squads"),
    )  # fmt: skip
    assert fill_from_nav(HOME, links, read={HOME}) == [f"{HOME}squads"]
