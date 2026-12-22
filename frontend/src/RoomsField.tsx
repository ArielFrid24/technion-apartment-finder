// Two small pieces shared by the list's filters, the swipe deck and the listing panel.

import { t } from './strings'

const ROOMS = [1, 2, 3, 4, 5]

/** The rooms filter: a number of rooms, and a switch between "at least" and "at most". */
export function RoomsField({
  rooms,
  atMost,
  onChange,
}: {
  rooms: number | null
  atMost: boolean
  onChange: (rooms: number | null, atMost: boolean) => void
}) {
  return (
    <div className="filter-field">
      <span id="rooms-label">{t.filterRooms}</span>
      <div className="rooms-field">
        <button
          type="button"
          className="rooms-toggle"
          aria-label={atMost ? t.roomsAtMost : t.roomsAtLeast}
          title={t.roomsSwitch}
          onClick={() => onChange(rooms, !atMost)}
        >
          {atMost ? t.roomsAtMostShort : t.roomsAtLeastShort}
        </button>
        <select
          aria-labelledby="rooms-label"
          value={rooms ?? ''}
          onChange={(e) => onChange(e.target.value ? Number(e.target.value) : null, atMost)}
        >
          <option value="">{t.anyValue}</option>
          {ROOMS.map((n) => (
            <option key={n} value={n}>
              {atMost ? t.roomsUpTo(n) : t.roomsFrom(n)}
            </option>
          ))}
        </select>
      </div>
    </div>
  )
}

/** Shown beside a price that is probably one roommate's share, not the whole flat's. */
export function PerRoomTag({ flags }: { flags: string[] | null | undefined }) {
  if (!flags?.includes('price_per_room_low')) return null
  return (
    <span className="per-room" title={t.flagNotes.price_per_room_low}>
      {t.perRoomTag}
    </span>
  )
}
