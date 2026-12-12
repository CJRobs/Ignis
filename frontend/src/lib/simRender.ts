import { cellToLatLng } from 'h3-js'
import type { HexGrid, LonLat, SimGrid } from './types'

/** Decoded simulation grid (Web Mercator, row 0 = north). */
export interface DecodedGrid {
  bounds: [number, number, number, number]
  width: number
  height: number
  arrival: Float32Array // minutes; -1 = never burned
  intensity: Float32Array // kW/m at the flaming front
  kind: Uint8Array // 1 main fire, 2 backburn; +4 started as a spot fire
  barrier: Uint8Array // bit 0 firebreak/control line, bit 1 prescribed-burn treated
}

function decode(b64: string): ArrayBuffer {
  const bin = atob(b64)
  const out = new Uint8Array(bin.length)
  for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i)
  return out.buffer
}

export function decodeGrid(g: SimGrid): DecodedGrid {
  return {
    bounds: g.bounds, width: g.width, height: g.height,
    arrival: new Float32Array(decode(g.arrival)),
    intensity: new Float32Array(decode(g.intensity)),
    kind: new Uint8Array(decode(g.kind)),
    barrier: new Uint8Array(decode(g.barrier)),
  }
}

/**
 * Fireline intensity classes used in operational fire behaviour guides (kW/m), drawn on the
 * active front. Brighter means hotter, following the Ignis rule that fire ramps run dark to bright.
 */
export const INTENSITY_CLASSES = [
  { max: 500, color: [255, 154, 85], label: '< 500 kW/m · hand crews can attack' },
  { max: 2000, color: [255, 178, 122], label: '500–2,000 · machinery needed' },
  { max: 4000, color: [255, 226, 194], label: '2,000–4,000 · aircraft needed' },
  { max: Infinity, color: [255, 255, 255], label: '> 4,000 · control unlikely' },
] as const

export const FLAMING_MIN = 45 // a cell is drawn as actively burning for this long after the front arrives
export const IGNITING_MIN = 5 // a newly reached cell brightens over this long, so slow playback shows the front creeping in

/** Burned cells by arrival time, in quarters of the run (Ignis arrival ramp). */
export const ARRIVAL_COLORS = [[126, 58, 31, 230], [166, 74, 34, 230], [210, 96, 42, 230], [240, 122, 58, 230]] as const

export const SIM_COLORS = {
  burned: ARRIVAL_COLORS[1],
  backburn: [77, 163, 255, 190], // mitigation is the only use of blue
  saved: [92, 74, 62, 220], // burned in the baseline but not with the interventions ("spared")
  firebreak: [232, 230, 227, 230],
  treated: [77, 163, 255, 70],
} as const

const burnedColor = (arrival: number, horizon?: number) =>
  horizon ? ARRIVAL_COLORS[Math.min(3, Math.max(0, Math.floor((arrival / horizon) * 4)))] : SIM_COLORS.burned

/**
 * Paint one frame at time t (minutes). Optional baseline shows cells the interventions saved;
 * optional horizon (run length, minutes) colours burned cells by when the fire reached them.
 */
export function renderFrame(g: DecodedGrid, t: number, baseline?: DecodedGrid | null, horizon?: number): ImageData {
  const n = g.width * g.height
  const img = new ImageData(g.width, g.height)
  const px = img.data
  const sameGrid = baseline && baseline.width === g.width && baseline.height === g.height
  for (let i = 0; i < n; i++) {
    const c = cellColor(g.arrival[i], g.intensity[i], g.kind[i], g.barrier[i], t,
      sameGrid ? baseline!.arrival[i] : -1, horizon)
    if (c) {
      const o = i * 4
      px[o] = c[0]; px[o + 1] = c[1]; px[o + 2] = c[2]; px[o + 3] = c[3]
    }
  }
  return img
}

export const fmtClock = (min: number, startIso: string) => {
  const h = Math.floor(min / 60)
  const m = Math.round(min % 60)
  const start = new Date(startIso)
  const at = new Date(start.getTime() + min * 60000)
  const hh = String(at.getHours()).padStart(2, '0')
  const mm = String(at.getMinutes()).padStart(2, '0')
  return { rel: `T+${h}h${String(m).padStart(2, '0')}`, abs: `${hh}:${mm}`, day: at.toDateString() !== start.toDateString() }
}

/** Colour of one cell at time t (shared by the square image and the hexagon layer). */
export function cellColor(arrival: number, intensity: number, kind: number, barrier: number, t: number, baselineArrival = -1, horizon?: number): readonly number[] | null {
  if (arrival >= 0 && arrival <= t) {
    if (t - arrival < FLAMING_MIN) {
      const c = INTENSITY_CLASSES.find((k) => intensity < k.max)!.color
      return [c[0], c[1], c[2], Math.round(110 + 145 * Math.min(1, (t - arrival) / IGNITING_MIN))]
    }
    return (kind & 3) === 2 ? SIM_COLORS.backburn : burnedColor(arrival, horizon)
  }
  if (baselineArrival >= 0 && baselineArrival <= t) return SIM_COLORS.saved
  if (barrier & 1) return SIM_COLORS.firebreak
  if (barrier & 2) return SIM_COLORS.treated
  return null
}

export interface HexRow { id: string; arrival: number; intensity: number; kind: number; barrier: number; base: number }

/** One row per hexagon: scenario cells plus baseline-only cells (to show what interventions saved). */
export function hexRows(g: HexGrid, baseline?: HexGrid | null): HexRow[] {
  const rows: HexRow[] = g.cells.map((id, i) => ({ id, arrival: g.arrival[i], intensity: g.intensity[i], kind: g.kind[i], barrier: g.barrier[i], base: -1 }))
  if (baseline) {
    const at = new Map(rows.map((r, i) => [r.id, i]))
    baseline.cells.forEach((id, i) => {
      const j = at.get(id)
      if (j !== undefined) rows[j].base = baseline.arrival[i]
      else rows.push({ id, arrival: -1, intensity: 0, kind: 0, barrier: 0, base: baseline.arrival[i] })
    })
  }
  return rows
}

const mercY = (lat: number) => Math.log(Math.tan(Math.PI / 4 + (lat * Math.PI) / 360))
const latFromMercY = (y: number) => (360 / Math.PI) * Math.atan(Math.exp(y)) - 90

/**
 * Box around everything a run burned (and the ignitions), as [[west, south], [east, north]], for
 * zooming the map to the fire. Never smaller than about `minKm` across, so a small fire is shown in
 * its surroundings rather than filling the screen.
 */
export function fireExtent(grid: DecodedGrid | null, hexes: HexRow[] | null, ignitions: { lon: number; lat: number }[], minKm = 2): [LonLat, LonLat] | null {
  let w = Infinity, s = Infinity, e = -Infinity, n = -Infinity
  const add = (lon: number, lat: number) => { w = Math.min(w, lon); e = Math.max(e, lon); s = Math.min(s, lat); n = Math.max(n, lat) }
  ignitions.forEach((p) => add(p.lon, p.lat))
  if (grid) {
    const [gw, gs, ge, gn] = grid.bounds
    const yn = mercY(gn), ys = mercY(gs)
    for (let i = 0; i < grid.arrival.length; i++) {
      if (grid.arrival[i] < 0) continue
      const r = Math.floor(i / grid.width), c = i % grid.width
      add(gw + ((c + 0.5) / grid.width) * (ge - gw), latFromMercY(yn - ((r + 0.5) / grid.height) * (yn - ys)))
    }
  }
  hexes?.forEach((h) => {
    if (h.arrival < 0 && h.base < 0) return
    const [lat, lon] = cellToLatLng(h.id)
    add(lon, lat)
  })
  if (!Number.isFinite(w)) return null
  const half = minKm / 2
  const cx = (w + e) / 2, cy = (s + n) / 2
  const dLat = half / 111, dLon = half / (111 * Math.cos((cy * Math.PI) / 180))
  return [[Math.min(w, cx - dLon), Math.min(s, cy - dLat)], [Math.max(e, cx + dLon), Math.max(n, cy + dLat)]]
}
