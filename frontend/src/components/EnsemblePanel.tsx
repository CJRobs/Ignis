import { memo } from 'react'
import type { EnsembleResponse } from '../lib/types'
import { CN, SERIES, fmtHa, pct } from '../lib/style'
import { Chart } from './Chart'
import { Kpi, Prov } from './controls'

interface Props {
  ens: EnsembleResponse
  single: { t_min: number[]; burned_ha: number[] } | null
  stale: boolean
}

const hm = (min: number) => `${Math.floor(min / 60)}h ${String(Math.round(min % 60)).padStart(2, '0')}m`

const FACTOR_NOTE: Record<string, string> = {
  'wind speed': 'ERA5 wind ×/÷ about 1.3',
  'wind direction': '± 20° (terrain channelling)',
  humidity: 'ERA5 humidity ×/÷ about 1.16',
  'spread factor': 'calibration error, from 173 replayed fires',
  'ignition point': 'anywhere within 250 m',
}

/** Results of a burn-probability ensemble: the range of outcomes, who is at risk, and what drives the spread. */
export const EnsemblePanel = memo(function EnsemblePanel({ ens, single, stale }: Props) {
  const a = ens.area_ha
  const v = ens.validation?.test
  const t = ens.series.t_min.map((m) => m / 60)
  const sens = [...ens.sensitivity].filter((s) => s.rho != null).sort((x, y) => Math.abs(y.rho!) - Math.abs(x.rho!))
  const p = ens.perturbations
  const cmp = ens.comparison
  const base = ens.baseline
  const o = ens.outcomes

  return (
    <aside className={`panel right ${stale ? 'is-stale' : ''}`}>
      <h2>Burn probability <Prov kind="simulated" /></h2>
      {stale && <p className="small error">The scenario has changed since this ensemble ran.</p>}
      <p className="small">The same scenario run <b>{ens.n} times</b>, each with wind, humidity, the spread rate and the ignition point drawn
        from their uncertainty. The map shows how often each cell burned.</p>
      <div className="kpis">
        <Kpi label={cmp ? 'Likely burned area, with your actions' : 'Likely burned area (median)'} value={fmtHa(a.p50)}
          sub={base ? `${fmtHa(base.area_ha.p50)} with nothing done` : undefined} />
        <Kpi label="Range, 10th–90th percentile" value={`${fmtHa(a.p10).replace(' ha', '')}–${fmtHa(a.p90)}`}
          sub={base ? `${fmtHa(base.area_ha.p10).replace(' ha', '')}–${fmtHa(base.area_ha.p90)} with nothing done` : undefined} />
      </div>

      {cmp && (
        <>
          <h3 className="sub">Do your actions work?</h3>
          <p className="small">Each run was repeated with nothing done, under the same weather and random draws, so the difference is the effect of your actions alone.</p>
          <div className="kpis">
            <Kpi label="Area saved (median run)" value={`${Math.round(cmp.saved_pct.p50)}%`} sub={`${fmtHa(cmp.saved_ha.p50)}; range ${Math.round(cmp.saved_pct.p10)}% to ${Math.round(cmp.saved_pct.p90)}%`} />
            <Kpi label="Runs made better / worse" value={`${pct(cmp.share_better)} / ${pct(cmp.share_worse)}`} sub="by more than half a hectare" />
          </div>
          <ul className="small outcome-list">
            {o.firebreak_breached != null && <li>The fire crossed a firebreak in <b>{pct(o.firebreak_breached)}</b> of runs.</li>}
            {o.backburn_escaped != null && <li>The backburn escaped its zone in <b>{pct(o.backburn_escaped)}</b> of runs.</li>}
            {o.line_km_p50 != null && <li>Crews built a median {o.line_km_p50.toFixed(1)} km of line; the fire crossed it in <b>{pct(o.line_crossed ?? 0)}</b> of runs.</li>}
            {base && <li>The fire stopped spreading before the end in {pct(o.stopped_spreading)} of runs with your actions, {pct(base.stopped_spreading)} with nothing done.</li>}
          </ul>
          {cmp.share_worse > 0.1 && <p className="small notice">Your actions made the outcome worse in {pct(cmp.share_worse)} of runs. A backburn adds burned area of its own and can escape; check the Change map.</p>}
        </>
      )}

      <Chart title="Burned area over time" height={190}
        subtitle={`Band: 10th–90th percentile of ${ens.n} runs. Line: median.${base ? ' Grey: the same runs with nothing done.' : ''}${single ? ' Dashed: the single run.' : ''}`}
        data={[
          { type: 'scatter', mode: 'lines', x: t, y: ens.series.p10, line: { width: 0 }, hoverinfo: 'skip' },
          { type: 'scatter', mode: 'lines', x: t, y: ens.series.p90, fill: 'tonexty', fillcolor: 'rgba(255,122,61,0.22)', line: { width: 0 },
            customdata: ens.series.p10, hovertemplate: '%{x:.1f} h: %{customdata:,.0f}–%{y:,.0f} ha<extra>10th–90th</extra>' },
          { type: 'scatter', mode: 'lines', x: t, y: ens.series.p50, line: { color: SERIES.fire, width: 2 }, hovertemplate: '%{x:.1f} h: %{y:,.0f} ha<extra>median</extra>' },
          ...(base ? [
            { type: 'scatter', mode: 'lines', x: t, y: base.series.p10, line: { width: 0 }, hoverinfo: 'skip' },
            { type: 'scatter', mode: 'lines', x: t, y: base.series.p90, fill: 'tonexty', fillcolor: 'rgba(160,160,160,0.16)', line: { width: 0 },
              customdata: base.series.p10, hovertemplate: '%{x:.1f} h: %{customdata:,.0f}–%{y:,.0f} ha<extra>nothing done</extra>' },
            { type: 'scatter', mode: 'lines', x: t, y: base.series.p50, line: { color: SERIES.reference, width: 1.5, dash: 'dot' }, hovertemplate: '%{x:.1f} h: %{y:,.0f} ha<extra>median, nothing done</extra>' },
          ] : []),
          ...(single ? [{ type: 'scatter', mode: 'lines', x: single.t_min.map((m) => m / 60), y: single.burned_ha, line: { color: CN.text, width: 1.2, dash: 'dash' },
            hovertemplate: '%{x:.1f} h: %{y:,.0f} ha<extra>single run</extra>' }] : []),
        ]}
        layout={{ xaxis: { ticksuffix: ' h', gridcolor: CN.borderSubtle, tickfont: { family: CN.fontMono, size: 10 } } }} />

      <h3 className="sub">Places that could be reached</h3>
      {cmp ? (cmp.settlements.length === 0
        ? <p className="muted small">No mapped settlement was reached in any run.</p>
        : (
          <table className="top-fires">
            <thead><tr><th>Place</th><th className="num">Nothing done</th><th className="num">Your actions</th></tr></thead>
            <tbody>
              {cmp.settlements.slice(0, 8).map((s) => (
                <tr key={s.name}><td>{s.name} <span className="muted small">{s.place}</span></td><td className="num">{pct(s.p_without)}</td><td className="num">{pct(s.p_with)}</td></tr>
              ))}
            </tbody>
          </table>
        )) : ens.settlements.length === 0
        ? <p className="muted small">No mapped settlement was reached in any run.</p>
        : (
          <table className="top-fires">
            <thead><tr><th>Place</th><th className="num">Chance</th><th className="num">Median time</th></tr></thead>
            <tbody>
              {ens.settlements.slice(0, 8).map((s) => (
                <tr key={s.name}><td>{s.name} <span className="muted small">{s.place}</span></td><td className="num">{pct(s.p)}</td><td className="num">{hm(s.t50_min)}</td></tr>
              ))}
            </tbody>
          </table>
        )}
      {!cmp && ens.settlements.length > 8 && <p className="muted small">and {ens.settlements.length - 8} more.</p>}

      <Chart title="What drives the range of outcomes" height={150}
        subtitle="Rank correlation of each varied input with the burned area across the runs. Longer bars matter more."
        data={[{
          type: 'bar', orientation: 'h', x: sens.map((s) => s.rho), y: sens.map((s) => s.factor),
          marker: { color: sens.map((s) => ((s.rho ?? 0) >= 0 ? SERIES.fire : SERIES.mitigation)) },
          customdata: sens.map((s) => FACTOR_NOTE[s.factor] ?? ''), hovertemplate: '%{y}: %{x:+.2f}<br>%{customdata}<extra></extra>',
        }]}
        layout={{ xaxis: { range: [-1, 1], zeroline: true, zerolinecolor: CN.borderStrong, gridcolor: CN.borderSubtle, tickfont: { family: CN.fontMono, size: 10 } },
          yaxis: { autorange: 'reversed', tickfont: { size: 10 } }, margin: { l: 96, r: 8, t: 6, b: 24 } }} />

      {v && (
        <>
          <h3 className="sub">How far to trust it <Prov kind="derived" /></h3>
          <p className="small">Tested on {v.n} mapped fires from 2023 on, which the calibration did not see:
            the real burned area fell inside the 10th–90th percentile range for <b>{pct(v.coverage_p10_p90)}</b> of them (a well-spread ensemble scores about 80%).
            The real fire was larger than the range for {pct(v.above_p90)} of fires and smaller for {pct(v.below_p10)}.
            The burn-probability map scored better than a single run on {pct(v.brier_better_share)} of fires (median Brier score {v.brier_ens_median.toFixed(3)} against {v.brier_det_median.toFixed(3)}; lower is better).</p>
          <p className="muted small">The area is right more often than the place: cells shown at 50% were inside the real perimeter
            about a quarter of the time. Read the map as a ranking of where fire is likelier, not as exact chances.</p>
        </>
      )}
      <details className="assumptions">
        <summary>What is varied</summary>
        <ul className="small">
          <li>Wind speed ×exp(N(0, {p.wind_speed_sigma_log})) and direction ±N(0, {p.wind_dir_sd_deg}°), held for the whole run.</li>
          <li>Relative humidity ×exp(N(0, {p.rh_sigma_log})), which sets dead fuel moisture.</li>
          <li>Spread-rate factor ×10^N(0, {p.spread_factor_sigma_log10}), sized so that the ensemble covers past fires (fitted on 2016–2022).</li>
          <li>Ignition point anywhere within {p.ignition_radius_m} m; random seed per run (spotting, firebreak and line breaching).</li>
          <li>Method: burn probability as in FSim (Finney et al. 2011); input-uncertainty ensembles for large fires as in Benali et al. (2016).</li>
        </ul>
      </details>
      <p className="muted small">Computed in {ens.elapsed_s} s on the {ens.grid_type === 'hex' ? 'H3 hexagon' : '100 m square'} grid.</p>
    </aside>
  )
})
