/**
 * The top card opened into a whole "profile" of the flat, as dating apps open a person's: the
 * photos large, and between them what the flat is, in the order a student would judge it.
 */
import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import type { ReactNode } from 'react'
import { fetchListing } from './api'
import type { ListingDetail, ListingPoint } from './api'
import { destinationName, formatDate, formatPrice, formatWalk, propertyTypeLabel } from './format'
import { PriceBar } from './ListingPanel'
import { PerRoomTag } from './FilterFields'
import { t } from './strings'

const GROW_MS = 320
const GROW_EASE = 'cubic-bezier(0.2, 0.8, 0.3, 1)'

interface Props {
  point: ListingPoint
  images: string[]
  /** Why the deck put this flat here, as the card says it */
  reasons: string[]
  label: (key: string) => string
  /** The ✕ ↶ ♥ buttons, kept in reach on a frosted bar at the bottom */
  controls: ReactNode
  onClose: () => void
  /** The listing panel beside the map, with everything and the link to the ad */
  onMore: () => void
  /** Where the card was on screen: the profile grows out of it */
  from: DOMRect
}

export default function DeckProfile({
  point,
  images,
  reasons,
  label,
  controls,
  onClose,
  onMore,
  from,
}: Props) {
  const sectionRef = useRef<HTMLElement>(null)
  // Grows out of the card: it starts cut to the card's box and placed where the card was, then
  // opens to the whole panel, so the eye sees the card become the profile
  useLayoutEffect(() => {
    const el = sectionRef.current
    if (!el || window.matchMedia('(prefers-reduced-motion: reduce)').matches) return
    const box = el.getBoundingClientRect()
    const top = from.top - box.top
    const side = `${Math.max(0, from.left - box.left)}px`
    const end = `${Math.max(0, box.right - from.right)}px`
    el.style.transition = 'none'
    el.style.transform = `translateY(${top}px)`
    el.style.clipPath = `inset(0 ${end} ${Math.max(0, box.height - from.height)}px ${side} round 20px)`
    // Reading a size makes the browser apply the start before the transition begins
    void el.offsetWidth
    el.style.transition = `transform ${GROW_MS}ms ${GROW_EASE}, clip-path ${GROW_MS}ms ${GROW_EASE}`
    el.style.transform = ''
    el.style.clipPath = 'inset(0 0 0 0 round 0px)'
  }, [from])

  const [listing, setListing] = useState<ListingDetail | null>(null)
  const [failed, setFailed] = useState(false)
  const [attempt, setAttempt] = useState(0)
  const closeRef = useRef<HTMLButtonElement>(null)

  useEffect(() => {
    const controller = new AbortController()
    fetchListing(point.id, controller.signal)
      .then(setListing)
      .catch((error) => {
        if (!controller.signal.aborted) {
          console.warn('profile failed', error)
          setFailed(true)
        }
      })
    return () => controller.abort()
  }, [point.id, attempt])

  // Opening moves the focus in, so the keyboard and a screen reader follow
  useEffect(() => closeRef.current?.focus(), [])

  const photo = (index: number) =>
    images[index] && (
      <img
        className="deck-profile-photo"
        src={images[index]}
        alt=""
        draggable={false}
        referrerPolicy="no-referrer"
        loading={index > 1 ? 'lazy' : undefined}
      />
    )

  const basics = listing
    ? [
        listing.rooms != null && t.rooms(listing.rooms),
        listing.size_sqm != null && t.size(listing.size_sqm),
        listing.floor != null &&
          `${t.statFloor} ${
            listing.building_floors != null
              ? t.statFloorOf(listing.floor, listing.building_floors)
              : listing.floor
          }`,
        listing.property_type && propertyTypeLabel(listing.property_type),
        listing.entrance_date && `${t.moveInFrom} ${formatDate(listing.entrance_date)}`,
      ].filter((text): text is string => Boolean(text))
    : []
  const stated = listing
    ? Object.keys(listing.features).filter((key) => listing.features[key] === true)
    : []
  const address = [
    [listing?.street, listing?.house_number].filter(Boolean).join(' '),
    point.neighborhood,
  ].filter(Boolean)

  return (
    <section
      ref={sectionRef}
      className="deck-profile"
      aria-label={t.deck.profile}
      onKeyDown={(event) => {
        if (event.key === 'Escape') {
          event.stopPropagation()
          onClose()
        }
      }}
    >
      <button
        ref={closeRef}
        className="deck-profile-close"
        onClick={onClose}
        aria-label={t.deck.profileClose}
        title={t.deck.profileClose}
      >
        <svg viewBox="0 0 24 24" aria-hidden="true">
          <path d="M6 9l6 6 6-6" />
        </svg>
      </button>
      {photo(0)}
      <header className="deck-profile-head">
        <p className="deck-profile-price">
          {point.price != null ? formatPrice(point.price) : t.priceNotStated}
          {point.price != null && <span> {t.perMonth}</span>}
          <PerRoomTag flags={point.quality_flags} />
        </p>
        {address.length > 0 && <p className="deck-profile-address">{address.join(', ')}</p>}
        {reasons.length > 0 && (
          <ul className="deck-profile-chips deck-profile-why" aria-label={t.deck.why}>
            {reasons.map((reason) => (
              <li key={reason}>{reason}</li>
            ))}
          </ul>
        )}
      </header>

      {!listing && !failed && <p className="deck-profile-wait">{t.loadingListing}</p>}
      {failed && (
        <div className="deck-profile-section" role="alert">
          <p>{t.listingFailed}</p>
          <button
            className="chip"
            onClick={() => {
              setFailed(false)
              setAttempt((n) => n + 1)
            }}
          >
            {t.tryAgain}
          </button>
        </div>
      )}

      {listing && (
        <>
          {basics.length > 0 && (
            <ul className="deck-profile-chips deck-profile-basics">
              {basics.map((text) => (
                <li key={text}>{text}</li>
              ))}
            </ul>
          )}
          {listing.walks.length > 0 && (
            <div className="deck-profile-section">
              <h3>{t.deck.profileWalks}</h3>
              <ul className="deck-profile-walks">
                {listing.walks.map((walk) => (
                  <li key={walk.destination_id}>
                    <span>{destinationName(walk)}</span>
                    <span>{formatWalk(walk)}</span>
                  </li>
                ))}
              </ul>
            </div>
          )}
          {photo(1)}
          {listing.description && (
            <div className="deck-profile-section">
              <h3>{t.description}</h3>
              <p className="deck-profile-text" dir="auto">
                {listing.description}
              </p>
            </div>
          )}
          {photo(2)}
          {stated.length > 0 && (
            <div className="deck-profile-section">
              <h3>{t.statedInAd}</h3>
              <ul className="deck-profile-chips">
                {stated.map((key) => (
                  <li key={key}>{label(key)}</li>
                ))}
              </ul>
            </div>
          )}
          {listing.price_estimate && (
            <div className="deck-profile-section">
              <h3>{t.fairPrice}</h3>
              <PriceBar estimate={listing.price_estimate} price={listing.price} />
              <p className="deck-profile-muted">
                {t.fairRange(
                  formatPrice(listing.price_estimate.low),
                  formatPrice(listing.price_estimate.high),
                )}
              </p>
            </div>
          )}
          {listing.transit.length > 0 && (
            <div className="deck-profile-section">
              <h3>{t.directBuses}</h3>
              <ul className="deck-profile-walks">
                {listing.transit.slice(0, 3).map((bus) => (
                  <li key={`${bus.agency}-${bus.line}`}>
                    <span>{t.busLine(bus.line ?? '?')}</span>
                    <span>{t.busRide(Math.round(bus.ride_minutes))}</span>
                  </li>
                ))}
              </ul>
            </div>
          )}
          {images.slice(3).map((src, i) => (
            <span key={src}>{photo(i + 3)}</span>
          ))}
          <div className="deck-profile-section">
            <button className="chip" onClick={onMore}>
              {t.deck.moreDetails}
            </button>
          </div>
        </>
      )}
      <div className="deck-profile-bar">{controls}</div>
    </section>
  )
}
