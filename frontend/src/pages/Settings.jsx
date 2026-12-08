import { useState } from 'react'
import { Card, PageHead, Toggle } from '../components/ui.jsx'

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

export default function Settings() {
  const [s, setS] = useState({
    scream: true, impact: true, siren: true, voice: true, face: false, crowd: true,
    screamAt: 70, impactAt: 75, stressAt: 60, interval: '60', grace: '5', shake: true,
  })
  const set = (k) => (v) => setS((x) => ({ ...x, [k]: v }))

  return (
    <div className="page">
      <PageHead eyebrow="Settings / 008 // Detection and alerts" hl="Tune" title="how Haven acts" sub="Choose what Haven listens for and how quickly it responds." />

      <div className="settings">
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
