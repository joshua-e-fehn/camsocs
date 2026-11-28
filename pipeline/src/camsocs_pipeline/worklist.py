"""The mailing-list sign-up worklist (`camsocs worklist`, PLAN.md J4).

Societies without any event feed are only reachable through their mailing
lists, and joining a list is something only Joshua can do (with his own
@cam.ac.uk address; most Sympa lists need the owners' approval). This ranks
the organisations worth joining and writes, under `var/reports/`:

- ``mailing-list-worklist.csv``: rank, organisation, key, status, how to sign
  up (a sign-up URL, or the Sympa command "send 'subscribe <list>' to
  sympa@lists.cam.ac.uk") and why it is ranked there;
- ``sympa-soc-lists.csv``: every public ``soc-`` list name and description
  from the Sympa search page, with the organisation it was matched to and on
  what basis (``short_name``, ``short_label``, ``description``, joined by
  ``+``).

and, under ``var/state/``, ``sympa-matches.json`` (`write_sympa_matches`):
the confident matches only, which the inbox's `OrgLookup.list_owner` reads to
attribute list mail ("list <name> (matched)", ENG-284). Confident means the
list's society component equals the organisation's short name or an alias of
at least three characters; a match by description alone ("German Society" is
also in "Anglo-German Society") stays in the report for a human to check.

Ranking (higher first):

- only organisations that are not archived or dormant, have a way to sign up
  (`mailingList.signupUrl`, a Sympa list on record, or a public ``soc-`` list
  matched to them), and are not already sending mail to the inbox;
- +3 active (+1 status unknown); +3 no other event feed (no feed on record
  and no upcoming events from another source), -2 otherwise; +1 for a
  one-click sign-up page or a Sympa list on record; +1 University-level.

Matching a public list to an organisation is exact: the list's society
component (``soc-cugs-news`` → ``cugs``) equals the organisation's short name
or an alias with punctuation removed, or the list's description contains the
organisation's full name. Two organisations matching one list → neither.

A list the inbox has already seen counts as joined with its Sympa robot suffix
removed (`soc-x-request`, a subscription's confirmation mail, is `soc-x`).
"""

from __future__ import annotations

import csv
import json
import re
from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from camsocs_pipeline.extract.evidence import normalise_text
from camsocs_pipeline.models.wire import WorklistOrg
from camsocs_pipeline.resolve.lookup import strip_robot_suffix, sympa_list_name
from camsocs_pipeline.sources.sympa import (
    SEARCH_URL,
    SympaList,
    best_list,
    subscribe_instruction,
)

WORKLIST_FILE = "mailing-list-worklist.csv"
SYMPA_FILE = "sympa-soc-lists.csv"
#: Upcoming events from these sources do not count as "another feed".
MAIL_SOURCES = frozenset({"mailing_list"})
_COMPACT = re.compile(r"[^a-z0-9]+")
#: The shortest short name / alias a confident match may rest on.
CONFIDENT_LABEL_CHARS = 3


def compact(text: str) -> str:
    return _COMPACT.sub("", normalise_text(text))


@dataclass(frozen=True)
class WorklistRow:
    rank: int
    organisation: str
    org_key: str
    status: str
    sign_up: str
    why: str
    score: int


class SympaMatcher:
    """Public ``soc-`` lists by society component and description."""

    def __init__(self, lists: Iterable[SympaList]) -> None:
        self.lists = list(lists)
        self._by_society: dict[str, list[SympaList]] = defaultdict(list)
        for listed in self.lists:
            self._by_society[listed.society].append(listed)
        #: List name → org key, and list name → the basis of that match.
        self.matched: dict[str, str] = {}
        self.basis: dict[str, str] = {}

    def match(self, org: WorklistOrg) -> SympaList | None:
        return self.match_with_basis(org)[0]

    def match_with_basis(self, org: WorklistOrg) -> tuple[SympaList | None, str | None]:
        """The organisation's public list and the basis of the match:
        ``short_name`` (its short name or an alias is the society component,
        at least `CONFIDENT_LABEL_CHARS` long), ``short_label`` (the same with
        a two-letter label), ``description`` (its full name is in the list's
        description), joined by ``+`` when several hold."""
        candidates: dict[str, list[SympaList]] = {}
        by_label: set[str] = set()
        by_short: set[str] = set()
        by_description: set[str] = set()
        for label in [org.short_name or "", *org.aliases]:
            key = compact(label)
            if 2 <= len(key) <= 12 and key in self._by_society:
                candidates[key] = self._by_society[key]
                if len(key) >= CONFIDENT_LABEL_CHARS:
                    by_label.add(key)
                else:
                    by_short.add(key)  # two letters: too short to rest on alone
        full = normalise_text(org.name)
        if len(full) >= 10:
            for listed in self.lists:
                if full in normalise_text(listed.description):
                    candidates.setdefault(listed.society, self._by_society[listed.society])
                    by_description.add(listed.society)
        if len(candidates) != 1:
            return None, None
        society = next(iter(candidates))
        chosen = best_list(candidates[society])
        if chosen is None:
            return None, None
        basis = "+".join(
            part
            for part, found in (
                ("short_name", society in by_label),
                ("short_label", society in by_short),
                ("description", society in by_description),
            )
            if found
        )
        return chosen, basis

    def assign(self, orgs: Iterable[WorklistOrg]) -> dict[str, SympaList]:
        """Org key → its public list, refusing lists two organisations match."""
        tentative = {org.key: self.match_with_basis(org) for org in orgs}
        owners: dict[str, list[str]] = defaultdict(list)
        for key, (listed, _basis) in tentative.items():
            if listed is not None:
                owners[listed.society].append(key)
        assigned = {
            key: (listed, basis)
            for key, (listed, basis) in tentative.items()
            if listed is not None and len(owners[listed.society]) == 1
        }
        self.matched = {listed.name: key for key, (listed, _b) in assigned.items()}
        self.basis = {listed.name: basis or "" for listed, basis in assigned.values()}
        return {key: listed for key, (listed, _basis) in assigned.items()}

    def confident(self) -> dict[str, str]:
        """List name → org key for the matches resting on a short name or
        alias (module docstring); those by description alone are left out."""
        return {
            name: key
            for name, key in self.matched.items()
            if "short_name" in self.basis.get(name, "").split("+")
        }


def rank_organisations(
    orgs: Iterable[WorklistOrg],
    *,
    public_lists: Mapping[str, SympaList] | None = None,
    receiving_orgs: Iterable[str] = (),
    receiving_lists: Iterable[str] = (),
) -> list[WorklistRow]:
    """The ranked worklist; see the module docstring."""
    public_lists = public_lists or {}
    receiving = set(receiving_orgs)
    joined = {strip_robot_suffix(name) for name in receiving_lists}
    scored: list[tuple[int, str, WorklistOrg, str, list[str]]] = []
    for org in orgs:
        if org.status in ("archived", "dormant") or org.key in receiving:
            continue
        why: list[str] = []
        score = 0
        mailing = org.mailing_list
        signup_url = mailing.signup_url if mailing else None
        recorded_list = org.sympa_list or (
            sympa_list_name(mailing.address) if mailing and mailing.address else None
        )
        recorded_list = recorded_list or (sympa_list_name(signup_url) if signup_url else None)
        matched = public_lists.get(org.key)
        if recorded_list:
            sign_up = subscribe_instruction(recorded_list)
            score += 1
            why.append(f"Sympa list {recorded_list} on record")
        elif signup_url:
            sign_up = signup_url
            score += 1
            why.append("sign-up page on record")
        elif matched:
            sign_up = subscribe_instruction(matched.name)
            why.append(f"public Sympa list {matched.name} matched by name (check it)")
        else:
            continue
        list_name = recorded_list or (matched.name if matched and not signup_url else None)
        if list_name and strip_robot_suffix(list_name) in joined:
            continue

        if org.status == "active":
            score += 3
            why.insert(0, "active")
        else:
            score += 1
            why.insert(0, f"status {org.status}")
        feeds = sorted(
            set(org.feeds) | {s for s in org.upcoming_event_sources if s not in MAIL_SOURCES}
        )
        if feeds:
            score -= 2
            why.append(f"already has: {', '.join(feeds)}")
        else:
            score += 3
            why.append("no other event feed")
        if org.level == "university":
            score += 1
            why.append("University-level")
        scored.append((score, org.name.casefold(), org, sign_up, why))

    scored.sort(key=lambda item: (-item[0], item[1]))
    return [
        WorklistRow(
            rank=index,
            organisation=org.name,
            org_key=org.key,
            status=org.status,
            sign_up=sign_up,
            why="; ".join(why),
            score=score,
        )
        for index, (score, _name, org, sign_up, why) in enumerate(scored, start=1)
    ]


def write_worklist(rows: list[WorklistRow], directory: Path) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / WORKLIST_FILE
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["rank", "organisation", "org_key", "status", "sign_up", "why", "score"])
        for row in rows:
            writer.writerow(
                [
                    row.rank,
                    row.organisation,
                    row.org_key,
                    row.status,
                    row.sign_up,
                    row.why,
                    row.score,
                ]
            )
    return path


def write_sympa_lists(matcher: SympaMatcher, directory: Path) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / SYMPA_FILE
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["list", "description", "public", "matched_org_key", "match_basis"])
        for listed in matcher.lists:
            writer.writerow(
                [
                    listed.name,
                    listed.description,
                    "yes" if listed.public else "no",
                    matcher.matched.get(listed.name, ""),
                    matcher.basis.get(listed.name, ""),
                ]
            )
    return path


def write_sympa_matches(
    matcher: SympaMatcher, path: Path, *, now: datetime | None = None
) -> tuple[Path, int]:
    """Persist the confident matches for the inbox (`resolve.lookup.
    sympa_matches_path`): ``{version, generated_at, source, matches: [{list,
    society, org_key, basis}]}``, sorted by list. Returns the path and count."""
    by_name = {listed.name: listed for listed in matcher.lists}
    matches = [
        {
            "list": name,
            "society": by_name[name].society if name in by_name else "",
            "org_key": key,
            "basis": matcher.basis.get(name, ""),
        }
        for name, key in sorted(matcher.confident().items())
    ]
    payload = {
        "version": 1,
        "generated_at": (now or datetime.now(UTC)).isoformat(timespec="seconds"),
        "source": SEARCH_URL,
        "matches": matches,
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(payload, indent=1) + "\n", encoding="utf-8")
    temporary.replace(path)
    return path, len(matches)


__all__ = [
    "SYMPA_FILE",
    "WORKLIST_FILE",
    "SympaMatcher",
    "WorklistRow",
    "compact",
    "rank_organisations",
    "write_sympa_lists",
    "write_sympa_matches",
    "write_worklist",
]
