import { useCallback, useEffect, useRef, useState } from 'react'
import { Icon } from './components/Icon.jsx'
import { user as demoUser } from './data.js'
import { Corners, Cta, PixelShield } from './components/ui.jsx'
import SignIn from './components/SignIn.jsx'
import { connectSocket, get, onLive, post, refreshMe, signOut, useAuth } from './lib/api.js'
import Admin from './pages/Admin.jsx'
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
  { id: 'admin', label: 'Admin', icon: 'lock', admin: true },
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
  // The map page stays mounted after its first visit (hidden when another page is open), so
  // coming back to it is instant and a trip in progress keeps running.
  const [mapOpened, setMapOpened] = useState(route === 'map')
  useEffect(() => { if (route === 'map') setMapOpened(true) }, [route])
  const auth = useAuth()
  const [config, setConfig] = useState(null)
  const [signIn, setSignIn] = useState(null)         // reason text, or null
  const [toasts, setToasts] = useState([])
  const toast = useCallback((text) => {
    const id = Math.random()
    setToasts((t) => [...t.slice(-2), { id, text }])
    setTimeout(() => setToasts((t) => t.filter((x) => x.id !== id)), 6000)
  }, [])
  const requireSignIn = useCallback((reason) => setSignIn(reason || 'Sign in to continue.'), [])
  const [sosResult, setSosResult] = useState(null)

  useEffect(() => { get('/v1/config').then(setConfig).catch(() => {}) }, [])
  useEffect(() => { if (auth.token) { refreshMe(); connectSocket() } }, [auth.token])
  useEffect(() => onLive((m) => {
    if (m.type === 'sos') toast(`SOS from ${m.from}. Open the Trusted circle page for their location, or call 112.`)
    if (m.type === 'share_started') toast(`${m.from} started sharing their location with you.`)
    if (m.type === 'share_ended') toast('A person stopped sharing their location with you.')
  }), [toast])
  // idle | countdown | active
  const [sos, setSos] = useState({ status: 'idle', step: 0, startedAt: null, reason: '', sosId: null })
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
    setSos({ status: 'countdown', step: 0, startedAt: null, reason, sosId: null })
  }
  // After a refresh during an alert, show the same alert again.
  useEffect(() => {
    if (!auth.token) return
    get('/v1/sos/active').then((r) => {
      if (!r.sos_id) return
      setSos((s) => (s.status === 'idle'
        ? { status: 'active', step: 0, startedAt: Date.parse(r.started_at) || Date.now(), reason: 'Alert still active', sosId: r.sos_id }
        : s))
      setSosResult((x) => x || { sos_id: r.sos_id, restored: true })
    }).catch(() => {})
  }, [auth.token])
  function activate() {
    setSos((s) => ({ ...s, status: 'active', step: 0, startedAt: Date.now() }))
    go('emergency')
    sendSos()
  }
  // SOS: tell every contact by email and in the app, with the last known location.
  function sendSos() {
    setSosResult(null)
    if (!auth.token) { setSosResult({ error: 'Not signed in: no contacts could be told. Call 112.' }); return }
    const send = (lon, lat) => post('/v1/sos', { lon, lat })
      .then((r) => { setSosResult(r); setSos((s) => (s.status === 'active' ? { ...s, sosId: r.sos_id } : s)) })
      .catch((e) => setSosResult({ error: `${e.message} Call 112.` }))
    if (!navigator.geolocation) return send(null, null)
    navigator.geolocation.getCurrentPosition((p) => send(p.coords.longitude, p.coords.latitude), () => send(null, null),
      { enableHighAccuracy: true, timeout: 8000, maximumAge: 30000 })
  }
  // Countdown cancel stays on this device. Ending an active alert tells the server, which cancels
  // waiting calls and sends "safe now"; if that fails the alert stays open so the user can retry.
  const [ending, setEnding] = useState(false)
  const [lastSosId, setLastSosId] = useState(null)
  async function cancel() {
    if (sos.status === 'active' && auth.token) {
      setEnding(true)
      try {
        const id = sos.sosId || sosResult?.sos_id || (await get('/v1/sos/active')).sos_id
        if (id) { await post(`/v1/sos/${id}/end`); setLastSosId(id) }
      } catch {
        toast('Could not tell your contacts you are safe. Try again.')
        setEnding(false)
        return
      }
      setEnding(false)
    }
    setSos({ status: 'idle', step: 0, startedAt: null, reason: '', sosId: null })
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

  const nav = NAV.filter((n) => !n.admin || auth.user?.is_admin)
  const current = NAV.find((n) => n.id === route)
  const ctx = { go, sos, requestSos, cancelSos: cancel, ending, lastSosId, stepCount: STEP_COUNT, config, requireSignIn, toast, sosResult }

  const Page = {
    overview: Overview, map: SafeMap, monitor: Monitor, emergency: Emergency,
    companion: Companion, circle: Circle, activity: Activity, settings: Settings, admin: Admin,
  }[route]
  const user = { ...demoUser, area: config?.city || demoUser.area }

  const ticker = alertMode
    ? ['SOS active', 'Location shared live',
       sosResult?.error ? 'Contacts not told: call 112' : sosResult?.emailed != null ? `${sosResult.emailed} contacts told` : 'Telling your contacts',
       'Call 112 if you can', 'Stay where people can see you', user.area]
    : ['Haven personal safety', user.area, 'Monitoring active', '2 contacts can see you', 'Next check-in 22:30', 'Audio processed on device']

  return (
    <div className="shell">
      <header className="nav">
        <a href="#overview" className="brand" aria-label="Haven home">
          <PixelShield cell={2.4} gap={0.6} />
          <span>HAVEN</span>
        </a>
        <nav className="nav-links">
          {nav.map((n) => {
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
          {auth.user ? (
            <button className="avatar" title={`Signed in as ${auth.user.email}. Click to sign out.`}
              onClick={() => { if (window.confirm('Sign out of Haven?')) signOut() }}>
              {(auth.user.name || auth.user.email).slice(0, 2).toUpperCase()}
            </button>
          ) : (
            <button className="btn btn-ghost nav-signin" onClick={() => setSignIn('')}>Sign in</button>
          )}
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
        {route !== 'map' && <Page {...ctx} />}
        {mapOpened && <div style={route === 'map' ? undefined : { display: 'none' }}><SafeMap {...ctx} /></div>}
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
              {auth.user
                ? 'Your location will be sent to everyone in your trusted circle, by email and in the app. Cancel if this was a mistake.'
                : 'You are not signed in, so no contacts can be told. You can still call 112.'}
            </p>
            <div className="modal-actions">
              <button className="btn btn-ghost" onClick={cancel}>CANCEL</button>
              <Cta tone="red" onClick={() => { clearInterval(timer.current); activate() }}>SEND NOW</Cta>
            </div>
            <a className="btn btn-danger full mt" href="tel:112"><Icon name="phone" size={15} /> Call 112 now</a>
          </div>
        </div>
      )}

      {signIn !== null && <SignIn reason={signIn} onClose={(ok) => { setSignIn(null); if (ok) toast('Signed in.') }} />}

      <div className="toasts" aria-live="polite">
        {toasts.map((t) => <div key={t.id} className="toast">{t.text}</div>)}
      </div>
    </div>
  )
}
