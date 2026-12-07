import { useEffect, useRef, useState } from 'react'
import type { FeatureName } from './api'
import { featureLabel, formatCount, formatPrice } from './format'
import { COLORS } from './mapStyle'
import type { Filters, Shown, Sort } from './filters'
import { NO_FILTERS } from './filters'
import { t } from './strings'

const PRICES = [2000, 2500, 3000, 3500, 4000, 5000]
const ROOMS = [1, 2, 3, 4]
const WALKS = [10, 15, 20, 30]
// The feature filters shown before "more": the vocabulary comes most stated first
const FIRST_FEATURES = 8
const PAGE = 40

interface Props {
  shown: Shown[]
  filters: Filters
  onFilters: (filters: Filters) => void
  sort: Sort
  onSort: (sort: Sort) => void
  featureNames: FeatureName[]
  hoveredId: number | null
  selectedId: number | null
  onHover: (id: number | null) => void
  onSelect: (id: number) => void
  /** Given when the filtered search failed: shows the error and a way to try again */
  onRetrySearch: (() => void) | null
}

export default function ResultsPanel({
  shown,
  filters,
  onFilters,
  sort,
  onSort,
  featureNames,
  hoveredId,
  selectedId,
  onHover,
  onSelect,
  onRetrySearch,
}: Props) {
  // How many cards to show: a page, more on request, and a page again for a new list. The
  // list it belongs to is kept with it, so a new list resets it during render, with no effect.
  const [page, setPage] = useState({ shown, limit: PAGE })
  const limit = page.shown === shown ? page.limit : PAGE
  const hoveredCard = useRef<HTMLLIElement>(null)
  const [allFeatures, setAllFeatures] = useState(false)
  const possible = shown.filter((listing) => listing.unknown?.length).length
  const filtering =
    filters.maxPrice !== null ||
    filters.minRooms !== null ||
    filters.maxWalk !== null ||
    filters.features.length > 0

  // A pin hovered on the map brings its card into view; instantly for readers who ask for
  // reduced motion
  useEffect(() => {
    const reduced = window.matchMedia('(prefers-reduced-motion: reduce)').matches
    hoveredCard.current?.scrollIntoView({ block: 'nearest', behavior: reduced ? 'auto' : 'smooth' })
  }, [hoveredId])

  // Every feature some active listing states, from the database: none is written in here.
  // A filter that is on stays in view even when it would sit behind "more".
  const stated = featureNames.filter((feature) => feature.listings > 0)
  const features = allFeatures
    ? stated
    : stated.filter((f, i) => i < FIRST_FEATURES || filters.features.includes(f.key))
  const hidden = stated.length - features.length

  const label = (key: string) => {
    const feature = featureNames.find((f) => f.key === key)
    return feature ? featureLabel(feature) : key
  }
  const toggleFeature = (key: string) =>
    onFilters({
      ...filters,
      features: filters.features.includes(key)
        ? filters.features.filter((f) => f !== key)
        : [...filters.features, key],
    })

  return (
    <div className="results">
      <div className="filters">
        <div className="filter-row">
          <label className="filter-field">
            <span>{t.filterPrice}</span>
            <select
              value={filters.maxPrice ?? ''}
              onChange={(e) =>
                onFilters({ ...filters, maxPrice: e.target.value ? Number(e.target.value) : null })
              }
            >
              <option value="">{t.anyValue}</option>
              {PRICES.map((price) => (
                <option key={price} value={price}>
                  {formatPrice(price)}
                </option>
              ))}
            </select>
          </label>
          <label className="filter-field">
            <span>{t.filterRooms}</span>
            <select
              value={filters.minRooms ?? ''}
              onChange={(e) =>
                onFilters({ ...filters, minRooms: e.target.value ? Number(e.target.value) : null })
              }
            >
              <option value="">{t.anyValue}</option>
              {ROOMS.map((rooms) => (
                <option key={rooms} value={rooms}>
                  {t.roomsFrom(rooms)}
                </option>
              ))}
            </select>
          </label>
          <label className="filter-field">
            <span>{t.filterWalk}</span>
            <select
              value={filters.maxWalk ?? ''}
              onChange={(e) =>
                onFilters({ ...filters, maxWalk: e.target.value ? Number(e.target.value) : null })
              }
            >
              <option value="">{t.anyValue}</option>
              {WALKS.map((minutes) => (
                <option key={minutes} value={minutes}>
                  {t.minutesShort(minutes)}
                </option>
              ))}
            </select>
          </label>
        </div>
        <div className="chips" id="feature-filters">
          {features.map(({ key }) => (
            <button
              key={key}
              className={`chip${filters.features.includes(key) ? ' chip-on' : ''}`}
              aria-pressed={filters.features.includes(key)}
              onClick={() => toggleFeature(key)}
            >
              {label(key)}
            </button>
          ))}
          {(hidden > 0 || allFeatures) && (
            <button
              className="chip chip-more"
              aria-expanded={allFeatures}
              aria-controls="feature-filters"
              onClick={() => setAllFeatures(!allFeatures)}
            >
              {allFeatures ? t.fewerFeatures : t.moreFeatures(hidden)}
            </button>
          )}
          {filtering && (
            <button className="chip chip-clear" onClick={() => onFilters(NO_FILTERS)}>
              {t.clearFilters}
            </button>
          )}
        </div>
      </div>

      <div className="results-bar">
        {/* After a failed search there is no count to give: "0 flats" would read as a result */}
        <span>
          {!onRetrySearch && t.inView(formatCount(shown.length))}
          {!onRetrySearch && possible > 0 && t.inViewPossible(formatCount(possible))}
        </span>
        <label className="sort">
          <span className="visually-hidden">{t.sortBy}</span>
          <select value={sort} onChange={(e) => onSort(e.target.value as Sort)}>
            {(Object.keys(t.sorts) as Sort[]).map((key) => (
              <option key={key} value={key}>
                {t.sorts[key]}
              </option>
            ))}
          </select>
        </label>
      </div>

      {onRetrySearch ? (
        <div className="results-empty results-failed" role="alert">
          <p>{t.searchFailed}</p>
          <button className="chip" onClick={onRetrySearch}>
            {t.tryAgain}
          </button>
        </div>
      ) : shown.length === 0 ? (
        <p className="results-empty">{t.noneInView}</p>
      ) : (
        <ul className="cards" onMouseLeave={() => onHover(null)}>
          {shown.slice(0, limit).map((listing) => (
            <li
              key={listing.id}
              ref={listing.id === hoveredId ? hoveredCard : undefined}
              className={[
                'card',
                listing.id === hoveredId && 'card-hovered',
                listing.id === selectedId && 'card-selected',
                listing.unknown?.length && 'card-possible',
              ]
                .filter(Boolean)
                .join(' ')}
              onMouseEnter={() => onHover(listing.id)}
            >
              <button className="card-button" onClick={() => onSelect(listing.id)}>
                <Card listing={listing} label={label} />
              </button>
            </li>
          ))}
        </ul>
      )}
      {shown.length > limit && (
        <button className="show-more" onClick={() => setPage({ shown, limit: limit + PAGE })}>
          {t.showMore}
        </button>
      )}
    </div>
  )
}

function Card({ listing, label }: { listing: Shown; label: (key: string) => string }) {
  const [photoFailed, setPhotoFailed] = useState(false)
  const facts = [
    listing.rooms != null && t.rooms(listing.rooms),
    listing.size_sqm != null && t.size(listing.size_sqm),
  ].filter(Boolean)
  const open = (listing.unknown ?? []).map((condition) =>
    condition.startsWith('feature:') ? label(condition.slice('feature:'.length)) : condition,
  )
  return (
    <>
      <div className="card-photo">
        {listing.image && !photoFailed ? (
          <img
            src={listing.image}
            alt=""
            loading="lazy"
            // The ad's own photo, from its site; sent without saying which page asked
            referrerPolicy="no-referrer"
            onError={() => setPhotoFailed(true)}
          />
        ) : (
          <svg viewBox="0 0 32 32" aria-hidden="true">
            <path d="M6 15 16 7l10 8v11H6z" fill="currentColor" />
          </svg>
        )}
        {listing.deal && (
          <span className="card-deal" style={{ background: COLORS[listing.deal] }}>
            {t.legend[listing.deal]}
          </span>
        )}
      </div>
      <div className="card-body">
        <div className="card-price">
          {listing.price != null ? formatPrice(listing.price) : t.priceNotStated}
        </div>
        <div className="card-facts">{facts.join(' · ')}</div>
        {listing.neighborhood && <div className="card-place">{listing.neighborhood}</div>}
        <div className="card-tags">
          {listing.walk_minutes != null && (
            <span className="card-walk">{t.walkChip(Math.round(listing.walk_minutes))}</span>
          )}
        </div>
        {open.length > 0 && <div className="card-open">{t.notStated(open.join(', '))}</div>}
      </div>
    </>
  )
}
