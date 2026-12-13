// My own live sharing: whether I am sharing (normal or SOS), and the position last sent.
// The sender runs at the app level (App.jsx), so it keeps going whichever page is open.
import { useEffect, useSyncExternalStore } from 'react'
import { get, post } from './api.js'
import { keepScreenOn } from './location.js'

let state = { share: null, last: null, error: null }
const listeners = new Set()
function set(next) { state = { ...state, ...next }; listeners.forEach((l) => l()) }

export function useMyShare() {
  return useSyncExternalStore((l) => { listeners.add(l); return () => listeners.delete(l) }, () => state)
}

// Call after anything that may start or stop sharing (share, stop, SOS, I'm safe, trip end).
export function refreshMyShare() {
  return get('/v1/shares/mine').then((r) => set({ share: r.share })).catch(() => {})
}
export function clearMyShare() { set({ share: null, last: null, error: null }) }

// While a share is running: watch the position and send it every `everySeconds`.
export function useLiveSender(active, everySeconds = 5) {
  useEffect(() => {
    if (!active || !navigator.geolocation) return
    let lastSent = 0
    let lock = null
    let latest = null
    const send = () => {
      if (!latest) return
      lastSent = Date.now()
      const p = latest
      post('/v1/position', { lon: p.lon, lat: p.lat, accuracy: p.accuracy })
        .then(() => set({ last: { ...p, at: Date.now() }, error: null }))
        .catch(() => set({ error: 'Could not send your position. Check your connection.' }))
    }
    const id = navigator.geolocation.watchPosition((pos) => {
      latest = { lon: pos.coords.longitude, lat: pos.coords.latitude, accuracy: pos.coords.accuracy }
      if (Date.now() - lastSent >= everySeconds * 1000) send()
    }, () => set({ error: 'Location is off, so the people you share with cannot see where you are.' }),
    { enableHighAccuracy: true, maximumAge: 0 })
    // Standing still gives few new GPS readings: resend the latest one so viewers see it is fresh.
    const t = setInterval(() => { if (Date.now() - lastSent >= everySeconds * 1000) send() }, everySeconds * 1000)
    keepScreenOn().then((l) => { lock = l })
    return () => { navigator.geolocation.clearWatch(id); clearInterval(t); lock?.release?.() }
  }, [active, everySeconds])
}
