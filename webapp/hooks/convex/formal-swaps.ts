// Hooks for the verified @cam.ac.uk formal guest & swap board (/formals/swaps,
// ENG-356, convex/formalSwaps.ts). Client-only after sign-in so the page shell
// stays static and anonymous.
import { useConvexAuth, useMutation, useQuery } from "convex/react"
import type { FunctionReturnType } from "convex/server"
import { api } from "@/convex/_generated/api"

export type FormalSwapsResult = NonNullable<FunctionReturnType<typeof api.formalSwaps.list>>
export type FormalSwapListing = FormalSwapsResult["listings"][number]

function useSignedIn<Args>(args: Args | "skip"): Args | "skip" {
  const { isAuthenticated } = useConvexAuth()
  return isAuthenticated ? args : "skip"
}

export function useFormalSwaps(filters: { collegeKey?: string; kind?: "hosting" | "seeking" }) {
  return useQuery(api.formalSwaps.list, useSignedIn(filters))
}

export function useCreateFormalSwap() {
  return useMutation(api.formalSwaps.create)
}

export function useCloseFormalSwap() {
  return useMutation(api.formalSwaps.close)
}

export function useRequestFormalSpot() {
  return useMutation(api.formalSwaps.requestSpot)
}

export function useRespondFormalRequest() {
  return useMutation(api.formalSwaps.respondRequest)
}

export function useReportFormalSwap() {
  return useMutation(api.formalSwaps.report)
}
