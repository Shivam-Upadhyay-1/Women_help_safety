import { useState } from 'react'
import { Icon } from '../components/Icon.jsx'
import { Card, Cta, PageHead, Toggle } from '../components/ui.jsx'
import { contacts as initial } from '../data.js'

export default function Circle() {
  const [list, setList] = useState(initial)
  const set = (id, sharing) => setList((l) => l.map((c) => (c.id === id ? { ...c, sharing } : c)))

  return (
    <div className="page">
      <PageHead eyebrow="Trusted circle / 006 // Contact order" hl="Your" title="circle" sub="These people are contacted, in this order, when an alert starts.">
        <Cta icon="plus">Add person</Cta>
      </PageHead>

      <Card pad={false}>
        <table className="table table-lg">
          <thead>
            <tr><th>#</th><th>Name</th><th>Phone</th><th>Contacted by</th><th>Live location</th><th /></tr>
          </thead>
          <tbody>
            {list.map((c, i) => (
              <tr key={c.id}>
                <td className="muted num">{i + 1}</td>
                <td>
                  <div className="person">
                    <span className="avatar sm">{c.initials}</span>
                    <div>
                      <div>{c.name}</div>
                      <div className="muted small">{c.relation}</div>
                    </div>
                  </div>
                </td>
                <td className="muted num">{c.phone}</td>
                <td>{c.via.map((v) => <span key={v} className="tag">{v}</span>)}</td>
                <td><Toggle checked={c.sharing} onChange={(v) => set(c.id, v)} label={`Share location with ${c.name}`} /></td>
                <td className="right"><button className="link-btn">Edit</button></td>
              </tr>
            ))}
          </tbody>
        </table>
      </Card>

      <p className="muted small mt">
        People only see your live location while sharing is on, or during an active alert. Each person gets a text explaining what Haven is when you add them.
      </p>
    </div>
  )
}
