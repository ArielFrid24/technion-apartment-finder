// How the listings look on the map: colours, price pills and cluster bubbles.
//
// Each listing is a small pill with its price, coloured by the fair-price model's verdict, the
// way property sites show prices right on the map. Pills that would overlap are hidden by the
// map itself (a pill only shows where it has room), so every listing also has a small dot of
// the same colour that is always drawn.

import type { ExpressionSpecification, Map as MapLibreMap } from 'maplibre-gl'
import type { LayerProps } from 'react-map-gl/maplibre'

export const COLORS = {
  // Each verdict color carries white 13px text at 4.5:1 or more (WCAG 1.4.3), measured
  good_deal: '#2a853c',
  fair: '#1d5f5b',
  expensive: '#be5711',
  none: '#697877',
  highlighted: '#c2255c',
  selected: '#12302e',
  cluster: '#1d5f5b',
} as const

export const MAX_ZOOM = 19
// Below this zoom only clusters and dots are drawn; above it, price pills too
const PILLS_FROM_ZOOM = 13.5
const FONT = ['Noto Sans Bold']

const PILLS = {
  'pill-good_deal': COLORS.good_deal,
  'pill-fair': COLORS.fair,
  'pill-expensive': COLORS.expensive,
  'pill-none': COLORS.none,
  'pill-highlighted': COLORS.highlighted,
  'pill-selected': COLORS.selected,
}

/**
 * Add the pill shapes to the map: a rounded rectangle per colour that stretches in the middle
 * to fit its price, drawn at twice the size so it stays sharp on high-resolution screens.
 */
export function addPillImages(map: MapLibreMap) {
  const scale = 2
  const width = 32 * scale
  const height = 22 * scale
  const radius = 11 * scale
  for (const [name, color] of Object.entries(PILLS)) {
    if (map.hasImage(name)) continue
    const canvas = document.createElement('canvas')
    canvas.width = width
    canvas.height = height
    const context = canvas.getContext('2d')
    if (!context) return
    context.fillStyle = color
    context.strokeStyle = '#ffffff'
    context.lineWidth = 1.5 * scale
    context.beginPath()
    context.roundRect(scale, scale, width - 2 * scale, height - 2 * scale, radius - scale)
    context.fill()
    context.stroke()
    map.addImage(name, context.getImageData(0, 0, width, height), {
      pixelRatio: scale,
      // Only the straight middle stretches, so the round ends keep their shape
      stretchX: [[radius, width - radius]],
      stretchY: [[radius - 1, radius + 1]],
      content: [8 * scale, 3 * scale, width - 8 * scale, height - 3 * scale],
    })
  }
}

/**
 * A second cue beside the verdict's color, for anyone who cannot tell the colors apart: below
 * the usual range points down, above it points up. The map font has both characters.
 */
export const DEAL_MARKS: Record<'good_deal' | 'fair' | 'expensive', string> = {
  good_deal: '▼',
  fair: '',
  expensive: '▲',
}

const DEAL_MARK: ExpressionSpecification = [
  'match',
  ['coalesce', ['get', 'deal'], 'none'],
  'good_deal',
  `${DEAL_MARKS.good_deal} `,
  'expensive',
  `${DEAL_MARKS.expensive} `,
  '',
]

const PRICE_TEXT: ExpressionSpecification = [
  'case',
  ['!=', ['get', 'price'], null],
  ['concat', DEAL_MARK, '₪', ['number-format', ['get', 'price'], {}]],
  '?',
]

const DEAL_COLOR: ExpressionSpecification = [
  'match',
  ['coalesce', ['get', 'deal'], 'none'],
  'good_deal',
  COLORS.good_deal,
  'fair',
  COLORS.fair,
  'expensive',
  COLORS.expensive,
  COLORS.none,
]

// A listing the filters keep only as "possible" (its ad does not say) is drawn faded
const FADED: ExpressionSpecification = ['case', ['to-boolean', ['get', 'possible']], 0.45, 1]

// The areas within 10, 15 and 20 minutes' walk of a gate: soft nested bands, darkest near
// campus, under the listings
export const walkAreaFill: LayerProps = {
  id: 'walk-area-fill',
  type: 'fill',
  paint: {
    'fill-color': COLORS.cluster,
    'fill-opacity': ['match', ['get', 'minutes'], 10, 0.11, 15, 0.08, 0.06],
  },
}

export const walkAreaLine: LayerProps = {
  id: 'walk-area-line',
  type: 'line',
  paint: {
    'line-color': COLORS.cluster,
    'line-opacity': 0.55,
    'line-width': 1.4,
    'line-dasharray': [3, 2],
  },
}

/** "15 min walk" written along each band's edge. */
export function walkAreaLabel(label: (minutes: number) => string): LayerProps {
  return {
    id: 'walk-area-label',
    type: 'symbol',
    layout: {
      'symbol-placement': 'line',
      'symbol-spacing': 420,
      'text-field': [
        'case',
        ['==', ['get', 'minutes'], 10],
        label(10),
        ['==', ['get', 'minutes'], 15],
        label(15),
        label(20),
      ],
      'text-font': FONT,
      'text-size': 11.5,
    },
    paint: {
      'text-color': COLORS.cluster,
      'text-halo-color': '#ffffff',
      'text-halo-width': 1.8,
    },
  }
}

// Groups of nearby listings: a bubble with their number and their average price
export const clusterLayer: LayerProps = {
  id: 'clusters',
  type: 'circle',
  filter: ['has', 'point_count'],
  paint: {
    'circle-color': COLORS.cluster,
    'circle-opacity': 0.92,
    'circle-radius': ['step', ['get', 'point_count'], 21, 20, 25, 100, 31],
    'circle-stroke-width': 3,
    'circle-stroke-color': 'rgba(255, 255, 255, 0.9)',
  },
}

export const clusterLabelLayer: LayerProps = {
  id: 'cluster-label',
  type: 'symbol',
  filter: ['has', 'point_count'],
  layout: {
    // "24" and, smaller underneath, the average price in thousands: "₪3.1k"
    'text-field': [
      'format',
      ['get', 'point_count_abbreviated'],
      { 'font-scale': 1 },
      '\n',
      {},
      [
        'case',
        ['>', ['get', 'priced'], 0],
        [
          'concat',
          '₪',
          [
            'to-string',
            ['/', ['round', ['/', ['/', ['get', 'price_sum'], ['get', 'priced']], 100]], 10],
          ],
          'k',
        ],
        '',
      ],
      { 'font-scale': 0.72 },
    ],
    'text-font': FONT,
    'text-size': 13,
    'text-line-height': 1.05,
    'text-allow-overlap': true,
  },
  paint: { 'text-color': '#ffffff' },
}

// What the cluster bubbles add up from their listings, for the average price
export const CLUSTER_PROPERTIES = {
  price_sum: ['+', ['coalesce', ['get', 'price'], 0]],
  priced: ['+', ['case', ['!=', ['get', 'price'], null], 1, 0]],
}

// Every listing as a small dot: always drawn, even where its pill has no room
export const dotLayer: LayerProps = {
  id: 'points',
  type: 'circle',
  filter: ['!', ['has', 'point_count']],
  paint: {
    'circle-color': DEAL_COLOR,
    'circle-radius': ['interpolate', ['linear'], ['zoom'], 12, 3.5, 17, 5],
    'circle-stroke-width': 1.5,
    'circle-stroke-color': '#ffffff',
    'circle-opacity': FADED,
    'circle-stroke-opacity': FADED,
  },
}

// The price pills, where they fit; good deals first when space is short
export const pillLayer: LayerProps = {
  id: 'pills',
  type: 'symbol',
  minzoom: PILLS_FROM_ZOOM,
  filter: ['!', ['has', 'point_count']],
  layout: {
    'icon-image': ['concat', 'pill-', ['coalesce', ['get', 'deal'], 'none']],
    'icon-text-fit': 'both',
    'text-field': PRICE_TEXT,
    'text-font': FONT,
    'icon-text-fit-padding': [2, 6, 2, 6],
    'text-size': 13,
    'symbol-sort-key': ['match', ['get', 'deal'], 'good_deal', 0, 'fair', 1, 'expensive', 2, 3],
    'icon-padding': 1,
  },
  paint: { 'text-color': '#ffffff', 'icon-opacity': FADED, 'text-opacity': FADED },
}

/** The selected or hovered listing and the assistant's picks: pills on top at every zoom. */
export function spotlightLayer(selectedId: number | null, hoveredId: number | null): LayerProps {
  const isSelected: ExpressionSpecification = [
    'any',
    ['==', ['get', 'id'], selectedId ?? -1],
    ['==', ['get', 'id'], hoveredId ?? -1],
  ]
  return {
    id: 'spotlight',
    type: 'symbol',
    layout: {
      'icon-image': ['case', isSelected, 'pill-selected', 'pill-highlighted'],
      'icon-text-fit': 'both',
      'text-field': PRICE_TEXT,
      'text-font': FONT,
      'icon-text-fit-padding': [3, 8, 3, 8],
      'text-size': ['case', isSelected, 15, 13.5],
      'icon-allow-overlap': true,
      'text-allow-overlap': true,
      'symbol-sort-key': ['case', isSelected, 1, 0],
    },
    paint: { 'text-color': '#ffffff' },
  }
}
