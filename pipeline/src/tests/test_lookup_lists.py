"""`OrgLookup.list_owner` (ENG-284): which organisation a list belongs to —
on record, matched by `camsocs worklist`, or the committed Mailchimp map — with
robot suffixes removed. Synthetic lists and ids only."""

from __future__ import annotations

import json

from camsocs_pipeline.pipeline.context import StageContext
from camsocs_pipeline.pipeline.load import ConvexLoader
from camsocs_pipeline.pipeline.report import RunReport, StageReport
from camsocs_pipeline.pipeline.state import SyncState
from camsocs_pipeline.resolve.lookup import (
    MAILCHIMP_LISTS_PATH,
    OrgLookup,
    load_mailchimp_lists,
    mailchimp_labels,
    society_list,
    strip_robot_suffix,
    sympa_matches_path,
)
from camsocs_pipeline.staging.store import StagingStore
from tests.fakes import ORRERY_KEY, QUOKKA_KEY, known_orgs_records, org_observation

AUDIENCE = "0a1b2c3d4e"
ACCOUNT = "f" * 25


def test_robot_suffixes_are_stripped_for_any_number_of_parts() -> None:
    assert strip_robot_suffix("soc-x-request") == "soc-x"
    assert strip_robot_suffix("SOC-German-Society-Owner") == "soc-german-society"
    assert strip_robot_suffix("soc-x-news-editor") == "soc-x-news"
    assert strip_robot_suffix("soc-x-bounces") == "soc-x"
    assert strip_robot_suffix("soc-x-news") == "soc-x-news"
    assert strip_robot_suffix("-request") == "-request"
    assert society_list("soc-cugs-news") == "soc-cugs"
    assert society_list("soc-cugs") == "soc-cugs"
    assert society_list("caius-engsoc") is None


def test_robot_lists_resolve_to_their_list_on_record() -> None:
    known = OrgLookup.from_records(
        [
            *known_orgs_records(),
            org_observation("org-gs", "German Society", sympa_list="soc-german-society"),
        ]
    )
    # Three parts: the old fallback took `soc-german`, which nobody has.
    assert known.by_list("soc-german-society-request") == "org-gs"
    assert known.by_list("soc-german-society-request.lists.cam.ac.uk") == "org-gs"
    assert known.by_list("soc-cuqas-owner@lists.cam.ac.uk") == QUOKKA_KEY
    owner = known.list_owner("soc-orrery-announce-request")
    assert owner is not None and owner.org_key == ORRERY_KEY
    assert owner.how == "list soc-orrery-announce"


def test_matched_lists_attribute_with_their_own_note() -> None:
    known = OrgLookup.from_records(
        [*known_orgs_records(), org_observation("org-wombat", "Wombat Society")]
    )
    known.add_matched_lists(
        [
            {"list": "soc-wombat-news", "society": "wombat", "org_key": "org-wombat"},
            # On record for Quokka: the record wins over a match.
            {"list": "soc-cuqas", "society": "cuqas", "org_key": "org-wombat"},
            # Not a known organisation: ignored.
            {"list": "soc-ghost", "society": "ghost", "org_key": "org-ghost"},
        ]
    )
    owner = known.list_owner("soc-wombat-news.lists.cam.ac.uk")
    assert owner is not None and owner.org_key == "org-wombat"
    assert owner.via == "matched" and owner.how == "list soc-wombat-news (matched)"
    # Its society component and robot addresses too.
    assert known.by_list("soc-wombat") == "org-wombat"
    assert known.by_list("soc-wombat-events-request") == "org-wombat"
    on_record = known.list_owner("soc-cuqas")
    assert on_record is not None and on_record.org_key == QUOKKA_KEY
    assert on_record.how == "list soc-cuqas"
    assert known.by_list("soc-ghost") is None


def test_a_match_never_contradicts_the_record() -> None:
    known = OrgLookup.from_records(
        [
            org_observation("org-a", "Alpha Society", sympa_list="soc-alpha-news"),
            org_observation("org-b", "Beta Society"),
            org_observation("org-c", "Chess One", sympa_list="soc-chess"),
            org_observation("org-d", "Chess Two", sympa_list="soc-chess"),
        ]
    )
    known.add_matched_lists(
        [
            # Another list of the `alpha` society is on record for org-a.
            {"list": "soc-alpha-events", "org_key": "org-b"},
            # Ambiguous on record: a match never breaks the tie.
            {"list": "soc-chess", "org_key": "org-c"},
            # Two matches for one list: nobody.
            {"list": "soc-twin", "org_key": "org-a"},
            {"list": "soc-twin", "org_key": "org-b"},
        ]
    )
    assert known.by_list("soc-alpha-events") is None
    assert known.by_list("soc-alpha-news") == "org-a"
    assert known.by_list("soc-chess") is None
    assert known.by_list("soc-twin") is None


def test_mailchimp_list_ids_map_through_the_committed_format() -> None:
    assert mailchimp_labels(f"{ACCOUNT}.{AUDIENCE}.list-id.mcsv.net") == (ACCOUNT, AUDIENCE)
    assert mailchimp_labels(f"<{AUDIENCE}.{ACCOUNT}.LIST-ID.mcsv.net>") == (AUDIENCE, ACCOUNT)
    assert mailchimp_labels("soc-x.lists.cam.ac.uk") is None
    assert mailchimp_labels("bad label.list-id.mcsv.net") is None

    known = OrgLookup.from_records(known_orgs_records())
    known.add_mailchimp_lists(
        [
            {"org_key": QUOKKA_KEY, "audience_id": AUDIENCE, "account": ACCOUNT},
            {"org_key": ORRERY_KEY, "list_id": "abc123.999.list-id.mcsv.net"},
            {"org_key": ORRERY_KEY, "audience_id": "not-hex"},  # malformed: ignored
            {"org_key": "org-ghost", "audience_id": "1111111111"},  # unknown key
        ]
    )
    # Either label order, as long as both ids are there.
    owner = known.list_owner(f"{ACCOUNT}.{AUDIENCE}.list-id.mcsv.net")
    assert owner is not None and owner.org_key == QUOKKA_KEY
    assert owner.via == "mailchimp" and owner.how.endswith("(Mailchimp map)")
    assert known.by_list(f"{AUDIENCE}.{ACCOUNT}.list-id.mcsv.net") == QUOKKA_KEY
    # The audience under another account is someone else's list.
    assert known.by_list(f"{'e' * 25}.{AUDIENCE}.list-id.mcsv.net") is None
    # A numeric middle label (not the audience id) matches nothing.
    assert known.by_list(f"{ACCOUNT}.123456.list-id.mcsv.net") is None
    assert known.by_list("abc123.999.list-id.mcsv.net") == ORRERY_KEY
    assert known.by_list("1111111111.list-id.mcsv.net") is None


def test_one_audience_claimed_by_two_organisations_matches_nobody() -> None:
    known = OrgLookup.from_records(known_orgs_records())
    known.add_mailchimp_lists(
        [
            {"org_key": QUOKKA_KEY, "audience_id": AUDIENCE},
            {"org_key": ORRERY_KEY, "audience_id": AUDIENCE},
        ]
    )
    assert known.by_list(f"{ACCOUNT}.{AUDIENCE}.list-id.mcsv.net") is None


def test_the_committed_mailchimp_map_is_well_formed() -> None:
    payload = json.loads(MAILCHIMP_LISTS_PATH.read_text(encoding="utf-8"))
    assert payload["_doc"]
    entries = load_mailchimp_lists()
    assert entries == payload["lists"]
    audiences = [entry["audience_id"] for entry in entries]
    assert len(audiences) == len(set(audiences))
    for entry in entries:
        assert entry["org_key"].startswith("org-")
        assert len(entry["audience_id"]) == 10 and len(entry["account"]) == 25
        assert entry["account"] in entry["source"] or "full URL not on record" in entry["source"]


def test_a_stage_lookup_reads_the_persisted_matches(make_settings) -> None:
    settings = make_settings()
    StagingStore(settings.staging_dir).write(
        "_resolved",
        "20261007T000000Z-aaaaaa",
        [*known_orgs_records(), org_observation("org-wombat", "Wombat Society")],
    )
    path = sympa_matches_path(settings.staging_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps({"version": 1, "matches": [{"list": "soc-wombat", "org_key": "org-wombat"}]}),
        encoding="utf-8",
    )
    ctx = StageContext(
        settings=settings,
        report=StageReport("inbox"),
        run=RunReport(run_key="20261008T000000Z-bbbbbb", command="sync", dry_run=True),
        loader=ConvexLoader("https://happy-otter-123.convex.site", "k", dry_run=True),
        state=SyncState(),
        staging=StagingStore(settings.staging_dir),
        dry_run=True,
        limit=None,
    )
    owner = OrgLookup.for_stage(ctx).list_owner("soc-wombat-request")
    assert owner is not None and owner.how == "list soc-wombat (matched)"

    path.write_text("{not json", encoding="utf-8")
    assert OrgLookup.for_stage(ctx).by_list("soc-wombat") is None
