// The list's filters run through the real search form. This hook owns all of it: turning the
// filters into a form, waiting a moment after the last change, dropping answers that no longer
// match the filters, and saying when the search failed instead of keeping old results.

import { useEffect, useState } from 'react'
import { searchListings } from './api'
import type { FilterForm, Found } from './api'
import type { Filters } from './filters'

const DEBOUNCE_MS = 250

export type FilteredSearch =
  /** Nothing is filtered: every listing counts */
  | { status: 'off' }
  /** Waiting for the answer; the previous answer, if any, stays on screen meanwhile */
  | { status: 'loading'; found: Map<number, Found> | null }
  | { status: 'ready'; found: Map<number, Found> }
  | { status: 'failed'; retry: () => void }

/** The filters as a search form, or null when nothing is filtered. */
export function toSearchForm(filters: Filters): FilterForm | null {
  const form: FilterForm = {}
  if (filters.minPrice !== null || filters.maxPrice !== null) {
    form.price = { min: filters.minPrice ?? undefined, max: filters.maxPrice ?? undefined }
  }
  if (filters.minRooms !== null || filters.maxRooms !== null) {
    form.rooms = { min: filters.minRooms ?? undefined, max: filters.maxRooms ?? undefined }
  }
  if (filters.maxWalk !== null) form.walk = { max_minutes: filters.maxWalk }
  if (filters.features.length) form.features = filters.features
  return Object.keys(form).length ? form : null
}

/** An answer, and the form it is for: an answer to older filters is never shown as current. */
type Answer = { key: string; found: Map<number, Found> } | { key: string; failed: true }

export function useFilteredSearch(filters: Filters): FilteredSearch {
  const form = toSearchForm(filters)
  const key = form ? JSON.stringify(form) : null
  const [answer, setAnswer] = useState<Answer | null>(null)
  const [attempt, setAttempt] = useState(0)

  useEffect(() => {
    if (!key) return
    const controller = new AbortController()
    const timer = window.setTimeout(() => {
      searchListings(JSON.parse(key) as FilterForm, controller.signal)
        .then((result) =>
          setAnswer({ key, found: new Map(result.listings.map((item) => [item.id, item])) }),
        )
        .catch((e: Error) => {
          if (e.name !== 'AbortError') setAnswer({ key, failed: true })
        })
    }, DEBOUNCE_MS)
    return () => {
      window.clearTimeout(timer)
      controller.abort()
    }
  }, [key, attempt])

  if (!key) return { status: 'off' }
  if (answer?.key !== key) {
    return { status: 'loading', found: answer && 'found' in answer ? answer.found : null }
  }
  if ('failed' in answer) {
    return {
      status: 'failed',
      retry: () => {
        setAnswer(null)
        setAttempt((n) => n + 1)
      },
    }
  }
  return { status: 'ready', found: answer.found }
}
