"""A society's own documents (PDFs its pages link, `websites.documents`):
which are chosen, how they are read, and what they may give. Every PDF is
built here (`fakes.make_pdf`); the society, people and hosts are fictional."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx
import respx

from camsocs_pipeline.extract.org import DOCUMENT_CONTEXT, OrgCall, OrgExtraction
from camsocs_pipeline.models.observation import FetchInfo, IdentityHints, Observation
from camsocs_pipeline.sources.base import FetchResult, PoliteClient
from camsocs_pipeline.sources.websites.documents import (
    MAX_DOCUMENT_BYTES,
    MAX_DOCUMENT_PAGES,
    DocumentLink,
    choose_documents,
    document_dated,
    extract_text,
    reflow,
)
from camsocs_pipeline.sources.websites.enrich import Enricher, Target, carry_forward
from camsocs_pipeline.sources.websites.mapping import ExtractionMapper, quote_names_someone
from camsocs_pipeline.sources.websites.page import Link, Page
from camsocs_pipeline.sources.websites.site import Fetched, SiteRecords, TargetResult
from tests.fakes import FakeLLM, make_pdf, make_pdf_pages

UA = "camsocs-test/0.1 (+https://example.org/camsocs)"
SITE = "https://quokkasoc.example"
READ_AT = datetime(2026, 11, 2, 12, 0, tzinfo=UTC)

#: A constitution's text: undated, a membership clause, an officer named.
CONSTITUTION = [
    "Constitution of the Cambridge University Quokka Society",
    "1. Name",
    "The Society shall be called the Cambridge University Quokka Society.",
    "2. Membership",
    "2.1 Membership is open to all students of the University of Cambridge.",
    "2.2 Every member shall pay the subscription set by the Committee.",
    "3. Officers",
    "The Secretary for the year is Jane Example, who keeps the register of members.",
    "4. Training",
    "Trials for the first team are held in the first week of Michaelmas term.",
]
#: A freshers' guide written for an earlier academic year.
FRESHERS_2019 = [
    "Quokka Society Freshers Guide 2019",
    "Welcome to the Cambridge University Quokka Society!",
    "Membership costs 15 pounds a year, payable at the Freshers Fair.",
    "We meet every Tuesday at 19:30 in the Quokka Room for our weekly social.",
    "Trials for the first team are held on 12 October at the University Parks.",
    "Bring trainers and a water bottle; all other kit is provided by the club.",
]


def polite(tmp_path: Path) -> PoliteClient:
    return PoliteClient(
        user_agent=UA,
        cache_dir=tmp_path / "cache",
        min_interval=0.0,
        max_retries=0,
        sleep=lambda _s: None,
    )


def html(body: str) -> httpx.Response:
    return httpx.Response(200, text=body, headers={"content-type": "text/html; charset=utf-8"})


def pdf(data: bytes) -> httpx.Response:
    return httpx.Response(200, content=data, headers={"content-type": "application/pdf"})


def fetched(kind: str, url: str, links: list[Link] | None = None, text: str = "") -> Fetched:
    result = FetchResult(
        url=url, final_url=url, outcome="fetched", status=200, fetched_at=READ_AT.isoformat()
    )
    return Fetched(kind, result, Page(url=url, text=text, links=links or []))


# --- choosing ---------------------------------------------------------------------------------


def test_only_the_sites_own_pdfs_of_a_document_kind_are_chosen() -> None:
    home = fetched(
        "home",
        f"{SITE}/",
        [
            # Another host's rules (a national body's): never the society's.
            Link("https://national-quokkas.example/constitution.pdf", "Constitution", "main"),
            # A term card file: the term card readers' to read.
            Link(f"{SITE}/files/termcard-michaelmas.pdf", "Term card", "main"),
            # Minutes and a policy are no rules or guide.
            Link(f"{SITE}/files/agm-minutes.pdf", "AGM minutes", "main"),
            Link(f"{SITE}/files/handbook.pdf", "Handbook", "footer"),
            # Inside a login area: never.
            Link(f"{SITE}/members-only/fees.pdf", "Fees", "main"),
            Link(f"{SITE}/files/Freshers-Guide-2019.pdf", "Freshers' guide", "main"),
            Link(f"{SITE}/files/freshers-guide.pdf", "Freshers' guide", "main"),
        ],
    )
    # A constitution page whose PDF link says only "Download".
    constitution = fetched(
        "constitution",
        f"{SITE}/constitution",
        [Link(f"{SITE}/static/files/c.pdf", "Download", "main")],
    )
    chosen = choose_documents([home, constitution], f"{SITE}/", READ_AT)
    # Named for its kind beats inherited; a freshers' guide naming no past
    # year beats the 2019 one; at most two.
    assert [(d.kind, d.url, d.strength) for d in chosen] == [
        ("freshers", f"{SITE}/files/freshers-guide.pdf", 0),
        ("handbook", f"{SITE}/files/handbook.pdf", 0),
    ]
    # A site builder's file id is no year, and an anchor names the kind.
    wix = fetched(
        "membership",
        f"{SITE}/membership",
        [
            Link(
                f"{SITE}/_files/ugd/3650ea_8ff48e14500a4949b926b8107f0489fb.pdf",
                "Constitution",
                "main",
            ),
            # Says what it is, and is no rule or guide: not inherited.
            Link(
                f"{SITE}/_files/ugd/3650ea_5f4437e5d456487487231389a8d82022.pdf",
                "Code of Conduct",
                "main",
            ),
        ],
    )
    (only,) = choose_documents([wix], f"{SITE}/", READ_AT)
    assert (only.kind, only.strength) == ("constitution", 0)
    assert "2022" not in only.words
    alone = choose_documents([constitution], f"{SITE}/", READ_AT)
    assert [(d.kind, d.url, d.strength) for d in alone] == [
        ("constitution", f"{SITE}/static/files/c.pdf", 2)
    ]


def test_a_sub_page_sites_documents_are_only_those_under_its_path() -> None:
    home_url = "https://college.example/people/quokka-mcr"
    home = fetched(
        "home",
        home_url,
        [
            # The college's own file store: the college's document.
            Link(
                "https://college.example/sites/default/files/Constitution.pdf",
                "Constitution",
                "main",
            ),
            Link(f"{home_url}/constitution.pdf", "Our constitution", "main"),
        ],
    )
    chosen = choose_documents([home], home_url, READ_AT)
    assert [d.url for d in chosen] == [f"{home_url}/constitution.pdf"]


# --- reading ----------------------------------------------------------------------------------


def test_a_text_pdf_is_read_and_its_lines_reflowed() -> None:
    document = extract_text(make_pdf(CONSTITUTION))
    assert document.text is not None and document.skipped is None
    assert "2.1 Membership is open to all students of the University of Cambridge." in (
        document.text
    )
    assert reflow("Membership is open to all\nstudents of the Univer-\nsity.") == (
        "Membership is open to all students of the University."
    )
    # Headings and numbered clauses stay lines of their own.
    assert reflow("2. Membership\n2.1 Open to all.") == "2. Membership\n2.1 Open to all."


def test_a_scanned_oversize_or_long_pdf_is_not_read() -> None:
    scanned = make_pdf_pages([[], []])
    assert extract_text(scanned).skipped == "no text layer (scanned)"
    big = make_pdf(CONSTITUTION) + b"%" + b"x" * MAX_DOCUMENT_BYTES
    assert extract_text(big).skipped == "larger than the document size cap"
    long = make_pdf_pages([CONSTITUTION] * (MAX_DOCUMENT_PAGES + 1))
    assert extract_text(long).skipped == "more pages than the document cap"
    assert extract_text(b"%PDF-1.4 not really").skipped == "unreadable PDF"


def test_a_document_is_dated_by_its_text_name_or_upload_path() -> None:
    assert document_dated(f"{SITE}/c.pdf", "Amended at the AGM of 2019.", READ_AT)
    assert document_dated(f"{SITE}/Constitution_Easter_2022.pdf", "Rules.", READ_AT)
    assert document_dated(f"{SITE}/wp-content/uploads/2013/06/c.pdf", "Rules.", READ_AT)
    # A founding year dates the society, not the document.
    assert not document_dated(f"{SITE}/c.pdf", "The Society was founded in 1998.", READ_AT)
    assert not document_dated(f"{SITE}/wp-content/uploads/2026/05/c.pdf", "Rules.", READ_AT)
    assert not document_dated(f"{SITE}/c-2026.pdf", "Rules for 2026-27.", READ_AT)


# --- what a document may give -----------------------------------------------------------------

TARGET = Target(
    key="org-quokka-society",
    name="Quokka Society",
    level="university",
    org_type="sports_club",
    website=f"{SITE}/",
)
HOME_TEXT = "Cambridge University Quokka Society. We love quokkas."
#: Lines that give a short test document its text layer (`MIN_TEXT_CHARS`).
FILLER = [
    "The Society welcomes students from every college and every course to its meetings.",
    "Quokkas are small marsupials found on islands off the coast of Western Australia.",
    "Our members share an interest in quokkas, their habitat and their conservation.",
]


def map_reply(reply: dict[str, Any], documents: dict[str, list[str]]) -> tuple[SiteRecords, Any]:
    buckets = SiteRecords(TARGET, "society_website")
    pages = [fetched("home", f"{SITE}/", text=HOME_TEXT)]
    for kind, lines in documents.items():
        text = extract_text(make_pdf(lines)).text or ""
        pages.append(fetched(f"document:{kind}", f"{SITE}/files/{kind}.pdf", text=text))
    for page in pages:
        buckets.page(page)
    call = OrgCall(OrgExtraction.model_validate(reply), "bulk-model-1", "org_v2", False, 0.0)
    result = TargetResult(TARGET)
    mapper = ExtractionMapper(TARGET, pages, buckets, call, set(), [], result, sporty=True)
    mapper.map(call.extraction)
    return buckets, result


def fields_at(buckets: SiteRecords, url: str) -> dict[str, Any]:
    return {obs.field: obs for obs in buckets.by_url[url].fields}


def test_a_constitution_gives_its_membership_rules_only() -> None:
    reply = {
        "membership": {
            "eligibility": "Membership is open to all students of the University of Cambridge.",
            "evidence_quote": "2.1 Membership is open to all students of the University of "
            "Cambridge.",
        },
        # Not a field a constitution gives: not read from it.
        "trials": {
            "required": True,
            "evidence_quote": "Trials for the first team are held in the first week",
        },
        "description": {
            "value": "The Society shall be called the Cambridge University Quokka Society.",
            "evidence_quote": "The Society shall be called the Cambridge University Quokka "
            "Society.",
        },
        "committee": [
            {
                "name": "Jane Example",
                "role": "Secretary",
                "evidence_quote": "The Secretary for the year is Jane Example",
            }
        ],
    }
    buckets, result = map_reply(reply, {"constitution": CONSTITUTION})
    doc = f"{SITE}/files/constitution.pdf"
    at_doc = fields_at(buckets, doc)
    membership = at_doc["membership"]
    assert membership.value["eligibility"].startswith("Membership is open to all students")
    assert membership.quote_check == "exact"
    assert buckets.by_url[doc].source_url == doc
    # Restated on the document: only membership; the rest is not its to give.
    assert set(at_doc) == {"membership"}
    assert "trials" not in fields_at(buckets, f"{SITE}/") or (
        fields_at(buckets, f"{SITE}/")["trials"].value is None
    )
    assert fields_at(buckets, f"{SITE}/")["description"].value is None
    # The officer a constitution names is never a broker person read off it.
    assert not any(record.broker.get("people") for record in buckets.records)
    assert result.stats.people == 0


def test_a_quote_naming_an_officer_gives_nothing() -> None:
    reply = {
        "membership": {
            "eligibility": "The register of members is kept by the Secretary.",
            "evidence_quote": "The Secretary for the year is Jane Example, who keeps the "
            "register of members.",
        },
        "committee": [
            {
                "name": "Jane Example",
                "role": "Secretary",
                "evidence_quote": "The Secretary for the year is Jane Example",
            }
        ],
    }
    buckets, _result = map_reply(reply, {"constitution": CONSTITUTION})
    membership = fields_at(buckets, f"{SITE}/files/constitution.pdf")["membership"]
    assert membership.value is None
    assert membership.missing_reason == "not_found"


def test_a_dated_document_gives_no_dated_fields_or_prices() -> None:
    reply = {
        "membership": {
            "tiers": [{"label": "Membership", "price_pence": 1500, "period": "year"}],
            "evidence_quote": "Membership costs 15 pounds a year",
        },
        "trials": {
            "required": True,
            "dates": ["12 October"],
            "evidence_quote": "Trials for the first team are held on 12 October",
        },
        "sessions": [
            {
                "title": "Weekly social",
                "day": "tuesday",
                "start_time": "19:30",
                "evidence_quote": "We meet every Tuesday at 19:30 in the Quokka Room",
            }
        ],
        "sport": {
            "kit_cost_note": {
                "value": "Bring trainers and a water bottle; all other kit is provided by the "
                "club.",
                "evidence_quote": "Bring trainers and a water bottle; all other kit is "
                "provided by the club.",
            }
        },
    }
    buckets, result = map_reply(reply, {"freshers": FRESHERS_2019})
    at_doc = fields_at(buckets, f"{SITE}/files/freshers.pdf")
    for name in ("membership", "trials", "sport.kitCostNote"):
        assert at_doc[name].value is None, name
        assert at_doc[name].missing_reason == "not_found"
    assert result.stats.sessions == 0
    assert not [r for r in buckets.records if r.entity_type == "session"]

    # The same guide without its year gives them, each from the PDF's URL.
    undated = [line.replace(" 2019", "") for line in FRESHERS_2019]
    buckets, result = map_reply(reply, {"freshers": undated})
    at_doc = fields_at(buckets, f"{SITE}/files/freshers.pdf")
    assert at_doc["membership"].value["tiers"][0]["pricePence"] == 1500
    assert at_doc["trials"].value["dates"] == ["12 October"]
    assert at_doc["sport.kitCostNote"].quote_check == "exact"
    (session,) = [r for r in buckets.records if r.entity_type == "session"]
    assert session.source_url == f"{SITE}/files/freshers.pdf"


def test_a_dated_documents_earlier_reading_is_not_carried_forward() -> None:
    from camsocs_pipeline.claims import llm_field, missing_field

    url = f"{SITE}/files/freshers.pdf"
    text = extract_text(make_pdf(FRESHERS_2019)).text or ""

    def record(*fields: Any) -> Observation:
        return Observation(
            source_type="society_website",
            source_key=url,
            source_url=url,
            retrieved_at=READ_AT,
            fetch=FetchInfo(http_status=200),
            entity_type="organisation",
            identity=IdentityHints(name="Quokka Society"),
            entity_key="org-quokka-society",
            fields=list(fields),
        )

    quote = "We meet every Tuesday at 19:30 in the Quokka Room for our weekly social."
    before = llm_field(
        "timeCommitment", "Weekly, on Tuesdays.", quote=quote, source_text=text,
        source_type="society_website", model="m", prompt_version="org_v2", evidence="primary",
    )  # fmt: skip
    absent = missing_field(
        "timeCommitment", "not_found", extractor="m", evidence="primary", method="llm"
    )
    absent.prompt_version = "org_v2"
    now = [record(absent)]
    assert carry_forward(now, [record(before)], {url: text}, kinds={url: "freshers"}) == 0
    # Without the year the very same reading is carried.
    undated = text.replace(" 2019", "")
    assert carry_forward(now, [record(before)], {url: undated}, kinds={url: "freshers"}) == 1


# --- end to end -------------------------------------------------------------------------------


def test_a_sites_constitution_pdf_reaches_the_model_and_gives_membership(
    tmp_path: Path, net: respx.MockRouter
) -> None:
    home = (
        "<html><head><title>Quokka Society</title></head><body><main>"
        "<h1>Cambridge University Quokka Society</h1><p>The Quokka Society brings together "
        "students at the University of Cambridge who love quokkas.</p>"
        '<a href="/constitution">Constitution</a>'
        '<a href="https://national-quokkas.example/rules.pdf">National rules</a>'
        '<a href="/files/scan-handbook.pdf">Handbook</a>'
        "</main></body></html>"
    )
    constitution_page = (
        "<html><head><title>Constitution</title></head><body><main>"
        "<h1>Our constitution</h1><p>Read it <a href='/files/constitution.pdf'>here</a>.</p>"
        "</main></body></html>"
    )
    net.get(f"{SITE}/robots.txt").mock(return_value=html(""))
    net.get(f"{SITE}/").mock(return_value=html(home))
    net.get(f"{SITE}/constitution").mock(return_value=html(constitution_page))
    constitution = net.get(f"{SITE}/files/constitution.pdf").mock(
        return_value=pdf(make_pdf(CONSTITUTION))
    )
    scanned = net.get(f"{SITE}/files/scan-handbook.pdf").mock(
        return_value=pdf(make_pdf_pages([[]]))
    )
    national = net.get("https://national-quokkas.example/rules.pdf").mock(
        return_value=pdf(make_pdf(CONSTITUTION))
    )
    net.get(url__startswith=SITE).mock(return_value=httpx.Response(404, text="gone"))

    eligibility = "2.1 Membership is open to all students of the University of Cambridge."

    def respond(text: str, _tier: str) -> dict[str, Any]:
        assert "document:constitution" in text and DOCUMENT_CONTEXT in text
        return {
            "is_about_organisation": True,
            "membership": {"eligibility": eligibility[4:], "evidence_quote": eligibility},
        }

    llm = FakeLLM(respond)
    target = Target(
        key="org-quokka-society", name="Quokka Society", level="university",
        org_type="society", website=f"{SITE}/",
    )  # fmt: skip
    result = Enricher(polite(tmp_path), llm, cache_dir=tmp_path / "cache").enrich(target)

    assert constitution.called and scanned.called and not national.called
    assert len(llm.calls) == 1
    doc = f"{SITE}/files/constitution.pdf"
    (record,) = [r for r in result.website if r.source_url == doc]
    (membership,) = [f for f in record.fields if f.field == "membership"]
    assert membership.value["eligibility"] == eligibility[4:]
    assert membership.quote_check == "exact"
    assert record.content_sha256 and record.fetch and record.fetch.http_status == 200
    assert result.documents == {doc: "constitution"}
    assert result.stats.documents == 1
    assert any("scan-handbook.pdf not read (no text layer (scanned))" in n for n in result.notes)

    # Without a model no document is fetched: nothing would read it.
    again = Enricher(polite(tmp_path / "other"), None).enrich(target)
    assert again.documents == {}
    assert constitution.call_count == 1


def test_a_forbidden_or_html_document_is_not_read(tmp_path: Path, net: respx.MockRouter) -> None:
    from camsocs_pipeline.sources.policy import SOCIETY_WEBSITE
    from camsocs_pipeline.sources.websites.documents import read_document

    net.get(f"{SITE}/robots.txt").mock(return_value=html(""))
    net.get(f"{SITE}/forbidden.pdf").mock(return_value=httpx.Response(403, text="no"))
    net.get(f"{SITE}/login.pdf").mock(return_value=html("<html>Sign in</html>"))
    client = polite(tmp_path)
    purpose = SOCIETY_WEBSITE.bound_to(f"{SITE}/")
    for name in ("forbidden", "login"):
        link = DocumentLink("constitution", f"{SITE}/{name}.pdf", f"{SITE}/", "Constitution", 0)
        document, reason = read_document(client, link, purpose, f"{SITE}/")
        assert document is None and reason, name


# --- review fixes (2026-12-05) ----------------------------------------------------------------


def test_a_redirect_off_the_site_is_not_the_societys_document(
    tmp_path: Path, net: respx.MockRouter
) -> None:
    from camsocs_pipeline.sources.policy import SOCIETY_WEBSITE
    from camsocs_pipeline.sources.websites.documents import read_document

    college = "https://www.college.example/files/college-rules.pdf"
    store = "https://static1.squarespace.com/static/5b81/t/68e6/1759930566143/Constitution.pdf"
    for host in (SITE, "https://www.college.example", "https://static1.squarespace.com"):
        net.get(f"{host}/robots.txt").mock(return_value=html(""))
    net.get(f"{SITE}/files/constitution.pdf").mock(
        return_value=httpx.Response(302, headers={"location": college})
    )
    net.get(college).mock(return_value=pdf(make_pdf(CONSTITUTION)))
    # A Squarespace site's own file path, served from its file store.
    net.get(f"{SITE}/s/Constitution.pdf").mock(
        return_value=httpx.Response(302, headers={"location": store})
    )
    net.get(store).mock(return_value=pdf(make_pdf(CONSTITUTION)))
    client = polite(tmp_path)
    purpose = SOCIETY_WEBSITE.bound_to(f"{SITE}/")

    def read(path: str) -> tuple[Any, str | None]:
        link = DocumentLink("constitution", f"{SITE}{path}", f"{SITE}/", "Constitution", 0)
        return read_document(client, link, purpose, f"{SITE}/")

    assert read("/files/constitution.pdf") == (None, "redirected outside the site")
    document, reason = read("/s/Constitution.pdf")
    assert reason is None and document is not None and document.url == store


def test_an_oversize_document_is_never_downloaded_whole(
    tmp_path: Path, net: respx.MockRouter
) -> None:
    from camsocs_pipeline.sources.policy import SOCIETY_WEBSITE
    from camsocs_pipeline.sources.websites.documents import read_document

    net.get(f"{SITE}/robots.txt").mock(return_value=html(""))
    big = make_pdf(CONSTITUTION) + b"%" + b"x" * MAX_DOCUMENT_BYTES
    net.get(f"{SITE}/big.pdf").mock(return_value=pdf(big))

    def chunks() -> Any:
        yield make_pdf(CONSTITUTION)
        for _ in range(MAX_DOCUMENT_BYTES // 65_536 + 2):
            yield b"%" + b"x" * 65_535

    # No Content-Length: read only until it passes the cap.
    net.get(f"{SITE}/streamed.pdf").mock(
        side_effect=lambda _request: httpx.Response(
            200,
            headers={"content-type": "application/pdf"},
            content=chunks(),
        )
    )
    client = polite(tmp_path)
    purpose = SOCIETY_WEBSITE.bound_to(f"{SITE}/")
    for name in ("big", "streamed"):
        link = DocumentLink("handbook", f"{SITE}/{name}.pdf", f"{SITE}/", "Handbook", 0)
        document, reason = read_document(client, link, purpose, f"{SITE}/")
        assert document is None and reason == "http_error (larger than the size cap)", name
        body, meta = client.cache_paths(f"{SITE}/{name}.pdf")
        assert not body.exists() and not meta.exists(), name
        assert meta.with_suffix(".last-failure.json").exists(), name


def test_reflow_is_linear_and_a_document_of_too_much_text_is_not_read() -> None:
    import time

    from camsocs_pipeline.sources.websites.documents import MAX_DOCUMENT_CHARS

    # Text placed word by word: one paragraph of 60,000 lines.
    words = "\n".join(["word"] * 60_000)
    started = time.monotonic()
    out = reflow("Start\n" + words)
    assert time.monotonic() - started < 2.0
    assert out == "Start word" + " word" * 59_999
    # A hyphenated run joins too.
    assert reflow("a mem-\nber-\nship") == "a membership"
    pages = MAX_DOCUMENT_PAGES - 1
    per_page = MAX_DOCUMENT_CHARS // pages // 90 + 2
    long = make_pdf_pages([["x" * 90 for _ in range(per_page)]] * pages)
    assert extract_text(long).skipped == "more text than the document cap"


def test_a_statute_or_a_digit_date_in_the_name_and_the_link_date_a_document() -> None:
    from camsocs_pipeline.sources.websites.site import names_past_year

    # A statute's year says nothing about when a constitution was written.
    clause = "within the meaning of Schedule 3 to the Charities Act 2011, the Society"
    assert not names_past_year(clause, READ_AT)
    assert not document_dated(f"{SITE}/c.pdf", f"Rules. {clause}.", READ_AT)
    assert names_past_year("Amended by the Committee in 2019.", READ_AT)
    # A date written in digits in a file name is a date, no builder's id.
    url = f"{SITE}/wp-content/uploads/2025/10/2025-10-09-2025-MCR-Freshers-Welcome.pdf"
    assert document_dated(url, "Welcome.", READ_AT)
    # The link's own words ("Freshers week OCT 2025 event card").
    assert document_dated(f"{SITE}/s/f.pdf", "Welcome.", READ_AT, words="Freshers OCT 2025")
    # A novices' guide uploaded before July of this academic year's start
    # year is last year's; a constitution only a year before.
    read = datetime(2026, 12, 5, tzinfo=UTC)
    for month in ("2025/10", "2026/02", "2026/06"):
        guide = f"{SITE}/wp-content/uploads/{month}/novice-guide.pdf"
        assert document_dated(guide, "Sessions every Tuesday.", read, kind="novices"), month
        assert not document_dated(guide, "Rules.", read, kind="constitution"), month
    late = f"{SITE}/wp-content/uploads/2026/09/novice-guide.pdf"
    assert not document_dated(late, "Sessions every Tuesday.", read, kind="novices")


def test_no_rules_guide_or_term_card_is_chosen_as_a_document() -> None:
    """Picks a replay over the cached sites found wrong (review 2026-12-05)."""
    cases = [
        # (page kind, link, its context)
        (
            "home",
            Link("https://www.cambridgedancers.org/info/RiskOnline.pdf", "Online", "footer"),
            "Constitution Health & Safety Online",
        ),
        (
            "home",
            Link("https://curpc.soc.srcf.net/files/curpc2_codeofconduct.pdf", "PDF", "main"),
            "Constitution: DOCX or HTML",
        ),
        (
            "novices",
            Link(
                "https://culnc.org/wp-content/uploads/2023/09/2.-CULNC-Code-of-Conduct-2023-24"
                ".docx-1-4.pdf",
                ".",
                "main",
            ),
            "",
        ),
        (
            "novices",
            Link(
                "https://chaosscience.org.uk/wp-content/uploads/Experiment_files_logos/"
                "Sunset-Model.pdf",
                "",
                "main",
            ),
            "",
        ),
        (
            "membership",
            Link(
                "https://www.cuvc.org/_files/ugd/7a5a9d_fbf08651874d443ea90983534ea1b4f6.pdf",
                "here",
                "main",
            ),
            "Please read our Selection Policy here.",
        ),
        (
            "termcard",
            Link("https://www.peterhousemcr.co.uk/s/Freshers-Events-Card.pdf", "Card", "main"),
            "",
        ),
        (
            "home",
            Link(
                f"{SITE}/files/acme-graduate-brochure.pdf", "Acme Capital graduate brochure", "main"
            ),
            "Our sponsors keep membership fees low: read the Acme Capital graduate brochure.",
        ),
        (
            "kit",
            Link(f"{SITE}/files/Branded-Kit-Catalogue.pdf", "Merchandise Shop", "main"),
            "",
        ),
        ("equipment", Link(f"{SITE}/files/actors.pdf", "Actor's Handbook", "main"), ""),
        ("home", Link(f"{SITE}/files/tea_2026.pdf", "Freshers' Tea 2026 Slides", "main"), ""),
    ]
    for kind, link, context in cases:
        home = f"{urlsplit(link.url).scheme}://{urlsplit(link.url).netloc}/"
        link = Link(link.url, link.text, link.region, context=context)
        page = fetched(kind, f"{home}page", [link])
        assert choose_documents([page], home, READ_AT) == [], link.url
    # A bare anchor still takes its sentence's kind, or its page's.
    page = fetched(
        "constitution",
        f"{SITE}/rules",
        [
            Link(f"{SITE}/files/a.pdf", "here", "main", context="Read our constitution here."),
            Link(f"{SITE}/files/b.pdf", "Download", "main"),
        ],
    )
    chosen = choose_documents([page], f"{SITE}/", READ_AT, limit=5)
    assert [(d.url, d.kind, d.strength) for d in chosen] == [
        (f"{SITE}/files/a.pdf", "constitution", 1)
    ]


def test_a_dated_document_gives_no_free_membership_but_its_standing_rules() -> None:
    novices = [
        "Quokka Club Novice Guide 2025-2026",
        "There is no membership fee.",
        "Membership is open to all students of the University.",
        *FILLER,
    ]
    for tiers in ([], [{"label": "Membership", "period": "free"}],
                  [{"label": "Membership", "price_pence": 0, "period": "free"}]):  # fmt: skip
        reply = {
            "membership": {"tiers": tiers, "evidence_quote": "There is no membership fee."},
        }
        buckets, _ = map_reply(reply, {"novices": novices})
        membership = fields_at(buckets, f"{SITE}/files/novices.pdf")["membership"]
        assert membership.value is None and membership.missing_reason == "not_found", tiers
    reply = {
        "membership": {
            "tiers": [{"label": "Membership", "price_pence": 1500, "period": "year"}],
            "fee_note": "No fee for novices.",
            "eligibility": "Membership is open to all students of the University.",
            "evidence_quote": "Membership is open to all students of the University.",
        }
    }
    buckets, _ = map_reply(reply, {"novices": novices})
    membership = fields_at(buckets, f"{SITE}/files/novices.pdf")["membership"]
    assert membership.value == {
        "tiers": [],
        "eligibility": "Membership is open to all students of the University.",
    }
    assert membership.status != "inferred"


def test_a_documents_quote_naming_an_officer_is_never_stored() -> None:
    # The model lists no committee: the name is found by rule.
    reply = {
        "membership": {
            "eligibility": "Members are registered by the Secretary.",
            "evidence_quote": "The Secretary for the year is Jane Example, who keeps the "
            "register of members.",
        },
    }
    buckets, _ = map_reply(reply, {"constitution": CONSTITUTION})
    assert fields_at(buckets, f"{SITE}/files/constitution.pdf")["membership"].value is None
    novices = [
        "Novice guide",
        "No experience is needed: most of our members had never rowed before.",
        "For more information, contact our captain Florrie Example fe123@cam.ac.uk to join "
        "the novice squad.",
        *FILLER,
    ]
    for quote in (
        "For more information, contact our captain Florrie Example fe123@cam.ac.uk to join "
        "the novice squad.",
        "No experience is needed: most of our members had never rowed before.",
    ):
        reply = {"beginner_friendly": {"value": True, "evidence_quote": quote}}
        buckets, _ = map_reply(reply, {"novices": novices})
        found = fields_at(buckets, f"{SITE}/files/novices.pdf")["beginnerFriendly"]
        stored = [obs.evidence_quote for r in buckets.records for obs in r.fields]
        assert not any("Florrie" in (q or "") for q in stored)
        assert (found.value is True) is quote.startswith("No experience"), quote


def test_a_constitutions_capitalised_terms_name_no_one() -> None:
    # Review 2026-12-05: real constitutions' membership clauses, refused
    # because "Senior", "Council" or "Statute" stood near "Tutors" or "by".
    for quote, own in (
        (
            "Associate membership may be granted at the discretion of the MCR Committee and "
            "approved by the Postgraduate and Senior Tutors of the College.",
            ("St", "Catharine", "MCR"),
        ),
        (
            "The Robinson College Students' Association (RCSA) shall be the association of "
            "resident junior members recognised by College Council under Statute XLI.",
            ("Robinson", "College", "Students", "Association", "rcsa"),
        ),
        (
            "PBC accepts the policy and procedure relating to Child Protection, as set out by "
            "British Rowing, and requires all members to accept them as a condition of "
            "membership.",
            (),
        ),
        (
            "Honorary Membership may be granted by a General Meeting to former Junior Treasurers.",
            (),
        ),
        ("Ordinary Members shall be all students of Trinity Hall.", ()),
        ("Membership is open to all members of St John's College.", ()),
    ):
        assert not quote_names_someone(quote, own_words=own), quote
        assert not quote_names_someone(quote), quote


def test_a_handbooks_credit_or_payee_names_someone() -> None:
    # Review 2026-12-05: a handbook's credit line with no role word of its
    # own, and names after "payable to", "with" or "thanks to".
    for quote in (
        "Saakshi Bhat, Sponsorship Exec",
        "Join as many societies as you can! Saakshi Bhat, Sponsorship Exec",
        "Kriti Khanna, Treasurer",
        "Ali Khan, Head of Outreach",
        "Membership is £10 a year, payable to Anna Kowalski.",
        "Lessons with Maria Gonzalez on Saturdays, beginners welcome.",
        "Thanks to Hannah Lee for organising.",
        "Membership is approved by Jane Example each year.",
        "Anna is our President.",
        "The Secretary for the year is Jane Example, who keeps the register of members.",
    ):
        assert quote_names_someone(quote), quote


def test_a_constitutions_associate_membership_clause_is_kept() -> None:
    clause = (
        "Associate membership may be granted at the discretion of the Committee and approved "
        "by the Postgraduate and Senior Tutors of the College."
    )
    reply = {
        "membership": {
            "eligibility": "Associate membership needs the Senior Tutor's approval.",
            "evidence_quote": clause,
        },
    }
    buckets, _ = map_reply(reply, {"constitution": [*CONSTITUTION, clause]})
    membership = fields_at(buckets, f"{SITE}/files/constitution.pdf")["membership"]
    assert membership.value["eligibility"].startswith("Associate membership")
    # A handbook's credit line is still never stored.
    credit = "Join as many societies as you can! Saakshi Bhat, Sponsorship Exec"
    reply = {"beginner_friendly": {"value": True, "evidence_quote": credit}}
    buckets, _ = map_reply(reply, {"novices": ["Novice guide", credit, *FILLER]})
    stored = [obs.evidence_quote for r in buckets.records for obs in r.fields]
    assert not any("Saakshi" in (q or "") for q in stored)


def test_a_loosely_quoted_value_obeys_the_documents_rules() -> None:
    # The quotes are the model's paraphrase of the 2019 guide: found nowhere.
    reply = {
        "trials": {
            "required": True,
            "dates": ["12 October"],
            "evidence_quote": "Trials for the first team are on 12 October at University Parks",
        },
        "membership": {
            "tiers": [{"label": "Membership", "price_pence": 1500, "period": "year"}],
            "evidence_quote": "Membership costs £15 a year",
        },
        "tags": ["quokkas"],
    }
    buckets, _ = map_reply(reply, {"freshers": FRESHERS_2019})
    for url in (f"{SITE}/", f"{SITE}/files/freshers.pdf"):
        at = fields_at(buckets, url)
        assert all(
            at[name].value is None for name in ("trials", "membership", "tags") if name in at
        )
    # Beside a constitution, a loose quote gives only what a constitution may.
    reply = {
        "how_to_join": {
            "value": "Sign up at the Freshers Fair.",
            "evidence_quote": "Sign up at the Freshers' Fair",
        },
    }
    buckets, _ = map_reply(reply, {"constitution": CONSTITUTION})
    assert fields_at(buckets, f"{SITE}/")["howToJoin"].value is None
    # Without documents, the same loose quote is still read (inferred).
    buckets, _ = map_reply(reply, {})
    assert fields_at(buckets, f"{SITE}/")["howToJoin"].status == "inferred"


def test_a_documents_list_items_are_its_own() -> None:
    buckets = SiteRecords(TARGET, "society_website")
    home_text = "Our men's team and our open team race every weekend."
    pages = [fetched("home", f"{SITE}/", text=home_text)]
    handbook = ["Club handbook", "We have a women's team that trains on the river.", *FILLER]
    text = extract_text(make_pdf(handbook)).text or ""
    pages.append(fetched("document:handbook", f"{SITE}/files/handbook.pdf", text=text))
    for page in pages:
        buckets.page(page)
    reply = {
        "sport": {
            "gender_categories": [
                {"value": "men", "evidence_quote": "Our men's team"},
                {"value": "open", "evidence_quote": "our open team race every weekend"},
                {"value": "women", "evidence_quote": "We have a women's team"},
            ]
        }
    }
    call = OrgCall(OrgExtraction.model_validate(reply), "bulk-model-1", "org_v2", False, 0.0)
    mapper = ExtractionMapper(
        TARGET, pages, buckets, call, set(), [], TargetResult(TARGET), sporty=True
    )
    mapper.map(call.extraction)
    assert fields_at(buckets, f"{SITE}/")["sport.genderCategories"].value == ["men", "open"]
    at_doc = fields_at(buckets, f"{SITE}/files/handbook.pdf")["sport.genderCategories"]
    assert at_doc.value == ["women"] and at_doc.quote_check in ("exact", "normalised")


def test_a_document_no_longer_read_has_its_readings_retracted() -> None:
    from camsocs_pipeline.claims import llm_field
    from camsocs_pipeline.sources.websites.enrich import restate_readings

    old = f"{SITE}/wp-content/uploads/2025/09/novice-guide-2025.pdf"
    text = "Sessions every Tuesday."

    def record(url: str, at: datetime, fields: list[Any], document: str | None) -> Observation:
        return Observation(
            source_type="society_website", source_key=url, source_url=url, retrieved_at=at,
            fetch=FetchInfo(http_status=200), entity_type="organisation",
            identity=IdentityHints(name="Quokka Society"), entity_key="org-quokka-society",
            fields=fields, internal={"document": document} if document else {},
        )  # fmt: skip

    reading = llm_field(
        "timeCommitment", "Weekly.", quote=text, source_text=text,
        source_type="society_website", model="m", prompt_version="org_v2", evidence="primary",
    )  # fmt: skip
    earlier = [record(old, datetime(2025, 10, 1, tzinfo=UTC), [reading], "novices")]
    home_reading = llm_field(
        "description", "We love quokkas.", quote="We love quokkas.", source_text=HOME_TEXT,
        source_type="society_website", model="m", prompt_version="org_v2", evidence="primary",
    )  # fmt: skip
    now = [record(f"{SITE}/", READ_AT, [home_reading], None)]
    assert restate_readings(now, earlier, documents={}) == 1
    (retracted,) = [r for r in now if r.source_url == old]
    (claim,) = retracted.fields
    assert (claim.field, claim.value, claim.missing_reason) == ("timeCommitment", None, "not_found")
    assert retracted.retrieved_at == READ_AT
    # Retracted once: a later run finds nothing left to retract.
    assert restate_readings([record(f"{SITE}/", READ_AT, [home_reading], None)],
                            [*earlier, retracted], documents={}) == 0  # fmt: skip
    # A site not read by the model this run retracts nothing.
    quiet = [record(f"{SITE}/", READ_AT, [], None)]
    assert restate_readings(quiet, earlier, documents={}) == 0


def test_a_document_never_takes_more_than_its_share_of_the_prompt() -> None:
    from camsocs_pipeline.extract.org import DOCUMENT_SHARE, PromptPage, budget_pages

    clauses = "\n".join(f"{n}. Membership clause number {n} of the rules." for n in range(400))
    pages = [
        PromptPage("home", f"{SITE}/", "Cambridge University Quokka Society. " * 14),
        PromptPage("document:constitution", f"{SITE}/c.pdf", clauses),
        PromptPage("about", f"{SITE}/about", "About the quokkas. " * 2_000),
    ]
    _home, document, about = budget_pages(pages)
    assert len(document.text) <= DOCUMENT_SHARE
    # What the document may not take goes to the site's own long pages (it
    # was 5,500 characters of the about page when the document took half).
    assert len(about.text) > 8_000


def test_a_page_that_is_a_pdf_is_read_as_a_document(tmp_path: Path, net: respx.MockRouter) -> None:
    home = (
        "<html><head><title>Quokka Society</title></head><body><main>"
        "<h1>Cambridge University Quokka Society</h1><p>The Quokka Society brings together "
        "students at the University of Cambridge who love quokkas.</p>"
        '<a href="/constitution">Constitution</a>'
        "</main></body></html>"
    )
    net.get(f"{SITE}/robots.txt").mock(return_value=html(""))
    net.get(f"{SITE}/").mock(return_value=html(home))
    net.get(f"{SITE}/constitution").mock(return_value=pdf(make_pdf(CONSTITUTION)))
    net.get(url__startswith=SITE).mock(return_value=httpx.Response(404, text="gone"))
    eligibility = "2.1 Membership is open to all students of the University of Cambridge."

    def respond(text: str, _tier: str) -> dict[str, Any]:
        assert "document:constitution" in text
        return {
            "is_about_organisation": True,
            "membership": {"eligibility": eligibility[4:], "evidence_quote": eligibility},
        }

    target = Target(
        key="org-quokka-society", name="Quokka Society", level="university",
        org_type="society", website=f"{SITE}/",
    )  # fmt: skip
    result = Enricher(polite(tmp_path), FakeLLM(respond), cache_dir=tmp_path / "c").enrich(target)
    doc = f"{SITE}/constitution"
    assert result.documents == {doc: "constitution"}
    (record,) = [r for r in result.website if r.source_url == doc]
    assert record.internal["document"] == "constitution"
    (membership,) = [f for f in record.fields if f.field == "membership"]
    assert membership.value["eligibility"] == eligibility[4:]
