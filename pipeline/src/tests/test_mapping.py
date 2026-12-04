"""`ExtractionMapper` (sources/websites/mapping.py): what an LLM reading of a
site may claim, and with which status — offline, no network, no model."""

from __future__ import annotations

import json
from typing import Any

from camsocs_pipeline.claims import claims_for_observation
from camsocs_pipeline.extract.org import OrgCall, OrgExtraction
from camsocs_pipeline.extract.redact import Redactor, private_names, redact_claims
from camsocs_pipeline.models.observation import Observation
from camsocs_pipeline.models.wire import ClaimInput
from camsocs_pipeline.sources.base import FetchResult
from camsocs_pipeline.sources.websites.mapping import ExtractionMapper
from camsocs_pipeline.sources.websites.page import parse_page
from camsocs_pipeline.sources.websites.site import Fetched, SiteRecords, Target, TargetResult

HOME = "https://chess.example.org/"
ABOUT = "https://chess.example.org/about"


def page(kind: str, url: str, text: str) -> Fetched:
    result = FetchResult(
        url=url,
        final_url=url,
        outcome="fetched",
        status=200,
        fetched_at="2026-10-07T12:00:00+00:00",
        content=f"<html><body><main>{text}</main></body></html>".encode(),
        content_type="text/html",
    )
    return Fetched(kind, result, parse_page(url, result.text))


def run(
    reply: dict[str, Any], pages: list[Fetched] | None = None, *, sporty: bool = False
) -> dict[str, dict[str, Any]]:
    """field → {url: obs} for every claim the mapper made."""
    out: dict[str, dict[str, Any]] = {}
    for record in run_records(reply, pages, sporty=sporty):
        for obs in record.fields:
            out.setdefault(obs.field, {})[record.source_url] = obs
    return out


def posted_values(records: list[Observation]) -> dict[str, ClaimInput]:
    """field → the claim that would be posted (redacted by the rule, D1), for
    fields with a value."""
    claims = [claim for record in records for claim in claims_for_observation(record)]
    posted, _stats = redact_claims(claims, Redactor(), private=private_names(records))
    return {claim.field: claim for claim in posted if claim.value is not None}


def run_records(
    reply: dict[str, Any], pages: list[Fetched] | None = None, *, sporty: bool = False
) -> list[Observation]:
    """The observations the mapper made, one per page read."""
    pages = pages or [
        page(
            "home",
            HOME,
            "The Chess Club meets on Tuesdays in the Old Library. Beginners welcome.",
        ),
        page(
            "about",
            ABOUT,
            "Membership costs £10. Trials open on 4th October and close at "
            "various times before 17th October.",
        ),
    ]
    target = Target(key="org-chess", name="Chess Club", website=HOME)
    buckets = SiteRecords(target, "society_website")
    for fetched in pages:
        buckets.page(fetched)
    call = OrgCall(
        extraction=OrgExtraction.model_validate({"is_about_organisation": True, **reply}),
        model="bulk-model-1",
        prompt_version="org_v1",
        cached=False,
        seconds=0.0,
    )
    result = TargetResult(target)
    ExtractionMapper(target, pages, buckets, call, set(), [], result, sporty=sporty).map(
        call.extraction
    )
    return buckets.records


def test_a_summary_the_model_wrote_is_inferred_even_with_a_verbatim_quote() -> None:
    claims = run(
        {
            "description": {
                "value": "The club runs weekly chess evenings for players of every level.",
                "evidence_quote": "The Chess Club meets on Tuesdays in the Old Library.",
            },
            "short_description": {
                "value": "The Chess Club meets on Tuesdays in the Old Library.",
                "evidence_quote": "The Chess Club meets on Tuesdays in the Old Library.",
            },
        }
    )
    description = claims["description"][HOME]
    assert description.quote_check == "exact" and description.status == "inferred"
    # Copied from the page: found.
    assert claims["shortDescription"][HOME].status is None


def test_every_llm_field_is_restated_on_every_page_read() -> None:
    claims = run(
        {
            "categories": [{"value": "hobbies_games", "evidence_quote": "The Chess Club meets"}],
        }
    )
    # The value on the page that holds its quote; not_found on the other page,
    # which replaces anything an older reading attributed there.
    assert claims["categories"][HOME].value == ["hobbies_games"]
    assert claims["categories"][ABOUT].missing_reason == "not_found"
    assert claims["audiences"][ABOUT].missing_reason == "not_found"
    assert claims["audiences"][HOME].method == "llm"


def test_a_value_withheld_for_an_address_is_not_published_not_absent() -> None:
    claims = run(
        {
            "how_to_join": {
                "value": "Email jane.doe@example.org to join.",
                "evidence_quote": "Beginners welcome.",
            },
        }
    )
    assert claims["howToJoin"][HOME].value is None
    assert claims["howToJoin"][HOME].missing_reason == "not_published"
    assert claims["howToJoin"][ABOUT].missing_reason == "not_found"


def test_a_text_naming_a_committee_member_is_redacted_on_the_way_out() -> None:
    # D1: kept as the page wrote it in staging, published with the role.
    records = run_records(
        {
            "committee": [
                {"name": "Jane Doe", "role": "President", "evidence_quote": "Beginners welcome."}
            ],
            "how_to_join": {
                "value": "Email Jane Doe to join.",
                "evidence_quote": "Beginners welcome.",
            },
        }
    )
    staged = {o.field: o for r in records for o in r.fields if o.value is not None}
    assert staged["howToJoin"].value == "Email Jane Doe to join."
    assert records[0].broker["private_names"] == ["Jane Doe"]
    posted = posted_values(records)
    assert posted["howToJoin"].value == "Email the committee to join."
    assert posted["howToJoin"].value_raw == "Email Jane Doe to join."
    assert posted["howToJoin"].status == "inferred"  # the reading's status is kept


def test_membership_text_is_filtered_and_an_unstated_period_left_out() -> None:
    claims = run(
        {
            "committee": [
                {"name": "Jane Doe", "role": "Treasurer", "evidence_quote": "Beginners welcome."}
            ],
            "membership": {
                "tiers": [
                    {"label": "Membership", "price_pence": 1000, "period": "year"},
                    {"label": "Pay Jane Doe", "price_pence": 500, "period": "term"},
                    {"label": "Life", "price_pence": 3000, "period": "life", "note": "ask x@y.org"},
                ],
                "bursary_note": "Contact Jane Doe for help.",
                "evidence_quote": "Membership costs £10.",
            },
        }
    )
    membership = claims["membership"][ABOUT].value
    # "£10 membership" says no period: none is invented.
    assert membership["tiers"][0] == {"label": "Membership", "pricePence": 1000}
    # An address drops the note; a committee member's name stays for the
    # load step's redaction (D1).
    assert [tier["label"] for tier in membership["tiers"]] == ["Membership", "Pay Jane Doe", "Life"]
    assert membership["tiers"][2] == {"label": "Life", "period": "life", "pricePence": 3000}
    assert membership["bursaryNote"] == "Contact Jane Doe for help."


def test_membership_texts_are_redacted_on_the_way_out() -> None:
    records = run_records(
        {
            "committee": [
                {"name": "Jane Doe", "role": "Treasurer", "evidence_quote": "Beginners welcome."}
            ],
            "membership": {
                "tiers": [
                    {"label": "Membership", "price_pence": 1000, "period": "year"},
                    {"label": "Pay Jane Doe", "price_pence": 500, "period": "term"},
                ],
                "bursary_note": "Contact Jane Doe for help.",
                "evidence_quote": "Membership costs £10.",
            },
        }
    )
    posted = posted_values(records)["membership"]
    assert [tier["label"] for tier in posted.value["tiers"]] == [
        "Membership",
        "Pay someone",
    ]
    assert posted.value["bursaryNote"] == "Contact the committee for help."
    assert "Jane Doe" not in json.dumps(posted.value)
    assert "Jane Doe" in (posted.value_raw or "")


def test_trial_dates_are_kept_as_written_never_cut() -> None:
    written = "open on 4th October and close at various times before 17th October"
    long_entry = "open on 4th October " + "and then again " * 10
    claims = run(
        {
            "trials": {
                "required": True,
                "dates": [written, long_entry],
                "evidence_quote": "Trials open on 4th October",
            }
        }
    )
    assert claims["trials"][ABOUT].value["dates"] == [written]


def test_trial_terms_and_whom_they_are_for_the_page_does_not_say_are_not_found() -> None:
    text = "Trials are held at the start of the season."
    claims = run(
        {
            "trials": {
                "required": True,
                "applies_to": "the Blues squad",
                "dates": ["in Michaelmas"],
                "evidence_quote": text,
            }
        },
        [page("home", HOME, "Chess Club. " + text)],
    )
    obs = claims["trials"][HOME]
    assert "dates" not in obs.value  # "Michaelmas" is not on the page
    assert obs.value["appliesTo"] == "the Blues squad"
    assert obs.status == "inferred"  # nor is "the Blues squad"


def test_trial_terms_the_page_says_are_found() -> None:
    text = "Trials for the Blues squad are held in Michaelmas."
    claims = run(
        {
            "trials": {
                "required": True,
                "applies_to": "the Blues squad",
                "dates": ["in Michaelmas"],
                "evidence_quote": text,
            }
        },
        [page("home", HOME, "Chess Club. " + text)],
    )
    obs = claims["trials"][HOME]
    assert obs.value == {
        "required": True,
        "dates": ["in Michaelmas"],
        "appliesTo": "the Blues squad",
    }
    assert obs.status is None


def test_a_chat_how_to_join_the_page_does_not_say_is_left_out() -> None:
    text = "Join our WhatsApp group for updates."
    claims = run(
        {
            "chat_channels": [
                {
                    "platform": "whatsapp",
                    "how_to_join": "Email the Secretary to be added",
                    "evidence_quote": text,
                }
            ]
        },
        [page("home", HOME, "Chess Club. " + text)],
    )
    assert claims["chatChannels"][HOME].value == [{"platform": "whatsapp"}]


def _mailing_list(html: str, signup_url: str, quote: str) -> Any:
    from camsocs_pipeline.sources.websites.enrich import _prompt_links

    home = page("home", HOME, html)
    target = Target(key="org-chess", name="Chess Club", website=HOME)
    buckets = SiteRecords(target, "society_website")
    buckets.page(home)
    reply = {
        "is_about_organisation": True,
        "mailing_list": {"signup_url": signup_url, "evidence_quote": quote},
    }
    call = OrgCall(
        extraction=OrgExtraction.model_validate(reply),
        model="bulk-model-1",
        prompt_version="org_v1",
        cached=False,
        seconds=0.0,
    )
    links = _prompt_links([home])
    assert any(link.url.rstrip("/") == signup_url.rstrip("/") for link in links)
    ExtractionMapper(target, [home], buckets, call, set(), links, TargetResult(target)).map(
        call.extraction
    )
    return next(o for r in buckets.records for o in r.fields if o.field == "mailingList")


def test_a_persons_whatsapp_number_or_a_shortener_is_no_mailing_list_signup() -> None:
    for url in ("https://wa.me/447700900123", "https://bit.ly/chess-list"):
        obs = _mailing_list(
            f'Chess Club. Our mailing list: <a href="{url}">Sign up by messaging us</a> '
            "to get weekly updates.",
            url,
            "Our mailing list: Sign up by messaging us to get weekly updates.",
        )
        assert obs.value is None


def test_a_mailing_list_form_or_a_page_of_the_site_is_a_signup() -> None:
    for url in ("https://forms.gle/abc123", f"{HOME}newsletter"):
        obs = _mailing_list(
            f'Chess Club. Our mailing list: <a href="{url}">Sign up here</a> for weekly updates.',
            url,
            "Our mailing list: Sign up here for weekly updates.",
        )
        assert obs.value == {"platform": "other", "signupUrl": url}


SPORT_PAGES = [
    page(
        "home",
        HOME,
        "Men's and women's squads train at Fenner's on Wednesdays. "
        "Kit is provided for your first term; after that a club shirt costs £25.",
    )
]
SPORT_REPLY = {
    "sport": {
        "gender_categories": [
            {"value": "men", "evidence_quote": "Men's and women's squads"},
            {"value": "women", "evidence_quote": "Men's and women's squads"},
            {"value": "nonbinary", "evidence_quote": "Men's and women's squads"},
        ],
        "venues": [
            {"value": "Fenner's", "evidence_quote": "train at Fenner's on Wednesdays"},
            {"value": "The Pavilion", "evidence_quote": "train at Fenner's on Wednesdays"},
        ],
        "kit_cost_note": {
            "value": "Kit is provided for your first term; after that a club shirt costs £25.",
            "evidence_quote": "Kit is provided for your first term",
        },
    }
}


def test_a_sports_club_reading_claims_genders_venues_on_the_page_and_kit() -> None:
    claims = run(SPORT_REPLY, SPORT_PAGES, sporty=True)
    genders = claims["sport.genderCategories"][HOME]
    assert genders.value == ["men", "women"] and genders.status != "inferred"
    # A venue the pages never name is the model's, so it is dropped.
    assert claims["sport.venues"][HOME].value == ["Fenner's"]
    kit = claims["sport.kitCostNote"][HOME]
    assert kit.value.startswith("Kit is provided") and kit.status != "inferred"


def test_a_vague_venue_and_a_kit_note_that_states_nothing_are_dropped() -> None:
    pages = [
        page(
            "home",
            HOME,
            "Training in Cambridge at college venues and at Fenner's. "
            "Novices wear sports kit; no kit price is stated.",
        )
    ]
    reply = {
        "sport": {
            "venues": [
                {"value": "Cambridge", "evidence_quote": "Training in Cambridge"},
                {"value": "college venues", "evidence_quote": "at college venues"},
                {"value": "Fenner's", "evidence_quote": "at Fenner's"},
            ],
            "kit_cost_note": {
                "value": "Novices wear sports kit; no kit price is stated.",
                "evidence_quote": "no kit price is stated",
            },
        }
    }
    claims = run(reply, pages, sporty=True)
    assert claims["sport.venues"][HOME].value == ["Fenner's"]
    assert claims["sport.kitCostNote"][HOME].value is None


def test_sport_fields_are_neither_claimed_nor_restated_for_other_groups() -> None:
    claims = run(SPORT_REPLY, SPORT_PAGES)
    assert not any(name.startswith("sport.") for name in claims)


def test_a_sports_club_reading_without_sport_facts_restates_them_absent() -> None:
    claims = run({}, SPORT_PAGES, sporty=True)
    for name in ("sport.genderCategories", "sport.venues", "sport.kitCostNote"):
        assert claims[name][HOME].value is None
        assert claims[name][HOME].missing_reason == "not_found"


def test_the_sport_fields_are_added_to_a_sports_clubs_prompt_only() -> None:
    from camsocs_pipeline.extract.org import SPORT_FIELDS, PromptPage, render_prompt

    pages = [PromptPage("home", HOME, "We play hockey.")]
    plain = render_prompt(name="Hockey Club", context=[], pages=pages, links=[])
    sport = render_prompt(name="Hockey Club", context=[], pages=pages, links=[], sporty=True)
    assert "$sport_fields" not in plain and "gender_categories" not in plain
    assert sport == plain.replace(
        "Never copy an invite link.", "Never copy an invite link." + SPORT_FIELDS, 1
    )


def test_a_chat_invite_is_never_a_join_link() -> None:
    from camsocs_pipeline.sources.websites.page import Link

    target = Target(key="org-chess", name="Chess Club", website=HOME)
    pages = [page("home", HOME, "Join our WhatsApp group to play.")]
    buckets = SiteRecords(target, "society_website")
    for fetched in pages:
        buckets.page(fetched)
    reply = {"join_url": {"value": "https://chat.whatsapp.com/AbC", "evidence_quote": "Join"}}
    call = OrgCall(
        extraction=OrgExtraction.model_validate({"is_about_organisation": True, **reply}),
        model="bulk-model-1",
        prompt_version="org_v1",
        cached=False,
        seconds=0.0,
    )
    links = [Link("https://chat.whatsapp.com/AbC", "Join our WhatsApp", "main")]
    ExtractionMapper(target, pages, buckets, call, set(), links, TargetResult(target)).map(
        call.extraction
    )
    join = [o for r in buckets.records for o in r.fields if o.field == "joinUrl"]
    assert all(o.value is None for o in join)
