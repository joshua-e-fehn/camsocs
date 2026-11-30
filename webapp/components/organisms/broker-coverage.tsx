"use client"

import {
  ChevronDownIcon,
  ChevronUpIcon,
  CircleSlashIcon,
  ExternalLinkIcon,
  RotateCcwIcon,
  SearchCheckIcon,
  TriangleAlertIcon,
} from "lucide-react"
import Link from "next/link"
import { useMemo, useState } from "react"
import { BrokerPageHeader } from "@/components/molecules/broker-page-header"
import { StatTile } from "@/components/molecules/stat-tile"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card"
import { Checkbox } from "@/components/ui/checkbox"
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog"
import {
  Empty,
  EmptyContent,
  EmptyDescription,
  EmptyHeader,
  EmptyMedia,
  EmptyTitle,
} from "@/components/ui/empty"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select"
import { Skeleton } from "@/components/ui/skeleton"
import { Spinner } from "@/components/ui/spinner"
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table"
import { Textarea } from "@/components/ui/textarea"
import { ToggleGroup, ToggleGroupItem } from "@/components/ui/toggle-group"
import {
  type CoverageRow,
  runWithToast,
  useAllCoverageRows,
  useCoverageMutations,
} from "@/hooks/convex/broker"
import { percent, todayIso } from "@/lib/broker/format"
import {
  CONFIRMABLE_ITEMS,
  COVERAGE_GROUP_LABELS,
  COVERAGE_GROUPS,
  COVERAGE_ITEM_IDS,
  COVERAGE_ITEMS,
  COVERAGE_SCOPE_LABELS,
  COVERAGE_SCOPES,
  COVERAGE_STATE_LABELS,
  type CoverageItemId,
  type CoverageScope,
  type CoverageState,
  census,
  collegeLevelWithoutCollege,
  collegeLines,
  type ItemSummary,
  itemLabel,
  itemSummaries,
  OPEN_STATES,
  openItems,
  overallScore,
  rowScore,
  rowsInScope,
  SEARCHED_REASON_LABELS,
} from "@/lib/broker/society-coverage"
import type { CollegeRef } from "@/lib/colleges"
import { cn } from "@/lib/utils"
import {
  ORG_LEVEL_LABELS,
  ORG_STATUS_LABELS,
  ORG_TYPE_LABELS,
  type OrgLevel,
  type OrgStatus,
  type OrgType,
} from "@/lib/vocab"

const n = (value: number) => value.toLocaleString("en-GB")

const ALL = "__all"
const STEP = 50

/** The states in one order, for the bar, its legend and the count columns.
 * Colour is never the only cue: each has its count in a column of its own.
 * `withheld` (removed on request) is counted apart, never in the bar. */
const COLUMNS: { state: CoverageState; short: string; className: string }[] = [
  { state: "confirmed", short: "Confirmed", className: "bg-primary" },
  { state: "likely", short: "Unverified", className: "bg-brand" },
  { state: "none", short: "None", className: "bg-sky-line" },
  { state: "none_stale", short: "Recheck", className: "bg-warning-foreground" },
  { state: "searched", short: "Searched", className: "bg-faint/40" },
  { state: "unchecked", short: "Never checked", className: "bg-muted" },
]

function levelLabel(level: string): string {
  return level === "unknown" ? "No level yet" : (ORG_LEVEL_LABELS[level as OrgLevel] ?? level)
}

function typeLabel(type: string): string {
  return type === "unknown" ? "No type yet" : (ORG_TYPE_LABELS[type as OrgType] ?? type)
}

function stateLabel(row: CoverageRow, id: CoverageItemId): string {
  const state = row.items[id] ?? "unchecked"
  const reason = row.reasons[id]
  return `${itemLabel(id)} · ${COVERAGE_STATE_LABELS[state].toLowerCase()}${reason ? ` (${SEARCHED_REASON_LABELS[reason]})` : ""}`
}

/** A stacked bar of one item's states over the applicable societies.
 * Decorative: the counts beside it are the accessible values. */
function StateBar({ summary }: { summary: ItemSummary }) {
  const total = summary.applicable
  return (
    <div
      className="flex h-2 w-full min-w-24 overflow-hidden rounded-full border bg-muted"
      aria-hidden="true"
    >
      {total > 0 &&
        COLUMNS.map(({ state, className }) =>
          summary.counts[state] ? (
            <div
              key={state}
              className={className}
              style={{ width: `${(summary.counts[state] / total) * 100}%` }}
            />
          ) : null,
        )}
    </div>
  )
}

function Legend() {
  return (
    <ul className="flex flex-wrap gap-x-4 gap-y-1 text-xs text-muted-foreground">
      {COLUMNS.map(({ state, className }) => (
        <li key={state} className="flex items-center gap-1.5">
          <span aria-hidden="true" className={cn("size-2.5 rounded-sm border", className)} />
          {COVERAGE_STATE_LABELS[state]}
        </li>
      ))}
    </ul>
  )
}

type Pending = { row: CoverageRow; item: CoverageItemId }
type FocusState = "open" | CoverageState

/**
 * Society coverage (`/dashboard/coverage`): how many societies we list, how
 * the colleges are covered, and, item by item, what we know about each
 * society — with what a gap is (searched and not found, or never checked)
 * and the broker's recorded absences ("no Instagram, confirmed"), which
 * count as known. lib/broker/society-coverage.ts defines the states.
 */
export function BrokerCoverage({ colleges }: { colleges: readonly CollegeRef[] }) {
  const { rows, complete } = useAllCoverageRows()
  const [scope, setScope] = useState<CoverageScope>("all")
  const [college, setCollege] = useState<string>(ALL)
  const [focus, setFocus] = useState<CoverageItemId | null>(null)
  const [focusState, setFocusState] = useState<FocusState>("open")
  const [withArchived, setWithArchived] = useState(false)
  const [limit, setLimit] = useState(STEP)
  const [pending, setPending] = useState<Pending | null>(null)

  const collegeKey = college === ALL ? undefined : college
  const collegeNames = useMemo(() => new Map(colleges.map((c) => [c.key, c.name])), [colleges])

  const counts = useMemo(() => (rows ? census(rows) : undefined), [rows])
  const scoped = useMemo(
    () => (rows ? rowsInScope(rows, scope, collegeKey) : undefined),
    [rows, scope, collegeKey],
  )
  const summaries = useMemo(() => (scoped ? itemSummaries(scoped) : undefined), [scoped])
  const overall = useMemo(() => (scoped ? overallScore(scoped) : undefined), [scoped])
  const lines = useMemo(
    () => (rows ? collegeLines(rows, colleges).sort((a, b) => a.name.localeCompare(b.name)) : []),
    [rows, colleges],
  )
  const withoutCollege = useMemo(
    () => (rows ? collegeLevelWithoutCollege(rows, new Set(colleges.map((c) => c.key))) : 0),
    [rows, colleges],
  )

  const worklist = useMemo(() => {
    // Archived rows are scored nowhere; the worklist shows them on request.
    const candidates =
      rows && withArchived ? rowsInScope(rows, scope, collegeKey, { leftOut: true }) : scoped
    if (!candidates) return undefined
    const matches = candidates.filter((row) => {
      if (!focus) return openItems(row).length > 0 || row.contradicted.length > 0
      const state = row.items[focus]
      if (focusState === "open") return state !== undefined && OPEN_STATES.has(state)
      return state === focusState
    })
    return matches
      .map((row) => ({ row, score: rowScore(row) }))
      .sort((a, b) => a.score.share - b.score.share || a.row.name.localeCompare(b.row.name))
  }, [rows, scoped, scope, collegeKey, focus, focusState, withArchived])

  const resetLimit = () => setLimit(STEP)
  const chooseCollege = (key: string | undefined) => {
    setCollege(key ?? ALL)
    resetLimit()
  }
  const otherLevels = counts
    ? Object.entries(counts.byLevel)
        .filter(([level]) => !["university", "college", "unknown"].includes(level))
        .reduce((sum, [, count]) => sum + count, 0)
    : 0

  return (
    <div className="flex flex-col gap-6">
      <BrokerPageHeader
        title="Coverage"
        description="How many societies we list, and item by item what we know about each: what is confirmed, what is confirmed absent, and what we have not been able to settle."
      >
        {rows && !complete && (
          <span className="flex items-center gap-2 font-mono text-xs text-muted-foreground">
            <Spinner /> loading {n(rows.length)} so far
          </span>
        )}
      </BrokerPageHeader>

      {counts === undefined || overall === undefined ? (
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
          {["a", "b", "c", "d"].map((key) => (
            <Skeleton key={key} className="h-24 rounded-xl" />
          ))}
        </div>
      ) : (
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
          <StatTile
            label="Societies listed"
            value={n(counts.total)}
            hint={[
              `${n(counts.byLevel.university ?? 0)} University`,
              `${n(counts.byLevel.college ?? 0)} college`,
              otherLevels ? `${n(otherLevels)} other level` : "",
              `${n(counts.byLevel.unknown ?? 0)} no level`,
            ]
              .filter(Boolean)
              .join(" · ")}
            emphasis
          />
          <StatTile
            label="College-level"
            value={n(collegeLevelCount(rows))}
            hint={`${n(lines.filter((line) => line.total > 0).length)} of ${n(colleges.length)} colleges have one`}
          />
          <StatTile
            label={`Known, ${COVERAGE_SCOPE_LABELS[scope].toLowerCase()}${collegeKey ? `, ${collegeNames.get(collegeKey)}` : ""}`}
            value={percent(overall.share)}
            hint={`${n(overall.known)} of ${n(overall.applicable)} items (confirmed none counts)`}
          />
          <StatTile
            label="Open items"
            value={n(overall.open)}
            hint={`${n(overall.counts.searched)} searched · ${n(overall.counts.unchecked)} never checked · ${n(overall.counts.none_stale)} to recheck`}
          />
        </div>
      )}

      <div className="grid gap-6 lg:grid-cols-2">
        <CensusCard counts={counts} />
        <CollegesCard
          lines={lines}
          withoutCollege={withoutCollege}
          loading={rows === undefined}
          selected={collegeKey}
          onSelect={chooseCollege}
        />
      </div>

      <div className="flex flex-col gap-3 sm:flex-row sm:flex-wrap sm:items-center">
        <ToggleGroup
          type="single"
          variant="outline"
          className="w-full flex-wrap sm:w-fit"
          value={scope}
          onValueChange={(value) => {
            if (!value) return
            setScope(value as CoverageScope)
            resetLimit()
          }}
          aria-label="Which societies"
        >
          {COVERAGE_SCOPES.map((value) => (
            <ToggleGroupItem key={value} value={value}>
              {COVERAGE_SCOPE_LABELS[value]}
            </ToggleGroupItem>
          ))}
        </ToggleGroup>
        <Select
          value={college}
          onValueChange={(value) => chooseCollege(value === ALL ? undefined : value)}
        >
          <SelectTrigger className="w-full sm:w-64" aria-label="College">
            <SelectValue placeholder="Every college" />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value={ALL}>Every college</SelectItem>
            {colleges.map((c) => (
              <SelectItem key={c.key} value={c.key}>
                {c.name}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
        <span className="font-mono text-xs text-muted-foreground">
          {scoped ? `${n(scoped.length)} societies in view` : ""}
        </span>
      </div>

      <ItemsCard
        summaries={summaries}
        focus={focus}
        onFocus={(id) => {
          setFocus(id)
          setFocusState("open")
          resetLimit()
        }}
      />

      <WorklistCard
        worklist={worklist}
        focus={focus}
        focusState={focusState}
        withArchived={withArchived}
        setWithArchived={(value) => {
          setWithArchived(value)
          resetLimit()
        }}
        setFocus={(id) => {
          setFocus(id)
          resetLimit()
        }}
        setFocusState={(state) => {
          setFocusState(state)
          resetLimit()
        }}
        limit={limit}
        more={() => setLimit((value) => value + STEP)}
        onPick={(row, item) => setPending({ row, item })}
      />

      <AbsencesCard rows={scoped} onPick={(row, item) => setPending({ row, item })} />

      <ConfirmDialog pending={pending} onClose={() => setPending(null)} />
    </div>
  )
}

function collegeLevelCount(rows: readonly CoverageRow[] | undefined): number {
  return rows ? rowsInScope(rows, "college").length : 0
}

function CensusCard({ counts }: { counts: ReturnType<typeof census> | undefined }) {
  const levels = counts
    ? Object.entries(counts.byLevel).sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]))
    : []
  return (
    <Card>
      <CardHeader>
        <CardTitle>What we list</CardTitle>
        <CardDescription>
          Listed societies by level and kind (counterparts such as colleges and companies are not
          counted).
          {counts && counts.hidden > 0
            ? ` ${n(counts.hidden)} are hidden from the public site.`
            : ""}
          {counts && counts.archived > 0
            ? ` ${n(counts.archived)} archived (closed) societies are left out of every count.`
            : ""}
          {counts && counts.quietCamdram > 0
            ? ` So are ${n(counts.quietCamdram)} quiet Camdram-only groups (no current register, nothing in 180 days); a show brings one back.`
            : ""}
        </CardDescription>
      </CardHeader>
      <CardContent>
        {!counts ? (
          <Skeleton className="h-48 rounded-lg" />
        ) : (
          <Table>
            <TableBody>
              {levels.map(([level, total]) => (
                <LevelRows
                  key={level}
                  level={level}
                  total={total}
                  types={counts.byLevelType[level] ?? {}}
                />
              ))}
              <TableRow className="border-t-2 border-t-foreground/15">
                <TableCell className="font-medium">By status</TableCell>
                <TableCell className="text-right font-mono text-xs text-muted-foreground tabular-nums">
                  {Object.entries(counts.byStatus)
                    .sort((a, b) => b[1] - a[1])
                    .map(
                      ([status, count]) =>
                        `${n(count)} ${(ORG_STATUS_LABELS[status as OrgStatus] ?? status).toLowerCase()}`,
                    )
                    .join(" · ")}
                </TableCell>
              </TableRow>
            </TableBody>
          </Table>
        )}
      </CardContent>
    </Card>
  )
}

function LevelRows({
  level,
  total,
  types,
}: {
  level: string
  total: number
  types: Record<string, number>
}) {
  return (
    <>
      <TableRow className="border-t-2 border-t-foreground/15">
        <TableCell className="font-medium">{levelLabel(level)}</TableCell>
        <TableCell className="text-right font-mono font-semibold tabular-nums">
          {n(total)}
        </TableCell>
      </TableRow>
      {Object.entries(types)
        .sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]))
        .map(([type, count]) => (
          <TableRow key={type} className="border-0">
            <TableCell className="py-1 pl-6 text-muted-foreground">{typeLabel(type)}</TableCell>
            <TableCell className="py-1 text-right font-mono text-muted-foreground tabular-nums">
              {n(count)}
            </TableCell>
          </TableRow>
        ))}
    </>
  )
}

function CollegesCard({
  lines,
  withoutCollege,
  loading,
  selected,
  onSelect,
}: {
  lines: ReturnType<typeof collegeLines>
  withoutCollege: number
  loading: boolean
  selected?: string
  onSelect: (key: string | undefined) => void
}) {
  const cell = (count: number) => (
    <TableCell className={cn("text-right font-mono tabular-nums", count === 0 && "text-faint")}>
      {count === 0 ? "—" : n(count)}
    </TableCell>
  )
  return (
    <Card>
      <CardHeader>
        <CardTitle>Colleges</CardTitle>
        <CardDescription>
          College-level societies per college (a club shared by two colleges counts at both). Choose
          a college to see its coverage below; choose it again to clear.
          {withoutCollege > 0
            ? ` ${n(withoutCollege)} college-level societies have no college yet.`
            : ""}
        </CardDescription>
      </CardHeader>
      <CardContent>
        {loading ? (
          <Skeleton className="h-48 rounded-lg" />
        ) : (
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>College</TableHead>
                <TableHead className="text-right">JCR</TableHead>
                <TableHead className="text-right">MCR</TableHead>
                <TableHead className="text-right">Boat club</TableHead>
                <TableHead className="text-right">Drama</TableHead>
                <TableHead className="text-right">Other</TableHead>
                <TableHead className="text-right">Known</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {lines.map((line) => (
                <TableRow
                  key={line.key}
                  data-state={selected === line.key ? "selected" : undefined}
                >
                  <TableCell>
                    <button
                      type="button"
                      className="min-h-9 text-left text-brand-text underline-offset-4 hover:underline"
                      aria-pressed={selected === line.key}
                      onClick={() => onSelect(selected === line.key ? undefined : line.key)}
                    >
                      {line.name}
                    </button>
                  </TableCell>
                  {cell(line.jcr)}
                  {cell(line.mcr)}
                  {cell(line.boatClub)}
                  {cell(line.theatre)}
                  {cell(line.other)}
                  <TableCell className="text-right font-mono tabular-nums">
                    {line.total ? percent(line.share) : "—"}
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        )}
      </CardContent>
    </Card>
  )
}

function ItemsCard({
  summaries,
  focus,
  onFocus,
}: {
  summaries: ItemSummary[] | undefined
  focus: CoverageItemId | null
  onFocus: (id: CoverageItemId | null) => void
}) {
  const byId = new Map(summaries?.map((s) => [s.id, s]))
  return (
    <Card>
      <CardHeader>
        <CardTitle>Item by item</CardTitle>
        <CardDescription>
          For each item a student thinking of joining might want, how many of the societies in view
          we can answer for. “Confirmed none” is known (a society with no Instagram has no gap);
          “searched, not found” is not: a page that does not list it is not proof there is none.
          Fields removed at a society's request are counted apart. Choose an item to list the
          societies it is open for.
        </CardDescription>
        <Legend />
      </CardHeader>
      <CardContent className="overflow-x-auto">
        {!summaries ? (
          <Skeleton className="h-96 rounded-lg" />
        ) : (
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Item</TableHead>
                <TableHead className="w-1/5">States</TableHead>
                <TableHead className="text-right">Known</TableHead>
                {COLUMNS.map(({ state, short }) => (
                  <TableHead key={state} className="text-right">
                    {short}
                  </TableHead>
                ))}
                <TableHead className="text-right">Removed</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {COVERAGE_GROUPS.map((group) => {
                const items = COVERAGE_ITEMS.filter((item) => item.group === group)
                  .map((item) => byId.get(item.id))
                  .filter((s): s is ItemSummary => s !== undefined && s.applicable > 0)
                if (items.length === 0) return null
                return (
                  <GroupRows key={group} label={COVERAGE_GROUP_LABELS[group]}>
                    {items.map((summary) => (
                      <TableRow
                        key={summary.id}
                        data-state={focus === summary.id ? "selected" : undefined}
                      >
                        <TableCell>
                          <button
                            type="button"
                            className="min-h-9 text-left text-brand-text underline-offset-4 hover:underline"
                            aria-pressed={focus === summary.id}
                            onClick={() => onFocus(focus === summary.id ? null : summary.id)}
                          >
                            {itemLabel(summary.id)}
                          </button>
                        </TableCell>
                        <TableCell>
                          <StateBar summary={summary} />
                        </TableCell>
                        <TableCell className="text-right font-mono font-semibold tabular-nums">
                          {percent(summary.share)}
                        </TableCell>
                        {[...COLUMNS.map((column) => column.state), "withheld" as const].map(
                          (state) => (
                            <TableCell
                              key={state}
                              className={cn(
                                "text-right font-mono tabular-nums",
                                summary.counts[state] === 0 && "text-faint",
                              )}
                            >
                              {n(summary.counts[state])}
                            </TableCell>
                          ),
                        )}
                      </TableRow>
                    ))}
                  </GroupRows>
                )
              })}
            </TableBody>
          </Table>
        )}
      </CardContent>
    </Card>
  )
}

function GroupRows({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <>
      <TableRow className="border-t-2 border-t-foreground/15 hover:bg-transparent">
        <TableCell
          colSpan={COLUMNS.length + 4}
          className="pt-4 text-xs font-medium tracking-wide text-muted-foreground uppercase"
        >
          {label}
        </TableCell>
      </TableRow>
      {children}
    </>
  )
}

const FOCUS_STATES = ["open", "searched", "unchecked", "none", "none_stale", "withheld"] as const

function WorklistCard({
  worklist,
  focus,
  focusState,
  withArchived,
  setWithArchived,
  setFocus,
  setFocusState,
  limit,
  more,
  onPick,
}: {
  worklist: { row: CoverageRow; score: ReturnType<typeof rowScore> }[] | undefined
  focus: CoverageItemId | null
  focusState: FocusState
  withArchived: boolean
  setWithArchived: (value: boolean) => void
  setFocus: (id: CoverageItemId | null) => void
  setFocusState: (state: FocusState) => void
  limit: number
  more: () => void
  onPick: (row: CoverageRow, item: CoverageItemId) => void
}) {
  return (
    <Card>
      <CardHeader>
        <CardTitle>To settle</CardTitle>
        <CardDescription>
          {focus
            ? `Societies whose ${itemLabel(focus).toLowerCase()} is in the chosen state, least covered first.`
            : "Societies with open items, least covered first. Choose an open item to record that the society has none (after checking its own channels), or open a row to see every item."}
        </CardDescription>
        <div className="flex flex-col gap-2 pt-2 sm:flex-row sm:flex-wrap sm:items-center">
          <Select
            value={focus ?? ALL}
            onValueChange={(value) => setFocus(value === ALL ? null : (value as CoverageItemId))}
          >
            <SelectTrigger className="w-full sm:w-56" aria-label="Item">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value={ALL}>Any open item</SelectItem>
              {COVERAGE_ITEMS.map((item) => (
                <SelectItem key={item.id} value={item.id}>
                  {item.label}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
          {focus && (
            <ToggleGroup
              type="single"
              variant="outline"
              size="sm"
              className="w-full flex-wrap sm:w-fit"
              value={focusState}
              onValueChange={(value) => value && setFocusState(value as FocusState)}
              aria-label="Which state"
            >
              {FOCUS_STATES.map((state) => (
                <ToggleGroupItem key={state} value={state}>
                  {state === "open" ? "All open" : COVERAGE_STATE_LABELS[state]}
                </ToggleGroupItem>
              ))}
            </ToggleGroup>
          )}
          <div className="flex min-h-9 items-center gap-2">
            <Checkbox
              id="coverage-archived"
              checked={withArchived}
              onCheckedChange={(value) => setWithArchived(value === true)}
            />
            <Label htmlFor="coverage-archived" className="font-normal">
              Include archived and quiet Camdram groups
            </Label>
          </div>
        </div>
      </CardHeader>
      <CardContent className="overflow-x-auto">
        {!worklist ? (
          <Skeleton className="h-64 rounded-lg" />
        ) : worklist.length === 0 ? (
          <Empty className="border">
            <EmptyHeader>
              <EmptyMedia variant="icon">
                <SearchCheckIcon />
              </EmptyMedia>
              <EmptyTitle>Nothing to settle here</EmptyTitle>
              <EmptyDescription>
                No society in view has this item in that state. Widen the choice to see the rest.
              </EmptyDescription>
            </EmptyHeader>
            {focus && (
              <EmptyContent>
                <Button variant="outline" onClick={() => setFocus(null)}>
                  Show every open item
                </Button>
              </EmptyContent>
            )}
          </Empty>
        ) : (
          <>
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Society</TableHead>
                  <TableHead className="text-right">Known</TableHead>
                  <TableHead>Open items (choose one to record “none”)</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {worklist.slice(0, limit).map(({ row, score }) => (
                  <WorklistRow
                    key={row.key}
                    row={row}
                    share={score.share}
                    focus={focus}
                    onPick={onPick}
                  />
                ))}
              </TableBody>
            </Table>
            {worklist.length > limit && (
              <div className="flex justify-center pt-4">
                <Button variant="outline" onClick={more}>
                  Show more ({n(worklist.length - limit)} left)
                </Button>
              </div>
            )}
          </>
        )}
      </CardContent>
    </Card>
  )
}

function ItemChip({
  row,
  id,
  onPick,
}: {
  row: CoverageRow
  id: CoverageItemId
  onPick: (row: CoverageRow, item: CoverageItemId) => void
}) {
  const state = row.items[id] ?? "unchecked"
  const pickable = CONFIRMABLE_ITEMS.has(id) && (OPEN_STATES.has(state) || state === "none")
  if (!pickable) {
    return (
      <Badge
        variant={state === "confirmed" ? "secondary" : "outline"}
        className="h-9 text-muted-foreground"
      >
        {stateLabel(row, id)}
      </Badge>
    )
  }
  return (
    <Button size="sm" variant="outline" className="h-9" onClick={() => onPick(row, id)}>
      {state === "none" && <CircleSlashIcon />}
      {stateLabel(row, id)}
    </Button>
  )
}

function WorklistRow({
  row,
  share,
  focus,
  onPick,
}: {
  row: CoverageRow
  share: number
  focus: CoverageItemId | null
  onPick: (row: CoverageRow, item: CoverageItemId) => void
}) {
  const [expanded, setExpanded] = useState(false)
  const shown: CoverageItemId[] = expanded
    ? COVERAGE_ITEM_IDS.filter((id) => row.items[id] !== "not_applicable")
    : focus
      ? [focus]
      : openItems(row)
  return (
    <TableRow>
      <TableCell className="min-w-48 align-top">
        <div className="flex flex-col gap-0.5">
          <Link
            href={`/dashboard/organisations?org=${encodeURIComponent(row.key)}`}
            className="font-medium text-brand-text underline-offset-4 hover:underline"
          >
            {row.name}
          </Link>
          <span className="text-xs text-muted-foreground">
            {[row.level && levelLabel(row.level), row.orgType && typeLabel(row.orgType)]
              .filter(Boolean)
              .join(" · ") || "No level or type yet"}
          </span>
          <Button
            variant="ghost"
            size="sm"
            className="h-9 w-fit px-2"
            aria-expanded={expanded}
            onClick={() => setExpanded((value) => !value)}
          >
            {expanded ? <ChevronUpIcon /> : <ChevronDownIcon />}
            {expanded ? "Open items only" : "Every item"}
          </Button>
        </div>
      </TableCell>
      <TableCell className="text-right align-top font-mono tabular-nums">
        {percent(share)}
      </TableCell>
      <TableCell className="align-top">
        <div className="flex flex-wrap gap-2">
          {row.contradicted.map((id) => (
            <Button
              key={`c-${id}`}
              size="sm"
              variant="destructive"
              className="h-9"
              onClick={() => onPick(row, id as CoverageItemId)}
              title="An absence was recorded, but a value has since been found"
            >
              <TriangleAlertIcon /> {itemLabel(id)}: value found
            </Button>
          ))}
          {shown.map((id) => (
            <ItemChip key={id} row={row} id={id} onPick={onPick} />
          ))}
        </div>
      </TableCell>
    </TableRow>
  )
}

/** Every recorded absence in view, with how we know: stale ones first. */
function AbsencesCard({
  rows,
  onPick,
}: {
  rows: CoverageRow[] | undefined
  onPick: (row: CoverageRow, item: CoverageItemId) => void
}) {
  const today = todayIso()
  const records = useMemo(
    () =>
      (rows ?? [])
        .flatMap((row) => row.confirmations.map((record) => ({ row, record })))
        .sort(
          (a, b) =>
            Number(b.record.reviewAfter < today) - Number(a.record.reviewAfter < today) ||
            a.row.name.localeCompare(b.row.name) ||
            a.record.item.localeCompare(b.record.item),
        ),
    [rows, today],
  )
  return (
    <Card>
      <CardHeader>
        <CardTitle>Recorded absences</CardTitle>
        <CardDescription>
          What we confirmed a society does not have, and how we know. Each is good until the
          handover (30 June) after it was recorded; past that it asks to be checked again.
        </CardDescription>
      </CardHeader>
      <CardContent className="overflow-x-auto">
        {!rows ? (
          <Skeleton className="h-32 rounded-lg" />
        ) : records.length === 0 ? (
          <p className="text-sm text-muted-foreground">
            None recorded yet for the societies in view. Choose an open item under “To settle” to
            record one.
          </p>
        ) : (
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Society</TableHead>
                <TableHead>Item</TableHead>
                <TableHead>How we know</TableHead>
                <TableHead>Good until</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {records.map(({ row, record }) => {
                const stale = record.reviewAfter < today
                const contradicted = row.contradicted.includes(record.item)
                return (
                  <TableRow key={`${row.key}:${record.item}`}>
                    <TableCell className="font-medium">{row.name}</TableCell>
                    <TableCell>
                      <button
                        type="button"
                        className="min-h-9 text-left text-brand-text underline-offset-4 hover:underline"
                        onClick={() => onPick(row, record.item as CoverageItemId)}
                      >
                        {itemLabel(record.item)}
                      </button>
                    </TableCell>
                    <TableCell className="max-w-md text-sm">
                      <span className="text-muted-foreground">
                        {record.method === "owner_submitted" ? "The society told us" : "Checked"}
                        {record.note ? `: ${record.note}` : ""}
                      </span>
                      {record.evidenceUrl && (
                        <a
                          href={record.evidenceUrl}
                          target="_blank"
                          rel="noreferrer"
                          className="ml-2 inline-flex items-center gap-1 text-brand-text underline-offset-4 hover:underline"
                        >
                          evidence <ExternalLinkIcon className="size-3" />
                        </a>
                      )}
                    </TableCell>
                    <TableCell className="font-mono text-xs tabular-nums">
                      {record.reviewAfter}
                      {contradicted ? (
                        <Badge variant="destructive" className="ml-2">
                          <TriangleAlertIcon /> value found
                        </Badge>
                      ) : stale ? (
                        <Badge variant="outline" className="ml-2">
                          <RotateCcwIcon /> recheck
                        </Badge>
                      ) : null}
                    </TableCell>
                  </TableRow>
                )
              })}
            </TableBody>
          </Table>
        )}
      </CardContent>
    </Card>
  )
}

function ConfirmDialog({ pending, onClose }: { pending: Pending | null; onClose: () => void }) {
  const { confirmNone, clearConfirmation } = useCoverageMutations()
  const existing = pending?.row.confirmations.find((c) => c.item === pending.item)
  const [note, setNote] = useState("")
  const [evidenceUrl, setEvidenceUrl] = useState("")
  const [owner, setOwner] = useState(false)
  const [busy, setBusy] = useState(false)
  const [lastKey, setLastKey] = useState<string | null>(null)

  // Fill the form from the record when a different chip opens the dialog
  // (state adjusted during render, React's pattern for resetting on a prop).
  const key = pending ? `${pending.row.key}:${pending.item}` : null
  if (key !== lastKey) {
    setLastKey(key)
    setNote(existing?.note ?? "")
    setEvidenceUrl(existing?.evidenceUrl ?? "")
    setOwner(existing?.method === "owner_submitted")
  }

  if (!pending) return null
  const label = itemLabel(pending.item)
  const save = async () => {
    setBusy(true)
    const done = await runWithToast(
      confirmNone({
        orgKey: pending.row.key,
        item: pending.item,
        method: owner ? "owner_submitted" : "manual",
        note,
        evidenceUrl,
      }),
      `Recorded: ${pending.row.name} has no ${label.toLowerCase()}`,
    )
    setBusy(false)
    if (done !== undefined) onClose()
  }
  const withdraw = async () => {
    setBusy(true)
    const done = await runWithToast(
      clearConfirmation({ orgKey: pending.row.key, item: pending.item }),
      "Record withdrawn",
    )
    setBusy(false)
    if (done !== undefined) onClose()
  }
  const contradicted = pending.row.contradicted.includes(pending.item)

  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>
            {pending.row.name}: no {label.toLowerCase()}
          </DialogTitle>
          <DialogDescription>
            {contradicted
              ? `An absence was recorded, but a ${label.toLowerCase()} has since been found. Withdraw the record unless the value is wrong.`
              : "Record that this society has none, once you have checked its own channels (website, Linktree, socials) or it told you. It counts as known until the next handover (30 June), when it asks to be checked again."}
          </DialogDescription>
        </DialogHeader>
        <div className="flex flex-col gap-4">
          <div className="flex flex-col gap-2">
            <Label htmlFor="coverage-note">How you know (optional)</Label>
            <Textarea
              id="coverage-note"
              value={note}
              maxLength={500}
              onChange={(event) => setNote(event.target.value)}
              placeholder="e.g. Website and Linktree list Facebook only; checked 28 Nov"
            />
            <p className="text-xs text-muted-foreground">No names of people, please.</p>
          </div>
          <div className="flex flex-col gap-2">
            <Label htmlFor="coverage-url">Evidence link (optional)</Label>
            <Input
              id="coverage-url"
              type="url"
              inputMode="url"
              value={evidenceUrl}
              onChange={(event) => setEvidenceUrl(event.target.value)}
              placeholder="https://"
            />
          </div>
          <div className="flex min-h-11 items-center gap-2">
            <Checkbox
              id="coverage-owner"
              checked={owner}
              onCheckedChange={(value) => setOwner(value === true)}
            />
            <Label htmlFor="coverage-owner" className="font-normal">
              The society told us
            </Label>
          </div>
          {existing && (
            <p className="font-mono text-xs text-muted-foreground">
              Recorded {new Date(existing.updatedAt).toLocaleDateString("en-GB")}, good until{" "}
              {existing.reviewAfter}
            </p>
          )}
        </div>
        <DialogFooter className="gap-2">
          {existing && (
            <Button variant="outline" onClick={withdraw} disabled={busy}>
              <RotateCcwIcon /> Withdraw record
            </Button>
          )}
          {!contradicted && (
            <Button onClick={save} disabled={busy}>
              {busy ? <Spinner /> : <CircleSlashIcon />}
              {existing ? "Update record" : "Record none"}
            </Button>
          )}
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
