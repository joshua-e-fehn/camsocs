"""Society websites no register states, each verified by hand as the
society's own, with the date checked.

Enrichment reads the website a register states (`enrich.targets_from`), and
`website_events` reads the events pages of the sites enrichment read. A
society whose SU profile has no website slot filled is therefore never
visited, though it publishes its programme on a site of its own. A seed
gives such an organisation its website:

- `enrich` reads it as if a register stated it (after any website a register
  does state, so a seed never replaces one), with every check a stated
  website gets (`enrich.own_site`, robots.txt, AI opt-outs);
- `website_events` reads its events pages from the first daily run, without
  waiting for the weekly enrichment.

**Confirmed websites (ENG-158).** The same holds, without a code change, for
a website the broker confirmed on a listing request: Convex keeps it
(`websiteSources`) and `confirmed_websites` reads the list at the start of
`enrich` and `website_events` (`POST /api/pipeline/requests/websites`). The
request agent read the site and showed the broker what ties it to the listing
before they confirmed (`request_site.py`). A confirmed website comes before a
seed of the same organisation.

Add one only after reading the site and tying it to the organisation by
something a register states (`found_on` says what), and name the owner by
identifiers a register carries (SU id, Instagram handle), never by name
alone. The seeds are Cambridge's: another campus reads none of them.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

import httpx

from camsocs_pipeline.models.observation import IdentityHints
from camsocs_pipeline.pipeline.load import ConvexError
from camsocs_pipeline.resolve.lookup import OrgLookup

if TYPE_CHECKING:
    from camsocs_pipeline.pipeline.context import StageContext


@dataclass(frozen=True)
class WebsiteSeed:
    """A society's own website (its home page) that no register states."""

    url: str
    owner: IdentityHints
    found_on: str
    checked: str


WEBSITE_SEEDS: tuple[WebsiteSeed, ...] = (
    WebsiteSeed(
        # "Cambridge Women in Law Society": the site's footer links
        # instagram.com/camwomeninlaw, the handle the society's SU profile
        # (cambridgesu.co.uk/organisation/26499/) gives; the profile has no
        # website. Its /events page lists the term's events as text (a
        # Squarespace page, no feed, no structured data).
        url="https://www.cambridgewomeninlaw.org/",
        owner=IdentityHints(
            name="Women in Law Society (Cambridge)",
            aliases=["Cambridge Women in Law Society", "CWLS"],
            su_id="26499",
            instagram_handle="camwomeninlaw",
        ),
        found_on="https://www.cambridgewomeninlaw.org/events",
        checked="2026-11-11",
    ),
    WebsiteSeed(
        # "Cambridge University Biotech Society": the home page links
        # instagram.com/cubiotech, the handle the society's SU profile
        # (cambridgesu.co.uk/organisation/25613/) gives, and its "Join Mailing
        # List" goes to the Sympa list soc-cubiotech. The profile has no website.
        url="https://cubiotech.co.uk/",
        owner=IdentityHints(
            name="Biotechnology Society", su_id="25613", instagram_handle="cubiotech"
        ),
        found_on="https://cubiotech.co.uk/",
        checked="2026-12-04",
    ),
    WebsiteSeed(
        # "Cambridge University Commercial Negotiation Society": an SRCF site
        # under /cucnswebsite/ (the host's root is not the site; `in_scope`
        # keeps reading under that path). It links instagram.com/
        # cambridgenegotiationsociety and the SU profile
        # cambridgesu.co.uk/organisation/cucns/ (SU id 20665), whose handle is
        # the same; the profile has no website.
        url="https://cucns.soc.srcf.net/cucnswebsite/",
        owner=IdentityHints(
            name="Commercial Negotiation Society",
            su_id="20665",
            su_slug="cucns",
            instagram_handle="cambridgenegotiationsociety",
        ),
        found_on="https://cucns.soc.srcf.net/cucnswebsite/",
        checked="2026-12-04",
    ),
    WebsiteSeed(
        # "Brickhouse Theatre Company | Robinson College | Cambridge": the SRCF
        # society account brickhouse.soc.srcf.net redirects here (301), and the
        # site names the company and Robinson College, as Camdram's entry
        # (slug brickhouse-theatre-company, college Robinson) does. Its own
        # Instagram (brickhousetc) is not the SU profile's handle, so the tie is
        # the Camdram entry, not the SU profile (id 6351), whose only website
        # is the Camdram page.
        url="https://brickhousetheatre.co.uk/",
        owner=IdentityHints(
            name="Brickhouse Theatre Company",
            camdram_slug="brickhouse-theatre-company",
            su_id="6351",
        ),
        found_on="http://brickhouse.soc.srcf.net/",
        checked="2026-12-04",
    ),
)


def seeded_websites(
    index: OrgLookup, *, campus: str, seeds: tuple[WebsiteSeed, ...] | None = None
) -> dict[str, str]:
    """Organisation key → its seeded website, for the seeds whose owner
    `index` knows (an owner it cannot place is left out: the site is nobody's
    until a register lists the society). Cambridge's only."""
    if campus != "cam":
        return {}
    found: dict[str, str] = {}
    for seed in WEBSITE_SEEDS if seeds is None else seeds:
        key = index.reference_key(seed.owner)
        if key is not None:
            found.setdefault(key, seed.url)
    return found


@dataclass(frozen=True)
class ConfirmedSite:
    """A website the broker confirmed for a listing, and the page on it where
    the society lists its events, when the request named one."""

    url: str
    events_url: str | None = None


def _plain(url: object, skip: Callable[[str], bool] | None) -> bool:
    """A public http(s) URL by name, without a port or a trailing dot, that
    `skip` does not refuse."""
    if not isinstance(url, str):
        return False
    try:
        parts = urlsplit(url)
        host, port = parts.hostname or "", parts.port
    except ValueError:
        return False
    if parts.scheme not in ("http", "https") or "." not in host or host.endswith("."):
        return False
    return port is None and not (skip is not None and skip(url))


def confirmed_websites(
    ctx: StageContext, *, skip: Callable[[str], bool] | None = None
) -> dict[str, ConfirmedSite]:
    """Organisation key → the website the broker confirmed for it on a
    listing request (module docstring). Nothing in a dry run, which touches
    no network; a route that is not deployed or does not answer leaves the
    run with the register-stated and seeded websites, and says so. `skip`
    says which URLs are never read as a society's site (the caller's skip
    hosts); a host written with a trailing dot or a port is left out too."""
    if ctx.dry_run:
        return {}
    try:
        rows = ctx.loader.post("requests/websites", {}).get("websites") or []
    except (ConvexError, httpx.HTTPError) as error:
        ctx.report.notes.append(f"confirmed websites from Convex unavailable ({error})")
        return {}
    found: dict[str, ConfirmedSite] = {}
    for row in rows:
        key, url, page = row.get("orgKey"), row.get("url"), row.get("eventsUrl")
        if not isinstance(key, str) or not _plain(url, skip):
            continue
        # The events page counts only on the confirmed site itself.
        same = _plain(page, skip) and urlsplit(page).hostname == urlsplit(url).hostname
        found.setdefault(key, ConfirmedSite(url, page if same else None))
    return found


__all__ = [
    "WEBSITE_SEEDS",
    "ConfirmedSite",
    "WebsiteSeed",
    "confirmed_websites",
    "seeded_websites",
]
