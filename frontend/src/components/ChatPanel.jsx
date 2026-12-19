// The companion chat, shared by the Companion page and the Emergency page.
// Direct actions (check-in answers, places, opening a route) work at once; risky ones are buttons:
// starting an SOS, calling the trusted circle, ending an SOS and sharing location happen only when tapped.
import { useCallback, useEffect, useRef, useState } from 'react'
import { Icon } from './Icon.jsx'
import { Badge } from './ui.jsx'
import { get, onLive, post, setUser, useAuth } from '../lib/api.js'
import { refreshMyShare, useMyShare } from '../lib/live.js'
import { companionPosition, requestRoute } from '../lib/nav.js'

const KIND_WORDS = { police: 'Police', hospital: 'Hospital' }

export default function ChatPanel({ sosMode = false, compact = false, go, requestSos, cancelSos, toast, onUserMessage }) {
  const auth = useAuth()
  const myShare = useMyShare()
  const [msgs, setMsgs] = useState(null)
  const [draft, setDraft] = useState('')
  const [busy, setBusy] = useState(false)
  const end = useRef(null)

  const load = useCallback(() => {
    if (!auth.token) return
    get('/v1/companion/history').then((r) => setMsgs(r.messages)).catch(() => setMsgs((m) => m || []))
  }, [auth.token])
  useEffect(load, [load])
  useEffect(() => {
    const f = () => load()
    window.addEventListener('haven:companion', f)
    return () => window.removeEventListener('haven:companion', f)
  }, [load])
  useEffect(() => onLive((m) => { if (m.type === 'sos_update') load() }), [load])
  useEffect(() => { end.current?.scrollIntoView({ block: 'end' }) }, [msgs, busy])

  async function send(text) {
    text = (text || '').trim()
    if (!text || busy) return
    setDraft('')
    setMsgs((m) => [...(m || []), { id: `local-${Date.now()}`, role: 'user', text, actions: [] }])
    onUserMessage?.(text)
    setBusy(true)
    try {
      const pos = await companionPosition(myShare.last, sosMode)
      const r = await post('/v1/companion/message', { text, ...(pos || {}), mode: sosMode ? 'sos' : undefined })
      // Opening a route needs no tap: do it now.
      const nav = r.actions.find((a) => a.type === 'navigate')
      if (nav) openRoute(nav)
      load()
    } catch (e) {
      toast?.(e.message)
      setMsgs((m) => [...(m || []), { id: `err-${Date.now()}`, role: 'assistant', text: `${e.message} If you are in danger, call 112.`, actions: [] }])
    } finally { setBusy(false) }
  }

  function openRoute(p) {
    requestRoute({ name: p.name, lon: p.lon, lat: p.lat, kind: p.kind })
    go?.('map')
  }

  async function act(a) {
    try {
      if (a.type === 'start_sos') { requestSos?.('Started from the companion'); return }
      if (a.type === 'end_sos') { await cancelSos?.(); load(); return }
      if (a.type === 'call_circle') {
        const r = await post(`/v1/sos/${a.sos_id}/calls`)
        toast?.(r.error || `Calling ${r.calls_queued} ${r.calls_queued === 1 ? 'person' : 'people'} from the Haven SOS phone.`)
        return
      }
      if (a.type === 'share_location') {
        if (!auth.user?.consent_location) {
          const ok = window.confirm('Share your live location with everyone in your trusted circle?\n\nOnly people with a Haven account can follow it, until the time runs out or you stop it.')
          if (!ok) return
          setUser(await post('/v1/me/consent', { location: true }))
        }
        const { contacts } = await get('/v1/contacts')
        if (!contacts.length) { toast?.('Add people to your trusted circle first.'); go?.('circle'); return }
        const r = await post('/v1/shares', { contact_ids: contacts.map((c) => c.id), minutes: a.minutes })
        refreshMyShare()
        toast?.(r.in_app_viewers ? `${r.in_app_viewers} can follow you on their Live page.` : 'Nobody in your circle has a Haven account yet; they got an email instead.')
        return
      }
      if (a.type === 'open') go?.(a.page)
    } catch (e) { toast?.(e.message) }
  }

  if (!auth.token) return <p className="small muted pad">Sign in to talk to Haven's companion.</p>
  const list = compact ? (msgs || []).slice(-6) : (msgs || [])
  const last = list[list.length - 1]

  return (
    <div className={`chat ${compact ? 'compact' : ''} ${sosMode ? 'sos' : ''}`}>
      <div className="chat-log">
        {msgs === null && <p className="small muted">Loading…</p>}
        {msgs && !msgs.length && (
          <p className="small muted">{sosMode ? 'Tell Haven what is happening. Short words are fine.'
            : 'Ask about staying safe on a trip, what to do if something goes wrong, or tell Haven something to remember.'}</p>
        )}
        {list.map((m) => (
          <div key={m.id} className={`msg ${m.role === 'assistant' ? 'ai' : 'me'} ${m.mode === 'sos' ? 'sos' : ''}`}>
            <div className="msg-who">{m.role === 'assistant' ? '■ Haven' : 'You'}{m.mode === 'sos' && m.role === 'assistant' ? ' // SOS' : ''}</div>
            <div className="bubble">{m.role === 'assistant' ? <Formatted text={m.text} /> : m.text}</div>
            {m.role === 'assistant' && m.actions?.length > 0 && (
              <div className="msg-actions">
                {m.actions.map((a, i) => <Action key={i} a={a} live={m === last} sosActive={sosMode} onAnswer={send} onGo={openRoute} onAct={act} />)}
              </div>
            )}
          </div>
        ))}
        {busy && <div className="msg ai"><div className="bubble typing"><span /><span /><span /></div></div>}
        <div ref={end} />
      </div>
      <form className="composer" onSubmit={(e) => { e.preventDefault(); send(draft) }}>
        <input value={draft} onChange={(e) => setDraft(e.target.value)} aria-label="Message"
          placeholder={sosMode ? 'What is happening?' : 'Type a message'} maxLength={1000} />
        <button className="btn btn-primary icon-btn" type="submit" aria-label="Send" disabled={busy}><Icon name="send" size={16} /></button>
      </form>
    </div>
  )
}

// Light formatting for the companion's replies: **bold**, *italic*, `code`, "- " and "1. " list lines,
// "#" headings shown as bold lines. Built from React elements only, so no HTML from the model is ever injected.
function inline(text, key) {
  const parts = text.split(/(\*\*[^*]+\*\*|\*[^*\s][^*]*\*|`[^`]+`)/g)
  return parts.map((p, i) => {
    if (p.startsWith('**') && p.endsWith('**') && p.length > 4) return <strong key={`${key}-${i}`}>{p.slice(2, -2)}</strong>
    if (p.startsWith('`') && p.endsWith('`') && p.length > 2) return <code key={`${key}-${i}`}>{p.slice(1, -1)}</code>
    if (p.startsWith('*') && p.endsWith('*') && p.length > 2) return <em key={`${key}-${i}`}>{p.slice(1, -1)}</em>
    return p
  })
}
function Formatted({ text }) {
  const lines = (text || '').split('\n')
  return lines.map((raw, i) => {
    const line = raw.replace(/\s+$/, '')
    if (!line.trim()) return <div key={i} className="fmt-gap" />
    const h = line.match(/^#{1,6}\s+(.*)$/)
    if (h) return <div key={i} className="fmt-line"><strong>{inline(h[1], i)}</strong></div>
    const li = line.match(/^\s*(?:[-*•]|(\d+)[.)])\s+(.*)$/)
    if (li) return <div key={i} className="fmt-li"><span className="fmt-mark">{li[1] ? `${li[1]}.` : '•'}</span><span>{inline(li[2], i)}</span></div>
    return <div key={i} className="fmt-line">{inline(line, i)}</div>
  })
}

function Action({ a, live, sosActive, onAnswer, onGo, onAct }) {
  if (a.type === 'check_in') {
    return live ? (
      <div className="quick-replies">{a.options.map((o) => <button key={o} className="filter" onClick={() => onAnswer(o)}>{o}</button>)}</div>
    ) : null
  }
  if (a.type === 'places') {
    return (
      <div className="chat-places">
        {a.places.map((p) => (
          <div key={p.ref} className="chat-place">
            <span className="place-num">{p.ref.slice(1)}</span>
            <div className="place-main">
              <div className="place-name">{p.name}</div>
              <div className="muted small">{KIND_WORDS[p.kind] || p.kind} · {p.distance_m} m · {p.label}</div>
            </div>
            <button className="btn btn-ghost" onClick={() => onGo(p)}><Icon name="nav" size={14} /> Go</button>
          </div>
        ))}
      </div>
    )
  }
  if (a.type === 'navigate') return <Badge tone="info">Opened route to {a.name}</Badge>
  if (a.type === 'remembered') return <Badge tone="ok">Remembered</Badge>
  if (a.type === 'forgotten') return <Badge>Forgotten</Badge>
  if (a.type === 'open') return <button className="btn btn-ghost" onClick={() => onAct(a)}>Open {a.page}</button>
  if (!live) return null       // buttons that change something only on the latest message
  if ((a.type === 'end_sos' || a.type === 'call_circle') && !sosActive) return null   // the alert has ended
  if (a.type === 'start_sos' && sosActive) return null
  const tone = a.type === 'start_sos' || a.type === 'call_circle' ? 'btn-danger' : a.type === 'end_sos' ? 'btn-light' : 'btn-primary'
  const icon = { start_sos: 'alert', call_circle: 'phone', end_sos: 'check', share_location: 'share' }[a.type]
  return <button className={`btn ${tone}`} onClick={() => onAct(a)}><Icon name={icon} size={15} /> {a.label}</button>
}
