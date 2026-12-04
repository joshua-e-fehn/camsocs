"""An earlier model reading the model left out on a re-read is carried
forward while it is still true of its page (`enrich.carry_forward`), and
restated as not found otherwise. Fictional pages."""

from __future__ import annotations

from datetime import UTC, datetime

from camsocs_pipeline.claims import llm_field, llm_items_field, missing_field
from camsocs_pipeline.extract.org import same_semantics
from camsocs_pipeline.models.observation import FetchInfo, IdentityHints, Observation
from camsocs_pipeline.sources.websites.enrich import restate_readings

AT = datetime(2026, 12, 4, 4, 0, tzinfo=UTC)
JOIN = "https://bc.example.org/join"
HOME = "https://bc.example.org/"
TEXT = "Most of our rowers start as complete beginners. Morning outings 2-3 times per week."


def page(url: str, *fields, source_type: str = "society_website") -> Observation:
    return Observation(
        source_type=source_type,
        source_key=url,
        source_url=url,
        retrieved_at=AT,
        fetch=FetchInfo(http_status=200),
        entity_type="organisation",
        identity=IdentityHints(name="Quokka Boat Club"),
        entity_key="org-quokka-boat-club",
        fields=list(fields),
    )


def read(field: str, value: object, quote: str, version: str = "org_v1", text: str = TEXT):
    return llm_field(
        field, value, quote=quote, source_text=text, source_type="society_website",
        model="m", prompt_version=version, evidence="primary",
    )  # fmt: skip


def absent(field: str):
    obs = missing_field(field, "not_found", extractor="m2", evidence="primary", method="llm")
    obs.prompt_version = "org_v2"
    return obs


def test_a_reading_still_on_the_page_is_carried_not_retracted() -> None:
    earlier = [
        page(
            JOIN,
            read("beginnerFriendly", True, "Most of our rowers start as complete beginners."),
            read("timeCommitment", "2-3 outings a week", "Morning outings 2-3 times per week."),
        )
    ]
    now = [page(JOIN, absent("beginnerFriendly"), absent("timeCommitment"))]
    assert restate_readings(now, earlier, texts={JOIN: TEXT}) == 2
    fields = {f.field: f for f in now[0].fields}
    assert fields["beginnerFriendly"].value is True
    assert fields["beginnerFriendly"].quote_check == "exact"
    # The claim keeps the prompt version it was read under.
    assert fields["timeCommitment"].prompt_version == "org_v1"


def test_a_changed_page_still_retracts() -> None:
    earlier = [
        page(
            JOIN, read("beginnerFriendly", True, "Most of our rowers start as complete beginners.")
        )
    ]
    now = [page(JOIN, absent("beginnerFriendly"))]
    restate_readings(now, earlier, texts={JOIN: "Experienced rowers only."})
    (field,) = now[0].fields
    assert (field.status, field.missing_reason) == ("missing", "not_found")


def test_nothing_is_carried_over_a_changed_definition_or_a_new_value() -> None:
    # howToJoin changed its meaning in org_v2: an org_v1 reading is not carried.
    assert not same_semantics("howToJoin", "org_v1")
    assert same_semantics("howToJoin", "org_v2") and same_semantics("audiences", "org_v1")
    earlier = [
        page(
            JOIN, read("howToJoin", "Come along", "Most of our rowers start as complete beginners.")
        )
    ]
    now = [page(JOIN, absent("howToJoin"))]
    restate_readings(now, earlier, texts={JOIN: TEXT})
    assert now[0].fields[0].status == "missing"
    # A value the model gave on another page this run wins over the old one.
    earlier = [
        page(
            JOIN, read("beginnerFriendly", True, "Most of our rowers start as complete beginners.")
        )
    ]
    now = [
        page(JOIN, absent("beginnerFriendly")),
        page(
            HOME, read("beginnerFriendly", False, "Experienced only", "org_v2", "Experienced only")
        ),
    ]
    restate_readings(now, earlier, texts={JOIN: TEXT, HOME: "Experienced only"})
    assert now[0].fields[0].status == "missing"
    # An earlier reading whose quote was never on the page is not carried.
    earlier = [page(JOIN, read("beginnerFriendly", True, "Everyone is a beginner here"))]
    now = [page(JOIN, absent("beginnerFriendly"))]
    restate_readings(now, earlier, texts={JOIN: TEXT})
    assert now[0].fields[0].status == "missing"


def test_a_reading_carried_must_state_its_value_in_so_many_words() -> None:
    """The model may have dropped a reading because it over-read the page:
    "open to all" is no beginner-friendliness, "students" names no
    undergraduates. Only a quote that says the value is carried."""
    text = "The society is open to all. A home for Jewish students at Cambridge."
    earlier = [
        page(
            JOIN,
            read("beginnerFriendly", True, "The society is open to all.", text=text),
            read("audiences", ["undergraduates"], "A home for Jewish students", text=text),
            read("categories", ["faith"], "A home for Jewish students", text=text),
        )
    ]
    now = [page(JOIN, absent("beginnerFriendly"), absent("audiences"), absent("categories"))]
    assert restate_readings(now, earlier, texts={JOIN: text}) == 0
    assert all(f.status == "missing" for f in now[0].fields)


def test_a_list_reading_needs_every_part_of_its_quote() -> None:
    text = "Open to undergraduates and postgraduates. Morning outings for graduate students."

    def audiences(text: str):
        return llm_items_field(
            "audiences",
            [
                ("undergraduates", "Open to undergraduates"),
                ("postgraduates", "Morning outings for graduate students"),
            ],
            source_texts=[text], source_type="society_website", model="m",
            prompt_version="org_v1", evidence="primary",
        )  # fmt: skip

    earlier = [page(JOIN, audiences(text))]
    now = [page(JOIN, absent("audiences"))]
    restate_readings(now, earlier, texts={JOIN: text})
    assert now[0].fields[0].value == ["undergraduates", "postgraduates"]
    now = [page(JOIN, absent("audiences"))]
    restate_readings(now, earlier, texts={JOIN: "Open to undergraduates."})
    assert now[0].fields[0].status == "missing"


def test_a_stale_su_text_carries_no_dated_field() -> None:
    su = "https://www.cambridgesu.co.uk/organisation/1/"
    text = "Membership is £5 for the 2019-20 year. Most of our rowers start as complete beginners."
    earlier = [
        page(
            su,
            read("membership", {"tiers": []}, "Membership is £5", "org_v2", text),
            read(
                "beginnerFriendly",
                True,
                "Most of our rowers start as complete beginners.",
                "org_v2",
                text,
            ),
            source_type="su_profile",
        )
    ]
    now = [page(su, absent("membership"), absent("beginnerFriendly"), source_type="su_profile")]
    restate_readings(now, earlier, texts={su: text})
    fields = {f.field: f for f in now[0].fields}
    assert fields["membership"].status == "missing"
    assert fields["beginnerFriendly"].value is True
