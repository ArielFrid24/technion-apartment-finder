import { useEffect, useState } from 'react'
import { fetchListing } from './api'
import type { FeatureName, ListingDetail, PriceEstimate } from './api'
import {
  daysSince,
  destinationName,
  featureLabel,
  flagNote,
  formatDate,
  isStale,
  formatKey,
  formatClimb,
  formatPrice,
  formatReason,
  formatWalk,
  propertyTypeLabel,
} from './format'
import { COLORS } from './mapStyle'
import { t } from './strings'
import { PerRoomTag } from './RoomsField'

interface Props {
  listingId: number
  featureNames: FeatureName[]
  /** When the listings were last brought up to date; null while unknown */
  updatedAt: string | null
  onClose: () => void
  /** Given when the listing was opened from a group, to go back to that group */
  onBack?: () => void
}

export default function ListingPanel({
  listingId,
  featureNames,
  updatedAt,
  onClose,
  onBack,
}: Props) {
  const [listing, setListing] = useState<ListingDetail | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [attempt, setAttempt] = useState(0)

  // Fetch the details when the panel opens. App gives the panel a new key for each listing,
  // so a different listing starts a fresh panel and this runs again.
  useEffect(() => {
    const controller = new AbortController()
    fetchListing(listingId, controller.signal)
      .then(setListing)
      .catch((e: Error) => {
        if (e.name !== 'AbortError') setError(e.message)
      })
    // If another listing is picked before this one arrives, drop this request
    return () => controller.abort()
  }, [listingId, attempt])

  function retry() {
    setError(null)
    setAttempt(attempt + 1)
  }

  return (
    <aside className="panel panel-listing">
      <button className="panel-close" onClick={onClose} aria-label={t.close}>
        ×
      </button>
      {onBack && (
        <button className="panel-back" onClick={onBack}>
          {t.backToGroup}
        </button>
      )}
      {error && (
        <div className="panel-message" role="alert">
          <p>{t.listingFailed}</p>
          <button className="chip" onClick={retry}>
            {t.tryAgain}
          </button>
          {/* The technical reason, for whoever runs the site */}
          <p className="panel-muted">{error}</p>
        </div>
      )}
      {!error && !listing && <p className="panel-message">{t.loadingListing}</p>}
      {listing && <Details listing={listing} featureNames={featureNames} updatedAt={updatedAt} />}
    </aside>
  )
}

function Details({
  listing,
  featureNames,
  updatedAt,
}: {
  listing: ListingDetail
  featureNames: FeatureName[]
  updatedAt: string | null
}) {
  // The three numbers a flat is first judged by, as tiles
  const stats = [
    listing.rooms !== null && { label: t.statRooms, value: String(listing.rooms) },
    listing.size_sqm !== null && { label: t.statSize, value: String(listing.size_sqm) },
    listing.floor !== null && {
      label: t.statFloor,
      value:
        listing.building_floors !== null
          ? t.statFloorOf(listing.floor, listing.building_floors)
          : String(listing.floor),
    },
  ].filter((stat): stat is { label: string; value: string } => Boolean(stat))

  const address = [
    [listing.street, listing.house_number].filter(Boolean).join(' '),
    listing.neighborhood,
    listing.city,
  ].filter(Boolean)

  // Only the features the ad states, in the order of the vocabulary
  const stated = featureNames.filter((f) => listing.features[f.key] === true)
  const source = listing.source ? (t.sources[listing.source] ?? formatKey(listing.source)) : ''

  return (
    <>
      <Gallery urls={listing.image_urls} />
      {updatedAt && isStale(updatedAt) && (
        <p className="panel-stale">{t.stale(formatDate(updatedAt))}</p>
      )}
      <header className="panel-header">
        {listing.property_type && (
          <p className="panel-kind">{propertyTypeLabel(listing.property_type)}</p>
        )}
        <p className="panel-price">
          {listing.price !== null ? (
            <>
              {formatPrice(listing.price)} <span>{t.perMonth}</span>
              <PerRoomTag flags={listing.quality_flags} />
            </>
          ) : (
            t.priceNotStated
          )}
        </p>
        <p className="panel-address">{address.join(', ')}</p>
        {listing.location_precision === 'street' && <p className="panel-muted">{t.streetLevel}</p>}
      </header>

      {stats.length > 0 && (
        <div className="stats">
          {stats.map((stat) => (
            <div key={stat.label} className="stat">
              <span className="stat-value">{stat.value}</span>
              <span className="stat-label">{stat.label}</span>
            </div>
          ))}
        </div>
      )}

      {listing.walks.length > 0 && (
        <div className="walks">
          {listing.walks.map((walk) => (
            <div key={walk.destination_id} className="walk-card">
              <span className="walk-to">{t.walkTo(destinationName(walk))}</span>
              <span className="walk-minutes">{formatWalk(walk)}</span>
              {formatClimb(walk) && <span className="walk-climb">{formatClimb(walk)}</span>}
            </div>
          ))}
        </div>
      )}

      {listing.quality_flags.length > 0 && (
        <ul className="panel-notes">
          {listing.quality_flags.map((flag) => (
            <li key={flag}>{flagNote(flag)}</li>
          ))}
        </ul>
      )}

      {listing.price_estimate && (
        <section className="panel-price-estimate">
          <h2>{t.fairPrice}</h2>
          {listing.price_estimate.deal && (
            <span className={`deal deal-${listing.price_estimate.deal}`}>
              {t.deals[listing.price_estimate.deal]}
            </span>
          )}
          <PriceBar estimate={listing.price_estimate} price={listing.price} />
          <p className="panel-range">
            {t.fairRange(
              formatPrice(listing.price_estimate.low),
              formatPrice(listing.price_estimate.high),
            )}
          </p>
          <p className="panel-muted">{t.whyPrice}</p>
          <ul className="panel-reasons">
            {listing.price_estimate.reasons.map((reason) => (
              <li key={reason.feature}>{formatReason(reason, featureNames)}</li>
            ))}
          </ul>
          {listing.price_estimate.deal === 'good_deal' && (
            <p className="panel-muted">{t.dealNote}</p>
          )}
        </section>
      )}

      <dl className="panel-table">
        {listing.entrance_date && (
          <Row label={t.moveInFrom} value={formatDate(listing.entrance_date)} />
        )}
        {listing.property_tax !== null && (
          <Row label={t.propertyTax} value={formatPrice(listing.property_tax)} />
        )}
        {listing.house_committee !== null && (
          <Row label={t.houseCommittee} value={formatPrice(listing.house_committee)} />
        )}
        <Row
          label={t.advertiser}
          value={t.advertiserTypes[listing.advertiser_type] ?? listing.advertiser_type}
        />
        {listing.published_at && (
          // Counted to the last update: nobody knows whether the flat stayed listed after it
          <Row label={t.onTheMarket} value={t.days(daysSince(listing.published_at, updatedAt))} />
        )}
      </dl>

      <section>
        <h2>{t.statedInAd}</h2>
        {stated.length > 0 ? (
          <ul className="panel-features">
            {stated.map((f) => (
              <li key={f.key}>{featureLabel(f)}</li>
            ))}
          </ul>
        ) : (
          <p className="panel-muted">{t.noFeatures}</p>
        )}
        <p className="panel-muted">{t.notStatedIsNotNo}</p>
      </section>

      {listing.transit.length > 0 && (
        <section>
          <h2>{t.directBuses}</h2>
          <ul className="panel-buses">
            {listing.transit.map((bus) => (
              <li key={`${bus.agency}-${bus.line}`}>
                <strong>{t.busLine(bus.line ?? '?')}</strong>
                <span>
                  {t.busRide(Math.round(bus.ride_minutes))} ·{' '}
                  {/* Two hours of morning: 12 buses is one every 10 minutes */}
                  {bus.morning_trips >= 4
                    ? t.busEvery(Math.round(120 / bus.morning_trips))
                    : bus.morning_trips > 0
                      ? t.busFewMorning(bus.morning_trips)
                      : t.busNoMorning(bus.weekday_trips)}
                </span>
                <span className="panel-muted">
                  {t.busFromStop(bus.stop_name, bus.stop_distance_m)}
                </span>
              </li>
            ))}
          </ul>
          <p className="panel-muted">{t.busNote}</p>
        </section>
      )}

      {listing.description && (
        <section>
          <h2>{t.description}</h2>
          <p className="panel-description" dir="auto">
            {listing.description}
          </p>
        </section>
      )}

      {listing.source_url && (
        <a className="panel-link" href={listing.source_url} target="_blank" rel="noreferrer">
          {t.openOriginal(source)}
        </a>
      )}
    </>
  )
}

function Row({ label, value, detail }: { label: string; value: string; detail?: string }) {
  return (
    <div>
      <dt>{label}</dt>
      <dd>
        {value}
        {detail && <span className="panel-table-detail">{detail}</span>}
      </dd>
    </div>
  )
}

/** The ad's photos, one at a time, with buttons to move between them. */
function Gallery({ urls }: { urls: string[] }) {
  const [index, setIndex] = useState(0)
  const [failed, setFailed] = useState<Set<string>>(new Set())
  const photos = urls.filter((url) => !failed.has(url))
  if (photos.length === 0) return null
  const shown = Math.min(index, photos.length - 1)
  const step = (by: number) => setIndex((shown + by + photos.length) % photos.length)
  return (
    <div className="gallery">
      <img
        key={photos[shown]}
        src={photos[shown]}
        alt=""
        // The ad's own photo, from its site; sent without saying which page asked
        referrerPolicy="no-referrer"
        onError={() => setFailed(new Set([...failed, photos[shown]]))}
      />
      {photos.length > 1 && (
        <>
          <button
            className="gallery-step gallery-previous"
            onClick={() => step(-1)}
            aria-label={t.previousPhoto}
          >
            ‹
          </button>
          <button
            className="gallery-step gallery-next"
            onClick={() => step(1)}
            aria-label={t.nextPhoto}
          >
            ›
          </button>
          <span className="gallery-count">{t.photoCount(shown + 1, photos.length)}</span>
        </>
      )}
    </div>
  )
}

/**
 * The usual price range for flats like this one, as a band on a line, and this flat's
 * asking price as a marker in the colour of the verdict.
 */
export function PriceBar({ estimate, price }: { estimate: PriceEstimate; price: number | null }) {
  const lowest = Math.min(estimate.low, price ?? estimate.low)
  const highest = Math.max(estimate.high, price ?? estimate.high)
  const margin = (highest - lowest) * 0.18 || 200
  const start = lowest - margin
  const span = highest + margin - start
  const at = (value: number) => `${((value - start) / span) * 100}%`
  const color = estimate.deal ? COLORS[estimate.deal] : COLORS.none
  return (
    <div className="price-bar" aria-hidden="true">
      <div className="price-track">
        <div
          className="price-band"
          style={{
            insetInlineStart: at(estimate.low),
            width: `${((estimate.high - estimate.low) / span) * 100}%`,
          }}
        />
        {price !== null && (
          <div className="price-marker" style={{ insetInlineStart: at(price), background: color }}>
            <span className="price-marker-label" style={{ color }}>
              {formatPrice(price)}
            </span>
          </div>
        )}
      </div>
      <div className="price-ends">
        <span style={{ insetInlineStart: at(estimate.low) }}>{formatPrice(estimate.low)}</span>
        <span style={{ insetInlineStart: at(estimate.high) }}>{formatPrice(estimate.high)}</span>
      </div>
    </div>
  )
}
