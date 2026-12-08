import { useState } from 'react'
import { Icon } from '../components/Icon.jsx'
import { Card, PageHead } from '../components/ui.jsx'
import { fullLog } from '../data.js'

const KIND_ICON = { crowd: 'crowd', checkin: 'check', sound: 'sound', share: 'share', voice: 'mic', route: 'nav', sos: 'alert' }
const TABS = [
  { id: 'all', label: 'All' },
  { id: 'alerts', label: 'Alerts', test: (e) => e.tone === 'danger' || e.tone === 'warn' },
  { id: 'checkin', label: 'Check-ins', test: (e) => e.kind === 'checkin' },
  { id: 'route', label: 'Walks', test: (e) => e.kind === 'route' },
]

export default function Activity() {
  const [tab, setTab] = useState('all')
  const t = TABS.find((x) => x.id === tab)
  const rows = t.test ? fullLog.filter(t.test) : fullLog

  return (
    <div className="page">
      <PageHead eyebrow="Activity / 007 // Last 30 days" hl="Log" title="of events" sub="Everything Haven noticed or did, newest first." />
      <div className="tabs">
        {TABS.map((x) => (
          <button key={x.id} className={`tab ${tab === x.id ? 'on' : ''}`} onClick={() => setTab(x.id)}>{x.label}</button>
        ))}
      </div>
      <Card pad={false}>
        <ol className="timeline timeline-table">
          {rows.map((a, i) => (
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
    </div>
  )
}
