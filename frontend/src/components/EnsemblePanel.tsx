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

  return (
    <aside className={`panel right ${stale ? 'is-stale' : ''}`}>
      <h2>Burn probability <Prov kind="simulated" /></h2>
      {stale && <p className="small error">The scenario has changed since this ensemble ran.</p>}
      <p className="small">The same scenario run <b>{ens.n} times</b>, each with wind, humidity, the spread rate and the ignition point drawn
        from their uncertainty. The map shows how often each cell burned.</p>
      <div className="kpis">
        <Kpi label="Likely burned area (median)" value={fmtHa(a.p50)} />
        <Kpi label="Range, 10th–90th percentile" value={`${fmtHa(a.p10).replace(' ha', '')}–${fmtHa(a.p90)}`} />
      </div>

      <Chart title="Burned area over time" height={190}
        subtitle={`Band: 10th–90th percentile of ${ens.n} runs. Line: median.${single ? ' Dashed: the single run.' : ''}`}
        data={[
          { type: 'scatter', mode: 'lines', x: t, y: ens.series.p10, line: { width: 0 }, hoverinfo: 'skip' },
          { type: 'scatter', mode: 'lines', x: t, y: ens.series.p90, fill: 'tonexty', fillcolor: 'rgba(255,122,61,0.22)', line: { width: 0 },
            customdata: ens.series.p10, hovertemplate: '%{x:.1f} h: %{customdata:,.0f}–%{y:,.0f} ha<extra>10th–90th</extra>' },
          { type: 'scatter', mode: 'lines', x: t, y: ens.series.p50, line: { color: SERIES.fire, width: 2 }, hovertemplate: '%{x:.1f} h: %{y:,.0f} ha<extra>median</extra>' },
          ...(single ? [{ type: 'scatter', mode: 'lines', x: single.t_min.map((m) => m / 60), y: single.burned_ha, line: { color: CN.text, width: 1.2, dash: 'dash' },
            hovertemplate: '%{x:.1f} h: %{y:,.0f} ha<extra>single run</extra>' }] : []),
        ]}
        layout={{ xaxis: { ticksuffix: ' h', gridcolor: CN.borderSubtle, tickfont: { family: CN.fontMono, size: 10 } } }} />

      <h3 className="sub">Places that could be reached</h3>
      {ens.settlements.length === 0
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
      {ens.settlements.length > 8 && <p className="muted small">and {ens.settlements.length - 8} more.</p>}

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
          <li>Ignition point anywhere within {p.ignition_radius_m} m; spotting seed per run.</li>
          <li>Method: burn probability as in FSim (Finney et al. 2011); input-uncertainty ensembles for large fires as in Benali et al. (2016).</li>
        </ul>
      </details>
      <p className="muted small">Computed in {ens.elapsed_s} s on the {ens.grid_type === 'hex' ? 'H3 hexagon' : '100 m square'} grid.</p>
    </aside>
  )
})
