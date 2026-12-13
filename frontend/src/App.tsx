import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import type { MapRef } from 'react-map-gl/maplibre'

import { api } from './lib/api'
import type {
  FeatureCollection, FireFeature, FireProps, Filters, LayerToggles, Meta, Mode, RasterLayer, RasterMeta, ReplayFire, ScenarioSpec, Stats, TimelineMode,
} from './lib/types'
import { ControlPanel } from './components/ControlPanel'
import { FireMap } from './components/FireMap'
import { AnalyticsPanel } from './components/AnalyticsPanel'
import { Timeline } from './components/Timeline'
import { FireInspector } from './components/FireInspector'
import { DriversView } from './components/DriversView'
import { LikelihoodView } from './components/LikelihoodView'
import { SimulatorView, type SimSeed } from './components/SimulatorView'
import { ValidationView } from './components/ValidationView'
import { TrendsView } from './components/TrendsView'
import { ImageryViewer } from './components/ImageryViewer'

const ICON = { fill: 'none', stroke: 'currentColor', strokeWidth: 1.8, strokeLinecap: 'round', strokeLinejoin: 'round' } as const
const ICONS: Record<Mode, ReactNode> = {
  history: <svg viewBox="0 0 24 24" {...ICON} aria-hidden><circle cx="12" cy="12" r="9" /><path d="M12 7v5l3 2" /></svg>,
  trends: <svg viewBox="0 0 24 24" {...ICON} aria-hidden><path d="M3 19h18" /><path d="M4 15l5-5 4 3 7-7" /><path d="M15 6h5v5" /></svg>,
  drivers: <svg viewBox="0 0 24 24" {...ICON} aria-hidden><circle cx="6" cy="6" r="2.5" /><circle cx="18" cy="6" r="2.5" /><circle cx="12" cy="18" r="2.5" /><path d="M7.5 8l3.5 8M16.5 8l-3.5 8" /></svg>,
  simulate: <svg viewBox="0 0 24 24" {...ICON} aria-hidden><path d="M12 3c1 4 5 5.5 5 10a5 5 0 0 1-10 0c0-2.5 1.5-4 2.5-5 .3 2 1.5 3 2.5 3 0-3-1-5 0-8z" /></svg>,
  validate: <svg viewBox="0 0 24 24" {...ICON} aria-hidden><circle cx="9" cy="12" r="6" /><circle cx="15" cy="12" r="6" /></svg>,
}

/** The four modules, one chain: what burned, what is associated with large fires, how a fire could spread, how well that matches reality. */
const MODES: { key: Mode; label: string; title: string; prov: string }[] = [
  { key: 'history', label: 'History', title: 'Historical fires', prov: 'observed' },
  { key: 'trends', label: 'Trends', title: 'Trends over time', prov: 'derived' },
  { key: 'drivers', label: 'Drivers', title: 'Fire likelihood and drivers', prov: 'estimated' },
  { key: 'simulate', label: 'Simulate', title: 'Spread simulation', prov: 'simulated' },
  { key: 'validate', label: 'Validate', title: 'Simulator validation', prov: 'simulated vs observed' },
]

const Logo = () => (
  <svg width="30" height="34" viewBox="0 0 30 34" aria-hidden>
    <path d="M15 1l13 7.5v17L15 33 2 25.5v-17z" fill="var(--cn-ember)" />
    <path d="M15 9c1 3.5 5 5 5 9.5a5 5 0 0 1-10 0c0-2 1-3.3 2-4.2.3 1.6 1.3 2.4 2.2 2.4 0-2.6-.8-4.5.8-7.7z" fill="var(--cn-surface-rail)" />
  </svg>
)

/** Continuous list of YYYY-MM keys between two dates (inclusive). */
function monthRange(start: string, end: string): string[] {
  const out: string[] = []
  let [y, m] = start.split('-').map(Number)
  const [ey, em] = end.split('-').map(Number)
  while (y < ey || (y === ey && m <= em)) {
    out.push(`${y}-${String(m).padStart(2, '0')}`)
    m += 1
    if (m > 12) { m = 1; y += 1 }
  }
  return out
}

export default function App() {
  const [meta, setMeta] = useState<Meta | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [filters, setFilters] = useState<Filters | null>(null)
  const [fires, setFires] = useState<FireFeature[]>([])
  const [stats, setStats] = useState<Stats | null>(null)
  const [loading, setLoading] = useState(false)
  const [adm1, setAdm1] = useState<FeatureCollection<unknown> | null>(null)
  const [adm2, setAdm2] = useState<FeatureCollection<unknown> | null>(null)
  const [layers, setLayers] = useState<LayerToggles>({ perimeters: true, hexes: true, heatmap: false, counties: true, districts: false })
  const [basemap, setBasemap] = useState('dark')
  const [selectedId, setSelectedId] = useState<string | null>(null)
  const [showAbout, setShowAbout] = useState(false)
  // The module is kept in the URL hash (#history, #drivers, #simulate, #validate) so a view can be linked.
  const [mode, setModeState] = useState<Mode>(() => {
    const h = window.location.hash.slice(1)
    return (['history', 'trends', 'drivers', 'simulate', 'validate'] as Mode[]).includes(h as Mode) ? (h as Mode) : 'history'
  })
  const setMode = useCallback((m: Mode) => {
    setModeState(m)
    if (window.location.hash.slice(1) !== m) window.history.replaceState(null, '', `#${m}`)
  }, [])
  const [raster, setRaster] = useState<RasterLayer>('none')
  const [rasterMeta, setRasterMeta] = useState<RasterMeta | null>(null)
  const [allFires, setAllFires] = useState<FireFeature[]>([])
  const [simSeed, setSimSeed] = useState<SimSeed | null>(null)
  const [driversModel, setDriversModel] = useState<'likelihood' | 'large'>('likelihood')
  const [imageryId, setImageryId] = useState<string | null>(null)
  // Selected timeline month; null means "latest", so changing filters never needs a reset.
  const [tlMonth, setTlMonth] = useState<string | null>(null)
  const [tlMode, setTlMode] = useState<TimelineMode>('cumulative')
  const mapRef = useRef<MapRef>(null)

  useEffect(() => {
    Promise.all([api.meta(), api.layer('adm1'), api.layer('adm2')])
      .then(([m, a1, a2]) => {
        setMeta(m); setAdm1(a1); setAdm2(a2)
        setFilters({ yearMin: m.years[0], yearMax: m.years[1], months: [], counties: [], areaMin: 0, includeFlagged: true })
      })
      .catch((e) => setError(`Could not reach the API. Is the backend running on :8000? (${e.message})`))
  }, [])

  // Unfiltered fires for the Drivers and Validation views.
  useEffect(() => {
    if (!meta || allFires.length || (mode !== 'drivers' && mode !== 'validate')) return
    api.fires({ yearMin: meta.years[0], yearMax: meta.years[1], months: [], counties: [], areaMin: 0, includeFlagged: true })
      .then((fc) => setAllFires(fc.features)).catch((e) => setError(e.message))
  }, [meta, mode, allFires.length])

  useEffect(() => {
    if (raster === 'none') return
    let live = true
    api.rasterMeta(raster).then((m) => { if (live) setRasterMeta(m) }).catch(() => { if (live) setRasterMeta(null) })
    return () => { live = false }
  }, [raster])

  // Fires and stats both come from the backend for the same filters, so map and charts always agree.
  useEffect(() => {
    if (!filters) return
    const ctrl = new AbortController()
    const t = setTimeout(() => {
      setLoading(true)
      Promise.all([api.fires(filters, ctrl.signal), api.stats(filters, ctrl.signal)])
        .then(([fc, st]) => { setFires(fc.features); setStats(st); setLoading(false) })
        .catch((e) => { if (e.name !== 'AbortError') { setError(e.message); setLoading(false) } })
    }, 200)
    return () => { clearTimeout(t); ctrl.abort() }
  }, [filters])

  // Timeline covers the filtered year range, clipped to the months that have data.
  const months = useMemo(() => {
    if (!meta || !filters) return []
    const first = meta.summary.first_fire.slice(0, 7)
    const lastKey = meta.summary.last_fire.slice(0, 7)
    const start = `${filters.yearMin}-01` > first ? `${filters.yearMin}-01` : first
    const end = `${filters.yearMax}-12` < lastKey ? `${filters.yearMax}-12` : lastKey
    return monthRange(start, end)
  }, [meta, filters])

  const lastIndex = Math.max(0, months.length - 1)
  const indexOf = useCallback(
    (m: string | null) => (m === null || !months.includes(m) ? lastIndex : months.indexOf(m)),
    [months, lastIndex],
  )
  const tlIndex = indexOf(tlMonth)
  const setTlIndex = useCallback(
    (u: number | ((i: number) => number)) => setTlMonth((prev) => {
      const next = typeof u === 'function' ? u(indexOf(prev)) : u
      return next >= lastIndex ? null : months[Math.max(0, next)]
    }),
    [indexOf, lastIndex, months],
  )

  const monthly = useMemo(() => {
    const m = new Map<string, { fires: number; area: number }>()
    for (const f of fires) {
      const k = f.properties.fire_date.slice(0, 7)
      const cur = m.get(k) ?? { fires: 0, area: 0 }
      cur.fires += 1
      cur.area += f.properties.area_ha_reported
      m.set(k, cur)
    }
    return m
  }, [fires])

  const cursor = months[tlIndex] ?? null
  const visibleFires = useMemo(() => {
    if (!cursor) return fires
    return fires.filter((f) => {
      const k = f.properties.fire_date.slice(0, 7)
      return tlMode === 'cumulative' ? k <= cursor : k === cursor
    })
  }, [fires, cursor, tlMode])
  const visibleTotals = useMemo(
    () => ({ fires: visibleFires.length, area: visibleFires.reduce((s, f) => s + f.properties.area_ha_reported, 0) }),
    [visibleFires],
  )
  // Highlight the cursor month only while the user is actually moving through time.
  const atEnd = tlIndex === months.length - 1 && tlMode === 'cumulative'
  const highlightMonth = atEnd ? null : cursor

  const selected = fires.find((f) => f.properties.fire_id === selectedId)?.properties ?? null
  const severity = useMemo(() => (selected?.sev_image_bounds
    ? { url: `/api/severity/${selected.fire_id}.png`, bounds: JSON.parse(selected.sev_image_bounds) as [number, number, number, number] }
    : null), [selected])

  const perimeterOf = (id: string) => ((fires.find((x) => x.properties.fire_id === id) ?? allFires.find((x) => x.properties.fire_id === id))?.geometry as GeoJSON.Geometry | undefined) ?? null

  /**
   * Replay a mapped fire the way the validation does: hourly ERA5 weather from 12:00 on the first
   * mapped day, for the EFFIS duration (1-3 days). On 153 fires this cut the typical area error from
   * x5.8 (the old 12-hour run on the day's summary weather) to about x2.3. The ignition is unknown:
   * the fire's interior point is used, which scored best of the options tested. The mapped perimeter
   * goes with the scenario so the Simulator can draw it for comparison.
   */
  const simulateFire = async (f: FireProps) => {
    const hours = Math.min(3, Math.max(1, Math.round(f.duration_days || 1))) * 24
    const start = `${f.fire_date}T12:00`
    const base = { ignitions: [{ lon: f.lon, lat: f.lat }], start, hours }
    const seed = (weather: Partial<ScenarioSpec['weather']>, note: string) => {
      setSimSeed({
        key: Date.now(), scenario: { ...base, weather: weather as ScenarioSpec['weather'] },
        view: { longitude: f.lon, latitude: f.lat, zoom: 10.5 },
        perimeter: perimeterOf(f.fire_id), label: `${f.fire_id}, ${f.fire_date}: ${Math.round(f.area_ha_reported).toLocaleString()} ha mapped`, note,
      })
      setMode('simulate')
    }
    try {
      const w = await api.simWeather(f.lat, f.lon, start, hours)
      seed({ mode: 'hourly', live_moisture_pct: 90, hourly: { temp_c: w.temp_c, rh_pct: w.rh_pct, wind_kmh: w.wind_kmh, wind_from_deg: w.wind_from_deg, precip_mm: w.precip_mm } },
        `ERA5 hourly weather for ${f.fire_date}, ${hours / 24} day${hours > 24 ? 's' : ''} as mapped by EFFIS (estimated)`)
    } catch {
      // Offline or rate-limited: fall back to the day's summary values, still for the mapped duration.
      seed({ mode: 'manual', temp_c: Math.round(f.tmax_c ?? 32), rh_pct: Math.round(f.rh_min_pct ?? 25),
        wind_kmh: Math.round(f.wind_max_kmh ?? 20), wind_from_deg: Math.round((f.wind_dir_deg ?? 0) / 5) * 5,
        live_moisture_pct: 90, diurnal: true, hourly: null },
      'Hourly weather could not be loaded; using the day\'s summary values instead (less accurate)')
    }
  }
  const simulateReplay = (r: ReplayFire) => {
    setSimSeed({ key: Date.now(), scenario: { ...r.scenario, exclude_fire_ids: undefined }, view: { longitude: r.ignition_est[0], latitude: r.ignition_est[1], zoom: 10.5 },
      perimeter: perimeterOf(r.fire_id), label: `${r.fire_id}, ${r.fire_date}: ${Math.round(r.area_ha_obs).toLocaleString()} ha mapped` })
    setMode('simulate')
  }

  // Hand-off from the likelihood map: ignite at a hexagon's centre with the simulator's default scenario.
  const igniteAt = (lon: number, lat: number) => {
    setSimSeed({ key: Date.now(), scenario: { ignitions: [{ lon: +lon.toFixed(5), lat: +lat.toFixed(5) }] }, view: { longitude: lon, latitude: lat, zoom: 10.5 } })
    setMode('simulate')
  }

  const flyTo = (id: string, lon: number, lat: number) => {
    setSelectedId(id)
    mapRef.current?.flyTo({ center: [lon, lat], zoom: 11.5, duration: 1200 })
  }

  if (error) return <div className="fatal">{error}</div>
  if (!meta || !filters) return <div className="fatal muted">Loading platform…</div>

  const modeIndex = MODES.findIndex((m) => m.key === mode)
  const current = MODES[modeIndex]

  return (
    <div className="app">
      <nav className="rail" aria-label="Modules">
        <div className="rail__logo" title="Ignis"><Logo /></div>
        {MODES.map((m) => (
          <button key={m.key} className={`nav ${mode === m.key ? 'is-active' : ''}`} aria-current={mode === m.key ? 'page' : undefined}
            onClick={() => setMode(m.key)}>
            {ICONS[m.key]}{m.label}
          </button>
        ))}
      </nav>

      <header className="topbar">
        <div className="topbar__titles">
          <span className="eyebrow">Ignis · Albania · Module {modeIndex + 1}</span>
          <h1 className="topbar__title">{current.title}</h1>
        </div>
        <div className="spacer" />
        <span className="meta-chip">EFFIS {meta.years[0]}–{meta.years[1]}</span>
        <span className="meta-chip is-prov" title="Where the values on this screen come from">{current.prov}</span>
        <button className="btn small" onClick={() => setShowAbout(true)}>Data &amp; limitations</button>
      </header>

      <div className={`content ${mode === 'trends' ? 'is-trends' : ''}`}>

      {mode === 'drivers' && (() => {
        const header = (
          <section>
            <h2>Model</h2>
            <div className="segmented">
              <button className={driversModel === 'likelihood' ? 'on' : ''} onClick={() => setDriversModel('likelihood')}>Will a fire start?</button>
              <button className={driversModel === 'large' ? 'on' : ''} onClick={() => setDriversModel('large')}>Will it get large?</button>
            </div>
          </section>
        )
        return driversModel === 'likelihood'
          ? <LikelihoodView basemap={basemap} header={header} onSimulate={igniteAt} />
          : <DriversView basemap={basemap} fires={allFires} header={header} />
      })()}
      {mode === 'trends' && <TrendsView basemap={basemap} meta={meta} />}
      {mode === 'simulate' && <SimulatorView basemap={basemap} setBasemap={setBasemap} seed={simSeed} />}
      {mode === 'validate' && <ValidationView basemap={basemap} fires={allFires} onSimulate={simulateReplay} onImagery={setImageryId} />}
      {imageryId && <ImageryViewer fireId={imageryId} onClose={() => setImageryId(null)} />}
      {mode === 'history' && <>

      <ControlPanel meta={meta} filters={filters} setFilters={setFilters} layers={layers} setLayers={setLayers}
        basemap={basemap} setBasemap={setBasemap} raster={raster} setRaster={setRaster} onAbout={() => setShowAbout(true)} />

      <main className="centre">
        <FireMap ref={mapRef} basemap={basemap} layers={layers} fires={visibleFires} highlightMonth={highlightMonth}
          adm1={adm1} adm2={adm2} selectedId={selectedId} onSelect={setSelectedId}
          raster={raster} rasterMeta={raster === 'none' ? null : rasterMeta} severity={severity} />
        {selected && <FireInspector fire={selected} onClose={() => setSelectedId(null)} onSimulate={() => simulateFire(selected)} onImagery={() => setImageryId(selected.fire_id)} />}
        {loading && <div className="loading-pill">Updating…</div>}
      </main>

      <AnalyticsPanel stats={stats} loading={loading} onFlyTo={flyTo} />

      <Timeline months={months} monthly={monthly} index={tlIndex} setIndex={setTlIndex}
        mode={tlMode} setMode={setTlMode} visible={visibleTotals} />
      </>}
      </div>

      {showAbout && (
        <div className="modal-bg" onClick={() => setShowAbout(false)}>
          <div className="modal" onClick={(e) => e.stopPropagation()}>
            <button className="close" onClick={() => setShowAbout(false)} aria-label="Close">×</button>
            <h2>About the data</h2>
            <p className="small">Every value carries a label: <span className="prov observed">observed</span> (from a source dataset),
              {' '}<span className="prov derived">derived</span> (computed here from observed data), <span className="prov estimated">estimated</span>
              {' '}(reanalysis, model output or an assumption) or <span className="prov simulated">simulated</span> (fire-spread engine output).
              Simulations are hypothetical scenarios for planning and learning, never operational forecasts.</p>
            <table className="sources">
              <thead><tr><th>Dataset</th><th>Provider</th><th>Coverage</th><th>Type</th></tr></thead>
              <tbody>{meta.sources.map((s) => (
                <tr key={s.name}><td>{s.name}</td><td>{s.provider}</td><td>{s.coverage}</td><td><span className={`prov ${s.type}`}>{s.type}</span></td></tr>
              ))}</tbody>
            </table>
            <h3>Limitations</h3>
            <ul>{meta.caveats.map((c) => <li key={c}>{c}</li>)}</ul>
            <h3>Data quality flags</h3>
            <ul>{Object.entries(meta.summary.flags).map(([k, v]) => <li key={k}>{k.replace('flag_', '').replaceAll('_', ' ')}: {v} records</li>)}</ul>
          </div>
        </div>
      )}
    </div>
  )
}
