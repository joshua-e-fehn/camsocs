/* eslint-disable */
/**
 * Generated `api` utility.
 *
 * THIS CODE IS AUTOMATICALLY GENERATED.
 *
 * To regenerate, run `npx convex dev`.
 * @module
 */

import type * as analytics from "../analytics.js";
import type * as auth from "../auth.js";
import type * as authEmail from "../authEmail.js";
import type * as broker_coverage from "../broker/coverage.js";
import type * as broker_graph from "../broker/graph.js";
import type * as broker_interactions from "../broker/interactions.js";
import type * as broker_introductions from "../broker/introductions.js";
import type * as broker_listingRequests from "../broker/listingRequests.js";
import type * as broker_orgs from "../broker/orgs.js";
import type * as broker_overview from "../broker/overview.js";
import type * as broker_people from "../broker/people.js";
import type * as broker_pipeline from "../broker/pipeline.js";
import type * as broker_session from "../broker/session.js";
import type * as broker_suppressions from "../broker/suppressions.js";
import type * as collegeFinances from "../collegeFinances.js";
import type * as coverage from "../coverage.js";
import type * as crons from "../crons.js";
import type * as derive from "../derive.js";
import type * as eventFeed from "../eventFeed.js";
import type * as eventSeries from "../eventSeries.js";
import type * as events from "../events.js";
import type * as feeds from "../feeds.js";
import type * as formalAlerts from "../formalAlerts.js";
import type * as formals from "../formals.js";
import type * as formalSwaps from "../formalSwaps.js";
import type * as http from "../http.js";
import type * as indexing from "../indexing.js";
import type * as ingest_broker from "../ingest/broker.js";
import type * as ingest_claims from "../ingest/claims.js";
import type * as ingest_cleanup from "../ingest/cleanup.js";
import type * as ingest_collegeFinances from "../ingest/collegeFinances.js";
import type * as ingest_files from "../ingest/files.js";
import type * as ingest_inbound from "../ingest/inbound.js";
import type * as ingest_locations from "../ingest/locations.js";
import type * as ingest_orgInternal from "../ingest/orgInternal.js";
import type * as ingest_purge from "../ingest/purge.js";
import type * as ingest_relationships from "../ingest/relationships.js";
import type * as ingest_sources from "../ingest/sources.js";
import type * as ingest_superseded from "../ingest/superseded.js";
import type * as ingest_suppressions from "../ingest/suppressions.js";
import type * as ingest_talks from "../ingest/talks.js";
import type * as ingest_termDates from "../ingest/termDates.js";
import type * as lib_auth from "../lib/auth.js";
import type * as lib_brokerRows from "../lib/brokerRows.js";
import type * as lib_coverageConfirmations from "../lib/coverageConfirmations.js";
import type * as lib_checkValue from "../lib/checkValue.js";
import type * as lib_derived from "../lib/derived.js";
import type * as lib_entityStore from "../lib/entityStore.js";
import type * as lib_eventSeries from "../lib/eventSeries.js";
import type * as lib_eventSeriesStore from "../lib/eventSeriesStore.js";
import type * as lib_eventWindow from "../lib/eventWindow.js";
import type * as lib_fields from "../lib/fields.js";
import type * as lib_formals from "../lib/formals.js";
import type * as lib_indexing from "../lib/indexing.js";
import type * as lib_ingest from "../lib/ingest.js";
import type * as lib_locations from "../lib/locations.js";
import type * as lib_materialise from "../lib/materialise.js";
import type * as lib_orgActivity from "../lib/orgActivity.js";
import type * as lib_orgFilters from "../lib/orgFilters.js";
import type * as lib_posthog from "../lib/posthog.js";
import type * as lib_projections from "../lib/projections.js";
import type * as lib_relationships from "../lib/relationships.js";
import type * as lib_requestDraft from "../lib/requestDraft.js";
import type * as lib_requestNotify from "../lib/requestNotify.js";
import type * as lib_resolve from "../lib/resolve.js";
import type * as lib_secrets from "../lib/secrets.js";
import type * as lib_signInEmail from "../lib/signInEmail.js";
import type * as lib_sitemapSubmit from "../lib/sitemapSubmit.js";
import type * as lib_suppressionEffects from "../lib/suppressionEffects.js";
import type * as lib_suppressions from "../lib/suppressions.js";
import type * as lib_talks from "../lib/talks.js";
import type * as lib_traffic from "../lib/traffic.js";
import type * as lib_validators from "../lib/validators.js";
import type * as lib_viewer from "../lib/viewer.js";
import type * as listingRequests from "../listingRequests.js";
import type * as locations from "../locations.js";
import type * as map from "../map.js";
import type * as notifications from "../notifications.js";
import type * as orgs from "../orgs.js";
import type * as related from "../related.js";
import type * as requestAgent from "../requestAgent.js";
import type * as research from "../research.js";
import type * as retention from "../retention.js";
import type * as runs from "../runs.js";
import type * as searchConsole from "../searchConsole.js";
import type * as sitemap from "../sitemap.js";
import type * as talks from "../talks.js";
import type * as termDates from "../termDates.js";
import type * as traffic from "../traffic.js";
import type * as venues from "../venues.js";

import type {
  ApiFromModules,
  FilterApi,
  FunctionReference,
} from "convex/server";

declare const fullApi: ApiFromModules<{
  analytics: typeof analytics;
  auth: typeof auth;
  authEmail: typeof authEmail;
  "broker/coverage": typeof broker_coverage;
  "broker/graph": typeof broker_graph;
  "broker/interactions": typeof broker_interactions;
  "broker/introductions": typeof broker_introductions;
  "broker/listingRequests": typeof broker_listingRequests;
  "broker/orgs": typeof broker_orgs;
  "broker/overview": typeof broker_overview;
  "broker/people": typeof broker_people;
  "broker/pipeline": typeof broker_pipeline;
  "broker/session": typeof broker_session;
  "broker/suppressions": typeof broker_suppressions;
  collegeFinances: typeof collegeFinances;
  coverage: typeof coverage;
  crons: typeof crons;
  derive: typeof derive;
  eventFeed: typeof eventFeed;
  eventSeries: typeof eventSeries;
  events: typeof events;
  feeds: typeof feeds;
  formalAlerts: typeof formalAlerts;
  formals: typeof formals;
  formalSwaps: typeof formalSwaps;
  http: typeof http;
  indexing: typeof indexing;
  "ingest/broker": typeof ingest_broker;
  "ingest/claims": typeof ingest_claims;
  "ingest/cleanup": typeof ingest_cleanup;
  "ingest/collegeFinances": typeof ingest_collegeFinances;
  "ingest/files": typeof ingest_files;
  "ingest/inbound": typeof ingest_inbound;
  "ingest/locations": typeof ingest_locations;
  "ingest/orgInternal": typeof ingest_orgInternal;
  "ingest/purge": typeof ingest_purge;
  "ingest/relationships": typeof ingest_relationships;
  "ingest/sources": typeof ingest_sources;
  "ingest/superseded": typeof ingest_superseded;
  "ingest/suppressions": typeof ingest_suppressions;
  "ingest/talks": typeof ingest_talks;
  "ingest/termDates": typeof ingest_termDates;
  "lib/auth": typeof lib_auth;
  "lib/brokerRows": typeof lib_brokerRows;
  "lib/coverageConfirmations": typeof lib_coverageConfirmations;
  "lib/checkValue": typeof lib_checkValue;
  "lib/derived": typeof lib_derived;
  "lib/entityStore": typeof lib_entityStore;
  "lib/eventSeries": typeof lib_eventSeries;
  "lib/eventSeriesStore": typeof lib_eventSeriesStore;
  "lib/eventWindow": typeof lib_eventWindow;
  "lib/fields": typeof lib_fields;
  "lib/formals": typeof lib_formals;
  "lib/indexing": typeof lib_indexing;
  "lib/ingest": typeof lib_ingest;
  "lib/locations": typeof lib_locations;
  "lib/materialise": typeof lib_materialise;
  "lib/orgActivity": typeof lib_orgActivity;
  "lib/orgFilters": typeof lib_orgFilters;
  "lib/posthog": typeof lib_posthog;
  "lib/projections": typeof lib_projections;
  "lib/relationships": typeof lib_relationships;
  "lib/requestDraft": typeof lib_requestDraft;
  "lib/requestNotify": typeof lib_requestNotify;
  "lib/resolve": typeof lib_resolve;
  "lib/secrets": typeof lib_secrets;
  "lib/signInEmail": typeof lib_signInEmail;
  "lib/sitemapSubmit": typeof lib_sitemapSubmit;
  "lib/suppressionEffects": typeof lib_suppressionEffects;
  "lib/suppressions": typeof lib_suppressions;
  "lib/talks": typeof lib_talks;
  "lib/traffic": typeof lib_traffic;
  "lib/validators": typeof lib_validators;
  "lib/viewer": typeof lib_viewer;
  listingRequests: typeof listingRequests;
  locations: typeof locations;
  map: typeof map;
  notifications: typeof notifications;
  orgs: typeof orgs;
  related: typeof related;
  requestAgent: typeof requestAgent;
  research: typeof research;
  retention: typeof retention;
  runs: typeof runs;
  searchConsole: typeof searchConsole;
  sitemap: typeof sitemap;
  talks: typeof talks;
  termDates: typeof termDates;
  traffic: typeof traffic;
  venues: typeof venues;
}>;

/**
 * A utility for referencing Convex functions in your app's public API.
 *
 * Usage:
 * ```js
 * const myFunctionReference = api.myModule.myFunction;
 * ```
 */
export declare const api: FilterApi<
  typeof fullApi,
  FunctionReference<any, "public">
>;

/**
 * A utility for referencing Convex functions in your app's internal API.
 *
 * Usage:
 * ```js
 * const myFunctionReference = internal.myModule.myFunction;
 * ```
 */
export declare const internal: FilterApi<
  typeof fullApi,
  FunctionReference<any, "internal">
>;

export declare const components: {
  betterAuth: import("../betterAuth/_generated/component.js").ComponentApi<"betterAuth">;
};
