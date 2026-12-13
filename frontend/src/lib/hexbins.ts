import { getHexagonAreaAvg, getResolution, latLngToCell } from 'h3-js'
import type { FireFeature } from './types'

/** One H3 cell with the mapped fires whose centre falls inside it. */
export interface HexBin {
  h: string
  fires: number
  area: number
  years: number
  first: string
  last: string
  ids: FireFeature[]
  highlighted: boolean
}

export type HexMetric = 'area' | 'fires' | 'years' | 'last'

/**
 * Cell size follows the zoom so a hexagon stays roughly 8 to 40 pixels wide:
 * res 5 (about 250 km²) zoomed out past the country, res 6 (36 km²) for the country and regions,
 * res 7 (5 km²) for a valley.
 */
export const hexResForZoom = (zoom: number) => (zoom < 6.3 ? 5 : zoom < 8.6 ? 6 : 7)
export const hexAreaKm2 = (h: string) => getHexagonAreaAvg(getResolution(h), 'km2')

export function binFires(fires: FireFeature[], res: number, highlightMonth: string | null): HexBin[] {
  const bins = new Map<string, HexBin & { yearSet: Set<number> }>()
  for (const f of fires) {
    const p = f.properties
    const h = latLngToCell(p.lat, p.lon, res)
    let b = bins.get(h)
    if (!b) {
      b = { h, fires: 0, area: 0, years: 0, first: p.fire_date, last: p.fire_date, ids: [], highlighted: false, yearSet: new Set() }
      bins.set(h, b)
    }
    b.fires += 1
    b.area += p.area_ha_reported
    b.yearSet.add(p.year)
    if (p.fire_date < b.first) b.first = p.fire_date
    if (p.fire_date > b.last) b.last = p.fire_date
    b.ids.push(f)
    if (highlightMonth && p.fire_date.startsWith(highlightMonth)) b.highlighted = true
  }
  return [...bins.values()].map(({ yearSet, ...b }) => ({ ...b, years: yearSet.size }))
}

/** The fires inside one cell, at that cell's own resolution, so a selection survives zooming. */
export function firesInHex(fires: FireFeature[], h: string): FireFeature[] {
  const res = getResolution(h)
  return fires.filter((f) => latLngToCell(f.properties.lat, f.properties.lon, res) === h)
}

/** Value used for colour. Area and counts are heavy-tailed, so they are shown on a log scale. */
export function metricValue(b: HexBin, m: HexMetric): number {
  switch (m) {
    case 'area': return Math.log10(b.area + 1)
    case 'fires': return Math.log10(b.fires)
    case 'years': return b.years
    case 'last': return Number(b.last.slice(0, 4)) + (Number(b.last.slice(5, 7)) - 1) / 12
  }
}

export const METRIC_LABELS: Record<HexMetric, { short: string; legend: string; note: string }> = {
  area: { short: 'Area', legend: 'Burned area per hexagon', note: 'Log scale: each step is about ten times more area.' },
  fires: { short: 'Fires', legend: 'Number of fires per hexagon', note: 'Log scale.' },
  years: { short: 'Repeat', legend: 'Years with a fire', note: 'How many separate years a fire was mapped here. Bright cells burn again and again.' },
  last: { short: 'Recent', legend: 'Most recent fire', note: 'Bright cells burned most recently.' },
}
