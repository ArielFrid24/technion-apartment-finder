// The filters of the list, and how a listing is shown under them.

import type { ListingPoint } from './api'

/** What the student narrowed the search to. Empty values mean "any". */
export interface Filters {
  maxPrice: number | null
  rooms: number | null
  /** Whether rooms is the most (true) or the least (false) wanted */
  roomsAtMost: boolean
  maxWalk: number | null
  features: string[]
}

export const NO_FILTERS: Filters = {
  maxPrice: null,
  rooms: null,
  roomsAtMost: false,
  maxWalk: null,
  features: [],
}

export type Sort = 'deal' | 'price' | 'walk' | 'newest'

/** A listing on the map, and whether it fully matches the filters. */
export interface Shown extends ListingPoint {
  /** The ad does not say enough to know whether it matches: the conditions it leaves open */
  unknown?: string[]
}
