"""The polite client remembers when a run of failed fetches began
(`failing_since`), so a day's outage is told from a site failing for weeks."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

from camsocs_pipeline.sources.base import PoliteClient

UA = "camsocs-test/0.1 (+https://example.org/camsocs)"
URL = "https://soc.example/"


class Clock:
    def __init__(self) -> None:
        self.at = datetime(2026, 11, 1, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.at


def client(tmp_path: Path, clock: Clock) -> PoliteClient:
    return PoliteClient(
        user_agent=UA,
        cache_dir=tmp_path / "cache",
        min_interval=0.0,
        max_retries=0,
        sleep=lambda _s: None,
        now=clock,
    )


def test_a_run_of_failures_keeps_its_start_until_a_success(tmp_path: Path, net) -> None:
    clock = Clock()
    polite = client(tmp_path, clock)
    net.get("https://soc.example/robots.txt").respond(404)
    page = net.get(URL)
    assert polite.failing_since(URL) is None

    page.respond(500)
    polite.fetch(URL)
    started = clock.at
    assert polite.failing_since(URL) == started

    clock.at += timedelta(days=7)
    polite.fetch(URL)
    assert polite.failing_since(URL) == started  # still the same outage

    clock.at += timedelta(days=1)
    page.respond(200, text="<html>back</html>", headers={"content-type": "text/html"})
    assert polite.fetch(URL).ok
    assert polite.failing_since(URL) is None

    clock.at += timedelta(days=30)
    page.respond(503)
    polite.fetch(URL)
    assert polite.failing_since(URL) == clock.at  # a new run, not the old one


def test_a_not_modified_answer_also_ends_the_run(tmp_path: Path, net) -> None:
    clock = Clock()
    polite = client(tmp_path, clock)
    net.get("https://soc.example/robots.txt").respond(404)
    page = net.get(URL)
    page.respond(200, text="<html>x</html>", headers={"etag": '"v1"', "content-type": "text/html"})
    polite.fetch(URL)
    clock.at += timedelta(days=1)
    page.respond(500)
    polite.fetch(URL)
    assert polite.failing_since(URL) is not None
    clock.at += timedelta(days=1)
    page.respond(304)
    assert polite.fetch(URL).outcome == "unchanged"
    assert polite.failing_since(URL) is None


def test_an_older_note_without_a_start_reads_its_own_date(tmp_path: Path) -> None:
    polite = client(tmp_path, Clock())
    _body, meta = polite.cache_paths(URL)
    meta.parent.mkdir(parents=True)
    meta.with_suffix(".last-failure.json").write_text(
        '{"url": "https://soc.example/", "outcome": "unreachable", '
        '"fetched_at": "2026-10-01T00:00:00+00:00", "detail": "HTTP 500"}'
    )
    assert polite.failing_since(URL) == datetime(2026, 10, 1, tzinfo=UTC)


def test_an_older_note_ends_with_a_later_success_in_the_cache(tmp_path: Path, net) -> None:
    # Review 2026-12-04: notes written before successes were marked carry no
    # `recovered_at`; a 200 cached after the note still ends that run, so the
    # next failure starts a new one (http://round.soc.srcf.net: 500 on 25 Oct,
    # 200 on 2 Dec).
    clock = Clock()
    clock.at = datetime(2026, 12, 2, tzinfo=UTC)
    polite = client(tmp_path, clock)
    net.get("https://soc.example/robots.txt").respond(404)
    page = net.get(URL)
    page.respond(200, text="<html>back</html>", headers={"content-type": "text/html"})
    _body, meta = polite.cache_paths(URL)
    meta.parent.mkdir(parents=True)
    note = meta.with_suffix(".last-failure.json")
    legacy = (
        '{"url": "https://soc.example/", "outcome": "unreachable", '
        '"fetched_at": "2026-10-25T00:00:00+00:00", "detail": "HTTP 500"}'
    )
    note.write_text(legacy)
    assert polite.fetch(URL).ok
    # As the old code left it: a success that did not touch the note.
    note.write_text(legacy)
    assert polite.failing_since(URL) is None

    clock.at = datetime(2026, 12, 5, tzinfo=UTC)
    page.respond(500)
    polite.fetch(URL)
    assert polite.failing_since(URL) == clock.at


def test_a_robots_txt_that_does_not_answer_starts_a_run_for_the_page(tmp_path: Path, net) -> None:
    clock = Clock()
    net.get("https://soc.example/robots.txt").respond(500)
    net.get(URL).respond(500)
    started = clock.at
    for _week in range(5):
        # A new client each run, as each harvest has (robots.txt is re-read).
        result = client(tmp_path, clock).fetch(URL)
        assert result.outcome == "disallowed_by_robots"
        assert client(tmp_path, clock).failing_since(URL) == started
        clock.at += timedelta(days=7)
