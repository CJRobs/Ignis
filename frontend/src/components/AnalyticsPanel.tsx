import type { Stats } from '../lib/types'
import { CN, MONTHS, SERIES, SIZE_CLASSES, SIZE_COLORS, fmt, fmtHa, pct, sizeClassOf, titleCase } from '../lib/style'
import { Chart } from './Chart'

interface Props {
  stats: Stats | null
  loading: boolean
  onFlyTo: (id: string, lon: number, lat: number) => void
}

function Kpi({ label, value, note }: { label: string; value: string; note?: string }) {
  return (
    <div className="kpi">
      <div className="kpi-label">{label}</div>
      <div className="kpi-value">{value}</div>
      {note && <div className="kpi-note">{note}</div>}
    </div>
  )
}

const hoverHa = '%{x}: %{y:,.0f} ha<br>%{customdata:,} fires<extra></extra>'

export function AnalyticsPanel({ stats, loading, onFlyTo }: Props) {
  if (!stats) return <aside className="panel right"><p className="muted">Loading…</p></aside>
  if (stats.fires === 0) {
    return <aside className="panel right"><h2>Selection</h2><p className="muted">No fires match these filters.</p></aside>
  }
  const s = stats as Required<Stats>
  const totalFires = s.fires
  const totalArea = s.area_ha

  // Share of fires vs share of burned area by size class: shows how concentrated damage is.
  const sizeShare = SIZE_CLASSES.map((c) => s.by_size_class.find((b) => b.key === c) ?? { key: c, fires: 0, area_ha: 0 })
  const sizeTicks = ['<30', '30–100', '100–500', '500–1k', '>1k']

  return (
    <aside className={`panel right ${loading ? 'is-loading' : ''}`}>
      <h2>Selection <span className="tag">filters applied</span></h2>
      <div className="kpis">
        <Kpi label="Fires mapped" value={fmt.format(totalFires)} />
        <Kpi label="Burned area" value={fmtHa(totalArea)} />
        <Kpi label="Fires ≥ 500 ha" value={fmt.format(s.large_fires_500ha)} />
        <Kpi
          label="Area from largest 10% of fires"
          value={s.top10pct_area_share != null ? pct(s.top10pct_area_share) : '–'}
        />
      </div>

      <Chart
        title="Share of fires vs share of burned area"
        subtitle="By fire size. A few large fires cause most of the damage."
        height={190}
        data={[
          {
            type: 'bar', name: 'Share of fires', x: sizeTicks,
            y: sizeShare.map((b) => b.fires / totalFires), marker: { color: SERIES.reference },
            hovertemplate: '%{x}: %{y:.0%} of fires<extra></extra>',
          },
          {
            type: 'bar', name: 'Share of burned area', x: sizeTicks,
            y: sizeShare.map((b) => b.area_ha / totalArea), marker: { color: SERIES.fire },
            hovertemplate: '%{x}: %{y:.0%} of burned area<extra></extra>',
          },
        ]}
        layout={{
          barmode: 'group', bargroupgap: 0.12, showlegend: true,
          legend: { orientation: 'h', y: 1.02, yanchor: 'bottom', x: 0, font: { size: 11 } },
          margin: { l: 44, r: 8, t: 30, b: 40 },
          xaxis: { tickangle: 0, fixedrange: true, title: { text: 'Fire size (ha)', font: { size: 11 } } },
          yaxis: { tickformat: '.0%', fixedrange: true, tickfont: { family: CN.fontMono, size: 10 } },
        }}
      />

      <Chart
        title="Burned area by year"
        subtitle="Low 2016 and 2018 totals may reflect EFFIS mapping coverage"
        data={[{
          type: 'bar', x: s.by_year.map((b) => b.key), y: s.by_year.map((b) => b.area_ha),
          customdata: s.by_year.map((b) => b.fires), marker: { color: SERIES.fire }, hovertemplate: hoverHa,
        }]}
        layout={{ xaxis: { dtick: 2, tickangle: 0, fixedrange: true } }}
      />

      <Chart
        title="Burned area by month of ignition"
        data={[{
          type: 'bar', x: s.by_month.map((b) => MONTHS[b.key - 1]), y: s.by_month.map((b) => b.area_ha),
          customdata: s.by_month.map((b) => b.fires), marker: { color: SERIES.fire }, hovertemplate: hoverHa,
        }]}
        layout={{ xaxis: { tickangle: 0, fixedrange: true, tickfont: { size: 10 } } }}
      />

      <Chart
        title="Burned area by county"
        height={260}
        data={[{
          type: 'bar', orientation: 'h',
          y: s.by_county.map((b) => b.key).reverse(), x: s.by_county.map((b) => b.area_ha).reverse(),
          customdata: s.by_county.map((b) => b.fires).reverse(), marker: { color: SERIES.fire },
          hovertemplate: '%{y}: %{x:,.0f} ha<br>%{customdata:,} fires<extra></extra>',
        }]}
        layout={{ margin: { l: 78, r: 8, t: 6, b: 28 } }}
      />

      <Chart
        title="Burned area by dominant land cover"
        subtitle="Land cover that made up most of each burned area (EFFIS)"
        height={220}
        data={[{
          type: 'bar', orientation: 'h',
          y: s.by_landcover.map((b) => titleCase(b.key)).reverse(), x: s.by_landcover.map((b) => b.area_ha).reverse(),
          customdata: s.by_landcover.map((b) => b.fires).reverse(), marker: { color: SERIES.fire },
          hovertemplate: '%{y}: %{x:,.0f} ha<br>%{customdata:,} fires<extra></extra>',
        }]}
        layout={{ margin: { l: 150, r: 8, t: 6, b: 28 } }}
      />

      <h3>Largest fires</h3>
      <table className="top-fires">
        <thead><tr><th>Date</th><th>Location</th><th className="num">Area</th></tr></thead>
        <tbody>
          {s.top_fires.map((f) => (
            <tr key={f.fire_id} onClick={() => onFlyTo(f.fire_id, f.lon, f.lat)} title="Show on map">
              <td>{f.date}</td>
              <td>{f.district ?? '?'}, {f.county ?? '–'}</td>
              <td className="num">
                <span className="swatch" style={{ background: SIZE_COLORS[sizeClassOf(f.area_ha)] }} />
                {fmtHa(f.area_ha)}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </aside>
  )
}
