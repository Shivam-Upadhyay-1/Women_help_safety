// Haven covers several areas (config.areas). The current one is where the person is, otherwise the last one
// they picked, otherwise the first.
import { useCallback, useMemo, useState } from 'react'

const KEY = 'haven.area'

export function areaFor(areas, lon, lat) {
  return (areas || []).find((a) => lon >= a.bbox[0] && lon <= a.bbox[2] && lat >= a.bbox[1] && lat <= a.bbox[3]) || null
}

export function useArea(config, pos) {
  const areas = config?.areas?.length ? config.areas
    : [{ key: 'city', name: config?.city || 'Bengaluru', bbox: config?.bbox || [77.46, 12.83, 77.78, 13.14], center: config?.center || [77.5946, 12.9716] }]
  const [picked, setPicked] = useState(() => { try { return localStorage.getItem(KEY) } catch { return null } })
  const here = pos ? areaFor(areas, pos.lon, pos.lat) : null
  const area = useMemo(() => here || areas.find((a) => a.key === picked) || areas[0],
    [here?.key, picked, areas.length]) // eslint-disable-line react-hooks/exhaustive-deps
  const pick = useCallback((key) => { setPicked(key); try { localStorage.setItem(KEY, key) } catch { /* private mode */ } }, [])
  return { areas, area, pick }
}
