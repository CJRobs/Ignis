import { useEffect, useMemo, useState, type ReactNode } from 'react'
import { BitmapLayer, ScatterplotLayer } from '@deck.gl/layers'
import type { PickingInfo } from '@deck.gl/core'

import { api } from '../lib/api'
import type { FireFeature, MlFire, MlSummary, RasterMeta } from '../lib/types'
import { CN, INK, PROB_RAMP, SERIES, fmtHa, hexToRgb } from '../lib/style'
import { BaseMap } from './BaseMap'
import { Chart } from './Chart'
import { Prov } from './controls'

type Scheme = 'spatial' | 'temporal' | 'random'
const SCHEME_TEXT: Record<Scheme, string> = {
  spatial: 'Five folds grouped by 20 km blocks: the model is always tested on places it never saw.',
  temporal: 'Trained on 2016–2022, tested on 2023 onwards: the honest "next season" test.',
  random: 'Shuffled five-fold split. Shown only to expose how optimistic it is: neighbouring fires leak between folds.',
}
const GROUP_LABEL: Record<string, string> = { weather: 'Weather', fuel: 'Fuel / land cover', terrain: 'Terrain', human: 'Human access', history: 'Burn history', season: 'Season' }

// Ignis probability ramp, dark (low) to bright (high), five 20% bins.
const RAMP = PROB_RAMP.slice(2)
const probColor = (p: number) => hexToRgb(RAMP[Math.min(4, Math.floor(p * 5))], 220)

export function DriversView({ basemap, fires, header }: { basemap: string; fires: FireFeature[]; header?: ReactNode }) {
  const [ml, setMl] = useState<MlSummary | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [scheme, setScheme] = useState<Scheme>('spatial')
  const [feature, setFeature] = useState<string | null>(null)
  const [dep, setDep] = useState<{ x: number[]; shap: number[] } | null>(null)
  const [showRisk, setShowRisk] = useState(false)
  const [riskMeta, setRiskMeta] = useState<RasterMeta | null>(null)
  const [picked, setPicked] = useState<{ fire: FireFeature; ml: MlFire } | null>(null)

  useEffect(() => { api.mlSummary().then(setMl).catch((e) => setError(e.message)) }, [])
  const activeFeature = feature ?? ml?.importance[0].feature ?? null
  useEffect(() => { if (activeFeature) api.mlDependence(activeFeature).then(setDep).catch(() => setDep(null)) }, [activeFeature])
  useEffect(() => { if (showRisk && !riskMeta) api.rasterMeta('risk').then(setRiskMeta).catch((e) => setError(e.message)) }, [showRisk, riskMeta])

  const modelled = useMemo(() => fires.filter((f) => f.properties.p_large_spatial_oof != null), [fires])

  if (!ml) return <main className="centre"><div className="fatal muted">{error ?? 'Loading model results…'}</div></main>
  const m = ml.metrics[scheme]
  const featLabel = Object.fromEntries(ml.importance.map((d) => [d.feature, d.label]))
  const top = ml.importance.slice(0, 15).reverse()

  const layers = [
    showRisk && riskMeta && new BitmapLayer({ id: 'risk', image: api.rasterUrl('risk'), bounds: riskMeta.bounds, opacity: 0.85 }),
    !showRisk && new ScatterplotLayer<FireFeature>({
      id: 'oof', data: modelled, pickable: true, autoHighlight: true,
      getPosition: (f) => [f.properties.lon, f.properties.lat],
      getRadius: (f) => Math.sqrt((Math.max(f.properties.area_ha_reported, 1) * 1e4) / Math.PI),
      radiusUnits: 'meters', radiusMinPixels: 2.5, radiusMaxPixels: 40,
      getFillColor: (f) => probColor(f.properties.p_large_spatial_oof ?? 0),
      stroked: true, getLineColor: (f) => (f.properties.area_ha_reported >= ml.task.large_ha ? hexToRgb(CN.selection, 230) : hexToRgb(CN.surfaceApp, 200)),
      lineWidthUnits: 'pixels', getLineWidth: (f) => (f.properties.area_ha_reported >= ml.task.large_ha ? 1.5 : 1),
    }),
  ]

  const onPick = (info: PickingInfo) => {
    const f = info.object as FireFeature | undefined
    if (!f) { setPicked(null); return }
    api.mlFire(f.properties.fire_id).then((r) => setPicked({ fire: f, ml: r })).catch(() => setPicked(null))
  }

  return (
    <>
      <aside className="panel left">
        {header}
        <section>
          <h2>What drives large fires? <Prov kind="estimated" /></h2>
          <p className="small">For every fire EFFIS mapped since 2016, the model asks: given the weather that day, the land around
            the fire, the terrain, access and burn history, <b>did it reach {ml.task.large_ha} ha?</b> {Math.round(ml.task.positive_rate * 100)}% of
            the {ml.task.n_fires.toLocaleString('en-GB')} fires did.</p>
          <p className="small muted">CatBoost (gradient-boosted trees) is compared with a no-skill baseline and a simple
            fire-weather model ({ml.baseline_features.join(', ')}). SHAP values explain how the model uses each input.</p>
        </section>
        <section>
          <h2>Validation scheme</h2>
          <div className="segmented small">
            {(['spatial', 'temporal', 'random'] as Scheme[]).map((s) => (
              <button key={s} className={scheme === s ? 'on' : ''} onClick={() => setScheme(s)}>{s}</button>
            ))}
          </div>
          <p className="small muted">{SCHEME_TEXT[scheme]}</p>
        </section>
        <section>
          <h2>Map</h2>
          <div className="segmented small">
            <button className={!showRisk ? 'on' : ''} onClick={() => setShowRisk(false)}>Fires: predicted chance</button>
            <button className={showRisk ? 'on' : ''} onClick={() => setShowRisk(true)}>National risk layer</button>
          </div>
          <p className="small muted">
            {showRisk
              ? 'If a fire started in each 1 km cell on a typical July–August fire day, how likely is the model to call it large? This is not the chance of a fire starting.'
              : 'Each fire coloured by its out-of-fold predicted chance of reaching 100 ha (spatial validation: predicted by a model that never saw its area). White ring: actually reached 100 ha.'}
          </p>
        </section>
        <section>
          <h2>Read with care</h2>
          <ul className="assumptions">{ml.caveats.map((c) => <li key={c}>{c}</li>)}</ul>
        </section>
      </aside>

      <main className="centre">
        <BaseMap basemap={basemap} layers={layers} onPick={onPick}
          getTooltip={({ object }) => {
            const p = (object as FireFeature | undefined)?.properties
            return p ? { html: `<b>${fmtHa(p.area_ha_reported)}</b> · ${p.fire_date}<br/>predicted chance ≥${ml.task.large_ha} ha: ${Math.round((p.p_large_spatial_oof ?? 0) * 100)}%`, className: 'map-tooltip' } : null
          }}>
          <div className="map-legend">
            <div className="legend-title">{showRisk ? 'Modelled chance a fire here becomes large' : `Predicted chance of ≥ ${ml.task.large_ha} ha`} <Prov kind="estimated" /></div>
            {RAMP.map((c, i) => (
              <div key={c} className="legend-row"><span className="swatch" style={{ background: c }} />{i * 20}–{i * 20 + 20}%</div>
            ))}
            {!showRisk && <div className="legend-row"><span className="swatch ring" style={{ borderColor: CN.selection }} />Reached {ml.task.large_ha} ha</div>}
          </div>
          {picked && (
            <div className="inspector">
              <header>
                <div>
                  <div className="insp-title">{fmtHa(picked.fire.properties.area_ha_reported)} fire</div>
                  <div className="muted">{picked.fire.properties.fire_date} · {picked.fire.properties.county ?? '–'}</div>
                </div>
                <button className="close" onClick={() => setPicked(null)} aria-label="Close">×</button>
              </header>
              <p className="small">Predicted chance of ≥ {ml.task.large_ha} ha: <b>{Math.round(picked.ml.p_large_spatial_oof * 100)}%</b> <Prov kind="estimated" /><br />
                <span className="muted">Out-of-fold: predicted without this area in training.</span></p>
              <div className="insp-section">Biggest influences on the prediction (SHAP)</div>
              {picked.ml.top_shap.map((s) => (
                <div key={s.feature} className="shap-row">
                  <span>{s.label}<br /><span className="muted small">{s.value == null ? 'missing' : s.value.toLocaleString('en-GB')}</span></span>
                  <div className="shap-bar">
                    <div style={{ [s.shap >= 0 ? 'left' : 'right']: '50%', width: `${Math.min(50, Math.abs(s.shap) * 25)}%`, background: s.shap >= 0 ? SERIES.fire : SERIES.mitigation }} />
                  </div>
                  <span className="num small">{s.shap >= 0 ? '+' : ''}{s.shap.toFixed(2)}</span>
                </div>
              ))}
              <p className="insp-note">Ember pushes towards "large", blue away from it (log-odds). From the model fitted on all fires.</p>
            </div>
          )}
        </BaseMap>
      </main>

      <aside className="panel right">
        <h2>Skill on unseen data ({scheme})</h2>
        <p className="small muted">{m.n_test.toLocaleString('en-GB')} test fires, {Math.round(m.positive_rate * 100)}% large. AUC: 0.5 = coin toss, 1 = perfect.
          Average precision: compare with the {Math.round(m.positive_rate * 100)}% base rate.</p>
        <table className="top-fires metrics">
          <thead><tr><th>Will it reach {ml.task.large_ha} ha?</th><th className="num">AUC</th><th className="num">Avg prec.</th><th className="num">Brier</th></tr></thead>
          <tbody>
            {(['prev', 'lin', 'cat'] as const).map((k) => (
              <tr key={k} className={k === 'cat' ? 'em' : ''}><td>{m[k].label}</td><td className="num">{m[k].roc_auc?.toFixed(3)}</td>
                <td className="num">{m[k].avg_precision?.toFixed(3)}</td><td className="num">{m[k].brier?.toFixed(3)}</td></tr>
            ))}
          </tbody>
        </table>
        <table className="top-fires metrics">
          <thead><tr><th>How big? (log₁₀ ha)</th><th className="num">MAE</th><th className="num">Spearman</th></tr></thead>
          <tbody>
            {(['reg_median', 'reg_lin', 'reg_cat'] as const).map((k) => (
              <tr key={k} className={k === 'reg_cat' ? 'em' : ''}><td>{m[k].label}</td><td className="num">{m[k].mae_log10?.toFixed(3)}</td>
                <td className="num">{m[k].spearman?.toFixed(3)}</td></tr>
            ))}
          </tbody>
        </table>
        <p className="small muted">An MAE of 0.3 in log₁₀ means predictions are typically off by a factor of 2.</p>

        <Chart
          title="AUC by validation scheme"
          subtitle="CatBoost (ember) vs fire-weather baseline (grey)"
          data={[
            { x: ['random', 'spatial', 'temporal'], y: (['random', 'spatial', 'temporal'] as const).map((s) => ml.metrics[s].lin.roc_auc), type: 'bar', name: 'Fire-weather logistic', marker: { color: SERIES.reference }, hovertemplate: '%{y:.3f}<extra>fire-weather</extra>' },
            { x: ['random', 'spatial', 'temporal'], y: (['random', 'spatial', 'temporal'] as const).map((s) => ml.metrics[s].cat.roc_auc), type: 'bar', name: 'CatBoost', marker: { color: SERIES.fire }, hovertemplate: '%{y:.3f}<extra>CatBoost</extra>' },
          ]}
          layout={{ barmode: 'group', yaxis: { range: [0.5, 1], gridcolor: INK.grid }, showlegend: true, legend: { orientation: 'h', y: -0.25, font: { size: 10 } }, margin: { l: 40, r: 8, t: 6, b: 50 } }}
          height={190}
        />

        <Chart
          title="What the model relies on"
          subtitle="Mean |SHAP|, top 15 inputs. Click a bar to see how it acts."
          data={[{
            y: top.map((d) => d.label), x: top.map((d) => d.mean_abs_shap), type: 'bar', orientation: 'h',
            marker: { color: top.map((d) => (d.feature === activeFeature ? CN.emberSoft : SERIES.fire)) },
            customdata: top.map((d) => GROUP_LABEL[d.group]), hovertemplate: '%{x:.3f}<extra>%{customdata}</extra>',
          }]}
          layout={{ margin: { l: 190, r: 8, t: 4, b: 24 }, yaxis: { automargin: false, tickfont: { size: 10 } } }}
          height={360}
          onClick={(e: { points: { y: string }[] }) => {
            const hit = ml.importance.find((d) => d.label === e.points[0]?.y)
            if (hit) setFeature(hit.feature)
          }}
        />

        <Chart
          title="By input group"
          subtitle="Sum of mean |SHAP|"
          data={[{
            y: Object.keys(ml.group_importance).map((g) => GROUP_LABEL[g]), x: Object.values(ml.group_importance),
            type: 'bar', orientation: 'h', marker: { color: SERIES.fire }, hovertemplate: '%{x:.3f}<extra></extra>',
          }]}
          layout={{ margin: { l: 110, r: 8, t: 4, b: 24 } }}
          height={170}
        />

        {dep && activeFeature && (
          <Chart
            title={`How "${featLabel[activeFeature]}" acts`}
            subtitle="Each dot is a fire. Above zero pushes towards large. A pattern, not a cause."
            data={[{ x: dep.x, y: dep.shap, type: 'scatter', mode: 'markers', marker: { size: 4, color: SERIES.fire, opacity: 0.45 }, hovertemplate: '%{x}: %{y:.2f}<extra></extra>' }]}
            layout={{ shapes: [{ type: 'line', x0: 0, x1: 1, xref: 'paper', y0: 0, y1: 0, line: { color: INK.axis, width: 1 } }], yaxis: { title: { text: 'SHAP (log-odds)', font: { size: 10 } }, gridcolor: INK.grid }, margin: { l: 50, r: 8, t: 6, b: 30 } }}
            height={200}
          />
        )}
      </aside>

      <footer className="timeline drivers-foot">
        <div className="small"><b>How to read this.</b> SHAP splits each prediction into contributions from each input. Large values mean the model leans
          on that input; they do not mean that changing it would change real fires. The spatial and temporal scores are the
          ones to trust; the random split is shown so you can see how much it flatters.</div>
      </footer>
    </>
  )
}
