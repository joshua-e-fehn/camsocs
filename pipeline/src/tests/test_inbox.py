"""The `inbox` stage (source-research §16) on synthetic list mail: sender
identification, extraction, term-week dates, visibility, attachments,
outcomes, and the post-then-mark order — offline (fake LLM, respx Convex)."""

from __future__ import annotations

import base64
import io
import json
from datetime import UTC, datetime

import httpx
import openai
import pytest
import respx
from PIL import Image

import camsocs_pipeline.pipeline.load as load
from camsocs_pipeline.extract.dedupe import EventIndex
from camsocs_pipeline.extract.when import TermCalendar
from camsocs_pipeline.models.observation import EventObservation
from camsocs_pipeline.models.wire import InboundAttachment, PendingMail
from camsocs_pipeline.pipeline.load import ConvexLoader
from camsocs_pipeline.pipeline.state import load_state
from camsocs_pipeline.pipeline.sync import run_sync
from camsocs_pipeline.resolve.lookup import OrgLookup
from camsocs_pipeline.sources.inbox import (
    forwarded_headers,
    identify_sender,
    is_list_mail,
    list_name_of,
    parse_sender,
    robot_reason,
    strip_robot_suffix,
)
from camsocs_pipeline.stages import inbox
from camsocs_pipeline.staging.store import StagingStore
from tests.fakes import (
    EXPECTED_WEEKLY_STARTS,
    FORWARDED,
    FORWARDED_REPLY,
    MAILCHIMP_CONFIRM,
    NOT_LIST,
    QUOKKA_KEY,
    REQUEST_WELCOME,
    TALKS_RELAY_TEXT,
    WEEKLY,
    WEEKLY_REPLY,
    WELCOME,
    FakeLLM,
    invalid_reply,
    known_orgs_records,
)

SITE = "https://happy-otter-123.convex.site"


@pytest.fixture(autouse=True)
def _no_backoff(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(load.time, "sleep", lambda _seconds: None)


def replies(text: str, _tier: str):
    assert "talks.cam" not in text, "talks.cam content reached the model"
    if "Marsupials" in text:
        return WEEKLY_REPLY
    if "Orrery" in text:
        return FORWARDED_REPLY
    if "Welcome to list" in text:
        return {"events": []}
    if "BROKEN" in text:
        return invalid_reply()
    if "OFFLINE" in text:
        return openai.APIConnectionError(request=httpx.Request("POST", "http://llm.test"))
    raise AssertionError(f"unexpected LLM request: {text[:80]}")


def tools(llm: FakeLLM | None = None, loader=None, index: EventIndex | None = None):
    return inbox.InboxTools(
        llm=llm or FakeLLM(replies),
        memo=None,
        known=OrgLookup.from_records(known_orgs_records()),
        index=index or EventIndex(),
        calendar=TermCalendar.default(),
        loader=loader,
        now=lambda: datetime(2026, 11, 1, 12, 0, tzinfo=UTC),
    )


def titles(outcome) -> dict[str, EventObservation]:
    return {
        next(f.value for f in event.fields if f.field == "title"): event for event in outcome.events
    }


def starts(event: EventObservation) -> int:
    return next(f.value for f in event.fields if f.field == "startsAt")


# --- sender identification ---------------------------------------------------------------


def test_sender_helpers() -> None:
    assert parse_sender('"CU Orrery Club" <Soc-Orrery@lists.cam.ac.uk>').address == (
        "soc-orrery@lists.cam.ac.uk"
    )
    forwarded = forwarded_headers(FORWARDED.text)
    assert forwarded is not None and forwarded.list_name == "soc-orrery-announce"
    assert forwarded.subject == "Orrery Club: Michaelmas termcard"
    assert list_name_of(WEEKLY) == "soc-cuqas"
    assert is_list_mail(WEEKLY) and is_list_mail(FORWARDED)
    assert not is_list_mail(NOT_LIST)


def test_identify_sender_by_list_and_address_of_a_verified_sender() -> None:
    known = OrgLookup.from_records(known_orgs_records())
    assert identify_sender(WEEKLY, known).org_key == QUOKKA_KEY
    assert identify_sender(NOT_LIST, known).org_key is None
    direct = WEEKLY.model_copy(
        update={"list_id": None, "from_": "Committee <committee@cuqas.example.org>"}
    )
    assert identify_sender(direct, known).how == "sender address"
    recorded = NOT_LIST.model_copy(update={"org_key": "org-x"})
    assert identify_sender(recorded, known).org_key == "org-x"


def test_what_a_sender_writes_never_attributes_a_mail() -> None:
    known = OrgLookup.from_records(known_orgs_records())
    # Unverified: a forged List-Id or sender address speaks for nobody.
    forged = WEEKLY.model_copy(update={"sender_verified": False})
    assert identify_sender(forged, known).org_key is None
    assert identify_sender(forged, known).how.startswith("sender not verified")
    # A display name alone, even on a verified (webmail) sender.
    by_name = WEEKLY.model_copy(
        update={"list_id": None, "from_": '"CU Orrery Club" <someone@gmail.com>'}
    )
    assert identify_sender(by_name, known).org_key is None
    # An inline-forwarded header block is body text.
    assert identify_sender(FORWARDED, known).org_key is None


# --- one mail at a time ----------------------------------------------------------------------


def test_a_mail_dated_in_the_future_is_clamped_to_now() -> None:
    fast_clock = tools()
    fast_clock.now = lambda: datetime(2026, 10, 19, 6, 0, tzinfo=UTC)  # before the Date header
    outcome = inbox.process_mail(WEEKLY, fast_clock)
    (activity,) = outcome.extra
    assert activity.fields[0].value == int(
        datetime(2026, 10, 19, 6, 0, tzinfo=UTC).timestamp() * 1000
    )
    assert all(e.retrieved_at <= datetime(2026, 10, 19, 6, 0, tzinfo=UTC) for e in outcome.events)


def test_a_weekly_newsletter_becomes_dated_cam_only_events() -> None:
    llm = FakeLLM(replies)
    outcome = inbox.process_mail(WEEKLY, tools(llm))
    assert outcome.extraction == "done" and outcome.org_key == QUOKKA_KEY
    found = titles(outcome)
    assert {title: starts(event) for title, event in found.items()} == EXPECTED_WEEKLY_STARTS
    assert found["Pub Quiz"].visibility == "cam_only"
    assert found["Punting social"].visibility == "members_only"
    assert all(e.source_url == f"inbound:{WEEKLY.message_id}" for e in outcome.events)
    # The organisation's own list is primary evidence.
    assert {f.evidence for e in outcome.events for f in e.fields} == {"primary"}
    # Contact details never reach the model; the calendar facts do.
    sent = llm.calls[0]["text"]
    assert "@" not in sent and "07700" not in sent
    assert "Week 1 starts Thursday 8 October 2026" in sent
    assert llm.calls[0]["tier"] == "bulk" and llm.calls[0]["version"] == "email_events_v1"
    # The mail is dated activity of the society.
    (activity,) = outcome.extra
    assert activity.entity_key == QUOKKA_KEY
    assert activity.fields[0].field == "lastActiveAt"
    assert activity.fields[0].value == WEEKLY.received_at


def test_an_inline_forward_is_read_but_not_attributed() -> None:
    outcome = inbox.process_mail(FORWARDED, tools())
    # Its header block is a list signal, never an attribution: the events are
    # read, unattributed, and claim no organisation's activity.
    assert outcome.extraction == "done" and outcome.org_key is None
    assert outcome.extra == []
    assert all(event.organisers == [] for event in outcome.events)
    found = titles(outcome)
    # Week 1 Thursday 8pm BST = 19:00 UTC; Week 4 Tuesday 7pm GMT.
    assert starts(found["Freshers' Stargazing"]) == int(
        datetime(2026, 10, 8, 19, 0, tzinfo=UTC).timestamp() * 1000
    )
    assert starts(found["Building a Tellurion workshop"]) == int(
        datetime(2026, 11, 3, 19, 0, tzinfo=UTC).timestamp() * 1000
    )


def test_non_list_mail_is_skipped_before_any_llm_call() -> None:
    llm = FakeLLM(replies)
    outcome = inbox.process_mail(NOT_LIST, tools(llm))
    assert outcome.extraction == "skipped" and outcome.notes == ["not list mail"]
    assert llm.calls == []


def test_mail_talks_cam_sent_is_skipped_whole() -> None:
    llm = FakeLLM(replies)
    by_sender = WEEKLY.model_copy(
        update={"message_id": "<talks@example>", "from_": "Talks <noreply@talks.cam.ac.uk>"}
    )
    by_list = WEEKLY.model_copy(
        update={"message_id": "<talks-list@example>", "list_id": "zoology.talks.cam.ac.uk"}
    )
    for mail in (by_sender, by_list):
        assert inbox.is_talks_cam_mail(mail)
        outcome = inbox.process_mail(mail, tools(llm))
        assert outcome.extraction == "skipped"
        assert "talks.cam" in outcome.notes[0]
    assert llm.calls == []
    assert not inbox.is_talks_cam_mail(WEEKLY)


def test_talks_cam_announcements_never_reach_the_model() -> None:
    # A society relaying a talk (PLAN.md 2026-10-10): skipped whole.
    llm = FakeLLM(replies)
    relayed = WEEKLY.model_copy(update={"message_id": "<relay@example>", "text": TALKS_RELAY_TEXT})
    linked = WEEKLY.model_copy(
        update={
            "message_id": "<relay-2@example>",
            "text": WEEKLY.text + "\n\nFull details: https://talks.cam.ac.uk/talk/index/123456",
        }
    )
    # A digest forwarded on by a society: talks.cam is the forwarded sender,
    # and the link sits in a paragraph of its own.
    forwarded = WEEKLY.model_copy(
        update={
            "message_id": "<relay-3@example>",
            "list_id": "soc-cugs.lists.cam.ac.uk",
            "text": (
                "Of interest to members!\n\n"
                "---------- Forwarded message ---------\n"
                "From: talks.cam <noreply@talks.cam.ac.uk>\n"
                "Subject: This week's talks\n\n"
                "Quantum wombats, Prof. Example, Tuesday 4 November 4pm, LT1\n\n"
                "Abstract: wombats in superposition.\n"
            ),
        }
    )
    for mail in (relayed, linked, forwarded):
        assert inbox.is_talks_cam_mail(mail), mail.message_id
        outcome = inbox.process_mail(mail, tools(llm))
        assert outcome.extraction == "skipped"
        assert "talks.cam" in outcome.notes[0]
    assert llm.calls == []


def test_a_mail_mentioning_talks_cam_loses_only_those_paragraphs() -> None:
    llm = FakeLLM(replies)
    text = WEEKLY.text + "\n\nWe also list our talks on talks.cam.ac.uk, wombats and all.\n"
    mention = WEEKLY.model_copy(update={"message_id": "<mention@example>", "text": text})
    assert not inbox.is_talks_cam_mail(mention)
    outcome = inbox.process_mail(mention, tools(llm))
    assert outcome.extraction == "done" and outcome.org_key == QUOKKA_KEY
    assert "1 talks.cam paragraphs removed" in outcome.notes
    (call,) = llm.calls
    assert "talks.cam" not in call["text"] and "wombats" not in call["text"]
    assert all("talks.cam" not in e.model_dump_json() for e in outcome.events)


def test_strip_talks_cam_cuts_whole_paragraphs() -> None:
    text = "Keep me.\n\nSee talks.cam.ac.uk/talk/index/1\nline two\n \nKeep me too."
    assert inbox.strip_talks_cam(text) == ("Keep me.\n\nKeep me too.", 1)
    assert inbox.strip_talks_cam("No link here.") == ("No link here.", 0)
    # A mail that is nothing but talks.cam never reaches the model.
    llm = FakeLLM(replies)
    only = WEEKLY.model_copy(
        update={
            "message_id": "<only-talks@example>",
            "subject": "Seminar http://talks.cam.ac.uk/talk/index/2",
            "text": "Seminar today: https://talks.cam.ac.uk/talk/index/2",
        }
    )
    outcome = inbox.process_mail(only, tools(llm))
    assert outcome.extraction == "skipped" and llm.calls == []


def test_a_mail_without_events_is_skipped_but_still_counts_as_activity() -> None:
    quiet = WEEKLY.model_copy(
        update={
            "message_id": "<quiet@lists.cam.ac.uk>",
            "subject": "Committee news",
            "text": "Welcome to list members old and new. Nothing on this week.",
        }
    )
    outcome = inbox.process_mail(quiet, tools())
    assert outcome.extraction == "skipped" and "no events" in outcome.notes
    assert outcome.org_key == QUOKKA_KEY and len(outcome.extra) == 1


# --- robot mail -------------------------------------------------------------------------------


def _robot_llm(_text: str, _tier: str):
    raise AssertionError("robot mail reached the model")


@pytest.mark.parametrize(
    ("mail", "reason"),
    [
        # Sympa's welcome, from its robot address: no activity any more.
        (WELCOME, "sender sympa@"),
        (REQUEST_WELCOME, "sender -request"),
        (WEEKLY.model_copy(update={"from_": "soc-cuqas-owner@lists.cam.ac.uk"}), "sender -owner"),
        (WEEKLY.model_copy(update={"from_": "soc-cuqas-editor@lists.cam.ac.uk"}), "sender -editor"),
        (
            WEEKLY.model_copy(
                update={"from_": "soc-cuqas-bounces+jq999=cam.ac.uk@lists.cam.ac.uk"}
            ),
            "sender -bounces",
        ),
        (
            WEEKLY.model_copy(update={"from_": "Listmaster <listmaster@lists.cam.ac.uk>"}),
            "sender listmaster@",
        ),
        # Sender and headers look like the society's; the subject gives it away.
        (MAILCHIMP_CONFIRM, "subscription notice subject"),
        (
            WEEKLY.model_copy(update={"subject": "You have been unsubscribed", "list_id": None}),
            "subscription notice subject",
        ),
        (
            WEEKLY.model_copy(update={"subject": "Subscription confirmation", "list_id": None}),
            "subscription notice subject",
        ),
    ],
)
def test_robot_mail_is_skipped_and_claims_nothing(mail: PendingMail, reason: str) -> None:
    assert robot_reason(mail) == reason
    llm = FakeLLM(_robot_llm)
    outcome = inbox.process_mail(mail, tools(llm))
    assert outcome.extraction == "skipped" and outcome.robot
    assert outcome.notes == [f"robot mail ({reason})"]
    assert outcome.org_key is None and outcome.extra == [] and outcome.events == []
    assert llm.calls == []


def test_auto_submitted_and_precedence_headers_mark_robot_mail() -> None:
    # The server stores the headers' keywords (lib/inbound-email.ts `robotHeader`).
    replied = WEEKLY.model_copy(update={"auto_submitted": "auto-replied"})
    assert robot_reason(replied) == "Auto-Submitted: auto-replied"
    assert robot_reason(WEEKLY.model_copy(update={"auto_submitted": "no"})) is None
    assert robot_reason(WEEKLY.model_copy(update={"precedence": "junk"})) == "Precedence: junk"
    # Every list mail is `Precedence: list` or `bulk`.
    for value in ("list", "bulk"):
        assert robot_reason(WEEKLY.model_copy(update={"precedence": value})) is None
    # As read from `inbound/pending`.
    wire = PendingMail.model_validate(
        {**WEEKLY.model_dump(by_alias=True), "autoSubmitted": "auto-generated", "attempts": 1}
    )
    assert wire.auto_submitted == "auto-generated" and wire.attempts == 1
    assert robot_reason(wire) == "Auto-Submitted: auto-generated"


def test_a_normal_list_announcement_is_not_robot_mail() -> None:
    assert robot_reason(WEEKLY) is None
    assert robot_reason(FORWARDED) is None
    welcome_week = WEEKLY.model_copy(update={"subject": "Welcome to Week 2! Subscribe to our feed"})
    assert robot_reason(welcome_week) is None
    outcome = inbox.process_mail(WEEKLY, tools())
    assert outcome.extraction == "done" and not outcome.robot and len(outcome.extra) == 1


def test_robot_suffixes_count_on_a_list_host_only() -> None:
    # A society's or a paper's role address is a person writing, not a robot.
    for address in (
        "Varsity <features-editor@varsity.co.uk>",
        "magazine-editor@srcf.net",
        "events-owner@cuquokka.example.org",
        "membership-request@example.org",
        "newsletter-subscribe@example.org",
    ):
        mail = WEEKLY.model_copy(update={"from_": address})
        assert robot_reason(mail) is None, address
    # On a list host they are the list software, as is Sympa's VERP bounce.
    for address, reason in (
        ("soc-x-editor@lists.cam.ac.uk", "sender -editor"),
        ("soc-x-bounces@lists.srcf.net", "sender -bounces"),
        ("bounce+soc-quokka==ae123==cam.ac.uk@lists.cam.ac.uk", "sender bounce+"),
        ("MAILER-DAEMON@mx.example.org", "sender mailer-daemon@"),
    ):
        mail = WEEKLY.model_copy(update={"from_": address})
        assert robot_reason(mail) == reason, address


def test_an_announcement_with_a_subscription_like_subject_is_not_robot_mail() -> None:
    # Distributed through the list (List-Id) or from its posting address.
    for subject in (
        "Subscription confirmed: our Michaelmas termcard",
        "You're subscribed! Freshers week events",
        "Confirm your subscription to our newsletter and see our events",
    ):
        assert robot_reason(WEEKLY.model_copy(update={"subject": subject})) is None, subject
    posting = WEEKLY.model_copy(
        update={"from_": "soc-quokka@lists.cam.ac.uk", "list_id": None, "subject": "Welcome!"}
    )
    for subject in ("You have been unsubscribed", "Welcome to list of Michaelmas events"):
        assert robot_reason(posting.model_copy(update={"subject": subject})) is None, subject
    # Event information in the subject: an announcement, even without a List-Id.
    bare = WEEKLY.model_copy(update={"list_id": None})
    for subject in (
        "You’re subscribed! Welcome drinks Tues 8pm",
        "Subscription confirmed? Here's our termcard: Fri 7pm quiz",
    ):
        assert robot_reason(bare.model_copy(update={"subject": subject})) is None, subject
    # A curly apostrophe still reads as a notice.
    notice = bare.model_copy(update={"subject": "You’re now subscribed"})
    assert robot_reason(notice) == "subscription notice subject"


def test_robot_suffixes_are_cut_from_list_names() -> None:
    assert strip_robot_suffix("soc-cuqas-request") == "soc-cuqas"
    assert strip_robot_suffix("soc-cuqas-owner") == "soc-cuqas"
    assert strip_robot_suffix("soc-cuqas") == "soc-cuqas"
    assert list_name_of(REQUEST_WELCOME) == "soc-cuqas"


def test_an_unverified_mail_claims_no_activity() -> None:
    forged = WEEKLY.model_copy(update={"sender_verified": False})
    outcome = inbox.process_mail(forged, tools())
    assert outcome.org_key is None and outcome.extra == []
    assert all(event.organisers == [] for event in outcome.events)
    assert {f.evidence for e in outcome.events for f in e.fields} == {"secondary"}


def test_an_invalid_reply_fails_and_a_transport_error_is_marked_for_retry() -> None:
    broken = WEEKLY.model_copy(
        update={"message_id": "<b@x>", "subject": "News", "text": "BROKEN reply please"}
    )
    assert inbox.process_mail(broken, tools()).extraction == "failed"
    offline = WEEKLY.model_copy(
        update={"message_id": "<o@x>", "subject": "News", "text": "OFFLINE now"}
    )
    outcome = inbox.process_mail(offline, tools())
    assert outcome.extraction == inbox.RETRY
    # The exception's class name only: its message could quote the mail.
    assert outcome.notes == ["APIConnectionError"]


def test_events_known_from_another_source_are_dropped() -> None:
    index = EventIndex()
    index.add([QUOKKA_KEY], EXPECTED_WEEKLY_STARTS["Pub Quiz"], "CUQAS Pub Quiz")
    outcome = inbox.process_mail(WEEKLY, tools(index=index))
    assert "Pub Quiz" not in titles(outcome)
    assert any("already known" in note for note in outcome.notes)


def test_an_unidentified_sender_gets_secondary_evidence_and_a_list_scope() -> None:
    stranger = WEEKLY.model_copy(
        update={
            "list_id": "soc-unknown.lists.cam.ac.uk",
            "list_name": None,
            "from_": "A Sender <someone@example.com>",
        }
    )
    llm = FakeLLM(
        lambda text, tier: {**WEEKLY_REPLY, "society_name": None, "society_name_quote": None}
    )
    outcome = inbox.process_mail(stranger, tools(llm))
    assert outcome.extraction == "done" and outcome.org_key is None
    assert all(not e.organisers for e in outcome.events)
    assert all(e.external_id.startswith("list:soc-unknown:") for e in outcome.events)
    assert {f.evidence for e in outcome.events for f in e.fields} == {"secondary"}


def test_a_society_name_in_the_sign_off_identifies_the_sender_only_if_quoted() -> None:
    stranger = WEEKLY.model_copy(
        update={
            "list_id": "soc-unknown.lists.cam.ac.uk",
            "list_name": None,
            "from_": "A Sender <someone@example.com>",
        }
    )
    outcome = inbox.process_mail(stranger, tools())
    assert outcome.org_key == QUOKKA_KEY  # quote verified in the mail
    unquoted = FakeLLM(
        lambda text, tier: {**WEEKLY_REPLY, "society_name_quote": "the Quokka people"}
    )
    assert inbox.process_mail(stranger, tools(unquoted)).org_key is None


class FileLoader:
    def __init__(self, files: dict[str, bytes]) -> None:
        self.files = files

    def inbound_file(self, message_id: str, storage_id: str) -> bytes | None:
        return self.files.get(storage_id)


def _png() -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (40, 20), "white").save(out, format="PNG")
    return out.getvalue()


def test_an_attached_termcard_is_read_with_vision() -> None:
    mail = WELCOME.model_copy(
        update={
            "message_id": "<termcard@lists.cam.ac.uk>",
            "from_": '"CUQAS" <jq999@cam.ac.uk>',
            "subject": "Michaelmas termcard",
            "text": "Our termcard is attached. See you there!",
            "attachments": [
                InboundAttachment(
                    storage_id="kg2storage1",
                    filename="CUQAS-termcard.png",
                    content_type="image/png",
                )
            ],
        }
    )

    def respond(text: str, tier: str):
        if tier == "bulk":
            return {"needs_image": True, "events": []}
        return {
            "term": "michaelmas",
            "term_year": 2026,
            "events": [
                {
                    "title": "Quokka Film Night",
                    "term_week": 5,
                    "weekday": "monday",
                    "start_time": "20:00",
                    "when_quote": "Wk 5 Mon 8pm",
                    "event_type": "social",
                }
            ],
        }

    llm = FakeLLM(respond)
    outcome = inbox.process_mail(mail, tools(llm, loader=FileLoader({"kg2storage1": _png()})))
    assert outcome.extraction == "done"
    (event,) = outcome.events
    assert [call["tier"] for call in llm.calls] == ["bulk", "strong"]
    assert llm.calls[1]["images"] == 1
    # Week 5 Monday of Michaelmas 2026 = Mon 9 Nov 2026, 20:00 GMT.
    assert starts(event) == int(datetime(2026, 11, 9, 20, 0, tzinfo=UTC).timestamp() * 1000)
    # Nothing on an image can be checked against text: inferred.
    title = next(f for f in event.fields if f.field == "title")
    assert title.status == "inferred"
    assert event.visibility == "cam_only"
    assert "#" in event.external_id  # scoped to the attachment


def test_a_pdf_linking_a_talks_cam_talk_is_not_read(monkeypatch: pytest.MonkeyPatch) -> None:
    from camsocs_pipeline.extract.images import RenderedPdf

    listing = "Seminar Tuesday 4pm https://talks.cam.ac.uk/talk/index/1"
    monkeypatch.setattr(
        inbox, "render_pdf", lambda _data: RenderedPdf(images=[_png()], text=listing, pages=1)
    )
    mail = WEEKLY.model_copy(
        update={
            "message_id": "<pdf-talks@lists.cam.ac.uk>",
            "attachments": [
                InboundAttachment(
                    storage_id="kg2pdf", filename="termcard.pdf", content_type="application/pdf"
                )
            ],
        }
    )
    llm = FakeLLM(replies)
    outcome = inbox.process_mail(mail, tools(llm, loader=FileLoader({"kg2pdf": b"%PDF"})))
    assert "a talks.cam attachment was not read" in outcome.notes
    assert [call["tier"] for call in llm.calls] == ["bulk"]


# --- the stage: post, then mark ------------------------------------------------------------------


def mock_convex(net: respx.MockRouter, pending: list[PendingMail]) -> dict[str, respx.Route]:
    def ok(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"inserted": 1, "updated": 0, "unchanged": 0})

    routes = {
        "pending": net.post(f"{SITE}/api/pipeline/inbound/pending").mock(
            return_value=httpx.Response(
                200, json=[m.model_dump(by_alias=True, exclude_none=True) for m in pending]
            )
        ),
        "mark": net.post(f"{SITE}/api/pipeline/inbound/mark").mock(side_effect=ok),
    }
    for name in ("sources", "claims", "orgInternal", "relationships", "eventOrganisers"):
        routes[name] = net.post(f"{SITE}/api/pipeline/{name}").mock(side_effect=ok)
    routes["broker"] = net.post(f"{SITE}/api/pipeline/brokerInferences").mock(side_effect=ok)
    # The organisation lookup reads Convex's crosswalk (resolve/lookup.py).
    routes["crosswalk"] = net.post(f"{SITE}/api/pipeline/crosswalk").mock(
        return_value=httpx.Response(200, json={"rows": [], "isDone": True})
    )
    return routes


def llm_completion(request: httpx.Request) -> httpx.Response:
    body = json.loads(request.content)
    user = body["messages"][-1]["content"]
    text = user if isinstance(user, str) else user[0]["text"]
    if "--- TEXT ---\n" in text:
        # The D1 redaction at load: these fictional texts name no one.
        reply: dict = {"text": text.split("--- TEXT ---\n", 1)[1], "redactions": []}
    else:
        reply = replies(text, "bulk")
    return httpx.Response(
        200,
        json={
            "id": "c1",
            "object": "chat.completion",
            "created": 0,
            "model": body["model"],
            "choices": [
                {
                    "index": 0,
                    "finish_reason": "stop",
                    "message": {"role": "assistant", "content": json.dumps(reply)},
                }
            ],
        },
    )


def stage_settings(make_settings):
    return make_settings(
        convex_http_url=SITE,
        pipeline_api_key="test-key",
        llm_base_url="http://llm.test/v1",
        llm_api_key="test-llm-key",
        llm_model_bulk="bulk-model-1",
        llm_model_strong="strong-model-1",
    )


def test_the_stage_posts_events_then_marks_every_mail(make_settings, net) -> None:
    settings = stage_settings(make_settings)
    StagingStore(settings.staging_dir).write(
        "_resolved", "20261001T000000Z-aaaaaa", known_orgs_records()
    )
    routes = mock_convex(net, [WEEKLY, NOT_LIST, WELCOME])
    llm_route = net.post("http://llm.test/v1/chat/completions").mock(side_effect=llm_completion)
    net.get(f"{SITE}/api/pipeline/health").mock(return_value=httpx.Response(200, json={"ok": True}))
    net.post(f"{SITE}/api/pipeline/runs/start").mock(return_value=httpx.Response(200, json={}))
    net.post(f"{SITE}/api/pipeline/runs/finish").mock(return_value=httpx.Response(200, json={}))
    net.post(f"{SITE}/api/pipeline/suppressions").mock(
        return_value=httpx.Response(200, json={"organisations": [], "truncated": False})
    )

    report = run_sync(settings=settings, stages=["inbox"])
    assert report.ok, report.summary()
    # The weekly mail only: the list's welcome is all footer once cleaned
    # (nothing left to read), and the stranger is never read. (The other
    # calls are the D1 redaction of the events' titles and texts at load.)
    extraction_calls = [
        call
        for call in llm_route.calls
        if "--- TEXT ---" not in json.dumps(json.loads(call.request.content)["messages"])
    ]
    assert len(extraction_calls) == 1

    claims = json.loads(routes["claims"].calls[0].request.content)["claims"]
    assert {c["sourceUrl"] for c in claims} >= {f"inbound:{WEEKLY.message_id}"}
    assert {c["value"] for c in claims if c["field"] == "visibility"} == {
        "cam_only",
        "members_only",
    }
    # Posted before marked.
    paths = [call.request.url.path for call in net.calls]
    assert paths.index("/api/pipeline/claims") < paths.index("/api/pipeline/inbound/mark")
    marks = json.loads(routes["mark"].calls[0].request.content)["items"]
    by_id = {m["messageId"]: m for m in marks}
    assert by_id[WEEKLY.message_id]["extraction"] == "done"
    assert len(by_id[WEEKLY.message_id]["extractedEventKeys"]) == 3
    assert by_id[WEEKLY.message_id]["orgKey"] == QUOKKA_KEY
    assert by_id[NOT_LIST.message_id]["extraction"] == "skipped"
    assert by_id[WELCOME.message_id]["extraction"] == "skipped"
    # Nothing in a mark is null.
    assert all(value is not None for mark in marks for value in mark.values())

    # A record of what was posted, and what the worklist needs to know.
    staged = StagingStore(settings.staging_dir).read_latest("mailing_list_email")
    assert sum(isinstance(r, EventObservation) for r in staged) == 3
    state = load_state(settings.state_path)
    assert QUOKKA_KEY in state.stage_data["inbox"]["org_last_mail"]
    assert "soc-cuqas" in state.stage_data["inbox"]["lists_seen"]


def test_the_stage_does_nothing_without_pending_mail(make_settings, net) -> None:
    settings = stage_settings(make_settings)
    mock_convex(net, [])
    loader = ConvexLoader(SITE, "test-key", max_retries=0)
    from camsocs_pipeline.pipeline.report import RunReport, StageReport
    from camsocs_pipeline.pipeline.state import SyncState

    stage = StageReport("inbox")
    ctx = inbox.StageContext(
        settings=settings,
        report=stage,
        run=RunReport(run_key="20261007T000000Z-aaaaaa", command="sync", dry_run=False),
        loader=loader,
        state=SyncState(),
        staging=StagingStore(settings.staging_dir),
        dry_run=False,
        limit=None,
    )
    inbox.run(ctx)
    assert stage.notes == ["no pending mail"]


def test_a_dry_run_reads_no_mail(make_settings) -> None:
    report = run_sync(settings=make_settings(), stages=["inbox"], dry_run=True)
    assert report.ok
    assert report.stages[0].notes == ["no pending mail"]


def test_attachment_bytes_round_trip_through_the_loader(net) -> None:
    net.post(f"{SITE}/api/pipeline/inbound/file").mock(
        side_effect=[
            httpx.Response(
                200,
                json={
                    "data": base64.b64encode(b"%PDF-1.4").decode(),
                    "contentType": "application/pdf",
                    "filename": "termcard.pdf",
                },
            ),
            httpx.Response(404, json={"error": "File not found for this message"}),
        ]
    )
    loader = ConvexLoader(SITE, "test-key", max_retries=0)
    assert loader.inbound_file("<m@x>", "kg2abc") == b"%PDF-1.4"
    assert loader.inbound_file("<m@x>", "kg2zzz") is None


# --- finish: retry marks and robot mail -----------------------------------------------------------


class MarkLoader:
    """Records marks; refuses `retry` ones when `refuse_retry`."""

    def __init__(self, *, refuse_retry: bool = False) -> None:
        self.refuse_retry = refuse_retry
        self.calls: list[list] = []

    def mark_inbound(self, items) -> None:
        if self.refuse_retry and any(m.extraction == inbox.RETRY for m in items):
            raise load.ConvexError("inbound/mark: 400 invalid extraction")
        self.calls.append(list(items))


def finish_ctx(make_settings, loader):
    from camsocs_pipeline.pipeline.report import RunReport, StageReport
    from camsocs_pipeline.pipeline.state import SyncState

    settings = make_settings()
    return inbox.StageContext(
        settings=settings,
        report=StageReport("inbox"),
        run=RunReport(run_key="20261007T000000Z-aaaaaa", command="sync", dry_run=False),
        loader=loader,
        state=SyncState(),
        staging=StagingStore(settings.staging_dir),
        dry_run=False,
        limit=None,
    )


def _offline() -> inbox.MailOutcome:
    return inbox.MailOutcome(NOT_LIST, inbox.RETRY, notes=["APIConnectionError"])


def _skipped() -> inbox.MailOutcome:
    return inbox.MailOutcome(NOT_LIST.model_copy(update={"message_id": "<s@x>"}), "skipped")


def test_retry_is_marked_apart_from_the_other_marks(make_settings) -> None:
    loader = MarkLoader()
    ctx = finish_ctx(make_settings, loader)
    outcomes = [_offline(), _skipped()]
    inbox.finish(ctx, outcomes)
    # Sent apart from the other marks, so a refusal never costs them.
    assert [[(m.message_id, m.extraction) for m in call] for call in loader.calls] == [
        [("<s@x>", "skipped")],
        [(NOT_LIST.message_id, "retry")],
    ]
    assert loader.calls[1][0].note == "APIConnectionError"
    assert outcomes[0].extraction == inbox.RETRY


def test_a_server_refusing_retry_leaves_the_mail_pending(make_settings) -> None:
    # A Convex deployment from before ENG-284 refuses the `retry` outcome.
    loader = MarkLoader(refuse_retry=True)
    ctx = finish_ctx(make_settings, loader)
    outcomes = [_offline(), _skipped()]
    inbox.finish(ctx, outcomes)
    assert [[m.message_id for m in call] for call in loader.calls] == [["<s@x>"]]
    assert outcomes[0].extraction is None
    assert any("retry marks refused" in n for n in ctx.report.notes)
    assert any("1 left pending" in n and "1 skipped" in n for n in ctx.report.notes)


def test_robot_mail_records_no_list_and_no_organisation(make_settings) -> None:
    loader = MarkLoader()
    ctx = finish_ctx(make_settings, loader)
    robots = [inbox.process_mail(m, tools()) for m in (WELCOME, REQUEST_WELCOME)]
    inbox.finish(ctx, robots)
    data = ctx.state.data("inbox")
    assert data["lists_seen"] == {} and data["org_last_mail"] == {}
    (marks,) = loader.calls
    assert all(m.extraction == "skipped" and m.org_key is None for m in marks)
    assert all(m.note.startswith("robot mail (") for m in marks)


def test_an_outage_leaves_every_mail_pending_without_an_attempt(make_settings) -> None:
    loader = MarkLoader()
    ctx = finish_ctx(make_settings, loader)
    failing = [
        inbox.MailOutcome(
            NOT_LIST.model_copy(update={"message_id": f"<o{n}@x>"}),
            inbox.RETRY,
            notes=["AuthenticationError"],
        )
        for n in range(4)
    ]
    outcomes = [*failing, _skipped()]
    inbox.finish(ctx, outcomes)
    # Only the skipped mail is marked: no `retry` counts an attempt.
    assert [[(m.message_id, m.extraction) for m in call] for call in loader.calls] == [
        [("<s@x>", "skipped")]
    ]
    assert all(o.extraction is None for o in failing)
    outage = "outage: 4 transient failures (AuthenticationError)"
    assert any(n.startswith(outage) for n in ctx.report.notes)


def test_a_few_transient_failures_are_no_outage() -> None:
    done = inbox.MailOutcome(NOT_LIST.model_copy(update={"message_id": "<d@x>"}), "done")
    assert not inbox._is_outage([_offline(), _offline(), done])
    assert not inbox._is_outage([_offline(), _offline()])
    assert inbox._is_outage([_offline(), _offline(), _offline(), _skipped()])
    assert not inbox._is_outage([_offline(), _offline(), _offline(), done, done])


def test_an_invalid_reply_note_never_quotes_the_reply() -> None:
    broken = WEEKLY.model_copy(
        update={"message_id": "<b2@x>", "subject": "News", "text": "BROKEN reply please"}
    )
    outcome = inbox.process_mail(broken, tools())
    assert outcome.extraction == "failed" and outcome.notes == ["LLM reply did not validate"]
