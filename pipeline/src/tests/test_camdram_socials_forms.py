"""Camdram: the society's own socials in its description, and the message
form its society page links (missed-coverage review 2026-12-04). All names
and accounts here are fictional."""

from __future__ import annotations

from dataclasses import replace

from camsocs_pipeline.sources import camdram
from camsocs_pipeline.sources.camdram import contact_form_url, description_socials
from tests.seedkit import FakeClient, fixture, ok

URL = camdram.SOCIETIES_URL


def urls(items: list[dict[str, str]]) -> list[str]:
    return [item["url"] for item in items]


def test_an_account_introduced_by_the_society_on_the_line_before() -> None:
    text = (
        "**Get Involved!**\nPlease contact our committee: Ann Example, Bo Example\n\n"
        "*Follow us on Instagram!*\nhttps://www.instagram.com/wombatplayers/\n"
    )
    assert urls(description_socials(text, "Hughes Wombat Players")) == [
        "https://www.instagram.com/wombatplayers/"
    ]


def test_a_handle_after_the_word_instagram() -> None:
    text = (
        "visit our website at [L:http://quokka.example/soc/] or follow us on instagram "
        "@thequokkasociety."
    )
    (item,) = description_socials(text, "The Quokka Society")
    assert item == {
        "platform": "instagram",
        "url": "https://www.instagram.com/thequokkasociety/",
        "handle": "thequokkasociety",
    }


def test_a_handle_and_its_link_are_one_account() -> None:
    text = "Est. 2025\n\nFollow us on Instagram @nsstquokka\nhttps://www.instagram.com/nsstquokka/?hl=en"
    assert urls(description_socials(text, "Newnham Site-Specific Theatre")) == [
        "https://www.instagram.com/nsstquokka/"
    ]


def test_an_account_named_after_the_society_needs_no_cue() -> None:
    text = "Instagram: https://www.instagram.com/silverquokkaproductions/"
    assert urls(description_socials(text, "Silver Quokka Productions")) == [
        "https://www.instagram.com/silverquokkaproductions/"
    ]
    # Camdram's [L:url] markup and markdown links are read too.
    text = "Like our page: [L:https://facebook.com/QuokkaPlayersCorpus]"
    assert urls(description_socials(text, "Quokka Players")) == [
        "https://facebook.com/QuokkaPlayersCorpus"
    ]


def test_someone_elses_account_is_dropped() -> None:
    text = (
        "Our 2025 show was directed by Ann Example (instagram @annexample_directs).\n"
        "Photos: https://www.instagram.com/somephotographer/\n"
        "Venue: https://www.instagram.com/adcquokka/"
    )
    assert description_socials(text, "Wombat Players") == []


def test_a_cue_on_the_line_before_does_not_cover_somebody_elses_account() -> None:
    text = (
        "Follow us on Instagram @nesstcollective\nDirected by Jane Smith (instagram @janesmith_dir)"
    )
    assert urls(description_socials(text, "Nesst Collective")) == [
        "https://www.instagram.com/nesstcollective/"
    ]
    text = (
        "Our production of Hamlet. Find us on Facebook!\nPhotos by instagram.com/joe.bloggs.photo"
    )
    assert description_socials(text, "Pembroke Players") == []
    # A line of nothing but accounts after the cue is the society's.
    text = "Find us on:\nInstagram: @pembrokequokkas | https://facebook.com/pembrokequokkas"
    assert len(description_socials(text, "Pembroke Players")) == 2


def test_a_generic_theatre_word_does_not_tie_an_account() -> None:
    text = "Our friends: https://www.instagram.com/marloweplayers/"
    assert description_socials(text, "Hughes Players") == []


def test_a_person_link_or_a_post_is_no_account() -> None:
    text = (
        "Follow us: https://www.camdram.net/people/ann-example https://www.instagram.com/p/C0ffee/"
    )
    assert description_socials(text, "Wombat Players") == []


PAGE = (
    '<p><a href="/contact/society/{slug}"><i class="fa fa-envelope-o"></i> Contact {name}</a></p>'
)


def test_the_contact_form_counts_only_when_the_page_links_it() -> None:
    page = PAGE.format(slug="wombat-players", name="Wombat Players")
    assert contact_form_url(page, "wombat-players") == (
        "https://www.camdram.net/contact/society/wombat-players"
    )
    absolute = '<a href="https://www.camdram.net/contact/society/wombat-players">Contact</a>'
    assert contact_form_url(absolute, "wombat-players") is not None
    assert contact_form_url(page, "other-players") is None
    assert contact_form_url("<p>No contact here</p>", "wombat-players") is None


def test_harvest_claims_the_form_from_the_society_page() -> None:
    eadc = camdram.SOCIETY_PAGE.format(slug="example-amateur-dramatic-club")
    client = FakeClient(
        {
            URL: ok(URL, fixture("camdram_societies.json"), ctype="application/json"),
            eadc: ok(
                eadc,
                PAGE.format(
                    slug="example-amateur-dramatic-club", name="Example Amateur Dramatic Club"
                ),
            ),
        }
    )
    harvest = camdram.harvest(client)
    forms = [
        (o.source_url, f.value, f.extractor)
        for o in harvest.observations
        for f in o.fields
        if f.field == "contactFormUrl"
    ]
    assert forms == [
        (
            eadc,
            "https://www.camdram.net/contact/society/example-amateur-dramatic-club",
            "camdram.contact_form",
        )
    ]
    form_record = next(o for o in harvest.observations if o.source_url == eadc)
    assert form_record.identity.camdram_slug == "example-amateur-dramatic-club"
    # A page without the link (a 404 here) gives no form; a counterpart's
    # page is never asked for.
    assert camdram.SOCIETY_PAGE.format(slug="example-college-players") in client.asked
    assert camdram.SOCIETY_PAGE.format(slug="other-uni-theatre") not in client.asked


def test_description_socials_reach_the_society_observation() -> None:
    body = (
        '[{"id": 7, "name": "Wombat Players", "slug": "wombat-players", "college": "Robinson",'
        ' "short_name": "", "description": "Drama at Robinson.\\n\\nFollow us on Instagram'
        ' @wombatplayers"}]'
    )
    harvest = camdram.harvest(FakeClient({URL: ok(URL, body, ctype="application/json")}))
    (record,) = harvest.observations
    socials = [f for f in record.fields if f.field == "socials"]
    assert [(f.extractor, f.value[0]["url"]) for f in socials] == [
        ("camdram.societies.description_socials", "https://www.instagram.com/wombatplayers/")
    ]
    assert record.identity.instagram_handle == "wombatplayers"


def test_a_society_page_served_from_the_cache_is_not_counted_as_fetched() -> None:
    eadc = camdram.SOCIETY_PAGE.format(slug="example-amateur-dramatic-club")
    page = ok(eadc, PAGE.format(slug="example-amateur-dramatic-club", name="EADC"))
    pages = {URL: ok(URL, fixture("camdram_societies.json"), ctype="application/json")}
    live = camdram.harvest(FakeClient({**pages, eadc: page}))
    cached = camdram.harvest(
        FakeClient({**pages, eadc: replace(page, from_cache=True, detail="fresh in cache")})
    )
    # The same pages asked for; one fewer real request when one came from the cache.
    assert cached.fetched == live.fetched - 1
