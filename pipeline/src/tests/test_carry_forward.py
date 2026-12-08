"""An earlier model reading the model left out on a re-read is carried
forward while it is still true of its page (`enrich.carry_forward`), and
restated as not found otherwise. Fictional pages."""

from __future__ import annotations

from datetime import UTC, datetime

from camsocs_pipeline.claims import llm_field, llm_items_field, missing_field
from camsocs_pipeline.extract.org import same_semantics
from camsocs_pipeline.models.observation import FetchInfo, IdentityHints, Observation
from camsocs_pipeline.pipeline.load import STAGING_ONLY_INTERNAL
from camsocs_pipeline.sources.websites.enrich import (
    CARRIED,
    GRACED_FIELDS,
    REPLY,
    STATED_FIELDS,
    _quote_still_says,
    restate_readings,
)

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


def read(field: str, value: object, quote: str, version: str = "org_v2", text: str = TEXT):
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
    assert fields["timeCommitment"].prompt_version == "org_v2"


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
            JOIN,
            read(
                "howToJoin",
                "Come along",
                "Most of our rowers start as complete beginners.",
                "org_v1",
            ),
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
        )
    ]
    now = [page(JOIN, absent("beginnerFriendly"), absent("audiences"))]
    assert restate_readings(now, earlier, texts={JOIN: text}) == 0
    assert all(f.status == "missing" for f in now[0].fields)
    assert CARRIED not in now[0].internal


MEMBERSHIP = "We are always looking for new members and would be delighted to meet you."


def test_a_judgement_dropped_once_is_carried_and_noted() -> None:
    """ENG-361: the model read membership off the join page seven runs
    running, then left it out with the page unchanged. A judgement cannot be
    checked against its words, so one miss is not taken as a correction."""
    text = MEMBERSHIP + " " + TEXT
    earlier = [
        page(
            JOIN,
            read("membership", {"eligibility": "New members welcome"}, MEMBERSHIP, text=text),
            read("categories", ["sport"], "Most of our rowers", text=text),
        )
    ]
    now = [page(JOIN, absent("membership"), absent("categories"))]
    assert restate_readings(now, earlier, texts={JOIN: text}) == 2
    fields = {f.field: f for f in now[0].fields}
    assert fields["membership"].value == {"eligibility": "New members welcome"}
    assert fields["categories"].value == ["sport"]
    assert now[0].internal[CARRIED] == ["membership", "categories"]


def test_a_judgement_left_out_twice_running_is_retracted() -> None:
    text = MEMBERSHIP + " " + TEXT
    first = page(
        JOIN, read("membership", {"eligibility": "New members welcome"}, MEMBERSHIP, text=text)
    )
    second = page(JOIN, absent("membership"))
    restate_readings([second], [first], texts={JOIN: text})
    assert second.fields[0].value is not None and second.internal[CARRIED] == ["membership"]
    third = page(JOIN, absent("membership"))
    assert restate_readings([third], [first, second], texts={JOIN: text}) == 0
    (field,) = third.fields
    assert (field.status, field.missing_reason) == ("missing", "not_found")
    assert CARRIED not in third.internal
    # Once retracted it stays so: the latest earlier reading has no value.
    fourth = page(JOIN, absent("membership"))
    restate_readings([fourth], [first, second, third], texts={JOIN: text})
    assert fourth.fields[0].status == "missing"


def test_a_judgement_the_model_reads_again_gets_its_grace_back() -> None:
    text = MEMBERSHIP + " " + TEXT
    value = {"eligibility": "New members welcome"}
    first = page(JOIN, read("membership", value, MEMBERSHIP, text=text))
    second = page(JOIN, absent("membership"))
    restate_readings([second], [first], texts={JOIN: text})
    third = page(JOIN, read("membership", value, MEMBERSHIP, text=text))
    restate_readings([third], [first, second], texts={JOIN: text})
    fourth = page(JOIN, absent("membership"))
    assert restate_readings([fourth], [first, second, third], texts={JOIN: text}) == 1
    assert fourth.fields[0].value == value


def test_a_judgement_is_not_carried_off_a_changed_page_or_past_another_value() -> None:
    text = MEMBERSHIP + " " + TEXT
    earlier = [
        page(
            JOIN, read("membership", {"eligibility": "New members welcome"}, MEMBERSHIP, text=text)
        )
    ]
    now = [page(JOIN, absent("membership"))]
    restate_readings(now, earlier, texts={JOIN: "Membership is closed this year."})
    assert now[0].fields[0].status == "missing" and CARRIED not in now[0].internal
    other = "Membership is £10 a year."
    now = [
        page(JOIN, absent("membership")),
        page(HOME, read("membership", {"tiers": []}, other, text=other)),
    ]
    restate_readings(now, earlier, texts={JOIN: text, HOME: other})
    assert now[0].fields[0].status == "missing"


def replied(record: Observation, digest: str) -> Observation:
    record.internal[REPLY] = digest
    return record


def test_a_cached_replay_of_the_reply_that_dropped_it_is_no_second_miss() -> None:
    """A model leaves a value out only on a fresh reply (the prompt changed);
    an unchanged page replays that very reply from the cache next run."""
    text = MEMBERSHIP + " " + TEXT
    first = replied(
        page(
            JOIN, read("membership", {"eligibility": "New members welcome"}, MEMBERSHIP, text=text)
        ),
        "r1",
    )
    second = replied(page(JOIN, absent("membership")), "r2")
    restate_readings([second], [first], texts={JOIN: text})
    third = replied(page(JOIN, absent("membership")), "r2")  # replayed
    assert restate_readings([third], [first, second], texts={JOIN: text}) == 1
    assert third.fields[0].value is not None and third.internal[CARRIED] == ["membership"]
    fourth = replied(page(JOIN, absent("membership")), "r4")  # another reply drops it too
    restate_readings([fourth], [first, second, third], texts={JOIN: text})
    assert fourth.fields[0].status == "missing" and CARRIED not in fourth.internal


def test_links_addresses_and_chats_are_never_carried_as_judgements() -> None:
    text = "Sign up here to join the club. Join our mailing list."
    earlier = [
        page(
            JOIN,
            read(
                "joinUrl",
                "https://bc.example.org/form",
                "Sign up here to join the club.",
                text=text,
            ),
            read(
                "mailingList",
                {"signupUrl": "https://lists.example.org/bc"},
                "Join our mailing list.",
                text=text,
            ),
        )
    ]
    now = [page(JOIN, absent("joinUrl"), absent("mailingList"))]
    assert restate_readings(now, earlier, texts={JOIN: text}) == 0
    assert all(f.status == "missing" for f in now[0].fields)
    assert not GRACED_FIELDS & {"joinUrl", "termcardUrl", "mailingList", "chatChannels", "email"}


def test_a_document_quote_naming_this_runs_committee_is_not_carried() -> None:
    doc = "https://bc.example.org/constitution.pdf"
    quote = "Membership applications go to Quentin Quokka who keeps the register."
    text = quote + " The club is open to all members of the University."
    earlier = [
        page(doc, read("membership", {"eligibility": "Apply to the register"}, quote, text=text))
    ]
    home = page(HOME)
    home.broker["private_names"] = ["Quentin Quokka"]
    now = [page(doc, absent("membership")), home]
    restate_readings(
        now, earlier, texts={doc: text}, documents={doc: "constitution"}, dated_documents=set()
    )
    assert now[0].fields[0].status == "missing"


def test_the_markers_never_reach_the_organisation() -> None:
    assert {CARRIED, REPLY} <= STAGING_ONLY_INTERNAL
    assert not STATED_FIELDS & GRACED_FIELDS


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
            prompt_version="org_v2", evidence="primary",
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


def test_a_reading_made_under_an_older_prompt_is_not_carried() -> None:
    """The current prompt's not_found retracts what an older prompt read,
    even where the old quote is still on the page."""
    earlier = [
        page(
            JOIN,
            read(
                "beginnerFriendly",
                True,
                "Most of our rowers start as complete beginners.",
                "org_v1",
            ),
        )
    ]
    now = [page(JOIN, absent("beginnerFriendly"))]
    assert restate_readings(now, earlier, texts={JOIN: TEXT}) == 0
    assert now[0].fields[0].status == "missing"


def test_a_reading_a_later_run_retracted_stays_retracted() -> None:
    """Value, then retracted, then silent again: the retraction is the latest
    earlier claim, so nothing is carried back."""
    valued = page(
        JOIN, read("beginnerFriendly", True, "Most of our rowers start as complete beginners.")
    )
    retracted = page(JOIN, absent("beginnerFriendly"))
    now = [page(JOIN, absent("beginnerFriendly"))]
    restate_readings(now, [valued, retracted], texts={JOIN: TEXT})
    (field,) = now[0].fields
    assert (field.status, field.missing_reason) == ("missing", "not_found")
    # The other way round, the latest valued reading is still carried.
    now = [page(JOIN, absent("beginnerFriendly"))]
    restate_readings(now, [retracted, valued], texts={JOIN: TEXT})
    assert now[0].fields[0].value is True


def test_a_quote_that_misreads_or_contradicts_its_value_is_not_carried() -> None:
    no = [
        ("sport.genderCategories", ["open"], "Membership is open to all members of the club"),
        ("sport.genderCategories", ["open"], "Membership is open to all"),
        ("sport.genderCategories", ["open"], "Training is open to all abilities"),
        ("sport.genderCategories", ["women"], "We have no women's team this year"),
        ("audiences", ["public"], "Our events are not open to the public"),
        ("audiences", ["public"], "We also do public shows to raise money for charities."),
        ("audiences", ["own_college_only"], "Open to students from every college"),
        ("audiences", ["postgraduates"], "open to all undergraduates"),
        ("beginnerFriendly", True, "Sadly the squad is not suitable for beginners."),
        ("sport.venues", ["Wilberforce Road"], "Achilles vs Penn at Wilberforce Road"),
    ]
    for field, value, quote in no:
        assert not _quote_still_says(field, value, quote, quote), (field, quote)
    yes = [
        ("sport.genderCategories", ["open"], "Our crews are open to all genders"),
        ("sport.genderCategories", ["men", "women"], "We run men's and women's squads"),
        ("audiences", ["public"], "Members of the public are welcome at every concert"),
        ("audiences", ["postgraduates"], "Open to graduate students and postdocs"),
        ("audiences", ["beginners"], "No experience needed: beginners welcome"),
        ("beginnerFriendly", True, "No previous experience necessary"),
        ("beginnerFriendly", True, "Never rowed before? Beginners are very welcome"),
    ]
    for field, value, quote in yes:
        assert _quote_still_says(field, value, quote, quote), (field, quote)
