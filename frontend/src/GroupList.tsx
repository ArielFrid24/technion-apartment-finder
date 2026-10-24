import type { ListingPoint } from './api'
import { formatPrice, propertyTypeLabel } from './format'
import { t } from './strings'

interface Props {
  group: ListingPoint[]
  onPick: (id: number) => void
}

/** The listings that share one spot on the map, cheapest first. */
export default function GroupList({ group, onPick }: Props) {
  // Listings without a price go last
  const sorted = [...group].sort((a, b) => (a.price ?? Infinity) - (b.price ?? Infinity))

  return (
    <>
      <header className="panel-header">
        <p className="panel-facts">{t.groupTitle(group.length)}</p>
        <p className="panel-muted">{t.groupHelp}</p>
      </header>
      <ul className="group-list">
        {sorted.map((listing) => (
          <li key={listing.id}>
            <button onClick={() => onPick(listing.id)}>
              <strong>{listing.price !== null ? formatPrice(listing.price) : t.priceNotStated}</strong>
              <span>
                {[
                  listing.property_type && propertyTypeLabel(listing.property_type),
                  listing.rooms !== null && t.rooms(listing.rooms),
                  listing.size_sqm !== null && t.size(listing.size_sqm),
                ]
                  .filter(Boolean)
                  .join(' · ')}
              </span>
            </button>
          </li>
        ))}
      </ul>
    </>
  )
}
