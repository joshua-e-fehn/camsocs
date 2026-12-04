"""Model readings the mapper now keeps (the 2026-12-04 harvest's misses):
how to join a body everyone belongs to, trials named by a taster word, a
mailing list's own sentence, and a JCR's or MCR's own chat. Fictional pages."""

from __future__ import annotations

from typing import Any

from camsocs_pipeline.extract.org import OrgCall, OrgExtraction
from camsocs_pipeline.sources.websites.enrich import body_chats_readable, chats_readable
from camsocs_pipeline.sources.websites.mapping import ExtractionMapper
from camsocs_pipeline.sources.websites.site import SiteRecords, Target, TargetResult
from tests.test_mapping import HOME, page, run


def _home(text: str) -> list[Any]:
    return [page("home", HOME, text)]


# --- how to join ---------------------------------------------------------------------------


def test_automatic_membership_quote_says_how_to_join() -> None:
    text = "You automatically become a member if you are a postgraduate student at the College."
    claims = run(
        {
            "membership": {
                "eligibility": "Postgraduate students at the College.",
                "automatic": True,
                "evidence_quote": text,
            }
        },
        _home(text),
    )
    obs = claims["howToJoin"][HOME]
    assert obs.value == text
    assert obs.status != "inferred"


def test_a_welcome_or_a_priced_membership_is_no_automatic_how_to_join() -> None:
    for text in (
        "You do not automatically become a member of the club by attending sessions.",
        "Students are not automatically members; you must register via the SU shop.",
        "Membership isn't automatic: sign up online.",
        "All students are welcome to become members of the club.",
        "Members automatically receive the newsletter; membership costs £5 a year.",
    ):
        claims = run(
            {"membership": {"eligibility": "Students.", "evidence_quote": text}}, _home(text)
        )
        assert claims["howToJoin"][HOME].value is None, text


def test_the_models_own_how_to_join_is_not_replaced() -> None:
    text = "All undergraduates are automatically members. Sign up at the freshers' fair."
    claims = run(
        {
            "how_to_join": {"value": "Sign up at the freshers' fair.", "evidence_quote": text},
            "membership": {"automatic": True, "evidence_quote": text},
        },
        _home(text),
    )
    assert claims["howToJoin"][HOME].value == "Sign up at the freshers' fair."


# --- trials ------------------------------------------------------------------------------


def test_taster_words_make_a_no_trials_reading_useful() -> None:
    for text in (
        "Novices get to attend a tubbing session on the river.",
        "The first two weeks of training are completely free!",
        "Come to our open evening in the boathouse.",
    ):
        claims = run(
            {
                "trials": {
                    "required": False,
                    "note": "Newcomers start here.",
                    "evidence_quote": text,
                }
            },
            _home(text),
        )
        assert claims["trials"][HOME].value == {"required": False, "note": "Newcomers start here."}


# --- mailing list ------------------------------------------------------------------------


def test_a_bare_domain_in_a_how_to_join_is_no_link() -> None:
    text = "Keep a look out for the Email Bulletin, arriving in your cam.ac.uk inbox every Sunday!"
    how = "The Email Bulletin arrives in your cam.ac.uk inbox every Sunday."
    claims = run({"mailing_list": {"how_to_join": how, "evidence_quote": text}}, _home(text))
    assert claims["mailingList"][HOME].value == {"platform": "other", "howToJoin": how}
    # A domain with a path is a link, and is never kept.
    text = "Join our mailing list at tiny.cc/chesslist for news."
    how = "Join at tiny.cc/chesslist."
    claims = run({"mailing_list": {"how_to_join": how, "evidence_quote": text}}, _home(text))
    assert claims["mailingList"][HOME].value is None


def test_a_quote_that_says_how_to_get_on_the_list_is_its_how_to_join() -> None:
    text = "Sign up to our mailing list at the freshers' fair to hear about every event."
    claims = run({"mailing_list": {"evidence_quote": text}}, _home(text))
    obs = claims["mailingList"][HOME]
    assert obs.value == {"platform": "other", "howToJoin": text}
    assert obs.status != "inferred"
    # A quote that only names the list, or gives an address, says no route.
    for text in (
        "Our mailing list goes out on Mondays.",
        "Email secretary@chess.example.org to join our mailing list.",
    ):
        claims = run({"mailing_list": {"evidence_quote": text}}, _home(text))
        assert claims["mailingList"][HOME].value is None, text


# --- a JCR's or MCR's own chat -------------------------------------------------------------


def _jcr_chats(text: str, platform: str = "whatsapp") -> list[Any]:
    pages = _home(text)
    target = Target(key="org-x-mcr", name="X College MCR", website=HOME, org_type="mcr")
    buckets = SiteRecords(target, "society_website")
    for fetched in pages:
        buckets.page(fetched)
    call = OrgCall(
        extraction=OrgExtraction.model_validate(
            {
                "is_about_organisation": True,
                "chat_channels": [{"platform": platform, "evidence_quote": text}],
            }
        ),
        model="m",
        prompt_version="org_v2",
        cached=False,
        seconds=0.0,
    )
    ExtractionMapper(
        target,
        pages,
        buckets,
        call,
        set(),
        [],
        TargetResult(target),
        chats=chats_readable(HOME, target),
        body_chats=body_chats_readable(HOME, target),
    ).map(call.extraction)
    return [o.value for r in buckets.records for o in r.fields if o.field == "chatChannels"]


def test_an_mcrs_own_chat_is_read_on_its_own_site() -> None:
    text = "Hear about events through our weekly bulletin or the X College MCR WhatsApp group."
    assert _jcr_chats(text) == [[{"platform": "whatsapp"}]]


def test_chats_an_mcr_lists_for_others_are_still_not_its_own() -> None:
    for text in (
        "The Chess Society WhatsApp group is open to all.",
        "To join your year WhatsApp group chat, contact the MCR.",
        "Join the MCR Football WhatsApp group.",
    ):
        assert _jcr_chats(text) == [None], text


# --- the SU text --------------------------------------------------------------------------


def test_a_quote_of_the_su_markdown_read_as_prose_is_verified() -> None:
    from camsocs_pipeline.sources.websites.mapping import strip_markdown

    md = "**The Weekly Round** meets on _Thursdays_ at 8pm in the [Old Hall](https://x.org/h)."
    assert strip_markdown(md) == "The Weekly Round meets on Thursdays at 8pm in the Old Hall."
    assert strip_markdown("snake_case_name stays") == "snake_case_name stays"
