"""Link and name rules added after the 2026-12-04 harvest's misses."""

from __future__ import annotations

from collections import Counter

from camsocs_pipeline.sources.links import name_tokens, unwrap_redirect
from camsocs_pipeline.sources.su import Profile, _read_website
from camsocs_pipeline.sources.websites.enrich import Target, _pick_social, own_site
from camsocs_pipeline.sources.websites.links import chat_anchor
from camsocs_pipeline.sources.websites.page import Page


def test_metas_link_shim_is_read_as_the_link_it_wraps() -> None:
    wrapped = "https://l.instagram.com/?u=https%3A%2F%2Fform.jotform.com%2F123&e=AT0"
    assert unwrap_redirect(wrapped) == "https://form.jotform.com/123"
    assert unwrap_redirect("https://l.instagram.com/") == "https://l.instagram.com/"


def test_a_list_page_in_the_su_website_slot_is_the_mailing_list() -> None:
    profile = Profile()
    _read_website("https://lists.cam.ac.uk/sympa/subscribe/soc-chess", profile)
    assert profile.website is None
    assert profile.mailing_list == {
        "platform": "sympa",
        "signupUrl": "https://lists.cam.ac.uk/sympa/subscribe/soc-chess",
    }


def test_a_tie_goes_to_the_only_account_the_home_page_links() -> None:
    socials = {
        "instagram:alpha": {"platform": "instagram", "url": "https://instagram.com/alpha"},
        "instagram:beta": {"platform": "instagram", "url": "https://instagram.com/beta"},
    }
    counts = Counter({"instagram:alpha": 1, "instagram:beta": 1})
    target = Target("org-x", "Chess Club")
    assert _pick_social("instagram", counts, socials, target) is None
    pick = _pick_social("instagram", counts, socials, target, on_home={"instagram:beta"})
    assert pick == socials["instagram:beta"]
    both = {"instagram:alpha", "instagram:beta"}
    assert _pick_social("instagram", counts, socials, target, on_home=both) is None


def test_initials_leave_out_connectives_and_a_trailing_cambridge() -> None:
    assert "fws" in name_tokens("Food and Wine Society")
    assert "hss" in name_tokens("Hindu Students Society Cambridge")


def test_a_host_of_the_initials_without_society_is_the_societys_own() -> None:
    target = Target("org-x", "Cambridge University Polish Wine Society")
    page = Page(url="https://www.cupw.org.uk/", title="Welcome", text="Tastings each term.")
    assert own_site(target, page)


def test_a_hidden_link_whose_anchor_is_a_chat_platform_gives_the_platform() -> None:
    assert chat_anchor("https://bit.ly/x1", "WhatsApp", same_site=False) == "whatsapp"
    assert chat_anchor("https://club.org/discord", "Discord server", same_site=True) == "discord"
    # Any other link, or an anchor that says more than the platform: none.
    assert chat_anchor("https://other.org/x", "WhatsApp", same_site=False) is None
    assert chat_anchor("https://bit.ly/x1", "Message us on WhatsApp", same_site=False) is None


def test_a_subscribe_links_base64_calendar_id_is_decoded() -> None:
    import base64

    from camsocs_pipeline.sources.websites.links import feed_of

    cid = base64.b64encode(b"club123@group.calendar.google.com").decode().rstrip("=")
    feed = feed_of(f"https://calendar.google.com/calendar/u/0?cid={cid}")
    assert feed is not None and feed.value == "club123@group.calendar.google.com"
    # An id that is no encoded address stays as given.
    feed = feed_of("https://calendar.google.com/calendar/embed?src=abcdefghijklmnopqrstu")
    assert feed is not None and feed.value == "abcdefghijklmnopqrstu"


def test_a_whole_anchor_that_asks_to_join_is_strict() -> None:
    from camsocs_pipeline.sources.websites.links import strict_join_anchor

    words = {"kcbc", "kings", "boat"}
    for text in ("Join", "Join us!", "Join KCBC today", "Become a member", "Join the club"):
        assert strict_join_anchor(text, words), text
    for text in ("Join our mailing list", "Join the team", "Join Oxford", "Why join?"):
        assert not strict_join_anchor(text, words), text


def test_a_page_that_names_the_organisation_in_full_mentions_it() -> None:
    from datetime import UTC, datetime

    from camsocs_pipeline.sources.websites.enrich import Enricher
    from camsocs_pipeline.sources.websites.site import SuText

    law = Target("org-law-society", "Law Society")
    page = Page(
        url="https://www.culs.org.uk/",
        title="Home",
        text="The Cambridge University Law Society runs moots.",
    )
    assert Enricher._mentions(law, page)
    other = Page(url="https://www.example.org/", title="Home", text="Moots for law students.")
    assert not Enricher._mentions(law, other)
    tcs = Target("org-tcs", "The Cambridge Student (TCS)")
    assert Enricher._mentions(tcs, Page(url="https://x.org/", title="TCS", text="News."))
    su = SuText(
        url="https://www.cambridgesu.co.uk/organisation/cu3d/",
        text="",
        retrieved_at=datetime(2026, 12, 4, tzinfo=UTC),
        content_sha256="0" * 64,
    )
    printing = Target("org-3d", "3D Printing Society", su=su)
    page = Page(url="https://sites.google.com/view/cu3d/home", title="Home", text="Welcome!")
    assert Enricher._mentions(printing, page)


def test_every_source_stores_a_calendar_id_in_one_form() -> None:
    """The website reader, the SU reader and the feed reader share one decoder
    (`sources.links.google_calendar_id`): an encoded id reaches staging and
    the resolver's lookup hint decoded, whichever source read it."""
    import base64

    from camsocs_pipeline.events.calendar_feeds import google_calendar_id as feeds_decoder
    from camsocs_pipeline.sources.su import _google_calendar_id
    from camsocs_pipeline.sources.websites.links import feed_of

    plain = "club@group.calendar.google.com"
    cid = base64.b64encode(plain.encode()).decode().rstrip("=")
    for url in (
        f"https://calendar.google.com/calendar/embed?src={cid}",
        f"https://calendar.google.com/calendar/u/0?cid={cid}",
        f"https://calendar.google.com/calendar/embed?src={plain}",
    ):
        site = feed_of(url)
        assert site is not None and site.value == plain, url
        assert _google_calendar_id(url) == plain, url
    ical = "https://calendar.google.com/calendar/ical/club%40group.calendar.google.com/public/basic.ics"
    assert _google_calendar_id(ical) == plain
    assert feeds_decoder(cid) == plain
