import { useState } from 'react'
import { Card, Cta, PageHead, Toggle } from '../components/ui.jsx'
import { del, patch, post, setUser, signOut, useAuth } from '../lib/api.js'

function Account({ requireSignIn, toast }) {
  const auth = useAuth()
  const [name, setName] = useState(auth.user?.name || '')
  if (!auth.user) {
    return (
      <Card title="Account and privacy" index="0">
        <p className="small">Sign in to save places, rate streets, send reports and share your location with people you trust.</p>
        <div className="btn-row mt"><Cta onClick={() => requireSignIn('')}>Sign in</Cta></div>
      </Card>
    )
  }
  const u = auth.user
  async function consent(key, value) {
    try { setUser(await post('/v1/me/consent', { [key]: value })); toast(value ? 'Consent recorded.' : 'Consent withdrawn. Related data was deleted.') }
    catch (e) { toast(e.message) }
  }
  async function saveName() {
    try { setUser(await patch('/v1/me', { name })); toast('Name saved.') } catch (e) { toast(e.message) }
  }
  async function deleteAll() {
    if (!window.confirm('Delete your Haven account?\n\nYour contacts, saved places, trips and live location are deleted at once. ' +
      'Reports and ratings you sent stay, without any link to you. This cannot be undone.')) return
    try { await del('/v1/me'); await signOut(); toast('Your account was deleted.') } catch (e) { toast(e.message) }
  }
  return (
    <Card title="Account and privacy" index="0">
      <div className="set-row"><div><div className="set-title">Signed in as</div><div className="muted small">{u.email}</div></div></div>
      <div className="set-row">
        <div><div className="set-title">Name shown to your contacts</div></div>
        <div className="set-control inline"><input className="inline-input" aria-label="Name shown to your contacts" value={name} onChange={(e) => setName(e.target.value)} maxLength={60} />
          <button className="btn btn-ghost" onClick={saveName}>Save</button></div>
      </div>
      <div className="set-row">
        <div><div className="set-title">Location sharing</div><div className="muted small">Lets you share your live location with people you choose. Turning it off stops any sharing and deletes your position.</div></div>
        <Toggle checked={u.consent_location} onChange={(v) => consent('location', v)} label="Location sharing consent" />
      </div>
      <div className="set-row">
        <div><div className="set-title">Help count crowds anonymously</div><div className="muted small">Adds you to an anonymous count of app users in your area of about 150 m. Never shown unless 10 or more people are there; nobody sees who.</div></div>
        <Toggle checked={u.consent_presence} onChange={(v) => consent('presence', v)} label="Anonymous crowd counting consent" />
      </div>
      <div className="btn-row mt">
        <button className="btn btn-ghost" onClick={() => signOut()}>Sign out</button>
        <button className="btn btn-ghost danger" onClick={deleteAll}>Delete my account</button>
      </div>
    </Card>
  )
}

function Row({ title, desc, children }) {
  return (
    <div className="set-row">
      <div>
        <div className="set-title">{title}</div>
        {desc && <div className="muted small">{desc}</div>}
      </div>
      <div className="set-control">{children}</div>
    </div>
  )
}

function Slider({ value, onChange, label }) {
  return (
    <div className="slider">
      <input type="range" min="40" max="95" value={value} onChange={(e) => onChange(+e.target.value)} aria-label={label} />
      <span className="num">{value}%</span>
    </div>
  )
}

export default function Settings({ requireSignIn, toast }) {
  const [s, setS] = useState({
    scream: true, impact: true, siren: true, voice: true, face: false, crowd: true,
    screamAt: 70, impactAt: 75, stressAt: 60, interval: '60', grace: '5', shake: true,
  })
  const set = (k) => (v) => setS((x) => ({ ...x, [k]: v }))

  return (
    <div className="page">
      <PageHead eyebrow="Settings // Detection and alerts" hl="Tune" title="how Haven acts" sub="Choose what Haven listens for and how quickly it responds." />

      <div className="settings">
        <Account requireSignIn={requireSignIn} toast={toast} />
        <Card title="Detection" index="1">
          <Row title="Scream or call for help" desc="Listens for raised, panicked voices.">
            <Toggle checked={s.scream} onChange={set('scream')} label="Scream detection" />
          </Row>
          {s.scream && <Row title="Alert when match is above"><Slider value={s.screamAt} onChange={set('screamAt')} label="Scream sensitivity" /></Row>}
          <Row title="Impact or fall" desc="Sudden crash or fall sounds.">
            <Toggle checked={s.impact} onChange={set('impact')} label="Impact detection" />
          </Row>
          <Row title="Emergency sirens" desc="Logs nearby sirens. Never starts an alert by itself.">
            <Toggle checked={s.siren} onChange={set('siren')} label="Siren detection" />
          </Row>
          <Row title="Voice stress" desc="Pitch, loudness and pace of your own voice.">
            <Toggle checked={s.voice} onChange={set('voice')} label="Voice stress" />
          </Row>
          {s.voice && <Row title="Treat as distress above"><Slider value={s.stressAt} onChange={set('stressAt')} label="Stress threshold" /></Row>}
          <Row title="Facial expression" desc="Uses the front camera. Off unless you turn it on.">
            <Toggle checked={s.face} onChange={set('face')} label="Face detection" />
          </Row>
          <Row title="Crowding alerts" desc="Tells you when the area around you is unusually busy.">
            <Toggle checked={s.crowd} onChange={set('crowd')} label="Crowd alerts" />
          </Row>
        </Card>

        <Card title="Check-ins and alerts" index="2">
          <Row title="Check-in every">
            <select value={s.interval} onChange={(e) => set('interval')(e.target.value)} aria-label="Check-in interval">
              <option value="30">30 minutes</option>
              <option value="60">1 hour</option>
              <option value="120">2 hours</option>
            </select>
          </Row>
          <Row title="Grace period before alerting">
            <select value={s.grace} onChange={(e) => set('grace')(e.target.value)} aria-label="Grace period">
              <option value="2">2 minutes</option>
              <option value="5">5 minutes</option>
              <option value="10">10 minutes</option>
            </select>
          </Row>
          <Row title="Power button SOS" desc="Press 5 times quickly to start an alert.">
            <Toggle checked={s.shake} onChange={set('shake')} label="Power button SOS" />
          </Row>
          <Row title="Emergency number"><span className="num">112</span></Row>
        </Card>

        <Card title="Privacy" index="3">
          <p className="small privacy-text">
            Audio and video are analysed on your device. Nothing is uploaded unless an alert is active, and then only a
            30-second clip goes to the people in your circle. Your activity log is kept for 30 days.
          </p>
          <div className="btn-row mt">
            <button className="btn btn-ghost">Download my data</button>
            <button className="btn btn-ghost danger">Clear activity log</button>
          </div>
        </Card>
      </div>
    </div>
  )
}
