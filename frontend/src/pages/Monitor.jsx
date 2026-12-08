import { useEffect, useState } from 'react'
import { Icon } from '../components/Icon.jsx'
import { Badge, Card, Meter, PageHead, Toggle } from '../components/ui.jsx'
import { stressSeries } from '../data.js'

function Waveform({ live }) {
  const N = 56
  const [bars, setBars] = useState(() => Array.from({ length: N }, () => 0.15))
  useEffect(() => {
    if (!live) return
    let phase = 0
    const id = setInterval(() => {
      phase += 0.35
      setBars((prev) => [
        ...prev.slice(1),
        Math.max(0.08, Math.min(1, 0.35 + 0.3 * Math.sin(phase) * Math.sin(phase / 3.1) + (Math.random() - 0.5) * 0.35)),
      ])
    }, 110)
    return () => clearInterval(id)
  }, [live])
  return (
    <div className="wave" aria-hidden="true">
      {bars.map((b, i) => (
        <span key={i} style={{ height: `${(live ? b : 0.08) * 100}%` }} />
      ))}
    </div>
  )
}

function StressChart({ data }) {
  const W = 720, H = 180, P = { l: 32, r: 12, t: 12, b: 24 }
  const x = (i) => P.l + (i / (data.length - 1)) * (W - P.l - P.r)
  const y = (v) => P.t + (1 - v / 100) * (H - P.t - P.b)
  const d = data.map((v, i) => `${i ? 'L' : 'M'}${x(i).toFixed(1)} ${y(v).toFixed(1)}`).join(' ')
  const area = `${d} L${x(data.length - 1)} ${y(0)} L${x(0)} ${y(0)} Z`
  return (
    <svg className="chart" viewBox={`0 0 ${W} ${H}`} role="img" aria-label="Stress over the last 40 minutes">
      {[0, 25, 50, 75, 100].map((g) => (
        <g key={g}>
          <line x1={P.l} x2={W - P.r} y1={y(g)} y2={y(g)} style={{ stroke: 'var(--line)' }} />
          <text x={P.l - 8} y={y(g) + 4} textAnchor="end" className="axis">{g}</text>
        </g>
      ))}
      <line x1={P.l} x2={W - P.r} y1={y(60)} y2={y(60)} strokeDasharray="4 4" strokeOpacity="0.9" style={{ stroke: 'var(--danger)' }} />
      <text x={W - P.r} y={y(60) - 6} textAnchor="end" className="axis danger">ALERT THRESHOLD // 60</text>
      <path d={area} fillOpacity="0.12" style={{ fill: 'var(--accent)' }} />
      <path d={d} fill="none" strokeWidth="2" style={{ stroke: 'var(--accent)' }} strokeLinejoin="miter" />
      <circle cx={x(data.length - 1)} cy={y(data[data.length - 1])} r="3.5" stroke="#fff" strokeWidth="1.5" style={{ fill: 'var(--accent)' }} />
      {['-40 MIN', '-30', '-20', '-10', 'NOW'].map((t, i) => (
        <text key={t} x={P.l + (i / 4) * (W - P.l - P.r)} y={H - 6} textAnchor={i === 0 ? 'start' : i === 4 ? 'end' : 'middle'} className="axis">{t}</text>
      ))}
    </svg>
  )
}

const SOUNDS = [
  { name: 'Scream or shout for help', last: 'Yesterday 22:48', conf: 64, threshold: 70, tone: 'muted' },
  { name: 'Impact or fall', last: 'None today', conf: 0, threshold: 75, tone: 'muted' },
  { name: 'Emergency siren', last: '21:12 · 30 min ago', conf: 71, threshold: 65, tone: 'muted' },
]

export default function Monitor() {
  const [mic, setMic] = useState(true)
  const [cam, setCam] = useState(false)

  return (
    <div className="page">
      <PageHead
        eyebrow="Monitoring / 003 // Voice, face and sound"
        hl="Listening"
        title="for distress"
        sub="Haven listens for signs of distress in your voice and surroundings. Audio is analysed on your phone and is not stored."
      />

      <div className="grid-monitor">
        <Card
          title="Voice"
          className="span-2"
          action={<div className="inline"><span className="muted small">Microphone</span><Toggle checked={mic} onChange={setMic} label="Microphone" /></div>}
        >
          <div className="voice">
            <div className="voice-left">
              <Waveform live={mic} />
              <div className="muted small">{mic ? 'Listening in 3-second windows' : 'Microphone is off'}</div>
            </div>
            <div className="voice-right">
              <div className="score">
                <span className="score-num">34</span>
                <span className="score-of">/100</span>
              </div>
              <div className="muted small">Stress level <Badge tone="ok">Calm</Badge></div>
              <dl className="breakdown">
                <div><dt>Pitch variation</dt><dd>41</dd></div>
                <div><dt>Loudness</dt><dd>22</dd></div>
                <div><dt>Speaking pace</dt><dd>31</dd></div>
              </dl>
            </div>
          </div>
        </Card>

        <Card title="Tone of voice" index="2">
          <div className="meters">
            <Meter label="Neutral" value={58} tone="ink" />
            <Meter label="Fear" value={21} tone="warn" />
            <Meter label="Sad" value={12} tone="ink-soft" />
            <Meter label="Angry" value={5} tone="ink-soft" />
            <Meter label="Happy" value={4} tone="ink-soft" />
          </div>
        </Card>

        <Card
          title="Facial expression"
          action={<div className="inline"><span className="muted small">Camera</span><Toggle checked={cam} onChange={setCam} label="Camera" /></div>}
        >
          {cam ? (
            <div className="cam cam-on">
              <div className="cam-face" />
              <span className="cam-label">Neutral · 62%</span>
            </div>
          ) : (
            <div className="cam">
              <Icon name="camera" size={24} />
              <p>Camera is off</p>
              <span className="muted small">Turn it on only when you want an extra check, for example on a cab ride.</span>
            </div>
          )}
        </Card>

        <Card title="Sounds around you" className="span-2" index="4">
          <table className="table">
            <thead>
              <tr><th>Sound</th><th>Last heard</th><th>Confidence</th><th>Alerts at</th></tr>
            </thead>
            <tbody>
              {SOUNDS.map((s) => (
                <tr key={s.name}>
                  <td>{s.name}</td>
                  <td className="muted">{s.last}</td>
                  <td className="num">{s.conf ? `${s.conf}%` : '—'}</td>
                  <td className="num muted">{s.threshold}%</td>
                </tr>
              ))}
            </tbody>
          </table>
        </Card>

        <Card title="Stress, last 40 minutes" className="span-3" action={<span className="idx">VOICE + FACE // 10 S AVG</span>}>
          <StressChart data={stressSeries} />
        </Card>
      </div>
    </div>
  )
}
