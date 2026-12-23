// The filters of the list, and how a listing is shown under them.

import type { ListingPoint } from './api'

/** What the student narrowed the search to. Empty values mean "any". */
export interface Filters {
  minPrice: number | null
  maxPrice: number | null
  minRooms: number | null
  maxRooms: number | null
  maxWalk: number | null
  features: string[]
}

export const NO_FILTERS: Filters = {
  minPrice: null,
  maxPrice: null,
  minRooms: null,
  maxRooms: null,
  maxWalk: null,
  features: [],
}

// The choices the filters offer, for the list and the deck alike
export const PRICES = [1500, 2000, 2500, 3000, 3500, 4000, 4500, 5000, 6000]
export const ROOMS = [1, 1.5, 2, 2.5, 3, 3.5, 4, 4.5, 5]
export const WALKS = [10, 15, 20, 30]

export type Sort = 'deal' | 'price' | 'walk' | 'newest'

/** A listing on the map, and whether it fully matches the filters. */
export interface Shown extends ListingPoint {
  /** The ad does not say enough to know whether it matches: the conditions it leaves open */
  unknown?: string[]
}
