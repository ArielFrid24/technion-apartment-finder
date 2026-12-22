// The swipe deck: one flat at a time, best match first. Right keeps it on the shortlist,
// left skips it. The order comes from the backend (/api/deck); this panel only shows the
// cards, sends each swipe with what the deck said about the card, and keeps the shortlist.

import { useEffect, useMemo, useRef, useState } from 'react'
import type { PointerEvent as ReactPointerEvent } from 'react'
import { addSwipe, editSwipe, fetchDeck, fetchShortlist, undoSwipe } from './api'
import type {
  DeckCard,
  DeckRequest,
  FeatureName,
  ListingPoint,
  ListingPoints,
  Priorities,
  ShortlistItem,
} from './api'
import { NO_FILTERS } from './filters'
import type { Filters } from './filters'
import { featureLabel, formatCount, formatPrice } from './format'
import { COLORS } from './mapStyle'
import { t } from './strings'
import { PerRoomTag, RoomsField } from './RoomsField'
import { toSearchForm } from './useFilteredSearch'

const PRICES = [2000, 2500, 3000, 3500, 4000, 5000]
const WALKS = [10, 15, 20, 30]
const FIRST_FEATURES = 8
const BATCH = 10
// How far a card must be dragged, in pixels, to count as a swipe
const SWIPE_DISTANCE = 90
const STORAGE_KEY = 'deck-preferences'

interface Preferences {
  must: Filters
  priorities: Priorities
  niceToHave: string[]
}

const DEFAULT_PRIORITIES: Priorities = { price: 2, walk: 2, size: 1, deal: 2, features: 1 }
const ASPECTS = ['price', 'walk', 'deal', 'size', 'features'] as const

/** The preferences saved on this computer, or null the first time. */
function loadPreferences(): Preferences | null {
  try {
    const saved = window.localStorage.getItem(STORAGE_KEY)
    if (!saved) return null
    const preferences = JSON.parse(saved) as Preferences
    // Saved before the rooms filter could be "at most": its minimum carries over
    return { ...preferences, must: { ...NO_FILTERS, ...preferences.must } }
  } catch {
    return null
  }
}

function toRequest(preferences: Preferences): DeckRequest {
  return {
    must: toSearchForm(preferences.must) ?? {},
    priorities: preferences.priorities,
    nice_to_have: preferences.niceToHave,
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
}

type View = 'setup' | 'deck' | 'shortlist'

export default function DeckPanel({
  listings,
  featureNames,
  active,
  onSelect,
  onHighlight,
}: Props) {
  const [preferences, setPreferences] = useState<Preferences | null>(loadPreferences)
  const [view, setView] = useState<View>(preferences ? 'deck' : 'setup')
  const [shortlistCount, setShortlistCount] = useState<number | null>(null)

  const points = useMemo(
    () => new Map(listings.features.map((feature) => [feature.properties.id, feature.properties])),
    [listings],
  )
  const label = (key: string) => {
    const feature = featureNames.find((f) => f.key === key)
    return feature ? featureLabel(feature) : key
  }

  useEffect(() => {
    fetchShortlist()
      .then((items) => setShortlistCount(items.length))
      .catch(() => {})
  }, [])

  function save(next: Preferences) {
    setPreferences(next)
    window.localStorage.setItem(STORAGE_KEY, JSON.stringify(next))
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
        {view === 'shortlist' ? (
          <button className="chip" onClick={() => setView('deck')} disabled={!preferences}>
            {t.deck.backToDeck}
          </button>
        ) : (
          <button className="chip" onClick={() => setView('shortlist')}>
            {t.deck.shortlist(shortlistCount ?? 0)}
          </button>
        )}
      </div>
      {view === 'setup' && (
        <Setup initial={preferences} featureNames={featureNames} label={label} onStart={save} />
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
      {view === 'shortlist' && <Shortlist onSelect={onSelect} onCount={setShortlistCount} />}
    </div>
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
        onStart({ must, priorities, niceToHave: nice })
      }}
    >
      <h2>{t.deck.setupTitle}</h2>
      <p className="deck-help">{t.deck.setupHelp}</p>

      <h3>{t.deck.mustTitle}</h3>
      <div className="filter-row">
        {select(t.filterPrice, must.maxPrice, PRICES, formatPrice, (maxPrice) =>
          setMust({ ...must, maxPrice }),
        )}
        <RoomsField
          rooms={must.rooms}
          atMost={must.roomsAtMost}
          onChange={(rooms, roomsAtMost) => setMust({ ...must, rooms, roomsAtMost })}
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
  const [drag, setDrag] = useState<{ startX: number; dx: number } | null>(null)
  const busy = useRef(false)

  const needMore = load.status === 'ready' && cards.length === 0 && load.pool > 0
  useEffect(() => {
    if (load.status === 'ready' && !needMore) return
    let current = true
    fetchDeck(request)
      .then((deck) => {
        if (!current) return
        setCards(deck.cards)
        setPolicy(deck.policy)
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

  useEffect(() => {
    if (active && card) onHighlight([card.id])
  }, [active, card, onHighlight])

  function decide(decision: 'right' | 'left') {
    if (!card || busy.current || load.status !== 'ready') return
    busy.current = true
    setError(null)
    const pool = load.pool
    setCards(cards.slice(1))
    setLoad({ status: 'ready', pool: pool - 1 })
    addSwipe({
      listing_id: card.id,
      decision,
      policy,
      score: card.score,
      deck_rank: card.rank,
      pool_size: pool,
      preferences: request,
    })
      .then(({ id }) => {
        setDone((list) => [...list, { swipeId: id, card, right: decision === 'right' }])
        if (decision === 'right') onShortlist(1)
      })
      .catch(() => {
        // Not saved: the card comes back, so nothing is lost silently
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
    if (!last || busy.current || load.status !== 'ready') return
    busy.current = true
    setError(null)
    undoSwipe(last.swipeId)
      .then(() => {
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

  // The keys, while this tab is showing and no field has the focus
  const keys = useRef({ decide, undo })
  keys.current = { decide, undo }
  useEffect(() => {
    if (!active) return
    const onKey = (event: KeyboardEvent) => {
      const target = event.target as HTMLElement
      if (target.closest('input, textarea, select') || event.defaultPrevented) return
      if (event.key === 'ArrowRight') keys.current.decide('right')
      else if (event.key === 'ArrowLeft') keys.current.decide('left')
      else if (event.key === 'Backspace') keys.current.undo()
      else return
      event.preventDefault()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [active])

  function onPointerDown(event: ReactPointerEvent<HTMLDivElement>) {
    if ((event.target as HTMLElement).closest('button')) return
    event.currentTarget.setPointerCapture(event.pointerId)
    setDrag({ startX: event.clientX, dx: 0 })
  }
  function onPointerMove(event: ReactPointerEvent<HTMLDivElement>) {
    if (drag) setDrag({ ...drag, dx: event.clientX - drag.startX })
  }
  function onPointerUp() {
    if (!drag) return
    const { dx } = drag
    setDrag(null)
    if (Math.abs(dx) >= SWIPE_DISTANCE) decide(dx > 0 ? 'right' : 'left')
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
    return <p className="results-empty">{t.loading}</p>
  }

  const controls = (
    <div className="deck-controls">
      <button className="deck-no" onClick={() => decide('left')} disabled={!card}>
        <span aria-hidden="true">✕</span> {t.deck.no}
      </button>
      <button className="deck-undo" onClick={undo} disabled={done.length === 0}>
        <span aria-hidden="true">↶</span> {t.deck.undo}
      </button>
      <button className="deck-yes" onClick={() => decide('right')} disabled={!card}>
        <span aria-hidden="true">♥</span> {t.deck.yes}
      </button>
    </div>
  )

  if (!card || !point) {
    return (
      <>
        <p className="results-empty">{t.deck.empty}</p>
        {done.length > 0 && controls}
      </>
    )
  }

  const dx = drag?.dx ?? 0
  const leaning = dx >= SWIPE_DISTANCE / 2 ? 'right' : dx <= -SWIPE_DISTANCE / 2 ? 'left' : null
  const open = card.unknown.map((condition) =>
    condition.startsWith('feature:') ? label(condition.slice('feature:'.length)) : condition,
  )

  return (
    <>
      <div className="results-bar">
        <span>{t.deck.left(formatCount(load.pool))}</span>
      </div>
      <div
        className={`deck-card${drag ? ' deck-card-dragging' : ''}${leaning ? ` deck-card-${leaning}` : ''}`}
        style={{ transform: dx ? `translateX(${dx}px) rotate(${dx / 25}deg)` : undefined }}
        onPointerDown={onPointerDown}
        onPointerMove={onPointerMove}
        onPointerUp={onPointerUp}
        onPointerCancel={() => setDrag(null)}
      >
        <Photo key={card.id} point={point} />
        <div className="deck-card-body">
          <div className="card-price">
            {point.price != null ? formatPrice(point.price) : t.priceNotStated}
            <PerRoomTag flags={point.quality_flags} />
          </div>
          <div className="card-facts">
            {[
              point.rooms != null && t.rooms(point.rooms),
              point.size_sqm != null && t.size(point.size_sqm),
              point.neighborhood,
            ]
              .filter(Boolean)
              .join(' · ')}
          </div>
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
          <button className="chip deck-details" onClick={() => onSelect(card.id)}>
            {t.deck.details}
          </button>
        </div>
      </div>
      {controls}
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
    case 'features':
      return t.deck.reasons.features(reason.features.map(label).join(', '))
  }
}

function Photo({ point }: { point: ListingPoint }) {
  const [failed, setFailed] = useState(false)
  return (
    <div className="deck-photo">
      {point.image && !failed ? (
        <img
          src={point.image}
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
      {point.deal && (
        <span className="card-deal" style={{ background: COLORS[point.deal] }}>
          {t.legend[point.deal]}
        </span>
      )}
    </div>
  )
}

function Shortlist({
  onSelect,
  onCount,
}: {
  onSelect: (id: number) => void
  onCount: (n: number) => void
}) {
  const [items, setItems] = useState<ShortlistItem[] | null>(null)
  const [failed, setFailed] = useState(false)
  const [error, setError] = useState<string | null>(null)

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
      <ul className="deck-shortlist">
        {items.map((item) => (
          <li key={item.swipe_id} className={item.status === 'gone' ? 'deck-gone' : undefined}>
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
            <button className="chip" onClick={() => remove(item)}>
              {t.deck.remove}
            </button>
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
