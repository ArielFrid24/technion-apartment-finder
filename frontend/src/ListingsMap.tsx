import type { Point } from 'geojson'
import type { GeoJSONSource } from 'maplibre-gl'
// MapLibre draws the map with the help of a background script (a "worker"). Vite cannot find
// that file by itself, so we ask Vite to package it and hand MapLibre its address.
import workerUrl from 'maplibre-gl/dist/maplibre-gl-worker.mjs?worker&url'
import { useEffect, useMemo, useRef, useState } from 'react'
import Map, {
  AttributionControl,
  Layer,
  Marker,
  NavigationControl,
  Source,
} from 'react-map-gl/maplibre'
import type { MapLayerMouseEvent, MapRef } from 'react-map-gl/maplibre'
import type { Destination, ListingPoint, ListingPoints, WalkAreas } from './api'
import { destinationName } from './format'
import {
  CLUSTER_PROPERTIES,
  MAX_ZOOM,
  addPillImages,
  clusterLabelLayer,
  clusterLayer,
  dotLayer,
  pillLayer,
  spotlightLayer,
  walkAreaFill,
  walkAreaLabel,
  walkAreaLine,
} from './mapStyle'
import { t } from './strings'

// A muted background map, so the listings are what stands out
const MAP_STYLE = 'https://tiles.openfreemap.org/styles/positron'
// Where the map opens: roughly the middle of the Technion campus
const TECHNION = { longitude: 35.0231, latitude: 32.7775 }
const WALK_LABEL = walkAreaLabel(t.walkMinutes)
// The layers a click can land on
const LISTING_LAYERS = ['points', 'pills', 'spotlight']

/** The part of the map in view, in degrees. */
export interface Bounds {
  west: number
  south: number
  east: number
  north: number
}

interface Props {
  listings: ListingPoints
  /** The places distances are measured to, drawn as labelled markers */
  destinations: Destination[]
  /** The areas within walking minutes of the gates; null hides them */
  walkAreas: WalkAreas | null
  selectedId: number | null
  /** The listing under the mouse, here or in the list */
  hoveredId: number | null
  /** Listings to pick out, such as the assistant's answer; the map zooms to show them */
  highlightedIds: number[]
  /** Flats kept in RooMate: a heart over each pin */
  savedIds: number[]
  /** A listing to fly to, picked outside the map (from the chat). `at` makes a second
   * click on the same listing fly again. */
  focus: { id: number; at: number; from?: 'deck' } | null
  /** One listing was clicked, or the empty map (null) */
  onSelect: (id: number | null) => void
  /** A group of listings that share one spot on the map was clicked */
  onSelectGroup: (group: ListingPoint[]) => void
  /** The mouse moved onto a listing (its id) or off it (null) */
  onHover: (id: number | null) => void
  /** The map came to rest showing this area */
  onBounds: (bounds: Bounds) => void
}

export default function ListingsMap({
  listings,
  destinations,
  walkAreas,
  selectedId,
  hoveredId,
  highlightedIds,
  savedIds,
  focus,
  onSelect,
  onSelectGroup,
  onHover,
  onBounds,
}: Props) {
  const mapRef = useRef<MapRef>(null)
  const [cursor, setCursor] = useState('')

  // The selected listing and the assistant's picks, drawn on top of everything and never
  // clustered: inside a cluster they would be hidden in its count
  const highlighted = useMemo<ListingPoints>(() => {
    const wanted = new Set(highlightedIds)
    return {
      type: 'FeatureCollection',
      features: listings.features.filter((feature) => wanted.has(feature.properties.id)),
    }
  }, [highlightedIds, listings])

  // The selected and hovered listings join the assistant's picks on top
  const spotlight = useMemo<ListingPoints>(() => {
    const extra = listings.features.filter(
      (feature) =>
        (feature.properties.id === selectedId || feature.properties.id === hoveredId) &&
        !highlightedIds.includes(feature.properties.id),
    )
    return { type: 'FeatureCollection', features: [...highlighted.features, ...extra] }
  }, [highlighted, highlightedIds, listings, selectedId, hoveredId])

  const pulse = useMemo(() => {
    if (focus?.from !== 'deck') return null
    const feature = listings.features.find((f) => f.properties.id === focus.id)
    if (!feature) return null
    const [lon, lat] = feature.geometry.coordinates
    return { key: focus.at, lon, lat }
  }, [focus, listings])

  const saved = useMemo(() => {
    const wanted = new Set(savedIds)
    return listings.features.filter((feature) => wanted.has(feature.properties.id))
  }, [savedIds, listings])

  const spotlightStyle = useMemo(
    () => spotlightLayer(selectedId, hoveredId),
    [selectedId, hoveredId],
  )

  function reportBounds() {
    const area = mapRef.current?.getBounds()
    if (area) {
      onBounds({
        west: area.getWest(),
        south: area.getSouth(),
        east: area.getEast(),
        north: area.getNorth(),
      })
    }
  }

  // When new listings are highlighted, move the map so all of them are in view
  useEffect(() => {
    const map = mapRef.current
    if (!map || highlightedIds.length === 0) return
    const coordinates = highlighted.features.map((feature) => feature.geometry.coordinates)
    if (coordinates.length === 0) return
    const lons = coordinates.map(([lon]) => lon)
    const lats = coordinates.map(([, lat]) => lat)
    map.fitBounds(
      [
        [Math.min(...lons), Math.min(...lats)],
        [Math.max(...lons), Math.max(...lats)],
      ],
      { padding: clearOfPanels(), maxZoom: 16, duration: 700 },
    )
  }, [highlighted, highlightedIds.length])

  // Fly to a listing picked in the chat or put on top in RooMate: a smooth zoom out, glide and
  // zoom in, ending with the listing in the middle of the space the panels leave free. RooMate's
  // flight is shorter, since it comes after every swipe
  useEffect(() => {
    const map = mapRef.current
    if (!map || !focus) return
    const feature = listings.features.find((f) => f.properties.id === focus.id)
    if (!feature) return
    const [longitude, latitude] = feature.geometry.coordinates
    const camera = {
      center: [longitude, latitude] as [number, number],
      // Close enough to see the street and the price labels, never further out than now
      zoom: Math.max(map.getZoom(), 16.5),
      padding: clearOfPanels(),
    }
    if (window.matchMedia('(prefers-reduced-motion: reduce)').matches) {
      map.jumpTo(camera)
    } else {
      const duration = focus.from === 'deck' ? 1000 : 1600
      map.flyTo({ ...camera, duration, curve: 1.6, essential: true })
    }
  }, [focus, listings])

  async function handleClick(event: MapLayerMouseEvent) {
    const feature = event.features?.[0]
    if (!feature) {
      onSelect(null)
      return
    }
    if (LISTING_LAYERS.includes(feature.layer.id)) {
      onSelect(feature.properties.id as number)
      return
    }
    // A cluster. Zoom in just far enough for it to split. If no zoom would split it, its
    // listings share one spot (the same building or street point), so list them instead.
    const map = mapRef.current
    if (!map) return
    const source = map.getSource('listings') as GeoJSONSource
    const clusterId = feature.properties.cluster_id as number
    let zoom: number
    try {
      zoom = await source.getClusterExpansionZoom(clusterId)
      // Listings no zoom would separate, or none the map can still reach from here: list them
      if (zoom > MAX_ZOOM || zoom <= map.getZoom()) {
        const leaves = await source.getClusterLeaves(clusterId, feature.properties.point_count, 0)
        onSelectGroup(leaves.map((leaf) => leaf.properties as ListingPoint))
        return
      }
    } catch (error) {
      // The map may have changed under the click (new data, a quick second click)
      console.warn('cluster click failed', error)
      return
    }
    const [longitude, latitude] = (feature.geometry as Point).coordinates
    map.easeTo({ center: [longitude, latitude], zoom, duration: 500 })
  }

  return (
    <Map
      ref={mapRef}
      initialViewState={{ ...TECHNION, zoom: 14.2 }}
      // Keeps the map position in the page address, so a view can be bookmarked or shared
      hash
      maxZoom={MAX_ZOOM}
      mapStyle={MAP_STYLE}
      workerUrl={workerUrl}
      // The map data's credit is required by its licence. It goes in the corner the panel does
      // not cover.
      attributionControl={false}
      interactiveLayerIds={['clusters', ...LISTING_LAYERS]}
      cursor={cursor}
      onClick={handleClick}
      onMouseEnter={() => setCursor('pointer')}
      onMouseLeave={() => {
        setCursor('')
        onHover(null)
      }}
      onMouseMove={(event) => {
        const feature = event.features?.[0]
        const over = feature && LISTING_LAYERS.includes(feature.layer.id) ? feature : null
        const id = over ? (over.properties.id as number) : null
        if (id !== hoveredId) onHover(id)
      }}
      onMoveEnd={reportBounds}
      onLoad={(event) => {
        reportBounds()
        addPillImages(event.target)
        // A style change can drop the images; add them back whenever one is missing
        event.target.on('styleimagemissing', () => addPillImages(event.target))
      }}
    >
      {walkAreas && (
        <Source id="walk-areas" type="geojson" data={walkAreas}>
          <Layer {...walkAreaFill} />
          <Layer {...walkAreaLine} />
          <Layer {...WALK_LABEL} />
        </Source>
      )}
      {/* Clustering stays on past the deepest zoom, so listings on one spot never hide each other */}
      <Source
        id="listings"
        type="geojson"
        data={listings}
        cluster
        clusterMaxZoom={MAX_ZOOM + 1}
        // The data must reach deeper than the clustering, or above zoom 18 (the default) the
        // clusters come from zoom-18 data and some can never be split by zooming
        maxzoom={MAX_ZOOM + 2}
        clusterRadius={50}
        clusterProperties={CLUSTER_PROPERTIES}
      >
        <Layer {...clusterLayer} />
        <Layer {...clusterLabelLayer} />
        <Layer {...dotLayer} />
        <Layer {...pillLayer} />
      </Source>
      <Source id="spotlight" type="geojson" data={spotlight}>
        <Layer {...spotlightStyle} />
      </Source>
      <AttributionControl position={t.dir === 'rtl' ? 'bottom-right' : 'bottom-left'} />
      <NavigationControl
        position={t.dir === 'rtl' ? 'bottom-left' : 'bottom-right'}
        showCompass={false}
      />
      {pulse && (
        // A ring on RooMate's card, so the eye finds it after the flight; a new card restarts it
        <Marker key={pulse.key} longitude={pulse.lon} latitude={pulse.lat} anchor="center">
          <span className="map-pulse" aria-hidden="true" />
        </Marker>
      )}
      {saved.map((feature) => (
        <Marker
          key={feature.properties.id}
          longitude={feature.geometry.coordinates[0]}
          latitude={feature.geometry.coordinates[1]}
          anchor="bottom"
          // Just above the price pill, which is centred on the spot
          offset={[0, -11]}
          style={{ pointerEvents: 'none' }}
        >
          <svg className="map-saved" viewBox="0 0 24 24" aria-hidden="true">
            <path d="M12 20.5 4.2 12.9a4.9 4.9 0 0 1 7-7l.8.8.8-.8a4.9 4.9 0 0 1 7 7z" />
          </svg>
        </Marker>
      ))}
      {destinations.map((destination) => (
        <Marker
          key={destination.id}
          longitude={destination.lon}
          latitude={destination.lat}
          anchor="bottom"
        >
          <div className="destination-marker">{destinationName(destination)}</div>
        </Marker>
      ))}
    </Map>
  )
}

/**
 * Room around the edges when the map moves to show listings: on a wide screen the chat and
 * the listing panel each cover about 420 pixels of one side; on a phone the sheet covers the
 * lower part of the screen.
 */
function clearOfPanels() {
  if (window.innerWidth > 900) {
    // The side panel's width varies (RooMate widens it); the listing panel opposite is 400px
    const side = document.querySelector('.side')?.getBoundingClientRect()
    const clear = side ? Math.round(side.width) + 40 : 440
    const onRight = !side || side.left > window.innerWidth / 2
    return { top: 80, bottom: 60, left: onRight ? 440 : clear, right: onRight ? clear : 440 }
  }
  return { top: 60, bottom: Math.round(window.innerHeight * 0.7) + 20, left: 40, right: 40 }
}
