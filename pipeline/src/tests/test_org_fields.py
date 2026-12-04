"""The org_v1 reading's newer fields and budget (coverage misses, Dec 2026):
membership eligibility / automatic / fee notes, trials for one team or by
taster, mailing lists and group chats read as text, kit notes that only say
nothing is stated, and the budget that drops site chrome and keeps fact
lines of long pages. Offline: no network, no model."""

from __future__ import annotations

import json
from typing import Any

from camsocs_pipeline.extract.org import (
    GAP,
    OrgCall,
    OrgExtraction,
    PromptPage,
    _cut,
    budget_pages,
    render_prompt,
    strip_site_chrome,
)
from camsocs_pipeline.sources.websites.enrich import chats_readable
from camsocs_pipeline.sources.websites.mapping import ExtractionMapper
from camsocs_pipeline.sources.websites.site import SiteRecords, Target, TargetResult
from tests.test_mapping import HOME, page, posted_values, run, run_records

NAV = "Home\nAbout Us\nVarsity\nHistory\nClub Officers\nSponsors\nJoin the Club\nGet in Touch"

# --- budget -----------------------------------------------------------------------------


def test_a_navigation_menu_repeated_across_and_within_pages_is_kept_once() -> None:
    pages = [
        PromptPage("home", "https://x.org/", f"{NAV}\n\n{NAV}\n\nWelcome to the club."),
        PromptPage("join", "https://x.org/join", f"{NAV}\n\nTrials are in October."),
    ]
    home, join = strip_site_chrome(pages)
    assert home.text.count("Club Officers") == 1
    assert "Welcome to the club." in home.text
    assert "Club Officers" not in join.text
    assert join.text == "Trials are in October."


def test_a_table_whose_rows_share_values_keeps_every_row() -> None:
    table = (
        "Wanderers\nMen's 2nd XI\ntbc\nM&Th 17:30-19:30\n"
        "Beds\nWomen's 3rd XI\ntbc\nTu&Th 17:30-19:30\n"
        "Squanderers\nMen's 3rd XI\ntbc\nTu&Th 17:30-19:30"
    )
    (out,) = strip_site_chrome([PromptPage("join", "https://x.org/join", table)])
    assert out.text == table


def test_consent_boilerplate_goes_but_a_bake_sale_stays() -> None:
    text = (
        "We bake cookies every Tuesday.\n"
        "Sportspeople like cookies too! By continuing to browse, you agree to our cookies.\n"
        "ACCEPT COOKIES\nPrivacy Policy\nTraining is on Mondays."
    )
    (out,) = strip_site_chrome([PromptPage("home", "https://x.org/", text)])
    assert out.text == "We bake cookies every Tuesday.\nTraining is on Mondays."


def test_a_long_page_keeps_its_head_then_the_lines_that_hold_facts() -> None:
    filler = "\n".join(f"The club was founded long ago, chapter {n}." for n in range(80))
    text = (
        "Welcome to the cycling club.\n"
        + filler
        + "\nEquipment\nTurbos and turbo skewers are provided at the Sports Centre.\n"
        + filler
        + "\nTraining\nWednesday 18:00 at the track."
    )
    cut = _cut(text, 1_200)
    assert len(cut) <= 1_200
    assert cut.startswith("Welcome to the cycling club.")
    assert "Equipment\nTurbos and turbo skewers are provided at the Sports Centre." in cut
    assert cut.count(GAP) == 2
    assert "Training\nWednesday 18:00 at the track." in cut
    # Every kept line is the page's own.
    assert all(line in text for line in cut.split("\n") if line != GAP)


def test_a_page_that_fits_is_sent_whole() -> None:
    assert _cut("Short page.\nMembership is £5.", 1_000) == "Short page.\nMembership is £5."


def test_a_history_page_gives_way_to_the_pages_with_facts() -> None:
    pages = [
        PromptPage("home", "https://x.org/", "h" * 9_000),
        PromptPage("about", "https://x.org/history", "a" * 9_000),
        PromptPage("join", "https://x.org/join", "j" * 9_000),
    ]
    home, about, join = budget_pages(pages, budget=6_000)
    assert len(about.text) < len(join.text) < len(home.text)


def test_the_prompt_asks_for_the_new_fields_and_marks_left_out_text() -> None:
    prompt = render_prompt(name="X", context=[], pages=[PromptPage("home", HOME, "Hi.")], links=[])
    for word in ("eligibility", "automatic", "fee_note", "applies_to", "mailing_list"):
        assert word in prompt
    assert "chat_channels" in prompt and "Never copy an invite link." in prompt
    assert "never quote across it" in prompt


def test_chat_mentions_keep_known_platforms_only() -> None:
    x = OrgExtraction.model_validate(
        {
            "chat_channels": [
                {"platform": "WhatsApp", "evidence_quote": "q"},
                {"platform": "messenger", "evidence_quote": "q"},
                "nonsense",
            ],
            "trials": {"note": "No required flag given"},
        }
    )
    assert [c.platform for c in x.chat_channels] == ["whatsapp"]
    assert x.trials is not None and x.trials.required is None


# --- membership -------------------------------------------------------------------------


def _home(text: str) -> list[Any]:
    return [page("home", HOME, text)]


def test_a_college_body_made_up_of_all_its_students_is_automatic_membership() -> None:
    text = "The JCR is made up of all the undergraduate students at the College."
    claims = run(
        {
            "membership": {
                "eligibility": "all the undergraduate students at the College",
                "automatic": True,
                "evidence_quote": text,
            }
        },
        _home(text),
    )
    obs = claims["membership"][HOME]
    assert obs.value == {
        "tiers": [],
        "eligibility": "all the undergraduate students at the College",
        "automatic": True,
    }
    assert obs.status != "inferred"


def test_everyone_welcome_is_eligibility_never_automatic_membership() -> None:
    text = "All University of Cambridge students are welcome to join."
    claims = run(
        {
            "membership": {
                "eligibility": "All University of Cambridge students",
                "automatic": True,
                "evidence_quote": text,
            }
        },
        _home(text),
    )
    assert claims["membership"][HOME].value == {
        "tiers": [],
        "eligibility": "All University of Cambridge students",
    }


def test_eligibility_the_model_composed_is_inferred() -> None:
    text = "Membership applications are reviewed by the committee each cycle."
    claims = run(
        {
            "membership": {
                "eligibility": "By application; the committee selects new members.",
                "evidence_quote": text,
            }
        },
        _home(text),
    )
    assert claims["membership"][HOME].status == "inferred"


def test_a_fee_without_an_amount_is_a_fee_note() -> None:
    text = "WCSA charges all students a modest fee each year."
    claims = run(
        {"membership": {"fee_note": "a modest fee each year", "evidence_quote": text}},
        _home(text),
    )
    assert claims["membership"][HOME].value == {"tiers": [], "feeNote": "a modest fee each year"}


def test_a_quote_saying_there_is_no_membership_fee_gives_a_free_tier() -> None:
    text = "We have neither a membership fees nor corporate sponsors."
    claims = run({"membership": {"tiers": [], "evidence_quote": text}}, _home(text))
    assert claims["membership"][HOME].value == {
        "tiers": [{"label": "Membership", "period": "free"}]
    }


def test_free_entry_or_a_priced_quote_is_no_free_membership() -> None:
    for text in (
        "Entry to all our talks is free.",
        "Membership is free for the first term, then £5.",
    ):
        claims = run({"membership": {"tiers": [], "evidence_quote": text}}, _home(text))
        assert claims["membership"][HOME].value is None, text


def test_a_how_to_join_quote_saying_all_are_members_gives_the_membership() -> None:
    text = "All postgraduates at Girton are automatically members of the MCR."
    claims = run(
        {"how_to_join": {"value": "Postgraduates join automatically.", "evidence_quote": text}},
        _home(text),
    )
    assert claims["membership"][HOME].value == {
        "tiers": [],
        "automatic": True,
        "eligibility": text,
    }
    # An unverified quote gives nothing.
    claims = run(
        {
            "how_to_join": {
                "value": "x",
                "evidence_quote": "All students are automatically members.",
            }
        },
        _home("Something else entirely."),
    )
    assert claims["membership"][HOME].value is None


def test_eligibility_and_fee_notes_are_redacted_on_the_way_out() -> None:
    text = "Ask Jane Doe about membership; it is open to all students."
    records = run_records(
        {
            "committee": [{"name": "Jane Doe", "role": "Treasurer", "evidence_quote": text}],
            "membership": {
                "eligibility": "open to all students; ask Jane Doe",
                "fee_note": "Jane Doe sets the fee",
                "evidence_quote": text,
            },
        },
        _home(text),
    )
    posted = posted_values(records)["membership"]
    assert "Jane Doe" not in json.dumps(posted.value)
    assert posted.value["eligibility"].startswith("open to all students")


# --- trials -----------------------------------------------------------------------------


def test_auditions_for_one_team_name_it_and_keep_the_term() -> None:
    text = "Auditions for the competition team are held in Michaelmas every year."
    claims = run(
        {
            "trials": {
                "required": True,
                "applies_to": "the competition team",
                "dates": ["in Michaelmas", "soon"],
                "evidence_quote": text,
            }
        },
        _home(text),
    )
    assert claims["trials"][HOME].value == {
        "required": True,
        "appliesTo": "the competition team",
        "dates": ["in Michaelmas"],
    }


def test_taster_sessions_are_trials_not_required() -> None:
    text = "Everyone is entitled to two free taster sessions before registering."
    claims = run(
        {
            "trials": {
                "required": False,
                "note": "Two free taster sessions before registering.",
                "evidence_quote": text,
            }
        },
        _home(text),
    )
    assert claims["trials"][HOME].value["required"] is False


def test_a_vague_not_required_reading_or_one_without_required_is_left_out() -> None:
    text = "Come along to any of our events."
    for trials in (
        {"required": False, "note": "Come along to events.", "evidence_quote": text},
        {"note": "Trials in October.", "evidence_quote": text},
    ):
        claims = run({"trials": trials}, _home(text))
        assert claims["trials"][HOME].value is None


# --- mailing lists ----------------------------------------------------------------------


def test_a_mailing_list_known_only_by_how_to_join_it() -> None:
    text = "You can email the secretary and ask to be added to the audience mailing list."
    claims = run(
        {
            "mailing_list": {
                "how_to_join": "Email the Secretary to be added.",
                "signup_url": "https://not-a-shown-link.example/list",
                "evidence_quote": text,
            }
        },
        _home(text),
    )
    obs = claims["mailingList"][HOME]
    assert obs.value == {"platform": "other", "howToJoin": "Email the Secretary to be added."}
    assert obs.status == "inferred"  # the words are the model's


def test_a_mailing_list_needs_a_verified_quote_and_no_address() -> None:
    claims = run(
        {"mailing_list": {"how_to_join": "Email us.", "evidence_quote": "Join our list!"}},
        _home("Nothing about lists here."),
    )
    assert claims["mailingList"][HOME].value is None
    text = "Email soc-sec@example.org to join the mailing list."
    claims = run(
        {"mailing_list": {"how_to_join": "Email soc-sec@example.org", "evidence_quote": text}},
        _home(text),
    )
    assert claims["mailingList"][HOME].value is None
    assert claims["mailingList"][HOME].missing_reason == "not_published"


def test_a_mailing_list_text_is_redacted_on_the_way_out() -> None:
    text = "Ask Jane Doe to be added to our mailing list."
    records = run_records(
        {
            "committee": [{"name": "Jane Doe", "role": "Secretary", "evidence_quote": text}],
            "mailing_list": {"how_to_join": "Ask Jane Doe to be added.", "evidence_quote": text},
        },
        _home(text),
    )
    posted = posted_values(records)["mailingList"]
    assert "Jane Doe" not in json.dumps(posted.value)


# --- chats ------------------------------------------------------------------------------


def test_a_group_chat_the_pages_describe_is_a_chat_channel() -> None:
    text = "To join our Whatsapp group chat, contact the Secretary for the link & approval!"
    claims = run(
        {
            "chat_channels": [
                {
                    "platform": "whatsapp",
                    "how_to_join": "Contact the Secretary for the link.",
                    "evidence_quote": text,
                },
                {"platform": "whatsapp", "evidence_quote": text},
            ]
        },
        _home(text),
    )
    obs = claims["chatChannels"][HOME]
    assert obs.value == [
        {"platform": "whatsapp", "howToJoin": "Contact the Secretary for the link."}
    ]
    assert obs.status != "inferred"


def test_messaging_an_officer_or_an_unverified_quote_is_no_chat_channel() -> None:
    text = "Message the President on WhatsApp with any questions."
    claims = run({"chat_channels": [{"platform": "whatsapp", "evidence_quote": text}]}, _home(text))
    assert claims["chatChannels"][HOME].value is None
    claims = run(
        {"chat_channels": [{"platform": "discord", "evidence_quote": "Join our Discord server"}]},
        _home("We meet weekly."),
    )
    assert claims["chatChannels"][HOME].value is None


def test_a_chat_how_to_join_holding_a_link_is_left_out() -> None:
    text = "The society has a Discord server. Ask a committee member for access."
    claims = run(
        {
            "chat_channels": [
                {
                    "platform": "discord",
                    "how_to_join": "https://discord.gg/abc",
                    "evidence_quote": "The society has a Discord server.",
                }
            ]
        },
        _home(text),
    )
    assert claims["chatChannels"][HOME].value == [{"platform": "discord"}]


# --- kit --------------------------------------------------------------------------------


def test_a_kit_note_keeps_its_fact_without_the_nothing_stated_clause() -> None:
    text = "All you need is some generic non-baggy sports kit."
    claims = run(
        {
            "sport": {
                "kit_cost_note": {
                    "value": (
                        "Novice rowers need generic non-baggy sports kit; no kit price is stated."
                    ),
                    "evidence_quote": text,
                }
            }
        },
        _home(text),
        sporty=True,
    )
    assert claims["sport.kitCostNote"][HOME].value == (
        "Novice rowers need generic non-baggy sports kit."
    )


# --- review fixes (Dec 2026) -------------------------------------------------------------


def test_free_wording_about_other_things_is_no_free_membership() -> None:
    for text in (
        # cusfs, cudgs, archim, cutkd: the pages these come from.
        "You are free to attend our events without being a member, and you can buy membership.",
        "Free, and you don't need to be a member.",
        "Entrance to all our talks are free, but membership entitles you to a discount.",
        "Everyone gets two free taster sessions, after which you will be able to register.",
        "Members get free entry to all our talks.",
        "Join us for our free taster sessions in Freshers' Week.",
        "Membership costs 10 pounds a year; the first session is free.",
        "Feel free to join any of our socials as a member or not.",
    ):
        claims = run({"membership": {"tiers": [], "evidence_quote": text}}, _home(text))
        value = claims["membership"][HOME].value
        assert value is None or not value["tiers"], text


def test_membership_said_to_be_free_is_a_free_tier() -> None:
    for text in (
        "Membership is completely free.",
        "We offer free membership to all students.",
        "There is no membership fee.",
        "It is free to join the society.",
    ):
        claims = run({"membership": {"tiers": [], "evidence_quote": text}}, _home(text))
        assert claims["membership"][HOME].value == {
            "tiers": [{"label": "Membership", "period": "free"}]
        }, text


def test_eligibility_and_welcome_wording_is_never_automatic() -> None:
    for text in (
        "All are welcome to become members of the society.",
        "All Cambridge students are eligible to become members.",
        "All students can become life members.",
        # cuastronomy, isoc, christian students: not a body of students.
        "All members of the Committee are members of the Society.",
        "All members of the Society with voting rights are Voting Members of the Committee.",
        "The Union is composed of all genuine believers in Christ.",
    ):
        claims = run(
            {"membership": {"eligibility": "x y z", "evidence_quote": text}},
            _home(text),
        )
        value = claims["membership"][HOME].value
        assert value is not None and "automatic" not in value, text
        # Nor does a how-to-join quote saying so make a membership.
        claims = run(
            {"how_to_join": {"value": "Join us.", "evidence_quote": text}},
            _home(text),
        )
        assert claims["membership"][HOME].value is None, text


def test_a_priced_tier_is_never_automatic() -> None:
    text = "All undergraduates are members of the Club; life membership costs £15."
    claims = run(
        {
            "membership": {
                "tiers": [{"label": "Life", "price_pence": 1500, "period": "life"}],
                "evidence_quote": text,
            }
        },
        _home(text),
    )
    assert "automatic" not in claims["membership"][HOME].value


def test_eligibility_the_model_wrote_beside_a_price_is_left_out() -> None:
    text = "Membership costs £5 a year."
    claims = run(
        {
            "membership": {
                "tiers": [{"label": "Annual", "price_pence": 500, "period": "year"}],
                "eligibility": "Open to all University members and staff.",
                "evidence_quote": text,
            }
        },
        _home(text),
    )
    # The price is the page's; who may join is the model's: the price is
    # kept as read, the paraphrase never stored.
    obs = claims["membership"][HOME]
    assert obs.value == {"tiers": [{"label": "Annual", "period": "year", "pricePence": 500}]}
    assert obs.status != "inferred"
    # Eligibility the page states word for word stays beside the price.
    text = "Membership costs £5 a year. Open to all University members and staff."
    claims = run(
        {
            "membership": {
                "tiers": [{"label": "Annual", "price_pence": 500, "period": "year"}],
                "eligibility": "Open to all University members and staff.",
                "evidence_quote": text,
            }
        },
        _home(text),
    )
    assert claims["membership"][HOME].value["eligibility"] == (
        "Open to all University members and staff."
    )


def test_halls_alumni_year_and_officer_chats_are_not_the_societys() -> None:
    for platform, text in (
        ("whatsapp", "You can join the MPH WhatsApp Group to connect with your neighbours."),
        ("whatsapp", "Aside from the many Whatsapp chats I will be sending!"),
        ("whatsapp", "Join Alumni WhatsApp Group"),
        ("whatsapp", "To join your year Whatsapp group chat, contact the HUS for the link!"),
        ("whatsapp", "Contact us via our WhatsApp number 07700 900123"),
        ("discord", "Say hello to our Discord bot."),
        ("discord", "Join our Discord!"),
    ):
        claims = run(
            {"chat_channels": [{"platform": platform, "evidence_quote": text}]}, _home(text)
        )
        assert claims["chatChannels"][HOME].value is None, text


def test_no_chats_are_read_where_the_link_reader_reads_none() -> None:
    text = "Join our WhatsApp group for updates."
    pages = _home(text)
    target = Target(key="org-chess", name="Chess Club", website=HOME)
    buckets = SiteRecords(target, "society_website")
    for fetched in pages:
        buckets.page(fetched)
    call = OrgCall(
        extraction=OrgExtraction.model_validate(
            {
                "is_about_organisation": True,
                "chat_channels": [{"platform": "whatsapp", "evidence_quote": text}],
            }
        ),
        model="m",
        prompt_version="org_v1",
        cached=False,
        seconds=0.0,
    )
    ExtractionMapper(
        target, pages, buckets, call, set(), [], TargetResult(target), chats=False
    ).map(call.extraction)
    assert all(
        obs.value is None
        for record in buckets.records
        for obs in record.fields
        if obs.field == "chatChannels"
    )
    # The rule the link reader uses: a foreign host or a JCR / MCR.
    jcr = Target(key="o", name="Chess Club", website=HOME, org_type="jcr")
    assert not chats_readable("https://chessclub.org/", jcr)
    assert chats_readable("https://chessclub.org/", target)
    assert not chats_readable("https://www.sportscentre.example/teams/xyz", target)
    # A free site builder's root is the society's whole site (`is_site_root`).
    assert chats_readable("https://sites.google.com/view/xyz", target)


def test_an_invite_or_a_shortener_in_a_chat_quote_is_never_stored() -> None:
    for platform, text, gone in (
        (
            "discord",
            "Events can be found on our Discord server: https://discord.gg/wcTYCGcrHr",
            "discord.gg",
        ),
        ("whatsapp", "Announcements-only WhatsApp group: tiny.cc/cambridgechristians", "tiny.cc"),
    ):
        claims = run(
            {"chat_channels": [{"platform": platform, "evidence_quote": text}]}, _home(text)
        )
        obs = claims["chatChannels"][HOME]
        assert obs.value == [{"platform": platform}], text
        assert gone not in (obs.evidence_quote or ""), obs.evidence_quote
        assert obs.status != "inferred"


def test_a_how_to_join_with_a_shortener_an_obfuscated_address_or_a_phone_is_not_kept() -> None:
    text = "Join our WhatsApp group chat for news."
    for how in (
        "Join via tiny.cc/cambridgechristians",
        "use bit.ly/cuxyz-chat",
        "ask a question to 07539109278 in WhatsApp",
    ):
        claims = run(
            {
                "chat_channels": [
                    {"platform": "whatsapp", "how_to_join": how, "evidence_quote": text}
                ]
            },
            _home(text),
        )
        assert claims["chatChannels"][HOME].value == [{"platform": "whatsapp"}], how
    text = "Join the mailing list by emailing the Secretary at cuogc-secretary (at) srcf (dot) net"
    claims = run(
        {
            "mailing_list": {
                "how_to_join": "email the Secretary at cuogc-secretary (at) srcf (dot) net",
                "evidence_quote": text,
            }
        },
        _home(text),
    )
    assert claims["mailingList"][HOME].value is None
    assert claims["mailingList"][HOME].missing_reason == "not_published"
    text = "Sign up to our mailing list at bit.ly/cuxyz-list"
    claims = run(
        {"mailing_list": {"how_to_join": "Sign up at bit.ly/cuxyz-list", "evidence_quote": text}},
        _home(text),
    )
    assert claims["mailingList"][HOME].value is None


def test_a_kit_note_needs_a_quote_that_says_it() -> None:
    text = "Training is on Mondays at the boathouse, everyone welcome."
    claims = run(
        {
            "sport": {
                "kit_cost_note": {
                    "value": "Novices need generic non-baggy sports kit; no kit price is stated.",
                    "evidence_quote": text,
                }
            }
        },
        _home(text),
        sporty=True,
    )
    assert claims["sport.kitCostNote"][HOME].value is None


def test_feel_free_to_come_along_is_no_trials_reading() -> None:
    text = "Feel free to come along to any session."
    claims = run(
        {"trials": {"required": False, "note": "Come along.", "evidence_quote": text}},
        _home(text),
    )
    assert claims["trials"][HOME].value is None


def test_times_repeated_under_each_event_on_one_page_stay() -> None:
    text = (
        "Ceilidh, 7 Nov\n19:45\n21:15\nGoogle Calendar\nICS\n"
        "Workshop, 14 Nov\n19:45\n21:15\nGoogle Calendar\nICS\n"
        "Ball, 21 Nov\n19:45\n21:15\nGoogle Calendar\nICS"
    )
    (out,) = strip_site_chrome([PromptPage("events", "https://x.org/calendar", text)])
    assert out.text == text
