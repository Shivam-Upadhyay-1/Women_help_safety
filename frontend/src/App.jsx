import { useEffect, useRef, useState } from 'react'
import { Icon } from './components/Icon.jsx'
import { user } from './data.js'
import { Corners, Cta, PixelShield } from './components/ui.jsx'
import Overview from './pages/Overview.jsx'
import SafeMap from './pages/SafeMap.jsx'
import Monitor from './pages/Monitor.jsx'
import Emergency from './pages/Emergency.jsx'
import Companion from './pages/Companion.jsx'
import Circle from './pages/Circle.jsx'
import Activity from './pages/Activity.jsx'
import Settings from './pages/Settings.jsx'

const NAV = [
  { id: 'overview', label: 'Overview', icon: 'home' },
  { id: 'map', label: 'Safe Map', icon: 'map' },
  { id: 'monitor', label: 'Monitoring', icon: 'pulse' },
  { id: 'emergency', label: 'Emergency', icon: 'shield' },
  { id: 'companion', label: 'Companion', icon: 'chat' },
  { id: 'circle', label: 'Trusted circle', icon: 'users' },
  { id: 'activity', label: 'Activity', icon: 'list' },
  { id: 'settings', label: 'Settings', icon: 'sliders' },
]

const STEP_COUNT = 5
const WIPE_BANDS = 10
const WIPE_SWAP_MS = 820
const WIPE_TOTAL_MS = 1750

function useHashRoute() {
  const read = () => {
    const h = window.location.hash.slice(1)
    return NAV.some((n) => n.id === h) ? h : 'overview'
  }
  const [route, setRoute] = useState(read)
  useEffect(() => {
    const onHash = () => setRoute(read())
    window.addEventListener('hashchange', onHash)
    return () => window.removeEventListener('hashchange', onHash)
  }, [])
  const go = (id) => {
    window.location.hash = id
    window.scrollTo(0, 0)
  }
  return [route, go]
}

function fmtElapsed(ms) {
  const s = Math.floor(ms / 1000)
  return `${String(Math.floor(s / 60)).padStart(2, '0')}:${String(s % 60).padStart(2, '0')}`
}

export default function App() {
  const [route, go] = useHashRoute()
  // idle | countdown | active
  const [sos, setSos] = useState({ status: 'idle', step: 0, startedAt: null, reason: '' })
  const [count, setCount] = useState(5)
  const [, tick] = useState(0)
  const timer = useRef(null)

  // Countdown before an alert is sent.
  useEffect(() => {
    if (sos.status !== 'countdown') return
    setCount(5)
    timer.current = setInterval(() => {
      setCount((c) => {
        if (c <= 1) {
          clearInterval(timer.current)
          activate()
          return 0
        }
        return c - 1
      })
    }, 1000)
    return () => clearInterval(timer.current)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [sos.status])

  // Demo: walk the alert through its steps.
  useEffect(() => {
    if (sos.status !== 'active') return
    const id = setInterval(() => {
      tick((n) => n + 1)
      setSos((s) => (s.step < STEP_COUNT - 1 && Date.now() - s.startedAt > (s.step + 1) * 2600 ? { ...s, step: s.step + 1 } : s))
    }, 1000)
    return () => clearInterval(id)
  }, [sos.status])

  function requestSos(reason = 'Manual SOS') {
    if (sos.status === 'active') return go('emergency')
    setSos({ status: 'countdown', step: 0, startedAt: null, reason })
  }
  function activate() {
    setSos((s) => ({ ...s, status: 'active', step: 0, startedAt: Date.now() }))
    go('emergency')
  }
  function cancel() {
    setSos({ status: 'idle', step: 0, startedAt: null, reason: '' })
  }

  // Theme switch: any SOS state (countdown or active) turns the site red.
  const alertMode = sos.status !== 'idle'
  const prevMode = useRef(alertMode)
  const [wipe, setWipe] = useState(null)
  useEffect(() => {
    document.documentElement.dataset.mode = alertMode ? 'alert' : 'normal'
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])
  useEffect(() => {
    if (prevMode.current === alertMode) return
    prevMode.current = alertMode
    const apply = () => { document.documentElement.dataset.mode = alertMode ? 'alert' : 'normal' }
    if (window.matchMedia('(prefers-reduced-motion: reduce)').matches) return apply()
    setWipe({ to: alertMode ? 'alert' : 'normal', key: Date.now() })
    const t1 = setTimeout(apply, WIPE_SWAP_MS)
    const t2 = setTimeout(() => setWipe(null), WIPE_TOTAL_MS)
    return () => { clearTimeout(t1); clearTimeout(t2); apply() }
  }, [alertMode])

  const current = NAV.find((n) => n.id === route)
  const ctx = { go, sos, requestSos, cancelSos: cancel, stepCount: STEP_COUNT }

  const Page = {
    overview: Overview, map: SafeMap, monitor: Monitor, emergency: Emergency,
    companion: Companion, circle: Circle, activity: Activity, settings: Settings,
  }[route]

  const ticker = alertMode
    ? ['SOS active', 'Location shared live', '3 contacts notified', 'Call 112 if you can', 'Stay where people can see you', user.area]
    : ['Haven personal safety', user.area, 'Monitoring active', '2 contacts can see you', 'Next check-in 22:30', 'Audio processed on device']

  return (
    <div className="shell">
      <header className="nav">
        <a href="#overview" className="brand" aria-label="Haven home">
          <PixelShield cell={2.4} gap={0.6} />
          <span>HAVEN</span>
        </a>
        <nav className="nav-links">
          {NAV.map((n) => {
            const on = route === n.id
            return (
              <a key={n.id} href={`#${n.id}`} className={`nav-item ${on ? 'active' : ''}`} aria-current={on ? 'page' : undefined}>
                {on ? `[ ${n.label} ]` : n.label}
                {n.id === 'emergency' && sos.status === 'active' && <span className="nav-flag" />}
              </a>
            )
          })}
        </nav>
        <div className="nav-right">
          <span className="avatar" title={user.name}>AR</span>
          <button className="sos-btn" onClick={() => requestSos()}>
            <span className="cta-ico"><Icon name="alert" size={15} strokeWidth={2} /></span>
            <span>{sos.status === 'active' ? 'ACTIVE' : 'SOS'}</span>
          </button>
        </div>
      </header>

      {sos.status === 'active' && route !== 'emergency' ? (
        <div className="alert-strip">
          <span className="mono">■ EMERGENCY ALERT ACTIVE // {fmtElapsed(Date.now() - sos.startedAt)}</span>
          <span>Your circle has been notified.</span>
          <button className="link-btn" onClick={() => go('emergency')}>OPEN →</button>
        </div>
      ) : (
        <div className="ticker" aria-hidden="true">
          <div className="ticker-track" key={alertMode ? 'a' : 'n'}>
            {[0, 1].map((k) => (
              <span key={k}>
                {ticker.map((t) => <span key={t} className="ticker-item">-|- {t}</span>)}
              </span>
            ))}
          </div>
        </div>
      )}

      <main className="content" aria-label={current.label}>
        <Page {...ctx} />
      </main>

      {wipe && (
        <div key={wipe.key} className={`wipe wipe-${wipe.to}`} aria-hidden="true">
          {Array.from({ length: WIPE_BANDS }, (_, i) => (
            <span key={i} className="band" style={{ top: `${(i * 100) / WIPE_BANDS}%`, animationDelay: `${i * 28}ms` }} />
          ))}
          <div className="wipe-text">
            <div className="wipe-word">{wipe.to === 'alert' ? 'SOS' : 'SAFE'}</div>
            <div className="wipe-sub">{wipe.to === 'alert' ? '■ Emergency mode // engaged' : '■ Alert cancelled // standing down'}</div>
          </div>
        </div>
      )}

      {sos.status === 'countdown' && (
        <div className="modal-backdrop" role="dialog" aria-modal="true" aria-labelledby="sos-title">
          <div className="modal">
            <Corners />
            <div className="eyebrow"><span className="eyebrow-sq red" />SOS / SENDING IN</div>
            <div className="countdown">{String(count).padStart(2, '0')}</div>
            <h2 id="sos-title">Sending emergency alert</h2>
            <p>
              Your live location and a short audio clip will be sent to Priya, Lakshmi and the
              Ward 12 police helpdesk. Cancel if this was a mistake.
            </p>
            <div className="modal-actions">
              <button className="btn btn-ghost" onClick={cancel}>CANCEL</button>
              <Cta tone="red" onClick={() => { clearInterval(timer.current); activate() }}>SEND NOW</Cta>
            </div>
          </div>
        </div>
      )}
    </div>
  )
}
