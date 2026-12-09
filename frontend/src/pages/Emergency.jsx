import { Icon } from '../components/Icon.jsx'
import { Badge, Card, Corners, Cta, PageHead, PixelShield } from '../components/ui.jsx'
import { contacts } from '../data.js'

const STEPS = [
  { title: 'Alert started', detail: 'SOS button pressed' },
  { title: 'Checking in with you', detail: 'Asked “Are you okay?” — no clear answer in 10 s' },
  { title: 'Trusted circle notified', detail: 'SMS and call to 3 contacts' },
  { title: 'Live location shared', detail: 'Updating every 10 s until you end the alert' },
  { title: 'Companion on the line', detail: 'Haven keeps talking to you and recording audio' },
]

const TRANSCRIPT = [
  { from: 'ai', text: 'I’ve sent an alert. Are you okay? You can just say yes or no.' },
  { from: 'me', text: '(no clear response)' },
  { from: 'ai', text: 'Priya and your mother have your location. Keep walking towards the park gate if you can, it’s 3 minutes ahead.' },
  { from: 'ai', text: 'You’re doing well. Can you tell me what you see around you?' },
]

const TRIGGERS = [
  { icon: 'alert', title: 'You press SOS', detail: 'Top right on every screen, or press the power button 5 times on your phone.' },
  { icon: 'sound', title: 'A scream or impact is heard', detail: 'Only when the match is above your chosen sensitivity.' },
  { icon: 'clock', title: 'You miss a check-in', detail: 'After a 5-minute grace period.' },
  { icon: 'mic', title: 'Your voice sounds distressed', detail: 'Stress stays above 60 for 30 s while you’re out alone.' },
]

export default function Emergency({ sos, requestSos, cancelSos, go, stepCount, sosResult }) {
  if (sos.status !== 'active') {
    return (
      <div className="page">
        <PageHead
          eyebrow="Emergency / 004 // Standby"
          hl="No alert"
          title="is active"
          sub="This is what starts an alert, and what Haven does once one is running."
        />
        <div className="grid-2">
          <Card title="What starts an alert" index="1">
            <ul className="trigger-list">
              {TRIGGERS.map((t) => (
                <li key={t.title}>
                  <span className="tl-icon"><Icon name={t.icon} size={15} /></span>
                  <div>
                    <div className="tl-title">{t.title}</div>
                    <div className="tl-detail">{t.detail}</div>
                  </div>
                </li>
              ))}
            </ul>
          </Card>
          <Card title="What Haven does next" index="2">
            <div className="emer-idle-art">
              <Corners />
              <PixelShield cell={11} gap={2} />
            </div>
            <ol className="steps steps-static">
              {STEPS.map((s, i) => (
                <li key={s.title}>
                  <span className="step-n">{i + 1}</span>
                  <div>
                    <div className="tl-title">{s.title}</div>
                    <div className="tl-detail">{s.detail}</div>
                  </div>
                </li>
              ))}
            </ol>
            <div className="btn-row mt">
              <Cta tone="red" icon="alert" onClick={() => requestSos()}>Start an alert</Cta>
              <span className="muted small">You get 5 seconds to cancel.</span>
            </div>
          </Card>
        </div>
      </div>
    )
  }

  const elapsed = Math.floor((Date.now() - sos.startedAt) / 1000)
  const mmss = `${String(Math.floor(elapsed / 60)).padStart(2, '0')}:${String(elapsed % 60).padStart(2, '0')}`
  const notified = sos.step >= 2
  const lines = TRANSCRIPT.slice(0, Math.min(TRANSCRIPT.length, sos.step + 1))

  return (
    <div className="page">
      <div className="emergency-head">
        <Corners />
        <div>
          <div className="eh-label"><span className="dot dot-danger" /> EMERGENCY / ALERT ACTIVE // {mmss}</div>
          <h1><span className="px">Help</span> is being<br />arranged</h1>
          <p>Stay where people can see you. If you can, walk towards Lakeside Park east gate.</p>
        </div>
        <div className="btn-row">
          <a className="btn btn-light" href="tel:112"><Icon name="phone" size={16} /> Call 112</a>
          <button className="btn btn-outline-light" onClick={cancelSos}>I'm safe, end alert</button>
        </div>
      </div>

      {sosResult && (
        <div className={`notice ${sosResult.error ? 'notice-warn' : 'notice-info'}`}>
          <Icon name={sosResult.error ? 'alert' : 'check'} size={18} />
          <div className="notice-text">
            <strong>{sosResult.error ? 'Contacts could not be told' : 'Your contacts were told'}</strong>
            <p>{sosResult.error || `${sosResult.emailed} emailed your location, ${sosResult.in_app} alerted in the app.`}</p>
          </div>
        </div>
      )}
      <div className="grid-main">
        <div className="stack">
          <Card title="Progress" index="1">
            <ol className="steps">
              {STEPS.map((s, i) => {
                const state = i < sos.step ? 'done' : i === sos.step ? 'now' : 'todo'
                return (
                  <li key={s.title} className={state}>
                    <span className="step-n">{state === 'done' ? <Icon name="check" size={14} strokeWidth={2.25} /> : i + 1}</span>
                    <div>
                      <div className="tl-title">{s.title}</div>
                      <div className="tl-detail">{state === 'todo' ? 'Waiting' : s.detail}</div>
                    </div>
                    {state === 'now' && i < stepCount - 1 && <span className="muted small">In progress</span>}
                  </li>
                )
              })}
            </ol>
          </Card>

          <Card title="Conversation" action={<span className="muted small inline" style={{ gap: 6 }}><Icon name="mic" size={14} />REC</span>}>
            <div className="transcript">
              {lines.map((l, i) => (
                <div key={i} className={`t-line ${l.from}`}>
                  <span className="t-who">{l.from === 'ai' ? 'Haven' : 'You'}</span>
                  <p>{l.text}</p>
                </div>
              ))}
            </div>
          </Card>
        </div>

        <div className="stack">
          <Card title="Who has been told" index="3">
            <ul className="people">
              {contacts.slice(0, 3).concat(contacts[3]).map((c, i) => {
                const state = !notified ? 'pending' : i === 2 ? 'sent' : 'seen'
                return (
                  <li key={c.id}>
                    <span className="avatar sm">{c.initials}</span>
                    <div>
                      <div>{c.name}</div>
                      <div className="muted small">{c.via.join(' · ')}</div>
                    </div>
                    {state === 'pending' && <Badge>Queued</Badge>}
                    {state === 'sent' && <Badge tone="info">Delivered</Badge>}
                    {state === 'seen' && <Badge tone="ok">{i === 0 ? 'On the way' : 'Seen'}</Badge>}
                  </li>
                )
              })}
            </ul>
          </Card>

          <Card title="Shared location" index="4">
            <div className="loc">
              <Icon name="pin" size={18} />
              <div>
                <div>Market Rd, near Station Rd junction</div>
                <div className="muted small">12.9716° N, 77.6412° E · accurate to 8 m</div>
              </div>
            </div>
            <button className="btn btn-ghost full mt" onClick={() => go('map')}>
              <Icon name="map" size={16} /> Open safe map
            </button>
          </Card>
        </div>
      </div>
    </div>
  )
}
