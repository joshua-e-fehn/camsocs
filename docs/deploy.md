# Deploying CAMsocs (T14)

How the production site goes live: a **Convex production deployment** (separate from dev, `hushed-rhinoceros-215`, with its own data), the **Vercel project** that builds `webapp/` and deploys Convex as part of its build, and the **pipeline** pointed at production with its own env file. Production has run this way since 2026-10-10 (public at camsocs.uk since 2026-11-01); the steps below are kept for a rebuild and were checked against the installed CLIs on 2026-10-09 (Convex 1.46.0: `bunx convex deploy --help`, `deployment create --help`, `deployment token create --help`, `env --help`).

**Secrets.** Never paste a value into a chat, a commit or a log. Each one goes in exactly one place: Convex env, Vercel env or `pipeline/.env.prod`. `bunx convex env set NAME` without a value prompts for it, which keeps it out of the shell history.

**Never export `CONVEX_DEPLOY_KEY`** in a shell (AGENTS.md). It overrides `.env.local`, and has deployed one project's functions onto another project's production before. A key belongs in Vercel's production environment, or on the one command line that uses it.

```
browser ──► Vercel (camsocs.uk, root dir webapp/) ──► Convex prod  ◄── pipeline --env prod
                                                                                 (VPS timers, docs/ops-vps.md;
                                                                                  by hand from the laptop until then)
                 │ build: convex-deploy-if-key.sh → bunx convex deploy (prod functions + schema)
                 │        build-env-defaults.sh → next build
```

Vercel skips a build when nothing under `webapp/` changed since the last deployment (`ignoreCommand` in `webapp/vercel.json`, which overrides the project setting). Vercel's clone is shallow, so the last deployed commit can be missing from it once `main` has moved on; the command then builds rather than failing (a bare `git diff` against a missing commit exits 128, which Vercel reports as a build error: every production build failed that way from 4 to 7 December 2026 and Convex prod kept the functions of 1 December).

## 1. The Convex production deployment

Every command runs in `webapp/` after `unset CONVEX_DEPLOY_KEY`; `.env.local` names the dev deployment, and `--prod` / `convex deploy` then mean *this project's default production deployment*.

1. **Check whether it exists**: Convex dashboard → team `joshua-fehn` → project `camsocs`. A "Production" deployment is listed once one has been created.
2. **If it does not**, create it and make it the project's default production deployment:

   ```bash
   bunx convex deployment create production --type prod --default
   ```

   Do not pass `--select`: that would rewrite `.env.local` to point at production, and every later `bunx convex dev` would push to it.
3. **Set its environment** (section 3) *before* the first deploy, so Better Auth starts with its secret and site URL.
4. **A deploy key for Vercel**: dashboard → Production → Settings → Deploy keys → Generate, or

   ```bash
   bunx convex deployment token create vercel-production --prod
   ```

   (prints the key once; paste it straight into Vercel, section 2). The dashboard route never puts the key in a terminal.

### Deploying the functions

- **Vercel-side (normal path).** With `CONVEX_DEPLOY_KEY` in Vercel's *Production* environment, every production build first checks that both Convex URLs are set (`scripts/build-env-defaults.sh`; a deploying build without them stops here, before anything is pushed), then runs `scripts/convex-deploy-if-key.sh` → `bunx convex deploy` (typecheck, codegen, push of functions, indexes and schema), then `next build`. Preview builds have no key and deploy nothing.
- **Local, deliberately (first deploy, or Vercel not set up yet).** The build script refuses an exported key outside Vercel. Put the key on the one command line instead, so it never enters the shell's environment:

  ```bash
  cd webapp && unset CONVEX_DEPLOY_KEY
  NEXT_PUBLIC_CONVEX_URL=https://<prod>.convex.cloud \
  NEXT_PUBLIC_CONVEX_SITE_URL=https://<prod>.convex.site \
  CONVEX_DEPLOY_KEY='<production deploy key>' CAMSOCS_ALLOW_LOCAL_CONVEX_DEPLOY=1 bun run build
  ```

  The URL check runs first: without the production pair on the line (`.env.local` names the dev deployment and is read only by `next` later) the build stops before deploying anything. Then it deploys the functions to production and compiles the site against that pair (the local compile is a check, Vercel's build is what ships). In zsh, `setopt HIST_IGNORE_SPACE` and a leading space keep the line out of the history.
- `bunx convex deploy` alone (no key; `.env.local` names the dev deployment) also targets the project's default production deployment. It is the same push without the guard; prefer the two routes above.

## 2. The Vercel project

1. Import `joshua-e-fehn/camsocs` (J1). **Root Directory: `webapp`**. Framework preset: Next.js. `webapp/vercel.json` sets the rest: `bun install`, `bun run build`, output `.next`. Node.js 22.x.
2. Environment variables:

   | Variable | Production | Preview | Notes |
   |---|---|---|---|
   | `NEXT_PUBLIC_CONVEX_URL` | `https://<prod>.convex.cloud` | `https://hushed-rhinoceros-215.convex.cloud` | Required: a Vercel build without both Convex URLs fails on purpose (`scripts/build-env-defaults.sh`) |
   | `NEXT_PUBLIC_CONVEX_SITE_URL` | `https://<prod>.convex.site` | `https://hushed-rhinoceros-215.convex.site` | Same deployment as the line above (`lib/convex-url.ts` checks) |
   | `NEXT_PUBLIC_SITE_URL` | `https://camsocs.uk` | unset | Unset, `lib/site.ts` falls back to `https://camsocs.uk` (never localhost on Vercel) — previews keep canonical links on production |
   | `CONVEX_DEPLOY_KEY` | the production deploy key | **never** | Production only; a preview with it would deploy previews' code to production |
   | `NEXT_PUBLIC_POSTHOG_KEY` | the PostHog project token (`phc_…`) | unset | Public by design (it ships to the browser). Read by the browser analytics client (`webapp/lib/analytics-client.ts`), which never loads when it is unset, and at runtime by the server's error reports (`webapp/lib/posthog-server.ts`, ENG-6), which are a no-op when it is unset. Inlined into the browser build, so a change needs a redeploy. 1Password Mya vault, item `PostHog` |
   | `NEXT_PUBLIC_POSTHOG_HOST` | `https://eu.i.posthog.com` | unset | EU Cloud ingestion host for the server's error reports (`lib/posthog-server.ts`; unset means this same host). The browser does not read it: it sends to the site's own `/relay` path, which `app/relay/[...path]/route.ts` forwards to the EU hosts (fixed in `lib/relay.ts`) |
   | `NEXT_PUBLIC_POSTHOG_ENV` | `production` | unset | Tags each browser event's `environment`; unset means `development`, which the project's internal/test filter hides (configured) |
   | `NEXT_PUBLIC_GOOGLE_SITE_VERIFICATION` | optional | unset | Search Console's `google-site-verification` meta tag (`lib/page-metadata.ts` `siteVerification`). **Unset in Production since 2026-11-19**: Search Console is verified by DNS for joshua@camsocs.uk (the camsocs.uk Workspace record at IONOS), and the tag was admin@joshua-fehn.de's ownership token, removed so that account cannot re-verify. Unset renders nothing |
   | `NEXT_PUBLIC_BING_SITE_VERIFICATION` | optional | unset | Bing Webmaster Tools' `msvalidate.01` meta tag, likewise; Bing can also import the Search Console property |
   | `POSTHOG_PROJECT_ID` | the PostHog project id | unset | For the source map upload at build time (ENG-6, `next.config.ts`) |
   | `POSTHOG_PERSONAL_API_KEY` | the personal API key (`phx_…`), **sensitive** | **never** | For the source map upload only (ENG-6); scoped to the camsocs project, with error tracking write access (checked by a real upload on 2026-11-01). The upload runs only when both PostHog variables are set **and** `VERCEL_ENV` is `production`; otherwise the build skips it. A wrong or under-scoped key fails the production build (Turbopack), so rotate it with care. (The same key configures the VPS monitor in `pipeline/.env.prod`, §4, and the dashboards script reads it from the shell, "Dashboards" below; rotate all three together) |

   | `REQUEST_FORM_SECRET` | a random secret, **sensitive** (`openssl rand -hex 32`) | unset | Server-only (never `NEXT_PUBLIC_`). Sent by `/api/request` to `listingRequests.submit`; the same value on Convex production makes the mutation refuse every other caller (ENG-37, "Request form bot check" below). Read at run time, but Vercel applies a changed value only to new deployments: redeploy after setting it. 1Password Mya vault, item `CAMsocs request form secret` |
   | `REQUEST_BOT_CHECK` | unset | unset | `off` switches BotID's server check off for `/api/request` (an escape hatch, should it ever turn people away); unset = on, on Vercel only |

   Previews read the dev deployment through public queries only; sign-in does not work there (dev's `SITE_URL` is localhost), which is fine for reviewing pages.
3. Deploy: push to `main` (or `vercel --prod` from `webapp/`). The build log shows `▸ CONVEX_DEPLOY_KEY found — deploying Convex…`, then `▸ Convex URLs set — building against the configured deployment`.

What the site serves for crawlers and sharing, already in the code: `app/robots.ts` (allow everything public; disallow `/dashboard`, `/api/`, `/sign-in`; sitemap link), `/sitemap.xml` (an index of `/sitemaps/pages.xml`, `societies.xml` and `events.xml`, rendered per request from `orgs.sitemap` and `sitemap.events`, so it never needs a build against real data; `lib/sitemap.ts`), `metadataBase` = `SITE_URL` in `app/layout.tsx`, and `app/opengraph-image.tsx` (the camsocs wordmark and tagline as text, no University branding).

## 3. Convex production environment

`bunx convex env set --prod NAME` (prompts for the value), from `webapp/`:

| Variable | Needed for | Value |
|---|---|---|
| `BETTER_AUTH_SECRET` | any sign-in | `openssl rand -base64 32` — a new one, not dev's |
| `SITE_URL` | Better Auth's base URL and trusted origin | `https://camsocs.uk` |
| `EXTRA_TRUSTED_ORIGINS` | further trusted origins, comma-separated (the old host while it redirects) | `https://camsocs.vercel.app` |
| `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET` | admin sign-in (J2) | the OAuth client whose callbacks include `https://camsocs.uk/api/auth/callback/google` |
| `BROKER_EMAILS` | the private `/dashboard` | your Google address; unset = nobody |
| `PIPELINE_API_KEY` | `/api/pipeline/*` | `openssl rand -hex 32` — a new one; the same value goes into `pipeline/.env.prod` |
| `RESEND_API_KEY`, `RESEND_FROM` | the `@cam.ac.uk` sign-in code (J3, D12) | **set on production since 2026-11-08**: a sending-only key limited to `mail.camsocs.uk`, from `CAMsocs <sign-in@mail.camsocs.uk>`; both unset = the option shows as off |
| `INBOUND_EMAIL_SECRET`, `INBOUND_EMAIL_RECIPIENTS`, `INBOUND_TRUSTED_AUTHSERV_IDS` | forwarded list mail (J3, J4, D12) | **set on production since 2026-11-08**: the VPS relay posts list mail from the camsocs.uk Workspace with the Bearer secret; the recipient is the list alias; trusted `mx.microsoft.com,mx.google.com`. `RESEND_WEBHOOK_SECRET` and `RESEND_INBOUND_API_KEY` (Resend receiving) stay unset: D12 receives on Gmail. See `docs/setup/inbox-instagram.md` |
| `REQUEST_FORM_SECRET` | the request form's route as the only way in (ENG-37) | the **same** value as Vercel's `REQUEST_FORM_SECRET`; set it **last**, after a production deploy that sends it ("Request form bot check" below). Unset = the mutation accepts any caller, as before. Never on dev |
| `REQUEST_NOTIFY_EMAIL` | new-request emails to the broker (ENG-104) | **leave unset** (D12: Slack and WhatsApp through the VPS relay cover it). Would send through Resend with `RESEND_API_KEY` + `RESEND_FROM`; the production key may send only from `mail.camsocs.uk`. Never on dev |
| `POSTHOG_KEY`, `POSTHOG_HOST` | server-side PostHog counts from Convex (`listing_request_received`, ENG-7, `convex/analytics.ts`) | the project token (`phc_…`) and `https://eu.i.posthog.com`; set on **production only**, so dev never sends events. Either unset = nothing is sent. Their events carry `environment: production`; `POSTHOG_ENV=development` (optional, never on production) tags a test deployment's events so the project's filter hides them |
| `POSTHOG_PERSONAL_API_KEY`, `POSTHOG_PROJECT_ID` (`POSTHOG_APP_HOST` optional, default `https://eu.posthog.com`) | the broker overview's website traffic, read from PostHog (`convex/traffic.ts`, "Website traffic" below) | the camsocs project's personal API key from the 1Password Mya item `PostHog` (field `personal API key`, the same key as the dashboards and the VPS monitor; it needs `query:read`) and `330133`. Production only; unset = the card says PostHog is not set up |
| `GSC_CLIENT_ID`, `GSC_CLIENT_SECRET`, `GSC_REFRESH_TOKEN` (`GSC_SITE_URL` optional, default `SITE_URL` + `/`) | the broker overview's Google Search numbers, read from Search Console | the Desktop OAuth client `camsocs search console reader` of GCP project `camsocs-515220` (camsocs.uk organisation, since 2026-11-19) and its refresh token for `webmasters` (read and write, for the sitemap resubmission) granted by joshua@camsocs.uk; all three in the Mya item `CAMsocs Search Console OAuth (camsocs.uk)` ("Website traffic" below). Production only; unset = the card says Search Console is not set up and the daily sitemap resubmission does nothing |

| `GOOGLE_PLACES_API_KEY` | Google Places Text Search, place ids only (docs/locations-and-map.md §0.3) | the key of GCP project `camsocs-515220`, restricted to `places.googleapis.com` (£20 budget alert); 1Password Mya vault, item "CAMsocs Google Places API key (camsocs-515220)". **Set on dev and production since 2026-11-24.** No Convex function reads it today: the pipeline's `locate` stage makes the Places requests with its own copy (§4); it is kept here for a server-side lookup. Rotation: docs/key-rotation.md |

`bunx convex env list --prod` prints values; use `bunx convex env list --prod --names-only` to check what is set.

### PostHog (monitoring)

The variables above are provisioned (2026-11-01). One PostHog project, `camsocs`, on **EU Cloud** (the free plan allows one project). Production and local development share it: browser events carry `environment` (`production` or `development`, from `NEXT_PUBLIC_POSTHOG_ENV`), and the project's "Filter out internal and test users" setting already excludes `environment = development`. Server-side senders (Convex, the VPS harvester) tag their own events and run with a key on production only. Unit tests (`bun test`) never send anything (posthog-js is mocked). e2e starts `next dev`, which reads `.env.local`: keep the PostHog key out of `.env.local` while running it (the client also refuses to load under `navigator.webdriver`, so Playwright never sends, but do not rely on that alone), and never point the e2e suite at `https://camsocs.uk` with analytics on. Project settings: client IP data discarded, session replay off, timezone Europe/London; PostHog AI (the assistant and other AI features PostHog runs over project data) must stay off at organisation level (talks.cam content must never reach a model, so talk events carry IDs only); this is separate from LLM analytics, which only ingests the harvester's `$ai_generation` events (§4) and runs no model. The project token, project id and the personal API key live in the 1Password Mya vault, item `PostHog`. The VPS harvester reads its PostHog values from `pipeline/.env.prod` (§4, ENG-8).

**The browser client (ENG-4).** `webapp/instrumentation-client.ts` starts `lib/analytics-client.ts` on every page. It reads the consent store (`lib/consent.ts`, ENG-2) and does nothing of PostHog's until the visitor clicks "Accept analytics": only then is posthog-js (pinned `1.444.0`) fetched as a lazy chunk and initialised, and only with `NEXT_PUBLIC_POSTHOG_KEY` set and outside automated browsers (`navigator.webdriver`). What it does once running:

- Sends to **`/relay`** on our own origin (`api_host: '/relay'`, `ui_host: 'https://eu.posthog.com'`). The route handler `app/relay/[...path]/route.ts` (`lib/relay.ts`) forwards `/relay/static/*` and `/relay/array/*` to `https://eu-assets.i.posthog.com` and every other `/relay/*` to `https://eu.i.posthog.com`, with the method, path, query string and body, and **only** the `content-type`, `content-encoding` and `accept` headers: no cookie (Better Auth's session token and `convex_jwt`, which carries the user's name and email, and PostHog's own `ph_*` cookie), no authorization, no user agent and no `x-forwarded-for`, so PostHog sees our server's address, never the visitor's (IP data is also discarded by the project setting). Only `content-type` and `cache-control` come back; PostHog sets no cookie on our origin. It is not PostHog's `next.config` rewrite recipe because a rewrite forwards every header and cannot filter them. The cost is a function invocation per analytics request, made only by consented visitors' browsers. `skipTrailingSlashRedirect: true` lets PostHog's slash-ended endpoints (`/e/`) through without a 308; a `redirects()` rule restores Next's own trailing-slash redirect for every other path, so `/about/` still 308s to `/about`. `robots.txt` disallows `/relay`.
- Captures `$pageview` (initial and on every client-side path change, `capture_pageview: 'history_change'`; not on a fragment change, `disable_capture_url_hashes`), `$pageleave` and browser errors (`$exception`, ENG-6, below), nothing else: autocapture, session replay, heatmaps, dead clicks, rageclicks, surveys, product tours, web vitals, feature flags and remote config (`advanced_disable_flags`) are off, external scripts are never loaded, `person_profiles: 'identified_only'` with no `identify()` call anywhere. Persistence is `localStorage+cookie` (`ph_<token>_posthog`, 180 days), first party. `save_referrer: false` and `save_campaign_params: false` keep the landing URL and referrer out of that cookie (the SDK would write them as `$initial_person_info` before `before_send` runs); the page a visitor came from still travels as `$session_entry_referrer`, cleaned. Scroll depth is off (`disable_scroll_properties`).
- `before_send` (`sanitizeEvent`) is the last check before anything leaves: it drops every event unless consent is granted at that moment, events on `/dashboard*` and `/sign-in*`, SDK events other than `$pageview` / `$pageleave` / `$exception`, and custom events without an allow-list entry (ENG-5); it scrubs `$exception` (below); it strips the query string and fragment from every URL and path property, removes `title`, `$title`, `$el_text`, `$elements`, `$elements_chain`, `$raw_user_agent` (and `$useragent` / `$user_agent`), the search-engine keyword and campaign parameters (`utm_*`, `gclid`, …), and SDK defaults the privacy notice does not list (`$viewport_width` / `$viewport_height`, `$device`, `$prev_pageview_duration`; `$device_type` and `$screen_*` are listed and stay), each also as its `$initial_…` / `$session_entry_…` copy (`$session_entry_ph_keyword`), cuts a previous page or referrer inside an untracked route, and sets `environment`, `campus` (the campus this build serves, `NEXT_PUBLIC_CAMPUS`, unset: `cam`) and `$geoip_disable: true` (also registered as super properties) so no location is derived.
- Withdrawal ("Reject" later, a lapsed or cleared choice, or either in another tab) calls `reset()`, turns persistence off, `opt_out_capturing()`, and deletes every `ph_*` / `__ph_*` cookie and storage key; a page load without a grant deletes them too.

**Error tracking (ENG-6).** Two senders, one rule: an error report carries the error's type, message and stack and where it happened, never anything a visitor sent. `webapp/lib/error-scrub.ts` cuts every query string and fragment off in messages, types and stack frames, from the `?` or `#` to the next whitespace, so it fails closed on quotes and brackets a browser leaves unencoded and on relative paths (a `#` that starts a word or follows a `.`, such as `Foo.#bar`, stays); replaces every email address, `@` or `%40`, with `[email]`; keeps only the file path of each frame, drops source lines and local variables, and caps text at 2000 characters, scanning only the first 2000 plus a 256-character margin so a long path or message costs linear time.

- **Server** (`webapp/instrumentation.ts` `onRequestError` → `lib/posthog-server.ts`, posthog-node pinned `5.61.1`): every request error Next reports (page renders, route handlers, server actions), Node.js runtime only. No consent is involved because nothing touches the visitor's device (legitimate interests; record of processing P12). The event is `$exception` with the fixed distinct id `camsocs-server`, `$process_person_profile: false`, `$geoip_disable: true` and only `$pathname` (the request path without query string), `$http_method`, `nextjs_router_kind`, `nextjs_route_path` (the route pattern, `/talks/[key]`), `nextjs_route_type`, `nextjs_render_source`, `environment` (`production` only when `VERCEL_ENV` is `production`, else `development`), `campus` (the campus this build serves) and the exception itself (`$exception_list`, `$exception_level`, `$release_id`), plus the SDK's `$lib`, `$lib_version` and `$is_server`; the client's `before_send` drops every other property. Request headers are never read, so no cookie, user agent, referrer or client address can reach PostHog. `/dashboard*` and `/sign-in*` report nothing, checked on both the request path and the matched route pattern (hard rule 3; a broker-area message can name a person). Each function instance sends at most 10 reports of one error (Next's `digest`, else the error type) on one route pattern, then one per 10 s (posthog-js's browser defaults; posthog-node's own limiter does not cover `captureExceptionImmediate`), so an outage that fails every render costs a handful of reports, not one per failing request. The client is created once per function instance (`flushAt: 1`, `flushInterval: 0`, one 3 s attempt, no retries) and sends each report at once with `captureExceptionImmediate`; `onRequestError` returns straight away and hands the send to `waitUntil` (`@vercel/functions`), so the error response never waits for PostHog and Fluid compute keeps the instance alive until it is sent. A failed send is swallowed. Without `NEXT_PUBLIC_POSTHOG_KEY` (previews, local, CI) nothing is created or sent. `captureServerEvent` in the same module is the allow-listed sender for ENG-7's counts (`SERVER_EVENTS`, below).
- **Browser** (consented visitors only, since the client exists only after "Accept analytics"): `capture_exceptions: true` reports uncaught errors and unhandled promise rejections (not `console.error`); `app/(site)/error.tsx` and `app/global-error.tsx` report what the error boundaries catch through `captureBrowserException`, a no-op unless the client runs, except errors with a `digest`: those came from the server, which already reported the real error, and the browser only holds React's placeholder. PostHog's exception-autocapture extension is bundled into the same lazy chunk as posthog-js rather than fetched as a script, so `disable_external_dependency_loading` stays on. `sanitizeEvent` lets `$exception` through scrubbed as above, removes `$exception_steps`, and still drops it without a grant in force or on an untracked route.
- **Source maps** (`next.config.ts`, `@posthog/nextjs-config` pinned `1.12.0`): only when `POSTHOG_PERSONAL_API_KEY` and `POSTHOG_PROJECT_ID` are set and `VERCEL_ENV` is `production` (Vercel Production) is the config wrapped; everywhere else it is the same object, untouched. The wrapper turns on Turbopack's native debug IDs and browser source maps, resolves a release (`camsocs`, version `VERCEL_GIT_COMMIT_SHA`), uploads every map under `.next` to `https://eu.posthog.com` after compilation and then deletes all `.map` files (`deleteAfterUpload`), so the public site serves none (the chunks keep a dangling `sourceMappingURL` comment and a `debugId`). `POSTHOG_RELEASE_ID` is inlined so both SDKs tag exceptions with the release. The CLI binary (`@posthog/cli`) is downloaded from PostHog's release host on first use, because Bun skips its postinstall; the build needs network access to it. Under Turbopack a failed release lookup or upload fails the build. Checked on 2026-11-01 with a local production build and the real key: the release was created and 241 symbol sets uploaded, no `.map` file was left in `.next`.

**Server counts (ENG-7).** Three aggregate events, sent without consent because nothing is read from or stored on a visitor's device (legitimate interests; record of processing P12, `/privacy`). Both use the fixed distinct id `camsocs-server`, `$process_person_profile: false`, `$geoip_disable: true`, `environment` and `campus` (the build's `NEXT_PUBLIC_CAMPUS` for `ics_feed_fetched`, the deployment's `CAMSOCS_CAMPUS` for `listing_request_received`; unset: `cam`), and carry IDs and enums only: no IP address, user agent, referrer, other header, cookie, form field or hash of any of them.

| Event | Properties | Sent by | When |
|---|---|---|---|
| `ics_feed_fetched` | `feed`: `talks`, `events`, `event` or `talk`; `key`: the event or talk key (only for `event` / `talk`, only a valid key; never a feed's filters, whose `q` is free text) | `app/talks.ics/route.ts`, `app/events.ics/route.ts`, `app/events/[key]/ics/route.ts` and `app/talks/events/[key]/ics/route.ts` (`lib/event-ics-response.ts`), `app/talks/[key]/ics/route.ts` → `countIcsFetch` (`webapp/lib/ics-telemetry.ts`) → `captureServerEvent` (allow-list `SERVER_EVENTS` in `lib/posthog-server.ts`) | Each `.ics` response served with status 200, never for a 400, 404 or 503. Sent inside Next's `after()`, so the response, its status and its `Cache-Control` are exactly as before and it adds no latency; a failure (or no `NEXT_PUBLIC_POSTHOG_KEY`) is silent |
| `listing_request_received` | `kind`: `claim`, `correct`, `remove`, `object` or `add` | `convex/listingRequests.ts` `submit` → `ctx.scheduler.runAfter(0, internal.analytics.captureListingRequest, { kind })` → `POST ${POSTHOG_HOST}/i/v0/e/` (`convex/lib/posthog.ts`) | Each request accepted and stored, after all validation and rate limits (a refusal is never counted; the scheduled action runs only if the insert commits). One 3 s attempt; a refusal or network error is logged by HTTP status or error type and swallowed, so the submission never fails or retries because of PostHog. Nothing without `POSTHOG_KEY` and `POSTHOG_HOST` (production only) |
| `page_visit` | `page`: a kind of page (`VISIT_PAGES`: `home`, `society`, `event`, `term_dates` …); `source`: a kind of referring site (`VISIT_SOURCES`: `google`, `bing`, `other_search`, `ai_assistant`, `social`, `cambridge`, `internal`, `direct`, `other_site`) | `webapp/proxy.ts` `countVisit` (`webapp/lib/visit-count.ts` `visitFacts`) → `captureServerEvent` in `event.waitUntil` | A browser's top-level page load (`Sec-Fetch-Mode: navigate`, `Sec-Fetch-Dest: document`, no prefetch, no self-declared bot) of a public page the proxy lets through (never a 404 or redirect, never `/dashboard` or `/sign-in`). The proxy runs before Vercel's cache, so edge-cached pages are counted too. Client-side navigations inside the site are not page loads, so read it as entries plus full reloads, not pageviews |

⚠ `ics_feed_fetched` counts are **lower bounds**: `/talks.ics`, `/events.ics`, a talk's file and a public event's file are cached at Vercel's edge for an hour per URL (`s-maxage=3600`, then `stale-while-revalidate`), and a cache hit never reaches the function. A calendar app polling a subscribed feed is counted at most once an hour per distinct feed URL across all subscribers. Read them as trends and as "at least", never as subscribers or downloads. (A Cambridge-only event's file is `private, no-store`, so each of its downloads is counted.)

The relay is not blocked or cached by the CPU protection below: no firewall rule names `/relay` (its rate limit and the training-crawler rule leave it out; only T4 scrapers and probe paths are denied site-wide, and robots.txt disallows it for every crawler), the anonymous Data Cache covers only public pages' Convex reads (the relay's upstream `fetch` is `cache: "no-store"`), and nothing puts `/relay` responses in a shared cache except what PostHog's own `Cache-Control` allows for its static assets (which the client never loads: `disable_external_dependency_loading`). A consented visitor's `ph_*` cookie does not cost a Convex auth round trip (`lib/auth-server.ts` ignores analytics-only cookies).

**Dashboards (ENG-10).** Five dashboards — `camsocs: Traffic`, `camsocs: Content`, `camsocs: Search`, `camsocs: Reliability`, `camsocs: Scraper health` — are defined in code, `ops/posthog/dashboards.py` (standard library; insight queries in PostHog's query format, every one excluding internal and test traffic). Edit them there, not in PostHog: `--apply` overwrites an insight's name, description and query by name, and creates what is missing; it deletes nothing (an insight the code dropped is reported for removal by hand). Run it on the laptop with a personal API key that has `insight:write`, `dashboard:write` and `query:read` on the camsocs project — the one in the 1Password item (the VPS monitor uses the same key) — read into the environment without echoing it:

```bash
pixi run posthog-dashboards -- --dry-run          # the JSON it would send; no key needed
export POSTHOG_PERSONAL_API_KEY="$(mya-op read 'op://Mya/PostHog/personal API key')"
export POSTHOG_PROJECT_ID="$(mya-op read 'op://Mya/PostHog/project id')"
pixi run posthog-dashboards -- --validate         # runs every insight's query once, read-only
pixi run posthog-dashboards -- --apply            # create or update the five dashboards
unset POSTHOG_PERSONAL_API_KEY
```

The dashboards as applied on 2026-11-01 (EU Cloud, project 330133; PostHog login required):

- [camsocs: Traffic](https://eu.posthog.com/project/330133/dashboard/1075489)
- [camsocs: Content](https://eu.posthog.com/project/330133/dashboard/1075490)
- [camsocs: Search](https://eu.posthog.com/project/330133/dashboard/1075491)
- [camsocs: Reliability](https://eu.posthog.com/project/330133/dashboard/1075492)

`POSTHOG_APP_HOST` defaults to `https://eu.posthog.com`. The browser numbers count only visitors who accepted analytics; content insights break down by `orgKey`, `eventKey` and `talkKey` (names are resolved in camsocs, never sent). The hourly production checks that alert on Slack are the VPS monitor (`camsocs monitor`, `docs/ops-vps.md` §6 "Monitor"), not PostHog alerts: the project's keys have no alert scopes.

### Website traffic (broker overview)

The overview at `/dashboard` has a "Website traffic" section: consented visitors, pageviews and sessions (30 days, and the last 7), visitors per day, sessions by referring domain and the top pages, from PostHog; Google clicks, impressions, CTR and average position (28 days to yesterday), clicks per day, and the search terms and landing pages, from Search Console. `convex/traffic.ts` reads both hourly (cron `traffic-hourly`, :20 UTC) and on "Refresh traffic", and replaces one `trafficSnapshots` row; a source that fails keeps its last numbers and the card names the failure (an HTTP status or OAuth code, never a body). Only aggregates are stored: paths, referring domains, Google's own aggregated search terms (it omits rare ones), no visitor-level rows. Each source stays off until its variables are set (§3).

**PostHog.** Convex uses the project's existing personal API key, the one in the Mya vault item `PostHog` (Joshua's decision, 2026-11-07: no separate query-only key). From `webapp/`:

```bash
bunx convex env set --prod POSTHOG_PERSONAL_API_KEY "$(mya-op read 'op://Mya/PostHog/personal API key')"
bunx convex env set --prod POSTHOG_PROJECT_ID "$(mya-op read 'op://Mya/PostHog/project id')"
```

The queries (`convex/lib/traffic.ts` `POSTHOG_QUERIES`) are HogQL over `$pageview` with the project's internal/test filter (`filterTestAccounts`) and the deployment's campus (`ifNull(properties.campus,'cam')`), so they match the `camsocs: Traffic` dashboard. PostHog's query API allows a few hundred queries an hour; a refresh costs four.

**Search Console.** Moved to the camsocs.uk Google Workspace on 2026-11-19 (first set up on 2026-11-07 under admin@joshua-fehn.de). `joshua@camsocs.uk` is a verified owner of both the Domain property `sc-domain:camsocs.uk` and the URL-prefix property `https://camsocs.uk/` (both auto-verified through the Workspace's DNS record at IONOS); the cards and crons read `https://camsocs.uk/` (`GSC_SITE_URL` unset).

1. GCP project `camsocs-515220` (named `camsocs`, organisation camsocs.uk) has the **Google Search Console API** enabled.
2. Its Desktop-app OAuth client `camsocs search console reader`; the consent screen ("CAMsocs Search Console reader") is **Internal**, so the refresh token does not lapse after 7 days. Don't use a client from an External project in Testing mode, such as MyMya: Google ends its tokens after 7 days.
3. `https://www.googleapis.com/auth/webmasters` (read and write, so the sitemaps can be resubmitted) was granted by joshua@camsocs.uk through a loopback consent (the installed-app flow to `http://127.0.0.1:<port>/`, with `access_type=offline&prompt=consent`). Client id, client secret and refresh token are in the Mya vault item `CAMsocs Search Console OAuth (camsocs.uk)` (fields `client id`, `client secret`, `refresh token`), and the three `GSC_*` variables are set on Convex prod. To issue a new token, repeat the consent and update both places.

The old joshua-fehn.de client (GCP project `camsocs` under joshua-fehn.de, Mya items `CAMsocs Search Console client` and `camsocs Search Console OAuth`) is no longer used by Convex.

**Sitemap resubmission.** The cron `sitemaps-resubmit-daily` (06:10 UTC, after the events harvest has loaded) runs `convex/searchConsole.ts` `resubmit`: for `/sitemap.xml` and `/events.atom` it reads the last submission date from Search Console and submits the file again (`sitemaps.submit`) when it was never submitted, when an event was stored since, or when the last submission is a week old. Google's ping endpoint is gone (2023), and the API is one of the supported ways left; a submission is a hint, so an unchanged file is not resubmitted. Outcomes are log lines only (`Sitemap events.atom: submitted`); a failure is retried the next day.

Revoking it: remove the app at myaccount.google.com → Security → Third-party access (or delete the OAuth client), then `bunx convex env remove --prod GSC_REFRESH_TOKEN`; the card then reads "not set up".

### Request notifications (ENG-104)

Every request stored by the listing form reaches the broker with a link that opens it (`/dashboard/requests?request=<key>`):

- **Slack and WhatsApp, through Mya.** Convex cannot reach the VPS, so the VPS asks: the root-owned `camsocs-notify.timer` runs `ops/vps/camsocs-notify.py` every minute, which calls `POST /api/pipeline/notify/pending` (the pipeline key) with the channels it can serve, sends each item with Mya's Slack bot (her home channel, else a DM, as the failure alerts) and her WhatsApp bridge (`docker exec … curl 127.0.0.1:3000/send`, to the first of her `WHATSAPP_ALLOWED_USERS`), and reports each outcome to `/api/pipeline/notify/ack`. Nothing to set on Convex or Vercel; the runner's install builds `/etc/camsocs/notify.env` (docs/ops-vps.md §12).
- **Email, from Convex** through Resend, once `REQUEST_NOTIFY_EMAIL` is set (below). Off by decision (D12): the two channels above are enough.

Convex keeps the queue (convex/notifications.ts): open requests of the last 14 days and broker tests; a channel that delivered is never offered again, a failed one after 2 minutes, 3 tries at most. Each outcome is stored on the request (`notifications`) and shown on its card with **Notify again**. The Requests page says which channels are on and when the relay last called (red when it has been silent for 5 minutes), and **Send test notification** queues a marked synthetic request whose results appear beside the button. The sidebar's Requests entry shows the open count. The hourly VPS summary (`camsocs monitor`, counts only) keeps running as a fallback.

What each channel carries (the request's text is the public's and unverified): Slack and WhatsApp get facts from Convex — kind, listing name, role, the submitter's *domain*, proposed field names and a one-line preview of at most 280 characters — which the relay shape-checks and formats itself; in Slack no mention, link or `<!channel>` can form. The relay builds the link from the request key, never from the answer. Mya does not read these messages as input: the bridge records what it sent, and Slack ignores the bot's own posts. Email carries everything the inbox shows, escaped and marked unverified.

**Email** (off, D12). Resend is set up for the sign-in code (`mail.camsocs.uk`, J3), so switching it on needs only the recipient; the mail comes from `RESEND_FROM`:

```bash
bunx convex env set --prod REQUEST_NOTIFY_EMAIL requests@camsocs.uk   # comma-separated for several
```

Switching email off: `bunx convex env remove --prod REQUEST_NOTIFY_EMAIL`. Switching the relay off: `systemctl disable --now camsocs-notify.timer` on the VPS.

### The request agent (ENG-126)

Each open claim, correction, removal and objection is drafted by an agent on the VPS (`camsocs-request-agent.timer`, docs/ops-vps.md §13) within about a minute: a summary, rule-based checks on the sender, concerns, the values to apply and a reply to send. The broker opens **Review and confirm…** on the request, where the draft fills the dialog, edits if needed and confirms; the confirm runs the usual acceptance (`acceptCorrections` or `acceptRemoval`): owner-confirmed claims or suppressions, applied at once, on the public pages within 5 minutes (incremental static regeneration). No rebuild and no deploy is involved. Nothing to set on Convex or Vercel: the agent uses the pipeline's own LLM settings (`pipeline/.env`) and production's pipeline key (`.env.prod`).

A request that names the society's events page becomes a plan (ENG-158): the card shows what the agent found on the site, the dialog's **Read this site's events every day** keeps the website for the scraper and queues a job (`camsocs-request-jobs.timer`), and the card reports the events added, to be closed with **Confirm and close**. The new unit needs `install.sh --revision <sha>` once on the host (docs/ops-vps.md §3 and §13).

## 4. The pipeline against production

The pipeline reads `pipeline/.env` (dev) and, for another environment, a second file on top of it (`pipeline/src/camsocs_pipeline/config.py`):

1. Create `pipeline/.env.prod` (gitignored, like every `pipeline/.env.*`):

   ```dotenv
   CONVEX_HTTP_URL=https://<prod>.convex.site
   PIPELINE_API_KEY=<the value set on the production deployment>
   ```

   Everything else (LLM, User-Agent, Camdram, Meta) is inherited from `pipeline/.env`; override any of it here if production should differ.

   Optional, for run telemetry (`pipeline/src/camsocs_pipeline/telemetry.py`): the same file takes the PostHog project token, so only production runs send events:

   ```dotenv
   POSTHOG_KEY=<the project token, phc_…; 1Password Mya vault, item PostHog>
   POSTHOG_HOST=https://eu.i.posthog.com
   POSTHOG_ENV=production
   ```

   Optional, for the hourly production checks (`camsocs monitor`, `pipeline/src/camsocs_pipeline/monitor.py`, ENG-10; on the VPS only, `docs/ops-vps.md` §6 "Monitor"):

   ```dotenv
   POSTHOG_PERSONAL_API_KEY=<the project-scoped personal API key from the 1Password item PostHog>
   POSTHOG_PROJECT_ID=<the numeric project id; 1Password Mya vault, item PostHog>
   ```

   Both unset, `monitor` checks nothing and exits 0. `pixi run pipeline -- --env prod monitor` runs the four checks once from the laptop.

   Optional, for exact "Open in Google Maps" links (stage `locate`, source-research §23): the Places key, the same value as Convex's `GOOGLE_PLACES_API_KEY` (§3). It is set in `/opt/camsocs/pipeline/.env.prod` on the host (installed 2026-11-24) and goes in the laptop's `pipeline/.env.prod` (and `pipeline/.env` for dev) the same way:

   ```dotenv
   GOOGLE_PLACES_API_KEY=<1Password Mya vault, item "CAMsocs Google Places API key (camsocs-515220)">
   ```

   Unset, the stage skips place ids with a note; coordinates never come from Google (OpenStreetMap Nominatim and Photon, postcodes.io: no key). `status` shows `Places key: set`, never the value.

   Unset `POSTHOG_KEY` (the default, and `pipeline/.env`'s) means nothing is sent and the SDK is not loaded. `POSTHOG_HOST` defaults to the EU host and `POSTHOG_ENV` to `development`. Events: `harvest_run_started`, `harvest_stage_completed`, `harvest_run_finished`, as `camsocs-harvester` without a person profile, carrying counts, durations, statuses, stage names and exception class names only (plus the SDK's library name and version; the host's OS and Python version are stripped). With the key set, each cliproxy request is also an `$ai_generation` (LLM analytics, ENG-9): model, provider `cliproxy`, token counts, latency, HTTP status, error flag and class name, run key as trace id and stage, never the prompt, the reply, error text or the base URL; talks stages make none. Any cost PostHog shows for those generations is indicative only (cliproxy's models match no public price list; no custom pricing is set). Details: `docs/ops-vps.md` §6. Closing the client at the end of a run waits at most about 6 s, so PostHog trouble never stretches a harvest. On the VPS host the file is `/opt/camsocs/pipeline/.env.prod` (`0600`, owned by `camsocs`; `docs/ops-vps.md` §2, §6, §7): the harvest reads it there like `PIPELINE_API_KEY`, so no unit or installer change is involved.
2. Run with `--env prod` (or `CAMSOCS_ENV_FILE=pipeline/.env.prod`, relative to the repo root; the flag wins):

   ```bash
   pixi run pipeline -- --env prod status   # "Environment: prod (pipeline/.env.prod)" and the prod URL
   pixi run pipeline -- --env prod health   # the key opens /api/pipeline/health on production
   pixi run pipeline -- --env prod sync     # the full harvest into production
   ```

**Scheduled.** On the VPS host the runner does this daily (`sync --group events`) and weekly (`sync --group full`) under systemd timers, with its own `pipeline/.env.prod` (decision D5; install, status, alerts and key rotation: `docs/ops-vps.md`). Once its timers are on, do not also run `--env prod sync` from the laptop: the one-run-at-a-time lock is per host.

Guards: a missing `pipeline/.env.prod` is an error, not a fall-back to dev. `CONVEX_URL`, `CONVEX_HTTP_URL` and `PIPELINE_API_KEY` must be the env file's own — inherited from `pipeline/.env`, or exported in the shell, the run stops before any request (write `NAME=` in `.env.prod` to unset one deliberately). `purge-dev` refuses any environment but dev (and the deployment refuses too). A non-dev environment keeps its own run state, `.camsocs-state.prod.json`. The web cache and `var/staging/` are shared, so a production sync right after a dev one re-reads pages from the cache rather than the network.

## 5. After the first deploy

1. `https://camsocs.uk/`, `/societies`, `/talks`, `/talks/departments`, a profile, `/events` render with production data (empty until the first `--env prod sync`; `/talks` until the first talks sync, §5 "Upgrading").
2. `/robots.txt` names `https://camsocs.uk/sitemap.xml`; `/sitemap.xml` lists the listings; `/opengraph-image` is the wordmark.
3. Sign in with Google → `/dashboard` opens (your address is in `BROKER_EMAILS`).
4. The read-only e2e smoke suite runs against any URL, production included: it never lets a mutation through (`webapp/e2e/fixtures.ts`).

   ```bash
   cd webapp && E2E_BASE_URL=https://camsocs.uk bun run e2e
   ```

   Its profile slugs are dev's listings; on production they exist only after the first harvest.

### Upgrading production to the talks pillar (decision D7)

For a production that already holds societies and events, deployed before the talks pillar. The order matters: the VPS pulls main at the start of every run, and its `talks` stage posts to routes that exist only once the functions are deployed.

**A merge to main is the deploy** (since 2026-11-01, Vercel is Git-connected to `main`): the merge's production build runs `convex deploy`, and the VPS pulls the same `main` at its next run. So there is no separate "deploy first" step any more; every pipeline or Convex-coupled PR follows the runbook rule of `docs/ops-vps.md` §3: **pin the VPS, merge, confirm in the Vercel build log that the Convex deploy succeeded, unpin**, and avoid merging 04:00–05:00, or on Sunday 01:30–05:30, London time (a backstop only: the pin is the guarantee).

1. **Pin, merge, confirm** (`docs/ops-vps.md` §3): the build's `convex deploy` adds the talks tables (additive), the `/api/pipeline/talks/*` routes and the crons `talks-retention-daily` (04:30 UTC, retention R11) and `talks-stats-daily` (00:10). `/talks` shows its empty state, and the home page has no talks figure, until the first talks sync.
2. **Then unpin.** The next scheduled run (daily 04:30, or Sunday 02:00) runs `talks` with the other events stages (`docs/ops-vps.md` §1). Unpinned before the Convex deploy succeeded, that run's `talks` stage fails against the old functions (the other stages still finish).
3. **First talks sync — optional, on the host, under the lock**, so two hosts never read talks.cam at once; well away from 04:30 and Sunday 02:00:

   ```bash
   sudo -u camsocs -H bash -lc 'cd /opt/camsocs && flock -n /var/lib/camsocs/harvest.lock pixi run pipeline -- --env prod sync --group talks'
   ```

   Or simply wait for the next daily run. Not from the laptop while the VPS timers are on (§4).
4. **Never seed production with demo talks.** `talks-demo-seed` is for dev only and refuses any `--env`.
5. **Check** (§5): `/talks`, `/talks/departments` and `/talks.ics` (200, `text/calendar`) render; an unknown `/talks/talk-00000000000000000000` is a 404; `/robots.txt` disallows `/talks` for the AI crawlers. The smoke suite covers these.

### Upgrading production to the indexed event stream (ENG-31)

`events.stream` (`society` / `university`, data-model §2) and its two indexes ship widen-only: the field is optional, and `events.list` reads the `stream`-unset rows through their own index range and classifies them in memory. While a window holds fewer than 1,000 events per visibility tier, the calendar is the same before, during and after the backfill. Above that it is not: before the backfill every row is in the unset range, read by start time as before ENG-31, so a Festival of University listings can still push society events out of "All" and "Hide University"; part-way through, a backfilled society event can show while an earlier one not yet reached is left out, with no sign (`universityEvents.test.ts`, "before the backfill"). The daily walk alone could leave that state for up to a day, so step 2 is required straight after the deploy, and before any Cambridge Festival programme is loaded.

1. **Deploy** (§1–§2). Convex builds the indexes `by_stream_visibility_startsAt` and `by_stream_visibility_spanEndsAt` during the deploy (the push waits for them). New and re-read events get `stream` on write from then on.
2. **Backfill, straight after the deploy (required).** The daily derive walk (`derive-daily`, 03:30 UTC) would fill it in by itself, but not before the next 03:30; run it now, from `webapp/` with the Convex CLI logged in (never with `CONVEX_DEPLOY_KEY` exported):

   ```bash
   bunx convex run --prod derive:recomputeEvents '{}'
   ```

   The walk pages through every event (300 a transaction, rescheduling itself) and patches only rows whose derived fields differ; it is the same mutation the cron runs, so a second run is harmless. `pixi run pipeline -- --env prod derive` (all three walks) does it too.
3. **Check**, read-only, once the scheduled pages have finished (seconds to a minute):

   ```bash
   bunx convex run --prod derive:streamBackfill '{}'   # want {"unset": 0, "atLeast": false}
   ```

   `atLeast: true` means at least 500 rows are still unset: wait and run it again.
4. **Narrow (later, optional).** With `unset: 0` on production, a follow-up may make `stream` required in `schema.ts` and drop the `undefined` range from `events.list` (`convex/events.ts` `matchingEvents`) and `derive.streamBackfill`. Until then the empty range costs one index seek per tier.

## 6. Rolling back

The runbook is `docs/rollback.md` (site, Convex functions and schema, the VPS harvester, data and backups). In short:

- Site: Vercel instant rollback to the last good production deployment (Convex is untouched); afterwards new deployments are not assigned the domain until one is promoted.
- Functions: revert on `main` and let the production build run `convex deploy`; Convex has no one-click function rollback, and refuses a schema that existing documents no longer match, so never roll a schema back past data written under the newer one.
- Data: restore a backup (§8).
- Keys: `docs/key-rotation.md`; plans and spend caps: `docs/platform-limits.md`.

## 7. After the next deploy: cleaning what the review fixes left behind (operator)

The review of 2026-10-10 corrected the calendar-noise rules (D6) and how titles are redacted (D1). Corrected readers restate only what they still read — the events stages read nothing older than a week — so production keeps, until removed: pre-D6 notices (a past "PR closed to sisters …", "MSt students in residence"), past CTFs stored as the society's own (they count towards its `lastActiveAt`), titles an earlier redaction wrote ("I someone", "A chat with someone") that no reader restates, and future events of cards that a page no longer shows (each card file was swept on its own before). `camsocs clean-events` finds them (`pipeline/.../cleanup.py`) and removes them through a guarded route (`POST /api/pipeline/events/remove`: events only, by key, `confirm: "REMOVE-EVENTS"`, 25 a call; `convex/ingest/cleanup.ts`). Applied on 2026-10-10 (11 notices removed); the latest dry run and what is left are in `docs/data-quality.md` "J9". These are Joshua's steps.

1. **Deploy** (§1–§2): the routes `events/scan` and `events/remove` ship with the functions, and the new `eventOrganisers.hosting` copy with the schema (optional, additive).
2. **Harvest** production once with the new pipeline (`pixi run harvest -- --env prod`, or the VPS's full run), then re-derive: `pixi run pipeline -- --env prod derive`. Current events are restated by their readers (titles restored, notices withdrawn, hosting claimed); what is left is what no reader restates.
3. **Dry run** — lists, removes nothing (keys, London dates, sources, reasons; `--titles` adds the stored titles, for your terminal only):

   ```bash
   pixi run pipeline -- --env prod clean-events
   pixi run pipeline -- --env prod clean-events --titles   # to check the list by eye
   ```

   Reasons: `notice:<rule>` (the D6 rules judge it a notice), `external:<rule>` (a past event the rules decisively judge someone else's, stored as hosted), `stale-redaction` (a title reading "someone" the latest harvest did not see again), `stale-card` (a future term-card event no card has shown for three days). Anything that should stay: leave it out by fixing its reading instead, never by editing the list.
4. **Apply** — only with `--env prod` (the command refuses any other environment; on dev, remove an event with `bunx convex run ingest/purge:removeEntity '{"entityType":"event","key":"evt-…"}'`):

   ```bash
   pixi run pipeline -- --env prod clean-events --apply
   ```

   It prints how many were removed and how many were already gone. Run the dry run again: it should list nothing. Once the VPS timers are on, run it on the host instead (`sudo -u camsocs -H bash -lc 'cd /opt/camsocs && flock -n /var/lib/camsocs/harvest.lock pixi run pipeline -- --env prod clean-events'`), never next to a harvest.


## 8. Backups and restoring production (ENG-44)

Production's data is backed up in two places (docs/ops-vps.md §10): **Convex's own backups** (dashboard → camsocs → Production → Backups) and **the VPS host's nightly export** (`/var/lib/camsocs-backup/`, the newest 14, restore-tested every Monday into a throwaway local backend). A backup holds every table (the Better Auth component's too) and stored files; not the functions (git has them), not the environment variables (§3 lists them) and not pending scheduled functions. Dev (`hushed-rhinoceros-215`) is never a restore target: it holds only invented talks.

### Convex's own backups (plan-dependent)

- **Which plan:** <https://dashboard.convex.dev> → team `joshua-fehn` → Settings → Billing. On Free/Starter: "Backup now" only, at most two stored per deployment, each kept 7 days. On Pro: also "Backup automatically", daily (kept 7 days) or weekly (kept 14), with or without file storage. Both read every document (database bandwidth) and, with files, every file (file bandwidth).
- **The VPS backup and the plan:** each nightly `convex export` is a snapshot export of the deployment, the kind of object the dashboard lists under Backups. Whether it counts towards Free/Starter's two stored backups is unconfirmed (2026-11-04); if it does, the VPS backup fails from the third night on that plan, because its key may not delete backups. docs/ops-vps.md §10 "Install" step 4 (plan gate) tests it after the first run; record the result here: _not yet tested_.
- **Recommendation:** the VPS backups are the routine layer. If the team is on Pro anyway, turn on a daily periodic backup with file storage as well (Production → Backups → "Backup automatically" → Daily, a time such as 03:00, "Include file storage"): it restores from the dashboard in two clicks and does not depend on the host. On Free/Starter, use "Backup now" before anything risky.
- **Before anything risky** (a migration's narrow step, a bulk mutation, `clean-events --apply`, a `--replace` import): take a fresh backup — "Backup now" in the dashboard, or on the host `systemctl start camsocs-backup.service` (a manual run counts towards the 14 kept).

### Restoring production from a VPS backup

For data lost or corrupted in production (a bad migration, a wrong mutation, a mass deletion — the backup's shrink alert, exit 24, may be the first sign). Joshua's steps, on the host as root unless marked; nothing here is automated, and nothing restores without the confirmation the CLI asks for.

1. **Choose the backup:** the newest from before the damage, `ls -l /var/lib/camsocs-backup/` (names carry the UTC time), with its counts: `python3 -I /usr/local/lib/camsocs-ops/camsocs-backup.py inspect /var/lib/camsocs-backup/convex-prod-<stamp>.zip` (table names and counts only).
2. **Prove it restores** (the weekly test covers only the newest), as the backup's own user, into a throwaway local backend:

   ```bash
   systemd-run --wait --pipe -p DynamicUser=yes -p User=camsocs-backup -p StateDirectory=camsocs-backup \
     -p CacheDirectory=camsocs-backup -p PrivateTmp=yes -p IPAddressDeny=any -p IPAddressAllow=localhost \
     --setenv=CAMSOCS_BACKUP_DIR=/var/lib/camsocs-backup --setenv=CAMSOCS_RESTORE_WORK=/tmp \
     --setenv=HOME=/var/cache/camsocs-backup \
     /usr/bin/python3 -I /usr/local/lib/camsocs-ops/camsocs-backup.py restore-test /var/lib/camsocs-backup/convex-prod-<stamp>.zip
   ```

3. **Stop the writers:** `systemctl disable --now camsocs-harvest-events.timer camsocs-harvest-full.timer camsocs-monitor.timer camsocs-backup.timer camsocs-restore-test.timer`; a running harvest: `systemctl stop 'camsocs-harvest@*'`. (The site stays up; a request submitted during the restore is lost with the rest of what happened since the backup, step 7.)
4. **A restore key (Joshua, dashboard):** Production → Settings → Deploy keys → Generate, name `camsocs-restore-<date>`, permissions `deployment:view`, `deployment:data:view`, `deployment:data:write`, `deployment:backups:create`, `deployment:backups:download`, `deployment:backups:import`. The backup's own key cannot restore, by design. On the host, without the shell history: `read -rs KEY && (umask 077 && printf 'CONVEX_DEPLOY_KEY=%s\n' "$KEY" >/root/restore.env); unset KEY`.
5. **Keep what is there now** (the damaged state still holds everything since the backup):

   ```bash
   cd /usr/local/lib/camsocs-ops/backup
   .pixi/envs/default/bin/node node_modules/convex/bin/main.js export --env-file /root/restore.env \
     --include-file-storage --path "/root/pre-restore-$(date -u +%Y%m%dT%H%M%SZ).zip"
   ```

6. **Restore:**

   ```bash
   .pixi/envs/default/bin/node node_modules/convex/bin/main.js import --env-file /root/restore.env \
     --replace-all /var/lib/camsocs-backup/convex-prod-<stamp>.zip
   ```

   It prints, per table, what it will create and delete, and asks before deleting: the counts to create must be the backup's (step 1). `--replace-all` also empties tables the backup does not have (one added since). Stored files: those in the backup that production no longer has are uploaded again; none is deleted.
7. **Re-apply what happened since the backup** (Joshua; the pre-restore ZIP holds it, never open it in an agent session): every suppression and accepted removal or objection (R8) and every erasure done since the backup's time must be done again — re-enter them through the broker (`/dashboard/requests`); listing requests submitted since then are in the pre-restore ZIP's `listingRequests` (rows with a later `_creationTime`), answer them from there. What retention deleted by age goes again with the next `retention-daily` (04:15 UTC); listings, events and talks come back with the next harvest; then `sudo -u camsocs -H bash -lc 'cd /opt/camsocs && pixi run pipeline -- --env prod derive'`.
8. **Clean up:** `shred -u /root/restore.env`; delete the `camsocs-restore-<date>` key in the dashboard; `shred -u /root/pre-restore-*.zip` once step 7 is done; the timers on again (`systemctl enable --now` the five from step 3) and a fresh backup, `systemctl start camsocs-backup.service`. Record the restore in the breach log if personal data was lost or exposed (docs/compliance/breach-procedure.md).

**From a Convex dashboard backup instead:** Production → Backups → "Backup now" first (the current state), then the chosen backup's menu → Restore (into Production); then steps 3, 7 and 8 as above. **A single table** (`convex import --table <name> --replace`) is untested: try it on a local backend first (step 2's command shows how one is started).

## CPU protection: training crawlers and anonymous data (2026-11-01)

On 1 Nov GPTBot and ClaudeBot hammered `/events`, whose calendar parameter URLs
(every date, week count, view, preset and filter) are an unbounded crawl space,
and used most of the Fluid CPU allowance. The project firewall then got one
deny rule for those two user agents site-wide, and robots.txt asked them to
stay off the site. The bot policy below (2026-11-03) replaces both. User agents
can be spoofed; none of this is an authentication mechanism.

### Bot policy (2026-11-03, owner-approved steps 1 and 2)

Vercel Pro: a request the firewall denies or rate-limits is free (no CDN
request, no data transfer, no function). The rate-limit rule itself is not
free on Pro: every request it evaluates and lets through (in log mode, all of
them) is billed as WAF Rate Limiting, $0.50-0.80 per million allowed requests
(regional pricing, vercel.com/docs/pricing/regional-pricing); custom rules
and the Bot Protection ruleset are free. Public pages without search
parameters are edge-cached (below); the dynamic paths are `/events`,
`/societies`, `/talks`, `/talks/departments`, `/request`, `/sign-in` (any
variant), `/dashboard`, the
`.ics` feeds, share images, sitemaps (`s-maxage` cached), `/relay` and `/api`.
The tiers (`webapp/lib/crawlers.ts`):

- **T0 crawler control files** (`/robots.txt`, `/llms.txt`): always reachable.
- **T1 AI search and index crawlers** (OAI-SearchBot, Claude-SearchBot,
  PerplexityBot, meta-webindexer, Amzn-SearchBot, MistralAI-Index,
  DuckAssistBot, YouBot) and **T2 user-triggered agents** (ChatGPT-User,
  Claude-User, Perplexity-User, Amzn-User, MistralAI-User,
  meta-externalfetcher, cohere-ai, Google-CloudVertexBot): every canonical
  public page; never `/talks` (G1).
- **T3 training crawlers** (GPTBot, ClaudeBot, CCBot, meta-externalagent,
  Amazonbot, MistralAI-Training, the Google-Extended and Applebot-Extended
  tokens, …): step 2 lets them back in, on the edge-cached public pages
  only; never `/talks`, the traps or any per-request path (`/relay` and the
  `s-maxage`-cached sitemaps excepted). robots.txt gives them their own group
  that disallows what the firewall denies them (`lib/crawl-traps.ts`
  `TRAINING_DISALLOWS`, held to `UNCACHED_PATHS` by a parity test), so a
  compliant crawler is never told "allowed" and then answered 403.
- **T4 SEO-tool and commercial scrapers** (AhrefsBot, SemrushBot, DotBot,
  MJ12bot, DataForSeoBot, Dataprovider.com, BLEXBot, Barkrowler, PetalBot,
  ImagesiftBot, Diffbot, Bytespider): robots.txt `Disallow: /` and a
  firewall deny.
- **T5 unknown or abusive**: a firewall deny on vulnerability probe paths;
  Vercel's Bot Protection managed ruleset and a per-IP rate limit on the
  dynamic paths, both in **log** mode (measure first).
- Googlebot and Bingbot keep their access, `/talks` included (an open owner
  question; do not change it here).

In the app: robots.txt (`app/robots.ts`) disallows the parameter traps for
every group (`lib/crawl-traps.ts`; the canonical `/events?org=<slug>`,
`/societies?page=N`, `/talks?dept=` and `/talks?school=` stay allowed, except
for T3, which may read no URL with a query), links
to a trap are `rel="nofollow"`, and no always-rendered link prefetches a
dynamic page (docs/webapp.md "Caching"). The talks pillar (`/talks`,
`/talks/*`, `/talks.ics`) is closed to every T1-T3 agent (owner decisions G1,
G6): robots.txt asks them to stay out, and `proxy.ts` answers them (and T4
scrapers) 403; it runs before the edge cache, so a cached `/talks.ics` is
refused too. Do not loosen the proxy check on the assumption that the
firewall covers it.

**Firewall rule files.** `ops/vercel/*.json` are the reviewed PATCH bodies of
`/v1/security/firewall/config`, generated from the crawler lists by
`cd webapp && bun run firewall:rules` (`lib/firewall-rules.ts`;
`lib/firewall-rules.test.ts` fails when a file drifts, or when a rule's
`description` passes the API's 256 characters or its `name` 160). Vercel
documents its operators as case-insensitive and `re` as PCRE; the user-agent
regexes still spell each token's letters as classes of both cases
(`[Gg][Pp][Tt]…`), so they stay correct even if that changes. A long list is
split over several condition groups. Nothing in the repo applies them, and this
project-level config survives deployments. The operator applies them after
the webapp change is deployed (so robots.txt already names the traps when
GPTBot and ClaudeBot are let back in), in this order:

```bash
P='projectId=prj_capNnDOwrpJa4jvuxUo69cdtSBF2&teamId=team_BPZRUyOixqP7I7QyKQ5LoKG5'
# Before anything: no unpublished dashboard draft may ride along with these changes.
(cd webapp && vercel firewall diff)   # must list no unpublished changes; if it does, review them first
# 0. Read and keep the current config; look for rules these files would duplicate.
mkdir -p var && vercel api "/v1/security/firewall/config/active?$P" > var/firewall-before-$(date +%F).json
# 1. T0: control files bypass every later rule (moved to the top in 5b).
vercel api "/v1/security/firewall/config?$P" --method PATCH --input ops/vercel/control-files-bypass.json
# 2. T4 / T5: probe paths and scrapers.
vercel api "/v1/security/firewall/config?$P" --method PATCH --input ops/vercel/probes-and-scrapers-deny.json
# 3. G1: AI agents off /talks. Not live as of 2026-11-03 (the active config holds only the
#    training rule); if a rule with that name exists by then, send this body as
#    "rules.update" with its id.
vercel api "/v1/security/firewall/config?$P" --method PATCH --input ops/vercel/talks-ai-deny.json
# 4. T3, step 2: narrows the live GPTBot/ClaudeBot rule in place (rules.update, same id).
vercel api "/v1/security/firewall/config?$P" --method PATCH --input ops/vercel/training-crawlers.json
# 5. T5: per-IP rate limit on the dynamic paths, log only.
vercel api "/v1/security/firewall/config?$P" --method PATCH --input ops/vercel/dynamic-rate-limit-log.json
# 5b. Put the T0 bypass first, with its id from the config (neither the docs nor the API say
#     where rules.insert puts a rule, so the reorder comes after the last insert):
vercel api "/v1/security/firewall/config?$P" --method PATCH --input - <<<'{"action":"rules.priority","id":"<bypass rule id>","value":0}'
vercel api "/v1/security/firewall/config/active?$P" | jq -r '.rules[].name'
#     its first line must be "Crawler control files: always reachable"
# 6. T5: Bot Protection managed ruleset, log only (managedRules.update).
vercel api "/v1/security/firewall/config?$P" --method PATCH --input ops/vercel/bot-protection-log.json
# 7. Confirm it is live, not a draft: no unpublished changes, five rules in the order above
#    (bypass, probes and scrapers, talks, training, rate limit), bot = {active: true, action: "log"}.
(cd webapp && vercel firewall diff)   # if it lists changes, review them and run vercel firewall publish
vercel api "/v1/security/firewall/config/active?$P" \
  | jq '{rules: [.rules[] | {name, id, action: .action.mitigate.action}], bot: .managedRules.bot_protection}'
```

The rules:

| File | Matches | Action |
| --- | --- | --- |
| `control-files-bypass.json` | path `/robots.txt` or `/llms.txt` | bypass (keep first) |
| `probes-and-scrapers-deny.json` | path `^/(\.env\|\.git\|wp-\|wordpress\|xmlrpc\|phpmyadmin\|\.aws\|\.DS_Store\|.*\.php$)`, or a T4 user agent | deny |
| `talks-ai-deny.json` | path prefix `/talks` and a T1-T3 user agent | deny |
| `training-crawlers.json` (`rule_block_gpt_bot_and_claude_bot_training_crawlers_ctjYse`, renamed "Training crawlers: cached public pages only") | a T3 user agent, path not `/robots.txt`, and an uncached path (`^/((events\|societies\|request\|sign-in)(\.rsc)?$\|talks\|api/\|dashboard)\|[/.]ics$\|opengraph-image`), a query string, or Next's `_rsc` | deny |
| `dynamic-rate-limit-log.json` | path `^/(events\|societies\|request\|sign-in)(\.rsc)?$`, prefix `/talks` or prefix `/api/` | rate limit, fixed 60 s window, 120 per IP, log |
| `bot-protection-log.json` | Vercel's Bot Protection ruleset | log |

**Check after applying** (status codes only; never print a `/talks` body, it
is talks.cam-derived):

```bash
code() { curl -s -o /dev/null -w "%{http_code} $2 $1\n" -A "$2" "https://camsocs.uk$1"; }
code /robots.txt 'GPTBot/1.2'                  # 200
code / 'Mozilla/5.0 (compatible; GPTBot/1.2)'  # 200 (cached page)
code /events 'GPTBot/1.2'                      # 403
code '/about?x=1' 'GPTBot/1.2'                 # 403 only if raw_path carries the query (assumption A)
code /talks 'OAI-SearchBot/1.3'                # 403
code /events 'OAI-SearchBot/1.3'               # 200
code / 'AhrefsBot/7.0'                         # 403
code /robots.txt 'AhrefsBot/7.0'               # 200 (bypass)
code /wp-login.php 'Mozilla/5.0'               # 403
code /talks 'Googlebot/2.1'                    # 200
code /talks 'GPTBot/1.2'                       # 403 (G1 for T3)
code /sign-in 'GPTBot/1.2'                     # 403 (per-request path)
code /llms.txt 'AhrefsBot/7.0'                 # 200 (bypass)
code /events 'Mozilla/5.0 (compatible; Googlebot/2.1)'  # 200
code /talks 'Mozilla/5.0 (Macintosh)'          # 200 (browser)
```

Checked live when the rules were applied (2026-11-03, firewall config v10):

- **A. Does not hold.** `raw_path` carries no query string: `/about?x=1` answers
  200 to GPTBot. The fallback is safe and was confirmed live: every route that
  reads search parameters is in `UNCACHED_PATHS`, and a cached page with an
  unknown query is still an edge-cache HIT (`/about?x=…`, `/?z=…` and
  `/societies/<slug>?y=…` all answered `x-vercel-cache: HIT`), so it costs no
  function; robots.txt's `Disallow: /*?` asks T3 not to fetch them at all. The
  `raw_path` groups match nothing and can be dropped in the next regeneration.
- All the other checks above answered as listed; the order is bypass first,
  then the training, probes/scrapers, `/talks` and rate-limit rules, with Bot
  Protection in log.

Settled by Vercel's documentation and schema:

- **B.** A `query` condition with `op: "ex"` and a `key` needs no `value`: the
  PATCH schema's condition requires only `type` and `op`, its `op` enum has
  `ex`/`nex`, and `value` is optional (openapi.vercel.sh).
- **C.** `bypass` also skips the Bot Protection ruleset: custom rules run
  first, then the managed rulesets, and a custom-rule bypass is the documented
  way past a managed ruleset (vercel.com/docs/vercel-firewall/vercel-waf/
  managed-rulesets, "Rules execution order", "Bypassing rulesets").
- **D.** `re` is a PCRE match (unanchored unless the pattern anchors it), and
  "All operators are case insensitive"
  (vercel.com/docs/vercel-firewall/vercel-waf/rule-configuration).

Read the Firewall tab's logs for a week before moving the rate limit
(`rateLimit.action`) or Bot Protection (`value.action`) from `log` to a
refusing action; that is a later owner decision. Before switching the rate
limit to deny, check whether the top IPs are shared University NAT addresses
(eduroam/UniOfCam), where many readers share one IP.

### Edge caching and anonymous data (SEO audit 2026-11-02)

Since the SEO audit of 2026-11-02 (no-cdn-cache) public pages are cached at
Vercel's edge and regenerated at most every 5 minutes (docs/webapp.md
"Caching"): every server render is anonymous, every server read of public data
goes through `lib/public-data.ts` (Next's Data Cache, 300 seconds, keyed by
deployment URL, function and arguments; no token can be passed), and nothing
above a public page reads the session or a header. A signed-in reader's extra
(Cambridge-only events) is fetched by the browser and never enters a shared
cache. Pages that read their search params (`/societies`, `/events`, `/talks`)
stay dynamic, with their reads cached. The auth route answers a cookieless
`get-session` itself, without Convex. The former no-op proxy is removed;
access checks remain in the existing Convex functions and client auth guard.
Since ENG-20 a narrow `proxy.ts` runs on `/societies/<slug>`, `/events/<key>`
and `/talks/<key>` only, to answer unknown listings with a real 404
(docs/webapp.md "Unknown listing URLs"): one anonymous indexed Convex query
per page view (a found listing is remembered for 5 minutes per instance, as long as its page is cached), none
for a malformed key; router and browser prefetches skip it in the matcher, so
the directory and calendar cards cost nothing extra. A check slower than
800 ms lets the page answer. An unknown URL renders only the not-found page,
not the listing page and its queries.

This hotfix is based on the deployed commit 7df7d6c, not the in-progress redesign.
Frontend-only deployment must not redeploy or roll back Convex: build locally
against the pulled production public URLs with CONVEX_DEPLOY_KEY removed from
the gitignored build environment, then deploy the prebuilt output.

## Function region (SEO audit 2026-11-02, region-iad1)

Vercel Functions run in its default region, `iad1` (Washington, D.C.); `webapp/vercel.json` sets
no `regions`, on purpose. The Convex production deployment (`cheerful-bandicoot-511`,
docs/ops-vps.md) has a URL with no region segment, which is Convex's default US East region
(a deployment in another region is `<name>.<region>.convex.cloud`; `webapp/lib/convex-url.ts`
accepts both). A function next to its database pays one short hop per Convex read; one in London
would pay a transatlantic round trip per read, several per page. UK readers are served from the
edge cache instead (docs/webapp.md "Caching"). Revisit only if production moves to a Convex EU
deployment: then `"regions": ["lhr1"]` (or `dub1`) belongs in `webapp/vercel.json`.

## Request form bot check (ENG-37)

The request form posts to `POST /api/request` (`webapp/app/api/request/route.ts`,
`webapp/lib/request-submit.ts`), which runs Vercel BotID's `checkBotId()` on Vercel and then calls
`listingRequests.submit` with `REQUEST_FORM_SECRET`. BotID's Basic check needs nothing switched on
in the dashboard; `withBotId` in `next.config.ts` adds its rewrites. Its server check reads the
project's OIDC token, which Vercel issues when **Settings → Security → Secure Backend Access with
OIDC Federation** is on (the default for new projects). Without it the check throws, the route
fails open and logs `[request] BotID check failed (…); accepting the request`: look for that line in
the runtime logs after the first production submission. Any other throw from the check (Vercel's
answer unreadable, its API down) fails closed: the visitor sees the generic sentence with the
contact address (503) and the log says `[request] BotID check errored (…); refusing the request`.
Several of those in a row mean BotID itself is failing; `REQUEST_BOT_CHECK=off` plus a redeploy
keeps the form open meanwhile.

Rollout, in this order (a different order rejects real requests):

1. Generate the secret once: `openssl rand -hex 32`; keep it in 1Password (Mya vault,
   `CAMsocs request form secret`).
2. Vercel → camsocs → Settings → Environment Variables: add `REQUEST_FORM_SECRET`, **Production**
   only, marked Sensitive.
3. Deploy the ENG-37 change to production (merge to main), or redeploy if it is already live, so
   the running functions have the variable.
4. Send one real request through `https://camsocs.uk/request` (kind "Correct something", a test
   message) and check it arrives at `/dashboard/requests`; close it there. The runtime logs show no
   `BotID check failed` line for it (if they do, turn on OIDC as above and redeploy).
5. Only now: `cd webapp && bunx convex env set --prod REQUEST_FORM_SECRET` with the same value.
   From here a direct call of the mutation answers "Please send your request through the form on
   our site". Send a second test request through the form to confirm it still arrives.

Rolling back: `bunx convex env remove --prod REQUEST_FORM_SECRET` reopens the mutation at once;
`REQUEST_BOT_CHECK=off` on Vercel (and a redeploy) stops the bot check. **Before an Instant Rollback
or promotion of any Vercel deployment built before ENG-37**, run that `convex env remove` first:
the older form calls `listingRequests.submit` straight from the browser without the secret, and
Convex code and environment do not roll back with Vercel, so with the secret still set every real
request (removals and objections included) is refused. Set it again (step 5) once ENG-37 is live
again. Optional, at a cost per
check: **Firewall → Configure → Vercel BotID Deep Analysis** (Pro), which the route needs no change
for.
