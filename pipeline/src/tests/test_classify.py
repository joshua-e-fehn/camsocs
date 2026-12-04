"""Classification (R2): sources first, deterministic rules next, the model
with quotes for the rest — and every reading restated. Every society here is
fictional."""

from __future__ import annotations

import re
from dataclasses import replace
from datetime import UTC, datetime
from typing import Any

import pytest

from camsocs_pipeline.claims import parser_field
from camsocs_pipeline.classify import PART, classify_records
from camsocs_pipeline.classify.llm import PROMPT_VERSION
from camsocs_pipeline.classify.profile import profiles_from
from camsocs_pipeline.classify.rules import (
    activity_rules,
    audience_rules,
    category_rules,
    college_in_name,
    type_and_level,
)
from camsocs_pipeline.extract.memo import LLMMemo
from camsocs_pipeline.models.observation import FieldObs, IdentityHints, Observation
from camsocs_pipeline.pipeline.coverage import coverage, format_coverage
from camsocs_pipeline.pipeline.sync import run_sync
from camsocs_pipeline.staging.store import RESOLVED, StagingStore
from tests.fakes import FakeLLM, invalid_reply

AT = datetime(2026, 10, 8, 2, 0, tzinfo=UTC)
COLLEGES = {"org-pembroke-college", "org-fitzwilliam-college"}
SU_DIRECTORY = "https://www.cambridgesu.co.uk/opportunities/societies/"


def record(
    source_type: str,
    key: str,
    name: str,
    *fields: FieldObs,
    source_key: str | None = None,
    url: str | None = None,
    **hints: Any,
) -> Observation:
    return Observation(
        source_type=source_type,
        source_key=source_key or key,
        source_url=url or f"https://{source_type.replace('_', '-')}.example/{key}",
        retrieved_at=AT,
        entity_type="organisation",
        identity=IdentityHints(name=name, known_key=key, **hints),
        entity_key=key,
        fields=[parser_field("name", name, extractor="test", evidence="primary"), *fields],
    )


def su_society(key: str, name: str, *, description: str | None = None) -> list[Observation]:
    """A society as the SU harvest stages it: directory entry and profile."""
    directory = record(
        "su_directory",
        key,
        name,
        parser_field(
            "registrations.su", {"registered": True}, extractor="test", evidence="primary"
        ),
        parser_field("suCategory", "Cultural & Faith", extractor="test", evidence="primary"),
        url=SU_DIRECTORY,
    )
    profile_fields = []
    if description:
        profile_fields.append(
            parser_field("description", description, extractor="test", evidence="primary")
        )
    profile = record("su_profile", key, name, *profile_fields)
    return [directory, profile]


def values(result, key: str) -> dict[str, list[FieldObs]]:
    out: dict[str, list[FieldObs]] = {}
    for staged in result.records:
        if staged.entity_key == key:
            for obs in staged.fields:
                out.setdefault(obs.field, []).append(obs)
    return out


# --- rules ---------------------------------------------------------------------------------


def test_a_registered_society_is_a_university_society_by_rule() -> None:
    result = classify_records(su_society("org-german-society", "German Society"))
    claims = values(result, "org-german-society")
    (org_type,) = claims["orgType"]
    (level,) = claims["level"]
    assert (org_type.value, org_type.status, org_type.method) == ("society", "inferred", "parser")
    assert (level.value, level.extractor) == ("university", "classify.registered_society")
    staged = next(r for r in result.records if r.entity_key == "org-german-society")
    assert (staged.source_type, staged.source_url) == ("su_directory", SU_DIRECTORY)
    assert claims["categories"][0].value == ["cultural_international"]


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("Pembroke Art Society", ("college_club", "college", ["org-pembroke-college"])),
        ("Fitz Swing Band", ("college_club", "college", ["org-fitzwilliam-college"])),
        ("Fitzwilliam Museum Society", ("society", "university", None)),
        ("Faculty of Education Research Students' Association", ("society", "department", None)),
        ("Journal of Political Affairs (Cambridge)", ("media", "university", None)),
    ],
)
def test_type_and_level_from_the_name(name: str, expected: tuple) -> None:
    (profile,) = profiles_from(su_society("org-x", name)).values()
    claims = {claim.field: claim.value for claim in type_and_level(profile, college_keys=COLLEGES)}
    assert (claims["orgType"], claims["level"], claims.get("collegeKeys")) == expected
    assert college_in_name("Fitzwilliam Museum Society") is None


def test_a_source_that_states_a_field_is_never_overruled() -> None:
    club = [
        *su_society("org-hockey-club", "Hockey Club"),
        record(
            "sport_az",
            "org-hockey-club",
            "Cambridge University Hockey Club",
            parser_field("orgType", "sports_club", extractor="test", evidence="primary"),
            parser_field("level", "university", extractor="test", evidence="primary"),
            parser_field("categories", ["sport"], extractor="test", evidence="primary"),
            parser_field(
                "registrations.sportsService", {"registered": True}, extractor="t",
                evidence="primary",
            ),
        ),
    ]  # fmt: skip
    claims = values(classify_records(club), "org-hockey-club")
    assert "orgType" not in claims and "level" not in claims and "categories" not in claims
    (activity,) = claims["activityTypes"]
    assert activity.value == ["training", "competitions"]


@pytest.mark.parametrize(
    ("name", "categories"),
    [
        ("Cambridge University Islamic Society", ["faith"]),
        ("Kazakh Society", ["cultural_international"]),
        ("Muay Thai Society", ["sport"]),
        ("Indian Classical Music Society", ["cultural_international", "music"]),
        ("Cuban Salsa Society", ["theatre_film_dance"]),
        ("Quokka Appreciation Society", None),
    ],
)
def test_categories_a_name_states(name: str, categories: list[str] | None) -> None:
    (profile,) = profiles_from(su_society("org-x", name)).values()
    claims = category_rules(profile)
    assert (claims[0].value if claims else None) == categories


@pytest.mark.parametrize(
    ("name", "audiences"),
    [
        ("Black Postgraduate Society", ["postgraduates"]),
        ("Graduate Course in Medicine Society", None),
        ("Women in Law Society", None),
        ("Black Girls' Space", ["women"]),
        ("LGBT+ Society", ["lgbtq"]),
        ("Watersprite: The Cambridge International Student Film Festival", None),
    ],
)
def test_audiences_only_as_the_name_says(name: str, audiences: list[str] | None) -> None:
    (profile,) = profiles_from(su_society("org-x", name)).values()
    claims = audience_rules(profile)
    assert (claims[0].value if claims else None) == audiences


def test_a_theatre_company_performs() -> None:
    company = record(
        "camdram", "org-x", "Example Players",
        parser_field("orgType", "theatre_company", extractor="t", evidence="secondary"),
    )  # fmt: skip
    (profile,) = profiles_from([company]).values()
    (claim,) = activity_rules(profile)
    assert (claim.value, claim.record.source_type) == (["performances"], "camdram")


def test_counterparts_and_defunct_entries_are_not_classified() -> None:
    company = record(
        "society_website", "org-acme", "Acme Ltd",
        parser_field("isCounterpart", True, extractor="t", evidence="secondary"),
    )  # fmt: skip
    test_soc = [
        *su_society("org-test-soc", "Test Soc"),
        record(
            "manual", "org-test-soc", "Test Soc",
            FieldObs(field="defunct", value=True, method="manual", evidence="primary",
                     extractor="resolve-decisions"),
            url="manual:pipeline/resolve-decisions.json",
        ),
    ]  # fmt: skip
    result = classify_records([company, *test_soc])
    assert result.records == []
    assert result.counts.get("organisations", 0) == 0


def test_an_su_closed_notice_yields_to_another_current_register() -> None:
    """ENG-286's "no longer active" notice speaks for the SU listing only: a
    club still on the Sports Service list (CUCC, 29 Nov 2026) or the Proctors'
    register is classified; one on no other register is not."""

    def closed(key: str, name: str, *others: Observation) -> list[Observation]:
        # Off the SU directory: only the re-read profile, with its notice.
        notice = parser_field(
            "defunct", True, extractor="su_profile.no_longer_active", evidence="primary"
        )
        return [record("su_profile", key, name, notice), *others]

    def listed(source_type: str, register: str, key: str, name: str) -> Observation:
        registration = parser_field(
            f"registrations.{register}", {"registered": True}, extractor="t", evidence="secondary"
        )
        return record(source_type, key, name, registration)

    records = [
        *closed("org-gone", "Gone Society"),
        *closed(
            "org-cricket",
            "Cricket Club",
            listed("sport_az", "sportsService", "org-cricket", "Cricket Club"),
        ),
        *closed(
            "org-robots",
            "Robotics Society",
            listed("proctors_register", "proctors", "org-robots", "Robotics Society"),
        ),
    ]
    # Still on the SU directory is no exception: the notice closes that listing.
    listed_but_closed, _ = su_society("org-listed", "Listed Society")
    closed_profile = record(
        "su_profile", "org-listed", "Listed Society",
        parser_field("defunct", True, extractor="su_profile.no_longer_active", evidence="primary"),
    )  # fmt: skip
    records += [listed_but_closed, closed_profile]
    profiles = profiles_from(records)
    assert profiles["org-listed"].defunct
    assert profiles["org-gone"].defunct
    assert not profiles["org-cricket"].defunct
    assert not profiles["org-robots"].defunct
    result = classify_records(records)
    assert result.counts["organisations"] == 2
    assert values(result, "org-robots").get("level")
    assert not values(result, "org-gone")


# --- the model -----------------------------------------------------------------------------


def _reply(text: str, answers: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """The fake model's answer: for every organisation block in the prompt
    whose name has an entry in `answers`."""
    out = []
    for ident, name in re.findall(r"## id: (o\d+)\nName: ([^\n]+)", text):
        if name in answers:
            out.append({"id": ident, **answers[name]})
    return {"organisations": out}


QUOKKA = "Quokka Appreciation Society"
QUOKKA_TEXT = "We meet weekly to watch quokka documentaries and run talks by zoologists."
ANSWERS = {
    QUOKKA: {
        "categories": [
            {"value": "hobbies_games", "evidence_quote": "watch quokka documentaries"},
            {"value": "science_tech", "evidence_quote": "talks by zoologists"},
        ],
        "activity_types": [{"value": "talks", "evidence_quote": "run talks by zoologists"}],
        "audiences": [{"value": "beginners", "evidence_quote": "absolute beginners welcome"}],
        "tags": ["quokkas", "Zoology", "not a tag!"],
        "languages": [{"value": "EN", "evidence_quote": ""}],
    },
    "Cambridge Quokka Review": {
        "org_type": {"value": "media", "evidence_quote": "a termly magazine"},
        "categories": [{"value": "media_publishing", "evidence_quote": "a termly magazine"}],
    },
}


def test_the_model_classifies_the_rest_with_checked_quotes(tmp_path) -> None:
    records = [
        *su_society("org-quokka", QUOKKA, description=QUOKKA_TEXT),
        *su_society("org-review", "Cambridge Quokka Review", description="A termly magazine."),
    ]  # fmt: skip
    llm = FakeLLM(lambda text, _tier: _reply(text, ANSWERS))
    memo = LLMMemo(tmp_path / "llm")
    result = classify_records(records, llm=llm, memo=memo)
    assert len(llm.calls) == 1 and llm.calls[0]["version"] == PROMPT_VERSION
    assert "type question: yes" in llm.calls[0]["text"]  # the review's name says "Review"

    quokka = values(result, "org-quokka")
    (categories,) = quokka["categories"]
    assert categories.value == ["hobbies_games", "science_tech"]
    # The quotes are on the page, but neither names its category: our
    # mapping of them is a judgement, so the list is inferred.
    assert (categories.method, categories.status, categories.quote_check) == (
        "llm",
        "inferred",
        "exact",
    )
    (audiences,) = quokka["audiences"]
    assert audiences.status == "inferred"  # its quote is on no text
    (tags,) = quokka["tags"]
    assert (tags.value, tags.status) == (["quokkas", "zoology"], "inferred")
    assert quokka["languages"][0].value == ["en"]
    profile_records = {r.source_type for r in result.records if r.entity_key == "org-quokka"}
    assert profile_records == {"su_directory", "su_profile"}

    review = values(result, "org-review")
    (org_type,) = review["orgType"]  # the model's quoted answer replaces the rule's
    assert (org_type.value, org_type.method, org_type.status) == ("media", "llm", None)
    # A quote that names the category itself keeps a model's list found.
    from camsocs_pipeline.classify.llm import names_category

    assert names_category("media_publishing", "a termly magazine")
    assert names_category("music", "our orchestra rehearses on Mondays")
    assert not names_category("theatre_film_dance", "we practise public speaking")

    # Cached per organisation: the next run asks nothing.
    again = FakeLLM(lambda text, _tier: _reply(text, ANSWERS))
    classify_records(records, llm=again, memo=memo)
    assert again.calls == []


class FallbackLLM(FakeLLM):
    """Answers as `LLMClient` does after the bulk model failed (ENG-23): the
    strong model's reply, with the bulk model it stood in for."""

    def complete_json(self, **kwargs: Any) -> Any:
        call = super().complete_json(**kwargs)
        return replace(call, model="strong-model-1", fallback_from="bulk-model-1")


def test_a_fallback_answer_carries_the_strong_model_and_is_cached_for_bulk(tmp_path) -> None:
    records = su_society("org-quokka", QUOKKA, description=QUOKKA_TEXT)
    memo = LLMMemo(tmp_path / "llm")
    llm = FallbackLLM(lambda text, _tier: _reply(text, ANSWERS))

    result = classify_records(records, llm=llm, memo=memo)

    (categories,) = values(result, "org-quokka")["categories"]
    assert categories.extractor == "strong-model-1"
    # Keyed on the bulk model the stage asked for: the next run asks nobody,
    # and still names the model that answered.
    again = FakeLLM(lambda text, _tier: _reply(text, ANSWERS))
    cached = classify_records(records, llm=again, memo=memo)
    assert again.calls == []
    (categories,) = values(cached, "org-quokka")["categories"]
    assert categories.extractor == "strong-model-1"


def test_a_failed_call_claims_nothing_and_retracts_nothing() -> None:
    records = su_society("org-quokka", QUOKKA, description=QUOKKA_TEXT)
    first = classify_records(records, llm=FakeLLM(lambda text, _: _reply(text, ANSWERS)))
    assert "categories" in values(first, "org-quokka")

    (before,) = values(first, "org-quokka")["categories"]

    # Nothing new is claimed and nothing retracted: the earlier reading is
    # claimed again as it was, so a later run can still retract it.
    failed = classify_records(records, first.records, llm=FakeLLM(lambda *_: invalid_reply()))
    assert failed.llm is not None and failed.llm.failed == 1
    assert values(failed, "org-quokka")["categories"] == [before]
    offline = classify_records(records, first.records, llm=None)
    assert values(offline, "org-quokka")["categories"] == [before]
    # Once the model answers without categories, the reading is retracted.
    answers = {QUOKKA: {k: v for k, v in ANSWERS[QUOKKA].items() if k != "categories"}}
    third = classify_records(
        records, failed.records, llm=FakeLLM(lambda text, _: _reply(text, answers))
    )
    (retracted,) = values(third, "org-quokka")["categories"]
    assert (retracted.value, retracted.missing_reason) == (None, "not_found")


def test_a_reading_no_longer_made_is_restated_as_not_found() -> None:
    records = su_society("org-german-society", "German Society")
    first = classify_records(records)
    (rule,) = values(first, "org-german-society")["categories"]
    assert rule.value == ["cultural_international"]

    # A website now categorises the society: the rule no longer claims, and
    # its earlier reading is superseded from the same record and method.
    enriched = record(
        "society_website", "org-german-society", "German Society",
        parser_field("categories", ["cultural_international", "academic"], extractor="t",
                     evidence="primary"),
    )  # fmt: skip
    second = classify_records([*records, enriched], first.records)
    (restated,) = values(second, "org-german-society")["categories"]
    assert (restated.value, restated.status, restated.missing_reason) == (
        None,
        "missing",
        "not_found",
    )
    assert (restated.method, restated.extractor) == ("parser", "classify.name_category")
    assert second.counts["restated"] == 1


def test_a_model_reading_no_source_now_states_is_not_withdrawn() -> None:
    records = su_society("org-quokka", QUOKKA, description=QUOKKA_TEXT)
    answers = {QUOKKA: {**ANSWERS[QUOKKA], "audiences": [
        {"value": "beginners", "evidence_quote": "watch quokka documentaries"}]}}  # fmt: skip
    first = classify_records(records, llm=FakeLLM(lambda text, _: _reply(text, answers)))
    assert values(first, "org-quokka")["audiences"][0].value == ["beginners"]

    # A website now gives the categories, activities and tags: the model is
    # not asked again, so its audiences reading stands (no other source
    # states audiences); its categories, now the website's, are restated.
    site = record(
        "society_website", "org-quokka", QUOKKA,
        parser_field("categories", ["science_tech"], extractor="t", evidence="primary"),
        parser_field("activityTypes", ["talks"], extractor="t", evidence="primary"),
        parser_field("tags", ["quokkas"], extractor="t", evidence="primary"),
    )  # fmt: skip
    llm = FakeLLM(lambda text, _: _reply(text, answers))
    second = classify_records([*records, site], first.records, llm=llm)
    assert llm.calls == []
    quokka = values(second, "org-quokka")
    # Claimed again (its quote is still on the SU text), so a later run
    # can still retract it.
    (audiences,) = quokka["audiences"]
    assert (audiences.value, audiences.quote_check) == (["beginners"], "exact")
    (categories,) = quokka["categories"]
    assert (categories.value, categories.missing_reason) == (None, "not_found")

    # Run 3: the site is gone and the model is asked again; its answer has
    # no audiences, so the reading kept in run 2 is retracted.
    no_audiences = {QUOKKA: {k: v for k, v in answers[QUOKKA].items() if k != "audiences"}}
    llm = FakeLLM(lambda text, _: _reply(text, no_audiences))
    third = classify_records(records, second.records, llm=llm)
    assert len(llm.calls) == 1
    (retracted,) = values(third, "org-quokka")["audiences"]
    assert (retracted.value, retracted.missing_reason) == (None, "not_found")


def test_an_unasked_model_reading_whose_quote_is_gone_is_restated() -> None:
    records = su_society("org-quokka", QUOKKA, description=QUOKKA_TEXT)
    answers = {QUOKKA: {**ANSWERS[QUOKKA], "audiences": [
        {"value": "beginners", "evidence_quote": "watch quokka documentaries"}]}}  # fmt: skip
    first = classify_records(records, llm=FakeLLM(lambda text, _: _reply(text, answers)))
    # The SU text changes and no longer has the quote; a site gives the
    # trigger fields, so the model is not asked.
    changed = su_society("org-quokka", QUOKKA, description="We host monthly zoology talks.")
    site = record(
        "society_website", "org-quokka", QUOKKA,
        parser_field("categories", ["science_tech"], extractor="t", evidence="primary"),
        parser_field("activityTypes", ["talks"], extractor="t", evidence="primary"),
        parser_field("tags", ["quokkas"], extractor="t", evidence="primary"),
    )  # fmt: skip
    llm = FakeLLM(lambda text, _: _reply(text, answers))
    second = classify_records([*changed, site], first.records, llm=llm)
    assert llm.calls == []
    (audiences,) = values(second, "org-quokka")["audiences"]
    assert (audiences.value, audiences.missing_reason) == (None, "not_found")


# --- the stage -------------------------------------------------------------------------------


def test_the_stage_stages_claims_beside_their_sources_and_ignores_its_own(make_settings) -> None:
    settings = make_settings()
    store = StagingStore(settings.staging_dir)
    store.write(RESOLVED, "20261008T000000Z-aaaaaa", su_society("org-chess", "Chess Club"))
    report = run_sync(settings=settings, stages=["classify"], dry_run=True)
    assert report.ok, report.summary()
    (staged,) = store.read_latest_part("su_directory", PART)
    assert staged.entity_key == "org-chess" and staged.is_keyed
    assert {f.field for f in staged.fields} == {"orgType", "level"}
    assert any("LLM not configured" in note for note in report.stages[0].notes)

    # Its own output is not a source: a second run claims the same, restates nothing.
    again = run_sync(settings=settings, stages=["classify"], dry_run=True)
    assert again.ok
    assert not any("restated" in note for note in again.stages[0].notes)
    assert {f.field for f in store.read_latest_part("su_directory", PART)[0].fields} == {
        "orgType",
        "level",
    }


# --- the offline coverage report ----------------------------------------------------------


def test_coverage_counts_listed_organisations_and_found_values() -> None:
    records = [
        *su_society("org-german-society", "German Society"),
        record(
            "society_website", "org-acme", "Acme Ltd",
            parser_field("isCounterpart", True, extractor="t", evidence="secondary"),
        ),
    ]  # fmt: skip
    before = coverage(records)
    assert (before.listed, before.counterparts, before.untyped) == (1, 1, 1)
    after = coverage([*records, *classify_records(records).records])
    assert (after.untyped, after.with_value["orgType"], after.found["orgType"]) == (0, 1, 0)
    assert after.with_value["categories"] == 1
    table = format_coverage(after, before)
    assert table[0].split() == ["before", "now"]
    assert any(line.startswith("orgType") for line in table)


def test_a_college_student_body_is_a_community_and_welfare_body() -> None:
    jcr = record(
        "society_website", "org-girton-college-jcr", "Girton College JCR",
        parser_field("orgType", "jcr", extractor="colleges.body_type", evidence="primary"),
        url="https://jcr.example/",
    )  # fmt: skip
    (profile,) = profiles_from([jcr]).values()
    (claim,) = category_rules(profile)
    assert (claim.value, claim.record.source_url) == (
        ["identity_wellbeing"],
        "https://jcr.example/",
    )


def test_a_society_whose_description_calls_it_a_newspaper_is_media() -> None:
    records = su_society(
        "org-the-quokka-student",
        "The Quokka Student",
        description="The Quokka Student is the university's independent student newspaper.",
    )
    claims = values(classify_records(records), "org-the-quokka-student")
    (org_type,) = claims["orgType"]
    assert (org_type.value, org_type.status) == ("media", "inferred")


@pytest.mark.parametrize(
    ("description", "org_type"),
    [
        (
            "TQS is an online and print magazine written by and for students. It covers news.",
            "media",
        ),
        ("We are one of the university's two student newspapers.", "media"),
        ("The Wombat is the city's oldest news publication run by students.", "media"),
        # What the society does, not what it is.
        ("The Wombat Society is a society that publishes a magazine each term.", "society"),
        ("We are a society for people who love zines and comics.", "society"),
        # Only the first sentence says what the society is.
        ("We are a debating society. Our termly magazine reports the debates.", "society"),
    ],
)
def test_only_a_first_sentence_that_says_it_is_a_publication_makes_media(
    description: str, org_type: str
) -> None:
    records = su_society("org-the-wombat", "The Wombat", description=description)
    (claim,) = values(classify_records(records), "org-the-wombat")["orgType"]
    assert claim.value == org_type


def test_a_publication_says_so_on_its_own_site() -> None:
    from camsocs_pipeline.models.observation import FieldObs as Obs

    quote = "The Wombat is the university's independent student newspaper, founded in 1947."
    site = record(
        "society_website", "org-the-wombat", "The Wombat",
        Obs(
            field="shortDescription", value="An independent student newspaper.", method="llm",
            evidence="primary", extractor="m", evidence_quote=quote, quote_check="exact",
        ),
        url="https://wombat.example/about",
    )  # fmt: skip
    records = [*su_society("org-the-wombat", "The Wombat"), site]
    (claim,) = values(classify_records(records), "org-the-wombat")["orgType"]
    assert claim.value == "media"
    # The claim stands on the page that says so.
    staged = next(
        r for r in classify_records(records).records if any(f.field == "orgType" for f in r.fields)
    )
    assert staged.source_url == "https://wombat.example/about"
    # A quote the check could not find on the page is no evidence.
    unchecked = site.model_copy(
        update={"fields": [site.fields[0].model_copy(update={"quote_check": "absent"})]}
    )
    records = [*su_society("org-the-wombat", "The Wombat"), unchecked]
    (claim,) = values(classify_records(records), "org-the-wombat")["orgType"]
    assert claim.value == "society"
