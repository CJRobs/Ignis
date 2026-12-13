import type {
  BackburnTiming, FeatureCollection, FirebreakSearch, Filters, Meta, MlFire, MlSummary, OccCell, OccMap, OccSummary, RasterMeta, ScenarioSpec,
  EnsembleResponse, SimDefaults, SimResponse, Stats, Trends, ValidationSummary,
} from './types'

function query(f: Filters): string {
  const q = new URLSearchParams()
  q.set('year_min', String(f.yearMin))
  q.set('year_max', String(f.yearMax))
  if (f.areaMin > 0) q.set('area_min', String(f.areaMin))
  q.set('include_flagged', String(f.includeFlagged))
  f.months.forEach((m) => q.append('months', String(m)))
  f.counties.forEach((c) => q.append('counties', c))
  return q.toString()
}

async function get<T>(path: string, signal?: AbortSignal): Promise<T> {
  const res = await fetch(path, { signal })
  if (!res.ok) throw new Error(`${path} → ${res.status}`)
  return res.json() as Promise<T>
}

async function post<T>(path: string, body: unknown, signal?: AbortSignal): Promise<T> {
  const res = await fetch(path, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body), signal })
  if (!res.ok) {
    const detail = await res.json().catch(() => ({}))
    throw new Error(typeof detail.detail === 'string' ? detail.detail : `${path} → ${res.status}`)
  }
  return res.json() as Promise<T>
}

export const api = {
  meta: () => get<Meta>('/api/meta'),
  trends: (county: string | null) => get<Trends>(`/api/trends${county ? `?county=${encodeURIComponent(county)}` : ''}`),
  layer: (name: 'adm0' | 'adm1' | 'adm2') => get<FeatureCollection<unknown>>(`/api/layers/${name}`),
  fires: (f: Filters, signal?: AbortSignal) => get<FeatureCollection>(`/api/fires?${query(f)}`, signal),
  stats: (f: Filters, signal?: AbortSignal) => get<Stats>(`/api/stats?${query(f)}`, signal),
  rasterMeta: (name: string) => get<RasterMeta>(`/api/grid/${name}/meta`),
  rasterUrl: (name: string) => `/api/grid/${name}.png`,
  mlSummary: () => get<MlSummary>('/api/ml/summary'),
  mlDependence: (feature: string) => get<{ x: number[]; shap: number[] }>(`/api/ml/dependence/${feature}`),
  mlFire: (id: string) => get<MlFire>(`/api/ml/fire/${id}`),
  simDefaults: () => get<SimDefaults>('/api/sim/defaults'),
  simEnsemble: (s: ScenarioSpec, n: number, signal?: AbortSignal) => post<EnsembleResponse>(`/api/sim/ensemble?n=${n}`, s, signal),
  simRun: (s: ScenarioSpec, signal?: AbortSignal, compare = true) => post<SimResponse>(`/api/sim/run?compare=${compare}`, s, signal),
  simWeather: (lat: number, lon: number, start: string, hours: number) =>
    get<{ provenance: string; time: string[]; temp_c: number[]; rh_pct: number[]; wind_kmh: number[]; wind_from_deg: number[]; precip_mm: number[] }>(
      `/api/sim/weather?lat=${lat}&lon=${lon}&start=${encodeURIComponent(start)}&hours=${hours}`),
  optimiseFirebreak: (scenario: ScenarioSpec, opts: { length_km: number; width_m: number; build_rate_km_h: number; objective: string }) =>
    post<FirebreakSearch>('/api/sim/optimise/firebreak', { scenario, ...opts }),
  backburnTiming: (scenario: ScenarioSpec, index: number) => post<BackburnTiming>('/api/sim/optimise/backburn', { scenario, index }),
  validation: () => get<ValidationSummary>('/api/validation/summary'),
  occSummary: () => get<OccSummary>('/api/occurrence/summary'),
  occMap: (month: number, year: string, signal?: AbortSignal) => get<OccMap>(`/api/occurrence/map?month=${month}&year=${year}`, signal),
  occCell: (h3: string, month: number) => get<OccCell>(`/api/occurrence/cell/${h3}?month=${month}`),
  occDependence: (feature: string) => get<{ x: (number | null)[]; shap: number[] }>(`/api/occurrence/dependence/${feature}`),
}
