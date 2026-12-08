import { useEffect, useRef, useState } from 'react'
import { Icon } from '../components/Icon.jsx'
import { Badge, PageHead } from '../components/ui.jsx'
import { chat } from '../data.js'

const CANNED = [
  {
    me: { text: 'I’m nearly at the gate now.', emotion: 'Neutral', conf: 70 },
    ai: 'Good. Once you’re there, stand near the guard post where it’s brightest. Do you want me to let Priya know you’ve arrived?',
  },
  {
    me: { text: 'Yes. I feel better now, thank you.', emotion: 'Happy', conf: 61 },
    ai: 'I’m glad. I’ve told Priya you’re safe. I’ll keep monitoring in the background — just say “Haven” if you need me.',
  },
]

const EMOTION_TONE = { Fear: 'warn', Sad: 'neutral', Angry: 'danger', Neutral: 'neutral', Happy: 'ok' }
const REC_SECONDS = 8

export default function Companion() {
  const [msgs, setMsgs] = useState(chat)
  const [rec, setRec] = useState(0)
  const [typing, setTyping] = useState(false)
  const [draft, setDraft] = useState('')
  const turn = useRef(0)
  const end = useRef(null)

  useEffect(() => {
    end.current?.scrollIntoView({ block: 'end' })
  }, [msgs, typing])

  useEffect(() => {
    if (!rec) return
    const id = setTimeout(() => {
      if (rec === 1) {
        const c = CANNED[turn.current % CANNED.length]
        turn.current += 1
        send({ from: 'me', ...c.me }, c.ai)
      }
      setRec((r) => r - 1)
    }, 1000)
    return () => clearTimeout(id)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [rec])

  function send(message, reply) {
    setMsgs((m) => [...m, message])
    setTyping(true)
    setTimeout(() => {
      setTyping(false)
      setMsgs((m) => [...m, { from: 'ai', text: reply }])
    }, 1400)
  }

  function submit(e) {
    e.preventDefault()
    if (!draft.trim()) return
    send({ from: 'me', text: draft.trim(), emotion: 'Neutral', conf: 55 }, 'Thanks for telling me. I’m here with you. Would it help to share your location with someone right now?')
    setDraft('')
  }

  return (
    <div className="page page-chat">
      <PageHead eyebrow="Companion / 005 // Voice or text" hl="Talk" title="to Haven" sub="Haven listens for how you're feeling and can act for you, like sharing your route or calling someone." />

      <div className="chat">
        <div className="chat-log">
          {msgs.map((m, i) => (
            <div key={i} className={`msg ${m.from}`}>
              <div className="msg-who">{m.from === 'ai' ? '■ Haven' : 'You'}</div>
              <div className="bubble">{m.text}</div>
              {m.emotion && (
                <div className="msg-meta">
                  Sounded <Badge tone={EMOTION_TONE[m.emotion]}>{m.emotion}</Badge>
                  <span className="muted">{m.conf}%</span>
                </div>
              )}
            </div>
          ))}
          {typing && (
            <div className="msg ai">
              <div className="bubble typing"><span /><span /><span /></div>
            </div>
          )}
          <div ref={end} />
        </div>

        <form className="composer" onSubmit={submit}>
          <button
            type="button"
            className={`talk ${rec ? 'rec' : ''}`}
            onClick={() => setRec((r) => (r ? 0 : REC_SECONDS))}
            aria-label={rec ? 'Stop recording' : 'Hold to talk'}
          >
            <Icon name="mic" size={18} />
            {rec ? `Listening ${String(rec).padStart(2, '0')}s` : 'Hold to talk'}
          </button>
          <input
            value={draft}
            onChange={(e) => setDraft(e.target.value)}
            placeholder="Or type a message"
            aria-label="Message"
          />
          <button className="btn btn-primary icon-btn" type="submit" aria-label="Send">
            <Icon name="send" size={16} />
          </button>
        </form>
      </div>
    </div>
  )
}
