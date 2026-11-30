import { afterEach, expect, mock, test } from "bun:test"
import { act } from "react"
import { createRoot, type Root } from "react-dom/client"
import type { CoverageRow } from "@/hooks/convex/broker"
import { COVERAGE_ITEM_IDS, type CoverageItems } from "@/lib/broker/society-coverage"

/**
 * The coverage page (`/dashboard/coverage`): the census, the college lines,
 * the item table and recording an absence. The Convex hooks are stand-ins
 * over synthetic rows; the mutation is caught.
 */

function items(overrides: CoverageItems = {}): CoverageItems {
  return {
    ...Object.fromEntries(COVERAGE_ITEM_IDS.map((id) => [id, "unchecked"])),
    "sport.sport": "not_applicable",
    "sport.blueStatus": "not_applicable",
    "sport.genderCategories": "not_applicable",
    collegeKeys: "not_applicable",
    ...overrides,
  }
}

function coverageRow(overrides: Partial<CoverageRow>): CoverageRow {
  return {
    key: "org-chess",
    slug: "chess",
    name: "Chess Club",
    level: "university",
    orgType: "society",
    collegeKeys: [],
    status: "active",
    isCounterpart: false,
    hidden: false,
    quietCamdramOnly: false,
    sporty: false,
    collegeLevel: false,
    items: items({ email: "confirmed", instagram: "searched", website: "confirmed" }),
    reasons: { instagram: "not_listed" },
    contradicted: [],
    confirmations: [],
    ...overrides,
  }
}

const ROWS: CoverageRow[] = [
  coverageRow({}),
  coverageRow({
    key: "org-x-jcr",
    slug: "x-jcr",
    name: "X College JCR",
    level: "college",
    orgType: "jcr",
    collegeLevel: true,
    collegeKeys: ["org-x-college"],
    items: items({ email: "confirmed", instagram: "none", collegeKeys: "confirmed" }),
    confirmations: [
      { item: "instagram", method: "manual", reviewAfter: "2099-06-30", updatedAt: 0 },
    ],
  }),
  coverageRow({ key: "org-x-college", slug: "x-college", name: "X College", isCounterpart: true }),
]

const calls: unknown[] = []
const realBrokerHooks = await import("@/hooks/convex/broker")
mock.module("@/hooks/convex/broker", () => ({
  ...realBrokerHooks,
  useAllCoverageRows: () => ({ rows: ROWS, complete: true }),
  useCoverageMutations: () => ({
    confirmNone: async (args: unknown) => {
      calls.push(args)
      return null
    },
    clearConfirmation: async (args: unknown) => {
      calls.push(args)
      return null
    },
  }),
}))

const { BrokerCoverage } = await import("@/components/organisms/broker-coverage")

let root: Root | undefined

afterEach(async () => {
  await act(async () => root?.unmount())
  root = undefined
  calls.length = 0
  document.body.innerHTML = ""
})

async function mount() {
  const container = document.createElement("div")
  document.body.append(container)
  ;(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true
  root = createRoot(container)
  await act(async () =>
    root?.render(
      <BrokerCoverage
        colleges={[
          {
            key: "org-x-college",
            slug: "x-college",
            name: "X College",
            shortName: "X",
            crest: undefined as never,
          },
          {
            key: "org-y-college",
            slug: "y-college",
            name: "Y College",
            shortName: "Y",
            crest: undefined as never,
          },
        ]}
      />,
    ),
  )
  return container
}

function buttonStarting(container: ParentNode, label: string): HTMLButtonElement {
  const found = [...container.querySelectorAll("button")].find((element) =>
    element.textContent?.trim().startsWith(label),
  )
  if (!found) throw new Error(`No button "${label}"`)
  return found
}

test("the census counts listed societies only, and every college has its line", async () => {
  const container = await mount()
  const text = container.textContent ?? ""
  expect(text).toContain("1 University · 1 college · 0 no level")
  expect(text).toContain("1 of 2 colleges have one")
  expect(buttonStarting(container, "Y College")).toBeTruthy()
})

test("a confirmed absence counts as known; a searched item stays open", async () => {
  const container = await mount()
  const row = buttonStarting(container, "Instagram").closest("tr")
  // One confirmed none (the JCR), one searched (the chess club): 50% known.
  expect(row?.textContent).toContain("50%")
})

test("archived societies are scored nowhere but come back with Include archived", async () => {
  ROWS.push(
    coverageRow({ key: "org-closed", slug: "closed", name: "Closed Society", status: "archived" }),
  )
  try {
    const container = await mount()
    expect(container.textContent).toContain("1 archived (closed) societies are left out")
    expect(container.textContent).not.toContain("Closed Society")
    const box = container.querySelector<HTMLButtonElement>("#coverage-archived")
    if (!box) throw new Error("no archived checkbox")
    await act(async () => box.click())
    expect(container.textContent).toContain("Closed Society")
  } finally {
    ROWS.pop()
  }
})

test("an open chip records an absence with its note", async () => {
  const container = await mount()
  await act(async () => buttonStarting(container, "Instagram · searched").click())
  const dialog = document.querySelector('[role="dialog"]')
  expect(dialog?.textContent).toContain("Chess Club: no instagram")
  const note = document.querySelector<HTMLTextAreaElement>("#coverage-note")
  if (!note) throw new Error("no note field")
  await act(async () => {
    const setter = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, "value")?.set
    setter?.call(note, "Linktree lists Facebook only")
    note.dispatchEvent(new Event("input", { bubbles: true }))
  })
  await act(async () => buttonStarting(document.body, "Record none").click())
  expect(calls).toEqual([
    {
      orgKey: "org-chess",
      item: "instagram",
      method: "manual",
      note: "Linktree lists Facebook only",
      evidenceUrl: "",
    },
  ])
})
