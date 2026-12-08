import { useMemo, useState } from 'react'
import { Icon } from '../components/Icon.jsx'
import { Badge, Corners, Cta, Notice, PageHead } from '../components/ui.jsx'
import { contacts, places } from '../data.js'

const M_PER_UNIT = 1.4
const WALK_M_PER_MIN = 80
const USER = { x: 360, y: 300 }

function routeMeters(route) {
  let d = 0
  for (let i = 1; i < route.length; i++) {
    d += Math.hypot(route[i][0] - route[i - 1][0], route[i][1] - route[i - 1][1])
  }
  return Math.round((d * M_PER_UNIT) / 10) * 10
}

const FILTERS = [
  { id: 'open', label: 'Open now', test: (p) => p.open },
  { id: 'lit', label: 'Well lit', test: (p) => p.lit },
  { id: 'staffed', label: 'Someone on site', test: (p) => p.staffed },
]

// Street blocks between the road grid, for map texture.
const XS = [0, 160, 360, 560, 800]
const YS = [0, 120, 280, 440, 560]
const BLOCKS = []
for (let i = 0; i < XS.length - 1; i++) {
  for (let j = 0; j < YS.length - 1; j++) {
    const x = XS[i], y = YS[j], w = XS[i + 1] - x, h = YS[j + 1] - y
    if (x === 160 && y === 440) continue // park
    BLOCKS.push({ x: x + 12, y: y + 12, w: w - 24, h: h - 24, k: `${i}-${j}` })
  }
}

function MapView({ list, selected, onSelect }) {
  const sel = list.find((p) => p.id === selected)
  const pts = sel ? sel.route.map((p) => p.join(',')).join(' ') : ''
  return (
    <svg className="map-svg" viewBox="0 0 800 560" preserveAspectRatio="xMidYMid slice" role="img" aria-label="Map of safe spaces near you">
      <defs>
        <pattern id="hatch" width="8" height="8" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">
          <rect width="8" height="8" fillOpacity="0.08" style={{ fill: 'var(--danger)' }} />
          <line x1="0" y1="0" x2="0" y2="8" strokeOpacity="0.5" strokeWidth="1.5" style={{ stroke: 'var(--danger)' }} />
        </pattern>
      </defs>

      <rect width="800" height="560" style={{ fill: 'var(--map-bg)' }} />
      {BLOCKS.map((b) => (
        <rect key={b.k} x={b.x} y={b.y} width={b.w} height={b.h} style={{ fill: 'var(--map-block)', stroke: 'var(--map-block-line)' }} />
      ))}

      {/* park + lake */}
      <rect x="172" y="452" width="176" height="120" style={{ fill: 'var(--map-park)' }} />
      <ellipse cx="292" cy="515" rx="38" ry="22" style={{ fill: 'var(--map-water)' }} />
      <text x="190" y="478" className="map-label park">LAKESIDE PARK</text>

      {/* river */}
      <path d="M752 -10 C 720 140, 790 300, 735 580" strokeWidth="34" style={{ stroke: 'var(--map-water)' }} fill="none" />

      {/* roads: casing then fill */}
      <g strokeLinecap="square" fill="none" style={{ stroke: 'var(--map-road-casing)' }}>
        <path d="M0 120H800M0 440H800M160 0V560M560 0V560" strokeWidth="12" />
        <path d="M0 280H800M360 0V560" strokeWidth="18" />
      </g>
      <g strokeLinecap="square" fill="none" style={{ stroke: 'var(--map-road)' }}>
        <path d="M0 120H800M0 440H800M160 0V560M560 0V560" strokeWidth="9" />
        <path d="M0 280H800M360 0V560" strokeWidth="15" />
      </g>
      <text x="184" y="271" className="map-label">MARKET RD</text>
      <text x="184" y="111" className="map-label">CHURCH ST</text>
      <text x="420" y="432" className="map-label">LAKE VIEW RD</text>
      <text x="372" y="60" className="map-label" transform="rotate(90 372 60)">STATION RD</text>

      {/* crowded zone */}
      <ellipse cx="420" cy="282" rx="125" ry="66" fill="url(#hatch)" strokeOpacity="0.85" strokeDasharray="4 4" style={{ stroke: 'var(--danger)' }} />
      <g transform="translate(470 228)">
        <rect x="-4" y="-14" width="160" height="22" strokeDasharray="3 3" style={{ fill: 'var(--panel)', stroke: 'var(--danger)' }} />
        <text x="4" y="1" className="map-tag">CROWDED // 3.1× USUAL</text>
      </g>

      {/* route */}
      {sel && (
        <g>
          <polyline points={pts} fill="none" strokeWidth="10" style={{ stroke: 'var(--map-bg)' }} strokeLinecap="square" strokeLinejoin="miter" />
          <polyline points={pts} fill="none" strokeWidth="4.5" style={{ stroke: 'var(--accent)' }} strokeLinecap="square" strokeLinejoin="miter" />
        </g>
      )}

      {/* places */}
      {list.map((p) => {
        const on = p.id === selected
        return (
          <g key={p.id} transform={`translate(${p.x} ${p.y})`} className="map-place" onClick={() => onSelect(p.id)}>
            <rect x={on ? -14 : -11} y={on ? -14 : -11} width={on ? 28 : 22} height={on ? 28 : 22}
              strokeWidth="1.5" style={{ fill: on ? 'var(--accent)' : 'var(--panel)', stroke: on ? 'var(--accent)' : 'var(--text-2)' }} />
            <text y={on ? 5 : 4} textAnchor="middle" className="map-num" style={{ fill: on ? '#fff' : 'var(--text)' }}>{p.n}</text>
          </g>
        )
      })}

      {/* user */}
      <circle cx={USER.x} cy={USER.y} r="24" fillOpacity="0.18" style={{ fill: 'var(--accent)' }} />
      <circle cx={USER.x} cy={USER.y} r="7" stroke="#FFFFFF" strokeWidth="2.5" style={{ fill: 'var(--accent)' }} />
    </svg>
  )
}

export default function SafeMap({ requestSos }) {
  const [active, setActive] = useState(['open'])
  const [selected, setSelected] = useState('park')
  const [unsafe, setUnsafe] = useState(false)
  const [shared, setShared] = useState(false)
  const [walking, setWalking] = useState(false)

  const list = useMemo(
    () => places.filter((p) => active.every((f) => FILTERS.find((x) => x.id === f).test(p))),
    [active]
  )
  const sel = list.find((p) => p.id === selected) || list[0]
  const meters = sel ? routeMeters(sel.route) : 0
  const sharingWith = contacts.filter((c) => c.sharing).map((c) => c.name.split(' ')[0])

  function toggle(id) {
    setActive((a) => (a.includes(id) ? a.filter((x) => x !== id) : [...a, id]))
  }

  function feelUnsafe() {
    setUnsafe(true)
    setShared(true)
    setSelected('park')
  }

  return (
    <div className="page page-map">
      <PageHead
        eyebrow="Safe map / 002 // Open spaces nearby"
        hl="Safe"
        title="spaces near you"
        sub="Ranked by distance, lighting and whether someone is on site. Routes avoid the crowded stretch where possible."
      />
      <div className="map-layout">
        <div className="map-wrap">
          <MapView list={list} selected={sel?.id} onSelect={setSelected} />
          <Corners />
          <div className="map-status">
            <Icon name="crowd" size={16} />
            <div>
              <strong>Crowding on Market Rd</strong>
              <span>Est. 300+ people // updated 1 min ago</span>
            </div>
          </div>
          <div className="map-zoom">
            <button aria-label="Zoom in"><Icon name="plus" size={16} /></button>
            <button aria-label="Zoom out"><Icon name="minus" size={16} /></button>
          </div>
          <ul className="map-legend">
            <li><span className="lg lg-user" />You</li>
            <li><span className="lg lg-crowd" />Crowded area</li>
            <li><span className="lg lg-place" />Safe space</li>
            <li><span className="lg lg-route" />Suggested route</li>
          </ul>
        </div>

        <aside className="map-panel">
          {!unsafe ? (
            <div className="unsafe-box">
              <div>
                <strong>Feeling unsafe?</strong>
                <p>We'll pick the nearest open, well-lit place, plan a route around the crowd and share it with your circle.</p>
              </div>
              <Cta tone="red" icon="alert" onClick={feelUnsafe}>I feel unsafe</Cta>
            </div>
          ) : (
            <Notice tone="info" icon="share" title="Route shared with your circle">
              {sharingWith.join(' and ')} can see your location and the route to {places[0].name}.{' '}
              If you stop moving for 3 minutes, we'll check in with you.
            </Notice>
          )}

          <div className="panel-section">
            <div className="panel-title">
              <h2>Safe spaces near you</h2>
              <span className="muted small">[{String(list.length).padStart(2, '0')} found]</span>
            </div>
            <div className="filters">
              {FILTERS.map((f) => (
                <button key={f.id} className={`filter ${active.includes(f.id) ? 'on' : ''}`} onClick={() => toggle(f.id)}>
                  {active.includes(f.id) && <Icon name="check" size={14} />}
                  {f.label}
                </button>
              ))}
            </div>
          </div>

          <ul className="place-list">
            {list.map((p, i) => {
              const m = routeMeters(p.route)
              const on = sel?.id === p.id
              return (
                <li key={p.id} className={on ? 'on' : ''}>
                  <button className="place-row" onClick={() => setSelected(p.id)}>
                    <span className="place-num">{p.n}</span>
                    <div className="place-main">
                      <div className="place-name">
                        {p.name}
                        {i === 0 && <Badge tone="info">Best match</Badge>}
                      </div>
                      <div className="muted small">{p.type} // {m} m // {Math.max(1, Math.round(m / WALK_M_PER_MIN))} min walk</div>
                    </div>
                    <Icon name="chevron" size={16} className="muted" />
                  </button>
                  {on && (
                    <div className="place-detail">
                      <div className="tags">
                        {p.tags.map((t) => <span key={t} className="tag">{t}</span>)}
                        {!p.lit && <span className="tag tag-warn">Dark street outside</span>}
                      </div>
                      <p className="small">{p.note}</p>
                      <div className="btn-row">
                        <Cta icon="nav" onClick={() => setWalking(true)}>{walking ? 'Guiding you' : 'Start route'}</Cta>
                        <button className="btn btn-ghost" style={{ height: 42 }} onClick={() => setShared(true)}>
                          <Icon name="share" size={15} /> {shared ? 'Shared' : 'Share'}
                        </button>
                      </div>
                    </div>
                  )}
                </li>
              )
            })}
            {list.length === 0 && <li className="empty">No places match these filters. Try removing one.</li>}
          </ul>

          {walking && sel && (
            <div className="walk-bar">
              <div>
                <strong>{Math.max(1, Math.round(meters / WALK_M_PER_MIN))} min</strong>
                <span className="muted small"> // {meters} m to {sel.name}</span>
              </div>
              <button className="link-btn danger" onClick={() => requestSos('Route SOS')}>Send SOS →</button>
            </div>
          )}
        </aside>
      </div>
    </div>
  )
}
