"""Command-line entry point (`camsocs`, `pixi run pipeline -- …`).

    camsocs [--env NAME] <command>       NAME selects pipeline/.env.<NAME> (default dev:
                                         pipeline/.env, or CAMSOCS_ENV_FILE); docs/deploy.md
    camsocs [--campus ID] <command>      the campus (tenant, decision D8): CAMSOCS_CAMPUS,
                                         default cam; must agree with the env file
    camsocs status                       resolved config + local state; no network
    camsocs health                       GET /api/pipeline/health with the Bearer key
    camsocs sync [--stages a,b | --group events|full|talks] [--dry-run] [--limit N]
    camsocs harvest [--dry-run] [--limit N]   = sync --group full: every stage, re-derive, report
    camsocs derive                       re-derive statuses, term weeks, stale flags now
    camsocs purge-dev --yes              empty pipeline tables on the DEV deployment
    camsocs inbox-summary                the inbox queue in counts, as JSON (ENG-284); no
                                         mail content
    camsocs worklist [--no-sympa]        rank societies for mailing-list sign-up (CSV); the
                                         confident public-list matches → var/state/
                                         sympa-matches.json, read by the inbox (ENG-284)
    camsocs coverage [--before DIR]      field coverage of staged organisations; offline
    camsocs prune-cache [--older-than 90d] [--dry-run]   retention R7 for var/cache + staging
    camsocs clean-events [--titles] [--apply]   stored events no reader restates; --apply
                                         only with --env prod (docs/deploy.md §7)
    camsocs monitor [--status-json PATH] [--json]   production checks against PostHog and
                                         the site, the inbox queue, new listing requests
                                         (ENG-10, ENG-33, ENG-284);
                                         exits 1 when it pages; shadow checks never page
                                         (D9, docs/ops-vps.md)
    camsocs request-drafts               the request agent, one round: drafts for open listing
                                         requests, posted for the broker to confirm (ENG-126),
                                         and the site checks behind them (ENG-158)
    camsocs request-jobs                 the request job runner, one round: carries out one
                                         confirmed plan (one society's website events, then
                                         load) and reports on the request (ENG-158)
    camsocs graph [--json PATH] [--mermaid PATH]   the stage registry as a graph (JSON,
                                         Mermaid); offline (`pixi run pipeline-graph`)

`sync` and `harvest` also take `--env NAME` after the command, as `pixi run
harvest -- --env prod` passes it, and `--summary-json PATH` for a scheduler
(the VPS runner, docs/ops-vps.md).

Commands are thin: parsing and reporting only. Exit codes matter to the cron
that runs `sync`: any failed stage exits non-zero even though the others
committed their work (Bundestracker cli.py) — a cron that sees success because
most of it worked is how a source stays broken.

Nothing here prints a secret: keys are shown only as set/unset.
"""

from __future__ import annotations

import json
import logging
import os
import sys
from datetime import UTC, datetime
from pathlib import Path

import click

from camsocs_pipeline import __version__, campuses
from camsocs_pipeline.config import (
    DEFAULT_ENV,
    ENV_FILE,
    ConfigError,
    EnvChoice,
    Settings,
    choose_env,
    get_settings,
    load_settings,
)
from camsocs_pipeline.coverage_report import report_path
from camsocs_pipeline.events.common import london_today
from camsocs_pipeline.extract.llm import LLMClient, ModelRefused, assert_model_allowed
from camsocs_pipeline.monitor import (
    PostHogQueryClient,
    assess,
    check_inbox_queue,
    check_indexing,
    check_location_coverage,
    check_sites,
    checks_for,
    count_requests,
    read_status,
    requests_window,
    run_checks,
    run_shadow_checks,
    safe_invocation_id,
    shadow_checks_for,
    site_client,
    summary,
)
from camsocs_pipeline.pipeline.coverage import (
    format_coverage,
    quarantine_counts,
    staged_coverage,
)
from camsocs_pipeline.pipeline.load import (
    ConvexError,
    ConvexLoader,
    StoredFileCache,
    stored_files_path,
)
from camsocs_pipeline.pipeline.report import RunReport
from camsocs_pipeline.pipeline.state import load_state
from camsocs_pipeline.pipeline.sync import STAGE_ORDER, resolve_group, run_sync
from camsocs_pipeline.prune import parse_age, prune_cache, prune_staging
from camsocs_pipeline.request_agent import run_drafts
from camsocs_pipeline.request_jobs import run_job
from camsocs_pipeline.request_site import run_site_checks
from camsocs_pipeline.resolve.crosswalk import quarantine_path
from camsocs_pipeline.resolve.lookup import sympa_matches_path
from camsocs_pipeline.sources.base import PoliteClient
from camsocs_pipeline.sources.sympa import SympaUnavailable, fetch_soc_lists
from camsocs_pipeline.stages import groups as campus_groups
from camsocs_pipeline.stages import registry
from camsocs_pipeline.staging.store import StagingStore
from camsocs_pipeline.telemetry import HarvestTelemetry
from camsocs_pipeline.worklist import (
    SympaMatcher,
    rank_organisations,
    write_sympa_lists,
    write_sympa_matches,
    write_worklist,
)

logger = logging.getLogger("camsocs_pipeline")


def _configure_logging(verbose: bool) -> None:
    logging.basicConfig(
        level=logging.DEBUG if verbose else logging.INFO,
        format="%(asctime)s %(levelname)-8s %(name)s: %(message)s",
        datefmt="%H:%M:%S",
        stream=sys.stderr,
    )
    # httpx logs every request URL at INFO; keep that for --verbose only.
    if not verbose:
        logging.getLogger("httpx").setLevel(logging.WARNING)


@click.group(context_settings={"help_option_names": ["-h", "--help"]})
@click.version_option(__version__, prog_name="camsocs")
@click.option("-v", "--verbose", is_flag=True, help="Debug-level logging.")
@click.option(
    "--env",
    "env_name",
    metavar="NAME",
    help=(
        "Target environment: read pipeline/.env.NAME (dev = pipeline/.env). "
        "Default: CAMSOCS_ENV_FILE if set, else pipeline/.env."
    ),
)
@click.option(
    "--campus",
    "campus",
    metavar="ID",
    help=(
        "The campus (tenant) this run belongs to: cam (default) or another registered id. "
        "Must agree with CAMSOCS_CAMPUS in the shell and in the env file."
    ),
)
@click.pass_context
def cli(ctx: click.Context, verbose: bool, env_name: str | None, campus: str | None) -> None:
    """camsocs: societies, events and talks pipeline."""
    _configure_logging(verbose)
    ctx.ensure_object(dict)
    if "settings" in ctx.obj:
        # Injected (tests): the environment is whatever the caller says.
        ctx.obj.setdefault("env", EnvChoice(DEFAULT_ENV, ENV_FILE))
        if campus is not None and campus != ctx.obj["settings"].campus:
            raise click.UsageError(
                f"--campus {campus} disagrees with the settings' campus "
                f"{ctx.obj['settings'].campus}."
            )
        return
    # Read when the command first needs it (`_loaded`), so that `--env` may
    # also follow the command.
    ctx.obj["env_name"] = env_name
    ctx.obj["campus"] = campus


def _loaded(ctx: click.Context) -> dict:
    """The command's settings and environment, read once: `--env` before or
    after the command, else `CAMSOCS_ENV_FILE`, else `pipeline/.env`.

    The settings' campus becomes the process's (`campuses.configure`) here,
    once, before any stage or thread pool starts."""
    obj = ctx.find_object(dict)
    if "settings" not in obj:
        env_name = obj.get("env_name")
        campus = obj.get("campus")
        try:
            choice = choose_env(env_name)
            settings = (
                get_settings()
                if env_name is None and campus is None
                else load_settings(choice, campus=campus)
            )
        except ConfigError as error:
            raise click.ClickException(str(error)) from error
        obj["env"] = choice
        obj["settings"] = settings
    if "profile" not in obj:
        try:
            profile = campuses.get_profile(obj["settings"].campus)
            campuses.configure(profile)
        except ConfigError as error:
            raise click.ClickException(str(error)) from error
        obj["profile"] = profile
    return obj


def _settings(ctx: click.Context) -> Settings:
    return _loaded(ctx)["settings"]


def _env(ctx: click.Context) -> EnvChoice:
    return _loaded(ctx)["env"]


def _env_after_command(ctx: click.Context, _param: click.Parameter, value: str | None):
    """`--env NAME` after the command (`camsocs sync --group events --env prod`):
    what `pixi run harvest -- --env prod` produces. The same as `--env` before
    the command; two different names are refused."""
    if value is None:
        return None
    obj = ctx.find_object(dict)
    before = obj.get("env_name")
    if before is not None and before != value:
        raise click.BadParameter(f"--env {before} was already given before the command.")
    if "settings" in obj and before is None:
        raise click.BadParameter("the settings were read before --env was given.")
    obj["env_name"] = value
    return value


def _env_option(command):
    return click.option(
        "--env",
        "env_after",
        metavar="NAME",
        expose_value=False,
        is_eager=True,
        callback=_env_after_command,
        help="Target environment, as `camsocs --env NAME` (pipeline/.env.NAME).",
    )(command)


def _summary_option(command):
    return click.option(
        "--summary-json",
        type=click.Path(path_type=Path, dir_okay=False),
        metavar="PATH",
        help="Also write the run's outcome as JSON (stages, warnings, coverage) to PATH.",
    )(command)


@cli.command()
@click.pass_context
def status(ctx: click.Context) -> None:
    """Print the resolved configuration and local state. Makes no network call."""
    settings = _settings(ctx)

    def secret(value) -> str:
        return "set" if value.get_secret_value() else "(unset)"

    rows = [
        ("Environment", _env(ctx).describe()),
        ("Campus", f"{settings.campus} ({_loaded(ctx)['profile'].name})"),
        ("Convex HTTP", _convex_http_url(settings)),
        ("Pipeline key", secret(settings.pipeline_api_key)),
        ("LLM base URL", settings.llm_base_url or "(unset)"),
        ("LLM key", secret(settings.llm_api_key)),
        ("LLM bulk model", _model(settings.llm_model_bulk)),
        ("LLM strong model", _model(settings.llm_model_strong)),
        ("LLM concurrency", str(settings.llm_concurrency)),
        ("Meta IG user", settings.meta_ig_user_id or "(unset)"),
        ("Meta token", secret(settings.meta_access_token)),
        ("PostHog key", ("set" if settings.posthog_configured else "(unset)") + " (run telemetry)"),
        ("PostHog host", f"{settings.posthog_host or '(unset)'} ({settings.posthog_env})"),
        ("PostHog personal key", secret(settings.posthog_personal_api_key) + " (monitor)"),
        ("PostHog project", settings.posthog_project_id or "(unset)"),
        ("Places key", secret(settings.google_places_api_key) + " (locate: place ids only)"),
        ("Nominatim", f"{settings.nominatim_url} ({settings.nominatim_interval:g}s apart)"),
        ("User-Agent", _user_agent(settings)),
        ("Host interval", f"{settings.min_host_interval}s (robots Crawl-delay may raise it)"),
        ("Cache dir", str(settings.cache_dir)),
        ("Stages", ", ".join(s.name for s in registry(_loaded(ctx)["profile"]))),
        ("State file", str(settings.state_path)),
    ]
    state = load_state(settings.state_path)
    if state.last_run_key:
        verdict = "ok" if state.last_run_ok else "FAILED"
        rows.append(("Last run", f"{state.last_run_key} at {state.last_run_at} ({verdict})"))
    else:
        rows.append(("Last run", "(never)"))
    rows.extend(
        (f"  {name}", f"last ok {when}") for name, when in sorted(state.stage_last_success.items())
    )

    click.echo(f"camsocs {__version__}")
    width = max(len(label) for label, _ in rows) + 1
    for label, value in rows:
        click.echo(f"  {label + ':':<{width}} {value}")


def _convex_http_url(settings: Settings) -> str:
    try:
        return settings.require_convex_http_url()
    except ConfigError:
        return "(unset)"


def _model(model: str) -> str:
    if not model:
        return "(unset)"
    try:
        return assert_model_allowed(model)
    except ModelRefused:
        return f"{model} — REFUSED (claude* models are not allowed)"


def _user_agent(settings: Settings) -> str:
    try:
        return settings.require_user_agent()
    except ConfigError as error:
        return f"(invalid: {error})" if settings.user_agent else "(unset)"


@cli.command()
@click.pass_context
def health(ctx: click.Context) -> None:
    """Check that the ingestion key opens /api/pipeline/health on the deployment."""
    settings = _settings(ctx)
    try:
        url = settings.require_convex_http_url()
        key = settings.require_pipeline_api_key()
        with ConvexLoader(url, key) as loader:
            ok = loader.health()
    except (ConfigError, ConvexError) as error:
        raise click.ClickException(str(error)) from error
    if not ok:
        raise click.ClickException(f"{url}/api/pipeline/health did not answer ok")
    click.echo(f"ok — {url}/api/pipeline/health accepted the pipeline key")


def _parse_stages(_ctx: click.Context, _param: click.Parameter, value: str | None):
    if value is None:
        return None
    names = [name.strip() for name in value.split(",") if name.strip()]
    return names or None


@cli.command()
@click.option(
    "--stages",
    callback=_parse_stages,
    metavar="A,B",
    help=f"Comma-separated subset of: {', '.join(STAGE_ORDER)}. Default: all.",
)
@click.option(
    "--group",
    metavar="NAME",
    help=(
        "A scheduled run's stages instead (stages.GROUPS): events (daily), full (weekly) "
        "or talks (the talks pillar alone)."
    ),
)
@click.option("--dry-run", is_flag=True, help="No credentials needed; nothing is written.")
@click.option("--limit", type=click.IntRange(min=1), help="Process at most N items per stage.")
@_summary_option
@_env_option
@click.pass_context
def sync(
    ctx: click.Context,
    stages: list[str] | None,
    group: str | None,
    dry_run: bool,
    limit: int | None,
    summary_json: Path | None,
) -> None:
    """Run the pipeline stages. This is what the cron runs."""
    _run(ctx, stages=stages, group=group, dry_run=dry_run, limit=limit, summary=summary_json)


@cli.command()
@click.option("--dry-run", is_flag=True, help="No credentials needed; nothing is written.")
@click.option("--limit", type=click.IntRange(min=1), help="Process at most N items per stage.")
@_summary_option
@_env_option
@click.pass_context
def harvest(
    ctx: click.Context, dry_run: bool, limit: int | None, summary_json: Path | None
) -> None:
    """The full harvest, `sync --group full`: every stage in registry order
    (seed → harvest → resolve → enrich → classify → events → inbox /
    Instagram / termcards → load → talks → report), then a re-derivation, and the coverage report
    var/reports/coverage-<date>.md. What `pixi run harvest` runs."""
    _run(ctx, stages=None, group="full", dry_run=dry_run, limit=limit, summary=summary_json)


def _run(
    ctx: click.Context,
    *,
    stages: list[str] | None,
    group: str | None,
    dry_run: bool,
    limit: int | None,
    summary: Path | None,
) -> None:
    """`sync` and `harvest`: run, print the report, re-derive when the group
    asks for it, write the JSON summary, and exit non-zero on any failure.

    Run telemetry (`telemetry.py`; nothing without POSTHOG_KEY) is closed in
    the `finally` — flushed with a bounded wait — on success and on every
    failure path. A failure before the run could report itself (unknown
    stage, a group's missing inputs, missing credentials) is sent as a
    failed `harvest_run_finished` with the exception's class name only."""
    settings = _settings(ctx)
    extra = {"group": group, "environment": _env(ctx).name}
    telemetry = HarvestTelemetry.from_settings(settings)
    try:
        try:
            groups = campus_groups(_loaded(ctx)["profile"])
            chosen = resolve_group(group, groups) if group is not None else None
            report = run_sync(
                settings=settings,
                stages=stages,
                group=chosen,
                dry_run=dry_run,
                limit=limit,
                telemetry=telemetry,
            )
        except (ConfigError, ConvexError, ValueError) as error:
            _write_summary(summary, {**extra, "ok": False, "error": str(error), "stages": []})
            raise click.ClickException(str(error)) from error
        click.echo(report.summary())
        if chosen is not None and chosen.derive and not dry_run:
            # Statuses and term weeks were derived on ingest; this catches what
            # the clock alone changes, and refreshes the overview's coverage.
            try:
                with _loader(settings) as loader:
                    loader.derive()
                click.echo("derive: scheduled")
            except ConvexError as error:
                click.echo(f"warning: derive not scheduled ({error})", err=True)
                report.warnings.append(f"derive not scheduled ({error})")
        path = report_path(settings.reports_dir, london_today())
        written = not dry_run and any(s.name == "report" and s.ok for s in report.stages)
        if written and path.exists():
            click.echo(f"coverage report: {path}")
        _write_summary(summary, _summary(report, extra, path if written else None))
        if not report.ok:
            raise click.ClickException(
                "One or more stages failed — see the report above. Every write is an upsert, "
                "so the next run repairs what this one missed."
            )
    except BaseException as error:
        # The ClickException above wraps the real failure; send its class.
        cause = error.__cause__ if isinstance(error, click.ClickException) else None
        # An unknown --group is operator-typed text: never sent.
        known = group if group in campus_groups(campuses.active()) else None
        command = "sync" if known is None else f"sync --group {known}"
        telemetry.run_aborted(cause or error, group=known, command=command)
        raise
    finally:
        telemetry.close()


def _summary(report: RunReport, extra: dict, coverage_report: Path | None) -> dict:
    payload = {**extra, **report.summary_payload()}
    if payload["coverage"] is not None and coverage_report is not None:
        payload["coverage"]["report"] = str(coverage_report)
    return payload


def _write_summary(path: Path | None, payload: dict) -> None:
    """Write `payload` to `path` whole or not at all (temp file + rename), so a
    reader never sees half a file."""
    if path is None:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    temporary.write_text(json.dumps(payload, indent=1, ensure_ascii=False) + "\n", "utf-8")
    temporary.replace(path)


@cli.command("prune-cache")
@click.option(
    "--older-than",
    default="90d",
    show_default=True,
    metavar="AGE",
    help="Delete what is older than this: 90d, 12w or 36h.",
)
@click.option("--dry-run", is_flag=True, help="Count what would go; delete nothing.")
@click.option(
    "--staging/--no-staging",
    default=True,
    show_default=True,
    help="Also delete superseded staging files (the latest of each part always stays).",
)
@click.pass_context
def prune_cache_command(ctx: click.Context, older_than: str, dry_run: bool, staging: bool) -> None:
    """Delete raw pages, images and LLM replies in var/cache (and superseded
    staged observations) older than --older-than — the retention schedule's
    R7 (docs/compliance/retention.md)."""
    settings = _settings(ctx)
    try:
        age = parse_age(older_than)
    except ValueError as error:
        raise click.BadParameter(str(error), param_hint="--older-than") from error
    result = prune_cache(settings.cache_dir, age, dry_run=dry_run)
    click.echo(f"cache {settings.cache_dir}: {result.summary(dry_run)}")
    if staging:
        staged = prune_staging(settings.staging_dir, age, dry_run=dry_run)
        click.echo(f"staging {settings.staging_dir}: {staged.summary(dry_run)}")


def _loader(settings: Settings) -> ConvexLoader:
    try:
        return ConvexLoader(settings.require_convex_http_url(), settings.require_pipeline_api_key())
    except ConfigError as error:
        raise click.ClickException(str(error)) from error


@cli.command()
@click.pass_context
def derive(ctx: click.Context) -> None:
    """Re-derive organisation statuses, events' term weeks and stale people now
    (the daily cron does the same)."""
    try:
        with _loader(_settings(ctx)) as loader:
            loader.derive()
    except ConvexError as error:
        raise click.ClickException(str(error)) from error
    click.echo("ok — derivation scheduled")


@cli.command("inbox-summary")
@_env_option
@click.pass_context
def inbox_summary(ctx: click.Context) -> None:
    """The inbox queue in counts (`inbound/summary`, ENG-284) as JSON: mail by
    status, by note category, with / without a List-Id, an organisation and
    a robot header, retrying mail, the oldest pending mail's age, and per
    receipt day for the last 14 days. Counts only: no subject, sender, body,
    list name or message id is ever in it."""
    try:
        with _loader(_settings(ctx)) as loader:
            counts = loader.inbound_summary()
    except ConvexError as error:
        raise click.ClickException(str(error)) from error
    click.echo(json.dumps(counts, indent=1, ensure_ascii=False))


@cli.command("purge-dev")
@click.option("--yes", is_flag=True, help="Confirm: delete every pipeline-owned row on dev.")
@click.pass_context
def purge_dev(ctx: click.Context, yes: bool) -> None:
    """Empty every pipeline-owned table on the dev deployment, before a full
    harvest. The deployment itself refuses unless it is the dev deployment;
    the run log, inbox, listing requests and broker-owned rows are kept."""
    if not yes:
        raise click.ClickException("Refusing without --yes.")
    if _env(ctx).name != DEFAULT_ENV:
        # The deployment refuses too; this stops it before any request.
        raise click.ClickException(
            f"Refusing: purge-dev runs against the dev environment only, not {_env(ctx).name}."
        )
    settings = _settings(ctx)
    try:
        with _loader(settings) as loader:
            deleted = loader.purge_dev()
            # The deployment's stored files went too: forget their ids.
            cache = StoredFileCache.load(stored_files_path(settings.staging_dir), loader.base_url)
            cache.clear()
            cache.save()
    except ConvexError as error:
        raise click.ClickException(str(error)) from error
    total = sum(deleted.values())
    detail = ", ".join(f"{table} {count}" for table, count in sorted(deleted.items()))
    click.echo(f"ok — deleted {total} rows" + (f" ({detail})" if detail else ""))


@cli.command("clean-events")
@click.option(
    "--apply",
    is_flag=True,
    help="Remove the candidates (only with --env prod). Without it: list them only.",
)
@click.option("--titles", is_flag=True, help="Also print each candidate's stored title.")
@_env_option
@click.pass_context
def clean_events(ctx: click.Context, apply: bool, titles: bool) -> None:
    """Stored events a corrected reader never restates (pre-D6 notices,
    pre-fix D1 titles, unmarked external events, cards no longer read):
    list them, or with `--env prod --apply` remove them (docs/deploy.md §7)."""
    from camsocs_pipeline.cleanup import candidates

    env = _env(ctx)
    if apply and env.name != "prod":
        raise click.ClickException(
            f"Refusing: --apply removes events on production only (--env prod), not {env.name}. "
            "On dev, remove an event with `bunx convex run ingest/purge:removeEntity`."
        )
    try:
        with _loader(_settings(ctx)) as loader:
            events = loader.scan_events()
            found = candidates(events, now=datetime.now(UTC))
            click.echo(f"{len(events)} events on {env.describe()}; {len(found)} to remove:")
            for candidate in found:
                click.echo(f"  {candidate.line(titles=titles)}")
            if not apply:
                if found:
                    click.echo("dry run: nothing removed (add --apply with --env prod to remove)")
                return
            result = loader.remove_events([candidate.key for candidate in found])
    except ConvexError as error:
        raise click.ClickException(str(error)) from error
    click.echo(f"removed {len(result['removed'])}; already gone {len(result['missing'])}")


@cli.command()
@click.option(
    "--status-json",
    type=click.Path(path_type=Path, dir_okay=False),
    metavar="PATH",
    help=(
        "Read the previous run's verdict from PATH and write this one there (the Slack "
        "alert reads it); a check already paged for reminds only every 6 h, and new "
        "listing requests are counted from where the previous run stopped."
    ),
)
@click.option(
    "--json",
    "as_json",
    is_flag=True,
    help=(
        "Print the verdict as JSON (the status file plus the shadow checks, "
        "`shadowChecks`) instead of one line per check."
    ),
)
@_env_option
@click.pass_context
def monitor(ctx: click.Context, status_json: Path | None, as_json: bool) -> None:
    """Production checks (monitor.py) for the campus: against PostHog an
    error spike, a stale harvest, a high zero-result search rate, no
    pageviews; the campus site's pages answering 200; where Convex is
    configured Google indexing and the inbox queue (`inbox_queue`: pending
    mail older than 48 h, more mail failed than last run); and new listing
    requests by kind. Exits 1 when it pages: a check fails, a site check
    recovers, or a request arrived. A query PostHog cannot answer is
    `unknown` and never fails the run. The scraper-health checks run in
    shadow (decision D9): printed, never paged. Prints counts, status codes
    and thresholds only."""
    settings = _settings(ctx)
    profile = _loaded(ctx)["profile"]
    if not settings.posthog_query_configured:
        click.echo(
            "monitor: POSTHOG_PERSONAL_API_KEY and POSTHOG_PROJECT_ID are not set; nothing checked."
        )
        return
    try:
        client = PostHogQueryClient.from_settings(settings)
    except ConfigError as error:
        raise click.ClickException(str(error)) from error
    previous = read_status(status_json)
    now = datetime.now(UTC)
    branding = profile.branding
    invocation = safe_invocation_id(os.environ.get("INVOCATION_ID"))
    with client:
        results = run_checks(client, checks_for(profile))
        requests = count_requests(client, *requests_window(previous, now=now), profile.id)
        with site_client(branding.about_url) as site:
            results += check_sites(site, branding.monitor_urls)
        # Google indexing (webapp/convex/indexing.ts), where Convex is configured.
        convex = bool(settings.convex_http_url and settings.pipeline_api_key.get_secret_value())
        if convex:
            with _loader(settings) as loader:
                results.append(check_indexing(lambda: loader.post("indexing/summary", {}), now=now))
                # The inbox queue (ENG-284): oldest pending mail, failed mail rising.
                results.append(check_inbox_queue(loader.inbound_summary, previous))
                # Location coverage (docs/locations-and-map.md §2): pages since 2026-11-24.
                location = check_location_coverage(lambda: loader.post("locations/summary", {}))
        if convex and not location.shadow:
            results.append(location)
        verdict = assess(
            results, previous, now=now, requests=requests, campus=profile.id, site=branding.site_url
        )
        # Written before the shadow checks run: nothing they do reaches it.
        _write_summary(status_json, verdict.status_payload(invocation))
        shadow = run_shadow_checks(client, shadow_checks_for(profile))
        # Location coverage stays in shadow only while CONVEX_SHADOW_CHECKS names it.
        if convex and location.shadow:
            shadow.append(location)
        verdict = verdict.with_shadow(shadow)
    if as_json:
        click.echo(json.dumps(verdict.json_payload(invocation), indent=1, ensure_ascii=False))
    else:
        for line in summary(verdict):
            click.echo(f"monitor: {line}")
    if verdict.unknown:
        click.echo(
            f"warning: not checked, PostHog did not answer: {', '.join(verdict.unknown)} "
            "(not a failure: an outage must not page)",
            err=True,
        )
    if verdict.page:
        raise click.ClickException("; ".join(verdict.reasons()))


@cli.command("request-drafts")
@_env_option
@click.pass_context
def request_drafts(ctx: click.Context) -> None:
    """The request agent (request_agent.py, ENG-126), one round: drafts what
    to apply for the open listing requests that need it, with the strong
    model, and posts each draft to Convex for the broker to confirm; then
    reads the sites of drafts that name an events page (request_site.py,
    ENG-158) and posts what it found. Applies nothing. Prints counts only. Run every minute by
    camsocs-request-agent.timer on the VPS."""
    settings = _settings(ctx)
    try:
        llm = LLMClient(settings.require_llm())
    except ConfigError as error:
        raise click.ClickException(str(error)) from error
    try:
        with _loader(settings) as loader:
            counts = run_drafts(loader, llm)
            # ENG-158: the sites behind drafts that name an events page.
            sites = run_site_checks(loader, counts.checks, settings, llm)
    except (ConfigError, ConvexError) as error:
        raise click.ClickException(str(error)) from error
    click.echo(f"request-drafts: {counts.line()}; {sites.line()}")


@cli.command("request-jobs")
@_env_option
@click.pass_context
def request_jobs(ctx: click.Context) -> None:
    """The request job runner (request_jobs.py, ENG-158), one round: when a
    confirmed listing request queued a job, reads that one society's website
    for events, loads, and reports on the request. Never next to a harvest
    (it takes the harvest's lock without waiting). Prints one line. Run every
    minute by camsocs-request-jobs.timer on the VPS."""
    settings = _settings(ctx)
    try:
        with _loader(settings) as loader:
            line = run_job(loader, settings)
    except ConvexError as error:
        raise click.ClickException(str(error)) from error
    click.echo(f"request-jobs: {line}")


@cli.command()
@click.option("--no-sympa", is_flag=True, help="Skip the public Sympa list search.")
@click.pass_context
def worklist(ctx: click.Context, no_sympa: bool) -> None:
    """Rank organisations for mailing-list sign-up (PLAN.md J4) and write
    var/reports/mailing-list-worklist.csv (+ sympa-soc-lists.csv). When the
    public Sympa lists were read, the confident matches also replace
    var/state/sympa-matches.json, which the inbox stage reads to attribute
    list mail (ENG-284); a run without them leaves the file as it was."""
    settings = _settings(ctx)
    try:
        with _loader(settings) as loader:
            organisations = loader.worklist()
    except ConvexError as error:
        raise click.ClickException(str(error)) from error

    lists = []
    if not no_sympa:
        try:
            with PoliteClient(
                user_agent=settings.require_user_agent(),
                cache_dir=settings.cache_dir,
                min_interval=settings.min_host_interval,
            ) as client:
                lists = fetch_soc_lists(client)
        except (SympaUnavailable, ConfigError) as error:
            click.echo(f"warning: public Sympa lists not read ({error})", err=True)
    matcher = SympaMatcher(lists)
    public = matcher.assign(organisations)

    inbox = load_state(settings.state_path).stage_data.get("inbox", {})
    rows = rank_organisations(
        organisations,
        public_lists=public,
        receiving_orgs=inbox.get("org_last_mail", {}).keys(),
        receiving_lists=inbox.get("lists_seen", {}).keys(),
    )
    path = write_worklist(rows, settings.reports_dir)
    click.echo(f"{len(rows)} organisations ranked of {len(organisations)} → {path}")
    if lists:
        sympa_path = write_sympa_lists(matcher, settings.reports_dir)
        click.echo(f"{len(lists)} public soc- lists, {len(matcher.matched)} matched → {sympa_path}")
        matches_path, confident = write_sympa_matches(
            matcher, sympa_matches_path(settings.staging_dir)
        )
        click.echo(f"{confident} confident matches for the inbox → {matches_path}")


@cli.command()
@click.option(
    "--before",
    type=click.Path(path_type=Path, exists=True, file_okay=False),
    help="Another staging directory to compare with (a copy taken before a change).",
)
@click.option("--json", "as_json", is_flag=True, help="Print JSON instead of a table.")
@click.pass_context
def coverage(ctx: click.Context, before: Path | None, as_json: bool) -> None:
    """How many listed organisations have each field in staging, and how many
    of those values are found — offline: no Convex read, no network."""
    settings = _settings(ctx)
    current = staged_coverage(StagingStore(settings.staging_dir))
    previous = staged_coverage(StagingStore(before)) if before is not None else None
    quarantine = quarantine_counts(quarantine_path(settings.staging_dir))
    if as_json:
        payload = {"now": current.as_dict(), "quarantine": quarantine}
        if previous is not None:
            payload["before"] = previous.as_dict()
        click.echo(json.dumps(payload, indent=1))
        return
    for line in format_coverage(current, previous):
        click.echo(line)
    click.echo(f"orgType: {', '.join(f'{k} {v}' for k, v in current.org_types.items())}")
    if quarantine is not None:
        click.echo(
            "quarantine: " + ", ".join(f"{name} {count}" for name, count in quarantine.items())
        )


@cli.command("talks-verify")
@click.option("--only", metavar="DEPT_KEY", help="Check one department's sources only.")
@click.option(
    "--json",
    "json_path",
    type=click.Path(path_type=Path, dir_okay=False),
    help="Also write the results as JSON (for docs/talks-coverage.md).",
)
@click.pass_context
def talks_verify(ctx: click.Context, only: str | None, json_path: Path | None) -> None:
    """Fetch every department-registry source once and print, per source, its
    status, upcoming talk count and errors (counts only, never page text)."""
    from camsocs_pipeline.events.common import polite_client
    from camsocs_pipeline.talks import verify

    with polite_client(_settings(ctx)) as client:
        try:
            checks = verify.run(client, only=only, json_path=json_path, echo=click.echo)
        except ValueError as error:
            raise click.ClickException(str(error)) from error
    if any(c.status == "error" for c in checks):
        ctx.exit(1)


@cli.command("talks-demo-seed")
@click.option("--days", default=35, show_default=True, help="Days of synthetic talks from today.")
@click.pass_context
def talks_demo_seed(ctx: click.Context, days: int) -> None:
    """Post invented talks (real department names, fake everything else) to the
    DEV deployment, for building and screenshotting the talks UI without real
    talks.cam content. Refuses any --env."""
    from datetime import datetime, time, timedelta
    from zoneinfo import ZoneInfo

    from camsocs_pipeline.events.common import EventWindow
    from camsocs_pipeline.talks import demo, push
    from camsocs_pipeline.talks.registry import load_registry

    if ctx.obj.get("env_name"):
        raise click.ClickException("talks-demo-seed is for the dev deployment only (no --env)")
    settings = _settings(ctx)
    departments = load_registry()
    start = datetime.combine(
        datetime.now(ZoneInfo("Europe/London")).date(), time(0), ZoneInfo("Europe/London")
    )
    records = demo.demo_talks(departments, start, days)
    run_id = f"demo-{start:%Y%m%d}"
    with _loader(settings) as loader:
        push.push_departments(loader, departments)
        result = push.push_talks(loader, run_id, records)
        sources = sorted({r.source for r in records})
        window = EventWindow(start=start, end=start + timedelta(days=days))
        missing = push.sweep(loader, run_id, window, sources)
    click.echo(f"departments {len(departments)}; {result}; swept {missing}")


@cli.command()
@click.option(
    "--json",
    "json_path",
    type=click.Path(path_type=Path, dir_okay=False),
    help="Write the graph JSON (schema camsocs.pipeline-graph/1) here.",
)
@click.option(
    "--mermaid",
    "mermaid_path",
    type=click.Path(path_type=Path, dir_okay=False),
    help="Write the Mermaid pipeline map (Markdown) here.",
)
@click.pass_context
def graph(ctx: click.Context, json_path: Path | None, mermaid_path: Path | None) -> None:
    """The stage registry as a graph: stages, staging directories, Convex
    routes, groups and sources (spec §5A). Offline; reads no env file. Without
    a path, prints the JSON. `pixi run pipeline-graph` regenerates the
    committed copies."""
    from camsocs_pipeline.graph import GraphError, build_graph, to_json, write_outputs

    if "settings" in ctx.obj:
        campus_id = ctx.obj["settings"].campus
    else:
        campus_id = ctx.obj.get("campus") or os.environ.get("CAMSOCS_CAMPUS") or "cam"
    try:
        built = build_graph(campuses.get_profile(campus_id))
    except (ConfigError, GraphError) as error:
        raise click.ClickException(str(error)) from error
    if json_path is None and mermaid_path is None:
        click.echo(to_json(built), nl=False)
        return
    for path in write_outputs(built, json_path, mermaid_path):
        click.echo(f"wrote {path}")


def main() -> None:
    """Console-script entry point."""
    cli(obj={})


if __name__ == "__main__":
    main()
