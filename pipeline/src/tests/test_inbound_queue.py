"""The inbox queue's wire (ENG-284): `retry` marks, robot headers on
`PendingMail`, `ConvexLoader.inbound_summary` over pages, and the monitor's
`inbox_queue` check. Synthetic mail and invented counts only."""

from __future__ import annotations

import json
from datetime import UTC, datetime

import httpx
import pytest
from pydantic import ValidationError

import camsocs_pipeline.pipeline.load as load
from camsocs_pipeline.models.wire import InboundMark, PendingMail
from camsocs_pipeline.monitor import INBOX_NAME, check_inbox_queue
from camsocs_pipeline.pipeline.load import ConvexLoader

SITE = "https://happy-otter-123.convex.site"
NOW_MS = int(datetime(2026, 11, 28, 12, 0, tzinfo=UTC).timestamp() * 1000)
HOUR_MS = 3_600_000


@pytest.fixture(autouse=True)
def _no_backoff(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(load.time, "sleep", lambda _seconds: None)


def loader(**kwargs) -> ConvexLoader:
    return ConvexLoader(SITE, "test-key", max_retries=1, **kwargs)


# --- wire ------------------------------------------------------------------------------


def test_retry_is_a_mark_outcome_and_old_ones_still_are() -> None:
    mark = InboundMark(message_id="<a@x>", extraction="retry", note="httpx.ReadTimeout")
    assert mark.to_wire() == {
        "messageId": "<a@x>",
        "extraction": "retry",
        "note": "httpx.ReadTimeout",
    }
    for status in ("pending", "done", "failed", "skipped"):
        assert InboundMark(message_id="<a@x>", extraction=status).extraction == status
    with pytest.raises(ValidationError):
        InboundMark(message_id="<a@x>", extraction="later")


def test_pending_mail_reads_robot_headers_and_attempts_when_present() -> None:
    base = {"messageId": "<a@x>", "receivedAt": 1, "from": "l@x", "subject": "s", "text": "t"}
    old = PendingMail.model_validate(base)
    assert old.auto_submitted is None and old.precedence is None and old.attempts is None
    new = PendingMail.model_validate(
        {**base, "autoSubmitted": "auto-replied", "precedence": "bulk", "attempts": 2}
    )
    assert (new.auto_submitted, new.precedence, new.attempts) == ("auto-replied", "bulk", 2)


# --- inbound_summary -------------------------------------------------------------------


def page(**overrides) -> dict:
    body = {
        "rows": 2,
        "byExtraction": {"pending": 1, "done": 0, "failed": 0, "skipped": 1},
        "byNote": [{"category": "no events", "count": 1}, {"category": "none", "count": 1}],
        "senderVerified": {"yes": 1, "no": 1},
        "hasListId": {"yes": 0, "no": 2},
        "hasOrgKey": {"yes": 1, "no": 1},
        "robotHeader": {"yes": 0, "no": 2},
        "retrying": 0,
        "coolingDown": 0,
        "oldestPendingReceivedAt": NOW_MS - 10 * HOUR_MS,
        "oldestFreshPendingReceivedAt": NOW_MS - 10 * HOUR_MS,
        "days": [
            {"day": "2026-11-27", "received": 2, "pending": 1, "done": 0, "failed": 0, "skipped": 1}
        ],
        "isDone": True,
        "continueCursor": "end",
    }
    return {**body, **overrides}


def test_inbound_summary_adds_up_every_page(net) -> None:
    route = net.post(f"{SITE}/api/pipeline/inbound/summary").mock(
        side_effect=[
            httpx.Response(200, json=page(isDone=False, continueCursor="c1")),
            httpx.Response(
                200,
                json=page(
                    oldestPendingReceivedAt=NOW_MS - 60 * HOUR_MS,
                    byExtraction={"pending": 1, "done": 0, "failed": 2, "skipped": 0},
                    oldestFreshPendingReceivedAt=None,
                    retrying=1,
                ),
            ),
        ]
    )
    summary = loader().inbound_summary(now_ms=NOW_MS)
    assert [json.loads(call.request.content) for call in route.calls] == [{}, {"cursor": "c1"}]
    assert summary["rows"] == 4
    assert summary["byExtraction"] == {"pending": 2, "done": 0, "failed": 2, "skipped": 1}
    assert summary["byNote"] == {"no events": 2, "none": 2}
    assert summary["senderVerified"] == {"yes": 2, "no": 2}
    assert summary["retrying"] == 1
    assert summary["oldestPendingAgeHours"] == 60.0
    # The 60-hour-old mail is retrying: the fresh age is the other page's.
    assert summary["oldestFreshPendingAgeHours"] == 10.0
    assert len(summary["days"]) == 14
    assert summary["days"][-1]["day"] == "2026-11-28"
    assert summary["days"][-2] == {
        "day": "2026-11-27",
        "received": 4,
        "pending": 2,
        "done": 0,
        "failed": 0,
        "skipped": 2,
    }


def test_inbound_summary_is_zero_in_a_dry_run() -> None:
    summary = ConvexLoader("", "", dry_run=True).inbound_summary(now_ms=NOW_MS)
    assert summary["rows"] == 0 and summary["oldestPendingAgeHours"] is None


def test_the_inbox_summary_command_prints_counts_only(net, make_settings) -> None:
    from click.testing import CliRunner

    from camsocs_pipeline.cli import cli

    net.post(f"{SITE}/api/pipeline/inbound/summary").mock(
        return_value=httpx.Response(200, json=page())
    )
    settings = make_settings(convex_http_url=SITE, pipeline_api_key="test-key")
    result = CliRunner().invoke(cli, ["inbox-summary"], obj={"settings": settings})
    assert result.exit_code == 0, result.output
    counts = json.loads(result.output)
    assert counts["byExtraction"]["skipped"] == 1 and counts["rows"] == 2
    assert "test-key" not in result.output


# --- the monitor's inbox_queue -----------------------------------------------------------


def answer(*, pending=1, failed=0, age=5.0) -> dict:
    return {
        "byExtraction": {"pending": pending, "done": 3, "failed": failed, "skipped": 9},
        "retrying": 0,
        "oldestPendingAgeHours": age,
    }


def status_with(failed: int) -> dict:
    return {"checks": [{"name": INBOX_NAME, "detail": {"failed": failed}}]}


def test_ok_with_a_fresh_queue_and_counts_only() -> None:
    result = check_inbox_queue(lambda: answer(), {})
    assert result.name == "inbox_queue" and result.status == "ok" and result.value == 0
    assert not result.shadow
    assert set(result.detail) == {
        "pending",
        "failed",
        "failedBefore",
        "retrying",
        "oldestPendingHours",
        "maxPendingHours",
    }


def test_fails_when_the_oldest_pending_mail_is_older_than_48_hours() -> None:
    assert check_inbox_queue(lambda: answer(age=48.0), {}).status == "ok"
    result = check_inbox_queue(lambda: answer(age=48.1), {})
    assert result.status == "failed" and result.value == 1


def test_a_retrying_mail_is_judged_by_failed_not_by_its_age() -> None:
    # The oldest pending mail (60 h) is retrying; the oldest fresh one is 5 h old.
    retrying = {**answer(age=60.0), "oldestFreshPendingAgeHours": 5.0, "retrying": 1}
    result = check_inbox_queue(lambda: retrying, {})
    assert result.status == "ok" and result.detail["oldestPendingHours"] == 5.0
    # Only retrying mail pending: no age to judge.
    only = {**answer(age=60.0), "oldestFreshPendingAgeHours": None, "retrying": 1}
    assert check_inbox_queue(lambda: only, {}).status == "ok"
    # A fresh mail stuck (an outage leaves it pending) still pages.
    stuck = {**answer(age=60.0), "oldestFreshPendingAgeHours": 50.0}
    assert check_inbox_queue(lambda: stuck, {}).status == "failed"


def test_fails_when_failed_rose_since_the_previous_run() -> None:
    assert check_inbox_queue(lambda: answer(failed=2), status_with(2)).status == "ok"
    rose = check_inbox_queue(lambda: answer(failed=3, age=50), status_with(2))
    assert rose.status == "failed" and rose.value == 2
    assert rose.detail["failedBefore"] == 2
    # No previous count: nothing to compare, only the age is judged.
    assert check_inbox_queue(lambda: answer(failed=7), {}).status == "ok"


def test_an_empty_queue_is_ok_and_an_outage_is_unknown() -> None:
    assert check_inbox_queue(lambda: answer(pending=0, age=None), {}).status == "ok"

    def broken() -> dict:
        raise httpx.ConnectError("down")

    result = check_inbox_queue(broken, {})
    assert result.status == "unknown" and result.reason == "ConnectError"
    assert check_inbox_queue(lambda: {"byExtraction": None}, {}).status == "unknown"
