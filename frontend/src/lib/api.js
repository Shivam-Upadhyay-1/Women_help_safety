// Small client for the Haven map API. No API keys are ever in the app.
//
// Sessions are per tab: each tab keeps its own account in sessionStorage, so two tabs can be two different
// people (e.g. Riya pressing SOS while Lakshmi watches). localStorage only remembers the last account
// signed in, so a newly opened tab starts signed in as that one.
import { useSyncExternalStore } from 'react'

const TOKEN_KEY = 'haven.token'
const USER_KEY = 'haven.user'

function read(store) {
  try {
    const token = store.getItem(TOKEN_KEY)
    return token ? { token, user: JSON.parse(store.getItem(USER_KEY) || 'null') } : null
  } catch { return null }
}

const ownSession = read(sessionStorage)
const remembered = ownSession ? null : read(localStorage)
let state = ownSession || remembered || { token: null, user: null }
const listeners = new Set()

function write(store, s) {
  try {
    if (s.token) store.setItem(TOKEN_KEY, s.token); else store.removeItem(TOKEN_KEY)
    if (s.user) store.setItem(USER_KEY, JSON.stringify(s.user)); else store.removeItem(USER_KEY)
  } catch { /* private mode: the session lives in memory only */ }
}

function setState(next) {
  const before = state.token
  state = { ...state, ...next }
  write(sessionStorage, state)
  // The remembered account for new tabs: updated on sign-in; on sign-out cleared only if it was this one.
  if (state.token) write(localStorage, state)
  else if (read(localStorage)?.token === before) write(localStorage, state)
  listeners.forEach((l) => l())
}

// A new tab starts as the remembered account but swaps that shared session for one of its own straight
// away, so signing out in this tab can never end the session another tab is using.
if (remembered) {
  fetch('/v1/auth/session', { method: 'POST', headers: { Authorization: `Bearer ${remembered.token}` } })
    .then((r) => (r.ok ? r.json() : Promise.reject(r.status)))
    .then((r) => { if (state.token === remembered.token) setState({ token: r.token, user: r.user }) })
    .catch((status) => { if (status === 401 && state.token === remembered.token) setState({ token: null, user: null }) })
}

export function useAuth() {
  return useSyncExternalStore((l) => { listeners.add(l); return () => listeners.delete(l) }, () => state)
}

export class ApiError extends Error {
  constructor(message, status) { super(message); this.status = status }
}

export async function api(method, path, body, { signal } = {}) {
  const headers = { 'Content-Type': 'application/json' }
  const used = state.token
  if (used) headers.Authorization = `Bearer ${used}`
  let res
  try {
    res = await fetch(path, { method, headers, body: body ? JSON.stringify(body) : undefined, signal })
  } catch (e) {
    if (e.name === 'AbortError') throw e
    throw new ApiError('No connection to Haven. Saved places still work offline.', 0)
  }
  // Signed out only if the session this request used is still the current one: an old tab or a request
  // that started before a new sign-in must not sign out a fresh session.
  if (res.status === 401 && used && used === state.token) setState({ token: null, user: null })
  let data = null
  try { data = await res.json() } catch { /* empty body */ }
  if (!res.ok) {
    const detail = data?.detail
    const msg = typeof detail === 'string' ? detail : Array.isArray(detail) ? 'Some details are missing or not valid.' : 'Something went wrong.'
    throw new ApiError(msg, res.status)
  }
  return data
}

export const get = (p, o) => api('GET', p, null, o)
export const post = (p, b, o) => api('POST', p, b, o)
export const del = (p) => api('DELETE', p)
export const patch = (p, b) => api('PATCH', p, b)

export async function requestCode(email) { return post('/v1/auth/code', { email }) }

export async function verifyCode(email, code) {
  const r = await post('/v1/auth/verify', { email, code })
  setState({ token: r.token, user: r.user })
  connectSocket()
  return r.user
}

export async function refreshMe() {
  if (!state.token) return null
  try {
    const u = await get('/v1/me')
    setState({ user: u })
    return u
  } catch { return null }
}

export async function signOut() {
  try { await post('/v1/auth/signout') } catch { /* ignore */ }
  setState({ token: null, user: null })
  socket?.close()
}

export function setUser(user) { setState({ user }) }

// Local test build only (npm run serve:test): sign in with a test profile's ready-made session.
// The profile's stored key is only used to start a fresh session for this tab, so signing out here
// never breaks the profile or another tab signed in as the same person.
export async function signInWithToken(profileKey) {
  let r
  try {
    const res = await fetch('/v1/auth/session', { method: 'POST', headers: { Authorization: `Bearer ${profileKey}` } })
    if (!res.ok) throw new Error()
    r = await res.json()
  } catch {
    throw new Error('That test profile has expired. Run make_test_profiles.py again.')
  }
  setState({ token: r.token, user: r.user })
  connectSocket()
  return r.user
}

// ---------------- live updates ----------------
let socket = null
const handlers = new Set()
export function onLive(fn) { handlers.add(fn); return () => handlers.delete(fn) }

export function connectSocket() {
  if (!state.token || (socket && socket.readyState <= 1)) return
  const proto = location.protocol === 'https:' ? 'wss' : 'ws'
  socket = new WebSocket(`${proto}://${location.host}/v1/ws?token=${encodeURIComponent(state.token)}`)
  socket.onmessage = (e) => {
    try { const msg = JSON.parse(e.data); handlers.forEach((h) => h(msg)) } catch { /* ignore */ }
  }
  const ping = setInterval(() => socket?.readyState === 1 && socket.send('ping'), 25000)
  socket.onclose = () => {
    clearInterval(ping)
    if (state.token) setTimeout(connectSocket, 5000)
  }
}

// A random id for this device, used only to split people fairly across escape places.
export function deviceId() {
  let id = localStorage.getItem('haven.device')
  if (!id) { id = crypto.randomUUID().slice(0, 18); localStorage.setItem('haven.device', id) }
  return id
}
