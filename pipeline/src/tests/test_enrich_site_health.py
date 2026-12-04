"""A stated website's health: which failures make it dead, legacy SRCF URLs
and domain hints that name only a shared host (missed-coverage review
2026-12-04)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import respx

from camsocs_pipeline.claims import missing_field, parser_field
from camsocs_pipeline.models.observation import IdentityHints, Observation
from camsocs_pipeline.sources.base import FetchResult, PoliteClient
from camsocs_pipeline.sources.websites.enrich import (
    Enricher,
    Target,
    TargetResult,
    _clean_url,
    _host_outage,
    _transient,
    targets_from,
)

UA = "camsocs-test/0.1 (+https://example.org/camsocs)"


def polite(tmp_path: Path) -> PoliteClient:
    return PoliteClient(
        user_agent=UA,
        cache_dir=tmp_path / "cache",
        min_interval=0.0,
        max_retries=0,
        sleep=lambda _s: None,
    )


def failed(outcome: str, detail: str | None, status: int | None = None) -> FetchResult:
    return FetchResult(
        url="https://quokka.example/",
        final_url="https://quokka.example/",
        outcome=outcome,  # type: ignore[arg-type]
        status=status,
        fetched_at="2026-12-04T00:00:00+00:00",
        detail=detail,
    )


def test_failures_that_may_pass_are_told_from_verdicts_on_the_site() -> None:
    assert _transient(failed("unreachable", "HTTP 500"))
    assert _transient(failed("unreachable", "HTTP 503"))
    assert _transient(failed("http_error", "HTTP 501", 501))
    assert _transient(failed("unreachable", "ReadTimeout: The read operation timed out"))
    assert _transient(failed("unreachable", "ConnectError: [Errno 104] Connection reset by peer"))
    assert _transient(failed("disallowed_by_robots", "robots.txt unreachable: HTTP 500"))
    # Verdicts: the name does not resolve, nothing listens, gone, walled.
    assert not _transient(failed("unreachable", "ConnectError: cannot resolve gone.example"))
    assert not _transient(
        failed("disallowed_by_robots", "robots.txt unreachable: ConnectError: cannot resolve x")
    )
    assert not _transient(failed("unreachable", "ConnectError: [Errno 111] Connection refused"))
    assert not _transient(failed("not_found", None, 404))
    assert not _transient(failed("access_restricted", None, 403))
    assert not _transient(failed("http_error", "HTTP 418", 418))


def server_error_site(net: respx.MockRouter, host: str) -> str:
    net.get(f"https://{host}/robots.txt").respond(404)
    net.get(f"https://{host}/").respond(500)
    return f"https://{host}/"


def test_a_server_error_is_not_recorded_dead_at_first(tmp_path: Path, net) -> None:
    url = server_error_site(net, "cuquokka.soc.example")
    result = Enricher(polite(tmp_path), None).enrich(
        Target(key="org-quokka", name="Quokka Society", website=url)
    )
    (record,) = result.website
    assert record.fields == []
    assert record.internal["website_health"]["last_status"] == 500
    assert result.transient_failure and result.lasting_failures == []
    assert any("not recorded dead yet" in note for note in result.notes)


def test_a_server_error_lasting_two_weeks_is_recorded_dead(tmp_path: Path, net) -> None:
    url = server_error_site(net, "cuquokka.soc.example")
    client = polite(tmp_path)
    client.failing_since = lambda _url: datetime.now(UTC) - timedelta(days=15)  # type: ignore[method-assign]
    result = Enricher(client, None).enrich(
        Target(key="org-quokka", name="Quokka Society", website=url)
    )
    claims = [(o.field, o.missing_reason) for r in result.website for o in r.fields]
    assert claims == [("website", "unreachable")]
    assert len(result.lasting_failures) == 1


def test_a_server_error_of_a_few_days_is_still_not_dead(tmp_path: Path, net) -> None:
    url = server_error_site(net, "cuquokka.soc.example")
    client = polite(tmp_path)
    client.failing_since = lambda _url: datetime.now(UTC) - timedelta(days=5)  # type: ignore[method-assign]
    result = Enricher(client, None).enrich(
        Target(key="org-quokka", name="Quokka Society", website=url)
    )
    assert [o for r in result.website for o in r.fields] == []


def test_a_host_that_does_not_resolve_is_dead_at_once(tmp_path: Path, net) -> None:
    net.get("https://gone.example/robots.txt").mock(
        side_effect=httpx.ConnectError("cannot resolve gone.example")
    )
    result = Enricher(polite(tmp_path), None).enrich(
        Target(key="org-gone", name="Gone Society", website="https://gone.example/")
    )
    claims = [(o.field, o.missing_reason) for r in result.website for o in r.fields]
    assert claims == [("website", "unreachable")]
    assert not result.transient_failure


def lasting(key: str) -> TargetResult:
    result = TargetResult(Target(key=key, name=key, website=f"https://{key}.soc.example/"))
    record = Observation(
        source_type="society_website",
        source_key=f"https://{key}.soc.example/",
        source_url=f"https://{key}.soc.example/",
        retrieved_at=datetime(2026, 12, 3, tzinfo=UTC),
        entity_type="organisation",
        identity=IdentityHints(name=key),
        entity_key=f"org-{key}",
    )
    claim = missing_field("website", "unreachable", extractor="website.health", evidence="primary")
    record.fields.append(claim)
    result.website = [record]
    result.transient_failure = True
    result.lasting_failures = [(record, claim)]
    return result


def test_a_shared_hosts_outage_records_none_of_its_sites_dead() -> None:
    results = [lasting("cultc"), lasting("cukbs"), lasting("curlfc")]
    _host_outage(results)
    assert all(r.website[0].fields == [] for r in results)
    assert all("host outage" in r.notes[-1] for r in results)


def test_two_failing_sites_are_not_an_outage() -> None:
    results = [lasting("cultc"), lasting("cukbs"), TargetResult(Target(key="ok", name="ok"))]
    _host_outage(results)
    assert all(len(r.website[0].fields) == 1 for r in results[:2])


def test_a_legacy_srcf_url_goes_to_the_host_that_still_answers() -> None:
    assert _clean_url("https://srcf.ucam.org/curiding") == "https://www.srcf.ucam.org/curiding"
    assert _clean_url("http://SRCF.ucam.org/ebc/") == "http://www.srcf.ucam.org/ebc/"
    assert _clean_url("https://www.srcf.ucam.org/cujs/") == "https://www.srcf.ucam.org/cujs/"
    assert _clean_url("https://curiding.soc.srcf.net/") == "https://curiding.soc.srcf.net/"


def stated(url: str, *, domain: str | None = None) -> Observation:
    return Observation(
        source_type="su_profile",
        source_key="su-1",
        source_url="https://su.example/1",
        retrieved_at=datetime(2026, 12, 3, tzinfo=UTC),
        entity_type="organisation",
        identity=IdentityHints(name="Riding Club", website_domain=domain),
        entity_key="org-riding",
        fields=[parser_field("website", url, extractor="t", evidence="primary")],
    )


def test_a_domain_hint_naming_only_a_shared_host_is_no_website() -> None:
    (target,), _ = targets_from([stated("srcf.ucam.org/curiding", domain="srcf.ucam.org")])
    assert target.website == "https://www.srcf.ucam.org/curiding"
    assert target.fallbacks == []
    # A society's own domain hint is still read as a fallback.
    (target,), _ = targets_from([stated("https://a.example/x", domain="quokkasoc.example")])
    assert target.fallbacks == ["https://quokkasoc.example"]


def test_a_whole_server_down_for_weeks_robots_txt_included_is_recorded_dead(
    tmp_path: Path, net
) -> None:
    # Review 2026-12-04: a robots.txt 500 used to leave no failure note, so
    # the grace never ran out and such a site was never recorded dead.
    net.get("https://cuquokka.soc.example/robots.txt").respond(500)
    net.get("https://cuquokka.soc.example/").respond(500)
    at = [datetime(2026, 11, 1, tzinfo=UTC)]
    target = Target(
        key="org-quokka", name="Quokka Society", website="https://cuquokka.soc.example/"
    )
    claims: list[list[tuple[str | None, str | None]]] = []
    for _week in range(4):
        client = PoliteClient(
            user_agent=UA,
            cache_dir=tmp_path / "cache",
            min_interval=0.0,
            max_retries=0,
            sleep=lambda _s: None,
            now=lambda: at[0],
        )
        result = Enricher(client, None).enrich(target)
        assert result.transient_failure
        claims.append([(o.field, o.missing_reason) for r in result.website for o in r.fields])
        at[0] += timedelta(days=7)
    # Day 0, 7, 14 (the grace has run out), 21.
    assert claims[:2] == [[], []]
    assert claims[2] == [("website", "unreachable")]
    assert claims[3] == [("website", "unreachable")]


def answered(key: str) -> TargetResult:
    result = TargetResult(Target(key=key, name=key, website=f"https://{key}.soc.example/"))
    result.home_answered = True
    return result


def test_a_few_failing_sites_on_a_host_whose_others_answer_are_no_outage() -> None:
    # Three SRCF sites broken for good must not excuse each other while the
    # rest of SRCF answers in the same run.
    failing = [lasting("cultc"), lasting("cukbs"), lasting("curlfc")]
    _host_outage([*failing, *(answered(f"ok{i}") for i in range(10))])
    assert all(len(r.website[0].fields) == 1 for r in failing)


def test_most_of_a_host_failing_together_is_an_outage() -> None:
    failing = [lasting(f"down{i}") for i in range(6)]
    _host_outage([*failing, *(answered(f"ok{i}") for i in range(4))])
    assert all(r.website[0].fields == [] for r in failing)
