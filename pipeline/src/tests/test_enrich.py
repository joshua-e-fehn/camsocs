"""Website / Linktree enrichment (T5) end to end, offline: recorded pages
behind respx, the LLM mocked with canned replies whose quotes are partly
verbatim and partly not, so every honesty rule is exercised."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import respx
from pydantic import SecretStr

from camsocs_pipeline.claims import claims_for_observation, parser_field
from camsocs_pipeline.config import LLMSettings
from camsocs_pipeline.extract.llm import LLMClient
from camsocs_pipeline.extract.org import reply_id
from camsocs_pipeline.extract.redact import Redactor, private_names, redact_claims
from camsocs_pipeline.models.observation import IdentityHints, Observation
from camsocs_pipeline.pipeline.context import Stage
from camsocs_pipeline.pipeline.load import plan_observations
from camsocs_pipeline.pipeline.sync import run_sync
from camsocs_pipeline.sources.base import PoliteClient
from camsocs_pipeline.sources.websites.enrich import (
    REPLY,
    Enricher,
    Target,
    TargetResult,
    targets_from,
)
from camsocs_pipeline.staging.store import RESOLVED, StagingStore

FIXTURES = Path(__file__).parent / "fixtures" / "websites"
LLM_BASE = "http://llm.test/v1"
UA = "camsocs-test/0.1 (+https://example.org/camsocs)"
AT = datetime(2026, 10, 7, 12, 0, tzinfo=UTC)
CUATS = "https://www.cuats.co.uk"


def completion(payload: dict[str, Any]) -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "id": "c1",
            "object": "chat.completion",
            "created": 0,
            "model": "bulk-model-1",
            "choices": [
                {
                    "index": 0,
                    "finish_reason": "stop",
                    "message": {"role": "assistant", "content": json.dumps(payload)},
                }
            ],
        },
    )


def llm_client() -> LLMClient:
    settings = LLMSettings(
        base_url=LLM_BASE,
        api_key=SecretStr("k"),
        model_bulk="bulk-model-1",
        model_strong="strong-model-1",
        concurrency=2,
    )
    return LLMClient(settings, sleep=lambda _s: None)


def polite(tmp_path: Path) -> PoliteClient:
    return PoliteClient(
        user_agent=UA,
        cache_dir=tmp_path / "cache",
        min_interval=0.0,
        max_retries=0,
        sleep=lambda _s: None,
    )


def html(body: str, status: int = 200) -> httpx.Response:
    return httpx.Response(status, text=body, headers={"content-type": "text/html; charset=utf-8"})


CUATS_REPLY: dict[str, Any] = {
    "is_about_organisation": True,
    "short_description": {
        "value": "The first student society in Cambridge to promote the understanding of "
        "algorithms and their applications in financial trading.",
        "evidence_quote": "is the first student society in Cambridge to promote the "
        "understanding of algorithms and their applications in financial trading",
    },
    # A paraphrase, not on the page: kept, but only as `inferred`.
    "how_to_join": {
        "value": "Register through the society's online form.",
        "evidence_quote": "Sign up through our online registration portal",
    },
    # Names a committee member: never stored in a public field.
    "description": {
        "value": "Led by Sam Sample, the society runs talks and coding sessions.",
        "evidence_quote": "Our weekly Sunday coding sessions",
    },
    "join_url": {
        "value": "https://www.cuats.co.uk/register/",
        "evidence_quote": "Join the society",
    },
    "termcard_url": {
        "value": "https://invented.example/termcard.pdf",
        "evidence_quote": "termcard",
    },
    "categories": [
        {"value": "science_tech", "evidence_quote": "algorithm development"},
        {
            "value": "careers_professional",
            "evidence_quote": "industry experts share their experiences",
        },
        {"value": "technology", "evidence_quote": "x"},
    ],
    "activity_types": [
        {
            "value": "talks",
            "evidence_quote": "a series of talks and seminars held throughout the academic year",
        },
        {
            "value": "workshops",
            "evidence_quote": "Our workshop events with our sponsoring companies",
        },
    ],
    "tags": ["algorithmic-trading", "Not Kebab"],
    "sessions": [
        {
            "title": "Coding sessions",
            "day": "sunday",
            "evidence_quote": "Our weekly Sunday coding sessions",
        },
        {"title": "Invented social", "day": "monday", "evidence_quote": "We meet every Monday"},
    ],
    "needs": [
        {
            "item": "sponsorship",
            "evidence_quote": "Our workshop events with our sponsoring companies",
        }
    ],
    "committee": [
        {"name": "Sam Sample", "role": "President", "evidence_quote": "Sam Sample\n\nPresident"},
        {"name": "Not On Page", "role": "Treasurer", "evidence_quote": "Not On Page, Treasurer"},
    ],
}


def cuats_target() -> Target:
    return Target(
        key="org-cambridge-university-algorithmic-trading-society",
        name="Cambridge University Algorithmic Trading Society",
        aliases=["CUATS"],
        level="university",
        website=f"{CUATS}/",
    )


def mock_cuats(net: respx.MockRouter, robots: str = "User-agent: *\nAllow: /\n") -> None:
    net.get(f"{CUATS}/robots.txt").respond(200, text=robots)
    net.get(f"{CUATS}/").mock(
        return_value=html((FIXTURES / "cuats_wordpress.html").read_text(encoding="utf-8"))
    )
    net.get(url__startswith=CUATS).mock(return_value=html("gone", 404))


def by_field(result: TargetResult) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for record in result.website:
        for obs in record.fields:
            out.setdefault(obs.field, obs)
    return out


def test_a_recorded_wordpress_site_is_read_honestly(tmp_path: Path, net: respx.MockRouter) -> None:
    mock_cuats(net)
    llm = net.post(f"{LLM_BASE}/chat/completions").mock(return_value=completion(CUATS_REPLY))
    enricher = Enricher(polite(tmp_path), llm_client(), cache_dir=tmp_path / "cache")
    result = enricher.enrich(cuats_target())
    fields = by_field(result)

    # Deterministic: final URL, sympa sign-up, role email, health and platform.
    assert fields["website"].value == "https://www.cuats.co.uk/"
    assert fields["mailingList"].value["platform"] == "sympa"
    assert fields["roleEmails"].value == [
        {"role": "president", "email": "president@cuats.co.uk"},
        {"role": "other", "email": "vice-president@cuats.co.uk"},
        {"role": "secretary", "email": "secretary@cuats.co.uk"},
        {"role": "treasurer", "email": "treasurer@cuats.co.uk"},
    ]
    home = result.website[0]
    assert home.internal["website_health"]["last_status"] == 200
    assert home.internal["website_health"]["platform"] == "wordpress"
    assert home.internal["sympa_list"] == "soc-cuats"
    assert {s["platform"] for s in fields["socials"].value} == {"facebook_group", "x"}

    # LLM: verbatim quote → found; paraphrase → inferred.
    assert fields["shortDescription"].quote_check in ("exact", "normalised")
    assert fields["shortDescription"].status is None
    assert fields["howToJoin"].status == "inferred"
    assert fields["howToJoin"].quote_check == "absent"
    # A text naming a committee member is staged as written (internal); the
    # committee's names travel privately so the load step redacts them (D1).
    assert fields["description"].value.startswith("Led by Sam Sample")
    assert "Sam Sample" in home.broker["private_names"]
    assert fields["joinUrl"].value == "https://www.cuats.co.uk/register/"
    # Not a link on the page: never invented.
    assert fields["termcardUrl"].value is None
    assert fields["termcardUrl"].missing_reason == "not_found"
    assert fields["categories"].value == ["science_tech", "careers_professional"]
    assert fields["categories"].status is None
    assert fields["tags"].value == ["algorithmic-trading"]
    assert fields["tags"].status == "inferred"
    assert all(obs.prompt_version == "org_v2" for obs in fields.values() if obs.method == "llm")

    # Sessions and people only with a verified quote; people stay private.
    sessions = [r for r in result.website if r.entity_type == "session"]
    assert [s.identity.name for s in sessions] == ["Coding sessions"]
    assert {f.field: f.value for f in sessions[0].fields}["dayOfWeek"] == 0
    people = [p for r in result.website for p in r.broker.get("people", [])]
    assert people == [{"name": "Sam Sample", "role": "President", "method": "llm"}]
    # What would be posted: no committee member's name in any public value,
    # the original kept only as the internal valueRaw.
    posted, _stats = redact_claims(
        [c for r in result.website for c in claims_for_observation(r)],
        Redactor(),
        private=private_names(result.website),
    )
    for claim in posted:
        assert "Sam Sample" not in json.dumps(claim.value)
    (description,) = [c for c in posted if c.field == "description"]
    assert description.value.startswith("Led by someone")
    assert description.value_raw.startswith("Led by Sam Sample")
    assert description.extractor.endswith("+redacted:v2:rule")
    assert all(
        "private_names" not in json.dumps(row.to_wire())
        for row in plan_observations(result.website).people
    )
    needs = [n for r in result.website for n in r.broker.get("needs", [])]
    assert [n["item"] for n in needs] == ["sponsorship"]

    # Missing fields the model found nothing for are recorded as not_found.
    assert fields["membership"].status == "missing"
    assert fields["membership"].missing_reason == "not_found"
    assert result.stats.llm_calls == 1

    # The same site again: the LLM answer comes from the cache.
    again = enricher.enrich(cuats_target())
    assert again.stats.llm_cached == 1
    assert llm.call_count == 1


def test_an_ai_crawler_block_on_a_society_site_is_overridden_and_recorded(
    tmp_path: Path, net: respx.MockRouter
) -> None:
    # D3: a society's own pages reach the model even where robots.txt keeps
    # AI crawlers out; the page's `sources` row says so.
    mock_cuats(net, robots="User-agent: GPTBot\nDisallow: /\n\nUser-agent: *\nAllow: /\n")
    llm = net.post(f"{LLM_BASE}/chat/completions").mock(return_value=completion(CUATS_REPLY))
    result = Enricher(polite(tmp_path), llm_client()).enrich(cuats_target())
    assert llm.call_count == 1
    assert result.stats.llm_skipped_robots == 0
    home = result.website[0]
    assert home.fetch.robots_verdict == "allowed"  # our crawler itself is allowed
    assert "ai_optout_override:society" in (home.fetch.access_note or "")
    assert by_field(result)["roleEmails"].value  # the deterministic part still ran


def test_content_signal_ai_input_no_is_overridden_for_a_society_site(
    tmp_path: Path, net: respx.MockRouter
) -> None:
    mock_cuats(net, robots="User-agent: *\nContent-Signal: search=yes, ai-input=no\nAllow: /\n")
    llm = net.post(f"{LLM_BASE}/chat/completions").mock(return_value=completion(CUATS_REPLY))
    result = Enricher(polite(tmp_path), llm_client()).enrich(cuats_target())
    assert llm.call_count == 1
    assert "ai_optout_override:society" in (result.website[0].fetch.access_note or "")


def test_a_dead_or_parked_site_yields_only_its_health(
    tmp_path: Path, net: respx.MockRouter
) -> None:
    net.get("https://gone.example/robots.txt").respond(404)
    net.get("https://gone.example/").respond(404)
    net.get("https://parked.example/robots.txt").respond(404)
    net.get("https://parked.example/").mock(
        return_value=html(
            "<html><body><main>This domain is for sale! Buy this domain today.</main></body></html>"
        )
    )
    enricher = Enricher(polite(tmp_path), None)
    dead = enricher.enrich(
        Target(key="org-gone", name="Gone Society", website="https://gone.example/")
    )
    (record,) = dead.website
    assert record.fetch.http_status == 404
    assert record.internal["website_health"]["last_status"] == 404
    # The stated site itself answers 404: a primary not_found from that URL,
    # so the register's link is not shown as a working site.
    assert [(o.field, o.status, o.missing_reason) for o in record.fields] == [
        ("website", "missing", "not_found")
    ]
    assert record.source_url == "https://gone.example/"

    parked = enricher.enrich(
        Target(key="org-parked", name="Croquet Society", website="https://parked.example/")
    )
    assert parked.stats.not_about == 1
    assert all(obs.field != "website" for r in parked.website for obs in r.fields)


def test_a_website_behind_a_login_is_recorded_access_restricted(
    tmp_path: Path, net: respx.MockRouter
) -> None:
    net.get("https://walled.example/robots.txt").respond(404)
    net.get("https://walled.example/").respond(
        302, headers={"location": "https://nevar.srcf.net/login?return=x"}
    )
    result = Enricher(polite(tmp_path), None).enrich(
        Target(key="org-walled", name="Walled Society", website="https://walled.example/")
    )
    claims = [(r.source_url, o.field, o.missing_reason) for r in result.website for o in r.fields]
    assert claims == [("https://walled.example/", "website", "access_restricted")]


def test_a_host_that_does_not_answer_is_recorded_unreachable(
    tmp_path: Path, net: respx.MockRouter
) -> None:
    net.get("https://gone-dns.example/robots.txt").mock(side_effect=httpx.ConnectError("dns"))
    result = Enricher(polite(tmp_path), None).enrich(
        Target(key="org-gone-dns", name="Gone DNS Society", website="https://gone-dns.example/")
    )
    claims = [(o.field, o.missing_reason) for r in result.website for o in r.fields]
    assert claims == [("website", "unreachable")]
    assert result.website[0].internal["website_health"]["last_status"] == 0


def test_addresses_the_site_hides_are_access_restricted_not_absent(
    tmp_path: Path, net: respx.MockRouter
) -> None:
    net.get("https://hidden.example/robots.txt").respond(404)
    net.get("https://hidden.example/").mock(
        return_value=html(
            "<html><head><title>Hidden Astronomy Society</title></head><body><main>"
            "<h1>Hidden Astronomy Society</h1><p>Write to us: "
            '<a href="/cdn-cgi/l/email-protection#abc"><span class="__cf_email__" '
            'data-cfemail="abc">[email&#160;protected]</span></a></p></main></body></html>'
        )
    )
    result = Enricher(polite(tmp_path), None).enrich(
        Target(key="org-hidden", name="Hidden Astronomy Society", website="https://hidden.example/")
    )
    fields = by_field(result)
    assert fields["email"].missing_reason == "access_restricted"
    assert fields["roleEmails"].missing_reason == "access_restricted"
    assert fields["socials"].missing_reason == "not_found"


def test_sub_pages_that_keep_ai_out_reach_the_model_under_the_society_override(
    tmp_path: Path, net: respx.MockRouter
) -> None:
    site = "https://subpage.example"
    net.get(f"{site}/robots.txt").respond(
        200, text="User-agent: GPTBot\nDisallow: /committee\n\nUser-agent: *\nAllow: /\n"
    )
    net.get(f"{site}/").mock(
        return_value=html(
            "<html><head><title>Subpage Chess Society</title></head><body><main>"
            "<h1>Subpage Chess Society</h1><p>We play chess every Tuesday evening.</p>"
            '<a href="/committee/">Committee</a><a href="/about/">About us</a>'
            "</main></body></html>"
        )
    )
    net.get(url__regex=rf"{site}/committee/?$").mock(
        return_value=html("<html><body><main><p>SECRET COMMITTEE TEXT</p></main></body></html>")
    )
    net.get(url__regex=rf"{site}/about/?$").mock(
        return_value=html(
            '<html><head><meta name="robots" content="noai"></head>'
            "<body><main><p>NOAI ABOUT TEXT</p></main></body></html>"
        )
    )
    llm = net.post(f"{LLM_BASE}/chat/completions").mock(
        return_value=completion({"is_about_organisation": True})
    )
    result = Enricher(polite(tmp_path), llm_client()).enrich(
        Target(key="org-subpage", name="Subpage Chess Society", website=f"{site}/")
    )
    assert llm.call_count == 1
    sent = llm.calls[0].request.content.decode()
    # D3: an AI-crawler block on a path and a `noai` page of a society's own
    # site are both lifted; each such page records the override.
    assert "every Tuesday evening" in sent
    assert "SECRET COMMITTEE TEXT" in sent
    assert "NOAI ABOUT TEXT" in sent
    notes = {record.source_url: record.fetch.access_note for record in result.website}
    assert notes[f"{site}/"] is None
    overridden = [url for url, note in notes.items() if note == "ai_optout_override:society"]
    assert sorted(overridden) == sorted(
        url for url in notes if url.rstrip("/").endswith(("/committee", "/about"))
    )
    assert len(overridden) == 2


def test_every_record_the_model_read_names_its_reply_and_a_replay_the_same(
    tmp_path: Path, net: respx.MockRouter
) -> None:
    # ENG-361: a cached replay is the same reply (`carry_forward`'s grace).
    mock_cuats(net)
    llm = net.post(f"{LLM_BASE}/chat/completions").mock(return_value=completion(CUATS_REPLY))
    enricher = Enricher(polite(tmp_path), llm_client(), cache_dir=tmp_path / "cache")
    first = enricher.enrich(cuats_target())
    second = enricher.enrich(cuats_target())
    assert llm.call_count == 1 and second.stats.llm_cached == 1
    replies = {r.internal.get(REPLY) for r in first.website}
    (reply,) = replies
    assert reply is not None and len(reply) == 64
    assert {r.internal.get(REPLY) for r in second.website} == {reply}


def test_a_fresh_sample_is_another_reply_unless_it_says_the_same(tmp_path: Path) -> None:
    extraction = {"is_about_organisation": True}
    assert reply_id("m", extraction) == reply_id("m", dict(extraction))
    assert reply_id("m", extraction) != reply_id("m", {"is_about_organisation": False})
    assert reply_id("m", extraction) != reply_id("other", extraction)


def test_a_site_the_llm_disowns_keeps_only_its_health(
    tmp_path: Path, net: respx.MockRouter
) -> None:
    mock_cuats(net)
    net.post(f"{LLM_BASE}/chat/completions").mock(
        return_value=completion({"is_about_organisation": False})
    )
    result = Enricher(polite(tmp_path), llm_client()).enrich(cuats_target())
    assert result.stats.not_about == 1
    assert all(record.fields == [] and not record.broker for record in result.website)
    assert result.website[0].internal == {
        "website_health": result.website[0].internal["website_health"]
    }


def test_a_society_site_robots_disallow_is_overridden_and_recorded(
    tmp_path: Path, net: respx.MockRouter
) -> None:
    # D3: a society's own website is read although robots.txt disallows it;
    # the verdict stays the honest "disallowed" and the override is recorded.
    net.get("https://private.example/robots.txt").respond(
        200, text="User-agent: *\nCrawl-delay: 2\nDisallow: /\n"
    )
    page = net.get("https://private.example/").mock(
        return_value=html("<html><body><main><h1>Private Society</h1></main></body></html>")
    )
    result = Enricher(polite(tmp_path), None).enrich(
        Target(key="org-private", name="Private Society", website="https://private.example/")
    )
    assert page.call_count == 1
    record = result.website[0]
    assert record.fetch.robots_verdict == "disallowed"
    assert record.fetch.access_note == "robots_override:society"
    assert record.internal["website_health"]["last_status"] == 200


def test_an_unreachable_robots_txt_is_never_overridden(
    tmp_path: Path, net: respx.MockRouter
) -> None:
    # robots.txt answering 5xx means the host is down, not closed: no override.
    net.get("https://down.example/robots.txt").respond(500)
    page = net.get("https://down.example/").respond(200, text="x")
    result = Enricher(polite(tmp_path), None).enrich(
        Target(key="org-down", name="Down Society", website="https://down.example/")
    )
    assert page.call_count == 0
    (record,) = result.website
    assert record.fetch.robots_verdict == "disallowed"
    # A 5xx may pass: the site is not recorded dead on the first failure.
    assert record.fields == []
    assert record.internal["website_health"]["last_status"] == 500
    assert result.website_dead and result.transient_failure


def test_a_linktree_is_read_deterministically(tmp_path: Path, net: respx.MockRouter) -> None:
    net.get("https://linktr.ee/robots.txt").respond(200, text="User-agent: *\nAllow: /\n")
    net.get("https://linktr.ee/cuexamplesoc").mock(
        return_value=html((FIXTURES / "linktree_synthetic.html").read_text(encoding="utf-8"))
    )
    result = Enricher(polite(tmp_path), llm_client()).enrich(
        Target(
            key="org-example-society",
            name="Cambridge University Example Society",
            linktree="https://linktr.ee/cuexamplesoc",
        )
    )
    (record,) = result.linktree
    values = {obs.field: obs.value for obs in record.fields}
    assert record.source_type == "linktree"
    assert values["joinUrl"] == "https://forms.gle/AbCdEfGh123"
    assert values["website"] == "https://www.cuexamplesoc.org/"
    assert values["mailingList"]["platform"] == "sympa"
    assert {s["platform"] for s in values["socials"]} == {"instagram", "facebook_page"}
    assert record.internal["google_calendar_ids"] == ["cuexamplesoc@gmail.com"]
    assert record.internal["ticketing_urls"] == ["https://fixr.co/organiser/cuexamplesoc"]


# --- targets and the stage ------------------------------------------------------------------


def resolved_org(key: str, name: str, *, fields: list | None = None, **hints: Any) -> Observation:
    return Observation(
        source_type="su_profile",
        source_key=key,
        source_url=f"https://www.cambridgesu.co.uk/organisation/{key}/",
        retrieved_at=AT,
        entity_type="organisation",
        identity=IdentityHints(name=name, known_key=key, **hints),
        entity_key=key,
        fields=[
            parser_field("name", name, extractor="test", evidence="secondary"),
            *(fields or []),
        ],
    )


def test_targets_skip_counterparts_social_only_and_shared_sites() -> None:
    def site(url: str):
        return [parser_field("website", url, extractor="test", evidence="secondary")]

    targets, notes = targets_from(
        [
            resolved_org("org-a", "A Society", fields=site("https://a.example/")),
            resolved_org("org-b", "B Society", fields=site("https://www.facebook.com/bsoc")),
            resolved_org("org-c", "C Society", fields=site("https://shared.example/")),
            resolved_org("org-d", "D Society", fields=site("https://shared.example/")),
            resolved_org(
                "org-e",
                "E Society",
                fields=site("https://linktr.ee/esoc"),
            ),
            resolved_org(
                "org-bank", "Big Bank", org_type="company", fields=site("https://bank.example/")
            ),
        ]
    )
    assert [(t.key, t.website, t.linktree) for t in targets] == [
        ("org-a", "https://a.example/", None),
        ("org-e", None, "https://linktr.ee/esoc"),
    ]
    assert any("shared.example" in note for note in notes)


def test_a_seeded_website_is_read_after_any_a_register_states() -> None:
    def site(url: str):
        return [parser_field("website", url, extractor="test", evidence="secondary")]

    seeds = {"org-a": "https://a-own.example/", "org-b": "https://b-own.example/"}
    targets, _ = targets_from(
        [
            resolved_org("org-a", "A Society", fields=site("https://a.example/")),
            # No register states a website for B: without the seed it is no target.
            resolved_org("org-b", "B Society"),
            resolved_org("org-c", "C Society"),
        ],
        seeds,
    )
    assert [(t.key, t.website, t.fallbacks) for t in targets] == [
        ("org-a", "https://a.example/", ["https://a-own.example/"]),
        ("org-b", "https://b-own.example/", []),
    ]
    # A website the broker confirmed on a request (ENG-158) is read first.
    targets, _ = targets_from(
        [resolved_org("org-a", "A Society", fields=site("https://a.example/"))],
        seeds,
        {"org-a": "https://a-new.example/"},
    )
    assert [(t.website, t.fallbacks) for t in targets] == [
        ("https://a-new.example/", ["https://a.example/", "https://a-own.example/"])
    ]


def test_website_seeds_name_known_organisations_of_cambridge_only() -> None:
    from camsocs_pipeline.resolve.lookup import OrgLookup
    from camsocs_pipeline.sources.websites.seeds import WEBSITE_SEEDS, WebsiteSeed, seeded_websites

    index = OrgLookup.from_records(
        [resolved_org("org-quokka", "Quokka Society", su_id="99001", instagram_handle="quokkas")]
    )
    seeds = (
        WebsiteSeed(
            url="https://quokkas.example/",
            owner=IdentityHints(name="Quokkas of Cambridge", su_id="99001"),
            found_on="https://quokkas.example/",
            checked="2026-11-11",
        ),
        WebsiteSeed(
            url="https://nobody.example/",
            owner=IdentityHints(name="A society no register lists", su_id="99002"),
            found_on="https://nobody.example/",
            checked="2026-11-11",
        ),
    )
    assert seeded_websites(index, campus="cam", seeds=seeds) == {
        "org-quokka": "https://quokkas.example/"
    }
    assert seeded_websites(index, campus="zz", seeds=seeds) == {}
    # Every real seed is a home page with its owner named by a register's identifier.
    for seed in WEBSITE_SEEDS:
        assert seed.url.startswith("https://") and seed.url.endswith("/")
        assert seed.owner.su_id or seed.owner.instagram_handle
        assert seed.found_on and len(seed.checked) == 10


SPONSOR_PAGE = """<html><head><title>Example Robotics Society</title></head><body><main>
<h1>Example Robotics Society</h1>
<p>We build robots every Thursday evening. Our sponsors this year are Acme Robotics Ltd and
the Department of Engineering. We also work with the Robot Wranglers Society.</p>
<p><a href="mailto:hello@robots.example">hello@robots.example</a></p>
</main></body></html>"""

SPONSOR_REPLY = {
    "is_about_organisation": True,
    "sponsors_partners": [
        {
            "name": "Acme Robotics Ltd",
            "relation": "sponsor",
            "kind": "company",
            "evidence_quote": "Our sponsors this year are Acme Robotics Ltd",
        },
        {
            "name": "Department of Engineering",
            "relation": "sponsor",
            "kind": "department",
            "evidence_quote": "the Department of Engineering",
        },
        {
            "name": "Robot Wranglers Society",
            "relation": "partner",
            "kind": "student_society",
            "evidence_quote": "We also work with the Robot Wranglers Society",
        },
    ],
}


def test_the_stage_stages_pages_and_counterparts_for_load(
    make_settings, net: respx.MockRouter, tmp_path: Path
) -> None:
    settings = make_settings(
        llm_base_url=LLM_BASE,
        llm_api_key="k",
        llm_model_bulk="bulk-model-1",
        llm_model_strong="strong-model-1",
        min_host_interval=0.0,
    )
    store = StagingStore(settings.staging_dir)
    store.write(
        RESOLVED,
        "20261007T000000Z-aaaaaa",
        [
            resolved_org(
                "org-example-robotics-society",
                "Example Robotics Society",
                fields=[
                    parser_field(
                        "website", "https://robots.example/", extractor="t", evidence="secondary"
                    )
                ],
            )
        ],
    )
    net.get("https://robots.example/robots.txt").respond(404)
    net.get("https://robots.example/").mock(return_value=html(SPONSOR_PAGE))
    net.post(f"{LLM_BASE}/chat/completions").mock(return_value=completion(SPONSOR_REPLY))

    report = run_sync(settings=settings, dry_run=True, registry=[Stage("enrich")])
    assert report.ok, report.summary()

    staged = store.read_latest("society_website")
    counterparts = [
        r
        for r in staged
        if r.source_key.endswith(("org-acme-robotics", "org-department-of-engineering"))
    ]
    assert [r.entity_key for r in staged[: len(counterparts)]] == [
        r.entity_key for r in counterparts
    ]
    # A company is one counterpart whatever legal form the page wrote:
    # "Acme Robotics Ltd" is Acme Robotics (the page's spelling an alias).
    assert {r.entity_key for r in counterparts} == {
        "org-acme-robotics",
        "org-department-of-engineering",
    }
    acme = next(r for r in counterparts if r.entity_key == "org-acme-robotics")
    values = {obs.field: obs for obs in acme.fields}
    assert values["name"].method == "llm" and values["name"].quote_check == "exact"
    assert values["isCounterpart"].value is True
    assert values["orgType"].status == "inferred"

    page = next(r for r in staged if r.entity_key == "org-example-robotics-society")
    edges = {
        (rel.type, rel.direction, rel.to_identity.known_key, rel.visibility)
        for rel in page.relationships
    }
    assert edges == {
        ("sponsors", "incoming", "org-acme-robotics", "public"),
        ("sponsors", "incoming", "org-department-of-engineering", "public"),
    }
    plan = plan_observations(staged)
    assert {(r.from_key, r.to_key) for r in plan.relationships} == {
        ("org-acme-robotics", "org-example-robotics-society"),
        ("org-department-of-engineering", "org-example-robotics-society"),
    }
    # The page's organisation owns the page's sources row, not a counterpart.
    (source,) = [s for s in plan.sources if s.url.startswith("https://robots.example/")]
    assert source.org_key == "org-example-robotics-society"
    (enrich_report,) = report.stages
    assert any("1 unmatched" in note for note in enrich_report.notes)


def test_a_national_bodys_or_another_hosts_site_is_not_the_societys_own() -> None:
    from camsocs_pipeline.sources.websites.enrich import own_site
    from camsocs_pipeline.sources.websites.page import parse_page

    cmf = Target(key="org-christian-medical-fellowship", name="Christian Medical Fellowship")
    national = parse_page(
        "https://www.cmf.org.uk/",
        "<title>CMF</title><p>CMF unites Christian doctors, nurses and midwives.</p>",
    )
    assert not own_site(cmf, national)
    # A shared acronym is not enough; a bridal shop on a lapsed domain neither.
    shop = parse_page("https://www.bridal.example/", "<title>Bridal</title><p>Gowns.</p>")
    assert not own_site(Target(key="org-consulting-society", name="Consulting Society"), shop)
    # The society's own: it names Cambridge, a college, or the host is its name.
    for url, body, name in [
        (
            "https://cmf-cambridge.example/",
            "<p>CMF in Cambridge</p>",
            "Christian Medical Fellowship",
        ),
        ("https://www.clareboatclub.org.uk/", "<p>Rowing since 1831.</p>", "Clare Boat Club"),
        (
            "https://www.thephoenixmusicsociety.com/",
            "<p>Concerts.</p>",
            "The Phoenix Music Society",
        ),
        ("https://cudt.org/", "<p>Ballroom and Latin.</p>", "Dancesport Team"),
        ("https://cuchess.soc.srcf.net/", "<p>Chess.</p>", "Chess Club"),
    ]:
        assert own_site(Target(key="org-x", name=name), parse_page(url, body)), url


def test_on_another_hosts_page_only_accounts_named_after_the_society_count(
    tmp_path: Path, net: respx.MockRouter
) -> None:
    page = (
        "<html><head><title>Cambridge University Muay Thai Society | Gym</title></head><body>"
        "<header><a href='https://instagram.com/the_gym'>gym</a></header><main>"
        "<p>Cambridge University Muay Thai Society trains here on Tuesdays.</p>"
        "<a href='https://instagram.com/ama.cambridge'>our Cambridge gym</a> "
        "<a href='https://instagram.com/cumuaythai'>the society</a>"
        "</main></body></html>"
    )
    net.get("https://gym.example/robots.txt").respond(200, text="User-agent: *\nAllow: /\n")
    net.get("https://gym.example/cambridge-university-muay-thai-society/").mock(
        return_value=html(page)
    )
    target = Target(
        key="org-muay-thai-society",
        name="Cambridge University Muay Thai Society",
        website="https://gym.example/cambridge-university-muay-thai-society/",
    )
    result = Enricher(polite(tmp_path), None).enrich(target)
    socials = by_field(result).get("socials")
    assert socials is not None
    assert [s["handle"] for s in socials.value] == ["cumuaythai"]


def test_a_college_bodys_contacts_are_only_its_own() -> None:
    from camsocs_pipeline.sources.links import classify_email, name_tokens
    from camsocs_pipeline.sources.websites.enrich import _carries_mark, body_marks

    jcr = Target(key="org-quokka-college-jcr", name="Quokka College JCR", org_type="jcr")
    mcr = Target(key="org-quokka-college-mcr", name="Quokka College MCR")
    assert body_marks(jcr) == {"jcr", "jcsu"} and "mcr" in body_marks(mcr)
    assert body_marks(Target(key="org-x", name="Chess Club")) == frozenset()
    site = "jcr.quokka.cam.ac.uk"
    # The JCR's posts on the college's domain are its own; the MCR's and the
    # college's officers listed on the same directory page are not.
    assert _carries_mark("jcrpresident@quokka.cam.ac.uk", body_marks(jcr), jcr, site)
    assert not _carries_mark("mcr-president@quokka.cam.ac.uk", body_marks(jcr), jcr, site)
    assert not _carries_mark("senior.bursar@quokka.cam.ac.uk", body_marks(jcr), jcr, site)
    assert _carries_mark("president@jcr.quokka.cam.ac.uk", body_marks(jcr), jcr, site)
    assert _carries_mark("jcrquokka@gmail.com", body_marks(jcr), jcr, site)
    # A bursar is the college's, never a society's treasurer; a boatman is a
    # boat club's post, not its general address.
    assert classify_email("bursar@quokka.cam.ac.uk").role is None
    assert classify_email("boatman@quokkabc.example", name_tokens("Quokka Boat Club")).role == (
        "other"
    )
    # On a JCR's sub-site the college's office is not the JCR's address.
    office = classify_email("conference.office@quokka.cam.ac.uk", site_host=site)
    assert office.kind != "general"


def test_a_dead_stated_website_makes_the_next_one_a_register_states_read(
    tmp_path: Path, net: respx.MockRouter
) -> None:
    net.get("https://dead.example/robots.txt").respond(404)
    net.get("https://dead.example/2023/09/").respond(404)
    net.get("https://alive.example/robots.txt").respond(500)  # the host is down
    net.get("https://alive.example/").respond(500)
    target = Target(
        key="org-handball",
        name="Handball Club",
        website="https://dead.example/2023/09/",
        fallbacks=["https://alive.example/"],
    )
    result = Enricher(polite(tmp_path), None).enrich(target)
    by_url = {record.source_url: record for record in result.website}
    # Each stated website gets its own reading: neither is shown unchecked.
    dead = [(o.field, o.missing_reason) for o in by_url["https://dead.example/2023/09/"].fields]
    assert dead == [("website", "not_found")]
    # The fallback's host answers 500: read, but not recorded dead (it may pass).
    assert by_url["https://alive.example/"].fields == []
    assert by_url["https://alive.example/"].internal["website_health"]["last_status"] == 500


def test_every_distinct_stated_website_is_a_fallback() -> None:
    def stated(source_type: str, url: str) -> Observation:
        return Observation(
            source_type=source_type,
            source_key=url,
            source_url=f"https://{source_type}.example/",
            retrieved_at=datetime(2026, 10, 8, tzinfo=UTC),
            entity_type="organisation",
            identity=IdentityHints(name="Handball Club"),
            entity_key="org-handball",
            fields=[parser_field("website", url, extractor="t", evidence="primary")],
        )

    (target,), _ = targets_from(
        [
            stated("su_profile", "https://handball.example/2023/09/"),
            stated("sport_guide_pdf", "https://handball.example/2023/09"),
            stated("proctors_register", "https://cuhandball.example/"),
        ]
    )
    assert target.website == "https://handball.example/2023/09/"
    assert target.fallbacks == ["https://cuhandball.example/"]


def test_a_page_read_again_retracts_what_it_no_longer_gives(tmp_path: Path) -> None:
    from camsocs_pipeline.claims import llm_field, missing_field
    from camsocs_pipeline.models.observation import FetchInfo
    from camsocs_pipeline.sources.websites.enrich import restate_readings

    def page(url: str, *fields, status: int | None = 200, key: str = "org-quokka-jcr"):
        return Observation(
            source_type="society_website",
            source_key=url,
            source_url=url,
            retrieved_at=AT,
            fetch=FetchInfo(http_status=status),
            entity_type="organisation",
            identity=IdentityHints(name="Quokka College JCR"),
            entity_key=key,
            fields=list(fields),
        )

    def described(text: str):
        return llm_field(
            "shortDescription", text, quote=text, source_text=text,
            source_type="society_website", model="m", prompt_version="org_v1", evidence="primary",
        )  # fmt: skip

    committee = "https://jcr.quokka.example/committee"
    staff = "https://jcr.quokka.example/staff"
    home = "https://jcr.quokka.example/"

    def mailto(field: str, value: object):
        return parser_field(field, value, extractor="website.mailto", evidence="primary")

    bursar = [{"role": "other", "email": "bursar@quokka.example"}]
    earlier = [
        page(home, parser_field("website", home, extractor="website.final_url", evidence="primary"),
             described("The JCR of Quokka College.")),
        page(committee, mailto("email", "chair.league@quokka.example")),
        page(staff, mailto("roleEmails", bursar)),
        page("https://jcr.quokka.example/old", mailto("email", "old@quokka.example")),
    ]  # fmt: skip

    # This run: the committee page gives no general email, the staff page
    # no JCR address; the home page was read without the model; the old
    # page was not read at all; the staff page answered 503.
    def unanswered(field: str):
        return missing_field(field, "not_found", extractor="website.llm", evidence="primary",
                             method="llm")  # fmt: skip

    now = [
        page(home, missing_field("email", "not_found", extractor="website.email",
                                 evidence="primary")),
        page(committee, unanswered("howToJoin")),
        page(staff, unanswered("howToJoin"), status=503),
    ]  # fmt: skip
    assert restate_readings(now, earlier) == 1
    home_now, committee_now, staff_now = now
    restated = committee_now.fields[-1]
    assert (restated.field, restated.status, restated.missing_reason, restated.extractor) == (
        "email",
        "missing",
        "not_found",
        "website.mailto",
    )
    # Never the website's health, never a model reading the model did not
    # make again, nothing from a page that did not answer.
    assert [f.field for f in home_now.fields] == ["email"]
    assert [f.field for f in staff_now.fields] == ["howToJoin"]
    # Restating twice adds nothing.
    assert restate_readings(now, earlier) == 0
    # A health-only reading (the site does not mention the society, or is
    # not shown to be its own) is no reading of the page's content.
    assert restate_readings([page(committee)], earlier) == 0

    # The stage reads every kept file of its own part, oldest first.
    store = StagingStore(tmp_path)
    store.write("society_website", "20261001T000000Z-aaaaaa", earlier[1:2], part="enrich")
    store.write("society_website", "20261002T000000Z-bbbbbb", earlier[2:3], part="enrich")
    store.write("society_website", "20261002T000000Z-bbbbbb", earlier[:1], part="classify")
    history = store.read_part_history("society_website", "enrich")
    assert [r.source_url for r in history] == [committee, staff]


def test_a_body_on_a_college_sub_site_owns_posts_with_its_label() -> None:
    from camsocs_pipeline.sources.links import classify_email
    from camsocs_pipeline.sources.websites.enrich import _carries_mark, body_marks, sub_site_label

    assert sub_site_label("gp.pem.cam.ac.uk") == "gp"
    assert sub_site_label("www-mcr.sel.cam.ac.uk") == "mcr"
    assert sub_site_label("www.jcr.corpus.cam.ac.uk") == "jcr"
    # A college's or department's own site, and hosts off cam.ac.uk, have none.
    assert sub_site_label("www.pem.cam.ac.uk") is None
    assert sub_site_label("neuroscience.cam.ac.uk") is None
    assert sub_site_label("gp.example.org") is None

    parlour = Target(
        key="org-quokka-graduate-parlour", name="Quokka College Graduate Parlour", org_type="mcr"
    )
    site = "gp.quokka.cam.ac.uk"
    marks = body_marks(parlour)
    # The parlour's president on the college's domain, by its sub-site's label.
    assert _carries_mark("gp-pres@quokka.cam.ac.uk", marks, parlour, site)
    # The college's officers on the same page, and another body's post, are not.
    assert not _carries_mark("senior.tutor@quokka.cam.ac.uk", marks, parlour, site)
    assert not _carries_mark("jp-pres@quokka.cam.ac.uk", marks, parlour, site)
    # Off the college's domain the label proves nothing.
    assert not _carries_mark("gp-pres@other.cam.ac.uk", marks, parlour, site)

    # With the label among the body's words, "jp-pubs@" is a post, not a name.
    jpc = Target(key="org-quokka-jpc", name="Quokka JPC", org_type="jcr")
    assert classify_email("jp-pubs@quokka.cam.ac.uk", jpc.words).kind != "role"
    assert classify_email("jp-pubs@quokka.cam.ac.uk", jpc.words | {"jp"}).kind == "role"


def test_a_college_sub_site_yields_its_bodys_role_addresses(
    tmp_path: Path, net: respx.MockRouter
) -> None:
    home = (
        "<html><head><title>Quokka Graduate Parlour</title></head><body><main>"
        "<h1>Quokka College Graduate Parlour</h1>"
        "<p>The graduate community of Quokka College, Cambridge. "
        "Write to the President at "
        '<a href="mailto:gp-pres@quokka.cam.ac.uk">gp-pres@quokka.cam.ac.uk</a> '
        'or the college office at <a href="mailto:senior.tutor@quokka.cam.ac.uk">'
        "senior.tutor@quokka.cam.ac.uk</a>.</p></main></body></html>"
    )
    net.get("https://gp.quokka.cam.ac.uk/robots.txt").mock(return_value=html("", 404))
    net.get("https://gp.quokka.cam.ac.uk/").mock(return_value=html(home))
    target = Target(
        key="org-quokka-graduate-parlour",
        name="Quokka College Graduate Parlour",
        org_type="mcr",
        level="college",
        website="https://gp.quokka.cam.ac.uk/",
    )
    result = Enricher(polite(tmp_path), None).enrich(target)
    roles = by_field(result).get("roleEmails")
    assert roles is not None
    assert [r["email"] for r in roles.value] == ["gp-pres@quokka.cam.ac.uk"]


def _quokka_site(net: respx.MockRouter, home: str, contact: str | None = None) -> None:
    net.get("https://quokkasoc.example/robots.txt").mock(return_value=html("", 404))
    net.get("https://quokkasoc.example/").mock(return_value=html(home))
    if contact is not None:
        net.get("https://quokkasoc.example/contact").mock(return_value=html(contact))


QUOKKA = Target(
    key="org-quokka-society",
    name="Quokka Society",
    level="university",
    org_type="society",
    website="https://quokkasoc.example/",
)
QUOKKA_TEXT = (
    "<h1>Cambridge University Quokka Society</h1><p>The Quokka Society brings together "
    "students at the University of Cambridge who love quokkas. We meet weekly in term.</p>"
)


def test_a_sites_chat_invites_and_contact_page_form_are_read(
    tmp_path: Path, net: respx.MockRouter
) -> None:
    home = (
        f"<html><head><title>Quokka Society</title></head><body><main>{QUOKKA_TEXT}"
        '<a href="https://discord.gg/quokka">Join our Discord</a>'
        '<a href="https://chat.whatsapp.com/AbC123">WhatsApp group</a>'
        '<a href="https://wa.me/447700900123">Message our president</a>'
        '<a href="/contact">Contact</a></main></body></html>'
    )
    contact = (
        "<html><head><title>Contact - Quokka Society</title></head><body><main>"
        "<h1>Contact the Quokka Society</h1>"
        '<form class="wpcf7-form"><input type="text" name="your-name">'
        '<input type="email" name="your-email"><textarea name="msg"></textarea></form>'
        "</main></body></html>"
    )
    _quokka_site(net, home, contact)
    result = Enricher(polite(tmp_path), None).enrich(QUOKKA)
    fields = by_field(result)
    assert fields["chatChannels"].value == [{"platform": "discord"}, {"platform": "whatsapp"}]
    assert fields["contactFormUrl"].value == "https://quokkasoc.example/contact"


def test_a_comment_form_or_join_form_is_no_contact_form(
    tmp_path: Path, net: respx.MockRouter
) -> None:
    home = (
        f"<html><head><title>Quokka Society</title></head><body><main>{QUOKKA_TEXT}"
        "<p>Contact us with any questions.</p>"
        '<a href="https://docs.google.com/forms/d/e/1/viewform">Join the society</a>'
        '<form id="commentform"><input type="text" name="author"><textarea id="comment">'
        "</textarea></form></main></body></html>"
    )
    _quokka_site(net, home)
    result = Enricher(polite(tmp_path), None).enrich(QUOKKA)
    fields = by_field(result)
    assert "contactFormUrl" not in fields
    assert "chatChannels" not in fields


def test_a_one_page_sites_contact_form_and_a_contact_form_link(
    tmp_path: Path, net: respx.MockRouter
) -> None:
    home = (
        f"<html><head><title>Quokka Society</title></head><body><main>{QUOKKA_TEXT}"
        '<h2>Get in touch</h2><form><input type="text" name="name">'
        '<input type="email" name="email"><textarea name="message"></textarea></form>'
        "</main></body></html>"
    )
    _quokka_site(net, home)
    result = Enricher(polite(tmp_path), None).enrich(QUOKKA)
    assert by_field(result)["contactFormUrl"].value == "https://quokkasoc.example/"


def test_a_contact_form_link_is_read(tmp_path: Path, net: respx.MockRouter) -> None:
    home = (
        f"<html><head><title>Quokka Society</title></head><body><main>{QUOKKA_TEXT}"
        '<a href="https://forms.gle/quokkacontact">Contact us</a></main></body></html>'
    )
    _quokka_site(net, home)
    result = Enricher(polite(tmp_path), None).enrich(QUOKKA)
    assert by_field(result)["contactFormUrl"].value == "https://forms.gle/quokkacontact"


def test_on_a_college_page_only_the_societys_own_content_counts(
    tmp_path: Path, net: respx.MockRouter
) -> None:
    page = (
        "<html><head><title>Quokka College Chess Club</title></head><body>"
        '<header><a href="https://discord.gg/collegewide">College Discord</a></header>'
        "<main><h1>Quokka College Chess Club</h1><p>The chess club of Quokka College, "
        "Cambridge, meets every Tuesday in term for casual and rated games.</p></main>"
        '<footer><form><input type="text" name="n"><input type="email" name="e">'
        "<textarea name=m></textarea></form><p>Contact the college</p></footer></body></html>"
    )
    net.get("https://www.quokka.cam.ac.uk/robots.txt").mock(return_value=html("", 404))
    net.get("https://www.quokka.cam.ac.uk/societies/chess").mock(return_value=html(page))
    target = Target(
        key="org-quokka-chess",
        name="Quokka College Chess Club",
        level="college",
        org_type="college_club",
        website="https://www.quokka.cam.ac.uk/societies/chess",
    )
    fields = by_field(Enricher(polite(tmp_path), None).enrich(target))
    assert "chatChannels" not in fields
    assert "contactFormUrl" not in fields


def png(size: int) -> bytes:
    from io import BytesIO

    from PIL import Image

    out = BytesIO()
    Image.new("RGB", (size, size), "teal").save(out, format="PNG")
    return out.getvalue()


PNG = png(64)


def test_a_sites_header_logo_is_claimed_once_it_probes_as_an_image(
    tmp_path: Path, net: respx.MockRouter
) -> None:
    home = (
        "<html><head><title>Quokka Society</title></head><body>"
        '<header><a class="navbar-brand" href="/"><img src="/img/qs.png" alt="QS"></a>'
        '<img src="https://cdn.example/cu-crest.png" class="logo"></header>'
        f"<main>{QUOKKA_TEXT}</main>"
        '<footer><img src="/img/sponsor-logo.png" class="logo"></footer></body></html>'
    )
    _quokka_site(net, home)
    net.get("https://quokkasoc.example/img/qs.png").mock(
        return_value=httpx.Response(200, content=PNG, headers={"content-type": "image/png"})
    )
    result = Enricher(polite(tmp_path), None).enrich(QUOKKA)
    logo = by_field(result)["logo"]
    assert logo.value == {"sourceUrl": "https://quokkasoc.example/img/qs.png"}
    assert logo.extractor == "website.logo"


def test_a_logo_that_is_not_an_image_is_not_claimed(tmp_path: Path, net: respx.MockRouter) -> None:
    home = (
        "<html><head><title>Quokka Society</title></head><body>"
        '<header><img src="/logo.png"></header>'
        f"<main>{QUOKKA_TEXT}</main></body></html>"
    )
    _quokka_site(net, home)
    net.get("https://quokkasoc.example/logo.png").mock(return_value=html("<html>gone</html>"))
    result = Enricher(polite(tmp_path), None).enrich(QUOKKA)
    assert "logo" not in by_field(result)


def test_a_favicon_sized_logo_is_not_claimed(tmp_path: Path, net: respx.MockRouter) -> None:
    home = (
        "<html><head><title>Quokka Society</title></head><body>"
        '<header><img src="/logo.png"></header>'
        f"<main>{QUOKKA_TEXT}</main></body></html>"
    )
    _quokka_site(net, home)
    net.get("https://quokkasoc.example/logo.png").mock(
        return_value=httpx.Response(200, content=png(16), headers={"content-type": "image/png"})
    )
    result = Enricher(polite(tmp_path), None).enrich(QUOKKA)
    assert "logo" not in by_field(result)


def test_a_jcr_site_s_chat_invites_are_its_societies_not_its_own(
    tmp_path: Path, net: respx.MockRouter
) -> None:
    home = (
        f"<html><head><title>Quokka Society</title></head><body><main>{QUOKKA_TEXT}"
        '<a href="https://chat.whatsapp.com/AbC123">Badminton Society WhatsApp</a>'
        "</main></body></html>"
    )
    _quokka_site(net, home)
    jcr = Target(
        key="org-quokka-jcr", name="Quokka Society", org_type="jcr", website=QUOKKA.website
    )
    result = Enricher(polite(tmp_path), None).enrich(jcr)
    assert "chatChannels" not in by_field(result)


def test_an_embedded_calendar_is_read_on_its_own_site_not_on_a_bigger_sites_page(
    tmp_path: Path, net: respx.MockRouter
) -> None:
    frame = (
        '<iframe src="https://calendar.google.com/calendar/embed?'
        'src={cal}%40example.org&ctz=Europe%2FLondon"></iframe>'
    )
    page = (
        "<html><head><title>Quokka Society</title></head><body><main>"
        "<h1>Cambridge University Quokka Society</h1>"
        "<p>The Cambridge University Quokka Society meets weekly.</p>{frame}"
        "</main></body></html>"
    )
    net.get("https://quokkasoc.example/robots.txt").mock(return_value=html("", 404))
    net.get("https://quokkasoc.example/").mock(
        return_value=html(page.format(frame=frame.format(cal="quokka")))
    )
    net.get(url__startswith="https://quokkasoc.example/").mock(return_value=html("gone", 404))
    net.get("https://jcr.example/robots.txt").mock(return_value=html("", 404))
    net.get("https://jcr.example/societies-roster").mock(
        return_value=html(page.format(frame=frame.format(cal="jcr.socs")))
    )
    net.get(url__startswith="https://jcr.example/").mock(return_value=html("gone", 404))

    def calendars(website: str) -> list[str]:
        target = Target(
            key="org-quokka-society",
            name="Cambridge University Quokka Society",
            level="university",
            website=website,
        )
        result = Enricher(polite(tmp_path / website.split("/")[2]), None).enrich(target)
        return [
            value
            for record in result.website
            for value in record.internal.get("google_calendar_ids", [])
        ]

    assert calendars("https://quokkasoc.example/") == ["quokka@example.org"]
    # A JCR's societies roster embeds the JCR's calendar, not the society's.
    assert calendars("https://jcr.example/societies-roster") == []


def test_a_contact_marked_form_on_another_page_is_the_contact_form(
    tmp_path: Path, net: respx.MockRouter
) -> None:
    home = (
        f"<html><head><title>Quokka Society</title></head><body><main>{QUOKKA_TEXT}"
        '<a href="/about">About us</a></main></body></html>'
    )
    about = (
        "<html><head><title>About - Quokka Society</title></head><body><main>"
        "<h1>About the Quokka Society</h1><p>Who we are.</p>"
        '<form action="./#contact"><input type="text" name="name">'
        '<input type="email" name="email"><textarea name="message"></textarea></form>'
        "</main></body></html>"
    )
    net.get("https://quokkasoc.example/robots.txt").mock(return_value=html("", 404))
    net.get("https://quokkasoc.example/").mock(return_value=html(home))
    net.get("https://quokkasoc.example/about").mock(return_value=html(about))
    result = Enricher(polite(tmp_path), None).enrich(QUOKKA)
    assert by_field(result)["contactFormUrl"].value == "https://quokkasoc.example/about"


def test_a_contact_form_link_outranks_a_feedback_form(
    tmp_path: Path, net: respx.MockRouter
) -> None:
    home = (
        f"<html><head><title>Quokka Society</title></head><body><main>{QUOKKA_TEXT}"
        '<a href="https://forms.gle/feedback">Anonymous feedback</a>'
        '<a href="/about">About us</a></main></body></html>'
    )
    about = (
        "<html><head><title>About - Quokka Society</title></head><body><main>"
        '<h1>About</h1><a href="https://forms.gle/quokkacontact">Contact form</a>'
        "</main></body></html>"
    )
    net.get("https://quokkasoc.example/robots.txt").mock(return_value=html("", 404))
    net.get("https://quokkasoc.example/").mock(return_value=html(home))
    net.get("https://quokkasoc.example/about").mock(return_value=html(about))
    result = Enricher(polite(tmp_path), None).enrich(QUOKKA)
    assert by_field(result)["contactFormUrl"].value == "https://forms.gle/quokkacontact"


def test_a_feedback_form_link_is_read_when_no_contact_form_is(
    tmp_path: Path, net: respx.MockRouter
) -> None:
    home = (
        f"<html><head><title>Quokka Society</title></head><body><main>{QUOKKA_TEXT}"
        '<a href="https://forms.office.com/e/quokka">Suggestions form</a>'
        '<a href="https://forms.gle/eventfb">Event feedback</a></main></body></html>'
    )
    _quokka_site(net, home)
    result = Enricher(polite(tmp_path), None).enrich(QUOKKA)
    assert by_field(result)["contactFormUrl"].value == "https://forms.office.com/e/quokka"


def test_a_wix_free_sites_contact_form_and_header_socials_are_its_own(
    tmp_path: Path, net: respx.MockRouter
) -> None:
    site = "https://quokkas.wixsite.com/cuqs"
    home = (
        "<html><head><title>CUQS</title></head><body>"
        '<header><a href="https://www.instagram.com/cuqs_cam/">Instagram</a>'
        f'<a href="{site}/contact">Contact</a></header>'
        f"<main>{QUOKKA_TEXT}</main></body></html>"
    )
    contact = (
        "<html><head><title>Contact | CUQS</title></head><body><main><h1>Contact</h1>"
        '<form class="wixui-form"><input type="text" name="name"><input type="email" '
        'name="email"><textarea name="message"></textarea></form></main></body></html>'
    )
    net.get("https://quokkas.wixsite.com/robots.txt").mock(return_value=html("", 404))
    net.get(site).mock(return_value=html(home))
    net.get(f"{site}/contact").mock(return_value=html(contact))
    target = Target(
        key="org-quokka-society",
        name="Quokka Society",
        level="university",
        org_type="society",
        website=site,
    )
    fields = by_field(Enricher(polite(tmp_path), None).enrich(target))
    assert fields["contactFormUrl"].value == f"{site}/contact"
    assert any(s["platform"] == "instagram" for s in fields["socials"].value)


_MESSAGE_FORM = (
    '<form id="contact-form"><input type="text" name="name">'
    '<input type="email" name="email"><textarea name="message"></textarea></form>'
)


def test_a_marked_form_on_an_events_page_is_no_contact_form(
    tmp_path: Path, net: respx.MockRouter
) -> None:
    home = (
        f"<html><head><title>Quokka Society</title></head><body><main>{QUOKKA_TEXT}"
        '<a href="/events">Events</a></main></body></html>'
    )
    events = (
        "<html><head><title>Events - Quokka Society</title></head><body><main>"
        f"<h1>Quokka Summit</h1>{_MESSAGE_FORM}</main></body></html>"
    )
    net.get("https://quokkasoc.example/robots.txt").mock(return_value=html("", 404))
    net.get("https://quokkasoc.example/").mock(return_value=html(home))
    net.get("https://quokkasoc.example/events").mock(return_value=html(events))
    result = Enricher(polite(tmp_path), None).enrich(QUOKKA)
    assert "contactFormUrl" not in by_field(result)


def test_a_partners_form_counts_only_when_nothing_else_does(
    tmp_path: Path, net: respx.MockRouter
) -> None:
    partner = (
        "<html><head><title>Partner with us - Quokka Society</title></head><body><main>"
        f"<h1>Partner with us</h1><h2>Get in Touch</h2>{_MESSAGE_FORM}</main></body></html>"
    )
    net.get("https://quokkasoc.example/robots.txt").mock(return_value=html("", 404))
    net.get("https://quokkasoc.example/partner").mock(return_value=html(partner))
    alone = (
        f"<html><head><title>Quokka Society</title></head><body><main>{QUOKKA_TEXT}"
        '<a href="/partner">Partner with us</a></main></body></html>'
    )
    net.get("https://quokkasoc.example/").mock(return_value=html(alone))
    result = Enricher(polite(tmp_path), None).enrich(QUOKKA)
    assert by_field(result)["contactFormUrl"].value == "https://quokkasoc.example/partner"


def test_a_partners_form_yields_to_a_feedback_form_link(
    tmp_path: Path, net: respx.MockRouter
) -> None:
    partner = (
        "<html><head><title>Partner with us - Quokka Society</title></head><body><main>"
        f"<h1>Partner with us</h1><h2>Get in Touch</h2>{_MESSAGE_FORM}</main></body></html>"
    )
    home = (
        f"<html><head><title>Quokka Society</title></head><body><main>{QUOKKA_TEXT}"
        '<a href="https://forms.gle/quokkafb">Feedback form</a>'
        '<a href="/partner">Partner with us</a></main></body></html>'
    )
    net.get("https://quokkasoc.example/robots.txt").mock(return_value=html("", 404))
    net.get("https://quokkasoc.example/").mock(return_value=html(home))
    net.get("https://quokkasoc.example/partner").mock(return_value=html(partner))
    result = Enricher(polite(tmp_path), None).enrich(QUOKKA)
    assert by_field(result)["contactFormUrl"].value == "https://forms.gle/quokkafb"


def test_a_contact_link_on_an_events_page_does_not_beat_the_home_pages_feedback_form(
    tmp_path: Path, net: respx.MockRouter
) -> None:
    home = (
        f"<html><head><title>Quokka Society</title></head><body><main>{QUOKKA_TEXT}"
        '<a href="https://forms.gle/quokkafb">Feedback form</a>'
        '<a href="/events">Events</a></main></body></html>'
    )
    events = (
        "<html><head><title>Events - Quokka Society</title></head><body><main>"
        '<h1>Events</h1><a href="https://forms.gle/other">Contact us</a></main></body></html>'
    )
    net.get("https://quokkasoc.example/robots.txt").mock(return_value=html("", 404))
    net.get("https://quokkasoc.example/").mock(return_value=html(home))
    net.get("https://quokkasoc.example/events").mock(return_value=html(events))
    result = Enricher(polite(tmp_path), None).enrich(QUOKKA)
    assert by_field(result)["contactFormUrl"].value == "https://forms.gle/quokkafb"


def test_a_persons_github_page_is_a_sub_page(tmp_path: Path, net: respx.MockRouter) -> None:
    site = "https://jsmith.github.io/notes"
    home = (
        "<html><head><title>Notes</title></head><body>"
        '<header><a href="https://www.instagram.com/jsmith_photos/">Instagram</a></header>'
        f"<main>{QUOKKA_TEXT}</main></body></html>"
    )
    net.get("https://jsmith.github.io/robots.txt").mock(return_value=html("", 404))
    net.get(site).mock(return_value=html(home))
    target = Target(
        key="org-quokka-society",
        name="Quokka Society",
        level="university",
        org_type="society",
        website=site,
    )
    fields = by_field(Enricher(polite(tmp_path), None).enrich(target))
    # The header's account is the page owner's, not the society's.
    assert fields["socials"].value is None
