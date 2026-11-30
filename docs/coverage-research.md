# Coverage research: filling gaps by hand, with evidence

The coverage page (`/dashboard/coverage`, data-model §4 "Coverage states") shows what the
harvest could not settle. Some of it only a person can settle: a society whose register entry
has no website, or whose listed site has moved; a listing the registers never classified; a
society that has no Instagram at all. This is how the operator closes such gaps without giving
up provenance.

## Who the page counts

The coverage page (`/dashboard/coverage`) counts listed societies (no counterparts) and leaves two kinds out of every count and score, reporting how many:

- **archived** societies (closed: `defunct`, data-model §6);
- **quiet Camdram-only groups** (`isQuietCamdramOnly` in `webapp/lib/broker/society-coverage.ts`): listed only on Camdram, on no current-year register, nothing within 180 days (`status` `unknown` or `dormant`). Camdram keeps every group that ever put on a show, and such a group has no page of its own to cite, so research cannot close its gaps (Joshua, 2026-11-30: 62 groups, 59 of them theatre companies). A show makes the group `active` and it counts again.

The worklist's "Include archived and quiet Camdram groups" shows both again.
An SU "no longer active" absence needs the profile (or its Linktree) to list at least one channel, none of them a website, plus a fresh search; a profile that lists no channels is no evidence.

## The rule: research the society's own website first

One verified website closes many items at once. A website found by research is written as a
`manual` claim **and** a `websiteSources` row (data-model §3). From the next weekly run on,
`enrich` reads the site and `website_events` reads its events, with every check a stated
website gets (`seeds.confirmed_websites`). What the site publishes (email, socials, how to
join, membership, term card, …) then arrives as the pipeline's own claims, each with the page
it came from. Nothing else a site says is typed in by hand: a manual claim on a list field
(`socials`, `roleEmails`) would replace the union and freeze it (data-model §1 rule 3).

## What a research batch may hold

A batch is one JSON file under `pipeline/research/`, committed, which is also the argument of
the internal mutation that applies it (`webapp/convex/research.ts`):

```json
{
  "file": "pipeline/research/2026-11-28-websites-b1.json",
  "websites": [{ "orgKey": "org-…", "url": "https://…", "why": "how we know it is theirs; a verbatim quote; where it is linked from" }],
  "claims":   [{ "orgKey": "org-…", "field": "level", "value": "college", "why": "…" }],
  "absences": [{ "orgKey": "org-…", "item": "website", "note": "…", "evidenceUrl": "https://…" }]
}
```

- **websites**: the society's own site only (its domain, an SRCF site, a site it runs, its own
  page on a college or department site), fetched and seen to load, with a quote naming the
  society and the reason it is theirs (linked from its SU profile, its email domain, a social
  bio). Never the SU directory, Camdram, news, a national body's generic page, a personal page
  or a social network. A site a listing request confirmed is never replaced.
- **claims**: classification only (`level`, `orgType`, `collegeBody`, `collegeKeys`).
- **absences**: recorded only from the society's own link page listing its channels (a Linktree,
  its SU profile) plus a search that finds nothing. "Not on one page" is not an absence.

The data honesty rules hold as for the harvest: nothing invented or guessed; no fetch of
Instagram, Facebook, LinkedIn, X or TikTok pages (links only); nothing Raven-gated; never
talks.cam. Research may be done by an agent, but every finding is checked again by a second,
adversarial reading before it goes into a batch, and URLs are re-fetched by script.

## Applying a batch

```bash
cd webapp && bunx convex run --prod research:apply "$(cat ../pipeline/research/<batch>.json)"
```

It answers counts, the listings whose request-confirmed website was kept, and any claim the
ingestion refused. Values appear on the page at once; what the sites publish appears after the
next weekly run (Sunday, docs/ops-vps.md).
