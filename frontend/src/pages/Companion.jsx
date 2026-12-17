import { useEffect, useState } from 'react'
import ChatPanel from '../components/ChatPanel.jsx'
import { Cta, PageHead } from '../components/ui.jsx'
import { del, get, useAuth } from '../lib/api.js'

// Haven's companion: answers from Haven's safety guidance and what you asked it to remember,
// switches to short, step-by-step answers when you may be in danger, and can act for you.
export default function Companion({ go, sos, requestSos, cancelSos, toast, requireSignIn }) {
  const auth = useAuth()
  const [notes, setNotes] = useState([])
  const loadNotes = () => auth.token && get('/v1/companion/notes').then((r) => setNotes(r.notes)).catch(() => {})
  useEffect(() => { loadNotes() }, [auth.token]) // eslint-disable-line react-hooks/exhaustive-deps

  if (!auth.token) {
    return (
      <div className="page">
        <PageHead eyebrow="Companion // Text" hl="Talk" title="to Haven" sub="Ask how to stay safe, or tell Haven what is happening." />
        <div className="card pad-card"><p>Sign in to talk to Haven's companion.</p>
          <div className="btn-row mt"><Cta onClick={() => requireSignIn('Sign in to talk to the companion.')}>Sign in</Cta></div></div>
      </div>
    )
  }
  async function clearChat() {
    if (!window.confirm('Delete this conversation? Haven keeps it for 7 days at most anyway.')) return
    await del('/v1/companion/history').catch(() => {})
    window.dispatchEvent(new Event('haven:companion'))
  }
  async function forget(id) { await del(`/v1/companion/notes/${id}`).catch(() => {}); loadNotes() }

  return (
    <div className="page page-chat">
      <PageHead eyebrow="Companion // Text" hl="Talk" title="to Haven"
        sub="Ask how to stay safe, or tell Haven what is happening. It can suggest places, open a route, and offer to start an SOS or call your circle." />
      <ChatPanel sosMode={sos.status === 'active'} go={go} requestSos={requestSos} cancelSos={cancelSos} toast={toast} />
      <div className="companion-foot small muted">
        <span>Advice comes from Haven's safety guidance (not yet checked by an expert). Conversations are kept 7 days.</span>
        <button className="link-btn" onClick={clearChat}>Delete conversation</button>
      </div>
      {notes.length > 0 && (
        <div className="companion-notes">
          <div className="panel-title"><h2>Things you asked Haven to remember</h2><span className="muted small">[{notes.length}]</span></div>
          <ul>{notes.map((n) => <li key={n.id}><span>{n.text}</span><button className="link-btn danger" onClick={() => forget(n.id)}>Forget</button></li>)}</ul>
        </div>
      )}
    </div>
  )
}
