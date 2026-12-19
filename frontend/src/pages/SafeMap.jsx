import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Icon } from '../components/Icon.jsx'
import MapView, { CROWD_COLORS, LEVEL_COLORS } from '../components/MapView.jsx'
import { Badge, Cta, Notice, PageHead } from '../components/ui.jsx'
import { ApiError, del, deviceId, get, onLive, patch, post, setUser, useAuth } from '../lib/api.js'
import { refreshMyShare, useMyShare } from '../lib/live.js'
import { onRouteRequest, takeRoute } from '../lib/nav.js'
import { useArea } from '../lib/areas.js'
import { distanceM, distanceToLine, fmtDistance, fmtDuration, useLocation } from '../lib/location.js'

const MODES = [
  { id: 'walk', label: 'Walk' },
  { id: 'two_wheeler', label: 'Two-wheeler' },
  { id: 'drive', label: 'Drive' },
]
const LABEL_WORDS = { SHORTEST: 'Shortest', BEST: 'Best', SAFEST: 'Safest of these' }
const CROWD_WORDS = { blocked: 'Cannot move', busy: 'Busy', normal: 'Normal', empty: 'Empty', unknown: 'Unknown' }
const REPORTS = [
  { level: 'empty', label: 'Empty' }, { level: 'normal', label: 'Normal' },
  { level: 'busy', label: 'Busy' }, { level: 'cant_move', label: "Can't move" },
]

export default function SafeMap({ config, requireSignIn, toast }) {
  const auth = useAuth()
  const mapRef = useRef(null)
  const [trip, setTrip] = useState(null)
  const loc = useLocation({ watch: !!trip })
  const [needPos, setNeedPos] = useState(null)
  const [pickingPos, setPickingPos] = useState(false)
  const [mode, setMode] = useState('walk')
  const [panel, setPanel] = useState('route')
  const [query, setQuery] = useState('')
  const [results, setResults] = useState([])
  const [dest, setDest] = useState(null)
  const [destCrowd, setDestCrowd] = useState(null)
  const [routeSet, setRouteSet] = useState(null)
  const [scores, setScores] = useState({})
  const [scoreNote, setScoreNote] = useState(null)
  const [routeError, setRouteError] = useState(null)
  const [loadingRoutes, setLoadingRoutes] = useState(false)
  const [selected, setSelected] = useState(null)
  const [markers, setMarkers] = useState([])
  const [draft, setDraft] = useState(null)
  const [places, setPlaces] = useState(null)
  const [placeSel, setPlaceSel] = useState(null)
  const [crowdOn, setCrowdOn] = useState(false)
  const [crowdCells, setCrowdCells] = useState([])
  const [plan, setPlan] = useState(null)
  const [planBusy, setPlanBusy] = useState(false)
  const [offRoute, setOffRoute] = useState(false)
  const [rateTrip, setRateTrip] = useState(null)
  const [offlineVenues, setOfflineVenues] = useState(() => JSON.parse(localStorage.getItem('haven.venues') || '[]'))
  const [online, setOnline] = useState(navigator.onLine)
  // Without GPS, start from the position this phone is already sharing (fresh in the last 2 minutes).
  // Memoised: effects depend on pos, so it must stay the same object between renders.
  const myShareFix = useMyShare()
  const last = myShareFix.last
  const sharedPos = useMemo(() => (last && Date.now() - last.at < 120000
    ? { lon: last.lon, lat: last.lat, accuracy: last.accuracy, at: last.at, shared: true } : null), [last])
  const pos = loc.pos || sharedPos
  const { areas, area, pick } = useArea(config, pos)
  const myShare = myShareFix

  // ---------------- location: asked only when needed ----------------
  function needLocation(why) {
    if (pos) return true
    setNeedPos(why)
    return false
  }
  useEffect(() => { if (pos && needPos) setNeedPos(null) }, [pos, needPos])
  useEffect(() => {
    const on = () => setOnline(true), off = () => setOnline(false)
    window.addEventListener('online', on); window.addEventListener('offline', off)
    return () => { window.removeEventListener('online', on); window.removeEventListener('offline', off) }
  }, [])

  // ---------------- markers (task 2.3) ----------------
  const loadMarkers = useCallback(() => {
    if (!auth.token) { setMarkers([]); return }
    get('/v1/markers').then((r) => setMarkers(r.markers)).catch(() => {})
  }, [auth.token])
  useEffect(loadMarkers, [loadMarkers])

  async function saveMarker() {
    if (!auth.token) { requireSignIn('Sign in to save places. They stay saved after you close the app.'); return }
    try {
      if (draft.id) await patch(`/v1/markers/${draft.id}`, { name: draft.name, lon: draft.lon, lat: draft.lat })
      else await post('/v1/markers', { name: draft.name, lon: draft.lon, lat: draft.lat })
      setDraft(null); loadMarkers()
    } catch (e) { toast(e.message) }
  }
  async function deleteMarker() {
    try { await del(`/v1/markers/${draft.id}`); setDraft(null); loadMarkers() } catch (e) { toast(e.message) }
  }

  // ---------------- search (task 2.2) ----------------
  useEffect(() => {
    if (query.trim().length < 2 || (dest && query === dest.name)) { setResults([]); return }
    const ctl = new AbortController()
    // This city's places come back in a few ms; address matches from the outside service are
    // added when they arrive, so the list never waits on the slow part.
    const t = setTimeout(() => {
      const base = `/v1/search?q=${encodeURIComponent(query.trim())}${pos ? `&lon=${pos.lon}&lat=${pos.lat}` : ''}`
      let local = []
      const merge = (a, b) => {
        const seen = new Set()
        return [...a, ...b].filter((r) => {
          const k = `${r.name.toLowerCase()}|${r.lon.toFixed(4)}|${r.lat.toFixed(4)}`
          return seen.has(k) ? false : seen.add(k)
        }).slice(0, 8)
      }
      get(`${base}&part=local`, { signal: ctl.signal })
        .then((r) => { local = r.results; setResults((cur) => merge(local, cur.filter((x) => x.source !== 'osm'))) })
        .catch(() => {})
      get(`${base}&part=remote`, { signal: ctl.signal })
        .then((r) => setResults(() => merge(local, r.results))).catch(() => {})
    }, 200)
    return () => { clearTimeout(t); ctl.abort() }
  }, [query, pos, dest])

  function chooseDest(d) {
    setDest(d); setQuery(d.name); setResults([]); setRouteSet(null); setScores({}); setRouteError(null)
    setDestCrowd(null)
    mapRef.current?.flyTo(d.lon, d.lat, 15)
    if (pos) checkDestCrowd(d)
  }

  async function checkDestCrowd(d) {   // Case A
    try {
      const r = await post('/v1/crowd/alternatives', { user: [pos.lon, pos.lat], destination: [d.lon, d.lat], kind: d.kind || null })
      setDestCrowd(r.destination_level === 'busy' || r.destination_level === 'blocked' ? r : null)
    } catch { /* optional */ }
  }

  // ---------------- routes (Phases 3 and 5) ----------------
  async function findRoutes(to = dest, m = mode) {
    if (!to) return
    if (!needLocation('Haven needs your location to plan a route from where you are.')) return
    setLoadingRoutes(true); setRouteError(null); setScores({}); setScoreNote(null); setSelected(null); setPlan(null)
    try {
      const rs = await post('/v1/routes', { origin: [pos.lon, pos.lat], destination: [to.lon, to.lat], mode: m })
      setRouteSet(rs)                                            // drawn at once, grey
      setSelected(rs.routes[0]?.id)
      mapRef.current?.fit([[pos.lon, pos.lat], ...rs.routes.flatMap((r) => r.coords.filter((_, i) => i % 10 === 0))])
      setLoadingRoutes(false)
      const sc = await get(`/v1/routes/${rs.id}/scores`)        // colours added when scores arrive
      setScores(Object.fromEntries(sc.scores.map((x) => [x.id, x]))); setScoreNote(sc.note)
      if (sc.routes.length > rs.routes.length) setRouteSet({ ...rs, routes: sc.routes })
      const pick = sc.scores.find((x) => x.labels?.includes('SAFEST') && !x.removed) || sc.scores.find((x) => !x.removed)
      if (pick) setSelected(pick.id)
    } catch (e) {
      setLoadingRoutes(false)
      setRouteError(e.message)
    }
  }

  // "Go here" from the companion: open walking routes to that place (the page stays mounted, so listen too).
  const [pendingRoute, setPendingRoute] = useState(() => takeRoute())
  useEffect(() => onRouteRequest(() => setPendingRoute(takeRoute())), [])
  useEffect(() => {
    if (!pendingRoute) return
    const d = { name: pendingRoute.name, lon: pendingRoute.lon, lat: pendingRoute.lat, kind: pendingRoute.kind }
    setPanel('route'); setMode('walk'); chooseDest(d)
    if (pos) { findRoutes(d, 'walk'); setPendingRoute(null) }
    else setNeedPos('Haven needs your location to show the walking route to ' + d.name + '.')
  }, [pendingRoute, pos?.lon]) // eslint-disable-line react-hooks/exhaustive-deps

  const drawn = useMemo(() => (routeSet?.routes || []).map((r) => ({
    id: r.id, coords: r.coords, level: scores[r.id]?.level, removed: scores[r.id]?.removed,
  })), [routeSet, scores])

  const ordered = useMemo(() => {
    const rs = routeSet?.routes || []
    const rank = (r) => { const l = scores[r.id]?.labels || []; return l.includes('SAFEST') ? 0 : l.includes('BEST') ? 1 : l.includes('SHORTEST') ? 2 : 3 }
    return [...rs].sort((a, b) => (scores[a.id]?.removed ? 1 : 0) - (scores[b.id]?.removed ? 1 : 0) || rank(a) - rank(b))
  }, [routeSet, scores])

  // ---------------- trips: live position, off-route warning, rating ----------------
  async function startTrip(route) {
    let id = null
    if (auth.token) {
      const destination = dest ? { name: dest.name, lon: dest.lon, lat: dest.lat } : null
      try { id = (await post('/v1/trips', { mode, coords: route.coords, destination })).id } catch { /* trip still works */ }
    }
    if (!loc.pos?.manual) loc.request()
    setTrip({ id, route, track: [], started: Date.now() }); setOffRoute(false)
    toast(id ? 'Trip started. At the end you can say how it felt.' : 'Trip started. Sign in to rate trips and get alerts on your route.')
  }
  useEffect(() => {
    if (!trip || !pos) return
    setOffRoute(distanceToLine([pos.lon, pos.lat], trip.route.coords) > (config?.off_route_warn_m || 50))
    if (!pos.manual) trip.track.push({ lon: pos.lon, lat: pos.lat, accuracy: pos.accuracy ?? 999 })
  }, [pos?.lon, pos?.lat]) // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    if (!trip?.id) return
    const t = setInterval(() => {
      const pts = trip.track.splice(0)
      if (pts.length) post(`/v1/trips/${trip.id}/track`, { points: pts }).catch(() => {})
    }, 20000)
    return () => clearInterval(t)
  }, [trip])
  async function endTrip() {
    const t = trip
    setTrip(null); setOffRoute(false)
    if (t?.id) {
      const pts = t.track.splice(0)
      try {
        if (pts.length) await post(`/v1/trips/${t.id}/track`, { points: pts })
        const r = await post(`/v1/trips/${t.id}/end`)
        if (r.share_ended) { refreshMyShare(); toast('Trip ended. Your contacts can no longer see you.') }
        setRateTrip(t.id)
      } catch { /* ignore */ }
    }
  }
  // Share this trip (route, destination and live position) with everyone in the trusted circle.
  const [sharingTrip, setSharingTrip] = useState(false)
  async function shareTrip() {
    if (!auth.token || !trip?.id) { requireSignIn('Sign in to share your trip with your trusted circle.'); return }
    if (!auth.user?.consent_location) {
      const ok = window.confirm('Share your live location and this route?\n\nOnly people in your trusted circle who have a Haven account can see it, ' +
        'until the trip ends. Afterwards only you keep a record of the route, for 30 days.')
      if (!ok) return
      setUser(await post('/v1/me/consent', { location: true }))
    }
    setSharingTrip(true)
    try {
      const { contacts } = await get('/v1/contacts')
      if (!contacts.length) { toast('Add people to your trusted circle first.'); return }
      const minutes = Math.min(config?.sharing?.max_minutes || 1440, Math.max(60, Math.ceil((trip.route.duration_s || 0) * 2 / 60)))
      const r = await post('/v1/shares', { contact_ids: contacts.map((c) => c.id), minutes, trip_id: trip.id })
      refreshMyShare()
      toast(r.in_app_viewers
        ? `${r.in_app_viewers} ${r.in_app_viewers === 1 ? 'person' : 'people'} can follow your trip on their Live page.`
        : 'Nobody in your circle has a Haven account yet, so they got an email with your location instead.')
    } catch (e) { toast(e.message) } finally { setSharingTrip(false) }
  }
  async function sendRating(score) {
    try {
      const r = await post('/v1/ratings', { trip_id: rateTrip, score })
      toast(`Thank you. Your rating was added to ${r.cells_rated} stretches you walked.`)
    } catch (e) { toast(e.message) }
    setRateTrip(null)
  }

  // ---------------- crowd map and escape (Phases 7 and 8) ----------------
  const refreshCrowd = useCallback(async () => {
    const b = area?.bbox
    if (!b) return
    try { setCrowdCells((await get(`/v1/crowd?bbox=${b.join(',')}`)).cells) } catch { /* keep last */ }
  }, [area?.key]) // eslint-disable-line react-hooks/exhaustive-deps
  // Moving into another area (or picking it) brings the map there.
  const firstArea = useRef(area.key)
  useEffect(() => {
    if (firstArea.current === area.key) return
    firstArea.current = area.key
    mapRef.current?.flyTo(area.center[0], area.center[1], 12)
  }, [area.key]) // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    if (!crowdOn) return
    refreshCrowd()
    const t = setInterval(refreshCrowd, (config?.recheck_seconds || 30) * 1000)
    return () => clearInterval(t)
  }, [crowdOn, refreshCrowd, config])

  useEffect(() => onLive((m) => {     // alerts pushed by the server (task 7.6)
    if (m.type === 'route_alert') { toast(m.text); if (crowdOn) refreshCrowd() }
    if (m.type === 'watch') toast(m.text)
  }), [crowdOn, refreshCrowd, toast])

  async function escapePlan(current = null) {
    if (!needLocation('Haven needs your location to find a way out of the crowd.')) return
    setPlanBusy(true)
    try {
      const r = await post('/v1/crowd/escape', { lon: pos.lon, lat: pos.lat, device: deviceId(), current })
      setPlan(r)
      if (!current && r.path?.length) mapRef.current?.fit([[pos.lon, pos.lat], ...r.path])
    } catch (e) {
      setPlan({ error: e.message, offline: e instanceof ApiError && e.status === 0 })
    }
    setPlanBusy(false)
  }
  useEffect(() => {   // recheck every 30 s; the server only switches for the reasons in section 10
    if (!plan?.place) return
    const t = setInterval(() => escapePlan({ place_key: plan.place.key, choice: plan.place.choice }),
      (plan.recheck_seconds || 30) * 1000)
    return () => clearInterval(t)
  }, [plan?.place?.key]) // eslint-disable-line react-hooks/exhaustive-deps

  // Keep venue exits and relief places on the phone when near a known venue (task 8.8)
  const venueKey = pos ? `${Math.round(pos.lat * 200)}:${Math.round(pos.lon * 200)}` : ''
  useEffect(() => {
    if (!pos || !online) return
    const t = setTimeout(() => {
      get(`/v1/venues/near?lon=${pos.lon}&lat=${pos.lat}`).then((r) => {
        if (r.venues.length) { localStorage.setItem('haven.venues', JSON.stringify(r.venues)); setOfflineVenues(r.venues) }
      }).catch(() => {})
    }, 1500)
    return () => clearTimeout(t)
  }, [venueKey, online]) // eslint-disable-line react-hooks/exhaustive-deps

  const myCell = useMemo(() => {
    if (!pos || !crowdCells.length) return null
    const near = crowdCells.filter((c) => distanceM([pos.lon, pos.lat], c.boundary[0]) < 250)
    const rank = { blocked: 0, busy: 1 }
    return near.sort((a, b) => (rank[a.level] ?? 2) - (rank[b.level] ?? 2))[0] || null
  }, [pos, crowdCells])

  // ---------------- places to wait (task 4.6) ----------------
  async function findPlaces() {
    setPanel('places')
    if (!needLocation('Haven needs your location to find places near you.')) return
    setPlaces(null)
    try {
      const r = await post('/v1/places/safe', { lon: pos.lon, lat: pos.lat })
      setPlaces(r)
      if (r.places.length) mapRef.current?.fit([[pos.lon, pos.lat], ...r.places.slice(0, 6).map((p) => [p.lon, p.lat])])
    } catch (e) { setPlaces({ error: e.message, places: [] }) }
  }

  // ---------------- reports (Phase 6) ----------------
  async function report(type, level) {
    if (!auth.token) { requireSignIn('Sign in to send reports. Reports are never shown with your name.'); return }
    if (!needLocation('Reports are only accepted from people near the place, so Haven needs your location.')) return
    try {
      const r = await post('/v1/reports', { type, level, lon: pos.lon, lat: pos.lat, reporter_lon: pos.lon, reporter_lat: pos.lat })
      if (type === 'crowd') toast(r.cell_level === 'unknown'
        ? 'Thank you. Your report is counted; the map changes when another person nearby reports the same.'
        : `Thank you. This area now shows: ${CROWD_WORDS[r.cell_level] || r.cell_level}.`)
      else if (type === 'danger') toast(`Thank you. ${r.effect}. If you are in danger now, call 112.`)
      else toast('Thank you. The broken light was noted.')
      if (crowdOn) refreshCrowd()
    } catch (e) { toast(e.message) }
  }

  // ---------------- map events ----------------
  const onLongPress = useCallback((lon, lat) => setDraft({ name: '', lon, lat }), [])
  const onMapClick = useCallback((lon, lat) => {
    if (pickingPos) { loc.setManual(lon, lat); setPickingPos(false) }
  }, [pickingPos]) // eslint-disable-line react-hooks/exhaustive-deps
  const onMarkerClick = useCallback((m) => setDraft({ ...m }), [])
  const onPlaceClick = useCallback((p) => setPlaceSel(p.id), [])

  const placeDots = useMemo(() => (places?.places || []).map((p, i) => ({ ...p, n: i + 1, selected: p.id === placeSel })), [places, placeSel])

  return (
    <div className="page page-map">
      <PageHead eyebrow={`Safe map / ${config?.city || 'Bengaluru'} // live`} hl="Safe" title="map"
        sub="Routes, places to wait, and crowds. Colours always come with words, and every suggestion shows its reasons." />

      <div className="map-layout">
        <div className="map-wrap">
          <MapView ref={mapRef} center={area.center} bounds={area.bbox}
            user={pos} markers={markers} routes={drawn} selectedRoute={selected} crowd={crowdOn ? crowdCells : []}
            escapePath={plan?.path} places={panel === 'places' ? placeDots : []}
            onLongPress={onLongPress} onMapClick={onMapClick} onMarkerClick={onMarkerClick} onPlaceClick={onPlaceClick}
            onRouteClick={setSelected} />

          <div className="map-tools">
            {areas.length > 1 && (
              <div className="area-switch" role="group" aria-label="Area">
                {areas.map((a) => (
                  <button key={a.key} className={`map-chip ${a.key === area.key ? 'on' : ''}`}
                    onClick={() => { pick(a.key); mapRef.current?.flyTo(a.center[0], a.center[1], 12) }}>{a.name}</button>
                ))}
              </div>
            )}
            <button className={`map-chip ${crowdOn ? 'on' : ''}`} onClick={() => setCrowdOn((v) => !v)}>
              <Icon name="crowd" size={15} /> Crowd map
            </button>
            <button className="map-chip" onClick={() => (pos ? mapRef.current?.flyTo(pos.lon, pos.lat, 16) : setNeedPos('Show where you are on the map.'))}>
              <Icon name="pin" size={15} /> My location
            </button>
          </div>

          {crowdOn && (
            <ul className="map-legend">
              {Object.entries(CROWD_WORDS).map(([k, w]) => (
                <li key={k}><span className="lg" style={{ background: CROWD_COLORS[k] }} />{w}</li>
              ))}
            </ul>
          )}
          {trip && (
            <div className={`trip-bar ${offRoute ? 'off' : ''}`}>
              <div>
                <strong>{offRoute ? 'You have left the route' : 'On your route'}</strong>
                <span>{offRoute ? 'Go back to the coloured line, or ask for a new route.' : `${fmtDistance(trip.route.distance_m)} · ${fmtDuration(trip.route.duration_s)}`}</span>
              </div>
              <div className="btn-row">
                {offRoute && <button className="btn btn-ghost" onClick={() => findRoutes()}>New route</button>}
                {trip.id && !myShare.share && <button className="btn btn-ghost" disabled={sharingTrip} onClick={shareTrip}>{sharingTrip ? 'Sharing…' : 'Share with my circle'}</button>}
                {myShare.share && <span className="small trip-shared">{myShare.share.kind === 'sos' ? 'SOS: shared live' : 'Shared live'}</span>}
                <button className="btn btn-primary" onClick={endTrip}>End trip</button>
              </div>
            </div>
          )}
          {pickingPos && <div className="map-hint">Tap the map where you are.</div>}
        </div>

        <aside className="map-panel">
          {needPos && (
            <div className="loc-ask">
              <strong>{needPos}</strong>
              <p>Your location is used only for this, and is not stored unless you choose to share it.</p>
              {(loc.status === 'denied' || loc.status === 'unavailable') && (
                <p className="small tone-warn">Location is off or not available. Tap the map to say where you are instead.</p>
              )}
              <div className="btn-row">
                {loc.status !== 'denied' && <Cta icon="pin" onClick={loc.request}>{loc.status === 'asking' ? 'Waiting…' : 'Use my location'}</Cta>}
                <button className="btn btn-ghost" onClick={() => { setPickingPos(true); setNeedPos(null) }}>Pick on map</button>
              </div>
            </div>
          )}

          <div className="panel-tabs" role="tablist">
            {[['route', 'Route'], ['places', 'Places to wait'], ['crowd', 'Crowd'], ['report', 'Report']].map(([id, label]) => (
              <button key={id} role="tab" aria-selected={panel === id} className={`ptab ${panel === id ? 'on' : ''}`}
                onClick={() => (id === 'places' ? findPlaces() : setPanel(id))}>{label}</button>
            ))}
          </div>

          {panel === 'route' && (
            <div className="panel-body">
              <div className="search">
                <Icon name="pin" size={16} />
                <input value={query} onChange={(e) => { setQuery(e.target.value); if (dest && e.target.value !== dest.name) setDest(null) }}
                  placeholder="Where to?" aria-label="Destination" />
                {query && <button className="icon-x" aria-label="Clear" onClick={() => { setQuery(''); setDest(null); setRouteSet(null); setScores({}); setDestCrowd(null) }}><Icon name="x" size={14} /></button>}
              </div>
              {results.length > 0 && (
                <ul className="results">
                  {results.map((r, i) => (
                    <li key={i}><button onClick={() => chooseDest(r)}><strong>{r.name}</strong><span>{r.detail}</span></button></li>
                  ))}
                </ul>
              )}
              {markers.length > 0 && !dest && !results.length && (
                <div className="saved">
                  <div className="panel-title"><h2>Saved places</h2><span className="muted small">[{markers.length}]</span></div>
                  {markers.map((m) => (
                    <button key={m.id} className="saved-row" onClick={() => chooseDest({ name: m.name, lon: m.lon, lat: m.lat })}>
                      <Icon name="pin" size={14} />{m.name}
                    </button>
                  ))}
                </div>
              )}
              {!dest && !results.length && <p className="small muted">Search, or press and hold on the map to drop a pin.</p>}

              <div className="modes">
                {MODES.map((m) => (
                  <button key={m.id} className={`filter ${mode === m.id ? 'on' : ''}`}
                    onClick={() => { setMode(m.id); if (dest && routeSet) findRoutes(dest, m.id) }}>{m.label}</button>
                ))}
              </div>

              {destCrowd && (
                <div className={`crowd-warn ${destCrowd.destination_level}`}>
                  <strong>{destCrowd.destination_level === 'blocked' ? 'People cannot move at this place' : 'This place is busy'}</strong>
                  <p>{destCrowd.message}</p>
                  {destCrowd.alternatives.map((a) => (
                    <button key={a.key} className="alt-row" onClick={() => chooseDest({ name: a.name, lon: a.lon, lat: a.lat, kind: a.kind })}>
                      <span>{a.name}</span><span className="muted small">{CROWD_WORDS[a.level]} · {a.walk_m ? `${fmtDistance(a.walk_m)} walk` : fmtDistance(a.distance_m)}</span>
                    </button>
                  ))}
                  {!destCrowd.alternatives.length && <p className="small">No less crowded place of the same kind found within 3 km.</p>}
                  <div className="btn-row">
                    {destCrowd.can_continue && <button className="btn btn-ghost" onClick={() => { setDestCrowd(null); findRoutes() }}>Go anyway</button>}
                    {auth.token && <button className="btn btn-ghost" onClick={() => post('/v1/crowd/watch', { lon: dest.lon, lat: dest.lat, name: dest.name }).then(() => toast('We will tell you when there are no recent reports of crowding there.')).catch((e) => toast(e.message))}>Tell me when it clears</button>}
                  </div>
                </div>
              )}

              {dest && !destCrowd && !routeSet && (
                <Cta icon="nav" onClick={() => findRoutes()}>{loadingRoutes ? 'Finding routes…' : `Routes to ${dest.name}`}</Cta>
              )}
              {routeError && <Notice tone="warn" title="No routes">{routeError} You can still find places to wait or share your location.</Notice>}

              {routeSet && (
                <div className="route-list">
                  {scoreNote && (
                    <Notice tone="warn" title={scoreNote}>
                      {scoreNote === 'No recommended route'
                        ? 'Consider sharing your location, waiting somewhere staffed, or going later.'
                        : 'Read the reasons under each route before choosing.'}
                    </Notice>
                  )}
                  {scoreNote === 'No recommended route' && <button className="btn btn-ghost" onClick={findPlaces}>Find a place to wait</button>}
                  {!Object.keys(scores).length && <p className="muted small">Checking each route…</p>}
                  {ordered.map((r) => {
                    const s = scores[r.id]
                    return (
                      <div key={r.id} className={`route-card ${selected === r.id ? 'on' : ''} ${s?.removed ? 'removed' : ''}`}
                        onClick={() => setSelected(r.id)} onKeyDown={(e) => e.key === 'Enter' && setSelected(r.id)} role="button" tabIndex={0}>
                        <div className="route-top">
                          <span className={`swatch ${s?.level === 'WHITE' ? 'white' : ''}`} style={{ background: LEVEL_COLORS[s?.level || 'PENDING'] }} />
                          <strong>{s ? s.word : 'Checking…'}</strong>
                          {s?.score != null && <span className="muted small">{Math.round(s.score)}/100</span>}
                          <span className="route-meta">{fmtDistance(r.distance_m)} · {fmtDuration(r.duration_s)}</span>
                        </div>
                        <div className="chips">
                          {(s?.labels || []).map((l) => <Badge key={l} tone={l === 'SAFEST' ? 'info' : 'neutral'}>{LABEL_WORDS[l]}</Badge>)}
                          {r.extra && <Badge>Via a main road</Badge>}
                          {s && <Badge tone={s.confidence === 'HIGH' ? 'ok' : s.confidence === 'MEDIUM' ? 'warn' : 'neutral'}>Confidence {s.confidence.toLowerCase()}</Badge>}
                        </div>
                        {s?.removed && <p className="small tone-danger">Not recommended: {s.removed}</p>}
                        {s?.warnings?.map((w, i) => <p key={i} className="small tone-warn">{w}</p>)}
                        {selected === r.id && s && (
                          <>
                            <ul className="reasons">{s.reasons.map((x, i) => <li key={i}>{x}</li>)}</ul>
                            {!s.removed && (
                              <div className="btn-row">
                                <Cta icon="nav" onClick={(e) => { e.stopPropagation(); startTrip(r) }}>Start</Cta>
                                <a className="btn btn-ghost" target="_blank" rel="noreferrer" onClick={(e) => e.stopPropagation()}
                                   href={`https://www.google.com/maps/dir/?api=1&origin=${pos?.lat},${pos?.lon}&destination=${dest?.lat},${dest?.lon}&travelmode=${mode === 'walk' ? 'walking' : mode === 'drive' ? 'driving' : 'two-wheeler'}`}>
                                  Open in Google Maps
                                </a>
                              </div>
                            )}
                            {!s.removed && <p className="small muted">Google Maps may suggest a different route.</p>}
                          </>
                        )}
                      </div>
                    )
                  })}
                  <p className="small muted">Ratings, reports and opening hours can be wrong or out of date. Stay alert and trust your judgement.</p>
                </div>
              )}
            </div>
          )}

          {panel === 'places' && (
            <div className="panel-body">
              <div className="panel-title"><h2>Places to wait near you</h2>{places?.places && <span className="muted small">[{places.places.length}]</span>}</div>
              {!places && pos && <p className="muted small">Looking…</p>}
              {places?.error && <Notice tone="warn" title="Could not load places">{places.error}</Notice>}
              {places?.note && <p className="small muted">{places.note}</p>}
              <ul className="place-list">
                {placeDots.map((p) => (
                  <li key={p.id} className={placeSel === p.id ? 'on' : ''}>
                    <button className="place-row" onClick={() => { setPlaceSel(p.id); mapRef.current?.flyTo(p.lon, p.lat, 16) }}>
                      <span className="place-num">{p.n}</span>
                      <div className="place-main">
                        <div className="place-name">{p.name}</div>
                        <div className="muted small">{p.kind.replace('shop:', '').replace(/_/g, ' ')} // {fmtDistance(p.distance_m)} // {p.label}</div>
                      </div>
                    </button>
                    {placeSel === p.id && (
                      <div className="place-detail">
                        <div className="tags">{p.reasons.map((r) => <span key={r} className="tag">{r}</span>)}</div>
                        <div className="btn-row">
                          <Cta icon="nav" onClick={() => { const d = { name: p.name, lon: p.lon, lat: p.lat, kind: p.kind }; setPanel('route'); setMode('walk'); chooseDest(d); findRoutes(d, 'walk') }}>Walk there</Cta>
                        </div>
                      </div>
                    )}
                  </li>
                ))}
                {places?.places?.length === 0 && !places.error && <li className="empty">No suitable places found within 1.5 km.</li>}
              </ul>
            </div>
          )}

          {panel === 'crowd' && (
            <div className="panel-body">
              <div className="staff-first"><Icon name="alert" size={16} /><strong>Follow police and staff first.</strong>
                <a className="btn btn-danger" href="tel:112"><Icon name="phone" size={15} /> 112</a></div>
              {!crowdOn && <button className="btn btn-ghost full" onClick={() => setCrowdOn(true)}>Show crowd levels on the map</button>}
              {myCell && ['busy', 'blocked'].includes(myCell.level) && !plan && (
                <Notice tone="warn" title={myCell.level === 'blocked' ? 'People cannot move near you' : 'Busy crowd near you'}>{myCell.reason}</Notice>
              )}
              <Cta icon="nav" onClick={() => escapePlan()}>{planBusy ? 'Finding a way out…' : 'Find a less crowded place'}</Cta>
              {plan?.error && (
                plan.offline && offlineVenues.length ? (
                  <div className="offline-box">
                    <Badge tone="warn">Saved information, not live</Badge>
                    {offlineVenues.map((v) => (
                      <div key={v.id}>
                        <strong>{v.name}</strong>
                        {v.exits.map((x, i) => <p key={i} className="small">Exit: {x.name || 'unnamed'}{x.reviewed ? '' : ' (not checked by local staff)'}</p>)}
                        {v.relief_places.map((x, i) => <p key={i} className="small">Open space: {x.name}</p>)}
                      </div>
                    ))}
                  </div>
                ) : <Notice tone="warn" title="Could not plan a way out">{plan.error}</Notice>
              )}
              {plan && !plan.error && (
                <div className="plan">
                  <p className="plan-msg">{plan.message}</p>
                  {plan.place && (
                    <>
                      {plan.not_checked && <Badge tone="warn">Not checked by local staff</Badge>}
                      <div className="plan-facts">
                        <span>{plan.place.name}</span><span>{fmtDistance(plan.place.walk_m)} walk</span>
                        <span>Place: {CROWD_WORDS[plan.place.level]}</span>
                      </div>
                      {plan.alternatives?.length > 0 && (
                        <details><summary className="small">Other places ({plan.alternatives.length})</summary>
                          {plan.alternatives.map((a) => <p key={a.key} className="small">{a.name} · {fmtDistance(a.walk_m)} · {CROWD_WORDS[a.level]}</p>)}
                        </details>
                      )}
                      <p className="small muted">Rechecked every {plan.recheck_seconds} seconds. The plan changes only if the way becomes crowded or a much better option appears.</p>
                    </>
                  )}
                </div>
              )}
            </div>
          )}

          {panel === 'report' && (
            <div className="panel-body">
              <div className="panel-title"><h2>How crowded is it here?</h2></div>
              <div className="report-grid">
                {REPORTS.map((r) => <button key={r.level} className="report-btn" onClick={() => report('crowd', r.level)}>{r.label}</button>)}
              </div>
              <div className="panel-title mt"><h2>Something wrong here</h2></div>
              <div className="btn-row">
                <button className="btn btn-danger" onClick={() => report('danger')}><Icon name="alert" size={15} /> Report danger</button>
                <button className="btn btn-ghost" onClick={() => report('light')}><Icon name="sun" size={15} /> Light not working</button>
              </div>
              <p className="small muted">Reports are anonymous and only accepted from within 200 m. Please don't describe what happened here; if you are in danger, call 112.</p>
              <a className="btn btn-danger full" href="tel:112"><Icon name="phone" size={15} /> Call 112</a>
            </div>
          )}
        </aside>
      </div>

      {draft && (
        <div className="modal-backdrop" role="dialog" aria-modal="true" aria-labelledby="marker-title">
          <div className="modal modal-left">
            <h2 id="marker-title">{draft.id ? 'Saved place' : 'Save this place'}</h2>
            <label className="field"><span>Name</span>
              <input value={draft.name} autoFocus placeholder="Home, office, friend's place…" onChange={(e) => setDraft({ ...draft, name: e.target.value })} /></label>
            <div className="modal-actions wrap">
              {draft.id && <button className="btn btn-ghost danger" onClick={deleteMarker}>Delete</button>}
              <button className="btn btn-ghost" onClick={() => setDraft(null)}>Cancel</button>
              <button className="btn btn-ghost" onClick={() => { const d = { name: draft.name || 'Dropped pin', lon: draft.lon, lat: draft.lat }; setDraft(null); setPanel('route'); chooseDest(d); findRoutes(d) }}>Route here</button>
              <Cta onClick={saveMarker}>Save</Cta>
            </div>
          </div>
        </div>
      )}

      {rateTrip && (
        <div className="modal-backdrop" role="dialog" aria-modal="true" aria-labelledby="rate-title">
          <div className="modal">
            <h2 id="rate-title">Did you feel safe?</h2>
            <p>Your answer helps other women choose routes. It is saved against the streets you walked, never with your name.</p>
            <div className="rate-row">
              {[1, 2, 3, 4, 5].map((n) => <button key={n} className="rate-btn" onClick={() => sendRating(n)}>{n}</button>)}
            </div>
            <div className="rate-legend small muted"><span>1 · Not at all</span><span>5 · Completely</span></div>
            <div className="modal-actions"><button className="btn btn-ghost" onClick={() => setRateTrip(null)}>Skip</button></div>
          </div>
        </div>
      )}
    </div>
  )
}
