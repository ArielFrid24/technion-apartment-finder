// Development only: the swipe deck with hard data instead of the real deck, to see what
// breaks. Open the page with ?data=worst (or empty, or one); the switch at the bottom of the
// deck changes it. The values are the real extremes of the collected listings (December
// 2026): the longest area name, the highest rent, an unknown rent, one room, a 142 minute
// walk, an ad without a photo and one whose photo no longer loads.

import type { Deck, DeckCard, ListingPoint } from './api'

export type Fixture = 'worst' | 'empty' | 'one'
export const FIXTURES: Fixture[] = ['worst', 'empty', 'one']

/** The fixture asked for in the address, in development only. */
export function fixtureName(): Fixture | null {
  if (!import.meta.env.DEV) return null
  const name = new URLSearchParams(window.location.search).get('data')
  return FIXTURES.includes(name as Fixture) ? (name as Fixture) : null
}

const base: Omit<ListingPoint, 'id'> = {
  price: 3000,
  rooms: 3,
  size_sqm: 70,
  property_type: 'apartment',
  rental_type: 'whole',
  location_precision: 'exact',
  quality_flags: [],
  walk_minutes: 12,
  neighborhood: 'נווה שאנן',
  published_at: null,
  image: null,
  deal: null,
}

// Ids far from the real ones, so nothing is confused with a real flat
export const POINTS: ListingPoint[] = [
  {
    ...base,
    id: -1,
    // The longest area name in the data, a five-figure rent and a photo that no longer loads
    price: 18000,
    rooms: 11,
    size_sqm: 470,
    walk_minutes: 142,
    neighborhood: 'שער פלמר, תחנת רכבת השמונה',
    image: 'https://example.invalid/gone.jpg',
    deal: 'expensive',
  },
  {
    ...base,
    id: -2,
    // A rent probably for one roommate, one room, no area, no size, no walk yet
    price: 1000,
    rooms: 1,
    size_sqm: null,
    walk_minutes: null,
    neighborhood: null,
    quality_flags: ['price_per_room_low'],
    deal: 'good_deal',
  },
  {
    ...base,
    id: -3,
    // No rent, no rooms: a "possible" card whose ad leaves both out
    price: null,
    rooms: null,
    neighborhood: 'העיר התחתית, ואדי סאליב',
  },
]

const card: Omit<DeckCard, 'id'> = {
  status: 'match',
  unknown: [],
  score: 0.5,
  rank: 1,
  reasons: [],
  propensity: 0.5,
  exploring: false,
  near_miss: null,
  images: [],
}

const CARDS: DeckCard[] = [
  {
    ...card,
    id: -1,
    // Every tag at once, and the most reasons a card can have
    near_miss: { limit: 'price', by: 1636 },
    exploring: true,
    // The most photos an ad has, none of which load
    images: Array.from({ length: 15 }, (_, i) => `https://example.invalid/${i}.jpg`),
    reasons: [
      {
        aspect: 'features',
        goodness: 1,
        features: ['balcony', 'parking', 'elevator', 'air_conditioning', 'storage', 'pets'],
        area: null,
      },
      { aspect: 'area', goodness: 0.9, features: [], area: 'שער פלמר, תחנת רכבת השמונה' },
      { aspect: 'size', goodness: 0.8, features: [], area: null },
    ],
  },
  {
    ...card,
    id: -2,
    reasons: [{ aspect: 'deal', goodness: 0.9, features: [], area: null }],
  },
  {
    ...card,
    id: -3,
    status: 'possible',
    unknown: ['price', 'rooms', 'feature:balcony', 'feature:parking'],
  },
]

/** The deck a fixture serves in place of /api/deck. */
export function fixtureDeck(fixture: Fixture, swiped: Set<number>): Deck {
  const cards = fixture === 'empty' ? [] : fixture === 'one' ? CARDS.slice(1, 2) : CARDS
  const left = cards.filter((c) => !swiped.has(c.id))
  return {
    policy: 'fixture',
    pool_size: left.length,
    swiped: swiped.size,
    // One swipe learnt from: the count that most often reads wrong ("1 swipes")
    learned_from: fixture === 'one' ? 1 : 0,
    cards: left,
  }
}
