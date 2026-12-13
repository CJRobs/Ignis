import { useMemo } from 'react'
import type { FireFeature } from '../lib/types'
import { MONTHS, fmt, fmtHa } from '../lib/style'
import { Prov } from './controls'

interface Props {
  h: string
  areaKm2: number
  fires: FireFeature[]
  allFires: FireFeature[]
  onSelect: (id: string) => void
  onClose: () => void
}

/** The history of one H3 cell: how often it burns, when in the year, and its largest fires. */
export function HexCard({ h, areaKm2, fires, allFires, onSelect, onClose }: Props) {
  const d = useMemo(() => {
    const years = allFires.map((f) => f.properties.year)
    const y0 = Math.min(...years), y1 = Math.max(...years)
    const byYear = Array.from({ length: y1 - y0 + 1 }, (_, i) => ({ year: y0 + i, area: 0, fires: 0 }))
    const byMonth = Array.from({ length: 12 }, () => 0)
    for (const f of fires) {
      const p = f.properties
      const y = byYear[p.year - y0]
      if (y) { y.area += p.area_ha_reported; y.fires += 1 }
      byMonth[p.month - 1] += 1
    }
    const fireYears = byYear.filter((y) => y.fires > 0).map((y) => y.year)
    const gaps = fireYears.slice(1).map((y, i) => y - fireYears[i])
    const area = fires.reduce((s, f) => s + f.properties.area_ha_reported, 0)
    return {
      y0, y1, byYear, byMonth, fireYears, area,
      meanGap: gaps.length ? gaps.reduce((a, b) => a + b, 0) / gaps.length : null,
      top: [...fires].sort((a, b) => b.properties.area_ha_reported - a.properties.area_ha_reported).slice(0, 6),
      maxYear: Math.max(...byYear.map((y) => y.area), 1),
      maxMonth: Math.max(...byMonth, 1),
    }
  }, [fires, allFires])

  const span = d.y1 - d.y0 + 1
  const burnedShare = d.area / (areaKm2 * 100)

  return (
    <div className="hexcard" role="dialog" aria-label="Hexagon history">
      <header>
        <div>
          <div className="eyebrow">H3 cell · about {fmt.format(Math.round(areaKm2))} km²</div>
          <h3>{fmt.format(fires.length)} fire{fires.length === 1 ? '' : 's'} since {d.fireYears[0]} <Prov kind="derived" /></h3>
        </div>
        <button className="close" onClick={onClose} aria-label="Close">×</button>
      </header>

      <div className="hexcard-kpis">
        <div><span className="muted small">Burned</span><b>{fmtHa(d.area)}</b></div>
        <div><span className="muted small">Years with a fire</span><b>{d.fireYears.length} of {span}</b></div>
        <div><span className="muted small">Typical gap</span><b>{d.meanGap != null ? `${d.meanGap.toFixed(1)} yr` : 'once'}</b></div>
        <div title="Total burned area divided by the cell's area. Over 100% means parts burned more than once.">
          <span className="muted small">Burned ÷ cell</span><b>{burnedShare < 0.01 ? '<1%' : `${Math.round(burnedShare * 100)}%`}</b>
        </div>
      </div>

      <div className="hexcard-label small muted">Burned area by year (current filters)</div>
      <div className="bars years" aria-label="Burned area by year">
        {d.byYear.map((y) => (
          <div key={y.year} className={`bar ${y.fires ? 'has' : ''}`} title={`${y.year}: ${y.fires} fire${y.fires === 1 ? '' : 's'}, ${fmtHa(y.area)}`}>
            <span style={{ height: y.fires ? `${Math.max(8, Math.sqrt(y.area / d.maxYear) * 100)}%` : 0 }} />
          </div>
        ))}
      </div>
      <div className="bars-axis small muted"><span>{d.y0}</span><span>{d.y1}</span></div>

      <div className="hexcard-label small muted">Fires by month started</div>
      <div className="bars months" aria-label="Fires by month">
        {d.byMonth.map((n, i) => (
          <div key={i} className={`bar ${n ? 'has' : ''}`} title={`${MONTHS[i]}: ${n} fire${n === 1 ? '' : 's'}`}>
            <span style={{ height: n ? `${Math.max(8, (n / d.maxMonth) * 100)}%` : 0 }} />
          </div>
        ))}
      </div>
      <div className="bars-axis small muted months">{MONTHS.map((m) => <span key={m}>{m[0]}</span>)}</div>

      <div className="hexcard-label small muted">Largest fires here</div>
      <ul className="hexcard-fires">
        {d.top.map((f) => (
          <li key={f.properties.fire_id}>
            <button onClick={() => onSelect(f.properties.fire_id)}>
              <span>{f.properties.fire_date}</span><b>{fmtHa(f.properties.area_ha_reported)}</b>
            </button>
          </li>
        ))}
      </ul>
      <p className="muted small">A fire is counted in the cell that holds its centre. Cell {h}.</p>
    </div>
  )
}
