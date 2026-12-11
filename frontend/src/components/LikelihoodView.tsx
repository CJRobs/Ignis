import { useEffect, useMemo, useState, type ReactNode } from 'react'
import { H3HexagonLayer } from '@deck.gl/geo-layers'
import { cellToLatLng } from 'h3-js'
import type { PickingInfo } from '@deck.gl/core'

import { api } from '../lib/api'
import type { OccCell, OccMap, OccSummary } from '../lib/types'
import { CN, INK, MONTHS, PROB_RAMP, SERIES, hexToRgb } from '../lib/style'
import { BaseMap } from './BaseMap'
import { Chart } from './Chart'
import { Prov } from './controls'

/** Fixed probability classes, so months can be compared with each other on the same colours. */
const BREAKS = [0.001, 0.003, 0.01, 0.03, 0.1, 0.3]
const classOf = (p: number) => BREAKS.filter((b) => p >= b).length
const CLASS_LABELS = ['< 0.1%', '0.1–0.3%', '0.3–1%', '1–3%', '3–10%', '10–30%', '≥ 30%']
const GROUP_LABEL: Record<string, string> = {
  season: 'Season', weather: 'Weather of the month', climate: 'Climate normal', terrain: 'Terrain and altitude',
  land_cover: 'Land cover', human: 'Human access', history: 'Fire history',
}

const fmtP = (p: number | null | undefined) => {
  if (p == null) return '–'
  if (p < 0.001) return '< 0.1%'
  return `${(p * 100).toFixed(p < 0.01 ? 2 : 1)}%`
}

type Scheme = 'temporal' | 'spatial'

export function LikelihoodView({ basemap, header, onSimulate }: {
  basemap: string; header?: ReactNode; onSimulate: (lon: number, lat: number) => void
}) {
  const [summary, setSummary] = useState<OccSummary | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [month, setMonth] = useState(8)
  const [year, setYear] = useState('typical')
  const [map, setMap] = useState<OccMap | null>(null)
  const [selected, setSelected] = useState<string | null>(null)
  const [cellData, setCell] = useState<OccCell | null>(null)
  const [scheme, setScheme] = useState<Scheme>('temporal')
  const [feature, setFeature] = useState<string | null>(null)
  const [dep, setDep] = useState<{ x: (number | null)[]; shap: number[] } | null>(null)

  useEffect(() => { api.occSummary().then(setSummary).catch((e) => setError(e.message)) }, [])
  useEffect(() => {
    const ctrl = new AbortController()
    api.occMap(month, year, ctrl.signal).then(setMap).catch((e) => { if (e.name !== 'AbortError') setError(e.message) })
    return () => ctrl.abort()
  }, [month, year])
  useEffect(() => {
    if (!selected) return
    let live = true
    api.occCell(selected, month).then((c) => { if (live) setCell(c) }).catch(() => { if (live) setCell(null) })
    return () => { live = false }
  }, [selected, month])
  // Only show details that belong to the current selection and month.
  const cell = cellData && cellData.h3 === selected && cellData.month === month ? cellData : null
  const activeFeature = feature ?? summary?.dependence_features[0] ?? null
  useEffect(() => { if (activeFeature) api.occDependence(activeFeature).then(setDep).catch(() => setDep(null)) }, [activeFeature])

  const rows = useMemo(() => {
    if (!map) return []
    const fired = new Set(map.observed ?? [])
    return map.cells.map((h, i) => ({ h, p: map.p[i] ?? 0, fired: fired.has(h) }))
  }, [map])
  const years = useMemo(() => (summary ? [...new Set(summary.months.map((m) => m.slice(0, 4)))] : []), [summary])
  const monthAvailable = (y: string, m: number) => y === 'typical' || !!summary?.months.includes(`${y}-${String(m).padStart(2, '0')}`)

  if (!summary) return <main className="centre"><div className="fatal muted">{error ?? 'Loading the fire-likelihood model…'}</div></main>

  const met = summary.metrics[scheme]
  const label = Object.fromEntries(summary.importance.map((d) => [d.feature, d.label]))
  const top = summary.importance.slice(0, 15).reverse()
  const when = `${year === 'typical' ? 'a typical' : ''} ${MONTHS[month - 1]}${year === 'typical' ? '' : ` ${year}`}`.trim()
  const national = rows.length ? rows.reduce((s, r) => s + r.p, 0) : 0

  const layers = [
    new H3HexagonLayer<(typeof rows)[number]>({
      id: 'likelihood', data: rows, getHexagon: (d) => d.h, extruded: false, highPrecision: false, pickable: true,
      autoHighlight: true, highlightColor: hexToRgb(CN.selection, 70),
      getFillColor: (d) => hexToRgb(PROB_RAMP[classOf(d.p)], 215),
      stroked: true, lineWidthUnits: 'pixels',
      getLineColor: (d) => (d.h === selected ? hexToRgb(CN.selection) : d.fired ? hexToRgb(CN.front) : hexToRgb(CN.surfaceApp, 90)),
      getLineWidth: (d) => (d.h === selected ? 2.5 : d.fired ? 2 : 0.4),
      updateTriggers: { getLineColor: [selected], getLineWidth: [selected] },
    }),
  ]

  const centre = selected ? cellToLatLng(selected) : null

  return (
    <>
      <aside className="panel left">
        {header}
        <section>
          <h2>Where could fires start? <Prov kind="estimated" /></h2>
          <p className="small">For every {summary.task.unit.replace(' and calendar month', '')} and every month since {summary.task.first_month.slice(0, 4)},
            the model asks: <b>will a mapped wildfire start here this month?</b> It learns from the season, that month's weather,
            the long-term climate, terrain and altitude, land cover, access and past fires.</p>
          <p className="small muted">{summary.task.n_fires.toLocaleString('en-GB')} of {summary.task.n_rows.toLocaleString('en-GB')} hexagon-months had a fire
            ({fmtP(summary.task.base_rate)}).</p>
        </section>
        <section>
          <h2>Month</h2>
          <div className="chips months">
            {MONTHS.map((m, i) => (
              <button key={m} className={`chip ${month === i + 1 ? 'on' : ''}`} disabled={!monthAvailable(year, i + 1)}
                onClick={() => setMonth(i + 1)}>{m}</button>
            ))}
          </div>
          <label className="field" style={{ marginTop: 14, marginBottom: 0 }}>
            <span>Conditions</span>
            <select value={year} onChange={(e) => { const y = e.target.value; setYear(y); if (!monthAvailable(y, month)) setMonth(1) }}>
              <option value="typical">Typical year (2017–2025 average)</option>
              {years.map((y) => <option key={y} value={y}>{y}, actual weather (hindcast)</option>)}
            </select>
          </label>
          <p className="small muted" style={{ marginTop: 8, marginBottom: 0 }}>
            {year === 'typical'
              ? 'Average of the fitted monthly probabilities over 2017–2025.'
              : 'Fitted with that month’s real weather. Cream outlines: hexagons where a mapped fire did start.'}
          </p>
        </section>
        <section>
          <h2>Read with care</h2>
          <ul className="assumptions">{summary.caveats.map((c) => <li key={c}>{c}</li>)}</ul>
        </section>
      </aside>

      <main className="centre">
        <BaseMap basemap={basemap} layers={layers}
          onPick={(info: PickingInfo) => setSelected((info.object as { h: string } | undefined)?.h ?? null)}
          getTooltip={({ object }) => {
            const d = object as { h: string; p: number; fired: boolean } | undefined
            return d ? { html: `<b>${fmtP(d.p)}</b> chance in ${when}${d.fired ? '<br/>a mapped fire started here' : ''}`, className: 'map-tooltip' } : null
          }}>
          <div className="map-legend">
            <div className="legend-title">Chance a mapped fire starts, {when} <Prov kind="estimated" /></div>
            {CLASS_LABELS.map((l, i) => (
              <div key={l} className="legend-row"><span className="swatch" style={{ background: PROB_RAMP[i] }} />{l}</div>
            ))}
            {map?.observed && <div className="legend-row"><span className="swatch" style={{ background: 'transparent', outline: `2px solid ${CN.front}` }} />A mapped fire started</div>}
            <div className="muted small legend-note">Per hexagon (~5 km²) per month. Expected fires nationally: {national.toFixed(1)}
              {map?.observed ? `; observed ${map.observed.length}` : ''}.</div>
          </div>
        </BaseMap>
      </main>

      <aside className="panel right">
        {cell && centre && (
          <>
            <h2>Selected hexagon <span className="tag mono">{cell.h3}</span></h2>
            <div className="kpis">
              <div className="kpi"><div className="kpi-label">{when}</div>
                <div className="kpi-value">{fmtP(year === 'typical' ? cell.typical[month - 1] : map?.p[map.cells.indexOf(cell.h3)])}</div></div>
              <div className="kpi"><div className="kpi-label">Typical year, any month</div>
                <div className="kpi-value">{fmtP(1 - cell.typical.reduce<number>((s, p) => s * (1 - (p ?? 0)), 1))}</div></div>
            </div>
            <Chart title="Typical chance by month" subtitle="2017–2025 average for this hexagon. Click a bar to change month."
              height={150}
              data={[{ x: MONTHS, y: cell.typical.map((p) => (p ?? 0) * 100), type: 'bar',
                marker: { color: MONTHS.map((_, i) => (i === month - 1 ? CN.emberSoft : SERIES.fire)) }, hovertemplate: '%{x}: %{y:.2f}%<extra></extra>' }]}
              layout={{ yaxis: { ticksuffix: '%' } }}
              onClick={(e: { points: { pointIndex: number }[] }) => { const i = e.points[0]?.pointIndex; if (i != null) setMonth(i + 1) }} />
            <h3>Why, in a typical {MONTHS[month - 1]} (SHAP)</h3>
            {cell.contributions.map((s) => (
              <div key={s.feature} className="shap-row">
                <span>{s.label}<br /><span className="muted small mono">{s.value == null ? 'missing' : s.value.toLocaleString('en-GB', { maximumFractionDigits: 2 })}</span></span>
                <div className="shap-bar">
                  <div style={{ [s.shap >= 0 ? 'left' : 'right']: '50%', width: `${Math.min(50, Math.abs(s.shap) * 25)}%`, background: s.shap >= 0 ? SERIES.fire : SERIES.mitigation }} />
                </div>
                <span className="num small">{s.shap >= 0 ? '+' : ''}{s.shap.toFixed(2)}</span>
              </div>
            ))}
            <p className="insp-note">Ember raises the chance, blue lowers it (log-odds, averaged over 2017–2025). Associations, not causes.</p>
            <div className="btn-stack">
              <button className="btn primary block" onClick={() => onSimulate(centre[1], centre[0])}>Ignite this hexagon in the simulator</button>
              <button className="btn block" onClick={() => setSelected(null)}>Clear selection</button>
            </div>
            <h3>Model</h3>
          </>
        )}
        {!cell && <h2>Model card <Prov kind="estimated" /></h2>}
        <div className="segmented small" style={{ marginBottom: 10 }}>
          <button className={scheme === 'temporal' ? 'on' : ''} onClick={() => setScheme('temporal')}>New years ({summary.task.test_from}+)</button>
          <button className={scheme === 'spatial' ? 'on' : ''} onClick={() => setScheme('spatial')}>New places</button>
        </div>
        <p className="small muted">{met.n_test.toLocaleString('en-GB')} test hexagon-months, base rate {fmtP(met.base_rate)}. Top 10%: share of fires in the
          tenth of hexagon-months the model ranks riskiest.</p>
        <table className="top-fires metrics">
          <thead><tr><th>Will a fire start?</th><th className="num">AUC</th><th className="num">Avg prec.</th><th className="num">Top 10%</th></tr></thead>
          <tbody>
            {(['season', 'history', 'cat'] as const).map((k) => (
              <tr key={k} className={k === 'cat' ? 'em' : ''}><td>{met[k].label}</td><td className="num">{met[k].roc_auc.toFixed(3)}</td>
                <td className="num">{met[k].avg_precision.toFixed(4)}</td><td className="num">{Math.round(met[k].recall_top10 * 100)}%</td></tr>
            ))}
          </tbody>
        </table>
        <p className="small muted">Expected {met.cat.expected_fires.toLocaleString('en-GB')} fires, observed {met.cat.observed_fires.toLocaleString('en-GB')} in the test data.</p>

        <Chart title="Season: model vs record" subtitle="Share of hexagons with a mapped fire, by month (2017 onwards)"
          height={170}
          data={[
            { x: MONTHS, y: summary.season_profile.map((s) => s.observed_rate * 100), type: 'bar', name: 'Observed', marker: { color: SERIES.reference }, hovertemplate: '%{x}: %{y:.2f}%<extra>observed</extra>' },
            { x: MONTHS, y: summary.season_profile.map((s) => s.mean_pred * 100), type: 'scatter', mode: 'lines+markers', name: 'Model', line: { color: SERIES.fire, width: 2 }, marker: { size: 5 }, hovertemplate: '%{x}: %{y:.2f}%<extra>model</extra>' },
          ]}
          layout={{ showlegend: true, legend: { orientation: 'h', y: -0.3, font: { size: 10 } }, yaxis: { ticksuffix: '%' }, margin: { l: 44, r: 8, t: 6, b: 50 } }} />

        <Chart title="Test years: expected vs observed fires" subtitle="Temporal test, model trained on 2017–2022"
          height={160}
          data={[
            { x: summary.temporal_by_year.map((d) => String(d.year)), y: summary.temporal_by_year.map((d) => d.observed), type: 'bar', name: 'Observed', marker: { color: SERIES.reference } },
            { x: summary.temporal_by_year.map((d) => String(d.year)), y: summary.temporal_by_year.map((d) => d.expected), type: 'bar', name: 'Expected', marker: { color: SERIES.fire } },
          ]}
          layout={{ barmode: 'group', showlegend: true, legend: { orientation: 'h', y: -0.3, font: { size: 10 } }, margin: { l: 44, r: 8, t: 6, b: 50 } }} />

        <Chart title="By input group" subtitle="Sum of mean |SHAP|"
          height={190}
          data={[{ y: Object.keys(summary.group_importance).map((g) => GROUP_LABEL[g] ?? g), x: Object.values(summary.group_importance),
            type: 'bar', orientation: 'h', marker: { color: SERIES.fire }, hovertemplate: '%{x:.3f}<extra></extra>' }]}
          layout={{ margin: { l: 140, r: 8, t: 4, b: 24 } }} />

        <Chart title="What the model relies on" subtitle="Mean |SHAP|, top 15 inputs. Click a bar to see how it acts."
          height={380}
          data={[{ y: top.map((d) => d.label), x: top.map((d) => d.mean_abs_shap), type: 'bar', orientation: 'h',
            marker: { color: top.map((d) => (d.feature === activeFeature ? CN.emberSoft : SERIES.fire)) },
            customdata: top.map((d) => GROUP_LABEL[d.group]), hovertemplate: '%{x:.3f}<extra>%{customdata}</extra>' }]}
          layout={{ margin: { l: 230, r: 8, t: 4, b: 24 }, yaxis: { automargin: false, tickfont: { size: 10 } } }}
          onClick={(e: { points: { y: string }[] }) => {
            const hit = summary.importance.find((d) => d.label === e.points[0]?.y)
            if (hit && summary.dependence_features.includes(hit.feature)) setFeature(hit.feature)
          }} />

        {dep && activeFeature && (
          <Chart title={`How "${label[activeFeature]}" acts`} subtitle="Each dot is a hexagon-month (all fires and a sample of the rest). Above zero raises the chance."
            height={200}
            data={[{ x: dep.x, y: dep.shap, type: 'scatter', mode: 'markers', marker: { size: 4, color: SERIES.fire, opacity: 0.4 }, hovertemplate: '%{x}: %{y:.2f}<extra></extra>' }]}
            layout={{ shapes: [{ type: 'line', x0: 0, x1: 1, xref: 'paper', y0: 0, y1: 0, line: { color: INK.axis, width: 1 } }], yaxis: { title: { text: 'SHAP (log-odds)', font: { size: 10 } } }, margin: { l: 50, r: 8, t: 6, b: 30 } }} />
        )}
      </aside>

      <SeasonStrip profile={summary.season_profile} month={month} setMonth={setMonth} />
    </>
  )
}

/** Strip under the map: typical national chance by month; click to choose the month. */
function SeasonStrip({ profile, month, setMonth }: { profile: OccSummary['season_profile']; month: number; setMonth: (m: number) => void }) {
  const max = Math.max(...profile.map((p) => p.mean_pred), 1e-9)
  return (
    <footer className="timeline">
      <div className="tl-controls">
        <span className="chart-title">Season</span>
        <span className="muted small">Typical chance per hexagon by month. Click a month.</span>
        <div className="tl-readout"><span className="tl-date">{MONTHS[month - 1]}</span>
          <span className="muted">{fmtP(profile[month - 1]?.mean_pred)} per hexagon on average</span></div>
      </div>
      <div className="season-bars">
        {profile.map((p) => (
          <button key={p.month} className={p.month === month ? 'on' : ''} onClick={() => setMonth(p.month)} aria-label={`${MONTHS[p.month - 1]}: ${fmtP(p.mean_pred)}`}>
            <span style={{ height: `${Math.max(3, (p.mean_pred / max) * 100)}%` }} />
            <em>{MONTHS[p.month - 1]}</em>
          </button>
        ))}
      </div>
    </footer>
  )
}
