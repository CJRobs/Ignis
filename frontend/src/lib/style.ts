import type { StyleSpecification } from 'maplibre-gl'
import type { RasterLayer } from './types'

/** Cinis design tokens for JavaScript (map layers, charts). Mirrors styles/tokens.css. */
export const CN = {
  surfaceApp: '#0E0F11', surfaceCard: '#15171A', surfaceRaised: '#1B1E22', surfaceMap: '#121417',
  borderSubtle: '#23262B', borderControl: '#2C3036', borderStrong: '#3A3F46',
  text: '#E8E6E3', textSecondary: '#C9CDD2', textMuted: '#9BA1A8',
  ember: '#FF7A3D', emberText: '#FF8A4C', emberSoft: '#FFB27A', emberTint: '#2A1A10',
  cool: '#4DA3FF', coolText: '#8CC4FF', coolTint: '#12263D',
  spared: '#5C4A3E', forecast: '#3E2A22', front: '#FFE2C2', selection: '#FFFFFF',
  fontUi: 'Inter, system-ui, sans-serif', fontMono: "'JetBrains Mono', ui-monospace, monospace",
} as const
/** Map ramps, dark to bright so the larger, likelier or more recent value is the brightest. */
export const YEAR_RAMP = ['#4A2418', '#5E2C1A', '#77351C', '#93421F', '#B05123', '#CC6127', '#E8742F', '#FF9A55'] as const
export const PROB_RAMP = ['#1E2226', '#3A2620', '#5E2F1E', '#8A3F1F', '#C2562A', '#F07A3A', '#FFB27A'] as const
export const ARRIVAL_RAMP = ['#7E3A1F', '#A64A22', '#D2602A', '#F07A3A'] as const

/** Fire size classes on the fire ramp: the largest fires are the brightest. */
export const SIZE_CLASSES = ['<30 ha', '30-100 ha', '100-500 ha', '500-1,000 ha', '>1,000 ha'] as const
export const SIZE_COLORS: Record<string, string> = {
  '<30 ha': YEAR_RAMP[2],
  '30-100 ha': YEAR_RAMP[4],
  '100-500 ha': YEAR_RAMP[5],
  '500-1,000 ha': YEAR_RAMP[6],
  '>1,000 ha': YEAR_RAMP[7],
}

export function sizeClassOf(areaHa: number): string {
  if (areaHa < 30) return '<30 ha'
  if (areaHa < 100) return '30-100 ha'
  if (areaHa < 500) return '100-500 ha'
  if (areaHa < 1000) return '500-1,000 ha'
  return '>1,000 ha'
}

export const INK = {
  primary: CN.text,
  secondary: CN.textMuted,
  grid: CN.borderSubtle,
  axis: CN.borderStrong,
  surface: CN.surfaceCard,
}
/**
 * Chart series. Ember is fire or the model; neutral grey is a reference or baseline;
 * blue is kept for mitigation (interventions, factors that lower risk).
 */
export const SERIES = { fire: CN.ember, reference: CN.textMuted, baseline: CN.spared, mitigation: CN.cool, mitigationSoft: CN.coolText }

export function hexToRgb(hex: string, alpha = 255): [number, number, number, number] {
  const n = parseInt(hex.slice(1), 16)
  return [(n >> 16) & 255, (n >> 8) & 255, n & 255, alpha]
}

export const fmt = new Intl.NumberFormat('en-GB')
export const fmtHa = (v: number) => `${fmt.format(Math.round(v))} ha`
export const pct = (v: number) => `${Math.round(v * 100)}%`
export const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec']
export const monthLabel = (key: string) => `${MONTHS[Number(key.slice(5, 7)) - 1]} ${key.slice(0, 4)}`
export const titleCase = (s: string) => s.replaceAll('_', ' ').replace(/^\w/, (c) => c.toUpperCase())

function rasterStyle(tiles: string[], attribution: string, maxzoom = 19): StyleSpecification {
  return {
    version: 8,
    sources: { base: { type: 'raster', tiles, tileSize: 256, attribution, maxzoom } },
    layers: [{ id: 'base', type: 'raster', source: 'base' }],
  }
}

export const BASEMAPS: Record<string, { label: string; style: string | StyleSpecification }> = {
  dark: { label: 'Dark', style: 'https://basemaps.cartocdn.com/gl/dark-matter-gl-style/style.json' },
  satellite: {
    label: 'Satellite',
    style: rasterStyle(
      ['https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}'],
      'Imagery © Esri, Maxar, Earthstar Geographics',
    ),
  },
  terrain: {
    label: 'Terrain',
    style: rasterStyle(
      ['a', 'b', 'c'].map((s) => `https://${s}.tile.opentopomap.org/{z}/{x}/{y}.png`),
      '© OpenStreetMap contributors, SRTM | © OpenTopoMap (CC-BY-SA)',
      17,
    ),
  },
}

const COMPASS = ['N', 'NE', 'E', 'SE', 'S', 'SW', 'W', 'NW']
export const compass = (deg: number) => COMPASS[Math.round((((deg % 360) + 360) % 360) / 45) % 8]

export const RASTER_LABELS: Record<RasterLayer, string> = {
  none: 'None', fuel: 'Fuel model', hillshade: 'Terrain (hillshade)', population: 'Population',
  burn_count: 'Times burned 2016–2026', risk: 'Large-fire risk (model)',
}
