// Location: asked for only when needed, and the map still works if it is refused.
import { useEffect, useRef, useState } from 'react'

export function useLocation({ watch = false } = {}) {
  const [pos, setPos] = useState(null)          // { lon, lat, accuracy, at }
  const [status, setStatus] = useState('idle')  // idle | asking | ok | denied | unavailable
  const watchId = useRef(null)

  function onPos(p) {
    setPos({ lon: p.coords.longitude, lat: p.coords.latitude, accuracy: p.coords.accuracy, at: Date.now() })
    setStatus('ok')
  }
  function onErr(e) { setStatus(e.code === 1 ? 'denied' : 'unavailable') }

  function request() {
    if (!('geolocation' in navigator)) { setStatus('unavailable'); return }
    setStatus('asking')
    navigator.geolocation.getCurrentPosition(onPos, onErr, { enableHighAccuracy: true, timeout: 15000, maximumAge: 10000 })
  }

  useEffect(() => {
    if (!watch || !('geolocation' in navigator)) return
    watchId.current = navigator.geolocation.watchPosition(onPos, onErr, { enableHighAccuracy: true, maximumAge: 5000 })
    return () => navigator.geolocation.clearWatch(watchId.current)
  }, [watch])

  // Picking a point on the map stands in for GPS (no GPS, or permission refused).
  function setManual(lon, lat) { setPos({ lon, lat, accuracy: null, at: Date.now(), manual: true }); setStatus('ok') }

  return { pos, status, request, setManual }
}

// Keep the screen on while sharing, so the browser keeps sending location.
export async function keepScreenOn() {
  try { return await navigator.wakeLock?.request('screen') } catch { return null }
}

export function distanceM(a, b) {
  const R = 6371008.8, rad = Math.PI / 180
  const dLat = (b[1] - a[1]) * rad, dLon = (b[0] - a[0]) * rad
  const s = Math.sin(dLat / 2) ** 2 + Math.cos(a[1] * rad) * Math.cos(b[1] * rad) * Math.sin(dLon / 2) ** 2
  return 2 * R * Math.asin(Math.sqrt(s))
}

// Distance from a point to a polyline, metres (for the off-route warning).
export function distanceToLine(p, line) {
  let best = Infinity
  const k = Math.cos(p[1] * Math.PI / 180)
  const X = (q) => [(q[0] - p[0]) * 111320 * k, (q[1] - p[1]) * 110540]
  for (let i = 0; i < line.length - 1; i++) {
    const a = X(line[i]), b = X(line[i + 1])
    const dx = b[0] - a[0], dy = b[1] - a[1]
    const t = Math.max(0, Math.min(1, -(a[0] * dx + a[1] * dy) / (dx * dx + dy * dy || 1)))
    const x = a[0] + t * dx, y = a[1] + t * dy
    best = Math.min(best, Math.hypot(x, y))
  }
  return best
}

export function fmtDistance(m) {
  if (m == null) return '—'
  return m < 1000 ? `${Math.round(m / 10) * 10} m` : `${(m / 1000).toFixed(1)} km`
}

export function fmtDuration(s) {
  if (s == null) return '—'
  const m = Math.round(s / 60)
  return m < 60 ? `${m} min` : `${Math.floor(m / 60)} h ${m % 60} min`
}
