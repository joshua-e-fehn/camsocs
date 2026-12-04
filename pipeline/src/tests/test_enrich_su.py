"""The SU profile's text read by the org model (enrich), in a call of its own
(never beside a society's pages). What it gives is the SU profile's
(`su_profile`, secondary), only for the practical fields, and the society's
own pages outrank it."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx
import respx

from camsocs_pipeline.claims import parser_field
from camsocs_pipeline.classify.profile import profiles_from
from camsocs_pipeline.models.observation import IdentityHints, Observation
from camsocs_pipeline.sources.websites.enrich import (
    Enricher,
    Target,
    TargetResult,
    su_text,
    targets_from,
)
from camsocs_pipeline.sources.websites.mapping import SU_FIELDS
from camsocs_pipeline.sources.websites.site import SuText
from tests.test_enrich import AT, LLM_BASE, completion, html, llm_client, polite

SU = "https://www.cambridgesu.co.uk"
PROFILE = f"{SU}/organisation/4242/"
SITE = "https://quokka.example"
SU_DESCRIPTION = (
    "The Quokka Society brings together fans of small marsupials.\n\n"
    "Membership is free and open to all students. "
    "We meet on Thursdays at 7pm in the Old Library. "
    "Categories of fun include games and walks."
)


def su_target(**overrides: Any) -> Target:
    values: dict[str, Any] = {
        "key": "org-quokka-society",
        "name": "Quokka Society",
        "su": SuText(url=PROFILE, text=SU_DESCRIPTION, retrieved_at=AT),
    }
    values.update(overrides)
    return Target(**values)


def mock_su_robots(net: respx.MockRouter, robots: str = "User-agent: *\nAllow: /\n") -> None:
    net.get(f"{SU}/robots.txt").respond(200, text=robots)


SU_REPLY: dict[str, Any] = {
    "is_about_organisation": True,
    "membership": {
        "tiers": [{"label": "Membership", "period": "free"}],
        "evidence_quote": "Membership is free and open to all students.",
    },
    "sessions": [
        {
            "title": "Weekly meeting",
            "day": "thursday",
            "start_time": "19:00",
            "venue": "Old Library",
            "evidence_quote": "We meet on Thursdays at 7pm in the Old Library.",
        }
    ],
    # Classify's to read from the SU text: never claimed here.
    "categories": [{"value": "hobbies_games", "evidence_quote": "Categories of fun include games"}],
    "description": {
        "value": "The Quokka Society brings together fans of small marsupials.",
        "evidence_quote": "The Quokka Society brings together fans of small marsupials.",
    },
    "committee": [
        {"name": "Quinn Quokka", "role": "President", "evidence_quote": "fans of small"},
    ],
}


def records(result: TargetResult, source_type: str) -> list[Observation]:
    rows = result.su_profile if source_type == "su_profile" else result.website
    return [r for r in rows if r.source_type == source_type]


def org_fields(rows: list[Observation]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for record in rows:
        if record.entity_type == "organisation":
            for obs in record.fields:
                out.setdefault(obs.field, obs)
    return out


# --- targets -------------------------------------------------------------------------------


def su_profile_record(key: str, name: str, *texts: tuple[str, str], **hints: Any) -> Observation:
    return Observation(
        source_type="su_profile",
        source_key=key,
        source_url=f"{SU}/organisation/{key}/",
        retrieved_at=AT,
        entity_type="organisation",
        identity=IdentityHints(name=name, known_key=key, **hints),
        entity_key=key,
        fields=[
            parser_field("name", name, extractor="su_profile.name", evidence="primary"),
            *(
                parser_field(field, value, extractor="su_profile.x", evidence="primary")
                for field, value in texts
            ),
        ],
    )


def test_an_organisation_with_only_su_text_is_a_target() -> None:
    targets, _notes = targets_from(
        [
            su_profile_record(
                "org-a",
                "A Society",
                ("shortDescription", "We play chess."),
                ("description", "We play chess. Every Monday at 7pm."),
            ),
            su_profile_record("org-b", "B Society"),  # no text, no site
            su_profile_record(
                "org-bank", "Big Bank", ("description", "We lend money."), org_type="company"
            ),
        ]
    )
    assert [t.key for t in targets] == ["org-a"]
    su = targets[0].su
    assert su is not None
    assert su.url == f"{SU}/organisation/org-a/"
    # The short description opens the long one: read once.
    assert su.text == "We play chess. Every Monday at 7pm."
    assert targets[0].website is None and targets[0].linktree is None


def test_su_text_joins_a_short_description_the_long_one_does_not_hold() -> None:
    su = su_text(
        [
            su_profile_record(
                "org-a", "A", ("shortDescription", "Chess."), ("description", "Mondays.")
            )
        ]
    )
    assert su is not None and su.text == "Chess.\n\nMondays."
    # Only the harvest's own words: an LLM reading of the SU text is no source.
    record = su_profile_record("org-a", "A")
    record.fields.append(
        parser_field("description", "x", extractor="m", evidence="secondary").model_copy(
            update={"method": "llm"}
        )
    )
    assert su_text([record]) is None


# --- the SU text alone -----------------------------------------------------------------------


def test_su_text_alone_is_read_and_attributed_to_the_su_profile(
    tmp_path: Path, net: respx.MockRouter
) -> None:
    mock_su_robots(net)
    llm = net.post(f"{LLM_BASE}/chat/completions").mock(return_value=completion(SU_REPLY))
    result = Enricher(polite(tmp_path), llm_client(), cache_dir=tmp_path / "cache").enrich(
        su_target()
    )
    assert llm.call_count == 1
    prompt = json.loads(llm.calls[0].request.content)["messages"][-1]["content"]
    assert f"su_profile | {PROFILE}" in prompt
    assert result.su_read
    assert result.website == []
    rows = records(result, "su_profile")
    fields = org_fields(rows)
    membership = fields["membership"]
    assert membership.value == {"tiers": [{"label": "Membership", "period": "free"}]}
    assert membership.evidence == "secondary"
    assert membership.quote_check in ("exact", "normalised")
    assert rows[0].source_url == PROFILE
    # Descriptions are the harvest's, categories classify's: not claimed,
    # not even restated (another reading of the same profile owns them).
    for name in ("description", "categories", "tags", "shortDescription", "joinUrl"):
        assert name not in fields
    # The practical fields the text did not give are restated as not found.
    assert fields["trials"].missing_reason == "not_found"
    assert fields["trials"].evidence == "secondary"
    # No committee member is read off SU text; their names stay private.
    assert "people" not in rows[0].broker
    sessions = [r for r in rows if r.entity_type == "session"]
    assert len(sessions) == 1
    session = {f.field: f for f in sessions[0].fields}
    assert session["dayOfWeek"].value == 4
    assert session["startTime"].value == "19:00"
    assert session["venueText"].value == "Old Library"
    assert all(f.evidence == "secondary" for f in sessions[0].fields)
    assert sessions[0].source_type == "su_profile"


def test_su_text_without_a_cue_is_not_sent(tmp_path: Path, net: respx.MockRouter) -> None:
    llm = net.post(f"{LLM_BASE}/chat/completions").mock(return_value=completion(SU_REPLY))
    target = su_target(su=SuText(url=PROFILE, text="We like marsupials a lot.", retrieved_at=AT))
    result = Enricher(polite(tmp_path), llm_client()).enrich(target)
    assert llm.call_count == 0
    assert not result.su_read
    # Read by rule: it states none of the SU fields, so what an earlier
    # reading took from it is restated as not found.
    (record,) = result.su_profile
    assert record.source_url == PROFILE and record.source_type == "su_profile"
    assert {f.field for f in record.fields} == set(SU_FIELDS)
    assert all(
        f.value is None and f.missing_reason == "not_found" and f.method == "llm"
        for f in record.fields
    )


def test_an_su_text_that_dropped_its_price_retracts_the_old_reading(
    tmp_path: Path, net: respx.MockRouter
) -> None:
    from camsocs_pipeline.sources.websites.enrich import restate_readings

    mock_su_robots(net)
    net.post(f"{LLM_BASE}/chat/completions").mock(return_value=completion(SU_REPLY))
    earlier = Enricher(polite(tmp_path / "a"), llm_client()).enrich(su_target()).su_profile
    assert org_fields(earlier)["membership"].value is not None
    target = su_target(su=SuText(url=PROFILE, text="We like marsupials a lot.", retrieved_at=AT))
    now = Enricher(polite(tmp_path / "b"), llm_client()).enrich(target).su_profile
    restate_readings(now, earlier)
    membership = org_fields(now)["membership"]
    assert membership.value is None and membership.missing_reason == "not_found"


def test_an_ai_opt_out_on_the_su_keeps_its_text_from_the_model(
    tmp_path: Path, net: respx.MockRouter
) -> None:
    mock_su_robots(net, "User-agent: GPTBot\nDisallow: /\n")
    llm = net.post(f"{LLM_BASE}/chat/completions").mock(return_value=completion(SU_REPLY))
    result = Enricher(polite(tmp_path), llm_client()).enrich(su_target())
    assert llm.call_count == 0
    assert result.su_profile == []


def test_without_a_model_su_text_is_not_read(tmp_path: Path, net: respx.MockRouter) -> None:
    result = Enricher(polite(tmp_path), None).enrich(su_target())
    assert result.su_profile == [] and not result.su_read


def test_a_label_only_membership_from_su_text_needs_membership_words(
    tmp_path: Path, net: respx.MockRouter
) -> None:
    mock_su_robots(net)
    reply = {
        "is_about_organisation": True,
        "membership": {
            "tiers": [{"label": "Open to all"}],
            "evidence_quote": "open to all students",
        },
    }
    net.post(f"{LLM_BASE}/chat/completions").mock(return_value=completion(reply))
    result = Enricher(polite(tmp_path), llm_client()).enrich(su_target())
    assert org_fields(result.su_profile)["membership"].missing_reason == "not_found"


# --- with the society's own pages ----------------------------------------------------------


SITE_HOME = (
    "<html><head><title>Quokka Society Cambridge</title></head><body><main>"
    "<h1>Quokka Society</h1><p>The Cambridge Quokka Society. Membership costs £5 a year.</p>"
    "<p>We meet on Thursdays at 7pm in the Old Library.</p></main></body></html>"
)


def mock_site(net: respx.MockRouter, home: str = SITE_HOME, status: int = 200) -> None:
    net.get(f"{SITE}/robots.txt").respond(200, text="User-agent: *\nAllow: /\n")
    net.get(f"{SITE}/").mock(return_value=html(home, status))
    net.get(url__startswith=SITE).mock(return_value=html("gone", 404))


SITE_REPLY: dict[str, Any] = {
    "is_about_organisation": True,
    "membership": {
        "tiers": [{"label": "Membership", "period": "year", "price_pence": 500}],
        "evidence_quote": "Membership costs £5 a year.",
    },
    "sessions": [
        {
            "title": "Weekly meeting",
            "day": "thursday",
            "evidence_quote": "We meet on Thursdays at 7pm in the Old Library.",
        }
    ],
}


def prompts(llm: respx.Route) -> list[str]:
    return [json.loads(call.request.content)["messages"][-1]["content"] for call in llm.calls]


def test_su_text_is_read_in_its_own_call_and_the_site_outranks_it(
    tmp_path: Path, net: respx.MockRouter
) -> None:
    mock_su_robots(net)
    mock_site(net)
    llm = net.post(f"{LLM_BASE}/chat/completions").mock(
        side_effect=[completion(SITE_REPLY), completion(SU_REPLY)]
    )
    result = Enricher(polite(tmp_path), llm_client()).enrich(su_target(website=f"{SITE}/"))
    assert llm.call_count == 2
    site_prompt, su_prompt = prompts(llm)
    # The model judges the site on the site's pages alone: the SU text (which
    # always names the society) never vouches for it.
    assert f"home | {SITE}/" in site_prompt and PROFILE not in site_prompt
    assert "su_profile" not in site_prompt
    assert f"su_profile | {PROFILE}" in su_prompt and SITE not in su_prompt
    # The SU call says what the page is (rule 5 is about a website).
    assert "listing on the Cambridge Students' Union website" in su_prompt
    assert result.su_read

    site = org_fields(records(result, "society_website"))
    su = org_fields(records(result, "su_profile"))
    assert site["membership"].value["tiers"][0]["pricePence"] == 500
    assert site["membership"].evidence == "primary"
    assert su["membership"].evidence == "secondary"
    assert "categories" not in su
    site_sessions = [r for r in result.website if r.entity_type == "session"]
    assert [s.source_type for s in site_sessions] == ["society_website"]
    assert all(f.evidence == "primary" for f in site_sessions[0].fields)
    su_sessions = [r for r in result.su_profile if r.entity_type == "session"]
    assert all(f.evidence == "secondary" for f in su_sessions[0].fields)


def test_the_site_prompt_is_the_same_with_or_without_su_text(
    tmp_path: Path, net: respx.MockRouter
) -> None:
    mock_su_robots(net)
    mock_site(net)
    llm = net.post(f"{LLM_BASE}/chat/completions").mock(return_value=completion(SITE_REPLY))
    Enricher(polite(tmp_path / "a"), llm_client()).enrich(su_target(website=f"{SITE}/"))
    Enricher(polite(tmp_path / "b"), llm_client()).enrich(su_target(website=f"{SITE}/", su=None))
    with_su, _su_alone, without_su = prompts(llm)
    # Cached readings of every site stay valid.
    assert with_su == without_su


def test_a_failed_site_call_costs_no_second_su_call(tmp_path: Path, net: respx.MockRouter) -> None:
    mock_su_robots(net)
    mock_site(net)

    def reply(request: httpx.Request) -> httpx.Response:
        prompt = json.loads(request.content)["messages"][-1]["content"]
        # The site's call never validates; the SU text's does.
        return completion(SU_REPLY if PROFILE in prompt else {"is_about_organisation": "?"})

    llm = net.post(f"{LLM_BASE}/chat/completions").mock(side_effect=reply)
    result = Enricher(polite(tmp_path), llm_client()).enrich(su_target(website=f"{SITE}/"))
    assert result.stats.llm_failed == 1
    # The SU text is read once, whatever became of the site's call.
    assert len([p for p in prompts(llm) if PROFILE in p]) == 1
    assert result.su_read


def test_a_dead_site_leaves_the_su_text_read_alone(tmp_path: Path, net: respx.MockRouter) -> None:
    mock_su_robots(net)
    mock_site(net, "gone", status=404)
    llm = net.post(f"{LLM_BASE}/chat/completions").mock(return_value=completion(SU_REPLY))
    result = Enricher(polite(tmp_path), llm_client()).enrich(su_target(website=f"{SITE}/"))
    assert llm.call_count == 1
    prompt = json.loads(llm.calls[0].request.content)["messages"][-1]["content"]
    assert f"home | {SITE}" not in prompt
    assert org_fields(result.su_profile)["membership"].value["tiers"][0]["period"] == "free"
    # The dead site still has its own health reading.
    assert org_fields(result.website)["website"].missing_reason == "not_found"


def test_a_site_the_model_disowns_leaves_the_su_text_read(
    tmp_path: Path, net: respx.MockRouter
) -> None:
    mock_su_robots(net)
    mock_site(net)
    net.post(f"{LLM_BASE}/chat/completions").mock(
        side_effect=[completion({"is_about_organisation": False}), completion(SU_REPLY)]
    )
    result = Enricher(polite(tmp_path), llm_client()).enrich(su_target(website=f"{SITE}/"))
    assert result.su_read
    assert org_fields(result.su_profile)["membership"].evidence == "secondary"
    assert all(r.source_type == "society_website" for r in result.website)
    assert not org_fields(records(result, "society_website")).get("membership")


def test_su_text_naming_a_past_year_gives_no_sessions_or_trials(
    tmp_path: Path, net: respx.MockRouter
) -> None:
    mock_su_robots(net)
    text = SU_DESCRIPTION + " Trials are held in Freshers' Week. See us at the Virtual Fair 2020!"
    reply = {
        **SU_REPLY,
        "trials": {
            "required": True,
            "note": "Trials in Freshers' Week",
            "evidence_quote": "Trials are held in Freshers' Week.",
        },
    }
    net.post(f"{LLM_BASE}/chat/completions").mock(return_value=completion(reply))
    target = su_target(su=SuText(url=PROFILE, text=text, retrieved_at=AT))
    result = Enricher(polite(tmp_path), llm_client()).enrich(target)
    fields = org_fields(result.su_profile)
    # Dated fields are restated as not found (an older reading is retracted),
    # never read from a stale text.
    for name in ("trials", "membership", "howToJoin"):
        assert fields[name].value is None
        assert fields[name].missing_reason == "not_found"
    assert not [r for r in result.su_profile if r.entity_type == "session"]


def test_an_su_quote_naming_a_past_year_is_never_read_as_current(
    tmp_path: Path, net: respx.MockRouter
) -> None:
    mock_su_robots(net)
    text = (
        "The Quokka Society brings together fans of small marsupials. Membership costs "
        "£10 for the 2019-20 year. Sign up at the 2019 Freshers' Fair stall."
    )
    reply = {
        "is_about_organisation": True,
        "membership": {
            "tiers": [{"label": "Membership", "period": "year", "price_pence": 1000}],
            "evidence_quote": "Membership costs £10 for the 2019-20 year.",
        },
        "how_to_join": {
            "value": "Sign up at the 2019 Freshers' Fair stall.",
            "evidence_quote": "Sign up at the 2019 Freshers' Fair stall.",
        },
    }
    net.post(f"{LLM_BASE}/chat/completions").mock(return_value=completion(reply))
    target = su_target(su=SuText(url=PROFILE, text=text, retrieved_at=AT))
    result = Enricher(polite(tmp_path), llm_client()).enrich(target)
    fields = org_fields(result.su_profile)
    for name in ("membership", "howToJoin"):
        assert fields[name].value is None
        assert fields[name].missing_reason == "not_found"


# --- classify keeps reading the harvest's SU text --------------------------------------------


def test_classify_reads_the_su_record_that_has_the_text() -> None:
    reading = su_profile_record("org-a", "A Society")
    reading.fields.append(
        parser_field("membership", {"tiers": []}, extractor="m", evidence="secondary")
    )
    harvested = su_profile_record("org-a", "A Society", ("description", "We play chess."))
    profile = profiles_from([reading, harvested])["org-a"]
    texts = profile.texts()
    assert texts[0][0] is harvested
    assert "We play chess." in texts[0][1]
