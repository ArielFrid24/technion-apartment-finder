import { useCallback, useEffect, useMemo, useState } from 'react'
import {
  fetchDestinations,
  fetchFeatureNames,
  fetchHealth,
  fetchListingPoints,
  fetchShortlist,
  fetchWalkAreas,
} from './api'
import type {
  Destination,
  FeatureName,
  Found,
  Health,
  ListingPoint,
  ListingPoints,
  ShortlistItem,
  WalkAreas,
} from './api'
import ChatPanel from './ChatPanel'
import DeckPanel from './DeckPanel'
import GroupList from './GroupList'
import ListingPanel from './ListingPanel'
import ListingsMap from './ListingsMap'
import type { Bounds } from './ListingsMap'
import ResultsPanel from './ResultsPanel'
import { NO_FILTERS } from './filters'
import type { Filters, Shown, Sort } from './filters'
import { formatAgo, formatCount, formatDate, isStale } from './format'
import { COLORS, DEAL_MARKS } from './mapStyle'
import { t } from './strings'

const GONE_SEEN_KEY = 'deck-gone-seen-ids'

/** The saved flats whose departure was acknowledged in this browser. */
function loadGoneSeen(): number[] {
  try {
    const seen = JSON.parse(window.localStorage.getItem(GONE_SEEN_KEY) ?? '[]')
    return Array.isArray(seen) ? seen.filter((id) => typeof id === 'number') : []
  } catch {
    return []
  }
}
import { useFilteredSearch } from './useFilteredSearch'

type Tab = 'list' | 'deck' | 'chat'

export default function App() {
  const [listings, setListings] = useState<ListingPoints | null>(null)
  const [featureNames, setFeatureNames] = useState<FeatureName[]>([])
  const [destinations, setDestinations] = useState<Destination[]>([])
  const [selectedId, setSelectedId] = useState<number | null>(null)
  // The listings sharing the clicked spot, when a spot with several was clicked
  const [group, setGroup] = useState<ListingPoint[] | null>(null)
  // The side panel: the list of flats in view, the swipe deck, or the assistant
  const [tab, setTab] = useState<Tab>('list')
  const [sideOpen, setSideOpen] = useState(window.innerWidth > 640)
  // The listings of the assistant's latest answer, picked out on the map
  const [highlightedIds, setHighlightedIds] = useState<number[]>([])
  // A listing to fly to: picked in the chat or in the list
  // The listing the map flies to: picked in the chat, or RooMate's card on top
  const [focus, setFocus] = useState<{ id: number; at: number; from?: 'deck' } | null>(null)
  const [hoveredId, setHoveredId] = useState<number | null>(null)
  const [bounds, setBounds] = useState<Bounds | null>(null)
  const [filters, setFilters] = useState<Filters>(NO_FILTERS)
  const [sort, setSort] = useState<Sort>('deal')
  const [error, setError] = useState<string | null>(null)
  // The areas within walking minutes of the gates, and whether they are shown
  const [walkAreas, setWalkAreas] = useState<WalkAreas | null>(null)
  const [showWalkAreas, setShowWalkAreas] = useState(true)
  // How fresh the data is; the map works without it
  const [health, setHealth] = useState<Health | null>(null)

  // Runs once when the page opens: load the map points, the vocabulary and the gates
  useEffect(() => {
    const controller = new AbortController()
    Promise.all([
      fetchListingPoints(controller.signal),
      fetchFeatureNames(controller.signal),
      fetchDestinations(controller.signal),
    ])
      .then(([points, names, places]) => {
        setListings(points)
        setFeatureNames(names)
        setDestinations(places)
      })
      .catch((e: Error) => {
        if (e.name !== 'AbortError') setError(e.message)
      })
    fetchHealth(controller.signal)
      .then(setHealth)
      .catch(() => {})
    fetchWalkAreas(controller.signal)
      .then(setWalkAreas)
      .catch(() => {})
    return () => controller.abort()
  }, [])

  // The filters go through the real search form. It keeps "possible" listings too: those
  // whose ad does not say, which are shown faded, not dropped. A failed search shows nothing
  // and says so, rather than leaving the previous answer on screen as if it were current.
  const search = useFilteredSearch(filters)
  const filtered =
    search.status === 'off' ? null : search.status === 'failed' ? NOTHING : search.found

  // Escape closes the listing or group panel, as it closes any overlay
  const panelOpen = selectedId !== null || group !== null
  useEffect(() => {
    if (!panelOpen) return
    const onKey = (event: KeyboardEvent) => {
      if (event.key !== 'Escape' || event.defaultPrevented) return
      setSelectedId(null)
      setGroup(null)
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [panelOpen])

  // The listings the filters keep, as the map draws them: "possible" ones marked
  const visible = useMemo<ListingPoints | null>(() => {
    if (!listings) return null
    if (!filtered) return listings
    return {
      type: 'FeatureCollection',
      features: listings.features
        .filter((feature) => filtered.has(feature.properties.id))
        .map((feature) => {
          const item = filtered.get(feature.properties.id)!
          return item.status === 'possible'
            ? { ...feature, properties: { ...feature.properties, possible: true } }
            : feature
        }),
    }
  }, [listings, filtered])

  // The cards: the visible listings inside the map's view, in the chosen order
  const shown = useMemo<Shown[]>(() => {
    if (!visible || !bounds) return []
    const inView = visible.features.filter(
      ({
        geometry: {
          coordinates: [lon, lat],
        },
      }) => lon >= bounds.west && lon <= bounds.east && lat >= bounds.south && lat <= bounds.north,
    )
    const cards = inView.map((feature) => ({
      ...feature.properties,
      unknown: filtered?.get(feature.properties.id)?.unknown,
    }))
    return cards.sort(ORDER[sort])
  }, [visible, bounds, filtered, sort])

  // RooMate's card on top: the map flies to it and its pin pulses. Stable, because the deck
  // calls it from an effect
  const showCard = useCallback((ids: number[]) => {
    setHighlightedIds(ids)
    const id = ids[0]
    if (ids.length === 1) {
      setFocus((now) => (now?.id === id ? now : { id, at: Date.now(), from: 'deck' }))
    }
  }, [])

  // The flats kept in RooMate, marked with a heart on the map in every tab
  const [saved, setSaved] = useState<ShortlistItem[]>([])
  const savedIds = useMemo(() => saved.map((item) => item.listing_id), [saved])
  const refreshSaved = useCallback(() => {
    fetchShortlist()
      .then(setSaved)
      .catch(() => {})
  }, [])

  // Saved flats gone from the site that "Got it" has not yet been pressed for, in this
  // browser. Kept by id, not by date: a departure is dated back to the ad's last sighting, so
  // one found later can carry an earlier date.
  const [goneSeen, setGoneSeen] = useState<number[]>(loadGoneSeen)
  const newlyGone = useMemo(
    () =>
      saved
        .filter((item) => item.status === 'gone' && !goneSeen.includes(item.listing_id))
        .map((item) => item.listing_id),
    [saved, goneSeen],
  )
  const seeGone = useCallback(() => {
    const seen = [...goneSeen, ...newlyGone]
    window.localStorage.setItem(GONE_SEEN_KEY, JSON.stringify(seen))
    setGoneSeen(seen)
  }, [goneSeen, newlyGone])

  if (error) {
    return (
      <main className="status">
        <h1>{t.loadFailedTitle}</h1>
        <p>{t.loadFailedHelp}</p>
        <p className="status-detail">{error}</p>
      </main>
    )
  }
  if (!listings || !visible) {
    return <main className="status">{t.loading}</main>
  }

  function closePanel() {
    setSelectedId(null)
    setGroup(null)
  }

  function pick(id: number) {
    setSelectedId(id)
    setGroup(null)
    setFocus({ id, at: Date.now() })
  }

  function openTab(next: Tab) {
    setSideOpen(!(sideOpen && tab === next))
    setTab(next)
  }

  const updatedAt = health?.updated_at ?? null
  // Once the data is old, its date is what matters: the flats may have been rented since
  const stale = updatedAt !== null && isStale(updatedAt)

  return (
    <div className="app">
      <header className="topbar">
        <div className="brand">
          <Logo />
          <div>
            <h1>{t.appName}</h1>
            <p className="tagline">{t.tagline}</p>
          </div>
        </div>
        <div
          className={`summary${stale ? ' summary-stale' : ''}`}
          title={stale ? t.stale(formatDate(updatedAt)) : undefined}
        >
          {t.summary(formatCount(listings.features.length))}
          {updatedAt && (
            <span className="summary-updated">
              {' · '}
              {stale ? t.dataUntil(formatDate(updatedAt)) : t.updated(formatAgo(updatedAt))}
            </span>
          )}
        </div>
        <button
          className={`chat-open${sideOpen && tab === 'chat' ? ' chat-open-active' : ''}`}
          onClick={() => openTab('chat')}
          aria-pressed={sideOpen && tab === 'chat'}
        >
          <span aria-hidden="true">✦</span> {t.chatOpen}
        </button>
      </header>
      <main className="map-area">
        <ListingsMap
          listings={visible}
          destinations={destinations}
          walkAreas={showWalkAreas ? walkAreas : null}
          selectedId={selectedId}
          hoveredId={hoveredId}
          highlightedIds={highlightedIds}
          savedIds={savedIds}
          focus={focus}
          onSelect={(id) => {
            setSelectedId(id)
            setGroup(null)
          }}
          onSelectGroup={(clicked) => {
            setGroup(clicked)
            setSelectedId(null)
          }}
          onHover={setHoveredId}
          onBounds={setBounds}
        />
        <Legend
          walkAreas={walkAreas !== null && walkAreas.features.length > 0}
          showWalkAreas={showWalkAreas}
          onToggleWalkAreas={() => setShowWalkAreas(!showWalkAreas)}
        />

        <aside
          className={`side${sideOpen ? '' : ' side-closed'}${tab === 'deck' ? ' side-wide' : ''}`}
        >
          <div className="tabs" role="tablist">
            {(['list', 'deck', 'chat'] as const).map((name) => (
              <button
                key={name}
                role="tab"
                aria-selected={tab === name}
                className={`tab${tab === name ? ' tab-on' : ''}`}
                onClick={() => {
                  setTab(name)
                  setSideOpen(true)
                }}
              >
                {name === 'deck' ? <RooMateName /> : TAB_NAMES[name]}
                {name === 'deck' && newlyGone.length > 0 && <GoneBadge count={newlyGone.length} />}
              </button>
            ))}
            <button
              className="side-toggle"
              onClick={() => setSideOpen(!sideOpen)}
              aria-label={t.close}
            >
              {sideOpen ? '×' : '☰'}
            </button>
          </div>
          {/* Both stay mounted, so switching tabs keeps the conversation and the scroll */}
          <div className="side-body" hidden={tab !== 'list'}>
            <ResultsPanel
              shown={shown}
              filters={filters}
              onFilters={setFilters}
              sort={sort}
              onSort={setSort}
              featureNames={featureNames}
              hoveredId={hoveredId}
              selectedId={selectedId}
              onHover={setHoveredId}
              onSelect={pick}
              onRetrySearch={search.status === 'failed' ? search.retry : null}
            />
          </div>
          <div className="side-body" hidden={tab !== 'deck'}>
            <DeckPanel
              listings={listings}
              featureNames={featureNames}
              active={sideOpen && tab === 'deck'}
              onSelect={pick}
              onHighlight={showCard}
              onSavedChange={refreshSaved}
              newlyGone={newlyGone}
              onGoneSeen={seeGone}
            />
          </div>
          <div className="side-body" hidden={tab !== 'chat'}>
            <ChatPanel
              listings={listings}
              featureNames={featureNames}
              onHighlight={setHighlightedIds}
              onSelect={pick}
            />
          </div>
        </aside>

        {selectedId !== null ? (
          <ListingPanel
            key={selectedId}
            listingId={selectedId}
            featureNames={featureNames}
            updatedAt={updatedAt}
            onClose={closePanel}
            // Opened from a group: offer the way back to it
            onBack={group ? () => setSelectedId(null) : undefined}
          />
        ) : (
          group && (
            <aside className="panel">
              <button className="panel-close" onClick={closePanel} aria-label={t.close}>
                ×
              </button>
              <GroupList group={group} onPick={setSelectedId} />
            </aside>
          )
        )}
      </main>
    </div>
  )
}

const TAB_NAMES: Record<Tab, string> = { list: t.tabList, deck: t.tabDeck, chat: t.tabChat }

/** RooMate with its capital M in the deck's red: "roommate", with a Roo and a Mate */
export function GoneBadge({ count }: { count: number }) {
  return (
    <>
      <span className="gone-badge" aria-hidden="true">
        {count}
      </span>
      <span className="visually-hidden">{`, ${t.deck.goneNews(count)}`}</span>
    </>
  )
}

function RooMateName() {
  const at = t.tabDeck.indexOf('M', 1)
  if (at < 0) return <>{t.tabDeck}</>
  return (
    <>
      {t.tabDeck.slice(0, at)}
      <span className="roo-m">{t.tabDeck[at]}</span>
      {t.tabDeck.slice(at + 1)}
    </>
  )
}

// What a failed search keeps: nothing, so no stale answer is shown as current
const NOTHING = new Map<number, Found>()

const DEAL_RANK: Record<string, number> = { good_deal: 0, fair: 1, expensive: 2 }
const last = (value: number | null | undefined) => value ?? Number.POSITIVE_INFINITY

// How each sort orders the cards; full matches always come before "possible" ones
const ORDER: Record<Sort, (a: Shown, b: Shown) => number> = {
  deal: (a, b) =>
    possibleFirst(a, b) ||
    last(DEAL_RANK[a.deal ?? '']) - last(DEAL_RANK[b.deal ?? '']) ||
    last(a.price) - last(b.price),
  price: (a, b) => possibleFirst(a, b) || last(a.price) - last(b.price),
  walk: (a, b) => possibleFirst(a, b) || last(a.walk_minutes) - last(b.walk_minutes),
  newest: (a, b) =>
    possibleFirst(a, b) || (b.published_at ?? '').localeCompare(a.published_at ?? ''),
}

function possibleFirst(a: Shown, b: Shown) {
  return Number(Boolean(a.unknown?.length)) - Number(Boolean(b.unknown?.length))
}

/** The mark next to the name: a house with a map pin. */
function Logo() {
  return (
    <svg className="logo" viewBox="0 0 32 32" aria-hidden="true">
      <rect width="32" height="32" rx="9" fill={COLORS.fair} />
      <path d="M8 15.5 16 9l8 6.5V24H8z" fill="#ffffff" />
      <circle cx="16" cy="17.5" r="3.2" fill={COLORS.good_deal} />
    </svg>
  )
}

/** What the colours of the price pills mean, and the switch for the walking areas. */
function Legend({
  walkAreas,
  showWalkAreas,
  onToggleWalkAreas,
}: {
  walkAreas: boolean
  showWalkAreas: boolean
  onToggleWalkAreas: () => void
}) {
  return (
    <div className="legend" aria-label={t.legendTitle}>
      <span className="legend-title">{t.legendTitle}</span>
      {(['good_deal', 'fair', 'expensive'] as const).map((deal) => (
        <span key={deal} className="legend-item">
          {/* The same mark as on the pins, so the meaning never rests on color alone */}
          <span className="legend-swatch" style={{ background: COLORS[deal] }} aria-hidden="true">
            {DEAL_MARKS[deal]}
          </span>
          {t.legend[deal]}
        </span>
      ))}
      {walkAreas && (
        <button
          className={`legend-toggle${showWalkAreas ? ' legend-toggle-on' : ''}`}
          onClick={onToggleWalkAreas}
          aria-pressed={showWalkAreas}
        >
          <span className="legend-area" aria-hidden="true" />
          {t.walkAreas}
        </button>
      )}
    </div>
  )
}
