"""Enriching resolved organisations from their own website and Linktree (T5).

Source-research §13 (Linktree), §14 (society websites), §11 (feeds found
there), §15 (ticketing links only). For each resolved organisation with a
website and/or a Linktree:

1. **Fetch politely** (`sources/base.py`: robots.txt, one request in flight
   per host, Crawl-delay, the raw cache; pages younger than `FRESH_FOR` are
   read from the cache). Hosts are processed concurrently; sites on one
   shared host (``*.srcf.net``, ``*.cam.ac.uk``) one after another. The
   fetches carry the society purpose (`sources/policy.py`, D3): a society's
   own site and its Linktree are read even where robots.txt disallows them,
   with ``robots_override:society`` on the page's `sources` row; pacing,
   Crawl-delay, login walls and 401/403 still hold.
2. Read the home page, then at most one page per kind — about, join,
   committee, contact, events, sponsors (`discover.py`) — inside the site.
   ``noindex`` pages yield no content; ``nofollow`` stops the discovery; a
   site that does not mention the organisation (a parked domain) yields only
   its health, and so does a site that is not shown to be the Cambridge
   society's own (`own_site`: a national or parent body's, a shop's or a
   repurposed domain — cmf.org.uk for the Cambridge Christian Medical
   Fellowship): its pages are another organisation's, so nothing on them is
   claimed for the society and no AI opt-out is overridden for them.
3. **Deterministically**: JSON-LD ``sameAs`` and links → socials; ``mailto:``
   and written addresses → role emails / the general email (never personal
   addresses, never decoded obfuscation); ICS / Google Calendar / Luma /
   talks.cam / ticketing links and calendars a page embeds → ``orgInternal``
   feeds; the mailing-list sign-up (`Enricher._mailing_list`: list hosts'
   links, an old University Mailman link or a ``soc-`` name the public Sympa
   search confirms, a hosted form or on-page form the page calls a
   mailing-list sign-up); join links; this term's programme →
   ``termcardUrl`` (a current "term card" link, never a tag or archive page;
   else a term card file a page shows, a page headed as its term card, or a
   page listing this term's dated programme: `_termcard_on_pages`,
   `term_listing`); chat invites → ``chatChannels``
   (platform only, never the invite); a contact page's message form or a
   "contact us" form link → ``contactFormUrl``; the final URL → ``website``; HTTP
   status and platform → ``orgInternal.websiteHealth``. A dead stated website
   (404/410, a login wall, a name that does not resolve) gets a ``missing``
   ``website`` claim; a failure that may pass (a 5xx, a timeout: `_transient`)
   only once it has lasted `TRANSIENT_GRACE`, and never while its shared host
   is down for several sites at once (`HOST_OUTAGE_SITES`).
4. **LLM** (bulk model, prompt ``org_v2``) over the cleaned text of those
   pages (≤ `extract.org.TEXT_BUDGET`, 20k characters) →
   `extract.org.OrgExtraction`. Every value's quote is checked against the
   page text (`extract.evidence`) and the value is attributed to the page
   that holds it; without a verbatim quote it is ``inferred``. Sessions,
   people and partners — which create rows — are kept only with a verified
   quote. An AI opt-out (the host's robots.txt blocks
   AI crawlers or says ``Content-Signal: ai-input=no``, or the page says
   ``noai``) is overridden for a society's own pages (D3), and the page's
   `sources` row says ``ai_optout_override:society``. talks.cam and tbc.xyz
   never reach the model.
   With the pages go at most two of the society's own **documents**: PDFs
   its pages link inside the site's scope (a constitution, a handbook, a
   freshers' guide), read when they have a text layer within the size caps,
   each a page of kind ``document:<kind>`` with a record of its own; what
   each may give is ruled in `documents` (a constitution only its
   membership rules, a dated document no dated field).
   The society's SU profile text (short and long description, as the SU
   harvest staged it) is read in a call of its own when it has a cue
   (`SU_CUES`) and the SU's AI opt-outs allow it, never beside the site's
   pages (the model judges a site on the site alone; `SU_PAGE_CONTEXT`).
   Its values are the SU profile's (``su_profile``, ``secondary``;
   `mapping.SU_FIELDS`), staged as such.
5. Committee members (name + role, from committee / contact / about pages, or
   a home page that lists the committee) → private broker ``people``; named
   sponsors / partners → ``sponsors`` / ``partner_of`` relationships to
   counterpart organisations; needs / offers → broker inferences.

The output is ordinary keyed observations — one per page read (plus
sessions and counterparts), source type ``society_website`` or ``linktree``
— staged like any harvester's, so `load` posts them with everything else.

**Every reading is restated** (`restate_readings`, as `classify` does): a
value an earlier run read off a page that this run read again and no longer
reads there (a committee page's address that is no longer a general email,
a college officer's address on a JCR's page, a hidden address) gets a
``missing`` / ``not_found`` claim from the same page and method, so the
older reading is superseded instead of staying live forever (data-model §1
rule 1: only a newer reading of the same page retracts one). A page not read
again this run (unreachable, no longer chosen, or read for its health only)
retracts nothing; nor does a page the model did not read this run retract
the model's readings; the `website` health reading is the health check's
alone. A model reading the model left out on a re-read while its quote is
still on the page is carried instead (`carry_forward`): a plain fact for as
long as its quote states it, a judgement once (two misses running retract it).
"""

from __future__ import annotations

import functools
import json
import logging
import re
import threading
from collections import Counter, defaultdict
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta
from html import unescape as html_unescape
from io import BytesIO
from typing import Any
from urllib.parse import unquote, urlsplit, urlunsplit

from PIL import Image

from camsocs_pipeline.claims import (
    QUOTE_JOINER,
    missing_field,
    parser_field,
)
from camsocs_pipeline.extract.ai_gate import AiGate
from camsocs_pipeline.extract.dating import page_dating
from camsocs_pipeline.extract.evidence import EvidenceMatch, check_quote
from camsocs_pipeline.extract.llm import LLMClient
from camsocs_pipeline.extract.org import (
    DOCUMENT_CONTEXT,
    PROMPT_VERSION,
    PromptPage,
    extract_org,
    render_prompt,
    same_semantics,
)
from camsocs_pipeline.extract.when import london_date
from camsocs_pipeline.media import IMAGE_CACHE_TTL, probe_image
from camsocs_pipeline.models.observation import (
    FieldObs,
    Observation,
)
from camsocs_pipeline.resolve.families import COUNTERPART_TYPES
from camsocs_pipeline.resolve.names import site_identity, tokens
from camsocs_pipeline.resolve.resolver import priority_of
from camsocs_pipeline.sources.base import FetchResult, PoliteClient
from camsocs_pipeline.sources.links import (
    account_of,
    classify_email,
    name_shaped,
    social_key,
    social_link,
    without_tracking,
)
from camsocs_pipeline.sources.policy import (
    AI_OVERRIDE_NOTE,
    NATIONAL_DOMAINS,
    SOCIETY,
    SOCIETY_WEBSITE,
    FetchPurpose,
    is_cam_main_site,
)
from camsocs_pipeline.sources.sympa import fetch_soc_lists, info_url, is_public_name
from camsocs_pipeline.sources.termcards import (
    current_term_named,
    original_url,
    stale_reason,
    term_card_files,
    term_card_heading,
)
from camsocs_pipeline.sources.websites.discover import (
    NAV_KIND,
    choose_pages,
    choose_second_hop,
    fill_from_nav,
    in_scope,
    registrable_domain,
    site_base,
)
from camsocs_pipeline.sources.websites.documents import (
    MAX_DOCUMENTS,
    DocumentLink,
    allowed_fields,
    choose_documents,
    dated_membership,
    document_dated,
    document_kind,
    is_document,
    page_document,
    read_document,
)
from camsocs_pipeline.sources.websites.links import (
    CONTACT_TEXT,
    MAILING_TEXT,
    NOT_SOCIETY_HANDLES,
    chat_anchor,
    chat_invite,
    contact_form_rank,
    feed_of,
    ghost_portal_signup,
    is_contact_form_link,
    is_form_service,
    is_join_link,
    is_site_root,
    is_termcard_link,
    list_name_of,
    mailing_list_form,
    mailing_list_of,
    members_only,
    says_mailing_list,
    shared_list_host,
    strict_join_anchor,
)
from camsocs_pipeline.sources.websites.linktree import linktree_links
from camsocs_pipeline.sources.websites.mapping import (
    SU_DATED_FIELDS,
    SU_FIELDS,
    ExtractionMapper,
    names_past_year,
    quote_names_someone,
)
from camsocs_pipeline.sources.websites.page import Link, Page, parse_page
from camsocs_pipeline.sources.websites.render import Renderer, complete_render, needs_rendering
from camsocs_pipeline.sources.websites.site import (
    EVIDENCE,
    SU_EVIDENCE,
    SU_PROFILE,
    Fetched,
    PartnerMention,
    SiteRecords,
    Stats,
    SuText,
    Target,
    TargetResult,
    ai_reading,
    count_field,
    host_of,
    when,
)
from camsocs_pipeline.sources.websites.term_listing import is_term_listing, programme_line

logger = logging.getLogger(__name__)

#: A University list name written in a page's text (``soc-cuws-interested``,
#: also inside its address); kept only when the public search lists it.
_SYMPA_NAME = re.compile(r"(?<![\w.-])(soc-[a-z0-9][a-z0-9._-]*[a-z0-9])\b")


#: The rank of a list for members, seniors or the current squad only
#: (`links.members_only`): below every public sign-up, kept when nothing
#: else is found.
MEMBERS_RANK = 5


@dataclass(frozen=True)
class MailingListReading:
    """A mailing-list sign-up read off a site (`Enricher._mailing_list`)."""

    #: Lower is better evidence (`Enricher._mailing_list`).
    rank: int
    value: dict[str, str]
    #: The page that gives it.
    page_url: str
    #: The extractor's name after ``website.``.
    method: str
    #: The Sympa list, for ``orgInternal.sympaList``.
    sympa: str | None = None
    #: The value's URL is the page's own link (not one built from a list
    #: name); between equal ranks a linked value wins.
    linked: bool = True

    def key(self) -> tuple[int, bool]:
        return (self.rank, not self.linked)


#: A cached page younger than this is not fetched again.
FRESH_FOR = timedelta(days=3)
#: Further stated websites read when the first answers dead.
MAX_FALLBACKS = 2
#: A stated website failing in a way that may pass (`_transient`) is recorded
#: dead only once it has failed this long without answering in between.
TRANSIENT_GRACE = timedelta(days=14)
#: This many sites of one host group failing that way in one run is an outage
#: of the shared host (every ``*.soc.srcf.net`` site answering 500), not of
#: any one society's site: none of them is recorded dead.
HOST_OUTAGE_SITES = 3
PARSER = "website"
#: Hosts never fetched as a society's website: networks (links only, AGENTS.md),
#: directories with their own harvesters, and talks.cam (§6).
SKIP_HOSTS = (
    "facebook.com",
    "instagram.com",
    "x.com",
    "twitter.com",
    "linkedin.com",
    "tiktok.com",
    "youtube.com",
    "cambridgesu.co.uk",
    "sport.cam.ac.uk",
    "camdram.net",
    "talks.cam.ac.uk",
    "lists.cam.ac.uk",
    "docs.google.com",
    "forms.gle",
    "eventbrite.co.uk",
    "fixr.co",
    "lu.ma",
    "hellorubric.com",
    "discord.com",
    "discord.gg",
    "chat.whatsapp.com",
    "wa.me",
    "t.me",
    "groupme.com",
    "join.slack.com",
    "forms.office.com",
)
#: Query parameters that only track a click; dropped from a stated website.
_TRACKING = re.compile(r"^(utm_\w+|fbclid|gclid|igshid|mc_cid|mc_eid|si|ref)$", re.I)
_PARKED = re.compile(
    r"(domain (is )?for sale|buy this domain|parked free|this domain may be for sale)", re.I
)


# --- targets ---------------------------------------------------------------------------------


def _skipped_host(url: str) -> bool:
    host = host_of(url)
    return any(host == skip or host.endswith("." + skip) for skip in SKIP_HOSTS)


def targets_from(
    records: Iterable[Any],
    seeds: Mapping[str, str] | None = None,
    confirmed: Mapping[str, str] | None = None,
) -> tuple[list[Target], list[str]]:
    """Organisations worth enriching from resolved observations: those with
    a website or Linktree a register states, or an SU profile text the model
    may read (`su_text`), skipping counterparts and sites claimed by several
    organisations (whose site would it be?). `seeds`: a hand-verified website
    by organisation key (`websites.seeds`), read after any a register
    states."""
    by_key: dict[str, list[Observation]] = defaultdict(list)
    for record in records:
        if (
            isinstance(record, Observation)
            and record.entity_type == "organisation"
            and record.entity_key
        ):
            by_key[record.entity_key].append(record)
    targets: list[Target] = []
    for key, observations in sorted(by_key.items()):
        observations.sort(key=priority_of)
        values: dict[str, list[Any]] = defaultdict(list)
        for observation in observations:
            for obs in observation.fields:
                if obs.value is not None:
                    values[obs.field].append(obs.value)
        if True in values.get("isCounterpart", []):
            continue
        first = observations[0].identity
        if first.org_type in COUNTERPART_TYPES:
            continue
        target = Target(
            key=key,
            name=next((v for v in values.get("name", []) if isinstance(v, str)), first.name),
            aliases=sorted({a for o in observations for a in o.identity.aliases}),
            org_type=next(iter(values.get("orgType", [])), first.org_type),
            level=next(iter(values.get("level", [])), first.level),
            college=next(
                (o.identity.college_hint for o in observations if o.identity.college_hint), None
            ),
            su_category=next(iter(values.get("suCategory", [])), None),
            sport_registered=any(
                isinstance(v, dict) and v.get("registered") is True
                for v in values.get("registrations.sportsService", [])
            ),
            instagram=next(
                (o.identity.instagram_handle for o in observations if o.identity.instagram_handle),
                None,
            ),
            su=su_text(observations),
        )
        # A website the broker confirmed on a listing request (ENG-158) is
        # read first: it outranks what a register states, as its claim does.
        sites = [confirmed[key]] if confirmed and key in confirmed else []
        sites += [v for v in values.get("website", []) if isinstance(v, str)]
        # A domain hint names a site only on a host that is its own: a bare
        # shared host ("srcf.ucam.org", "sites.google.com") lost the path
        # that made it a society's.
        sites += [
            o.identity.website_domain
            for o in observations
            if o.identity.website_domain
            and "." in o.identity.website_domain
            and site_identity(o.identity.website_domain) is not None
        ]
        if seeds and key in seeds:
            sites.append(seeds[key])
        socials = [
            item.get("url")
            for v in values.get("socials", [])
            if isinstance(v, list)
            for item in v
            if isinstance(item, dict) and item.get("platform") == "linktree"
        ]
        for url in sites:
            url = _clean_url(url if "://" in url else f"https://{url}")
            if host_of(url) == "linktr.ee":
                target.linktree = target.linktree or url
            elif target.website is None and not _skipped_host(url):
                target.website = url
            elif not _skipped_host(url) and _same_site_url(url) not in {
                _same_site_url(known) for known in [target.website or "", *target.fallbacks]
            }:
                target.fallbacks.append(url)
        for url in socials:
            if isinstance(url, str) and target.linktree is None:
                target.linktree = url
        if target.website or target.linktree or target.su:
            targets.append(target)

    notes: list[str] = []
    owners: dict[str, list[Target]] = defaultdict(list)
    for target in targets:
        if target.website and (identity := site_identity(target.website)):
            owners[identity].append(target)
    for identity, sharing in sorted(owners.items()):
        if len(sharing) > 1:
            notes.append(
                f"{identity} is the website of {len(sharing)} organisations — not read as any one's"
            )
            for target in sharing:
                target.website = None
    return [t for t in targets if t.website or t.linktree or t.su], notes


#: Words that show an SU text states something the model reads for: a price,
#: membership, a weekly slot or a time, sessions, trials. A text without any
#: of them is not sent (a few hundred calls instead of every profile).
SU_CUES = re.compile(
    r"£\s?\d|\bfree\b|member|subscri|\bevery\s+(mon|tue|wed|thu|fri|sat|sun)"
    r"|\b(mon|tues|wednes|thurs|fri|satur|sun)days?\b|weekly|fortnightly|bi-?weekly"
    r"|\b\d{1,2}([:.]\d{2})?\s?(am|pm)\b|\b\d{1,2}[:.]\d{2}\b|term ?card|rehears|training"
    r"|session|trials?\b|audition|try ?outs?\b",
    re.IGNORECASE,
)


#: Told to the model when it reads the SU text (page kind ``su_profile``):
#: what the page is, so rule 5 of `org_v2` (not "this organisation's own
#: website") is judged on whether the listing is this organisation's.
SU_PAGE_CONTEXT = (
    "The page below (kind su_profile) is not a website: it is the organisation's own listing "
    "on the Cambridge Students' Union website, written by the organisation. Treat it as the "
    "organisation's own page; set is_about_organisation to false only if the listing is about "
    "a different group."
)


def su_text(observations: Iterable[Observation]) -> SuText | None:
    """The SU profile's own words (short and long description as the
    `su_profile` harvest staged them), for the model to read in a call of
    its own; None when the profile publishes neither."""
    for observation in observations:
        if observation.source_type != SU_PROFILE:
            continue
        parts = [
            obs.value.strip()
            for obs in observation.fields
            if obs.field in ("shortDescription", "description")
            and obs.method == "parser"
            and isinstance(obs.value, str)
            and obs.value.strip()
        ]
        if not parts:
            continue
        # The short description often opens the long one: read it once.
        if len(parts) == 2 and " ".join(parts[0].split()) in " ".join(parts[1].split()):
            parts = parts[1:]
        return SuText(
            url=observation.source_url,
            text="\n\n".join(parts),
            retrieved_at=observation.retrieved_at,
            content_sha256=observation.content_sha256,
        )
    return None


# --- whose site -------------------------------------------------------------------------------

#: A college named on a page or in a host ("downingjcr", "St John's").
_COLLEGES = re.compile(
    r"christ'?s|churchill|clare|corpus christi|darwin|downing|emmanuel|fitzwilliam|"
    r"girton|gonville|caius|homerton|hughes hall|lucy cavendish|magdalene|murray edwards|"
    r"newnham|pembroke|peterhouse|queens'?|robinson|catharine'?s|catz|edmund'?s|john'?s|"
    r"selwyn|sidney sussex|trinity|wolfson",
    re.IGNORECASE,
)
#: A page naming Cambridge: the word, or "Cantab". This predates the campus
#: profile and is not its location pattern (no postcode; "Cantab" added), so
#: Cambridge keeps it byte for byte (tests/test_cam_patterns_frozen.py); any
#: other campus uses its `NameRules.location_pattern` (`_names_campus`).
_CAMBRIDGE = re.compile(r"\bcambridge\b|\bcantab", re.IGNORECASE)
#: Campuses whose page-mention rule is not their location pattern.
_CAMPUS_MENTIONS: dict[str, tuple[re.Pattern[str], str]] = {"cam": (_CAMBRIDGE, "cambridge")}


@functools.cache
def _campus_mention(
    campus_id: str, location_pattern: str, town: str
) -> tuple[re.Pattern[str], str]:
    """A campus's page-mention regex and the town word a host may carry."""
    return _CAMPUS_MENTIONS.get(campus_id) or (re.compile(location_pattern, re.IGNORECASE), town)


def _names_campus(text: str, host: str) -> bool:
    """Whether a page's text or host names the active campus's town
    (Cambridge: the word or "Cantab" in the text, "cambridge" in the host)."""
    from camsocs_pipeline.campuses import active

    profile = active()
    pattern, town = _campus_mention(
        profile.id, profile.names.location_pattern, profile.short_name.lower()
    )
    return bool(pattern.search(text)) or town in host


#: Words of a name too common to show a host is the society's.
_COMMON_WORDS = frozenset(
    {
        "cambridge",
        "university",
        "society",
        "club",
        "college",
        "union",
        "association",
        "students",
        "student",
        "team",
        "group",
        "network",
        "national",
        "international",
        "official",
    }
)
#: Hosts where Cambridge societies themselves publish (SRCF, the University's
#: own domain, a cam.ac.uk Google Site).
_SOCIETY_HOSTS = ("srcf.net", "srcf.ucam.org", "cam.ac.uk")


def _name_words(target: Target) -> set[str]:
    """Distinctive whole words of the organisation's names (no acronyms,
    which another organisation may share: "CMF")."""
    words: set[str] = set()
    for name in (target.name, *target.aliases):
        words |= {w for w in re.findall(r"[a-z]+", name.lower()) if len(w) >= 4}
    return words - _COMMON_WORDS


_UNIVERSITY_WORDS = re.compile(
    r"^(the\s+)?((cambridge\s+university|university\s+of\s+cambridge|cambridge)\s+)?", re.I
)


def _names_in_full(target: Target, text: str, url: str) -> bool:
    """Whether `text` names the organisation in full, or `url` carries an
    identifier it is known by, where its short words fail (`_mentions`):
    its name of two or more words as a phrase ("Law Society" in "the
    Cambridge University Law Society"), an acronym its name gives in
    brackets ("The Cambridge Student (TCS)"), or its SU profile's slug
    ("cu3d" for /organisation/cu3d/)."""
    flat = " ".join(text.split())
    for name in (target.name, *target.aliases):
        bare = re.sub(r"\s*\([^)]*\)", "", name).strip()
        bare = _UNIVERSITY_WORDS.sub("", bare).strip()
        if len(bare.split()) >= 2 and re.search(rf"(?<![\w]){re.escape(bare)}(?![\w])", flat, re.I):
            return True
        for acronym in re.findall(r"\(([A-Z][A-Za-z0-9&]{1,9})\)", name):
            if re.search(rf"(?<![\w]){re.escape(acronym)}(?![\w])", flat):
                return True
    if target.su is not None:
        slug = urlsplit(target.su.url).path.rstrip("/").rsplit("/", 1)[-1].lower()
        if len(slug) >= 3 and not slug.isdigit() and slug in url:
            return True
    return False


def own_site(target: Target, page: Page) -> bool:
    """Whether a stated website is shown to be the Cambridge society's own
    (module docstring, step 2): never a national organisation's
    (`policy.NATIONAL_DOMAINS`); a unit's page on a government site (the air
    squadron on raf.mod.uk) can be, though its robots.txt always holds; yes
    on a host Cambridge societies use (SRCF, cam.ac.uk, a cam.ac.uk Google
    Site), when the page names
    Cambridge or a college, when the host carries a distinctive word of the
    society's name ("phoenixmusicsociety", "cusikhsociety"), or a
    "CU…" acronym of it ("cudt"). A shared acronym alone (cmf.org.uk) is not
    enough."""
    url = page.url.lower()
    host = host_of(page.url)
    if any(host == d or host.endswith("." + d) for d in NATIONAL_DOMAINS):
        return False
    if any(host == d or host.endswith("." + d) for d in _SOCIETY_HOSTS) or "/cam.ac.uk/" in url:
        return True
    if _names_campus(f"{page.title} {page.text[:20_000]}", host):
        return True
    if _COLLEGES.search(f"{page.title} {page.text[:20_000]} {host}"):
        return True
    label = host.removeprefix("www.").replace("-", "")
    if any(word in label for word in _name_words(target)):
        return True
    initials = {t for t in target.words if t.startswith("cu") and 3 <= len(t) <= 8}
    for name in (target.name, *target.aliases):
        words = [
            w
            for w in re.findall(r"[a-z0-9]+", name.lower())
            if w not in ("the", "of", "and", "cambridge", "university", "cu")
        ]
        if len(words) >= 2:
            initials.add("cu" + "".join(w[0] for w in words))
            if len(words) >= 3 and words[-1] in ("society", "club", "association"):
                # A host often drops the trailing "Society": "cupw" as well
                # as "cupws" for the Polish Wine Society.
                initials.add("cu" + "".join(w[0] for w in words[:-1]))
        if len(words) == 1 and len(words[0]) >= 3:
            initials.add(words[0])  # a one-word name ("LLM+" on llmplus.ai)
    return any(label.startswith(token) for token in initials if len(token) >= 3)


# --- fetching ----------------------------------------------------------------------------------


#: What a society's page is asked for as: a page, never the JSON a site's
#: framework also serves at the same address.
PAGE_ACCEPT = "text/html,application/xhtml+xml;q=0.9,*/*;q=0.5"


def _is_html(result: FetchResult) -> bool:
    kind = (result.content_type or "").lower()
    return result.ok and (
        "html" in kind or (not kind and b"<html" in (result.content or b"")[:2048].lower())
    )


def _json_body(result: FetchResult) -> bool:
    """Whether a page's body is JSON (a site builder answering an earlier
    Accept that allowed JSON with its page data, HTML inside strings)."""
    body = (result.content or b"").lstrip()
    if not result.ok or not body.startswith((b"{", b"[")):
        return False
    try:
        json.loads(body)
    except ValueError:
        return False
    return True


def _fetch(
    client: PoliteClient,
    kind: str,
    url: str,
    purpose: FetchPurpose = SOCIETY_WEBSITE,
    renderer: Renderer | None = None,
) -> Fetched:
    """One page of a society's own site (or its Linktree), fetched with the
    society purpose: D3 lets robots.txt be overridden for it. A page that is
    an app shell (`render.needs_rendering`) is read as the `renderer`'s
    browser renders it, when that gives it more text."""
    result = client.fetch(url, fresh_for=FRESH_FOR, accept=PAGE_ACCEPT, purpose=purpose)
    if _json_body(result):
        # Asked for again as a page; kept as it was if the site still
        # answers with JSON (its HTML strings are then what is read).
        again = client.fetch(url, accept=PAGE_ACCEPT, purpose=purpose)
        if _is_html(again) and not _json_body(again):
            result = again
    fetched = Fetched(kind, result)
    if _is_html(result):
        fetched.page = parse_page(fetched.url, result.text)
        if renderer is not None and needs_rendering(result, fetched.page):
            _rendered(client, renderer, fetched)
    return fetched


_RENDERED_ADDRESS = re.compile(
    r"(?<![a-z0-9._%+-])[a-z0-9][a-z0-9._%+-]{0,63}@[a-z0-9-]+(?:\.[a-z0-9-]+)+", re.IGNORECASE
)


def _without_addresses(value: Any, kept: set[str]) -> Any:
    """`value` (structured data) with every address not in `kept` dropped:
    strings holding one become empty."""
    if isinstance(value, dict):
        return {key: _without_addresses(item, kept) for key, item in value.items()}
    if isinstance(value, list):
        return [_without_addresses(item, kept) for item in value]
    if isinstance(value, str) and any(
        m.group(0).lower() not in kept for m in _RENDERED_ADDRESS.finditer(value)
    ):
        return ""
    return value


def _rendered(client: PoliteClient, renderer: Renderer, fetched: Fetched) -> None:
    """Read an app-shell page as the browser renders it (`render.py`), in its
    host's turn. A page that does not render, leaves its host, or renders
    only a skeleton (`render.complete_render`) is not read this run
    (`Fetched.render_failed`): a shell or a skeleton would read as a page
    that says nothing and retract what earlier runs read there. An address
    is read off a render only when a body the browser received wrote it in
    plain text (`Rendered.plain_emails`) or the served page shows it: one a
    script decoded is never read (AGENTS.md), nor anything the served page
    hid from harvesters."""
    served = fetched.page
    assert served is not None
    rendered = renderer.render(fetched.url, paced=lambda: client.paced(fetched.url))
    page = None
    if rendered is not None and host_of(rendered.final_url) == host_of(fetched.url):
        page = parse_page(rendered.final_url, rendered.html)
        if len(page.text) <= len(served.text) or not complete_render(
            page.text, settled=rendered.settled, links=len(page.links)
        ):
            page = None
    if page is None or rendered is None:
        fetched.page = None
        fetched.render_failed = True
        return
    # Read at the URL fetched (the app's own routing may rewrite it): the
    # record stays the page's.
    page.url = fetched.url
    kept = set(served.emails)
    if not served.obfuscated_emails:
        kept |= rendered.plain_emails or set()
    page.emails = [e for e in page.emails if e in kept]
    page.main_emails = [e for e in page.main_emails if e in kept]
    page.attributed_emails = [e for e in page.attributed_emails if e in kept]
    page.obfuscated_emails = max(page.obfuscated_emails, served.obfuscated_emails)
    # Nor in what the model reads, or the page's structured data.
    page.text = _RENDERED_ADDRESS.sub(
        lambda m: m.group(0) if m.group(0).lower() in kept else "[email withheld]", page.text
    )
    page.structured = {
        syntax: [_without_addresses(item, kept) for item in items]
        for syntax, items in page.structured.items()
    }
    fetched.page = page
    fetched.rendered = True


# --- per-organisation result -----------------------------------------------------------------


# --- the enricher --------------------------------------------------------------------------------


class Enricher:
    """Enriches targets. Thread-safe per target; share one per run."""

    def __init__(
        self,
        client: PoliteClient,
        llm: LLMClient | None,
        *,
        cache_dir: Any = None,
        renderer: Renderer | None = None,
    ) -> None:
        self.client = client
        self.llm = llm
        self.cache_dir = cache_dir
        #: Renders the society pages that build their text with JavaScript
        #: (`render.py`); None reads every page as served.
        self.renderer = renderer
        #: The public ``soc-`` Sympa lists, read once a run when first needed
        #: (`_public_lists`); None when the search could not be read.
        self._sympa_lock = threading.Lock()
        self._sympa_read = False
        self._sympa_names: frozenset[str] | None = None
        #: Whether an SU profile's text may reach the model (its host's AI
        #: opt-outs hold: the SU is no society class, D3).
        self.gate = AiGate(client)

    # -- one organisation ------------------------------------------------------------------

    def enrich(self, target: Target) -> TargetResult:
        result = TargetResult(target)
        if target.website:
            try:
                self._website(target, result)
                # The stated website is dead: read the next one a register
                # states, so it is shown only once it answers (it gets its own
                # health, and its own negative claim if it is dead too).
                for fallback in target.fallbacks[:MAX_FALLBACKS]:
                    if not result.website_dead:
                        break
                    read = result.website
                    result.website_dead = False
                    self._website(replace(target, website=fallback, fallbacks=[]), result)
                    result.website = [*read, *result.website]
            except Exception as error:  # one broken site must not end the stage
                logger.exception("enriching %s failed", target.key)
                result.notes.append(f"{target.key}: website failed ({type(error).__name__})")
        if target.linktree:
            try:
                self._linktree(target, result)
            except Exception as error:
                logger.exception("Linktree of %s failed", target.key)
                result.notes.append(f"{target.key}: Linktree failed ({type(error).__name__})")
        if target.su:
            # The SU text is read in a call of its own, never beside the
            # site's pages: the model judges whether a site is the society's
            # on the site alone (an SU text always names the society, so it
            # would vouch for a parked or another group's site), and the
            # site's prompt, and its cached reading, stay the same.
            try:
                self._su(target, result)
            except Exception as error:
                logger.exception("SU text of %s failed", target.key)
                result.notes.append(f"{target.key}: SU text failed ({type(error).__name__})")
        result.su_profile = [r for r in result.su_profile if r.fields]
        for record in [*result.website, *result.linktree, *result.su_profile]:
            for obs in record.fields:
                count_field(result.stats, obs)
        return result

    def _su(self, target: Target, result: TargetResult) -> None:
        """The model reads the SU profile's text on its own, when there is a
        model, the text states something it reads for (`SU_CUES`) and the
        SU's AI opt-outs let it (`extract.ai_gate`). A text that now states
        none of it is read by rule: every `SU_FIELDS` value an earlier reading
        took from it is restated as not found (a society that deletes its
        price line keeps no old price). Without a model, or where the gate
        refuses, nothing is restated: the text was not read."""
        su = target.su
        if su is None or self.llm is None:
            return
        if not SU_CUES.search(su.text):
            buckets = SiteRecords(target, SU_PROFILE)
            buckets.su_page(su)
            record = buckets.by_url[su.url]
            for name in SU_FIELDS:
                absent = missing_field(
                    name, "not_found", extractor=self.llm.model_for("bulk"),
                    evidence=SU_EVIDENCE, method="llm",
                )  # fmt: skip
                absent.prompt_version = PROMPT_VERSION
                record.fields.append(absent)
            result.su_profile += buckets.records
            return
        if not self.gate.allows(su.url, SU_PROFILE):
            return
        buckets = SiteRecords(target, SU_PROFILE)
        page = buckets.su_page(su)
        result.su_read = self._llm(
            target, [page], buckets, set(), result, extra_context=[SU_PAGE_CONTEXT]
        )
        result.su_profile += buckets.records

    def _health(self, home: Fetched, platform: str | None) -> dict[str, Any]:
        status = home.result.status or _server_error(home.result)
        health: dict[str, Any] = {
            "last_status": status if status is not None else 0,
            "checked_at": int(when(home.result).timestamp() * 1000),
        }
        if platform:
            health["platform"] = platform
        return health

    def _website(self, target: Target, result: TargetResult) -> None:
        assert target.website is not None
        buckets = SiteRecords(target, "society_website")
        home = _fetch(self.client, "home", target.website, renderer=self.renderer)
        result.home_answered = home.result.ok and home.result.detail != "fresh in cache"
        home_record = buckets.page(home)
        result.website = buckets.records
        outcome = home.result.outcome
        if _skipped_host(home.url) and home.url != target.website:
            # A short link that leads to a chat invite or a social profile.
            result.notes.append(
                f"{target.key}: {target.website} leads to {host_of(home.url)}, not a website"
            )
            home_record.fetch = None
            result.website = []
            return
        if outcome == "disallowed_by_robots" and not (
            "unreachable" in (home.result.detail or "") or _server_error(home.result) is not None
        ):
            result.stats.disallowed += 1
            result.notes.append(f"{target.key}: robots.txt disallows {target.website}")
            return
        home_record.internal["website_health"] = self._health(
            home, home.page.platform if home.page else None
        )
        if home.render_failed:
            # An app's shell that did not render: not read this run, so
            # what earlier runs read on the site stands.
            result.notes.append(f"{target.key}: {home.url} needs a browser and did not render")
            return
        if home.page is None:
            result.stats.unreachable += 1
            what = "unreachable" if outcome == "disallowed_by_robots" else outcome
            status = home.result.status or ""
            result.notes.append(f"{target.key}: {target.website} → {what} {status}".rstrip())
            dead = _dead_reason(home.result)
            result.website_dead = dead is not None
            lasting = False
            if dead is not None and _transient(home.result):
                # A server error or a timeout may pass (a host's outage): the
                # site is recorded dead only once it has failed for weeks.
                result.transient_failure = True
                since = self._failing_since(target.website)
                lasting = since is not None and when(home.result) - since >= TRANSIENT_GRACE
                if not lasting:
                    result.notes.append(
                        f"{target.key}: {target.website} failing since "
                        f"{(since or when(home.result)).date()} — not recorded dead yet"
                    )
                    return
            if dead is not None:
                # The stated website itself answered dead: say so from that
                # URL (primary), so a register's stale link is not shown as a
                # working site (AGENTS.md: a 404 is recorded as not_found).
                at = self._stated_url_record(target, home, buckets)
                claim = missing_field(
                    "website", dead, extractor=f"{PARSER}.health", evidence=EVIDENCE
                )
                buckets.add(at, claim)
                if lasting:
                    result.lasting_failures.append((at, claim))
            return
        page = home.page
        if "noindex" in page.robots or "none" in page.robots:
            home_record.internal["website_domain"] = host_of(home.url)
            result.notes.append(f"{target.key}: home page says noindex — not read")
            return
        if not self._mentions(target, page):
            result.stats.not_about += 1
            result.notes.append(f"{target.key}: {home.url} does not mention the organisation")
            return
        if not own_site(target, page):
            result.stats.not_about += 1
            result.notes.append(
                f"{target.key}: {home.url} is not shown to be the society's own site "
                "(no Cambridge, college or name of its own) — health only"
            )
            return
        home_record.internal["website_domain"] = host_of(home.url)

        fetched = [home]
        unread: set[str] = set()  # kinds of page chosen but not read
        # Pages chosen as pages that answered with a PDF (an extension-less
        # ``/constitution``): read as documents, with the model.
        pdf_pages: list[Fetched] = []
        nofollow = "nofollow" in page.robots
        also = scope_bases(target, home.url)
        chosen = choose_pages(home.url, page.links, nofollow=nofollow, also=also)
        self._read_pages(chosen.items(), fetched, buckets, unread, pdf_pages)
        # A small site's other navigation pages, while its kinds leave room.
        filled = fill_from_nav(
            home.url, page.links, read={home.url, *chosen.values()}, also=also, nofollow=nofollow
        )
        self._read_pages([(NAV_KIND, url) for url in filled], fetched, buckets, unread, pdf_pages)
        if not nofollow:
            # One link further for the kinds the home page did not lead to:
            # a "Mailing lists" page under "Join", an FAQ under "About".
            further = [
                link
                for item in fetched[1:]
                if item.page is not None and "nofollow" not in item.page.robots
                for link in item.page.links
            ]
            more = choose_second_hop(
                home.url,
                further,
                found={item.kind for item in fetched} | unread,
                read={home.url, *chosen.values(), *filled},
                also=also,
            )
            self._read_pages(more.items(), fetched, buckets, unread, pdf_pages)
        result.stats.pages += len(fetched)

        website = parser_field(
            "website", _canonical(home.url), extractor=f"{PARSER}.final_url", evidence=EVIDENCE
        )
        buckets.add(home.url, website)
        if _canonical(home.url) != _canonical(target.website):
            # The site's answer about the stated URL (it redirects here), from
            # that URL — it replaces any earlier dead-link reading of it.
            buckets.add(self._stated_url_record(target, home, buckets), website)
        found = self._deterministic(target, fetched, buckets, home_record, unread=unread)

        if self.llm is None:
            return
        site_purpose = SOCIETY_WEBSITE.bound_to(fetched[0].url)
        # The society's own documents its pages link (a constitution, a
        # handbook): read by the model only, so fetched only when there is one.
        documents = self._documents(target, fetched, buckets, result, also, site_purpose, pdf_pages)
        # §14: a page reaches the model only if its host lets AI read it (no
        # AI crawler disallowed from that URL, no `ai-input=no`) and the page
        # itself does not say `noai` — or the D3 society override lifts that
        # opt-out, which its `sources` row then records. Checked per page.
        ai_pages = []
        for item in [*fetched, *documents]:
            reading = ai_reading(self.client, item.page, site_purpose)
            if reading == "refused":
                continue
            if reading == "override":
                _note_access(buckets.by_url[item.url], AI_OVERRIDE_NOTE)
            ai_pages.append(item)
        if not ai_pages or ai_pages[0] is not home:
            result.stats.llm_skipped_robots += 1
            result.notes.append(
                f"{target.key}: robots.txt keeps AI agents out — read without the LLM"
            )
            return
        if len(ai_pages) < len(fetched) + len(documents):
            result.notes.append(
                f"{target.key}: {len(fetched) + len(documents) - len(ai_pages)} page(s) keep "
                "AI out — read without the LLM"
            )
        extra = [DOCUMENT_CONTEXT] if any(is_document(item.kind) for item in ai_pages) else []
        self._llm(target, ai_pages, buckets, found, result, extra_context=extra)

    def _documents(
        self,
        target: Target,
        fetched: list[Fetched],
        buckets: SiteRecords,
        result: TargetResult,
        also: tuple[str, ...],
        purpose: FetchPurpose,
        pdf_pages: Iterable[Fetched] = (),
    ) -> list[Fetched]:
        """The society's own documents (`websites.documents`): a page chosen
        as a page that answered with a PDF, then the PDFs its pages read
        link, in the site's scope, at most two and one per kind, fetched
        like its pages (robots, the D3 override, the cache) and read when
        they have a text layer within the size caps. Each gets a record of
        its own, marked ``internal["document"]`` (its kind), so a later run
        that no longer reads it retracts its readings (`restate_readings`)."""
        out: list[Fetched] = []
        home = fetched[0].url
        read_at = when(fetched[0].result)
        links: list[DocumentLink] = [
            link for page in pdf_pages if (link := page_document(page, home)) is not None
        ]
        links += choose_documents(fetched, home, read_at, also=also)
        kinds: set[str] = set()
        for link in links:
            if link.kind in kinds or len(kinds) >= MAX_DOCUMENTS:
                continue
            document, skipped = read_document(
                self.client, link, purpose, home, also=also, fresh_for=FRESH_FOR
            )
            if document is None:
                result.notes.append(f"{target.key}: document {link.url} not read ({skipped})")
                continue
            if document.url in buckets.by_url:
                continue  # the same file under another link
            kinds.add(link.kind)
            kind = document_kind(document.kind)
            buckets.page(document).internal["document"] = kind
            out.append(document)
            result.documents[document.url] = kind
            assert document.page is not None
            if document_dated(
                document.url, document.page.text, read_at, kind=kind, words=document.words
            ):
                result.dated_documents.add(document.url)
            result.stats.documents += 1
        return out

    def _failing_since(self, url: str) -> datetime | None:
        """When the client's cache says `url` began failing (None if unknown)."""
        failing_since = getattr(self.client, "failing_since", None)
        return failing_since(url) if callable(failing_since) else None

    def _read_pages(
        self,
        chosen: Iterable[tuple[str, str]],
        fetched: list[Fetched],
        buckets: SiteRecords,
        unread: set[str],
        pdf_pages: list[Fetched] | None = None,
    ) -> None:
        """Fetch the `chosen` pages (kind, URL); a page that loads and may be
        indexed is read, one that does not load is noted as `unread` (one
        that is a PDF of a document's kind goes to `pdf_pages`). A page
        that answers 404 is asked for once more with its trailing slash
        toggled (``/Events`` → ``/Events/``): discovery compares URLs without
        it, and some servers serve only one spelling."""
        for kind, url in chosen:
            other = _fetch(self.client, kind, url, renderer=self.renderer)
            if other.page is None and other.result.status == 404:
                retry = _fetch(self.client, kind, _toggle_slash(url), renderer=self.renderer)
                if retry.page is not None:
                    other = retry
            if other.page is not None and not ({"noindex", "none"} & other.page.robots):
                fetched.append(other)
                buckets.page(other)
            elif other.page is None:
                unread.add(kind)
                if pdf_pages is not None and page_document(other, url) is not None:
                    pdf_pages.append(other)

    @staticmethod
    def _stated_url_record(target: Target, home: Fetched, buckets: SiteRecords) -> str:
        """The record for the website as the register states it (which may
        redirect elsewhere), for readings about that URL itself."""
        assert target.website is not None
        stated = Fetched(home.kind, replace(home.result, final_url=target.website))
        buckets.page(stated)
        return stated.url

    @staticmethod
    def _mentions(target: Target, page: Page) -> bool:
        """Whether the page is about this organisation at all: one of its
        distinctive words (or its acronym) in the title, text or URL. A
        parked or for-sale domain never is."""
        if _PARKED.search(page.text[:5_000]):
            return False
        words = target.words
        haystack = set(tokens(f"{page.title} {page.text[:20_000]} {page.url}"))
        if words & haystack:
            return True
        # "Builder" / "Build", "Robotics" / "Robots": a word less its last
        # three letters, never shorter than five.
        stems = {word[: max(5, len(word) - 3)] for word in words if len(word) >= 5}
        if any(token.startswith(stem) for token in haystack for stem in stems):
            return True
        url = page.url.lower()
        if any(word in url for word in words if len(word) >= 3):
            return True
        return _names_in_full(target, f"{page.title}\n{page.text[:20_000]}", url)

    def _logo(self, candidates: list[str]) -> str | None:
        """The first of `candidates` (best first, at most `MAX_LOGO_PROBES`)
        that is a raster image the files route stores."""
        for url in candidates[:MAX_LOGO_PROBES]:
            if probe_image(self.client, url, SOCIETY) and self._big_enough(url):
                return url
        return None

    def _big_enough(self, url: str) -> bool:
        """At least `MIN_LOGO_PIXELS` on its shorter side: a favicon-sized
        image is no logo to show. Read back from the cache `probe_image` filled."""
        try:
            result = self.client.fetch(url, fresh_for=IMAGE_CACHE_TTL, purpose=SOCIETY)
            with Image.open(BytesIO(result.content or b"")) as image:
                return min(image.size) >= MIN_LOGO_PIXELS
        except (OSError, ValueError, Image.DecompressionBombError):
            return False

    # -- deterministic ------------------------------------------------------------------------

    def _deterministic(
        self,
        target: Target,
        fetched: list[Fetched],
        buckets: SiteRecords,
        home_record: Observation,
        *,
        unread: set[str] | frozenset[str] = frozenset(),
    ) -> set[str]:
        """Socials, chat channels, contact form, logo, emails, feeds, mailing
        list, join / termcard links. Returns
        the fields found. `unread`: kinds of page chosen but not fetched."""
        found: set[str] = set()
        pages = [f for f in fetched if f.page is not None]
        # A "website" that is a page of a bigger site (a club's page on its
        # parent club's or the RAF's site): the header, navigation and footer
        # belong to that site, so only the page's own content counts.
        # A free site builder's root (``<user>.wixsite.com/<site>``, an SRCF
        # society host) is one owner's whole site, not a page of another's.
        # On github.io or notion.site only when the host or repository is
        # named after the society (a person's or a college's otherwise).
        sub_page = _sub_page(fetched[0].url, target)

        # Socials: links and JSON-LD sameAs, one choice per platform.
        # Candidates are counted per account however a page wrote the link
        # (`social_key`); the first spelling seen is the one stored.
        candidates: dict[str, Counter] = defaultdict(Counter)
        first_seen: dict[str, str] = {}
        socials: dict[str, dict[str, str]] = {}
        # On a host that is not named after the society (a gym's or a
        # parent club's site), an account counts only when it is named after
        # the society: the host's own accounts sit in its pages' content too.
        foreign_host = _foreign_host(fetched[0].url, target)
        for item in pages:
            assert item.page is not None
            urls = [link.url for link in item.page.links if not sub_page or link.region == "main"]
            urls += _same_as(item.page.structured)
            for url in urls:
                social = social_link(url)
                if social is None or account_of(social) in NOT_SOCIETY_HANDLES:
                    continue
                if foreign_host and not _named_after(account_of(social), target):
                    continue
                key = social_key(social)
                candidates[social["platform"]][key] += (
                    2 if url in _same_as(item.page.structured) else 1
                )
                socials.setdefault(key, social)
                first_seen.setdefault(key, item.url)
        chosen: list[dict[str, str]] = []
        for platform, counts in candidates.items():
            on_home = {key for key, page in first_seen.items() if page == fetched[0].url}
            pick = _pick_social(platform, counts, socials, target, on_home=on_home)
            if pick is not None:
                chosen.append(pick)
        by_page: dict[str, list[dict[str, str]]] = defaultdict(list)
        for social in sorted(chosen, key=lambda s: (s["platform"], s["url"])):
            by_page[first_seen[social_key(social)]].append(social)
        for url, values in by_page.items():
            buckets.add(
                url,
                parser_field("socials", values, extractor=f"{PARSER}.socials", evidence=EVIDENCE),
            )
            found.add("socials")
        instagram = next((s for s in chosen if s["platform"] == "instagram"), None)
        if instagram and not target.instagram:
            home_record.internal["instagram_handle"] = instagram["handle"].lower()

        # Chat channels: invite links on the society's own pages. Only the
        # platform is kept, never the invite (data-model `chatChannels`). On a
        # host that is not named after the society an invite names nobody, so
        # it could be the host's own. A college's student union lists its
        # societies' and residents' chats, so none is read off its site.
        if chats_readable(fetched[0].url, target):
            chats: dict[str, str] = {}
            for item in pages:
                assert item.page is not None
                for link in item.page.links:
                    if sub_page and link.region != "main":
                        continue
                    platform = chat_invite(link.url) or chat_anchor(
                        link.url, link.text, same_site=in_scope(link.url, fetched[0].url)
                    )
                    if platform is not None:
                        chats.setdefault(platform, item.url)
            chat_pages: dict[str, list[dict[str, str]]] = defaultdict(list)
            for platform in sorted(chats):
                chat_pages[chats[platform]].append({"platform": platform})
            for url, values in chat_pages.items():
                buckets.add(
                    url,
                    parser_field(
                        "chatChannels", values, extractor=f"{PARSER}.chat", evidence=EVIDENCE
                    ),
                )
                found.add("chatChannels")

        # A contact form: the contact page's message form or embedded form, a
        # one-page site's form beside "contact", or a form link that says so.
        # On a host not named after the society the form is the host's.
        contact_form = None if foreign_host else _contact_form(pages, sub_page=sub_page)
        if contact_form is not None:
            value, at = contact_form
            buckets.add(
                at,
                parser_field(
                    "contactFormUrl", value, extractor=f"{PARSER}.contact_form", evidence=EVIDENCE
                ),
            )
            found.add("contactFormUrl")

        # The logo: an image the home page marks as its own, stored as our
        # copy at load (`media`), so only one that probes as a raster image.
        # A sub-page's header logo is its host's.
        if not sub_page and pages and pages[0].page is not None:
            logo = self._logo(pages[0].page.logo_candidates)
            if logo is not None:
                buckets.add(
                    pages[0].url,
                    parser_field(
                        "logo", {"sourceUrl": logo}, extractor=f"{PARSER}.logo", evidence=EVIDENCE
                    ),
                )
                found.add("logo")

        # Emails: role addresses per page, one general address per site.
        site_host = host_of(fetched[0].url)
        college_site = is_cam_main_site(fetched[0].url)
        marks = body_marks(target)
        # On a body's sub-site of a college host (gp.pem.cam.ac.uk) the
        # sub-site's label is the body's own mark: gp-pres@pem.cam.ac.uk.
        label = sub_site_label(site_host)
        own_words = target.words | {label} if label else target.words
        general: list[tuple[int, str, str]] = []
        roles_by_page: dict[str, list[dict[str, str]]] = defaultdict(list)
        seen_roles: set[tuple[str, str]] = set()
        for item in pages:
            assert item.page is not None
            emails = list(item.page.main_emails if sub_page else item.page.emails)
            emails += [e for e in _structured_emails(item.page.structured) if e not in emails]
            attributed = set(item.page.attributed_emails)
            for email in emails:
                # A name-shaped address stays unattributed, whatever the
                # page calls it: it is a person's, not the society's.
                said = email.lower() in attributed and not name_shaped(email, own_words)
                reading = classify_email(email, own_words, labelled=said, site_host=site_host)
                address = reading.address.lower()
                if reading.kind == "role" and reading.role:
                    if marks and not _carries_mark(address, marks, target, site_host):
                        continue  # the college's officers, or the other body's
                    if (reading.role, address) not in seen_roles:
                        seen_roles.add((reading.role, address))
                        roles_by_page[item.url].append({"role": reading.role, "email": address})
                elif reading.kind == "general" and item.kind in GENERAL_EMAIL_PAGES:
                    # Never from a committee or staff directory, and on a
                    # college's own site only an address with the body's name
                    # (its footer's enquiries@ is the college's).
                    if college_site and not (said or _named_for(address, target)):
                        continue
                    domain = address.split("@", 1)[1]
                    rank = 0 if domain.endswith(site_host) or site_host.endswith(domain) else 1
                    general.append((rank, address, item.url))
        for url, values in roles_by_page.items():
            buckets.add(
                url,
                parser_field("roleEmails", values, extractor=f"{PARSER}.mailto", evidence=EVIDENCE),
            )
            found.add("roleEmails")
        if general:
            _rank, email, url = min(general, key=lambda g: (g[0], g[2] != fetched[0].url))
            buckets.add(
                url, parser_field("email", email, extractor=f"{PARSER}.mailto", evidence=EVIDENCE)
            )
            found.add("email")

        # Feeds, mailing lists, join and termcard links.
        feeds: dict[str, list[str]] = defaultdict(list)
        read_on = london_date(when(fetched[0].result))
        for item in pages:
            assert item.page is not None
            # A calendar the page embeds (an <iframe>) is as much its own as
            # one it links, on a society's own site. A sub-page of a bigger
            # site (a JCR's societies roster) embeds the site's calendar, not
            # the society's, and only its main content's links are read.
            for frame in () if sub_page else item.page.embedded_forms:
                feed = feed_of(frame)
                if feed and feed.value not in feeds[feed.kind]:
                    feeds[feed.kind].append(feed.value)
            for link in item.page.links:
                feed = None if sub_page and link.region != "main" else feed_of(link.url)
                if feed and feed.value not in feeds[feed.kind]:
                    feeds[feed.kind].append(feed.value)
                if "joinUrl" not in found and is_join_link(link.url, link.text):
                    buckets.add(
                        item.url,
                        parser_field(
                            "joinUrl", link.url, extractor=f"{PARSER}.join_link", evidence=EVIDENCE
                        ),
                    )
                    found.add("joinUrl")
                if (
                    "termcardUrl" not in found
                    and is_termcard_link(link.url, link.text)
                    and stale_reason(f"{link.text} {link.url}", read_on) is None
                    and current_term_named(f"{link.text} {link.url}", read_on) is not False
                ):
                    buckets.add(
                        item.url,
                        parser_field(
                            "termcardUrl",
                            link.url,
                            extractor=f"{PARSER}.termcard_link",
                            evidence=EVIDENCE,
                        ),
                    )
                    found.add("termcardUrl")
        if "joinUrl" not in found and (join := _own_join_page(pages, target, sub_page)):
            # No join form or SU shop link: a page of the site itself that a
            # link asks the reader to join by ("Join KCBC today").
            buckets.add(
                join[1],
                parser_field(
                    "joinUrl", join[0], extractor=f"{PARSER}.join_page", evidence=EVIDENCE
                ),
            )
            found.add("joinUrl")
        if "termcardUrl" not in found:
            termcard = _termcard_on_pages(pages, read_on, lambda url: not _sub_page(url, target))
            if termcard is not None:
                buckets.add(
                    termcard.at,
                    parser_field(
                        "termcardUrl",
                        termcard.url,
                        extractor=f"{PARSER}.{termcard.rule}",
                        evidence=EVIDENCE,
                        inferred=termcard.inferred,
                    ),
                )
                found.add("termcardUrl")
        listing = self._mailing_list(
            target,
            pages,
            sub_page=sub_page,
            # A Wix or SRCF sub-page named by the society's initials
            # (cambridgecubiss.wixsite.com/cubiss) is its own site.
            foreign_host=foreign_host and not _list_named(host_of(fetched[0].url), target),
        )
        if listing is not None:
            buckets.add(
                listing.page_url,
                parser_field(
                    "mailingList",
                    listing.value,
                    extractor=f"{PARSER}.{listing.method}",
                    evidence=EVIDENCE,
                ),
            )
            found.add("mailingList")
            if listing.sympa:
                home_record.internal["sympa_list"] = listing.sympa
        for kind, values in feeds.items():
            # A Camdram link on a site may be a co-production's company; the
            # Camdram harvester owns the society's own slug.
            if kind != "camdram_slug":
                home_record.internal[kind] = values

        # A sponsors page means the group looks for sponsorship (broker, private).
        sponsor_page = next((f for f in fetched if f.kind == "sponsors"), None)
        if sponsor_page is not None:
            title = sponsor_page.page.title if sponsor_page.page else ""
            buckets.by_url[sponsor_page.url].broker.setdefault("needs", []).append(
                {
                    "item": "sponsorship",
                    "evidence_quote": f"sponsors page: {title or sponsor_page.url}"[:200],
                    "method": "parser",
                }
            )

        # What the pages read do not give. Addresses the site hides (Cloudflare
        # email protection, never decoded) are `access_restricted`, not absent;
        # with its contact page unread the site was not fully read, so no
        # claim about its addresses is made at all.
        hidden = any(item.page.obfuscated_emails > 0 for item in pages if item.page)
        for name in ("email", "roleEmails", "socials"):
            if name in found:
                continue
            reason = "not_found"
            if name in ("email", "roleEmails"):
                if "contact" in unread:
                    continue
                if hidden:
                    reason = "access_restricted"
            buckets.add(
                fetched[0].url,
                missing_field(name, reason, extractor=f"{PARSER}.{name}", evidence=EVIDENCE),
            )
        return found

    # -- the mailing list ----------------------------------------------------------------------

    def _public_lists(self) -> frozenset[str] | None:
        """The names of the public ``soc-`` lists on the University's Sympa
        search (source-research §20; `sources.sympa`), fetched at most once a
        run and only when a page names a list; None when unreadable."""
        with self._sympa_lock:
            if not self._sympa_read:
                self._sympa_read = True
                try:
                    lists = fetch_soc_lists(self.client)
                except Exception as error:  # unreadable today: no list is confirmed
                    logger.info("public Sympa lists not read: %s", error)
                else:
                    self._sympa_names = frozenset(item.name for item in lists if item.public)
            return self._sympa_names

    def _listed(self, name: str) -> bool:
        names = self._public_lists()
        return names is not None and name.lower() in names

    def _mailing_list(
        self, target: Target, pages: list[Fetched], *, sub_page: bool, foreign_host: bool
    ) -> MailingListReading | None:
        """The society's mailing-list sign-up, best evidence first (each in
        page order, the home page first):

        0. a list or newsletter host's sign-up link (`mailing_list_of`): Sympa,
           Mailchimp, Google Groups, a newsletter service; an old
           ``lists.cam.ac.uk/mailman/listinfo/<list>`` link only when the
           public Sympa search lists that name, with the search's own link;
        1. a list page on a host anyone's lists live on (SRCF Mailman,
           Substack…), when the anchor or its sentence says mailing list or
           the list is named after the society (`shared_list_host`);
        2. a hosted form the anchor (or the sentence of a "here" anchor) calls
           a mailing-list sign-up (`mailing_list_form`), or a Ghost site's
           ``#/portal`` sign-up;
        3. a sign-up form on one of the society's pages (`Page.signup_forms`):
           the page holding it is the sign-up URL, never the form's endpoint
           (a hosted form embedded under mailing-list words is its own URL);
        4. a public Sympa list named in a page's text (``soc-…``), listed by
           the search and named after the society: its list and the search's
           link, never its address.

        A list for members or seniors only (`members_only`) ranks
        `MEMBERS_RANK`, below all of these. Between equal ranks a link the
        page gives beats a URL built from a list name. On a site that is a
        page of somebody else's, only the page's own content counts, and on
        a host not named after the society a list link counts only when its
        list, host or path slug is (`_list_names`), and nothing of 2–4 (its
        forms are the host's)."""
        best: MailingListReading | None = None

        def offer(reading: MailingListReading) -> None:
            nonlocal best
            if best is None or reading.key() < best.key():
                best = reading

        site_host = host_of(pages[0].url) if pages else ""
        for item in pages:
            assert item.page is not None
            for link in item.page.links:
                listing = mailing_list_of(link.url)
                own = not sub_page or link.region == "main"
                if not own:
                    continue  # the host's header, footer or sidebar
                if listing is not None:
                    value, sympa = listing
                    name = sympa or list_name_of(link.url)
                    if foreign_host and not any(
                        _list_named(part, target) for part in _list_names(link.url, name)
                    ):
                        continue  # the host's own list
                    members = members_only(name, link.text, link.context)
                    if "signupUrl" not in value:
                        # An old Mailman page of a University list: the
                        # search's link, below a list link the page gives.
                        if sympa and self._listed(sympa):
                            value = {"platform": "sympa", "signupUrl": info_url(sympa)}
                            rank = MEMBERS_RANK if members else 0
                            offer(
                                MailingListReading(
                                    rank, value, item.url, "mailing_list", sympa, linked=False
                                )
                            )
                        continue
                    if not shared_list_host(link.url):
                        rank = MEMBERS_RANK if members else 0
                        offer(MailingListReading(rank, value, item.url, "mailing_list", sympa))
                        continue
                    if says_mailing_list(link.text, link.context, link.url) or _list_named(
                        list_name_of(link.url), target
                    ):
                        rank = MEMBERS_RANK if members else 1
                        offer(MailingListReading(rank, value, item.url, "mailing_list", None))
                    continue
                if foreign_host:
                    continue
                form = mailing_list_form(
                    link.url,
                    link.text,
                    link.context,
                    page=f"{item.page.title} {urlsplit(item.url).path}",
                )
                if form is not None:
                    offer(MailingListReading(2, form, item.url, "mailing_list_form", None))
                    continue
                portal = ghost_portal_signup(link.url, link.text, site_host)
                if portal is not None:
                    offer(MailingListReading(2, portal, item.url, "ghost_portal", None))
        if best is not None and best.rank <= 2:
            return best
        if foreign_host:
            return best
        for item in pages:
            assert item.page is not None
            for form in item.page.signup_forms:
                if sub_page and form.region != "main":
                    continue
                if form.action and is_form_service(form.action):
                    value = {"platform": "other", "signupUrl": form.action.split("#", 1)[0]}
                    offer(MailingListReading(3, value, item.url, "signup_form", None))
                    break
                listing = mailing_list_of(form.action) if form.action else None
                if listing is not None and listing[0].get("platform") == "sympa":
                    value, sympa = listing
                    if "signupUrl" not in value:
                        if not (sympa and self._listed(sympa)):
                            continue
                        value = {"platform": "sympa", "signupUrl": info_url(sympa)}
                    offer(MailingListReading(3, value, item.url, "signup_form", sympa))
                    break
                if listing is not None:
                    platform = listing[0].get("platform", "other")
                else:
                    platform = "mailchimp" if form.mailchimp else "other"
                value = {"platform": platform, "signupUrl": without_tracking(item.url)}
                offer(MailingListReading(3, value, item.url, "signup_form", None))
                break
            if best is not None and best.rank <= 3:
                return best
        for item in pages:
            assert item.page is not None
            for name in dict.fromkeys(_SYMPA_NAME.findall(item.page.text.lower())):
                society = name.split("-")[1] if name.count("-") else ""
                if not is_public_name(name) or not _list_named(society, target):
                    continue
                if self._listed(name):
                    value = {"platform": "sympa", "signupUrl": info_url(name)}
                    return MailingListReading(4, value, item.url, "sympa_name", name)
        return best

    # -- the LLM ---------------------------------------------------------------------------------

    def _llm(
        self,
        target: Target,
        fetched: list[Fetched],
        buckets: SiteRecords,
        found: set[str],
        result: TargetResult,
        *,
        extra_context: Sequence[str] = (),
    ) -> bool:
        """The model's reading of `fetched` mapped onto their records;
        whether it was (False: the call failed or the pages are not about
        the organisation). `extra_context` is added to the organisation's
        context lines (`SU_PAGE_CONTEXT` for the SU text)."""
        assert self.llm is not None
        pages = [f for f in fetched if f.page is not None]
        prompt_pages = [PromptPage(f.kind, f.url, f.page.text) for f in pages if f.page]
        links = _prompt_links(pages)
        context = [*_context(target), *extra_context]
        prompt = render_prompt(
            name=target.name,
            context=context,
            pages=prompt_pages,
            links=[(link.text, link.url) for link in links],
            su_category=target.su_category,
            sporty=is_sporty(target),
        )
        try:
            call = extract_org(self.llm, prompt, cache_dir=self.cache_dir)
        except Exception as error:  # validation failure or transport exhaustion
            result.stats.llm_failed += 1
            result.notes.append(f"{target.key}: LLM extraction failed ({type(error).__name__})")
            return False
        if call.cached:
            result.stats.llm_cached += 1
        else:
            result.stats.llm_calls += 1
            result.stats.llm_seconds += call.seconds
        extraction = call.extraction
        if not extraction.is_about_organisation:
            # Then nothing read off these pages is about the organisation
            # either: keep only the site's health.
            for record in buckets.records:
                record.fields = []
                record.broker = {}
                record.relationships = []
                record.internal = {
                    k: v for k, v in record.internal.items() if k == "website_health"
                }
            result.stats.not_about += 1
            result.notes.append(
                f"{target.key}: the LLM says {fetched[0].url} is not this organisation's site"
            )
            return False
        mapper = ExtractionMapper(
            target,
            pages,
            buckets,
            call,
            found,
            links,
            result,
            sporty=is_sporty(target),
            chats=chats_readable(pages[0].url, target),
            body_chats=body_chats_readable(pages[0].url, target),
        )
        mapper.map(extraction)
        if call.digest:
            # Which reply this reading is (`carry_forward`: a cached replay
            # of the reply that left a judgement out is no second miss).
            for record in buckets.records:
                record.internal[REPLY] = call.digest
        result.page_texts.update(mapper.texts)
        return True

    # -- Linktree ------------------------------------------------------------------------------

    def _linktree(self, target: Target, result: TargetResult) -> None:
        assert target.linktree is not None
        buckets = SiteRecords(target, "linktree")
        fetched = _fetch(self.client, "linktree", target.linktree, SOCIETY)
        record = buckets.page(fetched)
        result.linktree = buckets.records
        if fetched.result.outcome == "disallowed_by_robots":
            result.stats.disallowed += 1
            result.notes.append(f"{target.key}: robots.txt disallows {target.linktree}")
            return
        if fetched.page is None or not fetched.result.ok:
            result.stats.unreachable += 1
            status = fetched.result.status or ""
            result.notes.append(
                f"{target.key}: {target.linktree} → {fetched.result.outcome} {status}".rstrip()
            )
            return
        links = linktree_links(fetched.result.text)
        socials = {}
        for link in links:
            social = social_link(link.url)
            if social and social["platform"] != "linktree":
                socials.setdefault(social_key(social), social)
        if socials:
            buckets.add(
                fetched.url,
                parser_field(
                    "socials", list(socials.values()), extractor="linktree.links", evidence=EVIDENCE
                ),
            )
        chats = sorted({p for p in (chat_invite(link.url) for link in links) if p is not None})
        if chats:
            buckets.add(
                fetched.url,
                parser_field(
                    "chatChannels",
                    [{"platform": p} for p in chats],
                    extractor="linktree.chat",
                    evidence=EVIDENCE,
                ),
            )
        form = next((link.url for link in links if is_contact_form_link(link.url, link.text)), None)
        if form is not None:
            buckets.add(
                fetched.url,
                parser_field(
                    "contactFormUrl", form, extractor="linktree.contact_form", evidence=EVIDENCE
                ),
            )
        feeds: dict[str, list[str]] = defaultdict(list)
        #: The best mailing-list sign-up: a list host's link, else a form
        #: the anchor calls a mailing-list sign-up.
        mailing: tuple[int, dict[str, str]] | None = None
        for link in links:
            feed = feed_of(link.url)
            if feed and feed.kind != "camdram_slug" and feed.value not in feeds[feed.kind]:
                feeds[feed.kind].append(feed.value)
            listing = mailing_list_of(link.url)
            if listing is not None and "signupUrl" not in listing[0]:
                # An old University Mailman page: kept as its Sympa list when
                # the public search lists it (`_mailing_list`).
                name = listing[1]
                listing = (
                    ({"platform": "sympa", "signupUrl": info_url(name)}, name)
                    if name and self._listed(name)
                    else None
                )
            if (
                listing is not None
                and shared_list_host(link.url)
                and not says_mailing_list(link.text)
                and not _list_named(list_name_of(link.url), target)
            ):
                listing = None
            form = None if listing else mailing_list_form(link.url, link.text)
            if listing is not None or form is not None:
                value = listing[0] if listing is not None else form
                rank = 0 if listing is not None else 1
                if listing is not None and members_only(
                    listing[1] or list_name_of(link.url), link.text
                ):
                    rank = 2  # a members' list, below a public sign-up
                if mailing is None or rank < mailing[0]:
                    mailing = (rank, value)
            if is_join_link(link.url, link.text):
                buckets.add(
                    fetched.url,
                    parser_field(
                        "joinUrl", link.url, extractor="linktree.links", evidence=EVIDENCE
                    ),
                )
            if re.search(r"\b(website|homepage|our site)\b", link.text, re.I) and not social_link(
                link.url
            ):
                buckets.add(
                    fetched.url,
                    parser_field(
                        "website", link.url, extractor="linktree.website_link", evidence=EVIDENCE
                    ),
                )
        if mailing is not None:
            buckets.add(
                fetched.url,
                parser_field(
                    "mailingList", mailing[1], extractor="linktree.links", evidence=EVIDENCE
                ),
            )
        record.internal.update(feeds)
        result.stats.pages += 1


# --- mapping the LLM's answer onto pages -------------------------------------------------------


# --- helpers -----------------------------------------------------------------------------------


#: Hosts that no longer resolve, by the host that still answers for them.
#: ``srcf.ucam.org`` (SRCF's old name) has no address any more; its ``www.``
#: name still redirects ``/<society>/`` to the society's site, as SRCF set it
#: up (checked 2026-12-04: ``/curiding`` → curiding.soc.srcf.net, ``/ebc/`` →
#: emmabc.org). The redirect's target gets every check a stated site gets.
_RENAMED_HOSTS = {"srcf.ucam.org": "www.srcf.ucam.org"}

#: The order pages are searched for a term card: a term card page, an events
#: page, the home page, then the others.
_TERMCARD_KINDS = {"termcard": 0, "events": 1, "home": 2}
#: Pages whose own text may be the term's programme (`term_listing`).
_LISTING_KINDS = frozenset(_TERMCARD_KINDS)
#: A card a page calls a term card (else a term and a schedule word chose it).
_TERM_CARD_WORDS = re.compile(r"term[\s_-]?cards?|termcards?", re.I)
#: A path of past events or old posts: never this term's listing.
_PAST_PATH = re.compile(
    r"(?<![a-z])(?:past|previous|archives?|old|tags?|category|history|event-?history)(?![a-z])",
    re.I,
)
#: One post or one event's page (``/blog/<slug>``, ``/posts/<slug>``,
#: ``/event/<slug>``): a link to a listing that redirects there is no listing.
_POST_PATH = re.compile(r"/(?:blog|posts?|news|articles?|event)/[^/]+/?$", re.I)
#: A page about something other than the programme: joining, sponsors,
#: training ("/membership/", "/supporters-affiliates/", "/training/").
_OTHER_PATH = re.compile(
    r"(?<![a-z])(?:membership|join|sponsors?|sponsorship|supporters?|affiliates?|partners?|"
    r"training|apply|applications?|shop|store)(?![a-z])",
    re.I,
)


#: Words of a listing's own slug ("key-dates-2026-27", "upcoming-ents").
_LISTING_SLUG = re.compile(
    r"(?<![a-z])(?:dates|events?|ents|calendar|fixtures|programme|term-?card|whats-on|diary|"
    r"schedule|seminars?)(?![a-z])",
    re.I,
)


def _listing_path(url: str) -> bool:
    """Whether a page's path can be a listing: never past events or old posts
    (`_PAST_PATH`), never a page about joining, sponsors, training or a shop
    (`_OTHER_PATH`), never one post or event, whose last segment is a slug of
    four or more words ("guide-to-blind-wine-tasting-3") that names no
    listing."""
    path = urlsplit(url).path
    if _PAST_PATH.search(path) or _OTHER_PATH.search(path):
        return False
    last = unquote(path.rstrip("/").rsplit("/", 1)[-1])
    return len(re.split(r"[-_]+", last)) < 4 or bool(_LISTING_SLUG.search(last))


@dataclass(frozen=True)
class TermcardHit:
    """Where a society publishes this term's programme on its own pages."""

    url: str
    #: The page the value was read on.
    at: str
    #: `termcard_file`, `termcard_page` or `termcard_listing`.
    rule: str
    inferred: bool


def _termcard_on_pages(
    pages: list[Fetched], today: date, site_root: Callable[[str], bool] = is_site_root
) -> TermcardHit | None:
    """This term's programme on the pages read, after the "term card" links
    (source-research §21): first a term card file a page shows or links
    (`termcards.term_card_files`: the file), then a page whose heading
    announces its term card as text (`termcards.term_card_heading`), then a
    term card, events or home page that lists this term's dated programme
    (`term_listing.is_term_listing`: the page, inferred). Only the current or
    a coming term's, never an archive or a past year's, nor one post a link
    redirected to. `site_root`: whether a home page is a whole site's root
    (`_sub_page`'s predicate), which then needs the home page's stricter
    rules."""
    ordered = sorted(pages, key=lambda item: _TERMCARD_KINDS.get(item.kind, 3))
    for item in ordered:
        files = term_card_files(item.result.text, item.url, today)
        if files:
            card = files[0]
            named = bool(_TERM_CARD_WORDS.search(f"{card.words} {card.url} {card.heading}"))
            return TermcardHit(original_url(card.url), item.url, "termcard_file", not named)
    for item in ordered:
        assert item.page is not None
        if term_card_heading(item.page.text, today) is not None:
            return TermcardHit(item.url, item.url, "termcard_page", False)
    for item in ordered:
        assert item.page is not None
        # A line naming this term's programme ("Events for 2026-27") is the
        # page's own on a page about something else too (a membership page
        # that lists them), never on a past or archive page or one post.
        path = urlsplit(item.url).path
        if (
            item.kind != "home"
            and not _POST_PATH.search(path)
            and not _PAST_PATH.search(path)
            and page_dating(item.page.text, today).stale is None
            and programme_line(item.page.text, today) is not None
        ):
            return TermcardHit(item.url, item.url, "termcard_listing", True)
        if item.kind not in _LISTING_KINDS or not _listing_path(item.url):
            continue
        redirected = item.result.final_url and item.result.final_url != item.result.url
        if redirected and _POST_PATH.search(urlsplit(item.url).path):
            continue
        # A "website" that is one page of a bigger site (a faculty's page for
        # its society) is that society's own page, not a home page of news; a
        # free builder's root (``<user>.wixsite.com/<site>``) is a home page.
        home = item.kind == "home" and site_root(item.url)
        if is_term_listing(item.page.text, today, home=home):
            return TermcardHit(item.url, item.url, "termcard_listing", True)
    return None


def _clean_url(url: str) -> str:
    """A stated website without click-tracking parameters (and with ``&amp;``
    decoded, as some directories leave it), on a host that still answers
    (`_RENAMED_HOSTS`)."""
    parts = urlsplit(html_unescape(url.strip()))
    query = "&".join(
        pair for pair in parts.query.split("&") if pair and not _TRACKING.match(_param_name(pair))
    )
    netloc = parts.netloc
    host = netloc.lower()
    if host in _RENAMED_HOSTS:
        netloc = _RENAMED_HOSTS[host]
    return urlunsplit((parts.scheme, netloc, parts.path, query, ""))


def _param_name(pair: str) -> str:
    """A query pair's name as written, without the stray ``%20`` / ``amp;``
    a pasted link carries (``?%20utm_source=ig&%20amp;fbclid=…``)."""
    return re.sub(r"^\s*(amp;)?", "", unquote(pair.split("=", 1)[0]))


def _dead_reason(result: FetchResult) -> str | None:
    """The `missingReason` a stated website earns when its home page does not
    answer: 404/410 `not_found`, a login wall or 401/403 `access_restricted`,
    no connection (robots.txt included) or a server error `unreachable`. None
    for anything that is not a verdict on the site (a robots.txt rule, an odd
    4xx)."""
    if result.outcome in ("not_found", "access_restricted"):
        return result.outcome
    if result.outcome == "unreachable":
        return "unreachable"
    if result.outcome == "disallowed_by_robots" and "unreachable" in (result.detail or ""):
        # robots.txt itself could not be fetched: the host does not answer.
        return "unreachable"
    if result.outcome == "http_error" and (result.status or 0) >= 500:
        return "unreachable"
    return None


#: A retried status that outlasted the retries ("HTTP 503"), or a 5xx.
_SERVER_ERROR = re.compile(r"\bHTTP (5\d\d|429)\b|\banswered (5\d\d|429)\b")
#: Transport failures that say nothing lasting about the site.
_PASSING_TRANSPORT = re.compile(
    r"timeout|timed out|connection reset|remoteprotocolerror|server disconnected", re.I
)


def _server_error(result: FetchResult) -> int | None:
    """The 5xx (or 429) a failed fetch ended on, also when the retries ran out
    and the client recorded it as ``unreachable`` ("HTTP 500")."""
    if result.outcome == "http_error" and (result.status or 0) >= 500:
        return result.status
    match = _SERVER_ERROR.search(result.detail or "")
    if match and result.outcome in ("unreachable", "disallowed_by_robots"):
        return int(match.group(1) or match.group(2))
    return None


def _transient(result: FetchResult) -> bool:
    """Whether a failed fetch may pass by itself: a server error, rate limit,
    timeout or dropped connection (of the page or of its robots.txt). A name
    that does not resolve, a refused connection, a 404 or a login wall are
    verdicts on the site and are not."""
    if _server_error(result) is not None:
        return True
    if result.outcome == "unreachable" or (
        result.outcome == "disallowed_by_robots" and "unreachable" in (result.detail or "")
    ):
        return bool(_PASSING_TRANSPORT.search(result.detail or ""))
    return False


def _host_outage(results: list[TargetResult]) -> None:
    """Sites of one host group failing transiently together are the shared
    host's outage: their dead-site claims are lifted. Together means at least
    `HOST_OUTAGE_SITES` of them and at least as many as the group's sites
    that answered in the same run, so a few sites broken for good on a big
    shared host (``*.soc.srcf.net``) do not excuse each other while the rest
    of it answers."""
    failing = [result for result in results if result.transient_failure]
    answered = sum(1 for result in results if result.home_answered)
    if len(failing) < HOST_OUTAGE_SITES or len(failing) < answered:
        return
    for result in failing:
        for record, claim in result.lasting_failures:
            if claim in record.fields:
                record.fields.remove(claim)
        if result.lasting_failures:
            result.notes.append(
                f"{result.target.key}: {len(failing)} sites of its host fail — "
                "a host outage, not recorded dead"
            )
        result.lasting_failures = []


def _toggle_slash(url: str) -> str:
    """`url` with its path's trailing slash added, or removed."""
    parts = urlsplit(url)
    path = parts.path or "/"
    path = path.rstrip("/") if path.endswith("/") and path != "/" else path + "/"
    return urlunsplit((parts.scheme, parts.netloc, path, parts.query, ""))


#: Builder hosts whose every subdomain is one owner's whole site.
_OWNER_HOSTS = (".soc.srcf.net", ".wordpress.com", ".weebly.com", ".blogspot.com")


def scope_bases(target: Target, final_url: str) -> tuple[str, ...]:
    """Further bases the site's pages may lie under (`discover.in_scope`),
    beside the home page as fetched: when the stated website is a host root
    that redirects deeper into its own domain (``camlarp.co.uk`` →
    ``/Cambridge_Larp_Society``, ``penguinclub.org.uk`` →
    ``foh.penguinclub.org.uk``), the whole of that site; when the site is a
    path on a builder host that is the owner's own subdomain
    (``camsed.wordpress.com/about/``), that host's root. A society page
    stated as a sub-path of a bigger site keeps its narrower scope."""
    bases: list[str] = []
    final = urlsplit(final_url)
    stated = target.website
    if stated and site_base(final_url):
        there = urlsplit(stated)
        if not site_base(stated) and registrable_domain(there.netloc) == registrable_domain(
            final.netloc
        ):
            bases += [f"{final.scheme}://{final.netloc}/", stated]
        elif host_of(final_url).endswith(_OWNER_HOSTS):
            bases.append(f"{final.scheme}://{final.netloc}/")
    elif stated and _canonical(stated) != _canonical(final_url) and not site_base(stated):
        # A root that redirected to another host of its own domain.
        bases.append(stated)
    return tuple(bases)


def _note_access(record: Observation, note: str) -> None:
    """Adds `note` to the access note of the page's `sources` row."""
    if record.fetch is None:
        return
    current = record.fetch.access_note
    if current and note in current.split("; "):
        return
    record.fetch.access_note = f"{current}; {note}" if current else note


def _same_site_url(url: str) -> str:
    """A stated website compared as the server compares URLs (no scheme,
    ``www.`` or trailing slash)."""
    return re.sub(r"^https?://(www\.)?", "", url.strip().lower()).rstrip("/")


def _canonical(url: str) -> str:
    parts = urlsplit(url)
    return f"{parts.scheme}://{parts.netloc}{parts.path or '/'}"


def _same_as(structured: dict[str, list[dict[str, Any]]]) -> list[str]:
    urls: list[str] = []
    for item in structured.get("json-ld", []) + structured.get("microdata", []):
        if not isinstance(item, dict):
            continue
        same = item.get("sameAs")
        for value in same if isinstance(same, list) else [same]:
            if isinstance(value, str) and value.startswith(("http://", "https://")):
                urls.append(value)
    return urls


def _contact_form(pages: list[Fetched], *, sub_page: bool) -> tuple[str, str] | None:
    """``(contactFormUrl, page it was read on)``, or None.

    In order: the contact page holding a message form or an embedded hosted
    form (its own URL); the home page holding a message form where it speaks
    of contacting or marks the form as its contact form (a one-page site);
    any other page read whose message form is marked as the contact form
    (`Page.contact_form_marked`: ``form#contact-form``, a "Contact us"
    heading; home, contact and about first, never an events page); the FAQ
    page's message form; a
    hosted form linked from the home, contact, feedback or about page, else
    from any other page read, as "contact us" first, else for questions,
    suggestions, feedback or complaints (`contact_form_rank`); last, a
    marked form on a sponsors' or partners' page (`Page.partner_page`). On
    a site that is a sub-page of somebody else's (a college's page for its
    society) the page's forms may be the host's, so only a form link in the
    page's own content counts there."""
    read = [item for item in pages if item.page is not None]
    by_kind = {item.kind: item for item in read}
    partner: Fetched | None = None
    if not sub_page:
        # A feedback / suggestions page's form is a message to the society too.
        for kind in ("contact", "feedback"):
            contact = by_kind.get(kind)
            if (
                contact is not None
                and contact.page is not None
                and (
                    contact.page.message_form
                    or any(is_form_service(f) for f in contact.page.embedded_forms)
                )
            ):
                return contact.url, contact.url
        home = by_kind.get("home")
        if (
            home is not None
            and home.page is not None
            and home.page.message_form
            and (home.page.contact_form_marked or CONTACT_TEXT.search(home.page.text))
        ):
            return home.url, home.url
        # A marked form on the society's own pages (home, contact, about
        # first), never on an events page (a form there is for one event, a
        # registration). One on a sponsors' or partners' page is for
        # would-be partners first: it counts only when nothing else does.
        marked = [
            item
            for item in read
            if item.page is not None and item.page.contact_form_marked and item.kind != "events"
        ]
        marked.sort(key=lambda item: _MARKED_FORM_ORDER.get(item.kind, len(_MARKED_FORM_ORDER)))
        own = [item for item in marked if not _partner_page(item)]
        if own:
            return own[0].url, own[0].url
        # A questions page's message form ("Ask us anything") is a line to
        # the society too, ahead of a form linked from elsewhere.
        faq = by_kind.get("faq")
        if faq is not None and faq.page is not None and faq.page.message_form:
            return faq.url, faq.url
        partner = next(iter(marked), None)
    # Form links: the society's own pages about itself (home, contact,
    # feedback, about) first, and any link there (even one for feedback)
    # beats a "contact us" link on another page (events, kit, novices).
    first = [by_kind[k] for k in ("home", "contact", "feedback", "about") if k in by_kind]
    rest = [item for item in read if item not in first]
    for group in (first, rest):
        best: tuple[int, str, str] | None = None
        for item in group:
            assert item.page is not None
            for link in item.page.links:
                if sub_page and link.region != "main":
                    continue
                rank = contact_form_rank(
                    link.url,
                    link.text,
                    link.context,
                    on_contact_page=item.kind in ("contact", "feedback"),
                )
                if rank is not None and (best is None or rank < best[0]):
                    best = (rank, link.url, item.url)
        if best is not None:
            return best[1], best[2]
    if not sub_page and partner is not None:
        return partner.url, partner.url
    return None


def _own_join_page(pages: list[Fetched], target: Target, sub_page: bool) -> tuple[str, str] | None:
    """(join page, page it is linked on): the first link to a page of the
    site whose whole anchor asks the reader to join (`strict_join_anchor`),
    in the navigation or the content (the content only on a sub-page), and
    not to the page itself or the home page."""
    home = pages[0].url
    for item in pages:
        assert item.page is not None
        for link in item.page.links:
            regions = ("main",) if sub_page else ("main", "nav", "header")
            if link.region not in regions or not strict_join_anchor(link.text, target.words):
                continue
            if MAILING_TEXT.search(link.text) or not in_scope(link.url, home):
                continue
            if link.url.rstrip("/") in (home.rstrip("/"), item.url.rstrip("/")):
                continue
            return link.url, item.url
    return None


def _partner_page(item: Fetched) -> bool:
    """A sponsors' or partners' page: its form is for would-be partners."""
    return item.kind == "sponsors" or (item.page is not None and item.page.partner_page)


#: The pages a marked contact form is taken from first (`_contact_form`).
_MARKED_FORM_ORDER = {"home": 0, "contact": 1, "about": 2, "feedback": 3}


def _structured_emails(structured: dict[str, list[dict[str, Any]]]) -> list[str]:
    emails: list[str] = []
    for item in structured.get("json-ld", []) + structured.get("microdata", []):
        if isinstance(item, dict) and isinstance(item.get("email"), str):
            emails.append(item["email"].removeprefix("mailto:").strip().lower())
    return emails


def _pick_social(
    platform: str,
    counts: Counter,
    socials: dict[str, dict[str, str]],
    target: Target,
    *,
    on_home: frozenset[str] | set[str] = frozenset(),
) -> dict[str, str] | None:
    """One profile per platform: the only one, or the one named after the
    group, or the clearly most-linked one, or of those tied for most links
    the only one the home page links (`on_home`). Ambiguity means none.
    `counts` and `socials` are keyed by `social_key`."""
    if len(counts) == 1:
        return socials[next(iter(counts))]
    words = target.words
    if platform == "instagram" and target.instagram:
        for key in counts:
            if account_of(socials[key]) == target.instagram.lower().lstrip("@"):
                return socials[key]
    named = [key for key in counts if any(word in key for word in words if len(word) >= 4)]
    if len(named) == 1:
        return socials[named[0]]
    ranked = counts.most_common(2)
    if ranked[0][1] > ranked[1][1]:
        return socials[ranked[0][0]]
    top = [key for key, count in counts.items() if count == ranked[0][1]]
    home = [key for key in top if key in on_home]
    if len(home) == 1:
        return socials[home[0]]
    return None


#: Pages a site's general address is read from: its home and contact pages,
#: never a committee or staff directory.
GENERAL_EMAIL_PAGES = frozenset({"home", "contact"})

_MCR_NAME = re.compile(r"\bmcr\b|graduate|\bgsb\b|middle combination|\bgradsoc\b", re.I)
_JCR_NAME = re.compile(r"\bjcr\b|junior combination|students'? union|student union|\bjcsu\b", re.I)


def body_marks(target: Target) -> frozenset[str]:
    """The prefixes a college body's own addresses carry (§8: "only addresses
    with the body's mark count"): ``mcr``/``gsb`` for an MCR, ``jcr`` for a
    JCR; none for any other organisation."""
    if target.org_type == "mcr" or _MCR_NAME.search(target.name):
        return frozenset({"mcr", "gsb", "gradsoc"})
    if target.org_type == "jcr" or _JCR_NAME.search(target.name):
        return frozenset({"jcr", "jcsu"})
    return frozenset()


def _carries_mark(address: str, marks: frozenset[str], target: Target, site_host: str) -> bool:
    """Whether a role address on a college's domain is the body's: on its
    own site's host, or with its mark or name in the local part. Addresses
    off cam.ac.uk (the body's own domain, webmail) are not judged here."""
    local, _, domain = address.partition("@")
    if not domain.endswith(".cam.ac.uk") or domain == "lists.cam.ac.uk":
        return True
    site = site_host.removeprefix("www.")
    if not is_cam_main_site(f"https://{site_host}/") and (
        domain == site or domain.endswith("." + site)
    ):
        return True
    compact = re.sub(r"[^a-z0-9]", "", local.lower())
    # The college's own domain, with the label of the body's sub-site as the
    # post's prefix: gp-pres@pem.cam.ac.uk on gp.pem.cam.ac.uk.
    label = sub_site_label(site_host)
    if label and site.endswith("." + domain) and compact.startswith(label):
        return True
    return any(mark in compact for mark in marks) or _named_for(address, target)


def sub_site_label(site_host: str) -> str | None:
    """The label of a body's sub-site on a college or department host
    (``gp`` for ``gp.pem.cam.ac.uk``, ``mcr`` for ``www-mcr.sel.cam.ac.uk``),
    or None on any other host. Two letters at least: a shorter label marks
    nothing."""
    host = site_host.lower().removeprefix("www.")
    if not host.endswith(".cam.ac.uk"):
        return None
    labels = host.split(".")[:-3]
    if len(labels) < 2:
        return None
    label = re.sub(r"[^a-z0-9]", "", labels[0].removeprefix("www-"))
    return label if len(label) >= 2 else None


def _named_for(address: str, target: Target) -> bool:
    """Whether an address's local part carries the organisation's own name
    words or acronym."""
    compact = re.sub(r"[^a-z0-9]", "", address.partition("@")[0].lower())
    return any(token in compact for token in _name_words(target) | target.words if len(token) >= 4)


def _initialisms(target: Target) -> set[str]:
    """The society's "CU…" initials ("cuds" for the Drone Society, "cuws" for
    the Wireless Society), at least four letters, as `own_site` reads them."""
    found: set[str] = set()
    for name in (target.name, *target.aliases):
        words = [
            w
            for w in re.findall(r"[a-z0-9]+", name.lower())
            if w not in ("the", "of", "and", "cambridge", "university", "cu")
        ]
        if len(words) >= 2:
            found.add("cu" + "".join(w[0] for w in words))
    return {token for token in found if len(token) >= 4}


def _list_names(url: str, name: str) -> list[str]:
    """The names a sign-up link carries: the list's (`name`), the host, and
    the path's word slugs (``mailchi.mp/<account>/psychedelics``); a path
    part with capitals or digits is an id, not a name."""
    slugs = [part for part in urlsplit(url).path.split("/") if re.fullmatch(r"[a-z][a-z-]+", part)]
    return [name, host_of(url), *slugs]


def _list_named(name: str, target: Target) -> bool:
    """Whether a list's, newsletter's or host's name carries the society's
    words, acronym or "CU…" initials (`_name_words`, `_initialisms`). A word
    or initials of four letters or more may sit inside the name
    ("cambridgecubiss"); a shorter acronym must be a whole part of it
    (``soc-mac``, ``mac.example.org``), never letters inside another word
    (``lists.cam.ac.uk`` holds no "mac")."""
    lowered = name.lower()
    compact = re.sub(r"[^a-z0-9]", "", lowered)
    parts = set(re.split(r"[^a-z0-9]+", lowered))
    tokens = (_name_words(target) | {t for t in target.words if len(t) >= 3}) - _COMMON_WORDS
    tokens |= _initialisms(target)
    return any(token in compact if len(token) >= 4 else token in parts for token in tokens)


def _named_after(account: str, target: Target) -> bool:
    """Whether a social account's name carries the society's own words or
    acronym ("cumuaythai", not the gym's "ama.cambridge")."""
    compact = re.sub(r"[^a-z0-9]", "", account.lower())
    tokens = _name_words(target) | {t for t in target.words if len(t) >= 3}
    return any(token in compact for token in tokens - _COMMON_WORDS)


def _sub_page(home: str, target: Target) -> bool:
    """Whether the site read is a page of a bigger site, not a whole site of
    its own (`links.is_site_root`: a free site builder's root is one owner's
    site; on github.io or notion.site only when named after the society)."""
    return not is_site_root(home, named=lambda name: _named_after(name, target))


def _foreign_host(home: str, target: Target) -> bool:
    """Whether the site read is a page (`_sub_page`) of a host not named
    after the society (a gym's or a parent club's site): that host's own
    accounts, chats and forms sit in the page's content too."""
    return _sub_page(home, target) and not any(
        word in host_of(home) for word in _name_words(target)
    )


def chats_readable(home: str, target: Target) -> bool:
    """Whether group chats may be read off the site at `home`, by links or by
    the LLM: not on a foreign host (`_foreign_host`), and not on a college
    student union's site, which lists its societies' and residents' chats."""
    return not _foreign_host(home, target) and target.org_type not in STUDENT_UNION_TYPES


def body_chats_readable(home: str, target: Target) -> bool:
    """Whether a JCR's or MCR's own chat may be read off its own site (at
    `home`) where other chats are not (`chats_readable`): only one the page
    names as the body's (`mapping._body_chat`)."""
    return not _foreign_host(home, target) and target.org_type in STUDENT_UNION_TYPES


def _prompt_links(pages: list[Fetched]) -> list[Link]:
    """The links the model may choose join / termcard URLs from: forms, the
    SU shop, anything whose text says join / membership / termcard."""
    out: list[Link] = []
    seen: set[str] = set()
    pattern = re.compile(r"join|member|sign ?up|register|term ?card|form|subscribe|shop", re.I)
    for item in pages:
        assert item.page is not None
        for link in item.page.links:
            if link.url in seen or social_link(link.url):
                continue
            if pattern.search(f"{link.text} {link.url}") and (
                not in_scope(link.url, item.url) or pattern.search(link.text)
            ):
                seen.add(link.url)
                out.append(link)
    return out[:40]


#: College student unions (JCRs, MCRs): their sites link the chats of the
#: college's societies, staircases and halls, not chats of their own.
STUDENT_UNION_TYPES = frozenset({"jcr", "mcr"})

#: Logo candidates fetched per site before giving up.
MAX_LOGO_PROBES = 3
#: Shortest side, in pixels, of a logo worth storing.
MIN_LOGO_PIXELS = 48

#: Organisation types the sport fields apply to (webapp `isSporty`).
SPORT_ORG_TYPES = frozenset({"sports_club", "college_boat_club"})


def is_sporty(target: Target) -> bool:
    """Whether the sport fields apply, as the webapp decides it (`isSporty`,
    convex/lib/fields.ts) from what the target knows: a sports-club type. A
    group with the category sport but another type is not asked, so no
    ``not_found`` is restated for a field the site does not show."""
    return target.org_type in SPORT_ORG_TYPES


def _context(target: Target) -> list[str]:
    lines: list[str] = []
    if target.aliases:
        lines.append(f"Also known as: {', '.join(target.aliases[:5])}")
    if target.org_type:
        lines.append(f"Type: {target.org_type.replace('_', ' ')}")
    if target.level:
        lines.append(f"Level: {target.level}")
    if target.college:
        lines.append(f"College: {target.college}")
    if target.sport_registered:
        lines.append("Registered with the University Sports Service.")
    return lines


def host_group(url: str) -> str:
    """Sites sharing a server are fetched one after another: the registrable
    domain (``srcf.net`` for every ``*.soc.srcf.net``, ``cam.ac.uk``)."""
    labels = host_of(url).split(".")
    if len(labels) >= 3 and labels[-2] in ("co", "org", "ac", "gov", "ltd", "me", "net", "sch"):
        return ".".join(labels[-3:])
    return ".".join(labels[-2:])


def enrich_all(
    enricher: Enricher,
    targets: list[Target],
    *,
    workers: int = 12,
    on_done: Callable[[TargetResult], None] | None = None,
) -> list[TargetResult]:
    """Enrich every target: host groups in parallel, each group in order."""
    groups: dict[str, list[Target]] = defaultdict(list)
    for target in targets:
        site = target.website or target.linktree
        # A target with only its SU text fetches nothing: its own group.
        groups[host_group(site) if site else f"su:{target.key}"].append(target)

    def run_group(members: list[Target]) -> list[TargetResult]:
        out = [enricher.enrich(target) for target in members]
        _host_outage(out)
        if on_done:
            for done in out:
                on_done(done)
        return out

    results: list[TargetResult] = []
    with ThreadPoolExecutor(max_workers=max(1, min(workers, len(groups)))) as pool:
        for group_results in pool.map(run_group, [groups[name] for name in sorted(groups)]):
            results.extend(group_results)
    order = {target.key: index for index, target in enumerate(targets)}
    return sorted(results, key=lambda r: order[r.target.key])


#: Fields a page's reading never restates: the stated website's health is
#: the health check's (a ``missing`` reading from the URL itself marks the
#: site dead).
#: A logo is not taken back because this run could not fetch or size the image
#: (a slow CDN): the stored copy stays until another source replaces it.
_NOT_RESTATED = frozenset({"website", "logo"})


def _read_again(record: Observation) -> bool:
    """Whether this run read the page's content: it answered, and it is not
    a health-only reading (a site not shown to be the society's, or not
    mentioning it, yields no fields: what it said before is left to the
    operator, `ingest/purge:rejectSourceClaims`)."""
    status = record.fetch.http_status if record.fetch else None
    return status is not None and 200 <= status < 300 and bool(record.fields)


#: How an earlier model reading's quote may have matched to be carried.
_CARRIED_CHECKS = frozenset({"exact", "normalised"})
#: A quote that says newcomers without experience are welcome.
_BEGINNER_QUOTE = re.compile(
    r"beginner|novice|no (previous |prior )?(experience|knowledge)|never \w+( \w+)? before"
    r"|from scratch|first[- ]timers?|not requiring any prior|without (any )?(previous |prior )?"
    r"experience|no \w+( \w+)? (needed|required|necessary)",
    re.I,
)
#: The words a quote must use for each audience it is read as naming: the
#: rule is "only groups the pages explicitly name". An audience that is a
#: reading of who may join rather than a named group (own college only) is
#: never carried; "public" must say the public may come, not that a show is
#: public.
_AUDIENCE_WORDS = {
    "undergraduates": r"undergrad",
    "postgraduates": r"post-?grad|\bgraduate students?\b|\bgrads\b|ph\.?d|master'?s|mphil|doctoral",
    "staff": r"\bstaff|fellows|employees|researchers",
    "alumni": r"alumn",
    "public": r"(open to|welcome)( \w+){0,2} (the )?(general )?public|members of the public"
    r"|general public|public (are|is) (very )?welcome|townspeople|non-?students",
    "women": r"\bwomen|female|ladies|\bgirls",
    "men": r"\bmen\b|\bmen's|\bmale\b|gentlemen",
    "mixed": r"\bmixed\b|co-?ed",
    "lgbtq": r"lgbt|queer|\bgay\b|lesbian|\btrans\b|bisexual|non-binary",
    "international": r"international|overseas",
    "beginners": _BEGINNER_QUOTE.pattern,
}
#: "Open" is a gender category only where the quote says so: "membership is
#: open to all" or "open to all abilities" says nothing about gender.
_GENDER_WORDS = {
    "men": r"\bmen\b|\bmen's|\bmale\b|gentlemen",
    "women": r"\bwomen|ladies|female",
    "open": r"\b(all|any) genders?\b|\bopen (category|class|gender)\b",
    "mixed": r"\bmixed\b",
}
#: A quote that denies something (`not open to the public`, `no women's
#: team`) states the opposite of a value its words name: an audience or
#: gender is never carried on one (beginners keep their own rule: "no
#: experience needed" is the plain statement).
_NEGATION = re.compile(r"\b(not|no|never|nor|cannot)\b|n't\b", re.I)
#: "Not suitable for beginners" names beginners to turn them away.
_NOT_FOR_BEGINNERS = re.compile(
    r"(\bnot\b|n't\b|\bnever\b)[^.:;,?!]{0,30}\b(beginners?|novices?|first[- ]timers?)\b"
    r"|\bno (beginners|novices)\b",
    re.I,
)
#: A time commitment states how often or how long.
_TIME_QUOTE = re.compile(
    r"\d|\b(once|twice|weekly|fortnightly|daily|every|hours?|per week|a week)\b", re.I
)
#: A venue named for one competition, not where the club is based.
_EVENT_VENUE = re.compile(
    r"\b(finals?|tournaments?|away|fixtures?|competitions?|match(es)?|varsity|regattas?"
    r"|championships?|vs?|versus)\b",
    re.I,
)


#: The fields whose earlier reading `_quote_still_says` can check against its
#: quote: carried for as long as the quote says them.
STATED_FIELDS = frozenset(
    {"beginnerFriendly", "audiences", "sport.genderCategories", "timeCommitment", "sport.venues"}
)
#: The judgements a model reading gives that its quote cannot check, carried
#: through one miss (`carry_forward`). Never a link, an address or a chat
#: (``joinUrl``, ``termcardUrl``, ``mailingList``, ``chatChannels``, ``email``
#: …): the mapper drops those by rule when the page no longer links or shows
#: them, so their absence is no sampling miss.
GRACED_FIELDS = frozenset(
    {
        "membership",
        "trials",
        "howToJoin",
        "accessibilityNote",
        "sport.kitCostNote",
        "categories",
        "activityTypes",
        "description",
        "shortDescription",
        "tags",
    }
)
#: Staging-only markers on a page's record (never loaded,
#: `load.STAGING_ONLY_INTERNAL`): the judgements it holds only by being
#: carried, and the digest of the model reply it was read from.
CARRIED = "carried"
REPLY = "reply"


def _quote_still_says(field: str, value: Any, quote: str, text: str) -> bool:
    """Whether an earlier reading's quote states its value in so many words,
    so carrying it forward repeats no judgement the model has since
    revised: a beginner-friendly reading must speak of beginners or prior
    experience, each audience and gender must be named, a time commitment
    must say how often, a venue must be on the page and not a one-off
    competition's. Fields that are a judgement (categories, descriptions,
    membership, trials …) are not checked here (`STATED_FIELDS`)."""

    def says(pattern: str) -> bool:
        return re.search(pattern, quote, re.I) is not None

    if field == "beginnerFriendly":
        return (
            value is True
            and _BEGINNER_QUOTE.search(quote) is not None
            and _NOT_FOR_BEGINNERS.search(quote) is None
        )
    negated = _NEGATION.search(quote) is not None
    if field == "audiences":
        return isinstance(value, list) and all(
            isinstance(v, str)
            and v in _AUDIENCE_WORDS
            and says(_AUDIENCE_WORDS[v])
            and (not negated if v != "beginners" else _NOT_FOR_BEGINNERS.search(quote) is None)
            for v in value
        )
    if field == "sport.genderCategories":
        return (
            isinstance(value, list)
            and not negated
            and all(
                isinstance(v, str) and v in _GENDER_WORDS and says(_GENDER_WORDS[v]) for v in value
            )
        )
    if field == "timeCommitment":
        return _TIME_QUOTE.search(quote) is not None
    if field == "sport.venues":
        return (
            isinstance(value, list)
            and not _EVENT_VENUE.search(quote)
            and all(
                isinstance(v, str) and check_quote(v, text) is not EvidenceMatch.ABSENT
                for v in value
            )
        )
    return False


def carry_forward(
    current: Iterable[Observation],
    previous: Iterable[object],
    texts: Mapping[str, str],
    *,
    kinds: Mapping[str, str] | None = None,
    dated: Collection[str] | None = None,
) -> int:
    """Keep an earlier model reading the model left out this time, instead of
    restating it as not found, when it is still true of the page: this run's
    reading of the page claims the field ``not_found``, no page of the same
    entity gives the field a value this run, the earlier claim's quote was
    verbatim then (exact or normalised) and every part of it is still on the
    page's text as read now (`texts`), and the field means the same under the
    prompt version it was read with as under this one
    (`extract.org.same_semantics`). A plain fact (`STATED_FIELDS`:
    beginners welcome, named audiences and genders, how often, a venue) is
    carried only when the quote states the value in so many words
    (`_quote_still_says`): one that does not was over-read, and the model's
    dropping it is a correction. A judgement (membership, trials, a
    category, a description, how to join …) cannot be checked against its
    words, and a model that drops one from the very page it read it on is as
    likely sampling as correcting itself (ENG-361: 66 of 2,881 earlier
    values re-read on 7 Dec, 2%, mostly judgements with their quote still
    verbatim on the page): one of `GRACED_FIELDS` is carried through **one**
    miss — the page's record notes it in ``internal["carried"]`` — and
    restated as not found when another model reply leaves it out again. A
    cached replay of the very reply that dropped it (``internal["reply"]``,
    a hash of the reply's content, `extract.org.reply_id`) is no second miss
    and carries it again; a fresh sample (after the cache is pruned) is
    another reply. Links, addresses and chats are never carried as
    judgements: the mapper drops them by rule. An SU text that names a past academic
    year carries none of its dated fields, nor any value on a quote naming
    one; nor does a society's document (`kinds`: document URL → its kind,
    `websites.documents`) carry a field it may not give, all dated ones on
    a dated document (nor a dated document's prices or fee notes), nor a
    value on a quote naming a past year or a person (`quote_names_someone`,
    with the committee this run's reading listed). The
    carried claim keeps its model and prompt version; its quote is checked
    again. Only the latest earlier reading of each page and field
    counts, and only one made under the current prompt version: a reading a
    later run retracted (a ``not_found``), or one made under an older
    prompt the current one has since dropped, stays retracted. Returns how
    many were carried."""
    current = list(current)
    records = [r for r in current if r.entity_key and r.source_url in texts]
    valued: set[tuple[str, str]] = {
        (r.entity_key or "", f.field) for r in current for f in r.fields if f.value is not None
    }
    earlier: dict[tuple[str, str, str], FieldObs] = {}
    #: Judgements the latest earlier reading of their page held only by being
    #: carried, with the reply that left them out: another reply that leaves
    #: one out again is a second miss.
    graced: dict[tuple[str, str, str], str | None] = {}
    for record in previous:
        if not isinstance(record, Observation) or not record.entity_key:
            continue
        carried_there = set(record.internal.get(CARRIED, ()))
        # Oldest first: a later claim of the field, valued or not, replaces
        # an earlier one.
        for obs in record.fields:
            if obs.method == "llm":
                at = (record.entity_key, record.source_url, obs.field)
                earlier[at] = obs
                if obs.field in carried_there:
                    graced[at] = record.internal.get(REPLY)
                else:
                    graced.pop(at, None)
    #: The committee names this run's reading of each entity listed: a carried
    #: document quote naming one is refused as the mapper refused it.
    people: dict[str, list[str]] = defaultdict(list)
    for record in current:
        if record.entity_key:
            people[record.entity_key].extend(record.broker.get("private_names", ()))
    carried = 0
    for record in records:
        key = record.entity_key or ""
        text = texts[record.source_url]
        stale_su = record.source_type == SU_PROFILE and names_past_year(text, record.retrieved_at)
        document = kinds.get(record.source_url) if kinds else None
        dated_document = document is not None and (
            record.source_url in (dated or ())
            or document_dated(record.source_url, text, record.retrieved_at, kind=document)
        )
        for index, obs in enumerate(record.fields):
            if (
                obs.method != "llm"
                or obs.status != "missing"
                or obs.missing_reason != "not_found"
                or (key, obs.field) in valued
            ):
                continue
            before = earlier.get((key, record.source_url, obs.field))
            if (
                before is None
                or before.value is None
                or before.prompt_version != PROMPT_VERSION
                or before.quote_check not in _CARRIED_CHECKS
                or not before.evidence_quote
                or not same_semantics(obs.field, before.prompt_version)
            ):
                continue
            if stale_su and (
                obs.field in SU_DATED_FIELDS
                or names_past_year(before.evidence_quote, record.retrieved_at)
            ):
                continue
            if document is not None and (
                obs.field not in allowed_fields(document, dated_document)
                or names_past_year(before.evidence_quote, record.retrieved_at)
                or quote_names_someone(
                    before.evidence_quote, people.get(key, ()), own_words=_own_words(record)
                )
                or (
                    dated_document
                    and obs.field == "membership"
                    and isinstance(before.value, dict)
                    and dated_membership(before.value) != before.value
                )
            ):
                continue
            judgement = obs.field in GRACED_FIELDS
            if judgement:
                at = (key, record.source_url, obs.field)
                reply = record.internal.get(REPLY)
                # A second miss: carried before, and left out again by a reply
                # that is not the cached replay of the one that dropped it
                # (or either reply is unknown).
                if at in graced and (reply is None or graced[at] != reply):
                    continue
            elif not _quote_still_says(obs.field, before.value, before.evidence_quote, text):
                continue
            parts = [p for p in before.evidence_quote.split(QUOTE_JOINER.strip()) if p.strip()]
            matches = [check_quote(part.strip(), text) for part in parts]
            if not matches or EvidenceMatch.ABSENT in matches:
                continue
            check = (
                EvidenceMatch.EXACT
                if all(m is EvidenceMatch.EXACT for m in matches)
                else EvidenceMatch.NORMALISED
            )
            record.fields[index] = before.model_copy(update={"quote_check": check.value})
            if judgement:
                noted = record.internal.setdefault(CARRIED, [])
                if obs.field not in noted:
                    noted.append(obs.field)
            valued.add((key, obs.field))
            carried += 1
    return carried


def restate_readings(
    current: Iterable[Observation],
    previous: Iterable[object],
    *,
    texts: Mapping[str, str] | None = None,
    documents: Mapping[str, str] | None = None,
    dated_documents: Collection[str] | None = None,
) -> int:
    """Append to this run's page observations a ``missing`` / ``not_found``
    claim for every value an earlier run read off the same page for the same
    entity, by the same method, that this run no longer reads there (module
    docstring). `previous`: earlier runs' output of this stage. With `texts`
    (the pages' text as the model read them this run), an earlier model
    reading that is still true of its page is first carried forward
    (`carry_forward`) rather than restated. Returns how many claims were
    added or carried. `documents`: the documents read this run and their
    kinds (`carry_forward`), and `dated_documents` those of them that are
    dated. With `documents` (the website readings), a society document an
    earlier run's model read (a record marked ``internal["document"]``) that
    this run's model reading of its site did not read again — no longer
    linked or chosen, replaced by a new upload, gone, refused — has its
    readings retracted: a record of its own is appended to `current` (which
    must then be a list) with each earlier value restated as not found."""
    target = current if isinstance(current, list) else None
    current = list(current)
    previous = list(previous)
    carried = (
        carry_forward(current, previous, texts, kinds=documents, dated=dated_documents)
        if texts
        else 0
    )
    pages: dict[tuple[str, str], Observation] = {}
    for record in current:
        if record.entity_key and _read_again(record):
            pages.setdefault((record.entity_key, record.source_url), record)
    claimed = {key: {(f.field, f.method) for f in page.fields} for key, page in pages.items()}
    model_read = {key for key, page in pages.items() if any(f.method == "llm" for f in page.fields)}
    restated = 0
    for record in previous:
        if not isinstance(record, Observation) or not record.entity_key:
            continue
        key = (record.entity_key, record.source_url)
        page = pages.get(key)
        if page is None:
            continue
        for obs in record.fields:
            if (
                obs.value is None
                or obs.field in _NOT_RESTATED
                or obs.method not in ("parser", "llm")
                or (obs.field, obs.method) in claimed[key]
                or (obs.method == "llm" and key not in model_read)
            ):
                continue
            absent = missing_field(
                obs.field, "not_found", extractor=obs.extractor, evidence=obs.evidence,
                method=obs.method,
            )  # fmt: skip
            absent.prompt_version = obs.prompt_version
            page.fields.append(absent)
            claimed[key].add((obs.field, obs.method))
            restated += 1
    if documents is not None and target is not None:
        restated += _retract_documents(target, current, previous, set(pages), model_read)
    return restated + carried


def _retract_documents(
    out: list[Observation],
    current: list[Observation],
    previous: list[object],
    read: set[tuple[str, str]],
    model_read: set[tuple[str, str]],
) -> int:
    """`restate_readings`'s retraction of documents not read again: for each
    entity whose site the model read this run, every earlier model value on
    one of its documents this run did not read (the latest reading of each
    field only) is restated as not found on a record of the document's
    own, dated this run."""
    entities = {entity: page for (entity, _url), page in _pages_by_entity(current, model_read)}
    latest: dict[tuple[str, str], dict[str, FieldObs]] = {}
    records: dict[tuple[str, str], Observation] = {}
    for record in sorted(
        (r for r in previous if isinstance(r, Observation) and r.entity_key),
        key=lambda r: r.retrieved_at,
    ):
        key = (record.entity_key or "", record.source_url)
        if (
            key[0] not in entities
            or key in read
            or record.source_type != "society_website"
            or not record.internal.get("document")
        ):
            continue
        records[key] = record
        fields = latest.setdefault(key, {})
        for obs in record.fields:
            if obs.method == "llm":
                fields[obs.field] = obs
    retracted = 0
    for key, fields in latest.items():
        stale = [obs for obs in fields.values() if obs.value is not None]
        if not stale:
            continue
        earlier, home = records[key], entities[key[0]]
        absent: list[FieldObs] = []
        for obs in stale:
            claim = missing_field(
                obs.field, "not_found", extractor=obs.extractor, evidence=obs.evidence,
                method="llm",
            )  # fmt: skip
            claim.prompt_version = obs.prompt_version
            absent.append(claim)
        out.append(
            earlier.model_copy(
                update={
                    # Dated this run, so it outranks the earlier reading;
                    # its fetch is the last one (this run read nothing).
                    "retrieved_at": home.retrieved_at,
                    "fields": absent,
                    "relationships": [],
                    "broker": {},
                    "internal": {"document": earlier.internal["document"], "retracted": True},
                }
            )
        )
        retracted += len(absent)
    return retracted


def _pages_by_entity(
    current: list[Observation], model_read: set[tuple[str, str]]
) -> list[tuple[tuple[str, str], Observation]]:
    """(entity, url) → record of this run's pages the model read."""
    return [
        ((record.entity_key or "", record.source_url), record)
        for record in current
        if (record.entity_key or "", record.source_url) in model_read
    ]


def _own_words(record: Observation) -> tuple[str, ...]:
    """Words of the society's own name, as a record knows it."""
    return tuple(
        re.findall(r"[^\W\d_]+", f"{record.identity.name or ''} {record.entity_key or ''}")
    )


__all__ = [
    "FRESH_FOR",
    "Enricher",
    "PartnerMention",
    "Stats",
    "Target",
    "TargetResult",
    "carry_forward",
    "enrich_all",
    "host_group",
    "is_sporty",
    "own_site",
    "restate_readings",
    "sub_site_label",
    "targets_from",
]
