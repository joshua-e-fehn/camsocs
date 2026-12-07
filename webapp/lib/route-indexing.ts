/**
 * How every public page route reaches search engines (indexing guard,
 * 2026-11-07): which sitemap lists it, or why none does, and for a single
 * page, which page links it. `lib/route-indexing.test.ts` reads the
 * `app/(site)` tree and fails when a `page.tsx` is missing here, so a new
 * page cannot ship without a decision about its indexing: on 7 Nov the new
 * /colleges and /guides pages and several older ones (/terms, /categories)
 * were still unknown to Google.
 *
 * Adding a page:
 *  - indexable, one URL: `{ sitemap: "pages.xml", linkedFrom }` and the
 *    path in `PAGE_PATHS` (lib/sitemap.ts; the test checks both ways), and
 *    a link to it from the footer (components/organisms/site-footer.tsx) or
 *    from the page named in `linkedFrom`;
 *  - indexable, one URL per row: the sitemap file whose route lists the rows
 *    (`societies.xml`, `events.xml`);
 *  - indexable, one URL per row of a fixed data file, built with the site
 *    (`generateStaticParams`, `dynamicParams = false`): `{ sitemap:
 *    "pages.xml", rows, linkedFrom }`; app/sitemaps/[file] adds the rows'
 *    paths to pages.xml (`/formals/[slug]`: the 31 colleges' formal pages,
 *    lib/formal-college-page.ts `formalCollegeSitemapEntries`), and the page
 *    named in `linkedFrom` links every row;
 *  - not for search: `{ excluded: "<why>" }` (and noindex on the page, or a
 *    robots.txt rule).
 *
 * Keys are route patterns as the `app/(site)` tree spells them, without
 * route groups: `/societies/[slug]`.
 */

type LinkedFrom = "footer" | `page:${string}` | "header"

export type RouteIndexing =
  | { sitemap: "pages.xml"; linkedFrom: LinkedFrom }
  | { sitemap: "pages.xml"; rows: "colleges"; linkedFrom: LinkedFrom }
  | { sitemap: "societies.xml" | "events.xml" }
  | { excluded: string }

export const ROUTE_INDEXING: Record<string, RouteIndexing> = {
  "/": { sitemap: "pages.xml", linkedFrom: "header" },
  "/about": { sitemap: "pages.xml", linkedFrom: "footer" },
  "/categories": { sitemap: "societies.xml" },
  "/categories/[category]": { sitemap: "societies.xml" },
  "/colleges": { sitemap: "pages.xml", linkedFrom: "footer" },
  "/colleges/wealth": { sitemap: "pages.xml", linkedFrom: "footer" },
  "/formals": { sitemap: "pages.xml", linkedFrom: "header" },
  "/formals/swaps": {
    excluded: "verified @cam.ac.uk guest-spot and swap board: noindex, member-only",
  },
  "/formals/tracker": { sitemap: "pages.xml", linkedFrom: "page:/formals" },
  "/formals/[slug]": { sitemap: "pages.xml", rows: "colleges", linkedFrom: "page:/formals" },
  "/finder": { sitemap: "pages.xml", linkedFrom: "footer" },
  "/finder/events": { sitemap: "pages.xml", linkedFrom: "page:/finder" },
  "/finder/calendar": { excluded: "a browser's own Finder calendar: noindex, nothing to find" },
  "/for/beginners": { sitemap: "pages.xml", linkedFrom: "page:/guides" },
  "/for/postgraduates": { sitemap: "pages.xml", linkedFrom: "page:/guides" },
  "/for/international-students": { sitemap: "pages.xml", linkedFrom: "page:/guides" },
  "/events": { sitemap: "pages.xml", linkedFrom: "header" },
  "/events/[key]": { sitemap: "events.xml" },
  "/events/series": { sitemap: "pages.xml", linkedFrom: "page:/events" },
  "/events/series/[slug]": { sitemap: "events.xml" },
  "/map": { sitemap: "pages.xml", linkedFrom: "header" },
  "/guides": { sitemap: "pages.xml", linkedFrom: "footer" },
  "/guides/join-a-society": { sitemap: "pages.xml", linkedFrom: "footer" },
  "/guides/start-a-society": { sitemap: "pages.xml", linkedFrom: "footer" },
  "/guides/formal-hall": { sitemap: "pages.xml", linkedFrom: "page:/guides" },
  "/guides/may-balls": { sitemap: "pages.xml", linkedFrom: "page:/guides" },
  "/guides/rowing": { sitemap: "pages.xml", linkedFrom: "page:/guides" },
  "/guides/varsity": { sitemap: "pages.xml", linkedFrom: "page:/guides" },
  "/guides/university-sport": { sitemap: "pages.xml", linkedFrom: "page:/guides" },
  "/guides/theatre": { sitemap: "pages.xml", linkedFrom: "page:/guides" },
  "/guides/postgraduates": { sitemap: "pages.xml", linkedFrom: "page:/guides" },
  "/guides/glossary": { sitemap: "pages.xml", linkedFrom: "page:/guides" },
  "/guides/freshers": { sitemap: "pages.xml", linkedFrom: "page:/guides" },
  "/privacy": { sitemap: "pages.xml", linkedFrom: "footer" },
  "/request": { sitemap: "pages.xml", linkedFrom: "footer" },
  "/societies": { sitemap: "pages.xml", linkedFrom: "header" },
  "/societies/[slug]": { sitemap: "societies.xml" },
  "/talks": { sitemap: "pages.xml", linkedFrom: "header" },
  "/talks/[key]": {
    excluded:
      "talks.cam content: classic search may find talk pages, but no sitemap lists them (G1)",
  },
  "/talks/departments": { sitemap: "pages.xml", linkedFrom: "footer" },
  "/talks/finder": {
    excluded: "inside the talks pillar: linked from /finder, but no sitemap lists talks pages (G1)",
  },
  "/talks/events/[key]": {
    excluded: "a talks.cam-derived event's page: never in a sitemap (G1)",
  },
  "/term-dates": { sitemap: "pages.xml", linkedFrom: "footer" },
  "/terms": { sitemap: "pages.xml", linkedFrom: "footer" },
}

/** A `page.tsx` file's route, from its path under `app/(site)`: route
 * groups `(…)` dropped, `/` for the root. */
export function routeOfPageFile(relative: string): string {
  const segments = relative
    .split("/")
    .slice(0, -1)
    .filter((segment) => !(segment.startsWith("(") && segment.endsWith(")")))
  return `/${segments.join("/")}`
}
