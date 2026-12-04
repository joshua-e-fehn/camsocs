"""The SU "Find a Society" parsers and observations (sources/su.py, source-research §1),
against pages recorded live on 2026-10-07 (src/tests/fixtures/su/)."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from camsocs_pipeline.models.observation import FieldObs, Observation
from camsocs_pipeline.sources.base import FetchResult
from camsocs_pipeline.sources.links import WITHHELD
from camsocs_pipeline.sources.su import (
    DIRECTORY_URL,
    DirectoryEntry,
    Resource,
    academic_year_of,
    current_termcard,
    directory_observation,
    inactive_notice,
    inactive_profile_observation,
    parse_directory,
    parse_profile,
    profile_observation,
    unavailable_profile_observation,
)

FIXTURES = Path(__file__).parent / "fixtures" / "su"
FETCHED_AT = "2026-10-07T22:18:00+00:00"


def fixture(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


def page(url: str, html: str = "", **overrides) -> FetchResult:
    values = {
        "url": url,
        "final_url": url,
        "outcome": "fetched",
        "status": 200,
        "fetched_at": FETCHED_AT,
        "content": html.encode(),
        "content_sha256": "0" * 64,
    }
    values.update(overrides)
    return FetchResult(**values)


@pytest.fixture(scope="module")
def entries() -> dict[str, DirectoryEntry]:
    return {entry.su_id: entry for entry in parse_directory(fixture("directory.html"))}


def fields(observation: Observation) -> dict[str, FieldObs]:
    by_name = {f.field: f for f in observation.fields}
    assert len(by_name) == len(observation.fields), "one claim per field per observation"
    return by_name


def profile(entries: dict[str, DirectoryEntry], su_id: str, name: str) -> Observation:
    entry = entries[su_id]
    html = fixture(f"profile_{su_id}_{name}.html")
    return profile_observation(
        entry, parse_profile(html, entry.profile_url), page(entry.profile_url)
    )


# --- the directory ------------------------------------------------------------------------


def test_the_directory_lists_every_entry_with_its_id_link_and_category(entries) -> None:
    assert len(entries) == 11
    dc = entries["15759"]
    assert dc.name == "180 Degrees Consulting (Cambridge)"
    assert dc.profile_url == "https://www.cambridgesu.co.uk/organisation/15759/"
    assert dc.su_slug is None
    assert dc.category == "Skills & Professional Development"
    assert dc.logo_url is not None and "?" not in dc.logo_url
    assert dc.logo_url.startswith("https://www.cambridgesu.co.uk/asset/Organisation/15759/")

    printing = entries["20910"]
    assert printing.su_slug == "cu3d"
    assert printing.profile_url == "https://www.cambridgesu.co.uk/organisation/cu3d/"
    assert entries["27880"].category == "Not categorised"


def test_the_logo_file_name_tells_the_form_year_and_when_it_was_uploaded(entries) -> None:
    dc = entries["15759"]
    assert dc.form_year == "2026-27"
    # "…__Logo__32635_2026-08-14-16-09__…" is London time (BST).
    assert dc.logo_uploaded_at == datetime(2026, 8, 14, 15, 9, tzinfo=UTC)
    assert entries["19097"].form_year == "2025-26"
    assert entries["24140"].form_year == "2024-25"
    assert entries["28172"].form_year == "2025-26"  # "New Society_ Register Here (2025-2026)"
    # A logo re-uploaded through two forms: the outer (newest) one counts.
    assert entries["6961"].form_year == "2026-27"
    assert entries["20910"].form_year is None
    assert entries["20910"].logo_uploaded_at is None


def test_a_directory_observation_registers_the_society_for_the_year_its_form_confirms(
    entries,
) -> None:
    directory = page(DIRECTORY_URL)
    current = fields(directory_observation(entries["15759"], directory, logo_allowed=False))
    assert current["registrations.su"].value == {
        "registered": True,
        "sourceUrl": DIRECTORY_URL,
        "year": "2026-27",
    }
    assert current["registrations.su"].evidence == "primary"
    assert current["name"].value == "180 Degrees Consulting (Cambridge)"
    assert current["suCategory"].value == "Skills & Professional Development"

    # An older form's logo was simply not replaced: listed now, no year claimed.
    older = fields(directory_observation(entries["19097"], directory, logo_allowed=False))
    assert older["registrations.su"].value == {"registered": True, "sourceUrl": DIRECTORY_URL}


def test_the_upload_stamp_is_an_inferred_activity_date(entries) -> None:
    observed = fields(
        directory_observation(entries["15759"], page(DIRECTORY_URL), logo_allowed=False)
    )
    activity = observed["lastActiveAt"]
    assert activity.value == int(datetime(2026, 8, 14, 15, 9, tzinfo=UTC).timestamp() * 1000)
    assert activity.status == "inferred"
    no_stamp = fields(
        directory_observation(entries["20910"], page(DIRECTORY_URL), logo_allowed=False)
    )
    assert "lastActiveAt" not in no_stamp


def test_logos_are_never_hotlinked(entries) -> None:
    directory = page(DIRECTORY_URL)
    blocked = fields(directory_observation(entries["15759"], directory, logo_allowed=False))
    assert blocked["logo"].status == "missing"
    assert blocked["logo"].missing_reason == "access_restricted"
    # Not checked (a dry run): say nothing.
    unchecked = fields(directory_observation(entries["15759"], directory, logo_allowed=None))
    assert "logo" not in unchecked
    # Fetchable (D3 lets a society's /asset/ logo be copied): staged as a
    # source for the load stage to store our own copy of, never a hotlink.
    allowed = directory_observation(
        entries["15759"], directory, logo_allowed=True, logo_note="robots_override:society"
    )
    assert fields(allowed)["logo"].value == {"sourceUrl": entries["15759"].logo_url}
    assert allowed.fetch is not None
    assert allowed.fetch.access_note == "logo: robots_override:society"
    assert "asset/" not in directory_observation(
        entries["15759"], directory, logo_allowed=False
    ).model_dump_json(exclude={"fields": {2: {"value_raw"}}, "identity": True})


def test_an_uncategorised_entry_has_a_missing_category(entries) -> None:
    observed = fields(
        directory_observation(entries["27880"], page(DIRECTORY_URL), logo_allowed=False)
    )
    assert observed["suCategory"].status == "missing"
    assert observed["suCategory"].missing_reason == "not_published"


def test_directory_identity_and_internal_ids(entries) -> None:
    observation = directory_observation(entries["20910"], page(DIRECTORY_URL), logo_allowed=False)
    assert observation.source_type == "su_directory"
    assert observation.source_key == "20910"
    assert observation.identity.su_id == "20910"
    assert observation.identity.su_slug == "cu3d"
    assert observation.internal == {"su_org_id": "20910", "su_slug": "cu3d"}
    assert observation.entity_key is None, "harvesters never mint keys"


# --- profiles -------------------------------------------------------------------------------


def test_a_complete_profile(entries) -> None:
    observation = profile(entries, "15759", "full")
    observed = fields(observation)
    assert observation.source_type == "su_profile"
    assert observation.source_url == "https://www.cambridgesu.co.uk/organisation/15759/"
    assert observed["email"].value == "cambridge.recruiting@180dc.org"
    assert observed["socials"].value == [
        {
            "platform": "instagram",
            "url": "https://instagram.com/180dc.cambridge",
            "handle": "180dc.cambridge",
        }
    ]
    assert observed["shortDescription"].value.startswith("180 Degrees is the world")
    assert "\n- Real life consulting experience" in observed["description"].value
    assert observed["website"].value == "https://180dc.org/branch/cambridge/"
    # Joining is on the profile itself, behind the login: the profile is the
    # join route, as secondary evidence so the society's own link wins.
    join = observed["joinUrl"]
    assert join.value == "https://www.cambridgesu.co.uk/organisation/15759/"
    assert join.evidence == "secondary"
    assert all(
        f.method == "parser" and f.evidence == "primary"
        for f in observation.fields
        if f.field != "joinUrl"
    )

    identity = observation.identity
    assert (identity.instagram_handle, identity.website_domain, identity.email_domain) == (
        "180dc.cambridge",
        "180dc.org",
        "180dc.org",
    )
    assert observation.internal["instagram_handle"] == "180dc.cambridge"
    # The SU's own footer links are not the society's.
    assert "yourcambridgesu" not in observation.model_dump_json()


def test_a_legacy_cusu_address_is_kept_and_an_undated_termcard_is_inferred(entries) -> None:
    observed = fields(profile(entries, "9791", "cusu_termcard"))
    assert observed["email"].value == "scansoc@cusu.cam.ac.uk"
    termcard = observed["termcardUrl"]
    assert termcard.value == "https://www.cambridgesu.co.uk/file/9791/Termcard/"
    assert termcard.status == "inferred"


def test_an_empty_profile_records_what_it_does_not_publish(entries) -> None:
    observation = profile(entries, "11551", "cusu_no_description")
    observed = fields(observation)
    for name in ("shortDescription", "description", "website"):
        assert (observed[name].status, observed[name].missing_reason) == (
            "missing",
            "not_published",
        ), name
        assert observed[name].value is None
    # A bare `group.php` link names no page.
    assert [s["url"] for s in observed["socials"].value] == [
        "http://www.facebook.com/streetbitecambridge/",
        "https://instagram.com/streetbite_cambridge",
    ]
    assert observation.identity.email_domain is None, "a shared domain identifies nobody"


def test_a_stale_termcard_is_not_claimed(entries) -> None:
    observed = fields(profile(entries, "10021", "stale_termcard"))
    assert "termcardUrl" not in observed  # "Termcard Michaelmas 2020"


def test_links_in_the_website_slot_and_the_description(entries) -> None:
    observation = profile(entries, "6961", "linktree_mailchimp_chat")
    observed = fields(observation)
    # A Linktree typed into the website slot is a social, not a website.
    assert observed["website"].status == "missing"
    assert observed["socials"].value == [
        {"platform": "linktree", "url": "https://linktr.ee/campsychsoc", "handle": "campsychsoc"}
    ]
    assert observed["mailingList"].value == {
        "platform": "mailchimp",
        "signupUrl": "http://eepurl.com/hKz9Rv",
    }
    assert observed["chatChannels"].value == [{"platform": "whatsapp"}]
    assert "chat.whatsapp.com" not in observation.model_dump_json()


def test_role_addresses_in_the_description(entries) -> None:
    observed = fields(profile(entries, "20303", "role_emails"))
    roles = {(item["role"], item["email"]) for item in observed["roleEmails"].value}
    assert ("treasurer", "treasurer.cbms@gmail.com") in roles
    assert ("president", "pres.cbms@gmail.com") in roles
    assert ("events", "ents.cbms@gmail.com") in roles
    # No role word, or not a role we track: not a role address.
    assert all(not email.startswith(("outreach.", "academic.", "vp.")) for _, email in roles)
    assert observed["email"].value == "liaison.cbms@gmail.com"


def test_a_personal_crsid_never_enters_an_observation(entries) -> None:
    html = fixture("profile_9791_cusu_termcard.html").replace(
        "scansoc@cusu.cam.ac.uk", "zz999@cam.ac.uk"
    )
    html = html.replace(
        "over facebook/messenger.", "over facebook/messenger, or write to zz998@jesus.cam.ac.uk."
    )
    entry = entries["9791"]
    observation = profile_observation(entry, parse_profile(html, entry.profile_url), page("x"))
    observed = fields(observation)
    assert (observed["email"].status, observed["email"].missing_reason) == (
        "missing",
        "not_published",
    )
    assert observed["email"].extractor == "su_profile.email.personal_withheld"
    assert WITHHELD in observed["description"].value
    dumped = observation.model_dump_json()
    assert "zz999" not in dumped and "zz998" not in dumped


def test_an_unavailable_profile_claims_nothing(entries) -> None:
    entry = entries["15759"]
    gone = page(entry.profile_url, outcome="not_found", status=404, content=None)
    observation = unavailable_profile_observation(entry, gone)
    assert observation.fields == []
    assert observation.fetch is not None and observation.fetch.http_status == 404
    assert observation.fetch.access_note == "not_found"


def test_a_closed_society_profile_claims_defunct_and_nothing_else(entries) -> None:
    """ENG-286: the SU answers a closed society's profile with a 200 error page."""
    html = fixture("profile_6251_no_longer_active.html")
    notice = inactive_notice(html)
    assert notice == "Amoral Sciences Club is no longer active."
    entry = entries["15759"]
    observation = inactive_profile_observation(entry, page(entry.profile_url, html), notice)
    [defunct] = observation.fields
    assert (defunct.field, defunct.value, defunct.evidence) == ("defunct", True, "primary")
    assert defunct.value_raw == notice
    assert observation.fetch is not None and observation.fetch.access_note == "no_longer_active"


def test_a_readable_profile_withdraws_the_closed_reading(entries) -> None:
    """The newest reading from the same source wins, so a revived society's
    profile lifts its earlier ``defunct``."""
    assert inactive_notice(fixture("profile_15759_full.html")) is None
    defunct = fields(profile(entries, "15759", "full"))["defunct"]
    assert (defunct.status, defunct.missing_reason) == ("missing", "not_found")


# --- termcards and years ------------------------------------------------------------------------


def test_termcards_dated_to_an_earlier_year_are_stale() -> None:
    now = datetime(2026, 10, 7, tzinfo=UTC)

    def card(title: str) -> Resource:
        return Resource(title=title, url=f"https://su.example/file/{title.replace(' ', '-')}/")

    assert current_termcard([card("Constitution")], now) is None
    assert current_termcard([card("Michaelmas 2020 Term Card")], now) is None
    assert current_termcard([card("Easter 2026 Termcard")], now) is None
    assert current_termcard([card("Michaelmas Term 2025 Card")], now) is None
    dated = card("Michaelmas 2026 Termcard")
    assert current_termcard([card("Termcard"), dated], now) == (dated, True)
    assert current_termcard([card("Lent 2027 Term Card")], now) is not None
    assert current_termcard([card("Termcard 2026-27")], now) is not None
    undated = card("Termcard")
    assert current_termcard([undated], now) == (undated, False)


def test_academic_years_turn_over_on_1_july_in_london() -> None:
    assert academic_year_of(datetime(2026, 6, 30, 22, 59, tzinfo=UTC)) == "2025-26"
    assert academic_year_of(datetime(2026, 6, 30, 23, 0, tzinfo=UTC)) == "2026-27"
    assert academic_year_of(datetime(2027, 1, 19, tzinfo=UTC)) == "2026-27"


# --- links and lists said in words (SU text into the org reading) ---------------------------

PROFILE_URL = "https://www.cambridgesu.co.uk/organisation/99999/"


def described(long: str, short: str = "") -> dict[str, FieldObs]:
    """The observation's fields for a profile with these descriptions."""
    html = (
        "<html><body><h1>Test Society</h1>"
        f'<p class="mslwidget grp-shrt-desc">{short}</p>'
        f'<div class="grp-lng-desc">{long}</div></body></html>'
    )
    entry = DirectoryEntry(
        su_id="99999",
        name="Test Society",
        profile_url=PROFILE_URL,
        su_slug=None,
        category=None,
        logo_url=None,
    )
    return fields(profile_observation(entry, parse_profile(html, PROFILE_URL), page(PROFILE_URL)))


def test_an_invite_pasted_as_text_gives_its_platform_never_the_url() -> None:
    observed = described(
        "<p>Come along, and join the Discord server (https://discord.gg/abcDEF12) for updates.</p>"
    )
    assert observed["chatChannels"].value == [{"platform": "discord"}]
    assert observed["chatChannels"].extractor == "su_profile.chat"
    assert "discord.gg/abcDEF12" not in json.dumps([f.model_dump() for f in observed.values()])


def test_a_bare_domain_in_text_is_not_read_as_a_link() -> None:
    observed = described("<p>Our list lives at lists.cam.ac.uk/sympa/info/soc-test now.</p>")
    assert "mailingList" not in observed


def test_a_form_in_a_mailing_list_paragraph_is_the_list_sign_up() -> None:
    observed = described(
        "<p>To join our mailing list, click this link:https://forms.gle/AbCdEf123?usp=sf_link</p>"
    )
    assert observed["mailingList"].value == {
        "platform": "other",
        "signupUrl": "https://forms.gle/AbCdEf123",
    }
    assert observed["mailingList"].extractor == "su_profile.mailing_list.form"
    # Read from SU wording: the list the society's own website links
    # (primary) outranks it instead of tying with it.
    assert observed["mailingList"].evidence == "secondary"


@pytest.mark.parametrize(
    "html",
    [
        # A newsletter named in one sentence, an unrelated form in the next.
        "<div>Read our termly newsletter on Instagram.<br>Want to run for committee? "
        'Apply here: <a href="https://forms.gle/AbCdEf123">application form</a></div>',
        "<p>We publish a newsletter each term. Feedback form: https://forms.gle/Feedback99</p>",
        # Same sentence, but the form is for something else.
        "<p>Subscribe to our newsletter and apply for the bursary here: "
        "https://forms.gle/Bursary1</p>",
        # List wording and a form, but no way onto the list.
        "<p>Our mailing list goes out weekly: https://forms.gle/Order77 is for stash.</p>",
    ],
)
def test_a_form_for_another_purpose_is_no_list(html: str) -> None:
    assert "mailingList" not in described(html)


def test_a_form_on_its_own_after_a_list_sentence_is_the_list_sign_up() -> None:
    observed = described(
        "<p>Sign up to our mailing list here! https://docs.google.com/forms/d/e/1FAIpQ/viewform</p>"
    )
    assert observed["mailingList"].value == {
        "platform": "other",
        "signupUrl": "https://docs.google.com/forms/d/e/1FAIpQ/viewform",
    }


def test_an_anchor_that_names_the_list_wins_among_several_forms() -> None:
    observed = described(
        '<p>Sign up to <a href="https://forms.gle/List1">our mailing list</a> or fill in '
        '<a href="https://forms.gle/Member2">the membership form</a>.</p>'
    )
    assert observed["mailingList"].value["signupUrl"] == "https://forms.gle/List1"


def test_two_unnamed_forms_beside_mailing_list_wording_are_left_alone() -> None:
    observed = described(
        "<p>Our mailing list and our membership form: "
        '<a href="https://forms.gle/One1">here</a> and <a href="https://forms.gle/Two2">here</a>.</p>'
    )
    assert "mailingList" not in observed


def test_a_form_outside_any_mailing_list_wording_is_no_list() -> None:
    observed = described(
        '<p>Sign up for the trials <a href="https://forms.gle/Trial1">here</a>.</p>'
        "<p>We also have a newsletter.</p>"
    )
    assert "mailingList" not in observed


def test_a_real_list_link_outranks_a_form_and_wording() -> None:
    observed = described(
        "<p>Join our mailing list: https://forms.gle/Form1</p>"
        '<p>Or <a href="https://lists.cam.ac.uk/sympa/subscribe/soc-test">subscribe</a>.</p>'
    )
    assert observed["mailingList"].value == {
        "platform": "sympa",
        "signupUrl": "https://lists.cam.ac.uk/sympa/subscribe/soc-test",
    }
    assert observed["mailingList"].extractor == "su_profile.mailing_list"


def test_the_sympa_search_page_says_the_list_is_on_sympa_without_a_url() -> None:
    observed = described(
        "<p>To access our mailing list, search for 'Test' at "
        "https://lists.cam.ac.uk/sympa/search_list_request and click subscribe.</p>"
    )
    assert observed["mailingList"].value == {"platform": "sympa"}
    assert observed["mailingList"].extractor == "su_profile.mailing_list.sympa_search"
    # A URL-less Sympa reading never ties with a site's real sign-up URL.
    assert observed["mailingList"].evidence == "secondary"
    # Without mailing-list wording the Sympa page says nothing.
    other = described("<p>See https://lists.cam.ac.uk/sympa/search_list_request for help.</p>")
    assert "mailingList" not in other


def test_the_su_membership_named_as_the_way_onto_the_list_is_a_secondary_list() -> None:
    observed = described(
        "<p>We volunteer locally. If you'd like to be on our mailing list, please do get a "
        "free membership on the SU website!</p>"
    )
    listing = observed["mailingList"]
    assert listing.value == {"platform": "other", "signupUrl": PROFILE_URL}
    assert listing.evidence == "secondary"
    assert listing.extractor == "su_profile.mailing_list.membership"
    assert listing.value_raw.startswith("If you'd like to be on our mailing list")


@pytest.mark.parametrize(
    "text",
    [
        "Our membership is free and we encourage you to sign up to our mailing list.",
        "Our mailing list is open to everyone, and you can also get a membership for £3 "
        "which gives discounts.",
        "Join our mailing list! Members who buy a membership get cheaper tickets.",
    ],
)
def test_a_membership_beside_a_mailing_list_is_no_list_route(text: str) -> None:
    assert "mailingList" not in described(f"<p>{text}</p>")


@pytest.mark.parametrize(
    "text",
    [
        "If you would like to join our mailing list, please add a membership to your basket "
        "- it's completely free.",
        'If you would like to sign up to our mailing list, please "buy" the Standard '
        "Membership (£0.00) at the top of this page.",
        "Please get a free membership to join our mailing list.",
    ],
)
def test_the_membership_given_as_the_way_onto_the_list_is_read(text: str) -> None:
    observed = described(f"<p>{text}</p>")
    assert observed["mailingList"].extractor == "su_profile.mailing_list.membership"


def test_a_chat_said_in_words_is_an_inferred_channel() -> None:
    observed = described(
        "<p>Join our Whatsapp community and follow our Instagram for event announcements.</p>"
    )
    chats = observed["chatChannels"]
    assert chats.value == [{"platform": "whatsapp"}]
    assert chats.status == "inferred"
    assert chats.extractor == "su_profile.chat.mention"


@pytest.mark.parametrize(
    "text",
    [
        "Join the University Discord server to meet people.",
        "Unlike other WhatsApp groups, we meet in person.",
        "Join our mailing list. Our WhatsApp group is for members.",
    ],
)
def test_a_platform_named_without_our_channel_is_no_channel(text: str) -> None:
    assert "chatChannels" not in described(f"<p>{text}</p>")


def test_an_invite_link_outranks_a_mention() -> None:
    observed = described(
        '<p>Join our WhatsApp group!</p><p><a href="https://discord.gg/xyz123">Discord</a></p>'
    )
    assert observed["chatChannels"].value == [{"platform": "discord"}]
    assert observed["chatChannels"].status is None
