import { COLLEGE_INFO, type CollegeInfo, type CollegeRef } from "./colleges"

/**
 * Matching society-organised formal events to the college whose hall they
 * dine in (ENG-353): an indirect way into a college's formal hall when you
 * are not a member and have no host there. Pure, deterministic, no network.
 */

/** How far ahead society formals are surfaced on the formals pages (180 days,
 * roughly six months / two terms; inside `events.list`'s 186-day limit). */
export const SOCIETY_FORMALS_WINDOW_DAYS = 180

/** The slice of `EventListItem` a formal list row needs. */
export type FormalEventItem = {
  key: string
  title: string
  startsAt: number
  endsAt?: number
  allDay: boolean
  venueKey?: string
  venueText?: string
  bookingUrl?: string
  organisers: readonly { key: string; slug: string; name: string }[]
  cancelled: boolean
}

export type VenueCollegeRef = {
  key: string
  collegeKey?: string
}

export type MatchedCollegeRef = Pick<CollegeRef, "key" | "slug" | "name" | "shortName" | "crest">

export type FormalMatchSource = "venue" | "venue_text" | "title" | "organiser"

export type MatchedSocietyFormal = {
  event: FormalEventItem
  college: MatchedCollegeRef | null
  matchedBy: FormalMatchSource | null
}

/**
 * Street names, roads, museums and open spaces that share a word with a
 * college name so a venue like "King's Parade" or "Fitzwilliam Museum" is
 * never mistaken for that college's dining hall.
 */
const NON_COLLEGE_PLACE_RE =
  /\b(?:king'?s\s+parade|trinity\s+(?:street|lane)|sidney\s+street|jesus\s+(?:lane|green)|magdalene\s+street|pembroke\s+street|downing\s+(?:street|site|place)|queens?'?\s+road|st\.?\s+john'?s\s+street|christ'?s\s+(?:pieces|lane)|clare\s+road|emmanuel\s+(?:road|street)|fitzwilliam\s+(?:street|road|museum)|gonville\s+place|newnham\s+(?:road|walk|terrace)|selwyn\s+gardens|churchill\s+road|girton\s+road|homerton\s+street|peterhouse\s+terrace|corpus\s+christi\s+lane)\b/gi

/** Extra unambiguous aliases per college key, beyond `name` and `shortName`. */
const EXTRA_ALIASES: Readonly<Record<string, readonly string[]>> = {
  "org-christs-college": ["christs", "christs college"],
  "org-corpus-christi-college": ["corpus"],
  "org-emmanuel-college": ["emma"],
  "org-fitzwilliam-college": ["fitz"],
  "org-gonville-and-caius-college": ["caius", "gonville and caius", "gonville and caius college"],
  "org-kings-college": ["kings", "kings college"],
  "org-murray-edwards-college": ["medwards"],
  "org-queens-college": ["queens", "queens college"],
  "org-sidney-sussex-college": ["sidney", "sydney sussex", "sydney sussex college"],
  "org-st-catharines-college": [
    "st catharines",
    "st catharines college",
    "st. catharine's",
    "st. catharine's college",
    "catz",
  ],
  "org-st-edmunds-college": [
    "st edmunds",
    "st edmunds college",
    "st. edmund's",
    "st. edmund's college",
    "eddies",
  ],
  "org-st-johns-college": ["st johns", "st johns college", "st. john's", "st. john's college"],
  "org-trinity-hall": ["tit hall"],
}

function normaliseText(raw: string): string {
  return raw
    .replace(/[\u2018\u2019\u02BC]/g, "'")
    .replace(/\s+/g, " ")
    .trim()
}

function escapeRegex(value: string): string {
  return value.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")
}

type AliasMatcher = {
  college: MatchedCollegeRef
  length: number
  pattern: RegExp
}

function toMatchedRef(college: CollegeInfo): MatchedCollegeRef {
  return {
    key: college.key,
    slug: college.slug,
    name: college.name,
    shortName: college.shortName,
    crest: college.crest,
  }
}

const COLLEGE_BY_KEY: ReadonlyMap<string, MatchedCollegeRef> = new Map(
  COLLEGE_INFO.map((college) => [college.key, toMatchedRef(college)]),
)

/**
 * Longest-first alias matchers so "Trinity Hall" always beats "Trinity" and
 * "Clare Hall" always beats "Clare".
 */
const ALIAS_MATCHERS: readonly AliasMatcher[] = (() => {
  const entries: AliasMatcher[] = []
  for (const college of COLLEGE_INFO) {
    const ref = toMatchedRef(college)
    const rawAliases = new Set<string>([
      normaliseText(college.name).toLowerCase(),
      normaliseText(college.shortName).toLowerCase(),
      ...(EXTRA_ALIASES[college.key] ?? []).map((a) => normaliseText(a).toLowerCase()),
    ])
    for (const alias of rawAliases) {
      if (!alias) continue
      // Non-letter boundaries so apostrophes at the end (e.g. "queens'") match
      // cleanly and substrings inside other words never match.
      const pattern = new RegExp(`(?<![a-z0-9])${escapeRegex(alias)}(?![a-z0-9])`, "i")
      entries.push({ college: ref, length: alias.length, pattern })
    }
  }
  return entries.sort((a, b) => b.length - a.length)
})()

/** Explicit host preposition clauses (e.g. "at King's", "in Selwyn Hall", "@ Caius"). */
const HOST_CLAUSE_RE = /(?:(?:\bat|\bin)\s+|@\s*)([^,;()–—]+)/gi

/**
 * Find every distinct college mentioned in `text` without letting a shorter
 * alias re-match inside a longer one (e.g. "Trinity" inside "Trinity Hall").
 */
function findDistinctColleges(text: string): MatchedCollegeRef[] {
  let remaining = text
  const found = new Map<string, MatchedCollegeRef>()
  for (const matcher of ALIAS_MATCHERS) {
    const global = new RegExp(matcher.pattern.source, "gi")
    if (global.test(remaining)) {
      found.set(matcher.college.key, matcher.college)
      remaining = remaining.replace(global, (m) => " ".repeat(m.length))
    }
  }
  return [...found.values()]
}

/**
 * Match a single Cambridge college mentioned in venue or title text, or null
 * when none is unambiguously named. Street names and museums sharing a
 * college's name are stripped first. When multiple colleges appear (e.g.
 * "Trinity Hall Society formal at King's"), an explicit host clause ("at ...",
 * "in ...", "@ ...") wins; unresolved multi-college mentions return null
 * rather than guessing.
 */
export function matchCollegeInText(raw: string | undefined | null): MatchedCollegeRef | null {
  if (!raw) return null
  const cleaned = normaliseText(raw).replace(NON_COLLEGE_PLACE_RE, " ")

  const all = findDistinctColleges(cleaned)
  if (all.length === 0) return null
  if (all.length === 1) return all[0]

  // Multiple colleges named: only accept an unambiguous explicit host clause.
  const hostMatches = new Map<string, MatchedCollegeRef>()
  for (const match of cleaned.matchAll(HOST_CLAUSE_RE)) {
    for (const college of findDistinctColleges(match[1])) {
      hostMatches.set(college.key, college)
    }
  }
  if (hostMatches.size === 1) {
    return [...hostMatches.values()][0]
  }
  return null
}

/** Titles that indicate an away swap rather than a home-college hall dinner. */
const AWAY_SWAP_RE = /\bswaps?\b/i

/**
 * Resolve which college's hall a society formal is hosted at:
 * 1. Structured venue (`venueKey` → `venue.collegeKey`),
 * 2. Free-text venue (`venueText`),
 * 3. Event title (`title`),
 * 4. Organiser name (e.g. "Downing MCR" at "Tim Cadbury Room"), unless the
 *    title indicates a formal swap (which may be hosted at another college).
 */
export function matchFormalCollege(
  event: Pick<FormalEventItem, "venueKey" | "venueText" | "title" | "organisers">,
  venueCollegeByKey: ReadonlyMap<string, string>,
): { college: MatchedCollegeRef | null; matchedBy: FormalMatchSource | null } {
  if (event.venueKey) {
    const collegeKey = venueCollegeByKey.get(event.venueKey)
    if (collegeKey) {
      const college = COLLEGE_BY_KEY.get(collegeKey)
      if (college) return { college, matchedBy: "venue" }
    }
  }
  const fromVenueText = matchCollegeInText(event.venueText)
  if (fromVenueText) return { college: fromVenueText, matchedBy: "venue_text" }

  const fromTitle = matchCollegeInText(event.title)
  if (fromTitle) return { college: fromTitle, matchedBy: "title" }

  if (!AWAY_SWAP_RE.test(event.title)) {
    const organiserMatches = new Map<string, MatchedCollegeRef>()
    for (const org of event.organisers) {
      const college = matchCollegeInText(org.name)
      if (college) organiserMatches.set(college.key, college)
    }
    if (organiserMatches.size === 1) {
      return { college: [...organiserMatches.values()][0], matchedBy: "organiser" }
    }
  }

  return { college: null, matchedBy: null }
}

/** Build a `venueKey -> collegeKey` map from `venues.list`. */
export function venueCollegeMap(venues: readonly VenueCollegeRef[]): ReadonlyMap<string, string> {
  const map = new Map<string, string>()
  for (const venue of venues) {
    if (venue.collegeKey) map.set(venue.key, venue.collegeKey)
  }
  return map
}

/** Annotate non-cancelled society formal events with their matched host college. */
export function annotateSocietyFormals(
  events: readonly FormalEventItem[],
  venues: readonly VenueCollegeRef[],
): MatchedSocietyFormal[] {
  const byVenue = venueCollegeMap(venues)
  return events
    .filter((event) => !event.cancelled)
    .map((event) => {
      const { college, matchedBy } = matchFormalCollege(event, byVenue)
      return { event, college, matchedBy }
    })
}

/** Upcoming society formals matched to a specific college. */
export function societyFormalsForCollege(
  items: readonly MatchedSocietyFormal[],
  collegeKey: string,
): MatchedSocietyFormal[] {
  return items.filter((item) => item.college?.key === collegeKey)
}

/** Upcoming society formals at colleges the member has not ticked off yet. */
export function untickedSocietyFormals(
  items: readonly MatchedSocietyFormal[],
  tickedCollegeKeys: ReadonlySet<string>,
): MatchedSocietyFormal[] {
  return items.filter((item) => item.college !== null && !tickedCollegeKeys.has(item.college.key))
}

/** Colleges with at least one upcoming society formal, sorted A–Z with counts. */
export function collegesWithSocietyFormals(
  items: readonly MatchedSocietyFormal[],
): { college: MatchedCollegeRef; count: number }[] {
  const counts = new Map<string, { college: MatchedCollegeRef; count: number }>()
  for (const item of items) {
    if (!item.college) continue
    const existing = counts.get(item.college.key)
    if (existing) existing.count++
    else counts.set(item.college.key, { college: item.college, count: 1 })
  }
  return [...counts.values()].sort((a, b) =>
    a.college.shortName.localeCompare(b.college.shortName, "en-GB"),
  )
}
