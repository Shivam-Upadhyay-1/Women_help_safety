// Admin page (tasks 1.5, 6.7, 7.4): venues, exits, relief places, events, official block/clear, report review.
import { useCallback, useEffect, useState } from 'react'
import { Badge, Card, PageHead } from '../components/ui.jsx'
import { del, get, post, useAuth } from '../lib/api.js'

const FORMS = {
  venues: { title: 'Crowd venue', fields: [['name', 'Name'], ['kind', 'Kind (market, temple…)'], ['radius_m', 'Radius m', 'number']] },
  relief: { title: 'Relief place', fields: [['name', 'Name'], ['area_m2', 'Usable area m²', 'number'], ['exits', 'Ways out', 'number'], ['venue_id', 'Venue id (optional)', 'number']] },
  exits: { title: 'Venue exit', fields: [['venue_id', 'Venue id', 'number'], ['name', 'Name']] },
  events: { title: 'Event', fields: [['name', 'Name'], ['starts_at', 'Starts', 'datetime-local'], ['ends_at', 'Ends', 'datetime-local']] },
}

export default function Admin({ toast }) {
  const auth = useAuth()
  const [data, setData] = useState(null)
  const [kind, setKind] = useState('venues')
  const [form, setForm] = useState({ lon: '', lat: '' })
  const [reports, setReports] = useState([])
  const [rkind, setRkind] = useState('danger')
  const [usage, setUsage] = useState(null)
  const [block, setBlock] = useState({ lon: '', lat: '', level: 'blocked', note: '' })

  const load = useCallback(() => {
    get('/v1/admin/places').then(setData).catch((e) => toast(e.message))
    get('/v1/admin/usage').then(setUsage).catch(() => {})
  }, [toast])
  useEffect(() => { if (auth.user?.is_admin) load() }, [auth.user, load])
  useEffect(() => {
    if (auth.user?.is_admin) get(`/v1/admin/reports?kind=${rkind}`).then((r) => setReports(r.reports)).catch(() => {})
  }, [auth.user, rkind])

  if (!auth.user?.is_admin) return <div className="page"><PageHead hl="Admins" title="only" /></div>

  async function add(e) {
    e.preventDefault()
    const body = { ...form, lon: Number(form.lon), lat: Number(form.lat), reviewed: !!form.reviewed }
    for (const [k, , t] of FORMS[kind].fields) if (t === 'number' && body[k] !== undefined && body[k] !== '') body[k] = Number(body[k])
    if (body.venue_id === '' || body.venue_id === undefined) delete body.venue_id
    try { await post(`/v1/admin/${kind}`, body); setForm({ lon: '', lat: '' }); load(); toast('Saved.') } catch (err) { toast(err.message) }
  }
  async function remove(k, id) { await del(`/v1/admin/${k}/${id}`).catch(() => {}); load() }
  async function setOfficial(clear) {
    try {
      await post(clear ? '/v1/admin/crowd/clear' : '/v1/admin/crowd/block', { ...block, lon: Number(block.lon), lat: Number(block.lat) })
      toast(clear ? 'Official instruction cleared.' : 'Official instruction set.'); load()
    } catch (e) { toast(e.message) }
  }
  async function removeReport(id) {
    await del(`/v1/admin/reports/${rkind}/${id}`).catch(() => {})
    setReports((r) => r.map((x) => (x.id === id ? { ...x, removed: true } : x)))
  }

  const rows = data?.[kind] || []
  return (
    <div className="page">
      <PageHead eyebrow="Admin / 009 // Venues and reports" hl="Admin" title="tools"
        sub="Add the places crowd routing relies on, set official instructions, and remove false reports. Reporters are never shown." />
      <div className="grid-main">
        <Card title="Places" index="1">
          <div className="filters">
            {Object.entries(FORMS).map(([k, f]) => <button key={k} className={`filter ${kind === k ? 'on' : ''}`} onClick={() => { setKind(k); setForm({ lon: '', lat: '' }) }}>{f.title}s</button>)}
          </div>
          <form className="admin-form" onSubmit={add}>
            {FORMS[kind].fields.map(([k, label, type]) => (
              <input key={k} type={type || 'text'} placeholder={label} value={form[k] ?? ''} onChange={(e) => setForm({ ...form, [k]: e.target.value })} />
            ))}
            <input placeholder="Longitude" value={form.lon} onChange={(e) => setForm({ ...form, lon: e.target.value })} required />
            <input placeholder="Latitude" value={form.lat} onChange={(e) => setForm({ ...form, lat: e.target.value })} required />
            {kind !== 'events' && <label className="small"><input type="checkbox" checked={!!form.reviewed} onChange={(e) => setForm({ ...form, reviewed: e.target.checked })} /> Checked by police or venue staff</label>}
            <button className="btn btn-primary" type="submit">Add {FORMS[kind].title.toLowerCase()}</button>
          </form>
          <table className="table mt">
            <tbody>
              {rows.map((r) => (
                <tr key={r.id}><td>#{r.id}</td><td>{r.name || '—'}</td>
                  <td>{'reviewed' in r ? (r.reviewed ? <Badge tone="ok">Checked</Badge> : <Badge tone="warn">Not checked</Badge>) : r.starts_at?.slice(0, 16)}</td>
                  <td className="right"><button className="link-btn danger" onClick={() => remove(kind, r.id)}>Delete</button></td></tr>
              ))}
              {!rows.length && <tr><td className="muted">None yet.</td></tr>}
            </tbody>
          </table>
        </Card>

        <div className="stack">
          <Card title="Official crowd instruction" index="2">
            <div className="admin-form">
              <input placeholder="Longitude" value={block.lon} onChange={(e) => setBlock({ ...block, lon: e.target.value })} />
              <input placeholder="Latitude" value={block.lat} onChange={(e) => setBlock({ ...block, lat: e.target.value })} />
              <select value={block.level} onChange={(e) => setBlock({ ...block, level: e.target.value })}>
                <option value="blocked">Blocked</option><option value="busy">Busy</option><option value="normal">Normal</option>
              </select>
              <input placeholder="Note" value={block.note} onChange={(e) => setBlock({ ...block, note: e.target.value })} />
            </div>
            <div className="btn-row mt">
              <button className="btn btn-danger" onClick={() => setOfficial(false)}>Set</button>
              <button className="btn btn-ghost" onClick={() => setOfficial(true)}>Clear</button>
            </div>
            <p className="small muted mt">An official block stays until an official clears it. Active: {data?.blocks?.length || 0} cells.</p>
          </Card>
          <Card title="Today's usage" index="3">
            {usage && Object.entries(usage.caps).map(([k, cap]) => (
              <div key={k} className="meter-row"><span>{k.replace('_', ' ')}</span><span className="num">{usage.today[k] || 0} / {cap}</span></div>
            ))}
          </Card>
        </div>
      </div>

      <Card title="Reports" index="4">
        <div className="filters">
          {['danger', 'crowd', 'light', 'rating'].map((k) => <button key={k} className={`filter ${rkind === k ? 'on' : ''}`} onClick={() => setRkind(k)}>{k}</button>)}
        </div>
        <table className="table mt">
          <thead><tr><th>When</th><th>Where</th><th>Detail</th><th /></tr></thead>
          <tbody>
            {reports.map((r) => (
              <tr key={r.id} className={r.removed ? 'muted' : ''}>
                <td>{new Date(r.created_at).toLocaleString()}</td>
                <td className="num">{r.lat != null ? `${r.lat.toFixed(5)}, ${r.lon.toFixed(5)}` : r.cell}</td>
                <td>{r.level || (r.score ? `${r.score}/5 (${r.period})` : '—')}</td>
                <td className="right">{r.removed ? 'Removed' : <button className="link-btn danger" onClick={() => removeReport(r.id)}>Remove</button>}</td>
              </tr>
            ))}
            {!reports.length && <tr><td className="muted" colSpan={4}>No reports in the last 48 hours.</td></tr>}
          </tbody>
        </table>
      </Card>
    </div>
  )
}
