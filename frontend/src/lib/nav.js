// Hand-off from the companion to Safe Map: "Go here" opens Safe Map with walking routes to the place.
let pending = null
const listeners = new Set()

export function requestRoute(place) {
  pending = { ...place, at: Date.now() }
  listeners.forEach((l) => l())
}
export function takeRoute() { const p = pending; pending = null; return p }
export function onRouteRequest(fn) { listeners.add(fn); return () => listeners.delete(fn) }
export function hasPendingRoute() { return !!pending }

// The user's position for the companion: the last position sent while sharing, else a quick fresh fix.
// In SOS mode it asks for permission if needed; otherwise only when permission was already given.
export async function companionPosition(last, ask = false) {
  if (last && Date.now() - last.at < 60000) return { lon: last.lon, lat: last.lat, accuracy: last.accuracy }
  if (!navigator.geolocation) return null
  if (!ask) {
    try {
      const p = await navigator.permissions?.query({ name: 'geolocation' })
      if (p && p.state !== 'granted') return null
    } catch { /* permissions API missing: try anyway */ }
  }
  return new Promise((resolve) => navigator.geolocation.getCurrentPosition(
    (p) => resolve({ lon: p.coords.longitude, lat: p.coords.latitude, accuracy: p.coords.accuracy }),
    () => resolve(null), { enableHighAccuracy: true, timeout: 5000, maximumAge: 60000 }))
}
