import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { BitmapLayer, GeoJsonLayer, PathLayer, PolygonLayer, ScatterplotLayer } from '@deck.gl/layers'
import { H3HexagonLayer } from '@deck.gl/geo-layers'
import type { MapRef } from 'react-map-gl/maplibre'

import { api } from '../lib/api'
import type {
  BackburnTiming, EnsembleResponse, FirebreakSearch, Intervention, LonLat, RasterMeta, ScenarioSpec, SimDefaults, SimResponse, Suppression,
} from '../lib/types'
import { ARRIVAL_COLORS, cellColor, decodeGrid, decodeProb, DIFF_CLASSES, diffColor, fireExtent, hexRows, INTENSITY_CLASSES, PROB_CLASSES, probColor, probExtent, renderFrame, renderProb, SIM_COLORS, type DecodedGrid, type HexRow, type ProbMode } from '../lib/simRender'
import { BASEMAPS, CN, compass, fmtHa, hexToRgb } from '../lib/style'
import { BaseMap } from './BaseMap'
import { SimTimeline } from './SimTimeline'
import { SimAnalytics } from './SimAnalytics'
import { EnsemblePanel } from './EnsemblePanel'
import { Prov, Slider, WindArrow } from './controls'

type Tool = 'ignite' | 'firebreak' | 'prescribed_burn' | 'backburn' | null

const DEFAULT_SUPPRESSION: Suppression = {
  enabled: false, hand_crews: 2, crew_arrival_min: 45, dozers: 1, dozer_arrival_min: 90, aircraft: false, aircraft_arrival_min: 180,
}

const TOOL_HELP: Record<Exclude<Tool, null>, string> = {
  ignite: 'Click the map to place the ignition. Shift-click adds another.',
  firebreak: 'Click to add points along the firebreak; double-click to finish.',
  prescribed_burn: 'Click the corners of the treated area; double-click to finish.',
  backburn: 'Click along the line to light; double-click to finish. The burn is held between the line and the fire; fire crossing out of that zone is an escape.',
}

/**
 * The value, updated at most every `ms` milliseconds (trailing). Playback moves t every animation
 * frame; the map needs that, but the charts and figures beside it only need a few updates a second.
 */
function useThrottled<T>(value: T, ms: number): T {
  const [v, setV] = useState(value)
  const last = useRef(0)
  useEffect(() => {
    const wait = Math.max(0, last.current + ms - performance.now())
    const id = setTimeout(() => { last.current = performance.now(); setV(value) }, wait)
    return () => clearTimeout(id)
  }, [value, ms])
  return v
}

/** Every vertex of a (Multi)Polygon, for fitting the map to it. */
function outlinePoints(g?: GeoJSON.Geometry | null): { lon: number; lat: number }[] {
  if (!g) return []
  const rings = g.type === 'Polygon' ? g.coordinates : g.type === 'MultiPolygon' ? g.coordinates.flat() : []
  return rings.flat().map(([lon, lat]) => ({ lon, lat }))
}

export interface SimSeed {
  key: number
  scenario: Partial<ScenarioSpec>
  view?: { longitude: number; latitude: number; zoom: number }
  perimeter?: GeoJSON.Geometry | null // the mapped (observed) perimeter of a historical fire, drawn for comparison
  label?: string // what is being replayed, e.g. "EFFIS-123, 2021-08-01: 3,200 ha mapped"
  note?: string // where the weather came from
}

export function SimulatorView({ basemap, setBasemap, seed }: { basemap: string; setBasemap: (b: string) => void; seed?: SimSeed | null }) {
  const [defaults, setDefaults] = useState<SimDefaults | null>(null)
  const [spec, setSpec] = useState<ScenarioSpec | null>(null)
  const [tool, setTool] = useState<Tool>('ignite')
  const [draft, setDraft] = useState<LonLat[]>([])
  const [result, setResult] = useState<SimResponse | null>(null)
  const [ranSpec, setRanSpec] = useState<string | null>(null)
  const [running, setRunning] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [t, setT] = useState(0)
  const [showFuel, setShowFuel] = useState(false)
  const [fuelMeta, setFuelMeta] = useState<RasterMeta | null>(null)
  const [showSaved, setShowSaved] = useState(true)
  const [useCalibrated, setUseCalibrated] = useState(true)
  const [weatherNote, setWeatherNote] = useState<string | null>(null)
  const [search, setSearch] = useState<FirebreakSearch | null>(null)
  const [searchOpts, setSearchOpts] = useState({ length_km: 2, width_m: 20, build_rate_km_h: 0.5, objective: 'burned_ha' })
  const [timing, setTiming] = useState<{ index: number; data: BackburnTiming } | null>(null)
  const [busy, setBusy] = useState<string | null>(null)
  const mapRef = useRef<MapRef>(null)
  const [seedKey, setSeedKey] = useState<number | null>(null)
  const [playKey, setPlayKey] = useState(0) // bumped after each run so playback starts from ignition
  const [observed, setObserved] = useState<{ geometry: GeoJSON.Geometry; label: string } | null>(null)
  // Burn-probability ensemble: the scenario run many times under its own uncertainty.
  const [ens, setEns] = useState<EnsembleResponse | null>(null)
  const [ensSpec, setEnsSpec] = useState<string | null>(null)
  const [ensN, setEnsN] = useState(30)
  const [view, setView] = useState<'single' | 'prob'>('single')
  const [probMode, setProbMode] = useState<ProbMode>('with')
  const tPanel = useThrottled(t, 250)

  useEffect(() => {
    api.simDefaults().then((d) => {
      setDefaults(d)
      setSpec((s) => s ?? { ...d.scenario, start: '2024-08-01T13:00' })
    }).catch((e) => setError(e.message))
  }, [])

  // A scenario handed over from another view (e.g. "simulate this fire's weather").
  if (seed && defaults && seed.key !== seedKey) {
    setSeedKey(seed.key)
    setSpec({ ...defaults.scenario, start: '2024-08-01T13:00', ...seed.scenario } as ScenarioSpec)
    setResult(null)
    setSearch(null)
    setTiming(null)
    setEns(null)
    setView('single')
    setWeatherNote(seed.note ?? (seed.scenario.weather?.mode === 'hourly' ? 'ERA5 hourly weather for the fire date (estimated)' : null))
    setObserved(seed.perimeter ? { geometry: seed.perimeter, label: seed.label ?? 'Mapped perimeter' } : null)
  }

  useEffect(() => {
    if (showFuel && !fuelMeta) api.rasterMeta('fuel').then(setFuelMeta).catch(() => setFuelMeta(null))
  }, [showFuel, fuelMeta])

  const runSpec = useMemo(() => spec && { ...spec, ros_adj: useCalibrated ? null : 1.0 }, [spec, useCalibrated])
  const stale = result !== null && ranSpec !== JSON.stringify(runSpec)

  const run = useCallback(async () => {
    if (!runSpec) return
    setRunning(true); setError(null)
    try {
      const r = await api.simRun(runSpec)
      setResult(r)
      setRanSpec(JSON.stringify(runSpec))
      setT(0)
      setPlayKey((k) => k + 1)
    } catch (e) {
      setError((e as Error).message)
    } finally {
      setRunning(false)
    }
  }, [runSpec])

  const runEnsemble = useCallback(async () => {
    if (!runSpec) return
    setBusy('ensemble'); setError(null)
    try {
      const e = await api.simEnsemble(runSpec, ensN)
      setEns(e)
      setEnsSpec(JSON.stringify(runSpec))
      setView('prob')
      setProbMode('with')
      const box = probExtent(e)
      if (box) mapRef.current?.fitBounds(box, { padding: { top: 90, bottom: 60, left: 300, right: 60 }, maxZoom: 15, duration: 1200 })
    } catch (err) {
      setError((err as Error).message)
    } finally {
      setBusy(null)
    }
  }, [runSpec, ensN])
  const ensStale = ens !== null && ensSpec !== JSON.stringify(runSpec)
  const showProb = view === 'prob' && ens !== null
  const probGrid = useMemo(() => (ens?.grid ? decodeProb(ens.grid) : null), [ens])
  const paired = !!(ens?.comparison)
  const mode: ProbMode = paired ? probMode : 'with'
  const probImage = useMemo(() => (probGrid ? renderProb(probGrid, mode) : null), [probGrid, mode])
  const probHexes = useMemo(() => (ens?.hex ? ens.hex.cells.map((id, i) => ({ id, p: ens.hex!.p[i], t50: ens.hex!.t50[i], p0: ens.hex!.p0?.[i] ?? -1 })) : null), [ens])

  const grids = useMemo(() => result?.scenario.grid ? {
    scenario: decodeGrid(result.scenario.grid),
    baseline: result.baseline?.grid ? decodeGrid(result.baseline.grid) : null,
  } : null, [result])
  const hexes = useMemo(() => (result?.scenario.hex ? hexRows(result.scenario.hex, result.baseline?.hex) : null), [result])

  // After each run, frame the whole fire (final perimeter and the baseline's) so it is never off-screen or a speck.
  useEffect(() => {
    if (!result || !ranSpec) return
    const box = fireExtent(grids?.baseline ?? grids?.scenario ?? null, hexes, [...JSON.parse(ranSpec).ignitions, ...outlinePoints(observed?.geometry)])
    if (box) mapRef.current?.fitBounds(box, { padding: { top: 90, bottom: 60, left: 300, right: 60 }, maxZoom: 15, duration: 1200 })
  }, [result, ranSpec, grids, hexes, observed])

  // Burned cells are coloured by when the fire reached them, in quarters of the run that was made.
  const horizon: number | undefined = ranSpec ? JSON.parse(ranSpec).hours * 60 : undefined
  const frame = useMemo(() => grids && renderFrame(grids.scenario, t, showSaved ? grids.baseline : null, horizon), [grids, t, showSaved, horizon])

  if (!spec || !defaults) {
    return <main className="centre"><div className="fatal muted">{error ?? 'Loading simulator…'}</div></main>
  }

  const set = (patch: Partial<ScenarioSpec>) => setSpec({ ...spec, ...patch })
  const setW = (patch: Partial<ScenarioSpec['weather']>) => setSpec({ ...spec, weather: { ...spec.weather, ...patch } })
  const sup: Suppression = { ...DEFAULT_SUPPRESSION, ...(spec.suppression ?? {}) }
  const setSup = (patch: Partial<Suppression>) => setSpec({ ...spec, suppression: { ...sup, ...patch } })
  const addIntervention = (iv: Intervention) => set({ interventions: [...spec.interventions, iv] })
  const updateIntervention = (i: number, patch: Partial<Intervention>) =>
    set({ interventions: spec.interventions.map((iv, j) => (j === i ? ({ ...iv, ...patch } as Intervention) : iv)) })
  const removeIntervention = (i: number) => set({ interventions: spec.interventions.filter((_, j) => j !== i) })

  const finishDraft = (pts = draft) => {
    if (tool === 'firebreak' && pts.length >= 2) addIntervention({ type: 'firebreak', line: pts, width_m: 20 })
    if (tool === 'backburn' && pts.length >= 2) addIntervention({ type: 'backburn', line: pts, start_min: 60, control_width_m: 8 })
    if (tool === 'prescribed_burn' && pts.length >= 3) addIntervention({ type: 'prescribed_burn', polygon: pts, years_since: 1 })
    setDraft([])
  }

  const onMapClick = (ll: LonLat, e: { originalEvent: MouseEvent }) => {
    if (tool === 'ignite') {
      const p = { lon: +ll[0].toFixed(5), lat: +ll[1].toFixed(5) }
      set({ ignitions: e.originalEvent.shiftKey ? [...spec.ignitions, p] : [p] })
    } else if (tool) {
      if (e.originalEvent.detail > 1) return // second click of a double-click
      setDraft([...draft, ll])
    }
  }

  const fetchWeather = async () => {
    const ig = spec.ignitions[0]
    if (!ig) { setError('Place an ignition first: real weather is fetched for that location.'); return }
    setBusy('weather')
    try {
      const w = await api.simWeather(ig.lat, ig.lon, spec.start, spec.hours)
      setW({ mode: 'hourly', hourly: { temp_c: w.temp_c, rh_pct: w.rh_pct, wind_kmh: w.wind_kmh, wind_from_deg: w.wind_from_deg, precip_mm: w.precip_mm } })
      const maxWind = Math.max(...w.wind_kmh)
      setWeatherNote(`${w.provenance}: ${Math.round(Math.min(...w.rh_pct))}% min humidity, ${Math.round(Math.max(...w.temp_c))} °C max, wind up to ${Math.round(maxWind)} km/h`)
    } catch (e) {
      setError((e as Error).message)
    } finally {
      setBusy(null)
    }
  }

  const findFirebreak = async () => {
    if (!runSpec?.ignitions.length) return
    setBusy('search'); setSearch(null)
    try { setSearch(await api.optimiseFirebreak(runSpec, searchOpts)) } catch (e) { setError((e as Error).message) } finally { setBusy(null) }
  }

  const backburnTiming = async (index: number) => {
    if (!runSpec) return
    setBusy(`timing${index}`)
    try { setTiming({ index, data: await api.backburnTiming(runSpec, index) }) } catch (e) { setError((e as Error).message) } finally { setBusy(null) }
  }

  const minutes = (result ? JSON.parse(ranSpec!).hours : spec.hours) * 60
  const g: DecodedGrid | undefined = grids?.scenario
  const layers = [
    showFuel && fuelMeta && new BitmapLayer({
      id: 'fuel', image: api.rasterUrl('fuel'), bounds: fuelMeta.bounds, opacity: 0.55,
      textureParameters: { minFilter: 'nearest', magFilter: 'nearest' },
    }),
    showProb && probGrid && probImage && new BitmapLayer({
      id: 'prob', image: probImage, bounds: probGrid.bounds, textureParameters: { minFilter: 'nearest', magFilter: 'nearest' },
    }),
    showProb && probHexes && new H3HexagonLayer<{ id: string; p: number; t50: number; p0: number }>({
      id: 'prob-hex', data: probHexes, getHexagon: (d) => d.id, extruded: false, highPrecision: false, pickable: true,
      stroked: false,
      getFillColor: (d) => ((mode === 'diff' ? diffColor(d.p0, d.p) : probColor(mode === 'without' ? d.p0 : d.p)) ?? [0, 0, 0, 0]) as [number, number, number, number],
      updateTriggers: { getFillColor: [mode] },
    }),
    !showProb && g && frame && new BitmapLayer({
      id: 'sim', image: frame, bounds: g.bounds,
      textureParameters: { minFilter: 'nearest', magFilter: 'nearest' },
    }),
    !showProb && hexes && new H3HexagonLayer<HexRow>({
      id: 'sim-hex', data: hexes, getHexagon: (d) => d.id, extruded: false, highPrecision: false,
      stroked: true, lineWidthUnits: 'pixels', getLineWidth: 0.5, getLineColor: [0, 0, 0, 60],
      getFillColor: (d) => (cellColor(d.arrival, d.intensity, d.kind, d.barrier, t, showSaved ? d.base : -1, horizon) ?? [0, 0, 0, 0]) as [number, number, number, number],
      updateTriggers: { getFillColor: [t, showSaved, horizon] },
    }),
    observed && new GeoJsonLayer({
      id: 'observed', data: { type: 'Feature', geometry: observed.geometry, properties: {} } as GeoJSON.Feature,
      filled: false, stroked: true, lineWidthUnits: 'pixels', getLineWidth: 2, getLineColor: hexToRgb(CN.selection),
    }),
    new PolygonLayer<Extract<Intervention, { type: 'prescribed_burn' }>>({
      id: 'burns', data: spec.interventions.filter((i) => i.type === 'prescribed_burn') as never,
      getPolygon: (d) => d.polygon, filled: true, getFillColor: hexToRgb(CN.cool, 45), getLineColor: hexToRgb(CN.cool),
      lineWidthUnits: 'pixels', getLineWidth: 2,
    }),
    new PathLayer<Intervention & { line: LonLat[] }>({
      id: 'lines', data: spec.interventions.filter((i) => i.type !== 'prescribed_burn') as never,
      getPath: (d) => d.line, widthUnits: 'pixels', getWidth: 3,
      getColor: (d) => (d.type === 'firebreak' ? hexToRgb(CN.text) : hexToRgb(CN.coolText)),
    }),
    search && new PathLayer({
      id: 'candidates', data: search.candidates.filter((c) => c.feasible).slice(0, 6), getPath: (d) => d.line,
      widthUnits: 'pixels', getWidth: (_d, { index }) => (index === 0 ? 3 : 1.5),
      getColor: (_d, { index }) => hexToRgb(CN.coolText, index === 0 ? 255 : 110),
    }),
    draft.length > 0 && new PathLayer({
      id: 'draft', data: [{ path: tool === 'prescribed_burn' && draft.length > 2 ? [...draft, draft[0]] : draft }],
      getPath: (d) => d.path, widthUnits: 'pixels', getWidth: 2, getColor: hexToRgb(CN.selection),
    }),
    draft.length > 0 && new ScatterplotLayer({
      id: 'draft-pts', data: draft, getPosition: (d) => d, radiusUnits: 'pixels', getRadius: 4, getFillColor: hexToRgb(CN.selection),
    }),
    new ScatterplotLayer({
      id: 'ignitions', data: spec.ignitions, getPosition: (d) => [d.lon, d.lat], radiusUnits: 'pixels', getRadius: 8,
      getFillColor: hexToRgb(CN.surfaceApp), stroked: true, getLineColor: hexToRgb(CN.selection), lineWidthUnits: 'pixels', getLineWidth: 2,
    }),
  ]

  const w = spec.weather
  return (
    <>
      <aside className="panel left">
        <section>
          <h2>1 · Ignition</h2>
          <div className="segmented tools">
            {(['ignite', 'firebreak', 'prescribed_burn', 'backburn'] as const).map((k) => (
              <button key={k} className={tool === k ? 'on' : ''} onClick={() => { setTool(tool === k ? null : k); setDraft([]) }}>
                {{ ignite: 'Ignite', firebreak: 'Firebreak', prescribed_burn: 'Rx burn', backburn: 'Backburn' }[k]}
              </button>
            ))}
          </div>
          {tool && <p className="muted small hint">{TOOL_HELP[tool]}</p>}
          {draft.length > 0 && (
            <div className="row">
              <button className="btn" onClick={() => finishDraft()}>Finish ({draft.length} points)</button>
              <button className="btn ghost" onClick={() => setDraft([])}>Cancel</button>
            </div>
          )}
          <div className="inset">
            <div style={{ display: 'flex', flexDirection: 'column', gap: 2, minWidth: 0 }}>
              <span className="muted" style={{ fontSize: 11 }}>Ignition{spec.ignitions.length > 1 ? 's' : ''}</span>
              <span className={spec.ignitions.length ? 'mono' : 'muted'}>
                {spec.ignitions.length
                  ? spec.ignitions.map((p) => `${p.lat.toFixed(3)}°N ${p.lon.toFixed(3)}°E`).join(' · ')
                  : 'Click the map to place one'}
              </span>
            </div>
          </div>
        </section>

        <section>
          <h2>2 · Weather {w.mode === 'hourly' ? <Prov kind="estimated" /> : <span className="tag">scenario</span>}</h2>
          <label className="field">
            <span>Start</span>
            <input type="datetime-local" value={spec.start} onChange={(e) => set({ start: e.target.value })} />
          </label>
          <Slider label="Duration" value={spec.hours} min={1} max={48} unit="h" onChange={(v) => set({ hours: v })} />
          <div className="segmented small" style={{ marginBottom: 8 }}>
            <button className={w.mode === 'manual' ? 'on' : ''} onClick={() => { setW({ mode: 'manual', hourly: null }); setWeatherNote(null) }}>Set by hand</button>
            <button className={w.mode === 'hourly' ? 'on' : ''} onClick={fetchWeather} disabled={busy === 'weather'}>
              {busy === 'weather' ? 'Fetching…' : 'Real weather (ERA5)'}
            </button>
          </div>
          {w.mode === 'hourly' ? (
            <p className="muted small">{weatherNote} Changing the start or duration needs a new fetch.</p>
          ) : (
            <>
              <Slider label="Afternoon temperature" value={w.temp_c} min={5} max={45} unit="°C" onChange={(v) => setW({ temp_c: v })} />
              <Slider label="Afternoon humidity" value={w.rh_pct} min={5} max={90} unit="%" onChange={(v) => setW({ rh_pct: v })} />
              <Slider label="Wind speed (10 m)" value={w.wind_kmh} min={0} max={80} unit="km/h" onChange={(v) => setW({ wind_kmh: v })} />
              <div className="wind-row">
                <Slider label={`Wind from ${compass(w.wind_from_deg)}`} value={w.wind_from_deg} min={0} max={355} step={5} unit="°"
                  onChange={(v) => setW({ wind_from_deg: v })} />
                <WindArrow fromDeg={w.wind_from_deg} />
              </div>
              <label className="check"><input type="checkbox" checked={w.diurnal} onChange={(e) => setW({ diurnal: e.target.checked })} />
                Day–night cycle <span className="muted small">(cooler, damper, calmer at night)</span></label>
            </>
          )}
          <Slider label="Live fuel moisture" value={w.live_moisture_pct} min={50} max={160} step={5} unit="%"
            onChange={(v) => setW({ live_moisture_pct: v })} hint="Shrub foliage. ~60–90% in a dry Albanian August." />
        </section>

        <section>
          <h2>3 · Interventions</h2>
          {spec.interventions.length === 0 && <p className="muted small">None. Use the Firebreak, Rx burn or Backburn tools above.</p>}
          {spec.interventions.map((iv, i) => (
            <div key={i} className="iv">
              <div className="iv-head">
                <span className={`iv-dot ${iv.type}`} />
                <b>{{ firebreak: 'Firebreak', prescribed_burn: 'Prescribed burn', backburn: 'Backburn' }[iv.type]}</b>
                <button className="link" onClick={() => removeIntervention(i)}>remove</button>
              </div>
              {iv.type === 'firebreak' && (
                <Slider label="Cleared width" value={iv.width_m} min={3} max={100} unit="m" onChange={(v) => updateIntervention(i, { width_m: v })}
                  hint="Crossed with the chance Wilson (1988) measured: higher for hotter fire at the break and woody fuel nearby, lower for wider breaks. Embers can also cross." />
              )}
              {iv.type === 'prescribed_burn' && (
                <Slider label="Years since the burn" value={iv.years_since} min={0} max={10} step={0.5} unit="y"
                  onChange={(v) => updateIntervention(i, { years_since: v })} hint="Fuel regrows: grass in a season, shrub over several years." />
              )}
              {iv.type === 'backburn' && (
                <>
                  <Slider label="Light at" value={iv.start_min} min={0} max={spec.hours * 60} step={10} unit="min after ignition"
                    onChange={(v) => updateIntervention(i, { start_min: v })} />
                  <Slider label="Control line width" value={iv.control_width_m} min={0} max={30} unit="m"
                    onChange={(v) => updateIntervention(i, { control_width_m: v })} hint="Line around the burn zone. Crews hold it below 2,000 kW/m; above that fire can escape across it. 0 = an unheld burn." />
                  <button className="btn ghost small" onClick={() => backburnTiming(i)} disabled={!!busy}>
                    {busy === `timing${i}` ? 'Testing timings…' : 'Test lighting times'}
                  </button>
                </>
              )}
            </div>
          ))}
          <details className="optimiser">
            <summary>Find the best firebreak</summary>
            <Slider label="Length" value={searchOpts.length_km} min={0.5} max={8} step={0.5} unit="km" onChange={(v) => setSearchOpts({ ...searchOpts, length_km: v })} />
            <Slider label="Width" value={searchOpts.width_m} min={5} max={60} unit="m" onChange={(v) => setSearchOpts({ ...searchOpts, width_m: v })} />
            <Slider label="Build rate" value={searchOpts.build_rate_km_h} min={0.1} max={3} step={0.1} unit="km/h"
              onChange={(v) => setSearchOpts({ ...searchOpts, build_rate_km_h: v })} hint="A dozer line is roughly 0.5–1 km/h in Mediterranean scrub." />
            <div className="segmented small" style={{ marginBottom: 8 }}>
              <button className={searchOpts.objective === 'burned_ha' ? 'on' : ''} onClick={() => setSearchOpts({ ...searchOpts, objective: 'burned_ha' })}>Least area</button>
              <button className={searchOpts.objective === 'population' ? 'on' : ''} onClick={() => setSearchOpts({ ...searchOpts, objective: 'population' })}>Fewest people</button>
            </div>
            <button className="btn cool block" onClick={findFirebreak} disabled={!!busy || !spec.ignitions.length}>{busy === 'search' ? 'Searching…' : 'Search'}</button>
            {search && (
              <div className="small" style={{ marginTop: 8 }}>
                {search.note ?? (
                  <>
                    <p className="muted">{search.candidates.filter((c) => c.feasible).length} of {search.candidates.length} positions can be built before the fire arrives
                      (build time {search.assumptions?.build_time_min} min).</p>
                    <table className="top-fires">
                      <thead><tr><th>Ahead</th><th className="num">Burned</th><th className="num">Saved</th><th /></tr></thead>
                      <tbody>
                        {search.candidates.filter((c) => c.feasible).slice(0, 5).map((c, k) => (
                          <tr key={k}>
                            <td>{c.distance_km} km</td>
                            <td className="num">{fmtHa(c.burned_ha ?? 0)}</td>
                            <td className="num">{c.reduction_pct}%</td>
                            <td><button className="link" onClick={() => addIntervention({ type: 'firebreak', line: c.line, width_m: searchOpts.width_m })}>apply</button></td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </>
                )}
              </div>
            )}
          </details>
        </section>

        <section>
          <h2>4 · Firefighting</h2>
          <label className="check"><input type="checkbox" checked={sup.enabled} onChange={(e) => setSup({ enabled: e.target.checked })} />
            <span>Model firefighting<br />
              <span className="muted small">Crews and dozers build line where the fire is within their reach, at published production rates.</span></span></label>
          {sup.enabled && (
            <>
              <Slider label="Hand crews (20 people)" value={sup.hand_crews} min={0} max={10} onChange={(v) => setSup({ hand_crews: v })}
                hint="Attack fire below 500 kW/m. About 200 m of line an hour per crew in grass, 140 m in shrub and forest." />
              <Slider label="Crews arrive after" value={sup.crew_arrival_min} min={0} max={240} step={5} unit="min" onChange={(v) => setSup({ crew_arrival_min: v })} />
              <Slider label="Dozers" value={sup.dozers} min={0} max={6} onChange={(v) => setSup({ dozers: v })}
                hint="Hold fire below 2,000 kW/m. Fast on gentle ground, slow in dense shrub, no use on slopes over 55%." />
              <Slider label="Dozers arrive after" value={sup.dozer_arrival_min} min={0} max={360} step={5} unit="min" onChange={(v) => setSup({ dozer_arrival_min: v })} />
              <label className="check"><input type="checkbox" checked={sup.aircraft} onChange={(e) => setSup({ aircraft: e.target.checked })} />
                <span>Aircraft support<br /><span className="muted small">Retardant drops let ground forces hold fire up to 4,000 kW/m.</span></span></label>
              {sup.aircraft && <Slider label="Aircraft arrive after" value={sup.aircraft_arrival_min} min={0} max={720} step={15} unit="min" onChange={(v) => setSup({ aircraft_arrival_min: v })} />}
              <p className="muted small">Above 4,000 kW/m no one can hold the fire (Alexander 2001). Production rates: NWCG (2021). Lines are crossed with Wilson&apos;s (1988) chance when the fire there outgrows the crews.</p>
              <p className="small notice">Read this as optimistic. Replayed against 173 past Albanian fires, this response would have held them to about 5% of the area they really burned. Either the real response was smaller or later, or the published rates are optimistic for Albanian terrain; the replays cannot tell which.</p>
            </>
          )}
        </section>

        <section>
          <h2>5 · Model settings</h2>
          <label className="check"><input type="checkbox" checked={spec.spotting} onChange={(e) => set({ spotting: e.target.checked })} />
            Spotting (embers, random)</label>
          {spec.spotting && <Slider label="Random seed" value={spec.seed} min={1} max={50} onChange={(v) => set({ seed: v })} />}
          <label className="check"><input type="checkbox" checked={spec.acceleration ?? true} onChange={(e) => set({ acceleration: e.target.checked })} />
            <span>Build-up from ignition<br />
              <span className="muted small">A point ignition reaches 90% of its full spread rate after ~20 min (McAlpine &amp; Wakimoto 1991; Canadian FBP ST-X-3)</span></span></label>
          <label className="check"><input type="checkbox" checked={useCalibrated} onChange={(e) => setUseCalibrated(e.target.checked)} />
            <span>Calibrated spread rate (×{defaults.ros_adj})<br />
              <span className="muted small">{defaults.calibration ? `Fitted to ${defaults.calibration.chosen_on}` : 'Not calibrated yet: Phase 7 sets this'}</span></span></label>
          <label className="check"><input type="checkbox" checked={spec.fuel_mapping === 'alt'} onChange={(e) => set({ fuel_mapping: e.target.checked ? 'alt' : 'default' })} />
            Treat shrubland as chaparral (FM 4)</label>
          <div className="field">
            <span>Grid</span>
            <div className="segmented small">
              <button className={(spec.grid ?? 'hex') === 'hex' ? 'on' : ''} onClick={() => set({ grid: 'hex' })}>H3 hexagons</button>
              <button className={spec.grid === 'square' ? 'on' : ''} onClick={() => set({ grid: 'square' })}>100 m squares</button>
            </div>
            <span className="muted small">Uber H3 resolution 10 (~1.5 ha cells). Fire spreads in 24 directions, never more than 20° apart; squares use 16.</span>
          </div>
          <Slider label="Domain" value={spec.domain_km} min={10} max={80} step={5} unit="km square" onChange={(v) => set({ domain_km: v })} />
        </section>

        <div className="run-dock">
          <button className="btn run" onClick={run} disabled={running || !spec.ignitions.length}>
            {running ? 'Simulating…' : stale ? 'Run again (scenario changed)' : 'Run simulation'}
          </button>
          <div className="ens-run">
            <button className="btn" onClick={runEnsemble} disabled={!!busy || running || !spec.ignitions.length}
              title="Run the scenario many times with uncertain wind, humidity, spread rate and ignition point, and map how often each cell burns">
              {busy === 'ensemble' ? `Running ${ensN}…` : ensStale ? 'Burn probability (changed)' : 'Burn probability'}
            </button>
            <div className="segmented small" role="group" aria-label="Number of runs">
              {[20, 30, 50].map((n) => <button key={n} className={ensN === n ? 'on' : ''} onClick={() => setEnsN(n)} title={`${n} runs`}>{n}</button>)}
            </div>
          </div>
        </div>
        {error && <p className="error small">{error}</p>}
      </aside>

      <main className="centre">
        <BaseMap ref={mapRef} basemap={basemap} layers={layers}
          initialView={seed?.view ?? { longitude: 19.9, latitude: 40.4, zoom: 9.5 }}
          cursor={tool ? 'crosshair' : undefined}
          getTooltip={showProb ? ({ object }) => {
            const d = object as { p: number; t50: number; p0: number } | undefined
            if (!d) return null
            const pc = (v: number) => `${Math.round(v * 100)}%`
            const head = paired
              ? `Burned in <b>${pc(d.p)}</b> of ${ens!.n} runs with your actions, <b>${pc(Math.max(d.p0, 0))}</b> without`
              : `<b>${pc(d.p)}</b> of ${ens!.n} runs burned this cell`
            return { html: `${head}${d.t50 >= 0 ? `<br/>half of them by ${Math.floor(d.t50 / 60)}h ${String(Math.round(d.t50 % 60)).padStart(2, '0')}m` : ''}`, className: 'map-tooltip' }
          } : undefined}
          onMapClick={onMapClick}
          onMapDblClick={tool && tool !== 'ignite' ? (ll) => finishDraft([...draft, ll]) : undefined}
        >
          <div className="sim-banner">SIMULATION · hypothetical scenario, not a forecast · {sup.enabled ? 'firefighting modelled' : 'no firefighting modelled'}</div>
          {observed && <div className="sim-banner replay">Replaying {observed.label} · outline = EFFIS mapped perimeter</div>}
          <div className="map-legend">
            {ens && (
              <div className="segmented small legend-seg" role="group" aria-label="Map shows">
                <button className={view === 'single' ? 'on' : ''} onClick={() => setView('single')} disabled={!result}>Single run</button>
                <button className={view === 'prob' ? 'on' : ''} onClick={() => setView('prob')}>Burn probability</button>
              </div>
            )}
            {showProb ? (
              <>
                {paired && (
                  <div className="segmented small legend-seg" role="group" aria-label="Probability shown">
                    <button className={mode === 'with' ? 'on' : ''} onClick={() => setProbMode('with')}>With actions</button>
                    <button className={mode === 'without' ? 'on' : ''} onClick={() => setProbMode('without')}>Without</button>
                    <button className={mode === 'diff' ? 'on' : ''} onClick={() => setProbMode('diff')}>Change</button>
                  </div>
                )}
                {mode === 'diff' ? (
                  <>
                    <div className="legend-title">Change in burn probability made by your actions</div>
                    {DIFF_CLASSES.map((c) => (
                      <div key={c.label} className="legend-row"><span className="swatch" style={{ background: `rgba(${c.color.slice(0, 3).join(',')},${c.color[3] / 255})` }} />{c.label}</div>
                    ))}
                  </>
                ) : (
                  <>
                    <div className="legend-title">Share of {ens!.n} runs that burned the cell{paired ? (mode === 'with' ? ', with your actions' : ', with nothing done') : ''}</div>
                    {PROB_CLASSES.map((c) => (
                      <div key={c.label} className="legend-row"><span className="swatch" style={{ background: `rgba(${c.color.slice(0, 3).join(',')},${c.color[3] / 255})` }} />{c.label}</div>
                    ))}
                  </>
                )}
                <div className="legend-row"><span className="swatch" style={{ background: CN.text }} />Firebreak / backburn line</div>
              </>
            ) : (<>
            <div className="legend-title">Fire arrival</div>
            <div className="legend-ramp">
              <div className="ramp-steps">{ARRIVAL_COLORS.map((c) => <span key={c.join()} style={{ background: `rgb(${c.slice(0, 3).join(',')})` }} />)}</div>
              <div className="ramp-labels"><span>0h</span><span>{horizon ? `${Math.round(horizon / 60)}h` : 'end of run'}</span></div>
            </div>
            <div className="legend-title" style={{ marginTop: 10 }}>Active front (fireline intensity)</div>
            {INTENSITY_CLASSES.map((c) => (
              <div key={c.label} className="legend-row"><span className="swatch" style={{ background: `rgb(${c.color.join(',')})` }} />{c.label}</div>
            ))}
            <div className="legend-row"><span className="swatch" style={{ background: `rgba(${SIM_COLORS.backburn.join(',')})` }} />Burned by backburn</div>
            <div className="legend-row"><span className="swatch" style={{ background: `rgba(${SIM_COLORS.treated.join(',')})`, outline: `1px solid ${CN.cool}` }} />Prescribed burn (treated)</div>
            {(grids?.baseline || result?.baseline?.hex) && (
              <label className="legend-row check"><input type="checkbox" checked={showSaved} onChange={(e) => setShowSaved(e.target.checked)} />
                <span className="swatch" style={{ background: `rgba(${SIM_COLORS.saved.join(',')})` }} />Saved by your actions</label>
            )}
            <div className="legend-row"><span className="swatch" style={{ background: CN.text }} />Firebreak / backburn line</div>
            {result?.scenario.summary.firefighting && (
              <div className="legend-row"><span className="swatch" style={{ background: `rgba(${SIM_COLORS.crewLine.join(',')})` }} />Line built by crews</div>
            )}
            </>)}
            {observed && (
              <label className="legend-row check"><input type="checkbox" checked onChange={() => setObserved(null)} />
                <span className="swatch" style={{ background: 'transparent', outline: `2px solid ${CN.selection}` }} />Mapped perimeter <Prov kind="observed" /></label>
            )}
            <label className="legend-row check"><input type="checkbox" checked={showFuel} onChange={(e) => setShowFuel(e.target.checked)} />Show fuel map <Prov kind="estimated" /></label>
            {showFuel && fuelMeta?.legend.items?.map((it) => (
              <div key={it.label} className="legend-row"><span className="swatch" style={{ background: `rgba(${it.color.join(',')})` }} />{it.label}</div>
            ))}
          </div>
          <div className="basemap-switch segmented small">
            {Object.entries(BASEMAPS).map(([k, b]) => <button key={k} className={basemap === k ? 'on' : ''} onClick={() => setBasemap(k)}>{b.label}</button>)}
          </div>
          {running && <div className="loading-pill">Simulating…</div>}
        </BaseMap>
      </main>

      {showProb
        ? <EnsemblePanel ens={ens!} stale={ensStale} single={result ? { t_min: result.scenario.summary.series.t_min, burned_ha: result.scenario.summary.series.burned_ha } : null} />
        : <SimAnalytics result={result} t={tPanel} start={JSON.parse(ranSpec ?? JSON.stringify(spec)).start} stale={stale}
        assumptions={defaults.assumptions} timing={timing} interventions={spec.interventions} />}

      <SimTimeline minutes={minutes} t={Math.min(t, minutes)} setT={setT} start={JSON.parse(ranSpec ?? JSON.stringify(spec)).start}
        autoplay={playKey}
        burned={result ? { t_min: result.scenario.summary.series.t_min, scenario: result.scenario.summary.series.burned_ha, baseline: result.baseline?.summary.series.burned_ha } : null} />
    </>
  )
}

