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
    OrgExtraction,
    PromptPage,
    _cut,
    budget_pages,
    render_prompt,
    strip_site_chrome,
)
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
    text = "To join your year Whatsapp group chat, contact the HUS for the link & approval!"
    claims = run(
        {
            "chat_channels": [
                {
                    "platform": "whatsapp",
                    "how_to_join": "Contact the HUS for the link.",
                    "evidence_quote": text,
                },
                {"platform": "whatsapp", "evidence_quote": text},
            ]
        },
        _home(text),
    )
    obs = claims["chatChannels"][HOME]
    assert obs.value == [{"platform": "whatsapp", "howToJoin": "Contact the HUS for the link."}]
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
    text = "The society has a Discord. Ask a committee member for access."
    claims = run(
        {
            "chat_channels": [
                {
                    "platform": "discord",
                    "how_to_join": "https://discord.gg/abc",
                    "evidence_quote": "The society has a Discord.",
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
