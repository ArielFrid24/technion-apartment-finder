// Turning values into text for the page, in the language set in strings.ts.

import type { Destination, FeatureName, PriceReason, SearchForm, Walk } from './api'
import { LANG, t } from './strings'

const shekels = new Intl.NumberFormat(t.locale, {
  style: 'currency',
  currency: 'ILS',
  maximumFractionDigits: 0,
})

export const formatPrice = (price: number) => shekels.format(price)

export const formatCount = (count: number) => count.toLocaleString(t.locale)

/** A condition the ad leaves open, in words: a feature by its label, a field by its name. */
export function openCondition(condition: string, label: (key: string) => string): string {
  if (condition.startsWith('feature:')) return label(condition.slice('feature:'.length))
  return t.conditions[condition] ?? formatKey(condition)
}

/** A fallback for a key with no translation: "garden_apartment" -> "Garden apartment" */
export function formatKey(key: string): string {
  const words = key.replaceAll('_', ' ')
  return words.charAt(0).toUpperCase() + words.slice(1)
}

// A listing source's display name; one with no entry is shown from its key
export function sourceName(source: string | null): string {
  return source ? (t.sources[source] ?? formatKey(source)) : ''
}

export const propertyTypeLabel = (key: string) => t.propertyTypes[key] ?? formatKey(key)

export const flagNote = (flag: string) => t.flagNotes[flag] ?? formatKey(flag)

export const featureLabel = (feature: FeatureName) =>
  LANG === 'he' ? feature.label_he : feature.label_en

export const destinationName = (destination: Destination | Walk) =>
  LANG === 'he' ? destination.name_he : destination.name_en

/** "12 min · 850 m", with the minutes rounded to a whole number */
export const formatWalk = (walk: Walk) => t.walk(Math.round(walk.minutes), formatCount(walk.metres))

/** The climb in both directions, or nothing when it is unknown */
export const formatClimb = (walk: Walk) =>
  walk.climb_m === null || walk.descent_m === null
    ? undefined
    : t.climb(walk.climb_m, walk.descent_m)

/** "Size: 70 · +6%", with a vocabulary feature named by its label */
export function formatReason(reason: PriceReason, featureNames: FeatureName[]): string {
  // Wrapped in a left-to-right isolate, so a minus sign stays in front of the number in Hebrew text
  const effect = `⁦${reason.effect_pct > 0 ? '+' : ''}${Math.round(reason.effect_pct)}%⁩`
  if (reason.feature.startsWith('mentions_')) {
    const key = reason.feature.slice('mentions_'.length)
    const feature = featureNames.find((f) => f.key === key)
    const name = feature ? featureLabel(feature) : formatKey(key)
    return `${name}: ${reason.value ? t.mentioned : t.notMentioned} · ${effect}`
  }
  const name = t.priceFeatures[reason.feature] ?? formatKey(reason.feature)
  if (reason.value === null) return `${name} · ${effect}`
  const value =
    reason.feature === 'property_type' && typeof reason.value === 'string'
      ? propertyTypeLabel(reason.value)
      : typeof reason.value === 'number'
        ? formatCount(Math.round(reason.value * 10) / 10)
        : reason.value
  return `${name}: ${value} · ${effect}`
}

export function formatDate(iso: string): string {
  // A date without a time ("2026-11-01") is read as that day where the reader is, not as
  // midnight in London, which shows the day before anywhere west of it
  const day = /^(\d{4})-(\d{2})-(\d{2})$/.exec(iso)
  const date = day ? new Date(+day[1], +day[2] - 1, +day[3]) : new Date(iso)
  return date.toLocaleDateString(t.locale, {
    day: 'numeric',
    month: 'short',
    year: 'numeric',
  })
}

/** "3 h ago", "yesterday": how long ago a moment was, roughly. */
export function formatAgo(iso: string): string {
  const minutes = Math.max(0, Math.round((Date.now() - new Date(iso).getTime()) / 60_000))
  if (minutes < 60) return t.ago.minutes(minutes)
  if (minutes < 24 * 60) return t.ago.hours(Math.round(minutes / 60))
  return t.ago.days(Math.floor(minutes / (24 * 60)))
}

/** More than two days since the data was brought up to date. */
export const isStale = (iso: string) => Date.now() - new Date(iso).getTime() > 2 * 86_400_000

/** Whole days from one date until another, or until now when no other is given. */
export function daysSince(iso: string, until?: string | null): number {
  const end = until ? new Date(until).getTime() : Date.now()
  return Math.max(0, Math.floor((end - new Date(iso).getTime()) / 86_400_000))
}

interface Range {
  min?: number | null
  max?: number | null
}

/** "2–3", "up to 3,500", "from 2". In words, not ≤ and ≥: those are mirrored in Hebrew text. */
function formatRange(range: Range, money = false): string {
  const show = (n: number) => (money ? formatPrice(n) : formatCount(n))
  const { min, max } = range
  if (min != null && max != null) return `${show(min)}–${show(max)}`
  if (max != null) return t.formParts.upTo(show(max))
  return t.formParts.from(show(min ?? 0))
}

/** A search form the assistant filled in, as one line of words. */
export function describeForm(form: SearchForm, featureNames: FeatureName[]): string {
  const parts: string[] = []
  const p = t.formParts
  for (const [key, value] of Object.entries(form)) {
    if (key === 'sort' || key === 'limit') continue
    if (key === 'price' || key === 'rooms' || key === 'size_sqm' || key === 'floor') {
      parts.push(p[key](formatRange(value as Range, key === 'price')))
    } else if (key === 'walk') {
      parts.push(p.walk((value as { max_minutes: number }).max_minutes))
    } else if (key === 'direct_bus') {
      parts.push(p.direct_bus((value as { max_minutes: number }).max_minutes))
    } else if (key === 'features') {
      for (const feature of value as string[]) {
        const known = featureNames.find((f) => f.key === feature)
        parts.push(known ? featureLabel(known) : formatKey(feature))
      }
    } else if (key === 'nearby') {
      for (const near of value as { kinds: { value: string }[]; within_m?: number }[]) {
        const kinds = near.kinds.map((kind) => formatKey(kind.value)).join(' / ')
        parts.push(p.nearby(kinds, near.within_m ?? 500))
      }
    } else if (key === 'property_types') {
      parts.push((value as string[]).map(propertyTypeLabel).join(' / '))
    } else if (key === 'rental_types' || key === 'advertiser_types') {
      parts.push((value as string[]).map((v) => p[key][v] ?? formatKey(v)).join(' / '))
    } else if (key === 'available_by') {
      parts.push(p.available_by(formatDate(value as string)))
    } else if (Array.isArray(value)) {
      parts.push(value.join(' / '))
    } else {
      parts.push(`${formatKey(key)}: ${JSON.stringify(value)}`)
    }
  }
  return parts.join(' · ')
}
