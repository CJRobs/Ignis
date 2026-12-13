import { memo, useEffect, useMemo, useState } from 'react'
import { H3HexagonLayer } from '@deck.gl/geo-layers'
import type { PickingInfo } from '@deck.gl/core'

import { api } from '../lib/api'
import type { Meta, Trend, Trends } from '../lib/types'
import { CN, MONTHS, SERIES, YEAR_RAMP, fmt, fmtHa, hexToRgb } from '../lib/style'
import { BaseMap } from './BaseMap'
import { Chart } from './Chart'
import { Prov } from './controls'

interface Props {
  basemap: string
  meta: Meta
}

type Strength = 'clear' | 'weak' | 'none'
const strength = (t: Trend | null | undefined): Strength => (!t ? 'none' : t.p < 0.05 ? 'clear' : t.p < 0.1 ? 'weak' : 'none')
const STRENGTH_LABEL: Record<Strength, string> = { clear: 'clear trend', weak: 'weak evidence', none: 'no clear trend' }
const pval = (p: number | null | undefined) => (p == null ? '' : p < 0.001 ? 'p < 0.001' : `p = ${p.toFixed(p < 0.01 ? 3 : 2)}`)
const signed = (v: number, digits = 0) => `${v >= 0 ? '+' : '−'}${Math.abs(v).toFixed(digits)}`
const mean = (a: (number | null)[]) => { const v = a.filter((x): x is number => x != null); return v.length ? v.reduce((s, x) => s + x, 0) / v.length : NaN }

/** Day of year to a short date, e.g. 197 → "16 Jul". */
const doyLabel = (doy: number) => new Date(Date.UTC(2021, 0, Math.round(doy))).toLocaleDateString('en-GB', { day: 'numeric', month: 'short', timeZone: 'UTC' })
const MONTH_STARTS = [152, 182, 213, 244, 274, 305]

/** The Theil-Sen line over the trend's own years, as a dashed Plotly trace. */
function trendTrace(t: Trend | null | undefined, name = 'Trend', color: string = CN.text, yaxis?: string) {
  if (!t) return null
  const xs = [t.first, t.last]
  return {
    type: 'scatter', mode: 'lines', name, x: xs, y: xs.map((x) => t.intercept + (t.per_decade / 10) * x),
    line: { color, width: 1.5, dash: 'dash' }, hoverinfo: 'skip', ...(yaxis ? { yaxis } : {}),
  }
}

interface Finding { key: string; text: string; s: Strength; note?: string }

function findings(d: Trends): Finding[] {
  const t = d.trends
  const out: Finding[] = []
  const a = d.annual
  if (t.modis_events) {
    const m = mean(a.modis_events)
    const r = (t.modis_events.per_decade / m) * 100
    out.push({ key: 'activity', s: strength(t.modis_events),
      text: `Satellite fire days ${r >= 0 ? 'rose' : 'fell'} by about ${Math.abs(r).toFixed(0)}% per decade, ${t.modis_events.first}–${t.modis_events.last}.`,
      note: `MODIS hexagon-days with a detection; ${pval(t.modis_events.p)}` })
  }
  if (t.effis_area) {
    const f = 10 ** t.effis_area.per_decade
    out.push({ key: 'area', s: strength(t.effis_area),
      text: `Mapped burned area ${f >= 1 ? `grew about ×${f.toFixed(1)}` : `shrank to about ×${f.toFixed(2)}`} per decade, ${t.effis_area.first}–${t.effis_area.last}.`,
      note: `EFFIS, log scale, only ${t.effis_area.n} seasons; ${pval(t.effis_area.p)}` })
  }
  if (d.weather?.rho_area != null) {
    const r = d.weather.rho_area
    out.push({ key: 'weather', s: (d.weather.p_area ?? 1) < 0.05 ? 'clear' : (d.weather.p_area ?? 1) < 0.1 ? 'weak' : 'none',
      text: `Summer fire weather ${Math.abs(r) >= 0.6 ? 'largely sets' : Math.abs(r) >= 0.3 ? 'partly sets' : 'barely tracks'} how much burns: rank correlation ${r.toFixed(2)} between June–September FWI and the year's burned area.`,
      note: `${d.weather.years.length} seasons; ${pval(d.weather.p_area)}; weather is the national average` })
  }
  if (t.season_start && t.season_end) {
    const s0 = t.season_start.per_decade, s1 = t.season_end.per_decade
    out.push({ key: 'season', s: strength(t.season_start.p < t.season_end.p ? t.season_start : t.season_end),
      text: `The summer season now starts ${Math.abs(s0).toFixed(0)} days ${s0 >= 0 ? 'later' : 'earlier'} and ends ${Math.abs(s1).toFixed(0)} days ${s1 >= 0 ? 'later' : 'earlier'} per decade.`,
      note: `Days by which 10% and 90% of May–November detections had happened; start ${pval(t.season_start.p)}, end ${pval(t.season_end.p)}` })
  }
  if (t.night_share) {
    out.push({ key: 'night', s: strength(t.night_share),
      text: `Night-time burning: ${signed(t.night_share.per_decade * 100, 1)} percentage points of detections per decade.`,
      note: `Fires still burning at night point to drier nights and harder control; ${pval(t.night_share.p)}` })
  }
  if (t.reburn) {
    const r = mean(d.where.reburn_share)
    out.push({ key: 'reburn', s: strength(t.reburn),
      text: `About ${Math.round(r * 100)}% of each year's detections fall in a 5 km² cell that already burned in the previous five years (${signed(t.reburn.per_decade * 100, 0)} points per decade).`,
      note: pval(t.reburn.p) })
  }
  const wk = d.weekday
  if (wk.p_effis != null) {
    const avg = wk.effis.reduce((s, x) => s + x, 0) / 7
    const i = wk.effis.indexOf(Math.max(...wk.effis))
    out.push({ key: 'weekday', s: wk.p_effis < 0.05 ? 'clear' : wk.p_effis < 0.1 ? 'weak' : 'none',
      text: `${['Mondays', 'Tuesdays', 'Wednesdays', 'Thursdays', 'Fridays', 'Saturdays', 'Sundays'][i]} see ${Math.round((wk.effis[i] / avg - 1) * 100)}% more mapped fires than an average day.`,
      note: `Weather has no weekly cycle, so this is a human signature; ${pval(wk.p_effis)}` })
  }
  if (t.elevation) {
    out.push({ key: 'elev', s: strength(t.elevation),
      text: `Detections moved ${Math.abs(t.elevation.per_decade).toFixed(0)} m ${t.elevation.per_decade >= 0 ? 'uphill' : 'downhill'} per decade (median cell elevation).`,
      note: pval(t.elevation.p) })
  }
  return out
}

/** Year-by-month grid drawn with plain cells: brighter is more. */
function Calendar({ rows, years, label, fmtValue }: { rows: number[][]; years: number[]; label: string; fmtValue: (v: number) => string }) {
  const max = Math.max(1, ...rows.flat())
  return (
    <div className="cal" role="img" aria-label={label}>
      <div className="cal-head"><span />{MONTHS.map((m) => <span key={m}>{m[0]}</span>)}</div>
      {rows.map((r, i) => (
        <div key={years[i]} className="cal-row">
          <span className="cal-year">{years[i]}</span>
          {r.map((v, j) => {
            const k = v > 0 ? Math.min(YEAR_RAMP.length - 1, Math.floor((Math.log1p(v) / Math.log1p(max)) * YEAR_RAMP.length)) : -1
            return <span key={j} className="cal-cell" title={`${MONTHS[j]} ${years[i]}: ${fmtValue(v)}`}
              style={{ background: k < 0 ? 'var(--cn-surface-raised)' : YEAR_RAMP[k] }} />
          })}
        </div>
      ))}
    </div>
  )
}

const ChangeMap = memo(function ChangeMap({ basemap, d }: { basemap: string; d: Trends }) {
  const [e0, e1] = d.periods.early, [l0, l1] = d.periods.late
  // log2 of the per-year rate ratio, with half a detection per year added so empty cells stay finite.
  const ratio = (c: Trends['change'][number]) => Math.log2((c.late + 0.5) / (c.early + 0.5))
  const color = (c: Trends['change'][number]) => {
    const r = Math.max(-2, Math.min(2, ratio(c))) / 2
    const base = hexToRgb(r >= 0 ? CN.ember : CN.cool)
    const k = Math.abs(r)
    const bg = hexToRgb(CN.surfaceRaised)
    return [0, 1, 2].map((i) => Math.round(bg[i] + (base[i] - bg[i]) * (0.25 + 0.75 * k))).concat(205) as [number, number, number, number]
  }
  const layers = [
    new H3HexagonLayer<Trends['change'][number]>({
      id: 'change', data: d.change, getHexagon: (c) => c.h, extruded: false, highPrecision: false, pickable: true,
      autoHighlight: true, highlightColor: hexToRgb(CN.selection, 70), getFillColor: color,
      stroked: true, lineWidthUnits: 'pixels', getLineColor: hexToRgb(CN.surfaceApp, 120), getLineWidth: 0.5,
    }),
  ]
  const tooltip = ({ object }: PickingInfo) => {
    const c = object as Trends['change'][number] | undefined
    if (!c) return null
    const r = 2 ** ratio(c)
    return { html: `<b>${r >= 1 ? `×${r.toFixed(1)}` : `÷${(1 / r).toFixed(1)}`}</b> satellite detections a year<br/>${e0}–${e1}: ${c.early.toFixed(1)} · ${l0}–${l1}: ${c.late.toFixed(1)}`, className: 'map-tooltip' }
  }
  return (
    <BaseMap basemap={basemap} layers={layers} getTooltip={tooltip} initialView={{ longitude: 20.05, latitude: 41.2, zoom: 6.9 }}>
      <div className="map-legend">
        <div className="legend-title">Change in detections a year <Prov kind="derived" /></div>
        <div className="legend-ramp">
          <div className="ramp" style={{ background: `linear-gradient(90deg, ${CN.cool}, ${CN.surfaceRaised}, ${CN.ember})` }} />
          <div className="ramp-labels"><span>÷4</span><span>same</span><span>×4</span></div>
        </div>
        <div className="muted small legend-note">MODIS, {l0}–{l1} against {e0}–{e1}, per 36 km² cell with 3 or more detections.</div>
      </div>
    </BaseMap>
  )
})

export function TrendsView({ basemap, meta }: Props) {
  const [county, setCounty] = useState<string | null>(null)
  const [d, setD] = useState<Trends | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [cal, setCal] = useState<'modis' | 'effis'>('modis')
  const [loadedFor, setLoadedFor] = useState<string | null | undefined>(undefined)

  useEffect(() => {
    let live = true
    api.trends(county)
      .then((r) => { if (live) { setD(r); setError(null); setLoadedFor(county) } })
      .catch((e) => { if (live) { setError(e.message); setLoadedFor(county) } })
    return () => { live = false }
  }, [county])
  const loading = loadedFor !== county

  const list = useMemo(() => (d ? findings(d) : []), [d])

  const where = county ?? 'Albania'
  return (
    <>
      <aside className="panel left">
        <section>
          <h2>What is changing? <Prov kind="derived" /></h2>
          <p className="small">Twenty-five years of satellite fire detections, ten seasons of mapped fires and their fire weather,
            read as time series. Each line states the trend and how sure it is.</p>
          <label className="field">
            <span>Area</span>
            <select value={county ?? ''} onChange={(e) => setCounty(e.target.value || null)}>
              <option value="">All of Albania</option>
              {meta.counties.map((c) => <option key={c} value={c}>{c}</option>)}
            </select>
          </label>
          {d && <p className="muted small">{fmt.format(d.counts.modis)} MODIS and {fmt.format(d.counts.viirs)} VIIRS detections, {fmt.format(d.counts.effis)} mapped fires in {where}.</p>}
        </section>
        <section className={loading ? 'is-loading' : ''}>
          <h2>Key findings</h2>
          {error && <p className="small error">{error}</p>}
          <ul className="findings">
            {list.map((f) => (
              <li key={f.key} className={`finding ${f.s}`}>
                <span className={`finding-tag ${f.s}`}>{STRENGTH_LABEL[f.s]}</span>
                <p>{f.text}</p>
                {f.note && <p className="muted small">{f.note}</p>}
              </li>
            ))}
          </ul>
          <p className="muted small">Trends are Theil-Sen slopes; the strength label is the Mann-Kendall test
            (clear: p &lt; 0.05, weak: p &lt; 0.1). With 10 to 25 years, “no clear trend” often means “not enough years yet”, not “no change”.</p>
        </section>
      </aside>

      <main className={`trends-board ${loading ? 'is-loading' : ''}`}>
        {!d ? <p className="muted">{error ?? 'Loading trends…'}</p> : <Board d={d} basemap={basemap} cal={cal} setCal={setCal} />}
      </main>
    </>
  )
}

const Board = memo(function Board({ d, basemap, cal, setCal }: { d: Trends; basemap: string; cal: 'modis' | 'effis'; setCal: (c: 'modis' | 'effis') => void }) {
  const a = d.annual
  const t = d.trends
  const yr = { dtick: 2, tickformat: 'd' }
  const pctAxis = { tickformat: '.0%' }

  const wk = d.weekday
  const norm = (v: number[]) => { const m = v.reduce((s, x) => s + x, 0) / v.length; return v.map((x) => x / m - 1) }

  return (
    <div className="board">
      <div className="card board-map">
        <div className="chart-title">Where satellite fire activity changed</div>
        <div className="chart-subtitle">Ember: more detections a year in {d.periods.late[0]}–{d.periods.late[1]} than in {d.periods.early[0]}–{d.periods.early[1]}. Blue: fewer.</div>
        <div className="board-map-wrap"><ChangeMap basemap={basemap} d={d} /></div>
      </div>

      <div className="card">
        <Chart title="Satellite fire activity, by year" height={220}
          subtitle={`MODIS hexagon-days with a fire (bars) and the Theil-Sen trend. ${STRENGTH_LABEL[strength(t.modis_events)]}, ${pval(t.modis_events?.p)}. VIIRS (grey, from 2012) sees more small fires, so it is shown but not used for trends.`}
          data={[
            { type: 'bar', name: 'MODIS fire days', x: a.years, y: a.modis_events, marker: { color: SERIES.fire }, hovertemplate: '%{x}: %{y:,} fire days<extra></extra>' },
            { type: 'scatter', mode: 'lines+markers', name: 'VIIRS detections ÷10', x: a.years, y: a.viirs.map((v) => (v == null ? null : v / 10)),
              line: { color: SERIES.reference, width: 1.2 }, marker: { size: 4 }, hovertemplate: '%{x}: VIIRS %{customdata:,} detections<extra></extra>', customdata: a.viirs },
            trendTrace(t.modis_events),
          ].filter(Boolean) as object[]}
          layout={{ xaxis: yr }} />
      </div>

      <div className="card">
        <Chart title="Mapped burned area, by year" height={220}
          subtitle={`EFFIS perimeters on a log scale, with fires of 500 ha or more (line, right axis). ${STRENGTH_LABEL[strength(t.effis_area)]}, ${pval(t.effis_area?.p)}.`}
          data={[
            { type: 'bar', name: 'Burned area', x: a.effis_years, y: a.effis_area, marker: { color: SERIES.fire }, customdata: a.effis_fires,
              hovertemplate: '%{x}: %{y:,.0f} ha from %{customdata} fires<extra></extra>' },
            { type: 'scatter', mode: 'lines+markers', name: 'Fires ≥ 500 ha', x: a.effis_years, y: a.effis_large, yaxis: 'y2',
              line: { color: SERIES.reference, width: 1.2 }, marker: { size: 5 }, hovertemplate: '%{x}: %{y} fires ≥ 500 ha<extra></extra>' },
          ]}
          layout={{ xaxis: { dtick: 1, tickformat: 'd' }, yaxis: { type: 'log', dtick: 1, exponentformat: 'none', separatethousands: true, gridcolor: CN.borderSubtle, tickfont: { family: CN.fontMono, size: 10 } },
            yaxis2: { overlaying: 'y', side: 'right', showgrid: false, tickmode: 'auto', nticks: 5, tickfont: { family: CN.fontMono, size: 10 }, rangemode: 'tozero' }, margin: { l: 44, r: 30, t: 6, b: 28 } }} />
      </div>

      <div className="card">
        <div className="chart-head">
          <div>
            <div className="chart-title">The fire calendar</div>
            <div className="chart-subtitle">{cal === 'modis' ? 'MODIS detections' : 'EFFIS burned area'} by year and month. Brighter is more (log scale).</div>
          </div>
          <div className="segmented small">
            <button className={cal === 'modis' ? 'on' : ''} onClick={() => setCal('modis')}>Satellite</button>
            <button className={cal === 'effis' ? 'on' : ''} onClick={() => setCal('effis')}>Mapped area</button>
          </div>
        </div>
        {cal === 'modis'
          ? <Calendar rows={d.calendar.modis} years={d.calendar.years} label="MODIS detections by year and month" fmtValue={(v) => `${fmt.format(v)} detections`} />
          : <Calendar rows={d.calendar.effis_area} years={d.calendar.effis_years} label="EFFIS burned area by year and month" fmtValue={fmtHa} />}
      </div>

      <div className="card">
        <Chart title="When the summer season runs" height={240}
          subtitle={`Bars span the days by which 10% and 90% of each year's May–November detections had happened; the dot is the midpoint. Start ${signed(t.season_start?.per_decade ?? 0)} days a decade (${pval(t.season_start?.p)}), end ${signed(t.season_end?.per_decade ?? 0)} (${pval(t.season_end?.p)}).`}
          data={[
            { type: 'bar', x: d.season.map((s) => s.year), y: d.season.map((s) => s.end - s.start), base: d.season.map((s) => s.start),
              marker: { color: CN.emberTint, line: { color: SERIES.fire, width: 1 } }, customdata: d.season.map((s) => [doyLabel(s.start), doyLabel(s.end), s.n]),
              hovertemplate: '%{x}: %{customdata[0]} to %{customdata[1]}<br>%{customdata[2]:,} detections<extra></extra>' },
            { type: 'scatter', mode: 'markers', x: d.season.map((s) => s.year), y: d.season.map((s) => s.peak), marker: { color: SERIES.fire, size: 6 },
              customdata: d.season.map((s) => doyLabel(s.peak)), hovertemplate: '%{x}: half by %{customdata}<extra></extra>' },
            trendTrace(t.season_start, 'Start trend'), trendTrace(t.season_end, 'End trend'),
          ].filter(Boolean) as object[]}
          layout={{ xaxis: yr, yaxis: { tickvals: MONTH_STARTS, ticktext: MONTH_STARTS.map(doyLabel), gridcolor: CN.borderSubtle, tickfont: { family: CN.fontMono, size: 10 } }, margin: { l: 50, r: 8, t: 6, b: 28 } }} />
      </div>

      <div className="card">
        <Chart title="Burning through the night" height={220}
          subtitle={`Share of MODIS detections made on night passes (bars), and median fire radiative power, a measure of intensity (line, right axis). Night share ${signed((t.night_share?.per_decade ?? 0) * 100, 1)} points a decade, ${pval(t.night_share?.p)}.`}
          data={[
            { type: 'bar', name: 'Night share', x: a.years, y: a.modis_night_share, marker: { color: CN.coolTint, line: { color: SERIES.mitigationSoft, width: 1 } }, hovertemplate: '%{x}: %{y:.0%} at night<extra></extra>' },
            { type: 'scatter', mode: 'lines+markers', name: 'Median FRP', x: a.years, y: a.modis_frp_median, yaxis: 'y2',
              line: { color: SERIES.fire, width: 1.4 }, marker: { size: 4 }, hovertemplate: '%{x}: median %{y:.0f} MW<extra></extra>' },
            trendTrace(t.night_share),
          ].filter(Boolean) as object[]}
          layout={{ xaxis: yr, yaxis: pctAxis, yaxis2: { overlaying: 'y', side: 'right', showgrid: false, tickmode: 'auto', nticks: 5, tickfont: { family: CN.fontMono, size: 10 }, title: { text: 'MW', font: { size: 10 } } }, margin: { l: 44, r: 36, t: 6, b: 28 } }} />
      </div>

      {d.weather && (
        <div className="card">
          <Chart title="Fire weather sets the size of the season" height={240}
            subtitle={`Each dot is a year: mean June–September Fire Weather Index against that year's mapped burned area (log). Rank correlation ${d.weather.rho_area?.toFixed(2) ?? '–'}, ${pval(d.weather.p_area)}.`}
            data={[{
              type: 'scatter', mode: 'markers+text', x: d.weather.fwi, y: d.weather.effis_area, text: d.weather.years.map(String), textposition: 'top center',
              textfont: { family: CN.fontMono, size: 10, color: CN.textMuted }, marker: { color: SERIES.fire, size: 9, line: { color: CN.surfaceApp, width: 1 } },
              customdata: d.weather.years.map((y, i) => [y, d.weather!.fwi30_days[i], d.weather!.tmax_anom[i]]),
              hovertemplate: '%{customdata[0]}: FWI %{x:.1f}, %{y:,.0f} ha<br>%{customdata[1]:.1f} days a month with FWI ≥ 30<br>Tmax %{customdata[2]:+.1f} °C against average<extra></extra>',
            }]}
            layout={{ xaxis: { title: { text: 'Summer FWI (mean)', font: { size: 10 } }, gridcolor: CN.borderSubtle, tickfont: { family: CN.fontMono, size: 10 } },
              yaxis: { type: 'log', dtick: 1, exponentformat: 'none', separatethousands: true, gridcolor: CN.borderSubtle, tickfont: { family: CN.fontMono, size: 10 } }, margin: { l: 50, r: 8, t: 6, b: 40 } }} />
        </div>
      )}

      <div className="card">
        <Chart title="What kind of land burns" height={220}
          subtitle="Share of MODIS detections by the dominant cover of their 5 km² cell. Cropland detections are mostly field and stubble burning."
          data={(['forest', 'shrub and grass', 'cropland'] as const).map((c, i) => ({
            type: 'scatter', mode: 'lines', stackgroup: 'one', name: c, x: a.years, y: d.where.cover_share[c],
            line: { width: 0.5, color: [SERIES.fire, CN.emberSoft, SERIES.reference][i] }, fillcolor: [SERIES.fire, CN.emberSoft, CN.borderStrong][i],
            hovertemplate: `%{x}: %{y:.0%} ${c}<extra></extra>`,
          }))}
          layout={{ xaxis: yr, yaxis: { ...pctAxis, range: [0, 1] }, showlegend: true, legend: { orientation: 'h', y: -0.18, font: { size: 10 } }, margin: { l: 44, r: 8, t: 6, b: 46 } }} />
      </div>

      <div className="card">
        <Chart title="The same places keep burning" height={220}
          subtitle={`Share of each year's detections in a cell that already burned in the five years before (bars), and the median elevation of burning cells (line, right axis). Elevation ${signed(t.elevation?.per_decade ?? 0)} m a decade, ${pval(t.elevation?.p)}.`}
          data={[
            { type: 'bar', name: 'Burned again within 5 years', x: a.years, y: d.where.reburn_share, marker: { color: SERIES.fire }, hovertemplate: '%{x}: %{y:.0%} in recently burned cells<extra></extra>' },
            { type: 'scatter', mode: 'lines+markers', name: 'Median elevation', x: a.years, y: d.where.elevation_median_m, yaxis: 'y2',
              line: { color: SERIES.reference, width: 1.2 }, marker: { size: 4 }, hovertemplate: '%{x}: %{y:,.0f} m<extra></extra>' },
          ]}
          layout={{ xaxis: yr, yaxis: { ...pctAxis, range: [0, 1] }, yaxis2: { overlaying: 'y', side: 'right', showgrid: false, tickmode: 'auto', nticks: 5, tickfont: { family: CN.fontMono, size: 10 } }, margin: { l: 44, r: 40, t: 6, b: 28 } }} />
      </div>

      <div className="card">
        <Chart title="A weekly rhythm" height={220}
          subtitle={`Fires by weekday against an even spread. Weather has no weekly cycle, so a peak points to people. Mapped fires ${pval(wk.p_effis)}; satellite fire days ${pval(wk.p_modis_events)}, optimistic because one long fire adds many fire days.`}
          data={[
            { type: 'bar', name: 'Mapped fires (EFFIS)', x: wk.labels, y: norm(wk.effis), marker: { color: SERIES.fire }, customdata: wk.effis, hovertemplate: '%{x}: %{y:+.0%} (%{customdata} fires)<extra></extra>' },
            { type: 'bar', name: 'Satellite fire days (MODIS)', x: wk.labels, y: norm(wk.modis_events), marker: { color: SERIES.reference }, customdata: wk.modis_events, hovertemplate: '%{x}: %{y:+.0%} (%{customdata:,} fire days)<extra></extra>' },
          ]}
          layout={{ barmode: 'group', yaxis: { tickformat: '+.0%', zeroline: true, zerolinecolor: CN.borderStrong, gridcolor: CN.borderSubtle, tickfont: { family: CN.fontMono, size: 10 } },
            showlegend: true, legend: { orientation: 'h', y: -0.18, font: { size: 10 } }, margin: { l: 44, r: 8, t: 6, b: 46 } }} />
      </div>
      {d.weather && (
        <div className="card">
          <Chart title="Is fire weather getting worse?" height={220}
            subtitle={`Days a month with a Fire Weather Index of 30 or more, June–September average (bars), and summer maximum temperature against its 2017–2025 average (line, right axis). Averaged over 22 ERA5 points. Ten seasons is too short for a climate trend; read it as how unusual each summer was.`}
            data={[
              { type: 'bar', name: 'Days with FWI ≥ 30', x: d.weather.years, y: d.weather.fwi30_days, marker: { color: SERIES.fire }, hovertemplate: '%{x}: %{y:.1f} days a month with FWI ≥ 30<extra></extra>' },
              { type: 'scatter', mode: 'lines+markers', name: 'Tmax anomaly', x: d.weather.years, y: d.weather.tmax_anom, yaxis: 'y2',
                line: { color: SERIES.reference, width: 1.4 }, marker: { size: 5 }, hovertemplate: '%{x}: %{y:+.1f} °C against the 2017–2025 average<extra></extra>' },
            ]}
            layout={{ xaxis: { dtick: 1, tickformat: 'd' }, yaxis2: { overlaying: 'y', side: 'right', showgrid: false, tickmode: 'auto', nticks: 5, ticksuffix: ' °C', zeroline: true, zerolinecolor: CN.borderStrong, tickfont: { family: CN.fontMono, size: 10 } }, margin: { l: 44, r: 48, t: 6, b: 28 } }} />
        </div>
      )}
    </div>
  )
})
