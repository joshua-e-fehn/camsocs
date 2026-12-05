# CAMsocs data model

This file is the contract for the Convex schema (`webapp/convex/schema.ts`), the pipeline's wire models (`pipeline/src/camsocs_pipeline/models/`) and the UI. Any change goes here first, then into code.

Decisions behind it: see PLAN.md §6 (Decisions log). Field research: `docs/research/2026-10-07-landscape-brief.md` §8.

## 0. Rules

1. **Keys.** Every entity has a minted string `key`. `v.id` is never used across tables or in the wire format (only for `_storage` files). Minting lives in `webapp/lib/keys.ts` and `pipeline/.../keys.py`, asserted against shared fixtures (`webapp/lib/keys.fixtures.json`):

   | Entity | Key |
   |---|---|
   | organisation | `org-<slug(name)>`; `slug` = key without `org-` |
   | venue | `ven-<slug(name)>` |
   | team | `team-<org slug>--<slug(team name)>` |
   | session | `ses-<sha1(orgKey:slug(title):dayOfWeek:startTime)>` |
   | event | `evt-<sha1(source:externalId)>` |
   | relationship | `rel-<sha1(fromKey:type:toKey)>`, minted by the server |
   | source | `src-<sha1(url)>` |
   | person | `per-<sha1(orgKey:slug(name))>` |

   `slug`: NFKD, a fixed transliteration (ß→ss, æ→ae, ø→o, …), combining marks dropped, `&`→`and`, apostrophes deleted, ASCII lowercase, runs of non-`[a-z0-9]` → `-`, at most 80 characters.
2. **The pipeline is the source of truth.** Tables marked *pipeline-owned* are written only by internal mutations called through `/api/pipeline/*`. The two exceptions are manual or owner overrides, written as `fieldClaims` rows with `method: "manual" | "owner_submitted"`. An operator's decision in `pipeline/resolve-decisions.json` (`claims`: ref, field, value, why, decided) reaches the server as such a `manual` claim, from the internal source `manual:pipeline/resolve-decisions.json` (its `why` is the claim's `valueRaw`).
3. **Provenance for every field.**
   - `fieldClaims` is an append-only log of every observed value.
   - Resolved current values are denormalised onto the entity as plain fields, plus a `meta` map: `field → FieldMeta`.
   - Resolved values are derived on the server and never posted by the pipeline.
4. **Unknown is not empty.**
   - A field with no value has `meta[field].status = "missing"` and a `missingReason`.
   - Plain fields are optional (`v.optional`), and arrays are always present.
   - The pipeline never sends `null` for an unobserved field. Upserts are patches, so it simply omits the field.
5. **Privacy boundary.**
   - Public queries return only the public projection (§7).
   - Everything under `convex/broker/*`, plus the internal tables, sits behind `requireBrokerUser`.
   - Rows whose `visibility = "cam_only"` (events) need a verified `@cam.ac.uk` session.
6. **Times.** Instants are stored as epoch milliseconds (UTC). Dates are stored as ISO `YYYY-MM-DD`. Display is in `Europe/London`.
7. **Vocabularies.** Vocabularies are `as const` tuples in `webapp/lib/vocab.ts`, turned into validators via `literalUnion`. The Python side mirrors them in `models/vocab.py`. A test asserts the two match.

## 1. FieldMeta: provenance on every resolved field

```ts
FieldMeta = {
  status: "found" | "inferred" | "owner_confirmed" | "manual" | "conflicting" | "missing" | "not_applicable",
  evidence?: "primary" | "secondary",          // primary = the organisation's own channel, or the official register for registration facts
  missingReason?: "not_found" | "not_published" | "access_restricted" | "unreachable" | "not_attempted",
  confidence?: number,                          // 0..1, computed by rule (§1.1), never self-reported by the LLM
  sourceUrl?: string,
  sourceType?: SOURCE_TYPES,                   // decides whether sourceUrl may be shown (§7)
  retrievedAt?: number,                         // the winning claim's latest sighting (lastSeenAt)
  method?: "parser" | "llm" | "manual" | "owner_submitted",
  claimCount?: number,                          // independent sources (distinct hosts) that agree
  conflicts?: { value, sourceUrl, sourceType, retrievedAt, method }[],  // when status = conflicting: the other readings
  winnerStatus?: FieldStatus,                   // when status = conflicting: the displayed value's own status (found, inferred, …)
}
```

A field nobody has claimed has `{status: "missing", missingReason: "not_attempted"}`, or `{status: "not_applicable"}` when the field does not apply (sport fields of a non-sports group; college fields of a University-level group). Every claimable field has a `meta` entry.

The engine is `webapp/convex/lib/resolve.ts` (pure, unit-tested). Its rules, in order:

1. **Live claims.** `rejected` and `superseded` claims are ignored. Of the rest, only the newest claim per (`sourceKey`, `method`) counts, by latest sighting: a newer reading of the same page by the same method replaces the older one (the server marks it `superseded`), so a page that stops listing an email retracts it: a reader that reads the page again restates a value it no longer reads there as `missing` / `not_found` from the same page and method (`classify`, and `enrich` against its own earlier output: `restate_readings`); a page not read again retracts nothing. A page that goes back to an earlier value (X → Y → X) revives the earlier claim: it is accepted again and Y is superseded — also when it is restated at the very sighting Y was posted from (a corrected reader: the D1 fix restating "I Kassandra" where an earlier redaction posted "I someone", 2026-10-10). A parser and an LLM reading the same page are separate readings.
2. **Status is normalised on the server**, whatever the caller asks for: `manual` → `manual`; `owner_submitted` → `owner_confirmed`; an LLM claim is `found` only with a non-empty `evidenceQuote` and `quoteCheck` `exact` or `normalised`, otherwise `inferred`; a parser claim is `found` unless it says `inferred` (a heuristic). A claim without a value is `missing` (with a `missingReason`, default `not_found`) or `not_applicable`. An empty array is not a value: it counts as `not_found`.
3. **Merge rules per field** (`webapp/convex/lib/fields.ts`): `single` fields take the precedence winner (§1.2); array fields (`aliases`, `categories`, `socials`, `roleEmails`, …) take the **union** of every `found` claim's items (de-duplicated: URLs by normalised URL — the whole URL case-insensitively for Instagram, X, TikTok, Linktree, Threads, YouTube and Bluesky, whose account names ignore case — role emails by role + address), or of the `inferred` ones when nothing was found, and a manual claim replaces the union; `lastActiveAt` takes the **maximum**; an event's `visibility` takes the **strictest** live reading (`members_only` > `cam_only` > `public`), whatever its precedence or age — only a manual / owner claim lifts it. An event's `hosting` is one reader's verdict (decision D6: a rule's or, for a borderline text, the model's): of each source's live claims only the **newest counts, whatever its method** (`oneReadingPerSource`; between verdicts on one sighting, the one recorded later), so a model verdict an earlier run made never outlives the rule verdict that replaced it, and back; across sources the strictest wins (`takes_part` > `hosts`), so an event any current reading shows to be someone else's is never shown as its listing society's. `externalUrl` keeps one reading per source the same way.
   - **Dead links (`website`).** When the newest primary reading *from a URL itself* is negative (`not_found`, `access_restricted`, `unreachable`: the stated website answered 404, a login wall or nothing), claims whose value is that URL are set aside, so a register's stale link is not shown as a working site; a later answer from the URL lifts it.
4. **Missing.** With no live value claim, the best negative claim (primary first, then newest) gives `status` and `missingReason`; a value from any source beats a negative claim from another.

### 1.1 Confidence (by rule, not by asking the LLM)

| Method / evidence | Base confidence |
|---|---|
| parser on a primary source | 0.95 |
| parser on a secondary source | 0.85 |
| llm + verbatim quote check EXACT or NORMALISED, primary | 0.85 |
| llm + verbatim quote check, secondary | 0.75 |
| llm without a verifiable quote, i.e. `inferred` | 0.50 |
| owner_submitted / manual | 1.00 |

- Negative claims use the same table (a parser reading "no email on this page" is as reliable as one reading an email); an LLM negative claim is 0.50.
- Add 0.05 for each additional agreeing independent source, capped at 0.99. *Independent* means a different host of `sourceUrl` (the SU directory and an SU profile are one publisher).
- A value that disagrees with an equal-rank claim makes the status `conflicting`. The precedence winner stays the displayed value, every other reading is kept in `fieldClaims` **and** in `meta.conflicts`, and the UI shows both. Comparison is case-insensitive for emails and ignores scheme, `www.` and trailing slashes for URLs. Free-text fields (`description`, `howToJoin`, `name`, …) never conflict: two sources' prose always differs. Manual claims never conflict (the latest override wins).

### 1.2 Precedence when resolving

1. `owner_submitted` / `manual`.
2. `found` + primary.
3. `found` + secondary.
4. `inferred`.

Ties go to the most recent sighting (`lastSeenAt`, else `retrievedAt`). Claims with `reviewStatus: "rejected"` or `"superseded"` are ignored.

## 2. Pipeline-owned public tables

### organisations

One row per group. This covers societies, clubs, JCRs/MCRs and boat clubs, and also counterpart organisations (colleges, departments, University offices, companies, NGOs, public bodies, other universities' societies).

| Field | Type | Notes |
|---|---|---|
| key, slug | string | `org-<slug>`. Slugs are unique. |
| name | string | Canonical display name. Required to create the row; never blanked once set |
| aliases | string[] | e.g. "CU German Society", "German Soc", "CUGS" |
| shortName | string? | Acronym |
| orgType | vocab `ORG_TYPES`? | society, sports_club, college_club, jcr, mcr, college_boat_club, college, department, uni_office, student_union, company, ngo, public_body, other_university_society, media, theatre_company, other. Optional until a source says (meta says missing); a registered society gets one by rule (§5 "Assignment") |
| level | vocab `ORG_LEVELS`? | university, college, department, intercollegiate, external. Optional until a source says |
| collegeKeys | string[] | For college-level groups: the college(s), many-to-many (shared clubs) |
| collegeBody | `jcr \| mcr \| college_run \| joint`? | For college-level groups |
| parentKey | string? | Hierarchy, e.g. a team club inside a University club, or a JCR within its college |
| isCounterpart | boolean | true for external or institutional parties that exist only because they are linked to a society. Default false. Counterparts are never listed in the directory and have no `missingFields` |
| defunct | boolean? | Marked defunct by a source (a college's inactive list, the SU profile's "<Name> is no longer active.", ENG-286) or manually; makes `status` `archived` (an SU notice yields to another current register, §6). Every readable SU profile withdraws the SU's reading again, so a revived society returns by itself |
| hidden | boolean? | Hidden from the public site by the broker (`broker.orgs.setHidden`), or by accepting a remove / object request as a suppression of the whole listing (`broker.listingRequests.acceptRemoval`, §3 `suppressions`) — then it cannot be shown again until the suppression is lifted. Not claimable; the pipeline never sets it and re-resolution keeps it. A hidden organisation has no `orgCards` row, so no public query lists, names or links it, and `orgs.getBySlug` is null |
| status | `active \| dormant \| archived \| unknown` | Derived (§6) |
| lastActiveAt | number? | Latest dated activity: the maximum of claimed values (a post, a page update) and the start of the latest past **public** event it organised or co-hosted (derived; its meta then is that event's start's provenance). `cam_only` / `members_only` events never move it, nor an event it only takes part in (`hosting: takes_part`, D6) |
| registrations | object | `{ su?, proctors?, sportsService?, camdram?, cucbc? }`, each `{ registered: boolean, year?: string, sourceUrl?: string }`, `year` an academic year like `2026-27`. Claimed per register as `registrations.su`, `registrations.proctors`, … These lapse independently. |
| categories | vocab[] `CATEGORIES` | Our taxonomy (§5). An organisation can have several. |
| activityTypes | vocab[] `ACTIVITY_TYPES` | talks, socials, competitions, performances, workshops, trips, training, publications, volunteering, careers_events, formals, worship, meetings |
| audiences | vocab[] `AUDIENCES` | undergraduates, postgraduates, staff, alumni, public, own_college_only, women, men, mixed, lgbtq, international, beginners |
| languages | string[] | ISO 639-1 codes |
| tags | string[] | Free-form, lower-kebab |
| suCategory | string? | Raw SU category; mapped into `categories` |
| department | string? | |
| logo | `{ storageId?: Id<"_storage">, sourceUrl?: string, credit?: string }`? | Always stored as our own copy. Never hotlinked. Sources: the SU directory, Camdram, and the society's own home page (`website.logo`: its JSON-LD organisation logo, else an image it marks as a logo in its header, else the first one in its content, never one in a sponsors' or logo-grid section; a raster of at least 48 px; never on a sub-page, never a social, sponsor or builder mark, a college's or department's logo from its own cam.ac.uk host, or the University's crest — images that show it are listed in `NOT_OWN_LOGO_URLS`) |
| shortDescription | string? | ≤ 200 characters. Public free text: names of private individuals are replaced by roles before it is claimed (D1, §3 `valueRaw`) |
| description | string? | Long description in markdown (the subset `webapp/lib/rich-text.ts` reads: paragraphs, line breaks, headings, lists, bold, italic, http(s) and mailto links; never rendered as HTML). Redacted like `shortDescription` (D1) |
| howToJoin | string? | Redacted (D1), as are `timeCommitment`, `accessibilityNote`, the labels and notes of `membership`, `trials.note`, a session's `note` and an event's `description` |
| joinUrl | string? | |
| membership | `{ tiers: { label, pricePence?, period?: "life"\|"year"\|"term"\|"one_off"\|"free", note? }[], bursaryNote?, collegeReimbursable?: boolean, eligibility?: string, automatic?: boolean, feeNote?: string }`? | `period` only when the source states it, never assumed. `tiers` may be empty when the source says who may join (`eligibility`), that everyone in a group is a member (`automatic`, only on a quote that says so: "made up of all the undergraduates"), or mentions a fee without an amount (`feeNote`). A quote saying there is no fee gives one `free` tier. Also read from a PDF the society's own pages link (a constitution, a handbook, a freshers' or novices' guide: source-research §14 "Documents"), with that PDF's URL as `sourceUrl`; a constitution gives membership only, as a standing rule, and a document that names an earlier academic year gives only who may join and whether it is automatic (no price, no free tier, no fee note) |
| beginnerFriendly | boolean? | |
| trials | `{ required: boolean, appliesTo?: string, dates?: string[], note? }`? | Trials, auditions, selection or taster arrangements; `appliesTo` names the team the trials select for when not the whole group. `dates` are as the source wrote them ("open on 4th October"), ISO `YYYY-MM-DD` only when it gave a full date; the UI formats ISO and shows the rest verbatim |
| timeCommitment | string? | Free text, e.g. "2 trainings/week + Wed matches" |
| termcardUrl | string? | |
| accessibilityNote | string? | |
| sport | object? | `{ sport?, blueStatus?: "full"\|"full_some"\|"discretionary_full"\|"half"\|"none", varsity?: boolean, bucs?: boolean, collegeCompetition?: boolean, genderCategories: ("men"\|"women"\|"open"\|"mixed")[], kitCostNote?, venues?: string[] }`. Each part is claimed separately (`sport.blueStatus`, `sport.genderCategories`, …) because different sources state different parts; the object exists once any part has a value. A sports club's website reading (types `sports_club`/`college_boat_club`) also asks the model for `genderCategories`, `venues` (kept only when the name is on a page read) and `kitCostNote` |
| website | string? | Final URL after redirects |
| email | string? | General contact address, published by the organisation or a register |
| emailType | vocab? `EMAIL_TYPES` | role_own_domain, cambridgesu, srcf, lists_cam, college_domain, webmail, personal_crsid, legacy_cusu. **Derived on the server** from `email` (`classifyEmail`), never claimed: the public projection depends on it. `personal_crsid` = a CRSid-shaped local part on cam.ac.uk or a subdomain (not lists.cam.ac.uk), or on srcf.net, srcf.ucam.org, cantab.ac.uk or cantab.net, which issue addresses by CRSid; also any alumni address (cantab.ac.uk, cantab.net, oxon.org, or an `alumni.` / `alum.` host) not named after a post: one with no post word (`president`, `secretary`, `info`, `committee`, … `POST_WORDS`) or a name-shaped local part (`jane.smith`, `jane.president`), so `janesmith@`, `jane.smith2@` and `jane+chess@` are personal too (ENG-37). The public projection classifies `email` afresh as well, so a tightened rule applies before the row is next materialised. The pipeline withholds name-shaped addresses anywhere (`links.names_a_person`) |
| roleEmails | `{ role: vocab ROLES, email }[]` | president, secretary, treasurer, sponsorship, events, publicity, welfare, captain, other. Only addresses the organisation publishes. |
| contactFormUrl | string? | A page or hosted form to write to the society: its website's contact page when that holds a message form (a text box, or a one-line field named for the message, and a name or address field; not a comment, search, newsletter or log-in form; a site builder's script-rendered form counts when its served HTML shows one: Jetpack's form block, a Squarespace form block whose fields include a text area, a Ninja Forms configuration asking for a message and an address, a text area with an address field and send button outside any `<form>`) or an embedded hosted form, the home page's message form beside "contact", any page's message form the site marks as its contact form (its id or action, a wrapper's id a few levels up, or the heading above it says contact / enquiries / get in touch; never under a heading about registering, signing up, booking, applying or paying or an intro about payment or registration, never on an events page, never a form headed for sponsors or partners; a marked form on a sponsors' or partners' page counts only when the site offers no other contact form), or a hosted form (Google Forms, Microsoft Forms, Jotform, Typeform, Tally, an Airtable shared form) linked from its website (its home, contact, feedback and about pages before any other page) or its Linktree as "contact us", or else, with a short anchor, for questions, suggestions, feedback or complaints (never a form about an event, a speaker, a panel or Q&A, a survey, a registration or sign-up, an emergency contact, a welfare concern or incident report, or a college service such as catering, formal hall or the ball, nor one for suggesting readings, speakers or topics; a "click here" anchor is read by its sentence, whose feedback wording counts only when it addresses the society or its committee or sits on the contact page). On a college's or department's page for a society, only a form link in the page's own content counts; a free site builder's root (`<user>.wixsite.com/<site>`, `sites.google.com/view/<site>`, `srcf.ucam.org/<society>`, a `*.soc.srcf.net` host; a path on a `*.github.io` or `*.notion.site` host only when the host's name, or on github.io the repository's, is the society's) is the society's whole site, not such a page. Also Camdram's form for a society its Camdram page links (source-research §5) |
| mailingList | `{ platform?: "sympa"\|"mailchimp"\|"google_group"\|"other", address?, signupUrl?, howToJoin?: string }`? | Public shows the sign-up only (a link, or `howToJoin`: how to ask to be added, roles only, redacted (D1), never an invite link). The website LLM reading gives a text-only value with a verified quote when no reader found a link |
| socials | `{ platform: vocab SOCIAL_PLATFORMS, url, handle? }[]` | instagram, facebook_page, facebook_group, x, linkedin, tiktok, youtube, linktree, website_blog, wechat, threads, bluesky |
| chatChannels | `{ platform: "whatsapp"\|"discord"\|"telegram"\|"slack"\|"groupme", howToJoin?: string }[]` | Never store invite URLs (a `howToJoin` containing one is rejected). Read from the SU profile, from invite links on the society's own website and Linktree, and from the website LLM reading (`chat_channels`: only with a verified quote that speaks of a group chat on that platform, never a URL) (`chat_invite`: a WhatsApp group or channel, a Discord invite, Telegram, Slack, GroupMe; a `wa.me` phone link is a person's, not a channel) |
| searchText | string | Derived: name, aliases, short description, tags and categories. Has a search index. |
| meta | `Record<string, FieldMeta>` | One entry per resolvable field above |
| missingFields | string[] | Derived: fields whose status is `missing`. Drives the phase-2 outreach. |
| createdAt, updatedAt | number | Stamped by mutations |

**Indexes:** `by_key`, `by_slug`, `by_level_status`, `by_orgType`, `by_isCounterpart`, `by_logoStorageId` (`logo.storageId`: retention asks whether a stored file is still a logo), plus a search index `search_text` on `searchText` with filter fields level, status and orgType.

**Claimable fields.** The fields a claim may target are the tuples `ORGANISATION_FIELDS`, `EVENT_FIELDS`, `TEAM_FIELDS`, `SESSION_FIELDS` and `VENUE_FIELDS` in `webapp/lib/vocab.ts` (mirrored in the pipeline). Each has a value validator (the schema column's), a merge rule and checks in `webapp/convex/lib/fields.ts`: URLs must be `http(s)`, keys must have their prefix, times are `HH:MM`, `shortDescription` ≤ 200 characters, tags lower-kebab, languages ISO 639-1. Derived fields are never claimable.

### orgCards (derived, public)

A small copy of each organisation for the directory list and its filters (`key, slug, name, nameSort, shortName, shortDescription, orgType, level, status, isCounterpart, collegeKeys, categories, activityTypes, audiences, beginnerFriendly, sport {sport, blueStatus, genderCategories}, logoStorageId, searchText, updatedAt`), maintained by the server whenever the organisation changes. `orgs.list` and `orgs.facets` scan it (a few hundred bytes per row) instead of the full rows (~10 KB each with descriptions and meta). It holds nothing that is not public. **Indexes:** `by_key`, `by_isCounterpart_nameSort`, `by_orgType`, search index `search_text` (filters isCounterpart, level, status, orgType).

### teams

Child rows of a sports club. Created by claims for `orgKey` and `name`.

| Field | Type | Notes |
|---|---|---|
| key | string | |
| orgKey | string | |
| name | string | e.g. "Blues", "LX", "Jays" |
| rank | number? | |
| gender | `men\|women\|open\|mixed`? | |
| league | string? | e.g. "BUCS Midlands Tier 2" |
| memberCollegeKeys | string[] | |
| meta | `Record<string, FieldMeta>` | |

### sessions

Regular activities: trainings, weekly meetings, services. Created by claims for `orgKey` and `title`; `dayOfWeek` and the times are optional (a source may give only "weekly").

| Field | Type | Notes |
|---|---|---|
| key | string | |
| orgKey | string | |
| title | string | |
| dayOfWeek | 0..6? | 0 = Sunday |
| startTime / endTime | "HH:MM" | |
| venueKey / venueText | string? | |
| termScope | `full_term \| all_year \| michaelmas \| lent \| easter`? | |
| note | string? | |
| meta | `Record<string, FieldMeta>` | |

### events

| Field | Type | Notes |
|---|---|---|
| key | string | `evt-<sha1(source + ":" + externalId)>` |
| title | string | |
| description | string? | |
| startsAt | number | |
| endsAt | number? | |
| spanEndsAt | number? | Derived: `endsAt` of a multi-day event (longer than 25 h), so a run that began before a view still shows in it |
| allDay | boolean | Default false |
| termWeekLabel | string? | e.g. "MT26 Wk 3" (derived from `termDates`, §6) |
| venueKey / venueText | string? | |
| organiserKeys, coHostKeys, sponsorKeys | string[] | Organisation keys, set only by `eventOrganisers` (not claimable). Sponsors and co-hosts also create `relationships` edges. |
| speakers | `{ name, affiliation? }[]` | Only as published, and only for a `talk` or `workshop` (a performance's cast is not its speakers); never a known committee member. Public speakers are never redacted, here or in the event's `description` (D1) |
| price | `{ free: boolean, minPence?, maxPence?, text? }`? | |
| bookingUrl | string? | |
| signupRequired | boolean? | |
| visibility | `public \| cam_only \| members_only` | Required. Mailing-list-derived events default to `cam_only` and are never `public` (refused on ingest, clamped on materialise). The strictest live reading wins (§1 rule 3). `members_only` is never shown publicly. |
| eventType | vocab `EVENT_TYPES` | talk, social, performance, exhibition, competition, match, workshop, trip, formal, careers, meeting, training, worship, fair, other. Default `other` |
| image | `{ storageId?, sourceUrl? }`? | Our own stored copy |
| cancelled | boolean | Default false |
| status | `confirmed \| tbc` | Default `confirmed` |
| source | vocab `EVENT_SOURCES` | camdram, talks_cam, ics, luma, google_calendar, playwaze, uni_events_api, cucbc, su_whatson, mailing_list, instagram_api, termcard, website, manual |
| externalId | string | |
| sourceUrl | string | The event's page, or an opaque internal URI (`inbound:<message-id>`) for mailing-list events, never shown |
| hosting | `hosts \| takes_part`? | Whether the organisations listed with the event host it (`hosts`, the default: every row from before decision D6 is one) or only take part in someone else's event (`takes_part`: an external CTF on the Cyber Security Society's calendar, a hackathon or conference it attends, another society's or university's event). Claimed for every reading by the load's calendar-noise classifier ("Calendar noise" below); resolved per source newest-first, then strictest across sources (§1 rule 3); a manual / owner claim lifts it. The organisers of a `takes_part` event are shown as taking part, never as organising it |
| externalUrl | string? | The external event's own page (a CTF's site, a hackathon's page, its talks.cam page), only as the source text gives it: never a chat invite, a form, a meeting link, a map, a social profile or the organiser's own site. Claimed with a `takes_part` verdict (`missing` / `not_found` when the text gives none); public only while `hosting` is `takes_part` |
| lastSeenAt | number | Derived: latest sighting of any of its claims |
| sweepGroup | string? | Derived: the listing it was read from — the source (Camdram, CUCBC, SU What's On), the society for its own site (`own:<org key>` for `website` readings and for the `termcard` readings of a card read off one of its pages, whose listing URL, the page, differs from its source URL, the card file; from the organisation in their `externalId`, since 2026-11-03, ENG-36), or source + listing URL (a feed, a talks list, a league; a card read as a file, a `termcardUrl` that is the file itself; a site or card reading whose `externalId` names no organisation). A society's pages and the cards they show are one listing because the website stage reads the whole site, its cards included, each run and leaves out a card's event its text already lists on any page: per page (from 2026-10-10) or per card file (before), the rows a card posted before the site's text listed the same evenings kept a listing nothing sighted any more and showed beside the page's events (the German Society's term card and calendar page, 3 of 8 upcoming events twice on 2026-11-02); `camsocs clean-events` still finds past leftovers, docs/deploy.md §7; none for mail and posts. A **future event whose `lastSeenAt` lags its listing's newest sighting by more than 3 days is withdrawn** (moved, renamed or dropped by a listing that is still read) and no public query returns it; a listing nobody reads any more (a feed down, the pipeline paused) withdraws nothing. **The one exception:** a card read off a society's page that goes unread while the site's text is still read — the card file's fetch fails, the model is down or not configured, its reply does not validate, it is over the run's budget of card readings — has its events withdrawn 3 days after the site's newest sighting; they come back when the card is read again. A card read as a file (the termcards stage, past its 60-card budget or failing) keeps its own listing and is never withdrawn by the site, but a `termcardUrl` that is a page linking the card file has a listing URL unlike the file, so it is swept with the site the same way |
| supersededBy | string? | The key of the event that took this one over (ENG-47, `convex/ingest/superseded.ts`): the reading behind this key now folds into a higher-ranked source's event ("One event, several sources" below) and is never posted under it again — a society's page posted the evening before the University's programme listed it (ENG-24). Set by the load (`POST /api/pipeline/events/superseded`, every folded reading's own key with its primary's, and every reading an LLM stage dropped as another source's with that source's event; most such keys never had an event and are counted `unknown`), with `supersededAt`. A superseded event, past or future, is in no public list, query, profile, activity count or sitemap (`withdrawnCheck`; its `eventOrganisers` rows carry `superseded: true`), and `/events/<key>` answers with a 308 to the survivor's page (`events.locate`, at most 3 retirements followed). Its claims, organiser links and row stay until retention. When its own reading is primary again (the other source dropped the evening), the load posts its identity claims and the claims route clears `supersededBy` |
| stream | `society \| university`? | Derived (ENG-31, `lib/derived.ts` `eventStreamOf`): `university` for the University's own listing (`source: uni_events_api` with no `organiserKeys` and no `coHostKeys`, the same rule as the projection's `fromUniversity`, §7), else `society`. Stored and indexed so `events.list` reads each stream through its own index range: a window crowded with University listings (the Cambridge Festival) never pushes a society's event past the list's 1,000-row cap. Re-derived on every write of `source` (materialise) or of the organiser keys (`ingest/relationships.ts`, `ingest/purge.ts`), and filled in on rows written before 2026-11-04 by the daily walk (`derive.recomputeEvents`; `derive.streamBackfill` counts the rows still unset). Optional until that backfill has run on production; a reader classifies an unset row itself |
| confidence | number | Derived: the lower of `title` and `startsAt` confidence |
| meta | `Record<string, FieldMeta>` | |

An event row is created by its first claims, which must include `title`, `startsAt`, `visibility`, `source`, `externalId` and `sourceUrl`; the pipeline's `claims_for_event` always sends the last four.

**`externalId` per source** (the events stages, `pipeline/.../events/`; source-research §5–§12):

| `source` | `externalId` | Notes |
|---|---|---|
| camdram | `show:<show id>/performance:<run id>/<YYYY-MM-DD>`; `show:<id>/performance:<run id>` for a run over 21 days (one all-day event); `event:<id>/<date>` for a non-show diary event | **Series:** every night of a show shares the `show:<id>/` prefix and the show page as `sourceUrl` |
| talks_cam | talk id | |
| ics, luma, google_calendar, cucbc (calendar) | the iCalendar `UID`; `<UID>/<original start, UTC>` for an occurrence of a recurring event (all-day: `<UID>/<YYYYMMDD>`) | An override (`RECURRENCE-ID`) keeps its occurrence's id |
| uni_events_api | `<event uuid>/<start, UTC>` (`YYYYMMDDTHHMMSSZ`; all-day: `<uuid>/<YYYYMMDD>`) for one occurrence; `<event uuid>/run` for a long run folded into one all-day event | The University's events programme (What's On, Cambridge Festival, Open Cambridge; source-research §10). `sourceUrl` is the University's own event page; the listing URL (the sweep group) is the programme's JSON calendar. An event naming no student group has no organisers: the University lists it |
| cucbc | `bumps:<lent\|may>:<year>`; `timetable:<academic year>:<term>:<slug(name)>` | Timetable dates are computed from Full Term weeks: `status: tbc`, times `inferred` |
| playwaze | fixture id (`Fixtures/<n>-B`) | |
| su_whatson | `events/<SU org id>/<event id>` or `ents/<id>` | The same id whether What's On or a society profile's own event list (`.soc-event-list`) lists it |
| website | `<org key>:<London date>:<slug(title)>` | A society's own events page: structured data or the bulk model (stage `website_events`) |
| termcard, instagram_api, mailing_list | `<org key>:<London date>:<slug(title)>` (else the list or message as scope) | LLM readings (`extract/events.py`), so a card re-read with the same event updates it. A termcard is a `termcardUrl` (stage `termcards`) or a card a society's events page shows as an image or links as a file (stage `website_events`); its `sourceUrl` is the card file, and one event on several cards (a poster and the term card, even under different titles: a timed and an all-day reading of one organiser on one London day, one naming the other) is one reading. A card read off a page (an events page, a termcard page that links the file) claims its `source` and `externalId` from that page (`EventObservation.listing_url`); its events are swept with the society's site (`sweepGroup`). A card read as a file keeps the file as its listing |

**One event, several sources** (`pipeline/.../events/duplicates.py`, applied by the load stage to everything it posts). Two staged readings are one event when they have the same visibility, a resolved organiser in common, the same London date and similar titles (one's words contain the other's, or they share half; with the very same start, one distinctive word in common is enough; a card's or post's one-day all-day row and a timed card or poster reading where one's title is in the other's title or description, 2026-10-10), and — when both are timed — starts at most 30 minutes apart. A structured listing's entry that names no organiser (a Camdram show without a society) is one event with a society's own page or card listing the same name at the same minute; a feed's time and a page's exactly an hour apart in British Summer Time are one event, and the feed's time stands. Two entries of one listing (the same source and source URL: one feed, one page) are never merged: the listing itself says they are two events. The higher-evidence reading keeps the event: timed before all-day, a stated start before an inferred one, parser before LLM, primary before secondary evidence, then structured listings first (Camdram, talks.cam, CUCBC, SU What's On, Google / ICS / Luma feeds, Playwaze, then websites, termcards, Instagram, mail). Each other reading is posted as claims on that event's key, with its own source URL, method and quote, but without the identity claims (`source`, `externalId`, `sourceUrl`) — the event keeps its listing and `sweepGroup` — and without a start of a different granularity (an all-day reading adds no midnight start to a timed event), nor a title unlike the primary's (a card row "Cinema ItaSoc" adds no title to the film's poster reading, 2026-10-10). Its organisers join the event's one organiser set — every reading of an event is folded into one set per load (`replace` when every reading resolved its organisers, else `merge`), so a second load writes nothing; an organisation the event's own reading already names keeps that reading's role (Camdram's co-host is not added again as an organiser because its own site lists the show). Readings are compared with a cluster's primary only, so a matinee and an evening of one show stay two events. A `cam_only` reading never merges into a public event, since the strictest visibility would hide it. The key a folded reading would have had is **retired** to its primary's (ENG-47, `supersededBy` above): an event an earlier load posted under it, before the higher-ranked source listed the evening, leaves the site and its URL redirects to the survivor. So is the key of a reading the LLM stages (`instagram`, `termcards`) dropped before staging because another staged source has the evening (`extract/dedupe.py`): it never reaches the load to fold, so the stage keeps the pair in `var/staging/<source>/shadowed.json` and the load retires it to the event that has the evening (that reading's primary). An Instagram post's or a card's event loaded before a calendar listed it would otherwise stay, since those sources have no listing sweep. A mail is read once, so `inbox` never drops a reading it posted before; a `cam_only` mail copy of an evening a public source lists later stays a separate event, as above.

**Calendar noise (decision D6; the rules in `pipeline/.../events/noise.py`, the model and the sifting in `pipeline/.../extract/event_noise.py`; applied by the load stage — and the inbox stage's own posts — to every event reading of every source before duplicates are found).** Each reading is one of three kinds:

- **`notice`**, not an event: a room or prayer room closed or open ("PR closed to brothers (Sisters Quran Circle)", "MCR Room closed for renovation", opening hours), a room booking, a booking or admin notice (a deadline, nominations, "bookings open", an administrator's office hours), a cancellation of nothing ("No Archery at Churchill", a bare "Cancelled"), a placeholder with nothing else ("TBC", "Busy", "Hold"), a date marker (a bank holiday, "Full Term starts", "MSt students in residence"). It is **dropped**: none of its claims is posted, and the load notes count each rule and give a few keys — never titles (run notes are kept a year, and a notice's title can name its booker). An event already on the deployment is then withdrawn by its listing (`sweepGroup`, above) three days later, or at once with `ingest/purge:removeEntity`. When another listing's kept reading has the same key (one calendar UID on two calendars: the Islamic Society's sisters' calendar lists the brothers' Quran circle as "PR closed to sisters (Brothers Quran Circle)"), the notice is **retracted** instead: every field it gave is restated `missing` / `not_found` from its listing and method, so a reading of it posted before D6 no longer competes with the event's own title (§1 rule 1).
- **`external`**: someone else's event the listing society takes part in — a CTF imported from CTFtime, an event on talks.cam that is not on the society's own list, a hackathon, conference, tournament or another university's event it attends. It is **kept** with `hosting: takes_part` and the event's own page as `externalUrl` when the text gives one.
- **`event`**, the rest: `hosting: hosts`.

**The suppression list first** (§3 `suppressions`): before any reading is judged, the readings of a suppressed event (or one whose every organiser is a suppressed listing) are left out and suppressed addresses and names are cut out of the rest, so no model reads them and no quote carries them (`suppressions.suppress_records`).

**Rules first**, deterministic and `inferred` (a rule judges; the source does not state it): every rule has an id, the claim's extractor (`event_noise.<rule>`), and the words it matched are the claim's `evidenceQuote`. Decisive rules never fire where they would hide or relabel a real event (review 2026-10-10): no notice on a listing that states its events (Camdram, talks.cam, CUCBC, Playwaze, SU What's On); a closure or an admin word beside an event of its own ("Library closed — study social at the Buttery", "Applications Open Evening", "Nominations Open — Elections Hustings") is only borderline, while a reason in brackets ("PR closed to sisters (Brothers Social)") stays a notice; a competition or its questions opening or closing is an admin notice; `external.ctftime` fires only on a CTFtime import's marker ("CTF Event from CTFTime") or a `ctftime.org/event/` link — a mention of CTFtime is borderline. A reading that only a weak signal marks — "hosted by" another name, "we're attending", a fair, a tournament, a cup, a challenger, doubles, an "Open", a conference, another university, a mention of CTFtime, a closure beside an event, a placeholder title with a description, a deadline-like word — is **borderline**: unless its title names its own organiser (by name, alias, acronym or its own site's name: "CUES" for www.cues.org.uk) or is a fixture ("vs", "Varsity"), the **bulk model** reads it (prompt `extract/prompts/event_noise_v2.md`: a tournament, cup or fair the entry does not say the organisation runs is someone else's; replies cached by the input's sha256, a mail-derived reading's apart for retention R4) and returns `{kind, evidence_quote, external_link}`. The quote is checked against the text the model saw: a `notice` without a verified quote is kept; a verdict is posted `found` only with a verified quote that says more than the title (the title is no evidence of who runs an event), else `inferred` (the model's claim, method `llm`, extractor the model id, prompt version `event_noise_v2`); the link must be one of the candidate URLs the text gave. talks.cam content never reaches the model, nor text relaying it (a `talks.cam.ac.uk` link), nor a general source whose host or page keeps AI out (`extract/ai_gate.py`); such borderline readings, and every one in a dry run without cached replies, stay `hosts`.

**Event images** are our own copy (as logos): a stage that finds an image checks it (raster, ≤ 2 MB) and stages `image: {sourceUrl}`; the load stage uploads the bytes (`/api/pipeline/files`) and posts `{storageId, sourceUrl}`. An image it cannot store is not posted (`pipeline/.../media.py`). The pipeline remembers which bytes the deployment already stores (`var/state/stored-files.json`: sha256 → storageId per deployment; forgotten by `purge-dev`, and an id the claims route refuses as no longer stored is forgotten that run), so an unchanged image is posted with its storage id and not uploaded again (`StoredFileCache` in `pipeline/.../pipeline/load.py`).

**Indexes:** `by_key`, `by_startsAt`, `by_visibility_startsAt`, `by_visibility_spanEndsAt`, `by_stream_visibility_startsAt`, `by_stream_visibility_spanEndsAt` (ENG-31: `events.list` reads one range per stream and tier, plus the `stream`-unset range until the backfill is done, the streams of a tier sharing one budget of 1,000 starting and 200 spanning rows, society first), `by_sweepGroup_lastSeenAt` (a group's newest sighting is also kept in `sweepGroupSightings`, one small row per group raised by every event write and the daily derivation, so `withdrawnCheck` need not read a full event; ENG-279), `by_imageStorageId` (`image.storageId`, for retention), `by_seriesKey_startsAt` (the recurring series below). A title search filters the window's events (every word in the title). Events are deleted, with their claims and organiser links, a year after they ended (`convex/retention.ts`, retention.md R3).

**Recurring series** (ENG-282). `seriesKey` (derived, optional) names the series an event is an edition of (`convex/lib/eventSeries.ts` `eventSeriesOf`): a curated fixture whose title carries no year (`CURATED_SERIES`: the Steele-Bodger match, the Fairbairn Cup), else a title of the form "<name> <year>[: subtitle]" with its first organiser (`ser-` + a hash of organiser and normalised name). A year that is part of a topic or a date ("2026 US Midterm Elections", "1748–2026", "10 Nov 2026"), a name under 8 letters, an event the society only takes part in (`hosting: takes_part`) and a talks.cam-derived event (G1) have none. Ingest sets it; the daily walk (`derive.recomputeEvents`) backfills it and keeps one `eventSeries` row per series with a public, non-superseded edition: `{ key, slug, name, orgKey?, lastStartsAt, updatedAt }`, indexes `by_key`, `by_slug`. The slug is minted once (a slug already taken gets the organiser's slug appended) and never changes, so `/events/series/<slug>` keeps its URL from year to year. A row outlives its editions (they go a year after they end, R3) and holds only the series' name and organiser, nothing of an edition.

`eventOrganisers` is a join table, `{ eventKey, orgKey, role: organiser|co_host|sponsor, startsAt, spanEndsAt?, visibility, hosting? }` (the last four denormalised from the event and kept in step; `hosting` absent on rows from before 2026-10-10 means the event says, and the daily re-derivation fills it in — so `lastActiveAt` skips the events an organisation only takes part in without reading them, however many CTFs a feed imports; `superseded: true` while the event is superseded, ENG-47, so activity counts skip it), with indexes `by_org_startsAt`, `by_org_spanEndsAt`, `by_visibility_startsAt` and `by_event`. It exists for "events of organisation X", and for counting activity without reading the events (the directory's "Most active" order, `orgs.list` `sort: "active"`, ranks by the public rows of the term). The pipeline sends an event's organiser set whole (`replace`), or — when the source names organisers it could not resolve — as `merge`, which adds and never removes.

### eventCards (derived, public)

An event's list card (ENG-280): every `events` field but `meta` and `description` (three quarters of an event's bytes), plus `talksDerived` (the talks boundary's verdict over the full row, G1) and `startsAtMeta` (`meta.startsAt`'s status, method and source type). Written by the server on every write to `events` (`lib/entityStore.ts` `writeEventCard`, `deleteEventCard`) and repaired by the daily derivation. The window read (`lib/eventWindow.ts` `matchingEvents`: `events.list`, `events.feed`, `events.restrictedCount`, the map) reads it once `projectionBackfills` has an `eventCards` row, recorded when a daily walk that began with the card writes in place has finished; until then it builds the same cards from full events in memory. **Indexes:** `by_key`, `by_stream_visibility_startsAt`, `by_stream_visibility_spanEndsAt`.

`projectionBackfills` holds one `{ name, completedAt }` row per derived projection whose backfill walk has finished (`by_name`).

### venues

| Field | Type |
|---|---|
| key | string |
| name | string |
| aliases | string[] |
| address | string? |
| collegeKey | string? |
| lat / lng | number? — anywhere in the world (only range-checked): an away fixture's ground or a tour venue abroad is a venue too; `/map` pins only those near Cambridge |
| googlePlaceId | string? — a Google place id (`google_places` claims, Places Text Search with the IDs-only field mask). Public, kept indefinitely (Google's terms allow storing ids), used only to build an "Open in Google Maps" link; coordinates never come from Google (docs/locations-and-map.md §0.3) |
| meta | `Record<string, FieldMeta>` |

Venue claims come from the `locate` stage (source-research §23): `osm_nominatim` (OpenStreetMap's
own name, address and coordinates, read through Nominatim or Photon), `postcodes_io` (a UK
postcode's centroid, ONS Postcode Directory, OGL v3.0) and `google_places` (the place id). When
the source names no object (a street, a postcode, a nameless building), the venue's `name` (and
`address`) is the model's building name, posted as an `inferred` `llm` claim cited to that
source, and only when it reads as a building's name.

### itemLocations (not claims)

One row per event or talk: where it takes place (docs/locations-and-map.md §1b). Written only by
`locations/batch` (stage `locate`), upserted by (kind, itemKey), pruned daily (a row whose item
started over 60 days ago or no longer exists). Public through `locations.forItem` and `map.day`
only, as the place of an item the viewer may see.

| Field | Type |
|---|---|
| kind | `event \| talk` |
| itemKey | string (`evt-…` / `talk-…`) |
| startsAt | number — copied from the item (the coverage window, the prune) |
| precision | vocab `ITEM_LOCATION_PRECISIONS`: `exact` (the building is stated or certain), `building` (inferred: an organiser's usual place, a street or postcode point), `area` (only a town, district or anchor is known), `online`, `unknown`, `film` (a film production with no screening venue: a short film, a shoot; no venue, counted as resolved, never pinned) |
| venueKey | string? — `ven-…`, required for exact / building / area, absent otherwise |
| room | string? ≤ 120, one line, never a person's name |
| areaLabel | string? ≤ 120, required for `area` ("Newnham College (exact room not given)") |
| note | string? ≤ 200 — why `unknown` (the broker's coverage card only) |
| method | vocab `ITEM_LOCATION_METHODS`: `source` (the item's own venue), `alias` (its venue text names a known venue), `llm` |
| model, promptVersion | string? (`llm` rows) |
| inputHash | string ≤ 128, `[A-Za-z0-9:_-]` — `<prompt>:<sha256>` of what the stage read; an equal hash is not resolved again |
| resolvedAt | number |

Indexes: `by_kind_item` [kind, itemKey], `by_startsAt` [startsAt], `by_venue` [venueKey].

### relationships

Graph edges between organisations.

| Field | Type | Notes |
|---|---|---|
| key | string | `rel-<sha1(from:type:to)>` |
| fromKey / toKey | string | |
| type | vocab `RELATIONSHIP_TYPES` | sponsors, co_hosted, sister_of, affiliated_with, parent_of, member_college, speaker_from, partner_of, venue_host |
| evidence | `{ sourceUrl, eventKey?, note?, seenAt, confidence? }[]` | Newest first, at most 50, de-duplicated by (sourceUrl, eventKey). `confidence` is the rule-based confidence of that one sighting (§1.1), computed by the server |
| firstSeenAt / lastSeenAt | number | |
| confidence | number | The best sighting's confidence + 0.05 per additional independent host, capped at 0.99 |
| visibility | `public \| internal` | Default `internal`. Only `sponsors` and `co_hosted`, only on primary evidence (published by the organisation), may become public; once public it stays public. |

### termDates

| Field | Type |
|---|---|
| academicYear | e.g. "2026-27" |
| term | `michaelmas \| lent \| easter` |
| fullTermStart / fullTermEnd | ISO dates |
| sourceUrl | the official page |

The table is seeded from the University's published Full Term dates (source-research §19) and is used for `termWeekLabel`.

### collegeFinances

One college's financial period from the Charity Commission register's Part B annual-return extract (source-research §22), written by the `college_finances` stage through `POST /api/pipeline/collegeFinances` (`convex/ingest/collegeFinances.ts`) and upserted by (charityNumber, periodEnd). Rows are never deleted: the register keeps five years, the table keeps every year it was sent. Indexes `by_charity_period`, `by_periodEnd`.

| Field | Type | Notes |
|---|---|---|
| charityNumber | string | one of the 31 colleges in `webapp/lib/data/college-wealth.json`; any other is refused |
| collegeKey | string | `org-<slug>`, must match the charity |
| periodEnd | `YYYY-MM-DD` | the financial year's last day (30 June; 31 July for Emmanuel, Fitzwilliam, Hughes Hall) |
| endowmentGbp / netAssetsGbp / incomeGbp | number? | whole pounds: `assets_long_term_investment`, `funds_total`, `income_total_income_and_endowments`; absent when the return does not state it, never null |
| status | `register \| override \| needs_review` | `override`: a reviewed correction from the accounts (`pipeline/.../data/college_finance_overrides.json`); `needs_review`: failed a check without one, left out of the figures |
| checks | string[] | the checks the register's row failed: `year_change:+31.2%`, `endowment_over_net_assets`, `lines_swapped`, `too_small:<field>`, `missing:<field>`, `review:<reason>`, `override_stale:<field>` (the college re-filed since its override was reviewed) |
| source | `{extractUrl, extractModified?, registerUrl, overrideCitation?: {url, page, reason}}` | the extract, its `Last-Modified` (epoch ms), the charity's register page, the accounts page behind an override |
| retrievedAt | number | when the pipeline last read the extract |
| createdAt / updatedAt | number | `updatedAt` moves only when a figure, status, check or citation changes, not on a re-read |

`/colleges/wealth` ranks the newest financial year in which all 31 colleges have an accepted (`register` / `override`) row with all three figures (`collegeFinances.latestCompleteYear`, `webapp/lib/college-finances.ts`); until a later year is complete it shows the verified dataset's year, whose figures come from the dataset.

## 2a. The talks pillar (decision D7)

Academic talks across the departments (`docs/talks-redesign-spec.md` §2–§4). They are **not** claims: one talk listing is the provenance unit (`sourceUrl`, `retrievedAt` per talk), so rows are written whole by `convex/ingest/talks.ts` behind `POST /api/pipeline/talks/{departments,batch,sweep,runs}`, never field by field, and need no D1 redaction (speakers are the point of a listing; talks.cam titles are works). Vocabularies: `TALK_SCHOOLS`, `TALK_KINDS`, `TALK_SOURCE_TYPES`, `TALK_LISTINGS`, `TALK_RUN_STATUSES`.

| Table | Fields | Indexes |
|---|---|---|
| departments | `key` (`dept-<slug>`), `slug`, `name`, `shortName`, `school`, `website`, `aliases[]`, `createdAt`, `updatedAt`. Never deleted; slugs never reused | `by_key`, `by_slug`, `by_school` |
| talks (public, ~1 KB) | `key` (`talk-` + sha1(`sourceType:externalId`)[:20]), `sourceType`, `source` (sweep scope: `talks_cam` or `<deptKey>#<i>`), `externalId`, `url`, `sourceUrl`, `retrievedAt`, `title` ≤ 500, `speakers` ≤ 10, `series?` ≤ 300, `departmentKeys[]` (first = primary), derived `primaryDepartmentKey \| null`, `school \| null` (the primary department's) and `searchText`, `startsAt`, `endsAt \| null`, `allDay`, `venue \| null` ≤ 300, `online`, `kind`, `cancelled`, `listing` (`listed \| missing`), `firstSeenAt`, `lastSeenAt`, `lastRunId`, `updatedAt` (content changes only) | `by_key`, `by_listing_startsAt`, `by_listing_school_startsAt`, `by_listing_dept_startsAt`, `by_source_startsAt`; search `search_text` (filters `listing`, `school`, `primaryDepartmentKey`) |
| talkDetails | `talkKey`, `abstract?` ≤ 4000, `specialMessage?` ≤ 1000. Only `talks.get` returns them | `by_talkKey` |
| talkRuns (internal) | `runId`, `status` (`ok \| partial \| error`), `startedAt`, `finishedAt`, `sourcesOk`, `sourcesFailed`, `talksReceived`, `inserted`, `updated`, `unchanged`, `missing`, `errors[]` (≤ 50 × 500 chars) | `by_runId`, `by_finishedAt` |
| talkStats | one row (`scope: "talks"`): `thisWeek`, `next28Days`, `byDepartment[key] = {upcomingCount, nextStartsAt}`, `otherSeries`, `departmentsTotal`, `startedAt`, `computedAt` | `by_scope` |

- **Sweep.** A source read completely in a run marks its talks in `[from, to)` that the run did not post and that have not started yet `missing` (never deleted; a talk that already started stays listed until retention, since many sources list upcoming talks only); a later post lists them again. Public queries return `listed` rows only.
- **Start day only.** `talks.list` and `talks.dayCounts` select by `startsAt`: a talk spanning several days (a workshop or conference; `endsAt` may be up to 31 days after the start) shows on its first day only, and not in a window that starts after it. Unlike events there is no `spanEndsAt`.
- **Counts** (non-cancelled, primary department) live in `talkStats`, refreshed after a finished sweep and daily, so no public query scans `talks`.
- **Retention.** A daily cron deletes talks and their details 30 days after `endsAt ?? startsAt`.
- **Suppressions** (§3 `suppressions`, scopes `name` and `contact`). Talks are not claims, so they are enforced on the talk itself (`lib/talks.ts` `scrubTalkText`): `talks/batch` drops a speaker whose name is suppressed (by its hash, whatever its case, or a suppressed name inside it) and cuts suppressed names (`[name removed]`) and addresses (`[address removed]`) out of the title, series, venue, affiliations, abstract and special message before storing, so `searchText` never holds them and no run brings them back. Accepting such a suppression schedules `ingest/talks:scrubStored`, a page-at-a-time rewrite of the stored talks and details. Until it has run, `talks.get`, `list` (and so the `.ics` feeds) and `search` apply the same scrub, and `search` leaves out a talk whose stored text still carries the name or address. Lifting one needs no walk back: the next run posts the talk as its source lists it. There is no per-talk scope yet: removing a whole talk durably is not possible.

## 3. Pipeline-owned internal tables

These are never returned by public queries.

- **fieldClaims** (append-only)

  | Field | Type |
  |---|---|
  | entityType | `organisation \| event \| team \| session \| venue` |
  | entityKey, field | string |
  | value | any |
  | valueRaw | string? — the value as the source wrote it, when it differs from `value`. For a public free-text field (D1) it holds the **unredacted original**, with any names; it is internal and never returned by a public query |
  | sourceKey, sourceUrl | string (`sourceKey` = `src-<sha1(sourceUrl)>`) |
  | sourceType | vocab `SOURCE_TYPES` |
  | retrievedAt | number |
  | lastSeenAt | number (bumped, at most daily, when the same observation is posted again) |
  | contentSha256 | string? |
  | method | |
  | extractor | rule id or model id. A public free-text claim carries the redaction step: `+redacted:v2` (checked by the LLM pass, or no names found), `+redacted:v2:rule` (the deterministic fallback), `+redacted:v2:withheld` (posted as `missing` / `not_published`). Claims posted before 2026-10-10 say `v1` |
  | promptVersion | string? |
  | evidenceQuote | string? |
  | quoteCheck | `exact \| normalised \| absent`? |
  | status, evidence | |
  | confidence | number |
  | reviewStatus | `proposed \| accepted \| rejected \| superseded` |
  | runKey | |
  | fingerprint | sha256 (`claimFingerprint` in lib/keys.ts) |
  | setAsideBy | string? — the suppression that set the claim aside (`reviewStatus: rejected`); its `value`, `valueRaw` and `evidenceQuote` are then cleared, and lifting the suppression deletes it |
  | createdAt | number |

  Indexes: `by_entity_field` (entityType, entityKey, field, reviewStatus), `by_entity_review` (entityType, entityKey, reviewStatus), `by_run`, `by_fingerprint`, `by_setAsideBy`.

  **Redaction (decision D1).** Before claims are posted, `pipeline/.../extract/redact.py` (called by `ConvexLoader.post_observations`) replaces personal names of private individuals in public free text with their role or a neutral phrase (`someone` when the text gives no role: never a role the text does not state). Public free text is every description and note, an event's and a session's `title` and `venueText`, an event's `price.text`, `sport.kitCostNote`, `trials.dates` and `chatChannels[].howToJoin`. The claim's `status` is unchanged (found / inferred); `value` is the redacted text and `valueRaw` the original. A text the step cannot make safe is posted as `missing` / `not_published` (with the original in `valueRaw`); a **title** that cannot be made safe keeps its whole event (or session) from being posted, and so does a title that was nothing but a private person's name (redacted it would read `someone`: a card row titled with a guest's name at a social); a venue that was only a name (`someone's`) is posted `missing` / `not_published`. **Titles are read in context** (review 2026-10-10; D1 is about incidental private individuals): the title of a work from a structured listing — a Camdram show ("Lola", "I Kassandra"), a talks.cam talk, a performance a society's own structured data lists — is never name-redacted; a talk's or workshop's title on a society's own programme (a term card, its website, its Instagram) that names a person names its public speaker ("Sophie von der Tann" under a card's "Speakers", "A chat with Luca Ravenna") and keeps that name, unless it is a known committee member's or a role word stands beside it; every other title and every venue reaches the model with what it is (an event's title or venue, the event's type, its listing and the start of its description), so a venue ("Kiki’s") or a film is not read as a person. Calendar feeds and free text stay strict. Names written in capitals ("IAN WALMSLEY") are candidates like capitalised ones. The load notes list, by key, the posted titles that still read "someone", for review. An event's URLs never spell a name its texts lost: an `externalUrl` that does is posted `not_published`, and an event whose source URL does (a card uploaded as `…/<guest-name>.png`) is not posted. Links to a person's profile (LinkedIn `/in/`) and links whose URL spells a redacted name are cut to their label. An event's `speakers` are published only for a `talk` or `workshop`, with the list's quote on the source, and never name an organisation's known committee member; otherwise the reading is posted `missing` / `not_published`. A free-text claim's `valueRaw` is cleared when a newer reading supersedes it (DPIA-lite R-12), so an unredacted original stays only while its reading is the current one.

  `status`, `confidence` and `fingerprint` are computed by the server; the API refuses a posted `confidence`. The fingerprint is sha256 over entity, field, canonical JSON of the value (or `!status:missingReason` for a negative claim), `sourceUrl` and `method` — not `contentSha256`, which is stored but changes on every fetch of a page with per-request tokens (the SU's `__VIEWSTATE`): re-posting the same reading of the same page is a no-op. Resolution reads only live (`accepted` / `proposed`) claims (index `by_entity_review`).
- **sources**: one row per fetched URL.

  | Field | Type |
  |---|---|
  | key, url, host | string |
  | sourceType | vocab `SOURCE_TYPES` |
  | orgKey | string? |
  | httpStatus | number? |
  | accessNote | string? — why a fetch failed, and the D3 fetch-policy overrides: `robots_override:society` (robots.txt disallowed the URL; read as a society page), `ai_optout_override:society` (its text reached the LLM despite an AI opt-out), and their `:permission` forms under a policy exception (decision D3a: the University's events programme) |
  | contentSha256 | string? |
  | lastFetchedAt | number |
  | yielded | string[] |
  | robotsVerdict | `allowed \| disallowed \| crawl_delay` — what robots.txt says for us, honestly, even when a D3 override let the fetch go ahead |
  | robotsCheckedAt | number |

  A society's own document (a PDF its website links, source-research §14 "Documents") is a `society_website` source of its own: `url` the PDF's, its `contentSha256` the file's, read under the same robots.txt and D3 rules as the site's pages.

  `SOURCE_TYPES` = su_directory, su_profile, proctors_register, sport_az, sport_club_page, sport_guide_pdf, camdram, talks_list, society_website, linktree, college_list, cucbc, playwaze, uni_events_api, ics_feed, luma, su_whatson, mailing_list_email, instagram_api, termcard, wayback, manual. URLs of `mailing_list_email` and `manual` sources are internal.
- **orgInternal**: one row per organisation.
  - Feed and source identifiers: `suOrgId`, `suSlug`, `proctorsName`, `sportSlug`, `camdramSlug`/`camdramId`, `talksListIds[]`, `icsUrls[]`, `lumaCalendarIds[]`, `googleCalendarIds[]`, `playwaze {communityId?, leagueIds[], teamIds[]}`, `cucbcClub`, `sympaList`, `ticketingUrls[]`, `instagramHandle`, `instagramBusiness` (bool), `instagramUserId`, `websiteDomain`.
  - Patched by `orgKey`; list fields **merge** (several harvesters contribute feeds).
  - Also `seniorTreasurer {name?, department?}`, `legalForm`, `emailHealth {mxOk, lastBounceAt}` and `websiteHealth {lastStatus, checkedAt, platform}`. `websiteHealth.lastStatus` is the home page's HTTP status at `checkedAt`, `0` when the site could not be reached at all (DNS, connection, robots.txt unreachable); `platform` is what the enrichment stage detected (`wordpress`, `wordpress_com`, `wix`, `squarespace`, `webflow`, `google_sites`, `github_pages`, `nextjs`, `sveltekit`, `astro`, `drupal`, `spa`, …).
  - The pipeline's identity resolver reads every organisation with these identifiers back through `POST /api/pipeline/crosswalk` (`ingest/orgInternal.ts` `crosswalk`), so keys stay stable on a machine without its local crosswalk cache.
- **harvestRuns**

  | Field | Type |
  |---|---|
  | runKey | string |
  | command | string (the CLI command, e.g. `sync --group events`) |
  | requestedStages | string[] |
  | pipelineVersion | string |
  | group? | string (the `sync --group` that ran) |
  | revision? | string (git sha or `CAMSOCS_REVISION`) |
  | status | `running \| success \| partial \| failed` |
  | startedAt | number |
  | finishedAt | number \| null |
  | stages | stage result[] |
  | warnings | string[] |
  | error | string \| null |

  `group` and `revision` are optional (widen-only, deploy.md §5): absent means "not recorded", and a blank posted value is stored as absent. Readers get a run's group from `runGroup` (`convex/runs.ts`), which falls back to parsing `sync --group <g>` from `command` for older rows and returns null for an ad-hoc `--stages` run. Each stage's result is `{name, status, inserted, updated, unchanged, skipped, error, notes, metrics?, durationMs?}`; `durationMs` is the stage's wall-clock time in milliseconds, absent when not recorded; `metrics` holds named counts beyond the four (the resolve stage's quarantine: `quarantineHeld`, `quarantineDropped`, `quarantineReview`, which the broker overview shows; the report stage's `listed`, `upcomingEvents`). A stage that stages observations counts them as `inserted`; `load` counts what reached Convex. Rows are deleted after a year (R10).
- **inboundEmails**: forwarded society list mail.

  | Field | Type |
  |---|---|
  | messageId | string |
  | receivedAt | number |
  | from | string |
  | listId, listName | string? |
  | subject | string |
  | text | string |
  | htmlStorageId | Id? |
  | attachments | `{ storageId, filename, contentType }[]` |
  | orgKey | string?, resolved |
  | senderVerified | boolean? — a trusted receiver verified the `From` domain (DKIM / DMARC); only then may the mail be attributed |
  | autoSubmitted, precedence | string? — the `Auto-Submitted` / `Precedence` headers' keywords (lower-cased, parameters cut, ≤ 40 characters), when sent; absent on mail stored before ENG-284 |
  | attempts | number? — failed attempts so far (`retry` marks); absent = none |
  | lastAttemptAt | number? — when the last `retry` was recorded |
  | extraction | `pending \| done \| failed \| skipped` |
  | extractedEventKeys | string[] |
  | extractionNote | string? |
  | bodyDeletedAt | number? — when retention emptied the body (`text`, stored HTML, attachments) |
  | purgedAt | number? — when retention reduced a mail its events cite to a stub (no sender, subject or text) |

  The inbound webhook (`POST /api/inbound/email`, source-research §16) stores each mail once per `messageId`: `from` is the `From` header as sent, `receivedAt` the `Date` header clamped to now (else the time of receipt), `listId` / `listName` from `List-Id`, the HTML body and kept attachments in storage (`extractionNote` names skipped attachments). The pipeline's `inbox` stage fetches `pending` rows, extracts, posts the events, then marks each row `done` (with `extractedEventKeys` and the resolved `orgKey`: from a verified sender only, by its list — a Sympa list on record, else a public `soc-` list `camsocs worklist` matched by short name or alias (`var/state/sympa-matches.json`, never one that contradicts the record; the note says `list <name> (matched)`), else a Mailchimp audience in the committed `pipeline/.../data/mailchimp_lists.json`, a robot suffix such as `-request` removed first — then its exact address or own domain; ENG-284, `resolve/lookup.py` `list_owner`), `skipped` (robot mail — a list's software, judged from sender, headers and subject only; not list mail; a talks.cam announcement; or no events) or `failed` (the LLM reply never validated). A transient failure is posted as the outcome `retry` (not a stored status; an outage, when nearly every mail of a run fails so, posts nothing and leaves the rows as they are): the row stays `pending`, `attempts` goes up and `lastAttemptAt` is set, `inbound/pending` passes over it for 6 hours, and the third attempt makes it `failed` (note "gave up after 3 attempts: <class>"); the internal `ingest/inbound:requeueFailed` sets failed rows back to `pending`. `inbound/summary` returns the queue as counts only, with the oldest pending mail with no failed attempt for the monitor (ENG-284). Raw mail is internal only. Before any text reaches the LLM the pipeline cuts out quoted replies, forwarded headers, signatures and list footers and redacts addresses and phone numbers (`extract/mail_text.py`). Retention (R4): a processed mail's body goes 30 days after receipt (`bodyDeletedAt`), with the quotes and originals of its events' claims; the row after 90 — a mail its events cite stays as a stub (`purgedAt`).
- **listingRequests**: submissions from the public claim / correct / remove / object form.

  | Field | Type |
  |---|---|
  | key | string |
  | orgKey | string? |
  | kind | `claim \| correct \| remove \| object \| add` |
  | submitterEmail | string |
  | role | string? |
  | message | string |
  | fields | Record? |
  | eventKey | string? — the event it is about, when sent from an event page's "Report or correct this event" link (`?event=`); never with `add` |
  | status | `open \| in_progress \| rejected \| done \| accepted \| answered`. `in_progress` (ENG-158): a confirmed plan whose job runs on the VPS; it stays on the inbox with open requests until the broker closes it, which makes it `accepted`. `answered`: a closed request (`accepted`, `rejected` or `done`) whose sender has been told the outcome; moving it there keeps `resolvedAt` and records `closedAs` |
  | closedAs | `accepted \| rejected \| done`? — on an `answered` request, what it was closed as; retention (R8) keeps the period of that status, so an answered rejection still goes after 90 days |
  | createdAt | number |
  | resolvedAt | number? |
  | outcome | `{ appliedFields?: string[], suppressionKeys?: string[], eventsWebsite?, acceptedAt }`? — what accepting it did; `eventsWebsite` is the website the scraper now reads for the listing (ENG-158) |
  | notifications | `{ channel, ok, error?, at, attempts? }[]`? — where the new-request notification went (ENG-104) |
  | draft | object? — the request agent's draft (ENG-126, `convex/lib/requestDraft.ts`): `state` (`ready \| failed`), `at`, `attempts`, `model?`, `promptVersion?`, `error?`, `summary?`, `concerns?`, `checks?` `{ domain, cam, listed, siteDomain }`, `corrections?` `{ field, text, current?, reason? }[]` (checked editor text), `removal?` `{ scope, fields?, address?, name?, eventKeys? }`, `dropped?` `{ field, reason }[]`, `reply?`, `eventsSource?` `{ url, website, check? }` (ENG-158: the society's events page as the request gives it, its home page derived by code, and the agent's site check `{ state, at, attempts, error?, ownSite?, tiedBy?, pages?, eventCount?, events? { title, startsAt, venue? }[], notes? }`). Pre-fills the accept dialogs; never applied without the broker's confirm. Cleared by "Redraft" and by retention with the request's contents |
  | job | object? — the work a confirmed plan started on the VPS (ENG-158, pipeline `request_jobs.py`): `state` (`queued \| running \| done \| failed`), `website`, `queuedAt`, `startedAt?`, `finishedAt?`, `attempts`, `error?` (a stage name or error class), `eventCount?` and `events?` `{ title, startsAt }[]` (the listing's upcoming public events after the load), `readCount?` (what the run staged from the site). Index `by_job_state`. Removed with the request's contents by retention |
  | purgedAt | number? — when retention reduced an accepted correction (which its owner claims cite) to a stub without the submitter's address, message, fields, draft or job |

  Submitted through the public `listingRequests.submit`, which the form reaches through the site's BotID-checked `POST /api/request`; once `REQUEST_FORM_SECRET` is set on a deployment only that route's calls are accepted (ENG-37) (validated, length-limited; ENG-35 limits: per address 5 an hour and 20 a day; per listing and budget 10 an hour and 20 a day; overall, claims, corrections and additions 200 an hour and 600 a day, removals and objections their own 300 an hour and 1,000 a day so a flood of the others never shuts the GDPR route; a listing's first 2 requests of a budget in a day may go past the overall cap, by at most 100 an hour and 300 a day in all). The submitter's address is not verified (the broker inbox says so). Index `by_kind_createdAt` besides those below.

  **`websiteSources`** (ENG-158): `{ orgKey, url, eventsUrl?, requestKey?, createdAt }`, index `by_orgKey`, one row per listing: a society website the broker confirmed on a listing request, or the operator's coverage research found and checked (`research.apply`, docs/coverage-research.md; no `requestKey`, never replacing a request's row), which no register may state. The scraper reads the list (`POST /api/pipeline/requests/websites`) next to the register-stated websites. Internal; holds no personal data and is kept until replaced.

  **Accepting** (`convex/broker/listingRequests.ts`):
  - a claim or correction (`acceptCorrections`): the broker picks the fields and types the values (`webapp/lib/owner-corrections.ts`); each becomes an `owner_submitted` claim (status `owner_confirmed`, confidence 1, precedence over every harvested reading) through the claims ingestion itself — `sourceUrl` `request:<key>` (internal, never shown), `sourceType` `manual`, `evidence` primary, `retrievedAt` the submission. Never a direct edit; one refused value refuses them all;
  - a removal or objection (`acceptRemoval`): one or more `suppressions` (below), enforced at once.

  Retention (R8): rejected requests are deleted 90 days after rejection, the rest 2 years after resolution; suppressions stay.
- **listingRequestSubmits**: `{ budget: "removal"|"other", orgKey?, submittedAt }`, indexes `by_budget_submittedAt`, `by_orgKey_budget_submittedAt`, `by_submittedAt`. One stamp per accepted listing request, which the form's limits count (`convex/listingRequests.ts`) instead of reading the requests themselves; no address and no text, rows pruned after a day. Not pipeline-owned and never read by a public query.
- **signInLinkSends**: `{ emailHash, clientHash?, sentAt }`, indexes `by_emailHash_sentAt`, `by_clientHash_sentAt`, `by_sentAt`. The throttle for the `@cam.ac.uk` sign-in link (`convex/authEmail.ts`): one row per link sent, the address only as a sha256 of its normalised form and the caller's IP only as a sha256, rows pruned after a day. Limits per address, per client and overall; an address that has signed in before is never refused by the overall cap. Not pipeline-owned and never read by a public query.
- **storedFiles**: `{ sha256, storageId, contentType, size, createdAt }`, indexes `by_sha256`, `by_storageId`. Our own copies of logos, event images and termcards, uploaded through `/api/pipeline/files` (≤ 2 MB; PNG, JPEG, WebP, GIF, AVIF or PDF, checked against the bytes; never SVG) and de-duplicated by content. The pipeline remembers which bytes a deployment already stores (`var/state/stored-files.json`) and does not upload them again. A file is deleted with its row when retention deletes the last event showing it and no logo uses it (R3).
- **suppressions** (indexes `by_key`, `by_orgKey`, `by_scope`): what accepted removals and objections took off the site, kept indefinitely so no harvest brings it back (retention.md R8, `convex/lib/suppressions.ts`).

  | Field | Type |
  |---|---|
  | key | `sup-<sha1(scope:orgKey:field:valueHash:personKey[:eventKey])>` |
  | scope | `organisation \| field \| contact \| person \| event \| name` |
  | orgKey | string? — the listing (for `contact` / `person`: where it was found; for `event` / `name`: the request's listing, if any) |
  | field | string? — `field`: an organisation field (not `name`, not `isCounterpart`) |
  | valueHash | string? — `contact`: sha256 of the trimmed, lower-cased address; `name`: sha256 of the name's normalised words (accents dropped, lower case, letters only; two to five words). The address or name itself is never stored |
  | personKey | string? — `person`: the broker `people` key |
  | eventKey | string? — `event`: the event's key |
  | outreachSuppressed | boolean? — `organisation`: enforcing it turned the listing's outreach off |
  | requestKey, requestKind | string? — the request that asked for it |
  | createdAt | number |

  Enforced in three layers. **On acceptance**: `organisation` hides the listing and suppresses it from outreach; `field` sets the field's value claims aside (`reviewStatus: rejected`, `setAsideBy`, value, original and quote cleared) and records a manual negative claim (`missing` / `not_published`, source `suppression:<key>`); `contact` does the same for every claim of the listing whose value carries the address, then — a page of the claim log at a time (`ingest/suppressions:setAsideAddress`) — sets aside every other claim, of any listing, event or session, that carries it; `person` deletes the broker row; `event` deletes the event (claims, organiser links, row) and refuses it from then on; `name` sets aside, a page at a time, every claim that names the person (a run of capitalised words whose normalised form hashes to it). **In the pipeline**: the load reads the list (`POST /api/pipeline/suppressions`) and filters before posting (`pipeline/.../suppressions.py`; addresses are cut out of free text as `[address removed]`, names as `[name removed]`, a speaker of that name is dropped, and a suppressed event is not posted). **In Convex**: every ingestion route refuses what slips through (claims, relationships, event organisers, `orgInternal`, broker inferences), and the public projection strips it (§7) — a suppressed address is cut out of every public text of events, cards, sessions and listings, and out of every conflict reading, whatever the stored rows still say. Lifting a suppression (`broker.suppressions.lift`) deletes the set-aside claims (they kept no value; the next harvest records those readings afresh) and withdraws its negative claims; a lifted listing stays hidden until the broker shows it, but outreach, which the suppression turned off (`outreachSuppressed` on its row), is turned back on.
- **coverageSnapshots** (index `by_scope`): `{ scope: "directory", stats, rows, startedAt, computedAt }` — the directory's coverage (listed organisations by level / status / type, headline and per-field counts, most-missed tracked fields; `webapp/lib/broker/coverage.ts`), folded over every organisation a page at a time by `convex/coverage.ts` after each run, daily and on request. The broker overview reads it; no browser folds the rows.

## 3a. Member tables (private to each member, ENG-272)

Written only by the signed-in member through `convex/formals.ts`; the user id always comes from the session. Record-of-processing P13, retention R15.

- **formalEntries** — one row per member and college: `userId`, `collegeKey` (colleges.json `key`), `attended`, `visits` (0–200; `attended` ⇔ `visits ≥ 1`), `visitedOn` (`YYYY-MM-DD` or null), `notes` (≤ 2,000), `updatedAt`. Index `by_userId_and_collegeKey`. No host or guest names (unlike the Cambridge Tracker's `formalEntries`).
- **formalProfiles** — one row per member: `userId`, `displayName` (null or 2–24 chars, refused when it looks like an email, a web address or a CRSid), `onLeaderboard` (off by default; joining needs a verified `@cam.ac.uk` member), `homeCollegeKey`, and the denormalised `colleges` / `visits` / `reachedAt` the leaderboard sorts by, refreshed on every entry write. Indexes `by_userId`, `by_onLeaderboard_and_colleges_and_visits`.
- `formals.eraseMine` deletes both at once.

## 4. Broker tables (private)

These live under `convex/broker/*` and every function calls `requireBrokerUser`.

- **people**

  | Field | Type |
  |---|---|
  | key, name, orgKey, role | string |
  | academicYear | e.g. "2026-27" |
  | startDate | string? |
  | staleAfter | ISO date (next handover; default the next 30 June after the person was first seen — a later sighting of the same page never moves it forward, unless the source states a later academic year). First-name-only committee members are kept too (D2) |
  | stale | boolean (derived daily: `staleAfter` has passed) |
  | sourceUrl | string |
  | seenAt | number |
  | publicLinks | `{ platform, url }[]` |
  | consentBasis | `public_source \| consent \| legitimate_interest` |
  | consentRecord | `{ recordedOn, evidence }?`: how explicit consent was recorded (date, where the record is kept); set only in the dashboard, and required before an officer of a sensitive society is held on `consent` (below) |
  | method | `parser \| llm` rows are pipeline-owned; `manual` rows are never overwritten by the pipeline |
  | notes | string? |
  | archived | boolean |

  A person may also appear in a public listing, but only by role and never by name, unless the organisation itself publishes the name *and* we have consent. That is out of scope for v1, which is why `people` is private. First-name-only committee members from public pages are kept here too (decision D2, 2026-10-08), with the same `staleAfter`.

  Retention (R5, `convex/retention.ts`): once `staleAfter` has passed, the broker's own (`manual`) rows are archived for a 30-day grace in which the broker may extend `staleAfter`; 30 days after it every row is deleted, unless `consentBasis` is `consent`, and its key and academic year are kept in **expiredPeople** (`{key, academicYear, deletedAt}`, index `by_key`) so the pipeline does not add it back from a page that still lists last year's committee — only a reading that states a later academic year does. A person removed on request is never re-added (§3 `suppressions`, scope `person`), by the pipeline or by hand: the dashboard's `create` and `update` refuse a suppressed person key or name, and anyone at a suppressed listing.

  Officers of **sensitive societies** (categories `faith`, `politics_debate`, `cultural_international`, `identity_wellbeing`, or the `lgbtq` audience; `webapp/lib/broker/sensitive.ts`) are kept under Art 9(2)(e) only as the society's own website lists them (DPIA-lite §5, ENG-42). A manual entry or edit for them needs a `sourceUrl` on the organisation's recorded `website` (same host, `www.` aside; on a shared host such as a college site, a Google Site or an SRCF user folder, inside the recorded folder too), no `publicLinks`, no `notes`, a `staleAfter` no later than the next 30 June and never moved later, and `consent` only with a `consentRecord` (`convex/broker/people.ts`). These checks run on writes; `list` marks a stored row that breaks them (`sensitiveProblem`, "needs review") and the internal `coverage.sensitiveOfficers` counts such rows.
- **orgBrokerProfiles**: one per organisation.

  | Field | Type |
  |---|---|
  | orgKey | string |
  | needs, offers | `{ item: vocab NEED_OFFER_ITEMS, status: "inferred"\|"confirmed"\|"rejected", evidenceQuote?, sourceUrl?, method?, updatedAt }[]`. The pipeline's inferred list replaces its previous inferred entries; the broker's verdicts (`confirmed`, `rejected`) are never touched, and a rejected item is never re-inferred (a tombstone, hidden in the UI) |
  | optIns | `{ openToSponsors?, openToCollaborations?, careersEvents? }` (unknown until phase 2) |
  | pecrSubscriberType | `individual \| corporate \| unknown` |
  | suppressed | boolean |
  | ethicsFlags | string[] |
  | sponsorNotes | string? |
  | pastSponsorKeys | string[], mirrors `relationships` |
  | notes | string? |

  `NEED_OFFER_ITEMS` = sponsorship, speakers, co_hosting, venue, members, volunteers, media_coverage, funding, mentoring, expertise, equipment, careers_access.
- **coverageConfirmations**: recorded absences for the coverage page (`/dashboard/coverage`, `webapp/lib/broker/society-coverage.ts`). One row per organisation and item: the broker checked the society's own channels, or the society told us, that it has **no** such item (no Instagram, no website, no mailing list). Index `by_orgKey_item`. Deleted with its organisation (`ingest/purge:removeEntity`). Broker-only (`convex/broker/coverage.ts`); never in a public projection, and not a claim: a missing field's `meta` is unchanged.

  | Field | Type |
  |---|---|
  | orgKey | string |
  | item | a confirmable coverage item (`CONFIRMABLE_ITEMS`: email, website, instagram, facebook, mailingList, chatChannels, contactFormUrl, joinUrl, membership, trials, logo, accessibilityNote, sessions, termcardUrl, sport.kitCostNote) |
  | method | `manual \| owner_submitted` |
  | note | string? (≤ 500; how we know, no names of people) |
  | evidenceUrl | string? (http(s)) |
  | reviewAfter | ISO date: the first 30 June after the day the record was made or updated |

  **Coverage states.** The page reads each item of each listed organisation as one of: `confirmed` (found / owner_confirmed / manual), `likely` (inferred / conflicting), `none` (a current record here), `none_stale` (a record past `reviewAfter`: check again), `searched` (`missing` with `not_found`, `not_published`, `access_restricted` or `unreachable`; a socials list without that platform; a personal address only), `unchecked` (`not_attempted`), `withheld` (removed at the society's request: the suppression's negative claim, `sourceUrl` `suppression:…`; neither known nor open, and never recorded as none) or `not_applicable` (also when the field registry's `applies` is false and only an old negative reading remains). Two items are counted, not claimed: `sessions` (any stored session: confirmed; none: unchecked) and `upcomingEvents` (an upcoming, uncancelled event it hosts or co-hosts that is not members-only: confirmed; none: searched). The `termcardUrl` item is also confirmed without a value when one of the society's events of the current or next term (from 1 September, 1 January or 1 April to the end of the next term) was read from a public calendar feed it publishes (`google_calendar`, `ics`, `luma`, and the event's `sourceUrl` is one of its own feeds in `orgInternal`): its schedule is published and read. Known = confirmed + likely + none; open = none_stale + searched + unchecked. A `missing` reading is never a confirmed absence: a page that does not list an Instagram is not proof there is none. A value found after an absence was recorded wins, and the row lists the item as `contradicted` until the record is withdrawn.
- **interactions**

  | Field | Type |
  |---|---|
  | key | string |
  | date | number |
  | orgKey, personKey | string? |
  | channel | `email \| meeting \| call \| message \| event \| other` |
  | summary | string |
  | nextStep | string? |
  | followUpOn | ISO date? |

  Indexes `by_key`, `by_orgKey_date`, `by_followUpOn`, `by_date`. Retention (R6): an interaction 3 years old whose organisation has had none since is deleted.
- **introductions**

  | Field | Type |
  |---|---|
  | key | string |
  | partyA, partyB | `{ orgKey?, personKey? }` |
  | reason | string |
  | date | number |
  | status | `idea \| proposed \| sent \| accepted \| met \| declined \| stale` |
  | outcome | string? |

  Indexes `by_key`, `by_status_date`, `by_date`; deleted 3 years after `date` (R6).

## 5. Taxonomy: CATEGORIES (our own; the SU's 7 are mapped onto these)

| Key | Label | SU mapping (non-exclusive) |
|---|---|---|
| academic | Academic & Subject | Academic Life |
| science_tech | Science, Tech & Engineering | Academic Life / Skills |
| careers_professional | Careers & Professional | Skills & Professional Development |
| entrepreneurship | Entrepreneurship & Innovation | Skills & Professional Development |
| arts_creative | Arts, Design & Creative Writing | Creative & Media |
| music | Music | Creative & Media |
| theatre_film_dance | Theatre, Film & Dance | Creative & Media |
| media_publishing | Media & Publishing | Creative & Media |
| cultural_international | Cultural & International | Cultural & Faith |
| faith | Faith & Belief | Cultural & Faith |
| politics_debate | Politics, Debate & Law | Political & Causes |
| causes_volunteering | Campaigns, Charity & Volunteering | Political & Causes |
| identity_wellbeing | Identity, Community & Wellbeing | Cultural & Faith / Hobbies |
| sport | Sport & Fitness | Sports & Activities |
| outdoors | Outdoors & Adventure | Sports & Activities |
| hobbies_games | Hobbies, Games & Food | Hobbies & Interests |

Assignment (pipeline stage `classify`, `pipeline/.../classify/`), per organisation and per field, in this order:

1. **Sources.** A value a source claims is never overruled: the Sports Service's clubs are `sport` (a deterministic rule, data-model's own), CUCBC's clubs `sport`, Camdram's entries `theatre_film_dance` (with `music` or `media_publishing` where Camdram's entry is a music or film society or a station, source-research §5), and the website enrichment's model reads the rest of a site.
2. **Rules** (`inferred`): a sport, a religion or chaplaincy, a country / nationality / language community, an ensemble, drama / film / dance or a publication / station in the name gives the category (at most three).
3. **The bulk model** for organisations still without categories: 1–3 categories from the organisation's own texts (its SU profile, Camdram or Sport page, the registers' names), the SU category a hint only. A list is `found` only when every item's verbatim quote is on a text **and names its category** ("our orchestra" for music; `classify/llm.py` `names_category`); otherwise the mapping is a judgement and the list is `inferred`.

`activityTypes`, `audiences`, `languages` and `tags` follow the same order (a sports club trains and competes, a theatre company or an ensemble performs; audiences only as a name or text states them; tags are always `inferred`). For a society the SU or the Proctors register, `orgType` and `level` default by rule to `society` at `university` level (`inferred`), or `college_club` at `college` level with the college's `collegeKeys` when its name names a college, or `department` level when it names a department or faculty; a name that says journal / magazine / review, or a description whose first sentence says the society *is* a newspaper or magazine (its register text, or a verbatim quote of its own website: "TCS is an online and print magazine"), gives `media`. Names that may be another kind of thing (a trust, a corps, a chaplaincy, a hub) are asked of the model, whose quoted answer replaces the rule's. Every value the stage no longer claims is restated `missing` / `not_found` from the same record and method, so it never lingers or conflicts.

## 6. Derived fields

These are computed in Convex by `convex/derive.ts`, which runs on ingest and from a daily cron.

- **status**
  - `archived` if the organisation is marked `defunct`, with one exception: an SU profile's "no longer active" notice (a `defunct` claim from `su_profile`, not set by hand) speaks for that SU listing only, so it yields to a current-year registration with any other register (the Proctors' register, the Sports Service, CUCBC). On 2026-11-29 the first run of ENG-286 archived 105 societies, 28 of them still on that morning's Proctors register (26) or Sports Service list (2, among them CUCC, whose old SU organisation 12533 had closed); this rule keeps those `active`. The classify stage applies the same rule (`OrgProfile.defunct`), so their `orgType` and `level` stay classified.
  - `active` if `lastActiveAt` falls within 180 days, or if the organisation is on a register for the current academic year (`registrations.*.registered` with `year` equal to it, or with no `year` but reported by a claim retrieved in it). The registers that count are those that list only the current year's groups: the SU directory, the Proctors' register, the Sports Service and CUCBC (`currentYearRegisters(profile)` in `convex/lib/derived.ts`; Cambridge's list is `CAMBRIDGE.currentYearRegisters` in `webapp/lib/campus/profiles/cam.ts`). **A Camdram listing alone does not count** (ENG-36, 2026-11-03): Camdram keeps every society that ever put on a show, so before this every Camdram-listed group was `active`. A theatre group's Camdram shows count as activity through its events (`lastActiveAt`), like any group's; a group listed only on Camdram, with no event, is `unknown`. On 2026-11-03 this moved 64 groups from `active` to `unknown` (750 / 50 / 0 → 686 / 114 / 0 active / unknown / dormant, estimated from the public data of all 800 listed groups); none is `dormant` until events older than 180 days exist (from about April 2027), since event history starts in October 2026. Statuses are re-derived by the daily cron (`derive-daily`) and by the weekly full run (`sync --group full`, `derive=True`; `camsocs derive` does it at once).
  - `dormant` if the last activity was more than 180 days ago and there is no current registration.
  - Otherwise `unknown`.
  - Academic years turn over on **1 July** (London), e.g. `2026-27` runs 1 Jul 2026 – 30 Jun 2027.
- **lastActiveAt**: see §2 (never an event the organisation only takes part in).
- **missingFields**: the *tracked* fields (the ones worth asking a society about: description, contacts, socials, membership, categories, sport basics, …; `tracked` in fields.ts) whose status is `missing`. Empty for counterparts.
- **searchText**: name, aliases, short name, short description, tags and category labels, lowercased.
- **emailType**: from `email` (§2).
- **termWeekLabel**: `MT26 Wk 3` / `LT27 Wk 1` / `ET27 Wk 1`; Week 1 starts on the first Thursday of Full Term, Week 0 is the week before; none outside Week 0 … the last day of Full Term (the last week ends with Full Term, source-research §19).
- **event confidence / lastSeenAt**: §2.
- **event stream** (ENG-31): `university` or `society`, §2 `stream`.
- **event seriesKey** and the `eventSeries` rows (ENG-282): §2 "Recurring series".
- **staleAfter** for people, which defaults to the next 30 June; **stale** turns on once it has passed.

## 7. Public projections

Implemented in `webapp/convex/lib/projections.ts`; the projections are the `returns` validators of the public queries, so nothing else can leave.

- **Hidden organisations** (`hidden: true`) are absent from every public query: no card, `getBySlug` null, dropped from event organisers and relationship counterparts; an event whose every organiser and co-host is hidden is not shown, and `events.list` with a hidden organisation's key lists nothing.
- **Suppressions** (§3): a suppressed listing's `getBySlug` is null even if not hidden; a suppressed field reads `missing` / `not_published` with no value; a suppressed address is dropped from `email` / `roleEmails` and replaced by `[address removed]` in free text — whatever the stored row says.
- **orgPublic** removes `orgInternal`, the broker data, `searchText`, and any `meta.sourceUrl` (and conflict reading) from an internal source (`mailing_list_email`, `manual`) or that is not `http(s)`, and keeps the rest. A `conflicting` field whose other readings are all removed shows its winner's own status (`winnerStatus`), never a promotion to `found`. A `personal_crsid` email is removed (its meta reads `missing` / `not_published`), personal role emails are dropped, and the mailing list shows only `platform` and `signupUrl`. Stored logos become URLs.
- **eventPublic** (and its list form **eventListItem**, the same gate without description, speakers, price, image or `meta`, for `events.list` and a profile's events) is `visibility === "public"`; both carry `hosting` (`hosts` for a row written before D6) and, only for a `takes_part` event, its `http(s)` `externalUrl`; both carry `fromUniversity` (ENG-24), derived here at every read: `source === "uni_events_api"` with no `organiserKeys` and no `coHostKeys` (the stored, indexed copy is `events.stream`, ENG-31, which only selects rows), the University's own listing, shown as "University of Cambridge" and never as a society's event; `cam_only` needs a verified `@cam.ac.uk` session (or the broker); `members_only` is never shown. A mailing-list event has no `sourceUrl`. Organisers are resolved to `{key, slug, name, role}`.
- **relationships**: only `visibility === "public"` edges, with the counterpart's name and the `http(s)` evidence URLs.
- **Counts and times, not rows.** Three public queries read past the gate but return only a number or a yes/no: `events.restrictedCount` (how many `cam_only` events the viewer cannot see, for the sign-in prompt — deliberately coarse: text, type, category and college filters are ignored and the window is widened to whole London weeks, at least four with an organisation, so the count cannot spell out titles or bisect start times) `runs.lastHarvest` (the finish time of the last run that wrote data; nothing else from `harvestRuns`), and `events.exists` (ENG-20: whether an exact event key would be shown to a verified `@cam.ac.uk` viewer, for the 404 gate in `proxy.ts`; true for a `cam_only` event whatever the viewer, so an anonymous caller learns that a Cambridge-only event exists for a key it already holds (before ENG-20 an unknown key and a `cam_only` key gave the same "not available, sign in" page) and nothing else — no title, time or host; keys are sha1 digests and cannot be enumerated, and `members_only`, withdrawn, suppressed and all-hosts-hidden events are as absent as unknown keys).
