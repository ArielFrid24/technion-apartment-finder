// The swipe deck: one flat at a time, best match first. Right keeps it on the shortlist,
// left skips it. The order comes from the backend (/api/deck); this panel only shows the
// cards, sends each swipe with what the deck said about the card, and keeps the shortlist.

import { useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import type { PointerEvent as ReactPointerEvent } from 'react'
import { createPortal } from 'react-dom'
import {
  addSwipe,
  editSwipe,
  fetchDeck,
  fetchLastSwipe,
  fetchLearned,
  fetchPlaces,
  fetchShortlist,
  forgetSwipes,
  undoSwipe,
} from './api'
import { FIXTURES, POINTS, fixtureDeck, fixtureName } from './deckFixtures'
import { GoneBadge } from './App'
import DeckProfile from './DeckProfile'
import type { Fixture } from './deckFixtures'
import type {
  AreaOrStreet,
  DeckCard,
  DeckRequest,
  FeatureName,
  Insight,
  Learned as LearnedResult,
  LeftReason,
  ListingPoint,
  ListingPoints,
  NearMiss,
  PlacePreference,
  PlaceWant,
  Priorities,
  ShortlistItem,
} from './api'
import { NO_FILTERS, PRICES, ROOMS, WALKS } from './filters'
import type { Filters } from './filters'
import { featureLabel, formatPrice, openCondition, propertyTypeLabel, sourceName } from './format'
import { COLORS } from './mapStyle'
import { t } from './strings'
import { PerRoomTag, RangeField } from './FilterFields'
import { toSearchForm } from './useFilteredSearch'

const FIRST_FEATURES = 8
const FEATURES_IN_REASON = 3
// Few at a time: the deck is asked again after every swipe, so each swipe counts at once
const BATCH = 5
const LEFT_REASONS: LeftReason[] = ['price', 'location', 'size', 'looks', 'other']
// How far a card must be dragged, in pixels, to count as a swipe; a quick flick counts sooner
const SWIPE_DISTANCE = 110
// A flick: released moving at least this fast (pixels a millisecond) and this far
const FLICK_SPEED = 0.5
const FLICK_DISTANCE = 30
// The card behind, at rest: a little smaller and lower, as if under the top one
const BACK_SCALE = 0.94
const BACK_DROP = 14
// Out: fast at first, then easing off, so the card leaves at the speed it was thrown
const FLING_EASE = 'cubic-bezier(0.2, 0.8, 0.3, 1)'
// Back to the middle after a short drag: quick, settling without overshoot
const SNAP_EASE = 'cubic-bezier(0.2, 0, 0, 1)'
// A press that moves less than this, in pixels, is a tap on the photo, not a drag
const TAP_SLOP = 6

// Development only: a fixture in place of the real deck (?data=worst), which never sends a
// swipe to the server
const FIXTURE = import.meta.env.DEV ? fixtureName() : null
const fixtureSwipes = new Map<number, number>()
const deckApi = FIXTURE
  ? {
      fetchDeck: () => Promise.resolve(fixtureDeck(FIXTURE, new Set(fixtureSwipes.values()))),
      fetchLastSwipe: () => Promise.resolve(null),
      addSwipe: (swipe: Parameters<typeof addSwipe>[0]) => {
        const id = fixtureSwipes.size + 1
        fixtureSwipes.set(id, swipe.listing_id)
        return Promise.resolve({ id })
      },
      undoSwipe: (id: number) => {
        fixtureSwipes.delete(id)
        return Promise.resolve({ ok: true })
      },
      editSwipe: () => Promise.resolve({ ok: true }),
    }
  : { fetchDeck, fetchLastSwipe, addSwipe, undoSwipe, editSwipe }

const reducedMotion = () => window.matchMedia('(prefers-reduced-motion: reduce)').matches
const STORAGE_KEY = 'deck-preferences'

interface Preferences {
  must: Filters
  priorities: Priorities
  niceToHave: string[]
  /** Learnt tastes said to be wrong ("not true"), by the taste model's column */
  ignore?: string[]
  /** Areas and streets to see more of, less of or never */
  places?: PlacePreference[]
}

const DEFAULT_PRIORITIES: Priorities = { price: 2, walk: 2, size: 1, deal: 2, features: 1 }
const ASPECTS = ['price', 'walk', 'deal', 'size', 'features'] as const

/** The preferences saved on this computer, or null the first time. */
function loadPreferences(): Preferences | null {
  try {
    const saved = window.localStorage.getItem(STORAGE_KEY)
    if (!saved) return null
    const preferences = JSON.parse(saved) as Preferences
    return { ...preferences, must: savedFilters(preferences.must) }
  } catch {
    return null
  }
}

/** Filters saved by an older version: rooms was one number, "at least" or "at most". */
function savedFilters(saved: Partial<Filters> & { rooms?: number | null; roomsAtMost?: boolean }) {
  const { rooms, roomsAtMost, ...rest } = saved
  const filters: Filters = { ...NO_FILTERS, ...rest }
  if (rooms != null && filters.minRooms === null && filters.maxRooms === null) {
    if (roomsAtMost) filters.maxRooms = rooms
    else filters.minRooms = rooms
  }
  return filters
}

function toRequest(preferences: Preferences): DeckRequest {
  return {
    must: toSearchForm(preferences.must) ?? {},
    priorities: preferences.priorities,
    nice_to_have: preferences.niceToHave,
    ignore: preferences.ignore ?? [],
    places: preferences.places ?? [],
    count: BATCH,
  }
}

interface Props {
  listings: ListingPoints
  featureNames: FeatureName[]
  /** Whether this tab is the one showing: the keys only work then */
  active: boolean
  onSelect: (id: number) => void
  onHighlight: (ids: number[]) => void
  /** The shortlist changed: a flat was kept, moved, undone or all were forgotten */
  onSavedChange: () => void
  /** Saved flats that left the site since they were last acknowledged */
  newlyGone: number[]
  onGoneSeen: () => void
}

type View = 'setup' | 'deck' | 'learned' | 'shortlist'

export default function DeckPanel({
  listings,
  featureNames,
  active,
  onSelect,
  onHighlight,
  onSavedChange,
  newlyGone,
  onGoneSeen,
}: Props) {
  const [preferences, setPreferences] = useState<Preferences | null>(loadPreferences)
  const [view, setView] = useState<View>(preferences ? 'deck' : 'setup')
  const [shortlistCount, setShortlistCount] = useState<number | null>(null)

  const points = useMemo(() => {
    const map = new Map(
      listings.features.map((feature) => [feature.properties.id, feature.properties]),
    )
    if (FIXTURE) for (const point of POINTS) map.set(point.id, point)
    return map
  }, [listings])
  const label = (key: string) => {
    const feature = featureNames.find((f) => f.key === key)
    return feature ? featureLabel(feature) : key
  }

  useEffect(() => {
    fetchShortlist()
      .then((items) => setShortlistCount(items.length))
      .catch(() => {})
  }, [])

  // Every change to the shortlist changes its count, so the map's hearts follow the count
  useEffect(() => {
    if (shortlistCount !== null) onSavedChange()
  }, [shortlistCount, onSavedChange])

  function keep(next: Preferences) {
    setPreferences(next)
    window.localStorage.setItem(STORAGE_KEY, JSON.stringify(next))
  }

  /** Back to a first visit: no saved preferences and no swipes. */
  async function reset() {
    if (!window.confirm(t.deck.resetConfirm)) return
    try {
      await forgetSwipes()
    } catch {
      window.alert(t.deck.resetFailed)
      return
    }
    window.localStorage.removeItem(STORAGE_KEY)
    setPreferences(null)
    setShortlistCount(0)
    setView('setup')
  }

  function save(next: Preferences) {
    // The setup form knows nothing of corrections: they carry over
    keep({ ...next, ignore: preferences?.ignore ?? [] })
    setView('deck')
  }

  return (
    <div className="deck">
      <div className="deck-bar">
        {view !== 'setup' && (
          <button className="chip" onClick={() => setView('setup')}>
            {t.deck.edit}
          </button>
        )}
        {view === 'learned' || view === 'shortlist' ? (
          <button className="chip" onClick={() => setView('deck')} disabled={!preferences}>
            {t.deck.backToDeck}
          </button>
        ) : (
          preferences && (
            <button className="chip" onClick={() => setView('learned')}>
              {t.deck.learned}
            </button>
          )
        )}
        {view !== 'shortlist' && (
          <button className="chip" onClick={() => setView('shortlist')}>
            {t.deck.shortlist(shortlistCount ?? 0)}
            {newlyGone.length > 0 && <GoneBadge count={newlyGone.length} />}
          </button>
        )}
        {(preferences || (shortlistCount ?? 0) > 0) && (
          <button className="chip deck-reset" onClick={reset}>
            {t.deck.reset}
          </button>
        )}
      </div>
      {view === 'setup' && (
        <Setup
          // After a start over the form empties too
          key={preferences ? 'saved' : 'new'}
          initial={preferences}
          featureNames={featureNames}
          label={label}
          onStart={save}
        />
      )}
      {view === 'deck' && preferences && (
        <Cards
          // A new set of preferences starts a new deck
          key={JSON.stringify(preferences)}
          request={toRequest(preferences)}
          points={points}
          label={label}
          active={active}
          onSelect={onSelect}
          onHighlight={onHighlight}
          onShortlist={(change) => setShortlistCount((n) => (n ?? 0) + change)}
        />
      )}
      {view === 'learned' && preferences && (
        <Learned preferences={preferences} label={label} onChange={keep} />
      )}
      {view === 'shortlist' && (
        <Shortlist
          onSelect={onSelect}
          onCount={setShortlistCount}
          newlyGone={newlyGone}
          onGoneSeen={onGoneSeen}
        />
      )}
      {SHOW_DATA_SWITCH && <DataSwitch />}
    </div>
  )
}

// The switch takes room from the card, so it shows only when the address asks: ?dev or ?data=…
const SHOW_DATA_SWITCH =
  import.meta.env.DEV &&
  (FIXTURE !== null || new URLSearchParams(window.location.search).has('dev'))

/** Development only: which data the deck shows. Each choice reloads with ?data=… */
function DataSwitch() {
  const options: [Fixture | null, string][] = [
    [null, 'Demo data'],
    ...FIXTURES.map((f): [Fixture, string] => [
      f,
      f === 'worst' ? 'Worst case' : f[0].toUpperCase() + f.slice(1),
    ]),
  ]
  return (
    <nav className="dev-data-switch" aria-label="Development data">
      {options.map(([name, text]) => {
        const url = new URL(window.location.href)
        // Keeps the switch on the page after a choice
        url.searchParams.set('dev', '')
        if (name) url.searchParams.set('data', name)
        else url.searchParams.delete('data')
        return (
          <a key={text} href={url.toString()} aria-current={FIXTURE === name ? 'true' : undefined}>
            {text}
          </a>
        )
      })}
    </nav>
  )
}

function Setup({
  initial,
  featureNames,
  label,
  onStart,
}: {
  initial: Preferences | null
  featureNames: FeatureName[]
  label: (key: string) => string
  onStart: (preferences: Preferences) => void
}) {
  const [must, setMust] = useState<Filters>(initial?.must ?? NO_FILTERS)
  const [priorities, setPriorities] = useState<Priorities>(
    initial?.priorities ?? DEFAULT_PRIORITIES,
  )
  const [nice, setNice] = useState<string[]>(initial?.niceToHave ?? [])
  const [allFeatures, setAllFeatures] = useState(false)
  const [places, setPlaces] = useState<PlacePreference[]>(initial?.places ?? [])

  // Every feature some active listing states, from the database, most stated first
  const stated = featureNames.filter((feature) => feature.listings > 0)
  const features = allFeatures
    ? stated
    : stated.filter((f, i) => i < FIRST_FEATURES || nice.includes(f.key))
  const hidden = stated.length - features.length

  const select = (
    name: string,
    value: number | null,
    options: number[],
    text: (n: number) => string,
    onChange: (value: number | null) => void,
  ) => (
    <label className="filter-field">
      <span>{name}</span>
      <select
        value={value ?? ''}
        onChange={(e) => onChange(e.target.value ? Number(e.target.value) : null)}
      >
        <option value="">{t.anyValue}</option>
        {options.map((option) => (
          <option key={option} value={option}>
            {text(option)}
          </option>
        ))}
      </select>
    </label>
  )

  return (
    <form
      className="deck-setup"
      onSubmit={(event) => {
        event.preventDefault()
        onStart({ must, priorities, niceToHave: nice, places })
      }}
    >
      <h2>{t.deck.setupTitle}</h2>
      <p className="deck-help">{t.deck.setupHelp}</p>

      <h3>{t.deck.mustTitle}</h3>
      <div className="filter-row">
        <RangeField
          label={t.filterPrice}
          min={must.minPrice}
          max={must.maxPrice}
          options={PRICES}
          text={formatPrice}
          onChange={(minPrice, maxPrice) => setMust({ ...must, minPrice, maxPrice })}
        />
        <RangeField
          label={t.filterRooms}
          min={must.minRooms}
          max={must.maxRooms}
          options={ROOMS}
          text={String}
          onChange={(minRooms, maxRooms) => setMust({ ...must, minRooms, maxRooms })}
        />
        {select(t.filterWalk, must.maxWalk, WALKS, t.minutesShort, (maxWalk) =>
          setMust({ ...must, maxWalk }),
        )}
      </div>

      <h3>{t.deck.niceTitle}</h3>
      <div className="chips" id="deck-features">
        {features.map(({ key }) => (
          <button
            type="button"
            key={key}
            className={`chip${nice.includes(key) ? ' chip-on' : ''}`}
            aria-pressed={nice.includes(key)}
            onClick={() =>
              setNice(nice.includes(key) ? nice.filter((k) => k !== key) : [...nice, key])
            }
          >
            {label(key)}
          </button>
        ))}
        {(hidden > 0 || allFeatures) && (
          <button
            type="button"
            className="chip chip-more"
            aria-expanded={allFeatures}
            aria-controls="deck-features"
            onClick={() => setAllFeatures(!allFeatures)}
          >
            {allFeatures ? t.fewerFeatures : t.moreFeatures(hidden)}
          </button>
        )}
      </div>

      <h3>{t.deck.placesTitle}</h3>
      <PlacePicker places={places} onChange={setPlaces} />

      <h3>{t.deck.prioritiesTitle}</h3>
      <div className="deck-priorities">
        {ASPECTS.map((aspect) => (
          <fieldset key={aspect} className="deck-priority">
            <legend>{t.deck.aspects[aspect]}</legend>
            <div className="deck-levels">
              {t.deck.levels.map((level, value) => (
                <button
                  type="button"
                  key={level}
                  className={`deck-level${priorities[aspect] === value ? ' deck-level-on' : ''}`}
                  aria-pressed={priorities[aspect] === value}
                  onClick={() => setPriorities({ ...priorities, [aspect]: value })}
                >
                  {level}
                </button>
              ))}
            </div>
          </fieldset>
        ))}
      </div>

      <button type="submit" className="deck-start">
        {t.deck.start}
      </button>
    </form>
  )
}

const WANTS: PlaceWant[] = ['more', 'less', 'never']

const placeLabel = (place: { kind: 'area' | 'street'; name: string; city?: string | null }) =>
  t.deck.placeName(place.kind, place.name, place.city ?? null)

/** Areas and streets to see more of, less of or never: pick how, then type and choose one. */
function PlacePicker({
  places,
  onChange,
}: {
  places: PlacePreference[]
  onChange: (places: PlacePreference[]) => void
}) {
  const [options, setOptions] = useState<AreaOrStreet[] | null>(null)
  const [failed, setFailed] = useState(false)
  const [want, setWant] = useState<PlaceWant>('more')
  const [typed, setTyped] = useState('')

  useEffect(() => {
    const controller = new AbortController()
    fetchPlaces(controller.signal)
      .then(setOptions)
      .catch((e: Error) => e.name !== 'AbortError' && setFailed(true))
    return () => controller.abort()
  }, [])

  const byLabel = useMemo(
    () => new Map((options ?? []).map((option) => [placeLabel(option), option])),
    [options],
  )

  function add(text: string) {
    const option = byLabel.get(text.trim())
    if (!option) return
    const label = placeLabel(option)
    onChange([
      ...places.filter((place) => placeLabel(place) !== label),
      {
        kind: option.kind,
        name: option.name,
        city: option.kind === 'street' ? option.city : null,
        want,
      },
    ])
    setTyped('')
  }

  if (failed) return <p className="deck-help">{t.deck.placesFailed}</p>
  return (
    <>
      <p className="deck-help">{t.deck.placesHelp}</p>
      <fieldset className="deck-priority deck-places-want">
        <legend>{t.deck.placeWant}</legend>
        <div className="deck-levels deck-wants">
          {WANTS.map((value) => (
            <button
              type="button"
              key={value}
              className={`deck-level${want === value ? ' deck-level-on' : ''}`}
              aria-pressed={want === value}
              onClick={() => setWant(value)}
            >
              {t.deck.wants[value]}
            </button>
          ))}
        </div>
      </fieldset>
      <label className="filter-field deck-place-field">
        <span>{t.deck.placeInput}</span>
        <input
          list="deck-place-options"
          value={typed}
          placeholder={t.deck.placePlaceholder}
          disabled={!options}
          onChange={(event) => {
            setTyped(event.target.value)
            // Choosing from the list adds the place at once
            if (byLabel.has(event.target.value.trim())) add(event.target.value)
          }}
          onKeyDown={(event) => {
            if (event.key !== 'Enter') return
            event.preventDefault()
            add(typed)
          }}
        />
      </label>
      <datalist id="deck-place-options">
        {(options ?? []).map((option) => (
          <option key={`${option.kind}:${option.city}:${option.name}`} value={placeLabel(option)}>
            {t.deck.placeKind(option.kind, option.flats)}
          </option>
        ))}
      </datalist>
      {places.length > 0 && (
        <ul className="chips deck-places">
          {places.map((place) => {
            const text = `${t.deck.wants[place.want]} · ${placeLabel(place)}`
            return (
              <li key={placeLabel(place)}>
                <button
                  type="button"
                  className={`chip deck-place deck-place-${place.want}`}
                  aria-label={t.deck.placeRemove(text)}
                  onClick={() =>
                    onChange(places.filter((other) => placeLabel(other) !== placeLabel(place)))
                  }
                >
                  {text} <span aria-hidden="true">×</span>
                </button>
              </li>
            )
          })}
        </ul>
      )}
    </>
  )
}

type Load = { status: 'loading' } | { status: 'failed' } | { status: 'ready'; pool: number }

function Cards({
  request,
  points,
  label,
  active,
  onSelect,
  onHighlight,
  onShortlist,
}: {
  request: DeckRequest
  points: Map<number, ListingPoint>
  label: (key: string) => string
  active: boolean
  onSelect: (id: number) => void
  onHighlight: (ids: number[]) => void
  onShortlist: (change: number) => void
}) {
  const [cards, setCards] = useState<DeckCard[]>([])
  const [policy, setPolicy] = useState('')
  const [load, setLoad] = useState<Load>({ status: 'loading' })
  const [attempt, setAttempt] = useState(0)
  // The swipes of this session, newest last, so they can be undone in turn
  const [done, setDone] = useState<{ swipeId: number; card: DeckCard; right: boolean }[]>([])
  const [error, setError] = useState<string | null>(null)
  const [learnedFrom, setLearnedFrom] = useState(0)
  // The left swipe just made, to ask why (optional)
  const [askWhy, setAskWhy] = useState<number | null>(null)
  // What a screen reader is told after each swipe or undo, naming the flat; the region is
  // always on the page, so every change is read
  const [announcement, setAnnouncement] = useState('')
  const whyRef = useRef<HTMLDivElement>(null)
  const busy = useRef(false)
  // Swiped in this session: a fresh deck that was asked for before a swipe was saved may
  // still hold it
  const swipedHere = useRef(new Set<number>())

  // The latest swipe from before this page was opened can still be undone
  useEffect(() => {
    deckApi
      .fetchLastSwipe()
      .then((last) => {
        if (!last) return
        const card: DeckCard = {
          id: last.listing_id,
          status: 'match',
          unknown: [],
          score: last.score ?? 0,
          rank: last.deck_rank ?? 0,
          reasons: [],
          propensity: last.propensity ?? 1,
          exploring: false,
          // Not kept with the swipe: an undone card shows the ad's first photo
          images: [],
          near_miss: last.near_miss,
        }
        swipedHere.current.add(card.id)
        setDone((list) =>
          list.length ? list : [{ swipeId: last.id, card, right: last.decision === 'right' }],
        )
      })
      .catch(() => {})
  }, [])

  /** A fresh deck after a swipe, keeping the card on screen where it is. */
  function refresh() {
    deckApi
      .fetchDeck(request)
      .then((deck) => {
        setLearnedFrom(deck.learned_from)
        setCards((list) => {
          const head = list[0]
          // The backend cannot see the card on screen: a near miss showing already is the
          // one for now, so the deck's next near miss waits until it has been swiped
          const rest = deck.cards.filter(
            (c) =>
              c.id !== head?.id &&
              !swipedHere.current.has(c.id) &&
              !(head?.near_miss && c.near_miss),
          )
          return head ? [head, ...rest] : rest
        })
        setLoad({ status: 'ready', pool: deck.pool_size })
      })
      // The cards already queued are still good; the next swipe asks again
      .catch(() => {})
  }

  const needMore = load.status === 'ready' && cards.length === 0 && load.pool > 0
  useEffect(() => {
    if (load.status === 'ready' && !needMore) return
    let current = true
    deckApi
      .fetchDeck(request)
      .then((deck) => {
        if (!current) return
        setCards(deck.cards.filter((c) => !swipedHere.current.has(c.id)))
        setPolicy(deck.policy)
        setLearnedFrom(deck.learned_from)
        setLoad({ status: 'ready', pool: deck.cards.length ? deck.pool_size : 0 })
      })
      .catch(() => current && setLoad({ status: 'failed' }))
    return () => {
      current = false
    }
    // The request is fixed for this deck: a new one remounts the component
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [attempt, needMore])

  const card = cards[0]
  const point = card ? points.get(card.id) : undefined
  // Which photo of the top card is showing; a new card starts at its first
  const [photoAt, setPhotoAt] = useState({ id: 0, index: 0 })
  const images = useMemo(() => {
    if (card?.images.length) return card.images
    return point?.image ? [point.image] : []
  }, [card, point])
  const photo = card && photoAt.id === card.id ? photoAt.index : 0

  /** Go to the next photo (+1) or back (-1), stopping at either end. */
  function stepPhoto(by: 1 | -1) {
    if (!card || flying.current) return
    const index = Math.max(0, Math.min(images.length - 1, photo + by))
    if (index === photo) return
    setPhotoAt({ id: card.id, index })
    setAnnouncement(t.photoCount(index + 1, images.length))
  }

  // The photo after the one showing is fetched ahead, so a tap shows it at once
  useEffect(() => {
    const ahead = images[photo + 1]
    if (!ahead) return
    const img = new Image()
    img.referrerPolicy = 'no-referrer'
    img.src = ahead
  }, [images, photo])

  useEffect(() => {
    if (active && card) onHighlight([card.id])
  }, [active, card, onHighlight])

  function decide(decision: 'right' | 'left') {
    if (!card || busy.current || load.status !== 'ready') return
    busy.current = true
    setError(null)
    setAskWhy(null)
    swipedHere.current.add(card.id)
    const pool = load.pool
    setCards(cards.slice(1))
    setLoad({ status: 'ready', pool: pool - 1 })
    deckApi
      .addSwipe({
        listing_id: card.id,
        decision,
        policy,
        score: card.score,
        deck_rank: card.rank,
        pool_size: pool,
        propensity: card.propensity,
        near_miss: card.near_miss,
        preferences: request,
      })
      .then(({ id }) => {
        setDone((list) => [...list, { swipeId: id, card, right: decision === 'right' }])
        setAnnouncement(
          (decision === 'right' ? t.deck.announceKept : t.deck.announceSkipped)(describe(card.id)),
        )
        if (decision === 'right') onShortlist(1)
        else setAskWhy(id)
        refresh()
      })
      .catch(() => {
        // Not saved: the card comes back, so nothing is lost silently
        swipedHere.current.delete(card.id)
        setCards((list) => [card, ...list])
        setLoad({ status: 'ready', pool })
        setError(t.deck.saveFailed)
      })
      .finally(() => {
        busy.current = false
      })
  }

  function undo() {
    const last = done.at(-1)
    // Not while a card is flying off: its swipe is recorded when it lands
    if (!last || busy.current || flying.current || load.status !== 'ready') return
    busy.current = true
    setError(null)
    setAskWhy(null)
    deckApi
      .undoSwipe(last.swipeId)
      .then(() => {
        swipedHere.current.delete(last.card.id)
        entering.current = last.right ? 'right' : 'left'
        setAnnouncement(t.deck.announceUndone(describe(last.card.id)))
        setDone((list) => list.slice(0, -1))
        setCards((list) => [last.card, ...list])
        setLoad((state) => (state.status === 'ready' ? { ...state, pool: state.pool + 1 } : state))
        if (last.right) onShortlist(-1)
      })
      .catch(() => setError(t.deck.saveFailed))
      .finally(() => {
        busy.current = false
      })
  }

  function giveReason(swipeId: number, reason: LeftReason) {
    setAskWhy(null)
    deckApi
      .editSwipe(swipeId, { reason })
      .then(refresh)
      .catch(() => setError(t.deck.saveFailed))
  }

  /** A flat in a few words for an announcement: its rent and area. */
  function describe(id: number): string {
    const p = points.get(id)
    if (!p) return ''
    return [p.price != null ? formatPrice(p.price) : null, p.neighborhood]
      .filter(Boolean)
      .join(', ')
  }

  // The chips asking why appear under the card; on a short screen they may be out of view
  useEffect(() => {
    if (askWhy !== null) {
      whyRef.current?.scrollIntoView({
        block: 'nearest',
        behavior: reducedMotion() ? 'auto' : 'smooth',
      })
    }
  }, [askWhy])

  // The top card opened into its whole profile; a new card closes it
  const [profileFor, setProfileFor] = useState<number | null>(null)
  const profileOpen = card != null && profileFor === card.id
  const infoRef = useRef<HTMLButtonElement>(null)
  // Where the profile opens: over the whole side panel, growing out of the card
  const profileFrom = useRef<{ host: Element; card: DOMRect } | null>(null)
  function openProfile() {
    const el = cardRef.current
    const host = el?.closest('.side')
    if (!card || !el || !host || flying.current) return
    profileFrom.current = { host, card: el.getBoundingClientRect() }
    setProfileFor(card.id)
  }
  function closeProfile() {
    setProfileFor(null)
    // Back to where the profile was opened from
    requestAnimationFrame(() => infoRef.current?.focus())
  }

  // The keys, while this tab is showing and no field has the focus
  const keys = useRef({ decide, undo, flyOut, stepPhoto, profileOpen, closeProfile })
  keys.current = { decide, undo, flyOut, stepPhoto, profileOpen, closeProfile }
  useEffect(() => {
    if (!active) return
    const onKey = (event: KeyboardEvent) => {
      const target = event.target as HTMLElement
      if (target.closest('input, textarea, select') || event.defaultPrevented) return
      if (event.key === 'ArrowRight') keys.current.flyOut('right', 0, true)
      else if (event.key === 'ArrowLeft') keys.current.flyOut('left', 0, true)
      else if (event.key === 'Backspace') keys.current.undo()
      else if (event.key === 'Escape' && keys.current.profileOpen) keys.current.closeProfile()
      // In the open profile the up and down keys scroll it, as on any page
      else if (keys.current.profileOpen && (event.key === 'ArrowUp' || event.key === 'ArrowDown'))
        return
      else if (event.key === 'ArrowDown') keys.current.stepPhoto(1)
      else if (event.key === 'ArrowUp') keys.current.stepPhoto(-1)
      else return
      event.preventDefault()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [active])

  // The drag is drawn straight onto the card, the stamps and the card behind, without React:
  // a render on every pointer move would make the card trail the finger
  const cardRef = useRef<HTMLDivElement>(null)
  const backRef = useRef<HTMLDivElement>(null)
  const keepRef = useRef<HTMLSpanElement>(null)
  const skipRef = useRef<HTMLSpanElement>(null)
  const gesture = useRef<{
    pointer: number
    x0: number
    dx: number
    // Not moved yet: a tap on the photo steps through the photos, one on the words opens
    // the whole profile
    tap: boolean
    onWords: boolean
    moves: { x: number; t: number }[]
  } | null>(null)
  // A card on its way out: nothing else may start until it has gone
  const flying = useRef(false)
  // Where the next top card comes from: from behind, or back from a side after an undo
  const entering = useRef<'back' | 'left' | 'right' | null>(null)

  function paint(dx: number, transition = 'none') {
    const el = cardRef.current
    if (!el) return
    const progress = Math.min(Math.abs(dx) / SWIPE_DISTANCE, 1)
    const tilt = Math.max(-15, Math.min(15, dx / 18))
    for (const node of [el, backRef.current, keepRef.current, skipRef.current]) {
      if (node) node.style.transition = transition
    }
    el.style.transform = dx ? `translate3d(${dx}px, 0, 0) rotate(${tilt}deg)` : ''
    if (keepRef.current) keepRef.current.style.opacity = String(dx > 0 ? progress : 0)
    if (skipRef.current) skipRef.current.style.opacity = String(dx < 0 ? progress : 0)
    if (backRef.current) {
      const scale = BACK_SCALE + (1 - BACK_SCALE) * progress
      backRef.current.style.transform = `translateY(${BACK_DROP * (1 - progress)}px) scale(${scale})`
    }
  }

  /** Send the top card off to one side, then record the swipe. A key press swaps it at once. */
  function flyOut(direction: 'right' | 'left', speed = 0, instant = false) {
    if (!card || flying.current || busy.current || load.status !== 'ready') return
    const el = cardRef.current
    if (!el || instant || reducedMotion()) {
      if (instant) entering.current = null
      keys.current.decide(direction)
      return
    }
    flying.current = true
    const from = gesture.current?.dx ?? 0
    const to = (direction === 'right' ? 1 : -1) * (el.offsetWidth * 1.3 + 80)
    // As fast as it was thrown, and never slower than a brisk exit
    const duration = Math.min(300, Math.max(200, Math.abs(to - from) / Math.max(speed, 1.6)))
    paint(to, `transform ${duration}ms ${FLING_EASE}, opacity ${duration}ms ease-out`)
    window.setTimeout(() => {
      flying.current = false
      entering.current = 'back'
      keys.current.decide(direction)
    }, duration)
  }

  // A new top card comes in from where it was: from behind, or from the side it left by
  useLayoutEffect(() => {
    const el = cardRef.current
    const from = entering.current
    entering.current = 'back'
    if (!el || !from || reducedMotion()) return
    el.style.transition = 'none'
    el.style.transform =
      from === 'back'
        ? `translateY(${BACK_DROP}px) scale(${BACK_SCALE})`
        : `translate3d(${(from === 'right' ? 1 : -1) * (el.offsetWidth + 80)}px, 0, 0) rotate(${from === 'right' ? 12 : -12}deg)`
    // Reading the width makes the browser apply the start pose before the transition begins
    void el.offsetWidth
    el.style.transition = `transform ${from === 'back' ? 220 : 280}ms ${FLING_EASE}`
    el.style.transform = ''
  }, [card?.id])

  function onPointerDown(event: ReactPointerEvent<HTMLDivElement>) {
    // A second finger while one is already dragging is ignored, or the card would jump to it
    if ((event.target as HTMLElement).closest('button') || flying.current || gesture.current) return
    event.currentTarget.setPointerCapture(event.pointerId)
    gesture.current = {
      pointer: event.pointerId,
      tap: true,
      onWords: Boolean((event.target as HTMLElement).closest('.deck-card-body')),
      x0: event.clientX,
      dx: 0,
      moves: [{ x: event.clientX, t: event.timeStamp }],
    }
    paint(0)
    event.currentTarget.classList.add('deck-card-dragging')
  }
  function onPointerMove(event: ReactPointerEvent<HTMLDivElement>) {
    const g = gesture.current
    if (!g || event.pointerId !== g.pointer) return
    g.dx = event.clientX - g.x0
    if (Math.abs(g.dx) > TAP_SLOP) g.tap = false
    g.moves.push({ x: event.clientX, t: event.timeStamp })
    // The speed at release is over the last tenth of a second
    while (g.moves.length > 2 && event.timeStamp - g.moves[0].t > 100) g.moves.shift()
    paint(g.dx)
  }
  function onPointerUp(event: ReactPointerEvent<HTMLDivElement>) {
    const g = gesture.current
    if (!g || event.pointerId !== g.pointer) return
    event.currentTarget.classList.remove('deck-card-dragging')
    const first = g.moves[0]
    const last = g.moves.at(-1)!
    const velocity = last.t > first.t ? (last.x - first.x) / (last.t - first.t) : 0
    const flick =
      Math.abs(velocity) >= FLICK_SPEED &&
      Math.abs(g.dx) >= FLICK_DISTANCE &&
      Math.sign(velocity) === Math.sign(g.dx)
    if (g.tap && g.onWords) {
      settle()
      openProfile()
    } else if (g.tap) {
      // The side the reading ends on goes forward: the left in Hebrew, the right in English
      const box = event.currentTarget.getBoundingClientRect()
      const onLeft = event.clientX < box.left + box.width / 2
      const rtl = getComputedStyle(event.currentTarget).direction === 'rtl'
      settle()
      stepPhoto(onLeft === rtl ? 1 : -1)
    } else if (Math.abs(g.dx) >= SWIPE_DISTANCE || flick) {
      flyOut(g.dx > 0 ? 'right' : 'left', Math.abs(velocity))
    } else {
      settle()
    }
    gesture.current = null
  }
  function onPointerCancel(event: ReactPointerEvent<HTMLDivElement>) {
    if (event.pointerId !== gesture.current?.pointer) return
    event.currentTarget.classList.remove('deck-card-dragging')
    gesture.current = null
    settle()
  }
  /** Back to the middle after a drag that was not a swipe. */
  function settle() {
    paint(0, reducedMotion() ? 'none' : `transform 300ms ${SNAP_EASE}, opacity 200ms ease-out`)
  }

  if (load.status === 'failed') {
    return (
      <div className="results-empty results-failed" role="alert">
        <p>{t.deck.failed}</p>
        <button
          className="chip"
          onClick={() => {
            setLoad({ status: 'loading' })
            setAttempt((n) => n + 1)
          }}
        >
          {t.tryAgain}
        </button>
      </div>
    )
  }
  if (load.status === 'loading' || (needMore && !card)) {
    return (
      <div className="deck-stage" aria-busy="true">
        <div className="deck-card deck-card-skeleton">
          <span className="visually-hidden">{t.loading}</span>
        </div>
      </div>
    )
  }

  const controls = (
    <div className="deck-controls">
      <button
        className="deck-round deck-no"
        onClick={() => flyOut('left')}
        disabled={!card}
        aria-label={t.deck.no}
        title={t.deck.no}
      >
        <svg viewBox="0 0 24 24" aria-hidden="true">
          <path d="M6 6l12 12M18 6L6 18" />
        </svg>
      </button>
      <button
        className="deck-round deck-undo"
        onClick={undo}
        disabled={done.length === 0}
        aria-label={t.deck.undo}
        title={t.deck.undo}
      >
        <svg viewBox="0 0 24 24" aria-hidden="true">
          <path d="M9 14L4 9l5-5" />
          <path d="M4 9h10a6 6 0 010 12h-3" />
        </svg>
      </button>
      <button
        className="deck-round deck-yes"
        onClick={() => flyOut('right')}
        disabled={!card}
        aria-label={t.deck.yes}
        title={t.deck.yes}
      >
        <svg viewBox="0 0 24 24" aria-hidden="true">
          <path d="M12 20.5s-7.5-4.6-9.2-9.4C1.6 7.6 3.9 4 7.5 4c2 0 3.5 1.1 4.5 2.6C13 5.1 14.5 4 16.5 4c3.6 0 5.9 3.6 4.7 7.1-1.7 4.8-9.2 9.4-9.2 9.4z" />
        </svg>
      </button>
    </div>
  )

  if (!card || !point) {
    return (
      <>
        <p className="visually-hidden" role="status">
          {announcement}
        </p>
        <div className="deck-stage deck-stage-empty">
          <svg viewBox="0 0 32 32" aria-hidden="true">
            <path d="M6 15 16 7l10 8v11H6z" />
          </svg>
          <p>{t.deck.empty}</p>
        </div>
        {done.length > 0 && controls}
      </>
    )
  }

  const next = cards[1]
  const nextPoint = next ? points.get(next.id) : undefined
  const open = card.unknown.map((condition) => openCondition(condition, label))
  const facts = [
    point.rooms != null && t.rooms(point.rooms),
    point.size_sqm != null && t.size(point.size_sqm),
    point.walk_minutes != null && t.walkMinutes(Math.round(point.walk_minutes)),
  ].filter(Boolean)

  return (
    <>
      <p className="visually-hidden" role="status">
        {announcement}
      </p>
      <div className="results-bar deck-status">
        <span>{t.deck.left(load.pool)}</span>
        {learnedFrom > 0 && <span>{t.deck.learnedFrom(learnedFrom)}</span>}
      </div>
      <div className="deck-stage">
        {nextPoint && (
          <div className="deck-card deck-card-back" ref={backRef} key={`back-${next.id}`}>
            <Photo src={next.images[0] ?? nextPoint.image} />
          </div>
        )}
        <div
          key={card.id}
          ref={cardRef}
          className="deck-card deck-card-top"
          onPointerDown={onPointerDown}
          onPointerMove={onPointerMove}
          onPointerUp={onPointerUp}
          onPointerCancel={onPointerCancel}
        >
          <Photo key={images[photo] ?? ''} src={images[photo] ?? null} />
          {images.length > 1 && (
            <div className="deck-photo-bars" aria-hidden="true">
              {images.map((_, i) => (
                <span key={i} className={i === photo ? 'deck-photo-bar-on' : undefined} />
              ))}
            </div>
          )}
          <span className="deck-stamp deck-stamp-keep" ref={keepRef} aria-hidden="true">
            {t.deck.stampKeep}
          </span>
          <span className="deck-stamp deck-stamp-skip" ref={skipRef} aria-hidden="true">
            {t.deck.stampSkip}
          </span>
          <div className="deck-tags">
            {point.deal && (
              <span className="card-deal" style={{ background: COLORS[point.deal] }}>
                {t.legend[point.deal]}
              </span>
            )}
            {card.near_miss && (
              <span className="deck-near-miss">{nearMissText(card.near_miss)}</span>
            )}
            {card.exploring && !card.near_miss && (
              <span className="deck-exploring">{t.deck.exploring}</span>
            )}
          </div>
          <div className="deck-card-body">
            <div className="deck-headline">
              <div>
                <div className="card-price">
                  {point.price != null ? formatPrice(point.price) : t.priceNotStated}
                  <PerRoomTag flags={point.quality_flags} />
                </div>
                {point.neighborhood && <div className="deck-area">{point.neighborhood}</div>}
              </div>
              <button
                ref={infoRef}
                className="deck-info"
                onClick={openProfile}
                aria-label={t.deck.details}
                title={t.deck.details}
              >
                <svg viewBox="0 0 24 24" aria-hidden="true">
                  <circle cx="12" cy="12" r="9.5" />
                  <path d="M12 11v6M12 7.5v.5" />
                </svg>
              </button>
            </div>
            {facts.length > 0 && <div className="card-facts">{facts.join(' · ')}</div>}
            {card.reasons.length > 0 && (
              <ul className="deck-reasons" aria-label={t.deck.why}>
                {card.reasons.map((reason) => (
                  <li key={reason.aspect}>{reasonText(reason, point, label)}</li>
                ))}
              </ul>
            )}
            {open.length > 0 && (
              <div className="card-open">{t.deck.possibleNote(open.join(', '))}</div>
            )}
          </div>
        </div>
        {profileOpen &&
          profileFrom.current &&
          createPortal(
            <DeckProfile
              // Not the card's own key: siblings sharing a key leave a stale card behind
              key={`profile-${card.id}`}
              point={point}
              images={images}
              reasons={card.reasons.map((reason) => reasonText(reason, point, label))}
              label={label}
              controls={controls}
              onClose={closeProfile}
              onMore={() => onSelect(card.id)}
              from={profileFrom.current.card}
            />,
            profileFrom.current.host,
          )}
      </div>
      {askWhy !== null && (
        <div className="deck-why" role="group" aria-label={t.deck.whyNot} ref={whyRef}>
          <span>{t.deck.whyNot}</span>
          {LEFT_REASONS.map((reason) => (
            <button key={reason} className="chip" onClick={() => giveReason(askWhy, reason)}>
              {t.deck.leftReasons[reason]}
            </button>
          ))}
        </div>
      )}
      {!profileOpen && controls}
      {done.length > 0 && (
        <div className="deck-undo-bar">
          <span>{done.at(-1)!.right ? t.deck.kept : t.deck.skipped}</span>
          <button onClick={undo}>
            <span aria-hidden="true">↶</span> {t.deck.undo}
          </button>
        </div>
      )}
      {error && (
        <p className="deck-error" role="alert">
          {error}
        </p>
      )}
      <p className="deck-keys">{t.deck.keys}</p>
    </>
  )
}

function reasonText(
  reason: DeckCard['reasons'][number],
  point: ListingPoint,
  label: (key: string) => string,
): string {
  switch (reason.aspect) {
    case 'price':
      return point.price != null ? t.deck.reasons.price(formatPrice(point.price)) : ''
    case 'walk':
      return t.deck.reasons.walk(Math.round(point.walk_minutes ?? 0))
    case 'size':
      return t.deck.reasons.size(point.size_sqm ?? 0)
    case 'deal':
      return t.deck.reasons.deal
    case 'features': {
      // A few by name, so the chip stays one line; the details list them all
      const names = reason.features.slice(0, FEATURES_IN_REASON).map(label)
      const more = reason.features.length - names.length
      return t.deck.reasons.features(
        names.join(', ') + (more > 0 ? ` ${t.deck.reasons.more(more)}` : ''),
      )
    }
    case 'area':
      return t.deck.reasons.area
  }
}

function nearMissText(miss: NearMiss): string {
  switch (miss.limit) {
    case 'price':
      return t.deck.nearMiss.price(formatPrice(miss.by))
    case 'walk':
      return t.deck.nearMiss.walk(Math.round(miss.by))
    case 'rooms':
      return t.deck.nearMiss.rooms(miss.by)
  }
}

function Photo({ src }: { src: string | null }) {
  const [failed, setFailed] = useState(false)
  return (
    <div className="deck-photo">
      {src && !failed ? (
        <img
          src={src}
          alt=""
          draggable={false}
          // The ad's own photo, from its site; sent without saying which page asked
          referrerPolicy="no-referrer"
          onError={() => setFailed(true)}
        />
      ) : (
        <svg viewBox="0 0 32 32" aria-hidden="true">
          <path d="M6 15 16 7l10 8v11H6z" fill="currentColor" />
        </svg>
      )}
    </div>
  )
}

/** What the swipes say that the preferences did not, each one to take or to correct. */
function Learned({
  preferences,
  label,
  onChange,
}: {
  preferences: Preferences
  label: (key: string) => string
  onChange: (next: Preferences) => void
}) {
  const [result, setResult] = useState<LearnedResult | null>(null)
  const [failed, setFailed] = useState(false)
  const ignore = preferences.ignore ?? []

  useEffect(() => {
    let current = true
    fetchLearned(toRequest(preferences))
      .then((learned) => {
        if (!current) return
        setResult(learned)
        setFailed(false)
      })
      .catch(() => current && setFailed(true))
    return () => {
      current = false
    }
  }, [preferences])

  function what(insight: Insight): string {
    if (insight.kind === 'feature') return t.deck.withFeature(label(insight.key))
    if (insight.kind === 'area') return t.deck.inArea(insight.key)
    return t.deck.ofType(propertyTypeLabel(insight.key))
  }

  function addNice(insight: Insight) {
    onChange({ ...preferences, niceToHave: [...preferences.niceToHave, insight.key] })
  }

  function takeLevel(insight: Insight) {
    const aspect = insight.key as keyof Priorities
    onChange({
      ...preferences,
      priorities: { ...preferences.priorities, [aspect]: insight.suggested_priority ?? 0 },
    })
  }

  function notTrue(insight: Insight) {
    onChange({ ...preferences, ignore: [...ignore, insight.column] })
  }

  if (failed) return <p className="deck-help">{t.deck.failed}</p>
  if (!result) return null
  const waiting = result.learned_from < result.needed
  return (
    <section className="deck-learned">
      <h3>{t.deck.learnedTitle}</h3>
      <p className="deck-help">{t.deck.learnedHelp}</p>
      {waiting && <p>{t.deck.learnedWait(result.needed - result.learned_from)}</p>}
      {!waiting && result.insights.length === 0 && (
        <p>{t.deck.learnedNothing(result.learned_from)}</p>
      )}
      <ul>
        {result.insights.map((insight) => {
          const aspect = insight.kind === 'aspect'
          const stated = aspect
            ? preferences.priorities[insight.key as keyof Priorities]
            : undefined
          return (
            <li key={insight.column}>
              <strong>
                {aspect
                  ? (insight.direction === 'more' ? t.deck.aspectMore : t.deck.aspectLess)(
                      t.deck.aspects[insight.key],
                    )
                  : (insight.direction === 'likes' ? t.deck.likes : t.deck.dislikes)(what(insight))}
              </strong>
              <span className="deck-evidence">
                {aspect
                  ? t.deck.aspectLevels(
                      t.deck.levels[stated ?? 0],
                      t.deck.levels[insight.suggested_priority ?? 0],
                    )
                  : t.deck.evidence(
                      insight.kept_with,
                      insight.seen_with,
                      insight.kept_without,
                      insight.seen_without,
                    )}
              </span>
              <div className="deck-learned-actions">
                {insight.kind === 'feature' &&
                  insight.direction === 'likes' &&
                  !preferences.niceToHave.includes(insight.key) && (
                    <button className="chip" onClick={() => addNice(insight)}>
                      {t.deck.addNice}
                    </button>
                  )}
                {aspect && (
                  <button className="chip" onClick={() => takeLevel(insight)}>
                    {t.deck.useLevel(t.deck.levels[insight.suggested_priority ?? 0])}
                  </button>
                )}
                <button className="chip" onClick={() => notTrue(insight)}>
                  {t.deck.notTrue}
                </button>
              </div>
            </li>
          )
        })}
      </ul>
      {ignore.length > 0 && (
        <p className="deck-help">
          {t.deck.corrected(ignore.length)}{' '}
          <button className="chip" onClick={() => onChange({ ...preferences, ignore: [] })}>
            {t.deck.restore}
          </button>
        </p>
      )}
    </section>
  )
}

function Shortlist({
  onSelect,
  onCount,
  newlyGone,
  onGoneSeen,
}: {
  onSelect: (id: number) => void
  onCount: (n: number) => void
  newlyGone: number[]
  onGoneSeen: () => void
}) {
  const [items, setItems] = useState<ShortlistItem[] | null>(null)
  const [failed, setFailed] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [copied, setCopied] = useState(false)

  useEffect(() => {
    if (!copied) return
    const timer = setTimeout(() => setCopied(false), 2000)
    return () => clearTimeout(timer)
  }, [copied])

  useEffect(() => {
    const controller = new AbortController()
    fetchShortlist(controller.signal)
      .then((list) => {
        setItems(list)
        onCount(list.length)
      })
      .catch((e: Error) => e.name !== 'AbortError' && setFailed(true))
    return () => controller.abort()
  }, [onCount])

  if (failed) {
    return (
      <p className="results-empty results-failed" role="alert">
        {t.deck.failed}
      </p>
    )
  }
  if (!items) return <p className="results-empty">{t.loading}</p>
  if (items.length === 0) return <p className="results-empty">{t.deck.shortlistEmpty}</p>

  function remove(item: ShortlistItem) {
    setError(null)
    editSwipe(item.swipe_id, { decision: 'left' })
      .then(() => {
        const rest = items!.filter((other) => other.swipe_id !== item.swipe_id)
        setItems(rest)
        onCount(rest.length)
      })
      .catch(() => setError(t.deck.saveFailed))
  }

  // Every saved ad still on the site, newest first, one link per line
  const links = items
    .filter((item) => item.status !== 'gone' && item.source_url)
    .map((item) => item.source_url!)

  function copyLinks() {
    setError(null)
    navigator.clipboard
      .writeText(links.join('\n'))
      .then(() => setCopied(true))
      .catch(() => setError(t.deck.copyFailed))
  }

  function saveNote(item: ShortlistItem, note: string) {
    if ((item.note ?? '') === note) return
    setError(null)
    editSwipe(item.swipe_id, { note: note || null })
      .then(() =>
        setItems((list) =>
          list!.map((other) => (other.swipe_id === item.swipe_id ? { ...other, note } : other)),
        ),
      )
      .catch(() => setError(t.deck.saveFailed))
  }

  return (
    <>
      {error && (
        <p className="deck-error" role="alert">
          {error}
        </p>
      )}
      {newlyGone.length > 0 && (
        <div className="deck-gone-news">
          <p>
            <strong>{t.deck.goneNews(newlyGone.length)}</strong> {t.deck.goneHint(newlyGone.length)}
          </p>
          <button className="chip" onClick={onGoneSeen}>
            {t.deck.goneSeen}
          </button>
        </div>
      )}
      {links.length > 0 && (
        <button className="chip deck-copy-links" onClick={copyLinks}>
          {copied ? `✓ ${t.deck.copiedLinks(links.length)}` : t.deck.copyLinks(links.length)}
        </button>
      )}
      <p className="visually-hidden" role="status">
        {copied ? t.deck.copiedLinks(links.length) : ''}
      </p>
      <ul className="deck-shortlist">
        {items.map((item) => (
          <li
            key={item.swipe_id}
            className={
              item.status !== 'gone'
                ? undefined
                : newlyGone.includes(item.listing_id)
                  ? 'deck-gone deck-gone-new'
                  : 'deck-gone'
            }
          >
            <button className="deck-short-main" onClick={() => onSelect(item.listing_id)}>
              <span className="card-price">
                {item.price != null ? formatPrice(item.price) : t.priceNotStated}
                <PerRoomTag flags={item.quality_flags} />
              </span>
              <span className="card-facts">
                {[
                  item.rooms != null && t.rooms(item.rooms),
                  item.neighborhood,
                  item.walk_minutes != null && t.walkChip(Math.round(item.walk_minutes)),
                ]
                  .filter(Boolean)
                  .join(' · ')}
              </span>
              {item.status === 'gone' && <span className="deck-gone-tag">{t.deck.gone}</span>}
            </button>
            <span className="deck-short-actions">
              {item.source_url && (
                <a
                  className="chip"
                  href={item.source_url}
                  target="_blank"
                  rel="noreferrer"
                  aria-label={t.openOriginal(sourceName(item.source))}
                  title={t.openOriginal(sourceName(item.source))}
                >
                  {t.deck.original} ↗
                </a>
              )}
              <button className="chip" onClick={() => remove(item)}>
                {t.deck.remove}
              </button>
            </span>
            <label className="deck-note">
              <span className="visually-hidden">{t.deck.note}</span>
              <textarea
                defaultValue={item.note ?? ''}
                placeholder={t.deck.notePlaceholder}
                rows={1}
                maxLength={2000}
                onBlur={(e) => saveNote(item, e.target.value.trim())}
              />
            </label>
          </li>
        ))}
      </ul>
    </>
  )
}
