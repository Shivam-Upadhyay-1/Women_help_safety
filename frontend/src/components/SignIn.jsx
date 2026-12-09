import { useState } from 'react'
import { requestCode, verifyCode } from '../lib/api.js'
import { Corners, Cta } from './ui.jsx'

export default function SignIn({ onClose, reason }) {
  const [step, setStep] = useState('email')
  const [email, setEmail] = useState('')
  const [code, setCode] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState(null)

  async function send(e) {
    e.preventDefault()
    setBusy(true); setError(null)
    try { await requestCode(email); setStep('code') } catch (err) { setError(err.message) }
    setBusy(false)
  }
  async function verify(e) {
    e.preventDefault()
    setBusy(true); setError(null)
    try { await verifyCode(email, code); onClose(true) } catch (err) { setError(err.message) }
    setBusy(false)
  }

  return (
    <div className="modal-backdrop" role="dialog" aria-modal="true" aria-labelledby="signin-title">
      <div className="modal modal-left">
        <Corners />
        <div className="eyebrow"><span className="eyebrow-sq" />Account / sign in</div>
        <h2 id="signin-title">{step === 'email' ? 'Sign in with your email' : 'Enter your code'}</h2>
        {reason && step === 'email' && <p>{reason}</p>}
        {step === 'email' ? (
          <form onSubmit={send} className="form">
            <label className="field">
              <span>Email</span>
              <input type="email" autoComplete="email" required value={email} onChange={(e) => setEmail(e.target.value)} autoFocus />
            </label>
            <p className="small muted">We email you a 6-digit code. No password. Your email is never shown to other people.</p>
            {error && <p className="form-error">{error}</p>}
            <div className="modal-actions">
              <button type="button" className="btn btn-ghost" onClick={() => onClose(false)}>Cancel</button>
              <Cta type="submit">{busy ? 'Sending…' : 'Send code'}</Cta>
            </div>
          </form>
        ) : (
          <form onSubmit={verify} className="form">
            <p>We sent a code to <strong>{email}</strong>. It expires in 10 minutes.</p>
            <label className="field">
              <span>6-digit code</span>
              <input inputMode="numeric" autoComplete="one-time-code" pattern="[0-9]{6}" maxLength={6} required
                     value={code} onChange={(e) => setCode(e.target.value.replace(/\D/g, ''))} autoFocus />
            </label>
            {error && <p className="form-error">{error}</p>}
            <div className="modal-actions">
              <button type="button" className="btn btn-ghost" onClick={() => setStep('email')}>Back</button>
              <Cta type="submit">{busy ? 'Checking…' : 'Sign in'}</Cta>
            </div>
          </form>
        )}
      </div>
    </div>
  )
}
