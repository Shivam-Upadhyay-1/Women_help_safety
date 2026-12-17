// MapLibre map on OpenStreetMap-based tiles (OpenFreeMap, no key).
// Country and state border layers are removed: default OSM borders do not show
// India's borders as Indian law requires (workflow, Phase 2 caution).
import { forwardRef, useEffect, useImperativeHandle, useRef, useState } from 'react'
import * as maplibregl from 'maplibre-gl'
import 'maplibre-gl/dist/maplibre-gl.css'
// MapLibre 6 loads its worker from a separate file; vite.config.js copies it into public/.
maplibregl.setWorkerUrl('/maplibre-gl-worker.mjs')
// Start the map's background workers when the app loads. On a 4-core laptop they take about
// 3 s to start, which used to happen every time the map page opened.
maplibregl.prewarm()

// The API serves the style, tiles, fonts and icons from a local cache (backend/app/tiles.py),
// because the public tile server can take 10+ seconds per tile. If the API cannot serve the
// style, the public server is used directly.
const LOCAL_STYLE = '/v1/tiles/style'
const PUBLIC_STYLE = 'https://tiles.openfreemap.org/styles/dark'

function absolute(style) {
  const o = window.location.origin
  const abs = (u) => (typeof u === 'string' && u.startsWith('/') ? o + u : u)
  for (const src of Object.values(style.sources || {})) if (src.tiles) src.tiles = src.tiles.map(abs)
  style.glyphs = abs(style.glyphs)
  style.sprite = abs(style.sprite)
  return style
}

export const LEVEL_COLORS = {
  GREEN: '#4aa874', YELLOW: '#d2b232', ORANGE: '#de7c2e', RED: '#e0473b', WHITE: '#d7d7dc', PENDING: '#7c7c88',
}
export const CROWD_COLORS = {
  blocked: '#e0473b', busy: '#de7c2e', normal: '#4aa874', empty: '#5b8def', unknown: '#8a8a94',
}

let stylePromise = null
function loadStyle() {
  if (!stylePromise) {
    stylePromise = fetch(LOCAL_STYLE).then((r) => { if (!r.ok) throw new Error('local'); return r.json() })
      .then(absolute)
      .catch(() => fetch(PUBLIC_STYLE).then((r) => r.json()))
      .then((style) => {
        style.layers = style.layers.filter((l) => l['source-layer'] !== 'boundary')
        return style
      }).catch((e) => { stylePromise = null; throw e })
  }
  return stylePromise
}
// Start fetching the style as soon as the app loads, not when the map page opens.
loadStyle().catch(() => {})

const empty = { type: 'FeatureCollection', features: [] }
const PERSON_COLORS = { share: '#5b8def', sos: '#e0473b' }
// Pan limits: the area's box plus a margin; no limits when no box is given (the Live page shows any area).
const limitsOf = (b) => (b ? [[b[0] - 0.15, b[1] - 0.15], [b[2] + 0.15, b[3] + 0.15]] : null)

function dotEl(cls, label) {
  const el = document.createElement('div')
  el.className = cls
  if (label) el.title = label
  return el
}

const MapView = forwardRef(function MapView(
  { center, bounds, user, markers = [], routes = [], selectedRoute, crowd = [], escapePath, places = [],
    shares = [], people = [], onPersonClick, onLongPress, onMapClick, onMarkerClick, onPlaceClick, onRouteClick, className = '' }, ref) {
  const box = useRef(null)
  const map = useRef(null)
  const dom = useRef({ user: null, markers: [], places: [], shares: [], people: [] })
  const [ready, setReady] = useState(false)
  const [error, setError] = useState(null)
  const cb = useRef({})
  cb.current = { onLongPress, onMapClick, onRouteClick, onPersonClick }

  useImperativeHandle(ref, () => ({
    flyTo: (lon, lat, zoom = 15) => map.current?.flyTo({ center: [lon, lat], zoom, speed: 1.6 }),
    fit: (coords, pad = 80) => {
      if (!map.current || !coords?.length) return
      const b = coords.reduce((bb, c) => bb.extend(c), new maplibregl.LngLatBounds(coords[0], coords[0]))
      map.current.fitBounds(b, { padding: pad, maxZoom: 16, duration: 600 })
    },
    bbox: () => {
      const b = map.current?.getBounds()
      return b ? [b.getWest(), b.getSouth(), b.getEast(), b.getNorth()] : null
    },
  }))

  useEffect(() => {
    let disposed = false
    loadStyle().then((style) => {
      if (disposed || !box.current) return
      const m = new maplibregl.Map({
        container: box.current, style, center, zoom: 13, attributionControl: false,
        maxBounds: limitsOf(bounds), dragRotate: false, pitchWithRotate: false,
        fadeDuration: 0,
      })
      m.addControl(new maplibregl.AttributionControl({ compact: true,
        customAttribution: '© <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noreferrer">OpenStreetMap contributors</a> · <a href="https://openfreemap.org" target="_blank" rel="noreferrer">OpenFreeMap</a>' }), 'bottom-right')
      m.addControl(new maplibregl.NavigationControl({ showCompass: false }), 'top-right')
      m.touchZoomRotate.disableRotation()
      const setup = () => {
        if (m.getSource('routes')) return
        m.addSource('crowd', { type: 'geojson', data: empty })
        m.addLayer({ id: 'crowd-fill', type: 'fill', source: 'crowd', paint: { 'fill-color': ['get', 'color'], 'fill-opacity': 0.28 } })
        m.addLayer({ id: 'crowd-line', type: 'line', source: 'crowd', paint: { 'line-color': ['get', 'color'], 'line-width': 1.2 } })
        m.addSource('routes', { type: 'geojson', data: empty })
        m.addLayer({ id: 'routes-casing', type: 'line', source: 'routes', layout: { 'line-join': 'round', 'line-cap': 'round' },
          paint: { 'line-color': '#08080a', 'line-width': ['case', ['get', 'selected'], 10, 7] } })
        m.addLayer({ id: 'routes-line', type: 'line', source: 'routes', layout: { 'line-join': 'round', 'line-cap': 'round' },
          paint: { 'line-color': ['get', 'color'], 'line-width': ['case', ['get', 'selected'], 6, 3.5],
            'line-opacity': ['case', ['get', 'removed'], 0.35, ['get', 'selected'], 1, 0.75],
            'line-dasharray': ['case', ['get', 'white'], ['literal', [1.5, 1.2]], ['literal', [1, 0]]] } })
        // People I follow on the Live page: planned route (dashed) under the path taken (solid).
        m.addSource('people', { type: 'geojson', data: empty })
        m.addLayer({ id: 'people-route', type: 'line', source: 'people', filter: ['==', ['get', 'part'], 'route'],
          layout: { 'line-join': 'round', 'line-cap': 'round' },
          paint: { 'line-color': ['get', 'color'], 'line-width': 3, 'line-opacity': ['case', ['get', 'selected'], 0.7, 0.35],
            'line-dasharray': ['literal', [1.2, 1.4]] } })
        m.addLayer({ id: 'people-trail-casing', type: 'line', source: 'people', filter: ['==', ['get', 'part'], 'trail'],
          layout: { 'line-join': 'round', 'line-cap': 'round' },
          paint: { 'line-color': '#08080a', 'line-width': ['case', ['get', 'selected'], 8, 6] } })
        m.addLayer({ id: 'people-trail', type: 'line', source: 'people', filter: ['==', ['get', 'part'], 'trail'],
          layout: { 'line-join': 'round', 'line-cap': 'round' },
          paint: { 'line-color': ['get', 'color'], 'line-width': ['case', ['get', 'selected'], 5, 3.5],
            'line-opacity': ['case', ['get', 'selected'], 1, 0.6] } })
        m.addSource('escape', { type: 'geojson', data: empty })
        m.addLayer({ id: 'escape-casing', type: 'line', source: 'escape', layout: { 'line-join': 'round', 'line-cap': 'round' },
          paint: { 'line-color': '#ffffff', 'line-width': 9 } })
        m.addLayer({ id: 'escape-line', type: 'line', source: 'escape', layout: { 'line-join': 'round', 'line-cap': 'round' },
          paint: { 'line-color': '#4aa874', 'line-width': 5 } })
        m.on('click', 'routes-line', (e) => cb.current.onRouteClick?.(e.features?.[0]?.properties?.id))
        m.on('mouseenter', 'routes-line', () => { m.getCanvas().style.cursor = 'pointer' })
        m.on('mouseleave', 'routes-line', () => { m.getCanvas().style.cursor = '' })
        setReady(true)
      }
      if (m.isStyleLoaded()) setup(); else m.once('style.load', setup)
      // The map page is hidden, not removed, when another page is open: redraw at the right size when shown.
      const ro = new ResizeObserver(() => { if (box.current?.offsetWidth) m.resize() })
      ro.observe(box.current)
      m.once('remove', () => ro.disconnect())
      // Long-press (touch or mouse hold), or right-click, drops a marker.
      let timer = null, start = null
      const fire = (lngLat) => cb.current.onLongPress?.(lngLat.lng, lngLat.lat)
      const startPress = (e) => {
        start = e.point
        clearTimeout(timer)
        timer = setTimeout(() => fire(e.lngLat), 600)
      }
      const cancelPress = (e) => {
        if (!start || !e?.point || Math.hypot(e.point.x - start.x, e.point.y - start.y) > 8) clearTimeout(timer)
      }
      m.on('mousedown', startPress); m.on('touchstart', startPress)
      m.on('mouseup', () => clearTimeout(timer)); m.on('touchend', () => clearTimeout(timer))
      m.on('mousemove', cancelPress); m.on('touchmove', cancelPress); m.on('dragstart', () => clearTimeout(timer))
      m.on('contextmenu', (e) => { clearTimeout(timer); fire(e.lngLat) })
      m.on('click', (e) => cb.current.onMapClick?.(e.lngLat.lng, e.lngLat.lat))
      map.current = m
    }).catch(() => setError('The map could not load. Check your connection; saved places and SOS still work.'))
    return () => { disposed = true; map.current?.remove(); map.current = null }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  // The area can change (Bengaluru, Haryana …): keep the pan limits in step.
  useEffect(() => {
    if (!ready) return
    map.current.setMaxBounds(limitsOf(bounds))
  }, [ready, bounds?.join(',')]) // eslint-disable-line react-hooks/exhaustive-deps

  // Routes
  useEffect(() => {
    if (!ready) return
    const features = routes.map((r) => ({
      type: 'Feature',
      properties: { id: r.id, color: LEVEL_COLORS[r.level || 'PENDING'], selected: r.id === selectedRoute,
        removed: !!r.removed, white: r.level === 'WHITE' },
      geometry: { type: 'LineString', coordinates: r.coords },
    }))
    features.sort((a, b) => (a.properties.selected ? 1 : 0) - (b.properties.selected ? 1 : 0))
    map.current.getSource('routes').setData({ type: 'FeatureCollection', features })
  }, [ready, routes, selectedRoute])

  // Crowd cells
  useEffect(() => {
    if (!ready) return
    map.current.getSource('crowd').setData({ type: 'FeatureCollection', features: crowd.map((c) => ({
      type: 'Feature', properties: { color: CROWD_COLORS[c.level] || CROWD_COLORS.unknown },
      geometry: { type: 'Polygon', coordinates: [[...c.boundary, c.boundary[0]]] } })) })
  }, [ready, crowd])

  // Escape path
  useEffect(() => {
    if (!ready) return
    map.current.getSource('escape').setData(escapePath?.length > 1
      ? { type: 'Feature', properties: {}, geometry: { type: 'LineString', coordinates: escapePath } } : empty)
  }, [ready, escapePath])

  // User position
  useEffect(() => {
    if (!ready) return
    dom.current.user?.remove(); dom.current.user = null
    if (user) {
      dom.current.user = new maplibregl.Marker({ element: dotEl(`map-user${user.manual ? ' manual' : ''}`, 'You') })
        .setLngLat([user.lon, user.lat]).addTo(map.current)
    }
  }, [ready, user?.lon, user?.lat, user?.manual])

  // Saved markers
  useEffect(() => {
    if (!ready) return
    dom.current.markers.forEach((m) => m.remove())
    dom.current.markers = markers.map((mk) => {
      const el = dotEl('map-marker', mk.name)
      el.addEventListener('click', (e) => { e.stopPropagation(); onMarkerClick?.(mk) })
      return new maplibregl.Marker({ element: el, anchor: 'bottom' }).setLngLat([mk.lon, mk.lat]).addTo(map.current)
    })
  }, [ready, markers, onMarkerClick])

  // Safe places
  useEffect(() => {
    if (!ready) return
    dom.current.places.forEach((m) => m.remove())
    dom.current.places = places.map((p, i) => {
      const el = dotEl(`map-place${p.selected ? ' on' : ''}`, p.name)
      el.textContent = p.n ?? i + 1
      el.addEventListener('click', (e) => { e.stopPropagation(); onPlaceClick?.(p) })
      return new maplibregl.Marker({ element: el }).setLngLat([p.lon, p.lat]).addTo(map.current)
    })
  }, [ready, places, onPlaceClick])

  // People I follow (Live page): route + trail lines, a dot for where they are, a flag for where they are going.
  useEffect(() => {
    if (!ready) return
    const features = []
    for (const p of people) {
      const color = p.kind === 'sos' ? PERSON_COLORS.sos : PERSON_COLORS.share
      if (p.route?.length > 1) features.push({ type: 'Feature', properties: { part: 'route', color, selected: !!p.selected }, geometry: { type: 'LineString', coordinates: p.route } })
      if (p.trail?.length > 1) features.push({ type: 'Feature', properties: { part: 'trail', color, selected: !!p.selected }, geometry: { type: 'LineString', coordinates: p.trail } })
    }
    map.current.getSource('people').setData({ type: 'FeatureCollection', features })
    dom.current.people.forEach((mk) => mk.remove())
    dom.current.people = []
    for (const p of people) {
      const at = p.position ? [p.position.lon, p.position.lat] : p.trail?.[p.trail.length - 1]
      if (at) {
        const el = dotEl(`map-share${p.kind === 'sos' ? ' sos' : ''}${p.stale || !p.position ? ' stale' : ''}${p.selected ? ' on' : ''}`, p.owner)
        el.textContent = (p.owner || '?').slice(0, 1).toUpperCase()
        el.addEventListener('click', (e) => { e.stopPropagation(); cb.current.onPersonClick?.(p.id) })
        dom.current.people.push(new maplibregl.Marker({ element: el }).setLngLat(at).addTo(map.current))
      }
      if (p.destination) {
        dom.current.people.push(new maplibregl.Marker({ element: dotEl('map-dest', p.dest_name || 'Destination'), anchor: 'bottom' })
          .setLngLat(p.destination).addTo(map.current))
      }
    }
  }, [ready, people])

  // People who share their location with me
  useEffect(() => {
    if (!ready) return
    dom.current.shares.forEach((m) => m.remove())
    dom.current.shares = shares.filter((s) => s.lon != null).map((s) => {
      const el = dotEl(`map-share${s.stale ? ' stale' : ''}`, s.owner)
      el.textContent = (s.owner || '?').slice(0, 1).toUpperCase()
      return new maplibregl.Marker({ element: el }).setLngLat([s.lon, s.lat]).addTo(map.current)
    })
  }, [ready, shares])

  return (
    <div className={`map-canvas ${className}`}>
      <div ref={box} className="map-gl" />
      {!ready && !error && <div className="map-msg">Loading map…</div>}
      {error && <div className="map-msg">{error}</div>}
    </div>
  )
})

export default MapView
