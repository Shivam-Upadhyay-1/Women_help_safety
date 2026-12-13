import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Icon } from '../components/Icon.jsx'
import MapView from '../components/MapView.jsx'
import { Badge, Card, Cta, Notice, PageHead } from '../components/ui.jsx'
import { get, onLive, useAuth } from '../lib/api.js'

function ago(iso, now) {
  if (!iso) return 'no position yet'
  const s = Math.max(0, Math.round((now - new Date(iso).getTime()) / 1000))
  if (s < 60) return `${s} s ago`
  if (s < 3600) return `${Math.round(s / 60)} min ago`
  return `${Math.round(s / 3600)} h ago`
}
const clock = (iso) => new Date(iso).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })
const day = (iso) => new Date(iso).toLocaleDateString([], { day: 'numeric', month: 'short' })

// People sharing with me: live position, the path they took, and the route they planned.
export default function Live({ config, requireSignIn }) {
  const auth = useAuth()
  const [shares, setShares] = useState(null)
  const [selected, setSelected] = useState(null)
  const [now, setNow] = useState(Date.now())
  const mapRef = useRef(null)
  const fitted = useRef(null)

  const load = useCallback(() => {
    if (!auth.token) return
    get('/v1/live').then((r) => setShares(r.shares)).catch(() => setShares((s) => s || []))
  }, [auth.token])
  useEffect(() => {
    load()
    const t = setInterval(load, 15000)
    return () => clearInterval(t)
  }, [load])
  useEffect(() => { const t = setInterval(() => setNow(Date.now()), 1000); return () => clearInterval(t) }, [])

  // Live updates: move the dot and extend the path as each position arrives.
  useEffect(() => onLive((m) => {
    if (m.type === 'position') {
      setShares((list) => (list || []).map((s) => (s.id !== m.share_id ? s : {
        ...s,
        position: { lon: m.lon, lat: m.lat, accuracy_m: m.accuracy, updated_at: new Date().toISOString(), stale: false },
        trail: m.trail ? [...s.trail, [m.lon, m.lat]] : s.trail,
      })))
    }
    if (m.type === 'share_started' || m.type === 'share_ended') load()
  }), [load])

  const list = shares || []
  const sel = list.find((s) => s.id === selected) || list[0] || null
  const people = useMemo(() => list.map((s) => ({
    ...s, selected: sel?.id === s.id,
    stale: s.position ? (s.position.stale || now - new Date(s.position.updated_at).getTime() > (config?.sharing?.stale_after_seconds || 120) * 1000) : true,
  })), [list, sel?.id, now, config])

  // Frame the selected person once (and again when another person is picked), not on every update.
  useEffect(() => {
    if (!sel || fitted.current === sel.id) return
    const pts = [...(sel.trail || []), ...(sel.route || [])]
    if (sel.position) pts.push([sel.position.lon, sel.position.lat])
    if (sel.destination) pts.push(sel.destination)
    if (pts.length) { mapRef.current?.fit(pts, 70); fitted.current = sel.id }
  }, [sel])

  if (!auth.token) {
    return (
      <div className="page">
        <PageHead eyebrow="Live / 006 // Following" hl="Live" title="tracking"
          sub="People who share their location with you appear here, with the route they are taking." />
        <Card><p>Sign in to follow the people who share their location with you.</p>
          <div className="btn-row mt"><Cta onClick={() => requireSignIn('Sign in to see who is sharing with you.')}>Sign in</Cta></div></Card>
      </div>
    )
  }

  const activeSos = list.filter((s) => s.kind === 'sos' && s.active)
  return (
    <div className="page">
      <PageHead eyebrow="Live / 006 // Following" hl="Live" title="tracking"
        sub="People who share their location with you, the path they have taken, and where they are heading." />

      {activeSos.length > 0 && (
        <div className="live-sos">
          <Icon name="alert" size={18} />
          <div><strong>{activeSos.map((s) => s.owner).join(', ')} pressed SOS</strong>
            <span>Try calling them. If you cannot reach them or think they are in danger, call 112 and give the location shown here.</span></div>
          <a className="btn btn-light" href="tel:112"><Icon name="phone" size={15} /> Call 112</a>
        </div>
      )}

      <div className="live-layout">
        <Card title="Map" index="1" pad={false}>
          <div className="live-map">
            <MapView ref={mapRef} center={config?.center || [77.5946, 12.9716]} bounds={config?.bbox || [77.46, 12.83, 77.78, 13.14]}
              people={people} onPersonClick={(id) => { setSelected(id); fitted.current = null }} />
          </div>
          <div className="live-legend small muted">
            <span><i className="lg-line solid" /> Path taken</span><span><i className="lg-line dashed" /> Planned route</span>
            <span><i className="lg-dest" /> Destination</span>
          </div>
        </Card>

        <Card title="People" index="2" action={<span className="muted small">[{list.length}]</span>}>
          {shares === null && <p className="small muted">Loading…</p>}
          {shares && !list.length && (
            <p className="small muted">Nobody is sharing with you right now. When someone who has you in their trusted circle shares a trip or presses SOS, they appear here.</p>
          )}
          <ul className="live-list">
            {people.map((s) => (
              <li key={s.id}>
                <button className={`live-row ${s.selected ? 'on' : ''} ${s.kind}`} onClick={() => { setSelected(s.id); fitted.current = null }}>
                  <span className={`avatar sm ${s.kind === 'sos' ? 'sos' : ''}`}>{s.owner.slice(0, 2).toUpperCase()}</span>
                  <div className="live-main">
                    <div className="live-name">{s.owner}
                      {s.kind === 'sos' ? <Badge tone="sos">{s.active ? 'SOS' : 'SOS ended'}</Badge> : <Badge tone="info">Sharing</Badge>}
                    </div>
                    {s.active && (
                      <div className={`small ${s.stale ? 'tone-warn' : 'muted'}`}>
                        {s.position ? `Updated ${ago(s.position.updated_at, now)}` : 'Waiting for the first position'}
                        {s.stale && s.position ? ' · may be out of date (screen off or no signal)' : ''}
                      </div>
                    )}
                    {!s.active && s.ended_at && <div className="small muted">Ended {day(s.ended_at)} at {clock(s.ended_at)} · path kept for 7 days</div>}
                    {s.dest_name && <div className="small muted">Heading to {s.dest_name}{s.route?.length ? ' (route shown)' : ''}</div>}
                    {s.active && <div className="small muted">Started {clock(s.started_at)}{s.kind === 'share' ? ` · until ${clock(s.ends_at)}` : ''}</div>}
                  </div>
                </button>
              </li>
            ))}
          </ul>
        </Card>
      </div>

      <Notice tone="info" icon="lock" title="How this works">
        You see someone here only while they share with you, or for 7 days after an SOS. Their position updates every few seconds
        while their Haven page is open; if their screen locks, you see the last place it was sent.
      </Notice>
    </div>
  )
}
