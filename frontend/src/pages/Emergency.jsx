import { useEffect, useState } from 'react'
import { Icon } from '../components/Icon.jsx'
import { Badge, Card, Corners, Cta, PageHead, PixelShield } from '../components/ui.jsx'
import { get, onLive } from '../lib/api.js'

const STEPS = [
  { title: 'Alert started', detail: 'SOS button pressed' },
  { title: 'Checking in with you', detail: 'Asked “Are you okay?” — no clear answer in 10 s' },
  { title: 'Trusted circle notified', detail: 'Email, and SMS and a call to contacts with a phone number' },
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

// What each SMS/call job status means to the user.
// "ok" for a call means the phone started dialling: never "Answered", "Seen" or "On the way".
const JOB_WORDS = {
  queued: ['Waiting', 'neutral'], sending: ['Sending', 'info'], error: ['Failed', 'warn'],
  expired: ['Not sent: SMS/call phone offline', 'warn'], cancelled: ['Cancelled: you ended the alert', 'neutral'],
}
function jobBadge(kind, status, wait) {
  if (!status) return null
  if (status === 'ok') return <Badge tone="ok">{kind}: {kind === 'Call' ? 'Called' : 'Sent'}</Badge>
  const [word, tone] = JOB_WORDS[status] || [status, 'neutral']
  return <Badge tone={tone}>{kind}: {word}{status === 'queued' && wait != null ? ` (next in ${wait} s)` : ''}</Badge>
}

function countsLine(r) {
  if (!r || r.error || r.emailed == null) return null
  const parts = [`Email to ${r.emailed}`]
  if (r.gateway_enabled !== false) parts.push(`SMS to ${r.sms_queued ?? 0}`, `calls to ${r.calls_queued ?? 0}`)
  return parts.join(', ')
}

// Real status of the alert, refreshed on each live update and every 5 s as a fallback.
function useSosStatus(sosId) {
  const [status, setStatus] = useState(null)
  useEffect(() => {
    if (!sosId) { setStatus(null); return }
    let alive = true
    const load = () => get(`/v1/sos/${sosId}`).then((r) => alive && setStatus(r)).catch(() => {})
    load()
    const off = onLive((m) => { if (m.type === 'sos_update' && m.sos_id === sosId) load() })
    const t = setInterval(load, 5000)
    return () => { alive = false; off(); clearInterval(t) }
  }, [sosId])
  return status
}

function ToldList({ live }) {
  return (
    <>
    <ul className="people">
      {live.contacts.map((c, i) => {
        const firstWaitingCall = live.contacts.findIndex((x) => x.call === 'queued') === i
        return (
          <li key={`${c.name}-${i}`} className="told-row">
            <span className="avatar sm">{c.name.slice(0, 2).toUpperCase()}</span>
            <div>
              <div>{c.name}{c.relation ? <span className="muted small"> ({c.relation})</span> : null}</div>
              <div className="told-chips mt-xs">
                <Badge tone={live.email_mode === 'log' ? 'warn' : 'ok'}>{live.email_mode === 'log' ? 'Email: not sent (test mode)' : 'Email: sent'}</Badge>
                {!c.has_phone && <Badge>No phone number saved</Badge>}
                {jobBadge('SMS', c.sms)}
                {jobBadge('Call', c.call, firstWaitingCall ? live.next_call_in : null)}
                {c.safe_sms && jobBadge('Safe now SMS', c.safe_sms)}
              </div>
            </div>
          </li>
        )
      })}
      {!live.contacts.length && <li className="muted small">No one in your trusted circle yet.</li>}
    </ul>
    <div className={`gw-line mt ${live.gateway.online ? 'on' : ''}`}>
      <span className={`dot ${live.gateway.online ? 'dot-ok' : 'dot-warn'}`} />
      {!live.gateway.enabled ? 'SMS/call phone: not set up' : `SMS/call phone: ${live.gateway.online ? 'online' : 'offline'}`}
    </div>
  </>
  )
}

export default function Emergency({ sos, requestSos, cancelSos, ending, go, stepCount, sosResult, lastSosId, myShare }) {
  const sosId = sos.sosId || sosResult?.sos_id || null
  const live = useSosStatus(sos.status === 'active' ? sosId : lastSosId)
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
        {lastSosId && live && (
          <Card title="Your last alert" index="3">
            <p className="small muted">
              Ended {live.ended_at ? new Date(live.ended_at).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }) : ''}.
              Calls still waiting were cancelled; people who got the SOS SMS are told you are safe.
            </p>
            <ToldList live={live} />
          </Card>
        )}
      </div>
    )
  }

  const elapsed = Math.floor((Date.now() - sos.startedAt) / 1000)
  const mmss = `${String(Math.floor(elapsed / 60)).padStart(2, '0')}:${String(elapsed % 60).padStart(2, '0')}`
  const counts = countsLine(sosResult)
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
          <button className="btn btn-outline-light" onClick={cancelSos} disabled={ending}>{ending ? 'Telling your contacts…' : "I'm safe, end alert"}</button>
        </div>
      </div>

      {sosResult && (
        <div className={`notice ${sosResult.error ? 'notice-warn' : 'notice-info'}`}>
          <Icon name={sosResult.error ? 'alert' : 'check'} size={18} />
          <div className="notice-text">
            <strong>{sosResult.error ? 'Contacts could not be told' : 'Your contacts were told'}</strong>
            <p>{sosResult.error || (sosResult.restored ? 'This alert is still active from before. The list on the right shows what happened.'
              : `${sosResult.email_mode === 'log' ? `${sosResult.emailed} emails written to the test log (not sent)` : `${sosResult.emailed} emailed your location`}, `
                + `${sosResult.in_app} alerted in the app, ${sosResult.sms_queued ?? 0} SMS and ${sosResult.calls_queued ?? 0} calls queued`
                + `${sosResult.no_phone ? ` (${sosResult.no_phone} without a phone number)` : ''}.`
                + `${sosResult.gateway_enabled && !sosResult.gateway_online ? ' SMS/call phone offline: they will go if it reconnects within 10 minutes.' : ''}`
                + `${sosResult.gateway_enabled === false ? ' Automatic SMS and calls are not set up.' : ''}`)}</p>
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
                      <div className="tl-detail">{state === 'todo' ? 'Waiting' : i === 2 && counts ? counts : s.detail}</div>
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
            {!sosId && <p className="small muted">{sosResult?.error || 'Sending the alert…'}</p>}
            {sosId && !live && <p className="small muted">Loading…</p>}
            {live && <ToldList live={live} />}
          </Card>

          <Card title="Shared location" index="4">
            {(() => {
              const sh = myShare?.share
              const last = myShare?.last
              const watchers = sh?.viewers?.length || 0
              return (
                <>
                  <div className="loc">
                    <Icon name="pin" size={18} />
                    <div>
                      {last ? (
                        <>
                          <div>{last.lat.toFixed(5)}° N, {last.lon.toFixed(5)}° E</div>
                          <div className="muted small">Sent {Math.max(0, Math.round((Date.now() - last.at) / 1000))} s ago{last.accuracy ? ` · accurate to ${Math.round(last.accuracy)} m` : ''}</div>
                        </>
                      ) : <div className="muted small">{myShare?.error || 'Waiting for your location…'}</div>}
                    </div>
                  </div>
                  <p className="small mt">
                    {!sh ? 'Live sharing has not started.'
                      : watchers ? `${sh.viewers.join(', ')} can follow you live on their Live page${sh.with_route ? ', with the route you were taking' : ''}.`
                        : 'Nobody in your circle has a Haven account, so nobody can follow you live. They got your location by email and SMS.'}
                  </p>
                  {myShare?.error && last && <p className="small tone-warn">{myShare.error}</p>}
                  <p className="small muted">Keep this page open: your phone sends your location every few seconds while it is on screen.</p>
                </>
              )
            })()}
            <button className="btn btn-ghost full mt" onClick={() => go('map')}>
              <Icon name="map" size={16} /> Open safe map
            </button>
          </Card>
        </div>
      </div>
    </div>
  )
}
