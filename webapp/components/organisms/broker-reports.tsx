"use client"

import { CopyIcon, DownloadIcon, FileTextIcon, UploadIcon } from "lucide-react"
import Link from "next/link"
import { useMemo, useRef, useState } from "react"
import { toast } from "sonner"
import { BrokerPageHeader } from "@/components/molecules/broker-page-header"
import { StatTile } from "@/components/molecules/stat-tile"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog"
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
import { ToggleGroup, ToggleGroupItem } from "@/components/ui/toggle-group"
import {
  type BrokerOrgRow,
  errorMessage,
  useAllBrokerOrgRows,
  useBrokerInteractionMutations,
} from "@/hooks/convex/broker"
import { humanize, todayIso } from "@/lib/broker/format"
import {
  asWebmailRow,
  fieldLabel,
  outreachCsv,
  outreachGroups,
  outreachNotice,
  parseSendLog,
  SEND_LOG_BATCH,
  webmailOutreachCsv,
} from "@/lib/broker/outreach"

type Scope = "address" | "no_address" | "complete"

const STEP = 100

/** The public origin the notices link to: this deployment's own. */
const siteUrl = () => (typeof window === "undefined" ? "" : window.location.origin)

/**
 * The missing-data report and the phase-2 outreach export (PLAN §2.4). The
 * CSV holds one row per listed, non-suppressed organisation with a published
 * role address (never a personal, mailing-list or webmail one): what is
 * missing, and a personalised notice that is also the Art 14 notice. Export
 * only — nothing is sent from here. A second CSV of the same shape holds
 * the societies whose only usable address is webmail, for Joshua to send or
 * not. Once sent, each filled-in CSV comes back through "Import send log",
 * which records each send as an interaction (docs/webapp.md "Sending the
 * Art 14 notice").
 */
export function BrokerReports() {
  const { rows, complete } = useAllBrokerOrgRows()
  const [scope, setScope] = useState<Scope>("address")
  const [limit, setLimit] = useState(STEP)
  const [preview, setPreview] = useState<BrokerOrgRow | null>(null)

  const groups = useMemo(() => {
    if (!rows) return undefined
    const { noAddress, ...rest } = outreachGroups(rows)
    return { ...rest, no_address: noAddress }
  }, [rows])

  const shown = useMemo(
    () =>
      groups?.[scope]
        .slice()
        .sort(
          (a, b) => b.missingFields.length - a.missingFields.length || a.name.localeCompare(b.name),
        ),
    [groups, scope],
  )

  const download = (webmail: boolean) => {
    if (!rows) return
    const csv = (webmail ? webmailOutreachCsv : outreachCsv)(rows, siteUrl())
    const url = URL.createObjectURL(new Blob([csv], { type: "text/csv;charset=utf-8" }))
    const link = document.createElement("a")
    link.href = url
    link.download = `camsocs-outreach${webmail ? "-webmail" : ""}-${todayIso()}.csv`
    link.click()
    URL.revokeObjectURL(url)
    const count = (webmail ? groups?.webmailOnly : groups?.withAddress) ?? 0
    toast.success(`Exported ${count} organisations${webmail ? " (webmail only)" : ""}`)
  }

  return (
    <>
      <BrokerPageHeader
        title="Missing data"
        description="What each listing lacks, and the phase-2 outreach export (also the Art 14 notice). Send by 9 Nov 2026 (one month after the 9 Oct harvest)."
      >
        <SendLogImport />
        <Button variant="outline" onClick={() => download(true)} disabled={!complete}>
          <DownloadIcon />
          {complete ? "Download webmail-only CSV (Art 14)" : "Loading…"}
        </Button>
        <Button onClick={() => download(false)} disabled={!complete}>
          <DownloadIcon />
          {complete ? "Download outreach CSV" : "Loading…"}
        </Button>
      </BrokerPageHeader>

      <div className="grid grid-cols-2 gap-4 lg:grid-cols-4">
        {groups ? (
          <>
            <StatTile
              emphasis
              label="In the export"
              value={groups.withAddress}
              hint="Listed, not suppressed, with an address"
            />
            <StatTile
              label="No outreach address"
              value={groups.no_address.length}
              hint={`Needs the notice another way; ${groups.webmailOnly} have webmail only (second CSV)`}
            />
            <StatTile
              label="Complete listings"
              value={groups.complete.length}
              hint="With an outreach address"
            />
            <StatTile
              label="Left out"
              value={groups.excluded}
              hint="Hidden or suppressed listings are never contacted"
            />
          </>
        ) : (
          ["a", "b", "c", "d"].map((key) => <Skeleton key={key} className="h-24 rounded-xl" />)
        )}
      </div>

      <ToggleGroup
        type="single"
        variant="outline"
        value={scope}
        onValueChange={(value) => {
          if (!value) return
          setScope(value as Scope)
          setLimit(STEP)
        }}
        aria-label="Which organisations"
      >
        <ToggleGroupItem value="address">Missing data, with address</ToggleGroupItem>
        <ToggleGroupItem value="no_address">No outreach address</ToggleGroupItem>
        <ToggleGroupItem value="complete">Complete</ToggleGroupItem>
      </ToggleGroup>

      {shown === undefined ? (
        <Skeleton className="h-96 rounded-xl" />
      ) : shown.length === 0 ? (
        <p className="rounded-xl border border-dashed p-6 text-center text-sm text-muted-foreground">
          Nothing in this group.
        </p>
      ) : (
        <div className="overflow-hidden rounded-xl border">
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Organisation</TableHead>
                <TableHead className="text-right">Missing</TableHead>
                <TableHead className="hidden md:table-cell">Fields</TableHead>
                <TableHead className="hidden lg:table-cell">Address</TableHead>
                <TableHead className="text-right">
                  <span className="sr-only">Notice</span>
                </TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {shown.slice(0, limit).map((row) => (
                <TableRow key={row.key}>
                  <TableCell className="max-w-56 align-top">
                    <Link
                      href={`/dashboard/organisations?org=${row.key}`}
                      className="font-medium underline-offset-4 hover:underline"
                    >
                      {row.name}
                    </Link>
                  </TableCell>
                  <TableCell className="text-right align-top font-mono tabular-nums">
                    {row.missingFields.length}
                  </TableCell>
                  <TableCell className="hidden max-w-md align-top md:table-cell">
                    <div className="flex flex-wrap gap-1">
                      {row.missingFields.slice(0, 6).map((field) => (
                        <Badge key={field} variant="outline">
                          {fieldLabel(field)}
                        </Badge>
                      ))}
                      {row.missingFields.length > 6 && (
                        <Badge variant="ghost">+{row.missingFields.length - 6}</Badge>
                      )}
                    </div>
                  </TableCell>
                  <TableCell className="hidden align-top text-xs lg:table-cell">
                    {row.bestAddress ? (
                      <>
                        <div className="font-mono">{row.bestAddress.email}</div>
                        <div className="text-muted-foreground">
                          {humanize(row.bestAddress.role)}
                        </div>
                      </>
                    ) : row.webmailAddresses.length > 0 ? (
                      <>
                        <div className="font-mono">{row.webmailAddresses[0].email}</div>
                        <div className="text-muted-foreground">webmail only</div>
                      </>
                    ) : (
                      <span className="text-muted-foreground">
                        {row.has.email ? "list only" : "none published"}
                      </span>
                    )}
                  </TableCell>
                  <TableCell className="text-right align-top">
                    <Button variant="ghost" size="sm" onClick={() => setPreview(row)}>
                      <FileTextIcon />
                      Notice
                    </Button>
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
          {shown.length > limit && (
            <div className="flex justify-center border-t p-2">
              <Button variant="ghost" size="sm" onClick={() => setLimit((n) => n + STEP)}>
                Show more ({shown.length - limit} left)
              </Button>
            </div>
          )}
        </div>
      )}

      <Dialog open={preview !== null} onOpenChange={(open) => !open && setPreview(null)}>
        <DialogContent className="sm:max-w-2xl">
          {preview && <NoticePreview row={preview} />}
        </DialogContent>
      </Dialog>
    </>
  )
}

/**
 * Reads a filled-in send log (the export with `sent_on`, and `bounced` where
 * one bounced) and records it in chunks. A file with any bad row records
 * nothing; importing the same log again records nothing new.
 */
function SendLogImport() {
  const { recordSendLog } = useBrokerInteractionMutations()
  const input = useRef<HTMLInputElement>(null)
  const [busy, setBusy] = useState(false)

  const importFile = async (file: File) => {
    const { entries, notSent, errors } = parseSendLog(await file.text())
    if (errors.length > 0) {
      const more = errors.length > 1 ? ` (and ${errors.length - 1} more)` : ""
      toast.error(`${errors[0]}${more}. Nothing was recorded.`)
      return
    }
    if (entries.length === 0) {
      toast.error("No row has a sent_on date, so there is nothing to record")
      return
    }
    setBusy(true)
    const total = { recorded: 0, bounced: 0, unchanged: 0, unknown: 0, offListing: 0 }
    try {
      for (let i = 0; i < entries.length; i += SEND_LOG_BATCH) {
        const result = await recordSendLog({ entries: entries.slice(i, i + SEND_LOG_BATCH) })
        total.recorded += result.recorded
        total.bounced += result.bounced
        total.unchanged += result.unchanged
        total.unknown += result.unknownOrgs.length
        total.offListing += result.offListing.length
      }
      const notes = [
        total.bounced > 0 && `${total.bounced} bounced (follow-ups added)`,
        total.unchanged > 0 && `${total.unchanged} already recorded`,
        notSent > 0 && `${notSent} rows not sent`,
        total.unknown > 0 && `${total.unknown} unknown organisations skipped`,
        total.offListing > 0 && `${total.offListing} to an address the listing no longer shows`,
      ].filter(Boolean)
      toast.success(
        `Recorded ${total.recorded} sends${notes.length > 0 ? `; ${notes.join(", ")}` : ""}`,
      )
    } catch (error) {
      toast.error(`${errorMessage(error)}. ${total.recorded} sends were recorded before it.`)
    } finally {
      setBusy(false)
    }
  }

  return (
    <>
      <input
        ref={input}
        type="file"
        accept=".csv,text/csv"
        className="sr-only"
        tabIndex={-1}
        aria-hidden
        onChange={(event) => {
          const file = event.target.files?.[0]
          event.target.value = ""
          if (file) void importFile(file)
        }}
      />
      <Button variant="outline" disabled={busy} onClick={() => input.current?.click()}>
        {busy ? <Spinner /> : <UploadIcon />}
        Import send log
      </Button>
    </>
  )
}

function NoticePreview({ row }: { row: BrokerOrgRow }) {
  const webmail = asWebmailRow(row)
  const text = outreachNotice(webmail ?? row, siteUrl())
  return (
    <>
      <DialogHeader>
        <DialogTitle>Notice for {row.name}</DialogTitle>
        <DialogDescription>
          {row.bestAddress
            ? `To ${row.bestAddress.email} (${humanize(row.bestAddress.role).toLowerCase()}). Send it yourself; nothing is sent from here.`
            : webmail?.bestAddress
              ? `Webmail only: in the webmail-only CSV, to ${webmail.bestAddress.email}, if you choose to send it. Nothing is sent from here.`
              : "No outreach address: this listing is not in the export. Send the notice another way and add an interaction for it."}
        </DialogDescription>
      </DialogHeader>
      <pre className="max-h-96 overflow-auto rounded-lg border bg-muted/40 p-4 font-sans text-sm whitespace-pre-wrap">
        {text}
      </pre>
      <div>
        <Button
          variant="outline"
          onClick={async () => {
            try {
              await navigator.clipboard.writeText(text)
              toast.success("Copied")
            } catch {
              toast.error("Copy failed; select the text instead")
            }
          }}
        >
          <CopyIcon />
          Copy text
        </Button>
      </div>
    </>
  )
}
