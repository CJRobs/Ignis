import type { Filters, LayerToggles, Meta, RasterLayer } from '../lib/types'
import { BASEMAPS, MONTHS, RASTER_LABELS } from '../lib/style'

interface Props {
  meta: Meta
  filters: Filters
  setFilters: (f: Filters) => void
  layers: LayerToggles
  setLayers: (l: LayerToggles) => void
  basemap: string
  setBasemap: (b: string) => void
  raster: RasterLayer
  setRaster: (r: RasterLayer) => void
  onAbout: () => void
}

const LAYER_LABELS: Record<keyof LayerToggles, string> = {
  perimeters: 'Fire perimeters',
  points: 'Fire markers (sized by area)',
  heatmap: 'Burned-area density',
  counties: 'Counties (qarqe)',
  districts: 'Districts (pre-2015 rrethe)',
}

const AREA_STEPS = [0, 30, 100, 500, 1000]

export function ControlPanel({ meta, filters, setFilters, layers, setLayers, basemap, setBasemap, raster, setRaster, onAbout }: Props) {
  const set = (patch: Partial<Filters>) => setFilters({ ...filters, ...patch })
  const toggle = <T,>(list: T[], v: T) => (list.includes(v) ? list.filter((x) => x !== v) : [...list, v])
  const years = Array.from({ length: meta.years[1] - meta.years[0] + 1 }, (_, i) => meta.years[0] + i)

  return (
    <aside className="panel left">
      <section>
        <h2>Filters <span className="prov observed">observed</span></h2>
        <label className="field">
          <span>Years</span>
          <div className="row">
            <select value={filters.yearMin} onChange={(e) => set({ yearMin: Math.min(+e.target.value, filters.yearMax) })}>
              {years.map((y) => <option key={y}>{y}</option>)}
            </select>
            <span className="muted">to</span>
            <select value={filters.yearMax} onChange={(e) => set({ yearMax: Math.max(+e.target.value, filters.yearMin) })}>
              {years.map((y) => <option key={y}>{y}</option>)}
            </select>
          </div>
        </label>

        <div className="field">
          <span>Month of ignition {filters.months.length > 0 && <button className="link" onClick={() => set({ months: [] })}>clear</button>}</span>
          <div className="chips months">
            {MONTHS.map((m, i) => (
              <button key={m} className={`chip ${filters.months.includes(i + 1) ? 'on' : ''}`}
                onClick={() => set({ months: toggle(filters.months, i + 1) })}>{m}</button>
            ))}
          </div>
        </div>

        <div className="field">
          <span>County {filters.counties.length > 0 && <button className="link" onClick={() => set({ counties: [] })}>clear</button>}</span>
          <div className="chips">
            {meta.counties.map((c) => (
              <button key={c} className={`chip ${filters.counties.includes(c) ? 'on' : ''}`}
                onClick={() => set({ counties: toggle(filters.counties, c) })}>{c}</button>
            ))}
          </div>
        </div>

        <label className="field">
          <span>Minimum fire size</span>
          <select value={filters.areaMin} onChange={(e) => set({ areaMin: +e.target.value })}>
            {AREA_STEPS.map((a) => <option key={a} value={a}>{a === 0 ? 'All fires' : `≥ ${a.toLocaleString('en-GB')} ha`}</option>)}
          </select>
        </label>

        <label className="check">
          <input type="checkbox" checked={filters.includeFlagged} onChange={(e) => set({ includeFlagged: e.target.checked })} />
          <span>Include flagged records<br /><span className="muted small">0 ha, or centre outside Albania</span></span>
        </label>
      </section>

      <section>
        <h2>Map layers</h2>
        {(Object.keys(LAYER_LABELS) as (keyof LayerToggles)[]).map((k) => (
          <label key={k} className="check">
            <input type="checkbox" checked={layers[k]} onChange={(e) => setLayers({ ...layers, [k]: e.target.checked })} />
            {LAYER_LABELS[k]}
          </label>
        ))}
        <div className="field">
          <span>Basemap</span>
          <div className="segmented">
            {Object.entries(BASEMAPS).map(([k, b]) => (
              <button key={k} className={basemap === k ? 'on' : ''} onClick={() => setBasemap(k)}>{b.label}</button>
            ))}
          </div>
        </div>
      </section>

      <section>
        <h2>Landscape layer</h2>
        <select value={raster} onChange={(e) => setRaster(e.target.value as RasterLayer)} style={{ width: '100%' }}>
          {(Object.keys(RASTER_LABELS) as RasterLayer[]).map((k) => <option key={k} value={k}>{RASTER_LABELS[k]}</option>)}
        </select>
        <p className="muted small">100 m national grid (risk: 1 km). See the legend for what each value is.</p>
      </section>

      <button className="btn block" style={{ flex: 'none' }} onClick={onAbout}>About the data &amp; limitations</button>
    </aside>
  )
}
