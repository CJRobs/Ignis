import type { FireProps } from '../lib/types'
import { SIZE_COLORS, compass, fmt, fmtHa, titleCase } from '../lib/style'
import { WindArrow } from './controls'

const LANDCOVER = [
  'broadleaf_forest', 'coniferous_forest', 'mixed_forest', 'sclerophyllous_shrub',
  'transitional_woodland_shrub', 'other_natural', 'agricultural', 'artificial', 'other',
]

type Kind = 'observed' | 'derived' | 'estimated'
const KIND_TITLE: Record<Kind, string> = {
  observed: 'From a source dataset', derived: 'Computed by this platform', estimated: 'Reanalysis or model output',
}

function Row({ label, value, kind }: { label: string; value: React.ReactNode; kind: Kind }) {
  return (
    <tr>
      <th>{label}</th>
      <td>{value}</td>
      <td><span className={`prov ${kind}`} title={KIND_TITLE[kind]}>{kind}</span></td>
    </tr>
  )
}

const n1 = (v: number | null | undefined, unit = '') => (v == null ? '–' : `${Math.round(v * 10) / 10}${unit}`)

export function FireInspector({ fire, onClose, onSimulate, onImagery }: { fire: FireProps; onClose: () => void; onSimulate?: () => void; onImagery?: () => void }) {
  const lc = LANDCOVER.map((k) => ({ k, v: fire[`lc_${k}_pct`] ?? 0 })).filter((r) => r.v > 0).sort((a, b) => b.v - a.v)
  const flags = [
    fire.flag_outside_albania && 'Location falls outside Albania’s boundary (border or coastal fire)',
    fire.flag_zero_area && 'Reported area is 0 ha',
    fire.flag_area_mismatch && 'Reported and mapped area differ by more than 25%',
  ].filter(Boolean)

  return (
    <div className="inspector" role="dialog" aria-label="Fire details">
      <header>
        <span className="swatch" style={{ background: SIZE_COLORS[fire.size_class] }} />
        <div>
          <div className="insp-title">{fmtHa(fire.area_ha_reported)} fire</div>
          <div className="muted">{fire.fire_date} · {fire.district ?? '?'}, {fire.county ?? 'outside Albania'}</div>
        </div>
        <button className="close" onClick={onClose} aria-label="Close">×</button>
      </header>
      <table className="insp-table">
        <tbody>
          <Row label="Record" value={fire.fire_id} kind="observed" />
          <Row label="First mapped" value={fire.fire_date} kind="observed" />
          <Row label="Last mapped" value={fire.final_date} kind="observed" />
          <Row label="Mapped span" value={`≥ ${fire.duration_days} day${fire.duration_days > 1 ? 's' : ''}`} kind="derived" />
          <Row label="Burned area" value={fmtHa(fire.area_ha_reported)} kind="observed" />
          <Row label="Perimeter" value={`${fmt.format(fire.perimeter_km)} km`} kind="derived" />
          <Row label="County / district" value={`${fire.county ?? '–'} / ${fire.district ?? '–'}`} kind="derived" />
          <Row label="EFFIS label" value={`${fire.effis_commune ?? '–'}, ${fire.effis_province ?? '–'}`} kind="observed" />
          <Row label="In Natura 2000" value={fire.natura2000_pct != null ? `${Math.round(fire.natura2000_pct)}%` : '–'} kind="observed" />
        </tbody>
      </table>
      <div className="insp-section">Land cover burned <span className="prov observed">observed</span></div>
      {lc.length === 0 ? <p className="muted">Not recorded for this fire.</p> : lc.map(({ k, v }) => (
        <div key={k} className="lc-row">
          <span>{titleCase(k)}</span>
          <div className="lc-bar"><div style={{ width: `${v}%` }} /></div>
          <span className="num">{Math.round(v)}%</span>
        </div>
      ))}
      <div className="insp-section">Burn severity (Sentinel-2 dNBR) <span className="prov derived">derived</span></div>
      {fire.sev_dnbr_mean == null ? (
        <p className="muted small">{fire.area_ha_reported >= 100 && fire.year >= 2017
          ? 'No clear Sentinel-2 image before and after this fire.' : 'Computed for fires of 100 ha or more since 2017.'}</p>
      ) : (
        <>
          <div className="sev-bar" title="Share of the burned area by severity class">
            {([['high', '#7f0000'], ['moderate', '#e65100'], ['low', '#ffe0b2'], ['unburned', 'rgba(120,120,120,0.6)']] as const).map(([k, c]) => (
              <div key={k} style={{ width: `${fire[`sev_pct_${k}`] ?? 0}%`, background: c }} />
            ))}
          </div>
          <p className="small" style={{ margin: '4px 0' }}>
            {Math.round(fire.sev_pct_high ?? 0)}% high, {Math.round(fire.sev_pct_moderate ?? 0)}% moderate, {Math.round(fire.sev_pct_low ?? 0)}% low,
            {' '}{Math.round(fire.sev_pct_unburned ?? 0)}% unchanged · mean dNBR {fire.sev_dnbr_mean.toFixed(2)}
            <br /><span className="muted">Images {fire.sev_pre_date} → {fire.sev_post_date}. Shown on the map.</span>
          </p>
        </>
      )}

      <div className="insp-section">Fire-day weather (ERA5, ~25 km) <span className="prov estimated">estimated</span></div>
      {fire.fwi == null ? <p className="muted small">Not available (ERA5 lags a few days, or the fire is outside coverage).</p> : (
        <table className="insp-table">
          <tbody>
            <tr><th>Max temperature</th><td>{n1(fire.tmax_c, ' °C')}</td></tr>
            <tr><th>Min humidity</th><td>{n1(fire.rh_min_pct, '%')}</td></tr>
            <tr><th>Max wind</th><td><span className="row">{n1(fire.wind_max_kmh, ' km/h')} from {compass(fire.wind_dir_deg ?? 0)} <WindArrow fromDeg={fire.wind_dir_deg ?? 0} size={16} /></span></td></tr>
            <tr><th>Rain, prior 30 days</th><td>{n1(fire.precip_30d_mm, ' mm')} · {fire.days_since_rain ?? '–'} days since ≥1 mm</td></tr>
            <tr><th>Fire Weather Index</th><td>{n1(fire.fwi)} <span className="muted">(ISI {n1(fire.isi)}, BUI {n1(fire.bui)})</span></td></tr>
          </tbody>
        </table>
      )}

      {fire.p_large_spatial_oof != null && (
        <>
          <div className="insp-section">Model view <span className="prov estimated">estimated</span></div>
          <p className="small" style={{ margin: 0 }}>Predicted chance of reaching 100 ha: <b>{Math.round(fire.p_large_spatial_oof * 100)}%</b>
            {' '}· predicted size {fmtHa(fire.pred_area_ha_spatial_oof ?? 0)}<br />
            <span className="muted">From a model that never saw this area (spatial cross-validation). See the Drivers tab for why.</span></p>
        </>
      )}

      {flags.length > 0 && (
        <div className="insp-flags">{flags.map((f) => <div key={f as string}>⚠ {f}</div>)}</div>
      )}
      <div className="btn-stack">
        {onSimulate && fire.fwi != null && (
          <button className="btn primary block" onClick={onSimulate}>Replay in simulator with this fire’s real weather</button>
        )}
        {onImagery && (
          <button className="btn block" onClick={onImagery}>Satellite before / after</button>
        )}
      </div>
      <p className="insp-note">The ignition point is not recorded. The marker sits inside the burned area, not at ignition.</p>
    </div>
  )
}
