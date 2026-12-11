import { useEffect, useMemo, useState } from 'react'
import { BitmapLayer, GeoJsonLayer, ScatterplotLayer } from '@deck.gl/layers'
import type { MapRef } from 'react-map-gl/maplibre'
import { useRef } from 'react'

import { api } from '../lib/api'
import type { FireFeature, ReplayFire, SimResponse, ValidationSummary } from '../lib/types'
import { decodeGrid, renderFrame } from '../lib/simRender'
import { CN, INK, SERIES, fmtHa, hexToRgb } from '../lib/style'
import { BaseMap } from './BaseMap'
import { Chart } from './Chart'
import { Kpi, Prov } from './controls'
import { SimTimeline } from './SimTimeline'

// Neutral ramp for overlap (IoU), dark = poor, bright = good. Ember stays for fire and blue for mitigation.
const IOU_RAMP = [CN.borderStrong, CN.textMuted, CN.textSecondary, CN.text, CN.selection]
const iouColor = (v: number | null) => hexToRgb(v == null ? CN.borderControl : IOU_RAMP[Math.min(4, Math.floor(v * 5 / 0.8))], 230)

export function ValidationView({ basemap, fires, onSimulate, onImagery }: {
  basemap: string; fires: FireFeature[]; onSimulate: (f: ReplayFire) => void; onImagery: (id: string) => void
}) {
  const [v, setV] = useState<ValidationSummary | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [sel, setSel] = useState<ReplayFire | null>(null)
  const [run, setRun] = useState<SimResponse | null>(null)
  const [t, setT] = useState(0)
  const [metric, setMetric] = useState<'fixed' | 'matched'>('matched')
  const mapRef = useRef<MapRef>(null)

  useEffect(() => { api.validation().then(setV).catch((e) => setError(e.message)) }, [])

  const k = v?.calibration.ros_adj
  const score = (f: ReplayFire) => (metric === 'matched' ? f.matched.sim : f.runs[`default:${k}`]?.iou ?? null)

  const select = async (f: ReplayFire) => {
    setSel(f); setRun(null)
    mapRef.current?.flyTo({ center: f.ignition_est, zoom: 11, duration: 1000 })
    try {
      const r = await api.simRun({ ...f.scenario, ros_adj: k, grid: 'square' }, undefined, false)
      setRun(r); setT(f.hours * 60)
    } catch (e) { setError((e as Error).message) }
  }

  const grid = useMemo(() => (run?.scenario.grid ? decodeGrid(run.scenario.grid) : null), [run])
  const frame = useMemo(() => grid && renderFrame(grid, t, null, sel ? sel.hours * 60 : undefined), [grid, t, sel])
  const perimeter = useMemo(() => sel && fires.find((f) => f.properties.fire_id === sel.fire_id), [sel, fires])

  if (!v) return <main className="centre"><div className="fatal muted">{error ?? 'Loading validation results…'}</div></main>

  const layers = [
    grid && frame && new BitmapLayer({ id: 'replay', image: frame, bounds: grid.bounds, textureParameters: { minFilter: 'nearest', magFilter: 'nearest' } }),
    perimeter && new GeoJsonLayer({ id: 'obs', data: perimeter as never, filled: false, stroked: true, getLineColor: hexToRgb(CN.front), lineWidthUnits: 'pixels', getLineWidth: 2.5 }),
    new ScatterplotLayer<ReplayFire>({
      id: 'replays', data: v.fires, pickable: true, autoHighlight: true,
      getPosition: (f) => f.ignition_est, radiusUnits: 'pixels', getRadius: (f) => (f.fire_id === sel?.fire_id ? 8 : 5),
      getFillColor: (f) => iouColor(score(f)), stroked: true, getLineColor: (f) => (f.fire_id === sel?.fire_id ? hexToRgb(CN.selection) : hexToRgb(CN.surfaceApp, 220)),
      lineWidthUnits: 'pixels', getLineWidth: 1.5, updateTriggers: { getFillColor: [metric], getRadius: [sel?.fire_id], getLineColor: [sel?.fire_id] },
    }),
  ]
  const curve = v.calibration.curve
  const sorted = [...v.fires].sort((a, b) => (score(b) ?? -1) - (score(a) ?? -1))

  return (
    <>
      <aside className="panel left">
        <section>
          <h2>Does the simulator match real fires?</h2>
          <p className="small">{v.fires.length} mapped fires of 300 ha or more were replayed with their own hourly ERA5 weather. The ignition point is not
            recorded, so it is <b>estimated</b> as the upwind end of each perimeter, at 12:00 on the first mapped day.</p>
          <p className="small"><b>Fixed duration</b>: run for the EFFIS mapped span (1–3 days) and compare. Real fires were fought; simulated ones are not.</p>
          <p className="small"><b>Matched area</b>: stop the simulated fire when it reaches the real fire's size and compare shapes. This tests
            direction and shape (wind, slope, fuel), not speed. Two reference models take the same test: a circle, and a wind-stretched ellipse.</p>
        </section>
        <section>
          <h2>Colour fires by</h2>
          <div className="segmented small">
            <button className={metric === 'matched' ? 'on' : ''} onClick={() => setMetric('matched')}>Shape overlap</button>
            <button className={metric === 'fixed' ? 'on' : ''} onClick={() => setMetric('fixed')}>Fixed-duration overlap</button>
          </div>
          <p className="small muted">Overlap = IoU (shared area ÷ combined area). 1 is a perfect match; above 0.3 is fair for fire spread models.</p>
        </section>
        <section>
          <h2>Calibration</h2>
          <p className="small">One spread-rate factor, ×{v.calibration.ros_adj}, was fitted on {v.calibration.chosen_on} ({v.calibration.rule}) and
            tested on {v.test.period}. It soaks up suppression and fuel-map errors, so it is a correction, not physics. The Simulator uses it by default.</p>
        </section>
        {sel && (
          <section>
            <h2>Selected replay</h2>
            <p className="small">{sel.fire_id} · {sel.fire_date} · {sel.county ?? '–'}<br />
              Observed {fmtHa(sel.area_ha_obs)} · wind {sel.wind_kmh_mean} km/h from {sel.wind_from_deg}° · min RH {sel.rh_min}%</p>
            <table className="top-fires">
              <tbody>
                <tr><td>Simulated / observed area</td><td className="num">{sel.runs[`default:${k}`]?.area_ratio.toFixed(2)}×</td></tr>
                <tr><td>Overlap, fixed duration</td><td className="num">{sel.runs[`default:${k}`]?.iou.toFixed(2)}</td></tr>
                <tr><td>Shape overlap: simulator</td><td className="num">{sel.matched.sim?.toFixed(2) ?? '–'}</td></tr>
                <tr><td>Shape overlap: ellipse</td><td className="num">{sel.matched.ellipse?.toFixed(2) ?? '–'}</td></tr>
                <tr><td>Shape overlap: circle</td><td className="num">{sel.matched.circle?.toFixed(2) ?? '–'}</td></tr>
              </tbody>
            </table>
            <div className="btn-stack">
              <button className="btn primary block" onClick={() => onSimulate(sel)}>Open in simulator to try interventions</button>
              <button className="btn block" onClick={() => onImagery(sel.fire_id)}>Satellite before / after</button>
            </div>
          </section>
        )}
      </aside>

      <main className="centre">
        <BaseMap ref={mapRef} basemap={basemap} layers={layers}
          onPick={(info) => { const f = info.object as ReplayFire | undefined; if (f) select(f) }}
          getTooltip={({ object }) => {
            const f = object as ReplayFire | undefined
            return f ? { html: `<b>${fmtHa(f.area_ha_obs)}</b> · ${f.fire_date}<br/>overlap ${score(f)?.toFixed(2) ?? '–'}`, className: 'map-tooltip' } : null
          }}>
          <div className="sim-banner">VALIDATION · simulated replay (fill) vs mapped EFFIS perimeter (white outline)</div>
          <div className="map-legend">
            <div className="legend-title">Overlap (IoU) <Prov kind="derived" /></div>
            {IOU_RAMP.map((c, i) => <div key={c} className="legend-row"><span className="swatch" style={{ background: c }} />{(i * 0.16).toFixed(2)}–{((i + 1) * 0.16).toFixed(2)}{i === 4 ? '+' : ''}</div>)}
            <div className="legend-row"><span className="swatch" style={{ background: 'transparent', border: `2px solid ${CN.front}` }} />Mapped perimeter</div>
          </div>
        </BaseMap>
      </main>

      <aside className="panel right">
        <h2>Results</h2>
        <div className="kpis">
          <Kpi value={v.test.median_iou.toFixed(2)} label={`Median overlap, test fires ${v.test.period}`} sub={`n = ${v.test.n}, fixed duration`} />
          <Kpi value={`${v.test.median_area_ratio.toFixed(2)}×`} label="Median simulated ÷ observed area (test)" sub={`typical error ×${(10 ** v.test.median_abs_log10_ratio).toFixed(1)}`} />
          <Kpi value={v.matched_area.median_iou.sim.toFixed(2)} label="Median shape overlap, simulator" sub={`ellipse ${v.matched_area.median_iou.ellipse.toFixed(2)} · circle ${v.matched_area.median_iou.circle.toFixed(2)}`} />
          <Kpi value={`${Math.round(v.matched_area.sim_beats_ellipse * 100)}%`} label="Fires where the simulator beats the ellipse" sub={`beats circle in ${Math.round(v.matched_area.sim_beats_circle * 100)}%`} />
        </div>

        <Chart
          title="Shape test: who matches the real perimeter best?"
          subtitle={`Median overlap at matched area, ${v.matched_area.n} fires`}
          data={[{ x: ['Circle', 'Wind ellipse', 'Simulator'], y: [v.matched_area.median_iou.circle, v.matched_area.median_iou.ellipse, v.matched_area.median_iou.sim], type: 'bar', marker: { color: [INK.axis, SERIES.reference, SERIES.fire] }, hovertemplate: '%{y:.3f}<extra></extra>' }]}
          layout={{ yaxis: { range: [0, 1], gridcolor: INK.grid } }}
          height={160}
        />

        <Chart
          title="Calibration on training fires"
          subtitle={`Median simulated ÷ observed area by spread factor (log scale). Chosen: ×${v.calibration.ros_adj}`}
          data={[{ x: curve.map((c) => c.ros_adj), y: curve.map((c) => c.median_area_ratio), type: 'scatter', mode: 'lines+markers', line: { color: SERIES.fire, width: 2 }, marker: { size: 6 }, hovertemplate: '×%{x}: %{y:.2f}<extra></extra>' }]}
          layout={{ yaxis: { type: 'log', gridcolor: INK.grid }, xaxis: { title: { text: 'spread factor', font: { size: 10 } }, gridcolor: INK.grid },
            shapes: [{ type: 'line', x0: 0, x1: 1, xref: 'paper', y0: 1, y1: 1, line: { color: INK.primary, dash: 'dot', width: 1 } }] }}
          height={170}
        />

        <h3>Fuel assumption test</h3>
        <p className="small muted">{v.fuel_mapping_alt.description}: median overlap {v.fuel_mapping_alt.alt.median_iou.toFixed(2)} vs {v.fuel_mapping_alt.default.median_iou.toFixed(2)} (default);
          area ratio {v.fuel_mapping_alt.alt.median_area_ratio.toFixed(2)}× vs {v.fuel_mapping_alt.default.median_area_ratio.toFixed(2)}×.</p>

        <h3>Replayed fires</h3>
        <table className="top-fires">
          <thead><tr><th>Date</th><th className="num">Observed</th><th className="num">Overlap</th></tr></thead>
          <tbody>
            {sorted.map((f) => (
              <tr key={f.fire_id} onClick={() => select(f)} className={f.fire_id === sel?.fire_id ? 'sel' : ''}>
                <td>{f.fire_date} <span className="muted">{f.county}</span>{f.year > 2022 && <span className="tag" style={{ marginLeft: 4 }}>test</span>}</td>
                <td className="num">{fmtHa(f.area_ha_obs)}</td>
                <td className="num">{score(f)?.toFixed(2) ?? '–'}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </aside>

      <SimTimeline minutes={sel ? sel.hours * 60 : 0} t={t} setT={setT} start={sel?.scenario.start ?? '2024-01-01T12:00'}
        burned={run ? { t_min: run.scenario.summary.series.t_min, scenario: run.scenario.summary.series.burned_ha } : null}
        label="Click a replayed fire to watch the simulation against the real perimeter." />
    </>
  )
}
