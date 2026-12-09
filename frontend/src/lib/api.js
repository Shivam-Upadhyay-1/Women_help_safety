// Small client for the Haven map API. The session token lives in localStorage;
// no API keys are ever in the app.
import { useSyncExternalStore } from 'react'

const TOKEN_KEY = 'haven.token'
const USER_KEY = 'haven.user'

let state = {
  token: localStorage.getItem(TOKEN_KEY),
  user: JSON.parse(localStorage.getItem(USER_KEY) || 'null'),
}
const listeners = new Set()

function setState(next) {
  state = { ...state, ...next }
  if (state.token) localStorage.setItem(TOKEN_KEY, state.token)
  else localStorage.removeItem(TOKEN_KEY)
  if (state.user) localStorage.setItem(USER_KEY, JSON.stringify(state.user))
  else localStorage.removeItem(USER_KEY)
  listeners.forEach((l) => l())
}

export function useAuth() {
  return useSyncExternalStore((l) => { listeners.add(l); return () => listeners.delete(l) }, () => state)
}

export class ApiError extends Error {
  constructor(message, status) { super(message); this.status = status }
}

export async function api(method, path, body, { signal } = {}) {
  const headers = { 'Content-Type': 'application/json' }
  if (state.token) headers.Authorization = `Bearer ${state.token}`
  let res
  try {
    res = await fetch(path, { method, headers, body: body ? JSON.stringify(body) : undefined, signal })
  } catch (e) {
    if (e.name === 'AbortError') throw e
    throw new ApiError('No connection to Haven. Saved places still work offline.', 0)
  }
  if (res.status === 401 && state.token) setState({ token: null, user: null })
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
