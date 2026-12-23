// Small pieces shared by the list's filters, the swipe deck and the listing panel.

import { t } from './strings'

/** A range filter: a lowest and a highest value, either of which can be left open. Each list
 * offers only the values that fit the other end, so the range can never be upside down. */
export function RangeField({
  label,
  min,
  max,
  options,
  text,
  onChange,
}: {
  label: string
  min: number | null
  max: number | null
  options: number[]
  text: (value: number) => string
  onChange: (min: number | null, max: number | null) => void
}) {
  const end = (
    which: 'min' | 'max',
    value: number | null,
    fits: (option: number) => boolean,
    set: (value: number | null) => void,
  ) => (
    <select
      aria-label={`${label}, ${which === 'min' ? t.rangeMin : t.rangeMax}`}
      value={value ?? ''}
      onChange={(e) => set(e.target.value ? Number(e.target.value) : null)}
    >
      <option value="">{which === 'min' ? t.rangeFrom : t.rangeTo}</option>
      {options.filter(fits).map((option) => (
        <option key={option} value={option}>
          {text(option)}
        </option>
      ))}
    </select>
  )
  return (
    <div className="filter-field" role="group" aria-label={label}>
      <span aria-hidden="true">{label}</span>
      <div className="range-field">
        {end(
          'min',
          min,
          (o) => max === null || o <= max,
          (value) => onChange(value, max),
        )}
        <span className="range-dash" aria-hidden="true">
          –
        </span>
        {end(
          'max',
          max,
          (o) => min === null || o >= min,
          (value) => onChange(min, value),
        )}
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
