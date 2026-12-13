import { memo } from 'react'
import type { BackburnTiming, Intervention, SimResponse } from '../lib/types'
import { fmtClock } from '../lib/simRender'
import { INK, SERIES, fmt, fmtHa } from '../lib/style'
import { Chart } from './Chart'
import { Kpi, Prov } from './controls'

interface Props {
  result: SimResponse | null
  t: number
  start: string
  stale: boolean
  assumptions: string[]
  timing: { index: number; data: BackburnTiming } | null
  interventions: Intervention[]
}

const at = (series: number[], tMin: number[], t: number) => {
  const step = tMin[1] - tMin[0] || 10
  return series[Math.min(series.length - 1, Math.max(0, Math.floor(t / step)))] ?? 0
}

/** Memoised: Plotly redraws on every render, so this must only render when its inputs change. */
export const SimAnalytics = memo(function SimAnalytics({ result, t, start, stale, assumptions, timing, interventions }: Props) {
  if (!result) {
    return (
      <aside className="panel right">
        <h2>Live analytics <Prov kind="simulated" /></h2>
        <p className="muted">Place an ignition, set the weather and press <b>Run simulation</b>. Results animate on the map and
          the timeline below; these monitors follow the clock.</p>
        <h3>Assumptions</h3>
        <ul className="assumptions">{assumptions.map((a) => <li key={a}>{a}</li>)}</ul>
      </aside>
    )
  }
  const s = result.scenario.summary
  const b = result.baseline?.summary
  const tm = s.series.t_min
  const reached = s.settlements_reached.filter((r) => r.t_min <= t)
  const withIv = !!b
  const ff = s.firefighting
  const iv = interventions
  const cursor = { type: 'line', x0: t / 60, x1: t / 60, yref: 'paper', y0: 0, y1: 1, line: { color: INK.primary, width: 1 } }
  const hours = tm.map((m) => m / 60)

  return (
    <aside className="panel right">
      <h2>Live analytics <Prov kind="simulated" /></h2>
      {stale && <div className="notice">The scenario has changed since this run. Press Run again to update.</div>}
      {s.notes.map((n) => <div key={n} className="notice">{n}</div>)}
      {s.totals.reached_domain_edge && <div className="notice">The fire reached the edge of the simulated area, so totals are cut short. Enlarge the domain.</div>}

      <div className="kpis">
        <Kpi value={fmtHa(at(s.series.burned_ha, tm, t))} label={`Burned by ${fmtClock(t, start).rel}`}
          sub={b ? `${fmtHa(at(b.series.burned_ha, tm, t))} with nothing done` : undefined} />
        <Kpi value={fmtHa(at(s.series.active_ha, tm, t))} label="Actively burning (last 30 min)" />
        <Kpi value={fmt.format(at(s.series.population, tm, t))} label="People living in burned cells" sub={<>WorldPop <Prov kind="estimated" /></>} />
        <Kpi value={reached.length} label="Settlements reached" sub={reached.length ? reached.slice(-1)[0].name : undefined} />
      </div>

      <Chart
        title="Burned area over time"
        subtitle={withIv ? 'With your actions vs the same fire with nothing done' : 'Hectares, from ignition'}
        data={[
          b && { x: hours, y: b.series.burned_ha, type: 'scatter', mode: 'lines', name: 'Nothing done', line: { color: SERIES.reference, width: 2, dash: 'dash' }, hovertemplate: '%{y:,.0f} ha<extra>without</extra>' },
          { x: hours, y: s.series.burned_ha, type: 'scatter', mode: 'lines', name: withIv ? 'With your actions' : 'Burned area', line: { color: SERIES.fire, width: 2 }, hovertemplate: '%{y:,.0f} ha<extra></extra>' },
          withIv && { x: hours, y: s.series.backburn_ha, type: 'scatter', mode: 'lines', name: 'Of which backburn', line: { color: SERIES.mitigation, width: 1.5 }, hovertemplate: '%{y:,.0f} ha<extra>backburn</extra>' },
        ].filter(Boolean) as object[]}
        layout={{ shapes: [cursor], showlegend: withIv, legend: { orientation: 'h', y: -0.38, font: { size: 10 } }, xaxis: { title: { text: 'hours', font: { size: 10 } }, gridcolor: INK.grid }, margin: { l: 48, r: 8, t: 6, b: withIv ? 70 : 30 } }}
        height={withIv ? 214 : 170}
      />

      <Chart
        title="Front intensity"
        subtitle="90th percentile of newly burning cells, kW/m. Above 4,000 direct control is unlikely."
        data={[{ x: hours, y: s.series.intensity_p90, type: 'scatter', mode: 'lines', line: { color: SERIES.fire, width: 2 }, hovertemplate: '%{y:,.0f} kW/m<extra></extra>' }]}
        layout={{ shapes: [cursor, { type: 'line', x0: 0, x1: 1, xref: 'paper', y0: 4000, y1: 4000, line: { color: INK.axis, dash: 'dot', width: 1 } }] }}
        height={150}
      />

      {(ff || iv.length > 0) && (
        <>
          <h3>Did it hold? <Prov kind="simulated" /></h3>
          <ul className="small outcome-list">
            {iv.some((x) => x.type === 'firebreak') && (
              <li>{s.totals.firebreak_breaches === 0
                ? 'Firebreaks held: the fire did not cross them in this run.'
                : `The fire crossed a firebreak at ${s.totals.firebreak_breaches} point${s.totals.firebreak_breaches > 1 ? 's' : ''}.`}</li>
            )}
            {iv.some((x) => x.type === 'backburn') && (
              <li>{s.totals.backburn_escape_ha > 0
                ? `The backburn escaped its zone and burned ${fmtHa(s.totals.backburn_escape_ha)} outside it.`
                : `The backburn stayed inside its zone (${fmtHa(s.totals.backburn_ha)} burned on purpose).`}</li>
            )}
            {ff && (
              <li>Crews built {(ff.hand_line_km + ff.dozer_line_km).toFixed(1)} km of line ({ff.hand_line_km.toFixed(1)} km by hand, {ff.dozer_line_km.toFixed(1)} km by dozer){ff.line_crossed > 0
                ? `; the fire crossed it at ${ff.line_crossed} point${ff.line_crossed > 1 ? 's' : ''} where it grew beyond their reach.`
                : ', and the fire did not cross it.'}
                {ff.breaks_held_by_crews > 0 && ` Crews stopped ${ff.breaks_held_by_crews} crossing${ff.breaks_held_by_crews > 1 ? 's' : ''} of a firebreak.`}</li>
            )}
            <li>{s.totals.stopped_spreading
              ? `The fire stopped spreading at ${fmtClock(s.totals.last_spread_min, start).rel}.`
              : 'The fire was still spreading at the end of the run.'}</li>
          </ul>
          <p className="muted small">One run is one roll of the dice: breaching and escapes are chances. Use Burn probability to see how often each holds.</p>
        </>
      )}

      {result.deadlines && result.deadlines.length > 0 && (
        <>
          <h3>When the unchecked fire arrives</h3>
          <table className="top-fires">
            <tbody>
              {result.deadlines.map((d, i) => (
                <tr key={i}>
                  <td>{{ firebreak: 'Firebreak', prescribed_burn: 'Prescribed burn', backburn: 'Backburn line' }[d.type as Intervention['type']]} {i + 1}</td>
                  <td className="num">{d.baseline_arrival_min == null ? 'never reached' : fmtClock(d.baseline_arrival_min, start).rel}</td>
                  <td className="num muted">
                    {interventions[i]?.type === 'backburn' && d.baseline_arrival_min != null
                      ? (interventions[i] as { start_min: number }).start_min < d.baseline_arrival_min ? 'lit in time' : 'lit too late' : ''}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </>
      )}

      {timing && (
        <Chart
          title={`Backburn ${timing.index + 1}: when to light it?`}
          subtitle={`Total burned area by lighting time. Without this backburn: ${fmtHa(timing.data.without_backburn.burned_ha)}.`}
          data={[
            { x: timing.data.timings.map((d) => d.start_min / 60), y: timing.data.timings.map((d) => d.burned_ha), type: 'scatter', mode: 'lines+markers', marker: { size: 5 }, line: { color: SERIES.fire, width: 2 }, hovertemplate: 'light at %{x:.1f} h: %{y:,.0f} ha<extra></extra>' },
          ]}
          layout={{ shapes: [{ type: 'line', x0: 0, x1: 1, xref: 'paper', y0: timing.data.without_backburn.burned_ha, y1: timing.data.without_backburn.burned_ha, line: { color: SERIES.reference, dash: 'dot', width: 1.5 } }], xaxis: { title: { text: 'lighting time, hours after ignition', font: { size: 10 } }, gridcolor: INK.grid } }}
          height={170}
        />
      )}

      <h3>Settlements reached</h3>
      {s.settlements_reached.length === 0 ? <p className="muted small">No named settlement within 200 m of the burned area.</p> : (
        <table className="top-fires">
          <tbody>
            {s.settlements_reached.slice(0, 12).map((r) => (
              <tr key={r.name + r.t_min} className={r.t_min <= t ? '' : 'future-row'}>
                <td>{r.name} <span className="muted">{r.place}</span></td>
                <td className="num">{fmtClock(r.t_min, start).rel}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}

      <h3>Run totals</h3>
      <table className="top-fires">
        <thead><tr><th /><th className="num">{withIv ? 'With' : 'Run'}</th>{b && <th className="num">Nothing done</th>}</tr></thead>
        <tbody>
          <tr><td>Burned area</td><td className="num">{fmtHa(s.totals.burned_ha)}</td>{b && <td className="num">{fmtHa(b.totals.burned_ha)}</td>}</tr>
          <tr><td>People in burned cells</td><td className="num">{fmt.format(s.totals.population_in_burned_cells)}</td>{b && <td className="num">{fmt.format(b.totals.population_in_burned_cells)}</td>}</tr>
          <tr><td>Built-up land burned</td><td className="num">{fmtHa(s.totals.built_up_ha_burned)}</td>{b && <td className="num">{fmtHa(b.totals.built_up_ha_burned)}</td>}</tr>
          <tr><td>Max spread rate</td><td className="num">{s.totals.max_ros_m_min} m/min</td>{b && <td className="num">{b.totals.max_ros_m_min} m/min</td>}</tr>
          <tr><td>Max flame length</td><td className="num">{s.totals.max_flame_m} m</td>{b && <td className="num">{b.totals.max_flame_m} m</td>}</tr>
          <tr><td>Spot fires</td><td className="num">{s.totals.spot_fires}</td>{b && <td className="num">{b.totals.spot_fires}</td>}</tr>
          <tr><td>90th pct intensity</td><td className="num">{fmt.format(s.totals.p90_intensity_kw_m)} kW/m</td>{b && <td className="num">{fmt.format(b.totals.p90_intensity_kw_m)} kW/m</td>}</tr>
        </tbody>
      </table>
      <p className="muted small">Spread factor ×{result.ros_adj} · computed in {result.elapsed_s} s</p>

      <details>
        <summary className="muted">Assumptions and limits</summary>
        <ul className="assumptions">{assumptions.map((a) => <li key={a}>{a}</li>)}</ul>
      </details>
    </aside>
  )
})
