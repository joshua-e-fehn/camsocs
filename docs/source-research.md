# Source research

> **Campus: Cambridge (`cam`).** This file is the Cambridge campus's source research (`docs/campuses/cambridge.md`, decision D8); it stays at this path because code and docs cite its sections as `§N`. Another campus gets its own file under `docs/campuses/`.

Code cites the sections here as `§N`. All facts below were checked on **2026-10-07** unless stated otherwise. The full evidence, with URLs, is in `research/2026-10-07-landscape-brief.md` (abbreviated LB below).

**Rule:** before a harvester for a source is written or changed, its section here is re-verified live. Record the robots.txt verdict (quoted, with date), the terms, the rate limit, the fields it yields and the traps.

## Global rules

- **User-Agent:** `camsocs-bot/0.1 (+https://camsocs.uk/about)`. It contains no personal email.
- **robots.txt:** checked per host, with our User-Agent, before the first fetch of each run. `Crawl-delay` is honoured. It is honoured on every page except society pages and feeds (below).
- **Fetch policy (decision D3, 2026-10-08; `pipeline/.../sources/policy.py`).** Every fetch carries a purpose.
  - A `general` fetch honours robots.txt and every AI opt-out.
  - A `society` fetch may override a robots.txt **disallow**, and an AI opt-out for LLM use (an AI crawler blocked by name, `Content-Signal: ai-input=no`, a `noai` page). It may do so only for these URL classes:
    - a society's, club's, JCR's or MCR's own website (declared by the caller);
    - a society's Linktree page;
    - a Google Calendar public ICS feed (`/calendar/ical/<id>/public/…`) a society links;
    - a Cambridge SU `/asset/` file linked from a society's profile (logos, termcards);
    - a college / JCR / MCR society-list page (declared by the caller).
  - **Never overridden:** talks.cam and tbc.xyz (their AI-agent blocks always hold), a robots.txt that cannot be reached at all (the host is down: `unreachable`), and hosts that are never a society's page: the University's central, Sport and Proctors' sites, `*.admin.cam.ac.uk` (no society class there; a policy exception still can apply, below), government and public-service sites (`gov.uk`, `mod.uk`, `nhs.uk`, `police.uk`, `parliament.uk`: a unit's page there, such as the Officers' Training Corps on army.mod.uk, is the government's, checked 2026-10-09), national or parent organisations a Cambridge branch links (`NATIONAL_DOMAINS`: cmf.org.uk, uccf.org.uk, msf.org.uk, ewb-uk.org, communist.red, 180dc.org, …; review 2026-10-10), search engines, X / TikTok / YouTube / Threads, link shorteners. A college's or department's own site on cam.ac.uk (`www.clare.cam.ac.uk`, `www.educ.cam.ac.uk`, `neuroscience.cam.ac.uk`) is never a society's *website*; a JCR's, MCR's or society's site there is a sub-site (`mcr.clare.cam.ac.uk`, `www.jcr.corpus.cam.ac.uk`), and a college's society-list page stays a college society list.
  - **One site per declaration.** A declared class (a society's website, a college society list) is bound to the registrable domain of the URL the caller declared (`FetchPurpose.bound_to`): a redirect to another domain, or a file a page links on another host (a termcard on a shop's CDN), is read under that host's own robots.txt and AI opt-outs.
  - **Policy exception (decision D3a, 2026-11-02).** A decision may name paths that are read although their robots.txt disallows them. Each is one row of `policy.POLICY_EXCEPTIONS` (exact host, path prefixes, the decision and its date, and for what: fetching and/or the model reading the text); it applies whatever the fetch purpose, and every other path on the host keeps its robots.txt. Today: the University's events API and event images on webservices.admin.cam.ac.uk (§10).
  - **Never fetched,** whatever robots.txt says: Instagram, Facebook, LinkedIn.
  - **What an override changes:** nothing but the robots / AI verdict. The User-Agent, Crawl-delay, the minimum interval, one request per host, no cookies, login walls and 401/403 all hold.
  - **Provenance:** the `sources` row keeps the honest `robotsVerdict: disallowed` and says `accessNote: robots_override:society` (or `robots_override:permission` under a policy exception). Text that reached the LLM only because of an override is marked `ai_optout_override:society` (or `ai_optout_override:permission`). The cache never serves a society override's copy to a general fetch; a policy exception is keyed by URL, so its copies serve every purpose.
- **Requests:** one at a time per host, at least 1 s apart.
- **Public addresses only (review 2026-10-10).** URLs come from pages anyone can edit, and the scheduled runs sit on a host beside other services (D5). Before any request — robots.txt and every redirect hop included — the host is resolved; a URL whose host is a local name or resolves to any loopback, private, link-local, CGNAT, multicast or reserved address is never fetched (`disallowed_by_robots`, the reason in its detail), and the connection itself is made only to an address checked again at that moment (`sources/base.py`).
- **Never decoded:** obfuscated emails (Cloudflare email protection, script-hidden addresses).
- **Never fetched:** Raven-gated, members-only or 403 pages.
- **Instagram, Facebook, LinkedIn:** store the link only. They are fetched only through the official Meta Business Discovery API (§17).
- **talks.cam and tbc.xyz:** their robots.txt blocks AI agents by name. No AI agent fetches their pages, talks.cam's content is parsed deterministically, and no fetch purpose overrides either host. tbc.xyz is not used. talks.cam text reaches a model in one place only: the `locate` stage, which reads the stored text back from Convex to work out the venue (decision D13, §23).
- **Names in public text (decision D1):** personal names of private individuals in public free text — descriptions and notes, event and session titles, venues, price notes — are replaced by roles before publishing (`pipeline/.../extract/redact.py`, prompt `redact_names_v2`). The original stays internal (`fieldClaims.valueRaw`). Published speakers of talks and workshops stay named. Titles are read in context (review 2026-10-10): a Camdram show's or a talks.cam talk's title is a work's name and is never redacted, a talk's title on a society's own programme names its speaker, and other titles and venues reach the model with what they are (data-model §3). talks.cam text is redacted by the deterministic rule only. A calendar entry that books a room is not an event (`events/checks.py` `is_booking`), and feed text keeps only the organisation's own addresses (`events/common.py` `withhold_personal_contacts`).
- **Raw caches** go under `var/cache/` and are never committed.

## §1 Cambridge SU "Find a Society"

**Location and size**
- Directory: `https://www.cambridgesu.co.uk/opportunities/societies/`. It is one server-rendered page listing 590 entries.
- Profiles: `/organisation/{id or slug}/` (144 of the 590 directory links use a slug).
- Platform: MSL.

**Fields**
- From the directory (`li[data-msl-grouping-id]`, each preceded by its `li.msl-gl-logo`):
  - name;
  - logo;
  - one of 7 categories (`dd.msl-gl-attribute`; one entry reads "Not categorised");
  - a stable `data-msl-grouping-id`, the society's id. (`data-msl-organisation-id` is the SU's own id, 6021, on every entry.)
- From the profile:
  - email (`a.socemail`, a `mailto:`);
  - Instagram, Facebook and X icons (`a.msl-icon` with `socinstagram`, `socfacebook`, `soctwitter`);
  - short description (`.grp-shrt-desc`, at most 200 characters) and long description (`.grp-lng-desc`, HTML);
  - website (`a.msl_web`);
  - resources (`.msl-resourcelist`, links to `/file/<org>/<name>/`), sometimes a termcard.

**robots.txt** (fetched 2026-10-07 with our User-Agent; no `Crawl-delay`)
- The `User-agent: *` group disallows `/photos/ /advertclick/ /login/ /pagestylesheet/ /stylesheet/ /skins/ /resourcehandler/ /edit/ /search/ /asset/ /account/ /Shibboleth.sso /sso/`.
- `/organisation/`, `/opportunities/` and `/file/` are allowed.
- **Every logo lives under `/asset/Organisation/<id>/…`.** Until 2026-10-08 logos were never downloaded (`logo` `missing` / `access_restricted`). Under D3 an SU `/asset/` file linked from a society's listing may be fetched with the society purpose: the logo is staged as `{sourceUrl}`, the load stage stores our own copy (never a hotlink), and the directory observation's access note says `logo: robots_override:society`.

**Terms and decision**
- Societies consented to publication by the SU. No reuse licence was found.
- **Decision 2026-10-07:** scrape the full profiles (Joshua's choice).

**Harvester** (`sources/su.py`, stage `su_directory`; re-verified live on 2026-10-07)
- One request per profile, at least 1 s apart. A profile fetched within the last 20 hours is served from the cache.
- Measured on the full crawl of 590 profiles:

  | Channel | Profiles |
  |---|---|
  | Email | 424 (71.9%) |
  | Instagram | 514 (87.1%) |
  | Facebook | 338 (57.3%) |
  | X | 96 (16.3%) |
  | Website | 350 (59.3%). Linktree, LinkedIn and Facebook URLs typed into the website slot count as socials. |
  | Short description | 372 (63.1%) |
  | Long description | 494 (83.7%) |

- Email kinds: `@cambridgesu.co.uk` 137, webmail 118, own domain 82, legacy `@cusu` 50, SRCF 16, personal CRSid 11 (withheld), college domain 6, `lists.cam.ac.uk` 4.
- Logo file names record the form the logo was uploaded with, and when. Example: "Society Handover Form 2026-27__Logo__<n>_2026-08-14-16-09__…".
  - Counts: 390 for 2026-27, 63 for 2025-26, 1 for 2024-25.
  - New registrations read "New Society_ Register Here (2025-2026)".
  - `registrations.su.year` is claimed only when that year is the current academic year. An older form's logo was simply never replaced, and the listing itself shows current registration.
  - The upload stamp is claimed as an `inferred` `lastActiveAt`.

**Traps**
- 390 of the 590 logos are named "Society Handover Form 2026-27".
- 50 entries still use legacy `@cusu` emails.
- Some content is stale and dates from 2020, termcards especially ("Michaelmas 2020 Term Card"). A termcard titled for an earlier academic year is ignored; an undated one is claimed as `inferred`.
- 37% of entries have no short description and 17% have no long description.
- **The Join widget is login-gated on every profile** ("Please log in to join this organisation."). The login page is never fetched. Since 2026-12-03 `joinUrl` is the profile URL itself, as secondary evidence, so a society's own join link outranks it.
- **An MSL mailing-list widget** (`mailinglist_chkLists`, 4 profiles) lists internal SU voter groups, with the name of the person who created each one. It is never read.
- Descriptions contain:
  - personal CRSid addresses (withheld, replaced by a marker);
  - chat invite links (withheld);
  - sometimes officers' first names, which no rule can detect: the D1 redaction (LLM pass) replaces them with roles before publishing.
- A few profiles embed the SU's own event list (`.soc-event-list`, dates without a year). Those events belong to the SU What's On harvester (§12), not here.
- Some description links are wrapped in Outlook SafeLinks. They are unwrapped from their own query string, never followed.
- A test entry ("Test Soc", SU id 16109) is listed like any society. An operator's `manual` claim (`pipeline/resolve-decisions.json`) marks it `defunct`, so it is not listed.
- A closed society's profile answers HTTP 200 with an error page, "Sorry, there was a problem" / "<Name> is no longer active.", and the society drops off the directory (ENG-286; 9 of 120 checked profiles in November 2026). The stage re-reads the profile of every SU id the crosswalk knows that the directory no longer lists; that sentence is a primary `defunct` claim, so `status` is `archived` unless another register that lists only this year's groups still lists the society (an old SU profile can close while the group stays on the Proctors' register or the Sports Service list: 28 of the first 105, 29 Nov 2026; data-model §6). A readable profile posts a `missing` `defunct` reading, the newest from the same source, so a revived society comes back without an operator.
- Resources (where termcards live) are served under `/asset/` and `/resourcehandler/`, both disallowed for every crawler, and the resource page itself errors for anonymous requests (checked 2026-10-07). Profiles link them as `/file/<id>/<name>/`, which redirects to the login page (seen 2026-10-08). Under D3 these cards are fetched with the society purpose; the login redirect is never followed, so they are recorded `access_restricted` (§21).

## §2 Proctors' register

**Location and size**
- `https://www.proctors.cam.ac.uk/clubsandsocs/registered-societies`
- 303 entries, as static Drupal HTML (`li[data-list-item-id]` inside the page's prose block).

**Fields**
- Name plus at most one link.
- No email, category or description.
- Names are written in sorted form: "African Caribbean Society (CU)", "Building Bridges … Society (The)", "AI in Law Society (CU, CUAILS)". The harvester (`sources/proctors.py`, stage `proctors_register`):
  - moves the qualifiers to the front ("Cambridge University African Caribbean Society");
  - keeps the name as published as `value_raw` and `proctors_name`;
  - passes acronyms to the resolver as aliases;
  - claims the full name when it names Cambridge, and those acronyms, as public `aliases` (secondary): the SU's shorter name usually wins `name`, and the webapp's titles and JSON-LD `alternateName` use the full name (SEO audit 2026-11-02, decision G2).
- Links on 2026-10-07:

  | Kind | Entries |
  |---|---|
  | Own website | 106 |
  | Social (Facebook, Instagram, LinkedIn, Linktree, WeChat) | 105 |
  | SU profile | 44 |
  | SRCF | 40 |
  | cam.ac.uk page | 5 |
  | None | 3 |

- Two entries carry a second, stray anchor. Only the first is the entry's link.
- A link into another register's directory (a CUCBC club page `cucbc.org/node/N`, a Camdram society page) is that directory's entry, not the society's website: no claim (`classify_link` → `directory`); cucbc.org identifies no club in the resolver.

**robots.txt** (fetched 2026-10-07): standard Drupal rules only (`Disallow: /core/ /profiles/ /admin/ /search/ /user/…`). The register page is allowed. There is no `Crawl-delay`.

**Registration window and terms**
- Registration runs 1 Jul to 31 Dec, and the list size swings during that window.
- The register states no year. `registrations.proctors` is therefore claimed without one, and its retrieval date places it in the academic year.
- The register is primary evidence for the registration itself. For names and links it is a third party (`secondary`), so a society's own SU profile outranks it.
- The cam.ac.uk site terms forbid commercial use without a licence. This project is non-commercial.

## §3 Sport Cambridge A–Z and club pages

**Location and size**
- `https://www.sport.cam.ac.uk/student-sport/university-sports-clubs`, which redirects to `/university-sports-clubs-0`.
- **Re-verified 2026-10-07:** 77 club links under "Sports Clubs A-Z" (77 distinct clubs); 74 of the 77 club pages link an Instagram account.
- Most links go to `/university-sports-clubs-0/<slug>`; a few use legacy paths (`/student-sport/university-sports-clubs/<slug>`).

**robots.txt** (www.sport.cam.ac.uk, checked 2026-10-07): `User-agent: *` with the Drupal defaults only (`Disallow: /core/`, `/profiles/`, `/admin/`, `/search/`, `/user/login` …). Club pages and `/sites/default/files/` are allowed. No `Crawl-delay`.

**Fields**
- The A–Z is the Sports Service's register of recognised University sports clubs: `registrations.sportsService` (primary; the page states no year), `orgType` sports_club, `level` university, `categories` sport (data-model §5 rule).
- Club page: the full name as the bold lead ("**Cambridge University Athletic Club (CUAC)** is …" → name + `shortName`) or, without bold, in the lead sentence; the description; one Instagram link.
- The page's "Contact" is the Sports Service's generic `support@sport.cam.ac.uk`. It is **never** claimed as the club's address.
- A social link whose text names a different account than its target (fencing-club, 2026-10-08: text `@c_u_f_c`, link `instagram.com/cudct/`, the Dance Competition Team's) is dropped: neither a social nor an identity hint.

**Traps**
- Some pages carry the typo `support@sport.ac.uk` (in the `mailto:` only).
- Four A–Z links (Kabaddi, Ski and Snowboard, Small Bore, and the page itself) point at `live-cambridge-sports-cwp.pantheonsite.io`, the hosting platform's own domain for the same site. Its robots.txt is `User-agent: * / Disallow: /` (checked 2026-10-07), so that host is never fetched; the same path on the canonical `www.sport.cam.ac.uk` (allowed) is fetched instead.

**Harvester:** stage `sport_clubs`, `pipeline/src/camsocs_pipeline/sources/sport.py`.

## §4 Sports Club Guide 2026-27 (PDF)

**Location:** linked from the §3 A–Z as `https://live-cambridge-sports-cwp.pantheonsite.io/sites/default/files/UoC%20Sports%20Club%20Guide%2026-27_web.pdf`. That host's robots.txt disallows everything (§3), so the harvester fetches the same file from the canonical host, `https://www.sport.cam.ac.uk/sites/default/files/UoC%20Sports%20Club%20Guide%2026-27_web.pdf` (allowed; re-verified 2026-10-07: 36 pages, 8,987,891 bytes, created 16 Sep 2026, InDesign).

**Fields per club**
- Description.
- Website.
- Instagram and Facebook links (printed as `instagram.com/…`, `Instagram: @handle`).
- Contact email: there are 74 contact lines. 23 are `@sport.cam.ac.uk` aliases, 19 are Gmail, and one is misspelt `gmail.comm` (not stored).
- The "At a glance" table:
  - open to;
  - caters for (Beginner / Intermediate / Elite);
  - Blue / Half Blue;
  - college competition.
- Venues.

**Layout (re-verified 2026-10-07)**
- 78 club sections on PDF pages 8–31. Each starts with a heading in Helvetica Neue Heavy 10 pt; the description is in the Light face at 7.4–8 pt; links and "contact:" lines follow. Pages 11, 16 and 22 are images. A rotated side tab ("Aikido • American Football • Archery") marks the A–Z pages; page 27 has none.
- "Sports Clubs at a Glance" on PDF pages 6–7: 79 rows.

**Trap, and how it is solved:** the ticks in the "At a glance" table cannot be read from the PDF's *text*: it shows only "a a a". But every tick is drawn by its own `Tj` in the Webdings font, at an exact x. The seven columns sit 34.02 pt apart (from x = 176.13 on page 6 and x = 170.5 on page 7, the facing page). The same font also draws spaces, which are told apart by glyph code. The harvester reads tick positions from the content stream, checks the column headings first, and cross-checks every row's tick count against the text layer (79 of 79 rows agreed on 2026-10-07). If the columns are not seven evenly spaced ones, the table is skipped and the run says so. The readings are verifiable, so they are parser claims (`found`). The LLM-vision route this § first proposed is not needed: it could only ever have been `inferred`, and the environment has no PDF renderer.

**Mapping**
- Students → audiences undergraduates + postgraduates.
- Staff → audiences staff.
- Beginner → audiences beginners and `beginnerFriendly`; an empty cell is a published "no".
- No Blue/Half Blue tick → `sport.blueStatus` none (primary). A tick says *some* Blue status without saying which, so the level is claimed as missing / `not_published` (which also retracts an earlier "none" from the table). The Hawks' Club list (LB §6.2) is undated, secondary and internally inconsistent: ice hockey and rugby league appear in two categories. It is not used.
- College Competition → `sport.collegeCompetition`.
- Intermediate and Elite have no field.

**Not clubs on the A–Z:** "Rowing (College)" (college rowing, see §7) and "Disability Multisport" (CADMuS, a community club). The guide never claims `name` (its headings are sports, not club names), so these create no organisation; a guide row the A–Z does not link (no Sport slug) never joins a club by its name either (the resolver's name tier skips it), so "Rowing (College)" cannot merge into CUBC on the word "rowing" — it is held.

**Harvester:** stage `sport_guide_pdf`, `sources/sport_guide.py`.

## §5 Camdram

**Endpoints**
- API: `https://www.camdram.net/api`.
- `societies.json` (97 entries).
- `diary.json` and `diary.ics`.
- `/societies/{slug}/diary.ics`.
- `/venues/{slug}/diary.json`.
- `events.json` and `vacancies.json`.
- Show JSON includes `societies[]` (shows are often co-funded) and `performances[]`.

**robots.txt and terms**
- robots.txt allows everything.
- The privacy policy says the data is public for reuse.
- An API key is recommended. Without one, the rate limits are "very low".

**Trap:** society descriptions often contain committee role emails. Extract them as role emails, never as named people.

**Re-verified 2026-10-07**
- robots.txt is `User-agent: *` with no rules (everything allowed).
- `societies.json` has 97 societies:
  - 38 have a `college`: 37 Cambridge colleges plus one "Anglia Ruskin";
  - 61 have an `image`, which the society page renders as `https://www.camdram.net/media/cache/thumbnail/{filename}`;
  - 36 have a `facebook_id` (a page id or a page URL; one is a `bit.ly` link, which is dropped);
  - `twitter_id` is sometimes a corrupted float (`7.62E+17`), so it is not used.
- 24 descriptions contain addresses: role addresses, general ones, and **personal CRSids**. Several list committees by name, or give a CRSid in brackets ("Name (ab123)").
- **Rule:** role addresses become `roleEmails`. The public `description` keeps only the leading prose, up to the first line that starts a committee or contact block, mentions a committee, founders or a CRSid, reads "Post: First Last", or carries an address or a Camdram person link.

- **Socials in descriptions (2026-12-04):** 10 descriptions print the society's own account — an Instagram URL, Camdram's `[L:url]` markup ("[L:https://facebook.com/…]") or a handle after the word Instagram ("follow us on instagram @theprestonsociety"). An account joins `socials` (extractor `camdram.societies.description_socials`) when its name carries a distinctive word of the society's names (not "players", "theatre", "productions" and the like) or the society introduces it ("follow us", "find us on", "our Instagram", on the line or the line before); a director's, photographer's or venue's account fails both. A handle becomes the profile link `instagram.com/<handle>/` (as the Sport guide's printed handles do), and the Instagram handle an identity hint. Twitter handles in prose are not read.
- **Contact form (2026-12-04):** every society page checked (4 of them, including a counterpart's) links `/contact/society/<slug>`, Camdram's message form for that society ("Contact: <society> - Camdram": name, email, subject, message, reCAPTCHA), which relays to the society's Camdram admins. It becomes `contactFormUrl` (extractor `camdram.contact_form`, secondary, `valueRaw` "Camdram's message form for the society") only where the society's page links it, claimed from that page; a counterpart's page is not read. A form on the society's own website or Linktree comes first (primary evidence).

**Harvester:** stage `camdram_societies`, `sources/camdram.py`. `societies.json`, then each listed society's page (`/societies/<slug>`, cached for 7 days: about 90 requests a week) for its contact form; the image is the logo's source, and our own copy is made by a later image step.

**Not everything on Camdram is a theatre company** (`camdram_type`, every entry's name and description re-read 2026-10-09):
- Cam FM ("Cambridge's student radio station") → `media`, category media_publishing.
- Film societies (Film Association, Trinity Filmmaking Society, Trolleydolly "a new Cambridge film-makers' society", Silver Street "a student-led film production company") → `society`, theatre_film_dance + media_publishing; Bread "Theatre & Film Company" stays a theatre company with both.
- Trinity Hall Music Society → `society` (music); the Ballet Club → a dance `society`; Amnesty International's group → a campaigning `society` (causes_volunteering). Opera, musical theatre and G&S companies stay theatre companies with music added.
- **Not student groups, so counterparts (never listed):** Camdram's own meta-page ("We don't fund any shows") and ADC Online (the ADC Theatre's online programme) as `other`; the community companies Pied Pipers ("an amateur community Musical Theatre Company"), Girton Musical Theatre ("based in the village of Girton", open to anyone over 16 — not Girton College's), The Festival Players ("for all ages") and WRiTEON ("not specifically a student organisation") at level `external` (city clubs are out of scope, PLAN §2.2); Cue.5, Anglia Ruskin's theatre society, as `other_university_society`.
- A college comes only from Camdram's `college` field, never from a name.

**Events harvester (T6, re-verified 2026-10-07)** — `pipeline/src/camsocs_pipeline/events/camdram.py`, stage `camdram_events`.
- robots.txt: `User-agent: *` with nothing disallowed.
- The API page (`/api/`) asks for an API key; unauthenticated calls get "very low rate limits and long response delays". `CAMDRAM_API_KEY` (optional, an OAuth access token) is sent as a Bearer header; without it requests are 2 s apart and show JSON is reused from the cache for 20 h.
- `diary.json?end=YYYY-MM-DD`: the diary starts at the current week's Sunday (default 8 weeks; `end` from `DiaryController`). On 2026-10-07 it held 79 performance runs of 63 shows plus 1 society event (`_type: event`, with `societies[]` and `dates[]`).
- A diary performance is a run: `start_at` (an instant) daily until `repeat_until` (a date) at the same London wall time. One event per night, external id `show:<show id>/performance:<run id>/<date>`; runs over 21 days (a film listed May–December) are one all-day event.
- Show JSON (`/shows/<slug>.json`): `societies[]` (+ `societies_display_list` order), `description` (markdown), `online_booking_url`, `image.filename` → `/media/cache/preview/<filename>` (the page's `og:image`). Some shows have no societies and `other_venue: "N/A"`.
- `/venues.json` returns all 29 venues with address and coordinates in one request.

## §6 talks.cam

**Endpoints**
- `https://talks.cam.ac.uk/show/{xml,rss,ics}/{LISTID}`, with the parameters `limit`, `seconds_before_today`, `seconds_after_today`, `start_time`, `end_time` and `term=current`.
- A single talk is at `/talk/vcal/{ID}/`.

**robots.txt:** `Disallow: /` for ClaudeBot, GPTBot, CCBot and others, and `Crawl-delay: 10` for everyone else.

**Rules for us**
- Parse deterministically only. No fetch or claim path passes this content to the LLM.
- Location resolution is the one exception (decision D13, 2026-11-24, Joshua's decision: talk text may be given to the model to resolve the venue): the `locate` stage gives the stored talk text to the model to work out the venue (§23). It fetches nothing from talks.cam.
- No AI agent fetches its pages (its robots.txt), and wait 10 s between requests.

**Traps**
- List IDs change.
- Of 18 society lists checked, only 5 had talks in the last 12 months.

**Events harvester (T6, re-verified 2026-10-07)** — `events/talks_cam.py`, stage `talks_cam`.
- robots.txt (read with our User-Agent): `Disallow: /` for GPTBot, ChatGPT-User, OAI-SearchBot, ClaudeBot, Claude-Web, anthropic-ai, CCBot, Google-Extended and others; for `*`: `Crawl-delay: 10` and disallows only `/show/archive/`, edit/login paths, `/include/`, `/subscriptions/`, `/custom_views/`. `/show/xml/` is allowed for us.
- The XML's shape was checked by element names only (no text was read): `list/{id,name,details,url}` and `talk/{id,title,abstract,speaker,speaker_url,venue,special_message,organiser,url,start_time,end_time,series,created_at,updated_at}`; times are RFC 2822 with an offset. `organiser` is a person's name and is never used.
- Lists come from `orgInternal.talksListIds` plus a verified seed (`events/seeds.py`): CUAS → `201664`, linked from https://cuastronomy.co.uk/talks/ ("Cambridge Talks page"; an older `16901` is commented out in that page's source).
- A talk whose `series` is another list is left out (society lists include department series).

## §7 CUCBC

**Endpoints**
- `https://www.cucbc.org/clubs` lists 31 college clubs plus CUBC, CUCBC, Addenbrooke's, ARU, Theological Colleges and Vet School.
- iCal: `/calendar/ical/{YYYY-MM}`.
- RSS: `/rss.xml`.

**robots.txt:** `Crawl-delay: 10`.

**Re-verified 2026-10-07**
- robots.txt is `User-agent: *` with `Crawl-delay: 10` and the Drupal 7 defaults. `/clubs` and `/node/N` are allowed.
- `/clubs` has 37 rows:
  - the 31 college clubs;
  - CUBC, CUCBC itself, Addenbrooke's, Anglia Ruskin, the Theological Colleges and the Vet School.
- The "Club Website" column:
  - is empty for 3 clubs (Addenbrooke's, Theological Colleges, Vet School);
  - is a Facebook group for Homerton (stored as a social link, not a website).
- Details page (`/node/N`):
  - full name, short name and boat code;
  - "CUCBC Email" written `name[at]cucbc.org`. This is obfuscated and **not decoded**: `email` is missing / `access_restricted`;
  - an officers table of named people, which is **never read**.
- "Lady Margaret Boat Club" names no college. https://www.ladymargaretboatclub.org/ states "The Lady Margaret Boat Club is the rowing club of St John's College, Cambridge". The harvester re-checks that page on each run before claiming the college.

**Harvester:** stage `cucbc_clubs`, `sources/cucbc.py`. Anglia Ruskin's boat club is another university's club: a counterpart, not listed. Details pages are reused from the cache for a week. What only a details page states (the full name, the hidden address) is that page's own observation, attributed to its URL; the club's college, when its own site names it, is claimed from that site (primary).

**Events harvester (T6, re-verified 2026-10-07)** — `events/cucbc.py`, stage `cucbc_events`.
- robots.txt: `Crawl-delay: 10`; disallows Drupal internals only (`/admin/`, `/user/…`, `/search/`, `/node/add/`, …).
- `/calendar/ical/YYYY-MM` answers a valid but **empty** VCALENDAR for every month checked (2025-11, 2026-03, 2026-10, 2026-11), Bumps months included. Still read, month by month.
- `/bumps` states the dates in one sentence: "The Lent Bumps 2026 will take place from Tuesday 3rd March to Saturday 7th March 2026. The May Bumps 2026 … from Wednesday 17th June to Saturday 20th June 2026." (both past on 2026-10-07; 2026-27 dates not yet posted).
- `/college_events/timetable` is the fixed calendar (CUCBC, 2000) in Full Term weeks: e.g. Emmanuel Sprint Regatta "7th Sunday", Fairbairn Cup Novices/Seniors "(Jesus)" "9th Thursday"/"9th Friday", Lent Bumps "6th/7th Tuesday – 7th/8th Saturday". Weeks run Thursday–Wednesday (Week 1 = first Thursday of Full Term; "0th Monday" = the Monday before): checked against Lent Bumps 2026 (6th Tuesday = 3 Mar) and May Bumps 2026 (7th Wednesday = 17 Jun). Dates computed from it are stored as `tbc` with `inferred` times; specs with alternatives ("6th/7th") are skipped.

## §8 Colleges and JCR/MCR

**Seed**
- The 31 colleges come from `https://www.cam.ac.uk/colleges-and-departments/college-a-z`.
- The college-tier lists, one per college, are in LB §1.6.
- v1 harvests only the JCR/MCR bodies themselves (name, website, role contacts, socials). Their society lists are harvested in phase 2.

**Platforms:** about 15 different site templates. See LB §2.1.

**Blocked or members-only:**
- The Caius JCR site blocks all crawlers in robots.txt. Under D3 it is read anyway, as a JCR's own website (`robots_override:society`).
- The Homerton list and the Lucy Cavendish list are members-only.
- Peterhouse returned 403.
- The Wolfson live site resets the connection. The archive copy is dated 2025-08-13.

**Do not decode:** Queens' JCR emails (Cloudflare email protection) and Wolfson WCSA emails (hidden by a script).

**Re-verified 2026-10-07/08**
- **College A–Z:** 31 colleges, each with "Visit the … website". robots.txt (www.cam.ac.uk) has the Drupal defaults only. Colleges are staged as counterparts (`isCounterpart` true, `level` college).
- **JCR/MCR bodies:** a table of **54 bodies** (`BODIES` in `sources/colleges.py`). It was built by following each college's own links: homepage, sitemap and student pages. Each entry records the body's own site (`home`) and/or a page that names it (`evidence`).
  - The name is claimed only from a page that shows it:
    - `found` for the full name;
    - `inferred` for the short form ("JCR").
  - The website is claimed only from a home page that answers and names the body.
  - On a college's own site, only links and addresses that carry the body's mark ("instagram.com/girtonmcr", "gsb.president@…") are the body's, never the college's footer.
- **Not found:** no page naming them was found for the Emmanuel MCR, the Caius MCR or the Queens' MCR.
- **Traps seen**
  - jcr.cai.cam.ac.uk: robots.txt disallows all. Until 2026-10-08 → `website` missing / `access_restricted`; under D3 the home page is fetched with the society purpose (`SOCIETY_WEBSITE`) and recorded `robots_override:society`.
  - www.ecsu.org.uk: robots.txt answers HTTP 500, treated as disallow → `unreachable`. An unreachable robots.txt is never overridden.
  - wcsa.wolfson.cam.ac.uk: resets the connection → `unreachable`. The college's own WCSA page (https://www.wolfson.cam.ac.uk/student-association-wcsa) is used instead of the archive copy.
  - The Selwyn MCR site the college links (http://www-mcr.sel.cam.ac.uk/) answers **410** → `not_found`.
  - kcgs.org.uk, linked by KCSU as "King's Graduate Society", now serves an unrelated site about King's College, so no website is claimed.
  - Cloudflare email protection on Churchill's JCR/MCR page and on Queens' JCR → `email` and `roleEmails` missing / `access_restricted`, never decoded.
- **Named officers:** none are read. The bodies' committee pages are left for a later broker-only extraction.
- **A college page naming both bodies** (Churchill's "JCR and MCR", Fitzwilliam's `/jcr-mcr`, KCSU's site naming the King's Graduate Society, Lucy Cavendish, Murray Edwards, Peterhouse) is observed once per body; such a shared page identifies neither body to the resolver, and a JCR and an MCR are never merged.

**Harvester:** stage `colleges`, `sources/colleges.py`. A body's own site (and an evidence page on that same host) is fetched with the society purpose; a college page that names the body keeps the general purpose.

## §9 Playwaze (college leagues and BUCS)

**Endpoints**
- `https://cambridgeuniversityleagues.playwaze.com/Home`.
- Public embeds: `public-cambridgeuniversityleagues.playwaze.com/{community}/{id}/league-display/Leagues/{leagueId}?embed=true`.

**Format:** HTML parsing only. There is no documented API.

**Trap:** the IDs roll over each season. On 2026-10-07 the 2026-27 IDs were not yet live.

**Events harvester (T6, re-verified 2026-10-07)** — `events/playwaze.py`, stage `playwaze`.
- robots.txt: `cambridgeuniversityleagues.playwaze.com` → `user-agent: *` / `allow: /`; **`public-cambridgeuniversityleagues.playwaze.com` → `user-agent: *` / `disallow: /`** (never fetched; its league paths are read on the main host).
- `/Home` (and `/…/Community-Network`) redirect to `/confirminvitation?Token=…`, a sign-in page: not fetched, not usable for discovery.
- Discovery: Sport Cambridge's https://www.sport.cam.ac.uk/college-sport/college-leagues-z links each league; on 2026-10-07 all still pointed to **2025-26** communities (`…-netball-25-26`, `…-rugby-football-union-25-`), so the stage skips them (season roll-over) and stages nothing until 2026-27 links appear.
- The league page (GET) gives the league name, divisions (`data-value2="LeagueDivisions/…"`) and `pageConfig.FixtureListRequest.BaseCommunityId`. The fixture list is loaded by a form POST to `/<community>/<id>/fixture-fixturelist` with `page`, `pageSize`, `request[BaseCommunityId]`, `request[CompetitionIds]`, `isDashboard` (without `BaseCommunityId` it answers "Invalid request"); the answer groups fixtures under a date header with team names, venue and kick-off time. The `league-fixtures` GET is a results grid without dates; the CSV export redirects to sign-in.
- **Every league of a community (re-verified 2026-10-09).** The leagues app's `/Home` (and `/`) redirect to `/confirminvitation?Token=univ5509`, a page titled "Sign in"; the network's `Community-Network` page redirects to `/`. Neither is read. A community's public tiles page on the main host, `/<slug>/<id>/PublicTiles` (robots allows it, no sign-in; the Sport A–Z links one for rugby), links every league of that community (`league-display/Leagues/<id>`). So for each community of the current season the A–Z links — by a league or as a whole (`PublicTiles`, `community-details`) — the stage reads its tiles page and takes every league it lists. On 2026-10-09 the A–Z still linked only 2025-26 communities (hockey, mixed lacrosse, netball ×2, rugby union, squash, table tennis, tennis, ultimate) and one 2024-25 (volleyball): nothing is read, and the run notes say so.

## §10 University events programme (policy exception)

**Policy exception (decision D3a, 2026-11-02).** The University's events service is on `webservices.admin.cam.ac.uk`, whose robots.txt is `User-agent: *` / `Disallow: /` (re-verified 2026-10-07 and 2026-11-02). By an explicit policy exception the events API and its event images are read, and the bulk model (gpt-6-luna, with gpt-6.1-sol as its one fallback) may read the text for D1 redaction and D6 calendar noise. It is listed in `pipeline/.../sources/policy.py` `POLICY_EXCEPTIONS`: host `webservices.admin.cam.ac.uk`, paths `/events/api/` and `/events/uploadedImages/`, both uses. Every other path on the host (the API documentation under `/events/doc/`, anything else) keeps its robots.txt. The `sources` row says `robotsVerdict: disallowed`, `accessNote: robots_override:permission; ai_optout_override:permission`.

**Scope.** Every public event of the programmes we list, not only society events:
- **What's On** (programme 11, "What's On in and around the University of Cambridge"; its notes to contributors require every event to be open to the public);
- the yearly **Cambridge Festival** (about March–April) and **Open Cambridge** (September) programmes, found each run by their title ("Cambridge Festival 2027") in `programmes.json`, published only, in a year the harvest window touches. Their ids are never hard-coded; Schools Days and every other programme are left out.

**Endpoints (API docs at `/events/doc/chunks/`, read 2026-11-02).**
- `/events/api/programmes.json`: the programme list. Each programme also names staff contacts (`primaryContact`, `accountEnquiriesEmail`). Only its id, title and publication state are read; the list is fetched with `store=False`, so not even the raw cache keeps it, and no staff contact is ever stored.
- `/events/api/programmes/{id}/calendar/events.json?resultSetSize=20000`: one `CalendarEntry` per occurrence, already expanded by the server: `eventUid`, `title`, `url` (the University's own page), `startDate`/`startTime`, `endDate`/`endTime` (dd/mm/yyyy, local time), `vagueTiming`, `earliestStartDate`/`latestStartDate` (the series' span), `shortDescription`, `cancelled`, `imageUrl` (the 50-pixel `_tiny` size only), `venue`, `roomDetails`, `cost`, `exposure`. The server's default window is today to three months ahead; it covers the harvest window's future (70 days), and a stable URL keeps the listing's sweep group stable. The dated form `/calendar/from/{yyyyMMdd}/to/{yyyyMMdd}` exists but is not needed.
- `/events/api/programmes/{id}/calendar/events.ics?resultSetSize=20000`: the same events as iCalendar, with what the JSON lacks: `CATEGORIES` (section, audience and access tags) and the full `DESCRIPTION`. Floating local times; recurrence as `RRULE` masters plus `RELATED-TO;RELTYPE=SIBLING` events for other time slots. `UID` is `<event-uuid>:<date>{<time>…}`, so the uuid before the first `:` joins it to the JSON. It is read only when the calendar has an occurrence in the window.
- Images: the documented sizes are ORIGINAL, VERY_LARGE (400 px wide), LARGE (300), MEDIUM (200), SMALL (100) and TINY (50), at `/events/uploadedImages/<xx>/<name>_<size>.jpg`. The stage asks for `_very_large` (checked live on one image, 2026-11-02: a 400-pixel JPEG) and stores our own copy at load like every source's.
- Not used: `/events/api/events/uid/{uid}` (404 on 2026-11-02), the exposure searches, RSS.

**Probe facts (2026-11-02, What's On).** 916 occurrences of 97 events in three months; 75 events with one occurrence, the rest long exhibitions with 40–93 daily occurrences. The ICS: 130 VEVENTs, no `ORGANIZER` (the programme is set to `useOrganiser=false`; the festivals use organisers), no image, no `TZID`. `CATEGORIES` mix sections (Exhibitions, Talks, Music, Courses/Workshops, Theatre, Film, Tour, Families, …), audiences (Adults, All Ages, 12–18 years) and access (Step-free access, Hearing loop, …). Ten descriptions carry one `lists.cam.ac.uk` list address; none a phone number. Only about five events name a student group.

**Politeness.** One request for the programme list, then at most two per programme (one when it has nothing in the window), plus one per image not cached in the last 14 days; at least 1 s apart, one at a time, honest User-Agent (`sources/base.py`). On a normal day: about five requests.

**What the stage stages** (`events/uni_events.py`, stage `uni_events`, daily in `sync --group events` after `playwaze`):
- **Organisers.** An event whose title (or a festival's `ORGANIZER` name) names exactly one known student group is that society's, `secondary` evidence: by its name (several words, at least 10 characters), by an alias of three words or more (never an acronym or "German Soc"), or — for a name or alias starting "CU", "Cambridge University" or "University of Cambridge" — by its own words after any of the three ("CU Jazz Orchestra" names the Cambridge University Jazz Orchestra; ENG-36, 2026-11-03), whole words. Since the University names its departments, faculties, museums and libraries the same way, such words followed by "Department", "Faculty", "Museum", "Library" and the like are the institution's (`_INSTITUTION`), and a single word after the University's name ("CU Music", "CU History") counts only after the group's own prefix, never before "of" or a possessive ("University of Cambridge History of Art", "Cambridge University Women's Boat Club"); the University's name alone or with only "Society" / "Club" names nobody, a name inside another group's matched name does not count, and two groups side by side are no single organiser (`events/uni_events.py` `match_society`). Every other event has **no organiser** (`organisers: []`), `primary` evidence: the University lists its own event, and the site shows it as the University of Cambridge's. No department, museum or college organisation is created. A later run may give an event a real organiser set through `replace`.
- **Event type** from the section categories, `found`: Exhibitions → `exhibition`, Talks → `talk`, Courses/Workshops → `workshop`, Music / Theatre / Film → `performance`, Tour → `trip`; otherwise from the title's words, `inferred`.
- **Left out:** an entry that is only "Available on Demand" (not "In person", no venue): a recording, not a dated event.
- **Price** from the cost text (free when it says so and names no amount; pound amounts as `minPence`/`maxPence`; the text itself, redacted under D1). **Cancelled** from the occurrence's own flag; a vague timing is `status: tbc` with inferred times. **Venue** is the venue with its room in brackets. **Source URL** is the University's own event page.
- **Folding.** A series under Exhibitions, or with at least 5 occurrences in the window at a median gap of 2 days or less, or folded on one of the stage's last 7 runs, is one all-day event (`externalId` `<uuid>/run`). The last rule makes a fold stick: the calendar starts today, so a series' count shrinks as it goes on, and a run already posted and started is never swept, so unfolding would show it beside its single occurrences. The run starts on the series' first day (`earliestStartDate`, when less than 365 days back); an older series starts, `inferred`, on the first of the month 11 months back, so a permanent exhibition's start moves once a month, not daily (without a first day: the first listed occurrence, `inferred`). It ends with its last day (`latestStartDate`, when within 365 days and not before the last listed occurrence); otherwise, `inferred`, a series that runs on past the calendar's horizon ends with the month of its last listed occurrence, any other with that occurrence. A weekly class stays one event per occurrence (`<uuid>/<start, UTC>`). The run notes say "N occurrences folded into M runs".
- **Export failures.** When the iCalendar export (categories, full descriptions) fails or cannot be read, the programme is skipped for that run with a note, rather than staged with guessed types, short descriptions and different folding that would flip back the next day. Its events are just not re-sighted, which withdraws nothing.
- **Not a society feed.** The calendar_feeds stage never reads a feed on these paths, even when a society website or SU profile links What's On's subscribe link (`.ics` or `webcal://`); it notes the link and leaves the programme to this stage.
- **D6 noise.** The programme is not a self-describing listing: its office notices (a deadline, a closure) are dropped like a calendar's, and borderline readings go to the model with the listing named. A reading with no organiser is never `takes_part` (`event.no_organiser`).
- **D1 redaction.** The programme counts as a programme: a talk's or workshop's title keeps its published speaker's name (decision 2026-11-02); descriptions stay strict.
- **Duplicates.** An organiser-less University event folds into a society's own page or card listing the same title at the same minute; it never merges with another organiser-less listing (a talks.cam talk).

**Volume.** What's On adds about 100 events per ten weeks once runs are folded, well inside `events.list`'s caps (1,000 per tier, 200 multi-day). The Cambridge Festival can add several hundred events in March. Follow-up: a stored "who runs it" field on events and an index on it (with a widen–backfill–switch migration), so society views never compete with University events for the caps, before the festival's first March in the window.

**Withdrawal.** If the exception is withdrawn: `docs/ops-vps.md` §"Withdrawing the University events exception".

## §11 Calendar feeds that societies publish

**Feed patterns**
- Google Calendar: `…/calendar/ical/{id}/public/basic.ics`.
- Luma: `https://api.lu.ma/ics/get?entity=calendar&id=…`.
- Luma event pages also carry schema.org Event JSON-LD.

**Discovery:** feeds are found on society websites, Linktree pages and SU profiles.

**Trap:** timezones are often wrong. One feed was set to Asia/Dhaka. Normalise to Europe/London.

**Events harvester (T6, re-verified 2026-10-07)** — `events/calendar_feeds.py` + `events/ics.py`, stage `calendar_feeds`.
- `api.lu.ma` robots.txt: `User-agent: *` / `Disallow: /insights/` — the ICS endpoint is allowed. Luma ICS: UTC times, `STATUS:TENTATIVE` on every event (ignored), `ORGANIZER;CN=` often a person (never used), a generated description ("Get up-to-date information at: <event page> / Address: … / Hosted by <names>") from which only the page is kept. Seed: Cambridge AI Safety Hub `cal-4TNl4yi3sVEcAO5` (from https://luma.com/es51jfvb).
- **`calendar.google.com` robots.txt: `User-agent: *` / `Allow: /$` / `Disallow: /`.** Google Calendar ICS feeds (`/calendar/ical/<id>/public/basic.ics`) are disallowed for crawlers; until 2026-10-08 they were listed but not fetched (24 in the first full harvest). Under D3 a public ICS feed a society links is fetched with the society purpose (only that path pattern; other Google Calendar pages keep the disallow), and its events' `sources` rows say `robots_override:society`.
- Time zones (`events/ics.py` docstring): floating → London; a zone whose offset differs from London's at that moment (event `TZID`, or `X-WR-TIMEZONE` for UTC times) is re-read as London wall-clock time when the location is empty, online or in Cambridge; such times are `inferred`. Recurrences are expanded in wall-clock time inside the window; events are de-duplicated by UID.
- **Feed references as sites write them (re-verified 2026-10-09).** Since 2026-12-04 the enrichment also reads the calendars a page embeds as an `<iframe>` (Darwin, Queens' JCR and Jesus JCSU publish theirs only that way; only on a society's own site: a stated website that is a sub-page of a bigger site, a JCR's societies roster, embeds that site's calendar, and there only the main content's links are read for feeds), Google's older address `www.google.com/calendar/embed?src=…` and a site's own feed path `…/ical` under its calendar or events listing (`/ical/all/`, `/calendar/ical`; never one event's `/events/<event>/ical/`); an "Add to Google Calendar" link that wraps another feed's URL gives no id.
  - Google embed links carry the calendar id base64-encoded (`?cid=Y2FtYnJpZGdlY2Fsc29jQGdtYWlsLmNvbQ` is `cambridgecalsoc@gmail.com`); the first harvest staged 6 such values next to the plain ids. They are decoded before the feed URL is built, and an ICS URL on calendar.google.com counts as a Google feed, so a calendar linked both ways is read once, as one event source.
  - The three Luma "calendar ids" of the first harvest (`EACam`, `caish`, `ccs`) are page slugs (`lu.ma/<slug>`), for which the ICS endpoint answers 404. `luma.com`'s robots.txt has rules for Googlebot only. The calendar page (`https://luma.com/<slug>`) carries its own calendar in `__NEXT_DATA__` → `props.pageProps.initialData.data.calendar` (`api_id`, `slug`, `name`): EACam → `cal-JiGNGa42nTFJvpF` (EA Cambridge), caish → `cal-4TNl4yi3sVEcAO5` (Cambridge AI Safety Hub, the seed's calendar), ccs → `cal-EYdjN7G0ZOvxQyv` (Cambridge Climate Society). The stage reads the page (at most weekly), takes the `api_id` only when that calendar's slug is the one linked, and drops a slug whose page is gone or shows no such calendar, with a note. The CAISH seed now names the society's website domain (`cambridgeaisafety.org`), so it resolves to the organisation enrichment keyed.
- **Live trial 2026-10-09** (10 societies with Google or Luma feeds, no Convex writes): 11 of 11 feeds read, 9 of them under the D3 override; 115 events in the window (100 Google, 15 Luma) for 7 societies — Islamic Society 42, Cyber Security 24, Sikh Society 24, EA Cambridge 14, Materials 7, Orthodox Christian 3, Climate Society 1. (The first full harvest read 2 of 28 feeds.)
- **Full harvest 2026-10-09:** 26 of 26 feeds read (22 Google feeds under the D3 override), 243 events staged; after the load's merging 153 upcoming Google and 15 Luma events. Feeds carry entries that are not society events: 7 prayer-room notices ("PR closed …") on the Islamic Society's calendar and 17 external CTF competitions on the Cyber Security Society's. Decided by D6 (below).
- **Calendar noise (decision D6, 2026-10-10; data-model §2 "Calendar noise").** Every event reading of every source is judged at load: rules first (`pipeline/.../events/noise.py`), the bulk model for borderline readings (`extract/event_noise.py`, prompt `event_noise_v1`, since the review of the same day `event_noise_v2`). Notices are dropped; events a society only takes part in are posted `hosting: takes_part` with their own page. Read off the cached Google Calendar feeds on 2026-10-10 (every entry of the 22 feeds, past ones too, rules only): the Islamic Society's two calendars carry prayer-room notices in several spellings ("PR closed to brothers (Sisters Quran Circle)", "PR CLOSED for cleaning", "PR closed to sisters (Brothers PR Chill, Assassins start)") — all `notice.room_closure`, while its "Brothers PR Chill" socials in the prayer room stay events; the Cyber Security Society's calendar imports every CTF on CTFtime (445 of its 458 entries: "CTF Event from CTFTime", the event's page as "More info: <url>", sometimes a Discord invite, which is never the page) — `external.ctftime` — and relays the Computer Laboratory's security seminars with a talks.cam link — `external.talks_cam`; the Sidney Sussex MCR's "MSt students in residence" is a date marker; the Sikh Society's "SOCH Essay Competition Submissions Close" and a JCR's "Committee Nominations Deadline" are admin notices; one society's calendar marks outside events "[External] …" itself (`external.marked`). Luma writes "Hosted by" and its hosts' names into every description: a person named there is no signal. Offline replay over the staged harvest of 2026-10-09/10 (648 event readings): 19 notices dropped (17 prayer-room, 1 date marker, 1 deadline), 24 CTFs taking part; 21 borderline readings (fairs, tournaments, "X Open", another university) went to the bulk model, which judged 2 external (another university's kirtan "tonnes of sikh socs go"; a University freshers' fair on an MCR's calendar) and the rest the societies' own.
- **Room bookings (review 2026-10-10).** The Newnham MCR's public calendar (`newnmcr@gmail.com`) is a room-booking calendar: 21 entries titled "MCR room booking (<booker's full name>)", their descriptions giving the booker's webmail address and CRSid. They were published as events. Such entries are now left out before staging (`is_booking`: "room booking", "Booked by", a CRSid written out), and every feed description keeps only the organisation's own addresses and no written-out CRSid.
- **Review of the D6 rules (2026-10-10, second pass).** Rules that decided alone hid or relabelled real events in probes: "Applications Open Evening" and "Nominations Open — Elections Hustings" were admin notices, "Library closed — study social at the Buttery" and "Freshers Squash: Bar is open" room closures, and a "CTF Training Session" whose description mentioned ctftime.org an external CTF. Now a closure or admin word beside an event of its own is borderline (a reason in brackets stays a notice), notices never apply to listings that state their events (Camdram, talks.cam), and only a CTFtime import's marker or a `ctftime.org/event/` link is decisive. The Rugby Fives Club's fixtures page lists national tournaments it enters (The Scottish Open at Fettes, President's Cup, Challengers, Mixed Doubles): tournament words (cup, challenger, doubles, singles, trophy) are borderline signals now, and the model (`event_noise_v2`) treats a tournament, cup or fair the entry does not say the organisation runs as someone else's. A model verdict quoting only the title is `inferred`. "SOCH Essay Competition Opens + Questions Released" is an admin notice like its "Submissions Close" twin. Not yet: the heading of the card slide a row sits under ("EVENTS HOSTED BY OUR PARTNERS THIS TERM" above the German Society's BCG and Bain rows) — the vision reading does not return it.

## §12 SU What's On

**Endpoints**
- `https://www.cambridgesu.co.uk/whatson/`, with the markup classes `msl_event_name` and `msl_event_organisation`.
- RSS: `/ents/rss/0/subtree/`.

**Coverage is low:** only about 6 of 61 events came from student groups.

**Events harvester (T6, re-verified 2026-10-07)** — `events/su_whatson.py`, stage `su_whatson`.
- robots.txt for `*` disallows `/photos/ /advertclick/ /login/ /pagestylesheet/ /stylesheet/ /skins/ /resourcehandler/ /edit/ /search/ /asset/ /account/ /Shibboleth.sso /sso/`. Event images are under `/asset/`, so they are not fetched (D3 covers only `/asset/` files linked from a society's own profile, not the SU's event listing).
- `/whatson/` listed 60 entries: Sabbatical Officers 34, Cambridge SU 19, Clubs and Societies 1, University of Cambridge 1, student groups 5 (Sikh Society, Jugglers' Association, The Interfaith Society, Indonesia Association, Hong Kong Postgraduate Scholars Association). Each `div.event_item` has `data-msl-organisation-id`; the listing date ("8th October") has no year or time.
- Event pages (`/events/<org id>/<event id>/`, `/ents/event/<id>/`) give the title (`h1`), "Friday 09 October 2026", "6pm - 8:45pm", location and organisation (`.event-details` with Font Awesome icons) and the description (`.e-details-txt`). SU-run events (SU, sabbatical officers, the clubs office, the University) are left out; so are entries linking elsewhere (elections page, external sites).
- **Society profiles' own lists (re-checked 2026-10-09).** 5 of the 590 cached profiles embed `.soc-event-list`; each item links the same `/events/<org>/<id>/` page, with a poster (`.msl_event_image img`, `/asset/Event/<org>/…?thumbnail_width=250…`), a yearless date ("15th October"), the location and types. The stage re-reads the profiles the `su_directory` stage cached (no request of its own) and treats their items as listing entries with the same external id, so an event on both is one event. The event page gives the full date; only when it cannot be had is the list's own date used, its year inferred: the one year that puts it between a week before the profile was read and nine months after, inside an academic year with verified Full Term dates (§19), else the item is rejected as ambiguous; such an event is all day, its date `inferred`. On 2026-10-08 all 5 items were also on What's On, and the inferred dates matched their pages.
- **Posters:** D3 covers SU `/asset/` files linked from a society's profile, so the poster a society's own list links is fetched with the society purpose and stored as our copy. An event only What's On lists keeps no image.

## §13 Linktree

`linktr.ee/<handle>` is server-rendered, and its links sit in `__NEXT_DATA__` JSON. Respect its robots.txt.

**robots.txt (re-verified 2026-10-08, T5):** `User-agent: *` → `Disallow: /`. Only named search crawlers (Applebot, baiduspider, …, each with `Content-Signal: ai-train=no, search=yes`) may fetch profiles. Our User-Agent falls under `*`, so **Linktree profile pages are never fetched**. Besides, the edge answers the pipeline's HTTP client (httpx) with 403 even for robots.txt, which the polite client also treats as "disallow everything"; we do not work around either.

**Use:** a Linktree URL another source states is kept as a `socials` entry (`platform: linktree`). Under D3 the enrichment stage (`sources/websites/linktree.py`, deterministic, never the LLM) fetches a society's Linktree page with the society purpose although robots.txt disallows `*`; the page's `sources` row keeps `robots_verdict: disallowed` with `robots_override:society`. A 403 from Linktree's edge is recorded `access_restricted` and never worked around.

## §14 Society websites

- Fetch politely.
- Extract JSON-LD and microdata first, then hand the cleaned text to the LLM.
- About 15 of the 53 sites probed run WordPress. None exposes the Tribe events API, and at least 9 are on Wix.

**How the enrichment stage reads them (T5, `stages/enrich.py`, `sources/websites/`; checked live 2026-10-08):**

- **Which site:** the website a register states (SU profile first, then Proctors, Sport, …), never a social network, the SU or Sport directory, Camdram, talks.cam, a form, a ticket shop or a chat invite; a short link that lands on one of those is dropped. A site claimed by two organisations is read as neither's. A "website" that is a page of a bigger site (a club's page on its parent club's or the RAF's site) is read for its own content only: its header, navigation and footer belong to the host site, and an account on such a page counts only when it is named after the society (a gym's own Instagram on the gym's page is the gym's). **A stated site must be shown to be the Cambridge society's own** (`enrich.own_site`, review 2026-10-10): its home page names Cambridge or a college, it is on a host Cambridge societies use (SRCF, cam.ac.uk, a cam.ac.uk Google Site), or its host carries a distinctive word of the society's name or a "CU…" acronym of it; a shared acronym alone is not enough. Otherwise — a national body's site (the national CMF's cmf.org.uk for the Cambridge branch, whose national events, fees and socials were claimed for it in the 2026-10-09 harvest), a shop, a ticketing platform, a lapsed domain now selling bridal wear — the site yields only its health: no fields, no events, no AI override. On 2026-10-10, 11 of 383 cached home pages failed the check, all correctly.
- **Pages:** the home page plus at most one page per kind (about, join, committee, contact, events, sponsors), inside the site and under the starting path. Never: files, login / account / members-only paths, a redirect into a login service (Raven `raven.cam.ac.uk`, SRCF's WLS `nevar.srcf.net`, Microsoft or Google sign-in) — recorded `access_restricted`. Cached pages younger than 3 days are not fetched again; one retry for a site that is down.
- **robots:** robots.txt per host as for every source, with the D3 society override: a society's own site is read even where robots.txt disallows it (`robots_override:society`). A page with `<meta name="robots" content="noindex">` is still not read; `nofollow` stops the discovery of further pages (robots meta is not robots.txt, and D3 does not cover it).
- **AI opt-outs (D3):** if the host's robots.txt disallows an AI crawler by name (GPTBot, ChatGPT-User, ClaudeBot, CCBot, Google-Extended, PerplexityBot, …) or says `Content-Signal: ai-input=no`, or the page says `noai`, the page used to stay out of the prompt (the talks.cam rule applied to every site). Since 2026-10-08 a society's own pages go to the LLM anyway; each such page's `sources` row says `ai_optout_override:society` — the events pages read by `website_events` too (`site.ai_reading`, one check for both stages), and when several records name one URL its `sources` row keeps every note. talks.cam and tbc.xyz never reach the model. Checked **per page**. Text that a general harvester staged (SU profiles, Sport pages, the Proctors' register, Camdram, college pages read with the general purpose) reaches the model only later — the D1 redaction and `classify` — and its source's AI opt-outs are checked then (`extract/ai_gate.py`: robots.txt and the cached page's `noai`); a refused text is redacted by the rule and left out of the classify prompt.
- **Free text the model writes is `inferred`.** A description, summary or "one neutral sentence" is `found` only when its words are themselves on the page; a verbatim quote supports the gist, not a paraphrase. Each reading restates every LLM field on every page read (a value, `not_found`, or `not_published` where a value was withheld for naming someone or carrying an address), so a page's older reading never lingers. A membership period is claimed only where the text states it.
- **Dead and hidden.** A stated website whose home page answers 404/410, a login wall or nothing gets a primary `website` negative claim from that URL (`not_found` / `access_restricted` / `unreachable`), which sets the register's link aside until the site answers again (data-model §1). **A failure that may pass is not a verdict** (2026-12-04: on 3 Dec all twelve `*.soc.srcf.net` sites read between 23:41 and 23:48 answered HTTP 500, and each SU-stated website was set aside as dead): a 5xx or 429 (also after the retries ran out, and also from robots.txt), a timeout or a reset connection records only the health (`websiteHealth.lastStatus` 500, …), until the URL has failed for 14 days with no success in between (`TRANSIENT_GRACE`; the polite client keeps `first_failed_at` beside the last failure and marks it `recovered_at` on the next success, `PoliteClient.failing_since`; a note from before that marking counts as ended once the cache holds a later success, and a page not read because its host's robots.txt did not answer gets a note too). Even then no site is recorded dead while three or more sites of its host group fail that way in the same run, and no fewer than the group's sites that answered in that run (`HOST_OUTAGE_SITES`: the shared host is down; a few sites broken for good on SRCF do not excuse each other). A name that does not resolve, a refused connection, a 404 or a login wall stays an immediate verdict. **Legacy SRCF URLs:** `srcf.ucam.org` no longer resolves, but `www.srcf.ucam.org/<society>/` still redirects to the society's site (`/curiding` → curiding.soc.srcf.net, `/ebc/` → emmabc.org, checked 2026-12-04), so a stated `srcf.ucam.org/…` URL is read on `www.srcf.ucam.org` (`enrich._clean_url`) and the redirect's target gets every check. A domain hint that names only a shared host (`srcf.ucam.org`, `sites.google.com`: `site_identity` is None once the path is gone) is no website. The next website another register states is then read in the same run (at most two more), so it gets its own health and, if it is dead too, its own negative claim — a fallback is never shown unchecked (review 2026-10-10: two clubs showed a guide PDF's URL that answered HTTP 500). Addresses a site hides (Cloudflare email protection) make `email` / `roleEmails` `access_restricted`, not `not_found`; with the contact page unreadable no address claim is made.
- **Never stored:** personal addresses (CRSids, `jane.smith@…`, anything that names someone — even where a page or the SU profile's contact slot presents it as the society's), obfuscated addresses (Cloudflare email protection, "name [at] domain", an address broken against spam such as `round.xyz@…` or `x.nospam@…`, which the page asks readers to repair: counted as hidden, `access_restricted`), LinkedIn `/in/` profiles, chat invite links. Committee members' names go to the private broker `people` table only. A public text that names one is staged as written and redacted to roles at load (D1); the names the model listed go privately on the page record (`broker.private_names`, never posted) so the redaction always removes them. A title or venue that names one is still dropped.
- **Whose address (review 2026-10-10).** A site's general address is read only from its home and contact pages, never from a committee or staff directory; on a JCR's sub-site the college's addresses (`conference.office@cai.cam.ac.uk`) are not the JCR's, and on a college's own site only an address with the body's name counts (its footer's `enquiries@` is the college's). A JCR's or MCR's role addresses on the college's domain count only with the body's mark (`jcr…`, `mcr…`, `gsb…`): the MCR's posts and the college's officers on the JCR's contact directory are not the JCR's. A bursar is the college's, never a society's treasurer; a boat club's boatman is a post (`other`), not its general address.
- **Sponsors.** A named sponsor that is a company is one counterpart whatever legal form or office the page wrote (`resolve/names.py` `company_name`: "McKinsey & Company, Inc. Prague" is McKinsey; "The Boston Consulting Group s.r.o. Prague Office" is the Boston Consulting Group, also known as BCG). Only a brand is an alias, never the page's own spelling, which would match an earlier run's counterpart too (review 2026-10-10).
- **Parked domains:** a site whose page does not mention the organisation, or says the domain is for sale, yields only its health.
- **Mailing lists (`mailingList`, deterministic; 2026-12-04).** One sign-up per site, best evidence first, each in page order (home first; `enrich.Enricher._mailing_list`): (0) a list host's sign-up link — Sympa `lists.cam.ac.uk/sympa/subscribe|info/<list>`, Mailchimp, Google Groups, and newsletter services' sign-up pages (EmailOctopus, Substack, Sender, Brevo, MailerLite, Buttondown, beehiiv); an old `lists.cam.ac.uk/mailman/listinfo/<list>` link (it now redirects to Sympa's home page) counts only when the public Sympa search (§20) lists that name today, and is stored as that search's own `/sympa/info/<list>` link, never the dead Mailman URL (a Sympa link the page itself gives wins over that built link); (1) a list page on a host that carries anyone's lists (SRCF Mailman `lists.srcf.net`/`srcf.ucam.org`, Substack, beehiiv, Buttondown) only when the anchor, or for a "here" anchor its sentence, says mailing list / newsletter / subscribe, or the list is named after the society (its words, acronym or "CU…" initials) — the listinfo page is stored as linked (its scheme kept, only the fragment dropped) and never fetched (SRCF puts it behind its login); (2) a hosted form (Google, Microsoft, Jotform, Typeform, Tally) whose anchor says mailing list, newsletter or subscribe, or whose "here" anchor sits in a sentence that does and is not about membership, never an alumni, committee, volunteers' or application form; a Ghost site's own `#/portal` sign-up link; (3) a sign-up form on the society's page (an address field, no text area or password, not a search, comment, log-in or shop form; a list host's action, a sign-up mark such as Mailchimp for WordPress, or mailing-list words in or just before it; a Jetpack blog-follow form only where it says mailing list; not under words about tickets, an RSVP, an alumni list or only contacting the society; not a Squarespace block whose storage was never set up), stored as the page that holds it (a hosted form embedded under mailing-list words: the form's URL); (4) a `soc-…` list named in a page's text, when the search lists it and it is named after the society. A mailing-list form is no `joinUrl` unless its anchor also speaks of membership. A list for members, seniors or the current squad only (`<club>-members`, "the seniors' mailing list", "to which members can post") ranks below every public sign-up and is kept only when nothing else is found (review 2026-12-04: a boat club's seniors' list had beaten its public novices' form). A membership form is no sign-up form even under a benefits list that names a newsletter. On a page of somebody else's site only its own content counts, for (0) too (a college's footer newsletter is the college's), and on a host not named after the society (nor by its initials) a list link counts only when the list, its host or its path slug is named after the society, and nothing of (2)–(4). A name match needs four letters inside a name, or a shorter acronym as a whole part of it (`lists.cam.ac.uk` is not named after "MAC"). Never an address, a constructed URL or a list command; committee, cohort and alumni lists are left out. Not read (need a decision or another stage): sign-up forms a script draws with no static form (Wix, Squarespace form blocks, Ninja Forms), list command addresses (`<list>-subscribe@`), a same-site "Subscribe" page behind Raven, and a form's own title.

**Trial 2026-10-08** (the first 15 resolved organisations with a stated website, from the SU + Proctors harvest): 9 sites answered (WordPress 3, Wix 2, Squarespace 1, GitHub Pages 1, unknown 2) and 27 pages were read; 3 domains no longer resolve, 1 page is a 404, 1 site redirects to SRCF's Raven-style login (`nevar.srcf.net`), 1 stated website is a short link to a Discord invite, 1 Linktree is disallowed. 1 site's robots.txt blocks AI crawlers (read without the LLM); on 1 the LLM found the pages are not the society's. 8 LLM calls (average 16 s, 8 in parallel): 76 values, 62 quotes exact and 5 normalised; of the 9 unverified, 7 are tags (never quoted, always `inferred`).

**Events pages (stage `website_events`, `sources/websites/events.py`, prompt `website_events_v1`; 2026-10-09).**

- **Which pages:** for every organisation whose home page enrichment read, the home page when it lists upcoming events ("upcoming events", "what's on", "term card" …) and at most two pages inside the site whose link says events / calendar / what's on / term card / programme / fixtures / upcoming / diary (enrichment's "events" page first) — never a past-events archive, never a path dated by an earlier year. Read with the society-website purpose (D3), from enrichment's cache when younger than 3 days; `noindex` pages are not read and `nofollow` stops the discovery.
- **Seeded websites (`sources/websites/seeds.py`; 2026-11-11):** a society whose registers state no website is never visited, though it may publish its programme on a site of its own. A seed gives it that website, verified by hand and tied to the society by an identifier a register carries (SU id, Instagram handle). `enrich` then reads it like a stated website (after any a register states, with the same own-site, robots.txt and AI opt-out checks), and `website_events` reads its events pages from the first daily run, before the weekly enrichment has read it. Cambridge only. First seed: the Women in Law Society (SU 26499, no website on its profile) → https://www.cambridgewomeninlaw.org/, a Squarespace site whose footer links instagram.com/camwomeninlaw, the handle on the SU profile; its `/events` page lists the term's events as text with yearless dates ("MON 23 NOV"), no feed and no structured data. Checked live 2026-11-11: 2 upcoming events read, 2 past ones dropped. Added 2026-12-04 (missed-coverage review): the Biotechnology Society (SU 25613) → https://cubiotech.co.uk/ (links instagram.com/cubiotech, the SU handle, and the Sympa list soc-cubiotech); the Commercial Negotiation Society (SU 20665, `cucns`) → https://cucns.soc.srcf.net/cucnswebsite/ (links the SU profile and its handle cambridgenegotiationsociety); Brickhouse Theatre Company (Camdram `brickhouse-theatre-company`, Robinson) → https://brickhousetheatre.co.uk/ (the SRCF account brickhouse.soc.srcf.net redirects there; the site names the company and Robinson College; its Instagram is not the SU handle, so the tie is the Camdram entry).
- **Confirmed websites (ENG-158; 2026-11-11):** the same without a code change. A listing request that points to the society's own events page is drafted as a plan; the request agent reads the site first and shows the broker what ties it to the listing (it links one of the listing's social accounts, or `enrich.own_site`) and the events it finds. On the broker's confirmation Convex keeps the website (`websiteSources`), and `enrich` and `website_events` read the list at the start of each run (`POST /api/pipeline/requests/websites`, `seeds.confirmed_websites`), with every check a stated website gets. Runbook: docs/ops-vps.md §13.
- **Structured data first:** JSON-LD / microdata `Event` items (any `…Event` type, inside `@graph` too) are read by a parser: name, start and end (a date without a time is all day; `endDate` is inclusive; a span of whole London days, 00:00 to 23:59, to a later midnight or to a date-only `endDate` (its inclusive last day), is all day too: The Events Calendar publishes its "all day" events so, and the German Society's 7 upcoming calendar events showed "00:00–23:59" on 2026-11-04, ENG-37; other sources' parsers are unchanged), location (place name and locality, or "Online"), URL, image (stored as our copy), description, cancellation / postponement. On 2026-10-09 only 3 cached pages had any, all past.
- **Then the bulk model** over the cleaned page text (contacts redacted, ≤ 12,000 characters). Every event must carry a `when_quote` that is on the page and holds its date — the day number with a month, a numeric or ISO date, or a term week with a weekday; relative days are dropped (a page has no date of its own). Pages keep last year's programme online without its year, so a calendar date's year must be the one its quote states. A yearless date needs two signals (review 2026-10-10: a 2020-21 archive whose weekdays fall on this year's dates, last season's fixtures and a "2025/2026 season" post were published as this autumn's events): never from a page about an earlier season (its seasons are all earlier ones, a results column is scored "2025-26", or the latest year it names is last season's), and either its stated weekday falls on the date that year *and* the page names this year or the term or most of its own weekday-dated dates fall on their weekdays this year (at least three, more than twice as many as those that do not — chance matches one in seven; the Turkish Society's page names no year but its three dates are this year's), or, with no weekday, it lies within eight weeks of the day the page was read. The year is then our inference: the start is `inferred`. A run of days ("Tue 26 Jan - Sat 30 Jan 2027") is one all-day event ending at midnight after its last day. A venue's booking calendar is no events page: a page that invites groups to book its rooms (the Hawks' Club's), and rows titled "<group> – Lounge", are left out. Term weeks need the term the page names (or its URL / title). A time-less event is all day, its start `inferred`. The reference date the model is given is the Thursday that starts the week, so re-reading a page within the week hits the reply cache.
- **Which events:** between today and nine months ahead; `public`, or `members_only` where the page says so; organised by the site's organisation; external id `<org key>:<date>:<title slug>` for both paths. A reading another source also lists is merged into that source's event at load (data-model §2, "One event, several sources").
- **Estimate (2026-10-09, offline: enrichment's cached pages, real model):** 358 sites read by enrichment; 192 had a cached events page or a home page listing events; 140 upcoming events from 32 sites. Left out: 406 past, 113 without a dated quote, 42 whose stated weekday does not fall on the date (last year's programme), 30 beyond nine months, 12 yearless dates months ahead. Live trial on 5 sites whose events pages were not cached: 4 events (1 site). At load, 5 of them merge into Camdram shows (the ADC's own listing) and 1 into another page of the same site.
- **Full harvest 2026-10-09:** 361 sites, 289 events pages, 34 structured events, 282 model reads; 181 events from 33 sites (left out: 424 past, 142 without a dated quote, 56 whose weekday does not fall on the date, 33 outside the window, 17 yearless months ahead). At load 11 merged into Camdram shows and 1 into another page of the same site; 167 website events are upcoming.
- **Yearless dates near the reading (2026-10-10).** A date within eight weeks of the day the page was read is trusted whether or not its quote names a weekday (a weekday that falls on it is a second signal, not a hindrance); one that does not fall on it is still left out. The date rules for pages and cards are one module, `extract/dating.py`.

**Cards on the page (`website_events`, `page_card_events`; 2026-10-10).** Many societies publish their programme only as images on their events page. The German Society (https://german-society.org/our-events/, checked live 2026-10-10: robots.txt allows; no date in the page's text) shows, under "– MICHAELMAS TERM 2026 EVENTS –" / "TERM CARD", a slideshow of 13 PNGs (`/wp-content/uploads/2026/10/term-michel-27-00.png` … `-12.png`, lazy `data-src`, every slide twice, 0.3–2.6 MB, `Last-Modified` Tue 6 Oct 2026), so it showed "No upcoming events".

- **Which files** (`sources/termcards.py` `card_images`): every `<img>` (its `data-src`, or the widest `srcset` copy) and every linked PDF or image of a page read for events whose alt text (up to 80 characters; a longer one is a photo's caption), title, link text or file name says term card, a term ("Michaelmas", "MT26"), poster, flyer, programme, schedule, calendar, events, or a date ("saturday-10-october"), or that sits right under a heading announcing a programme (term card, programme, upcoming, this term, what's on, a term's name, calendar). Never: anything in the navigation, header or footer; logos, icons, sponsors' and partners' images, social-network buttons, forms and policies; camera and stock photos (`DSC…`, `IMG_…`, unsplash); GIFs; anything under a heading of past events, photos or a gallery; sponsors' and committee sections unless the file names a card; images shown smaller than 300 px or longer than four to one (strips, banners); Meta's CDNs (an Instagram widget). One file once a site: resized copies (WordPress `-1024x576`, Wix `/v1/fill/…`, sizing queries) are the same file, and the original upload is fetched.
- **Slides labelled by term and number, and term card pages (review 2026-10-10).** A file named by a term's abbreviation and a slide's number or year ("MT - 2.PNG", "MT26") is a card; on a page that is itself a term card (its URL or title says term card: the Scandinavian Society's `/termcard-1`, a gallery without a heading, whose "MT - 2.PNG" slide with the Welcome Drinks and the Brunch was skipped), every image of the main content is a slide — except one whose alt text names an organisation (its logo), camera photos, icons and strips. "Programme" and "what's on" pages are not taken whole: on the cached pages they show photos and show posters as often as cards (23 term card pages, 5 more files).
- **Old cards, before any request** (`card_stale_reason`): a past term or only earlier years in the file's URL, alt text or label ("Lent 26’", "lt2026", "2024 Lent.pdf"), else in the heading right above it ("Lent Term 2025"); a dated path (WordPress `/uploads/2025/10/`, a blog's `/2025/10/`, Drupal's `/files/2024-10/`) before 1 March of this academic year's first year; on a page about an earlier season (`page_dating`), every card that does not date itself this year. After the fetch: a `Last-Modified` before that day.
- **Fetch and AI.** The society-website purpose bound to the page's site (D3): a card on a CDN keeps the CDN's robots.txt and AI opt-outs. The cards are the page's content: a page that keeps AI out (robots.txt or `noai` / `noimageai`) shows none to read, unless the D3 override lifts it (`ai_optout_override:society` on the cards' events). At most 15 cards a page.
- **Read** through the termcard path (§21, `extract/cards.py`, the strong model's vision), with the page's words beside the card (alt text, label, the heading above, the page title) as a hint to its term and the page's own year (`page_dating`) as a signal. At most 150 new vision calls a run (`CallBudget`; a cached reply costs nothing). The events are `termcard` events: source URL the card file, swept by the page that shows it (its identity claims are the page's, so a card the page stops showing is withdrawn), public (or members only where the card says so), organised by the site's organisation; one reading per event (a poster and the term card both show the evening: the timed, then the fuller reading — also when they name it differently, a timed and an all-day reading of one organiser on one London day where one's title is in the other's title or description: the Italian Society's "Cinema ItaSoc" row, described "The Last One for the Road", and the film's poster "THE LAST ONE FOR THE ROAD" at 20:15), none the page's own text lists that day under a similar title (its quotes checked, it beats a reading off an image — the Turkish Society's card "4:30" was read as 04:30, its page says 16:30); other sources' readings merge at load (data-model §2).
- **Survey 2026-10-10** (offline, the 291 cached events pages of 351 sites): 267 files picked on 72 pages, 122 not old (the Rambling Club's and the Tolkien Society's archives of past cards, the Belgian Society's earlier terms by the heading above each, are left out before any request).
- **Live trial 2026-10-10** (6 sites, no Convex writes): German Society 13 cards read, 11 upcoming events — Oktoberfest Fri 16 Oct 18:30, Sophie von der Tann Thu 22 Oct, BCG Wed 28 Oct 17:00, the AfD panel Tue 3 Nov 18:00, Med Club Night Sat 7 Nov, Pub Night with the Czech & Slovak Society Tue 10 Nov, Bain Thu 19 Nov, European Night Sat 21 Nov, the ambassador's fireside chat Wed 25 Nov 15:00, Coffee & Cake Sat 28 Nov, Christmas Feast Sat 5 Dec — and, past by then, the Term Opening Pub Night (Thu 8 Oct 19:30) and the Freshers' Fair (6–7 Oct). Left out: three dates whose printed weekday does not fall on them (the pub night's own poster "WED 8th October" — the socials slide says Thursday —, the Oxford trip "SAT 25th October" — the calendar slide puts it on Saturday 24 —, QuantCo "THU 11th NOV", a Wednesday), the calendar slide's 18 entries (a weekday column without its week: no dated quote) and "Formal Swap … During week 3" (no day). Italian Society 3 cards, 12 events; Turkish Society 6 cards, 3 new events (3 already on its page); Railway Club 1 card, 8; Buddhist Society 1 card, 12; Roleplaying and Tabletop Gaming Society 1 card, 8.

## §15 Ticketing

- Fixr returns 403 to scripts and has no public API, so we store links only.
- The Luma public API needs Luma Plus.
- The Eventbrite search API is dead.
- Dice offers a partner-only API.
- Store organiser URLs as feeds only.

## §16 Mailing-list inbox

**Flow**
- **Since D12 (2026-11-08):** Joshua's @cam.ac.uk Outlook rule **redirects** mail that carries a `List-Id` header to an unguessable alias on the camsocs.uk Google Workspace; a Gmail filter labels it Lists, and a VPS relay posts it to `POST /api/inbound/email` as provider-agnostic JSON (setup: `docs/setup/inbox-instagram.md`, J3/J4). The Resend route below stays in the code, unused: Resend's free plan counts received mail against the sending quota.
- Originally (2026-10-07): the redirect went to an address on a Resend receiving subdomain.
- Resend posts an `email.received` webhook to the Convex HTTP route `POST /api/inbound/email` (`webapp/convex/http.ts`). The webhook carries metadata only; the route verifies its Svix signature, then fetches the body, headers and attachments from Resend's Receiving API and stores the mail in the internal `inboundEmails` table as `pending`.
- The pipeline stage `inbox` extracts events and marks each mail `done` / `skipped` / `failed`, or `retry` after a transient failure (LLM or Convex transport; the note is the exception's class name only). Convex counts the attempt (`attempts`), `inbound/pending` passes over the mail for 6 hours so one bad mail cannot hold the oldest-first queue, and the third attempt makes it `failed` ("gave up after 3 attempts: <class>"); failed mail is requeued by hand only (`ingest/inbound:requeueFailed`, setup J3). A deployment that refuses `retry` leaves the mail `pending`, as before (ENG-284).
- At receipt the server also stores the `Auto-Submitted` and `Precedence` headers' keywords (`autoSubmitted`, `precedence`: lower-cased, parameters cut, ≤ 40 characters) when the relay's headers carry them; `inbound/pending` passes them to the stage. Queue health is read as counts only (`POST /api/pipeline/inbound/summary`, `camsocs inbox-summary`, the monitor's `inbox_queue` check): never a subject, sender, body, list name or message id.

**Resend, checked 2026-10-07** (https://resend.com/docs/llms.txt and the pages it lists)
- Event `email.received`: `{type, created_at, data: {email_id, created_at, from, to[], cc[], bcc[], received_for[], message_id, subject, attachments[{id, filename, content_type, content_disposition, content_id}]}}`. "Webhooks do not include the email body, headers, or attachments, only their metadata."
- Body and headers: `GET https://api.resend.com/emails/receiving/{email_id}` → `{html, text, headers, …}`; `?html_format=cid` keeps inline images as `cid:` references instead of base64 data URIs.
- Attachments: `GET https://api.resend.com/emails/receiving/{email_id}/attachments` → `data[{filename, size, content_type, download_url, expires_at}]`; each `download_url` is valid for an hour.
- Signature: Svix headers `svix-id`, `svix-timestamp`, `svix-signature`; HMAC-SHA256 with the base64 part of the endpoint's `whsec_…` secret over `id.timestamp.body`; `svix-signature` may hold several space-separated `v1,<base64>` entries. Verified with Svix's published example (https://docs.svix.com/receiving/verifying-payloads/how-manual).
- Retries: immediately, 5 s, 5 min, 30 min, 2 h, 5 h, 10 h, 10 h. Our route answers 502/503 when the Receiving API failed or is not configured, so a mail is fetched again later; `messageId` dedupe makes retries safe.
- Receiving needs an MX record on a (sub)domain verified in Resend; a forward straight to Resend's SMTP host is dropped.

**The route** (`POST /api/inbound/email`)
- Two senders: Resend (Svix-signed, `RESEND_WEBHOOK_SECRET`; content fetched with `RESEND_INBOUND_API_KEY` or `RESEND_API_KEY`, which needs full access) and a provider-agnostic JSON body behind `Authorization: Bearer $INBOUND_EMAIL_SECRET` (`webapp/lib/inbound-email.ts` documents the shape). Either secret unset → 401 for that sender.
- `INBOUND_EMAIL_RECIPIENTS` (comma-separated, required: unset accepts no mail) drops mail not addressed to one of those addresses: use an unguessable local part, so strangers who learn the receiving domain (public in its MX record) cannot post events. A redirected list mail keeps the list's address in `To:`, so the check also reads Resend's `received_for`, `Delivered-To`, `X-Original-To`, `Resent-To` and the `for <…>` of `Received` headers, after fetching them.
- **Sender verification.** Headers and body are written by whoever sends a mail. The route records `senderVerified`: a trusted receiver (`INBOUND_TRUSTED_AUTHSERV_IDS`, default `mx.microsoft.com`) reported DMARC pass, or an aligned DKIM pass, for the `From` domain — in the highest-instance `ARC-Authentication-Results` (on the Outlook redirect, Exchange's own seal, which a sender cannot place above), else the first trusted `Authentication-Results`. Verdicts without an authserv-id prove nothing. This reads verdicts; it does not verify signatures — the recipient allowlist is the first gate.
- Limits: 15 MB per request, 100 000 characters of text, HTML ≤ 2 MB (to storage), at most 10 attachments of ≤ 5 MB each. Only images, PDF and calendar files are kept, never SVG; skipped files are named in `extractionNote`.
- `receivedAt` is the mail's `Date` header when it lies between a week before and a day after receipt, clamped to now (the claims API refuses future retrieval times); else when Resend received it.
- Nothing in `inboundEmails` is returned by a public function. Files reach the pipeline only through `POST /api/pipeline/inbound/file`, which serves a file only for the mail it belongs to.

**Extraction** (stage `inbox`)
- **Robot mail first** (ENG-284; `sources/inbox.py` `robot_reason`), before the sender is identified and before any model call. Subscribing to ~186 lists made their software write back: 92 of the first 118 mails were Sympa `-request` welcomes and confirmations without a `List-Id`. Recognised from the envelope, never the body: a robot sender — `sympa@`, `listmaster@` or `mailer-daemon@` on any host, and on a list host only (lists.cam.ac.uk, lists.srcf.net) a local part ending in `-request`, `-owner`, `-editor`, `-bounces`, `-subscribe` or `-unsubscribe`, or Sympa's VERP `bounce+…@` (a society's own `news-editor@` or `events-owner@` is a person); `Auto-Submitted` other than `no` (RFC 3834) or `Precedence: junk` / `auto_reply` (stored at receipt; mail stored before ENG-284 has neither); then, as a secondary signal, a subscription-admin subject ("Welcome to list soc-x", "Please Confirm Subscription", "Subscription confirmation", "You have been (un)subscribed") — only on mail without a lists.cam.ac.uk `List-Id` (Sympa's robot mail has none, a post it distributes always has one), not from a list's own posting address, and with no event information in the subject (a time, a day, a date, "events", "termcard", "drinks"…). Such mail is `skipped` with the note `robot mail (<reason>)` and claims nothing: no organisation, no `lastActiveAt`, no list recorded as seen for the worklist, no events. A list name read from a robot address loses its suffix (`soc-x-request` → `soc-x`).
- Mail without a list signal (no `List-Id`, no lists.cam.ac.uk sender, no inline-forwarded list header) and not from a known organisation is `skipped` before any LLM call.
- The sender is identified deterministically, and only for a verified sender (above), strongest first: `List-Id` (or a lists.cam.ac.uk sender, robot suffix cut) → its list, then its society component (`soc-cugs-news` → `soc-cugs`): a Sympa list on record; else a public `soc-` list that `camsocs worklist` matched by short name or alias and persisted (`var/state/sympa-matches.json`; a match by description alone is not used, nor one that contradicts a list on record or would break a tie); else a Mailchimp audience in the committed map (`pipeline/src/camsocs_pipeline/data/mailchimp_lists.json`, from each society's own sign-up form). The note says which: `list soc-x`, `list soc-x (matched)`, `list <id> (Mailchimp map)` (ENG-284, `resolve/lookup.py` `list_owner`). Then the exact sender address; the sender's own domain (never webmail, cam.ac.uk or other shared domains). Never from a display name, a list's name phrase or an inline-forwarded header block. A society name the model reads from the sign-off of a verified list mail counts only when its quote is verified. An unverified mail is never attributed: its events have no organiser, and it claims no organisation's activity (`lastActiveAt`).
- talks.cam-relayed mail never reaches the model (PLAN.md 2026-10-10): a mail talks.cam sent (a talks.cam.ac.uk sender or `List-Id`, or the sender of an inline-forwarded block in it), or one whose text links a talks.cam talk or series (`talks.cam.ac.uk/talk/`, `/show/`) anywhere, is skipped whole before any model call, attachments included: talks.cam content is parser-only (§6), and the talks come from the `talks_cam` stage. In any other mail a paragraph (blank-line separated block) that still mentions talks.cam.ac.uk is removed deterministically before any text reaches a model — from the body, a PDF attachment's text layer, and the subject, which is dropped if it holds one — with the note `N talks.cam paragraphs removed` (ENG-284); a PDF attachment whose text layer links a talk is not read at all.
- Before the text goes to the LLM (bulk model, prompt `email_events_v1`) it is cleaned deterministically (`extract/mail_text.py`, DPIA-lite R-4): quoted replies, forwarded-message headers, signatures and sign-off blocks (a line naming an organisation stays) and list footers are cut out, then e-mail addresses and phone numbers redacted. Every cut gives way to event information (ENG-284): when the reply above it has no time or date line of its own (a header line is none), a quoted original keeps its paragraphs with event information (without their `>` markers, the "On … wrote:" line, the header block and any line that is only a contact), and nothing else; a `--` block is cut whole when it is at most 8 lines with no time or date, and otherwise only its paragraphs holding a contact (an address, a phone number, a "Tel:" label) are cut down to their time or date lines and organisation names; a header block (English, German, French, Spanish or Italian names) needs a header-shaped `From:` and a `Sent:`/`Date:` with a year, a `Subject:` or an address, so "From: 7pm / To: 9pm" stays; a sign-off stops at a time, date, price, venue, link or "P.S." line and keeps of a line naming an organisation only its organisation and post, not the person; in a paragraph with event information only the footer lines go, and after its last event line (a link alone is none) everything from a footer line on. Phone numbers are redacted when phone-shaped (UK `0…`, `+44`, `+CC`) and not labelled as an order, code, ID, ref, ticket, invoice or transaction (a UK mobile number is redacted whatever its label); inside a URL only a WhatsApp number (`wa.me/…`, `?phone=`) or a `tel=` / `phone=` / `mobile=` value is. Quotes are checked against that cleaned text. A mail that is all footer once cleaned (a Sympa welcome) is never sent.
- Dates such as "Wednesday of Week 3" are resolved in code from the verified Full Term dates (§19) and the mail's date, never by the model.
- Attached images and PDFs (posters, termcards) are read with the strong model's vision when the text found no events, says to see the attachment, or the file is named like a termcard. Values read only from an image cannot be checked and stay `inferred`.
- External ids are scoped to the organisation (`<orgKey>:<date>:<title slug>`), so a weekly mail repeating an event updates it. Events another staged source already has (same organiser, start minute, similar title) are dropped.

**Visibility:** `cam_only`, or `members_only` when the mail says so. Never public. The mail's `sourceUrl` is `inbound:<message-id>`, never shown publicly.

**Fact:** external forwarding is possible from Cambridge Exchange Online (Engineering IT help: https://help.eng.cam.ac.uk/email/forwarding-your-email/).

## §17 Meta Instagram Business Discovery

**Access**
- It needs Joshua's own Instagram professional account, linked to a Facebook Page, a developer app and a Facebook User access token with `instagram_basic`, `instagram_manage_insights` and `pages_read_engagement` (setup: `docs/setup/inbox-instagram.md`, J5).
- It covers professional (business or creator) target accounts only; age-gated accounts return nothing.
- The pipeline reads `META_IG_USER_ID` and `META_ACCESS_TOKEN` from `pipeline/.env`. Without both, the `instagram` stage notes "skipped: not configured" and succeeds.

**API, checked 2026-10-07** (https://developers.facebook.com/documentation/instagram-platform/instagram-api-with-facebook-login/business-discovery.md and the IG Media reference)
- `GET https://graph.facebook.com/v25.0/<META_IG_USER_ID>?fields=business_discovery.username(<handle>){id,username,media.limit(12){id,caption,timestamp,media_type,media_url,permalink,thumbnail_url,children{media_type,media_url}}}`. v25.0 was the latest version that day.
- `media_url` is omitted for media containing copyrighted material (often Reels audio). `caption` excludes the `@` symbol unless the app user administers the page.
- The token travels in `Authorization: Bearer`, never in the URL (so it cannot reach a log).

**Rate limits**
- Business Discovery is under Platform rate limits, not the Instagram business-use-case limits. The `X-App-Usage` header reports `call_count` as a percentage; throttling answers error codes 4, 17, 32 or 613.
- We send one request at a time, at least 2 s apart, at most 100 handles a run. A run stops at the first throttle or once `call_count` reaches 80 %.
- Rotation: never-checked handles first, then the longest unchecked; a handle is due again after 20 h, or after 14 days if it is not a professional account (error 110 / subcode 2207013). An invalid token (codes 10, 102, 190, 200) fails the stage with a message to renew it.

**Data:** captions, timestamps, permalinks and media URLs of posts from the last 60 days. Captions are read by the bulk model (`caption_events_v1`); when a caption points at the image ("see poster", "swipe for our termcard"), the strong model reads up to four images (`image_events_v1`). Image-only values stay `inferred`.
- Events are `public` (the society published them), or `members_only` when the post says so. Their `sourceUrl` is the post's permalink, a link we never fetch.
- Images are downloaded from the `media_url` the API returned (Meta CDN hosts only: `*.cdninstagram.com`, `*.fbcdn.net`) and stored as our own copy, never hotlinked, because SocTrackr's hotlinked CDN URLs expired within days.
- `orgInternal` learns the handle, whether it is a professional account and its Instagram id; the newest post's time is a `lastActiveAt` claim.

**Also:** the Basic Display API has been dead since 4 Dec 2024. instagram.com itself is never fetched.

## §18 SocTrackr (reference only)

- `https://www.soctrackr.com/api/get-all-sources` lists 155 Instagram handles.
- The repo has no licence, so we do **not** reuse its data without the author's permission. We may use it as a sanity check of coverage.

## §19 University Full Term dates

**Source:** `https://www.cam.ac.uk/about-the-university/term-dates-and-calendars` (the University's official term-dates page). Checked **2026-10-07**; the page states each date verbatim, e.g. "Full Term starts: Tuesday 6 October 2026". Cross-checked the same day against the University-domain search index (`cam.ac.uk` results quoting the same dates).

| Academic year | Term | Full Term starts | Full Term ends |
|---|---|---|---|
| 2026-27 | Michaelmas | Tue 6 Oct 2026 | Fri 4 Dec 2026 |
| 2026-27 | Lent | Tue 19 Jan 2027 | Fri 19 Mar 2027 |
| 2026-27 | Easter | Tue 27 Apr 2027 | Fri 18 Jun 2027 |
| 2027-28 | Michaelmas | Tue 5 Oct 2027 | Fri 3 Dec 2027 |
| 2027-28 | Lent | Tue 18 Jan 2028 | Fri 17 Mar 2028 |
| 2027-28 | Easter | Tue 25 Apr 2028 | Fri 16 Jun 2028 |

**Use:** seeded by the pipeline stage `term_dates` (`pipeline/src/camsocs_pipeline/seeds/term_dates.py`) into `termDates`, and used for events' `termWeekLabel`.

**Week convention (for labels):** Full Term starts on a Tuesday; a student "week" runs Thursday to Wednesday, so Week 1 begins on the first Thursday of Full Term and Week 0 is the week before (as Camdram and CUCBC label weeks, LB §3). Labels run from Week 0 to the week holding the last day of Full Term (Michaelmas 2026: Week 9 = Thu 3 – Fri 4 Dec).

**Rule:** add a year only after reading it on the official page; never extrapolate.

## §20 Sympa public list search

**Location:** `https://lists.cam.ac.uk/sympa/search_list/soc-`, one server-rendered page. Checked **2026-10-07**: 1,077 results, of which 1,030 list names start with `soc-`, from 627 societies (the brief counted 1,078 and about 629).

**robots.txt:** `https://lists.cam.ac.uk/robots.txt` answered 404 on 2026-10-07 (no rules, so allowed). The page sets a session cookie; our client never stores one.

**Naming:** University society lists are `soc-<society>[-<group>]` (UIS: https://help.uis.cam.ac.uk/node/1449).

**Fields:** list name (from the `/sympa/info/<list>` link) and description (the item's text). Nothing else.

**Traps**
- Each list's **address is written by a `document.write` script**, i.e. obfuscated. It is never decoded or reconstructed; subscribing needs only the list *name*.
- `/sympa/info/<list>` pages name the **owners and moderators**: personal data. They are never fetched.
- Lists outlive their societies (`soc-ciccu-events2017`), so a list proves nothing about activity.
- The search also matches non-society names (`caius-engsoc-2024`); only `soc-` names are kept.
- Committee, cohort and year lists (`-committee`, `-exec`, `-alumni`, `-2017`) are not for joining; the worklist prefers announcement-style lists (`soc-x`, `-announce`, `-news`, `-events`, `-interested`, `-info`, then `-members`).

**Subscribing** (UIS: https://help.uis.cam.ac.uk/node/1444): send `subscribe <list-name>` as the subject or first line to `sympa@lists.cam.ac.uk`; most lists ask the owners to approve.

**Use:** `camsocs worklist` (once a day at most; `sources/sympa.py`). It writes `var/reports/sympa-soc-lists.csv` and ranks organisations for Joshua's manual sign-up (`var/reports/mailing-list-worklist.csv`). The `enrich` stage also reads the search (at most once a run, cached a day, and only when a society's page names a list by an old Mailman link or as `soc-…` text) to confirm that the named list is public and still there (§14 "Mailing lists"); a name the search does not list, or a run where it cannot be read, gives no `mailingList`. A list matched to an organisation by the worklist only (by name or description, with nothing on the society's own pages) is still never claimed: publishing those needs a source type of its own and an owner decision.

## §21 Termcards

**Inputs:** `termcardUrl` values claimed by other harvesters (SU profiles, society websites).

**From a society's own website** (`sources/websites/enrich.py` `_termcard_on_pages`, 2026-12-04): first a link whose anchor or URL says term card (`MT26_term-card.png` too), unless it is a blog's tag, category or archive page or names only a past term; else a term card file a page read shows or links in its main content (`termcards.term_card_files`: "term card" in its alt text, label, file name or the heading above it, or a term or Freshers' with a programme / schedule / timetable word, one of them in the file's own name or alt text), only when its own words name the current or a coming term or year (a full date in a file name, a screenshot's time stamp, is no year it names), or its dated upload path is at most 120 days old, or the heading above it names this term, and never under a heading that names only past terms ("UPDATED: Easter 2026 Termcard") — the value is the file; else a page with a short heading that announces its term card as text for this term ("Termcard (Michaelmas 2026)"), never a line that says the card is still to come ("will be uploaded when confirmed", "Look out for our … term card", "Nothing on the … term card yet", TBC); else a term card, events or home page that lists this term's programme (`websites/term_listing.py`: at least two dates in the current or next term anchored by a written year or a weekday that falls on them, no bare "Dec 2", no post dates, no calendar widget's run of day headers, a range ("October 13, 2026 - December 24, 2026", a shop item's sale period) by its start only; on a site's home page only under a short "Upcoming…" / "What's on" heading with a date still to come; or a short line naming this term with its year or this academic year beside a programme word, "Fixtures 2026-2027 Season", never a line about applications, membership, sponsors or training or a "programme" that is a proper noun, "the Innovation Programme 2026-27") — the value is the page, `inferred`. Never a page about an earlier season, a past-events or archive path, a page about joining, sponsors, training or a shop (`/membership/`, `/supporters-affiliates/`, `/training/`), or one post or event (a slug of four or more words that names no listing). Replayed on the cached pages of 2-3 Dec 2026, 19 of the 51 societies the coverage review found without a term card get one; samples of 160 other societies added only genuine listings (boat clubs' key dates and races pages, a diary, events pages).

**A public calendar counts as the published schedule** (coverage only, `webapp/lib/broker/society-coverage.ts`): a society with no `termcardUrl` whose events of the current or next term include one read from a calendar feed it publishes (Google Calendar, ICS or Luma, §11) has the coverage page's term card item confirmed. The feed must be one of the society's own captured feeds (`orgInternal` `icsUrls`, `lumaCalendarIds`, `googleCalendarIds`, matched against the event's `sourceUrl`): a society named as organiser on a JCR's, college's or partner's calendar does not publish that calendar. Most such societies' cached feeds held nothing this academic year (a dead calendar is no schedule), which is why the event is required, not the feed.

**Cambridge SU resources** (`/resources/<id>/<name>/`, e.g. https://www.cambridgesu.co.uk/resources/8721/CUHCS-Michaelmas-Term-Card/): checked **2026-10-07**, the resource page answered "Sorry, there was a problem" to an anonymous request, and MSL serves resource files under `/asset/` and `/resourcehandler/`, which the SU's robots.txt disallows for every crawler (`User-agent: *`). Until 2026-10-08 SU-hosted termcards were never fetched (27 skipped in the first full harvest). **Under D3 they are fetched with the society purpose:** profile `/file/<id>/<name>/` links redirect to the SU login, which is never followed (`access_restricted`); a file under `/asset/` is read under the override.

**Fetch:** through the polite client (§ Global rules) with the society purpose (`society_website` when the card is on the society's own domain), at most weekly per card. A page is followed to the first file it links or embeds whose name, label or alt text says termcard / programme / poster, one level deep, robots-checked. Never fetched, recorded as skipped before any request: talks.cam and tbc.xyz (§6), and Instagram, Facebook, LinkedIn and the other networks. A card reaches the model when every host it came through lets AI read it (§14), or the D3 override lifts the opt-out (the events' access note then says `ai_optout_override:society`); otherwise it is skipped ("host keeps AI out").

**Read:** strong-model vision (`image_events_v1`), one path for `termcardUrl` cards and the cards events pages show (§14 "Cards on the page"): `extract/cards.py`. PDFs are rendered page by page (pypdfium2), four pages a model call and at most twelve pages, each call with its pages' **text layer**: quotes are checked against it, so PDF values can be `found`. An image-only card has no text to check against, so its values stay `inferred`. Every event needs its date in a quote (the day number — a card may print the month once, above its rows — or the week and a weekday); a room booking is no event. Replies are cached by the request — the card's bytes and the reference date, the week the card was published (its dated path or `Last-Modified`) or else the Thursday that starts this week — so an unchanged card is asked about once, whichever stage reads it. A termcard URL that is an HTML page linking no card file (a "Term card" page listing the events as text) is read like a society's events page (§14 "Events pages": bulk model, dated quotes). Image files are recognised by their name, by Wix media paths (`…~mv2.png/v1/fill/…`) and lazy `data-src`; a page linking several cards follows the newest-named first.

**Old cards** are not sent to the vision model: a URL or file name naming a term of an earlier academic year ("lent-2024-term-card", "Easter 2026 Termcard.pdf" in 2026-27, short years too: "Lent 26’", "lt2026"; the newest term it names counts) or only earlier years ("2024 Lent.pdf"; a year in a host name is no date), a dated path (WordPress `/uploads/2021/04/`, a blog's `/2021/04/`, Drupal's `/files/2024-10/`) before 1 March of the academic year's first calendar year, or a file whose server says it was last modified before that day (`Last-Modified`; review 2026-10-10: a Belgian Society card last modified in January 2025 gave the 2024 Freshers' Fair as this October's). On 2026-10-09 this left out 9 of the 26 non-SU cards. Meta's media CDNs are never fetched (an Instagram feed a site embeds).

**Dates:** "Week 3 Wednesday" needs the term. The card's own words ("Michaelmas 2026", "MT26") win, then the URL or file name, then the words beside it on the page (alt text, the heading above it), then the card's own calendar-dated rows when they all fall in one verified term (Week 0 to a week after Full Term ends): its week rows are then dated in that term and claimed `inferred` (the card states the week, not the term). A card that gives none of these keeps only its calendar-dated events, because it may be last term's. A yearless date's year needs a second signal (`extract/dating.py`, as on pages): the card names its term with the year and the date falls in it, the card was published this academic year (dated path or `Last-Modified` since 1 July), its weekdays agree with this year, the page showing it names this year or the term, or the date lies within eight weeks; a printed weekday must fall on the date (2026-10-10). **Times:** a row the card prints without a time is all day from London midnight. The model sometimes fills such a row as 00:00–23:59 (or 00:00 alone), so a card row from 00:00 to the day's end, or at 00:00 with no time in its quote ("midnight", "12am", "00:00"; a dotted date such as "Sa, 07.11." is no time), is read as untimed (`cards.untimed`, ENG-37); 00:00 to a real end (a club night to 2am) stays timed. This holds for image and PDF cards and for term cards that are HTML pages (read by the website prompt, `event_source` `termcard`). Replayed over the 19 cached cards the same day with these rules and reference dates (no Convex writes): the same 27 events (the Italian Society's card now read from its original upload instead of a 1000 px copy).

**Estimate 2026-10-09** (offline, cached cards and pages, real model): of 53 known cards, 25 are SU `/file/` links (login wall: `access_restricted` under D3 too), 9 old, 1 unreachable; 18 were read (3 image cards, 15 HTML pages): 23 upcoming events from 4 societies. Most HTML "term card" pages render their programme with scripts or list past events.

**Full harvest 2026-10-09:** 53 cards known, 19 read, 33 events (32 upcoming after the load); skipped 25 `access_restricted` (SU `/file/` login wall), 7 naming a past term, 1 uploaded before this academic year, 1 disallowed by robots.txt.

**Visibility:** `public` (the society published the card), or `members_only` where the card says so. Events another staged source already has are dropped.

## §22 Charity Commission register: the colleges' finances

**Source:** the Charity Commission for England and Wales's daily bulk extract of the register, table `charity_annual_return_partb` (the annual return's Part B: the accounts' headline lines), `https://ccewuksprdoneregsadata1.blob.core.windows.net/data/txt/publicextract.charity_annual_return_partb.zip` (linked from `https://register-of-charities.charitycommission.gov.uk/register/full-register-download`). Researched **2026-11-19**: a public Azure blob, no account or key (the register's API needs both and holds the same data), about 7.6 MB zipped and 29 MB unzipped, rewritten daily around 01:10 UK time with a fresh ETag and `Last-Modified`. The blob host has no robots.txt (it answers 400), so nothing is disallowed (RFC 9309); the register site's robots.txt disallows nothing either.

**Licence:** Open Government Licence v3.0 (the download page's footer: all content OGL v3.0 except where otherwise stated). Attribution, wherever the figures are shown: "Contains public sector information licensed under the Open Government Licence v3.0. Source: Charity Commission for England and Wales, Register of Charities."

**Format:** one tab-separated text file, UTF-8 with a byte-order mark, a header row, no quoting; dates `YYYY-MM-DD 00:00:00.0000000`; amounts in whole pounds. Each charity has its last five financial periods (`fin_period_order_number` 1 = latest); older periods drop off each year, so the site's history keeps the rows it has posted (`collegeFinances` upserts, it never deletes).

**Fields** (the wealth page's measures, `webapp/lib/data/college-wealth.json` "definitions"):

| Page field | Part B column | Not |
|---|---|---|
| `endowmentGbp` | `assets_long_term_investment` (non-current investments) | `funds_endowment` (restricted endowment funds only, much smaller) |
| `netAssetsGbp` | `funds_total` (= `assets_total_assets_and_liabilities`) | |
| `incomeGbp` | `income_total_income_and_endowments` | Part A gross income (`charity.latest_income`, the history table), which differs for 17 of 31 colleges by 0.5–29 % |
| `periodEnd` | `fin_period_end_date` | |

The 31 colleges are matched by `registered_charity_number` (`pipeline/src/camsocs_pipeline/data/college_charities.json`, held equal to the wealth JSON by a test). Year ends: 30 June for 28 colleges, 31 July for Emmanuel, Fitzwilliam and Hughes Hall.

**Cross-check 2026-11-19** against the 2024-25 accounts read from the filed PDFs: net assets 31/31 to the pound; investments 29/31 within £5k (18 to the pound); income 30/31 within £5k (Emmanuel's accounts SOCI includes an endowment-return transfer the return leaves out). The two investment exceptions are overrides: **Clare** files its inflation-swap investments (note 10b) inside long-term investments, which the page's measure leaves out (2024-25 and 2023-24 corrected from the accounts; 2020-21 to 2022-23 held back until their accounts are read); **Newnham**'s 2024-25 return swaps the investments and fixed-assets lines. **Hughes Hall**'s 2024-25 accounts restate the prior year (about £21m moved to current-asset investments), so its fall from the 2023-24 return is a reclassification, accepted as filed after review. The checks also caught **St Catharine's** 2021-22 return, filed in thousands of pounds, and **Newnham**'s 2022-23 return, with the same two lines swapped; both stay `needs_review` until someone reads those years' accounts.

**Checks** (`sources/charity_register.py`), each against the college's previous believable period: a year-on-year change in endowment beyond ±25 %; an endowment above net assets by more than 50 %; the long-term-investments and own-use lines reading better swapped (each closer to the other's previous value); a figure too small to be in pounds (investments or net assets under £1m, income under £100k: a return filed in thousands, caught in the oldest period too); a missing field. A row failing one without a reviewed override is posted `needs_review` with its reasons and the site leaves it out of its figures. Overrides (`pipeline/src/camsocs_pipeline/data/college_finance_overrides.json`) name the charity, the period end, the corrected value or the reason to hold the row back, and the accounts PDF and page they were read from. A correcting or accepting override also pins `registerFiled`, the register figure the reviewer read: if the college re-files and the register says otherwise, the override lapses and the row goes `needs_review` (`override_stale:<field>`). `standing` reviews hold back every period of a college without its own override, for a definition that differs every year: **Clare** (inflation swaps inside long-term investments), so each new Clare year waits for an override read from that year's accounts. Emmanuel's register income is lower than its accounts' total income every year (the endowment-return transfer, about £4m); a later register year shows the register's figure.

**Cadence:** colleges file their annual return and accounts between November and May; the statutory deadline is ten months after the year end (30 April for a June year end, 31 May for July). Observed for 2024-25: the first college on 13 Nov 2025, the median on 30 Mar 2026, the last (Hughes Hall) on 29 May 2026. The stage runs in the weekly `full` group (no timer of its own); a new financial year reaches the ranking only once all 31 colleges have an accepted row for it (`collegeFinances.latestCompleteYear`), expected each year by early June.

**Use:** stage `college_finances` → `POST /api/pipeline/collegeFinances` → `collegeFinances` (docs/data-model.md), read by `/colleges/wealth` (`webapp/lib/college-finances.ts`). A failed download, a renamed column or a college missing from the extract (a renumbered or removed charity; the others are still posted, and the stage fails on every run until `college_charities.json` and the wealth JSON are updated) fails the stage, which the runner reports to the operator. An extract, college list and override file identical to the last posted ones are not posted again. Student numbers and the University's own endowment are not in this source.

## §23 Location resolution: OSM gazetteer, Nominatim, Photon, postcodes.io + Google Places

Stage `locate` (`pipeline/src/camsocs_pipeline/stages/locate.py`, `locate/`), the build contract `docs/locations-and-map.md` §2, decision D13. Researched **2026-11-24**. It fetches no listing: it reads events and talks back from Convex (`locations/pending`, `venues/all`), places each one, and posts venues as claims and one `itemLocations` row per item (`locations/batch`).

**What it reads.** Events with their D1-redacted `venueText`, description, organisers, own `venueKey` and the organisers' usual places (`organiserPlaces`, ≤ 6: an organiser's college, its regular sessions' venues, the venues its latest own events name); talks with their `venue`, `online` flag, abstract, departments (also as usual places) and series. Window: a day ago to 120 days ahead. An item whose stored row carries the same input hash (prompt version, kind, title, description, venue text, venue key, online flag, organisers, usual places) is not read again.

**The model (D13).** Rules first (online only; a Camdram film production with no venue of its own and no screening venue → `film`, no venue (r6, 2026-11-24: a short film, a shoot, Camdram's "On Location"; only this rule makes `film`); the event's own venue with coordinates; the venue text naming a known venue or alias exactly, with the room it adds). The rest go to the bulk model (`gpt-6-luna`, the strong model as fallback, and once more on the strong model when a reply still fails validation) with prompt `extract/prompts/locate_v2.md` (2026-11-24; `locate_v1` replies are not reused, so every item was placed again), shown the item, the organisers' usual places and up to 60 known venues (best word overlap, the colleges and the main University sites). The reply always names the building (`name`, `address` with postcode, `osm_query`, `country`), also when it picks a known venue's key; it may flag the place `outside_cambridge` (an away fixture at the opponent's course, a tour venue abroad, a conference elsewhere). The venue is the key's when the key is known and fits the item, else the known venue of that name or alias, else the geocoded building; an invalid key never loses the item. The reply's validation is lenient (blank fields, camelCase keys, a bare string for a building, unknown precision words are read, not refused). Replies are cached by input hash (`var/cache/llm/locate_v2/`). **talks.cam text may be given to the model here** (D13, Joshua's decision: talk text may be given to the model to resolve the venue). The exception covers location resolution only. Fetching talks.cam is unchanged (§6: Crawl-delay 10, no AI agent fetches its pages), the G1 render boundary is unchanged, and the fetch and claim paths keep refusing talks text (`claims.NO_LLM_SOURCE_TYPES`, `extract/llm.py` `assert_llm_source_allowed`). Nothing the model writes becomes a public claim except a venue's name and address where no source names the object (below); a room or area label is checked to be one short line and never a link, an address or an honorific.

**The Cambridge gazetteer** (`locate/gazetteer.py`, 2026-11-24). Before any request, a Cambridge place is looked up in a committed file of OpenStreetMap features, `pipeline/src/camsocs_pipeline/locate/data/cambridge_places.json` (about 2,400 places, ~0.55 MB), and the curated `cambridge_aliases.json` (lookup names for buildings a listing names differently: "Faculty of Music" → "11 West Road", "Hodgkin-Huxley Seminar Room" → Physiology Building, "RDC" → Ray Dolby Centre; each points at one OSM id of the file). The second production run (2026-11-24, 970 items) left 43 unknown, about 19 of them well-known Cambridge buildings Nominatim does not know by the name a talk gives; talks may not name a venue in the model's words (G1), so they stayed unknown.
- Built by `pixi run locate-gazetteer` (`locate/gazetteer_build.py`): **one** POST to the Overpass API, `https://overpass-api.de/api/interpreter`, with our User-Agent, for named features in the Cambridge box (S 52.15 W 0.03 N 52.26 E 0.22; University-operated features, colleges, institutes and the University's nameless buildings that carry an `occupier` tag in the wider region): `operator~"University of Cambridge"`, `amenity` = university, college, research institute, theatre, arts centre, community centre, place of worship, library, events venue, cinema, concert hall, pub, bar, café, restaurant and the like, `building` = university / college / church / civic / public, `office` = educational institution / research, `leisure` = sports centre / stadium / pitch / sports hall / park …, `tourism` = museum / gallery / hotel, `club`. Bins, car parks, doors and label nodes are left out. Each entry keeps OSM type and id, `name` (else the department of its `occupier` tag, marked `nameFrom: "occupier"`), its other names (`alt_name`, `old_name`, `short_name`, `official_name`, `loc_name`, `name:en`, the `occupier` departments), `operator`, kind, address and point (a way's centre). Overpass's usage guidance asks for few, cached queries: the file is rebuilt by hand now and then and committed, never fetched by a run.
- Licence: ODbL 1.0, "© OpenStreetMap contributors"; the file records its source, licence and read date, and the map credits OpenStreetMap (docs/locations-and-map.md §0.7).
- Matching (`gazetteer.py` docstring): the whole text or a segment that is an alias or a name (on a tie, the segment with more distinctive words, then the later one); else the longest alias or name contained in the text once its address parts are gone (a segment starting with a house number, ending with a street word or holding a postcode, and any "X Street/Lane/Road" run), needing two distinctive words unless it is an alias or a college's own name; else a name with exactly the text's distinctive words (two or more, or one college's short name, "Girton"). Never matched on their own: a room's name ("Chapel", "Library", "Main Hall", "The Bar": only together with its operator college, "Fitzwilliam College Chapel" or "Chapel, Fitzwilliam College"), OSM placeholders and the University itself as a name ("TBA" on Heycock Wing, "Cambridge University"), names under four letters, and a pub's, café's or restaurant's name except as the whole text or a segment of two words or more (never a college's short name: the restaurant "Trinity"). A name shared by places within 300 m stands for the college's main feature, else the one with an address. Each rule has a negative test against the committed data (`test_locate_gazetteer.py`, 2026-11-24 review).
- Claims: a hit is an OSM object, so a new venue carries OSM's own `name` (a trailing "(University of Cambridge)" dropped), `address` and `lat`/`lng`, source type `osm_nominatim` (the OSM-object source type Photon's claims use too; it also covers this file's Overpass data: the value is an OSM object's, whichever OSM service read it), method `parser`, evidence `secondary`, extractor `locate.gazetteer.<field>`, `sourceUrl` `https://www.openstreetmap.org/<type>/<id>`, `retrievedAt` the file's read date. The aliases are only looked up, never posted. A known venue of the place's name is reused (placed from the file when it has no point).
- The resolver version: an `unknown` row's input hash carries `RESOLVER_VERSION` (`<hash>:r2`), so items left unknown by an earlier resolver are looked up again from their cached reply (no model call).

**The geocoding chain** (`locate/geocode.py`). For a place in Cambridge: Nominatim inside the Cambridge box (the `osm_query`, then "<name>, Cambridge"), Nominatim inside the Cambridge region (S 52.05, N 52.35, W −0.10, E 0.35: Great Shelford, Hinxton, Madingley), Photon inside the region (the name), Nominatim's structured search (street and postcode), postcodes.io (the postcode, inside the region). For a place flagged outside Cambridge: Nominatim without a box, narrowed to the model's country (`countrycodes`), then Photon without a box, then the structured search and postcodes.io for a UK address; a worldwide hit must share a word with what was asked and lie in that country. A named OSM feature ends the search. A street, a nameless building or a postcode point is a coarser answer and makes the item `building`; a town or district makes it `area` ("<town> (exact place not known)"), and such a hit never places a known venue's pin. A miss falls back to the enclosing building the model named (`building` precision), else the item is `unknown` with a note.

**OpenStreetMap Nominatim (coordinates).**
- Endpoint: `https://nominatim.openstreetmap.org/search?q=…&format=jsonv2&addressdetails=1&limit=3&viewbox=0.03,52.26,0.22,52.15&bounded=1&countrycodes=gb`.
- Usage policy (operations.osmfoundation.org/policies/nominatim, read 2026-11-24): an absolute maximum of 1 request per second, an identifying User-Agent (ours, `CAMSOCS_USER_AGENT`), results cached on our side; periodic requests count as bulk geocoding and are acceptable only for a small, cached workload. We send at most 300 requests a run, one at a time, and a found venue is stored, so it is never looked up again. A 403 or 429 stops the run's lookups.
- Licence: ODbL. The map credits "© OpenStreetMap contributors" (webapp `/map`, docs/locations-and-map.md §0.7).
- A search is bounded to its box (`bounded=1`) and a result outside it is refused whatever its name: the Cambridge box (S 52.15, N 52.26, W 0.03, E 0.22) first, then the region; only a place the model flags as outside Cambridge is searched for without a box. Structured search: `street=`, `postalcode=` (and `city=`) in place of `q=`. Nominatim's `category` / `type` / `addresstype` say whether a result is a feature, a street or a settlement. `/lookup` (`osm_ids=W…,N…,R…`, `format=jsonv2`, at most 50 objects a request, at most 20 requests a run, paced with the searches) classifies the known venues whose point or name is cited to an OSM object, so a venue that is a town or a street is never an exact place (2026-11-24); its answers are kept in stage state for 90 days, and an old answer stands while its recheck gets no reply. A venue is an area only for `place=*` (not a square, a house, a farm, an island) or an administrative, political, postal or ceremonial `boundary`, a street only for `highway=*` (not a stop); a station, an airport or a protected area is a place to go.
- Claims: source type `osm_nominatim`, method `parser`, evidence `secondary`, `sourceUrl` `https://www.openstreetmap.org/<type>/<id>`, extractor `locate.osm.<field>`. Fields `name` (OSM's own `name`), `address` (from OSM's address parts), `lat`, `lng`: OpenStreetMap's own values. A name that reads as a person's makes no venue. No `aliases`. A transport error, a non-200 status other than 403/429 or an unreadable body is no answer: the item is deferred to the next run, never recorded as not found.
- **A result with no OSM name** (a street, a nameless building) or a postcode point: the venue's `name` is the model's building name, and only when it reads as one (one line of at most 8 words and 80 characters, letters, digits and `'&.,()-` only; no honorific, link, postcode or long number; not the item's own title written back): posted as method `llm`, status `inferred`, cited to the source that placed it (`resolver.model_building_name`). Its `address` is the source's, else the model's when it carries the postcode the venue was placed by (also `llm` / `inferred`). This is the one place the model's wording reaches a claim (owner instruction 2026-11-24, to reach the 98 % coverage target).

**Photon (fallback search, OSM data).**
- Endpoint: `https://photon.komoot.io/api?q=…&limit=3&lang=en`, with `bbox=<minLon>,<minLat>,<maxLon>,<maxLat>` (the Cambridge region) for a Cambridge place. A typo-tolerant index over the same OpenStreetMap data, which finds long official names Nominatim's free-text search misses ("Battcock Centre for Experimental Astrophysics").
- Use: komoot's public instance asks for fair use with no hard published limit (photon.komoot.io, read 2026-11-24); we send at most one request a second, our User-Agent, at most 200 a run, and a found venue is stored. A 403 or 429 stops the run's Photon requests.
- Licence: ODbL (OpenStreetMap data), credited with OpenStreetMap on the map. Its features carry the OSM type and id, so claims are `osm_nominatim` with the object's OSM page as `sourceUrl` and extractor `locate.photon.<field>`.

**postcodes.io (a UK postcode's point).**
- Endpoint: `GET https://api.postcodes.io/postcodes/<postcode>` (no key). A 404 is "no such postcode", an answer; a 5xx, a transport error or an unreadable body is no answer (deferred).
- Data: the ONS Postcode Directory under the Open Government Licence v3.0 ("Contains OS data © Crown copyright and database right; Contains Royal Mail data © Royal Mail copyright and database right; Source: Office for National Statistics licensed under the Open Government Licence v.3.0"), credited on `/map`. The point is the centroid of the postcode's addresses, so a venue placed by it is a `building` inference, never `exact`.
- Use: the last step of the chain, for the postcode in the model's address, and a check of a road Nominatim's structured search found: a road's point further than 250 m from the postcode's gives way to it (until 2026-11-24 the structured search always answered first, so postcodes.io was never asked); requests paced (4 a second at most), at most 300 a run. A Cambridge place's postcode must lie in the Cambridge region.
- Claims: source type `postcodes_io` (new, both vocabularies), fields `lat`, `lng`, method `parser`, evidence `secondary`, `sourceUrl` `https://api.postcodes.io/postcodes/<postcode>`, extractor `locate.postcodes.<field>`; `name` (and `address`) as above.

**Google Places (place ids only).**
- Endpoint: `POST https://places.googleapis.com/v1/places:searchText`, headers `X-Goog-Api-Key` and `X-Goog-FieldMask: places.id` (the IDs-only SKU), body `{textQuery, pageSize: 1, locationRestriction: {rectangle: Cambridge}}`.
- Terms (Google Maps Platform Service Specific Terms §14 "Places API (Legacy and New)", read 2026-11-24): Places content must not be used in conjunction with a non-Google map (§14.2), and latitude/longitude may be cached for at most 30 consecutive calendar days (§14.3). Place ids are exempt from the caching limit and may be stored indefinitely (the owner decision, docs/locations-and-map.md §0.3). The id is never drawn on our map: it only goes into a link that opens Google Maps. So **no coordinate ever comes from Google**: the id builds only the "Open in Google Maps" link (`&query_place_id=`).
- Key: `GOOGLE_PLACES_API_KEY` (pipeline env; GCP project camsocs-515220, restricted to places.googleapis.com, £20 budget alert; vault item "CAMsocs Google Places API key (camsocs-515220)"). Unset → place ids are skipped with a note.
- At most 100 requests a run: new venues and known venues without an id, those used by the run's rows first; a venue Places answered with no place is asked again after 30 days; one Places gave no answer for (a transport error, another error status, an unreadable body) is not stamped and is asked again next run. A 401, 403 or 429 stops the run's requests.
- Claims: source type `google_places`, field `googlePlaceId`, method `parser`, evidence `secondary`, `sourceUrl` `https://www.google.com/maps/place/?q=place_id:<id>`.

**Budgets.** 1,200 items asked of the model (cached replies are free), 500 Nominatim, 200 Photon, 300 postcodes.io and 100 Places requests, 30 minutes. An item a budget, an outage or a model error leaves unfinished gets no row and is tried again on the next run; a dry run reads nothing from Convex and makes no request.

**Monitoring.** The run reports `resolved`, `unknown`, `llmCalls`, `nominatimCalls`, `photonCalls`, `postcodesCalls`, `postcodePoints`, `gazetteerHits`, `placesCalls`, `newVenues`, `modelNamedVenues`, `outsideCambridge` and the next 14 days' `unresolvedShare` (`locations/summary`), with a note above the 2% target. `monitor.py`'s shadow check `location_unresolved_share` (threshold 0.02, decision D9) reads the same summary.
