// The shapes of what the backend returns, and the functions that fetch them.

import type { FeatureCollection, MultiPolygon, Point, Polygon } from 'geojson'

/** What the map knows about a listing: enough to draw and label a point. */
export interface ListingPoint {
  id: number
  price: number | null
  rooms: number | null
  size_sqm: number | null
  property_type: string | null
  rental_type: string
  /** "exact" = the building; "street" = only the street is known */
  location_precision: string
  quality_flags: string[]
  /** Minutes on foot to the nearest destination, null until computed */
  walk_minutes: number | null
  neighborhood: string | null
  published_at: string | null
  /** The ad's first photo, if it has one */
  image: string | null
  /** The fair-price model's verdict; null without an estimate */
  deal: 'good_deal' | 'fair' | 'expensive' | null
}

export type ListingPoints = FeatureCollection<Point, ListingPoint>

/** Everything about one listing. A field that is null was not stated in the ad. */
export interface ListingDetail extends ListingPoint {
  floor: number | null
  building_floors: number | null
  property_tax: number | null
  house_committee: number | null
  city: string
  neighborhood: string | null
  street: string | null
  house_number: string | null
  description: string | null
  /** {"parking": true}; a feature that is absent was not stated */
  features: Record<string, boolean>
  entrance_date: string | null
  published_at: string | null
  first_seen_at: string
  last_seen_at: string
  status: string
  advertiser_type: string
  image_urls: string[]
  source: string | null
  source_url: string | null
  /** Nearest first. Empty until walking times have been computed */
  walks: Walk[]
  /** Direct buses that beat walking, fastest first */
  transit: TransitOption[]
  /** Null for flats the price model does not cover */
  price_estimate: PriceEstimate | null
}

/** What a flat like this usually rents for, from the fair-price model. */
export interface PriceEstimate {
  low: number
  mid: number
  high: number
  /** Null when the ad gives no price */
  deal: 'good_deal' | 'fair' | 'expensive' | null
  reasons: PriceReason[]
  model_version: string
}

/** One feature that moves the estimate, and by how much. */
export interface PriceReason {
  feature: string
  value: string | number | null
  effect_pct: number
}

/** A direct bus line from a stop near the listing to a destination. */
export interface TransitOption {
  group_key: string
  agency: string | null
  line: string | null
  stop_name: string
  stop_distance_m: number
  ride_minutes: number
  /** Departures between 07:00 and 09:00 on an ordinary weekday */
  morning_trips: number
  weekday_trips: number
  arrival_stop_name: string
  /** The ride plus a rough walk to the stop */
  total_minutes: number
}

/** The walk from a listing to one destination. */
export interface Walk {
  destination_id: number
  group_key: string
  name_he: string
  name_en: string
  minutes: number
  metres: number
  /** Total metres climbed on the way there, and on the way back */
  climb_m: number | null
  descent_m: number | null
}

/** A place that distances are measured to, such as a campus gate. */
export interface Destination {
  id: number
  group_key: string
  name_he: string
  name_en: string
  lon: number
  lat: number
}

/** One entry of the shared feature vocabulary. */
export interface FeatureName {
  key: string
  label_he: string
  label_en: string
  /** How many active listings state it; the vocabulary comes most stated first */
  listings: number
}

async function getJson<T>(path: string, signal?: AbortSignal): Promise<T> {
  const response = await fetch(path, { signal })
  if (!response.ok) {
    throw new Error(`${path} answered ${response.status}`)
  }
  return response.json() as Promise<T>
}

/** Is the server up, and how fresh is the data. */
export interface Health {
  listings: number
  gone: number
  /** When the latest complete sweep of the site finished; null before the first */
  updated_at: string | null
  /** How many of that run's checks warned */
  checks_warnings: number | null
}

export const fetchHealth = (signal?: AbortSignal) => getJson<Health>('/api/health', signal)

/** The areas reachable on foot from the campus gates, in minutes. */
export type WalkAreas = FeatureCollection<Polygon | MultiPolygon, { minutes: number }>

export const fetchWalkAreas = (signal?: AbortSignal) =>
  getJson<WalkAreas>('/api/walk-areas', signal)

export const fetchListingPoints = (signal?: AbortSignal) =>
  getJson<ListingPoints>('/api/listings', signal)

export const fetchListing = (id: number, signal?: AbortSignal) =>
  getJson<ListingDetail>(`/api/listings/${id}`, signal)

export const fetchDestinations = (signal?: AbortSignal) =>
  getJson<Destination[]>('/api/destinations', signal)

export const fetchFeatureNames = (signal?: AbortSignal) =>
  getJson<FeatureName[]>('/api/features', signal)

/** One turn of a chat with the assistant. */
export interface ChatTurn {
  role: 'user' | 'assistant'
  text: string
  /** The listings an answer showed, so a follow-up can refer to "the second one" */
  listing_ids?: number[]
}

/** A search form as the assistant filled it in; see SearchRequest in the backend. */
export type SearchForm = Record<string, unknown>

/** The assistant's answer to one message. */
export interface AgentAnswer {
  text: string
  /** Listings to show, best first: only ones a search returned, checked by the server */
  listing_ids: number[]
  /** The searches it ran, to show how the request was read */
  search_forms: SearchForm[]
  /** Numbers in the text that no listing data supports */
  unchecked_numbers: string[]
  stopped: string | null
}

/** A refusal with a message for the reader: rate limit, daily budget, or switched off. */
export class AgentUnavailable extends Error {}

export async function askAgent(
  request: { user_id: string; conversation_id: string; messages: ChatTurn[] },
  signal?: AbortSignal,
): Promise<AgentAnswer> {
  const response = await fetch('/api/agent', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(request),
    signal,
  })
  if (response.status === 429 || response.status === 503) {
    // The server says why, in words meant for the reader
    const body = (await response.json().catch(() => ({}))) as { detail?: string }
    throw new AgentUnavailable(body.detail ?? '')
  }
  if (!response.ok) {
    throw new Error(`/api/agent answered ${response.status}`)
  }
  return response.json() as Promise<AgentAnswer>
}

/** The filters as a search form; see SearchRequest in the backend. */
export interface FilterForm {
  price?: { min?: number; max?: number }
  rooms?: { min?: number; max?: number }
  walk?: { max_minutes: number }
  features?: string[]
  limit?: number
}

/** One listing that a search kept. */
export interface Found {
  id: number
  /** match: every condition holds; possible: none fails, but the ad does not say enough */
  status: 'match' | 'possible'
  /** The conditions the ad gives no answer to, such as "feature:pets_allowed" */
  unknown: string[]
}

export interface SearchResult {
  matches: number
  possible: number
  listings: Found[]
}

export async function searchListings(
  form: FilterForm,
  signal?: AbortSignal,
): Promise<SearchResult> {
  const response = await fetch('/api/search', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ ...form, limit: 2000 }),
    signal,
  })
  if (!response.ok) throw new Error(`/api/search answered ${response.status}`)
  return response.json() as Promise<SearchResult>
}

/** Why the deck shows a card: an aspect it does well on, from 0.6 (good) to 1 (best). */
export interface DeckReason {
  aspect: 'price' | 'walk' | 'size' | 'deal' | 'features' | 'area'
  goodness: number
  /** For the features aspect: the features meant */
  features: string[]
  /** For the area aspect: its name */
  area: string | null
}

/** The one must-have a card is just outside, and by how much. */
export interface NearMiss {
  limit: 'price' | 'walk' | 'rooms'
  by: number
}

export interface DeckCard {
  id: number
  status: 'match' | 'possible'
  unknown: string[]
  score: number
  rank: number
  reasons: DeckReason[]
  /** The chance the deck's policy had of picking this card at its turn */
  propensity: number
  /** Shown to learn the person's taste rather than because it is thought best */
  exploring: boolean
  near_miss: NearMiss | null
  /** Every photo of the ad, in its order */
  images: string[]
}

export interface Deck {
  policy: string
  pool_size: number
  swiped: number
  /** The swipes the learning order learnt from */
  learned_from: number
  cards: DeckCard[]
}

/** How much each aspect matters, from 0 (not at all) to 3 (a lot). */
export interface Priorities {
  price: number
  walk: number
  size: number
  deal: number
  features: number
}

export interface DeckRequest {
  must: FilterForm
  priorities: Priorities
  nice_to_have: string[]
  count?: number
  /** Learnt tastes the person said are wrong, by column: they stay where the form put them */
  ignore?: string[]
  /** Areas and streets to see more of, less of or never, in the deck only */
  places?: PlacePreference[]
}

export type PlaceWant = 'more' | 'less' | 'never'

export interface PlacePreference {
  kind: 'area' | 'street'
  name: string
  /** Needed for a street: some street names are in more than one city */
  city?: string | null
  want: PlaceWant
}

/** An area or a street with active flats, for the deck's form to offer. */
export interface AreaOrStreet {
  kind: 'area' | 'street'
  name: string
  city: string
  flats: number
}

/** One thing the swipes say about the person's taste that the form did not. */
export interface Insight {
  /** The taste model's column, such as feature:balcony, area:Neve Shaanan or aspect:walk */
  column: string
  kind: 'feature' | 'area' | 'type' | 'aspect'
  key: string
  direction: 'likes' | 'dislikes' | 'more' | 'less'
  weight: number
  sd: number
  start: number
  kept_with: number
  seen_with: number
  kept_without: number
  seen_without: number
  /** For an aspect: the priority the swipes point to */
  suggested_priority: number | null
}

export interface Learned {
  learned_from: number
  /** How many swipes it takes before anything is said */
  needed: number
  insights: Insight[]
}

export interface ShortlistItem {
  swipe_id: number
  listing_id: number
  note: string | null
  swiped_at: string
  status: string
  gone_at: string | null
  price: number | null
  rooms: number | null
  neighborhood: string | null
  walk_minutes: number | null
  deal: 'good_deal' | 'fair' | 'expensive' | null
  image: string | null
  quality_flags: string[]
  source: string | null
  source_url: string | null
}

async function sendJson<T>(path: string, method: string, body?: unknown): Promise<T> {
  const response = await fetch(path, {
    method,
    headers: body === undefined ? undefined : { 'Content-Type': 'application/json' },
    body: body === undefined ? undefined : JSON.stringify(body),
  })
  if (!response.ok) throw new Error(`${path} answered ${response.status}`)
  return response.json() as Promise<T>
}

export type LeftReason = 'price' | 'location' | 'looks' | 'size' | 'other'

export const fetchDeck = (request: DeckRequest) => sendJson<Deck>('/api/deck', 'POST', request)

export const fetchLearned = (request: DeckRequest) =>
  sendJson<Learned>('/api/deck/learned', 'POST', request)

export const addSwipe = (swipe: {
  listing_id: number
  decision: 'right' | 'left'
  policy: string
  score: number
  deck_rank: number
  pool_size: number
  propensity: number
  near_miss: NearMiss | null
  preferences: DeckRequest
}) => sendJson<{ id: number }>('/api/swipes', 'POST', swipe)

/** Forget every swipe: the deck, the shortlist and the learning start from nothing. */
export const forgetSwipes = () => sendJson<{ deleted: number }>('/api/swipes', 'DELETE')

export const undoSwipe = (id: number) => sendJson<{ ok: boolean }>(`/api/swipes/${id}`, 'DELETE')

export const editSwipe = (
  id: number,
  edit: { decision?: 'right' | 'left'; reason?: LeftReason; note?: string | null },
) => sendJson<{ ok: boolean }>(`/api/swipes/${id}`, 'PATCH', edit)

/** The latest swipe, with how its card was chosen, so it can be undone after a reload. */
export interface LastSwipe {
  id: number
  listing_id: number
  decision: 'right' | 'left'
  policy: string
  score: number | null
  deck_rank: number | null
  pool_size: number | null
  propensity: number | null
  near_miss: NearMiss | null
}

export const fetchLastSwipe = () => getJson<LastSwipe | null>('/api/swipes/last')

export const fetchPlaces = (signal?: AbortSignal) =>
  getJson<AreaOrStreet[]>('/api/deck/places', signal)

export const fetchShortlist = (signal?: AbortSignal) =>
  getJson<ShortlistItem[]>('/api/shortlist', signal)
