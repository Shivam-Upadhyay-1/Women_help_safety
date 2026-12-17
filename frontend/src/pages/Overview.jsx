import { useState } from 'react'
import { Icon } from '../components/Icon.jsx'
import { Badge, Card, Corners, Cta, Eyebrow, PixelShield } from '../components/ui.jsx'
import { activity, contacts } from '../data.js'

const KIND_ICON = { crowd: 'crowd', checkin: 'check', sound: 'sound', share: 'share', voice: 'mic', route: 'nav', sos: 'alert' }

function Stat({ n, label, value, unit, glyph, caption, variant = '' }) {
  return (
    <div className={`stat ${variant}`}>
      <div className="stat-top"><span>{label}</span></div>
      <div className="stat-value">
        {value}
        {unit && <span className="stat-unit">{unit}</span>}
        {glyph && <span className="pxu">{glyph}</span>}
      </div>
      <div className="stat-caption">{caption}</div>
    </div>
  )
}

export default function Overview({ go, sos, cancelSos }) {
  const alert = sos.status !== 'idle'
  const [checkedAt, setCheckedAt] = useState(null)
  const [next, setNext] = useState('22:30')
  const sharing = contacts.filter((c) => c.sharing)

  return (
    <div className="page">
      <section className="hero">
        <div className="hero-left">
          {alert ? (
            <div>
              <Eyebrow>Emergency // Alert active</Eyebrow>
              <h1>
                <span className="px">Help</span><br />
                is being<br />
                arranged
              </h1>
              <p>
                Your trusted circle is being told where you are. Stay where people can see you. The Emergency page
                shows who has been reached and the nearest places to wait.
              </p>
            </div>
          ) : (
            <div>
              <Eyebrow>Haven // Personal safety for women</Eyebrow>
              <h1>
                <span className="px">Safer</span> ways<br />
                home, help<br />
                in one tap
              </h1>
              <p>
                Haven finds the safer of your route options, shows staffed places to wait nearby, lets the people
                you trust follow you live, and alerts them the moment you press SOS.
              </p>
            </div>
          )}
          <div className="btn-row">
            {alert ? (
              <>
                <Cta icon="shield" onClick={() => go('emergency')}>Open emergency</Cta>
                <Cta tone="dark" icon="check" onClick={cancelSos}>I'm safe, end alert</Cta>
              </>
            ) : (
              <>
                <Cta onClick={() => go('map')}>Open Safe Map</Cta>
                <Cta tone="dark" icon="chat" onClick={() => go('companion')}>Talk to Haven</Cta>
              </>
            )}
          </div>
        </div>
        <div className="hero-right">
          <Corners />
          <PixelShield cell={18} gap={3} />
          <div className="hero-cap">
            {alert
              ? <><span>■ Alert active</span><span>Location live // recording</span></>
              : <><span>■ Haven</span><span>Routes // places // live sharing // SOS</span></>}
          </div>
        </div>
      </section>

      <div className="stats">
        <Stat n="1" label="Voice stress" value="34" unit="/100" caption="Calm. Read 12 seconds ago." />
        <Stat n="2" label="Crowd level" value="3.1" unit="×" glyph="↑" caption="Above the usual for this hour." variant="alt" />
        <Stat n="3" label="Sound alerts" value="0" glyph="✓" caption="No screams or impacts in the last hour." />
        <Stat n="4" label="Can see you" value={sharing.length} unit=" people" caption={sharing.map((c) => c.name.split(' ')[0]).join(' and ')} variant="feature" />
      </div>

      <div className="grid-main">
        <Card title="Recent activity" action={<button className="link-btn" onClick={() => go('activity')}>See all →</button>}>
          <ol className="timeline">
            {activity.map((a, i) => (
              <li key={i}>
                <span className={`tl-icon tone-bg-${a.tone}`}><Icon name={KIND_ICON[a.kind]} size={15} /></span>
                <div className="tl-body">
                  <div className="tl-title">{a.title}</div>
                  <div className="tl-detail">{a.detail}</div>
                </div>
                <time>{a.t}</time>
              </li>
            ))}
          </ol>
        </Card>

        <div className="stack">
          <Card title="Safety check-in">
            <div className="checkin">
              <div className="checkin-time">
                <div>
                  <div className="big">{next}</div>
                  <div className="muted small">Next check-in</div>
                </div>
                <Icon name="clock" size={22} className="muted" />
              </div>
              <p className="small">
                If you don't confirm within 5 minutes of a check-in, your circle gets your location automatically.
              </p>
              {checkedAt && <p className="small tone-ok">Confirmed safe at {checkedAt}.</p>}
              <div className="btn-row">
                <button
                  className="btn btn-primary"
                  onClick={() => setCheckedAt(new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }))}
                >
                  <Icon name="check" size={15} /> I'm safe
                </button>
                <button className="btn btn-ghost" onClick={() => setNext((n) => (n === '22:30' ? '23:00' : '23:30'))}>
                  +30 min
                </button>
              </div>
            </div>
          </Card>

          <Card title="Trusted circle" action={<button className="link-btn" onClick={() => go('circle')}>Manage →</button>}>
            <ul className="people">
              {contacts.slice(0, 3).map((c) => (
                <li key={c.id}>
                  <span className="avatar sm">{c.initials}</span>
                  <div>
                    <div>{c.name}</div>
                    <div className="muted small">{c.relation}</div>
                  </div>
                  {c.sharing ? <Badge tone="ok">Can see you</Badge> : <Badge>Not sharing</Badge>}
                </li>
              ))}
            </ul>
          </Card>
        </div>
      </div>
    </div>
  )
}
