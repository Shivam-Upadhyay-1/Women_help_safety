import { useCallback, useEffect, useState } from 'react'
import { Icon } from '../components/Icon.jsx'
import { Badge, Card, Cta, Notice, PageHead } from '../components/ui.jsx'
import { del, get, onLive, post, setUser, useAuth } from '../lib/api.js'
import { refreshMyShare, useMyShare } from '../lib/live.js'

const DURATIONS = [[30, '30 min'], [60, '1 hour'], [180, '3 hours'], [720, '12 hours'], [1440, '24 hours']]

function ago(iso) {
  if (!iso) return 'no position yet'
  const s = Math.round((Date.now() - new Date(iso).getTime()) / 1000)
  if (s < 60) return `${s} s ago`
  if (s < 3600) return `${Math.round(s / 60)} min ago`
  return `${Math.round(s / 3600)} h ago`
}

export default function Circle({ requireSignIn, toast, go }) {
  const auth = useAuth()
  const [contacts, setContacts] = useState([])
  const [form, setForm] = useState({ name: '', email: '', relation: '', phone: '' })
  const [gw, setGw] = useState(null)
  const [error, setError] = useState(null)
  const [mine, setMine] = useState(null)
  const [pick, setPick] = useState([])
  const [minutes, setMinutes] = useState(60)
  const [visible, setVisible] = useState([])
  const sending = useMyShare()

  const load = useCallback(() => {
    if (!auth.token) return
    get('/v1/contacts').then((r) => setContacts(r.contacts)).catch(() => {})
    get('/v1/shares/mine').then((r) => setMine(r.share)).catch(() => {})
    get('/v1/shares/visible').then((r) => setVisible(r.shares)).catch(() => {})
    get('/v1/gateway/status').then(setGw).catch(() => setGw(null))
  }, [auth.token])
  useEffect(load, [load])
  useEffect(() => {   // the SMS/call phone can come and go (Wi-Fi changes), so keep its status fresh
    if (!auth.token) return
    const t = setInterval(() => get('/v1/gateway/status').then(setGw).catch(() => setGw(null)), 15000)
    return () => clearInterval(t)
  }, [auth.token])
  useEffect(() => onLive((m) => { if (['position', 'share_started', 'share_ended'].includes(m.type)) load() }), [load])
  useEffect(() => {
    if (!auth.token) return
    const t = setInterval(() => get('/v1/shares/visible').then((r) => setVisible(r.shares)).catch(() => {}), 15000)
    return () => clearInterval(t)
  }, [auth.token])

  // Position sending while sharing runs app-wide (lib/live.js), so it keeps going on other pages.

  if (!auth.token) {
    return (
      <div className="page">
        <PageHead eyebrow="Trusted circle // Contacts" hl="Your" title="circle"
          sub="The people told when you press SOS, and the only people who can ever see your location." />
        <Card><p>Sign in to add the people you trust.</p><div className="btn-row mt"><Cta onClick={() => requireSignIn('Sign in to manage your trusted circle.')}>Sign in</Cta></div></Card>
      </div>
    )
  }

  async function addContact(e) {
    e.preventDefault(); setError(null)
    try { await post('/v1/contacts', form); setForm({ name: '', email: '', relation: '', phone: '' }); load() } catch (err) { setError(err.message) }
  }
  async function removeContact(id) { await del(`/v1/contacts/${id}`).catch(() => {}); load() }

  async function startSharing() {
    if (!auth.user?.consent_location) {
      const ok = window.confirm('Share your live location?\n\nOnly the people you choose can see it, until the time you set or until you stop. ' +
        'Your position is deleted when sharing ends. You can withdraw this consent in Settings at any time.')
      if (!ok) return
      setUser(await post('/v1/me/consent', { location: true }))
    }
    try {
      const r = await post('/v1/shares', { contact_ids: pick, minutes })
      toast(`Sharing with ${r.in_app_viewers} in the app; ${r.emailed} emailed your last known location.`)
      setPick([]); load(); refreshMyShare()
    } catch (e) { toast(e.message) }
  }
  async function stopSharing() {
    await del(`/v1/shares/${mine.id}`).catch(() => {})
    setMine(null); refreshMyShare(); toast('Sharing stopped. Your contacts can no longer see you.')
  }

  const center = visible.find((v) => v.lon != null)
  return (
    <div className="page">
      <PageHead eyebrow="Trusted circle // Contacts" hl="Your" title="circle"
        sub="The people told when you press SOS, and the only people who can ever see your location." />

      {mine && (
        <div className="share-banner">
          <Icon name="share" size={18} />
          <div><strong>You are sharing your live location</strong>
            <span>{mine.viewers.length ? `${mine.viewers.join(', ')} can follow you on their Live page` : 'None of the people you chose have a Haven account, so they got one email with your location'}
              {mine.kind === 'sos' ? ' until you end the SOS alert.' : ` until ${new Date(mine.ends_at).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })}.`}
              {' '}Keep Haven open on your phone{sending.last ? `; last sent ${Math.max(0, Math.round((Date.now() - sending.last.at) / 1000))} s ago` : ''}.</span>
            {sending.error && <span className="small">{sending.error}</span>}</div>
          {mine.kind !== 'sos' && <button className="btn btn-light" onClick={stopSharing}>Stop now</button>}
        </div>
      )}

      <div className="grid-main">
        <Card title="People" index="1" pad={false}>
          <table className="table table-lg contacts-table">
            <thead><tr><th /><th>Name</th><th>Email</th><th>Phone</th><th>In the app</th><th /></tr></thead>
            <tbody>
              {contacts.map((c) => (
                <tr key={c.id}>
                  <td><input type="checkbox" aria-label={`Share with ${c.name}`} checked={pick.includes(c.id)}
                    onChange={(e) => setPick((p) => (e.target.checked ? [...p, c.id] : p.filter((x) => x !== c.id)))} /></td>
                  <td><div className="person"><span className="avatar sm">{c.name.slice(0, 2).toUpperCase()}</span>
                    <div><div>{c.name}</div><div className="muted small">{c.relation || '—'}</div></div></div></td>
                  <td className="muted">{c.email}</td>
                  <td>{c.phone ? <div><div className="mono small">{c.phone}</div><Badge tone="info">SMS + call</Badge></div> : <Badge>Email only</Badge>}</td>
                  <td>{c.has_account ? <Badge tone="ok">Can follow live</Badge> : <Badge>Email only</Badge>}</td>
                  <td className="right"><button className="link-btn danger" onClick={() => removeContact(c.id)}>Remove</button></td>
                </tr>
              ))}
              {!contacts.length && <tr><td colSpan={6} className="muted">No one yet. Add someone below.</td></tr>}
            </tbody>
          </table>
          <form className="contact-form" onSubmit={addContact}>
            <input placeholder="Name" value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} required />
            <input placeholder="Email" type="email" value={form.email} onChange={(e) => setForm({ ...form, email: e.target.value })} required />
            <input placeholder="Relation (optional)" value={form.relation} onChange={(e) => setForm({ ...form, relation: e.target.value })} />
            <input placeholder="Phone (optional)" type="tel" inputMode="tel" value={form.phone} aria-describedby="phone-hint"
              onChange={(e) => setForm({ ...form, phone: e.target.value })} />
            <button className="btn btn-primary" type="submit"><Icon name="plus" size={14} /> Add</button>
          </form>
          <p id="phone-hint" className="small muted pad">Phone: for automatic SMS and calls during SOS. 10-digit Indian mobile.</p>
          {error && <p className="form-error pad">{error}</p>}
          <div className={`gw-line pad ${gw?.online ? 'on' : 'off'}`}>
            <span className={`dot ${gw?.online ? 'dot-ok' : 'dot-warn'}`} />
            {!gw || !gw.enabled ? 'Automatic SMS and calls: off (not set up on this server)'
              : gw.online ? 'Automatic SMS and calls: on'
              : 'Automatic SMS and calls: off (SMS/call phone offline)'}
          </div>
        </Card>

        <div className="stack">
          <Card title="Share my live location" index="2">
            {mine ? <p className="small">Sharing is on. Use “Stop now” above to end it at once.</p> : (
              <>
                <p className="small">Tick people on the left, choose how long, and start. Nobody can turn this on for you, and it is off by default.</p>
                <div className="filters">
                  {DURATIONS.map(([m, label]) => (
                    <button key={m} className={`filter ${minutes === m ? 'on' : ''}`} onClick={() => setMinutes(m)}>{label}</button>
                  ))}
                </div>
                <div className="btn-row mt">
                  <Cta icon="share" onClick={startSharing}>{pick.length ? `Share with ${pick.length}` : 'Choose people first'}</Cta>
                </div>
                <p className="small muted mt">People without the app get one email with your last known location. People with the app can follow you live.</p>
              </>
            )}
          </Card>

          <Card title="People sharing with you" index="3">
            {!visible.length && <p className="small muted">Nobody is sharing their location with you right now.</p>}
            {visible.map((v) => (
              <div key={v.id} className="share-row">
                <strong>{v.owner}</strong>
                <span className={`small ${v.stale ? 'tone-warn' : 'muted'}`}>Last updated {ago(v.updated_at)}{v.stale ? ' — position may be out of date' : ''}</span>
              </div>
            ))}
            <button className="btn btn-ghost full mt" onClick={() => go('live')}><Icon name="pin" size={15} /> Open Live to follow them on the map</button>
          </Card>
        </div>
      </div>

      <Notice tone="info" icon="lock" title="Who can see your location">
        Only the people you tick who have a Haven account, only while sharing is on (and for 7 days after an SOS). When sharing ends,
        Haven keeps only the route you took, where you went and when, for 30 days, visible to you alone.
      </Notice>
    </div>
  )
}
