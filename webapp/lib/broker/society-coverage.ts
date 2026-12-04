/**
 * Society coverage: what we know about each listed society, item by item,
 * for the broker's coverage page (`/dashboard/coverage`). Pure, so the server
 * (`convex/broker/coverage.ts` `coverageRow`, one row per organisation)
 * and the page (which folds the rows into tables) share one definition, and
 * `bun test` checks both.
 *
 * Every item a student thinking of joining might want (contacts, how to join,
 * what it costs, what it does, when it meets) is in one of eight states:
 *
 *  - `confirmed`      — we hold a value: found, owner confirmed or manual;
 *  - `likely`         — we hold a value we could not check: inferred, or
 *                       sources disagree (`conflicting`);
 *  - `none`           — confirmed that the society has none (a recorded
 *                       confirmation, `coverageConfirmations`, still current);
 *  - `none_stale`     — such a confirmation, but older than the handover it
 *                       was good until (30 June): it needs checking again;
 *  - `searched`       — a source was read and the item was not there
 *                       (not found, not published, restricted, unreachable,
 *                       a socials list without that platform, a personal
 *                       address only). Not a confirmation: absent on a page
 *                       is not absent everywhere;
 *  - `unchecked`      — no source has spoken about it (`not_attempted`);
 *  - `withheld`       — removed at the society's request (a field or contact
 *                       suppression, data-model §3): neither known nor a gap,
 *                       and never offered for "none";
 *  - `not_applicable` — the item does not apply (sport fields of a
 *                       non-sports group, college fields of a University one:
 *                       the field registry's `applies`, convex/lib/fields.ts).
 *
 * Coverage counts `confirmed`, `likely` and `none` as known; the open items
 * are `none_stale`, `searched` and `unchecked`. A confirmed absence is not a
 * gap. When a value turns up after an absence was confirmed, the value wins
 * and the row lists the item as `contradicted`, so the stale note is noticed.
 */

export const COVERAGE_GROUPS = [
  "contact",
  "joining",
  "about",
  "activity",
  "college",
  "sport",
] as const
export type CoverageGroup = (typeof COVERAGE_GROUPS)[number]

export const COVERAGE_GROUP_LABELS: Record<CoverageGroup, string> = {
  contact: "Contact",
  joining: "Joining",
  about: "About",
  activity: "Activity",
  college: "College",
  sport: "Sport",
}

/** The items, in display order. `confirmable`: an absence may be recorded
 * (a society can have no Instagram; it cannot have no categories). */
export const COVERAGE_ITEMS = [
  { id: "email", label: "Email", group: "contact", confirmable: true },
  { id: "website", label: "Website", group: "contact", confirmable: true },
  { id: "instagram", label: "Instagram", group: "contact", confirmable: true },
  { id: "facebook", label: "Facebook", group: "contact", confirmable: true },
  { id: "mailingList", label: "Mailing list", group: "contact", confirmable: true },
  { id: "chatChannels", label: "Group chat", group: "contact", confirmable: true },
  { id: "contactFormUrl", label: "Contact form", group: "contact", confirmable: true },
  { id: "howToJoin", label: "How to join", group: "joining", confirmable: false },
  { id: "joinUrl", label: "Join link", group: "joining", confirmable: true },
  { id: "membership", label: "Membership cost", group: "joining", confirmable: true },
  { id: "beginnerFriendly", label: "Beginner friendly", group: "joining", confirmable: false },
  { id: "trials", label: "Trials / auditions", group: "joining", confirmable: true },
  { id: "timeCommitment", label: "Time commitment", group: "joining", confirmable: false },
  { id: "description", label: "Description", group: "about", confirmable: false },
  { id: "logo", label: "Logo", group: "about", confirmable: true },
  { id: "categories", label: "Categories", group: "about", confirmable: false },
  { id: "activityTypes", label: "Activities", group: "about", confirmable: false },
  { id: "audiences", label: "Audiences", group: "about", confirmable: false },
  { id: "accessibilityNote", label: "Accessibility", group: "about", confirmable: true },
  { id: "sessions", label: "Regular meetings", group: "activity", confirmable: true },
  { id: "upcomingEvents", label: "Upcoming events", group: "activity", confirmable: false },
  { id: "lastActiveAt", label: "Recent activity", group: "activity", confirmable: false },
  { id: "termcardUrl", label: "Term card", group: "activity", confirmable: true },
  { id: "collegeKeys", label: "College", group: "college", confirmable: false },
  { id: "sport.sport", label: "Sport", group: "sport", confirmable: false },
  { id: "sport.blueStatus", label: "Blue status", group: "sport", confirmable: false },
  { id: "sport.genderCategories", label: "Gender categories", group: "sport", confirmable: false },
  { id: "sport.venues", label: "Where it trains", group: "sport", confirmable: false },
  { id: "sport.kitCostNote", label: "Kit cost", group: "sport", confirmable: true },
] as const satisfies readonly {
  id: string
  label: string
  group: CoverageGroup
  confirmable: boolean
}[]

export type CoverageItemId = (typeof COVERAGE_ITEMS)[number]["id"]
export const COVERAGE_ITEM_IDS = COVERAGE_ITEMS.map((item) => item.id) as CoverageItemId[]
export const CONFIRMABLE_ITEMS: ReadonlySet<string> = new Set(
  COVERAGE_ITEMS.filter((item) => item.confirmable).map((item) => item.id),
)
const ITEM_BY_ID = new Map<string, (typeof COVERAGE_ITEMS)[number]>(
  COVERAGE_ITEMS.map((item) => [item.id, item]),
)

export function itemLabel(id: string): string {
  return ITEM_BY_ID.get(id)?.label ?? id
}

export function isCoverageItem(id: string): id is CoverageItemId {
  return ITEM_BY_ID.has(id)
}

export const COVERAGE_STATES = [
  "confirmed",
  "likely",
  "none",
  "none_stale",
  "searched",
  "unchecked",
  "withheld",
  "not_applicable",
] as const
export type CoverageState = (typeof COVERAGE_STATES)[number]

export const COVERAGE_STATE_LABELS: Record<CoverageState, string> = {
  confirmed: "Confirmed",
  likely: "Unverified",
  none: "Confirmed none",
  none_stale: "None, recheck",
  searched: "Searched, not found",
  unchecked: "Never checked",
  withheld: "Removed on request",
  not_applicable: "n/a",
}

/** States that count as known (coverage). */
export const KNOWN_STATES: ReadonlySet<CoverageState> = new Set(["confirmed", "likely", "none"])
/** States that are a gap to close. */
export const OPEN_STATES: ReadonlySet<CoverageState> = new Set([
  "none_stale",
  "searched",
  "unchecked",
])

/** Why a `searched` item has no value. */
export type SearchedReason =
  | "not_found"
  | "not_published"
  | "access_restricted"
  | "unreachable"
  | "not_listed"
  | "personal_only"
  | "none_upcoming"

export const SEARCHED_REASON_LABELS: Record<SearchedReason, string> = {
  not_found: "not found on a source",
  not_published: "source has no such field filled",
  access_restricted: "behind a login",
  unreachable: "link did not answer",
  not_listed: "socials known, this one not listed",
  personal_only: "only a personal address",
  none_upcoming: "no upcoming event on any calendar we read",
}

/** The provenance of one field, as `FieldMeta` stores it (data-model §1). */
export type MetaLike = { status: string; missingReason?: string; sourceUrl?: string }

/** The internal source a suppression's negative claim cites
 * (convex/lib/suppressions.ts `suppressionSourceUrl`). */
const SUPPRESSION_SOURCE = "suppression:"

type ItemVerdict = { state: CoverageState; reason?: SearchedReason }

const CONFIRMED = new Set(["found", "owner_confirmed", "manual"])
const LIKELY = new Set(["inferred", "conflicting"])
const SEARCHED_REASONS = new Set<string>([
  "not_found",
  "not_published",
  "access_restricted",
  "unreachable",
])

/** One field's state from its provenance alone. */
export function stateFromMeta(meta: MetaLike | undefined): ItemVerdict {
  if (!meta) return { state: "unchecked" }
  if (CONFIRMED.has(meta.status)) return { state: "confirmed" }
  if (LIKELY.has(meta.status)) return { state: "likely" }
  if (meta.status === "not_applicable") return { state: "not_applicable" }
  if (meta.sourceUrl?.startsWith(SUPPRESSION_SOURCE)) return { state: "withheld" }
  const reason = meta.missingReason ?? "not_found"
  if (SEARCHED_REASONS.has(reason)) return { state: "searched", reason: reason as SearchedReason }
  return { state: "unchecked" }
}

const isHeld = (verdict: ItemVerdict) => verdict.state === "confirmed" || verdict.state === "likely"

/** Rank for picking the better of two readings of one item. */
const RANK: Record<CoverageState, number> = {
  confirmed: 6,
  likely: 5,
  none: 4,
  none_stale: 3,
  searched: 2,
  unchecked: 1,
  withheld: 0,
  not_applicable: 0,
}

function better(a: ItemVerdict, b: ItemVerdict): ItemVerdict {
  return RANK[b.state] > RANK[a.state] ? b : a
}

/** What the derivation needs from one organisation. The server fills the two
 * computed flags (`hasPublishedAddress`, a non-personal address; the social
 * platforms present). */
export type CoverageInput = {
  meta: Record<string, MetaLike>
  socialPlatforms: readonly string[]
  hasPublishedAddress: boolean
  hasWebsite: boolean
  /** Registry fields that do not apply to this organisation (their spec's
   * `applies` is false), so they are `not_applicable` unless they hold a
   * value — also when an old negative reading says `missing`. */
  notApplicable: ReadonlySet<string>
  /** Regular sessions stored for it (`sessions`). */
  sessionCount: number
  /** Upcoming events it hosts or co-hosts (`eventOrganisers`). */
  upcomingEvents: number
  /** Events it hosts or co-hosts in the current or next term
   * (`calendarWindow`) read from a public calendar feed it publishes
   * (`CALENDAR_SOURCES`, and one of its own captured feeds, `fromOwnFeed`):
   * its schedule is published and read, so the term
   * card item is covered without a `termcardUrl`. The server reads only up
   * to the first such event. */
  calendarEvents: number
}

/** Event sources that are a society's own public calendar feed (source-research
 * §11: Google Calendar, ICS and Luma feeds found on its website, Linktree or
 * SU profile). */
export const CALENDAR_SOURCES: ReadonlySet<string> = new Set(["google_calendar", "ics", "luma"])

/** The calendar feeds captured as an organisation's own (`orgInternal`). */
export type OwnFeeds = {
  icsUrls: readonly string[]
  lumaCalendarIds: readonly string[]
  googleCalendarIds: readonly string[]
}

const decoded = (value: string): string => {
  let text = value.trim().toLowerCase()
  try {
    text = decodeURIComponent(text)
  } catch {
    // Keep a malformed escape as written.
  }
  return text.replace(/^webcal:\/\//, "https://")
}

/**
 * Whether an event's `sourceUrl` (the feed URL the pipeline read, as
 * `calendar_feeds.feed_url` builds it) is one of the organisation's own
 * captured feeds: its ICS URL, its Luma calendar id or its Google Calendar
 * id. A society named as organiser on a JCR's, college's or partner's
 * calendar does not publish that calendar.
 */
export function fromOwnFeed(sourceUrl: string, feeds: OwnFeeds): boolean {
  const url = decoded(sourceUrl)
  if (feeds.icsUrls.some((ics) => decoded(ics) === url)) return true
  const luma = (id: string) => `id=${decoded(id)}`
  if (feeds.lumaCalendarIds.some((id) => url.endsWith(luma(id)) || url.includes(`${luma(id)}&`))) {
    return true
  }
  return feeds.googleCalendarIds.some((id) =>
    googleIdForms(id).some((form) => url.includes(`/calendar/ical/${decoded(form)}/`)),
  )
}

/**
 * A Google Calendar id as stored, and decoded when it was stored as a
 * subscribe link's base64 `cid=` ("Y2x1YkBn…" for `club@group.calendar.google.com`).
 */
export function googleIdForms(id: string): string[] {
  const value = id.trim()
  if (value.includes("@") || !/^[A-Za-z0-9+/_-]{16,}={0,2}$/.test(value)) return [value]
  try {
    const base = value.replace(/-/g, "+").replace(/_/g, "/").replace(/=+$/, "")
    const plain = atob(base + "=".repeat((4 - (base.length % 4)) % 4))
    return /^[\w.+-]+@[\w-]+(\.[\w-]+)+$/.test(plain) ? [value, plain] : [value]
  } catch {
    return [value]
  }
}

const DAY_MS = 86_400_000

/**
 * The current term and the next, as UTC milliseconds, by month as the
 * pipeline's `term_listing.term_window` reads them: from 1 September to the
 * end of March in Michaelmas, from 1 January to the end of June in Lent,
 * from 1 April to the end of December in Easter and the summer.
 */
export function calendarWindow(now: number): [number, number] {
  const day = new Date(now)
  const year = day.getUTCFullYear()
  const month = day.getUTCMonth() + 1
  const span = (from: [number, number, number], to: [number, number, number]): [number, number] => [
    Date.UTC(from[0], from[1] - 1, from[2]),
    Date.UTC(to[0], to[1] - 1, to[2]) + DAY_MS - 1,
  ]
  if (month >= 9) return span([year, 9, 1], [year + 1, 3, 31])
  if (month <= 3) return span([year, 1, 1], [year, 6, 30])
  return span([year, 4, 1], [year, 12, 31])
}

/** A recorded absence (`coverageConfirmations`), as the derivation reads it. */
export type ConfirmationLike = { item: string; reviewAfter: string }

/** A value held for a social platform, or why not. */
function socialVerdict(input: CoverageInput, platforms: readonly string[]): ItemVerdict {
  const socials = stateFromMeta(input.meta.socials)
  if (input.socialPlatforms.some((platform) => platforms.includes(platform))) {
    return isHeld(socials) ? socials : { state: "confirmed" }
  }
  if (isHeld(socials)) return { state: "searched", reason: "not_listed" }
  return socials
}

/** One item's state before confirmations. */
export function baseVerdict(input: CoverageInput, id: CoverageItemId): ItemVerdict {
  const meta = input.meta
  switch (id) {
    case "email": {
      const email = stateFromMeta(meta.email)
      const roles = stateFromMeta(meta.roleEmails)
      if (input.hasPublishedAddress) {
        const held = better(email, roles)
        return isHeld(held) ? held : { state: "confirmed" }
      }
      if (isHeld(email) || isHeld(roles)) return { state: "searched", reason: "personal_only" }
      return better(email, roles)
    }
    case "website": {
      const website = stateFromMeta(meta.website)
      if (input.hasWebsite) return isHeld(website) ? website : { state: "confirmed" }
      return isHeld(website) ? { state: "searched", reason: "not_found" } : website
    }
    case "instagram":
      return socialVerdict(input, ["instagram"])
    case "facebook":
      return socialVerdict(input, ["facebook_page", "facebook_group"])
    case "description":
      return better(stateFromMeta(meta.description), stateFromMeta(meta.shortDescription))
    case "sessions":
      return input.sessionCount > 0 ? { state: "confirmed" } : { state: "unchecked" }
    case "upcomingEvents":
      return input.upcomingEvents > 0
        ? { state: "confirmed" }
        : { state: "searched", reason: "none_upcoming" }
    case "termcardUrl": {
      // A public calendar it publishes, with this or next term's events read
      // from it, is its published schedule: a term card in all but name.
      const card = stateFromMeta(meta.termcardUrl)
      if (isHeld(card)) return card
      if (input.calendarEvents > 0) return { state: "confirmed" }
      return input.notApplicable.has(id) ? { state: "not_applicable" } : card
    }
    default: {
      const verdict = stateFromMeta(meta[id])
      if (!isHeld(verdict) && input.notApplicable.has(id)) {
        return { state: "not_applicable" }
      }
      return verdict
    }
  }
}

export type CoverageItems = Partial<Record<CoverageItemId, CoverageState>>

export type CoverageVerdicts = {
  items: CoverageItems
  /** Only for `searched` items. */
  reasons: Partial<Record<CoverageItemId, SearchedReason>>
  /** Items with a recorded absence that now hold a value. */
  contradicted: CoverageItemId[]
}

/**
 * Every item's state for one organisation. `today` is an ISO date
 * (Europe/London): a confirmation whose `reviewAfter` is before it is stale.
 */
export function coverageVerdicts(
  input: CoverageInput,
  confirmations: readonly ConfirmationLike[],
  today: string,
): CoverageVerdicts {
  const byItem = new Map(confirmations.map((c) => [c.item, c]))
  const out: CoverageVerdicts = { items: {}, reasons: {}, contradicted: [] }
  for (const id of COVERAGE_ITEM_IDS) {
    const verdict = baseVerdict(input, id)
    const confirmation = byItem.get(id)
    let state = verdict.state
    if (confirmation && state !== "not_applicable" && state !== "withheld") {
      if (isHeld(verdict)) out.contradicted.push(id)
      else state = confirmation.reviewAfter < today ? "none_stale" : "none"
    }
    out.items[id] = state
    if (state === "searched" && verdict.reason) out.reasons[id] = verdict.reason
  }
  return out
}

// --- folding rows into the page's tables ---------------------------------------

/** One organisation as the page reads it (`broker.coverage.page`). */
export type SocietyCoverageRow = {
  key: string
  slug: string
  name: string
  orgType?: string
  level?: string
  collegeKeys: readonly string[]
  status: string
  isCounterpart: boolean
  hidden: boolean
  /** Listed only on Camdram, with no current registration and no recent
   * activity (`isQuietCamdramOnly`): left out of the counts like archived ones. */
  quietCamdramOnly: boolean
  /** The field registry's `isSporty` / `isCollegeLevel` (convex/lib/fields.ts),
   * so scopes match where the sport and college fields apply. */
  sporty: boolean
  collegeLevel: boolean
  /** Keyed by item id (the server's validator types the keys as strings). */
  items: Partial<Record<string, CoverageState>>
  reasons: Partial<Record<string, SearchedReason>>
  contradicted: readonly string[]
}

export type StateCounts = Record<CoverageState, number>

export function emptyStateCounts(): StateCounts {
  return Object.fromEntries(COVERAGE_STATES.map((state) => [state, 0])) as StateCounts
}

/** Known and applicable items of one row. */
export function rowScore(row: Pick<SocietyCoverageRow, "items">): {
  known: number
  open: number
  applicable: number
  share: number
} {
  let known = 0
  let open = 0
  for (const state of Object.values(row.items)) {
    if (!state) continue
    if (KNOWN_STATES.has(state)) known++
    else if (OPEN_STATES.has(state)) open++
  }
  const applicable = known + open
  return { known, open, applicable, share: applicable ? known / applicable : 0 }
}

/**
 * Whether an organisation is a quiet Camdram-only group: Camdram is its only
 * listing (Camdram keeps every group that ever put on a show, ENG-36), it is on
 * no current-year register and has no activity within 180 days (`status`
 * `unknown` or `dormant`). Such a group has no page of its own to cite, so
 * the coverage page leaves it out (Joshua, 30 Nov 2026: 62 groups, 59 theatre
 * companies). A show makes it `active` and it counts again.
 */
export function isQuietCamdramOnly(org: {
  status: string
  registrations?: Partial<Record<string, { registered: boolean } | undefined>>
}): boolean {
  if (org.status !== "unknown" && org.status !== "dormant") return false
  const listed = Object.entries(org.registrations ?? {})
    .filter(([, registration]) => registration?.registered === true)
    .map(([body]) => body)
  return listed.length > 0 && listed.every((body) => body === "camdram")
}

/** Whether a row is left out of every count: archived (closed: nothing left
 * to find) or a quiet Camdram-only group. */
export function isLeftOut(row: Pick<SocietyCoverageRow, "status" | "quietCamdramOnly">): boolean {
  return row.status === "archived" || row.quietCamdramOnly
}

/** Listed societies: no counterparts, and none left out (`isLeftOut`) unless
 * asked for. Hidden ones stay (the broker still keeps them current). */
export function listedRows<
  T extends Pick<SocietyCoverageRow, "isCounterpart" | "status" | "quietCamdramOnly">,
>(rows: readonly T[], { leftOut = false }: { leftOut?: boolean } = {}): T[] {
  return rows.filter((row) => !row.isCounterpart && (leftOut || !isLeftOut(row)))
}

export type Census = {
  total: number
  hidden: number
  /** Archived societies, left out of every count but this one. */
  archived: number
  /** Quiet Camdram-only groups (not archived), left out likewise. */
  quietCamdram: number
  byLevel: Record<string, number>
  byStatus: Record<string, number>
  /** level → orgType → count. */
  byLevelType: Record<string, Record<string, number>>
}

const UNKNOWN = "unknown"

function bump(record: Record<string, number>, key: string): void {
  record[key] = (record[key] ?? 0) + 1
}

/** How many societies we list, by level, status and type. */
export function census(rows: readonly SocietyCoverageRow[]): Census {
  const out: Census = {
    total: 0,
    hidden: 0,
    archived: rows.filter((row) => !row.isCounterpart && row.status === "archived").length,
    quietCamdram: rows.filter(
      (row) => !row.isCounterpart && row.status !== "archived" && row.quietCamdramOnly,
    ).length,
    byLevel: {},
    byStatus: {},
    byLevelType: {},
  }
  for (const row of listedRows(rows)) {
    out.total++
    if (row.hidden) out.hidden++
    const level = row.level ?? UNKNOWN
    bump(out.byLevel, level)
    bump(out.byStatus, row.status)
    out.byLevelType[level] ??= {}
    bump(out.byLevelType[level], row.orgType ?? UNKNOWN)
  }
  return out
}

export type ItemSummary = {
  id: CoverageItemId
  counts: StateCounts
  applicable: number
  known: number
  open: number
  /** known / applicable, 0 when nothing applies. */
  share: number
}

/** Per item, how many rows are in each state. */
export function itemSummaries(rows: readonly SocietyCoverageRow[]): ItemSummary[] {
  return COVERAGE_ITEM_IDS.map((id) => {
    const counts = emptyStateCounts()
    for (const row of rows) counts[row.items[id] ?? "unchecked"]++
    let known = 0
    let open = 0
    for (const state of COVERAGE_STATES) {
      if (KNOWN_STATES.has(state)) known += counts[state]
      else if (OPEN_STATES.has(state)) open += counts[state]
    }
    const applicable = known + open
    return { id, counts, applicable, known, open, share: applicable ? known / applicable : 0 }
  })
}

/** All items over all rows. */
export function overallScore(rows: readonly SocietyCoverageRow[]): {
  known: number
  open: number
  applicable: number
  share: number
  counts: StateCounts
} {
  const counts = emptyStateCounts()
  for (const row of rows) {
    for (const id of COVERAGE_ITEM_IDS) counts[row.items[id] ?? "unchecked"]++
  }
  let known = 0
  let open = 0
  for (const state of COVERAGE_STATES) {
    if (KNOWN_STATES.has(state)) known += counts[state]
    else if (OPEN_STATES.has(state)) open += counts[state]
  }
  const applicable = known + open
  return { known, open, applicable, share: applicable ? known / applicable : 0, counts }
}

export type CollegeLine = {
  key: string
  name: string
  total: number
  jcr: number
  mcr: number
  boatClub: number
  theatre: number
  other: number
  /** known / applicable over the college's societies. */
  share: number
  open: number
}

/**
 * College-level societies per college. A society shared by two colleges
 * counts at both. `colleges` is the full list (lib/data/colleges.json), so a
 * college with none still has its line.
 */
export function collegeLines(
  rows: readonly SocietyCoverageRow[],
  colleges: readonly { key: string; name: string }[],
): CollegeLine[] {
  const lines = new Map<string, CollegeLine & { applicable: number; known: number }>()
  for (const college of colleges) {
    lines.set(college.key, {
      key: college.key,
      name: college.name,
      total: 0,
      jcr: 0,
      mcr: 0,
      boatClub: 0,
      theatre: 0,
      other: 0,
      share: 0,
      open: 0,
      applicable: 0,
      known: 0,
    })
  }
  for (const row of listedRows(rows)) {
    if (!row.collegeLevel) continue
    const score = rowScore(row)
    for (const key of new Set(row.collegeKeys)) {
      const line = lines.get(key)
      if (!line) continue
      line.total++
      if (row.orgType === "jcr") line.jcr++
      else if (row.orgType === "mcr") line.mcr++
      else if (row.orgType === "college_boat_club") line.boatClub++
      else if (row.orgType === "theatre_company") line.theatre++
      else line.other++
      line.known += score.known
      line.applicable += score.applicable
      line.open += score.open
    }
  }
  return [...lines.values()].map(({ applicable, known, ...line }) => ({
    ...line,
    share: applicable ? known / applicable : 0,
  }))
}

/** College-level societies whose college is not known (no `collegeKeys`, or
 * none on the list). */
export function collegeLevelWithoutCollege(
  rows: readonly SocietyCoverageRow[],
  collegeKeys: ReadonlySet<string>,
): number {
  return listedRows(rows).filter(
    (row) => row.collegeLevel && !row.collegeKeys.some((key) => collegeKeys.has(key)),
  ).length
}

export const COVERAGE_SCOPES = [
  "all",
  "university",
  "college",
  "sport",
  "other",
  "unclassified",
] as const
export type CoverageScope = (typeof COVERAGE_SCOPES)[number]

export const COVERAGE_SCOPE_LABELS: Record<CoverageScope, string> = {
  all: "All",
  university: "University",
  college: "College",
  sport: "Sport",
  other: "Other levels",
  unclassified: "No level",
}

const MAIN_LEVELS = new Set(["university", "college"])

/** Listed rows in a scope, optionally one college's; the left-out ones
 * (`isLeftOut`) only on request (the worklist's "Include left out"). */
export function rowsInScope<T extends SocietyCoverageRow>(
  rows: readonly T[],
  scope: CoverageScope,
  collegeKey?: string,
  options: { leftOut?: boolean } = {},
): T[] {
  const inScope: Record<CoverageScope, (row: SocietyCoverageRow) => boolean> = {
    all: () => true,
    university: (row) => row.level === "university",
    college: (row) => row.collegeLevel,
    sport: (row) => row.sporty,
    other: (row) => row.level !== undefined && !MAIN_LEVELS.has(row.level),
    unclassified: (row) => row.level === undefined,
  }
  return listedRows(rows, options).filter(
    (row) => (!collegeKey || row.collegeKeys.includes(collegeKey)) && inScope[scope](row),
  )
}

/** The open items of one row, in display order. */
export function openItems(row: Pick<SocietyCoverageRow, "items">): CoverageItemId[] {
  return COVERAGE_ITEM_IDS.filter((id) => {
    const state = row.items[id]
    return state !== undefined && OPEN_STATES.has(state)
  })
}
